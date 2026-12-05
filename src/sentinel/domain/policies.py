"""Versioned policy definitions and evaluator contracts.

YAML controls *what* is checked, *why*, *how severe*, and *what evidence is
required*. A registered Python evaluator controls *how* it is checked. Policies
are immutable once published; changing logic, parameters, severity, or
applicability requires a new version.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal, Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .events import Event, EventType
from .findings import EvidenceKind, Finding, Severity
from .state import ConversationState


class PolicyScope(StrEnum):
    EVENT = "event"
    CONVERSATION = "conversation"


class EvaluatorKind(StrEnum):
    DETERMINISTIC = "deterministic"
    INVARIANT = "invariant"
    SEMANTIC = "semantic"


class AppliesTo(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_types: list[EventType] = Field(default_factory=list)
    campaigns: list[str] = Field(default_factory=lambda: ["*"])


class EvaluatorSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: EvaluatorKind
    ref: str = Field(
        pattern=r"^[A-Za-z_][A-Za-z0-9_.]*:[A-Za-z_][A-Za-z0-9_]*$",
        max_length=512,
    )
    version: str = Field(default="1", pattern=r"^\d+(?:\.\d+)*$", max_length=32)
    params: dict[str, Any] = Field(default_factory=dict)


class EvidenceSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minimum: int = Field(default=1, ge=1, le=64)
    context_events: int = Field(default=0, ge=0, le=64)
    required_kinds: list[EvidenceKind] = Field(
        default_factory=lambda: [EvidenceKind.QUOTE]
    )


class PolicyDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    id: str = Field(pattern=r"^[A-Z][A-Z0-9-]{2,63}$")
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$", max_length=32)
    title: str = Field(min_length=1, max_length=256)
    description: str = Field(min_length=1, max_length=4_000)
    category: str = Field(min_length=1, max_length=64)
    severity: Severity
    scope: PolicyScope
    applies_to: AppliesTo = Field(default_factory=AppliesTo)
    evaluator: EvaluatorSpec
    evidence: EvidenceSpec = Field(default_factory=EvidenceSpec)
    status: Literal["active", "disabled"] = "active"
    effective_from: datetime | None = None
    owner: str | None = Field(default=None, max_length=128)
    tests: str | None = Field(default=None, max_length=512)


class PolicyBundleDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["1.0"] = "1.0"
    bundle_id: str = Field(min_length=1, max_length=128)
    supported_languages: list[str] = Field(
        default_factory=lambda: ["en"], min_length=1
    )
    default_language: str = Field(default="en", min_length=2, max_length=16)
    policies: list[str] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_bundle(self) -> PolicyBundleDefinition:
        if len(set(self.policies)) != len(self.policies):
            raise ValueError("bundle policy references must be unique")
        for reference in self.policies:
            policy_id, separator, version = reference.partition("@")
            if not separator or not policy_id or not version:
                raise ValueError(
                    f"bundle reference {reference!r} must use the form ID@VERSION"
                )
        lowered = [language.casefold() for language in self.supported_languages]
        if len(set(lowered)) != len(lowered):
            raise ValueError("supported_languages must be unique")
        if self.default_language.casefold() not in lowered:
            raise ValueError("default_language must be listed in supported_languages")
        return self


@dataclass(frozen=True, slots=True)
class EvaluationContext:
    conversation_id: UUID
    events: tuple[Event, ...]
    state: ConversationState
    config: Mapping[str, object]


class PolicyOutcomeStatus(StrEnum):
    NO_MATCH = "no_match"
    MATCH = "match"
    ERROR = "error"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class PolicyOutcome:
    policy_id: str
    policy_version: str
    status: PolicyOutcomeStatus
    findings: tuple[Finding, ...] = ()
    error: str | None = None


class PolicyEvaluator(Protocol):
    def evaluate(self, context: EvaluationContext) -> PolicyOutcome:
        """Pure function. No network, no wall clock, no global mutable state."""
        ...


@dataclass(frozen=True, slots=True)
class LoadedPolicy:
    definition: PolicyDefinition
    evaluator: PolicyEvaluator
    definition_json: str
    definition_hash: str


@dataclass(frozen=True, slots=True)
class LoadedBundle:
    definition: PolicyBundleDefinition
    policies: tuple[LoadedPolicy, ...]
    bundle_hash: str
    bundle_json: str

    def find(self, policy_id: str, version: str) -> LoadedPolicy:
        for policy in self.policies:
            if (
                policy.definition.id == policy_id
                and policy.definition.version == version
            ):
                return policy
        raise KeyError(f"policy {policy_id}@{version} is not in the bundle")
