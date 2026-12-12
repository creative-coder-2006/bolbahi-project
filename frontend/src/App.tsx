import { createContext, useContext, useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { Globe2 } from "lucide-react";
import { ENGLISH, LOCALES, NATIVE, t, type Locale } from "./lib/i18n";

type Ctx = { lang: Locale; setLang: (l: Locale) => void };
const LangCtx = createContext<Ctx>({ lang: "hi-IN", setLang: () => {} });
export const useLang = () => useContext(LangCtx);

export function LanguagePicker({ value, onChange, compact = false }: { value: Locale; onChange: (l: Locale) => void; compact?: boolean }) {
  const [open, setOpen] = useState(false);
  return (
    <div className="relative">
      <button onClick={() => setOpen(!open)} aria-haspopup="listbox" aria-expanded={open}
        className={`flex items-center gap-2 rounded-full border border-white/15 bg-white/5 hover:bg-white/10 ${compact ? "px-3 py-1.5 text-sm" : "px-4 py-2"}`}>
        <Globe2 size={compact ? 16 : 18} aria-hidden />
        <span lang={value} className="font-semibold">{NATIVE[value]}</span>
        <span className="text-xs text-white/50">{ENGLISH[value]}</span>
      </button>
      {open && (
        <ul role="listbox" className="absolute right-0 z-50 mt-2 grid w-[min(92vw,420px)] grid-cols-2 gap-1 rounded-2xl border border-white/10 bg-[#141a2e] p-2 shadow-2xl">
          {LOCALES.map((l) => (
            <li key={l}>
              <button role="option" aria-selected={l === value} onClick={() => { onChange(l); setOpen(false); }}
                className={`w-full rounded-xl px-3 py-2.5 text-left hover:bg-white/10 ${l === value ? "bg-amber-400/15 ring-1 ring-amber-300/50" : ""}`}>
                <div lang={l} className="text-lg font-semibold leading-tight">{NATIVE[l]}</div>
                <div className="text-xs text-white/50">{ENGLISH[l]} · {l}</div>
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
  useEffect(() => { document.documentElement.lang = lang.split("-")[0]; }, [lang]);
  const nav = ({ isActive }: { isActive: boolean }) =>
    `rounded-full px-3 py-1.5 text-sm font-medium ${isActive ? "bg-white text-[#0b1020]" : "text-white/70 hover:text-white hover:bg-white/10"}`;
  return (
    <LangCtx.Provider value={{ lang, setLang }}>
      <div className="min-h-screen bg-[#0b1020] text-white">
        <header className="sticky top-0 z-40 border-b border-white/10 bg-[#0b1020]/85 backdrop-blur">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-3 px-4 py-3">
            <div className="flex items-center gap-2.5">
              <div className="grid h-9 w-9 place-items-center rounded-xl bg-gradient-to-br from-amber-300 to-orange-500 text-lg font-black text-[#0b1020]" aria-hidden>ब</div>
              <div>
                <div className="text-lg font-extrabold leading-none tracking-tight">BolBahi <span className="font-normal text-white/60">बोलबही</span></div>
                <div lang={lang} className="hidden text-xs text-white/50 sm:block">{t(lang, "tagline")}</div>
              </div>
            </div>
            <nav className="ml-auto flex items-center gap-1" aria-label="Main">
              <NavLink to="/" end className={nav}><span lang={lang}>{t(lang, "navPhone")}</span></NavLink>
              <NavLink to="/dashboard" className={nav}><span lang={lang}>{t(lang, "navDashboard")}</span></NavLink>
              <NavLink to="/languages" className={nav}><span lang={lang}>{t(lang, "navLanguages")}</span></NavLink>
            </nav>
            <LanguagePicker value={lang} onChange={setLang} compact />
          </div>
        </header>
        <Outlet />
      </div>
    </LangCtx.Provider>
  );
}
