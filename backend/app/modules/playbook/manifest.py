"""Infra Playbook: rules and how-to guides for IT Support, drawn as branching mind maps."""

from __future__ import annotations

from app.core.modules.manifest import ModuleManifest, NavItem, NextActionSource, Permission
from app.modules.playbook import next_actions
from app.modules.playbook.api import EDIT, PUBLISH, RUN, VIEW, router
from app.modules.playbook.jobs_api import router as jobs_router
from app.modules.playbook.search import SEARCH

manifest = ModuleManifest(
    id="playbook",
    name="Infra Playbook",
    description="Quy định và hướng dẫn xử lý cho IT Support, dạng sơ đồ rẽ nhánh.",
    permissions=[
        Permission(
            VIEW, "Xem Infra Playbook (bản đã xuất bản)", ("manager", "supervisor", "operator", "viewer")
        ),
        Permission(
            EDIT,
            "Soạn Playbook: thêm, sửa, thay thế bước (bản nháp, ảnh minh hoạ)",
            ("manager", "supervisor"),
        ),
        Permission(
            RUN,
            "Chạy Playbook theo Mã NV (xem dữ kiện nhân sự)",
            ("manager", "supervisor", "operator"),
        ),
        Permission(PUBLISH, "Xuất bản và xoá Playbook", ("manager", "supervisor")),
    ],
    routers=[router, jobs_router],
    next_actions=[NextActionSource("playbook.job_manual", VIEW, next_actions.load)],
    search_sources=[SEARCH],
    nav=[NavItem("Thư viện Playbook", "/playbook", "book-open", VIEW)],
    migrations_branch="playbook",
)
