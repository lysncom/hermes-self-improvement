"""CLI entry point for universal agent long-term memory."""
import sys
from .db import DB, get_conn, set_db_path
from .core import (
    remember, search, list_categories, list_sources,
    remember_rule, update_memory, delete_memory, import_markdown,
)
from .embedding import semantic_search
from .search_more import inject, recent_changes, recent
from .maintenance import decay, deduplicate, consolidate
from .timeline import events, link_memories, unlink_memories, show_related
from .extraction import extract


def get_opt(name, default=None):
    """Get value following --flag, avoiding swallowing another --flag."""
    if name in sys.argv:
        idx = sys.argv.index(name)
        if idx + 1 < len(sys.argv):
            val = sys.argv[idx + 1]
            if val.startswith('--'):
                return default
            return val
    return default


def main():
    db_override = get_opt('--db')
    if db_override:
        set_db_path(db_override)

    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(0)

    action = sys.argv[1]

    if action == 'init':
        conn = get_conn()
        conn.close()
        from . import db as db_mod
        print(f"✅ Initialized memory database: {db_mod.DB}")
        return

    if action == 'stats':
        conn = get_conn()
        active = conn.execute("SELECT COUNT(*) FROM memories WHERE archived IS NULL OR archived = 0").fetchone()[0]
        archived = conn.execute("SELECT COUNT(*) FROM memories WHERE archived = 1").fetchone()[0]
        print(f"📊 Memories: active={active}, archived={archived}, total={active + archived}")
        for r in conn.execute("SELECT tier, COUNT(*) c FROM memories WHERE archived IS NULL OR archived = 0 GROUP BY tier ORDER BY c DESC"):
            print(f"  tier[{r['tier'] or 'null'}]: {r['c']}")
        conn.close()
        return

    if action == 'remember':
        if len(sys.argv) < 5:
            print("用法: remember <category> <topic> <content> [--tags t1,t2] [--importance N] [--source name] [--expires YYYY-MM-DD|30d|90d] [--subject name] [--confidence 0.0-1.0]")
            sys.exit(1)
        cat, topic, content = sys.argv[2], sys.argv[3], sys.argv[4]
        tags = get_opt('--tags', '')
        importance = int(get_opt('--importance', '3'))
        source = get_opt('--source', 'agent')
        expires = get_opt('--expires', '')
        subject = get_opt('--subject', 'self')
        confidence = float(get_opt('--confidence', '0.7'))
        remember(cat, topic, content, tags, importance, source, expires, subject, confidence)

    elif action == 'search':
        if len(sys.argv) < 3:
            print("用法: search <query> [--category cat] [--source name] [--limit N] [--tier hot|warm|cold] [--include-archived]")
            sys.exit(1)
        query = sys.argv[2]
        cat = get_opt('--category')
        src = get_opt('--source')
        limit = int(get_opt('--limit', '10'))
        tier = get_opt('--tier')
        include_archived = '--include-archived' in sys.argv
        if '--semantic' in sys.argv:
            semantic_search(query, limit=limit, category=cat, source=src)
        else:
            search(query, cat, src, limit, include_archived=include_archived, tier=tier)

    elif action == 'recent':
        cat = get_opt('--category')
        src = get_opt('--source')
        limit = int(get_opt('--limit', '10'))
        recent(cat, src, limit)

    elif action == 'list-sources':
        list_sources()

    elif action == 'remember-rule':
        if len(sys.argv) < 4:
            print('用法: remember-rule "标题" "内容" [--importance N] [--tags t1,t2] [--source name]')
            sys.exit(1)
        topic, content = sys.argv[2], sys.argv[3]
        importance = int(get_opt('--importance', '4'))
        tags = get_opt('--tags', 'rule')
        source = get_opt('--source', 'agent')
        remember_rule(topic, content, importance, tags, source)

    elif action == 'list-categories':
        list_categories()

    elif action == 'extract':
        if len(sys.argv) >= 3 and not sys.argv[2].startswith('--'):
            text = sys.argv[2]
        else:
            text = sys.stdin.read()
        src = get_opt('--source', 'agent')
        auto = '--auto-store' in sys.argv
        min_imp = int(get_opt('--min-importance', '3'))
        extract(text, src, auto, min_imp)

    elif action == 'inject':
        limit = int(get_opt('--limit', '5'))
        inject(limit)

    elif action == 'recent-changes':
        since = int(get_opt('--since', '24'))
        recent_changes(since)

    elif action == 'deduplicate':
        dry = '--dry-run' in sys.argv
        deduplicate(dry)

    elif action == 'decay':
        dry = '--dry-run' in sys.argv
        decay(dry_run=dry)

    elif action == 'events':
        topic = get_opt('--topic')
        window = int(get_opt('--window', '30'))
        limit = int(get_opt('--limit', '20'))
        events(topic, window, limit)

    elif action == 'consolidate':
        dry_run = not ('--no-dry-run' in sys.argv)
        min_records = int(get_opt('--min-records', '2'))
        consolidate(dry_run, min_records)

    elif action == 'update':
        if len(sys.argv) < 4:
            print("用法: update <id> [--topic ...] [--content ...] [--tags ...] [--importance N] [--source name] [--classification cat]")
            sys.exit(1)
        mid = int(sys.argv[2])
        kwargs = {}
        for opt, val in [('--topic', 'topic'), ('--content', 'content'), ('--tags', 'tags'), ('--importance', 'importance'), ('--source', 'source'), ('--classification', 'classification')]:
            v = get_opt(opt)
            if v is not None:
                kwargs[val] = int(v) if val == 'importance' else v
        if kwargs:
            update_memory(mid, **kwargs)
        else:
            print("❌ 请至少指定一个更新字段")

    elif action == 'delete':
        if len(sys.argv) < 3:
            print("用法: delete <id>")
            sys.exit(1)
        delete_memory(int(sys.argv[2]))

    elif action == 'link':
        if len(sys.argv) < 4:
            print("用法: link <id1> <id2>")
            sys.exit(1)
        link_memories(int(sys.argv[2]), int(sys.argv[3]))

    elif action == 'unlink':
        if len(sys.argv) < 4:
            print("用法: unlink <id1> <id2>")
            sys.exit(1)
        unlink_memories(int(sys.argv[2]), int(sys.argv[3]))

    elif action == 'related':
        if len(sys.argv) < 3:
            print("用法: related <id> [--depth N]")
            sys.exit(1)
        depth = int(get_opt('--depth', '1'))
        show_related(int(sys.argv[2]), depth)

    elif action == 'import-markdown':
        file_path = get_opt('--file')
        if not file_path and len(sys.argv) >= 3 and not sys.argv[2].startswith('--'):
            file_path = sys.argv[2]
        if not file_path:
            print("用法: import-markdown <path/to/file.md> [--category knowledge] [--source migration]")
            sys.exit(1)
        cat = get_opt('--category', 'knowledge')
        src = get_opt('--source', 'migration')
        import_markdown(file_path, category=cat, source=src)

    else:
        print(f"未知动作: {action}")
        print(__doc__)


if __name__ == '__main__':
    main()
