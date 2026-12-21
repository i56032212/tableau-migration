"""首頁與報表頁的資料：報表的 Project、擁有者、修改時間與檢視次數，依 Project 瀏覽，報表頁的摘要。"""

from __future__ import annotations

import datetime as dt
import shutil
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmig.access.directory import Directory
from tmig.access.permissions import Permissions
from tmig.ir import load_ir
from tmig_service.app import create_app
from tmig_service.auth import AuthSettings
from tmig_service.store import ReportStore

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "fixtures" / "superstore_demo"
BOARD = load_ir(DEMO / "golden.ir.json").dashboards[0].id

DIRECTORY = {
    "users": [
        {"name": "amy", "site_role": "SiteAdministratorCreator", "groups": ["All Users"]},
        {"name": "bob", "site_role": "Viewer", "groups": ["All Users"]},
        {"name": "carol", "site_role": "Explorer", "groups": ["All Users", "Analysts"]},
    ]
}


def read(group: str) -> list[dict[str, Any]]:
    return [{"grantee": {"kind": "group", "name": group}, "capabilities": {"Read": "Allow"}}]


# Sales ─ 華北（巢狀）；Finance 只有 Analysts 看得到
PERMISSIONS = {
    "projects": [
        {"id": "sales", "name": "Sales", "owner": "amy", "workbook_defaults": read("All Users")},
        {
            "id": "north",
            "name": "華北",
            "parent": "sales",
            "owner": "amy",
            "workbook_defaults": read("All Users"),
        },
        {"id": "finance", "name": "Finance", "owner": "amy", "workbook_defaults": read("Analysts")},
        {"id": "empty", "name": "還沒有報表", "owner": "amy"},
    ],
    "workbooks": [
        {
            "id": "w1",
            "name": "superstore_demo",
            "project": "sales",
            "owner": "carol",
            "rules": read("All Users"),
        }
    ],
}


def demo_fixtures(tmp_path: Path) -> Path:
    fixtures = tmp_path / "fixtures"
    target = fixtures / "superstore_demo"
    target.mkdir(parents=True)
    for name in ("golden.ir.json", "cases.yaml"):
        shutil.copy(DEMO / name, target / name)
    shutil.copytree(DEMO / "data", target / "data")
    return fixtures


def demo_package(tmp_path: Path) -> Path:
    """示範報表的報表套件（發布到報表庫用）。"""
    from tmig.package import write_package
    from tmig.verify.run import ensure_data, load_fixture_ir

    work = tmp_path / "work"
    work.mkdir()
    shutil.copy(DEMO / "superstore_demo.twbx", work / "demo.twbx")
    packed = load_fixture_ir(work)
    ensure_data(work, packed)
    package = tmp_path / "demo.tmigx"
    write_package(package, packed, work)
    return package


def settings() -> AuthSettings:
    return AuthSettings(
        mode="dev",
        directory=Directory.model_validate(DIRECTORY),
        permissions=Permissions.model_validate(PERMISSIONS),
    )


def login(app: FastAPI, user: str) -> TestClient:
    client = TestClient(app)
    assert client.post("/auth/dev", json={"username": user}).status_code == 200
    return client


def publish(client: TestClient, package: Path, name: str, project: str) -> str:
    response = client.post(
        "/api/reports/publish",
        params={"name": name, "project": project},
        content=package.read_bytes(),
        headers={"Content-Type": "application/vnd.tmig.tmigx"},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["report"]["id"])


def test_report_list_has_project_owner_modified_and_visits(tmp_path: Path) -> None:
    app = create_app(
        demo_fixtures(tmp_path),
        tmp_path / "no-web",
        auth=settings(),
        store=ReportStore(tmp_path / "store"),
        usage_dir=tmp_path / "usage",
    )
    amy = login(app, "amy")
    package = demo_package(tmp_path)
    north = publish(amy, package, "North Weekly", "north")
    finance = publish(amy, package, "Finance Monthly", "finance")

    by_id = {w["id"]: w for w in amy.get("/api/workbooks").json()}
    assert set(by_id) == {"superstore_demo", north, finance}
    # fixtures 的報表：Project 與擁有者取自 Tableau Server 匯出的權限，修改時間是報表定義的時間
    demo = by_id["superstore_demo"]
    assert (demo["project"], demo["project_name"], demo["owner"]) == ("sales", "Sales", "carol")
    assert dt.datetime.fromisoformat(demo["modified_at"]).tzinfo is not None
    assert demo["visits"] == 0
    # 發布的報表：Project 的完整名稱、擁有者是發布的人、修改時間是這一版的發布時間
    weekly = by_id[north]
    assert (weekly["project"], weekly["project_name"]) == ("north", "Sales / 華北")
    assert weekly["owner"] == "amy"
    assert weekly["modified_at"] == weekly["published"]["published_at"]

    # 檢視次數：開啟一次算一次（清單與報表頁相同）
    for _ in range(2):
        assert amy.post(f"/api/workbooks/{north}/views/{BOARD}/visit").status_code == 204
    assert {w["id"]: w["visits"] for w in amy.get("/api/workbooks").json()}[north] == 2
    summary = amy.get(f"/api/workbooks/{north}/summary").json()
    assert summary["visits"] == 2 and summary["name"] == "North Weekly"
    assert [d["id"] for d in summary["dashboards"]] == [BOARD]
    # 重新啟動之後從使用紀錄算回來
    again = login(
        create_app(
            demo_fixtures(tmp_path / "again"),
            tmp_path / "no-web",
            auth=settings(),
            store=ReportStore(tmp_path / "store"),
            usage_dir=tmp_path / "usage",
        ),
        "amy",
    )
    assert again.get(f"/api/workbooks/{north}/summary").json()["visits"] == 2

    # Project：看得到的報表所在的 Project 與上層（上層在前），附擁有者；沒有報表的 Project 不列
    carol = login(app, "carol")
    projects = carol.get("/api/home/projects").json()
    assert [(p["id"], p["parent"], p["path"], p["owner"]) for p in projects] == [
        ("sales", None, "Sales", "amy"),
        ("north", "sales", "Sales / 華北", "amy"),
        ("finance", None, "Finance", "amy"),
    ]
    # 站台管理員看得到全部的 Project：沒有報表的也要能在探索裡管理
    assert [p["id"] for p in amy.get("/api/home/projects").json()] == [
        "sales",
        "north",
        "finance",
        "empty",
    ]
    # bob 看不到 Finance 的報表，也就看不到 Finance
    bob = login(app, "bob")
    assert {w["id"] for w in bob.get("/api/workbooks").json()} == {"superstore_demo", north}
    assert [p["id"] for p in bob.get("/api/home/projects").json()] == ["sales", "north"]
    assert bob.get(f"/api/workbooks/{finance}/summary").status_code == 404
    assert bob.get(f"/api/workbooks/{north}/summary").json()["owner"] == "amy"


def test_report_list_without_projects_or_usage() -> None:
    """沒有權限檔、報表庫與使用紀錄的伺服器（tmig serve 的預設）：沒有 Project 與擁有者，檢視次數是 None。"""
    client = TestClient(create_app(ROOT / "fixtures", ROOT / "no-web-dist"))
    demo = client.get("/api/workbooks").json()[0]
    assert demo["id"] == "superstore_demo"
    assert demo["project"] is None and demo["project_name"] is None and demo["owner"] is None
    assert demo["visits"] is None and demo["modified_at"]
    assert client.get("/api/home/projects").json() == []
    summary = client.get("/api/workbooks/superstore_demo/summary").json()
    assert summary == demo
    assert client.get("/api/workbooks/nope/summary").status_code == 404
