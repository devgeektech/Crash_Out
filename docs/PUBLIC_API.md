# Crash Out public API (for the Next.js website)

Base URL (`CRASHOUT_API_BASE_URL`): `https://admin.crashout.tv`
`CRASHOUT_CONTENT_HOMEPAGE_PATH`: `/api/v1/public/homepage/`

No sign-in or API key. CORS is open. Every response is JSON. The same paths work with or without the trailing slash.

> These endpoints are live on `https://admin.crashout.tv`.

**Do not hardcode the four characters.** The team can add characters, hide them, and change which characters an episode features. Build character pages, filters and tabs from the API responses.

## What is implemented

| Requested | Endpoint | Status |
| --- | --- | --- |
| Homepage | `GET /api/v1/public/homepage/` | Done |
| Episodes list, with filters, search, ordering, paging | `GET /api/v1/public/episodes/` | Done |
| Episode detail | `GET /api/v1/public/episodes/{slug}/` | Done |
| Characters list | `GET /api/v1/public/characters/` | Done |
| Character detail | `GET /api/v1/public/characters/{id}/` | Done |
| Newsletter signup | `POST /api/v1/public/newsletter/subscribe/` | Done |
| Character filter | `?character={id}`, for example `gary` | Done |
| `list_badge` `NEW` / `TRENDING` / `CLASSIC` | list, detail, homepage | Done (rules below) |
| `featured_characters` with `id` and `name` | list and detail | Done |
| Detail: `video_url`, `duration_label`, `featured_characters`, `more_like_this` | detail | Done |
| Detail: `next_episode` | detail | Done, present once there are 2 or more episodes |
| `youtube_video_id` | homepage `latest_episodes`, list, detail, `next_episode`, `more_like_this` | Done. Empty string until that episode has a recorded YouTube publish |
| Detail: `related_merch`; `shop_label`, `shop_href`, `shop_url`; character `merch` | | Built, but empty until there is an online store |
| "What made you crash out today?" form (earlier request) | `POST /api/public/suggestions` | Done. Note: no `v1` in this path |

## Differences from your description

- **`video_url` is an MP4, not HLS (`.m3u8`).** Use it directly in `<video src>`. It is `/api/v1/public/episodes/{slug}/video.mp4` and redirects to a temporary storage link, so keep the `video_url` itself and never store the redirected link.
- **`youtube_video_id`** is the YouTube Shorts ID for playback, for example `miJGz2YyV74`. The website can load view counts from YouTube Data API v3. Django still returns the existing `video_url` and `view_count` fields. `youtube_video_id` is `""` when that episode has no recorded YouTube publish.
- **Homepage `latest_episodes` also include `thumbnail_url`**, the same image as `poster_url`.
- **`view_count` is `0` for now.** Views per episode are not collected yet.
- **Optional fields are left out, not sent as `null`:** `list_badge`, `shop_label`, `shop_href`, `related_merch`, `next_episode`, `voice_clip_url`, `shop_url`. `next` and `previous` in the list are `null` when there is no such page.
- **`home_filter_id`** is `{character who speaks most}-fails`: `gary-fails`, `linda-fails`, `chris-fails` or `chloe-fails` (confirmed with the website). The homepage has only the latest 6 episodes, so a filter can be empty.

## Image paths to allow (`next/image`)

All on `admin.crashout.tv`:

| Path | Used for |
| --- | --- |
| `/api/v1/public/media/**` | Posters and hero banners |
| `/characters/**` | Transparent character portrait PNGs (the URL has a `?v=` query, so do not restrict `search`) |
| `/static/assets/brand/**` | Stand-in image while an episode has no poster or banner yet |

## Homepage

`GET /api/v1/public/homepage/`, no parameters. `latest_episodes` holds up to 6, newest first. `title_line1` and `title_accent` are the episode title split in two; `title_accent` is empty for a one-word title. With no episodes yet, the hero is a "Coming soon" card without the `watch_*` fields.

```json
{
  "hero": {
    "background_image_url": "https://admin.crashout.tv/api/v1/public/media/portrait-of-a-bad-hair-day-hero-1798021917.webp",
    "badge": "New episode",
    "season_line": "Season 01 — Episode 01: Portrait of a Bad Hair Day",
    "title_line1": "Portrait of a",
    "title_accent": "Bad Hair Day",
    "description": "Linda takes over the prep station for a hair routine, while Chloe stages a makeover challenge and Chris tallies the cost. Gary objects to the camera—until the family’s hair debate becomes impossible to ignore.",
    "watch_episode_slug": "portrait-of-a-bad-hair-day",
    "watch_href": "https://crashout.tv/episodes/portrait-of-a-bad-hair-day",
    "watch_label": "Watch the crashout",
    "archive_href": "/episodes",
    "archive_label": "View all episodes"
  },
  "latest_episodes": [
    {
      "id": "ep-01",
      "slug": "portrait-of-a-bad-hair-day",
      "title": "Portrait of a Bad Hair Day",
      "synopsis": "A school portrait retake spirals when Linda’s hair experiment meets the family’s competing opinions.",
      "poster_url": "https://admin.crashout.tv/api/v1/public/media/portrait-of-a-bad-hair-day-poster-1798022611.webp",
      "thumbnail_url": "https://admin.crashout.tv/api/v1/public/media/portrait-of-a-bad-hair-day-poster-1798022611.webp",
      "published_at": "2026-12-22T09:39:24.000Z",
      "view_count": 0,
      "duration_label": "0:55",
      "youtube_video_id": "miJGz2YyV74",
      "list_badge": "NEW",
      "home_filter_id": "linda-fails"
    }
  ]
}
```

