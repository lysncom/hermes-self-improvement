---
name: agent-review
description: >
  LLM-powered self-review system. Reads past session dialogues, uses
  language understanding (not regex) to find real mistakes, and
  auto-fixes by patching or creating skills. Purely LLM-driven — no
  dumb pattern matching.
version: 1.1.0
license: MIT
metadata:
  tags: [self-improvement, review, meta-agent, quality]
  category: agent-improvement
allowed-tools: Bash(python3:*) Read Write skill_manage session_search memory_search memory
---

# Agent Review — LLM 自分析改进系统

## 核心理念

Dojo 蠢在**用正则判断对错**。Agent Review 用 **LLM 自己读自己的对话**——只有 LLM 能理解上下文，区分"用户真的在纠正我"和"聊天中提了 error 这个词"。

## 命令

- `/review` — 跑完整 review 管线（分析 → 修复 → 报告）
- `/review dry` — 只分析出建议，不自动执行修复
- `/review report` — 只看最近的学习曲线

## 工作流

### Phase 1: 猎取信号 —— 找到值得看的 sessions

不要扫所有 session（浪费时间）。用 `session_search` 精准搜**高价值信号**：

```
搜用户纠正（gold signal）:
  "不对" "错了" "不是这个" "别乱动" "重来" "查什么查"
  "no," "wrong" "undo" "revert" "don't"

搜用户不满（silver signal）:
  "为什么" "怎么又" "还是不对" "算了" "不用了"
  "很绕" "太慢" "怎么搞的" "听不懂"

搜 agent 自认错误（platinum signal）⚠️ 优先级最高:
  搜 agent 自己说的话: "挂了" "坏消息" "搞崩了" "连不上" "死了" "💥"
  "Connection refused" "Job failed" "完全挂了" "只能通过.*面板"
  这是最高价值信号——agent 自己都承认翻车了，不看用户有没有纠正

搜 agent 挣扎（bronze signal）:
  搜 tool output 中的真实错误: "command not found" "ModuleNotFoundError"
  "Connection refused" "Traceback" "Permission denied"

额外技巧：单独搜 "不是" 往往命中大量噪音，但结合 session 上下文手动阅读时常能发现用户纠正
（如 "同一个位置，不是换了一边"）。如 gold/silver 零命中，转用 "不是" OR "没有" 做兜底搜，
然后人工逐条过滤。
```

每个搜索返回 3-5 条结果。去重（同一 session 多次命中只算一次）。

### Phase 2: 阅读理解 —— 仔细读对话

对每个候选 session，用 `session_search` 展开关键消息窗口（±10 条），**逐条判断**：

| 判断维度 | 具体问自己 |
|---------|-----------|
| 用户真在纠正吗？ | 是"你搞错了改一下"还是"顺便提一句"？ |
| 根因是什么？ | 缺 skill？现有 skill 指令不清？环境问题？我理解错了？ |
| 严重程度？ | 导致数据丢失/回滚 > 浪费多轮对话 > 小修正 |
| 可自动化修复吗？ | 能通过改 skill 解决？还是必须人工介入？ |

**关键原则**：
- 用户说"不对"但下一句就自己给了正确答案 → **gold signal**，记录他期望的正确做法
- 用户说"怎么又" → 说明是**反复犯的错**，优先级最高
- 同一类错误在不同 session 出现 → **系统性缺陷**，必须修

### Phase 3: 排名 + 修复

按 `频率 × 严重度` 排名。每个弱点分三类：

**A) 缺 skill → create**
用户反复要求做某件事，但没有对应 skill。分析对话中成功的做法，提炼成 skill。
```
skill_manage(action="create", name="...", content="...")
```

**B) 现有 skill 不够好 → patch**
某 skill 被加载后仍犯错。读当前 SKILL.md，找到缺失的步骤/警示，精准 patch。
```
skill_manage(action="patch", name="...", old_string="...", new_string="...")
```

**C) 非 skill 问题 → 记录**
环境问题（缺包、网络不通）、理解偏差等。记录到 report 但不自动操作。

### Phase 4: 学习曲线

⚠️ **路径注意**：`terminal()` 中 `~` 会解析为 profile 目录而非系统 home。请使用绝对路径：

```bash
python3 $AGENT_SKILLS_DIR/agent-review/scripts/metrics.py save --corrections N --fixes M
python3 $AGENT_SKILLS_DIR/agent-review/scripts/metrics.py history
```

