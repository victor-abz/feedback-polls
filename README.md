# Feedback

An anonymous live-poll app. The organiser builds a presentation of question slides and shows it
on a screen; people join from their phones by scanning the QR code or opening the short link shown
on it, and answer the slide that is on screen. The presenter moves through the slides, opens and
closes voting, and shows or hides the results, which update live.

- No accounts for participants and no personal data: a phone is a random device token kept in
  the browser, used only to keep one answer per device per slide. Answers can be changed while
  voting is open.
- Slide types: single choice, multiple choice, word cloud, open text, agree/disagree scale,
  star rating and a 0 to 10 scale.
- English and Kinyarwanda, per presentation.
- Organisers can hide open-text answers and word-cloud words from the screen, reset results,
  duplicate a presentation and download every answer as CSV.
- Stack: FastAPI and SQLite (WAL) in one process, plain JavaScript in the browser, Tailwind CSS
  v4 with daisyUI 5 for styles. The compiled stylesheet is committed, so running or deploying the
  app needs no Node.

## Screenshots

| Home page (phone) | Answering a question | Privacy page |
|---|---|---|
| ![Home page on a phone](docs/screenshots/01-home-phone.png) | ![A phone answering a question](docs/screenshots/04-phone-question.png) | ![Privacy page on a phone](docs/screenshots/06-privacy-phone.png) |

| Presenter screen before voting | Presenter screen with live results |
|---|---|
| ![Presenter lobby with QR code](docs/screenshots/03-presenter-lobby.png) | ![Presenter results](docs/screenshots/05-presenter-results.png) |

![Home page on a desktop](docs/screenshots/02-home-desktop.png)

## Pages

| Path | Who | What |
|------|-----|------|
| `/` | everyone | what Feedback is and how to join; no form or input field |
| `/<code>` | participants | answer the current slide |
| `/present/<code>` | organiser | the screen view with live results and the controls |
| `/admin` | organiser | build presentations and slides, read results, download CSV |
| `/privacy` | everyone | what is stored and why |

Phones poll `/api/p/<code>/state` every couple of seconds. The response is cached per
presentation version, so polling stays cheap with a full room.

## Run locally

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements-dev.txt
DATA_DIR=./data ADMIN_PASSWORD=change-me .venv/bin/uvicorn app.main:factory --factory --port 8765
```

Open http://127.0.0.1:8765/admin, log in, create a presentation and press Present. Join from a
second window at http://127.0.0.1:8765/<code> (the address shown on the screen).

## Styles

All pages load one stylesheet, `/static/app.css`, compiled from `app/styles/app.css` with
Tailwind CSS v4 and daisyUI 5. The Geist and Geist Mono fonts are served from
`app/static/fonts/` because the content security policy allows no font CDN. After changing
`app/styles/app.css` or any class names in `app/static/*.{html,js}` or `app/main.py`, rebuild and
commit the output:

```bash
npm ci && npm run build:css    # or: npm run watch:css while editing
```

Versions are pinned in `package.json`. Tailwind only emits classes it finds as literal strings in
those files, so write class names out in full (no string concatenation of class fragments).

## Environment variables

Only the names are listed here; set the values in the deployment, never in the repository.

| Name | Purpose |
|------|---------|
| `ADMIN_PASSWORD` | Organiser login password, 16+ characters (a shorter one logs a warning). Login is disabled when it is empty. Changing it ends every open organiser session. |
| `SESSION_SECRET` | Key that signs the organiser session cookie (48+ random characters). Without it, sessions end on every restart. |
| `PUBLIC_URL` | Public base URL, used for the join link, the QR codes and the secure-cookie flag (default `http://localhost:8000`). An `https://` URL also turns on `Strict-Transport-Security`. |
| `DATA_DIR` | Where the SQLite database lives (default `/data`). |
| `FORWARDED_ALLOW_IPS` | Read by uvicorn: the proxies whose `X-Forwarded-*` headers it trusts. The `Dockerfile` sets it to the private ranges (`10.0.0.0/8,172.16.0.0/12,192.168.0.0/16`), so only the reverse proxy on the Docker network is believed. |
| `GOOGLE_SITE_VERIFICATION` | Optional Search Console proof: the HTML file name (`google1234abcd.html`, served at `/google1234abcd.html`) or the meta-tag `content` value (added to the home page). |

## Database

`DATA_DIR/feedback.db`, schema version 2 (`meta.schema`). On start the app creates the tables it
needs. A database from the earlier version of the app (schema 1) is migrated by dropping its
tables, so export anything you need from it first; an empty `DATA_DIR/uploads` folder left by
that version is removed, and a non-empty one is left in place with a warning in the log.

## Tests

```bash
.venv/bin/python -m pytest -q
```

The suite runs the real app on a temporary database for each test. A browser test
(`tests/e2e_playwright.py`, visible browser) drives the pages end to end:

```bash
.venv/bin/python -m playwright install chromium
FB_BASE=http://127.0.0.1:8765 FB_ADMIN_PASSWORD=change-me .venv/bin/python tests/e2e_playwright.py local
```

## Deploy

The `Dockerfile` runs one uvicorn worker on port 8000 as a non-root user, with the database at
`/data/feedback.db` and a health check on `/healthz`. Mount persistent storage at `/data`. Keep
it to one worker: the write lock, rate limiter, presence counter and state cache are per process.

uvicorn runs with `--proxy-headers` (trusting only `FORWARDED_ALLOW_IPS`) and `--no-access-log`,
so request lines with addresses are not logged. Rate limits key on the TCP peer; the app reads
`CF-Connecting-IP` only when that peer is a Cloudflare address, and never `X-Real-IP` or a raw
`X-Forwarded-For`. Request bodies are capped at 64 KiB.

### On a VPS of its own

`deploy/` runs the app behind Caddy, which obtains and renews the TLS certificate itself and keeps
no access log. Point the domain's A record at the server and open ports 80 and 443, then:

```bash
cp deploy/env.example deploy/.env && chmod 600 deploy/.env   # fill in the values
docker compose -f deploy/compose.yml up -d --build
```

Give it a server of its own: when a host suspends a server over an abuse report, every site on it
goes down.
