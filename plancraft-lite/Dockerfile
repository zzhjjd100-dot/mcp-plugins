FROM python:3.12-slim

WORKDIR /app

COPY plancraft_lite.py LICENSE README.md ./

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown appuser:appuser /data

USER appuser
WORKDIR /data

LABEL io.modelcontextprotocol.server.name="io.github.zzhjjd100-dot/plancraft-lite"

VOLUME ["/data"]

ENTRYPOINT ["python3", "/app/plancraft_lite.py"]
CMD ["serve"]
