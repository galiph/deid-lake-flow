// Config: the paths, config.yaml as text, and the secrets (licence, Snowflake settings, date shift), which are written
// to the app home's secrets/ folder and never sent back to the page.
import { useEffect, useState } from "react";
import { api, type SparkNlp } from "../api";
import { JobLine, Panel } from "../components/ui";
import { JobView } from "./jobs";
import { useApp } from "../util";

const CONN = ["ACCOUNT", "USER", "PASSWORD", "ROLE", "WAREHOUSE", "AUTHENTICATOR", "PRIVATE_KEY_FILE"];
const KINDS: { kind: string; label: string; note: string }[] = [
  { kind: "snowflake", label: "Snowflake", note: "Every step: Discover, Profile, Classify, Deid, Verify." },
  { kind: "sqlalchemy", label: "Other database (URL)", note: "PostgreSQL, SQL Server, MySQL, Oracle, … by a URL. Understand (Scan, relations), Classify and the review; deid and verify run on Snowflake only for now." },
  { kind: "duckdb", label: "DuckDB file", note: "A local file, opened read only. Understand, Classify and the review; deid on Snowflake only for now." },
];
const URLS = ["postgresql+psycopg://user:password@host:5432/database", "mssql+pyodbc://user:password@host/database?driver=ODBC+Driver+18+for+SQL+Server",
  "mysql+pymysql://user:password@host:3306/database", "oracle+oracledb://user:password@host:1521/?service_name=NAME"];

