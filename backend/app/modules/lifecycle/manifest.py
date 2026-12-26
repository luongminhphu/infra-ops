"""Module 1 – IT Lifecycle (onboard/offboard).

Phase 2: read SDP (RTR requests, users, assets) and BioStar, reconcile by employee ID.
Phase 69: AD / Exchange / Entra steps run in onboard/offboard when `microsoft_enabled` is on.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.modules.manifest import (
    NAV_ASSETS,
    NAV_PLAYBOOK,
    NAV_REVIEWS,
    NAV_SETUP,
    NAV_SOURCES,
    NAV_STATS,
    NAV_WORK,
    DashboardWidget,
    ModuleManifest,
    NavItem,
    NextActionSource,
    Permission,
    ScheduledTask,
)
from app.modules.lifecycle import attendance_drafts, next_actions
from app.modules.lifecycle.api import router
from app.modules.lifecycle.assignment import REASSIGN_JOB
from app.modules.lifecycle.attendance_api import router as attendance_router
from app.modules.lifecycle.documents import HANDOVER, RETURN
from app.modules.lifecycle.documents_api import router as documents_router
from app.modules.lifecycle.escalation import ALERT, ESCALATION
from app.modules.lifecycle.facts import FACTS
from app.modules.lifecycle.grants_api import next_action as grants_action
from app.modules.lifecycle.grants_api import router as grants_router
from app.modules.lifecycle.inventory_api import router as inventory_router
from app.modules.lifecycle.jobs_api import router as jobs_router
from app.modules.lifecycle.metrics_api import router as metrics_router
from app.modules.lifecycle.offboard_review import next_action as offboard_review_action
from app.modules.lifecycle.offboard_review_api import router as offboard_review_router
from app.modules.lifecycle.sdp_ids_api import router as sdp_ids_router
from app.modules.lifecycle.search import SEARCH
from app.modules.lifecycle.stock import ASSET_DISPOSE, ASSET_STATE
from app.modules.lifecycle.stock import router as stock_router
from app.modules.lifecycle.stocktake_api import next_action as stocktake_action
from app.modules.lifecycle.stocktake_api import router as stocktake_router
from app.modules.lifecycle.stocktake_record import STOCKTAKE_RECORD
from app.modules.lifecycle.workflows import (
    ASSET_DEBT,
    MAILBOX_RELEASE,
    OFFBOARD,
    ONBOARD,
    TITLE_CHANGE,
    TRANSFER,
)


async def _sync(session: AsyncSession) -> dict[str, Any]:
    from app.modules.lifecycle.sync import scheduled_sync

    return await scheduled_sync(session)


async def _attendance_auto_draft(session: AsyncSession) -> dict[str, Any]:
    from datetime import datetime

    from app.core.timeutil import TZ

    return await attendance_drafts.auto_compose(session, datetime.now(TZ))


async def _jobs(session: AsyncSession) -> dict[str, Any]:
    from sqlalchemy import func, select

    from app.core.workflow.models import Job

    rows = (
        await session.execute(
            select(Job.workflow_key, Job.status, func.count())
            .where(Job.module_id == "lifecycle")
            .group_by(Job.workflow_key, Job.status)
        )
    ).all()
    return {"counts": [{"workflow": w, "status": s, "count": n} for w, s, n in rows]}


async def _empty(session: AsyncSession) -> dict[str, Any]:
    return {}


async def _summary(session: AsyncSession) -> dict[str, Any]:
    from app.modules.lifecycle.widgets import reconciliation_summary

    return await reconciliation_summary(session)


RECON_VIEW = "lifecycle.reconciliation.view"

manifest = ModuleManifest(
    id="lifecycle",
    name="Vòng đời nhân sự",
    description="Onboard/Offboard nhân sự và đối soát tài khoản, tài sản, ra vào.",
    permissions=[
        Permission("lifecycle.job.view", "Xem Job onboard/offboard", ("manager", "supervisor", "operator")),
        Permission(
            "lifecycle.job.execute", "Thực thi Job onboard/offboard", ("manager", "supervisor", "operator")
        ),
        Permission(
            "lifecycle.job.view_all",
            "Xem Job onboard/offboard của mọi người (không có: chỉ Job của mình và Job chưa ai nhận)",
            ("manager", "supervisor"),
        ),
        Permission(
            "lifecycle.job.assign",
            "Chuyển Job onboard/offboard cho Operator khác (đổi Technician trên SDP)",
            ("manager", "supervisor"),
        ),
        Permission(
            ESCALATION,
            "Nhận email ngay khi Offboard quá giờ khoá mà chưa khoá (có tên nhân viên)",
            ("manager",),
        ),
        Permission("lifecycle.job.override_close", "Đóng Job khi chưa có biên bản đã ký", ("manager",)),
        Permission("lifecycle.reconciliation.view", "Xem đối soát", ("manager", "supervisor", "operator")),
        Permission(
            "lifecycle.reconciliation.sync",
            "Đồng bộ dữ liệu và đánh dấu lệch đã biết",
            ("manager", "supervisor", "operator"),
        ),
        Permission(
            "lifecycle.documents.view",
            "Xem biên bản bàn giao/thu hồi",
            ("manager", "supervisor", "operator"),
        ),
        Permission(
            "lifecycle.documents.create",
            "Lập, chốt biên bản và tải bản đã ký",
            ("manager", "supervisor", "operator"),
        ),
        Permission(
            "lifecycle.templates.manage", "Quản lý mẫu biên bản và huỷ biên bản đã chốt", ("manager",)
        ),
        Permission("lifecycle.settings.manage", "Cấu hình mapping của module", ("manager",)),
        Permission(
            "lifecycle.stock.manage",
            "Cập nhật tồn kho: đánh dấu hàng thu hồi, chuyển sang / trả về từ Chờ thanh lý trên SDP",
            ("manager", "supervisor"),
        ),
        Permission(
            "lifecycle.attendance.export",
            "Xuất báo cáo chấm công (log ra vào BioStar) theo Mã NV",
            ("manager", "supervisor", "operator"),
        ),
        Permission(
            "lifecycle.attendance.send",
            "Soạn và gửi email báo cáo chấm công theo nhóm",
            ("manager", "supervisor"),
        ),
        Permission(
            "lifecycle.offboard_review.export",
            "Rà soát nhân sự nghỉ việc hằng tháng và lập email gửi HR (ISO 27001)",
            ("manager", "supervisor"),
        ),
        Permission(
            "lifecycle.stocktake.view",
            "Xem kỳ kiểm kê tài sản IT và xuất file đối chiếu cho Hành chánh / Kế toán",
            ("manager", "supervisor", "operator"),
        ),
        Permission(
            "lifecycle.stocktake.view_all",
            "Xem toàn bộ kỳ kiểm kê (tiến độ mọi khu, chênh lệch, danh mục khu) và tải file Excel",
            ("manager", "supervisor"),
        ),
        Permission(
            "lifecycle.stocktake.count",
            "Kiểm thực tế: đánh dấu tài sản có / không, thêm tài sản ngoài sổ",
            ("manager", "supervisor", "operator"),
        ),
        Permission(
            "lifecycle.stocktake.assign",
            "Giao khu kiểm kê cho Operator và chuyển tài sản giữa các khu",
            ("manager", "supervisor"),
        ),
        Permission(
            "lifecycle.stocktake.manage",
            "Mở / kết thúc / đóng kỳ kiểm kê và chọn hướng xử lý chênh lệch",
            ("manager", "supervisor"),
        ),
        Permission(
            "lifecycle.stocktake.delete",
            "Xoá kỳ kiểm kê mở nhầm (chưa đóng, chưa có biên bản)",
            (),
        ),
        Permission(
            "lifecycle.stocktake.finance",
            "Xem/nhập số liệu tài chính kiểm kê (nguyên giá, giá trị còn lại)",
            ("manager", "supervisor"),
        ),
        Permission(
            "lifecycle.grant.view",
            "Xem ma trận cấp phát tài sản (sơ đồ, bảng, phân loại nhanh)",
            ("manager", "supervisor", "operator", "viewer"),
        ),
        Permission("lifecycle.grant.manage", "Sửa ma trận loại cấp phát", ("manager",)),
        Permission(
            "lifecycle.grant.classify",
            "Phân loại lần cấp phát, xác nhận phê duyệt / bằng chứng",
            ("manager", "supervisor", "operator"),
        ),
        Permission("lifecycle.grant.reconcile", "Đánh dấu đã đối soát cấp phát (Finance)", ("manager",)),
        # Administrator has every permission; only Managers among the other roles may dispose.
        Permission(
            "lifecycle.stock.dispose", "Thanh lý tài sản (trạng thái Disposed) trên SDP", ("manager",)
        ),
    ],
    routers=[
        router,
        documents_router,
        jobs_router,
        inventory_router,
        stock_router,
        attendance_router,
        offboard_review_router,
        stocktake_router,
        sdp_ids_router,
        grants_router,
        metrics_router,
    ],
    workflows=[
        ONBOARD,
        OFFBOARD,
        MAILBOX_RELEASE,
        ASSET_DEBT,
        TRANSFER,
        TITLE_CHANGE,
        REASSIGN_JOB,
        ASSET_STATE,
        ASSET_DISPOSE,
    ],
    document_kinds=[HANDOVER, RETURN, STOCKTAKE_RECORD],
    # Filed under the shared menu headings by what each page is for (core orders the headings).
    nav=[
        NavItem("Job onboard / offboard", "/lifecycle/jobs", "workflow", "lifecycle.job.view", NAV_WORK),
        NavItem(
            "Đối soát theo Mã NV", "/lifecycle/reconciliation", "git-compare-arrows", RECON_VIEW, NAV_WORK
        ),
        NavItem("Kho thiết bị", "/lifecycle/stock", "package", "lifecycle.job.view", NAV_ASSETS),
        NavItem(
            "Ma trận cấp phát tài sản",
            "/lifecycle/grants",
            "layout-grid",
            "lifecycle.grant.view",
            NAV_PLAYBOOK,
        ),
        NavItem("Biên bản", "/lifecycle/documents", "file-text", "lifecycle.documents.view", NAV_ASSETS),
        NavItem("Chỉ số Job", "/lifecycle/metrics", "gauge", "lifecycle.job.view_all", NAV_STATS),
        NavItem(
            "Báo cáo chấm công", "/lifecycle/attendance", "clock", "lifecycle.attendance.export", NAV_REVIEWS
        ),
        NavItem(
            "Rà soát nghỉ việc (ISO)",
            "/lifecycle/offboard-review",
            "user-check",
            "lifecycle.offboard_review.export",
            NAV_REVIEWS,
        ),
        NavItem(
            "Kiểm kê tài sản IT",
            "/lifecycle/stocktake",
            "clipboard-check",
            "lifecycle.stocktake.view",
            NAV_WORK,
        ),
        NavItem(
            "Các lần chạy thử", "/lifecycle/dry-runs", "flask-conical", "core.workflow.dry_run", NAV_WORK
        ),
        NavItem("Request RTR", "/lifecycle/requests", "ticket", RECON_VIEW, NAV_SOURCES),
        NavItem("Đồng bộ dữ liệu", "/lifecycle/sync", "refresh-cw", RECON_VIEW, NAV_SOURCES),
        # Configuration of the Jobs (steps, checklists): for checklist managers. Operators read each step's checklist in
        # the Job itself and the "how" in the Playbook.
        NavItem("Lưu đồ quy trình", "/lifecycle/flows", "route", "core.workflow.checklist.manage", NAV_SETUP),
        NavItem("Mẫu biên bản", "/lifecycle/templates", "file-cog", "lifecycle.templates.manage", NAV_SETUP),
        NavItem("Cấu hình module", "/lifecycle/settings", "settings", "lifecycle.settings.manage", NAV_SETUP),
    ],
    # Microsoft connectors are used only by steps that run when `microsoft_enabled` is on (Phase 69).
    connectors_used=["sdp", "biostar", "exchange", "active_directory", "msgraph"],
    facts=FACTS,
    search_sources=[SEARCH],
    scheduled_tasks=[
        ScheduledTask(
            "lifecycle.sync",
            "Đọc SDP + BioStar và đối soát theo Mã NV",
            _sync,
            interval_seconds=4 * 3600,  # every 4 hours; "Đồng bộ ngay" for anything sooner
            timeout_seconds=1800,
        ),
        ScheduledTask(
            "lifecycle.attendance_auto_draft",
            "Soạn sẵn email chấm công theo nhóm sau 08:00 ngày 26 (chạy bù nếu lỡ)",
            _attendance_auto_draft,
            interval_seconds=3600,
            timeout_seconds=1800,  # < the scheduler lease (3600)
        ),
    ],
    alerts=[ALERT],
    next_actions=[
        NextActionSource("lifecycle.jobs", "lifecycle.job.view", next_actions.load, next_actions.summary),
        NextActionSource(
            "lifecycle.offboard_review", "lifecycle.offboard_review.export", offboard_review_action
        ),
        NextActionSource("lifecycle.stocktake", "lifecycle.stocktake.count", stocktake_action),
        NextActionSource("lifecycle.grants", "lifecycle.grant.classify", grants_action),
        NextActionSource(
            "lifecycle.attendance_drafts", "lifecycle.attendance.send", attendance_drafts.next_action
        ),
    ],
    dashboard_widgets=[
        # The team's RTR queue on the main page: technicians take requests themselves (no automatic split);
        # the browser loads the jobs itself so a claim refreshes it at once.
        DashboardWidget(
            "lifecycle.team_queue",
            "Hàng đợi request RTR của team",
            "lifecycle_team_queue",
            "lifecycle.job.execute",
            _empty,
            order=2,  # after the person's own next actions
        ),
        DashboardWidget(
            "lifecycle.jobs",
            "Job onboard / offboard",
            "lifecycle_jobs",
            "lifecycle.job.view_all",
            _jobs,
            order=3,
        ),
        DashboardWidget(
            "lifecycle.reconciliation",
            "Đối soát theo Mã NV",
            "lifecycle_reconciliation",
            "lifecycle.reconciliation.view",
            _summary,
            order=5,
        ),
    ],
    migrations_branch="lifecycle",
)
