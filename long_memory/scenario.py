"""
L2 场景聚合引擎 — 把碎片记忆自动聚合成场景块

算法：
  1. 按 classification 分组
  2. 组内按 topic 关键词重叠度聚类
  3. 知识图谱关联已连通的记忆自动归入同场景
  4. 可选 LLM 提炼场景摘要
"""
import sys, os, re, json, sqlite3
from collections import Counter, defaultdict
from datetime import datetime

_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent not in sys.path:
    sys.path.insert(0, _parent)
from .db import get_conn, ALLOWED_CLASSIFICATIONS
from .core import _touch_accessed

# 停用词，提取关键词时过滤
STOPWORDS = {'the','a','an','is','are','was','were','of','in','on','at','to','for','and','or','not','with','from','by','as','but','if','the','be','has','have','had','do','does','did','will','would','can','could','may','might','should','shall','this','that','these','those','it','its','we','you','they','he','she','me','him','her','us','them','my','your','his','our','their'}

def extract_keywords(text, min_len=3, max_keywords=8):
    """从文本中提取关键词"""
    words = re.findall(r'[a-zA-Z_]{3,}|[\u4e00-\u9fff]{2,}', text.lower())
    # 过滤停用词和太短的
    keywords = [w for w in words if w not in STOPWORDS and len(w) >= min_len]
    # 取频率最高的
    counter = Counter(keywords)
    return [w for w, _ in counter.most_common(max_keywords)]

def keyword_overlap(kw1, kw2):
    """计算两组关键词的重叠度 (0-1)"""
    if not kw1 or not kw2:
        return 0
    common = len(set(kw1) & set(kw2))
    total = len(set(kw1) | set(kw2))
    return common / total if total > 0 else 0

def cluster_memories(memories, threshold=0.25):
    """
    将记忆按关键词重叠度聚类
    使用简单的贪心聚类：每个记忆尝试加入已有聚类，如果不匹配则新建
    """
    clusters = []  # [{memories: [...], keywords: set}]
    
    for mem in memories:
        mem_kw = set(mem.get('_keywords', []))
        mem_text = (mem.get('topic', '') + ' ' + (mem.get('content', '') or '')).lower()
        best_cluster = None
        best_score = 0
        
        for ci, cluster in enumerate(clusters):
            cluster_kw = cluster['keywords']
            score = keyword_overlap(mem_kw, cluster_kw)
            
            # 额外：检查文本级别的重叠（话题词频）
            cluster_text = cluster.get('_text_pool', '')
            if cluster_text:
                text_words = set(re.findall(r'[\u4e00-\u9fff]{2,}', mem_text))
                cluster_words = set(cluster['_text_keywords'])
                text_overlap = len(text_words & cluster_words) / max(len(text_words | cluster_words), 1)
                score = max(score, text_overlap)
            
            if score > best_score:
                best_score = score
                best_cluster = ci
        
        if best_score >= threshold:
            clusters[best_cluster]['memories'].append(mem)
            clusters[best_cluster]['keywords'] |= mem_kw
            clusters[best_cluster]['_text_keywords'] |= set(re.findall(r'[\u4e00-\u9fff]{2,}', mem_text))
        else:
            clusters.append({
                'memories': [mem],
                'keywords': mem_kw,
                '_text_keywords': set(re.findall(r'[\u4e00-\u9fff]{2,}', mem_text)),
            })
    
    return clusters

def _get_graph_neighbors(conn, memory_id):
    """通过知识图谱获取关联记忆"""
    rows = conn.execute("""
        SELECT DISTINCT CASE WHEN source_id = ? THEN target_id ELSE source_id END as neighbor_id
        FROM memory_links WHERE source_id = ? OR target_id = ?
    """, [memory_id, memory_id, memory_id]).fetchall()
    return [r['neighbor_id'] for r in rows]

def generate_scenario_name(cluster):
    """根据聚类内容生成简洁的场景名"""
    topics = [m.get('topic', '') for m in cluster['memories']]
    classifications = [m.get('classification', '') for m in cluster['memories']]
    cat = Counter(classifications).most_common(1)[0][0] if classifications else 'general'
    n = len(cluster['memories'])
    
    # 策略1: 找最频繁的中文关键词中的最短有意义的词 (2-4字)
    chinese_kw = [k for k in cluster['keywords'] if re.match(r'^[\u4e00-\u9fff]{2,6}$', k)]
    if chinese_kw:
        # 按频率排序，取频率最高且长度适中的
        kw_counter = Counter()
        for m in cluster['memories']:
            text = (m.get('topic', '') + ' ' + (m.get('content', '') or ''))
            for k in chinese_kw:
                if k in text:
                    kw_counter[k] += 1
        if kw_counter:
            best = kw_counter.most_common(1)[0][0]
            return f"{best}"

    # 策略2: 找最长的 topic 中包含的有意义前缀
    main_topic = max(topics, key=len)
    # 尝试提取冒号/破折号前的内容
    for sep in ['：', ' - ', ': ', ' — ']:
        if sep in main_topic:
            main_topic = main_topic.split(sep)[0].strip()
            break
    # 截断
    if len(main_topic) > 20:
        main_topic = main_topic[:20]
    return main_topic

