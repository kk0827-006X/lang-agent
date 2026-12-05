# AGENTS.md — Lang-Agent 工程与协作规范

本文件为本仓库（`lang-agent/`）的**单一权威工程约束文档**，适用于 Codex CLI、Antigravity、Gemini CLI 及所有参与开发的 AI Agent 与开发者。改动任何核心表结构、协议或插件机制前，必须先核对本规范及以下两份设计文档：

* 路线图：[docs/ROADMAP.md](./docs/ROADMAP.md)
* 详细技术设计规范：[docs/DESIGN_SPEC.md](./docs/DESIGN_SPEC.md)

---

## 1. 项目边界与产品范围

* **当前阶段（Phase 1 MVP）**：只做**桌面 Web GUI**，跑通「生活场景记录/传图 → 提炼地道表达 → 双轨受控口语对练 → FSRS 遗忘曲线 → 可视化记忆面板 → Obsidian 单向导出」。
* **明确不做（Non-Goals）**：一期**不开发 iOS 端或移动端采集**（归入 Phase 4 备选）、不做音素级波形发音诊断、不做双向 Obsidian 同步、不做异步 Event Bus / Schema-to-UI / MCP 子进程托管。

---

## 2. Git 与密钥管理红线

1. **Git 根目录严格限定在 `lang-agent/`**：严禁在父目录 `/Users/kk/agent-learning` 初始化 Git 或把父目录文件纳入本仓库。
2. **密钥读取约定**：基础大模型配置位于上级目录 `../.env`（变量名：`LLM_API_KEY`、`LLM_MODEL_ID`、`LLM_BASE_URL`、`SERPAPI_API_KEY`）。运行时优先读取 `lang-agent/.env`，缺失项回退读取 `../.env`。
3. **严禁泄露与提交密钥**：任何 `.env`、真实 API Key、SQLite 数据库文件（`data/`）、导出目录（`exports/`）及媒体缓存绝对禁止提交到 Git，也不得在日志、测试输出或回复中打印真实密钥。

---

## 3. 不可违背的工程不变量（Engineering Invariants）

### 3.1 SQLite 单一真相源（`WAL` + `STRICT` + `FTS5`）
* 每条数据库连接必须执行：`PRAGMA journal_mode=WAL;`、`PRAGMA foreign_keys=ON;`、`PRAGMA busy_timeout=5000;`、`PRAGMA synchronous=NORMAL;`。
* 启动时校验 Python 实际链接的 SQLite 版本与 FTS5 支持；所有 `TEXT` 主键必须显式声明 `NOT NULL`。
* `vocab_cards` 使用整型 `card_pk INTEGER PRIMARY KEY AUTOINCREMENT` 与外部 `id TEXT NOT NULL UNIQUE`；FTS5 虚表必须绑定 `content_rowid='card_pk'`（严禁绑定隐式 `rowid`，防止 `VACUUM` 错位）。
* 词卡去重键为 `(profile_id, term_key, sense_key, card_type)`（保留重音符号，区分法语 *le livre* / *la livre* 等同形异义词），多场景来源通过 `scene_cards` 关联。
* **FSRS 单一权威状态**：`fsrs_card_json`（带 `fsrs_codec_version`）为唯一权威数据，`fsrs_due_at_us` 仅作事务内同步投影；UI 的 `New` 状态由 `last_review_at_us IS NULL` 派生；**一期口语命中只存证据，不自动触发 FSRS 评分**。
* **短事务原则**：LLM、网络与文件 I/O 严禁放进 SQLite 写事务内；读-改-写使用短 `BEGIN IMMEDIATE` 事务或 `version` 乐观锁，绝不跨 `await` 共用数据库 Session。
* **Obsidian 单向导出**：写目标目录临时文件后原子 `os.replace`，不覆盖已有文件，通过 `export_records.content_sha256` 对账。

### 3.2 双轨口语状态机与 WebSocket 契约
* **单会话串行 Reducer**：每场口语会话只有一个状态提交者。接收用户轮次时锁定 `(round_seq, attempt_id, stage_epoch)`；等待 Actor 正文落库 **且**（Coach 完成或到达服务端超时截止时间）后由 Reducer 原子提交计数与阶段推进。
* **迟到 Coach 规则**：超时不自动判达标；迟到 Coach 仅可补写该轮次的 `coach_eval_json` 与 `error_logs`，**严禁修改当前 `stage_idx`、`stage_epoch`、救场提示或 FSRS**。
* **上下文与正向激励**：进入新阶段时 Actor 仅携带当前阶段短指令与最近 2–3 轮上下文；复盘时 Coach 除输出错题外，额外提炼 1–2 句值得保留的地道表达。
* **连接与幂等**：写接口强制使用 `Idempotency-Key` 与 `If-Match`；同一 `session_id` 仅允许一个活跃 WS 写连接；REST `/end` 与 WS `session.end` 走同一幂等终止逻辑。

### 3.3 YAML Packs 与 `@register_input` 安全边界
* **YAML 纯数据边界**：`packs/` 只允许存放纯数据 YAML，启动经过「安全单文档解析（禁重复键/锚点/自定义标签）→ Pydantic `strict=True, extra='forbid'` → 语义与预算校验」三关校验；`.j2` 提示词模板必须内置于 `backend/app/prompts/` 并启用 `StrictUndefined`。
* **插件显式注册**：`@register_input` 仅从显式配置的受信内置模块导入，启动校验后冻结 `INPUT_REGISTRY`，禁止扫描目录动态 `import` 任意 `.py` 文件；`PluginContext` 禁止透传裸 DB Session 或全量密钥字典。
* **本地安全边界**：生产监听 `127.0.0.1` loopback、校验 `Host` 与 WS `Origin` 白名单及本地凭证（`session_id` 不是凭证）；上传图片必须实际解码校验并剥离 EXIF 后存入 `media_assets`。

---

## 4. Phase 1 必测验收清单

涉及核心状态、并发或持久化改动时，必须确保以下测试全部通过：
1. 双标签页并发提交同一词卡 `POST /vocab/{id}/review`（验证 `412` 与 `Idempotency-Key` `409`/重放）。
2. WebSocket 同一 `turn.commit` 重复发送（验证不重复调用模型与计轮）。
3. Coach 超时后在下一阶段迟到返回（验证仅补历史轮次反馈，不修改当前阶段与提示）。
4. REST `/end` 与 WS 轮次写回竞态（验证终态原子取消后台任务）。
5. Obsidian 导出落盘后崩溃重试（验证按 `content_sha256` 对账不覆盖重复文件）。
6. 存量含法语重音词卡迁移后执行 `VACUUM` 与 FTS5 `integrity-check (rank=1)`。