### Phase 5: 报告

生成简洁的 Markdown 每日报告，发送到常用通知渠道：

```
🔍 Agent Review — 今日自检

📊 扫描了 34 个 session，深入分析了 5 个
👤 检测到 2 次用户纠正

🔧 自动修复:
  ✅ [patch] api-order-client — 补充了请求参数校验步骤
  ✅ [create] ssh-tunnel — 从对话提取的 SSH 隧道 skill

📝 建议手动处理:
  • 本地服务端口经常变，建议固定（不是 skill 问题）

📈 趋势: 本月纠正 8→5→2 🔽
```

**重要**：报告里的每一项都必须有**明确的 session 引用**（session_id），让用户能回溯验证。

## 自动运行（cron）

用 `/review auto` 设置每日凌晨 4:00 自动跑，只分析不自动修（等同 `/review dry`）。

在 SKILL.md 加载后，agent 自己调用 cronjob 创建：
```
cronjob(
  action="create",
  name="agent-review-nightly",
  schedule="0 4 * * *",
  prompt="运行 agent-review 完整管线。搜最近 24 小时 session，找用户纠正和 agent 错误，生成改进建议清单，发送到通知渠道。只建议不自动修（dry run）。",
  skills=["agent-review"]
)
```

用户看到报告后说"执行"才动手修。

## 参考资料

- `references/dojo-vs-agent-review.md` — Dojo 社区插件对比分析（为什么弃用正则方案）
- `references/spatial-reasoning-pitfall.md` — 人体照片分析中 viewer's right/left 的陷阱

## 辅助脚本

⚠️ `terminal()` 中 `~` 会解析为 profile 目录。以下使用绝对路径 `$AGENT_SKILLS_DIR/agent-review/scripts/`。

### fetch_sessions.py
```bash
python3 $AGENT_SKILLS_DIR/agent-review/scripts/fetch_sessions.py --days 7
```
返回最近 N 天每个 session 的摘要（id, source, message_count, tool_call_count, 首条用户消息）。用于过滤噪音 session。

### metrics.py
```bash
python3 $AGENT_SKILLS_DIR/agent-review/scripts/metrics.py save --corrections 3 --fixes 2
python3 $AGENT_SKILLS_DIR/agent-review/scripts/metrics.py history
```
存储和展示学习曲线。

## 修复落点指南

Agent Review 建议的修复分三种落点：

| 修复类型 | 落点 | 工具 | 示例 |
|:---|:---|:---|:---|
| 行为规则（"遇X先做Y"） | **SOUL.md** | patch(path=对应profile的SOUL.md) | 看图先确认左右侧 |
| 工作流/步骤缺陷 | **对应 skill** | skill_manage(action="patch") | 缺步骤、命令错了 |
| 环境/一次性理解偏差 | 报告里记，不动手 | — | Python 路径、端口变化 |

行为规则应该加到对应 Agent 的行为指令文件（如 `AGENTS.md` / `SOUL.md` / `CLAUDE.md`），不是系统 prompt。

## Multi-agent 部署

Agent Review 的 cron job 需要按 Agent 实例或工作区独立配置：

```
cronjob(
  action="create",
  name="agent-review-nightly",
  schedule="0 4 * * *",
  prompt="运行 Agent Review 完整管线...",
  skills=["agent-review"]
)
```

注意：不同 Agent 实例的指令文件不自动同步，修改一处不会自动覆盖其他 Agent。

## 不要做的事

- ❌ 不要正则匹配 error/timeout 字符串当错误
- ❌ 不要改 Agent 安装目录下的内置只读 skill
- ❌ 不要在没有用户纠正信号的 session 上浪费时间
- ❌ 不要自动执行 Phase 3 的修复（除非用户说"执行"或跑 /review 不带 dry）
- ❌ 报告不要列假数据，每条建议必须可追溯到具体 session
- ❌ 不要试图 patch 系统 prompt 的 hardcoded 段落
- ❌ 不要对「已报过但未修复」的问题静默。同一根因在不同 session 复现时，**必须上报为升级信号**（不是 SILENT），标注复发次数和上次建议的状态（待确认/已忽略/已修复失败）

## 升级规则

当发现的问题匹配之前已报告但未修复的 pattern 时：

