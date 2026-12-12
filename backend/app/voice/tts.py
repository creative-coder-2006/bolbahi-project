"""TTS Provider Adapter.

1. Amazon Polly (Kajal, neural) for hi-IN and en-IN: the only Indian-language voices
   Polly offers (verified via DescribeVoices in ap-south-1).
2. Self-hosted open-weight Indic TTS (Meta MMS-TTS / VITS, one model per language)
   running on our own ECS Fargate task for the other nine languages.
3. If a voice is unavailable we say so explicitly and keep the transcript; we never
   speak a Kannada answer with a Hindi voice.
"""
from __future__ import annotations

import base64
import io
import logging
import os
import wave
from collections import OrderedDict
from dataclasses import dataclass

import boto3
import httpx

from ..lang import registry

log = logging.getLogger("bolbahi.tts")
INDIC_TTS_URL = os.environ.get("INDIC_TTS_URL", "http://127.0.0.1:8001")
_cache: "OrderedDict[tuple[str, str], TtsAudio]" = OrderedDict()


@dataclass
class TtsAudio:
    available: bool
    provider: str
    voice: str | None
    mime: str | None = None
    data: bytes | None = None
    reason: str | None = None

    def to_json(self) -> dict:
        return {"available": self.available, "provider": self.provider, "voice": self.voice, "mime": self.mime,
                "b64": base64.b64encode(self.data).decode() if self.data else None, "reason": self.reason}


_polly = None


def _polly_client():
    global _polly
    if _polly is None:
        profile = os.environ.get("LOCAL_AWS_PROFILE")
        sess = boto3.Session(profile_name=profile) if profile else boto3.Session()
        _polly = sess.client("polly", region_name=os.environ.get("AWS_REGION", "ap-south-1"))
    return _polly


def synthesize(text: str, locale: str, fmt: str = "mp3") -> TtsAudio:
    """fmt: 'mp3' for playback, 'pcm16k' for feeding back into ASR (demo 'speak for me')."""
    key = (locale + ":" + fmt, text)
    if key in _cache:
        _cache.move_to_end(key)
        return _cache[key]
    cfg = registry.get(locale).tts
    out: TtsAudio
    try:
        if cfg["provider"] == "amazon-polly":
            r = _polly_client().synthesize_speech(
                Text=text, VoiceId=cfg["voice"], Engine=cfg.get("engine", "neural"),
                LanguageCode=cfg["pollyLanguageCode"], OutputFormat="mp3" if fmt == "mp3" else "pcm",
                SampleRate="24000" if fmt == "mp3" else "16000")
            data = r["AudioStream"].read()
            out = TtsAudio(True, "amazon-polly", cfg["voice"], "audio/mpeg" if fmt == "mp3" else "audio/L16;rate=16000", data)
        elif cfg["provider"] == "indic-mms":
            r = httpx.post(f"{INDIC_TTS_URL}/synthesize", json={"text": text, "model": cfg["model"]}, timeout=30)
            r.raise_for_status()
            wav = r.content
            if fmt == "pcm16k":
                out = TtsAudio(True, "indic-mms", cfg["model"], "audio/L16;rate=16000", wav_to_pcm16k(wav))
            else:
                out = TtsAudio(True, "indic-mms", cfg["model"], "audio/wav", wav)
        else:
            out = TtsAudio(False, cfg["provider"], None, reason="no voice configured")
    except Exception as e:
        log.warning("tts failed for %s: %s", locale, e)
        return TtsAudio(False, cfg.get("provider", "?"), cfg.get("voice") or cfg.get("model"), reason=str(e)[:160])
    _cache[key] = out
    if len(_cache) > 300:
        _cache.popitem(last=False)
    return out


def wav_to_pcm16k(wav_bytes: bytes) -> bytes:
    """Convert mono 16-bit WAV at any rate to 16 kHz PCM (linear resample, no numpy)."""
    with wave.open(io.BytesIO(wav_bytes)) as w:
        rate, ch, width = w.getframerate(), w.getnchannels(), w.getsampwidth()
        frames = w.readframes(w.getnframes())
    if width != 2:
        raise ValueError("expected 16-bit wav")
    import array
    a = array.array("h")
    a.frombytes(frames)
    if ch == 2:
        a = array.array("h", a[::2])
    if rate == 16000:
        return a.tobytes()
    ratio = rate / 16000
    n = int(len(a) / ratio)
    out = array.array("h", (a[min(int(i * ratio), len(a) - 1)] for i in range(n)))
    return out.tobytes()


def capability() -> list[dict]:
    rows = []
    for p in registry.all_packs():
        rows.append({"locale": p.locale, "provider": p.tts["provider"],
                     "voice": p.tts.get("voice") or p.tts.get("model")})
    return rows
