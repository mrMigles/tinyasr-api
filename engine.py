import array
import ctypes as C
import json
import os
from pathlib import Path
import sys

P = C.c_void_p
U = C.c_uint32
S = C.c_size_t
B = C.c_char_p
F = C.POINTER(C.c_float)


class Engine:
    def __init__(self, lib_path: str, models: Path, threads: int):
        if sys.byteorder != "little" or array.array('f').itemsize != 4:
            raise RuntimeError('Expected little-endian float32 platform')
        self.lib = C.CDLL(lib_path)
        signatures = {
            'tinyasr_version': (U, []),
            'tinyasr_load_file': (P, [B, B, P, S]),
            'tinyasr_set_threads': (None, [P, U]),
            'tinyasr_lang_count': (U, [P]),
            'tinyasr_lang': (B, [P, U]),
            'tinyasr_free': (None, [P]),
            'tinyasr_file_new': (P, [P, B, U, P, S]),
            'tinyasr_file_set_context': (None, [P, B, B, B, C.c_float]),
            'tinyasr_file_push': (None, [P, F, S]),
            'tinyasr_file_next': (B, [P]),
            'tinyasr_file_finish': (None, [P]),
            'tinyasr_file_free': (None, [P]),
            'tinylid_load': (P, [B, S]),
            'tinylid_set_vad': (C.c_int32, [P, B, S]),
            'tinylid_set_threads': (None, [P, U]),
            'tinylid_detect': (C.c_int32, [P, F, S, B, P, S, P]),
            'tinylid_free': (None, [P]),
        }
        for name, (result, args) in signatures.items():
            fn = getattr(self.lib, name)
            fn.restype, fn.argtypes = result, args
        if self.lib.tinyasr_version() != 10:
            raise RuntimeError('Unexpected TinyASR C API version')
        self.model = self.lid = None
        try:
            error = C.create_string_buffer(512)
            self.model = self.lib.tinyasr_load_file(os.fsencode(models / 'en-ru-uk.tzf'),
                os.fsencode(models / 'silero_vad.onnx'), error, len(error))
            if not self.model:
                raise RuntimeError('ASR model load failed: ' + error.value.decode(errors='replace'))
            self.lib.tinyasr_set_threads(self.model, threads)
            self.languages = tuple(self.lib.tinyasr_lang(self.model, n).decode()
                for n in range(self.lib.tinyasr_lang_count(self.model)))
            if not {'en', 'ru', 'uk'}.issubset(self.languages):
                raise RuntimeError('Unexpected ASR language pack')
            lid_data = (models / 'tinylid.bin').read_bytes()
            self.lid = self.lib.tinylid_load(lid_data, len(lid_data))
            if not self.lid:
                raise RuntimeError('LID model load failed')
            vad = (models / 'silero_vad.onnx').read_bytes()
            if self.lib.tinylid_set_vad(self.lid, vad, len(vad)) != 0:
                raise RuntimeError('LID VAD load failed')
            self.lib.tinylid_set_threads(self.lid, threads)
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.lid:
            self.lib.tinylid_free(self.lid)
            self.lid = None
        if self.model:
            self.lib.tinyasr_free(self.model)
            self.model = None

    @staticmethod
    def pcm(raw):
        data = array.array('f')
        data.frombytes(raw)
        return (C.c_float * len(data)).from_buffer(data)

    def transcribe(self, path: Path, language: str | None, prompt: str):
        duration = path.stat().st_size / (16000 * 4)
        with path.open('rb') as audio:
            if language is None:
                samples = self.pcm(audio.read(60 * 16000 * 4))
                out = C.create_string_buffer(32)
                probability = C.c_float()
                status = self.lib.tinylid_detect(self.lid, samples, len(samples),
                    ','.join(self.languages).encode(), out, len(out), C.byref(probability))
                if status < 0:
                    raise RuntimeError('Language detection failed')
                language = out.value.decode() if status == 1 else 'ru'
                # A silent opening can precede speech. Still run the full transcription.
                audio.seek(0)
            err = C.create_string_buffer(512)
            handle = self.lib.tinyasr_file_new(self.model, language.encode(), 4, err, len(err))
            if not handle:
                raise RuntimeError('ASR session creation failed')
            words = []
            def drain():
                while True:
                    result = self.lib.tinyasr_file_next(handle)
                    if result is None:
                        break
                    words.extend(json.loads(result))
            try:
                if prompt:
                    self.lib.tinyasr_file_set_context(handle, None, None, prompt.encode(), 1.5)
                while chunk := audio.read(16000 * 4):
                    pcm = self.pcm(chunk)
                    self.lib.tinyasr_file_push(handle, pcm, len(pcm))
                    drain()
                self.lib.tinyasr_file_finish(handle)
                drain()
            finally:
                self.lib.tinyasr_file_free(handle)
        text = ''.join(('' if i == 0 or w.get('join') else ' ') + w['text']
                       for i, w in enumerate(words)).strip()
        return {'text': text, 'language': language, 'duration': duration,
                'words': [{'word': w['text'], 'start': w['start'], 'end': w['end']}
                          for w in words]}
