"""Grant-type matrix (Phase 85/86): configurable grant situations (tình huống), how each is requested, approved and
evidenced, plus the device group of a ledger row."""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings.service import load_settings
from app.core.text import fold
from app.modules.lifecycle.settings import MODULE_ID, LifecycleSettings, MatrixDevice, matrix_from_standard

SETTINGS_KEY = "grant_policy"
SLUG = re.compile(r"^[a-z0-9_]{1,40}$")
TYPE_KEY = r"^[a-z0-9_]{1,32}$"  # fits asset_movement.type_key (String(32))
# Fixed requirement of a return row (not part of the editable matrix).
RETURN_REQUIREMENTS = {"evidence": [{"key": "return_signed", "label": "Biên bản thu hồi đã ký"}]}
DeviceLabel = Annotated[
    str, Field(min_length=1, max_length=100)
]  # a matrix column label (MatrixDevice.label)


class _Model(BaseModel):
    """Every text is stripped, so a whitespace-only value fails `min_length`."""

    model_config = ConfigDict(str_strip_whitespace=True)


class GrantContext(_Model):
    key: str = Field(pattern=SLUG.pattern)
    name: str = Field(min_length=1, max_length=60)
    summary: str = Field("", max_length=200)


class GrantQuestion(_Model):
    key: str = Field(pattern=SLUG.pattern)
    text: str = Field(min_length=1, max_length=200)
    auto: Literal["none", "valuable_device"] = "none"


class GrantCondition(_Model):
    question: str = Field(pattern=SLUG.pattern)
    answer: bool


class GrantApproval(_Model):
    key: str = Field(pattern=SLUG.pattern)
    label: str = Field(min_length=1, max_length=200)


class GrantEvidence(_Model):
    key: str = Field(pattern=SLUG.pattern)
    label: str = Field(min_length=1, max_length=200)
    auto: Literal["none", "request", "handover_signed"] = "none"


class GrantType(_Model):
    key: str = Field(pattern=TYPE_KEY)
    code: str = Field(min_length=1, max_length=8)
    context: str = Field(pattern=SLUG.pattern)
    name: str = Field(min_length=1, max_length=80)
    summary: str = Field("", max_length=200)  # "Áp dụng khi"
    when: list[GrantCondition] = Field(default_factory=list, max_length=6)
    approvals: list[GrantApproval] = Field(
        default_factory=list, max_length=2
    )  # at most two approval levels; FAD only reviews budget
    self_approval: str = Field("", max_length=300)
    steps: list[Annotated[str, Field(min_length=1, max_length=120)]] = Field(
        default_factory=list, max_length=15
    )
    evidence: list[GrantEvidence] = Field(default_factory=list, max_length=8)
    requester: str = Field("", max_length=300)
    basis: str = Field("", max_length=500)
    source: str = Field("", max_length=300)
    fa_impact: str = Field("", max_length=300)
    note: str = Field("", max_length=500)

    @model_validator(mode="after")
    def _unique_keys(self) -> Self:
        for items in (self.approvals, self.evidence):
            if len({i.key for i in items}) != len(items):
                raise ValueError("Mã mục bị trùng trong cùng một tình huống.")
        if len({c.question for c in self.when}) != len(self.when):
            raise ValueError("Một câu hỏi chỉ được đặt một điều kiện trong cùng một tình huống.")
        return self


def _t(
    key,
    code,
    context,
    name,
    when,
    approvals,
    evidence,
    steps,
    *,
    self_approval="",
    note="",
    basis="",
    requester="",
    source="",
    fa_impact="",
    summary="",
):  # type: ignore[no-untyped-def]
    return {
        "key": key, "code": code, "context": context, "name": name, "summary": summary,
        "when": [{"question": q, "answer": a} for q, a in when],
        "approvals": [{"key": k, "label": v} for k, v in approvals], "self_approval": self_approval,
        "steps": steps, "evidence": [{"key": k, "label": v, "auto": a} for k, v, a in evidence],
        "requester": requester, "basis": basis, "source": source, "fa_impact": fa_impact, "note": note,
    }  # fmt: skip


