// How long things took: per step over all jobs, per job, and per item inside a job (a table, a database, a part of a
// run), from each job's times.tsv (deidlake/timings.py). Names stay on this machine; "Copy summary" copies step
// numbers only, safe to send.
import { useState } from "react";
import { api, type JobTimes } from "../api";
import { Panel, Status } from "../components/ui";
import { ago, dur, num, usePoll, useApp } from "../util";

const d = (s: number | null | undefined) => (s == null ? "—" : dur(s));

export function TimesPage({ name }: { name?: string }) {
  const { cfg, go, toast } = useApp();
  const [t] = usePoll(api.times, 5000);
  const [step, setStep] = useState("");
  const label = (k: string) => cfg?.stages[k]?.label || k;
  const jobs = (t?.jobs || []).filter((j) => !step || j.step === step);
  const copy = () => {
    const rows = (t?.steps || []).map((s) => [label(s.step), s.done, d(s.total), d(s.avg), d(s.max), s.items, s.item_avg == null ? "—" : `${s.item_avg.toFixed(1)} s`].join("\t"));
    navigator.clipboard.writeText(["step\truns done\ttotal\tavg per run\tlongest\titems\tavg per item", ...rows].join("\n")).then(() => toast("copied: step numbers only, no names", "ok"));
  };
  return (
    <div className="page">
      <Panel title="Time per step" right={<button className="btn small" onClick={copy} title="step names and numbers only: no table names">Copy summary</button>}>
        {!t ? <div className="empty">Loading…</div> : !t.steps.length ? <div className="empty">No job yet.</div> :
          <table className="grid">
            <thead><tr><th>step</th><th className="num">runs (done)</th><th className="num">total</th><th className="num">avg per run</th><th className="num">longest</th><th className="num">last</th><th className="num">items</th><th className="num">avg per item</th></tr></thead>
            <tbody>{t.steps.map((s) => (
              <tr key={s.step} className={`pickable ${step === s.step ? "pick" : ""}`} onClick={() => setStep(step === s.step ? "" : s.step)}>
                <td><b>{label(s.step)}</b></td><td className="num">{s.runs} ({s.done})</td><td className="num">{d(s.total)}</td><td className="num">{d(s.avg)}</td>
                <td className="num">{d(s.max)}</td><td className="num">{d(s.last)}</td><td className="num">{s.items || "—"}</td>
                <td className="num">{s.item_avg == null ? "—" : `${s.item_avg.toFixed(1)} s`}</td></tr>))}</tbody>
          </table>}
        <div className="muted small">Items are the tables (Profile), databases (Discover) or parts (Run table) a job reports one by one. Click a step to list only its jobs.</div>
      </Panel>
      <BySchema step={step && step !== "profile" && t?.steps.find((x) => x.step === step)?.items ? step : "profile"} label={label} />
      <div className={name ? "split" : ""}>
        <Panel title={step ? `Jobs · ${label(step)}` : "Jobs"} right={<span className="muted">{jobs.length}</span>}>
          <div className="scrollbox"><table className="grid">
            <thead><tr><th>started</th><th>step</th><th></th><th className="num">time</th><th className="num">items</th><th className="num">per item</th><th className="num">slowest</th></tr></thead>
            <tbody>{jobs.map((j) => (
              <tr key={j.name} className={`pickable ${name === j.name ? "pick" : ""}`} onClick={() => go(`#/times/${encodeURIComponent(j.name)}`)}>
                <td className="muted small">{j.started ? ago(j.started) : ""}</td><td>{j.label || label(j.step)}</td><td><Status s={j.status} /></td>
                <td className="num">{d(j.duration)}</td><td className="num">{j.timed ? j.items || "—" : <span className="muted" title="started before times were kept">n/a</span>}</td>
                <td className="num">{j.item_avg == null ? "—" : `${j.item_avg.toFixed(1)} s`}</td><td className="num">{d(j.item_max)}</td></tr>))}</tbody>
          </table></div>
        </Panel>
        {name && <JobItems name={name} />}
      </div>
    </div>
  );
}

