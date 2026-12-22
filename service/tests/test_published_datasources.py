"""伺服器上的 Published Data Source：發布 .tdsx（新版本）、權限（檢視、連線、下載）、報表改用伺服器上的萃取、
萃取更新一次所有報表都看到新的資料。"""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import duckdb
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmig.access.directory import Directory
from tmig.access.permissions import Permissions
from tmig.catalog import Catalog
from tmig.parser.published import merge_published
from tmig.schedule.model import ScheduleFile
from tmig.schedule.runner import Job, Scheduler, once_job, plan_jobs
from tmig.verify.run import ensure_data, load_fixture_ir
from tmig_service.app import create_app
from tmig_service.auth import AuthSettings
from tmig_service.datasources import DatasourceStore, uses_published
from tmig_service.schedules import FailurePolicy, ScheduleStore, StoreJobs, store_reports
from tmig_service.site import SiteStore
from tmig_service.store import ReportStore

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "kernel"))
from tests.parser import builder as b  # noqa: E402  # pyright: ignore[reportMissingImports]
from tests.parser.test_published import (  # noqa: E402  # pyright: ignore[reportMissingImports]
    make_hyper,
    sheet,
    sqlproxy_datasource,
    tds,
    write_tdsx,
)

DIRECTORY = {
    "users": [
        {"name": "amy", "site_role": "SiteAdministratorCreator", "groups": ["All Users"]},
        {"name": "bob", "site_role": "Viewer", "groups": ["All Users"]},
        {"name": "carol", "site_role": "Creator", "groups": ["All Users", "Analysts"]},
    ]
}
PERMISSIONS = {
    "projects": [
        {
            "id": "default",
            "name": "預設",
            "rules": [
                {
                    "grantee": {"kind": "group", "name": "Analysts"},
                    "capabilities": {"Read": "Allow", "Write": "Allow"},
                }
            ],
        }
    ],
    "workbooks": [
        {
            "id": "w1",
            "name": "report",
            "content_url": "report",
            "project": "default",
            "rules": [
                {
                    "grantee": {"kind": "group", "name": "All Users"},
                    "capabilities": {"Read": "Allow"},
                }
            ],
        }
    ],
}


@pytest.fixture(scope="module")
def tdsx(tmp_path_factory: pytest.TempPathFactory) -> Path:
    work = tmp_path_factory.mktemp("pds")
    make_hyper(work / "pds.hyper", work)
    return write_tdsx(work / "OrdersPDS.tdsx", tds(True), work / "pds.hyper")


@pytest.fixture
def fixtures(tmp_path: Path, tdsx: Path) -> Path:
    """報表 report：連到 OrdersPDS（已經以 N8 併入 .tdsx 的定義與萃取）。"""
    root = tmp_path / "fixtures"
    target = root / "report"
    target.mkdir(parents=True)
    published = tmp_path / "published"
    published.mkdir()
    shutil.copy(tdsx, published / "OrdersPDS.tdsx")
    twb = b.write_twb(
        tmp_path, b.workbook(datasource=sqlproxy_datasource(), worksheets=sheet()), "report.twb"
    )
    merge_published(twb, published, target / "report.twbx")
    ir = load_fixture_ir(target)
    ensure_data(target, ir)
    (target / "cases.yaml").write_text(
        "tableau_views_url: https://tableau.example.com/views/report/x\n", encoding="utf-8"
    )
    return root


def make_app(fixtures: Path, tmp_path: Path) -> FastAPI:
    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(DIRECTORY),
        permissions=Permissions.model_validate(PERMISSIONS),
    )
    return create_app(
        fixtures, tmp_path / "no-web", auth=settings, store=ReportStore(tmp_path / "store")
    )


def login(app: FastAPI, user: str) -> TestClient:
    client = TestClient(app)
    assert client.post("/auth/dev", json={"username": user}).status_code == 200
    return client


