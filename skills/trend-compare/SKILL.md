---
name: trend-compare
description: Compare 2 to 5 topics side by side on one Google Trends scale - which draws more searches, which is gaining, how much news each got this week, and in which countries each is strongest. Use for "X vs Y", "which is bigger", "compare these topics", "what is growing faster".
license: MIT
---

# trend-compare

Uses the engine of the `trend-radar` skill next to this one:
`../trend-radar/scripts/radar.py` (in Claude Code: `${CLAUDE_SKILL_DIR}/../trend-radar/scripts/radar.py`).
If that folder is missing, install the whole pack: `npx skills add hasdata/trend-radar-skill`.

1. Collect 2 to 5 short search phrases. With none given, the engine compares the saved topics.
2. Run `python3 radar.py compare "topic a" "topic b"` (`--demo` compares the three demo topics).
3. Show the table and the summary lines as printed. Search interest is on one shared 0-100 scale, so
   "5x the searches" is a real ratio between the topics, not an absolute volume.

Cost: 2 requests plus one per topic (50 credits for 3 topics).

Rules for showing results: see the `trend-radar` skill, "Presenting results".
