// Typed client for the FastAPI backend (server/main.py)

export type JobStatus = "running" | "done" | "failed" | "stopped";
export interface Progress { done: number; total: number; pct: number; text: string }
export interface Job {
  name: string; step: string; pipeline?: string; label: string; params: Record<string, any>; status: JobStatus; started: number | null;
  duration: number; progress: Progress | null; result: string | null; error: string | null; log?: string;
}
export interface Field { key: string; label: string; type: "text" | "int" | "float" | "select" | "textarea" | "bool" | "table" | "scope";
  default?: any; options?: string[]; help?: string; placeholder?: string; rows?: number; required?: boolean;
  info?: string }   // GET /api/<info> -> {placeholder, text}: a hint made from the work done so far
export interface StageSpec { label: string; group: string; icon: string; blurb: string; hidden: boolean; optional?: boolean; spark: boolean; snowflake: boolean; fields: Field[] }
export interface Config {
  path: string; home: string; work_dir: string; lake_dir: string; runs_dir: string; python: string; raw: string; scope: Record<string, string[]>; profile: { sample_rows: number; tail: boolean; longest: boolean };
  understand?: { max_pairs: number };
  classify?: { code_words: string[]; default_code_words: string[]; phi_guard: boolean };
  check: { name: string; value: string; exists: boolean | null }[];
  license: { path: string; present: boolean; keys: string[] }; connection: { path: string; names: string[] }; shift: { path: string; present: boolean }; source: { kind: string; where: string | null; ready: boolean };
  pipeline?: string; pipeline_error?: string | null;
  stages: Record<string, StageSpec>; groups: { key: string; label: string; stages: string[] }[]; flow?: string[];
}
export interface StepTimes { step: string; runs: number; done: number; total: number; avg: number | null; max: number | null; last: number | null; items: number; item_avg: number | null }
export interface TimedTable { schema: string; table: string; label: string; seconds: number; rows: number | null; cols: number | null; sampled: boolean; failed: boolean; job: string; parts: Record<string, number> }
export interface SchemaTimes { schema: string; tables: number; seconds: number; avg: number; max: number; slowest: string; rows: number | null; failed: number; sampled: number; rows_per_second: number | null }
export interface JobTimes { name: string; step: string; label: string; status: JobStatus; started: number | null; duration: number; timed: boolean;
  items: number; item_total: number; item_avg: number | null; item_max: number | null; item_list?: { i: number; n: number; label: string; schema: string | null; tag?: string | null; seconds: number; rows: number | null; cols: number | null; sampled: boolean; failed: boolean }[] }
export interface System { host: string; cpus: number; cpu_pct: number; ram_used_gb: number; ram_total_gb: number }

export interface TableRef { database: string; schema: string; table: string }
/** one column name of the review, over all the tables it is in (review.catalog in the core) */
/** PHI Guard in one table: values it suspects, values seen, the same of the rare ones */
export type Guard = [number, number, number, number];
export interface Item {
  column: string; status: "review" | "auto"; decision: string; by: string; proposed: string; reason: string; source: string;
  comment: string; type: string; distinct: number; distinct_floor: boolean; tables: number[]; gold_tables: number[];
  approved_tables: number[]; approved: string | null; approved_as: Record<string, string>; now_as: Record<string, string | null>;
  proposals: Record<string, string>; evidence: string[]; outliers: number[]; guard?: (Guard | null)[]; policy: string[]; run_problem?: string[]; conflict: boolean; issues: string[];
  related: number; suggest: { llm?: { entity: string; confidence: number; reason: string }; learned?: { entity: string; p: number }; gold?: { entity: string; tables: number; mixed?: boolean } };
}
export interface Items { tables: TableRef[]; items: Item[]; waiting: [string, string][]; entities: string[]; empty?: boolean;
  policy: { columns: number; found: number; problem: string } | null }