def publish(client: TestClient, tdsx: Path, name: str = "Orders") -> dict:
    response = client.post(
        "/api/datasources/publish",
        params={"name": name, "project": "default"},
        content=tdsx.read_bytes(),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def total_sales(client: TestClient, ws: str) -> float:
    result = client.post(f"/api/workbooks/report/worksheets/{ws}/render", json={}).json()
    assert result["table"], result
    index = next(
        i
        for i, key in enumerate(result["table"]["keys"])
        if key.startswith("sum(") and "sales" in key.lower()
    )
    return sum(float(row[index]) for row in result["table"]["raw"])


def test_publish_permissions_and_shared_data(fixtures: Path, tmp_path: Path, tdsx: Path) -> None:
    app = make_app(fixtures, tmp_path)
    bob = login(app, "bob")
    carol = login(app, "carol")
    # 發布要 Project 的發布權限（Viewer 不能發布）
    denied = bob.post(
        "/api/datasources/publish", params={"name": "Orders"}, content=tdsx.read_bytes()
    )
    assert denied.status_code == 403
    first = publish(carol, tdsx)
    assert (first["content_url"], first["version"], first["extract"]) == ("OrdersPDS", 1, True)
    assert first["connection"] == "萃取（oracle）"
    assert [r["id"] for r in first["used_by"]] == ["report"]
    # 再發布同一個網址名稱：新的版本
    second = publish(carol, tdsx)
    assert (second["id"], second["version"]) == (first["id"], 2)
    detail = carol.get(f"/api/datasources/{first['id']}").json()
    assert [v["version"] for v in detail["versions"]] == [2, 1]
    assert "Profit Ratio" in [f["caption"] for f in detail["fields"]]
    download = carol.get(f"/api/datasources/{first['id']}/versions/1/download")
    assert download.status_code == 200 and download.content == tdsx.read_bytes()

    # 報表改用伺服器上的萃取：把伺服器上的資料改掉，報表的數字跟著改變
    report_ir = load_fixture_ir(fixtures / "report")
    (datasource,) = report_ir.datasources
    assert uses_published(datasource) == "OrdersPDS"
    ws = report_ir.worksheets[0].id
    before = total_sales(bob, ws)
    record = DatasourceStore(tmp_path / "store").get(first["id"])
    assert record is not None
    with duckdb.connect(str(DatasourceStore(tmp_path / "store").data_path(record))) as con:
        con.execute('UPDATE "Extract"."Extract" SET "Sales" = "Sales" * 2')
    assert total_sales(bob, ws) == pytest.approx(before * 2)

    # 沒有「連線」的權限：看不到用到它的報表的資料
    amy = login(app, "amy")
    rules = [
        {
            "grantee": {"kind": "group", "name": "All Users"},
            "capabilities": {"Read": "Allow", "Connect": "Deny"},
        }
    ]
    assert bob.patch(f"/api/datasources/{first['id']}", json={"rules": rules}).status_code == 403
    assert amy.patch(f"/api/datasources/{first['id']}", json={"rules": rules}).status_code == 200
    blocked = bob.post(f"/api/workbooks/report/worksheets/{ws}/render", json={})
    assert blocked.status_code == 403 and "連線" in blocked.json()["detail"]
    assert bob.get(f"/api/datasources/{first['id']}").json()["fields"] == []
    # 看不到的資料源不列出、不能下載；擁有者不受權限規則限制
    hidden = [
        {
            "grantee": {"kind": "group", "name": "Analysts"},
            "capabilities": {"Read": "Allow", "Connect": "Allow"},
        }
    ]
    amy.patch(f"/api/datasources/{first['id']}", json={"rules": hidden})
    assert bob.get("/api/datasources").json() == []
    assert bob.get(f"/api/datasources/{first['id']}/versions/1/download").status_code == 404
    assert carol.get(f"/api/datasources/{first['id']}/versions/1/download").status_code == 200
    # 改名：擁有者自己可以（細節見 test_owner_and_project_leaders_manage_datasources）；刪除後報表改回自己的資料
    assert carol.patch(f"/api/datasources/{first['id']}", json={"name": "x"}).status_code == 200
    assert (
        amy.patch(
            f"/api/datasources/{first['id']}", json={"name": "訂單", "owner": "carol"}
        ).json()["name"]
        == "訂單"
    )
    assert carol.delete(f"/api/datasources/{first['id']}").status_code == 204
    assert carol.get("/api/datasources").json() == []
    assert total_sales(carol, ws) == pytest.approx(before)
    actions = [c["action"] for c in amy.get("/api/admin/changes").json()]
    assert actions[:3] == ["datasource.delete", "datasource.update", "datasource.update"]


MANAGE_DIRECTORY = {
    "users": [
        {"name": "amy", "site_role": "SiteAdministratorCreator", "groups": ["All Users"]},
        {"name": "bob", "site_role": "Viewer", "groups": ["All Users"]},
        {"name": "carol", "site_role": "Creator", "groups": ["All Users", "Analysts"]},
        {"name": "dan", "site_role": "ExplorerCanPublish", "groups": ["All Users"]},
        {"name": "erin", "site_role": "Explorer", "groups": ["All Users"]},
    ]
}
ANALYSTS_PUBLISH = {
    "grantee": {"kind": "group", "name": "Analysts"},
    "capabilities": {"Read": "Allow", "Write": "Allow"},
}
MANAGE_PERMISSIONS = {
    "projects": [
        {
            "id": "default",
            "name": "預設",
            "owner": "amy",
            "rules": [
                ANALYSTS_PUBLISH,
                # dan 可以發布到這裡，但不是這裡的負責人；erin 是 Project Leader，站台角色不能發布
                {
                    "grantee": {"kind": "user", "name": "dan"},
                    "capabilities": {"Read": "Allow", "Write": "Allow"},
                },
                {
                    "grantee": {"kind": "user", "name": "erin"},
                    "capabilities": {"ProjectLeader": "Allow"},
                },
            ],
        },
        {"id": "sales", "name": "Sales", "owner": "dan", "rules": [ANALYSTS_PUBLISH]},
        {"id": "north", "name": "華北", "parent": "sales", "owner": "amy"},
        {
            "id": "finance",
            "name": "Finance",
            "owner": "amy",
            "rules": [
                {
                    "grantee": {"kind": "group", "name": "Analysts"},
                    "capabilities": {"Read": "Allow"},
                }
            ],
        },
        {
            "id": "locked",
            "name": "Locked",
            "owner": "dan",
            "content_permissions": "LockedToProject",
            "rules": [ANALYSTS_PUBLISH],
        },
    ],
    "workbooks": PERMISSIONS["workbooks"],
}
ALL = {
    "rename": True,
    "move": True,
    "owner": True,
    "permissions": True,
    "extract": True,
    "delete": True,
}
NONE = dict.fromkeys(ALL, False)
DAILY = {"kind": "daily", "start": "06:00:00"}
MONDAY = {"kind": "weekly", "start": "08:00:00", "weekdays": ["Monday"]}


def test_owner_and_project_leaders_manage_datasources(
    fixtures: Path, tmp_path: Path, tdsx: Path
) -> None:
    """資料源的擁有者、所在 Project 的負責人與站台管理員管理資料源（Tableau 的「Manage Content Ownership」與
    Permissions 的「Move content」）：改名、移動、換擁有者、設權限、刪除，以及探索清單用的兩個 API。"""
    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(MANAGE_DIRECTORY),
        permissions=Permissions.model_validate(MANAGE_PERMISSIONS),
    )
    app = create_app(
        fixtures, tmp_path / "no-web", auth=settings, store=ReportStore(tmp_path / "store")
    )
    amy, bob, carol, dan, erin = (
        login(app, name) for name in ("amy", "bob", "carol", "dan", "erin")
    )
    source = publish(carol, tdsx)["id"]
    url = f"/api/datasources/{source}"

    def can(client: TestClient) -> dict:
        return client.get(f"{url}/manage").json()["can"]

    def patch(client: TestClient, **body: object) -> int:
        return client.patch(url, json=body).status_code

    # 探索的清單：擁有者與站台管理員都可以做；看得到但管不了的人不列
    assert carol.get("/api/manage/datasources").json() == {source: ALL}
    assert amy.get("/api/manage/datasources").json() == {source: ALL}
    assert bob.get("/api/manage/datasources").json() == {}
    assert dan.get("/api/manage/datasources").json() == {}
    assert bob.get(f"{url}/manage").json() == {"can": NONE}
    # 站台角色不能發布的 Project Leader：改名、移動、換擁有者都不行
    leader = erin.get("/api/manage/datasources").json()[source]
    assert (leader["rename"], leader["move"], leader["owner"]) == (False, False, False)
    assert patch(erin, name="x") == 403 and patch(erin, owner="dan") == 403

    # 做動作要用的清單：可以移去的是能發布的 Project；擁有者只能是站台角色能發布的人
    info = carol.get(f"{url}/manage").json()
    assert info["can"] == ALL
    assert (info["name"], info["project_path"], info["owner"]) == ("Orders", "預設", "carol")
    assert info["locked"] is False
    assert [p["path"] for p in info["projects"]] == ["Locked", "Sales"]
    assert [u["name"] for u in info["owners"]] == ["amy", "carol", "dan"]
    assert [u["name"] for u in info["users"]] == ["amy", "bob", "carol", "dan", "erin"]
    assert "email" not in info["users"][0]
    assert info["capabilities"]["Connect"] == "連線"
    assert [r["grantee"]["name"] for r in info["rules"]] == ["All Users"]

    # 擁有者：改名；新的擁有者要能發布；只能移到自己能發布的 Project
    assert patch(carol, name="訂單") == 200
    assert patch(carol, owner="bob") == 422 and patch(carol, owner="erin") == 422
    assert patch(carol, owner="nobody") == 422
    assert patch(carol, project="finance") == 403
    assert patch(carol, project="missing") == 422
    assert patch(carol, project="sales") == 200
    assert carol.get(url).json()["project_path"] == "Sales"

    # Project 的負責人（dan 是 Sales 的擁有者）：全部可以做，但只能在自己負責的 Project 之間移動——
    # 「預設」他可以發布，不是負責人，所以不行
    assert can(dan) == ALL
    assert [p["path"] for p in dan.get(f"{url}/manage").json()["projects"]] == [
        "Locked",
        "Sales / 華北",
    ]
    assert patch(dan, project="default") == 403
    assert patch(dan, project="north") == 200
    assert patch(dan, owner="dan") == 200
    # 交出去之後，原本的擁有者除非另外有權限，就管不了了
    assert can(carol) == NONE
    assert carol.get("/api/manage/datasources").json() == {}
    assert patch(carol, name="y") == 403 and patch(carol) == 403
    assert carol.delete(url).status_code == 403

    # 鎖定權限的 Project：擁有者不能改自己內容的權限，Project 的負責人與站台管理員可以
    assert patch(dan, project="locked") == 200
    assert patch(dan, owner="carol") == 200
    mine = carol.get(f"{url}/manage").json()
    assert mine["locked"] is True and "rules" not in mine
    assert mine["can"] == {**ALL, "permissions": False}
    rules = [
        {
            "grantee": {"kind": "group", "name": "Analysts"},
            "capabilities": {"Read": "Allow", "Connect": "Allow"},
        }
    ]
    denied = carol.patch(url, json={"rules": rules})
    assert denied.status_code == 403 and "鎖定權限" in denied.json()["detail"]
    assert can(dan)["permissions"] is True
    assert patch(dan, rules=rules) == 200 and patch(amy, rules=rules) == 200
    # 規則只列 Analysts：bob 看不到了
    assert bob.get(url).status_code == 404 and bob.get(f"{url}/manage").status_code == 404

    # 同一個 Project 裡不能有同名的資料源
    second = write_tdsx(
        tmp_path / "another.tdsx",
        tds(True).replace("id='OrdersPDS'", "id='Another'"),
        tdsx.parent / "pds.hyper",
    )
    published = dan.post(
        "/api/datasources/publish",
        params={"name": "另一份", "project": "sales"},
        content=second.read_bytes(),
        headers={"Content-Type": "application/octet-stream"},
    )
    assert published.status_code == 200, published.text
    other = published.json()["id"]
    assert other != source
    clash = dan.patch(f"/api/datasources/{other}", json={"name": "訂單", "project": "locked"})
    assert clash.status_code == 409 and "已經有名為「訂單」的資料源" in clash.json()["detail"]
    assert dan.patch(f"/api/datasources/{other}", json={"project": "locked"}).status_code == 200

    # 站台管理：還擁有資料源的使用者、裡面還有資料源的 Project 不能刪除；刪掉群組時資料源的規則一併拿掉
    owning = amy.delete("/api/admin/users/carol")
    assert owning.status_code == 422 and "資料源「訂單」" in owning.json()["detail"]
    holding = amy.delete("/api/admin/projects/locked")
    assert holding.status_code == 422 and "資料源「訂單」" in holding.json()["detail"]
    assert amy.delete("/api/admin/groups/Analysts").status_code == 204
    assert amy.get(url).json()["rules"] == []

    # 修改紀錄；刪除（擁有者）
    changes = [c for c in amy.get("/api/admin/changes").json() if c["target"] == source]
    # 發布一次；改名、移動三次、換擁有者兩次、設權限兩次
    assert sorted(c["action"] for c in changes) == [
        "datasource.publish",
        *["datasource.update"] * 8,
    ]
    assert carol.delete(url).status_code == 204
    assert amy.get("/api/manage/datasources").json() == {other: ALL}


