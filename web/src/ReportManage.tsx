import { useCallback, useEffect, useState } from "react";
import { type Effective, PermissionsDialog, type Rule } from "./Admin";
import { request } from "./api";
import { ConfirmDialog, PromptDialog } from "./dialogs";
import { type ExtractTaskItem, type ScheduleItem, type SchedulerStatus, scheduleApi, when } from "./schedules";
import { Modal } from "./Server";

/**
 * 報表頁的「管理」（Tableau 內容的動作選單）：報表的擁有者、Project 的負責人與站台管理員在這裡改名、移動、
 * 換擁有者、設權限、刪除，以及替這份報表排萃取更新。能做哪些由伺服器決定（GET /api/reports/<報表>/manage）；
 * 什麼都不能做的人看不到這一區。
 */
interface Manage {
  can: { rename: boolean; move: boolean; owner: boolean; permissions: boolean; delete: boolean };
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

interface Extracts {
  timezone: string | null;
  scheduler: SchedulerStatus;
  /** 報表有沒有萃取型的資料源 */
  extract: boolean;
  /** 可以選的排程（站台管理員建立的、萃取更新用的） */
  schedules: ScheduleItem[];
  tasks: ExtractTaskItem[];
}

const body = (value: unknown) => ({ body: JSON.stringify(value) });
const path = (report: string) => encodeURIComponent(report);
const manageApi = {
  get: (report: string) => request<Manage>(`/api/reports/${path(report)}/manage`),
  update: (report: string, patch: Record<string, unknown>) =>
    request<unknown>(`/api/admin/reports/${path(report)}`, { method: "PATCH", ...body(patch) }),
  remove: (report: string) => request<void>(`/api/admin/reports/${path(report)}`, { method: "DELETE" }),
  extracts: (report: string) => request<Extracts>(`/api/reports/${path(report)}/extract-tasks`),
  effective: (report: string, user: { name: string; domain: string | null }) =>
    request<Effective>(
      `/api/admin/effective?${new URLSearchParams({
        report,
        user: user.name,
        ...(user.domain ? { domain: user.domain } : {}),
      })}`,
    ),
};

type Dialog = "rename" | "move" | "owner" | "permissions" | "delete" | "task" | { removeTask: ExtractTaskItem };

export function ReportManage({
  report,
  onChanged,
  onDeleted,
}: {
  report: string;
  /** 改名、移動、換擁有者之後：報表頁重新讀取 */
  onChanged: () => void;
  onDeleted: () => void;
}) {
  const [info, setInfo] = useState<Manage | null>(null);
  const [extracts, setExtracts] = useState<Extracts | null>(null);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => {
    manageApi
      .get(report)
      .then(setInfo)
      .catch(() => setInfo(null));
    // 沒有排程功能的伺服器、不是擁有者：沒有這一區
    manageApi
      .extracts(report)
      .then(setExtracts)
      .catch(() => setExtracts(null));
  }, [report]);
  useEffect(reload, [reload]);
  /** 執行一個修改：成功後重新讀取，失敗時把原因顯示在對話框上面。 */
  const run = async (work: () => Promise<unknown>, done: string, after?: () => void): Promise<boolean> => {
    setError(null);
    setNotice(null);
    try {
      await work();
      setNotice(done);
      reload();
      after?.();
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    }
  };
  const close = () => {
    setDialog(null);
    setError(null);
  };

