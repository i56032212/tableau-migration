"""伺服器上的 Published Data Source（端到端）：在探索發布 .tdsx，資料源列在探索的清單（所有資料源、Project 的
頁面與搜尋），擁有者、Project 的負責人與站台管理員用每一列的「…」與勾選之後的「動作」管理；資料源頁列出用到它的
報表、欄位與版本；排程管理可以為資料源新增萃取更新。

需要建置好的檢視器（web/dist）與 Playwright 的 Chromium；缺少時略過。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from test_published_datasources import (  # noqa: F401
    DIRECTORY,
    MANAGE_DIRECTORY,
    MANAGE_PERMISSIONS,
    PERMISSIONS,
    fixtures,
    tdsx,
)

from tmig.access.directory import Directory
from tmig.access.permissions import Permissions
from tmig_service.auth import AuthSettings
from tmig_service.background import running_server
from tmig_service.datasources import DatasourceStore
from tmig_service.store import ReportStore

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "web" / "dist"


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


def test_publish_and_manage_datasource(fixtures: Path, tdsx: Path, tmp_path: Path) -> None:  # noqa: F811
    from playwright.sync_api import expect, sync_playwright

    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(DIRECTORY),
        permissions=Permissions.model_validate(PERMISSIONS),
    )
    store = ReportStore(tmp_path / "store")
    with running_server(fixtures, DIST, auth=settings, store=store) as url, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option("select[aria-label='切換使用者']", "amy")

        # 探索：清單上面的「新增」發布資料源（之前的 /admin 換到探索）
        page.goto(f"{url}/admin")
        page.wait_for_url(f"{url}/explore")
        page.get_by_role("button", name="新增", exact=True).click()
        page.get_by_role("menuitem", name="發布資料源…").click()
        dialog = page.get_by_role("dialog", name="發布資料源")
        dialog.get_by_label("資料源檔案").set_input_files(str(tdsx))
        expect(dialog.get_by_label("資料源名稱")).to_have_value("OrdersPDS")
        dialog.get_by_label("資料源名稱").fill("訂單")
        dialog.get_by_role("button", name="發布").click()
        expect(page.locator(".success")).to_contain_text("已發布資料源「訂單」第 1 版")
        (record,) = DatasourceStore(tmp_path / "store").records()
        assert (record.name, record.project, record.owner) == ("訂單", "default", "amy")

        # 探索的「所有資料源」（之前的 /datasources 換到這裡）
        page.get_by_label("內容類型").select_option(label="所有資料源（1）")
        page.wait_for_url(f"{url}/explore?type=datasources")
        page.goto(f"{url}/datasources")
        page.wait_for_url(f"{url}/explore?type=datasources")
        listed = page.locator(f"tr[data-datasource='{record.id}']")
        expect(listed).to_contain_text("訂單")
        expect(page.locator(".explore-table thead th")).to_contain_text(["連線", "萃取更新"])
        expect(listed).to_contain_text("萃取（oracle）")
        expect(listed).to_contain_text("用於 1 份報表")

        # 每一列名稱後面的「…」選單（只有一個 Project，沒有地方可以移）。權限：Analysts 套用「探索」範本
        listed.get_by_role("button", name="「訂單」的動作").click()
        expect(page.get_by_role("menuitem")).to_have_text(
            ["下載", "重新命名…", "權限…", "變更擁有者…", "刪除…"]
        )
        page.get_by_role("menuitem", name="權限…").click()
        dialog = page.get_by_role("dialog", name="資料源「訂單」的權限")
        dialog.get_by_label("新增對象").select_option(label="群組：Analysts")
        dialog.get_by_label("Analysts 範本").select_option("探索")
        dialog.get_by_role("button", name="儲存").click()
        expect(page.locator(".success")).to_have_text("已更新權限")
        updated = DatasourceStore(tmp_path / "store").get(record.id)
        assert updated is not None
        analysts = next(r for r in updated.rules if r.grantee.name == "Analysts")
        assert analysts.capabilities == {"Read": "Allow", "Connect": "Allow", "ExportXml": "Allow"}

        # 資料源頁：用到它的報表、欄位、版本；瀏覽器分頁的標題是資料源的名稱
        listed.get_by_role("link", name="訂單").click()
        page.wait_for_url(f"{url}/datasources/{record.id}")
        expect(page.get_by_role("heading", level=1)).to_have_text("訂單")
        expect(page).to_have_title(re.compile("^訂單"))
        expect(page.get_by_role("navigation", name="導覽路徑")).to_have_text("探索/預設/訂單")
        expect(page.locator(".content-meta")).to_contain_text("擁有者amy")
        expect(page.locator(".content-meta")).to_contain_text("連線萃取（oracle）")
        tabs = page.get_by_role("navigation", name="資料源的內容")
        expect(tabs.get_by_role("button")).to_have_text(
            [re.compile("^用到的報表1$"), re.compile(r"^欄位\d+$"), re.compile("^版本1$")]
        )
        expect(page.get_by_role("region", name="用到的報表").get_by_role("link")).to_have_text(
            ["report"]
        )
        tabs.get_by_role("button", name="欄位").click()
        expect(page.get_by_role("region", name="欄位")).to_contain_text("Profit Ratio")
        tabs.get_by_role("button", name="版本").click()
        expect(page.get_by_role("region", name="版本").locator("tbody tr")).to_have_text(
            [re.compile("^第 1 版.*amy.*下載$")]
        )

        # 排程管理：為資料源新增萃取更新（更新伺服器上的那一份）
        page.goto(f"{url}/admin/settings")
        page.get_by_label("排程的時區").fill("Asia/Taipei")
        page.get_by_role("button", name="儲存").click()
        expect(page.locator(".success")).to_have_text("已設定時區")
        nav = page.get_by_role("navigation", name="站台導覽")
        nav.get_by_role("link", name="排程").click()
        page.get_by_role("button", name="新增排程").click()
        page.get_by_role("dialog").get_by_label("名稱").fill("每天")
        page.get_by_role("dialog").get_by_role("button", name="儲存").click()
        nav.get_by_role("link", name="工作", exact=True).click()
        page.get_by_role("button", name="新增萃取更新").click()
        page.get_by_role("dialog").get_by_label("報表").select_option(label="資料源：訂單")
        page.get_by_role("dialog").get_by_role("button", name="新增").click()
        expect(page.locator("tr[data-task]")).to_have_text(re.compile("^資料源：訂單…每天"))
        browser.close()


def test_owner_and_leader_manage_datasources_on_explore(
    fixtures: Path,  # noqa: F811
    tdsx: Path,  # noqa: F811
    tmp_path: Path,
) -> None:
    """資料源的擁有者（不是站台管理員）在探索管理自己的資料源：改名、移到能發布的 Project、換擁有者（只列能發布的
    人）、勾選之後的「動作」；Project 鎖定權限時擁有者沒有「權限…」，Project 的負責人有；看得到但管不了的人沒有
    勾選與「…」。資料源也列在 Project 的頁面與搜尋結果；在資料源頁刪除後回到清單。"""
    from playwright.sync_api import expect, sync_playwright

    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(MANAGE_DIRECTORY),
        permissions=Permissions.model_validate(MANAGE_PERMISSIONS),
    )
    store = ReportStore(tmp_path / "store")
    sources = DatasourceStore(tmp_path / "store")
    with running_server(fixtures, DIST, auth=settings, store=store) as url, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        api = page.request

        def sign_in(user: str) -> None:
            assert api.post(f"{url}/auth/dev", data={"username": user}).ok

        items = page.get_by_role("menuitem")
        status = page.locator(".manage-messages").get_by_role("status")
        table = page.locator(".explore-table")

        # carol（Creator）發布到「預設」：她是擁有者
        sign_in("carol")
        page.goto(f"{url}/explore?type=datasources")
        expect(page.locator(".explore")).to_contain_text("還沒有發布到伺服器的資料源。")
        page.get_by_role("button", name="新增", exact=True).click()
        items.filter(has_text="發布資料源…").click()
        dialog = page.get_by_role("dialog", name="發布資料源")
        dialog.get_by_label("資料源檔案").set_input_files(str(tdsx))
        dialog.get_by_label("資料源名稱").fill("Orders")
        expect(dialog.get_by_label("Project").locator("option")).to_have_text(
            ["Locked", "Sales", "預設"]
        )
        dialog.get_by_label("Project").select_option(label="預設")
        dialog.get_by_role("button", name="發布").click()
        expect(status).to_have_text("已發布資料源「Orders」第 1 版")
        (record,) = sources.records()
        assert (record.project, record.owner) == ("default", "carol")
        row = table.locator(f"tr[data-datasource='{record.id}']")
        expect(page.get_by_label("內容類型")).to_have_value("datasources")
        expect(page.get_by_label("內容類型").locator("option:checked")).to_have_text(
            "所有資料源（1）"
        )

        # 每一列的「…」：擁有者全部可以做。重新命名
        expect(row.get_by_role("checkbox")).to_have_count(1)
        row.get_by_role("button", name="「Orders」的動作").click()
        expect(items).to_have_text(["下載", "重新命名…", "移動…", "權限…", "變更擁有者…", "刪除…"])
        items.filter(has_text="重新命名…").click()
        renaming = page.get_by_role("dialog", name="重新命名")
        renaming.get_by_label("資料源的名稱").fill("訂單")
        renaming.get_by_role("button", name="確定").click()
        expect(status).to_have_text("已重新命名")
        expect(row.get_by_role("link", name="訂單")).to_be_visible()

        # Project 的頁面：資料源與報表列在同一張清單（只有資料源的清單才有連線與萃取更新兩欄）
        expect(table.locator("thead th")).to_contain_text(["連線", "萃取更新"])
        row.get_by_role("link", name="預設").click()
        page.wait_for_url(f"{url}/explore?project=default")
        expect(table.locator("tbody tr")).to_have_text(
            [re.compile("report報表1 個檢視$"), re.compile("^訂單…資料源用於 1 份報表carol")]
        )
        expect(table.locator("thead th").filter(has_text="連線")).to_have_count(0)

        # 移動：只列出能發布的 Project
        row.get_by_role("button", name="「訂單」的動作").click()
        items.filter(has_text="移動…").click()
        move = page.get_by_role("dialog", name="移動「訂單」")
        expect(move).to_contain_text("目前在「預設」。只列出你可以移去的 Project。")
        expect(move.get_by_label("移到 Project").locator("option")).to_have_text(
            ["Locked", "Sales"]
        )
        move.get_by_label("移到 Project").select_option(label="Sales")
        move.get_by_role("button", name="移動").click()
        expect(status).to_have_text("已移動")
        expect(row).to_have_count(0)
        page.goto(f"{url}/explore?type=datasources")
        expect(row.get_by_role("link", name="Sales")).to_be_visible()

        # 變更擁有者：只列出站台角色能發布的人（沒有 Viewer 的 bob、Explorer 的 erin）
        row.get_by_role("button", name="「訂單」的動作").click()
        items.filter(has_text="變更擁有者…").click()
        owner = page.get_by_role("dialog", name="變更「訂單」的擁有者")
        expect(owner).to_contain_text("只列出可以擁有資料源的使用者（站台角色能發布）。")
        expect(owner.get_by_label("新的擁有者").locator("option")).to_have_text(["amy", "dan"])
        owner.get_by_role("button", name="取消").click()

        # 勾選之後的「動作」：移到鎖定權限的 Project；擁有者在那裡不能改自己內容的權限
        row.get_by_role("checkbox", name="選取 訂單").check()
        page.get_by_role("button", name="動作", exact=True).click()
        expect(items).to_have_text(["移動…", "權限…", "變更擁有者…", "刪除…"])
        items.filter(has_text="移動…").click()
        move = page.get_by_role("dialog", name="移動「訂單」")
        move.get_by_label("移到 Project").select_option(label="Locked")
        move.get_by_role("button", name="移動").click()
        expect(status).to_have_text("已移動")
        expect(row.get_by_role("link", name="Locked")).to_be_visible()
        page.goto(f"{url}/explore?q=訂單")
        expect(page.locator(".search-summary")).to_contain_text("搜尋「訂單」：1 筆")
        row.get_by_role("button", name="「訂單」的動作").click()
        expect(items).to_have_text(["下載", "重新命名…", "移動…", "變更擁有者…", "刪除…"])
        page.keyboard.press("Escape")

        # 看得到但管不了的人（Viewer）：沒有勾選、沒有「…」
        sign_in("bob")
        page.goto(f"{url}/explore?type=datasources")
        expect(row.get_by_role("link", name="訂單")).to_be_visible()
        expect(table.get_by_role("checkbox")).to_have_count(0)
        expect(table.get_by_role("button", name="的動作")).to_have_count(0)

        # Project 的負責人（dan 是 Locked 的擁有者）：鎖定的 Project 裡權限由他設定
        sign_in("dan")
        page.goto(f"{url}/explore?project=locked")
        row.get_by_role("button", name="「訂單」的動作").click()
        expect(items).to_have_text(["下載", "重新命名…", "移動…", "權限…", "變更擁有者…", "刪除…"])
        items.filter(has_text="權限…").click()
        rules = page.get_by_role("dialog", name="資料源「訂單」的權限")
        rules.get_by_label("新增對象").select_option(label="群組：Analysts")
        rules.get_by_label("Analysts 範本").select_option("探索")
        rules.get_by_role("button", name="儲存").click()
        expect(status).to_have_text("已更新權限")
        updated = sources.get(record.id)
        assert updated is not None and updated.project == "locked"
        assert [r.grantee.name for r in updated.rules] == ["All Users", "Analysts"]

        # 資料源頁標題旁邊的「…」：刪除後回到資料源的清單
        row.get_by_role("link", name="訂單").click()
        page.wait_for_url(f"{url}/datasources/{record.id}")
        expect(page.get_by_role("navigation", name="導覽路徑")).to_have_text("探索/Locked/訂單")
        page.locator(".report-title").get_by_role("button", name="「訂單」的動作").click()
        expect(items).to_have_text(["下載", "重新命名…", "移動…", "權限…", "變更擁有者…", "刪除…"])
        items.filter(has_text="刪除…").click()
        removing = page.get_by_role("dialog", name="刪除資料源")
        expect(removing).to_contain_text("刪除資料源「訂單」與它的每一版？")
        removing.get_by_role("button", name="刪除", exact=True).click()
        page.wait_for_url(f"{url}/explore?type=datasources")
        expect(page.locator(".explore")).to_contain_text("還沒有發布到伺服器的資料源。")
        assert sources.records() == []
        browser.close()
