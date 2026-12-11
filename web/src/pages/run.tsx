// The run page: every stage of stages/ as a card with its settings form (stage.yaml) and a Start button; the stage's
// jobs below it.
import { useEffect, useState } from "react";
import { api, type Field, type StageSpec } from "../api";
import { JobLine } from "../components/ui";
import { useApp } from "../util";

function FieldInput({ f, v, set }: { f: Field; v: any; set: (v: any) => void }) {
  if (f.type === "bool") return <label className="check"><input type="checkbox" checked={!!v} onChange={(e) => set(e.target.checked)} /> {f.label}</label>;
  const input = f.type === "textarea" ? <textarea rows={f.rows || 3} value={v ?? ""} placeholder={f.placeholder} onChange={(e) => set(e.target.value)} />
    : f.type === "select" ? <select value={v ?? ""} onChange={(e) => set(e.target.value)}>{(f.options || []).map((o) => <option key={o}>{o}</option>)}</select>
    : <input value={v ?? ""} placeholder={f.placeholder} inputMode={f.type === "int" || f.type === "float" ? "decimal" : undefined}
        onChange={(e) => set(f.type === "int" ? (e.target.value === "" ? "" : parseInt(e.target.value) || 0) : f.type === "float" ? e.target.value : e.target.value)} />;
  return <label className="field"><span>{f.label}</span>{input}{f.help && <small className="muted">{f.help}</small>}</label>;
}

function StageCard({ k, s, focus }: { k: string; s: StageSpec; focus: boolean }) {
  const { jobs, reloadJobs, toast, cfg } = useApp();
  const [P, setP] = useState<Record<string, any>>(() => Object.fromEntries(s.fields.map((f) => [f.key, f.default ?? ""])));
  const mine = (jobs || []).filter((j) => j.step === k);
  const running = mine.some((j) => j.status === "running");
  const start = async () => {
    try { await api.start(k, P); toast(`${s.label} started`, "ok"); reloadJobs(); } catch (e: any) { toast(e.message, "err"); }
  };
  const needs = [s.snowflake && cfg && !cfg.connection.names.length ? "Snowflake settings" : "", s.spark && cfg && !cfg.license.present ? "the licence" : ""].filter(Boolean);
  return (
    <section id={`stage-${k}`} className={`panel stage ${focus ? "focus" : ""}`}>
      <header><h3>{s.icon} {s.label}</h3>{s.snowflake && <span className="tag">Snowflake</span>}{s.spark && <span className="tag">Spark NLP</span>}<span className="grow" />
        <button className="btn primary" disabled={running} onClick={start}>{running ? "running…" : "Start"}</button></header>
      <div className="body">
        <p className="blurb">{s.blurb}</p>
        {needs.length > 0 && <p className="warn small">needs {needs.join(" and ")}: <a href="#/config">Config</a></p>}
        <div className="form">{s.fields.map((f) => <FieldInput key={f.key} f={f} v={P[f.key]} set={(v) => setP({ ...P, [f.key]: v })} />)}</div>
        {mine.slice(0, 3).map((j) => <JobLine key={j.name} j={j} />)}
      </div>
    </section>
  );
}

export function RunPage({ stage }: { stage?: string }) {
  const { cfg } = useApp();
  useEffect(() => { if (stage) document.getElementById(`stage-${stage}`)?.scrollIntoView(); }, [stage, cfg]);
  if (!cfg) return <div className="page"><div className="empty">Loading…</div></div>;
  return (
    <div className="page">
      <div className="rhead"><h2>Run</h2><span className="muted">each step runs as a background job in its own process: it goes on when the page or the server is closed</span></div>
      {cfg.groups.map((g) => (
        <div key={g.key}>
          <h4 className="group">{g.label}</h4>
          <div className="cards">{g.stages.map((k) => <StageCard key={k} k={k} s={cfg.stages[k]} focus={k === stage} />)}</div>
        </div>
      ))}
    </div>
  );
}
