"""One Cursor chat per job, started from the phone call.

Flash writes the gist. This file owns confirmation, the required reads,
and the full note she answers from. A follow-up resumes the same chat.
A different job starts a new one.
"""

from __future__ import annotations

import json
import os
import re
import threading
import time
from pathlib import Path

VOCAL = Path(
    "/Users/camront/Library/Mobile Documents/com~apple~CloudDocs/Documents/Macbook-Documents/vocalLearn"
)
READ_FIRST = (
    "docs/CONSTITUTION.md",
    "docs/NOW.md",
    "web/DECISIONS.md",
    "atlas-personal-context/voice-notes/CURRENT-2026-11-18.md",
    "atlas-personal-context/voice-notes/CURSOR-JOB.md",
)
REPORT_DIR = VOCAL / "atlas-personal-context/voice-notes/cursor-jobs"
REPORT_LATEST = REPORT_DIR / "LATEST.md"
REPORT_IN_PROMPT = 12000

_lock = threading.Lock()
_BLANK = {
    "phase": "idle",  # confirming, running, ready, conflict
    "gist": "",
    "heard": "",
    "report": "",
    "spoken": "",
    "mentioned": False,
    "awaiting_rundown": False,
    "override": False,
    "agent_id": "",
    "follow_up": False,
    "read_now": False,
    "expand": False,
    "started": 0.0,
}
_PERSIST = (
    "phase", "gist", "heard", "report", "spoken", "mentioned",
    "awaiting_rundown", "override", "agent_id", "follow_up", "started",
)
_job = dict(_BLANK)
_loaded = False

_YES_WORDS = {
    "yes", "yeah", "yep", "yup", "sure", "ok", "okay", "please",
    "do", "it", "that", "go", "ahead", "send", "confirm", "correct",
    "right", "thats", "for", "ya", "yea",
}
_YES_ANCHOR = {"yes", "yeah", "yep", "yup", "sure", "ok", "okay", "confirm", "go", "send", "do"}
_NO_WORDS = {"no", "nope", "nah", "dont", "cancel", "stop", "never", "mind", "nevermind"}


def _clean(text: str) -> str:
    cleaned = re.sub(r"[^a-z\s]", "", (text or "").lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def affirms(text: str) -> bool:
    words = _clean(text).split()
    if not words or len(words) > 8:
        return False
    return all(word in _YES_WORDS for word in words) and any(word in _YES_ANCHOR for word in words)


def denies(text: str) -> bool:
    words = _clean(text).split()
    if not words or len(words) > 6:
        return False
    if words[0] not in _NO_WORDS:
        return False
    if any(word in {"cancel", "stop"} for word in words):
        return True
    return len(words) <= 4 and all(word in _NO_WORDS for word in words)


def _job_path() -> Path:
    import memory

    return memory.root() / "cursor-job.json"


def _save_unlocked() -> None:
    path = _job_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({key: _job.get(key) for key in _PERSIST}, ensure_ascii=False))


def _ensure_loaded() -> None:
    global _loaded
    with _lock:
        if _loaded:
            return
        _loaded = True
        path = _job_path()
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(data, dict):
            return
        for key in _PERSIST:
            if key in data:
                _job[key] = data[key]
        _job["read_now"] = False
        _job["expand"] = False
        if _job.get("phase") == "running":
            _job["phase"] = "ready"
            _job["mentioned"] = False
            note = "The voice server restarted while that cursor job was still running."
            _job["report"] = (str(_job.get("report") or "") + "\n" + note).strip()
            _job["spoken"] = _job["report"]
            _save_unlocked()


def reset_state() -> None:
    """Test hook. Drops the in-memory job and its file in the memory directory."""
    global _loaded
    with _lock:
        _loaded = True
        _job.clear()
        _job.update(_BLANK)
        path = _job_path()
        if path.exists():
            path.unlink()


def phase() -> str:
    _ensure_loaded()
    with _lock:
        return str(_job["phase"])


