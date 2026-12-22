# CRASH OUT — Session State

Living log of meaningful project changes. Keep this updated as work lands.  
Do **not** treat the JD as a delivery checklist — see [PRODUCT.md](PRODUCT.md).

**Refs:** [JD_RFP_CRASH_OUT.md](JD_RFP_CRASH_OUT.md) (idea) · [ARCHITECTURE.md](ARCHITECTURE.md) · `README.md` · `AGENTS.md`

**Snapshot date:** 2026-12-11  
**Active branch:** `users/vikas/Agent3_Social`  
**Merged tips:** `master` / `dev` @ `c9c6988` / `583eafb`  
**Live:** host `crashout.service` (venv + uvicorn `:8000`) @ git `24df25b` — **no Docker**; Postgres 18 + pgvector on host; Temporal empty → in-process fallback

### 2026-12-22 — Dashboard loads channel metrics in the background

- The dashboard page no longer waits for YouTube, TikTok, and Instagram metrics before it renders. `GET /` previously took about 12.2 seconds because those channel requests ran while the page was being built.
- The Channel Performance & Social Growth cards now appear immediately in a loading state, with skeleton placeholders and “Loading metrics…”. After the page loads, the browser requests `GET /ui/dashboard/channel-metrics` and replaces those placeholders with the channel metrics automatically.
- If that background request fails, the cards show unavailable values and a Retry button.
- Local dashboard responses after the change took about 0.9–1.6 seconds. The uncached background metrics request took about 10.4 seconds and then filled the cards. Desktop and mobile views showed the loaded YouTube, TikTok, and Instagram cards with Total Views, Total Likes, and Subscribers/Followers.
- Files: `app/ui.py`, `app/templates/dashboard.html`, `app/templates/partials/dashboard_channel_metrics.html`, `app/static/css/app.css`, `app/static/js/ui.js`. Local only.

### 2026-12-22 — Dashboard channel cards show Total Views, Total Likes, and Subscribers/Followers

- Each dashboard channel card now shows **Total Views**, **Total Likes**, and **Subscribers** for YouTube or **Followers** for TikTok and Instagram.
- TikTok previously put its like count in the first metric and labeled it **Total Likes**. That metric is now labeled **Total Views**, and likes appear in their own **Total Likes** metric.
- YouTube total likes are summed from `likeCount` across the channel uploads. Instagram total likes are summed from `like_count` across account media.
- TikTok view counts come from `/v2/video/list/`, which requires the `video.list` scope. The connected account has not authorized that scope, and TikTok returned `scope_not_authorized`. TikTok **Total Views** therefore shows `—` until that permission is available. TikTok likes still come from `likes_count`.
- Current local values: YouTube views 110, likes 4, subscribers 0. TikTok views unavailable, likes 1, followers 0. Instagram views 260, likes 3, followers 0.
- Files: `app/templates/dashboard.html`, `app/studio/channel_metrics.py`, `app/publish/instagram_insights.py`. Local only.

### 2026-12-22 — Automatic TikTok reconnect before publishing

- Before a TikTok upload, the app renews the access token with the saved refresh token and stores the renewed tokens.
- If TikTok rejects the access token during publish initialization, the app renews it once more and retries that initialization.
- If the saved authorization cannot be renewed, **Publish TikTok** sends the browser to TikTok authorization automatically. After TikTok returns successfully, the browser goes back to the same episode on Gate 4 and starts the TikTok upload again.
- The resumed upload does not start another authorization redirect if TikTok still rejects the connection, which avoids a redirect loop.
- Files: `app/publish/tiktok.py`, `app/publish/service.py`, `app/publish/oauth_routes.py`, `app/ui.py`, `app/static/js/ui.js`. Local only.

### 2026-12-22 — Bottom-right alerts auto-hide after 60 seconds and can be closed

- Bottom-right alerts now stay visible for 60 seconds and then disappear. Repeated page updates no longer restart that countdown for the same alert, and an empty out-of-band toast update no longer removes a visible alert early.
- Every bottom-right alert, including sticky pitch and script alerts, has a close button (×) so it can be dismissed manually.
- The close button added to the publishing progress dialog was removed at the user's request. The bottom-right alerts keep their close buttons.
- Files: `app/static/js/ui.js`, `app/static/css/app.css`, `app/templates/partials/toast.html`, `app/templates/partials/toast_oob.html`, `app/templates/partials/stages/stage_4.html`, `app/templates/base.html`. Local only.

### 2026-12-22 — TikTok upload rejected an invalid access token

- Local TikTok publish at 13:59 failed with `TikTok publish init failed: The access token is invalid or not found in the request. · auto` on episode `ep_1796981930`.
- The stored access token for connected account `@crashout.fans` is rejected by TikTok (`access_token_invalid`), and TikTok rejects the stored refresh token with `invalid_grant`. The same token pair is stored on live, where dashboard metrics logged the same invalid-token error at 08:25 UTC.
- `refresh_tiktok_access_token` previously used a refreshed token only in memory and discarded any replacement refresh token returned by TikTok. A later refresh could then fail and fall back to the old access token.
- Successful refreshes now save the returned access token and refresh token to runtime config, `.env`, and the active `social_accounts` TikTok row. Publishing loads that stored account before refreshing.
- When TikTok rejects both the refresh token and the stored access token, the upload now reports: `TikTok authorization is no longer valid. Reconnect TikTok in Settings, then publish again.` An invalid-token response from publish init no longer retries the inbox upload with the same token.
- The current stored tokens cannot be renewed, so TikTok must be reconnected before the next upload.
- File: `app/publish/tiktok.py`. Local only; live remains unchanged.

### 2026-12-22 — Manual topic on Trend Research + Find Trends button

- Added **Manual topic** on Trend Research. The user can paste a summary or brief, optionally add a title, and click **Create pitch**.
- The brief is saved in `outputs/agent0/manual_briefs.json`, appears on the research board with a **Manual** tag, and is turned into a pitch through the same pitch generation and draft-episode path as a selected trend. The pitch modal opens for review and approval, and regeneration can find the saved brief.
- Manual briefs stay separate from similar scraped stories during topic grouping, and survive later Find Trends refreshes.
- Renamed the Trend Research **Mockup** button to **Find Trends**, including its loading reset and related empty-state text.
- Files: `app/trends/store.py`, `app/trends/research_ui.py`, `app/ui.py`, `app/templates/partials/stages/stage_0.html`, `stage_0_research.html`, `stage_0_history.html`, `app/static/js/ui.js`, `app/static/css/app.css`. Local only.

### 2026-12-22 — Sidebar menu order and Agent M badge

