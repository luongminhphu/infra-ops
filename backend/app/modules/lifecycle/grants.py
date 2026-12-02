"""Grant-type matrix (Phase 85): how each kind of equipment grant is requested, approved and evidenced."""

from __future__ import annotations

import re
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.settings.service import load_settings
from app.modules.lifecycle.settings import MODULE_ID

SETTINGS_KEY = "grant_policy"
TYPE_KEYS = ("onboarding", "transfer", "adhoc", "replacement", "utilization", "exception")
SLUG = re.compile(r"^[a-z0-9_]{1,40}$")
# Fixed requirement of a return row (not part of the editable matrix).
RETURN_REQUIREMENTS = {"evidence": [{"key": "return_signed", "label": "Biên bản thu hồi đã ký"}]}


class GrantApproval(BaseModel):
    key: str = Field(pattern=SLUG.pattern)
    label: str = Field(min_length=1, max_length=200)


class GrantEvidence(BaseModel):
    key: str = Field(pattern=SLUG.pattern)
    label: str = Field(min_length=1, max_length=200)
    auto: Literal["none", "request", "handover_signed"] = "none"


class GrantType(BaseModel):
    key: Literal["onboarding", "transfer", "adhoc", "replacement", "utilization", "exception"]
    name: str = Field(min_length=1, max_length=60)
    summary: str = Field(max_length=200)
    recipients: str = Field(max_length=300)
    requester: str = Field(max_length=300)
    scope: str = Field(max_length=500)
    basis: str = Field(max_length=500)
    approvals: list[GrantApproval] = Field(max_length=6)
    escalation: str = Field(max_length=300)
    source: str = Field(max_length=300)
    fa_impact: str = Field(max_length=300)
    evidence: list[GrantEvidence] = Field(max_length=8)

    @model_validator(mode="after")
    def _unique_keys(self) -> Self:
        for items in (self.approvals, self.evidence):
            if len({i.key for i in items}) != len(items):
                raise ValueError("Mã mục bị trùng trong cùng một loại.")
        return self


def _t(key, name, summary, recipients, requester, scope, basis, approvals, escalation, source, fa, evidence):  # type: ignore[no-untyped-def]
    return {
        "key": key, "name": name, "summary": summary, "recipients": recipients, "requester": requester,
        "scope": scope, "basis": basis, "approvals": [{"key": k, "label": v} for k, v in approvals],
        "escalation": escalation, "source": source, "fa_impact": fa,
        "evidence": [{"key": k, "label": v, "auto": a} for k, v, a in evidence],
    }  # fmt: skip


_HANDOVER = ("handover_signed", "Biên bản bàn giao đã ký", "handover_signed")


