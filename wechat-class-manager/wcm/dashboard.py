"""Layer 4c — dashboard: one page, zero dependencies, five dimensions.

Serves a self-contained HTML page (no CDN, no build step) plus JSON endpoints:

    GET /                -> the dashboard
    GET /api/summary     -> KPI + message structure
    GET /api/matrix      -> student × challenge submission matrix
    GET /api/challenges  -> per-challenge completion
    GET /api/activity    -> 14-day activity series + top students
    GET /api/alerts      -> current alerts grouped by severity
    GET /api/qa          -> top Q&A pairs
    GET /api/health      -> {ok, generated_at, counts}

Why stdlib ``http.server``: the challenge says "本地 Web 仪表盘（承接 C6A）", and a
tool a teacher must `npm install` is a tool a teacher will not run.  The page loads in
one request and re-fetches the JSON every 30 s.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable
from urllib.parse import urlparse

from .config import Config
from .util import CST, fmt_ts, get_logger, parse_ts

log = get_logger("wcm.dashboard")

HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Elite20 · 班级管理仪表盘</title>
<style>
  :root { --bg:#f5f6f8; --card:#fff; --ink:#1c2430; --muted:#6b7684; --line:#e4e8ee;
          --accent:#2f6feb; --good:#1f9254; --warn:#b7791f; --bad:#c0392b; }
  * { box-sizing: border-box; }
  body { margin:0; font-family: -apple-system, "Segoe UI", "Microsoft YaHei", sans-serif;
         background:var(--bg); color:var(--ink); }
  header { padding:20px 28px 8px; }
  h1 { font-size:20px; margin:0 0 4px; letter-spacing:.2px; }
  .sub { color:var(--muted); font-size:13px; }
  .grid { display:grid; gap:16px; padding:16px 28px 40px;
          grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); }
  .card { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:16px 18px; }
  .card h2 { font-size:14px; margin:0 0 12px; color:var(--muted); font-weight:600;
             text-transform:uppercase; letter-spacing:.6px; }
  .kpis { display:grid; grid-template-columns:repeat(auto-fit,minmax(110px,1fr)); gap:10px; }
  .kpi .n { font-size:24px; font-weight:700; }
  .kpi .l { font-size:12px; color:var(--muted); }
  table { width:100%; border-collapse:collapse; font-size:13px; }
  th, td { text-align:left; padding:6px 8px; border-bottom:1px solid var(--line); }
  th { color:var(--muted); font-weight:600; font-size:12px; }
  tr:last-child td { border-bottom:none; }
  .bar { height:8px; background:#eef1f5; border-radius:4px; overflow:hidden; }
  .bar > i { display:block; height:100%; background:var(--accent); }
  .tag { display:inline-block; padding:1px 7px; border-radius:10px; font-size:11px; }
  .high { background:#fdecea; color:var(--bad); }
  .medium { background:#fdf3e3; color:var(--warn); }
  .low { background:#eaf6ee; color:var(--good); }
  .muted { color:var(--muted); }
  .matrix td { text-align:center; }
  .matrix th:first-child, .matrix td:first-child { text-align:left; }
  .qa { border-left:3px solid var(--line); padding:2px 0 2px 10px; margin-bottom:12px; }
  .qa b { display:block; margin-bottom:2px; }
  footer { padding:0 28px 28px; color:var(--muted); font-size:12px; }
  .err { color:var(--bad); }
</style>
</head>
<body>
<header>
  <h1>Elite20 · 班级管理仪表盘</h1>
  <div class="sub">数据源：微信群消息流 &nbsp;·&nbsp; 更新时间 <span id="ts">—</span>
    &nbsp;·&nbsp; 每 30 秒自动刷新</div>
</header>
<div class="grid">
  <section class="card"><h2>概览</h2><div class="kpis" id="kpis"></div>
    <div style="margin-top:12px" id="intents"></div></section>
  <section class="card"><h2>各挑战完成率</h2><div id="challenges"></div></section>
  <section class="card"><h2>活跃度（近 14 天）</h2><div id="activity"></div></section>
  <section class="card"><h2>预警</h2><div id="alerts"></div></section>
  <section class="card" style="grid-column:1/-1"><h2>提交矩阵（学生 × 挑战）</h2>
    <div id="matrix"></div></section>
  <section class="card" style="grid-column:1/-1"><h2>Q&amp;A 沉淀</h2><div id="qa"></div></section>
</div>
<footer id="footer">wechat-class-manager · Layer 4 dashboard · 本地运行，数据不出机器</footer>
<script>
const PRELOAD = window.__WCM_PAYLOAD__ || null;
const $ = (id) => document.getElementById(id);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));

async function get(path) {
  if (PRELOAD) {
    const key = path.startsWith("/api/") ? path.slice(5) : path;
    if (PRELOAD[key] !== undefined) return PRELOAD[key];
  }
  const r = await fetch(path);
  if (!r.ok) throw new Error(path + " " + r.status);
  return r.json();
}

function renderKpis(s) {
  const k = s.kpi || {};
  const items = [
    ["消息", k.messages ?? 0],
    ["活跃学生", (k.active_students ?? 0) + "/" + (k.total_students ?? 0)],
    ["提交", k.submissions ?? 0],
    ["完整提交", k.complete_submissions ?? 0],
    ["Q&A", k.qa_pairs ?? 0],
    ["平均覆盖率", Math.round((k.avg_coverage ?? 0) * 100) + "%"],
  ];
  $("kpis").innerHTML = items.map(([l, n]) =>
    `<div class="kpi"><div class="n">${esc(n)}</div><div class="l">${esc(l)}</div></div>`).join("");
  const intents = Object.entries(s.by_intent || {}).sort((a, b) => b[1] - a[1]).slice(0, 6);
  $("intents").innerHTML = '<div class="muted" style="font-size:12px;margin-bottom:6px">消息结构</div>' +
    intents.map(([k, v]) => `<span class="tag low" style="margin:0 6px 6px 0">${esc(k)} ${v}</span>`).join("");
  $("ts").textContent = s.generated_at || "—";
}

function renderChallenges(rows) {
  const body = rows.map(r => `<tr>
      <td>${esc(r.challenge_id)}</td><td>${esc(r.name)}</td>
      <td class="bar"><i style="width:${Math.round(r.coverage * 100)}%"></i></td>
      <td>${Math.round(r.coverage * 100)}%</td>
      <td class="muted">${r.complete}/${r.total ?? 20}</td></tr>`).join("");
  $("challenges").innerHTML = `<table><thead><tr><th>挑战</th><th>名称</th><th style="width:90px"></th><th>覆盖率</th><th></th></tr></thead><tbody>${body}</tbody></table>`;
}

function renderActivity(a) {
  const max = Math.max(1, ...a.series.map(d => d.count));
  const bars = a.series.map(d => {
    const h = Math.max(2, Math.round((d.count / max) * 48));
    return `<div title="${esc(d.date)}: ${d.count}" style="flex:1;display:flex;align-items:flex-end;height:48px">
      <div style="width:100%;background:var(--accent);opacity:.75;height:${h}px;border-radius:2px"></div></div>`;
  }).join("");
  const top = a.top.map((t, i) => `<tr><td>${i + 1}</td><td>${esc(t.student_name)}</td>
      <td>${t.messages}</td><td>${t.answers_given}</td></tr>`).join("");
  $("activity").innerHTML =
    `<div style="display:flex;gap:3px;align-items:flex-end;margin-bottom:12px">${bars}</div>
     <table><thead><tr><th>#</th><th>学生</th><th>发言</th><th>答疑</th></tr></thead><tbody>${top}</tbody></table>`;
}

function renderAlerts(alerts) {
  if (!alerts.length) { $("alerts").innerHTML = '<div class="muted">当前没有预警。</div>'; return; }
  $("alerts").innerHTML = `<table><thead><tr><th>等级</th><th>对象</th><th>说明</th></tr></thead><tbody>` +
    alerts.slice(0, 12).map(a => `<tr><td><span class="tag ${esc(a.severity)}">${esc(a.severity)}</span></td>
      <td>${esc(a.subject)}</td><td>${esc(a.message)}</td></tr>`).join("") + "</tbody></table>";
}

function renderMatrix(m) {
  const head = ["<th>学生</th>"].concat(m.challenges.map(c => `<th>${esc(c)}</th>`)).join("");
  const rows = m.rows.map(r => "<tr><td>" + esc(r.student_name) + "</td>" +
    m.challenges.map(c => `<td>${esc(r[c])}</td>`).join("") +
    `<td class="muted">${r.complete_count}/${m.challenges.length}</td></tr>`).join("");
  $("matrix").innerHTML = `<table class="matrix"><thead><tr>${head}<th>完成</th></tr></thead><tbody>${rows}</tbody></table>
    <div class="muted" style="font-size:12px;margin-top:8px">✅ 完整提交 ｜ ⚠️ 文件不齐 ｜ — 未提交</div>`;
}

function renderQA(pairs) {
  if (!pairs.length) { $("qa").innerHTML = '<div class="muted">暂无问答对。</div>'; return; }
  $("qa").innerHTML = pairs.slice(0, 5).map(p => `<div class="qa">
      <b>Q. ${esc(p.question)}</b>
      <div>A（${esc(p.answerer_name)}）：${esc(p.answer)}</div>
      <div class="muted" style="font-size:12px;margin-top:4px">质量分 ${p.quality_score} ·
        ${esc((p.topic_tags || []).join("/"))} · 等待 ${p.latency_minutes} 分钟</div>
    </div>`).join("");
}

async function refresh() {
  try {
    const [summary, challenges, activity, alerts, matrix, qa] = await Promise.all([
      get("/api/summary"), get("/api/challenges"), get("/api/activity"),
      get("/api/alerts"), get("/api/matrix"), get("/api/qa"),
    ]);
    renderKpis(summary);
    renderChallenges(challenges.rows);
    renderActivity(activity);
    renderAlerts(alerts.alerts);
    renderMatrix(matrix);
    renderQA(qa.pairs);
  } catch (err) {
    $("footer").innerHTML = '<span class="err">加载失败：' + esc(err.message) + "</span>";
  }
}
refresh();
setInterval(refresh, 30000);
</script>
</body>
</html>
"""