- Moved **AI Production Studio** to second place in the sidebar, directly under Dashboard. **Agent M — Orchestrator** follows it.
- When the Agent M HITL badge reached 100, the wider badge squeezed the label and `overflow-wrap: anywhere` could break the end of “Orchestrator”. The badge is now placed at the top-right of that menu item, and sidebar labels wrap only between words.
- Files: `app/templates/base.html`, `app/static/css/app.css`. Local only.

### 2026-12-22 — Instagram card secondary metric shows Reels

- Replaced the Instagram dashboard card's **Saves** metric with **Reels**, showing the count of media whose `media_product_type` is `REELS`.
- File: `app/publish/instagram_insights.py`. Local only.

### 2026-12-22 — Instagram all-time views + TikTok OAuth entry

- Instagram dashboard card used Meta account insights with `period=day`, so it showed **Views (24h)** and 0 after the day's views dropped. Local and live both had lifetime Reel views of 121 + 139 = **260**, while the day total was 0. Followers are 0 on the Meta profile.
- Card now sums lifetime `views` across account media, labels the KPI **Total Views**, and uses lifetime interactions for engagement. Growth snapshots use key `instagram_reels_lifetime`.
- TikTok has no saved access token locally or on live, so the dashboard shows Connect. Dashboard TikTok Connect now links directly to `/oauth/tiktok/start?next=/settings`. Settings shows **Reconnect** beside Disconnect when TikTok is connected.
- On this machine, `www.tiktok.com` and `developers.tiktok.com` resolve through Airtel's restricted DNS (`restricted.rpz.aitelspam.com`) and connections time out, so the TikTok authorization page cannot load from this network.
- Files: `app/publish/instagram_insights.py`, `app/studio/analytics.py`, `app/templates/dashboard.html`, `app/templates/settings.html`. Changes are local only; live remains at `24df25b`.

### 2026-12-18 — Live pull master (IG hydration)

- Fast-forward `/var/www/Crash_Out` `175d500` → `24df25b` (includes `111e881` Instagram credential hydration).
- Stashed prior live hotfixes as `pre-pull-master-20261218132237`; restarted `crashout.service` (active). IG token in host `.env` retained.

### 2026-12-18 — Instagram credentials dropdown + live stats

- Settings Instagram **Add / update credentials** `<details>` stays closed by default (no auto-`open`).
- Live dashboard IG card was empty because `INSTAGRAM_ACCESS_TOKEN` was missing from host `.env` (connected flag + app id/uid present; no `social_accounts` IG row). Restored token from local and restarted `crashout.service`.
- Insights now hydrate via `_access_token` / DB active account; `instagram_is_connected` requires a usable SUAT; `bootstrap_from_env` always runs per-platform on credential apply.
- Verified live card: `@crashout.fans · live Meta insights` (views present).

### 2026-12-18 — Live pull master

- Fast-forward `/var/www/Crash_Out` `dd0f086` → `175d500` (`Merge branch 'dev'`).
- Stashed blocking live edits (`app/config.py`, untracked `app/studio/channel_metrics.py`) as `pre-pull-master-20261218131322` before pull.
- Restarted `crashout.service` (active).

### 2026-12-18 — Dynamic social card metrics (YT / TT / IG)

- Added `app/studio/metrics_snapshots.py` (local JSON under `data/`) for ~24h views/follower growth on all three cards.
- YouTube engagement from recent upload likes+comments/views; IG from Meta day insights; TikTok likes/followers proxy once `user.info.stats` is granted.
- Instagram auto-connects when `INSTAGRAM_*` SUAT env is present; analytics caches live cards ~90s.
- TikTok scopes default now includes `user.info.profile` + `user.info.stats`. Remaining client step: add sandbox **Target users**, then Connect once (local + live).

### 2026-12-18 — YouTube dashboard 403 diagnosis

- Public `channels.list` with `YOUTUBE_API_KEY` returns 403 Permission denied (Data API not enabled / key blocked). OAuth `mine=true` then fails with insufficient scopes (`youtube.upload` only). Logged public-path errors; client must enable YouTube Data API v3 on the API-key project (optional: add `youtube.readonly` + reconnect).

### 2026-12-18 — TikTok env sync (new app + @crashout.fans)

- Synced new TikTok Client Key/Secret into `.env` + `.env.local` (local redirect); cleared stale sandbox tokens.
- Live `.env`: same key/secret, `TIKTOK_REDIRECT_URI=https://admin.crashout.tv/oauth/tiktok/callback`, `TIKTOK_USERNAME=crashout.fans`; restarted `crashout.service`.
- `.env.example` / `.env.production.example` document local vs production redirect + username `crashout.fans`.

### 2026-12-18 — Dashboard Channel button gated on Connect

- Channel ↗ only opens the live profile when Settings Publishing shows Connected (YT refresh / TT token / IG flag); otherwise shows Connect ↗ → confirm → Settings Publishing. Placeholders no longer link saved env handles while disconnected.

### 2026-12-18 — Script dialogue: natural spoken English

- Agent 1 system + user prompts now hard-require easy conversational US English (contractions, short clauses) while keeping Gary/Linda/Chris/Chloe voices; ban bookish/essay/jargon lines.
- Softened Character Library lexicon/catchphrases (library.json + seed) toward spoken sitcom lines; Chloe keeps Gen-Z slang.

### 2026-12-18 — Instagram account Delete button red

- Settings Instagram account-row Delete already used `btn-disconnect` but CSS only styled that class inside `.settings-publish-actions`; extended to `.settings-publish-card .btn-disconnect`.

### 2026-12-18 — TikTok Disconnect stuck on Connected

- Settings Disconnect cleared `.env` tokens but `social_accounts.connected` stayed true; status `_merge` forced Connected.
- `clear_tiktok_tokens` / `clear_youtube_tokens` now take `user_id` and mark DB rows disconnected; `_merge` no longer lets a stale DB row override cleared YT/TT tokens.

### 2026-12-18 — Dashboard Channel links: real YT + TikTok

- TikTok was still `@testcrashout`; set `TIKTOK_USERNAME=crashout.fand` (local + live).
- YouTube had no handle; added `YOUTUBE_CHANNEL_ID=UCxh7cCqu-Z1zA_1HPCXD8jA` and Channel button → `youtube.com/channel/...`. Public insights lookup prefers channel id over handle.
- Synced `channel_metrics.py` / `config.py` to live and restarted `crashout.service`.

### 2026-12-18 — Dashboard Social Growth: remove timeframe filter

