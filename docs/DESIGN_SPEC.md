# 自主外语学习 Agent 详细技术设计规范（Codex 审计修订版）

> **设计依据**：基于 `/Users/kk/agent-learning` 工作区调用 `codex` CLI（`gpt-6.2-sol`，`read-only` 审计 + 本地 SQLite 3.54 内存实测）对初版草案进行工程规范核查后修订定稿。

---

## 0. Codex CLI 核查发现与 Top 5 修订摘要

Codex 重点指出了初版设计在并发控制、SQLite 底层特性、状态一致性与安全边界上的 5 个硬伤，本规范已全部完成结构性修正：

1. **SQLite 主键、FTS5 `VACUUM` 与法语同形异义词漏洞**
   * **原问题**：SQLite 普通表的 `TEXT PRIMARY KEY` 默认允许 `NULL`（已在本地 SQLite 3.54 实测复现）；FTS5 绑定隐式 `rowid` 在 `VACUUM` 后可能发生错位；`UNIQUE(target_lang, normalized_term)` 会吞掉法语同形异义词（如 *le livre*「书」vs *la livre*「磅」）。
   * **修订**：所有 `TEXT` 主键显式声明 `NOT NULL`；`vocab_cards` 使用 `card_pk INTEGER PRIMARY KEY` 配合对外 `id TEXT NOT NULL UNIQUE`；FTS5 严格绑定 `content_rowid='card_pk'`；去重键改为 `(profile_id, term_key, sense_key, card_type)`，词卡与场景改为 `scene_cards` 多对多关联；跨表引用采用同 `profile_id` 复合外键防串库。
2. **FSRS 双写漂移与口语误改调度**
   * **原问题**：核查 `py-fsrs` 源码无 `State(0)`（新卡即 `Learning`，UI 中的 `New` 应由 `last_review_at_us IS NULL` 派生）；同时存多列 FSRS 字段与原始 JSON 极易状态分裂；口语 STT 识别存在误差，自动命中直接改写 FSRS 会污染复习间隔。
   * **修订**：`fsrs_card_json`（附带 `fsrs_codec_version`）作为唯一权威状态，仅保留事务内同步投影 `fsrs_due_at_us` 用于队列查询；`py-fsrs` 内部 `card_id` 传 `card_pk`；**一期口语仅保存命中/未命中证据，不自动触发 FSRS 评分**。
3. **双轨状态机并发竞态（Actor 与 Coach 抢写）**
   * **原问题**：前台 Actor 与后台 Coach 都能修改进度或生成提示时，迟到的 Coach 结果可能覆写已经推进的下一阶段。
   * **修订**：引入**单会话串行 Reducer + 轮次提交屏障**。锁定 `(round_seq, attempt_id, stage_epoch)`，等待 Actor 落库 **且**（Coach 完成或到达服务端超时截止时间）后由 Reducer 原子提交；迟到 Coach 仅可补写该轮次反馈，绝不动阶段、提示或 FSRS。
4. **写操作重放与匿名二进制流无恢复边界**
   * **原问题**：重复提交评分、`turn.commit` 或 REST `/end` 与 WS `end_session` 竞态会导致重复计轮或数据错乱；裸二进制音频流断线后无法解帧。
   * **修订**：所有变更接口接入 `idempotency_keys` 持久回执与 `If-Match` 乐观锁；REST `/end` 与 WS 结束走同一幂等终止命令；音频协议先协商 `codec/sample_rate/channels`，每帧携带 `(round_seq, stream_id, chunk_seq)`，断线重连拉取 `session.snapshot(revision)`。
5. **本机、YAML 与插件被误当成可信边界**
   * **原问题**：外部 YAML 附带 `.j2` 模板或供应商 host 存在模板注入与 SSRF 风险；盲扫目录 `import` 插件会执行任意代码；本地 HTTP/WS 若无校验同样受 CSRF / 跨站 WS 威胁。
   * **修订**：外部包只提供纯数据（`.j2` 模板内置于后端受控目录）；`register_input` 仅显式导入受信内置模块并冻结注册表；服务端仅监听 `127.0.0.1` loopback、校验 `Host`/`Origin` 与本地会话凭证，上传图片解码去 EXIF 后受管存储。

---

## 一、SQLite 数据库详细设计

### 1.1 连接参数与工程约定
* **每条连接初始化 PRAGMA**：
  ```sql
  PRAGMA journal_mode = WAL;
  PRAGMA foreign_keys = ON;
  PRAGMA busy_timeout = 5000;
  PRAGMA synchronous = NORMAL;
  ```
* **启动自检**：以本机环境（Python 3.13.13 链接 SQLite 3.50.4）为准，启动时强制校验 `STRICT` 表与 `FTS5` 编译支持（不支持则直接报错退出）；备份使用 SQLite Backup API，严禁运行时直接拷贝主库文件。
* **时间与冲突策略**：所有时间字段统一存储 **UTC epoch 微秒整数（`*_us INTEGER`）**；顺序判定与并发防冲突依赖 `version`、`round_seq` 与 `stage_epoch`，不依赖时间戳比较。
* **事务边界**：LLM 调用、文件 I/O、网络请求严禁放进 SQLite 写事务内；读-改-写使用短 `BEGIN IMMEDIATE` 事务或 `version` 条件更新（冲突时有限重试），绝不跨 `await` 共用 `SQLModel Session`。

