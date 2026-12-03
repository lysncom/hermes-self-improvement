#!/usr/bin/env python3
"""
Agent Review — Metrics Tracker
Stores daily review snapshots for learning curve visualization.
"""
import json
import time
import os
from pathlib import Path

SKILL_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = SKILL_DIR / "data"
METRICS_FILE = DATA_DIR / "metrics.json"


def load_metrics():
    if METRICS_FILE.exists():
        return json.loads(METRICS_FILE.read_text())
    return []


def save_snapshot(data: dict):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    history = load_metrics()

    snapshot = {
        "date": time.strftime("%Y-%m-%d %H:%M"),
        "timestamp": time.time(),
        **data,
    }
    history.append(snapshot)

    # Keep last 90 days
    if len(history) > 90:
        history = history[-90:]

    METRICS_FILE.write_text(json.dumps(history, indent=2, ensure_ascii=False))
    return snapshot


def print_history():
    history = load_metrics()
    if not history:
        print("No metrics yet.")
        return

    print(f"{'Date':<18} {'Sessions':>9} {'Corrections':>13} {'Fixes':>7}")
    print("-" * 52)
    for h in history:
        print(f"{h['date']:<18} {h.get('sessions_analyzed',0):>9} "
              f"{h.get('corrections_found',0):>13} {h.get('fixes_applied',0):>7}")

    # Trend
    if len(history) >= 2:
        first = history[0].get("corrections_found", 0)
        last = history[-1].get("corrections_found", 0)
        trend = "🔽" if last < first else ("🔼" if last > first else "➡️")
        print(f"\nTrend: {first} → {last} {trend}")


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd")

    save_p = sub.add_parser("save")
    save_p.add_argument("--corrections", type=int, default=0, help="User corrections found")
    save_p.add_argument("--fixes", type=int, default=0, help="Fixes applied")
    save_p.add_argument("--sessions", type=int, default=0, help="Sessions analyzed")

    sub.add_parser("history")

    args = parser.parse_args()

    if args.cmd == "save":
        snap = save_snapshot({
            "sessions_analyzed": args.sessions,
            "corrections_found": args.corrections,
            "fixes_applied": args.fixes,
        })
        print(f"Snapshot saved: {snap['date']}")

    elif args.cmd == "history":
        print_history()
    else:
        parser.print_help()
