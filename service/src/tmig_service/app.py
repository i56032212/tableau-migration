"""查詢服務（F2）：FastAPI＋DuckDB，只接受篩選與參數狀態，從不接受 SQL。

    uv run tmig serve                  # 預設讀 fixtures/，http://127.0.0.1:8000

API：

- ``GET  /api/workbooks``：登入者看得到的報表（名稱、Project、擁有者、修改時間、檢視次數與各個 view）；
  ``GET /api/workbooks/{wb}/summary``：其中一份（報表頁）；``GET /api/home/projects``：這些報表所在的 Project（首頁依 Project 瀏覽）
- ``GET  /api/workbooks/{wb}/ir``：IR
- ``POST /api/workbooks/{wb}/worksheets/{ws}/render``：依篩選與參數狀態查詢，回傳 Vega-Lite 規格（資料內嵌）與結果列數
- ``POST /api/queries/{id}/cancel``：停止 render 的查詢（render 以 ``X-Tmig-Query`` 標出代號，見 tmig_service.query_stop）
- ``POST /api/workbooks/{wb}/fields/{field}/domain``：篩選器的可選值，或最小值與最大值
- ``GET  /api/workbooks/{wb}/cases``：cases.yaml 的篩選組合（已轉成篩選狀態），供檢視器切換
- ``GET  /api/tableau-view?workbook=…&view=…``：Tableau 的網址（``/views/<workbook>/<view>``）對應的報表與 view
  （見 tmig_service.tableau_links；檢視器開到 Tableau 的路徑時換到自己的網址）
- ``GET  /api/workbooks/{wb}/url-state?欄位=值``：檢視的網址參數（Tableau 的 ``?Region=West``）轉成篩選與參數狀態；
  認不得的參數略過並附原因（見 tmig.verify.cases.url_state）
- ``GET  /api/workbooks/{wb}/files/{path}``：報表的圖片（圖片區塊與圖片按鈕；.twbx 內或報表套件的 files/）
- ``GET  /api/me``：目前的登入者與身分驗證模式；``/auth/*``：登入、登出與開發模式的切換使用者
- ``POST /api/workbooks/{wb}/views/{view}/visit``：檢視器開啟一個 dashboard、工作表或 Story（使用紀錄，R1）
- ``GET  /api/usage?days=90``：每份報表與 view 的檢視次數、使用者數與最後一次檢視（有權限檔時限管理員）
- 報表庫（D0，``tmig serve --store``）：發布與版本（見 tmig_service.publishing）、桌面版登入
  （見 tmig_service.desktop_auth）；發布的報表與 fixtures 的報表一起列在 /api/workbooks

其餘路徑提供檢視器（web/dist）。

身分驗證（P2，見 tmig_service.auth）：設定之後報表的 API 都需要登入者，查詢以登入者的身分套用列層級權限；
篩選器的可選值只提供報表上有篩選控制項的欄位。權限（P3，見 tmig_service.access）：設定權限檔之後，
報表、view 與報表定義依 Tableau Server 匯出的權限開放。

萃取的資料源查詢報表目錄下的 DuckDB 檔；Live 連線依連線設定檔（環境變數 TMIG_CONNECTIONS，
預設為目前目錄的 connections.toml）連到來源資料庫，以兩段式執行（第三階段 N3、N4）。
"""

from __future__ import annotations

import datetime as dt
import gzip
import logging
import math
import mimetypes
import os
import threading
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, ValidationError

from tmig.access.permissions import ADMIN_ROLES, WorkbookEntry, decide
from tmig.catalog import Catalog, Report, workbook_url_name
from tmig.data import initial_sql
from tmig.data.cancel import QueryCancelled
from tmig.data.executor import ExecutionError, format_value
from tmig.data.runtime import DataRuntime
from tmig.data.sources import SourceConnectionError
from tmig.ir import IR, LiveConnection, Worksheet, iter_zones, save_ir, source_connections
from tmig.package import read_report_file
from tmig.planner.drill import apply_drill, drill_info
from tmig.planner.dynamic import dynamic_fields, resolve_parameters
from tmig.planner.identity import Identity, protected_fields
from tmig.planner.state import (
    QueryState,
    StateError,
    parse_key,
    relative_ranges,
    with_page_history,
    with_viewport,
)
from tmig.planner.viewsort import sort_info, with_sorts
from tmig.render.aliases import alias_key, member_aliases
from tmig.render.datasource import datasource_summary
from tmig.render.format import accept_language, display_locale, fiscal_label
from tmig.render.format import format_value as display_value
from tmig.render.missing import COLUMN_ORDER, pad_empty, pad_result
from tmig.render.notes import warnings as note_warnings
from tmig.render.vegalite import (
    after_groups,
    build_spec,
    caption,
    fiscal_starts,
    title_values,
    value_format,
    worksheet_caption,
    worksheet_title,
)
from tmig.sqlgen.dialect import underlying_query
from tmig.sqlgen.query import (
    PREVIEW_LIMIT,
    QueryError,
    custom_sql_parameters,
    domain_sql,
    empty_headers_sql,
    pane_sql,
    percentages,
    preview_sql,
    relevant_domain_sql,
    title_sql,
    totals_sql,
    visual_totals,
    worksheet_sql,
)
from tmig.story import StoryStateError, apply_story
from tmig.verify.cases import CasesError, case_state, load_cases, url_state
from tmig.verify.run import ensure_data, load_fixture_ir
from tmig_service.access import Authorizer, Grant, PermissionsSource, Rights, viewer_ir
from tmig_service.auth import Authenticator, AuthSettings, auth_router, load_auth
from tmig_service.datasources import DatasourceRecord, DatasourceStore, uses_published
from tmig_service.downloads import (
    CSV_TYPE,
    FULL_DATA_LIMIT,
    XLSX_TYPE,
    csv_bytes,
    file_name,
    summary_value,
    xlsx_bytes,
)
from tmig_service.paths import REPO_ROOT, default_web_dist
from tmig_service.query_stop import QUERY_HEADER, RunningQueries
from tmig_service.site import SiteStore, from_exports
from tmig_service.store import STORE_ENV, ReportRecord, ReportStore
from tmig_service.usage import UsageLog, Visit, summarize
from tmig_service.viewer_store import ViewerStore

IMAGE_TYPES = frozenset({".png", ".jpg", ".jpeg", ".gif", ".svg", ".bmp", ".webp"})


class DomainRequest(BaseModel):
    """worksheet：篩選控制項「只顯示相關的值」——只列出套用這張工作表上其他篩選（state 為檢視器目前的狀態）
    之後還有資料的值。"""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["values", "range"] | None = None
    worksheet: str | None = None
    state: QueryState | None = None
    scope: Literal["relevant", "context"] = "relevant"
    """context：「內容中的所有值」——只套用工作表的內容篩選。"""


logger = logging.getLogger(__name__)
DYNAMIC_TTL = 60.0
"""動態參數取值的結果快取的秒數（Tableau 在開啟報表時取值）。"""


@dataclass
class Loaded:
    directory: Path
    ir: IR
    stamp: float
    published: ReportRecord | None = None
    """報表庫的報表（發布到伺服器的）；fixtures 的報表為 None。"""

    @property
    def name(self) -> str:
        """給人看的報表名稱：發布到伺服器的報表是發布時填的名稱（站台管理中改名後是新的名稱，與
        Tableau Server 相同），不是報表檔裡的名稱；其餘是報表本身的名稱。"""
        return self.published.name if self.published is not None else self.ir.workbook.name


