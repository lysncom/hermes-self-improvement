"""
知识图谱 — 记忆间关联关系
- link: 手动/自动建立关系
- graph: 查询某记忆的关联网络（2跳）
- auto_link: 基于向量相似度自动发现链接
"""
import json
import numpy as np
from datetime import datetime
from .db import get_conn
from .embedding import embed_text, cosine_similarity, decode_blob

ALLOWED_RELATIONS = [
    'depends_on',   # A 依赖于 B（如部署配置依赖网络设置）
    'solves',       # A 解决了 B 的问题
    'contradicts',  # A 与 B 矛盾（如旧配置 vs 新配置）
    'references',   # A 引用了 B
    'updates',      # A 更新/取代了 B
    'caused_by',    # A 由 B 导致
    'similar_to',   # A 与 B 相似
    'related_to',   # 通用关联（兜底）
]


def link(source_id, target_id, relation_type, weight=1.0, created_by='manual'):
    """建立两条记忆的关联"""
    if relation_type not in ALLOWED_RELATIONS:
        print(f"❌ 无效关系类型: {relation_type}，可选: {ALLOWED_RELATIONS}")
        return False
    conn = get_conn()
    try:
        # 验证两条记忆都存在
        for mid in [source_id, target_id]:
            if not conn.execute("SELECT 1 FROM memories WHERE id=?", [mid]).fetchone():
                print(f"❌ 记忆 #{mid} 不存在")
                conn.close()
                return False
        # 插入（自动去重，UNIQUE 约束）
        conn.execute(
            "INSERT OR IGNORE INTO memory_links (source_id, target_id, relation_type, weight, created_by) VALUES (?,?,?,?,?)",
            (source_id, target_id, relation_type, weight, created_by)
        )
        conn.commit()
        conn.close()
        return True
    except Exception as e:
        print(f"❌ 关联失败: {e}")
        conn.close()
        return False


def unlink(source_id, target_id, relation_type=None):
    """删除关联关系"""
    conn = get_conn()
    try:
        if relation_type:
            conn.execute(
                "DELETE FROM memory_links WHERE source_id=? AND target_id=? AND relation_type=?",
                (source_id, target_id, relation_type)
            )
        else:
            conn.execute(
                "DELETE FROM memory_links WHERE source_id=? AND target_id=?",
                (source_id, target_id)
            )
        conn.commit()
        affected = conn.total_changes
        conn.close()
        return affected > 0
    except Exception as e:
        print(f"❌ 取消失败: {e}")
        conn.close()
        return False


def get_links(memory_id):
    """获取某记忆的所有关联（双向：作为 source 或 target）"""
    conn = get_conn()
    conn.row_factory = lambda c, r: dict(zip([col[0] for col in c.description], r))
    try:
        outgoing = conn.execute(
            """SELECT l.*, m.topic as target_topic, m.classification as target_class
               FROM memory_links l JOIN memories m ON l.target_id = m.id
               WHERE l.source_id = ? ORDER BY l.weight DESC""",
            [memory_id]
        ).fetchall()

        incoming = conn.execute(
            """SELECT l.*, m.topic as source_topic, m.classification as source_class
               FROM memory_links l JOIN memories m ON l.source_id = m.id
               WHERE l.target_id = ? ORDER BY l.weight DESC""",
            [memory_id]
        ).fetchall()

        conn.close()
        return {'outgoing': outgoing, 'incoming': incoming}
    except Exception as e:
        conn.close()
        return {'outgoing': [], 'incoming': []}