export interface DetailTable extends TableRef {
  data_type: string; null_pct: string; distinct: string; status: string; proposed: string; reason: string; evidence: string;
  now: string | null; from: string; rows: number | null; rare: [string, number][]; looks: [string, number][]; example: string;
  sample: [string, number][]; policy: string; tail_n: number; outliers: { values: [string, string][] } | any;
}
export interface Detail {
  head: [string, number][]; tail: [string, number][]; shapes: [string, number][]; longest: [string, number, number, string][];
  tail_tables: [number, number]; longest_tables: [number, number]; scope: [number, number]; tables: DetailTable[];
  related: any; suspects?: string[];
}
export interface TableRow {
  id: number | null; name: string; database: string; schema: string; table: string; rows: number | null; columns: number | null;
  approved: number; left: number | null; undecided: number | null; free_text: string[]; map: string; map_differs: string[];
  deid: string; deid_rows: number | null; finished: string; state: string; job: string | null; result: any;
}
export interface SparkNlp {
  python: string; installed: Record<string, string | null>; java: string | null; ready: boolean; pyspark_spec: string;
  licence: { present: boolean; jsl_version?: string | null; public_version?: string | null; has_secret?: boolean; error?: string };
  install: { running: boolean; started: number | null; ended: number | null; ok: boolean | null }; log: string[];
}
export interface Tables { tables: TableRow[]; made: string; license_found: boolean; shift: boolean }

export interface URelation {
  id: string; child: string[]; parent: string[]; confidence: number; evidence: string[]; containment: number | null; tried: number | null;
  hint_why: string; best: boolean; declared?: boolean; child_distinct: number; parent_distinct: number; error?: string; untested?: boolean;
  bound: boolean; said: "confirmed" | "rejected" | null; added?: boolean; audit?: boolean;
}
export interface UColumn { column: string; data_type: string; distinct: number | null; non_null: number | null; key: boolean; linked: boolean }
export interface UOverlap { tried: number; found: number; containment: number | null; numeric: boolean; enough: boolean; min_containment: number }
export interface URoot { table: string; column: string | null; score?: number; why: string; twins?: string[] }
export interface UTable {
  key: string; database: string; schema: string; table: string; rows: number | null; columns: number; role: string; in: number; out: number;
  reach: number; dates: string[]; person: string[]; key_column: string | null; parents: string[]; children: string[]; level: number | null;
  said: { role?: string; description?: string };
}
export interface SurveyRow { database: string; schema: string | null; tables: number; views: number; rows: number | null; bytes: number | null; error: string | null }
export interface Understand {
  survey: { made: string; kind: string; rows: SurveyRow[] } | null; scope: Record<string, string[]>;
  source: { kind: string; where: string | null; ready: boolean }; catalog: number; profiled: number; empty: number; made: string | null;
  stats: { pairs: number | null; tested: number | null; skipped: number | null; errors: number | null;
    views?: { views: number; readable: number; parsed: number; pairs: number } | null };
  relations: URelation[]; accept: number; roles: string[]; min_containment: number;
  graph: null | {
    tables: UTable[]; edges: number; unreached: string[];
    roots: Record<"patient" | "visit", { chosen: URoot | null; current: URoot | null; suggested: URoot[]; twins?: string[] }>;
    tree: { table: string; level: number; parent: string; via: string | null; to: string | null }[];
  };
}