### 1.2 完整 DDL（单一真相源：12 张核心表 + 1 张 FTS5 虚表）

```sql
-- 1. 学习者语种画像（一语种一条配置边界）
CREATE TABLE user_profiles (
    id TEXT PRIMARY KEY NOT NULL,
    language_key TEXT NOT NULL UNIQUE CHECK (language_key IN ('en', 'fr')),
    locale TEXT NOT NULL DEFAULT 'en-US',
    cefr_level TEXT NOT NULL DEFAULT 'B1' CHECK (cefr_level IN ('A1', 'A2', 'B1', 'B2', 'C1', 'C2')),
    interests_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(interests_json) AND json_type(interests_json) = 'array'),
    weaknesses_json TEXT NOT NULL DEFAULT '[]' CHECK (json_valid(weaknesses_json) AND json_type(weaknesses_json) = 'array'),
    custom_instructions TEXT NOT NULL DEFAULT '',
    onboarding_completed INTEGER NOT NULL DEFAULT 0 CHECK (onboarding_completed IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL
) STRICT;

-- 2. 受管媒体资源表（上传图片解码校验去 EXIF 后入库，不存裸文件路径）
CREATE TABLE media_assets (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    kind TEXT NOT NULL CHECK (kind IN ('image', 'audio')),
    mime_type TEXT NOT NULL,
    byte_size INTEGER NOT NULL CHECK (byte_size > 0),
    width_px INTEGER NULL CHECK (width_px IS NULL OR width_px > 0),
    height_px INTEGER NULL CHECK (height_px IS NULL OR height_px > 0),
    sha256 TEXT NOT NULL,
    rel_path TEXT NOT NULL UNIQUE,
    exif_stripped INTEGER NOT NULL DEFAULT 1 CHECK (exif_stripped IN (0, 1)),
    created_at_us INTEGER NOT NULL,
    deleted_at_us INTEGER NULL,
    UNIQUE (profile_id, id)
) STRICT;

-- 3. 学习场景与输入源条目（注意：不设 review_auto 伪场景）
CREATE TABLE scenes (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    source_type TEXT NOT NULL CHECK (source_type IN ('photo', 'diary', 'rss', 'video')),
    source_plugin_id TEXT NOT NULL DEFAULT 'web_form',
    feed_id TEXT NOT NULL DEFAULT 'default',
    external_key TEXT NULL,
    title TEXT NOT NULL,
    raw_text TEXT NOT NULL DEFAULT '',
    media_asset_id TEXT NULL,
    extracted_summary TEXT NOT NULL DEFAULT '',
    scenario_script_json TEXT NULL CHECK (
        scenario_script_json IS NULL OR
        (json_valid(scenario_script_json) AND json_type(scenario_script_json) = 'object')
    ),
    extract_status TEXT NOT NULL DEFAULT 'queued' CHECK (extract_status IN ('queued', 'running', 'ready', 'failed')),
    archived_at_us INTEGER NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, id),
    FOREIGN KEY (profile_id, media_asset_id) REFERENCES media_assets(profile_id, id) ON DELETE RESTRICT
) STRICT;

-- 4. 词汇/短语卡片（card_pk 为内部整数键供 FTS5 与 py-fsrs 使用；FSRS 单一权威 JSON）
CREATE TABLE vocab_cards (
    card_pk INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    term TEXT NOT NULL,
    term_key TEXT NOT NULL,                -- NFC + 空白/撇号归一化，保留重音符号
    sense_key TEXT NOT NULL DEFAULT 'default', -- 区分法语 le livre / la livre 等同形异义词
    card_type TEXT NOT NULL CHECK (card_type IN ('word', 'phrase', 'collocation', 'pattern')),
    meaning_native TEXT NOT NULL,
    example_sentence TEXT NOT NULL,
    example_translation TEXT NOT NULL DEFAULT '',
    lang_meta_version INTEGER NOT NULL DEFAULT 1 CHECK (lang_meta_version >= 1),
    lang_meta_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(lang_meta_json) AND json_type(lang_meta_json) = 'object'),
    fsrs_codec_version INTEGER NOT NULL DEFAULT 1 CHECK (fsrs_codec_version >= 1),
    fsrs_card_json TEXT NOT NULL CHECK (json_valid(fsrs_card_json) AND json_type(fsrs_card_json) = 'object'),
    fsrs_due_at_us INTEGER NOT NULL,       -- 事务内从 fsrs_card_json 同步投影，仅用于队列索引
    last_review_at_us INTEGER NULL,        -- NULL 派生为 UI 的 New 状态
    mastery_override TEXT NOT NULL DEFAULT 'none' CHECK (mastery_override IN ('none', 'mastered', 'ignored')),
    archived_at_us INTEGER NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, id),
    UNIQUE (profile_id, term_key, sense_key, card_type)
) STRICT;

-- 5. 场景-词卡多对多关联（保留词卡在不同生活场景下的多来源例句）
CREATE TABLE scene_cards (
    profile_id TEXT NOT NULL,
    scene_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    context_sentence TEXT NOT NULL DEFAULT '',
    created_at_us INTEGER NOT NULL,
    PRIMARY KEY (profile_id, scene_id, card_id),
    FOREIGN KEY (profile_id, scene_id) REFERENCES scenes(profile_id, id) ON DELETE CASCADE,
    FOREIGN KEY (profile_id, card_id) REFERENCES vocab_cards(profile_id, id) ON DELETE CASCADE
) STRICT;

-- 6. 受控口语演练会话（不可变剧本快照 + 单 Reducer 状态字段）
CREATE TABLE speaking_sessions (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    mode TEXT NOT NULL CHECK (mode IN ('scene', 'pack', 'auto_review')),
    scene_id TEXT NULL,
    pack_scenario_id TEXT NULL,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'abandoned')),
    end_reason TEXT NULL CHECK (end_reason IS NULL OR end_reason IN ('completed_goals', 'max_rounds', 'user_ended', 'abandoned', 'error')),
    scenario_snapshot_json TEXT NOT NULL CHECK (json_valid(scenario_snapshot_json) AND json_type(scenario_snapshot_json) = 'object'),
    pack_hash TEXT NOT NULL,
    prompt_version TEXT NOT NULL,
    stage_idx INTEGER NOT NULL DEFAULT 0 CHECK (stage_idx >= 0),
    stage_epoch INTEGER NOT NULL DEFAULT 1 CHECK (stage_epoch >= 1),
    round_seq INTEGER NOT NULL DEFAULT 0 CHECK (round_seq >= 0),
    round_status TEXT NOT NULL DEFAULT 'idle' CHECK (round_status IN ('idle', 'in_progress', 'interrupted')),
    max_rounds INTEGER NOT NULL DEFAULT 8 CHECK (max_rounds >= 1 AND max_rounds <= 30),
    target_evidence_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(target_evidence_json) AND json_type(target_evidence_json) = 'object'),
    summary_feedback_json TEXT NULL CHECK (
        summary_feedback_json IS NULL OR
        (json_valid(summary_feedback_json) AND json_type(summary_feedback_json) = 'object')
    ),
    audio_asset_id TEXT NULL,
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    started_at_us INTEGER NOT NULL,
    ended_at_us INTEGER NULL,
    updated_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, id),
    CHECK (
        (mode = 'scene' AND scene_id IS NOT NULL AND pack_scenario_id IS NULL) OR
        (mode = 'pack' AND pack_scenario_id IS NOT NULL AND scene_id IS NULL) OR
        (mode = 'auto_review' AND scene_id IS NULL AND pack_scenario_id IS NULL)
    ),
    FOREIGN KEY (profile_id, scene_id) REFERENCES scenes(profile_id, id) ON DELETE RESTRICT,
    FOREIGN KEY (profile_id, audio_asset_id) REFERENCES media_assets(profile_id, id) ON DELETE RESTRICT
) STRICT;

-- 7. 口语轮次记录（按 round_seq + attempt_id + role 唯一，支持同轮重试不重复计轮）
CREATE TABLE speaking_turns (
    id TEXT PRIMARY KEY NOT NULL,
    session_id TEXT NOT NULL REFERENCES speaking_sessions(id) ON DELETE CASCADE,
    round_seq INTEGER NOT NULL CHECK (round_seq >= 1),
    attempt_id INTEGER NOT NULL DEFAULT 1 CHECK (attempt_id >= 1),
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    stage_id TEXT NOT NULL,
    stage_epoch INTEGER NOT NULL CHECK (stage_epoch >= 1),
    transcript_text TEXT NOT NULL,
    audio_asset_id TEXT NULL REFERENCES media_assets(id) ON DELETE RESTRICT,
    hints_json TEXT NULL CHECK (hints_json IS NULL OR (json_valid(hints_json) AND json_type(hints_json) = 'array')),
    coach_status TEXT NOT NULL DEFAULT 'none' CHECK (coach_status IN ('none', 'pending', 'done', 'timed_out', 'late')),
    coach_eval_json TEXT NULL CHECK (
        coach_eval_json IS NULL OR
        (json_valid(coach_eval_json) AND json_type(coach_eval_json) = 'object')
    ),
    first_audio_latency_ms INTEGER NULL CHECK (first_audio_latency_ms IS NULL OR first_audio_latency_ms >= 0),
    created_at_us INTEGER NOT NULL,
    UNIQUE (session_id, round_seq, attempt_id, role)
) STRICT;

-- 8. 主动复习日志（仅记录手动/闪卡 FSRS 复习；口语证据存在 speaking_sessions）
CREATE TABLE review_logs (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL,
    card_id TEXT NOT NULL,
    rating INTEGER NOT NULL CHECK (rating IN (1, 2, 3, 4)),
    source TEXT NOT NULL CHECK (source IN ('flashcard', 'manual')),
    fsrs_codec_version INTEGER NOT NULL DEFAULT 1 CHECK (fsrs_codec_version >= 1),
    fsrs_log_json TEXT NOT NULL CHECK (json_valid(fsrs_log_json) AND json_type(fsrs_log_json) = 'object'),
    idempotency_key TEXT NOT NULL,
    reviewed_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, idempotency_key),
    FOREIGN KEY (profile_id, card_id) REFERENCES vocab_cards(profile_id, id) ON DELETE CASCADE
) STRICT;

-- 9. 学习错题与表达盲区日志（纯转写不判 pronunciation）
CREATE TABLE error_logs (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    source_type TEXT NOT NULL CHECK (source_type IN ('speaking', 'note_review', 'exam')),
    turn_id TEXT NULL REFERENCES speaking_turns(id) ON DELETE SET NULL,
    scene_id TEXT NULL,
    category TEXT NOT NULL CHECK (category IN ('grammar', 'vocab_choice', 'collocation', 'gender_agreement', 'register', 'code_switch')),
    original_text TEXT NOT NULL,
    corrected_text TEXT NOT NULL,
    explanation TEXT NOT NULL,
    severity INTEGER NOT NULL DEFAULT 2 CHECK (severity IN (1, 2, 3)),
    resolved INTEGER NOT NULL DEFAULT 0 CHECK (resolved IN (0, 1)),
    version INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1),
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    FOREIGN KEY (profile_id, scene_id) REFERENCES scenes(profile_id, id) ON DELETE RESTRICT
) STRICT;

-- 10. 轻量后台任务表（场景异步提炼 / 导出对账）
CREATE TABLE jobs (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    job_type TEXT NOT NULL CHECK (job_type IN ('scene_extract', 'obsidian_export')),
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
    payload_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(payload_json) AND json_type(payload_json) = 'object'),
    result_json TEXT NULL CHECK (result_json IS NULL OR (json_valid(result_json) AND json_type(result_json) = 'object')),
    error_message TEXT NULL,
    attempts INTEGER NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    max_attempts INTEGER NOT NULL DEFAULT 3 CHECK (max_attempts >= 1),
    idempotency_key TEXT NOT NULL,
    created_at_us INTEGER NOT NULL,
    updated_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, job_type, idempotency_key)
) STRICT;

-- 11. 写接口持久幂等回执表
CREATE TABLE idempotency_keys (
    scope TEXT NOT NULL,
    idem_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    status_code INTEGER NOT NULL,
    response_json TEXT NOT NULL CHECK (json_valid(response_json)),
    created_at_us INTEGER NOT NULL,
    expires_at_us INTEGER NOT NULL,
    PRIMARY KEY (scope, idem_key)
) STRICT;

-- 12. Obsidian 单向导出与哈希对账表
CREATE TABLE export_records (
    id TEXT PRIMARY KEY NOT NULL,
    profile_id TEXT NOT NULL REFERENCES user_profiles(id) ON DELETE RESTRICT,
    entity_type TEXT NOT NULL CHECK (entity_type IN ('scene', 'session', 'vocab_digest')),
    entity_id TEXT NOT NULL,
    content_version INTEGER NOT NULL CHECK (content_version >= 1),
    content_sha256 TEXT NOT NULL,
    rel_file_path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('pending', 'published', 'failed')),
    exported_at_us INTEGER NOT NULL,
    UNIQUE (profile_id, entity_type, entity_id, content_version)
) STRICT;
```

