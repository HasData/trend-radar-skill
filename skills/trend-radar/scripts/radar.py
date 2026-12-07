#!/usr/bin/env python3
"""Trend Radar: what is breaking out around your topics, and the story behind it, from HasData APIs.

Python 3.9+, standard library only. Reads the API key from HASDATA_API_KEY and never prints or
stores it. Every network call goes to api.hasdata.com.

    python radar.py scan "vibe coding"                 one topic, no setup
    python radar.py scan "a" "b" "c" --save            several topics, remembered for next time
    python radar.py scan                               the saved topics
    python radar.py compare "mcp servers" "vibe coding"
    python radar.py watch create|list|run|pause|resume|delete
    python radar.py changes

Add --demo to try it on recorded data without a key, --json for machine-readable output.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

VERSION = "0.2.1"
API = "https://api.hasdata.com"
CREDITS_PER_CALL = 10  # Trends, News, Short Videos, YouTube Search, TikTok Search
CREDITS = {"serp": 5}  # Google SERP Light
MAX_TOPICS = 5
HERE = Path(__file__).resolve().parent
DEMO_DIR = HERE.parent / "demo"
HOME = Path(os.environ.get("TREND_RADAR_HOME") or (Path.home() / ".trend-radar"))
MONITOR_PREFIX = "trend-radar"

ENDPOINTS = {
    "trends": "/scrape/google-trends/search",
    "news": "/scrape/google/news",
    "shorts": "/scrape/google/short-videos",
    "youtube": "/scrape/youtube/search",
    "tiktok": "/scrape/tiktok/search",
    "serp": "/scrape/google-light/serp",
}
SHORT_LABELS = {"news": "Google News", "youtube": "YouTube", "shorts": "Short videos", "tiktok": "TikTok"}
SOURCE_LABELS = {
    "trends": "Google Trends",
    "news": "Google News",
    "shorts": "Short videos (TikTok, Shorts, Reels via Google)",
    "youtube": "YouTube",
    "tiktok": "TikTok",
}
DEFAULT_CONFIG = {
    "topics": [],
    "country": "us",
    "language": "en",
    "window": "week",
    "sources": ["news", "shorts", "youtube"],
}
ALL_SOURCES = ["news", "shorts", "youtube", "tiktok"]

# Scoring constants. See references/scoring.md for the reasoning.
RISING_SEARCH = 0.15       # +15% search interest vs the baseline
COOLING_SEARCH = -0.15
SHOW_FLOOR = 80            # a story needs this score, or two platforms, to be shown
PLATFORM_WEIGHT = {"news": 1.0, "youtube": 0.85, "tiktok": 0.6}
NEWS_ENGAGEMENT = 0.4      # articles carry no view counts; outlets that repeat a story add a bonus instead
# views per day: below the floor counts as no traction, at the ceiling as full traction (log scale between)
VIEWS_FLOOR = {"youtube": 100, "tiktok": 500}
VIEWS_CEILING = {"youtube": 50000, "tiktok": 200000}
# When one of these carried a story, its headline is shown first. It changes which link leads a story,
# never whether a story is shown or how it ranks.
KNOWN_OUTLETS = {o.lower() for o in """
Reuters|Associated Press|AP News|Bloomberg|Financial Times|The Wall Street Journal|The New York Times|
The Washington Post|BBC|The Guardian|CNBC|CNN|Axios|Fortune|Forbes|Business Insider|The Economic Times|
TechCrunch|The Verge|Wired|Ars Technica|Engadget|VentureBeat|ZDNET|ZDNet|CNET|TechRadar|The Register|
GeekWire|Fast Company|InfoWorld|The Information|Mashable|PCMag|Tom's Hardware|9to5Mac|Android Authority|
Mint|Business Standard|Nikkei Asia|South China Morning Post|Le Monde|Der Spiegel|Handelsblatt
""".replace("\n", "").split("|") if o.strip()}
DISTINCT_SHARE = 0.15      # a word in at most 15% of a topic's items is distinctive enough to tie two titles
STORIES_PER_TOPIC = 3
SEEN_DAYS = 30

STOPWORDS = set("""
a an the of for to in on at by and or but with without vs versus is are was were be been it its this that
these those how what why when who which your you my our we i new best top guide tutorial explained explain
video videos shorts short official full update updates just now here get got will can should do does using use
more than much still very really about into from over after before every each all any some most less
""".split())
# Words too common in tech headlines to tie two titles into one story.
CLUSTER_GENERIC = set("""
tool tools call calls launch launches launched coder coders agent agents app apps build builds builder building
write writes written writing open source free human humans developer developers team teams user users
says say said way first make makes made need needs stop start run runs work works working want wants
help helps better faster easy simple day days week weeks year years time today tips trick tricks thing things
""".split())

SPARK = "▁▂▃▄▅▆▇█"
NOW: datetime = datetime.now(timezone.utc)


class RadarError(Exception):
    pass


# --------------------------------------------------------------------------- storage

def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def load_config(demo: bool) -> dict:
    if demo:
        meta = load_json(DEMO_DIR / "meta.json", {})
        return {**DEFAULT_CONFIG, **meta.get("config", {})}
    return {**DEFAULT_CONFIG, **load_json(HOME / "config.json", {})}


# --------------------------------------------------------------------------- HTTP

def signature(path: str, params: dict) -> str:
    query = urllib.parse.urlencode(sorted((k, str(v)) for k, v in params.items() if v not in (None, "")))
    return f"{path}?{query}"


def file_prefix(path: str) -> str:
    """A short name per endpoint, so cache and demo paths stay well under Windows' 260-character limit."""
    short = {v: k for k, v in ENDPOINTS.items()}
    short.update({"/monitors": "monitors", "/monitors/changes": "changes"})
    return short.get(path) or path.strip("/").replace("/", "-")


def sig_file(sig: str) -> str:
    return f"{file_prefix(sig.split('?')[0])}-{hashlib.sha1(sig.encode()).hexdigest()[:12]}.json"


