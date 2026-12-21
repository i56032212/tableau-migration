"""排程管理與訂閱的端到端：管理員在站台管理中設定時區、新增排程與萃取更新、立即執行；
使用者在檢視器的工具列訂閱，在「我的訂閱」中修改與取消。

需要建置好的檢視器（web/dist）與 Playwright 的 Chromium；缺少時略過。
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from test_schedule_admin import DIRECTORY, PERMISSIONS

from tmig.access.directory import Directory
from tmig.access.permissions import Permissions
from tmig.package import write_package
from tmig.schedule.runner import Scheduler
from tmig.verify.run import ensure_data, load_fixture_ir
from tmig_service.auth import AuthSettings
from tmig_service.background import running_server
from tmig_service.schedules import FailurePolicy, ScheduleStore, StoreJobs
from tmig_service.site import SiteStore
from tmig_service.store import ReportStore

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "web" / "dist"
DEMO = ROOT / "fixtures" / "superstore_demo" / "superstore_demo.twbx"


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


def test_schedules_and_subscriptions(tmp_path: Path) -> None:
    from playwright.sync_api import expect, sync_playwright

    work = tmp_path / "demo"
    work.mkdir()
    shutil.copy(DEMO, work / "demo.twbx")
    ir = load_fixture_ir(work)
    ensure_data(work, ir)
    package = tmp_path / "demo.tmigx"
    write_package(package, ir, work)
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    directory = Directory.model_validate(
        {
            **DIRECTORY,
            "users": [
                {**u, "email": u.get("email") or f"{u['name']}@example.com"}
                for u in DIRECTORY["users"]
            ],
        }
    )
    settings = AuthSettings(
        mode="dev", directory=directory, permissions=Permissions.model_validate(PERMISSIONS)
    )
    store = ReportStore(tmp_path / "store")
    with running_server(fixtures, DIST, auth=settings, store=store) as url, sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 1000})
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option("select[aria-label='切換使用者']", "amy")
        published = page.request.post(
            f"{url}/api/reports/publish?name=Superstore&project=p-sales",
            data=package.read_bytes(),
            headers={"Content-Type": "application/vnd.tmig.tmigx"},
        )
        assert published.ok, published.text()
        report = published.json()["report"]["id"]

        # 排程：還沒有設定時區時不能新增，說明到「設定」去設定
        page.goto(f"{url}/admin/schedules")
        expect(page.get_by_role("button", name="新增排程")).to_be_disabled()
        expect(page.locator(".admin-section")).to_contain_text("到「設定」設定之後才能新增排程")
        # 設定：排程的時區、同時執行的上限與排程器的狀態
        nav = page.get_by_role("navigation", name="站台導覽")
        nav.get_by_role("link", name="設定").click()
        page.wait_for_url(f"{url}/admin/settings")
        expect(page.get_by_role("heading", level=1)).to_have_text("設定")
        page.get_by_label("排程的時區").fill("Asia/Taipei")
        page.get_by_role("button", name="儲存").click()
        expect(page.locator(".success")).to_have_text("已設定時區")
        expect(page.locator(".scheduler-status")).to_contain_text("排程器沒有在執行")
        # 啟動的做法收在「怎麼啟動排程器」裡，不直接把命令列放在畫面上
        expect(page.locator(".scheduler-status code").first).to_be_hidden()
        page.locator(".scheduler-status summary").click()
        expect(page.locator(".scheduler-status")).to_contain_text("tmig schedule serve")
        # 同時執行的工作數上限（預設 2）
        workers = page.locator(".workers-row")
        expect(workers).to_contain_text("最多 2 個工作（預設）")
        workers.get_by_role("button", name="修改").click()
        page.get_by_label("同時執行的工作數上限").fill("3")
        page.get_by_role("button", name="儲存").click()
        expect(page.locator(".success")).to_have_text("已設定同時執行的上限")
        expect(workers).to_contain_text("最多 3 個工作")
        assert ScheduleStore(tmp_path / "store").data().workers == 3
        # 排程：新增每天 6 點的萃取更新排程與每週一的訂閱排程
        nav.get_by_role("link", name="排程").click()
        page.get_by_role("button", name="新增排程").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("名稱").fill("每天 6 點")
        dialog.get_by_label("開始時間").fill("06:00")
        dialog.get_by_role("button", name="儲存").click()
        expect(page.locator("tr[data-schedule]", has_text="每天 6 點")).to_contain_text(
            "每天 06:00"
        )
        page.get_by_role("button", name="新增排程").click()
        dialog = page.get_by_role("dialog")
        dialog.get_by_label("名稱").fill("每週一早上")
        dialog.get_by_label("類型").select_option("Subscription")
        dialog.get_by_label("執行方式").select_option("Serial")
        dialog.get_by_label("頻率").select_option("weekly")
        dialog.get_by_label("開始時間").fill("08:30")
        dialog.get_by_role("button", name="儲存").click()
        monday = page.locator("tr[data-schedule]", has_text="每週一早上")
        expect(monday).to_contain_text("每週一 08:30")
        expect(monday).to_contain_text("依序")
        # 標題旁邊是排程的數量；「…」在名稱的後面一欄；點欄名排序
        expect(page.locator(".admin-count")).to_have_text("2")
        assert monday.locator("td").nth(2).get_attribute("class") == "row-actions"
        names = page.locator("tr[data-schedule] .name-link")
        expect(names).to_have_text(["每天 6 點", "每週一早上"])
        page.get_by_role("button", name="名稱").click()
        expect(names).to_have_text(["每週一早上", "每天 6 點"])
        page.get_by_role("button", name="名稱").click()

        # 工作：萃取更新、訂閱、資料警示各一個分頁；新增萃取更新、立即執行（排入佇列）
        nav.get_by_role("link", name="工作", exact=True).click()
        kinds = page.get_by_role("navigation", name="工作的類型")
        expect(kinds.get_by_role("button")).to_have_text(["萃取更新0", "訂閱0", "資料警示0"])
        page.get_by_role("button", name="新增萃取更新").click()
        page.get_by_role("dialog").get_by_role("button", name="新增").click()
        row = page.locator("tr[data-task]")
        expect(row).to_contain_text("Superstore／ds_orders")
        expect(kinds.get_by_role("button", name="萃取更新")).to_have_text("萃取更新1")
        row.get_by_role("button", name="「Superstore／ds_orders」的動作").click()
        page.get_by_role("menuitem", name="立即執行").click()
        expect(page.locator(".success")).to_contain_text("已排入佇列")
        expect(page.locator(".scheduler-status")).to_contain_text("1 個工作排隊中")
        # 勾選後用「動作」改優先順序
        page.get_by_label("選取 Superstore／ds_orders").check()
        page.get_by_role("button", name="動作", exact=True).click()
        page.get_by_role("menuitem", name="變更優先順序…").click()
        dialog = page.get_by_role("dialog", name="變更優先順序")
        dialog.get_by_role("spinbutton").fill("10")
        dialog.get_by_role("button", name="儲存").click()
        expect(page.locator(".success")).to_have_text("已更新萃取更新")
        assert ScheduleStore(tmp_path / "store").data().extract_refreshes[0].priority == 10
        # 排程：整個排程立即執行（排程上的工作都排入佇列）、停用與啟用
        nav.get_by_role("link", name="排程").click()
        daily = page.locator("tr[data-schedule]", has_text="每天 6 點")
        daily.get_by_role("button", name="「每天 6 點」的動作").click()
        page.get_by_role("menuitem", name="立即執行").click()
        expect(page.locator(".success")).to_contain_text("已把 1 個工作排入佇列")
        daily.get_by_role("button", name="「每天 6 點」的動作").click()
        page.get_by_role("menuitem", name="停用").click()
        expect(page.locator(".success")).to_have_text("已停用排程")
        expect(daily).to_contain_text("已停用")
        expect(daily).to_have_attribute("data-state", "disabled")
        page.get_by_role("button", name="全選").click()
        expect(page.locator(".selection-count")).to_have_text("已選取 2 個項目")
        page.get_by_role("button", name="動作", exact=True).click()
        page.get_by_role("menuitem", name="啟用").click()
        expect(page.locator(".success")).to_have_text("已啟用排程")
        assert {s.state for s in ScheduleStore(tmp_path / "store").data().schedules} == {"Active"}
        nav.get_by_role("link", name="工作", exact=True).click()

        # 排程器（報表庫模式）執行佇列中的工作：結果出現在工作與執行紀錄中
        root = tmp_path / "store"
        schedules = ScheduleStore(root)
        scheduler = Scheduler(
            [],
            "UTC",
            {"extract": lambda job: "已更新 ds_orders 9994 列"},
            schedules.state_dir,
            source=StoreJobs(schedules, ReportStore(root), SiteStore(root), fixtures),
            on_result=FailurePolicy(schedules, SiteStore(root)),
        )
        scheduler.beat()
        assert [r.status for r in scheduler.tick()] == ["ok", "ok"]
        page.reload()
        expect(page.locator("tr[data-task]")).to_contain_text("成功")
        expect(page.locator(".scheduler-status")).to_contain_text("排程器執行中")
        page.get_by_role("button", name="「Superstore／ds_orders」的動作").click()
        page.get_by_role("menuitem", name="紀錄").click()
        # 作業：只列這個工作（篩選面板打開著），上面是完成與失敗的數量，可以依狀態篩選
        page.wait_for_url(f"{url}/admin/jobs")
        expect(page.get_by_role("heading", level=1)).to_have_text("作業")
        expect(nav.get_by_role("link", name="作業")).to_have_attribute("aria-current", "page")
        panel = page.get_by_role("complementary", name="篩選")
        expect(panel.get_by_label("工作", exact=True)).to_have_value(
            f"extract:{ScheduleStore(tmp_path / 'store').data().extract_refreshes[0].id}"
        )
        expect(page.locator(".admin-table")).to_contain_text("已更新 ds_orders 9994 列")
        expect(page.locator(".admin-table")).to_contain_text("立即執行（amy）")
        runs = page.locator("tr[data-run]")
        expect(runs).to_have_count(2)
        expect(runs.first.locator("td").nth(0)).to_have_text("✓完成")
        expect(runs.first.locator("td").nth(1)).to_have_text("萃取更新")
        expect(runs.first.locator("td").nth(2)).to_have_text("Superstore／ds_orders")
        summary = page.locator(".job-summary")
        expect(summary.locator("[data-count=failed]")).to_have_text("失敗的作業：0")
        expect(summary.locator("[data-count=ok]")).to_have_text("完成的作業：2")
        # 預設依開始時間由新到舊；「排序依據」與欄名都可以改
        expect(page.get_by_label("排序依據")).to_have_value("started:desc")
        expect(page.get_by_role("columnheader", name="開始時間")).to_have_attribute(
            "aria-sort", "descending"
        )
        page.get_by_label("排序依據").select_option("started:asc")
        expect(page.get_by_role("columnheader", name="開始時間")).to_have_attribute(
            "aria-sort", "ascending"
        )
        panel.get_by_label("狀態").select_option("failed")
        expect(runs).to_have_count(0)
        expect(page.locator(".admin-section")).to_contain_text("沒有符合的作業。")
        panel.get_by_label("狀態").select_option("")
        # 工作類型：訂閱與資料警示還沒有執行過
        panel.get_by_label("工作的類型").select_option("other")
        expect(runs).to_have_count(0)
        # 之前的網址（站台狀態底下的背景工作）換到作業；站台狀態的「非萃取的背景工作」帶著類型過來
        page.goto(f"{url}/admin/status/runs")
        expect(page.get_by_role("heading", level=1)).to_have_text("作業")
        expect(page.locator("tr[data-run]")).to_have_count(2)
        page.goto(f"{url}/admin/status")
        page.locator(".analyses").get_by_role("link", name="非萃取的背景工作").click()
        page.wait_for_url(f"{url}/admin/jobs?type=other")
        expect(
            page.get_by_role("complementary", name="篩選").get_by_label("工作的類型")
        ).to_have_value("other")
        expect(page.locator(".admin-section")).to_contain_text("沒有符合的作業。")

        # bob 在檢視器的工具列訂閱 dashboard
        page.goto(f"{url}/")
        with page.expect_navigation():
            page.select_option(".userbar select", "bob")
        page.goto(f"{url}/w/{report}")
        page.wait_for_selector(".dashboard")
        page.get_by_role("button", name="訂閱").click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_label("排程")).to_contain_text("每週一早上")
        dialog.get_by_label("主旨").fill("每週銷售")
        dialog.get_by_label("格式").select_option("both")
        dialog.get_by_label("紙張方向").select_option("Landscape")
        dialog.get_by_role("button", name="訂閱").click()
        expect(page.locator(".toolbar .success")).to_have_text("已訂閱")
        sub = schedules.data().subscriptions[0]
        assert (sub.user, sub.view, sub.attach_pdf, sub.page_orientation) == (
            "bob",
            "銷售總覽",
            True,
            "Landscape",
        )

        # 我的訂閱：改主旨、暫停、取消訂閱
        page.goto(f"{url}/")
        page.get_by_role("button", name="我的內容").click()
        page.get_by_role("menuitem", name="我的訂閱（1）").click()
        page.wait_for_url(f"{url}/subscriptions")
        row = page.locator("tr[data-subscription]")
        expect(row).to_contain_text("每週銷售")
        expect(row).to_contain_text("圖片與 PDF")
        row.get_by_role("button", name="修改").click()
        page.get_by_role("dialog").get_by_label("主旨").fill("週報")
        page.get_by_role("dialog").get_by_role("button", name="儲存").click()
        expect(row).to_contain_text("週報")
        row.get_by_role("button", name="暫停").click()
        # 「暫停」也是按鈕的文字：等到按鈕變成「繼續」（修改完成、清單重新讀取）才檢查
        expect(row.get_by_role("button", name="繼續")).to_be_visible()
        assert schedules.data().subscriptions[0].suspended is True
        row.get_by_role("button", name="取消訂閱").click()
        page.get_by_role("dialog").get_by_role("button", name="取消訂閱").click()
        expect(page.locator("text=還沒有訂閱")).to_be_visible()
        assert schedules.data().subscriptions == []
        browser.close()
