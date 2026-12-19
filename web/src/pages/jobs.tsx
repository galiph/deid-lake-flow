// Every job (runs/), newest first; one job's log, live while it runs.
import { useEffect, useRef } from "react";
import { api } from "../api";
import { Bar, JobLine, Status } from "../components/ui";
import { ago, dur, usePoll, useApp } from "../util";

export function JobsPage({ name }: { name?: string }) {
  const { jobs } = useApp();
  return (
    <div className="page split">
      <div className="joblist">
        <div className="rhead"><h2>Jobs</h2><span className="muted">{jobs?.length ?? 0}</span></div>
        {(jobs || []).map((j) => <JobLine key={j.name} j={j} open={j.name === name} />)}
        {jobs && !jobs.length && <div className="empty">No job yet: start one on the <a href="#/run">Run</a> page.</div>}
      </div>
      {name && <JobView name={name} />}
    </div>
  );
}

export function JobView({ name, inline }: { name: string; inline?: boolean }) {
  const [j, , err] = usePoll(() => api.job(name), 2000, [name]);
  const pre = useRef<HTMLPreElement>(null);
  useEffect(() => { if (pre.current) pre.current.scrollTop = pre.current.scrollHeight; }, [j?.log]);
  if (err) return <div className="jobview empty err">{err}</div>;
  if (!j) return <div className="jobview empty">Loading…</div>;
  return (
    <div className={`jobview ${inline ? "inline" : ""}`}>
      {!inline && <h3><Status s={j.status} /> {j.label || j.step}</h3>}
      <div className="muted small">{j.name} · started {ago(j.started)} · {dur(j.duration)}</div>
      {j.progress && <Bar pct={j.progress.pct} text={j.progress.text} />}
      {j.result && <div className="result"><b>result</b> {j.result}</div>}
      {j.error && <div className="result bad"><b>error</b> {j.error}</div>}
      <details><summary>params</summary><pre>{JSON.stringify(j.params, null, 1)}</pre></details>
      <pre className="log" ref={pre}>{j.log || "(no output yet)"}</pre>
    </div>
  );
}
