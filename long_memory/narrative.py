"""
叙事引擎 v2 — 阶段自动识别 + 场景类型检测

规则驱动的阶段分类:
  🟢 起点  — 建立/创始/初始配置
  🔵 进展  — 更新/调整/迁移
  🔴 问题  — 报错/冲突/故障
  🟡 修复  — 决策/切换/配置变更
  ✅ 结果  — 搞定/总结/当前状态

场景类型:
  - narrative: 有明确时间线的故事
  - profile: 静态档案（健康/用户描述）
  - reference: 参考信息片段
"""
import sys, os, re
from collections import defaultdict, Counter
from datetime import datetime

_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _parent not in sys.path:
    sys.path.insert(0, _parent)
from .db import get_conn
from .graph import get_links

# ── 阶段判定规则 ──────────────────────────────────────────────

STAGE_RULES = {
    'initial': {
        'classifications': {'project'},
        'importance_max': 3,
        'keywords': {
            'zh': ['创建', '搭建', '安装', '初始化', '架构', '起点', '开始', '建立', '原型', '设计', '引入', '配置'],
            'en': ['setup', 'install', 'init', 'create', 'build', 'start', 'new', 'first', 'architecture'],
        },
    },
    'problem': {
        'classifications': {'error'},
        'importance_max': None,
        'keywords': {
            'zh': ['报错', '错误', '失败', '冲突', '超时', '不通', '无法', '挂了', '卡住', '问题', 'bug', '异常', '故障', '崩溃', '断连', '打不开', '丢包', '拒绝'],
            'en': ['error', 'fail', 'broken', 'crash', 'timeout', 'conflict', 'issue', 'bug', 'down', 'stuck', 'refused', 'rejected', 'denied'],
        },
    },
    'fix': {
        'classifications': {'decision', 'config', 'rule'},
        'importance_max': None,
        'keywords': {
            'zh': ['修复', '解决', '切换', '改为', '调整', '修改', '优化', '关闭', '禁用', '启用', '换成', '断开', '卸载', '删除', '注释', '重置', '重启', '改配', '迁移', '升级', '降级', '绕过', '回滚', '恢复'],
            'en': ['fix', 'switch', 'change', 'update', 'modify', 'disable', 'enable', 'replace', 'remove', 'migrate', 'upgrade', 'rollback', 'workaround', 'patch', 'hotfix'],
        },
    },
    'result': {
        'classifications': set(),
        'importance_min': 4,
        'keywords': {
            'zh': ['已搞定', '已完成', '已修复', '已解决', '总结', '结论', '当前状态', '最终', '正常工作', '成功', '上线', '稳定', '恢复', '正常', '可用了', '通了', '没问题', '搞定', '完毕', '验证', '确认', '验收'],
            'en': ['done', 'completed', 'fixed', 'resolved', 'summary', 'result', 'working', 'succeeded', 'stable', 'online', 'verified', 'confirmed', 'final'],
        },
    },
}

SCENE_LABELS = {
    'initial': '🟢 起点',
    'progress': '🔵 进展',
    'problem': '🔴 问题',
    'fix': '🟡 修复',
    'result': '✅ 结果',
}

SCENE_PRIORITY = {'result': 5, 'fix': 4, 'problem': 3, 'progress': 2, 'initial': 1}

# ── 工具函数 ──────────────────────────────────────────────

def _parse_time(ts):
    if not ts:
        return None
    for fmt in ['%Y-%m-%d %H:%M:%S', '%Y-%m-%d']:
        try:
            return datetime.strptime(ts[:19], fmt)
        except (ValueError, TypeError):
            try:
                return datetime.strptime(ts[:10], fmt)
            except (ValueError, TypeError):
                continue
    return None

def detect_stage(mem):
    """根据记忆属性自动判定阶段"""
    scores = {}
    mem_text = ((mem.get('topic', '') or '') + ' ' + ((mem.get('content', '') or '')[:300])).lower()
    classification = (mem.get('classification', '') or '').lower()
    importance = mem.get('importance', 3) or 3
    confidence = mem.get('confidence', 0.7) or 0.7
    
    for stage, rules in STAGE_RULES.items():
        score = 0.0
        
        # 分类匹配
        cls_match = classification in rules.get('classifications', set())
        if cls_match:
            score += 20
        
        # 重要性
        imp_min = rules.get('importance_min')
        imp_max = rules.get('importance_max')
        if imp_min is not None and importance >= imp_min:
            score += 10
        if imp_max is not None and importance <= imp_max:
            score += 5
        
        # 关键词匹配（中英文）
        for lang in ['zh', 'en']:
            for kw in rules.get('keywords', {}).get(lang, []):
                if kw.lower() in mem_text:
                    # 精确匹配加分更多
                    if f' {kw.lower()} ' in f' {mem_text} ':
                        score += 5
                    elif mem_text.startswith(kw.lower()) or mem_text.endswith(kw.lower()):
                        score += 3
                    else:
                        score += 1
        
        scores[stage] = score
    
    # 默认值
    if not scores or max(scores.values()) == 0:
        # 看是否有时间跨度：最早的通常是起点
        return 'initial'
    
    best = max(scores, key=scores.get)
    return best if scores[best] >= 3 else 'initial'


