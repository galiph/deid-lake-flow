// The Understand page: a database nobody has explained, read from its catalog, profiles and relations
// (Survey, Discover + Profile, then Relations). What the tables are (roles), how they hang together (relations with
// their evidence), and where the patient is (roots, the tree). A person confirms or rejects; everything else follows.
import { Fragment, useState } from "react";
import { api, type URelation, type URoot, type UTable, type Understand } from "../api";
import { Bar, JobLine, Panel } from "../components/ui";
import { Survey } from "../components/survey";
import { num, useApp, usePoll } from "../util";

const ROLE_HUE: Record<string, number> = { hub: 215, event: 270, detail: 190, bridge: 35, lookup: 130, alone: 0 };
const ROLE_TIP: Record<string, string> = {
  hub: "pointed to by two tables or more: a thing the database is about",
  event: "points somewhere and has a date: something that happened to a thing",
  detail: "points somewhere, no date",
  bridge: "points to two tables or more and holds little else",
  lookup: "a code list: pointed to, points nowhere, small",
  alone: "no relation found (yet)",
};
const short = (k: string) => k.split(".").slice(-1)[0];
const col = (x: string[]) => `${x[2]}.${x[3]}`;
const pct = (x: number | null) => (x === null || x === undefined ? "–" : `${(x * 100).toFixed(x < 0.1 ? 1 : 0)}%`);

function Role({ r }: { r: string }) {
  return <span className="chip" style={{ ["--h" as any]: ROLE_HUE[r] ?? 0 }} title={ROLE_TIP[r]}>{r}</span>;
}

type Filter = "accepted" | "check" | "misleading" | "all";

