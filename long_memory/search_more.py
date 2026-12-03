"""搜索增强: 最近、注入、变更通知"""
from datetime import datetime, timedelta
from .db import get_conn, _touch_accessed

# ── 最近 ─────────────────────────────────────────────────────────────

def recent(category=None, source=None, limit=10):
    conn = get_conn()
    sql = "SELECT * FROM memories WHERE (archived IS NULL OR archived = 0)"
    params = []
    if category:
        sql += " AND classification = ?"
        params.append(category)
    if source:
        sql += " AND source = ?"
        params.append(source)
    sql += " ORDER BY created_at DESC LIMIT ?"
    params.append(limit)
    rows = conn.execute(sql, params).fetchall()
    conn.close()
    if rows:
        _touch_accessed([r['id'] for r in rows])
    if not rows:
        print("📭 还没有任何记忆")
        return
    for r in rows:
        exp = f" ⏰{r['expires_at']}" if r['expires_at'] else ""
        print(f"[#{r['id']}] {r['classification']}/{r['topic']} ★{r['importance']}{exp} — {r['created_at'][:16]}  [{r['source']}]")
        print(f"    {(r['content'] or '')[:100]}{'...' if r['content'] and len(r['content'])>100 else ''}")


# ── 重要摘要（注入用） ──────────────────────────────────────────────

def inject(limit=5):
    """输出紧凑格式的高重要性记忆，适合注入对话上下文"""
    conn = get_conn()
    rows = conn.execute("""
        SELECT * FROM memories
        WHERE tier = 'hot' AND (archived IS NULL OR archived = 0)
          AND (expires_at IS NULL OR expires_at = '' OR expires_at >= date('now'))
        ORDER BY importance DESC, created_at DESC LIMIT ?
    """, [limit]).fetchall()
    conn.close()
    if rows:
        _touch_accessed([r['id'] for r in rows])
    if not rows:
        print("📭 无 Hot 记忆可注入")
        return
    print("📌 Hot 记忆摘要:")
    for r in rows:
        exp = f" ⏰{r['expires_at']}" if r['expires_at'] else ""
        content = (r['content'] or '')[:120]
        print(f"  [{r['source']}] {r['classification']}/{r['topic']} ★{r['importance']}{exp}")
        print(f"    {content}")


# ── 最近变更通知 ──────────────────────────────────────────────────

def recent_changes(since_hours=24):
    """显示其他agent最近新增的记忆（通知用）"""
    since = (datetime.now() - timedelta(hours=since_hours)).strftime('%Y-%m-%d %H:%M:%S')
    conn = get_conn()
    rows = conn.execute("""
        SELECT source, COUNT(*) as cnt, MAX(created_at) as latest
        FROM memories WHERE created_at >= ?
        GROUP BY source ORDER BY cnt DESC
    """, [since]).fetchall()
    if not rows:
        print(f"📭 过去{since_hours}小时内没有新记忆")
        conn.close()
        return
    print(f"📢 过去{since_hours}小时内各来源新增记忆:")
    for r in rows:
        print(f"  [{r['source']}] {r['cnt']}条 (最新: {(r['latest'] or '?')[:16]})")
    
    # 显示具体条目
    print(f"\n--- 详情 ---")
    detail_rows = conn.execute("""
        SELECT * FROM memories WHERE created_at >= ?
        ORDER BY created_at DESC LIMIT 20
    """, [since]).fetchall()
    for r in detail_rows:
        print(f"[#{r['id']}] {r['classification']}/{r['topic']} ★{r['importance']} — {r['created_at'][:16]}  [{r['source']}]")
        print(f"    {(r['content'] or '')[:120]}")
    conn.close()


