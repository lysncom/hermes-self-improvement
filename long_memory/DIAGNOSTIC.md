# Long-Term Memory Diagnostic Checklist

Cross-platform health check for **Agent Long Memory** (`Linux` / `macOS` / `Windows`).

## 1. Verify Environment & Database Path

By default the database lives at `~/.agent-memory/long_memory.db` (or `$AGENT_MEMORY_DB` if set, or `--db <path>`).

```bash
python -m long_memory stats
```

Expected: prints active/archived counts and tier distribution without SQLite errors.

## 2. Check Schema & Integrity

```bash
python -c "
import os, sqlite3
from pathlib import Path
db = os.environ.get('AGENT_MEMORY_DB', str(Path.home() / '.agent-memory' / 'long_memory.db'))
c = sqlite3.connect(db)
print('quick_check:', c.execute('PRAGMA quick_check').fetchone()[0])
print('memories:', c.execute('SELECT count(*) FROM memories').fetchone()[0])
print('active:', c.execute('SELECT count(*) FROM memories WHERE archived=0').fetchone()[0])
"
```

## 3. Verify Search (FTS5 + LIKE + Optional Vector)

```bash
python -m long_memory search "config" --limit 5
python -m long_memory list-categories
python -m long_memory list-sources
```

If semantic search (`--semantic`) is enabled, verify `numpy` and `fastembed` are installed:

```bash
python -c "import numpy, fastembed; print('Vector search OK')"
```

## 4. Check Maintenance & Deduplication

```bash
python -m long_memory decay --dry-run
python -m long_memory deduplicate --dry-run
python -m long_memory consolidate
```

## 5. Multi-Node Sync Health (Optional)

If using `sync/memory_sync_agent.py`, run `verify` against each node configuration and compare `content_digest` and `memory_state_digest`.
