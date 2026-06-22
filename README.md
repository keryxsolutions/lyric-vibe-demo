# 🎧 LyricVibe

**LyricVibe reads a DJ's library, analyzes every track's lyrics, and tags each one with event-safe "vibe" labels — so a DJ can build a set that fits the room (a wedding, a corporate event, a kids' party, a late-night club) without surprises.**

Built for [Musicathon](https://musicathon.dev).

---

## The problem

DJs prep for specific rooms. A wedding needs clean, singable, romantic peaks; a corporate gig needs safe, upbeat background; a kids' event can't tolerate a single explicit bar. Today most DJs do this by ear, track by track — slow, error-prone, and one missed explicit lyric from a disaster.

## What LyricVibe does

Drop in a folder of tracks. LyricVibe classifies each one along two axes and **writes the tags straight back into the files' metadata** — so they're visible in any library tool that reads file tags.

- **Explicitness level** — Clean / Mild / Moderate / Explicit
- **10 positive-polarity vibes** — each one means *"this track FITS X":*

  | | | | |
  |---|---|---|---|
  | Ultraclean | Kids Event | Radio | Corporate |
  | Wedding | Faith Neutral | Uplifting | Romantic |
  | Heartbreak | Late Night | | |

> "Positive polarity" is deliberate: every vibe describes a room the track is right *for*, not a mood it *has*. That makes the tags directly actionable for set-building rather than just descriptive.

## How it works

```
DJ library (local) ──track IDs──▶ Cloud proxy ──▶ Musixmatch (lyrics + analysis)
       ▲                              │
       │                              ▼
  write tags back ◀── Classifier (deterministic, no LLM)
```

- **Local-first.** Audio files and the library never leave the machine — only track identifiers go to the cloud.
- **Token-gated cloud proxy.** The Musixmatch API key lives only on the server. The desktop app authenticates with a shared secret, so the key never ships in source.
- **Deterministic classifier.** No LLM in the hot path — vibes are derived from Musixmatch's structured lyric analysis, so classification is fast, reproducible, and explainable (every tag comes with its reasons).

## Try it

### Option A — Download the Mac app (easiest)

1. Grab **`LyricVibe.dmg`** from the [latest release](https://github.com/keryxsolutions/lyric-vibe-demo/releases/latest).
2. Open it and drag **LyricVibe.app** into **Applications**.
3. macOS may flag the ad-hoc-signed build as *"damaged"* (Sequoia Gatekeeper). Clear it once:
   ```bash
   xattr -cr /Applications/LyricVibe.app
   ```
4. Launch and drop in a folder of tracks.

> Apple Silicon build. The app ships pre-configured against the live cloud, so it classifies out of the box — no setup.

### Option B — From source (for review)

Source is included for review. Running it yourself requires the cloud token (not distributed), so the DMG above is the intended way to try it:

```bash
pip install -r requirements-cloud.txt
cp .env.example .env   # then fill LYRICVIBE_CLOUD_URL + LYRICVIBE_API_TOKEN
python src/local_app.py
```

## Tech stack

Python · pywebview (desktop) · FastAPI (local + cloud) · SQLite · PyInstaller (macOS `.app`/`.dmg`) · Musixmatch (lyrics + analysis, via proxy)

## Repo layout

```
src/          # local app, cloud proxy, classifier, metadata writeback, DBs
prototypes/   # the UI (single-file HTML/CSS/JS)
packaging/    # PyInstaller spec + macOS build script
tests/        # ~50 tests (classifier, UI contracts, metadata roundtrip, endpoints)
assets/       # icons + logo
```

## Status

Hackathon prototype (Musicathon). Published for judging and review; not licensed for external use.
