"""情景记忆与关联: 事件时间线、记忆关联"""
from collections import defaultdict
from datetime import datetime
from .db import get_conn

# ── 情景记忆（事件时间线）──────────────────────────────────────────

def _show_timeline(scored_items, window_days=30):
    """从搜索结果中提取事件链：同 topic 且时间接近的记忆串成时间线"""
    from collections import defaultdict
    topic_groups = defaultdict(list)
    for r, s in scored_items:
        topic_groups[r['topic']].append((r, s))

    for topic, items in topic_groups.items():
        if len(items) < 2:
            continue
        # 按时间排序
        items.sort(key=lambda x: x[0]['created_at'] or '')
        # 检查时间跨度是否在窗口内
        first = items[0][0]['created_at'] or ''
        last = items[-1][0]['created_at'] or ''
        try:
            d1 = datetime.strptime(first[:10], '%Y-%m-%d')
            d2 = datetime.strptime(last[:10], '%Y-%m-%d')
            if (d2 - d1).days > window_days:
                continue
        except (ValueError, TypeError):
            continue
        # 显示时间线
        print(f"\n📅 事件时间线: {topic}")
        for r, s in items:
            date_str = (r['created_at'] or '')[:10]
            snippet = (r['content'] or '')[:80]
            print(f"   {date_str}  [#{r['id']}] {snippet}{'...' if r['content'] and len(r['content'])>80 else ''}")

def events(topic=None, window_days=30, limit=20):
    """全局扫描事件链：找出所有有 2+ 条记录且时间接近的话题"""
    conn = get_conn()
    rows = conn.execute("""
        SELECT topic, COUNT(*) as cnt, MIN(created_at) as first, MAX(created_at) as last
        FROM memories WHERE (archived IS NULL OR archived = 0)
        GROUP BY topic HAVING cnt >= 2
        ORDER BY first DESC LIMIT ?
    """, [limit]).fetchall()

    found = 0
    for r in rows:
        try:
            d1 = datetime.strptime(r['first'][:10], '%Y-%m-%d')
            d2 = datetime.strptime(r['last'][:10], '%Y-%m-%d')
            span = (d2 - d1).days
        except (ValueError, TypeError):
            continue
        if span > window_days:
            continue

        items = conn.execute("""
            SELECT id, content, created_at, importance, source
            FROM memories WHERE topic=? AND (archived IS NULL OR archived = 0)
            ORDER BY created_at
        """, [r['topic']]).fetchall()

        if topic and topic not in r['topic']:
            continue

        found += 1
        print(f"\n📅 {r['topic']} ({r['cnt']}条, {span}天)")
        for it in items:
            snippet = (it['content'] or '')[:80]
            print(f"   {(it['created_at'] or '')[:10]}  [#{it['id']}] ★{it['importance']}  {snippet}{'...' if it['content'] and len(it['content'])>80 else ''}")

    conn.close()

    if not found:
        print("📭 没有发现事件链（至少 2 条同一话题且时间接近的记忆）")



def link_memories(mid1, mid2):
    """关联两条记忆"""
    conn = get_conn()
    try:
        both_exist = True
        for mid, other in [(mid1, mid2), (mid2, mid1)]:
            row = conn.execute("SELECT related_to FROM memories WHERE id=?", [mid]).fetchone()
            if not row:
                print(f"❌ 记忆 #{mid} 不存在")
                both_exist = False
                continue
            related = row['related_to'] or ''
            ids = [x.strip() for x in related.split(',') if x.strip()]
            if str(other) not in ids:
                ids.append(str(other))
                conn.execute("UPDATE memories SET related_to=?, updated_at=datetime('now','localtime') WHERE id=?",
                            [','.join(ids), mid])
        conn.commit()
        if both_exist:
            print(f"🔗 已关联 #{mid1} ↔ #{mid2}")
    finally:
        conn.close()