export function ConfigPage() {
  const { cfg, reloadCfg, toast } = useApp();
  const [raw, setRaw] = useState("");
  const [conn, setConn] = useState<Record<string, string>>({});
  const [shift, setShift] = useState({ days: "", seconds: "", replace: false });
  const [kind, setKind] = useState("");
  const [dbPath, setDbPath] = useState("");
  const [url, setUrl] = useState("");
  const [editing, setEditing] = useState(false);
  const [test, setTest] = useState<{ ok: boolean; message: string; seconds?: number } | "running" | null>(null);
  useEffect(() => { if (cfg) setRaw(cfg.raw); }, [cfg?.raw]);
  useEffect(() => { if (cfg) { setKind(cfg.source.kind); setDbPath(cfg.source.kind === "duckdb" ? cfg.source.where || "" : ""); } }, [cfg?.source.kind, cfg?.source.where]);
  if (!cfg) return <div className="page"><div className="empty">Loading…</div></div>;
  const open = editing || !cfg.source.ready;       // saved settings stay closed until Edit
  const save = async () => {                      // what is typed in the Database panel: the settings, then the choice
    try {
      if (kind === "snowflake" && Object.values(conn).some((v) => v.trim())) { await api.saveConnection(conn); setConn({}); }
      await api.setSource(kind, kind === "duckdb" ? dbPath : "");
      if (kind === "sqlalchemy" && url.trim()) { await api.saveSourceUrl(url.trim()); setUrl(""); }
      reloadCfg(); setEditing(false); return true;
    } catch (e: any) { toast(e.message, "err"); return false; }
  };
  const ok = (p: Promise<any>, m: string) => p.then(() => { toast(m, "ok"); reloadCfg(); }).catch((e) => toast(e.message, "err"));
  return (
    <div className="page narrow">
      <div className="rhead"><h2>Config</h2><span className="muted">{cfg.path}</span></div>
      <div className="cfgstack">
        <Panel fold open={!cfg.source.ready} title="Database" right={cfg.source.ready ? <span className="ok">✓ {cfg.source.kind}</span> : <span className="warn">{cfg.source.kind}: not set up</span>}>
          <p className="small muted">The database to understand and deidentify. Choose one; its settings are written to secrets/ (mode 600) and never shown again.</p>
          {!open ? <>
            <div className="dbsum"><b>{KINDS.find((k) => k.kind === cfg.source.kind)?.label}</b>{" "}
              <span className="muted small">{cfg.source.kind === "snowflake" ? `saved: ${cfg.connection.names.map((n) => n.replace(/^SNOWFLAKE_/, "")).join(", ")}`
                : cfg.source.kind === "sqlalchemy" ? "a URL is saved" : cfg.source.where}</span></div>
            <div className="rowbtns">
              <button className="btn" onClick={() => { setEditing(true); setKind(cfg.source.kind); setTest(null); }}>Edit</button>
              <button className="btn primary" disabled={test === "running"} onClick={() => { setTest("running"); api.testSource().then(setTest).catch((e) => setTest({ ok: false, message: e.message })); }}>{test === "running" ? "connecting…" : "Test connection"}</button>
            </div>
          </> : <>
          <div className="seg wrap">{KINDS.map((k) => <button key={k.kind} className={kind === k.kind ? "on" : ""} onClick={() => { setKind(k.kind); setTest(null); }}>{k.label}</button>)}</div>
          <p className="small muted">{KINDS.find((k) => k.kind === kind)?.note}</p>
          {kind === "snowflake" && <>
            <p className="small muted">Saved in {cfg.connection.path}: {cfg.connection.names.join(", ") || "nothing yet"}. An empty field keeps what is saved.</p>
            <div className="form">{CONN.map((k) => <label key={k} className="field"><span>{k}</span>
              <input type={k === "PASSWORD" ? "password" : "text"} autoComplete="off" value={conn[k] || ""} onChange={(e) => setConn({ ...conn, [k]: e.target.value })} /></label>)}</div>
          </>}
          {kind === "sqlalchemy" && <>
            <p className="small muted">One URL (it holds the password), saved in {cfg.source.kind === "sqlalchemy" ? cfg.source.where : "secrets/source.url"}{cfg.source.kind === "sqlalchemy" && cfg.source.ready ? ": one is saved; a new one replaces it" : ""}. The database's driver must be in the app's Python (e.g. <code>uv pip install --python .venv/bin/python psycopg[binary]</code>). For example:</p>
            <ul className="small mono muted">{URLS.map((u) => <li key={u}>{u}</li>)}</ul>
            <div className="form"><label className="field"><span>URL</span><input type="password" autoComplete="off" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="dialect+driver://user:password@host/database" /></label></div>
          </>}
          {kind === "duckdb" && <div className="form"><label className="field"><span>file on this machine</span><input className="mono" value={dbPath} onChange={(e) => setDbPath(e.target.value)} placeholder="/home/me/data/MY_DB.duckdb" /></label></div>}
          <div className="rowbtns">
            {cfg.source.ready && <button className="btn" onClick={() => { setEditing(false); setConn({}); setUrl(""); setKind(cfg.source.kind); }}>Cancel</button>}
            <button className="btn primary" onClick={() => save().then((ok) => ok && toast(`database: ${kind} saved`, "ok"))}>Save</button>
            <button className="btn" disabled={test === "running"} title="saves what is typed above, then connects"
              onClick={async () => { setTest("running"); if (!(await save())) { setTest(null); return; }
                api.testSource().then(setTest).catch((e) => setTest({ ok: false, message: e.message })); }}>{test === "running" ? "connecting…" : "Save and test"}</button>
          </div>
          </>}
          {test && test !== "running" && <div className={test.ok ? "oknote" : "weaknote"}>{test.ok ? "✓ " : "✗ "}{test.message}{test.seconds != null ? ` (${test.seconds}s)` : ""}</div>}
        </Panel>
        <ProfileSettings />
        <RelationsSettings />
        <ClassifySettings />
        <MachineCheck />
        <Panel fold title="Paths">
          <table className="grid small"><tbody>
            {cfg.check.map((c) => <tr key={c.name}><td>{c.name}</td><td className="mono">{c.value}</td><td>{c.exists === false ? <span className="warn">missing</span> : c.exists ? "✓" : <span className="muted">made when needed</span>}</td></tr>)}
            <tr><td>python</td><td className="mono">{cfg.python}</td><td /></tr>
          </tbody></table>
          <p className="muted small">The app home ({cfg.home}) holds names, counts and values of the real data: keep it on this machine.</p>
        </Panel>
      </div>
      <h3 className="sect">Spark NLP and deid <span className="muted small">the licence and Spark NLP: the text check (PHI Guard) while exploring, then the deid; the date shift: the deid only</span></h3>
      <div className="cfgstack">
        <SparkNlpPanel />
        <Panel fold title="Date shift" right={cfg.shift.present ? <span className="ok">✓ saved</span> : <span className="muted small">not yet</span>}>
          <p className="small muted">The shift of dates (days) and times (seconds) deid uses, saved once in {cfg.shift.path}; never shown. A different shift is refused unless "replace": tables made with two shifts do not match.</p>
          <div className="form">
            <label className="field"><span>days</span><input value={shift.days} onChange={(e) => setShift({ ...shift, days: e.target.value })} /></label>
            <label className="field"><span>seconds</span><input value={shift.seconds} onChange={(e) => setShift({ ...shift, seconds: e.target.value })} /></label>
            <label className="check"><input type="checkbox" checked={shift.replace} onChange={(e) => setShift({ ...shift, replace: e.target.checked })} /> replace the saved one</label>
          </div>
          <button className="btn primary" onClick={() => ok(api.saveShift(+shift.days, +shift.seconds, shift.replace).then(() => setShift({ days: "", seconds: "", replace: false })), "date shift saved")}>Save</button>
        </Panel>
      </div>
      <Panel fold title="config.yaml">
        <div className="rowbtns"><button className="btn primary" onClick={() => ok(api.saveConfig(raw), "config.yaml saved")}>Save</button></div>
        <textarea className="mono raw" rows={24} value={raw} onChange={(e) => setRaw(e.target.value)} spellCheck={false} />
      </Panel>
    </div>
  );
}

