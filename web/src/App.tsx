import { useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { ConfigPage } from "./pages/config";
import { ExplorePage } from "./pages/explore";
import { UnderstandPage } from "./pages/understand";
import { JobsPage } from "./pages/jobs";
import { ReviewPage } from "./pages/review";
import { RunPage } from "./pages/run";
import { TablesPage } from "./pages/tables";
import { AppCtx, usePoll } from "./util";

function useHash() {
  const [h, setH] = useState(location.hash || "#/review");
  useEffect(() => {
    const f = () => setH(location.hash || "#/review");
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);
  return h;
}

const PAGES: [string, string, string][] = [["understand", "◎", "Understand"], ["review", "◧", "Review"], ["tables", "▦", "Tables"], ["run", "▶", "Run"], ["jobs", "≡", "Jobs"],
  ["explore", "⌕", "Explore"], ["config", "⚙", "Config"]];

export function App() {
  const hash = useHash();
  const parts = hash.replace(/^#\/?/, "").split("/");
  const page = parts[0] || "review";
  const [cfg, reloadCfg] = usePoll(api.config, 30000);
  const [jobs, reloadJobs] = usePoll(api.jobs, 3000);
  const [sys] = usePoll(api.system, 5000);
  const [toasts, setToasts] = useState<{ id: number; msg: string; kind: string }[]>([]);
  const toast = useCallback((msg: string, kind: "ok" | "err" | "" = "") => {
    const id = Math.random();
    setToasts((t) => [...t.slice(-3), { id, msg, kind }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), kind === "err" ? 8000 : 4000);
  }, []);
  const go = useCallback((h: string) => { location.hash = h; }, []);
  const running = (jobs || []).filter((j) => j.status === "running").length;

  let body;
  if (page === "tables") body = <TablesPage />;
  else if (page === "run") body = <RunPage stage={parts[1]} />;
  else if (page === "jobs") body = <JobsPage name={parts[1] ? decodeURIComponent(parts[1]) : undefined} />;
  else if (page === "understand") body = <UnderstandPage />;
  else if (page === "explore") body = <ExplorePage />;
  else if (page === "config") body = <ConfigPage />;
  else body = <ReviewPage />;

  return (
    <AppCtx.Provider value={{ cfg, jobs, reloadJobs, reloadCfg, toast, go }}>
      <div className="app">
        <div className="top">
          <div className="brand" onClick={() => go("#/review")}><i />deid-lake-flow</div>
          <nav className="pages">
            {PAGES.map(([k, icon, label]) => (
              <a key={k} className={page === k ? "on" : ""} href={`#/${k}`}>{icon} {label}{k === "jobs" && running > 0 && <span className="cnt">● {running}</span>}</a>
            ))}
          </nav>
          <span className="grow" />
          {cfg && !cfg.license.present && <a className="chip warnchip" href="#/config" title="deid needs it">no licence</a>}
          {cfg && !cfg.shift.present && <a className="chip warnchip" href="#/config" title="deid needs it">no date shift</a>}
          <span className="meterx">{sys ? `${sys.host} · CPU ${sys.cpu_pct.toFixed(0)}% · RAM ${sys.ram_used_gb}/${sys.ram_total_gb} GB` : ""}</span>
        </div>
        <main>{body}</main>
      </div>
      <div className="toasts">{toasts.map((t) => <div key={t.id} className={`toast ${t.kind}`}>{t.msg}</div>)}</div>
    </AppCtx.Provider>
  );
}
