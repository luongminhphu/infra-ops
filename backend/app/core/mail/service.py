"""Shared SMTP configuration: one page edits the oldest prod SMTP connection profile (Phase 83)."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit.service import Actor, diff, record
from app.core.connections.models import ConnectionProfile
from app.core.connections.service import (
    apply_credential,
    clear_credentials_if_moved,
    connector_or_404,
    credential_aad,
    drop_credentials,
    open_connection,
    profile_snapshot,
    validate_config,
)
from app.core.connectors import smtp
from app.core.connectors.base import ConnectionContext, Purpose, TestReport
from app.core.connectors.smtp import SmtpConfig, SmtpError, _insecure_auth, _probe
from app.core.errors import AppError
from app.core.secrets.crypto import Encrypted, get_keyring

_EMAIL = r"^[^@\s<>,;]+@[^@\s<>,;]+$"
_ERRORS = {
    "smtp_auth": "Máy chủ từ chối đăng nhập.",
    "smtp_connect": "Không kết nối được máy chủ SMTP.",
    "smtp_tls": "Lỗi TLS/chứng chỉ.",
    "smtp_refused": "Máy chủ từ chối người nhận.",
}
_TEST_TEXT = (
    "Nhận được thư này nghĩa là cấu hình SMTP hoạt động.\n\n(Email tự động — vui lòng không trả lời.)\n"
)


class SmtpIn(BaseModel):
    model_config = ConfigDict(extra="ignore")

    host: str = Field(pattern=r"^[A-Za-z0-9.-]{1,253}$")
    port: int = Field(ge=1, le=65535)
    security: Literal["none", "starttls", "ssl"] = "starttls"
    verify_tls: bool = True
    username: str = Field("", max_length=256)
    password: str = Field("", max_length=1024)
    clear_password: bool = False
    from_address: str = Field(max_length=320, pattern=_EMAIL)
    from_name: str = Field("", max_length=120)

    @field_validator("username", "from_name")
    @classmethod
    def _no_line_breaks(cls, v: str) -> str:
        if "\r" in v or "\n" in v:
            raise ValueError("Không được xuống dòng.")
        return v.strip()


class MailTestIn(BaseModel):
    to: str = Field(max_length=320, pattern=_EMAIL)


async def shared_smtp_profile(session: AsyncSession) -> ConnectionProfile | None:
    """The shared SMTP connection: oldest prod profile, enabled or not (disabled is reported by open_connection)."""
    stmt = select(ConnectionProfile).where(
        ConnectionProfile.system_type == "smtp", ConnectionProfile.environment == "prod"
    )
    return (await session.scalars(stmt.order_by(ConnectionProfile.created_at).limit(1))).first()


def _saved(profile: ConnectionProfile | None) -> tuple[str, str]:
    """(username, password) of the stored Write credential; never leaves this module's callers."""
    if profile is None:
        return "", ""
    cred = next((c for c in profile.credentials if c.purpose == "write"), None)
    if cred is None:
        return "", ""
    secrets = get_keyring().decrypt_json(
        Encrypted(cred.key_version, cred.ciphertext), credential_aad(profile.id, "write")
    )
    return str(cred.public.get("username", "")), str(secrets.get("password", ""))


async def view(session: AsyncSession, profile: ConnectionProfile | None, **extra: Any) -> dict[str, Any]:
    """Everything the page shows; reads the raw config so an old invalid one never causes a 500."""
    cfg = dict(profile.config or {}) if profile else {}
    username, password = _saved(profile)
    stmt = select(ConnectionProfile.name).where(ConnectionProfile.system_type == "smtp")
    if profile:
        stmt = stmt.where(ConnectionProfile.id != profile.id)
    others = await session.scalars(stmt.order_by(ConnectionProfile.name))
    return {
        "configured": bool(profile and cfg.get("host") and cfg.get("from_address")),
        "profile_id": profile.id if profile else None,
        "profile_name": profile.name if profile else None,
        "enabled": profile.enabled if profile else True,
        "environment": profile.environment if profile else "prod",
        "host": cfg.get("host", ""),
        "port": cfg.get("port", 587),
        "security": cfg.get("tls_mode", "starttls"),
        "verify_tls": cfg.get("verify_tls", True),
        "username": username,
        "has_password": bool(password),
        "from_address": cfg.get("from_address", ""),
        "from_name": cfg.get("from_name", ""),
        "updated_at": profile.updated_at if profile else None,
        "other_profiles": list(others),
        **extra,
    }


def _config(body: SmtpIn) -> dict[str, Any]:
    if body.username and body.security == "none":
        raise _insecure_auth()
    return {
        "host": body.host,
        "port": body.port,
        "tls_mode": body.security,
        "from_address": body.from_address,
        "verify_tls": body.verify_tls,
        "from_name": body.from_name,
    }


async def _free_name(session: AsyncSession) -> str:
    taken = set(await session.scalars(select(ConnectionProfile.name)))
    name, n = "SMTP", 1
    while name in taken:
        n += 1
        name = f"SMTP {n}"
    return name


