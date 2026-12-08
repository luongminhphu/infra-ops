"""Attendance report from BioStar access logs: HR asks to review attendance / overtime of some employees over a
period; IT reads every BioStar system and hands back an Excel file (daily first/last scan + raw log)."""

from __future__ import annotations

import io
from collections.abc import Callable
from copy import copy
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

from openpyxl import Workbook
from openpyxl.cell.cell import Cell
from openpyxl.drawing.image import Image as XlImage
from openpyxl.drawing.spreadsheet_drawing import AnchorMarker, OneCellAnchor
from openpyxl.drawing.xdr import XDRPositiveSize2D
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.styles.cell_style import StyleArray
from openpyxl.utils import get_column_letter
from openpyxl.utils.units import pixels_to_EMU
from openpyxl.worksheet.page import PageMargins
from openpyxl.worksheet.properties import PageSetupProperties
from openpyxl.worksheet.worksheet import Worksheet
from PIL import Image as PILImage
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.connections.service import open_connection
from app.core.connectors.base import Purpose
from app.core.connectors.biostar import BioStarClient
from app.core.errors import AppError
from app.core.logging import get_logger
from app.core.text import fold
from app.core.timeutil import TZ
from app.core.xlsx import safe
from app.modules.lifecycle.attendance_input import extract, rows_from_text
from app.modules.lifecycle.normalize import id_key
from app.modules.lifecycle.parsing import name_key
from app.modules.lifecycle.settings import LifecycleSettings, main_biostar
from app.modules.lifecycle.settings import load as load_settings

log = get_logger(__name__)
# Default `max_rows` of BioStarClient.search_events: reaching it means the log was cut short.
SEARCH_MAX_ROWS = 200_000
MAX_DAYS = 62
MAX_EMPLOYEES = 500
WEEKDAY = ["Thứ 2", "Thứ 3", "Thứ 4", "Thứ 5", "Thứ 6", "Thứ 7", "Chủ nhật"]


def parse_ids(text: str) -> list[str]:
    """Employee IDs from what HR sent: a plain list, or a table pasted from an e-mail / Excel (ID column found
    by its header, otherwise every 4–8 digit cell)."""
    return extract(rows_from_text(text)).ids


def is_success(event: dict[str, Any]) -> bool:
    """A successful 1:1 verification (4096–4351) or 1:N identification (4864–5119) = the person scanned in."""
    try:
        code = int((event.get("event_type_id") or {}).get("code"))
    except (TypeError, ValueError):
        return False
    return 4096 <= code < 4352 or 4864 <= code < 5120


