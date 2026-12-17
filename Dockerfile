# Crash Out — FastAPI studio (Vidu pipeline)
# Uses a static ffmpeg binary (avoids apt pulling ~400MB of codec libs).
FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FFMPEG_PATH=/usr/local/bin/ffmpeg \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Static ffmpeg/ffprobe (~80MB) instead of Debian ffmpeg + shared-lib deps
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates xz-utils curl \
    && curl -fsSL -o /tmp/ffmpeg.tar.xz https://johnvansickle.com/ffmpeg/releases/ffmpeg-release-amd64-static.tar.xz \
    && tar -xJf /tmp/ffmpeg.tar.xz -C /tmp \
    && mv /tmp/ffmpeg-*-amd64-static/ffmpeg /usr/local/bin/ffmpeg \
    && mv /tmp/ffmpeg-*-amd64-static/ffprobe /usr/local/bin/ffprobe \
    && chmod +x /usr/local/bin/ffmpeg /usr/local/bin/ffprobe \
    && apt-get purge -y xz-utils curl \
    && apt-get autoremove -y \
    && rm -rf /var/lib/apt/lists/* /tmp/ffmpeg.tar.xz /tmp/ffmpeg-*-amd64-static

COPY requirements.txt .
RUN pip install -r requirements.txt \
    && pip uninstall -y imageio-ffmpeg \
    && rm -rf /root/.cache/pip

COPY app ./app
COPY characters ./characters
COPY assets ./assets
COPY migrations ./migrations
COPY docker ./docker
COPY run.py ./

RUN chmod +x /app/docker/app-entrypoint.sh \
    && mkdir -p outputs temp characters assets

EXPOSE 8000

ENTRYPOINT ["/app/docker/app-entrypoint.sh"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
