"""
向量嵌入 — fastembed 本地语义搜索（无需 PyTorch）
- 模型: BAAI/bge-small-zh-v1.5 (中文优化, 512维)
- 存储: memories.embedding BLOB (float32 x 512 = 2048 bytes)
- 搜索: 余弦相似度排序 + FTS5 混合
"""

import os
import sys
import time
import numpy as np

from .db import get_conn

MODEL_NAME = 'BAAI/bge-small-zh-v1.5'
EMBEDDING_DIM = 512

_embedder = None


def _load_model():
    """懒加载模型（单例）"""
    global _embedder
    if _embedder is not None:
        return _embedder

    os.environ.setdefault("CUDA_VISIBLE_DEVICES", "")  # CPU only
    from fastembed import TextEmbedding

    t0 = time.time()
    _embedder = TextEmbedding(
        model_name=MODEL_NAME,
        max_length=512,
    )
    elapsed = time.time() - t0
    print(f"🧠 向量模型加载完成 ({MODEL_NAME}, {elapsed:.1f}s)", file=sys.stderr)
    return _embedder


def _get_embedder():
    if _embedder is None:
        _load_model()
    return _embedder


def embed_text(text: str) -> np.ndarray:
    """单条文本编码 → float32[512]"""
    model = _get_embedder()
    vec = list(model.embed(text))
    return np.array(vec[0], dtype=np.float32)


def embed_batch(texts: list) -> list:
    """批量编码 → list of float32[512]"""
    model = _get_embedder()
    vecs = model.embed(texts)
    return [np.array(v, dtype=np.float32) for v in vecs]


def encode_blob(vec: np.ndarray) -> bytes:
    """float32[512] → BLOB"""
    return vec.tobytes()


def decode_blob(blob: bytes) -> np.ndarray:
    """BLOB → float32[512]"""
    return np.frombuffer(blob, dtype=np.float32)


def cosine_similarity(query_vec: np.ndarray, stored_vecs: np.ndarray) -> np.ndarray:
    """
    余弦相似度（bge 输出已归一化，等价于点积）
    query_vec: (512,)
    stored_vecs: (N, 512)
    返回: (N,)
    """
    return np.dot(stored_vecs, query_vec)


def compute_all(force=False):
    """
    批量计算所有缺少 embedding 的记忆，存入 DB。
    force=True 则重新计算全部（覆盖已有）。
    """
    import sqlite3

    model = _get_embedder()
    conn = get_conn()
    conn.row_factory = sqlite3.Row

    if force:
        rows = conn.execute(
            "SELECT id, topic, content FROM memories WHERE archived=0 OR archived IS NULL"
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT id, topic, content FROM memories WHERE (archived=0 OR archived IS NULL) AND embedding IS NULL"
        ).fetchall()

    if not rows:
        print("✅ 所有记忆已有 embedding")
        conn.close()
        return

    texts = [(r['topic'] or '') + ' ' + (r['content'] or '') for r in rows]
    vecs = embed_batch(texts)

    conn.executemany("UPDATE memories SET embedding = ? WHERE id = ?",
                     [(encode_blob(v), rows[i]['id']) for i, v in enumerate(vecs)])

    conn.commit()
    print(f"✅ 已为 {len(rows)} 条记忆计算向量嵌入")
    conn.close()


def vector_search(query: str, limit=10, category=None, source=None, min_score=0.35):
    """
    向量语义搜索：
    1. 编码查询
    2. 加载所有存储的 embedding
    3. 余弦相似度排序
    4. 过滤低于 min_score 的结果
    5. 返回 top-K
    """
    import sqlite3

    model = _get_embedder()
    query_vec = embed_text(query)

    conn = get_conn()
    conn.row_factory = sqlite3.Row

    where = ["embedding IS NOT NULL", "(archived=0 OR archived IS NULL)"]
    params = []
    if category:
        where.append("classification = ?")
        params.append(category)
    if source:
        where.append("source = ?")
        params.append(source)

    rows = conn.execute(
        f"SELECT id, topic, content, classification, source, importance, "
        f"created_at, last_accessed, tags, related_to, embedding, confidence "
        f"FROM memories WHERE {' AND '.join(where)}",
        params
    ).fetchall()

    if not rows:
        print(f"📭 向量搜索「{query}」— 无 embedding 数据")
        conn.close()
        return []

    stored_vecs = np.stack([decode_blob(r['embedding']) for r in rows])
    scores = cosine_similarity(query_vec, stored_vecs)

    results = []
    for i, row in enumerate(rows):
        results.append({
            'id': row['id'],
            'topic': row['topic'],
            'content': row['content'],
            'classification': row['classification'],
            'source': row['source'],
            'importance': row['importance'],
            'created_at': row['created_at'],
            'last_accessed': row['last_accessed'],
            'tags': row['tags'],
            'related_to': row['related_to'],
            'confidence': row['confidence'],
            '_vector_score': round(float(scores[i]), 4),
        })

    results.sort(key=lambda x: x['_vector_score'], reverse=True)
    results = [r for r in results if r['_vector_score'] >= min_score]
    conn.close()

    return results[:limit]


