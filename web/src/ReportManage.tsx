import { useCallback, useEffect, useState } from "react";
import { request } from "./api";
import { ConfirmDialog } from "./dialogs";
import { type ExtractTaskItem, type ScheduleItem, type SchedulerStatus, scheduleApi, when } from "./schedules";
import { Modal } from "./Server";

/**
 * 報表頁的「萃取更新」分頁：報表的擁有者、Project 的負責人與站台管理員替這份報表排萃取更新（選站台管理員建立的
 * 排程、完整或增量、立即執行、繼續暫停的工作、移除）。能不能排由伺服器決定
 * （GET /api/reports/<報表>/extract-tasks）；不能排的人沒有這個分頁。改名、移動、權限等動作在標題旁邊的「…」選單
 * （ContentManage.tsx）。
 */
interface Extracts {
  timezone: string | null;
  scheduler: SchedulerStatus;
  /** 報表有沒有萃取型的資料源 */
  extract: boolean;
  /** 可以選的排程（站台管理員建立的、萃取更新用的） */
  schedules: ScheduleItem[];
  tasks: ExtractTaskItem[];
}

type Dialog = "task" | { removeTask: ExtractTaskItem };

export function useReportExtracts({
  report,
  enabled,
}: {
  report: string;
  /** 發布到報表庫的報表、有登入的人才問伺服器 */
  enabled: boolean;
}): {
  /** 「萃取更新」分頁的內容；這份報表不能排萃取更新時為 null */
  extracts: React.ReactNode;
  /** 已經排的萃取更新數 */
  extractCount: number;
} {
  const [extracts, setExtracts] = useState<Extracts | null>(null);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => {
    if (!enabled) {
      setExtracts(null);
      return;
    }
    // 沒有排程功能的伺服器、不是擁有者：沒有這個分頁
    request<Extracts>(`/api/reports/${encodeURIComponent(report)}/extract-tasks`)
      .then(setExtracts)
      .catch(() => setExtracts(null));
  }, [report, enabled]);
  useEffect(reload, [reload]);
  /** 執行一個修改：成功後重新讀取，失敗時顯示原因。 */
  const run = async (work: () => Promise<unknown>, done: string): Promise<boolean> => {
    setError(null);
    setNotice(null);
    try {
      await work();
      setNotice(done);
      reload();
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

  const schedulable = !!extracts && extracts.extract;
  const part = schedulable && extracts && (
    <div className="manage-extracts" role="group" aria-label="萃取更新">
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
                    <span title={task.last_run.detail} className={task.last_run.status === "ok" ? "run-ok" : "run-failed"}>
                      {task.last_run.status === "ok" ? "成功" : "失敗"} {when(task.last_run.finished, extracts.timezone)}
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
                  <button type="button" onClick={() => void run(() => scheduleApi.run(task.job), "已排入立即執行")}>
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
        {extracts.schedules.length === 0 && <span className="hint">站台管理員還沒有建立萃取更新用的排程。</span>}
      </div>
      {dialog === "task" && (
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
    </div>
  );
  return { extracts: part || null, extractCount: extracts?.tasks.length ?? 0 };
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
