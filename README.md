# Lang-Agent — 自主外语学习 Agent（英语 / 法语日常听说）

个人兴趣驱动的本地优先外语学习 Agent：围绕 **「真实生活记录 / 传图 → 提炼地道表达 → 有边界约束的受控口语对练 → FSRS 遗忘曲线复现」** 构建日常听说闭环，兼顾桌面 Web 端开箱即用体验与 `packs/` / `@register_input` 轻量化插件扩展。

## 核心文档

* 开发路线图：[docs/ROADMAP.md](./docs/ROADMAP.md)
* 详细技术规范（SQLite DDL / YAML / 接口 / 状态机）：[docs/DESIGN_SPEC.md](./docs/DESIGN_SPEC.md)
* 仓库工程与 Agent 协作规范：[AGENTS.md](./AGENTS.md)（Gemini CLI 入口：[GEMINI.md](./GEMINI.md)）

## 环境配置说明

* 本仓库位于独立子目录 `lang-agent/`，Git 版本控制仅作用于本子目录。
* 后端配置加载支持以**上级目录 `../.env` 作为默认值回退**（复用已有的 `LLM_API_KEY`、`LLM_MODEL_ID`、`LLM_BASE_URL`），同时可在当前目录放置 `.env`（已被 `.gitignore` 忽略）覆盖语音等专项配置，参考 [`.env.example`](./.env.example)。

## 分阶段计划概览

* **Phase 1（MVP）**：桌面端生活场景提炼 + 英/法语特性包 + 双轨受控口语演练房 + FSRS 与可视化记忆面板 + Obsidian 单向导出。
* **Phase 2**：基于 `@register_input` 扩展每日早报（$i+1$ 难度过滤）与科普视频字幕插件、笔记显式标记反馈与每周记忆反思。
* **Phase 3**：`mcp-bridge` 社区工具桥接、月度自主考核与成长对比档案。
* **Phase 4（备选）**：iOS / 移动端轻采集方案及大众化演进项。