function JobItems({ name }: { name: string }) {
  const [j, , err] = usePoll(() => api.jobTimes(name), 5000, [name]);
  const [order, setOrder] = useState<"slow" | "seq">("slow");
  if (err) return <Panel title="Items"><div className="empty err">{err}</div></Panel>;
  if (!j) return <Panel title="Items"><div className="empty">Loading…</div></Panel>;
  // one row per table: its head (the profile line) and its tail / longest lines added up below it
  type Row = { i: number; n: number; label: string; seconds: number; parts: Record<string, number>; rows: number | null; cols: number | null; sampled: boolean; failed: boolean; order: number };
  const by = new Map<string, Row>();
  (j.item_list || []).forEach((x, k) => {
    const part = x.tag || "head";
    const r = by.get(x.label) || { i: x.i, n: x.n, label: x.label, seconds: 0, parts: {}, rows: null, cols: null, sampled: false, failed: false, order: k };
    r.seconds += x.seconds;
    r.parts[part] = (r.parts[part] || 0) + x.seconds;
    if (part === "head") Object.assign(r, { i: x.i, n: x.n, rows: x.rows, cols: x.cols });
    r.sampled ||= x.sampled; r.failed ||= x.failed;
    by.set(x.label, r);
  });
  const list = [...by.values()].sort((a, b) => order === "slow" ? b.seconds - a.seconds : a.order - b.order);
  const top = Math.max(1, ...list.map((x) => x.seconds));
  const PARTS = ["head", "tail", "longest"];
  const total = Object.fromEntries(PARTS.map((p) => [p, list.reduce((s, x) => s + (x.parts[p] || 0), 0)]));
  const split = list.some((x) => Object.keys(x.parts).some((p) => p !== "head"));
  return (
    <Panel title={<>{j.label || j.step} · {d(j.duration)}</>} right={
      <span className="seg">{(["slow", "seq"] as const).map((o) => <button key={o} className={`btn small ${order === o ? "on" : ""}`} onClick={() => setOrder(o)}>{o === "slow" ? "slowest first" : "in order"}</button>)}</span>}>
      <div className="muted small">{j.name} · {split ? `${list.length} tables, ${j.items} lines` : `${j.items} items`} · {j.items ? `${d(j.item_total)} in items, ${d(Math.max(0, j.duration - j.item_total))} around them` : "no item lines"}</div>
      {split && <div className="muted small partkey">{PARTS.map((p) => <span key={p}><i className={`pk ${p}`} />{p} {d(total[p])}</span>)}</div>}
      {!j.timed && <div className="empty">This job ran before times were kept: only its total is known.</div>}
      <div className="scrollbox"><table className="grid">
        <tbody>{list.map((x, k) => (
          <tr key={k}><td className="num muted small">{x.i}/{x.n}</td>
            <td className="ellip" title={x.label}>{x.label}{x.failed && <span className="bad"> failed</span>}
              <div className="muted small">{[split ? PARTS.map((p) => `${p} ${x.parts[p] == null ? "—" : d(x.parts[p])}`).join(" · ") : "",
                x.rows != null ? `${num(x.rows)} rows` : "", x.cols != null ? `${x.cols} cols` : "", x.sampled ? "sample" : ""].filter(Boolean).join(" · ")}</div></td>
            <td style={{ width: "40%" }}><div className="tbar"><div className="stack" style={{ width: `${(100 * x.seconds) / top}%` }}>
              {split ? PARTS.map((p) => x.parts[p] ? <i key={p} className={`pk ${p}`} style={{ width: `${(100 * x.parts[p]) / Math.max(x.seconds, 0.001)}%` }} /> : null)
                : <i style={{ width: "100%" }} />}</div></div></td>
            <td className="num">{d(x.seconds)}</td></tr>))}</tbody>
      </table></div>
    </Panel>
  );
}

/** what a step (Profile by default) has done, per schema: tables, time, rows; open a schema for its tables */
function BySchema({ step, label }: { step: string; label: (k: string) => string }) {
  const [b] = usePoll(() => api.schemaTimes(step), 10000, [step]);
  const [open, setOpen] = useState<string | null>(null);
  if (!b || !b.schemas.length) return null;
  const top = Math.max(1, ...b.tables.map((x) => x.seconds));
  const all = b.schemas.reduce((a, x) => a + x.seconds, 0);
  return (
    <Panel title={`${label(step)} by schema`} right={<span className="muted small">{num(b.tables.length)} tables · {d(all)} · each table counted once (its last run)</span>}>
      <table className="grid">
        <thead><tr><th>schema</th><th className="num">tables</th><th className="num">time</th><th className="num">per table</th><th className="num">rows</th><th className="num">rows / s</th><th>slowest table</th><th className="num">failed</th><th className="num">sampled</th></tr></thead>
        <tbody>{b.schemas.map((x) => [
          <tr key={x.schema} className={`pickable ${open === x.schema ? "pick" : ""}`} onClick={() => setOpen(open === x.schema ? null : x.schema)}>
            <td><b>{open === x.schema ? "▾" : "▸"} {x.schema}</b></td><td className="num">{num(x.tables)}</td><td className="num">{d(x.seconds)}</td>
            <td className="num">{x.avg.toFixed(1)} s</td><td className="num">{num(x.rows)}</td><td className="num">{num(x.rows_per_second)}</td>
            <td className="ellip" title={x.slowest}>{x.slowest} <span className="muted">{d(x.max)}</span></td>
            <td className="num">{x.failed ? <span className="bad">{x.failed}</span> : "—"}</td><td className="num">{x.sampled || "—"}</td></tr>,
          open === x.schema && <tr key={x.schema + "/t"} className="sub"><td colSpan={9}>
            <div className="scrollbox"><table className="grid small"><thead><tr><th>table</th><th className="num">cols</th><th className="num">rows</th><th className="muted">head · tail · longest</th><th /><th className="num">time</th></tr></thead>
              <tbody>{b.tables.filter((t) => t.schema === x.schema).map((t) => (
                <tr key={t.label}><td className="ellip" title={t.label}>{t.table}{t.failed && <span className="bad"> failed</span>}{t.sampled && <span className="muted"> sample</span>}</td>
                  <td className="num">{num(t.cols)}</td><td className="num">{num(t.rows)}</td>
                  <td className="muted small nowrap">{["head", "tail", "longest"].map((p) => t.parts?.[p] == null ? "—" : d(t.parts[p])).join(" · ")}</td>
                  <td style={{ width: "30%" }}><div className="tbar"><i style={{ width: `${(100 * t.seconds) / top}%` }} /></div></td>
                  <td className="num">{d(t.seconds)}</td></tr>))}</tbody></table></div>
          </td></tr>])}</tbody>
      </table>
    </Panel>
  );
}
