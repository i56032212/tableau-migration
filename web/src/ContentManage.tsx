import { useCallback, useEffect, useState } from "react";
import {
  adminApi,
  type Effective,
  PermissionsDialog,
  type ProjectPermissions,
  ProjectPermissionsDialog,
  type Rule,
  type Site,
  WorkbookPermissionsDialog,
} from "./Admin";
import { forEach, type MenuItem } from "./adminList";
import { api, packageUrl, request } from "./api";
import { datasourceApi, PublishDatasourceDialog } from "./Datasources";
import { ChoiceDialog, ConfirmDialog, PromptDialog } from "./dialogs";
import { download } from "./nav";
import { ScheduleExtractDialog } from "./ReportManage";
import { Modal, VersionsDialog } from "./Server";
import type { Me, ReportDetail } from "./types";

/**
 * 內容的管理（Tableau Server 內容清單每一列的「…」選單、選取多個之後的「動作」選單與「新增」）：探索的清單、
 * Project 的頁面與報表頁共用。能做哪些由伺服器決定——
 *
 * - 報表：擁有者、Project 的負責人、有對應能力的人與站台管理員（GET /api/manage/reports）；做動作要用的清單
 *   （可以移去的 Project、站台的使用者與群組、權限規則）在開啟動作時才讀（GET /api/reports/<報表>/manage）
 * - Project：站台管理員，以及 Project 的負責人（擁有者與 Project Leader）對自己負責的（GET /api/manage/projects、
 *   GET /api/projects/<Project>/manage）；最上層的 Project 只有站台管理員能新增與刪除
 * - 資料源（伺服器上的 Published Data Source）：擁有者、Project 的負責人、有對應能力的人與站台管理員
 *   （GET /api/manage/datasources、GET /api/datasources/<資料源>/manage）；萃取型的資料源多一項「重新整理萃取…」
 *   （替它選萃取更新的排程，ReportManage.tsx 的 ScheduleExtractDialog）
 * - 還沒發布的 Tableau workbook：站台管理員（GET /api/admin/site）
 *
 * 什麼都不能做的人看不到這些選單。
 */

/** 每一類內容都有的管理動作（一個對話框可以對多個項目做）。 */
type CommonAction = "rename" | "move" | "permissions" | "owner" | "delete";
/** extract：替有萃取的報表、萃取型的資料源排萃取更新或立即重新整理（Project 沒有） */
export type Action = CommonAction | "extract";
export type Can = Record<CommonAction, boolean> & { extract?: boolean };

/** 可以管理的內容：Project、報表庫的報表、資料源、Tableau 匯入但還沒發布的 workbook（只有權限）。 */
export interface Target {
  kind: "project" | "report" | "datasource" | "tableau";
  id: string;
  name: string;
  /** 報表庫的報表：最新的版本，與登入者能不能下載、覆蓋（選單的「下載」「版本紀錄…」） */
  published?: { version: number; can_download: boolean; can_overwrite: boolean };
  /** 資料源：最新的版本，與登入者能不能下載（選單的「下載」） */
  source?: { version: number; can_download: boolean };
}

const KIND_LABELS: Record<Target["kind"], string> = {
  project: "Project",
  report: "報表",
  datasource: "資料源",
  tableau: "報表",
};

/** 做完（或做到一半失敗）的一個修改：清單與頁面據此重新讀取。 */
export interface Change {
  action: Action | "new-project" | "publish-datasource" | "restore";
  targets: Target[];
  /** 全部做完；失敗時前面幾個可能已經改了 */
  ok: boolean;
}

/** Project 能做的事：多了在裡面新增 Project。 */
type ProjectCan = Can & { create: boolean };
/** 登入者能管理的 Project（parent、path：排刪除的順序、寫對話框的標題）與能不能新增最上層的 Project。 */
interface Projects {
  top: boolean;
  projects: Record<string, { can: ProjectCan; parent: string | null; path: string }>;
}
const NO_PROJECTS: Projects = { top: false, projects: {} };
type Person = { name: string; domain: string | null; full_name: string | null };

