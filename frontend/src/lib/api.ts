import type { Locale } from "./i18n";

export type Card = Record<string, any> & { type: string };
export type Turn = {
  display: string; display_en?: string | null; understood_en?: string | null; speech: string; language: Locale; state: string; trail: string[]; cards: Card[];
  intent: Record<string, any> | null; session: Record<string, any>; speech_parts?: string[];
  audio?: { available: boolean; provider: string; voice: string | null; mime: string | null; b64: string | null; reason?: string };
};

export async function api<T = any>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(path, { ...init, headers: { "Content-Type": "application/json", ...(init?.headers || {}) } });
  if (!r.ok) throw new Error(`${r.status} ${await r.text()}`);
  return r.json();
}

export function wsUrl(path: string) {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${location.host}${path}`;
}

// Persist session so a browser refresh resumes the same call/workflow.
const KEY = "bolbahi.session";
export function saveSession(s: { session_id: string; token: string; mode: string; language: string }) {
  sessionStorage.setItem(KEY, JSON.stringify(s));
}
export function loadSession(): { session_id: string; token: string; mode: string; language: string } | null {
  try { return JSON.parse(sessionStorage.getItem(KEY) || "null"); } catch { return null; }
}
export function clearSession() { sessionStorage.removeItem(KEY); }

/** Per-browser sandbox: a private copy of the demo group, so mentors testing at the same time never collide. */
export function sandboxId(): string {
  let id = localStorage.getItem("bolbahi.sandbox");
  if (!id || !/^sbx-[a-z0-9]{8,16}$/.test(id)) {
    id = "sbx-" + Array.from(crypto.getRandomValues(new Uint8Array(10)), (b) => "abcdefghijklmnopqrstuvwxyz0123456789"[b % 36]).join("");
    localStorage.setItem("bolbahi.sandbox", id);
  }
  return id;
}
export function newSandbox(): string { localStorage.removeItem("bolbahi.sandbox"); return sandboxId(); }
