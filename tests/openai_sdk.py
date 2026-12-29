"""Exercise the unmodified official OpenAI SDK against a running TinyASR API."""
import asyncio
import io
import os
from pathlib import Path
import re
import sys

import openai
from openai import AsyncOpenAI, OpenAI


class NonSeekableAudio(io.RawIOBase):
    """Simulate a streamed upload whose length cannot be determined in advance."""

    def __init__(self, path):
        self._file = open(path, "rb")
        self.name = Path(path).name

    def readable(self):
        return True

    def read(self, size=-1):
        return self._file.read(size)

    def close(self):
        self._file.close()
        super().close()


base, ogg, mp4 = sys.argv[1:]
options = dict(base_url=base, api_key=os.environ["ASR_API_KEY"], timeout=180, max_retries=0)


def test_en(result):
    assert re.search(r"hello|test|speech", result.text, re.I), repr(result.text)


def test_ru(result):
    assert re.search(r"нейросет|хорошо", result.text, re.I), repr(result.text)


with OpenAI(**options) as client:
    assert client.models.list().data[0].id == "tinyasr"
    with open(ogg, "rb") as audio:
        test_en(client.audio.transcriptions.create(model="tinyasr", file=audio, language="en"))
    with open(mp4, "rb") as audio:
        test_ru(client.audio.transcriptions.create(model="tinyasr", file=audio, language="ru"))
    with NonSeekableAudio(ogg) as audio:
        test_en(client.audio.transcriptions.create(model="tinyasr", file=audio, language="en"))


async def test_async():
    async with AsyncOpenAI(**options) as client:
        with open(ogg, "rb") as audio:
            test_en(await client.audio.transcriptions.create(model="tinyasr", file=audio, language="en"))


asyncio.run(test_async())
print(f"PASS: OpenAI SDK {openai.__version__}, sync/async, OGG/MP4 and non-seekable upload")
