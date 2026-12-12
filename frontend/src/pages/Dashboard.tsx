import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Download, Link2, RefreshCw, RotateCcw, XCircle } from "lucide-react";
import { useLang } from "../App";
import { api } from "../lib/api";
import { ENGLISH, fmtINR, NATIVE, t, type Locale } from "../lib/i18n";

export default function Dashboard() {
  const { lang } = useLang();
  const [d, setD] = useState<any>(null);
  const [audit, setAudit] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const gid = "durga-sitapur";

  async function load() {
    setBusy(true);
    try {
      const [o, a] = await Promise.all([api(`/api/groups/${gid}/overview`), api(`/api/groups/${gid}/audit?limit=60`)]);
      setD(o); setAudit(a);
    } finally { setBusy(false); }
  }
  useEffect(() => { load(); const i = setInterval(load, 8000); return () => clearInterval(i); }, []);
  async function verify() { setAudit({ ...audit, verification: await api(`/api/groups/${gid}/audit/verify`) }); }
  async function reset() {
    if (!confirm(t(lang, "resetDemo") + "?")) return;
    await api("/api/demo/reset", { method: "POST" }); load();
  }
  if (!d) return <div className="p-10 text-center text-white/50">…</div>;

  const names: Record<string, any> = Object.fromEntries(d.members.map((m: any) => [m.member_id, m.names]));
  const nm = (id?: string) => (id && names[id] ? names[id][lang] : id || "—");
  const pos = d.position;
  const openMeeting = d.meetings.find((m: any) => m.status === "OPEN");
  const mix = Object.entries(d.language_mix as Record<string, number>).sort((a, b) => b[1] - a[1]);
  const mixMax = Math.max(1, ...mix.map((x) => x[1]));

  return (
    <main className="mx-auto max-w-7xl space-y-6 px-4 py-6" lang={lang}>
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <h1 className="text-2xl font-bold">{d.group.names[lang]}</h1>
          <p className="text-sm text-white/50">{t(lang, "preferred")}: {NATIVE[d.group.default_language as Locale]} · {d.group.enabled_languages.map((l: Locale) => NATIVE[l]).join(" · ")}</p>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <button onClick={load} className="flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1.5 text-sm hover:bg-white/20"><RefreshCw size={15} className={busy ? "animate-spin" : ""} /></button>
          <a href={`/api/groups/${gid}/export.csv`} className="flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1.5 text-sm hover:bg-white/20"><Download size={15} /> {t(lang, "exportCsv")}</a>
          <button onClick={reset} className="flex items-center gap-1.5 rounded-full bg-rose-500/20 px-3 py-1.5 text-sm text-rose-100 hover:bg-rose-500/30"><RotateCcw size={15} /> {t(lang, "resetDemo")}</button>
        </div>
      </div>

      <section className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Kpi label={t(lang, "members")} value={String(pos.members)} />
        <Kpi label={t(lang, "savings")} value={fmtINR(pos.savings_paise)} />
        <Kpi label={t(lang, "loans")} value={fmtINR(pos.loans_outstanding_paise)} />
        <Kpi label={t(lang, "cash")} value={fmtINR(pos.cash_on_hand_paise)} />
        <Kpi label={t(lang, "meeting")} value={openMeeting ? t(lang, "open") : t(lang, "closed")} accent={openMeeting ? "text-emerald-300" : ""} />
      </section>

      <div className="grid gap-6 lg:grid-cols-3">
        <Panel title={t(lang, "transactions")} className="lg:col-span-2">
          <div className="scrollbar-thin max-h-[420px] overflow-auto">
            <table className="w-full text-sm">
              <thead className="sticky top-0 bg-[#121830] text-left text-xs uppercase text-white/50">
                <tr><th className="py-2 pr-2">{t(lang, "time")}</th><th>{t(lang, "type")}</th><th>{t(lang, "member")}</th><th className="text-right">{t(lang, "amount")}</th><th className="pl-3">{t(lang, "language")}</th><th>hash</th></tr>
              </thead>
              <tbody>
                {d.transactions.map((x: any) => (
                  <tr key={x.txn_id} className={`border-t border-white/5 ${x.type === "REVERSAL" ? "text-rose-200" : ""}`}>
                    <td className="py-1.5 pr-2 whitespace-nowrap text-white/60">{new Date(x.created_at).toLocaleString(lang, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
                    <td className="font-mono text-xs">{x.type}{x.reverses ? " ↺" : ""}</td>
                    <td>{nm(x.member_id)}</td>
                    <td className="text-right tabular-nums">{fmtINR(x.amount_paise)}{x.interest_paise ? <div className="text-[10px] text-white/50">{t(lang, "interest")} {fmtINR(x.interest_paise)}</div> : null}</td>
                    <td className="pl-3">{x.source_language && x.source_language !== "und" ? <span className="rounded-full bg-white/10 px-2 py-0.5 text-xs" lang={x.source_language}>{NATIVE[x.source_language as Locale] || x.source_language}</span> : "—"}</td>
                    <td className="font-mono text-[10px] text-white/40" title={x.audit_hash}>{x.audit_hash?.slice(0, 8)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Panel>

        <div className="space-y-6">
          <Panel title={t(lang, "reconciliation")}>
            {d.meetings.slice(0, 4).map((m: any) => (
              <div key={m.meeting_id} className="flex items-center justify-between border-t border-white/5 py-1.5 text-sm first:border-0">
                <div><div className="font-mono text-xs">{m.meeting_id}</div><div className="text-xs text-white/50">{m.status === "OPEN" ? t(lang, "open") : `${t(lang, "receipt")} ${m.receipt}`}</div></div>
                <Status s={m.reconciliation} lang={lang} diff={m.reconciliation_diff_paise} />
              </div>
            ))}
          </Panel>
          <Panel title={t(lang, "exceptions")}>
            {d.exceptions.length === 0 && d.incomplete_meetings.length === 0 ? <p className="text-sm text-white/50">{t(lang, "none")}</p> :
              <ul className="space-y-1 text-sm">
                {d.exceptions.map((e: any) => <li key={e.meeting_id} className="flex gap-2 text-rose-200"><AlertTriangle size={16} /> {e.meeting_id}: {e.status} {fmtINR(e.diff_paise)}</li>)}
                {d.incomplete_meetings.map((m: string) => <li key={m} className="flex gap-2 text-amber-200"><AlertTriangle size={16} /> {m}: {t(lang, "open")}</li>)}
              </ul>}
          </Panel>
          <Panel title={t(lang, "pending")}>
            {d.pending_approvals.length === 0 ? <p className="text-sm text-white/50">{t(lang, "none")}</p> :
              d.pending_approvals.map((l: any) => <div key={l.loan_id} className="text-sm">{nm(l.member_id)} · {fmtINR(l.principal_paise)} · {l.months}m</div>)}
          </Panel>
          <Panel title={t(lang, "languageMix")}>
            {mix.length === 0 ? <p className="text-sm text-white/50">{t(lang, "none")}</p> : mix.map(([l, n]) => (
              <div key={l} className="mb-1.5">
                <div className="flex justify-between text-xs"><span lang={l}>{NATIVE[l as Locale] || l} <span className="text-white/40">{ENGLISH[l as Locale]}</span></span><span>{n}</span></div>
                <div className="h-2 rounded-full bg-white/5"><div className="h-2 rounded-full bg-amber-300" style={{ width: `${(n / mixMax) * 100}%` }} /></div>
              </div>
            ))}
          </Panel>
        </div>
      </div>

      <Panel title={t(lang, "members")}>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          {d.members.map((m: any) => (
            <div key={m.member_id} className="rounded-2xl bg-white/5 p-3">
              <div className="flex items-baseline justify-between"><span className="text-lg font-semibold">{m.names[lang]}</span><span className="text-xs text-white/40">{m.member_id}</span></div>
              <div className="text-xs text-white/55">{t(lang, "preferred")}: <span lang={m.preferred_language}>{NATIVE[m.preferred_language as Locale]}</span></div>
              <div className="mt-1 flex justify-between text-sm"><span>{t(lang, "savings")}</span><b>{fmtINR(m.savings_paise)}</b></div>
              <div className="flex justify-between text-sm"><span>{t(lang, "loans")}</span><b className={m.loan_outstanding_paise ? "text-amber-200" : "text-white/40"}>{fmtINR(m.loan_outstanding_paise)}</b></div>
            </div>
          ))}
        </div>
      </Panel>

      <Panel title={t(lang, "audit")} right={
        <button onClick={verify} className="flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1.5 text-sm hover:bg-white/20"><Link2 size={15} /> {t(lang, "verify")}</button>}>
        {audit?.verification && (
          <div className={`mb-3 flex items-center gap-2 rounded-xl px-3 py-2 text-sm ${audit.verification.valid ? "bg-emerald-500/15 text-emerald-200" : "bg-rose-500/15 text-rose-200"}`}>
            {audit.verification.valid ? <CheckCircle2 size={18} /> : <XCircle size={18} />}
            {audit.verification.valid ? t(lang, "chainValid") : t(lang, "chainBroken")} · {audit.verification.events} events
            {audit.verification.head && <span className="font-mono text-[10px] opacity-70">head {audit.verification.head.slice(0, 16)}…</span>}
          </div>
        )}
        <div className="scrollbar-thin max-h-[360px] overflow-auto">
          <table className="w-full text-xs">
            <thead className="sticky top-0 bg-[#121830] text-left uppercase text-white/50"><tr><th className="py-1.5">#</th><th>event</th><th>{t(lang, "language")}</th><th>actor</th><th>prev → hash</th></tr></thead>
            <tbody>
              {audit?.events.map((e: any) => (
                <tr key={e.seq} className="border-t border-white/5">
                  <td className="py-1">{e.seq}</td><td className="font-mono">{e.event_type}</td>
                  <td lang={e.language}>{NATIVE[e.language as Locale] || e.language}</td><td>{e.actor_id}</td>
                  <td className="font-mono text-[10px] text-white/50">{e.previous_hash.slice(0, 8)} → {e.event_hash.slice(0, 8)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Panel>
    </main>
  );
}

function Kpi({ label, value, accent = "" }: { label: string; value: string; accent?: string }) {
  return <div className="rounded-3xl border border-white/10 bg-white/[.03] p-4"><div className="text-xs text-white/50">{label}</div><div className={`mt-1 text-2xl font-bold tabular-nums ${accent}`}>{value}</div></div>;
}
function Panel({ title, children, className = "", right }: { title: string; children: React.ReactNode; className?: string; right?: React.ReactNode }) {
  return (
    <section className={`rounded-3xl border border-white/10 bg-white/[.03] p-5 ${className}`}>
      <div className="mb-3 flex items-center"><h2 className="text-lg font-bold">{title}</h2><div className="ml-auto">{right}</div></div>
      {children}
    </section>
  );
}
function Status({ s, lang, diff }: { s: string; lang: Locale; diff?: number }) {
  const map: Record<string, [string, string]> = { MATCHED: ["bg-emerald-500/20 text-emerald-200", t(lang, "matched")],
    RECOUNT_REQUESTED: ["bg-amber-400/20 text-amber-100", t(lang, "recount")], EXCEPTION: ["bg-rose-500/20 text-rose-200", t(lang, "exceptions")],
    PENDING: ["bg-white/10 text-white/60", "…"] };
  const [cls, label] = map[s] || map.PENDING;
  return <span className={`rounded-full px-2 py-0.5 text-xs ${cls}`}>{label}{diff ? ` ${fmtINR(diff)}` : ""}</span>;
}
