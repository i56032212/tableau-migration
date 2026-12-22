import { useCallback, useEffect, useState } from "react";
import { request } from "./api";
import { ConfirmDialog } from "./dialogs";
import {
  type ExtractTaskItem,
  type RunItem,
  type ScheduleItem,
  type SchedulerStatus,
  scheduleApi,
  when,
} from "./schedules";
import { Modal } from "./Server";

/**
 * 報表頁與資料源頁的「萃取更新」分頁：擁有者、Project 的負責人與站台管理員替這份報表（或伺服器上的這個資料源）
 * 排萃取更新（選站台管理員建立的排程、完整或增量、立即執行、繼續暫停的工作、移除），或不排程、立即重新整理一次。
 * 能不能排由伺服器決定（GET /api/reports/<報表>/extract-tasks、GET /api/datasources/<資料源>/extract-tasks）；
 * 不能排的人沒有這個分頁。改名、移動、權限等動作在標題旁邊的「…」選單（ContentManage.tsx）；選單的
 * 「重新整理萃取…」（Tableau 的 Actions > Refresh Extracts）與這個分頁的「立即重新整理…」開的是同一個對話框
 * （ScheduleExtractDialog）。
 */
type RefreshType = "full" | "incremental";

interface Extracts {
  timezone: string | null;
  scheduler: SchedulerStatus;
  /** 報表有沒有萃取型的資料源；資料源是不是萃取型的 */
  extract: boolean;
  /** 立即重新整理（沒有排程的那一種）：排隊中的更新方式與最後一次的結果 */
  refresh_now?: { queued: RefreshType[]; last_run: RunItem | null };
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
const contentUrl = (content: ExtractContent, part: string) =>
  `/api/${content.kind === "datasource" ? "datasources" : "reports"}/${encodeURIComponent(content.id)}/${part}`;
const loadExtracts = (content: ExtractContent) => request<Extracts>(contentUrl(content, "extract-tasks"));
/** 立即重新整理（Tableau 的 Refresh Now）：不必先排程，排入排程器的佇列更新一次。 */
const refreshNow = (content: ExtractContent, refresh: RefreshType) =>
  request<{ queued: string; job: string; already: boolean; scheduler: SchedulerStatus }>(
    contentUrl(content, "refresh-extracts"),
    { method: "POST", body: JSON.stringify({ refresh }) },
  );
const REFRESH_NAMES: Record<RefreshType, string> = { full: "完整", incremental: "增量" };

type Dialog = "task" | "refresh" | { removeTask: ExtractTaskItem };

export function useExtracts({
  kind,
  id,
  enabled,
  revision = 0,
  name,
}: ExtractContent & {
  /** 發布到報表庫的報表（或伺服器上的資料源）、有登入的人才問伺服器 */
  enabled: boolean;
  /** 內容改過（換擁有者、移動、從選單排了萃取更新）之後加一：重新讀取 */
  revision?: number;
  /** 報表或資料源的名稱（對話框的說明用） */
  name?: string;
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
  /** 執行一個修改：成功後重新讀取，失敗時顯示原因（done 是函式時，訊息由 work 的結果決定）。 */
  const run = async (work: () => Promise<unknown>, done: string | (() => string)): Promise<boolean> => {
    setError(null);
    setNotice(null);
    try {
      await work();
      setNotice(typeof done === "string" ? done : done());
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
  const now = extracts?.refresh_now;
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
      {now && (now.queued.length > 0 || now.last_run) && (
        <p className="hint refresh-now-status">
          {now.queued.length > 0 && (
            <span data-refresh="queued">
              立即重新整理排隊中（{now.queued.map((mode) => REFRESH_NAMES[mode]).join("、")}）。
            </span>
          )}
          {now.last_run && (
            <span data-refresh="last">
              上次立即重新整理：
              <span title={now.last_run.detail} className={now.last_run.status === "ok" ? "run-ok" : "run-failed"}>
                {now.last_run.status === "ok" ? "成功" : "失敗"} {when(now.last_run.finished, extracts.timezone)}
              </span>
              {now.last_run.requested_by ? `（${now.last_run.requested_by}）` : ""}
              {/* 失敗的原因直接寫出來：擁有者看不到站台管理的作業頁 */}
              {now.last_run.status !== "ok" && now.last_run.detail ? `：${now.last_run.detail}` : ""}
            </span>
          )}
        </p>
      )}
      <div className="manage-actions">
        <button type="button" disabled={extracts.schedules.length === 0} onClick={() => setDialog("task")}>
          新增萃取更新…
        </button>
        <button type="button" onClick={() => setDialog("refresh")}>
          立即重新整理…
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
      {dialog === "refresh" && (
        <ScheduleExtractDialog
          content={{ kind, id }}
          name={name}
          onClose={close}
          onSubmit={(work) => {
            let done = "";
            return run(
              async () => {
                done = await work();
              },
              () => done,
            );
          }}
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
 * 探索的清單、報表頁與資料源頁「…」選單的「重新整理萃取…」（Tableau 的 Actions > Refresh Extracts），也是「萃取更新」
 * 分頁的「立即重新整理…」。與 Tableau 的對話框相同有兩個分頁：立即重新整理（Refresh Now：不必先排程，更新一次）
 * 與排程（選站台管理員建立的排程）。已經排的在它自己頁面的「萃取更新」分頁（立即執行、移除）。
 */
export function ScheduleExtractDialog({
  content,
  name,
  onClose,
  onSubmit,
}: {
  content: ExtractContent;
  /** 報表或資料源的名稱；不知道時說「這份報表」「這個資料源」 */
  name?: string;
  onClose: () => void;
  /** 送出（work 完成時回傳要顯示的訊息）；回傳有沒有成功 */
  onSubmit: (work: () => Promise<string>) => Promise<boolean>;
}) {
  const [extracts, setExtracts] = useState<Extracts | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tab, setTab] = useState<"now" | "schedule">("now");
  const [schedule, setSchedule] = useState("");
  const [refresh, setRefresh] = useState<RefreshType>("full");
  const [busy, setBusy] = useState(false);
  const { kind, id } = content;
  useEffect(() => {
    loadExtracts({ kind, id })
      .then((loaded) => {
        setExtracts(loaded);
        setSchedule(loaded.schedules[0]?.id ?? "");
      })
      .catch((e: Error) => setError(e.message));
  }, [kind, id]);
  const noun = NOUNS[kind];
  const what = name ? `${kind === "datasource" ? "資料源" : "報表"}「${name}」` : noun;
  const blocked = error ? error : !extracts ? null : !extracts.extract ? `${noun}沒有萃取可以更新。` : null;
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
  const subject = name ? `「${name}」` : noun;
  const submit = (work: () => Promise<string>) => {
    setBusy(true);
    void onSubmit(work).then((ok) => {
      setBusy(false);
      if (ok) onClose();
    });
  };
  const refreshOnce = async () => {
    const result = await refreshNow(content, refresh);
    if (result.already) return `${subject}的立即重新整理已經在排隊中`;
    return (
      `已排入${subject}的立即重新整理` +
      (result.scheduler.running ? "" : "；排程器沒有在執行，要等站台管理員啟動之後才會更新")
    );
  };
  const addTask = async () => {
    await scheduleApi.createTask({ report: taskTarget(content), schedule, refresh });
    return `已排程${subject}的萃取更新：${extracts.schedules.find((s) => s.id === schedule)?.name ?? schedule}`;
  };
  const already = extracts.tasks.map((t) => t.schedule_name ?? t.schedule);
  const last = extracts.refresh_now?.last_run;
  const waiting = extracts.refresh_now?.queued ?? [];
  const tabs: ["now" | "schedule", string][] = [
    ["now", "立即重新整理"],
    ["schedule", "排程"],
  ];
  return (
    <Modal title="重新整理萃取" onClose={onClose}>
      {/* 與 Tableau 的對話框相同：上面兩個分頁，立即重新整理在前 */}
      <div className="dialog-tabs" role="tablist">
        {tabs.map(([key, label]) => (
          <button
            key={key}
            type="button"
            role="tab"
            aria-selected={tab === key}
            className={tab === key ? "active" : ""}
            onClick={() => setTab(key)}
          >
            {label}
          </button>
        ))}
      </div>
      {tab === "now" ? (
        <>
          <p className="hint">現在就更新{what}的萃取一次，不必先排程；更新排進佇列，由排程器執行。</p>
          {!extracts.scheduler.running && (
            <p className="hint warn-text">排程器沒有在執行：要等站台管理員啟動排程器之後才會更新。</p>
          )}
          {waiting.length > 0 && (
            <p className="hint">已經在排隊中：{waiting.map((mode) => REFRESH_NAMES[mode]).join("、")}更新。</p>
          )}
          {last && (
            <p className="hint">
              上次立即重新整理：
              <span title={last.detail} className={last.status === "ok" ? "run-ok" : "run-failed"}>
                {last.status === "ok" ? "成功" : "失敗"} {when(last.finished, extracts.timezone)}
              </span>
            </p>
          )}
          <RefreshTypeField value={refresh} onChange={setRefresh} />
          <div className="dialog-actions">
            <button type="button" className="primary" disabled={busy} onClick={() => submit(refreshOnce)}>
              立即重新整理
            </button>
            <button type="button" onClick={onClose}>
              取消
            </button>
          </div>
        </>
      ) : extracts.schedules.length === 0 ? (
        <>
          <p className="hint">站台管理員還沒有建立萃取更新用的排程。</p>
          <div className="dialog-actions">
            <button type="button" onClick={onClose}>
              關閉
            </button>
          </div>
        </>
      ) : (
        <>
          <p className="hint">
            選擇{what}的萃取要依哪一個排程更新；排程由站台管理員建立。
            {already.length > 0 ? `已經排的：${already.join("、")}。` : ""}
          </p>
          <ScheduleField schedules={extracts.schedules} value={schedule} onChange={setSchedule} />
          <RefreshTypeField value={refresh} onChange={setRefresh} />
          <div className="dialog-actions">
            <button type="button" className="primary" disabled={!schedule || busy} onClick={() => submit(addTask)}>
              排程重新整理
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

/** 與 Tableau 的對話框相同：排程是一張清單。 */
function ScheduleField({
  schedules,
  value,
  onChange,
}: {
  schedules: ScheduleItem[];
  value: string;
  onChange: (schedule: string) => void;
}) {
  return (
    <label className="admin-field">
      排程
      <select
        className="schedule-list"
        size={Math.min(8, Math.max(3, schedules.length))}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      >
        {schedules.map((s) => (
          <option key={s.id} value={s.id}>
            {s.description ? `${s.name}（${s.description}）` : s.name}
          </option>
        ))}
      </select>
    </label>
  );
}

/** 與 Tableau 的對話框相同：更新方式是單選，完整是預設。 */
function RefreshTypeField({ value, onChange }: { value: RefreshType; onChange: (refresh: RefreshType) => void }) {
  return (
    <fieldset className="refresh-type">
      <legend>更新方式</legend>
      <label>
        <input type="radio" name="refresh-type" checked={value === "full"} onChange={() => onChange("full")} />
        完整更新
      </label>
      <label>
        <input
          type="radio"
          name="refresh-type"
          checked={value === "incremental"}
          onChange={() => onChange("incremental")}
        />
        增量更新（資料源有設定增量更新時）
      </label>
    </fieldset>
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
  onSubmit: (schedule: string, refresh: RefreshType) => Promise<boolean>;
}) {
  const [schedule, setSchedule] = useState(schedules[0]?.id ?? "");
  const [refresh, setRefresh] = useState<RefreshType>("full");
  return (
    <Modal title={title} onClose={onClose}>
      <p className="hint">{hint}</p>
      <ScheduleField schedules={schedules} value={schedule} onChange={setSchedule} />
      <RefreshTypeField value={refresh} onChange={setRefresh} />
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
