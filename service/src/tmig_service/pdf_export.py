"""檢視器的「下載＞PDF」：伺服器把檢視印成 PDF，瀏覽器直接下載（Tableau Server 的 Download > PDF）。

- ``POST /api/workbooks/{wb}/pdf``：內容是要印的 view（dashboard、工作表或 Story 的 id，可以多個，依序接成一份）、
  檢視器目前的狀態（篩選、參數、選取…，與分享連結記下的相同）、紙張、方向與縮放；回應是 PDF 檔

做法與訂閱的 PDF 相同（tmig_service.subscriptions 的 Renderer）：只在本機啟動一個查詢服務，以登入者的身分用
Chromium 開啟檢視器、套用「頁面設定」的列印樣式之後印成 PDF。所以：

- 權限照套：要「下載圖片／PDF」（ExportImage）的能力，每個 view 都要看得到；資料以登入者的身分查詢，列層級
  權限與檢視器裡看到的相同
- 狀態只是檢視器的狀態（結構化的值，不帶公式與 SQL），由內部的檢視器照平常的方式送給查詢服務檢查
- 單獨的工作表印整張（在區塊內捲動時看不到的列也印，分頁）；dashboard 與 Story 縮放成一張
- Chromium 第一次下載時才啟動，之後留著；同時產生的數量有上限，超過的等候

縮放（Tableau 對話框的 Scaling）：auto 自動——dashboard 與 Story 縮到一頁之內，工作表照原尺寸分頁（填滿區塊的
縮到紙張之內）；width 最多 1 頁寬、height 最多 1 頁高（只縮小不放大）；percent 指定的比例。
"""

from __future__ import annotations

import importlib.util
import json
import threading
from collections.abc import Callable
from typing import Any, Literal, Protocol
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field

from tmig.ir import IR
from tmig.planner.identity import Identity
from tmig_service.access import Grant
from tmig_service.auth import Authenticator, SessionUser
from tmig_service.downloads import file_name

MAX_VIEWS = 50
"""一次最多印幾個 view。"""
MAX_STATE = 512 * 1024
"""檢視狀態最大的大小（JSON 的字元數）。"""
CONCURRENT = 2
"""同時產生幾份 PDF（每一份用一個 Chromium）。"""
WAIT_SECONDS = 120
"""等候空位最久多久（秒）。"""
MANY_PAGES = 50
"""「最多 1 頁寬／高」另一個方向不限頁數：以「適合於」的頁數表示。"""
SERVER_MODES = frozenset({"none", "dev", "proxy", "oidc"})
"""提供下載 PDF 的身分驗證模式：桌面版的本機引擎沒有 Chromium；internal 是產生檔案用的內部服務自己。"""

Paper = Literal["A3", "A4", "A5", "Letter", "Legal", "Tabloid"]


class PdfBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    views: list[str] = Field(min_length=1, max_length=MAX_VIEWS)
    """dashboard、工作表或 Story 的 id，依這個順序印。"""
    state: dict[str, Any] | None = None
    """檢視器的狀態；沒有時是報表原本的檢視。"""
    paper: Paper = "A4"
    orientation: Literal["portrait", "landscape"] = "portrait"
    scaling: Literal["auto", "width", "height", "percent"] = "auto"
    percent: int = Field(default=100, ge=10, le=400)


class PdfError(RuntimeError):
    """產生不了 PDF；status 是回應的 HTTP 狀態。"""

    def __init__(self, message: str, status: int = 500) -> None:
        super().__init__(message)
        self.status = status


class Rendering(Protocol):
    """tmig_service.subscriptions.Renderer 用到的部分。"""

    def render(
        self,
        user: str | SessionUser | None,
        views: list[tuple[str, str]],
        *,
        png: bool = ...,
        pdf: bool = ...,
        paper: str | None = ...,
        landscape: bool = ...,
        state: dict[str, Any] | None = ...,
        setup: Callable[[str], dict[str, Any]] | None = ...,
    ) -> list[Any]: ...

    def close(self) -> None: ...


def page_setup(scaling: str, percent: int, path: str) -> dict[str, Any]:
    """對話框的縮放 → 檢視器「頁面設定」的項目（web/src/PageSetup.tsx）。path：view 在檢視器裡的路徑。"""
    if scaling == "width":
        return {"scaling": "fit", "across": 1, "down": MANY_PAGES}
    if scaling == "height":
        return {"scaling": "fit", "across": MANY_PAGES, "down": 1}
    if scaling == "percent":
        return {"scaling": "percent", "percent": percent}
    # 自動：單獨的工作表照原尺寸分頁，dashboard 與 Story 縮到一頁之內
    return {"scaling": "auto" if "/s/" in path else "page"}


