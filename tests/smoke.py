"""Tests the real HTTP and FFmpeg paths with a fake native TinyASR C ABI."""
import io
import httpx
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import wave
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
with tempfile.TemporaryDirectory() as temp:
    tmp = Path(temp)
    subprocess.run(['gcc', '-shared', '-fPIC', str(ROOT / 'tests/fake_engine.c'), '-o', str(tmp / 'fake.so')], check=True)
    (tmp / 'tinylid.bin').write_bytes(b'dummy')
    (tmp / 'silero_vad.onnx').write_bytes(b'dummy')
    key = 'sk-asr-' + 'a' * 64
    (tmp / 'key').write_text(key)
    os.environ.update(ASR_API_KEY=key, ASR_API_KEY_FILE=str(tmp / 'no-such-key'), ASR_LIB=str(tmp / 'fake.so'), ASR_MODELS=str(tmp),
                      ASR_MAX_UPLOAD_MB='1', ASR_MAX_AUDIO_SECONDS='2', ASR_MAX_REQUESTS_PER_MINUTE='10')
    from app import app
    def wav(seconds=1):
        with io.BytesIO() as buf:
            with wave.open(buf, 'wb') as w:
                w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
                w.writeframes(b'\0\0' * 16000 * seconds)
            return buf.getvalue()
    auth = {'Authorization': 'Bearer ' + key}
    with TestClient(app) as client:
        assert client.get('/health').status_code == 200
        assert client.get('/v1/models').status_code == 401
        assert client.get('/v1/models', headers=auth).json()['data'][0]['id'] == 'tinyasr'
        assert client.post('/v1/audio/transcriptions', headers=auth, content=b'x'* (3*1024*1024)).status_code == 413
        def request(data=None, audio=None, name='test.wav', headers=auth):
            return client.post('/v1/audio/transcriptions', headers=headers,
                data={'model':'tinyasr', **(data or {})}, files={'file':(name, audio if audio is not None else wav(), 'audio/wav')})
        assert request(headers={}).status_code == 401
        r = request(); assert r.status_code == 200, r.text; assert r.json() == {'text':'test'}
        r = request({'response_format':'verbose_json'}); assert r.json()['language'] == 'en'; assert r.json()['words'][0]['word'] == 'test'
        r = request({'response_format':'text','language':'ru'}); assert r.text == 'test'
        assert request({'language':'de'}).status_code == 400
        assert request(audio=wav(3)).status_code == 413
        assert request(audio=b'invalid').status_code == 400
        assert request(name='evil.m3u8').status_code == 400
        assert request({'model':'bad'}).status_code == 400
        assert request({'stream':'true'}).status_code == 400
        assert request({'temperature':'1'}).status_code == 400
        assert request().status_code == 429
        # Use a separate quota window for the framing regressions.
        app.state.recent.clear()

        def streamed_upload(audio):
            prepared = httpx.Request('POST', 'http://testserver/v1/audio/transcriptions',
                                    data={'model': 'tinyasr'}, files={'file': ('test.wav', audio)})
            body = prepared.read()
            headers = {**auth, 'Content-Type': prepared.headers['content-type']}
            return client.post('/v1/audio/transcriptions', headers=headers,
                               content=(body[i:i+16384] for i in range(0, len(body), 16384)))

        r = streamed_upload(wav())
        assert r.status_code == 200 and r.json() == {'text': 'test'}, r.text
        assert streamed_upload(b'x' * (3 * 1024 * 1024)).status_code == 413
        # The file cap is smaller than the total multipart cap and must still apply.
        assert streamed_upload(b'x' * (1024 * 1024 + 1)).status_code == 413
        assert client.post('/v1/audio/transcriptions', headers={
            **auth, 'Content-Type': 'multipart/form-data; boundary=test',
            'Content-Length': '1', 'Transfer-Encoding': 'chunked',
        }, content=b'x').status_code == 400
        # Errors must release the busy flag: a subsequent valid request succeeds.
        assert request().status_code == 200
print('PASS: C ABI test double, real FFmpeg, authentication, models, JSON/text/timestamps, request size, duration, invalid input, rate limit, chunked uploads and ambiguous framing')
