# Agent Long-Term Memory & Self-Improvement (Legacy Repo)

> **本项目已升级并迁移至通用仓库：[lysncom/agent-long-memory](https://github.com/lysncom/agent-long-memory)**
>
> 本仓库最早作为 Hermes 的长期记忆与自检原型而建，现已演进为**不限于 Hermes** 的通用长期记忆系统——支持 **Antigravity、Codex、Claude Code、Gemini CLI、Hermes、Cursor** 等任意 AI Agent，并新增**多端保守式 SQLite 同步（`sync/`）**与**即插即用 Agent Skills（`skills/`）**。
>
> 请前往新仓库获取最新代码与文档：👉 **https://github.com/lysncom/agent-long-memory**

---

## 演进说明 / What Changed

- **从单一 Agent 到全 Agent 通用**：不再耦合 Hermes 目录结构或特定 Profile，通过 `AGENT_MEMORY_DB` / `--db` 与 `--source` 参数适配任意 Agent。
- **零外部依赖核心**：Python 3.10+ 标准库 `sqlite3` + FTS5 混合检索开箱即用；`numpy` + `fastembed` 作为可选向量增强。
- **跨设备同步与同步安全归档**：支持桌面端 / NAS / 服务器间快照事务合并与软归档去重。
- **通用 Skill 封装**：提供可直接安装到各类 AI Agent 的 `SKILL.md` 模板与无依赖读写脚本。

## 本仓库目录（已脱敏维护）

```text
hermes-self-improvement/
├── long_memory/    # 核心 SQLite + FTS5 长期记忆模块（已通用化、移除私有配置）
├── agent-review/   # LLM 驱动的 Agent 自检改进工作流（已脱敏）
├── requirements.txt
└── README.md
```

## License

MIT
