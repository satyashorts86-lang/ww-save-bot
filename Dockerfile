FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/*
# Deno нужен yt-dlp, чтобы разбирать защиту YouTube
COPY --from=denoland/deno:bin /deno /usr/local/bin/deno
RUN pip install --no-cache-dir "python-telegram-bot[webhooks]==21.*" "yt-dlp[default]"
WORKDIR /app
COPY bot.py .
# yt-dlp обновляется при каждом запуске — сайты часто меняются
CMD pip install --no-cache-dir -U "yt-dlp[default]" >/dev/null 2>&1; python bot.py