/** python -m deidlake.doctor run by the server: what this machine has (packages, Java, paths); no secret in it */
function MachineCheck() {
  const [out, setOut] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const run = () => { setBusy(true); api.doctor().then(setOut).catch((e) => setOut(String(e.message || e))).finally(() => setBusy(false)); };
  const last = out?.trim().split("\n").pop() || "";
  return (
    <Panel fold open={!!out || busy} title="Machine check" right={<button className="btn" disabled={busy} onClick={run}>{busy ? "checking…" : out ? "Check again" : "Check"}</button>}>
      <p className="small muted">The same check as <code>python -m deidlake.doctor</code> in a terminal: the Python packages, Java, the app home. Nothing is changed.</p>
      {out && <><div className={last === "ready" ? "oknote" : "weaknote"}>{last}</div><pre className="log logbox">{out}</pre></>}
    </Panel>
  );
}

/** Spark NLP for Healthcare: what is installed, what the licence asks for, and an Install button (the same as ./setup.sh) */
function SparkNlpPanel() {
  const { cfg, jobs, reloadJobs, reloadCfg, toast } = useApp();
  const [openJob, setOpenJob] = useState<string | null>(null);
  const tests = (jobs || []).filter((j) => j.step === "spark_test");
  const testing = tests.some((j) => j.status === "running");
  const [s, setS] = useState<SparkNlp | null>(null);
  const [err, setErr] = useState("");
  const load = () => api.sparknlp().then((d) => { setS(d); setErr(""); }).catch((e) => setErr(e.message));
  useEffect(() => { load(); }, [cfg?.license.present]);
  useEffect(() => { if (!s?.install.running) return; const t = setInterval(load, 2000); return () => clearInterval(t); }, [s?.install.running]);
  if (!s) return <Panel fold title="Spark NLP for Healthcare">{err ? <div className="weaknote">{err}</div> : <div className="muted small">loading…</div>}</Panel>;
  const want: Record<string, string | null | undefined> = { "spark-nlp": s.licence.public_version, "spark-nlp-jsl": s.licence.jsl_version, pyspark: s.pyspark_spec };
  const start = () => api.sparknlpInstall().then(load).catch((e) => setErr(e.message));
  return (
    <Panel fold open={s.install.running || testing} title="Spark NLP for Healthcare" right={s.install.running ? <span className="warn">installing…</span> : s.ready ? <span className="ok">✓ installed</span> : !s.licence.present ? <span className="muted small">no licence yet</span> : <span className="muted small">licence ✓, not installed</span>}>
      <h4 className="subhead first">Licence {cfg?.license.present ? <span className="ok small">✓ present</span> : <span className="muted small">not yet</span>}</h4>
      <p className="small muted">The licence JSON from John Snow Labs. Stored in {cfg?.license.path} (mode 600); never shown again.
        {cfg && cfg.license.keys.length > 0 && <> Keys: {cfg.license.keys.join(", ")}.</>} A new file replaces it.</p>
      <input type="file" accept=".json,application/json" onChange={async (e) => { const f = e.target.files?.[0]; e.target.value = "";
        if (f) api.saveLicense(await f.text()).then(() => { toast("licence saved", "ok"); reloadCfg(); load(); }).catch((x) => toast(x.message, "err")); }} />
      <h4 className="subhead">Install</h4>
      <p className="small muted">Installs the versions the licence names into the app's Python ({s.python}), the same as <code>./setup.sh</code>. The licence's secret is used for the download only and cut out of the log. The next job uses it; no restart.</p>
      <table className="grid small"><thead><tr><th>package</th><th>installed</th><th>the licence asks</th></tr></thead><tbody>
        {Object.keys(want).map((k) => <tr key={k}><td>{k}</td><td className="mono">{s.installed[k] || <span className="muted">missing</span>}</td><td className="mono">{want[k] || <span className="muted">–</span>}</td></tr>)}
        <tr><td>java</td><td className="mono" colSpan={2}>{s.java || <span className="warn">missing: Spark needs Java (8, 11 or 17)</span>}</td></tr>
      </tbody></table>
      {!s.licence.present && <div className="weaknote">Upload the licence first (above).</div>}
      {s.licence.error && <div className="weaknote">The licence: {s.licence.error}</div>}
      <div className="rowbtns">
        <button className="btn primary" disabled={!s.licence.present || s.install.running} onClick={start}>{s.install.running ? "installing…" : s.ready ? "Install again" : "Install"}</button>
        {s.install.ok === false && !s.install.running && <span className="warn small">the last install failed: see the log</span>}
      </div>
      {err && <div className="weaknote">{err}</div>}
      {s.log.length > 0 && <pre className="log logbox">{s.log.join("\n")}</pre>}
      <h4 className="subhead">Test</h4>
      <p className="small muted">Starts Spark NLP for Healthcare with the licence, downloads the PHI Guard model into the app home's models/ folder
        and runs it on two made-up sentences (nothing of the database). The first run downloads the jars and the model: a few minutes.</p>
      <div className="rowbtns">
        <button className="btn primary" disabled={!s.ready || testing} title={s.ready ? "" : "install first"}
          onClick={() => api.start("spark_test", {}).then((j) => { reloadJobs(); setOpenJob(j.name); }).catch((e) => setErr(e.message))}>
          {testing ? "testing…" : "Test Spark and download the model"}</button>
      </div>
      {tests.slice(0, 3).map((j) => <div key={j.name}>
        <JobLine j={j} open={openJob === j.name} onOpen={() => setOpenJob(openJob === j.name ? null : j.name)} />
        {openJob === j.name && <JobView name={j.name} inline />}
      </div>)}
    </Panel>
  );
}

