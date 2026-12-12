import { useCallback, useEffect, useRef, useState } from "react";
import { Grid3x3, Keyboard, Mic, MicOff, Phone as PhoneIcon, PhoneOff, Play, ShieldCheck, Volume2, VolumeX, Wifi, WifiOff } from "lucide-react";
import { LanguagePicker, useLang } from "../App";
import { api, clearSession, loadSession, saveSession, wsUrl, type Card, type Turn } from "../lib/api";
import { Mic as MicCapture, play, stopPlayback } from "../lib/audio";
import { SCENES } from "../lib/demoScript";
import { ENGLISH, fmtINR, NATIVE, t, type Locale } from "../lib/i18n";

type Msg = { id: number; role: "user" | "bot" | "system"; text: string; locale?: string; detected?: string | null;
  confidence?: number | null; synthetic?: boolean; turn?: Turn };
type Mode = "meeting" | "member" | "demo";
const STEPS = ["INTENT_CAPTURED", "VALIDATING", "READ_BACK", "AWAITING_CONFIRMATION", "COMMITTED"];
let mid = 0;

export default function Phone() {
  const { lang, setLang } = useLang();
  const [mode, setMode] = useState<Mode>("demo");
  const [consent, setConsent] = useState(() => localStorage.getItem("bolbahi.consent") === "yes");
  const [call, setCall] = useState<"idle" | "calling" | "connected" | "ended">("idle");
  const [net, setNet] = useState<"up" | "down">("up");
  const [startedAt, setStartedAt] = useState(0);
  const [now, setNow] = useState(Date.now());
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [partial, setPartial] = useState("");
  const [mic, setMic] = useState<"idle" | "listening" | "processing">("idle");
  const [speaking, setSpeaking] = useState(false);
  const [speakerOn, setSpeakerOn] = useState(true);
  const [showKeypad, setShowKeypad] = useState(false);
  const [showType, setShowType] = useState(false);
  const [typed, setTyped] = useState("");
  const [session, setSession] = useState<Record<string, any>>({});
  const [lastTurn, setLastTurn] = useState<Turn | null>(null);
  const [micError, setMicError] = useState(false);
  const [pins, setPins] = useState<any[]>([]);
  const ws = useRef<WebSocket | null>(null);
  const micRef = useRef<MicCapture | null>(null);
  const sessRef = useRef<{ session_id: string; token: string } | null>(null);
  const silence = useRef({ heard: false, quietSince: 0, started: 0 });
  const scrollRef = useRef<HTMLDivElement>(null);

  useEffect(() => { const i = setInterval(() => setNow(Date.now()), 1000); return () => clearInterval(i); }, []);
  useEffect(() => { scrollRef.current?.scrollTo({ top: scrollRef.current.scrollHeight, behavior: "smooth" }); }, [msgs, partial]);
  useEffect(() => { api("/api/demo/members").then((d) => setPins(d.members)).catch(() => {}); }, []);

  const push = (m: Omit<Msg, "id">) => setMsgs((x) => [...x, { ...m, id: ++mid }]);

  const onTurn = useCallback((turn: Turn) => {
    setLastTurn(turn);
    setSession(turn.session || {});
    if (turn.display) push({ role: "bot", text: turn.display, locale: turn.language, turn });
    else if (turn.cards?.length) push({ role: "system", text: "", turn });
    if (turn.language && turn.language !== lang) setLang(turn.language as Locale);
    if (turn.audio?.available && turn.audio.b64 && speakerOn) {
      setSpeaking(true);
      play(turn.audio.b64, turn.audio.mime || "audio/mpeg", () => setSpeaking(false));
    }
  }, [lang, setLang, speakerOn]);

  // Transport: WebSocket (live partial captions) where the edge supports it; otherwise HTTPS
  // per-utterance upload (API Gateway). Conversation state lives server-side either way.
  const transport = useRef<"ws" | "http">("ws");
  const chunks = useRef<ArrayBuffer[]>([]);
  const authHdr = () => ({ Authorization: `Bearer ${sessRef.current?.token}` });
  const httpTurn = async (path: string, body: unknown) => {
    try {
      const r = await api<Turn>(`/api/sessions/${sessRef.current!.session_id}/${path}`, { method: "POST", body: JSON.stringify(body), headers: authHdr() });
      setNet("up");
      onTurn(r);
    } catch { setNet("down"); }
    setMic("idle");
  };
  const httpAudio = async (pcm: Blob) => {
    try {
      const r = await fetch(`/api/sessions/${sessRef.current!.session_id}/audio`, { method: "POST", body: pcm, headers: { ...authHdr(), "Content-Type": "application/octet-stream" } });
      const d = await r.json();
      setNet("up");
      if (d.asr?.text) push({ role: "user", text: d.asr.text, locale: d.asr.locale, detected: d.asr.locale, confidence: d.asr.confidence });
      if (d.turn) onTurn(d.turn); else push({ role: "system", text: t(lang, "noSpeech") });
    } catch { setNet("down"); }
    setMic("idle");
  };

  const connect = useCallback((s: { session_id: string; token: string }) => {
    if (transport.current === "http") { setCall("connected"); return; }
    let ready = false;
    const fallback = () => { if (!ready && transport.current === "ws") { transport.current = "http"; ws.current = null; setNet("up"); setCall("connected"); } };
    const timer = setTimeout(fallback, 3500);
    const sock = new WebSocket(wsUrl("/ws/call"));
    ws.current = sock;
    sock.onopen = () => { setNet("up"); sock.send(JSON.stringify({ type: "hello", ...s })); };
    sock.onerror = () => { clearTimeout(timer); fallback(); };
    sock.onclose = () => {
      if (!ready) return;
      setNet("down");
      if (sessRef.current) setTimeout(() => sessRef.current && connect(sessRef.current), 1500); // auto-reconnect, state is server-side
    };
    sock.onmessage = (ev) => {
      if (!ready) { ready = true; clearTimeout(timer); }
      const d = JSON.parse(ev.data);
      if (d.type === "ready") { setCall("connected"); setSession(d.session); }
      else if (d.type === "partial") setPartial(d.text);
      else if (d.type === "listening" && d.synthetic) setMic("listening");
      else if (d.type === "final") {
        setPartial("");
        setMic("processing");
        if (d.text) push({ role: "user", text: d.text, locale: d.locale, detected: d.locale, confidence: d.confidence });
      } else if (d.type === "no_speech") { setMic("idle"); push({ role: "system", text: t(lang, "noSpeech") }); }
      else if (d.type === "turn") { setMic("idle"); onTurn(d as Turn); }
      else if (d.type === "error") setMic("idle");
    };
  }, [lang, onTurn]);

  // Resume after a browser refresh: same session, same pending transaction.
  useEffect(() => {
    const s = loadSession();
    if (!s) return;
    sessRef.current = s;
    setMode(s.mode as Mode);
    setCall("calling");
    setStartedAt(Date.now());
    fetch(`/api/sessions/${s.session_id}`, { headers: { Authorization: `Bearer ${s.token}` } })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((d) => {
        setSession(d.session);
        push({ role: "system", text: `↻ ${d.session.state} · ${d.session.pending ?? ""}` });
        connect(s);
      })
      .catch(() => { clearSession(); sessRef.current = null; setCall("idle"); });
    return () => { sessRef.current = null; ws.current?.close(); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  async function startCall() {
    setCall("calling");
    setMsgs([]);
    setStartedAt(Date.now());
    const res = await api("/api/sessions", { method: "POST", body: JSON.stringify({ mode, language: lang }) });
    const s = { session_id: res.session_id, token: res.token, mode, language: lang };
    saveSession(s);
    sessRef.current = s;
    connect(s);
    onTurn(res.greeting);
  }

  async function endCall() {
    await stopMic(false);
    stopPlayback();
    sessRef.current = null;
    ws.current?.close();
    clearSession();
    setCall("ended");
    setShowKeypad(false);
  }

  const live = () => transport.current === "http" || ws.current?.readyState === 1;

  async function startMic() {
    if (!live()) return;
    stopPlayback(); setSpeaking(false);
    try {
      const m = new MicCapture();
      micRef.current = m;
      chunks.current = [];
      silence.current = { heard: false, quietSince: 0, started: Date.now() };
      m.onChunk = (pcm, peak) => {
        if (transport.current === "http") chunks.current.push(pcm);
        else if (ws.current?.readyState === 1) ws.current.send(pcm);
        const s = silence.current, tnow = Date.now();
        if (peak > 0.06) { s.heard = true; s.quietSince = 0; } else if (s.heard && !s.quietSince) s.quietSince = tnow;
        // Auto end-of-utterance: 1.2 s of quiet after speech, or 15 s max.
        if ((s.heard && s.quietSince && tnow - s.quietSince > 1200) || tnow - s.started > 15000) stopMic(true);
      };
      if (transport.current === "ws") ws.current!.send(JSON.stringify({ type: "start", identify: true }));
      await m.start();
      setMic("listening");
      setMicError(false);
    } catch {
      setMicError(true);
      setMic("idle");
      ws.current?.send(JSON.stringify({ type: "stop" }));
    }
  }

  async function stopMic(send = true) {
    const m = micRef.current;
    if (!m) return;
    micRef.current = null;
    await m.stop();
    if (!send) return;
    setMic("processing");
    if (transport.current === "http") httpAudio(new Blob(chunks.current));
    else if (ws.current?.readyState === 1) ws.current.send(JSON.stringify({ type: "stop" }));
  }

  function key(k: string) {
    beep(k);
    if (transport.current === "http") httpTurn("keypad", { key: k });
    else if (ws.current?.readyState === 1) ws.current.send(JSON.stringify({ type: "keypad", key: k }));
  }
  function sendText(text: string, locale?: string) {
    if (!text.trim()) return;
    push({ role: "user", text, locale: locale || lang });
    setMic("processing");
    if (transport.current === "http") httpTurn("text", { text, locale });
    else ws.current?.send(JSON.stringify({ type: "text", text, locale }));
  }
  async function speakForMe(text: string, locale: string) {
    push({ role: "system", text: `🔊 ${t(lang, "speakForMe")}: “${text}”` });
    setMic("processing");
    if (transport.current === "ws") { ws.current?.send(JSON.stringify({ type: "speak_for_me", text, locale })); return; }
    // Synthesise the line, then send the audio through the same real Transcribe path as a microphone.
    const r = await fetch("/api/tts", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text, locale, format: "pcm16k" }) });
    if (!r.ok) { setMic("idle"); return; }
    setMic("listening");
    await httpAudio(await r.blob());
  }
  function changeLanguage(l: Locale) {
    setLang(l);
    if (call !== "connected") return;
    if (transport.current === "http") httpTurn("language", { locale: l });
    else ws.current?.send(JSON.stringify({ type: "language", locale: l }));
  }

  const elapsed = startedAt ? Math.max(0, Math.floor((now - startedAt) / 1000)) : 0;
  const pending = session.pending;
  const awaiting = session.awaiting;
  const keyLabels: Record<string, string> = pending
    ? { "1": t(lang, "confirm"), "2": t(lang, "reject"), "3": t(lang, "correctAmount"), "4": t(lang, "correctMember") }
    : { "1": t(lang, "k1"), "2": t(lang, "k2"), "3": t(lang, "k3"), "4": t(lang, "k4"), "5": t(lang, "k5"), "0": t(lang, "k0") };

  return (
    <main className="mx-auto grid max-w-7xl gap-6 px-4 py-6 lg:grid-cols-[minmax(0,440px)_1fr]">
      {/* ---------------- phone ---------------- */}
      <section aria-label="BolBahi call" className="relative mx-auto flex h-[min(860px,calc(100vh-110px))] w-full max-w-[440px] flex-col overflow-hidden rounded-[2.5rem] border border-white/10 bg-gradient-to-b from-[#141b33] to-[#0d1224] shadow-[0_30px_80px_-20px_rgba(0,0,0,.7)]">
        <div className="flex items-center justify-between px-6 pt-4 text-xs text-white/60">
          <span>{new Date(now).toLocaleTimeString(lang, { hour: "2-digit", minute: "2-digit" })}</span>
          <span className="flex items-center gap-1">{net === "up" ? <Wifi size={14} /> : <WifiOff size={14} className="text-rose-400" />}
            <span lang={lang}>{call === "connected" ? (net === "up" ? t(lang, "connected") : t(lang, "reconnecting")) : ""}</span></span>
        </div>

        {call === "idle" || call === "ended" ? (
          <div className="flex flex-1 flex-col items-center justify-between px-6 pb-8 pt-6 text-center">
            <div className="w-full">
              <div className="mx-auto mb-4 grid h-24 w-24 place-items-center rounded-full bg-gradient-to-br from-amber-300 to-orange-500 text-4xl font-black text-[#0b1020]">ब</div>
              <h1 className="text-2xl font-bold">BolBahi</h1>
              <p className="text-white/60">Durga Mahila Samooh · Sitapur</p>
              <div className="mt-6 grid grid-cols-3 gap-2" role="radiogroup" aria-label="mode">
                {(["meeting", "member", "demo"] as Mode[]).map((m) => (
                  <button key={m} role="radio" aria-checked={mode === m} onClick={() => setMode(m)}
                    className={`rounded-2xl px-2 py-3 text-sm font-semibold ${mode === m ? "bg-white text-[#0b1020]" : "bg-white/5 text-white/80 hover:bg-white/10"}`}>
                    <span lang={lang}>{t(lang, m === "meeting" ? "modeMeeting" : m === "member" ? "modeMember" : "modeDemo")}</span>
                  </button>
                ))}
              </div>
              <div className="mt-5 flex justify-center"><LanguagePicker value={lang} onChange={changeLanguage} /></div>
            </div>
            {!consent ? (
              <div className="rounded-3xl border border-amber-300/30 bg-amber-300/10 p-4 text-left">
                <div className="mb-1 flex items-center gap-2 font-semibold text-amber-200"><ShieldCheck size={18} /> <span lang={lang}>{t(lang, "consentTitle")}</span></div>
                <p lang={lang} className="text-sm text-white/80">{t(lang, "consentBody")}</p>
                <button onClick={() => { setConsent(true); localStorage.setItem("bolbahi.consent", "yes"); }}
                  className="mt-3 w-full rounded-2xl bg-amber-300 py-3 font-bold text-[#0b1020]"><span lang={lang}>{t(lang, "agree")}</span></button>
              </div>
            ) : (
              <div className="w-full">
                <button onClick={startCall} aria-label={t(lang, "call")}
                  className="relative mx-auto grid h-20 w-20 place-items-center rounded-full bg-emerald-500 text-white shadow-lg shadow-emerald-500/30 hover:bg-emerald-400">
                  <PhoneIcon size={34} />
                </button>
                <div lang={lang} className="mt-2 font-semibold">{t(lang, "call")}</div>
                <p lang={lang} className="mt-4 text-xs text-white/45">{t(lang, "disclosure")}</p>
              </div>
            )}
          </div>
        ) : (
          <>
            {/* call header */}
            <div className="flex items-center gap-3 border-b border-white/10 px-5 py-3">
              <div className="grid h-11 w-11 place-items-center rounded-full bg-gradient-to-br from-amber-300 to-orange-500 font-black text-[#0b1020]">ब</div>
              <div className="min-w-0 flex-1">
                <div className="font-semibold">BolBahi</div>
                <div className="text-xs text-white/60">{call === "calling" ? <span lang={lang}>{t(lang, "calling")}</span> :
                  `${String(Math.floor(elapsed / 60)).padStart(2, "0")}:${String(elapsed % 60).padStart(2, "0")}`}</div>
              </div>
              <div className="text-right text-xs">
                <div className="rounded-full bg-white/10 px-2.5 py-1 font-semibold" lang={session.language}>
                  🗣 {NATIVE[(session.language || lang) as Locale]}
                </div>
                {session.detected_language && <div className="mt-1 text-white/50"><span lang={lang}>{t(lang, "detected")}</span>: {ENGLISH[session.detected_language as Locale] || session.detected_language}</div>}
              </div>
            </div>
            {/* pipeline */}
            <ol className="flex gap-1 overflow-x-auto px-4 py-2 text-[10px] uppercase tracking-wide" aria-label={t(lang, "pipeline")}>
              {STEPS.map((s) => {
                const on = lastTurn?.trail?.includes(s);
                return <li key={s} className={`whitespace-nowrap rounded-full px-2 py-1 ${on ? (s === "COMMITTED" ? "bg-emerald-500/25 text-emerald-200" : "bg-amber-300/20 text-amber-100") : "bg-white/5 text-white/30"}`}>{s.replace("_", " ")}</li>;
              })}
            </ol>
            {/* transcript */}
            <div ref={scrollRef} className="scrollbar-thin flex-1 space-y-3 overflow-y-auto px-4 pb-3" aria-live="polite">
              {msgs.map((m) => <Bubble key={m.id} m={m} ui={lang} onKey={key} pending={!!pending} />)}
              {partial && <div className="ml-auto max-w-[85%] rounded-2xl rounded-br-sm bg-sky-500/20 px-3 py-2 text-sky-50 opacity-70">{partial}…</div>}
            </div>
            {/* subtitles */}
            <div className="min-h-[3.5rem] border-t border-white/10 bg-black/25 px-4 py-2 text-center" lang={lastTurn?.language}>
              <div className="text-[11px] uppercase tracking-wider text-white/40">
                {mic === "listening" ? <span lang={lang}>{t(lang, "listening")}</span> : mic === "processing" ? <span lang={lang}>{t(lang, "thinking")}</span> :
                  speaking ? <span className="inline-flex items-center gap-2 text-amber-200"><span className="eq"><span /><span /><span /><span /></span><span lang={lang}>{t(lang, "speaking")}</span></span> : null}
              </div>
              <div className="line-clamp-2 text-base font-medium">{lastTurn?.display}</div>
              {lastTurn && lastTurn.audio && !lastTurn.audio.available && <div lang={lang} className="text-xs text-rose-300">{t(lang, "ttsUnavailable")}</div>}
            </div>
            {/* keypad */}
            {showKeypad && (
              <div className="grid grid-cols-3 gap-2 bg-black/30 px-6 py-3">
                {["1", "2", "3", "4", "5", "6", "7", "8", "9", "*", "0", "#"].map((k) => (
                  <button key={k} onClick={() => key(k)} className="rounded-2xl bg-white/10 py-2 hover:bg-white/20 active:bg-white/30">
                    <div className="text-2xl font-semibold">{k}</div>
                    <div lang={lang} className="h-4 truncate px-1 text-[10px] text-white/60">{awaiting === "pin" ? "" : keyLabels[k] || ""}</div>
                  </button>
                ))}
              </div>
            )}
            {showType && (
              <form onSubmit={(e) => { e.preventDefault(); sendText(typed); setTyped(""); }} className="flex gap-2 px-4 pb-2">
                <input value={typed} onChange={(e) => setTyped(e.target.value)} lang={lang} className="min-w-0 flex-1 rounded-xl bg-white/10 px-3 py-2 outline-none" placeholder={t(lang, "typeInstead")} />
                <button className="rounded-xl bg-white/15 px-3 font-semibold"><span lang={lang}>{t(lang, "send")}</span></button>
              </form>
            )}
            {micError && <div lang={lang} className="px-4 pb-1 text-center text-xs text-rose-300">{t(lang, "micBlocked")}</div>}
            {/* controls */}
            <div className="flex items-center justify-around px-4 pb-6 pt-2">
              <Ctl label={t(lang, "speaker")} onClick={() => { setSpeakerOn(!speakerOn); stopPlayback(); setSpeaking(false); }}>{speakerOn ? <Volume2 /> : <VolumeX />}</Ctl>
              <Ctl label={t(lang, "keypad")} onClick={() => setShowKeypad(!showKeypad)} active={showKeypad}><Grid3x3 /></Ctl>
              <button onClick={() => (mic === "listening" ? stopMic(true) : startMic())} disabled={call !== "connected" || mic === "processing"}
                aria-label={mic === "listening" ? t(lang, "tapToSend") : t(lang, "tapToTalk")}
                className={`relative grid h-20 w-20 place-items-center rounded-full text-white disabled:opacity-40 ${mic === "listening" ? "pulse-ring bg-rose-500 text-rose-500" : "bg-amber-400 text-[#0b1020]"}`}>
                <span className="relative z-10 text-white">{mic === "listening" ? <MicOff size={32} /> : <Mic size={32} className="text-[#0b1020]" />}</span>
              </button>
              <Ctl label={t(lang, "typeInstead")} onClick={() => setShowType(!showType)} active={showType}><Keyboard /></Ctl>
              <Ctl label={t(lang, "endCall")} onClick={endCall} danger><PhoneOff /></Ctl>
            </div>
            <div lang={lang} className="-mt-4 pb-3 text-center text-[11px] text-white/50">{mic === "listening" ? t(lang, "tapToSend") : t(lang, "tapToTalk")}</div>
          </>
        )}
      </section>

      {/* ---------------- side panel ---------------- */}
      <aside className="space-y-4">
        <div className="rounded-3xl border border-white/10 bg-white/[.03] p-5">
          <h2 lang={lang} className="mb-1 text-lg font-bold">{t(lang, "demoScript")}</h2>
          <p lang={lang} className="mb-4 text-sm text-white/55">{t(lang, "disclosure")}</p>
          <div className="space-y-4">
            {SCENES.map((sc) => (
              <div key={sc.title}>
                <div className="mb-2 text-sm font-semibold text-amber-200">{sc.title} <span className="font-normal text-white/40">· {sc.mode}</span></div>
                <ul className="space-y-2">
                  {sc.lines.map((l, i) => (
                    <li key={i} className="flex items-start gap-2 rounded-2xl bg-white/5 p-3">
                      <div className="min-w-0 flex-1">
                        <div lang={l.locale} className="text-lg leading-snug">{l.text}</div>
                        <div className="text-xs text-white/45">{ENGLISH[l.locale]} · {l.note}</div>
                      </div>
                      <button disabled={call !== "connected"} onClick={() => speakForMe(l.text, l.locale)} title={t(lang, "speakForMe")}
                        className="flex shrink-0 items-center gap-1 rounded-full bg-white/10 px-3 py-1.5 text-xs hover:bg-white/20 disabled:opacity-30">
                        <Play size={14} /> <span lang={lang} className="hidden sm:inline">{t(lang, "speakForMe").split("(")[0]}</span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            ))}
          </div>
        </div>
        <div className="rounded-3xl border border-white/10 bg-white/[.03] p-5">
          <h2 lang={lang} className="mb-3 text-lg font-bold">{t(lang, "demoPins")}</h2>
          <div className="grid grid-cols-2 gap-2 text-sm sm:grid-cols-3">
            {pins.map((p) => (
              <div key={p.member_id} className="rounded-xl bg-white/5 px-3 py-2">
                <div className="font-semibold">{p.name_en} <span className="text-white/50">{p.name_hi}</span></div>
                <div className="text-white/60">PIN {p.pin} · <span lang={p.preferred_language}>{NATIVE[p.preferred_language as Locale]}</span></div>
              </div>
            ))}
          </div>
        </div>
      </aside>
    </main>
  );
}

function Ctl({ children, label, onClick, active, danger }: { children: React.ReactNode; label: string; onClick: () => void; active?: boolean; danger?: boolean }) {
  return (
    <button onClick={onClick} aria-label={label} aria-pressed={active}
      className={`grid h-14 w-14 place-items-center rounded-full ${danger ? "bg-rose-600 hover:bg-rose-500" : active ? "bg-white text-[#0b1020]" : "bg-white/10 hover:bg-white/20"}`}>
      {children}
    </button>
  );
}

function Bubble({ m, ui, onKey, pending }: { m: Msg; ui: Locale; onKey: (k: string) => void; pending: boolean }) {
  if (m.role === "user") {
    return (
      <div className="ml-auto max-w-[85%] rounded-2xl rounded-br-sm bg-sky-500/25 px-3 py-2 text-sky-50">
        <div lang={m.locale}>{m.text}</div>
        {m.detected && <div className="mt-1 text-[10px] text-sky-200/70">{t(ui, "detected")}: {ENGLISH[m.detected as Locale] || m.detected}{m.confidence != null ? ` · ${Math.round(m.confidence * 100)}%` : ""}</div>}
      </div>
    );
  }
  if (m.role === "system" && !m.turn) return <div className="text-center text-xs text-white/45">{m.text}</div>;
  const turn = m.turn!;
  return (
    <div className="max-w-[92%] space-y-2">
      {m.text && (
        <div className="rounded-2xl rounded-bl-sm bg-white/10 px-3 py-2">
          <div lang={turn.language} className="text-[15px]">{m.text}</div>
          <div className="mt-1 flex items-center gap-2 text-[10px] text-white/40">
            <span>{NATIVE[turn.language]}</span>
            {turn.audio?.available ? <span>🔊 {turn.audio.provider === "amazon-polly" ? `Polly · ${turn.audio.voice}` : `Indic TTS · ${turn.audio.voice?.split("/")[1]}`}</span> :
              turn.audio ? <span className="text-rose-300">🔇 {t(ui, "ttsUnavailable")}</span> : null}
            {turn.intent?.intent && <span className="rounded bg-white/10 px-1">{turn.intent.intent}</span>}
            {turn.intent?.provider && turn.intent.provider !== "bolbahi-lexicon" && <span>{turn.intent.provider}</span>}
          </div>
        </div>
      )}
      {turn.cards?.map((c, i) => <CardView key={i} c={c} ui={ui} onKey={onKey} pending={pending} />)}
    </div>
  );
}

function CardView({ c, ui, onKey, pending }: { c: Card; ui: Locale; onKey: (k: string) => void; pending: boolean }) {
  const box = "rounded-2xl border px-3 py-2 text-sm";
  if (c.type === "confirmation") {
    return (
      <div className={`${box} border-amber-300/40 bg-amber-300/10`}>
        <div lang={ui} className="mb-1 text-xs font-semibold uppercase tracking-wide text-amber-200">{t(ui, "awaitingConfirmation")} · {c.kind}</div>
        {c.entries && (
          <ul className="max-h-40 space-y-0.5 overflow-y-auto">
            {c.entries.map((e: any) => <li key={e.member_id} className="flex justify-between gap-3"><span>{e.name}</span><span className="font-semibold tabular-nums">{e.display}</span></li>)}
            {c.entries.length > 1 && <li className="flex justify-between border-t border-white/10 pt-1 font-bold"><span lang={ui}>{t(ui, "total")}</span><span>{fmtINR(c.total_paise)}</span></li>}
          </ul>
        )}
        {c.breakdown && (
          <dl className="grid grid-cols-2 gap-x-3">
            <dt>{c.name}</dt><dd className="text-right font-bold">{fmtINR(c.breakdown.amount_paise)}</dd>
            <dt lang={ui}>{t(ui, "interest")}</dt><dd className="text-right">{fmtINR(c.breakdown.interest_paise)}</dd>
            <dt lang={ui}>{t(ui, "principal")}</dt><dd className="text-right">{fmtINR(c.breakdown.principal_paise)}</dd>
            <dt lang={ui}>{t(ui, "remaining")}</dt><dd className="text-right">{fmtINR(c.breakdown.outstanding_after)}</dd>
          </dl>
        )}
        {c.kind === "LOAN_REQUEST" && <div>{c.name} · {fmtINR(c.amount_paise)} · {c.months}m · EMI ≈ {fmtINR(c.emi_paise)}</div>}
        {pending && (
          <div className="mt-2 grid grid-cols-2 gap-1.5 text-xs">
            <button onClick={() => onKey("1")} className="rounded-xl bg-emerald-500/80 py-1.5 font-semibold">1 · <span lang={ui}>{t(ui, "confirm")}</span></button>
            <button onClick={() => onKey("2")} className="rounded-xl bg-white/15 py-1.5">2 · <span lang={ui}>{t(ui, "reject")}</span></button>
            <button onClick={() => onKey("3")} className="rounded-xl bg-white/10 py-1.5">3 · <span lang={ui}>{t(ui, "correctAmount")}</span></button>
            <button onClick={() => onKey("4")} className="rounded-xl bg-white/10 py-1.5">4 · <span lang={ui}>{t(ui, "correctMember")}</span></button>
          </div>
        )}
      </div>
    );
  }
  if (c.type === "committed") {
    return (
      <div className={`${box} border-emerald-400/40 bg-emerald-400/10`}>
        <div lang={ui} className="text-xs font-semibold uppercase text-emerald-200">✓ {t(ui, "recorded")} · DynamoDB</div>
        {c.txns?.map((x: any) => (
          <div key={x.txn_id} className="flex justify-between gap-2 font-mono text-[11px] text-white/70">
            <span>{x.type} {x.member_id}</span><span>{fmtINR(x.amount_paise)}</span><span title={x.audit_hash}>#{x.audit_hash?.slice(0, 10)}</span>
          </div>
        ))}
        {c.reversed && <div className="text-[11px] text-white/50">↺ reversed {c.reversed.join(", ")}</div>}
      </div>
    );
  }
  if (c.type === "reconciliation") {
    const ok = c.status === "MATCHED";
    return (
      <div className={`${box} ${ok ? "border-emerald-400/40 bg-emerald-400/10" : "border-rose-400/40 bg-rose-400/10"}`}>
        <div lang={ui} className="text-xs font-semibold uppercase">{t(ui, "reconciliation")} · {c.status}</div>
        <dl className="grid grid-cols-2">
          <dt lang={ui}>{t(ui, "expected")}</dt><dd className="text-right">{fmtINR(c.expected_cash_paise)}</dd>
          <dt lang={ui}>{t(ui, "counted")}</dt><dd className="text-right">{fmtINR(c.actual_paise)}</dd>
          <dt lang={ui}>{t(ui, "difference")}</dt><dd className="text-right font-bold">{fmtINR(c.diff_paise)}</dd>
        </dl>
      </div>
    );
  }
  if (c.type === "balance") {
    return (
      <div className={`${box} border-sky-300/40 bg-sky-300/10`}>
        <div className="font-semibold">{c.name}</div>
        <div className="flex justify-between"><span lang={ui}>{t(ui, "savings")}</span><b>{fmtINR(c.savings_paise)}</b></div>
        <div className="flex justify-between"><span lang={ui}>{t(ui, "loans")}</span><b>{fmtINR(c.loan_outstanding_paise)}</b></div>
      </div>
    );
  }
  if (c.type === "sealed") {
    return <div className={`${box} border-emerald-400/40 bg-emerald-400/10`}>🔒 <span lang={ui}>{t(ui, "receipt")}</span> <b className="font-mono">{c.receipt}</b><div className="font-mono text-[10px] text-white/50">{c.seal_hash}</div></div>;
  }
  if (c.type === "loan") {
    return <div className={`${box} border-violet-300/40 bg-violet-300/10`}>{c.status} · {c.member_id} · {fmtINR(c.principal_paise)} · {c.months}m · EMI {fmtINR(c.emi_paise)}</div>;
  }
  if (c.type === "meeting") {
    return <div className={`${box} border-white/15 bg-white/5`}><span lang={ui}>{t(ui, "meeting")}</span> {c.meeting_id} · {c.present?.length} ✓ · {c.absent?.length} ✗</div>;
  }
  if (c.type === "language") {
    return <div className="text-center text-xs text-amber-200">🌐 {NATIVE[c.from as Locale]} → {NATIVE[c.to as Locale]}</div>;
  }
  if (c.type === "pin_progress") return <div className="text-center tracking-[0.5em]">{"●".repeat(c.digits)}{"○".repeat(4 - c.digits)}</div>;
  if (c.type === "keypad_amount") return <div className="text-center text-xl font-bold">₹{c.value}</div>;
  return null;
}

// DTMF-style feedback tone for keypad presses.
function beep(k: string) {
  try {
    const rows: Record<string, number> = { "1": 697, "2": 697, "3": 697, "4": 770, "5": 770, "6": 770, "7": 852, "8": 852, "9": 852, "*": 941, "0": 941, "#": 941 };
    const ctx = new AudioContext();
    const o = ctx.createOscillator(), g = ctx.createGain();
    o.frequency.value = rows[k] || 800; g.gain.value = 0.05;
    o.connect(g).connect(ctx.destination); o.start(); o.stop(ctx.currentTime + 0.12);
    o.onended = () => ctx.close();
  } catch { /* audio not available */ }
}
