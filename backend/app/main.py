"""BolBahi API: phone-call voice sessions (WebSocket + REST fallbacks) and the
federation dashboard. Runs on ECS Fargate behind ALB + CloudFront."""
from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse, Response
from pydantic import BaseModel

from .conversation import Conversation, TurnResult
from .engine.ledger import Ledger
from .lang import registry
from .lang.numbers import format_inr
from .nlu import bedrock, local_llm
from .seed import GROUP_ID, MEMBERS, reset, seed
from .voice import asr, translate, tts

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
log = logging.getLogger("bolbahi")

if os.environ.get("TABLE_NAME"):
    from .store.dynamo import DynamoStore
    STORE = DynamoStore()
else:
    from .store.base import MemoryStore
    STORE = MemoryStore()

ORIGIN_SECRET = os.environ.get("ORIGIN_VERIFY_SECRET")
CAPABILITY_FILE = Path(__file__).parent / "capability_results.json"
conv = Conversation(STORE)
app = FastAPI(title="BolBahi API", version="1.0")
app.add_middleware(CORSMiddleware, allow_origins=os.environ.get("CORS_ORIGINS", "*").split(","),
                   allow_methods=["*"], allow_headers=["*"])
STARTED = time.time()


def _warm_prompts():
    """Pre-synthesise the prompts every call uses (all 11 languages), so they play instantly."""
    import threading
    from .conversation import KEYS, Reply
    from .engine.ledger import Ledger as _L

    def run():
        led = _L(STORE, GROUP_ID)
        keys = ["committed", "next_entry", "attendance_next", "member_next", "member_help", "help_meeting",
                "help_no_meeting", "ask_repeat_short", "ask_attendance", "cash_ok_next", "meeting_started",
                "not_recorded", "press_keypad", "confirm_keys", "cash_ask", "ask_repeat", "ask_amount",
                "ask_member", "member_menu", "pin_bad", "no_meeting", "meeting_exists", "goodbye", "lang_switched"]
        for _ in range(30):                       # wait for the TTS sidecar to finish loading
            if tts.synthesize("नमस्ते", "hi-IN").available and tts.synthesize("ನಮಸ್ಕಾರ", "kn-IN").available:
                break
            time.sleep(10)
        for loc in registry.LOCALES:
            for k in keys:
                try:
                    _, sp = conv.render(loc, [Reply(k, dict(KEYS))], led)
                    from .conversation import speech_chunks
                    for part in speech_chunks(sp):
                        tts.synthesize(part, loc)
                except Exception:
                    pass
        log.info("prompt audio cache warmed")
    threading.Thread(target=run, daemon=True).start()


@app.on_event("startup")
def _startup():
    if os.environ.get("WARM_PROMPTS", "on") == "on":
        _warm_prompts()
    if local_llm.URL:   # the sidecar may still be loading; retry quietly until its prompt cache is primed
        def warm_llm():
            for _ in range(40):
                local_llm.warm()
                if local_llm._state["available"]:
                    log.info("self-hosted llm warm (%s ms)", local_llm._state["last_ms"])
                    return
                time.sleep(15)
        threading.Thread(target=warm_llm, daemon=True).start()
    try:
        if seed(STORE):
            log.info("seeded demo group")
    except Exception:
        log.exception("seed failed")


@app.middleware("http")
async def origin_guard(request: Request, call_next):
    # Only CloudFront knows the secret header; direct ALB hits are refused.
    if ORIGIN_SECRET and request.url.path.startswith("/api") and request.url.path != "/api/health":
        if request.headers.get("x-origin-verify") != ORIGIN_SECRET:
            return JSONResponse({"error": "forbidden"}, status_code=403)
    return await call_next(request)


def _turn_json(r: TurnResult, with_audio: bool = True) -> dict:
    """with_audio=False: text-first response; the browser streams r.speech_parts via /api/tts."""
    out = {"display": r.display, "display_en": r.display_en, "understood_en": r.understood_en, "speech": r.speech,
           "language": r.language, "state": r.state, "trail": r.trail, "cards": r.cards, "intent": r.intent,
           "session": r.session, "speech_parts": r.speech_parts}
    if with_audio and r.speech:
        out["audio"] = tts.synthesize(r.speech, r.language).to_json()
    return out


