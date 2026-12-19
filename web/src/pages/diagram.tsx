// The relations as a diagram: tables as boxes with their key columns, relations as arrows from a column to a column.
// Drag from a column to a column of another table to draw a relation (its values are tested in the database first);
// click an arrow to confirm, reject or remove it. Every decision goes to decisions.json and survives a new Find relations.
// One table and its neighbours at a time (a whole schema would be a tangle); click a box to move there.
import { useCallback, useEffect, useMemo, useState } from "react";
import { Background, Controls, Handle, MarkerType, Position, ReactFlow, type Connection, type Edge, type Node, type NodeProps } from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import dagre from "@dagrejs/dagre";
import { api, type UColumn, type UOverlap, type URelation, type Understand } from "../api";
import { Panel } from "../components/ui";
import { getTheme, num, useApp } from "../util";

type State = "accepted" | "check" | "audit" | "rejected" | "differ";
const COLORS: Record<State, string> = { accepted: "var(--green)", check: "var(--amber)", audit: "var(--muted)", rejected: "var(--red)", differ: "var(--red)" };
const tkey = (c: string[]) => c.slice(0, 3).join(".");
const short = (k: string) => k.split(".").slice(2).join(".");

function stateOf(r: URelation, accept: number): State {
  if (r.said === "rejected") return "rejected";
  if (r.audit && r.said !== "confirmed") return "audit";
  if (r.said === "confirmed" || r.added || (r.best && r.confidence >= accept)) return "accepted";
  return r.evidence.includes("values differ") ? "differ" : "check";
}

type TableData = { key: string; label: string; rows: number | null; cols: UColumn[]; all: boolean; focus: boolean;
  toggle: (k: string) => void; go: (k: string) => void };

const ROW = 22, HEAD = 34, WIDTH = 250;

/** a table box: its name, then one line per column shown. Parents are drawn on the left: a column points from its left
 * dot (drag from it) to the right dot of the key it points at. */
function TableNode({ data }: NodeProps<Node<TableData>>) {
  const shown = data.all ? data.cols : data.cols.filter((c) => c.key || c.linked);
  const hidden = data.cols.length - shown.length;
  return (
    <div className={`dnode ${data.focus ? "focus" : ""}`} style={{ width: WIDTH }}>
      <div className="dhead" onDoubleClick={() => data.go(data.key)} title="double click: put this table in the middle">
        <b>{data.label}</b><span className="muted small">{data.rows == null ? "" : `${num(data.rows)} rows`}</span></div>
      {shown.map((c) => (
        <div key={c.column} className={`dcol ${c.linked ? "linked" : ""}`} style={{ height: ROW }}>
          <Handle type="source" position={Position.Left} id={c.column} />
          <span className="ellip" title={`${c.column} · ${c.data_type}${c.distinct != null ? ` · ${num(c.distinct)} distinct` : ""}`}>{c.column}</span>
          <span className="muted small">{c.data_type.toLowerCase()}</span>
          <Handle type="target" position={Position.Right} id={c.column} />
        </div>))}
      {(hidden > 0 || data.all) && <div className="dmore" onClick={() => data.toggle(data.key)}>{data.all ? "only key columns" : `+ ${hidden} more columns`}</div>}
    </div>
  );
}
const nodeTypes = { table: TableNode };

function layout(nodes: Node<TableData>[], edges: Edge[]) {
  const g = new dagre.graphlib.Graph();
  g.setGraph({ rankdir: "RL", nodesep: 30, ranksep: 110 });     // a child points to its parent: parents on the left
  g.setDefaultEdgeLabel(() => ({}));
  for (const n of nodes) {
    const shown = n.data.all ? n.data.cols.length : n.data.cols.filter((c) => c.key || c.linked).length;
    g.setNode(n.id, { width: WIDTH, height: HEAD + ROW * shown + 26 });
  }
  for (const e of edges) g.setEdge(e.source, e.target);
  dagre.layout(g);
  return nodes.map((n) => { const p = g.node(n.id); return { ...n, position: { x: p.x - p.width / 2, y: p.y - p.height / 2 } }; });
}