/** Classify: the words of a column name that say it holds codes (config.yaml classify.code_words) */
function ClassifySettings() {
  const { cfg, reloadCfg, toast } = useApp();
  const cur = cfg?.classify?.code_words ?? [];
  const defaults = cfg?.classify?.default_code_words ?? [];
  const [words, setWords] = useState<string[]>(cur);
  const [add, setAdd] = useState("");
  useEffect(() => setWords(cur), [cur.join(",")]);
  const changed = words.join(",") !== cur.join(",");
  const parts = add.toUpperCase().split(/[\s,;]+/).filter(Boolean);
  const bad = parts.filter((w) => !/^[A-Z0-9]+$/.test(w));
  const addWords = () => { if (!bad.length) { setWords([...words, ...parts.filter((w) => !words.includes(w))]); setAdd(""); } };
  const guard = cfg?.classify?.phi_guard ?? true;
  const saveGuard = (on: boolean) => api.setClassify({ phi_guard: on }).then(() => { toast(`PHI Guard ${on ? "on" : "off"} in Classify`, "ok"); reloadCfg(); })
    .catch((e) => toast(e.message, "err"));
  const save = (w: string[]) => api.setClassify({ code_words: w }).then(() => { toast(`Classify: ${w.length} code words`, "ok"); reloadCfg(); })
    .catch((e) => toast(e.message, "err"));
  return (
    <Panel fold title="Classify" right={<span className="muted small">{cur.length} code words</span>}>
      <p className="muted small">A word of a column name that says the column holds codes (STATUS_CD, ENCOUNTER_TYPE). A text column with
        such a word, few distinct values and none written like a person's name is a code, not PHI. The words are read as whole parts
        of the name between underscores. Classify reads them on its next run.</p>
      <div className="chips">{words.map((w) => <span key={w} className="chip chosen">{w}
        <button className="x" title="remove" onClick={() => setWords(words.filter((x) => x !== w))}>×</button></span>)}</div>
      <div className="rowbtns wrap">
        <input value={add} placeholder="add words: TYP, STS, ..." onChange={(e) => setAdd(e.target.value)} onKeyDown={(e) => e.key === "Enter" && addWords()} style={{ width: 240 }} />
        <button className="btn small" disabled={!parts.length || bad.length > 0} onClick={addWords}>Add</button>
        <button className="btn primary small" disabled={!changed} onClick={() => save(words)}>Save</button>
        {changed && <button className="btn small" onClick={() => setWords(cur)}>Undo</button>}
        {defaults.join(",") !== cur.join(",") && <button className="btn small" onClick={() => setWords(defaults)}>Back to the defaults</button>}
      </div>
      {bad.length > 0 && <div className="warn small">Letters and digits only, one word each: {bad.join(", ")}</div>}
      <label className="check"><input type="checkbox" checked={guard} onChange={(e) => saveGuard(e.target.checked)} /> ask PHI Guard about the text columns in review</label>
      <p className="muted small">A small model on this machine says whether each value the profile saw holds PHI; the counts go into the
        column's reason and the log. The rare values count: a text many rows share names no patient. A hint: the column stays in review. Skipped when Spark NLP for Healthcare is not installed.</p>
    </Panel>
  );
}

