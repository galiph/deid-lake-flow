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

type Filter = "accepted" | "check" | "misleading" | "audit" | "all";

export function UnderstandPage() {
  const { jobs, reloadJobs, toast, cfg } = useApp();
  const [d, reload] = usePoll(api.understand, 5000);
  const [filter, setFilter] = useState<Filter>("accepted");
  const [open, setOpen] = useState<string | null>(null);
  const act = async (body: Record<string, any>) => {
    try { const r = await api.understandAct(body); toast(r.message, "ok"); reload(); } catch (e: any) { toast(e.message, "err"); }
  };
  const start = async (stage: string) => {
    try { await api.start(stage, {}); toast(`${stage} started`, "ok"); reloadJobs(); } catch (e: any) { toast(e.message, "err"); }
  };
  if (!d) return <div className="page"><div className="empty">Loading…</div></div>;
  const job = (step: string) => (jobs || []).find((j) => j.step === step && j.status === "running" && (j.pipeline || "default") === (cfg?.pipeline || "default"));
  const g = d.graph;
  // audit: who made or changed the row (CREATED_BY, ..._USERNAME -> a user table); kept apart unless confirmed
  const audit = (r: URelation) => !!r.audit && r.said !== "confirmed";
  const accepted = (r: URelation) => !audit(r) && (r.said === "confirmed" || (r.said !== "rejected" && r.best && r.confidence >= d.accept));
  const misleading = (r: URelation) => !audit(r) && r.evidence.includes("values differ");
  const check = (r: URelation) => !audit(r) && !accepted(r) && !misleading(r) && r.said !== "rejected";
  const test: Record<Filter, (r: URelation) => boolean> = { accepted, check, misleading, audit, all: () => true };
  const shown = d.relations.filter(test[filter]);
  const counts = Object.fromEntries((Object.keys(test) as Filter[]).map((f) => [f, d.relations.filter(test[f]).length])) as Record<Filter, number>;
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

      {g && d.made && <Roots g={g} act={act} />}
      {g && <div className="stack">
        <div>
          <Panel title="Relations" right={<div className="seg">{(["accepted", "check", "misleading", "audit", "all"] as Filter[]).map((f) =>
            <button key={f} className={filter === f ? "on" : ""} onClick={() => setFilter(f)}
              title={f === "check" ? "found but not sure: confirm or reject" : f === "misleading" ? "the names agree, the values do not"
                : f === "audit" ? "who made or changed the row (CREATED_BY, ..._USERNAME -> a user table): not counted for the roles unless you confirm one" : ""}>
              {f === "check" ? "to check" : f === "misleading" ? "names mislead" : f} {counts[f]}</button>)}</div>}>
            {!d.made ? <div className="muted">Find relations has not run yet.</div> : !shown.length ? <div className="muted">None.</div> :
              <div className="scrollbox" style={{ maxHeight: 520 }}><table className="grid"><thead><tr><th>column</th><th /><th>points to</th><th>evidence</th><th>values found</th><th>confidence</th><th /></tr></thead>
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
                  </td></tr>)}</tbody></table></div>}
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

// the patient and visit roots: Classify reads them (a column that points to the patient or visit key is an identifier).
// Each root shows its candidates side by side with the evidence a root should have, so a person who does not know the
// database can choose by the numbers.
export function Roots({ g, act }: { g: NonNullable<Understand["graph"]>; act: (b: Record<string, any>) => void }) {
  return <Panel title="Roots" right={<span className="muted small">the patient and visit keys: Classify and the patient tree start from them</span>}>
    {(["patient", "visit"] as const).map((which) => <RootCompare key={which} which={which} g={g} act={act} />)}
  </Panel>;
}

type Check = { label: string; hint: string; value: (t: UTable) => string; ok: (t: UTable) => boolean | null };

