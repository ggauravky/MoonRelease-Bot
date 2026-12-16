# MoonRelease — Automated YouTube to Telegram Release Bot

**MoonRelease** is a lightweight, zero-cost, serverless automation that monitors one or more YouTube channels via public Atom RSS feeds and publishes rich release alerts directly to a Telegram channel using GitHub Actions.

Built for **The Moon Devs** (Software Developer Intern – AI-First Development technical assignment), the project prioritizes operational reliability, clean modular Python code, strict credential safety, and effortless setup for non-technical studio teams.

---

## Problem Statement

When a creative or developer studio publishes new YouTube videos, manually announcing every release across community channels (like Telegram) is repetitive, slow, and easy to forget. On the other hand, relying on paid SaaS automation tools (Zapier/Make), the quota-limited YouTube Data API, or a 24/7 cloud server introduces unnecessary cost, API key rotation overhead, and infrastructure maintenance.

## Proposed Solution

MoonRelease eliminates servers and paid APIs by combining:

1. **YouTube's public Atom RSS feed** (`https://www.youtube.com/feeds/videos.xml?channel_id=...`) — free, fast, and requires no YouTube API key.
2. **GitHub Actions scheduled workflows** (`*/10 * * * *`) — runs every 10 minutes on free standard Ubuntu runners for public repositories.
3. **JSON persistent state committed back to Git** (`data/posted_videos.json`) — tracks processed video IDs across runs without an external database.
4. **Telegram Bot API** — delivers thumbnail-rich HTML release cards with an inline **"Watch on YouTube"** button, falling back cleanly to text messages if thumbnail delivery fails.

---

## Main Features

- **Zero-Cost Serverless Operation**: Runs completely within GitHub Actions free tier for public repositories with no database or paid APIs.
- **Safe First-Run Initialization**: Automatically records existing channel uploads on the first run (or via `--init`) without flooding your Telegram channel with old videos.
- **Multi-Upload & Multi-Channel Support**: Handles multiple uploads between 10-minute runs in chronological order and supports monitoring multiple comma-separated `YOUTUBE_CHANNEL_ID` values.
- **Duplicate Prevention & Incremental Persistence**: Saves each video ID to `data/posted_videos.json` immediately after Telegram confirms delivery (`ok: true`) using atomic file writes (`os.replace`).
- **Rich Telegram Cards with Fallback**: Sends video thumbnails with HTML-escaped metadata and a **"Watch on YouTube"** inline button, automatically falling back to text delivery if `sendPhoto` fails.
- **Resilient Networking & Security**: Explicit HTTP timeouts, exponential backoff retries on transient errors (`429`, `5xx`, timeouts), `defusedxml` protection against XML entity attacks, and automatic secret masking so `TELEGRAM_BOT_TOKEN` never leaks into logs.
- **Studio-Friendly CLI & Manual GitHub Triggers**: Dedicated modes (`--run`, `--dry-run`, `--test`, `--preview-latest`, `--demo-latest`, `--init`) usable both locally and via GitHub Actions `workflow_dispatch`.
- **Execution Summaries & Release History**: Generates GitHub Actions job summaries (`$GITHUB_STEP_SUMMARY`) and maintains a human-readable log in [data/release_history.md](data/release_history.md).

---

## Technology Stack

| Component | Technology | Purpose |
| --- | --- | --- |
| Language | Python 3.12 | Core automation, CLI, logging, and orchestration |
| Feed Source | YouTube Atom RSS + `defusedxml` | Unauthenticated feed retrieval & safe XML parsing |
| Messaging | Telegram Bot API + `requests` | Photo/text release alerts & inline URL buttons |
| Scheduler | GitHub Actions (`cron` & `workflow_dispatch`) | Serverless execution every 10 minutes |
| State Store | JSON (`data/posted_videos.json`) | Persistent processed video ID tracking |
| Local Config | `python-dotenv` (`.env`) | Local environment variable loading |
| Testing | `pytest` + `unittest.mock` | Automated offline unit & CLI workflow tests |

