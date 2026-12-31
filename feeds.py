"""News sites to read (Hacker News, ZeroHedge, ...), the Minneapolis forecast, the Timberwolves
schedule and NBA news, cached so the app opens instantly.

Every service is free and needs no key. Nothing personal is sent: the weather request carries
only the city's fixed coordinates, and the rest are plain public feeds.

To add a site, add one line to SITES with its RSS or Atom feed.
"""

import json
import os
import time
import urllib.request
import xml.etree.ElementTree as ElementTree
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from email.utils import parsedate_to_datetime
from pathlib import Path

CACHE = Path.home() / ".local/share/today/feeds.json"
HN = "https://hacker-news.firebaseio.com/v0/"
WEATHER = ("https://api.open-meteo.com/v1/forecast?latitude=44.98&longitude=-93.27"
           "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
           "&current=temperature_2m,weather_code&temperature_unit=fahrenheit"
           "&timezone=America%2FChicago&forecast_days=3")
ESPN = "https://site.web.api.espn.com/apis/site/v2/sports/basketball/nba/"
SCHEDULE = ESPN + "teams/16/schedule"  # 16 is the Minnesota Timberwolves
NBA_NEWS = ESPN + "news?limit=25"
# news sites to read, in the order they show: key, name, and RSS/Atom feed (None = Hacker News)
SITES = [
    ("hn", "Hacker News", None),
    ("zh", "ZeroHedge", "https://cms.zerohedge.com/fullrss2.xml"),
]
FRESH = {"weather": 60 * 60, "wolves": 30 * 60, "nba": 30 * 60}
LIVE_FRESH = 5 * 60  # scores while a Wolves game is on
SITE_FRESH = 30 * 60
STORIES = 5
GAMES = 3

# WMO weather codes, as Open-Meteo reports them
KINDS = [
    ((0,), "clear"), ((1, 2), "partly cloudy"), ((3,), "cloudy"), ((45, 48), "fog"),
    ((51, 53, 55, 56, 57, 61, 63, 65, 66, 67, 80, 81, 82), "rain"),
    ((71, 73, 75, 77, 85, 86), "snow"), ((95, 96, 99), "storm"),
]
ICONS = {"clear": "☀", "partly cloudy": "⛅", "cloudy": "☁", "fog": "≋", "rain": "☂",
         "snow": "❄", "storm": "ϟ"}
PLAIN = {"clear": "o", "partly cloudy": "c", "cloudy": "C", "fog": "=", "rain": "r",
         "snow": "*", "storm": "!"}


def kind(code):
    """The word for a WMO weather code."""
    for codes, word in KINDS:
        if code in codes:
            return word
    return "cloudy"


def icon(word):
    return (PLAIN if os.environ.get("TODAY_ASCII") == "1" else ICONS).get(word, "?")


def get(url):
    call = urllib.request.Request(url, headers={"User-Agent": "start-my-day/1.0"})
    with urllib.request.urlopen(call, timeout=10) as response:
        return json.loads(response.read())


def hacker_news():
    ids = get(HN + "topstories.json")[:STORIES]
    with ThreadPoolExecutor(STORIES) as pool:
        items = list(pool.map(lambda i: get(f"{HN}item/{i}.json"), ids))
    return [parse_story(item) for item in items if item]


def parse_story(item):
    discussion = f"https://news.ycombinator.com/item?id={item['id']}"
    return {"title": item.get("title", "(untitled)"), "url": item.get("url") or discussion,
            "discussion": discussion, "points": item.get("score", 0),
            "comments": item.get("descendants", 0), "by": item.get("by", "?"),
            "time": item.get("time", 0)}


def fetch_text(url):
    call = urllib.request.Request(url, headers={"User-Agent": "start-my-day/1.0"})
    with urllib.request.urlopen(call, timeout=10) as response:
        return response.read()


def rss(url):
    return parse_feed(fetch_text(url))


ATOM = "{http://www.w3.org/2005/Atom}"
CREATOR = "{http://purl.org/dc/elements/1.1/}creator"


