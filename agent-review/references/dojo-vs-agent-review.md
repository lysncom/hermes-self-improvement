# Dojo vs Agent Review — 为什么弃用正则方案

## 背景

评估了正则驱动的 Dojo 类自检插件（⭐114），发现其核心缺陷后自建了 Agent Review。

## Dojo 的死穴

### 错误检测：纯正则匹配

```python
ERROR_PATTERNS = [
    r"(?i)error[:\s]",      # 匹配任何含 "error" 的输出
    r"(?i)timeout",          # 文件名里的 "timeout" 也算
    r"(?i)traceback",
    r"(?i)command not found",
    ...
]
```

**后果**：
- `search_files` 搜到一个叫 `service-timeout.md` 的文件 → Dojo 判为"search_files 失败"
- `skill_view` 返回内容含 "ERROR: has local skills!" → 判为 "skill_view 62.5% 成功率"
- 实际 89% 成功率的系统被报告成满是假错误

### 修复：自动瞎改

Dojo 的 fixer 不看上下文，直接基于工具名创建泛型 skill（"terminal-run skill"、"execute-code skill"）——这些 skill 对实际工作没有任何帮助。

### Demo 污染

`seed_demo_data.py` 直接往真实 `state.db` 注入假 session（source='dojo-seed'），跑完 demo 后必须手动清理，否则污染真实数据。

## Agent Review 的解决

| 维度 | Dojo | Agent Review |
|------|------|-------------|
| 错误检测 | 正则匹配，80% 误报 | LLM 阅读理解上下文 |
| 信号源 | 所有 tool output | 用户纠正信号（gold）→ 不满（silver）→ 工具报错（bronze） |
| 修复方式 | 自动造泛型 skill | 分析根因 → 建议 → 用户拍板 → 执行 |
| 输出 | 假数据仪表盘 | 可追溯 session_id 的具体建议 |
| 数据 | 污染 state.db | 只读，不写 |

## 首跑对比

**Dojo 首跑**（demo）：声称发现 8 个弱工具、4 个 skill gap → 自动创建 12 个毫无用处的泛型 skill

**Agent Review 首跑**（真实 21 session）：发现 4 次真纠正，全是远程主机操作翻车 → patch 了 1 个运维 skill（补充操作前核对主机铁律）

## 结论

Dojo 的设计思路（正则 + 自动修复）从根本上走错了方向。Agent 自分析必须用 LLM 理解上下文，不是模式匹配。Dojo 的唯一价值是它的重试循环计数——但那不需要一个独立系统。
