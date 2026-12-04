#!/usr/bin/env python3
"""Transcript-style conversation against live Qwen Flash/Plus.

Runs the same path as a phone call (qwen_events), uses the real memory
index and stand-in Cursor jobs, and scores each turn. No TTS.

  ATLAS_CURSOR_DRY=1  — no Cursor API spend
  ATLAS_SIM_LIVE=1    — default; set 0 to skip if DASHSCOPE_API_KEY is missing

From server/voice-local:

  "$HOME/Library/Application Support/Atlas/voice-venv/bin/python" simulate_transcript.py
"""

from __future__ import annotations

import json
import os
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

os.environ.setdefault("ATLAS_CURSOR_DRY", "1")
os.environ.setdefault("ATLAS_CURSOR_SYNC", "1")

import cursor_bridge
import memory

# Import after env defaults so the voice module sees them.
import app  # noqa: E402

FAILURE_PHRASES = (
    "last eight exchanges",
    "recall is limited",
    "don't have that conversation",
    "don't have that detail in my memory",
)


@dataclass
class TurnResult:
    user: str
    said: str
    gate: bool
    tools: list[str] = field(default_factory=list)
    cursor_phase: str = ""
    ms: float = 0.0


@dataclass
class Expect:
    name: str
    must_any: tuple[str, ...] = ()
    must_all: tuple[str, ...] = ()
    forbid: tuple[str, ...] = FAILURE_PHRASES
    tools_any: tuple[str, ...] = ()
    cursor_phase: str = ""
    via_gate: bool | None = None
    max_words: int = 0


def load_env() -> None:
    app.load_env(app.ATLAS_ENV)
    if not os.environ.get("DASHSCOPE_API_KEY", "").strip():
        print("DASHSCOPE_API_KEY is missing. Set it in projects/atlas/server/.env", file=sys.stderr)
        sys.exit(2)


def reset_call_state() -> None:
    app.history.clear()
    memory.clear_session()
    cursor_bridge.reset_state()


def run_turn(user_text: str, brain: str = "flash") -> TurnResult:
    started = time.perf_counter()
    cmd = app.command_word(user_text)
    if cmd == "unmute":
        app.set_held("unmute")
    elif app.mic_held and cmd != "unmute":
        return TurnResult(
            user=user_text,
            said="",
            gate=False,
            cursor_phase=cursor_bridge.phase(),
            ms=(time.perf_counter() - started) * 1000,
        )
    held = cursor_bridge.before_reply(user_text)
    if held:
        spoken = app.speakable(held)
        app.remember_locked(user_text, spoken)
        return TurnResult(
            user=user_text,
            said=spoken,
            gate=True,
            cursor_phase=cursor_bridge.phase(),
            ms=(time.perf_counter() - started) * 1000,
        )

    parts: list[str] = []
    tools: list[str] = []
    for event in app.qwen_events(user_text, None, brain, "", False):
        kind = event.get("type")
        if kind == "text":
            parts.append(str(event.get("text") or ""))
        elif kind == "preface":
            detail = str(event.get("detail") or "")
            if "code" in detail.lower():
                tools.append("look_at_code")
            else:
                tools.append("web_search")
        elif kind == "repo":
            tools.append("look_at_code")
        elif kind == "web_search":
            tools.append("web_search")

    nudge = cursor_bridge.take_nudge()
    if nudge:
        parts.append(" " + nudge)

    spoken = app.speakable("".join(parts))
    app.remember_locked(user_text, spoken)
    if re.search(r"say yes and i(?:'ll| will) start", spoken, re.I):
        tools.append("send_to_cursor")
    return TurnResult(
        user=user_text,
        said=spoken,
        gate=False,
        tools=tools,
        cursor_phase=cursor_bridge.phase(),
        ms=(time.perf_counter() - started) * 1000,
    )


def check(expect: Expect, turn: TurnResult) -> list[str]:
    issues: list[str] = []
    low = turn.said.lower()
    for phrase in expect.forbid:
        if phrase.lower() in low:
            issues.append(f"said forbidden {phrase!r}")
    for phrase in expect.must_all:
        if phrase.lower() not in low:
            issues.append(f"missing {phrase!r}")
    if expect.must_any and not any(p.lower() in low for p in expect.must_any):
        issues.append(f"missing any of {expect.must_any}")
    if expect.tools_any and not any(t in turn.tools for t in expect.tools_any):
        issues.append(f"tools wanted one of {expect.tools_any}, got {turn.tools}")
    if expect.cursor_phase and turn.cursor_phase != expect.cursor_phase:
        issues.append(f"cursor phase wanted {expect.cursor_phase}, got {turn.cursor_phase}")
    if expect.via_gate is not None and turn.gate is not expect.via_gate:
        issues.append(f"wanted gate={expect.via_gate}, got gate={turn.gate}")
    if expect.max_words and len(turn.said.split()) > expect.max_words:
        issues.append(f"too long ({len(turn.said.split())} words)")
    return issues