def when(words):
    """Seconds since 1970 from an RSS or Atom date, 0 if it cannot be read."""
    words = (words or "").strip()
    try:
        return parsedate_to_datetime(words).timestamp()
    except (TypeError, ValueError, IndexError):
        pass
    try:
        return datetime.fromisoformat(words.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0


def parse_feed(raw):
    """The newest STORIES items of an RSS or Atom feed, shaped like Hacker News stories."""
    root = ElementTree.fromstring(raw)
    stories = []
    for item in root.iter("item"):  # RSS
        stories.append(feed_story(item.findtext("title"), item.findtext("link"),
                                  item.findtext(CREATOR) or item.findtext("author"),
                                  when(item.findtext("pubDate"))))
    for entry in root.iter(ATOM + "entry"):  # Atom
        link = next((l.get("href") for l in entry.findall(ATOM + "link")
                     if l.get("rel", "alternate") == "alternate"), None)
        stories.append(feed_story(entry.findtext(ATOM + "title"), link,
                                  entry.findtext(f"{ATOM}author/{ATOM}name"),
                                  when(entry.findtext(ATOM + "published") or entry.findtext(ATOM + "updated"))))
    stories = [s for s in stories if s["url"]]
    return stories[:STORIES]


def feed_story(title, url, by, at):
    return {"title": " ".join((title or "(untitled)").split()), "url": (url or "").strip(),
            "discussion": None, "points": None, "comments": None, "by": (by or "").strip(),
            "time": at}


def wolves():
    return parse_schedule(get(SCHEDULE))


def parse_schedule(answer):
    """The Timberwolves' record, their last GAMES results (newest first) and next GAMES games."""
    team = answer.get("team") or {}
    us = team.get("id", "16")
    games = [game for game in (parse_game(event, us) for event in answer.get("events", [])) if game]
    games.sort(key=lambda g: g["when"])
    done = [g for g in games if g["state"] == "post"]
    return {"record": team.get("recordSummary", ""), "standing": team.get("standingSummary", ""),
            "last": done[-GAMES:][::-1],
            "next": [g for g in games if g["state"] != "post"][:GAMES]}


def parse_game(event, us):
    try:
        game = event["competitions"][0]
        sides = {side["id"] == us: side for side in game["competitors"]}
        mine, theirs = sides[True], sides[False]
    except (KeyError, IndexError):
        return None
    status = game.get("status", {}).get("type", {})
    state = "post" if status.get("completed") else status.get("state", "pre")
    if state == "post" and not mine.get("score"):
        state = "pre"  # postponed: no score yet

    def score(side):
        value = side.get("score")
        value = value.get("value") if isinstance(value, dict) else value
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return None
    tv = next((b.get("media", {}).get("shortName") for b in game.get("broadcasts") or []
               if b.get("media", {}).get("shortName")), "")
    link = next((l["href"] for l in event.get("links", []) if "desktop" in l.get("rel", [])
                 and l.get("href", "").startswith("http")), "")
    return {"when": when(event.get("date")), "opponent": theirs.get("team", {}).get("abbreviation", "?"),
            "opponent_name": theirs.get("team", {}).get("shortDisplayName", ""),
            "home": mine.get("homeAway") == "home", "state": state,
            "us": score(mine), "them": score(theirs), "won": bool(mine.get("winner")),
            "detail": status.get("shortDetail", ""), "tv": tv, "url": link}


def nba_news():
    return parse_nba_news(get(NBA_NEWS))


def parse_nba_news(answer):
    articles = [{"title": a.get("headline", "(untitled)"),
                 "url": a.get("links", {}).get("web", {}).get("href", ""),
                 "discussion": None, "points": None, "comments": None,
                 "by": a.get("byline", ""), "time": when(a.get("published"))}
                for a in answer.get("articles", [])]
    articles = [a for a in articles if a["url"]]
    # ESPN mixes in other sports and machine-written game previews; real NBA stories first
    stories = [a for a in articles if "/nba/story/" in a["url"]]
    rest = [a for a in articles if "/nba/" in a["url"] and a not in stories]
    return (stories + rest or articles)[:STORIES]


def game_line(game, now=None):
    """'W 113-101 @ DEN', 'LIVE 54-50 vs DEN · Q3 4:12' or 'vs DEN'."""
    where = f"{'vs' if game['home'] else '@'} {game['opponent']}"
    if game["state"] == "post":
        return f"{'W' if game['won'] else 'L'} {game['us']}-{game['them']} {where}"
    if game["state"] == "in":
        return f"LIVE {game['us'] or 0}-{game['them'] or 0} {where} · {game['detail']}"
    return where


def game_day(game, now=None):
    """'Today 3:00 PM', 'Tomorrow 7:00 PM' or 'Sat 1/2 6:00 PM', in local time."""
    if not game["when"]:
        return game["detail"]
    at, today = datetime.fromtimestamp(game["when"]), datetime.fromtimestamp(now or time.time()).date()
    hour = f"{at:%-I:%M %p}"
    days = (at.date() - today).days
    if days == 0:
        return f"Today {hour}"
    if days == 1:
        return f"Tomorrow {hour}"
    if game["state"] == "post":
        return f"{at:%a} {at.month}/{at.day}"
    return f"{at:%a} {at.month}/{at.day} {hour}"


def live(data):
    """True while a Wolves game is being played."""
    games = ((data.get("wolves") or {}).get("data") or {}).get("next") or []
    return any(g["state"] == "in" for g in games)


def fetchers_now():
    """Every feed, looked up when called so tests can swap a fetcher out."""
    found = {"weather": weather, "wolves": wolves, "nba": nba_news}
    for key, _, url in SITES:
        found[key] = hacker_news if url is None else (lambda url=url: rss(url))
    return found


def weather():
    return parse_weather(get(WEATHER))


def parse_weather(answer):
    daily = answer["daily"]
    days = [{"date": day, "kind": kind(code), "high": round(high), "low": round(low),
             "rain": rain or 0}
            for day, code, high, low, rain in zip(
                daily["time"], daily["weather_code"], daily["temperature_2m_max"],
                daily["temperature_2m_min"], daily["precipitation_probability_max"])]
    current = answer.get("current") or {}
    return {"days": days, "now": {"temp": round(current.get("temperature_2m", days[0]["high"])),
                                  "kind": kind(current.get("weather_code", -1))}}


def load():
    try:
        return json.loads(CACHE.read_text())
    except (OSError, ValueError):
        return {}


def save(data):
    CACHE.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = CACHE.with_name(f"{CACHE.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data))
    temp.chmod(0o600)
    os.replace(temp, CACHE)


def refresh(force=False, fetchers=None, only=None):
    """Fetch what is stale (or everything if forced); only= limits it to some feeds. On failure
    the old copy stays, marked with the error, so the screen can say "offline · from 08:12"."""
    fetchers = fetchers or fetchers_now()
    if only:
        fetchers = {name: fetch for name, fetch in fetchers.items() if name in only}
    data, now = load(), time.time()
    stale = []
    for name, fetch in fetchers.items():
        part = data.get(name) or {}
        fresh = LIVE_FRESH if name == "wolves" and live(data) else FRESH.get(name, SITE_FRESH)
        if force or now - part.get("at", 0) >= fresh:
            stale.append((name, fetch, part))

    def fetch_one(job):
        name, fetch, part = job
        try:
            return name, {"at": now, "data": fetch(), "error": None}
        except Exception as error:
            return name, {**part, "error": str(error)[:120] or "failed"}
    if stale:
        with ThreadPoolExecutor(len(stale)) as pool:
            data.update(pool.map(fetch_one, stale))
    save(data)
    return data


def age(seconds):
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 48 * 60:
        return f"{minutes // 60}h"
    return f"{minutes // 1440}d"