class Workspace:
    """fixtures 目錄：每個含 golden.ir.json（或 .twbx、.twb）的子目錄是一份報表；
    有報表庫時再加上發布的報表（目前的版本；與 fixtures 同名時以報表庫為準）。"""

    def __init__(self, fixtures: Path, store: ReportStore | None = None) -> None:
        self.fixtures = fixtures
        self.store = store
        self.datasources = DatasourceStore(store.root) if store is not None else None
        """伺服器上的 Published Data Source：報表連到它時改用它的萃取。"""
        self._cache: dict[str, Loaded] = {}
        self._lock = threading.Lock()
        self._data_ready: set[str] = set()
        self.reserved: dict[str, set[str]] = {}
        """桌面版編輯器：各份報表中刪除之後還可以復原的工作表、dashboard、Story 的 id 與名稱。之後新增的東西
        不占用它們（tmig.edit.reserving），復原時才放得回去；關閉報表時清掉。"""

    def fixture_names(self) -> list[str]:
        if not self.fixtures.is_dir():
            return []
        return sorted(
            p.name
            for p in self.fixtures.iterdir()
            if p.is_dir()
            and ((p / "golden.ir.json").is_file() or any(p.glob("*.twbx")) or any(p.glob("*.twb")))
        )

    def names(self) -> list[str]:
        found = set(self.fixture_names())
        if self.store is not None:
            found.update(self.store.ids())
        return sorted(found)

    def get(self, name: str) -> Loaded:
        record = self.store.get(name) if self.store is not None else None
        if record is not None:
            assert self.store is not None
            directory = self.store.directory(record)
            stamp = float(record.latest.version)
        else:
            if name not in self.fixture_names():
                raise HTTPException(404, f"找不到報表「{name}」")
            directory = self.fixtures / name
            golden = directory / "golden.ir.json"
            stamp = golden.stat().st_mtime if golden.is_file() else 0.0
        with self._lock:
            cached = self._cache.get(name)
            if cached is None or cached.stamp != stamp or cached.directory != directory:
                cached = Loaded(directory, load_fixture_ir(directory), stamp, record)
                self._cache[name] = cached
                self._data_ready.discard(name)
            elif cached.published is not record:
                # 同一版的報表在站台管理中改了名稱、Project、擁有者或權限：換上新的紀錄
                cached = Loaded(cached.directory, cached.ir, cached.stamp, record)
                self._cache[name] = cached
        return cached

    def save_ir(self, name: str, ir: IR) -> Loaded:
        """桌面版編輯器的變更：寫回報表目錄的 golden.ir.json，並換掉快取（之後的查詢用新的 IR）。"""
        loaded = self.get(name)
        if loaded.published is not None:
            raise HTTPException(409, "伺服器上的報表不能直接編輯")
        golden = loaded.directory / "golden.ir.json"
        save_ir(ir, golden)
        updated = Loaded(loaded.directory, ir, golden.stat().st_mtime, None)
        with self._lock:
            self._cache[name] = updated
        return updated

    def forget(self, name: str) -> None:
        """報表目錄移除後（桌面版關閉報表）丟掉快取。"""
        with self._lock:
            self._cache.pop(name, None)
            self._data_ready.discard(name)
            self.reserved.pop(name, None)

    def published(self, loaded: Loaded, datasource: str) -> DatasourceRecord | None:
        """報表的資料源連到伺服器上的 Published Data Source（萃取取自 .tdsx）時，回傳那個資料源。"""
        if self.datasources is None:
            return None
        found = next((d for d in loaded.ir.datasources if d.id == datasource), None)
        url = uses_published(found) if found is not None else None
        return self.datasources.find(url) if url else None

    def database(self, name: str, datasource: str) -> Path:
        loaded = self.get(name)
        shared = self.published(loaded, datasource)
        if shared is not None and shared.extract and self.datasources is not None:
            path = self.datasources.data_path(shared)
            if path.is_file():
                return path
        with self._lock:
            if name not in self._data_ready:
                ensure_data(loaded.directory, loaded.ir)
                self._data_ready.add(name)
        return loaded.directory / "data" / f"{datasource}.duckdb"


def open_site(store: ReportStore, authenticator: Authenticator) -> SiteStore | None:
    """報表庫的站台資料：還沒有時以身分驗證設定中 Tableau 匯出的權限與使用者目錄建立（第一次啟動）；
    都沒有時（沒有權限檔、沒有使用者目錄）不管理站台，與先前相同不限制登入的人。"""
    site = SiteStore(store.root)
    settings = authenticator.settings
    if not site.exists():
        if settings.permissions is None and settings.directory is None:
            return None
        site.initialize(
            from_exports(settings.permissions, settings.directory), actor="（第一次啟動時匯入）"
        )
    authenticator.site = site
    return site


class UnderlyingBody(BaseModel):
    """檢視資料的「完整資料」：檢視器目前的狀態與最多的列數。"""

    model_config = ConfigDict(extra="forbid")

    state: QueryState | None = None
    limit: int = PREVIEW_LIMIT


class DownloadBody(BaseModel):
    """下載：交叉資料表、摘要資料或完整資料，CSV 或 Excel。"""

    model_config = ConfigDict(extra="forbid")

    state: QueryState | None = None
    kind: Literal["crosstab", "summary", "underlying"] = "crosstab"
    format: Literal["csv", "xlsx"] = "csv"


def workspace_catalog(workspace: Workspace, site: SiteStore | None) -> Catalog:
    """排程的對象：查詢服務看得到的報表（fixtures 與報表庫；IR 用查詢服務的快取）與伺服器上的資料源。"""
    from tmig_service.schedules import datasource_reports

    linked = {w.id: w for w in site.data().workbooks} if site is not None else {}
    reports: list[Report] = []
    for name in workspace.names():
        try:
            loaded = workspace.get(name)
        except Exception:  # 解析不了的報表不能排程，其他報表照常
            continue
        record = loaded.published
        if record is not None:
            workbook = linked.get(record.tableau_workbook or "")
            reports.append(
                Report(
                    loaded.directory,
                    loaded.ir,
                    workbook.content_url if workbook is not None else None,
                    key=name,
                    owner=record.owner,
                    title=record.name,
                )
            )
        else:
            reports.append(
                Report(
                    loaded.directory,
                    loaded.ir,
                    workbook_url_name(loaded.directory),
                    key=name,
                    # 給人看的名稱是報表本身的名稱，不是目錄名稱（內部的代號）
                    title=loaded.name,
                )
            )
    sources = datasource_reports(workspace.datasources) if workspace.datasources is not None else []
    return Catalog(reports, sources)


@lru_cache(maxsize=64)
def shape_file(path: str) -> tuple[bytes, bytes] | None:
    """地圖形狀檔（tmig.geo.SHAPES 之下的 .json）的內容與 gzip 壓縮後的內容；路徑不合法時為 None。"""
    from tmig.geo import SHAPES

    target = (SHAPES / path).resolve()
    if (
        target.suffix != ".json"
        or not target.is_relative_to(SHAPES.resolve())
        or not target.is_file()
    ):
        return None
    raw = target.read_bytes()
    return raw, gzip.compress(raw, 6)


def current_user(request: Request) -> Identity | None:
    """目前請求的登入者（依 app.state.authenticator）；none 模式為 None，其他模式沒有登入時回應 401。"""
    authenticator: Authenticator = request.app.state.authenticator
    return authenticator.identity(request)


User = Annotated[Identity | None, Depends(current_user)]


def controlled_fields(ir: IR) -> set[str]:
    """報表上有篩選控制項與醒目提示控制項的欄位 id，以及工作表頁面架上的欄位（頁面控制項列出各頁）。"""
    found = {
        zone.field.field
        for dashboard in ir.dashboards
        for zone in iter_zones(dashboard.zones)
        if zone.kind in ("filter", "highlighter") and zone.field is not None
    }
    found |= {
        control.field.field
        for ws in ir.worksheets
        for control in ws.controls
        if control.kind == "filter" and control.field is not None
    }
    # 集合控制項列出集合所在維度的值
    set_fields = {
        zone.field.field
        for dashboard in ir.dashboards
        for zone in iter_zones(dashboard.zones)
        if zone.kind == "set" and zone.field is not None
    } | {
        control.field.field
        for ws in ir.worksheets
        for control in ws.controls
        if control.kind == "set" and control.field is not None
    }
    found |= {
        f.set.levels[0].field
        for ds in ir.datasources
        for f in ds.fields
        if f.id in set_fields and f.set is not None
    }
    return found | {ws.pages.field for ws in ir.worksheets if ws.pages is not None}


def story_ir(ir: IR, worksheet: str, state: QueryState) -> IR:
    """在故事點中顯示時（state.story），工作表套用故事點記下的狀態（tmig.story）。"""
    try:
        return apply_story(ir, worksheet, state.story)
    except StoryStateError as exc:
        raise HTTPException(422, str(exc)) from exc


def view_ir(ir: IR, worksheet: str, state: QueryState) -> IR:
    """檢視者看到的工作表：故事點記下的狀態、階層的切入，再套用檢視者在檢視上改的排序（state.sorts，見
    tmig.planner.viewsort；排序的可能是切入後才在架上的維度，所以在切入之後）。"""
    drilled = apply_drill(story_ir(ir, worksheet, state), worksheet, state.drill)
    return with_sorts(drilled, worksheet, state.sorts)


def viz_tooltips(ir: IR, sheet: Worksheet, grant: Grant) -> list[dict[str, Any]]:
    """工作表的工具提示中的工作表（Viz in Tooltip）：檢視器滑過標記時以標記的值查詢它們。"""
    names = {w.id: w.name for w in ir.worksheets}
    found: list[dict[str, Any]] = []
    for marks in (sheet.marks, *(p.marks for p in sheet.panes)):
        for tip in marks.tooltip_sheets:
            if any(t["worksheet"] == tip.worksheet for t in found):
                continue
            if not grant.worksheet_allowed(ir, tip.worksheet):
                continue
            found.append(
                {
                    "worksheet": tip.worksheet,
                    "name": names.get(tip.worksheet, tip.worksheet),
                    "max_width": tip.max_width,
                    "max_height": tip.max_height,
                }
            )
    return found


