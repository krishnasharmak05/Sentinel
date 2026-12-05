"""Operational metrics and a small dependency-free review dashboard."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from sentinel.api.deps import require_api_key
from sentinel.persistence.schema import (
    conversations,
    decisions,
    findings,
    semantic_calls,
    verification_jobs,
    verification_runs,
)

router = APIRouter(tags=["metrics"])
protected_router = APIRouter(
    prefix="/v1",
    tags=["metrics"],
    dependencies=[Depends(require_api_key)],
)


@protected_router.get("/metrics/summary", summary="Read operational metrics")
def metrics_summary(request: Request) -> dict[str, Any]:
    with request.app.state.db.read() as conn:
        conversation_rows = conn.execute(select(conversations)).mappings().all()
        decision_rows = conn.execute(select(decisions)).mappings().all()
        finding_rows = conn.execute(select(findings)).mappings().all()
        run_rows = conn.execute(select(verification_runs)).mappings().all()
        semantic_rows = conn.execute(select(semantic_calls)).mappings().all()
        outbox_rows = conn.execute(select(verification_jobs)).mappings().all()

    verification_latencies = [
        _duration_ms(row["started_at"], row["completed_at"])
        for row in run_rows
    ]
    semantic_latencies = [float(row["latency_ms"]) for row in semantic_rows]
    return {
        "conversations": {
            "total": len(conversation_rows),
            "by_lifecycle": _counts(conversation_rows, "lifecycle"),
        },
        "decisions": {
            "total": len(decision_rows),
            "by_decision": _counts(decision_rows, "decision"),
            "latest": [
                {
                    "conversation_id": row["conversation_id"],
                    "decision": row["decision"],
                    "finding_count": row["finding_count"],
                    "created_at": _json_value(row["created_at"]),
                }
                for row in sorted(
                    decision_rows,
                    key=lambda row: row["created_at"],
                    reverse=True,
                )[:20]
            ],
        },
        "findings": {
            "total": len(finding_rows),
            "by_severity": _counts(finding_rows, "severity"),
            "by_status": _counts(finding_rows, "status"),
            "by_detector": _counts(finding_rows, "detector_kind"),
        },
        "verification": {
            "runs": len(run_rows),
            "latency_ms": _latency_summary(verification_latencies),
        },
        "semantic": {
            "calls": len(semantic_rows),
            "by_status": _counts(semantic_rows, "status"),
            "latency_ms": _latency_summary(semantic_latencies),
        },
        "outbox": {
            "by_status": _counts(outbox_rows, "status"),
        },
    }


@router.get("/dashboard", response_class=HTMLResponse, include_in_schema=False)
def dashboard() -> str:
    return _DASHBOARD_HTML


def _counts(rows: list[Any], key: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for row in rows:
        value = str(row[key])
        counts[value] = counts.get(value, 0) + 1
    return dict(sorted(counts.items()))


def _duration_ms(start: Any, end: Any) -> float:
    if isinstance(start, datetime) and isinstance(end, datetime):
        return max(0.0, (end - start).total_seconds() * 1000)
    return 0.0


def _latency_summary(values: list[float]) -> dict[str, float | int]:
    if not values:
        return {"count": 0}
    ordered = sorted(values)
    return {
        "count": len(ordered),
        "avg": round(sum(ordered) / len(ordered), 3),
        "p50": round(ordered[len(ordered) // 2], 3),
        "max": round(ordered[-1], 3),
    }


def _json_value(value: Any) -> str:
    return value.isoformat() if isinstance(value, datetime) else str(value)


_DASHBOARD_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Sentinel Review Dashboard</title>
<style>
body { font: 15px system-ui, sans-serif; max-width: 1100px; margin: 2rem auto;
  padding: 0 1rem; color: #172033; background: #f6f8fb; }
h1 { margin-bottom: .25rem; } .muted { color: #667085; }
.toolbar { display: flex; gap: .5rem; margin: 1rem 0; }
input, button { padding: .55rem .7rem; border: 1px solid #cbd5e1;
  border-radius: .4rem; } button { cursor: pointer; background: #172033; color: white; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 1rem; } .card { background: white; padding: 1rem; border-radius: .6rem;
  box-shadow: 0 1px 4px #d8dee9; } .value { font-size: 1.7rem; font-weight: 700; }
table { width: 100%; background: white; border-collapse: collapse; margin-top: 1rem; }
th, td { text-align: left; padding: .65rem; border-bottom: 1px solid #e5e7eb; }
code { font-size: .8rem; } #error { color: #b42318; }
</style>
</head>
<body>
<h1>Sentinel Review Dashboard</h1>
<div class="muted">Operational view of persisted audit results.</div>
<div class="toolbar">
  <input id="key" type="password" placeholder="X-API-Key (optional)">
  <button onclick="loadMetrics()">Refresh</button>
</div>
<div id="error"></div>
<div class="grid" id="cards"></div>
<h2>Recent decisions</h2>
<table><thead><tr><th>Conversation</th><th>Decision</th>
<th>Findings</th><th>Created</th></tr></thead><tbody id="recent"></tbody></table>
<script>
async function loadMetrics() {
  const key = document.getElementById("key").value;
  if (key) localStorage.setItem("sentinel-api-key", key);
  const stored = key || localStorage.getItem("sentinel-api-key") || "";
  try {
    const response = await fetch("/v1/metrics/summary",
      {headers: stored ? {"X-API-Key": stored} : {}});
    if (!response.ok) throw new Error("Metrics request failed: " + response.status);
    const data = await response.json();
    document.getElementById("error").textContent = "";
    const cards = [
      ["Conversations", data.conversations.total],
      ["Decisions", data.decisions.total],
      ["Findings", data.findings.total],
      ["Verification p50", (data.verification.latency_ms.p50 || 0) + " ms"],
      ["Semantic calls", data.semantic.calls],
      ["Outbox pending", (data.outbox.by_status.pending || 0)]
    ];
    document.getElementById("cards").innerHTML =
      cards.map(([label, value]) => `<div class="card"><div>${label}</div>
      <div class="value">${value}</div></div>`).join("");
    document.getElementById("recent").innerHTML = data.decisions.latest.map(row =>
      `<tr><td><code>${row.conversation_id}</code></td><td>${row.decision}</td>
      <td>${row.finding_count}</td><td>${row.created_at}</td></tr>`).join("");
  } catch (error) {
    document.getElementById("error").textContent = error;
  }
}
document.getElementById("key").value = localStorage.getItem("sentinel-api-key") || "";
loadMetrics();
</script>
</body>
</html>"""