function RootCompare({ which, g, act }: { which: "patient" | "visit"; g: NonNullable<Understand["graph"]>; act: (b: Record<string, any>) => void }) {
  const r = g.roots[which];
  const byKey = Object.fromEntries(g.tables.map((t) => [t.key, t]));
  const seen = new Set<string>();
  const cands = [r.current, ...r.suggested].filter((c): c is URoot => !!c && !!byKey[c.table] && !seen.has(c.table) && !!seen.add(c.table));
  const patient = g.roots.patient.current?.table;
  const pt = patient ? byKey[patient] : undefined;
  // a candidate and its twins (the same rows in another table, folded by the server): one thing
  const group: Record<string, string[]> = Object.fromEntries(cands.map((c) => [c.table, [c.table, ...((c.table === r.current?.table ? r.twins : c.twins) || [])]]));
  const keys = new Set(Object.values(group).flat());
  const patientKeys = new Set([patient, ...(g.roots.patient.twins || [])].filter(Boolean) as string[]);
  // what a table points to, without itself and its copies in other schemas (the same table name)
  const parents = (t: UTable) => t.parents.filter((p) => p !== t.key && short(p) !== t.table);
  // a patient may point to code lists and small reference tables (its organisation, its site): at most a tenth of its rows
  const reference = (t: UTable, p: string) => byKey[p]?.role === "lookup" || (byKey[p]?.rows != null && t.rows != null && byKey[p].rows! <= Math.max(1000, t.rows / 10));
  const lookups = (t: UTable) => parents(t).filter((p) => !reference(t, p));
  const details = (t: UTable) => [...new Set([...mine(t)].flatMap((k) => parents(byKey[k] || t)))].filter((p) => keys.has(p) && !mine(t).has(p) && !(which === "visit" && isPatient(p)));
  const isPatient = (p: string) => !!pt && (patientKeys.has(p) || short(p) === pt.table);
  const mine = (t: UTable) => new Set(group[t.key] || [t.key]);
  const pointing = (t: UTable) => new Set([...mine(t)].flatMap((k) => byKey[k]?.children || []).filter((k) => !mine(t).has(k)));
  const rows = (t: UTable) => t.rows == null ? "?" : num(t.rows);
  const maxIn = Math.max(0, ...cands.map((c) => pointing(byKey[c.table]).size));
  const checks: Check[] = which === "patient" ? [
    { label: "person columns", hint: "a patient table holds names, phones, ZIP codes, birth dates: 2 or more",
      value: (t) => `${t.person.length}`, ok: (t) => t.person.length >= 2 },
    { label: "points to", hint: "a patient table points nowhere, or only to code lists and small reference tables (its organisation, its site: at most a tenth of its rows)",
      value: (t) => lookups(t).length ? lookups(t).map(short).slice(0, 3).join(", ") + (lookups(t).length > 3 ? ", …" : "")
        : parents(t).length ? `only small tables: ${parents(t).map(short).slice(0, 3).join(", ")}${parents(t).length > 3 ? ", …" : ""}` : "nothing",
      ok: (t) => lookups(t).length === 0 },
    { label: "tables pointing to it", hint: "most of the tables are about the patient: the most of the candidates",
      value: (t) => `${pointing(t).size} (reached by ${t.reach})`, ok: (t) => pointing(t).size > 0 && pointing(t).size === maxIn },
    { label: "rows", hint: "fewer than the visit table: a patient has many visits",
      value: rows, ok: (t) => { const v = g.roots.visit.current && byKey[g.roots.visit.current.table]; return t.rows == null || !v || v.rows == null ? null : t.rows <= v.rows; } },
  ] : [
    { label: "points to the patient", hint: "a visit belongs to a patient: it points to the patient root",
      value: (t) => pt ? ([...mine(t)].some((k) => parents(byKey[k] || t).some(isPatient)) ? "yes" : "no") : "no patient root",
      ok: (t) => [...mine(t)].some((k) => parents(byKey[k] || t).some(isPatient)) },
    { label: "a detail of another candidate", hint: "a table that points to another candidate is a detail of it (billing, procedures of a visit)",
      value: (t) => details(t).map(short).join(", ") || "no", ok: (t) => details(t).length === 0 },
    { label: "tables pointing to it", hint: "procedures, results, bills point to the visit: the most of the candidates",
      value: (t) => `${pointing(t).size}`, ok: (t) => pointing(t).size > 0 && pointing(t).size === maxIn },
    { label: "dates", hint: "a visit has a date",
      value: (t) => t.dates.length ? `${t.dates.length}: ${t.dates.slice(0, 2).join(", ")}${t.dates.length > 2 ? ", …" : ""}` : "none", ok: (t) => t.dates.length > 0 },
    { label: "rows", hint: "more than the patient table: a patient has many visits",
      value: rows, ok: (t) => t.rows == null || !pt || pt.rows == null ? null : t.rows >= pt.rows },
  ];
  const score = (t: UTable) => checks.filter((c) => c.ok(t) === true).length;
  const mark = (v: boolean | null) => v === null ? <span className="muted">·</span> : v ? <span className="okmark">✓</span> : <span className="nomark">✗</span>;
  return <div className="root">
    <div><b>{which}</b>: {r.current ? <><b>{short(r.current.table)}</b>{r.current.column ? `.${r.current.column}` : ""} <span className="muted small">
      {r.chosen ? "chosen by you" : "suggested, not confirmed (Classify uses it all the same)"}</span></> : <span className="muted">none found</span>}
      {r.chosen && <> <button className="btn small" onClick={() => act({ action: "root", which, table: null })}>back to the suggestion</button></>}</div>
    {cands.length > 0 && <div className="scrollx"><table className="grid rootcmp" style={{ minWidth: 260 + 220 * cands.length }}>
      <thead><tr><th>what a {which} root has</th>{cands.map((c) => <th key={c.table} className={c.table === r.current?.table ? "cur" : ""}>
        <div className="cand"><span>schema</span>{c.table.split(".").slice(-2)[0]}<span>table</span><b>{short(c.table)}</b><span>column</span>{c.column || "–"}
          {group[c.table].length > 1 && <><span>same rows</span><span className="twin" title={`one ${which} in two tables: a column that points to either is the ${which} key`}>
            {group[c.table].slice(1).map(short).join(", ")}</span></>}</div>
        <div className="small muted">{score(byKey[c.table])} of {checks.length} ✓</div></th>)}</tr></thead>
      <tbody>{checks.map((ch) => <tr key={ch.label}><td title={ch.hint}>{ch.label}<div className="small muted">{ch.hint}</div></td>
        {cands.map((c) => { const t = byKey[c.table]; return <td key={c.table} className={c.table === r.current?.table ? "cur" : ""}>{mark(ch.ok(t))} {ch.value(t)}</td>; })}</tr>)}
        <tr><td />{cands.map((c) => <td key={c.table} className={c.table === r.current?.table ? "cur" : ""}>
          {c.table === r.current?.table
            ? (r.chosen ? <span className="muted small">in use</span> : <button className="btn small primary" onClick={() => act({ action: "root", which, table: c.table, column: c.column })}>Confirm</button>)
            : <button className="btn small" onClick={() => act({ action: "root", which, table: c.table, column: c.column })}>Use this one</button>}</td>)}</tr>
      </tbody></table></div>}
  </div>;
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
    { key: "relations", label: "Find relations", done: !!d.made, what: d.made ? `${num(d.stats.tested)} value tests${d.stats.views ? ` · ${num(d.stats.views.pairs)} joins from ${num(d.stats.views.parsed)} views` : ""} · of ${d.made}` : "which column points to which" },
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