def test_extract_refresh_targets_server_datasource(
    fixtures: Path, tmp_path: Path, tdsx: Path
) -> None:
    """萃取更新的對象是 Published Data Source 時：伺服器上有就更新伺服器上的那一份（一次），不再更新各報表的。"""
    app = make_app(fixtures, tmp_path)
    publish(login(app, "carol"), tdsx)
    schedules = ScheduleFile.model_validate(
        {
            "timezone": "Asia/Taipei",
            "schedules": [
                {"id": "s1", "name": "每天", "frequency": {"kind": "daily", "start": "06:00:00"}}
            ],
            "extract_refreshes": [
                {
                    "id": "t1",
                    "schedule": "s1",
                    "target_kind": "datasource",
                    "content_url": "OrdersPDS",
                }
            ],
        }
    )
    reports = ReportStore(tmp_path / "store")
    site = SiteStore(tmp_path / "store")
    with_server = store_reports(reports, site, fixtures)
    (job,) = plan_jobs(schedules, with_server)
    assert [t.describe() for t in job.targets] == ["資料源：Orders"]
    without = Catalog.load(fixtures)
    (job,) = plan_jobs(schedules, without)
    assert [t.report.name for t in job.targets] == ["report"]


def test_owner_schedules_extract_refresh_of_own_datasource(
    fixtures: Path, tmp_path: Path, tdsx: Path
) -> None:
    """資料源頁的「萃取更新」：資料源的擁有者與所在 Project 的負責人替自己的資料源排萃取更新、立即執行與移除
    （Tableau：排萃取更新要管理員或資料擁有者的權限；排程本身由管理員建立）。看得到但管不了的人不行。"""
    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(MANAGE_DIRECTORY),
        permissions=Permissions.model_validate(MANAGE_PERMISSIONS),
    )
    app = create_app(
        fixtures, tmp_path / "no-web", auth=settings, store=ReportStore(tmp_path / "store")
    )
    amy, bob, carol, dan, erin = (
        login(app, name) for name in ("amy", "bob", "carol", "dan", "erin")
    )
    source = publish(carol, tdsx)["id"]
    key = f"pds:{source}"
    url = f"/api/datasources/{source}/extract-tasks"
    assert amy.patch("/api/admin/schedule-settings", json={"timezone": "Asia/Taipei"}).is_success
    daily = amy.post(
        "/api/admin/schedules", json={"name": "每天", "kind": "Extract", "frequency": DAILY}
    ).json()
    amy.post(
        "/api/admin/schedules", json={"name": "每週一", "kind": "Subscription", "frequency": MONDAY}
    )
    create = {"report": key, "schedule": daily["id"], "refresh": "incremental"}
    # 權限規則讓每個人都看得到；dan 可以發布到這個 Project、erin 是站台角色不能發布的 Project Leader，都管不了
    everyone = {
        "grantee": {"kind": "group", "name": "All Users"},
        "capabilities": {"Read": "Allow"},
    }
    assert carol.patch(f"/api/datasources/{source}", json={"rules": [everyone]}).status_code == 200
    for other in (bob, dan, erin):
        assert other.get(f"/api/datasources/{source}").status_code == 200
        assert other.get(url).status_code == 403
        refused = other.post("/api/admin/extract-tasks", json=create)
        assert refused.status_code == 403
        assert "資料源的擁有者" in refused.json()["detail"]
    assert carol.get("/api/datasources/nope/extract-tasks").status_code == 404
    # 擁有者：可以選的只有萃取更新用的排程
    mine = carol.get(url).json()
    assert mine["extract"] is True and mine["timezone"] == "Asia/Taipei"
    assert [s["name"] for s in mine["schedules"]] == ["每天"]
    assert mine["tasks"] == []
    created = carol.post("/api/admin/extract-tasks", json=create)
    assert created.status_code == 201, created.text
    (task,) = carol.get(url).json()["tasks"]
    assert (task["schedule_name"], task["refresh"], task["target_kind"]) == (
        "每天",
        "incremental",
        "datasource",
    )
    assert task["reports"] == [key] and task["targets"] == ["資料源：Orders"]
    assert task["next_run"] and task["problem"] is None
    item = f"/api/admin/extract-tasks/{task['id']}"
    run = f"/api/admin/jobs/{task['job']}/run"
    # 別人不能改、不能立即執行、不能移除
    for other in (bob, dan, erin):
        assert other.patch(item, json={"refresh": "full"}).status_code == 403
        assert other.post(run).status_code == 403
        assert other.delete(item).status_code == 403
    # 擁有者改更新方式、立即執行；優先順序只有站台管理員能改。站台管理員的排程頁看得到同一個工作
    assert carol.patch(item, json={"refresh": "full"}).json()["refresh"] == "full"
    assert carol.patch(item, json={"priority": 10}).status_code == 403
    assert (
        carol.post("/api/admin/extract-tasks", json={**create, "priority": 10}).status_code == 403
    )
    assert amy.patch(item, json={"priority": 10}).json()["priority"] == 10
    assert carol.post(run).status_code == 202
    overview = amy.get("/api/admin/schedules").json()
    assert [t["id"] for t in overview["extract_tasks"]] == [task["id"]]
    assert amy.get(url).json()["tasks"][0]["id"] == task["id"]
    # 報表頁的端點不接受資料源
    assert carol.get(f"/api/reports/{key}/extract-tasks").status_code == 404
    # 移到 dan 的 Project、交給 amy：原本的擁有者管不了，Project 的擁有者（dan）可以
    moved = amy.patch(f"/api/datasources/{source}", json={"project": "sales", "owner": "amy"})
    assert moved.status_code == 200, moved.text
    assert carol.get(url).status_code == 403
    assert carol.post(run).status_code == 403
    assert carol.get(f"/api/datasources/{source}/manage").json()["can"] == NONE
    assert dan.get(f"/api/datasources/{source}/manage").json()["can"]["extract"] is True
    assert [t["id"] for t in dan.get(url).json()["tasks"]] == [task["id"]]
    assert dan.post(run).status_code == 202
    assert dan.delete(item).status_code == 204
    assert dan.get(url).json()["tasks"] == []
    # 這些都記在變更紀錄
    actions = [c["action"] for c in amy.get("/api/admin/changes").json()]
    assert actions.count("task.create") == 1 and actions.count("task.delete") == 1
    assert actions.count("task.run") == 2

    # Live 的資料源沒有萃取可以更新：選單沒有這一項，也排不了
    live = write_tdsx(tmp_path / "Live.tdsx", tds(False).replace("OrdersPDS", "LiveOrders"), None)
    other = publish(carol, live, "Live Orders")["id"]
    assert other != source
    can = carol.get(f"/api/datasources/{other}/manage").json()["can"]
    assert can == {**ALL, "extract": False}
    assert carol.get(f"/api/datasources/{other}/extract-tasks").json()["extract"] is False
    none = carol.post(
        "/api/admin/extract-tasks", json={"report": f"pds:{other}", "schedule": daily["id"]}
    )
    assert none.status_code == 422 and "不是萃取型" in none.json()["detail"]
    live_now = carol.post(f"/api/datasources/{other}/refresh-extracts", json={})
    assert live_now.status_code == 422 and "沒有萃取可以更新" in live_now.json()["detail"]


