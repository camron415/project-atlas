"""Named lists and one topic line for the phone voice.

The open page is not pasted into every turn. The prompt gets a one-line
index. She reads or appends through tools. Files survive a Mini reboot.
No extra process.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path

_lock = threading.Lock()

_ALIASES = {
    "grocery": "groceries",
    "groceries": "groceries",
    "shopping": "groceries",
    "idea": "ideas",
    "ideas": "ideas",
    "todo": "todos",
    "to-do": "todos",
    "todos": "todos",
    "task": "todos",
    "tasks": "todos",
}

# Follow-ups like "who was the guest?" do not repeat the show name.
_KNOWN = {
    "jubilee": {"subject": "Jubilee video", "guest": "Kevin O'Leary"},
}


def root() -> Path:
    override = os.environ.get("ATLAS_DESK_DIR", "").strip()
    if override:
        return Path(override)
    return Path.home() / "Library/Application Support/Atlas/desk"


def _slug(name: str) -> str:
    raw = re.sub(r"[^a-z0-9]+", "-", (name or "").lower()).strip("-")
    raw = _ALIASES.get(raw, raw)
    return raw[:40]


def _page_path(slug: str) -> Path:
    return root() / f"{slug}.md"


def _meta_path() -> Path:
    return root() / "meta.json"


def _load() -> dict:
    path = _meta_path()
    if not path.exists():
        return {"open": "", "topic": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"open": "", "topic": {}}
    if not isinstance(data, dict):
        return {"open": "", "topic": {}}
    data.setdefault("open", "")
    data.setdefault("topic", {})
    return data


def _save(data: dict) -> None:
    root().mkdir(parents=True, exist_ok=True)
    _meta_path().write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _lines(slug: str) -> list[str]:
    path = _page_path(slug)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        item = line.strip().lstrip("-").strip()
        if item:
            out.append(item)
    return out


def _write_lines(slug: str, lines: list[str]) -> None:
    root().mkdir(parents=True, exist_ok=True)
    text = "\n".join(f"- {line}" for line in lines)
    if text:
        text += "\n"
    _page_path(slug).write_text(text, encoding="utf-8")


def pages() -> list[str]:
    folder = root()
    if not folder.exists():
        return []
    names = []
    for path in sorted(folder.glob("*.md")):
        names.append(path.stem)
    return names


def index_line() -> str:
    with _lock:
        data = _load()
        names = pages()
        open_name = data.get("open") or ""
        count = len(_lines(open_name)) if open_name else 0
    if not names and not open_name:
        return "Desk: no pages yet."
    listed = ", ".join(names) if names else open_name
    if open_name:
        return f"Open: {open_name} ({count}). Pages: {listed}."
    return f"Pages: {listed}."


def topic_line() -> str:
    with _lock:
        topic = _load().get("topic") or {}
    subject = str(topic.get("subject") or "").strip()
    guest = str(topic.get("guest") or "").strip()
    if subject and guest:
        return f"Topic: {subject}. Guest: {guest}."
    if subject:
        return f"Topic: {subject}."
    return ""


def read_page(name: str) -> str:
    slug = _slug(name) or _open_slug()
    if not slug:
        return "There is no list open."
    lines = _lines(slug)
    with _lock:
        data = _load()
        data["open"] = slug
        _save(data)
    if not lines:
        return f"{slug} is empty."
    spoken = ", ".join(lines)
    return f"{slug}: {spoken}."


def append_line(name: str, text: str) -> str:
    item = re.sub(r"\s+", " ", (text or "").strip())
    item = item.strip(" .")
    if not item:
        return "Tell me the line to add."
    slug = _slug(name) or _open_slug() or "notes"
    lines = _lines(slug)
    if item.lower() not in {line.lower() for line in lines}:
        lines.append(item)
        _write_lines(slug, lines)
    with _lock:
        data = _load()
        data["open"] = slug
        _save(data)
    return f"Added {item} to {slug}."


def _open_slug() -> str:
    with _lock:
        return str(_load().get("open") or "")


def note_turn(user: str, assistant: str) -> None:
    """Move the topic slot from what he just said. No model call."""
    text = f"{user} {assistant}".lower().replace("’", "'")
    subject = ""
    guest = ""
    for key, known in _KNOWN.items():
        if key in text:
            subject = known["subject"]
            guest = known["guest"]
            break
    if not subject:
        if re.search(r"\b(grocer|shopping list|add .+ to the list)\b", text):
            subject = "the open list"
        elif re.search(r"\b(apple review|app store|rejection)\b", text):
            subject = "Apple review"
        elif re.search(r"\b(costco)\b", text):
            subject = "Costco"
    if not subject:
        return
    with _lock:
        data = _load()
        topic = data.setdefault("topic", {})
        topic["subject"] = subject
        if guest:
            topic["guest"] = guest
        elif subject != "Jubilee video":
            topic.pop("guest", None)
        _save(data)


def guest_from_topic(user_text: str) -> str:
    """Spoken line when a short follow-up is about the topic already on the desk."""
    q = (user_text or "").lower()
    if not re.search(r"\b(guest|episode|that video|that show|who was (he|she|that))\b", q):
        return ""
    with _lock:
        topic = _load().get("topic") or {}
    subject = str(topic.get("subject") or "")
    guest = str(topic.get("guest") or "")
    if "jubilee" in subject.lower() and guest:
        return f"From your past calls about Jubilee, the guest was {guest}."
    return ""
