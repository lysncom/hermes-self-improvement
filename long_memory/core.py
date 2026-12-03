"""核心CRUD: 记忆的增删改查"""
import os
import hashlib
from datetime import datetime, timedelta
from .db import DB, ALLOWED_CLASSIFICATIONS, get_conn, _touch_accessed, jieba_tokenize
from .timeline import _show_timeline

# -- 分类别名：LLM 常发明的非标准分类 → 标准分类 --
_CLASSIFICATION_ALIASES = {
    "system_check": "config",
}

# -- SHA-256 去重窗口（秒） --
_DEDUP_WINDOW_SECS = 60  # 1 分钟（默认 300）

# -- PII 过滤正则 ------------------------------------------------------
import re
_PII_PATTERNS = [
    (r'sk-[a-zA-Z0-9]{20,}', '[REDACTED-API-KEY]'),
    (r'OPENAI_API_KEY[=:]\s*\S+', '[REDACTED-API-KEY]'),
    (r'DEEPSEEK_API_KEY[=:]\s*\S+', '[REDACTED-API-KEY]'),
    (r'Bearer\s+[a-zA-Z0-9\-_\.]{20,}', '[REDACTED-TOKEN]'),
    (r'password[=:]\s*\S+', '[REDACTED-PASSWORD]'),
    (r'secret[=:]\s*\S+', '[REDACTED-SECRET]'),
]

def _filter_pii(text: str) -> str:
    """移除敏感信息（API key、token、密码）"""
    for pattern, replacement in _PII_PATTERNS:
        text = re.sub(pattern, replacement, text, flags=re.IGNORECASE)
    return text

def _clean_fts5_query(query: str) -> str:
    """清理 FTS5 查询中的特殊字符（- 和单独数字会破坏 MATCH 解析）"""
    import re
    # Replace hyphens between word characters with spaces (e.g. "LTX-2" -> "LTX 2", "API-v2" -> "API v2")
    cleaned = re.sub(r'(?<=\w)-(?=\w)', ' ', query)
    # Remove standalone single-digit tokens
    cleaned = re.sub(r'\b\d\b', '', cleaned)
    # If the result is empty or pure whitespace, return original (let FTS5 try)
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    if not cleaned:
        return query
    return cleaned

def _clean_orphans(conn, memory_id):
    """删除记忆时同步清理 FTS5、memory_links、scenario_items 中的关联数据"""
    conn.execute("DELETE FROM memories_fts WHERE rowid=?", [memory_id])
    conn.execute("DELETE FROM memory_links WHERE source_id=? OR target_id=?", [memory_id, memory_id])
    conn.execute("DELETE FROM scenario_items WHERE memory_id=?", [memory_id])

# -- 写入 -------------------------------------------------------------

def remember(category, topic, content, tags='', importance=3, source='agent', expires='', subject='self', confidence=0.7):
    # 解析别名：LLM 常发明的非标准分类自动映射
    category = _CLASSIFICATION_ALIASES.get(category, category)
    if category not in ALLOWED_CLASSIFICATIONS:
        print(f"❌ 无效分类: {category}，可选: {'/'.join(ALLOWED_CLASSIFICATIONS)}")
        return False
    if not isinstance(importance, int) or not (1 <= importance <= 5):
        print(f"❌ 无效重要性: {importance}，范围 1-5，已修正为 3")
        importance = 3
    confidence = max(0.0, min(1.0, confidence))

    # PII 过滤
    content = _filter_pii(content)
    topic = _filter_pii(topic)

    conn = get_conn()
    try:
        # SHA-256 去重: 5 分钟内相同 hash 跳过
        content_hash = hashlib.sha256(content.encode()).hexdigest()
        cutoff = (datetime.now() - timedelta(seconds=_DEDUP_WINDOW_SECS)).strftime('%Y-%m-%d %H:%M:%S')
        dup = conn.execute(
            "SELECT id FROM memories WHERE content_hash = ? AND created_at > ? LIMIT 1",
            [content_hash, cutoff]
        ).fetchone()
        if dup:
            conn.close()
            return False  # silent skip — duplicate

        expires_val = ''
        if expires and expires != 'never':
            try:
                datetime.strptime(expires, '%Y-%m-%d')
                expires_val = expires
            except (ValueError, TypeError):
                if expires.endswith('d'):
                    days = int(expires[:-1])
                    expires_val = (datetime.now() + timedelta(days=days)).strftime('%Y-%m-%d')
                    print(f"   ⏰ {days}天后过期 ({expires_val})")
                else:
                    print(f"   ⚠️ 无法解析过期时间: {expires}，按永不过期处理")
        tier = 'hot' if importance >= 4 else ('warm' if importance == 3 else 'cold')
        conn.execute(
            "INSERT INTO memories (classification, topic, content, tags, importance, source, expires_at, tier, subject, confidence, content_hash) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (category, topic, content, tags, importance, source, expires_val, tier, subject, confidence, content_hash)
        )
        rid = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
        # 写入 FTS5（原始文本，FTS5 unicode61 自行分词）
        conn.execute(
            "INSERT INTO memories_fts (rowid, topic, content, tags) VALUES (?, ?, ?, ?)",
            (rid, topic, content, tags)
        )
        conn.commit()
        tag_info = f" [{tags}]" if tags else ""
        exp_info = f" ⏰{expires_val}" if expires_val else ""
        sub_info = f" [{subject}]" if subject and subject != 'self' else ""
        conf_info = f" 🎯{confidence:.1f}" if confidence < 0.9 else ""
        print(f"✅ 已记忆 [#{rid}] {category}/{topic} ★{importance} [{tier}]{tag_info}{sub_info}{exp_info}{conf_info}")
        return True
    finally:
        conn.close()

