# Atlas voice sims (live Qwen, dry Cursor)

All three use `qwen_events` like the phone. Set `ATLAS_CURSOR_DRY=1`. Costs **Qwen API** only.

```bash
cd projects/atlas/server/voice-local
export ATLAS_CURSOR_DRY=1
PY="$HOME/Library/Application Support/Atlas/voice-venv/bin/python"
```

| Script | Focus | JSON log |
| --- | --- | --- |
| `simulate_transcript.py` | Memory, cursor gate, Jubilee, ship check, weather “report” trap | `simulate_latest.json` |
| `simulate_kept_apple.py` | Kept / Apple review, privacy plist, promote guard, bare-minimum recall | `simulate_kept_apple_latest.json` |
| `simulate_family_demo.py` | Demo notes, NOW read, no rewrite, hold-on mute | `simulate_family_demo_latest.json` |

Offline gates only: `test_memory.py`.

## Tendencies seen across sims (fix or watch)

1. **Web search for non-live facts** — e.g. Kept review status in CURRENT. Mitigation: standing-brief note in `system_prompt`; prefer brief/recall first.
2. **Repo lookup when recall should answer** — Jubilee / rejection themes. Mitigation: `memory._anchor_fact`, seed `cursor-jobs/LATEST.md`, prune bad call rows.
3. **Flash cheers production promote** — constitution violation. Mitigation: `promote_guard()` in `qwen_choice` (locked rings).
4. **Fake cursor cancel** — “No, cancel that” without server gate. Mitigation: `denies()` accepts `cancel` + `that`.
5. **Outdated CURRENT** — still mentions eight-exchange memory. Update `CURRENT-2026-11-18.md` when convenient; sims also flag if she quotes it.
6. **`look_at_code` read misses** — search hit instead of file body on some paths. Watch PrivacyInfo / plist turns; deepen read when search is not enough.

Re-index call log (slow): `ATLAS_MEMORY_REINDEX=1` on sim #1 only.

## MacBook vs Mac Mini

Production voice runs on the **Mac Mini** only. The MacBook LaunchAgent was disabled 2026-12-03; see vocalLearn `atlas-personal-context/voice-notes/MACBOOK-VOICE-OFF.md`. Run sims manually with `python app.py` or temporarily restore the plist from `~/Library/Application Support/Atlas/disabled/`.