def default_types() -> list[dict]:  # type: ignore[type-arg]
    return [
        _t("onboarding", "Onboarding", "Cấp mới cho nhân sự mới", "Nhân viên mới, Intern, Vendor",
           "HRD (RTR trên SDP)", "Bộ thiết bị theo chuẩn cấp bậc trong Ma trận cấp phát thiết bị",
           "RTR đã duyệt + chuẩn cấp bậc theo chức danh",
           [("hrd", "HRD xác nhận RTR"), ("it_manager", "IT Manager")],
           "Phải mua mới → thêm Giám đốc IT", "Kho, ưu tiên máy thu hồi → mua mới",
           "Lấy kho: đổi người dùng · Mua mới: ghi tăng",
           [("rtr", "RTR hợp lệ + ngày bắt đầu", "request"), _HANDOVER,
            ("asset_tag", "Asset tag / mã TSCĐ trên SDP", "none")]),
        _t("transfer", "Điều chuyển", "Đổi phòng ban / chức danh",
           "Nhân viên đang làm, đổi phòng ban hoặc cấp bậc", "HRD (quyết định điều chuyển / bổ nhiệm)",
           "Phần chênh lệch giữa chuẩn cũ và chuẩn mới: cấp thêm hoặc thu hồi",
           "Quyết định điều chuyển / bổ nhiệm + chuẩn cấp bậc mới",
           [("hrd", "HRD"), ("it_manager", "IT Manager")],
           "Phải mua mới → thêm Giám đốc IT", "Kho; thu hồi thiết bị vượt chuẩn mới",
           "Điều chuyển trong sổ: đổi người dùng, phòng ban, trung tâm chi phí",
           [("decision", "Quyết định điều chuyển / bổ nhiệm", "request"),
            ("return_report", "Biên bản thu hồi (nếu có)", "none"), _HANDOVER]),
        _t("adhoc", "Bổ sung", "Thêm hoặc nâng cấp trong chuẩn (Adhoc)", "Nhân viên đang làm",
           "Nhân viên hoặc Trưởng phòng (ticket SDP)",
           "Thêm hoặc nâng cấp nhưng tổng sau khi cấp vẫn trong chuẩn cấp bậc",
           "Nhu cầu công việc; IT đối chiếu chuẩn còn thiếu",
           [("function_head", "Function Head (chủ chi phí)"), ("it_manager", "IT Manager")],
           "Mua mới trên [ngưỡng] → thêm Giám đốc IT", "Kho → mua mới",
           "Mua mới: ghi tăng, chi phí của phòng ban yêu cầu",
           [("ticket", "Ticket + Function Head duyệt", "none"),
            ("in_standard", "IT xác nhận còn trong chuẩn", "none"), _HANDOVER]),
        _t("replacement", "Thay thế", "Đổi máy hỏng / mất (một đổi một, cùng chuẩn)", "Nhân viên đang làm",
           "Nhân viên hoặc IT Helpdesk (ticket sự cố)", "Đổi một thiết bị lấy một thiết bị cùng chuẩn",
           "IT đánh giá không sửa được hoặc sửa không kinh tế; mất: có tường trình",
           [("it_manager", "IT Manager")],
           "Mất / hư do người dùng → thêm Trưởng phòng + HRD (bồi hoàn)",
           "Kho, máy thu hồi trước → mua mới",
           "Máy cũ: ghi giảm / thanh lý · Máy mới: đổi người dùng hoặc ghi tăng",
           [("tech_assessment", "Phiếu đánh giá kỹ thuật", "none"),
            ("old_return", "Biên bản thu hồi máy cũ", "none"),
            ("disposal", "Đề nghị thanh lý / ghi giảm", "none"), _HANDOVER]),
        _t("utilization", "Tận dụng", "Cấp máy cũ ngoài chuẩn (Utilization)",
           "Intern, Vendor, nhân viên ngoài diện cấp laptop theo chuẩn", "Trưởng phòng (ticket SDP)",
           "Chỉ máy cũ còn tốt trong kho; không có máy phù hợp thì chờ",
           "Máy ≥ 5 năm hoặc dưới cấu hình Standard, không tái cấp cho cấp Manager trở lên",
           [("function_head", "Function Head"), ("it_manager", "IT Manager")],
           "Không có máy phù hợp → chờ, không chuyển thành mua mới", "Chỉ máy thu hồi",
           "Đổi người dùng; thường đã hết khấu hao",
           [("ticket", "Ticket + lý do tận dụng + Function Head duyệt", "none"),
            ("condition", "IT xác nhận tình trạng, đã xoá dữ liệu cũ", "none"), _HANDOVER]),
        _t("exception", "Ngoại lệ", "Vượt chuẩn (Exception): số lượng, cấu hình, cấp sớm", "Mọi đối tượng",
           "Nhân viên, Trưởng phòng, Giám đốc (ticket SDP)",
           "Vượt chuẩn về số lượng, cấu hình, cấp sớm hoặc trường hợp đặc biệt",
           "Giải trình nhu cầu + đánh giá tác động chi phí",
           [("function_head", "Function Head"), ("it_director", "Giám đốc IT đánh giá"),
            ("ceo", "Giám đốc điều hành")],
           "Có thời hạn: xem lại sau [12] tháng", "Thường mua mới",
           "Ghi tăng; ghi rõ phần vượt chuẩn và trung tâm chi phí",
           [("ticket", "Ticket + giải trình ngoại lệ", "none"),
            ("quote", "IT đánh giá + báo giá", "none"),
            ("ceo_approved", "Giám đốc điều hành duyệt", "none"), _HANDOVER]),
    ]  # fmt: skip


class GrantPolicy(BaseModel):
    types: list[GrantType] = Field(default_factory=lambda: [GrantType(**t) for t in default_types()])

    @field_validator("types")
    @classmethod
    def _all_six(cls, v: list[GrantType]) -> list[GrantType]:
        if tuple(t.key for t in v) != TYPE_KEYS:
            raise ValueError("Phải có đủ 6 loại cấp phát, mỗi loại một lần, đúng thứ tự.")
        return v


def default_policy() -> GrantPolicy:
    return GrantPolicy()


async def load(session: AsyncSession) -> GrantPolicy:
    return await load_settings(session, MODULE_ID, SETTINGS_KEY, GrantPolicy)
