// The run page: every stage of stages/ as a card with its settings form (stage.yaml) and a Start button; the stage's
// jobs below it.
import { Fragment, useEffect, useState } from "react";
import { api, type Field, type StageSpec } from "../api";
import { JobLine } from "../components/ui";
import { JobView } from "./jobs";
import { useApp } from "../util";

type Chosen = Record<string, string[]>;      // "DB.SCHEMA" -> [] (the whole schema) or the tables ticked

/** the scope's schemas and tables to tick; nothing ticked = the whole scope (the value is then "").
 *  A search box filters schemas and tables, the choice shows on top as chips with a × each, the list scrolls in a box. */
function ScopeChooser({ v, set }: { v: any; set: (v: any) => void }) {
  const [d, setD] = useState<Awaited<ReturnType<typeof api.scopeTables>> | null>(null);
  const [open, setOpen] = useState<string | null>(null);
  const [q, setQ] = useState("");
  useEffect(() => { api.scopeTables().then(setD).catch(() => setD({ schemas: [], discovered: false })); }, []);
  const picked: Chosen = v && typeof v === "object" ? v : {};
  const put = (p: Chosen) => set(Object.keys(p).length ? p : "");
  const n = Object.keys(picked).length;
  if (!d) return <div className="muted small">loading the scope…</div>;
  if (!d.schemas.length) return <div className="muted small">No scope saved: the job works on everything. Choose the scope on the <a href="#/understand">Understand</a> page.</div>;
  const tablesOf = (s: string) => (d.schemas.find((x) => x.schema === s)?.tables || []).map((t) => t.table);
  const toggleSchema = (s: string) => { const p = { ...picked }; if (s in p) delete p[s]; else p[s] = []; put(p); };
  const toggleTable = (s: string, t: string, all: string[]) => {
    const p = { ...picked };
    const cur = s in p ? (p[s].length ? p[s] : all) : [];
    const next = cur.includes(t) ? cur.filter((x) => x !== t) : [...cur, t];
    if (!next.length) delete p[s]; else p[s] = next.length === all.length ? [] : next.sort();
    put(p);
  };
  const Q = q.trim().toUpperCase();
  // a schema shows when its name matches (all its tables) or one of its tables matches (only those, opened)
  const rows = d.schemas.map(({ schema, tables }) => {
    const byName = !Q || schema.toUpperCase().includes(Q);
    const hits = Q ? tables.filter((t) => t.table.toUpperCase().includes(Q)) : [];
    return { schema, tables: byName ? tables : hits, show: byName || hits.length > 0, forced: !byName && hits.length > 0 };
  }).filter((r) => r.show);
  const chips: { key: string; label: string; drop: () => void }[] = [];
  for (const [s, ts] of Object.entries(picked)) {
    if (!ts.length) chips.push({ key: s, label: `${s} · all ${tablesOf(s).length || ""} tables`.replace("  ", " "), drop: () => toggleSchema(s) });
    else if (ts.length > 6) chips.push({ key: s, label: `${s} · ${ts.length} tables`, drop: () => toggleSchema(s) });
    else for (const t of ts) chips.push({ key: `${s}.${t}`, label: `${s}.${t}`, drop: () => toggleTable(s, t, tablesOf(s)) });
  }
  return (
    <div className="picker">
      <div className="chosenbar">
        {chips.length ? chips.map((c) => <span key={c.key} className="chip chosen">{c.label}<button title="remove" onClick={c.drop}>×</button></span>)
          : <span className="muted small">nothing chosen: the whole scope ({d.schemas.length} schemas) runs</span>}
        {n > 0 && <a className="small" onClick={() => put({})}>clear all</a>}
      </div>
      <input className="pickfind" placeholder={`find a schema or table (${d.schemas.length} schemas)`} value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="scrollbox pickbox">
        {!rows.length && <div className="muted small" style={{ padding: 8 }}>nothing matches “{q}”</div>}
        {rows.map(({ schema, tables, forced }) => {
          const all = tablesOf(schema);
          const mine = schema in picked ? (picked[schema].length ? picked[schema] : all) : [];
          const state = !mine.length ? "" : mine.length === all.length || !all.length ? "all" : "some";
          const isOpen = forced || open === schema;
          return (
            <div key={schema} className="pickschema">
              <div className="pickrow">
                <input type="checkbox" checked={state === "all"} ref={(e) => { if (e) e.indeterminate = state === "some"; }} onChange={() => toggleSchema(schema)} />
                <a onClick={() => setOpen(open === schema ? null : schema)}>{isOpen ? "▾" : "▸"} {schema}</a>
                <span className="muted small">{all.length ? `${state === "some" ? `${mine.length} of ` : ""}${all.length} tables${forced ? ` · ${tables.length} match` : ""}` : d.discovered ? "no tables found" : "tables known after Discover"}</span>
              </div>
              {isOpen && tables.length > 0 && <div className="picktables">
                {tables.map((t) => (
                  <label key={t.table} className="pickrow small"><input type="checkbox" checked={mine.includes(t.table)} onChange={() => toggleTable(schema, t.table, all)} />
                    {t.table}<span className="muted">{t.rows == null ? "" : `${t.rows.toLocaleString()} rows`}</span></label>))}
              </div>}
            </div>
          );
        })}
      </div>
    </div>
  );
}

