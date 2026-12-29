# TinyASR API

A small self-hosted OpenAI-compatible **speech-to-text** API for Telegram Recap and other OpenAI SDK clients. This is not a chat/completions LLM. It runs the upstream [TinyASR](https://github.com/dkaraush/tinyasr) native Rust engine on CPU, using the pinned `en-ru-uk` model, Silero VAD and tinylid language ID. No GPU, cloud inference service or external model download at runtime is required.

## Deploy a published image

Requirements: Docker Engine with Compose v2 and OpenSSL. The GitHub repository/package may be private; authenticate once with a GitHub token authorized to read packages if necessary:

```sh
# Use a personal access token with read:packages, not the TinyASR API key.
read -rs GHCR_TOKEN
printf '%s' "$GHCR_TOKEN" | docker login ghcr.io -u mrMigles --password-stdin
unset GHCR_TOKEN

git clone https://github.com/mrMigles/tinyasr-api.git
cd tinyasr-api
sh init.sh
```

The init script creates a random 256-bit bearer key in `secrets/api_key` (it never prints it), pulls the image and starts the service. Existing keys are preserved. The API is bound to `127.0.0.1:8000` by default. To build locally instead: `sh init.sh --build` (do not set `ASR_IMAGE` to the GHCR image if building locally).

```sh
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

The image is published at `ghcr.io/mrmigles/tinyasr-api:latest` for successful `main` CI runs, as well as immutable-by-convention commit SHA tags (`sha-<full-commit-sha>`) and `v*` release tags. For production, prefer an image digest or tested SHA tag over `latest`.

## API

| Method | Path | Authorization |
| --- | --- | --- |
| GET | `/health` | None (liveness/readiness; model loaded before startup) |
| GET | `/v1/models` | Bearer key |
| POST | `/v1/audio/transcriptions` | Bearer key |

```sh
export TINYASR_API_KEY=$(cat secrets/api_key)
curl -fsS http://127.0.0.1:8000/v1/audio/transcriptions \
  -H "Authorization: Bearer $TINYASR_API_KEY" \
  -F model=tinyasr -F language=ru -F file=@voice.ogg
# {"text":"..."}
```

`model=tinyasr` is required. Specify `language=ru`, `en` or `uk` to force a language, or omit it for automatic detection among these three. Language ID is based on the first 60 seconds of the recording; if no speech is found there, Russian is the fallback. One language is used for each recognition, not simultaneous language switching. Other upstream model packs are not bundled.

Supported inputs: WAV, OGG/Opus, MP3, MPGA, MPEG audio, FLAC, AAC, M4A, MP4, WebM, MKV (audio extracted from the first audio track). Send a real `multipart/form-data` upload with Content-Length. Default max file is 25 MiB and max decoded audio is 600 seconds. `response_format=json` (default), `text` or `verbose_json` (word times, duration, language) are supported. `prompt` is passed as native context biasing. No streaming, translation, diarization, chat completions, SRT/VTT or segment timestamps. The API implements the OpenAI transcription request/response subset that Recap uses; it is not a complete OpenAI server.

### Python OpenAI client

```python
import os
from openai import OpenAI

asr = OpenAI(base_url="http://127.0.0.1:8000/v1", api_key=os.environ["TINYASR_API_KEY"], timeout=180)
with open("voice.ogg", "rb") as audio:
    response = asr.audio.transcriptions.create(model="tinyasr", file=audio, language="ru")
print(response.text)
```

### Recap integration

Recap currently shares `_get_openai_client()` for text requests and transcriptions. Do **not** replace `RECAP_LLM_URL` or `OPENAI_TOKEN` with this service: it cannot serve chat or embeddings. Add a dedicated transcription OpenAI client and point `_transcribe_audio_file()` to it, with existing LLM config as fallback. Use these proposed variables:

```dotenv
RECAP_TRANSCRIPTION_URL=https://asr.example.com/v1
RECAP_TRANSCRIPTION_TOKEN=<the contents of secrets/api_key>
RECAP_TRANSCRIPTION_MODEL=tinyasr
RECAP_TRANSCRIPTION_LANGUAGE=ru
```

Omit `RECAP_TRANSCRIPTION_LANGUAGE` for auto-detection. Recap's `.ogg` voice and `.mp4` video note uploads work without changing its file conversion logic. These URL/token variables require a small change to Recap; they are not implemented in the existing Recap repository as of the initial TinyASR integration. Alternatively, if Recap already talks to a LiteLLM gateway you control, add the model route using `litellm.example.yaml` and only change `RECAP_TRANSCRIPTION_MODEL=tinyasr` in Recap. Check the route with your LiteLLM version.

For two containers on the same Docker host, use a shared user-defined Docker network named e.g. `asr-internal`, add both containers to it, and set the base URL to `http://tinyasr:8000/v1`. Network DNS names do not resolve across unrelated Compose projects by default. For a remote host, use HTTPS as described below.

## Security and configuration

- Mandatory constant-time Bearer key comparison on every non-health endpoint. API key mounted as a file; no real key is committed. The host `secrets/` directory is private (`0700`); the key file is `0644` inside it so the unprivileged container can read the Compose bind-mounted secret. Docker/host administrators can still read it.
- Container runs as UID/GID 10001, read-only root filesystem, all capabilities dropped, no-new-privileges, process/CPU/RAM limits. Temporary files live in capped tmpfs and are removed after each request; no audio or transcript is persisted. Audio is converted only to 16 kHz mono float PCM locally; FFmpeg is subprocess-isolated, restricted to known input demuxers and local file/pipe protocols, time and duration limits. Keep the OS and FFmpeg patched.
- One in-flight transcription per instance (429 + Retry-After if busy), 30 authenticated requests/minute, 30s upload timeout, 60s FFmpeg timeout, max 25 MiB audio, 600s decoded duration. Native inference itself is not hard-timed out. Uvicorn connection limit and size caps protect shared resources; this is not a public multi-tenant quota system.
- Logging excludes request bodies, transcript content, key, and FFmpeg output. API docs are disabled and health returns minimal status. Container uses a single worker; models initialize once and stay in RAM, and each request gets a separate native file session.
- Default host binding is loopback. For remote access, configure your existing HTTPS reverse proxy using `nginx.example.conf` (replace hostname/cert paths; adds TLS, body cap, IP-based throttling). Do not expose plain HTTP with a bearer key over an untrusted network. Do not change the host binding to `0.0.0.0` without protection.
- Rotate the key: replace the file atomically inside the private directory, set appropriate permissions, recreate the container (`docker compose up -d --force-recreate`), and update clients. A single active API key is supported.

Configuration is in `.env.example` (copy to `.env` if needed). Default limits are coordinated with 128 MiB temporary storage and 1 GiB RAM. If raising duration or upload limits, review tmpfs size, RAM, concurrency and reverse proxy limits together. Thread count defaults to 2 and should not exceed the CPU allocation unless load-tested.

## CI and testing

GitHub Actions builds the image natively on `ubuntu-24.04` (AMD64) and `ubuntu-24.04-arm` (ARM64). Each architecture must start its real container, load actual upstream models, transcribe synthetic English OGG and a public Russian WAV/MP4 sample, validate auto-detection with word times, and reject unauthorized or bad input before being pushed under a commit-specific architecture tag. The Russian sample is downloaded at test time from [bond005/wav2vec2-large-ru-golos](https://huggingface.co/bond005/wav2vec2-large-ru-golos) at a pinned revision; runtime images do not include or download it. The final multi-arch manifest is published only after both succeed. No package secrets beyond the standard Actions token are required. Private repository/package access and Actions availability are controlled by your GitHub account settings.

For local wrapper checks with Python dependencies, GCC and FFmpeg installed: `python tests/smoke.py` (a test C ABI double, not real ASR). For full native tests from a locally built image with `espeak-ng` and FFmpeg installed: `ASR_IMAGE=tinyasr-api:local bash tests/integration.sh` (then `docker compose down`).

Upstream is pinned to commit `c2e03f26442ab2e4b9e14c3919a85eede2f86d84` (API version 10, Apache-2.0 at that revision); see [upstream license](https://github.com/dkaraush/tinyasr/blob/c2e03f26442ab2e4b9e14c3919a85eede2f86d84/LICENSE). The upstream license is included in the runtime image. This wrapper modifies only Cargo's library output type to build the C ABI as a shared library. The weights and source are pinned together. Image base tags and OS packages are not digest-pinned; rebuild and scan periodically.