def hybrid_search(query: str, limit=10, category=None, source=None):
    """
    混合搜索：向量 + FTS5 两路融合
    - 向量结果按余弦相似度
    - FTS5 结果按匹配度
    - 两路合并去重，按混合评分排序
    """
    import sqlite3

    vec_results = vector_search(query, limit=limit * 2, category=category, source=source)
    fts_results = _fts5_search(query, limit=limit * 2, category=category, source=source)

    merged = {}
    for r in vec_results:
        merged[r['id']] = r
        merged[r['id']]['_fts_match'] = False

    for r in fts_results:
        if r['id'] in merged:
            merged[r['id']]['_fts_match'] = True
        else:
            r['_fts_match'] = True
            merged[r['id']] = r

    scored = []
    for rid, r in merged.items():
        vec_score = r.get('_vector_score', 0.0) or 0.0
        fts_bonus = 5.0 if r.get('_fts_match') else 0.0
        vec_bonus = vec_score * 15.0

        from core import compute_memory_score
        r['_hybrid_score'] = compute_memory_score(r, fts_bonus=fts_bonus, vec_bonus=vec_bonus)
        r['_confidence'] = r.get('confidence') or 0.7
        scored.append(r)

    scored.sort(key=lambda x: x['_hybrid_score'], reverse=True)
    return scored[:limit]


def _fts5_search(query: str, limit=10, category=None, source=None):
    """FTS5 搜索（内部用）"""
    import sqlite3

    conn = get_conn()
    conn.row_factory = sqlite3.Row

    try:
        where = ["(archived=0 OR archived IS NULL)"]
        params = []
        if category:
            where.append("classification = ?")
            params.append(category)
        if source:
            where.append("source = ?")
            params.append(source)

        from core import _clean_fts5_query
        fts5_query = _clean_fts5_query(query)
        sql = ("SELECT m.* FROM memories m JOIN memories_fts f ON m.id = f.rowid "
               f"WHERE memories_fts MATCH ? AND {' AND '.join(where)} ORDER BY rank LIMIT ?")
        params = [fts5_query] + params + [limit]

        rows = conn.execute(sql, params).fetchall()
        results = []
        for r in rows:
            results.append({
                'id': r['id'],
                'topic': r['topic'],
                'content': r['content'],
                'classification': r['classification'],
                'source': r['source'],
                'importance': r['importance'],
                'created_at': r['created_at'],
                'last_accessed': r['last_accessed'],
                'tags': r['tags'],
                'related_to': r['related_to'],
                'confidence': r['confidence'],
            })
        conn.close()
        return results
    except Exception as e:
        conn.close()
        return []


def is_available():
    """检查向量模型是否可用"""
    try:
        _load_model()
        return True
    except Exception as e:
        print(f"⚠️ 向量模型不可用: {e}")
        return False


# 向后兼容
def semantic_search(query, limit=10, category=None, source=None):
    """语义搜索（向后兼容 → 向量混合搜索）"""
    results = hybrid_search(query, limit=limit, category=category, source=source)
    if not results:
        print(f"📭 语义搜索「{query}」无结果")
        return

    from timeline import _show_timeline

    print(f"🔮 向量语义搜索「{query}」(top {len(results)}):")
    for r in results:
        vec_tag = f" 余弦={r.get('_vector_score', 0):.3f}" if r.get('_vector_score') else ""
        fts_tag = " +FTS5" if r.get('_fts_match') else ""
        print(f"\n[#{r['id']}] {r['classification']}/{r['topic']} ★{r['importance']}{vec_tag}{fts_tag}")
        print(f"    时间: {r['created_at']}  来源: {r['source']}")
        content = (r['content'] or '')[:200]
        print(f"    内容: {content}{'...' if r['content'] and len(r['content'])>200 else ''}")

    if len(results) >= 2:
        _show_timeline([(r, r.get('_vector_score', 0) * 100) for r in results])
