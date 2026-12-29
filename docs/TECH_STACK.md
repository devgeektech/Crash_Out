# Crash Out — Tech Stack

Overview of the technologies used by Crash Out Studio.

## Backend

| Technology | Used for |
| --- | --- |
| Python 3 | Application language |
| FastAPI | Web framework and APIs |
| Uvicorn | Application server |
| Pydantic | Data models and validation |
| python-dotenv | Loading configuration from `.env` |
| requests, httpx | Calls to external APIs |
| APScheduler | Scheduled trend research job |
| Temporal | Optional background workflows. Production currently runs these jobs inside the app process. |

The app starts with `python run.py`. Dependencies are listed in `requirements.txt`.

## Frontend

| Technology | Used for |
| --- | --- |
| Jinja2 | Server-rendered pages in `app/templates/` |
| HTMX 2 | Partial page updates through `app/templates/partials/` |
| JavaScript | Client-side behavior in `app/static/js/` |
| CSS | Styling in `app/static/css/app.css` |
| Google Fonts | DM Sans, Space Grotesk and IBM Plex Mono |

## Data and Storage

| Technology | Used for |
| --- | --- |
| PostgreSQL | Users, episodes, pitches, publishing accounts and merch data |
| psycopg2 | PostgreSQL driver |
| SQL migrations | Schema changes in `migrations/` |
| pgvector | Comparing pitch embeddings |
| JSON files | Episode state and local fallbacks |
| AWS S3 (boto3) | Media storage, with the local `outputs/` folder as a fallback |

## AI and Media

| Technology | Used for |
| --- | --- |
| OpenAI | Pitches, scripts, embeddings and image generation |
| Vidu Q4 | Video generation |
| FFmpeg, imageio | Video stitching, captions and conversion |
| Pillow | Image processing |

## Authentication and Security

| Technology | Used for |
| --- | --- |
| bcrypt | Password hashing |
| JWT (PyJWT) | Sign-in tokens |
| itsdangerous | Signed session cookies |
| Fernet (cryptography) | Encrypting stored API keys and tokens |

## Integrations

| Area | Services |
| --- | --- |
| Trend research | Google Trends and news RSS feeds, NewsAPI, GNews, SerpAPI, Reddit, YouTube, Know Your Meme, DuckDuckGo search |
| Publishing | YouTube, TikTok and Instagram through OAuth |
| Merch | Printify and Shopify |
| Notifications | Telegram |

## Public Website

This repository provides the public API at `/api/v1/public/` from `app/public_api/`. It covers episodes, characters, the homepage, media, the newsletter and suggestions.

The website's frontend is a separate project and is not part of this repository.

## Hosting

- AWS EC2 running Ubuntu
- The app runs as the `crashout.service` systemd service from `/var/www/Crash_Out`
- PostgreSQL runs on the same host
- No Docker

## Testing

Automated tests in `tests/` use Python's `unittest`.