async function req<T>(method: string, url: string, body?: any): Promise<T> {
  const r = await fetch(url, { method, headers: body === undefined ? {} : { "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body) });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail); } catch { /* not JSON */ }
    throw new Error(msg);
  }
  return r.headers.get("content-type")?.includes("json") ? r.json() : (r.text() as any);
}

export interface Commit { commit: string; date: string; subject: string }
export interface UpdateStatus { git: boolean; commit?: string; date?: string; subject?: string; branch?: string; dirty?: string[];
  upstream?: string | null; behind?: Commit[]; ahead?: number; checked?: number | null; error?: string }

export const api = {
  updateStatus: (fetch = false, force = false) => req<UpdateStatus>("GET", `/api/update${fetch ? `?fetch=1${force ? "&force=1" : ""}` : ""}`),
  updateNow: () => req<{ updated: boolean; message: string; from?: string; to?: string }>("POST", "/api/update"),
  system: () => req<System>("GET", "/api/system"),
  config: () => req<Config>("GET", "/api/config"),
  saveConfig: (text: string) => req<Config>("PUT", "/api/config/raw", { text }),
  doctor: () => fetch("/api/doctor").then((r) => r.text()),
  sparknlp: () => req<SparkNlp>("GET", "/api/sparknlp"),
  sparknlpInstall: () => req<{ started: boolean; packages: string[] }>("POST", "/api/sparknlp/install"),
  saveLicense: (text: string) => req<{ ok: boolean }>("PUT", "/api/config/license", { text }),
  saveConnection: (values: Record<string, string>) => req<{ names: string[] }>("PUT", "/api/config/connection", { values }),
  saveShift: (days: number, seconds: number, replace: boolean) => req<{ ok: boolean }>("PUT", "/api/config/shift", { days, seconds, replace }),
  jobs: () => req<Job[]>("GET", "/api/jobs"),
  times: () => req<{ steps: StepTimes[]; jobs: JobTimes[] }>("GET", "/api/times"),
  schemaTimes: (step: string) => req<{ step: string; schemas: SchemaTimes[]; tables: TimedTable[] }>("GET", `/api/times/schemas?step=${encodeURIComponent(step)}`),
  jobTimes: (name: string) => req<JobTimes>("GET", `/api/times/${encodeURIComponent(name)}`),
  job: (name: string) => req<Job>("GET", `/api/jobs/${encodeURIComponent(name)}`),
  stop: (name: string) => req<Job>("POST", `/api/jobs/${encodeURIComponent(name)}/stop`),
  start: (stage: string, params: Record<string, any>) => req<Job>("POST", `/api/stages/${stage}/start`, { params }),
  items: () => req<Items>("GET", "/api/review/items"),
  detail: (column: string, scope: string) => req<Detail>("GET", `/api/review/detail?column=${encodeURIComponent(column)}&scope=${encodeURIComponent(scope)}`),
  act: (body: Record<string, any>) => req<{ message: string }>("POST", "/api/review/action", body),
  tables: () => req<Tables>("GET", "/api/tables"),
  runTable: (table: string) => req<Job>("POST", "/api/tables/run", { table }),
  understand: () => req<Understand>("GET", "/api/understand"),
  understandAct: (body: Record<string, any>) => req<{ message: string }>("POST", "/api/understand/action", body),
  understandColumns: (tables: string[]) => req<Record<string, UColumn[]>>("POST", "/api/understand/columns", { tables }),
  fieldInfo: (path: string) => req<{ placeholder?: string; text?: string; actions?: { label: string; params: Record<string, any> }[] }>("GET", `/api/${path}`),
  pipelines: () => req<Pipelines>("GET", "/api/pipelines"),
  newPipeline: (name: string, scope?: Record<string, string[]>) => req<{ name: string }>("POST", "/api/pipelines", { name, scope }),
  understandOverlap: (child: string[], parent: string[]) => req<UOverlap>("POST", "/api/understand/overlap", { child, parent }),
  saveSourceUrl: (url: string) => req<{ message: string }>("PUT", "/api/config/source_url", { url }),
  setUnderstand: (p: { max_pairs?: number }) => req<Config>("PUT", "/api/config/understand", p),
  setProfile: (p: { sample_rows?: number; tail?: boolean; longest?: boolean }) => req<Config>("PUT", "/api/config/profile", p),
  setClassify: (p: { code_words?: string[]; phi_guard?: boolean }) => req<Config>("PUT", "/api/config/classify", p),
  scopeTables: () => req<{ schemas: { schema: string; tables: { table: string; rows: number | null }[] }[]; discovered: boolean }>("GET", "/api/scope/tables"),
  setScope: (scope: Record<string, string[]>) => req<Config>("PUT", "/api/config/scope", { scope }),
  setSource: (kind: string, path = "") => req<Config>("PUT", "/api/config/source", { kind, path }),
  testSource: () => req<{ ok: boolean; kind: string; message: string; seconds?: number }>("POST", "/api/config/source/test"),
};

export interface PipeStep { stage: string; job: Job | null; stale: boolean; newer?: string[]; todo?: string | null }
export interface Pipeline { name: string; scope: Record<string, string[]>; made: string | null; steps: PipeStep[]; running: number }
export interface Pipelines { pipelines: Pipeline[]; current: string }