Images are WebP. Posters are vertical 9:16 (1152×2048), with the cast in the middle and plain ceiling and floor above and below. The hero banner is 2048×848 (about 2.4:1) with the cast on the right and a dark left side for the headline.

## Episodes list

`GET /api/v1/public/episodes/`

| Query | Values | Default |
| --- | --- | --- |
| `page` | 1, 2, ... | 1 |
| `page_size` | 1 to 50 | 12 |
| `category` | `Tech Burnout`, `Work Drama`, `School Stress`, `Family Chaos`, `Dating & Relationships`, `Roommate Wars`, `Neighbor & HOA Beef`, `Money Problems`, `Customer Service`, `Everything Else` | all |
| `character` | `gary`, `linda`, `chris`, `chloe` | all |
| `search` | text in title, synopsis or description | none |
| `ordering` | `published_at`, `view_count`, `title`; prefix `-` for descending | newest first |

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": "ep-01",
      "slug": "portrait-of-a-bad-hair-day",
      "title": "Portrait of a Bad Hair Day",
      "synopsis": "A school portrait retake spirals when Linda’s hair experiment meets the family’s competing opinions.",
      "description": "Linda takes over the prep station for a hair routine, while Chloe stages a makeover challenge and Chris tallies the cost. Gary objects to the camera—until the family’s hair debate becomes impossible to ignore.",
      "category": "Family Chaos",
      "thumbnail_url": "https://admin.crashout.tv/api/v1/public/media/portrait-of-a-bad-hair-day-poster-1798022611.webp",
      "published_at": "2026-12-22T09:39:24.000Z",
      "view_count": 0,
      "duration_label": "0:55",
      "youtube_video_id": "miJGz2YyV74",
      "featured_characters": [
        { "id": "gary", "name": "Gary" },
        { "id": "linda", "name": "Linda" },
        { "id": "chris", "name": "Chris" },
        { "id": "chloe", "name": "Chloe" }
      ],
      "list_badge": "NEW"
    }
  ]
}
```

`list_badge`: `NEW` for 14 days after publishing, then `TRENDING` at 100,000 views or more, `CLASSIC` after 90 days, otherwise none.

## Episode detail

`GET /api/v1/public/episodes/{slug}/` returns every list field plus:

```json
{
  "video_url": "https://admin.crashout.tv/api/v1/public/episodes/the-hailstorm-exception/video.mp4",
  "youtube_video_id": "",
  "trending_tag": "Family Chaos",
  "next_episode": {
    "id": "ep-02",
    "slug": "another-episode",
    "title": "Another Episode",
    "thumbnail_url": "https://admin.crashout.tv/api/v1/public/media/another-episode-poster-1798000000.webp",
    "view_count": 0,
    "duration_label": "0:55",
    "youtube_video_id": ""
  },
  "more_like_this": []
}
```

`next_episode` above is illustrative. `more_like_this` holds up to 4 items in the same shape as `next_episode`. Once a store is configured and the episode has a live merch product, `related_merch` is `{ "label": "...", "url": "..." }` pointing at that product, and `shop_href` uses the same product link. Without a live product, `shop_href` is the store home and `related_merch` is left out.

Unknown slug: `404 {"detail": "Episode not found."}`

## Characters

`GET /api/v1/public/characters/`

```json
{
  "results": [
    {
      "id": "gary",
      "slug": "gary",
      "name": "Gary",
      "signature_quote": "I am holding space for your feelings, but touch that thermostat and I tariff the Wi-Fi!",
      "bio": "Gary holds space, barely. Then the thermostat moves, the HOA sends a fine, or his stress watch beeps, and gentle dad turns the driveway into a rally.",
      "stress_level": 85,
      "image_url": "https://admin.crashout.tv/characters/gary_9x16.png?v=1796887623",
      "voice_clip_url": "https://admin.crashout.tv/characters/gary_voice_sample.mp3?v=1796887623"
    }
  ]
}
```

`GET /api/v1/public/characters/{id}/` returns the fields above plus:

```json
{
  "tagline": "Holding space. Losing it.",
  "role_line": "Dad · Middle management · Thermostat guardian",
  "stress_label": "Critical",
  "stress_caption": "One thermostat change away from a press conference.",
  "stress_accent": "cyan",
  "voice_line_quote": "Nobody handles this household better.",
  "family_dynamics": [
    { "title": "Gary vs. Chris", "accent": "cyan", "body": "Gary calls it laziness. Chris calls it math, and brought the numbers." }
  ],
  "highlight_episodes": [],
  "merch": []
}
```

`highlight_episodes` holds up to 6 items shaped like the episodes list. `merch` items are `{ id, type_label, title, price, image_url, href }`.

Unknown id: `404 {"detail": "Character not found."}`

`voice_clip_url` is the character's voice sample. It may not say the words in `voice_line_quote`.

## Newsletter

`POST /api/v1/public/newsletter/subscribe/` with `Content-Type: application/json`

```json
{ "email": "john@example.com", "source": "crashout_tv_footer" }
```

| Status | Body |
| --- | --- |
| 200 | `{"status": "subscribed"}` |
| 200 | `{"status": "already_subscribed"}` |
| 400 | `{"success": false, "status": "error", "message": "Enter a valid email address.", "errors": {"email": "..."}}` |
| 429 | `{"success": false, "status": "error", "message": "Too many attempts. ..."}` |
| 503 | `{"success": false, "status": "error", "message": "We could not sign you up. Please try again."}` |

Limit per 10 minutes: 5 per email address and 30 per calling IP. If your server forwards all signups, they share that one IP.

## Suggestions form

`POST /api/public/suggestions`

```json
{ "name": "John", "email": "john@example.com", "category": "Family Chaos", "message": "...", "hp_field": "", "consent_accepted": true }
```

The form's `category` choices: `Tech Burnout`, `Work Drama`, `School Stress`, `Family Chaos`, `Dating & Relationships`, `Roommate Wars`, `Neighbor & HOA Beef`, `Money Problems`, `Customer Service`, `Everything Else`.

`consent_accepted` is required and must be JSON `true`. Missing, `false`, or any other value is `422` with `errors.consent_accepted`. The server stores the consent flag, the server-side acceptance time, and the current policy version (`2026-12-24` unless `SUGGESTION_CONSENT_POLICY_VERSION` is set). The website does not need to send a timestamp or policy version.

`201 {"success": true, "message": "...", "id": 12}`. Errors: `422` (with `errors` per field), `429`, `503`. Keep `hp_field` as a hidden, empty input; it catches bots.

---

## For the Studio team (not needed by the website)

**Which episodes appear.** Those listed in Episode Management that have a merged video. They are picked up within a minute. The Website column there hides or shows each one.

**Images.** The hero banner and poster are made when the episode's video is generated, and reviewed under "Website artwork" on the Animation & Rendering page, where each can be regenerated. The set comes from the script, the cast and their relative heights from the Character Library (model sheets and height chart), and the banner layout from `app/static/assets/brand/hero_banner_reference.webp`. Model: `gpt-image-2.6-sunburst` at high quality, about 7 to 8 US cents per image. Older episodes without images get them from a background job.

**Social cover.** The poster with the episode title drawn on it, saved as a 1080×1920 JPEG in S3 (`app/studio/artwork_cover.py`). It is not shown on the review page. It is not part of the website API and is **not sent to any platform yet**. When publishing adds it:

| Platform | Use | Still needed |
| --- | --- | --- |
| Instagram | `cover_url(ep)` as `cover_url` on the Reel container | Nothing else |
| YouTube | `cover_path(ep)` with `thumbnails.set` | Wait until the video is processed; verified channel; likely one more read permission (reconnect) |
| TikTok | No custom cover in the posting API | Add `cover_path(ep)` as a very short first frame and set `video_cover_timestamp_ms` to 0 |

**Text.** OpenAI writes the synopsis, description and category. Both use the owner's OpenAI key from Settings, else `OPENAI_API_KEY`. To redo an episode's text:

```sql
UPDATE website_episodes SET ai_copy = FALSE, attempts = 0 WHERE slug = '...';
```

**Editing copy.** Episode title, web address, synopsis, description, category and characters are under "Website details" on the episode record page; automatic text does not overwrite them. Changing the title there renames the episode everywhere except merch text and published posts; a live page keeps its web address. Character page text and "Show on website" are on the same Characters Library form as the rest of the character. Newsletter signups are stored in `newsletter_subscribers`; the dashboard page for them is switched off for now.

**Server settings** (`.env`): `PUBLIC_BASE_URL=https://admin.crashout.tv`, `WEBSITE_BASE_URL`, `WEBSITE_SHOP_URL`, `WEBSITE_ARTWORK_ENABLED`, `OPENAI_IMAGE_MODEL`, `OPENAI_IMAGE_QUALITY`.