def create_app(
    fixtures: Path | None = None,
    web_dist: Path | None = None,
    runtime: DataRuntime | None = None,
    auth: AuthSettings | Authenticator | None = None,
    usage_dir: Path | None = None,
    routers: Sequence[APIRouter] = (),
    store: ReportStore | None = None,
) -> FastAPI:
    """auth：身分驗證的設定；省略時依環境變數 TMIG_AUTH 讀取（沒有設定時不驗證）。
    usage_dir：使用紀錄的目錄；省略時依環境變數 TMIG_USAGE_DIR，都沒有時不記錄。
    routers：額外的 API（例如桌面版的開啟與儲存），排在檢視器的頁面之前。
    store：報表庫（發布、版本與桌面版登入）；沒有時不提供這些 API（例如桌面版的本機引擎）。"""
    fixtures_dir = fixtures or REPO_ROOT / "fixtures"
    workspace = Workspace(fixtures_dir, store)
    usage_path = usage_dir or (
        Path(os.environ["TMIG_USAGE_DIR"]) if os.environ.get("TMIG_USAGE_DIR") else None
    )
    usage = UsageLog(usage_path) if usage_path is not None else None
    dist = web_dist if web_dist is not None else default_web_dist()
    data = runtime or DataRuntime()
    running = RunningQueries()
    """render 中可以停止的查詢（tmig_service.query_stop）。"""
    authenticator = auth if isinstance(auth, Authenticator) else Authenticator(auth or load_auth())
    site = open_site(store, authenticator) if store is not None else None
    permissions: PermissionsSource = (
        site.permissions if site is not None else authenticator.settings.permissions
    )
    authorizer = Authorizer(permissions)
    rights = Rights(permissions)
    viewer_store = ViewerStore(store.root) if store is not None else None
    """我的最愛、自訂檢視與留言（有報表庫時）。"""

    def require_connect(loaded: Loaded, datasources: list[str], user: Identity | None) -> None:
        """連到伺服器上的 Published Data Source 的資料源：要那個資料源的「連線」權限（與 Tableau 相同）。"""
        from tmig_service.datasource_api import may

        for datasource in datasources:
            shared = workspace.published(loaded, datasource)
            if shared is not None and not may(rights.permissions, user, shared, "Connect"):
                raise HTTPException(403, f"沒有連線到資料源「{shared.name}」的權限")

    def grant_for(loaded: Loaded, user: Identity | None) -> Grant:
        if loaded.published is not None:
            return rights.read(user, loaded.published, loaded.directory, loaded.ir)
        return authorizer.grant(user, loaded.directory, loaded.ir)

    def granted(wb: str, user: Identity | None) -> tuple[Loaded, Grant]:
        """報表與登入者的存取；沒有權限時與報表不存在相同，回應 404。動態參數以目前的資料取值。"""
        loaded = workspace.get(wb)
        grant = grant_for(loaded, user)
        if not grant.allowed:
            raise HTTPException(404, f"找不到報表「{wb}」")
        # 之後這次請求開啟的來源連線：Initial SQL 以這位登入者與這份報表代入（tmig.data.initial_sql）
        initial_sql.set_session(authenticator.sql_session(user, loaded.ir.workbook.name))
        resolved = dynamic_ir(wb, loaded, user)
        if resolved is not loaded.ir:
            loaded = Loaded(loaded.directory, resolved, loaded.stamp, loaded.published)
        return loaded, grant

    dynamic_cache: dict[tuple[Any, ...], tuple[float, IR]] = {}
    dynamic_lock = threading.Lock()

    def dynamic_ir(wb: str, loaded: Loaded, user: Identity | None) -> IR:
        """動態參數（開啟報表時取自欄位的目前值與允許值）以目前的資料取值後的 IR。

        同一份報表、同一份萃取與使用者（只有用到列層級權限的資料源才分使用者）的結果快取一分鐘；
        連線的 Initial SQL 代入後內容不同的（用到登入者時每個登入者）也各自快取。
        查詢失敗或沒有連線權限時維持存檔時的值。"""
        fields = dynamic_fields(loaded.ir)
        if not fields:
            return loaded.ir
        sources = sorted(
            d.id for d in loaded.ir.datasources if any(f.id in fields for f in d.fields)
        )
        try:
            require_connect(loaded, sources, user)
        except HTTPException:
            return loaded.ir
        stamps: list[float] = []
        sessions: list[str] = []
        personal = False
        for source in sources:
            datasource = next(d for d in loaded.ir.datasources if d.id == source)
            personal = personal or bool(protected_fields(loaded.ir, datasource))
            sessions.extend(
                initial_sql.session_key(c) for c in source_connections(datasource.connection)
            )
            if not isinstance(datasource.connection, LiveConnection):
                path = workspace.database(wb, source)
                stamps.append(path.stat().st_mtime if path.is_file() else 0.0)
        who = (
            (
                user.username,
                user.domain,
                tuple(sorted(user.groups)),
                tuple(sorted(user.attributes.items())),
            )
            if personal and user is not None
            else None
        )
        key = (wb, loaded.stamp, tuple(stamps), who, tuple(sessions))
        now = time.monotonic()
        with dynamic_lock:
            cached = dynamic_cache.get(key)
            if cached is not None and now - cached[0] < DYNAMIC_TTL:
                return cached[1]

        def run(query: Any, datasource: Any) -> Any:
            return data.run(query, datasource, lambda: workspace.database(wb, datasource.id))

        resolved, notes = resolve_parameters(loaded.ir, run, user)
        for note in notes:
            logger.info("報表 %s：%s", wb, note)
        with dynamic_lock:
            if len(dynamic_cache) > 256:
                dynamic_cache.clear()
            dynamic_cache[key] = (now, resolved)
        return resolved

    # 檢視器的「下載＞PDF」：伺服器以 Chromium 把檢視印成 PDF（tmig_service.pdf_export；第一次下載時才啟動）
    from tmig_service.pdf_export import ViewPrinter, can_print, pdf_router

    def make_renderer() -> Any:
        from tmig_service.subscriptions import Renderer

        return Renderer(fixtures_dir, authenticator.settings, dist, store, any_user=True)

    printer = (
        ViewPrinter(make_renderer)
        if can_print(authenticator.mode) and (dist / "index.html").is_file()
        else None
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        if printer is not None:
            printer.close()
        data.close()

    app = FastAPI(title="Tableau 移轉查詢服務", version="0.1.0", lifespan=lifespan)
    app.state.authenticator = authenticator
    app.state.workspace = workspace
    app.state.runtime = data
    app.state.printer = printer
    app.include_router(auth_router(authenticator))
    if printer is not None:

        def pdf_granted(wb: str, user: Identity | None) -> tuple[IR, Grant, str]:
            loaded, grant = granted(wb, user)
            return loaded.ir, grant, loaded.name

        app.include_router(pdf_router(printer, authenticator, pdf_granted))
    for router in routers:
        app.include_router(router)
    if store is not None:
        from tmig_service.desktop_auth import TokenStore, desktop_auth_router
        from tmig_service.publishing import publishing_router

        authenticator.tokens = TokenStore(store.root / "desktop-tokens.json")
        app.include_router(desktop_auth_router(authenticator, authenticator.tokens))

        def loaded_ir(report_id: str) -> tuple[Path, IR]:
            loaded = workspace.get(report_id)
            return loaded.directory, loaded.ir

        app.include_router(
            publishing_router(
                store, rights, data, loaded_ir, workspace.names, authenticator.identity
            )
        )

        def viewer_granted(wb: str, user: Identity | None) -> tuple[IR, Grant, str | None]:
            """報表、登入者的權限與報表的擁有者（報表庫的報表，或 Tableau 匯出的權限中的擁有者）。
            報表的名稱是給人看的名稱（發布的報表是發布時填的名稱；我的最愛等列出報表時用它）。"""
            loaded, grant = granted(wb, user)
            owner = loaded.published.owner if loaded.published is not None else None
            if owner is None and authorizer.permissions is not None:
                entry = authorizer.entry(loaded.directory, loaded.ir)
                owner = entry.owner if entry is not None else None
            ir = loaded.ir
            if loaded.name != ir.workbook.name:
                named = ir.workbook.model_copy(update={"name": loaded.name})
                ir = ir.model_copy(update={"workbook": named})
            return ir, grant, owner

        def manages(user: Identity, report_id: str) -> bool:
            """站台管理員、報表的擁有者，或報表所在 Project（與上層）的擁有者與 Project Leader。"""
            if (user.site_role or "") in ADMIN_ROLES:
                return True
            try:
                loaded = workspace.get(report_id)
            except HTTPException:
                return False
            name = user.username.casefold()
            record = loaded.published
            if record is not None:
                if record.owner.casefold() == name:
                    return True
                project: str | None = record.project
            else:
                entry = (
                    authorizer.entry(loaded.directory, loaded.ir)
                    if authorizer.permissions is not None
                    else None
                )
                if entry is None:
                    return False
                if (entry.owner or "").casefold() == name:
                    return True
                project = entry.project
            permissions = rights.permissions
            if project is None or permissions is None:
                return False
            return any(
                (p.owner or "").casefold() == name or decide(p.rules, user, "ProjectLeader")
                for p in permissions.ancestors(project)
            )

        from tmig_service.datasource_api import datasource_router

        def used_by(content_url: str, user: Identity | None) -> list[dict[str, Any]]:
            """用到某個 Published Data Source 的報表（登入者看得到的）。"""
            found: list[dict[str, Any]] = []
            for name in workspace.names():
                try:
                    loaded, _ = granted(name, user)
                except Exception:
                    continue
                if any(
                    (uses_published(d) or "").casefold() == content_url.casefold()
                    for d in loaded.ir.datasources
                ):
                    found.append({"id": name, "name": loaded.name})
            return found

        def can_publish(user: Identity | None, project: str) -> tuple[bool, str | None]:
            access = rights.publish(user, project)
            return access.allowed, access.reason

        assert workspace.datasources is not None
        app.include_router(
            datasource_router(
                workspace.datasources,
                site,
                lambda: rights.permissions,
                authenticator.identity,
                used_by,
                can_publish,
                store.root / "uploads",
            )
        )
        if viewer_store is not None:
            from tmig_service.viewer_api import viewer_router

            app.include_router(viewer_router(viewer_store, authenticator.identity, viewer_granted))
        if site is not None:
            from tmig_service.admin import admin_router
            from tmig_service.schedule_api import schedule_router
            from tmig_service.schedules import ScheduleStore

            def report_access(report: str, user: Identity) -> Grant | None:
                """某人對某份報表的權限（訂閱者要能檢視訂閱的報表）；報表不存在時為 None。"""
                try:
                    loaded = workspace.get(report)
                except HTTPException:
                    return None
                return grant_for(loaded, user)

            def source_access(user: Identity, datasource: str) -> bool | None:
                """某人能不能替伺服器上的資料源排萃取更新（站台管理員、資料源的擁有者、所在 Project 的
                負責人）；資料源不存在或這個人看不到時為 None。"""
                from tmig_service import datasource_api

                sources = workspace.datasources
                record = sources.get(datasource) if sources is not None else None
                if record is None or not datasource_api.may(
                    rights.permissions, user, record, "Read"
                ):
                    return None
                return datasource_api.manages(rights.permissions, user, record)

            from tmig_service.alert_api import alert_router
            from tmig_service.alerts import AlertStore

            def alert_measures(
                report: str, worksheet: str, state: dict[str, Any], user: Identity
            ) -> list[dict[str, Any]]:
                """工作表中可以設定警示的量值（數字的量值欄）與目前的範圍。"""
                try:
                    query_state = QueryState.model_validate(state) if state else None
                except ValidationError as exc:
                    raise HTTPException(422, f"篩選的狀態不正確：{exc}") from exc
                result = render(report, worksheet, user, query_state)
                table = result.get("table") or {}
                found: list[dict[str, Any]] = []
                for i, (key, header, role) in enumerate(
                    zip(
                        table.get("keys", []),
                        table.get("headers", []),
                        table.get("roles", []),
                        strict=False,
                    )
                ):
                    if role != "measure":
                        continue
                    values: list[float] = []
                    for row in table.get("raw", []):
                        try:
                            values.append(float(row[i]))
                        except (TypeError, ValueError):
                            continue
                    if values:
                        found.append(
                            {"key": key, "name": header, "min": min(values), "max": max(values)}
                        )
                return found

            def has_extract(report: str) -> bool:
                """報表有沒有萃取型的資料源（有才能排萃取更新；IR 用查詢服務的快取）。"""
                from tmig.ir import has_local_data

                try:
                    loaded = workspace.get(report)
                except Exception:  # 解析不了的報表不能排程
                    return False
                return any(has_local_data(ds.connection) for ds in loaded.ir.datasources)

            app.include_router(
                admin_router(
                    site,
                    store,
                    rights,
                    authenticator.identity,
                    workspace.datasources,
                    has_extract,
                )
            )
            app.include_router(
                alert_router(
                    AlertStore(store.root),
                    ScheduleStore(store.root),
                    site,
                    authenticator.identity,
                    viewer_granted,
                    alert_measures,
                    manages,
                    lambda: workspace_catalog(workspace, site),
                )
            )
            app.include_router(
                schedule_router(
                    ScheduleStore(store.root),
                    site,
                    store,
                    rights,
                    authenticator.identity,
                    lambda: workspace_catalog(workspace, site),
                    report_access,
                    source_access,
                )
            )

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/api/geo/{version}/{path:path}")
    def geo_shape(version: str, path: str, request: Request) -> Response:
        """地圖的形狀與底圖（TopoJSON，平台內建的公開地理資料，不需登入）：網址含資料的版本，
        瀏覽器可以長期快取；支援 gzip 時回傳壓縮過的內容。"""
        content = shape_file(path)
        if content is None:
            raise HTTPException(404, f"找不到地圖形狀「{path}」")
        raw, packed = content
        headers = {
            "Cache-Control": "public, max-age=31536000, immutable",
            "Vary": "Accept-Encoding",
        }
        if "gzip" in request.headers.get("accept-encoding", ""):
            headers["Content-Encoding"] = "gzip"
            return Response(packed, media_type="application/json", headers=headers)
        return Response(raw, media_type="application/json", headers=headers)

    @app.post("/api/workbooks/{wb}/views/{view_id}/visit", status_code=204)
    def visit(wb: str, view_id: str, user: User) -> Response:
        """檢視器開啟一個 dashboard、工作表或 Story（切換故事點不算）；使用者取自登入者，
        沒有權限的檢視回應 404 不記錄。"""
        loaded, grant = granted(wb, user)
        ir = loaded.ir
        board = next((d for d in ir.dashboards if d.id == view_id), None)
        sheet = next((w for w in ir.worksheets if w.id == view_id), None)
        story = next((s for s in ir.stories if s.id == view_id), None)
        if board is not None and (
            grant.dashboard_allowed(board.name) or board.id in grant.story_dashboards(ir)
        ):
            name, kind = board.name, "dashboard"
        elif sheet is not None and grant.worksheet_allowed(ir, sheet.id):
            name, kind = sheet.name, "worksheet"
        elif story is not None and grant.story_allowed(story.name):
            name, kind = story.name, "story"
        else:
            raise HTTPException(404, f"找不到 view「{view_id}」")
        if usage is not None:
            usage.record(
                Visit(
                    time=dt.datetime.now(dt.UTC),
                    user=user.username if user is not None else None,
                    workbook=wb,
                    workbook_name=loaded.name,
                    view=name,
                    view_id=view_id,
                    kind=kind,  # type: ignore[arg-type]
                )
            )
            with visit_lock:
                if visit_cache:
                    counts = visit_cache[0][1]
                    counts[wb] = counts.get(wb, 0) + 1
        return Response(status_code=204)

    VISIT_DAYS = 90
    visit_cache: list[tuple[float, dict[str, int]]] = []
    visit_lock = threading.Lock()

    def visit_counts() -> dict[str, int] | None:
        """最近 90 天每份報表的檢視次數（首頁的排序與報表頁；Tableau 的內容清單也顯示檢視次數）；沒有使用紀錄時
        None。讀一次使用紀錄後記在記憶體裡十分鐘，期間新的檢視直接加上去（見 visit）。"""
        if usage is None:
            return None
        with visit_lock:
            now = time.monotonic()
            if visit_cache and now - visit_cache[0][0] < 600:
                return dict(visit_cache[0][1])
            since = dt.datetime.now(dt.UTC) - dt.timedelta(days=VISIT_DAYS)
            counts: dict[str, int] = {}
            for item in usage.visits(since):
                counts[item.workbook] = counts.get(item.workbook, 0) + 1
            visit_cache[:] = [(now, counts)]
            return dict(counts)

    @app.get("/api/usage")
    def usage_summary(user: User, days: int = 90) -> dict[str, Any]:
        """期間內每份報表與 view 的使用量（沒有檢視的報表也列出）；有權限檔時只有管理員可以看。"""
        if authorizer.permissions is not None and (
            user is None or (user.site_role or "") not in ADMIN_ROLES
        ):
            raise HTTPException(403, "使用紀錄只有管理員可以看")
        if days < 1:
            raise HTTPException(422, "days 至少為 1")
        since = dt.datetime.now(dt.UTC) - dt.timedelta(days=days)
        names = {name: workspace.get(name).name for name in workspace.names()}
        visits = usage.visits(since) if usage is not None else iter(())
        return {
            "since": since.isoformat(),
            "recording": usage is not None,
            "workbooks": [u.to_dict() for u in summarize(visits, names)],
        }

    def tableau_entry(loaded: Loaded) -> WorkbookEntry | None:
        """報表在權限檔（Tableau Server 的匯出，或報表庫自己的權限）中的那一筆；沒有權限檔的 fixtures 報表為 None。"""
        if loaded.published is not None:
            return rights.entry(loaded.published)
        if authorizer.permissions is not None:
            return authorizer.entry(loaded.directory, loaded.ir)
        return None

    def summary_of(
        name: str,
        loaded: Loaded,
        grant: Grant,
        user: Identity | None,
        counts: dict[str, int] | None,
    ) -> dict[str, Any]:
        """報表清單的一筆：名稱、Project、擁有者、修改時間、檢視次數與登入者看得到的 view。"""
        ir = loaded.ir
        record = loaded.published
        entry = tableau_entry(loaded)
        project = entry.project if entry is not None else None
        modified: str | None = None
        if record is not None:
            modified = record.latest.published_at
        elif loaded.stamp:
            modified = dt.datetime.fromtimestamp(loaded.stamp, dt.UTC).isoformat(timespec="seconds")
        return {
            "id": name,
            "published": None
            if record is None
            else {
                "project": record.project,
                "project_name": rights.project_path(record.project),
                "version": record.latest.version,
                "published_at": record.latest.published_at,
                "publisher": record.latest.publisher,
                "can_download": rights.download(user, record).allowed,
                "can_overwrite": rights.overwrite(user, record).allowed,
            },
            "workbook": ir.workbook.id,
            "name": loaded.name,
            "project": project,
            "project_name": rights.project_path(project) if project else None,
            "owner": entry.owner if entry is not None else None,
            "modified_at": modified,
            "visits": counts.get(name, 0) if counts is not None else None,
            "dashboards": [
                {"id": d.id, "name": d.name}
                for d in ir.dashboards
                if grant.dashboard_allowed(d.name)
            ],
            "worksheets": [
                {"id": w.id, "name": w.name, "hidden": w.hidden}
                for w in ir.worksheets
                if grant.worksheet_allowed(ir, w.id)
            ],
            "stories": [
                {"id": s.id, "name": s.name} for s in ir.stories if grant.story_allowed(s.name)
            ],
            "unsupported": len(ir.unsupported),
        }

    @app.get("/api/workbooks")
    def workbooks(user: User) -> list[dict[str, Any]]:
        result = []
        counts = visit_counts()
        for name in workspace.names():
            loaded = workspace.get(name)
            grant = grant_for(loaded, user)
            if not grant.allowed:
                continue
            result.append(summary_of(name, loaded, grant, user, counts))
        return result

    @app.get("/api/workbooks/{wb}/summary")
    def workbook_summary(wb: str, user: User) -> dict[str, Any]:
        """報表頁：這份報表在清單上的那一筆（名稱、Project、擁有者、修改時間、檢視次數、看得到的 view）。"""
        loaded, grant = granted(wb, user)
        return summary_of(wb, loaded, grant, user, visit_counts())

    @app.get("/api/home/projects")
    def home_projects(user: User) -> list[dict[str, Any]]:
        """探索依 Project 瀏覽（發布用的 Project 清單是 /api/projects，見 tmig_service.publishing）：登入者看得到的
        報表與資料源所在的 Project 與它們的上層（上層在前），附擁有者。站台管理員看得到全部的 Project，Project 的
        負責人（擁有者與 Project Leader）看得到自己負責的——沒有內容的也要能管理；其他人看不到沒有內容的
        Project（Tableau 依 Project 本身的權限列出，這裡沒有另外判斷 Project 的檢視權限）。"""
        everything = user is not None and (user.site_role or "") in ADMIN_ROLES
        used: set[str] = set()
        permissions = rights.permissions
        if user is not None and permissions is not None and not everything:
            used.update(p.id for p in permissions.projects if permissions.leads(user, p.id))
        for name in workspace.names():
            loaded = workspace.get(name)
            if not grant_for(loaded, user).allowed:
                continue
            entry = tableau_entry(loaded)
            if entry is not None and entry.project:
                used.add(entry.project)
        if workspace.datasources is not None and not everything:
            from tmig_service.datasource_api import may

            used.update(
                record.project
                for record in workspace.datasources.records()
                if may(permissions, user, record, "Read")
            )
        known = {p.id: p for p in rights.projects()}
        shown: set[str] = set(known) if everything else set()
        for project_id in used:
            current = known.get(project_id)
            while current is not None and current.id not in shown:
                shown.add(current.id)
                current = known.get(current.parent or "")
        return [
            {
                "id": p.id,
                "name": p.name,
                "parent": p.parent if p.parent in shown else None,
                "path": rights.project_path(p.id),
                "owner": p.owner,
            }
            for p in rights.projects()
            if p.id in shown
        ]

    @app.get("/api/tableau-view")
    def tableau_view(workbook: str, user: User, view: str | None = None) -> dict[str, Any]:
        """Tableau 的網址（``/views/<workbook>/<view>``）對應的報表與 view：移轉之前留在信件與入口網站裡的
        連結，換到這裡的網址。只在登入者看得到的報表與 view 中找；找不到報表時 404。找到報表但找不到 view 時
        kind、id 為 None（檢視器說明並給報表的連結，不自己換到別的 view）。

        matched、view_matched：exported 是依 Tableau Server 匯出的網址名稱，name 是依名稱推定的
        （見 tmig_service.tableau_links）。"""
        from tmig_service import tableau_links

        reports: list[
            tuple[tuple[str, Loaded, Grant, WorkbookEntry | None], tableau_links.Named]
        ] = []
        for name in workspace.names():
            loaded = workspace.get(name)
            grant = grant_for(loaded, user)
            if not grant.allowed:
                continue
            entry = tableau_entry(loaded)
            known = tableau_links.named(
                [
                    entry.content_url if entry is not None else None,
                    workbook_url_name(loaded.directory),
                ],
                [name, loaded.name, loaded.ir.workbook.name],
            )
            reports.append(((name, loaded, grant, entry), known))
        found = tableau_links.find(reports, workbook)
        if found is None:
            raise HTTPException(404, f"找不到 Tableau 的 workbook「{workbook}」對應的報表")
        (name, loaded, grant, entry), matched = found
        result: dict[str, Any] = {
            "workbook": name,
            "name": loaded.name,
            "matched": matched,
            "kind": None,
            "id": None,
            "view_name": None,
            "view_matched": None,
        }
        if not view:
            return result
        ir = loaded.ir
        exported: dict[str, list[str]] = {}
        for item in entry.views if entry is not None else []:
            if item.view_url_name:
                exported.setdefault(item.name, []).append(item.view_url_name)
        by_sheet: dict[str, str] = {}
        cases_path = loaded.directory / "cases.yaml"
        if cases_path.is_file():
            try:
                by_sheet = {s.worksheet: s.view for s in load_cases(cases_path).sheets}
            except CasesError:
                by_sheet = {}
        views: list[tuple[tuple[str, str, str], tableau_links.Named]] = []
        for board in ir.dashboards:
            if grant.dashboard_allowed(board.name):
                views.append(
                    (
                        ("d", board.id, board.name),
                        tableau_links.named(exported.get(board.name, []), [board.name]),
                    )
                )
        for sheet in ir.worksheets:
            if grant.worksheet_allowed(ir, sheet.id):
                views.append(
                    (
                        ("s", sheet.id, sheet.name),
                        tableau_links.named(
                            [*exported.get(sheet.name, []), by_sheet.get(sheet.id)], [sheet.name]
                        ),
                    )
                )
        for story in ir.stories:
            if grant.story_allowed(story.name):
                views.append(
                    (
                        ("story", story.id, story.name),
                        tableau_links.named(exported.get(story.name, []), [story.name]),
                    )
                )
        target = tableau_links.find(views, view)
        if target is not None:
            (kind, view_id, view_name), view_matched = target
            result.update(kind=kind, id=view_id, view_name=view_name, view_matched=view_matched)
        return result

    @app.get("/api/workbooks/{wb}/ir")
    def workbook_ir(wb: str, user: User) -> dict[str, Any]:
        """檢視器用的報表定義。報表的名稱是給人看的名稱（發布的報表是發布時填的名稱，見 Loaded.name）：
        檢視器的標題列顯示它；報表庫中存的 IR 不變。"""
        loaded, grant = granted(wb, user)
        data = viewer_ir(loaded.ir, grant)
        data["workbook"]["name"] = loaded.name
        return data

    @app.get("/api/workbooks/{wb}/cases")
    def cases(wb: str, user: User) -> list[dict[str, Any]]:
        loaded, _ = granted(wb, user)
        path = loaded.directory / "cases.yaml"
        if not path.is_file():
            return []
        try:
            spec = load_cases(path)
            return [
                {
                    "name": case.name,
                    "note": case.note,
                    "url_params": case.url_params,
                    "state": case_state(loaded.ir, case, spec.as_of()).model_dump(mode="json"),
                }
                for case in spec.cases
            ]
        except CasesError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.get("/api/workbooks/{wb}/url-state")
    def workbook_url_state(wb: str, user: User, request: Request) -> dict[str, Any]:
        """檢視的網址參數（Tableau 的 ``?Region=West&YEAR(Order Date)=2024``）→ 篩選與參數狀態：檢視器
        開啟帶參數的網址時以它當作起始的狀態，既有的 Tableau 連結移轉後照樣篩選。認不得的參數（不是這份
        報表的欄位或參數、值的型別不對）略過，列在 ignored；以冒號開頭的選項與檢視器自己的選項不算。

        狀態與篩選控制項送出的相同，查詢時照樣檢查：列層級權限的欄位不接受（tmig.planner.state.apply_state）。
        """
        loaded, _ = granted(wb, user)
        result = url_state(loaded.ir, request.query_params.multi_items())
        return {
            "state": result.state.model_dump(mode="json"),
            "applied": result.applied,
            "ignored": [{"name": name, "reason": reason} for name, reason in result.ignored],
        }

    def as_of(directory: Path) -> str | None:
        """相對日期篩選的預設基準日：cases.yaml 的 today 或抓取預期結果的日期（與計算比對相同）。"""
        path = directory / "cases.yaml"
        if not path.is_file():
            return None
        try:
            return load_cases(path).as_of()
        except CasesError:
            return None

    @app.get("/api/workbooks/{wb}/files/{path:path}")
    def package_file(wb: str, path: str, user: User) -> Response:
        """報表的圖片：.twbx 內或報表套件解開的 files/；只提供圖片，路徑須與封裝內的檔名完全相同
        （反斜線視為斜線）。"""
        loaded, _ = granted(wb, user)
        if Path(path).suffix.lower() not in IMAGE_TYPES:
            raise HTTPException(404, "只提供圖片檔")
        content = read_report_file(loaded.directory, path)
        if content is None:
            raise HTTPException(404, f"找不到檔案「{path}」")
        media = mimetypes.guess_type(path)[0] or "application/octet-stream"
        # 報表內的 SVG 可能含指令碼：直接開啟時也不執行
        headers = {
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'",
            "X-Content-Type-Options": "nosniff",
        }
        return Response(content, media_type=media, headers=headers)

    @app.post("/api/workbooks/{wb}/worksheets/{ws}/render")
    def render_view(
        wb: str, ws: str, user: User, request: Request, state: QueryState | None = None
    ) -> dict[str, Any]:
        """檢視器與編輯器要的圖表：日期的寫法依瀏覽器的語言（Accept-Language；與 Tableau 的活頁簿
        地區設定是「自動」時相同，目前只有繁體中文不同，見 tmig.render.format.LOCALES）。
        X-Tmig-Query：查詢的代號，可以以 POST /api/queries/{代號}/cancel 停止（停止時回應 409）。"""
        with (
            display_locale(accept_language(request.headers.get("accept-language"))),
            running.track(user, request.headers.get(QUERY_HEADER)),
        ):
            try:
                return render(wb, ws, user, state)
            except QueryCancelled as exc:
                raise HTTPException(409, "已停止查詢") from exc

    @app.post("/api/queries/{query_id}/cancel", status_code=204)
    def cancel_query(query_id: str, user: User) -> Response:
        """停止 render 的查詢（檢視上「更新中」的停止）：正在執行的中斷，還沒開始的不再執行。只能停止
        自己的查詢；代號不存在（已經結束）時也回應 204。"""
        running.stop(user, query_id)
        return Response(status_code=204)

    def render(
        wb: str, ws: str, user: User, state: QueryState | None = None, summary: bool = False
    ) -> dict[str, Any]:
        """summary：下載摘要資料用——table.raw 的浮點數去掉加總留下的尾數（tmig_service.downloads 的
        summary_value）；其餘（檢視器、比對）是完整精度。"""
        loaded, grant = granted(wb, user)
        ir = loaded.ir
        if not grant.worksheet_allowed(ir, ws):
            raise HTTPException(404, f"找不到工作表「{ws}」")
        state = state or QueryState()
        if state.today is None:
            state = state.model_copy(update={"today": as_of(loaded.directory)})
        # 故事點中顯示：套用故事點記下的排序、欄列架、註解、座標軸與地圖的範圍
        ir = story_ir(ir, ws, state)
        target = next((w for w in ir.worksheets if w.id == ws), None)
        # 階層的切入：以切入後的欄、列架查詢與繪製；切入的控制項依存檔的工作表
        drill = drill_info(ir, target, state.drill) if target is not None else []
        tooltip_sheets = viz_tooltips(ir, target, grant) if target is not None else []
        ir = with_sorts(apply_drill(ir, ws, state.drill), ws, state.sorts)
        # 檢視上的排序圖示：切入之後的欄、列架上可以排序的座標軸與欄位標籤，以及目前的排序
        drilled = next((w for w in ir.worksheets if w.id == ws), None)
        sorting = sort_info(ir, drilled) if drilled is not None else None
        # 地圖平移、縮放後的顯示範圍（只影響繪製）
        ir = with_viewport(ir, ws, state.viewport)
        if target is not None and target.pages is not None and target.page_history is not None:
            # 頁面的顯示歷程：頁面欄位依序的值決定目前這一頁之前是哪幾頁；查不到時只顯示目前這一頁
            source = next(d for d in ir.datasources if d.id == target.datasource)
            try:
                found = data.run_sql(
                    domain_sql(ir, source.id, target.pages, "values", user),
                    source,
                    lambda: workspace.database(wb, source.id),
                    custom_sql_parameters(ir),
                )
                ir = with_page_history(ir, ws, state, [_json(r[0]) for r in found.rows])
            except (QueryError, SourceConnectionError, ExecutionError):
                pass
        empty = {
            "worksheet": ws,
            "name": target.name if target else ws,
            "title": target.name if target else ws,
            "rows": 0,
            "spec": None,
            "unsupported": None,
            "notes": [],
            "warnings": [],
        }
        if target is not None and not [
            *target.rows,
            *target.columns,
            *target.marks.uses(),
            *(u for pane in target.panes for u in pane.marks.uses()),
        ]:
            # 空白的工作表（例如編輯器中剛新增的）：與 Tableau 相同什麼都不畫
            return empty
        try:
            query = worksheet_sql(ir, ws, state, user)
        except StateError as exc:
            raise HTTPException(422, str(exc)) from exc
        except QueryError as exc:
            if exc.unsupported:
                # 名稱與標題照樣附上：檢視器的標題是工作表的名稱，不是它的 id
                return {**empty, "unsupported": str(exc)}
            raise HTTPException(422, str(exc)) from exc
        if not query.columns:
            # 沒有任何欄位要查詢（例如只有 Measure Names、還沒有量值）
            return empty
        sheet = next(w for w in ir.worksheets if w.id == query.worksheet)
        datasource = next(d for d in ir.datasources if d.id == sheet.datasource)
        require_connect(loaded, [sheet.datasource], user)

        def database() -> Path:
            return workspace.database(wb, sheet.datasource)

        # 詳細程度較粗的標記卡（例如甜甜圈中間的合計）各自查詢，只用於圖表；查不了時以工作表的資料呈現
        notes: list[str] = []
        try:
            pane_queries = pane_sql(ir, sheet.id, query, state, user)
        except QueryError as exc:
            pane_queries = {}
            notes.append(f"各標記卡無法另外查詢，以工作表的詳細程度呈現：{exc}")
        try:
            # 總計（Grand Total）與標題中的欄位值（例如 KPI 卡標題中的合計）也是報表上的數字：
            # 算不出來時整張工作表列為不支援，不默默省略
            result = data.run(query, datasource, database)
            # 與量值篩選一起使用時，總計只合計通過篩選的標記（以工作表的結果限定）
            total_queries = totals_sql(ir, sheet.id, query, state, user, result)
            # 與量值篩選一起使用時，標題中的值只計算通過篩選的標記（以工作表的結果限定）
            title_queries = title_sql(ir, sheet.id, query, state, user, result)
            panes = {
                i: (q.columns, data.run(q, datasource, database)) for i, q in pane_queries.items()
            }
            totals = [(t, data.run(t.query, datasource, database)) for t in total_queries]
            totals = visual_totals(sheet, query, result, totals)
            if sheet.percentages is not None:
                # 百分比（分析＞百分比）：量值換成占範圍合計的比例（合計另外查詢）
                result, totals = percentages(
                    ir,
                    sheet.id,
                    query,
                    result,
                    totals,
                    lambda q: data.run(q, datasource, database),
                    state,
                    user,
                )
                if panes:
                    panes = {}
                    notes.append("使用百分比時，各標記卡一律以工作表的詳細程度呈現")
            title_fields: dict[str, str] = {}
            if title_queries is not None:
                measures = title_queries.measures
                title_fields = title_values(
                    ir,
                    sheet,
                    title_queries,
                    data.run(measures, datasource, database) if measures is not None else None,
                    {
                        key: data.run(q, datasource, database)
                        for key, q in title_queries.dimensions.items()
                    },
                    (query.columns, result),
                )
        except QueryError as exc:
            # 總計尚不支援的寫法，或 Live 連線下推的 SQL 轉不成來源資料庫的方言
            if not exc.unsupported:
                raise HTTPException(422, str(exc)) from exc
            return {
                "worksheet": sheet.id,
                "name": sheet.name,
                "title": worksheet_title(ir, sheet, query.state.parameters),
                "rows": 0,
                "spec": None,
                "unsupported": str(exc),
                "notes": notes,
                "warnings": note_warnings(notes),
            }
        except SourceConnectionError as exc:
            raise HTTPException(503, str(exc)) from exc
        except ExecutionError as exc:
            raise HTTPException(500, str(exc)) from exc
        rendered_notes: list[str] = []
        # 顯示遺漏的值：圖表與資料表用同一份補好的結果
        result = pad_result(ir, sheet, query.columns, result, query.state.parameters)
        # 表格版面的「顯示空的列／欄」：這一架的成員組合另外查詢，補上沒有標記的
        roles = {c.key: c.role for c in query.columns}
        for shelf in sheet.show_empty:
            try:
                headers = empty_headers_sql(ir, sheet.id, shelf, state, user)
                if headers is None:
                    continue
                found = data.run(headers, datasource, database)
            except (QueryError, ExecutionError, SourceConnectionError) as exc:
                # 附註顯示給使用者：查詢的原因以畫面上的名稱寫（見 tmig.sqlgen.query 的 pill）；資料庫
                # 執行時的錯誤訊息裡是 SQL 的內部欄名（sum(f_x)），不寫進附註
                reason = "查詢執行失敗" if isinstance(exc, ExecutionError) else str(exc)
                rendered_notes.append(
                    f"顯示空的{'列' if shelf == 'rows' else '欄'}：查不到成員（{reason}）"
                )
                continue
            keys = [c.key for c in headers.columns if c.role == "dimension"]
            at = [found.columns.index(key) for key in keys]
            leading = shelf == "rows" or COLUMN_ORDER not in result.columns
            result = pad_empty(
                result, keys, [tuple(row[i] for i in at) for row in found.rows], roles, leading
            )
        rendered = build_spec(
            ir,
            sheet.id,
            query.columns,
            result,
            query.state.parameters,
            panes or None,
            totals or None,
        )
        rendered.notes.extend([*notes, *rendered_notes])
        if query.analytics is not None:
            # 叢集與預測在查詢之後計算：估計不了時的說明（例如資料不足以預測）
            rendered.notes.extend(query.analytics.notes)
        fields = {f.id: f for ds in ir.datasources for f in ds.fields}
        # 空間資料（形狀的 WKT）不放進資料表（地圖上已畫出，文字很長）
        shown = [
            c
            for c in query.columns
            if c.role != "sort" and c.use is not None and c.datatype != "spatial"
        ]
        index = {key: i for i, key in enumerate(result.columns)}
        starts = fiscal_starts(ir)
        # 成員別名：資料表與圖表相同，顯示別名
        aliases = {
            c.key: member_aliases(fields[c.use.field], c.use)
            for c in shown
            if c.use is not None and c.role == "dimension"
        }

        def cells(row: Any, positions: dict[str, int], labels: dict[str, str]) -> list[str]:
            out: list[str] = []
            for column in shown:
                assert column.use is not None
                if column.key in labels:
                    out.append(labels[column.key])
                    continue
                value = row[positions[column.key]] if column.key in positions else None
                use = column.use
                alias = aliases.get(column.key, {}).get(alias_key(value))
                fy = (
                    fiscal_label(value, use.date.kind, use.date.unit, starts.get(use.field, 1))
                    if use.date is not None
                    else None
                )
                if alias is not None:
                    out.append(alias)
                elif fy is not None:
                    # 會計年度的年、季：與 Tableau 相同加上 FY
                    out.append(fy)
                elif use.date is not None and use.date.kind == "part" and value is not None:
                    out.append(str(value))
                elif value is None and column.role == "measure" and sheet.null_text is not None:
                    out.append(sheet.null_text)  # 特殊值的文字
                else:
                    trunc = use.date.unit if use.date is not None else None
                    fmt = value_format(sheet, fields[use.field], use)
                    out.append(display_value(value, column.datatype, fmt, trunc))
            return out

        table_rows = [cells(row, index, {}) for row in result.rows]
        raw_value = summary_value if summary else format_value
        # 與圖表相同：各架的小計緊接在它的組之後，總計與交叉處在最後
        for total, total_result in totals:
            positions = {key: i for i, key in enumerate(total_result.columns)}
            labels = {key: total.label(key) for key in total.dropped}
            added = [cells(row, positions, labels) for row in total_result.rows]
            if total.group is None:
                table_rows += added
                continue
            at = [i for i, c in enumerate(shown) if c.key in total.group]
            table_rows = after_groups(table_rows, added, lambda r, at=at: tuple(r[i] for i in at))
        return {
            "worksheet": sheet.id,
            "name": sheet.name,
            "title": worksheet_title(ir, sheet, query.state.parameters, title_fields),
            # 說明的文字一律附上：單獨檢視依工作表的設定顯示，dashboard 的區塊各自決定
            "caption": worksheet_caption(ir, sheet, query.state.parameters, force=True),
            "caption_shown": sheet.caption_shown,
            "summary_shown": sheet.summary_shown,
            "rows": rendered.rows,
            "mark": rendered.mark,
            "spec": rendered.spec,
            "unsupported": rendered.unsupported,
            # 畫圖的附註：全部（編輯器列出來）；warnings 是其中「作者要的東西沒有畫出來、算不出來或畫得不同」
            # 的那些，檢視器在工作表上標示（單純的說明不標示，見 tmig.render.notes）
            "notes": rendered.notes,
            "warnings": note_warnings(rendered.notes),
            "applied": query.state.applied,
            "skipped": query.state.skipped,
            "drill": drill,
            "sorting": sorting,
            # 相對日期篩選實際的日期範圍（篩選卡上顯示）
            "relative_dates": relative_ranges(ir, sheet, state),
            "tooltip_sheets": tooltip_sheets,
            # 叢集與預測的模型摘要（編輯器的「描述叢集」「描述預測」）；趨勢線的在 spec.usermeta.trends
            "describe": _plain(query.analytics.details) if query.analytics is not None else {},
            "table": {
                "keys": [c.key for c in shown],
                "headers": [caption(fields[c.use.field], c.use, sheet) for c in shown if c.use],
                "rows": table_rows,
                "raw": [[raw_value(row[index[c.key]]) for c in shown] for row in result.rows],
                "roles": [c.role for c in shown],
            },
        }

    @app.get("/api/workbooks/{wb}/access")
    def workbook_access(wb: str, user: User) -> dict[str, bool]:
        """檢視器上依權限顯示的功能：下載圖片／PDF、資料與交叉資料表、完整資料、報表、自訂檢視與留言。
        export_pdf：伺服器可以直接產生 PDF（桌面版的本機引擎不行，PDF 走列印）。"""
        _, grant = granted(wb, user)
        return {
            "export_image": grant.can("ExportImage"),
            "export_pdf": printer is not None and grant.can("ExportImage"),
            "export_data": grant.can("ExportData"),
            "underlying_data": grant.can("ViewUnderlyingData"),
            "download_workbook": grant.can("ExportXml"),
            "share_view": grant.can("ShareView"),
            "view_comments": grant.can("ViewComments"),
            "add_comment": grant.can("AddComment"),
            "store": viewer_store is not None and user is not None,
        }

    def underlying_rows(
        loaded: Loaded,
        wb: str,
        ws: str,
        state: QueryState | None,
        user: Identity | None,
        limit: int,
    ) -> tuple[list[str], list[list[Any]], bool]:
        """工作表的完整資料：前 limit 列與是否還有更多。"""
        state = state or QueryState()
        if state.today is None:
            state = state.model_copy(update={"today": as_of(loaded.directory)})
        ir = view_ir(loaded.ir, ws, state)
        try:
            query = underlying_query(worksheet_sql(ir, ws, state, user), limit + 1)
        except StateError as exc:
            raise HTTPException(422, str(exc)) from exc
        except QueryError as exc:
            raise HTTPException(422, str(exc)) from exc
        sheet = next(w for w in ir.worksheets if w.id == query.worksheet)
        datasource = next(d for d in ir.datasources if d.id == sheet.datasource)
        require_connect(loaded, [sheet.datasource], user)
        try:
            result = data.run(query, datasource, lambda: workspace.database(wb, sheet.datasource))
        except QueryError as exc:
            raise HTTPException(422, str(exc)) from exc
        except SourceConnectionError as exc:
            raise HTTPException(503, str(exc)) from exc
        except ExecutionError as exc:
            raise HTTPException(500, str(exc)) from exc
        keep = [i for i, name in enumerate(result.columns) if not name.startswith("__")]
        rows = [[row[i] for i in keep] for row in result.rows[:limit]]
        return [result.columns[i] for i in keep], rows, len(result.rows) > limit

    @app.post("/api/workbooks/{wb}/worksheets/{ws}/underlying")
    def underlying(wb: str, ws: str, body: UnderlyingBody, user: User) -> dict[str, Any]:
        """檢視資料的「完整資料」：工作表的基礎資料列（要「檢視基礎資料」的權限）。"""
        loaded, grant = granted(wb, user)
        if not grant.worksheet_allowed(loaded.ir, ws) or not any(
            w.id == ws for w in loaded.ir.worksheets
        ):
            raise HTTPException(404, f"找不到工作表「{ws}」")
        if not grant.can("ViewUnderlyingData"):
            raise HTTPException(403, "沒有檢視完整資料的權限（檢視基礎資料）")
        limit = max(1, min(body.limit, 100_000))
        columns, rows, truncated = underlying_rows(loaded, wb, ws, body.state, user, limit)
        return {
            "columns": columns,
            "rows": [[_cell(v) for v in row] for row in rows],
            "truncated": truncated,
            "limit": limit,
        }

    @app.post("/api/workbooks/{wb}/worksheets/{ws}/download")
    def download(wb: str, ws: str, body: DownloadBody, user: User) -> Response:
        """下載交叉資料表（Excel、CSV）、摘要資料或完整資料（tmig_service.downloads）。"""
        loaded, grant = granted(wb, user)
        sheet = next((w for w in loaded.ir.worksheets if w.id == ws), None)
        if sheet is None or not grant.worksheet_allowed(loaded.ir, ws):
            raise HTTPException(404, f"找不到工作表「{ws}」")
        if body.kind == "underlying":
            if not grant.can("ViewUnderlyingData"):
                raise HTTPException(403, "沒有下載完整資料的權限（檢視基礎資料）")
            headers, rows, _ = underlying_rows(loaded, wb, ws, body.state, user, FULL_DATA_LIMIT)
        else:
            if not grant.can("ExportData"):
                raise HTTPException(403, "沒有下載資料的權限（下載摘要資料）")
            result = render(wb, ws, user, body.state, summary=body.kind == "summary")
            table = result.get("table")
            if result.get("unsupported") or not table:
                raise HTTPException(422, "這張工作表沒有可以下載的資料")
            headers = list(table["headers"])
            rows = table["rows"] if body.kind == "crosstab" else table["raw"]
        if body.format == "xlsx":
            content, media = xlsx_bytes(sheet.name, headers, rows), XLSX_TYPE
        else:
            content, media = csv_bytes(headers, rows), CSV_TYPE
        return Response(
            content,
            media_type=media,
            headers={"Content-Disposition": file_name(sheet.name, f".{body.format}")},
        )

    @app.get("/api/recents")
    def recents(user: User, limit: int = 12) -> list[dict[str, Any]]:
        """最近檢視：登入者 90 天內開啟過的 view（依使用紀錄，最新的在前；沒有權限了的不列出）。"""
        if usage is None or user is None:
            raise HTTPException(404, "沒有使用紀錄")
        since = dt.datetime.now(dt.UTC) - dt.timedelta(days=90)
        latest: dict[tuple[str, str], Visit] = {}
        for visit in usage.visits(since):
            if not visit.view_id or (visit.user or "").casefold() != user.username.casefold():
                continue
            key = (visit.workbook, visit.view_id)
            if key not in latest or visit.time > latest[key].time:
                latest[key] = visit
        result: list[dict[str, Any]] = []
        for visit in sorted(latest.values(), key=lambda v: v.time, reverse=True):
            try:
                loaded, _ = granted(visit.workbook, user)
            except HTTPException:
                continue
            result.append(
                {
                    "report": visit.workbook,
                    "view": visit.view_id,
                    "view_name": visit.view,
                    "report_name": loaded.name,
                    "kind": visit.kind,
                    "time": visit.time.isoformat(),
                }
            )
            if len(result) >= max(1, min(limit, 50)):
                break
        return result

    @app.get("/api/workbooks/{wb}/datasources")
    def datasources(wb: str, user: User) -> list[dict[str, Any]]:
        """資料源分頁：連線、資料表與關聯、欄位與資料源篩選（與完整的報表定義相同要下載 workbook
        的權限）。"""
        loaded, grant = granted(wb, user)
        if not grant.full_definition:
            raise HTTPException(403, "沒有檢視資料源的權限（需要「下載 workbook」的權限）")
        return [datasource_summary(ds, loaded.ir.parameters) for ds in loaded.ir.datasources]

    @app.get("/api/workbooks/{wb}/datasources/{ds}/preview")
    def datasource_preview(
        wb: str, ds: str, user: User, table: str | None = None, limit: int = PREVIEW_LIMIT
    ) -> dict[str, Any]:
        """資料源分頁的資料預覽：前 limit 列原始資料（套用資料源篩選與列層級權限）；萃取另外回傳
        篩選後的總列數。要下載 workbook 與檢視基礎資料的權限。"""
        loaded, grant = granted(wb, user)
        if not (grant.full_definition and grant.underlying_data):
            raise HTTPException(
                403, "沒有檢視資料源資料的權限（需要「下載 workbook」與「檢視基礎資料」的權限）"
            )
        ir = loaded.ir
        datasource = next((d for d in ir.datasources if d.id == ds), None)
        if datasource is None:
            raise HTTPException(404, f"找不到資料源「{ds}」")
        limit = max(1, min(limit, PREVIEW_LIMIT))
        require_connect(loaded, [ds], user)

        def database() -> Path:
            return workspace.database(wb, ds)

        try:
            preview = preview_sql(ir, ds, table, limit, user)
            parameters = custom_sql_parameters(ir)
            result = data.run_sql(preview.sql, datasource, database, parameters)
            total: int | None = None
            if datasource.connection.kind in ("extract", "file"):
                counted = data.run_sql(preview.count_sql, datasource, database, parameters)
                total = int(counted.rows[0][0]) if counted.rows else 0
        except QueryError as exc:
            raise HTTPException(422, str(exc)) from exc
        except SourceConnectionError as exc:
            raise HTTPException(503, str(exc)) from exc
        except ExecutionError as exc:
            raise HTTPException(500, str(exc)) from exc
        return {
            "datasource": ds,
            "table": preview.table,
            "columns": [asdict(c) for c in preview.columns],
            "rows": [[_cell(v) for v in row] for row in result.rows],
            "total": total,
            "limit": limit,
        }

    @app.post("/api/workbooks/{wb}/fields/{field}/domain")
    def domain(
        wb: str,
        field: str,
        user: User,
        request: Annotated[DomainRequest | None, Body()] = None,
    ) -> dict[str, Any]:
        loaded, grant = granted(wb, user)
        ir = loaded.ir
        try:
            use = parse_key(field)
        except StateError as exc:
            raise HTTPException(422, str(exc)) from exc
        ds = next((d for d in ir.datasources if any(f.id == use.field for f in d.fields)), None)
        if ds is None:
            raise HTTPException(404, f"找不到欄位「{use.field}」")
        if use.field not in controlled_fields(ir):
            # 與 Tableau 相同，只有放了篩選控制項的欄位會列出可選值（避免列舉其他欄位的值）
            raise HTTPException(403, f"欄位「{use.field}」在報表上沒有篩選控制項")
        data_field = next(f for f in ds.fields if f.id == use.field)
        kind: Literal["values", "range"]
        if request is not None and request.kind is not None:
            kind = request.kind
        elif (use.date is None and data_field.datatype in ("date", "datetime")) or (
            use.date is None
            and data_field.role == "measure"
            and data_field.datatype in ("integer", "real")
        ):
            kind = "range"
        else:
            kind = "values"
        require_connect(loaded, [ds.id], user)
        relevant = request.worksheet if request is not None and kind == "values" else None
        if relevant is not None:
            # 只顯示相關的值：以工作表上其他的篩選查詢這個欄位的值
            sheet = next((w for w in ir.worksheets if relevant in (w.id, w.name)), None)
            if sheet is None or not grant.worksheet_allowed(ir, sheet.id):
                raise HTTPException(404, f"找不到工作表「{relevant}」")
            assert request is not None
            try:
                query = relevant_domain_sql(
                    ir, sheet.id, use, request.state, user, request.scope == "context"
                )
                source = next(d for d in ir.datasources if d.id == sheet.datasource)
                found = data.run(query, source, lambda: workspace.database(wb, sheet.datasource))
            except StateError as exc:
                raise HTTPException(422, str(exc)) from exc
            except QueryError as exc:
                raise HTTPException(422, str(exc)) from exc
            except SourceConnectionError as exc:
                raise HTTPException(503, str(exc)) from exc
            except ExecutionError as exc:
                raise HTTPException(500, str(exc)) from exc
            return {"kind": "values", "values": [_json(r[0]) for r in found.rows]}
        try:
            sql = domain_sql(ir, ds.id, use, kind, user)
            result = data.run_sql(
                sql, ds, lambda: workspace.database(wb, ds.id), custom_sql_parameters(ir)
            )
        except QueryError as exc:
            raise HTTPException(422, str(exc)) from exc
        except SourceConnectionError as exc:
            raise HTTPException(503, str(exc)) from exc
        except ExecutionError as exc:
            raise HTTPException(500, str(exc)) from exc
        if kind == "range":
            low, high = result.rows[0] if result.rows else (None, None)
            return {"kind": "range", "min": _json(low), "max": _json(high)}
        return {"kind": "values", "values": [_json(r[0]) for r in result.rows]}

    if dist.is_dir():
        index_html = dist / "index.html"

        # 檢視器的頁面每次都重新向伺服器要（no-cache；index.html 只有幾百個位元組）：沒有這個標頭時瀏覽器會
        # 自己估一段時間不問，伺服器升級之後還拿舊的 index.html 去找已經不在的資產。資產（assets/）的檔名帶
        # 內容的雜湊，內容不會變，可以長期快取；找不到時回 404，不回 index.html（否則舊頁面把它當成程式載入）
        revalidate = {"Cache-Control": "no-cache"}
        forever = {"Cache-Control": "public, max-age=31536000, immutable"}

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str) -> FileResponse:
            if path.startswith("api/"):
                raise HTTPException(404, "找不到 API")
            hashed = path.startswith("assets/")
            target = (dist / path).resolve()
            if path and target.is_file() and dist.resolve() in target.parents:
                return FileResponse(target, headers=forever if hashed else revalidate)
            if hashed:
                raise HTTPException(404, "找不到檔案")
            return FileResponse(index_html, headers=revalidate)

    return app


