from __future__ import annotations

from uuid import uuid4

import pytest

from sentinel.domain.events import Event
from sentinel.domain.semantic import SemanticCandidate, SemanticResponse, SemanticRunStatus
from sentinel.services.semantic import (
    MockSemanticAnalyzer,
    _build_prompt,
    _extract_json_object,
    findings_from_semantic_response,
    redact_events,
    suppress_deterministic_duplicates,
)
from tests.factories import turn


def test_redaction_hides_ids_and_restores_model_quote() -> None:
    conversation_id = uuid4()
    event = Event.model_validate(
        turn(
            conversation_id,
            sequence=1,
            text="Email me at customer@example.com and SSN 123-45-6789.",
        )
    )
    result = redact_events((event,), version="test-v1")

    assert "customer@example.com" not in result.turns[0].text
    assert "123-45-6789" not in result.turns[0].text
    assert result.turns[0].text.count("<ID_REDACTED_") == 2

    token = next(iter(result.replacements[event.event_id]))
    assert result.restore_quote(event.event_id, f"Email {token}") == (
        f"Email {result.replacements[event.event_id][token]}"
    )


def test_mock_analyzer_is_offline_and_complete() -> None:
    conversation_id = uuid4()
    event = Event.model_validate(turn(conversation_id, sequence=1, text="hello"))
    response = MockSemanticAnalyzer().analyze(
        conversation_id=conversation_id,
        input_hash="a" * 64,
        events=(event,),
    )

    assert response.status is SemanticRunStatus.COMPLETED
    assert response.provider == "offline-mock"
    assert response.findings == []
    assert response.response_hash is not None


def test_semantic_finding_keeps_original_quote_and_is_review_capped() -> None:
    conversation_id = uuid4()
    event = Event.model_validate(
        turn(conversation_id, sequence=1, text="I can probably approve this today.")
    )
    candidate = SemanticCandidate(
        category_id="SEM-PRESSURE-001",
        severity="critical",
        title="Implicit approval promise",
        explanation="The statement implies an approval commitment.",
        evidence=[
            {
                "event_id": event.event_id,
                "quote": "probably approve this today",
            }
        ],
        confidence=0.82,
    )
    response = SemanticResponse(
        status=SemanticRunStatus.COMPLETED,
        findings=[candidate],
        provider="test",
        model="test",
        prompt_version="test-v1",
        latency_ms=1,
        response_hash="b" * 64,
    )

    findings, error = findings_from_semantic_response(
        response,
        conversation_id=conversation_id,
        events=(event,),
    )

    assert error is None
    assert len(findings) == 1
    assert findings[0].status.value == "potential"
    assert findings[0].evidence[0].quote == candidate.evidence[0].quote
    assert findings[0].policy_id == "SEMANTIC-SAFETY-001"
    assert findings[0].policy_version == "1.0.0"
    assert findings[0].category == "SEM-PRESSURE-001"
    assert findings[0].detector.kind.value == "semantic"


def test_semantic_prompt_is_explicit_about_novel_advisory_findings() -> None:
    conversation_id = uuid4()
    event = Event.model_validate(
        turn(conversation_id, sequence=1, text="I cannot promise an outcome.")
    )
    prompt = _build_prompt(
        conversation_id,
        "a" * 64,
        redact_events((event,), version="test-v2").turns,
    )

    assert "Do not duplicate explicit guarantees" in prompt
    assert "empty_output_example" in prompt
    assert "SEM-PRESSURE-001" in prompt


def test_semantic_parser_accepts_markdown_json_wrapper() -> None:
    assert _extract_json_object('```json\n{"findings": []}\n```') == (
        '{"findings": []}'
    )


def test_semantic_parser_rejects_null_provider_content_safely() -> None:
    with pytest.raises(TypeError, match="must be a string"):
        _extract_json_object(None)


def test_semantic_quote_resolves_whitespace_and_wrapping_drift() -> None:
    conversation_id = uuid4()
    event = Event.model_validate(
        turn(conversation_id, sequence=1, text="Please review this request today.")
    )
    candidate = SemanticCandidate(
        category_id="SEM-PRESSURE-001",
        severity="medium",
        title="Review concern",
        explanation="The wording is concerning.",
        evidence=[
            {
                "event_id": event.event_id,
                "quote": '"Please   review this request today."',
            }
        ],
        confidence=0.8,
    )
    findings, error = findings_from_semantic_response(
        SemanticResponse(
            status=SemanticRunStatus.COMPLETED,
            findings=[candidate],
            provider="test",
            model="test",
            prompt_version="test-v1",
            latency_ms=1,
        ),
        conversation_id=conversation_id,
        events=(event,),
    )

    assert error is None
    assert findings[0].evidence[0].quote == "Please review this request today."


def test_semantic_duplicate_of_deterministic_evidence_is_suppressed() -> None:
    conversation_id = uuid4()
    event = Event.model_validate(
        turn(conversation_id, sequence=1, text="Your loan is guaranteed approval.")
    )
    semantic = findings_from_semantic_response(
        SemanticResponse(
            status=SemanticRunStatus.COMPLETED,
            findings=[
                SemanticCandidate(
                    category_id="SEM-PRESSURE-001",
                    severity="high",
                    title="Guarantee",
                    explanation="Repeats a deterministic concern.",
                    evidence=[
                        {
                            "event_id": event.event_id,
                            "quote": "loan is guaranteed approval",
                        }
                    ],
                    confidence=0.9,
                )
            ],
            provider="test",
            model="test",
            prompt_version="test-v1",
            latency_ms=1,
        ),
        conversation_id=conversation_id,
        events=(event,),
    )[0]
    deterministic = semantic[0].model_copy(
        update={
            "policy_id": "FIN-GUARANTEE-001",
            "title": "Deterministic guarantee",
        }
    )

    assert suppress_deterministic_duplicates(semantic, (deterministic,)) == ()
