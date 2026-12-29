from collections import deque
from contextlib import asynccontextmanager
import hmac
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

import anyio
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse
from starlette.datastructures import UploadFile
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect
from python_multipart.exceptions import MultipartParseError
from starlette.exceptions import HTTPException as StarletteHTTPException

from engine import Engine

MODEL = 'tinyasr'
MAX_UPLOAD = int(os.getenv('ASR_MAX_UPLOAD_MB', '25')) * 1024 * 1024
MAX_BODY = MAX_UPLOAD + 1024 * 1024
MAX_AUDIO = int(os.getenv('ASR_MAX_AUDIO_SECONDS', '600'))
RATE = int(os.getenv('ASR_MAX_REQUESTS_PER_MINUTE', '30'))
THREADS = int(os.getenv('ASR_THREADS', '2'))
FORMATS = {'wav': 'wav', 'mp3': 'mp3', 'mpga': 'mp3', 'mpeg': 'mp3', 'ogg': 'ogg',
           'oga': 'ogg', 'opus': 'ogg', 'flac': 'flac', 'aac': 'aac',
           'm4a': 'mov', 'mp4': 'mov', 'webm': 'matroska', 'mkv': 'matroska'}


def error(status, message, headers=None):
    kind = 'authentication_error' if status == 401 else ('rate_limit_error' if status == 429 else
        ('server_error' if status >= 500 else 'invalid_request_error'))
    return JSONResponse({'error': {'message': message, 'type': kind, 'param': None, 'code': None}},
                        status_code=status, headers=headers)


@asynccontextmanager
async def lifespan(app):
    key = os.getenv('ASR_API_KEY', '').strip().encode('utf-8')
    if not key:
        key_file = Path(os.getenv('ASR_API_KEY_FILE', '/run/secrets/asr_api_key'))
        if key_file.is_file():
            key = key_file.read_bytes().strip()
    if not re.fullmatch(rb'[A-Za-z0-9._~+/-]{32,256}={0,2}', key):
        raise RuntimeError('Set ASR_API_KEY to a strong bearer token (32+ characters), or mount ASR_API_KEY_FILE')
    if min(MAX_UPLOAD, MAX_AUDIO, RATE, THREADS) <= 0:
        raise RuntimeError('Limits must be positive')
    app.state.key = b'Bearer ' + key
    app.state.recent = deque()
    app.state.busy = False
    app.state.engine = Engine(os.getenv('ASR_LIB', '/opt/tinyasr/libtinyasr.so'),
                              Path(os.getenv('ASR_MODELS', '/opt/tinyasr')), THREADS)
    try:
        yield
    finally:
        app.state.engine.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(StarletteHTTPException)
async def http_error(request, exc):
    return error(exc.status_code, str(exc.detail), exc.headers)


@app.middleware('http')
async def guard(request: Request, call_next):
    if request.url.path == '/health' and request.method == 'GET':
        return await call_next(request)
    auth = request.headers.get('authorization', '').encode('utf-8')
    if not hmac.compare_digest(auth, app.state.key):
        return error(401, 'Invalid API key', {'WWW-Authenticate': 'Bearer'})
    if request.url.path != '/v1/audio/transcriptions' or request.method != 'POST':
        return await call_next(request)
    lengths = request.headers.getlist('content-length')
    encodings = request.headers.getlist('transfer-encoding')
    # Reject ambiguous framing; HTTP/2 and chunked uploads need not declare a size.
    if len(lengths) > 1 or (lengths and encodings):
        return error(400, 'Ambiguous request framing')
    if encodings and (len(encodings) != 1 or encodings[0].strip().lower() != 'chunked'):
        return error(400, 'Unsupported Transfer-Encoding')
    if lengths:
        if not re.fullmatch(r'[0-9]{1,12}', lengths[0]):
            return error(400, 'Invalid Content-Length')
        if int(lengths[0]) > MAX_BODY:
            return error(413, 'Request too large')
    if request.headers.get('content-type', '').split(';', 1)[0].strip().lower() != 'multipart/form-data':
        return error(415, 'Expected multipart/form-data')
    now = time.monotonic()
    recent = app.state.recent
    while recent and now - recent[0] >= 60:
        recent.popleft()
    if len(recent) >= RATE:
        return error(429, 'Rate limit exceeded', {'Retry-After': '60'})
    if app.state.busy:
        return error(429, 'Transcription worker busy', {'Retry-After': '2'})
    recent.append(now)
    app.state.busy = True
    try:
        return await call_next(request)
    finally:
        app.state.busy = False


@app.get('/health')
async def health():
    return {'status': 'ok'}


