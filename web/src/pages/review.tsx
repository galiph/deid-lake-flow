// The review page: decide the deid entity of every column name. Left: the tables. Middle: the column names of the
// chosen table, schema or all tables, by tab. Right: the chosen column with its values (head, tail, longest, shapes)
// and one line per table. A decision is made per column name and holds in every table, unless a table or schema is
// chosen: then it goes to those tables only. Ported from the original tool's review app.
import { useCallback, useEffect, useMemo, useState } from "react";
import { api, type Detail, type Guard, type Item, type Items, type TableRef } from "../api";
import { Chip, Meter } from "../components/ui";
import { HUE, num, useApp } from "../util";

const QUICK: [string, string][] = [["ok", "o"], ["none", "n"], ["id", "i"], ["masked", "m"], ["name", "a"], ["timestamp", "t"], ["phone", "h"], ["free_text", "f"]];
// the state of a column's decision; conflicts, approvals, the model and run problems are filters (FACETS, "show only")
// "empty": to decide, but every table of the column has no rows in this copy: nothing to look at here; the run on the
// real data decides them (kept apart so the To decide list holds what can be decided now)
const TABS: [string, string][] = [["todo", "To decide"], ["empty", "Empty in this copy"], ["done", "Decided"], ["auto", "Automatic"], ["all", "All"]];
const FROM: Record<string, string> = { approval: "approved", decision: "your decision", table: "this table only", gold: "hand-made map", model: "model", rules: "rules" };
const EVIDENCE: Record<string, string> = { values: "values seen", masked: "masked in this copy", partly: "partly masked", empty: "no values", "": "not known", unknown: "not profiled" };
const ISSUE: Record<string, string> = {
  related: "Related columns (the same key in other tables) have another entity.",
  approval: "Some tables keep an approval with another entity than your decision; the approval wins. Keep the approvals, or use your decision.",
  mixed: "Warning, not a conflict: this name is approved with different entities in different tables.",
  rules: "Your decision or approval says not PHI, but the value rules propose PHI: the check stops deid (BLOCK) on it, or only warns if you approve it as not PHI.",
  rules_ok: "The value rules propose PHI here, but you approved it as not PHI: the check only warns.",
  ok: "Decided ok (accept the proposal), but the proposal is not the same in every table: decide it with an entity.",
};
/** a handle on the right edge of a pane: drag it to change the pane's width */
function Grip({ onDrag }: { onDrag: (dx: number) => void }) {
  const down = (e: React.PointerEvent) => {
    e.preventDefault();
    let x = e.clientX;
    const move = (m: PointerEvent) => { onDrag(m.clientX - x); x = m.clientX; };
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); document.body.classList.remove("dragging"); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); document.body.classList.add("dragging");
  };
  return <div className="grip" onPointerDown={down} title="drag to change the width" />;
}

// PHI Guard: the share of the values the profile saw that it suspects to hold PHI
const phiShare = (g: Guard) => g[0] / Math.max(1, g[1]);
const PHI_BANDS = ["50% or more", "20-50%", "under 20%", "0%"];
const phiBand = (g: Guard) => { const s = phiShare(g); return PHI_BANDS[s >= 0.5 ? 0 : s >= 0.2 ? 1 : s ? 2 : 3]; };
const phiWords = (g: Guard) => `suspects ${num(g[0])} of ${num(g[1])} values` + (g[3] ? `; ${num(g[2])} of the ${num(g[3])} rare ones (in at most 2 rows)` : "; none of the values is rare");
/** the table (of those in view) where PHI Guard found the highest share, or null when it was not asked there */
const phiTop = (it: Item, inView: (id: number) => boolean) => {
  let top: { g: Guard; id: number } | null = null;
  it.tables.forEach((id, i) => {
    const g = it.guard?.[i];
    if (g && inView(id) && (!top || phiShare(g) > phiShare(top.g) || (phiShare(g) === phiShare(top.g) && g[1] > top.g[1]))) top = { g, id };
  });
  return top as { g: Guard; id: number } | null;
};

const tkey = (t: TableRef) => `${t.database}.${t.schema}.${t.table}`;
const skey = (t: TableRef) => `${t.database}.${t.schema}`;

