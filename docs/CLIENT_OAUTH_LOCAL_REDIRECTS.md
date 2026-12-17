# Crash Out — OAuth redirect setup (local + production)

Hi team —

We’re connecting **YouTube Shorts** and **TikTok** publishing from the Crash Out studio (Gate 4). Local connect tests hit two console/config issues. Please apply the steps below so we can finish OAuth and verify live uploads.

Our local app runs at **`http://localhost:8000`** (also use **`http://127.0.0.1:8000`** if you open the studio that way — Google treats these as different origins).

---

## 1) YouTube — Error 400: `redirect_uri_mismatch`

**Cause:** The redirect URI our app sends is not listed on the Google OAuth client.

**Exact redirect URIs our app uses (add both):**

- `http://localhost:8000/oauth/youtube/callback`
- `http://127.0.0.1:8000/oauth/youtube/callback`

**Steps (Google Cloud Console):**

1. Open [Google Cloud Console](https://console.cloud.google.com/) → project **crash-out-publishing** (OAuth Web client used by Crash Out publishing).
2. **APIs & Services → Credentials →** OAuth 2.0 Client ID (Web application).
3. Under **Authorized redirect URIs**, add the two URIs above (exact match, no trailing slash).
4. Under **Authorized JavaScript origins** (optional but recommended for local):
   - `http://localhost:8000`
   - `http://127.0.0.1:8000`
5. Ensure **YouTube Data API v3** is enabled for the project.
6. Save. Wait 1–2 minutes, then retry **Connect YouTube** in Crash Out Gate 4 while signed in as `crashoutv.series@gmail.com`.

**Also confirm:** OAuth consent screen includes scope  
`https://www.googleapis.com/auth/youtube.upload`  
(and the publishing Google account is a test user if the app is still in Testing).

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
4. Confirm scopes enabled for the app include at least:
   - `video.upload`
   - `video.publish`
5. Save. Retry **Connect TikTok** from Gate 4.

---

## 3) What we need back from you

Please reply with:

1. Confirmation that the YouTube redirect URIs (and optional JS origins) were saved.
2. Confirmation that the TikTok local redirect URIs were saved (screenshot of Login Kit redirect list is fine).
3. Whether the TikTok app is configured as **Web**, **Desktop**, or both (affects HTTPS vs localhost rules).
4. Any production callback hosts we should also register later (e.g. `https://your-domain/oauth/youtube/callback` and `…/oauth/tiktok/callback`).

Once those URIs are live, we’ll re-run Connect on Gate 4 and confirm tokens save, then do a private test publish.

Thanks