def test_owner_refreshes_datasource_extract_now(fixtures: Path, tmp_path: Path, tdsx: Path) -> None:
    """立即重新整理（Tableau 對話框的 Refresh Now）：資料源的擁有者不必先排程，更新伺服器上的那一份一次；
    更新完資料源頁的「萃取更新」時間跟著變。看得到但管不了的人不行。"""
    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(MANAGE_DIRECTORY),
        permissions=Permissions.model_validate(MANAGE_PERMISSIONS),
    )
    app = create_app(
        fixtures, tmp_path / "no-web", auth=settings, store=ReportStore(tmp_path / "store")
    )
    amy, bob, carol, dan, erin = (
        login(app, name) for name in ("amy", "bob", "carol", "dan", "erin")
    )
    source = publish(carol, tdsx)["id"]
    url = f"/api/datasources/{source}/refresh-extracts"
    everyone = {
        "grantee": {"kind": "group", "name": "All Users"},
        "capabilities": {"Read": "Allow"},
    }
    assert carol.patch(f"/api/datasources/{source}", json={"rules": [everyone]}).status_code == 200
    for other in (bob, dan, erin):
        refused = other.post(url, json={})
        assert refused.status_code == 403 and "資料源的擁有者" in refused.json()["detail"]
    assert carol.post("/api/datasources/nope/refresh-extracts", json={}).status_code == 404
    queued = carol.post(url, json={"refresh": "incremental"})
    assert queued.status_code == 202, queued.text
    job_id = f"extract:now:incremental:pds:{source}"
    assert (queued.json()["job"], queued.json()["already"]) == (job_id, False)
    assert carol.post(url, json={"refresh": "incremental"}).json()["already"] is True
    state = carol.get(f"/api/datasources/{source}/extract-tasks").json()
    assert state["refresh_now"] == {"queued": ["incremental"], "last_run": None}

    root = tmp_path / "store"
    schedules = ScheduleStore(root)
    jobs = StoreJobs(schedules, ReportStore(root), SiteStore(root), fixtures)
    handled: list[tuple[str, list[str], str]] = []

    def handle(job: Job) -> str:
        assert job.task is not None
        handled.append((job.id, [t.describe() for t in job.targets], job.task.refresh))
        return "資料源：Orders 3 列"

    scheduler = Scheduler(
        [],
        "UTC",
        {"extract": handle},
        schedules.state_dir,
        source=jobs,
        on_result=FailurePolicy(schedules, SiteStore(root)),
        once=lambda found: once_job(found, jobs.catalog()),
    )
    before = amy.get(f"/api/datasources/{source}").json()["refreshed_at"]
    (record,) = scheduler.tick()
    assert (record.job, record.status, record.requested_by) == (job_id, "ok", "carol")
    assert handled == [(job_id, ["資料源：Orders"], "incremental")]
    # 更新的是伺服器上的那一份：資料源頁的萃取更新時間跟著變
    after = amy.get(f"/api/datasources/{source}").json()["refreshed_at"]
    assert after == record.finished and after != before
    last = carol.get(f"/api/datasources/{source}/extract-tasks").json()["refresh_now"]
    assert last["queued"] == [] and last["last_run"]["status"] == "ok"
    # 資料源刪掉之後才輪到的要求：記為失敗，不影響排程器
    assert carol.post(url, json={}).status_code == 202
    assert carol.delete(f"/api/datasources/{source}").status_code == 204
    (gone,) = scheduler.tick()
    assert gone.status == "failed" and "找不到這個資料源" in gone.detail