def generate_scenario_description(cluster, use_llm=False):
    """生成场景描述（简单拼接或用LLM提炼）"""
    n = len(cluster['memories'])
    topics = list(set(m.get('topic', '') for m in cluster['memories']))
    keywords = ', '.join(sorted(cluster['keywords'], key=len, reverse=True)[:5])
    
    if use_llm:
        # TODO: 调用 DeepSeek 提炼摘要
        return f"包含 {n} 条相关记忆，涵盖: {', '.join(topics[:5])}{'...' if len(topics) > 5 else ''}\n关键词: {keywords}"
    else:
        # 无 LLM 版本：拼接话题+关键词
        main_topics = ', '.join(topics[:3])
        return f"此场景聚合了 {n} 条记忆，主要涉及: {main_topics}{'等' if len(topics) > 3 else ''}\n关键主题词: {keywords}"

def build_scenarios(threshold=0.25, min_cluster_size=3, dry_run=False, use_llm=False):
    """
    主入口：扫描记忆库，自动构建场景
    
    Args:
        threshold: 关键词重叠阈值 (0-1)，越高越严格
        min_cluster_size: 最小聚类大小，低于此不计入场景
        dry_run: 只预览不写入
        use_llm: 是否用LLM提炼摘要
    """
    conn = get_conn()
    
    # 获取所有非归档记忆
    memories = conn.execute("""
        SELECT *, COALESCE(confidence, 0.7) as confidence
        FROM memories 
        WHERE archived = 0 OR archived IS NULL
        ORDER BY importance DESC, created_at DESC
    """).fetchall()
    
    print(f"📊 扫描 {len(memories)} 条记忆...")
    
    # 为每条记忆提取关键词
    mem_list = []
    for m in memories:
        text = (m['topic'] or '') + ' ' + (m['content'] or '')
        kw = extract_keywords(text)
        mem_dict = dict(m)
        mem_dict['_keywords'] = kw
        mem_list.append(mem_dict)
    
    # 按 classification 分组
    by_class = defaultdict(list)
    for m in mem_list:
        by_class[m['classification']].append(m)
    
    all_scenarios = []
    
    for cla, mems in by_class.items():
        if len(mems) < min_cluster_size:
            continue
        
        clusters = cluster_memories(mems, threshold)
        
        for ci, cluster in enumerate(clusters):
            if len(cluster['memories']) < min_cluster_size:
                continue
            
            name = generate_scenario_name(cluster)
            desc = generate_scenario_description(cluster, use_llm=use_llm)
            kw_str = ','.join(sorted(cluster['keywords'], key=len, reverse=True)[:10])
            importance = max(m['importance'] for m in cluster['memories'])
            
            all_scenarios.append({
                'name': name,
                'cluster': cluster,
                'classification': cla,
                'keywords': kw_str,
                'importance': importance,
                'count': len(cluster['memories']),
                'description': desc,
            })
    
    if dry_run:
        print(f"\n🔍 预览 {len(all_scenarios)} 个场景:\n")
        for s in all_scenarios:
            print(f"  📦 {s['name']} ({s['classification']}, {s['count']}条 ★{s['importance']})")
            for m in s['cluster']['memories']:
                print(f"    - [#{m['id']}] {m['topic']}")
            print(f"    关键词: {s['keywords'][:80]}")
            print(f"    {s['description'][:100]}")
            print()
        return all_scenarios
    
    # 写入数据库
    # 先清空旧场景（全量重建）
    conn.execute("DELETE FROM scenario_items")
    conn.execute("DELETE FROM scenarios")
    
    created = 0
    for s in all_scenarios:
        cursor = conn.execute(
            "INSERT INTO scenarios (name, description, keywords, importance, source, memory_count) VALUES (?,?,?,?,?,?)",
            (s['name'], s['description'], s['keywords'], s['importance'], 'auto', s['count'])
        )
        sid = cursor.lastrowid
        
        for m in s['cluster']['memories']:
            # 计算相关度：重要性 + 关键词匹配度
            relevance = (m['importance'] / 5.0) * 0.5 + 0.5  # 0.6-1.0
            conn.execute(
                "INSERT OR IGNORE INTO scenario_items (scenario_id, memory_id, relevance_score) VALUES (?,?,?)",
                (sid, m['id'], round(relevance, 2))
            )
        created += 1
    
    conn.commit()
    conn.close()
    
    print(f"\n✅ 构建完成: {created} 个场景，覆盖 {sum(s['count'] for s in all_scenarios)} 条记忆")
    return all_scenarios


