# Crash Out — Instagram Connectivity Guide

Client guide for connecting Instagram Professional accounts to Crash Out publishing (Gate 4 Reels).

The Meta app (**Crash Out**) lives in the client’s Meta for Developers account. Clients manage testers and tokens there, then save credentials in Crash Out **Settings → Publishing connections** (encrypted in the database — no server `.env` access required).

While the Meta app stays **Unpublished / Development**, only Instagram accounts added as **Instagram Testers** can be used.

---

## Prerequisites

1. Instagram account must be **Professional** (Creator or Business).  
   - Instagram app → Profile → ☰ → **Settings** (or **Settings and activity**) → **Account type and tools** → **Switch to professional account** (if not already).
2. Access to [Meta for Developers](https://developers.facebook.com/) with the **Crash Out** app.
3. Access to Crash Out admin (e.g. `https://admin.crashout.tv`) → **Settings**.

---

## Step 1 — Add the Instagram account as an Instagram Tester (Meta)

Do this in **Meta for Developers** for every Instagram account you want Crash Out to publish to.

### 1.1 Open the Crash Out app

1. Go to [https://developers.facebook.com/apps](https://developers.facebook.com/apps/).
2. Sign in with the Meta account that owns the **Crash Out** app.
3. Open the **Crash Out** app from **My Apps**.

### 1.2 Open App roles → Instagram Testers

1. In the left sidebar, open **App roles**.
2. Click **Roles** (not **Test users** — those are fake Facebook accounts and are not used here).
3. Select the **Instagram Testers** tab.

### 1.3 Add the Instagram account

1. Click **+ Add People** (or **Add**).
2. Under roles, choose **Instagram Tester**  
   (listed under *Additional roles for this app* — not Administrator / Developer / Tester / Analytics User).
3. Enter the Instagram **@username** of the Professional account (or select the person Meta asks for if it searches Facebook profiles linked to that IG).
4. Confirm / send the invite.
5. The **Instagram Testers** table should show the account as **Pending** (or similar) until accepted.

### 1.4 Accept the tester invite in Instagram

The invite must be accepted on the Instagram side or token generation will fail.

1. Open Instagram (mobile app or [instagram.com](https://www.instagram.com/)) while logged into the **same** Professional account.
2. Go to **Profile → ☰ → Settings** (wording may vary: **Settings and activity** / **Settings and privacy**).
3. Open **Website permissions** / **Apps and websites** (or search settings for **Tester**).
4. Open **Tester invites** (or **Invites**).
5. Find the invite from the **Crash Out** Meta app → tap **Accept**.

### 1.5 Confirm in Meta

1. Return to Meta → Crash Out → **App roles → Roles → Instagram Testers**.
2. Status should no longer be pending (accepted / active).
3. You can now generate an access token for this account (Step 2).

**Notes**

- Repeat Step 1 for each Instagram account you plan to publish from.
- Keep the Meta app **Unpublished** for client-owned tester accounts; App Review is only needed later if *external* users must Connect their own Instagram accounts.
- Do **not** use **App roles → Test users** (Facebook test users). That path is unrelated and may show errors such as “create test users is disabled.”

---

## Step 2 — Generate the access token and copy credentials (Meta)

1. In the Crash Out app, open **Use cases** / **Instagram** → **API setup with Unified login**  
   (exact sidebar label may be under the Instagram / Unified login customization flow).
2. Expand **Generate access tokens**.
3. Find the Instagram account you added as tester (e.g. `@yourbrand`).
4. Click **Generate token**, complete login / permission approval for that account.
5. Copy and keep safely:

| Value | Where you’ll paste it |
|--------|------------------------|
| Access token | Crash Out → Access token (SUAT) |
| Instagram User ID | Crash Out → Instagram User ID |
| Username (@handle) | Crash Out → Instagram username |
| App ID | Crash Out → App ID |
| App Secret | Crash Out → App Secret (Meta app settings / Instagram product) |

Leave **Webhook subscription** off unless Crash Out support asks you to enable it.

App ID and App Secret are from the **same** Crash Out Meta app and can be reused for every Instagram account you add.

---

## A) Add a new Instagram account (Crash Out admin)

1. Log in to Crash Out admin → **Settings** → **Publishing connections**.
2. Open **Instagram Reels** → expand **Add / update Instagram credentials**.
3. Fill in:
   - Label (optional), e.g. “Main brand”
   - Instagram username  
   - Instagram User ID  
   - **App ID** — prefilled from the saved Meta app (editable if you rotate the app)
   - **App Secret** — shown **masked** (encrypted at rest); leave as-is to keep it, or paste a new secret to replace
   - **Access token** — leave blank to keep the saved token, or paste a new SUAT for this account  
4. Click **Save & verify**.
5. Confirm status shows **Connected** / **Active** for that @handle.
6. Gate 4 will publish Reels to the **Active** account.

---

## B) Replace / switch the active account

1. Add the new account with **Save & verify** (section A), **or** if it’s already listed:
2. Next to the account you want, click **Set active**.
3. Click **Connect / verify** if status is not Connected.
4. Confirm the **Active** pill is on the correct @handle.
5. Optionally publish a test Reel from Gate 4 to confirm.

Only one Instagram account is **Active** for publishing at a time.

---

## C) Disconnect (keep credentials, stop publishing)

1. Settings → Instagram Reels → **Disconnect**.
2. Publishing stops until you **Connect / verify** again.
3. The account row can stay in the list for later.

---

## D) Delete an account from Crash Out

1. Settings → Instagram Reels → find the account.
2. Click **Delete** → confirm.
3. That removes the saved token from Crash Out’s database.
4. (Optional) In Meta, remove the Instagram Tester or revoke tokens if you no longer want that account linked to the app.

---

## Troubleshooting

| Issue | What to do |
|--------|------------|
| Cannot add Instagram Tester | Use **App roles → Roles → Instagram Testers**, not **Test users**. |
| Invite not visible | Log into Instagram as the Professional account; check Settings → Apps and websites → Tester invites. |
| Save fails in Crash Out | User ID + token must be from the same Instagram account; tester invite must be accepted. |
| Connected but wrong account | Use **Set active** on the correct row. |
| Token expired / revoked | Generate a new token in Meta → **Save & verify** again for that account. |
| Need another person’s Instagram | Add them as Instagram Tester (Step 1) while the app is in Development, or later complete Meta App Review for external users. |

---

## Related

- YouTube Shorts / TikTok: use **Connect** / **Disconnect** under the same Publishing section (browser OAuth).
- Local OAuth redirect notes (dev team): [CLIENT_OAUTH_LOCAL_REDIRECTS.md](CLIENT_OAUTH_LOCAL_REDIRECTS.md)
