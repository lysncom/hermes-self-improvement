"""维护操作: 衰减、去重、整合"""
import os
from datetime import datetime, timedelta
from .db import get_conn
from .core import remember

# -- LLM 配置：优先 OPENCODE_GO，回退 DEEPSEEK（向后兼容）--
LLM_API_KEY = os.environ.get('OPENCODE_GO_API_KEY') or os.environ.get('DEEPSEEK_API_KEY', '')
LLM_BASE_URL = os.environ.get('OPENCODE_GO_BASE_URL') or os.environ.get('DEEPSEEK_BASE_URL', 'https://api.deepseek.com/v1')
LLM_MODEL = os.environ.get('LLM_MODEL', 'deepseek-chat')


def _llm_summarize(topic, items):
    """用 LLM 提炼同一话题的多条记忆为结构化摘要。
    失败时静默回退到传统关键词提取。
    返回: {summary, triggers, solutions, results, timeline, confidence} 或 None
    """
    if not LLM_API_KEY:
        return None
    try:
        import json as json_mod
        items_text = []
        for it in items:
            d = (it['created_at'] or '')[:10]
            c = (it['content'] or '')[:200]
            items_text.append(f"[{d}] {c}")
        records = '\n'.join(items_text)

        prompt = f"""你是一个知识提炼助手。下面是关于同一话题的多条记忆记录，请提炼成结构化摘要。

话题: {topic}
记录:
{records}

请输出严格JSON格式（不要markdown包裹）:
{{"summary": "一段话概括核心发现和演变过程（60字内）",
 "triggers": ["触发因素"],
 "solutions": ["方案/方法"],
 "results": ["结果/结论"],
 "causal_chain": "因果链简述（如有）",
 "confidence": "high|medium|low"}}
只输出JSON，不要其他内容。"""

        import requests
        resp = requests.post(
            f"{LLM_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {LLM_API_KEY}",
                "Content-Type": "application/json"
            },
            json={
                "model": LLM_MODEL,
                "messages": [{"role": "user", "content": prompt}],
                "temperature": 0.3,
                "max_tokens": 500
            },
            timeout=30
        )
        resp.raise_for_status()
        data = resp.json()
        raw = data['choices'][0]['message']['content'].strip()
        # 清理可能的 markdown 包裹
        if raw.startswith('```'):
            raw = raw.split('\n', 1)[-1].rsplit('```', 1)[0]
        result = json_mod.loads(raw)
        return result
    except Exception as e:
        print(f"   ⚠️ LLM 提炼失败 ({e})，回退关键词提取")
        return None


def _keyword_summarize(items):
    """传统关键词提取 — LLM 失败时的回退方案"""
    contents = [it['content'] or '' for it in items]
    all_text = ' '.join(contents)

    triggers = []
    solutions = []
    results = []

    # 触发词（通用）
    trigger_kw = ['熬夜', '压力', '饮食', '失眠', '疲劳', '情绪', '天气', '运动',
                  'bug', 'crash', '错误', '报错', '超时', '卡住', '性能']
    for kw in trigger_kw:
        if kw in all_text:
            triggers.append(kw)

    # 方案词（通用）
    solution_kw = ['修复', '解决', '方案', '配置', '重启', '升级', '优化', '调整',
                   '药', '汤', '丸', '颗粒', '针灸', '泡脚', '菊花']
    for kw in solution_kw:
        if kw in all_text:
            solutions.append(kw)

    # 结果词
    if '不痛' in all_text or '消失' in all_text:
        results.append('症状缓解/消失')
    if '减轻' in all_text:
        results.append('减轻')
    if '恢复' in all_text or '好了' in all_text:
        results.append('恢复')

    timeline = []
    for it in items:
        d = (it['created_at'] or '')[:10]
        snippet = (it['content'] or '')[:60]
        timeline.append(f"{d}: {snippet}")

    summary_parts = []
    if triggers:
        summary_parts.append(f"触发: {'、'.join(triggers)}")
    if solutions:
        summary_parts.append(f"方案: {'+'.join(solutions)}")
    if results:
        summary_parts.append(f"结果: {'、'.join(results)}")

    summary = ' | '.join(summary_parts) if summary_parts else '多条相关记录'
    full = f"【{items[0]['topic']}总结】{summary}\n时间线:\n" + '\n'.join(f"  {t}" for t in timeline)
    return full, triggers, solutions, results

