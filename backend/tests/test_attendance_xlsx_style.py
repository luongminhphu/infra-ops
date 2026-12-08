"""Presentation of the attendance workbook: title block, HSC-blue header, freeze/filter, print setup."""

from __future__ import annotations

import io
from datetime import date, datetime

from openpyxl import load_workbook
from openpyxl.utils.units import pixels_to_EMU
from PIL import Image

from app.core.timeutil import TZ
from app.modules.lifecycle.attendance import Report, Scan, to_xlsx


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (80, 40), "#074B9B").save(buf, "PNG")
    return buf.getvalue()


def sample_report() -> Report:
    # 2026-11-06 is a Friday: 07 = Saturday (weekend, no scan), 08 = Sunday
    r = Report(["001", "002"], date(2026, 11, 6), date(2026, 11, 8), names={"001": "An", "002": "Bình " * 8})
    r.scans = [
        Scan("001", "An", datetime(2026, 11, 6, 8, 0, tzinfo=TZ), "Cổng 1", "BS"),
        Scan("001", "An", datetime(2026, 11, 6, 17, 30, tzinfo=TZ), "Cổng 1", "BS"),
        Scan("002", "Bình", datetime(2026, 11, 8, 9, 0, tzinfo=TZ), "Cổng 2", "BS"),
    ]
    return r


def _load(logo: bytes | None, group: str | None = "Kế toán"):  # type: ignore[no-untyped-def]
    return load_workbook(io.BytesIO(to_xlsx(sample_report(), logo, group)))


def test_header_title_freeze_filter_print() -> None:
    wb = _load(None)
    for name, title in (
        ("Tổng hợp theo ngày", "BÁO CÁO CHẤM CÔNG"),
        ("Log chi tiết", "LOG QUẸT THẺ CHI TIẾT"),
    ):
        ws = wb[name]
        assert (
            ws["A1"].value == title
            and ws["A2"].value == "Kỳ 06/11/2026 – 08/11/2026 · Nhóm: Kế toán · 2 nhân viên"
        )
        assert ws["A1"].fill.fgColor.rgb in (None, "00000000")
        assert ws["A5"].fill.fgColor.rgb.endswith("074B9B")
        assert ws.freeze_panes == "C6" and ws.auto_filter.ref.startswith("A5:")
        assert ws.page_setup.orientation == "landscape" and ws.page_setup.fitToHeight == 0
        assert ws.print_title_rows == "$5:$5" and ws.oddFooter.center.text == "Trang &P / &N"
        assert not ws._images
    d = wb["Tổng hợp theo ngày"]
    assert d["D7"].value == "Thứ 7" and d["D7"].font.color.rgb.endswith("5B6472")
    assert d["I7"].font.color.rgb.endswith("B93A0B")
    assert d["A6"].fill.fgColor.rgb != d["A9"].fill.fgColor.rgb  # employee blocks alternate
    assert d["A6"].fill.fgColor.rgb == d["A8"].fill.fgColor.rgb
    assert "Nhóm" not in load_workbook(io.BytesIO(to_xlsx(sample_report())))["Tổng hợp theo ngày"]["A2"].value


def test_logo_adds_one_image_per_sheet_and_moves_title() -> None:
    wb = _load(_png())
    for ws in wb.worksheets:
        assert len(ws._images) == 1
    ws = wb["Tổng hợp theo ngày"]
    assert ws["A1"].value == "BÁO CÁO CHẤM CÔNG"
    assert ws._images[0].anchor._from.col > 0  # logo sits at the top right, not over the title
    assert wb["Tổng hợp theo ngày"].freeze_panes == "C6"


def test_wide_logo_is_capped_and_stays_right_of_title() -> None:
    buf = io.BytesIO()
    Image.new("RGB", (2000, 16), "#074B9B").save(buf, "PNG")
    ws = _load(buf.getvalue())["Tổng hợp theo ngày"]
    anchor = ws._images[0].anchor  # a loaded image keeps its native size; the drawn size is the anchor's
    assert anchor.ext.width <= pixels_to_EMU(200) and anchor._from.col > 0


def test_name_starting_with_equals_is_neutralised() -> None:
    r = sample_report()
    r.names["001"] = "=cmd|x"
    ws = load_workbook(io.BytesIO(to_xlsx(r)))["Tổng hợp theo ngày"]
    assert ws["B6"].value == "'=cmd|x"
