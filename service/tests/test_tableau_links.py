"""Tableau 的網址（/views/<workbook>/<view>）對應到這裡的報表與 view：移轉之前的連結換到新的網址。"""

from __future__ import annotations

import warnings
from pathlib import Path
from typing import Any

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from tmig.access.directory import Directory, DirectoryUser
from tmig.access.permissions import Permissions
from tmig_service import create_app
from tmig_service.auth import AuthSettings
from tmig_service.tableau_links import find, named, url_key

ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = Directory(
    users=[
        DirectoryUser(name="alice", groups=["All Users"], site_role="Viewer"),
        DirectoryUser(name="bob", groups=["All Users"], site_role="Explorer"),
        DirectoryUser(name="carol", groups=["All Users"], site_role="Viewer"),
    ]
)


def test_url_key() -> None:
    assert url_key("Sales by Region") == url_key("SalesbyRegion") == "salesbyregion"
    assert url_key("Sales v2.0 (final)") == url_key("Salesv2_0final") == "salesv20final"
    assert url_key("銷售 總覽") == "銷售總覽"
    assert url_key(" -_/ ") == ""


def test_find_prefers_exported_names() -> None:
    items = [
        ("a", named(["SalesOverview"], ["銷售總覽"])),
        ("b", named([], ["Sales Overview"])),
        ("c", named(["sheet0"], ["月報"])),
    ]
    # 匯出的網址名稱優先（不分大小寫）；沒有才依名稱推定
    assert find(items, "salesoverview") == ("a", "exported")
    assert find(items, "sheet0") == ("c", "exported")
    assert find(items, "月報") == ("c", "name")
    assert find(items, "nope") is None
    assert find(items, "---") is None
    # 依名稱推定：去掉空白與標點、不分大小寫
    assert find(items[1:], "SalesOverview") == ("b", "name")
    # 不只一個符合：不猜
    twins = [("a", named([], ["Sales Overview"])), ("b", named([], ["sales-overview"]))]
    assert find(twins, "SalesOverview") is None
    same = [("a", named(["Sales"], [])), ("b", named(["sales"], []))]
    assert find(same, "Sales") is None


def test_tableau_view_by_name() -> None:
    """沒有從 Tableau Server 匯出的資料：依名稱推定；cases.yaml 的 sheets 記了工作表在 Tableau 上的網址名稱。"""
    client = TestClient(create_app(ROOT / "fixtures", ROOT / "no-web-dist"))

    def look(workbook: str, view: str | None = None) -> Any:
        params = {"workbook": workbook, **({"view": view} if view else {})}
        return client.get("/api/tableau-view", params=params)

    found = look("superstore_demo", "SalesbyRegion").json()
    assert found["workbook"] == "superstore_demo" and found["matched"] == "name"
    assert (found["kind"], found["id"]) == ("s", "ws_sales_by_region")
    assert found["view_matched"] == "exported"  # cases.yaml 的 sheets
    # workbook 的名稱：去掉標點、不分大小寫
    found = look("SuperstoreDemo", "monthlyprofit").json()
    assert (found["workbook"], found["id"]) == ("superstore_demo", "ws_monthly_profit")
    # dashboard 沒有記網址名稱：依名稱
    found = look("superstore_demo", "銷售總覽").json()
    assert found["kind"] == "d" and found["view_matched"] == "name"
    # 只有 workbook、或找不到 view：回報表，不指定 view
    for response in (look("superstore_demo"), look("superstore_demo", "nope")):
        assert response.status_code == 200
        assert response.json()["workbook"] == "superstore_demo"
        assert response.json()["kind"] is None and response.json()["id"] is None
    # 名稱的一部分不算
    assert look("superstore", "SalesbyRegion").status_code == 404
    assert look("nope").status_code == 404
    assert client.get("/api/tableau-view").status_code == 422


def exported(show_tabs: bool = True) -> Permissions:
    """從 Tableau Server 匯出的權限：workbook 與 view 的網址名稱（中文名稱的 view Tableau 另外編號）。"""

    def read(user: str) -> list[dict[str, Any]]:
        return [{"grantee": {"kind": "user", "name": user}, "capabilities": {"Read": "Allow"}}]

    return Permissions.model_validate(
        {
            "workbooks": [
                {
                    "id": "w1",
                    "name": "superstore_demo",
                    "content_url": "SalesOverview_15",
                    "show_tabs": show_tabs,
                    "rules": [*read("alice"), *read("bob")],
                    "views": [
                        {
                            "id": "v1",
                            "name": "銷售總覽",
                            "view_url_name": "sheet0",
                            "rules": read("alice"),
                        },
                        {
                            "id": "v2",
                            "name": "Monthly Profit",
                            "view_url_name": "MonthlyProfit",
                            "rules": read("bob"),
                        },
                    ],
                }
            ]
        }
    )


def login(client: TestClient, name: str) -> TestClient:
    assert client.post("/auth/dev", json={"username": name}).status_code == 200
    return client


def test_tableau_view_by_exported_names(fixtures: Path) -> None:
    """有 Tableau Server 匯出的網址名稱時以它為準：名稱推定不出來的（改過名的 workbook、中文名稱的 view）也找得到。"""
    settings = AuthSettings(mode="dev", directory=DIRECTORY, permissions=exported())
    client = TestClient(create_app(fixtures, ROOT / "no-web-dist", auth=settings))
    alice = login(client, "alice")
    found = alice.get("/api/tableau-view?workbook=SalesOverview_15&view=sheet0").json()
    assert found["workbook"] == "secure" and found["matched"] == "exported"
    assert found["kind"] == "d" and found["view_name"] == "銷售總覽"
    assert found["view_matched"] == "exported"
    found = alice.get("/api/tableau-view?workbook=salesoverview_15&view=MonthlyProfit").json()
    assert (found["kind"], found["id"]) == ("s", "ws_monthly_profit")
    # 沒有這份報表的權限：與不存在相同；沒有登入不能查
    carol = login(client, "carol")
    assert carol.get("/api/tableau-view?workbook=SalesOverview_15&view=sheet0").status_code == 404
    anonymous = TestClient(create_app(fixtures, ROOT / "no-web-dist", auth=settings))
    response = anonymous.get("/api/tableau-view?workbook=SalesOverview_15&view=sheet0")
    assert response.status_code == 401


def test_tableau_view_follows_view_permissions(fixtures: Path) -> None:
    """不以分頁顯示的報表：只在登入者看得到的 view 中找。"""
    settings = AuthSettings(mode="dev", directory=DIRECTORY, permissions=exported(show_tabs=False))
    client = TestClient(create_app(fixtures, ROOT / "no-web-dist", auth=settings))
    bob = login(client, "bob")
    found = bob.get("/api/tableau-view?workbook=SalesOverview_15&view=MonthlyProfit").json()
    assert (found["kind"], found["id"]) == ("s", "ws_monthly_profit")
    hidden = bob.get("/api/tableau-view?workbook=SalesOverview_15&view=sheet0").json()
    assert hidden["workbook"] == "secure" and hidden["kind"] is None
    alice = login(client, "alice")
    found = alice.get("/api/tableau-view?workbook=SalesOverview_15&view=sheet0").json()
    assert found["kind"] == "d"
