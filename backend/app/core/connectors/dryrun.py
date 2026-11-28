"""Dry-run ("Chạy thử") primitives: per-call recorder of intended writes. Leaf module (stdlib only)."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

HIDDEN = "[ẩn]"
_SECRET_KEYS = {
    k.lower()
    for k in (
        "unicodePwd",
        "password",
        "passwordProfile",
        "newPassword",
        "userPassword",
        "secret",
        "token",
        "apikey",
        "api_key",
        "authtoken",
    )
}


def sanitize(obj: Any) -> Any:
    """JSON-safe copy of ``obj`` with secrets hidden and binary content reduced to size + sha256."""
    if isinstance(obj, dict):
        return {str(k): HIDDEN if str(k).lower() in _SECRET_KEYS else sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [sanitize(v) for v in obj]
    if isinstance(obj, bytes | bytearray):
        return {"bytes": len(obj), "sha256": hashlib.sha256(bytes(obj)).hexdigest()}
    if obj is None or isinstance(obj, str | int | float | bool):
        return obj
    return str(type(obj))


@dataclass
class Effect:
    seq: int
    step_key: str | None
    system: str
    op: str
    target: str
    payload: dict[str, Any]
    response: dict[str, Any]
    assumption: bool = False
    note: str = ""


@dataclass
class DryRunRecorder:
    job_id: uuid.UUID
    effects: list[Effect] = field(default_factory=list)
    current_step: str | None = None

    def __post_init__(self) -> None:
        self._start = len(self.effects)

    def _add(self, system: str, op: str, target: str, payload: Any, response: Any, note: str = "") -> Effect:
        effect = Effect(
            seq=len(self.effects) + 1,
            step_key=self.current_step,
            system=system,
            op=op,
            target=target,
            payload=sanitize(payload),
            response=sanitize(response),
            note=note,
        )
        self.effects.append(effect)
        return effect

    def write(
        self, system: str, op: str, target: str, payload: dict[str, Any], response: dict[str, Any]
    ) -> dict[str, Any]:
        return dict(self._add(system, op, target, payload, response).response)

    def warn(self, system: str, note: str) -> None:
        self._add(system, "warning", "", {}, {}, note)

    def new_effects(self) -> list[Effect]:
        return self.effects[self._start :]

    def effects_for(self, system: str) -> list[Effect]:
        return [e for e in self.effects if e.system == system]

    def fake_guid(self, system: str, n: int | None = None) -> str:
        return str(uuid.uuid5(self.job_id, f"{system}:{len(self.effects) + 1 if n is None else n}"))

    def fake_number(self, n: int | None = None) -> str:
        return str(900000000 + (len(self.effects) + 1 if n is None else n))


_current: ContextVar[DryRunRecorder | None] = ContextVar("dryrun_recorder", default=None)


def active() -> DryRunRecorder | None:
    return _current.get()


@contextmanager
def use(recorder: DryRunRecorder) -> Iterator[DryRunRecorder]:
    token = _current.set(recorder)
    try:
        yield recorder
    finally:
        _current.reset(token)


def require_recorder() -> DryRunRecorder:
    rec = _current.get()
    if rec is None:
        raise RuntimeError("dry-run context without recorder")  # fail closed
    return rec