type Info = { placeholder?: string; text?: string; actions?: { label: string; params: Record<string, any> }[] };

function FieldInput({ f, v, set, run, busy }: { f: Field; v: any; set: (v: any) => void; run?: (p: Record<string, any>) => void; busy?: boolean }) {
  const { jobs } = useApp();
  const [info, setInfo] = useState<Info>({});
  const done = (jobs || []).filter((j) => j.status !== "running").length;
  useEffect(() => { if (f.info) api.fieldInfo(f.info).then(setInfo).catch(() => setInfo({})); }, [f.info, done]);
  if (f.type === "scope") return <div className="field"><span>{f.label}</span><ScopeChooser v={v} set={set} /></div>;
  if (f.type === "bool") return <label className="check"><input type="checkbox" checked={!!v} onChange={(e) => set(e.target.checked)} /> {f.label}</label>;
  const input = f.type === "textarea" ? <textarea rows={f.rows || 3} value={v ?? ""} placeholder={info.placeholder || f.placeholder} onChange={(e) => set(e.target.value)} />
    : f.type === "select" ? <select value={v ?? ""} onChange={(e) => set(e.target.value)}>{(f.options || []).map((o) => <option key={o}>{o}</option>)}</select>
    : <input value={v ?? ""} placeholder={info.placeholder || f.placeholder} inputMode={f.type === "int" || f.type === "float" ? "decimal" : undefined}
        onChange={(e) => set(f.type === "int" ? (e.target.value === "" ? "" : parseInt(e.target.value) || 0) : f.type === "float" ? e.target.value : e.target.value)} />;
  return <label className="field"><span>{f.label}</span>{input}{f.help && <small className="muted">{f.help}</small>}
    {info.text && <small className="muted">{info.text}</small>}
    {run && (info.actions || []).length > 0 && <span className="row" style={{ marginTop: 4 }}>{info.actions!.map((a) =>
      <button key={a.label} type="button" className="btn small" disabled={busy} onClick={() => run(a.params)}>{a.label}</button>)}</span>}</label>;
}

export function StageCard({ k, s, focus, n, group }: { k: string; s: StageSpec; focus: boolean; n: number; group?: string }) {
  const [shown, setShown] = useState<string | null>(null);
  const [about, setAbout] = useState(false);
  const { jobs, reloadJobs, toast, cfg } = useApp();
  const [P, setP] = useState<Record<string, any>>(() => Object.fromEntries(s.fields.map((f) => [f.key, f.default ?? ""])));
  const mine = (jobs || []).filter((j) => j.step === k && (j.pipeline || "default") === (cfg?.pipeline || "default"));
  const running = mine.some((j) => j.status === "running");
  const start = async (extra: Record<string, any> = {}) => {
    try { await api.start(k, { ...P, ...extra }); toast(`${s.label} started`, "ok"); reloadJobs(); } catch (e: any) { toast(e.message, "err"); }
  };
  const needs = [s.snowflake && cfg && !cfg.connection.names.length ? "Snowflake settings" : "", s.spark && cfg && !cfg.license.present ? "the licence" : ""].filter(Boolean);
  return (
    <section id={`stage-${k}`} className={`panel stage ${focus ? "focus" : ""}`}>
      <header><span className="stepno">{n}</span><h3>{s.icon} {s.label}</h3>
        <button type="button" className={`infobtn ${about ? "on" : ""}`} title={s.blurb} onClick={() => setAbout(!about)}>i</button>{group && <span className="tag gray">{group}</span>}{s.optional && <span className="tag">optional</span>}{s.snowflake && <span className="tag">Snowflake</span>}{s.spark && <span className="tag">Spark NLP</span>}<span className="grow" />
        <button className="btn primary" disabled={running} onClick={() => start()}>{running ? "running…" : "Start"}</button></header>
      <div className="body">
        {about && <p className="blurb">{s.blurb}</p>}
        {needs.length > 0 && <p className="warn small">needs {needs.join(" and ")}: <a href="#/config">Config</a></p>}
        <div className="form">{s.fields.map((f) => <FieldInput key={f.key} f={f} v={P[f.key]} set={(v) => setP({ ...P, [f.key]: v })} run={start} busy={running} />)}</div>
        {mine.slice(0, 3).map((j) => <Fragment key={j.name}>
          <JobLine j={j} open={shown === j.name} onOpen={() => setShown(shown === j.name ? null : j.name)} />
          {shown === j.name && <JobView name={j.name} inline />}
        </Fragment>)}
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
      <div className="flow">{(cfg.flow || cfg.groups.flatMap((g) => g.stages)).map((k, i) =>
        <StageCard key={k} k={k} s={cfg.stages[k]} focus={k === stage} n={i + 1}
          group={cfg.groups.find((g) => g.key === cfg.stages[k].group)?.label} />)}</div>
    </div>
  );
}
