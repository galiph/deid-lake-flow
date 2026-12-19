import { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import type { Config, Job } from "./api";

/** fetch now and every `ms` (paused while the tab is hidden); [data, reload, error] */
export function usePoll<T>(fn: () => Promise<T>, ms: number, deps: any[] = []): [T | null, () => void, string | null] {
  const [data, setData] = useState<T | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const f = useRef(fn); f.current = fn;
  const load = useCallback(() => { f.current().then((d) => { setData(d); setErr(null); }).catch((e) => setErr(String(e.message || e))); }, []);
  useEffect(() => {
    load();
    if (!ms) return;
    const id = setInterval(() => { if (!document.hidden) load(); }, ms);
    return () => clearInterval(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load, ms, ...deps]);
  return [data, load, err];
}

export const num = (n: number | string | null | undefined) => (n === null || n === undefined || n === "" ? "–" : Number(n).toLocaleString());
export const ago = (t: number | null) => (t ? new Date(t * 1000).toLocaleString() : "");
export const dur = (s: number) => (s < 60 ? `${s.toFixed(0)} s` : s < 3600 ? `${(s / 60).toFixed(1)} min` : `${(s / 3600).toFixed(1)} h`);

export interface Ctx { cfg: Config | null; jobs: Job[] | null; reloadJobs: () => void; reloadCfg: () => void; toast: (m: string, kind?: "ok" | "err" | "") => void; go: (h: string) => void }
export const AppCtx = createContext<Ctx>(null as any);
export const useApp = () => useContext(AppCtx);

/** the colour of an entity's chip (hue), as the original review page */
export const HUE: Record<string, number> = { id: 215, name: 345, first_name: 345, middle_name: 345, last_name: 345, timestamp: 270, date: 270,
  masked: 28, free_text: 48, rule_based_free_text: 60, address: 165, city: 165, state: 165, zip: 165, country: 165, email: 190, phone: 190,
  age: 305, organization: 305 };

/** the colour theme of this browser: dark (default) or light; kept in the browser (localStorage), set on the Config page */
export type Theme = "dark" | "light";
export const getTheme = (): Theme => (localStorage.getItem("deidlake.theme") === "light" ? "light" : "dark");
export function setTheme(t: Theme) {
  localStorage.setItem("deidlake.theme", t);
  document.documentElement.dataset.theme = t;
}

/** the pipeline this browser works on: a cookie, so every request (downloads and links too) carries it to the server */
export const getPipeline = (): string => decodeURIComponent((document.cookie.match(/(?:^|; )deidlake_pipeline=([^;]*)/) || [])[1] || "default");
export function setPipeline(name: string) {
  document.cookie = `deidlake_pipeline=${encodeURIComponent(name)}; path=/; max-age=31536000; samesite=strict`;
}