# ── 衰减 ─────────────────────────────────────────────────────────────

def decay(dry_run=False, use_graph_bonus=False):
    """
    MemoryBear 三级生命周期衰减：
    - active: strength > 0.3 → 正常召回
    - dormant: 0.1 < strength ≤ 0.3 → 可搜索但不主动召回
    - archived: strength ≤ 0.1 → 归档（仅手动搜索可查）
    公式: strength = e^(-days / half_life)
    ★1-2: half_life=14d  ★3: half_life=60d  ★4-5: 永久
    use_graph_bonus=True: 图谱联动 — 关联到活跃记忆的获得 +0.15 加成
    """
    import math
    conn = get_conn()
    now = datetime.now()

    candidates = conn.execute("""
        SELECT id, classification, topic, importance, tier,
               last_accessed, created_at
        FROM memories
        WHERE importance <= 3
          AND (archived IS NULL OR archived = 0)
        ORDER BY importance ASC, created_at ASC
    """).fetchall()

    to_dormant = []
    to_archive = []

    for r in candidates:
        last = r['last_accessed'] or r['created_at']
        if not last:
            continue
        last_dt = datetime.strptime(last[:19], '%Y-%m-%d %H:%M:%S')
        days = (now - last_dt).days
        imp = r['importance']
        current_tier = r['tier'] if r['tier'] else 'warm'
        hl = 14 if imp <= 2 else 60
        strength = math.exp(-days / hl)

        # 图谱联动加成
        if use_graph_bonus:
            linked = conn.execute("""
                SELECT 1 FROM memory_links
                WHERE (source_id=? OR target_id=?)
                AND EXISTS (
                    SELECT 1 FROM memories m2
                    WHERE m2.id IN (memory_links.source_id, memory_links.target_id)
                    AND m2.id != ?
                    AND m2.tier != 'dormant'
                    AND m2.tier != 'archived'
                    AND (m2.archived IS NULL OR m2.archived = 0)
                )
                LIMIT 1
            """, [r['id'], r['id'], r['id']]).fetchone()
            if linked:
                strength += 0.15

        if strength <= 0.1:
            to_archive.append(r)
        elif strength <= 0.3 and current_tier != 'dormant':
            to_dormant.append(r)

    if not to_dormant and not to_archive:
        msg = "✅ 无需衰减" + ("（含图谱联动）" if use_graph_bonus else "") + "，所有记忆都在活跃期内"
        print(msg)
        conn.close()
        return

    if dry_run:
        label = "[DRY-RUN" + ("+图谱]" if use_graph_bonus else "]")
        if to_dormant:
            print(f"📋 {label} 以下 {len(to_dormant)} 条将进入休眠 (0.1<strength≤0.3):")
            for r in to_dormant:
                last = r['last_accessed'] or r['created_at']
                days = (now - datetime.strptime(last[:19], '%Y-%m-%d %H:%M:%S')).days
                hl = 14 if r['importance'] <= 2 else 60
                strength = math.exp(-days / hl)
                print(f"  #{r['id']} ★{r['importance']} {r['classification']}/{r['topic']} (days={days} strength={strength:.3f})")
        if to_archive:
            print(f"\n📋 {label} 以下 {len(to_archive)} 条将归档 (strength≤0.1):")
            for r in to_archive:
                last = r['last_accessed'] or r['created_at']
                days = (now - datetime.strptime(last[:19], '%Y-%m-%d %H:%M:%S')).days
                hl = 14 if r['importance'] <= 2 else 60
                strength = math.exp(-days / hl)
                print(f"  #{r['id']} ★{r['importance']} {r['classification']}/{r['topic']} (days={days} strength={strength:.3f})")
    else:
        if to_dormant:
            ids = [r['id'] for r in to_dormant]
            p = ','.join('?' * len(ids))
            conn.execute(f"UPDATE memories SET tier='dormant', updated_at=datetime('now','localtime') WHERE id IN ({p})", ids)
            print(f"💤 已休眠 {len(to_dormant)} 条 (Ebbinghaus 0.1<strength≤0.3)")
        if to_archive:
            ids = [r['id'] for r in to_archive]
            p = ','.join('?' * len(ids))
            conn.execute(f"UPDATE memories SET archived=1, tier='dormant', updated_at=datetime('now','localtime') WHERE id IN ({p})", ids)
            print(f"🗂️ 已归档 {len(to_archive)} 条 (Ebbinghaus strength≤0.1)")

        conn.commit()

    total = len(to_dormant) + len(to_archive)
    if not dry_run and total:
        print(f"\n✅ 衰减完成: 休眠 {len(to_dormant)} + 归档 {len(to_archive)} = {total} 条")

    conn.close()
    return to_dormant, to_archive


