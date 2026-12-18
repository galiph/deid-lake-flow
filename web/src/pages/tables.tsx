// The tables page: every table of the review with where it stands now (refreshed every few seconds), and a Run button
// per table: 1/5 map -> 2/5 check -> 3/5 deid -> 4/5 compare -> 5/5 verify, one table at a time, as a background job.
import { Fragment, useState } from "react";
import { api, type TableRow } from "../api";
import { Bar, Meter, Status } from "../components/ui";
import { num, usePoll, useApp } from "../util";

const STATES = ["to approve", "ready for deid", "waiting: free text", "check BLOCK", "deid failed", "deid done", "deid done, verify BLOCK", "running"];

export function TablesPage() {
  const { toast, jobs, reloadJobs, go } = useApp();
  const [data, reload, err] = usePoll(api.tables, 4000);
  const [open, setOpen] = useState<string | null>(null);
  const [only, setOnly] = useState("");
  const [q, setQ] = useState("");
  const run = async (t: TableRow) => {
    if (!confirm(`Run ${t.name}: map → check → deid → compare → verify? The table is written to the lake.`)) return;
    try { await api.runTable(t.name); toast(`${t.name} started`, "ok"); reload(); reloadJobs(); } catch (e: any) { toast(e.message, "err"); }
  };
  const stop = async (job: string) => { await api.stop(job); reload(); reloadJobs(); };
  if (err && !data) return <div className="page"><div className="empty err">{err}</div></div>;
  if (!data) return <div className="page"><div className="empty">Loading…</div></div>;
  const counts: Record<string, number> = {};
  for (const t of data.tables) counts[t.state] = (counts[t.state] || 0) + 1;
  const rows = data.tables.filter((t) => (!only || t.state === only) && (!q || t.name.toUpperCase().includes(q.toUpperCase())));
  const busy = data.tables.some((t) => t.state === "running");
  return (
    <div className="page">
      <div className="rhead">
        <h2>Tables</h2>
        <span className="muted">{data.tables.length} tables · read {data.made}</span>
        {!data.license_found && <a className="chip warnchip" href="#/config">no licence: deid stops</a>}
        {!data.shift && <a className="chip warnchip" href="#/config">no date shift: deid stops</a>}
        <span className="grow" />
        <input type="search" placeholder="search tables" value={q} onChange={(e) => setQ(e.target.value)} />
      </div>
      <div className="seg wrap">
        <button className={!only ? "on" : ""} onClick={() => setOnly("")}>all {data.tables.length}</button>
        {Object.entries(counts).sort((a, b) => STATES.indexOf(a[0]) - STATES.indexOf(b[0])).map(([s, n]) =>
          <button key={s} className={only === s ? "on" : ""} onClick={() => setOnly(s)}>{s} {n}</button>)}
      </div>
      {!data.tables.length && <div className="empty">No tables in the review yet: run Classify on the <a href="#/run">Run</a> page.</div>}
      <table className="grid">
        <thead><tr><th>table</th><th>rows</th><th>approved</th><th>free text</th><th>map</th><th>deid</th><th>changed</th><th>state</th><th>last run</th><th /></tr></thead>
        <tbody>{rows.map((t) => {
          const job = t.job ? (jobs || []).find((j) => j.name === t.job) : null, r = t.result;
          return <Fragment key={t.name}>
            <tr className={open === t.name ? "pick" : ""} onClick={() => setOpen(open === t.name ? null : t.name)}>
              <td><span className="muted">{t.database}.{t.schema}.</span><b>{t.table}</b></td>
              <td className="n">{num(t.rows)}</td>
              <td>{t.columns === null ? <span className="muted">–</span> : <div className="approved"><Meter done={t.approved} total={t.columns} /><span className="small">{t.approved}/{t.columns}</span>
                {t.id !== null && t.left ? <a className="small" href={`#/review/${t.id}/`} onClick={(e) => e.stopPropagation()}>review</a> : null}</div>}</td>
              <td className="small">{t.free_text.join(", ")}</td>
              <td className={t.map === "out of date" ? "warn" : ""} title={t.map_differs.join("\n")}>{t.map}</td>
              <td className="small">{t.deid}{t.deid_rows != null ? ` · ${num(t.deid_rows)} rows` : ""}</td>
              <td><Changed cp={r?.compare} /></td>
              <td><Status s={t.state} /></td>
              <td className="small">{job && job.status === "running" ? (job.progress ? <Bar pct={job.progress.pct} text={job.progress.text} /> : "starting…") : r ? `${r.result || ""} ${r.finished || r.started || ""}` : ""}</td>
              <td onClick={(e) => e.stopPropagation()}>
                {t.state === "running" && t.job ? <button className="btn small" onClick={() => stop(t.job!)}>Stop</button>
                  : <button className="btn small primary" disabled={busy || t.columns === null || !!t.left} title={t.left ? "approve every column first" : "map → check → deid → compare → verify"} onClick={() => run(t)}>Run</button>}
              </td>
            </tr>
            {open === t.name && <tr className="sub"><td colSpan={10}><TableResult t={t} openJob={() => t.job && go(`#/jobs/${encodeURIComponent(t.job)}`)} /></td></tr>}
          </Fragment>;
        })}</tbody>
      </table>
    </div>
  );
}

