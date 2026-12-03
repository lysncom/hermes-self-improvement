"""
Persona 画像生成器 — 从 long_memory 提取用户画像。

零 LLM 调用：纯粹的 SQL 聚合 + Markdown 格式化。
Agent 写记忆时已完成"理解"，这里只需要归类呈现。
"""
import os, sys
from datetime import datetime

# long_memory 路径
_p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _p not in sys.path:
    sys.path.insert(0, _p)
from .db import get_conn

# Output Markdown profile path (override via AGENT_PERSONA_MD)
USER_MD = os.path.expanduser(os.environ.get("AGENT_PERSONA_MD", "~/.agent-memory/USER.md"))

# 哪些分类算是"用户画像相关"
_PERSONA_CLASSES = ("user", "preference", "rule", "workflow", "decision")

def generate_persona() -> str:
    """从 long_memory 生成结构化用户画像"""
    conn = get_conn()
    sections = {}

    for cls in _PERSONA_CLASSES:
        rows = conn.execute(
            "SELECT topic, content, importance, created_at FROM memories "
            "WHERE classification = ? AND (archived IS NULL OR archived = 0) "
            "ORDER BY importance DESC, created_at DESC LIMIT 15",
            [cls]
        ).fetchall()
        if rows:
            sections[cls] = rows

    conn.close()

    if not sections:
        return ""

    # 分类中文名
    labels = {
        "user": "用户特征",
        "preference": "操作偏好",
        "rule": "规则约束",
        "workflow": "工作习惯",
        "decision": "重要决策",
    }

    lines = []
    for cls in _PERSONA_CLASSES:
        if cls not in sections:
            continue
        label = labels.get(cls, cls)
        lines.append(f"## {label}")
        for r in sections[cls]:
            content = r['content'][:200]
            lines.append(f"- {content}")
        lines.append("")

    # 加上生成时间
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    lines.append(f"*由 long_memory 自动生成 · {now} · {sum(len(v) for v in sections.values())} 条记忆*")

    return "\n".join(lines)


def write_persona(markdown: str):
    """写入用户画像 Markdown 文件（默认 ~/.agent-memory/USER.md）。保留已有的手动内容，追加自动生成部分。"""
    if not markdown:
        return
    os.makedirs(os.path.dirname(USER_MD), exist_ok=True)

    # 读取旧内容（手动写的部分）
    old = ""
    if os.path.exists(USER_MD):
        with open(USER_MD, "r", encoding="utf-8") as f:
            old = f.read()

    # 去掉旧的自动生成部分：从第一个 "---" 分隔符开始到末尾
    separator = "\n\n---\n\n"
    if separator in old:
        old = old[: old.index(separator)].rstrip()

    # 拼接：旧手动内容 + 分隔 + 新自动内容
    parts = [p.strip() for p in (old, markdown) if p.strip()]
    final = "\n\n---\n\n".join(parts)

    with open(USER_MD, "w", encoding="utf-8") as f:
        f.write(final)


def run():
    """CLI 入口"""
    persona = generate_persona()
    if persona:
        write_persona(persona)
        print(f"画像已生成 ({len(persona)} 字符) → {USER_MD}")
        # 打印摘要
        print("\n--- 画像预览（前 300 字）---")
        print(persona[:300])
    else:
        print("无画像相关记忆")


if __name__ == "__main__":
    run()