### 1.3 FTS5 全文索引与关键索引

```sql
-- 绑定显式整型主键 card_pk（防止 VACUUM 后隐式 rowid 错位）
CREATE VIRTUAL TABLE vocab_cards_fts USING fts5(
    term,
    meaning_native,
    example_sentence,
    content='vocab_cards',
    content_rowid='card_pk',
    tokenize='unicode61 remove_diacritics 2'
);

CREATE TRIGGER vocab_cards_ai AFTER INSERT ON vocab_cards BEGIN
    INSERT INTO vocab_cards_fts(rowid, term, meaning_native, example_sentence)
    VALUES (new.card_pk, new.term, new.meaning_native, new.example_sentence);
END;

CREATE TRIGGER vocab_cards_ad AFTER DELETE ON vocab_cards BEGIN
    INSERT INTO vocab_cards_fts(vocab_cards_fts, rowid, term, meaning_native, example_sentence)
    VALUES ('delete', old.card_pk, old.term, old.meaning_native, old.example_sentence);
END;

CREATE TRIGGER vocab_cards_au AFTER UPDATE OF term, meaning_native, example_sentence ON vocab_cards
WHEN old.term IS NOT new.term
  OR old.meaning_native IS NOT new.meaning_native
  OR old.example_sentence IS NOT new.example_sentence
BEGIN
    INSERT INTO vocab_cards_fts(vocab_cards_fts, rowid, term, meaning_native, example_sentence)
    VALUES ('delete', old.card_pk, old.term, old.meaning_native, old.example_sentence);
    INSERT INTO vocab_cards_fts(rowid, term, meaning_native, example_sentence)
    VALUES (new.card_pk, new.term, new.meaning_native, new.example_sentence);
END;

-- 核心业务与外键子键索引
CREATE UNIQUE INDEX idx_scenes_external_dedup
    ON scenes(profile_id, source_plugin_id, feed_id, external_key)
    WHERE external_key IS NOT NULL;

CREATE INDEX idx_scenes_list
    ON scenes(profile_id, created_at_us DESC, id)
    WHERE archived_at_us IS NULL;

CREATE INDEX idx_vocab_due_queue
    ON vocab_cards(profile_id, fsrs_due_at_us, card_pk)
    WHERE mastery_override = 'none' AND archived_at_us IS NULL;

CREATE INDEX idx_speaking_sessions_active
    ON speaking_sessions(profile_id, status, started_at_us DESC);

CREATE INDEX idx_error_logs_unresolved
    ON error_logs(profile_id, resolved, created_at_us DESC);

CREATE INDEX idx_review_logs_card
    ON review_logs(card_id, reviewed_at_us DESC);
```