/** 做一個管理動作要用的 Project 資料（只有能做的那幾件事用得到的欄位）。 */
interface ManageProject extends Partial<ProjectPermissions> {
  can: ProjectCan;
  parent?: string | null;
  owner?: string | null;
  /** 可以移進去的 Project（登入者負責的、不在它自己裡面的）；top：可以移到最上層（站台管理員） */
  targets?: { id: string; path: string }[];
  top?: boolean;
  /** 可以當擁有者的使用者（站台角色能發布） */
  owners?: Person[];
}

/** 做一個管理動作要用的報表資料（只有能做的那幾件事用得到的欄位）。 */
interface Manage {
  can: Can;
  name?: string;
  project?: string;
  project_path?: string;
  owner?: string;
  locked?: boolean;
  rules?: Rule[];
  /** 可以移去的 Project（能發布到那裡的） */
  projects?: { id: string; path: string }[];
  users?: Person[];
  groups?: { name: string }[];
  capabilities?: Record<string, string>;
  /** 資料源：可以當擁有者的使用者（站台角色能發布） */
  owners?: Person[];
}

const body = (value: unknown) => ({ body: JSON.stringify(value) });
const path = (report: string) => encodeURIComponent(report);
const manageApi = {
  all: () => request<Record<string, Can>>("/api/manage/reports"),
  get: (report: string) => request<Manage>(`/api/reports/${path(report)}/manage`),
  projects: () => request<Projects>("/api/manage/projects"),
  project: (project: string) => request<ManageProject>(`/api/projects/${path(project)}/manage`),
  datasources: () => request<Record<string, Can>>("/api/manage/datasources"),
  datasource: (id: string) => request<Manage>(`/api/datasources/${path(id)}/manage`),
  update: (report: string, patch: Record<string, unknown>) =>
    request<unknown>(`/api/admin/reports/${path(report)}`, { method: "PATCH", ...body(patch) }),
  remove: (report: string) => request<void>(`/api/admin/reports/${path(report)}`, { method: "DELETE" }),
  effective: (report: string, user: { name: string; domain: string | null }) =>
    request<Effective>(
      `/api/admin/effective?${new URLSearchParams({
        report,
        user: user.name,
        ...(user.domain ? { domain: user.domain } : {}),
      })}`,
    ),
};

/** 選單裡的順序（與 Tableau 的動作選單相同）；刪除在分隔線下面。 */
const ACTIONS: [Action, string][] = [
  ["rename", "重新命名…"],
  ["move", "移動…"],
  ["permissions", "權限…"],
  ["owner", "變更擁有者…"],
  ["extract", "重新整理萃取…"],
  ["delete", "刪除…"],
];
/** 一次只能對一個項目做的動作，與選了多個時的說明。 */
const ONE_AT_A_TIME: Partial<Record<Action, string>> = {
  permissions: "權限一次只能設定一個項目",
  extract: "萃取更新一次只能排一個項目",
};
const PERMISSIONS_ONLY: Can = { rename: false, move: false, permissions: true, owner: false, delete: false };

type Dialog =
  | { kind: "action"; action: Action; targets: Target[] }
  | { kind: "new-project"; parent: string | null }
  | { kind: "publish-datasource" }
  | { kind: "versions"; report: Target };

export interface ContentManage {
  /** 站台的資料（站台管理員才有）：還沒發布的 Tableau workbook 與它們的權限 */
  site: Site | null;
  /** 登入者對這一項能做的管理動作；什麼都不能做時為 null */
  can: (target: Target) => Can | null;
  /** 一列（或頁面標題旁邊）的「…」選單；沒有能做的事時是空的 */
  rowItems: (target: Target) => MenuItem[];
  /** 選取多個之後的「動作」選單：選取的項目中有不能做的，那個動作就不能選 */
  bulkItems: (targets: Target[]) => MenuItem[];
  /** 「新增」選單（parent：目前所在的 Project，最上層時為 null） */
  newItems: (parent: string | null) => MenuItem[];
  /** 成功與失敗的訊息 */
  messages: React.ReactNode;
  dialogs: React.ReactNode;
  /** 換頁時清掉上一頁的訊息 */
  clear: () => void;
}