class Client:
    """Calls HasData one request at a time. Scrape responses are cached for the day."""

    def __init__(self, demo: bool = False):
        self.demo = demo
        self.key = os.environ.get("HASDATA_API_KEY", "").strip()
        self.live_calls = 0
        self.live_credits = 0
        self.cache_hits = 0
        self.recorded: list[str] = []

    def need_key(self) -> None:
        if not self.demo and not self.key:
            raise RadarError(
                "HASDATA_API_KEY is not set.\n"
                "Get a key at https://app.hasdata.com (the free plan gives 1,000 credits a month, no card),\n"
                "then: export HASDATA_API_KEY=\"your-key\"\n"
                "Or try the recorded demo first: add --demo to the command."
            )

    def scrape(self, source: str, params: dict):
        """Returns (data, error). Error is a short string; data is None on error."""
        path = ENDPOINTS[source]
        sig = signature(path, params)
        if self.demo:
            data = load_json(DEMO_DIR / "responses" / sig_file(sig), None)
            if data is None:
                topics = ", ".join(load_json(DEMO_DIR / "meta.json", {}).get("config", {}).get("topics", []))
                raise RadarError(f"The demo recording covers a weekly scan of {topics} together or of "
                                 "\"vibe coding\" alone, and compare of the same three. This run asks for "
                                 "something else.\nSet HASDATA_API_KEY and drop --demo for live data.")
            self.cache_hits += 1
            return data, None
        cache = HOME / "cache" / NOW.strftime("%Y-%m-%d") / sig_file(sig)
        data = load_json(cache, None)
        if data is not None:
            self.cache_hits += 1
            return data, None
        self.need_key()
        data, err = self._request("GET", path, params=params)
        if err is None:
            self.live_calls += 1
            self.live_credits += CREDITS.get(source, CREDITS_PER_CALL)
            save_json(cache, data)
            self.recorded.append(sig)
        return data, err

    def monitors(self, method: str, path: str, params: dict | None = None, body: dict | None = None):
        """Monitoring API. Not cached. In demo mode only recorded GETs are answered."""
        if self.demo:
            if method != "GET":
                return None, "demo mode: nothing is created or changed"
            data = load_json(DEMO_DIR / "responses" / sig_file(signature(path, params or {})), None)
            return (data, None) if data is not None else (None, "the demo has no recorded monitors")
        self.need_key()
        return self._request(method, path, params=params, body=body)

    def _request(self, method: str, path: str, params: dict | None = None, body: dict | None = None):
        url = API + path
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v not in (None, "")})
        data = json.dumps(body).encode() if body is not None else None
        headers = {"x-api-key": self.key, "Content-Type": "application/json",
                   "User-Agent": f"trend-radar-skill/{VERSION}"}
        last = ""
        for attempt in range(3):
            req = urllib.request.Request(url, data=data, headers=headers, method=method)
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    raw = resp.read()
                    return (json.loads(raw) if raw else {}), None
            except urllib.error.HTTPError as e:
                detail = e.read()[:300].decode("utf-8", "replace")
                last = f"HTTP {e.code}"
                if e.code == 401:
                    return None, "HTTP 401: the API key was rejected"
                if e.code in (429, 500, 502, 503, 504) and attempt < 2:
                    time.sleep(3 * (attempt + 1))
                    continue
                msg = re.sub(r"\s+", " ", detail)
                return None, f"{last}: {msg[:160]}" if msg else last
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last = f"network error: {getattr(e, 'reason', e)}"
                if attempt < 2:
                    time.sleep(3)
                    continue
        return None, last


# --------------------------------------------------------------------------- parsing helpers

def parse_iso(value) -> datetime | None:
    if not value or not isinstance(value, str):
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


_REL = re.compile(
    r"(\d+)\s*(months?|mo|minutes?|mins?|m|hours?|hrs?|h|days?|d|weeks?|wks?|w|years?|yrs?|y|seconds?|secs?|s)\s+ago",
    re.I)
_UNIT_HOURS = {"mo": 720, "mi": 1 / 60, "m": 1 / 60, "h": 1, "d": 24, "w": 168, "y": 8760, "s": 1 / 3600}


def age_from_relative(text) -> float | None:
    """'6d ago', '9h ago', '2 weeks ago' -> hours."""
    if not text:
        return None
    m = _REL.search(str(text))
    if not m:
        return None
    unit = m.group(2).lower()
    if unit.startswith("mo"):
        key = "mo"
    elif unit.startswith("mi") or unit == "m":
        key = "m"
    else:
        key = unit[0]
    return int(m.group(1)) * _UNIT_HOURS[key]


def views_from_text(text) -> int | None:
    """'55K views · 21h ago' -> 55000, '1 view · 41 min ago' -> 1, 'No views' -> 0. The Shorts shelf's own
    `views` field has read '1 view' as 1,000,000 (seen 2026-12-07), so the text wins when it can be read."""
    t = str(text or "")
    if re.match(r"\s*no views", t, re.I):
        return 0
    m = re.match(r"\s*([\d.,]+)\s*([KMB]?)\s+views?(?!\w)", t, re.I)
    if not m:
        return None
    n = float(m.group(1).replace(",", ""))
    return int(n * {"": 1, "K": 1e3, "M": 1e6, "B": 1e9}[m.group(2).upper()])


def hours_since(dt: datetime | None) -> float | None:
    if dt is None:
        return None
    return max(0.0, (NOW - dt).total_seconds() / 3600)


def words(text: str) -> list[str]:
    return re.findall(r"\w+", (text or "").lower())


def stem(word: str) -> str:
    """Crude English suffix strip, enough to match review/reviews/reviewer, code/coding/coded."""
    for suf in ("ings", "ing", "ers", "er", "ed", "es", "s"):
        if word.endswith(suf) and len(word) - len(suf) >= 3:
            return word[: -len(suf)]
    return word


def relevance(topic: str, text: str) -> float:
    """1.0 exact phrase, 0.8 every word, less for partial matches, 0 for none."""
    low = (text or "").lower()
    if topic.lower() in low:
        return 1.0
    squashed = re.sub(r"\W", "", topic.lower())
    if len(squashed) >= 6 and squashed in re.sub(r"\W", "", low):
        return 0.9
    need = {stem(w) for w in words(topic) if w not in STOPWORDS} or {stem(w) for w in words(topic)}
    have = {stem(w) for w in words(text)}
    if not need:
        return 0.0
    hit = len(need & have) / len(need)
    return 0.8 if hit == 1 else round(0.5 * hit, 3)


def norm_url(url: str) -> str:
    u = urllib.parse.urlsplit(url or "")
    host = re.sub(r"^(www|m|amp)\.", "", u.netloc.lower())
    return f"{host}{u.path.rstrip('/')}"


def item_key(url: str, video_id: str | None = None) -> str:
    if video_id and "youtu" in (url or ""):
        return f"yt:{video_id}"
    m = re.search(r"tiktok\.com/@[^/]+/video/(\d+)", url or "")
    if m:
        return f"tt:{m.group(1)}"
    m = re.search(r"(?:youtube\.com/(?:watch\?v=|shorts/)|youtu\.be/)([\w-]{6,})", url or "")
    if m:
        return f"yt:{m.group(1)}"
    return norm_url(url)


def clean_youtube_link(url: str) -> str:
    m = re.search(r"(?:watch\?v=|shorts/)([\w-]{6,})", url or "")
    if not m:
        return url
    return f"https://www.youtube.com/{'shorts/' if 'shorts/' in url else 'watch?v='}{m.group(1)}"


def short_title(text: str, limit: int = 110) -> str:
    text = re.sub(r"\s+", " ", text or "").strip()
    text = re.sub(r"(\s#\w+)+\s*$", "", text)  # trailing hashtag runs
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def domain_name(url: str) -> str:
    host = urllib.parse.urlsplit(url or "").netloc.lower()
    return re.sub(r"^(www|m|amp)\.", "", host)


def fmt_count(n) -> str:
    if n is None:
        return "?"
    n = float(n)
    for div, suf in ((1e9, "B"), (1e6, "M"), (1e3, "K")):
        if n >= div:
            s = f"{n / div:.1f}".rstrip("0").rstrip(".")
            return f"{s}{suf}"
    return str(int(n))