- Removed Last 24 Hours / 7 Days / 30 Days switcher + `setTimeframe` JS from Channel Performance & Social Growth; cards show a single metrics block. Live Tracking badge kept.

### 2026-12-18 — Live YOUTUBE_API_KEY synced for dashboard card

- Confirmed local `.env` already had Data API key; wrote same `YOUTUBE_API_KEY` into live `/var/www/Crash_Out/.env` and restarted `crashout.service`. Dashboard insights still need GCP redirect URIs + channel `@handle` / Connect.

### 2026-12-18 — Client GCP steps include dashboard YT insights

- Extended `docs/CLIENT_OAUTH_LOCAL_REDIRECTS.md` §1b: enable YouTube Data API v3, create/restrict API key (`YOUTUBE_API_KEY`), set `@handle`, optional `youtube.readonly` for OAuth `mine=true` fallback. Card uses public `channels.list` stats (views/subs/videos).

### 2026-12-18 — YouTube live `redirect_uri_mismatch` check

- Verified live `/var/www/Crash_Out/.env` already has production redirects:
  `YOUTUBE_PUBLISH_REDIRECT_URI` / `TIKTOK_REDIRECT_URI` / `INSTAGRAM_REDIRECT_URI` → `https://admin.crashout.tv/oauth/.../callback`.
- Runtime `build_youtube_auth_url()` sends `redirect_uri=https://admin.crashout.tv/oauth/youtube/callback` — env is not the mismatch source.
- Local harden: `_local_callback_uri` derives public callback from request when `.env` still has localhost; `YOUTUBE_OAUTH_WEB_CLIENT` + `.env.example` + `CLIENT_OAUTH_LOCAL_REDIRECTS.md` document the production URI.
- Remaining action (Google Console, not server `.env`): add `https://admin.crashout.tv/oauth/youtube/callback` (+ origin `https://admin.crashout.tv`) on the OAuth Web client.

### 2026-12-18 — Instagram App ID/Secret prefilled (masked)

- Settings Instagram form prefills **App ID** and a **masked App Secret** from the active DB account / config; both remain editable.
- Saving with the masked secret (or blank) keeps the existing Fernet-encrypted secret; a new paste replaces it. Access token optional when one is already saved.

### 2026-12-18 — Social accounts DB + Settings credential UI

- **Review:** Vidu/OpenAI/Telegram already Fernet-encrypted in `user_settings`; YT/TT/IG publish tokens were plaintext `.env` only; `episodes`/`pitches`/`scripts` tables exist but live state still uses JSON files.
- **New migration `008`:** `social_accounts` (encrypted client/app tokens per platform, multi-account, `is_active`) + `publish_jobs` (Gate 4 history).
- **Store:** `app/publish/account_store.py` — upsert/list/activate/delete + `.env` bootstrap; applied on login via `apply_user_credentials_to_config`.
- **Settings UI:** Instagram Add/update form (App ID, Secret, token, User ID) + account list (Set active / Delete) — clients manage without server `.env`.
- **Follow-ups:** wire `episodes.payload` on save; Agent 0 keys (News/Reddit) into Settings if clients need them; AWS stays infra `.env`.

### 2026-12-18 — Instagram Disconnect + live dashboard channels

- Instagram Disconnect stuck Connected because `instagram_is_connected()` auto-true while SUAT remained; now flag-only (`INSTAGRAM_PUBLISH_CONNECTED`), Disconnect clears flag (+ `os.environ`).
- Dashboard Channel links no longer hardcode `@crashout_series` / `crashout_tv`; use live handles / `YOUTUBE_CHANNEL_HANDLE`, `TIKTOK_USERNAME`, `INSTAGRAM_ACCOUNT_USERNAME`.
- Removed fake inflated social mock numbers; cards use live YT/TT/IG APIs when connected, else zeros + correct profile URL.

### 2026-12-17 — Live pull master (Instagram poll fix)

- Fast-forward `/var/www/Crash_Out` `dc335a2` → `dd0f086`; restarted `crashout.service` (active).

### 2026-12-17 — Instagram container poll fix

- Local publish failed at poll with `Invalid parameter` because GET container used `fields=id,status_code,status,video_status`. Meta only allows `status_code` — updated `_poll_container` accordingly and richer Graph error messages.

### 2026-12-17 — Live pull master (Instagram)

- Fast-forward `/var/www/Crash_Out` `9cf05a0` → `dc335a2` (includes `ac95439` Instagram live publish + insights).
- Synced `INSTAGRAM_*` SUAT keys into host `.env` (redirect `https://admin.crashout.tv/oauth/instagram/callback`); restarted `crashout.service`.

### 2026-12-17 — Live: remove Docker, run on host

- Stopped/disabled Docker + containerd; app no longer runs in `crashout-app`.
- Installed host **PostgreSQL 18 + pgvector**; restored `crash_out` from `/tmp/crash_out.dump` (PG 16 dump → 18; 13 tables, 1 user, 222 pitches).
- Recreated `/var/www/Crash_Out/venv` (Python 3.14), installed deps, set `DATABASE_URL` → `127.0.0.1:5432/crash_out`, cleared Temporal host (in-process worker).
- Enabled `crashout.service` → uvicorn `app.main:app` on `0.0.0.0:8000`. Verified `/login` → 200, `/` → 303.
- Disk ~75% used (~1.7G free on 6.7G root). Docker packages may still be installed but daemon is disabled; purge later if more space needed.

### 2026-12-17 — Live code sync (master → container)

- Host git was already `master` @ `9cf05a0` (= `origin/master`); container still had older baked-in `app/`.
- Synced host `app/`, `migrations/`, `run.py`, `docker/app-entrypoint.sh` into `crashout-app` via `docker cp` (disk too tight for full image rebuild) and restarted.
- Verified Telegram multi-recipient Settings UI + `parse_telegram_chat_ids` present in container; Temporal connected; `/` → 303.

### 2026-12-17 — Live `.env` Gate 4 + Telegram sync

- Patched host `/var/www/Crash_Out/.env` (backup `.env.bak.premerge.*`) and recreated `crashout-app` with `--env-file`.
- Synced Telegram fallback (`TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID`) from local (already matched live).
- Set `YOUTUBE_PUBLISH_PRIVACY=public`.
- Set production OAuth redirects: `https://admin.crashout.tv/oauth/youtube/callback` and `…/oauth/tiktok/callback`.
- Added missing Gate 4 YouTube/TikTok client + token keys so redirects are usable on live.
- Verified container env + app boot (Postgres schema OK, Temporal connected, `/` → 303).

### 2026-12-17 — Dockerize Crash Out app

