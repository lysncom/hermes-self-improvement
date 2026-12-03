"""
LLM 一致性检查 — 可选，需 OPENCODE_GO_API_KEY 或 DEEPSEEK_API_KEY 环境变量。
未配置时静默跳过。
"""
# 优先 OPENCODE_GO，回退 DEEPSEEK（向后兼容）
import os, json

LLM_KEY = os.environ.get("OPENCODE_GO_API_KEY") or os.environ.get("DEEPSEEK_API_KEY", "")
LLM_URL = (os.environ.get("OPENCODE_GO_BASE_URL") or os.environ.get("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")) + "/chat/completions"
LLM_MODEL = os.environ.get("LLM_MODEL", "deepseek-chat")


def check_consistency():
    """检查记忆库中是否有矛盾条目。需要 LLM。"""
    if not LLM_KEY:
        return None

    from db import get_conn
    conn = get_conn()
    rows = conn.execute(
        "SELECT id, classification, topic, content, importance FROM memories "
        "WHERE (archived IS NULL OR archived = 0) AND tier != 'dormant' "
        "ORDER BY importance DESC LIMIT 50"
    ).fetchall()
    conn.close()

    if len(rows) < 4:
        return None

    items = []
    for r in rows:
        items.append("[#{id}] [{cls}] {topic}: {content}".format(
            id=r['id'], cls=r['classification'],
            topic=r['topic'], content=r['content'][:120]))

    prompt = (
        "检查以下记忆条目是否有相互矛盾的地方。"
        "只报告明确的逻辑矛盾（如A说绝对不能X，B说可以X）。\n\n"
        "记忆列表：\n" + "\n".join(items) + "\n\n"
        "如果没有矛盾，回复 {\"no_conflicts\": true}。\n"
        "如果有矛盾，回复 {\"conflicts\": [{\"ids\": [id1, id2], \"reason\": \"原因\"}]}。\n"
        "只回复JSON，不要其他内容。"
    )

    try:
        import requests
        resp = requests.post(
            LLM_URL,
            headers={"Authorization": "Bearer " + LLM_KEY, "Content-Type": "application/json"},
            json={"model": LLM_MODEL, "messages": [{"role": "user", "content": prompt}],
                  "max_tokens": 300, "temperature": 0},
            timeout=30,
        )
        data = resp.json()
        content = data["choices"][0]["message"]["content"].strip()
        if content.startswith("```"):
            content = content.split("\n", 1)[1].rsplit("\n", 1)[0]
        result = json.loads(content)
        return result
    except Exception as e:
        print("  Consistency check failed: " + str(e)[:80])
        return None