# -- 共享评分公式 --------------------------------------------------------

def _row_get(row, key, default=None):
    """兼容 sqlite3.Row 和 dict 的取值"""
    try:
        return row[key]
    except (KeyError, IndexError):
        return default

def compute_memory_score(row, fts_bonus=0.0, vec_bonus=0.0):
    """统一评分公式（core._score + embedding.hybrid_search 共用）
    返回: (score, detail_dict)
    """
    from datetime import datetime
    score = 0.0

    # FTS5 精确匹配
    score += fts_bonus

    # 向量语义匹配
    score += vec_bonus

    # 重要性：★1-5 → 2-10 分
    importance = _row_get(row, 'importance') or 1
    if isinstance(importance, (int, float)):
        score += importance * 2.0

    # 置信度：0.3→-4, 0.5→0, 0.7→+4, 0.9→+8, 1.0→+10
    conf = _row_get(row, 'confidence')
    if conf is None:
        conf = 0.7
    score += (conf - 0.5) * 20.0

    # 创建时效：上限 10 分，约 300 天衰减到 0
    created = _row_get(row, 'created_at', '')
    if created:
        try:
            dt = datetime.strptime(str(created)[:19], '%Y-%m-%d %H:%M:%S')
            days = (datetime.now() - dt).days
            score += max(0, 10.0 - days / 30.0)
        except (ValueError, TypeError):
            pass

    # 访问热度：上限 5 分
    accessed = _row_get(row, 'last_accessed', '')
    if accessed:
        try:
            dt = datetime.strptime(str(accessed)[:19], '%Y-%m-%d %H:%M:%S')
            days = (datetime.now() - dt).days
            score += max(0, 5.0 - days / 60.0)
        except (ValueError, TypeError):
            pass

    return round(score, 1)


# -- 向后兼容的 _score 包装 ----------------------------------------------

def _score(r, from_fts5=False):
    """向后兼容 — 旧代码继续使用"""
    return compute_memory_score(r, fts_bonus=10.0 if from_fts5 else 0.0)

