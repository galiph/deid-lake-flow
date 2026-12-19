// Survey: what the role sees, before anything is known (not even the names of the databases): databases and
// schemas with the number of tables, views, rows and bytes. Tick the schemas to work on and save them as the scope;
// Discover and Profile then read only those. Once a scope is saved the panel shows only the scope; "Change scope"
// opens the survey again.
import { Fragment, useEffect, useMemo, useState } from "react";
import { api, type SurveyRow, type Understand } from "../api";
import { Panel } from "./ui";
import { num } from "../util";

const size = (b: number | null) => b === null || b === undefined ? "–" : b >= 2 ** 40 ? `${(b / 2 ** 40).toFixed(1)} TB`
  : b >= 2 ** 30 ? `${(b / 2 ** 30).toFixed(1)} GB` : b >= 2 ** 20 ? `${(b / 2 ** 20).toFixed(0)} MB` : `${Math.round(b / 1024)} KB`;
const key = (r: SurveyRow) => `${r.database}.${r.schema}`.toUpperCase();

export function Survey({ d, busy, start, toast, reload }: { d: Understand; busy: boolean; start: () => void;
  toast: (m: string, k?: "ok" | "err" | "") => void; reload: () => void }) {
  const rows = d.survey?.rows || [];
  const saved = useMemo(() => Object.fromEntries(Object.entries(d.scope || {}).map(([k, v]) => [k.toUpperCase(), v || []])), [d.scope]);
  const [pick, setPick] = useState<Record<string, boolean>>({});
  const [openDb, setOpenDb] = useState<Record<string, boolean>>({});
  const [q, setQ] = useState("");
  const [editing, setEditing] = useState(false);
  useEffect(() => { setPick(Object.fromEntries(Object.keys(saved).map((k) => [k, true]))); }, [saved]);
  const dbs = useMemo(() => {
    const m = new Map<string, SurveyRow[]>();
    rows.forEach((r) => m.set(r.database, [...(m.get(r.database) || []), r]));
    return [...m.entries()].filter(([db, rs]) => !q || db.toLowerCase().includes(q.toLowerCase())
      || rs.some((r) => (r.schema || "").toLowerCase().includes(q.toLowerCase())));
  }, [rows, q]);
  const chosen = Object.keys(pick).filter((k) => pick[k]);
  const changed = chosen.length !== Object.keys(saved).length || chosen.some((k) => !(k in saved));
  const sum = (rs: SurveyRow[], f: (r: SurveyRow) => number | null) =>      // null when nothing is known
    rs.some((r) => f(r) !== null && f(r) !== undefined) ? rs.reduce((a, r) => a + (f(r) || 0), 0) : null;
  const save = async () => {
    try {
      await api.setScope(Object.fromEntries(chosen.map((k) => [k, saved[k] || []])));
      toast(chosen.length ? `scope: ${chosen.length} schemas` : "scope: everything the role sees", "ok"); setEditing(false); reload();
    } catch (e: any) { toast(e.message, "err"); }
  };
  const inScope = rows.filter((r) => !r.error && r.schema && key(r) in saved);
  if (d.survey && Object.keys(saved).length && !editing) {
    const missing = Object.keys(saved).filter((k) => !rows.some((r) => key(r) === k));
    return (
      <Panel title="1 · Scope" right={<>
        <span className="muted small">survey of {d.survey.made}</span>
        <button className="btn" onClick={() => setEditing(true)}>Change scope</button></>}>
        <div className="survtop"><span><b>{Object.keys(saved).length} schemas</b> · {num(sum(inScope, (r) => r.tables) ?? 0)} tables · {num(sum(inScope, (r) => r.views) ?? 0)} views
          · {num(sum(inScope, (r) => r.rows))} rows · {size(sum(inScope, (r) => r.bytes))}</span></div>
        <div className="scopechips">{Object.keys(saved).sort().map((k) => <span key={k} className="chip gray">{k}{saved[k].length ? ` (${saved[k].length} tables)` : ""}</span>)}</div>
        {missing.length > 0 && <div className="weak small">Not in the last survey: {missing.join(", ")}</div>}
      </Panel>
    );
  }
  return (
    <Panel title="1 · What can we see?" right={<>
      {d.survey && <span className="muted small">survey of {d.survey.made}</span>}
      {editing && <button className="btn" onClick={() => { setEditing(false); setPick(Object.fromEntries(Object.keys(saved).map((k) => [k, true]))); }}>Close</button>}
      <button className={`btn ${d.survey ? "" : "primary"}`} disabled={busy || !d.source.ready} onClick={start}>{busy ? "surveying…" : d.survey ? "Survey again" : "Survey"}</button></>}>
      {!d.survey ? <p className="muted">Start here. Survey lists the databases and schemas this connection can see, with how many tables, views
        and rows each holds: names and counts only, no table data. Then tick the schemas to look into.</p> : <>
        <div className="survtop">
          <span>{dbs.length} databases · {rows.filter((r) => !r.error).length} schemas · {num(sum(rows, (r) => r.tables) ?? 0)} tables · {num(sum(rows, (r) => r.views) ?? 0)} views</span>
          <span className="grow" />
          <input placeholder="filter database or schema" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <table className="grid small survey"><thead><tr><th /><th>database / schema</th><th>tables</th><th>views</th><th>rows</th><th>size</th></tr></thead>
          <tbody>{dbs.map(([db, rs]) => {
            const ok = rs.filter((r) => !r.error && r.schema);
            const all = ok.length > 0 && ok.every((r) => pick[key(r)]);
            const some = ok.some((r) => pick[key(r)]);
            const isOpen = openDb[db] ?? (dbs.length <= 3 || some || !!q);
            return <Fragment key={db}>
              <tr className="survdb">
                <td><input type="checkbox" checked={all} ref={(el) => { if (el) el.indeterminate = some && !all; }} disabled={!ok.length}
                  onChange={() => setPick({ ...pick, ...Object.fromEntries(ok.map((r) => [key(r), !all])) })} /></td>
                <td><a onClick={() => setOpenDb({ ...openDb, [db]: !isOpen })}>{isOpen ? "▾" : "▸"} <b>{db}</b></a>
                  {rs[0].error ? <span className="weak"> no access: {rs[0].error}</span> : <span className="muted"> {ok.length} schemas</span>}</td>
                <td>{num(sum(ok, (r) => r.tables))}</td><td>{num(sum(ok, (r) => r.views))}</td>
                <td>{num(sum(ok, (r) => r.rows))}</td><td>{size(sum(ok, (r) => r.bytes))}</td>
              </tr>
              {isOpen && ok.map((r) => <tr key={key(r)} className={pick[key(r)] ? "on" : ""}>
                <td><input type="checkbox" checked={!!pick[key(r)]} onChange={() => setPick({ ...pick, [key(r)]: !pick[key(r)] })} /></td>
                <td className="survschema">{r.schema}{saved[key(r)]?.length ? <span className="muted"> ({saved[key(r)].length} tables chosen in config.yaml)</span> : null}</td>
                <td>{num(r.tables)}</td><td>{num(r.views)}</td><td>{num(r.rows)}</td><td>{size(r.bytes)}</td>
              </tr>)}
            </Fragment>;
          })}</tbody></table>
        <div className="rowbtns">
          <span className="muted small">{chosen.length ? `${chosen.length} schemas chosen` : "nothing chosen = everything the role sees"}</span>
          <span className="grow" />
          {changed && <button className="btn" onClick={() => setPick(Object.fromEntries(Object.keys(saved).map((k) => [k, true])))}>Undo</button>}
          <button className="btn primary" disabled={!changed} onClick={save}>Use as scope</button>
        </div>
      </>}
    </Panel>
  );
}
