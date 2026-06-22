"""
LyricVibe Ground Truth Lyrics Fetcher
Fetches lyrics from Genius API for test corpus tracks.
Stores as JSON ground truth for ASR WER evaluation.
"""

import json
import os
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

load_dotenv()

GROUND_TRUTH_DIR = Path(__file__).parent.parent / "test_data" / "ground_truth"
GENIUS_TOKEN = os.getenv("GENIUS_CLIENT_ACCESS_TOKEN")


def _api_get(url: str) -> tuple[dict, float]:
    start = time.time()
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {GENIUS_TOKEN}"})
    with urllib.request.urlopen(req) as resp:
        data = json.loads(resp.read())
    elapsed = time.time() - start
    return data, elapsed


def _fetch_lyrics_html(song_path: str) -> tuple[Optional[str], float]:
    url = f"https://genius.com{song_path}"
    req = urllib.request.Request(url)
    req.add_header("User-Agent", "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36")
    req.add_header("Accept", "text/html")
    start = time.time()
    try:
        with urllib.request.urlopen(req) as resp:
            html = resp.read().decode()
        fetch_time = time.time() - start
    except Exception:
        return None, time.time() - start

    parse_start = time.time()
    containers = re.findall(r'<div[^>]*data-lyrics-container="true"[^>]*>(.*?)</div>', html, re.DOTALL)
    if not containers:
        return None, fetch_time + (time.time() - parse_start)
    raw = "\n".join(containers)
    clean = re.sub(r"<[^>]+>", "", raw)
    clean = re.sub(r"\n{3,}", "\n\n", clean).strip()
    clean = clean.replace("&#x27;", "'").replace("&amp;", "&").replace("&quot;", '"')
    clean = re.sub(r"^\d+ Contributors.*?Lyrics\n?", "", clean, flags=re.DOTALL)
    clean = clean.strip()
    parse_time = time.time() - parse_start
    return clean, fetch_time + parse_time


def search_song(artist: str, title: str) -> tuple[Optional[dict], float]:
    start = time.time()
    query = f"{artist} {title}"
    url = f"https://api.genius.com/search?q={urllib.parse.quote(query)}"
    data, api_time = _api_get(url)
    hits = data["response"]["hits"]
    if not hits:
        return None, api_time
    for h in hits:
        r = h["result"]
        ha = r["primary_artist"]["name"].lower()
        if artist.lower().split()[0].lower() in ha or ha in artist.lower():
            return r, api_time
    return hits[0]["result"], api_time


def fetch_and_save(artist: str, title: str, filename: str) -> tuple[Optional[dict], dict]:
    GROUND_TRUTH_DIR.mkdir(exist_ok=True)
    out_path = GROUND_TRUTH_DIR / f"{filename}.json"
    telemetry = {}

    if out_path.exists():
        load_start = time.time()
        with open(out_path) as f:
            record = json.load(f)
        telemetry["action"] = "cache_hit"
        telemetry["load_time_s"] = round(time.time() - load_start, 3)
        telemetry["total_time_s"] = round(time.time() - load_start, 3)
        return record, telemetry

    song, search_time = search_song(artist, title)
    telemetry["search_time_s"] = round(search_time, 3)
    if not song:
        telemetry["action"] = "search_failed"
        return None, telemetry

    lyrics, scrape_time = _fetch_lyrics_html(song["path"])
    telemetry["scrape_time_s"] = round(scrape_time, 3)
    if not lyrics:
        telemetry["action"] = "scrape_failed"
        return None, telemetry

    record = {
        "artist": artist,
        "title": title,
        "genius_id": song["id"],
        "genius_title": song["title"],
        "genius_path": song["path"],
        "lyrics": lyrics,
        "char_count": len(lyrics),
        "line_count": lyrics.count("\n") + 1,
        "telemetry": telemetry,
    }

    write_start = time.time()
    with open(out_path, "w") as f:
        json.dump(record, f, indent=2, ensure_ascii=False)
    telemetry["write_time_s"] = round(time.time() - write_start, 3)
    telemetry["action"] = "fetched"
    telemetry["total_time_s"] = round(search_time + scrape_time + telemetry["write_time_s"], 3)

    return record, telemetry


if __name__ == "__main__":
    tracks = [
        ("DaBaby", "Pop That Thang", "dababy_pop_that_thang"),
        ("Warren G", "Regulate", "warren_g_regulate"),
        ("Manish Vyas", "Shiva Shakti", "manish_vyas_shiva_shakti"),
    ]

    for artist, title, filename in tracks:
        print(f"Fetching {artist} — {title}...", end=" ")
        result, telemetry = fetch_and_save(artist, title, filename)
        if result:
            print(f"OK ({result['char_count']} chars, {result['line_count']} lines)")
            print(f"  telemetry: {json.dumps(telemetry, indent=4)}")
        else:
            print(f"FAILED — telemetry: {json.dumps(telemetry)}")