- Added `Dockerfile` + `.dockerignore` + `docker/app-entrypoint.sh`; `app` service in `docker-compose.yml`.
- Central `app/media/ffmpeg_bin.py` prefers system/`FFMPEG_PATH`; image uses static ffmpeg and uninstalls `imageio-ffmpeg`.
- Live: built `crashout-app:latest`, runs on `crashout-network` with volumes for `outputs/` `characters/` `assets/` `temp/`.
- Entrypoint rewrites `localhost` → `crashout-postgres` / `crashout-temporal` (container DNS). Host `venv` removed; `crashout.service` disabled.
- Note: host Docker has no Compose v2 plugin — app started via `docker run` (compose file still source of truth for local/full stack).

### 2026-12-17 — Drop Temporal Web UI (disk)

- Removed `temporal-ui` service from `docker-compose.yml` (kept `temporal` + `postgres` only).
- Live: stopped/removed `crashout-temporal-ui` and `temporalio/ui:2.26.2` image; Temporal gRPC (`:7233`) stays.

### 2026-12-17 — Telegram multi-recipient + bot swap

- Validated Settings Telegram connect: saving a new Bot Token overwrites `telegram_bot_token_enc` (old bot no longer used for that user’s push alerts).
- Fixed Auto-Detect Chat ID so a pasted token is persisted with the detected chat ID (previously only chat ID was saved, leaving the old bot active).
- Chat ID field supports **comma-separated recipients**. Test / live pushes fan out per ID (not as one invalid `"id1, id2"` string).
- Auto-Detect hardened: merges form + saved + **all** chats from `getUpdates` (never replaces). Restores a wiped client ID if their bot message is still in Telegram updates.
- Test push now **fails on partial delivery** (shows which Chat ID failed). Usual cause: 2nd user never pressed Start on this bot.
- Save normalizes recipient list and toasts the recipient count.
- Settings UI split into **Client Chat ID** + **Team / Extra Chat ID(s)** (merged on save). Migration `007` widens `telegram_chat_id` to TEXT.
- Telegram status is one horizontal row: Token on file → masked token → Clear Bot Token; Chat ID(s) → ID chips with ×. Clear token / remove ID use in-app `app-confirm` dialogs (not browser confirm).
- Single **Chat ID(s)** input + **Save** (replaces separate Client / Team fields); typed IDs merge into existing chips.
- Settings POSTs use PRG redirects (`?toast=`) so refresh no longer shows the browser “resubmit form” alert; toast query is cleaned after load. Vidu/OpenAI clear keys also use in-app confirm.
- Settings copy no longer hardcodes `@CrashhOut_bot`; works with any BotFather bot.
- Note: server `.env` `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` still act as fallback (and Agent 0 pitch dispatch); clear/update those on the host if the old bot must stop everywhere. Needs deploy to affect `admin.crashout.tv`.

### 2026-12-17 — Instagram live publish + dashboard insights

- Live Reels publish: `app/publish/instagram.py` (S3 HTTPS `video_url` → container → poll → `media_publish` on `graph.facebook.com`).
- Gate 4 treats Instagram as live-required; Settings Connect verifies SUAT; Disconnect clears token + flag.
- Dashboard Instagram Reels card uses live Graph insights when credentials exist (`instagram_insights.py`); YT/TT stay mock until wired.
- Env: corrected `INSTAGRAM_USER_ID`, sectioned `.env` / `.env.local`, `.env.production.example`.

### 2026-12-17 — Instagram Unified Login env + local/prod split

- Validated Meta SUAT (`SYSTEM_USER`) for `@crashout.fans`: scopes include `instagram_basic`, `instagram_content_publish`, `instagram_manage_insights`.
- Corrected `INSTAGRAM_USER_ID` typo (`…708…` → `17841470685707454` via `me/assigned_instagram_accounts`).
- Reorganized `.env` / `.env.local` section-wise with `# DIFFERENT IN PRODUCTION` notes on redirect/DB/Temporal keys; added `.env.production.example` + Instagram keys in `.env.example` / `config.py`.

### 2026-12-16 — YouTube Shorts upload privacy

- Gate 4 YouTube uploads defaulted to `privacyStatus=private`; now default **`public`** via `_youtube_privacy_status` + `YOUTUBE_PUBLISH_PRIVACY=public` (`.env` / `.env.example`). Override with `private` or `unlisted` if needed. Already-uploaded private videos stay private until changed in YouTube Studio.

### 2026-12-14 — Publishing status tabs + Settings connect

- Gate 4 shows four status tabs (YouTube / TikTok / Instagram / Shopify) with Connected (green) / Disconnected (red) only.
- Connect / Disconnect live under **Settings → Publishing connections** (`/settings#publishing`).

### 2026-12-14 — Work history duplicate episode rows