def _auth(sid: str, authorization: str | None) -> str:
    token = (authorization or "").removeprefix("Bearer ").strip()
    try:
        conv.load(sid, token)
    except KeyError:
        raise HTTPException(404, "session not found")
    except PermissionError:
        raise HTTPException(401, "bad token")
    return token


# ------------------------------------------------------------------ meta
@app.get("/api/health")
def health():
    return {"ok": True, "uptime_s": int(time.time() - STARTED), "store": type(STORE).__name__,
            "bedrock": bedrock.status(), "self_hosted_llm": local_llm.status()}


@app.get("/api/languages")
def languages():
    published = STORE.get("META", "CAPABILITY")          # written by scripts/capability_report.py --publish
    if published:
        caps = json.loads(published["data"])
    else:
        caps = json.loads(CAPABILITY_FILE.read_text(encoding="utf-8")) if CAPABILITY_FILE.exists() else {}
    rows = []
    for p in registry.all_packs():
        rows.append({"locale": p.locale, "englishName": p.english_name, "nativeName": p.native_name,
                     "script": p.script, "tier": p.raw.get("tier"), "asr": p.asr, "tts": p.tts,
                     "nlu": {"provider": "bolbahi-lexicon",
                             "fallback": [bedrock.MODEL_ID, f"self-hosted:{local_llm.MODEL_ID}"],
                             "keywords": sum(len(v) for v in p.raw["keywords"].values()),
                             "numberWords": 99 + len(p.numbers.get("hundred", [])) + len(p.numbers.get("thousand", []))},
                     "tests": caps.get(p.locale)})
    return {"languages": rows, "generated": caps.get("_meta")}


# ------------------------------------------------------------------ sessions
class NewSession(BaseModel):
    mode: str = "meeting"          # meeting | member | demo
    language: str = "hi-IN"
    group_id: str | None = None    # per-browser sandbox (sbx-…); default = shared demo group
    text_first: bool = False       # True: no inline audio; the browser streams speech_parts


SANDBOX_RE = re.compile(r"^sbx-[a-z0-9]{8,16}$")


def _group_or_404(gid: str | None, create: bool = False) -> str:
    """Mentor isolation: every browser gets its own sandbox copy of the demo group, so people
    testing at the same time never see each other's meetings, entries or resets."""
    gid = gid or GROUP_ID
    if gid != GROUP_ID and not SANDBOX_RE.match(gid):
        raise HTTPException(400, "bad group id")
    if not STORE.get(f"GROUP#{gid}", "META"):
        if create and gid != GROUP_ID:
            seed(STORE, group_id=gid)
        else:
            raise HTTPException(404, "group not found")
    return gid


@app.post("/api/sessions")
def new_session(body: NewSession):
    if body.mode not in ("meeting", "member", "demo"):
        raise HTTPException(400, "bad mode")
    gid = _group_or_404(body.group_id, create=True)
    st, token = conv.create("member" if body.mode == "member" else "meeting", body.language, group_id=gid)
    st["ui_mode"] = body.mode
    st["role"] = "member" if body.mode == "member" else "bookkeeper"
    STORE.put(st)
    return {"session_id": st["session_id"], "token": token, "group_id": gid,
            "greeting": _turn_json(conv.greeting(st), body.text_first is not True)}


@app.get("/api/sessions/{sid}")
def get_session(sid: str, authorization: str | None = Header(None)):
    _auth(sid, authorization)
    st = conv.load(sid)
    turns = STORE.query(f"SESSION#{sid}", "TURN#")
    return {"session": conv.public(st), "turns": turns[-40:]}


class TextTurn(BaseModel):
    text: str
    locale: str | None = None


