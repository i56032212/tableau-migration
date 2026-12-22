import { useCallback, useEffect, useState } from "react";
import { request } from "./api";
import { ConfirmDialog } from "./dialogs";
import { type ExtractTaskItem, type ScheduleItem, type SchedulerStatus, scheduleApi, when } from "./schedules";
import { Modal } from "./Server";

/**
 * 報表頁與資料源頁的「萃取更新」分頁：擁有者、Project 的負責人與站台管理員替這份報表（或伺服器上的這個資料源）
 * 排萃取更新（選站台管理員建立的排程、完整或增量、立即執行、繼續暫停的工作、移除）。能不能排由伺服器決定
 * （GET /api/reports/<報表>/extract-tasks、GET /api/datasources/<資料源>/extract-tasks）；不能排的人沒有這個分頁。
 * 改名、移動、權限等動作在標題旁邊的「…」選單（ContentManage.tsx）；資料源的選單另外有「重新整理萃取…」
 * （ScheduleExtractDialog，Tableau 的 Actions > Refresh Extracts）。
 */
interface Extracts {
  timezone: string | null;
  scheduler: SchedulerStatus;
  /** 報表有沒有萃取型的資料源；資料源是不是萃取型的 */
  extract: boolean;
  /** 可以選的排程（站台管理員建立的、萃取更新用的） */
  schedules: ScheduleItem[];
  tasks: ExtractTaskItem[];
}

/** 排萃取更新的對象：報表庫的報表，或伺服器上的資料源。 */
export interface ExtractContent {
  kind: "report" | "datasource";
  id: string;
}
const NOUNS: Record<ExtractContent["kind"], string> = { report: "這份報表", datasource: "這個資料源" };
/** 排程裡的對象：伺服器上的資料源是 pds:<資料源>。 */
const taskTarget = (content: ExtractContent) => (content.kind === "datasource" ? `pds:${content.id}` : content.id);
const loadExtracts = (content: ExtractContent) =>
  request<Extracts>(
    `/api/${content.kind === "datasource" ? "datasources" : "reports"}/${encodeURIComponent(content.id)}/extract-tasks`,
  );

type Dialog = "task" | { removeTask: ExtractTaskItem };

export function useExtracts({
  kind,
  id,
  enabled,
  revision = 0,
}: ExtractContent & {
  /** 發布到報表庫的報表（或伺服器上的資料源）、有登入的人才問伺服器 */
  enabled: boolean;
  /** 內容改過（換擁有者、移動、從選單排了萃取更新）之後加一：重新讀取 */
  revision?: number;
}): {
  /** 「萃取更新」分頁的內容；這一項不能排萃取更新時為 null */
  extracts: React.ReactNode;
  /** 已經排的萃取更新數 */
  extractCount: number;
} {
  const noun = NOUNS[kind];
  const [extracts, setExtracts] = useState<Extracts | null>(null);
  const [dialog, setDialog] = useState<Dialog | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => {
    void revision;
    if (!enabled) {
      setExtracts(null);
      return;
    }
    // 沒有排程功能的伺服器、不是擁有者：沒有這個分頁
    loadExtracts({ kind, id })
      .then(setExtracts)
      .catch(() => setExtracts(null));
  }, [kind, id, enabled, revision]);
  useEffect(reload, [reload]);
  useEffect(() => {
    // 換到另一項內容：上一項的訊息不留著
    void kind;
    void id;
    setNotice(null);
    setError(null);
    setDialog(null);
  }, [kind, id]);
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
        <p className="hint">{noun}還沒有排萃取更新。</p>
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
          title="新增萃取更新"
          hint={`排程由站台管理員建立；這裡選${noun}的萃取要依哪一個排程更新。`}
          confirm="新增"
          schedules={extracts.schedules}
          onClose={close}
          onSubmit={(schedule, refresh) =>
            run(() => scheduleApi.createTask({ report: taskTarget({ kind, id }), schedule, refresh }), "已新增萃取更新")
          }
        />
      )}
      {typeof dialog === "object" && dialog !== null && (
        <ConfirmDialog
          title="移除萃取更新"
          message={`不再依「${dialog.removeTask.schedule_name ?? dialog.removeTask.schedule}」更新${noun}的萃取？`}
          confirm="移除"
          onClose={close}
          onConfirm={() => run(() => scheduleApi.deleteTask(dialog.removeTask.id), "已移除萃取更新")}
        />
      )}
    </div>
  );
  return { extracts: part || null, extractCount: extracts?.tasks.length ?? 0 };
}

