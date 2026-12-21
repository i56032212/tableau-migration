"""首頁、探索與報表頁（端到端；版面照 Tableau Server，都在共用的外框裡）：首頁的我的最愛與最近檢視、探索依內容類型
與 Project 瀏覽、排序、搜尋（擁有者與 Project 也算）、報表頁的分頁、把整份報表加入我的最愛；報表頁的管理
（擁有者改名、設權限、排萃取更新、刪除）。

需要建置好的檢視器（web/dist）與 Playwright 的 Chromium；缺少時略過。
"""

from __future__ import annotations

import re
from pathlib import Path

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
            ["最上層的 Project（2）", "所有報表（3）", "所有檢視（15）", "所有資料源（0）"]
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

        # 探索預設列最上層的 Project（報表數含下層；沒有報表的 Project 不列），一層一層點進去
        nav.get_by_role("link", name="探索").click()
        page.wait_for_url(f"{url}/explore")
        expect(kinds).to_have_value("projects")
        expect(names).to_have_text(["Finance", "Sales"])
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
        expect(names).to_have_text(["Finance", "Sales"])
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
        expect(page.locator(".search-summary")).to_contain_text("找不到符合的報表或檢視")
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

        # bob 看不到 Finance 的報表，也就沒有 Finance 這個 Project；不是管理員，導覽列沒有管理的區域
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
        page.locator(NAMES).click()
        page.wait_for_url(f"{url}/w/superstore_demo/views")
        expect(page.get_by_role("region", name="檢視").locator("tbody tr")).to_have_count(5)
        # 沒有報表庫：沒有我的最愛的星號，也沒有管理
        expect(page.locator("button.star")).to_have_count(0)
        expect(page.get_by_role("region", name="管理")).to_have_count(0)
        page.get_by_role("navigation", name="導覽路徑").get_by_role("link", name="探索").click()
        page.wait_for_url(f"{url}/explore")
        browser.close()


def test_owner_manages_report_on_report_page(tmp_path: Path) -> None:
    """報表頁的管理：擁有者自己改名、設權限、排萃取更新（在「萃取更新」分頁）與刪除；不是擁有者的人看不到。"""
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

        # 管理員也看得到管理（可以移動）
        page.goto(f"{url}/w/{report}/views")
        manage = page.get_by_role("region", name="管理")
        expect(manage.get_by_role("button", name="移動…")).to_be_visible()

        # carol（擁有者；Explorer 不能發布，所以沒有「移動」）
        with page.expect_navigation():
            page.select_option(".userbar select", "carol")
        page.goto(f"{url}/w/{report}/views")
        expect(manage.get_by_role("button", name="重新命名…")).to_be_visible()
        expect(manage.get_by_role("button", name="變更擁有者…")).to_be_visible()
        expect(manage.get_by_role("button", name="移動…")).to_have_count(0)

        # 改名：報表頁、分頁標題與首頁跟著變
        manage.get_by_role("button", name="重新命名…").click()
        rename = page.get_by_role("dialog", name="重新命名")
        rename.get_by_label("報表的名稱").fill("華北週報")
        rename.get_by_role("button", name="確定").click()
        expect(page.get_by_role("heading", name="華北週報", level=1)).to_be_visible()
        expect(manage.get_by_role("status")).to_have_text("已重新命名")
        expect(page).to_have_title("華北週報")

        # 權限：加上一個群組的規則
        manage.get_by_role("button", name="權限…").click()
        permissions = page.get_by_role("dialog", name="「華北週報」的權限")
        permissions.get_by_label("新增對象").select_option(label="群組：Analysts")
        permissions.get_by_label("Analysts 範本").select_option("拒絕")
        permissions.get_by_role("button", name="儲存").click()
        expect(manage.get_by_role("status")).to_have_text("已更新權限")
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
        expect(manage.get_by_role("status")).to_have_text("已排入立即執行")
        rows.get_by_role("button", name="移除").click()
        page.get_by_role("dialog", name="移除萃取更新").get_by_role("button", name="移除").click()
        expect(rows).to_have_count(0)

        # 做不到的事：伺服器拒絕的原因顯示在對話框上面，對話框還開著
        assert page.request.patch(
            f"{url}/api/admin/reports/{report}", data={"owner": "amy"}
        ).ok  # 交出去之後（畫面還沒重新整理）
        manage.get_by_role("button", name="重新命名…").click()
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
        expect(manage).to_have_count(0)
        expect(tabs.get_by_role("button", name="萃取更新")).to_have_count(0)

        # 管理員刪除：回到探索，報表不在清單上
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option(".userbar select", "amy")
        page.goto(f"{url}/w/{report}/views")
        manage.get_by_role("button", name="刪除…").click()
        page.get_by_role("dialog", name="刪除報表").get_by_role("button", name="刪除").click()
        page.wait_for_url(f"{url}/explore")
        page.goto(f"{url}/explore?type=workbooks")
        expect(page.locator(NAMES)).to_have_text(["superstore_demo"])
        browser.close()
