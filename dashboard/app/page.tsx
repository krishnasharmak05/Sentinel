"use client";

import { useCallback, useEffect, useState } from "react";

type Metrics = {
  conversations: { total: number; by_lifecycle: Record<string, number> };
  decisions: {
    total: number;
    by_decision: Record<string, number>;
    latest: Array<{
      conversation_id: string;
      decision: string;
      finding_count: number;
      created_at: string;
    }>;
  };
  findings: {
    total: number;
    by_severity: Record<string, number>;
    by_status: Record<string, number>;
    by_detector: Record<string, number>;
  };
  verification: { runs: number; latency_ms: Record<string, number> };
  semantic: {
    calls: number;
    by_status: Record<string, number>;
    latency_ms: Record<string, number>;
  };
  outbox: { by_status: Record<string, number> };
};

const apiUrl = process.env.NEXT_PUBLIC_SENTINEL_API_URL ?? "http://127.0.0.1:8000";

function count(values: Record<string, number>, key: string) {
  return values[key] ?? 0;
}

export default function Home() {
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const response = await fetch(`${apiUrl}/v1/metrics/summary`, {
        headers: apiKey ? { "X-API-Key": apiKey } : {},
        cache: "no-store",
      });
      if (!response.ok) throw new Error(`API request failed (${response.status})`);
      setMetrics((await response.json()) as Metrics);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Unable to load metrics");
    } finally {
      setLoading(false);
    }
  }, [apiKey]);

  useEffect(() => {
    const stored = window.localStorage.getItem("sentinel-api-key");
    if (stored) setApiKey(stored);
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  function saveKey(value: string) {
    setApiKey(value);
    window.localStorage.setItem("sentinel-api-key", value);
  }

  return (
    <main className="shell">
      <header className="topbar">
        <div>
          <p className="eyebrow">SENTINEL / SAFETY OPERATIONS</p>
          <h1>Review command center</h1>
          <p className="subtitle">
            Evidence-linked decisions for autonomous voice-agent conversations.
          </p>
        </div>
        <div className="connection">
          <span className={metrics ? "dot live" : "dot"} />
          {metrics ? "API connected" : "Waiting for API"}
        </div>
      </header>

      <section className="toolbar panel">
        <label>
          API key
          <input
            type="password"
            value={apiKey}
            onChange={(event) => saveKey(event.target.value)}
            placeholder="Optional unless API protection is enabled"
          />
        </label>
        <button onClick={() => void load()} disabled={loading}>
          {loading ? "Refreshing…" : "Refresh data"}
        </button>
        <span className="endpoint">{apiUrl}</span>
      </section>

      {error && <div className="error panel">{error}</div>}

      {!metrics && !error && <div className="empty panel">Loading audit metrics…</div>}

      {metrics && (
        <>
          <section className="cards">
            <MetricCard label="Conversations" value={metrics.conversations.total} detail={formatCounts(metrics.conversations.by_lifecycle)} />
            <MetricCard label="Decisions" value={metrics.decisions.total} detail={formatCounts(metrics.decisions.by_decision)} />
            <MetricCard label="Findings" value={metrics.findings.total} detail={formatCounts(metrics.findings.by_severity)} />
            <MetricCard label="Verification p50" value={`${metrics.verification.latency_ms.p50 ?? 0} ms`} detail={`p95 ${metrics.verification.latency_ms.p95 ?? "—"} ms`} />
            <MetricCard label="Semantic calls" value={metrics.semantic.calls} detail={formatCounts(metrics.semantic.by_status)} />
            <MetricCard label="Queued work" value={count(metrics.outbox.by_status, "pending")} detail={formatCounts(metrics.outbox.by_status)} />
          </section>

          <section className="content-grid">
            <div className="panel">
              <div className="section-heading">
                <div>
                  <p className="eyebrow">AUDIT STREAM</p>
                  <h2>Recent decisions</h2>
                </div>
                <span className="muted">{metrics.decisions.latest.length} shown</span>
              </div>
              <div className="table-wrap">
                <table>
                  <thead><tr><th>Conversation</th><th>Decision</th><th>Findings</th><th>Created</th></tr></thead>
                  <tbody>
                    {metrics.decisions.latest.map((row) => (
                      <tr key={`${row.conversation_id}-${row.created_at}`}>
                        <td><a className="conversation-link" href={`/conversations/${row.conversation_id}`}><code>{row.conversation_id}</code></a></td>
                        <td><Status value={row.decision} /></td>
                        <td>{row.finding_count}</td>
                        <td>{new Date(row.created_at).toLocaleString()}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
            <div className="panel">
              <div className="section-heading"><div><p className="eyebrow">COVERAGE</p><h2>Finding sources</h2></div></div>
              <Bars values={metrics.findings.by_detector} />
              <div className="section-heading compact"><div><p className="eyebrow">SEMANTIC PROVIDER</p><h2>Latency</h2></div></div>
              <p className="large-number">{metrics.semantic.latency_ms.p50 ?? "—"}<small> ms p50</small></p>
              <p className="muted">{metrics.semantic.latency_ms.count ?? 0} persisted provider calls</p>
            </div>
          </section>
        </>
      )}
    </main>
  );
}

function MetricCard({ label, value, detail }: { label: string; value: number | string; detail: string }) {
  return <article className="metric-card"><p>{label}</p><strong>{value}</strong><span>{detail || "No data"}</span></article>;
}

function Status({ value }: { value: string }) {
  return <span className={`status status-${value.toLowerCase()}`}>{value}</span>;
}

function Bars({ values }: { values: Record<string, number> }) {
  const max = Math.max(...Object.values(values), 1);
  return <div className="bars">{Object.entries(values).map(([key, value]) => (
    <div className="bar-row" key={key}><span>{key}</span><div><i style={{ width: `${(value / max) * 100}%` }} /></div><b>{value}</b></div>
  ))}</div>;
}

function formatCounts(values: Record<string, number>) {
  return Object.entries(values).map(([key, value]) => `${key}: ${value}`).join(" · ");
}