**FTS5 检索约定**：
* 首次迁移存量词卡时执行 `INSERT INTO vocab_cards_fts(vocab_cards_fts) VALUES('rebuild');`，并在测试中运行 `INSERT INTO vocab_cards_fts(vocab_cards_fts, rank) VALUES('integrity-check', 1);`。
* 搜索接口对用户输入 `q` 做**字面量转义与白名单清洗**（拆词加双引号），严禁把用户输入直接拼进 `MATCH` 语法；中文释义查询在 `profile_id` 范围与 `LIMIT` 保护下结合 `instr(meaning_native, :q) > 0` 兜底（因为 `unicode61` 对中文按字切分较弱）。

---

## 二、YAML 规范设计（`packs/` 语种包与情景剧本）

### 2.1 目录组织与安全边界
```text
packs/
├── lang-en/
│   ├── pack.yaml
│   └── scenarios/
│       ├── coffee_order.yaml
│       └── casual_smalltalk.yaml
└── lang-fr/
    ├── pack.yaml
    └── scenarios/
        ├── clothes_shopping.yaml
        └── bakery_order.yaml
```

* **外部包只给数据，不给模板执行权**：Jinja2 模板（`.j2`）统一内置于 `backend/app/prompts/`，开启 `StrictUndefined`，渲染上下文只允许传入白名单字段；用户日记、OCR/图片识别正文、模型输出一律视为不可信纯数据，严禁通过提示词篡改状态机规则或工具权限。
* **供应商参数归本机，不归 YAML**：API Base URL、密钥、TTS Voice 映射与模型路由均配置在本机 `config.yaml` / `.env` 中，YAML 包只声明标准 `language_key` 与 `locale`。

