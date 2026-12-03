"""
跨场景关联器 — 在不同场景之间建立知识图谱链接

让搜"网络配置"能顺着链跳到相关服务与故障排查场景。
"""
import sys, os, re
from collections import defaultdict, Counter

_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent not in sys.path:
    sys.path.insert(0, _parent)
from .db import get_conn
from .graph import link

# 中文停用词，避免"的""了""是"这种词污染关键词匹配
STOP_CHARS = set('的了是在有和不就都也对到去会与或的着过吧吗啊呢啦')

def extract_terms(text, min_chinese=2, max_terms=10):
    """提取关键中英文术语"""
    if not text:
        return []
    
    # 中文词组：连续2-6个字
    chinese = re.findall(r'[\u4e00-\u9fff]{2,6}', text)
    # 过滤停用字结尾的
    chinese = [c for c in chinese if c[-1] not in STOP_CHARS and len(c) >= 2]
    
    # 英文术语：大写开头或全大写的词
    english = re.findall(r'[A-Z][a-zA-Z0-9]{2,}|[A-Z]{2,}', text)
    
    # 混合词（含数字的代码名）：PM-123, API, SDKv2
    codes = re.findall(r'[A-Za-z0-9_-]{4,}', text)
    
    return chinese + english + codes


def get_scenario_memories(conn):
    """获取所有场景及其记忆列表"""
    scenarios = conn.execute("SELECT * FROM scenarios ORDER BY memory_count DESC").fetchall()
    result = []
    for sc in scenarios:
        mems = conn.execute("""
            SELECT m.id, m.topic, m.content, m.classification, m.tags
            FROM scenario_items si
            JOIN memories m ON si.memory_id = m.id
            WHERE si.scenario_id = ? ORDER BY m.importance DESC
        """, [sc['id']]).fetchall()
        if mems:
            result.append({
                'scenario': sc,
                'memories': [dict(m) for m in mems],
            })
    return result


def cross_link_scenarios(threshold=2, dry_run=False):
    """
    跨场景关联：扫描不同场景的记忆，找出重叠术语，建立 references 关系
    
    Args:
        threshold: 两个场景之间共享的术语数低于此值不建链
        dry_run: 预览模式
    """
    conn = get_conn()
    scenario_data = get_scenario_memories(conn)
    
    print(f"📊 {len(scenario_data)} 个场景, {sum(len(s['memories']) for s in scenario_data)} 条记忆\n")
    
    # 为每条记忆提取术语
    for sd in scenario_data:
        for m in sd['memories']:
            text = (m['topic'] or '') + ' ' + (m['content'] or '')
            m['_terms'] = set(extract_terms(text))
    
    linked_pairs = []
    
    # 每两个场景之间找关联
    for i in range(len(scenario_data)):
        for j in range(i+1, len(scenario_data)):
            sd1 = scenario_data[i]
            sd2 = scenario_data[j]
            sc1 = sd1['scenario']
            sc2 = sd2['scenario']
            
            # 找共享术语
            terms1 = set()
            for m in sd1['memories']:
                terms1 |= m['_terms']
            terms2 = set()
            for m in sd2['memories']:
                terms2 |= m['_terms']
            
            common = terms1 & terms2
            if len(common) < threshold:
                continue
            
            # 找共享术语最高的记忆对
            mem_pairs = []
            for m1 in sd1['memories']:
                for m2 in sd2['memories']:
                    shared = m1['_terms'] & m2['_terms']
                    if len(shared) >= threshold:
                        mem_pairs.append((m1, m2, shared))
            
            mem_pairs.sort(key=lambda x: len(x[2]), reverse=True)
            
            if mem_pairs:
                linked_pairs.append({
                    'scenario_a': sc1['name'],
                    'scenario_b': sc2['name'],
                    'common_terms': common,
                    'best_pairs': mem_pairs[:3],
                    'total_pairs': len(mem_pairs),
                })
    
    if not linked_pairs:
        print("📭 没有发现跨场景关联")
        return
    
    print(f"🔗 发现 {len(linked_pairs)} 组跨场景关联:\n")
    
    for lp in linked_pairs:
        print(f"  [{lp['scenario_a']}] ←→ [{lp['scenario_b']}]")
        print(f"     共享术语({len(lp['common_terms'])}): {', '.join(sorted(lp['common_terms'])[:8])}")
        if not dry_run:
            for m1, m2, shared in lp['best_pairs']:
                # 检查是否已有链接
                existing = conn.execute(
                    """SELECT 1 FROM memory_links 
                    WHERE ((source_id=? AND target_id=?) OR (source_id=? AND target_id=?))
                    AND relation_type='references'""",
                    [m1['id'], m2['id'], m2['id'], m1['id']]
                ).fetchone()
                if not existing:
                    link(m1['id'], m2['id'], 'references', created_by='cross_scenario')
                    print(f"     ✅ #{m1['id']} {m1['topic'][:30]} ←references→ #{m2['id']} {m2['topic'][:30]}")
                else:
                    print(f"     ➖ #{m1['id']} ←→ #{m2['id']} (已存在)")
        print()
    
    if dry_run:
        print(f"🔍 预览模式，未写入。加上 --apply 执行。")
    
    conn.close()


def update_narrative_search(search_func=None):
    """增强叙事搜索：使用跨场景链接进行2跳扩展"""
    pass


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='跨场景关联器')
    ap.add_argument('--dry-run', action='store_true', help='预览不写入')
    ap.add_argument('--threshold', type=int, default=2, help='最小共享术语数')
    args = ap.parse_args()
    
    cross_link_scenarios(threshold=args.threshold, dry_run=args.dry_run)