_HANDOVER = ("handover_signed", "Biên bản bàn giao đã ký", "handover_signed")
_HEAD_IT = ("head_of_it", "Head of IT duyệt")
_FAD_STEP = "FAD rà soát ngân sách, xác nhận thanh toán"
_BUY = ["Nhận hàng NCC", "Nhập kho SDP", "Cấp phát + cập nhật SDP", "Ký biên bản bàn giao"]
_SELF = "Người yêu cầu là Function Head hoặc cấp MD trở lên → tự phê duyệt (IT xác nhận kèm ghi chú)."
_TICKET = ("ticket", "Ticket SDP", "none")
_STANDARD_NOTE = "Chỉ khi sau khi cấp vẫn trong số lượng chuẩn của cấp bậc."
_OUT_NOTE = "Ngoài tiêu chuẩn ma trận phân cấp nhân viên."


def default_contexts() -> list[dict[str, str]]:
    return [
        {"key": "a", "name": "Onboard", "summary": "Cấp cho nhân sự mới theo RTR, theo tiêu chuẩn cấp bậc"},
        {
            "key": "b",
            "name": "Adhoc",
            "summary": "Thiết bị yêu cầu nằm trong tiêu chuẩn cấp phát của cấp bậc nhưng user chưa được cấp",
        },
        {
            "key": "c",
            "name": "Exception",
            "summary": "Các trường hợp nằm ngoài tiêu chuẩn cấp phát của cấp bậc",
        },
    ]


def default_questions() -> list[dict[str, str]]:
    return [
        {"key": "new_hire", "text": "Cấp cho nhân sự mới theo RTR (Onboard)?", "auto": "none"},
        {"key": "in_stock", "text": "Kho còn thiết bị phù hợp?", "auto": "none"},
        {
            "key": "within_standard",
            "text": "Thiết bị yêu cầu vẫn nằm trong tiêu chuẩn cấp phát của cấp bậc nhưng user chưa được cấp?",
            "auto": "none",
        },
        {"key": "laptop_unqualified", "text": "User chưa đạt chuẩn laptop, cấp laptop cũ?", "auto": "none"},
        {"key": "valuable", "text": "Thiết bị thuộc nhóm giá trị lớn?", "auto": "valuable_device"},
    ]


