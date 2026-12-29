# Crash Out — Instagram Connectivity Guide

Crash Out connects Instagram professional accounts with Meta's Instagram API with Unified Login. The Meta app is set up once; after that, accounts are connected by signing in.

## Prerequisites

1. The Instagram account is a **Professional** account (Creator or Business).
2. The Meta app is owned by a business portfolio and has the **API setup with Unified login** tab.
3. Access to Crash Out admin → **Settings → Publishing connections**.

## One-time Meta app setup

1. In [Meta for Developers](https://developers.facebook.com/apps/), open the Crash Out app → **API setup with Unified login**.
2. Create or select a login configuration. Include `instagram_basic`, `instagram_content_publish` and `instagram_manage_insights`. Meta also requires `instagram_manage_messages`.
3. Save this redirect URL: `https://admin.crashout.tv/oauth/instagram/callback`.
4. Set `INSTAGRAM_APP_ID` and `INSTAGRAM_APP_SECRET` in `.env` from the app's basic settings.

The Crash Out app (`1877136729970201`) uses its **Instagram API (Unified Login)** configuration `1155736340715465` by default. Set `INSTAGRAM_CONFIG_ID` only to use a different configuration.

## Connect

1. Click **Connect** under Instagram Reels.
2. Sign in with Instagram or Facebook, choose the business portfolio and the Instagram account, and approve the permissions.
3. Crash Out saves the token encrypted and shows the connected account.

If more than one Instagram account was shared, use **Set active** to choose which one receives Reels.

## Disconnect

**Disconnect** removes the saved Instagram token. Publishing stops until someone connects again through Meta's login.

## Testing locally

Meta requires an HTTPS redirect URL. A local server starts a small HTTPS listener at `https://localhost:8443/oauth/instagram/callback` and hands the login to the local HTTP server. This URL is registered in Meta and can be changed with `INSTAGRAM_LOCAL_REDIRECT_URI`.

The listener's certificate is created in `data/local_tls/` and is valid only for localhost. To trust it on Windows:

```powershell
certutil -user -addstore Root data\local_tls\localhost.pem
```

## Troubleshooting

| Issue | What to do |
| --- | --- |
| No Connect button | Set `INSTAGRAM_APP_ID`, `INSTAGRAM_APP_SECRET` and, for another Meta app, `INSTAGRAM_CONFIG_ID` in `.env`. |
| Meta rejects the redirect URL | The URL in Meta must exactly match `INSTAGRAM_REDIRECT_URI`. |
| No Instagram account was shared | Connect again and select an Instagram professional account. |
| `instagram_content_publish` was not granted | Add that permission to the login configuration and connect again. |
| Another person's account can't connect | The app needs Advanced Access to each permission through Meta App Review. |
| Publishing stops working | Click **Reconnect**. |

## Related

- [Meta: Get started with the Instagram API with Unified Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/get-started)
- [CLIENT_OAUTH_LOCAL_REDIRECTS.md](CLIENT_OAUTH_LOCAL_REDIRECTS.md)
