"""站台管理的端到端：管理員在探索的清單上新增 Project、設定權限，在站台管理新增使用者與群組、看修改紀錄；
不是管理員的人看不到站台管理。

需要建置好的檢視器（web/dist）與 Playwright 的 Chromium；缺少時略過。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from test_home import BOARD, demo_package
from test_site_admin import DIRECTORY, PERMISSIONS

from tmig.access.directory import Directory
from tmig.access.permissions import Permissions
from tmig_service.auth import AuthSettings
from tmig_service.background import running_server
from tmig_service.site import SiteStore
from tmig_service.store import ReportStore

if TYPE_CHECKING:
    from playwright.sync_api import Locator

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


def set_capability(cell: Locator, mode: str) -> None:
    """權限的格子點一下換一個狀態（未指定 → 允許 → 拒絕 → 未指定）：點到要的狀態為止。"""
    for _ in range(3):
        if cell.get_attribute("data-mode") == mode:
            return
        cell.click()
    assert cell.get_attribute("data-mode") == mode


def test_admin_page(tmp_path: Path) -> None:
    from playwright.sync_api import expect, sync_playwright

    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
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
        # 站台管理員：導覽列的分隔線下面有管理的區域。內容（Project、報表）在探索的清單上管理，
        # 之前的「內容與權限」頁面（/admin、/admin/content）換到探索
        nav = page.get_by_role("navigation", name="站台導覽")
        expect(nav.get_by_role("link", name="使用者")).to_be_visible()
        expect(nav.get_by_role("link", name="內容與權限")).to_have_count(0)
        page.goto(f"{url}/admin/content")
        page.wait_for_url(f"{url}/explore")
        # 管理員看得到每一個 Project（裡面還沒有報表的也是）
        names = page.locator(".explore-table tbody .name-cell a")
        expect(names).to_have_text(["預設", "Sales"])
        names.filter(has_text="Sales").click()
        page.wait_for_url(f"{url}/explore?project=p-sales")
        # Tableau 匯入、還沒發布到這裡的 workbook 列在它的 Project 裡：只能先設權限，不能勾選
        legacy = page.locator("tr[data-workbook='w-legacy']")
        expect(legacy).to_contain_text("舊報表")
        expect(legacy).to_contain_text("還沒發布")
        expect(legacy.get_by_role("link")).to_have_count(0)
        expect(legacy.get_by_role("checkbox")).to_have_count(0)
        legacy.get_by_role("button", name="「舊報表」的動作").click()
        expect(page.get_by_role("menuitem")).to_have_text(["權限…"])
        page.get_by_role("menuitem", name="權限…").click()
        dialog = page.get_by_role("dialog", name="「舊報表」的權限")
        expect(dialog.locator("tr[data-grantee='Sales']")).to_be_visible()
        dialog.get_by_role("button", name="取消").click()

        # 在 Sales 底下新增 Project（清單上面的「新增」）
        page.get_by_role("button", name="新增", exact=True).click()
        page.get_by_role("menuitem", name="Project…").click()
        dialog = page.get_by_role("dialog", name="在「Sales」中新增 Project")
        dialog.get_by_label("名稱").fill("華北")
        dialog.get_by_role("button", name="確定").click()
        expect(page.get_by_role("status")).to_have_text("已新增 Project「華北」")
        created = page.locator("tr[data-kind='project']", has_text="華北")
        expect(created).to_be_visible()
        north = created.get_attribute("data-project")
        assert north is not None

        # Project 的權限（每一列名稱後面的「…」選單）：Sales 群組可以發布
        created.get_by_role("button", name="「華北」的動作").click()
        expect(page.get_by_role("menuitem")).to_have_text(
            ["重新命名…", "移動…", "權限…", "變更擁有者…", "刪除…"]
        )
        page.get_by_role("menuitem", name="權限…").click()
        dialog = page.get_by_role("dialog")
        # 權限規則：最下面選一個群組就多一列；名稱前面是方形的標記，後面是「…」
        dialog.get_by_label("新增對象").first.select_option(label="群組：Sales")
        rule = dialog.locator("table.permissions").first.locator("tr[data-grantee='Sales']")
        expect(rule.locator(".tb-badge.square")).to_be_visible()
        assert rule.locator("td").nth(1).get_attribute("class") == "row-actions"
        dialog.get_by_label("Sales 範本").first.select_option("發布")
        # 每一項能力是一格：允許是綠色的勾、拒絕是紅色的叉、未指定是灰色；點一下換一個狀態
        view = dialog.get_by_label("Sales 檢視").first
        expect(view).to_have_attribute("data-mode", "Allow")
        expect(view).to_have_text("✓")
        leader = dialog.get_by_label("Sales Project Leader")
        expect(leader).to_have_attribute("data-mode", "")
        leader.click()
        expect(leader).to_have_attribute("data-mode", "Allow")
        leader.click()
        expect(leader).to_have_attribute("data-mode", "Deny")
        expect(leader).to_have_text("✕")
        leader.click()
        expect(leader).to_have_attribute("data-mode", "")
        set_capability(leader, "Deny")
        # 報表的預設權限在「報表」分頁：套用「探索」範本後拒絕下載完整資料，範本顯示為自訂
        kinds = dialog.get_by_role("navigation", name="內容的類型")
        expect(kinds.get_by_role("button", name="Project")).to_have_attribute(
            "aria-current", "page"
        )
        kinds.get_by_role("button", name="報表").click()
        defaults = dialog.locator("table.permissions")
        defaults.get_by_label("Sales 範本").select_option("探索")
        set_capability(defaults.get_by_label("Sales 下載完整資料"), "Deny")
        expect(defaults.get_by_label("Sales 範本")).to_have_value("自訂")
        dialog.get_by_role("button", name="儲存").click()
        expect(page.locator(".success")).to_have_text("已更新權限")
        project = next(p for p in SiteStore(tmp_path / "store").data().projects if p.id == north)
        assert [r.capabilities for r in project.rules if r.grantee.name == "Sales"] == [
            {"Read": "Allow", "Write": "Allow", "ProjectLeader": "Deny"}
        ]
        sales = next(r for r in project.workbook_defaults if r.grantee.name == "Sales")
        assert sales.capabilities == {
            "Read": "Allow",
            "Filter": "Allow",
            "ViewComments": "Allow",
            "AddComment": "Allow",
            "ExportImage": "Allow",
            "ExportData": "Allow",
            "ViewUnderlyingData": "Deny",
            "ShareView": "Allow",
            "ExportXml": "Allow",
        }

        # 使用者：新增 dave（Explorer）
        nav.get_by_role("link", name="使用者").click()
        expect(nav.get_by_role("link", name="使用者")).to_have_attribute("aria-current", "page")
        # 「新增使用者」是選單（Tableau 的 Add Users）：建立一位，或從檔案匯入
        page.get_by_role("button", name="新增使用者").click()
        expect(page.get_by_role("menuitem")).to_have_text(["建立新使用者", "從檔案匯入使用者"])
        page.get_by_role("menuitem", name="建立新使用者").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("使用者名稱").fill("dave")
        dialog.get_by_label("email").fill("dave@example.com")
        dialog.get_by_label("站台角色").select_option("Explorer")
        # 對話框的按鈕靠右：取消在左、主要的按鈕在最右邊
        cancel = dialog.get_by_role("button", name="取消").bounding_box()
        add = dialog.get_by_role("button", name="新增").bounding_box()
        frame = dialog.bounding_box()
        assert cancel is not None and add is not None and frame is not None
        assert cancel["x"] < add["x"]
        assert frame["x"] + frame["width"] - (add["x"] + add["width"]) < 40
        dialog.get_by_role("button", name="新增").click()
        expect(page.locator("tr[data-user='dave']")).to_contain_text("dave@example.com")
        # 標題旁邊是使用者的人數；點欄名排序，再點一次反過來
        expect(page.locator(".admin-count")).to_have_text("4")
        users = page.locator("tr[data-user]")
        assert users.evaluate_all("rows => rows.map(r => r.dataset.user)") == [
            "amy",
            "bob",
            "carol",
            "dave",
        ]
        page.get_by_role("button", name="顯示名稱").click()
        assert users.evaluate_all("rows => rows.map(r => r.dataset.user)") == [
            "dave",
            "carol",
            "bob",
            "amy",
        ]
        expect(page.get_by_role("columnheader", name="顯示名稱")).to_have_attribute(
            "aria-sort", "descending"
        )
        page.get_by_role("button", name="顯示名稱").click()
        # 「…」在名稱的後面一欄
        assert page.locator("tr[data-user='amy'] td").nth(2).get_attribute("class") == "row-actions"
        # 不能改自己的站台角色
        page.get_by_role("button", name="「amy」的動作").click()
        expect(page.get_by_role("menuitem", name="站台角色…")).to_be_disabled()
        expect(page.get_by_role("menuitem", name="移除…")).to_be_disabled()
        page.keyboard.press("Escape")
        expect(page.get_by_role("menu")).to_have_count(0)
        # 沒有選取時只有「全選」；選取之後才有「清除全部」、選取的數量與「動作」
        actions = page.get_by_role("button", name="動作", exact=True)
        expect(actions).to_have_count(0)
        expect(page.get_by_role("button", name="清除全部")).to_have_count(0)
        page.get_by_role("button", name="全選").click()
        expect(page.locator(".selection-count")).to_have_text("已選取 4 個項目")
        expect(page.locator("tr[data-user].selected")).to_have_count(4)
        page.get_by_role("button", name="清除全部").click()
        expect(page.locator(".selection-count")).to_have_text("")
        expect(actions).to_have_count(0)
        # 勾選多位，用「動作」一次改站台角色
        page.get_by_label("選取 dave").check()
        page.get_by_label("選取 bob").check()
        expect(page.locator(".selection-count")).to_have_text("已選取 2 個項目")
        actions.click()
        page.get_by_role("menuitem", name="站台角色…").click()
        dialog = page.get_by_role("dialog", name="2 位使用者的站台角色")
        dialog.get_by_label("站台角色").select_option("ExplorerCanPublish")
        dialog.get_by_role("button", name="變更站台角色").click()
        expect(page.locator(".success")).to_have_text("已更新站台角色")
        expect(page.locator("tr[data-user='dave'] td[data-role]")).to_have_attribute(
            "data-role", "ExplorerCanPublish"
        )
        roles = {u.name: u.site_role for u in SiteStore(tmp_path / "store").data().users}
        assert (roles["dave"], roles["bob"], roles["carol"]) == (
            "ExplorerCanPublish",
            "ExplorerCanPublish",
            "Creator",
        )
        # 群組成員資格：bob 在 Sales、dave 不在（不確定的狀態）；打勾後兩位都在
        actions.click()
        page.get_by_role("menuitem", name="群組成員資格…").click()
        dialog = page.get_by_role("dialog", name="2 位使用者的群組成員資格")
        sales_box = dialog.get_by_label("Sales", exact=True)
        assert sales_box.evaluate("el => el.indeterminate") is True
        sales_box.check()
        dialog.get_by_role("button", name="儲存").click()
        expect(page.locator(".success")).to_have_text("已更新群組成員資格")
        groups = {u.name: u.groups for u in SiteStore(tmp_path / "store").data().users}
        assert "Sales" in groups["dave"] and "Sales" in groups["bob"]
        # 右上的篩選按鈕打開右邊的篩選面板：搜尋與站台角色
        funnel = page.get_by_role("button", name="篩選", exact=True)
        expect(page.get_by_role("complementary", name="篩選")).to_have_count(0)
        funnel.click()
        panel = page.get_by_role("complementary", name="篩選")
        panel.get_by_label("依站台角色篩選").select_option("Creator")
        expect(page.locator("tr[data-user]")).to_have_count(1)
        panel.get_by_label("依站台角色篩選").select_option("")
        panel.get_by_label("搜尋使用者").fill("dav")
        expect(page.locator("tr[data-user]")).to_have_count(1)
        # 收起面板後篩選照樣作用，按鈕上有標記
        funnel.click()
        expect(panel).to_have_count(0)
        expect(page.locator("tr[data-user]")).to_have_count(1)
        expect(funnel).to_have_class(re.compile(r"\bactive\b"))
        funnel.click()
        panel.get_by_label("搜尋使用者").fill("")
        expect(page.locator("tr[data-user]")).to_have_count(4)

        # 群組：新增 Marketing，加入 bob
        nav.get_by_role("link", name="群組").click()
        page.click("text=新增群組")
        page.get_by_role("dialog").get_by_label("名稱").fill("Marketing")
        page.get_by_role("dialog").get_by_role("button", name="確定").click()
        row = page.locator("tr[data-group='Marketing']")
        expect(row.locator("td[data-members]")).to_have_text("0")
        row.get_by_role("button", name="「Marketing」的動作").click()
        page.get_by_role("menuitem", name="成員…").click()
        page.get_by_role("dialog").get_by_label("bob").check()
        page.get_by_role("dialog").get_by_role("button", name="儲存").click()
        expect(row.locator("td[data-members]")).to_have_text("1")
        expect(row.locator("td[data-members]")).to_have_attribute("data-members", "bob")
        # 勾選後用「動作」刪除
        page.get_by_label("選取 Marketing").check()
        page.get_by_role("button", name="動作", exact=True).click()
        page.get_by_role("menuitem", name="刪除…").click()
        page.get_by_role("dialog", name="刪除群組").get_by_role("button", name="取消").click()
        expect(row).to_be_visible()

        # 站台狀態：列出各個分析，點進修改紀錄
        nav.get_by_role("link", name="站台狀態").click()
        analyses = page.locator(".analyses")
        expect(analyses.get_by_role("link")).to_have_text(
            ["檢視的流量", "萃取的背景工作", "非萃取的背景工作", "修改紀錄"]
        )
        analyses.get_by_role("link", name="修改紀錄").click()
        page.wait_for_url(f"{url}/admin/status/changes")
        expect(page.get_by_role("heading", level=1)).to_have_text("修改紀錄")
        expect(nav.get_by_role("link", name="站台狀態")).to_have_attribute("aria-current", "page")
        log = page.locator(".admin-table")
        expect(log).to_contain_text("建立 Project")
        expect(log).to_contain_text("新增使用者")
        expect(log).to_contain_text("修改群組")
        page.screenshot(path=str(tmp_path / "admin.png"))
        # 導覽列可以收合（只剩圖示），重新整理後還是收合的
        page.get_by_role("button", name="收合導覽列").click()
        expect(nav.get_by_role("link", name="使用者")).to_be_visible()
        assert nav.bounding_box()["width"] < 80  # type: ignore[index]
        page.reload()
        page.get_by_role("button", name="展開導覽列").click()
        assert nav.bounding_box()["width"] > 150  # type: ignore[index]
        # 上方的搜尋框：到探索頁搜尋報表
        page.get_by_role("search").get_by_label("搜尋報表").fill("舊")
        page.keyboard.press("Enter")
        page.wait_for_url(f"{url}/explore?q=%E8%88%8A")
        expect(page.get_by_label("搜尋報表")).to_have_value("舊")
        # （權限檔裡的「舊報表」沒有發布到這台伺服器，所以找不到）
        expect(page.locator(".search-summary")).to_contain_text("搜尋「舊」")

        # 不是管理員：導覽列沒有管理的區域，網址直接打開也看不到
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option(".userbar select", "bob")
        expect(page.get_by_role("heading", level=1)).to_have_text("首頁")
        expect(nav.get_by_role("link", name="首頁")).to_be_visible()
        expect(nav.get_by_role("link", name="使用者")).to_have_count(0)
        page.goto(f"{url}/admin/users")
        page.wait_for_selector("text=站台管理只有站台管理員可以使用")
        # 探索：沒有「新增」、勾選與「…」（bob 是檢視者，什麼都不能管理）
        page.goto(f"{url}/explore")
        expect(page.get_by_role("heading", level=1)).to_have_text("探索")
        expect(page.get_by_role("button", name="新增", exact=True)).to_have_count(0)
        expect(page.get_by_role("checkbox")).to_have_count(0)
        expect(page.get_by_role("button", name="的動作")).to_have_count(0)
        browser.close()


def test_admin_imports_users_from_file(tmp_path: Path) -> None:
    """站台管理員從 CSV 匯入使用者（Tableau Server 的 Users > Add Users > Import from File）：選檔案、按
    「匯入使用者」，同一個對話框顯示結果（略過與處理的數量、建立與更新了誰、略過的行的原因），按「完成」後清單
    已經更新。讀不了的檔案（不是 UTF-8）原因顯示在對話框裡。"""
    from playwright.sync_api import expect, sync_playwright

    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(DIRECTORY),
        permissions=Permissions.model_validate(PERMISSIONS),
    )
    good = tmp_path / "users.csv"
    good.write_text(
        "dave,Passw0rd!,Dave Lin,Creator,None,yes,dave@example.com\n"
        "erin,,林艾琳,Explorer,None,no,\n"
        "bob,,Bob Chen,Explorer,None,yes,\n"
        "carol\n"
        "frank,,,Guest,None,no,\n",
        encoding="utf-8",
    )
    big5 = tmp_path / "big5.csv"
    big5.write_bytes("王小明,,王小明\n".encode("big5"))
    store = ReportStore(tmp_path / "store")
    with running_server(fixtures, DIST, auth=settings, store=store) as url, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option("select[aria-label='切換使用者']", "amy")
        page.goto(f"{url}/admin/users")
        expect(page.locator(".admin-count")).to_have_text("3")
        page.get_by_role("button", name="新增使用者").click()
        page.get_by_role("menuitem", name="從檔案匯入使用者").click()
        dialog = page.get_by_role("dialog", name="從檔案匯入使用者")
        expect(dialog).to_contain_text("上傳含有使用者名稱的 .csv 檔案")
        run = dialog.get_by_role("button", name="匯入使用者")
        # 還沒選檔案：不能匯入；「檔案的格式」說明欄位的順序
        expect(run).to_be_disabled()
        expect(dialog.locator(".import-file")).to_have_text("還沒有選擇檔案")
        dialog.get_by_text("檔案的格式").click()
        expect(dialog.locator(".import-format li")).to_have_count(7)
        expect(dialog.locator(".import-format")).to_contain_text("密碼（不使用，留空）")

        # 不是 UTF-8 的檔案：原因顯示在對話框裡，沒有匯入
        dialog.get_by_label("使用者的 CSV 檔案").set_input_files(str(big5))
        expect(dialog.locator(".import-file")).to_have_text("big5.csv")
        run.click()
        expect(dialog.get_by_role("alert")).to_contain_text("檔案不是 UTF-8 編碼")
        assert len(SiteStore(tmp_path / "store").data().users) == 3

        dialog.get_by_label("使用者的 CSV 檔案").set_input_files(str(good))
        expect(dialog.locator(".import-file")).to_have_text("users.csv")
        expect(dialog.get_by_role("alert")).to_have_count(0)
        run.click()
        # 結果：與 Tableau 相同先是「匯入完成」與略過、處理的數量，下面的框裡列出每一類
        summary = dialog.get_by_role("status")
        expect(summary).to_contain_text("匯入完成")
        expect(summary).to_contain_text("1 位使用者已略過")
        expect(summary).to_contain_text("4 位使用者已處理")
        details = dialog.locator(".import-details")
        expect(details.locator("[data-import=created]")).to_have_text(
            "2 位使用者已建立。dave、erin"
        )
        expect(details.locator("[data-import=updated]")).to_have_text("1 位使用者已更新。bob")
        expect(details.locator("[data-import=unchanged]")).to_have_text(
            "1 位使用者已經在站台上，沒有變更。carol"
        )
        expect(details.locator("[data-import=problems] li")).to_have_text(
            ["第 5 行（frank）：授權等級「Guest」不正確（Creator、Explorer、Viewer 或 Unlicensed）"]
        )
        # 密碼那一欄沒有用到：說明，而且內容不出現在畫面上
        expect(details).to_contain_text("有 1 行填了密碼")
        expect(details).not_to_contain_text("Passw0rd!")
        # 按鈕只剩「完成」；清單在對話框後面已經更新
        expect(dialog.get_by_role("button", name="匯入使用者")).to_have_count(0)
        dialog.get_by_role("button", name="完成").click()
        expect(dialog).to_have_count(0)
        expect(page.locator(".admin-count")).to_have_text("5")
        expect(page.locator("tr[data-user='dave']")).to_contain_text("Dave Lin")
        expect(page.locator("tr[data-user='dave']")).to_contain_text("Creator")
        expect(page.locator("tr[data-user='erin']")).to_contain_text("林艾琳")
        expect(page.locator("tr[data-user='bob']")).to_contain_text("Explorer（可以發布）")
        users = {u.name: u for u in SiteStore(tmp_path / "store").data().users}
        assert (users["erin"].site_role, users["bob"].site_role) == (
            "Explorer",
            "ExplorerCanPublish",
        )
        assert "frank" not in users
        # 修改紀錄
        page.goto(f"{url}/admin/status/changes")
        imported = page.locator(".admin-table tbody tr").filter(has_text="匯入使用者")
        expect(imported).to_contain_text("（建立 2、更新 1、沒有變更 1、略過 1）")
        expect(imported).to_contain_text("users.csv")
        browser.close()


def test_admin_user_details_effective_permissions_and_usage(tmp_path: Path) -> None:
    """管理面：修改使用者的顯示名稱與 email、權限對話框裡的有效權限、使用統計的分頁。"""
    from playwright.sync_api import expect, sync_playwright

    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    package = demo_package(tmp_path)
    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(DIRECTORY),
        permissions=Permissions.model_validate(PERMISSIONS),
    )
    store = ReportStore(tmp_path / "store")
    with (
        running_server(
            fixtures, DIST, auth=settings, store=store, usage_dir=tmp_path / "usage"
        ) as url,
        sync_playwright() as p,
    ):
        browser = p.chromium.launch()
        context = browser.new_context(
            viewport={"width": 1400, "height": 1000}, timezone_id="Asia/Taipei", locale="zh-TW"
        )
        page = context.new_page()
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option("select[aria-label='切換使用者']", "amy")
        published = page.request.post(
            f"{url}/api/reports/publish",
            params={"name": "Superstore", "project": "p-sales"},
            data=package.read_bytes(),
            headers={"Content-Type": "application/vnd.tmig.tmigx"},
        )
        assert published.ok, published.text()
        report = published.json()["report"]["id"]
        for _ in range(2):
            assert page.request.post(f"{url}/api/workbooks/{report}/views/{BOARD}/visit").ok

        # 使用者：建立之後也可以改顯示名稱與 email；email 不像信箱時說明原因，對話框不關
        page.goto(f"{url}/admin/users")
        row = page.locator("tr[data-user='bob']")
        row.get_by_role("button", name="「bob」的動作").click()
        page.get_by_role("menuitem", name="編輯…").click()
        dialog = page.get_by_role("dialog", name="編輯使用者「bob」")
        dialog.get_by_label("顯示名稱").fill("Bob Chen")
        dialog.get_by_label("email").fill("bob@mail")
        dialog.get_by_role("button", name="儲存").click()
        expect(row).to_contain_text("Bob Chen")
        expect(row).to_contain_text("bob@mail")
        # 顯示名稱也可以點開編輯
        row.get_by_role("button", name="Bob Chen").click()
        expect(dialog.get_by_label("顯示名稱")).to_have_value("Bob Chen")
        dialog.get_by_label("email").fill("not an email")
        dialog.get_by_role("button", name="儲存").click()
        expect(page.get_by_role("alert")).to_contain_text("格式不正確")
        expect(dialog).to_be_visible()
        dialog.get_by_label("email").fill("")
        dialog.get_by_role("button", name="儲存").click()
        expect(dialog).to_have_count(0)
        expect(row).not_to_contain_text("bob@mail")

        # 有效權限：在報表的權限對話框裡選一位使用者，看每一項能力的結果與原因
        page.goto(f"{url}/explore?type=workbooks")
        page.locator(f"tr[data-report='{report}']").get_by_role(
            "button", name="「Superstore」的動作"
        ).click()
        page.get_by_role("menuitem", name="權限…").click()
        permissions = page.get_by_role("dialog", name="「Superstore」的權限")
        effective = permissions.get_by_role("group", name="有效權限")
        effective.get_by_label("查看有效權限的使用者").select_option(label="bob（Bob Chen）")
        expect(effective).to_contain_text("站台角色")
        read = effective.locator("tr[data-capability='Read']")
        expect(read).to_contain_text("允許")
        expect(read).to_contain_text("群組「Sales」的規則：允許")
        delete = effective.locator("tr[data-capability='Delete']")
        expect(delete).to_contain_text("拒絕")
        expect(delete).to_contain_text("沒有規則允許")
        effective.get_by_label("查看有效權限的使用者").select_option(label="amy")
        expect(effective.locator("tr[data-capability='Delete']")).to_contain_text("站台管理員")
        permissions.get_by_role("button", name="取消").click()

        # 使用統計：每份報表的檢視次數、人數與最後檢視；展開看各 view；只看沒有人看的
        nav = page.get_by_role("navigation", name="站台導覽")
        nav.get_by_role("link", name="站台狀態").click()
        page.locator(".analyses").get_by_role("link", name="檢視的流量").click()
        page.wait_for_url(f"{url}/admin/status/usage")
        expect(page.get_by_role("heading", level=1)).to_have_text("檢視的流量")
        usage = page.locator(f"tr[data-usage='{report}']")
        expect(usage.locator("td").nth(0)).to_have_text("Superstore")
        expect(usage.locator("td").nth(1)).to_have_text("2")
        expect(usage.locator("td").nth(2)).to_have_text("1")
        expect(usage.locator("td").nth(3)).to_have_text(
            re.compile(r"\d{4}/\d{1,2}/\d{1,2} \d{2}:\d{2}:\d{2}")
        )
        expect(page.locator(".admin-actions .hint")).to_have_text(
            "1 份報表，其中 0 份在這段期間沒有人看"
        )
        usage.get_by_role("button", name="各 view（1）").click()
        views = page.locator("tr.usage-view")
        expect(views).to_have_count(1)
        expect(views).to_contain_text("銷售總覽")
        expect(views).to_contain_text("dashboard")
        page.get_by_label("只看沒有人看的").check()
        expect(usage).to_have_count(0)
        expect(page.locator(".usage-table")).to_contain_text("這段期間每份報表都有人看。")
        page.get_by_label("期間").select_option(label="最近 30 天")
        page.get_by_label("只看沒有人看的").uncheck()
        expect(usage.locator("td").nth(1)).to_have_text("2")
        # 之前的網址照樣可以用
        page.goto(f"{url}/admin/changes")
        expect(page.get_by_role("heading", level=1)).to_have_text("修改紀錄")
        expect(nav.get_by_role("link", name="站台狀態")).to_have_attribute("aria-current", "page")
        page.goto(f"{url}/admin/usage")
        expect(page.get_by_role("heading", level=1)).to_have_text("檢視的流量")
        # 上面的「站台狀態」回到分析的清單
        page.locator(".admin-crumb").get_by_role("link", name="站台狀態").click()
        page.wait_for_url(f"{url}/admin/status")
        browser.close()
