#!/usr/bin/env bash
# Real model inference; run from the repository root.
set -euo pipefail
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
sh init.sh --key-only
KEY=$(cat secrets/api_key)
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
espeak-ng -v ru -s 140 -w "$TMP/russian.wav" 'Привет! Сегодня мы проверяем распознавание речи. Это простой тест.'
ffmpeg -nostdin -loglevel error -i "$TMP/english.wav" -c:a libopus "$TMP/voice.ogg"
ffmpeg -nostdin -loglevel error -f lavfi -i color=c=black:s=64x64:r=5 -i "$TMP/russian.wav" -c:v libx264 -c:a aac -shortest "$TMP/note.mp4"
transcribe() {
    curl -fsS --max-time 180 -H "Authorization: Bearer $KEY" \
        -F model=tinyasr -F "file=@$1" "${@:2}" "$BASE/v1/audio/transcriptions"
}
transcribe "$TMP/voice.ogg" -F language=en > "$TMP/en.json"
transcribe "$TMP/note.mp4" -F language=ru > "$TMP/ru.json"
transcribe "$TMP/english.wav" -F response_format=verbose_json > "$TMP/auto.json"
python3 - "$TMP" <<'PY'
import json, pathlib, re, sys
p = pathlib.Path(sys.argv[1])
en = json.loads((p/'en.json').read_text())['text']
ru = json.loads((p/'ru.json').read_text())['text']
auto = json.loads((p/'auto.json').read_text())
assert re.search(r'hello|test|speech', en, re.I), repr(en)
assert re.search(r'привет|тест|реч|распознав', ru, re.I), repr(ru)
assert auto['language'] in ('en','ru','uk') and auto['text'].strip() and auto['words'], auto
print('Real inference passed: English OGG, Russian MP4 and automatic language detection.')
PY
printf 'not an audio container' > "$TMP/invalid.ogg"
status=$(curl -s -o /dev/null -w '%{http_code}' -H "Authorization: Bearer $KEY" -F model=tinyasr -F "file=@$TMP/invalid.ogg" "$BASE/v1/audio/transcriptions")
[[ "$status" == 400 ]]
echo 'Authentication and invalid audio checks passed.'
