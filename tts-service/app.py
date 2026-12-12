"""Self-hosted multilingual Indic TTS (Meta MMS-TTS, VITS) on AWS Fargate.

One small (~36M parameter) model per language, CPU inference, native-script input.
Models are baked into the container image at build time (no runtime calls to any
external speech API). License: CC-BY-NC-4.0 (see docs/LANGUAGE_CAPABILITY.md).
"""
from __future__ import annotations

import io
import logging
import os
import threading
import time
import wave

import numpy as np
import torch
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from transformers import AutoTokenizer, VitsModel

MODELS = ["facebook/mms-tts-kan", "facebook/mms-tts-tel", "facebook/mms-tts-tam", "facebook/mms-tts-ben",
          "facebook/mms-tts-guj", "facebook/mms-tts-mal", "facebook/mms-tts-mar", "facebook/mms-tts-ory",
          "facebook/mms-tts-pan"]
WARMUP = {"facebook/mms-tts-kan": "ನಮಸ್ಕಾರ", "facebook/mms-tts-tel": "నమస్కారం", "facebook/mms-tts-tam": "வணக்கம்",
          "facebook/mms-tts-ben": "নমস্কার", "facebook/mms-tts-guj": "નમસ્તે", "facebook/mms-tts-mal": "നമസ്കാരം",
          "facebook/mms-tts-mar": "नमस्कार", "facebook/mms-tts-ory": "ନମସ୍କାର", "facebook/mms-tts-pan": "ਸਤ ਸ੍ਰੀ ਅਕਾਲ"}
torch.set_num_threads(int(os.environ.get("TTS_THREADS", "2")))
log = logging.getLogger("indic-tts")
app = FastAPI(title="BolBahi Indic TTS")
_models: dict[str, tuple] = {}
_lock = threading.Lock()
_stats = {"loaded": 0, "requests": 0, "started": time.time()}


def load(name: str):
    with _lock:
        if name not in _models:
            tok = AutoTokenizer.from_pretrained(name)
            mdl = VitsModel.from_pretrained(name).eval()
            torch.manual_seed(0)
            _models[name] = (tok, mdl)
            _stats["loaded"] = len(_models)
    return _models[name]


@app.on_event("startup")
def preload():
    def run():
        for m in MODELS:
            try:
                load(m)
                with torch.no_grad():  # warm-up with a native-script sample
                    tok, mdl = _models[m]
                    mdl(**tok(WARMUP[m], return_tensors="pt"))
            except Exception as e:  # keep serving the rest
                log.error("failed to load %s: %s", m, e)
    threading.Thread(target=run, daemon=True).start()


class Req(BaseModel):
    text: str
    model: str


@app.get("/health")
def health():
    return {"ok": True, **_stats, "models": list(_models)}


@app.post("/synthesize")
def synthesize(r: Req):
    if r.model not in MODELS:
        raise HTTPException(400, "unknown model")
    tok, mdl = load(r.model)
    _stats["requests"] += 1
    inputs = tok(r.text, return_tensors="pt")
    if inputs["input_ids"].shape[1] == 0:
        raise HTTPException(422, "text has no characters this voice can read")
    with torch.no_grad():
        torch.manual_seed(0)       # stable speaker character per session
        audio = mdl(**inputs).waveform[0].numpy()
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(mdl.config.sampling_rate)
        w.writeframes(pcm)
    from fastapi.responses import Response
    return Response(buf.getvalue(), media_type="audio/wav")