def default_types() -> list[dict]:  # type: ignore[type-arg]
    return [
        _t("a1_stock", "A1", "a", "Cấp từ tồn kho", [("new_hire", True), ("in_stock", True)], [],
           [("rtr", "RTR hợp lệ + ngày bắt đầu", "request"), _HANDOVER,
            ("asset_tag", "Asset tag / mã TSCĐ trên SDP", "none")],
           ["Nhận RTR trên SDP", "Kiểm tra kho", "Cấp theo tồn kho", "In + ký biên bản bàn giao"],
           note="Không cần phê duyệt mua sắm.", requester="HRD (RTR trên SDP)",
           basis="RTR đã duyệt + chuẩn cấp bậc theo chức danh", source="Kho, ưu tiên máy thu hồi",
           fa_impact="Lấy kho: đổi người dùng",
           summary="Kho còn thiết bị phù hợp → cấp ngay từ kho"),
        _t("a2_purchase", "A2", "a", "Mua mới cho Onboard", [("new_hire", True), ("in_stock", False)],
           [_HEAD_IT],
           [("rtr", "RTR hợp lệ + ngày bắt đầu", "request"), ("stock_in", "Phiếu nhập kho SDP", "none"),
            _HANDOVER],
           ["Nhận RTR trên SDP", "Kiểm tra kho", "IT Helpdesk đăng ký PO", "Gom PO tổng trình Head of IT duyệt",
            _FAD_STEP, *_BUY],
           note="PO gom theo đợt trình Head of IT duyệt; FAD rà soát ngân sách và xác nhận thanh toán (không phải cấp duyệt).", requester="HRD (RTR trên SDP)",
           basis="RTR đã duyệt + chuẩn cấp bậc theo chức danh", source="Mua mới theo quy trình mua sắm",
           fa_impact="Mua mới: ghi tăng",
           summary="Kho hết thiết bị phù hợp → mua mới theo quy trình mua sắm"),
        _t("b1_adhoc_value", "B1", "b", "Bổ sung thiết bị giá trị lớn (gồm thay thế theo Green Policy)",
           [("new_hire", False), ("within_standard", True), ("valuable", True)],
           [("function_head", "Function Head duyệt (chủ chi phí phòng ban)"), _HEAD_IT],
           [_TICKET, _HANDOVER],
           ["Ticket SDP", "IT kiểm tra chuẩn cấp bậc", "Function Head duyệt", _HEAD_IT[1], _FAD_STEP, *_BUY],
           self_approval=_SELF, note=_STANDARD_NOTE, requester="Nhân viên hoặc Trưởng phòng (ticket SDP)",
           basis="Nhu cầu công việc; IT đối chiếu chuẩn còn thiếu", source="Kho → mua mới",
           fa_impact="Mua mới: ghi tăng, chi phí của phòng ban yêu cầu",
           summary="PC / Laptop (nhóm giá trị lớn) trong tiêu chuẩn nhưng user chưa được cấp, gồm cả thay thế thiết bị theo Green Policy"),
        _t("b2_adhoc_standard", "B2", "b", "Bổ sung thiết bị thông thường",
           [("new_hire", False), ("within_standard", True), ("valuable", False)],
           [("line_or_function_head", "Line Manager hoặc Function Head duyệt"), _HEAD_IT],
           [_TICKET, _HANDOVER],
           ["Ticket SDP", "IT kiểm tra chuẩn cấp bậc", "Line Manager / Function Head duyệt", _HEAD_IT[1],
            _FAD_STEP, *_BUY],
           self_approval=_SELF, note=_STANDARD_NOTE, requester="Nhân viên hoặc Trưởng phòng (ticket SDP)",
           basis="Nhu cầu công việc; IT đối chiếu chuẩn còn thiếu", source="Kho → mua mới",
           fa_impact="Mua mới: ghi tăng, chi phí của phòng ban yêu cầu",
           summary="Thiết bị nhóm thông thường (màn hình, chuột, bàn phím, headset, IP Phone, UPS, khác) trong tiêu chuẩn nhưng user chưa được cấp"),
        _t("c1_exception_value", "C1", "c", "Ngoại lệ thiết bị giá trị lớn",
           [("new_hire", False), ("within_standard", False), ("laptop_unqualified", False), ("valuable", True)],
           [("md", "Managing Director (MD) duyệt"), _HEAD_IT],
           [("ticket", "Ticket + giải trình ngoại lệ", "none"), _HANDOVER],
           ["Ticket SDP + giải trình", "MD duyệt", _HEAD_IT[1], _FAD_STEP, *_BUY],
           self_approval="Người yêu cầu là cấp MD trở lên → tự phê duyệt (IT xác nhận kèm ghi chú).", note=_OUT_NOTE,
           requester="Nhân viên, Trưởng phòng, Giám đốc (ticket SDP)",
           basis="Giải trình nhu cầu + đánh giá tác động chi phí", source="Thường mua mới",
           fa_impact="Ghi tăng; ghi rõ phần vượt chuẩn và trung tâm chi phí",
           summary="Ngoài tiêu chuẩn, thiết bị PC / Laptop (nhóm giá trị lớn)"),
        _t("c2_exception_standard", "C2", "c", "Ngoại lệ thiết bị thông thường",
           [("new_hire", False), ("within_standard", False), ("laptop_unqualified", False), ("valuable", False)],
           [("function_head", "Function Head duyệt (chủ chi phí phòng ban)"), _HEAD_IT],
           [("ticket", "Ticket + giải trình ngoại lệ", "none"), _HANDOVER],
           ["Ticket SDP + giải trình", "Function Head duyệt", _HEAD_IT[1], _FAD_STEP, *_BUY],
           self_approval=_SELF, note=_OUT_NOTE, requester="Nhân viên, Trưởng phòng, Giám đốc (ticket SDP)",
           basis="Giải trình nhu cầu + đánh giá tác động chi phí", source="Thường mua mới",
           fa_impact="Ghi tăng; ghi rõ phần vượt chuẩn và trung tâm chi phí",
           summary="Ngoài tiêu chuẩn, thiết bị nhóm thông thường"),
        _t("c3_reuse_laptop", "C3", "c", "Tận dụng laptop cũ",
           [("new_hire", False), ("within_standard", False), ("laptop_unqualified", True)],
           [("function_head", "Function Head duyệt (chủ chi phí phòng ban)"), _HEAD_IT],
           [_TICKET, ("condition", "Laptop cũ không còn đáp ứng chuẩn Man trở lên, không đề xuất nâng cấp", "none"),
            _HANDOVER],
           ["Ticket SDP", "IT chọn laptop cũ không còn đạt chuẩn Man+", "Function Head duyệt", _HEAD_IT[1],
            "Cấp phát + cập nhật SDP", "Ký biên bản bàn giao"],
           self_approval=_SELF,
           note="Chỉ được đổi sang laptop cũ khác cấu hình cao hơn cũng thuộc loại không còn đạt chuẩn Man+.",
           requester="Trưởng phòng (ticket SDP)", basis="User chưa đạt chuẩn laptop",
           source="Chỉ máy cũ thu hồi trong kho", fa_impact="Đổi người dùng; thường đã hết khấu hao",
           summary="User chưa đạt chuẩn laptop → tận dụng laptop cũ trong kho"),
    ]  # fmt: skip


