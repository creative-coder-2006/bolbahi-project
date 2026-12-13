import { useCallback, useEffect, useRef, useState } from "react";
import { ChevronDown, Delete, Keyboard, Mic, MicOff, Phone as PhoneIcon, PhoneOff, Play, ShieldCheck, Volume2, VolumeX } from "lucide-react";
import { LanguagePicker, useLang } from "../App";
import { api, clearSession, loadSession, sandboxId, saveSession, type Card, type Turn } from "../lib/api";
import { Mic as MicCapture, play, playBlob, stopPlayback } from "../lib/audio";
import { SCENES } from "../lib/demoScript";
import { ENGLISH, fmtINR, NATIVE, t, tb, type Locale } from "../lib/i18n";

type Role = "bookkeeper" | "member";
type Ev = { id: number; kind: "user" | "bot" | "key" | "system"; text: string; en?: string | null; locale?: string;
  confidence?: number | null; understood?: string | null; turn?: Turn };
const NUMBER = "999";
const STEPS = ["INTENT_CAPTURED", "VALIDATING", "READ_BACK", "AWAITING_CONFIRMATION", "COMMITTED"];
const SILENCE_MS = 1100, MAX_MS = 15000, MIN_MS = 450;
// Adaptive voice threshold: tracks the room's noise floor so open mic works in a quiet office and a noisy hall.
const thresholdFor = (noise: number) => Math.min(0.22, Math.max(0.03, noise * 3.2));
let eid = 0;

