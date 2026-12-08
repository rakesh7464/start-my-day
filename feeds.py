"""Hacker News top stories and the Minneapolis forecast, cached so the app opens instantly.

Both services are free and need no key. Nothing personal is sent: the weather request
carries only the city's fixed coordinates.
"""

import json
import os
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CACHE = Path.home() / ".local/share/today/feeds.json"
HN = "https://hacker-news.firebaseio.com/v0/"
WEATHER = ("https://api.open-meteo.com/v1/forecast?latitude=44.98&longitude=-93.27"
           "&daily=weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
           "&current=temperature_2m,weather_code&temperature_unit=fahrenheit"
           "&timezone=America%2FChicago&forecast_days=3")
FRESH = {"hn": 30 * 60, "weather": 60 * 60}
STORIES = 5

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


def refresh(force=False, fetchers=None):
    """Fetch what is stale (or everything if forced). On failure the old copy stays,
    marked with the error, so the screen can say "offline · from 08:12"."""
    fetchers = fetchers or {"hn": hacker_news, "weather": weather}
    data, now = load(), time.time()
    for name, fetch in fetchers.items():
        part = data.get(name) or {}
        if not force and now - part.get("at", 0) < FRESH[name]:
            continue
        try:
            data[name] = {"at": now, "data": fetch(), "error": None}
        except Exception as error:
            data[name] = {**part, "error": str(error)[:120] or "failed"}
    save(data)
    return data


def age(seconds):
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"{minutes}m"
    if minutes < 48 * 60:
        return f"{minutes // 60}h"
    return f"{minutes // 1440}d"