@app.post("/api/sessions/{sid}/text")
async def text_turn(sid: str, body: TextTurn, audio: str = "full", authorization: str | None = Header(None)):
    token = _auth(sid, authorization)
    loc = body.locale or conv.load(sid)["language"]
    tr = asyncio.create_task(asyncio.to_thread(translate.to_english, body.text, loc))
    r = await asyncio.to_thread(conv.handle_text, sid, body.text, {"locale": body.locale, "defer_translation": True} if body.locale else {"defer_translation": True}, token)
    out = await asyncio.to_thread(_turn_json, r, audio != "none")
    out["translation_en"] = tr.result() if tr.done() else None   # never wait for translation
    _attach_later(sid, tr)
    return out


class Key(BaseModel):
    key: str


@app.post("/api/sessions/{sid}/keypad")
async def keypad(sid: str, body: Key, audio: str = "full", authorization: str | None = Header(None)):
    token = _auth(sid, authorization)
    r = await asyncio.to_thread(conv.handle_keypad, sid, body.key[:1], token)
    return await asyncio.to_thread(_turn_json, r, audio != "none")


class Lang(BaseModel):
    locale: str


@app.post("/api/sessions/{sid}/language")
async def set_language(sid: str, body: Lang, audio: str = "full", authorization: str | None = Header(None)):
    token = _auth(sid, authorization)
    r = await asyncio.to_thread(conv.set_language, sid, body.locale, "selector", token)
    return await asyncio.to_thread(_turn_json, r, audio != "none")


def _asr_options(sid: str) -> tuple[str, list[str], bool]:
    """Returns (session language, constrained LID candidates, whether to identify).
    While the call expects a short answer (yes/no, cash figure, PIN) recognition is
    locked to the session language: one-word replies are too short for reliable LID."""
    st = conv.load(sid)
    led = Ledger(STORE, st["group_id"])
    extra = []
    # Recognition is locked to the language chosen in the dropdown (product decision): higher accuracy,
    # no cross-language confusion. Switch language with the dropdown or a command in the current language.
    return st["language"], [st["language"]], False


@app.post("/api/sessions/{sid}/audio")
async def audio_turn(sid: str, request: Request, identify: bool = True, audio: str = "full",
                     authorization: str | None = Header(None)):
    """Spoken input as raw 16 kHz mono PCM16 (or WAV). Used by automated spoken end-to-end tests."""
    token = _auth(sid, authorization)
    body = await request.body()
    if body[:4] == b"RIFF":
        body = tts.wav_to_pcm16k(body)
    lang, opts, lid = _asr_options(sid)
    res = await _transcribe_arbitrated(sid, body, lang, opts, identify and lid)
    if not res.text:
        return {"asr": res.__dict__, "turn": None}
    tr = asyncio.create_task(asyncio.to_thread(translate.to_english, res.text, res.locale or lang))
    r = await asyncio.to_thread(conv.handle_text, sid, res.text,
                                {"locale": res.locale or lang, "confidence": res.confidence, "mode": res.mode,
                                 "defer_translation": True}, token)
    turn = await asyncio.to_thread(_turn_json, r, audio != "none")
    res_json = {**res.__dict__, "translation_en": tr.result() if tr.done() else None}
    _attach_later(sid, tr)
    return {"asr": res_json, "turn": turn}


async def _transcribe_arbitrated(sid: str, pcm: bytes, lang: str, opts: list[str], identify: bool) -> "asr.AsrResult":
    """Language-identification second pass. Short utterances are often mis-identified
    (Kannada "ನಗದು ಎಣಿಕೆ" heard as English "Na."). If LID picked a language other than the
    session's AND the result is not understood, re-transcribe the same audio in the session
    language and keep whichever hypothesis BolBahi understands. Explicit switch commands
    ("ಕನ್ನಡದಲ್ಲಿ ಮಾತನಾಡಿ") are understood on the first pass, so switching still works."""
    res = await asr.transcribe_bytes(pcm, lang, opts, identify)
    if not identify or not res.text or res.locale in (None, lang):
        return res
    if await asyncio.to_thread(conv.understands, sid, res.text, res.locale):
        return res
    alt = await asr.transcribe_bytes(pcm, lang, [lang], False)
    if alt.text and await asyncio.to_thread(conv.understands, sid, alt.text, lang):
        alt.mode = f"fixed-retry (LID said {res.locale}: {res.text!r})"
        return alt
    return res