export function DiagramPage({ focus }: { focus?: string }) {
  const { toast, go } = useApp();
  const [d, setD] = useState<Understand | null>(null);
  const [cols, setCols] = useState<Record<string, UColumn[]>>({});
  const [hops, setHops] = useState(1);
  const [show, setShow] = useState<Record<State, boolean>>({ accepted: true, check: true, audit: false, rejected: false, differ: false });
  const [all, setAll] = useState<Set<string>>(new Set());
  const [q, setQ] = useState("");
  const [picked, setPicked] = useState<string | null>(null);            // a relation id
  const [pending, setPending] = useState<{ child: string[]; parent: string[]; o?: UOverlap; err?: string } | null>(null);
  const load = useCallback(() => api.understand().then(setD).catch((e) => toast(e.message, "err")), [toast]);
  useEffect(() => { load(); }, [load]);

  const tables = d?.graph?.tables || [];
  const byKey = useMemo(() => Object.fromEntries(tables.map((t) => [t.key, t])), [tables]);
  const center = focus && byKey[focus] ? focus : d?.graph?.roots.patient.current?.table || tables[0]?.key;
  const rels = useMemo(() => (d?.relations || []).filter((r) => r.best || r.said || r.added), [d]);

  // the tables within `hops` relations of the centre (shown kinds only)
  const visible = useMemo(() => {
    if (!center || !d) return [] as string[];
    const seen = new Set([center]);
    let edge = [center];
    for (let h = 0; h < hops; h++) {
      const next: string[] = [];
      for (const r of rels) {
        if (!show[stateOf(r, d.accept)]) continue;
        const a = tkey(r.child), b = tkey(r.parent);
        for (const [x, y] of [[a, b], [b, a]]) if (edge.includes(x) && !seen.has(y) && byKey[y]) { seen.add(y); next.push(y); }
      }
      edge = next;
    }
    return [...seen].slice(0, 60);
  }, [center, hops, rels, show, d, byKey]);

  useEffect(() => {
    const need = visible.filter((k) => !cols[k]);
    if (need.length) api.understandColumns(need).then((c) => setCols((o) => ({ ...o, ...c }))).catch((e) => toast(e.message, "err"));
  }, [visible.join("|")]);                                                // eslint-disable-line react-hooks/exhaustive-deps

  const toggle = useCallback((k: string) => setAll((s) => { const n = new Set(s); n.has(k) ? n.delete(k) : n.add(k); return n; }), []);
  const goTo = useCallback((k: string) => go(`#/diagram/${encodeURIComponent(k)}`), [go]);

  const { nodes, edges } = useMemo(() => {
    if (!d) return { nodes: [], edges: [] };
    const vis = new Set(visible);
    const edges: Edge[] = rels.filter((r) => vis.has(tkey(r.child)) && vis.has(tkey(r.parent)) && show[stateOf(r, d.accept)]).map((r) => {
      const s = stateOf(r, d.accept);
      return { id: r.id, source: tkey(r.child), sourceHandle: r.child[3], target: tkey(r.parent), targetHandle: r.parent[3],
        animated: s === "check", selected: picked === r.id,
        style: { stroke: COLORS[s], strokeWidth: picked === r.id ? 3 : 1.6, strokeDasharray: s === "accepted" ? undefined : "6 4" },
        markerEnd: { type: MarkerType.ArrowClosed, color: COLORS[s] } };
    });
    // a column a shown relation uses is shown even when it is not key-like
    const used = new Set(edges.flatMap((e) => [`${e.source}.${e.sourceHandle}`, `${e.target}.${e.targetHandle}`]));
    const nodes: Node<TableData>[] = visible.map((k) => ({
      id: k, type: "table", position: { x: 0, y: 0 },
      data: { key: k, label: short(k), rows: byKey[k]?.rows ?? null, focus: k === center, all: all.has(k), toggle, go: goTo,
        cols: (cols[k] || []).map((c) => used.has(`${k}.${c.column}`) ? { ...c, linked: true } : c) } }));
    return { nodes: layout(nodes, edges), edges };
  }, [d, visible, rels, show, cols, all, picked, center, byKey, toggle, goTo]);

  const onConnect = useCallback((c: Connection) => {
    if (!c.source || !c.target || !c.sourceHandle || !c.targetHandle || c.source === c.target) return;
    const child = [...c.source.split("."), c.sourceHandle], parent = [...c.target.split("."), c.targetHandle];
    setPicked(null);
    setPending({ child, parent });
    api.understandOverlap(child, parent).then((o) => setPending({ child, parent, o })).catch((e) => setPending({ child, parent, err: e.message }));
  }, []);

  const act = async (body: Record<string, any>) => {
    try { const r = await api.understandAct(body); toast(r.message, "ok"); await load(); } catch (e: any) { toast(e.message, "err"); }
  };
  const rel = picked ? rels.find((r) => r.id === picked) : null;

  if (!d) return <div className="empty">Loading…</div>;
  if (!tables.length) return <div className="empty">No catalog yet: run Discover and Profile on the <a href="#/understand">Understand</a> page.</div>;
  const found = q ? tables.filter((t) => t.table.toUpperCase().includes(q.toUpperCase())).slice(0, 40) : [];

  return (
    <div className="diagram">
      <div className="dside">
        <Panel title="Centre">
          <input placeholder="find a table" value={q} onChange={(e) => setQ(e.target.value)} />
          {found.map((t) => <div key={t.key} className="pickable small" onClick={() => { setQ(""); goTo(t.key); }}>{t.table}
            <span className="muted"> · {t.in + t.out} links</span></div>)}
          <div className="small" style={{ marginTop: 6 }}>now: <b>{center ? short(center) : "—"}</b></div>
          <div className="seg" style={{ marginTop: 6 }}>{[1, 2, 3].map((h) => <button key={h} className={hops === h ? "on" : ""} onClick={() => setHops(h)}>{h} step{h > 1 ? "s" : ""}</button>)}</div>
          <p className="muted small">{visible.length} tables shown{visible.length >= 60 ? " (at most 60)" : ""}. Double click a box to put it in the middle.</p>
        </Panel>
        <Panel title="Show">
          {(Object.keys(COLORS) as State[]).map((s) => <label key={s} className="check small">
            <input type="checkbox" checked={show[s]} onChange={(e) => setShow({ ...show, [s]: e.currentTarget.checked })} />
            <i className="dkey" style={{ borderColor: COLORS[s], borderStyle: s === "accepted" ? "solid" : "dashed" }} />
            {s === "accepted" ? "in use (accepted)" : s === "check" ? "to check" : s === "audit" ? "who made or changed the row" : s === "rejected" ? "rejected" : "names agree, values do not"}</label>)}
        </Panel>
        {pending && <Panel title="New relation">
          <div className="small"><b>{short(tkey(pending.child))}.{pending.child[3]}</b> → <b>{short(tkey(pending.parent))}.{pending.parent[3]}</b></div>
          {pending.err ? <div className="err small">{pending.err}</div> : !pending.o ? <div className="muted small">testing the values in the database…</div> :
            <div className="small">{pending.o.tried ? <>{(100 * (pending.o.containment || 0)).toFixed(1)}% of {num(pending.o.tried)} values found
              {!pending.o.enough && <div className="warn">fewer than {(100 * pending.o.min_containment).toFixed(0)}%: are these the right columns?</div>}</> : "the column has no values"}</div>}
          <div className="rowbtns">
            <button className="btn primary small" disabled={!pending.o && !pending.err}
              onClick={() => { act({ action: "add", child: pending.child, parent: pending.parent, tried: pending.o?.tried, found: pending.o?.found, numeric: pending.o?.numeric }); setPending(null); }}>Add</button>
            <button className="btn small" onClick={() => setPending(null)}>Cancel</button></div>
          <p className="muted small">The arrow goes from the column that points (child) to the key it points at (parent).</p>
        </Panel>}
        {rel && <Panel title="Relation" right={<a onClick={() => setPicked(null)}>close</a>}>
          <div className="small"><b>{short(tkey(rel.child))}.{rel.child[3]}</b> → <b>{short(tkey(rel.parent))}.{rel.parent[3]}</b></div>
          <div className="small muted">{[rel.added ? "drawn by hand" : rel.hint_why,
            rel.containment != null ? `${(100 * rel.containment).toFixed(1)}% of ${num(rel.tried)} values found` : "values not tested",
            rel.added ? "" : `confidence ${rel.confidence.toFixed(2)}`, rel.said || ""].filter(Boolean).join(" · ")}</div>
          <div className="rowbtns">
            {!rel.added && rel.said !== "confirmed" && <button className="btn small primary" onClick={() => act({ action: "relation", id: rel.id, decision: "confirmed" })}>Confirm</button>}
            {rel.added ? <button className="btn small danger" onClick={() => { act({ action: "relation", id: rel.id, decision: null }); setPicked(null); }}>Remove</button>
              : rel.said !== "rejected" && <button className="btn small" onClick={() => act({ action: "relation", id: rel.id, decision: "rejected" })}>Reject</button>}
            {!rel.added && rel.said && <button className="btn small" onClick={() => act({ action: "relation", id: rel.id, decision: null })}>Undecided</button>}
          </div>
        </Panel>}
        {!d.made && <p className="muted small">Find relations has not run: only the relations you draw are here.</p>}
      </div>
      <div className="dcanvas">
        <ReactFlow nodes={nodes} edges={edges} nodeTypes={nodeTypes} onConnect={onConnect} fitView minZoom={0.2}
          colorMode={getTheme()} nodesDraggable={false} onEdgeClick={(_, e) => { setPending(null); setPicked(e.id); }}
          onNodeClick={(_, n) => n.id !== center && setPicked(null)} proOptions={{ hideAttribution: true }}>
          <Background gap={18} />
          <Controls showInteractive={false} />
        </ReactFlow>
      </div>
    </div>
  );
}
