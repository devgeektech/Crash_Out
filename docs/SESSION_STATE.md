# CRASH OUT — Session State

Living log of meaningful project changes. Keep this updated as work lands.  
Do **not** treat the JD as a delivery checklist — see [PRODUCT.md](PRODUCT.md).

**Refs:** [JD_RFP_CRASH_OUT.md](JD_RFP_CRASH_OUT.md) (idea) · [ARCHITECTURE.md](ARCHITECTURE.md) · `README.md` · `AGENTS.md`

**Snapshot date:** 2026-12-11  
**Active branch:** `users/vikas/Agent3_Social`  
**Merged tips:** `master` / `dev` @ `c9c6988` / `583eafb`  
**Live:** host `crashout.service` (venv + uvicorn `:8000`) @ git `d69ce1c` — **no Docker**; Postgres 18 + pgvector on host; Temporal empty → in-process fallback

### 2026-12-30 19:14 — Pulled master on live
- Updated live from `87ac25d` to `d69ce1c`. The transparent portrait patches on live were stashed as `pre-pull-master-20261230_134401`.
- Applied migrations 012 to 017 and restarted `crashout.service`. Login and the public characters API returned 200.
- Backup: `/home/ubuntu/deploy-backups/20261230_134401_pull_master/`.

### 2026-12-30 19:08 — Trend Research keeps US topics only
- Fetched topics now stay US-only. Stories about other countries, including Canada, the UK, Greece, Mozambique, and India culture pieces, are dropped at ingest and again when the board loads.
- US-framed stories still stay, such as a Florida HOA fight or a Trump headline that also names Cuba. Search queries that were missing a US scope now ask for United States results.
- Files: `app/trends/filter.py`, `app/trends/research_ui.py`, `app/trends/sources.py`, `app/trends/sources_a.py`, `app/trends/sources_b.py`, `tests/test_trend_virality.py`.

### 2026-12-30 18:47 — Trend Research uses public Reddit headlines
- Reddit app credentials are no longer required. Direct Reddit JSON and RSS are blocked, so Trend Research reads public Reddit post titles through Google News.
- Thin Reddit prompts, shopping listicles, sports pregame clips, and heat-only “viral TikTok” titles stay off the Top 10. HOA, Gen Z job-market, workplace, and neighbor stories fill those slots.
- Extra HOA and fired-after-viral searches were added so social coverage does not depend on a Reddit client id.
- Files: `app/trends/sources_b.py`, `app/trends/sources.py`, `app/trends/filter.py`, `app/trends/research_ui.py`, `tests/test_trend_virality.py`.

### 2026-12-30 18:28 — Trend Research ranks Crash Out viral topics
- Top 10 now scores Crash Out fit with feed heat, and drops hard-news strikes, YouTube Shorts/clip titles, sports recaps, and non-US stories such as NHS posts.
- Duplicate Cuba-style headlines collapse to one story. Empty slots fill with HOA, parenting, workplace, and Gen Z debate topics instead of leftover clipbait.
- Google Trends keeps up to 20 rows and scores by traffic. YouTube Trending drops videos under 3 minutes. Reddit tries public JSON with upvotes before Google News syndication. Youth feeds keep 8 items, plus a workplace virality query. Know Your Meme keeps a 72-hour window.
- Files: `app/trends/filter.py`, `app/trends/research_ui.py`, `app/trends/sources.py`, `app/trends/sources_a.py`, `app/trends/sources_b.py`, `tests/test_trend_virality.py`.

### 2026-12-30 18:12 — Studio nav returns to the last stage and episode
- Leaving AI Production Studio for Merch Products and coming back opens the same studio stage and episode.
- The sidebar Studio link now uses the stage and episode last opened, including the script scene on A1.
- Files: `app/ui.py`, `app/templates/base.html`, `app/static/js/ui.js`, `tests/test_studio_stage.py`.

### 2026-12-30 17:58 — Preview cards show Merch Products colors and sizes
- Products Preview and Live Products cards show color circles with the color name on hover, plus the same Colors and Sizes rows used in Merch Products.
- Every color and size saved on the Merch Products item is listed on the card. Choosing a color still updates that card’s preview.
- New previews, publish, and a later color change send those same Merch Products colors and sizes to Printify and Shopify.
- Files: `app/templates/partials/merch_options.html`, `app/templates/partials/merch_preview_cards.html`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/partials/merch_options_editor.html`, `app/merch/pipeline.py`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 17:20 — Live merch sits in its own Live Products section
- Products already on Shopify are listed under Live Products, separate from Products Preview.
- Live product cards are smaller and still show the preview, color options, and price.
- Files: `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_preview_cards.html`, `app/templates/partials/merch_options_editor.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 17:05 — Merch Products shows net profit after expenses
- Merch Products price setting now shows selling price, total expenses, and net profit.
- Total expenses are Printify production, US shipping, and a payment fee of 3% + $0.30.
- Files: `app/merch/catalog.py`, `app/templates/partials/merch_details.html`, `app/templates/partials/merch_setup.html`, `app/static/js/ui.js`, `tests/test_merch_pipeline.py`.

### 2026-12-30 15:35 — Product previews use a resized print file
- Before a product preview is created, the merch image is resized onto that product’s Printify print area.
- The sized file is what Printify receives, so the preview matches the product instead of the original portrait canvas.
- Files: `app/merch/composer.py`, `app/merch/pipeline.py`, `tests/test_merch_pipeline.py`.

### 2026-12-30 15:12 — Shopify publish uses store tags and collections
- Publishing a product now tags it Apparel, Drinkware, Stickers & Magnets, or Accessories from the merch product.
- The product joins the Gary, Linda, Chris, Chloe, Group, or Text collection for that design. Group and Text are created if the store does not have them yet.
- Files: `app/merch/catalog.py`, `app/merch/pipeline.py`, `app/merch/shopify_client.py`, `tests/test_merch_pipeline.py`.

### 2026-12-30 14:15 — Same product previews slide in one card
- When more than one merch image is used, each product stays in one card. Left and right arrows slide through that product’s design options.
- Add more is now a pink Add More Products button.
- Files: `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_preview_cards.html`, `app/merch/pipeline.py`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 14:08 — Products Preview cards can remove a draft
- Each unpublished Products Preview card has a cross that removes that product from the merch.
- Live Shopify products stay, and at least one product remains.
- Files: `app/templates/partials/merch_preview_cards.html`, `app/merch/pipeline.py`, `app/merch/routes.py`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 13:50 — Products Preview uses Merch Products cards
- Products Preview shows the same compact cards as Merch Products. Each card has a preview color to select and a price to view.
- After Create previews, the Printify mockup appears on that same card with the color choice and price still there. Choosing another color loads the new preview on that card. Color chips list the colors on that product, so the preview matches the selected color.
- Files: `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/partials/merch_preview_cards.html`, `app/merch/pipeline.py`, `app/merch/routes.py`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 13:35 — Products Preview picker uses equal cards and one preview color
- The product chooser heading now reads Products Preview.
- Products sit in equal-size cards. Each card lets you pick one preview color, and the card preview updates with that color and the merch image.
- Files: `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_catalog_picker.html`, `app/merch/routes.py`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 13:10 — Remove new products shows Removing while it works
- After confirmation, Remove new products switches to Removing… and the new product cards show a removing loader until the drafts are gone.
- Files: `app/templates/partials/merch_image_card.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 13:06 — Products section renamed to Products Preview
- The merch products heading now reads Products Preview.
- Files: `app/templates/partials/merch_image_card.html`.

### 2026-12-30 13:05 — Merch Approve stays with the new products
- The review line “Check each preview. Approve sends them to Shopify when the episode is published.” is gone.
- Approve sits under New products, above Live on Shopify.
- Files: `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 13:00 — Merch product actions sit on one row
- Remove new products, Add more, and Edit sit together on the Products heading.
- Files: `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 13:05 — Merch loading cards, full variants, and one preview color
- While Printify previews are being made, product cards show a loading card instead of the merch sticker.
- Episode product selection no longer lists sizes. Every color and size saved in Merch Products is sent as variants. One preview color is chosen for review. Draft products are aligned to those Merch Products variants before they go to Shopify.
- Files: `app/merch/pipeline.py`, `app/merch/catalog.py`, `app/merch/store.py`, `app/merch/routes.py`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/partials/merch_options.html`, `app/templates/partials/merch_options_editor.html`, `app/templates/partials/merch_image_card.html`, `app/static/js/ui.js`, `migrations/017_merch_review_color.sql`, `tests/test_merch_pipeline.py`.

### 2026-12-30 12:15 — Product group counts and Remove new products
- The Products heading no longer shows a combined total. New products and Live on Shopify each show their own count, such as 1 product and 5 products.
- Remove new products sits on the New products heading instead of under the live products.
- Files: `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_options_editor.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 12:05 — Merch images use compact product boxes
- The Generate another image form no longer says the existing images stay.
- Generated merch images sit in the same compact boxes as product previews. Clicking an image opens the full file.
- Files: `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_design_form.html`, `app/static/css/app.css`.

### 2026-12-30 12:00 — Publish buttons moved on the merch and social cards
- Authorize publish is gone from the Publishing header. Publish sits next to Approve all, and it becomes Publish all after YouTube, TikTok, and Instagram are approved.
- Publish to Shopify now sits next to Manage on the merch card.
- Files: `app/templates/partials/stages/stage_4.html`, `app/templates/partials/merch_image_card.html`, `app/templates/partials/page_skeletons.html`, `app/static/js/ui.js`, `app/static/css/app.css`.

### 2026-12-30 11:55 — Public character portraits are transparent
- The website fetches `/characters/{id}_9x16.png`. Those files were stored with a white background, so the Next.js site received opaque portraits.
- The public portrait files are now the transparent PNGs. New uploads keep transparency, and a plain light background is removed. Vidu and episode artwork still get the portrait flattened onto white.
- The same portrait files and save path are on live, and the public image URLs were given a new `?v=` so the website does not keep the old white copies.
- Live backup: `/home/ubuntu/deploy-backups/20261230_061514_transparent_portraits/`.
- Files: `characters/gary_9x16.png`, `characters/linda_9x16.png`, `characters/chris_9x16.png`, `characters/chloe_9x16.png`, `characters/ff_9x16.png`, `characters/fff_9x16.png`, `app/studio/character_media.py`, `app/studio/character_display.py`, `app/studio/characters.py`, `app/studio/artwork.py`, `app/engines/vidu_engine.py`, `app/paths.py`, `docs/PUBLIC_API.md`, `tests/test_character_portrait.py`.

### 2026-12-30 11:42 — Characters Library panes scroll separately
- The Cast Roster and the character editor each keep their own scroll. The page itself stays put in the window.
- Saving a character still returns to the same place in the editor.
- Files: `app/templates/characters.html`, `app/static/css/app.css`.

### 2026-12-30 11:38 — Bios filled to 150 and save stays put
- The four website bios now sit at the 150-character library cap.
- Saving a character keeps the Characters Library scrolled where it was, instead of jumping back to the top.
- Files: `migrations/003_public_website.sql`, `migrations/016_character_bios_150.sql`, `app/templates/characters.html`, `docs/PUBLIC_API.md`.

### 2026-12-30 11:32 — Character bio cap raised to 150
- Characters Library bios can now be up to 150 characters. The form count, save checks, and database constraint all use that cap.
- Files: `migrations/015_character_bio_limit_150.sql`, `app/studio/characters.py`, `app/templates/characters.html`, `tests/test_character_bio.py`.

### 2026-12-30 11:28 — Nicer character bios
- Rewrote the four website bios so they read more like character cards, still within the 134-character library cap.
- Files: `migrations/003_public_website.sql`, `migrations/013_character_bio_limit.sql`, `migrations/014_character_bios_rewrite.sql`, `docs/PUBLIC_API.md`.

### 2026-12-30 11:55 — Larger merch gallery and Merch Products in Add more
- Gallery images fill their boxes again. A later stylesheet rule had been shrinking them to thumbnails.
- Download sits beside each image choice, and Use selected images sits with Generate another image.
- The checkbox and image title now sit on one row under each gallery image.
- Add more lists only products already set up in Merch Products. The Printify catalog search is no longer on that step.
- Files: `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/partials/merch_details.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 11:20 — Merch image gallery
- Generating another merch image keeps the images already made. The Merch Image card shows every image, and the user can select one image or several.
- One selected image is used on the products. Several selected images each get the same product set. A new option does not replace the current print until the selection is used.
- Files: `migrations/012_merch_design_gallery.sql`, `app/merch/store.py`, `app/merch/pipeline.py`, `app/merch/routes.py`, `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_design_form.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-30 11:25 — Character bios capped at Gary's length
- Gary's short public bio is 134 characters. Linda and Chloe match that length, and Chris is 132. The library cap is 134.
- Characters Library Bio fields stop at 134 characters, with a live count. Saving or adding a longer bio is refused. The database also rejects bios over 134.
- Files: `migrations/003_public_website.sql`, `migrations/013_character_bio_limit.sql`, `app/studio/characters.py`, `app/public_api/services/admin.py`, `app/ui.py`, `app/templates/characters.html`, `docs/PUBLIC_API.md`, `tests/test_character_bio.py`.

### 2026-12-30 11:08 — Studio current stage follows the episode
- The pipeline bar marks Current stage on the agent the open episode is actually at. An episode whose script is already written shows A1 Scriptwriter even while the Approved Pitches list is open.
- A generated script also unlocks A1 when the stored gateway has not caught up yet.
- Files: `app/ui.py`, `app/templates/partials/workspace.html`, `tests/test_studio_stage.py`.

### 2026-12-29 19:25 — Pulled master on live
- Updated live from `097405f` to `87ac25d`. The earlier partial live patches were already in master and were stashed as `pre-pull-master-20261229_134920`.
- Applied migrations 006 to 011 and restarted `crashout.service`.
- Printify and Shopify are not connected on live yet.
- Backup: `/home/ubuntu/deploy-backups/20261229_134920_pull_master/`.

### 2026-12-29 18:45 — Character-only merch images
- Leaving the Custom merch line empty in the merch Design settings generates an image of the chosen character, or the whole cast, with no lettering.
- Preset templates drop their lettering for these designs, and the lettering check is skipped. The offline fallback layout also shows only the character.
- The episode keeps its own punchline. Products get a character-based title. An empty line is refused when the character is None.
- Files: `app/merch/designer.py`, `app/merch/composer.py`, `app/merch/design_options.py`, `app/merch/pipeline.py`, `app/merch/suggestions.py`, `app/merch/routes.py`, `app/templates/partials/merch_design_form.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-29 18:39 — Images for merch poses and templates
- Created example images for the 10 poses and 8 templates with the configured GPT image model, stored in `app/static/assets/merch-options/`.
- The Pose and Template fields in the merch Design settings now open an image grid and show the chosen image. The plain dropdown remains when no images exist.
- `python -m app.merch.option_images` creates missing images; pass option ids or `--force` to redo them.
- Files: `app/merch/option_images.py`, `app/merch/design_options.py`, `app/paths.py`, `app/templates/partials/merch_design_form.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `app/static/assets/merch-options/`, `tests/test_merch_pipeline.py`.

### 2026-12-29 18:32 — Readable, dismissable merch errors
- Raw connection errors already saved on merch are shown as a short message.
- An error left by a failed change on usable merch can be dismissed with an × button.
- Files: `app/merch/network.py`, `app/merch/pipeline.py`, `app/merch/routes.py`, `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-29 18:29 — Retry merch requests that cannot connect
- A brief DNS outage made merch image generation and the Printify catalog fail with a raw connection error.
- OpenAI image and Printify requests now retry twice when the connection could not be opened. Requests that may have reached the server are not resent.
- The UI shows a short message asking to check the internet connection.
- Files: `app/merch/network.py`, `app/merch/designer.py`, `app/merch/printify_client.py`, `tests/test_merch_pipeline.py`.

### 2026-12-29 18:26 — Recover from a stuck dev server reload
- The merch form failed with a missing `punchlines` value because the dev server's reload hung and kept running old code with the new templates. The stuck worker was restarted.
- On Windows, `run.py` now forces the worker to stop if a reload takes longer than 8 seconds, and limits graceful shutdown to 3 seconds.
- Files: `run.py`.