def fmt_age(hours: float | None) -> str:
    if hours is None:
        return "this window"
    if hours < 1:
        return "just now"
    if hours < 24:
        return f"{int(hours)}h ago"
    days = int(hours // 24)
    return "1 day ago" if days == 1 else f"{days} days ago"


def fmt_pct(x: float | None) -> str:
    if x is None:
        return "n/a"
    return f"{'+' if x >= 0 else '−'}{abs(x) * 100:.0f}%"


def sparkline(values: list, width: int = 14) -> str:
    vals = [v for v in values if v is not None]
    if not vals:
        return "·" * min(width, 7)
    pts = list(values)
    if len(pts) > width:  # average into `width` buckets
        size = len(pts) / width
        buckets = []
        for i in range(width):
            chunk = [v for v in pts[int(i * size): int((i + 1) * size)] if v is not None]
            buckets.append(sum(chunk) / len(chunk) if chunk else None)
        pts = buckets
    lo, hi = min(vals), max(vals)
    out = []
    for v in pts:
        if v is None:
            out.append(" ")
        elif hi == lo:
            out.append(SPARK[3])
        else:
            out.append(SPARK[round((v - lo) / (hi - lo) * (len(SPARK) - 1))])
    return "".join(out)


# --------------------------------------------------------------------------- windows

def window_spec(window: str) -> dict:
    if window == "day":
        return {"name": "last 24 hours", "hours": 24, "trends_date": "now 7-d", "recent_points": 24,
                "youtube_date": "today", "tbs": "qdr:d", "baseline": "the 6 days before"}
    return {"name": "last 7 days", "hours": 168, "trends_date": "today 1-m", "recent_points": 7,
            "youtube_date": "week", "tbs": "qdr:w", "baseline": "the 3 weeks before"}


# --------------------------------------------------------------------------- fetchers

def trends_params(cfg, topics, data_type=None, date=None, geo=True):
    p = {"q": ",".join(topics), "date": date or "today 1-m"}
    if geo and cfg.get("country"):
        p["geo"] = cfg["country"].upper()
    if data_type:
        p["dataType"] = data_type
    return p


def fetch_timeseries(client, cfg, topics, date):
    data, err = client.scrape("trends", trends_params(cfg, topics, date=date))
    series = {t: [] for t in topics}
    if err:
        return series, err
    timeline = ((data or {}).get("interestOverTime") or {}).get("timelineData") or []
    for point in timeline:
        if point.get("isPartial"):
            continue
        for i, v in enumerate(point.get("values") or []):
            topic = topics[i] if i < len(topics) else v.get("query")
            if topic in series:
                series[topic].append(v.get("extractedValue") if v.get("hasData", True) else None)
    return series, None


def fetch_related(client, cfg, topic, kind="relatedQueries"):
    data, err = client.scrape("trends", trends_params(cfg, [topic], data_type=kind))
    if err:
        return {"rising": [], "top": []}, err
    block = (data or {}).get(kind) or {}
    topic_stems = {stem(w) for w in words(topic)}

    def rows(lst):
        out = []
        for r in lst or []:
            q = r.get("query") or (r.get("topic") or {}).get("title")
            if q:
                out.append({"query": q, "value": r.get("value"), "score": r.get("extractedValue"),
                            "on_topic": bool(topic_stems & {stem(w) for w in words(q)})})
        return out
    return {"rising": rows(block.get("rising")), "top": rows(block.get("top"))}, None


def fetch_news(client, cfg, topic):
    data, err = client.scrape("news", {"q": topic, "gl": cfg.get("country"), "hl": cfg.get("language")})
    items = []
    for r in (data or {}).get("newsResults") or []:
        src = r.get("source") or {}
        items.append({"platform": "news", "title": r.get("title") or "", "url": r.get("link") or "",
                      "outlet": src.get("name") if isinstance(src, dict) else str(src),
                      "age_h": hours_since(parse_iso(r.get("date"))), "views": None})
    return items, err


def fetch_youtube(client, cfg, topic, spec):
    data, err = client.scrape("youtube", {"q": topic, "gl": cfg.get("country"), "hl": cfg.get("language"),
                                          "date": spec["youtube_date"]})
    items = []
    for r in (data or {}).get("videoResults") or []:
        items.append({"platform": "youtube", "title": r.get("title") or "", "url": clean_youtube_link(r.get("link")),
                      "outlet": (r.get("channel") or {}).get("name"), "age_h": age_from_relative(r.get("publishedDate")),
                      "views": r.get("views"), "video_id": r.get("videoId")})
    for shelf in (data or {}).get("shortsResults") or []:
        for r in shelf.get("shorts") or []:
            items.append({"platform": "youtube", "title": r.get("title") or "", "url": clean_youtube_link(r.get("link")),
                          "outlet": None, "age_h": age_from_relative(r.get("viewsOriginal")),
                          "views": views_from_text(r.get("viewsOriginal")) if views_from_text(r.get("viewsOriginal")) is not None
                          else r.get("views"), "video_id": r.get("videoId")})
    return items, err


def fetch_shorts(client, cfg, topic, spec):
    data, err = client.scrape("shorts", {"q": topic, "gl": cfg.get("country"), "hl": cfg.get("language"),
                                         "tbs": spec["tbs"]})
    items = []
    for r in (data or {}).get("shortVideos") or []:
        platform = (r.get("source") or "web").lower()
        url = r.get("link") or ""
        if platform == "youtube":
            url = clean_youtube_link(url)
        items.append({"platform": platform, "title": r.get("title") or "", "url": url,
                      "outlet": r.get("profileName"), "age_h": None, "views": None,
                      "video_id": r.get("videoId")})
    return items, err


def fetch_tiktok(client, cfg, topic):
    data, err = client.scrape("tiktok", {"keyword": topic})
    items = []
    for r in (data or {}).get("videos") or []:
        author = (r.get("author") or {}).get("username")
        items.append({"platform": "tiktok", "title": r.get("description") or r.get("title") or "",
                      "url": r.get("url") or "", "outlet": f"@{author}" if author else None,
                      "age_h": hours_since(parse_iso(r.get("createTime"))), "views": r.get("plays")})
    return items, err


# --------------------------------------------------------------------------- scoring

def momentum(values: list, recent_points: int):
    """Mean of the last `recent_points` against the mean of everything before. None if too thin."""
    recent = [v for v in values[-recent_points:] if v is not None]
    base = [v for v in values[:-recent_points] if v is not None]
    if len(recent) < max(3, recent_points // 3) or len(base) < 5:
        return None, None, None
    r, b = sum(recent) / len(recent), sum(base) / len(base)
    if b < 1 and r < 1:
        return None, r, b
    return (r - b) / max(b, 1.0), r, b


def coverage(news: list, spec: dict):
    """Articles and outlets inside the window. Google News returns up to 100 results;
    when all of them fall inside the window the count is a floor, not a total."""
    hours = spec["hours"]
    dated = [n for n in news if n["age_h"] is not None]
    recent = [n for n in dated if n["age_h"] <= hours]
    saturated = len(news) >= 100 and dated and max(n["age_h"] for n in dated) <= hours
    return {"recent": len(recent), "saturated": bool(saturated),
            "outlets": len({n["outlet"] for n in recent if n["outlet"]})}


def verdict(search_change) -> tuple[str, str]:
    """From Google Trends only. News search is ranked toward recent articles, so article counts
    describe the window but cannot show growth on their own."""
    if search_change is None:
        return "too little search data", "·"
    if search_change >= RISING_SEARCH:
        return "rising", "▲"
    if search_change <= COOLING_SEARCH:
        return "cooling", "▼"
    return "steady", "■"


def score_item(item: dict, topic: str, spec: dict) -> float:
    rel = relevance(topic, item["title"])
    item["relevance"] = rel
    if rel == 0:
        return 0.0
    age = item.get("age_h")
    fresh = 0.5 if age is None else max(0.0, 1 - age / spec["hours"])
    weight = PLATFORM_WEIGHT.get(item["platform"], 0.6)
    views = item.get("views")
    if item["platform"] == "news":
        engage = NEWS_ENGAGEMENT
    elif views is None:
        engage = 0.2
    else:
        # a video younger than a day is judged on its views so far, not on a projected daily rate
        per_day = views / max((age if age is not None else spec["hours"]) / 24, 1.0)
        lo = math.log10(VIEWS_FLOOR.get(item["platform"], 300))
        hi = math.log10(VIEWS_CEILING.get(item["platform"], 100000))
        engage = min(1.0, max(0.0, (math.log10(max(per_day, 1)) - lo) / (hi - lo)))
        item["views_per_day"] = round(per_day)
    return round(40 * rel + 20 * fresh + 15 * weight + 25 * engage, 1)


def dedupe(items: list) -> list:
    by_key = {}
    for it in items:
        key = item_key(it["url"], it.get("video_id"))
        it["key"] = key
        old = by_key.get(key)
        if old is None:
            by_key[key] = it
            continue
        # keep the richer copy, remember that both feeds surfaced it
        keep, drop = (it, old) if (it.get("views") or 0) > (old.get("views") or 0) else (old, it)
        for f in ("age_h", "outlet", "views"):
            if keep.get(f) is None and drop.get(f) is not None:
                keep[f] = drop[f]
        by_key[key] = keep
    return list(by_key.values())


def story_words(title: str, topic: str) -> set:
    """Words that can tell one story from another: no stopwords, no generic headline words,
    and not the topic itself (every title has it)."""
    drop = set(words(topic)) | {w + "s" for w in words(topic)}
    return {stem(w) for w in words(title) if len(w) > 2 and w not in STOPWORDS and w not in CLUSTER_GENERIC
            and w not in drop and not w.isdigit()}


def cluster(items: list, topic: str) -> list:
    """Greedy: the same story told by several outlets or platforms becomes one cluster.
    Two titles tie when they share two distinctive words (rare among this topic's items),
    or when most of their words match."""
    bag = {id(it): story_words(it["title"], topic) for it in items}
    df = {}
    for ws in bag.values():
        for w in ws:
            df[w] = df.get(w, 0) + 1
    limit = max(2, DISTINCT_SHARE * len(items))
    distinct = {k: {w for w in ws if df[w] <= limit and len(w) >= 4} for k, ws in bag.items()}
    clusters = []
    for it in sorted(items, key=lambda x: -x["score"]):
        ws, ds = bag[id(it)], distinct[id(it)]
        home = None
        for c in clusters:
            common = len(ws & c["words"])
            if len(ds & c["distinct"]) >= 2 or (
                    ws and common >= 3 and common / min(len(ws), len(c["words"])) >= 0.6):
                home = c
                break
        if home is None:
            clusters.append({"lead": it, "items": [it], "words": ws, "distinct": ds})
        else:
            home["items"].append(it)
    for c in clusters:
        platforms = {i["platform"] for i in c["items"]}
        outlets = {i["outlet"] for i in c["items"] if i["platform"] == "news" and i["outlet"]}
        c["platforms"] = sorted(platforms)
        c["outlets"] = len(outlets)
        bonus = 1 + 0.15 * (len(platforms) - 1) + 0.05 * min(len(c["items"]) - 1, 6)
        c["score"] = round(c["lead"]["score"] * bonus, 1)
    return sorted(clusters, key=lambda c: -c["score"])


def match_rising(clusters: list, related, topic: str) -> None:
    """A story whose words also appear in a rising Google search is confirmed by search demand."""
    if not related or not related.get("rising"):
        return
    queries = []
    for r in related["rising"]:
        extra = story_words(r.get("query") or "", topic)
        extra = {w for w in extra if len(w) >= 4}
        if extra:
            queries.append((r, extra))
    for c in clusters:
        pool = set().union(*(story_words(i["title"], topic) for i in c["items"]))
        for r, extra in queries:
            if extra <= pool:
                c["search_match"] = f"{r['query']} ({r['value']})"
                c["score"] = round(c["score"] * 1.1, 1)
                break
    clusters.sort(key=lambda c: -c["score"])


def display_lead(c: dict) -> dict:
    """The item whose headline represents a story: a widely known outlet if one carried it,
    otherwise the best-scored item."""
    known = [i for i in c["items"] if i["platform"] == "news" and (i.get("outlet") or "").lower() in KNOWN_OUTLETS]
    if c.get("first_report"):  # the story behind a breakout: who reported it first
        pool = known or c["items"]
        return max(pool, key=lambda i: i.get("age_h") or 0)
    return max(known, key=lambda i: i.get("score", 0)) if known else c["lead"]


def solid(c: dict) -> bool:
    """Worth showing: on topic, and either strong alone or picked up by more than one source."""
    corroborated = len(c["platforms"]) >= 2 or c["outlets"] >= 2 or len(c["items"]) >= 3
    return c["lead"]["relevance"] >= 0.5 and (c["score"] >= SHOW_FLOOR or corroborated)


# --------------------------------------------------------------------------- research

def foreign(title: str, language: str) -> bool:
    """For an English brief, a title whose letters are mostly outside plain ASCII is in another language."""
    if (language or "").lower() != "en":
        return False
    letters = [ch for ch in title or "" if ch.isalpha()]
    return bool(letters) and sum(1 for ch in letters if not ch.isascii()) / len(letters) > 0.15


def gather(client, cfg, topic, spec, sources):
    """All items for one topic from the chosen sources, filtered to the window and scored."""
    status, items = {}, []
    for src in sources:
        if src == "news":
            got, err = fetch_news(client, cfg, topic)
        elif src == "youtube":
            got, err = fetch_youtube(client, cfg, topic, spec)
        elif src == "shorts":
            got, err = fetch_shorts(client, cfg, topic, spec)
        elif src == "tiktok":
            got, err = fetch_tiktok(client, cfg, topic)
        else:
            continue
        got = [it for it in got if not foreign(it["title"], cfg.get("language"))]
        for it in got:
            it["src"] = src
        status[src] = {"error": err, "found": len(got)}
        items.extend(got)
    news_all = [i for i in items if i["platform"] == "news"]
    slack = spec["hours"] * 1.15
    in_window = [i for i in items if i.get("age_h") is None or i["age_h"] <= slack]
    for src, st in status.items():
        st["in_window"] = sum(1 for i in in_window if i["src"] == src)
    for it in in_window:
        it["score"] = score_item(it, topic, spec)
    scored = dedupe([i for i in in_window if i["score"] > 0])
    return scored, news_all, status


def research_topic(client, cfg, topic, spec, sources, series, related=None):
    items, news_all, status = gather(client, cfg, topic, spec, sources)
    change, recent, base = momentum(series, spec["recent_points"])
    cov = coverage(news_all, spec) if "news" in sources and not status.get("news", {}).get("error") else None
    label, mark = verdict(change)
    clusters = cluster(items, topic)
    match_rising(clusters, related, topic)
    return {"topic": topic, "verdict": label, "mark": mark, "search_change": change,
            "search_recent": recent, "search_base": base, "spark": sparkline(series[-spec["recent_points"] * 2:]),
            "series": series, "coverage": cov, "clusters": clusters, "status": status,
            "related": related, "items": items, "news_all": news_all}


# --------------------------------------------------------------------------- memory of shown stories

def seen_filter(results, use_memory: bool):
    """Hide stories that an earlier day's brief already showed. Same-day reruns show them again."""
    if not use_memory:
        return 0
    path = HOME / "seen.json"
    seen = load_json(path, {})
    today = NOW.strftime("%Y-%m-%d")
    cutoff = (NOW - timedelta(days=SEEN_DAYS)).strftime("%Y-%m-%d")
    seen = {k: v for k, v in seen.items() if v >= cutoff}
    hidden = 0
    for res in results:
        fresh = []
        for c in res["clusters"]:
            keys = [i["key"] for i in c["items"]]
            if any(seen.get(k, today) < today for k in keys):
                hidden += 1 if solid(c) else 0
                continue
            fresh.append(c)
        res["clusters"] = fresh
        for c in [c for c in fresh if solid(c)][:STORIES_PER_TOPIC]:
            for i in c["items"]:
                seen.setdefault(i["key"], today)
    save_json(path, seen)
    return hidden


# --------------------------------------------------------------------------- rendering

def render_story(n: int, c: dict) -> list[str]:
    lead = display_lead(c)
    title = short_title(lead["title"])
    bits = []
    if lead["platform"] == "news":
        bits.append(lead["outlet"] or domain_name(lead["url"]))
    else:
        who = f" · {lead['outlet']}" if lead.get("outlet") else ""
        bits.append(f"{lead['platform'].capitalize() if lead['platform'] != 'youtube' else 'YouTube'}{who}")
    bits.append(fmt_age(lead.get("age_h")))
    if lead.get("views") is not None:
        bits.append(f"{fmt_count(lead['views'])} {'plays' if lead['platform'] == 'tiktok' else 'views'}")
    others = [p for p in c["platforms"] if p != lead["platform"]]
    extra = []
    if c["outlets"] > 1:
        extra.append(f"{c['outlets']} outlets")
    if others:
        extra.append("also on " + ", ".join("YouTube" if p == "youtube" else p.capitalize() for p in others))
    elif len(c["items"]) > 1 and c["outlets"] <= 1:
        extra.append(f"{len(c['items'])} {'videos' if lead['platform'] != 'news' else 'pieces'}")
    if c.get("search_match"):
        extra.append(f"rising search: {c['search_match']}")
    line2 = " · ".join(bits) + (f" · {'; '.join(extra)}" if extra else "")
    return [f"{n}. [{title}]({lead['url']})", f"   {line2}"]


def render_rising(related, limit=3) -> str | None:
    if not related or not related.get("rising"):
        return None
    ranked = sorted(related["rising"], key=lambda r: not r.get("on_topic"))
    parts = [f"{r['query']} ({r['value']})" for r in ranked[:limit]]
    return "Rising searches: " + " · ".join(parts)


def render_sources(status_by_topic: dict, sources: list, trends_err) -> str:
    parts = [f"Google Trends {'✓' if not trends_err else '✗ ' + trends_err}"]
    for src in sources:
        errs = [s[src]["error"] for s in status_by_topic.values() if s.get(src, {}).get("error")]
        n = sum(s.get(src, {}).get("in_window", 0) for s in status_by_topic.values())
        label = SHORT_LABELS[src]
        if errs and len(errs) == len(status_by_topic):
            parts.append(f"{label} ✗ failed ({errs[0]}), not the same as nothing found")
        elif errs:
            parts.append(f"{label} ✓ {n} in window, failed for {len(errs)} topic(s)")
        else:
            parts.append(f"{label} ✓ {n} in window")
    for src in ALL_SOURCES:
        if src not in sources:
            parts.append(f"{SHORT_LABELS[src]} off")
    return "Sources: " + " · ".join(parts)


def cost_line(client) -> str:
    live = client.live_calls
    if client.demo:
        return "demo data, 0 credits"
    cached = f", {client.cache_hits} from today's cache" if client.cache_hits else ""
    return f"{live} request{'s' if live != 1 else ''} · {client.live_credits} credits{cached}"


def header_place(cfg) -> str:
    return f"{(cfg.get('country') or 'worldwide').upper()} · {cfg.get('language') or 'any language'}"


def demo_note(client, monitors: bool = False) -> list[str]:
    if not client.demo:
        return []
    meta = load_json(DEMO_DIR / "meta.json", {})
    if monitors and meta.get("monitors"):
        m = meta["monitors"]
        return [f"> DEMO · real HasData Monitors recorded {m.get('recorded_at', '')[:10]} on the topic \"{m.get('topic', '')}\"", ""]
    return [f"> DEMO · real HasData responses recorded {meta.get('recorded_at', '')[:10]} · topics are fixed in demo mode", ""]


# --------------------------------------------------------------------------- commands

# Words that make a rising search a plain question ("what is X", "X meaning") rather than news.
GENERIC_QUERY_WORDS = set("""
what is are does do mean meaning means definition define how use used using example examples tutorial
course free best top list near login download app apps tool tools review reviews pdf
""".split())
BREAKOUT_DAYS = 30  # Google Trends rising searches compare the last 30 days with the 30 before


def topics_or_fail(cfg, given=None):
    topics = [t.strip() for t in (given or cfg.get("topics") or []) if t.strip()]
    if not topics:
        raise RadarError('Give a topic, e.g.: radar.py scan "vibe coding"  (add --save to make it the default).')
    if len(topics) > MAX_TOPICS:
        raise RadarError(f"Up to {MAX_TOPICS} topics at once (Google Trends compares at most 5).")
    return topics


def apply_overrides(cfg, args):
    """Country, language and window given on the command line win over saved settings."""
    for key in ("country", "language", "window"):
        value = getattr(args, key, None)
        if value is not None:
            cfg[key] = value.strip().lower()
    return cfg


def save_defaults(cfg, topics):
    stored = {**DEFAULT_CONFIG, **load_json(HOME / "config.json", {})}
    stored.update({k: cfg[k] for k in ("country", "language", "window")})
    stored["topics"] = topics
    save_json(HOME / "config.json", stored)


def breakout_candidates(related, topic):
    """Rising searches worth explaining: a Breakout or +100% and more, containing the topic, plus at
    least one word that names something (not "what is", "meaning", "tutorial")."""
    topic_stems = {stem(w) for w in words(topic)}
    out = []
    for r in (related or {}).get("rising") or []:
        if not r.get("on_topic"):
            continue
        big = r.get("value") == "Breakout" or (r.get("score") or 0) >= 100
        extra = [w for w in words(r["query"]) if stem(w) not in topic_stems]
        named = [w for w in extra if len(w) >= 3 and not w.isdigit()
                 and w not in GENERIC_QUERY_WORDS and w not in STOPWORDS]
        if big and named:
            out.append({"query": r["query"], "value": r["value"], "score": r.get("score") or 0,
                        "topic": topic, "named": named, "match": [w for w in extra if w not in STOPWORDS]})
    return sorted(out, key=lambda b: (b["value"] != "Breakout", -b["score"]))


def pick_breakouts(results, limit):
    """Up to `limit` breakouts, taking the strongest of each topic in turn so one topic does not
    crowd out the others."""
    queues = [breakout_candidates(r.get("related"), r["topic"]) for r in results]
    picked = []
    while len(picked) < limit and any(queues):
        for q in queues:
            if q and len(picked) < limit:
                picked.append(q.pop(0))
    return picked


def explain_breakout(client, cfg, b, results):
    """The story behind a rising search: first among the stories already found for the topic (free),
    then with one Google News search for the rising search itself (10 credits)."""
    need = {stem(w) for w in b["match"]}
    res = next(r for r in results if r["topic"] == b["topic"])
    # Every article fetched for the topic that names it, including ones whose headline skips the topic.
    named = [n for n in res.get("news_all") or []
             if n["age_h"] is not None and n["age_h"] <= BREAKOUT_DAYS * 24
             and need <= {stem(w) for w in words(n["title"])}]
    if named:
        for n in named:
            n.setdefault("score", score_item(dict(n), b["query"], {"hours": BREAKOUT_DAYS * 24}))
            n.setdefault("relevance", 1.0)
        newest = min(named, key=lambda n: n["age_h"])
        c = {"lead": newest, "items": named, "platforms": ["news"], "first_report": True,
             "outlets": len({n["outlet"] for n in named if n["outlet"]})}
        b.update(cluster=c, via="topic")
        return
    for c in res["clusters"]:
        pool = set().union(*({stem(w) for w in words(i["title"])} for i in c["items"]))
        if need <= pool and c["lead"]["relevance"] >= 0.5:
            b.update(cluster=c, via="topic")
            return
    news, err = fetch_news(client, cfg, b["query"])
    if err:
        b.update(cluster=None, error=err)
        return
    spec = {"hours": BREAKOUT_DAYS * 24}
    fresh = [n for n in news if n["age_h"] is not None and n["age_h"] <= spec["hours"]]
    for n in fresh:
        n["score"] = score_item(n, b["query"], spec)
        if not need <= {stem(w) for w in words(n["title"])}:
            n["score"] = 0
    scored = dedupe([n for n in fresh if n["score"] > 0])
    clusters = cluster(scored, b["query"]) if scored else []
    b.update(cluster=clusters[0] if clusters else None, via="search")
    if b["cluster"] is None:
        # No news: show what Google itself ranks first for the search (5 credits).
        data, err = client.scrape("serp", {"q": b["query"], "gl": cfg.get("country"), "hl": cfg.get("language")})
        top = next((r for r in (data or {}).get("organicResults") or [] if r.get("link")), None)
        if top:
            b["top_result"] = {"title": top.get("title") or top["link"], "url": top["link"],
                               "site": domain_name(top["link"])}


def fmt_rise(value) -> str:
    if value == "Breakout":
        return "Breakout: searches up more than 50x"
    return f"searches {value}"


def render_breakouts(breakouts) -> list[str]:
    if not breakouts:
        return []
    out = ["## Breaking out, and the story behind it", ""]
    ordered = sorted(breakouts, key=lambda b: (b.get("cluster") is None, b.get("top_result") is None))
    for n, b in enumerate(ordered, 1):
        out.append(f"{n}. **\"{b['query']}\"** · {fmt_rise(b['value'])}")
        c = b.get("cluster")
        if c:
            lead = display_lead(c)
            meta = [lead["outlet"] or domain_name(lead["url"]), fmt_age(lead.get("age_h"))]
            if c["outlets"] > 1:
                meta.append(f"{c['outlets']} outlets")
            elif len(c["items"]) > 1:
                meta.append(f"{len(c['items'])} pieces")
            out.append(f"   Story behind it: [{short_title(lead['title'], 100)}]({lead['url']})")
            out.append(f"   {' · '.join(meta)}")
        elif b.get("top_result"):
            t = b["top_result"]
            out.append(f"   No news story yet. Top Google result: [{short_title(t['title'], 90)}]({t['url']})")
            out.append(f"   {t['site']}")
        elif b.get("error"):
            out.append(f"   The news search failed ({b['error']}), so the story behind it is unknown.")
        else:
            out.append("   No news story and no search result explain it yet.")
    out.append("")
    return out


def topics_table(results, spec) -> list[str]:
    out = [f"## Your topics · {spec['name']}", "",
           f"| Topic | Search, {'last 48 hours' if spec['hours'] == 24 else 'last 14 days'} | vs {spec['baseline']} | News |", "|---|---|---|---|"]
    for r in results:
        cov = r["coverage"]
        news = (f"{cov['recent']}{'+' if cov['saturated'] else ''} articles, {cov['outlets']} outlets"
                if cov else "n/a")
        change = (f"{fmt_pct(r['search_change'])} {r['mark']} {r['verdict']}" if r["search_change"] is not None
                  else f"{r['mark']} {r['verdict']}")
        out.append(f"| {r['topic']} | {r['spark']} | {change} | {news} |")
    out.append("")
    return out


def strip_for_json(results):
    clean = []
    for r in results:
        r = dict(r)
        r["clusters"] = [{"score": c["score"], "platforms": c["platforms"], "outlets": c["outlets"],
                          "solid": solid(c), "lead": {k: c["lead"].get(k) for k in
                                                      ("title", "url", "platform", "outlet", "age_h", "views", "score")},
                          "also": [i["url"] for i in c["items"][1:4]]} for c in r["clusters"][:8]]
        r.pop("items", None)
        clean.append(r)
    return clean


def cmd_scan(args, client):
    cfg = apply_overrides(load_config(client.demo), args)
    topics = topics_or_fail(cfg, args.topics)
    if args.save and not client.demo:
        save_defaults(cfg, topics)
    spec = window_spec(cfg.get("window") or "week")
    sources = list(cfg.get("sources") or DEFAULT_CONFIG["sources"])
    if args.deep and "tiktok" not in sources:
        sources.append("tiktok")
    series, trends_err = fetch_timeseries(client, cfg, topics, spec["trends_date"])
    results = []
    for t in topics:
        related, _ = fetch_related(client, cfg, t)
        results.append(research_topic(client, cfg, t, spec, sources, series.get(t, []), related))
    breakouts = pick_breakouts(results, args.why)
    for b in breakouts:
        explain_breakout(client, cfg, b, results)
    explained = {i["url"] for b in breakouts if b.get("cluster") for i in b["cluster"]["items"]}
    for r in results:  # a story told in the breakout block is not repeated below
        r["clusters"] = [c for c in r["clusters"] if not any(i["url"] in explained for i in c["items"])]
    hidden = 0 if client.demo else seen_filter(results, not args.no_memory)
    if args.json:
        return {"window": spec["name"], "place": header_place(cfg), "cost": cost_line(client),
                "breakouts": [{"query": b["query"], "value": b["value"], "topic": b["topic"],
                               "story": ({k: display_lead(b["cluster"]).get(k) for k in ("title", "url", "outlet", "age_h")}
                                         | {"outlets": b["cluster"]["outlets"]}) if b.get("cluster") else None,
                               "top_result": b.get("top_result")}
                              for b in breakouts],
                "results": strip_for_json(results), "hidden_as_seen": hidden, "trends_error": trends_err}
    out = demo_note(client) + [
        f"# Trend Radar · {', '.join(topics)}",
        f"{spec['name'].capitalize()} · {header_place(cfg)} · {NOW:%b} {NOW.day}, {NOW.year} · {cost_line(client)}", ""]
    out += render_breakouts(breakouts)
    out += topics_table(results, spec)
    out.append("## Top stories")
    out.append("")
    for r in results:
        stories = [c for c in r["clusters"] if solid(c)][:STORIES_PER_TOPIC]
        out.append(f"**{r['topic']}**")
        if stories:
            for n, c in enumerate(stories, 1):
                out += render_story(n, c)
        else:
            out.append("Nothing solid this window.")
        out.append("")
    out.append("---")
    out.append(render_sources({r["topic"]: r["status"] for r in results}, sources, trends_err))
    if hidden:
        out.append(f"Skipped {hidden} stor{'y' if hidden == 1 else 'ies'} an earlier scan already showed "
                   f"(--no-memory shows them again).")
    return "\n".join(out)


def cmd_compare(args, client):
    cfg = apply_overrides(load_config(client.demo), args)
    topics = topics_or_fail(cfg, args.topics)
    if len(topics) < 2:
        raise RadarError("Compare needs at least two topics.")
    spec = window_spec("week")
    series, trends_err = fetch_timeseries(client, cfg, topics, "today 1-m")
    geo, geo_err = client.scrape("trends", trends_params(cfg, topics, data_type="geoMap", geo=False))
    rows = []
    for t in topics:
        s = series.get(t, [])
        vals = [v for v in s if v is not None]
        change, _, _ = momentum(s, 7)
        news, nerr = fetch_news(client, cfg, t)
        cov = coverage(news, spec) if not nerr else None
        rows.append({"topic": t, "avg": round(sum(vals) / len(vals), 1) if vals else None, "change": change,
                     "spark": sparkline(s[-14:]), "news": cov, "news_error": nerr, "strongest": []})
    for region in ((geo or {}).get("geoMap") or []):
        for i, v in enumerate((region.get("values") or [])[:len(rows)]):
            if v.get("extractedValue"):
                rows[i]["strongest"].append((region.get("location"), v["extractedValue"]))
    for row in rows:
        row["strongest"] = [f"{name} {share}%" for name, share in sorted(row["strongest"], key=lambda x: -x[1])[:3]]
    if args.json:
        return {"rows": rows, "trends_error": trends_err, "geo_error": geo_err, "cost": cost_line(client)}
    ranked = sorted([r for r in rows if r["avg"] is not None], key=lambda r: -r["avg"])
    out = demo_note(client) + [
        f"# Trend compare · {' vs '.join(topics)}",
        f"Last 30 days · {header_place(cfg)} · {cost_line(client)}", "",
        "| Topic | Search interest (avg, same scale) | Last 7 days vs before | Last 14 days | News this week | Strongest in |",
        "|---|---|---|---|---|---|"]
    for r in rows:
        news = "failed" if r["news_error"] else (f"{r['news']['recent']}{'+' if r['news']['saturated'] else ''}"
                                                  if r["news"] else "n/a")
        out.append(f"| {r['topic']} | {r['avg'] if r['avg'] is not None else 'n/a'} | {fmt_pct(r['change'])} | "
                   f"{r['spark']} | {news} | {', '.join(r['strongest']) or '-'} |")
    out.append("")
    if len(ranked) >= 2 and ranked[1]["avg"]:
        out.append(f"**{ranked[0]['topic']}** draws {ranked[0]['avg'] / ranked[1]['avg']:.1f}x the searches "
                   f"of {ranked[1]['topic']}.")
    moving = [r for r in rows if r["change"] is not None]
    if moving:
        best = max(moving, key=lambda r: r["change"])
        if best["change"] >= RISING_SEARCH:
            out.append(f"Rising fastest: **{best['topic']}** ({fmt_pct(best['change'])} in the last 7 days).")
        elif best["change"] < 0:
            out.append(f"None of them is growing in search; **{best['topic']}** holds up best "
                       f"({fmt_pct(best['change'])} in the last 7 days).")
        else:
            out.append(f"Best momentum: **{best['topic']}** ({fmt_pct(best['change'])} in the last 7 days).")
    out.append("")
    out.append("Strongest in = worldwide, the countries where this topic takes its biggest share "
               "of searches among the compared topics.")
    if trends_err or geo_err:
        out.append(f"Google Trends: {'timeline failed (' + trends_err + ')' if trends_err else 'timeline ✓'}, "
                   f"{'map failed (' + geo_err + ')' if geo_err else 'map ✓'}")
    return "\n".join(out)



# --------------------------------------------------------------------------- monitors

WATCH_ENDPOINTS = {
    "news": ("google_news", lambda t, c: {"q": t, "gl": c.get("country"), "hl": c.get("language")},
             [{"path": "newsResults", "list": {"keys": ["link"], "fields": ["title"]}}]),
    "youtube": ("youtube_search_api", lambda t, c: {"q": t, "gl": c.get("country"), "hl": c.get("language"),
                                                    "date": "week"},
                [{"path": "videoResults", "list": {"keys": ["videoId"], "fields": ["title"]}}]),
    "shorts": ("google_short_videos", lambda t, c: {"q": t, "gl": c.get("country"), "hl": c.get("language"),
                                                    "tbs": "qdr:w"},
               [{"path": "shortVideos", "list": {"keys": ["link"], "fields": ["title"]}}]),
}
RUNS_PER_MONTH = {"24h": 30, "7d": 4.3}


def our_monitors(client):
    data, err = client.monitors("GET", "/monitors", params={"q": MONITOR_PREFIX, "perPage": 100})
    if err:
        raise RadarError(f"Could not list monitors: {err}")
    return [m for m in (data or {}).get("data") or [] if (m.get("name") or "").startswith(MONITOR_PREFIX)]


def cmd_watch(args, client):
    cfg = load_config(client.demo)
    action = args.action
    if action == "create":
        topics = topics_or_fail(cfg, [t for t in re.split(r"[,;]", args.topics or "") if t.strip()])
        srcs = [s.strip() for s in (args.sources or "news").split(",") if s.strip()]
        bad = [s for s in srcs if s not in WATCH_ENDPOINTS]
        if bad:
            raise RadarError(f"Watch supports: {', '.join(WATCH_ENDPOINTS)}.")
        every = args.every
        per_check = len(topics) * len(srcs) * CREDITS_PER_CALL
        monthly = round(per_check * RUNS_PER_MONTH[every])
        plan = [f"Plan: {len(srcs)} monitor(s) on HasData, checked every {'day' if every == '24h' else 'week'}",
                f"Topics: {', '.join(topics)}",
                f"Sources: {', '.join(srcs)}",
                f"Cost: {per_check} credits per check, about {monthly} credits a month"
                + (" (+2 credits per change the AI filter judges)" if args.goal else ""),
                f"Delivery: {'email to ' + args.email if args.email else 'read them with trend-changes'}"]
        if every == "24h" and monthly > 600:
            plan.append("Note: that is more than half of the free plan (1,000 credits a month). "
                        "--every 7d costs about a seventh of it.")
        if client.demo or not args.yes:
            plan.append("" if client.demo else "Nothing created yet. Run again with --yes to create it.")
            if client.demo:
                plan.append("Demo mode: nothing is created.")
            return "\n".join(plan)
        made = []
        for s in srcs:
            endpoint, params, fields = WATCH_ENDPOINTS[s]
            body = {"name": f"{MONITOR_PREFIX} · {s}", "endpoint": endpoint,
                    "resources": [{"params": {k: v for k, v in params(t, cfg).items() if v}} for t in topics],
                    "fields": fields, "schedule": {"preset": every}}
            if args.email:
                body["delivery"] = {"email": {"to": [args.email]}}
            if args.goal:
                body["goal"] = args.goal
            data, err = client.monitors("POST", "/monitors", body=body)
            if err:
                raise RadarError(f"Creating the {s} monitor failed: {err}")
            made.append((data or {}).get("data", {}))
        lines = plan[:-1] + ["Created:"]
        for m in made:
            lines.append(f"- {m.get('name')} · id {m.get('id')} · next check {((m.get('schedule') or {}).get('nextRunAt') or '')[:16]}")
        lines.append("The first check runs now and becomes the baseline. New items show up from the next check on.")
        return "\n".join(lines)

    mons = our_monitors(client)
    if args.id:
        mons = [m for m in mons if m.get("id") == args.id]
    if action == "list":
        if args.json:
            return {"monitors": mons}
        if not mons:
            return "No trend-radar monitors. Create one with: radar.py watch create --every 7d --yes"
        lines = []
        for m in mons:
            topics = ", ".join((r.get("params") or {}).get("q", "?") for r in m.get("resources") or [])
            sched = (m.get("schedule") or {})
            act = m.get("activity") or {}
            lines.append(f"- **{m.get('name')}** · {m.get('status')}"
                         f"{' (' + m['pauseReason'] + ')' if m.get('pauseReason') else ''} · every {sched.get('preset') or sched.get('cron')}"
                         f" · topics: {topics} · last change {(act.get('lastChangeAt') or 'none')[:10]}"
                         f" · {act.get('creditsSpent', 0)} credits so far · id {m.get('id')}")
        return "\n".join(lines)
    if not mons:
        return "No matching trend-radar monitors."
    if action in ("delete", "run") and not args.yes:
        what = "Deletes" if action == "delete" else "Checks now (costs credits like a request)"
        return (f"{what}: " + ", ".join(f"{m.get('name')} ({m.get('id')})" for m in mons)
                + "\nRun again with --yes to confirm.")
    if client.demo:
        return "\n".join([f"Demo mode: would {action} {m.get('name')} ({m.get('id')}). Nothing is changed." for m in mons])
    done = []
    for m in mons:
        mid = m.get("id")
        if action == "delete":
            _, err = client.monitors("DELETE", f"/monitors/{mid}")
        else:
            _, err = client.monitors("POST", f"/monitors/{mid}/{'check' if action == 'run' else action}")
        done.append(f"- {m.get('name')}: {'failed, ' + err if err else action + ' ok'}")
    return "\n".join(done)


def cmd_changes(args, client):
    state_path = HOME / "state.json"
    state = {} if client.demo else load_json(state_path, {})
    mons = {m["id"]: m for m in our_monitors(client)}
    if not mons:
        return "No trend-radar monitors yet. Create one with trend-watch."
    params = {"limit": 100}
    cursor = None if (args.all or client.demo) else state.get("changes_cursor")
    if cursor:
        params["after"] = cursor
    data, err = client.monitors("GET", "/monitors/changes", params=params)
    if err:
        raise RadarError(f"Could not read the changes feed: {err}")
    results = [r for r in (data or {}).get("data") or [] if r.get("monitorId") in mons]
    next_cursor = ((data or {}).get("meta") or {}).get("nextCursor")
    if not cursor:
        ids = [r.get("id") for r in (data or {}).get("data") or [] if isinstance(r.get("id"), int)]
        next_cursor = max(ids) if ids else next_cursor
    topic_of = {}
    for m in mons.values():
        for res in m.get("resources") or []:
            topic_of[res.get("id")] = (res.get("params") or {}).get("q", "?")
    # one group per topic and source; the goal filter (HasData's AI judge) rules on a whole check, so its verdict
    # and reason belong to the group, and a group it set aside stays hidden unless --unfiltered
    label = {"google_news": "News", "youtube_search_api": "YouTube", "google_short_videos": "Short videos"}
    groups, errors = {}, []
    for r in results:
        mon = mons[r["monitorId"]]
        topic = topic_of.get(r.get("resourceId"), "?")
        if r.get("status") == "error":
            errors.append(f"{topic} · {mon.get('name')}: {(r.get('error') or {}).get('code', 'error')}")
            continue
        judge = r.get("judge") or {}
        g = groups.setdefault((topic, label.get(mon.get("endpoint"), mon.get("endpoint"))),
                              {"items": [], "kept": False, "judged": False, "reasons": []})
        if judge:
            g["judged"] = True
            g["kept"] = g["kept"] or bool(judge.get("matters"))
            if judge.get("reason") and judge["reason"] not in g["reasons"]:
                g["reasons"].append(judge["reason"])
        for lst in ((r.get("diff") or {}).get("lists") or []):
            for item in lst.get("added") or []:
                url = item.get("link") or (f"https://www.youtube.com/watch?v={item['videoId']}" if item.get("videoId") else "")
                if url and url not in {x["url"] for x in g["items"]}:
                    g["items"].append({"title": item.get("title") or url, "url": url, "when": (r.get("createdAt") or "")[:10]})
    groups = {k: v for k, v in groups.items() if v["items"]}
    if not client.demo and next_cursor and not args.peek:
        state["changes_cursor"] = next_cursor
        save_json(state_path, state)
    if args.json:
        return {"groups": [{"topic": t, "source": src, **g} for (t, src), g in groups.items()],
                "errors": errors, "cursor": next_cursor}
    out = demo_note(client, monitors=True) + [f"# What your monitors caught{' (everything recent)' if not cursor else ' since last time'}", ""]
    if not groups:
        out.append("Nothing new since the last check.")
    hidden = 0
    for topic in dict.fromkeys(t for t, _ in groups):
        out.append(f"## {topic}")
        for (t, src), g in groups.items():
            if t != topic:
                continue
            aside = g["judged"] and not g["kept"]
            out.append(f"**{src}** · {len(g['items'])} new" + (" · set aside by your goal filter" if aside else ""))
            if g["reasons"]:
                out.append(f"Filter: {g['reasons'][0]}")
            if aside and not args.unfiltered:
                hidden += len(g["items"])
                out.append("")
                continue
            for it in g["items"][:10]:
                out.append(f"- [{short_title(it['title'])}]({it['url']}) · {domain_name(it['url'])} · found {it['when']}")
            if len(g["items"]) > 10:
                out.append(f"- …and {len(g['items']) - 10} more")
            out.append("")
    if hidden:
        out.append(f"{hidden} item{'s' if hidden > 1 else ''} the goal filter set aside are not listed; --unfiltered shows them.")
    if errors:
        out.append("Checks that failed (not the same as nothing new): " + "; ".join(errors))
    out.append("Reading the feed is free; credits are spent only by the scheduled checks.")
    return "\n".join(out)


# --------------------------------------------------------------------------- main

def build_parser():
    p = argparse.ArgumentParser(prog="radar.py", description="Trend Radar on HasData APIs.")
    p.add_argument("--version", action="version", version=VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)

    def common(sp, place=True):
        sp.add_argument("--demo", action="store_true", help="use the recorded responses, no key, no credits")
        sp.add_argument("--json", action="store_true", help="machine-readable output")
        if place:
            sp.add_argument("--country", help="two-letter code, e.g. us, gb, de")
            sp.add_argument("--language", help="two-letter code, e.g. en, de")
        return sp

    s = common(sub.add_parser("scan", help="what is breaking out around your topics, and why"))
    s.add_argument("topics", nargs="*", help="1 to 5 topics; none = the saved ones")
    s.add_argument("--window", choices=["day", "week"])
    s.add_argument("--deep", action="store_true", help="also search TikTok (+10 credits per topic)")
    s.add_argument("--why", type=int, default=3, help="how many breakouts to explain (default 3)")
    s.add_argument("--save", action="store_true", help="remember these topics, country, language and window")
    s.add_argument("--no-memory", action="store_true", help="show stories an earlier scan already showed")

    s = common(sub.add_parser("compare", help="2 to 5 topics side by side"))
    s.add_argument("topics", nargs="*")

    s = common(sub.add_parser("watch", help="scheduled checks with HasData Monitors"))
    s.add_argument("action", choices=["create", "list", "run", "pause", "resume", "delete"])
    s.add_argument("--topics", help="comma list; default: the saved topics")
    s.add_argument("--every", choices=["24h", "7d"], default="7d")
    s.add_argument("--sources", help="comma list of: news, youtube, shorts (default news)")
    s.add_argument("--email", help="your own address for change emails")
    s.add_argument("--goal", help="plain-words filter, judged by HasData's AI filter (+2 credits per change)")
    s.add_argument("--id", help="only this monitor")
    s.add_argument("--yes", action="store_true", help="confirm actions that create, delete or spend")

    s = common(sub.add_parser("changes", help="what the monitors caught since last time"), place=False)
    s.add_argument("--all", action="store_true", help="ignore the saved position, show the latest 100")
    s.add_argument("--peek", action="store_true", help="do not move the saved position")
    s.add_argument("--unfiltered", action="store_true", help="also list what the goal filter set aside")
    return p


def main(argv=None) -> int:
    global NOW
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    demo = getattr(args, "demo", False)
    if demo:
        meta = load_json(DEMO_DIR / "meta.json", {})
        NOW = parse_iso(meta.get("recorded_at")) or NOW
    client = Client(demo=demo)
    try:
        if args.cmd in ("scan", "compare") and not demo:
            client.need_key()
        result = {"scan": cmd_scan, "compare": cmd_compare, "watch": cmd_watch,
                  "changes": cmd_changes}[args.cmd](args, client)
    except RadarError as e:
        print(f"trend-radar: {e}", file=sys.stderr)
        return 2
    if isinstance(result, (dict, list)):
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    else:
        print(result)
    return 0


if __name__ == "__main__":
    sys.exit(main())
