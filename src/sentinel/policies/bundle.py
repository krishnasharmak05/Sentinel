"""Versioned policy bundles and YAML loading."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml

from sentinel.domain.errors import SentinelError
from sentinel.domain.policies import (
    EvaluatorKind,
    LoadedBundle,
    LoadedPolicy,
    PolicyBundleDefinition,
    PolicyDefinition,
)

from .registry import resolve


class PolicyBundleError(SentinelError):
    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(
            "POLICY_BUNDLE_INVALID",
            message,
            status_code=500,
            details=details or {},
        )


def _canonical_json(payload: object) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def load_bundle(path: Path) -> LoadedBundle:
    if not path.is_file():
        raise PolicyBundleError(
            f"policy bundle file not found: {path}",
            details={"path": str(path)},
        )

    try:
        raw_bundle = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise PolicyBundleError(
            f"policy bundle is not valid YAML: {exc}",
            details={"path": str(path)},
        ) from exc

    try:
        bundle_definition = PolicyBundleDefinition.model_validate(raw_bundle)
    except Exception as exc:
        raise PolicyBundleError(
            f"policy bundle schema validation failed: {exc}",
            details={"path": str(path)},
        ) from exc

    definitions_dir = path.parent / "definitions"
    if not definitions_dir.is_dir():
        raise PolicyBundleError(
            f"policy definitions directory not found: {definitions_dir}",
            details={"path": str(definitions_dir)},
        )

    available: dict[str, PolicyDefinition] = {}
    for definition_path in sorted(definitions_dir.glob("*.yaml")):
        try:
            raw_definition = yaml.safe_load(definition_path.read_text(encoding="utf-8"))
            parsed_definition = PolicyDefinition.model_validate(raw_definition)
        except Exception as exc:
            raise PolicyBundleError(
                f"policy definition {definition_path.name} is invalid: {exc}",
                details={"path": str(definition_path)},
            ) from exc
        definition_reference = f"{parsed_definition.id}@{parsed_definition.version}"
        if definition_reference in available:
            raise PolicyBundleError(
                f"duplicate policy definition: {definition_reference}",
                details={"path": str(definition_path)},
            )
        available[definition_reference] = parsed_definition

    loaded: list[LoadedPolicy] = []
    for reference in bundle_definition.policies:
        resolved_definition = available.get(reference)
        if resolved_definition is None:
            raise PolicyBundleError(
                f"bundle references missing policy definition: {reference}",
                details={"bundle_id": bundle_definition.bundle_id},
            )
        if resolved_definition.status != "active":
            raise PolicyBundleError(
                f"bundle may not reference disabled policy: {reference}",
                details={"bundle_id": bundle_definition.bundle_id},
            )
        if resolved_definition.evaluator.kind is not EvaluatorKind.DETERMINISTIC:
            raise PolicyBundleError(
                "Phase 2 bundles may only contain deterministic policies; "
                f"{reference} uses {resolved_definition.evaluator.kind.value}",
                details={"bundle_id": bundle_definition.bundle_id},
            )

        try:
            evaluator_class = resolve(resolved_definition.evaluator.ref)
        except KeyError as exc:
            raise PolicyBundleError(
                f"no registered evaluator for policy {reference}: {exc}",
                details={"bundle_id": bundle_definition.bundle_id},
            ) from exc

        definition_json = _canonical_json(resolved_definition.model_dump(mode="json"))
        loaded.append(
            LoadedPolicy(
                definition=resolved_definition,
                evaluator=evaluator_class(resolved_definition),
                definition_json=definition_json,
                definition_hash=hashlib.sha256(
                    definition_json.encode("utf-8")
                ).hexdigest(),
            )
        )

    loaded.sort(key=lambda item: (item.definition.id, item.definition.version))
    hash_payload = {
        "schema_version": bundle_definition.schema_version,
        "bundle_id": bundle_definition.bundle_id,
        "supported_languages": [
            language.casefold() for language in bundle_definition.supported_languages
        ],
        "default_language": bundle_definition.default_language.casefold(),
        "policies": [
            policy.definition.model_dump(mode="json")
            for policy in loaded
        ],
    }
    bundle_json = _canonical_json(hash_payload)
    bundle_hash = hashlib.sha256(bundle_json.encode("utf-8")).hexdigest()

    return LoadedBundle(
        definition=bundle_definition,
        policies=tuple(loaded),
        bundle_hash=bundle_hash,
        bundle_json=bundle_json,
    )
