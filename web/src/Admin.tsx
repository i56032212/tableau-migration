import { useCallback, useEffect, useMemo, useState } from "react";
import { request } from "./api";
import {
  Badge,
  FilterButton,
  FilterLayout,
  forEach,
  Icon,
  type IconName,
  MenuButton,
  NameCell,
  RowActions,
  SelectAll,
  SelectionActions,
  SelectRow,
  SortHeader,
  useSelection,
  useSort,
} from "./adminList";
import { ScheduleTabs, TASK_TABS, type TaskTab } from "./AdminSchedules";
import { datasourceApi, type DatasourceItem, PublishDatasourceDialog } from "./Datasources";
import { ChecklistDialog, ConfirmDialog, PromptDialog } from "./dialogs";
import { formatTime, Modal } from "./Server";
import { UserBar } from "./Session";
import type { Me } from "./types";

// 站台管理：Project、報表、使用者、群組與權限（tmig_service.admin）

type Mode = "Allow" | "Deny";
interface Grantee {
  kind: "user" | "group";
  name: string;
  domain?: string | null;
}
export interface Rule {
  grantee: Grantee;
  capabilities: Record<string, Mode>;
}
interface Project {
  id: string;
  name: string;
  parent: string | null;
  owner: string | null;
  content_permissions: string;
  rules: Rule[];
  workbook_defaults: Rule[];
  path: string;
  children: number;
}
interface SiteUser {
  name: string;
  full_name: string | null;
  domain: string | null;
  email: string | null;
  site_role: string | null;
  groups: string[];
  owns: number;
}
interface Group {
  name: string;
  description: string;
  members: string[];
}
interface Report {
  id: string;
  name: string;
  project: string;
  project_path: string;
  owner: string;
  version: number;
  published_at: string;
  tableau_workbook: string | null;
  rules: Rule[];
  locked: boolean;
}
interface TableauWorkbook {
  id: string;
  name: string;
  project: string | null;
  project_path: string | null;
  owner: string | null;
  show_tabs: boolean;
  rules: Rule[];
  views: { name: string; rules: Rule[] }[];
  published: boolean;
  locked: boolean;
}
interface Site {
  source: string | null;
  imported_at: string | null;
  updated_at: string | null;
  site_roles: string[];
  workbook_capabilities: Record<string, string>;
  project_capabilities: Record<string, string>;
  content_permissions: string[];
  projects: Project[];
  users: SiteUser[];
  groups: Group[];
  reports: Report[];
  workbooks: TableauWorkbook[];
}
interface Change {
  time: string;
  user: string;
  action: string;
  target: string;
  fields?: string[];
}

