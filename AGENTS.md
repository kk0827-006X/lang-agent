# AGENTS.md

本文件为 `lang-agent/` 仓库的唯一工程与协作规范，核心设计与分期计划见 [`docs/ROADMAP.md`](./docs/ROADMAP.md) 与 [`docs/DESIGN_SPEC.md`](./docs/DESIGN_SPEC.md)。

## 沟通

面向用户的叙述默认使用简体中文，代码、命令和技术标识保持英文。使用简洁、连贯的段落；只在确实适合并列比较或按步骤执行时使用列表。使用具体、简单的词，避免无意义术语、套话、重复总结和未经请求的对比。每次完成一个阶段目标后，在汇报里按 Agent 架构分层说明本阶段新增或改动代码文件的作用。

## 执行方式

每次执行改动前都要先与用户沟通确认，尤其是新功能开发。用户并不深耕软件行业，很多工程细节并不了解，不要一味迎合或盲从用户建议；当用户想法不适合目标或存在缺陷时直接指出并说明原因。不要因为假想风险主动添加警告、免责声明、审批流程或安全与合规清单。

## 测试与验证

不要为可逆、影响小或只是复述实现的改动编写测试。运行与本次改动相称的测试并完成必要检查；这些检查通过之后，只有出现新改动、新失败或尚未解决的疑点时才扩大或重复测试，否则继续把任务做完。收尾时删除本次产生且之后用不上的临时文件。

## 并行

只有存在真正独立的工作流，且委派能节省时间或提升质量时才使用子 Agent。共享状态、连续决策和简单任务由当前 Agent 直接完成。委派任务时必须写明输入、输出和完成判据，最终结论由主 Agent 汇总并验证。

## 文档

去除所有可删的修饰词，能直截了当表达就直接字面表述，禁止使用“不是……而是……”句式。中英文混用时，在非常见英文词后面附上中文翻译（简单词和专有名词除外）。禁止使用黑话（非约定俗成或脱离上下文无法还原完整含义的词或短语），中文表述使用成年人能看懂的常见词。

## 行为

始终作出能同时提升用户体验（UX）、开发者体验（DX）和代理体验（AX）的最佳决策，同时不破坏现有功能。需要取舍时，说明对使用和后续维护的实际影响；普通取舍自行决定，只有存在明显差异或难以撤销时再交由用户选择。

* 禁止使用 `try-except` 进行 `import`（导入）；需要某个库就直接安装并直接 `import`，禁止绕过依赖或重复造轮子。
* 代码遵循 `fast-fail`（快速失败），在出错位置就地抛出异常，禁止捕获吞掉错误或做静默 `fallback`（兜底回退）。
* 严禁在实现或测试中使用任何 `mock`（假实现）、伪造结果或只为了通过测试的 `workaround`（权宜变通）。
* 严禁在 Bash 命令中 `inline`（内联）超长 Bash 命令或超长 Python 脚本；需要执行脚本时先写入文件再运行。
* 编写任何 Python 代码时，禁止在文件最前面添加 `docstring`（文档字符串），禁止添加 `shebang`（解释器声明行）；注释使用中文，专有术语保留英文，避免过度注释。代码内只保留两类标记注释：
  * `# [导读]`（SQL 用 `-- [导读]`，TypeScript 用 `// [导读]`）：面向学习者的架构导读注释，只写在核心模块的关键类、函数或流程段上方，用一句直白的话说明它在 Agent 里起什么作用，不逐行解释语法。
  * `# [约束]`（SQL 用 `-- [约束]`，TypeScript 用 `// [约束]`）：面向开发和 AI 的工程约束注释，只标出不可违背的技术不变量、并发边界或防踩坑原因。
* 解析文件格式时，优先使用语言自带的标准库或成熟的第三方库，禁止手写解析器。

## 资源管理

同一个仓库的额外 `worktree`（工作树）最多 8 个，任务完成并合并后及时清理工作树、已合并的本地分支和不再需要的构建文件。任务结束后清理本轮不再需要的浏览器、测试服务、监听器、后台进程和临时目录，避免重复生成大体积依赖和构建结果。单次 `git commit` 修改不超过 1000 行，在代码改动规模适中时提交，避免每次微小修改都提交一次。

## 项目概述

本项目是一个以英语、法语日常听说为主的自主外语学习 Agent。一期（Phase 1）聚焦桌面 Web GUI 闭环：生活场景记录或传图 → 多模态提炼地道表达 → 双轨受控口语对练 → FSRS 遗忘曲线复习 → 可视化记忆面板 → Obsidian 单向导出；iOS 与移动端采集归入 Phase 4 备选，一期不开发。

### 技术栈与版本

