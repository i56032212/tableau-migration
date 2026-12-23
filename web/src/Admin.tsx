import { useCallback, useEffect, useRef, useState } from "react";
import { errorText, request } from "./api";
import {
  Badge,
  FilterButton,
  FilterLayout,
  forEach,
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
import { ChecklistDialog, ConfirmDialog, PromptDialog } from "./dialogs";
import { redirect } from "./nav";
import { formatTime, Modal } from "./Server";
import { ADMIN_NAV } from "./Shell";
import type { Me } from "./types";

// 站台管理：使用者、群組、排程、作業與站台狀態；權限的對話框也在這裡（Project 與報表在探索裡管理，見 ContentManage.tsx）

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
export interface Project {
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
export interface SiteUser {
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
export interface TableauWorkbook {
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
export interface Site {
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
  /** 匯入使用者（user.import）：各類的數量 */
  created?: number;
  updated?: number;
  unchanged?: number;
  skipped?: number;
}

/** 匯入使用者的結果：每一行不是建立、更新、沒有變更，就是略過（原因在 problems）。 */
interface ImportResult {
  processed: number;
  skipped: number;
  created: string[];
  updated: string[];
  unchanged: string[];
  problems: { line: number; name: string; reason: string }[];
  /** 第一行是標題列，已經略過 */
  header: boolean;
  /** 填了密碼的行數（密碼那一欄沒有用到） */
  passwords: number;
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
export const adminApi = {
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
  /** 從 CSV 匯入使用者：請求的內容就是檔案（伺服器只接受 UTF-8） */
  importUsers: (file: File) =>
    request<ImportResult>(`/api/admin/users/import?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      body: file,
      headers: { "Content-Type": "text/csv" },
    }),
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
  "user.import": "匯入使用者",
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
  "extract.refresh": "立即重新整理萃取",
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

type Tab = "users" | "groups" | "schedules" | "jobs" | "tasks" | "status" | "settings";
type StatusTab = "usage" | "changes";
/** 管理的區域（導覽列在共用的外框 Shell.tsx）。 */
const NAV = ADMIN_NAV as [Tab, string, IconName][];
const TITLES: Partial<Record<Tab, string>> = { users: "站台使用者" };
/** 站台狀態頁列出的分析（Tableau Server 的管理檢視）：名稱、說明與連到哪裡。 */
const ANALYSES: { name: string; about: string; to: string }[] = [
  { name: "檢視的流量", about: "發布的報表與各 view 的檢視次數、人數與最後檢視的時間。", to: "/admin/status/usage" },
  { name: "萃取的背景工作", about: "萃取更新完成與失敗的作業。", to: "/admin/jobs?type=extract" },
  { name: "非萃取的背景工作", about: "訂閱與資料警示完成與失敗的作業。", to: "/admin/jobs?type=other" },
  { name: "修改紀錄", about: "誰在什麼時候改了站台的使用者、群組、權限、排程與內容。", to: "/admin/status/changes" },
];
const STATUS_TITLES: Record<StatusTab, string> = { usage: "檢視的流量", changes: "修改紀錄" };

/** 導覽列上目前的項目（網址的區域，含之前的網址）。 */
export function adminActive(tab?: string, sub?: string): string {
  return adminRoute(tab, sub).tab;
}

/**
 * 網址 → 區域與分頁。之前的網址（/admin/runs、/admin/status/runs、/admin/usage、/admin/changes）照樣可以用；
 * /admin 與之前的「內容與權限」（/admin/content）換到探索（Project、報表與權限在那裡管理，見 AdminPage）。
 */
function adminRoute(tab?: string, sub?: string): { tab: Tab; sub?: string } {
  if (tab === "runs" || (tab === "status" && sub === "runs")) return { tab: "jobs" };
  if (tab === "usage" || tab === "changes") return { tab: "status", sub: tab };
  if (tab === "status") return { tab, sub: sub === "usage" || sub === "changes" ? sub : undefined };
  if (tab === "tasks") return { tab, sub: TASK_TABS.some(([t]) => t === sub) ? sub : "extracts" };
  return { tab: NAV.some(([t]) => t === tab) ? (tab as Tab) : "users" };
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
  const route = adminRoute(tab, sub);
  const current = route.tab;
  // 內容（Project、報表、權限）在探索裡管理：/admin 與之前的 /admin/content 換過去
  const moved = !tab || tab === "content";
  useEffect(() => {
    if (moved) redirect("/explore");
  }, [moved]);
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
  if (moved) return null;
  if (!me.user?.admin) {
    return (
      <>
        <h1>站台管理</h1>
        <p className="error">站台管理只有站台管理員可以使用。</p>
      </>
    );
  }
  const link = (to: string) => (e: React.MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    go(to);
  };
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
    <>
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
    </>
  );
}

export type Run = (work: () => Promise<unknown>, done?: string) => Promise<boolean>;

// ------------------------------------------------------------ 權限的對話框（探索、報表頁與資料源頁共用）

/** Project 的權限對話框要用的資料（GET /api/projects/<Project>/manage，能設定權限的人才拿得到）。 */
export interface ProjectPermissions extends Grantees {
  id: string;
  path: string;
  content_permissions: string;
  rules: Rule[];
  workbook_defaults: Rule[];
  project_capabilities: Record<string, string>;
  workbook_capabilities: Record<string, string>;
  /** 報表的權限可以選的管理方式 */
  modes: string[];
  /** 上層鎖定權限並套用到巢狀 Project 的那個 Project：這個 Project 的權限要在那裡設定 */
  managed_by: { id: string; path: string } | null;
}

export function ProjectPermissionsDialog({
  project,
  onClose,
  run,
}: {
  project: ProjectPermissions;
  onClose: () => void;
  run: Run;
}) {
  const [rules, setRules] = useState(project.rules);
  const [defaults, setDefaults] = useState(project.workbook_defaults);
  const [mode, setMode] = useState(project.content_permissions);
  // Tableau 的 Project 權限對話框：上面一排內容類型的分頁，每個分頁是那一類內容的權限規則
  const [kind, setKind] = useState<"project" | "workbook">("project");
  const kinds: ["project" | "workbook", string, number][] = [
    ["project", "Project", rules.length],
    ["workbook", "報表", defaults.length],
  ];
  // Tableau：鎖定權限（含巢狀的 Project）的階層裡，權限只能在鎖定的那個 Project（managing project）上改
  if (project.managed_by)
    return (
      <Modal title={`「${project.path}」的權限`} onClose={onClose}>
        <p className="hint">
          上層的 Project「{project.managed_by.path}」鎖定權限（含巢狀的 Project）：這個 Project 與裡面的報表都依那個
          Project 的權限，要改請到「{project.managed_by.path}」的權限。
        </p>
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>
            關閉
          </button>
        </div>
      </Modal>
    );
  return (
    <Modal title={`「${project.path}」的權限`} onClose={onClose} wide>
      <div className="field-grid">
        <label className="admin-field">
          報表的權限
          <select value={mode} onChange={(e) => setMode(e.target.value)}>
            {project.modes.map((m) => (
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
        <RulesTable site={project} capabilities={project.project_capabilities} rules={rules} onChange={setRules} />
      ) : (
        <>
          <p className="hint">
            報表的預設權限：新發布到這個 Project 的報表沿用這些權限；鎖定時 Project 中的報表一律依這些權限。
          </p>
          <RulesTable
            site={project}
            capabilities={project.workbook_capabilities}
            rules={defaults}
            onChange={setDefaults}
          />
        </>
      )}
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() => {
            const body = { rules, workbook_defaults: defaults, content_permissions: mode };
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

export function WorkbookPermissionsDialog({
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

/** 權限的對象可以選的使用者與群組（站台管理員拿到的是整個站台的資料；其他人設定自己報表的權限時只有名稱）。 */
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
  const [importing, setImporting] = useState(false);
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
        {/* Tableau 的 Add Users：建立一位，或從檔案匯入 */}
        <MenuButton
          label={
            <>
              新增使用者<span className="caret" aria-hidden="true">▾</span>
            </>
          }
          ariaLabel="新增使用者"
          className="primary"
          items={[
            { label: "建立新使用者", onSelect: () => setAdding(true) },
            { label: "從檔案匯入使用者", onSelect: () => setImporting(true) },
          ]}
        />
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
      {importing && <ImportUsersDialog onClose={() => setImporting(false)} run={run} />}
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

/** 名字的清單：太多時只列前面幾個。 */
function nameList(names: string[], limit = 30): string {
  const shown = names.slice(0, limit).join("、");
  return names.length > limit ? `${shown}…等 ${names.length} 位` : shown;
}

/**
 * 從檔案匯入使用者（Tableau Server 的 Users > Add Users > Import from File）：選一個 .csv、按「匯入使用者」，
 * 之後同一個對話框顯示結果——略過與處理的數量、建立與更新了誰、略過的每一行的原因——按「完成」關閉。
 * 檔案的格式與 Tableau 的相同（沒有標題列）；密碼那一欄不使用（這個平台的登入走公司的 SSO）。
 */
function ImportUsersDialog({ onClose, run }: { onClose: () => void; run: Run }) {
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [over, setOver] = useState(false);
  const picker = useRef<HTMLInputElement>(null);
  const start = async () => {
    if (!file) return;
    setBusy(true);
    setFailure(null);
    try {
      const done = await adminApi.importUsers(file);
      setResult(done);
      // 清單重新讀取；訊息留在對話框裡
      void run(async () => undefined);
    } catch (e) {
      setFailure(errorText(e));
    } finally {
      setBusy(false);
    }
  };
  if (result) {
    return (
      <Modal title="從檔案匯入使用者" onClose={onClose}>
        <div className="import-result" role="status">
          <strong>匯入完成</strong>
          <div>{result.skipped} 位使用者已略過</div>
          <div>{result.processed} 位使用者已處理</div>
        </div>
        <div className="import-details">
          {result.created.length > 0 && (
            <p data-import="created">
              <span>{result.created.length} 位使用者已建立。</span>
              <span>{nameList(result.created)}</span>
            </p>
          )}
          {result.updated.length > 0 && (
            <p data-import="updated">
              <span>{result.updated.length} 位使用者已更新。</span>
              <span>{nameList(result.updated)}</span>
            </p>
          )}
          {result.unchanged.length > 0 && (
            <p data-import="unchanged">
              <span>{result.unchanged.length} 位使用者已經在站台上，沒有變更。</span>
              <span>{nameList(result.unchanged)}</span>
            </p>
          )}
          {result.problems.length > 0 && (
            <div data-import="problems">
              <p>
                <span>{result.problems.length} 行略過：</span>
              </p>
              <ul>
                {result.problems.map((problem) => (
                  <li key={problem.line}>
                    第 {problem.line} 行{problem.name ? `（${problem.name}）` : ""}：{problem.reason}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {result.header && <p className="hint">第 1 行是標題列，已略過。</p>}
          {result.passwords > 0 && (
            <p className="hint">
              檔案裡有 {result.passwords} 行填了密碼：這個平台的登入走公司的單一登入，密碼那一欄沒有使用，也沒有儲存。
            </p>
          )}
        </div>
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>
            完成
          </button>
        </div>
      </Modal>
    );
  }
  return (
    <Modal title="從檔案匯入使用者" onClose={onClose}>
      <p className="hint">上傳含有使用者名稱的 .csv 檔案。</p>
      <details className="import-format">
        <summary>檔案的格式</summary>
        <p>
          與 Tableau Server 匯入使用者的檔案相同：UTF-8 編碼、沒有標題列，一行一位使用者，欄位依序是
        </p>
        <ol>
          <li>使用者名稱（必填；AD 帳號寫成「網域\名稱」）</li>
          <li>密碼（不使用，留空）</li>
          <li>顯示名稱</li>
          <li>授權等級：Creator、Explorer、Viewer 或 Unlicensed</li>
          <li>管理員等級：System、Site 或 None</li>
          <li>發布權限：yes 或 no</li>
          <li>email</li>
        </ol>
        <p>
          後面的欄位可以省略。已經在站台上的使用者會照檔案更新顯示名稱、email 與站台角色（檔案有寫的才改）；
          沒有寫站台角色的新使用者是「未授權」。
        </p>
      </details>
      <div
        className={`import-drop${over ? " over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          const dropped = e.dataTransfer.files[0];
          if (dropped) setFile(dropped);
        }}
      >
        <div className="import-file">{file ? file.name : "還沒有選擇檔案"}</div>
        <input
          ref={picker}
          type="file"
          accept=".csv,.txt,text/csv,text/plain"
          aria-label="使用者的 CSV 檔案"
          hidden
          onChange={(e) => {
            setFile(e.target.files?.[0] ?? null);
            setFailure(null);
          }}
        />
        <button type="button" onClick={() => picker.current?.click()}>
          選擇檔案
        </button>
      </div>
      {failure && (
        <p className="error" role="alert">
          {failure}
        </p>
      )}
      <div className="dialog-actions">
        <button type="button" className="primary" disabled={!file || busy} onClick={() => void start()}>
          {busy ? "匯入中…" : "匯入使用者"}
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
                {change.action === "user.import" && change.created !== undefined ? (
                  <span className="hint">
                    （建立 {change.created}、更新 {change.updated ?? 0}、沒有變更 {change.unchanged ?? 0}、略過 {change.skipped ?? 0}）
                  </span>
                ) : null}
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
