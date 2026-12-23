FROM python:3.12-slim

WORKDIR /app

COPY spanpaw_lite.py LICENSE README.md ./

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown appuser:appuser /data

LABEL io.modelcontextprotocol.server.name="io.github.zzhjjd100-dot/spanpaw-lite"

USER appuser
WORKDIR /data

VOLUME ["/data"]

ENTRYPOINT ["python3", "/app/spanpaw_lite.py"]
CMD ["--root", "/data", "serve"]
