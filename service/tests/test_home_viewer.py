"""首頁、探索與報表頁（端到端；版面照 Tableau Server，都在共用的外框裡）：首頁的我的最愛與最近檢視、探索依內容類型
與 Project 瀏覽、排序、搜尋（擁有者與 Project 也算）、報表頁的分頁、把整份報表加入我的最愛；內容的管理——
報表頁名稱旁邊與清單每一列的「…」選單（擁有者改名、設權限、刪除）、清單的勾選與「動作」、「新增」，
以及報表頁的萃取更新。

需要建置好的檢視器（web/dist）與 Playwright 的 Chromium；缺少時略過。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from test_home import BOARD, demo_fixtures, demo_package, settings

from tmig_service.background import running_server
from tmig_service.store import ReportStore

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "web" / "dist"
LOADED = "document.querySelectorAll('.worksheet[data-loading=\"false\"]').length === 4"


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


NAMES = ".explore-table tbody .name-cell a"


def test_home_explore_and_report_page(tmp_path: Path) -> None:
    from playwright.sync_api import expect, sync_playwright

    package = demo_package(tmp_path)
    store = ReportStore(tmp_path / "store")
    with (
        running_server(
            demo_fixtures(tmp_path),
            DIST,
            auth=settings(),
            usage_dir=tmp_path / "usage",
            store=store,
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
        ids: dict[str, str] = {}
        for name, project in (("North Weekly", "north"), ("Finance Monthly", "finance")):
            published = page.request.post(
                f"{url}/api/reports/publish",
                params={"name": name, "project": project},
                data=package.read_bytes(),
                headers={"Content-Type": "application/vnd.tmig.tmigx"},
            )
            assert published.ok, published.text()
            ids[name] = published.json()["report"]["id"]

        # 探索——所有報表：依名稱排序；每份報表有 Project、擁有者、修改時間與檢視次數
        page.goto(f"{url}/explore?type=workbooks")
        expect(page).to_have_title("探索")
        expect(page.get_by_role("heading", level=1)).to_have_text("探索")
        names = page.locator(NAMES)
        expect(names).to_have_text(["Finance Monthly", "North Weekly", "superstore_demo"])
        kinds = page.get_by_label("內容類型")
        expect(kinds).to_have_value("workbooks")
        expect(kinds.locator("option")).to_have_text(
            ["最上層的 Project（3）", "所有報表（3）", "所有檢視（15）", "所有資料源（0）"]
        )
        demo = page.locator('.explore-table tr[data-report="superstore_demo"]')
        expect(demo.get_by_role("link", name="Sales", exact=True)).to_be_visible()
        expect(demo).to_contain_text("carol")
        expect(demo).to_contain_text(re.compile(r"\d{4}/\d{1,2}/\d{1,2} \d{2}:\d{2}:\d{2}"))
        expect(demo.locator("td").last).to_have_text("0")
        weekly = page.locator(f'.explore-table tr[data-report="{ids["North Weekly"]}"]')
        expect(weekly).to_contain_text("amy")
        # 外框：導覽列上「探索」是目前的頁面；站台管理員在下面有管理的區域
        nav = page.get_by_role("navigation", name="站台導覽")
        expect(nav.get_by_role("link", name="探索")).to_have_attribute("aria-current", "page")
        expect(nav.get_by_role("link", name="使用者")).to_be_visible()

        # 探索預設列最上層的 Project（報表數含下層；站台管理員連還沒有報表的也看得到），一層一層點進去
        nav.get_by_role("link", name="探索").click()
        page.wait_for_url(f"{url}/explore")
        expect(kinds).to_have_value("projects")
        expect(names).to_have_text(["還沒有報表", "Finance", "Sales"])
        expect(page.locator('.explore-table tr[data-project="empty"]')).to_contain_text("0 份報表")
        expect(page.locator('.explore-table tr[data-project="sales"]')).to_contain_text("2 份報表")
        expect(page.locator('.explore-table tr[data-project="finance"]')).to_contain_text(
            "1 份報表"
        )
        names.filter(has_text="Sales").click()
        page.wait_for_url(f"{url}/explore?project=sales")
        # Project 的頁面：下一層的 Project 在前，再來是直接放在這裡的報表
        expect(page.get_by_role("heading", level=1)).to_have_text("Sales")
        expect(page).to_have_title("Sales")
        expect(names).to_have_text(["華北", "superstore_demo"])
        trail = page.get_by_role("navigation", name="導覽路徑")
        expect(trail).to_have_text(re.compile(r"探索\s*/\s*Sales"))
        names.filter(has_text="華北").click()
        page.wait_for_url(f"{url}/explore?project=north")
        expect(names).to_have_text(["North Weekly"])
        expect(trail).to_have_text(re.compile(r"探索\s*/\s*Sales\s*/\s*華北"))
        # 導覽路徑的每一層都可以點；「上一頁」回到前一層
        trail.get_by_role("link", name="Sales").click()
        expect(names).to_have_text(["華北", "superstore_demo"])
        page.go_back()
        expect(names).to_have_text(["North Weekly"])
        trail.get_by_role("link", name="探索").click()
        page.wait_for_url(f"{url}/explore")
        expect(names).to_have_text(["還沒有報表", "Finance", "Sales"])
        # 內容類型：所有檢視（每個檢視後面是它的報表）；報表上的 Project 也是連結
        kinds.select_option("views")
        page.wait_for_url(f"{url}/explore?type=views")
        expect(names).to_have_count(15)
        expect(page.locator(".explore-table tbody tr").first).to_contain_text("dashboard")
        kinds.select_option("workbooks")
        weekly.get_by_role("link", name="Sales / 華北").click()
        page.wait_for_url(f"{url}/explore?project=north")
        expect(names).to_have_text(["North Weekly"])
        # 之前首頁的網址換到探索
        page.goto(f"{url}/?project=sales")
        page.wait_for_url(f"{url}/explore?project=sales")
        expect(names).to_have_text(["華北", "superstore_demo"])

        # 搜尋：在探索頁邊打邊找全部的報表與檢視（不限目前的 Project），擁有者與 Project 的名稱也算
        search = page.get_by_label("搜尋報表")
        search.fill("carol")
        page.wait_for_url(f"{url}/explore?project=sales&q=carol")
        expect(names).to_have_text(["superstore_demo"])
        search.fill("華北")
        expect(names).to_have_text(["North Weekly"])
        search.fill("monthly")
        expect(names).to_have_text(
            ["Finance Monthly", "Monthly Profit", "Monthly Profit", "Monthly Profit"]
        )
        search.fill("沒有這個")
        expect(page.locator(".search-summary")).to_contain_text("找不到符合的報表、檢視或資料源")
        page.get_by_role("button", name="清除搜尋").click()
        page.wait_for_url(f"{url}/explore?project=sales")
        expect(search).to_have_value("")
        expect(names).to_have_text(["華北", "superstore_demo"])
        # 在別的頁面：按 Enter 到探索頁搜尋
        page.goto(f"{url}/")
        search.fill("weekly")
        page.keyboard.press("Enter")
        page.wait_for_url(f"{url}/explore?q=weekly")
        expect(search).to_have_value("weekly")
        expect(names).to_have_text(["North Weekly"])

        # 報表頁：導覽路徑有 Project，名稱下面是詳細資料，內容分成分頁
        page.goto(f"{url}/explore?type=workbooks")
        names.filter(has_text="North Weekly").click()
        report_url = f"{url}/w/{ids['North Weekly']}/views"
        page.wait_for_url(report_url)
        expect(page.get_by_role("heading", name="North Weekly", level=1)).to_be_visible()
        # 瀏覽器分頁的標題是這一頁的名稱
        expect(page).to_have_title("North Weekly")
        expect(trail).to_have_text(re.compile(r"探索\s*/\s*Sales\s*/\s*華北\s*/\s*North Weekly"))
        expect(page.locator(".content-meta")).to_contain_text("擁有者amy")
        expect(page.locator(".report-page")).to_contain_text("第 1 版，amy 發布於")
        tabs = page.get_by_role("navigation", name="報表的內容")
        expect(tabs.get_by_role("button", name="檢視")).to_have_text("檢視5")
        expect(tabs.get_by_role("button", name="檢視")).to_have_attribute("aria-current", "page")
        views = page.get_by_role("region", name="檢視")
        expect(views.locator("tbody tr")).to_have_count(5)
        expect(views.locator("tbody tr").first).to_contain_text("銷售總覽")
        expect(views.locator("tbody tr").first).to_contain_text("dashboard")
        tabs.get_by_role("button", name="資料源").click()
        expect(page.get_by_role("region", name="資料源").locator("tbody tr")).to_have_count(1)
        expect(views).to_have_count(0)
        tabs.get_by_role("button", name="檢視").click()

        # 開啟檢視；檢視器標題列的報表名稱回到報表頁
        views.get_by_role("link", name="銷售總覽").click()
        page.wait_for_url(f"{url}/w/{ids['North Weekly']}/d/{BOARD}")
        page.wait_for_function(LOADED)
        expect(page).to_have_title("銷售總覽 - North Weekly")
        # 檢視器不在外框裡
        expect(nav).to_have_count(0)
        page.locator(".toolbar a.wb").click()
        page.wait_for_url(report_url)
        expect(page).to_have_title("North Weekly")
        expect(page.locator(".content-meta")).to_contain_text("檢視次數1 次")

        # 把整份報表加入我的最愛（名稱旁邊的星號）；首頁上可以開啟、移除
        page.get_by_role("button", name="把「North Weekly」加入我的最愛", exact=True).click()
        starred = page.get_by_role("button", name="從我的最愛移除「North Weekly」", exact=True)
        expect(starred).to_have_attribute("aria-pressed", "true")
        page.goto(f"{url}/")
        expect(page).to_have_title("Tableau 移轉檢視器")
        expect(page.get_by_role("heading", level=1)).to_have_text("首頁")
        expect(nav.get_by_role("link", name="首頁")).to_have_attribute("aria-current", "page")
        favorites = page.get_by_role("region", name="我的最愛")
        favorites.get_by_role("link", name="North Weekly").click()
        page.wait_for_url(report_url)
        page.goto(f"{url}/")
        # 最近檢視：檢視的名稱，下面是它的報表
        recents = page.get_by_role("region", name="最近檢視")
        expect(recents.locator(".content-card")).to_have_count(1)
        expect(recents.locator(".card-name")).to_have_text("銷售總覽")
        expect(recents.locator(".card-sub")).to_have_text("North Weekly")
        starred.click()
        expect(favorites).to_have_count(0)
        # 站台上的報表（看的人多的在前）與「查看全部」
        reports = page.get_by_role("region", name="報表")
        expect(reports.locator(".card-name").first).to_have_text("North Weekly")
        expect(reports.locator(".content-card")).to_have_count(3)
        reports.get_by_role("link", name="查看全部（3）").click()
        page.wait_for_url(f"{url}/explore?type=workbooks")

        # 清單上的星號
        star = weekly.get_by_role("button", name="把「North Weekly」加入我的最愛")
        star.click()
        expect(weekly.get_by_role("button", name="從我的最愛移除「North Weekly」")).to_be_visible()
        weekly.get_by_role("button", name="從我的最愛移除「North Weekly」").click()
        expect(star).to_have_attribute("aria-pressed", "false")

        # 排序：檢視次數（看過一次的排最前面）、最近修改（最後發布的排最前面）；記住選擇
        order = page.get_by_label("排序依據")
        order.select_option(label="檢視次數")
        expect(names.first).to_have_text("North Weekly")
        order.select_option(label="最近修改")
        expect(names.first).to_have_text("Finance Monthly")
        order.select_option(label="擁有者")
        expect(names).to_have_text(["Finance Monthly", "North Weekly", "superstore_demo"])
        order.select_option(label="最近修改")
        page.reload()
        expect(order).to_have_value("modified")
        expect(names.first).to_have_text("Finance Monthly")
        # 點欄名也可以排序，再點一次反過來
        header = page.locator(".explore-table thead")
        header.get_by_role("button", name="名稱").click()
        expect(order).to_have_value("name")
        expect(names).to_have_text(["Finance Monthly", "North Weekly", "superstore_demo"])
        header.get_by_role("button", name="名稱").click()
        expect(names).to_have_text(["superstore_demo", "North Weekly", "Finance Monthly"])
        expect(header.locator("th[aria-sort]")).to_have_attribute("aria-sort", "descending")

        # bob 看不到 Finance 的報表，也就沒有 Finance 這個 Project（沒有報表的 Project 也不列）；不是管理員，
        # 導覽列沒有管理的區域
        other = browser.new_context(viewport={"width": 1400, "height": 1000})
        visitor = other.new_page()
        visitor.goto(f"{url}/")
        with visitor.expect_navigation():
            visitor.select_option("select[aria-label='切換使用者']", "bob")
        visitor.goto(f"{url}/explore?type=workbooks")
        expect(visitor.locator(NAMES)).to_have_text(["North Weekly", "superstore_demo"])
        visitor.goto(f"{url}/explore")
        expect(visitor.locator(NAMES)).to_have_text(["Sales"])
        expect(visitor.get_by_role("navigation", name="站台導覽").get_by_role("link")).to_have_text(
            ["首頁", "探索"]
        )
        visitor.goto(f"{url}/w/{ids['Finance Monthly']}/views")
        expect(visitor.locator(".error")).to_contain_text("找不到這份報表")
        browser.close()


def test_home_without_projects(tmp_path: Path) -> None:
    """沒有權限檔與報表庫的伺服器（tmig serve 的預設）：沒有 Project、擁有者與我的最愛，首頁、探索與報表頁照樣可以開。"""
    from playwright.sync_api import expect, sync_playwright

    with running_server(demo_fixtures(tmp_path), DIST) as url, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(f"{url}/")
        # 首頁：只有站台上的報表；沒有登入的人，右上角沒有使用者
        expect(page.get_by_role("region", name="報表").locator(".card-name")).to_have_text(
            ["superstore_demo"]
        )
        expect(page.get_by_role("region", name="我的最愛")).to_have_count(0)
        expect(page.locator(".topbar-user")).to_have_count(0)
        nav = page.get_by_role("navigation", name="站台導覽")
        expect(nav.get_by_role("link")).to_have_text(["首頁", "探索"])
        # 探索：沒有 Project，直接列報表；沒有擁有者與檢視次數的欄
        nav.get_by_role("link", name="探索").click()
        page.wait_for_url(f"{url}/explore")
        expect(page.get_by_label("內容類型")).to_have_value("workbooks")
        expect(page.get_by_label("內容類型").locator("option")).to_have_text(
            ["所有報表（1）", "所有檢視（5）"]
        )
        expect(page.locator(NAMES)).to_have_text(["superstore_demo"])
        header = page.locator(".explore-table thead")
        expect(header).to_contain_text("修改時間")
        expect(header).not_to_contain_text("擁有者")
        expect(header).not_to_contain_text("檢視次數")
        expect(header).not_to_contain_text("Project")
        expect(page.get_by_role("checkbox")).to_have_count(0)
        expect(page.get_by_role("button", name="的動作")).to_have_count(0)
        expect(page.get_by_role("button", name="新增", exact=True)).to_have_count(0)
        page.locator(NAMES).click()
        page.wait_for_url(f"{url}/w/superstore_demo/views")
        expect(page.get_by_role("region", name="檢視").locator("tbody tr")).to_have_count(5)
        # 沒有報表庫：沒有我的最愛的星號，也沒有管理（「…」選單、勾選與「新增」）
        expect(page.locator("button.star")).to_have_count(0)
        expect(page.get_by_role("button", name="的動作")).to_have_count(0)
        page.get_by_role("navigation", name="導覽路徑").get_by_role("link", name="探索").click()
        page.wait_for_url(f"{url}/explore")
        browser.close()


def test_owner_manages_report_on_report_page(tmp_path: Path) -> None:
    """報表頁的管理：名稱旁邊的「…」選單——擁有者自己改名、設權限與刪除，排萃取更新在「萃取更新」分頁；
    不是擁有者的人看不到。"""
    from playwright.sync_api import expect, sync_playwright

    package = demo_package(tmp_path)
    store = ReportStore(tmp_path / "store")
    with (
        running_server(
            demo_fixtures(tmp_path),
            DIST,
            auth=settings(),
            usage_dir=tmp_path / "usage",
            store=store,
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
            params={"name": "North Weekly", "project": "north"},
            data=package.read_bytes(),
            headers={"Content-Type": "application/vnd.tmig.tmigx"},
        )
        assert published.ok, published.text()
        report = published.json()["report"]["id"]
        # 站台管理員：建立萃取更新用的排程，把報表交給 carol
        assert page.request.patch(
            f"{url}/api/admin/schedule-settings", data={"timezone": "Asia/Taipei"}
        ).ok
        frequency = {"kind": "daily", "start": "06:00:00"}
        created = page.request.post(
            f"{url}/api/admin/schedules",
            data={"name": "每天早上", "kind": "Extract", "frequency": frequency},
        )
        assert created.ok, created.text()
        assert page.request.patch(f"{url}/api/admin/reports/{report}", data={"owner": "carol"}).ok

        # 管理員：名稱旁邊的「…」選單有下載、版本紀錄與每一個管理的動作（可以移動）
        page.goto(f"{url}/w/{report}/views")
        title = page.locator(".report-title")
        items = page.get_by_role("menuitem")
        title.get_by_role("button", name="「North Weekly」的動作").click()
        expect(items).to_have_text(
            [
                "下載",
                "版本紀錄…",
                "重新命名…",
                "移動…",
                "權限…",
                "變更擁有者…",
                "重新整理萃取…",
                "刪除…",
            ]
        )
        # 版本紀錄
        items.filter(has_text="版本紀錄…").click()
        versions = page.get_by_role("dialog", name="「North Weekly」的版本")
        expect(versions.locator("tbody tr")).to_have_count(1)
        expect(versions).to_contain_text("第 1 版（目前）")
        page.keyboard.press("Escape")
        expect(versions).to_have_count(0)

        # carol（擁有者；Explorer 不能發布，所以沒有「移動」，也沒有覆蓋用的「版本紀錄…」）
        with page.expect_navigation():
            page.select_option(".userbar select", "carol")
        page.goto(f"{url}/w/{report}/views")
        title.get_by_role("button", name="「North Weekly」的動作").click()
        expect(items).to_have_text(
            ["下載", "重新命名…", "權限…", "變更擁有者…", "重新整理萃取…", "刪除…"]
        )

        # 改名：報表頁、分頁標題與首頁跟著變
        items.filter(has_text="重新命名…").click()
        rename = page.get_by_role("dialog", name="重新命名")
        rename.get_by_label("報表的名稱").fill("華北週報")
        rename.get_by_role("button", name="確定").click()
        expect(page.get_by_role("heading", name="華北週報", level=1)).to_be_visible()
        notice = page.locator(".manage-messages").get_by_role("status")
        expect(notice).to_have_text("已重新命名")
        expect(page).to_have_title("華北週報")

        # 權限：加上一個群組的規則
        menu = title.get_by_role("button", name="「華北週報」的動作")
        menu.click()
        items.filter(has_text="權限…").click()
        permissions = page.get_by_role("dialog", name="「華北週報」的權限")
        permissions.get_by_label("新增對象").select_option(label="群組：Analysts")
        permissions.get_by_label("Analysts 範本").select_option("拒絕")
        permissions.get_by_role("button", name="儲存").click()
        expect(notice).to_have_text("已更新權限")
        rules = page.request.get(f"{url}/api/reports/{report}/manage").json()["rules"]
        # 發布時帶著 Project 的預設權限（All Users 可以檢視），加上剛才新增的
        assert [r["grantee"]["name"] for r in rules] == ["All Users", "Analysts"]
        assert set(rules[1]["capabilities"].values()) == {"Deny"}

        # 萃取更新（自己的分頁）：選管理員建立的排程、立即執行、移除
        tabs = page.get_by_role("navigation", name="報表的內容")
        expect(tabs.get_by_role("button", name="萃取更新")).to_have_text("萃取更新0")
        tabs.get_by_role("button", name="萃取更新").click()
        extracts = page.get_by_role("group", name="萃取更新")
        expect(extracts).to_contain_text("這份報表還沒有排萃取更新")
        extracts.get_by_role("button", name="新增萃取更新…").click()
        adding = page.get_by_role("dialog", name="新增萃取更新")
        expect(adding.get_by_label("排程")).to_contain_text("每天早上")
        adding.get_by_role("button", name="新增", exact=True).click()
        rows = extracts.locator("tbody tr")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("每天早上")
        expect(rows).to_contain_text("完整")
        expect(rows).to_contain_text(" 06:00")  # 下次執行（排程的時區）
        expect(tabs.get_by_role("button", name="萃取更新")).to_have_text("萃取更新1")
        rows.get_by_role("button", name="立即執行").click()
        expect(extracts.get_by_role("status")).to_have_text("已排入立即執行")
        rows.get_by_role("button", name="移除").click()
        page.get_by_role("dialog", name="移除萃取更新").get_by_role("button", name="移除").click()
        expect(rows).to_have_count(0)

        # 立即重新整理（Tableau 對話框的 Refresh Now）：不必先排程。分頁上的按鈕與「…」選單的「重新整理萃取…」
        # 開的是同一個對話框，兩個分頁，立即重新整理在前
        extracts.get_by_role("button", name="立即重新整理…").click()
        refreshing = page.get_by_role("dialog", name="重新整理萃取")
        expect(refreshing.get_by_role("tab")).to_have_text(["立即重新整理", "排程"])
        expect(refreshing.get_by_role("tab", name="立即重新整理")).to_have_attribute(
            "aria-selected", "true"
        )
        expect(refreshing).to_contain_text("現在就更新報表「華北週報」的萃取一次，不必先排程")
        expect(refreshing).to_contain_text("排程器沒有在執行")
        expect(refreshing.get_by_role("radio", name="完整更新")).to_be_checked()
        refreshing.get_by_role("button", name="立即重新整理").click()
        expect(refreshing).to_have_count(0)
        expect(extracts.get_by_role("status")).to_have_text(
            "已排入「華北週報」的立即重新整理；排程器沒有在執行，要等站台管理員啟動之後才會更新"
        )
        expect(extracts.locator("[data-refresh=queued]")).to_have_text(
            "立即重新整理排隊中（完整）。"
        )
        # 「…」選單：同一種更新方式已經在排隊，不重複排
        menu.click()
        items.filter(has_text="重新整理萃取…").click()
        expect(refreshing).to_contain_text("已經在排隊中：完整更新")
        refreshing.get_by_role("button", name="立即重新整理").click()
        expect(notice).to_have_text("「華北週報」的立即重新整理已經在排隊中")
        state = page.request.get(f"{url}/api/reports/{report}/extract-tasks").json()
        assert state["refresh_now"] == {"queued": ["full"], "last_run": None}
        # 另一個分頁選排程；排好之後「萃取更新」分頁跟著更新
        menu.click()
        items.filter(has_text="重新整理萃取…").click()
        refreshing.get_by_role("tab", name="排程").click()
        expect(refreshing).to_contain_text("選擇報表「華北週報」的萃取要依哪一個排程更新")
        expect(refreshing.get_by_label("排程")).to_contain_text("每天早上")
        refreshing.get_by_role("button", name="排程重新整理").click()
        expect(notice).to_have_text("已排程「華北週報」的萃取更新：每天早上")
        expect(rows).to_have_count(1)
        expect(tabs.get_by_role("button", name="萃取更新")).to_have_text("萃取更新1")

        # 做不到的事：伺服器拒絕的原因顯示在對話框上面，對話框還開著
        assert page.request.patch(
            f"{url}/api/admin/reports/{report}", data={"owner": "amy"}
        ).ok  # 交出去之後（畫面還沒重新整理）
        menu.click()
        items.filter(has_text="重新命名…").click()
        rename.get_by_label("報表的名稱").fill("x")
        rename.get_by_role("button", name="確定").click()
        expect(page.get_by_role("alert")).to_contain_text("改名與換擁有者只有報表的擁有者")
        expect(rename).to_be_visible()
        rename.get_by_role("button", name="取消").click()
        # 重新整理之後：不是擁有者了，剛才設的權限（Analysts 拒絕，carol 在裡面）對她生效，報表看不到了
        page.reload()
        expect(page.locator(".error")).to_contain_text("找不到這份報表")
        # bob 看得到報表（All Users 可以檢視），但沒有「管理」；找不到報表的頁面上也可以切換使用者
        with page.expect_navigation():
            page.select_option(".userbar select", "bob")
        page.goto(f"{url}/w/{report}/views")
        expect(page.get_by_role("heading", name="華北週報", level=1)).to_be_visible()
        expect(page.get_by_role("region", name="檢視")).to_be_visible()
        expect(title.get_by_role("button", name="的動作")).to_have_count(0)
        expect(tabs.get_by_role("button", name="萃取更新")).to_have_count(0)

        # 管理員刪除：回到探索，報表不在清單上
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option(".userbar select", "amy")
        page.goto(f"{url}/w/{report}/views")
        menu.click()
        items.filter(has_text="刪除…").click()
        page.get_by_role("dialog", name="刪除報表").get_by_role("button", name="刪除").click()
        page.wait_for_url(f"{url}/explore")
        page.goto(f"{url}/explore?type=workbooks")
        expect(page.locator(NAMES)).to_have_text(["superstore_demo"])
        browser.close()


def test_manage_content_on_explore(tmp_path: Path) -> None:
    """探索清單上的管理（Tableau Server 的內容清單）：每一列名稱後面的「…」選單、勾選之後的「動作」、清單上面的
    「新增」與 Project 頁標題旁邊的「…」；能做什麼依登入的人而定。"""
    from playwright.sync_api import expect, sync_playwright

    package = demo_package(tmp_path)
    store = ReportStore(tmp_path / "store")
    with (
        running_server(
            demo_fixtures(tmp_path),
            DIST,
            auth=settings(),
            usage_dir=tmp_path / "usage",
            store=store,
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
        ids: dict[str, str] = {}
        for name, project in (("North Weekly", "north"), ("Finance Monthly", "finance")):
            published = page.request.post(
                f"{url}/api/reports/publish",
                params={"name": name, "project": project},
                data=package.read_bytes(),
                headers={"Content-Type": "application/vnd.tmig.tmigx"},
            )
            assert published.ok, published.text()
            ids[name] = published.json()["report"]["id"]
        weekly_id, monthly_id = ids["North Weekly"], ids["Finance Monthly"]
        assert page.request.patch(
            f"{url}/api/admin/reports/{weekly_id}", data={"owner": "carol"}
        ).ok

        def placed() -> dict[str, str]:
            return {r.id: r.project for r in ReportStore(tmp_path / "store").records()}

        names = page.locator(NAMES)
        items = page.get_by_role("menuitem")
        status = page.locator(".manage-messages").get_by_role("status")
        actions = page.get_by_role("button", name="動作", exact=True)
        table = page.locator(".explore-table")

        # 所有報表（站台管理員）：報表庫的報表可以勾選，「…」在名稱的後面一欄
        page.goto(f"{url}/explore?type=workbooks")
        weekly = table.locator(f'tr[data-report="{weekly_id}"]')
        assert weekly.locator("td").nth(0).get_attribute("class") == "select-cell"
        assert weekly.locator("td").nth(2).get_attribute("class") == "name-cell"
        assert weekly.locator("td").nth(3).get_attribute("class") == "row-actions"
        weekly.get_by_role("button", name="「North Weekly」的動作").click()
        expect(items).to_have_text(
            [
                "下載",
                "版本紀錄…",
                "重新命名…",
                "移動…",
                "權限…",
                "變更擁有者…",
                "重新整理萃取…",
                "刪除…",
            ]
        )
        page.keyboard.press("Escape")
        expect(page.get_by_role("menu")).to_have_count(0)
        # 直接放在伺服器上的報表（權限是 Tableau 匯入的）：只能設權限，不能勾選
        demo = table.locator('tr[data-report="superstore_demo"]')
        expect(demo.get_by_role("checkbox")).to_have_count(0)
        demo.get_by_role("button", name="「superstore_demo」的動作").click()
        expect(items).to_have_text(["權限…"])
        page.keyboard.press("Escape")

        # 沒有選取時只有「全選」；選取之後才有「清除全部」、選取的數量與「動作」
        expect(actions).to_have_count(0)
        expect(page.get_by_role("button", name="清除全部")).to_have_count(0)
        page.get_by_label("選取 North Weekly").check()
        page.get_by_label("選取 Finance Monthly").check()
        expect(page.locator(".selection-count")).to_have_text("已選取 2 個項目")
        expect(table.locator("tr.selected")).to_have_count(2)
        # 「動作」：沒有重新命名；權限與萃取更新一次只能設定一個
        actions.click()
        expect(items).to_have_text(["移動…", "權限…", "變更擁有者…", "重新整理萃取…", "刪除…"])
        expect(items.filter(has_text="權限…")).to_be_disabled()
        expect(items.filter(has_text="重新整理萃取…")).to_be_disabled()
        # 一次把兩份報表移到 Sales
        items.filter(has_text="移動…").click()
        move = page.get_by_role("dialog", name="移動選取的 2 個項目")
        move.get_by_label("移到 Project").select_option(label="Sales")
        move.get_by_role("button", name="移動").click()
        expect(status).to_have_text("已移動")
        assert placed() == {weekly_id: "sales", monthly_id: "sales"}
        expect(weekly.get_by_role("link", name="Sales", exact=True)).to_be_visible()

        # Project 的頁面：標題旁邊是「…」，下面是擁有者；「全選」選取每一個可以管理的項目
        page.goto(f"{url}/explore?project=sales")
        expect(names).to_have_count(4)
        head = page.locator(".explore-head")
        expect(head.locator(".content-meta")).to_have_text("擁有者amy")
        page.get_by_role("button", name="全選").click()
        expect(page.locator(".selection-count")).to_have_text("已選取 3 個項目")
        expect(table.locator("tr.selected")).to_have_count(3)
        expect(table.locator('tr[data-project="north"]')).to_have_class("selected")
        page.get_by_role("button", name="清除全部").click()
        expect(table.locator("tr.selected")).to_have_count(0)
        # 「新增」：在這個 Project 底下新增 Project
        page.get_by_role("button", name="新增", exact=True).click()
        page.get_by_role("menuitem", name="Project…").click()
        adding = page.get_by_role("dialog", name="在「Sales」中新增 Project")
        adding.get_by_label("名稱").fill("暫存")
        adding.get_by_role("button", name="確定").click()
        expect(status).to_have_text("已新增 Project「暫存」")
        temp = table.locator("tr[data-kind='project']", has_text="暫存")
        expect(temp).to_contain_text("0 份報表")
        temp_id = temp.get_attribute("data-project")
        assert temp_id is not None
        # 一列的「…」：把一份報表移進去
        monthly = table.locator(f'tr[data-report="{monthly_id}"]')
        monthly.get_by_role("button", name="「Finance Monthly」的動作").click()
        items.filter(has_text="移動…").click()
        move = page.get_by_role("dialog", name="移動「Finance Monthly」")
        expect(move).to_contain_text("目前在「Sales」")
        move.get_by_label("移到 Project").select_option(label="Sales / 暫存")
        move.get_by_role("button", name="移動").click()
        expect(status).to_have_text("已移動")
        expect(monthly).to_have_count(0)
        expect(temp).to_contain_text("1 份報表")
        # Project 裡還有內容時刪不掉：伺服器拒絕的原因顯示在對話框上面，對話框還開著
        temp.get_by_role("button", name="「暫存」的動作").click()
        expect(items).to_have_text(["重新命名…", "移動…", "權限…", "變更擁有者…", "刪除…"])
        items.filter(has_text="刪除…").click()
        removing = page.get_by_role("dialog", name="刪除 Project")
        removing.get_by_role("button", name="刪除").click()
        expect(page.get_by_role("alert")).to_contain_text("Project 中還有內容")
        expect(removing).to_be_visible()
        removing.get_by_role("button", name="取消").click()
        expect(page.get_by_role("alert")).to_have_count(0)

        # 進到那個 Project：標題旁邊的「…」改名
        temp.get_by_role("link", name="暫存").click()
        page.wait_for_url(f"{url}/explore?project={temp_id}")
        head.get_by_role("button", name="「暫存」的動作").click()
        items.filter(has_text="重新命名…").click()
        rename = page.get_by_role("dialog", name="重新命名")
        rename.get_by_label("Project 的名稱").fill("封存")
        rename.get_by_role("button", name="確定").click()
        expect(status).to_have_text("已重新命名")
        expect(page.get_by_role("heading", level=1)).to_have_text("封存")
        expect(page).to_have_title("封存")
        # 勾選裡面的報表，用「動作」刪除
        page.get_by_label("選取 Finance Monthly").check()
        actions.click()
        items.filter(has_text="刪除…").click()
        page.get_by_role("dialog", name="刪除報表").get_by_role("button", name="刪除").click()
        expect(status).to_have_text("已刪除")
        expect(page.locator(".explore")).to_contain_text("這個 Project 裡還沒有內容。")
        assert placed() == {weekly_id: "sales"}
        # 刪除目前所在的 Project：回到上一層，訊息留在畫面上
        head.get_by_role("button", name="「封存」的動作").click()
        items.filter(has_text="刪除…").click()
        page.get_by_role("dialog", name="刪除 Project").get_by_role("button", name="刪除").click()
        page.wait_for_url(f"{url}/explore?project=sales")
        expect(status).to_have_text("已刪除")
        expect(names).to_have_count(3)
        expect(table).not_to_contain_text("封存")

        # carol（Explorer，North Weekly 的擁有者）：只有自己的報表可以勾選與管理；不能發布，所以沒有「新增」，
        # 「動作」的「移動…」不能選
        with page.expect_navigation():
            page.select_option(".userbar select", "carol")
        page.goto(f"{url}/explore?project=sales")
        # （華北裡面沒有報表了：不是管理員的人看不到空的 Project）
        expect(names).to_have_text(["North Weekly", "superstore_demo"])
        expect(page.get_by_role("button", name="新增", exact=True)).to_have_count(0)
        expect(table.locator("tbody").get_by_role("checkbox")).to_have_count(1)
        expect(head.get_by_role("button", name="的動作")).to_have_count(0)
        expect(table.get_by_role("button", name="的動作")).to_have_count(1)
        weekly = table.locator(f'tr[data-report="{weekly_id}"]')
        weekly.get_by_role("button", name="「North Weekly」的動作").click()
        expect(items.filter(has_text="重新命名…")).to_be_visible()
        expect(items.filter(has_text="移動…")).to_have_count(0)
        page.keyboard.press("Escape")
        page.get_by_label("選取 North Weekly").check()
        actions.click()
        expect(items.filter(has_text="移動…")).to_be_disabled()
        # 把報表交給別人：之後就不能管理了，勾選的欄不見了
        items.filter(has_text="變更擁有者…").click()
        owner = page.get_by_role("dialog", name="變更「North Weekly」的擁有者")
        expect(owner).to_contain_text("交給別人之後，你不再是這份報表的擁有者")
        owner.get_by_label("新的擁有者").select_option("amy")
        owner.get_by_role("button", name="變更").click()
        expect(status).to_have_text("已變更擁有者")
        expect(table.get_by_role("checkbox")).to_have_count(0)
        expect(actions).to_have_count(0)
        record = ReportStore(tmp_path / "store").get(weekly_id)
        assert record is not None and record.owner == "amy"
        browser.close()


def test_project_owner_manages_projects_on_explore(tmp_path: Path) -> None:
    """Project 的擁有者（不是站台管理員）在探索管理自己的 Project：在裡面新增 Project、設權限、移動、換擁有者、
    刪除巢狀的 Project；最上層的不能新增與刪除，移動只能移到自己負責的 Project（Tableau 的 Project 負責人）。"""
    from playwright.sync_api import expect, sync_playwright

    with (
        running_server(
            demo_fixtures(tmp_path),
            DIST,
            auth=settings(),
            usage_dir=tmp_path / "usage",
            store=ReportStore(tmp_path / "store"),
        ) as url,
        sync_playwright() as p,
    ):
        browser = p.chromium.launch()
        context = browser.new_context(
            viewport={"width": 1400, "height": 1000}, timezone_id="Asia/Taipei", locale="zh-TW"
        )
        page = context.new_page()
        api = page.request

        def sign_in(user: str) -> None:
            assert api.post(f"{url}/auth/dev", data={"username": user}).ok

        # 站台管理員準備：dan（Creator）擁有 Sales 裡的「華東」與最上層的「Lab」
        sign_in("amy")
        created = api.post(
            f"{url}/api/admin/users", data={"name": "dan", "site_role": "Creator", "groups": []}
        )
        assert created.ok, created.text()
        made: dict[str, str] = {}
        for name, parent in (("華東", "sales"), ("Lab", None)):
            project = api.post(
                f"{url}/api/admin/projects", data={"name": name, "parent": parent, "owner": "dan"}
            )
            assert project.ok, project.text()
            made[name] = project.json()["id"]
        east, lab = made["華東"], made["Lab"]
        sign_in("dan")

        def manage(project: str) -> dict[str, Any]:
            found = api.get(f"{url}/api/projects/{project}/manage")
            assert found.ok, found.text()
            return dict(found.json())

        names = page.locator(NAMES)
        items = page.get_by_role("menuitem")
        status = page.locator(".manage-messages").get_by_role("status")
        table = page.locator(".explore-table")
        head = page.locator(".explore-head")
        new = page.get_by_role("button", name="新增", exact=True)

        def row(project: str) -> Any:
            return table.locator(f'tr[data-project="{project}"]')

        # 最上層：看得到自己負責的 Project（空的也是）；最上層的 Project 不能新增，也不能刪除
        page.goto(f"{url}/explore")
        expect(names).to_have_text(["Lab", "Sales"])
        new.click()
        expect(items.filter(has_text="發布資料源…")).to_be_visible()
        expect(items.filter(has_text="Project…")).to_have_count(0)
        page.keyboard.press("Escape")
        expect(row("sales").get_by_role("button", name="的動作")).to_have_count(0)
        expect(row("sales").get_by_role("checkbox")).to_have_count(0)
        expect(row(lab).get_by_role("checkbox")).to_have_count(1)
        row(lab).get_by_role("button", name="「Lab」的動作").click()
        expect(items).to_have_text(["重新命名…", "移動…", "權限…", "變更擁有者…"])
        page.keyboard.press("Escape")

        # 別人的 Project 裡：自己的那一個才有「…」，巢狀的可以刪除
        page.goto(f"{url}/explore?project=sales")
        expect(names).to_have_text(["華東", "superstore_demo"])
        expect(head.get_by_role("button", name="的動作")).to_have_count(0)
        row(east).get_by_role("button", name="「華東」的動作").click()
        expect(items).to_have_text(["重新命名…", "移動…", "權限…", "變更擁有者…", "刪除…"])
        page.keyboard.press("Escape")

        # 進到自己的 Project：在裡面新增 Project（擁有者是自己）
        row(east).get_by_role("link", name="華東").click()
        page.wait_for_url(f"{url}/explore?project={east}")
        expect(head.locator(".content-meta")).to_have_text("擁有者dan")
        expect(page.locator(".explore")).to_contain_text("這個 Project 裡還沒有內容。")
        new.click()
        items.filter(has_text="Project…").click()
        adding = page.get_by_role("dialog", name="在「Sales / 華東」中新增 Project")
        adding.get_by_label("名稱").fill("一區")
        adding.get_by_role("button", name="確定").click()
        expect(status).to_have_text("已新增 Project「一區」")
        area = table.locator("tr[data-kind='project']", has_text="一區")
        expect(area).to_contain_text("dan")
        area_id = area.get_attribute("data-project")
        assert area_id is not None

        # 權限：鎖定（含巢狀的 Project）之後，巢狀 Project 的權限要在這裡設定
        area.get_by_role("button", name="「一區」的動作").click()
        items.filter(has_text="權限…").click()
        rules = page.get_by_role("dialog", name="「Sales / 華東 / 一區」的權限")
        expect(rules.get_by_role("navigation", name="內容的類型")).to_contain_text("Project")
        rules.get_by_label("報表的權限").select_option("LockedToProject")
        rules.get_by_role("button", name="儲存").click()
        expect(status).to_have_text("已更新權限")
        assert manage(area_id)["content_permissions"] == "LockedToProject"
        area.get_by_role("link", name="一區").click()
        page.wait_for_url(f"{url}/explore?project={area_id}")
        new.click()
        items.filter(has_text="Project…").click()
        adding = page.get_by_role("dialog", name="在「Sales / 華東 / 一區」中新增 Project")
        adding.get_by_label("名稱").fill("小組")
        adding.get_by_role("button", name="確定").click()
        expect(status).to_have_text("已新增 Project「小組」")
        team = table.locator("tr[data-kind='project']", has_text="小組")
        team_id = team.get_attribute("data-project")
        assert team_id is not None
        team.get_by_role("button", name="「小組」的動作").click()
        items.filter(has_text="權限…").click()
        managed = page.get_by_role("dialog", name="「Sales / 華東 / 一區 / 小組」的權限")
        expect(managed).to_contain_text("上層的 Project「Sales / 華東 / 一區」鎖定權限")
        expect(managed.get_by_role("button", name="儲存")).to_have_count(0)
        managed.locator(".dialog-actions").get_by_role("button", name="關閉").click()

        # 移動：只列出自己負責的 Project（不含它自己與裡面的），沒有最上層
        page.goto(f"{url}/explore?project={east}")
        area.get_by_role("button", name="「一區」的動作").click()
        items.filter(has_text="移動…").click()
        move = page.get_by_role("dialog", name="移動「一區」")
        expect(move).to_contain_text("只列出你負責的 Project。")
        target = move.get_by_label("上層 Project")
        expect(target.locator("option")).to_have_text(["Lab", "Sales / 華東"])
        expect(target).to_have_value(east)
        target.select_option(label="Lab")
        move.get_by_role("button", name="移動").click()
        expect(status).to_have_text("已移動")
        expect(area).to_have_count(0)
        assert manage(area_id)["path"] == "Lab / 一區"

        # 換擁有者：只列出可以擁有 Project 的人（bob 是 Viewer、carol 是 Explorer，不能）；交出去之後就不能管理了
        head.get_by_role("button", name="「華東」的動作").click()
        items.filter(has_text="變更擁有者…").click()
        owner = page.get_by_role("dialog", name="變更「華東」的擁有者")
        expect(owner).to_contain_text("只列出可以擁有 Project 的使用者")
        expect(owner).to_contain_text("交給別人之後，你不再是這個 Project 的擁有者")
        choice = owner.get_by_label("新的擁有者")
        expect(choice.locator("option")).to_have_text(["amy"])
        owner.get_by_role("button", name="變更").click()
        expect(status).to_have_text("已變更擁有者")
        assert manage(east) == {
            "can": dict.fromkeys(
                ("rename", "move", "owner", "permissions", "delete", "create"), False
            )
        }
        page.goto(f"{url}/explore?project=sales")
        expect(names).to_have_text(["superstore_demo"])  # 空的、不是自己負責的 Project 看不到

        # 刪除：裡面還有 Project 時刪不掉；巢狀的清空之後可以刪，刪掉目前所在的回到上一層
        page.goto(f"{url}/explore?project={area_id}")
        expect(names).to_have_text(["小組"])
        head.get_by_role("button", name="「一區」的動作").click()
        items.filter(has_text="刪除…").click()
        removing = page.get_by_role("dialog", name="刪除 Project")
        removing.get_by_role("button", name="刪除").click()
        expect(page.get_by_role("alert")).to_contain_text("Project 中還有內容")
        removing.get_by_role("button", name="取消").click()
        team.get_by_role("button", name="「小組」的動作").click()
        items.filter(has_text="刪除…").click()
        page.get_by_role("dialog", name="刪除 Project").get_by_role("button", name="刪除").click()
        expect(status).to_have_text("已刪除")
        expect(team).to_have_count(0)
        head.get_by_role("button", name="「一區」的動作").click()
        items.filter(has_text="刪除…").click()
        page.get_by_role("dialog", name="刪除 Project").get_by_role("button", name="刪除").click()
        page.wait_for_url(f"{url}/explore?project={lab}")
        expect(status).to_have_text("已刪除")
        # 最上層的 Project：沒有「刪除…」，也沒有別的地方可以移去了
        head.get_by_role("button", name="「Lab」的動作").click()
        expect(items).to_have_text(["重新命名…", "權限…", "變更擁有者…"])
        browser.close()
