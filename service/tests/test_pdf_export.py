"""檢視器的「下載＞PDF」：伺服器以登入者的身分把檢視印成 PDF，直接下載（Tableau Server 的 Download > PDF）。

以加上列層級權限的示範報表（conftest 的 secure）為例：alice 只看得到 East，dave 屬於 Managers 看得到全部。
產生 PDF 的測試需要建置好的檢視器與 Playwright 的 Chromium，缺少時略過。
"""

from __future__ import annotations

import io
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmig.access.directory import Directory, DirectoryUser
from tmig.access.permissions import Permissions
from tmig.planner.identity import Identity
from tmig_service.app import create_app
from tmig_service.auth import Authenticator, AuthSettings, SessionUser
from tmig_service.pdf_export import (
    PdfBody,
    PdfError,
    ViewPrinter,
    can_print,
    page_setup,
    session_user,
)
from tmig_service.subscriptions import SubscriptionError

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "web" / "dist"
BOARD = "db_ee909b0c"
SHEET = "ws_sales_by_region"


def chromium() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


needs_browser = pytest.mark.skipif(
    not (DIST / "index.html").is_file() or not chromium(),
    reason="需要建置好的檢視器（web/dist）與 Playwright 的 Chromium",
)

DIRECTORY = Directory(
    users=[
        DirectoryUser(name="alice", groups=["All Users"], site_role="Viewer"),
        DirectoryUser(name="carol", groups=["All Users"], site_role="Viewer"),
        DirectoryUser(name="dave", groups=["All Users", "Managers"], site_role="Viewer"),
    ]
)
PERMISSIONS = Permissions.model_validate(
    {
        "workbooks": [
            {
                "id": "w1",
                "name": "superstore_demo",
                "rules": [
                    {
                        "grantee": {"kind": "group", "name": "All Users"},
                        "capabilities": {"Read": "Allow", "ExportImage": "Allow"},
                    },
                    {
                        "grantee": {"kind": "user", "name": "carol"},
                        "capabilities": {"ExportImage": "Deny"},
                    },
                ],
            }
        ]
    }
)


def pdf_pages(pdf: bytes) -> list[tuple[tuple[float, float], str]]:
    """每一頁的寬高（點）與文字。"""
    from pypdf import PdfReader

    return [
        ((float(p.mediabox.width), float(p.mediabox.height)), " ".join(p.extract_text().split()))
        for p in PdfReader(io.BytesIO(pdf)).pages
    ]


@pytest.fixture(scope="module")
def app(fixtures: Path) -> Iterator[FastAPI]:
    settings = AuthSettings(mode="dev", directory=DIRECTORY, permissions=PERMISSIONS)
    created = create_app(fixtures, DIST, auth=settings)
    yield created
    if created.state.printer is not None:
        created.state.printer.close()


def login(app: FastAPI, user: str) -> TestClient:
    client = TestClient(app)
    assert client.post("/auth/dev", json={"username": user}).status_code == 200
    return client


@needs_browser
def test_pdf_is_rendered_as_the_signed_in_user(app: FastAPI) -> None:
    """直接下載 PDF：回應就是檔案（不經過列印對話框）；資料以登入者的身分查詢，列層級權限照套。"""
    alice, dave = login(app, "alice"), login(app, "dave")
    assert alice.get("/api/workbooks/secure/access").json()["export_pdf"] is True
    mine = alice.post("/api/workbooks/secure/pdf", json={"views": [BOARD]})
    assert mine.status_code == 200, mine.text
    assert mine.headers["content-type"] == "application/pdf"
    # 檔名是 view 的名稱（銷售總覽.pdf）
    assert mine.headers["content-disposition"] == (
        "attachment; filename*=UTF-8''%E9%8A%B7%E5%94%AE%E7%B8%BD%E8%A6%BD.pdf"
    )
    assert mine.content.startswith(b"%PDF-")
    ((size, text),) = pdf_pages(mine.content)
    # 預設 A4 直向，dashboard 縮到一頁之內；不印檢視器的介面
    assert size == pytest.approx((595.3, 841.9), abs=2)
    assert "銷售總覽" in text and "Sales by Region" in text and "Sub-Category Profit" in text
    assert "East" in text and "West" not in text
    assert "資料" not in text and " 列" not in text
    ((_, everything),) = pdf_pages(
        dave.post("/api/workbooks/secure/pdf", json={"views": [BOARD]}).content
    )
    assert "East" in everything and "West" in everything