function useHashState(): [number | null, string, (t: number | null, col: string) => void] {
  const read = () => { const [, , t, c] = location.hash.split("/"); return [/^\d+$/.test(t || "") ? +t : null, decodeURIComponent(c || "")] as [number | null, string]; };
  const [s, setS] = useState(read);
  useEffect(() => { const f = () => setS(read()); window.addEventListener("hashchange", f); return () => window.removeEventListener("hashchange", f); }, []);
  const go = useCallback((t: number | null, col: string) => { location.hash = `#/review/${t === null ? "all" : t}/${encodeURIComponent(col)}`; }, []);
  return [s[0], s[1], go];
}

export function ReviewPage() {
  const { toast, go: goPage } = useApp();
  const [data, setData] = useState<Items | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [table, column, go] = useHashState();
  const [schema, setSchema] = useState(localStorage.getItem("deidlake.schema") || "");
  const [tab, setTab] = useState("todo");
  const [q, setQ] = useState("");
  const [filterOpen, setFilterOpen] = useState(false);
  // the widths of the tables and the columns lists, dragged by the grip on their right edge; kept in this browser
  const [widths, setWidths] = useState<number[]>(() => { try { const w = JSON.parse(localStorage.getItem("deidlake.reviewWidths") || ""); return Array.isArray(w) && w.length === 2 ? w : [260, 340]; } catch { return [260, 340]; } });
  const resize = (i: number, dx: number) => setWidths((w) => {
    const n = [...w]; n[i] = Math.max(160, Math.min(900, n[i] + dx));
    localStorage.setItem("deidlake.reviewWidths", JSON.stringify(n)); return n;
  });
  const [f, setF] = useState<Record<string, string>>(() => { try { return JSON.parse(localStorage.getItem("deidlake.filters") || "{}"); } catch { return {}; } });
  const setFilter = (k: string, v: string) => { const n = { ...f, [k]: v }; if (!v) delete n[k]; setF(n); localStorage.setItem("deidlake.filters", JSON.stringify(n)); };
  const [tq, setTq] = useState("");
  const [picks, setPicks] = useState<Set<string>>(new Set());
  const [detail, setDetail] = useState<Detail | null>(null);
  const [msg, setMsg] = useState("");

  const load = useCallback(() => api.items().then((d) => { setData(d); setErr(null); }).catch((e) => setErr(e.message)), []);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { localStorage.setItem("deidlake.schema", schema); }, [schema]);

  const tables = data?.tables || [];
  const items = data?.items || [];
  const inSchema = (id: number) => !schema || (tables[id] && skey(tables[id]) === schema);
  const inView = (id: number) => (table === null ? inSchema(id) : id === table);
  const mine = (it: Item) => (schema ? it.tables.filter(inSchema) : it.tables);
  const every = (it: Item, list: number[]) => mine(it).length > 0 && mine(it).every((t) => list.includes(t));
  const final = (it: Item) => (it.decision ? (it.decision === "ok" ? it.proposed : it.decision) : it.status === "auto" ? it.proposed : null);
  const unsettled = (it: Item) => !it.decision || it.by === "model";
  const golden = (it: Item) => unsettled(it) && (table === null ? every(it, it.gold_tables) : it.gold_tables.includes(table));
  const approved = (it: Item) => !!it.approved_tables && (table === null ? every(it, it.approved_tables) : it.approved_tables.includes(table));
  const allSet = (it: Item) => { const ids = it.tables.filter(inView); return ids.length > 0 && ids.every((id) => (it.now_as || {})[id] != null); };
  const todo = (it: Item) => it.status === "review" && !it.decision && !golden(it) && !approved(it) && !allSet(it);
  const kind = (it: Item) => (approved(it) ? "ok" : todo(it) ? "todo" : golden(it) || it.decision || (it.status === "review" && allSet(it)) ? "done" : "auto");
  const byModel = (it: Item) => !!it.decision && it.by === "model";
  const entity = (it: Item) => {
    const n: Record<string, number> = {};
    for (const [id, e] of Object.entries(it.now_as || {})) if (e !== null && inView(+id)) n[e] = (n[e] || 0) + 1;
    const top = Object.entries(n).sort((a, b) => b[1] - a[1])[0];
    return top ? top[0] : approved(it) ? it.approved : final(it);
  };
  const inTable = (it: Item) => (table === null ? mine(it).length > 0 : it.tables.includes(table));
  // the last Run of a table on the Tables page (map, check, deid, compare, verify) found a problem with this column
  const runProblem = (it: Item) => (it.run_problem || []).find((p, i) => p && inView(it.tables[i])) || "";
  const emptyOnly = (it: Item) => { const ev = inViewOf(it, it.evidence); return ev.length > 0 && ev.every((e) => e === "empty"); };
  const tabOf = (it: Item) => { const k = kind(it); return k === "ok" ? "done" : k === "todo" && emptyOnly(it) ? "empty" : k; };
  const inTab = (it: Item) => tab === "all" || tabOf(it) === tab;
  // the filters above the list (as in the first app): per table values count in the tables in view
  const inViewOf = <T,>(it: Item, list: T[]) => it.tables.map((id, i) => [id, list[i]] as [number, T]).filter(([id]) => inView(id)).map(([, v]) => v);
  const FACETS: { key: string; label: string; of: (it: Item) => string[]; vals?: string[] }[] = [
    { key: "proposal", label: "rules propose", of: (it) => [...new Set(it.tables.filter(inView).map((id) => it.proposals[id] || "none"))] },
    { key: "now", label: "entity now", of: (it) => [entity(it) || "undecided"] },
    { key: "seen", label: "profile saw", of: (it) => [...new Set(inViewOf(it, it.evidence).map((e) => EVIDENCE[e] ?? (e || "not known")))] },
    { key: "phi", label: "PHI Guard", of: (it) => { const p = phiTop(it, inView); return p ? [phiBand(p.g)] : []; }, vals: PHI_BANDS },
    { key: "llm", label: "language model", of: (it) => { const e = it.suggest?.llm?.entity; if (!e) return [];
        return [e, it.tables.filter(inView).every((id) => (it.proposals[id] || "none") === e) ? "agrees with the rules" : "differs from the rules"]; } },
    { key: "source", label: "why", of: (it) => [it.source || "–"] },
    { key: "type", label: "data type", of: (it) => [it.type] },
    { key: "only", label: "show only", of: (it) => [it.conflict ? "conflicts" : "", approved(it) ? "approved" : "", byModel(it) && !approved(it) ? "decided by the model" : "",
        runProblem(it) ? "a run problem" : "", inViewOf(it, it.outliers).some((n) => n > 0) ? "odd values in the tail" : ""].filter(Boolean) },
  ];
  const active = FACETS.filter((x) => f[x.key]);
  const clearFilters = () => { const n: Record<string, string> = f.order ? { order: f.order } : {}; setF(n); localStorage.setItem("deidlake.filters", JSON.stringify(n)); };
  const passes = (it: Item, skip?: string) => FACETS.every((x) => x.key === skip || !f[x.key] || x.of(it).includes(f[x.key]));
  const ORDERS: Record<string, (a: Item, b: Item) => number> = {
    reason: () => 0,
    name: (a, b) => a.column.localeCompare(b.column),
    tables: (a, b) => mine(b).length - mine(a).length,
    distinct: (a, b) => (b.distinct || 0) - (a.distinct || 0),
    phi: (a, b) => { const p = phiTop(a, inView), q2 = phiTop(b, inView); return (q2 ? phiShare(q2.g) : -2) - (p ? phiShare(p.g) : -2) || (q2 ? q2.g[0] : 0) - (p ? p.g[0] : 0); },
  };
  const shown = items.filter((it) => inTable(it) && passes(it) && (!q || it.column.toUpperCase().includes(q.toUpperCase())) && (it.column === column || inTab(it)))
    .sort(ORDERS[f.order || "reason"] || ORDERS.reason);
  const current = items.find((it) => it.column === column && inTable(it)) || null;
  const scope = table !== null && tables[table] ? tkey(tables[table]) : schema;

  // no column chosen (or not in this table): the first one to decide
  useEffect(() => {
    if (!data || current) return;
    const first = shown.find(todo) || shown[0];
    if (first) go(table, first.column);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data, table, column, tab, schema]);
  useEffect(() => {
    setDetail(null);
    if (current) api.detail(current.column, scope).then(setDetail).catch((e) => setMsg(e.message));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [current?.column, scope, data]);

  const after = async (p: Promise<{ message: string }>, next?: string) => {
    try { const r = await p; setMsg(r.message); await load(); if (next) go(table, next); } catch (e: any) { setMsg(e.message); toast(e.message, "err"); }
  };
  const scopeTables = () => (table !== null ? [tkey(tables[table])] : schema ? tables.filter((_, id) => inSchema(id)).map(tkey) : null);
  const decide = (decision: string) => {
    if (!current) return;
    const it = current, i = shown.indexOf(it);
    const next = decision && it.status === "review" ? (shown.slice(i + 1).find(todo) || shown.find((x) => x !== it && todo(x)))?.column : undefined;
    const t = scopeTables();
    if (t) return after(api.act({ action: "decide_tables", column: it.column, tables: t, decision }), next);
    return after(api.act({ action: "decide", column: it.column, decision: decision === "ok" ? it.proposed || "none" : decision }), next);
  };
  const approve = (columns: string[], undo = false, everywhere = false) => {
    const t = everywhere ? null : table !== null ? tkey(tables[table]) : schema ? tables.filter((_, id) => inSchema(id)).map(tkey) : null;
    const i = current ? shown.indexOf(current) : -1;
    const next = !undo && columns.length === 1 ? shown.slice(i + 1).find((x) => !columns.includes(x.column))?.column : undefined;
    return after(api.act({ action: "approve", columns, table: t, undo }), next);
  };

  // keys: o n i m a t h f = decide, p = approve, ↑ ↓ = column, ← → = table of this column
  useEffect(() => {
    const f = (e: KeyboardEvent) => {
      if (e.metaKey || e.ctrlKey || e.altKey || !current) return;
      const tag = (e.target as HTMLElement).tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      const quick = QUICK.find(([, k]) => k === e.key);
      if (quick) { e.preventDefault(); decide(quick[0]); return; }
      const i = shown.indexOf(current);
      if (e.key === "ArrowDown" && shown[i + 1]) { e.preventDefault(); go(table, shown[i + 1].column); }
      else if (e.key === "ArrowUp" && shown[i - 1]) { e.preventDefault(); go(table, shown[i - 1].column); }
      else if (e.key === "p") { e.preventDefault(); approve([current.column], approved(current)); }
      else if (e.key === "Escape") setPicks(new Set());
      else if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
        const ids = [...new Set(current.tables)].filter(inSchema), j = (table === null ? -1 : ids.indexOf(table)) + (e.key === "ArrowRight" ? 1 : -1);
        if (j >= -1 && j < ids.length) { e.preventDefault(); go(j === -1 ? null : ids[j], current.column); }
      }
    };
    window.addEventListener("keydown", f);
    return () => window.removeEventListener("keydown", f);
  });

  // ---- the tables (left)
  const stat = useMemo(() => {
    const s = tables.map(() => [0, 0]);
    for (const it of items) { const ok = new Set(it.approved_tables); for (const t of it.tables) { s[t][1]++; if (ok.has(t)) s[t][0]++; } }
    return s;
  }, [data]);
  const schemas = [...new Set(tables.map(skey))].sort();
  const review = items.filter((it) => it.status === "review");
  const decided = review.filter((it) => !todo(it)).length;

  if (err) return <div className="page"><div className="empty err">Cannot read the review: {err}</div></div>;
  if (!data) return <div className="page"><div className="empty">Loading…</div></div>;
  if (data.empty) return (
    <div className="page"><div className="empty">
      No review yet: the work dir has no <code>mapping/mapping_review.csv</code>. On the <a href="#/run">Run</a> page: Discover, Profile, then Classify.
      <br />(Without a database: <code>python tools/make_demo.py</code> makes a fake work dir, then Classify.)
    </div></div>
  );

  let group = "";
  const tableRows = tables.map((t, id) => ({ t, id })).filter(({ t, id }) => inSchema(id) && (!tq || tkey(t).toUpperCase().includes(tq.toUpperCase())));
  const bulk = picks.size ? [...picks] : shown.filter((it) => !todo(it) && !approved(it)).map((it) => it.column);
  const where = table !== null ? "this table" : schema ? "this schema" : "every table";

  return (
    <div className="review">
      <div className="rhead">
        <b>{decided} / {review.length}</b><span className="muted">review columns decided</span>
        <Meter done={decided} total={review.length} />
        <span className="muted">{items.filter((it) => it.approved_tables.length === it.tables.length).length} of {items.length} column names approved everywhere</span>
        {data.waiting.length > 0 && <a className="muted" href="#/run" title={data.waiting.map(([t, w]) => `${t} (${w})`).join("\n")}>{data.waiting.length} table(s) of the list are not in the review</a>}
        <span className="grow" />
        <span className="msg">{msg}</span>
        <button className="btn" title="the deid map of every schema from the decisions and approvals" onClick={() => after(api.act({ action: "build_map" }))}>Build map</button>
        <button className="btn" onClick={() => goPage("#/tables")}>Tables →</button>
      </div>
      <div className="cols3" style={{ gridTemplateColumns: `${widths[0]}px ${widths[1]}px 1fr` }}>
        <div className="pane">
          <Grip onDrag={(dx) => resize(0, dx)} />
          <div className="tools">
            <select value={schema} onChange={(e) => { setSchema(e.target.value); go(null, column); }}>
              <option value="">all schemas ({tables.length} tables)</option>
              {schemas.map((s) => <option key={s} value={s}>{s.replace(".", " · ")}</option>)}
            </select>
            <input type="search" placeholder="search tables" value={tq} onChange={(e) => setTq(e.target.value)} />
          </div>
          <div className="list">
            <div className={`row trow ${table === null ? "pick" : ""}`} onClick={() => go(null, column)}>
              <div className="top"><b>{schema ? `All tables of ${schema.split(".")[1]}` : "All tables"}</b></div>
            </div>
            {tableRows.map(({ t, id }) => {
              const g = `${t.database} · ${t.schema}`, head = g !== group ? (group = g) : null;
              const [a, n] = stat[id] || [0, 0];
              return <div key={id}>
                {head && <h4>{head}</h4>}
                <div className={`row trow ${table === id ? "pick" : ""}`} onClick={() => go(id, column)} title={`${a} of ${n} columns approved`}>
                  <div className="top"><b>{t.table}</b><span className={`count ${a === n ? "done" : ""}`}>{a === n ? `✓ all ${n} approved` : `${n - a} of ${n} to approve`}</span></div>
                  <Meter done={a} total={n} />
                </div>
              </div>;
            })}
          </div>
        </div>
        <div className="pane">
          <Grip onDrag={(dx) => resize(1, dx)} />
          <div className="tools">
            <div className="searchrow">
              <input type="search" placeholder="search columns" value={q} onChange={(e) => setQ(e.target.value)} />
              <button className={`btn small ${filterOpen || active.length ? "on" : ""}`} onClick={() => setFilterOpen(!filterOpen)}>Filter{active.length ? ` (${active.length})` : ""} {filterOpen ? "▴" : "▾"}</button>
              <select className="ordersel" value={f.order || ""} onChange={(e) => setFilter("order", e.target.value)} title="the order of the list">
                <option value="">↕ reason</option><option value="name">↕ name</option><option value="tables">↕ most tables</option><option value="distinct">↕ most distinct</option><option value="phi">↕ most suspected</option>
              </select>
            </div>
            <div className="seg">{TABS.map(([k, label]) => {
              const n = items.filter((it) => inTable(it) && passes(it) && (k === "all" || tabOf(it) === k)).length;
              return <button key={k} className={tab === k ? "on" : ""} onClick={() => setTab(k)}>{label} {n}</button>;
            })}</div>
            {filterOpen && <div className="filterpanel">
              {FACETS.map((x) => {
                const counts: Record<string, number> = {};
                for (const it of items) if (inTable(it) && passes(it, x.key) && (it.column === column || inTab(it))) for (const v of x.of(it)) counts[v] = (counts[v] || 0) + 1;
                const vals = Object.entries(counts).sort((p, q2) => (x.vals ? x.vals.indexOf(p[0]) - x.vals.indexOf(q2[0]) : q2[1] - p[1]));
                if (!vals.length) return null;
                return <div key={x.key} className="facet"><span className="flabel">{x.label}</span>
                  <span className="fvals">{vals.map(([v, n]) => <button key={v} className={`fval ${f[x.key] === v ? "on" : ""}`}
                    onClick={() => setFilter(x.key, f[x.key] === v ? "" : v)}>{v} <span className="muted">{n}</span></button>)}</span></div>;
              })}
            </div>}
            {active.length > 0 && <div className="chosenbar">
              {active.map((x) => <span key={x.key} className="chip chosen">{x.label}: {f[x.key]}<button title="remove" onClick={() => setFilter(x.key, "")}>×</button></span>)}
              <a className="small" onClick={clearFilters}>clear</a>
            </div>}
          </div>
          {bulk.length > 0 && tab !== "todo" && tab !== "ok" || picks.size ? (
            <button className={`bulk ${picks.size ? "picking" : ""}`} onClick={() => confirm(`Approve ${bulk.length} column(s) in ${where}? They are final then.`) && approve(bulk).then(() => setPicks(new Set()))}>
              Approve the {bulk.length} {picks.size ? "picked" : "shown"} columns ({where}){picks.size ? " · Esc: unpick" : ""}
            </button>) : null}
          <div className="list">
            {!shown.length && <div className="empty">{tab === "todo" ? "Nothing left to decide here." : "No columns."}</div>}
            {shown.map((it) => {
              const e = entity(it), phi = phiTop(it, inView);
              return <div key={it.column} className={`row ${it === current ? "pick" : ""} ${picks.has(it.column) ? "picked" : ""}`}
                onClick={(ev) => {
                  if (ev.metaKey || ev.ctrlKey || ev.shiftKey) { const p = new Set(picks); p.has(it.column) ? p.delete(it.column) : p.add(it.column); setPicks(p); return; }
                  setPicks(new Set()); go(table, it.column);
                }}>
                <b>{it.column}
                  {it.conflict && <span className="weak">≠ {it.issues.find((k) => k !== "rules_ok" && k !== "mixed") || "related"}</span>}
                  {runProblem(it) && <span className="weak runbad" title={`the last Run on the Tables page: ${runProblem(it)}`}>{runProblem(it).split(": ")[0]}</span>}
                  {phi && <span className={`phi ${phiShare(phi.g) >= 0.2 ? "high" : ""}`} title={`PHI Guard ${phiWords(phi.g)}, in ${tables[phi.id].schema}.${tables[phi.id].table}`}>PHI {phi.g[0]}/{phi.g[1]}</span>}
                  <span className="count tcount">{it.tables.length} tbl · {it.distinct_floor ? "≥" : ""}{num(it.distinct)} distinct</span>
                </b>
                <Chip entity={todo(it) ? null : e} approved={approved(it)} todo={todo(it)} title={todo(it) ? `proposed: ${it.proposed}` : byModel(it) ? "decided by the model" : undefined} />
              </div>;
            })}
          </div>
        </div>
        <div className="pane detail">
          {current ? <DetailView it={current} runProblem={runProblem(current)} d={detail} tables={tables} entities={data.entities} table={table} schema={schema} inView={inView}
            approved={approved(current)} todo={todo(current)} entity={entity(current)} decide={decide} approve={approve}
            act={(b) => after(api.act({ ...b, column: current.column }))} open={(id) => go(id, current.column)} /> : <div className="empty">Choose a column.</div>}
        </div>
      </div>
    </div>
  );
}

