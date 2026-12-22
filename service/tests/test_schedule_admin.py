"""排程管理：排程、萃取更新工作與訂閱在新平台上管理；排程器讀報表庫中的排程資料、處理「立即執行」，
連續失敗時暫停並寄信通知。"""

from __future__ import annotations

import datetime as dt
import json
import shutil
import threading
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tmig.access.directory import Directory
from tmig.access.permissions import Permissions
from tmig.cli import main
from tmig.package import write_package
from tmig.schedule.model import Schedule, ScheduleError, ScheduleFile
from tmig.schedule.runner import Job, Scheduler, once_job, queued, request_run
from tmig.verify.run import ensure_data, load_fixture_ir
from tmig_service.app import create_app
from tmig_service.auth import AuthSettings
from tmig_service.schedules import FailurePolicy, ScheduleStore, StoreJobs
from tmig_service.site import SiteStore
from tmig_service.store import ReportStore
from tmig_service.subscriptions import MailSettings

ROOT = Path(__file__).resolve().parents[2]
DEMO = ROOT / "fixtures" / "superstore_demo" / "superstore_demo.twbx"
TPE = ZoneInfo("Asia/Taipei")

DIRECTORY = {
    "source": "test",
    "users": [
        {
            "name": "amy",
            "email": "amy@example.com",
            "site_role": "SiteAdministratorCreator",
            "groups": ["All Users"],
        },
        {"name": "bob", "site_role": "Viewer", "groups": ["All Users", "Sales"]},
        {
            "name": "carol",
            "email": "carol@example.com",
            "site_role": "Creator",
            "groups": ["All Users", "Sales"],
        },
        {"name": "dan", "email": "dan@example.com", "site_role": "Viewer", "groups": ["All Users"]},
    ],
}
PERMISSIONS = {
    "projects": [
        {"id": "default", "name": "預設"},
        {
            "id": "p-sales",
            "name": "Sales",
            "workbook_defaults": [
                {"grantee": {"kind": "group", "name": "Sales"}, "capabilities": {"Read": "Allow"}}
            ],
        },
    ]
}
DAILY = {"kind": "daily", "start": "06:00:00"}
MONDAY = {"kind": "weekly", "start": "08:00:00", "weekdays": ["Monday"]}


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
    assert client.post("/auth/dev", json={"username": user}).status_code == 200
    return client


def publish(client: TestClient, package: Path, project: str = "p-sales") -> str:
    response = client.post(
        "/api/reports/publish",
        params={"name": "Superstore", "project": project},
        content=package.read_bytes(),
        headers={"Content-Type": "application/vnd.tmig.tmigx"},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["report"]["id"])