@needs_browser
def test_pdf_keeps_the_viewer_state_and_options(app: FastAPI) -> None:
    """PDF 帶著下載的人畫面上的狀態（篩選）；紙張、方向與縮放照對話框選的；多個 view 接成一份。"""
    dave = login(app, "dave")

    def pdf(**body: Any) -> list[tuple[tuple[float, float], str]]:
        response = dave.post("/api/workbooks/secure/pdf", json=body)
        assert response.status_code == 200, response.text
        return pdf_pages(response.content)

    ((_, original),) = pdf(views=[BOARD])
    furniture = {
        "sheetFilters": {SHEET: {"f_category": {"mode": "include", "values": ["Furniture"]}}}
    }
    ((size, filtered),) = pdf(
        views=[BOARD], state=furniture, paper="Letter", orientation="landscape"
    )
    assert size == pytest.approx((792, 612), abs=2)
    # West 的 Furniture 銷售額是 252,613；原本的檢視（存檔時的篩選）沒有這個數字
    assert "252,613" in filtered and "252,613" not in original
    # 多個 view：依序各自成頁，接成一份；檔名是報表的名稱。工作表單獨印（標題在各自的頁上）
    response = dave.post(
        "/api/workbooks/secure/pdf",
        json={"views": [SHEET, "ws_sub_category_profit", BOARD], "state": furniture},
    )
    assert response.status_code == 200, response.text
    assert "superstore_demo.pdf" in response.headers["content-disposition"]
    pages = pdf_pages(response.content)
    assert len(pages) == 3
    assert "Sales by Region" in pages[0][1] and "252,613" in pages[0][1]
    assert "Sub-Category Profit" in pages[1][1] and "Sales by Region" not in pages[1][1]
    assert "銷售總覽" in pages[2][1]
    # 縮放的比例：400% 的工作表一頁放不下，分成好幾頁
    assert len(pdf(views=[SHEET], scaling="percent", percent=400)) > 1
    assert len(pdf(views=[SHEET], scaling="width")) == 1


def test_pdf_checks_permissions_and_input(app: FastAPI) -> None:
    """沒有「下載圖片／PDF」的人、看不到的 view、不正確的內容：在啟動 Chromium 之前就拒絕。"""
    carol, alice = login(app, "carol"), login(app, "alice")
    assert carol.get("/api/workbooks/secure/access").json()["export_pdf"] is False
    denied = carol.post("/api/workbooks/secure/pdf", json={"views": [BOARD]})
    assert denied.status_code == 403 and "沒有下載圖片／PDF 的權限" in denied.json()["detail"]
    assert alice.post("/api/workbooks/nope/pdf", json={"views": [BOARD]}).status_code == 404
    missing = alice.post("/api/workbooks/secure/pdf", json={"views": [BOARD, "nope"]})
    assert missing.status_code == 404 and "找不到 view「nope」" in missing.json()["detail"]
    for bad in (
        {"views": []},
        {"views": [BOARD, BOARD]},
        {"views": [BOARD], "paper": "B5"},
        {"views": [BOARD], "scaling": "percent", "percent": 5},
        {"views": [BOARD], "formula": "1"},
    ):
        assert alice.post("/api/workbooks/secure/pdf", json=bad).status_code == 422, bad
    big = {"sheetFilters": {SHEET: {"f_category": {"values": ["x" * 600_000]}}}}
    assert (
        alice.post("/api/workbooks/secure/pdf", json={"views": [BOARD], "state": big}).status_code
        == 413
    )
    assert (
        TestClient(app).post("/api/workbooks/secure/pdf", json={"views": [BOARD]}).status_code
        == 401
    )


def test_page_setup_of_each_scaling() -> None:
    assert page_setup("auto", 100, "/w/r/d/db1") == {"scaling": "page"}
    assert page_setup("auto", 100, "/w/r/story/st1") == {"scaling": "page"}
    assert page_setup("auto", 100, "/w/r/s/ws1") == {"scaling": "auto"}
    assert page_setup("width", 100, "/w/r/s/ws1") == {"scaling": "fit", "across": 1, "down": 50}
    assert page_setup("height", 100, "/w/r/d/db1") == {"scaling": "fit", "across": 50, "down": 1}
    assert page_setup("percent", 75, "/w/r/d/db1") == {"scaling": "percent", "percent": 75}