def detect_scenario_type(mems):
    """检测场景类型：narrative/profile/reference"""
    if not mems:
        return 'reference'
    
    classifications = Counter(m.get('classification', '') for m in mems)
    top_class = classifications.most_common(1)[0][0] if classifications else ''
    
    # profile: 健康信息、用户描述
    if top_class in ('health',) or all(m.get('classification') == 'health' for m in mems):
        return 'profile'
    
    # 单条记忆或无时间跨度
    if len(mems) <= 1:
        return 'reference'
    
    times = [_parse_time(m.get('created_at')) for m in mems if m.get('created_at')]
    if len(times) >= 2:
        valid_times = [t for t in times if t]
        if valid_times:
            span = (max(valid_times) - min(valid_times)).days
            if span < 1:  # 同一天创建的，可能是批量导入而非叙事
                return 'reference'
    
    # 有多个不同阶段的 → narrative
    stages = set(detect_stage(m) for m in mems)
    if len(stages) >= 2:
        return 'narrative'
    
    return 'reference'


def build_chain(scenario_id=None, topic=None, keyword=None, use_links=True):
    """构建事件链"""
    conn = get_conn()
    
    mems = []
    title = ''
    
    if scenario_id:
        sc = conn.execute("SELECT * FROM scenarios WHERE id=?", [scenario_id]).fetchone()
        if not sc:
            print(f"❌ 场景 #{scenario_id} 不存在")
            return
        items = conn.execute("""
            SELECT m.* FROM scenario_items si
            JOIN memories m ON si.memory_id = m.id
            WHERE si.scenario_id = ? ORDER BY m.created_at
        """, [scenario_id]).fetchall()
        mems = [dict(m) for m in items]
        title = sc['name']
    elif topic:
        mems = [dict(m) for m in conn.execute(
            "SELECT * FROM memories WHERE topic LIKE ? AND (archived IS NULL OR archived = 0) ORDER BY created_at",
            [f'%{topic}%']
        ).fetchall()]
        title = topic
    elif keyword:
        mems = [dict(m) for m in conn.execute(
            "SELECT * FROM memories WHERE (topic || ' ' || content) LIKE ? AND (archived IS NULL OR archived = 0) ORDER BY created_at",
            [f'%{keyword}%']
        ).fetchall()]
        title = keyword
    
    if not mems:
        print("📭 没有找到相关记忆")
        return
    
    # 按时间排序
    mems.sort(key=lambda m: m['created_at'] or '')
    
    # 检测场景类型
    stype = detect_scenario_type(mems)
    
    if stype == 'profile':
        _show_profile(mems, title)
        return
    
    # 收集知识图谱关联
    links = {}
    if use_links:
        for m in mems:
            try:
                lk = get_links(m['id'])
                outgoing = [(l['target_id'], l['relation_type']) for l in lk.get('outgoing', [])]
                incoming = [(l['source_id'], l['relation_type']) for l in lk.get('incoming', [])]
                links[m['id']] = {'out': outgoing, 'in': incoming}
            except Exception:
                links[m['id']] = {'out': [], 'in': []}
    
    # 判定阶段
    stage_map = {}
    for m in mems:
        stage = detect_stage(m)
        
        # 用图谱关系微调
        if use_links and m['id'] in links:
            for tid, rel in links[m['id']]['in']:
                if rel == 'solves':
                    stage = 'result'
                elif rel == 'caused_by':
                    stage = 'fix'
        
        stage_map[m['id']] = stage
    
    # ── 展示 ──
    print(f"\n{'='*50}")
    print(f"📖 {title}")
    print(f"   {len(mems)} 个节点 | {'-'.join(str(m['id']) for m in mems)} | {stype}")
    print(f"{'='*50}\n")
    
    prev_id = None
    for i, m in enumerate(mems):
        mid = m['id']
        stage = stage_map.get(mid, 'initial')
        label = SCENE_LABELS.get(stage, '⚪')
        ts = (m['created_at'] or '')[:16] if m['created_at'] else '??'
        conf_info = f" 🎯{m.get('confidence',0.7):.1f}" if m.get('confidence') is not None and m['confidence'] < 0.85 else ""
        
        print(f"  {label} [{ts}] #{mid}")
        print(f"    主题: {m['topic'][:60]}")
        
        # 显示简短内容摘要
        content = (m.get('content') or '')[:150].replace('\n', ' ')
        if content:
            print(f"    内容: {content}{'...' if len((m.get('content') or '')) > 150 else ''}")
        
        imp = m.get('importance', 3)
        cls = m.get('classification', '')
        src = m.get('source', '')
        print(f"    ★{imp}{conf_info} [{cls}] {src}")
        
        # 图谱关系
        if use_links and mid in links:
            rel_info = []
            for tid, rel in links[mid]['out']:
                rel_info.append(f"→ #{tid} [{rel}]")
            if rel_info:
                print(f"    {' '.join(rel_info[:2])}")
        
        if i < len(mems) - 1:
            next_stage = stage_map.get(mems[i+1]['id'], 'initial')
            curr_pri = SCENE_PRIORITY.get(stage, 0)
            next_pri = SCENE_PRIORITY.get(next_stage, 0)
            if next_pri > curr_pri:
                # 阶段提升，显示过渡箭头
                trans = _transition_text(stage, next_stage)
                print(f"    {trans}")
            elif next_pri == curr_pri:
                print(f"    │")
            else:
                print(f"    ║")
        
        prev_id = mid
    
    # 摘要
    _show_summary(mems, stage_map, title)
    conn.close()