function Values({ title, note, rows, empty, marks, lengths, suspects }: { suspects?: Set<string>; title: string; note: string; rows: any[] | null | undefined; empty?: string; marks?: Record<string, string>; lengths?: boolean }) {
  const text = (v: string) => (v === "" ? "(empty text)" : !v.trim() ? `(${v.length} blank${v.length > 1 ? "s" : ""})` : v);
  return (
    <div className="values">
      <h3>{title} <small>{note}</small></h3>
      {!rows ? <div className="muted">…</div> : !rows.length ? <div className="muted">{empty || "none"}</div> :
        <table><tbody>{rows.map((r, i) => (
          <tr key={i} className={marks && marks[r[0]] ? "odd" : ""} title={marks?.[r[0]]}>
            <td className="v">{text(String(r[0]))}{suspects?.has(String(r[0])) && <span className="phi high" title="PHI Guard suspects PHI in this value">PHI?</span>}</td><td className="n">{num(r[1])}</td>{lengths && <td className="n muted">{r[2]} ch</td>}
          </tr>))}</tbody></table>}
    </div>
  );
}

function DetailView({ it, runProblem, d, tables, entities, table, schema, inView, approved, todo, entity, decide, approve, act, open }: {
  it: Item; runProblem: string; d: Detail | null; tables: TableRef[]; entities: string[]; table: number | null; schema: string; inView: (id: number) => boolean;
  approved: boolean; todo: boolean; entity: string | null; decide: (e: string) => void; approve: (c: string[], undo?: boolean, everywhere?: boolean) => void;
  act: (b: Record<string, any>) => void; open: (id: number | null) => void;
}) {
  const ids = [...new Set(it.tables.filter(inView))];
  const tprop = table !== null ? it.proposals[table] || "none" : it.proposed;
  const props: Record<string, number> = {}, nows: Record<string, number> = {};
  for (const id of ids) { const p = it.proposals[id] || "none", n = it.now_as[id]; props[p] = (props[p] || 0) + 1; nows[n ?? "undecided"] = (nows[n ?? "undecided"] || 0) + 1; }
  const s = it.suggest || {}, phi = phiTop(it, inView);
  const suspects = new Set(d?.suspects || []);
  const guards = new Map(it.tables.map((id, i) => [id, it.guard?.[i] || null]));
  const where = table !== null ? `this table only (${tables[table].schema}.${tables[table].table})` : schema ? `the ${ids.length} table(s) of ${schema.split(".")[1]} only` : `every table (${it.tables.length})`;
  const idOf = (r: TableRef) => tables.findIndex((k) => tkey(k) === tkey(r));
  const odd: Record<string, string> = {};
  for (const r of d?.tables || []) for (const [v, , w] of (r.outliers?.values || []) as any[]) odd[String(v)] = String(w || "outlier");
  return (
    <div>
      <div className="title"><h2>{it.column}</h2><Chip entity={todo ? null : entity} approved={approved} todo={todo} /></div>
      <div className="meta">{it.type} · up to {num(it.distinct)} distinct · {it.tables.length} table(s) · {it.status === "review" ? "needs a decision" : "classified automatically"}</div>
      {it.comment && <div className="comment">{it.comment}</div>}
      {runProblem && <div className="weaknote runbad">The last Run on the <a href="#/tables">Tables</a> page: {runProblem}</div>}
      {it.issues.filter((k) => k !== "related" || it.conflict).map((k) => (
        <div key={k} className={k === "rules_ok" ? "meta" : "weaknote"}>{ISSUE[k] || k}
          {k === "approval" && <span> <button className="btn small" onClick={() => act({ action: "old_approvals", keep: true })}>Keep the approvals</button>
            <button className="btn small" onClick={() => act({ action: "old_approvals", keep: false })}>Use my decision</button></span>}
        </div>))}
      <div className="why"><span>{it.status === "review" ? "In review: " : "Automatic: "}{it.reason}</span><span>→ proposal</span><Chip entity={it.proposed} /></div>
      {phi && <div className="meta"><span className={`phi ${phiShare(phi.g) >= 0.2 ? "high" : ""}`}>PHI {phi.g[0]}/{phi.g[1]}</span> PHI Guard {phiWords(phi.g)}, in {tables[phi.id].schema}.{tables[phi.id].table}
        {ids.filter((id) => guards.get(id)).length > 1 ? " (the highest of its tables)" : ""}. They are marked <span className="phi high">PHI?</span> below. A hint only: it often suspects short codes and names of procedures.</div>}
      {(s.llm || s.learned || s.gold) && <div className="suggest">
        {s.gold && <span><span className="dim">earlier hand-made map</span> <Chip entity={s.gold.entity} onClick={() => decide(s.gold!.entity)} /></span>}
        {s.llm && <span><span className="dim">language model</span> <Chip entity={s.llm.entity} onClick={() => decide(s.llm!.entity)} /> <span className="dim">{Math.round(100 * s.llm.confidence)}% · {s.llm.reason}</span></span>}
        {s.learned && <span><span className="dim">learned from decisions</span> <Chip entity={s.learned.entity} onClick={() => decide(s.learned!.entity)} /> <span className="dim">{Math.round(100 * s.learned.p)}%</span></span>}
      </div>}
      {approved && <div className="meta">Approved: this is final. A new decision here removes the approval.</div>}
      <div className="scope">A decision goes to: {where}</div>
      <div className="pnow">
        <span className="plabel">{table !== null ? "proposal for this table" : "proposals"}</span>
        {Object.entries(props).map(([e, n]) => <span key={e}><Chip entity={e} onClick={() => decide(e)} title={`click: ${e}`} />{ids.length > 1 && <span className="count"> ×{n} </span>}</span>)}
        <span className="plabel">now</span>
        {Object.entries(nows).map(([e, n]) => <span key={e}><Chip entity={e === "undecided" ? null : e} />{ids.length > 1 && <span className="count"> ×{n} </span>}</span>)}
      </div>
      <div className="buttons">
        {QUICK.map(([name, key]) => {
          const e = name === "ok" ? tprop : name;
          return <button key={name} className={it.decision === name ? "on" : ""} style={HUE[e] !== undefined ? ({ "--h": HUE[e] } as any) : undefined} onClick={() => decide(name)}>
            {name === "ok" ? `ok = ${tprop}` : name}<kbd>{key}</kbd></button>;
        })}
        <select value="" onChange={(e) => e.target.value && decide(e.target.value)}>
          <option value="">other entity…</option>{entities.map((e) => <option key={e}>{e}</option>)}
        </select>
        <button className="gray" onClick={() => decide("")}>clear</button>
        {new Set(ids.map((id) => it.proposals[id])).size > 1 && <button className="gray" title="every table gets what the rules propose for it, as a decision for that table only"
          onClick={() => act({ action: "decide_proposals", tables: table !== null ? [tkey(tables[table])] : schema ? tables.filter((t) => `${t.database}.${t.schema}` === schema).map(tkey) : null })}>each table its proposal</button>}
        {approved ? <button className="gray" onClick={() => approve([it.column], true)}>remove approval<kbd>p</kbd></button>
          : !todo && <button className="approve" onClick={() => approve([it.column])}>approve ✓<kbd>p</kbd></button>}
        {(table !== null || schema) && it.tables.length > 1 && it.tables.length > it.approved_tables.length && !todo &&
          <button className="approve" onClick={() => approve([it.column], false, true)}>approve in all {it.tables.length} tables ✓</button>}
      </div>
      {d && <div className="meta">Head, Tail and Shapes: {table !== null ? "in this table only" : schema ? `in the ${d.scope[0]} table(s) of ${schema}` : `added up over all ${d.scope[1]} tables`}</div>}
      <div className="cols">
        <Values title="Head" suspects={suspects} note="most frequent values (null is not listed)" rows={d?.head} />
        <Values title="Tail" suspects={suspects} note={d && d.tail_tables[0] < d.tail_tables[1] ? `computed for ${d.tail_tables[0]} of ${d.tail_tables[1]} tables` : "least frequent values"} rows={d?.tail} marks={odd}
          empty={!d?.tail_tables[0] ? "not read: Profile reads it unless 'tail' is off on the Config page (run Profile again to add it)" : "nothing more: every value is in the head"} />
        {d && d.longest_tables[1] > 0 && <Values title="Longest" suspects={suspects} note="the longest values known" rows={d.longest} lengths
          marks={Object.fromEntries(d.longest.filter((r) => r[3]).map((r) => [r[0], r[3]]))} />}
      </div>
      {d && <>
        <h3>Shapes</h3>
        <div>{d.shapes.map(([sh, n]) => <span key={sh} className="shape">{sh.trim() === "" ? "(empty)" : sh} × {num(n)}</span>)}</div>
        <h3>Tables with this column <small>{it.approved_tables.length} of {it.tables.length} approved</small></h3>
        <div className="tablewrap"><table className="lines">
          <thead><tr>{["table", "type", "rows", "null %", "distinct", "seen", "values look like", ...(phi ? ["PHI Guard"] : []), "proposal", "now (decision)", "approved"].map((h) => <th key={h}>{h}</th>)}</tr></thead>
          <tbody>{d.tables.map((r) => {
            const id = idOf(r), done = it.approved_tables.includes(id), ae = it.approved_as[id] || it.approved || "none";
            return <tr key={tkey(r)} className={table === id ? "pick" : ""}>
              <td className="link" onClick={() => open(id)} title={(r.sample || []).map(([v, n]) => `${v} × ${n}`).join("\n") || "no values seen"}>{r.schema}.{r.table}</td>
              <td>{r.data_type}</td><td className="n">{num(r.rows)}</td><td className="n">{r.null_pct}</td>
              <td className="n">{+r.distinct ? num(r.distinct) : r.tail_n ? `≥${num(r.tail_n)}` : ""}</td>
              <td>{EVIDENCE[r.evidence] ?? r.evidence}</td>
              <td className="mono" title={r.example ? `most frequent value: ${r.example}` : undefined}>{(r.looks || []).map(([sh, p]) => `${sh.trim() === "" ? "(empty)" : sh} ${p}%`).join(" · ")}</td>
              {phi && <td title={guards.get(id) ? phiWords(guards.get(id)!) : "not asked"}>{guards.get(id) ? `${guards.get(id)![0]}/${guards.get(id)![1]}` : ""}</td>}
              <td><Chip entity={r.proposed || "none"} title={`${r.reason}\nclick: ${r.proposed || "none"} for this table only`} onClick={() => act({ action: "decide_table", table: tkey(r), decision: r.proposed || "none" })} /></td>
              <td>{r.now === null ? <Chip entity={null} /> : <><Chip entity={r.now} /><span className="count"> {FROM[r.from] || r.from}</span></>}
                {r.from === "table" && <span className="link" title="back to the decision for every table" onClick={() => act({ action: "decide_table", table: tkey(r), decision: "" })}> ×</span>}</td>
              <td>{done ? <Chip entity={ae} approved /> : <span className="count">not yet</span>}</td>
            </tr>;
          })}</tbody>
        </table></div>
      </>}
    </div>
  );
}