export function useContentManage({
  me,
  datasources = false,
  onChanged,
}: {
  me: Me;
  /** 伺服器有資料源庫：「新增」選單有「發布資料源…」 */
  datasources?: boolean;
  onChanged: (change: Change) => void;
}): ContentManage {
  const signedIn = !!me.user;
  const admin = !!me.user?.admin;
  const [site, setSite] = useState<Site | null>(null);
  const [reports, setReports] = useState<Record<string, Can>>({});
  const [projects, setProjects] = useState<Projects>(NO_PROJECTS);
  const [sources, setSources] = useState<Record<string, Can>>({});
  const [publishable, setPublishable] = useState<{ id: string; path: string }[]>([]);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => {
    if (!signedIn) return;
    // 沒有站台資料的伺服器（沒有權限檔、桌面版）沒有這些 API：什麼都不能管理
    manageApi
      .all()
      .then(setReports)
      .catch(() => setReports({}));
    manageApi
      .projects()
      .then(setProjects)
      .catch(() => setProjects(NO_PROJECTS));
    if (datasources)
      manageApi
        .datasources()
        .then(setSources)
        .catch(() => setSources({}));
    if (admin)
      adminApi
        .site()
        .then(setSite)
        .catch(() => setSite(null));
  }, [signedIn, admin, datasources]);
  useEffect(reload, [reload]);
  useEffect(() => {
    if (!signedIn || !datasources) return;
    request<{ id: string; path: string; can_publish: boolean }[]>("/api/projects")
      .then((found) => setPublishable(found.filter((p) => p.can_publish)))
      .catch(() => setPublishable([]));
  }, [signedIn, datasources]);

  /** 執行一個修改：不論成功或失敗都重新讀取（一次改多個時前面幾個可能已經改了），失敗的原因留在畫面上。 */
  const run = async (
    work: () => Promise<unknown>,
    /** 完成的訊息；是函式時由 work 的結果決定 */
    done: string | (() => string),
    change: Omit<Change, "ok">,
  ): Promise<boolean> => {
    setError(null);
    setNotice(null);
    let ok = true;
    try {
      await work();
      setNotice(typeof done === "string" ? done : done());
    } catch (e) {
      setError((e as Error).message);
      ok = false;
    }
    reload();
    onChanged({ ...change, ok });
    return ok;
  };
  // 失敗的原因浮在對話框上面（.manage-alert）：關掉對話框時一起收掉
  const close = () => {
    setDialog(null);
    setError(null);
  };
  const clear = useCallback(() => {
    setNotice(null);
    setError(null);
  }, []);

  const can = (target: Target): Can | null => {
    if (target.kind === "report") return reports[target.id] ?? null;
    if (target.kind === "project") return projects.projects[target.id]?.can ?? null;
    if (target.kind === "datasource") return sources[target.id] ?? null;
    return site?.workbooks.some((w) => w.id === target.id) ? PERMISSIONS_ONLY : null;
  };
  const open = (action: Action, targets: Target[]) => () => {
    clear();
    setDialog({ kind: "action", action, targets });
  };
  const rowItems = (target: Target): MenuItem[] => {
    const items: MenuItem[] = [];
    const published = target.published;
    if (published?.can_download)
      items.push({ label: "下載", onSelect: () => download(packageUrl(target.id, published.version)) });
    if (published?.can_overwrite)
      items.push({ label: "版本紀錄…", onSelect: () => setDialog({ kind: "versions", report: target }) });
    const source = target.source;
    if (source?.can_download)
      items.push({ label: "下載", onSelect: () => download(datasourceApi.downloadUrl(target.id, source.version)) });
    const allowed = can(target);
    const extras = items.length;
    ACTIONS.filter(([action]) => allowed?.[action]).forEach(([action, label], index) =>
      items.push({
        label,
        danger: action === "delete",
        divided: index === 0 && extras > 0,
        onSelect: open(action, [target]),
      }),
    );
    return items;
  };
  const bulkItems = (targets: Target[]): MenuItem[] =>
    // Tableau 選取多個時的「動作」沒有重新命名；權限與萃取更新一次只能設定一個。「重新整理萃取…」只有選的都是
    // 報表或資料源時才列出來（Project 沒有萃取）
    ACTIONS.filter(
      ([action]) =>
        action !== "rename" &&
        (action !== "extract" || targets.every((target) => target.kind === "report" || target.kind === "datasource")),
    ).map(([action, label]) => {
      const one = targets.length !== 1 ? ONE_AT_A_TIME[action] : undefined;
      const allowed = targets.every((target) => can(target)?.[action]);
      return {
        label,
        danger: action === "delete",
        disabled: !!one || !allowed,
        title: one ?? (allowed ? undefined : "選取的項目中有你不能做這個動作的"),
        onSelect: open(action, targets),
      };
    });
  // 最上層的 Project 只有站台管理員能新增；Project 裡面的，它的負責人也可以
  const creatable = (parent: string | null) => (parent ? !!projects.projects[parent]?.can.create : projects.top);
  const newItems = (parent: string | null): MenuItem[] => [
    ...(creatable(parent) ? [{ label: "Project…", onSelect: () => setDialog({ kind: "new-project", parent }) }] : []),
    ...(datasources && publishable.length > 0
      ? [{ label: "發布資料源…", onSelect: () => setDialog({ kind: "publish-datasource" }) }]
      : []),
  ];

  const messages = (notice || error) && (
    <div className="manage-messages">
      {notice && (
        <p className="success" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="error manage-alert" role="alert">
          {error}
        </p>
      )}
    </div>
  );
  let shown: React.ReactNode = null;
  if (dialog?.kind === "action") {
    const { action, targets } = dialog;
    const target = targets[0];
    if (action !== "extract")
      shown = (
        <ActionDialog
          action={action}
          targets={targets}
          site={site}
          parents={(id) => projects.projects[id]?.parent}
          admin={admin}
          username={me.user?.username ?? ""}
          run={(work, done) => run(work, done, { action, targets })}
          onClose={close}
        />
      );
    else if (target)
      shown = (
        <ScheduleExtractDialog
          content={{ kind: target.kind === "datasource" ? "datasource" : "report", id: target.id }}
          name={target.name}
          onClose={close}
          onSubmit={(work) => {
            let done = "";
            return run(
              async () => {
                done = await work();
              },
              () => done,
              { action, targets },
            );
          }}
        />
      );
  } else if (dialog?.kind === "new-project") {
    const parent = dialog.parent ? projects.projects[dialog.parent] : undefined;
    shown = (
      <PromptDialog
        title={parent ? `在「${parent.path}」中新增 Project` : "新增 Project"}
        label="名稱"
        onClose={close}
        onSubmit={(name) =>
          run(() => adminApi.createProject({ name, parent: dialog.parent }), `已新增 Project「${name}」`, {
            action: "new-project",
            targets: [],
          })
        }
      />
    );
  } else if (dialog?.kind === "publish-datasource") {
    shown = (
      <PublishDatasourceDialog
        projects={publishable}
        onClose={close}
        onDone={(item) => {
          close();
          void run(() => Promise.resolve(), `已發布資料源「${item.name}」第 ${item.version} 版`, {
            action: "publish-datasource",
            targets: [],
          });
        }}
      />
    );
  } else if (dialog?.kind === "versions") {
    const target = dialog.report;
    shown = (
      <Versions
        report={target.id}
        onClose={close}
        onRestored={() => {
          close();
          void run(() => Promise.resolve(), "已回復：發布了一個內容相同的新版本", {
            action: "restore",
            targets: [target],
          });
        }}
      />
    );
  }
  return { site, can, rowItems, bulkItems, newItems, messages: messages || null, dialogs: shown, clear };
}