def unlink_memories(mid1, mid2):
    """解除关联"""
    conn = get_conn()
    both_exist = True
    for mid, other in [(mid1, mid2), (mid2, mid1)]:
        row = conn.execute("SELECT related_to FROM memories WHERE id=?", [mid]).fetchone()
        if not row:
            print(f"⚠️ 记忆 #{mid} 不存在，无法解除关联")
            both_exist = False
            continue
        related = row['related_to'] or ''
        ids = [x.strip() for x in related.split(',') if x.strip() and x.strip() != str(other)]
        conn.execute("UPDATE memories SET related_to=?, updated_at=datetime('now','localtime') WHERE id=?",
                    [','.join(ids), mid])
    conn.commit()
    conn.close()
    if both_exist:
        print(f"🔓 已解除 #{mid1} ↔ #{mid2}")


def get_related(mid, depth=1):
    """获取关联记忆（递归，depth 控制深度）"""
    conn = get_conn()
    visited = {mid}
    queue = [mid]
    results = []
    
    for _ in range(depth + 1):
        next_queue = []
        for current in queue:
            row = conn.execute("SELECT * FROM memories WHERE id=?", [current]).fetchone()
            if not row:
                continue
            related = row['related_to'] or ''
            for rid in related.split(','):
                rid = rid.strip()
                if not rid:
                    continue
                try:
                    nid = int(rid)
                except ValueError:
                    continue
                if nid not in visited:
                    visited.add(nid)
                    next_queue.append(nid)
        
        if not next_queue:
            break
        # Fetch all newly discovered
        for nid in next_queue:
            r = conn.execute("SELECT * FROM memories WHERE id=?", [nid]).fetchone()
            if r:
                results.append(dict(r))
        queue = next_queue
    
    conn.close()
    return results


def show_related(mid, depth=1):
    """显示关联记忆"""
    conn = get_conn()
    main = conn.execute("SELECT * FROM memories WHERE id=?", [mid]).fetchone()
    if not main:
        print(f"❌ 记忆 #{mid} 不存在")
        conn.close()
        return

    print(f"\n🔗 记忆 #{mid} [{main['classification']}] {main['topic']}")
    print(f"   {'─' * 50}")

    # 1) related_to 字段（旧的 CSV 关联）
    related_ids = []
    if main['related_to']:
        for rid in main['related_to'].split(','):
            rid = rid.strip()
            if rid and rid.isdigit():
                related_ids.append(int(rid))

    if related_ids:
        print(f"\n📎 直接关联 ({len(related_ids)} 条):")
        for rid in related_ids:
            r = conn.execute("SELECT id, classification, topic, content, importance, created_at "
                           "FROM memories WHERE id=?", [rid]).fetchone()
            if r:
                snippet = (r['content'] or '')[:80]
                print(f"  [#{r['id']}] {r['classification']}/{r['topic']} ★{r['importance']}")
                print(f"     {snippet}{'...' if r['content'] and len(r['content'])>80 else ''}")

    # 2) memory_links 图谱关联
    from graph import get_links
    links = get_links(mid)
    all_linked = set()

    for lk in links.get('outgoing', []) + links.get('incoming', []):
        other_id = lk.get('target_id') if lk.get('source_id') == mid else lk.get('source_id')
        if other_id and other_id not in related_ids:
            all_linked.add(other_id)

    if all_linked:
        print(f"\n🕸️ 图谱关联 ({len(all_linked)} 条):")
        for oid in sorted(all_linked):
            r = conn.execute("SELECT id, classification, topic, content, importance "
                           "FROM memories WHERE id=?", [oid]).fetchone()
            if r:
                snippet = (r['content'] or '')[:80]
                print(f"  [#{r['id']}] {r['classification']}/{r['topic']} ★{r['importance']}")
                if snippet:
                    print(f"     {snippet}{'...' if r['content'] and len(r['content'])>80 else ''}")

    # 3) 递归深度关联
    if depth > 1:
        deep = get_related(mid, depth=depth)
        if deep:
            print(f"\n🔍 深度 {depth} 关联 ({len(deep)} 条):")
            for r in deep:
                snippet = (r.get('content', '') or '')[:80]
                print(f"  [#{r['id']}] {r.get('classification','?')}/{r.get('topic','?')} ★{r.get('importance','?')}")
                if snippet:
                    print(f"     {snippet}{'...' if r.get('content') and len(r.get('content','') or '')>80 else ''}")

    if not related_ids and not all_linked and not (depth > 1 and get_related(mid, depth=depth)):
        print("\n📭 无关联记忆")
    conn.close()

