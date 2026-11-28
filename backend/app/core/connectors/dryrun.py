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
# Key names are matched by substring (client_secret, refresh_token, Authorization, bs-session-id, ...).
_SECRET_PARTS = ("password", "pwd", "secret", "token", "authorization", "session", "apikey", "api_key")


class DryRunBlocked(RuntimeError):
    """A write that must never leave the process in a dry run (or a dry-run/context mismatch). Fail closed."""


def _is_secret_key(key: str) -> bool:
    k = key.lower()
    if k == "pwdlastset":  # a timestamp flag ("must change password"), not a secret
        return False
    return k == "pin" or any(part in k for part in _SECRET_PARTS)


def sanitize(obj: Any) -> Any:
    """JSON-safe copy of ``obj`` with secrets hidden and binary content reduced to size + sha256."""
    if isinstance(obj, dict):
        return {str(k): HIDDEN if _is_secret_key(str(k)) else sanitize(v) for k, v in obj.items()}
    if isinstance(obj, list | tuple):
        return [sanitize(v) for v in obj]
    if isinstance(obj, bytes | bytearray):
        return {"bytes": len(obj), "sha256": hashlib.sha256(bytes(obj)).hexdigest()}
    if isinstance(obj, str):
        return obj.replace("\x00", "")  # PostgreSQL JSON/text cannot store NUL
    if obj is None or isinstance(obj, int | float | bool):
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

    def assume(self, system: str, op: str, target: str, payload: dict[str, Any], note: str) -> Effect:
        """An effect the dry run cannot see but expects (e.g. a cross-system sync); overlays apply it like a write."""
        effect = self._add(system, op, target, payload, {}, note)
        effect.assumption = True
        return effect

    def warn(self, system: str, note: str) -> None:
        if not any(e.op == "warning" and e.system == system and e.note == note for e in self.effects):
            self._add(system, "warning", "", {}, {}, note)

    def _writes(self) -> int:
        return sum(e.op != "warning" for e in self.effects)  # warnings never shift fake ids

    def new_effects(self) -> list[Effect]:
        return self.effects[self._start :]

    def effects_for(self, system: str) -> list[Effect]:
        return [e for e in self.effects if e.system == system]

    def fake_guid(self, system: str, n: int | None = None) -> str:
        return str(uuid.uuid5(self.job_id, f"{system}:{self._writes() + 1 if n is None else n}"))

    def fake_number(self, n: int | None = None) -> str:
        return str(900000000 + (self._writes() + 1 if n is None else n))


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


def writes(system: str, enabled: bool) -> list[Effect]:
    """This Job's recorded writes to ``system`` (oldest first, warnings left out) for read-your-writes overlays."""
    rec = _current.get() if enabled else None
    return [e for e in rec.effects if e.system == system and e.op != "warning"] if rec else []


def require_recorder() -> DryRunRecorder:
    rec = _current.get()
    if rec is None:
        raise DryRunBlocked("dry-run context without recorder")  # fail closed
    return rec
