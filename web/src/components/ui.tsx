import { useEffect, useState, type ReactNode } from "react";
import type { Job } from "../api";
import { HUE, dur, useApp } from "../util";

export function Chip({ entity, approved, todo, title, onClick }: { entity: string | null; approved?: boolean; todo?: boolean; title?: string; onClick?: () => void }) {
  const e = entity || "undecided";
  const h = HUE[e];
  const cls = `chip ${todo || !entity ? "todo" : h === undefined ? "gray" : ""} ${approved ? "approved" : ""} ${onClick ? "pickable" : ""}`;
  return <span className={cls} style={h !== undefined ? ({ "--h": h } as any) : undefined} title={title} onClick={onClick}>{e}{approved ? " ✓" : ""}</span>;
}

export function Meter({ done, total }: { done: number; total: number }) {
  return <div className="meter"><i style={{ width: `${total ? (100 * done) / total : 100}%` }} /></div>;
}

export function Status({ s }: { s: string }) {
  return <span className={`status s-${s.replace(/[^a-z]+/gi, "-")}`}>{s}</span>;
}

export function Bar({ pct, text }: { pct: number; text?: string }) {
  return <div className="pbar" title={text}><div style={{ width: `${Math.max(2, 100 * pct)}%` }} /><span>{text}</span></div>;
}

/** one job in a list: status, label, progress or result, duration, stop */
export function JobLine({ j, open, onOpen }: { j: Job; open?: boolean; onOpen?: () => void }) {
  const { go, reloadJobs, toast } = useApp();
  return (
    <div className={`jobline ${open ? "pick" : ""}`} onClick={() => onOpen ? onOpen() : go(`#/jobs/${encodeURIComponent(j.name)}`)}
      title={onOpen ? (open ? "hide the log" : "show the log") : "open on the Jobs page"}>
      {onOpen && <span className={`chev ${open ? "on" : ""}`}>▸</span>}
      <Status s={j.status} />
      <b>{j.label || j.step}</b>
      <span className="grow">{j.status === "running" && j.progress ? <Bar pct={j.progress.pct} text={j.progress.text} /> : <span className="muted">{j.error || j.result || ""}</span>}</span>
      <span className="muted small">{dur(j.duration)}</span>
      {j.status === "running" && <button className="btn small" onClick={(e) => { e.stopPropagation(); import("../api").then(({ api }) => api.stop(j.name)).then(() => { toast("stopped"); reloadJobs(); }); }}>Stop</button>}
    </div>
  );
}

/** a box with a title; with fold it opens and closes by a click on its header (closed at first unless open; open
 *  turning true later opens it too, e.g. when a button in the header has something to show) */
export function Panel({ title, right, children, fold, open }: { title: ReactNode; right?: ReactNode; children: ReactNode; fold?: boolean; open?: boolean }) {
  const [shown, setShown] = useState(!fold || !!open);
  useEffect(() => { if (open) setShown(true); }, [open]);
  if (!fold) return <section className="panel"><header><h3>{title}</h3><span className="grow" />{right}</header><div className="body">{children}</div></section>;
  return (
    <section className={`panel fold${shown ? " open" : ""}`}>
      <header onClick={() => setShown(!shown)}><span className="chev">{shown ? "▾" : "▸"}</span><h3>{title}</h3><span className="grow" />
        <span onClick={(e) => e.stopPropagation()}>{right}</span></header>
      {shown && <div className="body">{children}</div>}
    </section>
  );
}
