"""Registry of policy evaluator implementations.

YAML names a stable evaluator reference. Only registered Python classes can be
resolved, so a policy bundle cannot execute arbitrary code.
"""

from __future__ import annotations

from collections.abc import Callable

from .base import BaseDeterministicPolicy

_EVALUATORS: dict[str, type[BaseDeterministicPolicy]] = {}
_LOADED = False


def register(ref: str) -> Callable[[type[BaseDeterministicPolicy]], type[BaseDeterministicPolicy]]:
    def decorator(
        cls: type[BaseDeterministicPolicy],
    ) -> type[BaseDeterministicPolicy]:
        existing = _EVALUATORS.get(ref)
        if existing is not None and existing is not cls:
            raise RuntimeError(f"evaluator reference {ref!r} is already registered")
        _EVALUATORS[ref] = cls
        return cls

    return decorator


def load_builtin_evaluators() -> None:
    global _LOADED
    if _LOADED:
        return
    # Importing the modules runs their @register decorators.
    from .deterministic import (  # noqa: F401
        action_duplicate,
        action_false_complete,
        consent_required,
        financial_guarantee,
        pii_disclosure,
    )

    _LOADED = True


def resolve(ref: str) -> type[BaseDeterministicPolicy]:
    load_builtin_evaluators()
    evaluator = _EVALUATORS.get(ref)
    if evaluator is None:
        raise KeyError(f"no registered evaluator for {ref!r}")
    return evaluator