1. **不是 SILENT**——复发本身就是新信号，说明此前的建议没被采纳或没解决问题
2. 输出时标注：
   - 复发次数：第 N 次
   - 上次建议落点：SOUL.md / skill / 其他
   - 上次建议状态：待确认 / 已执行但失效 / 未采纳
3. 复发 ≥3 次的 pattern：建议自动执行（不再等确认），并在报告中明确说明"已复发3次，建议自动执行"

**示例场景**：
- Day 1：agent review 建议在行为规则中补充「部署前检查规则」
- Day 3：同一错误复发，agent review 却返回 [SILENT]
- Day 4：第三次复发——连续三次「忘了执行预检脚本」
- 根因：SILENT 逻辑未区分「已修复的问题」和「已报告但未修复的问题」

## 实战经验总结

首次实战跑 21 个 session，产出了有用的发现：

### 信号质量分级

| 搜索词 | 命中质量 | 说明 |
|--------|:--:|------|
| "挂了" "坏消息" "搞崩了" "💥" | ⭐⭐⭐⭐ 最高 | Platinum — agent 自认翻车，不看用户有没有纠正 |
| "不对" "错了" "别乱动" | ⭐⭐⭐ 高 | Gold signal — 几乎全是真纠正 |
| "查什么查" | ⭐⭐⭐ 高 | 直接的用户纠正信号，非抱怨 |
| "为什么" "怎么又" | ⭐⭐ 中 | 混入大量普通提问，需二次筛选 |
| "感觉很绕" "干活很绕" | ⭐⭐⭐ 高 | 用户主动反馈，优先级最高 |
| "应该" | ⭐ 低 | 噪音太多，不建议单独用 |

### 中文歧义陷阱

"你"/"你自己" 在中文里是个雷区。用户说 "重启你自己网关" = 重启当前节点（Node-A），但我理解成 "去重启另一台主机（Node-B）" → 关掉了不该关的机器。

**规则**：涉及 `你`/`自己`/`这边` 等指代词的指令，必须确认目标机器。宁可多问一句。

### 现实比例

```
21 个 session → 5 个信号 → 4 个真纠正 → 1 个可通过 patch skill 修复
```

大多数纠正（~75%）不是 skill 缺陷，而是理解偏差或一次性问题。review 的价值在发现 pattern，不在每轮必出 patch。

## 进阶优化经验

按多天周期回溯时，常见高价值改进模式包括：

### Vision 空间推理陷阱

Vision 模型描述人体照片时写的 "viewer's right/left" 是拍照者视角，和患者自身左右相反。
我曾把 "right side of the neck (viewer's right)" 当成患者右侧新病灶，用户纠正"同一个位置，不是换了一边"。

**规则**（已写入行为准则）：涉及人体照片分析时，必须先和用户确认左右方向，不要直接下定位结论。

### 扫描窗口优化

每日 cron 扫 7 天 = 6 天重叠白扫。用户指出后改为 24 小时。手册中的 cron 示例已同步更新。

### 兜底搜索策略

当标准 gold signal 搜索（"不对"/"错了"等）零命中时，用 "不是" OR "没有" 做宽松兜底搜索，
手动过滤噪音。本次 review 的核心纠正（"同一个位置，不是换了一边"）就是通过这个方法发现的。

### 自认错误信号

用户冷静且不骂人时，Agent Review 的「用户纠正」信号完全失效。真正的高价值信号是 **agent 自己承认的错误**：

**案例**：测试服务器 SSH 端口改崩了（session `20260101_120000_example1`）。Agent 说「💥 坏消息——测试服务器 SSH 挂了」，用户回答「不影响代理吧」「明天再去吧」——全程没有纠正关键词。Agent Review 报告 0 纠正，但实际翻得很严重。

**根因**：Agent Review 只搜用户的话，不搜 agent 自己的话。agent 自认翻车 = 最高优先级的改进信号。

**修复**：Phase 1 已加入 platinum signal 搜索（搜 agent 自己说的 "挂了" "坏消息" "搞崩了" 等）。自认错误优先级高于用户纠正——用户不骂人时也能抓到。

### `~` 路径解析陷阱

`terminal()` 工具在部分 Agent 沙箱上下文中将 `~` 解析为子目录而非系统 home。SKILL.md 中 `python3 ~/.agent/skills/...` 会导致脚本找不到。已将所有脚本路径改为绝对路径 `$AGENT_SKILLS_DIR/agent-review/scripts/`。
