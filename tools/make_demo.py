"""Build skills/trend-radar/demo/ from a real recording.

1. Run the commands live with TREND_RADAR_HOME pointing at an empty folder, e.g.
       TREND_RADAR_HOME=/tmp/rec python skills/trend-radar/scripts/radar.py scan "a" "b" "c" --save
       TREND_RADAR_HOME=/tmp/rec python skills/trend-radar/scripts/radar.py scan "a"
       TREND_RADAR_HOME=/tmp/rec python skills/trend-radar/scripts/radar.py compare
   Every response lands in /tmp/rec/cache/<date>/.
2. python tools/make_demo.py /tmp/rec [--monitors]
   --monitors also records the trend-radar monitors list and changes feed (needs HASDATA_API_KEY).

Only the fields the engine reads are kept: no author names, avatars, thumbnails, video file URLs or
delivery settings.
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENGINE = ROOT / "skills" / "trend-radar" / "scripts"
DEMO = ROOT / "skills" / "trend-radar" / "demo"
sys.path.insert(0, str(ENGINE))
import radar  # noqa: E402


def pick(d, keys):
    return {k: d[k] for k in keys if k in d and d[k] is not None}


def trim(path: str, data: dict) -> dict:
    if path == radar.ENDPOINTS["trends"]:
        return {k: v for k, v in data.items() if k != "requestMetadata"}
    if path == radar.ENDPOINTS["news"]:
        return {"newsResults": [dict(pick(r, ["position", "title", "link", "date"]),
                                     source={"name": (r.get("source") or {}).get("name")})
                                for r in data.get("newsResults") or []]}
    if path == radar.ENDPOINTS["shorts"]:
        return {"shortVideos": [pick(r, ["position", "title", "source", "link", "videoId", "profileName", "duration"])
                                for r in data.get("shortVideos") or []]}
    if path == radar.ENDPOINTS["youtube"]:
        return {"videoResults": [dict(pick(r, ["videoId", "title", "link", "views", "publishedDate", "length"]),
                                      channel={"name": (r.get("channel") or {}).get("name")})
                                 for r in data.get("videoResults") or []],
                "shortsResults": [{"shorts": [pick(s, ["title", "link", "videoId", "views", "viewsOriginal"])
                                              for s in shelf.get("shorts") or []]}
                                  for shelf in data.get("shortsResults") or []]}
    if path == radar.ENDPOINTS["serp"]:
        return {"organicResults": [pick(r, ["position", "title", "link", "source"])
                                   for r in (data.get("organicResults") or [])[:5]]}
    if path == radar.ENDPOINTS["tiktok"]:
        return {"videos": [dict(pick(r, ["id", "description", "createTime", "url", "plays", "likes", "comments",
                                         "shares"]),
                                author={"username": (r.get("author") or {}).get("username")})
                           for r in data.get("videos") or []]}
    raise ValueError(path)


def trim_monitors(data: dict) -> dict:
    keep = []
    for m in data.get("data") or []:
        keep.append({"id": m.get("id"), "name": m.get("name"), "endpoint": m.get("endpoint"),
                     "resources": [pick(r, ["id", "params"]) for r in m.get("resources") or []],
                     "schedule": pick(m.get("schedule") or {}, ["preset", "cron", "nextRunAt"]),
                     "status": m.get("status"), "pauseReason": m.get("pauseReason"),
                     "activity": m.get("activity")})
    return {"data": keep}


def trim_changes(data: dict) -> dict:
    keep = []
    for r in data.get("data") or []:
        diff = r.get("diff") or {}
        keep.append({"id": r.get("id"), "monitorId": r.get("monitorId"), "resourceId": r.get("resourceId"),
                     "status": r.get("status"), "error": r.get("error"), "judge": r.get("judge"),
                     "createdAt": r.get("createdAt"),
                     "diff": {"kind": diff.get("kind"),
                              "lists": [pick(x, ["path", "keys", "added", "removed"]) for x in diff.get("lists") or []]}})
    return {"data": keep, "meta": data.get("meta")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("home", help="the TREND_RADAR_HOME used for the recording")
    ap.add_argument("--monitors", action="store_true")
    args = ap.parse_args()
    home = Path(args.home)
    days = sorted((home / "cache").iterdir())
    if not days:
        sys.exit("nothing recorded")
    day = days[-1]
    by_file = {}
    for path in radar.ENDPOINTS.values():
        by_file[path.strip("/").replace("/", "-")] = path
    (DEMO / "responses").mkdir(parents=True, exist_ok=True)
    for old in (DEMO / "responses").glob("*.json"):
        old.unlink()
    n = 0
    for f in sorted(day.glob("*.json")):
        path = by_file[f.name.split("__")[0]]
        data = json.loads(f.read_text(encoding="utf-8"))
        (DEMO / "responses" / f.name).write_text(json.dumps(trim(path, data), ensure_ascii=False, indent=1),
                                                 encoding="utf-8")
        n += 1
    if args.monitors:
        key = os.environ["HASDATA_API_KEY"]
        for path, params, fn in (("/monitors", {"q": radar.MONITOR_PREFIX, "perPage": 100}, trim_monitors),
                                 ("/monitors/changes", {"limit": 100}, trim_changes)):
            url = radar.API + path + "?" + urllib.parse.urlencode(params)
            req = urllib.request.Request(url, headers={"x-api-key": key})
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read())
            out = DEMO / "responses" / radar.sig_file(radar.signature(path, params))
            out.write_text(json.dumps(fn(data), ensure_ascii=False, indent=1), encoding="utf-8")
            n += 1
    cfg = json.loads((home / "config.json").read_text(encoding="utf-8"))
    recorded_at = max(f.stat().st_mtime for f in day.glob("*.json"))
    from datetime import datetime, timezone
    meta = {"recorded_at": datetime.fromtimestamp(recorded_at, timezone.utc).isoformat(timespec="seconds"),
            "config": {k: cfg[k] for k in ("topics", "country", "language", "window", "sources")},
            "note": "Real HasData API responses, trimmed to the fields the engine reads."}
    (DEMO / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"demo: {n} responses from {day.name}")


if __name__ == "__main__":
    main()
