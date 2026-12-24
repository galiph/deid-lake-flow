// Every pipeline as a row of step boxes in run order (like a DAG view): the last job of each step, its time and result.
// Click a box: that pipeline becomes the one this browser works on, and the step's form, log and past jobs open below.
import { Fragment, useState } from "react";
import { api, type Pipeline, type PipeStep } from "../api";
import { Panel } from "../components/ui";
import { dur, getPipeline, setPipeline, useApp, usePoll } from "../util";
import { StageCard } from "./run";

const scopeText = (s: Record<string, string[]>) => {
  const ks = Object.keys(s || {});
  if (!ks.length) return "no scope yet: everything the role sees";
  return ks.map((k) => k.split(".").slice(-1)[0] + (s[k]?.length ? ` (${s[k].length} tables)` : "")).join(", ");
};

function state(st: PipeStep): string {
  if (!st.job) return "wait";
  if (st.job.status === "done") return st.stale ? "stale" : st.todo ? "todo" : "done";
  return st.job.status;    // running, failed, stopped
}

function Box({ st, label, icon, optional, on, pick }: { st: PipeStep; label: string; icon: string; optional?: boolean; on: boolean; pick: () => void }) {
  const s = state(st);
  const j = st.job;
  return (
    <div className={`pbox ${s} ${on ? "on" : ""}`} onClick={pick}
      title={s === "stale" ? `${(st.newer || []).join(" and ")} ran again after this one: run it again` : j?.result || j?.error || ""}>
      <div className="pname">{icon} {label}</div>
      <div className="pstate">{s === "wait" ? (optional ? "optional, not run" : "not run") : s === "stale" ? `older than ${(st.newer || []).join(", ")}` : s === "todo" ? "done, more to do" : s}</div>
      {j && j.status === "running" && j.progress && <div className="pbar"><div style={{ width: `${Math.max(2, 100 * j.progress.pct)}%` }} /></div>}
      {s === "todo" && <div className="pwarn">⚠ {st.todo}</div>}
      {j && j.status !== "running" && <div className="pmeta">{dur(j.duration)}{j.result ? ` · ${j.result}` : ""}</div>}
    </div>
  );
}

function Row({ p, current, open, setOpen }: { p: Pipeline; current: string; open: string | null; setOpen: (k: string | null) => void }) {
  const { cfg, reloadCfg } = useApp();
  if (!cfg) return null;
  const pick = (stage: string) => {
    if (p.name !== current) {
      setPipeline(p.name);
      reloadCfg();
    }
    setOpen(open === `${p.name}/${stage}` ? null : `${p.name}/${stage}`);
  };
  const shown = open?.startsWith(`${p.name}/`) ? open.split("/")[1] : null;
  return (
    <section className={`panel prow ${p.name === current ? "cur" : ""}`}>
      <header>
        <h3>{p.name}</h3>
        {p.name === current && <span className="chip">this browser works on it</span>}
        <span className="muted small">{scopeText(p.scope)}</span>
        <span className="grow" />
        {p.name !== current && <button className="btn small" onClick={() => { setPipeline(p.name); reloadCfg(); location.hash = "#/understand"; }}>Work on it</button>}
      </header>
      <div className="body">
        <div className="pflow">{p.steps.map((st, i) => <Fragment key={st.stage}>
          {i > 0 && <span className="parrow">→</span>}
          <Box st={st} label={cfg.stages[st.stage]?.label || st.stage} icon={cfg.stages[st.stage]?.icon || ""} optional={cfg.stages[st.stage]?.optional}
            on={shown === st.stage} pick={() => pick(st.stage)} />
        </Fragment>)}</div>
        {shown && p.name === (cfg.pipeline || "default") && cfg.stages[shown] &&
          <div className="pstage"><StageCard key={`${p.name}/${shown}`} k={shown} s={cfg.stages[shown]} focus={false}
            n={p.steps.findIndex((x) => x.stage === shown) + 1} /></div>}
      </div>
    </section>
  );
}

export function PipelinesPage() {
  const { cfg, toast, reloadCfg } = useApp();
  const [d, reload] = usePoll(api.pipelines, 3000);
  const [open, setOpen] = useState<string | null>(null);
  const [name, setName] = useState("");
  const current = cfg?.pipeline || getPipeline();
  const create = async () => {
    try {
      const p = await api.newPipeline(name.trim());
      setPipeline(p.name);
      setName("");
      reloadCfg();
      reload();
      toast(`pipeline ${p.name} made: choose its scope on the Understand page`, "ok");
      location.hash = "#/understand";
    } catch (e: any) { toast(e.message, "err"); }
  };
  if (!d) return <div className="page"><div className="empty">Loading…</div></div>;
  return (
    <div className="page">
      <div className="rhead"><h2>Pipelines</h2>
        <span className="muted">each pipeline has its own scope and results; their steps run on their own, side by side</span></div>
      {cfg?.pipeline_error && <div className="weaknote">{cfg.pipeline_error}: back on the default pipeline.</div>}
      {d.pipelines.map((p) => <Row key={p.name} p={p} current={current} open={open} setOpen={setOpen} />)}
      <Panel title="New pipeline">
        <div className="row">
          <input value={name} placeholder="a name: letters, digits, - and _" onChange={(e) => setName(e.currentTarget.value)}
            onKeyDown={(e) => e.key === "Enter" && name.trim() && create()} />
          <button className="btn primary" disabled={!name.trim()} onClick={create}>Make it</button>
        </div>
        <p className="muted small">It starts empty, with the database survey of the default pipeline: choose its schemas on the
          Understand page (Change scope), then Discover and Profile. Relations, classes and maps stay inside the pipeline:
          relations between two schemas are found only when both are in one pipeline.</p>
      </Panel>
    </div>
  );
}
