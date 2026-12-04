# MacBook — do not install LaunchAgent by default

Production: **Mac Mini** runs `com.atlas.voice-local`. The iPhone talks to that host.

As of 2026-12-03 the MacBook login item was removed. Details: vocalLearn `atlas-personal-context/voice-notes/MACBOOK-VOICE-OFF.md`.

To run locally once for debugging, use `python app.py` or restore the plist from `~/Library/Application Support/Atlas/disabled/`. Do not copy `com.atlas.voice-local.plist` into LaunchAgents on the MacBook unless you mean to keep ~2–3 GB resident RAM again.