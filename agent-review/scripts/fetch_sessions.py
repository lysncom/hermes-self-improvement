#!/usr/bin/env python3
"""
Agent Review — Session Fetcher
Reads state.db and returns recent session summaries.
Used by agent-review to filter noise before deep analysis.
"""
import sqlite3
import json
import time
import os
from pathlib import Path

AGENT_STATE_DB = os.getenv("AGENT_STATE_DB") or os.getenv("HERMES_HOME")
DB_PATH = Path(AGENT_STATE_DB) if (AGENT_STATE_DB and AGENT_STATE_DB.endswith(".db")) else (Path(AGENT_STATE_DB or (Path.home() / ".agent-memory")) / "state.db")


def fetch_sessions(days: int = 7, limit: int = 50):
    if not DB_PATH.exists():
        return {"error": f"DB not found: {DB_PATH}"}

    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    cutoff = time.time() - (days * 86400)

    sessions = conn.execute(
        """SELECT id, source, model, message_count, tool_call_count, started_at
           FROM sessions WHERE started_at > ? ORDER BY started_at DESC LIMIT ?""",
        (cutoff, limit),
    ).fetchall()

    results = []
    for s in sessions:
        # Get first user message as session summary
        first_msg = conn.execute(
            "SELECT content FROM messages WHERE session_id=? AND role='user' ORDER BY timestamp LIMIT 1",
            (s["id"],),
        ).fetchone()

        results.append({
            "session_id": s["id"],
            "source": s["source"],
            "model": s["model"],
            "message_count": s["message_count"],
            "tool_call_count": s["tool_call_count"],
            "started_at": s["started_at"],
            "first_message": (first_msg["content"][:120] if first_msg else "(empty)"),
        })

    conn.close()

    # Sort by tool_call_count desc (more tools = more likely interesting)
    results.sort(key=lambda x: x["tool_call_count"], reverse=True)

    return {
        "count": len(results),
        "days": days,
        "sessions": results,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=7)
    parser.add_argument("--limit", type=int, default=50)
    parser.add_argument("--json", action="store_true", help="JSON output")
    args = parser.parse_args()

    data = fetch_sessions(days=args.days, limit=args.limit)

    if args.json:
        print(json.dumps(data, indent=2, default=str))
    else:
        print(f"Sessions: {data['count']} (last {data['days']} days)")
        print(f"{'TOOLS':>5} {'MSGS':>5}  SOURCE          FIRST MESSAGE")
        print("-" * 80)
        for s in data["sessions"]:
            print(f"{s['tool_call_count']:>5} {s['message_count']:>5}  "
                  f"{s['source'][:15]:<15} {s['first_message'][:50]}")
