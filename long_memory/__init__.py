"""长期记忆系统 — 模块化包

用法:
  import long_memory as lm
  lm.remember(...)
  lm.search(...)
  lm.link(1, 2, 'depends_on')

  # 或 CLI:
  python3 -m long_memory search ...   (推荐)
  python3 long_memory.py search ...   (向后兼容)
"""
from .db import DB, get_conn, _touch_accessed, ALLOWED_CLASSIFICATIONS
from .core import (
    remember, search, list_categories,
    remember_rule, update_memory, delete_memory, import_markdown,
    _score,
)
from .search_more import inject, recent_changes, recent
from .maintenance import decay, deduplicate, consolidate
from .timeline import (
    events, _show_timeline,
    link_memories, unlink_memories, get_related, show_related,
)
from .extraction import extract
from .embedding import (
    hybrid_search, vector_search, semantic_search,
    compute_all, is_available, embed_text, embed_batch,
)
from .graph import (
    link, unlink, get_links, get_graph, auto_link, show_graph,
    ALLOWED_RELATIONS,
)
from .scenario import (
    build_scenarios, list_scenarios, show_scenario, delete_scenario,
)
from .narrative import (
    build_chain, search_chain,
)
from .cross_link import (
    cross_link_scenarios,
)