def get_graph(memory_id, max_depth=2):
    """获取某记忆的 K-hop 邻域图（BFS 遍历）"""
    visited = set()
    nodes = {}      # {id: {topic, classification, importance, confidence}}
    edges = []      # [{source, target, relation, weight}]
    queue = [(memory_id, 0)]

    conn = get_conn()
    conn.row_factory = lambda c, r: dict(zip([col[0] for col in c.description], r))

    while queue:
        mid, depth = queue.pop(0)
        if mid in visited:
            continue
        visited.add(mid)

        # 加载节点
        row = conn.execute(
            "SELECT id, topic, classification, importance, confidence FROM memories WHERE id=?",
            [mid]
        ).fetchone()
        if row:
            nodes[mid] = row

        if depth >= max_depth:
            continue

        # 获取所有出边和入边
        links = conn.execute(
            """SELECT l.*, m.topic as target_topic
               FROM memory_links l JOIN memories m ON l.target_id = m.id
               WHERE l.source_id = ?""",
            [mid]
        ).fetchall()
        for lk in links:
            edges.append({
                'source': lk['source_id'],
                'target': lk['target_id'],
                'relation': lk['relation_type'],
                'weight': lk['weight'],
            })
            queue.append((lk['target_id'], depth + 1))

        rlinks = conn.execute(
            """SELECT l.*, m.topic as source_topic
               FROM memory_links l JOIN memories m ON l.source_id = m.id
               WHERE l.target_id = ?""",
            [mid]
        ).fetchall()
        for lk in rlinks:
            edges.append({
                'source': lk['source_id'],
                'target': lk['target_id'],
                'relation': lk['relation_type'],
                'weight': lk['weight'],
            })
            queue.append((lk['source_id'], depth + 1))

    conn.close()
    return {'nodes': nodes, 'edges': edges}


def auto_link(min_similarity=0.6, max_links_per_mem=5, dry_run=False):
    """
    自动发现关联：对无 embedding 的记忆跳过；对有 embedding 的，
    计算两两余弦相似度，相似度超过阈值的建立 'similar_to' 关联。
    """
    conn = get_conn()
    conn.row_factory = lambda c, r: dict(zip([col[0] for col in c.description], r))

    # 获取所有有 embedding 的非归档记忆
    rows = conn.execute(
        "SELECT id, topic, content, classification, embedding FROM memories "
        "WHERE embedding IS NOT NULL AND (archived=0 OR archived IS NULL)"
    ).fetchall()

    if len(rows) < 2:
        print("📭 需要至少 2 条有向量的记忆")
        conn.close()
        return

    # 构建嵌入矩阵
    ids = [r['id'] for r in rows]
    vecs = np.stack([decode_blob(r['embedding']) for r in rows])

    new_links = 0
    for i in range(len(rows)):
        sims = cosine_similarity(vecs[i], vecs)  # (N,)
        # 排序（排除自己和已有的）
        candidates = sorted(
            [(j, float(sims[j])) for j in range(len(rows)) if j != i and sims[j] >= min_similarity],
            key=lambda x: x[1], reverse=True
        )[:max_links_per_mem]

        for j, score in candidates:
            if dry_run:
                print(f"  🔗 #{ids[i]} ←→ #{ids[j]} [similar_to] 相似度={score:.3f}")
            else:
                conn.execute(
                    "INSERT OR IGNORE INTO memory_links (source_id, target_id, relation_type, weight, created_by) "
                    "VALUES (?,?,?,?,?)",
                    (ids[i], ids[j], 'similar_to', round(score, 3), 'auto')
                )
                new_links += 1

    if not dry_run:
        conn.commit()
        print(f"✅ 自动发现 {new_links} 条关联")
    conn.close()


def show_graph(memory_id, max_depth=2):
    """可视化图谱（ASCII）"""
    graph = get_graph(memory_id, max_depth=max_depth)
    if not graph['nodes']:
        print(f"📭 记忆 #{memory_id} 无关联")
        return

    # 打印中心节点
    center = graph['nodes'].get(memory_id)
    if center:
        print(f"\n🕸️  #{center['id']} [{center['classification']}] {center['topic']}")
        print(f"   {'─' * 40}")

    # 打印边
    for e in graph['edges']:
        source = graph['nodes'].get(e['source'], {})
        target = graph['nodes'].get(e['target'], {})
        arrow = {'depends_on': '←', 'solves': '✅', 'contradicts': '⚡',
                 'references': '📖', 'updates': '🔄', 'caused_by': '←',
                 'similar_to': '≈', 'related_to': '🔗'}.get(e['relation'], '→')

        print(f"  #{e['source']} {arrow} #{e['target']}  [{e['relation']}] "
              f"权重={e['weight']:.2f}")
        if source:
            print(f"    ↳ {source.get('topic', '?')[:50]}")
        if target and e['target'] != memory_id:
            print(f"    ↳ {target.get('topic', '?')[:50]}")