def test_schedule_store_lock_and_validation(tmp_path: Path) -> None:
    store = ScheduleStore(tmp_path)
    assert store.data().schedules == []

    def add(prefix: str) -> None:
        for n in range(15):

            def apply(data: ScheduleFile, n: int = n) -> None:
                data.schedules.append(
                    Schedule.model_validate(
                        {"id": f"{prefix}{n}", "name": f"{prefix}{n}", "frequency": DAILY}
                    )
                )

            store.change("amy", "schedule.create", f"{prefix}{n}", apply, log=False)

    # 兩個執行緒（模擬查詢服務與排程器）同時修改：每一筆都留下來
    threads = [threading.Thread(target=add, args=(p,)) for p in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(ScheduleStore(tmp_path).data().schedules) == 30
    assert not (tmp_path / "schedules.lock").exists()

    def duplicate(data: ScheduleFile) -> None:
        data.schedules.append(
            Schedule.model_validate({"id": "a0x", "name": "A0", "frequency": DAILY})
        )

    with pytest.raises(ScheduleError, match="名稱重複"):
        store.change("amy", "schedule.create", "x", duplicate)
    assert len(store.data().schedules) == 30


def test_admin_manages_schedules_and_tasks(tmp_path: Path, package: Path) -> None:
    app = make_app(tmp_path)
    amy = login(app, "amy")
    report = publish(amy, package)
    assert login(app, "bob").get("/api/admin/schedules").status_code == 403
    # 沒有時區時不能新增排程
    early = amy.post("/api/admin/schedules", json={"name": "每天", "frequency": DAILY})
    assert early.status_code == 422 and "時區" in early.json()["detail"]
    assert (
        amy.patch("/api/admin/schedule-settings", json={"timezone": "Mars/Base"}).status_code == 422
    )
    assert (
        amy.patch("/api/admin/schedule-settings", json={"timezone": "Asia/Taipei"}).status_code
        == 200
    )
    daily = amy.post(
        "/api/admin/schedules", json={"name": "每天 6 點", "kind": "Extract", "frequency": DAILY}
    )
    assert daily.status_code == 201, daily.text
    assert daily.json()["description"] == "每天 06:00" and daily.json()["next_run"]
    assert daily.json()["execution"] == "Parallel"
    weekly = amy.post(
        "/api/admin/schedules",
        json={
            "name": "每週一",
            "kind": "Subscription",
            "frequency": MONDAY,
            "priority": 20,
            "execution": "Serial",
        },
    ).json()
    assert weekly["execution"] == "Serial"
    assert (
        amy.post("/api/admin/schedules", json={"name": "每天 6 點", "frequency": DAILY}).status_code
        == 422
    )
    bad = amy.post(
        "/api/admin/schedules",
        json={"name": "壞的", "frequency": {"kind": "weekly", "start": "08:00"}},
    )
    assert bad.status_code == 422

    # 萃取更新工作：報表要有萃取型的資料源；排程的類型要相符
    wrong = amy.post("/api/admin/extract-tasks", json={"report": report, "schedule": weekly["id"]})
    assert wrong.status_code == 422 and "不是萃取更新的排程" in wrong.json()["detail"]
    task = amy.post(
        "/api/admin/extract-tasks",
        json={"report": report, "schedule": daily.json()["id"], "refresh": "incremental"},
    )
    assert task.status_code == 201, task.text
    body = task.json()
    assert body["targets"] == ["Superstore／ds_orders"]
    assert body["problem"] is None and body["next_run"]
    overview = amy.get("/api/admin/schedules").json()
    assert overview["timezone"] == "Asia/Taipei"
    assert (overview["workers"], overview["default_workers"]) == (None, 2)
    assert overview["scheduler"]["running"] is False

    # 同時執行的工作數上限：排程器每次檢查時重讀；null 改回預設值
    settings = amy.patch("/api/admin/schedule-settings", json={"workers": 4})
    assert settings.status_code == 200 and settings.json()["workers"] == 4
    assert ScheduleStore(tmp_path / "store").data().workers == 4
    assert ScheduleStore(tmp_path / "store").data().timezone == "Asia/Taipei"  # 時區不變
    for bad_settings in ({"workers": 0}, {"workers": 33}, {}, {"timezone": None}):
        assert amy.patch("/api/admin/schedule-settings", json=bad_settings).status_code == 422, (
            bad_settings
        )
    assert (
        login(app, "bob").patch("/api/admin/schedule-settings", json={"workers": 8}).status_code
        == 403
    )
    assert (
        amy.patch("/api/admin/schedule-settings", json={"workers": None}).json()["workers"] is None
    )
    serial = amy.patch(f"/api/admin/schedules/{weekly['id']}", json={"execution": "Parallel"})
    assert serial.json()["execution"] == "Parallel"
    assert [s["tasks"] for s in overview["schedules"]] == [1, 0]
    assert any(r["id"] == report and r["datasources"] for r in overview["reports"])

    # 立即執行：排入排程器的佇列
    run = amy.post(f"/api/admin/jobs/{body['job']}/run")
    assert run.status_code == 202
    assert [q["job"] for q in queued(tmp_path / "store" / "schedule-state")] == [body["job"]]
    assert login(app, "dan").post(f"/api/admin/jobs/{body['job']}/run").status_code == 403
    # 整個排程立即執行：排程上的工作各自排入佇列
    whole = amy.post(f"/api/admin/schedules/{daily.json()['id']}/run")
    assert whole.status_code == 202 and whole.json()["queued"] == [body["job"]]
    assert whole.json()["skipped"] == []
    assert len(queued(tmp_path / "store" / "schedule-state")) == 2
    assert amy.post("/api/admin/schedules/nope/run").status_code == 404
    assert (
        login(app, "dan").post(f"/api/admin/schedules/{daily.json()['id']}/run").status_code == 403
    )

    # 排程還有工作時不能刪除；暫停、繼續工作
    busy = amy.delete(f"/api/admin/schedules/{daily.json()['id']}")
    assert busy.status_code == 422 and "還有 1 個工作" in busy.json()["detail"]
    paused = amy.patch(f"/api/admin/extract-tasks/{body['id']}", json={"suspended": True}).json()
    assert paused["suspended"] is True and paused["next_run"] is None
    # 暫停的工作不跟著排程立即執行，在回應中列出
    idle = amy.post(f"/api/admin/schedules/{daily.json()['id']}/run").json()
    assert idle["queued"] == [] and [s["reason"] for s in idle["skipped"]] == ["已暫停"]
    assert idle["skipped"][0]["job"] == body["job"]
    edited = amy.patch(
        f"/api/admin/extract-tasks/{body['id']}", json={"suspended": False, "refresh": "full"}
    ).json()
    assert (edited["suspended"], edited["refresh"]) == (False, "full")
    # 改排程的頻率
    changed = amy.patch(
        f"/api/admin/schedules/{daily.json()['id']}",
        json={
            "frequency": {
                "kind": "hourly",
                "start": "08:00:00",
                "end": "18:00:00",
                "every_hours": 2,
            }
        },
    ).json()
    assert changed["description"] == "每天 08:00–18:00 每 2 小時"
    assert amy.delete(f"/api/admin/extract-tasks/{body['id']}").status_code == 204
    assert amy.delete(f"/api/admin/schedules/{daily.json()['id']}").status_code == 204
    actions = [c["action"] for c in amy.get("/api/admin/changes").json()]
    assert actions[:4] == ["schedule.delete", "task.delete", "schedule.update", "task.update"]
    assert "task.run" in actions and "schedule.settings" in actions
    assert actions.count("schedule.run") == 1  # 沒有排入任何工作的那一次不記


def test_self_service_subscriptions(tmp_path: Path, package: Path) -> None:
    app = make_app(tmp_path)
    amy = login(app, "amy")
    report = publish(amy, package)
    amy.patch("/api/admin/schedule-settings", json={"timezone": "Asia/Taipei"})
    weekly = amy.post(
        "/api/admin/schedules", json={"name": "每週一", "kind": "Subscription", "frequency": MONDAY}
    ).json()
    extract = amy.post(
        "/api/admin/schedules", json={"name": "每天", "kind": "Extract", "frequency": DAILY}
    ).json()
    bob = login(app, "bob")
    options = bob.get("/api/subscription-options", params={"report": report}).json()
    assert [s["name"] for s in options["schedules"]] == ["每週一"]  # 只列出訂閱的排程
    assert (options["email"], options["can_subscribe_others"]) == (None, False)
    # 沒有權限檢視報表的人看不到
    assert (
        login(app, "dan").get("/api/subscription-options", params={"report": report}).status_code
        == 404
    )

    view = {"report": report, "view": "銷售總覽", "schedule": weekly["id"], "subject": "週報"}
    no_mail = bob.post("/api/subscriptions", json=view)
    assert no_mail.status_code == 422 and "email" in no_mail.json()["detail"]
    amy.patch("/api/admin/users/bob", json={"email": "bob@example.com"})
    created = bob.post("/api/subscriptions", json=view)
    assert created.status_code == 201, created.text
    mine = created.json()["subscriptions"][0]
    assert (mine["user"], mine["view"], mine["schedule_name"]) == ("bob", "銷售總覽", "每週一")
    assert mine["problem"] is None and mine["next_run"]
    assert (
        bob.post("/api/subscriptions", json={**view, "schedule": extract["id"]}).status_code == 422
    )
    assert bob.post("/api/subscriptions", json={**view, "view": "沒有"}).status_code == 422
    # 只有擁有者、Project Leader 與管理員可以替別人訂閱；訂閱者要有權限
    assert bob.post("/api/subscriptions", json={**view, "users": ["carol"]}).status_code == 403
    denied = amy.post("/api/subscriptions", json={**view, "users": ["dan"]})
    assert denied.status_code == 422 and "沒有檢視這個 view 的權限" in denied.json()["detail"]
    others = amy.post(
        "/api/subscriptions",
        json={**view, "view": None, "users": ["carol"], "attach_pdf": True, "page_size": "A3"},
    )
    assert others.status_code == 201, others.text
    carol_sub = others.json()["subscriptions"][0]
    assert (carol_sub["content_kind"], carol_sub["page_size"]) == ("workbook", "A3")

    listed = bob.get("/api/subscriptions").json()
    assert [s["id"] for s in listed["subscriptions"]] == [mine["id"]]
    updated = bob.patch(
        f"/api/subscriptions/{mine['id']}", json={"subject": "我的週報", "suspended": True}
    )
    assert updated.status_code == 200 and updated.json()["suspended"] is True
    assert (
        bob.patch(f"/api/subscriptions/{carol_sub['id']}", json={"subject": "x"}).status_code == 403
    )
    assert (
        bob.patch(f"/api/subscriptions/{mine['id']}", json={"attach_image": False}).status_code
        == 422
    )
    assert bob.delete(f"/api/subscriptions/{carol_sub['id']}").status_code == 403
    assert bob.delete(f"/api/subscriptions/{mine['id']}").status_code == 204
    overview = amy.get("/api/admin/schedules").json()
    assert [s["user"] for s in overview["subscriptions"]] == ["carol"]


class Clock:
    def __init__(self, now: dt.datetime) -> None:
        self.now = now

    def __call__(self) -> dt.datetime:
        return self.now


def test_scheduler_reads_store_queue_and_suspends(tmp_path: Path, package: Path) -> None:
    """排程器（報表庫模式）：修改立即生效、處理立即執行、連續失敗暫停並寄信。"""
    app = make_app(tmp_path)
    amy = login(app, "amy")
    report = publish(amy, package)
    amy.patch("/api/admin/schedule-settings", json={"timezone": "Asia/Taipei"})
    daily = amy.post(
        "/api/admin/schedules", json={"name": "每天", "kind": "Extract", "frequency": DAILY}
    ).json()
    weekly = amy.post(
        "/api/admin/schedules", json={"name": "每週一", "kind": "Subscription", "frequency": MONDAY}
    ).json()
    amy.patch(f"/api/admin/reports/{report}", json={"owner": "carol"})
    task = amy.post(
        "/api/admin/extract-tasks", json={"report": report, "schedule": daily["id"]}
    ).json()
    sub = amy.post(
        "/api/subscriptions",
        json={"report": report, "view": "銷售總覽", "schedule": weekly["id"], "users": ["amy"]},
    ).json()["subscriptions"][0]

    root = tmp_path / "store"
    schedules = ScheduleStore(root)
    sent: list[EmailMessage] = []
    mail = MailSettings(
        host="smtp.invalid", sender="bi@example.com", site_url="https://bi.example.com"
    )
    policy = FailurePolicy(
        schedules, SiteStore(root), mail, threshold=3, send=lambda m, _: sent.append(m)
    )
    calls: list[str] = []

    def failing(job: Job) -> str:
        calls.append(job.id)
        raise RuntimeError("來源資料庫無法連線")

    clock = Clock(dt.datetime(2026, 11, 2, 5, 0, tzinfo=TPE))  # 星期一
    source = StoreJobs(schedules, ReportStore(root), SiteStore(root), tmp_path / "fixtures")
    scheduler = Scheduler(
        [],
        "UTC",
        {"extract": failing, "subscription": failing},
        schedules.state_dir,
        clock,
        source=source,
        on_result=policy,
    )
    assert scheduler.tick() == []
    assert scheduler.due[task["job"]] == dt.datetime(2026, 11, 2, 6, 0, tzinfo=TPE)

    # 改排程的時間：排程器下一次檢查就依新的時間
    amy.patch(
        f"/api/admin/schedules/{daily['id']}",
        json={"frequency": {"kind": "daily", "start": "05:30:00"}},
    )
    scheduler.tick()
    assert scheduler.due[task["job"]] == dt.datetime(2026, 11, 2, 5, 30, tzinfo=TPE)

    # 立即執行（站台管理排入的）：記下觸發的人；失敗寄信給報表的擁有者
    assert amy.post(f"/api/admin/jobs/{task['job']}/run").status_code == 202
    records = scheduler.tick()
    assert [(r.job, r.trigger, r.requested_by, r.status) for r in records] == [
        (task["job"], "manual", "amy", "failed")
    ]
    assert queued(schedules.state_dir) == []
    assert sent[-1]["To"] == "carol@example.com" and "萃取更新失敗" in sent[-1]["Subject"]
    assert "連續失敗：1 次" in sent[-1].get_content()

    # 排程到期又失敗兩次：連續失敗 3 次後暫停，不再排程
    clock.now = dt.datetime(2026, 11, 2, 5, 31, tzinfo=TPE)
    scheduler.tick()
    clock.now = dt.datetime(2026, 11, 3, 5, 31, tzinfo=TPE)
    scheduler.tick()
    data = schedules.data()
    assert (
        data.extract_refreshes[0].consecutive_failures,
        data.extract_refreshes[0].suspended,
    ) == (3, True)
    assert "已暫停" in sent[-1].get_content()
    clock.now = dt.datetime(2026, 11, 4, 5, 31, tzinfo=TPE)
    assert [r.job for r in scheduler.tick()] == []
    overview = amy.get("/api/admin/schedules").json()
    assert overview["extract_tasks"][0]["suspended"] is True
    assert overview["extract_tasks"][0]["last_run"]["status"] == "failed"
    assert "task.suspend" in [c["action"] for c in amy.get("/api/admin/changes").json()]

    # 暫停中的工作也可以立即執行（確認問題排除了）；繼續後重新計算連續失敗
    assert amy.post(f"/api/admin/jobs/{task['job']}/run").status_code == 202
    scheduler.handlers["extract"] = lambda job: "已更新 10 列"
    assert [r.status for r in scheduler.tick()] == ["ok"]
    assert schedules.data().extract_refreshes[0].consecutive_failures == 0
    amy.patch(f"/api/admin/extract-tasks/{task['id']}", json={"suspended": False})
    assert schedules.data().extract_refreshes[0].suspended is False

    # 訂閱連續失敗：暫停時寄信給訂閱者（每次失敗不寄）
    before = len(sent)
    for _ in range(3):
        request_run(schedules.state_dir, sub["job"], "amy")
        scheduler.tick()
    subject = [m["Subject"] for m in sent[before:]]
    assert subject == ["訂閱已暫停：銷售總覽"]
    assert schedules.data().subscriptions[0].suspended is True
    # 執行紀錄與排程器的狀態
    # 執行紀錄：11/2（星期一）08:00 排程到期的一次，加上三次立即執行
    runs = amy.get("/api/admin/runs", params={"job": sub["job"]}).json()
    assert [r["trigger"] for r in runs] == ["manual", "manual", "manual", "schedule"]
    assert all(r["status"] == "failed" for r in runs)


def test_refresh_now_without_a_schedule(tmp_path: Path, package: Path) -> None:
    """立即重新整理（Tableau 對話框的 Refresh Now）：報表的擁有者不必先排程，排入佇列更新一次；排程器執行、
    記下結果，失敗時通知擁有者。站台上連一個排程都沒有也可以。"""
    app = make_app(tmp_path)
    amy, bob, carol = login(app, "amy"), login(app, "bob"), login(app, "carol")
    report = publish(amy, package)
    amy.patch(f"/api/admin/reports/{report}", json={"owner": "carol"})
    url = f"/api/reports/{report}/refresh-extracts"
    tasks = f"/api/reports/{report}/extract-tasks"
    # 選單的「重新整理萃取…」：擁有者有，看得到但管不了的人沒有
    assert carol.get("/api/manage/reports").json()[report]["extract"] is True
    assert carol.get(f"/api/reports/{report}/manage").json()["can"]["extract"] is True
    assert bob.get("/api/manage/reports").json() == {}
    refused = bob.post(url, json={})
    assert refused.status_code == 403 and "報表的擁有者" in refused.json()["detail"]
    assert carol.post("/api/reports/nope/refresh-extracts", json={}).status_code == 404
    assert carol.post(url, json={"refresh": "sometimes"}).status_code == 422
    assert carol.post(url, json={"schedule": "x"}).status_code == 422
    # 沒有排程也可以：排入佇列；同一種更新方式已經在排隊時不重複排
    assert carol.get(tasks).json()["schedules"] == []
    first = carol.post(url, json={})
    assert first.status_code == 202, first.text
    assert first.json()["job"] == f"extract:now:full:{report}"
    assert first.json()["already"] is False and first.json()["scheduler"]["running"] is False
    again = carol.post(url, json={"refresh": "full"}).json()
    assert (again["already"], again["queued"]) == (True, first.json()["queued"])
    assert carol.post(url, json={"refresh": "incremental"}).json()["already"] is False
    state = carol.get(tasks).json()
    assert state["refresh_now"] == {"queued": ["full", "incremental"], "last_run": None}
    assert state["tasks"] == []
    # 這不是排程的工作：不能從「立即執行」的端點執行
    assert amy.post(f"/api/admin/jobs/extract:now:full:{report}/run").status_code == 404

    root = tmp_path / "store"
    schedules = ScheduleStore(root)
    sent: list[EmailMessage] = []
    mail = MailSettings(
        host="smtp.invalid", sender="bi@example.com", site_url="https://bi.example.com"
    )
    policy = FailurePolicy(
        schedules, SiteStore(root), mail, threshold=3, send=lambda m, _: sent.append(m)
    )
    calls: list[tuple[str, str]] = []

    def failing(job: Job) -> str:
        assert job.task is not None and job.once
        calls.append((job.id, job.task.refresh))
        raise RuntimeError("來源資料庫無法連線")

    clock = Clock(dt.datetime(2026, 11, 2, 5, 0, tzinfo=TPE))
    source = StoreJobs(schedules, ReportStore(root), SiteStore(root), tmp_path / "fixtures")
    scheduler = Scheduler(
        [],
        "UTC",
        {"extract": failing},
        schedules.state_dir,
        clock,
        source=source,
        on_result=policy,
        once=lambda job_id: once_job(job_id, source.catalog()),
    )
    records = scheduler.tick()
    assert [(r.job, r.trigger, r.requested_by, r.status) for r in records] == [
        (f"extract:now:full:{report}", "manual", "carol", "failed"),
        (f"extract:now:incremental:{report}", "manual", "carol", "failed"),
    ]
    assert calls == [
        (f"extract:now:full:{report}", "full"),
        (f"extract:now:incremental:{report}", "incremental"),
    ]
    assert queued(schedules.state_dir) == []
    # 失敗通知報表的擁有者；沒有連續失敗可以記（不在排程資料裡）
    assert [m["To"] for m in sent] == ["carol@example.com"] * 2
    assert "萃取更新失敗" in sent[0]["Subject"]
    body = sent[0].get_content()
    assert "立即重新整理（完整）：Superstore" in body and "連續失敗" not in body
    assert schedules.data().extract_refreshes == []
    failed = carol.get(tasks).json()["refresh_now"]
    assert failed["queued"] == [] and failed["last_run"]["status"] == "failed"

    # 再按一次，這次成功
    scheduler.handlers["extract"] = lambda job: "已更新 10 列"
    clock.now = dt.datetime(2026, 11, 2, 5, 10, tzinfo=TPE)
    assert carol.post(url, json={}).json()["already"] is False
    assert [r.status for r in scheduler.tick()] == ["ok"]
    done = carol.get(tasks).json()["refresh_now"]
    assert done["queued"] == []
    assert (done["last_run"]["status"], done["last_run"]["requested_by"]) == ("ok", "carol")
    assert done["last_run"]["detail"] == "已更新 10 列"
    # 站台管理員的作業頁與修改紀錄（重複的那一次沒有再記）
    runs = amy.get("/api/admin/runs").json()
    assert [r["job"].split(":")[2] for r in runs] == ["full", "incremental", "full"]
    changes = [c for c in amy.get("/api/admin/changes").json() if c["action"] == "extract.refresh"]
    assert [(c["user"], c["target"]) for c in changes] == [("carol", report)] * 3


def test_scheduler_heartbeat(tmp_path: Path) -> None:
    store = ScheduleStore(tmp_path)
    clock = Clock(dt.datetime(2026, 11, 2, 5, 0, tzinfo=dt.UTC))
    scheduler = Scheduler([], "UTC", {}, store.state_dir, clock, workers=3)
    sleeps: list[float] = []
    scheduler.serve(sleep=sleeps.append, stop=lambda: len(sleeps) >= 1, poll=5)
    assert sleeps == [5]
    status = store.status(clock.now + dt.timedelta(seconds=30))
    assert status["running"] is True and status["queued"] == []
    assert (status["workers"], status["active"], status["waiting"]) == (3, [], 0)
    assert store.status(clock.now + dt.timedelta(hours=1))["running"] is False


def test_cli_store_mode(tmp_path: Path, package: Path, capsys: pytest.CaptureFixture[str]) -> None:
    app = make_app(tmp_path)
    report = publish(login(app, "amy"), package)
    exported: dict[str, Any] = {
        "source": "https://tableau.example.com",
        "timezone": "Asia/Taipei",
        "schedules": [{"id": "s1", "name": "每天", "kind": "Extract", "frequency": DAILY}],
        "extract_refreshes": [
            {
                "id": "t1",
                "schedule": "s1",
                "target_kind": "workbook",
                "target_name": "superstore_demo",
            },
        ],
    }
    path = tmp_path / "schedules.json"
    path.write_text(json.dumps(exported), encoding="utf-8")
    store = tmp_path / "store"
    assert main(["schedule", "import", str(path), "--store", str(store)]) == 0
    assert "1 個排程、1 個萃取更新工作、0 個訂閱" in capsys.readouterr().out
    assert main(["schedule", "import", str(path), "--store", str(store)]) == 1
    assert "--replace" in capsys.readouterr().err
    assert (
        main(["schedule", "list", "--store", str(store), "--fixtures", str(tmp_path / "fixtures")])
        == 0
    )
    out = capsys.readouterr().out
    # 匯入的工作依報表名稱對應到發布的報表
    assert "extract:t1" in out and "Superstore／ds_orders" in out and report
    assert main(["schedule", "list", str(path), "--store", str(store)]) == 1
    assert "二選一" in capsys.readouterr().err
    assert main(["schedule", "tick", "--store", str(store), "--workers", "0"]) == 1
    assert "--workers 必須是 1 到 32" in capsys.readouterr().err


def test_scheduler_catalog_follows_report_renames(tmp_path: Path, package: Path) -> None:
    """排程器（報表庫模式）的報表目錄用發布的名稱；報表在站台管理中改名之後，下一次檢查就是新的名稱
    （警示與失敗通知的信、執行紀錄中的報表名稱）。"""
    app = make_app(tmp_path)
    amy = login(app, "amy")
    report = publish(amy, package)
    root = tmp_path / "store"
    jobs = StoreJobs(ScheduleStore(root), ReportStore(root), SiteStore(root), None)
    found = jobs.catalog().report(report)
    assert found is not None and found.label == "Superstore"
    assert amy.patch(f"/api/admin/reports/{report}", json={"name": "銷售"}).status_code == 200
    renamed = jobs.catalog().report(report)
    assert renamed is not None and renamed.label == "銷售"


def test_owner_schedules_extract_refresh_of_own_report(tmp_path: Path, package: Path) -> None:
    """報表頁的「萃取更新」：擁有者看得到自己報表的萃取更新工作與可以選的排程，自己新增、立即執行與刪除。"""
    app = make_app(tmp_path)
    amy, bob, carol = login(app, "amy"), login(app, "bob"), login(app, "carol")
    report = publish(amy, package)
    amy.patch("/api/admin/schedule-settings", json={"timezone": "Asia/Taipei"})
    daily = amy.post(
        "/api/admin/schedules", json={"name": "每天", "kind": "Extract", "frequency": DAILY}
    ).json()
    amy.post(
        "/api/admin/schedules", json={"name": "每週一", "kind": "Subscription", "frequency": MONDAY}
    )
    url = f"/api/reports/{report}/extract-tasks"
    # 不是擁有者：看不到，也不能排
    assert carol.get(url).status_code == 403
    assert (
        carol.post(
            "/api/admin/extract-tasks", json={"report": report, "schedule": daily["id"]}
        ).status_code
        == 403
    )
    assert amy.patch(f"/api/admin/reports/{report}", json={"owner": "carol"}).status_code == 200
    # 擁有者：可以選的只有萃取更新用的排程
    mine = carol.get(url).json()
    assert mine["extract"] is True and mine["timezone"] == "Asia/Taipei"
    assert [s["name"] for s in mine["schedules"]] == ["每天"]
    assert mine["tasks"] == []
    created = carol.post(
        "/api/admin/extract-tasks", json={"report": report, "schedule": daily["id"]}
    )
    assert created.status_code == 201, created.text
    tasks = carol.get(url).json()["tasks"]
    assert [(t["schedule_name"], t["refresh"], t["reports"]) for t in tasks] == [
        ("每天", "full", [report])
    ]
    assert tasks[0]["next_run"]
    # 立即執行與刪除
    assert carol.post(f"/api/admin/jobs/{tasks[0]['job']}/run").status_code == 202
    assert bob.get(url).status_code == 403
    assert bob.delete(f"/api/admin/extract-tasks/{tasks[0]['id']}").status_code == 403
    assert carol.delete(f"/api/admin/extract-tasks/{tasks[0]['id']}").status_code == 204
    assert carol.get(url).json()["tasks"] == []
    assert carol.get("/api/reports/nope/extract-tasks").status_code == 404
