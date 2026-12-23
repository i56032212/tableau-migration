"""檢視器「匯出＞PDF…」的端到端：對話框選包含的範圍、縮放、紙張大小與方向，按「下載」後瀏覽器直接拿到 PDF
（Tableau Server 的 Download > PDF；不經過列印對話框），內容帶著畫面上目前的篩選。

需要建置好的檢視器（web/dist）與 Playwright 的 Chromium；缺少時略過。
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from tmig_service.background import running_server

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "web" / "dist"
BOARD = "db_ee909b0c"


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


@pytest.fixture(scope="module")
def server() -> Iterator[str]:
    with running_server(ROOT / "fixtures", DIST) as url:
        yield url


def pages_of(path: Path) -> list[tuple[tuple[float, float], str]]:
    from pypdf import PdfReader

    return [
        ((float(p.mediabox.width), float(p.mediabox.height)), " ".join(p.extract_text().split()))
        for p in PdfReader(str(path)).pages
    ]


def test_download_pdf_dialog(server: str) -> None:
    from playwright.sync_api import expect, sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1400, "height": 900}, accept_downloads=True)
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        # 網址參數的篩選（Category=Furniture）是畫面上目前的狀態：PDF 也要是篩選過的
        page.goto(f"{server}/w/superstore_demo/d/{BOARD}?Category=Furniture")
        page.wait_for_function(
            "document.querySelectorAll('.worksheet[data-loading=\"false\"]').length === 4"
        )
        # 匯出的選單：PDF… 是直接下載；列印（頁面設定、瀏覽器的列印）另外一項
        menu = page.get_by_label("匯出")
        assert menu.locator("option").all_text_contents() == [
            "匯出…",
            "圖片（PNG）",
            "資料…",
            "交叉資料表…",
            "PDF…",
            "PowerPoint",
            "列印…",
        ]
        page.evaluate(
            "() => { window.__printed = false; window.print = () => { window.__printed = true; }; }"
        )
        menu.select_option("pdf")
        dialog = page.get_by_role("dialog", name="下載 PDF")
        # 與 Tableau 的對話框相同的四項，預設是此檢視、自動、A4（Tableau 是 Letter）、直向
        expect(dialog.get_by_label("包含").locator("option")).to_have_text(
            ["此檢視", "此 dashboard 的特定工作表", "此報表的特定工作表"]
        )
        expect(dialog.get_by_label("縮放")).to_have_value("auto")
        expect(dialog.get_by_label("縮放").locator("option")).to_have_text(
            [
                "自動",
                "最多 1 頁寬",
                "最多 1 頁高",
                "25%",
                "50%",
                "60%",
                "75%",
                "80%",
                "90%",
                "100%",
                "200%",
                "400%",
            ]
        )
        expect(dialog.get_by_label("紙張大小")).to_have_value("A4")
        expect(dialog.get_by_label("方向")).to_have_value("portrait")
        expect(dialog.locator(".pdf-sheets")).to_have_count(0)
        dialog.get_by_label("方向").select_option("landscape")
        with page.expect_download() as download:
            dialog.get_by_role("button", name="下載").click()
        assert download.value.suggested_filename == "銷售總覽.pdf"
        ((size, text),) = pages_of(Path(download.value.path()))
        assert size == pytest.approx((841.9, 595.3), abs=2)
        # West 的 Furniture 銷售額：篩選過的才有這個數字
        assert "銷售總覽" in text and "252,613" in text
        expect(dialog).to_have_count(0)
        expect(page.get_by_role("status").filter(has_text="已下載：銷售總覽.pdf")).to_be_visible()
        assert page.evaluate("window.__printed") is False

        # 特定的工作表：先全選，可以清除再勾；選的工作表各自成頁接成一份。上一次選的方向記著
        menu.select_option("pdf")
        expect(dialog.get_by_label("方向")).to_have_value("landscape")
        dialog.get_by_label("包含").select_option("dashboard")
        sheets = dialog.locator(".pdf-sheets input[type=checkbox]")
        expect(sheets).to_have_count(4)
        assert sheets.evaluate_all("boxes => boxes.every(b => b.checked)")
        expect(dialog.locator(".pdf-sheets legend")).to_contain_text("（4／4）")
        dialog.get_by_role("button", name="清除").click()
        expect(dialog.get_by_role("button", name="下載")).to_be_disabled()
        dialog.get_by_label("Sales by Region").check()
        dialog.get_by_label("Sub-Category Profit").check()
        expect(dialog.locator(".pdf-sheets legend")).to_contain_text("（2／4）")
        dialog.get_by_label("縮放").select_option("width")
        with (
            page.expect_request("**/api/workbooks/superstore_demo/pdf") as sent,
            page.expect_download() as download,
        ):
            dialog.get_by_role("button", name="下載").click()
        body = json.loads(sent.value.post_data or "{}")
        assert body["views"] == ["ws_sales_by_region", "ws_sub_category_profit"]
        assert (body["scaling"], body["paper"], body["orientation"]) == ("width", "A4", "landscape")
        # 狀態只有檢視器的狀態（結構化的值）
        assert set(body["state"]) >= {"sheetFilters", "parameters", "actions", "selections"}
        assert download.value.suggested_filename == "superstore_demo.pdf"
        first, second = pages_of(Path(download.value.path()))
        assert "Sales by Region" in first[1] and "252,613" in first[1]
        assert "Sub-Category Profit" in second[1]

        # 整份報表的清單：dashboard 與每一張工作表
        menu.select_option("pdf")
        dialog.get_by_label("包含").select_option("workbook")
        expect(dialog.locator(".pdf-sheets label")).to_have_text(
            [
                "銷售總覽",
                "Sales by Region",
                "Monthly Profit",
                "Region Share by Year",
                "Sub-Category Profit",
            ]
        )
        # 伺服器產生不了時：原因顯示在對話框裡，對話框不關
        page.route(
            "**/api/workbooks/superstore_demo/pdf",
            lambda route: route.fulfill(
                status=503,
                content_type="application/json",
                body=json.dumps({"detail": "伺服器正在產生其他的 PDF，請稍後再試"}),
            ),
        )
        dialog.get_by_role("button", name="下載").click()
        expect(dialog.get_by_role("alert")).to_have_text("伺服器正在產生其他的 PDF，請稍後再試")
        expect(dialog.get_by_role("button", name="下載")).to_be_enabled()
        page.unroute("**/api/workbooks/superstore_demo/pdf")
        dialog.get_by_role("button", name="取消").click()

        # 「列印…」仍然是頁面設定
        menu.select_option("print")
        expect(page.get_by_role("dialog", name="頁面設定")).to_be_visible()
        assert errors == []
        browser.close()