def period(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    """The period in Vietnam time, whole days."""
    return datetime.combine(date_from, time.min, TZ), datetime.combine(
        date_to + timedelta(days=1), time.min, TZ
    )


@dataclass
class Scan:
    employee_id: str
    name: str
    at: datetime  # Vietnam time
    device: str
    source: str


@dataclass
class Report:
    employee_ids: list[str]
    date_from: date
    date_to: date
    names: dict[str, str] = field(default_factory=dict)  # requested ID -> name on BioStar
    scans: list[Scan] = field(default_factory=list)
    not_found: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    # Last-5-digit clashes (not merged, no scans counted) and the IDs left unresolved by them.
    collisions: list[str] = field(default_factory=list)
    unresolved: set[str] = field(default_factory=set)
    read_ok: int = 0
    sources: list[str] = field(default_factory=list)  # per system: matched IDs and scans read
    notes: list[str] = field(default_factory=list)  # extra lines for the Ghi chú sheet


def match_users(
    employee_ids: list[str], users: list[dict[str, Any]], report: Report | None = None, source: str = ""
) -> dict[str, str]:
    """BioStar user_id -> requested employee ID, on the last 5 digits (as reconciliation does).

    A key shared by two requested IDs, or by two BioStar users, is ambiguous: nobody is matched on it and the
    clash is recorded on ``report`` (collisions + unresolved)."""
    wanted: dict[str, list[str]] = {}
    for e in dict.fromkeys(employee_ids):
        wanted.setdefault(id_key(e), []).append(e)
    cands: dict[str, list[str]] = {}
    for u in users:
        if u.get("user_id") and id_key(str(u["user_id"])) in wanted:
            cands.setdefault(id_key(str(u["user_id"])), []).append(str(u["user_id"]))
    out: dict[str, str] = {}
    for key, uids in cands.items():
        uids = list(dict.fromkeys(uids))
        emps = wanted[key]
        if len(emps) == 1 and len(uids) > 1 and emps[0] in uids:
            uids = [emps[0]]  # two accounts in one system: the one whose ID is exactly the Mã NV wins
        if len(emps) > 1 or len(uids) > 1:
            if report is not None:
                report.collisions.append(
                    f"{source + ': ' if source else ''}Mã NV {', '.join(emps)} trùng 5 số cuối với "
                    f"BioStar {', '.join(uids)} – không gộp, cần đối chiếu thủ công."
                )
                report.unresolved.update(emps)
            continue
        out[uids[0]] = emps[0]
    return out


def excluded_groups(settings: LifecycleSettings) -> set[str]:
    """Folded names of the BioStar groups kept out of reconciliation (and so out of attendance)."""
    return {fold(g) for g in settings.biostar_excluded_groups if g.strip()}


def is_excluded(user: dict[str, Any], excluded: set[str]) -> bool:
    """``user`` is a snapshot row (has ``group``) or a raw ``list_users`` row. Never raises."""
    if not excluded:
        return False
    if "group" in user:
        group = user["group"]
    else:
        group = next(
            (
                v["name"]
                for k in ("user_group_id", "user_group")
                if isinstance(v := user.get(k), dict) and v.get("name")
            ),
            "",
        )
    return fold(str(group or "")) in excluded


def split_excluded(
    ids: list[str], users: list[dict[str, Any]], excluded: set[str]
) -> tuple[list[dict[str, Any]], set[str], dict[str, list[str]]]:
    """(users kept, requested IDs equal to an excluded account's user_id, requested ID -> excluded uids sharing its key)."""
    keys: dict[str, list[str]] = {}
    for e in dict.fromkeys(ids):
        keys.setdefault(id_key(e), []).append(e)
    kept: list[dict[str, Any]] = []
    blocked: set[str] = set()
    hits: dict[str, list[str]] = {}
    for u in users:
        if not (u.get("user_id") and is_excluded(u, excluded)):
            kept.append(u)
            continue
        uid = str(u["user_id"])
        for emp in keys.get(id_key(uid), []):
            hits.setdefault(emp, []).append(uid)
            if emp == uid:
                blocked.add(emp)
    return kept, blocked, hits


def add_events(report: Report, events: list[dict[str, Any]], by_user: dict[str, str], source: str) -> None:
    for ev in events:
        user = ev.get("user_id") or {}
        emp = by_user.get(str(user.get("user_id") or ""))
        if emp is None or not is_success(ev) or not ev.get("datetime"):
            continue
        at = datetime.fromisoformat(str(ev["datetime"]).replace("Z", "+00:00")).astimezone(TZ)
        report.scans.append(
            Scan(emp, user.get("name") or "", at, (ev.get("device_id") or {}).get("name") or "", source)
        )


def daily_rows(report: Report) -> list[list[Any]]:
    """One row per employee and day of the period, days without a scan included (HR asks about those)."""
    by_day: dict[tuple[str, date], list[datetime]] = {}
    for s in report.scans:
        by_day.setdefault((s.employee_id, s.at.date()), []).append(s.at)
    rows: list[list[Any]] = []
    for emp in report.employee_ids:
        if emp in report.not_found or emp in report.unresolved:
            continue
        day = report.date_from
        while day <= report.date_to:
            times = sorted(by_day.get((emp, day), []))
            first, last = (times[0], times[-1]) if times else (None, None)
            hours = (
                round((last - first).total_seconds() / 3600, 2) if first and last and last > first else None
            )
            rows.append(
                [
                    emp,
                    safe(report.names.get(emp, "")),
                    day,
                    WEEKDAY[day.weekday()],
                    first.strftime("%H:%M") if first else "",
                    last.strftime("%H:%M") if last and len(times) > 1 else "",
                    hours,
                    len(times),
                    "" if times else "Không có dữ liệu quét chấm công",
                ]
            )
            day += timedelta(days=1)
    return rows


PRIMARY, LINE, BAND, INK, MUTED, WARN = "074B9B", "E4E8EE", "F4F6F9", "111827", "5B6472", "B93A0B"
_EDGE = Side(style="thin", color=LINE)
_BOX = Border(left=_EDGE, right=_EDGE, top=_EDGE, bottom=_EDGE)
_F_BODY = Font(name="Calibri", size=11, color=INK)
_F_MUTED = Font(name="Calibri", size=11, color=MUTED)
_F_WARN = Font(name="Calibri", size=11, italic=True, color=WARN)
_A_CENTER = Alignment(horizontal="center", vertical="center")
_A_LEFT = Alignment(vertical="center")
_FILL_BAND = PatternFill("solid", fgColor=BAND)
HEAD_ROW = 5  # rows 1-4 hold the title block


def _logo_right(ws: Worksheet, logo: bytes, ncols: int) -> None:
    """Logo (40px high, at most 200px wide) at the top right, its right edge on the table's right edge (column
    widths must be set)."""
    with PILImage.open(io.BytesIO(logo)) as img:
        w, h = img.size
    pic = XlImage(io.BytesIO(logo))
    if w * 40 > 200 * h:  # wider than 200px at 40px high: scale to 200px wide instead
        pic.width, pic.height = 200, max(1, round(h * 200 / w))
    else:
        pic.width, pic.height = max(1, round(w * 40 / h)), 40
    # Excel column width -> pixels for Calibri 11 (7px per character + 5px padding).
    px = [
        round((ws.column_dimensions[get_column_letter(i)].width or 8.43) * 7 + 5) for i in range(1, ncols + 1)
    ]
    left, col = max(0, sum(px) - pic.width), 0
    while col < ncols - 1 and left >= px[col]:
        left -= px[col]
        col += 1
    size = XDRPositiveSize2D(pixels_to_EMU(pic.width), pixels_to_EMU(pic.height))
    pic.anchor = OneCellAnchor(_from=AnchorMarker(col=col, colOff=pixels_to_EMU(left), row=0), ext=size)
    ws.add_image(pic)


def _title_block(ws: Worksheet, title: str, lines: list[str], ncols: int, logo: bytes | None) -> None:
    """Rows 1-4: title + info lines at A1, logo at the top right, PRIMARY rule. Set column widths first."""
    if logo:
        _logo_right(ws, logo, ncols)
    styles = [(16, True, False, PRIMARY), (11, False, False, INK), (9, False, True, MUTED)]
    for i, (text, (size, bold, italic, color)) in enumerate(
        zip([title, *lines], styles, strict=False), start=1
    ):
        c = ws.cell(i, 1, text)
        c.font = Font(name="Calibri", size=size, bold=bold, italic=italic, color=color)
        c.alignment = Alignment(vertical="center")
    for i, h in enumerate([30, 20, 16, 8], start=1):
        ws.row_dimensions[i].height = h
    for i in range(1, ncols + 1):
        ws.cell(4, i).border = Border(bottom=Side(style="medium", color=PRIMARY))


def _print_setup(ws: Worksheet, header_row: int | None) -> None:
    ws.page_setup.orientation = "landscape"
    ws.page_setup.paperSize = ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr = PageSetupProperties(fitToPage=True)
    ws.page_margins = PageMargins(left=0.4, right=0.4, top=0.5, bottom=0.75, footer=0.3)
    ws.oddFooter.center.text = "Trang &P / &N"
    if header_row:
        ws.print_title_rows = f"{header_row}:{header_row}"


def _sheet(
    ws: Worksheet,
    title: str,
    lines: list[str],
    logo: bytes | None,
    headers: list[str],
    rows: list[list[Any]],
    widths: list[int],
    band_key: Callable[[list[Any]], Any],
    center: set[int],
    cell_style: Callable[[int, Any], tuple[Font, str | None]] | None = None,
) -> None:
    """Title block, PRIMARY header, banded body (band flips when ``band_key`` changes), filter, freeze, print."""
    n = len(headers)
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    _title_block(ws, title, lines, n, logo)
    for i, h in enumerate(headers, start=1):
        c = ws.cell(HEAD_ROW, i, h)
        c.font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor=PRIMARY)
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = _BOX
    ws.row_dimensions[HEAD_ROW].height = 30
    # Assigning a style object makes openpyxl hash it into the workbook registry on every cell (~85% of the time of a
    # 500×62 report): resolve each combination once on a detached cell, then copy its style ids into the cells.
    cache: dict[tuple[Any, ...], StyleArray] = {}

    def style(font: Font, i: int, band: bool, fmt: str) -> StyleArray:
        key = (id(font), i in center, band, fmt)
        if key not in cache:
            proto = Cell(ws)
            proto.font, proto.border, proto.number_format = font, _BOX, fmt
            proto.alignment = _A_CENTER if i in center else _A_LEFT
            if band:
                proto.fill = _FILL_BAND
            cache[key] = proto._style
        return cache[key]

    band, prev = False, None
    for r, values in enumerate(rows, start=HEAD_ROW + 1):
        key = band_key(values)
        if r > HEAD_ROW + 1 and key != prev:
            band = not band
        prev = key
        for i, v in enumerate(values, start=1):
            font, fmt = cell_style(i, v) if cell_style else (_F_BODY, None)
            if fmt is None:
                fmt = (
                    "dd/mm/yyyy hh:mm:ss"
                    if isinstance(v, datetime)
                    else "dd/mm/yyyy"
                    if isinstance(v, date)
                    else "General"
                )
            ws.cell(r, i, v)._style = copy(style(font, i, band, fmt))
    ws.freeze_panes = f"C{HEAD_ROW + 1}"
    ws.auto_filter.ref = f"A{HEAD_ROW}:{get_column_letter(n)}{HEAD_ROW + len(rows)}"
    _print_setup(ws, HEAD_ROW)