def decay_with_graph(dry_run=False):
    """兼容旧接口 — 等价于 decay(use_graph_bonus=True)"""
    return decay(dry_run=dry_run, use_graph_bonus=True)


# -- 图谱自动链接 ------------------------------------------------

def build_links():
    """同 topic 的记忆自动建立关联边"""
    conn = get_conn()
    groups = conn.execute("""
        SELECT topic, COUNT(*) as cnt
        FROM memories
        WHERE (archived IS NULL OR archived = 0) AND topic != 'session_checkpoint'
        GROUP BY topic HAVING cnt >= 2
    """).fetchall()

    if not groups:
        conn.close()
        return 0

    linked = 0
    for g in groups:
        rows = conn.execute(
            "SELECT id FROM memories WHERE topic=? AND (archived IS NULL OR archived = 0) ORDER BY id",
            [g['topic']]
        ).fetchall()
        ids = [r['id'] for r in rows]
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                try:
                    conn.execute(
                        "INSERT OR IGNORE INTO memory_links (source_id, target_id, relation_type, weight) VALUES (?,?,?,?)",
                        [ids[i], ids[j], 'similar_to', 0.5]
                    )
                    linked += 1
                except Exception:
                    pass

    conn.commit()
    conn.close()
    return linked


# ── 去重 ─────────────────────────────────────────────────────────────

def deduplicate(dry_run=False):
    """合并同话题重复条目，保留最完整（高importance+长内容）的"""
    conn = get_conn()
    # 按category+topic分组找重复
    dupes = conn.execute("""
        SELECT classification, topic, COUNT(*) as cnt
        FROM memories WHERE (archived IS NULL OR archived = 0)
        GROUP BY classification, topic HAVING cnt > 1
        ORDER BY cnt DESC
    """).fetchall()
    if not dupes:
        print("✅ 没有重复条目")
        conn.close()
        return
    
    total_deleted = 0
    for d in dupes:
        rows = conn.execute("""
            SELECT * FROM memories
            WHERE classification=? AND topic=? AND (archived IS NULL OR archived = 0)
            ORDER BY importance DESC, length(content) DESC
        """, [d['classification'], d['topic']]).fetchall()
        if len(rows) <= 1:
            continue
        keep = rows[0]  # 保留第一条（最高importance+最长内容）
        to_delete = [r['id'] for r in rows[1:]]
        if dry_run:
            print(f"📋 [DRY-RUN] {d['classification']}/{d['topic']} ({len(rows)}条重复)")
            print(f"   保留 #{keep['id']} (★{keep['importance']}, {len(keep['content'] or '')}字)")
            for r in rows[1:]:
                print(f"   软归档 #{r['id']} (★{r['importance']}, {len(r['content'] or '')}字, {r['source']})")
        else:
            placeholders = ','.join('?' * len(to_delete))
            # 复用 _clean_orphans 清理关联数据
            conn.execute(f"UPDATE memories SET archived=1, updated_at=datetime('now','localtime') WHERE id IN ({placeholders})", to_delete)
            total_deleted += len(to_delete)
            print(f"🗑️ {d['classification']}/{d['topic']}: 保留#{keep['id']}, 软归档{len(to_delete)}条重复")
    
    conn.commit()
    conn.close()
    if not dry_run and total_deleted:
        print(f"\n✅ 共软归档了 {total_deleted} 条重复记忆")