/** Find relations: how many value tests a run makes at most (config.yaml understand.max_pairs) */
function RelationsSettings() {
  const { cfg, reloadCfg, toast } = useApp();
  const cur = cfg?.understand?.max_pairs ?? 3000;
  const [v, setV] = useState(String(cur));
  useEffect(() => setV(String(cur)), [cur]);
  const n = Number(v.replace(/[ ,._]/g, ""));
  const valid = Number.isInteger(n) && n >= 1;
  const save = () => api.setUnderstand({ max_pairs: n }).then(() => { toast(`Find relations: ${n.toLocaleString()} value tests a run`, "ok"); reloadCfg(); })
    .catch((e) => toast(e.message, "err"));
  return (
    <Panel fold title="Find relations" right={<span className="muted small">now {cur.toLocaleString()} tests a run</span>}>
      <div className="rowbtns wrap">
        <span className="small muted">value tests a run</span>
        <input value={v} onChange={(e) => setV(e.target.value)} style={{ width: 120 }} />
        <button className="btn primary small" disabled={!valid || n === cur} onClick={save}>Save</button>
      </div>
      <div className="rowbtns wrap">
        {[1000, 3000, 10000, 30000].map((x) => <button key={x} className={`btn small ${String(x) === v ? "on" : ""}`} onClick={() => setV(String(x))}>{x.toLocaleString()}</button>)}
      </div>
      <p className="muted small">Each test asks the database how many values of one column are found in another (two counts come back);
        on a big database one takes about 0.3 s, so 3,000 is about 15 minutes. The pairs with the strongest hints go first; the
        ones over this number wait for the next run, which asks only them. The Run page can still test more for one run.
        {!valid && <span className="warn"> At least 1.</span>}</p>
    </Panel>
  );
}

