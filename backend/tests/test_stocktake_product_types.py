"""GET /stocktakes/{id} carries the asset type catalog for the add-extra dialog."""

from __future__ import annotations

from tests.test_stocktake_extra_user import _stocktake

S = "/api/lifecycle/settings"


async def test_stocktake_returns_the_cleaned_product_type_catalog(admin) -> None:  # type: ignore[no-untyped-def]
    sid, _ = await _stocktake()
    values = (await admin.get(S)).json()["values"]
    try:
        r = await admin.put(S, json={**values, "asset_product_types": [" Laptop ", "", "Máy in", "Laptop"]})
        assert r.status_code == 200, r.text
        got = await admin.get(f"/api/lifecycle/stocktakes/{sid}")
        assert got.status_code == 200 and got.json()["product_types"] == ["Laptop", "Máy in"]
    finally:
        await admin.put(S, json=values)