/** 有效權限：一位使用者對一份報表每一項能力的結果與原因。 */
export interface Effective {
  user: string;
  full_name: string | null;
  site_role: string | null;
  groups: string[];
  capabilities: { capability: string; label: string; allowed: boolean; reason: string }[];
  /** 不顯示分頁的 workbook：每個 view 看不看得到 */
  views?: { name: string; allowed: boolean }[];
}
interface UsageItem {
  visits: number;
  users: number;
  last: string | null;
}
interface Usage {
  since: string;
  /** 伺服器有沒有在記使用紀錄 */
  recording: boolean;
  workbooks: (UsageItem & { workbook: string; name: string; views: (UsageItem & { view: string; kind: string })[] })[];
}
const json = (body: unknown) => ({ body: JSON.stringify(body) });
const adminApi = {
  site: () => request<Site>("/api/admin/site"),
  changes: () => request<Change[]>("/api/admin/changes"),
  createProject: (body: { name: string; parent: string | null }) =>
    request<Project>("/api/admin/projects", { method: "POST", ...json(body) }),
  updateProject: (id: string, body: Record<string, unknown>) =>
    request<Project>(`/api/admin/projects/${encodeURIComponent(id)}`, {
      method: "PATCH",
      ...json(body),
    }),
  deleteProject: (id: string) =>
    request<void>(`/api/admin/projects/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  createUser: (body: Record<string, unknown>) =>
    request<SiteUser>("/api/admin/users", { method: "POST", ...json(body) }),
  effective: (target: { report: string } | { workbook: string }, user: Grantees["users"][number]) =>
    request<Effective>(
      `/api/admin/effective?${new URLSearchParams({
        ...target,
        user: user.name,
        ...(user.domain ? { domain: user.domain } : {}),
      })}`,
    ),
  usage: (days: number) => request<Usage>(`/api/usage?days=${days}`),
  updateUser: (user: SiteUser, body: Record<string, unknown>) =>
    request<SiteUser>(userPath(user), { method: "PATCH", ...json(body) }),
  deleteUser: (user: SiteUser) => request<void>(userPath(user), { method: "DELETE" }),
  createGroup: (body: { name: string; members: string[] }) =>
    request<Group>("/api/admin/groups", { method: "POST", ...json(body) }),
  updateGroup: (name: string, body: Record<string, unknown>) =>
    request<Group & { warning?: string }>(`/api/admin/groups/${encodeURIComponent(name)}`, {
      method: "PATCH",
      ...json(body),
    }),
  deleteGroup: (name: string) =>
    request<void>(`/api/admin/groups/${encodeURIComponent(name)}`, {
      method: "DELETE",
    }),
  updateReport: (id: string, body: Record<string, unknown>) =>
    request<Report>(`/api/admin/reports/${encodeURIComponent(id)}`, {
      method: "PATCH",
      ...json(body),
    }),
  deleteReport: (id: string) =>
    request<void>(`/api/admin/reports/${encodeURIComponent(id)}`, {
      method: "DELETE",
    }),
  updateWorkbook: (id: string, body: Record<string, unknown>) =>
    request<TableauWorkbook>(`/api/admin/workbooks/${encodeURIComponent(id)}`, {
      method: "PATCH",
      ...json(body),
    }),
};

function userPath(user: SiteUser): string {
  const query = user.domain ? `?domain=${encodeURIComponent(user.domain)}` : "";
  return `/api/admin/users/${encodeURIComponent(user.name)}${query}`;
}

const ROLE_NAMES: Record<string, string> = {
  ServerAdministrator: "伺服器管理員",
  SiteAdministratorCreator: "站台管理員（Creator）",
  SiteAdministratorExplorer: "站台管理員（Explorer）",
  Creator: "Creator",
  ExplorerCanPublish: "Explorer（可以發布）",
  Explorer: "Explorer",
  Viewer: "Viewer",
  Unlicensed: "未授權",
};
const CONTENT_PERMISSION_NAMES: Record<string, string> = {
  ManagedByOwner: "由擁有者管理（報表可以各自設定權限）",
  LockedToProject: "鎖定在 Project（含巢狀的 Project）",
  LockedToProjectWithoutNested: "鎖定在 Project（不含巢狀的 Project）",
};
const ACTION_NAMES: Record<string, string> = {
  import: "匯入站台資料",
  "project.create": "建立 Project",
  "project.update": "修改 Project",
  "project.delete": "刪除 Project",
  "user.create": "新增使用者",
  "user.update": "修改使用者",
  "user.delete": "刪除使用者",
  "group.create": "建立群組",
  "group.update": "修改群組",
  "group.delete": "刪除群組",
  "report.update": "修改報表",
  "report.permissions": "設定報表權限",
  "report.delete": "刪除報表",
  "workbook.update": "修改 workbook 的權限",
  "schedule.import": "匯入排程",
  "schedule.settings": "修改排程的設定（時區、同時執行的上限）",
  "schedule.create": "新增排程",
  "schedule.update": "修改排程",
  "schedule.delete": "刪除排程",
  "task.create": "新增萃取更新",
  "task.update": "修改萃取更新",
  "task.delete": "刪除萃取更新",
  "task.run": "立即執行",
  "schedule.run": "立即執行排程上的工作",
  "task.result": "萃取更新的結果",
  "alert.create": "建立資料警示",
  "alert.update": "修改資料警示",
  "alert.delete": "刪除資料警示",
  "alert.suspend": "資料警示連續失敗而暫停",
  "datasource.publish": "發布資料源",
  "datasource.update": "修改資料源",
  "datasource.delete": "刪除資料源",
  "task.suspend": "連續失敗而暫停",
  "subscription.create": "新增訂閱",
  "subscription.update": "修改訂閱",
  "subscription.delete": "刪除訂閱",
};

type Tab = "content" | "users" | "groups" | "schedules" | "jobs" | "tasks" | "status" | "settings";
type StatusTab = "usage" | "changes";
/** 左邊的導覽列（分組、順序與名稱照 Tableau Server 2021.2：上面是內容，下面是管理的區域）。 */
const NAV_CONTENT: [Tab, string, IconName][] = [["content", "探索", "explore"]];
const NAV_ADMIN: [Tab, string, IconName][] = [
  ["users", "使用者", "users"],
  ["groups", "群組", "groups"],
  ["schedules", "排程", "schedules"],
  ["jobs", "作業", "jobs"],
  ["tasks", "工作", "tasks"],
  ["status", "站台狀態", "status"],
  ["settings", "設定", "settings"],
];
const NAV = [...NAV_CONTENT, ...NAV_ADMIN];
const TITLES: Partial<Record<Tab, string>> = { users: "站台使用者" };
/** 站台狀態頁列出的分析（Tableau Server 的管理檢視）：名稱、說明與連到哪裡。 */
const ANALYSES: { name: string; about: string; to: string }[] = [
  { name: "檢視的流量", about: "發布的報表與各 view 的檢視次數、人數與最後檢視的時間。", to: "/admin/status/usage" },
  { name: "萃取的背景工作", about: "萃取更新完成與失敗的作業。", to: "/admin/jobs?type=extract" },
  { name: "非萃取的背景工作", about: "訂閱與資料警示完成與失敗的作業。", to: "/admin/jobs?type=other" },
  { name: "修改紀錄", about: "誰在什麼時候改了站台的使用者、群組、權限、排程與內容。", to: "/admin/status/changes" },
];
const STATUS_TITLES: Record<StatusTab, string> = { usage: "檢視的流量", changes: "修改紀錄" };
const NAV_COLLAPSED = "tmig.admin.nav.collapsed";

/** 網址 → 區域與分頁。之前的網址（/admin/runs、/admin/status/runs、/admin/usage、/admin/changes）照樣可以用。 */
function adminRoute(tab?: string, sub?: string): { tab: Tab; sub?: string } {
  if (tab === "runs" || (tab === "status" && sub === "runs")) return { tab: "jobs" };
  if (tab === "usage" || tab === "changes") return { tab: "status", sub: tab };
  if (tab === "status") return { tab, sub: sub === "usage" || sub === "changes" ? sub : undefined };
  if (tab === "tasks") return { tab, sub: TASK_TABS.some(([t]) => t === sub) ? sub : "extracts" };
  return { tab: NAV.some(([t]) => t === tab) ? (tab as Tab) : "content" };
}

export function AdminPage({
  me,
  tab,
  sub,
  go,
}: {
  me: Me;
  tab?: string;
  sub?: string;
  go: (to: string) => void;
}) {
  const [site, setSite] = useState<Site | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [scheduleCount, setScheduleCount] = useState<number | null>(null);
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(NAV_COLLAPSED) === "1");
  const [search, setSearch] = useState("");
  const route = adminRoute(tab, sub);
  const current = route.tab;
  const reload = useCallback((keepError = false) => {
    adminApi
      .site()
      .then((data) => {
        setSite(data);
        if (!keepError) setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(() => reload(), [reload]);
  /** 執行一個修改：成功後重新讀取站台資料，失敗時顯示原因。 */
  const run = useCallback(
    async (work: () => Promise<unknown>, done?: string) => {
      try {
        const result = (await work()) as { warning?: string } | undefined;
        setNotice(result?.warning ?? done ?? null);
        setError(null);
        reload();
        return true;
      } catch (e) {
        setError((e as Error).message);
        // 一次改多個時前面幾個可能已經改了：清單照樣重新讀取（失敗的原因留在畫面上）
        reload(true);
        return false;
      }
    },
    [reload],
  );
  const notify = useCallback((message: string | null, failure: string | null) => {
    setNotice(message);
    setError(failure);
  }, []);
  // 換分頁時清掉上一個分頁的訊息
  useEffect(() => {
    setNotice(null);
  }, [current, route.sub]);
  if (!me.user?.admin) {
    return (
      <main className="home">
        <h1>站台管理</h1>
        <p className="error">站台管理只有站台管理員可以使用。</p>
      </main>
    );
  }
  const link = (to: string) => (e: React.MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    go(to);
  };
  const toggleNav = () => {
    localStorage.setItem(NAV_COLLAPSED, collapsed ? "0" : "1");
    setCollapsed(!collapsed);
  };
  const entry = (key: Tab, label: string, icon: IconName) => (
    <a
      key={key}
      href={`/admin/${key}`}
      className={key === current ? "active" : ""}
      aria-current={key === current ? "page" : undefined}
      title={collapsed ? label : undefined}
      onClick={link(`/admin/${key}`)}
    >
      <Icon name={icon} />
      <span className="nav-label">{label}</span>
    </a>
  );
  const status = current === "status" ? (route.sub as StatusTab | undefined) : undefined;
  const title = status ? STATUS_TITLES[status] : (TITLES[current] ?? NAV.find(([key]) => key === current)?.[1]);
  const count =
    current === "users"
      ? site?.users.length
      : current === "groups"
        ? site?.groups.length
        : current === "schedules"
          ? (scheduleCount ?? undefined)
          : undefined;
  const scheduleTab =
    current === "schedules" || current === "tasks" || current === "jobs" || current === "settings" ? current : null;
  return (
    <div className={`admin-shell${collapsed ? " collapsed" : ""}`}>
      <nav className="admin-nav" aria-label="站台管理">
        <button
          type="button"
          className="nav-collapse"
          aria-label={collapsed ? "展開導覽列" : "收合導覽列"}
          title={collapsed ? "展開導覽列" : "收合導覽列"}
          onClick={toggleNav}
        >
          {collapsed ? "›" : "‹"}
        </button>
        <div className="nav-brand" aria-hidden="true">
          <span className="nav-mark" />
        </div>
        <a href="/" title={collapsed ? "首頁" : undefined} onClick={link("/")}>
          <Icon name="home" />
          <span className="nav-label">首頁</span>
        </a>
        {NAV_CONTENT.map(([key, label, icon]) => entry(key, label, icon))}
        <hr />
        {NAV_ADMIN.map(([key, label, icon]) => entry(key, label, icon))}
      </nav>
      <div className="admin-body">
        <header className="admin-topbar">
          <form
            className="topbar-search"
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              go(search.trim() ? `/?q=${encodeURIComponent(search.trim())}` : "/");
            }}
          >
            <Icon name="search" />
            <input
              type="search"
              aria-label="搜尋報表"
              placeholder="搜尋"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </form>
          <span className="topbar-user">
            <Badge name={me.user.full_name || me.user.username} />
            <UserBar me={me} />
          </span>
        </header>
        <main className="admin admin-main">
          {status && (
            <p className="admin-crumb">
              <a href="/admin/status" onClick={link("/admin/status")}>
                站台狀態
              </a>
              <span aria-hidden="true"> › </span>
            </p>
          )}
          <h1>
            {title}
            {count !== undefined && <span className="admin-count">{count}</span>}
          </h1>
          {error && (
            <p className="error" role="alert">
              {error}
            </p>
          )}
          {notice && <p className="success">{notice}</p>}
          {!site && !error && <p>載入中…</p>}
          {site && current === "content" && <ContentTab site={site} run={run} />}
          {site && current === "users" && <UsersTab site={site} me={me} run={run} />}
          {site && current === "groups" && <GroupsTab site={site} run={run} />}
          {/* 排程、工作、作業、設定是同一個元件：從工作的「紀錄」跳到作業時要留著選的工作 */}
          {scheduleTab && (
            <ScheduleTabs
              tab={scheduleTab}
              sub={current === "tasks" ? (route.sub as TaskTab) : undefined}
              go={go}
              notify={notify}
              onCount={setScheduleCount}
              source={site ? (site.source ? `匯入自 ${site.source}` : "新建的站台") : ""}
              updated={site?.updated_at ? formatTime(site.updated_at) : ""}
            />
          )}
          {current === "status" && !status && (
            <section className="admin-section analyses">
              <h2>分析</h2>
              <p className="hint">監看站台活動的頁面。</p>
              <table className="admin-table">
                <thead>
                  <tr>
                    <th>名稱</th>
                    <th>分析</th>
                  </tr>
                </thead>
                <tbody>
                  {ANALYSES.map((item) => (
                    <tr key={item.to}>
                      <td>
                        <a href={item.to} onClick={link(item.to)}>
                          {item.name}
                        </a>
                      </td>
                      <td>{item.about}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
          )}
          {status === "usage" && <UsageTab />}
          {status === "changes" && <ChangesTab />}
        </main>
      </div>
    </div>
  );
}

type Run = (work: () => Promise<unknown>, done?: string) => Promise<boolean>;

// ------------------------------------------------------------ 內容與權限

type Editing =
  | { kind: "project-permissions"; project: Project }
  | { kind: "report-permissions"; report: Report }
  | { kind: "workbook-permissions"; workbook: TableauWorkbook }
  | { kind: "new-project"; parent: Project | null }
  | { kind: "rename-project"; project: Project }
  | { kind: "move-project"; project: Project }
  | { kind: "report"; report: Report }
  | { kind: "delete-project"; project: Project }
  | { kind: "delete-report"; report: Report }
  | { kind: "publish-datasource" }
  | { kind: "datasource-permissions"; datasource: DatasourceItem }
  | { kind: "datasource"; datasource: DatasourceItem }
  | { kind: "delete-datasource"; datasource: DatasourceItem };

function ContentTab({ site, run }: { site: Site; run: Run }) {
  const [editing, setEditing] = useState<Editing | null>(null);
  const close = () => setEditing(null);
  const tree = useMemo(() => projectTree(site.projects), [site.projects]);
  // 伺服器上的 Published Data Source（資料源的修改後重新讀取）
  const [datasources, setDatasources] = useState<DatasourceItem[]>([]);
  const reloadSources = useCallback(() => {
    datasourceApi
      .list()
      .then(setDatasources)
      .catch(() => setDatasources([]));
  }, []);
  useEffect(reloadSources, [reloadSources]);
  const runSource: Run = (work, done) => run(work, done).then((ok) => (ok && reloadSources(), ok));
  return (
    <section className="admin-section">
      <div className="admin-actions">
        <MenuButton
          label={
            <>
              新增<span className="caret" aria-hidden="true">▾</span>
            </>
          }
          ariaLabel="新增"
          className="primary"
          items={[
            { label: "Project…", onSelect: () => setEditing({ kind: "new-project", parent: null }) },
            { label: "發布資料源…", onSelect: () => setEditing({ kind: "publish-datasource" }) },
          ]}
        />
        <span className="hint">報表從桌面版發布；這裡管理 Project、權限與資料源。</span>
      </div>
      <table className="admin-table content-table">
        <thead>
          <tr>
            <th>名稱</th>
            <th className="row-actions">動作</th>
            <th>類型</th>
            <th>擁有者</th>
            <th>權限</th>
          </tr>
        </thead>
        <tbody>
          {tree.map(({ project, depth }) => (
            <ProjectRows
              key={project.id}
              site={site}
              project={project}
              depth={depth}
              datasources={datasources.filter((d) => d.project === project.id)}
              edit={setEditing}
            />
          ))}
        </tbody>
      </table>
      {editing?.kind === "new-project" && (
        <PromptDialog
          title={editing.parent ? `在「${editing.parent.path}」中新增 Project` : "新增 Project"}
          label="名稱"
          onClose={close}
          onSubmit={(name) =>
            run(() =>
              adminApi.createProject({
                name,
                parent: editing.parent?.id ?? null,
              }),
            )
          }
        />
      )}
      {editing?.kind === "rename-project" && (
        <PromptDialog
          title="Project 改名"
          label="名稱"
          initial={editing.project.name}
          onClose={close}
          onSubmit={(name) => run(() => adminApi.updateProject(editing.project.id, { name }))}
        />
      )}
      {editing?.kind === "move-project" && (
        <MoveProjectDialog site={site} project={editing.project} onClose={close} run={run} />
      )}
      {editing?.kind === "delete-project" && (
        <ConfirmDialog
          title="刪除 Project"
          message={`刪除「${editing.project.path}」？Project 中要先沒有報表與子 Project。`}
          onClose={close}
          onConfirm={() => run(() => adminApi.deleteProject(editing.project.id), "已刪除 Project")}
        />
      )}
      {editing?.kind === "project-permissions" && (
        <ProjectPermissionsDialog site={site} project={editing.project} onClose={close} run={run} />
      )}
      {editing?.kind === "report-permissions" && (
        <PermissionsDialog
          title={`「${editing.report.name}」的權限`}
          site={site}
          capabilities={site.workbook_capabilities}
          rules={editing.report.rules}
          locked={editing.report.locked}
          onClose={close}
          onSave={(rules) => run(() => adminApi.updateReport(editing.report.id, { rules }), "已更新權限")}
          effective={(user) => adminApi.effective({ report: editing.report.id }, user)}
        />
      )}
      {editing?.kind === "workbook-permissions" && (
        <WorkbookPermissionsDialog site={site} workbook={editing.workbook} onClose={close} run={run} />
      )}
      {editing?.kind === "report" && <ReportDialog site={site} report={editing.report} onClose={close} run={run} />}
      {editing?.kind === "delete-report" && (
        <ConfirmDialog
          title="刪除報表"
          message={`刪除「${editing.report.name}」與它的每一版？報表會移到報表庫的 trash/，需要時可以由管理員救回。`}
          onClose={close}
          onConfirm={() => run(() => adminApi.deleteReport(editing.report.id), "已刪除報表")}
        />
      )}
      {editing?.kind === "publish-datasource" && (
        <PublishDatasourceDialog
          projects={site.projects.map((p) => ({ id: p.id, path: p.path }))}
          onClose={close}
          onDone={(item) => {
            close();
            void runSource(() => Promise.resolve(), `已發布資料源「${item.name}」第 ${item.version} 版`);
          }}
        />
      )}
      {editing?.kind === "datasource-permissions" && (
        <PermissionsDialog
          title={`資料源「${editing.datasource.name}」的權限`}
          site={site}
          capabilities={DATASOURCE_CAPABILITIES}
          rules={editing.datasource.rules as Rule[]}
          locked={false}
          onClose={close}
          onSave={(rules) => runSource(() => datasourceApi.update(editing.datasource.id, { rules }), "已更新權限")}
        />
      )}
      {editing?.kind === "datasource" && (
        <DatasourceDialog site={site} datasource={editing.datasource} onClose={close} run={runSource} />
      )}
      {editing?.kind === "delete-datasource" && (
        <ConfirmDialog
          title="刪除資料源"
          message={`刪除資料源「${editing.datasource.name}」與它的每一版？用到它的報表改用報表裡的資料。`}
          onClose={close}
          onConfirm={() => runSource(() => datasourceApi.remove(editing.datasource.id), "已刪除資料源")}
        />
      )}
    </section>
  );
}

function projectTree(projects: Project[]): { project: Project; depth: number }[] {
  const result: { project: Project; depth: number }[] = [];
  const visit = (parent: string | null, depth: number) => {
    projects
      .filter((p) => p.parent === parent)
      .sort((a, b) => a.name.localeCompare(b.name))
      .forEach((project) => {
        result.push({ project, depth });
        visit(project.id, depth + 1);
      });
  };
  visit(null, 0);
  return result;
}

function ProjectRows({
  site,
  project,
  depth,
  datasources,
  edit,
}: {
  site: Site;
  project: Project;
  depth: number;
  datasources: DatasourceItem[];
  edit: (e: Editing) => void;
}) {
  const reports = site.reports.filter((r) => r.project === project.id);
  const workbooks = site.workbooks.filter((w) => w.project === project.id && !w.published);
  const indent = { paddingLeft: `${8 + depth * 20}px` };
  const inner = { paddingLeft: `${28 + depth * 20}px` };
  return (
    <>
      <tr className="project-row" data-project={project.id}>
        <td className="name-cell" style={indent}>
          <span className="name-wrap">
            <Icon name="project" />
            <strong className="name-text">{project.name}</strong>
          </span>
        </td>
        <RowActions
          name={project.name}
          items={[
            { label: "權限…", onSelect: () => edit({ kind: "project-permissions", project }) },
            { label: "新增子 Project…", onSelect: () => edit({ kind: "new-project", parent: project }) },
            { label: "改名…", onSelect: () => edit({ kind: "rename-project", project }) },
            { label: "移動…", onSelect: () => edit({ kind: "move-project", project }) },
            { label: "刪除…", danger: true, onSelect: () => edit({ kind: "delete-project", project }) },
          ]}
        />
        <td>Project</td>
        <td>{project.owner ?? "—"}</td>
        <td className="hint">{project.content_permissions === "ManagedByOwner" ? "由擁有者管理" : "鎖定"}</td>
      </tr>
      {reports.map((report) => (
        <tr key={report.id} className="report-row" data-report={report.id}>
          <td className="name-cell" style={inner}>
            <span className="name-wrap">
              <Icon name="workbook" />
              <span className="name-text">
                <a href={`/w/${encodeURIComponent(report.id)}/views`}>{report.name}</a>{" "}
                <span className="hint">第 {report.version} 版</span>
              </span>
            </span>
          </td>
          <RowActions
            name={report.name}
            items={[
              { label: "權限…", onSelect: () => edit({ kind: "report-permissions", report }) },
              { label: "改名／移動／擁有者…", onSelect: () => edit({ kind: "report", report }) },
              { label: "刪除…", danger: true, onSelect: () => edit({ kind: "delete-report", report }) },
            ]}
          />
          <td>報表</td>
          <td>{report.owner}</td>
          <td className="hint">{report.locked ? "依 Project" : `${report.rules.length} 筆`}</td>
        </tr>
      ))}
      {workbooks.map((workbook) => (
        <tr key={workbook.id} className="report-row" data-workbook={workbook.id}>
          <td className="name-cell" style={inner}>
            <span className="name-wrap">
              <Icon name="workbook" />
              <span className="name-text">
                {workbook.name} <span className="hint">（Tableau 匯入，還沒發布）</span>
              </span>
            </span>
          </td>
          <RowActions
            name={workbook.name}
            items={[{ label: "權限…", onSelect: () => edit({ kind: "workbook-permissions", workbook }) }]}
          />
          <td>報表</td>
          <td>{workbook.owner ?? "—"}</td>
          <td className="hint">{workbook.locked ? "依 Project" : `${workbook.rules.length} 筆`}</td>
        </tr>
      ))}
      {datasources.map((datasource) => (
        <tr key={datasource.id} className="report-row" data-datasource={datasource.id}>
          <td className="name-cell" style={inner}>
            <span className="name-wrap">
              <Icon name="datasource" />
              <span className="name-text">
                {datasource.name} <span className="hint">第 {datasource.version} 版</span>
              </span>
            </span>
          </td>
          <RowActions
            name={datasource.name}
            items={[
              { label: "權限…", onSelect: () => edit({ kind: "datasource-permissions", datasource }) },
              { label: "改名／移動／擁有者…", onSelect: () => edit({ kind: "datasource", datasource }) },
              { label: "刪除…", danger: true, onSelect: () => edit({ kind: "delete-datasource", datasource }) },
            ]}
          />
          <td>資料源</td>
          <td>{datasource.owner}</td>
          <td className="hint">{datasource.rules.length} 筆</td>
        </tr>
      ))}
    </>
  );
}

function DatasourceDialog({
  site,
  datasource,
  onClose,
  run,
}: {
  site: Site;
  datasource: DatasourceItem;
  onClose: () => void;
  run: Run;
}) {
  const [name, setName] = useState(datasource.name);
  const [project, setProject] = useState(datasource.project);
  const [owner, setOwner] = useState(datasource.owner);
  return (
    <Modal title={`資料源「${datasource.name}」`} onClose={onClose}>
      <label className="admin-field">
        名稱
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="admin-field">
        Project
        <select value={project} onChange={(e) => setProject(e.target.value)}>
          {site.projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.path}
            </option>
          ))}
        </select>
      </label>
      <label className="admin-field">
        擁有者
        <select value={owner} onChange={(e) => setOwner(e.target.value)}>
          {site.users.map((u) => (
            <option key={`${u.domain ?? ""}\\${u.name}`} value={u.name}>
              {u.full_name ? `${u.full_name}（${u.name}）` : u.name}
            </option>
          ))}
        </select>
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() =>
            void run(() => datasourceApi.update(datasource.id, { name, project, owner }), "已更新資料源").then(
              (ok) => ok && onClose(),
            )
          }
        >
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function MoveProjectDialog({
  site,
  project,
  onClose,
  run,
}: {
  site: Site;
  project: Project;
  onClose: () => void;
  run: Run;
}) {
  // 不能移到自己或自己底下的 Project
  const inside = useMemo(() => {
    const ids = new Set([project.id]);
    let grew = true;
    while (grew) {
      grew = false;
      for (const p of site.projects) {
        if (p.parent && ids.has(p.parent) && !ids.has(p.id)) {
          ids.add(p.id);
          grew = true;
        }
      }
    }
    return ids;
  }, [site.projects, project.id]);
  const [parent, setParent] = useState(project.parent ?? "");
  return (
    <Modal title={`移動「${project.path}」`} onClose={onClose}>
      <label className="admin-field">
        上層 Project
        <select value={parent} onChange={(e) => setParent(e.target.value)}>
          <option value="">（最上層）</option>
          {site.projects
            .filter((p) => !inside.has(p.id))
            .map((p) => (
              <option key={p.id} value={p.id}>
                {p.path}
              </option>
            ))}
        </select>
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() => {
            void run(() =>
              adminApi.updateProject(project.id, {
                parent: parent || null,
                move: true,
              }),
            ).then((ok) => ok && onClose());
          }}
        >
          移動
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function ReportDialog({ site, report, onClose, run }: { site: Site; report: Report; onClose: () => void; run: Run }) {
  const [name, setName] = useState(report.name);
  const [project, setProject] = useState(report.project);
  const [owner, setOwner] = useState(report.owner);
  return (
    <Modal title={`報表「${report.name}」`} onClose={onClose}>
      <label className="admin-field">
        名稱
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="admin-field">
        Project
        <select value={project} onChange={(e) => setProject(e.target.value)}>
          {site.projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.path}
            </option>
          ))}
        </select>
      </label>
      <label className="admin-field">
        擁有者
        <select value={owner} onChange={(e) => setOwner(e.target.value)}>
          {site.users.map((u) => (
            <option key={`${u.domain ?? ""}\\${u.name}`} value={u.name}>
              {u.full_name ? `${u.full_name}（${u.name}）` : u.name}
            </option>
          ))}
        </select>
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() => {
            void run(() => adminApi.updateReport(report.id, { name, project, owner }), "已更新報表").then(
              (ok) => ok && onClose(),
            );
          }}
        >
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function ProjectPermissionsDialog({
  site,
  project,
  onClose,
  run,
}: {
  site: Site;
  project: Project;
  onClose: () => void;
  run: Run;
}) {
  const [rules, setRules] = useState(project.rules);
  const [defaults, setDefaults] = useState(project.workbook_defaults);
  const [mode, setMode] = useState(project.content_permissions);
  const [owner, setOwner] = useState(project.owner ?? "");
  // Tableau 的 Project 權限對話框：上面一排內容類型的分頁，每個分頁是那一類內容的權限規則
  const [kind, setKind] = useState<"project" | "workbook">("project");
  const kinds: ["project" | "workbook", string, number][] = [
    ["project", "Project", rules.length],
    ["workbook", "報表", defaults.length],
  ];
  return (
    <Modal title={`「${project.path}」的權限`} onClose={onClose} wide>
      <div className="field-grid">
        <label className="admin-field">
          擁有者
          <select value={owner} onChange={(e) => setOwner(e.target.value)}>
            <option value="">（沒有）</option>
            {site.users.map((u) => (
              <option key={`${u.domain ?? ""}\\${u.name}`} value={u.name}>
                {u.name}
              </option>
            ))}
          </select>
        </label>
        <label className="admin-field">
          報表的權限
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            {site.content_permissions.map((m) => (
              <option key={m} value={m}>
                {CONTENT_PERMISSION_NAMES[m] ?? m}
              </option>
            ))}
          </select>
        </label>
      </div>
      <h3 className="rules-title">權限規則</h3>
      <nav className="tabs underline" aria-label="內容的類型">
        {kinds.map(([key, label, count]) => (
          <button
            key={key}
            type="button"
            className={key === kind ? "active" : ""}
            aria-current={key === kind ? "page" : undefined}
            onClick={() => setKind(key)}
          >
            {label}
            <span className="tab-count">{count}</span>
          </button>
        ))}
      </nav>
      {kind === "project" ? (
        <RulesTable site={site} capabilities={site.project_capabilities} rules={rules} onChange={setRules} />
      ) : (
        <>
          <p className="hint">
            報表的預設權限：新發布到這個 Project 的報表沿用這些權限；鎖定時 Project 中的報表一律依這些權限。
          </p>
          <RulesTable site={site} capabilities={site.workbook_capabilities} rules={defaults} onChange={setDefaults} />
        </>
      )}
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() => {
            const body: Record<string, unknown> = {
              rules,
              workbook_defaults: defaults,
              content_permissions: mode,
            };
            if (owner) body.owner = owner;
            void run(() => adminApi.updateProject(project.id, body), "已更新權限").then((ok) => ok && onClose());
          }}
        >
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function WorkbookPermissionsDialog({
  site,
  workbook,
  onClose,
  run,
}: {
  site: Site;
  workbook: TableauWorkbook;
  onClose: () => void;
  run: Run;
}) {
  const [rules, setRules] = useState(workbook.rules);
  const [views, setViews] = useState(workbook.views);
  return (
    <Modal title={`「${workbook.name}」的權限`} onClose={onClose} wide>
      {workbook.locked && <p className="hint">Project 鎖定權限：實際以 Project 的報表預設權限為準。</p>}
      <RulesTable site={site} capabilities={site.workbook_capabilities} rules={rules} onChange={setRules} />
      {!workbook.show_tabs &&
        views.map((view, index) => (
          <div key={view.name}>
            <h3>view「{view.name}」</h3>
            <RulesTable
              site={site}
              capabilities={{ Read: "檢視" }}
              legend={false}
              rules={view.rules}
              onChange={(next) => setViews(views.map((v, i) => (i === index ? { ...v, rules: next } : v)))}
            />
          </div>
        ))}
      <EffectivePermissions site={site} load={(user) => adminApi.effective({ workbook: workbook.id }, user)} />
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() => {
            const body: Record<string, unknown> = { rules };
            if (!workbook.show_tabs) body.views = views.map((v) => ({ name: v.name, rules: v.rules }));
            void run(() => adminApi.updateWorkbook(workbook.id, body), "已更新權限").then((ok) => ok && onClose());
          }}
        >
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

/** 權限的對象可以選的使用者與群組（站台管理是整個站台的資料；報表頁的「管理」只有名稱）。 */
export interface Grantees {
  users: Pick<SiteUser, "name" | "domain" | "full_name">[];
  groups: Pick<Group, "name">[];
}

export function PermissionsDialog({
  title,
  site,
  capabilities,
  rules,
  locked,
  onClose,
  onSave,
  effective,
}: {
  title: string;
  site: Grantees;
  capabilities: Record<string, string>;
  rules: Rule[];
  locked: boolean;
  onClose: () => void;
  onSave: (rules: Rule[]) => Promise<boolean>;
  /** 查一位使用者的有效權限（有給才顯示這一區） */
  effective?: (user: Grantees["users"][number]) => Promise<Effective>;
}) {
  const [draft, setDraft] = useState(rules);
  return (
    <Modal title={title} onClose={onClose} wide>
      {locked ? (
        <>
          <p className="hint">這個 Project 鎖定權限：報表的權限要在 Project 上設定（報表的預設權限）。</p>
          {effective && <EffectivePermissions site={site} load={effective} />}
        </>
      ) : (
        <>
          <h3 className="rules-title">權限規則</h3>
          <RulesTable site={site} capabilities={capabilities} rules={draft} onChange={setDraft} />
          {effective && <EffectivePermissions site={site} load={effective} />}
          <div className="dialog-actions">
            <button type="button" className="primary" onClick={() => void onSave(draft).then((ok) => ok && onClose())}>
              儲存
            </button>
            <button type="button" onClick={onClose}>
              取消
            </button>
          </div>
        </>
      )}
    </Modal>
  );
}

/**
 * 有效權限（Tableau 權限對話框下半部的 effective permissions）：選一位使用者，看他對這份報表每一項能力最後是允許
 * 還是拒絕，以及原因（站台角色、擁有者、哪一條規則）。依已經儲存的規則，不含對話框裡還沒儲存的修改。
 */
function EffectivePermissions({
  site,
  load,
}: {
  site: Grantees;
  load: (user: Grantees["users"][number]) => Promise<Effective>;
}) {
  const [chosen, setChosen] = useState("");
  const [result, setResult] = useState<Effective | null>(null);
  const [error, setError] = useState<string | null>(null);
  const key = (u: Grantees["users"][number]) => `${u.domain ?? ""}\\${u.name}`;
  const pick = (value: string) => {
    setChosen(value);
    setResult(null);
    setError(null);
    const user = site.users.find((u) => key(u) === value);
    if (user)
      load(user)
        .then(setResult)
        .catch((e: Error) => setError(e.message));
  };
  return (
    <div className="effective" role="group" aria-label="有效權限">
      <label>
        有效權限：
        <select aria-label="查看有效權限的使用者" value={chosen} onChange={(e) => pick(e.target.value)}>
          <option value="">選一位使用者，看他最後的權限與原因…</option>
          {site.users.map((u) => (
            <option key={key(u)} value={key(u)}>
              {u.full_name ? `${u.name}（${u.full_name}）` : u.name}
            </option>
          ))}
        </select>
      </label>
      {error && <p className="error">{error}</p>}
      {result && (
        <>
          <p className="hint">
            {result.user}：站台角色 {ROLE_NAMES[result.site_role ?? ""] ?? result.site_role ?? "—"}；群組{" "}
            {result.groups.join("、") || "—"}。依已經儲存的規則，不含這裡還沒儲存的修改。
          </p>
          <table className="admin-table effective-table">
            <thead>
              <tr>
                <th>能力</th>
                <th>結果</th>
                <th>原因</th>
              </tr>
            </thead>
            <tbody>
              {result.capabilities.map((c) => (
                <tr key={c.capability} data-capability={c.capability}>
                  <td>{c.label}</td>
                  <td className={c.allowed ? "run-ok" : "run-failed"}>{c.allowed ? "允許" : "拒絕"}</td>
                  <td>{c.reason}</td>
                </tr>
              ))}
              {result.views?.map((v) => (
                <tr key={`view:${v.name}`}>
                  <td>檢視 view「{v.name}」</td>
                  <td className={v.allowed ? "run-ok" : "run-failed"}>{v.allowed ? "允許" : "拒絕"}</td>
                  <td>{v.allowed ? "" : "workbook 或這個 view 的規則不允許"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </div>
  );
}

// 權限範本（與 Tableau 2021.2 相同；沒有網頁編輯、移動等這裡沒有的能力）
const VIEW = ["Read", "Filter", "ViewComments", "AddComment", "ExportImage", "ExportData"];
const EXPLORE = [...VIEW, "ViewUnderlyingData", "ShareView", "ExportXml"];
const PUBLISH = [...EXPLORE, "Write"];
const WORKBOOK_TEMPLATES: [string, string[]][] = [
  ["檢視", VIEW],
  ["探索", EXPLORE],
  ["發布", PUBLISH],
  ["管理", [...PUBLISH, "Delete", "ChangePermissions"]],
];
const PROJECT_TEMPLATES: [string, string[]][] = [
  ["檢視", ["Read"]],
  ["發布", ["Read", "Write"]],
];
const DATASOURCE_TEMPLATES: [string, string[]][] = [
  ["檢視", ["Read", "Connect"]],
  ["探索", ["Read", "Connect", "ExportXml"]],
  ["發布", ["Read", "Connect", "ExportXml", "Write"]],
  ["管理", ["Read", "Connect", "ExportXml", "Write", "Delete", "ChangePermissions"]],
];
const DATASOURCE_CAPABILITIES: Record<string, string> = {
  Read: "檢視",
  Connect: "連線",
  ExportXml: "下載",
  Write: "覆蓋",
  Delete: "刪除",
  ChangePermissions: "設定權限",
};

/** 範本控制的能力：報表為全部；Project 為檢視與發布（Project Leader 另外設定）。 */
function templatesFor(
  capabilities: Record<string, string>,
): { domain: string[]; templates: [string, string[]][] } | null {
  if ("Connect" in capabilities) return { domain: Object.keys(capabilities), templates: DATASOURCE_TEMPLATES };
  if ("ChangePermissions" in capabilities) return { domain: Object.keys(capabilities), templates: WORKBOOK_TEMPLATES };
  if ("ProjectLeader" in capabilities) return { domain: ["Read", "Write"], templates: PROJECT_TEMPLATES };
  return null;
}

function templateOf(rule: Rule, domain: string[], templates: [string, string[]][]): string {
  const set = domain.filter((c) => rule.capabilities[c]);
  if (set.length === 0) return "無";
  if (domain.every((c) => rule.capabilities[c] === "Deny")) return "拒絕";
  for (const [name, allow] of templates) {
    if (set.length === allow.length && allow.every((c) => rule.capabilities[c] === "Allow")) return name;
  }
  return "自訂";
}

function applyTemplate(rule: Rule, name: string, domain: string[], templates: [string, string[]][]): Rule {
  const next: Record<string, Mode> = {};
  for (const [capability, mode] of Object.entries(rule.capabilities)) {
    if (!domain.includes(capability)) next[capability] = mode;
  }
  if (name === "拒絕") for (const c of domain) next[c] = "Deny";
  const allow = templates.find(([n]) => n === name)?.[1] ?? [];
  for (const c of allow) next[c] = "Allow";
  return { ...rule, capabilities: next };
}

function sameGrantee(a: Grantee, b: Grantee): boolean {
  return (
    a.kind === b.kind &&
    a.name.toLowerCase() === b.name.toLowerCase() &&
    (a.domain ?? "").toLowerCase() === (b.domain ?? "").toLowerCase()
  );
}

function granteeLabel(grantee: Grantee): string {
  if (grantee.kind === "group") return `群組：${grantee.name}`;
  return `使用者：${grantee.domain ? `${grantee.domain}\\${grantee.name}` : grantee.name}`;
}

const MODE_NAMES: Record<string, string> = { Allow: "允許", Deny: "拒絕", "": "未指定" };
/** 點一下格子：未指定 → 允許 → 拒絕 → 未指定（與 Tableau Server 的權限規則相同）。 */
const NEXT_MODE: Record<string, string> = { "": "Allow", Allow: "Deny", Deny: "" };

/**
 * 權限規則（Tableau Server 的 permission rules）：每列一個群組或使用者，名稱後面是「…」，再來是範本與每一項能力的
 * 格子——綠色打勾是允許、紅色的叉是拒絕、灰色是未指定，點一下切換；最下面新增群組或使用者的規則。
 */
function RulesTable({
  site,
  capabilities,
  rules,
  onChange,
  legend = true,
}: {
  site: Grantees;
  capabilities: Record<string, string>;
  rules: Rule[];
  onChange: (rules: Rule[]) => void;
  /** 格子的圖例（一個對話框有好幾張規則表時只在第一張顯示） */
  legend?: boolean;
}) {
  const template = templatesFor(capabilities);
  // 同名的使用者在多個網域時才寫網域
  const names = new Map<string, number>();
  for (const u of site.users) names.set(u.name.toLowerCase(), (names.get(u.name.toLowerCase()) ?? 0) + 1);
  const choices: { grantee: Grantee; label: string }[] = [
    ...["All Users", ...site.groups.map((g) => g.name)].map((name) => ({
      grantee: { kind: "group" as const, name },
      label: `群組：${name}`,
    })),
    ...site.users.map((u) => {
      const grantee: Grantee = { kind: "user", name: u.name };
      if ((names.get(u.name.toLowerCase()) ?? 0) > 1) grantee.domain = u.domain;
      return { grantee, label: `${granteeLabel(grantee)}${u.full_name ? `（${u.full_name}）` : ""}` };
    }),
  ].filter((c) => !rules.some((r) => sameGrantee(r.grantee, c.grantee)));
  const update = (index: number, rule: Rule) => onChange(rules.map((r, i) => (i === index ? rule : r)));
  const set = (index: number, capability: string, value: string) => {
    const next = { ...rules[index].capabilities };
    if (value === "") delete next[capability];
    else next[capability] = value as Mode;
    update(index, { ...rules[index], capabilities: next });
  };
  return (
    <div className="rules">
      <table className="admin-table permissions">
        <thead>
          <tr>
            <th>群組／使用者</th>
            <th className="row-actions">動作</th>
            {template && <th>範本</th>}
            {Object.entries(capabilities).map(([key, label]) => (
              <th key={key} className="capability" title={key}>
                {label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rules.map((rule, index) => (
            <tr
              key={`${rule.grantee.kind}:${rule.grantee.domain ?? ""}:${rule.grantee.name}`}
              data-grantee={rule.grantee.name}
            >
              <td className="grantee name-cell" title={granteeLabel(rule.grantee)}>
                <span className="name-wrap">
                  <Badge name={rule.grantee.name} shape={rule.grantee.kind === "group" ? "square" : "circle"} />
                  <span className="name-text">
                    {rule.grantee.domain ? `${rule.grantee.domain}\\${rule.grantee.name}` : rule.grantee.name}
                    <span className="hint grantee-kind">{rule.grantee.kind === "group" ? "群組" : "使用者"}</span>
                  </span>
                </span>
              </td>
              <RowActions
                name={`${rule.grantee.name} 的規則`}
                items={[
                  { label: "刪除規則", danger: true, onSelect: () => onChange(rules.filter((_, i) => i !== index)) },
                ]}
              />
              {template && (
                <td>
                  <select
                    aria-label={`${rule.grantee.name} 範本`}
                    value={templateOf(rule, template.domain, template.templates)}
                    onChange={(e) =>
                      update(index, applyTemplate(rule, e.target.value, template.domain, template.templates))
                    }
                  >
                    <option value="無">無</option>
                    {template.templates.map(([name]) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                    <option value="拒絕">拒絕</option>
                    <option value="自訂" disabled>
                      自訂
                    </option>
                  </select>
                </td>
              )}
              {Object.keys(capabilities).map((capability) => {
                const mode = rule.capabilities[capability] ?? "";
                return (
                  <td key={capability} className="capability">
                    <button
                      type="button"
                      className={`cap ${mode === "Deny" ? "deny" : mode ? "allow" : "none"}`}
                      aria-label={`${rule.grantee.name} ${capabilities[capability]}：${MODE_NAMES[mode]}`}
                      title={`${capabilities[capability]}：${MODE_NAMES[mode]}（點一下切換）`}
                      data-mode={mode}
                      onClick={() => set(index, capability, NEXT_MODE[mode])}
                    >
                      {mode === "Deny" ? "✕" : mode ? "✓" : ""}
                    </button>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
      {rules.length === 0 && (
        <p className="hint">沒有規則：只有管理員、擁有者與 Project Leader 可以使用。</p>
      )}
      <div className="add-rule">
        <select
          aria-label="新增對象"
          value=""
          onChange={(e) => {
            const choice = choices[Number(e.target.value)];
            if (e.target.value !== "" && choice) onChange([...rules, { grantee: choice.grantee, capabilities: {} }]);
          }}
        >
          <option value="">＋ 新增群組／使用者的規則…</option>
          {choices.map((c, i) => (
            <option key={c.label} value={String(i)}>
              {c.label}
            </option>
          ))}
        </select>
        {legend && (
          <span className="cap-legend" aria-hidden="true">
            <span className="cap allow">✓</span>允許
            <span className="cap deny">✕</span>拒絕
            <span className="cap none" />
            未指定（點格子切換）
          </span>
        )}
      </div>
    </div>
  );
}

// ------------------------------------------------------------ 使用者

function UsersTab({ site, me, run }: { site: Site; me: Me; run: Run }) {
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<SiteUser | null>(null);
  const [roleOf, setRoleOf] = useState<SiteUser[] | null>(null);
  const [groupsOf, setGroupsOf] = useState<SiteUser[] | null>(null);
  const [removing, setRemoving] = useState<SiteUser[] | null>(null);
  const [filter, setFilter] = useState("");
  const [role, setRole] = useState("");
  const [filtering, setFiltering] = useState(false);
  const text = filter.trim().toLowerCase();
  const groupsOfUser = (user: SiteUser) => user.groups.filter((g) => g !== "All Users");
  const login = (user: SiteUser) => (user.domain && user.domain !== "local" ? `${user.domain}\\${user.name}` : user.name);
  const sort = useSort(
    site.users.filter(
      (u) =>
        (!role || u.site_role === role) && `${u.name} ${u.full_name ?? ""} ${u.email ?? ""}`.toLowerCase().includes(text),
    ),
    {
      name: (u) => u.full_name || u.name,
      login,
      role: (u) => ROLE_NAMES[u.site_role ?? ""] ?? u.site_role,
      groups: (u) => groupsOfUser(u).length,
      email: (u) => u.email,
    },
    "name",
  );
  const shown = sort.rows;
  const selection = useSelection(shown.map(userKey));
  const chosen = shown.filter((u) => selection.has(userKey(u)));
  const self = me.user?.username ?? "";
  return (
    <section className="admin-section">
      <div className="admin-actions">
        <button type="button" className="primary" onClick={() => setAdding(true)}>
          新增使用者
        </button>
        <SelectionActions
          selection={selection}
          items={[
            { label: "群組成員資格…", onSelect: () => setGroupsOf(chosen) },
            { label: "站台角色…", onSelect: () => setRoleOf(chosen) },
            { label: "移除…", danger: true, onSelect: () => setRemoving(chosen) },
          ]}
        />
        <span className="admin-filters">
          {shown.length !== site.users.length && <span className="hint">顯示 {shown.length} 位</span>}
          <FilterButton open={filtering} active={text !== "" || role !== ""} onToggle={() => setFiltering(!filtering)} />
        </span>
      </div>
      <FilterLayout
        open={filtering}
        panel={
          <>
            <input
              type="search"
              placeholder="搜尋"
              aria-label="搜尋使用者"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
            <h3>進階篩選</h3>
            <label>
              站台角色
              <select aria-label="依站台角色篩選" value={role} onChange={(e) => setRole(e.target.value)}>
                <option value="">任何站台角色</option>
                {site.site_roles.map((r) => (
                  <option key={r} value={r}>
                    {ROLE_NAMES[r] ?? r}
                  </option>
                ))}
              </select>
            </label>
          </>
        }
      >
        <table className="admin-table">
          <thead>
            <tr>
              <SelectAll selection={selection} />
              <SortHeader sort={sort} column="name">
                顯示名稱
              </SortHeader>
              <th className="row-actions">動作</th>
              <SortHeader sort={sort} column="login">
                使用者名稱
              </SortHeader>
              <SortHeader sort={sort} column="role">
                站台角色
              </SortHeader>
              <SortHeader sort={sort} column="groups">
                群組
              </SortHeader>
              <SortHeader sort={sort} column="email">
                email
              </SortHeader>
            </tr>
          </thead>
          <tbody>
            {shown.map((user) => {
              const groups = groupsOfUser(user);
              return (
                <tr key={userKey(user)} data-user={user.name} className={selection.has(userKey(user)) ? "selected" : ""}>
                  <SelectRow selection={selection} id={userKey(user)} name={user.name} />
                  <NameCell icon={<Badge name={user.full_name || user.name} />}>
                    <button type="button" className="link name-link" onClick={() => setEditing(user)}>
                      {user.full_name || user.name}
                    </button>
                  </NameCell>
                  <RowActions
                    name={user.name}
                    items={[
                      { label: "編輯…", onSelect: () => setEditing(user) },
                      { label: "群組成員資格…", onSelect: () => setGroupsOf([user]) },
                      {
                        label: "站台角色…",
                        disabled: user.name === self,
                        title: user.name === self ? "不能改自己的站台角色" : undefined,
                        onSelect: () => setRoleOf([user]),
                      },
                      {
                        label: "移除…",
                        danger: true,
                        disabled: user.name === self,
                        title: user.name === self ? "不能移除自己" : undefined,
                        onSelect: () => setRemoving([user]),
                      },
                    ]}
                  />
                  <td>{login(user)}</td>
                  <td data-role={user.site_role ?? ""}>{ROLE_NAMES[user.site_role ?? ""] ?? user.site_role ?? "—"}</td>
                  <td data-groups={groups.join("、")} title={groups.join("、")}>
                    {groups.length}
                  </td>
                  <td>{user.email ?? ""}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        {shown.length === 0 && <p className="hint">沒有符合的使用者。</p>}
      </FilterLayout>
      {adding && <NewUserDialog site={site} onClose={() => setAdding(false)} run={run} />}
      {editing && <EditUserDialog user={editing} onClose={() => setEditing(null)} run={run} />}
      {roleOf && <SiteRoleDialog site={site} users={roleOf} self={self} onClose={() => setRoleOf(null)} run={run} />}
      {groupsOf && <GroupMembershipDialog site={site} users={groupsOf} onClose={() => setGroupsOf(null)} run={run} />}
      {removing && <RemoveUsersDialog users={removing} self={self} onClose={() => setRemoving(null)} run={run} />}
    </section>
  );
}

function userKey(user: SiteUser): string {
  return `${user.domain ?? ""}\\${user.name}`;
}

/** 站台角色：一位或選取的多位一起改（自己的不能改，免得把自己鎖在站台管理外面）。 */
function SiteRoleDialog({
  site,
  users,
  self,
  onClose,
  run,
}: {
  site: Site;
  users: SiteUser[];
  self: string;
  onClose: () => void;
  run: Run;
}) {
  const targets = users.filter((u) => u.name !== self);
  const same = targets.every((u) => u.site_role === targets[0]?.site_role) ? targets[0]?.site_role : null;
  const [role, setRole] = useState(same && site.site_roles.includes(same) ? same : "Viewer");
  return (
    <Modal
      title={users.length === 1 ? `「${users[0].name}」的站台角色` : `${users.length} 位使用者的站台角色`}
      onClose={onClose}
    >
      <label className="admin-field">
        站台角色
        <select autoFocus value={role} onChange={(e) => setRole(e.target.value)}>
          {site.site_roles.map((r) => (
            <option key={r} value={r}>
              {ROLE_NAMES[r] ?? r}
            </option>
          ))}
        </select>
      </label>
      <p className="hint">站台角色決定一個人最多能做什麼；看不看得到某份報表另外由權限決定。</p>
      {targets.length !== users.length && <p className="hint">選取的人裡有你自己：不會改自己的站台角色。</p>}
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          disabled={targets.length === 0}
          onClick={() =>
            void run(
              () =>
                forEach(
                  targets,
                  (u) => u.name,
                  (u) => adminApi.updateUser(u, { site_role: role }),
                ),
              "已更新站台角色",
            ).then((ok) => ok && onClose())
          }
        >
          變更站台角色
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

type Membership = "all" | "some" | "none";

/** 群組成員資格：打勾的群組加入選取的每一位，取消的移出；選取的人裡只有一部分在的群組（短橫線）不動。 */
function GroupMembershipDialog({
  site,
  users,
  onClose,
  run,
}: {
  site: Site;
  users: SiteUser[];
  onClose: () => void;
  run: Run;
}) {
  const groups = site.groups.map((g) => g.name).filter((g) => g !== "All Users");
  const [states, setStates] = useState<Record<string, Membership>>(() =>
    Object.fromEntries(
      groups.map((g) => {
        const inside = users.filter((u) => u.groups.includes(g)).length;
        return [g, inside === 0 ? "none" : inside === users.length ? "all" : "some"];
      }),
    ),
  );
  const [filter, setFilter] = useState("");
  const save = () =>
    forEach(
      users,
      (u) => u.name,
      (u) => {
        const next = new Set(u.groups);
        for (const g of groups) {
          if (states[g] === "all") next.add(g);
          else if (states[g] === "none") next.delete(g);
        }
        const changed = next.size !== u.groups.length || u.groups.some((g) => !next.has(g));
        return changed ? adminApi.updateUser(u, { groups: [...next] }) : Promise.resolve();
      },
    );
  return (
    <Modal
      title={users.length === 1 ? `「${users[0].name}」的群組成員資格` : `${users.length} 位使用者的群組成員資格`}
      onClose={onClose}
    >
      {groups.length > 8 && (
        <input
          type="search"
          placeholder="搜尋群組"
          aria-label="搜尋群組"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
      )}
      {groups.length === 0 && <p className="hint">站台還沒有群組：先在「群組」新增。</p>}
      <div className="checklist" role="group" aria-label="群組">
        {groups
          .filter((g) => g.toLowerCase().includes(filter.trim().toLowerCase()))
          .map((g) => (
            <label key={g}>
              <input
                type="checkbox"
                checked={states[g] === "all"}
                ref={(box) => {
                  if (box) box.indeterminate = states[g] === "some";
                }}
                onChange={() => setStates({ ...states, [g]: states[g] === "all" ? "none" : "all" })}
              />
              {g}
            </label>
          ))}
      </div>
      <p className="hint">每個人都在「All Users」群組中，不用設定。</p>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() => void run(save, "已更新群組成員資格").then((ok) => ok && onClose())}
        >
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

/** 移除使用者：還擁有內容的人要先換擁有者，移除時跳過並列出來。 */
function RemoveUsersDialog({
  users,
  self,
  onClose,
  run,
}: {
  users: SiteUser[];
  self: string;
  onClose: () => void;
  run: Run;
}) {
  const owners = users.filter((u) => u.owns > 0 && u.name !== self);
  const targets = users.filter((u) => u.owns === 0 && u.name !== self);
  const names = (list: SiteUser[]) => list.map((u) => u.name).join("、");
  return (
    <Modal title={users.length === 1 ? "移除使用者" : `移除 ${users.length} 位使用者`} onClose={onClose}>
      {targets.length > 0 && (
        <p>
          移除 {targets.length > 3 ? `${targets.length} 位使用者` : `「${names(targets)}」`}
          ？移除後不能再登入，權限設定中的這{targets.length > 1 ? "幾" : ""}位使用者也一併移除。
        </p>
      )}
      {owners.length > 0 && (
        <p className="warn-text">
          {names(owners)} 還擁有內容（{owners.map((u) => `${u.owns} 項`).join("、")}），要先換擁有者才能移除
          {targets.length > 0 ? "：這次不會移除" : ""}。
        </p>
      )}
      {users.some((u) => u.name === self) && <p className="hint">不能移除自己。</p>}
      <div className="dialog-actions">
        <button
          type="button"
          className="danger"
          disabled={targets.length === 0}
          onClick={() =>
            void run(
              () =>
                forEach(
                  targets,
                  (u) => u.name,
                  (u) => adminApi.deleteUser(u),
                ),
              targets.length > 1 ? `已移除 ${targets.length} 位使用者` : "已移除使用者",
            ).then((ok) => ok && onClose())
          }
        >
          移除
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

/** 修改使用者的顯示名稱與 email（登入名稱是身分，不能改；站台角色與群組在清單上改）。 */
function EditUserDialog({ user, onClose, run }: { user: SiteUser; onClose: () => void; run: Run }) {
  const [fullName, setFullName] = useState(user.full_name ?? "");
  const [email, setEmail] = useState(user.email ?? "");
  return (
    <Modal title={`編輯使用者「${user.name}」`} onClose={onClose}>
      <label className="admin-field">
        顯示名稱
        <input autoFocus value={fullName} onChange={(e) => setFullName(e.target.value)} />
      </label>
      <label className="admin-field">
        email
        <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      <p className="hint">訂閱與資料警示的信寄到這個 email；留空表示沒有。</p>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() =>
            void run(
              () => adminApi.updateUser(user, { full_name: fullName.trim(), email: email.trim() }),
              "已更新使用者",
            ).then((ok) => ok && onClose())
          }
        >
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function NewUserDialog({ site, onClose, run }: { site: Site; onClose: () => void; run: Run }) {
  const [name, setName] = useState("");
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [domain, setDomain] = useState("");
  const [role, setRole] = useState("Viewer");
  return (
    <Modal title="新增使用者" onClose={onClose}>
      <p className="hint">使用者名稱是登入的帳號，也是報表公式 USERNAME() 的值；AD 帳號另外填網域。</p>
      <label className="admin-field">
        使用者名稱
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="admin-field">
        顯示名稱
        <input value={fullName} onChange={(e) => setFullName(e.target.value)} />
      </label>
      <label className="admin-field">
        email
        <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} />
      </label>
      <label className="admin-field">
        網域
        <input value={domain} placeholder="（本機帳號不用填）" onChange={(e) => setDomain(e.target.value)} />
      </label>
      <label className="admin-field">
        站台角色
        <select value={role} onChange={(e) => setRole(e.target.value)}>
          {site.site_roles.map((r) => (
            <option key={r} value={r}>
              {ROLE_NAMES[r] ?? r}
            </option>
          ))}
        </select>
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          disabled={!name.trim()}
          onClick={() => {
            const body = {
              name: name.trim(),
              full_name: fullName || null,
              email: email || null,
              domain: domain || null,
              site_role: role,
            };
            void run(() => adminApi.createUser(body), "已新增使用者").then((ok) => ok && onClose());
          }}
        >
          新增
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

// ------------------------------------------------------------ 群組

function GroupsTab({ site, run }: { site: Site; run: Run }) {
  const [creating, setCreating] = useState(false);
  const [renaming, setRenaming] = useState<Group | null>(null);
  const [members, setMembers] = useState<Group | null>(null);
  const [removing, setRemoving] = useState<Group[] | null>(null);
  // 「All Users」是每個人都在的群組，不能改名或刪除：不列入勾選
  const builtin = (group: Group) => group.name === "All Users";
  const sort = useSort(site.groups, { name: (g) => g.name, members: (g) => g.members.length }, "name");
  const selection = useSelection(sort.rows.filter((g) => !builtin(g)).map((g) => g.name));
  const chosen = sort.rows.filter((g) => selection.has(g.name));
  return (
    <section className="admin-section">
      <div className="admin-actions">
        <button type="button" className="primary" onClick={() => setCreating(true)}>
          新增群組
        </button>
        <SelectionActions selection={selection} items={[{ label: "刪除…", danger: true, onSelect: () => setRemoving(chosen) }]} />
      </div>
      <table className="admin-table">
        <thead>
          <tr>
            <SelectAll selection={selection} />
            <SortHeader sort={sort} column="name">
              名稱
            </SortHeader>
            <th className="row-actions">動作</th>
            <SortHeader sort={sort} column="members">
              使用者
            </SortHeader>
          </tr>
        </thead>
        <tbody>
          {sort.rows.map((group) => (
            <tr key={group.name} data-group={group.name} className={selection.has(group.name) ? "selected" : ""}>
              {builtin(group) ? (
                <td className="select-cell">
                  <input type="checkbox" disabled aria-label="內建的群組，不能刪除" title="內建的群組，不能刪除" />
                </td>
              ) : (
                <SelectRow selection={selection} id={group.name} name={group.name} />
              )}
              <NameCell icon={<Badge name={group.name} shape="square" />}>
                <button type="button" className="link name-link" onClick={() => setMembers(group)}>
                  {group.name}
                </button>
              </NameCell>
              <RowActions
                name={group.name}
                items={[
                  { label: "成員…", onSelect: () => setMembers(group) },
                  { label: "改名…", disabled: builtin(group), onSelect: () => setRenaming(group) },
                  { label: "刪除…", danger: true, disabled: builtin(group), onSelect: () => setRemoving([group]) },
                ]}
              />
              <td data-members={group.members.join("、")} title={group.members.join("、")}>
                {group.members.length}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {site.groups.length === 0 && <p className="hint">還沒有群組。每個人都在「All Users」群組中，不用另外建立。</p>}
      {creating && (
        <PromptDialog
          title="新增群組"
          label="名稱"
          onClose={() => setCreating(false)}
          onSubmit={(name) => run(() => adminApi.createGroup({ name, members: [] }), "已新增群組")}
        />
      )}
      {renaming && (
        <PromptDialog
          title={`群組「${renaming.name}」改名`}
          label="名稱"
          initial={renaming.name}
          hint="報表公式中的 ISMEMBEROF 以群組名稱判斷：改名後用到舊名稱的列層級權限要一併修改。"
          onClose={() => setRenaming(null)}
          onSubmit={(name) => run(() => adminApi.updateGroup(renaming.name, { name }))}
        />
      )}
      {members && (
        <ChecklistDialog
          title={`「${members.name}」的成員`}
          options={site.users.map((u) => u.name)}
          checked={members.members}
          onClose={() => setMembers(null)}
          onSave={(list) => run(() => adminApi.updateGroup(members.name, { members: list }), "已更新成員")}
        />
      )}
      {removing && (
        <ConfirmDialog
          title={removing.length === 1 ? "刪除群組" : `刪除 ${removing.length} 個群組`}
          message={`刪除群組「${removing.map((g) => g.name).join("、")}」？成員不會被刪除，權限設定中的這${
            removing.length > 1 ? "幾" : ""
          }個群組一併移除。`}
          onClose={() => setRemoving(null)}
          onConfirm={() =>
            run(
              () =>
                forEach(
                  removing,
                  (g) => g.name,
                  (g) => adminApi.deleteGroup(g.name),
                ),
              removing.length > 1 ? `已刪除 ${removing.length} 個群組` : "已刪除群組",
            )
          }
        />
      )}
    </section>
  );
}

// ------------------------------------------------------------ 修改紀錄

// ------------------------------------------------------------ 使用統計

const USAGE_PERIODS = [30, 90, 180, 365];

/**
 * 使用統計（Tableau Server 管理員檢視中的流量）：期間內每份報表與各 view 的檢視次數、人數與最後檢視的時間；
 * 沒有人看的報表也列出（移轉之後找得出不必再維護的報表）。
 */
function UsageTab() {
  const [days, setDays] = useState(90);
  const [usage, setUsage] = useState<Usage | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [unused, setUnused] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  useEffect(() => {
    setUsage(null);
    setError(null);
    adminApi
      .usage(days)
      .then(setUsage)
      .catch((e: Error) => setError(e.message));
  }, [days]);
  const idle = usage?.workbooks.filter((w) => w.visits === 0).length ?? 0;
  const shown = usage?.workbooks.filter((w) => !unused || w.visits === 0) ?? [];
  return (
    <section className="admin-section">
      <div className="admin-actions">
        <label>
          期間{" "}
          <select aria-label="期間" value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {USAGE_PERIODS.map((d) => (
              <option key={d} value={d}>
                最近 {d} 天
              </option>
            ))}
          </select>
        </label>
        <label>
          <input type="checkbox" checked={unused} onChange={(e) => setUnused(e.target.checked)} /> 只看沒有人看的
        </label>
        {usage && (
          <span className="hint">
            {usage.workbooks.length} 份報表，其中 {idle} 份在這段期間沒有人看
          </span>
        )}
      </div>
      {error && <p className="error">{error}</p>}
      {usage && !usage.recording && (
        <p className="hint">這台伺服器沒有記使用紀錄（啟動時要有使用紀錄的目錄）：下面的次數都是 0。</p>
      )}
      {!usage && !error && <p className="hint">載入中…</p>}
      {usage && (
        <table className="admin-table usage-table">
          <thead>
            <tr>
              <th>報表</th>
              <th>檢視次數</th>
              <th>人數</th>
              <th>最後檢視</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {shown.map((w) => (
              <UsageRows
                key={w.workbook}
                item={w}
                open={open === w.workbook}
                toggle={() => setOpen(open === w.workbook ? null : w.workbook)}
              />
            ))}
            {shown.length === 0 && (
              <tr>
                <td colSpan={5} className="hint">
                  {unused ? "這段期間每份報表都有人看。" : "沒有報表。"}
                </td>
              </tr>
            )}
          </tbody>
        </table>
      )}
    </section>
  );
}

function UsageRows({ item, open, toggle }: { item: Usage["workbooks"][number]; open: boolean; toggle: () => void }) {
  return (
    <>
      <tr data-usage={item.workbook} className={item.visits === 0 ? "usage-idle" : ""}>
        <td>
          <a href={`/w/${encodeURIComponent(item.workbook)}/views`}>{item.name || item.workbook}</a>
        </td>
        <td>{item.visits}</td>
        <td>{item.users}</td>
        <td>{item.last ? formatTime(item.last) : "—"}</td>
        <td className="actions">
          {item.views.length > 0 && (
            <button type="button" className="link" aria-expanded={open} onClick={toggle}>
              {open ? "收起" : `各 view（${item.views.length}）`}
            </button>
          )}
        </td>
      </tr>
      {open &&
        item.views.map((v) => (
          <tr key={`${item.workbook}:${v.kind}:${v.view}`} className="usage-view">
            <td>
              {v.view}
              <span className="hint">
                {" "}
                {v.kind === "dashboard" ? "dashboard" : v.kind === "story" ? "Story" : "工作表"}
              </span>
            </td>
            <td>{v.visits}</td>
            <td>{v.users}</td>
            <td>{v.last ? formatTime(v.last) : "—"}</td>
            <td />
          </tr>
        ))}
    </>
  );
}

function ChangesTab() {
  const [changes, setChanges] = useState<Change[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    adminApi
      .changes()
      .then(setChanges)
      .catch((e: Error) => setError(e.message));
  }, []);
  if (error) return <p className="error">{error}</p>;
  if (!changes) return <p>載入中…</p>;
  return (
    <section className="admin-section">
      <table className="admin-table">
        <thead>
          <tr>
            <th>時間</th>
            <th>修改的人</th>
            <th>動作</th>
            <th>對象</th>
          </tr>
        </thead>
        <tbody>
          {changes.map((change, index) => (
            <tr key={index}>
              <td>{formatTime(change.time)}</td>
              <td>{change.user}</td>
              <td>
                {ACTION_NAMES[change.action] ?? change.action}
                {change.fields?.length ? <span className="hint">（{change.fields.join("、")}）</span> : null}
              </td>
              <td>{change.target}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {changes.length === 0 && <p className="hint">還沒有修改紀錄。</p>}
    </section>
  );
}
