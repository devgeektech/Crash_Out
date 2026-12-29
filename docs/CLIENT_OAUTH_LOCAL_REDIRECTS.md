# Crash Out — OAuth redirect setup (local + production)

Hi team —

We’re connecting **YouTube Shorts** and **TikTok** publishing from the Crash Out studio (Gate 4). Local connect tests hit two console/config issues. Please apply the steps below so we can finish OAuth and verify live uploads.

Our local app runs at **`http://localhost:8000`** (also use **`http://127.0.0.1:8000`** if you open the studio that way — Google treats these as different origins).

---

## 1) YouTube — Error 400: `redirect_uri_mismatch`

**Cause:** The redirect URI our app sends is not listed on the Google OAuth client.

**Exact redirect URIs our app uses (add all three):**

- `http://localhost:8000/oauth/youtube/callback`
- `http://127.0.0.1:8000/oauth/youtube/callback`
- `https://admin.crashout.tv/oauth/youtube/callback` ← **required for live Connect**

**Live server `.env` must be:**

```env
YOUTUBE_PUBLISH_REDIRECT_URI=https://admin.crashout.tv/oauth/youtube/callback
```

(`Error 400: redirect_uri_mismatch` on live almost always means the production URI is missing from the Google client, not a bad server `.env`.)

**Steps (Google Cloud Console):**

1. Open [Google Cloud Console](https://console.cloud.google.com/) → project **crash-out-publishing** (OAuth Web client used by Crash Out publishing).
2. **APIs & Services → Credentials →** OAuth 2.0 Client ID (Web application).
3. Under **Authorized redirect URIs**, add the three URIs above (exact match, no trailing slash).
4. Under **Authorized JavaScript origins** (optional but recommended):
   - `http://localhost:8000`
   - `http://127.0.0.1:8000`
   - `https://admin.crashout.tv`
5. Ensure **YouTube Data API v3** is enabled for the project.
6. Save. Wait 1–2 minutes, then retry **Connect YouTube** in Crash Out Gate 4 / Settings while signed in as the channel owner (`crashoutv.series@gmail.com`).

**Also confirm:** OAuth consent screen includes scope  
`https://www.googleapis.com/auth/youtube.upload`  
(and the publishing Google account is a test user if the app is still in Testing).

---

## 1b) YouTube — Dashboard Channel insights (views / subscribers)

The Dashboard **YouTube Shorts** card loads live channel stats from **YouTube Data API v3**.  
Publishing OAuth (`youtube.upload`) alone is **not enough** for those card numbers.

**What the card shows once configured**

- Total channel views  
- Subscribers  
- Public video count (secondary metric)  
- Correct Channel link (`youtube.com/@handle`)

*(Period growth % / engagement rate need YouTube Analytics later — not in this pass.)*

**GCP steps (same project as the OAuth client):**

1. **APIs & Services → Library** → search **YouTube Data API v3** → **Enable** (if not already).
2. **APIs & Services → Credentials → Create credentials → API key**.
3. (Recommended) Restrict the key:
   - **API restrictions** → Restrict key → **YouTube Data API v3** only.
   - Leave Application restrictions as “None” for the server, or IP-restrict to the Crash Out EC2 public IP if you prefer.
4. Send the new **API key** to the Crash Out team (or paste into Settings / server `.env` as `YOUTUBE_API_KEY=`). Do **not** commit it to git.
5. Confirm the public channel handle (e.g. `@YourHandle`) so we can set `YOUTUBE_CHANNEL_HANDLE=` on live.  
   After a successful Connect, the app often fills the handle automatically from the channel profile.

**Optional (OAuth fallback for insights without a public handle):**

On **OAuth consent screen → Scopes**, also add:

- `https://www.googleapis.com/auth/youtube.readonly`

Then reconnect YouTube once (so the new scope is granted). Upload scope stays required for Shorts publish:

- `https://www.googleapis.com/auth/youtube.upload`

---

## 2) TikTok — “Something went wrong” / `code_challenge`

**Cause:** TikTok Login Kit (desktop/local) requires **PKCE** (`code_challenge` + `code_challenge_method=S256`). We’ve updated our app to send these. Your developer portal still needs the **local redirect URI** registered.

**Exact redirect URIs to register:**

- `http://localhost:8000/oauth/tiktok/callback`
- `http://127.0.0.1:8000/oauth/tiktok/callback`

**Steps (TikTok for Developers):**

1. Open [TikTok for Developers](https://developers.tiktok.com/) → the Crash Out Login Kit / Content Posting app.
2. Add / open **Login Kit** (and **Content Posting API** if not already).
3. In Login Kit **Redirect domain / Redirect URI** settings, add both local URIs above.  
   - For local HTTP testing, use a **Desktop / localhost** redirect entry if the portal separates Web (HTTPS-only) vs Desktop.  
   - If the portal only allows HTTPS for Web, either enable localhost/desktop redirects or share an HTTPS staging callback and we’ll point `TIKTOK_REDIRECT_URI` at that.
4. Confirm scopes enabled for the app include:
   - `user.info.basic`
   - `video.upload`
   - `video.publish`

   `TIKTOK_SCOPES` must list only scopes approved on the app. Add `user.info.profile` and `user.info.stats` (dashboard followers / likes / video count) only after TikTok approves them.
5. **Sandbox only:** add the creator TikTok account under **Target users** (Sandbox → Target users). Until that account is listed, Connect will hang or fail for that login — everything else in Crash Out can be configured first.
6. Save. Retry **Connect TikTok** from Settings → Publishing (local or https://admin.crashout.tv).

---

## 3) What we need back from you

Please reply with:

1. Confirmation that the YouTube redirect URIs (and optional JS origins) were saved.
2. Confirmation that **YouTube Data API v3** is enabled + the new **API key** (for dashboard insights).
3. The channel’s public **@handle** (if known).
4. Confirmation that the TikTok local redirect URIs were saved (screenshot of Login Kit redirect list is fine).
5. Whether the TikTok app is configured as **Web**, **Desktop**, or both (affects HTTPS vs localhost rules).

Once those URIs + API key are live, we’ll re-run Connect on Gate 4, confirm tokens save, verify the Dashboard YouTube card shows live stats, then do a private test publish.

Thanks