### 2.2 启动三关校验流水线
1. **第一关（安全解析）**：读取文件前限制体积（单文件 ≤ 128 KB）与最大嵌套深度；自定义安全 Loader 解析单文档，**拒绝重复键（Duplicate Keys）、YAML 锚点/别名（Anchors/Aliases）及任意自定义标签**。
2. **第二关（严格结构）**：使用 Pydantic `ConfigDict(strict=True, extra='forbid')` 校验字段类型，拒绝隐式类型转换与未知字段。
3. **第三关（语义与跨文件校验）**：检查 `id` 全局唯一、`cefr_range` 下限 ≤ 上限、所有预算（`max_rounds`、`max_stage_turns`）为正、**所有必经 `stages` 至少各跑 1 轮的总和 ≤ 全局 `max_rounds`**、`fallback_vocab` 引用格式合法。校验失败报错必须精确到 `文件路径 + 字段路径`；非核心扩展包损坏时仅禁用该包并记录告警，不拖垮整个系统。

### 2.3 语种包示例：`packs/lang-fr/pack.yaml`
```yaml
schema_version: "1.0"
id: "lang-fr"
language_key: "fr"        # 学习归属键，对应 user_profiles.language_key
locale: "fr-FR"           # 规范 BCP 47 标签，供本机映射 STT/TTS 语音变体
display_name: "法语日常听说增强包"
features:
  gender_color_coding: true
  register_contrast:
    - "formal"
    - "street"
  liaison_hints: true
  allowed_card_types:
    - "word"
    - "phrase"
    - "collocation"
    - "pattern"
default_coach_focus:
  - "gender_agreement"
  - "register"
  - "collocation"
```

### 2.4 情景剧本示例：`packs/lang-fr/scenarios/clothes_shopping.yaml`
```yaml
schema_version: "1.0"
id: "fr_clothes_shopping_01"
language_key: "fr"
title: "巴黎服装店挑选与试穿"
cefr_range: ["A2", "B1"]
max_rounds: 8
persona:
  role: "巴黎玛黑区独立服装店店员"
  tone: "友好、自然、偏日常街头法语但吐字清晰"
  forbid_rules:
    - "禁止在对话中途用中文或长篇语法术语说教"
    - "禁止主动跳到当前阶段之外的话题"
stages:
  - id: "greet_and_need"
    name: "进店寒暄与说明需求"
    goal: "向店员说明想买的外套类型或颜色风格"
    max_stage_turns: 2
    actor_instruction: "热情打招呼并询问对方今天想找什么款式或场合的衣服。"
    exit_criteria:
      type: "intent_expressed"
      intent_id: "state_shopping_need"
      min_stage_turns: 1
  - id: "size_and_fabric"
    name: "询问尺码与面料细节"
    goal: "讨论合身度、透气性或材质"
    max_stage_turns: 3
    actor_instruction: "介绍推荐款的面料与版型，顺势引导对方询问尺码或尝试使用目标词。"
    exit_criteria:
      type: "target_used"
      min_hits: 1
      min_stage_turns: 1
  - id: "try_on_and_decision"
    name: "试穿反馈与决定购买/退换"
    goal: "表达试穿感受并询问退换政策或结账"
    max_stage_turns: 3
    actor_instruction: "配合试穿反馈并给出价格或退换说明，自然收尾。"
    exit_criteria:
      type: "intent_expressed"
      intent_id: "closing_decision"
      min_stage_turns: 1
fallback_vocab:
  - term: "la taille"
    sense_key: "clothing_size"
    card_type: "phrase"
    meaning_native: "尺码"
  - term: "aller comme un gant"
    sense_key: "fit_idiom"
    card_type: "collocation"
    meaning_native: "非常合身（像手套一样贴合）"
```