def expand_reply() -> bool:
    _ensure_loaded()
    with _lock:
        return bool(_job.get("expand"))


def _report_block(gist: str, report: str) -> str:
    if not report:
        return ""
    body = report.strip()
    if len(body) > REPORT_IN_PROMPT:
        body = body[:REPORT_IN_PROMPT].rsplit(" ", 1)[0]
        body += " The rest of the note is in the cursor jobs file."
    lead = f"Job: {gist}\n" if gist else ""
    return "Full cursor note:\n" + lead + body


def context_note() -> str:
    _ensure_loaded()
    with _lock:
        phase_name = _job["phase"]
        gist = str(_job.get("gist") or "")
        report = str(_job.get("report") or "")
        read_now = bool(_job.get("read_now"))
        agent_id = str(_job.get("agent_id") or "")
    if phase_name == "confirming":
        return (
            f"A cursor job is waiting for a clear yes or no. The job is: {gist}. "
            "Do not start another one. If this sentence is not a yes or a no, answer him "
            "and remind him that job is still waiting."
        )
    if phase_name == "running":
        return "A cursor agent is still working. Do not say it finished. If he asks, say it is still running."
    if phase_name == "conflict":
        return (
            "The cursor agent refused the job because it fights the roadmap. "
            "A clear yes sends it anyway. Otherwise do not start it.\n"
            + _report_block(gist, report)
        ).strip()
    if report and phase_name in {"ready", "idle"}:
        if read_now:
            lead = (
                "He just said yes to hearing the cursor rundown. Walk the full note below "
                "in plain spoken English. Cover what he asked, what changed, and what is next. "
                "Do not stop after two sentences."
            )
        else:
            lead = (
                "A cursor job has a full note below. If he asks what the agent found, what changed, "
                "or to say it in plain English, answer from this note and cover the note. "
                "Do not recite it unless he asked. "
                "A follow-up on this same job uses follow_up true so it stays in this chat. "
                "A different job uses follow_up false and send_to_cursor."
            )
        thread = " This job has an open cursor chat." if agent_id else ""
        return f"{lead}{thread}\n{_report_block(gist, report)}".strip()
    return ""


def propose(gist: str, heard: str, follow_up: bool = False) -> str:
    gist = re.sub(r"\s+", " ", (gist or "").strip())
    if not gist:
        return "I need the job in one sentence before I can send it."
    _ensure_loaded()
    with _lock:
        if _job["phase"] == "running":
            return "A cursor job is already running. I'll tell you when it finishes."
        same_chat = bool(follow_up) and bool(_job.get("agent_id"))
        _job["phase"] = "confirming"
        _job["gist"] = gist
        _job["heard"] = (heard or "").strip()
        _job["follow_up"] = same_chat
        _job["mentioned"] = False
        _job["awaiting_rundown"] = False
        _job["read_now"] = False
        _job["expand"] = False
        _job["override"] = False
        _save_unlocked()
    if same_chat:
        return f"I'll send this follow-up to the same cursor chat: {gist} Say yes and I'll start it."
    return f"I'll send this to the cursor agent: {gist} Say yes and I'll start it."


def cancel() -> str:
    _ensure_loaded()
    with _lock:
        if _job["phase"] not in {"confirming", "conflict"}:
            return ""
        _job["phase"] = "idle"
        _job["gist"] = ""
        _job["follow_up"] = False
        _save_unlocked()
    return "Okay. I won't send that."


def before_reply(user_text: str) -> str | None:
    """A bare yes or no only while a job is waiting. Anything else is hers to answer."""
    _ensure_loaded()
    with _lock:
        _job["read_now"] = False
        _job["expand"] = False
        phase_name = _job["phase"]
        awaiting = bool(_job["awaiting_rundown"])
        _save_unlocked()
    if phase_name == "confirming":
        if affirms(user_text):
            return _launch(override=False)
        if denies(user_text):
            return cancel() or "Okay. I won't send that."
        return None
    if phase_name == "conflict":
        if affirms(user_text):
            return _launch(override=True)
        if denies(user_text):
            return cancel() or "Okay. Leaving it."
        return None
    if phase_name == "running":
        return None
    if phase_name == "ready" and awaiting:
        with _lock:
            _job["awaiting_rundown"] = False
            _job["mentioned"] = True
            if affirms(user_text):
                _job["read_now"] = True
                _job["expand"] = True
            _save_unlocked()
    return None


