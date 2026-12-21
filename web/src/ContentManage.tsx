import { useCallback, useEffect, useState } from "react";
import {
  adminApi,
  type Effective,
  PermissionsDialog,
  ProjectPermissionsDialog,
  type Rule,
  type Site,
  WorkbookPermissionsDialog,
} from "./Admin";
import { forEach, type MenuItem } from "./adminList";
import { api, packageUrl, request } from "./api";
import { PublishDatasourceDialog } from "./Datasources";
import { ChoiceDialog, ConfirmDialog, PromptDialog } from "./dialogs";
import { download } from "./nav";
import { Modal, VersionsDialog } from "./Server";
import type { Me, ReportDetail } from "./types";

/**
 * 內容的管理（Tableau Server 內容清單每一列的「…」選單、選取多個之後的「動作」選單與「新增」）：探索的清單、
 * Project 的頁面與報表頁共用。能做哪些由伺服器決定——
 *
 * - 報表：擁有者、Project 的負責人、有對應能力的人與站台管理員（GET /api/manage/reports）；做動作要用的清單
 *   （可以移去的 Project、站台的使用者與群組、權限規則）在開啟動作時才讀（GET /api/reports/<報表>/manage）
 * - Project 與還沒發布的 Tableau workbook：站台管理員（GET /api/admin/site）
 *
 * 什麼都不能做的人看不到這些選單。
 */

export type Action = "rename" | "move" | "permissions" | "owner" | "delete";
export type Can = Record<Action, boolean>;

/** 可以管理的內容：Project、報表庫的報表、Tableau 匯入但還沒發布的 workbook（只有權限）。 */
export interface Target {
  kind: "project" | "report" | "tableau";
  id: string;
  name: string;
  /** 報表庫的報表：最新的版本，與登入者能不能下載、覆蓋（選單的「下載」「版本紀錄…」） */
  published?: { version: number; can_download: boolean; can_overwrite: boolean };
}

/** 做完（或做到一半失敗）的一個修改：清單與頁面據此重新讀取。 */
export interface Change {
  action: Action | "new-project" | "publish-datasource" | "restore";
  targets: Target[];
  /** 全部做完；失敗時前面幾個可能已經改了 */
  ok: boolean;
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
  users?: { name: string; domain: string | null; full_name: string | null }[];
  groups?: { name: string }[];
  capabilities?: Record<string, string>;
}

const body = (value: unknown) => ({ body: JSON.stringify(value) });
const path = (report: string) => encodeURIComponent(report);
const manageApi = {
  all: () => request<Record<string, Can>>("/api/manage/reports"),
  get: (report: string) => request<Manage>(`/api/reports/${path(report)}/manage`),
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
  ["delete", "刪除…"],
];
const EVERYTHING: Can = { rename: true, move: true, permissions: true, owner: true, delete: true };
const PERMISSIONS_ONLY: Can = { rename: false, move: false, permissions: true, owner: false, delete: false };

type Dialog =
  | { kind: "action"; action: Action; targets: Target[] }
  | { kind: "new-project"; parent: string | null }
  | { kind: "publish-datasource" }
  | { kind: "versions"; report: Target };

