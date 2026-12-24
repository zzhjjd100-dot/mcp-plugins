FROM python:3.12-slim

WORKDIR /app

COPY caldav_lite.py LICENSE README.md config.example.json example.ics ./

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown appuser:appuser /data

USER appuser
WORKDIR /data

LABEL io.modelcontextprotocol.server.name="io.github.zzhjjd100-dot/caldav-lite"

VOLUME ["/data"]

ENTRYPOINT ["python3", "/app/caldav_lite.py"]
CMD ["serve"]