def coerce_proposal(text: str, heard: str) -> str:
    """She sometimes says the send line without calling the tool. Queue that job anyway."""
    raw = re.sub(r"\s+", " ", (text or "").strip())
    if not re.search(r"say yes and i(?:'ll| will) start", raw, re.I):
        return ""
    gist = re.sub(r"\s*say yes and i(?:'ll| will) start it\.?\s*$", "", raw, flags=re.I).strip()
    gist = re.sub(
        r"^i(?:'ll| will) send(?: this follow-up to the same cursor chat| this to the cursor agent| the job to| a job to| this| it now| it)?\s*[:,-]?\s*",
        "",
        gist,
        count=1,
        flags=re.I,
    ).strip(" .")
    parts = [part.strip(" .") for part in re.split(r"(?<=[.!?])\s+", gist) if part.strip()]
    if parts:
        gist = parts[-1]
    if len(gist) < 8:
        return ""
    return propose(gist, heard, follow_up=False)


def take_nudge() -> str:
    """One sentence at the end of the next reply. Empty after it has been said."""
    _ensure_loaded()
    with _lock:
        if _job["mentioned"]:
            return ""
        if _job["phase"] == "ready":
            _job["mentioned"] = True
            _job["awaiting_rundown"] = True
            _save_unlocked()
            return "The cursor agent finished that job. Want the rundown?"
        if _job["phase"] == "conflict":
            _job["mentioned"] = True
            _save_unlocked()
            return "The cursor agent stopped. That job fights the roadmap. Say yes if you want it anyway."
        return ""


def _launch(override: bool) -> str:
    with _lock:
        if _job["phase"] == "running":
            return "A cursor job is already running. I'll tell you when it finishes."
        gist = _job["gist"]
        heard = _job["heard"]
        if not gist:
            _job["phase"] = "idle"
            _save_unlocked()
            return "I don't have a job to send."
        dry = os.environ.get("ATLAS_CURSOR_DRY") == "1"
        if not dry and not os.environ.get("CURSOR_API_KEY", "").strip():
            _job["phase"] = "idle"
            _save_unlocked()
            return "I can't start the cursor agent yet. The API key is not on the Mac."
        follow = bool(_job.get("follow_up")) and bool(_job.get("agent_id"))
        if override and _job.get("agent_id"):
            follow = True
        agent_id = str(_job.get("agent_id") or "") if follow else ""
        _job["phase"] = "running"
        _job["override"] = override
        _job["mentioned"] = False
        _job["awaiting_rundown"] = False
        _job["read_now"] = False
        _job["expand"] = False
        _job["report"] = ""
        _job["spoken"] = ""
        if not follow:
            _job["agent_id"] = ""
        _save_unlocked()
    print(f"cursor launch override={int(override)} follow={int(follow)} gist={gist[:160]!r}", flush=True)
    args = (gist, heard, override, agent_id, follow)
    if os.environ.get("ATLAS_CURSOR_SYNC") == "1":
        _run(*args)
    else:
        threading.Thread(target=_run, args=args, name="atlas-cursor", daemon=True).start()
    if override:
        return "Okay. Sending it anyway, even though it fights the roadmap. We can keep talking."
    return "Okay. It's running. We can keep talking."


def _fail(message: str) -> None:
    print(f"cursor failed {message}", flush=True)
    with _lock:
        _job["phase"] = "ready"
        _job["mentioned"] = False
        _job["spoken"] = message
        _job["report"] = message
        started = float(_job.get("started") or time.time())
        _save_unlocked()
    _archive_report(message, started)