def _daily_style(i: int, v: Any) -> tuple[Font, str | None]:
    """Daily sheet: hours as 0.00, weekend days muted, the "no scan" note in the warning colour."""
    if i == 7:
        return _F_BODY, "0.00"
    if i == 4 and v in ("Thứ 7", "Chủ nhật"):
        return _F_MUTED, None
    if i == 9 and v:
        return _F_WARN, None
    return _F_BODY, None


def to_xlsx(report: Report, logo: bytes | None = None, group: str | None = None) -> bytes:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Tổng hợp theo ngày"
    ws.sheet_properties.tabColor = PRIMARY
    span = f"{report.date_from:%d/%m/%Y} – {report.date_to:%d/%m/%Y}"
    lines = [
        f"Kỳ {span}" + (f" · Nhóm: {group}" if group else "") + f" · {len(report.employee_ids)} nhân viên",
        f"Nguồn: BioStar · Xuất lúc {datetime.now(TZ):%d/%m/%Y %H:%M} (giờ Việt Nam)",
    ]
    rows = daily_rows(report)
    _sheet(
        ws,
        "BÁO CÁO CHẤM CÔNG",
        lines,
        logo,
        ["Mã NV", "Họ tên", "Ngày", "Thứ", "Giờ vào", "Giờ ra", "Số giờ", "Số lần quẹt", "Ghi chú"],
        rows,
        [10, 34, 12, 10, 9, 9, 9, 11, 32],
        lambda v: v[0],
        {1, 3, 4, 5, 6, 7, 8},
        _daily_style,
    )
    log = wb.create_sheet("Log chi tiết")
    scans = sorted(report.scans, key=lambda s: (s.employee_id, s.at))
    n = [0]

    def zebra(_: list[Any]) -> int:
        n[0] += 1
        return n[0]

    _sheet(
        log,
        "LOG QUẸT THẺ CHI TIẾT",
        lines,
        logo,
        ["Mã NV", "Họ tên", "Thời gian", "Thiết bị", "Hệ thống BioStar"],
        [[s.employee_id, safe(s.name), s.at.replace(tzinfo=None), safe(s.device), s.source] for s in scans],
        [10, 34, 20, 30, 20],
        zebra,
        {1, 3},
    )
    notes = wb.create_sheet("Ghi chú")
    notes.column_dimensions["A"].width = 110
    _title_block(notes, "GHI CHÚ", lines, 1, logo)
    for i, line in enumerate(
        [
            f"Khoảng thời gian: {report.date_from:%d/%m/%Y} – {report.date_to:%d/%m/%Y} (giờ Việt Nam).",
            f"Số nhân viên yêu cầu: {len(report.employee_ids)}; tìm thấy trên BioStar: "
            f"{len(report.employee_ids) - len(report.not_found) - len(report.unresolved)}.",
            "Giờ vào / Giờ ra = lần quẹt thành công đầu tiên / cuối cùng trong ngày (chưa tính ca qua đêm).",
            *(f"Không tìm thấy trên BioStar: {e}" for e in report.not_found),
            *(f"Trùng 5 số cuối, không tính lượt quẹt: {c}" for c in report.collisions),
            *report.notes,
            *(f"Không đọc được: {e}" for e in report.errors),
        ],
        start=HEAD_ROW,
    ):
        c = notes.cell(i, 1, line)
        c.font = Font(name="Calibri", size=11, color=INK)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        c.border = _BOX
    _print_setup(notes, None)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def read_error(source: str, exc: Exception) -> str:
    """A reader-facing reason why one BioStar could not be read (never a raw exception text)."""
    if isinstance(exc, AppError):
        return f"{source}: {exc.message}"
    log.warning("attendance_biostar_read_failed", source=source, error=repr(exc))
    return f"{source}: không kết nối được (mạng, địa chỉ hoặc tài khoản BioStar)"


