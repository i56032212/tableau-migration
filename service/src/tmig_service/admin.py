"""站台管理（Tableau 下線後在新平台上管理 Project、報表、使用者、群組與權限）的 API。

- ``GET    /api/admin/site``：站台的全部資料與畫面需要的選項（站台角色、能力的名稱）
- ``POST   /api/admin/projects``、``PATCH /api/admin/projects/{id}``、``DELETE /api/admin/projects/{id}``：
  站台管理員，以及 Project 的負責人對自己的 Project（見下面）
- ``POST   /api/admin/users``、``PATCH /api/admin/users/{name}?domain=``、``DELETE /api/admin/users/{name}?domain=``
- ``POST   /api/admin/users/import``：從 CSV 匯入使用者（Tableau Server「Import Users」的檔案格式；請求的內容
  就是檔案）
- ``POST   /api/admin/groups``、``PATCH /api/admin/groups/{name}``、``DELETE /api/admin/groups/{name}``
- ``PATCH  /api/admin/reports/{id}``：報表庫的報表改名、移到其他 Project、換擁有者、設定權限
- ``DELETE /api/admin/reports/{id}``：刪除報表（含每一版；移到報表庫的 trash/，可以由管理員救回）
- ``PATCH  /api/admin/workbooks/{id}``：Tableau 匯入的 workbook（移轉的報表）的擁有者、Project 與權限
- ``GET    /api/reports/{id}/manage``：登入者對一份報表能做的事，與做這些事要用的清單
- ``GET    /api/manage/reports``：登入者對報表庫裡每一份報表能做的事（探索的清單每一列的動作選單）
- ``GET    /api/manage/projects``、``GET /api/projects/{id}/manage``：同上，Project 的
- ``GET    /api/admin/changes``：修改紀錄

站台管理員（站台角色為 SiteAdministrator*、ServerAdministrator）可以使用全部；報表的擁有者、所在 Project
（與上層）的擁有者與 Project Leader，以及有「設定權限」（ChangePermissions）的人可以設定報表的權限，
有「刪除」（Delete）的人可以刪除報表（與 Tableau 相同；Project 鎖定權限時只能在 Project 上設定）。

Project 的負責人（Project 或上層的擁有者與 Project Leader；站台角色要能發布）可以管理自己的 Project：改名、
移動、設權限、在裡面新增 Project、刪除巢狀的 Project。最上層的 Project 只有站台管理員能新增與刪除，
換擁有者只有現在的擁有者與站台管理員（Tableau 的「Manage Permissions with Projects」）。

規則（rules）的寫法與 Tableau 匯出的權限相同：``[{"grantee": {"kind": "group", "name": "Sales"},
"capabilities": {"Read": "Allow", "ExportData": "Deny"}}]``；沒寫的能力為「未設定」。
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool

from tmig.access.directory import DirectoryUser
from tmig.access.permissions import (
    ADMIN_ROLES,
    PUBLISH_ROLES,
    Permissions,
    ProjectEntry,
    Rule,
)
from tmig.access.user_import import ImportLine, UserImportError, decode, parse
from tmig.planner.identity import Identity
from tmig_service.access import Rights
from tmig_service.datasources import DatasourceRecord, DatasourceStore
from tmig_service.site import (
    ALL_USERS,
    CONTENT_PERMISSIONS,
    PROJECT_CAPABILITIES,
    SITE_ROLES,
    WORKBOOK_CAPABILITIES,
    GroupEntry,
    SiteData,
    SiteError,
    SiteStore,
    new_project_id,
)
from tmig_service.store import ReportRecord, ReportStore

NAME_LIMIT = 255
IMPORT_LIMIT = 2 * 1024 * 1024
"""匯入使用者的 CSV 最大的大小（位元組；Tableau 的文件沒有寫上限）。"""
NEW_USER_ROLE = "Unlicensed"
"""匯入的檔案沒有指定站台角色時，新使用者的站台角色（推定：Tableau 的 tabcmd 建立使用者時預設也是 Unlicensed）。"""
ACTIONS = ("rename", "move", "owner", "permissions", "extract", "delete")
"""報表的管理動作（報表頁與探索清單的動作選單）；extract 是排萃取更新與立即重新整理（「重新整理萃取…」）。"""
PROJECT_ACTIONS = ("rename", "move", "owner", "permissions", "delete", "create")
"""Project 的管理動作；create 是在裡面新增 Project。"""
CAPABILITY = re.compile(r"^[A-Za-z]{1,64}$")
_EMAIL_PART = r"[^@\s<>()\[\],;:\\\"]+"
EMAIL = re.compile(rf"{_EMAIL_PART}@(?!\.)(?:{_EMAIL_PART})(?<!\.)")
"""email 的樣子：一個 @、兩邊都有內容、沒有空白與分隔符號，網域不以點開頭或結尾。公司內部沒有點的網域
（user@mailhost）也接受；只擋下明顯不是信箱的字串，不驗證信箱存不存在。"""


def checked_email(value: str | None) -> str | None:
    """站台管理中填的 email：去掉前後的空白，空的為 None；不像信箱的（例如 not-an-email）不接受——
    訂閱與資料警示的信要寄到這裡，存進去之後才在寄信時失敗就太晚了。"""
    text = (value or "").strip()
    if not text:
        return None
    if len(text) > 254 or EMAIL.fullmatch(text) is None or ".." in text.partition("@")[2]:
        raise SiteError(f"email「{text}」的格式不正確（要像 name@example.com）")
    return text


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=NAME_LIMIT)
    parent: str | None = None
    owner: str | None = None
    content_permissions: str = "ManagedByOwner"


class ProjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=NAME_LIMIT)
    parent: str | None = None
    move: bool = Field(
        default=False, description="parent 有值或要移到最上層（parent 為 null）時設為 true"
    )
    owner: str | None = None
    content_permissions: str | None = None
    rules: list[Rule] | None = None
    workbook_defaults: list[Rule] | None = None


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=NAME_LIMIT)
    full_name: str | None = None
    domain: str | None = None
    email: str | None = None
    site_role: str = "Viewer"
    groups: list[str] = Field(default_factory=list)


class UserPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: str | None = None
    email: str | None = None
    site_role: str | None = None
    groups: list[str] | None = None


class GroupCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=NAME_LIMIT)
    description: str = ""
    members: list[str] = Field(
        default_factory=list, description="使用者名稱（同名在多個網域時寫成 網域\\名稱）"
    )


class GroupPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=NAME_LIMIT)
    description: str | None = None
    members: list[str] | None = None


class ReportPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=NAME_LIMIT)
    project: str | None = None
    owner: str | None = None
    rules: list[Rule] | None = None


class ViewRules(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    rules: list[Rule]


class WorkbookPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project: str | None = None
    owner: str | None = None
    rules: list[Rule] | None = None
    views: list[ViewRules] | None = None


def _bad(message: str, status: int = 422) -> HTTPException:
    return HTTPException(status, message)


def _split_login(login: str) -> tuple[str | None, str]:
    if "\\" in login:
        domain, name = login.split("\\", 1)
        return domain, name
    return None, login


def admin_router(
    site: SiteStore,
    store: ReportStore,
    rights: Rights,
    current_user: Callable[[Request], Identity | None],
    datasources: DatasourceStore | None = None,
    has_extract: Callable[[str], bool] | None = None,
) -> APIRouter:
    """datasources：伺服器上的 Published Data Source（擁有內容的使用者、裡面還有內容的 Project 不能刪除，
    刪除或改名的對象也要從資料源的權限規則拿掉）；has_extract：報表有沒有萃取型的資料源（有才有選單的
    「重新整理萃取…」；沒有給時都沒有）。"""
    router = APIRouter()

    def sources() -> list[DatasourceRecord]:
        return datasources.records() if datasources is not None else []

    def actor(request: Request) -> Identity:
        user = current_user(request)
        if user is None:
            raise HTTPException(403, "站台管理需要登入")
        return user

    def is_admin(user: Identity) -> bool:
        return (user.site_role or "") in ADMIN_ROLES

    def admin(request: Request) -> Identity:
        user = actor(request)
        if not is_admin(user):
            raise HTTPException(403, "站台管理只有站台管理員可以使用")
        return user

    def change(
        user: Identity,
        action: str,
        target: str,
        apply: Callable[[SiteData], None],
        detail: dict[str, Any] | None = None,
    ) -> SiteData:
        try:
            return site.change(user.username, action, target, apply, detail)
        except SiteError as exc:
            raise _bad(str(exc)) from exc

    # ------------------------------------------------------------ 檢查

    def check_user(data: SiteData, name: str | None, what: str) -> None:
        if name is None:
            return
        domain, plain = _split_login(name)
        if data.user(plain, domain) is None:
            raise _bad(f"{what}「{name}」不是站台的使用者")

    def check_rules(
        data: SiteData, rules: list[Rule], allowed: dict[str, str] | None = None
    ) -> None:
        for rule in rules:
            grantee = rule.grantee
            if grantee.kind == "user":
                if data.user(grantee.name, grantee.domain) is None:
                    raise _bad(f"權限的對象「{grantee.name}」不是站台的使用者")
            elif (
                grantee.name.casefold() != ALL_USERS.casefold() and data.group(grantee.name) is None
            ):
                raise _bad(f"權限的對象「{grantee.name}」不是站台的群組")
            for capability in rule.capabilities:
                if not CAPABILITY.match(capability):
                    raise _bad(f"能力的名稱「{capability}」不正確")
                if allowed is not None and capability not in allowed:
                    raise _bad(f"Project 沒有「{capability}」這個能力")
        keys = [
            (r.grantee.kind, r.grantee.name.casefold(), (r.grantee.domain or "").casefold())
            for r in rules
        ]
        if len(keys) != len(set(keys)):
            raise _bad("同一個對象只能有一筆權限")

    def project_path(data: SiteData, project_id: str) -> str:
        names: list[str] = []
        seen: set[str] = set()
        current = data.project(project_id)
        while current is not None and current.id not in seen:
            names.append(current.name)
            seen.add(current.id)
            current = data.project(current.parent) if current.parent else None
        return " / ".join(reversed(names)) if names else project_id

    def owned(data: SiteData, name: str) -> list[str]:
        key = name.casefold()
        found = [f"Project「{p.name}」" for p in data.projects if (p.owner or "").casefold() == key]
        found += [f"報表「{r.name}」" for r in store.records() if r.owner.casefold() == key]
        found += [f"報表「{w.name}」" for w in data.workbooks if (w.owner or "").casefold() == key]
        found += [f"資料源「{d.name}」" for d in sources() if d.owner.casefold() == key]
        return found

    def locked(data: SiteData, project_id: str) -> bool:
        """報表的權限由 Project 決定（Project 或會套用到巢狀 Project 的上層鎖定權限）。"""
        chain = data.permissions().ancestors(project_id)
        for depth, project in enumerate(chain):
            if project.content_permissions == "LockedToProject" or (
                depth == 0 and project.content_permissions == "LockedToProjectWithoutNested"
            ):
                return True
        return False

    def report_json(data: SiteData, record: ReportRecord) -> dict[str, Any]:
        linked = next((w for w in data.workbooks if w.id == record.tableau_workbook), None)
        return {
            "id": record.id,
            "name": record.name,
            "project": record.project,
            "project_path": project_path(data, record.project),
            "owner": record.owner,
            "version": record.latest.version,
            "published_at": record.latest.published_at,
            "tableau_workbook": record.tableau_workbook if linked is not None else None,
            "rules": [
                r.model_dump() for r in (linked.rules if linked is not None else record.rules)
            ],
            "locked": locked(data, record.project),
        }

    def site_json(data: SiteData) -> dict[str, Any]:
        published = {r.tableau_workbook for r in store.records() if r.tableau_workbook}
        return {
            "source": data.source,
            "imported_at": data.imported_at,
            "updated_at": data.updated_at,
            "site_roles": list(SITE_ROLES),
            "workbook_capabilities": WORKBOOK_CAPABILITIES,
            "project_capabilities": PROJECT_CAPABILITIES,
            "content_permissions": list(CONTENT_PERMISSIONS),
            "projects": [
                {
                    **p.model_dump(),
                    "path": project_path(data, p.id),
                    "children": len(data.children(p.id)),
                }
                for p in data.projects
            ],
            "users": [{**u.model_dump(), "owns": len(owned(data, u.name))} for u in data.users],
            "groups": [
                {**g.model_dump(), "members": [u.name for u in data.members(g.name)]}
                for g in data.groups
            ],
            "reports": [report_json(data, r) for r in store.records()],
            "workbooks": [
                {
                    **w.model_dump(),
                    "project_path": project_path(data, w.project) if w.project else None,
                    "published": w.id in published,
                    "locked": locked(data, w.project) if w.project else False,
                }
                for w in data.workbooks
            ],
        }

    @router.get("/api/admin/site")
    def get_site(request: Request) -> dict[str, Any]:
        admin(request)
        return site_json(site.data())

    @router.get("/api/admin/changes")
    def get_changes(request: Request, limit: int = 200) -> list[dict[str, Any]]:
        admin(request)
        return site.changes(max(1, min(limit, 2000)))

    # ------------------------------------------------------------ Project

    def publisher(user: Identity) -> bool:
        """站台角色能不能管理 Project：Tableau 的 Project 擁有者要是 Explorer (can publish) 以上，Project Leader
        也要這些角色才有全部的能力。沒有站台角色的資料時不擋（與發布相同，見 Permissions.publish_access）。"""
        return user.site_role is None or user.site_role in PUBLISH_ROLES

    def led(permissions: Permissions, user: Identity) -> set[str]:
        """登入者負責的 Project：自己或上層的擁有者或 Project Leader，而且站台角色能發布；站台管理員是全部。"""
        if is_admin(user):
            return {p.id for p in permissions.projects}
        if not publisher(user):
            return set()
        return {p.id for p in permissions.projects if permissions.leads(user, p.id)}

    def project_actions(user: Identity, project: ProjectEntry, mine: set[str]) -> dict[str, bool]:
        """登入者對一個 Project 能做的事（mine：他負責的 Project，見 led）。依 Tableau 的「Manage Permissions
        with Projects」：負責人可以改名、移動、設權限、在裡面新增 Project、刪除巢狀的 Project；最上層的 Project
        只有站台管理員能新增與刪除；換擁有者只有現在的擁有者與站台管理員（Project Leader 不行）。"""
        if is_admin(user):
            return dict.fromkeys(PROJECT_ACTIONS, True)
        manager = project.id in mine
        return {
            "rename": manager,
            "move": manager,
            "owner": manager and (project.owner or "").casefold() == user.username.casefold(),
            "permissions": manager,
            "delete": manager and project.parent is not None,
            "create": manager,
        }

    def move_targets(
        permissions: Permissions, project: ProjectEntry, mine: set[str]
    ) -> list[ProjectEntry]:
        """可以把這個 Project 移進去的 Project：登入者負責的（站台管理員是全部），而且不在它自己裡面。
        Tableau 的文件沒有寫明移動 Project 要目的地的什麼權限：推定與在目的地新增 Project 相同（要是負責人）。"""
        children: dict[str, list[str]] = {}
        for p in permissions.projects:
            if p.parent is not None:
                children.setdefault(p.parent, []).append(p.id)
        within = {project.id}
        queue = [project.id]
        while queue:
            for child in children.get(queue.pop(), []):
                if child not in within:
                    within.add(child)
                    queue.append(child)
        return [p for p in permissions.projects if p.id in mine and p.id not in within]

    def managing(permissions: Permissions, project_id: str) -> ProjectEntry | None:
        """上層鎖定權限並套用到巢狀 Project 的那個 Project（Tableau 的 managing project）：這個 Project 的
        權限要在那裡設定。沒有時為 None。"""
        for project in permissions.ancestors(project_id)[1:]:
            if project.content_permissions == "LockedToProject":
                return project
        return None

    def check_owner(data: SiteData, name: str | None) -> None:
        """Project 的擁有者：站台的使用者，而且站台角色能發布（Tableau：Explorer (can publish)、Creator 或
        管理員才能擁有 Project）。"""
        check_user(data, name, "擁有者")
        if name is None:
            return
        domain, plain = _split_login(name)
        found = data.user(plain, domain)
        if found is not None and not publisher(found.identity()):
            raise _bad(
                f"Project 的擁有者要能發布（站台角色是 Explorer (can publish)、Creator 或管理員）："
                f"{found.name} 是 {found.site_role}"
            )

    @router.post("/api/admin/projects", status_code=201)
    def create_project(body: ProjectCreate, request: Request) -> dict[str, Any]:
        user = actor(request)
        project_id = new_project_id()

        def apply(data: SiteData) -> None:
            if body.parent is not None and data.project(body.parent) is None:
                raise SiteError("上層 Project 不存在")
            if not is_admin(user):
                if body.parent is None:
                    raise HTTPException(403, "最上層的 Project 只有站台管理員可以新增")
                if body.parent not in led(data.permissions(), user):
                    raise HTTPException(
                        403,
                        "要是 Project 的擁有者或 Project Leader（站台角色要能發布）才能在裡面新增 Project",
                    )
                if body.owner is not None and body.owner.casefold() != user.username.casefold():
                    raise HTTPException(
                        403, "新增的 Project 由你擁有：要交給別人，新增之後再變更擁有者"
                    )
            check_owner(data, body.owner)
            if body.content_permissions not in CONTENT_PERMISSIONS:
                raise SiteError("權限管理方式不正確")
            # 與 Tableau 相同：新的 Project 沿用上層（最上層時沿用「預設」Project）的權限
            template = data.project(body.parent) if body.parent else data.project("default")
            data.projects.append(
                ProjectEntry(
                    id=project_id,
                    name=body.name.strip(),
                    parent=body.parent,
                    owner=body.owner or user.username,
                    content_permissions=body.content_permissions,
                    rules=list(template.rules) if template else [],
                    workbook_defaults=list(template.workbook_defaults) if template else [],
                )
            )

        data = change(user, "project.create", body.name, apply)
        project = data.project(project_id)
        assert project is not None
        return {**project.model_dump(), "path": project_path(data, project_id)}

    @router.patch("/api/admin/projects/{project_id}")
    def update_project(project_id: str, body: ProjectPatch, request: Request) -> dict[str, Any]:
        user = actor(request)

        def apply(data: SiteData) -> None:
            project = data.project(project_id)
            if project is None:
                raise SiteError("找不到 Project")
            permissions = data.permissions()
            mine = led(permissions, user)
            can = project_actions(user, project, mine)
            renaming = body.name is not None and body.name.strip() != project.name
            moving = body.move and body.parent != project.parent
            giving = (
                body.owner is not None and body.owner.casefold() != (project.owner or "").casefold()
            )
            ruling = (
                body.content_permissions is not None
                or body.rules is not None
                or body.workbook_defaults is not None
            )
            if renaming and not can["rename"]:
                raise HTTPException(403, "沒有重新命名這個 Project 的權限")
            if moving and not can["move"]:
                raise HTTPException(403, "沒有移動這個 Project 的權限")
            if moving and not is_admin(user):
                if body.parent is None:
                    raise HTTPException(403, "只有站台管理員可以把 Project 移到最上層")
                if body.parent not in mine:
                    raise HTTPException(
                        403, "要是目的地 Project 的擁有者或 Project Leader 才能把 Project 移進去"
                    )
            if giving and not can["owner"]:
                raise HTTPException(403, "Project 的擁有者只有現在的擁有者與站台管理員可以變更")
            if ruling and not can["permissions"]:
                raise HTTPException(403, "沒有設定這個 Project 權限的權限")
            if not (renaming or moving or giving or ruling) and not any(can.values()):
                # 什麼都沒改的請求也會回 Project 的資料（含權限）：只給管得了這個 Project 的人
                raise HTTPException(403, "沒有管理這個 Project 的權限")
            if ruling:
                above = managing(permissions, project.id)
                if above is not None:
                    raise _bad(
                        f"上層的 Project「{project_path(data, above.id)}」鎖定權限（含巢狀的 Project）："
                        "這個 Project 的權限要在那裡設定",
                        409,
                    )
            updates: dict[str, Any] = {}
            if body.name is not None:
                updates["name"] = body.name.strip()
            if body.move:
                if body.parent is not None and data.project(body.parent) is None:
                    raise SiteError("上層 Project 不存在")
                if body.parent == project_id:
                    raise SiteError("Project 不能放在自己裡面")
                updates["parent"] = body.parent
            if giving:
                check_owner(data, body.owner)
                updates["owner"] = body.owner
            if body.content_permissions is not None:
                if body.content_permissions not in CONTENT_PERMISSIONS:
                    raise SiteError("權限管理方式不正確")
                updates["content_permissions"] = body.content_permissions
            if body.rules is not None:
                check_rules(data, body.rules, PROJECT_CAPABILITIES)
                updates["rules"] = body.rules
            if body.workbook_defaults is not None:
                check_rules(data, body.workbook_defaults)
                updates["workbook_defaults"] = body.workbook_defaults
            index = data.projects.index(project)
            data.projects[index] = project.model_copy(update=updates)

        fields = sorted(k for k, v in body.model_dump(exclude_unset=True).items() if k != "move")
        data = change(user, "project.update", project_id, apply, {"fields": fields})
        project = data.project(project_id)
        assert project is not None
        return {**project.model_dump(), "path": project_path(data, project_id)}

    @router.delete("/api/admin/projects/{project_id}", status_code=204)
    def delete_project(project_id: str, request: Request) -> None:
        user = actor(request)

        def apply(data: SiteData) -> None:
            project = data.project(project_id)
            if project is None:
                raise SiteError("找不到 Project")
            if not is_admin(user):
                if project.id not in led(data.permissions(), user):
                    raise HTTPException(403, "沒有刪除這個 Project 的權限")
                if project.parent is None:
                    raise HTTPException(403, "最上層的 Project 只有站台管理員可以刪除")
            content = [f"Project「{p.name}」" for p in data.children(project_id)]
            content += [f"報表「{r.name}」" for r in store.records() if r.project == project_id]
            content += [f"報表「{w.name}」" for w in data.workbooks if w.project == project_id]
            content += [f"資料源「{d.name}」" for d in sources() if d.project == project_id]
            if content:
                raise SiteError(f"Project 中還有內容，先移走或刪除：{'、'.join(content[:10])}")
            if len(data.projects) == 1:
                raise SiteError("站台至少要有一個 Project")
            data.projects.remove(project)

        change(user, "project.delete", project_id, apply)

    @router.get("/api/manage/projects")
    def manage_projects(request: Request) -> dict[str, Any]:
        """探索的清單（每一列的動作選單、多選的「動作」與「新增」）：登入者對每一個 Project 能做的事——只列
        至少能做一件的——以及能不能新增最上層的 Project。parent 與 path 給畫面排刪除的順序、寫對話框的標題；
        做動作要用的資料在開啟動作時由 ``GET /api/projects/{id}/manage`` 取得。"""
        user = current_user(request)
        if user is None:
            return {"top": False, "projects": {}}
        data = site.data()
        permissions = data.permissions()
        mine = led(permissions, user)
        result: dict[str, Any] = {}
        for project in data.projects:
            can = project_actions(user, project, mine)
            if can["move"] and not is_admin(user):
                # 沒有別的地方可以移去（不算現在的上層）就不列「移動」
                targets = move_targets(permissions, project, mine)
                can["move"] = any(p.id != project.parent for p in targets)
            if any(can.values()):
                result[project.id] = {
                    "can": can,
                    "parent": project.parent,
                    "path": project_path(data, project.id),
                }
        return {"top": is_admin(user), "projects": result}

    @router.get("/api/projects/{project_id}/manage")
    def manage_project(project_id: str, request: Request) -> dict[str, Any]:
        """Project 的動作選單：登入者對這個 Project 能做的事，以及做這些事要用的資料（可以移去的 Project、
        可以當擁有者的使用者、權限規則與可以選的對象）。什麼都不能做的人只拿到全部是 False 的 can。"""
        user = current_user(request)
        data = site.data()
        project = data.project(project_id)
        if project is None:
            raise HTTPException(404, "找不到 Project")
        can = dict.fromkeys(PROJECT_ACTIONS, False)
        if user is None:
            return {"can": can}
        permissions = data.permissions()
        mine = led(permissions, user)
        can = project_actions(user, project, mine)
        targets = move_targets(permissions, project, mine)
        if can["move"] and not is_admin(user):
            can["move"] = any(p.id != project.parent for p in targets)
        if not any(can.values()):
            return {"can": can}
        result: dict[str, Any] = {
            "can": can,
            "id": project.id,
            "name": project.name,
            "parent": project.parent,
            "path": project_path(data, project.id),
            "owner": project.owner,
        }
        if can["move"]:
            result["targets"] = sorted(
                ({"id": p.id, "path": project_path(data, p.id)} for p in targets),
                key=lambda p: p["path"],
            )
            result["top"] = is_admin(user)
        if can["owner"]:
            # 只給名稱，不給 email；只列能擁有 Project 的人（站台角色能發布）
            result["owners"] = [
                {"name": u.name, "domain": u.domain, "full_name": u.full_name}
                for u in data.users
                if publisher(u.identity())
            ]
        if can["permissions"]:
            above = managing(permissions, project.id)
            result.update(
                content_permissions=project.content_permissions,
                rules=[r.model_dump() for r in project.rules],
                workbook_defaults=[r.model_dump() for r in project.workbook_defaults],
                users=[
                    {"name": u.name, "domain": u.domain, "full_name": u.full_name}
                    for u in data.users
                ],
                groups=[{"name": g.name} for g in data.groups],
                project_capabilities=PROJECT_CAPABILITIES,
                workbook_capabilities=WORKBOOK_CAPABILITIES,
                modes=list(CONTENT_PERMISSIONS),
                managed_by=(
                    {"id": above.id, "path": project_path(data, above.id)}
                    if above is not None
                    else None
                ),
            )
        return result

    # ------------------------------------------------------------ 使用者

    def find_user(data: SiteData, name: str, domain: str | None) -> DirectoryUser:
        found = data.user(name, domain)
        if found is None:
            raise SiteError(f"找不到使用者 {name}")
        return found

    def check_groups(data: SiteData, groups: list[str]) -> list[str]:
        result: list[str] = []
        for group in groups:
            if group.casefold() == ALL_USERS.casefold():
                continue
            entry = data.group(group)
            if entry is None:
                raise SiteError(f"群組「{group}」不存在")
            if entry.name not in result:
                result.append(entry.name)
        return result

    @router.post("/api/admin/users", status_code=201)
    def create_user(body: UserCreate, request: Request) -> dict[str, Any]:
        user = admin(request)
        try:
            email = checked_email(body.email)
        except SiteError as exc:
            raise _bad(str(exc)) from exc

        def apply(data: SiteData) -> None:
            if data.user(body.name, body.domain or None) is not None or (
                body.domain is None
                and any(u.name.casefold() == body.name.casefold() for u in data.users)
            ):
                raise SiteError(f"使用者 {body.name} 已經存在")
            if body.site_role not in SITE_ROLES:
                raise SiteError("站台角色不正確")
            data.users.append(
                DirectoryUser(
                    name=body.name.strip(),
                    full_name=body.full_name or None,
                    domain=body.domain or None,
                    email=email,
                    site_role=body.site_role,
                    groups=_ordered(check_groups(data, body.groups)),
                )
            )

        data = change(user, "user.create", body.name, apply)
        created = data.user(body.name, body.domain or None)
        assert created is not None
        return created.model_dump()

    def import_line(data: SiteData, actor: Identity, line: ImportLine) -> str:
        """匯入一行：回傳 created、updated 或 unchanged；這一行不能匯入時拋出 SiteError（其他行照樣匯入）。"""
        if line.problem is not None:
            raise SiteError(line.problem)
        if len(line.name) > NAME_LIMIT or len(line.full_name or "") > NAME_LIMIT:
            raise SiteError(f"名稱太長（最多 {NAME_LIMIT} 個字）")
        email = checked_email(line.email)
        same = [
            u
            for u in data.users
            if u.name.casefold() == line.name.casefold()
            and (line.domain is None or (u.domain or "").casefold() == line.domain.casefold())
        ]
        if len(same) > 1:
            raise SiteError("有多位同名的使用者，使用者名稱要寫網域（網域\\名稱）")
        if not same:
            if line.domain is None and any(
                u.name.casefold() == line.name.casefold() for u in data.users
            ):
                raise SiteError("已經有同名的使用者")
            data.users.append(
                DirectoryUser(
                    name=line.name,
                    full_name=line.full_name,
                    domain=line.domain,
                    email=email,
                    site_role=line.site_role or NEW_USER_ROLE,
                    groups=[],
                )
            )
            return "created"
        target = same[0]
        updates: dict[str, Any] = {}
        if line.full_name is not None and line.full_name != target.full_name:
            updates["full_name"] = line.full_name
        if email is not None and email != target.email:
            updates["email"] = email
        if line.site_role is not None and line.site_role != target.site_role:
            # 檔案指定的站台角色照套，比原本低也一樣（與 Tableau 相同）；伺服器管理員的不能這樣改（同上），
            # 自己的管理員角色不能拿掉（與站台管理的「站台角色…」相同）
            if target.site_role == "ServerAdministrator":
                raise SiteError("伺服器管理員的站台角色不能用匯入的方式改")
            if (
                target.name.casefold() == actor.username.casefold()
                and line.site_role not in ADMIN_ROLES
            ):
                raise SiteError("不能拿掉自己的站台管理員角色（請另一位管理員修改）")
            updates["site_role"] = line.site_role
        if not updates:
            return "unchanged"
        data.users[data.users.index(target)] = target.model_copy(update=updates)
        return "updated"

    def import_file(user: Identity, content: bytes, filename: str) -> dict[str, Any]:
        try:
            parsed = parse(decode(content))
        except UserImportError as exc:
            raise _bad(str(exc)) from exc
        result: dict[str, Any] = {
            "created": [],
            "updated": [],
            "unchanged": [],
            "problems": [],
            "header": parsed.header,
            # 密碼那一欄沒有讀進來：這個平台沒有本機密碼（登入走公司的 SSO）
            "passwords": sum(1 for line in parsed.lines if line.password),
        }
        counts: dict[str, int] = {}

        def apply(data: SiteData) -> None:
            for line in parsed.lines:
                try:
                    outcome = import_line(data, user, line)
                except SiteError as exc:
                    result["problems"].append(
                        {"line": line.number, "name": line.name, "reason": str(exc)}
                    )
                    continue
                result[outcome].append(line.name)
            counts.update(
                created=len(result["created"]),
                updated=len(result["updated"]),
                unchanged=len(result["unchanged"]),
                skipped=len(result["problems"]),
            )

        change(user, "user.import", filename or "CSV", apply, counts)
        result["processed"] = counts["created"] + counts["updated"] + counts["unchanged"]
        result["skipped"] = counts["skipped"]
        return result

    @router.post("/api/admin/users/import")
    async def import_users(request: Request, filename: str = "") -> dict[str, Any]:
        """從 CSV 匯入使用者（Tableau Server 的 Users > Add Users > Import from File）。請求的內容是檔案本身
        （UTF-8 的 CSV，格式見 tmig.access.user_import）。一行一位：不在站台上的新增，已經在的更新顯示名稱、
        email 與站台角色（檔案有寫的才改）；有問題的行略過、其他行照樣匯入，回應列出每一行的結果。
        密碼那一欄不使用、不儲存。"""
        user = admin(request)
        declared = request.headers.get("content-length", "")
        if declared.isdigit() and int(declared) > IMPORT_LIMIT:
            raise HTTPException(413, f"檔案太大（最多 {IMPORT_LIMIT // 1024 // 1024} MB）")
        content = await request.body()
        if len(content) > IMPORT_LIMIT:
            raise HTTPException(413, f"檔案太大（最多 {IMPORT_LIMIT // 1024 // 1024} MB）")
        if not content.strip():
            raise _bad("檔案是空的")
        name = re.sub(r"[\x00-\x1f/\\]", "", filename).strip()[:120]
        return await run_in_threadpool(import_file, user, content, name)

    @router.patch("/api/admin/users/{name}")
    def update_user(
        name: str, body: UserPatch, request: Request, domain: str | None = None
    ) -> dict[str, Any]:
        user = admin(request)

        def apply(data: SiteData) -> None:
            target = find_user(data, name, domain)
            updates: dict[str, Any] = {}
            if body.full_name is not None:
                updates["full_name"] = body.full_name or None
            if body.email is not None:
                updates["email"] = checked_email(body.email)
            if body.site_role is not None:
                if body.site_role not in SITE_ROLES:
                    raise SiteError("站台角色不正確")
                if (
                    target.name.casefold() == user.username.casefold()
                    and body.site_role not in ADMIN_ROLES
                ):
                    raise SiteError("不能拿掉自己的站台管理員角色（請另一位管理員修改）")
                updates["site_role"] = body.site_role
            if body.groups is not None:
                updates["groups"] = _ordered(check_groups(data, body.groups))
            data.users[data.users.index(target)] = target.model_copy(update=updates)

        fields = sorted(body.model_dump(exclude_unset=True))
        data = change(user, "user.update", name, apply, {"fields": fields})
        return find_user(data, name, domain).model_dump()

    def store_rules(fn: Callable[[list[Rule]], list[Rule]]) -> None:
        """報表庫中各報表自己的權限（沒有沿用 Tableau workbook 權限的報表），與資料源的權限。"""
        for record in store.records():
            rules = fn(record.rules)
            if rules != record.rules:
                store.update(record.id, {"rules": rules})
        if datasources is not None:
            for source in datasources.records():
                rules = fn(source.rules)
                if rules != source.rules:
                    datasources.update(source.id, {"rules": rules})

    @router.delete("/api/admin/users/{name}", status_code=204)
    def delete_user(name: str, request: Request, domain: str | None = None) -> None:
        user = admin(request)

        def apply(data: SiteData) -> None:
            target = find_user(data, name, domain)
            if target.name.casefold() == user.username.casefold():
                raise SiteError("不能刪除自己")
            content = owned(data, target.name)
            if content:
                raise SiteError(f"{target.name} 還擁有內容，先換擁有者：{'、'.join(content[:10])}")
            data.users.remove(target)
            _drop_grantee(data, "user", target.name)

        change(user, "user.delete", name, apply)
        store_rules(lambda rules: _without(rules, "user", name))

    # ------------------------------------------------------------ 群組

    def member_users(data: SiteData, members: list[str]) -> list[DirectoryUser]:
        found: list[DirectoryUser] = []
        for login in members:
            domain, plain = _split_login(login)
            user = data.user(plain, domain)
            if user is None:
                raise SiteError(f"找不到使用者 {login}")
            found.append(user)
        return found

    def set_members(data: SiteData, group: str, members: list[DirectoryUser]) -> None:
        wanted = {(u.name.casefold(), (u.domain or "").casefold()) for u in members}
        key = group.casefold()
        for index, user in enumerate(data.users):
            inside = (user.name.casefold(), (user.domain or "").casefold()) in wanted
            groups = [g for g in user.groups if g.casefold() != key]
            if inside:
                groups.append(group)
            data.users[index] = user.model_copy(update={"groups": _ordered(groups)})

    @router.post("/api/admin/groups", status_code=201)
    def create_group(body: GroupCreate, request: Request) -> dict[str, Any]:
        user = admin(request)

        def apply(data: SiteData) -> None:
            name = body.name.strip()
            if data.group(name) is not None or name.casefold() == ALL_USERS.casefold():
                raise SiteError(f"群組「{name}」已經存在")
            data.groups.append(GroupEntry(name=name, description=body.description))
            set_members(data, name, member_users(data, body.members))

        data = change(user, "group.create", body.name, apply)
        return {
            "name": body.name.strip(),
            "members": [u.name for u in data.members(body.name.strip())],
        }

    @router.patch("/api/admin/groups/{name}")
    def update_group(name: str, body: GroupPatch, request: Request) -> dict[str, Any]:
        user = admin(request)
        result: dict[str, Any] = {}

        def apply(data: SiteData) -> None:
            group = data.group(name)
            if group is None:
                raise SiteError(f"找不到群組「{name}」")
            current = group.name
            if body.name is not None and body.name.strip() != current:
                renamed = body.name.strip()
                if data.group(renamed) is not None or renamed.casefold() == ALL_USERS.casefold():
                    raise SiteError(f"群組「{renamed}」已經存在")
                for index, member in enumerate(data.users):
                    data.users[index] = member.model_copy(
                        update={
                            "groups": _ordered(
                                [
                                    renamed if g.casefold() == current.casefold() else g
                                    for g in member.groups
                                ]
                            )
                        }
                    )
                _rename_grantee(data, current, renamed)
                group = group.model_copy(update={"name": renamed})
                current = renamed
                result["warning"] = (
                    "報表公式中的 ISMEMBEROF 以群組名稱判斷：用到舊名稱的列層級權限要一併修改"
                )
            if body.description is not None:
                group = group.model_copy(update={"description": body.description})
            data.groups[[g.name.casefold() for g in data.groups].index(name.casefold())] = group
            if body.members is not None:
                set_members(data, current, member_users(data, body.members))
            result["name"] = current

        data = change(
            user,
            "group.update",
            name,
            apply,
            {"fields": sorted(body.model_dump(exclude_unset=True))},
        )
        if result["name"].casefold() != name.casefold():
            store_rules(lambda rules: _renamed(rules, name, result["name"]))
        return {**result, "members": [u.name for u in data.members(result["name"])]}

    @router.delete("/api/admin/groups/{name}", status_code=204)
    def delete_group(name: str, request: Request) -> None:
        user = admin(request)

        def apply(data: SiteData) -> None:
            group = data.group(name)
            if group is None:
                raise SiteError(f"找不到群組「{name}」")
            data.groups.remove(group)
            set_members(data, group.name, [])
            _drop_grantee(data, "group", group.name)

        change(user, "group.delete", name, apply)
        store_rules(lambda rules: _without(rules, "group", name))

    # ------------------------------------------------------------ 報表

    def leader(user: Identity, project_id: str) -> bool:
        permissions = rights.permissions
        return permissions is not None and permissions.leads(user, project_id)

    def may(user: Identity, record: ReportRecord, capability: str) -> bool:
        if is_admin(user) or record.owner.casefold() == user.username.casefold():
            return True
        if leader(user, record.project):
            return True
        permissions = rights.permissions
        return (
            permissions is not None
            and permissions.access(user, rights.entry(record), capability).allowed
        )

    def manages(user: Identity, record: ReportRecord) -> bool:
        """改名與換擁有者：站台管理員、報表的擁有者、所在 Project（與上層）的擁有者與 Project Leader。
        Tableau 的文件沒有寫明這兩件事要什麼權限：推定與「擁有者對自己的內容有全部的權限」相同。"""
        return (
            is_admin(user)
            or record.owner.casefold() == user.username.casefold()
            or leader(user, record.project)
        )

    def can_move(user: Identity, record: ReportRecord, project_id: str) -> bool:
        """移到另一個 Project（Tableau 的 Permissions 文件）：站台管理員都可以；其他人要是報表的擁有者、
        Project 的負責人或有 Move 的能力，而且能發布到目的地的 Project。"""
        if is_admin(user):
            return True
        return may(user, record, "Move") and rights.publish(user, project_id).allowed

    def actions(user: Identity, record: ReportRecord, movable: bool) -> dict[str, bool]:
        """登入者對一份報表能做的事（movable：有可以移去的 Project）。"""
        managing = manages(user, record)
        return {
            "rename": managing,
            "move": movable,
            "owner": managing,
            "permissions": may(user, record, "ChangePermissions"),
            # 排萃取更新與立即重新整理（schedule_api 的 owns 是同一批人）：報表要有萃取型的資料源
            "extract": managing and has_extract is not None and has_extract(record.id),
            "delete": may(user, record, "Delete"),
        }

    @router.get("/api/manage/reports")
    def manage_reports(request: Request) -> dict[str, dict[str, bool]]:
        """探索的清單（Tableau 內容清單每一列的動作選單與多選的「動作」）：登入者對報表庫裡每一份報表能做的事。
        只列至少能做一件的報表；做這些事要用的清單（可以移去的 Project、站台的使用者與群組）在開啟動作時由
        ``GET /api/reports/{id}/manage`` 取得。"""
        user = current_user(request)
        if user is None:
            return {}
        projects = [p.id for p in site.data().projects]
        publishable: dict[str, bool] = {}

        def target(project_id: str) -> bool:
            """能不能發布到這個 Project（同一次請求只算一次）。"""
            if project_id not in publishable:
                publishable[project_id] = rights.publish(user, project_id).allowed
            return publishable[project_id]

        result: dict[str, dict[str, bool]] = {}
        for record in store.records():
            others = [p for p in projects if p != record.project]
            if is_admin(user):
                movable = bool(others)
            else:
                movable = may(user, record, "Move") and any(target(p) for p in others)
            can = actions(user, record, movable)
            if any(can.values()):
                result[record.id] = can
        return result

    @router.get("/api/reports/{report_id}/manage")
    def manage_report(report_id: str, request: Request) -> dict[str, Any]:
        """報表的動作選單（探索的清單與報表頁的「…」）：登入者對這份報表能做的事，以及做這些事要用的清單
        （可以移去的 Project、站台的使用者與群組）。什麼都不能做的人只拿到全部是 False 的 can。"""
        user = current_user(request)
        record = store.get(report_id)
        if record is None:
            raise HTTPException(404, f"找不到報表「{report_id}」")
        can = dict.fromkeys(ACTIONS, False)
        if user is None:
            return {"can": can}
        data = site.data()
        targets = [
            p for p in data.projects if p.id != record.project and can_move(user, record, p.id)
        ]
        can = actions(user, record, bool(targets))
        if not any(can.values()):
            return {"can": can}
        result: dict[str, Any] = {"can": can, **report_json(data, record)}
        if not can["permissions"]:
            del result["rules"]
        if can["move"]:
            result["projects"] = sorted(
                ({"id": p.id, "path": project_path(data, p.id)} for p in targets),
                key=lambda p: p["path"],
            )
        if can["owner"] or can["permissions"]:
            # 權限的對象與新的擁有者要從站台的使用者中選（只給名稱，不給 email）
            result["users"] = [
                {"name": u.name, "domain": u.domain, "full_name": u.full_name} for u in data.users
            ]
        if can["permissions"]:
            result["groups"] = [{"name": g.name} for g in data.groups]
            result["capabilities"] = WORKBOOK_CAPABILITIES
        return result

    @router.get("/api/admin/effective")
    def effective(
        request: Request,
        user: str,
        domain: str | None = None,
        report: str | None = None,
        workbook: str | None = None,
    ) -> dict[str, Any]:
        """有效權限（Tableau 權限對話框的 effective permissions）：站台的一位使用者對一份報表（或 Tableau
        匯入的 workbook）每一項能力的結果與原因。依已經儲存的規則；能設定這份報表權限的人可以看，
        workbook 只有站台管理員。"""
        asker = actor(request)
        data = site.data()
        if report is not None:
            record = store.get(report)
            if record is None:
                raise HTTPException(404, f"找不到報表「{report}」")
            if not may(asker, record, "ChangePermissions"):
                raise HTTPException(403, "沒有設定這份報表權限的權限")
            entry = rights.entry(record)
        elif workbook is not None:
            admin(request)
            found = next((w for w in data.workbooks if w.id == workbook), None)
            if found is None:
                raise HTTPException(404, "找不到 workbook")
            entry = found
        else:
            raise _bad("要指定 report 或 workbook")
        plain_domain, plain = _split_login(user)
        target = data.user(plain, domain or plain_domain)
        if target is None:
            raise _bad(f"「{user}」不是站台的使用者")
        permissions = data.permissions()
        identity = target.identity()
        result: dict[str, Any] = {
            "user": target.name,
            "full_name": target.full_name,
            "site_role": target.site_role,
            "groups": target.groups,
            "capabilities": [
                {
                    "capability": capability,
                    "label": label,
                    **permissions.explain(identity, entry, capability).model_dump(
                        include={"allowed", "reason"}
                    ),
                }
                for capability, label in WORKBOOK_CAPABILITIES.items()
            ],
        }
        if entry.views and not entry.show_tabs:
            # 不顯示分頁的 workbook：每個 view 另外有檢視的權限（workbook 可以檢視時才看 view 的）
            whole = permissions.access(identity, entry, "Read")
            result["views"] = [
                {
                    "name": view.name,
                    "allowed": whole.allowed and (whole.views is None or view.name in whole.views),
                }
                for view in entry.views
            ]
        return result

    @router.patch("/api/admin/reports/{report_id}")
    def update_report(report_id: str, body: ReportPatch, request: Request) -> dict[str, Any]:
        user = actor(request)
        record = store.get(report_id)
        if record is None:
            raise HTTPException(404, f"找不到報表「{report_id}」")
        renaming = body.name is not None and body.name.strip() != record.name
        giving = body.owner is not None and body.owner.casefold() != record.owner.casefold()
        moving = body.project is not None and body.project != record.project
        if (renaming or giving) and not manages(user, record):
            raise HTTPException(
                403, "改名與換擁有者只有報表的擁有者、Project 的負責人與站台管理員可以做"
            )
        if moving and body.project is not None and not can_move(user, record, body.project):
            raise HTTPException(403, "沒有把這份報表移到這個 Project 的權限")
        if not (renaming or giving or moving or body.rules is not None) and not (
            manages(user, record) or may(user, record, "ChangePermissions")
        ):
            # 什麼都沒改的請求也會回報表的資料（含權限）：只給管得了這份報表的人
            raise HTTPException(403, "沒有管理這份報表的權限")
        if body.rules is not None and not may(user, record, "ChangePermissions"):
            raise HTTPException(403, "沒有設定這份報表權限的權限")
        data = site.data()
        project = body.project or record.project
        if data.project(project) is None:
            raise _bad("Project 不存在")
        if body.owner is not None:
            check_user(data, body.owner, "擁有者")
        name = body.name.strip() if body.name is not None else record.name
        clash = store.find(project, name)
        if clash is not None and clash.id != record.id:
            raise _bad(f"Project 中已經有名為「{name}」的報表", 409)
        if body.rules is not None:
            if locked(data, project):
                raise _bad("這個 Project 鎖定權限：報表的權限要在 Project 上設定", 409)
            check_rules(data, body.rules)
        linked = next((w for w in data.workbooks if w.id == record.tableau_workbook), None)
        updates: dict[str, Any] = {"name": name, "project": project}
        if giving and body.owner is not None:
            # 只差大小寫的不算換擁有者（上面的權限檢查也沒有把它當成換擁有者）
            updates["owner"] = body.owner
        if body.rules is not None and linked is None:
            updates["rules"] = body.rules
        updated = store.update(record.id, updates)
        if body.rules is not None and linked is not None:
            # 沿用 Tableau workbook 權限的報表：權限存在站台資料
            def apply(site_data: SiteData) -> None:
                entry = next(w for w in site_data.workbooks if w.id == linked.id)
                site_data.workbooks[site_data.workbooks.index(entry)] = entry.model_copy(
                    update={"rules": body.rules}
                )

            data = change(user, "report.permissions", report_id, apply)
        else:
            site.record(
                user.username,
                "report.update",
                report_id,
                {"fields": sorted(body.model_dump(exclude_unset=True))},
            )
        return report_json(data, updated)

    @router.delete("/api/admin/reports/{report_id}", status_code=204)
    def delete_report(report_id: str, request: Request) -> None:
        user = actor(request)
        record = store.get(report_id)
        if record is None:
            raise HTTPException(404, f"找不到報表「{report_id}」")
        if not may(user, record, "Delete"):
            raise HTTPException(403, "沒有刪除這份報表的權限")
        store.remove(record.id)
        site.record(user.username, "report.delete", report_id, {"name": record.name})

    @router.patch("/api/admin/workbooks/{workbook_id}")
    def update_workbook(workbook_id: str, body: WorkbookPatch, request: Request) -> dict[str, Any]:
        user = admin(request)

        def apply(data: SiteData) -> None:
            entry = next((w for w in data.workbooks if w.id == workbook_id), None)
            if entry is None:
                raise SiteError("找不到 workbook")
            updates: dict[str, Any] = {}
            if body.project is not None:
                if data.project(body.project) is None:
                    raise SiteError("Project 不存在")
                updates["project"] = body.project
            if body.owner is not None:
                check_user(data, body.owner, "擁有者")
                updates["owner"] = body.owner
            if body.rules is not None:
                check_rules(data, body.rules)
                updates["rules"] = body.rules
            if body.views is not None:
                views = {v.name: v for v in entry.views}
                for item in body.views:
                    if item.name not in views:
                        raise SiteError(f"workbook 中沒有 view「{item.name}」")
                    check_rules(data, item.rules)
                    views[item.name] = views[item.name].model_copy(update={"rules": item.rules})
                updates["views"] = list(views.values())
            data.workbooks[data.workbooks.index(entry)] = entry.model_copy(update=updates)

        data = change(
            user,
            "workbook.update",
            workbook_id,
            apply,
            {"fields": sorted(body.model_dump(exclude_unset=True))},
        )
        entry = next(w for w in data.workbooks if w.id == workbook_id)
        return entry.model_dump()

    return router


def _ordered(groups: list[str]) -> list[str]:
    """使用者的群組：All Users 在前，其餘依名稱排序。"""
    rest = sorted({g for g in groups if g.casefold() != ALL_USERS.casefold()}, key=str.casefold)
    return [ALL_USERS, *rest]


def _without(rules: list[Rule], kind: str, name: str) -> list[Rule]:
    key = name.casefold()
    return [r for r in rules if not (r.grantee.kind == kind and r.grantee.name.casefold() == key)]


def _renamed(rules: list[Rule], old: str, new: str) -> list[Rule]:
    key = old.casefold()
    return [
        r.model_copy(update={"grantee": r.grantee.model_copy(update={"name": new})})
        if r.grantee.kind == "group" and r.grantee.name.casefold() == key
        else r
        for r in rules
    ]


def _drop_grantee(data: SiteData, kind: str, name: str) -> None:
    """刪除使用者或群組時一併拿掉它的權限規則。"""
    _each_rules(data, lambda rules: _without(rules, kind, name))


def _rename_grantee(data: SiteData, old: str, new: str) -> None:
    _each_rules(data, lambda rules: _renamed(rules, old, new))


def _each_rules(data: SiteData, fn: Callable[[list[Rule]], list[Rule]]) -> None:
    for index, project in enumerate(data.projects):
        data.projects[index] = project.model_copy(
            update={"rules": fn(project.rules), "workbook_defaults": fn(project.workbook_defaults)}
        )
    for index, workbook in enumerate(data.workbooks):
        data.workbooks[index] = workbook.model_copy(
            update={
                "rules": fn(workbook.rules),
                "views": [v.model_copy(update={"rules": fn(v.rules)}) for v in workbook.views],
            }
        )


__all__ = ["admin_router"]