def _cell(value: Any) -> Any:
    """預覽的一格：無限大與 NaN 不是合法的 JSON，以 Null 表示；其餘同 _json。"""
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return _json(value)


def _plain(value: Any) -> Any:
    """巢狀的摘要資料 → 合法的 JSON：無限大與 NaN 為 Null，日期為 ISO 格式的字串。"""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return _cell(value)


def _json(value: Any) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    isoformat = getattr(value, "isoformat", None)
    if isoformat is not None:
        return isoformat()
    return float(value)


def serve(
    fixtures: Path,
    host: str = "127.0.0.1",
    port: int = 8000,
    web_dist: Path | None = None,
    auth: Path | None = None,
    usage_dir: Path | None = None,
    store: Path | None = None,
) -> None:
    """auth：身分驗證設定檔；省略時讀環境變數 TMIG_AUTH。usage_dir：使用紀錄的目錄（預設為報表目錄旁的 usage）。
    store：報表庫（發布的報表與每一版）；省略時讀環境變數 TMIG_STORE，都沒有時為報表目錄旁的 store。"""
    import sys

    import uvicorn

    settings = load_auth(auth)
    if settings.mode == "none":
        print(
            "注意：未設定身分驗證（TMIG_AUTH），只適合本機檢視；用到使用者函式的報表無法查詢",
            file=sys.stderr,
        )
    elif settings.mode == "dev":
        print("注意：開發模式，任何人都可以切換成任何使用者，不可用於正式環境", file=sys.stderr)
    # 不依 X-Forwarded-For 改寫來源位址：反向代理模式以實際連線的位址判斷是否信任
    usage = usage_dir or (
        Path(os.environ["TMIG_USAGE_DIR"])
        if os.environ.get("TMIG_USAGE_DIR")
        else fixtures.resolve().parent / "usage"
    )
    store_root = store or (
        Path(os.environ[STORE_ENV])
        if os.environ.get(STORE_ENV)
        else fixtures.resolve().parent / "store"
    )
    uvicorn.run(
        create_app(
            fixtures, web_dist, auth=settings, usage_dir=usage, store=ReportStore(store_root)
        ),
        host=host,
        port=port,
        proxy_headers=False,
    )