### 2026-12-29 18:21 — Three punchline suggestions per episode
- Each episode now has three merch punchline suggestions: the original punchline and two alternatives written from its dialogue. They are stored on the script as `merch_punchline_suggestions`.
- New scripts get them when written; existing episodes load them the first time the dropdown is shown. Without OpenAI, short phrases from the dialogue are used.
- Suggestions follow the merch line limits and the script check that a key word is spoken in the dialogue.
- The dropdown appears on the Scriptwriter step and as the Merch line in the merch Design settings, with a Custom option for typing your own.
- Files: `app/merch/suggestions.py`, `app/agents/agent_1_scriptwriter.py`, `app/merch/pipeline.py`, `app/merch/routes.py`, `app/ui.py`, `app/templates/partials/punchline_select.html`, `app/templates/partials/merch_design_form.html`, `app/templates/partials/stages/stage_2.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_punchline_suggestions.py`, `tests/test_merch_pipeline.py`.

### 2026-12-29 18:15 — None and All in the merch character selection
- Added None and All to the Character dropdown in the merch Design settings, stored as `none` and `all` in `character_id`.
- None generates a text-only design through OpenAI image generations, hides Pose, and uses text-only template wording.
- All sends every character's reference image and the height chart to generate a group design.
- The offline fallback supports both. Products are titled "Crash Out '…'", and All joins each character's collection.
- Files: `app/merch/composer.py`, `app/merch/design_options.py`, `app/merch/designer.py`, `app/merch/pipeline.py`, `app/templates/partials/merch_design_form.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `app/studio/characters.py`, `app/public_api/services/characters.py`, `tests/test_merch_pipeline.py`.

### 2026-12-29 18:08 — Transparent Characters Library portraits on live
- Applied only the transparent portrait change to live and restarted `crashout.service`. The other local work stays local.
- Verified the live Characters Library shows the transparent portraits.
- Backup: `/home/ubuntu/deploy-backups/20261229_123727_character_display/`.
- Files: `app/studio/character_display.py`, `app/studio/characters.py`, `app/ui.py`, `app/paths.py`, `app/templates/characters.html`, `app/static/css/app.css`, `.gitignore`, `tests/test_character_display.py`.

### 2026-12-29 18:04 — Transparent portraits in the Characters Library
- The roster and editor preview show transparent character portraits. Matching transparent sources or uploads are used when available, and otherwise a plain white background is removed.
- The stored Vidu reference portraits keep their white background. Display copies are cached in the ignored `characters/display/` folder.
- Files: `app/studio/character_display.py`, `app/studio/characters.py`, `app/ui.py`, `app/paths.py`, `app/templates/characters.html`, `app/static/css/app.css`, `.gitignore`, `tests/test_character_display.py`.

### 2026-12-29 17:59 — Editing and grouping merch with live and new products
- Edit print and Edit stay available while new drafts wait beside live products. Edits to live products go to Shopify, and the new products remain drafts.
- The merch card and the product editor list New products and Live on Shopify in separate groups.
- Files: `app/merch/pipeline.py`, `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_options_editor.html`, `app/templates/partials/merch_design_form.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-29 17:49 — Edit print and product Edit on the merch card
- Edit Merch is now Edit print and opens the original Design settings form, including for live merch. Regenerating a live print replaces the design on the existing Printify products and sends the new previews to Shopify. Variants and prices stay the same, and a failed update can be retried.
- An Edit button after Add more opens the products already on the merch so their colors, sizes and prices can be changed. Live changes go to Shopify. Draft changes update the previews, and drafts can be removed there. This replaces the earlier add-only editor and the Edit selection button.
- Selected color and size chips are solid pink, and both edit buttons use a pink accent.
- Files: `app/merch/pipeline.py`, `app/merch/printify_client.py`, `app/merch/routes.py`, `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_design_form.html`, `app/templates/partials/merch_options_editor.html`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/partials/merch_options.html`, `app/static/css/app.css`, `app/static/js/ui.js`, `tests/test_merch_pipeline.py`.

### 2026-12-29 17:38 — Merch publishing status and live Edit Merch
- Preview refresh now reads the Printify product's own colors and saves only the mockup columns. It had recognized only the default colors and rewritten the whole product row, which could put a stale "Waiting for Shopify" status back over a live one.
- Failed and waiting merch states show their reason on the card. Failed merch requests also show an inline error.
- Publishing to Shopify shows a loader immediately on click and while the job runs, and each product being sent reads "Publishing…".
- Live merch has an Edit Merch button that adds colors or sizes to live products and adds new products. The image, existing variants, and their prices stay unchanged. New variants are added in Printify and only variants and images are republished to Shopify.
- Files: `app/merch/pipeline.py`, `app/merch/printify_client.py`, `app/merch/store.py`, `app/merch/routes.py`, `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/partials/merch_options.html`, `app/static/css/app.css`, `app/static/js/ui.js`, `tests/test_merch_pipeline.py`.

### 2026-12-29 18:47 — Tech stack document
- Added an overview of the technologies used by the application.
- Files: `docs/TECH_STACK.md`.

### 2026-12-29 17:08 — Account that can open every user's episodes
- Created the `vikasrana.geeks@gmail.com` account on local and production.
- Accounts listed in `ALL_EPISODES_USER_EMAILS` can see and work on episodes created by any user. Episodes keep their original owner.
- Those accounts use the main studio account's API keys and social connections, so signing in does not copy the social tokens.
- Production backup: `/home/ubuntu/deploy-backups/20261229_113610_all_episodes_user/`.
- Files: `app/access.py`, `app/state.py`, `app/ui.py`, `app/studio/generation.py`, `app/merch/routes.py`, `app/core/catalog.py`, `app/auth/users.py`, `app/publish/account_store.py`, `app/infra/openai_usage.py`, `.env`, `.env.example`, `tests/test_access.py`.

### 2026-12-29 16:29 — Merch regeneration uses the same loader
- Regenerating a merch image now shows the same spinner and placeholder cards as a first generation.
- The loader's styles ship inside the card, so a page opened before a stylesheet update still displays it.
- Files: `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`.

### 2026-12-29 16:26 — Loading state while merch is being created
- While a merch image is generated, the Merch Image card shows a spinner in the image area and placeholder product cards beside it.
- Creating previews and publishing to Shopify show a small spinner next to the progress message.
- Polling keeps the image loader in place so its animation does not restart.
- Files: `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`, `app/static/js/ui.js`.

### 2026-12-29 15:49 — Add more products to existing episode merch
- The Merch Image card has an Add more button beside Products, including when the merch is already live on Shopify.
- Add more lists the Merch Products not yet on that merch and can search the Printify catalog. A catalog product picked there is also saved to Merch Products.
- Only the new products get Printify draft previews. Existing products are left unchanged, and publishing sends just the new ones to Shopify.
- On live merch, failed new previews can be retried and the new drafts can be removed.
- Files: `app/merch/pipeline.py`, `app/merch/routes.py`, `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/partials/merch_setup_editor.html`, `app/templates/partials/merch_setup_search.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-29 15:38 — Merch Products shows Printify details, cost and profit
- Each Merch Products card now shows the selling price, the Printify cost range and the profit with margin for the selected colors and sizes.
- A new Details panel, also available inside the editor, shows the catalog gallery, description, features, care instructions, print provider and location, printing method, production and handling time, print areas and shipping rates.
- The editor recalculates cost, profit and margin as the selling price, colors or sizes change, and highlights a loss.
- Printify's catalog API has no production cost, so costs come from the newest matching product in the Printify shop. Items with no shop product yet say the cost will appear after the first one is created.
- Files: `app/merch/printify_client.py`, `app/merch/catalog.py`, `app/merch/routes.py`, `app/templates/partials/merch_details.html`, `app/templates/partials/merch_setup_details.html`, `app/templates/partials/merch_setup.html`, `app/templates/partials/merch_setup_editor.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-29 15:26 — .env.example lists every environment key
- Added the two keys from `.env` that were missing and the other settings the app reads. Secrets and account identifiers are left empty.
- Files: `.env.example`.

### 2026-12-29 15:21 — TikTok Connect requests only approved scopes
- TikTok's authorize page stayed on its loading spinner because Connect requested `user.info.profile` and `user.info.stats`, which the production app does not have.
- Connect now requests `user.info.basic,video.upload,video.publish` on local and live. The dashboard's fallback TikTok profile lookup uses only basic fields.
- Verified Connect in Chrome on local and live; both show TikTok Connected. Live backup: `/home/ubuntu/deploy-backups/20261229_095032_tiktok_scopes/`.
- Files: `app/config.py`, `app/publish/tiktok.py`, `app/studio/channel_metrics.py`, `.env.example`, `docs/CLIENT_OAUTH_LOCAL_REDIRECTS.md`.

### 2026-12-29 15:14 — TikTok Connect uses the current app credentials
- TikTok Connect now reads the client key and secret from `.env`. A saved TikTok account no longer replaces them with an older sandbox key.
- PKCE is sent only for localhost redirects. The live HTTPS redirect uses the web Login Kit parameters.
- Cleared the local sandbox TikTok connection and synced `.env.local` to the new app credentials.
- Applied the same OAuth change on live and restarted `crashout.service`. Backup: `/home/ubuntu/deploy-backups/20261229_084052_tiktok_oauth_flow/`.
- Files: `app/publish/tiktok.py`, `app/publish/account_store.py`, `app/publish/oauth_routes.py`, `app/auth/users.py`.

### 2026-12-29 13:23 — Live TikTok app credentials updated
- Copied the new TikTok client key and secret from local `.env` into live `/var/www/Crash_Out/.env`. The live redirect stays `https://admin.crashout.tv/oauth/tiktok/callback`.
- Updated the stored TikTok account credentials and cleared the old tokens, because they belonged to the previous app. Restarted `crashout.service`. Login returned 200, and the live authorize URL uses the new client key.
- Backup: `/home/ubuntu/deploy-backups/20261229_075829_tiktok_oauth/`.

### 2026-12-29 13:22 — Suggestions intro explains the 30-day cleanup
- The Suggestions subtitle now says these are stories from website visitors, and that suggestions older than 30 days are removed automatically.
- Files: `app/templates/suggestions.html`, `app/templates/partials/page_skeletons.html`.

### 2026-12-29 13:18 — Suggestions search matches words and related meaning
- Suggestions search runs as you type. It matches individual words, word starts, related terms such as boss/manager, and embedding similarity when OpenAI is available.
- Files: `app/infra/suggestions.py`, `app/ui.py`, `app/templates/suggestions.html`, `app/static/js/ui.js`.

### 2026-12-29 13:15 — Suggestions header is shorter and search sits with the filters
- The Suggestions intro is one short line. The Sort dropdown and Search button are gone. Search sits on the filter row and runs when Enter is pressed.
- Status and Submitted Date still sort from the column headers.
- Files: `app/templates/suggestions.html`, `app/templates/partials/page_skeletons.html`, `app/static/css/app.css`.

### 2026-12-29 13:40 — Suggestions table uses Sr.No. and can be sorted
- The Suggestions table shows Sr.No. instead of the database ID. Numbers follow the current page and sort order.
- Status and Submitted Date can be sorted from the column headers or the Sort dropdown. Filters and row actions keep the chosen sort.
- Files: `app/infra/suggestions.py`, `app/ui.py`, `app/templates/suggestions.html`, `app/templates/partials/suggestions_list.html`, `app/templates/partials/page_skeletons.html`, `app/static/css/app.css`.

### 2026-12-29 13:20 — Suggestions older than 30 days are removed
- The Suggestions list drops submissions older than 30 days. The app deletes them on startup, when the list loads, and once an hour after that.
- Files: `app/infra/suggestions.py`, `app/main.py`, `app/templates/suggestions.html`, `app/templates/partials/page_skeletons.html`.

### 2026-12-29 13:12 — Manual topic delete uses a trash icon
- Pasted Manual brief and Suggestion rows show a trash icon instead of a Delete label. The icon still opens the Confirm / Cancel alert.
- Files: `app/templates/partials/stages/stage_0_research.html`, `app/static/css/app.css`.

### 2026-12-29 13:10 — Delete on Manual / Suggestions topics
- Pasted Manual brief and Suggestion rows show Delete instead of the inspect arrow. Delete opens a Confirm / Cancel alert, then removes that topic from Trend Research.
- Files: `app/templates/partials/stages/stage_0_research.html`, `app/ui.py`, `app/trends/store.py`, `app/static/{js/ui.js,css/app.css}`.

### 2026-12-29 13:05 — Find Trends keeps Manual / Suggestions; job alerts wait to return
- Find Trends refreshes All signals, Mainstream, and Social proof. Pasted Manual / Suggestions topics stay until the 06:00 EST Agent 0 schedule.
- Closing a sticky script or pitch alert hides it, then it can appear again after 12 seconds if that job is still running.
- Files: `app/trends/{scheduler,mockup_job,research_ui}.py`, `app/infra/temporal.py`, `app/static/js/ui.js`, `tests/test_trend_manual_refresh.py`.

### 2026-12-29 13:00 — Dashboard Catalog and Store chips are links
- On the dashboard merch cards, Catalog opens the Merch Products page. Store opens the connected Shopify storefront in a new tab.
- Files: `app/templates/dashboard.html`, `app/templates/partials/dashboard_merch_sales.html`, `app/merch/{store,routes}.py`, `app/ui.py`, `app/static/css/app.css`.

### 2026-12-29 12:55 — Merch product cards stay the same size
- Merch Products cards share one height. Long color lists stay on one line and end with +N more. Opening that control lists every color without changing the card size.
- Files: `app/templates/partials/{merch_options,merch_setup,merch_catalog_picker}.html`, `app/static/css/app.css`, `app/static/js/ui.js`.

### 2026-12-29 12:50 — Merch card Edit Merch and Manage buttons
- Edit Merch sits under Download print file and reopens the design settings. Unpublished Printify drafts can be edited; generating a new image removes those drafts.
- Manage is a button on the right of the merch heading, sized to that heading. The Products count no longer includes the Manage link.
- Files: `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`, `app/merch/pipeline.py`, `tests/test_merch_pipeline.py`.

### 2026-12-29 12:45 — Printify previews show every selected color
- Printify already created every selected color. The review card kept only the first mockup, so the other colors were hidden.
- Each product preview now shows one front mockup per selected color. Existing drafts pick up the missing color previews when the card loads.
- Files: `migrations/011_merch_color_mockups.sql`, `app/merch/{pipeline,store}.py`, `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-29 12:05 — Approved Pitches column renamed to Current Stage
- The Approved Pitches table header now reads Current Stage instead of Status.
- Files: `app/templates/partials/stages/stage_0_history.html`, `app/templates/partials/page_skeletons.html`.

### 2026-12-29 11:25 — Merch Products moved to the sidebar
- Merch Products is now its own left-sidebar menu and page at `/merch-products`. Settings no longer includes that section.
- Manage and Add products links from the Publishing merch card go to the new page. The page links to Settings when Printify is not connected.
- Files: `app/templates/merch_products.html`, `app/templates/base.html`, `app/templates/settings.html`, `app/templates/partials/{merch_setup,merch_image_card,merch_catalog_picker,page_skeletons}.html`, `app/merch/routes.py`, `app/static/js/ui.js`.

### 2026-12-29 11:20 — Design settings before generating the merch image
- Approving the master video no longer starts the merch image. The Merch Image section first asks for the merch line, character, pose, template, and an optional description, then generates on request.
- Pose and template are preset lists with a Custom option. All choices go into the image prompt and are saved on the drop.
- Edit design reopens the settings until products exist in Printify. A failed regeneration keeps the earlier image.
- Files: `migrations/010_merch_design_choices.sql`, `app/merch/{design_options,designer,pipeline,routes,store}.py`, `app/ui.py`, `app/main.py`, `app/templates/partials/{merch_design_form,merch_image_card,page_skeletons}.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-28 19:06 — Approved Pitches status shows the current agent
- The Status column on Approved Pitches now names the agent the episode is at, such as A1 Scriptwriter or A3 Publishing & Merchandising, using the same stage the Open button resumes.
- Files: `app/ui.py`, `app/templates/partials/stages/stage_0_history.html`.

### 2026-12-28 18:52 — Removed store links from the merch card
- The Publishing step no longer lists Shopify store links under the merch products. The links are still saved.
- Files: `app/templates/partials/merch_image_card.html`, `app/merch/pipeline.py`, `app/static/css/app.css`.

### 2026-12-28 18:30 — Social platform logos on the Publishing step
- Replaced the YT, TT, and IG labels on the social cards with the YouTube, TikTok, and Instagram logos.
- Files: `app/templates/partials/stages/stage_4.html`, `app/static/css/app.css`.