/**
 * 探索的清單與資料源頁「…」選單的「重新整理萃取…」（Tableau 的 Actions > Refresh Extracts）：替這一項選一個排程。
 * 已經排的在它自己頁面的「萃取更新」分頁（立即執行、移除）。
 */
export function ScheduleExtractDialog({
  content,
  name,
  onClose,
  onSubmit,
}: {
  content: ExtractContent;
  name: string;
  onClose: () => void;
  /** 建立萃取更新工作（label：排程的名稱，給完成的訊息用）；回傳有沒有成功 */
  onSubmit: (work: () => Promise<unknown>, label: string) => Promise<boolean>;
}) {
  const [extracts, setExtracts] = useState<Extracts | null>(null);
  const [error, setError] = useState<string | null>(null);
  const { kind, id } = content;
  useEffect(() => {
    loadExtracts({ kind, id })
      .then(setExtracts)
      .catch((e: Error) => setError(e.message));
  }, [kind, id]);
  const noun = NOUNS[content.kind];
  const what = content.kind === "datasource" ? "資料源" : "報表";
  const blocked = error
    ? error
    : !extracts
      ? null
      : !extracts.extract
        ? `${noun}沒有萃取可以更新。`
        : extracts.schedules.length === 0
          ? "站台管理員還沒有建立萃取更新用的排程。"
          : null;
  if (!extracts || blocked)
    return (
      <Modal title="重新整理萃取" onClose={onClose}>
        {blocked ? <p className={error ? "error" : "hint"}>{blocked}</p> : <p>載入中…</p>}
        <div className="dialog-actions">
          <button type="button" onClick={onClose}>
            關閉
          </button>
        </div>
      </Modal>
    );
  const already = extracts.tasks.map((t) => t.schedule_name ?? t.schedule);
  return (
    <NewTaskDialog
      title="重新整理萃取"
      hint={
        `選擇${what}「${name}」的萃取要依哪一個排程更新；排程由站台管理員建立。` +
        (already.length > 0 ? `已經排的：${already.join("、")}。` : "")
      }
      confirm="排程重新整理"
      schedules={extracts.schedules}
      onClose={onClose}
      onSubmit={(schedule, refresh) =>
        onSubmit(
          () => scheduleApi.createTask({ report: taskTarget(content), schedule, refresh }),
          extracts.schedules.find((s) => s.id === schedule)?.name ?? schedule,
        )
      }
    />
  );
}

function NewTaskDialog({
  title,
  hint,
  confirm,
  schedules,
  onClose,
  onSubmit,
}: {
  title: string;
  hint: string;
  /** 確認按鈕的文字 */
  confirm: string;
  schedules: ScheduleItem[];
  onClose: () => void;
  onSubmit: (schedule: string, refresh: "full" | "incremental") => Promise<boolean>;
}) {
  const [schedule, setSchedule] = useState(schedules[0]?.id ?? "");
  const [refresh, setRefresh] = useState<"full" | "incremental">("full");
  return (
    <Modal title={title} onClose={onClose}>
      <p className="hint">{hint}</p>
      {/* 與 Tableau 的對話框相同：排程是一張清單，更新方式是單選 */}
      <label className="admin-field">
        排程
        <select
          className="schedule-list"
          size={Math.min(8, Math.max(3, schedules.length))}
          value={schedule}
          onChange={(e) => setSchedule(e.target.value)}
        >
          {schedules.map((s) => (
            <option key={s.id} value={s.id}>
              {s.description ? `${s.name}（${s.description}）` : s.name}
            </option>
          ))}
        </select>
      </label>
      <fieldset className="refresh-type">
        <legend>更新方式</legend>
        <label>
          <input type="radio" name="refresh-type" checked={refresh === "full"} onChange={() => setRefresh("full")} />
          完整更新
        </label>
        <label>
          <input
            type="radio"
            name="refresh-type"
            checked={refresh === "incremental"}
            onChange={() => setRefresh("incremental")}
          />
          增量更新（資料源有設定增量更新時）
        </label>
      </fieldset>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          disabled={!schedule}
          onClick={() => void onSubmit(schedule, refresh).then((ok) => ok && onClose())}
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