def test_rejects_unsafe_content_url(tmp_path: Path) -> None:
    """.tds 的網址名稱也是檔名：路徑字元一律拒絕，不會寫到報表庫之外。"""
    from tmig_service.datasources import DatasourceError

    evil = tds(False).replace("id='OrdersPDS'", "id='../../escape'")
    path = write_tdsx(tmp_path / "evil.tdsx", evil, None)
    with pytest.raises(DatasourceError, match="網址名稱"):
        DatasourceStore(tmp_path / "store").publish(
            path, name="x", project="default", owner="amy", publisher="amy"
        )
    assert not (tmp_path / "escape.tdsx").exists()
    assert not (tmp_path / "store" / "datasources").exists()


def test_alerts_use_server_datasource(fixtures: Path, tmp_path: Path, tdsx: Path) -> None:
    """資料警示與查詢服務相同：用伺服器上的資料源的萃取；收件人沒有「連線」的權限時不會收到。"""
    from tmig_service.alerts import DataAlert, evaluate_with_runtime

    app = make_app(fixtures, tmp_path)
    first = publish(login(app, "carol"), tdsx)
    root = tmp_path / "store"
    store = DatasourceStore(root)
    record = store.get(first["id"])
    assert record is not None
    with duckdb.connect(str(store.data_path(record))) as con:
        con.execute('UPDATE "Extract"."Extract" SET "Sales" = "Sales" * 10')
    bob = login(app, "bob")
    report = Catalog.load(fixtures).report("report")
    assert report is not None
    ws = report.ir.worksheets[0].id
    keys = bob.post(f"/api/workbooks/report/worksheets/{ws}/render", json={}).json()["table"][
        "keys"
    ]
    measure = next(k for k in keys if k.startswith("sum(") and "sales" in k.lower())
    alert = DataAlert(
        id="a1",
        owner="bob",
        recipients=["bob"],
        report="report",
        view=ws,
        worksheet=ws,
        measure=measure,
        measure_name="Sales",
        condition="above",
        threshold=0,
        created_at="2026-11-01T00:00:00+00:00",
    )
    evaluate = evaluate_with_runtime(SiteStore(root))
    marks = evaluate(report, alert, "bob")
    assert sum(v for _, v in marks) == pytest.approx(total_sales(bob, ws))
    rules = [
        {
            "grantee": {"kind": "group", "name": "All Users"},
            "capabilities": {"Read": "Allow", "Connect": "Deny"},
        }
    ]
    assert (
        login(app, "amy")
        .patch(f"/api/datasources/{first['id']}", json={"rules": rules})
        .status_code
        == 200
    )
    assert evaluate(report, alert, "bob") == []