def _transition_text(from_stage, to_stage):
    """生成阶段过渡描述"""
    transitions = {
        ('initial', 'progress'): '→ 开始推进...',
        ('initial', 'problem'): '→ 遇到了问题 ⚠️',
        ('initial', 'fix'): '→ 直接进行调整...',
        ('initial', 'result'): '→ 一次到位 ✅',
        ('progress', 'problem'): '→ 推进中发现问题 ⚠️',
        ('progress', 'fix'): '→ 边推进边调整...',
        ('progress', 'result'): '→ 推进完成 ✅',
        ('problem', 'fix'): '→ 着手修复...',
        ('problem', 'result'): '→ 问题已解决 ✅',
        ('fix', 'problem'): '→ 修复过程中发现新问题 ⚠️',
        ('fix', 'result'): '→ 修复完成 ✅',
        ('fix', 'fix'): '→ 继续调整...',
        ('fix', 'progress'): '→ 调整后继续推进...',
    }
    return transitions.get((from_stage, to_stage), '→')


def _show_profile(mems, title):
    """展示静态档案（健康档案等）"""
    print(f"\n{'='*50}")
    print(f"📋 档案: {title}")
    print(f"   {len(mems)} 条记录")
    print(f"{'='*50}\n")
    
    for m in mems:
        conf_info = f" 🎯{m.get('confidence',0.7):.1f}" if m.get('confidence') is not None and m['confidence'] < 0.85 else ""
        print(f"  [{m.get('classification','')}] {m['topic']} ★{m.get('importance',3)}{conf_info}")
        content = (m.get('content') or '')[:200].replace('\n', ' ')
        if content:
            print(f"    {content}")
        print()


def _show_summary(mems, stage_map, title):
    """展示事件链摘要"""
    stages_order = ['initial', 'progress', 'problem', 'fix', 'result']
    
    # 统计各阶段
    stage_counts = Counter(stage_map.values())
    stage_items = defaultdict(list)
    for m in mems:
        s = stage_map.get(m['id'], 'initial')
        stage_items[s].append(m)
    
    # 如果只有一个阶段，不显示摘要
    if len(stage_counts) <= 1:
        return
    
    print(f"\n{'─'*40}")
    print("📌 事件链:")
    
    for s in stages_order:
        if s in stage_counts:
            label = SCENE_LABELS.get(s, '⚪')
            items = stage_items[s]
            if items:
                item_list = ', '.join(m['topic'][:25] for m in items)
                print(f"  {label} ({stage_counts[s]}条) {item_list}")
    
    print(f"{'='*50}\n")


