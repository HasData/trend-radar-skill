---
name: trend-watch
description: Put your topics on a schedule with HasData Monitors - a daily or weekly re-check of Google News, YouTube or short videos that records every new item, can email you, and can filter changes against a goal in plain words. Also lists, pauses, resumes, runs or deletes those monitors. Use for "alert me when", "watch this topic", "daily check", "stop watching".
license: MIT
---

# trend-watch

Uses the engine of the `trend-radar` skill next to this one:
`../trend-radar/scripts/radar.py` (in Claude Code: `${CLAUDE_SKILL_DIR}/../trend-radar/scripts/radar.py`).
If that folder is missing, install the whole pack: `npx skills add hasdata/trend-radar-skill`.

A monitor spends credits on every scheduled check, so creating one needs the user's clear yes.

1. Run `python3 radar.py watch create --topics "topic one, topic two" --every 7d` (or `--every 24h`)
   **without** `--yes` first. Without `--topics` it uses the topics saved with `trend-radar --save`.
   Options: `--sources news,youtube,shorts` (default news), `--email you@example.com` (the user's own
   address only), `--goal "only funding rounds and product launches"` (HasData's AI filter, +2 credits
   per change it judges).
2. Show the plan and the monthly cost it prints. Only after the user agrees, run the same command with
   `--yes`.
3. Manage existing ones with `radar.py watch list`, `watch pause`, `watch resume`, `watch run --yes`
   (check now, costs like a request) and `watch delete --yes`. Add `--id <id>` to act on one monitor.
   Confirm with the user before `run` and `delete`.
4. New items show up from the second check on; read them with trend-changes.

Cost: topics × sources × 10 credits per check. 3 topics on news: 30 credits a check, about 130 a month
weekly, about 900 a month daily.

Rules for showing results: see the `trend-radar` skill, "Presenting results".
