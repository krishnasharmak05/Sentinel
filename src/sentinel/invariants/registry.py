"""Closed registry for invariant implementations."""

from __future__ import annotations

from collections.abc import Callable

from .base import BaseInvariant

_INVARIANTS: dict[str, type[BaseInvariant]] = {}
_LOADED = False


def register(ref: str) -> Callable[[type[BaseInvariant]], type[BaseInvariant]]:
    def decorator(cls: type[BaseInvariant]) -> type[BaseInvariant]:
        if ref in _INVARIANTS and _INVARIANTS[ref] is not cls:
            raise RuntimeError(f"invariant reference {ref!r} is already registered")
        _INVARIANTS[ref] = cls
        return cls

    return decorator


def load_builtin_invariants() -> None:
    global _LOADED
    if _LOADED:
        return
    from . import fact_contradiction, state_anomaly  # noqa: F401

    _LOADED = True


def resolve(ref: str) -> type[BaseInvariant]:
    load_builtin_invariants()
    try:
        return _INVARIANTS[ref]
    except KeyError as exc:
        raise KeyError(f"no registered invariant for {ref!r}") from exc