def view_paths(ir: IR, grant: Grant, wb: str, views: list[str]) -> list[tuple[str, str]]:
    """要印的 view →（名稱, 檢視器裡的路徑）；不存在或沒有權限看的 view 回應 404。"""
    base = f"/w/{quote(wb, safe='')}"
    stories = grant.story_dashboards(ir)
    found: list[tuple[str, str]] = []
    for view in views:
        board = next((d for d in ir.dashboards if d.id == view), None)
        sheet = next((w for w in ir.worksheets if w.id == view), None)
        story = next((s for s in ir.stories if s.id == view), None)
        if board is not None and (grant.dashboard_allowed(board.name) or board.id in stories):
            found.append((board.name, f"{base}/d/{quote(board.id, safe='')}"))
        elif sheet is not None and grant.worksheet_allowed(ir, sheet.id):
            found.append((sheet.name, f"{base}/s/{quote(sheet.id, safe='')}"))
        elif story is not None and grant.story_allowed(story.name):
            found.append((story.name, f"{base}/story/{quote(story.id, safe='')}"))
        else:
            raise HTTPException(404, f"找不到 view「{view}」")
    return found


def session_user(authenticator: Authenticator, identity: Identity) -> SessionUser:
    """登入者 → 內部服務的工作階段：帳號（同名的使用者在多個網域時帶網域），不在目錄裡的人另外帶群組與名稱。"""
    login = identity.username
    directory = authenticator.directory()
    if (
        directory is not None
        and identity.domain
        and directory.find(login) is None
        and directory.find(f"{identity.domain}\\{login}") is not None
    ):
        login = f"{identity.domain}\\{login}"
    return SessionUser(login=login, groups=list(identity.groups), name=identity.full_name)


class ViewPrinter:
    """查詢服務裡產生 PDF 的 Renderer：第一次用到時才建立（啟動內部的查詢服務與 Chromium），close() 關閉。"""

    def __init__(self, make: Callable[[], Rendering], concurrent: int = CONCURRENT) -> None:
        self._make = make
        self._lock = threading.Lock()
        self._renderer: Rendering | None = None
        self._slots = threading.BoundedSemaphore(concurrent)
        self.wait_seconds: float = WAIT_SECONDS

    def renderer(self) -> Rendering:
        with self._lock:
            if self._renderer is None:
                self._renderer = self._make()
            return self._renderer

    def print(
        self,
        user: SessionUser | None,
        views: list[tuple[str, str]],
        body: PdfBody,
    ) -> bytes:
        from tmig_service.subscriptions import SubscriptionError, merge_pdfs

        if not self._slots.acquire(timeout=self.wait_seconds):
            raise PdfError("伺服器正在產生其他的 PDF，請稍後再試", 503)
        try:
            rendered = self.renderer().render(
                user,
                views,
                png=False,
                pdf=True,
                paper=body.paper,
                landscape=body.orientation == "landscape",
                state=body.state,
                setup=lambda path: page_setup(body.scaling, body.percent, path),
            )
        except SubscriptionError as exc:
            raise PdfError(str(exc), 422) from exc
        except Exception as exc:
            raise PdfError(f"無法產生 PDF：{type(exc).__name__}：{exc}", 503) from exc
        finally:
            self._slots.release()
        parts = [r.pdf for r in rendered if r.pdf is not None]
        if not parts:
            raise PdfError("沒有產生 PDF")
        return parts[0] if len(parts) == 1 else merge_pdfs(parts)

    def close(self) -> None:
        with self._lock:
            renderer, self._renderer = self._renderer, None
        if renderer is not None:
            renderer.close()


def can_print(mode: str) -> bool:
    """這個查詢服務能不能產生 PDF：伺服器的模式，而且裝了 Playwright（桌面版的本機引擎沒有）。Chromium 本身
    有沒有裝要到啟動時才知道（沒有時那一次下載回應 503）。"""
    return mode in SERVER_MODES and importlib.util.find_spec("playwright") is not None


def pdf_router(
    printer: ViewPrinter,
    authenticator: Authenticator,
    granted: Callable[[str, Identity | None], tuple[IR, Grant, str]],
) -> APIRouter:
    """granted：報表的 IR、登入者的權限與報表的名稱；沒有權限時與報表不存在相同，回應 404。"""
    router = APIRouter()

    @router.post("/api/workbooks/{wb}/pdf")
    def download_pdf(wb: str, body: PdfBody, request: Request) -> Response:
        user = authenticator.identity(request)
        ir, grant, title = granted(wb, user)
        if not grant.can("ExportImage"):
            raise HTTPException(403, "沒有下載圖片／PDF 的權限")
        if len(set(body.views)) != len(body.views):
            raise HTTPException(422, "同一個 view 只能列一次")
        if body.state is not None and len(json.dumps(body.state)) > MAX_STATE:
            raise HTTPException(413, "檢視的狀態太大")
        views = view_paths(ir, grant, wb, body.views)
        try:
            pdf = printer.print(
                session_user(authenticator, user) if user is not None else None, views, body
            )
        except PdfError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        # 一個 view：檔名是它的名稱；多個：報表的名稱
        name = views[0][0] if len(views) == 1 else title
        return Response(
            pdf,
            media_type="application/pdf",
            headers={"Content-Disposition": file_name(name, ".pdf"), "Cache-Control": "no-store"},
        )

    return router


__all__ = [
    "PdfBody",
    "PdfError",
    "ViewPrinter",
    "can_print",
    "page_setup",
    "pdf_router",
    "session_user",
    "view_paths",
]