export default function Phone() {
  const { lang, setLang, setLocked } = useLang();
  const [role, setRole] = useState<Role>("bookkeeper");
  const [consent, setConsent] = useState(() => localStorage.getItem("bolbahi.consent") === "yes");
  const [dialed, setDialed] = useState("");
  const [call, setCall] = useState<"idle" | "ringing" | "live">("idle");
  useEffect(() => { setLocked(call !== "idle"); return () => setLocked(false); }, [call, setLocked]);
  const [notice, setNotice] = useState("");
  const [startedAt, setStartedAt] = useState(0);
  const [now, setNow] = useState(Date.now());
  const [events, setEvents] = useState<Ev[]>([]);
  const [session, setSession] = useState<Record<string, any>>({});
  const [lastTurn, setLastTurn] = useState<Turn | null>(null);
  const [phase, setPhase] = useState<"idle" | "listening" | "hearing" | "processing" | "speaking">("idle");
  const [muted, setMuted] = useState(false);
  const [ptt, setPtt] = useState(false);
  const [speakerOn, setSpeakerOn] = useState(true);
  const [showType, setShowType] = useState(false);
  const [typed, setTyped] = useState("");
  const [showDemo, setShowDemo] = useState(false);
  const [micError, setMicError] = useState(false);
  const [level, setLevel] = useState(0);
  const [threshold, setThreshold] = useState(0.045);
  const noise = useRef(0.015);
  const speakGen = useRef(0);
  const [pins, setPins] = useState<any[]>([]);
  const [bkPin, setBkPin] = useState("");

  const sess = useRef<{ session_id: string; token: string } | null>(null);
  const micRef = useRef<MicCapture | null>(null);
  const busy = useRef(false);                         // processing or BolBahi speaking: ignore the mic
  const seg = useRef<{ on: boolean; chunks: ArrayBuffer[]; start: number; lastVoice: number; voiced: number }>({ on: false, chunks: [], start: 0, lastVoice: 0, voiced: 0 });
  const preroll = useRef<ArrayBuffer[]>([]);
  const pttHeld = useRef(false);
  const flags = useRef({ muted: false, ptt: false, speakerOn: true });
  const reminder = useRef<{ timer?: number; count: number }>({ count: 0 });
  const pendingTurn = useRef<Turn | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  flags.current = { muted, ptt, speakerOn };

  useEffect(() => { const i = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(i); }, []);
  useEffect(() => { panelRef.current?.scrollTo({ top: panelRef.current.scrollHeight, behavior: "smooth" }); }, [events]);
  useEffect(() => { api("/api/demo/members").then((d) => { setPins(d.members); setBkPin(d.bookkeeper_pin || ""); }).catch(() => {}); }, []);

  const push = (e: Omit<Ev, "id">) => { const id = ++eid; setEvents((x) => [...x, { ...e, id }]); return id; };
  // Bracketed English for what the caller said arrives after the reply (never delays the call).
  const fillTranslation = (id: number, text: string, locale?: string | null) => {
    if (!locale || locale === "en-IN") return;
    api<{ translation_en: string | null }>("/api/translate", { method: "POST", body: JSON.stringify({ text, locale }) })
      .then((r) => r.translation_en && setEvents((x) => x.map((e) => (e.id === id ? { ...e, en: r.translation_en } : e)))).catch(() => {});
  };
  const auth = () => ({ Authorization: `Bearer ${sess.current?.token}` });

  // ---------------------------------------------------------------- replies
  const clearReminder = () => { if (reminder.current.timer) clearTimeout(reminder.current.timer); reminder.current.timer = undefined; };
  const armReminder = () => {
    clearReminder();
    if (!pendingTurn.current || reminder.current.count >= 2) return;
    reminder.current.timer = window.setTimeout(() => {
      // No keypress for 10 s: re-read the proposal (the 1/0 prompt is part of it).
      const pt = pendingTurn.current;
      if (!pt || !sess.current) return;
      reminder.current.count += 1;
      push({ kind: "system", text: "↻ " + tb(lang, "pressKeys") });
      speak(pt);
    }, 10000);
  };

  const cancelSpeech = () => { speakGen.current += 1; stopPlayback(); };
  const doneSpeaking = (gen: number) => {
    if (gen !== speakGen.current) return;
    setTimeout(() => { if (gen === speakGen.current) { busy.current = false; setPhase("listening"); armReminder(); } }, 300);
  };
  // Text appears instantly; speech is fetched sentence by sentence and played while the next one is synthesised.
  const speak = async (turn: Turn) => {
    const gen = ++speakGen.current;
    const parts = turn.speech_parts || [];
    if (!flags.current.speakerOn || (!parts.length && !turn.audio?.b64)) { busy.current = false; setPhase("listening"); armReminder(); return; }
    busy.current = true;
    setPhase("speaking");
    if (turn.audio?.available && turn.audio.b64) { play(turn.audio.b64, turn.audio.mime || "audio/mpeg", () => doneSpeaking(gen)); return; }
    const fetchPart = (text: string) => fetch("/api/tts", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, locale: turn.language, format: "mp3" }) }).then((r) => (r.ok ? r.blob() : null)).catch(() => null);
    let next: Promise<Blob | null> | null = fetchPart(parts[0]);
    for (let i = 0; i < parts.length; i++) {
      const blob = await next;
      if (gen !== speakGen.current) return;
      next = i + 1 < parts.length ? fetchPart(parts[i + 1]) : null;
      if (blob) await playBlob(blob);
      if (gen !== speakGen.current) return;
    }
    doneSpeaking(gen);
  };

  const onTurn = useCallback((turn: Turn) => {
    setLastTurn(turn);
    setSession(turn.session || {});
    if (turn.display || turn.cards?.length) push({ kind: "bot", text: turn.display, en: turn.display_en, locale: turn.language, turn });
    const pending = !!turn.session?.pending;
    if (pending) { if (pendingTurn.current !== turn) reminder.current.count = 0; pendingTurn.current = turn; }
    else { pendingTurn.current = null; clearReminder(); }
    speak(turn);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [lang, setLang]);

  // ---------------------------------------------------------------- server calls
  const post = async (path: string, body: unknown) => {
    if (!sess.current) return;
    busy.current = true;
    setPhase("processing");
    try {
      onTurn(await api<Turn>(`/api/sessions/${sess.current.session_id}/${path}?audio=none`, { method: "POST", body: JSON.stringify(body), headers: auth() }));
    } catch { busy.current = false; setPhase("listening"); }
  };

  const sendAudio = async (pcm: Blob) => {
    if (!sess.current) return;
    busy.current = true;
    setPhase("processing");
    try {
      const r = await fetch(`/api/sessions/${sess.current.session_id}/audio?audio=none`, { method: "POST", body: pcm, headers: { ...auth(), "Content-Type": "application/octet-stream" } });
      const d = await r.json();
      if (d.asr?.text) {
        const turn: Turn | null = d.turn;
        const id = push({ kind: "user", text: d.asr.text, locale: d.asr.locale, confidence: d.asr.confidence,
          en: d.asr.translation_en ?? null, understood: turn?.understood_en ?? null });
        if (!d.asr.translation_en) fillTranslation(id, d.asr.text, d.asr.locale);
      }
      if (d.turn) onTurn(d.turn); else { busy.current = false; setPhase("listening"); }
    } catch { busy.current = false; setPhase("listening"); }
  };

  // ---------------------------------------------------------------- microphone (open mic + VAD)
  const finishSegment = () => {
    const s = seg.current;
    seg.current = { on: false, chunks: [], start: 0, lastVoice: 0, voiced: 0 };
    if (s.voiced >= MIN_MS) sendAudio(new Blob(s.chunks));
    else if (!busy.current) setPhase("listening");
  };

  const startMic = async () => {
    try {
      const m = new MicCapture();
      micRef.current = m;
      m.onChunk = (pcm, peak) => {
        setLevel(peak);
        const f = flags.current;
        if (f.muted || busy.current) { seg.current.on = false; seg.current.chunks = []; preroll.current = []; return; }
        if (!seg.current.on) {                                 // learn the room's noise floor between utterances
          noise.current = noise.current * 0.95 + Math.min(peak, 0.2) * 0.05;
          setThreshold(thresholdFor(noise.current));
        }
        const VOICE_ON = thresholdFor(noise.current);
        const nowMs = Date.now(), s = seg.current;
        if (f.ptt) {                                         // push-to-talk: record while the button is held
          if (pttHeld.current) { if (!s.on) { s.on = true; s.start = nowMs; } s.chunks.push(pcm); s.voiced += 100; }
          return;
        }
        if (!s.on) {
          preroll.current = [...preroll.current.slice(-2), pcm];
          if (peak > VOICE_ON) { s.on = true; s.start = nowMs; s.lastVoice = nowMs; s.chunks = [...preroll.current]; s.voiced = 100; setPhase("hearing"); }
          return;
        }
        s.chunks.push(pcm);
        if (peak > VOICE_ON) { s.lastVoice = nowMs; s.voiced += 100; }
        if (nowMs - s.lastVoice > SILENCE_MS || nowMs - s.start > MAX_MS) finishSegment();
      };
      await m.start();
      setMicError(false);
    } catch { setMicError(true); }
  };
  const stopMic = async () => { const m = micRef.current; micRef.current = null; if (m) await m.stop(); };

  // ---------------------------------------------------------------- call lifecycle
  const connect = async (s: { session_id: string; token: string }) => {
    sess.current = s;
    setCall("live");
    setPhase("listening");
    await startMic();
  };

  useEffect(() => {
    const s = loadSession();
    if (!s) return;
    fetch(`/api/sessions/${s.session_id}`, { headers: { Authorization: `Bearer ${s.token}` } })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => {
        setRole(s.mode === "member" ? "member" : "bookkeeper");
        setDialed(NUMBER);
        setStartedAt(Date.now());
        setSession(d.session);
        push({ kind: "system", text: `↻ ${d.session.state}${d.session.pending ? " · " + d.session.pending : ""}` });
        connect(s);
      })
      .catch(() => clearSession());
    return () => { stopMic(); stopPlayback(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function placeCall() {
    if (dialed !== NUMBER) { setNotice(tb(lang, "notReachable")); return; }
    setNotice("");
    setEvents([]);
    setCall("ringing");
    ring();
    const res = await api("/api/sessions", { method: "POST", body: JSON.stringify({ mode: role === "member" ? "member" : "meeting", language: lang, group_id: sandboxId(), text_first: true }) });
    const s = { session_id: res.session_id, token: res.token, mode: role === "member" ? "member" : "meeting", language: lang };
    saveSession(s);
    setStartedAt(Date.now());
    await connect(s);
    onTurn(res.greeting);
  }

  async function hangUp() {
    clearReminder();
    pendingTurn.current = null;
    await stopMic();
    cancelSpeech();
    sess.current = null;
    busy.current = false;
    clearSession();
    setCall("idle");
    setPhase("idle");
    setDialed("");
    push({ kind: "system", text: "— call ended —" });
  }

  function pressKey(k: string) {
    beep(k);
    if (call !== "live") { setNotice(""); setDialed((d) => (d + k).slice(0, 12)); return; }
    clearReminder();
    const label = session.awaiting === "pin" ? "•" : k;
    push({ kind: "key", text: label });
    cancelSpeech();
    post("keypad", { key: k });
  }

  async function sendTyped(text: string) {
    if (!sess.current) return;
    busy.current = true;
    setPhase("processing");
    try {
      const r = await api<Turn>(`/api/sessions/${sess.current.session_id}/text?audio=none`, { method: "POST", body: JSON.stringify({ text, locale: lang }), headers: auth() });
      const id = push({ kind: "user", text, locale: lang, understood: r.understood_en ?? null, en: (r as any).translation_en ?? null });
      if (!(r as any).translation_en) fillTranslation(id, text, lang);
      onTurn(r);
    } catch { busy.current = false; setPhase("listening"); }
  }

  function changeLanguage(l: Locale) {
    if (call === "idle") setLang(l);   // fixed for the whole call once dialled
  }

  async function speakForMe(text: string, locale: string) {
    if (!sess.current) return;
    push({ kind: "system", text: `🔊 ${t(lang, "speakForMe")}` });
    busy.current = true;
    setPhase("processing");
    const r = await fetch("/api/tts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, locale, format: "pcm16k" }) });
    if (!r.ok) { busy.current = false; setPhase("listening"); return; }
    await sendAudio(await r.blob());
  }

  const elapsed = startedAt && call === "live" ? Math.floor((now - startedAt) / 1000) : 0;
  const pending = !!session.pending;
  const isMember = role === "member";
  const sub: Record<string, string> = call !== "live" || session.awaiting === "pin" ? {} :   // no hints while keying a PIN
    pending ? { "1": t(lang, "yes"), "0": t(lang, "no") } :
    isMember ? { "2": t(lang, "savings"), "3": t(lang, "myLoan"), "4": t(lang, "recent") } :
    { "1": t(lang, "k1"), "4": t(lang, "k4"), "5": t(lang, "k5"), "0": t(lang, "k0") };
  const phaseLabel = muted ? tb(lang, "muted") : phase === "speaking" ? tb(lang, "speaking") : phase === "processing" ? tb(lang, "thinking")
    : phase === "hearing" ? tb(lang, "listening") : phase === "listening" ? (ptt ? tb(lang, "pushToTalk") : tb(lang, "listening")) : "";

  return (
    <main className="mx-auto grid max-w-7xl gap-6 px-4 py-6 lg:grid-cols-[400px_1fr]">
      {/* ======================= PHONE ======================= */}
      <section className="space-y-3">
        <div className="grid grid-cols-2 gap-2">
          <label className="text-xs text-slate-600">
            <span lang={lang}>{tb(lang, "role")}</span>
            <div className="relative mt-1">
              <select value={role} disabled={call !== "idle"} onChange={(e) => setRole(e.target.value as Role)}
                className="w-full appearance-none rounded-xl border border-slate-300 bg-white px-3 py-2.5 pr-8 text-sm font-semibold text-slate-900 disabled:opacity-50">
                <option value="bookkeeper" className="bg-white">{tb(lang, "roleBookkeeper")}</option>
                <option value="member" className="bg-white">{tb(lang, "roleMember")}</option>
              </select>
              <ChevronDown size={16} className="pointer-events-none absolute right-2.5 top-3 text-slate-500" />
            </div>
          </label>
          <div className="text-xs text-slate-600">
            <span lang={lang}>{tb(lang, "language")}</span>
            <div className="mt-1"><LanguagePicker value={lang} onChange={changeLanguage} compact disabled={call !== "idle"} /></div>
          </div>
        </div>

        <div className="relative mx-auto w-full max-w-[400px] overflow-hidden rounded-[2.6rem] border border-slate-200 bg-gradient-to-b from-white to-slate-50 p-5 shadow-[0_30px_80px_-20px_rgba(0,0,0,.75)]">
          {/* display */}
          <div className="mb-4 min-h-[128px] rounded-3xl bg-slate-50 px-4 py-3 text-center">
            {call === "idle" ? (
              <>
                <div className="text-[11px] uppercase tracking-widest text-slate-500" lang={lang}>{tb(lang, "dialHint")}</div>
                <div className="mt-1 flex items-center justify-center gap-2">
                  <div className="min-h-[44px] font-mono text-4xl tracking-[0.2em]">{dialed || <span className="text-slate-300">999</span>}</div>
                  {dialed && <button onClick={() => setDialed((d) => d.slice(0, -1))} aria-label="delete" className="rounded-full p-2 text-slate-600 hover:bg-slate-100"><Delete size={20} /></button>}
                </div>
                {notice && <div lang={lang} className="mt-1 text-xs text-rose-600">{notice}</div>}
              </>
            ) : (
              <>
                <div className="flex items-center justify-center gap-2 text-sm text-slate-600">
                  <span className="grid h-6 w-6 place-items-center rounded-full bg-gradient-to-br from-amber-300 to-orange-500 text-[11px] font-black text-[#0b1020]">ब</span>
                  BolBahi · {NUMBER}
                </div>
                <div className="mt-1 font-mono text-3xl">{call === "ringing" ? "…" : `${String(Math.floor(elapsed / 60)).padStart(2, "0")}:${String(elapsed % 60).padStart(2, "0")}`}</div>
                <div className="mt-1 text-xs text-slate-500">{tb(lang, isMember ? "role_member" : "role_bookkeeper")} · <span lang={session.language || lang}>{NATIVE[(session.language || lang) as Locale]}</span></div>
                <div className="mt-2 flex items-center justify-center gap-2 text-xs">
                  <span className={`h-2 w-2 rounded-full ${muted ? "bg-rose-400" : phase === "speaking" ? "bg-amber-300" : "bg-emerald-400"}`} />
                  <span lang={lang} className="text-slate-700">{phaseLabel}</span>
                  {!muted && (phase === "listening" || phase === "hearing") && (
                    <span className="relative h-2 w-24 overflow-hidden rounded bg-slate-100" title={`mic level / voice threshold ${threshold.toFixed(3)}`}>
                      <span className={`block h-full ${level > threshold ? "bg-emerald-400" : "bg-slate-300"}`} style={{ width: `${Math.min(100, level * 300)}%` }} />
                      <span className="absolute top-0 h-full w-0.5 bg-amber-300" style={{ left: `${Math.min(100, threshold * 300)}%` }} />
                    </span>)}
                </div>
              </>
            )}
          </div>

          {/* keypad: always visible */}
          <div className="grid grid-cols-3 gap-3">
            {["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"].map((k) => {
              const hint = sub[k];
              const yesNo = pending && (k === "1" || k === "0");
              return (
                <button key={k} onClick={() => pressKey(k)}
                  className={`flex h-[68px] flex-col items-center justify-center rounded-full transition active:scale-95 ${yesNo ? (k === "1" ? "bg-emerald-100 ring-2 ring-emerald-400" : "bg-rose-100 ring-2 ring-rose-400") : "bg-slate-100 hover:bg-slate-200"}`}>
                  <span className="text-[26px] font-semibold leading-none">{k}</span>
                  <span lang={lang} className="mt-1 h-3 max-w-[90px] truncate text-[10px] text-slate-600">{hint || ""}</span>
                </button>
              );
            })}
          </div>

          {/* call controls */}
          <div className="mt-5 flex items-center justify-between">
            <Ctl label={tb(lang, "mute")} onClick={() => setMuted(!muted)} active={muted} disabled={call !== "live"}>{muted ? <MicOff /> : <Mic />}</Ctl>
            {call === "idle" ? (
              <button onClick={placeCall} disabled={!consent} aria-label={t(lang, "call")}
                className="grid h-[72px] w-[72px] place-items-center rounded-full bg-emerald-500 text-white shadow-lg shadow-emerald-500/30 hover:bg-emerald-400 disabled:opacity-40"><PhoneIcon size={30} /></button>
            ) : (
              <button onClick={hangUp} aria-label={t(lang, "endCall")}
                className="grid h-[72px] w-[72px] place-items-center rounded-full bg-rose-600 text-white shadow-lg shadow-rose-600/30 hover:bg-rose-500"><PhoneOff size={30} /></button>
            )}
            <Ctl label={t(lang, "speaker")} onClick={() => { setSpeakerOn(!speakerOn); cancelSpeech(); busy.current = false; setPhase("listening"); }} active={!speakerOn}>{speakerOn ? <Volume2 /> : <VolumeX />}</Ctl>
          </div>

          <div className="mt-4 flex items-center justify-center gap-2 text-xs">
            <button onClick={() => setPtt(false)} className={`rounded-full px-3 py-1 ${!ptt ? "bg-slate-900 text-white" : "bg-slate-100"}`}>{tb(lang, "openMic")}</button>
            <button onClick={() => setPtt(true)} className={`rounded-full px-3 py-1 ${ptt ? "bg-slate-900 text-white" : "bg-slate-100"}`}>{tb(lang, "pushToTalk")}</button>
            <button onClick={() => setShowType(!showType)} aria-label={t(lang, "typeInstead")} className="rounded-full bg-slate-100 p-1.5"><Keyboard size={14} /></button>
          </div>
          {ptt && call === "live" && (
            <button onPointerDown={() => { pttHeld.current = true; setPhase("hearing"); }} onPointerUp={() => { pttHeld.current = false; finishSegment(); }}
              onPointerLeave={() => { if (pttHeld.current) { pttHeld.current = false; finishSegment(); } }}
              className="mt-3 w-full rounded-2xl bg-amber-400 py-3 font-bold text-[#0b1020] active:bg-amber-300">🎙 {tb(lang, "pushToTalk")}</button>
          )}
          {showType && call === "live" && (
            <form onSubmit={(e) => { e.preventDefault(); if (typed.trim()) { sendTyped(typed); setTyped(""); } }} className="mt-3 flex gap-2">
              <input value={typed} onChange={(e) => setTyped(e.target.value)} lang={lang} className="min-w-0 flex-1 rounded-xl bg-slate-100 px-3 py-2 outline-none" placeholder={t(lang, "typeInstead")} />
              <button className="rounded-xl bg-slate-200 px-3 text-sm">{t(lang, "send")}</button>
            </form>
          )}
          {micError && <p lang={lang} className="mt-2 text-center text-xs text-rose-600">{tb(lang, "micBlocked")}</p>}
          <p lang={lang} className="mt-3 text-center text-[10px] text-slate-500">{t(lang, "disclosure")}</p>
        </div>

        {!consent && (
          <div className="rounded-3xl border border-amber-300 bg-amber-50 p-4">
            <div className="mb-1 flex items-center gap-2 font-semibold text-amber-700"><ShieldCheck size={18} /> <span lang={lang}>{tb(lang, "consentTitle")}</span></div>
            <p lang={lang} className="text-sm text-slate-700">{t(lang, "consentBody")}</p>
            {lang !== "en-IN" && <p className="mt-1 text-xs text-slate-500">({t("en-IN", "consentBody")})</p>}
            <button onClick={() => { setConsent(true); localStorage.setItem("bolbahi.consent", "yes"); }}
              className="mt-3 w-full rounded-2xl bg-amber-300 py-2.5 font-bold text-[#0b1020]">{tb(lang, "agree")}</button>
          </div>
        )}
        {!isMember && bkPin && (
          <div className="rounded-3xl border border-slate-200 bg-white shadow-sm p-4">
            <h3 lang={lang} className="mb-2 text-sm font-bold">{tb(lang, "demoPins")}</h3>
            <div className="text-sm"><b lang={lang}>{tb(lang, "roleBookkeeper")}</b> <span className="ml-2 font-mono tracking-widest text-slate-700">{bkPin}</span></div>
          </div>
        )}
        {isMember && (
          <div className="rounded-3xl border border-slate-200 bg-white shadow-sm p-4">
            <h3 lang={lang} className="mb-2 text-sm font-bold">{tb(lang, "demoPins")}</h3>
            <div className="grid grid-cols-5 gap-1.5 text-xs">
              {pins.map((p) => <div key={p.member_id} className="rounded-lg bg-white px-2 py-1.5"><b>{p.name_en}</b> <span className="text-slate-500">{p.pin}</span><div className="text-slate-500" lang="hi">{p.name_hi}</div></div>)}
            </div>
          </div>
        )}
      </section>

      {/* ======================= LIVE CALL PANEL ======================= */}
      <section className="flex min-h-[70vh] flex-col rounded-3xl border border-slate-200 bg-white shadow-sm">
        <div className="flex flex-wrap items-center gap-2 border-b border-slate-200 px-5 py-3">
          <h2 lang={lang} className="text-lg font-bold">{tb(lang, "callPanel")}</h2>
          <ol className="ml-auto flex flex-wrap gap-1 text-[10px] uppercase tracking-wide">
            {STEPS.map((s) => { const on = lastTurn?.trail?.includes(s);
              return <li key={s} className={`rounded-full px-2 py-1 ${on ? (s === "COMMITTED" ? "bg-emerald-100 text-emerald-700" : "bg-amber-100 text-amber-800") : "bg-white text-slate-400"}`}>{s.replaceAll("_", " ")}</li>; })}
          </ol>
        </div>
        <div ref={panelRef} className="scrollbar-thin flex-1 space-y-3 overflow-y-auto px-5 py-4" aria-live="polite">
          {events.length === 0 && <p lang={lang} className="pt-10 text-center text-slate-500">{tb(lang, "callIdle")}</p>}
          {events.map((e) => <EventRow key={e.id} e={e} ui={lang} />)}
        </div>
        {pending && call === "live" && (
          <div className="border-t border-amber-300 bg-amber-50 px-5 py-3 text-center font-semibold text-amber-800" lang={lang}>⌨ {tb(lang, "pressKeys")}</div>
        )}
        {!isMember && (
          <div className="border-t border-slate-200">
            <button onClick={() => setShowDemo(!showDemo)} className="flex w-full items-center gap-2 px-5 py-3 text-sm text-slate-700 hover:bg-slate-50">
              <Play size={14} /> <span lang={lang}>{tb(lang, "demoScript")}</span> <ChevronDown size={14} className={`ml-auto transition ${showDemo ? "rotate-180" : ""}`} />
            </button>
            {showDemo && (
              <div className="scrollbar-thin max-h-72 space-y-3 overflow-y-auto px-5 pb-4">
                {SCENES.filter((s) => s.mode === "meeting").map((sc) => (
                  <div key={sc.title}>
                    <div className="mb-1 text-xs font-semibold text-amber-700">{sc.title}</div>
                    {sc.lines.map((l, i) => (
                      <div key={i} className="mb-1 flex items-center gap-2 rounded-xl bg-white px-3 py-2">
                        <div className="min-w-0 flex-1"><div lang={l.locale}>{l.text}</div><div className="text-[11px] text-slate-500">{ENGLISH[l.locale]} · {l.note}</div></div>
                        <button disabled={call !== "live" || l.locale !== (session.language || lang)} onClick={() => speakForMe(l.text, l.locale)}
                          title={l.locale !== (session.language || lang) ? `choose ${ENGLISH[l.locale]} before dialling` : t(lang, "speakForMe")}
                          className="rounded-full bg-slate-100 p-2 hover:bg-slate-200 disabled:opacity-25"><Play size={13} /></button>
                      </div>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </section>
    </main>
  );
}

function Ctl({ children, label, onClick, active, disabled }: { children: React.ReactNode; label: string; onClick: () => void; active?: boolean; disabled?: boolean }) {
  return (
    <button onClick={onClick} disabled={disabled} aria-label={label} aria-pressed={active} title={label}
      className={`grid h-14 w-14 place-items-center rounded-full disabled:opacity-30 ${active ? "bg-slate-900 text-white" : "bg-slate-100 hover:bg-slate-200"}`}>{children}</button>
  );
}

function EventRow({ e, ui }: { e: Ev; ui: Locale }) {
  if (e.kind === "system") return <div className="text-center text-xs text-slate-500">{e.text}</div>;
  if (e.kind === "key") return <div className="ml-auto w-fit rounded-full bg-violet-100 px-3 py-1 text-sm text-violet-800">⌨ {tb(ui, "keypadPress")}: <b>{e.text}</b></div>;
  if (e.kind === "user") {
    return (
      <div className="ml-auto max-w-[88%] rounded-2xl rounded-br-sm bg-sky-50 px-4 py-2.5">
        <div className="text-[10px] uppercase tracking-wide text-sky-700">{tb(ui, "you")} · {tb(ui, "heard")}</div>
        <div lang={e.locale} className="text-[15px] text-sky-950">{e.text}</div>
        {e.en && <div className="text-sm text-sky-800">({e.en})</div>}
        <div className="mt-1 flex flex-wrap gap-x-3 text-[11px] text-sky-700">
          {e.locale && <span>{NATIVE[e.locale as Locale] || e.locale} ({ENGLISH[e.locale as Locale] || e.locale})</span>}
          {e.confidence != null && <span>{tb(ui, "confidence")}: <b>{Math.round(e.confidence * 100)}%</b></span>}
        </div>
        {e.understood && <div className="mt-1 rounded-lg bg-emerald-50 px-2 py-1 text-xs text-emerald-700">✓ {tb(ui, "understood")}: {e.understood}</div>}
      </div>
    );
  }
  const turn = e.turn!;
  return (
    <div className="max-w-[92%] space-y-2">
      {e.text && (
        <div className="rounded-2xl rounded-bl-sm bg-slate-100 px-4 py-2.5">
          <div className="text-[10px] uppercase tracking-wide text-slate-500">BolBahi · {NATIVE[turn.language]} ({ENGLISH[turn.language]})</div>
          <div lang={turn.language} className="text-[15px]">{e.text}</div>
          {e.en && <div className="text-sm text-slate-600">({e.en})</div>}
          <div className="mt-1 flex flex-wrap gap-2 text-[10px] text-slate-400">
            {turn.audio?.available ? <span>🔊 {turn.audio.provider === "amazon-polly" ? `Polly · ${turn.audio.voice}` : `Indic TTS · ${turn.audio.voice?.split("/")[1]}`}</span>
              : turn.audio ? <span className="text-rose-600">🔇 {tb(ui, "ttsUnavailable")}</span> : null}
            {turn.intent?.intent && <span className="rounded bg-slate-100 px-1">{turn.intent.intent}</span>}
          </div>
        </div>
      )}
      {turn.cards?.map((c, i) => <CardView key={i} c={c} ui={ui} />)}
    </div>
  );
}

function CardView({ c, ui }: { c: Card; ui: Locale }) {
  const box = "rounded-2xl border px-4 py-2.5 text-sm";
  if (c.type === "confirmation") return (
    <div className={`${box} border-amber-300 bg-amber-50`}>
      <div className="mb-1 text-xs font-semibold uppercase text-amber-700">{tb(ui, "awaitingConfirmation")} · {c.kind}</div>
      {c.entries?.map((x: any) => <div key={x.member_id} className="flex justify-between"><span>{x.name}</span><b>{x.display}</b></div>)}
      {c.entries?.length > 1 && <div className="flex justify-between border-t border-slate-200 pt-1 font-bold"><span>{tb(ui, "total")}</span><span>{fmtINR(c.total_paise)}</span></div>}
      {c.breakdown && <div className="grid grid-cols-2"><span>{c.name}</span><b className="text-right">{fmtINR(c.breakdown.amount_paise)}</b>
        <span>{tb(ui, "interest")}</span><span className="text-right">{fmtINR(c.breakdown.interest_paise)}</span>
        <span>{tb(ui, "principal")}</span><span className="text-right">{fmtINR(c.breakdown.principal_paise)}</span>
        <span>{tb(ui, "remaining")}</span><span className="text-right">{fmtINR(c.breakdown.outstanding_after)}</span></div>}
      {c.kind === "LOAN_REQUEST" && <div>{c.name} · {fmtINR(c.amount_paise)} · {c.months}m · EMI ≈ {fmtINR(c.emi_paise)}</div>}
      {c.kind === "ATTENDANCE" && <div><b>{c.present_count}/{c.total}</b> ✓ · {tb(ui, "absentLabel")}: {c.absent_names?.length ? c.absent_names.join(", ") : "—"}</div>}
      <div className="mt-2 flex gap-2 text-xs"><span className="rounded-full bg-emerald-100 px-2 py-0.5">1 = {tb(ui, "yes")}</span><span className="rounded-full bg-rose-100 px-2 py-0.5">0 = {tb(ui, "no")}</span></div>
    </div>
  );
  if (c.type === "committed") return (
    <div className={`${box} border-emerald-300 bg-emerald-50`}>
      <div className="text-xs font-semibold uppercase text-emerald-700">✓ {tb(ui, "recorded")} · DynamoDB</div>
      {c.txns?.map((x: any) => <div key={x.txn_id} className="flex justify-between gap-2 font-mono text-[11px] text-slate-700"><span>{x.type} {x.member_id}</span><span>{fmtINR(x.amount_paise)}</span><span title={x.audit_hash}>#{x.audit_hash?.slice(0, 10)}</span></div>)}
    </div>
  );
  if (c.type === "reconciliation") return (
    <div className={`${box} ${c.status === "MATCHED" ? "border-emerald-300 bg-emerald-50" : "border-rose-300 bg-rose-50"}`}>
      <div className="text-xs font-semibold uppercase">{tb(ui, "reconciliation")} · {c.status}</div>
      <div className="grid grid-cols-2"><span>{tb(ui, "expected")}</span><span className="text-right">{fmtINR(c.expected_cash_paise)}</span>
        <span>{tb(ui, "counted")}</span><span className="text-right">{fmtINR(c.actual_paise)}</span>
        <span>{tb(ui, "difference")}</span><b className="text-right">{fmtINR(c.diff_paise)}</b></div>
    </div>
  );
  if (c.type === "balance") return <div className={`${box} border-sky-200 bg-sky-50`}><b>{c.name}</b><div className="flex justify-between"><span>{tb(ui, "savings")}</span><b>{fmtINR(c.savings_paise)}</b></div><div className="flex justify-between"><span>{tb(ui, "loans")}</span><b>{fmtINR(c.loan_outstanding_paise)}</b></div></div>;
  if (c.type === "loan_detail") return <div className={`${box} border-violet-300 bg-violet-50`}><div className="flex justify-between"><span>{tb(ui, "loans")}</span><b>{fmtINR(c.loan_outstanding_paise)}</b></div><div className="flex justify-between"><span>{tb(ui, "interest")}</span><span>{c.monthly_rate_bps / 100}% / month</span></div><div className="flex justify-between"><span>EMI</span><span>≈ {fmtINR(c.emi_paise)}</span></div>{c.last_repayment_paise != null && <div className="flex justify-between"><span>last repayment</span><span>{fmtINR(c.last_repayment_paise)}</span></div>}</div>;
  if (c.type === "recent") return <div className={`${box} border-slate-300 bg-white`}>{c.items.map((x: any, i: number) => <div key={i} className="flex justify-between"><span className="font-mono text-xs">{x.type}</span><span>{fmtINR(x.amount_paise)}</span><span className="text-xs text-slate-500">{new Date(x.at).toLocaleDateString(ui)}</span></div>)}</div>;
  if (c.type === "sealed") return <div className={`${box} border-emerald-300 bg-emerald-50`}>🔒 {tb(ui, "receipt")} <b className="font-mono">{c.receipt}</b></div>;
  if (c.type === "loan") return <div className={`${box} border-violet-300 bg-violet-50`}>{c.status} · {c.member_id} · {fmtINR(c.principal_paise)} · EMI {fmtINR(c.emi_paise)}</div>;
  if (c.type === "meeting") return <div className={`${box} border-slate-300 bg-white`}>{tb(ui, "meeting")} {c.meeting_id} · {c.attendance === "PENDING" ? tb(ui, "attendancePending") : `${c.present?.length} ✓ · ${c.absent?.length} ✗`}</div>;
  if (c.type === "pin_progress") return <div className="text-center tracking-[0.5em]">{"●".repeat(c.digits)}{"○".repeat((c.total || 4) - c.digits)}</div>;
  return null;
}

function beep(k: string) {
  try {
    const f: Record<string, number> = { "1": 697, "2": 697, "3": 697, "4": 770, "5": 770, "6": 770, "7": 852, "8": 852, "9": 852, "*": 941, "0": 941, "#": 941 };
    const ctx = new AudioContext(), o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = f[k] || 800; g.gain.value = 0.05; o.connect(g).connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.12);
    o.onended = () => ctx.close();
  } catch { /* no audio */ }
}

function ring() {
  try {
    const ctx = new AudioContext(), o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = 425; g.gain.value = 0.04; o.connect(g).connect(ctx.destination);
    o.start(); o.stop(ctx.currentTime + 0.9); o.onended = () => ctx.close();
  } catch { /* no audio */ }
}