def _attach_later(sid: str, task: "asyncio.Task") -> None:
    """Store the translation on the turn record when it arrives, without delaying the reply."""
    async def run():
        try:
            await asyncio.to_thread(conv.set_turn_translation, sid, await task)
        except Exception:
            log.warning("translation attach failed", exc_info=True)
    asyncio.create_task(run())


class TranslateReq(BaseModel):
    text: str
    locale: str


@app.post("/api/translate")
def translate_endpoint(body: TranslateReq):
    """Literal English for on-screen brackets (cached; Amazon Translate)."""
    if body.locale not in registry.LOCALES or len(body.text) > 1000:
        raise HTTPException(400, "bad request")
    return {"translation_en": translate.to_english(body.text, body.locale)}


class TtsReq(BaseModel):
    text: str
    locale: str
    format: str = "mp3"


@app.post("/api/tts")
def tts_endpoint(body: TtsReq):
    if body.locale not in registry.LOCALES or len(body.text) > 600:
        raise HTTPException(400, "bad request")
    a = tts.synthesize(body.text, body.locale, "pcm16k" if body.format == "pcm16k" else "mp3")
    if not a.available:
        raise HTTPException(503, a.reason or "tts unavailable")
    return Response(a.data, media_type=a.mime)


# ------------------------------------------------------------------ voice websocket
@app.websocket("/ws/call")
async def call(ws: WebSocket):
    if ORIGIN_SECRET and ws.headers.get("x-origin-verify") != ORIGIN_SECRET:
        await ws.close(code=4403)
        return
    await ws.accept()
    sid = token = None
    audio_q: asyncio.Queue | None = None
    asr_task: asyncio.Task | None = None

    async def send(obj):
        await ws.send_text(json.dumps(obj, ensure_ascii=False))

    async def run_turn(fn, *args):
        r = await asyncio.to_thread(fn, *args)
        await send({"type": "turn", **(await asyncio.to_thread(_turn_json, r))})

    async def finish_asr(q: asyncio.Queue, lang: str, opts: list[str], identify: bool):
        async def partial(text, loc):
            await send({"type": "partial", "text": text, "locale": loc})
        t0 = time.time()
        buf: list[bytes] = []
        tee: asyncio.Queue = asyncio.Queue()

        async def copy():
            while True:
                ch = await q.get()
                await tee.put(ch)
                if ch is None:
                    break
                buf.append(ch)
        copier = asyncio.create_task(copy())
        res = await asr.transcribe(tee, lang, opts, identify, partial)
        await copier
        if identify and res.text and res.locale not in (None, lang) and \
                not await asyncio.to_thread(conv.understands, sid, res.text, res.locale):
            alt = await asr.transcribe_bytes(b"".join(buf), lang, [lang], False)
            if alt.text and await asyncio.to_thread(conv.understands, sid, alt.text, lang):
                alt.mode = f"fixed-retry (LID said {res.locale})"
                res = alt
        await send({"type": "final", "text": res.text, "locale": res.locale, "confidence": res.confidence,
                    "mode": res.mode, "options": res.options, "error": res.error, "latency_ms": int((time.time() - t0) * 1000)})
        if res.text:
            await run_turn(conv.handle_text, sid, res.text, {"locale": res.locale, "confidence": res.confidence}, token)
        else:
            await send({"type": "no_speech"})

    try:
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes") is not None:
                if audio_q is not None:
                    await audio_q.put(msg["bytes"])
                continue
            data = json.loads(msg.get("text") or "{}")
            kind = data.get("type")
            if kind == "hello":
                sid, token = data["session_id"], data["token"]
                try:
                    conv.load(sid, token)
                except Exception:
                    await send({"type": "error", "code": "auth"})
                    await ws.close()
                    return
                await send({"type": "ready", "session": conv.public(conv.load(sid))})
            elif not sid:
                await send({"type": "error", "code": "hello_first"})
            elif kind == "start":
                lang, opts, lid = _asr_options(sid)
                audio_q = asyncio.Queue()
                identify = bool(data.get("identify", True)) and lid
                asr_task = asyncio.create_task(finish_asr(audio_q, lang, opts, identify))
                await send({"type": "listening", "language": lang, "options": opts if identify else [lang]})
            elif kind == "stop":
                if audio_q is not None:
                    await audio_q.put(None)
                    audio_q = None
            elif kind == "speak_for_me":
                # Demo aid: synthesise the line and stream it through the REAL Transcribe pipeline.
                loc = data.get("locale") or conv.load(sid)["language"]
                a = await asyncio.to_thread(tts.synthesize, data["text"], loc, "pcm16k")
                if not a.available:
                    await send({"type": "error", "code": "tts_unavailable"})
                    continue
                lang, opts, lid = _asr_options(sid)
                q: asyncio.Queue = asyncio.Queue()
                await send({"type": "listening", "language": lang, "options": opts if lid else [lang], "synthetic": True})
                task = asyncio.create_task(finish_asr(q, lang, opts, lid))
                for i in range(0, len(a.data), 3200):
                    await q.put(a.data[i:i + 3200])
                    await asyncio.sleep(0.05)
                await q.put(None)
                await task
            elif kind == "text":
                await run_turn(conv.handle_text, sid, data["text"], {"locale": data.get("locale")}, token)
            elif kind == "keypad":
                await run_turn(conv.handle_keypad, sid, str(data["key"])[:1], token)
            elif kind == "language":
                await run_turn(conv.set_language, sid, data["locale"], "selector", token)
            elif kind == "ping":
                await send({"type": "pong"})
    except WebSocketDisconnect:
        pass
    except Exception:
        log.exception("ws error")
    finally:
        if audio_q is not None:
            await audio_q.put(None)
        if asr_task:
            try:
                await asyncio.wait_for(asr_task, 10)
            except Exception:
                pass


