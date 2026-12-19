// The app's update, from its git repository: the running commit in the top bar, what GitHub has that this folder
// does not, and "Update now" (git pull, packages, the server starts again), then the page reloads itself.
import { useEffect, useRef, useState } from "react";
import { api, UpdateStatus } from "../api";
import { useApp } from "../util";

const day = (iso?: string) => (iso ? iso.slice(0, 16).replace("T", " ") : "");

export function UpdateButton() {
  const { toast, jobs } = useApp();
  const [st, setSt] = useState<UpdateStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState<"" | "checking" | "updating" | "restarting">("");
  const box = useRef<HTMLDivElement>(null);
  const check = (fetch: boolean) => api.updateStatus(fetch).then(setSt).catch(() => {});
  // opening the box asks GitHub again (Check does too); the 10-minute poll uses the server's cache
  useEffect(() => { check(true); const t = setInterval(() => check(true), 10 * 60 * 1000); return () => clearInterval(t); }, []);
  useEffect(() => {
    const close = (e: MouseEvent) => { if (box.current && !box.current.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", close); return () => document.removeEventListener("mousedown", close);
  }, []);
  if (!st) return null;
  if (!st.git) return <div className="upd" ref={box}>
    <button className="chip" onClick={() => setOpen(!open)}>⟳ Update</button>
    {open && <div className="updbox"><div className="weaknote small">cannot read the app's version: {st.error || "this folder is not a git clone"}.
      Update by hand: <code>cd ~/deid-lake-flow &amp;&amp; git pull</code>, then start it again.</div></div>}
  </div>;
  const behind = st.behind || [];
  const running = (jobs || []).filter((j) => j.status === "running").length;
  const blocked = st.dirty?.length ? `local changes in the code folder: ${st.dirty.slice(0, 3).join(", ")}` : running ? `${running} job(s) running` : "";

  const update = async () => {
    setBusy("updating");
    try {
      const r = await api.updateNow();
      toast(r.message, "ok");
      if (!r.updated) { setBusy(""); check(false); return; }
      setBusy("restarting");
      const t0 = Date.now();
      await new Promise((ok) => setTimeout(ok, 2500));
      for (;;) {                                     // the server starts again: wait for it, then load the new page
        try { const s = await api.updateStatus(false); if (s.commit === r.to) break; } catch { /* not up yet */ }
        if (Date.now() - t0 > 90000) { toast("the server did not come back in 90 s: look at app.log", "err"); setBusy(""); return; }
        await new Promise((ok) => setTimeout(ok, 1500));
      }
      location.reload();
    } catch (e: any) { toast(e.message, "err"); setBusy(""); }
  };

  return (
    <div className="upd" ref={box}>
      <button className={`chip ${behind.length ? "updchip" : ""}`} onClick={() => { if (!open) api.updateStatus(true, true).then(setSt).catch(() => {}); setOpen(!open); }} title={`${st.commit} · ${st.subject}`}>
        {busy === "restarting" ? "restarting…" : behind.length ? `⟳ Update ↑${behind.length}` : `⟳ Update · ${st.commit}`}
      </button>
      {open && <div className="updbox">
        <div className="small"><b>running</b> <span className="mono">{st.commit}</span> · {day(st.date)}<br /><span className="muted">{st.subject}</span></div>
        {st.error && <div className="weaknote small">{st.error}</div>}
        {behind.length > 0
          ? <><div className="small"><b>new on {st.upstream}</b> ({behind.length})</div>
              <ul className="small updlist">{behind.map((c) => <li key={c.commit}><span className="mono">{c.commit}</span> {c.subject}</li>)}</ul></>
          : <div className="small muted">up to date with {st.upstream || "GitHub"}{st.checked ? ` (checked ${new Date(st.checked * 1000).toLocaleTimeString()})` : ""}</div>}
        {blocked && <div className="weaknote small">cannot update now: {blocked}</div>}
        <div className="rowbtns">
          <button className="btn" disabled={!!busy} onClick={() => { setBusy("checking"); api.updateStatus(true, true).then(setSt).catch((e) => toast(e.message, "err")).finally(() => setBusy("")); }}>{busy === "checking" ? "checking…" : "Check"}</button>
          <button className="btn primary" disabled={!!busy || !behind.length || !!blocked} onClick={update}>{busy === "updating" ? "updating…" : busy === "restarting" ? "restarting…" : "Update now"}</button>
        </div>
        <div className="small muted">git pull, the packages when they changed, then the app starts again. The app home (config, secrets, work, lake) is not touched.</div>
      </div>}
    </div>
  );
}