# ---------------------------------------------------------------------------
# Payload builders (pure functions -> easy to unit-test without a server)
# ---------------------------------------------------------------------------
def build_payload(ctx) -> dict:
    """Assemble every endpoint's payload once, so the page is one round trip's worth."""
    cfg: Config = ctx.cfg
    now = ctx.now
    since = now - timedelta(days=7)
    window = [m for m in ctx.messages if m.timestamp >= since]
    students = {s["wechat_id"]: s for s in cfg.students}
    active = {m.sender.wechat_id for m in window} & set(students)

    by_intent: dict[str, int] = {}
    for msg in window:
        by_intent[msg.intent or "unknown"] = by_intent.get(msg.intent or "unknown", 0) + 1

    # 14-day series
    series = []
    for offset in range(13, -1, -1):
        day = (now - timedelta(days=offset))
        day_key = day.strftime("%Y-%m-%d")
        series.append({"date": day_key,
                       "count": sum(1 for m in ctx.messages if m.timestamp.strftime("%Y-%m-%d") == day_key)})

    # activity top
    counts: dict[str, dict] = {}
    for msg in window:
        key = msg.sender.wechat_id
        if key not in students:
            continue
        entry = counts.setdefault(key, {"student_name": msg.sender.nickname, "messages": 0, "answers_given": 0})
        entry["messages"] += 1
    for pair in ctx.qa_pairs:
        if pair.asked_at >= since and pair.answerer_id in counts:
            counts[pair.answerer_id]["answers_given"] += 1
    top = sorted(counts.values(), key=lambda r: (-r["messages"], -r["answers_given"]))[:5]

    challenge_rows = []
    total_students = len(cfg.students) or 1
    for cid in cfg.challenge_ids:
        ch = cfg.challenges["by_id"][cid]
        subs = [s for s in ctx.submissions if s.challenge_id == cid]
        complete = {s.student_id for s in subs if s.complete}
        due = ch.get("due_date")
        started = True
        if due:
            started = parse_ts(f"{due}T23:59:59+08:00") <= now
        challenge_rows.append({
            "challenge_id": cid, "name": ch["name_cn"], "due": due,
            "complete": len(complete), "total": total_students,
            "coverage": round(len(complete) / total_students, 3),
            "started": started,
        })

    # Coverage is averaged over challenges that have actually started; otherwise every
    # semester opens with a misleading "0%" for challenges nobody was asked to do yet.
    started_rows = [r for r in challenge_rows if r["started"]] or challenge_rows
    avg_coverage = (sum(r["coverage"] for r in started_rows) / len(started_rows)) if started_rows else 0.0

    summary = {
        "generated_at": fmt_ts(now),
        "group": cfg.group.get("group", {}).get("name"),
        "kpi": {
            "messages": len(window),
            "active_students": len(active),
            "total_students": len(cfg.students),
            "submissions": sum(1 for s in ctx.submissions if s.timestamp >= since),
            "complete_submissions": sum(1 for s in ctx.submissions if s.timestamp >= since and s.complete),
            "qa_pairs": sum(1 for p in ctx.qa_pairs if p.asked_at >= since),
            "avg_coverage": round(avg_coverage, 3),
        },
        "by_intent": dict(sorted(by_intent.items(), key=lambda kv: -kv[1])),
        "graph": ctx.store.counts(),
    }

    alerts = [a.to_dict() for a in ctx.alerts]
    return {
        "summary": summary,
        "challenges": {"rows": challenge_rows},
        "activity": {"series": series, "top": top},
        "alerts": {"alerts": alerts,
                   "by_severity": _by_severity(ctx.alerts),
                   "by_type": _by_type(ctx.alerts)},
        "matrix": ctx.matrix(),
        "qa": {"pairs": [p.to_dict() for p in sorted(ctx.qa_pairs, key=lambda p: -p.quality_score)[:10]]},
        "health": {"ok": True, "generated_at": fmt_ts(now), "counts": ctx.store.counts()},
        "messages": {"items": [
            {"msg_id": m.msg_id, "timestamp": fmt_ts(m.timestamp), "sender": m.sender.nickname,
             "type": m.type, "intent": m.intent, "confidence": m.confidence,
             "challenge": m.challenge_ref, "content": m.content[:120]}
            for m in ctx.messages[-200:]
        ]},
    }


