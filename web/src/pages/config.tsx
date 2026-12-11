// Config: the paths, config.yaml as text, and the secrets (licence, Snowflake settings, date shift), which are written
// to the app home's secrets/ folder and never sent back to the page.
import { useEffect, useState } from "react";
import { api } from "../api";
import { Panel } from "../components/ui";
import { useApp } from "../util";

const CONN = ["ACCOUNT", "USER", "PASSWORD", "ROLE", "WAREHOUSE", "AUTHENTICATOR", "PRIVATE_KEY_FILE"];

export function ConfigPage() {
  const { cfg, reloadCfg, toast } = useApp();
  const [raw, setRaw] = useState("");
  const [conn, setConn] = useState<Record<string, string>>({});
  const [shift, setShift] = useState({ days: "", seconds: "", replace: false });
  useEffect(() => { if (cfg) setRaw(cfg.raw); }, [cfg?.raw]);
  if (!cfg) return <div className="page"><div className="empty">Loading…</div></div>;
  const ok = (p: Promise<any>, m: string) => p.then(() => { toast(m, "ok"); reloadCfg(); }).catch((e) => toast(e.message, "err"));
  return (
    <div className="page">
      <div className="rhead"><h2>Config</h2><span className="muted">{cfg.path}</span></div>
      <div className="cards">
        <Panel title="Paths">
          <table className="grid small"><tbody>
            {cfg.check.map((c) => <tr key={c.name}><td>{c.name}</td><td className="mono">{c.value}</td><td>{c.exists === false ? <span className="warn">missing</span> : c.exists ? "✓" : <span className="muted">made when needed</span>}</td></tr>)}
            <tr><td>python</td><td className="mono">{cfg.python}</td><td /></tr>
          </tbody></table>
          <p className="muted small">The app home ({cfg.home}) holds names, counts and values of the real data: keep it on this machine.</p>
        </Panel>
        <Panel title="Spark NLP for Healthcare licence" right={cfg.license.present ? <span className="ok">✓ present</span> : <span className="warn">missing</span>}>
          <p className="small muted">The licence JSON from John Snow Labs. Stored in {cfg.license.path} (mode 600); never shown again.
            {cfg.license.keys.length > 0 && <> Keys: {cfg.license.keys.join(", ")}.</>}</p>
          <input type="file" accept=".json,application/json" onChange={async (e) => { const f = e.target.files?.[0]; if (f) ok(api.saveLicense(await f.text()), "licence saved"); e.target.value = ""; }} />
        </Panel>
        <Panel title="Snowflake connection" right={<span className="muted small">{cfg.connection.names.length ? `${cfg.connection.names.length} settings saved` : "none saved"}</span>}>
          <p className="small muted">Written to {cfg.connection.path} (mode 600). Saved: {cfg.connection.names.join(", ") || "nothing"}. An empty field keeps what is saved.</p>
          <div className="form">{CONN.map((k) => <label key={k} className="field"><span>{k}</span>
            <input type={k === "PASSWORD" ? "password" : "text"} autoComplete="off" value={conn[k] || ""} onChange={(e) => setConn({ ...conn, [k]: e.target.value })} /></label>)}</div>
          <button className="btn primary" onClick={() => ok(api.saveConnection(conn).then(() => setConn({})), "Snowflake settings saved")}>Save</button>
        </Panel>
        <Panel title="Date shift" right={cfg.shift.present ? <span className="ok">✓ saved</span> : <span className="warn">not saved</span>}>
          <p className="small muted">The shift of dates (days) and times (seconds) deid uses, saved once in {cfg.shift.path}; never shown. A different shift is refused unless "replace": tables made with two shifts do not match.</p>
          <div className="form">
            <label className="field"><span>days</span><input value={shift.days} onChange={(e) => setShift({ ...shift, days: e.target.value })} /></label>
            <label className="field"><span>seconds</span><input value={shift.seconds} onChange={(e) => setShift({ ...shift, seconds: e.target.value })} /></label>
            <label className="check"><input type="checkbox" checked={shift.replace} onChange={(e) => setShift({ ...shift, replace: e.target.checked })} /> replace the saved one</label>
          </div>
          <button className="btn primary" onClick={() => ok(api.saveShift(+shift.days, +shift.seconds, shift.replace).then(() => setShift({ days: "", seconds: "", replace: false })), "date shift saved")}>Save</button>
        </Panel>
      </div>
      <Panel title="config.yaml" right={<button className="btn primary" onClick={() => ok(api.saveConfig(raw), "config.yaml saved")}>Save</button>}>
        <textarea className="mono raw" rows={24} value={raw} onChange={(e) => setRaw(e.target.value)} spellCheck={false} />
      </Panel>
    </div>
  );
}