def _remember_report(text: str) -> None:
    try:
        import memory

        with _lock:
            gist = str(_job.get("gist") or "")
        memory.remember_document(f"Cursor job: {gist}\n{text}", "cursor")
    except Exception as err:
        print(f"memory report {err}", flush=True)


def _archive_report(full: str, started: float) -> None:
    """Leave a file he can open for this turn. Keep the agent's note if it wrote one."""
    if os.environ.get("ATLAS_CURSOR_DRY") == "1":
        return
    with _lock:
        gist = str(_job.get("gist") or "")
        heard = str(_job.get("heard") or "")
    try:
        REPORT_DIR.mkdir(parents=True, exist_ok=True)
    except OSError as err:
        print(f"cursor report dir {err}", flush=True)
        return
    fresh = REPORT_LATEST.exists() and REPORT_LATEST.stat().st_mtime >= started - 1
    if not fresh:
        REPORT_LATEST.write_text(
            "What he asked:\n"
            f"{(heard or gist).strip()}\n\n"
            "The job:\n"
            f"{gist.strip()}\n\n"
            "What changed:\n"
            "The agent finished without writing this note. Its reply is below.\n\n"
            f"{(full or '').strip()}\n"
        )
    stamp = time.strftime("%Y-%m-%d-%H%M")
    copy = REPORT_DIR / f"{stamp}.md"
    n = 2
    while copy.exists():
        copy = REPORT_DIR / f"{stamp}-{n}.md"
        n += 1
    if copy.resolve() != REPORT_LATEST.resolve():
        copy.write_text(REPORT_LATEST.read_text())


def _rules(override: bool) -> str:
    if override:
        return (
            "He confirmed an override. Do the job even if it conflicts with the roadmap. "
            "Still do not promote, deploy, or commit unless his job text says commit."
        )
    return (
        "If this job disagrees with the constitution, NOW, DECISIONS, or the current status note, "
        "do not edit anything. Your whole reply must start with CONFLICT: and then two plain sentences "
        "saying what he asked and what the files say."
    )


def _prompt(gist: str, heard: str, override: bool) -> str:
    files = "\n".join(f"- {VOCAL / name}" for name in READ_FIRST)
    return f"""You are the coding agent for Camron's Halo repo. You are not the phone voice. Do not role-play Atlas.

Read these files before you edit, in this order:
{files}

The last of those, CURSOR-JOB.md, says what a coding job means and which extra files match this job. Read those extra files before you edit. Do the job only after that. Use the files that match this job. Do not treat an old harness packet as the job unless this job is about the harness.

His latest words on the phone:
{heard or gist}

The job, curated from that:
{gist}

Rules:
- Obey the constitution, NOW, and DECISIONS. Do not break a locked line.
- Do not promote, deploy:early, or run vercel --prod.
- Do not commit unless his job text says commit.
- {_rules(override)}
- Before you finish, replace this file with the full plain-English note of this turn:
{REPORT_LATEST}
  Say what he asked, what that meant, which files you checked, and a clear list of what you changed. One line per change, with the file name and what you did.
- Your reply is that same full note. Cover what he asked, what you checked, what you changed, and what is next. Do not answer in only two sentences. The phone voice retells this note; it cannot see anything you leave out.
"""


def _follow_prompt(gist: str, heard: str, override: bool) -> str:
    return f"""Continue this same cursor chat. Do not start over and do not ignore what you already found.

His latest words:
{heard or gist}

The follow-up:
{gist}

Rules:
- Obey the constitution, NOW, and DECISIONS. Do not break a locked line.
- Do not promote, deploy:early, or run vercel --prod.
- Do not commit unless his job text says commit.
- {_rules(override)}
- Replace this file with the full plain-English note of this turn:
{REPORT_LATEST}
- Your reply is that same full note: what he asked, what you checked, what you changed, and what is next. Do not answer in only two sentences.
"""