async def build_report(
    session: AsyncSession,
    ids: list[str],
    date_from: date,
    date_to: date,
    *,
    users_cache: dict[str, list[dict[str, Any]]] | None = None,
) -> Report:
    """Read every BioStar (shared READ credential) for these employees. A system that fails is listed in
    ``errors``; all failing raises. ``users_cache`` (key per system) lets a run of many groups list each
    system's users once."""
    settings = await load_settings(session)
    excluded = excluded_groups(settings)
    report = Report(ids, date_from, date_to)
    start, end = period(date_from, date_to)
    found: set[str] = set()
    reads = [main_biostar(settings)] + [{"profile_id": s.profile_id} for s in settings.biostar_sources]
    for i, which in enumerate(reads):
        source = "BioStar chính" if i == 0 else f"BioStar phụ {i}"
        try:
            profile, ctx = await open_connection(session, "biostar", Purpose.READ, **which)
            source = profile.name
            async with BioStarClient(ctx) as client:
                key = str(sorted((k, str(v)) for k, v in which.items()))
                if users_cache is not None and key in users_cache:
                    users = users_cache[key]
                else:
                    users = await client.list_users()
                    if users_cache is not None:
                        users_cache[key] = users
                users, blocked, hits = split_excluded(ids, users, excluded)
                by_user = match_users([e for e in ids if e not in blocked], users, report, profile.name)
                counted = {emp: uid for uid, emp in by_user.items()}
                for emp, uids in hits.items():
                    # A vendor account and a left-company account look alike: say which account is counted.
                    tail = (
                        " (không khớp sang tài khoản khác)."
                        if emp in blocked
                        else f"; đang tính theo tài khoản {counted[emp]} – kiểm tra lại nếu đây không phải người này."
                        if emp in counted
                        else "."
                    )
                    report.notes.append(
                        f"{profile.name}: Mã NV {emp} – bỏ qua tài khoản BioStar {', '.join(uids[:5])}"
                        f"{'…' if len(uids) > 5 else ''} thuộc nhóm loại trừ khỏi đối soát{tail}"
                    )
                names = {str(u.get("user_id")): u.get("name") or "" for u in users}
                for uid, emp in list(by_user.items()):
                    seen = report.names.get(emp)
                    if seen and names[uid] and name_key(seen) != name_key(names[uid]):
                        # same last 5 digits, different person than an earlier system's: do not merge this one
                        del by_user[uid]
                        report.collisions.append(
                            f"{profile.name}: Mã NV {emp} khớp BioStar {uid} ({names[uid]}) nhưng tên khác "
                            f"“{seen}” ở hệ thống trước – không gộp nguồn này."
                        )
                for u in users:
                    if emp := by_user.get(str(u.get("user_id"))):
                        found.add(emp)
                        report.names.setdefault(emp, u.get("name") or "")
                before = len(report.scans)
                if by_user:
                    events = await client.search_events(sorted(by_user), start, end, max_rows=SEARCH_MAX_ROWS)
                    if len(events) >= SEARCH_MAX_ROWS:
                        report.errors.append(
                            f"BioStar {profile.name}: dữ liệu bị cắt ở {SEARCH_MAX_ROWS} lượt quẹt – "
                            "chia nhỏ khoảng thời gian"
                        )
                    add_events(report, events, by_user, profile.name)
                sample = ", ".join(
                    f"{e}↔{u}" for u, e in sorted(by_user.items(), key=lambda x: x[1])[:3] if u != e
                )
                report.sources.append(
                    f"{profile.name}: {len(set(by_user.values()))}/{len(ids)} Mã NV khớp theo 5 số cuối"
                    + (f" (vd. {sample})" if sample else "")
                    + f", {len(report.scans) - before} lượt quẹt"
                )
            report.read_ok += 1
        except Exception as exc:
            report.errors.append(read_error(source, exc))
    if report.read_ok == 0:
        raise AppError("Không đọc được BioStar: " + "; ".join(report.errors), code="biostar_unreadable")
    report.unresolved -= found
    report.not_found = [e for e in ids if e not in found and e not in report.unresolved]
    return report


def period_for_label(year: int, month: int) -> tuple[date, date]:
    """The pay period ending on the 25th of ``month``: 26th of the previous month .. 25th."""
    prev = date(year - 1, 12, 26) if month == 1 else date(year, month - 1, 26)
    return prev, date(year, month, 25)


def latest_closed_period(today: date) -> tuple[date, date]:
    """The most recent period already ended: this month's when today is the 26th or later, else last month's."""
    if today.day >= 26:
        return period_for_label(today.year, today.month)
    return period_for_label(*((today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)))


def period_label(end: date) -> str:
    return f"{end.month:02d}/{end.year}"