---

## Architecture

```mermaid
flowchart LR
    YT["YouTube Channel(s)<br/>Atom RSS Feed"] -->|"GET feeds/videos.xml"| GHA["GitHub Actions Runner<br/>(Every 10 min / Manual)"]
    Secrets["GitHub Secrets & Vars<br/>(Token, Chat ID, Channel ID)"] --> GHA
    GHA -->|"Parse & Validate"| Py["MoonRelease Python CLI<br/>(src/main.py)"]
    State["Persistent State<br/>(data/posted_videos.json)"] <-->|"Load & Atomic Save"| Py
    Py -->|"New Video? (Chronological)"| TG["Telegram Bot API<br/>(sendPhoto / sendMessage fallback)"]
    TG -->|"Formatted Alert + Watch Button"| Channel["Telegram Channel"]
    Py -->|"Confirmed Delivery"| History["Release History<br/>(data/release_history.md)"]
    Py -->|"Commit [skip ci] if changed"| Repo["GitHub Repository"]
```

---

## Project Structure

```text
MoonRelease/
├── src/
│   ├── __init__.py          # Package metadata
│   ├── config.py            # Env loading, validation, and secret redaction
│   ├── youtube.py           # YouTube RSS fetching, retries, and safe XML parsing
│   ├── telegram.py          # Telegram API client, HTML escaping, thumbnail fallback
│   ├── state.py             # JSON state validation, atomic writes, release history
│   └── main.py              # CLI modes, orchestration, and GitHub step summary
├── tests/
│   ├── test_config.py       # Configuration & validation tests
│   ├── test_youtube.py      # RSS parsing, XXE guard, and retry tests
│   ├── test_telegram.py     # Formatting, fallback, retry, and redaction tests
│   ├── test_state.py        # State persistence, validation, and dedupe tests
│   └── test_main.py         # End-to-end CLI mode and partial-failure tests
├── data/
│   ├── posted_videos.json   # Persistent processed video IDs and initialization state
│   └── release_history.md   # Human-readable log of delivered alerts
├── .github/
│   └── workflows/
│       └── release-bot.yml  # Scheduled (10m) & manual GitHub Actions workflow
├── .env.example             # Template for local environment variables
├── .gitignore               # Excludes .env, virtualenvs, caches, and temp files
├── requirements.txt         # Runtime and test dependencies
├── LICENSE                  # MIT License
└── README.md                # Project documentation
```

---

## Local Installation & Setup

### 1. Clone and Install Dependencies

```bash
git clone <your-repository-url>
cd MoonRelease

python -m venv .venv
# Linux / macOS:
source .venv/bin/activate
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1

pip install -r requirements.txt
```

### 2. Configure Environment Variables

Copy `.env.example` to `.env` (never commit `.env` to Git):

```bash
cp .env.example .env
```

Fill in the three required variables:

| Variable | Required | Description | Example |
| --- | --- | --- | --- |
| `TELEGRAM_BOT_TOKEN` | Yes | Bot token generated by `@BotFather` | `123456789:ABCdef...` |
| `TELEGRAM_CHAT_ID` | Yes | Target channel `@username` or numeric `-100...` ID | `@themoondevs_releases` or `-1001234567890` |
| `YOUTUBE_CHANNEL_ID` | Yes | YouTube channel ID (`UC...`), comma-separated for multiple | `UC_x5XG1OV2P6uZZ5FSM9Ttw` |

#### Optional Customization Variables

