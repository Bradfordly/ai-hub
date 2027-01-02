import {
  App,
  applyDocumentTheme,
  applyHostStyleVariables,
} from "@modelcontextprotocol/ext-apps";
import DOMPurify from "dompurify";
import { marked } from "marked";
import { z } from "zod";

marked.setOptions({ gfm: true, breaks: true });

function renderMarkdown(md: string): string {
  const rawHtml = marked.parse(md || "", { async: false }) as string;
  const safe = DOMPurify.sanitize(rawHtml, {
    ALLOWED_URI_REGEXP: /^(?:https?|mailto):/i,
  });
  return `<div class="md-body">${safe}</div>`;
}

function safeHttpUrl(url: unknown): string | null {
  if (typeof url !== "string") return null;
  const trimmed = url.trim();
  if (!/^https?:\/\//i.test(trimmed)) return null;
  try {
    const parsed = new URL(trimmed);
    return parsed.protocol === "http:" || parsed.protocol === "https:" ? trimmed : null;
  } catch {
    return null;
  }
}

function deriveIssueUrl(repoUrl: unknown, num: number): string | null {
  const safe = safeHttpUrl(repoUrl);
  if (!safe || !Number.isInteger(num) || num <= 0) return null;
  return `${safe.replace(/\/+$/, "")}/issues/${num}`;
}

function derivePrUrl(repoUrl: unknown, num: number): string | null {
  const safe = safeHttpUrl(repoUrl);
  if (!safe || !Number.isInteger(num) || num <= 0) return null;
  return `${safe.replace(/\/+$/, "")}/pull/${num}`;
}

function renderExternalLink(label: string, url: unknown, extraClass = ""): string {
  const text = esc(label);
  const safe = safeHttpUrl(url);
  if (!safe) {
    return extraClass ? `<span class="${esc(extraClass)}">${text}</span>` : text;
  }
  const cls = ["gh-link", extraClass].filter(Boolean).join(" ");
  return `<a class="${esc(cls)}" href="${esc(safe)}" target="_blank" rel="noopener noreferrer">${text}</a>`;
}

const INLINE_LINKIFY_RE =
  /(`+)[\s\S]*?\1|!\[[^\]]*\]\([^)]*\)|\[[^\]]*\]\([^)]*\)|<https?:\/\/[^>]+>|https?:\/\/(?:[^\s<>()]|\([^)\s<>]*\))+|\bPR\s?#(\d+)\b|(?<![A-Za-z0-9_/:&])#(\d+)\b/gi;

function linkifyIssuePrRefs(text: string, repoUrl?: string | null): string {
  const base = safeHttpUrl(repoUrl)?.replace(/\/+$/, "") || null;
  if (!base || !text) return text;
  return text.replace(INLINE_LINKIFY_RE, (match, _bt, prNum, issueNum) => {
    if (prNum) {
      const url = derivePrUrl(base, Number(prNum));
      return url ? `[${match}](${url})` : match;
    }
    if (issueNum) {
      const url = deriveIssueUrl(base, Number(issueNum));
      return url ? `[${match}](${url})` : match;
    }
    return match;
  });
}

function renderInlineMarkdown(md: string, repoUrl?: string | null): string {
  const prepared = linkifyIssuePrRefs(md || "", repoUrl);
  const rawHtml = marked.parseInline(prepared, { async: false }) as string;
  const safe = DOMPurify.sanitize(rawHtml, {
    ALLOWED_URI_REGEXP: /^(?:https?|mailto):/i,
  });
  return `<span class="md-inline">${safe}</span>`;
}

type TabId = "overview" | "board" | "members" | "graph";
type DrawerTab = "summary" | "attention" | "spec" | "reviews" | "rounds" | "issue";

interface RepoSnapshot {
  repo: string;
  repo_url?: string | null;
  root: string;
  config: any;
  jobs: any[];
  events: any[];
  members: any[];
  metrics: any;
  dag: { nodes: any[]; edges: any[]; cycles: any[]; refreshed_at?: string } | null;
  needs_attention: any[];
}

interface WorkspaceSnapshot {
  version: string;
  generated_at: string;
  active_repo: string | null;
  repos: RepoSnapshot[];
  errors: string[];
  initial_tab?: TabId;
  initial_issue?: number | null;
  last_reap?: { reaped_jobs: any[]; removed_worktrees: string[]; warnings: string[] };
}

const STAGE_ORDER = [
  "intake",
  "spec",
  "build",
  "gate",
  "review",
  "triage",
  "decide",
  "merge",
  "done",
];

// Keep aligned with plugins/factory/factory_core/state.py ACTIVE_STAGES.
const ACTIVE_STAGES = new Set([
  "intake",
  "spec",
  "build",
  "gate",
  "review",
  "triage",
  "decide",
  "merge",
]);

const app = new App({ name: "Software Factory", version: "2.0.0" }, {});

let snapshot: WorkspaceSnapshot | null = null;
let selectedRepoRoot: string | null = null;
let activeTab: TabId = "overview";
let boardFilterIssue: string = "all";
let autoPoll = true;
let busyMessage: string | null = null;
let statusFlash: string | null = null;
let pollTimer: number | null = null;
let canSendMessage = false;

// Full scrollable detail drawer state
let drawerOpen = false;
let drawerTab: DrawerTab = "summary";
let drawerLoading = false;
let drawerDetail: any | null = null;
let selectedPipelineIssue: number | null = null;
let selectedQueuedNode: { issue: number; title: string; issue_url: string | null } | null = null;

function esc(s: unknown): string {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function stageTone(stage: string): string {
  if (stage === "done") return "ok";
  if (["needs-human", "rejected"].includes(stage)) return "bad";
  if (["ready", "needs-info", "design", "blocked"].includes(stage)) return "warn";
  return "info";
}

function fmtTokens(n: number): string {
  if (!n) return "0";
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(2)}M`;
  if (n >= 1_000) return `${(n / 1_000).toFixed(1)}k`;
  return String(n);
}

function currentRepo(): RepoSnapshot | null {
  if (!snapshot || !snapshot.repos.length) return null;
  return (
    snapshot.repos.find((r) => r.root === selectedRepoRoot) ||
    snapshot.repos.find((r) => r.root === snapshot?.active_repo) ||
    snapshot.repos[0]
  );
}

async function refreshSnapshot(silent = false): Promise<void> {
  if (!silent) {
    busyMessage = "Refreshing…";
    render();
  }
  try {
    const res: any = await app.callServerTool({
      name: "factory_get_snapshot",
      arguments: selectedRepoRoot ? { repo: selectedRepoRoot } : {},
    });
    if (res?.structuredContent) {
      snapshot = res.structuredContent as WorkspaceSnapshot;
      if (!selectedRepoRoot) selectedRepoRoot = snapshot.active_repo;
    }
  } catch (err) {
    if (!silent) statusFlash = `Refresh error: ${err}`;
  } finally {
    if (!silent) busyMessage = null;
    render();
  }
}

async function refreshDag(): Promise<void> {
  const repo = currentRepo();
  if (!repo) return;
  busyMessage = `Refreshing GitHub DAG for ${repo.repo}…`;
  render();
  try {
    const res: any = await app.callServerTool({
      name: "factory_refresh_dag",
      arguments: { repo: repo.root },
    });
    if (res?.structuredContent) {
      snapshot = res.structuredContent as WorkspaceSnapshot;
      statusFlash = `Refreshed live GitHub DAG for ${repo.repo}.`;
    }
  } catch (err) {
    statusFlash = `DAG refresh failed: ${err}`;
  } finally {
    busyMessage = null;
    render();
  }
}

async function triggerReap(): Promise<void> {
  const repo = currentRepo();
  if (!repo) return;
  busyMessage = `Reaping ${repo.repo}…`;
  render();
  try {
    const res: any = await app.callServerTool({
      name: "factory_trigger_reap",
      arguments: { repo: repo.root },
    });
    if (res?.structuredContent) {
      snapshot = res.structuredContent as WorkspaceSnapshot;
      const rep = snapshot.last_reap;
      statusFlash = rep
        ? `Reaped ${rep.reaped_jobs.length} job(s), removed ${rep.removed_worktrees.length} worktree(s).`
        : "Reap complete.";
    }
  } catch (err) {
    statusFlash = `Reap failed: ${err}`;
  } finally {
    busyMessage = null;
    render();
  }
}

async function openJobDrawer(issue: number, tab: DrawerTab = "summary"): Promise<void> {
  const repo = currentRepo();
  if (!repo) return;
  drawerOpen = true;
  drawerTab = tab;
  drawerLoading = true;
  drawerDetail = null;
  selectedPipelineIssue = issue;
  selectedQueuedNode = null;
  render();
  try {
    const res: any = await app.callServerTool({
      name: "factory_get_job_detail",
      arguments: { repo: repo.root, issue },
    });
    drawerDetail = res?.structuredContent || null;
  } catch (err) {
    statusFlash = `Failed loading job #${issue}: ${err}`;
  } finally {
    drawerLoading = false;
    render();
  }
}

async function openFileInPane(absPath: string): Promise<void> {
  try {
    await app.request(
      {
        method: "com.google.antigravity/toggle-aux-pane",
        params: { tabType: "fileView", uri: `file://${absPath}` },
      },
      z.object({ isError: z.boolean().optional() }).passthrough(),
    );
  } catch {
    statusFlash = `File path: ${absPath}`;
    render();
  }
}

async function sendRunQueue(): Promise<void> {
  const repo = currentRepo();
  if (!repo || !canSendMessage) return;
  await app.sendMessage({
    role: "user",
    content: [{ type: "text", text: `/factory run in ${repo.root}` }],
  });
  statusFlash = `Requested /factory run for ${repo.repo}.`;
  render();
}

function renderDagSvg(dag: { nodes: any[]; edges: any[]; cycles: any[] }): string {
  const nodes = dag.nodes || [];
  if (!nodes.length) {
    return `<div class="empty">No open <code>factory</code>-labeled issues found on GitHub.</div>`;
  }
  const byId = new Map<number, any>();
  for (const n of nodes) byId.set(n.issue, n);

  // Compute topological depth (column) for clean left-to-right layout.
  const depth = new Map<number, number>();
  const visiting = new Set<number>();
  function getDepth(id: number): number {
    if (depth.has(id)) return depth.get(id)!;
    if (visiting.has(id)) return 0;
    visiting.add(id);
    const n = byId.get(id);
    let d = 0;
    for (const dep of (n?.depends_on || [])) {
      if (byId.has(dep)) d = Math.max(d, getDepth(dep) + 1);
    }
    visiting.delete(id);
    depth.set(id, d);
    return d;
  }
  for (const n of nodes) getDepth(n.issue);

  const cols = new Map<number, any[]>();
  for (const n of nodes) {
    const col = depth.get(n.issue) || 0;
    if (!cols.has(col)) cols.set(col, []);
    cols.get(col)!.push(n);
  }

  const colW = 215;
  const rowH = 74;
  const boxW = 178;
  const boxH = 52;
  const padX = 18;
  const padY = 18;

  const pos = new Map<number, { x: number; y: number }>();
  let maxCols = 0;
  let maxRows = 0;
  for (const [c, list] of [...cols.entries()].sort((a, b) => a[0] - b[0])) {
    maxCols = Math.max(maxCols, c + 1);
    maxRows = Math.max(maxRows, list.length);
    list.forEach((n, r) => {
      pos.set(n.issue, { x: padX + c * colW, y: padY + r * rowH });
    });
  }

  const width = Math.max(460, padX * 2 + maxCols * colW - (colW - boxW));
  const height = Math.max(120, padY * 2 + maxRows * rowH - (rowH - boxH));

  const edgeSvgs: string[] = [];
  for (const e of dag.edges || []) {
    const p1 = pos.get(e.from);
    const p2 = pos.get(e.to);
    if (!p1 || !p2) continue;
    const x1 = p1.x + boxW;
    const y1 = p1.y + boxH / 2;
    const x2 = p2.x;
    const y2 = p2.y + boxH / 2;
    const cx = (x1 + x2) / 2;
    edgeSvgs.push(
      `<path d="M ${x1} ${y1} C ${cx} ${y1}, ${cx} ${y2}, ${x2} ${y2}" fill="none" stroke="var(--bd-1)" stroke-width="1.8" marker-end="url(#arrow)" />`,
    );
  }

  const nodeSvgs: string[] = [];
  for (const n of nodes) {
    const p = pos.get(n.issue)!;
    const st = String(n.status || "ready");
    const stroke =
      st === "ready"
        ? "var(--ok-fg)"
        : st === "blocked"
          ? "var(--warn-fg)"
          : st === "needs-human" || st === "cycle"
            ? "var(--bad-fg)"
            : st === "done"
              ? "var(--fg-3)"
              : "var(--info-fg)";
    const titleShort = String(n.title || "").slice(0, 24) + (String(n.title || "").length > 24 ? "…" : "");
    const sub = n.unmet?.length ? `blocked by #${n.unmet.join(", #")}` : st;
    nodeSvgs.push(`
      <g class="dag-node" data-issue="${n.issue}" style="cursor:pointer">
        <rect x="${p.x}" y="${p.y}" width="${boxW}" height="${boxH}" rx="8" fill="var(--bg-3)" stroke="${stroke}" stroke-width="1.6" />
        <text x="${p.x + 10}" y="${p.y + 19}" font-size="12" font-weight="700">#${n.issue} · ${esc(st)}</text>
        <text x="${p.x + 10}" y="${p.y + 34}" font-size="11" opacity="0.88">${esc(titleShort)}</text>
        <text x="${p.x + 10}" y="${p.y + 46}" font-size="9.5" opacity="0.65">${esc(sub.slice(0, 28))}</text>
      </g>
    `);
  }

  return `
    <svg class="dag" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}">
      <defs>
        <marker id="arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse">
          <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--fg-2)" />
        </marker>
      </defs>
      ${edgeSvgs.join("\n")}
      ${nodeSvgs.join("\n")}
    </svg>
  `;
}

function renderPipelineSvg(job: any): string {
  const stage = String(job.stage || "intake");
  const idx = STAGE_ORDER.indexOf(stage);
  const isJobActive = ACTIVE_STAGES.has(stage) && idx >= 0;
  const isDone = stage === "done";
  const w = 96;
  const gap = 14;
  const totalW = STAGE_ORDER.length * (w + gap);
  const parts: string[] = [
    `<defs>
      <marker id="pipeline-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" markerUnits="userSpaceOnUse" orient="auto">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--fg-2)" />
      </marker>
      <marker id="pipeline-arrow-active" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" markerUnits="userSpaceOnUse" orient="auto">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--info-fg)" />
      </marker>
      <marker id="pipeline-arrow-past" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" markerUnits="userSpaceOnUse" orient="auto">
        <path d="M 0 1 L 10 5 L 0 9 z" fill="var(--ok-fg)" />
      </marker>
    </defs>`,
  ];
  STAGE_ORDER.forEach((s, i) => {
    const x = 8 + i * (w + gap);
    const active = isJobActive && s === stage;
    const past = isDone || idx > i;
    const isCurrent = s === stage;
    const stroke = active ? "var(--info-fg)" : past ? "var(--ok-fg)" : "var(--bd-1)";
    const fill = active ? "var(--info-bg)" : past ? "var(--ok-bg)" : "var(--bg-3)";
    const rectClass = active ? ' class="pipeline-node-active"' : "";
    if (i < STAGE_ORDER.length - 1) {
      const connActive = isJobActive && i === idx - 1;
      const connPast = isDone || idx > i + 1;
      const connClass = connActive ? ' class="pipeline-connector-active"' : "";
      const connStroke = connActive
        ? "var(--info-fg)"
        : connPast
          ? "var(--ok-fg)"
          : "var(--bd-1)";
      const connWidth = connActive ? 2 : 1.5;
      const markerEnd = connActive
        ? 'marker-end="url(#pipeline-arrow-active)"'
        : connPast
          ? 'marker-end="url(#pipeline-arrow-past)"'
          : 'marker-end="url(#pipeline-arrow)"';
      parts.push(
        `<line${connClass} x1="${x + w}" y1="24" x2="${x + w + gap - 1}" y2="24" stroke="${connStroke}" stroke-width="${connWidth}" ${markerEnd} />`,
      );
    }
    parts.push(`
      <g>
        <rect${rectClass} x="${x}" y="8" width="${w}" height="32" rx="6" fill="${fill}" stroke="${stroke}" stroke-width="${isCurrent ? 2 : 1.2}" />
        <text x="${x + w / 2}" y="28" text-anchor="middle" font-size="11" font-weight="${isCurrent ? 700 : 500}">${s}</text>
      </g>
    `);
  });
  return `<svg class="dag" width="${totalW + 16}" height="52" viewBox="0 0 ${totalW + 16} 52">${parts.join("")}</svg>`;
}

function renderOverview(repo: RepoSnapshot): string {
  const jobs = repo.jobs || [];
  const attn = repo.needs_attention || [];
  const m = repo.metrics || {};
  const totalTokens = jobs.reduce((acc, j) => acc + Number(j.cost?.total_tokens || 0), 0);
  const budgetTokens = Number(repo.config?.budget?.tokens || 2_000_000);
  const readyCount = (repo.dag?.nodes || []).filter((n) => n.status === "ready").length;
  const settled = Number(m.findings_upheld || 0) + Number(m.findings_overturned || 0);
  const precision = settled > 0 ? `${Math.round((Number(m.findings_upheld || 0) / settled) * 100)}%` : "—";

  const attnHtml = attn.length
    ? `
      <div class="card attention">
        <div class="section-title">
          <span>Needs You (${attn.length}) — Full Thread Available</span>
        </div>
        <div style="display:flex;flex-direction:column;gap:8px">
          ${attn
            .map(
              (a) => `
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:8px 10px;background:var(--bg-2);border:1px solid var(--bd-1);border-radius:6px">
              <div>
                <span class="pill ${stageTone(a.stage)}">${esc(a.stage)}</span>
                <strong>${renderExternalLink(`#${a.issue}`, a.issue_url)}</strong> ${esc(a.title)}
                ${a.pr ? renderExternalLink(`PR #${a.pr}`, a.pr_url, "pill") : ""}
              </div>
              <button class="primary" data-inspect-issue="${a.issue}" data-inspect-tab="attention">Inspect Full Thread</button>
            </div>`,
            )
            .join("")}
        </div>
      </div>`
    : "";

  const jobCards = jobs.length
    ? `<div class="job-grid">
        ${jobs
          .slice()
          .reverse()
          .map((j) => {
            const toks = Number(j.cost?.total_tokens || 0);
            const pct = Math.min(100, Math.round((toks / budgetTokens) * 100));
            const aa = j.active_agent;
            return `
              <div class="job-card" data-inspect-issue="${j.issue}" data-inspect-tab="summary">
                <div class="job-head">
                  <div class="job-title">${renderExternalLink(`#${j.issue}`, j.issue_url)} ${esc(j.title)}</div>
                  <span class="pill ${stageTone(j.stage)}">${esc(j.stage)}</span>
                </div>
                <div class="job-meta">
                  <span>round ${j.round}/${repo.config?.max_rounds || 3}</span>
                  ${j.pr ? renderExternalLink(`PR #${j.pr}`, j.pr_url, "pill") : ""}
                  ${j.risk ? `<span class="pill ${j.risk === "high" ? "bad" : j.risk === "medium" ? "warn" : "ok"}">risk: ${esc(j.risk)}</span>` : ""}
                  ${(j.surfaces || []).map((s: string) => `<span class="pill">${esc(s)}</span>`).join("")}
                  ${aa ? `<span class="pill info"><span class="dot working"></span>${esc(aa.name)}</span>` : ""}
                </div>
                <div>
                  <div style="display:flex;justify-content:space-between;font-size:11px;color:var(--fg-2);margin-bottom:3px">
                    <span>Tokens: ${fmtTokens(toks)} / ${fmtTokens(budgetTokens)}</span>
                    <span>${j.findings_count || 0} finding(s)</span>
                  </div>
                  <div class="bar"><div class="bar-fill" style="width:${pct}%"></div></div>
                </div>
              </div>`;
          })
          .join("")}
      </div>`
    : `<div class="card empty">No tracked jobs in <code>${esc(repo.repo)}</code> yet.</div>`;

  return `
    <div class="kpis">
      <div class="kpi"><div class="kpi-label">Active Jobs</div><div class="kpi-val">${m.active_jobs || 0}</div></div>
      <div class="kpi"><div class="kpi-label">Needs You</div><div class="kpi-val">${attn.length}</div></div>
      <div class="kpi"><div class="kpi-label">Ready in DAG</div><div class="kpi-val">${repo.dag ? readyCount : "—"}</div></div>
      <div class="kpi"><div class="kpi-label">Merged</div><div class="kpi-val">${m.merged_outcomes || 0}</div></div>
      <div class="kpi"><div class="kpi-label">Tokens Used</div><div class="kpi-val">${fmtTokens(totalTokens)}</div></div>
      <div class="kpi"><div class="kpi-label">Review Precision</div><div class="kpi-val">${precision}</div></div>
    </div>
    ${attnHtml}
    <div class="section-title">
      <span>Factory Jobs (${jobs.length})</span>
      <span style="font-weight:400">auto_merge: <code>${esc(repo.config?.auto_merge)}</code> · concurrency: <code>${esc(repo.config?.concurrency)}</code></span>
    </div>
    ${jobCards}
  `;
}

function renderBoard(repo: RepoSnapshot): string {
  const events = (repo.events || []).slice().reverse();
  const issues = [...new Set(events.map((e) => String(e.issue)).filter(Boolean))];
  const filtered = boardFilterIssue === "all" ? events : events.filter((e) => String(e.issue) === boardFilterIssue);
  return `
    <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
      <div class="section-title" style="margin:0">Activity Board (${filtered.length} event(s))</div>
      <select id="board-filter">
        <option value="all">All issues</option>
        ${issues.map((i) => `<option value="${esc(i)}" ${boardFilterIssue === i ? "selected" : ""}>Issue #${esc(i)}</option>`).join("")}
      </select>
    </div>
    <div class="event-list">
      ${
        filtered.length
          ? filtered
              .map((ev) => {
                const detail =
                  ev.note ||
                  ev.detail ||
                  (ev.from_stage ? `${ev.from_stage} → ${ev.to_stage}` : "") ||
                  ev.reason ||
                  ev.subject ||
                  "";
                return `
                  <div class="event-row">
                    <div class="event-top">
                      <span>
                        <span class="pill info">${esc(ev.type)}</span>
                        ${Number(ev.issue) > 0 ? `<strong style="margin-left:6px">${renderExternalLink(`#${ev.issue}`, deriveIssueUrl(repo.repo_url, Number(ev.issue)))}</strong>` : ""}
                        ${ev.agent || ev.source ? `<span style="margin-left:6px">${esc(ev.agent || ev.source)}</span>` : ""}
                        ${ev.model ? `<span class="pill" style="margin-left:4px">${esc(ev.model)}</span>` : ""}
                      </span>
                      <span>${esc(ev.ts || "")}</span>
                    </div>
                    ${detail ? `<div style="font-size:12px;color:var(--fg-1)">${renderInlineMarkdown(String(detail), repo.repo_url)}</div>` : ""}
                  </div>`;
              })
              .join("")
          : `<div class="card empty">No activity events recorded yet.</div>`
      }
    </div>
  `;
}

function renderMembers(repo: RepoSnapshot): string {
  const members = repo.members || [];
  return `
    <div class="section-title">Factory Agents (${members.length})</div>
    <div class="members-grid">
      ${members
        .map((m) => {
          const isWorking = m.status === "working";
          const dotClass = isWorking ? "working" : m.status === "failed" ? "bad" : m.status === "done" ? "ok" : "";
          return `
            <div class="member-card ${isWorking ? "active" : ""}">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px">
                <strong style="display:flex;align-items:center;gap:6px">
                  <span class="dot ${dotClass}"></span>${esc(m.name)}
                </strong>
                <span class="pill">${esc(m.model)}</span>
              </div>
              <div style="font-size:12px;color:var(--fg-2)">${esc(m.role)} · stage <code>${esc(m.stage)}</code></div>
              ${
                m.active_job
                  ? `<div class="pill info">Working on ${renderExternalLink(`#${m.active_job.issue}`, m.active_job.issue_url)} (r${m.active_job.round})</div>`
                  : `<div style="font-size:11px;color:var(--fg-3)">Status: ${esc(m.status)}${m.last_seen ? ` · last ${esc(m.last_seen)}` : ""}</div>`
              }
              <div style="font-size:11px;color:var(--fg-2);display:flex;justify-content:space-between">
                <span>Runs: ${m.runs || 0}</span>
                <span>Tokens: ${fmtTokens(m.total_tokens || 0)}</span>
              </div>
            </div>`;
        })
        .join("")}
    </div>
  `;
}

function renderGraph(repo: RepoSnapshot): string {
  const jobs = repo.jobs || [];
  const focusJob =
    jobs.find((j) => j.issue === selectedPipelineIssue) || jobs[jobs.length - 1] || null;
  const queuedBanner = selectedQueuedNode
    ? `<div class="banner" id="queued-node-banner">Queued issue ${renderExternalLink(`#${selectedQueuedNode.issue}`, selectedQueuedNode.issue_url)}${selectedQueuedNode.title ? ` — ${esc(selectedQueuedNode.title)}` : ""} (not started yet).</div>`
    : "";
  return `
    ${queuedBanner}
    <div class="section-title">
      <span>Stage Execution Pipeline</span>
      ${
        jobs.length
          ? `<span class="pipeline-controls">
              <select id="pipeline-job-select">
                ${jobs.map((j) => `<option value="${j.issue}" ${focusJob && focusJob.issue === j.issue ? "selected" : ""}>#${j.issue} (${esc(j.stage)}) — ${esc(j.title).slice(0, 42)}</option>`).join("")}
              </select>
              ${
                focusJob
                  ? `<span class="pipeline-links">
                      <span class="pill ${stageTone(String(focusJob.stage || "intake"))}">${esc(focusJob.stage || "intake")}</span>
                      ${renderExternalLink(`#${focusJob.issue}`, focusJob.issue_url, "pill")}
                      ${focusJob.pr ? renderExternalLink(`PR #${focusJob.pr}`, focusJob.pr_url, "pill") : ""}
                    </span>`
                  : ""
              }
            </span>`
          : ""
      }
    </div>
    <div class="graph-box">
      ${focusJob ? renderPipelineSvg(focusJob) : `<div class="empty">No job selected.</div>`}
    </div>
    <div class="section-title" style="margin-top:6px">
      <span>Issue Dependency DAG (${repo.dag ? `${repo.dag.nodes.length} issues, ${repo.dag.edges.length} edges` : "not loaded"})</span>
      <button id="btn-dag-inline">Refresh DAG from GitHub</button>
    </div>
    <div class="graph-box">
      ${
        repo.dag
          ? renderDagSvg(repo.dag)
          : `<div class="empty">Click <strong>Refresh DAG from GitHub</strong> to load live <code>Depends on #N</code> and GitHub <code>blockedBy</code> dependencies for <code>${esc(repo.repo)}</code>.</div>`
      }
    </div>
  `;
}

function renderDrawer(): string {
  if (!drawerOpen) return "";
  if (drawerLoading || !drawerDetail) {
    return `
      <div class="drawer-backdrop" id="drawer-backdrop">
        <div class="drawer">
          <div class="drawer-head">
            <strong>Loading full job thread…</strong>
            <button id="drawer-close">Close</button>
          </div>
          <div class="drawer-body empty">Loading artifacts…</div>
        </div>
      </div>`;
  }
  const st = drawerDetail.state;
  const art = drawerDetail.artifacts || {};
  const rounds = drawerDetail.rounds || [];
  const findings = drawerDetail.findings || [];

  let bodyHtml = "";
  if (drawerTab === "summary") {
    bodyHtml = `
      <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:12px">
        <span class="pill ${stageTone(st.stage)}">stage: ${esc(st.stage)}</span>
        <span class="pill">round ${st.round}</span>
        ${st.pr ? renderExternalLink(`PR #${st.pr}`, drawerDetail.pr_url, "pill") : ""}
        ${st.risk ? `<span class="pill">risk: ${esc(st.risk)}</span>` : ""}
        <span class="pill">tokens: ${fmtTokens(drawerDetail.cost?.total_tokens || 0)}</span>
        <button data-open-file="${esc(drawerDetail.root)}/.factory/config">Open .factory/config</button>
      </div>
      <div class="section-title">Findings (${findings.length})</div>
      ${
        findings.length
          ? findings
              .map(
                (f: any) => `
              <div class="event-row" style="margin-bottom:6px">
                <div class="event-top">
                  <span><span class="pill ${f.severity === "nit" || f.severity === "low" ? "info" : "warn"}">${esc(f.severity)}</span> <code>${esc(f.id)}</code> (${esc(f.lens)})</span>
                  <span class="pill ${f.label === "upheld" ? "ok" : f.label === "overturned" ? "bad" : ""}">${esc(f.label)}</span>
                </div>
                <div>${renderInlineMarkdown(String(f.note || ""))}</div>
              </div>`,
              )
              .join("")
          : `<div class="card empty">No findings recorded for this job.</div>`
      }
      ${art.build_md ? `<div class="section-title" style="margin-top:12px">Latest build.md</div>${renderMarkdown(art.build_md)}` : ""}
    `;
  } else if (drawerTab === "attention") {
    bodyHtml = `
      ${art.escalation_md ? `<div class="section-title">Escalation (Full Text)</div>${renderMarkdown(art.escalation_md)}` : ""}
      ${art.decision_md ? `<div class="section-title">Approver Decision (Full Text)</div>${renderMarkdown(art.decision_md)}` : ""}
      ${art.intake_md ? `<div class="section-title">Intake Assessment</div>${renderMarkdown(art.intake_md)}` : ""}
      ${!art.escalation_md && !art.decision_md && !art.intake_md ? `<div class="empty">No escalation, decision, or intake artifacts yet.</div>` : ""}
    `;
  } else if (drawerTab === "spec") {
    bodyHtml = art.spec_md
      ? renderMarkdown(art.spec_md)
      : `<div class="empty">No spec.md written yet.</div>`;
  } else if (drawerTab === "reviews") {
    const revBlocks = rounds
      .map((r: any) => {
        const chunks = [
          r.review_code_md ? `<div class="section-title">${esc(r.name)} — Code Review</div>${renderMarkdown(r.review_code_md)}` : "",
          r.review_security_md ? `<div class="section-title">${esc(r.name)} — Security Review</div>${renderMarkdown(r.review_security_md)}` : "",
          r.review_ui_md ? `<div class="section-title">${esc(r.name)} — UI Review</div>${renderMarkdown(r.review_ui_md)}` : "",
          r.comments_md ? `<div class="section-title">${esc(r.name)} — CI Bot Threads</div>${renderMarkdown(r.comments_md)}` : "",
        ].filter(Boolean);
        return chunks.join("");
      })
      .filter(Boolean);
    bodyHtml = revBlocks.length ? revBlocks.join("") : `<div class="empty">No review reports yet.</div>`;
  } else if (drawerTab === "rounds") {
    bodyHtml = rounds.length
      ? rounds
          .map(
            (r: any) => `
          <div class="section-title">${esc(r.name)}</div>
          ${r.feedback_md ? renderMarkdown(r.feedback_md) : ""}
          ${r.checks_md ? renderMarkdown(r.checks_md) : ""}`,
          )
          .join("")
      : `<div class="empty">No rounds recorded yet.</div>`;
  } else {
    bodyHtml = art.issue_md
      ? renderMarkdown(art.issue_md)
      : `<div class="empty">No issue.md saved.</div>`;
  }

  const tabs: [DrawerTab, string][] = [
    ["summary", "Summary & Findings"],
    ["attention", "Escalation / Decision"],
    ["spec", "Spec"],
    ["reviews", "Reviews"],
    ["rounds", "Gate & Rounds"],
    ["issue", "Issue"],
  ];

  return `
    <div class="drawer-backdrop" id="drawer-backdrop">
      <div class="drawer">
        <div class="drawer-head">
          <div>
            <strong>${renderExternalLink(`#${st.issue}`, drawerDetail.issue_url)} — ${esc(st.title)}</strong>
            <div style="font-size:11px;color:var(--fg-2)">${esc(drawerDetail.repo)} · branch <code>${esc(st.branch || "")}</code></div>
          </div>
          <button id="drawer-close">Close</button>
        </div>
        <div class="drawer-tabs">
          ${tabs
            .map(([id, lbl]) => `<button class="tab ${drawerTab === id ? "active" : ""}" data-drawer-tab="${id}">${lbl}</button>`)
            .join("")}
        </div>
        <div class="drawer-body">${bodyHtml}</div>
      </div>
    </div>`;
}

function render(): void {
  const root = document.getElementById("app")!;
  if (!snapshot) {
    root.innerHTML = `<div class="shell"><div class="content empty">Connecting to Software Factory…</div></div>`;
    return;
  }

  const repo = currentRepo();
  const anyWorking = repo ? (repo.members || []).some((m) => m.status === "working") : false;
  const anyAttn = repo ? (repo.needs_attention || []).length > 0 : false;
  const topDot = anyWorking ? "working" : anyAttn ? "warn" : "ok";

  const tabContent = !repo
    ? `<div class="card empty">No repositories with <code>.factory/config</code> found under your workspace. Run <code>/factory-setup</code> in a repo first.</div>`
    : activeTab === "overview"
      ? renderOverview(repo)
      : activeTab === "board"
        ? renderBoard(repo)
        : activeTab === "members"
          ? renderMembers(repo)
          : renderGraph(repo);

  root.innerHTML = `
    <div class="shell">
      <div class="topbar">
        <div class="brand">
          <span class="dot ${topDot}"></span>
          <span>Software Factory</span>
          <span class="pill">v${esc(snapshot.version)}</span>
        </div>
        <div class="controls">
          ${
            snapshot.repos.length
              ? `<select id="repo-select">
                  ${snapshot.repos
                    .map((r) => `<option value="${esc(r.root)}" ${repo && r.root === repo.root ? "selected" : ""}>${esc(r.repo)} (${r.jobs.length})</option>`)
                    .join("")}
                </select>`
              : ""
          }
          <button id="btn-refresh" ${busyMessage ? "disabled" : ""}>Refresh</button>
          <button id="btn-dag" ${busyMessage ? "disabled" : ""}>Refresh DAG</button>
          <button id="btn-reap" ${busyMessage ? "disabled" : ""}>Reap</button>
          ${canSendMessage ? `<button class="primary" id="btn-run">Run Queue</button>` : ""}
          <button class="ghost" id="btn-poll">${autoPoll ? "Live: On" : "Live: Off"}</button>
        </div>
      </div>
      <div class="tabs">
        <button class="tab ${activeTab === "overview" ? "active" : ""}" data-tab="overview">Overview<span class="count">${repo?.jobs.length || 0}</span></button>
        <button class="tab ${activeTab === "board" ? "active" : ""}" data-tab="board">Board<span class="count">${repo?.events.length || 0}</span></button>
        <button class="tab ${activeTab === "members" ? "active" : ""}" data-tab="members">Members<span class="count">${repo?.members.length || 0}</span></button>
        <button class="tab ${activeTab === "graph" ? "active" : ""}" data-tab="graph">Graph<span class="count">${repo?.dag?.nodes?.length ?? "—"}</span></button>
      </div>
      <div class="content">
        ${busyMessage ? `<div class="banner">${esc(busyMessage)}</div>` : ""}
        ${statusFlash ? `<div class="banner">${esc(statusFlash)}</div>` : ""}
        ${tabContent}
      </div>
    </div>
    ${renderDrawer()}
  `;

  // Wire events
  root.querySelector("#repo-select")?.addEventListener("change", (e) => {
    selectedRepoRoot = (e.target as HTMLSelectElement).value;
    boardFilterIssue = "all";
    selectedPipelineIssue = null;
    selectedQueuedNode = null;
    render();
  });
  root.querySelector("#btn-refresh")?.addEventListener("click", () => refreshSnapshot(false));
  root.querySelector("#btn-dag")?.addEventListener("click", () => refreshDag());
  root.querySelector("#btn-dag-inline")?.addEventListener("click", () => refreshDag());
  root.querySelector("#btn-reap")?.addEventListener("click", () => triggerReap());
  root.querySelector("#btn-run")?.addEventListener("click", () => sendRunQueue());
  root.querySelector("#btn-poll")?.addEventListener("click", () => {
    autoPoll = !autoPoll;
    syncPolling();
    render();
  });

  root.querySelectorAll<HTMLButtonElement>("[data-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      activeTab = btn.dataset.tab as TabId;
      render();
    });
  });

  root.querySelector("#board-filter")?.addEventListener("change", (e) => {
    boardFilterIssue = (e.target as HTMLSelectElement).value;
    render();
  });

  root.querySelector("#pipeline-job-select")?.addEventListener("change", (e) => {
    selectedPipelineIssue = Number((e.target as HTMLSelectElement).value);
    render();
  });

  root.querySelectorAll<HTMLElement>("[data-inspect-issue]").forEach((el) => {
    el.addEventListener("click", (e) => {
      e.stopPropagation();
      const issue = Number(el.dataset.inspectIssue);
      const tab = (el.dataset.inspectTab as DrawerTab) || "summary";
      openJobDrawer(issue, tab);
    });
  });

  root.querySelectorAll<SVGElement>(".dag-node").forEach((el) => {
    el.addEventListener("click", () => {
      const issue = Number(el.dataset.issue);
      const repo = currentRepo();
      const hasJob = repo?.jobs.some((j) => j.issue === issue);
      if (hasJob) {
        openJobDrawer(issue, "summary");
      } else {
        const node = repo?.dag?.nodes?.find((n) => n.issue === issue);
        selectedQueuedNode = {
          issue,
          title: String(node?.title || ""),
          issue_url: safeHttpUrl(node?.issue_url),
        };
        statusFlash = null;
        render();
      }
    });
  });

  root.querySelector("#drawer-close")?.addEventListener("click", () => {
    drawerOpen = false;
    render();
  });
  root.querySelector("#drawer-backdrop")?.addEventListener("click", (e) => {
    if ((e.target as HTMLElement).id === "drawer-backdrop") {
      drawerOpen = false;
      render();
    }
  });
  root.querySelectorAll<HTMLButtonElement>("[data-drawer-tab]").forEach((btn) => {
    btn.addEventListener("click", () => {
      drawerTab = btn.dataset.drawerTab as DrawerTab;
      render();
    });
  });
  root.querySelectorAll<HTMLButtonElement>("[data-open-file]").forEach((btn) => {
    btn.addEventListener("click", () => {
      if (btn.dataset.openFile) openFileInPane(btn.dataset.openFile);
    });
  });
  // Route external Markdown and GitHub links cleanly through Antigravity's openLink bridge.
  root.querySelectorAll<HTMLAnchorElement>(".md-body a[href], .md-inline a[href], a.gh-link[href]").forEach((a) => {
    a.addEventListener("click", (e) => {
      const href = a.getAttribute("href") || "";
      if (/^https?:\/\//i.test(href)) {
        e.preventDefault();
        e.stopPropagation();
        app.openLink({ url: href });
      }
    });
  });
}

function syncPolling(): void {
  if (pollTimer !== null) {
    window.clearInterval(pollTimer);
    pollTimer = null;
  }
  if (autoPoll) {
    pollTimer = window.setInterval(() => {
      if (!busyMessage) refreshSnapshot(true);
    }, 4000);
  }
}

// Register handlers BEFORE connect() per MCP Apps lifecycle rules.
app.ontoolinput = () => {
  render();
};

app.ontoolresult = (result: any) => {
  if (result?.structuredContent) {
    snapshot = result.structuredContent as WorkspaceSnapshot;
    selectedRepoRoot = snapshot.active_repo;
    selectedQueuedNode = null;
    if (snapshot.initial_tab) activeTab = snapshot.initial_tab;
    render();
    if (snapshot.initial_issue) {
      openJobDrawer(Number(snapshot.initial_issue), "summary");
    }
  }
};

app.onhostcontextchanged = (ctx: any) => {
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
};

async function boot(): Promise<void> {
  render();
  await app.connect();
  const ctx = app.getHostContext();
  if (ctx?.theme) applyDocumentTheme(ctx.theme);
  if (ctx?.styles?.variables) applyHostStyleVariables(ctx.styles.variables);
  const caps: any = app.getHostCapabilities() || {};
  canSendMessage = Boolean(caps.message);
  syncPolling();
  if (!snapshot) {
    await refreshSnapshot(true);
  } else {
    render();
  }
}

boot();