def search(query, category=None, source=None, limit=10, include_archived=False, tier=None):
    conn = get_conn()
    scored = {}  # {id: (row, score)}

    # 1) FTS5 搜索（原始文本 + BM25 排序）
    # 清理 FTS5 特殊字符（hyphen、digits 等会破坏 MATCH 解析）
    fts5_query = _clean_fts5_query(query)
    try:
        sql = """
            SELECT m.* FROM memories m
            JOIN memories_fts f ON m.id = f.rowid
            WHERE memories_fts MATCH ?
        """
        params = [fts5_query]
        if category:
            sql += " AND m.classification = ?"
            params.append(category)
        if source:
            sql += " AND m.source = ?"
            params.append(source)
        if not include_archived:
            sql += " AND (m.archived IS NULL OR m.archived = 0)"
        if tier:
            sql += " AND m.tier = ?"
            params.append(tier)
        sql += " ORDER BY rank LIMIT ?"
        params.append(limit * 2)
        for r in conn.execute(sql, params).fetchall():
            scored[r['id']] = (r, _score(r, from_fts5=True))
    except Exception:
        pass

    # 2) LIKE 搜索（补充，仅FTS5不足时）
    if len(scored) < limit:
        sql = "SELECT * FROM memories WHERE (topic || ' ' || content) LIKE ?"
        params = [f'%{query}%']
        if category:
            sql += " AND classification = ?"
            params.append(category)
        if source:
            sql += " AND source = ?"
            params.append(source)
        if not include_archived:
            sql += " AND (archived IS NULL OR archived = 0)"
        if tier:
            sql += " AND tier = ?"
            params.append(tier)
        sql += " ORDER BY importance DESC, created_at DESC LIMIT ?"
        params.append(limit * 2)
    
        for r in conn.execute(sql, params).fetchall():
            if r['id'] not in scored:
                scored[r['id']] = (r, _score(r, from_fts5=False))

    conn.close()
    if scored:
        _touch_accessed(list(scored.keys()))
    if not scored:
        # 向量语义兜底：处理拼写错误、近义词等
        try:
            from embedding import hybrid_search
            vec_results = hybrid_search(query, limit=limit * 2, category=category, source=source)
            if vec_results:
                print(f"🔮 FTS5 无结果，向量语义搜索「{query}」:")
                for r in vec_results[:limit]:
                    conf = r.get('_confidence', 0.7)
                    conf_str = f" 🎯{conf:.1f}" if conf < 0.85 else ""
                    vec_tag = f" 余弦={r.get('_vector_score', 0):.3f}"
                    fts_tag = " +FTS5" if r.get('_fts_match') else ""
                    print(f"\n[#{r['id']}] {r['classification']}/{r['topic']} ★{r['importance']}{conf_str}{vec_tag}{fts_tag}")
                    print(f"    时间: {r['created_at']}  来源: {r['source']}")
                    content = (r['content'] or '')[:200]
                    print(f"    内容: {content}{'...' if r['content'] and len(r['content'])>200 else ''}")
                    if r.get('tags'):
                        print(f"    标签: {r['tags']}")
                return
        except Exception:
            pass
        print(f"📭 没有找到匹配「{query}」的记忆")
        return

    # 按评分降序排列
    sorted_items = sorted(scored.values(), key=lambda x: x[1], reverse=True)[:limit]
    for r, s in sorted_items:
        exp = f" ⏰{r['expires_at']}" if r['expires_at'] else ""
        arc = " 🗂️" if r['archived'] else ""
        conf = r['confidence'] if r['confidence'] is not None else 0.7
        conf_str = f" 🎯{conf:.1f}" if conf < 0.85 else ""
        print(f"\n[#{r['id']}] {r['classification']}/{r['topic']} ★{r['importance']}{exp}{arc}{conf_str} — 评分 {s}")
        print(f"    时间: {r['created_at']}  来源: {r['source']}" + (f"  主体: {r['subject']}" if 'subject' in r.keys() and r['subject'] and r['subject'] != 'self' else ""))
        if r['last_accessed']:
            print(f"    最近访问: {r['last_accessed'][:16]}")
        print(f"    内容: {(r['content'] or '')[:200]}{'...' if r['content'] and len(r['content'])>200 else ''}")
        if r['tags']:
            print(f"    标签: {r['tags']}")
        # 图谱关联
        try:
            from graph import get_links
            links = get_links(r['id'])
            related = []
            for lk in links['outgoing'][:2]:
                related.append(f"→ #{lk['target_id']} [{lk['relation_type']}]")
            for lk in links['incoming'][:1]:
                related.append(f"← #{lk['source_id']} [{lk['relation_type']}]")
            if related:
                print(f"    🔗: {', '.join(related)}")
        except Exception:
            pass

    # 事件时间线：同 topic + 时间接近的记忆自动聚类
    if len(sorted_items) >= 2:
        _show_timeline(sorted_items)


def list_categories():
    conn = get_conn()
    try:
        rows = conn.execute("""
            SELECT classification, COUNT(*) as cnt, MAX(created_at) as latest
            FROM memories WHERE (archived IS NULL OR archived = 0)
            GROUP BY classification ORDER BY cnt DESC
        """).fetchall()
    finally:
        conn.close()
    print("记忆分类统计:")
    total = sum(r['cnt'] for r in rows)
    for r in rows:
        print(f"  {r['classification']}: {r['cnt']}条 (最新: {(r['latest'] or '无')[:16]})")
    print(f"  总计: {total}条")