| Variable | Default | Description |
| --- | --- | --- |
| `BRAND_NAME` | `MoonRelease` | Studio/bot name shown in test notifications and custom templates |
| `NOTIFICATION_HEADER` | `🎬 New Release Alert!` | Bold header line at the top of release cards |
| `WATCH_BUTTON_TEXT` | `Watch on YouTube` | Label on the inline link button |
| `INCLUDE_THUMBNAIL` | `true` | Send video thumbnail when available (`true`/`false`) |
| `MESSAGE_TEMPLATE` | Built-in 4-line card | Custom HTML template supporting `{header}`, `{title}`, `{channel_name}`, `{published_at}`, `{url}`, `{video_id}`, `{description}`, `{short_description}`, `{brand}` |
| `REQUEST_TIMEOUT_SECONDS` | `15` | HTTP timeout in seconds |
| `LOG_LEVEL` | `INFO` | Logging level (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |

---

## Telegram Channel Setup

1. Open Telegram and message **@BotFather** → run `/newbot` and save your `TELEGRAM_BOT_TOKEN`.
2. Create a Telegram **Channel** (public or private) where release alerts should appear.
3. Open **Channel Settings → Administrators → Add Administrator**, search for your bot, and grant it permission to **Post Messages**.
4. Determine `TELEGRAM_CHAT_ID`:
   - **Public channel**: use its `@channel_username` (for example, `@themoondevs_releases`).
   - **Private channel**: forward any message from your channel to `@userinfobot` or `@getidsbot` (or call `getUpdates` after posting in the channel) to obtain the numeric ID starting with `-100...` (for example, `-1001987654321`).

---

## YouTube Channel ID Extraction

YouTube RSS feeds require the canonical channel ID starting with `UC` (not a `@handle` URL). To find it:

1. Open the YouTube channel page in your browser.
2. Click **"More"** in the channel bio (below the channel name/handle), then click **"Share channel" → "Copy channel ID"**.
3. Alternatively, view the page source (`Ctrl+U`) and search for `channel_id=` or `"externalId":"UC...`.
4. Verify the feed works by opening `https://www.youtube.com/feeds/videos.xml?channel_id=YOUR_CHANNEL_ID` in a browser — you should see XML containing `<entry>` items.

To monitor multiple channels, separate their IDs with commas:

```dotenv
YOUTUBE_CHANNEL_ID=UC_channel_one,UC_channel_two
```

---

## CLI Commands

| Purpose | Command |
| --- | --- |
| Normal monitoring run | `python -m src.main` (or `python -m src.main --run`) |
| Initialize persistent state silently | `python -m src.main --init` |
| Preview pending run without sending/saving | `python -m src.main --dry-run` |
| Send a clearly marked test notification | `python -m src.main --test` |
| Preview the latest YouTube video card | `python -m src.main --preview-latest` |
| Intentionally send the latest video (demo) | `python -m src.main --demo-latest` |

---

## GitHub Secrets & GitHub Actions Setup

### 1. Add Repository Secrets

In your GitHub repository:

1. Go to **Settings → Secrets and variables → Actions → Secrets**.
2. Click **New repository secret** and add:
   - `TELEGRAM_BOT_TOKEN`
   - `TELEGRAM_CHAT_ID`
   - `YOUTUBE_CHANNEL_ID`

*(Optional)* If you want to customize branding without editing code, add `BRAND_NAME`, `NOTIFICATION_HEADER`, `WATCH_BUTTON_TEXT`, or `INCLUDE_THUMBNAIL` under **Settings → Secrets and variables → Actions → Variables**.

If you use the authenticated GitHub CLI (`gh`), enter secrets securely via interactive prompt (never pass tokens directly in shell arguments so they don't remain in shell history):

```bash
gh secret set TELEGRAM_BOT_TOKEN
gh secret set TELEGRAM_CHAT_ID
gh secret set YOUTUBE_CHANNEL_ID
```

### 2. Enable Workflow Write Permissions

Under **Settings → Actions → General → Workflow permissions**, ensure **Read and write permissions** is enabled (the workflow also explicitly requests `permissions: contents: write`).

### 3. Initialize & Verify via GitHub Actions

1. Go to the **Actions** tab → **MoonRelease YouTube to Telegram Bot**.
2. Click **Run workflow** and select mode:
   - First run `test` to confirm Telegram delivery works.
   - Then run `init` to safely populate `data/posted_videos.json` with existing videos (preventing historical spam).
   - Optionally run `demo-latest` to showcase a live formatted release notification in Telegram.
3. From that point onward, the `*/10 * * * *` cron schedule checks for new uploads automatically every 10 minutes and commits updated state with `[skip ci]` (and does not trigger on `push`, preventing execution loops).

---

## Example Telegram Notification

When a new video is detected, MoonRelease posts the video thumbnail together with the formatted HTML caption and inline button:

```text
[ Video Thumbnail Image ]

🎬 New Release Alert!

🎥 Title: Building Autonomous AI Workflows at The Moon Devs

👤 Channel: The Moon Devs

📅 Published: 2026-12-16 14:30 UTC

[ 🔗 Watch on YouTube ]
```

If Telegram rejects the thumbnail or none is available in the RSS entry, MoonRelease automatically falls back to sending the text message with the **"Watch on YouTube"** button.

---

## Testing

All external HTTP calls (YouTube RSS and Telegram Bot API) are mocked in the test suite so tests run offline in ~1–2 seconds with no credentials required:

```bash
python -m pytest -v
```

Coverage includes:
- Atom XML RSS parsing, chronological sorting, empty feeds, and XML entity attack protection (`defusedxml`).
- Exponential backoff retries (`429`, `5xx`, timeouts) and immediate fail-fast on `404`/`401`.
- HTML escaping in titles/channels/descriptions, thumbnail-to-text fallback, and custom template rendering.
- Missing environment variables, placeholder detection, and multi-channel config parsing.
- Invalid JSON state detection, duplicate prevention, multi-upload batches, first-run initialization, partial failure state recovery, and bot token redaction in logs/exceptions.

---

## Cost Analysis

| Service / Resource | Monthly Cost | Notes |
| --- | --- | --- |
| YouTube Atom RSS Feed | **$0.00** | Public XML feed; no YouTube Data API quota or billing account |
| Telegram Bot API | **$0.00** | Free official bot messaging platform |
| GitHub Actions (Public Repo) | **$0.00** | Standard GitHub-hosted runners are free for public repositories |
| Persistent JSON State | **$0.00** | Versioned directly in Git (`data/posted_videos.json`) |
| **Total Operating Cost** | **$0.00 / month** | Zero recurring infrastructure costs |

---

## Known Limitations

- **At-Least-Once Delivery Semantics (Not Strict Exactly-Once)**: State is written only after Telegram confirms delivery (`ok: true`). In the rare case where Telegram delivers a message and the runner crashes, loses power, or fails `git push` before saving `data/posted_videos.json`, the same video could be re-sent on the next run.
- **GitHub Actions Schedule Timing & Inactivity**: GitHub Actions `*/10 * * * *` schedules are best-effort and may be delayed by several minutes during peak runner queue load. Additionally, GitHub automatically disables scheduled workflows in public repositories after **60 days of repository inactivity** (if no new uploads/commits occur for 60 days, re-enable it in the Actions tab).
- **YouTube RSS Window & Shorts**: YouTube's public RSS feed exposes the ~15 most recent uploads (including YouTube Shorts and premieres) and may exhibit a brief CDN propagation delay of a few minutes after a video goes public.
- **Private Repository Minutes**: Standard GitHub Actions runners are unlimited/free for **public** repositories; private repositories consume monthly included runner minutes.

---

## Future Improvements

- **Optional Video Filtering**: Config flags to exclude `#Shorts` or filter by title/playlist keywords.
- **Multi-Destination Routing**: Route specific YouTube channels to different Telegram topics (`message_thread_id`) or Discord/Slack webhooks.
- **Channel Health Alerting**: Optional admin DM alert if a channel RSS feed fails repeatedly over consecutive runs.
- **Digest Mode**: Optional daily/weekly summary digest in addition to real-time release alerts.

---

## AI Development Tools Used

- **Antigravity AI Coding Assistant (Google Gemini)** — Used as an interactive engineering copilot to design the modular architecture, implement the Python modules and GitHub Actions workflow, author the mocked `pytest` suite, review secret-redaction edge cases, and draft this documentation. All generated code, workflow configuration, and test results were directly inspected and verified in the local workspace.