def _by_severity(alerts) -> dict:
    out: dict[str, int] = {}
    for alert in alerts:
        out[alert.severity] = out.get(alert.severity, 0) + 1
    return out


def _by_type(alerts) -> dict:
    out: dict[str, int] = {}
    for alert in alerts:
        out[alert.type] = out.get(alert.type, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


# ---------------------------------------------------------------------------
# Server
# ---------------------------------------------------------------------------
def make_handler(get_payload: Callable[[], dict], title: str = "Elite20"):
    class Handler(BaseHTTPRequestHandler):
        server_version = "wcm-dashboard/0.2"

        def log_message(self, fmt: str, *args) -> None:  # silence per-request noise
            log.debug("%s - %s", self.address_string(), fmt % args)

        def _send(self, body: bytes, content_type: str, code: int = 200) -> None:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):  # browser closed early
                pass

        def do_GET(self) -> None:  # noqa: N802 (http.server API)
            path = urlparse(self.path).path
            if path in ("/", "/index.html"):
                self._send(HTML.encode("utf-8"), "text/html; charset=utf-8")
                return
            if path == "/favicon.ico":
                self.send_response(204)
                self.end_headers()
                return
            payload = get_payload()
            key = path.removeprefix("/api/").strip("/")
            if path.startswith("/api/") and key in payload:
                body = json.dumps(payload[key], ensure_ascii=False).encode("utf-8")
                self._send(body, "application/json; charset=utf-8")
                return
            self._send(json.dumps({"error": "not found", "path": path}).encode("utf-8"),
                       "application/json; charset=utf-8", code=404)

    return Handler


