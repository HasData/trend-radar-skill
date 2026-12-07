<p align="center">
  <img src="docs/trend-radar.gif" width="100%" alt="Trend Radar finds that searches for rocket vibe coding broke out and links them to TechCrunch's report that Rocket is shutting down, carried by 6 outlets">
</p>
<p align="center"><sub>Real output on recorded HasData data. <a href="docs/trend-radar.mp4">With sound (MP4)</a></sub></p>

<h1 align="center">Trend Radar</h1>

<p align="center"><b>Google Trends shows you what is spiking. Trend Radar tells you why.</b></p>

<p align="center">
  <img src="https://img.shields.io/badge/license-MIT-22c55e" alt="MIT">
  <img src="https://img.shields.io/badge/python-3.9%2B-3776ab" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/dependencies-none-0f172a" alt="No dependencies">
  <img src="https://img.shields.io/badge/Agent%20Skills-Claude%20Code%20%C2%B7%20Cursor%20%C2%B7%20Codex-f59e0b" alt="Agent Skills">
</p>

Ask your agent about a topic. Trend Radar finds the Google searches breaking out around it, matches each
one to the story behind it (news, YouTube, short videos or the web), and adds how the topic itself is moving
and the week's top stories. One command, any topic, no setup. Data comes from [HasData](https://hasdata.com)
APIs, so there is no scraping on your machine, no Google account and no
[pytrends](https://github.com/GeneralMills/pytrends) (archived since 2024).

## A real example

On December 5, 2026, Google Trends listed **"rocket vibe coding"** as a Breakout search in the US: searches
up more than 50x. Nothing on the Trends page says why. Trend Radar does:

```
/trend-radar "vibe coding" "mcp servers" "ai code review"

## Breaking out, and the story behind it

1. "rocket vibe coding" · Breakout: searches up more than 50x
   Story behind it: Rocket, an Indian rival to Lovable and Replit, is shutting down
   TechCrunch · 5 days ago · 6 outlets
2. "awesome mcp servers" · Breakout: searches up more than 50x
   No news story yet. Top Google result: patriksimek/awesome-mcp-servers-2 - GitHub
3. "vibe coding 101 with replit" · Breakout: searches up more than 50x
   No news story yet. Top Google result: Vibe Coding 101 with Replit - DeepLearning.AI

## Your topics · last 7 days

| Topic          | Search, last 14 days | vs the 3 weeks before | News                    |
| vibe coding    | ▁█▆▃▃▇▄▁▂▂▃▄▂▁       | −13% ■ steady         | 35 articles, 32 outlets |
| mcp servers    | ▂▂▆▇▆▂▂▁▂▆▆██▅       | −26% ▼ cooling        | 38 articles, 28 outlets |
| ai code review | ▆▅▆▆▆▁▃▁▃▆▅▆█▅       | −33% ▼ cooling        | 36 articles, 24 outlets |
```

…followed by the top stories for each topic, with links. Full output: [docs/example.md](docs/example.md).

## Try it in ten seconds, without a key

```bash
git clone https://github.com/HasData/trend-radar-skill && cd trend-radar-skill
python3 skills/trend-radar/scripts/radar.py scan --demo
```

On Windows the command is `python` instead of `python3`. The demo runs on the real HasData responses behind
the example above. Nothing to install, no key, no credits.

## Install

```bash
npx skills add hasdata/trend-radar-skill
```

Then, in your agent:

```
/trend-radar vibe coding
```

or just ask: *"What is breaking out around vibe coding, and why?"*

<details>
<summary>Claude Code plugin, and other agents</summary>

```
/plugin marketplace add https://github.com/HasData/trend-radar-skill
/plugin install trend-radar@hasdata-trend-radar
```

Commands then show up as `/trend-radar:trend-radar` and so on. For any other agent, clone the repo and
point it at `skills/`. Each command is a folder with a `SKILL.md`; all of them use the engine in
`skills/trend-radar/scripts/radar.py`, so keep the folders together.
</details>

## Commands

| Command | What you get |
|---|---|
| `/trend-radar <topics>` | Breakouts and the story behind each, how every topic is moving, and the top stories. 1 to 5 topics; `--save` remembers them, so `/trend-radar` alone becomes your morning brief |
| `/trend-compare <a> <b>` | 2 to 5 topics on one Google Trends scale, this week's news count, and the countries where each is strongest |
| `/trend-watch` | A daily or weekly HasData Monitor on your topics, with optional email and a plain-words filter. Asks before spending |
| `/trend-changes` | What those monitors caught since you last looked, grouped by source. What your goal filter set aside is counted with its reason and stays out of the list unless you ask (`--unfiltered`) |

Every command takes `--demo` and runs on recorded HasData responses with no key: the scan and compare on
three topics recorded on December 5, 2026, the monitors on "openai" recorded on December 7, 2026.

## HasData key and credits

Live data needs a HasData API key. The free plan gives **1,000 credits a month with no card**
([pricing](https://hasdata.com/prices)).

| Run | Credits |
|---|---|
| `/trend-radar` on one topic | about 50, plus up to 15 for each breakout the topic's own news does not explain |
| `/trend-radar` on three topics | about 130 to 175 |
| Running it again the same day | 0, it reads the day's cache |
| `/trend-compare` on three topics | 50 |
| A monitor on three topics, news only | 30 per check: about 130 a month weekly |

So the free plan covers a weekly three-topic scan plus about five single-topic scans a month.

1. Sign up at [app.hasdata.com](https://app.hasdata.com) and copy your API key.
2. Put it in your shell, not in a file inside the repo: `export HASDATA_API_KEY="your-key"`.
3. Ask your agent: `/trend-radar <your topic>`.

## How it decides

- **Breakouts** are Google's rising searches for your topic that grew +100% or more ("Breakout" means more
  than +5000%) and name something, a product, a company, a course, rather than a plain question like
  "what is X".
- **The story behind each one** is found in this order: articles already fetched for the topic that name it
  (the first widely known outlet to report it leads), then a Google News search for the rising search
  itself, then the top Google result. It is a match by name and timing, not proof of cause, and the output
  says which kind it is.
- **Momentum** comes from Google Trends alone: the last 7 days against the 3 weeks before, rising at +15%,
  cooling at -15%.
- **Top stories** are scored on relevance, freshness, source and views per day. The same story from several
  outlets or platforms is merged and lifted. If nothing passes, it says "nothing solid this window" instead
  of padding, and a source that failed is reported as failed, never as "no news".

Every weight and threshold: [`skills/trend-radar/references/scoring.md`](skills/trend-radar/references/scoring.md).

## Data sources

All through [HasData](https://hasdata.com) APIs:

| API | What Trend Radar takes from it | Docs |
|---|---|---|
| [Google Trends API](https://hasdata.com/apis/google-trends-api) | search interest over time, rising searches, interest by country | [docs](https://docs.hasdata.com/apis/google-trends/search) |
| [Google News API](https://hasdata.com/apis/google-news-api) | the week's articles and the outlets behind them | [docs](https://docs.hasdata.com/apis/google-serp/news) |
| [Google Short Videos API](https://hasdata.com/apis/google-short-videos-api) | TikTok, YouTube Shorts, Instagram and Facebook clips in one request | [docs](https://docs.hasdata.com/apis/google-serp/short-videos) |
| [YouTube Scraper API](https://hasdata.com/apis/youtube-scraper-api) | new videos with their views | [docs](https://docs.hasdata.com/apis/youtube/search) |
| [TikTok Scraper API](https://hasdata.com/apis/tiktok-scraper-api) | posts with play counts (`--deep`) | [docs](https://docs.hasdata.com/apis/tiktok/search) |
| [Google SERP API](https://hasdata.com/apis/google-serp-api) | the top Google result for a breakout no news explains (SERP Light) | [docs](https://docs.hasdata.com/apis/google-serp/serp-light) |
| [Monitors](https://hasdata.com/monitoring) | scheduled re-checks and the feed of what changed | [docs](https://docs.hasdata.com/apis/monitoring/quickstart) |

## What it sends and stores

- Requests go only to `api.hasdata.com`: your topics, country and language, plus your key in a header.
  No other APIs, no telemetry, no hooks, nothing posted anywhere.
- The key is read from `HASDATA_API_KEY`. It is never printed or written to disk.
- Local files live in `~/.trend-radar/` (set `TREND_RADAR_HOME` to move them): saved settings, the day's
  response cache, the links already shown (kept 30 days) and the monitors feed position. Delete the folder to
  start over.
- Output carries titles, outlets, public channel names and links. It never stores article text or data
  about people.

## Requirements

Python 3.9 or newer, standard library only.

## License

MIT.

Built by [HasData](https://hasdata.com), a cloud platform for extracting public web data. More skills for
your agent: [hasdata.com/integrations/agent-skills](https://hasdata.com/integrations/agent-skills) and
[HasData/agent-skills](https://github.com/HasData/agent-skills).
