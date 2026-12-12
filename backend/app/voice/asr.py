"""ASR Provider Adapter: Amazon Transcribe Streaming (PCM 16 kHz, mono, s16le).

* Single-language mode: language_code = session language.
* Identification mode: identify_language + a CONSTRAINED language_options list
  (session language, group languages, member preference; at most 5, as AWS
  recommends) with preferred_language = session language.
"""
from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass, field

from amazon_transcribe.client import TranscribeStreamingClient
from amazon_transcribe.handlers import TranscriptResultStreamHandler

log = logging.getLogger("bolbahi.asr")
REGION = os.environ.get("AWS_REGION", "ap-south-1")


def _client() -> TranscribeStreamingClient:
    profile = os.environ.get("LOCAL_AWS_PROFILE")
    if profile:  # local development only: container uses the ECS task role
        import boto3
        from amazon_transcribe.auth import StaticCredentialResolver
        c = boto3.Session(profile_name=profile).get_credentials().get_frozen_credentials()
        return TranscribeStreamingClient(region=REGION, credential_resolver=StaticCredentialResolver(
            c.access_key, c.secret_key, c.token))
    return TranscribeStreamingClient(region=REGION)


_vocab = {"at": 0.0, "ready": set()}


def vocabulary_for(locale: str) -> str | None:
    """Custom vocabulary 'bolbahi-<locale>' (member names + financial terms; scripts/vocab.py) if READY."""
    import time as _t
    if os.environ.get("VOCABULARIES", "on") != "on":
        return None
    if _t.time() - _vocab["at"] > 600:
        _vocab["at"] = _t.time()
        try:
            import boto3
            profile = os.environ.get("LOCAL_AWS_PROFILE")
            sess = boto3.Session(profile_name=profile) if profile else boto3.Session()
            vs = sess.client("transcribe", region_name=REGION).list_vocabularies(NameContains="bolbahi-", MaxResults=100)
            _vocab["ready"] = {v["VocabularyName"] for v in vs["Vocabularies"] if v["VocabularyState"] == "READY"}
        except Exception as e:
            log.warning("vocabulary lookup failed: %s", e)
    name = f"bolbahi-{locale}"
    return name if name in _vocab["ready"] else None


def language_options(session_lang: str, group_langs: list[str], extra: list[str] | None = None) -> list[str]:
    opts: list[str] = []
    for l in [session_lang] + (extra or []) + list(group_langs) + ["en-IN", "hi-IN"]:
        if l and l not in opts:
            opts.append(l)
    return opts[:5]


@dataclass
class AsrResult:
    text: str = ""
    locale: str | None = None
    confidence: float | None = None
    mode: str = "fixed"
    options: list = field(default_factory=list)
    partials: int = 0
    error: str | None = None


class _Handler(TranscriptResultStreamHandler):
    def __init__(self, stream, on_partial):
        super().__init__(stream)
        self.on_partial = on_partial
        self.finals: list[str] = []
        self.confs: list[float] = []
        self.locale = None
        self.partials = 0

    async def handle_transcript_event(self, ev):
        for r in ev.transcript.results:
            if not r.alternatives:
                continue
            alt = r.alternatives[0]
            if getattr(r, "language_code", None):
                self.locale = r.language_code
            if r.is_partial:
                self.partials += 1
                if self.on_partial:
                    await self.on_partial(" ".join(self.finals + [alt.transcript]).strip(), self.locale)
            else:
                self.finals.append(alt.transcript)
                for it in alt.items or []:
                    if getattr(it, "confidence", None) is not None:
                        self.confs.append(float(it.confidence))


async def transcribe(audio_q: "asyncio.Queue[bytes | None]", session_lang: str, options: list[str],
                     identify: bool = True, on_partial=None) -> AsrResult:
    """Consume PCM chunks from audio_q until None, return the final transcript."""
    kw = dict(media_sample_rate_hz=16000, media_encoding="pcm")
    use_lid = identify and len(options) >= 2
    if use_lid:
        kw.update(language_code=None, identify_language=True, language_options=options,
                  preferred_language=session_lang)
    else:
        kw.update(language_code=session_lang)
        vocab = vocabulary_for(session_lang)
        if vocab:
            kw["vocabulary_name"] = vocab
    res = AsrResult(mode="identify" if use_lid else "fixed", options=options if use_lid else [session_lang])
    try:
        stream = await _client().start_stream_transcription(**kw)
    except Exception as e:
        res.error = f"transcribe_start: {e}"
        log.exception("transcribe start failed")
        return res
    handler = _Handler(stream.output_stream, on_partial)

    async def pump():
        try:
            while True:
                chunk = await audio_q.get()
                if chunk is None:
                    break
                for i in range(0, len(chunk), 8000):
                    await stream.input_stream.send_audio_event(audio_chunk=chunk[i:i + 8000])
            await stream.input_stream.send_audio_event(audio_chunk=b"\x00" * 9600)  # 0.3 s tail flush
            await stream.input_stream.end_stream()
        except Exception as e:
            log.warning("audio pump failed: %s", e)

    try:
        await asyncio.wait_for(asyncio.gather(pump(), handler.handle_events()), timeout=45)
    except Exception as e:
        res.error = f"transcribe: {e}"
        log.warning("transcribe stream error: %s", e)
    res.text = " ".join(handler.finals).strip()
    res.locale = handler.locale or (None if use_lid else session_lang)
    res.confidence = round(sum(handler.confs) / len(handler.confs), 3) if handler.confs else None
    res.partials = handler.partials
    return res


async def transcribe_bytes(pcm: bytes, session_lang: str, options: list[str], identify: bool = True) -> AsrResult:
    q: asyncio.Queue = asyncio.Queue()

    async def feed():
        for i in range(0, len(pcm), 3200):  # 100 ms frames, near real time
            await q.put(pcm[i:i + 3200])
            await asyncio.sleep(0.02)
        await q.put(None)

    feeder = asyncio.create_task(feed())
    r = await transcribe(q, session_lang, options, identify)
    await feeder
    return r