# ── 更新/删除/导入 ─────────────────────────────────────────────────

def update_memory(mid, **kwargs):
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM memories WHERE id=?", [mid]).fetchone()
        if not row:
            print(f"❌ 无编号 #{mid} 的记忆")
            return
        
        fields = []
        vals = []
        for k, v in kwargs.items():
            if v is not None and k in ('topic','content','tags','importance','expires_at','source','classification','confidence','tier'):
                if k == 'classification' and v not in ALLOWED_CLASSIFICATIONS:
                    # 尝试别名映射
                    v = _CLASSIFICATION_ALIASES.get(v, v)
                if k == 'classification' and v not in ALLOWED_CLASSIFICATIONS:
                    print(f"❌ 无效分类: {v}，可选: {'/'.join(ALLOWED_CLASSIFICATIONS)}")
                    return
                if k == 'tier' and v not in ('hot','warm','cold','dormant'):
                    print(f"❌ 无效 tier: {v}，可选: hot/warm/cold/dormant")
                    return
                if k == 'confidence':
                    try:
                        v = float(v)
                        if not (0.0 <= v <= 1.0):
                            print(f"❌ 无效置信度: {v}，范围 0.0-1.0")
                            return
                    except (ValueError, TypeError):
                        print(f"❌ 无效置信度: {v}，需为数值")
                        return
                fields.append(f"{k}=?")
                vals.append(v)
        if fields:
            vals.append(mid)
            conn.execute(f"UPDATE memories SET {','.join(fields)}, updated_at=datetime('now','localtime') WHERE id=?", vals)
            # 如果更新了 content，同步更新 content_hash 和 FTS5 索引
            if 'content' in kwargs and kwargs['content'] is not None:
                new_hash = hashlib.sha256(kwargs['content'].encode()).hexdigest()
                conn.execute("UPDATE memories SET content_hash=? WHERE id=?", [new_hash, mid])
                # 重新索引 FTS5（先删后插）
                conn.execute("DELETE FROM memories_fts WHERE rowid=?", [mid])
                row = conn.execute("SELECT topic, tags FROM memories WHERE id=?", [mid]).fetchone()
                if row:
                    conn.execute(
                        "INSERT INTO memories_fts (rowid, topic, content, tags) VALUES (?, ?, ?, ?)",
                        (mid, row['topic'], kwargs['content'], row['tags'] or '')
                    )
            conn.commit()
            print(f"✅ 已更新 [#{mid}]")
    finally:
        conn.close()


def list_sources():
    """列出各来源的记忆数量（排除已归档）"""
    conn = get_conn()
    try:
        print("各来源记忆数量（已排除归档）:")
        for row in conn.execute("""
            SELECT source, COUNT(*) as c 
            FROM memories 
            WHERE archived IS NULL OR archived = 0
            GROUP BY source 
            ORDER BY c DESC
        """):
            print(f"  {row['source']}: {row['c']} 条")
    finally:
        conn.close()


def remember_rule(topic, content, importance=4, tags="rule", source="agent"):
    """快速记录规则类内容（remember-rule 的集成版本）"""
    return remember("rule", topic, content, tags=tags, importance=importance, source=source)


def delete_memory(mid):
    conn = get_conn()
    try:
        _clean_orphans(conn, mid)
        conn.execute("DELETE FROM memories WHERE id=?", [mid])
        conn.commit()
    finally:
        conn.close()
    print(f"🗑️ 已删除 [#{mid}] (含关联数据)")

def import_markdown(file_path, category='knowledge', source='migration'):
    """Import a Markdown file as a memory entry."""
    fpath = os.path.expanduser(file_path)
    if not os.path.exists(fpath):
        print(f"❌ 文件不存在: {fpath}")
        return 0
    with open(fpath, encoding='utf-8') as f:
        content = f.read().strip()
    if not content:
        print("⚠️ 文件为空")
        return 0
    topic = os.path.basename(fpath).replace('.md', '')
    ok = remember(category, topic, content[:2000], tags='imported', source=source, importance=2)
    print(f"已导入 {1 if ok else 0} 条")
    return 1 if ok else 0