# ------------------------------------------------------------------ federation dashboard
def _led(gid: str) -> Ledger:
    return Ledger(STORE, _group_or_404(gid, create=True))


@app.get("/api/groups")
def groups():
    led = Ledger(STORE, GROUP_ID)
    g = led.group()
    pos = led.group_position()
    cur = led.current_meeting()
    return {"groups": [{"group_id": GROUP_ID, "name": g["name"], "names": g["names"], "village": g["village"],
                        "default_language": g["default_language"], "enabled_languages": g["enabled_languages"],
                        **pos, "meeting_open": bool(cur)}]}


@app.get("/api/groups/{gid}/overview")
def overview(gid: str):
    led = _led(gid)
    g = led.group()
    members = []
    for m in led.members():
        p = led.member_position(m["member_id"])
        members.append({"member_id": m["member_id"], "names": m["names"],
                        "savings_paise": p["savings_paise"], "loan_outstanding_paise": p["loan_outstanding_paise"]})
    txns = sorted(led.txns(), key=lambda t: t["created_at"], reverse=True)
    meetings = sorted(led.meetings(), key=lambda m: m["opened_at"], reverse=True)
    loans = led.loans()
    exceptions = [{"meeting_id": m["meeting_id"], "diff_paise": m.get("reconciliation_diff_paise"),
                   "status": m.get("reconciliation")} for m in meetings
                  if m.get("reconciliation") in ("EXCEPTION", "RECOUNT_REQUESTED")]
    incomplete = [m["meeting_id"] for m in meetings if m["status"] == "OPEN"]
    lang_mix: dict[str, int] = {}
    for t in txns:
        l = t.get("source_language") or "und"
        if l not in ("und",):
            lang_mix[l] = lang_mix.get(l, 0) + 1
    return {"group": {k: g[k] for k in ("group_id", "name", "names", "village", "default_language",
                                        "enabled_languages", "financial_configuration")},
            "position": led.group_position(), "members": members, "transactions": txns[:200],
            "meetings": meetings[:20], "loans": loans,
            "pending_approvals": [l for l in loans if l["status"] == "PENDING_APPROVAL"],
            "exceptions": exceptions, "incomplete_meetings": incomplete, "language_mix": lang_mix}


