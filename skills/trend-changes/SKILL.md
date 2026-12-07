---
name: trend-changes
description: Read what your trend-radar monitors caught since you last looked - new articles, videos and short clips per topic, with links - from the HasData Monitors changes feed. Reading is free. Use for "anything new?", "what did the monitors find", "news since yesterday" once trend-watch is set up.
license: MIT
---

# trend-changes

Uses the engine of the `trend-radar` skill next to this one:
`../trend-radar/scripts/radar.py` (in Claude Code: `${CLAUDE_SKILL_DIR}/../trend-radar/scripts/radar.py`).
If that folder is missing, install the whole pack: `npx skills add hasdata/trend-radar-skill`.

1. Run `python3 radar.py changes`. It shows what arrived since the last read, grouped by topic and source,
   and remembers where it stopped. `--peek` reads without moving that position; `--all` shows the latest
   100 changes; `--demo` shows a real recording (Monitors on "openai", 2026-12-07) with no key.
2. If a monitor has a goal, HasData's AI filter rules on each check. A group it set aside is counted with
   the filter's reason and not listed; `--unfiltered` lists it too. Tell the user what was set aside and why.
3. If there are no trend-radar monitors yet, offer trend-watch.
4. Show the list as printed. Failed checks are listed separately; say that they are not the same as
   "nothing new".

Cost: free. Credits are spent only by the monitors' scheduled checks.

Rules for showing results: see the `trend-radar` skill, "Presenting results".
