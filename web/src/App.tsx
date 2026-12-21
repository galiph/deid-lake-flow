import { UpdateButton } from "./components/update";
import { Component, type ReactNode, useCallback, useEffect, useState } from "react";
import { api } from "./api";
import { ConfigPage } from "./pages/config";
import { ExplorePage } from "./pages/explore";
import { UnderstandPage } from "./pages/understand";
import { JobsPage } from "./pages/jobs";
import { TimesPage } from "./pages/times";
import { DiagramPage } from "./pages/diagram";
import { PipelinesPage } from "./pages/pipelines";
import { ReviewPage } from "./pages/review";
import { RunPage } from "./pages/run";
import { TablesPage } from "./pages/tables";
import { AppCtx, getPipeline, getTheme, setPipeline, setTheme, usePoll, type Theme } from "./util";

function useHash() {
  const [h, setH] = useState(location.hash || "#/understand");
  useEffect(() => {
    const f = () => setH(location.hash || "#/understand");
    window.addEventListener("hashchange", f);
    return () => window.removeEventListener("hashchange", f);
  }, []);
  return h;
}

// first explore (Understand, Explore), then decide (Review), last deid (Tables)
const PAGES: [string, string, string][] = [["pipelines", "⇉", "Pipelines"], ["understand", "◎", "Understand"], ["diagram", "⧉", "Diagram"], ["explore", "⌕", "Explore"], ["review", "◧", "Review"],
  ["tables", "▦", "Tables"], ["run", "▶", "Run"], ["jobs", "≡", "Jobs"], ["times", "◷", "Times"], ["config", "⚙", "Config"]];

export function App() {
  const hash = useHash();
  const parts = hash.replace(/^#\/?/, "").split("/");
  const page = parts[0] || "understand";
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
  else if (page === "pipelines") body = <PipelinesPage />;
  else if (page === "run") body = <RunPage stage={parts[1]} />;
  else if (page === "jobs") body = <JobsPage name={parts[1] ? decodeURIComponent(parts[1]) : undefined} />;
  else if (page === "diagram") body = <DiagramPage focus={parts[1] ? decodeURIComponent(parts[1]) : undefined} />;
  else if (page === "times") body = <TimesPage name={parts[1] ? decodeURIComponent(parts[1]) : undefined} />;
  else if (page === "review") body = <ReviewPage />;
  else if (page === "explore") body = <ExplorePage />;
  else if (page === "config") body = <ConfigPage />;
  else body = <UnderstandPage />;

  return (
    <AppCtx.Provider value={{ cfg, jobs, reloadJobs, reloadCfg, toast, go }}>
      <div className="app">
        <div className="top">
          <div className="brand" onClick={() => go("#/understand")}><i />deid-lake-flow</div>
          <nav className="pages">
            {PAGES.map(([k, icon, label]) => (
              <a key={k} className={page === k ? "on" : ""} href={`#/${k}`}>{icon} {label}{k === "jobs" && running > 0 && <span className="cnt">● {running}</span>}</a>
            ))}
          </nav>
          <span className="grow" />
          <PipelineSwitch current={cfg?.pipeline || getPipeline()} />
          {cfg && !cfg.source.ready && <a className="chip warnchip" href="#/config" title="choose the database and its connection">no database set</a>}
          <ThemeButton />
          <UpdateButton />
          <span className="meterx">{sys ? `${sys.host} · CPU ${sys.cpu_pct.toFixed(0)}% · RAM ${sys.ram_used_gb}/${sys.ram_total_gb} GB` : ""}</span>
        </div>
        <main><PageGuard key={location.hash}>{body}</PageGuard></main>
      </div>
      <div className="toasts">{toasts.map((t) => <div key={t.id} className={`toast ${t.kind}`}>{t.msg}</div>)}</div>
    </AppCtx.Provider>
  );
}

/** a page that fails to draw shows the error instead of stopping the whole app (the menu keeps working) */
class PageGuard extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) { return { error }; }
  componentDidCatch(error: Error) { console.error(error); }
  render() {
    const e = this.state.error;
    return e ? <div className="weaknote"><b>This page failed to draw.</b> Please send this line: <code>{e.name}: {e.message}</code>
      <div className="small"><a onClick={() => this.setState({ error: null })}>try again</a></div></div> : this.props.children;
  }
}

/** the pipeline this browser works on; every page shows that one's scope and results */
function PipelineSwitch({ current }: { current: string }) {
  const [d] = usePoll(api.pipelines, 15000);
  const names = d ? d.pipelines.map((p) => p.name) : [current];
  if (names.length < 2 && current === "default") return <a className="chip gray" href="#/pipelines" title="one pipeline: make another on the Pipelines page">default</a>;
  return (
    <select className="pipesel" value={current} title="the pipeline this browser works on"
      onChange={(e) => { setPipeline(e.currentTarget.value); location.reload(); }}>
      {names.map((n) => <option key={n} value={n}>⇉ {n}</option>)}
    </select>
  );
}

/** dark or light, kept in this browser */
function ThemeButton() {
  const [t, setT] = useState<Theme>(getTheme());
  const next: Theme = t === "dark" ? "light" : "dark";
  return <button className="btn small themebtn" title={`${next} theme (kept in this browser)`} onClick={() => { setTheme(next); setT(next); }}>{t === "dark" ? "☀" : "☾"}</button>;
}
