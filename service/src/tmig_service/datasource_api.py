"""伺服器上的 Published Data Source 的 API（tmig_service.datasources）。

- ``GET    /api/datasources``：看得到的資料源（Read），與用到它的報表
- ``POST   /api/datasources/publish?name=&project=&comment=``：發布 .tdsx（要 Project 的發布權限；
  同一個網址名稱已經有時為新版本，要那個資料源的「覆蓋」）。桌面版的資料源套件（.tmigds）：
  ``datasource=<id>`` 覆蓋那個資料源；沒有時依 Project 與名稱，已經有同名的資料源時回應 409
  （``{"error": "exists"}``），``overwrite=true`` 時覆蓋它
- ``GET    /api/datasources/{id}``：連線、欄位、每一版
- ``PATCH  /api/datasources/{id}``：改名、換擁有者（擁有者、所在 Project 的負責人、站台管理員；新的擁有者的
  站台角色要能發布）、移到其他 Project（擁有者要能發布到目的地，Project 的負責人只能移到自己負責的另一個
  Project，站台管理員都可以）、權限（管理員、擁有者、Project 的負責人、有「設定權限」的人；Project 鎖定權限時
  只有 Project 的負責人與站台管理員）
- ``DELETE /api/datasources/{id}``：刪除（移到報表庫的 trash/；管理員、擁有者、有「刪除」的人）
- ``GET    /api/datasources/{id}/versions/{n}/download``：下載 .tdsx（「下載」）
- ``GET    /api/manage/datasources``：登入者對每一個資料源能做的管理動作（探索的清單每一列的動作選單）
- ``GET    /api/datasources/{id}/manage``：登入者對一個資料源能做的事，與做這些事要用的清單

誰能換擁有者、誰能移動依 Tableau 的說明文件（Manage Content Ownership、Permissions 的 Move content）；改名
文件沒有寫明要什麼權限，推定與換擁有者相同。排萃取更新（``extract``；萃取型的資料源才有）是同一群人，工作本身在
排程的 API（``GET /api/datasources/{id}/extract-tasks``，tmig_service.schedule_api）。
"""

from __future__ import annotations

import secrets
from collections.abc import Callable
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from tmig.access.permissions import ADMIN_ROLES, PUBLISH_ROLES, Permissions, Rule, decide
from tmig.planner.identity import Identity
from tmig_service.datasources import (
    DATASOURCE_CAPABILITIES,
    DatasourceError,
    DatasourceRecord,
    DatasourceStore,
    upload_format,
)
from tmig_service.site import SiteStore

UPLOAD_LIMIT = 2 * 1024 * 1024 * 1024
ACTIONS = ("rename", "move", "owner", "permissions", "extract", "delete")
"""資料源的管理動作（探索的清單與資料源頁的動作選單；比報表的多「排萃取更新」）。"""


class DatasourcePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=255)
    project: str | None = None
    owner: str | None = None
    rules: list[Rule] | None = None


def may(
    permissions: Permissions | None,
    user: Identity | None,
    record: DatasourceRecord,
    capability: str,
) -> bool:
    """資料源的能力：管理員、擁有者、所在 Project（與上層）的擁有者與 Project Leader 全部可以；其餘依規則。
    沒有權限檔時不限制。"""
    if permissions is None:
        return True
    if user is None:
        return False
    if (user.site_role or "") in ADMIN_ROLES or record.owner.casefold() == user.username.casefold():
        return True
    for project in permissions.ancestors(record.project):
        if (project.owner or "").casefold() == user.username.casefold() or decide(
            project.rules, user, "ProjectLeader"
        ):
            return True
    return decide(record.rules, user, capability)


def leads(permissions: Permissions | None, user: Identity, project_id: str) -> bool:
    """Project（或上層）的擁有者與 Project Leader，而且站台角色能發布（與管理 Project 的條件相同）。"""
    if permissions is None:
        return False
    publisher = user.site_role is None or user.site_role in PUBLISH_ROLES
    return publisher and permissions.leads(user, project_id)


