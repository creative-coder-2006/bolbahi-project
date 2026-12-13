import { createContext, useContext, useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { Globe2 } from "lucide-react";
import { ENGLISH, LOCALES, NATIVE, t, type Locale } from "./lib/i18n";

// locked = a call is live: the call language was chosen before dialling and cannot change mid-call.
type Ctx = { lang: Locale; setLang: (l: Locale) => void; locked: boolean; setLocked: (b: boolean) => void };
const LangCtx = createContext<Ctx>({ lang: "hi-IN", setLang: () => {}, locked: false, setLocked: () => {} });
export const useLang = () => useContext(LangCtx);

export function LanguagePicker({ value, onChange, compact = false, disabled = false }: { value: Locale; onChange: (l: Locale) => void; compact?: boolean; disabled?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button onClick={() => setOpen(!open)} aria-haspopup="listbox" aria-expanded={open} disabled={disabled}
        title={disabled ? "Language is fixed for the call. Cut the call to change it." : undefined}
        className={`flex items-center gap-2 rounded-full border border-slate-300 bg-white hover:bg-slate-100 ${compact ? "px-3 py-1.5 text-sm" : "px-4 py-2"}`}>
        <Globe2 size={compact ? 16 : 18} aria-hidden />
        <span lang={value} className="font-semibold">{NATIVE[value]}</span>
        <span className="text-xs text-slate-500">{ENGLISH[value]}</span>
      </button>
      {open && !disabled && (
        <ul role="listbox" className="absolute right-0 z-50 mt-2 grid w-[min(92vw,420px)] grid-cols-2 gap-1 rounded-2xl border border-slate-200 bg-white p-2 shadow-2xl">
          {LOCALES.map((l) => (
            <li key={l}>
              <button role="option" aria-selected={l === value} onClick={() => { onChange(l); setOpen(false); }}
                className={`w-full rounded-xl px-3 py-2.5 text-left hover:bg-slate-100 ${l === value ? "bg-amber-50 ring-1 ring-amber-400" : ""}`}>
                <div lang={l} className="text-lg font-semibold leading-tight">{NATIVE[l]}</div>
                <div className="text-xs text-slate-500">{ENGLISH[l]} · {l}</div>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

export default function App() {
  const [lang, setLangState] = useState<Locale>(() => (localStorage.getItem("bolbahi.lang") as Locale) || "hi-IN");
  const setLang = (l: Locale) => { setLangState(l); localStorage.setItem("bolbahi.lang", l); };
  const [locked, setLocked] = useState(false);
  useEffect(() => { document.documentElement.lang = lang.split("-")[0]; }, [lang]);
  const nav = ({ isActive }: { isActive: boolean }) =>
    `rounded-full px-3 py-1.5 text-sm font-medium ${isActive ? "bg-slate-900 text-white" : "text-slate-700 hover:text-slate-900 hover:bg-slate-100"}`;
  return (
    <LangCtx.Provider value={{ lang, setLang, locked, setLocked }}>
      <div className="min-h-screen bg-[#f5f7fb] text-slate-900">
        <header className="sticky top-0 z-40 border-b border-slate-200 bg-white/85 backdrop-blur">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-3 px-4 py-3">
            <div className="flex items-center gap-2.5">
              <div className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-amber-300 to-orange-500 text-lg font-black text-[#0b1020]" aria-hidden>ब</div>
              <div>
                <div className="text-lg font-extrabold leading-none tracking-tight">BolBahi <span className="font-normal text-slate-600">बोलबही</span></div>
                <div lang={lang} className="hidden text-xs text-slate-500 sm:block">{t(lang, "tagline")}</div>
              </div>
            </div>
            <nav className="ml-auto flex items-center gap-1" aria-label="Main">
              <NavLink to="/" end className={nav}><span lang={lang}>{t(lang, "navPhone")}</span></NavLink>
              <NavLink to="/dashboard" className={nav}><span lang={lang}>{t(lang, "activity")}</span></NavLink>
              <NavLink to="/languages" className={nav}><span lang={lang}>{t(lang, "navLanguages")}</span></NavLink>
            </nav>
            <LanguagePicker value={lang} onChange={setLang} compact disabled={locked} />
          </div>
        </header>
        <Outlet />
      </div>
    </LangCtx.Provider>
  );
}