async def save(session: AsyncSession, actor: Actor, body: SmtpIn) -> dict[str, Any]:
    connector = connector_or_404("smtp")
    config = validate_config(connector, _config(body)).model_dump(mode="json")
    profile = await shared_smtp_profile(session)
    cleared = False
    if profile is None:
        profile = ConnectionProfile(
            system_type="smtp",
            name=await _free_name(session),
            base_url=f"https://{body.host}",
            environment="prod",
            enabled=True,
            config=config,
            notes="",
            created_by=actor.user_id,
            updated_by=actor.user_id,
            credentials=[],
        )
        session.add(profile)
        await session.flush()
        await record(
            session,
            actor=actor,
            module_id="core",
            system_type="smtp",
            action="connection.created",
            target_type="connection",
            target_id=str(profile.id),
            target_label=profile.name,
            after=profile_snapshot(profile),
        )
    else:
        before = profile_snapshot(profile)
        old_url, old_config = profile.base_url, dict(profile.config or {})
        old_user, _ = _saved(profile)
        profile.base_url = f"https://{body.host}"
        profile.config = config
        b, a = diff(before, profile_snapshot(profile))
        if a:
            profile.version += 1
            profile.updated_by = actor.user_id
            await record(
                session,
                actor=actor,
                module_id="core",
                system_type="smtp",
                action="connection.updated",
                target_type="connection",
                target_id=str(profile.id),
                target_label=profile.name,
                before=b,
                after=a,
            )
        if not body.password:  # a new password is the person vouching for the new destination
            cleared = await clear_credentials_if_moved(session, actor, profile, old_url, old_config)
            if not cleared and profile.credentials and old_user != body.username:
                await drop_credentials(session, actor, profile, old_url, "username changed")
                cleared = True
        if body.clear_password and profile.credentials:
            await drop_credentials(session, actor, profile, old_url, "password cleared")
        await session.flush()  # a dropped credential must be deleted before the new one is inserted
    existing = next((c for c in profile.credentials if c.purpose == "write"), None)
    apply_credential(
        profile,
        existing,
        "write",
        "smtp_login",
        {"username": body.username},
        {"password": body.password},
        None,
        actor.user_id,
    )
    await session.commit()
    await session.refresh(profile)
    return await view(session, profile, credentials_cleared=cleared)


async def check(session: AsyncSession, actor: Actor, body: SmtpIn) -> dict[str, Any]:
    """Probe the unsaved values; the stored password is reused only for the very same destination."""
    started = time.perf_counter()
    cfg = _config_or_fail(body)
    profile = await shared_smtp_profile(session)
    saved_user, saved_pw = _saved(profile)
    saved = dict(profile.config or {}) if profile else {}
    password = body.password
    same_target = (
        profile is not None
        and str(saved.get("host", "")).casefold() == body.host.casefold()
        and saved.get("port") == body.port
        and saved.get("tls_mode") == body.security
        and saved_user == body.username
        and not (saved.get("verify_tls", True) and not body.verify_tls)
    )
    if not password and same_target and not body.clear_password:
        password = saved_pw
    await session.commit()  # release the transaction before touching the network
    if isinstance(cfg, TestReport):
        report = cfg
    elif body.username and not password:
        report = TestReport.fail(
            "auth",
            "Đăng nhập SMTP",
            "Nhập lại mật khẩu để kiểm tra máy chủ khác cấu hình đã lưu.",
            "Mật khẩu đã lưu chỉ dùng cho đúng máy chủ, cổng, mã hoá và tài khoản đã lưu.",
        )
    else:
        ctx = ConnectionContext(
            f"https://{body.host}",
            SmtpConfig.model_validate(cfg),
            Purpose.WRITE,
            "smtp_login",
            {"username": body.username},
            {"password": password},
        )
        report = await asyncio.to_thread(_probe, ctx)
    await record(
        session,
        actor=actor,
        module_id="core",
        system_type="smtp",
        action="mail.smtp_checked",
        result="success" if report.ok else "failure",
        target_type="smtp",
        target_label=f"{body.host}:{body.port}",
        message="ok" if report.ok else "failed",
    )
    await session.commit()
    out = report.to_dict()
    return {
        "ok": out["ok"],
        "steps": out["steps"],
        "elapsed_ms": int((time.perf_counter() - started) * 1000),
    }


def _config_or_fail(body: SmtpIn) -> dict[str, Any] | TestReport:
    try:
        return _config(body)
    except AppError as exc:  # "none" + username: report it as a failed step like the probe does
        return TestReport.fail("auth", "Đăng nhập SMTP", exc.message, "Đổi mã hoá sang STARTTLS hoặc SSL.")


async def send_test(session: AsyncSession, actor: Actor, to: str) -> None:
    profile = await shared_smtp_profile(session)
    if profile is None or not profile.config.get("host"):
        raise AppError("Chưa cấu hình SMTP.", code="smtp_not_configured")
    _, ctx = await open_connection(session, "smtp", Purpose.WRITE, profile_id=profile.id)
    await session.commit()  # release the transaction before touching the network
    code = "ok"
    try:
        refused = await smtp.send_mail(
            ctx, to=to, subject="[infra-ops] Thư thử cấu hình SMTP", text=_TEST_TEXT, auto=True
        )
        if refused:
            code = "smtp_refused"
    except SmtpError as exc:
        code = exc.code
    await record(
        session,
        actor=actor,
        module_id="core",
        system_type="smtp",
        action="mail.smtp_test",
        result="success" if code == "ok" else "failure",
        target_type="smtp",
        target_label=to,
        message=code,
    )
    await session.commit()
    if code != "ok":
        raise AppError(_ERRORS.get(code, "Gửi thư lỗi."), code=code)