### 2026-12-28 18:05 — Merch built from raw Printify catalog products
- Replaced the picker of existing Printify products with raw catalog products configured in a new Settings section, Merch products (search the catalog, set provider, colors, sizes, and price).
- On the Publishing step, each selected product can have its colors, sizes, and price adjusted. Create previews makes Printify drafts and shows mockups; Approve queues them for Shopify with the episode, or Publish to Shopify now sends them immediately. Edit selection replaces only changed drafts.
- Printify image upload now sends the file contents, because Printify failed to fetch signed S3 links.
- Dashboard Total Merch Sales now comes from Printify orders.
- Files: `migrations/009_merch_raw_products.sql`, `app/merch/{catalog,pipeline,routes,store,printify_client,sales}.py`, `app/templates/settings.html`, `app/templates/dashboard.html`, `app/templates/partials/{merch_image_card,merch_catalog_picker,merch_options,merch_setup,merch_setup_search,merch_setup_editor,dashboard_merch_sales}.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-28 15:27 — Cleaner Printify option labels
- Option rows in the merch picker are labeled Colors and Sizes, and product details load in parallel.
- Files: `app/merch/catalog.py`.

### 2026-12-28 15:23 — Grouped Printify products and showed their options
- The merch picker groups the user's Printify products by category and shows each product's enabled colors, sizes, and other options.
- Files: `app/merch/catalog.py`, `app/merch/routes.py`, `app/templates/partials/merch_catalog_picker.html`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-28 14:15 — Merch picker lists only the user's Printify products
- The picker now shows the products under My products in the connected Printify shop instead of the full Printify catalog.
- Each selected product is used as a template: the new product keeps its blueprint, print provider, enabled variants, per-variant prices, and print area, and gets the episode's merch image.
- Products created by the app are tagged `crash-out-studio` and left out of the picker. Templates are stored as `pf-<product id>` blanks.
- Files: `app/merch/catalog.py`, `app/merch/printify_client.py`, `app/merch/pipeline.py`, `app/merch/routes.py`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/partials/merch_image_card.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `tests/test_merch_pipeline.py`.

### 2026-12-28 14:10 — Simplified Printify/Shopify settings card
- Renamed the Shopify settings card to Printify/Shopify and kept only the Printify token input. The Shopify-linked Printify shop is found automatically.
- A connected token is shown as a short masked value (`••••...abcd`).
- Tidied the product picker against the live Printify catalog: removed tie-dye tees, blankets, steins, color-changing mugs, and duplicate entries.
- Files: `app/templates/settings.html`, `app/static/css/app.css`, `app/merch/routes.py`, `app/merch/pipeline.py`, `app/merch/store.py`, `app/merch/catalog.py`, `app/publish/credentials.py`, `tests/test_merch_pipeline.py`.

### 2026-12-28 13:55 — Printify product selection beside the merch image
- The merch card on the Publishing step loads the Printify catalog beside the image, grouped into T-shirts, hoodies, sweatshirts, mugs, and caps, with filtering and search.
- Approve creates the selected products in Printify with the merch image, choosing a print provider and black/white variants. They are published to Shopify when the episode is published.
- New drops no longer get the fixed set of five products; selected catalog products are stored as `bp-<blueprint id>` blanks.
- Printify can be connected on its own; Shopify app credentials are optional.
- Files: `app/merch/catalog.py`, `app/merch/pipeline.py`, `app/merch/routes.py`, `app/merch/store.py`, `app/merch/printify_client.py`, `app/publish/credentials.py`, `app/templates/partials/merch_image_card.html`, `app/templates/partials/merch_catalog_picker.html`, `app/templates/settings.html`, `app/static/css/app.css`, `app/static/js/ui.js`, `tests/test_merch_pipeline.py`.

### 2026-12-28 13:29 — Removed the Merch punchline/Title badge
- The Scriptwriter step no longer shows the "Merch punchline/Title" badge beside the punchline.
- Files: `app/templates/partials/stages/stage_2.html`, `app/static/css/app.css`.
- Local only. Not committed, not deployed.

### 2026-12-28 13:28 — Removed the account connection hint on Publishing
- The "Connect or disconnect accounts in Settings." line under the platform status cards is gone.
- Files: `app/templates/partials/stages/stage_4.html`, `app/static/css/app.css`.
- Local only. Not committed, not deployed.

### 2026-12-28 13:28 — Merch image Approve button and editable punchline
- The merch image card now has an Approve button on the right with Download print file below it. Removed the "Used on all products" label and the update-punchline action.
- Only an approved merch image is sent to Printify and Shopify.
- A punchline edited on the Scriptwriter step is kept when Generate Video/Poster is clicked.
- Files: `app/merch/pipeline.py`, `app/merch/routes.py`, `app/merch/store.py`, `app/ui.py`, `app/agents/agent_m_orchestrator.py`, `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`, `app/static/js/ui.js`, `tests/test_merch_pipeline.py`.
- Local only. Not committed, not deployed.

### 2026-12-28 13:21 — One transparent merch image for every product
- Removed the separate cap design. One transparent image is created per episode and used on all products, including the cap.
- An image that comes back without a transparent background is generated once more, and rejected if it is still opaque.
- The Publishing step shows the single image on a checkerboard.
- Files: `app/merch/designer.py`, `app/merch/composer.py`, `app/merch/pipeline.py`, `app/merch/store.py`, `app/templates/partials/merch_image_card.html`, `app/static/css/app.css`, `.env.example`, `tests/test_merch_pipeline.py`.
- Local only. Not committed, not deployed.

### 2026-12-28 13:14 — Automatic merch image, Merch Drops page removed
- Approving the master video now creates the episode's merch image in the background from the script step's merch punchline. The Publishing step shows the image and its cap version and refreshes on its own while they are created.
- Removed the `/merch` pages, punchline candidates, design review, design upload and the Approve Shopify button. A finished image is ready straight away.
- When Printify and Shopify are connected, publishing the episode also sends the merch image to them, matching products in the Printify catalog automatically.
- Dropped the placeholder hoodie mockup and per-product previews.
- Files: `app/merch/*` (`candidates.py` replaced by `punchline.py`), `app/ui.py`, `app/main.py`, `app/agents/agent_3_publisher.py`, `app/publish/service.py`, `app/templates/partials/merch_image_card.html`, `partials/stages/stage_4.html`, `partials/page_skeletons.html`, `dashboard.html`, `app/static/css/app.css`, `app/static/js/ui.js`, `docs/ARCHITECTURE.md`, `tests/test_merch_pipeline.py`. Removed `merch.html`, `merch_drop.html`, `merch_catalog.html`, `partials/merch_drop_body.html`.
- Local only. Not committed, not deployed.

### 2026-12-28 12:46 — Instagram OAuth production readiness
- Requests that arrive through a reverse proxy always use the production Instagram callback, so the local HTTPS listener only runs for direct local requests.
- Files: `app/publish/oauth_routes.py`, `tests/test_instagram_oauth.py`.
- Local only. Not committed, not deployed.

### 2026-12-28 12:42 — Instagram OAuth works on the local server
- Local Instagram Connect ended on a 404 at `admin.crashout.tv`, because production does not have the relay yet.
- Local servers now use their own HTTPS listener at `https://localhost:8443/oauth/instagram/callback`, which hands the login to the local HTTP server. The production relay was removed. `https://localhost:8443/oauth/instagram/callback` was added to Meta's Valid OAuth Redirect URIs.
- The listener uses a localhost-only certificate in `data/local_tls/`, trusted for this Windows user.
- Validation: `tests/test_instagram_oauth.py` passes. A full Instagram login in Chrome returned to the local server and connected `@crashout.fans`.
- Files: `app/publish/instagram_local_relay.py`, `oauth_routes.py`, `instagram_oauth.py`, `app/auth/middleware.py`, `app/config.py`, `app/paths.py`, `app/main.py`, `.env.example`, `docs/Instagram_Connectivity.md`, `tests/test_instagram_oauth.py`.
- Local only. Not committed, not deployed.

### 2026-12-28 12:35 — Instagram Connect goes straight to OAuth
- The Crash Out Meta app's existing **Instagram API (Unified Login)** configuration (`1155736340715465`) is now the default for app `1877136729970201` and is set in the local `.env`. `INSTAGRAM_CONFIG_ID` still overrides it.
- The **Meta app setup** form and its save route were removed. The Instagram card in Settings now shows only Connect, Reconnect and Disconnect, like YouTube and TikTok.
- Meta requires HTTPS redirects, so a local server sends the login to the production callback with its loopback address signed into the OAuth state. Production verifies the signature and hands the login back. This works once production runs the same code.
- Validation: `tests/test_instagram_oauth.py` passes (8 tests). Reconnect in Settings opened Meta's login with the configuration ID.
- Files: `app/publish/instagram_oauth.py`, `oauth_routes.py`, `credentials.py`, `account_store.py`, `app/auth/routes.py`, `app/auth/middleware.py`, `app/templates/settings.html`, `.env.example`, `docs/Instagram_Connectivity.md`, `tests/test_instagram_oauth.py`.
- Local only. Not committed, not deployed.

### 2026-12-28 12:00 — Instagram connects through Meta OAuth
- Instagram Connect used to reuse a saved token, and the dashboard reconnected Instagram on its own after a Disconnect.
- Connect now opens Meta's Instagram Unified Login at `/oauth/instagram/start`. `/oauth/instagram/callback` checks the OAuth state, exchanges the code, reads the shared Instagram accounts and stores the token encrypted in `social_accounts` (`.env` only when Postgres is unavailable).
- Disconnect removes the Instagram token from the database and `.env`. The dashboard no longer reconnects Instagram and only shows live stats while connected.
- The manual token form in Settings is replaced by **Meta app setup** (App ID, App Secret, login configuration ID). `INSTAGRAM_CONFIG_ID` is new. An existing connection stays active until it is disconnected.
- Validation: `tests/test_instagram_oauth.py` passes with Meta mocked. The Graph lookups were checked with the current token. The full login needs a configuration ID and an HTTPS redirect.
- Files: `app/publish/instagram_oauth.py`, `oauth_routes.py`, `tokens.py`, `account_store.py`, `credentials.py`, `instagram.py`, `service.py`, `app/auth/routes.py`, `app/studio/analytics.py`, `app/config.py`, `app/templates/settings.html`, `partials/page_skeletons.html`, `.env.example`, `docs/Instagram_Connectivity.md`, `tests/test_instagram_oauth.py`.
- Local only. Not committed, not deployed.

### 2026-12-28 11:48 — Scriptwriter flags only copied dialogue lines and keeps character slang
- Agent 1 was retrying scripts over short phrases such as "poll says". The repetition check flagged any 2–4 word phrase seen in two earlier episodes, Character Library lexicon words, and repeated scene titles. "poll" came from the pitch itself; no hardcoded dialogue is sent to the scriptwriter.
- The check now compares whole dialogue lines. It flags a line of at least five words that is identical or nearly identical to a line in an earlier episode. Shared words, slang, and lexicon entries pass, and the merch hook is left out of the comparison. Scene titles are no longer checked.
- Each roster line now includes that character's lexicon as vocabulary-style examples. Chloe is described as using Gen Z slang. Whole-line catchphrases are still not sent.
- The final-attempt rewrite now changes only the copied dialogue lines, and the duplicate retry warning was removed.
- Validation: `tests/test_scriptwriter_repetition.py` passes; a mocked generation accepted a shared phrase on the first try and rewrote only a copied line. No saved script was flagged against its predecessors.
- Files: `app/agents/agent_1_scriptwriter.py`, `tests/test_scriptwriter_repetition.py`.
- Local only. Not committed, not deployed.

### 2026-12-28 11:30 — AI merch designs in S3 and a sturdier Printify/Shopify pipeline
- Approving a punchline now starts an AI design: OpenAI draws the whole graphic (character, pose, backing and lettering) on a transparent background, plus a wide version for caps. The character and pose pickers and the pose uploads are gone. Up to two Drops per episode.
- The Drop page shows the design on black and white with Approve, Reject, Regenerate and Upload. Approved designs wait as "Approved, ready to publish" until Shopify and Printify are connected.
- Merch images are written straight to S3 under `outputs/merch/` and served through signed links. Local disk is used only when S3 is not configured.
- Five default products in black and white: T-shirt, Hoodie, Sweatshirt, Mug and Cap. A Printify catalog picker and auto-match replace typing IDs.
- Printify upload endpoint fixed, large files go by S3 link, retries reuse created products, and products wait in a pending state until Shopify confirms them. Shopify API moved to 2026-10 and missing collections are created.
- Website shop links point to the episode's live product.
- Files: `app/merch/*`, `migrations/008_merch_ai_design.sql`, `app/templates/merch*.html`, `partials/merch_drop_body.html`, `partials/stages/stage_4.html`, `settings.html`, `app/main.py`, `app/paths.py`, `app/ui.py`, `app/agents/agent_3_publisher.py`, `app/public_api/`, `app/static/css/app.css`, `.env.example`, `docs/PUBLIC_API.md`, `tests/test_merch_pipeline.py`.
- Local only. Not committed, not deployed.

### 2026-12-24 19:31 — Episode Management Show/Hide restored
- Episode Management again has a Website column with Shown / Hidden and Hide / Show. Hide takes the episode off the public website list; Show puts it back. YouTube playback is unchanged: the Next.js site still lists whatever the public API returns and plays that record's `youtube_video_id`.
- The Shopify branch had dropped the column and the `web_records` context. The hide/show backend was still in place.
- Files: `app/ui.py`, `app/templates/episodes.html`, `app/templates/partials/page_skeletons.html`, `app/static/css/app.css`.
- Local only. Not committed, not deployed.

### 2026-12-24 18:51 — Credits OpenAI opens on 7d and loads on arrival
- Credits Usage now opens the OpenAI card on the 7-day window. Opening `/credits` fetches that window automatically, so the spend and token totals appear without clicking a chip.
- Files: `app/ui.py`, `app/templates/credits.html`, `app/templates/partials/credits_openai_card.html`, `app/templates/partials/page_skeletons.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 18:49 — Page loading layouts aligned with the live admin pages
- Agent M loading now uses the same hero, KPI tiles, jump bar, HITL cards, log board, Temporal block, and agent roster as the live board. At desktop width those blocks land on the same positions as the loaded page.
- The other admin loading placeholders were checked against their live pages and corrected where the layout jumped: Dashboard, Trend Research, Studio history and stages, Episode Management, episode records, Characters, Suggestions, Settings, Credits, and Notifications. Scriptwriter, Animation, Characters, Settings, and Notifications now match the live section heights.
- Files: `app/templates/partials/page_skeletons.html`, `app/templates/partials/skeleton_macros.html`, `app/static/css/app.css`, `app/static/js/ui.js`.
- Local only. Not committed, not deployed.

### 2026-12-24 18:28 — Task loading layout aligned with the live page
- The Task & Schedule loading placeholder now uses the same banner, wrapping subtitle, four metric tiles, pill filters, Completed table columns, and three-column Today / Upcoming Tasks cards as the live page. At desktop width the banner, filters, completed card, and queue cards land on the same positions as the loaded page.
- Files: `app/templates/partials/page_skeletons.html`, `app/static/css/app.css`.
- Local only. Not committed, not deployed.

### 2026-12-24 18:05 — Task loading skeleton matches the live page
- The Task & Schedule loading layout now follows the live page: banner title and actions on one row, four metric tiles, agent filter pills, the Completed table card, and the three-column Today and Upcoming Tasks cards.
- Files: `app/templates/partials/page_skeletons.html`, `app/static/css/app.css`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:57 — Queue cards fill the row and timing sits at the bottom
- Today and Upcoming Tasks headings now use the dark body color. Cadence and time lines, including Continuous Real-Time and Continuous 24/7 Heartbeat, sit at the bottom of each card in bold. The queue grid uses three wide columns so six cards fill two complete rows.
- Files: `app/static/css/app.css`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:53 — Live queue renamed and timing text darkened
- The queue section is now titled Live queue and Upcoming Tasks. Next is labeled Upcoming Tasks, with a little extra space above that group. Cadence lines such as Continuous Real-Time, and time windows such as Tomorrow 06:00 EST (America/New_York), now use the dark body color.
- Files: `app/templates/partials/agent_m_tasks_section.html`, `app/static/css/app.css`, `app/templates/partials/page_skeletons.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:46 — Live queue items render as cards
- Live queue & next runs now shows each Today and Next item as its own card, with the agent, status, task, target, and cadence or time window. Agent filters and paging still refresh the same section.
- Files: `app/templates/partials/agent_m_tasks_section.html`, `app/static/css/app.css`, `app/templates/partials/page_skeletons.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:42 — Task page drops the section heading and stats
- Task & Schedule no longer shows the Per-Agent heading, its short line, the Completed and Success Rate cards, or “Showing real completed executions with final status.” Agent selection now sits above the Completed and Live queue cards and still refreshes both.
- Files: `app/templates/partials/agent_m_tasks_section.html`, `app/templates/partials/page_skeletons.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:40 — Task heading and stats sit above the cards
- The Task & Schedule heading, its short line, and the Completed and Success Rate stats now sit above the cards. The Completed and Live queue cards start below that header. Agent filters stay on the Completed card and still refresh both cards.
- Files: `app/templates/partials/agent_m_tasks_section.html`, `app/templates/partials/page_skeletons.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:38 — Last 24 hours and live queue are separate cards
- Task & Schedule now keeps Completed (Last 24 Hours) in its own card and Live queue & next runs in a second card. Agent filters still refresh both cards together.
- Files: `app/templates/partials/agent_m_tasks_section.html`, `app/static/css/app.css`, `app/templates/partials/page_skeletons.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:36 — Task queue is one card
- Task & Schedule now shows one “Live queue & next runs” card instead of the separate Today and Tomorrow cards. Today lists the live agent, task, target, and status. Next lists the upcoming run, time window, and status. Pagination stays on each group when there is more than one page.
- Files: `app/templates/partials/agent_m_tasks_section.html`, `app/static/css/app.css`, `app/templates/partials/page_skeletons.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:32 — Agent M, Tasks, and Settings helper lines stay on one row
- Agent M and the Settings publishing and Telegram notes now use the full panel width so each highlighted description sits on one row on a wide desktop. The Task & Schedule banner line is shorter: “A0 to A4 studio flow, plus Agent M. Last 24 hours, today, and tomorrow.” The publishing note is shorter so it fits that same row.
- Files: `app/templates/agent_m.html`, `app/templates/tasks_schedule.html`, `app/templates/settings.html`, `app/static/css/app.css`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:26 — Website details helper copy stays on one row
- Gate 4 Website details now shows one helper line: visitors see the episode after it reaches Episode Management, and a title change still renames it everywhere except merch text and posts already published. The line uses the full panel width so it stays on a single row on a wide desktop.
- Files: `app/templates/partials/episode_website_form.html`, `app/static/css/app.css`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:21 — Removed the Website details “Not live yet” tag
- Website details no longer shows the orange “Not live yet” badge on Gate 4 or the episode record. The note that the episode goes on the website once it reaches Episode Management is unchanged.
- Files: `app/templates/partials/episode_website_form.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:14 — Website details categories match the suggestion form
- Website details now uses the same ten categories as `POST /api/public/suggestions`: Tech Burnout, Work Drama, School Stress, Family Chaos, Dating & Relationships, Roommate Wars, Neighbor & HOA Beef, Money Problems, Customer Service, Everything Else. Old episode slugs map onto those labels. The public episode `category` field and filter use the same labels; legacy slug filters still work.
- Files: `app/public_api/services/episodes.py`, `app/public_api/services/admin.py`, `app/public_api/services/sync.py`, `app/public_api/routes/episodes.py`, `migrations/007_website_suggestion_categories.sql`, `docs/PUBLIC_API.md`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:08 — Gate 4 Reset sits before Approve all
- Social platforms now has a Reset button immediately before Approve all. Reset clears YouTube, TikTok, and Instagram approvals, puts those cards back to Approve, and keeps the current scroll position. Published cards stay Published. Shopify approval is unchanged.
- Files: `app/templates/partials/stages/stage_4.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `app/ui.py`.
- Local only. Not committed, not deployed.

### 2026-12-24 17:02 — Gate 4 Approve stays put and flips to Approved at once
- Clicking Approve YouTube, TikTok, Instagram, Shopify, or Approve all now marks the card Approved immediately and keeps the current scroll position. The save no longer rebuilds the whole Studio workspace.
- Files: `app/templates/partials/stages/stage_4.html`, `app/static/js/ui.js`, `app/ui.py`.
- Local only. Not committed, not deployed.

### 2026-12-24 16:42 — Removed Merch Drops from the sidebar
- The admin sidebar no longer lists Merch Drops. `/merch` is still reachable from Gate 4 and the dashboard.
- Files: `app/templates/base.html`.
- Local only. Not committed, not deployed.

### 2026-12-24 16:38 — Live: pulled master `097405f`
- Fast-forwarded `/var/www/Crash_Out` from `3a55372` to `097405f` and restarted `crashout.service`. Login, public homepage, episodes, and characters returned 200.
- This brings live the required `consent_accepted` field on `POST /api/public/suggestions`. Missing/`false` returned 422. A verification submit with `true` stored consent, timestamp, and policy version `2026-12-24`, then the test row was deleted. Migration `006_suggestion_consent.sql` applied.
- Backup: `~/deploy-backups/20261224_110825-pull-master/` (`db.sql`, `.env`, `git_head.txt`).
- Local session note only. Not committed.

### 2026-12-24 16:34 — Suggestions form: required consent_accepted
- `POST /api/public/suggestions` now requires `consent_accepted: true`. Missing, `false`, or a non-boolean is `422` with `errors.consent_accepted`. Accepted rows store `consent_accepted`, server-side `consent_accepted_at`, and `consent_policy_version` (`2026-12-24`, or `SUGGESTION_CONSENT_POLICY_VERSION`).
- Existing suggestions keep `consent_accepted = false` with no timestamp. The website Next.js form already sends the boolean.
- Files: `app/public_api/routes/suggestions.py`, `app/infra/suggestions.py`, `migrations/006_suggestion_consent.sql`, `docs/PUBLIC_API.md`, `.env.example`.
- Validation: local TestClient against Postgres. Missing/`false`/`"true"` returned 422; `true` returned 201 and stored consent, timestamp, and policy version. Test row deleted.
- Live as of the `097405f` pull above.

### 2026-12-24 14:05 — Public API: YouTube video IDs for website playback
- Homepage `latest_episodes`, the episodes list, episode detail, `next_episode`, `more_like_this`, and character `highlight_episodes` now include `youtube_video_id`. Existing fields stay, including `video_url` and `view_count`. Homepage cards also include `thumbnail_url` (same image as `poster_url`). Nested next/more cards also include `id`.
- The ID comes from the episode's YouTube publish result (`video_id` or Shorts URL), then from a published `publish_jobs` row. It is `""` when that episode has no recorded YouTube upload. Django does not fetch YouTube view counts.
- Files: `app/public_api/schemas.py`, `app/public_api/services/episodes.py`, `app/public_api/routes/homepage.py`, `app/public_api/repository.py`, `docs/PUBLIC_API.md`.
- Local only. Not committed, not deployed.

### 2026-12-24 13:33 — Live: pulled master `5933d64`
- Fast-forwarded `/var/www/Crash_Out` from `aa0f9c2` to `5933d64` and restarted `crashout.service`. Login, public characters, and public episodes returned 200.
- This brings live the stale-notification resolver: missing episodes, passed gates, and cleared Agent M incidents no longer stay unread.
- Notifications still show 3 unread: Summit Gate 4, Algorithm Has Bangs Gate 3, and Judge Gate 3.
- Backup: `~/deploy-backups/20261224_080234-pull-master/` (`db.sql`, `.env`, `git_head.txt`).
- Local session note only. Not committed.

### 2026-12-24 13:05 — Admin leftovers: stale alerts and unpublished originals
- Local code now marks unread HITL alerts read when the episode is gone, and marks unread error alerts read when Agent M no longer lists that incident. Deleting an episode also runs that cleanup.
- Local: retired the leftover original `Portrait of a Bad Hair Day` (`ep_1796981930`). The published copy `ep_1797941524` stays. Backup: `temp/admin_cleanup_20261224_130243/`.
- Live: retired the leftover original `The Hailstorm Exception` (`ep_1797105861`). The published copy `ep_1797941591` stays on the website. Marked the deleted-episode Gate 2 alerts and the old Vidu 504 alert read. Unread is now Summit Gate 4 plus the two live Gate 3 reviews. Restarted `crashout.service` so Studio dropped the deleted original. Backup: `~/deploy-backups/20261224_073356_admin_cleanup/`.
- Live git is still `aa0f9c2`. The notification resolver change is local only until the next push and pull.
- Local session note only. Not committed.

### 2026-12-24 12:54 — Live: pulled master `aa0f9c2` and rechecked admin
- Fast-forwarded `/var/www/Crash_Out` from `2bfb532` to `aa0f9c2` and restarted `crashout.service`. Login, public characters, and public episodes returned 200.
- Public episode detail `video_url` is `/api/v1/public/episodes/{slug}/video.mp4`. The three published episodes play from that path. Hailstorm homepage and episode-page playback used the clean slug URL.
- Dashboard, Animation & Rendering, and Agent M say ~11s clips. Episode Management titles are The Hailstorm Exception, Generational Meltdown, and The Crash Out. Linda’s library quote has no trailing ellipsis. Summit artwork is Ready.
- Published Hailstorm Gate 2/3/4 alerts cleared. Unread still includes Gate 4 for the original Hailstorm copy still in Studio, Summit Gate 4, two live Gate 3 episodes, seven Gate 2 alerts for deleted episodes, and one old Vidu 504 alert.
- Backup: `~/deploy-backups/20261224_071721_pull_master/`.
- Local session note only. Not committed.

### 2026-12-24 12:50 — Local admin: clean public video URL, stale HITL alerts, ~11s labels
- Public episode `video_url` is now `/api/v1/public/episodes/{slug}/video.mp4`. That path plays the merged file and no longer shows an internal folder name such as `Test Copy`. The old `/outputs/episodes/...` URL still plays.
- Unread HITL notifications are marked read once that episode has passed the gate or reached Episode Management. A published leftover such as The Hailstorm Exception no longer stays on Notifications as waiting for Gate 2, 3, or 4. An episode still waiting at its current gate keeps that alert.
- Dashboard, Animation & Rendering, and Agent M now say ~11s clips, matching Scriptwriter.
- Local only. Not committed, not deployed. Live remains `2bfb532` until the next push.

### 2026-12-24 12:33 — Live: pulled master `2bfb532`
- Fast-forwarded `/var/www/Crash_Out` from `0c0033a` to `2bfb532` and restarted `crashout.service`. Login and the public characters API returned 200.
- This brings live the Characters Library one-form editor, Credits by Clip, Episode clips, hidden `(Test Copy)` titles, and the remaining clip labels.
- Backup: `~/deploy-backups/20261224_070205_pull_master/` (`db.sql`, `.env`, `git_head.txt`).
- Signed-in live screens were not clicked through after the restart.

### 2026-12-24 12:28 — Local admin: hide Test Copy; remaining clip labels
- Dashboard titles drop a trailing `(Test Copy)` / `(copy)` marker. The stored episode name is unchanged. Episode Management, Task & Schedule, Studio, Agent M, and the episode record now show `Portrait of a Bad Hair Day`.
- Remaining admin labels that still said scene now say clip: Scriptwriter Generate/Regenerate, Action & Blocking, SFX, Credits empty states, episode-record empty state, Agent M metrics, and Task & Schedule stitch copy.
- Local only. Not committed, not deployed.

### 2026-12-24 11:51 — Characters Library: one form
- Characters Library is one save form. Website copy (show on site, tagline, role line, quotes, bio, stress, family dynamics) sits with the library fields. The separate Website profile section is gone.
- Dropped from the editor because the scriptwriter, Vidu, and the public character page do not use them: psychological profile, style, relationship dynamics, lexicon, catchphrases, crash-out trigger, and the visual prompt helper. The portrait PNG stays the look. Bio is the website text. Stored library values for the dropped fields stay in the file.
- Save writes the library and the website page together. New characters get their bio on the website row, hidden until someone ticks Show on website.
- Local Linda website signature quote no longer ends with "...". Live was already corrected.

### 2026-12-24 11:22 — Live title, Linda quote, Summit artwork; clip labels locally
- Live: renamed `ep_1797941591` from "The Hailstorm Exception (Test Copy)" to "The Hailstorm Exception". Episode Management and the episode record now show that title. The website title and address were already correct.
- Live: Linda's website signature quote is now "I am cleansed, I am light, I release judgment." The saved text had ended with "...".
- Live: created the Summit Snooze Patrol hero banner and poster. Animation & Rendering shows both as Ready.
- Live: Linda's character-library catchphrase no longer ends with "...".
- Local only, not deployed: Credits "Credits by Clip" and "Vidu clip credits"; Animation & Rendering "Episode clips"; Episode Management pitch footer "generated into the episode". Seed quote and Linda catchphrases no longer end with "...".
- Left as they are, at the user's request: Approved Pitches title wrapping, and the partial header alignment. Trend Research stays dated December 23 until the daily run.

### 2026-12-23 19:49 — Live: deployed `0c0033a`, deleted 13 episodes without video
- Deployed the Credits list change and the Settings fix. No errors after the restart; signed-in pages not clicked through.
- At the user's request, deleted 13 live episodes that had no video (EP-4, EP-6, EP-8, EP-9, and those dated Nov-26 x3, Dec-04, Dec-10, Dec-10 (3), Dec-17, Dec-21 x2) and their leftover catalog entries. 9 episodes remain. Their stored topics went with them, so Trend Research may suggest those topics again.
- Restore from `~/deploy-backups/20261223_141819_delete13/` on the server (`db.sql.gz`, `episode-files.tar.gz`).

### 2026-12-23 19:43 — Credits Usage: rendered episodes only, pagination (local, not deployed)
- The episode breakdown lists only episodes with video renders. No episodes were deleted.
- New `render_costs()` in `app/studio/generation.py`: cost ledger rows copied onto another episode count once, on the oldest one. Used by `/credits` and the sidebar "Used" total (live: 1584 becomes 1089, because of the Hailstorm Test Copy).
- 10 rows per page; search is now server-side (`?q=`, `?page=`), in `app/ui.py` and `app/templates/credits.html`.

### 2026-12-23 19:41 — Live Vidu authentication fix; Settings 500 (second cause)
- Live: the Vidu key saved in user 2's Settings returned 403 and overrode the working `.env` key. Cleared the saved key with `update_vidu_settings(2, clear_api_key=True)` and restarted. The app now reads the balance (21,255 credits). The old encrypted value is in `~/deploy-backups/20261223_140003/db.sql.gz`.
- Code (local only, **not deployed**): `/settings` still fails on live with `No filter named 'strip_stamps'`. `app/ui.py` now shares all its Jinja filters and globals with the Settings environment in `app/auth/routes.py`. Checked locally: `/settings`, `/`, `/studio`, `/notifications` return 200.

### 2026-12-23 19:31 — Deployed `6fbe755` to live
- Pulled `master` on the server and restarted. Includes all of today's work above (entries saying "not deployed" are now live), the Settings crash fix and migration 005. Backup (DB, `.env`, state JSON): `~/deploy-backups/20261223_140003/`.
- Verified: service active, login 200, `published_at` nullable, no errors since restart, public episode (3) and character APIs. Signed-in screens not clicked through.

### 2026-12-23 19:21 — No more cut-off text
- Website synopsis and description are saved and written whole (no 160/360 limit, no "..."). Before AI copy arrives, the synopsis is the pitch's first sentence. Synopsis and character quote boxes grow to fit.
- Removed ellipses and line clamps on dashboard screens (Trend Research, notifications, suggestions, clip tabs, errors, names). Silent limits on character website text and pasted topics are gone.
- News and Reddit excerpts keep whole sentences (`app/trends/excerpt.py`). Topics already stored stay as they are until the next Find Trends.
- Still limited on purpose: platform posting limits (YouTube title 100), database columns (title, web address, stress label) and text sent to AI models.
- Files: `app/public_api/services/`, `app/trends/`, `app/ui.py`, `app/engines/vidu_engine.py`, `app/studio/script_job.py`, `app/templates/`, `app/static/css/app.css`. Checked in-process; not looked at in a browser. Not committed or deployed.

### 2026-12-23 19:17 — Publishing & Merchandising: one card per section
- A3 was a single card. Now four: page header with platform connections, Social platforms, Shopify merch drop, Website details. The loading skeleton is split the same way.
- Files: `partials/stages/stage_4.html`, `partials/episode_website_form.html`, `partials/page_skeletons.html`, `app/static/css/app.css`. Markup checked by rendering; not looked at in a browser. Not committed or deployed.

### 2026-12-23 19:14 — Fixed: Settings page crashed (500)
- `base.html` calls `newsletter_page_enabled()`, which was registered only in `app/ui.py`'s template environment. Settings is rendered by `app/auth/routes.py`, which has its own. Registered it there too.
- Introduced with `65852c6`, so **live has the same fault** until this is deployed.
- Files: `app/auth/routes.py`. Settings and the main pages return 200 in-process. Not committed or deployed.

### 2026-12-23 19:11 — Trend Research: date beside the list title
- Removed the status line under "Today's top 10 viral topics" (board policy, raw hits, cross-social count). The date now sits next to the title in small grey text; the loading skeleton matches.
- The page intro now ends "into a Crash-Out episode" (was "scene"): `partials/stages/stage_0.html`, `partials/page_skeletons.html`.
- Files: `partials/stages/stage_0_research.html`, `partials/skeleton_macros.html`, `app/static/css/app.css`. Not committed or deployed.

### 2026-12-23 19:08 — Approved Pitches "View" shows only that episode's pitch
- The popup no longer has previous/next arrows through other episodes on the same topic. Trend Research "View Pitch" keeps them.
- Files: `app/ui.py`. Checked 21 local popups in-process (10 on shared topics). Not committed or deployed.

### 2026-12-23 19:07 — AI Production Studio opens on the newest episode
- Opening the Studio from the menu selects the top Approved Pitches row, not the last episode used. Links with `episode=` and the stage tabs keep the current choice.
- Approved Pitches now stays newest-episode first. It was sorted by `updated_at`, which every full save rewrites, so a renamed episode could jump to the top for a while.
- Files: `app/ui.py`. Checked in-process with saves stubbed; not looked at in a browser. Not committed or deployed.

### 2026-12-23 19:05 — A title change renames the episode everywhere
- Saving a new title in "Website details", or renaming in the Studio or Episode Management, now updates the episode, script, pitch, unpublished social posts, catalog item and website. Before, a website save changed only the website.
- Unchanged on purpose: merch text, posts already published, past notifications, and the web address of a live page (a page not live yet follows the new title). The `EP_` stamp is kept.
- Files: `app/studio/rename.py` (new), `app/public_api/services/admin.py`, `app/ui.py`, `partials/episode_website_form.html`, `docs/PUBLIC_API.md`. Checked in-process with file writes and OpenAI stubbed; not looked at in a browser. Not committed or deployed.

### 2026-12-23 19:08 — Website details on the Publishing & Merchandising page
- A3 shows the "Website details" form, so the text can be checked before the episode is live. It is still on the episode record too.
- The website row is now created early (with a video, `published_at` empty, not public) and gets its date when the episode reaches Episode Management. Migration `005_website_draft_episodes.sql`.
- Files: `app/public_api/`, `app/ui.py`, `app/templates/partials/stages/stage_4.html`, `episode_website_form.html`. Checked in-process against the local database with OpenAI stubbed; not looked at in a browser. Not committed or deployed.

### 2026-12-23 18:56 — Deployed `65852c6` to live; renamed two episodes
- Pulled `master` on the server and restarted. Backup (DB, `.env`, episode JSON): `~/deploy-backups/20261223_132551/`.
- With the service stopped, renamed "Episode 1 - TikTok Trends: ..." to "The Crash Out" (`the-crash-out`) and "Episode 2 - TikTok Trends: ..." to "Generational Meltdown" (`generational-meltdown`).
- Verified: service active, login 200, no errors in the first minute, public episode and character APIs. Signed-in screens not clicked through.

### 2026-12-23 18:50 — Episode titles without the queue stamp; Date column
- Dashboard screens show only the episode title. Studio Approved Pitches, Episode Management and Credits have a Date column; the rename pencil now sits before the title.
- Stored titles keep the `EP_YYYY-Mon-DD (n)` stamp (date and same-day order), and a rename preserves it. Helpers are in `app/studio/naming.py`.
- Files: `app/studio/naming.py`, `app/studio/script_job.py`, `app/state.py`, `app/ui.py`, `app/templates/`. Checked by rendering the pages in-process; not looked at in a browser. Not committed or deployed.

### 2026-12-23 18:45 — Website management in the dashboard
- Episode Management has a Website column to hide or show each episode. The episode record page has "Website details": title, web address, synopsis, description, category and characters. A Studio rename now updates the website title.
- Characters Library has "Website profile" (all character page text and "Show on website") and lists the episodes featuring the character. Newly added characters can now appear on the website, and in the banner and poster when the script casts them.
- Newsletter page (search, delete, CSV export) is built but switched off for a later release (`NEWSLETTER_PAGE_ENABLED` in `app/ui.py`): no menu item, `/newsletter` returns 404. Website signups are still collected.
- Decided: episodes appear automatically once in Episode Management; banners and posters stay per episode.
- Migration `004_website_admin.sql` (applied locally). Checked in-process against the local database (28 checks) and partly in the browser. The 2 Agent M retry test failures also happen without this change. Not committed or deployed.
- Files: `app/public_api/` (`services/admin.py` new), `app/ui.py`, `app/studio/episode_info.py`, `app/templates/`, `app/static/`, `docs/PUBLIC_API.md`.

### 2026-12-23 17:40 — Public website API deployed to live (`9fc920b`)
- Pulled `master`, added `PUBLIC_BASE_URL=https://admin.crashout.tv` to live `.env`, linked the six test images to their episodes (none regenerated), restarted. Migrations 002/003 applied. DB and `.env` backups are in `~/deploy-backups/` on the server.
- Verified: all public endpoints, images, video, voice clips, CORS, and the suggestion form on `crashout.tv` (test rows removed).
- Open on the website side: still in mock mode; newsletter proxy not configured; `next/image` rejects `admin.crashout.tv` URLs.
- Open on our side: two episode titles start with "Episode N - TikTok Trends"; signed-in admin screens not clicked through on live.

### 2026-12-23 — Agent M: Refresh updates the whole board; Agent 0 button removed
- Refresh reloaded only the lists, so the header figures and tab counts stayed stale and the click looked dead. The telemetry refresh (button and 15s poll) now updates them too; the button spins and a toast shows the time.
- Removed "Run Agent 0 Ingest" and its now-unused route `/agent-m/trigger-agent0`. Trend Research and the daily schedule still run the ingest.
- Files: `app/templates/agent_m.html`, `partials/agent_m_header.html` (new), `partials/agent_m_telemetry.html`, `partials/page_skeletons.html`, `app/ui.py`, `app/static/css/app.css`.

### 2026-12-23 — Notifications: counts update on Mark Read, no pink rows
- Mark Read and Mark All as Read now refresh the list, the "Unread" chip and the bell without a page reload, keeping the current tab and page. Before, only the button changed.
- The bell no longer shows a cached (up to 45s old) count after marking read or on this page.
- Unread rows lost the pink background and side bar, and all "Open" buttons share one outline style.
- Files: `app/templates/notifications.html`, `app/templates/base.html`, `app/ui.py`, `app/static/css/app.css`.

### 2026-12-23 — Episode record page: cleaner header, prompt arrow, artwork review
- Removed the repeated title and description above the clip tabs; the back-button title row now has the same space (12px) on all sides.
- The Vidu Q4 prompt row shows an open/close arrow instead of "(Raw prompt)".
- The hero banner and poster, with Regenerate, sit beside Clip 5 as on Animation & Rendering. The artwork endpoints take `episode_id` so they act on the episode shown, not the Studio's active one.
- Files: `app/templates/episode_record.html`, `partials/artwork_slot.html` (new), `partials/episode_artwork_panel.html`, `partials/scene_videos_grid.html`, `partials/page_skeletons.html`, `app/static/css/app.css`, `app/ui.py`.

### 2026-12-23 — Scriptwriter button is now Generate Video/Poster
- One click queues the clips and creates any missing hero banner and poster (already wired; the label now says so). The same label is used in the hints that point to the button.
- A click now retries images at once after an earlier failure, instead of skipping them for an hour (or for good after three tries). Existing images are not remade; the toast says when images are being created.
- Files: `app/templates/partials/stages/stage_2.html`, `stage_3.html`, `partials/scene_videos_grid.html`, `partials/render_status_panel.html`, `app/studio/artwork.py`, `app/studio/worker.py`, `app/ui.py`.

### 2026-12-23 — Test artwork placed on the live server (before the code push)
- Hero banner and poster for the 3 live Episode Management episodes, made locally from live's scripts and copied to live `outputs/website/artwork/` (also in S3). No live code, database or service change. All 6 URLs under `https://admin.crashout.tv/outputs/website/artwork/` return 200.
- They are **not linked** to the episodes yet: live has no `episode_artwork` table until the deploy. To reuse them, insert these rows after the migration and **before** restarting the service, or the website sync generates new ones.
  - `ep_1794920700`: hero `episode-2-tiktok-trends-generational-meltdown-hero-1798024822-15abcc.webp`, poster `episode-2-tiktok-trends-generational-meltdown-poster-1798024828-f95de8.webp`, source_hash `0516e19e40fa0744b25165547de7e0228a4fa7ce1333e9f6356e0859995ced43`
  - `ep_1794988800`: hero `episode-1-tiktok-trends-november-2026-the-crash-out-hero-1798024947-0ae65d.webp`, poster `episode-1-tiktok-trends-november-2026-the-crash-out-poster-1798024882-ee1c21.webp`, source_hash `cb67b5ba9baf60bb15bc99304159236647903351b6da9a2b1c5606da3d3c48a0`
  - `ep_1797941591`: hero `the-hailstorm-exception-hero-1798024878-77233a.webp`, poster `the-hailstorm-exception-poster-1798024881-47db22.webp`, source_hash `f68d8dc2826b309524eb7f58b499723403b4a20a6d7617b4ded02756e04a6890`

### 2026-12-23 — Poster lined up with the clip videos
- The poster is now the same size as a clip video, with the same top edge and button position; the banner fills the clip columns beside it. Buttons are full width and the image labels were removed.
- Files: `app/static/css/app.css`, `app/templates/partials/episode_artwork_panel.html`.

### 2026-12-23 — Confirm before regenerating artwork
- Regenerate on the hero banner and poster now opens the app's confirm popup first. Cancel sends nothing.
- The `?v=` on `app.css` and `ui.js` now changes when either file changes (before, only the stylesheet counted).
- Files: `app/templates/partials/episode_artwork_panel.html`, `app/static/js/ui.js`, `app/ui.py`.

### 2026-12-23 — Smaller poster preview
- On Animation & Rendering the 9:16 poster is now shown at the same height as the hero banner. Image files are unchanged.
- Files: `app/static/css/app.css`.

### 2026-12-23 — Artwork follows the cast height chart
- Banner and poster now attach the height chart from the Characters Library (when two or more cast members appear), as the video clips already do. Before, all characters came out about the same height.
- Image file names now include a random part, so episodes with the same title cannot overwrite each other.
- Files: `app/studio/artwork.py`, `docs/PUBLIC_API.md`.

### 2026-12-23 — Website artwork card moved into the clip grid
- The card now sits in the empty cells beside the last clip and shows only the hero banner and poster, each with Regenerate. The social cover is still saved for publishing later but is no longer shown.
- Files: `app/templates/partials/scene_videos_grid.html`, `app/templates/partials/stages/stage_3.html`, `app/templates/partials/episode_artwork_panel.html`, `app/ui.py`, `app/static/css/app.css`, `docs/PUBLIC_API.md`.

### 2026-12-23 — 9:16 poster and social cover (not published yet)
- Poster is now 9:16 (1152×2048), with the cast in one row in the middle so heads survive Instagram's square crop.
- New social cover: the poster plus the episode title drawn by code (Anton font), 1080×1920 JPEG, stored in S3, shown with Download under "Website artwork".
- Publishing is unchanged; no platform receives the cover yet. `cover_path(ep)` and `cover_url(ep)` are ready for that step (notes in `docs/PUBLIC_API.md`).
- Files: `app/studio/artwork.py`, `app/studio/artwork_cover.py`, `app/static/fonts/`, `app/ui.py`, `app/templates/partials/episode_artwork_panel.html`, `app/templates/partials/stages/stage_3.html`, `app/static/css/app.css`, `docs/PUBLIC_API.md`.

### 2026-12-23 — Episode hero banner and poster, reviewed with the video
- Queuing video clips now also creates the episode's hero banner (2048×848, layout of the reference banner) and poster, set in the script's `location` / `set_lock` with its characters and poses.
- New "Website artwork" section on Animation & Rendering shows both, with Regenerate per image. Stored in S3 and table `episode_artwork` (in migration 003); the website uses these.
- Better model: `gpt-image-2.6-sunburst`, high (about 7 cents per image), with one full-size reference per character. Fixes the double pupils seen with `gpt-image-2.5-flare` low.
- Website episodes are now exactly those in Episode Management.
- Files: `app/studio/artwork.py`, `app/studio/artwork_store.py`, `app/studio/episode_info.py`, `app/studio/worker.py`, `app/ui.py`, `app/templates/partials/episode_artwork_panel.html`, `app/templates/partials/stages/stage_3.html`, `app/static/css/app.css`, `app/static/assets/brand/hero_banner_reference.webp`, `app/public_api/`, `migrations/003_public_website.sql`.

### 2026-12-23 — Public APIs for the Next.js website
- Added `/api/v1/public/` homepage, episodes (list and detail), characters (list and detail), newsletter signup and artwork files. The suggestions form keeps `POST /api/public/suggestions`. Developer notes in `docs/PUBLIC_API.md`.
- New package `app/public_api/` (routes, services, repository, schemas) replaces `app/public_api.py`.
- Migration `003_public_website.sql`: `website_episodes`, `website_characters`, `newsletter_subscribers`.
- A background job writes website copy with OpenAI. A database lock stops two server processes paying for the same work.
- Security: `/outputs/` without sign-in now serves media files only. JSON files there (pipeline index, episode data, usage ledger) were downloadable by anyone; the live server still has this until deployment.
- Not available yet: per-episode view counts, store links and merch (`WEBSITE_SHOP_URL` empty).
- Files: `app/public_api/`, `migrations/003_public_website.sql`, `app/auth/middleware.py`, `app/main.py`, `.env.example`, `docs/PUBLIC_API.md`.

### 2026-12-23 — Loading placeholders match each page's layout
- Replaced the single generic placeholder with one per page (and per studio stage), built from each page's own containers, with real headings, tabs and column names. Trend Research's own loading state uses the same cards.
- Files: `app/templates/partials/page_skeletons.html`, `app/templates/partials/skeleton_macros.html`, `app/templates/base.html`, `app/templates/partials/stages/stage_0_research.html`, `app/static/js/ui.js`, `app/static/css/app.css`.

### 2026-12-23 — Faster page loads and loading placeholders
- Dashboard, Trend Research and Studio pages: server time about 650ms to about 130ms. Catalog JSON is re-parsed only when the file changes, output path calculation is cached, and the S3 file list refreshes in the background instead of during a page request.
- Shimmer placeholder (as on the dashboard metric cards) while the next page loads and while Trend Research topics load; the 500ms delay before the first Trend Research fetch is gone.
- Files: `app/core/catalog.py`, `app/infra/storage.py`, `app/ui.py`, `app/templates/base.html`, `app/templates/partials/stages/stage_0_research.html`, `app/static/js/ui.js`, `app/static/css/app.css`.

### 2026-12-23 — All text sizes up 1px
- Type scale now: stat 31px, title 27px, section 20px, card 17px, body and menu 15px, control 14px, meta 13px. Menu icons slightly larger.
- Menu widened from 232px to 242px so "Episode Management" stays on one line; Credits scene chips no longer wrap.
- Files: `app/static/css/app.css`, `app/templates/oauth_result.html`.

### 2026-12-23 — Roomier Trend Research header and Notifications rows
- Trend Research: more space around the list title, summary line and tabs; list rows and the detail card share the same side padding.
- Notifications: taller rows, two-line messages, plain time and Telegram text, buttons in one column, pink edge on unread. 6 per page (replaces the compact 8-per-page layout below).
- Files: `app/static/css/app.css`, `app/templates/notifications.html`, `app/ui.py`.

### 2026-12-23 — Compact Notifications page with numbered pager
- One compact row per alert: message on one line (full text on hover), Telegram status, time and actions on the right.
- 8 per page with the same numbered pager as other pages; an out-of-range page number shows the last page.
- Files: `app/templates/notifications.html`, `app/infra/notifications.py`, `app/ui.py`, `app/static/css/app.css`.

### 2026-12-23 — Ellipsis in page numbers
- Numbered pagers show the first, last and nearby pages with "..." for the rest (all pages when there are 5 or fewer): Agent M gates and incidents, Task & Schedule, Approved Pitches.
- Files: `app/agents/agent_m_orchestrator.py`, `app/templates/partials/` (Agent M and history), `app/static/css/app.css`.

### 2026-12-23 — Tighter spacing and larger text on all pages
- Large paddings, margins and gaps (0.75rem to 2.5rem) reduced by about a quarter; page edge spacing reduced too. Buttons, form fields, popups, sidebar and sign-in spacing unchanged.
- Type scale raised: stat 30px, title 26px, section 19px, card 16px, body 14px, control 13px, meta 12px.
- Files: `app/static/css/app.css`, templates and partials under `app/templates/`.

### 2026-12-23 — Narrower side margins on Trend Research
- Reduced the left and right spacing around the two cards so they use more of the screen width.
- Files: `app/static/css/app.css`.

### 2026-12-23 — Task & Schedule pagination and Agent M count
- Active & Upcoming (Today) and Scheduled (Tomorrow) now page at 6 items, using the same pager as Completed; each list keeps its own page.
- Today's list capped each gate at 3 episodes, so it showed 7 of the 22 the Agent M badge counts. It now lists every open episode.
- Sidebar badge sits beside the Agent M label instead of covering it.
- Files: `app/agents/agent_m_orchestrator.py`, `app/ui.py`, `app/templates/partials/agent_m_tasks_section.html`, `app/static/css/app.css`, `docs/SESSION_STATE.md`.

### 2026-12-23 — One type scale across the app
- Added seven size variables to `:root` in `app.css`: `--fs-stat` 28, `--fs-title` 24, `--fs-section` 18, `--fs-card` 15, `--fs-body` 13, `--fs-control` 12, `--fs-meta` 11. Body text now defaults to 13px.
- Replaced hard-coded `font-size` values in the stylesheet, templates and `ui.js` with these variables. Icon and symbol sizes are left as they were.
- New UI should use the variables, not raw sizes.
- Files: `app/static/css/app.css`, `app/templates/**`, `app/static/js/ui.js`, `app/ui.py`.

### 2026-12-23 — Approved Pitches: smaller type
- Reduced Approved Pitches sizes: title 33px to 25px (same as other pages), body 13px, buttons/headers 12px, badge/ID 11px.
- Measured rendered font sizes on every page for a future app-wide type scale (not yet applied).
- Files: `app/static/css/app.css`, `app/templates/partials/stages/stage_0_history.html`.

### 2026-12-23 — Trend Research gets its own sidebar page
- Added **Trend Research** to the sidebar below Dashboard (`/trend-research`): board, Find Trends and Manual topic (right-aligned), no agent bar.
- **AI Production Studio** (`/studio`) now always shows **Approved Pitches** (renamed from Work history) with the agent bar; A0/A1 step renamed to "Approved Pitches".
- Removed the Today's research / Work history toggle. The page decides the view, not a remembered session choice.
- Old `/studio?...research=today` links, and links to episodes still awaiting pitch approval, redirect to `/trend-research`.
- Files: `app/ui.py`, `app/templates/base.html`, `partials/stages/stage_0*.html`, `tasks_schedule.html`, `app/static/js/ui.js`, `app/static/css/app.css`.

### 2026-12-23 — Trend Research: header back to the studio size

- Today's research uses the same top bar, heading size and header spacing as the other studio pages again; spacing below the heading and inside the cards stays tight.
- Files: `app/static/css/app.css`.

### 2026-12-23 — Find Trends and the daily run clear Manual / Suggestions

- A successful Find Trends or scheduled scrape now removes pasted topics from Trend Research (that tab and All signals).
- Briefs are only marked `cleared`; pitches, episodes and the Suggestions page are unaffected. Topics added while the scrape runs stay.
- Files: `app/trends/store.py`, `app/trends/scheduler.py`, `app/trends/research_ui.py`, `app/ui.py`.

### 2026-12-23 — Trend Research: agent bar removed

- Today's research no longer shows the A0–A4 bar (it was inactive there). Other studio views keep it.
- Files: `app/templates/partials/workspace.html`, `app/static/css/app.css`.

### 2026-12-23 — Work history heading text

- Removed "Daily signals · Updated live" from Work history and reworded its description to match the current flow.
- Files: `app/templates/partials/stages/stage_0.html`.

### 2026-12-23 — Trend Research: tighter spacing, larger cards

- Reduced padding and margins on Today's research only (top bar, stage bar, heading and inside both cards); the stage bar no longer shows "Research mode" under each step.
- Files: `app/static/css/app.css`.

### 2026-12-23 — Trend Research: screen-sized cards; no scores on pasted topics

- Pasted topics show no score, score panel or Story overlap on any tab, including All signals.
- Both research cards now share a fixed height that fits the screen (at least 380px) and scroll inside; no change at 980px and below.
- Files: `app/templates/partials/stages/stage_0_research.html`, `app/static/css/app.css`, `app/static/js/ui.js`.

### 2026-12-23 — Manual / Suggestions tab: pitched topics only, no scores; closable Manual topic card

- The Manual / Suggestions tab lists only pasted topics that have a pitch. Un-pitched ones remain under All signals.
- Removed scores and Story overlap from that tab. Every pasted topic scored a fixed 27/100 (single "outlet").
- A later pitch no longer overwrites a pending Manual topic draft.
- Added a close button to the Manual topic card.
- Files: `app/trends/research_ui.py`, `app/ui.py`, `app/templates/partials/stages/stage_0_research.html`, `app/templates/partials/stages/stage_0.html`, `app/static/css/app.css`.

### 2026-12-23 — Suggestions: ten fixed categories

- The category filter always lists the ten website categories (`CATEGORIES`), plus any other value already saved. The public API still accepts any category text.
- Files: `app/infra/suggestions.py`.

### 2026-12-23 — Suggestions: centred Status and Actions columns

- Centred the Status heading and capsules, and the Actions heading and buttons.
- Files: `app/templates/partials/suggestions_list.html`, `app/static/css/app.css`.

### 2026-12-23 — Suggestions: View Pitch opens on the same page

- The eye button now opens the Episode Pitch popup on the Suggestions page instead of redirecting to Trend Research.
- Approving from there refreshes the list (status becomes Used) and keeps the filters; "View" on an approved pitch opens the studio.
- Removed the `?open_pitch=` redirect handling.
- Validation: in-process checks with the script job stubbed. A stub in that test reset local sample row 1; its pitch link was restored.
- Files: `app/ui.py`, `app/static/js/ui.js`, `app/templates/partials/suggestions_list.html`, `app/templates/partials/research_pitch_modal.html`.

### 2026-12-23 — Trend Research: Manual / Suggestions tab

- New "Manual / Suggestions" tab after "Social proof". Pasted topics also stay in "All signals"; they no longer appear under "Mainstream".
- One capsule tag per pasted topic: "Manual brief" or "Suggestion" (replaces "Manual brief" + "Manual"). The detail card uses the same name.
- Briefs now store `origin`; the two existing local suggestion briefs were updated in `manual_briefs.json`.
- Selecting a topic and Create/View Pitch also work on the new tab.
- Validation: rendered all four tabs in-process against local data.
- Files: `app/trends/store.py`, `app/trends/research_ui.py`, `app/ui.py`, `app/templates/partials/stages/stage_0_research.html`, `app/static/css/app.css`.

### 2026-12-23 — Suggestions: Create Pitch, Reject and Delete actions with automatic status

- Status is no longer picked by hand: New on submit, Reviewed once a pitch is created, Used once that pitch is approved (any Gate 1 approval path), Rejected on reject. A pitch deleted before approval puts the suggestion back to New.
- Icon actions per row: Create Pitch (turns into View Pitch, which opens the studio pitch popup), Reject and Delete.
- Create Pitch reuses the Trend Research manual-topic flow (`_create_pitch_from_brief`); only the story and category are sent to the AI. It does not overwrite a pending draft, and later pitches do not overwrite a suggestion's draft.
- `pitch_signal_id` added to `migrations/002_website_suggestions.sql` (not yet deployed; local column added with `ALTER TABLE`). Removed the status dropdown route.
- Validation: lifecycle tested in-process with the AI call and episode creation stubbed; no real pitch was generated.
- Files: `app/ui.py`, `app/infra/suggestions.py`, `app/agents/agent_m_orchestrator.py`, `app/templates/partials/suggestions_list.html`, `app/static/js/ui.js`, `app/static/css/app.css`, `migrations/002_website_suggestions.sql`.

### 2026-12-23 — Sidebar menu fills the height, with room for two more items

- Menu items now take a 10-slot share of the sidebar height (up to 3.4rem each), so the 8 current items leave space for 2 future ones; vertical padding reduced to 0.3rem and labels centred.
- Validation: with two test items added, all 10 fit without scrolling at 1605x768, 1366x650 and 390x700; 8 items at 1920x960 also checked.
- Files: `app/static/css/app.css`.

### 2026-12-23 — Tighter sidebar so every menu item fits

- Reduced sidebar, menu item and credits panel padding; menu text 0.98rem to 0.9rem; logo 140px to 128px, and 92px on windows 600px tall or less. The menu scrolls if a window is shorter still.
- Fixed the earlier Suggestions stylesheet append, which had written non-UTF-8 dash characters into `app.css`.
- Validation: measured the eight items at 1366x650, 1366x580 and 390x700 (drawer); all fit without scrolling.
- Files: `app/static/css/app.css`, `app/templates/base.html`.

### 2026-12-23 — Suggestions: ID, Status and a longer message limit

- The Suggestions table now shows ID (replacing Sr. No.), Submitted Date (Eastern Time) and Status.
- Status is New (default), Reviewed, Used or Rejected, changed from a dropdown in each row and filterable.
- Message limit raised from 2,000 to 20,000 characters (the column is `TEXT`; the limit is only in the public API).
- `status` added to `migrations/002_website_suggestions.sql` (not yet deployed); the local table, already created, got the column with `ALTER TABLE`.
- Files: `migrations/002_website_suggestions.sql`, `app/infra/suggestions.py`, `app/ui.py`, `app/templates/suggestions.html`, `app/templates/partials/suggestions_list.html`, `app/static/css/app.css`.

### 2026-12-23 — Website suggestions: public API and Suggestions page

- New `POST /api/public/suggestions` (no sign-in) takes `name`, `email`, `category`, `message` and an optional hidden `hp_field` spam trap. Returns 201, 422 with per-field errors, 429 (5 per email or 30 per IP in 10 minutes) or 503.
- New table `website_suggestions` in `migrations/002_website_suggestions.sql`, applied on startup.
- New "Suggestions" sidebar item and `/suggestions` page: newest first, category filter, search, pagination, and delete with the app's confirmation dialog and toast.
- Validation: in-process requests against the local database (valid, invalid, honeypot, rate limit, sign-in required, escaping, filters, delete); test rows removed. Not checked in a real browser.
- Files: `app/public_api.py`, `app/infra/suggestions.py`, `app/main.py`, `app/auth/middleware.py`, `app/ui.py`, `app/templates/suggestions.html`, `app/templates/partials/suggestions_list.html`, `app/templates/base.html`, `app/static/js/ui.js`, `app/static/css/app.css`. Local only; the live server was not changed.

### 2026-12-23 — Vidu credit balance loads once, with no polling

- The sidebar "Available Credits" box no longer asks every 2 seconds while it has no balance. Removed the background refresh behind it, which called Vidu again after each failure.
- Each dashboard load reads the balance once in the background, like the social metrics. Other pages show the last reading, or read it once if there is none yet. A failed read keeps the last good figure, or shows "Balance unavailable"; there is no automatic retry.
- On the Credits page, the Vidu card fills in from that same single read. The OpenAI card already loaded once and is unchanged.
- The low-credit alert is now checked on dashboard loads and after scene renders, not on every page.
- Validation: in-process requests with a faked Vidu call, healthy and failing. Not checked in a real browser.
- Files: `app/ui.py`, `app/templates/partials/sidebar_credits_panel.html`, `app/templates/credits.html`, `app/static/js/ui.js`. Local only; the live server was not changed.

### 2026-12-23 — Scriptwriter prompt is now sent in full

- Removed the size-based roster trimming. `SCRIPTWRITER_PROMPT_MAX_TOKENS` is now 6000 (target 4000) and only logs a warning if exceeded.
- Removed the per-field character limits in `_build_roster_lines`. Archetype, behavior, inner conflict, tone and pacing were being dropped for most characters; all are now sent whole. Library catchphrases/lexicon are still left out on purpose.
- Removed the length limits on the pitch fields, sources line, retry note and rewrite pitch text.
- The system prompt is now about 3870 tokens. The 2000-character Vidu video prompt limit is unchanged.
- Validation: two real pitches generated without saving episodes. All character and pitch fields were present in the request, both passed script QA, and no private character details (scarf, wine, MAGA and so on) appeared in the dialogue.
- Files: `app/agents/agent_1_scriptwriter.py`, `app/core/personas.py`. Local only; the live server was not changed.

### 2026-12-23 — Raised the scriptwriter system prompt limit to 3500 tokens

- `SCRIPTWRITER_PROMPT_MAX_TOKENS` is now 3500 (was 3000) and `SCRIPTWRITER_PROMPT_TARGET_TOKENS` is 3400 (was 2900). The prompt is about 3400 tokens, so it exceeded the old limit on every script and the roster detail was trimmed to the smallest size.
- With the new limit the full roster detail is sent: it adds "Monotone low-energy drawl" for Chris and "One finger up to pause arguing parents" for Chloe.
- An environment variable of the same name in `.env` would still override these defaults; the local `.env` sets neither.
- Files: `app/core/personas.py`, `app/agents/agent_1_scriptwriter.py` (comments only). Local only; the live server was not changed.

### 2026-12-23 — Removed the demo-script fallback from video rendering

- An episode with no script no longer renders the "HOA Violation" demo scenes. `_script_scenes_for_episode` returns only the episode's own scenes and otherwise responds 409 "This episode has no script yet. Generate the script before rendering video."
- This covers `/api/video/generate-single-scene`, `/api/video/generate-all-scenes`, `/api/gateway/2/approve` (refused before the gateway is approved), and merge (returns an error result). The job retry button shows the same message.
- The "HOA Violation" demo entries and their text in `app/core/catalog.py` and `app/core/personas.py` were left in place.
- Validation: with both demo script keys, all four paths refused a script-less episode without calling the video engine or changing the episode, and a scripted episode still used its own scenes. `import app.main` succeeded; the 4 Agent M unit test failures are unchanged.
- Files: `app/main.py`. Local only; the live server was not changed.

### 2026-12-23 — Removed remaining fixed word lists and forced pitch quoting from script generation

- An audit found that the 2026-12-22 change had left fixed rules in place. A text pattern with a fixed object list picked "required nouns" from each pitch (it chose words such as "discovers", "insists", "Linda", "walks"), and the pitch's last sentence had to be spoken, which produced lines like "Chloe films the librarian cart rolling away with the cookbook inside."
- Agent 1 no longer sends a required word list or a sentence to quote. It asks for S2–S4 to be about the storyline, S4/S5 to reach its ending, and characters to use their own words. The retry check now compares the dialogue with the words of that pitch.
- Removed the fixed kiosk/voucher/non-entrant/odds-glitch list added to the repetition check on 2026-12-22. Comparison with saved episodes and the Character Library remains. A single repeated object word is no longer flagged by itself.
- Removed fixed activities (arbitrage bots, stockpiling gear, HOA petitions, stress-watch BPM) from the cast descriptions in `app/trends/friction.py`.
- Still present at this point: the "HOA Violation" demo script in `app/core/catalog.py` and `app/core/personas.py`, used by the video render endpoints for script-less episodes. That fallback was removed in the entry above.
- Validation: generated two test scripts with the configured OpenAI model (library late fee, dog park), before and after the change, without saving episodes. After the change neither script quoted a pitch sentence, the prompt sent contained no kiosk, voucher, or `Say:` text, and every Vidu prompt kept Style, Refs, Cast behavior, Lock, Dialogue, Camera, SFX under 2000 characters. Mocked retry and rewrite paths passed. `import app.main` succeeded; the 4 Agent M unit test failures are unchanged.
- Files: `app/agents/agent_1_scriptwriter.py`, `app/trends/friction.py`. Local only; the live server was not changed.

### 2026-12-22 19:23 — Varied episode dialogue, scene titles, and props so scripts follow each pitch

- Root cause: scriptwriter instructions still named kiosk/voucher/non-entrant and the scene titles The Refusal/Voucher/Upgrade, even as prohibitions. The character roster sent the first Character Library lexicon phrases as `Say:` on every script ("Holding space", "Vibrational frequency", "Late-stage capitalism", "Cooked, Major L, Delulu"). Prop instructions favored one fixed background prop, and pitch instructions described Chloe running live polls. Nothing compared a new script with earlier episodes.
- Removed those repeated example words from the scriptwriter system and user prompts. Dialogue instructions now ask for natural conversation in which characters respond to each other about the pitch.
- The roster no longer includes `Say:` lexicon phrases. Each character keeps a short voice cue from the Character Library tone, such as "Voice: soft, then loud rant".
- Prop instructions ask for a simple fixed background object from the current pitch's setting.
- After generation, Agent 1 checks the script against the pitch and up to 12 recent saved scripts. It flags kiosk, voucher, non-entrant, and odds-glitch wording absent from the pitch; repeated Character Library phrases; dialogue phrases repeated in earlier episodes; and repeated scene titles. Earlier attempts retry with that feedback. If the final attempt still repeats wording, one rewrite request changes only dialogue text, scene titles, scene action, location, set, and prop wording. The rewrite is kept only when the scene count, scene fields, dialogue line count, speakers, script QA, pitch fidelity, and merch hook remain valid.
- Pitch instructions no longer describe Chloe with a live poll example, and ask each pitch to use its own setting, props, and character actions.
- The Vidu prompt section order stays Style, Refs, Cast behavior, Lock, Dialogue, Camera, SFX. `app/core/prompts.py` is unchanged, and the script JSON fields are unchanged.
- Validation: simulated generation with mocked OpenAI responses retried a repeated kiosk script and accepted a natural pitch-based script. When every attempt repeated the wording, the rewrite replaced it. All five scene prompts kept the same section order and stayed under 2000 characters. `import app.main` succeeded. Existing scripts were not rewritten.
- Files: `app/agents/agent_1_scriptwriter.py`, `app/core/personas.py`, `app/trends/friction.py`, `app/trends/concept_writer.py`. Local only; the live server was not changed.

### 2026-12-22 — Pulled master on the live server, including the sign-out changes

- Pulled `origin/master` on the live server at `/var/www/Crash_Out`. The live checkout fast-forwarded from `08e69b9` to `d1ef78c`.
- The update includes the Sign out confirmation dialog and the change that stops the browser Back button from reopening the app after sign out.
- Restarted `crashout.service` at 13:32:49 UTC (7:02 PM IST). The service is active. The startup log says "Agent 0 scheduler started — daily 06:00 America/New_York (raw ingest only)", and `AGENT0_SCHEDULE_ENABLED=true` is still set.
- The local login page returned 200. `https://admin.crashout.tv/login` returned 200 with `Cache-Control: no-store, no-cache, must-revalidate, private, max-age=0`.
- The live Sign out link has `data-signout-confirm`, the live JavaScript includes the confirmation handler and the back/forward cache reload, and `NoStoreHtmlMiddleware` is registered. Python compilation of `app/main.py` and `app/auth/middleware.py` succeeded.
- Untracked `.env.bak.*` files on the live server were left in place.

### 2026-12-22 — Stopped the browser Back button from reopening the app after sign out

- Added `NoStoreHtmlMiddleware`, which marks HTML pages and redirects with `Cache-Control: no-store, no-cache, must-revalidate, private, max-age=0`, `Pragma: no-cache`, and `Expires: 0`. Static files, character images, assets, and output media keep their existing cache behavior.
- Pages loaded through `app/static/js/ui.js`, and the social connection confirmation page, reload themselves when the browser restores them from the back/forward cache. The reload reaches the server, which sends a signed-out visitor to the sign-in page.
- Validation: signed-in Settings, Studio, and Episode Management responses returned the no-store header. After sign out, a request for Settings redirected to `/login?next=%2Fsettings`. In headless Chrome, a signed-in session visited Settings and Episode Management, clicked Sign out, and confirmed. Confirm opened the sign-in page. Browser Back then showed `/login?next=%2Fepisodes`, and Back again showed `/login?next=%2Fsettings`. Forward stayed on the sign-in page. Neither Back nor Forward showed a signed-in app page.
- Files: `app/auth/middleware.py`, `app/main.py`, `app/static/js/ui.js`, `app/templates/oauth_result.html`. Local only; the live server was not changed.

### 2026-12-22 — Added a confirmation before Sign out

- Clicking the top-bar **Sign out** link now opens the existing in-app confirmation dialog with the heading "Sign out?" and the message "Are you sure you want to sign out of Crash Out?".
- The dialog has **Cancel** and **Confirm**. Cancel closes the dialog and keeps the user signed in on the current page. Confirm goes to `/logout`, which signs the user out and opens the sign-in page.
- Validation: on a rendered signed-in Settings page, clicking Sign out opened the dialog and stayed on the page. Cancel closed the dialog and stayed on Settings. Clicking Sign out again and choosing Confirm opened `/login`. `import app.main` succeeded and the JavaScript syntax check passed. The browser session itself was signed out, so the check used a rendered copy of the signed-in page.
- Files: `app/templates/base.html`, `app/static/js/ui.js`. Local only; the live server was not changed.

### 2026-12-22 — Pulled master on the live server, including the draft-episode fix

- Pulled `origin/master` on the live server at `/var/www/Crash_Out`. The live checkout fast-forwarded from `0f2cb79` to `08e69b9`.
- The update changes `app/trends/mockup_job.py`, `app/trends/scheduler.py`, and `docs/SESSION_STATE.md`. It includes "Stop trend ingest and find trends from automatically creating draft episodes".
- Live scheduler code now calls `run_daily_agent0_job()` without creating a shell, and `create_research_ingest_shell` is no longer present.
- Restarted `crashout.service` at 13:26:21 UTC (6:56 PM IST). The service is active, and the startup log says "Agent 0 scheduler started — daily 06:00 America/New_York (raw ingest only)".
- `AGENT0_SCHEDULE_ENABLED=true` remained set in the live `.env`.
- `http://127.0.0.1:8000/login` and `https://admin.crashout.tv/login` returned 200. Importing `app.main` on the live server succeeded.
- Untracked `.env.bak.*` files on the live server were left in place.

### 2026-12-22 — Turned on the Agent 0 scheduler on the live server

- Set `AGENT0_SCHEDULE_ENABLED=true` in the live `/var/www/Crash_Out/.env` and restarted `crashout.service` at 13:24:47 UTC (6:54 PM IST).
- The running process has `AGENT0_SCHEDULE_ENABLED=true`. The startup log says "Agent 0 scheduler started — daily 06:00 America/New_York (raw ingest only)". The service is active and the local login page returned 200.
- Live code is still `0f2cb79`, where the scheduled run creates a draft episode. The local change that stops ingest from creating draft episodes has not been deployed.
- Temporal remains unavailable on live, so its separate daily schedule is not registered.

### 2026-12-22 — Pulled master on the live server

- Pulled `origin/master` on the live server at `/var/www/Crash_Out`. The live checkout moved from `40ccb7a` to `0f2cb79` with a fast-forward.
- The pull includes the episode record header changes, the red Sign out button, the sequential agent numbering A0–A4, the styled social connection confirmation pages, the read-only Settings email, and the Settings scroll position and save button changes.
- This update did not change the migration files.
- Restarted `crashout.service`. The service is active. `http://127.0.0.1:8000/login` and `https://admin.crashout.tv/login` both returned 200.
- The public live stylesheet includes the episode record back button, the Sign out hover style, and the disabled Settings save button style.
- Untracked `.env.bak.*` files on the live server were left in place.

### 2026-12-22 — Stopped trend ingest from creating draft episodes

- The daily Agent 0 scheduler and Find Trends now only refresh the trend signals. They no longer create a draft episode, add a catalog entry named "Trend Research · date", switch the active episode, or write an Agent M ingest log for a new shell.
- Creating a pitch still stores that pitch on a draft episode so it can be reviewed, regenerated, and approved. Work history continues to list an episode only after its pitch is approved.
- Validation: with the trend scrape stubbed, the scheduled ingest and the Find Trends job left the episode list, the active episode, and the catalog unchanged. The Find Trends job finished with "Trends refreshed · 1 raw hits (A:1 · B:0) · select a topic to create a pitch" and no episode id. Work history filtering kept an approved episode and excluded an unapproved pitch draft, an ingest draft, and a catalog row with no episode. `import app.main` succeeded.
- Files: `app/trends/scheduler.py`, `app/trends/mockup_job.py`. Local only; the live server was not changed.

### 2026-12-22 — Kept the Settings scroll position after saving and disabled empty key saves

- Submitting a form on the Settings page stores the current scroll position. After the redirect reloads Settings, the page returns to that position. This covers saving Vidu, OpenAI, Telegram, profile, password, and the other Settings forms, including clearing a stored key.
- The saved position is used once and expires after 60 seconds.
- "Save OpenAI key" is grey and disabled while the OpenAI key field is empty or contains only spaces. It becomes enabled when a key is entered.
- "Save Vidu settings" is grey and disabled while the Vidu key field is empty and the Vidu account email and resolution are unchanged. Entering a key, or changing the email or resolution, enables it. Returning those settings to their original values disables it again when the key field is empty.
- Validation: on the rendered local Settings page, both buttons started disabled with a grey background. Entering an OpenAI key enabled its button, and clearing it or entering only spaces disabled it. Entering a Vidu key, changing the resolution, or changing the email enabled the Vidu button, and restoring the original values disabled it. After a form submission at scroll position 900, reloading the page restored scroll position 900. The browser session was signed out, so the signed-in Settings page was checked from a rendered copy. No keys were saved during this check.
- Files: `app/templates/settings.html`, `app/static/css/app.css`. Local only.

### 2026-12-22 — Styled the social connection confirmation pages

- Replaced the plain YouTube and TikTok OAuth result page with a centered Crash Out card. It shows the Crash Out logo, the platform icon, a success or failure badge, the result message, and a pink back button.
- YouTube, TikTok, and Instagram use the same confirmation page, including their connection failure messages.
- A successful Instagram connection from Settings, including saving Instagram credentials, now redirects to `/oauth/instagram/connected`, which shows "Instagram connected" and the connected username when available. Signed-out visitors to that page are sent to login.
- Error text returned by the providers, and the Instagram username shown on the confirmation page, are escaped before display.
- Shopify connection behavior is unchanged.
- Validation: rendered YouTube, TikTok, and Instagram success pages and YouTube and TikTok failure pages. Each showed the matching platform icon and result state. The pages were checked in the browser at desktop and mobile widths. `import app.main` succeeded.
- Files: `app/templates/oauth_result.html`, `app/publish/oauth_routes.py`, `app/auth/routes.py`. Local only.

### 2026-12-22 — Made agent numbering sequential: A0, A1, A2, A3, A4

- The Production Studio stepper previously showed A0, A1, A2, A4, A5. It now shows A0 Trend Research & Approve Pitch, A1 Scriptwriter, A2 Animation & Rendering, A3 Publishing & Merchandising, and A4 Community & Promotion.
- Publishing & Merchandising changed from Agent 4 / A4 to Agent 3 / A3. Community & Promotion changed from Agent 5 / A5 to Agent 4 / A4.
- Dashboard badges changed from A3 on Generating to A2, and from A4/A5 on Published to A3/A4. The merch note now refers to Agent 3.
- Task & Schedule filters, Agent M roster entries, gateway agent labels, log messages, module names, and class names use the new numbers. Renamed `app/agents/agent_4_publisher.py` to `app/agents/agent_3_publisher.py`, and `app/agents/agent_5_seeder.py` to `app/agents/agent_4_seeder.py`.
- Older Task & Schedule links that used `agent_id=agent_5` open the Community & Promotion filter, Agent 4.
- Older process-log lines that say "Agent 4 preparing social metadata and merch mockup" are displayed as Agent 3, and lines that say "Agent 5 drafting community seeding responses" are displayed as Agent 4. Stored log records were left unchanged.
- Gateway numbers and Studio stage numbers are unchanged: Publishing remains Gateway 4 and stage 4, and Community & Promotion remains Gateway 5 and stage 5.
- Updated `AGENTS.md`, `README.md`, `docs/ARCHITECTURE.md`, and the current pipeline diagram in `docs/PRODUCT.md`. The original requirements in `docs/JD_RFP_CRASH_OUT.md`, the JD comparison column in `docs/PRODUCT.md`, and earlier session entries keep their original numbering.
- Validation: `import app.main` succeeded. The studio stepper rendered A0, A1, A2, A3, A4. Task & Schedule tabs rendered M, A0, A1, A2, A3, A4. Agent M roster rendered Agent 0 through Agent 4. Dashboard badges rendered A0, A1, A2, A3/A4. The browser session was signed out, so signed-in pages were checked from rendered previews.
- Local only.

### 2026-12-22 — Made the Sign out button red

- The top bar Sign out button now has a red background (`#b91c1c`) with white text and icon, matching the existing danger button.
- Hover and keyboard focus use a darker red (`#991b1b`).
- Files: `app/templates/base.html`, `app/static/css/app.css`. Local only.

### 2026-12-22 — Updated the episode record page header

- Removed the "← Episode Management" link above the episode title and the "Published record" text below it.
- Added a round back button immediately before the episode title. It links to `/episodes` and has the accessible label "Back to Episode Management".
- Replaced the "Script Review" panel heading with the episode title.
- Removed the merch punchline capsule from the right side of that panel header.
- Validation: the local episode record for `ep_1797941524` rendered with status 200. The removed texts and capsule were absent, both headings showed the episode title, and the back button linked to `/episodes`. Clicking the back button navigated toward `/episodes`. The browser session was signed out, so the authenticated page was checked from a rendered preview. Desktop layout placed the back button and title on one row beside Download MP4.
- Files: `app/templates/episode_record.html`, `app/static/css/app.css`. Local only.

### 2026-12-22 — Removed mock episodes from live Episode Management

- Removed live episodes `ep_1795001647` (Episode 3 - The Strands Hint Breakdown) and `ep_1794999851` (Episode 4 - Fox News-Dominion Defamation Settlement). Frames from both merged videos show the placeholder text "MOCK SCENE 1", and each merged file is 160,457 bytes with a bitrate of 23 kb/s.
- Removed their entries from the live `outputs/pipeline_index.json`, their folders under `outputs/`, their rows in the live `episodes` table, and 10 `video_assets` rows that referred to their S3 videos. Their pitches and scripts were removed by the episode foreign keys.
- Their S3 video objects were left in the bucket.
- Backups: `/home/ubuntu/backups/crash_out_before_mock_episode_removal_20261222_121844.dump` and `/home/ubuntu/backups/mock_episodes_before_removal_20261222_121844.tar.gz`.
- Live Episode Management now lists `ep_1797941591` (The Hailstorm Exception test copy), `ep_1794920700` (Episode 2), and `ep_1794988800` (Episode 1). `crashout.service` is active, and `/login` returned 200.

### 2026-12-22 — Removed unnecessary live database records and added test episodes to Episode Management

- Live database `crash_out` on the server: removed 1,722 repeated `agent0_raw_items` rows that shared the same date, layer, and source URL, leaving 2,685. Removed 20 duplicate `video_assets` rows, leaving one row for each of 20 S3 keys. Removed 95 repeated `system_audit_logs` rows and 10 repeated error notifications for the Scene 3 Vidu timeout.
- Removed unused live episode `ep_1795096038` ("EP-9-20261119"). It was waiting at Gateway 1, had no pitches, scripts, or videos, and was absent from `pipeline_index.json`. Removed inactive, disconnected YouTube account ID 1, labeled "YouTube (from .env)". The active YouTube Shorts account remains.
- Live database backup before this removal: `/home/ubuntu/backups/crash_out_before_duplicate_cleanup_20261222_121112.dump`. Episode files were archived at `/home/ubuntu/backups/outputs_episode_files_before_duplicate_20261222_121112.tar.gz`.
- Added a finished test copy for Episode Management on the live server: `ep_1797941591`, "EP_2026-Dec-12 - The Hailstorm Exception (Test Copy)", copied from `ep_1797105861`.
- Added a finished test copy for Episode Management locally: `ep_1797941524`, "EP_2026-Dec-11 (7) - Portrait of a Bad Hair Day (Test Copy)", copied from `ep_1796981930`.
- Both copies have status `COMPLETED`, gateway 6, and production status `published`. Their merged videos and five scene clips were copied to their own S3 keys under `outputs/episodes/`. Caption files and the merch mockup were copied into the new episode folders. Requests for the copied merged videos redirect to S3.
- Local database backup before adding the test episode: `data/backups/crash_out_before_test_episode_20261222_174110.dump`.
- After restart, local Episode Management lists the test copy. Live Episode Management lists the test copy and the four previously completed episodes. The local database still contains repeated trend items, audit logs, and notifications; those local records were not removed.
- `crashout.service` is active, and the live login page returned 200.

### 2026-12-22 — Made the Settings profile email read-only

- The Email field in the Settings profile form is read-only and styled as a non-editable field. It still shows the account email and can be selected and copied.
- `POST /settings/profile` updates only the display name. A submitted email value is ignored, so the saved email stays unchanged.
- The Vidu account email field is unchanged.
- Validation: the local settings page returned 200 and rendered the profile email input with `readonly`. Submitting the profile form with a different email returned the profile-updated redirect, and the stored email remained `crashoutv.series@gmail.com`. The browser session was signed out, so the page was checked through the application test client.
- Files: `app/templates/settings.html`, `app/auth/routes.py`, `app/static/css/app.css`. Local only.

### 2026-12-22 — Pulled master on the live server

- Pulled `origin/master` on the live server at `/var/www/Crash_Out`. The live checkout moved from `24df25b` to `40ccb7a` with a fast-forward.
- Before the pull, the live database was backed up to `/home/ubuntu/backups/crash_out_before_master_pull_20261222_114858.dump`.
- Restarted `crashout.service`. Startup applied `migrations/001_initial_schema.sql`, and the live migration history now has only that migration.
- Live database has pgvector 0.8.1, and the embedding columns use the `vector` type. The episode status check and the episode foreign keys on notifications and audit logs are present.
- `crashout.service` is active. `http://127.0.0.1:8000/login` and `https://admin.crashout.tv/login` both returned 200.

### 2026-12-22 — Replaced the migration files with one schema migration

- Removed the previous migration files `001_create_users_and_settings.sql` through `011_fix_remaining_database_issues.sql`.
- Added `migrations/001_initial_schema.sql` as the only migration. It creates the current schema on a new database, including tables, columns, constraints, foreign keys, indexes, triggers, and pgvector storage when the extension is available. It also upgrades a database created by the earlier migrations to that same structure.
- Older script rows stored dialogue as a Python literal. The dialogue comparison now accepts that form, so upgrading those rows does not fail on invalid JSON.
- `app/migrations.py` applies a migration file when its version is already recorded under a different file name, and it removes migration history rows for files that are no longer present.
- The local `schema_migrations` table now contains one row: `001` / `001_initial_schema.sql`.
- A backup from before this change is at `data/backups/crash_out_before_migration_consolidation_20261222.dump`.
- Validation: applying the migration to the local database left the schema and row counts unchanged. The same migration succeeded on an empty database and on a database restored from the backup taken before the earlier schema fixes. The empty database produced the same schema as the local database. The upgraded older database matched it apart from equivalent formatting of the social account platform constraint. `import app.main` succeeded, and `/login` returned 200. The temporary test databases were removed.
- Files: `migrations/001_initial_schema.sql`, `app/migrations.py`. Local only.

### 2026-12-22 — Fixed remaining database issues and installed pgvector locally

- Added migration `011_fix_remaining_database_issues.sql`. A backup from before these fixes is at `data/backups/crash_out_before_issue_fixes_20261222.dump`.
- Removed 1,469 repeated rows from `agent0_raw_items`, leaving 10,777. The removed rows repeated the same date, layer, title, and content, and differed only in fetch time. Removed 2 repeated rows from `agent0_pitch_runs`, leaving 170. Unique indexes now prevent these repeats, and new writes skip a row that matches an existing one.
- Removed JSON fields that repeated stored columns:
  - `run_date` from all 172 pitch-run payloads. Reading the latest pitch run restores `run_date` from the column.
  - `vidu_duration_sec` from all 100 script payloads, and `source_prompt` from the 86 script payloads where it matched `visual_prompt`.
  - `episode_name` from all 20 pitch payloads. `merch_punchline` was removed from all 20. For the 7 pitches whose `merch_idea` was empty, the punchline was copied into `merch_idea` first.
  - Nested `raw.layer` from 162 raw-item payloads.
  - `status`, `platform`, and the matching `channel` from the publish job result.
  - `publish_results` from episode payloads, including the TikTok result stored in `publish_jobs`. Episode files still keep `publish_results`.
- Database triggers remove these repeated fields on later writes when the values match.
- Added `episode_id` columns to `notifications` and `system_audit_logs`, with foreign keys to `episodes` that set the reference to null if the episode is deleted. 38 notifications and 603 audit logs are linked. The episode ID was removed from their JSON, including the two notifications where it was null. Reading notifications and audit logs puts the linked episode ID back into the returned JSON.
- Added a check constraint so `episodes.status` accepts only `DRAFT`, `WAITING_GATEWAY_1` through `WAITING_GATEWAY_5`, `CONCEPT_APPROVED`, `SCRIPT_APPROVED`, `VIDEO_APPROVED`, `PUBLISHED`, and `COMPLETED`.
- Built official pgvector 0.8.1 from source with Visual Studio 2019 Build Tools for PostgreSQL 18, and installed it into `C:\Program Files\PostgreSQL\18`. Enabled `vector` 0.8.1 in local database `crash_out`. Converted `generated_pitches.embedding` (299 rows) and `agent0_episode_topics.embedding` (20 rows) from text to `vector(1536)`, and added HNSW cosine indexes on both. Topic embedding writes now send the vector as text so PostgreSQL accepts it.
- Validation: no repeated raw items or pitch runs remain, and the repeated JSON fields are gone. Duplicate inserts were skipped, and an invalid episode status was rejected. pgvector similarity search returned matches. `import app.main` succeeded, episode synchronization kept 20 episodes, and `/login` returned 200.
- Files: `migrations/011_fix_remaining_database_issues.sql`, `app/trends/store.py`, `app/studio/episode_db.py`, `app/db.py`, `app/infra/notifications.py`, `app/publish/account_store.py`. Local only.

### 2026-12-22 — Removed the production environment example

- Removed `.env.production.example`. It included the Instagram user ID `17841470685707454` in a comment.
- Kept `.env.example` as the only environment template. Its credential, token, secret, and database URL entries are empty or use placeholders such as `your_vidu_api_token` and `your-email@example.com`.
- A scan of `.env.example` found no API keys, access tokens, OAuth client secrets, database credentials, or account IDs. It also contains none of the credential values configured in `.env` or `.env.local`.
- Kept the local runtime files `.env` and `.env.local`, which are ignored by git.
- Local only.

### 2026-12-22 — Deleted cache files

- Deleted 11 `__pycache__` directories under the project source, containing 88 compiled `.pyc` files.
- Deleted 557 `__pycache__` directories inside `.venv`, containing 4,690 compiled `.pyc` files from installed packages.
- `outputs/openai_admin_live_cache.json` and `outputs/trend_concepts_cache.json` were already removed and are still absent.
- Kept `app/trends/cache.py`, which is application source code.
- Kept saved application data: `outputs/agent0/` trend runs, `outputs/openai_usage.json`, `outputs/pipeline_index.json`, the catalog files, and `data/channel_metrics_snapshots.json`.
- The import check recreated bytecode caches, so those 205 directories and 853 files were deleted again. Afterward, no `__pycache__` directories or `.pyc` files remained, including after a request to `/login`, which returned 200.
- Python can recreate bytecode caches the next time modules are imported, such as when the application restarts.
- Local only.

### 2026-12-22 — Stored episode videos in S3 and played them from S3

- Finished episode videos are stored in S3 bucket `crashout-tv-media-assets-763928788903-us-east-1-an` under `outputs/<path relative to outputs/>`. Older objects under `episodes/<episode_id>/` are still found when a canonical object is absent.
- Requests to `/outputs/...` for a video redirect with HTTP 307 to a presigned S3 URL valid for 6 hours. The bucket blocks public access, so playback uses the signed URL. Other files under `/outputs/`, such as `pipeline_index.json`, are still served locally.
- FFmpeg merging, captions, frame checks, exports, and social publishing download a temporary local working copy from S3. After that work finishes, the result is uploaded, its size is checked, and the local copy is removed. A background check every 30 seconds moves finished local videos to S3 while generation is idle.
- ZIP exports are uploaded to S3, removed from local disk, and downloaded through the same redirect.
- Video uploads use `put_object` with the file bytes. Earlier uploads through `upload_file` failed with `Need to rewind the stream ... stream is not seekable`.
- Scene and master playback, episode retention, duplicate episodes, history restore, regeneration archival, and downloadable asset lists recognize videos that exist only in S3.
- Local result: no video files remain under local `outputs/`. All 20 current episodes have video in S3. 85 studio playback URLs redirected to S3, and each signed URL returned video data.
- Live server `admin.crashout.tv` still runs `master` at `24df25b`, which serves `/outputs` from local disk. Its 54 local video files all have S3 copies at the matching `outputs/...` key with the same size. Those live files were left in place because removing them before the S3 playback change is deployed would stop playback on the live server. The change was not deployed.
- Files: `app/infra/storage.py`, `app/main.py`, `app/paths.py`, `app/ui.py`, `app/state.py`, `app/media/merger.py`, `app/media/captions.py`, `app/publish/media.py`, `app/publish/service.py`, `app/studio/generation.py`, `app/studio/qa.py`, `app/studio/export.py`, `app/studio/worker.py`.
- Validation: `python -m compileall -q app run.py` and `import app.main` succeeded.

### 2026-12-22 — Removed unused Docker files

- The application is not running in Docker. Locally it runs with `python run.py` from `.venv`, and PostgreSQL 18 runs as the Windows service `postgresql-x64-18`. The live server runs on the host through `crashout.service`, and its Docker service was disabled on 2026-12-17.
- Removed `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `docker/app-entrypoint.sh`, `docker/crashout-app.service`, and `docker/init-scripts/01-init.sql`, along with the empty `docker/` directory.
- Database schema setup remains in `migrations/001` through `migrations/010`, which the application applies at startup.
- Updated `AGENTS.md` so schema changes are recorded in `migrations/` and `app/trends/store.py`. Removed Docker-specific instructions from `.env.example` and `.gitattributes`, and updated Docker comments in `requirements.txt` and `app/media/ffmpeg_bin.py`.
- Validation: `import app.main` succeeded, all 10 migrations are up to date, and `/login` returned 200.
- Local only.

### 2026-12-22 — Removed unused output cache files

- Removed `outputs/openai_admin_live_cache.json`. It cached OpenAI Admin API usage from 2026-12-11, and every cached window had passed its 10-minute lifetime, so the application ignored it. The application writes a new cache when it fetches live usage again.
- Removed `outputs/trend_concepts_cache.json`. It held five trend concepts saved on 2026-11-25 as a fallback. Current trend research reads the saved pitch runs in `outputs/agent0/` and the database.
- Kept `outputs/pipeline_index.json`, which lists the 20 remaining episodes and the active episode.
- Kept `outputs/custom_catalog.json`, which stores the production catalog. It has 101 entries, and 20 of them belong to the remaining episodes. The other 81 have no episode and appear in the studio queue as "Not started".
- Kept `outputs/deleted_catalog.json`, which records that the built-in catalog items `hoa_q4_prompts` and `hoa_violation` were deleted, so they stay hidden.
- Kept `outputs/openai_usage.json`, the local OpenAI token ledger used by the Credits page. It contains 2,000 usage entries.
- Local only.

### 2026-12-22 — Kept only episodes that have captions

- Removed 6 episodes that had generated videos but no kinetic captions: `ep_1794920700` (Episode 2 - TikTok Trends: Generational Meltdown), `ep_1794988800` (Episode 1 - TikTok Trends: November 2026), `ep_1794999851` (Episode 4 - Fox News-Dominion Defamation Settlement), `ep_1795001647` (Episode 3 - The Strands Hint Breakdown), `ep_1795685743` (Float Your Grievances), and `ep_1796281307` (Gutter Ballad).
- Removed their folders, their entries in `outputs/pipeline_index.json`, and their database rows. Cascading deletes removed 22 pitches, 25 scripts, and 5 topic rows. Also deleted 5 notifications and 86 audit-log rows that referred to these episodes.
- Kept 20 episodes. Each has generated video, either locally or in S3, and each has caption files with dialogue and a `kinetic_captions` flag.
- Removed leftover temporary files inside retained episodes: `cap_frame.jpg`, `analyze_t1.jpg` through `analyze_t9.jpg`, `merged_60s.mp4.foreign_mix.bak`, and `scene_1.mp4.short_10s.bak`.
- A database backup from before this removal is at `data/backups/crash_out_before_caption_cleanup_20261222.dump`.
- S3 bucket `crashout-tv-media-assets-763928788903-us-east-1-an` still contains stored copies for removed episodes. Those remote objects were left unchanged.
- Validation after restart: 20 episode folders, 20 index entries, and 20 database episodes have matching IDs. No remaining episode lacks captions. No orphaned pitches, scripts, topics, notifications, or audit logs remain.
- Local only.

### 2026-12-22 — Removed temporary files and episodes without generated video

- Removed the one-time scripts and test output in `scratch/`, the temporary scripts, backups, and inspection files in `temp/`, the probe scripts `outputs/_probe_*.py`, the unused screenshots `outputs/timer_controls.png` and `outputs/timer_crop.png`, and the caption test video `scene_1_captest.mp4`.
- Kept the 26 episodes that have generated video files, including 7 episodes that have one generated scene and no merged video. Deleted the other 80 episode folders and removed those episodes from `outputs/pipeline_index.json`.
- Deleted the same 80 episodes from the database, along with their pitches and scripts. Also removed 62 topic rows, 83 notifications, and 364 audit-log rows associated with episodes that are no longer stored.
- Assigned the 56 notifications that had no user to user 3. Removed 3 inactive, disconnected social accounts: TikTok `testcrashout` and two old YouTube rows.
- Added migration `010_remove_duplicate_payload_fields.sql`. It removes JSON payload fields that repeat columns or child pitch and script rows, and links `agent0_episode_topics.episode_id` to `episodes`.
- A database backup from before this cleanup is at `data/backups/crash_out_before_cleanup_20261222.dump`.
- Validation: 26 episode folders and 26 database episodes match, and every remaining episode has a video file. No duplicate column names, orphaned pitch, script, topic, or publish-job rows, duplicate generated pitches, Layer C rows, or missing embeddings remain. The automated test `tests/test_agent_m_retry.py` was kept.
- Local only.

### 2026-12-22 — Database structure cleanup

- Added migration `009_fix_database_structure.sql`. A backup of `crash_out` was saved first at `data/backups/crash_out_before_schema_fixes_20261222.dump`.
- Removed the compatibility view `script`, which duplicated `scripts`. Removed the duplicate topic column `label`; `label_text` remains. Removed the unused `video_assets` definition from `docker/init-scripts/01-init.sql`.
- Removed redundant indexes `idx_users_email` and `idx_scripts_episode`.
- Removed 40 repeated rows from `generated_pitches` and added a unique index on run date and headline. Removed 1,801 obsolete Layer C rows from `agent0_raw_items` and restricted that table to Layers A and B.
- Copied all 106 episode files into `episodes`, with their pitches and script scenes. Episode saves now update these tables, and deleting an episode removes its database row. `scripts` now keeps all scenes, and its default duration is 11 seconds.
- Added the foreign key from `episodes.user_id` to `users`, and from `publish_jobs.episode_id` to `episodes`. Required pitch episode IDs, unique pitch numbers, and one selected pitch per episode.
- Allowed one active social account per user and platform. Publish jobs now use the platform names `youtube`, `tiktok`, `instagram`, and `shopify`. The existing TikTok publish result was copied into `publish_jobs`.
- Converted user and settings timestamps to `timestamptz`, and Agent 0 `run_date` columns to `date`. Authentication continues to expose timestamps as epoch seconds.
- Filled 76 missing generated-pitch embeddings and 87 missing topic embeddings. pgvector is not installed in the local PostgreSQL 18 installation, so embeddings remain text and similarity comparison falls back to Python.
- Files: `migrations/009_fix_database_structure.sql`, `app/studio/episode_db.py`, `app/state.py`, `app/main.py`, `app/db.py`, `app/auth/users.py`, `app/trends/store.py`, `app/publish/account_store.py`, `docker/init-scripts/01-init.sql`. Local only.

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
├── migrations/                 # SQL migrations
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