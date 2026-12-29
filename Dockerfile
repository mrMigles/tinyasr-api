FROM rust:1.95-bookworm AS builder
ARG TINYASR_REF=c2e03f26442ab2e4b9e14c3919a85eede2f86d84
WORKDIR /src
RUN git init && git remote add origin https://github.com/dkaraush/tinyasr.git \
    && git fetch --depth=1 --filter=blob:none origin "$TINYASR_REF" \
    && git sparse-checkout init --no-cone \
    && git sparse-checkout set /Cargo.toml /LICENSE /README.md /src/ /include/ \
        /models/en-ru-uk.tzf.gz /models/silero_vad.onnx.gz /models/tinylid.bin.gz \
    && git checkout --detach FETCH_HEAD && test "$(git rev-parse HEAD)" = "$TINYASR_REF" \
    && sed -i 's/crate-type = \["rlib", "staticlib"\]/crate-type = ["cdylib"]/' Cargo.toml \
    && cargo build --release --features c-api \
    && mkdir /out \
    && cp target/release/libtinyasr.so LICENSE /out/ \
    && for f in models/*.gz; do gzip -dc "$f" > "/out/$(basename "$f" .gz)"; done \
    && test -s /out/en-ru-uk.tzf && test -s /out/tinylid.bin && test -s /out/silero_vad.onnx

FROM python:3.12-slim-bookworm
LABEL org.opencontainers.image.source="https://github.com/mrMigles/tinyasr-api" \
      org.opencontainers.image.description="OpenAI-compatible TinyASR speech-to-text service"
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    ASR_LIB=/opt/tinyasr/libtinyasr.so ASR_MODELS=/opt/tinyasr
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 asr && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin asr
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=builder /out/ /opt/tinyasr/
COPY app.py engine.py /app/
USER 10001:10001
EXPOSE 8000
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log", "--no-proxy-headers", "--limit-concurrency", "16", "--timeout-keep-alive", "5"]