export interface ContentManage {
  /** 站台的資料（站台管理員才有）：Project 的權限與擁有者、還沒發布的 Tableau workbook */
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
    if (admin)
      adminApi
        .site()
        .then(setSite)
        .catch(() => setSite(null));
  }, [signedIn, admin]);
  useEffect(reload, [reload]);
  useEffect(() => {
    if (!signedIn || !datasources) return;
    request<{ id: string; path: string; can_publish: boolean }[]>("/api/projects")
      .then((found) => setPublishable(found.filter((p) => p.can_publish)))
      .catch(() => setPublishable([]));
  }, [signedIn, datasources]);

  /** 執行一個修改：不論成功或失敗都重新讀取（一次改多個時前面幾個可能已經改了），失敗的原因留在畫面上。 */
  const run = async (work: () => Promise<unknown>, done: string, change: Omit<Change, "ok">): Promise<boolean> => {
    setError(null);
    setNotice(null);
    let ok = true;
    try {
      await work();
      setNotice(done);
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
    if (!site) return null;
    if (target.kind === "project") return site.projects.some((p) => p.id === target.id) ? EVERYTHING : null;
    return site.workbooks.some((w) => w.id === target.id) ? PERMISSIONS_ONLY : null;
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
    // Tableau 選取多個時的「動作」沒有重新命名；權限一次只能設定一個
    ACTIONS.filter(([action]) => action !== "rename").map(([action, label]) => {
      const one = action === "permissions" && targets.length !== 1;
      const allowed = targets.every((target) => can(target)?.[action]);
      return {
        label,
        danger: action === "delete",
        disabled: one || !allowed,
        title: one
          ? "權限一次只能設定一個項目"
          : allowed
            ? undefined
            : "選取的項目中有你不能做這個動作的",
        onSelect: open(action, targets),
      };
    });
  const newItems = (parent: string | null): MenuItem[] => [
    ...(site ? [{ label: "Project…", onSelect: () => setDialog({ kind: "new-project", parent }) }] : []),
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
    shown = (
      <ActionDialog
        action={action}
        targets={targets}
        site={site}
        username={me.user?.username ?? ""}
        run={(work, done) => run(work, done, { action, targets })}
        onClose={close}
      />
    );
  } else if (dialog?.kind === "new-project") {
    const parent = site?.projects.find((p) => p.id === dialog.parent);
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

/** 這幾個 Project 與它們底下的每一層（Project 不能移到自己裡面）。 */
function within(projects: Site["projects"], roots: string[]): Set<string> {
  const ids = new Set(roots);
  let grew = true;
  while (grew) {
    grew = false;
    for (const p of projects) {
      if (p.parent && ids.has(p.parent) && !ids.has(p.id)) {
        ids.add(p.id);
        grew = true;
      }
    }
  }
  return ids;
}

/** 一個動作的對話框：對一個或多個項目（Project 與報表可以一起選）。 */
function ActionDialog({
  action,
  targets,
  site,
  username,
  run,
  onClose,
}: {
  action: Action;
  targets: Target[];
  site: Site | null;
  username: string;
  run: (work: () => Promise<unknown>, done: string) => Promise<boolean>;
  onClose: () => void;
}) {
  const reports = targets.filter((t) => t.kind === "report");
  const projects = targets.filter((t) => t.kind === "project");
  // 報表：移動、換擁有者、設權限要用的資料（可以移去的 Project、站台的使用者與群組、權限規則）
  const needed = action === "move" || action === "owner" || action === "permissions" ? reports : [];
  const ids = needed.map((t) => t.id).join("\n");
  const [info, setInfo] = useState<Record<string, Manage> | null>(ids ? null : {});
  const [failure, setFailure] = useState<string | null>(null);
  useEffect(() => {
    if (!ids) return;
    const list = ids.split("\n");
    Promise.all(list.map((id) => manageApi.get(id)))
      .then((found) => setInfo(Object.fromEntries(list.map((id, index) => [id, found[index]]))))
      .catch((e: Error) => setFailure(e.message));
  }, [ids]);
  const single = targets.length === 1 ? targets[0] : null;
  const count = `選取的 ${targets.length} 個項目`;
  if (!info)
    return (
      <Modal title={single ? `「${single.name}」` : count} onClose={onClose}>
        {failure ? <p className="error">{failure}</p> : <p>載入中…</p>}
      </Modal>
    );
  const project = (id: string) => site?.projects.find((p) => p.id === id);
  const update = (target: Target, patch: Record<string, unknown>) =>
    target.kind === "project" ? adminApi.updateProject(target.id, patch) : manageApi.update(target.id, patch);
  /** 對每一個項目依序做；其中一個失敗就停下來，錯誤訊息帶上是哪一個。 */
  const each =
    (work: (target: Target) => Promise<unknown>, order = targets) =>
    () =>
      forEach(order, (target) => target.name, work);

  if (action === "rename" && single)
    return (
      <PromptDialog
        title="重新命名"
        label={single.kind === "project" ? "Project 的名稱" : "報表的名稱"}
        initial={single.name}
        onClose={onClose}
        onSubmit={(name) => run(() => update(single, { name }), "已重新命名")}
      />
    );

  if (action === "move") {
    // 可以移去的 Project：每一份報表都能移去的（能發布到那裡），而且不在要移動的 Project 裡面
    let options: { value: string; label: string }[] | null = null;
    for (const report of reports) {
      const allowed = info[report.id]?.projects ?? [];
      options =
        options === null
          ? allowed.map((p) => ({ value: p.id, label: p.path }))
          : options.filter((o) => allowed.some((p) => p.id === o.value));
    }
    if (projects.length > 0 && site) {
      const inside = within(
        site.projects,
        projects.map((p) => p.id),
      );
      const outside = site.projects
        .filter((p) => !inside.has(p.id))
        .map((p) => ({ value: p.id, label: p.path }))
        .sort((a, b) => a.label.localeCompare(b.label, "zh-Hant"));
      options =
        options === null
          ? [{ value: TOP, label: "（最上層）" }, ...outside]
          : options.filter((o) => outside.some((p) => p.value === o.value));
    }
    const moving = single?.kind === "project" ? project(single.id) : undefined;
    const hint =
      single?.kind === "report"
        ? `目前在「${info[single.id]?.project_path ?? ""}」。只列出你可以發布的 Project。`
        : reports.length > 0
          ? "只列出選取的每一份報表都可以移去的 Project。"
          : "Project 連同裡面的報表與下層的 Project 一起移動。";
    return (
      <ChoiceDialog
        title={`移動${single ? `「${single.name}」` : count}`}
        label={reports.length > 0 ? "移到 Project" : "上層 Project"}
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
                : manageApi.update(target.id, { project: value }),
            ),
            "已移動",
          )
        }
      />
    );
  }

  if (action === "owner") {
    const users = site?.users ?? (reports.length > 0 ? info[reports[0].id]?.users : undefined) ?? [];
    const current = single
      ? ((single.kind === "project" ? project(single.id)?.owner : info[single.id]?.owner) ?? "")
      : "";
    const mine = single?.kind === "report" && current.toLowerCase() === username.toLowerCase();
    return (
      <ChoiceDialog
        title={single ? `變更「${single.name}」的擁有者` : `變更${count}的擁有者`}
        label="新的擁有者"
        hint={
          mine
            ? "交給別人之後，你不再是這份報表的擁有者：除非另外有權限，之後就不能在這裡管理它。"
            : undefined
        }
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
    const found = project(single.id);
    if (single.kind === "project" && site && found)
      return (
        <ProjectPermissionsDialog
          site={site}
          project={found}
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
    const report = info[single.id];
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
  }

  if (action === "delete") {
    // 先刪報表、再刪 Project（下層的先刪）：同時選了 Project 與它裡面的內容時才刪得掉
    const depth = (id: string): number => {
      const parent = project(id)?.parent;
      return parent ? depth(parent) + 1 : 0;
    };
    const ordered = [...reports, ...[...projects].sort((a, b) => depth(b.id) - depth(a.id))];
    const message = !single
      ? `刪除${count}？報表與它的每一版會移到報表庫的垃圾桶，需要時可以請站台管理員救回；Project 裡要先沒有其他的報表與下層的 Project。`
      : single.kind === "project"
        ? `刪除「${single.name}」？Project 裡要先沒有報表與下層的 Project。`
        : `刪除「${single.name}」與它的每一版？報表會移到報表庫的垃圾桶，需要時可以請站台管理員救回。`;
    return (
      <ConfirmDialog
        title={!single ? "刪除" : single.kind === "project" ? "刪除 Project" : "刪除報表"}
        message={message}
        onClose={onClose}
        onConfirm={() =>
          run(
            each(
              (target) => (target.kind === "project" ? adminApi.deleteProject(target.id) : manageApi.remove(target.id)),
              ordered,
            ),
            "已刪除",
          )
        }
      />
    );
  }
  return null;
}