def search_chain(query):
    """关键词搜索 + 自动展示叙事线，支持跨场景关联扩展"""
    conn = get_conn()
    
    # 先搜场景
    sc = conn.execute(
        "SELECT * FROM scenarios WHERE name LIKE ? OR keywords LIKE ? LIMIT 1",
        [f'%{query}%', f'%{query}%']
    ).fetchone()
    
    if sc:
        items = conn.execute("""
            SELECT m.* FROM scenario_items si
            JOIN memories m ON si.memory_id = m.id
            WHERE si.scenario_id = ? ORDER BY m.created_at
        """, [sc['id']]).fetchall()
        
        stype = detect_scenario_type([dict(m) for m in items])
        
        if stype == 'narrative':
            print(f"🔍 命中场景「{sc['name']}」(叙事)\n")
        else:
            print(f"🔍 命中场景「{sc['name']}」({stype})\n")
        
        build_chain(scenario_id=sc['id'])
        
        # 看看有无跨场景关联可展示
        _show_cross_scenario_links(conn, [m['id'] for m in items])
        return
    
    # 搜记忆建临时链
    mems = conn.execute(
        "SELECT * FROM memories WHERE (topic || ' ' || content) LIKE ? AND (archived IS NULL OR archived = 0) ORDER BY created_at LIMIT 20",
        [f'%{query}%']
    ).fetchall()
    
    if len(mems) >= 1:
        mids = [m['id'] for m in mems]
        
        # 尝试按关联链扩展（2跳）
        linked_mids = set(mids)
        for mid in mids:
            linked = conn.execute("""
                SELECT DISTINCT CASE WHEN source_id=? THEN target_id ELSE source_id END as linked_id
                FROM memory_links WHERE source_id=? OR target_id=?
            """, [mid, mid, mid]).fetchall()
            for l in linked:
                if l['linked_id'] not in linked_mids:
                    linked_mids.add(l['linked_id'])
        
        # 如果有新发现的关联记忆
        if len(linked_mids) > len(mids):
            new_ids = linked_mids - set(mids)
            expanded = conn.execute(
                f"SELECT * FROM memories WHERE id IN ({','.join('?'*len(new_ids))}) AND (archived IS NULL OR archived = 0)",
                list(new_ids)
            ).fetchall()
            
            if expanded:
                print(f"🔗 沿关联链扩展，发现 {len(expanded)} 条关联记忆:\n")
                for e in expanded:
                    print(f"   [#{e['id']}] {e['topic'][:40]} ({e['classification'] or ''})")
                print()
        
        stype = detect_scenario_type([dict(m) for m in mems])
        if stype == 'narrative':
            print(f"🔍 找到 {len(mems)} 条相关记忆（叙事）:\n")
        else:
            print(f"🔍 找到 {len(mems)} 条相关记忆（{stype}）:\n")
        
        # 看是否有场景包含这些记忆
        sc_item = conn.execute(
            f"SELECT DISTINCT s.* FROM scenarios s JOIN scenario_items si ON s.id = si.scenario_id WHERE si.memory_id IN ({','.join('?'*len(mids))}) LIMIT 1",
            mids
        ).fetchone()
        
        if sc_item:
            build_chain(scenario_id=sc_item['id'])
            _show_cross_scenario_links(conn, mids)
        else:
            build_chain(keyword=query)
    else:
        print(f"📭 没有找到「{query}」的相关内容")
    
    conn.close()


def _show_cross_scenario_links(conn, mids):
    """展示跨场景关联"""
    if not mids:
        return
    placeholders = ','.join('?' * len(mids))
    linked = conn.execute(f"""
        SELECT DISTINCT m.id, m.topic, s.name as scenario_name
        FROM memory_links ml
        JOIN memories m ON (ml.source_id = m.id OR ml.target_id = m.id)
        LEFT JOIN scenario_items si ON m.id = si.memory_id
        LEFT JOIN scenarios s ON si.scenario_id = s.id
        WHERE (ml.source_id IN ({placeholders}) OR ml.target_id IN ({placeholders}))
        AND m.id NOT IN ({placeholders})
        AND (m.archived IS NULL OR m.archived = 0)
        LIMIT 5
    """, mids + mids + mids).fetchall()
    
    if linked:
        print(f"\n{'─'*40}")
        print(f"🔗 关联场景: ")
        seen = set()
        for l in linked:
            sname = l['scenario_name'] or '未分类'
            key = (sname, l['id'])
            if key not in seen:
                seen.add(key)
                print(f"   [{sname}] #{l['id']} {l['topic'][:40]}")
        print()
    else:
        print()


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='叙事引擎 v2 — 阶段自动识别')
    ap.add_argument('action', nargs='?', default='search', choices=['chain', 'search', 'scenario'])
    ap.add_argument('query', nargs='?', help='关键词/场景ID')
    ap.add_argument('--scenario', type=int, help='场景ID')
    args = ap.parse_args()
    
    if args.scenario:
        build_chain(scenario_id=args.scenario)
    elif args.query:
        if args.action == 'chain':
            build_chain(topic=args.query)
        elif args.action == 'scenario':
            build_chain(scenario_id=int(args.query))
        else:
            search_chain(args.query)
