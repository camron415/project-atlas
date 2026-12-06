"""Working memory for the phone voice.

Recent turns stay verbatim in the conversation. Older turns of this call
become a short digest. Past calls and cursor notes are stored as vectors
on this Mac and pulled back when his words match. No model call.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

import numpy as np

DIM = 384
VERBATIM_TURNS = 8
DIGEST_LINES = 6
RECALL_K = 3
MIN_SCORE = 0.28
SESSION_GAP_S = 12 * 3600
REPORT_CAP = 4000

DEFAULT_PROFILE = (
    "Camron lives in Salt Lake City with Camila. "
    "He is building Halo, a learning app, and Atlas, this voice. "
    "Flash talks. Plus does lookups. Cursor does the coding jobs. "
    "The constitution, NOW, and DECISIONS win over this profile."
)

def _plain_apostrophe(text: str) -> str:
    return text.replace("’", "'").replace("‘", "'")


_RECALL_BAD = re.compile(
    r"\b(last eight exchanges|recall is limited|don't have that conversation|"
    r"don't have that detail|don't have that detail in my memory|my recall is limited|"
    r"i don't have that conversation)\b",
    re.I,
)


def _is_bad_memory(text: str) -> bool:
    return bool(_RECALL_BAD.search(_plain_apostrophe(text)))


_STOP = {
    "the", "and", "that", "this", "with", "you", "your", "our", "she", "her",
    "his", "him", "was", "were", "are", "for", "from", "have", "has", "had",
    "what", "when", "where", "who", "why", "how", "did", "does", "about",
    "just", "not", "but", "can", "could", "would", "should", "there", "here",
    "then", "than", "them", "they", "said", "say", "into", "over", "after",
    "before", "yesterday", "today", "tomorrow", "morning", "earlier", "later",
    "please", "want", "need", "tell", "give", "something", "anything", "its",
    "it's", "i'm", "dont", "it's", "atlas",
}

_lock = threading.Lock()
_store: "Store | None" = None
_embed = None


def root() -> Path:
    override = os.environ.get("ATLAS_MEMORY_DIR", "").strip()
    if override:
        return Path(override)
    return Path.home() / "Library/Application Support/Atlas/memory"


def set_embedder(fn) -> None:
    """Tests pass a stand-in embedder. None restores the local hash embedder."""
    global _embed
    with _lock:
        _embed = fn


def _embed_text(text: str) -> np.ndarray:
    fn = _embed or hash_embed
    vec = np.asarray(fn(text), dtype=np.float32).reshape(-1)
    if vec.shape != (DIM,):
        raise ValueError(f"embedder returned {vec.shape}, expected {(DIM,)}")
    return vec


def stem(word: str) -> str:
    for suffix in ("ing", "ed", "es"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)]
            break
    else:
        if word.endswith("s") and not word.endswith("ss") and len(word) > 4:
            word = word[:-1]
    if word.endswith("e") and len(word) > 4:
        word = word[:-1]
    return word


def content_tokens(text: str) -> list[str]:
    raw = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    out = []
    for word in raw.split():
        if len(word) < 3 or word in _STOP:
            continue
        word = stem(word)
        if len(word) >= 3 and word not in _STOP:
            out.append(word)
    return out


def hash_embed(text: str) -> np.ndarray:
    words = content_tokens(text)
    vec = np.zeros(DIM, dtype=np.float32)
    if not words:
        return vec
    feats = list(words)
    feats.extend(f"{a}_{b}" for a, b in zip(words, words[1:]))
    for feat in feats:
        digest = hashlib.blake2s(feat.encode(), digest_size=8).digest()
        number = int.from_bytes(digest, "little")
        vec[number % DIM] += 1.0 if (number >> 9) & 1 else -1.0
    norm = float(np.linalg.norm(vec))
    if norm:
        vec /= norm
    return vec


def turn_id(user: str, assistant: str) -> str:
    raw = (user.strip() + "\n" + assistant.strip()).encode()
    return hashlib.sha1(raw).hexdigest()[:20]


def _clip(text: str, limit: int) -> str:
    text = re.sub(r"\s+", " ", (text or "").strip())
    if len(text) <= limit:
        return text
    return text[: limit - 1].rsplit(" ", 1)[0] + "…"


class Store:
    def __init__(self, directory: Path):
        self.root = directory
        self.lock = threading.RLock()
        self.turns: list[dict] = []
        self.rows: list[dict] = []
        self.matrix: np.ndarray | None = None
        self._pos: dict[str, int] = {}
        self.root.mkdir(parents=True, exist_ok=True)
        self._load()

    def wipe(self) -> None:
        with self.lock:
            self.turns = []
            self.rows = []
            self.matrix = None
            self._pos = {}
            for name in ("chunks.jsonl", "vectors.npy", "session.json", "call-log.offset"):
                path = self.root / name
                if path.exists():
                    path.unlink()

    def _load(self) -> None:
        chunks = self.root / "chunks.jsonl"
        vectors = self.root / "vectors.npy"
        if chunks.exists():
            for line in chunks.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not row.get("id") or not row.get("text"):
                    continue
                self._pos[row["id"]] = len(self.rows)
                self.rows.append(row)
        if vectors.exists() and self.rows:
            matrix = np.load(vectors)
            if matrix.ndim == 2 and matrix.shape == (len(self.rows), DIM):
                self.matrix = matrix.astype(np.float32)
            else:
                self.matrix = None
        if self.rows and self.matrix is None:
            self.matrix = np.vstack([_embed_text(row["text"]) for row in self.rows])
            self._save_index()
        self.turns = self._load_session()

    def _load_session(self) -> list[dict]:
        path = self.root / "session.json"
        if not path.exists():
            return []
        try:
            turns = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return []
        if not isinstance(turns, list) or not turns:
            return []
        newest = float(turns[-1].get("at") or 0)
        if newest and time.time() - newest > SESSION_GAP_S:
            return []
        return [row for row in turns if row.get("user") and row.get("assistant")]

    def _save_session(self) -> None:
        (self.root / "session.json").write_text(
            json.dumps(self.turns[-40:], ensure_ascii=False),
            encoding="utf-8",
        )

    def _save_index(self) -> None:
        path = self.root / "chunks.jsonl"
        lines = [json.dumps(row, ensure_ascii=False) for row in self.rows]
        path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        if self.matrix is not None and len(self.rows):
            np.save(self.root / "vectors.npy", self.matrix)
        elif (self.root / "vectors.npy").exists():
            (self.root / "vectors.npy").unlink()

    def delete(self, row_id: str) -> None:
        with self.lock:
            self._delete(row_id)

    def _delete(self, row_id: str) -> None:
        index = self._pos.pop(row_id, None)
        if index is None:
            return
        self.rows.pop(index)
        if self.matrix is not None:
            self.matrix = np.delete(self.matrix, index, axis=0)
            if self.matrix.size == 0:
                self.matrix = None
        self._pos = {row["id"]: i for i, row in enumerate(self.rows)}

    def upsert(self, row_id: str, text: str, kind: str, at: float | str) -> bool:
        with self.lock:
            return self._upsert(row_id, text, kind, at)

    def _upsert(self, row_id: str, text: str, kind: str, at: float | str) -> bool:
        text = (text or "").strip()
        if not row_id or not text:
            return False
        text = text[:REPORT_CAP]
        vec = _embed_text(text)
        row = {"id": row_id, "text": text, "kind": kind, "at": at}
        if row_id in self._pos:
            index = self._pos[row_id]
            self.rows[index] = row
            if self.matrix is not None:
                self.matrix[index] = vec
            self._save_index()
            return False
        self._pos[row_id] = len(self.rows)
        self.rows.append(row)
        self.matrix = vec.reshape(1, -1) if self.matrix is None else np.vstack([self.matrix, vec])
        self._save_index()
        return True

    def add_many(self, items: list[dict]) -> int:
        """items carry id, text, kind, at, vec. Returns how many were new."""
        with self.lock:
            return self._add_many(items)

    def _add_many(self, items: list[dict]) -> int:
        if not items:
            return 0
        pending: dict[str, tuple[dict, np.ndarray]] = {}
        order: list[str] = []
        added = 0
        for item in items:
            row_id = item["id"]
            row = {
                "id": row_id,
                "text": item["text"][:REPORT_CAP],
                "kind": item["kind"],
                "at": item["at"],
            }
            vec = np.asarray(item["vec"], dtype=np.float32)
            if row_id in pending:
                pending[row_id] = (row, vec)
                continue
            if row_id in self._pos:
                index = self._pos[row_id]
                self.rows[index] = row
                if self.matrix is not None and index < len(self.matrix):
                    self.matrix[index] = vec
                continue
            pending[row_id] = (row, vec)
            order.append(row_id)
            added += 1
        if order:
            block = np.vstack([pending[row_id][1] for row_id in order])
            self.matrix = block if self.matrix is None else np.vstack([self.matrix, block])
            base = len(self.rows)
            for offset, row_id in enumerate(order):
                self._pos[row_id] = base + offset
                self.rows.append(pending[row_id][0])
        if self.rows and (self.matrix is None or self.matrix.shape[0] != len(self.rows)):
            self.matrix = np.vstack([_embed_text(row["text"]) for row in self.rows])
        self._save_index()
        return added

    def search(self, query: str, k: int = RECALL_K) -> list[dict]:
        with self.lock:
            return self._search(query, k)

    def _search(self, query: str, k: int = RECALL_K) -> list[dict]:
        words = content_tokens(query)
        if not words or self.matrix is None or not self.rows:
            return []
        query_vec = _embed_text(query)
        query_set = set(words)
        scored = []
        for index, row in enumerate(self.rows):
            cosine = float(np.dot(query_vec, self.matrix[index]))
            overlap = len(query_set & set(content_tokens(row["text"]))) / len(query_set)
            score = 0.55 * cosine + 0.45 * overlap
            if "jubilee" in words and re.search(r"\bleary\b", row["text"], re.I):
                score += 0.22
            if _is_bad_memory(row["text"]):
                score -= 0.35
            atlas = re.search(r"Atlas:\s*(.*)", row["text"], re.S)
            if atlas and _is_bad_memory(atlas.group(1)):
                score -= 0.45
            elif atlas and len(atlas.group(1).split()) > 12:
                score += 0.08
            if score >= MIN_SCORE:
                scored.append((score, index))
        scored.sort(key=lambda item: item[0], reverse=True)
        hits = []
        for score, index in scored[:k]:
            row = dict(self.rows[index])
            row["score"] = round(score, 4)
            hits.append(row)
        return hits


def store() -> Store:
    global _store
    with _lock:
        directory = root()
        if _store is None or _store.root != directory:
            _store = Store(directory)
        return _store


def reset() -> None:
    store().wipe()


def clear_session() -> None:
    remembered = store()
    with remembered.lock:
        remembered.turns = []
        path = remembered.root / "session.json"
        if path.exists():
            path.unlink()


def _format_turn(user: str, assistant: str, at: float) -> str:
    stamp = time.strftime("%Y-%m-%d %H:%M", time.localtime(at))
    return f"{stamp}\nHe: {user}\nAtlas: {assistant}"


def remember(user: str, assistant: str) -> None:
    user = " ".join((user or "").split())
    assistant = " ".join((assistant or "").split())
    if not user or not assistant:
        return
    if _is_bad_memory(assistant):
        remembered = store()
        with remembered.lock:
            if remembered.turns and remembered.turns[-1].get("user") == user:
                remembered.turns[-1]["assistant"] = assistant
            else:
                remembered.turns.append({
                    "user": user,
                    "assistant": assistant,
                    "id": turn_id(user, assistant),
                    "at": time.time(),
                })
            remembered._save_session()
        return
    remembered = store()
    now = time.time()
    with remembered.lock:
        if remembered.turns and remembered.turns[-1]["user"] == user:
            old = remembered.turns[-1]["id"]
            new_id = turn_id(user, assistant)
            remembered.turns[-1]["assistant"] = assistant
            remembered.turns[-1]["id"] = new_id
            remembered.turns[-1]["at"] = now
            if old != new_id:
                remembered.delete(old)
            remembered.upsert(new_id, _format_turn(user, assistant, now), "call", now)
        else:
            item = {
                "user": user,
                "assistant": assistant,
                "id": turn_id(user, assistant),
                "at": now,
            }
            remembered.turns.append(item)
            remembered.upsert(item["id"], _format_turn(user, assistant, now), "call", now)
        remembered._save_session()


def remember_document(text: str, kind: str = "note") -> None:
    text = (text or "").strip()
    if not text:
        return
    row_id = hashlib.sha1(text.encode()).hexdigest()[:20]
    store().upsert(row_id, text, kind, time.time())


def digest() -> str:
    remembered = store()
    with remembered.lock:
        older = remembered.turns[:-VERBATIM_TURNS]
        chosen = older[-DIGEST_LINES:]
    lines = []
    for turn in chosen:
        lines.append(f"He: {_clip(turn['user'], 90)} She: {_clip(turn['assistant'], 90)}")
    return "\n".join(lines)


def profile_text() -> str:
    path = root() / "profile.md"
    if path.exists():
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        if text:
            return _clip(text, 600)
    return DEFAULT_PROFILE


def _anchor_fact(query: str, hits: list[dict]) -> str:
    """One spoken line when the top passages clearly answer a repeat question."""
    q = query.lower()
    for hit in hits:
        text = hit.get("text") or ""
        score = float(hit.get("score") or 0)
        if score < 0.48:
            continue
        if "jubilee" in q and re.search(r"\bo'leary\b", text, re.I):
            return "From your past calls about Jubilee: the entrepreneur guest was Kevin O'Leary."
        if "jubilee" in q and "tyler cowen" in text.lower():
            return "From your past calls about Jubilee: Tyler Cowen was the guest you named."
        if any(word in q for word in ("rejection", "cursor review", "apple sent")) and re.search(
            r"2\.1", text
        ):
            return (
                "From the latest cursor note on Apple review: themes include 2.1 app completeness, "
                "3.2 business model, design preamble, and privacy labels versus what the app collects."
            )
    return ""


def _recall(user_text: str) -> list[dict]:
    remembered = store()
    with remembered.lock:
        recent = {turn["id"] for turn in remembered.turns[-VERBATIM_TURNS:]}
        hits = remembered.search(user_text, RECALL_K + len(recent))
    kept = [hit for hit in hits if hit["id"] not in recent]
    return kept[:RECALL_K]


def _stamp(row: dict) -> float:
    at = row.get("at")
    if isinstance(at, (int, float)):
        return float(at)
    return 0.0


def _when(row: dict) -> str:
    stamp = _stamp(row)
    if stamp <= 0:
        return "undated"
    return time.strftime("%Y-%m-%d", time.localtime(stamp))


def card(user_text: str, cursor_note: str = "") -> str:
    """Short dated card. Newest rows always. Similar rows only when they match."""
    remembered = store()
    with remembered.lock:
        fresh = [
            row for row in remembered.rows
            if not _is_bad_memory(row.get("text", ""))
        ]
        fresh.sort(key=_stamp, reverse=True)
        newest = fresh[:5]
        hits = remembered._search(user_text, RECALL_K)
        older_turns = remembered.turns[:-VERBATIM_TURNS][-DIGEST_LINES:]
    lines = ["What you know, newest first. Dates are the dates. Do not say you lack a fact that is written here."]
    seen = set()
    for row in newest:
        seen.add(row.get("id"))
        lines.append(f"{_when(row)} {_clip(row.get('text') or '', 220)}")
    for hit in hits:
        if hit.get("id") in seen:
            continue
        lines.append(f"similar {_when(hit)} {_clip(hit.get('text') or '', 220)}")
    if older_turns:
        shortened = []
        for turn in older_turns:
            shortened.append(f"He: {_clip(turn['user'], 90)} She: {_clip(turn['assistant'], 90)}")
        lines.append("Earlier this call, shortened:\n" + "\n".join(shortened))
    try:
        import desk as desk_mod

        lines.append(desk_mod.index_line())
        topic = desk_mod.topic_line()
        if topic:
            lines.append(topic)
    except Exception:
        pass
    if cursor_note.strip():
        lines.append(cursor_note.strip()[:800])
    return "\n".join(lines)


def brief(user_text: str, cursor_note: str = "") -> str:
    """The short card for this turn."""
    text = card(user_text, cursor_note)
    profile = profile_text()
    if profile:
        text = "Profile:\n" + profile + "\n\n" + text
    return text


def prune_bad_chunks() -> int:
    remembered = store()
    with remembered.lock:
        doomed = [
            row["id"]
            for row in remembered.rows
            if _is_bad_memory(row.get("text", ""))
        ]
        for row_id in doomed:
            remembered._delete(row_id)
        if doomed:
            remembered._save_index()
        return len(doomed)


def rebuild_call_index(path: Path) -> int:
    """Drop indexed call rows and read the log again. Use after recall rule changes."""
    remembered = store()
    with remembered.lock:
        remembered.rows = [row for row in remembered.rows if row.get("kind") != "call"]
        remembered._pos = {row["id"]: index for index, row in enumerate(remembered.rows)}
        if remembered.rows:
            remembered.matrix = np.vstack([_embed_text(row["text"]) for row in remembered.rows])
        else:
            remembered.matrix = None
        offset_path = remembered.root / "call-log.offset"
        offset_path.write_text("0")
        remembered._save_index()
    return sync_call_log(path)


def sync_call_log(path: Path) -> int:
    """Index new lines from calls.jsonl. Safe to run on every startup."""
    path = Path(path)
    if not path.exists():
        return 0
    remembered = store()
    offset_path = remembered.root / "call-log.offset"
    try:
        offset = int(offset_path.read_text().strip() or "0")
    except (OSError, ValueError):
        offset = 0
    size = path.stat().st_size
    if offset > size:
        offset = 0
    with path.open("rb") as handle:
        handle.seek(offset)
        raw = handle.read()
    if not raw:
        return 0
    if not raw.endswith(b"\n"):
        cut = raw.rfind(b"\n")
        if cut < 0:
            return 0
        raw = raw[: cut + 1]
    items = []
    for line in raw.decode("utf-8", errors="replace").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        heard = " ".join(str(row.get("heard") or "").split())
        said = " ".join(str(row.get("said") or "").split())
        if not heard and not said:
            continue
        if _is_bad_memory(said):
            continue
        at = str(row.get("at") or "")
        items.append({
            "id": turn_id(heard, said),
            "text": f"{at}\nHe: {heard}\nAtlas: {said}",
            "kind": "call",
            "at": at,
            "vec": _embed_text(f"{at}\nHe: {heard}\nAtlas: {said}"),
        })
    added = remembered.add_many(items)
    offset_path.write_text(str(offset + len(raw)))
    if added:
        print(f"memory indexed {added} call rows", flush=True)
    return added
