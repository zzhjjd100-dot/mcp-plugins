FROM node:24-bookworm-slim

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY video_lite.js LICENSE README.md ./

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown appuser:appuser /data

USER appuser
WORKDIR /data

LABEL io.modelcontextprotocol.server.name="io.github.zzhjjd100-dot/video-lite"

VOLUME ["/data"]

ENTRYPOINT ["node", "/app/video_lite.js"]
CMD ["serve"]
