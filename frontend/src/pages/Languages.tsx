import { useEffect, useState } from "react";
import { useLang } from "../App";
import { api } from "../lib/api";
import { t } from "../lib/i18n";

const badge = (ok: boolean | null | undefined, yes: string, no = "—") =>
  <span className={`rounded-full px-2 py-0.5 text-xs ${ok ? "bg-emerald-100 text-emerald-700" : ok === false ? "bg-rose-100 text-rose-700" : "bg-slate-100 text-slate-500"}`}>{ok ? yes : no}</span>;

export default function Languages() {
  const { lang } = useLang();
  const [d, setD] = useState<any>(null);
  useEffect(() => { api("/api/languages").then(setD); }, []);
  if (!d) return <div className="p-10 text-center text-slate-500">…</div>;
  return (
    <main className="mx-auto max-w-7xl px-4 py-6">
      <h1 lang={lang} className="text-2xl font-bold">{t(lang, "navLanguages")}</h1>
      <p lang={lang} className="mb-4 text-slate-600">{t(lang, "langCapability")}</p>
      <div className="overflow-x-auto rounded-3xl border border-slate-200">
        <table className="w-full min-w-[980px] text-sm">
          <thead className="bg-white text-left text-xs uppercase text-slate-500">
            <tr><th className="p-3">Language</th><th>Tier</th><th>ASR (streaming)</th><th>Understanding</th><th>Speech output</th><th>Unit tests (10/lang)</th><th>Spoken E2E</th><th>Status</th></tr>
          </thead>
          <tbody>
            {d.languages.map((l: any) => {
              const tests = l.tests || {};
              const status = tests.status || "untested";
              return (
                <tr key={l.locale} className="border-t border-slate-100 align-top">
                  <td className="p-3"><div lang={l.locale} className="text-lg font-semibold">{l.nativeName}</div><div className="text-xs text-slate-500">{l.englishName} · {l.locale} · {l.script}</div></td>
                  <td className="pt-3 text-xs">{l.tier}</td>
                  <td className="pt-3 text-xs">Amazon Transcribe<br /><span className="font-mono">{l.asr.code}</span>{l.asr.numberTranscription ? " · numerals" : " · words"}</td>
                  <td className="pt-3 text-xs">Lexicon parser<br /><span className="text-slate-500">{l.nlu.keywords} terms · open-model fallback (self-hosted)</span></td>
                  <td className="pt-3 text-xs">{l.tts.provider === "amazon-polly" ? <>Amazon Polly<br /><span className="font-mono">{l.tts.voice} ({l.tts.engine})</span></> : <>Self-hosted MMS-TTS<br /><span className="font-mono">{l.tts.model}</span></>}</td>
                  <td className="pt-3">{badge(tests.unit_passed === tests.unit_total && tests.unit_total > 0, `${tests.unit_passed}/${tests.unit_total}`, tests.unit_total ? `${tests.unit_passed}/${tests.unit_total}` : "—")}</td>
                  <td className="pt-3 text-xs">{badge(tests.spoken_e2e, "pass", tests.spoken_e2e === false ? "fail" : "—")}{tests.heard && <div className="mt-1 max-w-[220px] text-slate-500" lang={l.locale}>“{tests.heard}”</div>}</td>
                  <td className="pt-3">{badge(status === "fully tested" ? true : status === "partially tested" ? null : false, status, status)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {d.generated && <p className="mt-3 text-xs text-slate-500">{d.generated.note} · {d.generated.at}</p>}
    </main>
  );
}
