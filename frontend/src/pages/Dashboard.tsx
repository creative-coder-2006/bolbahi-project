import { useEffect, useState } from "react";
import { AlertTriangle, CheckCircle2, Download, Link2, RefreshCw, RotateCcw, XCircle } from "lucide-react";
import { useLang } from "../App";
import { api, newSandbox, sandboxId } from "../lib/api";
import { br, ENGLISH, fmtINR, NATIVE, t, tb, type Locale } from "../lib/i18n";

type Tab = "overview" | "transactions" | "meetings" | "calls" | "audit";
const TX: Record<string, string> = { SAVING: "savings", REPAYMENT: "k3", LOAN_DISBURSAL: "loanList", OPENING_SAVING: "savings",
  OPENING_CASH: "cash", REVERSAL: "correctAmount" };

export default function Dashboard() {
  const { lang } = useLang();
  const [tab, setTab] = useState<Tab>("overview");
  const [d, setD] = useState<any>(null);
  const [audit, setAudit] = useState<any>(null);
  const [calls, setCalls] = useState<any[]>([]);
  const [busy, setBusy] = useState(false);
  const [gid, setGid] = useState(sandboxId());

  async function load() {
    setBusy(true);
    try {
      const [o, a, c] = await Promise.all([api(`/api/groups/${gid}/overview`), api(`/api/groups/${gid}/audit?limit=100`), api(`/api/calls?limit=25&group_id=${gid}`)]);
      setD(o); setAudit(a); setCalls(c.calls);
    } finally { setBusy(false); }
  }
  useEffect(() => { load(); const i = setInterval(load, 6000); return () => clearInterval(i); }, [gid]);
  if (!d) return <div className="p-10 text-center text-white/50">…</div>;

  const names: Record<string, any> = Object.fromEntries(d.members.map((m: any) => [m.member_id, m.names]));
  const nm = (id?: string) => (id && names[id] ? br(names[id][lang], names[id]["en-IN"]) : id || "—");
  const L = (l?: string) => (l && NATIVE[l as Locale] ? br(NATIVE[l as Locale], ENGLISH[l as Locale]) : l || "—");
  const pos = d.position;
  const open = d.meetings.find((m: any) => m.status === "OPEN");
  const tabs: [Tab, string][] = [["overview", "overview"], ["transactions", "transactions"], ["meetings", "meetings"], ["calls", "calls"], ["audit", "audit"]];

  return (
    <main className="mx-auto max-w-7xl space-y-5 px-4 py-6" lang={lang}>
      <div className="flex flex-wrap items-end gap-3">
        <div>
          <div className="text-xs uppercase tracking-widest text-white/40">{tb(lang, "activity")}</div>
          <h1 className="text-2xl font-bold">{br(d.group.names[lang], d.group.names["en-IN"])}</h1>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <span className="self-center rounded-full bg-white/5 px-3 py-1 font-mono text-xs text-white/60" title="Your private copy of the demo group. Other people testing never see or change it.">sandbox {gid}</span>
          <button onClick={() => { if (confirm("Start a fresh sandbox? Your current one stays in the database.")) setGid(newSandbox()); }}
            className="rounded-full bg-white/10 px-3 py-1.5 text-sm hover:bg-white/20">+ new sandbox</button>
          <button onClick={load} className="rounded-full bg-white/10 p-2 hover:bg-white/20" aria-label="refresh"><RefreshCw size={15} className={busy ? "animate-spin" : ""} /></button>
          <a href={`/api/groups/${gid}/export.csv`} className="flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1.5 text-sm hover:bg-white/20"><Download size={15} /> {tb(lang, "exportCsv")}</a>
          <button onClick={async () => { if (confirm(t(lang, "resetDemo") + "?")) { await api(`/api/demo/reset?group_id=${gid}`, { method: "POST" }); load(); } }}
            className="flex items-center gap-1.5 rounded-full bg-rose-500/20 px-3 py-1.5 text-sm text-rose-100 hover:bg-rose-500/30"><RotateCcw size={15} /> {tb(lang, "resetDemo")}</button>
        </div>
      </div>

      <nav className="flex flex-wrap gap-1 rounded-2xl bg-white/5 p-1" role="tablist">
        {tabs.map(([k, label]) => (
          <button key={k} role="tab" aria-selected={tab === k} onClick={() => setTab(k)}
            className={`rounded-xl px-4 py-2 text-sm font-semibold ${tab === k ? "bg-white text-[#0b1020]" : "text-white/70 hover:bg-white/10"}`}>
            {tb(lang, label)}{k === "calls" ? ` · ${calls.length}` : ""}
          </button>
        ))}
      </nav>

      {tab === "overview" && (
        <>
          <section className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Kpi label={tb(lang, "members")} value={String(pos.members)} />
            <Kpi label={tb(lang, "savings")} value={fmtINR(pos.savings_paise)} />
            <Kpi label={tb(lang, "loans")} value={fmtINR(pos.loans_outstanding_paise)} />
            <Kpi label={tb(lang, "cash")} value={fmtINR(pos.cash_on_hand_paise)} />
            <Kpi label={tb(lang, "meeting")} value={open ? tb(lang, "open") : tb(lang, "closed")} accent={open ? "text-emerald-300" : ""} />
          </section>
          <div className="grid gap-5 lg:grid-cols-3">
            <Panel title={tb(lang, "members")} className="lg:col-span-2">
              <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
                {d.members.map((m: any) => (
                  <div key={m.member_id} className="rounded-2xl bg-white/5 p-3">
                    <div className="flex items-baseline justify-between"><span className="font-semibold">{nm(m.member_id)}</span><span className="text-xs text-white/40">{m.member_id}</span></div>
                    <div className="text-xs text-white/55">{tb(lang, "preferred")}: {L(m.preferred_language)}</div>
                    <div className="mt-1 flex justify-between text-sm"><span>{tb(lang, "savings")}</span><b>{fmtINR(m.savings_paise)}</b></div>
                    <div className="flex justify-between text-sm"><span>{tb(lang, "loans")}</span><b className={m.loan_outstanding_paise ? "text-amber-200" : "text-white/40"}>{fmtINR(m.loan_outstanding_paise)}</b></div>
                  </div>
                ))}
              </div>
            </Panel>
            <div className="space-y-5">
              <Panel title={tb(lang, "exceptions")}>
                {d.exceptions.length === 0 && d.incomplete_meetings.length === 0 ? <p className="text-sm text-white/50">{tb(lang, "none")}</p> :
                  <ul className="space-y-1 text-sm">
                    {d.exceptions.map((e: any) => <li key={e.meeting_id} className="flex gap-2 text-rose-200"><AlertTriangle size={16} /> {e.meeting_id}: {e.status} {fmtINR(e.diff_paise)}</li>)}
                    {d.incomplete_meetings.map((m: string) => <li key={m} className="flex gap-2 text-amber-200"><AlertTriangle size={16} /> {m}: {tb(lang, "open")}</li>)}
                  </ul>}
              </Panel>
              <Panel title={tb(lang, "pending")}>
                {d.pending_approvals.length === 0 ? <p className="text-sm text-white/50">{tb(lang, "none")}</p> :
                  d.pending_approvals.map((l: any) => <div key={l.loan_id} className="text-sm">{nm(l.member_id)} · {fmtINR(l.principal_paise)} · {l.months}m</div>)}
              </Panel>
              <Panel title={tb(lang, "languageMix")}>
                {Object.entries(d.language_mix as Record<string, number>).length === 0 ? <p className="text-sm text-white/50">{tb(lang, "none")}</p> :
                  Object.entries(d.language_mix as Record<string, number>).sort((a, b) => b[1] - a[1]).map(([l, n]) => (
                    <div key={l} className="mb-1.5"><div className="flex justify-between text-xs"><span>{L(l)}</span><span>{n}</span></div>
                      <div className="h-2 rounded-full bg-white/5"><div className="h-2 rounded-full bg-amber-300" style={{ width: `${Math.min(100, n * 10)}%` }} /></div></div>
                  ))}
              </Panel>
            </div>
          </div>
        </>
      )}

      {tab === "transactions" && (
        <Panel title={tb(lang, "transactions")}>
          <Table head={[tb(lang, "time"), tb(lang, "type"), tb(lang, "member"), tb(lang, "amount"), tb(lang, "language"), "hash"]}>
            {d.transactions.map((x: any) => (
              <tr key={x.txn_id} className={`border-t border-white/5 ${x.type === "REVERSAL" ? "text-rose-200" : ""}`}>
                <td className="py-1.5 pr-3 whitespace-nowrap text-white/60">{new Date(x.created_at).toLocaleString(lang, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
                <td className="pr-3"><span className="font-mono text-xs">{x.type}</span>{TX[x.type] && <div className="text-[11px] text-white/50">{tb(lang, TX[x.type])}</div>}</td>
                <td className="pr-3">{nm(x.member_id)}</td>
                <td className="pr-3 text-right tabular-nums">{fmtINR(x.amount_paise)}{x.interest_paise ? <div className="text-[10px] text-white/50">{tb(lang, "interest")} {fmtINR(x.interest_paise)}</div> : null}</td>
                <td className="pr-3 text-xs">{x.source_language && x.source_language !== "und" ? L(x.source_language) : "—"}</td>
                <td className="font-mono text-[10px] text-white/40" title={x.audit_hash}>{x.audit_hash?.slice(0, 10)}</td>
              </tr>
            ))}
          </Table>
        </Panel>
      )}

      {tab === "meetings" && (
        <div className="grid gap-5 lg:grid-cols-2">
          <Panel title={tb(lang, "meetings")}>
            {d.meetings.map((m: any) => (
              <div key={m.meeting_id} className="border-t border-white/5 py-2 text-sm first:border-0">
                <div className="flex justify-between"><span className="font-mono text-xs">{m.meeting_id}</span><Status s={m.reconciliation} lang={lang} /></div>
                <div className="text-xs text-white/55">{m.status === "OPEN" ? tb(lang, "open") : `${tb(lang, "receipt")} ${m.receipt}`} · {m.present?.length} ✓ · {(m.absent || []).map((x: string) => nm(x)).join(", ") || "—"} ✗</div>
                {(m.cash_counts || []).map((cc: any, i: number) => (
                  <div key={i} className="text-xs text-white/60">{tb(lang, "counted")} {fmtINR(cc.actual_paise)} · {tb(lang, "expected")} {fmtINR(cc.expected_paise)} · {tb(lang, "difference")} {fmtINR(cc.diff_paise)}</div>
                ))}
              </div>
            ))}
          </Panel>
          <Panel title={tb(lang, "loanList")}>
            {d.loans.map((l: any) => (
              <div key={l.loan_id} className="flex justify-between border-t border-white/5 py-2 text-sm first:border-0">
                <span>{nm(l.member_id)}<div className="text-xs text-white/50">{l.purpose} · {l.months}m · {l.monthly_rate_bps / 100}%/m</div></span>
                <span className="text-right">{fmtINR(l.principal_paise)}<div className="text-xs text-white/50">{l.status}</div></span>
              </div>
            ))}
          </Panel>
        </div>
      )}

      {tab === "calls" && (
        <div className="space-y-4">
          {calls.length === 0 && <p className="text-white/50">{tb(lang, "none")}</p>}
          {calls.map((c) => (
            <Panel key={c.session_id} title={`${c.role === "member" || c.mode === "member" ? tb(lang, "role_member") : tb(lang, "role_bookkeeper")} · ${new Date(c.created_at).toLocaleString(lang, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}`}
              right={<span className="text-xs text-white/50">{L(c.language)} · {c.member_id ? nm(c.member_id) : ""} · {c.turns || 0} turns</span>}>
              <div className="space-y-2">
                {(c.turn_log || []).map((x: any, i: number) => (
                  <div key={i} className="grid gap-2 rounded-xl bg-white/5 p-3 text-sm md:grid-cols-2">
                    <div>
                      <div className="text-[10px] uppercase text-white/40">{x.channel === "keypad" ? tb(lang, "keypadPress") : tb(lang, "heard")} · {new Date(x.timestamp).toLocaleTimeString(lang)}</div>
                      <div lang={x.detected_locale || undefined}>{x.original_text}</div>
                      {x.translation_en && <div className="text-white/55">({x.translation_en})</div>}
                      <div className="mt-0.5 flex flex-wrap gap-x-3 text-[11px] text-white/50">
                        {x.detected_locale && <span>{L(x.detected_locale)}</span>}
                        {x.confidence != null && <span>{tb(lang, "confidence")}: {Math.round(Number(x.confidence) * 100)}%</span>}
                        {x.intent && <span className="font-mono">{x.intent}</span>}
                      </div>
                      {x.understood_en && <div className="mt-1 text-xs text-emerald-200">✓ {tb(lang, "understood")}: {x.understood_en}</div>}
                    </div>
                    <div className="border-l border-white/10 pl-3">
                      <div className="text-[10px] uppercase text-white/40">BolBahi · {x.state}</div>
                      <div>{x.reply}</div>
                      {x.reply_en && <div className="text-white/55">({x.reply_en})</div>}
                    </div>
                  </div>
                ))}
              </div>
            </Panel>
          ))}
        </div>
      )}

      {tab === "audit" && (
        <Panel title={tb(lang, "audit")} right={<button onClick={async () => setAudit({ ...audit, verification: await api(`/api/groups/${gid}/audit/verify`) })}
          className="flex items-center gap-1.5 rounded-full bg-white/10 px-3 py-1.5 text-sm hover:bg-white/20"><Link2 size={15} /> {tb(lang, "verify")}</button>}>
          {audit?.verification && (
            <div className={`mb-3 flex items-center gap-2 rounded-xl px-3 py-2 text-sm ${audit.verification.valid ? "bg-emerald-500/15 text-emerald-200" : "bg-rose-500/15 text-rose-200"}`}>
              {audit.verification.valid ? <CheckCircle2 size={18} /> : <XCircle size={18} />}
              {audit.verification.valid ? tb(lang, "chainValid") : tb(lang, "chainBroken")} · {audit.verification.events} events
            </div>
          )}
          <Table head={["#", "event", tb(lang, "language"), "actor", "prev → hash"]}>
            {audit?.events.map((e: any) => (
              <tr key={e.seq} className="border-t border-white/5 text-xs">
                <td className="py-1 pr-2">{e.seq}</td><td className="pr-2 font-mono">{e.event_type}</td><td className="pr-2">{L(e.language)}</td><td className="pr-2">{e.actor_id}</td>
                <td className="font-mono text-[10px] text-white/50">{e.previous_hash.slice(0, 8)} → {e.event_hash.slice(0, 8)}</td>
              </tr>
            ))}
          </Table>
        </Panel>
      )}
    </main>
  );
}

function Kpi({ label, value, accent = "" }: { label: string; value: string; accent?: string }) {
  return <div className="rounded-3xl border border-white/10 bg-white/[.03] p-4"><div className="text-xs text-white/50">{label}</div><div className={`mt-1 text-2xl font-bold tabular-nums ${accent}`}>{value}</div></div>;
}
function Panel({ title, children, className = "", right }: { title: string; children: React.ReactNode; className?: string; right?: React.ReactNode }) {
  return <section className={`rounded-3xl border border-white/10 bg-white/[.03] p-5 ${className}`}><div className="mb-3 flex items-center gap-2"><h2 className="text-lg font-bold">{title}</h2><div className="ml-auto">{right}</div></div>{children}</section>;
}
function Table({ head, children }: { head: string[]; children: React.ReactNode }) {
  return <div className="scrollbar-thin max-h-[560px] overflow-auto"><table className="w-full text-sm"><thead className="sticky top-0 bg-[#121830] text-left text-xs uppercase text-white/50"><tr>{head.map((h) => <th key={h} className="py-2 pr-3">{h}</th>)}</tr></thead><tbody>{children}</tbody></table></div>;
}
function Status({ s, lang }: { s: string; lang: Locale }) {
  const m: Record<string, [string, string]> = { MATCHED: ["bg-emerald-500/20 text-emerald-200", tb(lang, "matched")], RECOUNT_REQUESTED: ["bg-amber-400/20 text-amber-100", tb(lang, "recount")],
    EXCEPTION: ["bg-rose-500/20 text-rose-200", tb(lang, "exceptions")], PENDING: ["bg-white/10 text-white/60", "…"] };
  const [cls, label] = m[s] || m.PENDING;
  return <span className={`rounded-full px-2 py-0.5 text-xs ${cls}`}>{label}</span>;
}