export function UnderstandPage() {
  const { jobs, reloadJobs, toast, cfg } = useApp();
  const [d, reload] = usePoll(api.understand, 5000);
  const [filter, setFilter] = useState<Filter>("accepted");
  const [open, setOpen] = useState<string | null>(null);
  const [allUnreached, setAllUnreached] = useState(false);
  const act = async (body: Record<string, any>) => {
    try { const r = await api.understandAct(body); toast(r.message, "ok"); reload(); } catch (e: any) { toast(e.message, "err"); }
  };
  const start = async (stage: string) => {
    try { await api.start(stage, {}); toast(`${stage} started`, "ok"); reloadJobs(); } catch (e: any) { toast(e.message, "err"); }
  };
  if (!d) return <div className="page"><div className="empty">Loading…</div></div>;
  const job = (step: string) => (jobs || []).find((j) => j.step === step && j.status === "running");
  const g = d.graph;
  const accepted = (r: URelation) => r.said === "confirmed" || (r.said !== "rejected" && r.best && r.confidence >= d.accept);
  const misleading = (r: URelation) => r.evidence.includes("values differ");
  const check = (r: URelation) => !accepted(r) && !misleading(r) && r.said !== "rejected";
  const shown = d.relations.filter((r) => filter === "all" || (filter === "accepted" ? accepted(r) : filter === "check" ? check(r) : misleading(r)));
  const counts: Record<Filter, number> = { accepted: d.relations.filter(accepted).length, check: d.relations.filter(check).length,
    misleading: d.relations.filter(misleading).length, all: d.relations.length };
  const byKey: Record<string, UTable> = Object.fromEntries((g?.tables || []).map((t) => [t.key, t]));

  return (
    <div className="page understand">
      <div className="title">
        <h2>Understand</h2>
        <span className={`chip ${d.source.ready ? "" : "warnchip"}`} title={d.source.where || ""}>{d.source.kind}{d.source.ready ? "" : ": not set up"}</span>
        <span className="muted">{num(d.catalog)} tables in the catalog, {num(d.profiled)} profiled{d.empty ? `, ${num(d.empty)} empty` : ""}
          {d.made ? ` · relations of ${d.made}: ${num(d.stats.pairs)} candidate pairs, ${num(d.stats.tested)} value tests` : " · no relations yet"}
          {d.stats.skipped ? `, ${num(d.stats.skipped)} over the budget` : ""}{d.stats.errors ? `, ${d.stats.errors} failed` : ""}</span>
        <span className="grow" />
        <button className="btn" disabled={!!job("discover") || !!job("profile") || !d.source.ready} onClick={() => start("discover")}>{job("discover") ? "discovering…" : "Discover"}</button>
        <button className="btn" disabled={!!job("profile") || !!job("discover") || !d.catalog} onClick={() => start("profile")}>{job("profile") ? "profiling…" : "Profile"}</button>
        <button className={`btn ${d.catalog && d.profiled ? "primary" : ""}`} disabled={!!job("relations") || !!job("profile") || !d.profiled} title={d.profiled ? "" : "run Profile first: the relations need its counts"}
          onClick={() => start("relations")}>{job("relations") ? "finding…" : "Find relations"}</button>
      </div>
      {["survey", "discover", "profile", "relations"].map((s) => job(s) && <JobLine key={s} j={job(s)!} />)}
      {!d.source.ready && <div className="weaknote">Choose the database and set its connection on the <a href="#/config">Config</a> page.</div>}
      <Survey d={d} busy={!!job("survey")} start={() => start("survey")} toast={toast} reload={reload} />
      {d.survey && <Steps d={d} job={job} start={start} />}

      {g && <div className="cols">
        <div>
          {d.made ? <>
          <Roots g={g} act={act} />
          <Panel title="From the patient" right={<span className="muted small">{g.edges} relations in use</span>}>
            {!g.roots.patient.current ? <div className="muted">No patient root yet: find relations, then choose one.</div> : <>
              <div className="tree">
                <div className="lvl0"><b>{short(g.roots.patient.current.table)}</b> {d.made ? <Role r={byKey[g.roots.patient.current.table]?.role || "hub"} /> : <span className="chip gray">not measured</span>}
                  <span className="muted small"> {num(byKey[g.roots.patient.current.table]?.rows)} rows · key {g.roots.patient.current.column}</span></div>
                {g.tree.map((n) => (
                  <div key={n.table} style={{ paddingLeft: 18 * n.level }} className="node">
                    <span className="muted">└ </span><b>{short(n.table)}</b> <Role r={byKey[n.table]?.role || "alone"} />
                    <span className="muted small"> {num(byKey[n.table]?.rows)} rows · {n.via} → {short(n.parent)}.{n.to}</span>
                  </div>))}
              </div>
              {g.unreached.length > 0 && <div className="small chiplist" style={{ marginTop: 8 }}>
                <span className="muted">{d.made ? `Not linked to the patient (${g.unreached.length}):` : `Not measured yet: Find relations has not run (${g.unreached.length} tables):`}</span>
                {(allUnreached ? g.unreached : g.unreached.slice(0, 40)).map((k) => <span key={k} className="nowrap">{short(k)}{d.made && <> <Role r={byKey[k]?.role || "alone"} /></>}</span>)}
                {g.unreached.length > 40 && <a onClick={() => setAllUnreached(!allUnreached)}>{allUnreached ? "show fewer" : `+ ${g.unreached.length - 40} more`}</a>}
              </div>}
            </>}
          </Panel>
          </> : <Panel title="Patient and visit">
            <div className="muted">After Find relations: which table holds the person (the patient) and which one the visit, and
              how the other tables hang from them. They are suggested from how the tables point to each other, so they wait for
              the relations; from the names alone they would be guesses.</div>
          </Panel>}
        </div>
        <div>
          <Panel title="Relations" right={<div className="seg">{(["accepted", "check", "misleading", "all"] as Filter[]).map((f) =>
            <button key={f} className={filter === f ? "on" : ""} onClick={() => setFilter(f)}
              title={f === "check" ? "found but not sure: confirm or reject" : f === "misleading" ? "the names agree, the values do not" : ""}>
              {f === "check" ? "to check" : f === "misleading" ? "names mislead" : f} {counts[f]}</button>)}</div>}>
            {!d.made ? <div className="muted">Find relations has not run yet.</div> : !shown.length ? <div className="muted">None.</div> :
              <table className="grid"><thead><tr><th>column</th><th /><th>points to</th><th>evidence</th><th>values found</th><th>confidence</th><th /></tr></thead>
                <tbody>{shown.map((r) => <tr key={r.id} className={r.said === "rejected" ? "muted" : ""}>
                  <td><b>{col(r.child)}</b></td><td className="muted">→</td><td>{col(r.parent)}</td>
                  <td>{r.evidence.map((e) => <span key={e} className={`chip ${e === "values differ" ? "warnchip" : "gray"}`} title={e === "name" ? r.hint_why : ""}>{e}</span>)}
                    {r.error && <span className="bad small" title={r.error}> test failed</span>}</td>
                  <td className="small" title={r.tried ? `${num(r.tried)} distinct values of ${col(r.child)} tried` : r.bound ? "more distinct values than the key holds: at most this share" : ""}>
                    {r.declared && r.containment === null ? "declared" : (r.bound ? "≤ " : "") + pct(r.containment)}</td>
                  <td><Bar pct={r.confidence} text={r.confidence.toFixed(2)} />{!r.best && r.confidence > 0 && <span className="muted small"> alternative</span>}</td>
                  <td className="nowrap">
                    <button className={`btn small ${r.said === "confirmed" ? "primary" : ""}`} title="confirm" onClick={() => act({ action: "relation", id: r.id, decision: r.said === "confirmed" ? null : "confirmed" })}>✓</button>{" "}
                    <button className={`btn small ${r.said === "rejected" ? "danger" : ""}`} title="reject" onClick={() => act({ action: "relation", id: r.id, decision: r.said === "rejected" ? null : "rejected" })}>✗</button>
                  </td></tr>)}</tbody></table>}
          </Panel>
        </div>
      </div>}

      {g && <TablesPanel g={g} d={d} open={open} setOpen={setOpen} act={act} />}
    </div>
  );
}

