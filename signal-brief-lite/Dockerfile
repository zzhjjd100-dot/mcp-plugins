FROM python:3.12-slim

WORKDIR /app

COPY signal_brief_lite.py LICENSE README.md ./

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown appuser:appuser /data

USER appuser
WORKDIR /data

LABEL io.modelcontextprotocol.server.name="io.github.zzhjjd100-dot/signal-brief-lite"

VOLUME ["/data"]

ENTRYPOINT ["python3", "/app/signal_brief_lite.py"]
CMD ["serve"]