> **说明**：`exit_criteria.type` 在一期限定为代码可判定的有限集合（`intent_expressed` / `target_used` / `min_turns_only`）。Coach 只返回结构化判定与证据（`criteria_met: bool`, `matched_terms: [...]`），**绝不由 LLM 直接返回下一阶段 ID**。会话启动时固化解析后的剧本 JSON、`pack_hash` 与 `prompt_version` 到 `speaking_sessions`，热更新只影响新会话。

### 2.5 代码维护的版本化 `lang_meta_json` Schema（替代 YAML 内动态 Schema）
```python
class FrenchLangMetaV1(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    part_of_speech: Literal["noun", "verb", "adj", "adv", "phrase", "other"]
    gender: Literal["m", "f", "none"] = "none"
    register_contrast: dict[str, str] | None = None  # {"formal": "...", "street": "..."}
    verb_group_or_hint: str | None = None

class EnglishLangMetaV1(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    part_of_speech: Literal["noun", "verb", "adj", "adv", "phrase", "other"]
    ipa_us: str | None = None
    ipa_uk: str | None = None
    collocations: list[str] = Field(default_factory=list)
```

---

## 三、主要接口与双轨状态机设计

### 3.1 本地安全与边界约束
* 服务默认仅绑定 `127.0.0.1` loopback，生产运行同源桌面 GUI；
* 校验 HTTP `Host` 与 WebSocket `Origin` 白名单；所有 REST 与 WS 请求均携带启动时生成的本地会话凭证（`Authorization: Bearer <local_token>` 或 `HttpOnly` 同源 Cookie），**`session_id` 仅作资源标识，不当凭证使用**；
* `media_assets` 上传图片严格校验魔数并实际解码验证 MIME/大小/像素上限，剥离 EXIF 后落盘受管目录，明确告知用户哪些数据（图片/音频/文本）将发送至配置的云端模型供应商。

### 3.2 REST API 契约（`/api/v1/`）

| 能力域 | 方法与路径 | 请求与幂等/并发契约 | 返回行为 |
| :--- | :--- | :--- | :--- |
| **画像与定级** | `GET /profiles/{profile_id}`<br>`PATCH /profiles/{profile_id}` | `PATCH` 需 `If-Match: "<version>"` + 字段白名单 | `200 OK` + 新 `ETag`；版本冲突 `412` |
| **3分钟冷启动** | `POST /profiles/{profile_id}/onboarding/evaluate` | 提交语言、兴趣与简短定级作答 + `Idempotency-Key` | `200 OK` 返回初始能力雷达并更新画像 |
| **创建生活场景** | `POST /scenes` | **统一单接口 `multipart/form-data`**（`profile_id`, `source_type`, `raw_text`, 可选 `file`）+ 必填 `Idempotency-Key` | **`202 Accepted`** 返回 `scene_id` 与 `job_id`；同键异参返回 `409` |
| **任务查询** | `GET /jobs/{job_id}` | 轮询异步场景提炼或导出任务状态 | `200 OK` 返回 `status` / `result_json` / `error_message` |
| **场景查询/归档** | `GET /scenes`<br>`GET /scenes/{id}`<br>`PATCH /scenes/{id}` | `PATCH` 需 `If-Match: "<version>"`（更新标题或归档） | `200 OK`；场景关联词卡列表来自 `scene_cards` |
| **词库检索** | `GET /vocab` | Query: `profile_id`, `q`（经 FTS5 字面量转义 / 中文 `instr` 兜底）, `due_only`, `limit`, `cursor` | `200 OK` 分页词卡列表 + 派生 `ui_state`（`New` / `Learning` / `Review`） |
| **词卡编辑/复习** | `PATCH /vocab/{id}`<br>`POST /vocab/{id}/review` | 均要求 `If-Match: "<version>"`；`/review` 必填 `Idempotency-Key` + `rating(1..4)` | 单短事务内：校验幂等 → 校验版本 → `py-fsrs` 调度 → 写 `review_logs` 与新状态 |
| **开启口语会话** | `POST /speaking/sessions` | 判别联合校验（`mode="scene"` 传 `scene_id` \| `mode="pack"` 传 `pack_scenario_id` \| `mode="auto_review"` 不传外键）+ `Idempotency-Key` | `201 Created`（`auto_review` 队列为空直接返回 `422 NO_DUE_CARDS`） |
| **查询/结束会话** | `GET /speaking/sessions/{id}`<br>`POST /speaking/sessions/{id}/end` | `/end` 必填 `Idempotency-Key`，与 WS 结束走同一幂等终止器 | `200 OK` 返回会话快照与复盘摘要 |
| **记忆面板/错题** | `GET /memory/{profile_id}`<br>`PATCH /errors/{id}` | `/memory` 为**纯读聚合视图**；修改兴趣/词卡/错题分别走对应资源接口；`PATCH /errors/{id}` 需 `If-Match` | `200 OK` |
| **Obsidian 导出** | `POST /exports/obsidian` | 必填 `Idempotency-Key`；后台写目标目录临时文件后原子 `os.replace`，不覆盖既有文件并记录 `content_sha256` | `202 Accepted` + `job_id`（重试按哈希对账） |
| **元信息自检** | `GET /packs`<br>`GET /plugins` | 只读查询已加载通过三关校验的语种包与注册输入插件 | `200 OK` |