@app.get("/api/groups/{gid}/audit")
def audit(gid: str, limit: int = 200):
    led = _led(gid)
    ev = led.audit_events()
    return {"events": list(reversed(ev))[:limit], "verification": led.verify_chain()}


@app.get("/api/groups/{gid}/audit/verify")
def audit_verify(gid: str):
    return _led(gid).verify_chain()


@app.get("/api/groups/{gid}/export.csv")
def export(gid: str):
    led = _led(gid)
    names = {m["member_id"]: m["names"]["en-IN"] for m in led.members()}
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["txn_id", "created_at", "type", "member_id", "member_name", "amount_inr", "interest_inr",
                "principal_inr", "meeting_id", "source_language", "reverses", "audit_hash"])
    for t in led.txns():
        w.writerow([t["txn_id"], t["created_at"], t["type"], t.get("member_id"), names.get(t.get("member_id"), ""),
                    format_inr(t["amount_paise"]).replace("₹", ""),
                    format_inr(t.get("interest_paise", 0)).replace("₹", ""),
                    format_inr(t.get("principal_paise", 0)).replace("₹", ""), t.get("meeting_id"),
                    t.get("source_language"), t.get("reverses", ""), t.get("audit_hash")])
    return Response("﻿" + buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{gid}-ledger.csv"'})


@app.get("/api/groups/{gid}/meetings/{mid}/report")
def meeting_report(gid: str, mid: str):
    led = _led(gid)
    m = STORE.get(led.pk, f"MEETING#{mid}")
    if not m:
        raise HTTPException(404)
    totals = m.get("totals") or led.meeting_totals(mid)
    tx = [t for t in led.txns() if t.get("meeting_id") == mid]
    return {"meeting": m, "totals": totals, "transactions": tx}


@app.get("/api/calls")
def calls(limit: int = 30, group_id: str | None = None):
    """Call log for the activity dashboard: every call and every turn (heard text, translation,
    confidence, what BolBahi understood, keypad presses, reply in both languages)."""
    rows = STORE.scan_prefix("SESSION#")
    sessions: dict[str, dict] = {}
    turns: dict[str, list] = {}
    for r in rows:
        sid = r["PK"][8:]
        if r["SK"] == "STATE":
            if group_id and r.get("group_id") != group_id:
                continue
            sessions[sid] = {k: r.get(k) for k in ("session_id", "mode", "role", "ui_mode", "language", "member_id",
                                                   "state", "created_at", "updated_at", "ended_at", "turns",
                                                   "language_history")}
        elif r["SK"].startswith("TURN#"):
            turns.setdefault(sid, []).append(r)
    out = []
    for sid, sess in list(sessions.items()):
        t = sorted(turns.get(sid, []), key=lambda x: x["SK"])
        out.append({**sess, "turn_log": [{k: x.get(k) for k in ("timestamp", "channel", "original_text", "translation_en",
                                                              "detected_locale", "confidence", "intent", "understood_en",
                                                              "reply", "reply_en", "state", "nlu_provider")} for x in t]})
    out.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return {"calls": out[:limit]}


@app.get("/api/demo/members")
def demo_members():
    """Fictional demo PINs, shown on the guided-demo screen."""
    return {"members": [{"member_id": m[0], "name_en": m[2], "name_hi": m[1], "pin": m[4]} for m in MEMBERS],
            "fictional": True}


@app.post("/api/demo/reset")
def demo_reset(group_id: str | None = None):
    reset(STORE, _group_or_404(group_id, create=True))
    return {"ok": True}


# ------------------------------------------------------------------ static frontend (API Gateway mode)
STATIC_DIR = Path(os.environ.get("STATIC_DIR", Path(__file__).resolve().parents[1] / "static"))
if STATIC_DIR.is_dir():
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    app.mount("/assets", StaticFiles(directory=STATIC_DIR / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith(("api/", "ws/")):
            raise HTTPException(404)
        f = STATIC_DIR / path
        if path and f.is_file() and STATIC_DIR in f.resolve().parents:
            return FileResponse(f)
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