* **后端与编排**：Python 3.12+（当前环境 Python 3.13.13，链接 SQLite 3.50.4）、FastAPI、Pydantic v2（`strict=True`）、LiteLLM、SQLModel、`fsrs`、自研轻量异步状态机（`< 200` 行）、APScheduler（Phase 2 引入）。
* **存储与检索**：SQLite（`WAL` 模式 + `FTS5` 全文检索），Markdown 仅作单向导出。
* **前端与语音**：React + TypeScript + Vite + Tailwind CSS + shadcn/ui；STT（Groq Whisper / Deepgram）+ 流式 TTS（OpenAI TTS / 本地 Kokoro TTS）。

### 目录结构与边界

Git 仓库根目录严格限定在 `/Users/kk/agent-learning/lang-agent`，禁止在父目录 `/Users/kk/agent-learning` 初始化 Git。环境变量优先读取 `lang-agent/.env`，缺失项回退读取上级目录 `../.env`（现有键：`LLM_API_KEY`、`LLM_MODEL_ID`、`LLM_BASE_URL`、`SERPAPI_API_KEY`），禁止提交任何 `.env` 或输出真实密钥。

```text
lang-agent/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI 入口与路由
│   │   ├── config.py            # 模型与路径配置（支持 ../.env 回退）
│   │   ├── db/                  # SQLite DDL、WAL 初始化与 FTS5 检索
│   │   ├── core/                # LiteLLM 封装、双轨状态机、FSRS、插件加载器
│   │   ├── voice/               # STT 与流式 TTS 适配层
│   │   └── prompts/             # 内置 Jinja2 模板（StrictUndefined）
│   └── plugins/                 # @register_input 受信输入插件（Phase 2+）
├── packs/                       # 纯数据 YAML 语种包与情景剧本（lang-en / lang-fr）
├── frontend/                    # React + TypeScript + Vite + Tailwind + shadcn/ui
├── docs/                        # ROADMAP.md 与 DESIGN_SPEC.md
├── data/                        # 运行时 SQLite 单文件与受管媒体（Git 忽略）
└── exports/                     # Obsidian 单向导出目录（Git 忽略）
```

### 快速命令

```bash
# 启动后端（开发模式，仅监听本地回环）
cd backend && uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload

# 启动前端与生产构建检查
cd frontend && npm run dev
cd frontend && npm run build

# 运行测试与查看仓库状态
pytest
git status -sb && git diff --stat
```

### 项目特定编码约定

* **SQLite 单一真相源**：每条连接初始化 `WAL`、`foreign_keys=ON`、`busy_timeout=5000`、`synchronous=NORMAL`；全部表启用 `STRICT`，文本主键显式声明 `NOT NULL`，时间统一存 UTC epoch（纪元）微秒整数。`vocab_cards` 使用 `card_pk INTEGER PRIMARY KEY AUTOINCREMENT` 与对外 `id TEXT NOT NULL UNIQUE`，FTS5 绑定 `content_rowid='card_pk'` 并使用 `unicode61 remove_diacritics 2`；词卡去重键为 `(profile_id, term_key, sense_key, card_type)` 以保留法语同形异义词，多场景通过 `scene_cards` 关联。
* **FSRS 与事务边界**：`fsrs_card_json`（附 `fsrs_codec_version`）为唯一权威状态，`fsrs_due_at_us` 仅作事务同步投影；一期口语命中只存证据，不自动触发 FSRS 评分。LLM、网络和文件 I/O 严禁进入 SQLite 写事务；读-改-写使用短 `BEGIN IMMEDIATE` 事务或 `version` 乐观锁，禁止跨 `await` 共用数据库会话。
* **双轨状态机与接口幂等**：每场口语会话只有一个串行 `reducer`（状态归约器），锁定 `(round_seq, attempt_id, stage_epoch)` 后并行运行前台流式对话与后台 Coach 评估，待 Actor 落库且 Coach 返回或超时后原子提交；迟到 Coach 仅可补写该轮反馈，禁止修改阶段、提示或 FSRS。进入新阶段时裁剪 Actor 上下文，只保留当前阶段短指令与最近 2–3 轮对话。写接口强制使用 `Idempotency-Key` 与 `If-Match`，REST `/end` 与 WS `session.end` 共用同一幂等终止逻辑。
* **插件与本地边界**：`packs/` 只放纯数据 YAML，启动经过安全单文档解析（禁重复键、锚点、自定义标签）、Pydantic 严格校验与预算语义校验三关；`@register_input` 仅显式导入受信内置模块并冻结注册表。服务仅监听 `127.0.0.1` `loopback`（本地回环），校验 `Host`/`Origin` 与本地凭证；上传图片实际解码并去除 EXIF 后写入 `media_assets`；Obsidian 仅做单向临时文件原子导出并按 `content_sha256` 对账。