### 3.3 WebSocket 语音协议与双轨状态机（`/ws/v1/speaking/{session_id}`）

#### 连接与恢复规则
* **单写者规则**：同一 `session_id` 同时只允许一个活跃写连接；新连接接管时递增连接代际，旧连接后续命令直接拒绝并关闭。
* **断线与重连**：WS 断开**不等于**结束会话；客户端重连后服务端先推 `session.snapshot`（含 `revision/version`、当前阶段、已提交的 `speaking_turns`、当前 `stage_epoch` 有效救场提示），**不承诺补发中途断掉的 token 流或音频切片**；未提交录音由用户重录，进程重启后未完成轮次标为 `interrupted` 并在原 `round_seq` 重试。
* **音频流解帧规范**：一期流式 STT 建议客户端在浏览器端通过 `AudioWorklet` 统一重采样发送单一明确 PCM 格式（`pcm_s16le / 16000Hz / mono`）；每次说话前先发 `turn.begin` 声明编码与 `round_seq/stream_id`，随后发送**带小头部的二进制帧**（前 12 字节或紧凑头：`stream_id_hash + chunk_seq`），受限于单轮最大时长（如 45s）与单帧大小；下行 TTS 音频流采用单发送协程 + 有界队列，慢客户端触发背压阈值时中止下发音频流并发提示事件（文本仍可正常阅读）。

#### 消息事件表

| 方向 | 事件 `type` | 关键载荷 | 说明 |
| :--- | :--- | :--- | :--- |
| **C → S** | `turn.begin` | `round_seq`, `attempt_id`, `codec`, `sample_rate`, `channels`, `stream_id` | 协商本轮音频流参数 |
| **C → S** | *(Binary Frame)* | Header(`stream_id`, `chunk_seq`) + PCM payload | 严格按序号递增入流式 STT |
| **C → S** | `turn.commit` | `stream_id`, `last_seq`, `command_id` | 提交本轮语音输入，服务端校验序号完整且幂等去重 |
| **C → S** | `turn.text` | `round_seq`, `attempt_id`, `text`, `command_id` | 文本兜底输入（同样受状态机与幂等保护） |
| **C → S** | `hint.request` | `stage_epoch` | 请求当前阶段救场提示（不消耗对话轮次） |
| **C → S** | `session.end` | `command_id` | 调用与 REST `/end` 相同的幂等终止逻辑 |
| **S → C** | `session.snapshot` | `version`, `stage_idx`, `stage_epoch`, `round_seq`, `round_status`, `turns`, `hints` | 建连/重连恢复权威快照 |
| **S → C** | `turn.ack` | `command_id`, `round_seq`, `attempt_id` | 持久接受输入后回执（防客户端超时重发） |
| **S → C** | `stt.final` | `round_seq`, `attempt_id`, `transcript` | STT 最终转写结果（空音频/STT 失败时返回可重试错误，不计轮次） |
| **S → C** | `actor.delta` / `actor.audio` | `round_seq`, `stream_id`, `seq`, text/PCM chunk | Actor 文本增量与分句流式 TTS 音频块 |
| **S → C** | `actor.done` | `round_seq`, `turn_id`, `full_text`, `first_audio_latency_ms` | Actor 回复已持久化 |
| **S → C** | `coach.update` | `round_seq`, `stage_idx`, `stage_epoch`, `target_evidence`, `turn_errors`, `hints`, `coach_status` | **由单 Reducer 提交屏障后原子推送** |
| **S → C** | `hint.ready` | `stage_epoch`, `hints[3]` | 毫秒级返回预生成或兜底救场提示 |
| **S → C** | `session.completed` | `end_reason`, `summary_feedback` | 会话到达终态，释放资源 |
| **S → C** | `error` | `code`, `message`, `retryable`, `round_seq` | 可恢复错误（如空音频/STT 失败）或协议拒绝提示 |

#### 双轨并行与单 Reducer 提交屏障时序

