# Configuration

BananaWiki has two kinds of settings:

* **Environment variables** (this page). They are read once when a process
  starts; change them and restart. They decide where data lives, how the
  server listens, and what a host allows.
* **Site settings**, stored in the `site_settings` row of the database and
  edited by administrators under **Admin** (`/admin/settings` and the feature
  pages). They apply at once. See [features](features.md) for the settings of
  each feature.

Every `BW_*` variable that BananaWiki 1.4 honoured keeps its meaning, except
the few listed under [Removed variables](#removed-variables), so an existing
systemd unit, container environment or `.env` file keeps working. Defaults
that changed are marked below.

## How values are read

* **Booleans** accept `1`/`0`, `true`/`false`, `yes`/`no`, `on`/`off`
  (any case). Anything else stops the wiki at start-up with a message naming
  the variable. (The `HOSTING_PROXY_MODE`, `HOSTING_EMAIL_SMTP_TLS` and
  `HOSTING_AUTO_FLATTEN_DOMAIN_LAYOUT` flags of the portal keep the 1.4 rule:
  anything except a false word is on.)
* **Numbers** outside the documented range stop the wiki at start-up.
  Exception: the `BW_TTS_*` variables only log a warning and use their
  default, so a typo in an optional feature never keeps the wiki down.
* **Paths** may use `~` and are made absolute.
* **Lists** are comma-separated.

`bananawiki config check` validates the environment and prints warnings (for
example a production server without `BW_PROXY_MODE` listening on a public
address, or a data folder that is not writable).

## Where the wiki keeps its data

Everything the wiki writes goes into the **instance directory**. Every folder
can be moved individually; unset folders follow `BW_INSTANCE_DIR`.

| Variable | Default | What it is |
|---|---|---|
| `BW_INSTANCE_DIR` | `<source tree>/instance`, or `./instance` in the working directory for an installed package | Instance directory holding the database, secret key and every data folder. Set it explicitly in production. |
| `BW_DATABASE_PATH` | `<instance>/bananawiki.db` | The SQLite database (WAL mode; `-wal`, `-shm`, `.initialized` and `.schema.lock` files sit next to it). |
| `BW_UPLOAD_FOLDER` | `<instance>/uploads` | Images embedded in pages (served at `/static/uploads/<name>`), avatars and display backgrounds. **1.4 default:** `<source>/app/static/uploads`. |
| `BW_FAVICON_UPLOAD_FOLDER` | `<instance>/favicons` | Custom favicons. **1.4 default:** `<source>/app/static/favicons`. |
| `BW_ATTACHMENT_FOLDER` | `<instance>/attachments` | Page attachments. **1.4 default:** `<source>/instance/attachments`. |
| `BW_CHAT_ATTACHMENT_FOLDER` | `<instance>/chat_attachments` | Files sent in direct messages and groups. |
| `BW_KANBAN_ATTACHMENT_FOLDER` | `<instance>/kanban_attachments` | Kanban ticket files. |
| `BW_CUSTOM_PAGE_FILES_FOLDER` | `<instance>/custom_page_files` | Files of custom pages. |
| `BW_TTS_FOLDER` | `<instance>/tts` | Generated read-aloud audio. |
| `BW_TTS_PIPER_VOICE_DIR` | `<instance>/piper-voices` | Piper voice models. |
| `BW_SITE_EXPORT_TEMP_DIR` | `<instance>/tmp_exports` | Scratch space for whole-site export and import, attachment and bulk Markdown exports, and personal data exports. |
| `BW_EXTERNAL_PLUGINS_DIR` | `<instance>/plugins` | Third-party plugins. |
| `BW_LOG_FILE` | `<instance>/logs/bananawiki.log` | Application log, rotated at 10 MB with 5 old files. **1.4 default:** `<source>/logs/bananawiki.log`. |

The instance directory also holds `.secret_key`, uploaded interface languages
(`translations/`), automatic database copies (`backups/`) and plugin safety
snapshots (`plugin_safety_snapshots/`).

When a 1.4 installation is upgraded and one of the folder variables above is
**not** set, the files found at the 1.4 default location are moved into the
instance directory (never overwriting anything). See [UPGRADING](../UPGRADING.md).

## Core settings

| Variable | Default | Meaning |
|---|---|---|
| `BW_ENV` | `production` | `production`, `development` (`dev`) or `test` (`testing`). Production refuses a secret key shorter than 32 characters and a key file readable by other users, and sends HSTS on HTTPS requests. `bananawiki serve` defaults to `development`. |
| `SECRET_KEY` (alias `BW_SECRET_KEY`) | generated | Signs sessions and derives the keys for encrypted settings, API token digests and the setup token. When unset, 64 hex characters are generated once into `<instance>/.secret_key` (mode 0600). **Changing it signs everyone out, invalidates every API token and makes encrypted settings unreadable.** |
| `BW_SETUP_TOKEN` | derived | Token needed to create the first account at `/setup`. Default: HMAC-SHA256 of the secret key and `initial-admin-setup` (hex). Print it with `bananawiki setup-token`. In production `/setup` refuses a token shorter than 20 characters; wrong tokens are limited to 10 per client network in 15 minutes. |
| `BW_HOST` | `127.0.0.1` | Listen address (Gunicorn and `bananawiki serve`). |
| `BW_PORT` | `5001` | Listen port (1–65535). |
| `BW_PROXY_MODE` | `0` | Trust `X-Forwarded-For`, `-Proto` and `-Host` from **one** proxy in front. Turn it on only when the port is reachable through that proxy alone. `X-Forwarded-Prefix` is never trusted. |
| `BW_PREFERRED_URL_SCHEME` | `https` with proxy mode, else `http` | Scheme of absolute links the wiki generates. |
| `BW_SESSION_COOKIE_NAME` | `bw_session` | Name of the session cookie (hosted wikis use `bw_session_<slug>`). A `Secure` cookie gets the `__Host-` prefix: `__Host-bw_session`. |
| `BW_SECURE_COOKIES` | follows the request | `1` always marks cookies `Secure` (and `__Host-` named), `0` never; unset: `Secure` on HTTPS requests. |
| `BW_PASSWORD_HASH_METHOD` (alias `HASH_METHOD`) | `auto` | `auto` (scrypt when available, else PBKDF2-SHA256), `scrypt` or `pbkdf2`. Existing hashes of any Werkzeug format keep working. |
| `BW_SOURCE_URL` | `https://github.com/BananaSuite/BananaWiki` | Where `/source` redirects (AGPL section 13). Must be an http(s) URL without credentials. Point it at the source of the version you run. |
| `BW_LOGGING_LEVEL` | `medium` | `off`, `minimal` (warnings), `medium` (information), `verbose` (same as `medium`) or `debug`. **1.4 default:** `verbose`. |
| `BW_LOG_FORMAT` | `text` | `text`, or `json` for one JSON object per line with `time`, `level`, `logger`, `message` and, for errors, `exception`. |
| `BW_DEFAULT_INTERFACE_LANGUAGE` | `en` | Interface language used until an administrator chooses one: `en`, `it`, `de` or the code of an uploaded language. |
| `BW_BACKGROUND_JOBS` | `1` | `0` stops the scheduler thread in the web workers; run `bananawiki jobs run` from cron instead. Replaces 1.4's `BANANAWIKI_SKIP_BACKGROUND_SERVICES`. |
| `BW_MAINTENANCE_FILE` (alias `BANANA_MAINTENANCE_FILE`) | none | While this file exists every request except `/health` and `/healthz` gets a plain 503. The managed updater uses it during updates. (Not the same as the administrator's maintenance mode.) |

## Limits

| Variable | Default | Meaning |
|---|---|---|
| `BW_MAX_CONTENT_LENGTH_BYTES` | 16 MiB (at least 1 MiB) | Largest ordinary request and image upload. |
| `BW_MAX_ATTACHMENT_SIZE_BYTES` | 100 MiB (at least 1 KiB) | Largest page, canvas or chat attachment (chat also has its own admin limit). |
| `BW_BACKGROUND_IMAGE_MAX_UPLOAD_SIZE_BYTES` | 4 MiB | Largest display background picture a member can upload. |
| `BW_BACKGROUND_IMAGE_MAX_PIXELS` | 16000000 | Largest background picture in pixels. |
| `BW_BACKGROUND_IMAGE_MAX_DIMENSION` | 2560 (at least 16) | Background pictures are scaled down to this width/height. |
| `BW_MIN_FORM_SECONDS` | 0.4 | With bot protection on, sign-up forms sent faster than this are refused. |
| `BW_IDLE_MINUTES` | 10 (0 = never) | A session without **Stay signed in** (a shared or public computer) ends after this many minutes without activity: opening pages, typing, clicking or scrolling. Requests that pages make by themselves do not count. The open page then shows the sign-in page. |
| `BW_MEMORY_LIMIT_MB` | 0 (none) | Address-space limit (`RLIMIT_AS`) for each process. |
| `BW_NOFILE_LIMIT` | 0 (none) | Open-files limit (`RLIMIT_NOFILE`) for each process. |

Fixed limits (not configurable): whole-site import archives up to 500 MiB,
custom page files 16 MiB, hosted videos on custom pages 100 MiB (lowered by
the `custom_pages_max_video_size_mb` setting), JSON request bodies 2 MiB,
form fields 2 MiB in memory, sessions 7 days (30 days with "remember me";
without it the cookie ends with the browser session, and the session after
`BW_IDLE_MINUTES` without activity).

## Database tuning

| Variable | Default | Meaning |
|---|---|---|
| `BW_DB_BUSY_TIMEOUT_MS` | 5000 (100–30000) | How long a connection waits for SQLite's write lock. |
| `BW_DB_CACHE_KIB` | 4096 (256–65536) | Page cache per connection. |
| `BW_DB_SYNCHRONOUS` | `full` | `full` or `normal`. `normal` is faster; a power loss may lose the last transactions (never corrupt the file) in WAL mode. |
| `BW_DB_INTEGRITY_CHECK_INTERVAL_SECONDS` | 3600 | Accepted for compatibility; no periodic integrity checks run. Use `bananawiki db check`. |

## Features and plugins

| Variable | Default | Meaning |
|---|---|---|
| `BW_FEDERATION_ENABLED` | `0` | Turns on [federation](federation.md). There is no administrator switch. |
| `BW_ALLOW_SITE_IMPORT` | `1` (`0` under managed hosting) | Allows **Admin → Site migration → Import**, which replaces the whole database. |
| `BW_ALLOW_EXTERNAL_PLUGINS` | off (see meaning) | `1` allows third-party plugins, which only the owner and superusers can install or enable; `0` refuses plugin uploads and loads no third-party plugin. Unset: off, except on an installation whose plugins folder already holds plugins (an upgrade), which keeps them allowed and logs a warning at every start until the variable is set. Under managed hosting plugins stay off unless `BW_PLUGIN_ISOLATION=container`. |
| `BW_PLUGIN_ISOLATION` | none | `container` tells a managed wiki that it runs in its own container, which allows third-party plugins. |
| `BW_EXTERNAL_PLUGINS_DIR` | `<instance>/plugins` | See the data table above. |
| `BW_MANAGED_PLUGIN_DENYLIST` | none | Feature and plugin ids that never load. |
| `BW_AUDIT_RETENTION_DAYS` | 365 | Days the [audit log](security.md#audit-log) keeps entries (0 keeps them forever). A setting until version 24. |
| `BW_API_RATE_LIMIT`, `BW_API_ADMIN_RATE_LIMIT` | 60, 120 | REST API calls a minute per account, for members and for administrators. Settings until version 24. |
| `BW_API_MAX_TOKENS_PER_USER` | 5 | Active API tokens per account. |
| `BW_API_WEBHOOK_MAX_FAILURES` | 20 | Failed deliveries in a row after which a webhook is switched off (0: never). |

## Email

The wiki sends email only for notifications (requests waiting for
administrators and reviewers, decisions on someone's own request), and only
after an administrator switches them on in **Admin → Notifications**. The mail
server can be configured there (the SMTP password and API key are stored
encrypted with the secret key; the saved SMTP password is removed when the
SMTP server name changes) or with these variables. **When
`BW_MAIL_PROVIDER` or `BW_SMTP_HOST` is set, the environment wins** and the
administrator's server form is locked. Under managed hosting
(`BW_MANAGED_HOSTING=1`) only the environment counts: the host decides whether
tenant wikis can send email.

| Variable | Default | Meaning |
|---|---|---|
| `BW_MAIL_PROVIDER` | `smtp` when `BW_SMTP_HOST` is set, else none | `smtp`, `brevo` or `resend`. |
| `BW_MAIL_FROM` | none | Sender, `wiki@example.org` or `Wiki <wiki@example.org>`. Required. |
| `BW_MAIL_REPLY_TO` | none | Reply-to address. |
| `BW_MAIL_API_KEY` | none | API key for Brevo or Resend. |
| `BW_SMTP_HOST` | none | SMTP server. |
| `BW_SMTP_PORT` | 587 | SMTP port. |
| `BW_SMTP_SECURITY` | `ssl` on port 465, else `starttls` | `starttls`, `ssl` (implicit TLS) or `none`. A password is never sent unencrypted except to `localhost`. |
| `BW_SMTP_USERNAME`, `BW_SMTP_PASSWORD` | none | SMTP credentials. |
| `BW_MAIL_TIMEOUT` | 15 (1–120) | Seconds before a connection to the mail server gives up. |
| `BW_MAIL_DAILY_LIMIT` | 0 (none) | Not used by the wiki's notifications (they are throttled per recipient); accepted for symmetry with the portal. |
| `BW_BASE_URL` | the administrator's setting | Public address of the wiki (`https://wiki.example.org`) for links in emails and PDF exports. Without it, the address saved in **Admin → Notifications** is used; with neither, emails carry no links and PDF links use the address the request came to. |

## Hosting platform (set by the host)

These are set by the hosting portal or the desktop launcher. On a server you
run yourself, leave them unset.

| Variable | Default | Meaning |
|---|---|---|
| `BW_MANAGED_HOSTING` (alias `BW_HOSTED_MODE`) | `0` | The wiki is a tenant of a hosting platform: third-party plugins require the operator's `HOSTING_ALLOW_TENANT_PLUGINS` opt-in, site import off, upload size and remote GPU settings owned by the host, builder pages never public. |
| `BW_FORBID_PUBLIC_MODE` | `0` | The host forbids public mode; published custom pages are then shown to signed-in members only. |
| `BW_FORBID_PAGE_BUILDER` | `0` | The host forbids the page builder. |
| `BW_FORBID_PUBLIC_BUILDER_PAGES` | same as `BW_MANAGED_HOSTING` | Page-builder pages, custom pages included, are never shown to anonymous visitors. |
| `BW_MANAGED_TTS_DISABLED` | `0` | The host switched read-aloud generation off (existing audio stays playable). |
| `BW_STORAGE_LIMIT_BYTES` | 0 (none) | Uploads are refused once the stored files reach this size. |
| `BW_PLATFORM_UPLOAD_BLACKLIST` | none | File extensions the host refuses, on top of the administrator's rules. |
| `BW_PLATFORM_INSTANCE_ID` | none | This wiki's id on the portal (used by platform sign-in). |
| `BW_INSTANCE_EXPIRES_AT` | none | Accepted for compatibility; the portal enforces expiry. |
| `BW_EASY_DEPLOYMENT` | `0` | Set by the desktop launcher; accepted for compatibility. |
| `BW_PLATFORM_OAUTH_ENABLED` | `0` | Sign in with the hosting portal. When on, the portal also sets `BW_PLATFORM_OAUTH_CLIENT_ID`, `_CLIENT_SECRET`, `_AUTHORIZE_URL`, `_TOKEN_URL`, `_USERINFO_URL`, `_PORTAL_BASE`, `_LINK_URL`, `_LINK_STATUS_URL`, `_UNLINK_URL`, `_VERIFY_URL` and `_SIGNOUTS_URL` (single sign-out events, read by the `auth.platform_signouts` job; without it the wiki uses `<_PORTAL_BASE>/oauth/signouts`). |
| `BW_PLATFORM_SIGNIN_MODE` | unset (the wiki decides) | How members sign in while platform sign-in is configured: `local` (wiki accounts only), `both` (wiki and hosting accounts) or `platform` (hosting accounts only; administrators keep `/login/recovery`). When set, it wins over **Admin → Site settings → Sign-in**, which shows the mode as set by the hosting provider. Empty means unset. Another value is ignored with a warning in the log. Without platform sign-in configuration the wiki always uses `local`. See [Security](security.md#sign-in-modes). |
| `BW_PLATFORM_SERVICE_NAME` | `BananaWiki Hosting` | Set by the portal (its `HOSTING_SERVICE_NAME`): the name the wiki gives the portal. |
| `BW_PLATFORM_SIGNIN_NAME` | unset | Set by the portal (its `HOSTING_SIGNIN_NAME`): what signing in through the portal is called, as in **Sign in with SSO**. At most 40 characters. **Admin → Site settings → Security → Name of the sign-in with hosting accounts** wins over it. Without either it is `SSO`, or the portal's own name when that is not `BananaWiki Hosting`. |

## Web server (Gunicorn)

Read by `gunicorn.conf.py` (`bananawiki/ops/gunicorn_conf.py`). Out-of-range
values are clamped.

| Variable | Default | Meaning |
|---|---|---|
| `BW_HOST`, `BW_PORT` | `127.0.0.1`, `5001` | Bind address. |
| `BW_WORKERS` | 2 (1–16) | Worker processes. SQLite serialises writes, so a few workers with threads work better than many processes. |
| `BW_THREADS` | 4 (1–32) | Threads per worker for pages and everything else that is not a large response. |
| `BW_DOWNLOAD_THREADS` | 8 (1–32) | Further threads per worker for large responses (files, exports, bodies over 64 KiB). A worker writes at most this many at once and one account or network at most a quarter of them (so it takes four clients to fill a worker); over that it answers 503 or 429 with `Retry-After: 5`, so slow readers never take the `BW_THREADS`. Exports take their place before they are built: a refused one is not counted against its limit or audited. |
| `BW_WORKER_TIMEOUT` | 120 (10–600) | Seconds before a stuck worker is replaced. |
| `BW_WRITE_TIMEOUT` | 300 (0–3600) | Whole seconds a response write may wait for the client before the connection is closed, so a client that stops reading holds a worker thread no longer than that (see [deployment](deployment.md#reverse-proxy)). Raise it to serve very slow links; `0` waits forever. |
| `BW_ACCESS_LOG` | `-` | Access log: `-` for standard output, `off`, or a file path. |

The application is not preloaded in the Gunicorn master: every worker runs its
own scheduler thread (a lease in `job_runs` makes sure each job runs in one
worker at a time) and loads plugins itself.

## Read aloud (text-to-speech)

Invalid values log a warning and fall back to the default.

| Variable | Default | Meaning |
|---|---|---|
| `BW_TTS_BACKEND` | chosen from the admin page | `piper` (local; `local` and `offline` also mean this), `remote-gpu` or `stub` (silent clips, for development). |
| `BW_TTS_INLINE_WORKER` | `0` (`1` under `bananawiki serve`) | `1` runs the synthesis worker as threads inside the web workers instead of a separate `scripts/tts_worker.py` process. |
| `BW_TTS_WORKER_COUNT` | 1 (1–8) | Worker threads. |
| `BW_TTS_MANUAL_MAX_ACTIVE_JOBS` | 1 | Generations that may be pending or running at once, site-wide, before readers are told the queue is full. |
| `BW_TTS_MANUAL_MAX_ACTIVE_PER_USER` | 1 | The same, per reader who asked. |
| `BW_TTS_MIN_START_INTERVAL_SECONDS` | 0.25 | Minimum pause between two jobs. |
| `BW_TTS_MAX_AUTO_RESUME_ATTEMPTS` | 3 (0–50) | Retries of a failed job. |
| `BW_TTS_AUTO_RESUME_BASE_DELAY_SECONDS` | 2.0 | First retry delay (doubles each time). |
| `BW_TTS_AUTO_RESUME_MAX_DELAY_SECONDS` | 30.0 | Longest retry delay. |
| `BW_TTS_RATE_LIMIT_COOLDOWN_SECONDS` | 900 | Pause after the GPU server answers `429`. |
| `BW_TTS_SHUTDOWN_GRACE_SECONDS` | 20 | Jobs still running this long after a stop request go back to the queue. |
| `BW_TTS_MAX_JOB_SECONDS` | 3600 (300–86400) | Longest a job may run; then Piper is stopped and the job fails. Keep it above `BW_TTS_REMOTE_GPU_TIMEOUT`. |
| `BW_TTS_PIPER_MEMORY_MB` | 0 (none) | Address-space limit (`RLIMIT_AS`) of the Piper process on Linux; a page that needs more fails. See [read aloud](tts.md#limits). |
| `BW_TTS_PERFORMANCE_MODE` | `auto` | `auto`, `balanced` or `fast`. |
| `BW_TTS_LANGUAGES` | the wiki's interface languages | Languages pages are read in, as codes (`en,it,fr`). |
| `BW_TTS_PIPER_AUTO_DOWNLOAD` | `1` | Download missing Piper voices on first use. The hosting platform sets `0` for wikis on an isolated network. |
| `BW_TTS_PIPER_VOICE_MAP` | built-in voices | Extra or replacement voices: JSON (`{"de": "de_DE-thorsten-high"}`) or `de=de_DE-thorsten-high,pt=pt_BR-faber-medium`. |
| `BW_TTS_PIPER_OUTPUT_FORMAT` | `auto` | `auto`, `wav` or `mp3` (MP3 needs ffmpeg). |
| `BW_TTS_PIPER_LENGTH_SCALE`, `BW_TTS_PIPER_NOISE_SCALE`, `BW_TTS_PIPER_NOISE_W_SCALE` | voice defaults | Piper voice parameters. |
| `BW_TTS_FFMPEG` | `ffmpeg` on `PATH` | Path or name of ffmpeg. |
| `BW_TTS_REMOTE_GPU_URL` | none | GPU speech server address. Takes precedence over the admin page (and is the only source under managed hosting). |
| `BW_TTS_REMOTE_GPU_AUTH_TOKEN` | none | Its bearer token. Only ever sent to `BW_TTS_REMOTE_GPU_URL`: when this is set, an address saved on the admin page is ignored. |
| `BW_TTS_REMOTE_GPU_TIMEOUT` | 120 | Seconds per request (at most 3600). |
| `BW_TTS_WORKER_LOG_LEVEL` | `INFO` | Log level of the separate worker process. |

The GPU speech server itself is configured with `TTS_*` variables; see
[read aloud](tts.md#the-gpu-speech-server).

## Managed servers

`banana install` writes `config/app.env` and the systemd units load it. The
controller fills in defaults it owns and never overwrites a value you set,
except for these, which it manages: `BANANA_MAINTENANCE_FILE`,
`PYTHONDONTWRITEBYTECODE`, and on hosting servers `HOSTING_CONTAINER_IMAGE`
and `BW_RUNTIME_AGENT_SOCKET`. A wiki installation starts with:

`BW_HOST=127.0.0.1`, `BW_PORT=<port>`, `BW_PROXY_MODE` (1 with a domain),
`BW_PREFERRED_URL_SCHEME` (`https` with a domain), `BW_ENV=production`, a
random `BW_SETUP_TOKEN`, `BW_SOURCE_URL` (the web page of the update source),
`BW_SYSTEMD_SERVICE` (informational), and every folder variable pointing into
`<root>/data`. `BANANA_PACKAGE_MAX_FILES` (default 1000000, 1000–100000000),
which you add, sets how many files a backup or update package may hold (see
[operations](operations.md#managed-servers-portable-packages)).
`BANANA_UPDATE_UNREADY_WIKIS` (hosting; `isolate`, the default, or
`rollback`) sets what an update does when wikis that served before do not
serve under the new release: stop and report a few of them and keep the
release, or roll the whole platform back (see
[operations](operations.md#wikis-that-fail-under-a-new-release-hosting)).

On hosting servers the controller also writes `BW_HOSTING_TENANT_QUOTAS`
(`auto` unless `install --tenant-quotas` says otherwise). A portal without
`BW_RUNTIME_AGENT_SOCKET` (a release the 1.4 updater installed, until its
units are rewritten) can never use hard quotas: under `auto` it starts wikis
without them and under `required` it refuses.

## Hosting portal

The portal reads its own variables. Those of BananaWiki Hosting 1.4 keep
their meaning, except the ones under [Removed variables](#removed-variables),
and `HOSTING_CONTAINER_IMAGE` defaults to `bananawiki-tenant:latest`.
Paths default to `<source tree>/hosting/data` like 1.4; managed
installations set them to `<root>/data`.

### Server and storage

| Variable | Default | Meaning |
|---|---|---|
| `HOSTING_ENV` | value of `BW_ENV`, else `production` | Same values as `BW_ENV`. |
| `HOSTING_HOST`, `HOSTING_PORT` | `127.0.0.1`, `5099` | Listen address. |
| `HOSTING_PROXY_MODE` | off | Trust one proxy's `X-Forwarded-For`, `-Proto`, `-Host`. The managed Caddy configuration puts the visitor's address there, also behind Cloudflare. |
| `HOSTING_PREFERRED_URL_SCHEME` | none | Scheme of generated absolute links. |
| `HOSTING_SECRET_KEY` | from the key file | Portal signing key. Also derives the MFA and encrypted-settings keys: changing it disables every account's authenticator. |
| `HOSTING_SECRET_KEY_PATH` | `<source>/hosting/data/.secret_key` | Generated key file (0600). |
| `HOSTING_BOOTSTRAP_TOKEN` | none | Required to create the first (administrator) account at `/signup`. Without it the first sign-up is locked. |
| `HOSTING_DATABASE_PATH` | `<source>/hosting/data/hosting.db` | Portal database. |
| `HOSTING_BACKUP_KEY_PATH` | `<database dir>/.backup_encryption_key` | Key for platform backups: a 32-byte regular file owned by the portal service user with mode 0600. Public files, links and special files are refused. |
| `INSTANCES_DIR` | `<source>/hosting/data/instances` | Tenant data directories (`<slug>` or `<slug>__apex`). |
| `HOSTING_PLATFORM_STATE_DIR` | `<database dir>/platform_state` | Portal state; must not be inside `INSTANCES_DIR`. |
| `HOSTING_DB_BUSY_TIMEOUT_MS` | 5000 (100–30000) | SQLite write-lock wait. |
| `HOSTING_OAUTH_CLIENT_RATE` | 600 (at least 60) | Calls one wiki may make a minute, in each portal worker, to the platform sign-in endpoints it calls itself (profile, link, link status, sign-out events). Exchanging sign-in codes is never limited for a wiki with the right credentials. See [hosting](hosting.md#platform-sign-in). |
| `HOSTING_LOG_LEVEL` | `info` | `debug`, `info`, `warning` or `error`. |
| `HOSTING_LOG_FORMAT` | `text` | `text` or `json`, as `BW_LOG_FORMAT`. |
| `HOSTING_EVENT_RETENTION_DAYS` | 3650 (0 = keep forever, at most 36500) | Days the moderation log (`hosting_events`: decisions on accounts and wikis, who took them and why) keeps an entry; the maintenance service deletes older ones, except that a wiki still in use changed owner (kept without who did it or for whom, as the admin-password reset depends on it). If your privacy notice states how long these records are kept, keep this value in line with it. |
| `BANANA_MAINTENANCE_FILE` (alias `BW_MAINTENANCE_FILE`) | none | 503 for everything but `/health` while it exists. |
| `BW_SOURCE_URL` | `https://github.com/BananaSuite/BananaWiki` | Source link shown by the portal (managed installs set it to the update source). |
| `HOSTING_WORKERS`, `HOSTING_THREADS`, `HOSTING_WORKER_TIMEOUT`, `HOSTING_WRITE_TIMEOUT`, `HOSTING_ACCESS_LOG` | 2, 4, 120, 300, `-` | Read by `hosting/gunicorn.conf.py`; the same meaning as the `BW_` variables of the [web server](#web-server-gunicorn). Each worker runs four more threads for large responses (wiki archives, platform exports), one per account or network, and four for requests waiting for a wiki the portal proxies itself (a wiki host without its own route). |

### Addresses

| Variable | Default | Meaning |
|---|---|---|
| `BASE_DOMAIN` | none | The platform's domain. |
| `PORTAL_DOMAIN` | `BASE_DOMAIN` | Where the portal answers. |
| `INSTANCE_URL_SUFFIX` | `hosting` | Wikis live at `<slug>-<suffix>.<BASE_DOMAIN>`. Set it to an empty value for `<slug>.<BASE_DOMAIN>`. |
| `HOSTING_AUTO_FLATTEN_DOMAIN_LAYOUT` | on | With only `BASE_DOMAIN=hosting.example.com` set, read it as base `example.com`, portal `hosting.example.com`, suffix `hosting` (single-level wiki hosts, as in 1.4). |
| `HOSTING_MODE` | detected | `subdomain`, `port` or `onion`. Detected as `subdomain` when `BASE_DOMAIN` is a domain name, otherwise `port`. |
| `HOSTING_PUBLIC_HOST` | base domain, or the outbound interface address | Host name used in port mode links. The portal never asks public IP-echo services. |
| `HOSTING_PUBLIC_SCHEME` | `https` | Scheme of wiki links. |
| `INSTANCE_PORT_START`, `INSTANCE_PORT_END` | 6001, 7000 | Port range in port mode. |
| `SUBDOMAIN_MIN_LENGTH`, `SUBDOMAIN_MAX_LENGTH` | 3, 40 | Wiki name length. |
| `HOSTING_CUSTOM_DOMAIN_TARGET` | none | Host name customers point their CNAME at; custom domains are off without it. Who may use them is chosen under **Settings → Custom domains**. |
| `HOSTING_CUSTOM_DOMAIN_IPS` | none | Addresses accepted for A/AAAA records of custom domains (root domains need them). Empty: the addresses `HOSTING_CUSTOM_DOMAIN_TARGET` resolves to, which the domain page shows to owners. |
| `HOSTING_CUSTOM_DOMAIN_ALLOW_PROXIED` | on | Accept a custom domain whose A/AAAA records are all Cloudflare edge addresses (a record proxied by the customer's Cloudflare account); the TXT proof still proves ownership. `0` requires the CNAME or the addresses above. |
| `HOSTING_SERVICE_NAME` | `BananaWiki Hosting` | The name your platform goes by: page titles and the top bar, emails, the maintenance page, wikis' status pages and the label authenticator apps show for new enrolments (enrolled authenticators keep their label and keep working). At most 60 characters on one line, without braces; a colon shows as a space in authenticator apps. Always write it in double quotes in `config/app.env` (`HOSTING_SERVICE_NAME="Anna's Wikis"`): the platform's commands read that file as a shell would, and refuse an unquoted apostrophe. The footer still names the software and its version. |
| `HOSTING_SIGNIN_NAME` | `SSO`, or `HOSTING_SERVICE_NAME` if you set that | What signing in to wikis and apps with a hosting account is called, on the portal's pages of that flow and in the hosted wikis (after their next restart). A wiki's administrators can choose another name for their wiki. At most 40 characters on one line, without braces. |
| `HOSTING_CONTACT_EMAIL` | reply-to address, else `contact@<BASE_DOMAIN>` | Shown in the help centre and emails. |
| `HOSTING_STATUS_URL` | none | Link to a status page. |

### Tenants

| Variable | Default | Meaning |
|---|---|---|
| `HOSTING_RUNTIME_BACKEND` | `agent` | Module under `bananawiki/hosting/runtime/` that runs tenants. |
| `BW_RUNTIME_AGENT_SOCKET` | set by the controller | Socket of the runtime agent. |
| `HOSTING_INSTANCE_RUNTIME` | `docker` | `docker` or `process` (validated; tenants run in Docker). |
| `HOSTING_CONTAINER_IMAGE` | `bananawiki-tenant:latest` | Tenant image; the managed updater sets `bananawiki-tenant:<revision>`. |
| `HOSTING_CONTAINER_INTERNAL_PORT` | 5001 | Port inside tenant containers. |
| `HOSTING_TENANT_NETWORK` | `isolated` in subdomain mode, else `outbound` | `isolated`: a Docker internal bridge for each tenant, blocking traffic beyond its subnet. Host gateway listeners still require host firewall INPUT rules; bind host-only services to loopback. Such wikis download no Piper voices: see [read aloud](tts.md#install). Port and onion mode need `outbound`. |
| `HOSTING_ALLOW_TENANT_PLUGINS` | `0` | Operator opt-in for third-party Python plugins in hosted wikis. Built-in features remain available. Existing plugin files and settings are retained while disabled; set `1` only for tenants whose code you trust, with host filesystem quotas and tested container isolation. Quarantine still overrides this setting. Subdomain mode only: refused in port and onion mode, where the portal and the wikis share cookies. |
| `HOSTING_TENANT_PLUGIN_DENYLIST` | none | Plugin ids tenants may never load. |
| `HOSTING_TTS_GPU_TENANT_TOKENS` | `1` | Give each wiki its own GPU speech token derived from the master token instead of the master token itself. Needs the 1.7 GPU speech server or later; set `0` only while an older GPU server is still running. |
| `HOSTING_FEDERATION_INSTANCES` | none | Wiki ids (from the portal) whose tenants get `BW_FEDERATION_ENABLED=1`; `*` for every wiki. |
| `MAX_INSTANCES_PER_ACCOUNT` | 5 (0 = no limit) | Wikis per customer (suspended ones count, and so do those the owner terminated while their data is kept; checked again when a customer accepts a transfer). A customer may create twice this many wikis in 24 hours, or 20 with no limit. Accounts on probation keep `HOSTING_NEW_ACCOUNT_MAX_INSTANCES`. |
| `INSTANCE_DURATION_DAYS` | 14 (0 = never expire) | Lifetime of a new, restored or renewed wiki. |
| `HOSTING_EXPIRY_WARNING_DAYS` | `3,1` (empty or `0` = none) | Days before expiry on which owners are warned by email; owners are also told when a wiki expired. |
| `INSTANCE_STORAGE_LIMIT_MB` | 500 | Storage per wiki. |
| `INSTANCE_MAX_UPLOAD_MB`, `INSTANCE_MAX_ATTACHMENT_MB` | 16, 100 | Upload limits passed to tenants. |
| `INSTANCE_MEMORY_LIMIT_MB` | 768 (at least 128) | Container memory. |
| `INSTANCE_CPU_LIMIT` | `1.0` | Container CPUs. |
| `INSTANCE_PIDS_LIMIT` | 256 (at least 32) | Container processes. |
| `INSTANCE_NOFILE_LIMIT` | 1024 (at least 128) | Container open files. |
| `INSTANCE_STARTUP_TIMEOUT_SECONDS` | 120 (30–600) | How long a starting wiki may take. |
| `HOSTING_AGENT_MAX_MEMORY_MB`, `HOSTING_AGENT_MAX_CPUS`, `HOSTING_AGENT_MAX_PIDS`, `HOSTING_AGENT_MAX_NOFILE` | 4096, 4, 4096, 65536 | Ceilings the runtime agent enforces whatever the portal asks. |
| `BW_HOSTING_TENANT_QUOTAS` | `auto` | Hard per-wiki XFS project quotas: `auto` uses them where `INSTANCES_DIR` enforces them and otherwise starts wikis without them, `required` starts wikis only under them, `off` never uses them. Change it with `bananawiki config set tenant-quotas`, which checks the storage first. See [hard storage quotas](operations.md#hard-storage-quotas-hosting). |
| `HOSTING_AGENT_MAX_STORAGE_BYTES` | 10737418240 | Finite per-tenant hard byte ceiling on dedicated enforced XFS; positive and divisible by 512. A zero portal plan uses this ceiling (without hard quotas, as the wiki's own storage limit). |
| `HOSTING_AGENT_MAX_INODES` | 100000 | Finite hard inode limit per tenant (1–10000000). |
| `HOSTING_AGENT_PROJECT_ID_START` | 1000000 | First private project ID (1–2147483647); dedicate the range and filesystem to this installation. IDs are not reused. |
| `HOSTING_AGENT_STORAGE_RESERVE_BYTES` | 268435456 | Space kept free on the wikis' volume. A new wiki or a higher limit is admitted only if this much stays free, both in the total budget and on the disk, and some inodes are held back as well. Update and backup snapshots staged on the volume leave the admitted limits plus this reserve free. It does not account for files you write to the volume yourself or for all filesystem metadata. |

`HOSTING_BACKUP_ENCRYPTION_KEY` (URL-safe base64 of 32 bytes) may replace the
key file at `HOSTING_BACKUP_KEY_PATH`. `BW_HOSTING_RECOVERY_MAX_WORKERS`
(default 2, 1–16) in `config/app.env` is how many wikis the maintenance
service restarts at once after an update, a backup or a reboot, and the
updater derives from it how long it waits for all of them to become healthy.
Both read it the same way: values outside 1–16 are clamped, and anything that
is not a whole number counts as 2 (the portal logs a warning). Raising it
speeds up recovery on large platforms, but the agent still serializes part
of each start, so measure before going past 4.

`HOSTING_ROUTES_DIR` (default `/var/lib/bananawiki-routes`) is the directory
where the agent writes the per-wiki Caddy routes. It appears only as a
placeholder in the example `deploy/Caddyfile.hosting`.

Inside a tenant container: `BW_INSTANCE_GUNICORN_WORKERS` (1),
`BW_INSTANCE_GUNICORN_THREADS` (4; the entry point adds `BW_DOWNLOAD_THREADS`,
which the runtime sets to 8 for tenants, for large responses),
`BW_INSTANCE_STARTUP_TIMEOUT_SECONDS`
(120) and `BW_HOSTING_TTS_WORKER_POLL_INTERVAL_SECONDS` (30) tune the tenant
entry point. When an administrator quarantined a wiki's plugins, the runtime
passes it `BW_ALLOW_EXTERNAL_PLUGINS=0`.

### Sign-up and email

| Variable | Default | Meaning |
|---|---|---|
| `HOSTING_DEFAULT_SIGNUP_MODE` | `open` | Sign-up mode of a new platform: `open`, `invite` or `closed`. `approval` (the old name) means `open` with **Require administrator approval** on. |
| `HOSTING_TERMS_URL`, `HOSTING_PRIVACY_URL` | none | Your own terms of service and privacy policy: absolute `https://` addresses (`http://` for an onion address, which Tor already encrypts), set together (they may be the same page). `/terms`, `/privacy` and `/compliance` (the terms) redirect there, and every link of the portal to them goes through those. Unset, they redirect to `/terms/` and `/privacy/` of the static site on `BASE_DOMAIN` (`index.it.html` in Italian), or to the help centre without a base domain. Set `HOSTING_TERMS_VERSION` with them: the portal logs a warning otherwise. See [hosting](hosting.md#help-centre-and-legal-pages). |
| `HOSTING_TERMS_URL_IT`, `HOSTING_PRIVACY_URL_IT`, `HOSTING_TERMS_URL_DE`, `HOSTING_PRIVACY_URL_DE` | the address above | The Italian or German version, for visitors whose portal language is Italian or German. Each needs the address above. Every interface language of the portal other than English has such a pair (`HOSTING_TERMS_URL_<LANG>`, `HOSTING_PRIVACY_URL_<LANG>`). |
| `HOSTING_TERMS_VERSION` | `HOSTING_TERMS_REQUIRED_VERSION`, else none | Version (`YYYY-MM-DD`) printed on the terms and privacy pages you publish: what sign-ups and `/account/terms` record as accepted. Without one, only the date of the acceptance is recorded. Set it whenever you publish new pages. See [hosting](hosting.md#help-centre-and-legal-pages). |
| `HOSTING_TERMS_REQUIRED_VERSION` | none | Terms version (`YYYY-MM-DD`) every account must have accepted. Accounts that accepted an older version, or none, are sent to `/account/terms` to accept the current terms before anything else, and their API tokens and wiki sign-ins are refused meanwhile (they can still download their data, revoke tokens, delete their account or sign out). Must not be later than `HOSTING_TERMS_VERSION`: the portal refuses to start otherwise. See [hosting](hosting.md#help-centre-and-legal-pages). |
| `HOSTING_SIGNUPS_PER_IP_PER_DAY` | 10 (0 = none) | Accounts the sign-up form creates per client address and day (an IPv6 client counts as its /64). |
| `HOSTING_IDLE_MINUTES` | 10 (0 = never) | A portal session without **Stay signed in** (a shared or public computer) ends after this many minutes without activity, as on the wikis, BananaChat and BananaGit. See [hosting](hosting.md). |
| `HOSTING_NEW_ACCOUNT_DAYS` | 7 (0 = off) | How long an account from the sign-up form that no administrator approved counts as new. |
| `HOSTING_NEW_ACCOUNT_MAX_INSTANCES` | 1 | Wikis a new account may hold (at most `MAX_INSTANCES_PER_ACCOUNT`). |
| `HOSTING_NEW_ACCOUNT_SHARE_PERCENT` | 50 | Share of the platform's wiki limit that the wikis of all new accounts together may use, so throwaway sign-ups cannot fill the platform. |
| `HOSTING_EMAIL_PROVIDER` | none | `brevo`, `resend` or `smtp`. Without it no email is sent. |
| `HOSTING_EMAIL_API_KEY` | none | API key for Brevo or Resend. |
| `HOSTING_EMAIL_FROM`, `HOSTING_EMAIL_REPLY_TO` | none | Sender and reply-to. |
| `HOSTING_EMAIL_SMTP_HOST`, `HOSTING_EMAIL_SMTP_PORT`, `HOSTING_EMAIL_SMTP_USERNAME`, `HOSTING_EMAIL_SMTP_PASSWORD`, `HOSTING_EMAIL_SMTP_TLS` | —, 587, —, —, on | SMTP server. With TLS on, port 465 uses implicit TLS and every other port STARTTLS. |
| `HOSTING_EMAIL_TOKEN_TTL_SECONDS` | 86400 (at least 300) | Lifetime of verification and reset links. |
| `HOSTING_EMAIL_DAILY_LIMIT` | 300 (0 = none) | Messages per 24 hours in total, counted in the database for every worker; the last fifth is kept for password resets and user-name reminders. Also 15 per recipient, at most 5 of them notices another account caused; password resets, user-name reminders and password or address change notices are counted apart (3, 3, 5 and 5), so other mail never holds them back. |
| `HOSTING_EMAIL_ACCOUNT_DAILY_LIMIT` | 10 (0 = none) | Messages per 24 hours that one account causes itself (verification links, notices about its own actions). |

What the portal asks and sends is chosen in the database, under the portal's
**Settings → Email**, not here: whether sign-up asks for an address (required,
optional or not asked), whether existing accounts must add one, whether one
address may serve several accounts, email verification, which notices
account holders and administrators receive, and **Pause all email**, which
stops every message at once (also `bananawiki hosting-admin settings email-pause
on|off`). See [hosting](hosting.md#email). So is **Settings → Acting as an
account**: how long acting lasts (`admin_act_minutes`, 30), whether the account
is emailed when it starts (`admin_act_notify`, off) and whether acting
administrators may sign in to wikis and apps (`admin_app_signin`, on). Each
wiki can refuse the last one under **Admin → Site settings → Security → Allow
hosting administrators to sign in as users** (on). See
[hosting](hosting.md#acting-as-an-account).

### Archives

| Variable | Default | Meaning |
|---|---|---|
| `HOSTING_IMPORT_CHUNK_BYTES` | 8 MiB | Upload chunk size for imports. |
| `HOSTING_IMPORT_MAX_BYTES` | 10 GiB | Largest archive, and largest platform backup file a restore accepts (the platform settings warn when the latest backup is larger). |
| `HOSTING_IMPORT_MAX_EXTRACTED_BYTES` | 3 × the above | Largest unpacked size (of an import or a platform restore). |
| `HOSTING_IMPORT_MAX_MEMBERS` | 250000 | Most files in an archive (or a platform backup). |
| `HOSTING_IMPORT_MIN_FREE_BYTES` | 512 MiB | Free disk space kept during imports. |
| `HOSTING_IMPORT_TEMP_DIR`, `HOSTING_EXPORT_TEMP_DIR` | `<source>/hosting/data/tmp_imports`, `tmp_exports` | Scratch folders. |
| `HOSTING_EXPORT_COMPRESS_LEVEL` | 1 (0–9) | ZIP compression level. |
| `HOSTING_EXPORT_STORE_FILE_BYTES` | 64 MiB | Files larger than this are stored uncompressed. |
| `HOSTING_EXPORT_STORE_EXTENSIONS` | media and archive types | Extensions that are always stored uncompressed. |

A portal request body may be at most 2 MiB, whatever the method. Only the administrator's own
session (not while acting as another account) may send more, and only to the
archive import and platform restore uploads: up to 32 MiB per request, or
`HOSTING_IMPORT_CHUNK_BYTES` + 1 MiB when that is larger.

`STATIC_SITE_DIR` is only used by the Caddy configuration (the apex website).

## Removed variables

These 1.4 variables are no longer read: `BW_SITE_EXPORT_JSON_DB_SIZE_LIMIT_BYTES`,
`BW_SITE_EXPORT_COMPRESS_LEVEL`, `BW_SITE_EXPORT_STORE_FILE_BYTES`,
`BW_SITE_EXPORT_STORE_EXTENSIONS`, `BW_DB_OBSERVABILITY`,
`BANANAWIKI_SKIP_BACKGROUND_SERVICES` (use `BW_BACKGROUND_JOBS=0`) and
`HOSTING_DEBUG`. Leaving them set does no harm.
