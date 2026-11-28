"""Which SDP site the stock (Kho thiết bị) serves. Pure functions; ``stock_sites`` empty = filter off."""

from __future__ import annotations

from typing import Any

from app.core.text import fold
from app.modules.lifecycle.settings import LifecycleSettings


def site_in_scope(site: str | None, settings: LifecycleSettings) -> bool:
    """Equal (not contains) after fold; an asset without a site is out of scope once the filter is on."""
    if not settings.stock_sites:
        return True
    return bool(site) and fold(site or "") in {fold(x) for x in settings.stock_sites}


def in_stock_scope(asset: dict[str, Any], settings: LifecycleSettings) -> bool:
    return site_in_scope(asset.get("site"), settings)


def employee_site_ok(site: str | None, settings: LifecycleSettings) -> bool:
    """Whether the app allocates for an employee sitting at ``site``. Unknown site counts as in scope."""
    return not (site or "").strip() or site_in_scope(site, settings)