/** the tables of the scope: one line each, the details on a click. The relation columns only once Find relations ran. */
function TablesPanel({ g, d, open, setOpen, act }: { g: NonNullable<Understand["graph"]>; d: Understand; open: string | null;
    setOpen: (k: string | null) => void; act: (b: Record<string, any>) => void }) {
  const [q, setQ] = useState("");
  const rel = !!d.made;
  const schemas = [...new Set(g.tables.map((t) => `${t.database}.${t.schema}`))];
  const one = schemas.length === 1;
  const list = g.tables.filter((t) => !q || t.table.toUpperCase().includes(q.toUpperCase()));
  const cols = rel ? 8 : 5;
  return (
    <Panel title={<>Tables{one && <span className="muted small"> · {schemas[0]}</span>}</>} right={
      <input className="small" placeholder="find a table" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 180 }} />}>
      <p className="muted small">Click a table for its person columns, dates and your notes.
        {rel ? " Role: what the relations say the table is; set your own where it is wrong." : " Role and links show here once Find relations has run."}</p>
      <div className="scrollbox" style={{ maxHeight: 560 }}><table className="grid">
        <thead><tr><th>table</th><th className="n">rows</th><th className="n">cols</th>
          <th className="n" title="columns whose name or values look like a person's (name, birth date, phone, ...)">person cols</th>
          <th className="n" title="date and timestamp columns">dates</th>
          {rel && <><th>role</th><th className="n" title="tables that point to this one">pointed to by</th><th className="n" title="tables this one points to">points to</th></>}</tr></thead>
        <tbody>{list.map((t) => <Fragment key={t.key}>
          <tr className={`pickable ${open === t.key ? "pick" : ""}`} onClick={() => setOpen(open === t.key ? null : t.key)}>
            <td>{!one && <span className="muted">{t.database}.{t.schema}.</span>}<b>{t.table}</b>
              {t.said.description && <div className="muted small ellip" title={t.said.description}>{t.said.description}</div>}</td>
            <td className="n">{num(t.rows)}</td><td className="n">{t.columns}</td>
            <td className="n" title={t.person.join("\n")}>{t.person.length ? <span className="chip">{t.person.length}</span> : <span className="muted">—</span>}</td>
            <td className="n" title={t.dates.join("\n")}>{t.dates.length || <span className="muted">—</span>}</td>
            {rel && <><td onClick={(e) => e.stopPropagation()}>
              <select value={t.said.role || ""} onChange={(e) => act({ action: "table", table: t.key, role: e.target.value || null })} title={ROLE_TIP[t.role]}>
                <option value="">{t.role} (found)</option>{d.roles.map((r) => <option key={r} value={r}>{r}</option>)}</select></td>
              <td className="n">{t.in || <span className="muted">—</span>}</td><td className="n">{t.out || <span className="muted">—</span>}</td></>}
          </tr>
          {open === t.key && <tr className="sub"><td colSpan={cols}><TableNotes t={t} act={act} rel={rel} /></td></tr>}
        </Fragment>)}</tbody></table></div>
    </Panel>
  );
}