  const can = info?.can;
  const manageable = !!can && Object.values(can).some(Boolean);
  const schedulable = !!extracts && extracts.extract;
  if (!manageable && !schedulable) return null;
  const name = info?.name ?? report;
  return (
    <section className="report-manage" aria-label="管理">
      <h2>管理</h2>
      {notice && (
        <p className="manage-notice" role="status">
          {notice}
        </p>
      )}
      {error && (
        <p className="error manage-alert" role="alert">
          {error}
        </p>
      )}
      {manageable && can && (
        <div className="manage-actions">
          {can.rename && (
            <button type="button" onClick={() => setDialog("rename")}>
              重新命名…
            </button>
          )}
          {can.move && (
            <button type="button" onClick={() => setDialog("move")}>
              移動…
            </button>
          )}
          {can.owner && (
            <button type="button" onClick={() => setDialog("owner")}>
              變更擁有者…
            </button>
          )}
          {can.permissions && (
            <button type="button" onClick={() => setDialog("permissions")}>
              權限…
            </button>
          )}
          {can.delete && (
            <button type="button" className="danger" onClick={() => setDialog("delete")}>
              刪除…
            </button>
          )}
        </div>
      )}
      {schedulable && extracts && (
        <div className="manage-extracts" role="group" aria-label="萃取更新">
          <h3>萃取更新</h3>
          {!extracts.scheduler.running && (
            <p className="hint">排程器沒有在執行：排程與「立即執行」要等站台管理員啟動排程器之後才會執行。</p>
          )}
          {extracts.tasks.length === 0 ? (
            <p className="hint">這份報表還沒有排萃取更新。</p>
          ) : (
            <table className="admin-table">
              <thead>
                <tr>
                  <th>排程</th>
                  <th>更新方式</th>
                  <th>下次執行</th>
                  <th>上次執行</th>
                  <th>狀態</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {extracts.tasks.map((task) => (
                  <tr key={task.id} data-task={task.id}>
                    <td>{task.schedule_name ?? task.schedule}</td>
                    <td>{task.refresh === "incremental" ? "增量" : "完整"}</td>
                    <td>{when(task.next_run, extracts.timezone)}</td>
                    <td>
                      {task.last_run ? (
                        <span
                          title={task.last_run.detail}
                          className={task.last_run.status === "ok" ? "run-ok" : "run-failed"}
                        >
                          {task.last_run.status === "ok" ? "成功" : "失敗"}{" "}
                          {when(task.last_run.finished, extracts.timezone)}
                        </span>
                      ) : (
                        <span className="hint">—</span>
                      )}
                    </td>
                    <td>
                      {task.suspended ? (
                        <span className="warn-text">
                          暫停{task.consecutive_failures > 0 ? `（連續失敗 ${task.consecutive_failures} 次）` : ""}
                        </span>
                      ) : task.problem ? (
                        <span className="error">{task.problem}</span>
                      ) : (
                        "正常"
                      )}
                    </td>
                    <td className="actions">
                      <button
                        type="button"
                        onClick={() => void run(() => scheduleApi.run(task.job), "已排入立即執行")}
                      >
                        立即執行
                      </button>
                      {task.suspended && (
                        <button
                          type="button"
                          onClick={() =>
                            void run(() => scheduleApi.updateTask(task.id, { suspended: false }), "已繼續排程")
                          }
                        >
                          繼續
                        </button>
                      )}
                      <button type="button" onClick={() => setDialog({ removeTask: task })}>
                        移除
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <div className="manage-actions">
            <button type="button" disabled={extracts.schedules.length === 0} onClick={() => setDialog("task")}>
              新增萃取更新…
            </button>
            {extracts.schedules.length === 0 && (
              <span className="hint">站台管理員還沒有建立萃取更新用的排程。</span>
            )}
          </div>
        </div>
      )}

      {dialog === "rename" && (
        <PromptDialog
          title="重新命名"
          label="報表的名稱"
          initial={name}
          onClose={close}
          onSubmit={(value) => run(() => manageApi.update(report, { name: value }), "已重新命名", onChanged)}
        />
      )}
      {dialog === "move" && info?.projects && (
        <ChoiceDialog
          title={`移動「${name}」`}
          label="移到 Project"
          hint={`目前在「${info.project_path ?? ""}」。只列出你可以發布的 Project。`}
          options={info.projects.map((p) => ({ value: p.id, label: p.path }))}
          confirm="移動"
          onClose={close}
          onSubmit={(project) => run(() => manageApi.update(report, { project }), "已移動", onChanged)}
        />
      )}
      {dialog === "owner" && info?.users && (
        <ChoiceDialog
          title={`變更「${name}」的擁有者`}
          label="新的擁有者"
          hint="交給別人之後，你不再是這份報表的擁有者：除非另外有權限，之後就不能在這裡管理它。"
          options={info.users
            .filter((u) => u.name.toLowerCase() !== (info.owner ?? "").toLowerCase())
            .map((u) => ({ value: u.name, label: u.full_name ? `${u.full_name}（${u.name}）` : u.name }))}
          confirm="變更"
          onClose={close}
          onSubmit={(owner) => run(() => manageApi.update(report, { owner }), "已變更擁有者", onChanged)}
        />
      )}
      {dialog === "permissions" && info?.rules && info.capabilities && (
        <PermissionsDialog
          title={`「${name}」的權限`}
          site={{ users: info.users ?? [], groups: info.groups ?? [] }}
          capabilities={info.capabilities}
          rules={info.rules}
          locked={info.locked ?? false}
          onClose={close}
          onSave={(rules) => run(() => manageApi.update(report, { rules }), "已更新權限")}
          effective={(user) => manageApi.effective(report, user)}
        />
      )}
      {dialog === "delete" && (
        <ConfirmDialog
          title="刪除報表"
          message={`刪除「${name}」與它的每一版？報表會移到報表庫的垃圾桶，需要時可以請站台管理員救回。`}
          onClose={close}
          onConfirm={() => run(() => manageApi.remove(report), "已刪除", onDeleted)}
        />
      )}
      {dialog === "task" && extracts && (
        <NewTaskDialog
          schedules={extracts.schedules}
          onClose={close}
          onSubmit={(schedule, refresh) =>
            run(() => scheduleApi.createTask({ report, schedule, refresh }), "已新增萃取更新")
          }
        />
      )}
      {typeof dialog === "object" && dialog !== null && (
        <ConfirmDialog
          title="移除萃取更新"
          message={`不再依「${dialog.removeTask.schedule_name ?? dialog.removeTask.schedule}」更新這份報表的萃取？`}
          confirm="移除"
          onClose={close}
          onConfirm={() => run(() => scheduleApi.deleteTask(dialog.removeTask.id), "已移除萃取更新")}
        />
      )}
    </section>
  );
}

/** 從清單中選一個（移到哪個 Project、交給哪個使用者）。 */
function ChoiceDialog({
  title,
  label,
  hint,
  options,
  confirm,
  onClose,
  onSubmit,
}: {
  title: string;
  label: string;
  hint?: string;
  options: { value: string; label: string }[];
  confirm: string;
  onClose: () => void;
  onSubmit: (value: string) => Promise<boolean>;
}) {
  const [value, setValue] = useState(options[0]?.value ?? "");
  return (
    <Modal title={title} onClose={onClose}>
      {hint && <p className="hint">{hint}</p>}
      <label className="admin-field">
        {label}
        <select value={value} onChange={(e) => setValue(e.target.value)}>
          {options.map((o) => (
            <option key={o.value} value={o.value}>
              {o.label}
            </option>
          ))}
        </select>
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          disabled={!value}
          onClick={() => void onSubmit(value).then((ok) => ok && onClose())}
        >
          {confirm}
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function NewTaskDialog({
  schedules,
  onClose,
  onSubmit,
}: {
  schedules: ScheduleItem[];
  onClose: () => void;
  onSubmit: (schedule: string, refresh: "full" | "incremental") => Promise<boolean>;
}) {
  const [schedule, setSchedule] = useState(schedules[0]?.id ?? "");
  const [refresh, setRefresh] = useState<"full" | "incremental">("full");
  return (
    <Modal title="新增萃取更新" onClose={onClose}>
      <p className="hint">排程由站台管理員建立；這裡選這份報表的萃取要依哪一個排程更新。</p>
      <label className="admin-field">
        排程
        <select value={schedule} onChange={(e) => setSchedule(e.target.value)}>
          {schedules.map((s) => (
            <option key={s.id} value={s.id}>
              {s.description ? `${s.name}（${s.description}）` : s.name}
            </option>
          ))}
        </select>
      </label>
      <label className="admin-field">
        更新方式
        <select value={refresh} onChange={(e) => setRefresh(e.target.value as "full" | "incremental")}>
          <option value="full">完整更新</option>
          <option value="incremental">增量更新（資料源有設定增量更新時）</option>
        </select>
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          disabled={!schedule}
          onClick={() => void onSubmit(schedule, refresh).then((ok) => ok && onClose())}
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