/** 報表的版本（Tableau 的 Revision History）：每一版、下載、回復與兩版的比較。 */
function Versions({ report, onClose, onRestored }: { report: string; onClose: () => void; onRestored: () => void }) {
  const [detail, setDetail] = useState<ReportDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api
      .report(report)
      .then(setDetail)
      .catch((e: Error) => setError(e.message));
  }, [report]);
  if (detail) return <VersionsDialog detail={detail} onClose={onClose} onRestored={onRestored} />;
  return (
    <Modal title="版本紀錄" onClose={onClose}>
      {error ? <p className="error">{error}</p> : <p>載入中…</p>}
    </Modal>
  );
}

/** 移到最上層（沒有上層 Project）：下拉選單裡的值不能是空的。 */
const TOP = "#top";

/** 一個動作的對話框：對一個或多個項目（Project、報表與資料源可以一起選）。 */
function ActionDialog({
  action,
  targets,
  site,
  parents,
  admin,
  username,
  run,
  onClose,
}: {
  action: CommonAction;
  targets: Target[];
  /** 站台的資料（站台管理員才有）：還沒發布的 Tableau workbook 的權限 */
  site: Site | null;
  /** 登入者能管理的 Project 的上層（排刪除的順序） */
  parents: (id: string) => string | null | undefined;
  admin: boolean;
  username: string;
  run: (work: () => Promise<unknown>, done: string) => Promise<boolean>;
  onClose: () => void;
}) {
  const reports = targets.filter((t) => t.kind === "report");
  const projects = targets.filter((t) => t.kind === "project");
  const sources = targets.filter((t) => t.kind === "datasource");
  // 報表與資料源：移動、換擁有者、設權限的規則相同（可以移去的是 Project，動作一樣是改它的 project、owner、rules）
  const contents = targets.filter((t) => t.kind === "report" || t.kind === "datasource");
  // 移動、換擁有者、設權限要用的資料（可以移去的 Project、可以選的使用者與群組、權限規則）：開啟時才讀
  const needed = action === "move" || action === "owner" || action === "permissions";
  const reportIds = (needed ? reports : []).map((t) => t.id).join("\n");
  const projectIds = (needed ? projects : []).map((t) => t.id).join("\n");
  const sourceIds = (needed ? sources : []).map((t) => t.id).join("\n");
  const [loaded, setLoaded] = useState<{
    reports: Record<string, Manage>;
    projects: Record<string, ManageProject>;
    sources: Record<string, Manage>;
  } | null>(reportIds || projectIds || sourceIds ? null : { reports: {}, projects: {}, sources: {} });
  const [failure, setFailure] = useState<string | null>(null);
  useEffect(() => {
    if (!reportIds && !projectIds && !sourceIds) return;
    const ids = (joined: string) => (joined ? joined.split("\n") : []);
    const wanted = { reports: ids(reportIds), projects: ids(projectIds), sources: ids(sourceIds) };
    Promise.all([
      Promise.all(wanted.reports.map((id) => manageApi.get(id))),
      Promise.all(wanted.projects.map((id) => manageApi.project(id))),
      Promise.all(wanted.sources.map((id) => manageApi.datasource(id))),
    ])
      .then(([foundReports, foundProjects, foundSources]) =>
        setLoaded({
          reports: Object.fromEntries(wanted.reports.map((id, index) => [id, foundReports[index]])),
          projects: Object.fromEntries(wanted.projects.map((id, index) => [id, foundProjects[index]])),
          sources: Object.fromEntries(wanted.sources.map((id, index) => [id, foundSources[index]])),
        }),
      )
      .catch((e: Error) => setFailure(e.message));
  }, [reportIds, projectIds, sourceIds]);
  const single = targets.length === 1 ? targets[0] : null;
  const count = `選取的 ${targets.length} 個項目`;
  if (!loaded)
    return (
      <Modal title={single ? `「${single.name}」` : count} onClose={onClose}>
        {failure ? <p className="error">{failure}</p> : <p>載入中…</p>}
      </Modal>
    );
  /** 報表或資料源做動作要用的資料 */
  const info = (target: Target | undefined): Manage | undefined =>
    target && (target.kind === "datasource" ? loaded.sources[target.id] : loaded.reports[target.id]);
  const project = (id: string): ManageProject | undefined => loaded.projects[id];
  const update = (target: Target, patch: Record<string, unknown>) =>
    target.kind === "project"
      ? adminApi.updateProject(target.id, patch)
      : target.kind === "datasource"
        ? datasourceApi.update(target.id, patch)
        : manageApi.update(target.id, patch);
  const remove = (target: Target) =>
    target.kind === "project"
      ? adminApi.deleteProject(target.id)
      : target.kind === "datasource"
        ? datasourceApi.remove(target.id)
        : manageApi.remove(target.id);
  /** 對每一個項目依序做；其中一個失敗就停下來，錯誤訊息帶上是哪一個。 */
  const each =
    (work: (target: Target) => Promise<unknown>, order = targets) =>
    () =>
      forEach(order, (target) => target.name, work);

  if (action === "rename" && single)
    return (
      <PromptDialog
        title="重新命名"
        label={single.kind === "project" ? "Project 的名稱" : `${KIND_LABELS[single.kind]}的名稱`}
        initial={single.name}
        onClose={onClose}
        onSubmit={(name) => run(() => update(single, { name }), "已重新命名")}
      />
    );

  if (action === "move") {
    // 可以移去的 Project：每一份報表、每一個資料源都能移去的（能發布到那裡），而且不在要移動的 Project 裡面
    let options: { value: string; label: string }[] | null = null;
    for (const content of contents) {
      const allowed = info(content)?.projects ?? [];
      options =
        options === null
          ? allowed.map((p) => ({ value: p.id, label: p.path }))
          : options.filter((o) => allowed.some((p) => p.id === o.value));
    }
    // Project：每一個都能移進去的（不在它自己裡面；不是站台管理員時只有自己負責的，也不能移到最上層）
    for (const target of projects) {
      const found = project(target.id);
      const allowed = [
        ...(found?.top ? [{ value: TOP, label: "（最上層）" }] : []),
        ...(found?.targets ?? [])
          .map((p) => ({ value: p.id, label: p.path }))
          .sort((a, b) => a.label.localeCompare(b.label, "zh-Hant")),
      ];
      options = options === null ? allowed : options.filter((o) => allowed.some((p) => p.value === o.value));
    }
    const moving = single?.kind === "project" ? project(single.id) : undefined;
    const hint =
      single && single.kind !== "project"
        ? `目前在「${info(single)?.project_path ?? ""}」。只列出你可以移去的 Project。`
        : contents.length > 0
          ? "只列出選取的每一個項目都可以移去的 Project。"
          : `Project 連同裡面的內容與下層的 Project 一起移動。${admin ? "" : "只列出你負責的 Project。"}`;
    return (
      <ChoiceDialog
        title={`移動${single ? `「${single.name}」` : count}`}
        label={contents.length > 0 ? "移到 Project" : "上層 Project"}
        hint={hint}
        options={options ?? []}
        initial={moving ? (moving.parent ?? TOP) : undefined}
        confirm="移動"
        onClose={onClose}
        onSubmit={(value) =>
          run(
            each((target) =>
              target.kind === "project"
                ? adminApi.updateProject(target.id, { parent: value === TOP ? null : value, move: true })
                : update(target, { project: value }),
            ),
            "已移動",
          )
        }
      />
    );
  }

  if (action === "owner") {
    // Project 與資料源的擁有者要能發布（Tableau：Explorer (can publish)、Creator 或管理員）：選了它們時只列這些人
    const users =
      (projects.length > 0
        ? project(projects[0].id)?.owners
        : sources.length > 0
          ? info(sources[0])?.owners
          : info(reports[0])?.users) ?? [];
    const current = single ? ((single.kind === "project" ? project(single.id)?.owner : info(single)?.owner) ?? "") : "";
    const mine = !!single && current.toLowerCase() === username.toLowerCase();
    // 中英文之間留空格：「擁有 Project 的」「擁有資料源的」「擁有 Project 與資料源的」
    const limited =
      projects.length > 0 ? (sources.length > 0 ? " Project 與資料源" : " Project ") : sources.length > 0 ? "資料源" : "";
    const hints = [
      limited ? `只列出可以擁有${limited}的使用者（站台角色能發布）。` : "",
      mine && single?.kind === "report"
        ? "交給別人之後，你不再是這份報表的擁有者：除非另外有權限，之後就不能在這裡管理它。"
        : "",
      mine && single?.kind === "datasource" && !admin
        ? "交給別人之後，你不再是這個資料源的擁有者：除非另外有權限，之後就不能在這裡管理它。"
        : "",
      mine && single?.kind === "project" && !admin
        ? "交給別人之後，你不再是這個 Project 的擁有者：除非你也是它或上層的負責人，之後就不能在這裡管理它。"
        : "",
    ].filter(Boolean);
    return (
      <ChoiceDialog
        title={single ? `變更「${single.name}」的擁有者` : `變更${count}的擁有者`}
        label="新的擁有者"
        hint={hints.join("") || undefined}
        options={users
          .filter((u) => !single || u.name.toLowerCase() !== current.toLowerCase())
          .map((u) => ({ value: u.name, label: u.full_name ? `${u.full_name}（${u.name}）` : u.name }))}
        confirm="變更"
        onClose={onClose}
        onSubmit={(owner) => run(each((target) => update(target, { owner })), "已變更擁有者")}
      />
    );
  }

  if (action === "permissions" && single) {
    const found = single.kind === "project" ? project(single.id) : undefined;
    if (found?.rules && found.project_capabilities)
      return (
        <ProjectPermissionsDialog
          project={found as ProjectPermissions}
          onClose={onClose}
          run={(work, done) => run(work, done ?? "已更新權限")}
        />
      );
    const workbook = site?.workbooks.find((w) => w.id === single.id);
    if (single.kind === "tableau" && site && workbook)
      return (
        <WorkbookPermissionsDialog
          site={site}
          workbook={workbook}
          onClose={onClose}
          run={(work, done) => run(work, done ?? "已更新權限")}
        />
      );
    const report = info(single);
    if (single.kind === "report" && report?.rules && report.capabilities)
      return (
        <PermissionsDialog
          title={`「${single.name}」的權限`}
          site={{ users: report.users ?? [], groups: report.groups ?? [] }}
          capabilities={report.capabilities}
          rules={report.rules}
          locked={report.locked ?? false}
          onClose={onClose}
          onSave={(rules) => run(() => manageApi.update(single.id, { rules }), "已更新權限")}
          effective={(user) => manageApi.effective(single.id, user)}
        />
      );
    // 資料源：能開這個對話框的人就能改（Project 鎖定權限時只有 Project 的負責人與站台管理員有這個動作）
    if (single.kind === "datasource" && report?.rules && report.capabilities)
      return (
        <PermissionsDialog
          title={`資料源「${single.name}」的權限`}
          site={{ users: report.users ?? [], groups: report.groups ?? [] }}
          capabilities={report.capabilities}
          rules={report.rules}
          locked={false}
          onClose={onClose}
          onSave={(rules) => run(() => datasourceApi.update(single.id, { rules }), "已更新權限")}
        />
      );
  }

  if (action === "delete") {
    // 先刪報表與資料源、再刪 Project（下層的先刪）：同時選了 Project 與它裡面的內容時才刪得掉
    const depth = (id: string): number => {
      const parent = parents(id);
      return parent ? depth(parent) + 1 : 0;
    };
    const ordered = [...contents, ...[...projects].sort((a, b) => depth(b.id) - depth(a.id))];
    const parts = [
      reports.length > 0 ? "報表與它的每一版會移到報表庫的垃圾桶，需要時可以請站台管理員救回" : "",
      sources.length > 0 ? "資料源刪除之後，用到它的報表改用報表裡的資料" : "",
      projects.length > 0 ? "Project 裡要先沒有其他的內容與下層的 Project" : "",
    ].filter(Boolean);
    const message = !single
      ? `刪除${count}？${parts.join("；")}。`
      : single.kind === "project"
        ? `刪除「${single.name}」？Project 裡要先沒有報表、資料源與下層的 Project。`
        : single.kind === "datasource"
          ? `刪除資料源「${single.name}」與它的每一版？用到它的報表改用報表裡的資料。`
          : `刪除「${single.name}」與它的每一版？報表會移到報表庫的垃圾桶，需要時可以請站台管理員救回。`;
    return (
      <ConfirmDialog
        title={!single ? "刪除" : `刪除${single.kind === "project" ? " " : ""}${KIND_LABELS[single.kind]}`}
        message={message}
        onClose={onClose}
        onConfirm={() => run(each(remove, ordered), "已刪除")}
      />
    );
  }
  return null;
}