def manages(permissions: Permissions | None, user: Identity, record: DatasourceRecord) -> bool:
    """資料源的管理者——改名、換擁有者、排萃取更新：站台管理員、資料源的擁有者、所在 Project 的負責人
    （Tableau 的「Manage Content Ownership」；改名文件沒有寫明，推定相同。排萃取更新文件寫的是管理員與
    資料的擁有者，Project 的負責人是推定的）。"""
    return (
        (user.site_role or "") in ADMIN_ROLES
        or record.owner.casefold() == user.username.casefold()
        or leads(permissions, user, record.project)
    )


def datasource_router(
    store: DatasourceStore,
    site: SiteStore | None,
    permissions: Callable[[], Permissions | None],
    current_user: Callable[[Request], Identity | None],
    used_by: Callable[[str, Identity | None], list[dict[str, Any]]],
    can_publish: Callable[[Identity | None, str], tuple[bool, str | None]],
    upload_dir: Path,
) -> APIRouter:
    """used_by：用到某個網址名稱的資料源、登入者看得到的報表；can_publish：能不能發布到某個 Project。"""
    router = APIRouter()

    def user_of(request: Request) -> Identity | None:
        return current_user(request)

    def check(record: DatasourceRecord, user: Identity | None, capability: str) -> None:
        if not may(permissions(), user, record, capability):
            if capability == "Read":
                raise HTTPException(404, "找不到資料源")
            label = DATASOURCE_CAPABILITIES.get(capability, capability)
            raise HTTPException(403, f"沒有這個資料源的「{label}」權限")

    def find(datasource_id: str, user: Identity | None) -> DatasourceRecord:
        record = store.get(datasource_id)
        if record is None:
            raise HTTPException(404, "找不到資料源")
        check(record, user, "Read")
        return record

    def project_path(project_id: str) -> str:
        current = permissions()
        if current is None:
            from tmig_service.access import DEFAULT_PROJECT

            # 沒有權限檔時只有一個 Project（與 /api/projects 相同的名稱）
            return DEFAULT_PROJECT.name if project_id == DEFAULT_PROJECT.id else project_id
        names: list[str] = []
        for project in reversed(current.ancestors(project_id)):
            names.append(project.name)
        return " / ".join(names) or project_id

    # ------------------------------------------------------------ 管理：誰能做什麼

    def is_admin(user: Identity) -> bool:
        return (user.site_role or "") in ADMIN_ROLES

    def owns(user: Identity, record: DatasourceRecord) -> bool:
        return record.owner.casefold() == user.username.casefold()

    def leader(user: Identity, project_id: str) -> bool:
        return leads(permissions(), user, project_id)

    def manager(user: Identity, record: DatasourceRecord) -> bool:
        return manages(permissions(), user, record)

    def can_move(
        user: Identity,
        record: DatasourceRecord,
        project_id: str,
        publishable: Callable[[str], bool] | None = None,
    ) -> bool:
        """移到另一個 Project（Tableau 的 Permissions「Move content」）：站台管理員都可以；資料源的擁有者要能
        發布到目的地（資料源沒有 Move 這個能力）；Project 的負責人只能在自己負責的 Project 之間移動。"""
        if is_admin(user):
            return True
        allowed = publishable(project_id) if publishable else can_publish(user, project_id)[0]
        if not allowed:
            return False
        return owns(user, record) or (leader(user, record.project) and leader(user, project_id))

    def locked(project_id: str) -> bool:
        """Project（或會套用到巢狀 Project 的上層）鎖定權限。"""
        current = permissions()
        if current is None:
            return False
        for depth, project in enumerate(current.ancestors(project_id)):
            if project.content_permissions == "LockedToProject" or (
                depth == 0 and project.content_permissions == "LockedToProjectWithoutNested"
            ):
                return True
        return False

    def can_rule(user: Identity, record: DatasourceRecord) -> bool:
        """設定權限：站台管理員、擁有者、Project 的負責人與有「設定權限」的人；Project 鎖定權限時擁有者不能
        改自己內容的權限（Tableau），只剩 Project 的負責人與站台管理員。"""
        if not may(permissions(), user, record, "ChangePermissions"):
            return False
        return not locked(record.project) or is_admin(user) or leader(user, record.project)

    def actions(user: Identity, record: DatasourceRecord, movable: bool) -> dict[str, bool]:
        """登入者對一個資料源能做的管理動作（movable：有可以移去的 Project）。"""
        managing = manager(user, record)
        return {
            "rename": managing,
            "move": movable,
            "owner": managing,
            "permissions": can_rule(user, record),
            # 排萃取更新：萃取型的資料源才有（Live 的沒有萃取可以更新）
            "extract": managing and record.extract,
            "delete": may(permissions(), user, record, "Delete"),
        }

    def check_name(record: DatasourceRecord, project: str, name: str) -> None:
        clash = store.find_named(project, name)
        if clash is not None and clash.id != record.id:
            raise HTTPException(409, f"Project 中已經有名為「{name}」的資料源")

    def record_json(record: DatasourceRecord, user: Identity | None) -> dict[str, Any]:
        current = permissions()
        return {
            **record.model_dump(exclude={"versions"}),
            "version": record.latest.version,
            "published_at": record.latest.published_at,
            "project_path": project_path(record.project),
            "used_by": used_by(record.content_url, user),
            "can": {
                capability: may(current, user, record, capability)
                for capability in DATASOURCE_CAPABILITIES
            },
        }

    @router.get("/api/datasources")
    def listing(request: Request) -> list[dict[str, Any]]:
        user = user_of(request)
        return [
            record_json(r, user) for r in store.records() if may(permissions(), user, r, "Read")
        ]

    @router.get("/api/datasources/{datasource_id}")
    def detail(datasource_id: str, request: Request) -> dict[str, Any]:
        user = user_of(request)
        record = find(datasource_id, user)
        ir = store.ir(record)
        datasource = ir.datasources[0]
        return {
            **record_json(record, user),
            "versions": [v.model_dump() for v in reversed(record.versions)],
            "fields": [
                {
                    "caption": f.caption,
                    "role": f.role,
                    "datatype": f.datatype,
                    "formula": f.calc.formula if f.calc is not None else None,
                    "hidden": f.hidden,
                }
                for f in datasource.fields
                if not f.id.startswith("__")
            ]
            if may(permissions(), user, record, "Connect")
            else [],
            "capabilities": DATASOURCE_CAPABILITIES,
        }

    @router.post("/api/datasources/publish")
    async def publish(
        request: Request,
        name: str = "",
        project: str = "default",
        comment: str = "",
        datasource: str | None = None,
        overwrite: bool = False,
    ) -> dict[str, Any]:
        user = user_of(request)
        if datasource is None:
            # 上傳之前先確認能發布到這個 Project（覆蓋時另外確認資料源所在的 Project）
            allowed, reason = can_publish(user, project)
            if not allowed:
                raise HTTPException(403, reason or "沒有發布到這個 Project 的權限")
        upload_dir.mkdir(parents=True, exist_ok=True)
        target = upload_dir / f"pds-{secrets.token_hex(8)}.upload"
        size = 0
        try:
            with target.open("wb") as sink:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > UPLOAD_LIMIT:
                        raise HTTPException(413, "資料源太大")
                    sink.write(chunk)
            if size == 0:
                raise HTTPException(422, "沒有收到資料源的檔案")
            from tmig_service.datasources import _content_url, slugify

            try:
                kind = upload_format(target)
                content_url: str | None = None
                if kind == "tdsx":
                    content_url = _content_url(target) or slugify(name)
            except DatasourceError as exc:
                raise HTTPException(422, str(exc)) from exc
            if kind == "tdsx":
                existing = store.find(content_url or "")
            elif datasource is not None:
                # 桌面版覆蓋伺服器上的某個資料源
                existing = find(datasource, user)
                content_url = existing.content_url
            else:
                existing = store.find_named(project, name) if name.strip() else None
                if existing is not None and not overwrite:
                    visible = may(permissions(), user, existing, "Read")
                    raise HTTPException(
                        409,
                        {
                            "error": "exists",
                            "message": f"「{project_path(project)}」中已經有資料源「{existing.name}」",
                            "datasource": record_json(existing, user) if visible else None,
                        },
                    )
                content_url = existing.content_url if existing is not None else None
            if existing is None and not name.strip():
                raise HTTPException(422, "請輸入資料源的名稱")
            allowed, reason = can_publish(
                user, existing.project if existing is not None else project
            )
            if not allowed:
                raise HTTPException(403, reason or "沒有發布到這個 Project 的權限")
            if existing is not None:
                # 覆蓋：要資料源所在 Project 的發布權限與資料源的「覆蓋」（與 Tableau 相同）
                check(existing, user, "Write")
            owner = user.username if user is not None else "（沒有登入）"
            try:
                record = store.publish(
                    target,
                    name=existing.name if existing is not None else name.strip(),
                    project=existing.project if existing is not None else project,
                    owner=existing.owner if existing is not None else owner,
                    publisher=owner,
                    comment=comment,
                    content_url=content_url if kind == "tmigds" else None,
                )
            except DatasourceError as exc:
                raise HTTPException(422, str(exc)) from exc
        finally:
            target.unlink(missing_ok=True)
        if site is not None and site.exists():
            site.record(owner, "datasource.publish", record.id, {"version": record.latest.version})
        return record_json(record, user)

    @router.get("/api/manage/datasources")
    def manage_all(request: Request) -> dict[str, dict[str, bool]]:
        """探索的清單（Tableau 內容清單每一列的動作選單與多選的「動作」）：登入者對每一個看得到的資料源能做的
        管理動作，只列至少能做一件的；做這些事要用的清單在開啟動作時由 ``GET /api/datasources/{id}/manage``
        取得。沒有站台資料的伺服器不管理（回應是空的）。"""
        user = user_of(request)
        current = permissions()
        if user is None or current is None or site is None or not site.exists():
            return {}
        projects = [p.id for p in current.projects]
        cache: dict[str, bool] = {}

        def publishable(project_id: str) -> bool:
            """能不能發布到這個 Project（同一次請求只算一次）。"""
            if project_id not in cache:
                cache[project_id] = can_publish(user, project_id)[0]
            return cache[project_id]

        result: dict[str, dict[str, bool]] = {}
        for record in store.records():
            if not may(current, user, record, "Read"):
                continue
            movable = any(
                can_move(user, record, p, publishable) for p in projects if p != record.project
            )
            can = actions(user, record, movable)
            if any(can.values()):
                result[record.id] = can
        return result

    @router.get("/api/datasources/{datasource_id}/manage")
    def manage_one(datasource_id: str, request: Request) -> dict[str, Any]:
        """資料源的動作選單（探索的清單與資料源頁的「…」）：登入者對這個資料源能做的事，以及做這些事要用的
        清單（可以移去的 Project、可以當擁有者的使用者、權限的對象）。什麼都不能做的人只拿到全部是 False
        的 can。"""
        user = user_of(request)
        record = find(datasource_id, user)
        can = dict.fromkeys(ACTIONS, False)
        current = permissions()
        if user is None or current is None or site is None or not site.exists():
            return {"can": can}
        targets = [
            p for p in current.projects if p.id != record.project and can_move(user, record, p.id)
        ]
        can = actions(user, record, bool(targets))
        if not any(can.values()):
            return {"can": can}
        data = site.data()
        result: dict[str, Any] = {
            "can": can,
            "id": record.id,
            "name": record.name,
            "project": record.project,
            "project_path": project_path(record.project),
            "owner": record.owner,
            "locked": locked(record.project),
        }
        if can["move"]:
            result["projects"] = sorted(
                ({"id": p.id, "path": project_path(p.id)} for p in targets),
                key=lambda p: p["path"],
            )
        if can["owner"]:
            # 可以當擁有者的使用者：站台角色能發布的（只給名稱，不給 email）
            result["owners"] = [
                {"name": u.name, "domain": u.domain, "full_name": u.full_name}
                for u in data.users
                if (u.site_role or "") in PUBLISH_ROLES
            ]
        if can["permissions"]:
            result["rules"] = [r.model_dump() for r in record.rules]
            result["users"] = [
                {"name": u.name, "domain": u.domain, "full_name": u.full_name} for u in data.users
            ]
            result["groups"] = [{"name": g.name} for g in data.groups]
            result["capabilities"] = DATASOURCE_CAPABILITIES
        return result

    @router.patch("/api/datasources/{datasource_id}")
    def update(datasource_id: str, body: DatasourcePatch, request: Request) -> dict[str, Any]:
        user = user_of(request)
        record = find(datasource_id, user)
        renaming = body.name is not None and body.name.strip() != record.name
        giving = body.owner is not None and body.owner.casefold() != record.owner.casefold()
        moving = body.project is not None and body.project != record.project
        changing = renaming or giving or moving or body.rules is not None
        if user is None:
            # 沒有權限檔、不登入的伺服器：只有權限規則可以改（與先前相同）
            if renaming or giving or moving:
                raise HTTPException(403, "改名、移動與換擁有者需要登入")
        else:
            if (renaming or giving) and not manager(user, record):
                raise HTTPException(
                    403, "改名與換擁有者只有資料源的擁有者、Project 的負責人與站台管理員可以做"
                )
            if moving and body.project is not None:
                current = permissions()
                if current is not None and current.project(body.project) is None:
                    raise HTTPException(422, "Project 不存在")
                if not can_move(user, record, body.project):
                    raise HTTPException(403, "沒有把這個資料源移到這個 Project 的權限")
            if not changing and not (manager(user, record) or can_rule(user, record)):
                # 什麼都沒改的請求也會回資料源的資料：只給管得了它的人
                raise HTTPException(403, "沒有管理這個資料源的權限")
        if body.rules is not None:
            check(record, user, "ChangePermissions")
            if user is not None and not can_rule(user, record):
                raise HTTPException(
                    403,
                    "這個 Project 鎖定權限：資料源的權限只有 Project 的負責人與站台管理員可以設定",
                )
        changes: dict[str, Any] = {}
        if renaming and body.name is not None:
            changes["name"] = body.name.strip()
        if moving:
            changes["project"] = body.project
        if renaming or moving:
            check_name(
                record, changes.get("project", record.project), changes.get("name", record.name)
            )
        if giving and body.owner is not None:
            if site is not None and site.exists():
                found = site.data().user(body.owner)
                if found is None:
                    raise HTTPException(422, f"擁有者「{body.owner}」不是站台的使用者")
                if (found.site_role or "") not in PUBLISH_ROLES:
                    # Tableau：資料源只能交給管理員、Creator 與 Explorer (can publish)
                    raise HTTPException(
                        422,
                        "資料源的擁有者要能發布（站台角色是 Explorer (can publish)、Creator 或管理員）："
                        f"{found.name} 是 {found.site_role}",
                    )
                changes["owner"] = found.name
            else:
                changes["owner"] = body.owner
        if body.rules is not None:
            for rule in body.rules:
                unknown = [c for c in rule.capabilities if c not in DATASOURCE_CAPABILITIES]
                if unknown:
                    raise HTTPException(422, f"資料源沒有「{'、'.join(unknown)}」這個能力")
            changes["rules"] = body.rules
        if not changes:
            return record_json(record, user)
        updated = store.update(datasource_id, changes)
        if site is not None and site.exists() and user is not None:
            site.record(
                user.username, "datasource.update", datasource_id, {"fields": sorted(changes)}
            )
        return record_json(updated, user)

    @router.delete("/api/datasources/{datasource_id}", status_code=204)
    def delete(datasource_id: str, request: Request) -> None:
        user = user_of(request)
        record = find(datasource_id, user)
        check(record, user, "Delete")
        store.remove(record.id)
        if site is not None and site.exists() and user is not None:
            site.record(user.username, "datasource.delete", datasource_id, {"name": record.name})

    @router.get("/api/datasources/{datasource_id}/versions/{version}/download")
    def download(datasource_id: str, version: int, request: Request) -> FileResponse:
        user = user_of(request)
        record = find(datasource_id, user)
        check(record, user, "ExportXml")
        path = store.package(record, version)
        if not path.is_file():
            raise HTTPException(404, "找不到這一版")
        return FileResponse(
            path,
            media_type="application/octet-stream",
            filename=f"{record.content_url}{path.suffix}",
        )

    return router


__all__ = ["ACTIONS", "datasource_router", "may"]