- `_studio_queue_cards` / `_work_history_cards` now keep one row per episode id when multiple catalog items resolve to the same episode (e.g. #18 appearing twice).

### 2026-12-14 — Work history duplicate episode rows

- `_studio_queue_cards` / `_work_history_cards` now keep one row per episode id when multiple catalog items resolve to the same episode (e.g. #18 appearing twice).

### 2026-12-14 — Work history duplicate episode rows

- `_studio_queue_cards` / `_work_history_cards` now keep one row per episode id when multiple catalog items resolve to the same episode (e.g. #18 appearing twice).

---

## 1. Overall project status

Crash Out is a working **FastAPI + Jinja/HTMX HITL studio** that runs a multi-agent pipeline for ~55s vertical (9:16) satirical micro-dramas.

| Layer | Status |
|---|---|
| Agent 0 Trend Research (Layer B → A; Layer C removed) | Live — US-first ingest, friction pitches, mockup board, Work History |
| Gateway 1 Concept / Pitch approval | Live — multi-pitch per signal, New Pitch + View Pitch modal |
| Agent 1 Scriptwriter (5× ~11s clips) | Live — OpenAI + heuristic fallback; background `script_job` queue |
| Gateway 2 Script & Vidu prompt review | Live — QA ratings, merch hook card, structured scene prompts |
| Agent 2/3 Vidu Q4 `reference2video` + FFmpeg merge | Live — credit-safe resume, kinetic captions, master stitch |
| Gateway 3 Master video review | Live — Gate 3 no longer auto-publishes to Episodes library |
| Agent 4 Merch / social drafts | Live — Studio Gate 4 UI enabled (episode preview, YT/TT/IG approve, Shopify tab) |
| Agent 5 Guerrilla seeding drafts | Draft packages ready; Studio Gate 5 still locked (“coming soon”) |
| Agent M orchestrator + incidents / HITL pager | Live |
| Auth / settings / credits sidebar | Live — SQLite credentials; Vidu + OpenAI usage panels |
| Fallback-first (no OpenAI / no Postgres / no S3 / no Temporal) | Enforced across agents & studio |

**Episode shape (current):** 5 scenes × ~11s (~55s), ≤3 speaking characters per clip (Vidu `sounds` cap), prompts hard-capped at **2000 chars**, resolution default **540p**, native Vidu audio (no separate TTS).

**Storage:** episode folders under `outputs/episodes/ep_<id>_<Title>/`; character refs in `characters/`; height chart in `assets/height-ref.png`; text archives under `temp/episodes/` (gitignored). Runtime `characters/library.json` is not tracked — seed is `characters/library.seed.json`.

---

## 2. Code structure (current)

```
Crash_Out/
├── run.py                      # Uvicorn entry
├── requirements.txt / .env.example
├── AGENTS.md                   # Agent roles + coding conventions
├── assets/                     # intro/outro bumpers + height-ref.*
├── characters/                 # 9:16 PNG refs, voice MP3s, library.seed.json, sources/
├── docker/ + migrations/       # Postgres init + SQL migrations
├── docs/                       # PRODUCT / ARCHITECTURE / SESSION_STATE / JD
├── outputs/                    # Episode media (gitignored)
├── temp/episodes/              # Pitch/script text archives (gitignored)
├── tests/
└── app/
    ├── main.py                 # FastAPI app, /api/* render/merge
    ├── ui.py                   # HITL Hub routes (~5.4k lines — largest surface)
    ├── config.py / paths.py / state.py / db.py
    ├── agents/                 # agent_0, agent_1, agent_4, agent_5, agent_m
    ├── core/                   # personas, prompts, vidu_guardrails, catalog
    ├── engines/                # vidu_engine, mock_engine, credits, factory
    ├── studio/                 # generation, worker, script_job, characters, export, qa
    ├── trends/                 # Agent 0 pipeline, sources A/B, friction, research UI
    ├── media/                  # merger, captions, browser_mp4
    ├── infra/                  # temporal, openai_usage, storage, notifications
    ├── auth/                   # users, sessions, middleware
    ├── templates/ + static/    # Jinja partials, CSS, JS
```

### Hot modules (by size / change frequency)

| Module | Role |
|---|---|
| `app/ui.py` | Studio stages, Trend Research, approvals, credits, characters UI |
| `app/agents/agent_m_orchestrator.py` | HITL orchestration, QA, incidents |
| `app/core/prompts.py` | Fixed 7-section Vidu prompt builder (≤2000) |
| `app/agents/agent_1_scriptwriter.py` | 5-clip scripts + pitch fidelity + cast_behavior |
| `app/engines/vidu_engine.py` | Vidu API, retries, prompt send path |
| `app/studio/worker.py` | Background scene jobs, credit-safe resume |
| `app/studio/characters.py` | Library craft → Vidu cast/behavior lines |
| `app/trends/*` | Ingest, cluster, friction, research board cache |

### Pipeline (HITL)

```
Agent 0 → Gate 1 (pitch) → Agent 1 → Gate 2 (script/prompts)
  → Vidu scenes + FFmpeg master → Gate 3 (video)
  → Agent 4 → Gate 4 → Agent 5 → Gate 5 → Episodes library
```

---

## 3. Cumulative summary (foundation → now)

Condensed history of what landed before the rolling 7-day window. Fine-grained dated bullets from Nov–early Dec were cleared from this file on 2026-12-10; git history remains the source of truth for those commits.

### Foundation (Nov 2025 – early POC)
- FastAPI HITL Hub (Dashboard / Studio / Episodes / Characters) with staged gateways.
- Vidu Q4 Preview only (`reference2video` / `img2video`), native audio, 9:16; mock engine fallback.
- Episode-scoped outputs + per-episode `episode.json`; FFmpeg merge to master MP4.
- Character library (Gary / Linda / Chris / Chloe) with voice direction tags (not TTS).
- Agents 4–5 draft packages (no live social publish).
- Auth, settings, credits ledger, generation queue, clip history/restore, export ZIP.

### Agent 0 & research board
- Friction-intersection engine: Layer B (youth/social) first, then Layer A (US news); Layer C removed.
- Embeddings + cosine dedupe (pgvector when available; heuristic/Jaccard fallback).
- Top friction pitches → Gate 1; APScheduler + optional Telegram; Trend Research UI + mockup jobs.
- US-only topic preference; board cache refresh; Story Match heuristics preferred on request path.

### Agent 1 & script package
- Evolved from fixed PDF / 4-beat HOA script → **5-scene episodic** (~11s each) with OpenAI generation.
- Structured JSON → Vidu prompts; wardrobe/set continuity; merch punchline from pitch hook.
- Background `script_job` (non-blocking approve); EVAL QUALITY parameters; live OpenAI QA ratings.
- Dual SoT: Library PNG (visual) + Library craft/psych fields (non-visual behavior).
- `temp/episodes/` text archives for approved pitches / scripts / prompts.

### Vidu / video pipeline
- Concurrent scene render; kinetic captions burned onto clips; credit balance monitoring + alerts.
- Credit-safe resume (prefer on-disk clips / backups before re-spend).
- Prompt budget **2000 chars**; anti-artifact locks (cartoon-only, anatomy, phone screens, props).
- Gate 3 reviews master without auto-publishing; production statuses include `review`.
- Height reference chart for cast scale; speaker-only refs (≤3 voices).

### Agent M / ops / UX
- Orchestrator telemetry, incidents, HITL pager with session-persisted pagination.
- Sidebar credit polling; OpenAI usage tracking; character library seed split for clean deploys.
- Responsive sidebar (hamburger ≤980px); brand art; Studio as in-progress home, Episodes = finished only.

---

## 4. Last 7 days (2026-12-04 → 2026-12-11)

Heaviest churn: `prompts.py`, `agent_1_scriptwriter.py`, `ui.py`, `characters.py`, `worker.py`, captions/CSS/JS, Trend Research.

### 2026-12-11 — Height-chart wall lines + cloned camera/gestures

**Bugs:** Vidu painted faint horizontal ruler lines from `assets/height-ref.png` onto set walls. Camera framing / cuts / gestures followed the same Wide→OTS ladder and stamped poses across episodes.

**Fix**
- Strip height-chart ruler lines on save/rebuild (`strip_height_chart_ruler_lines`); regenerated PNG + Vidu JPG.
- Style + height-ref binding + set bible ban ruled/grid/height-chart lines on walls.
- Episode-seeded framing + camera-footer pools (no fixed S1–S5 ladder); gesture variant pools per cast.
- Agent 1 instructions require fresh coverage/gesture mixes per episode.

Files: `app/studio/character_media.py`, `app/core/prompts.py`, `app/core/personas.py`, `app/studio/characters.py`, `app/agents/agent_1_scriptwriter.py`, `assets/height-ref.*`

### 2026-12-11 — Full episode no longer shows sibling/stale masters while clips render

**Bug:** Animation stage could show **Full episode → Ready** with another episode’s merged MP4 while the current episode’s scene clips were still at “Rendering…”.

**Root cause:** `_hydrate_renders_from_siblings` copied sibling `scene_videos` / `merged_video_url`, and `_resolve_master_video` / `_attach_local_renders` accepted title-only legacy folder collisions without ownership checks. Ready badge also lit from `ep.scenes_merged` alone.

**Fix**
- Master / scene attach only accept paths owned by this episode (`media_belongs_to_episode`).
- Sibling hydrate copies script/merch only — never MP4s or merge URLs.
- Full episode panel stays Pending/Assembling until all clips of **this** episode are ready; Ready requires `all_clips_ready` + owned master.
- Generate Video / Generate all clears foreign/stale masters before queueing.

Files: `app/ui.py`, `app/templates/partials/master_video_panel.html`

### 2026-12-11 — Multi sticky corner toasts (pitch + script)

- `#toast-host` is a stack: Create Pitch / New Pitch shows sticky **Creating Pitch…** until ready/error; Approve Pitch keeps sticky **Generating Script…**.
- Both can show at once (side-by-side on wider screens, stacked on narrow) — script no longer blocks pitch sticky.
- `showInAppToast(..., { stickyKey })` paints per-slot elements (`#toast-pitch`, `#toast-script`) plus ephemeral `#toast`.

Files: `app/static/js/ui.js`, `app/static/css/app.css`, `app/templates/partials/toast.html`, `toast_oob.html`

### 2026-12-11 — Pitch Fidelity + Meaningful Climax hardening

**Root cause:** POSSIBLE STORYLINE was clipped via first-clause `_clean_roster_field(..., max_len=520)`, so mid-beats and climax objects never reached Agent 1. Soft QA also did not retry when mid-nouns/climax were missing from dialogue.

**Fixes (Vidu section order/budgets unchanged)**
- `_fit_story_field`: keep whole sentences up to high safety ceilings (storyline **2500**, involvement **2000**, comedy/potential **1600**) so typical Agent 0 cards pass through whole; name/merch caps raised to 240/160.
- Stronger EVAL 5/13 + APPLY (plant climax early; S4 speaks climax object; ≥2 mid-nouns in S2–S4).
- `fidelity_gap_message` soft retry before accept (dialogue-only; final attempt may still ship).
- Noun heads expanded (hood/cape/fan/bot/demo/salon/…); FIX PREVIOUS uses fitted gap text.

**Live check:** Create Pitch `I Wasn't Acting` → Agent 1 script **10/10**, fidelity gap none, ≥2 mid-nouns + director’s cut climax spoken (`scratch/loop_runs/fidelity_single_20261211_125001.json`).

Files: `app/agents/agent_1_scriptwriter.py`, `scratch/single_pitch_fidelity.py`, `scratch/pitch_script_loop.py`

### 2026-12-14 — YouTube OAuth client from .env only

- Non-secret OAuth metadata in `YOUTUBE_OAUTH_WEB_CLIENT`; `client_id` / `client_secret` from `.env` only (GitHub push protection).
- Removed root `client_secret_*.json` and `secrets/youtube_client_secret.json`.

### 2026-12-14 — OAuth local redirects + TikTok PKCE

- TikTok authorize now sends PKCE (`code_challenge` / S256); verifier cookie used on token exchange.
- OAuth start mirrors browser host for `localhost` vs `127.0.0.1` local callbacks.
- Client steps: `docs/CLIENT_OAUTH_LOCAL_REDIRECTS.md` (YouTube `redirect_uri_mismatch`, TikTok Login Kit URIs).

### 2026-12-14 — Gate 4 connection bar (4 platforms)

- Status bar lists only YouTube, TikTok, Instagram, Shopify with Connected / Disconnected.
- YT/TT show Connect when client is configured but OAuth is incomplete. IG/Shopify stay Disconnected until live APIs are wired.

### 2026-12-14 — YouTube / TikTok: live-only (no dummy)

- `publish_channel()` never dummy-succeeds YouTube Shorts or TikTok; missing OAuth/master video raises and UI shows failure.
- `PUBLISH_MODE` only affects Instagram/Shopify stubs.
- Overlay copy: live pipeline vs stub handoff. Files: `app/publish/service.py`, `ui.js`, `stage_4.html`, `.env.example`.

### 2026-03-14 — Gate 4 publishing backend (checkable)

- Full A4 publish stack under `app/publish/`: YouTube resumable upload, TikTok FILE_UPLOAD (direct→inbox fallback), IG/Shopify stubs.
- OAuth: `/oauth/youtube/start|callback`, `/oauth/tiktok/start|callback` (tokens → `.env`).
- Gate 4 UI shows Connect buttons + per-card result notes.
- `POST /ui/publish/run/{channel}` calls `publish_channel()` (YT/TT live; IG/Shopify stub).
- Per-card Approve → Publish → Authorize when all published.

### 2026-03-14 — YouTube + TikTok publishing credentials (local)

- Stored Gate 4 OAuth app credentials in gitignored `.env` + `secrets/youtube_client_secret.json`.
- Config keys: `YOUTUBE_PUBLISH_*`, `TIKTOK_CLIENT_*` / token placeholders; helper `app/publish/credentials.py`.
- Client secret JSON + `client_secret*.json` gitignored. **No account passwords stored** (OAuth only).
- Still need one-time channel OAuth to fill refresh/access tokens before live upload.

### 2026-12-11 — Gate 4 Publishing UI: sequential layout

- Flow: Social (YT/TT/IG) → Shopify card → header Authorize (no bottom authorize block / no episode preview).
- Card polish: darker field labels, trimmed fields (no Schedule / Sound / disclosure), pitch-only YT title.
- Shopify card restructured to match social cards (header / mockup+details / approve).
- Dummy Authorize: overlay steps through YT→TT→IG→Shopify→Complete, then Gate 4 approve + complete banner.
- TEMP reset icon before Authorize (`POST /ui/publish/reset`) clears approvals / rolls back Gate 4 for UI re-test.
- Files: `stage_4.html`, `app.css`, `ui.js`, `agent_4_publisher.py`, `ui.py`.

### 2026-12-11 — Client PDF: Social Publishing API enablement

- Added client handoff PDF for enabling YouTube Shorts, TikTok, and Instagram Reels APIs (steps, credentials checklist).
- Removed ownership-split section; product status renumbered to §6.
- Generator: `scratch/make_social_api_pdf.py` → `docs/SOCIAL_API_ENABLEMENT.pdf`.

### 2026-12-11 — Trend Research: Create Pitch only once per topic

- **Create Pitch** only when a topic has no Studio episode yet (fresh after Mockup / scheduler).
- Once Create Pitch / Approve has created an episode (including after script generation), the detail CTA stays **View Pitch**; **New Pitch** appears after Gate 1 approval.
- Button mode now hydrates from linked episodes (not only the in-memory pitch cache), so reloads / script completion no longer flip back to Create Pitch.
- Approve Pitch HX-Trigger + JS force View + New Pitch immediately.

Files: `app/ui.py`, `app/trends/research_ui.py`, `app/static/js/ui.js`

### 2026-12-11 — Agent 4 Publishing & Merchandising Studio UI

**Enabled Gate 4 in Studio**
- Removed stage 4 from `DISABLED_STAGES` (A5 seeding remains locked).
- `workspace.html` now renders `stage_4.html` instead of `stage_locked.html`.

**Complete Gate 4 UI**
- Full episode preview reuses the master 9:16 player.
- Tabbed layout: **Social platforms** | **Shopify**.
- Per-channel Approve for YouTube Shorts, TikTok, Instagram Reels + Shopify listing approve.
- Final **Authorize publish** requires all four approvals; then drafts Agent 5 seeding (A5 UI still coming soon).
- Theme-matched tabs/cards/pills using existing Space Grotesk / DM Sans / brand tokens.

**Persistence**
- `Episode.publish_approvals` tracks `youtube_shorts` / `tiktok` / `instagram_reels` / `shopify`.
- New HTMX route: `POST /ui/publish/approve/{channel}`.

**Key files:** `app/ui.py`, `app/state.py`, `app/main.py`, `app/templates/partials/stages/stage_4.html`, `app/templates/partials/workspace.html`, `app/static/css/app.css`, `docs/SESSION_STATE.md`

### 2026-12-11 — Single local debug archive path (match UI folder)

- `temp/episodes/` debug dumps are local-only (gitignored): **one folder + one overwritten `.txt` per episode**, keyed to Studio `output_folder` / UI title.
- No more `Name (2).txt` versioning; sibling `ep_<id>_*` folders from title renames are pruned on write.
- Agent 1 archive write uses `state_manager` episode (not a title-only namespace) so paths stay aligned with UI.
- Consolidated `Frizz at the Deep End` → `temp/episodes/ep_1796970744_EP_2026-Dec-11 (2)/EP_2026-Dec-11 (2) - Frizz at the Deep End.txt`.

Files: `app/studio/episode_text_archive.py`, `app/agents/agent_1_scriptwriter.py`

### 2026-12-11 — Agent 1 quality loop (pitch-derived nouns, no Vidu structure change)

**Fixes (dialogue/prompt fill only — Style→Refs→Cast behavior→Lock→Dialogue→Camera→SFX unchanged, ≤2000)**
- Prop-lock sanitizer: word-boundary connectors so `hands`/`handles` no longer become `h s` / `h les`.
- Mid-storyline nouns extracted from THIS pitch (`extract_pitch_story_anchors`) and injected into the user prompt — dropped hardcoded kiosk/voucher/non-entrant checklist.
- Lexicon ≤1 use/character/episode; vary prop_lock/pace/cast_behavior per scene; ban stamped Refusal/Voucher/Upgrade titles unless in pitch.
- S5 merch: forbid `HOOK: explanation` colon-label; soft rewrite via `rewrite_merch_colon_label`.

**Loop test (same UI Create Pitch → Agent 1 flow)**
- 10 diverse topics → 10/10 scripts ok, avg score **9.6** (`scratch/loop_runs/loop_20261211_114116.json`).
- Remaining flaws (3 merch-label + 1 noisy mid-noun eval) fixed and retested **4/4 clean @ 10/10** (`scratch/loop_runs/retest_failed.json`).

**Key files:** `app/core/prompts.py`, `app/agents/agent_1_scriptwriter.py`, `scratch/pitch_script_loop.py`, `docs/SESSION_STATE.md`

### 2026-12-11 — OpenAI Admin Costs 429 fix (Credits 7d/30d/90d)

- Live Credits chips stampeded the org **30 req/min** Admin cap (per-window Costs+Usage, no shared cache).
- Fix: one 90d pull, disk-backed cache, slice 1d/7d/30d, global 429 backoff, skip Usage after Costs rate-limit.
- Follow-up (live HTTP 400): Completions Usage max `limit=31` for `bucket_width=1d` (Costs still ≤180). Split per-endpoint caps; page Usage for 90d (≤3 pages).
- Key file: `app/infra/openai_usage.py` (cache → `outputs/openai_admin_live_cache.json`).
- Live pull recorded: master → `6c82fc8`; Usage-limit follow-up still local until commit/deploy.

### 2026-12-11 — OpenAI Admin Costs 429 fix (Credits 7d/30d/90d)

- Live Credits chips were each calling Costs + Usage with wrong pagination (`limit` capped at 31; API allows 180), so 90d alone used up to ~6 Admin HTTP calls; switching 7→30→90 stampeded the org **30 req/min** cap.
- Fix: one 90d pull (≤2 HTTP calls), disk-backed cache shared across workers, slice 1d/7d/30d from daily series, global backoff after HTTP 429, skip Usage when Costs already rate-limited.
- Key file: `app/infra/openai_usage.py` (cache → `outputs/openai_admin_live_cache.json`).

### 2026-12-10 — Vidu prompt SoT + New Pitch UX + height refs

**Vidu prompt architecture**
- Fixed **7 sections every scene**: Style → Refs → Cast behavior → Lock → Dialogue → Camera → SFX (≤2000; no mid-string `…` truncation; whole-clause drops only).
- AI owns `prop_lock` / `pace` / `camera_footer` / `cast_behavior`; Cast behavior = non-visual craft only (gestures stay in dialogue actions).
- Natural beat-driven cameras (no stamped “Medium upper-body”); simple props; energetic but Vidu-safe gestures.
- Refs = script speakers only (≤3); no outfit text / Action section in prompt; global Camera footer.
- Stronger mid-storyline pitch fidelity in S2–S4 via in-line noun swaps (no extra lines / no structure change).
- Agent 1 system prompt budget ~2900–3000 tokens; kinetic captions forced white.

**Characters / assets**
- Height chart: `assets/height-ref.png` (+ lean `.vidu.jpg`); Library UI modal + `POST /ui/characters/height-ref`.
- Root portraits moved to `characters/sources/`; cast hardening (no silent Gary remap); full-body refs refreshed.

**Trend Research / multi-pitch**
- New Pitch when ≥1 approved episode for the signal; spawns new episode (does not wipe prior Work History).
- View Pitch: body-mounted modal + blur; arrow nav across approved pitches; scroll lock while open.
- Approve Pitch queues Agent 1 if busy; sticky “writing script” corner toast; pitch HITL can run in parallel with script jobs.
- **Fix (live stuck load):** board cache key must stay the requested calendar day when `load_raw_items` falls back to an older scrape; also recover stale warmer locks (`refresh_started_at` / 120s). Without this, `board_cache_ready()` stayed False and Trend Research HTMX deferred poll never left “Loading today’s viral topics…”.
- Live pull recorded: master `3c0fef2` → `c9c6988` on EC2; `crashout.service` restarted (Trend Research board-cache fix live).

**Key files:** `app/core/prompts.py`, `app/agents/agent_1_scriptwriter.py`, `app/studio/characters.py`, `app/engines/vidu_engine.py`, `app/ui.py`, `app/static/js/ui.js`, `app/static/css/app.css`, `app/studio/script_job.py`, `app/studio/character_media.py`, `app/paths.py`, `app/trends/research_ui.py`, stage_0 / research modal templates.

### 2026-12-08 — Character bible depth + prompt/merch hardening + credit-safe video

- Character library fields expanded (psych profile, inner conflict, relationships, visible traits, lexicon, catchphrases) and wired into Agent 1 roster prompts.
- Dual SoT enforcement; set lock per scene (concrete nouns); cast behavior from Library non-visual craft; no Vidu-prompt truncation of cast lines.
- Merch hook stays short (`prefer_pitch_merch_hook` / verbatim pitch title — not a plot summary).
- Animation stage heading uses pitch name only (`pitch_name_only`).
- Credit-safe clip recovery in worker/UI (resume existing / restore backup before re-calling Vidu).
- Send-time prompt cap 2000; pipeline audit / flaw-fix follow-ups (Agent 0 → script → Vidu).
- Agent 1 system prompt budget clarified (~2500–2600 earlier in day; raised again on 12-10).
- Script job status shows episode name; user prompt = final pitch card fields.

**Key files:** `app/studio/characters.py`, `app/core/personas.py`, `app/agents/agent_1_scriptwriter.py`, `app/studio/worker.py`, `app/ui.py`, `app/trends/friction.py`, `characters/library.seed.json`, `app/templates/characters.html`.

### 2026-12-07 — Studio reliability + Trend Research snappiness + script backgrounding

- Script generation moved to background task; full episode auto-loads when clips finish; Generate Video skips existing clips; clip regen remasters master.
- Master merge: atomic write + corrupt-master recovery; Gate 3 no longer publishes; 11s clip duration fix; Scene 3 caption-replace fix.
- Vidu SSL/EOF retries + fuller error logging; quieter DNS/network credit failures (continued 12-10).
- Prompt path: rebuild from structured script; episode `.txt` SCRIPT = Vidu prompts; fit under ~1980 without mid-string cuts; engaging staging / fewer props / lip-sync / Chloe eye lock.
- Trend Research: heuristic Story Match primary on request path; embeddings deferred/cached; mockup busy bar; cold-load cache refresh; mockup completion resets signal detail to #1; US-only topics; searching loading bar visibility.
- Full character bios in scriptwriter prompt / archive; OpenAI embeddings used when available with heuristic fallback.

**Key files:** `app/studio/script_job.py`, `app/studio/worker.py`, `app/media/merger.py`, `app/media/captions.py`, `app/trends/research_ui.py`, `app/trends/cluster.py`, `app/engines/vidu_engine.py`, `app/ui.py`.

### 2026-12-04 — QA ratings, credits UX, cartoon locks, captions, Agent M polish

- Live OpenAI script QA ratings in UI (tag styling; Safety scoring softened; JSON-structure tag dropped).
- Agent 1 episodic structure + merch-title card; Set lock bible; wardrobe continuity; ~2k prompt trim.
- Kinetic captions backfill on single-scene paths; unlock Animation stage after single-clip generate.
- Cartoon-only asset lock (`CARTOON_STYLE_LOCK`); anti-artifact locks (phone screens, extra hands, glasses).
- Fixed prompts dropping Dialogue under 2000-char pressure; Chloe pupil ref fix; `review` production status; playable MP4 sync.
- Sidebar Available Credits polling (stop showing “Used” as Available); OpenAI Admin usage rate-limit/cache.
- Merch punchline autosizing textarea; Agent M HITL/incident layout + pager session persistence.
- Character library seed split (stop tracking runtime `library.json`); `.env.example` / `VIDU_RESOLUTION=540p` / poll timeout 1800.
- Live pulls / branch merges into `dev` + `master`; scheduler/env sync notes.

**Key files:** `app/ui.py`, `app/main.py`, `app/state.py`, `app/media/captions.py`, `app/core/personas.py`, `app/core/prompts.py`, `app/agents/agent_1_scriptwriter.py`, Agent M partials, sidebar credits panel, `characters/library.seed.json`.

---

## 5. Current known posture / follow-ups

- **Working focus:** Agent 1 ↔ Vidu prompt quality (pitch fidelity, cast behavior, ≤2000 structure) and Trend Research multi-pitch HITL.
- **Do not commit/push/deploy** unless explicitly requested (`AGENTS.md`).
- **Re-run Scriptwriter** on older episodes to pick up new JSON fields (`cast_behavior`, `prop_lock`, `pace`, `camera_footer`) and rebuilt prompts.
- **Agents 4–5** remain draft/package generators (no live publish automation in POC scope).
- **README** still has some older wording (e.g. fixed PDF script / 4 scenes) — product truth is this file + `AGENTS.md` + `PRODUCT.md`.

---

## How to update this file

After each meaningful change set, add a short dated bullet under **§4 Last 7 days** (or start a new day heading) with:

- What landed (1–5 bullets)
- Key files touched

When §4 grows past ~7–10 days, fold older days into **§3 Cumulative summary** and delete the day-level detail so this file stays readable.

Keep entries compact; link paths instead of pasting large diffs.
)