@app.get('/v1/models')
async def models():
    return {'object': 'list', 'data': [{'id': MODEL, 'object': 'model',
                                       'created': 0, 'owned_by': 'local'}]}


def decode_and_transcribe(upload, extension, language, prompt):
    with tempfile.TemporaryDirectory(prefix='asr-') as tmp:
        source = Path(tmp) / 'input'
        pcm = Path(tmp) / 'audio.f32'
        size = 0
        with source.open('wb') as target:
            while block := upload.file.read(1024 * 1024):
                size += len(block)
                if size > MAX_UPLOAD:
                    raise HTTPException(413, 'Audio file too large')
                target.write(block)
        if size == 0:
            raise HTTPException(400, 'Empty audio file')
        command = ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'error', '-xerror',
            '-protocol_whitelist', 'file,pipe', '-threads', '1', '-f', FORMATS[extension],
            '-i', str(source), '-map', '0:a:0', '-vn', '-sn', '-dn', '-t', str(MAX_AUDIO + 1),
            '-ac', '1', '-ar', '16000', '-c:a', 'pcm_f32le', '-f', 'f32le', str(pcm)]
        try:
            subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=60, check=True)
        except subprocess.TimeoutExpired:
            raise HTTPException(408, 'Audio decoding timed out') from None
        except subprocess.CalledProcessError:
            raise HTTPException(400, 'Invalid or unsupported audio') from None
        if not pcm.exists() or pcm.stat().st_size == 0:
            raise HTTPException(400, 'No audio samples found')
        if pcm.stat().st_size > MAX_AUDIO * 16000 * 4:
            raise HTTPException(413, 'Audio duration exceeds limit')
        return app.state.engine.transcribe(pcm, language, prompt)


async def bounded_body(request: Request):
    # ASGI delivers the decoded HTTP body, including for chunked requests.
    # Enforce the limit before passing each chunk to the multipart parser.
    received = 0
    async for chunk in request.stream():
        received += len(chunk)
        if received > MAX_BODY:
            raise HTTPException(413, 'Request too large')
        yield chunk


@app.post('/v1/audio/transcriptions')
async def transcriptions(request: Request):
    try:
        with anyio.fail_after(30):
            form = await MultiPartParser(
                request.headers, bounded_body(request),
                max_files=1, max_fields=12, max_part_size=8192,
            ).parse()
    except TimeoutError:
        return error(408, 'Upload timed out')
    except (MultiPartException, MultipartParseError):
        return error(400, 'Invalid multipart upload')
    except ClientDisconnect:
        return error(400, 'Upload interrupted')
    try:
        file = form.get('file')
        if not isinstance(file, UploadFile):
            return error(400, 'Audio file is required')
        extension = Path(file.filename or '').suffix.lower().lstrip('.')
        if extension not in FORMATS:
            return error(400, 'Unsupported audio extension')
        if file.size is not None and file.size > MAX_UPLOAD:
            return error(413, 'Audio file too large')
        model = form.get('model')
        if model != MODEL:
            return error(400, 'Unknown model; use tinyasr')
        language = form.get('language') or None
        if language is not None:
            if not isinstance(language, str) or language.lower() not in app.state.engine.languages:
                return error(400, 'Supported languages are en, ru, uk; omit language for auto detection')
            language = language.lower()
        fmt = form.get('response_format', 'json')
        if fmt not in ('json', 'text', 'verbose_json'):
            return error(400, 'Supported response formats: json, text, verbose_json')
        prompt = form.get('prompt', '')
        if not isinstance(prompt, str) or len(prompt.encode()) > 4096:
            return error(400, 'Invalid or oversized prompt')
        if form.get('stream', 'false') not in ('false', 'False', '0'):
            return error(400, 'Streaming is not supported')
        try:
            if float(form.get('temperature', '0')) != 0:
                return error(400, 'Only temperature=0 is supported')
        except (ValueError, TypeError):
            return error(400, 'Invalid temperature')
        granularity = form.getlist('timestamp_granularities[]') or form.getlist('timestamp_granularities')
        if any(g != 'word' for g in granularity):
            return error(400, 'Only word timestamps are supported')
        try:
            result = await anyio.to_thread.run_sync(decode_and_transcribe, file, extension, language, prompt)
        except HTTPException:
            raise
        except Exception:
            # Never log audio, transcripts, API keys, or subprocess output.
            return error(500, 'Transcription failed')
        if fmt == 'text':
            return PlainTextResponse(result['text'])
        if fmt == 'verbose_json':
            return {'task': 'transcribe', **result}
        return {'text': result['text']}
    finally:
        await form.close()
