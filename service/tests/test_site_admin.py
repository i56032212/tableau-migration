"""站台管理：Project、使用者、群組、報表與權限在新平台上修改，修改後立即生效。"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmig.access.directory import Directory
from tmig.access.permissions import Permissions
from tmig.cli import main
from tmig.package import write_package
from tmig.verify.run import ensure_data, load_fixture_ir
from tmig_service.app import create_app
from tmig_service.auth import AuthSettings
from tmig_service.site import SiteStore
from tmig_service.store import ReportStore

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "fixtures" / "superstore_demo" / "superstore_demo.twbx"

DIRECTORY = {
    "source": "https://tableau.example.com（site：sales）",
    "users": [
        {
            "name": "amy",
            "email": "amy@example.com",
            "site_role": "SiteAdministratorCreator",
            "groups": ["All Users"],
        },
        {"name": "bob", "site_role": "Viewer", "groups": ["All Users", "Sales"]},
        {"name": "carol", "site_role": "Creator", "groups": ["All Users", "Sales"]},
    ],
}
PERMISSIONS = {
    "projects": [
        {
            "id": "default",
            "name": "預設",
            "rules": [
                {
                    "grantee": {"kind": "group", "name": "All Users"},
                    "capabilities": {"Write": "Allow"},
                }
            ],
        },
        {
            "id": "p-sales",
            "name": "Sales",
            "owner": "amy",
            "workbook_defaults": [
                {"grantee": {"kind": "group", "name": "Sales"}, "capabilities": {"Read": "Allow"}}
            ],
        },
    ],
    "workbooks": [
        {
            "id": "w-legacy",
            "name": "舊報表",
            "content_url": "Legacy",
            "project": "p-sales",
            "owner": "carol",
            "show_tabs": False,
            "rules": [
                {"grantee": {"kind": "group", "name": "Sales"}, "capabilities": {"Read": "Allow"}}
            ],
            "views": [{"id": "v1", "name": "Overview", "rules": []}],
        }
    ],
}


@pytest.fixture(scope="module")
def package(tmp_path_factory: pytest.TempPathFactory) -> Path:
    work = tmp_path_factory.mktemp("demo")
    shutil.copy(DEMO, work / "demo.twbx")
    ir = load_fixture_ir(work)
    ensure_data(work, ir)
    target = tmp_path_factory.mktemp("package") / "demo.tmigx"
    write_package(target, ir, work)
    return target


def make_app(tmp_path: Path) -> FastAPI:
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir(exist_ok=True)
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
    response = client.post("/auth/dev", json={"username": user})
    assert response.status_code == 200, response.text
    return client


def test_site_is_imported_on_first_start(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    site = SiteStore(tmp_path / "store")
    assert site.exists()
    data = site.data()
    assert [p.name for p in data.projects] == ["預設", "Sales"]
    assert [g.name for g in data.groups] == ["Sales"]
    assert login(app, "bob").get("/api/admin/site").status_code == 403
    amy = login(app, "amy")
    assert amy.get("/api/me").json()["user"]["admin"] is True
    body = amy.get("/api/admin/site").json()
    assert body["source"] == "https://tableau.example.com（site：sales）"
    assert {g["name"]: g["members"] for g in body["groups"]} == {"Sales": ["bob", "carol"]}
    assert body["workbooks"][0]["project_path"] == "Sales"
    assert "ChangePermissions" in body["workbook_capabilities"]


def test_projects(tmp_path: Path) -> None:
    amy = login(make_app(tmp_path), "amy")
    created = amy.post("/api/admin/projects", json={"name": "華北", "parent": "p-sales"})
    assert created.status_code == 201, created.text
    north = created.json()
    assert (north["path"], north["owner"]) == ("Sales / 華北", "amy")
    # 新的 Project 沿用上層的權限
    assert north["workbook_defaults"][0]["grantee"]["name"] == "Sales"
    assert (
        amy.post("/api/admin/projects", json={"name": "華北", "parent": "p-sales"}).status_code
        == 422
    )
    # 不能形成迴圈；可以移到最上層、改名
    loop = amy.patch("/api/admin/projects/p-sales", json={"parent": north["id"], "move": True})
    assert loop.status_code == 422 and "迴圈" in loop.json()["detail"]
    moved = amy.patch(
        f"/api/admin/projects/{north['id']}", json={"parent": None, "move": True, "name": "North"}
    )
    assert moved.json()["path"] == "North"
    locked = amy.patch(
        f"/api/admin/projects/{north['id']}", json={"content_permissions": "LockedToProject"}
    )
    assert locked.json()["content_permissions"] == "LockedToProject"
    bad = amy.patch(
        f"/api/admin/projects/{north['id']}",
        json={
            "rules": [
                {"grantee": {"kind": "group", "name": "Nobody"}, "capabilities": {"Read": "Allow"}}
            ]
        },
    )
    assert bad.status_code == 422 and "Nobody" in bad.json()["detail"]
    # 有內容的 Project 不能刪除
    busy = amy.delete("/api/admin/projects/p-sales")
    assert busy.status_code == 422 and "舊報表" in busy.json()["detail"]
    assert amy.delete(f"/api/admin/projects/{north['id']}").status_code == 204
    assert [c["action"] for c in amy.get("/api/admin/changes").json()][:2] == [
        "project.delete",
        "project.update",
    ]


def test_users_and_groups_take_effect_immediately(tmp_path: Path) -> None:
    app = make_app(tmp_path)
    amy = login(app, "amy")
    created = amy.post(
        "/api/admin/users",
        json={
            "name": "dave",
            "email": "dave@example.com",
            "site_role": "Explorer",
            "groups": ["Sales"],
        },
    )
    assert created.status_code == 201, created.text
    assert created.json()["groups"] == ["All Users", "Sales"]
    dave = login(app, "dave")
    assert dave.get("/api/me").json()["user"]["site_role"] == "Explorer"
    assert amy.post("/api/admin/users", json={"name": "Dave"}).status_code == 422
    # 改了站台角色，下一個請求就生效
    assert dave.get("/api/admin/site").status_code == 403
    amy.patch("/api/admin/users/dave", json={"site_role": "SiteAdministratorExplorer"})
    assert dave.get("/api/admin/site").status_code == 200
    assert amy.patch("/api/admin/users/amy", json={"site_role": "Viewer"}).status_code == 422
    # 群組：建立、改名（權限規則一併改名）、刪除
    group = amy.post("/api/admin/groups", json={"name": "Marketing", "members": ["bob"]})
    assert group.json()["members"] == ["bob"]
    renamed = amy.patch("/api/admin/groups/Sales", json={"name": "Sales TW"})
    assert renamed.json()["name"] == "Sales TW" and "ISMEMBEROF" in renamed.json()["warning"]
    site = amy.get("/api/admin/site").json()
    sales = next(p for p in site["projects"] if p["id"] == "p-sales")
    assert sales["workbook_defaults"][0]["grantee"]["name"] == "Sales TW"
    assert {u["name"]: u["groups"] for u in site["users"]}["bob"] == [
        "All Users",
        "Marketing",
        "Sales TW",
    ]
    assert amy.delete("/api/admin/groups/Marketing").status_code == 204
    assert login(app, "bob").get("/api/me").json()["user"]["groups"] == ["All Users", "Sales TW"]
    # 擁有內容的使用者不能刪除；刪除的使用者不能再登入
    owner = amy.delete("/api/admin/users/carol")
    assert owner.status_code == 422 and "舊報表" in owner.json()["detail"]
    assert amy.delete("/api/admin/users/dave").status_code == 204
    assert TestClient(app).post("/auth/dev", json={"username": "dave"}).status_code == 403


def test_reports_move_rename_permissions_and_delete(tmp_path: Path, package: Path) -> None:
    app = make_app(tmp_path)
    amy = login(app, "amy")
    published = amy.post(
        "/api/reports/publish",
        params={"name": "Superstore", "project": "default"},
        content=package.read_bytes(),
        headers={"Content-Type": "application/vnd.tmig.tmigx"},
    )
    assert published.status_code == 200, published.text
    report = published.json()["report"]["id"]
    bob = login(app, "bob")
    carol = login(app, "carol")
    assert all(w["id"] != report for w in bob.get("/api/workbooks").json())
    # 只有管理員可以改名、移動、換擁有者；移到 Sales、交給 carol
    assert carol.patch(f"/api/admin/reports/{report}", json={"name": "x"}).status_code == 403
    moved = amy.patch(
        f"/api/admin/reports/{report}",
        json={"project": "p-sales", "owner": "carol", "name": "銷售"},
    )
    assert moved.status_code == 200, moved.text
    assert (moved.json()["project_path"], moved.json()["owner"]) == ("Sales", "carol")
    # 擁有者可以設定權限：開放給 Sales 群組檢視
    rules = [{"grantee": {"kind": "group", "name": "Sales"}, "capabilities": {"Read": "Allow"}}]
    shared = carol.patch(f"/api/admin/reports/{report}", json={"rules": rules})
    assert shared.status_code == 200, shared.text
    assert any(w["id"] == report and w["name"] for w in bob.get("/api/workbooks").json())
    assert bob.patch(f"/api/admin/reports/{report}", json={"rules": []}).status_code == 403
    # Project 鎖定權限時不能在報表上設定
    amy.patch("/api/admin/projects/p-sales", json={"content_permissions": "LockedToProject"})
    assert carol.patch(f"/api/admin/reports/{report}", json={"rules": []}).status_code == 409
    # 沒有刪除權限的人不能刪；刪除後報表移到 trash
    assert bob.delete(f"/api/admin/reports/{report}").status_code == 403
    assert carol.delete(f"/api/admin/reports/{report}").status_code == 204
    assert all(w["id"] != report for w in amy.get("/api/workbooks").json())
    assert len(list((tmp_path / "store" / "trash").iterdir())) == 1
    actions = [c["action"] for c in amy.get("/api/admin/changes").json()]
    assert actions[:3] == ["report.delete", "project.update", "report.update"]


def test_tableau_workbook_permissions(tmp_path: Path) -> None:
    amy = login(make_app(tmp_path), "amy")
    rules = [
        {
            "grantee": {"kind": "user", "name": "bob"},
            "capabilities": {"Read": "Allow", "ExportData": "Deny"},
        }
    ]
    updated = amy.patch(
        "/api/admin/workbooks/w-legacy",
        json={"rules": rules, "views": [{"name": "Overview", "rules": rules}], "owner": "amy"},
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["views"][0]["rules"][0]["capabilities"] == {
        "Read": "Allow",
        "ExportData": "Deny",
    }
    missing = amy.patch(
        "/api/admin/workbooks/w-legacy", json={"views": [{"name": "Nope", "rules": []}]}
    )
    assert missing.status_code == 422


def test_site_cli(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    (tmp_path / "directory.json").write_text(json.dumps(DIRECTORY), encoding="utf-8")
    (tmp_path / "permissions.json").write_text(json.dumps(PERMISSIONS), encoding="utf-8")
    store = tmp_path / "store"
    args = [
        "site",
        "import",
        "--store",
        str(store),
        "--directory",
        str(tmp_path / "directory.json"),
    ]
    assert main([*args, "--permissions", str(tmp_path / "permissions.json")]) == 0
    assert "2 個 Project、1 份 workbook 的權限、3 位使用者、1 個群組" in capsys.readouterr().out
    assert main(args) == 1
    assert "--replace" in capsys.readouterr().err
    assert main([*args, "--replace"]) == 0
    assert main(["site", "show", "--store", str(store)]) == 0
    assert "站台管理員：amy" in capsys.readouterr().out
    fresh = tmp_path / "fresh"
    assert main(["site", "init", "--store", str(fresh), "--admin", "root"]) == 0
    assert SiteStore(fresh).data().users[0].site_role == "SiteAdministratorCreator"


def test_published_name_is_the_name_shown_everywhere(tmp_path: Path, package: Path) -> None:
    """發布時填的名稱就是報表在伺服器上的名稱（稽核 A11：同一個檔案發布成三份，首頁全叫檔案裡的名稱、
    分不出來，也搜尋不到）：報表清單、檢視器的標題、我的最愛、最近檢視、使用統計與訂閱都用它；
    在站台管理改名之後跟著改。報表庫中存的 IR 不變。"""
    fixtures = tmp_path / "fixtures"
    fixtures.mkdir()
    settings = AuthSettings(
        mode="dev",
        directory=Directory.model_validate(DIRECTORY),
        permissions=Permissions.model_validate(PERMISSIONS),
    )
    store = ReportStore(tmp_path / "store")
    app = create_app(
        fixtures, tmp_path / "no-web", auth=settings, usage_dir=tmp_path / "usage", store=store
    )
    amy = login(app, "amy")
    ids: dict[str, str] = {}
    for name in ("季度銷售", "華北週報"):
        published = amy.post(
            "/api/reports/publish",
            params={"name": name, "project": "default"},
            content=package.read_bytes(),
            headers={"Content-Type": "application/vnd.tmig.tmigx"},
        )
        assert published.status_code == 200, published.text
        ids[name] = published.json()["report"]["id"]

    def inside(report_id: str) -> str:
        """報表庫中存的 IR 裡的名稱（報表檔的名稱）。"""
        record = store.get(report_id)
        assert record is not None
        return load_fixture_ir(store.directory(record)).workbook.name

    assert {inside(i) for i in ids.values()} == {"superstore_demo"}  # 兩份是同一個檔案

    def listed() -> dict[str, str]:
        return {w["id"]: w["name"] for w in amy.get("/api/workbooks").json()}

    assert listed() == {ids["季度銷售"]: "季度銷售", ids["華北週報"]: "華北週報"}
    report = ids["季度銷售"]
    ir = amy.get(f"/api/workbooks/{report}/ir").json()
    assert ir["workbook"]["name"] == "季度銷售"  # 檢視器的標題列
    board = ir["dashboards"][0]["id"]

    # 我的最愛、最近檢視、使用統計
    favorites = amy.put("/api/favorites", json={"report": report, "view": board}).json()
    assert [f["report_name"] for f in favorites] == ["季度銷售"]
    assert amy.post(f"/api/workbooks/{report}/views/{board}/visit").status_code == 204
    assert [r["report_name"] for r in amy.get("/api/recents").json()] == ["季度銷售"]
    usage = {u["workbook"]: u["name"] for u in amy.get("/api/usage").json()["workbooks"]}
    assert usage == {report: "季度銷售", ids["華北週報"]: "華北週報"}

    # 訂閱：預設的主旨與「我的訂閱」中的報表名稱
    amy.patch("/api/admin/schedule-settings", json={"timezone": "Asia/Taipei"})
    schedule = amy.post(
        "/api/admin/schedules",
        json={
            "name": "每週一",
            "kind": "Subscription",
            "frequency": {"kind": "weekly", "start": "08:00:00", "weekdays": ["Monday"]},
        },
    ).json()
    created = amy.post(
        "/api/subscriptions", json={"report": report, "view": None, "schedule": schedule["id"]}
    )
    assert created.status_code == 201, created.text
    mine = created.json()["subscriptions"][0]
    assert (mine["report_name"], mine["subject"]) == ("季度銷售", "季度銷售")

    # 管理員改名：下一個請求就是新的名稱
    renamed = amy.patch(f"/api/admin/reports/{report}", json={"name": "季度銷售（新）"})
    assert renamed.status_code == 200, renamed.text
    assert listed()[report] == "季度銷售（新）"
    assert amy.get(f"/api/workbooks/{report}/ir").json()["workbook"]["name"] == "季度銷售（新）"
    assert [f["report_name"] for f in amy.get("/api/favorites").json()] == ["季度銷售（新）"]
    subscriptions = amy.get("/api/subscriptions").json()["subscriptions"]
    assert [s["report_name"] for s in subscriptions] == ["季度銷售（新）"]
    # 報表庫中的 IR 仍是原本的名稱（下載的套件與發布的相同）
    assert inside(report) == "superstore_demo"


def test_user_email_must_look_like_an_address(tmp_path: Path) -> None:
    """新增或修改使用者時，不像信箱的 email 不接受（稽核 H1：not-an-email 被接受；訂閱與警示的信寄不出去）。"""
    amy = login(make_app(tmp_path), "amy")
    for bad in ("not-an-email", "a@", "@example.com", "a b@example.com", "a@b@example.com"):
        rejected = amy.post("/api/admin/users", json={"name": "dave", "email": bad})
        assert rejected.status_code == 422, bad
        assert "email" in rejected.json()["detail"] and "格式不正確" in rejected.json()["detail"]
    assert all(u["name"] != "dave" for u in amy.get("/api/admin/site").json()["users"])
    created = amy.post("/api/admin/users", json={"name": "dave", "email": " dave@example.com "})
    assert created.status_code == 201 and created.json()["email"] == "dave@example.com"
    # 公司內部沒有點的網域也接受；空字串是沒有 email
    internal = amy.post("/api/admin/users", json={"name": "erin", "email": "erin@mailhost"})
    assert internal.status_code == 201 and internal.json()["email"] == "erin@mailhost"
    assert amy.post("/api/admin/users", json={"name": "fay", "email": ""}).json()["email"] is None
    changed = amy.patch("/api/admin/users/dave", json={"email": "not-an-email"})
    assert changed.status_code == 422 and "格式不正確" in changed.json()["detail"]
    assert amy.patch("/api/admin/users/dave", json={"email": "d@example.com"}).json()["email"] == (
        "d@example.com"
    )
    assert amy.patch("/api/admin/users/dave", json={"email": ""}).json()["email"] is None


def test_import_users_from_csv(tmp_path: Path) -> None:
    """站台管理員從 CSV 匯入使用者（Tableau Server 的 Import Users：沒有標題列，欄位依序是使用者名稱、密碼、
    顯示名稱、授權等級、管理員等級、發布權限、email）。新的建立、已經有的更新，有問題的行略過、其他行照樣匯入。"""
    app = make_app(tmp_path)
    amy = login(app, "amy")
    site = SiteStore(tmp_path / "store")

    def post(client: TestClient, content: bytes, name: str = "users.csv") -> Any:
        return client.post(
            "/api/admin/users/import",
            params={"filename": name},
            content=content,
            headers={"Content-Type": "text/csv"},
        )

    # 只有站台管理員
    assert post(login(app, "carol"), b"dave\n").status_code == 403
    text = (
        "dave,Passw0rd!,Dave Lin,Creator,None,yes,dave@example.com\n"
        "erin,,林艾琳,Explorer,None,yes,\n"
        "CORP\\fay,,,Viewer,None,no,fay@example.com\n"
        "gary\n"
        "bob,,Bob Chen,Explorer,None,no,bob@example.com\n"
        "carol,,,Creator,None,yes,\n"
        "amy,,,Viewer,None,no,\n"
        "henry,,,Guest,None,no,\n"
        "ivy,,,Viewer,None,no,not-an-email\n"
        ",,No Name\n"
    )
    done = post(amy, ("\ufeff" + text).encode())
    assert done.status_code == 200, done.text
    result = done.json()
    assert result["created"] == ["dave", "erin", "fay", "gary"]
    assert result["updated"] == ["bob"]
    assert result["unchanged"] == ["carol"]
    assert (result["processed"], result["skipped"]) == (6, 4)
    assert result["problems"] == [
        {"line": 7, "name": "amy", "reason": "不能拿掉自己的站台管理員角色（請另一位管理員修改）"},
        {
            "line": 8,
            "name": "henry",
            "reason": "授權等級「Guest」不正確（Creator、Explorer、Viewer 或 Unlicensed）",
        },
        {
            "line": 9,
            "name": "ivy",
            "reason": "email「not-an-email」的格式不正確（要像 name@example.com）",
        },
        {"line": 10, "name": "", "reason": "沒有使用者名稱"},
    ]
    # 密碼那一欄不使用：只回報有幾行填了，內容不存進站台資料與修改紀錄
    assert (result["passwords"], result["header"]) == (1, False)
    stored = (tmp_path / "store" / "site.json").read_text(encoding="utf-8")
    log = (tmp_path / "store" / "site-changes.jsonl").read_text(encoding="utf-8")
    assert "Passw0rd!" not in stored and "Passw0rd!" not in log
    users = {u.name: u for u in site.data().users}
    assert (users["dave"].full_name, users["dave"].site_role, users["dave"].email) == (
        "Dave Lin",
        "Creator",
        "dave@example.com",
    )
    assert (users["erin"].full_name, users["erin"].site_role) == ("林艾琳", "ExplorerCanPublish")
    assert (users["fay"].domain, users["fay"].site_role) == ("CORP", "Viewer")
    # 檔案沒有指定站台角色的新使用者：Unlicensed（推定）
    assert (users["gary"].site_role, users["gary"].groups) == ("Unlicensed", [])
    # 已經在的使用者：顯示名稱、email 與站台角色照檔案改，群組不動
    assert (users["bob"].full_name, users["bob"].site_role, users["bob"].email) == (
        "Bob Chen",
        "Explorer",
        "bob@example.com",
    )
    assert users["bob"].groups == ["All Users", "Sales"]
    assert users["amy"].site_role == "SiteAdministratorCreator"
    assert "henry" not in users and "ivy" not in users
    # 立即生效：匯入的人可以登入
    assert login(app, "dave").get("/api/me").json()["user"]["username"] == "dave"
    entry = amy.get("/api/admin/changes").json()[0]
    assert (entry["action"], entry["target"], entry["user"]) == ("user.import", "users.csv", "amy")
    assert (entry["created"], entry["updated"], entry["unchanged"], entry["skipped"]) == (
        4,
        1,
        1,
        4,
    )

    # 再匯入一次：都已經在了，沒有變更；檔案沒寫的欄位不動（gary 的站台角色）
    amy.patch("/api/admin/users/gary", json={"site_role": "Viewer"})
    again = post(
        amy, b"Username,Password,Display Name\ngary\ndave,,Dave Lin,Viewer\nCORP\\fay\nfay\n"
    )
    assert again.status_code == 200, again.text
    result = again.json()
    assert result["header"] is True
    # 站台角色照檔案改，比原本低也一樣（與 Tableau 相同）；沒有寫網域的 fay 也是那一位
    assert (result["created"], result["updated"]) == ([], ["dave"])
    assert result["unchanged"] == ["gary", "fay", "fay"]
    users = {u.name: u for u in site.data().users}
    assert (users["gary"].site_role, users["dave"].site_role) == ("Viewer", "Viewer")

    # 讀不了的檔案：整個不匯入
    for content, reason in (
        ("王小明,,王小明\n".encode("big5"), "不是 UTF-8"),
        (b"  \n", "檔案是空的"),
        (b",,\n\n", "沒有使用者"),
    ):
        rejected = post(amy, content)
        assert rejected.status_code == 422 and reason in rejected.json()["detail"], rejected.text
    assert post(amy, b"x" * (2 * 1024 * 1024 + 1)).status_code == 413
    assert len(site.data().users) == 7


def test_owner_manages_own_report(tmp_path: Path, package: Path) -> None:
    """報表頁的「管理」：擁有者自己改名、移動、換擁有者、設權限與刪除（Tableau 內容的動作選單）。"""
    app = make_app(tmp_path)
    amy, bob, carol = login(app, "amy"), login(app, "bob"), login(app, "carol")
    published = carol.post(
        "/api/reports/publish",
        params={"name": "我的報表", "project": "default"},
        content=package.read_bytes(),
        headers={"Content-Type": "application/vnd.tmig.tmigx"},
    )
    assert published.status_code == 200, published.text
    report = published.json()["report"]["id"]
    url = f"/api/admin/reports/{report}"

    # 擁有者：可以改名、換擁有者、設權限、排萃取更新（報表有萃取）、刪除；沒有可以發布的其他 Project 時不能移動
    mine = carol.get(f"/api/reports/{report}/manage").json()
    assert mine["can"] == {
        "rename": True,
        "move": False,
        "owner": True,
        "permissions": True,
        "extract": True,
        "delete": True,
    }
    assert (mine["owner"], mine["project_path"], mine["rules"]) == ("carol", "預設", [])
    assert "projects" not in mine
    # 要選權限的對象與新的擁有者：站台的使用者與群組，只有名稱
    assert [u["name"] for u in mine["users"]] == ["amy", "bob", "carol"]
    assert set(mine["users"][0]) == {"name", "domain", "full_name"}
    assert [g["name"] for g in mine["groups"]] == ["Sales"]
    assert "Read" in mine["capabilities"]
    # 其他人什麼都不能做，也拿不到報表的資料；沒有這份報表是 404
    assert bob.get(f"/api/reports/{report}/manage").json() == {
        "can": dict.fromkeys(("rename", "move", "owner", "permissions", "extract", "delete"), False)
    }
    assert carol.get("/api/reports/nope/manage").status_code == 404
    # 探索的清單：每個人對每一份報表能做的事（與單一報表的相同），只列至少能做一件的
    assert carol.get("/api/manage/reports").json() == {report: mine["can"]}
    assert bob.get("/api/manage/reports").json() == {}
    assert TestClient(app).get("/api/manage/reports").status_code == 401  # 沒有登入
    # 站台管理員什麼都能做（移動也是：管理員可以移到任何一個 Project）
    everything = amy.get("/api/manage/reports").json()
    assert everything == {report: dict.fromkeys(mine["can"], True)}
    assert everything[report] == amy.get(f"/api/reports/{report}/manage").json()["can"]

    # 改名：擁有者可以，別人不行；同一個 Project 裡不能同名
    assert bob.patch(url, json={"name": "x"}).status_code == 403
    renamed = carol.patch(url, json={"name": "季報"})
    assert renamed.status_code == 200 and renamed.json()["name"] == "季報"
    assert any(w["name"] == "季報" for w in carol.get("/api/workbooks").json())
    # 照原值送回來的欄位不算修改：擁有者送整份表單時只改有變的；管不了這份報表的人連原值也送不了
    # （回應裡有報表的權限）
    assert carol.patch(url, json={"name": "季報", "owner": "carol"}).status_code == 200
    assert carol.patch(url, json={"owner": "CAROL"}).json()["owner"] == "carol"  # 只差大小寫：不變
    assert bob.patch(url, json={"name": "季報"}).status_code == 403
    assert bob.patch(url, json={}).status_code == 403

    # 移動：要能發布到目的地的 Project
    assert carol.patch(url, json={"project": "p-sales"}).status_code == 403
    rules = [{"grantee": {"kind": "group", "name": "Sales"}, "capabilities": {"Write": "Allow"}}]
    assert amy.patch("/api/admin/projects/p-sales", json={"rules": rules}).status_code == 200
    mine = carol.get(f"/api/reports/{report}/manage").json()
    assert mine["can"]["move"] and mine["projects"] == [{"id": "p-sales", "path": "Sales"}]
    assert carol.get("/api/manage/reports").json() == {report: mine["can"]}
    moved = carol.patch(url, json={"project": "p-sales"})
    assert moved.status_code == 200 and moved.json()["project_path"] == "Sales"
    # bob（Viewer）不能發布，也不是擁有者
    assert bob.patch(url, json={"project": "default"}).status_code == 403

    # 設權限：開放給 bob 檢視
    assert all(w["id"] != report for w in bob.get("/api/workbooks").json())
    shared = carol.patch(
        url,
        json={
            "rules": [
                {"grantee": {"kind": "user", "name": "bob"}, "capabilities": {"Read": "Allow"}}
            ]
        },
    )
    assert shared.status_code == 200, shared.text
    assert any(w["id"] == report for w in bob.get("/api/workbooks").json())

    # 換擁有者：要是站台的使用者；交出去之後原來的擁有者就不能管了
    assert carol.patch(url, json={"owner": "nobody"}).status_code == 422
    assert carol.patch(url, json={"owner": "bob"}).status_code == 200
    assert not any(carol.get(f"/api/reports/{report}/manage").json()["can"].values())
    assert carol.get("/api/manage/reports").json() == {}
    assert list(bob.get("/api/manage/reports").json()) == [report]
    assert carol.patch(url, json={"name": "y"}).status_code == 403
    assert carol.delete(url).status_code == 403
    # 新的擁有者可以刪除
    assert bob.get(f"/api/reports/{report}/manage").json()["can"]["delete"]
    assert bob.delete(url).status_code == 204
    # 修改都記在站台的修改紀錄
    actions = [c["action"] for c in amy.get("/api/admin/changes").json()]
    assert {"report.update", "report.permissions", "report.delete"} & set(actions) >= {
        "report.update",
        "report.delete",
    }


def test_project_owner_and_leader_manage_their_projects(tmp_path: Path) -> None:
    """Project 的擁有者與 Project Leader 管理自己的 Project（Tableau 的「Manage Permissions with Projects」）：
    改名、移動、設權限、在裡面新增 Project、刪除巢狀的 Project；最上層的只有站台管理員能新增與刪除，
    換擁有者只有現在的擁有者與站台管理員，站台角色不能發布的人不算負責人。"""
    app = make_app(tmp_path)
    amy, bob, carol = login(app, "amy"), login(app, "bob"), login(app, "carol")
    assert (
        amy.post(
            "/api/admin/users",
            json={"name": "dan", "site_role": "ExplorerCanPublish", "groups": []},
        ).status_code
        == 201
    )
    dan = login(app, "dan")
    nothing = dict.fromkeys(("rename", "move", "owner", "permissions", "delete", "create"), False)
    everything = dict.fromkeys(nothing, True)

    def create(client: TestClient, name: str, parent: str | None, **more: str) -> dict[str, Any]:
        made = client.post("/api/admin/projects", json={"name": name, "parent": parent, **more})
        assert made.status_code == 201, made.text
        return made.json()

    def patch(client: TestClient, project: str, **body: Any) -> Any:
        return client.patch(f"/api/admin/projects/{project}", json=body)

    # 擁有者要能發布：Viewer 不能擁有 Project（管理員指定時也一樣）
    refused = amy.post(
        "/api/admin/projects", json={"name": "華北", "parent": "p-sales", "owner": "bob"}
    )
    assert refused.status_code == 422 and "Viewer" in refused.json()["detail"]
    north = create(amy, "華北", "p-sales", owner="carol")["id"]
    finance = create(amy, "Finance", None, owner="carol")["id"]
    assert patch(amy, finance, owner="bob").status_code == 422

    # 站台管理員什麼都能做，也能新增最上層的 Project；沒有登入、沒有負責的 Project 的人什麼都沒有
    listed = amy.get("/api/manage/projects").json()
    assert listed["top"] is True and set(listed["projects"]) == {
        "default",
        "p-sales",
        north,
        finance,
    }
    assert listed["projects"][north] == {
        "can": everything,
        "parent": "p-sales",
        "path": "Sales / 華北",
    }
    assert dan.get("/api/manage/projects").json() == {"top": False, "projects": {}}
    assert TestClient(app).get("/api/manage/projects").status_code == 401
    assert dan.get(f"/api/projects/{north}/manage").json() == {"can": nothing}
    assert carol.get("/api/projects/nope/manage").status_code == 404

    # 擁有者：巢狀的 Project 全部可以，最上層的不能刪除；不能新增最上層的 Project
    mine = carol.get("/api/manage/projects").json()
    assert mine["top"] is False and set(mine["projects"]) == {north, finance}
    assert mine["projects"][north]["can"] == everything
    assert mine["projects"][finance]["can"] == {**everything, "delete": False}
    detail = carol.get(f"/api/projects/{north}/manage").json()
    assert (detail["path"], detail["owner"], detail["parent"]) == (
        "Sales / 華北",
        "carol",
        "p-sales",
    )
    # 可以移去的：自己負責的、不在它自己裡面的；非管理員不能移到最上層
    assert detail["targets"] == [{"id": finance, "path": "Finance"}] and detail["top"] is False
    # 可以當擁有者的：站台角色能發布的（bob 是 Viewer），只有名稱
    assert [u["name"] for u in detail["owners"]] == ["amy", "carol", "dan"]
    assert set(detail["owners"][0]) == {"name", "domain", "full_name"}
    assert [u["name"] for u in detail["users"]] == ["amy", "bob", "carol", "dan"]
    assert [g["name"] for g in detail["groups"]] == ["Sales"]
    assert "ProjectLeader" in detail["project_capabilities"]
    assert "Read" in detail["workbook_capabilities"]
    assert detail["content_permissions"] in detail["modes"] and detail["managed_by"] is None
    assert detail["workbook_defaults"][0]["grantee"]["name"] == "Sales"  # 沿用上層的

    # 在自己的 Project 裡新增：擁有者是自己；別人的 Project 與最上層不行
    area = create(carol, "一區", north)
    assert (area["path"], area["owner"]) == ("Sales / 華北 / 一區", "carol")
    area = area["id"]
    for body in (
        {"name": "最上層", "parent": None},
        {"name": "別人的", "parent": "p-sales"},
        {"name": "給別人", "parent": north, "owner": "dan"},
    ):
        assert carol.post("/api/admin/projects", json=body).status_code == 403, body
    assert dan.post("/api/admin/projects", json={"name": "x", "parent": north}).status_code == 403

    # 改名、設權限（把 dan 設成 Project Leader、bob 也設）；別人的 Project 不行
    assert patch(carol, north, name="North").json()["path"] == "Sales / North"
    assert patch(carol, "p-sales", name="x").status_code == 403
    assert patch(carol, "p-sales").status_code == 403  # 什麼都沒改也不給別人的 Project 的資料
    assert patch(dan, north, name="x").status_code == 403
    leaders = [
        {"grantee": {"kind": "user", "name": name}, "capabilities": {"ProjectLeader": "Allow"}}
        for name in ("dan", "bob")
    ]
    assert patch(carol, north, rules=leaders).status_code == 200

    # Project Leader：負責人的身分往下套用到巢狀的 Project；不能換擁有者
    led = dan.get("/api/manage/projects").json()["projects"]
    assert set(led) == {north, area}
    # 沒有別的地方可以移去（負責的只有 North 與它裡面的）就沒有「移動」
    assert led[north]["can"] == {**everything, "owner": False, "move": False}
    assert led[area]["can"] == {**everything, "owner": False, "move": False}
    assert "owners" not in dan.get(f"/api/projects/{north}/manage").json()
    assert patch(dan, north, owner="dan").status_code == 403
    assert patch(dan, area, name="第一區").json()["path"] == "Sales / North / 第一區"
    # 站台角色不能發布的 Project Leader（bob 是 Viewer）不能管理，但看得到這個 Project
    assert bob.get("/api/manage/projects").json() == {"top": False, "projects": {}}
    assert patch(bob, north, name="x").status_code == 403
    assert bob.delete(f"/api/admin/projects/{area}").status_code == 403
    assert north in [p["id"] for p in bob.get("/api/home/projects").json()]
    # 負責人在探索看得到自己負責的 Project（沒有報表的也是）與它們的上層
    assert [p["path"] for p in dan.get("/api/home/projects").json()] == [
        "Sales",
        "Sales / North",
        "Sales / North / 第一區",
    ]
    assert finance in [p["id"] for p in carol.get("/api/home/projects").json()]

    # 移動：要是來源與目的地的負責人；非管理員不能移到最上層，也不能移進自己裡面
    assert patch(dan, area, parent=finance, move=True).status_code == 403
    assert patch(carol, north, parent=None, move=True).status_code == 403
    assert patch(carol, north, parent="p-sales", move=True).status_code == 200  # 原地：沒有移動
    assert patch(carol, north, parent="default", move=True).status_code == 403
    assert patch(carol, north, parent=area, move=True).status_code == 422
    moved = patch(carol, north, parent=finance, move=True)
    assert moved.status_code == 200 and moved.json()["path"] == "Finance / North"

    # 上層鎖定權限（含巢狀的 Project）：巢狀 Project 的權限要在上層設定
    assert patch(carol, finance, content_permissions="LockedToProject").status_code == 200
    locked = patch(carol, north, rules=[])
    assert locked.status_code == 409 and "Finance" in locked.json()["detail"]
    assert carol.get(f"/api/projects/{north}/manage").json()["managed_by"] == {
        "id": finance,
        "path": "Finance",
    }
    assert patch(carol, finance, content_permissions="ManagedByOwner").status_code == 200

    # 刪除：巢狀的可以，最上層的只有站台管理員
    assert dan.delete(f"/api/admin/projects/{area}").status_code == 204
    top = carol.delete(f"/api/admin/projects/{finance}")
    assert top.status_code == 403 and "最上層" in top.json()["detail"]

    # 換擁有者：現在的擁有者可以（交出去之後就不能管理了），新的擁有者要能發布
    assert patch(carol, north, owner="bob").status_code == 422
    assert patch(carol, north, owner="dan").json()["owner"] == "dan"
    assert (
        carol.get(f"/api/projects/{north}/manage").json()["can"]["owner"] is False
    )  # 還是上層的擁有者
    assert patch(carol, north, owner="carol").status_code == 403
    assert dan.get(f"/api/projects/{north}/manage").json()["can"]["owner"] is True
    # 修改紀錄記下是誰做的
    latest = amy.get("/api/admin/changes").json()[0]
    assert (latest["user"], latest["action"], latest["target"]) == (
        "carol",
        "project.update",
        north,
    )


def test_effective_permissions_and_user_details(tmp_path: Path, package: Path) -> None:
    """有效權限（一位使用者對一份報表每一項能力的結果與原因），以及修改使用者的顯示名稱與 email。"""
    app = make_app(tmp_path)
    amy, bob, carol = login(app, "amy"), login(app, "bob"), login(app, "carol")
    published = amy.post(
        "/api/reports/publish",
        params={"name": "Superstore", "project": "p-sales"},
        content=package.read_bytes(),
        headers={"Content-Type": "application/vnd.tmig.tmigx"},
    )
    assert published.status_code == 200, published.text
    report = published.json()["report"]["id"]
    rules = [
        {"grantee": {"kind": "group", "name": "Sales"}, "capabilities": {"Read": "Allow"}},
        {"grantee": {"kind": "user", "name": "bob"}, "capabilities": {"ExportData": "Deny"}},
    ]
    assert amy.patch(f"/api/admin/reports/{report}", json={"rules": rules}).status_code == 200

    def effective(client: TestClient, user: str) -> dict[str, tuple[bool, str]]:
        response = client.get("/api/admin/effective", params={"report": report, "user": user})
        assert response.status_code == 200, response.text
        return {
            c["capability"]: (c["allowed"], c["reason"]) for c in response.json()["capabilities"]
        }

    of_bob = effective(amy, "bob")
    assert of_bob["Read"] == (True, "群組「Sales」的規則：允許")
    assert of_bob["ExportData"] == (False, "使用者本人的規則：拒絕")
    assert of_bob["Delete"] == (False, "沒有規則允許")
    assert set(effective(amy, "amy").values()) == {(True, "站台管理員")}
    # 每一項能力都有中文的名稱；回應帶著這個人的站台角色與群組
    detail = amy.get("/api/admin/effective", params={"report": report, "user": "bob"}).json()
    assert detail["site_role"] == "Viewer" and "Sales" in detail["groups"]
    assert all(c["label"] for c in detail["capabilities"])
    # 擁有者：全部允許；換擁有者之後跟著變
    assert amy.patch(f"/api/admin/reports/{report}", json={"owner": "carol"}).status_code == 200
    assert set(effective(amy, "carol").values()) == {(True, "擁有者")}
    # 能設定這份報表權限的人（擁有者）可以看，其他人不行
    assert effective(carol, "bob")["Read"][0] is True
    denied = bob.get("/api/admin/effective", params={"report": report, "user": "bob"})
    assert denied.status_code == 403
    # 不存在的使用者、報表，沒有指定對象
    params = {"report": report, "user": "nobody"}
    assert amy.get("/api/admin/effective", params=params).status_code == 422
    params = {"report": "nope", "user": "bob"}
    assert amy.get("/api/admin/effective", params=params).status_code == 404
    assert amy.get("/api/admin/effective", params={"user": "bob"}).status_code == 422
    # Tableau 匯入的 workbook：只有站台管理員；不顯示分頁時附每個 view 看不看得到
    legacy = amy.get("/api/admin/effective", params={"workbook": "w-legacy", "user": "bob"})
    assert legacy.status_code == 200, legacy.text
    assert {c["capability"]: c["allowed"] for c in legacy.json()["capabilities"]}["Read"] is True
    assert legacy.json()["views"] == [{"name": "Overview", "allowed": False}]
    params = {"workbook": "w-legacy", "user": "bob"}
    assert carol.get("/api/admin/effective", params=params).status_code == 403

    # 修改使用者的顯示名稱與 email（建立之後也可以改）；email 要像信箱，清空就是沒有
    changed = amy.patch(
        "/api/admin/users/bob", json={"full_name": "Bob Chen", "email": "bob@example.com"}
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["full_name"], changed.json()["email"]) == ("Bob Chen", "bob@example.com")
    assert amy.patch("/api/admin/users/bob", json={"email": "not-an-email"}).status_code == 422
    cleared = amy.patch("/api/admin/users/bob", json={"full_name": "", "email": ""}).json()
    assert (cleared["full_name"], cleared["email"]) == (None, None)
    assert carol.patch("/api/admin/users/bob", json={"full_name": "x"}).status_code == 403