def list_scenarios(source=None, min_items=0):
    """列出所有场景"""
    conn = get_conn()
    try:
        sql = "SELECT * FROM scenarios WHERE 1=1"
        params = []
        if source:
            sql += " AND source = ?"
            params.append(source)
        if min_items > 0:
            sql += " AND memory_count >= ?"
            params.append(min_items)
        sql += " ORDER BY importance DESC, memory_count DESC"
        
        rows = conn.execute(sql, params).fetchall()
        
        if not rows:
            print("📭 暂无场景")
            return []
        
        print(f"📦 共有 {len(rows)} 个场景:\n")
        for r in rows:
            print(f"  [S#{r['id']}] {r['name']} ★{r['importance']} ({r['memory_count']}条)")
            print(f"    关键词: {(r['keywords'] or '')[:80]}")
            desc = (r['description'] or '')[:120]
            print(f"    {desc}")
            print()
        return rows
    finally:
        conn.close()


def show_scenario(sid):
    """展示一个场景的详细信息"""
    conn = get_conn()
    try:
        sc = conn.execute("SELECT * FROM scenarios WHERE id=?", [sid]).fetchone()
        if not sc:
            print(f"❌ 场景 #{sid} 不存在")
            return
        
        items = conn.execute("""
            SELECT m.*, si.relevance_score
            FROM scenario_items si
            JOIN memories m ON si.memory_id = m.id
            WHERE si.scenario_id = ?
            ORDER BY m.importance DESC, si.relevance_score DESC
        """, [sid]).fetchall()
        
        print(f"\n📦 场景: {sc['name']} ★{sc['importance']}")
        print(f"   记忆数: {sc['memory_count']}  创建: {(sc['created_at'] or '')[:16]}")
        print(f"   关键词: {(sc['keywords'] or '')[:100]}")
        print(f"   描述: {(sc['description'] or '')[:200]}")
        print(f"\n   包含记忆:")
        for m in items:
            conf = m['confidence'] if m['confidence'] is not None else 0.7
            rel = m['relevance_score']
            print(f"   [#{m['id']}] ★{m['importance']} rel={rel:.2f} 🎯{conf:.1f}  {m['topic']}")
            if m['content']:
                print(f"        {(m['content'] or '')[:100]}{'...' if m['content'] and len(m['content']) > 100 else ''}")
    finally:
        conn.close()


def delete_scenario(sid):
    """删除一个场景"""
    conn = get_conn()
    try:
        conn.execute("DELETE FROM scenario_items WHERE scenario_id=?", [sid])
        conn.execute("DELETE FROM scenarios WHERE id=?", [sid])
        conn.commit()
        print(f"🗑️ 已删除场景 #{sid}")
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='L2 场景聚合引擎')
    ap.add_argument('action', nargs='?', default='build', choices=['build', 'list', 'show', 'delete', 'preview'])
    ap.add_argument('id', nargs='?', type=int, help='场景ID (show/delete)')
    ap.add_argument('--threshold', type=float, default=0.25, help='关键词重叠阈值 (默认0.25)')
    ap.add_argument('--min-size', type=int, default=3, help='最小聚类大小 (默认3)')
    ap.add_argument('--dry-run', action='store_true', help='预览不写入')
    ap.add_argument('--llm', action='store_true', help='使用LLM提炼摘要')
    ap.add_argument('--source', help='按来源过滤')
    args = ap.parse_args()
    
    if args.action == 'build':
        build_scenarios(threshold=args.threshold, min_cluster_size=args.min_size, dry_run=args.dry_run, use_llm=args.llm)
    elif args.action == 'preview':
        build_scenarios(threshold=args.threshold, min_cluster_size=args.min_size, dry_run=True)
    elif args.action == 'list':
        list_scenarios(source=args.source)
    elif args.action == 'show':
        if not args.id:
            print("❌ 需要 --id")
            sys.exit(1)
        show_scenario(args.id)
    elif args.action == 'delete':
        if not args.id:
            print("❌ 需要 --id")
            sys.exit(1)
        delete_scenario(args.id)
