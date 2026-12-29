#!/usr/bin/env bash
# Real model inference; run from the repository root.
set -euo pipefail
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
export ASR_API_KEY="${ASR_API_KEY:-sk-asr-$(openssl rand -hex 32)}"
export ASR_BIND=127.0.0.1
KEY=$ASR_API_KEY
BASE="http://127.0.0.1:${ASR_PORT:-8000}"
docker compose up -d --no-build --pull never
for i in $(seq 1 60); do
    if curl -fsS --max-time 2 "$BASE/health" >/dev/null; then break; fi
    if [ "$i" = 60 ]; then echo 'Service did not become ready' >&2; exit 1; fi
    sleep 2
done
status=$(curl -s -o /dev/null -w '%{http_code}' "$BASE/v1/models")
[[ "$status" == 401 ]]
curl -fsS -H "Authorization: Bearer $KEY" "$BASE/v1/models" | python3 -c 'import json,sys; assert json.load(sys.stdin)["data"][0]["id"] == "tinyasr"'
espeak-ng -v en-us -s 145 -w "$TMP/english.wav" 'Hello. This is a test of speech recognition.'
# The robotic Russian eSpeak voice can be rejected by Silero VAD. Use a pinned public speech fixture instead.
curl --fail --location --retry 3 --max-time 60 \
    https://huggingface.co/bond005/wav2vec2-large-ru-golos/resolve/88313900714233f1d3562ad4bd4bd07bce1132f3/test_sound_ru.flac \
    -o "$TMP/russian.flac"
ffmpeg -nostdin -loglevel error -i "$TMP/russian.flac" -ar 16000 -ac 1 "$TMP/russian.wav"
ffmpeg -nostdin -loglevel error -i "$TMP/english.wav" -c:a libopus "$TMP/voice.ogg"
ffmpeg -nostdin -loglevel error -f lavfi -i color=c=black:s=64x64:r=5 -i "$TMP/russian.wav" -c:v libx264 -c:a aac -shortest "$TMP/note.mp4"
transcribe() {
    curl -fsS --max-time 180 -H "Authorization: Bearer $KEY" \
        -F model=tinyasr -F "file=@$1" "${@:2}" "$BASE/v1/audio/transcriptions"
}
transcribe "$TMP/voice.ogg" -F language=en > "$TMP/en.json"
transcribe "$TMP/russian.wav" -F language=ru > "$TMP/ru-wav.json"
transcribe "$TMP/note.mp4" -F language=ru > "$TMP/ru.json"
transcribe "$TMP/english.wav" -F response_format=verbose_json > "$TMP/auto.json"
python3 - "$TMP" <<'PY'
import json, pathlib, re, sys
p = pathlib.Path(sys.argv[1])
en = json.loads((p/'en.json').read_text())['text']
ru_wav = json.loads((p/'ru-wav.json').read_text())['text']
ru = json.loads((p/'ru.json').read_text())['text']
auto = json.loads((p/'auto.json').read_text())
print('Public test fixtures:', {'English OGG': en, 'Russian WAV': ru_wav, 'Russian MP4': ru, 'auto language': auto['language']})
assert re.search(r'hello|test|speech', en, re.I), repr(en)
assert re.search(r'нейросет|хорошо', ru_wav, re.I), repr(ru_wav)
assert re.search(r'нейросет|хорошо', ru, re.I), repr(ru)
assert auto['language'] == 'en' and auto['text'].strip() and auto['words'], auto
print('Real inference passed: English OGG, Russian WAV and MP4, automatic language detection.')
PY
# Verify actual HTTP requests from the official SDK, including chunked file uploads.
"${ASR_SDK_PYTHON:-python3}" tests/openai_sdk.py "$BASE/v1" "$TMP/voice.ogg" "$TMP/note.mp4"
printf 'not an audio container' > "$TMP/invalid.ogg"
status=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $KEY" -F model=tinyasr -F "file=@$TMP/invalid.ogg" "$BASE/v1/audio/transcriptions")
[[ "$status" == 400 ]]
echo 'Authentication and invalid audio checks passed.'