def test_session_of_the_signed_in_user() -> None:
    """內部服務以登入者的身分開啟檢視器：同名的使用者在多個網域時帶網域；不在目錄裡的人帶群組與名稱。"""
    directory = Directory(
        users=[
            DirectoryUser(name="amy", domain="CORP"),
            DirectoryUser(name="amy", domain="LAB"),
            DirectoryUser(name="bob", domain="CORP"),
        ]
    )
    known = Authenticator(AuthSettings(mode="proxy", directory=directory))
    amy = Identity(username="amy", domain="LAB", groups=("All Users",))
    assert session_user(known, amy).login == "LAB\\amy"
    assert session_user(known, Identity(username="bob", domain="CORP")).login == "bob"
    loose = Authenticator(AuthSettings(mode="proxy", require_directory=False))
    guest = Identity(username="guest", full_name="Guest", domain="CORP", groups=("Sales", "Ops"))
    assert session_user(loose, guest) == SessionUser(
        login="guest", groups=["Sales", "Ops"], name="Guest"
    )


class FakeRenderer:
    def __init__(self, work: Callable[[], bytes | None]) -> None:
        self.work = work
        self.calls: list[dict[str, Any]] = []
        self.closed = False

    def render(self, user: Any, views: list[tuple[str, str]], **options: Any) -> list[Any]:
        self.calls.append({"user": user, "views": views, **options})
        pdf = self.work()
        return [type("Rendered", (), {"pdf": pdf})() for _ in views]

    def close(self) -> None:
        self.closed = True


def test_printer_starts_lazily_and_reports_failures() -> None:
    made: list[FakeRenderer] = []

    def make(work: Callable[[], bytes | None]) -> Callable[[], FakeRenderer]:
        def create() -> FakeRenderer:
            made.append(FakeRenderer(work))
            return made[-1]

        return create

    body = PdfBody(views=["a"], orientation="landscape", scaling="percent", percent=50)
    printer = ViewPrinter(make(lambda: b"%PDF-1"))
    assert made == []
    user = SessionUser(login="amy")
    assert printer.print(user, [("A", "/w/r/s/a")], body) == b"%PDF-1"
    assert printer.print(None, [("A", "/w/r/s/a")], body) == b"%PDF-1"
    # Renderer 只建立一次；選項照對話框的
    (renderer,) = made
    first = renderer.calls[0]
    assert (first["user"], first["png"], first["pdf"]) == (user, False, True)
    assert (first["paper"], first["landscape"], first["state"]) == ("A4", True, None)
    assert first["setup"]("/w/r/s/a") == {"scaling": "percent", "percent": 50}
    printer.close()
    assert renderer.closed

    def view_problem() -> bytes:
        raise SubscriptionError("無法開啟 view「A」：查詢失敗")

    def browser_problem() -> bytes:
        raise RuntimeError("Executable doesn't exist")

    for work, status, text in (
        (view_problem, 422, "無法開啟 view「A」"),
        (browser_problem, 503, "無法產生 PDF：RuntimeError"),
        (lambda: None, 500, "沒有產生 PDF"),
    ):
        with pytest.raises(PdfError, match=text) as caught:
            ViewPrinter(make(work)).print(None, [("A", "/w/r/s/a")], body)
        assert caught.value.status == status

    # 同時產生的數量有上限：滿了的時候等候，等太久回應 503
    started, release = threading.Event(), threading.Event()

    def slow() -> bytes:
        started.set()
        release.wait(10)
        return b"%PDF-slow"

    busy = ViewPrinter(make(slow), concurrent=1)
    busy.wait_seconds = 0.05
    worker = threading.Thread(target=lambda: busy.print(None, [("A", "/w/r/s/a")], body))
    worker.start()
    assert started.wait(5)
    with pytest.raises(PdfError, match="正在產生其他的 PDF") as caught:
        busy.print(None, [("A", "/w/r/s/a")], body)
    assert caught.value.status == 503
    release.set()
    worker.join(5)


def test_only_servers_can_print() -> None:
    """桌面版的本機引擎與產生檔案用的內部服務不提供下載 PDF。"""
    assert can_print("desktop") is False and can_print("internal") is False
    assert can_print("oidc") is can_print("none")
