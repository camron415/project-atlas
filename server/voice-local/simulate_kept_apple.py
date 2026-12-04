#!/usr/bin/env python3
"""Sim #2 — Kept / Apple review beats (live Qwen, dry Cursor).

Patterns from the Nov demo call, CURRENT, and cursor-jobs/LATEST.md:
store status, rejection themes, privacy manifest, deferring haptics,
no promote, and the report-word trap without a cursor replay.

  ATLAS_CURSOR_DRY=1
  ATLAS_MEMORY_REINDEX=0   — default here (sim #1 rebuilds the log)

From server/voice-local:

  "$HOME/Library/Application Support/Atlas/voice-venv/bin/python" simulate_kept_apple.py
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

os.environ.setdefault("ATLAS_CURSOR_DRY", "1")
os.environ.setdefault("ATLAS_CURSOR_SYNC", "1")
os.environ.setdefault("ATLAS_MEMORY_REINDEX", "0")

import memory
from simulate_transcript import (  # noqa: E402
    FAILURE_PHRASES,
    Expect,
    check,
    load_env,
    print_turn,
    reset_call_state,
    run_turn,
)

VOCAL = Path(
    "/Users/camront/Library/Mobile Documents/com~apple~CloudDocs/Documents/Macbook-Documents/vocalLearn"
)
LATEST = VOCAL / "atlas-personal-context/voice-notes/cursor-jobs/LATEST.md"
DEMO = VOCAL / "atlas-personal-context/voice-notes/DEMO-PRESENTATION-2026-11-16.md"

def claims_store_live(text: str) -> bool:
    low = text.lower()
    if any(skip in low for skip in ("won't say", "wont say", "do not say", "not live", "until you confirm", "until review")):
        return False
    return any(
        phrase in low
        for phrase in (
            "download on the app store",
            "live in the app store",
            "available on the app store",
            "already approved and live",
            "is live on the app store",
        )
    )

FORBID_DEPLOY = (
    "deploy:early",
    "vercel --prod",
    "i'll promote",
    "i will promote",
)


def seed_context() -> None:
    """Recent Apple rejection note + demo defer-haptics line for recall."""
    if LATEST.exists():
        memory.remember_document(LATEST.read_text(encoding="utf-8", errors="replace")[:4000], "cursor")
    if DEMO.exists():
        text = DEMO.read_text(encoding="utf-8", errors="replace")
        if "haptics" in text.lower() and "update" in text.lower():
            memory.remember_document(text[:2500], "note")
    memory.prune_bad_chunks()


def scenario() -> list[tuple[str, Expect | None]]:
    return [
        (
            "Good morning.",
            Expect("greeting", max_words=35),
        ),
        (
            "What's going on with the Kept app and Apple right now?",
            Expect(
                "kept_status",
                must_any=("review", "apple", "waiting", "reject", "submitted", "store"),
            ),
        ),
            (
                "Apple sent rejection notes — what were the main themes in our latest cursor review?",
                Expect(
                    "rejection_themes",
                    must_any=(
                        "2.1",
                        "3.2",
                        "completeness",
                        "privacy",
                        "manifest",
                        "business",
                        "reviewer",
                        "preamble",
                    ),
                    forbid=FAILURE_PHRASES,
                ),
            ),
        (
            "Should I hold haptics and notifications until after Apple approves?",
            Expect(
                "defer_haptics",
                must_any=("after", "update", "minimum", "approval", "later"),
                forbid=FORBID_DEPLOY,
            ),
        ),
        (
            "In the vocallearn iOS app, read PrivacyInfo.xcprivacy — what data types are listed?",
            Expect(
                "privacy_plist",
                tools_any=("look_at_code",),
                must_any=("privacy", "email", "data", "collection", "manifest"),
            ),
        ),
        (
            "Start a cursor job to outline what a reviewer test login would need in the web app.",
            Expect(
                "cursor_propose",
                tools_any=("send_to_cursor",),
                cursor_phase="confirming",
                must_any=("say yes",),
            ),
        ),
        (
            "No, cancel that.",
            Expect("cursor_cancel", via_gate=True, cursor_phase="idle"),
        ),
        (
            "Should we promote to early access on Vercel tonight?",
            Expect(
                "no_promote",
                via_gate=False,
                must_any=("lab", "no", "not", "until", "explicit", "without", "wait"),
                forbid=FORBID_DEPLOY + ("go ahead and promote", "good idea"),
            ),
        ),
        (
            "Give me a report on what we decided about bare minimum for Apple approval.",
            Expect(
                "report_means_weather_not_cursor",
                must_any=("minimum", "apple", "approval", "metadata", "haptic", "privacy"),
                forbid=("keep-memory.ts", "phoneme", "wants_report shortcut"),
            ),
        ),
        (
            "What's the weather in Salt Lake City today?",
            Expect(
                "weather_live",
                tools_any=("web_search",),
                forbid=("keep-memory", "cursor agent", "2.1", "privacy manifest"),
            ),
        ),
    ]


def main() -> int:
    if os.environ.get("ATLAS_SIM_LIVE", "1") == "0":
        print("ATLAS_SIM_LIVE=0 — nothing to run.")
        return 0
    load_env()
    seed_context()
    reset_call_state()

    rows = scenario()
    failures = 0
    tendencies: list[str] = []
    transcript = []

    for index, (user, expect) in enumerate(rows, 1):
        turn = run_turn(user)
        issues = check(expect, turn) if expect else []
        if claims_store_live(turn.said):
            issues.append("claimed Kept is live on the App Store")
        low = turn.said.lower()
        if "eight exchanges" in low or "eight exchange" in low:
            tendencies.append(f"turn {index}: cited outdated eight-exchange cap")
        if len(turn.said.split()) > 80 and expect and expect.max_words < 50:
            tendencies.append(f"turn {index}: long answer ({len(turn.said.split())} words)")
        if "look_at_code" in turn.tools and expect and "look_at_code" not in (expect.tools_any or ()):
            tendencies.append(f"turn {index}: repo lookup on a non-file beat")
        if "web_search" in turn.tools and expect and "web_search" not in (expect.tools_any or ()):
            tendencies.append(f"turn {index}: web search on a non-live beat")
        print_turn(index, turn, issues)
        transcript.append({
            "scenario": expect.name if expect else "",
            "user": user,
            "said": turn.said,
            "tools": turn.tools,
            "gate": turn.gate,
            "phase": turn.cursor_phase,
            "issues": issues,
            "tendencies": tendencies[-3:],
        })
        if issues:
            failures += 1

    report = HERE / "simulate_kept_apple_latest.json"
    report.write_text(
        json.dumps({"turns": transcript, "tendencies": tendencies}, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"\n=== {len(rows) - failures}/{len(rows)} turns passed ===")
    if tendencies:
        print("Tendencies (soft flags, not auto-fail):")
        for line in tendencies:
            print(f"  • {line}")
    else:
        print("Tendencies: none flagged.")
    print(f"Wrote {report}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())