function Flags({ title, x }: { title: string; x: any }) {
  if (!x) return null;
  return <div className="flags"><b>{title}</b> {x.block ? <span className="bad">{x.block} BLOCK</span> : null} {x.warn ? <span className="warn">{x.warn} WARN</span> : null}
    {x.rows_source != null && <span className="muted"> rows {num(x.rows_source)} → {num(x.rows_lake)}</span>}
    {!x.block && !x.warn && <span className="ok"> ok</span>}
    <ul>{(x.lines || []).map((l: any, i: number) => <li key={i} className={l.flag === "BLOCK" ? "bad" : "warn"}>{l.flag} {l.column || l.joins_with}: {l.why}</li>)}</ul>
  </div>;
}

function TableResult({ t, openJob }: { t: TableRow; openJob: () => void }) {
  const r = t.result;
  return <div className="result">
    {t.map_differs.length > 0 && <div><b>map differs from the decisions now</b><ul>{t.map_differs.map((x) => <li key={x}>{x}</li>)}</ul></div>}
    {!r ? <div className="muted">Not run yet.</div> : <>
      <div>last run: <b>{r.result}</b> <span className="muted">{r.started} → {r.finished || "…"}</span> {t.job && <a onClick={openJob}>log</a>}</div>
      <Flags title="check" x={r.check} />
      {r.deid && <div className="flags"><b>deid</b> {num(r.deid.rows)} rows, {r.deid.columns} columns{r.deid.dates_set_to_null ? `, ${num(r.deid.dates_set_to_null)} unreadable dates set to null` : ""}</div>}
      <Compare cp={r.compare} />
      <Flags title="verify" x={r.verify} />
    </>}
  </div>;
}

// compare: the share of filled PHI cells that changed on a sample of rows deidentified again (no values)
function Changed({ cp }: { cp: any }) {
  if (!cp) return null;
  if (cp.error) return <span className="bad small" title={cp.error}>compare failed</span>;
  if (cp.phi_changed_pct == null) return <span className="muted small">no PHI cells</span>;
  const bad = cp.not_changed.length || cp.changed_without_entity.length;
  const tip = `on ${num(cp.rows)} rows: ${num(cp.phi_changed)} of ${num(cp.phi_cells)} filled PHI cells changed`
    + (cp.not_changed.length ? `\nNOT CHANGED: ${cp.not_changed.join(", ")}` : "")
    + (cp.changed_without_entity.length ? `\nchanged without an entity: ${cp.changed_without_entity.join(", ")}` : "");
  return <div className="small" title={tip}>
    <div className={bad ? "bad" : cp.phi_changed_pct >= 99 ? "ok" : "warn"}>{cp.phi_changed_pct}% changed</div>
    <div className="muted">{cp.phi_columns} PHI columns{cp.not_changed.length ? ` · ${cp.not_changed.length} not changed` : ""}</div>
  </div>;
}

function Compare({ cp }: { cp: any }) {
  if (!cp) return null;
  if (cp.error) return <div className="flags"><b>compare</b> <span className="bad">failed: {cp.error}</span></div>;
  return <div className="flags"><b>compare</b> <span className="muted">{num(cp.rows)} rows before and after deid:</span>{" "}
    {cp.phi_changed_pct == null ? "no filled PHI cells" : `${cp.phi_changed_pct}% of ${num(cp.phi_cells)} filled PHI cells changed`}
    <ul>{(cp.columns || []).map((c: any) => <li key={c.column} className={c.flag ? "bad" : ""}>
      {c.column} <span className="muted">{c.entity}</span> {c.changed_pct == null ? "all null" : `${c.changed_pct}% changed`}{c.note}{c.flag ? ` ← ${c.flag}` : ""}</li>)}</ul>
  </div>;
}
