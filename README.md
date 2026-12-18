# MoonRelease

Automated YouTube-to-Telegram release notifier powered by Python, YouTube RSS feeds, and a daily GitHub Actions workflow — completely free to operate.

[![Release Bot](https://github.com/ggauravky/MoonRelease-Bot/actions/workflows/release-bot.yml/badge.svg)](https://github.com/ggauravky/MoonRelease-Bot/actions/workflows/release-bot.yml)
[![CI Tests](https://github.com/ggauravky/MoonRelease-Bot/actions/workflows/ci.yml/badge.svg)](https://github.com/ggauravky/MoonRelease-Bot/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
[![Telegram Channel](https://img.shields.io/badge/Telegram-MoonReleaseUpdates-26A5E4?logo=telegram&logoColor=white)](https://t.me/MoonReleaseUpdates)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

> **Live Demo — Telegram Channel:** https://t.me/MoonReleaseUpdates
>
> Reviewers and recruiters can join this channel to see actual automated YouTube notifications generated and delivered by MoonRelease.

---

## Overview & Problem Statement

Keeping community channels updated whenever new YouTube videos go live is tedious when done manually, while dedicated servers, paid automation platforms (Zapier/Make), and quota-restricted YouTube Data API integrations add unnecessary cost and maintenance overhead.

**MoonRelease** solves this with a zero-cost, serverless pipeline: it polls public YouTube Atom RSS feeds once daily via GitHub Actions, detects new uploads against a Git-tracked JSON state file, and posts formatted release cards (with thumbnails and an inline **Watch on YouTube** button) to Telegram.

---

## Main Features & Technology Stack

- **Zero-Cost Serverless Execution:** Runs on GitHub Actions standard Ubuntu runners with no external database, hosting server, or paid API.
- **Safe First-Run Onboarding:** Automatically records existing uploads silently on initialization (`--run` on an uninitialized channel or `--init`) so Telegram is never flooded with old videos.
- **Duplicate Prevention:** Saves each video ID atomically (`os.replace`) only after Telegram confirms delivery (`ok: true`).
- **Rich Alerts with Fallback:** Sends HTML-escaped notifications with video thumbnails (`sendPhoto`) and falls back automatically to `sendMessage` if thumbnail delivery fails.
- **Multi-Upload & Multi-Channel Ready:** Processes multiple new uploads in chronological order and supports comma-separated `YOUTUBE_CHANNEL_ID` values.
- **Studio-Friendly CLI & Manual Runs:** Includes `--run`, `--init`, `--dry-run`, `--test`, `--preview-latest`, and `--demo-latest` modes locally and via `workflow_dispatch`.

| Layer | Technology | Role |
| --- | --- | --- |
| Runtime | Python 3.12 | CLI orchestration, validation, retries, and logging |
| Feed Parser | YouTube Atom RSS + `defusedxml` | Unauthenticated feed retrieval and safe XML parsing |
| Messaging | Telegram Bot API + `requests` | Thumbnail/text alerts and inline URL buttons |
| Scheduler | GitHub Actions (`cron` + `workflow_dispatch`) | Daily scheduled execution at 9:07 AM IST and manual triggers |
| State & History | JSON + Markdown (`data/`) | Persistent processed IDs and human-readable release log |
| Tests | `pytest` + `unittest.mock` | Offline unit and CLI workflow verification |

---

## Workflow Architecture

```mermaid
flowchart LR
    YT["YouTube RSS Feed<br/>(feeds/videos.xml)"] -->|"Fetch & Parse XML"| GHA["GitHub Actions Runner<br/>(Daily 9:07 AM IST / Manual)"]
    Secrets["GitHub Secrets<br/>(Token, Chat ID, Channel ID)"] --> GHA
    State["data/posted_videos.json"] <-->|"Load & Atomic Save"| GHA
    GHA -->|"Unseen Video(s)"| TG["Telegram Bot API<br/>(sendPhoto / sendMessage fallback)"]
    TG -->|"Alert + Watch Button"| Channel["Telegram Channel<br/>(@MoonReleaseUpdates)"]
    GHA -->|"Commit [skip ci] if changed"| Repo["GitHub Repository"]
```

### Example Telegram Notification

```text
[ Video Thumbnail ]

🎬 New Release Alert!

🎥 Title: Building Serverless Automations with Python

👤 Channel: The Moon Devs

📅 Published: 2026-12-17 16:00 UTC

[ Watch on YouTube ]
```

> See live delivered alerts in [@MoonReleaseUpdates](https://t.me/MoonReleaseUpdates) or browse recorded runs in [data/release_history.md](data/release_history.md).

---

## Daily Schedule & Duplicate Prevention

- **Schedule:** [.github/workflows/release-bot.yml](.github/workflows/release-bot.yml) runs automatically **once daily at 9:07 AM IST** (`37 3 * * *` UTC, scheduled off the `:00`/`:30` boundary to reduce GitHub Actions queue delays) and supports manual runs at any time via `workflow_dispatch`.
- **Duplicate Prevention:**
  1. [state.py](src/state.py) loads [data/posted_videos.json](data/posted_videos.json) and validates its schema before fetching feeds.
  2. Uninitialized channels record existing RSS entries silently (`status: "initialized"`) without sending Telegram messages.
  3. On subsequent runs, unseen videos are delivered chronologically and each ID is persisted immediately after Telegram confirms delivery, alongside an entry in [data/release_history.md](data/release_history.md).
  4. When state changes, the workflow commits back using `[skip ci]` with no `on: push` trigger to prevent execution loops.

---

## Local Installation & Configuration

### 1. Clone and Install

```bash
git clone https://github.com/ggauravky/MoonRelease-Bot.git
cd MoonRelease-Bot

python -m venv .venv
# Linux / macOS: source .venv/bin/activate
# Windows PowerShell: .\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

### 2. Configure `.env`

Copy `.env.example` to `.env` (gitignored; never commit `.env`):

```bash
cp .env.example .env
```

| Variable | Required | Description |
| --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes | Bot token from `@BotFather` |
| `TELEGRAM_CHAT_ID` | Yes | Public `@channel_username` or private `-100...` channel ID (bot must be an admin with **Post Messages**) |
| `YOUTUBE_CHANNEL_ID` | Yes | Canonical YouTube channel ID (`UC...`), comma-separated for multiple channels |
| `BRAND_NAME`, `NOTIFICATION_HEADER`, `WATCH_BUTTON_TEXT`, `INCLUDE_THUMBNAIL`, `MESSAGE_TEMPLATE`, `REQUEST_TIMEOUT_SECONDS`, `LOG_LEVEL` | No | Optional branding, template formatting, HTTP timeout (`15`s), and logging settings |

### 3. CLI Commands

| Command | Action |
| --- | --- |
| `python -m src.main` | Run normal monitoring (`--run`) |
| `python -m src.main --init` | Initialize persistent state silently without sending alerts |
| `python -m src.main --dry-run` | Preview pending alerts or initialization without sending or writing state |
| `python -m src.main --test` | Send a clearly labelled test message to Telegram |
| `python -m src.main --preview-latest` | Print metadata and formatted preview for the latest RSS video |
| `python -m src.main --demo-latest` | Intentionally send the latest video alert for demonstration |

---

## GitHub Actions & Secrets Setup

1. Open **Settings → Secrets and variables → Actions → Secrets** and add:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `YOUTUBE_CHANNEL_ID`
2. Under **Settings → Actions → General → Workflow permissions**, enable **Read and write permissions**.
3. Open **Actions → MoonRelease YouTube to Telegram Bot → Run workflow** to run `test`, `init`, `demo-latest`, or `run` manually before the daily **9:07 AM IST** (`37 3 * * *` UTC) run.

---

## Testing

All external network calls (YouTube RSS and Telegram Bot API) are mocked so tests run offline without credentials — both locally and automatically in [.github/workflows/ci.yml](.github/workflows/ci.yml) on every code push or pull request:

```bash
python -m pytest -v
```

**Latest Verified Result:** **34 passed** covering configuration validation, placeholder detection, Atom RSS parsing, XXE protection, retry/backoff handling, HTML escaping, thumbnail-to-text fallback, duplicate prevention, partial delivery recovery, state corruption checks, and bot token redaction.

---

## Security Practices, Limitations & Future Improvements

### Security Practices
- **Log & Error Redaction:** `RedactingFormatter` and `sanitize_secrets()` in [src/config.py](src/config.py) strip bot tokens from logs and wrapped HTTP exceptions before output.
- **Safe XML Parsing:** Uses `defusedxml` to prevent XML entity expansion / XXE attacks when parsing external RSS feeds.
- **Credential Hygiene:** `.env` and local secret files are excluded via [.gitignore](.gitignore), while production credentials are injected only from GitHub Secrets.

### Limitations
- **Daily Polling Window & RSS Feed Depth:** Because MoonRelease checks for new uploads **once daily at 9:07 AM IST**, older uploads may be missed if a channel publishes more videos between daily runs than the YouTube RSS feed retains (typically the latest ~15 entries).
- **At-Least-Once Delivery:** State is persisted after Telegram accepts a message; if the runner crashes or fails `git push` before saving `data/posted_videos.json`, a notification could repeat on the next run.
- **GitHub Actions Schedule Caveats:** Scheduled runs (`37 3 * * *` UTC) may still experience occasional queue delays, and GitHub disables scheduled workflows on public repositories after 60 days of commit inactivity.
- **YouTube Shorts:** Public channel RSS feeds include YouTube Shorts alongside standard long-form videos.

### Future Improvements
- Optional `#Shorts` or title keyword filtering.
- Per-channel Telegram forum topic routing (`message_thread_id`).
- Automated health alerts after consecutive RSS fetch failures.

---

## AI Development Tools Used

- **Antigravity AI Coding Assistant (Google Gemini):** Used during development for modular architecture design, Python implementation, mocked `pytest` test authoring, GitHub Actions workflow refinement, and documentation drafting. All code, tests, and workflow files were verified locally prior to deployment.