function Roots({ g, act }: { g: NonNullable<Understand["graph"]>; act: (b: Record<string, any>) => void }) {
  return <Panel title="Roots" right={<span className="muted small">what the deid and the patient tree start from</span>}>
    {(["patient", "visit"] as const).map((which) => {
      const r = g.roots[which];
      return <div key={which} className="root">
        <div><b>{which}</b>: {r.current ? <><b>{short(r.current.table)}</b>{r.current.column ? `.${r.current.column}` : ""} <span className="muted small">
          {r.chosen ? "chosen" : "suggested"}{r.chosen ? "" : ` · ${r.current.why}`}</span></> : <span className="muted">none found</span>}
          {r.chosen && <> <button className="btn small" onClick={() => act({ action: "root", which, table: null })}>back to the suggestion</button></>}</div>
        {r.current && !r.chosen && <button className="btn small" onClick={() => act({ action: "root", which, table: r.current!.table, column: r.current!.column })}>Confirm</button>}
        {r.suggested.filter((s: URoot) => s.table !== r.current?.table).length > 0 &&
          <div className="small muted">{r.chosen ? "suggested: " : "or: "}{r.suggested.filter((s: URoot) => s.table !== r.current?.table).map((s: URoot) =>
            <span key={s.table} className="nowrap"><a onClick={() => act({ action: "root", which, table: s.table, column: s.column })} title={s.why}>
              use {short(s.table)}{s.column ? `.${s.column}` : ""}</a>{" · "}</span>)}</div>}
      </div>;
    })}
  </Panel>;
}

function TableNotes({ t, act, rel }: { t: UTable; act: (b: Record<string, any>) => void; rel: boolean }) {
  const [text, setText] = useState(t.said.description || "");
  return <div className="result">
    <div className="small"><span className="muted">person columns:</span> {t.person.join(", ") || "none seen"}</div>
    <div className="small"><span className="muted">dates:</span> {t.dates.join(", ") || "none"}</div>
    {rel && <div className="small"><span className="muted">pointed to by:</span> {t.children.map(short).join(", ") || "–"} · <span className="muted">points to:</span> {t.parents.map(short).join(", ") || "–"}
      {t.key_column && <> · <span className="muted">key most pointed at:</span> {t.key_column}</>}</div>}
    <label className="field"><span>What this table is (your words; kept across runs)</span>
      <textarea rows={2} value={text} onChange={(e) => setText(e.target.value)} placeholder="one row per ..." /></label>
    <button className="btn small primary" onClick={() => act({ action: "table", table: t.key, description: text })}>Save</button>{" "}
    <button className="btn small" onClick={() => act({ action: "root", which: "patient", table: t.key, column: t.key_column })}>Use as patient root</button>{" "}
    <button className="btn small" onClick={() => act({ action: "root", which: "visit", table: t.key, column: t.key_column })}>Use as visit root</button>
  </div>;
}

/** where the reading of the scope stands: Discover, Profile, Find relations, each done / to do, the next one marked */
function Steps({ d, job, start }: { d: Understand; job: (s: string) => any; start: (s: string) => void }) {
  const steps = [
    { key: "discover", label: "Discover", done: d.catalog > 0, what: d.catalog ? `${num(d.catalog)} tables` : "names and types of the tables and columns" },
    { key: "profile", label: "Profile", done: d.catalog > 0 && d.profiled + (d.empty || 0) >= d.catalog,
      what: d.profiled ? `${num(d.profiled)} of ${num(d.catalog)} tables` + (d.empty ? ` · ${num(d.empty)} empty (0 rows: nothing to profile)` : "")
        + (d.catalog - d.profiled - (d.empty || 0) > 0 ? ` · ${num(d.catalog - d.profiled - (d.empty || 0))} left or failed` : "")
        : "counts made inside the database" },
    { key: "relations", label: "Find relations", done: !!d.made, what: d.made ? `${num(d.stats.tested)} value tests · of ${d.made}` : "which column points to which" },
  ];
  const next = steps.find((s) => !s.done && !(s.key === "relations" && !d.profiled))?.key ?? (steps.every((s) => s.done) ? null : "profile");
  return (
    <Panel title="2 · Read the scope" right={<span className="muted small">{next ? "next: " + steps.find((s) => s.key === next)!.label : "all three done"}</span>}>
      <div className="steps">{steps.map((s, i) => <Fragment key={s.key}>
        {i > 0 && <span className="muted">→</span>}
        <div className={`step ${s.done ? "done" : ""} ${next === s.key ? "next" : ""}`}>
          <b>{s.done ? "✓ " : ""}{s.label}</b><div className="muted small">{job(s.key) ? "running…" : s.what}</div>
          {next === s.key && !job(s.key) && <button className="btn small primary" onClick={() => start(s.key)}>Run {s.label}</button>}
        </div></Fragment>)}</div>
    </Panel>
  );
}