/** dark or light, for this browser */
/** Profile: how many rows a table is profiled on at most (config.yaml profile.sample_rows) */
function ProfileSettings() {
  const { cfg, reloadCfg, toast } = useApp();
  const cur = cfg?.profile?.sample_rows ?? 1000000;
  const [v, setV] = useState(String(cur));
  useEffect(() => setV(String(cur)), [cur]);
  const n = Number(v.replace(/[ ,._]/g, ""));
  const valid = Number.isInteger(n) && (n === 0 || n >= 1000);
  const tick = (k: "tail" | "longest", on: boolean) => api.setProfile({ [k]: on }).then(() => { toast(`Profile: ${k} ${on ? "on" : "off"}`, "ok"); reloadCfg(); })
    .catch((e) => toast(e.message, "err"));
  const save = () => api.setProfile({ sample_rows: n }).then(() => { toast(n ? `Profile: tables over ${n.toLocaleString()} rows are sampled` : "Profile: every row counted", "ok"); reloadCfg(); })
    .catch((e) => toast(e.message, "err"));
  return (
    <Panel fold title="Profile" right={<span className="muted small">now {cur ? `${cur.toLocaleString()} rows` : "no sampling"}</span>}>
      <div className="rowbtns wrap">
        <span className="small muted">sample rows</span>
        <input value={v} onChange={(e) => setV(e.target.value)} style={{ width: 120 }} />
        <button className="btn primary small" disabled={!valid || n === cur} onClick={save}>Save</button>
      </div>
      <div className="rowbtns wrap">
        {[100000, 1000000, 10000000, 0].map((x) => <button key={x} className={`btn small ${String(x) === v ? "on" : ""}`} onClick={() => setV(String(x))}>{x ? x.toLocaleString() : "never"}</button>)}
      </div>
      <p className="muted small">A table with more rows is profiled on a sample of about this many rows inside the database; its counts are then
        estimates and the table is marked "sample". 0 = never sample: every row is counted (slower on big tables).
        {!valid && <span className="warn"> 0, or at least 1,000.</span>}</p>
      <div className="ticks small">
        <span className="muted">reads:</span>
        <label><input type="checkbox" checked disabled /> head (most frequent values, always)</label>
        <label><input type="checkbox" checked={cfg?.profile?.tail !== false} onChange={(e) => tick("tail", e.currentTarget.checked)} /> tail (least frequent values)</label>
        <label><input type="checkbox" checked={cfg?.profile?.longest !== false} onChange={(e) => tick("longest", e.currentTarget.checked)} /> longest (longest values of text columns)</label>
      </div>
      <p className="muted small">Rare and long values are where a name or a note hides in a code column. Turning them off makes Profile faster;
        the review page then shows only the head.</p>
    </Panel>
  );
}