class GrantPolicy(_Model):
    value_devices: list[DeviceLabel] = Field(default_factory=lambda: ["PC", "Laptop"], max_length=30)
    contexts: list[GrantContext] = Field(
        default_factory=lambda: [GrantContext(**c) for c in default_contexts()], min_length=1, max_length=6
    )
    questions: list[GrantQuestion] = Field(
        default_factory=lambda: [GrantQuestion(**q) for q in default_questions()], max_length=20
    )
    types: list[GrantType] = Field(
        default_factory=lambda: [GrantType(**t) for t in default_types()], min_length=1, max_length=30
    )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        for what, keys in (
            ("Ngữ cảnh", [c.key for c in self.contexts]),
            ("Câu hỏi", [q.key for q in self.questions]),
            ("Tình huống", [t.key for t in self.types]),
        ):
            if len(set(keys)) != len(keys):
                raise ValueError(f"{what} bị trùng mã.")
        if len({t.code for t in self.types}) != len(self.types):
            raise ValueError("Mã tình huống (code) bị trùng.")
        if len({fold(v) for v in self.value_devices}) != len(self.value_devices):
            raise ValueError("Nhóm giá trị lớn bị trùng.")
        contexts, questions = {c.key for c in self.contexts}, {q.key for q in self.questions}
        for t in self.types:
            if t.context not in contexts:
                raise ValueError(f"Tình huống {t.code} thuộc ngữ cảnh không tồn tại.")
            if bad := [c.question for c in t.when if c.question not in questions]:
                raise ValueError(f"Tình huống {t.code} dùng câu hỏi không tồn tại: {', '.join(bad)}.")
        return self


def default_policy() -> GrantPolicy:
    return GrantPolicy()


def is_classified(policy: GrantPolicy, type_key: str | None) -> bool:
    """The one test for "has a type the matrix still knows" (a key removed from the matrix counts as unclassified)."""
    return type_key is not None and any(t.key == type_key for t in policy.types)


def classify(policy: GrantPolicy, answers: dict[str, bool]) -> str | None:
    """First situation, in matrix order, whose every condition matches the answers. An unanswered question never
    matches; a situation without conditions is only ever picked by hand."""
    for t in policy.types:
        if t.when and all(answers.get(c.question) is c.answer for c in t.when):
            return t.key
    return None


def matrix_devices(settings: LifecycleSettings) -> list[MatrixDevice]:
    """Columns of the Ma trận cấp phát thiết bị (derived from the hand-written lines until a matrix is saved)."""
    m = settings.allocation_matrix or matrix_from_standard(settings.allocation_standard)
    return m.devices


def device_for(
    product_type: str | None, asset_name: str | None, devices: list[MatrixDevice], value_devices: list[str]
) -> dict[str, Any] | None:
    """The matrix column an asset belongs to ({key, name, valuable}); None when unknown. A column with
    `product_contains` only takes assets whose name contains it (same rule as `allocation.matches`)."""
    if not product_type:
        return None
    f, name = fold(product_type), fold(asset_name or "")
    d = next(
        (
            d
            for d in devices
            if f in {fold(p) for p in d.product_types}
            and (not d.product_contains or fold(d.product_contains) in name)
        ),
        None,
    )
    if d is None:
        return None
    return {"key": d.label, "name": d.label, "valuable": fold(d.label) in {fold(v) for v in value_devices}}


def type_label(code: str | None, name: str | None) -> str:
    """ "A1 · Cấp từ tồn kho"; a Phase 85 snapshot has no code, so empty parts are dropped."""
    return " · ".join(x for x in (code, name) if x)


def device_mismatch(policy: GrantPolicy, type_key: str | None, device: dict[str, Any] | None) -> bool:
    """The situation's "valuable device" condition contradicts the row's known device group (a flag, never a block)."""
    t = next((t for t in policy.types if t.key == type_key), None)
    if t is None or device is None:
        return False
    auto = {q.key for q in policy.questions if q.auto == "valuable_device"}
    return any(c.question in auto and c.answer != device["valuable"] for c in t.when)


async def load(session: AsyncSession) -> GrantPolicy:
    # An old-shape payload fails validation: load_settings logs it and falls back to the defaults.
    return await load_settings(session, MODULE_ID, SETTINGS_KEY, GrantPolicy)
