FROM python:3.12-slim

WORKDIR /app

COPY agent_memory_lite.py LICENSE README.md ./

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown appuser:appuser /data

USER appuser

ENV AGENT_MEMORY_DB=/data/memory.sqlite3

VOLUME ["/data"]

ENTRYPOINT ["python3", "/app/agent_memory_lite.py"]
CMD ["serve"]
