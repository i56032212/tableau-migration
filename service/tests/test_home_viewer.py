"""首頁與報表頁（端到端）：依 Project 瀏覽、排序、報表的擁有者與修改時間、搜尋擁有者與 Project、報表頁、
把整份報表加入我的最愛與從首頁移除。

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


def test_home_projects_sorting_and_report_page(tmp_path: Path) -> None:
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

        # 全部報表：依名稱排序；每份報表有 Project、擁有者、修改時間與檢視次數
        page.goto(f"{url}/")
        names = page.locator(".workbooks .wb-name")
        expect(names).to_have_text(["Finance Monthly", "North Weekly", "superstore_demo"])
        demo = page.locator('.workbooks li[data-report="superstore_demo"] .wb-meta')
        expect(demo).to_contain_text("Project：Sales")
        expect(demo).to_contain_text("擁有者：carol")
        expect(demo).to_contain_text(re.compile(r"修改：\d{4}/\d{1,2}/\d{1,2} \d{2}:\d{2}:\d{2}"))
        expect(demo).to_contain_text("檢視 0 次")
        weekly = page.locator(f'.workbooks li[data-report="{ids["North Weekly"]}"] .wb-meta')
        expect(weekly).to_contain_text("Project：Sales / 華北")
        expect(weekly).to_contain_text("擁有者：amy")

        # 依 Project 瀏覽：最上層的 Project（報表數含下層），沒有報表的 Project 不列
        nav = page.get_by_role("navigation", name="Project")
        folders = nav.locator(".project-folder")
        expect(folders).to_have_text(["Sales（2）", "Finance（1）"])
        expect(nav.locator(".project-trail")).to_have_text("全部報表")
        folders.filter(has_text="Sales").click()
        page.wait_for_url(f"{url}/?project=sales")
        # Sales 裡直接放的報表，與下一層的 Project
        expect(names).to_have_text(["superstore_demo"])
        expect(folders).to_have_text(["華北（1）"])
        folders.filter(has_text="華北").click()
        page.wait_for_url(f"{url}/?project=north")
        expect(names).to_have_text(["North Weekly"])
        expect(folders).to_have_count(0)
        expect(nav.locator(".project-trail")).to_have_text(
            re.compile(r"全部報表\s*/\s*Sales\s*/\s*華北")
        )
        # 導覽路徑的每一層都可以點；「上一頁」回到前一層
        nav.locator(".project-trail").get_by_role("link", name="Sales").click()
        expect(names).to_have_text(["superstore_demo"])
        page.go_back()
        expect(names).to_have_text(["North Weekly"])
        nav.locator(".project-trail").get_by_role("link", name="全部報表").click()
        expect(names).to_have_count(3)
        # 報表上的 Project 也是連結
        weekly.get_by_role("link", name="Sales / 華北").click()
        expect(names).to_have_text(["North Weekly"])

        # 搜尋：找全部的報表（不限目前的 Project），擁有者與 Project 的名稱也算
        page.get_by_label("搜尋報表").fill("carol")
        expect(names).to_have_text(["superstore_demo"])
        page.get_by_label("搜尋報表").fill("華北")
        expect(names).to_have_text(["North Weekly"])
        page.get_by_label("搜尋報表").fill("")

        # 報表頁：詳細資料、檢視與資料源；導覽路徑有 Project
        page.goto(f"{url}/")
        page.locator(".workbooks .wb-name").get_by_role("link", name="North Weekly").click()
        report_url = f"{url}/w/{ids['North Weekly']}/views"
        page.wait_for_url(report_url)
        expect(page.get_by_role("heading", name="North Weekly", level=1)).to_be_visible()
        # 瀏覽器分頁的標題是這一頁的名稱
        expect(page).to_have_title("North Weekly")
        trail = page.get_by_role("navigation", name="導覽路徑")
        expect(trail).to_have_text(re.compile(r"報表\s*/\s*Sales\s*/\s*華北\s*/\s*North Weekly"))
        expect(page.locator(".report-page")).to_contain_text("第 1 版，amy 發布於")
        views = page.get_by_role("region", name="檢視")
        expect(views.get_by_role("heading")).to_have_text("檢視（5）")
        expect(views.locator("li")).to_have_count(5)
        expect(views.locator("li").first).to_contain_text("銷售總覽")
        expect(views.locator("li").first).to_contain_text("dashboard")
        expect(page.get_by_role("region", name="資料源").locator("li")).to_have_count(1)

        # 開啟檢視；檢視器標題列的報表名稱回到報表頁
        views.get_by_role("link", name="銷售總覽").click()
        page.wait_for_url(f"{url}/w/{ids['North Weekly']}/d/{BOARD}")
        page.wait_for_function(LOADED)
        expect(page).to_have_title("銷售總覽 - North Weekly")
        page.locator(".toolbar a.wb").click()
        page.wait_for_url(report_url)
        expect(page).to_have_title("North Weekly")
        expect(page.locator(".report-page .wb-meta").first).to_contain_text("檢視 1 次")

        # 把整份報表加入我的最愛；首頁上可以移除
        page.get_by_role("button", name="☆ 我的最愛").click()
        expect(page.get_by_role("button", name="★ 我的最愛")).to_be_visible()
        page.goto(f"{url}/")
        expect(page).to_have_title("Tableau 移轉檢視器")
        favorites = page.get_by_role("region", name="我的最愛")
        favorites.get_by_role("link", name="★ North Weekly").click()
        page.wait_for_url(report_url)
        page.goto(f"{url}/")
        favorites.get_by_role("button", name="從我的最愛移除 North Weekly").click()
        expect(favorites).to_have_count(0)

        # 排序：檢視次數（看過一次的排最前面）、最近修改（最後發布的排最前面）；記住選擇
        page.get_by_label("排序").select_option(label="檢視次數")
        expect(names.first).to_have_text("North Weekly")
        page.get_by_label("排序").select_option(label="最近修改")
        expect(names.first).to_have_text("Finance Monthly")
        page.get_by_label("排序").select_option(label="擁有者")
        expect(names).to_have_text(["Finance Monthly", "North Weekly", "superstore_demo"])
        page.get_by_label("排序").select_option(label="最近修改")
        page.reload()
        expect(page.get_by_label("排序")).to_have_value("modified")
        expect(names.first).to_have_text("Finance Monthly")

        # bob 看不到 Finance 的報表，也就沒有 Finance 這個 Project
        other = browser.new_context(viewport={"width": 1400, "height": 1000})
        visitor = other.new_page()
        visitor.goto(f"{url}/")
        with visitor.expect_navigation():
            visitor.select_option("select[aria-label='切換使用者']", "bob")
        expect(visitor.locator(".workbooks .wb-name")).to_have_text(
            ["North Weekly", "superstore_demo"]
        )
        expect(visitor.locator(".project-folder")).to_have_text(["Sales（2）"])
        visitor.goto(f"{url}/w/{ids['Finance Monthly']}/views")
        expect(visitor.locator(".error")).to_contain_text("找不到這份報表")
        browser.close()


def test_home_without_projects(tmp_path: Path) -> None:
    """沒有權限檔與報表庫的伺服器（tmig serve 的預設）：沒有 Project 導覽與擁有者，報表頁照樣可以開。"""
    from playwright.sync_api import expect, sync_playwright

    with running_server(demo_fixtures(tmp_path), DIST) as url, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(f"{url}/")
        expect(page.locator(".workbooks .wb-name")).to_have_text(["superstore_demo"])
        expect(page.get_by_role("navigation", name="Project")).to_have_count(0)
        meta = page.locator(".workbooks .wb-meta")
        expect(meta).to_contain_text("修改：")
        expect(meta).not_to_contain_text("擁有者")
        expect(meta).not_to_contain_text("檢視")
        page.locator(".workbooks .wb-name a").click()
        page.wait_for_url(f"{url}/w/superstore_demo/views")
        expect(page.get_by_role("region", name="檢視").locator("li")).to_have_count(5)
        # 沒有報表庫：沒有我的最愛
        expect(page.get_by_role("button", name="☆ 我的最愛")).to_have_count(0)
        page.get_by_role("navigation", name="導覽路徑").get_by_role("link", name="報表").click()
        page.wait_for_url(f"{url}/")
        browser.close()
