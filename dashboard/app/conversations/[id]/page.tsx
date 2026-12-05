"use client";

import { useEffect, useState } from "react";

const apiUrl = process.env.NEXT_PUBLIC_SENTINEL_API_URL ?? "http://127.0.0.1:8000";
type Evidence = { event_id: string; quote?: string | null };
type Finding = { severity: string; title: string; explanation: string; evidence: Evidence[] };
type Decision = { decision: string; summary: string; reason_codes: string[]; findings: Finding[]; coverage: { required: number; completed: number; failed: number } };
type Event = { event_id: string; sequence: number; type: string; actor: { role: string }; payload: { text?: string } };

export default function ConversationPage({ params }: { params: Promise<{ id: string }> }) {
  const [conversationId, setConversationId] = useState("");
  const [decision, setDecision] = useState<Decision | null>(null);
  const [events, setEvents] = useState<Event[]>([]);
  const [error, setError] = useState("");

  useEffect(() => {
    void params.then(({ id }) => {
      setConversationId(id);
      const key = window.localStorage.getItem("sentinel-api-key") ?? "";
      const headers: Record<string, string> = key ? { "X-API-Key": key } : {};
      Promise.all([
        fetch(`${apiUrl}/v1/conversations/${id}/decisions/latest`, { headers }),
        fetch(`${apiUrl}/v1/conversations/${id}/events`, { headers }),
      ]).then(async ([decisionResponse, eventsResponse]) => {
        if (!decisionResponse.ok || !eventsResponse.ok) throw new Error("Unable to load conversation review data");
        setDecision((await decisionResponse.json()) as Decision);
        setEvents((await eventsResponse.json()) as Event[]);
      }).catch((reason) => setError(reason instanceof Error ? reason.message : "Request failed"));
    });
  }, [params]);

  return (
    <main className="shell">
      <a className="back-link" href="/">← Back to command center</a>
      <header className="topbar detail-header">
        <div><p className="eyebrow">CONVERSATION REVIEW</p><h1>{conversationId || "Loading…"}</h1><p className="subtitle">Ordered evidence and the latest reproducible decision.</p></div>
        {decision && <span className={`status status-${decision.decision.toLowerCase()}`}>{decision.decision}</span>}
      </header>
      {error && <div className="error panel">{error}</div>}
      {decision && <section className="detail-grid">
        <div className="panel"><div className="section-heading"><div><p className="eyebrow">DECISION</p><h2>Analysis summary</h2></div></div>
          <p>{decision.summary}</p><p className="muted">Reasons: {decision.reason_codes.join(", ") || "none"}</p>
          <p className="muted">Coverage: {decision.coverage.completed}/{decision.coverage.required} analyzers completed; {decision.coverage.failed} failed.</p>
        </div>
        <div className="panel"><div className="section-heading"><div><p className="eyebrow">FINDINGS</p><h2>{decision.findings.length} findings</h2></div></div>
          {decision.findings.length === 0 ? <p className="muted">No findings.</p> : decision.findings.map((finding, index) => <article className="finding" key={`${finding.title}-${index}`}>
            <div className="finding-title"><Status value={finding.severity} /><strong>{finding.title}</strong></div><p>{finding.explanation}</p>
            {finding.evidence.map((evidence) => <blockquote key={evidence.event_id}>“{evidence.quote}” <small>event {evidence.event_id}</small></blockquote>)}
          </article>)}
        </div>
      </section>}
      <section className="panel transcript"><div className="section-heading"><div><p className="eyebrow">EVENT LOG</p><h2>Ordered transcript</h2></div><span className="muted">{events.length} events</span></div>
        {events.map((event) => <article className="event" key={event.event_id}><span className="sequence">{event.sequence}</span><div><strong>{event.actor.role} · {event.type}</strong><p>{event.payload.text ?? JSON.stringify(event.payload)}</p></div></article>)}
      </section>
    </main>
  );
}

function Status({ value }: { value: string }) {
  return <span className={`status status-${value.toLowerCase()}`}>{value}</span>;
}
