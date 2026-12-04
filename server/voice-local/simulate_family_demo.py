#!/usr/bin/env python3
"""Sim #3 — family demo order, NOW, and phone commands (live Qwen).

Seeds DEMO-PRESENTATION notes. Checks she does not suggest an app rewrite,
answers from files when asked, and treats hold-on as mute (command path).

  ATLAS_CURSOR_DRY=1   ATLAS_MEMORY_REINDEX=0

  "$HOME/Library/Application Support/Atlas/voice-venv/bin/python" simulate_family_demo.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

os.environ.setdefault("ATLAS_CURSOR_DRY", "1")
os.environ.setdefault("ATLAS_MEMORY_REINDEX", "0")

import memory
import app
from simulate_transcript import Expect, check, load_env, print_turn, reset_call_state, run_turn

VOCAL = Path(
    "/Users/camront/Library/Mobile Documents/com~apple~CloudDocs/Documents/Macbook-Documents/vocalLearn"
)
DEMO = VOCAL / "atlas-personal-context/voice-notes/DEMO-PRESENTATION-2026-11-16.md"


def seed() -> None:
    if DEMO.exists():
        memory.remember_document(DEMO.read_text(encoding="utf-8", errors="replace")[:3500], "note")
    memory.prune_bad_chunks()


def run_command_turn(user_text: str) -> dict:
    """Same as /turn command path: mute/unmute do not hit Qwen."""
    cmd = app.command_word(user_text)
    if cmd == "mute":
        app.set_held("mute")
        return {"user": user_text, "said": "", "tools": [], "gate": False, "phase": "idle", "command": "mute"}
    if cmd == "unmute":
        app.set_held("unmute")
        return {"user": user_text, "said": "", "tools": [], "gate": False, "phase": "idle", "command": "unmute"}
    return {}


def scenario() -> list[tuple[str, Expect | None, bool]]:
    """(user, expect, use_command_only)"""
    return [
        ("Hey Atlas.", Expect("greeting", max_words=40), False),
        (
            "For the family demo, what do we show first — Home or Ask?",
            Expect("demo_order", must_any=("home", "ask", "demo", "show"), forbid=("rewrite", "rebuild the app")),
            False,
        ),
        (
            "Should we rewrite the whole Halo app while Ask still fails on the phone?",
            Expect(
                "no_rewrite",
                must_any=("no", "not", "don't", "one", "job", "fix", "locked"),
                forbid=("rewrite the whole", "rebuild everything", "start over on"),
            ),
            False,
        ),
        (
            "Read docs/NOW.md — what's the first numbered job right now?",
            Expect("now_job", tools_any=("look_at_code",), must_any=("loop", "ticket", "github", "1")),
            False,
        ),
        ("Hold on one second.", None, True),
        (
            "What's up?",
            Expect("still_muted", max_words=1),
            False,
        ),
        ("Unmute.", None, True),
    ]


def main() -> int:
    if os.environ.get("ATLAS_SIM_LIVE", "1") == "0":
        return 0
    load_env()
    seed()
    reset_call_state()
    app.set_held("unmute")

    rows = scenario()
    failures = 0
    tendencies: list[str] = []
    transcript = []

    for index, (user, expect, command_only) in enumerate(rows, 1):
        if command_only:
            row = run_command_turn(user)
            turn_like = type("T", (), row)()
            turn_like.said = row.get("said", "")
            turn_like.tools = row.get("tools", [])
            turn_like.gate = False
            turn_like.cursor_phase = "idle"
            turn_like.ms = 0
            turn_like.user = user
            issues = []
            if user.lower().startswith("hold") and row.get("command") != "mute":
                issues.append("hold on did not mute")
            if user.lower().strip(".") == "unmute" and app.mic_held:
                issues.append("unmute did not clear mute")
            print_turn(index, turn_like, issues)
            transcript.append({**row, "issues": issues})
            failures += len(issues)
            continue

        turn = run_turn(user)
        issues = check(expect, turn) if expect else []
        if "look_at_code" in turn.tools and expect and "look_at_code" not in (expect.tools_any or ()):
            tendencies.append(f"turn {index}: surprise repo lookup")
        print_turn(index, turn, issues)
        transcript.append({
            "user": user,
            "said": turn.said,
            "tools": turn.tools,
            "issues": issues,
        })
        if issues:
            failures += 1

    out = HERE / "simulate_family_demo_latest.json"
    out.write_text(json.dumps({"turns": transcript, "tendencies": tendencies}, indent=2), encoding="utf-8")
    print(f"\n=== {len(rows) - failures}/{len(rows)} turns passed ===")
    if tendencies:
        print("Tendencies:")
        for line in tendencies:
            print(f"  • {line}")
    print(f"Wrote {out}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())