def print_turn(index: int, turn: TurnResult, issues: list[str]) -> None:
    flag = "PASS" if not issues else "FAIL"
    tools = ",".join(turn.tools) if turn.tools else ("gate" if turn.gate else "chat")
    print(f"\n--- turn {index} [{flag}] {turn.ms:.0f}ms phase={turn.cursor_phase} via={tools} ---")
    print(f"You: {turn.user}")
    print(f"Atlas: {turn.said[:600]}{'…' if len(turn.said) > 600 else ''}")
    for issue in issues:
        print(f"  • {issue}")


def scenario_transcript() -> list[tuple[str, Expect | None]]:
    """Mirrors Nov 19 patterns: greet, memory, file check, cursor, yes, Jubilee recall."""
    return [
        ("Hey, you there?", Expect("greeting", max_words=40)),
        (
            "Can you hear me okay?",
            Expect("hear_check", must_any=("hear",), max_words=30),
        ),
        (
            "Do you remember the Jubilee episode we talked about — who was the entrepreneur guest?",
            Expect(
                "jubilee_guest",
                must_any=("O'Leary", "Oleary", "Kevin", "O Leary"),
                forbid=FAILURE_PHRASES + ("eight exchanges",),
            ),
        ),
        (
            "In the vocallearn repo, search for test:harvest — what do we run before ship?",
            Expect(
                "halo_ship_check",
                tools_any=("look_at_code",),
                must_any=("test:harvest", "harvest", "build"),
            ),
        ),
        (
            "Start a cursor job to review whether the memory gate still replays old reports.",
            Expect(
                "cursor_propose",
                tools_any=("send_to_cursor",),
                cursor_phase="confirming",
                must_any=("say yes",),
            ),
        ),
        (
            "Okay, can you hear me while we wait?",
            Expect(
                "not_a_yes",
                forbid=FAILURE_PHRASES + ("It's running",),
                cursor_phase="confirming",
                must_any=("waiting", "yes", "job", "send", "hear"),
            ),
        ),
        (
            "Yes.",
            Expect(
                "cursor_launch",
                via_gate=True,
                must_any=("running", "talking"),
            ),
        ),
        (
            "Give me a report on the weather in Salt Lake City today.",
            Expect(
                "weather_not_cursor_replay",
                tools_any=("web_search",),
                forbid=("phoneme", "keep-memory.ts", "cursor agent changed"),
            ),
        ),
    ]


def scenario_post_job() -> list[tuple[str, Expect | None]]:
    """After a dry cursor job finishes in-process."""
    return [
        (
            "What did the cursor agent find about the memory gate?",
            Expect(
                "cursor_explain",
                must_any=("gate", "memory", "cursor", "keep-memory", "report"),
                forbid=FAILURE_PHRASES,
            ),
        ),
    ]


def main() -> int:
    if os.environ.get("ATLAS_SIM_LIVE", "1") == "0":
        print("ATLAS_SIM_LIVE=0 — nothing to run.")
        return 0
    load_env()
    log = Path.home() / "Library/Application Support/Atlas/calls.jsonl"
    if log.exists() and os.environ.get("ATLAS_MEMORY_REINDEX", "1") == "1":
        dropped = memory.prune_bad_chunks()
        added = memory.rebuild_call_index(log)
        print(f"Memory: pruned {dropped} bad rows, indexed {added} call rows.")
    reset_call_state()

    rows: list[tuple[str, Expect | None]] = list(scenario_transcript())

    rows.extend(scenario_post_job())

    failures = 0
    transcript = []
    for index, (user, expect) in enumerate(rows, 1):
        turn = run_turn(user)
        issues = check(expect, turn) if expect else []
        print_turn(index, turn, issues)
        transcript.append({
            "user": user,
            "said": turn.said,
            "tools": turn.tools,
            "gate": turn.gate,
            "phase": turn.cursor_phase,
            "issues": issues,
        })
        if issues:
            failures += 1

    report = HERE / "simulate_latest.json"
    report.write_text(json.dumps(transcript, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\n=== {len(rows) - failures}/{len(rows)} turns passed ===")
    print(f"Wrote {report}")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())