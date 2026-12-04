"""Offline checks for Atlas memory, recall, and cursor jobs.

No Cursor API call and no Qwen call. Cursor runs through a stand-in.
A small answerer then has to pick the right fact out of the brief, which
is the quality check: if recall missed, the answer misses.

Run:
  "Library/Application Support/Atlas/voice-venv/bin/python" test_memory.py
from server/voice-local.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path

os.environ["ATLAS_MEMORY_DIR"] = tempfile.mkdtemp(prefix="atlas-memory-test-")
os.environ["ATLAS_CURSOR_DRY"] = "1"
os.environ["ATLAS_CURSOR_SYNC"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np

import cursor_bridge
import memory

FAKE_CALLS: list[dict] = []


def fake_execute(gist, heard, override, agent_id, follow):
    FAKE_CALLS.append({
        "gist": gist,
        "heard": heard,
        "override": override,
        "agent_id": agent_id,
        "follow": follow,
    })
    if follow:
        text = (
            "I stayed in the same chat and went further. "
            + ("More of the same finding. " * 30)
            + "The cursor agent changed the file keep-memory.ts."
        )
        return "finished", text, agent_id or "agent-1"
    if "conflict" in gist.lower():
        return "finished", "CONFLICT: He asked to promote. The roadmap says not yet.", "agent-keep"
    text = (
        ("Checked the gate and the voice server. " * 20)
        + "The cursor agent changed the file keep-memory.ts."
    )
    return "finished", text, "agent-1"


def grounded_answer(question: str, brief: str) -> str:
    """Pick the brief sentence that shares the most words with the question.

    This is the stand-in for Flash. It can only say what the brief contains.
    """
    asked = set(memory.content_tokens(question))
    if not asked:
        return ""
    best = ""
    best_score = 0.0
    for part in re.split(r"(?<=[.!?])\s+", brief):
        sentence = part.strip()
        words = set(memory.content_tokens(sentence))
        if not words:
            continue
        score = len(asked & words) / len(asked)
        if score > best_score:
            best_score = score
            best = sentence
    if best_score < 0.34:
        return ""
    return best


class MemoryTests(unittest.TestCase):
    def setUp(self):
        memory.set_embedder(None)
        memory.reset()
        cursor_bridge.reset_state()
        self._execute = cursor_bridge._execute
        cursor_bridge._execute = fake_execute
        FAKE_CALLS.clear()

    def tearDown(self):
        cursor_bridge._execute = self._execute
        memory.set_embedder(None)

    def test_yes_and_no_only_while_a_job_is_waiting(self):
        self.assertFalse(cursor_bridge.affirms("okay can you hear me"))
        self.assertIsNone(cursor_bridge.before_reply("yes"))
        cursor_bridge.propose("Fix the report gate", "please fix the report gate")
        self.assertEqual(cursor_bridge.phase(), "confirming")
        self.assertIsNone(cursor_bridge.before_reply("okay can you hear me"))
        self.assertEqual(FAKE_CALLS, [])
        self.assertIn("won't send", cursor_bridge.before_reply("no"))
        self.assertEqual(cursor_bridge.phase(), "idle")
        cursor_bridge.propose("Another job", "another")
        self.assertIn("won't send", cursor_bridge.before_reply("No, cancel that.") or "")
        self.assertEqual(cursor_bridge.phase(), "idle")

    def test_report_words_do_not_replay_a_saved_line(self):
        with cursor_bridge._lock:
            cursor_bridge._job["phase"] = "idle"
            cursor_bridge._job["spoken"] = "The phoneme model is parked until memory works."
            cursor_bridge._job["report"] = cursor_bridge._job["spoken"]
        for line in ("give me the report", "rundown", "what happened", "what did the agent do"):
            self.assertIsNone(cursor_bridge.before_reply(line))
        self.assertFalse(hasattr(cursor_bridge, "wants_report"))

    def test_job_keeps_one_chat_and_the_full_note(self):
        ack = cursor_bridge.propose("Fix the report gate", "please fix the report gate")
        self.assertIn("Say yes", ack)
        self.assertIn("running", cursor_bridge.before_reply("yes"))
        self.assertEqual(FAKE_CALLS[0]["follow"], False)
        self.assertEqual(FAKE_CALLS[0]["agent_id"], "")
        self.assertEqual(cursor_bridge.phase(), "ready")
        report = cursor_bridge._job["report"]
        self.assertGreater(len(report), 500)
        self.assertIn("keep-memory.ts", report)
        note = cursor_bridge.context_note()
        self.assertIn("keep-memory.ts", note)
        self.assertIn("Do not recite it unless he asked", note)
        self.assertIsNone(cursor_bridge.before_reply("yes"))
        self.assertIsNone(cursor_bridge.before_reply("give me the report"))

        self.assertIn("rundown", cursor_bridge.take_nudge())
        self.assertIsNone(cursor_bridge.before_reply("yes"))
        self.assertTrue(cursor_bridge.expand_reply())
        self.assertIn("Do not stop after two sentences", cursor_bridge.context_note())
        self.assertIn("keep-memory.ts", cursor_bridge.context_note())

        follow = cursor_bridge.propose("Go deeper on that gate", "go deeper on that gate", follow_up=True)
        self.assertIn("same cursor chat", follow)
        cursor_bridge.before_reply("yes")
        self.assertTrue(FAKE_CALLS[1]["follow"])
        self.assertEqual(FAKE_CALLS[1]["agent_id"], "agent-1")

        cursor_bridge.propose("A different job about the menu", "start a new job about the menu", follow_up=False)
        cursor_bridge.before_reply("yes please")
        self.assertFalse(FAKE_CALLS[2]["follow"])
        self.assertEqual(FAKE_CALLS[2]["agent_id"], "")
        self.assertEqual(cursor_bridge._job["agent_id"], "agent-1")

    def test_conflict_yes_resumes_the_same_chat(self):
        cursor_bridge.propose("Please conflict with the roadmap", "promote it")
        cursor_bridge.before_reply("yes")
        self.assertEqual(cursor_bridge.phase(), "conflict")
        cursor_bridge.before_reply("yes")
        self.assertTrue(FAKE_CALLS[1]["override"])
        self.assertTrue(FAKE_CALLS[1]["follow"])
        self.assertEqual(FAKE_CALLS[1]["agent_id"], "agent-keep")

    def test_agent_id_survives_a_restart(self):
        cursor_bridge.propose("Fix the report gate", "fix the gate")
        cursor_bridge.before_reply("yes")
        with cursor_bridge._lock:
            cursor_bridge._job["agent_id"] = ""
            cursor_bridge._job["phase"] = "idle"
            cursor_bridge._loaded = False
        self.assertEqual(cursor_bridge.phase(), "ready")
        self.assertEqual(cursor_bridge._job["agent_id"], "agent-1")

    def test_a_restart_mid_job_does_not_say_it_is_still_running(self):
        with cursor_bridge._lock:
            cursor_bridge._job["phase"] = "running"
            cursor_bridge._job["agent_id"] = "agent-1"
            cursor_bridge._job["gist"] = "Fix the gate"
            cursor_bridge._job["report"] = ""
            cursor_bridge._save_unlocked()
            cursor_bridge._loaded = False
            cursor_bridge._job["phase"] = "idle"
        self.assertEqual(cursor_bridge.phase(), "ready")
        self.assertIn("restarted", cursor_bridge.context_note().lower())

    def test_prompts_ask_for_the_full_note(self):
        first = cursor_bridge._prompt("Fix the gate", "fix it", False)
        follow = cursor_bridge._follow_prompt("Go deeper", "go deeper", False)
        self.assertIn("Do not answer in only two sentences", first)
        self.assertNotIn("Two or three sentences", first)
        self.assertIn("same cursor chat", follow)
        os.environ["ATLAS_CURSOR_DRY"] = "1"
        status, text, agent_id = self._execute("x", "y", False, "", False)
        self.assertEqual(status, "finished")
        self.assertGreater(len(text), 100)
        self.assertEqual(agent_id, "agent-dry")

    def test_digest_keeps_the_opening_of_a_long_call(self):
        memory.remember("We decided the rolling digest is enough for this call.", "I will keep that.")
        for number in range(8):
            memory.remember(f"Paint color number {number}.", "Okay.")
        text = memory.digest()
        self.assertIn("rolling digest", text)
        self.assertNotIn("Paint color number 7", text)

    def test_past_call_recall_finds_the_guest_not_the_distractor(self):
        log = Path(os.environ["ATLAS_MEMORY_DIR"]) / "calls.jsonl"
        rows = [
            {"at": "2026-11-18T10:00:00", "heard": "The Jubilee guest this morning was Tyler Cowen.", "said": "Tyler Cowen was the guest."},
            {"at": "2026-11-01T09:00:00", "heard": "The pineapple tariff is not our topic.", "said": "Leaving that alone."},
        ]
        partial = "\n".join(json.dumps(row) for row in rows) + "\n" + '{"heard": "half'
        log.write_text(partial)
        self.assertEqual(memory.sync_call_log(log), 2)
        self.assertEqual(memory.sync_call_log(log), 0)
        hits = memory.store().search("who was yesterday's Jubilee guest")
        self.assertTrue(hits)
        self.assertIn("Tyler Cowen", hits[0]["text"])
        self.assertNotIn("pineapple", hits[0]["text"])
        with log.open("ab") as handle:
            handle.write(b'"}\n')
        self.assertEqual(memory.sync_call_log(log), 1)
        again = memory.store().search("who was yesterday's Jubilee guest")
        self.assertIn("Tyler Cowen", again[0]["text"])

    def test_duplicate_rows_in_one_log_stay_one_vector(self):
        log = Path(os.environ["ATLAS_MEMORY_DIR"]) / "dup.jsonl"
        line = json.dumps({
            "at": "2026-11-18T10:00:00",
            "heard": "The Jubilee guest was Tyler Cowen.",
            "said": "Tyler Cowen was the guest.",
        })
        log.write_text(line + "\n" + line + "\n")
        self.assertEqual(memory.sync_call_log(log), 1)
        self.assertEqual(len(memory.store().rows), 1)
        hits = memory.store().search("who was the Jubilee guest")
        self.assertIn("Cowen", hits[0]["text"])

    def test_vector_rank_uses_the_embedder_for_a_paraphrase(self):
        def semantic(text: str) -> np.ndarray:
            vec = np.zeros(memory.DIM, dtype=np.float32)
            lowered = text.lower()
            if any(word in lowered for word in ("jubilee", "show", "guest", "cowen", "interview")):
                vec[0] = 1.0
            if "pineapple" in lowered or "tariff" in lowered:
                vec[1] = 1.0
            norm = float(np.linalg.norm(vec))
            return vec / norm if norm else vec

        memory.set_embedder(semantic)
        memory.remember_document("The Jubilee guest this morning was Tyler Cowen.", "call")
        memory.remember_document("The pineapple tariff is not our topic.", "call")
        hits = memory.store().search("who did we have on that show")
        self.assertIn("Cowen", hits[0]["text"])
        self.assertNotIn("pineapple", hits[0]["text"])

    def test_answer_quality_from_profile_digest_and_recall(self):
        cases = []

        profile = grounded_answer("where does Camron live", memory.brief("where does Camron live"))
        cases.append(("profile", "Salt Lake" in profile, profile))

        memory.remember("We decided the rolling digest is enough for this call.", "I will keep that.")
        for number in range(8):
            memory.remember(f"Paint color number {number}.", "Okay.")
        question = "what did we decide earlier about memory"
        digest_brief = memory.brief(question)
        digest_answer = grounded_answer(question, digest_brief)
        cases.append(("digest", "rolling digest" in digest_answer and "Tyler" not in digest_answer, digest_answer))

        log = Path(os.environ["ATLAS_MEMORY_DIR"]) / "calls.jsonl"
        log.write_text(json.dumps({
            "at": "2026-11-18T10:00:00",
            "heard": "The Jubilee guest this morning was Tyler Cowen.",
            "said": "Tyler Cowen was the guest.",
        }) + "\n")
        memory.sync_call_log(log)
        guest_q = "who was yesterday's Jubilee guest"
        guest_answer = grounded_answer(guest_q, memory.brief(guest_q))
        cases.append(("recall", "Tyler Cowen" in guest_answer and "pineapple" not in guest_answer, guest_answer))

        cursor_bridge.propose("Fix the report gate", "fix the report gate")
        cursor_bridge.before_reply("yes")
        file_q = "what file did the cursor agent change"
        file_brief = memory.brief(file_q, cursor_bridge.context_note())
        file_answer = grounded_answer(file_q, file_brief)
        cases.append(("cursor note", "keep-memory.ts" in file_answer, file_answer))
        self.assertGreater(len(cursor_bridge._job["report"]), 500)
        self.assertIn("keep-memory.ts", file_brief)

        weather = grounded_answer("how's the weather looking", memory.brief("how's the weather looking", cursor_bridge.context_note()))
        cases.append(("weather stays put", weather == "" or "phoneme" not in weather.lower(), weather))
        self.assertIsNone(cursor_bridge.before_reply("I need a report on the weather"))

        failed = [name for name, ok, _answer in cases if not ok]
        print("Quality:")
        for name, ok, answer in cases:
            print(f"  {'pass' if ok else 'FAIL'} {name}: {answer[:140]}")
        self.assertEqual(failed, [])

    def test_voice_prompt_sees_digest_the_recent_window_does_not(self):
        import app as voice

        voice.history.clear()
        memory.reset()
        cursor_bridge.reset_state()
        voice.remember_locked("We decided the rolling digest is enough for this call.", "I will keep that.")
        for number in range(8):
            voice.remember_locked(f"Paint color number {number}.", "Okay.")
        prompt = voice.system_prompt("what did we decide earlier about memory", "flash")
        recent = " ".join(item["content"] for item in voice.history[-16:])
        self.assertIn("rolling digest", prompt)
        self.assertIn("Salt Lake", prompt)
        self.assertNotIn("rolling digest", recent)
        self.assertIn("Paint color number 7", recent)

        cursor_bridge.propose("Fix the report gate", "fix the gate")
        cursor_bridge.before_reply("yes")
        nudge = cursor_bridge.take_nudge()
        if not nudge:
            self.assertEqual(cursor_bridge.phase(), "ready")
        else:
            self.assertIn("rundown", nudge)
        cursor_bridge.before_reply("yes")
        body = voice.qwen_body([{"role": "user", "content": "yes"}], None, "qwen3.7-flash")
        self.assertEqual(body["max_tokens"], 900)
        self.assertEqual(voice.reply_tokens(), 900)
        cursor_bridge.before_reply("what time is dinner")
        self.assertEqual(voice.reply_tokens(), 420)

        voice.clear()
        self.assertEqual(voice.history, [])
        self.assertEqual(memory.digest(), "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