# ── 记忆整合 ─────────────────────────────────────────────────────────

def consolidate(dry_run=True, min_records=2):
    """
    记忆整合：将同 topic 的多条记忆合并为结构化摘要。
    - 找出有 min_records+ 条记忆的话题
    - 提取关键模式（触发→机制→方案→恢复）
    - 生成一条新的 knowledge 记忆作为总结
    """
    conn = get_conn()
    try:
        groups = conn.execute("""
            SELECT topic, COUNT(*) as cnt, MIN(created_at) as first, MAX(created_at) as last
            FROM memories WHERE (archived IS NULL OR archived = 0)
            GROUP BY topic HAVING cnt >= ?
            ORDER BY cnt DESC
        """, [min_records]).fetchall()

        if not groups:
            print(f"📭 没有话题有 {min_records}+ 条可整合的记忆")
            return

        integrated = 0
        for g in groups:
            items = conn.execute("""
                SELECT * FROM memories
                WHERE topic=? AND (archived IS NULL OR archived = 0)
                ORDER BY created_at
            """, [g['topic']]).fetchall()

            if len(items) < min_records:
                continue

            # ── LLM 提炼（失败回退关键词）──
            llm = _llm_summarize(g['topic'], items)

            if llm:
                triggers = llm.get('triggers', [])
                solutions = llm.get('solutions', [])
                results = llm.get('results', [])
                causal = llm.get('causal_chain', '')
                confidence = llm.get('confidence', 'medium')
                summary = llm.get('summary', '多条相关记录')
            else:
                full, triggers, solutions, results = _keyword_summarize(items)
                causal = ''
                confidence = 'low'
                summary = '多条相关记录'

            # 构建完整内容
            timeline = []
            for it in items:
                d = (it['created_at'] or '')[:10]
                snippet = (it['content'] or '')[:60]
                timeline.append(f"{d}: {snippet}")

            parts = []
            if triggers:
                parts.append(f"触发: {'、'.join(triggers)}")
            if solutions:
                parts.append(f"方案: {'+'.join(solutions)}")
            if results:
                parts.append(f"结果: {'、'.join(results)}")
            if causal:
                parts.append(f"因果: {causal}")

            full_content = f"【{g['topic']}整合】{summary}"
            if parts:
                full_content += f"\n{' | '.join(parts)}"
            full_content += f"\n置信度: {confidence} | 时间线 ({g['first'][:10]}→{g['last'][:10]}):\n"
            full_content += '\n'.join(f"  {t}" for t in timeline)

            if dry_run:
                badge = '🤖LLM' if llm else '🔤关键词'
                print(f"\n📝 [DRY-RUN] {badge} {g['topic']} ({len(items)}条 → 1条整合)")
                print(f"   {full_content[:250]}...")
            else:
                # 标记原记忆为已整合
                ids = [it['id'] for it in items]
                placeholders = ','.join('?' * len(ids))
                conn.execute(f"UPDATE memories SET tags=CASE WHEN tags='' THEN 'consolidated' ELSE tags||',consolidated' END WHERE id IN ({placeholders})", ids)
                conn.commit()

                # 创建整合摘要
                inserted = remember(
                    'knowledge', g['topic'],
                    full_content,
                    tags='consolidated,llm-summary',
                    importance=max(it['importance'] for it in items),
                    source='system',
                    expires=''
                )
                if inserted:
                    integrated += 1
                badge = '🤖LLM' if llm else '🔤回退'
                print(f"🧠 [{badge}] 已整合 {g['topic']}: {len(items)}条 → 1条 knowledge 摘要")

        if dry_run and groups:
            print(f"\n📋 共 {len(groups)} 个话题可整合，加 --no-dry-run 执行")
        elif not dry_run and integrated:
            print(f"\n✅ 共整合 {integrated} 个话题")
    finally:
        conn.close()