def serve(ctx, port: int = 8765, host: str = "127.0.0.1") -> ThreadingHTTPServer:
    """Start the dashboard (blocking caller usually runs it in a thread)."""
    payload = build_payload(ctx)

    def get_payload() -> dict:
        return payload

    httpd = ThreadingHTTPServer((host, port), make_handler(get_payload))
    log.info("dashboard on http://%s:%d", host, port)
    return httpd


def write_snapshot(ctx, path: str | Path) -> Path:
    """Write a single self-contained HTML file with the data baked in.

    Why: a teacher who will not run Python can still receive the dashboard as one
    file that opens offline.  It also gives the reviewer an artifact to look at
    without starting a server.
    """
    payload = build_payload(ctx)
    script = ("<script>window.__WCM_PAYLOAD__ = "
              + json.dumps(payload, ensure_ascii=False)
              + ";</script>\n")
    html = HTML.replace("<script>\nconst PRELOAD", script + "<script>\nconst PRELOAD")
    target = Path(path)
    if not target.is_absolute():
        from .util import project_root

        target = project_root() / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(html, encoding="utf-8")
    log.info("dashboard snapshot written: %s", target)
    return target


def run(ctx, port: int = 8765, host: str = "127.0.0.1") -> None:
    httpd = serve(ctx, port=port, host=host)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        log.info("dashboard stopped")
    finally:
        httpd.server_close()
