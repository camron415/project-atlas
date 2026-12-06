"""Offline checks for the desk lists and the topic line. No model calls."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

os.environ["ATLAS_DESK_DIR"] = tempfile.mkdtemp(prefix="atlas-desk-test-")
os.environ["ATLAS_MEMORY_DIR"] = tempfile.mkdtemp(prefix="atlas-memory-test-")
sys.path.insert(0, str(Path(__file__).resolve().parent))

import desk
from app import remembers_us


def main() -> None:
    assert desk.append_line("grocery", "oat milk") == "Added oat milk to groceries."
    assert "oat milk" in desk.read_page("groceries")
    again = desk.append_line("groceries", "Oat milk")
    assert again.startswith("Added")
    assert desk._lines("groceries") == ["oat milk"]
    index = desk.index_line()
    assert "Open: groceries (1)" in index
    assert "oat milk" not in index
    desk.note_turn("We talked about the Jubilee video.", "Yes.")
    assert "Kevin O'Leary" in desk.guest_from_topic("Who was the guest?")
    assert desk.guest_from_topic("What time is it?") == ""
    desk.note_turn("I want to go to Costco.", "Which one?")
    assert "Costco" in desk.topic_line()
    assert "Kevin" not in desk.topic_line()
    assert remembers_us("Can you summarize the conversations we had yesterday?")
    assert not remembers_us("What are Costco hours today?")
    print("desk ok")


if __name__ == "__main__":
    main()