```mermaid
sequenceDiagram
    participant C as Client (GUI)
    participant R as Session Reducer (Single Writer)
    participant A as Actor + Stream TTS
    participant K as Coach Evaluator
    participant DB as SQLite (WAL)

    C->>R: turn.commit (round_seq, attempt_id, command_id)
    R->>R: 校验 stage_epoch 与幂等 command_id
    R->>DB: BEGIN IMMEDIATE 写入 user turn 并标 round_status=in_progress
    R-->>C: turn.ack + stt.final

    par 前台流式响应轨道
        R->>A: 注入当前 stage_id 极简指令
        A-->>C: 流式文本 delta + 首句标点触发流式 TTS 音频
        A->>R: Actor 正文完成 (full_text)
    and 后台异步评估轨道 (带服务端 Deadline)
        R->>K: 异步评估本轮转写 (目标词命中 / 达标判定 / 错题 / 下轮3条提示)
        K-->>R: 返回结构化评估或超时信号
    end

    Note over R: 提交屏障: 等待 Actor 正文落库 AND (Coach 返回 OR 超时)
    R->>R: 检查 max_rounds -> 判定阶段晋级(递增 stage_epoch)或超限兜底
    R->>DB: 原子写入 assistant turn + session 新状态 + error_logs
    R-->>C: actor.done + coach.update

    opt Coach 超时后迟到返回
        K-->>R: 迟到评估结果
        R->>DB: 仅补写该 turn 的 coach_eval_json 与错题，严禁修改阶段/提示/FSRS
    end
```

---

## 四、`@register_input` 插件接口规范

### 4.1 注册边界与安全原则
* **显式注册、运行期冻结**：一期与二期仅从显式配置的受信内置模块列表导入插件，**禁止盲扫目录执行任意 `.py` 文件**；启动时校验 `plugin_id` 唯一性与 `protocol_version` 兼容性，校验通过后冻结 `INPUT_REGISTRY`。
* **隔离上下文**：`PluginContext` 只暴露受限的只读画像视图、插件专属受控状态读取器与日志记录器，**严禁传入裸 DB Session、全量密钥字典或任意本地读写路径**。
* **共享入库管道**：一期只有桌面 `web_form` 时不实现拉取调度器，直接调用共享 `IngestionService`；二期 `rss` / `youtube` 插件复用同一 `IngestionService` 入库与事务游标推进。

### 4.2 Python 接口契约

```python
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True, slots=True)
class RawInputItem:
    external_key: str               # 同源内稳定幂等键，禁止仅靠正文哈希去重
    feed_id: str                    # 子源标识（如具体 RSS 频道 / 订阅列表 ID）
    language_key: str               # "en" | "fr"
    title: str
    raw_text: str
    media_bytes: bytes | None = None
    media_mime: str | None = None
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True, slots=True)
class FetchPage:
    items: list[RawInputItem]
    next_cursor: str | None         # None 表示已拉取完毕；非空游标必须严格前进


@dataclass(frozen=True, slots=True)
class PluginContext:
    profile_id: str
    language_key: str
    cefr_level: str
    plugin_config: dict[str, Any]   # 仅包含该插件自身白名单配置


@runtime_checkable
class InputPlugin(Protocol):
    protocol_version: str           # 固定 "1.0"
    plugin_id: str
    source_type: str                # "photo" | "diary" | "rss" | "video"

    async def fetch(
        self,
        ctx: PluginContext,
        cursor: str | None,
        limit: int = 20,
    ) -> FetchPage:
        """有界批次拉取；宿主校验并短事务入库后与游标 checkpoint 同事务提交。"""
        ...


INPUT_REGISTRY: dict[str, InputPlugin] = {}


def register_input(cls: type[InputPlugin]) -> type[InputPlugin]:
    """显式注册受信输入插件；启动校验后冻结注册表。"""
    instance = cls()
    if instance.plugin_id in INPUT_REGISTRY:
        raise ValueError(f"Duplicate plugin_id: {instance.plugin_id}")
    INPUT_REGISTRY[instance.plugin_id] = instance
    return cls
```

---

## 五、Phase 1 必测并发与边界验收清单

除了常规顺流程验证，进入编码后必须编写自动化集成测试覆盖以下 **6 个核心并发与恢复边界**：

1. **双标签页并发评分**：同一 `vocab_cards` 记录在两个浏览器页同时提交 `POST /vocab/{id}/review`，验证 `If-Match`（返回 `412`）与 `Idempotency-Key`（同键重放返回原回执、同键异评分返回 `409`）。
2. **WS 重复 `turn.commit`**：同一 `(round_seq, attempt_id, command_id)` 连续重发两次，验证不重复调用 LLM/TTS、不重复递增 `round_seq`。
3. **Coach 超时后迟到写回**：模拟 Coach 超过服务端 Deadline 返回，随后在用户已进入下一阶段时迟到完成，验证迟到结果仅补全历史轮次反馈，绝不回滚或覆写当前 `stage_idx` / `stage_epoch` / `hints`。
4. **REST `/end` 与 WS 轮次写回竞态**：用户正在生成回复时触发 `POST /speaking/sessions/{id}/end`，验证终态提交后取消后台生成任务并拒绝旧尝试回写。
5. **Obsidian 导出崩溃恢复**：模拟文件已通过临时文件原子发布到 `exports/` 但 DB `export_records` 尚未提交 `published` 时进程崩溃，重启重试按 `content_sha256` 对账而不生成重复/错乱文件。
6. **存量词卡迁移后执行 `VACUUM` + FTS5 一致性校验**：插入含法语重音符号（如 *arrêt*、*scène*）的词卡 → 重建 FTS5 → 更新词卡并执行 `VACUUM` → 验证 `integrity-check (rank=1)` 通过且去重音搜索仍准确命中对应 `card_pk`。