def _dry_result(gist: str, heard: str, follow: bool) -> tuple[str, str, str]:
    if follow:
        body = (
            "Continued the same cursor chat. The memory gate no longer replays on the word report. "
            "Tests live in server/voice-local/test_memory.py and simulate_transcript.py. "
            + ("More detail on the gate. " * 25)
            + "The cursor agent changed the file keep-memory.ts."
        )
        return "finished", body, "agent-dry"
    body = (
        "Reviewed the memory gate in server/voice-local/cursor_bridge.py and memory.py. "
        "The old wants_report shortcut is gone. Flash answers from the full cursor note. "
        + ("Checked the gate and voice server. " * 18)
        + "The cursor agent changed the file keep-memory.ts."
    )
    return "finished", body, "agent-dry"


def _execute(gist: str, heard: str, override: bool, agent_id: str, follow: bool) -> tuple[str, str, str]:
    """Run the job. Returns status, full text, and the agent id to resume later."""
    if os.environ.get("ATLAS_CURSOR_DRY") == "1":
        return _dry_result(gist, heard, follow and bool(agent_id))
    try:
        from cursor_sdk import Agent, AgentOptions, CursorAgentError, LocalAgentOptions, LocalAgentStoreConfig
    except ImportError:
        raise RuntimeError("The cursor SDK is not installed on the Mac yet.") from None
    import memory

    key = os.environ.get("CURSOR_API_KEY", "").strip()
    model = os.environ.get("ATLAS_CURSOR_MODEL", "grok-4.7").strip() or "grok-4.7"
    store_dir = memory.root() / "cursor-store"
    store_dir.mkdir(parents=True, exist_ok=True)
    options = AgentOptions(
        api_key=key,
        model=model,
        local=LocalAgentOptions(
            cwd=str(VOCAL),
            store=LocalAgentStoreConfig(type="sqlite", root_dir=str(store_dir)),
        ),
    )
    agent = None
    resumed = False
    try:
        if follow and agent_id:
            try:
                agent = Agent.resume(agent_id, options)
                resumed = True
            except CursorAgentError as err:
                print(f"cursor resume failed {err}", flush=True)
                agent = None
            except Exception as err:
                print(f"cursor resume failed {err}", flush=True)
                agent = None
        prompt = _follow_prompt(gist, heard, override) if resumed else _prompt(gist, heard, override)
        if agent is None:
            agent = Agent.create(options, name="atlas-job")
        result = agent.send(prompt).wait()
        new_id = str(getattr(result, "agent_id", "") or agent.agent_id or "")
        status = str(getattr(result, "status", "") or "")
        text = str(getattr(result, "result", "") or "")
        return status, text, new_id
    finally:
        if agent is not None:
            try:
                agent.close()
            except Exception as err:
                print(f"cursor close {err}", flush=True)


def _run(gist: str, heard: str, override: bool, agent_id: str, follow: bool) -> None:
    started = time.time()
    with _lock:
        _job["started"] = started
        _save_unlocked()
    try:
        status, text, new_id = _execute(gist, heard, override, agent_id, follow)
    except Exception as err:
        _fail(f"The cursor agent did not start. {err}")
        return
    text = str(text or "")
    if status != "finished":
        _fail(text or f"The cursor agent ended with {status or 'an error'}.")
        return
    if text.lstrip().upper().startswith("CONFLICT:"):
        with _lock:
            _job["phase"] = "conflict"
            _job["agent_id"] = new_id or agent_id
            _job["report"] = text
            _job["spoken"] = text
            _job["mentioned"] = False
            _job["follow_up"] = False
            _save_unlocked()
        print("cursor conflict", flush=True)
        _archive_report(text, started)
        _remember_report(text)
        return
    with _lock:
        _job["phase"] = "ready"
        _job["agent_id"] = new_id or agent_id
        _job["report"] = text
        _job["spoken"] = text
        _job["mentioned"] = False
        _job["follow_up"] = False
        _save_unlocked()
    _archive_report(text, started)
    _remember_report(text)
    print(f"cursor ready chars={len(text)}", flush=True)
