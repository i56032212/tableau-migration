"""網址參數的篩選與分享連結（端到端）：?欄位=值 開啟時就篩選（與 Tableau 的網址參數相同），「還原」回到它；
「分享」的連結帶著目前的檢視狀態，另一位使用者開啟時看到相同的檢視。

需要建置好的檢視器（web/dist）與 Playwright 的 Chromium；缺少時略過。
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pytest
from test_viewer_tools import BOARD, DEMO, DIRECTORY, PERMISSIONS

from tmig.access.directory import Directory
from tmig.access.permissions import Permissions
from tmig_service.auth import AuthSettings
from tmig_service.background import running_server
from tmig_service.store import ReportStore

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "web" / "dist"
LOADED = "document.querySelectorAll('.worksheet[data-loading=\"false\"]').length === 4"
SALES = "ws_sales_by_region"


def chromium() -> bool:
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not (DIST / "index.html").is_file() or not chromium(),
    reason="需要建置好的檢視器（web/dist）與 Playwright 的 Chromium",
)


def demo_fixtures(tmp_path: Path) -> Path:
    fixtures = tmp_path / "fixtures"
    target = fixtures / "superstore_demo"
    target.mkdir(parents=True)
    for name in ("golden.ir.json", "cases.yaml"):
        shutil.copy(DEMO / name, target / name)
    shutil.copytree(DEMO / "data", target / "data")
    return fixtures


def row_count(page: Any, sheet: str) -> Any:
    """工作表標題列上的「N 列」。"""
    return page.locator(f'.worksheet[data-worksheet="{sheet}"] span').filter(
        has_text=re.compile(r"^\d+ 列$")
    )


def test_url_parameters_filter_the_view(tmp_path: Path) -> None:
    """沒有登入、沒有報表庫的伺服器（tmig serve 的預設）：網址參數照樣篩選；分享的連結是這一頁的網址。"""
    from playwright.sync_api import expect, sync_playwright

    with running_server(demo_fixtures(tmp_path), DIST) as url, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        board = f"{url}/w/superstore_demo/d/{BOARD}"
        page.goto(board)
        page.wait_for_function(LOADED)
        expect(row_count(page, SALES)).to_have_text("6 列")
        expect(page.locator(".url-note")).to_have_count(0)

        # ?Region=West：每張工作表都只看 West；Tableau 的選項（:embed）不是篩選；認不得的參數略過並說明
        page.goto(f"{board}?Region=West&:embed=y&nope=1")
        page.wait_for_function(LOADED)
        expect(row_count(page, SALES)).to_have_text("2 列")
        expect(row_count(page, "ws_monthly_profit")).to_have_text("10 列")
        note = page.locator(".url-note")
        expect(note).to_contain_text("網址參數沒有套用：「nope」")
        expect(note).not_to_contain_text("embed")

        # 再改篩選之後「還原」：回到網址參數指定的檢視，不是沒有篩選的檢視
        category = page.locator("fieldset.control", has_text="Category")
        before = category.locator("button.dropdown").text_content() or ""
        category.locator("button.dropdown").click()
        category.get_by_label("Office Supplies").click()
        page.keyboard.press("Escape")
        expect(category.locator("button.dropdown")).not_to_have_text(before)
        expect(row_count(page, SALES)).to_have_text("3 列")

        # 這台伺服器記不了狀態：連結是這一頁的網址（帶著網址上的篩選），並說明不含改過的部分
        page.get_by_role("button", name="分享").click()
        dialog = page.get_by_role("dialog", name="分享")
        expect(dialog.get_by_label("連結")).to_have_value(re.compile(r"\?Region=West&"))
        expect(dialog.get_by_label("連結")).not_to_have_value(re.compile("share"))
        expect(dialog.locator(".hint")).to_contain_text("記不了檢視的狀態")
        dialog.get_by_role("button", name="關閉").last.click()

        page.get_by_role("button", name="還原").click()
        expect(category.locator("button.dropdown")).to_have_text(before)
        expect(row_count(page, SALES)).to_have_text("2 列")
        page.get_by_role("button", name="分享").click()
        expect(dialog.locator(".hint")).to_contain_text("沒有改過")
        dialog.get_by_role("button", name="關閉").last.click()

        # 多個值、日期的部分與參數
        page.goto(f"{board}?Region=West,East&YEAR(Order Date)=2024")
        page.wait_for_function(LOADED)
        expect(row_count(page, SALES)).to_have_text("4 列")
        expect(page.locator(".url-note")).to_have_count(0)
        browser.close()


def test_tableau_links_open_the_view(tmp_path: Path) -> None:
    """移轉之前的 Tableau 連結（/views/<workbook>/<view>、/#/views/…、/t/<站台>/views/…）換到對應的 view，
    查詢字串照搬（網址參數的篩選照樣套用）；找不到時說明。"""
    from playwright.sync_api import expect, sync_playwright

    one = "document.querySelectorAll('.worksheet[data-loading=\"false\"]').length === 1"
    with running_server(demo_fixtures(tmp_path), DIST) as url, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})

        # /views/<workbook>/<view>?欄位=值
        page.goto(f"{url}/views/superstore_demo/SalesbyRegion?Region=West")
        page.wait_for_url(f"{url}/w/superstore_demo/s/ws_sales_by_region?Region=West")
        page.wait_for_function(one)
        expect(row_count(page, SALES)).to_have_text("2 列")

        # Tableau Server 網址列上的寫法：/#/site/<站台>/views/…；:iid 這類選項不是篩選
        page.goto(f"{url}/#/site/acme/views/superstore_demo/MonthlyProfit?:iid=1&Region=West")
        page.wait_for_url(
            re.compile(r"/w/superstore_demo/s/ws_monthly_profit\?:iid=1&Region=West$")
        )
        page.wait_for_function(one)
        expect(row_count(page, "ws_monthly_profit")).to_have_text("10 列")
        expect(page.locator(".url-note")).to_have_count(0)
        # 轉址不留紀錄：按「上一頁」不會又轉回來
        page.go_back()
        page.wait_for_url(re.compile(r"/w/superstore_demo/s/ws_sales_by_region\?Region=West$"))

        # /t/<站台>/views/<workbook>：只有 workbook 時開啟報表
        page.goto(f"{url}/t/acme/views/superstore_demo")
        page.wait_for_url(re.compile(r"/w/superstore_demo"))
        page.wait_for_function(LOADED)

        # 找得到報表、找不到 view：說明並給報表的連結，不自己換到別的 view
        page.goto(f"{url}/views/superstore_demo/OldSheet?Region=West")
        expect(page.get_by_role("heading", name="找不到這個 view")).to_be_visible()
        expect(page.locator("main")).to_contain_text("/views/superstore_demo/OldSheet")
        page.get_by_role("link", name="開啟報表「superstore_demo」").click()
        page.wait_for_url(f"{url}/w/superstore_demo?Region=West")
        page.wait_for_function(LOADED)
        expect(row_count(page, SALES)).to_have_text("2 列")

        # 找不到報表
        page.goto(f"{url}/views/NoSuchWorkbook/Sheet1")
        expect(page.get_by_role("heading", name="找不到這個連結對應的報表")).to_be_visible()
        expect(page.locator("main")).to_contain_text("找不到 Tableau 的 workbook「NoSuchWorkbook」")
        page.get_by_role("link", name="回到報表清單").click()
        page.wait_for_url(f"{url}/explore")
        browser.close()


def test_share_link_carries_the_view_state(tmp_path: Path) -> None:
    """有報表庫與登入者：改過的檢視的連結帶著狀態的代號；另一位使用者開啟時看到相同的檢視。"""
    from playwright.sync_api import expect, sync_playwright

    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(DIRECTORY),
        permissions=Permissions.model_validate(PERMISSIONS),
    )
    store = ReportStore(tmp_path / "store")
    with (
        running_server(demo_fixtures(tmp_path), DIST, auth=settings, store=store) as url,
        sync_playwright() as p,
    ):
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1400, "height": 1000})
        context.grant_permissions(["clipboard-read", "clipboard-write"], origin=url)
        page = context.new_page()
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option("select[aria-label='切換使用者']", "carol")
        board = f"{url}/w/superstore_demo/d/{BOARD}"
        page.goto(board)
        page.wait_for_function(LOADED)
        category = page.locator("fieldset.control", has_text="Category")
        before = category.locator("button.dropdown").text_content() or ""
        category.locator("button.dropdown").click()
        category.get_by_label("Office Supplies").click()
        page.keyboard.press("Escape")
        expect(category.locator("button.dropdown")).not_to_have_text(before)
        changed = category.locator("button.dropdown").text_content() or ""
        page.wait_for_function(LOADED)
        rows = row_count(page, SALES).text_content()
        assert rows != "6 列"

        # 分享：連結帶著 :share，複製到剪貼簿
        page.get_by_role("button", name="分享").click()
        dialog = page.get_by_role("dialog", name="分享")
        link_box = dialog.get_by_label("連結")
        expect(link_box).to_have_value(re.compile(r"\?:share=sh[\w-]+$"))
        expect(dialog.locator(".hint")).to_contain_text("帶著目前的篩選、參數與選取")
        link = link_box.input_value()
        assert link.startswith(f"{board}?")
        dialog.get_by_role("button", name="複製連結").click()
        expect(dialog.locator(".success")).to_have_text("已複製連結")
        assert page.evaluate("navigator.clipboard.readText()") == link
        dialog.get_by_role("button", name="關閉").last.click()

        # 把改過的檢視存成我的預設檢視：之後帶網址參數開啟時，開啟的是網址指定的檢視，不換成預設檢視
        page.get_by_role("button", name="自訂檢視").click()
        page.get_by_role("button", name="儲存目前的檢視…").click()
        page.get_by_label("自訂檢視的名稱").fill("不含辦公用品")
        page.get_by_label("設為我的預設檢視").check()
        page.get_by_role("dialog", name="儲存自訂檢視").get_by_role("button", name="儲存").click()
        expect(page.locator("tr[data-custom-view]")).to_contain_text("不含辦公用品")
        page.keyboard.press("Escape")
        page.goto(board)
        page.wait_for_function(LOADED)
        expect(page.locator(".custom-view-name")).to_have_text("自訂檢視：不含辦公用品")
        page.goto(f"{board}?Region=West")
        page.wait_for_function(LOADED)
        expect(row_count(page, SALES)).to_have_text("2 列")
        expect(category.locator("button.dropdown")).to_have_text(before)
        expect(page.locator(".custom-view-name")).to_have_count(0)

        # bob 開啟連結：相同的檢視（以他自己的身分查詢）；「還原」回到原始的檢視
        other = browser.new_context(viewport={"width": 1400, "height": 1000})
        visitor = other.new_page()
        visitor.goto(f"{url}/")
        with visitor.expect_navigation():
            visitor.select_option("select[aria-label='切換使用者']", "bob")
        visitor.goto(link)
        visitor.wait_for_function(LOADED)
        theirs = visitor.locator("fieldset.control", has_text="Category")
        expect(theirs.locator("button.dropdown")).to_have_text(changed)
        expect(row_count(visitor, SALES)).to_have_text(rows or "")
        expect(visitor.locator(".url-note")).to_have_count(0)
        visitor.get_by_role("button", name="還原").click()
        expect(theirs.locator("button.dropdown")).to_have_text(before)
        expect(row_count(visitor, SALES)).to_have_text("6 列")
        # 還原之後的檢視沒有改過：連結不帶 :share
        visitor.get_by_role("button", name="分享").click()
        shared = visitor.get_by_role("dialog", name="分享")
        expect(shared.get_by_label("連結")).to_have_value(board)
        shared.get_by_role("button", name="關閉").last.click()

        # 找不到的代號：顯示原始的檢視並說明
        visitor.goto(f"{board}?:share=shnope")
        visitor.wait_for_function(LOADED)
        expect(visitor.locator(".url-note")).to_contain_text("找不到分享連結帶的檢視狀態")
        expect(row_count(visitor, SALES)).to_have_text("6 列")

        # 報表改版之後已經不在的參數：拿掉，其餘照樣套用（查詢服務不接受不存在的參數，否則每張工作表都失敗）
        stale = visitor.request.post(
            f"{url}/api/workbooks/superstore_demo/views/{BOARD}/shares",
            data={
                "state": {
                    "sheetFilters": {},
                    "parameters": {"p_gone": 1, "p_parameter_1": 2},
                    "actions": {},
                    "selections": {},
                }
            },
        )
        assert stale.status == 201
        visitor.goto(f"{board}?:share={stale.json()['id']}")
        visitor.wait_for_function(LOADED)
        for sheet in ("ws_monthly_profit", "ws_region_share_by_year", "ws_sub_category_profit"):
            expect(row_count(visitor, sheet)).to_be_visible()
        top2 = visitor.request.post(
            f"{url}/api/workbooks/superstore_demo/worksheets/{SALES}/render",
            data={"parameters": {"p_parameter_1": 2}},
        ).json()["rows"]
        assert top2 != 6
        expect(row_count(visitor, SALES)).to_have_text(f"{top2} 列")
        browser.close()
