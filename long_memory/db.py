"""Database connection and schema management."""
import os
import sqlite3
from pathlib import Path


def _resolve_shared_db():
    """Resolve the database path from AGENT_MEMORY_DB or default ~/.agent-memory/long_memory.db."""
    env_db = os.environ.get("AGENT_MEMORY_DB")
    if env_db:
        path = Path(env_db).expanduser()
    else:
        path = Path.home() / ".agent-memory" / "long_memory.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    return str(path)


def set_db_path(db_path):
    """Override the active database path at runtime."""
    global DB
    path = Path(db_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    DB = str(path)
    return DB


DB = _resolve_shared_db()
ALLOWED_CLASSIFICATIONS = (
    "user", "project", "health", "knowledge", "decision",
    "rule", "preference", "workflow", "error", "config",
)

# -- jieba 中文分词 ----------------------------------------------------

_jieba = None

def _get_jieba():
    global _jieba
    if _jieba is None:
        try:
            import jieba
            jieba.setLogLevel(20)
            _jieba = jieba
        except ImportError:
            _jieba = False
    return _jieba if _jieba is not False else None

def jieba_tokenize(text):
    """用 jieba 分词，返回空格分隔的 token 串"""
    if not text:
        return ""
    jb = _get_jieba()
    if jb is None:
        return str(text) if text else ""
    return " ".join(jb.cut(str(text)))


def _ensure_db(conn):
    """Initialize database schema on first connection (idempotent)."""
    # -- 迁移：逐列添加（幂等） --
    for col_sql in [
        "ALTER TABLE memories ADD COLUMN tier TEXT DEFAULT 'warm' CHECK(tier IN ('hot','warm','cold'))",
        "ALTER TABLE memories ADD COLUMN embedding BLOB",
        "ALTER TABLE memories ADD COLUMN confidence REAL DEFAULT 0.7",
        "ALTER TABLE memories ADD COLUMN subject TEXT DEFAULT 'self'",
        "ALTER TABLE memories ADD COLUMN content_hash TEXT DEFAULT ''",
    ]:
        try:
            conn.execute(col_sql)
        except sqlite3.OperationalError:
            pass

    conn.executescript("""
        -- 移除旧的 FTS5 自动触发器（现在由 remember() 手动管理）
        DROP TRIGGER IF EXISTS memories_ai;
        DROP TRIGGER IF EXISTS memories_ad;
        DROP TRIGGER IF EXISTS memories_au;

        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            classification TEXT NOT NULL CHECK(classification IN (
                'user','project','health','knowledge','decision',
                'rule','preference','workflow','error','config'
            )),
            topic TEXT NOT NULL,
            content TEXT NOT NULL,
            tags TEXT DEFAULT '',
            importance INTEGER DEFAULT 3 CHECK(importance BETWEEN 1 AND 5),
            source TEXT DEFAULT 'agent',
            created_at DATETIME DEFAULT (datetime('now','localtime')),
            updated_at DATETIME DEFAULT (datetime('now','localtime')),
            expires_at TEXT,
            archived INTEGER DEFAULT 0,
            last_accessed DATETIME,
            related_to TEXT DEFAULT '',
            tier TEXT DEFAULT 'warm' CHECK(tier IN ('hot','warm','cold','dormant')),
            embedding BLOB,
            confidence REAL DEFAULT 0.7,
            subject TEXT DEFAULT 'self',
            content_hash TEXT DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS idx_mem_tier ON memories(tier);
        CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
            topic, content, tags,
            content='memories',
            content_rowid='id',
            tokenize='unicode61'
        );
        CREATE INDEX IF NOT EXISTS idx_mem_class_created ON memories(classification, created_at);
        CREATE INDEX IF NOT EXISTS idx_mem_source_created ON memories(source, created_at);
        CREATE INDEX IF NOT EXISTS idx_mem_archived ON memories(archived);

        -- 知识图谱：记忆间关联关系
        CREATE TABLE IF NOT EXISTS memory_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
            target_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
            relation_type TEXT NOT NULL CHECK(relation_type IN (
                'depends_on','solves','contradicts','references','updates','caused_by','similar_to','related_to'
            )),
            weight REAL DEFAULT 1.0,
            created_by TEXT DEFAULT 'auto',
            created_at DATETIME DEFAULT (datetime('now','localtime')),
            UNIQUE(source_id, target_id, relation_type)
        );
        CREATE INDEX IF NOT EXISTS idx_links_source ON memory_links(source_id);
        CREATE INDEX IF NOT EXISTS idx_links_target ON memory_links(target_id);
        CREATE INDEX IF NOT EXISTS idx_links_type ON memory_links(relation_type);

        -- L2 场景聚合：场景块
        CREATE TABLE IF NOT EXISTS scenarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            description TEXT,
            keywords TEXT DEFAULT '',
            importance INTEGER DEFAULT 3 CHECK(importance BETWEEN 1 AND 5),
            source TEXT DEFAULT 'auto',
            memory_count INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT (datetime('now','localtime')),
            updated_at DATETIME DEFAULT (datetime('now','localtime'))
        );

        CREATE TABLE IF NOT EXISTS scenario_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scenario_id INTEGER NOT NULL REFERENCES scenarios(id) ON DELETE CASCADE,
            memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
            relevance_score REAL DEFAULT 0.5,
            UNIQUE(scenario_id, memory_id)
        );

        CREATE INDEX IF NOT EXISTS idx_sc_items_scenario ON scenario_items(scenario_id);
        CREATE INDEX IF NOT EXISTS idx_sc_items_memory ON scenario_items(memory_id);
        CREATE INDEX IF NOT EXISTS idx_scenarios_keywords ON scenarios(keywords);

        -- L0 原始对话存储
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user','assistant')),
            content TEXT NOT NULL,
            turn INTEGER DEFAULT 0,
            created_at DATETIME DEFAULT (datetime('now','localtime'))
        );
        CREATE INDEX IF NOT EXISTS idx_conv_session ON conversations(session_id, created_at);
        CREATE VIRTUAL TABLE IF NOT EXISTS conversations_fts USING fts5(
            content, tokenize='unicode61',
            content='conversations', content_rowid='id'
        );
    """)

def get_conn():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    _ensure_db(conn)
    return conn


# -- 连接复用（模块级单例）------------------------------------------------

_shared_conn = None
_shared_conn_depth = 0

def shared_conn():
    """返回复用的模块级连接（引用计数，嵌套安全）。调用方用完必须调 release_shared_conn()。"""
    global _shared_conn, _shared_conn_depth
    if _shared_conn is None:
        _shared_conn = sqlite3.connect(DB)
        _shared_conn.row_factory = sqlite3.Row
        _shared_conn.execute("PRAGMA journal_mode=WAL")
        _ensure_db(_shared_conn)
    _shared_conn_depth += 1
    return _shared_conn

def release_shared_conn():
    """释放一次引用。引用计数归零时关闭连接。"""
    global _shared_conn, _shared_conn_depth
    if _shared_conn_depth > 0:
        _shared_conn_depth -= 1
    if _shared_conn_depth == 0 and _shared_conn is not None:
        try:
            _shared_conn.close()
        except Exception:
            pass
        _shared_conn = None


# -- 访问追踪 ----------------------------------------------------------

def _touch_accessed(memory_ids):
    """更新指定记忆的 last_accessed 时间戳"""
    if not memory_ids:
        return
    conn = get_conn()
    placeholders = ','.join('?' * len(memory_ids))
    conn.execute(
        f"UPDATE memories SET last_accessed=datetime('now','localtime') WHERE id IN ({placeholders})",
        memory_ids
    )
    conn.commit()
    conn.close()


# -- FTS5 重建（jieba 分词） --------------------------------------------

def rebuild_fts():
    """清空并重建 FTS5 索引（原始文本，unicode61 分词）"""
    conn = get_conn()
    conn.execute("DELETE FROM memories_fts")
    rows = conn.execute(
        "SELECT id, topic, content, tags FROM memories WHERE archived IS NULL OR archived = 0"
    ).fetchall()
    for r in rows:
        conn.execute(
            "INSERT INTO memories_fts (rowid, topic, content, tags) VALUES (?, ?, ?, ?)",
            (r['id'], r['topic'], r['content'], r['tags'] or '')
        )
    conn.commit()
    print(f"FTS5 重建完成: {len(rows)} 条记忆已索引")
    conn.close()