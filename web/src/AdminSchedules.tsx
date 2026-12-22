import { useCallback, useEffect, useMemo, useState } from "react";
import {
  FilterButton,
  FilterLayout,
  forEach,
  Icon,
  type MenuItem,
  NameCell,
  RowActions,
  SelectAll,
  SelectionActions,
  SelectRow,
  SortHeader,
  useSelection,
  useSort,
} from "./adminList";
import { AlertsTable } from "./Alerts";
import { ConfirmDialog } from "./dialogs";
import {
  type AlertItem,
  alertApi,
  type ExtractTaskItem,
  type Frequency,
  type FrequencyKind,
  ORDINALS,
  type RunItem,
  scheduleApi,
  type ScheduleItem,
  type ScheduleOverview,
  type SubscriptionItem,
  when,
  WEEKDAYS,
} from "./schedules";
import { Modal } from "./Server";

// 站台管理的排程、工作（萃取更新、訂閱與資料警示）、作業（執行紀錄）與設定

type Run = (work: () => Promise<unknown>, done?: string) => Promise<boolean>;

/** 排程資料：各分頁共用，修改後重新讀取。 */
export function useSchedules() {
  const [data, setData] = useState<ScheduleOverview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const reload = useCallback(() => {
    scheduleApi
      .overview()
      .then((loaded) => {
        setData(loaded);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(reload, [reload]);
  return { data, error, reload };
}

function SchedulerBanner({ data }: { data: ScheduleOverview }) {
  const status = data.scheduler;
  const active = status.active ?? [];
  return status.running ? (
    <p className="scheduler-status ok">
      排程器執行中（最後回報 {when(status.heartbeat_at, data.timezone)}）
      {active.length > 0 && `；${active.length} 個工作執行中`}
      {(status.waiting ?? 0) > 0 && `、${status.waiting} 個等候空出的位置`}
      {status.queued.length > 0 && `；${status.queued.length} 個工作排隊等待立即執行`}
    </p>
  ) : (
    <div className="scheduler-status warn">
      排程器沒有在執行：排程與「立即執行」要等排程器啟動後才會執行
      {status.queued.length > 0 && `；${status.queued.length} 個工作排隊中`}。
      <details>
        <summary>怎麼啟動排程器</summary>
        <p>
          排程器是與查詢服務分開的程式。安裝版（Windows 服務）：在 <code>server.toml</code> 把{" "}
          <code>scheduler</code> 的 <code>enabled</code> 改成 <code>true</code>，再重新啟動服務。
        </p>
        <p>
          從原始碼執行：<code>uv run tmig schedule serve --store &lt;報表庫&gt; --fixtures &lt;報表目錄&gt;</code>
          ；要寄訂閱與警示的信時加上 <code>--mail &lt;郵件設定檔&gt;</code>。
        </p>
      </details>
    </div>
  );
}

// ------------------------------------------------------------ 排程

const KIND_NAMES: Record<string, string> = { Extract: "萃取更新", Subscription: "訂閱" };

function SchedulesTab({ data, run }: { data: ScheduleOverview; run: Run }) {
  const [editing, setEditing] = useState<ScheduleItem | "new" | null>(null);
  const [removing, setRemoving] = useState<ScheduleItem[] | null>(null);
  const jobs = (schedule: ScheduleItem) => schedule.tasks + schedule.subscriptions;
  const sort = useSort(
    data.schedules,
    {
      name: (s) => s.name,
      frequency: (s) => s.description,
      kind: (s) => (s.kind ? (KIND_NAMES[s.kind] ?? s.kind) : "萃取更新與訂閱"),
      jobs,
      execution: (s) => (s.execution === "Serial" ? "依序" : "平行"),
      next: (s) => (s.state === "Active" ? s.next_run : null),
    },
    "name",
  );
  const selection = useSelection(sort.rows.map((s) => s.id));
  const chosen = sort.rows.filter((s) => selection.has(s.id));
  /** 立即執行排程上所有的工作：排入佇列，暫停的與不能執行的略過。 */
  const runNow = (schedules: ScheduleItem[]) =>
    void run(async () => {
      let queued = 0;
      const skipped: string[] = [];
      await forEach(
        schedules,
        (s) => s.name,
        async (s) => {
          const result = await scheduleApi.runSchedule(s.id);
          queued += result.queued.length;
          skipped.push(...result.skipped.map((item) => `${item.label}（${item.reason}）`));
        },
      );
      const tail = skipped.length ? `；略過 ${skipped.length} 個：${skipped.slice(0, 3).join("、")}` : "";
      if (queued === 0) return { warning: `排程上沒有可以執行的工作${tail}` };
      const waiting = data.scheduler.running ? "排程器會在幾秒內執行" : "排程器沒有在執行，啟動後才會執行";
      return { warning: `已把 ${queued} 個工作排入佇列，${waiting}${tail}` };
    });
  const setState = (schedules: ScheduleItem[], state: "Active" | "Suspended") =>
    void run(
      () =>
        forEach(
          schedules.filter((s) => s.state !== state),
          (s) => s.name,
          (s) => scheduleApi.updateSchedule(s.id, { state }),
        ),
      state === "Active" ? "已啟用排程" : "已停用排程",
    );
  const actions = (schedules: ScheduleItem[], single: boolean): MenuItem[] => [
    { label: "立即執行", disabled: schedules.every((s) => jobs(s) === 0), onSelect: () => runNow(schedules) },
    ...(!single || schedules[0].state !== "Active"
      ? [
          {
            label: "啟用",
            disabled: schedules.every((s) => s.state === "Active"),
            onSelect: () => setState(schedules, "Active"),
          },
        ]
      : []),
    ...(!single || schedules[0].state === "Active"
      ? [
          {
            label: "停用",
            disabled: schedules.every((s) => s.state !== "Active"),
            onSelect: () => setState(schedules, "Suspended"),
          },
        ]
      : []),
    ...(single ? [{ label: "編輯設定…", onSelect: () => setEditing(schedules[0]) }] : []),
    { label: "刪除…", danger: true, onSelect: () => setRemoving(schedules) },
  ];
  const busy = removing?.filter((s) => jobs(s) > 0) ?? [];
  return (
    <section className="admin-section">
      <SchedulerBanner data={data} />
      <div className="admin-actions">
        <button
          type="button"
          className="primary"
          disabled={!data.timezone}
          title={data.timezone ? undefined : "先在「設定」設定排程的時區"}
          onClick={() => setEditing("new")}
        >
          新增排程
        </button>
        <SelectionActions selection={selection} items={actions(chosen, false)} />
      </div>
      {!data.timezone && <p className="hint">還沒有設定排程的時區：到「設定」設定之後才能新增排程。</p>}
      <table className="admin-table">
        <thead>
          <tr>
            <SelectAll selection={selection} />
            <SortHeader sort={sort} column="name">
              名稱
            </SortHeader>
            <th className="row-actions">動作</th>
            <SortHeader sort={sort} column="frequency">
              頻率
            </SortHeader>
            <SortHeader sort={sort} column="kind">
              工作類型
            </SortHeader>
            <SortHeader sort={sort} column="jobs">
              工作
            </SortHeader>
            <SortHeader sort={sort} column="execution">
              執行方式
            </SortHeader>
            <SortHeader sort={sort} column="next">
              下次執行
            </SortHeader>
          </tr>
        </thead>
        <tbody>
          {sort.rows.map((schedule) => (
            <tr
              key={schedule.id}
              data-schedule={schedule.id}
              data-state={schedule.state === "Active" ? "active" : "disabled"}
              className={selection.has(schedule.id) ? "selected" : ""}
            >
              <SelectRow selection={selection} id={schedule.id} name={schedule.name} />
              <NameCell icon={<Icon name="schedules" />}>
                <button type="button" className="link name-link" onClick={() => setEditing(schedule)}>
                  {schedule.name}
                </button>
                {schedule.state !== "Active" && <span className="tb-tag">已停用</span>}
              </NameCell>
              <RowActions name={schedule.name} items={actions([schedule], true)} />
              <td>{schedule.description ?? <span className="error">無法辨識：{schedule.problem}</span>}</td>
              <td>{schedule.kind ? (KIND_NAMES[schedule.kind] ?? schedule.kind) : "萃取更新與訂閱"}</td>
              <td title={`萃取更新 ${schedule.tasks}、訂閱 ${schedule.subscriptions}`}>{jobs(schedule)}</td>
              <td>{schedule.execution === "Serial" ? "依序" : "平行"}</td>
              <td>{schedule.state === "Active" ? when(schedule.next_run, data.timezone) : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.schedules.length === 0 && <p className="hint">還沒有排程。</p>}
      {editing && (
        <ScheduleDialog schedule={editing === "new" ? null : editing} onClose={() => setEditing(null)} run={run} />
      )}
      {removing && (
        <ConfirmDialog
          title={removing.length === 1 ? "刪除排程" : `刪除 ${removing.length} 個排程`}
          message={
            busy.length > 0
              ? `排程「${busy.map((s) => s.name).join("、")}」還有工作（${busy
                  .map((s) => `${jobs(s)} 個`)
                  .join("、")}），要先移到其他排程或刪除。`
              : `刪除排程「${removing.map((s) => s.name).join("、")}」？`
          }
          onClose={() => setRemoving(null)}
          onConfirm={() =>
            run(
              () =>
                forEach(
                  removing,
                  (s) => s.name,
                  (s) => scheduleApi.deleteSchedule(s.id),
                ),
              removing.length > 1 ? `已刪除 ${removing.length} 個排程` : "已刪除排程",
            )
          }
        />
      )}
    </section>
  );
}

function TimezoneRow({ data, run }: { data: ScheduleOverview; run: Run }) {
  const guess = useMemo(() => {
    try {
      return Intl.DateTimeFormat().resolvedOptions().timeZone || "Asia/Taipei";
    } catch {
      return "Asia/Taipei";
    }
  }, []);
  const [editing, setEditing] = useState(!data.timezone);
  const [value, setValue] = useState(data.timezone ?? guess);
  if (!editing) {
    return (
      <p>
        排程的時區：<strong>{data.timezone}</strong>{" "}
        <button type="button" className="link" onClick={() => setEditing(true)}>
          修改
        </button>
      </p>
    );
  }
  return (
    <div className="admin-actions">
      <label>
        排程的時區（IANA 名稱）{" "}
        <input aria-label="排程的時區" value={value} onChange={(e) => setValue(e.target.value)} />
      </label>
      <button
        type="button"
        onClick={() =>
          void run(() => scheduleApi.settings({ timezone: value.trim() }), "已設定時區").then(
            (ok) => ok && setEditing(false),
          )
        }
      >
        儲存
      </button>
      {!data.timezone && <span className="hint">先設定時區才能新增排程（Tableau Server 匯出的排程檔中有時區）。</span>}
    </div>
  );
}

/** 同時執行的工作數上限（與 Tableau Server 的背景程式數相同的作用）。 */
function WorkersRow({ data, run }: { data: ScheduleOverview; run: Run }) {
  const [editing, setEditing] = useState(false);
  const current = data.workers ?? data.default_workers;
  const [value, setValue] = useState(String(current));
  const reported = data.scheduler.running ? data.scheduler.workers : undefined;
  const save = (workers: number | null, done: string) =>
    void run(() => scheduleApi.settings({ workers }), done).then((ok) => ok && setEditing(false));
  if (!editing) {
    return (
      <p className="workers-row">
        同時執行：最多 <strong>{current}</strong> 個工作{data.workers === null && "（預設）"}{" "}
        <button
          type="button"
          className="link"
          onClick={() => {
            setValue(String(current));
            setEditing(true);
          }}
        >
          修改
        </button>
        {reported !== undefined && reported !== current && (
          <span className="hint">排程器目前用 {reported} 個（下一次檢查時改用新的設定）</span>
        )}
      </p>
    );
  }
  const number = Number(value);
  const valid = Number.isInteger(number) && number >= 1 && number <= data.max_workers;
  return (
    <div className="admin-actions">
      <label>
        同時執行的工作數上限（1–{data.max_workers}）{" "}
        <input
          type="number"
          aria-label="同時執行的工作數上限"
          min={1}
          max={data.max_workers}
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      </label>
      <button type="button" disabled={!valid} onClick={() => save(number, "已設定同時執行的上限")}>
        儲存
      </button>
      {data.workers !== null && (
        <button type="button" onClick={() => save(null, "已改用預設的上限")}>
          使用預設（{data.default_workers}）
        </button>
      )}
      <button type="button" onClick={() => setEditing(false)}>
        取消
      </button>
      <span className="hint">
        與 Tableau Server 的背景程式數相同的作用：1 為一個接一個執行；「依序」的排程不論上限一次只執行一個工作。
      </span>
    </div>
  );
}

const INTERVALS: [string, string][] = [
  ["m15", "15 分鐘"],
  ["m30", "30 分鐘"],
  ["h1", "1 小時"],
  ["h2", "2 小時"],
  ["h4", "4 小時"],
  ["h6", "6 小時"],
  ["h8", "8 小時"],
  ["h12", "12 小時"],
];

function intervalOf(frequency: Frequency): string {
  if (frequency.every_minutes) return `m${frequency.every_minutes}`;
  if (frequency.every_hours) return `h${frequency.every_hours}`;
  return "";
}

function hhmm(time: string | null | undefined): string {
  return (time ?? "").slice(0, 5);
}

const DEFAULT_FREQUENCY: Frequency = { kind: "daily", start: "06:00:00", weekdays: [], month_days: [] };

function ScheduleDialog({ schedule, onClose, run }: { schedule: ScheduleItem | null; onClose: () => void; run: Run }) {
  const [name, setName] = useState(schedule?.name ?? "");
  const [kind, setKind] = useState(schedule?.kind ?? "Extract");
  const [priority, setPriority] = useState(schedule?.priority ?? 50);
  const [execution, setExecution] = useState(schedule?.execution ?? "Parallel");
  const [frequency, setFrequency] = useState<Frequency>(schedule?.frequency ?? DEFAULT_FREQUENCY);
  const save = () => {
    const body = { name: name.trim(), kind, priority, execution, frequency };
    void run(
      () => (schedule ? scheduleApi.updateSchedule(schedule.id, body) : scheduleApi.createSchedule(body)),
      schedule ? "已更新排程" : "已新增排程",
    ).then((ok) => ok && onClose());
  };
  return (
    <Modal title={schedule ? `排程「${schedule.name}」` : "新增排程"} onClose={onClose}>
      {/* 欄位排成兩欄（名稱｜類型、優先順序｜執行方式），與 Tableau Server 的建立排程對話框相同 */}
      <div className="field-grid">
        <label className="admin-field">
          名稱
          <input value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        <label className="admin-field">
          類型
          <select
            value={kind}
            onChange={(e) => setKind(e.target.value)}
            disabled={schedule !== null && schedule.tasks + schedule.subscriptions > 0}
          >
            <option value="Extract">萃取更新</option>
            <option value="Subscription">訂閱</option>
          </select>
        </label>
        <label className="admin-field">
          優先順序（1–100，數字小的先執行）
          <input
            type="number"
            min={1}
            max={100}
            value={priority}
            onChange={(e) => setPriority(Number(e.target.value) || 50)}
          />
        </label>
        <label className="admin-field">
          執行方式
          <select value={execution} onChange={(e) => setExecution(e.target.value as "Parallel" | "Serial")}>
            <option value="Parallel">平行：工作可以同時執行（不超過同時執行的上限）</option>
            <option value="Serial">依序：這個排程的工作一次執行一個</option>
          </select>
        </label>
      </div>
      <FrequencyEditor value={frequency} onChange={setFrequency} />
      <div className="dialog-actions">
        <button type="button" className="primary" disabled={!name.trim()} onClick={save}>
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

/** 頻率：每小時（間隔、起訖時間）、每天、每週（星期）、每月（日期或第幾個星期幾）。 */
export function FrequencyEditor({ value, onChange }: { value: Frequency; onChange: (next: Frequency) => void }) {
  const set = (patch: Partial<Frequency>) => onChange({ ...value, ...patch });
  const setKind = (kind: FrequencyKind) => {
    const base: Frequency = { kind, start: value.start, weekdays: [], month_days: [] };
    if (kind === "hourly") base.every_hours = 1;
    if (kind === "weekly") base.weekdays = ["Monday"];
    if (kind === "monthly") base.month_days = [1];
    onChange(base);
  };
  const toggleDay = (day: string) =>
    set({
      weekdays: value.weekdays.includes(day) ? value.weekdays.filter((d) => d !== day) : [...value.weekdays, day],
    });
  const monthly = value.month_weekday ? "weekday" : "days";
  return (
    <fieldset className="frequency">
      <legend>頻率</legend>
      <div className="row">
        <select aria-label="頻率" value={value.kind} onChange={(e) => setKind(e.target.value as FrequencyKind)}>
          <option value="hourly">每小時</option>
          <option value="daily">每天</option>
          <option value="weekly">每週</option>
          <option value="monthly">每月</option>
        </select>
        {(value.kind === "hourly" || value.kind === "daily") && (
          <label>
            每隔{" "}
            <select
              aria-label="間隔"
              value={intervalOf(value)}
              onChange={(e) => {
                const v = e.target.value;
                if (!v) set({ every_hours: null, every_minutes: null });
                else if (v.startsWith("m")) set({ every_minutes: Number(v.slice(1)), every_hours: null });
                else set({ every_hours: Number(v.slice(1)), every_minutes: null });
              }}
            >
              {value.kind === "daily" && <option value="">（一天一次）</option>}
              {INTERVALS.map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          {value.kind === "hourly" || intervalOf(value) ? "從" : "時間"}{" "}
          <input
            type="time"
            aria-label="開始時間"
            value={hhmm(value.start)}
            onChange={(e) => set({ start: `${e.target.value}:00` })}
          />
        </label>
        {(value.kind === "hourly" || (value.kind === "daily" && intervalOf(value))) && (
          <label>
            到{" "}
            <input
              type="time"
              aria-label="結束時間"
              value={hhmm(value.end)}
              onChange={(e) => set({ end: e.target.value ? `${e.target.value}:00` : null })}
            />
          </label>
        )}
      </div>
      {value.kind !== "monthly" && (
        <div className="row weekdays" role="group" aria-label="星期">
          {value.kind !== "weekly" && <span className="hint">星期（不選為每天）：</span>}
          {WEEKDAYS.map(([day, label]) => (
            <label key={day}>
              <input type="checkbox" checked={value.weekdays.includes(day)} onChange={() => toggleDay(day)} />
              {label}
            </label>
          ))}
        </div>
      )}
      {value.kind === "monthly" && (
        <div className="column">
          <div className="row">
            <label>
              <input
                type="radio"
                checked={monthly === "days"}
                onChange={() => set({ month_weekday: null, weekdays: [], month_days: [1] })}
              />
              每月的
            </label>
            <select
              aria-label="每月的日期"
              disabled={monthly !== "days"}
              value={String(value.month_days[0] ?? 1)}
              onChange={(e) => set({ month_days: [e.target.value === "LastDay" ? "LastDay" : Number(e.target.value)] })}
            >
              {Array.from({ length: 31 }, (_, i) => (
                <option key={i + 1} value={String(i + 1)}>
                  {i + 1} 日
                </option>
              ))}
              <option value="LastDay">月底</option>
            </select>
          </div>
          <div className="row">
            <label>
              <input
                type="radio"
                checked={monthly === "weekday"}
                onChange={() => set({ month_weekday: "First", weekdays: ["Monday"], month_days: [] })}
              />
              每月的
            </label>
            <select
              aria-label="第幾個"
              disabled={monthly !== "weekday"}
              value={value.month_weekday ?? "First"}
              onChange={(e) => set({ month_weekday: e.target.value })}
            >
              {ORDINALS.map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
            <select
              aria-label="星期幾"
              disabled={monthly !== "weekday"}
              value={value.weekdays[0] ?? "Monday"}
              onChange={(e) => set({ weekdays: [e.target.value] })}
            >
              {WEEKDAYS.map(([day, label]) => (
                <option key={day} value={day}>
                  星期{label}
                </option>
              ))}
            </select>
          </div>
        </div>
      )}
    </fieldset>
  );
}

// ------------------------------------------------------------ 工作

function LastRun({ item, timezone }: { item: RunItem | null; timezone: string | null }) {
  if (!item) return <span className="hint">—</span>;
  return (
    <span title={item.detail} className={item.status === "ok" ? "run-ok" : "run-failed"}>
      {item.status === "ok" ? "成功" : "失敗"} {when(item.finished, timezone)}
    </span>
  );
}

function TaskState({ suspended, failures, problem }: { suspended: boolean; failures: number; problem: string | null }) {
  if (suspended) return <span className="warn-text">暫停{failures > 0 ? `（連續失敗 ${failures} 次）` : ""}</span>;
  if (problem) return <span className="error">{problem}</span>;
  if (failures > 0) return <span className="warn-text">連續失敗 {failures} 次</span>;
  return <span>正常</span>;
}

export type TaskTab = "extracts" | "subscriptions" | "alerts";
export const TASK_TABS: [TaskTab, string][] = [
  ["extracts", "萃取更新"],
  ["subscriptions", "訂閱"],
  ["alerts", "資料警示"],
];

type RunNow = (jobs: { job: string; name: string }[]) => void;

/** 工作：萃取更新、訂閱、資料警示各一個分頁（照 Tableau Server 的 Tasks 頁）。 */
function TasksTab({
  data,
  sub,
  go,
  run,
  showRuns,
}: {
  data: ScheduleOverview;
  sub: TaskTab;
  go: (to: string) => void;
  run: Run;
  showRuns: (job: string) => void;
}) {
  const [alerts, setAlerts] = useState<number | null>(null);
  useEffect(() => {
    alertApi
      .all()
      .then((loaded) => setAlerts(loaded.alerts.length))
      .catch(() => setAlerts(null));
  }, []);
  const counts: Record<TaskTab, number | null> = {
    extracts: data.extract_tasks.length,
    subscriptions: data.subscriptions.length,
    alerts,
  };
  const runNow: RunNow = (jobs) =>
    void run(
      () =>
        forEach(
          jobs,
          (j) => j.name,
          (j) => scheduleApi.run(j.job),
        ),
      `已${jobs.length > 1 ? `把 ${jobs.length} 個工作` : ""}排入佇列${
        data.scheduler.running ? "，排程器會在幾秒內執行" : "；排程器沒有在執行，啟動後才會執行"
      }`,
    );
  return (
    <>
      <nav className="tabs underline" aria-label="工作的類型">
        {TASK_TABS.map(([key, label]) => (
          <button
            key={key}
            type="button"
            className={key === sub ? "active" : ""}
            aria-current={key === sub ? "page" : undefined}
            onClick={() => go(`/admin/tasks/${key}`)}
          >
            {label}
            {counts[key] !== null && <span className="tab-count">{counts[key]}</span>}
          </button>
        ))}
      </nav>
      <section className="admin-section">
        <SchedulerBanner data={data} />
        {sub === "extracts" && <ExtractTasks data={data} run={run} runNow={runNow} showRuns={showRuns} />}
        {sub === "subscriptions" && <SubscriptionTasks data={data} run={run} runNow={runNow} showRuns={showRuns} />}
        {sub === "alerts" && (
          <>
            <p className="hint">
              使用者在檢視器的「警示」中建立；萃取更新後檢查（Live 連線每小時檢查），每位收件人以自己看得到的資料判斷。
            </p>
            <AlertsTable admin timezone={data.timezone} run={run} showRuns={showRuns} onCount={setAlerts} />
          </>
        )}
      </section>
    </>
  );
}

function ExtractTasks({
  data,
  run,
  runNow,
  showRuns,
}: {
  data: ScheduleOverview;
  run: Run;
  runNow: RunNow;
  showRuns: (job: string) => void;
}) {
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState<ExtractTaskItem | null>(null);
  const [removing, setRemoving] = useState<ExtractTaskItem[] | null>(null);
  const [changing, setChanging] = useState<{ what: TaskChange; tasks: ExtractTaskItem[] } | null>(null);
  const tz = data.timezone;
  const name = (task: ExtractTaskItem) => task.targets.join("、") || task.label;
  const sort = useSort(
    data.extract_tasks,
    {
      name,
      schedule: (t) => t.schedule_name ?? t.schedule,
      refresh: (t) => (t.refresh === "incremental" ? "增量" : "完整"),
      priority: (t) => t.priority,
      last: (t) => t.last_run?.started,
      next: (t) => (t.suspended ? null : t.next_run),
    },
    "name",
  );
  const selection = useSelection(sort.rows.map((t) => t.id));
  const chosen = sort.rows.filter((t) => selection.has(t.id));
  const runnable = (task: ExtractTaskItem) => !task.problem || task.suspended;
  const suspend = (tasks: ExtractTaskItem[], suspended: boolean) =>
    void run(
      () =>
        forEach(
          tasks.filter((t) => t.suspended !== suspended),
          name,
          (t) => scheduleApi.updateTask(t.id, { suspended }),
        ),
      suspended ? "已暫停" : "已繼續",
    );
  const actions = (tasks: ExtractTaskItem[], single: boolean): MenuItem[] => [
    {
      label: "立即執行",
      disabled: !tasks.some(runnable),
      onSelect: () => runNow(tasks.filter(runnable).map((t) => ({ job: t.job, name: name(t) }))),
    },
    ...(single ? [{ label: "修改…", onSelect: () => setEditing(tasks[0]) }] : []),
    { label: "變更排程…", onSelect: () => setChanging({ what: "schedule", tasks }) },
    { label: "變更優先順序…", onSelect: () => setChanging({ what: "priority", tasks }) },
    { label: "變更更新類型…", onSelect: () => setChanging({ what: "refresh", tasks }) },
    ...(!single || !tasks[0].suspended
      ? [{ label: "暫停", disabled: tasks.every((t) => t.suspended), onSelect: () => suspend(tasks, true) }]
      : []),
    ...(!single || tasks[0].suspended
      ? [{ label: "繼續", disabled: tasks.every((t) => !t.suspended), onSelect: () => suspend(tasks, false) }]
      : []),
    ...(single ? [{ label: "紀錄", onSelect: () => showRuns(tasks[0].job) }] : []),
    { label: "刪除…", danger: true, onSelect: () => setRemoving(tasks) },
  ];
  return (
    <>
      <div className="admin-actions">
        <button
          type="button"
          className="primary"
          disabled={!data.schedules.some((s) => s.kind !== "Subscription")}
          onClick={() => setAdding(true)}
        >
          新增萃取更新
        </button>
        <SelectionActions selection={selection} items={actions(chosen, false)} />
      </div>
      <p className="hint">連續失敗 {data.suspend_after} 次的工作會暫停，並寄信給報表的擁有者。</p>
      <table className="admin-table">
        <thead>
          <tr>
            <SelectAll selection={selection} />
            <SortHeader sort={sort} column="name">
              名稱
            </SortHeader>
            <th className="row-actions">動作</th>
            <SortHeader sort={sort} column="schedule">
              排程
            </SortHeader>
            <SortHeader sort={sort} column="refresh">
              更新類型
            </SortHeader>
            <SortHeader sort={sort} column="priority">
              優先順序
            </SortHeader>
            <SortHeader sort={sort} column="last">
              上次執行
            </SortHeader>
            <SortHeader sort={sort} column="next">
              下次執行
            </SortHeader>
            <th>狀態</th>
          </tr>
        </thead>
        <tbody>
          {sort.rows.map((task) => (
            <tr key={task.id} data-task={task.id} className={selection.has(task.id) ? "selected" : ""}>
              <SelectRow selection={selection} id={task.id} name={name(task)} />
              {/* 對象是伺服器上的資料源（pds:<資料源>）時是資料源的圖示 */}
              <NameCell
                icon={
                  <Icon
                    name={task.reports.some((r) => !r.startsWith("pds:")) || task.report ? "workbook" : "datasource"}
                  />
                }
              >
                {name(task)}
              </NameCell>
              <RowActions name={name(task)} items={actions([task], true)} />
              <td>{task.schedule_name ?? task.schedule}</td>
              <td>{task.refresh === "incremental" ? "增量" : "完整"}</td>
              <td>{task.priority ?? <span className="hint">同排程</span>}</td>
              <td>
                <LastRun item={task.last_run} timezone={tz} />
              </td>
              <td>{task.suspended ? "—" : when(task.next_run, tz)}</td>
              <td>
                <TaskState suspended={task.suspended} failures={task.consecutive_failures} problem={task.problem} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.extract_tasks.length === 0 && <p className="hint">沒有萃取更新工作。</p>}
      {adding && <NewTaskDialog data={data} onClose={() => setAdding(false)} run={run} />}
      {editing && <EditTaskDialog data={data} task={editing} onClose={() => setEditing(null)} run={run} />}
      {changing && (
        <ChangeTasksDialog
          what={changing.what}
          count={changing.tasks.length}
          initial={changing.tasks[0]}
          schedules={data.schedules.filter((s) => s.kind !== "Subscription")}
          onClose={() => setChanging(null)}
          onSave={(body) =>
            run(() => forEach(changing.tasks, name, (t) => scheduleApi.updateTask(t.id, body)), "已更新萃取更新")
          }
        />
      )}
      {removing && (
        <ConfirmDialog
          title={removing.length === 1 ? "刪除萃取更新工作" : `刪除 ${removing.length} 個萃取更新工作`}
          message={`刪除「${removing.map(name).join("、")}」的萃取更新工作？`}
          onClose={() => setRemoving(null)}
          onConfirm={() =>
            run(
              () => forEach(removing, name, (t) => scheduleApi.deleteTask(t.id)),
              removing.length > 1 ? `已刪除 ${removing.length} 個萃取更新工作` : "已刪除萃取更新工作",
            )
          }
        />
      )}
    </>
  );
}

type TaskChange = "schedule" | "priority" | "refresh";

/** 「動作」選單裡一次改多個萃取更新工作的一個設定：排程、優先順序或更新類型。 */
function ChangeTasksDialog({
  what,
  count,
  initial,
  schedules,
  onClose,
  onSave,
}: {
  what: TaskChange;
  count: number;
  initial: ExtractTaskItem;
  schedules: ScheduleItem[];
  onClose: () => void;
  onSave: (body: Record<string, unknown>) => Promise<boolean>;
}) {
  const [schedule, setSchedule] = useState(initial.schedule);
  const [priority, setPriority] = useState<number | null>(initial.priority);
  const [refresh, setRefresh] = useState(initial.refresh);
  const title = { schedule: "變更排程", priority: "變更優先順序", refresh: "變更更新類型" }[what];
  const body = { schedule: { schedule }, priority: { priority }, refresh: { refresh } }[what];
  return (
    <Modal title={count > 1 ? `${title}（${count} 個工作）` : title} onClose={onClose}>
      {what === "schedule" && (
        <label className="admin-field">
          排程
          <select autoFocus value={schedule} onChange={(e) => setSchedule(e.target.value)}>
            {schedules.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name}（{s.description ?? "無法辨識"}）
              </option>
            ))}
          </select>
        </label>
      )}
      {what === "priority" && (
        <label className="admin-field">
          優先順序（1 最先，100 最後；空白時用排程的）
          <input
            autoFocus
            type="number"
            min={1}
            max={100}
            value={priority ?? ""}
            onChange={(e) => setPriority(e.target.value ? Number(e.target.value) : null)}
          />
        </label>
      )}
      {what === "refresh" && (
        <label className="admin-field">
          更新類型
          <select autoFocus value={refresh} onChange={(e) => setRefresh(e.target.value as "full" | "incremental")}>
            <option value="full">完整更新</option>
            <option value="incremental">增量更新</option>
          </select>
        </label>
      )}
      <div className="dialog-actions">
        <button type="button" className="primary" onClick={() => void onSave(body).then((ok) => ok && onClose())}>
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function SubscriptionTasks({
  data,
  run,
  runNow,
  showRuns,
}: {
  data: ScheduleOverview;
  run: Run;
  runNow: RunNow;
  showRuns: (job: string) => void;
}) {
  const [editing, setEditing] = useState<SubscriptionItem | null>(null);
  const [removing, setRemoving] = useState<SubscriptionItem[] | null>(null);
  const [moving, setMoving] = useState<SubscriptionItem[] | null>(null);
  const tz = data.timezone;
  const schedules = data.schedules.filter((s) => s.kind !== "Extract");
  const name = (sub: SubscriptionItem) => `${sub.user}：${sub.subject}`;
  const sort = useSort(
    data.subscriptions,
    {
      subject: (s) => s.subject,
      user: (s) => s.user,
      content: (s) => `${s.report_name ?? ""}／${s.view ?? ""}`,
      schedule: (s) => s.schedule_name ?? s.schedule,
      last: (s) => s.last_run?.started,
      next: (s) => (s.suspended ? null : s.next_run),
    },
    "subject",
  );
  const selection = useSelection(sort.rows.map((s) => s.id));
  const chosen = sort.rows.filter((s) => selection.has(s.id));
  const runnable = (sub: SubscriptionItem) => !sub.problem || sub.suspended;
  const suspend = (subs: SubscriptionItem[], suspended: boolean) =>
    void run(
      () =>
        forEach(
          subs.filter((s) => s.suspended !== suspended),
          name,
          (s) => scheduleApi.updateSubscription(s.id, { suspended }),
        ),
      suspended ? "已暫停" : "已繼續",
    );
  const actions = (subs: SubscriptionItem[], single: boolean): MenuItem[] => [
    {
      label: "立即寄送",
      disabled: !subs.some(runnable),
      onSelect: () => runNow(subs.filter(runnable).map((s) => ({ job: s.job, name: name(s) }))),
    },
    ...(single ? [{ label: "修改…", onSelect: () => setEditing(subs[0]) }] : []),
    { label: "變更排程…", onSelect: () => setMoving(subs) },
    ...(!single || !subs[0].suspended
      ? [{ label: "暫停", disabled: subs.every((s) => s.suspended), onSelect: () => suspend(subs, true) }]
      : []),
    ...(!single || subs[0].suspended
      ? [{ label: "繼續", disabled: subs.every((s) => !s.suspended), onSelect: () => suspend(subs, false) }]
      : []),
    ...(single ? [{ label: "紀錄", onSelect: () => showRuns(subs[0].job) }] : []),
    { label: "取消訂閱…", danger: true, onSelect: () => setRemoving(subs) },
  ];
  return (
    <>
      <div className="admin-actions">
        <SelectionActions selection={selection} items={actions(chosen, false)} />
      </div>
      <p className="hint">
        使用者在檢視器的「訂閱」中訂閱；連續失敗 {data.suspend_after} 次的訂閱會暫停，並寄信給訂閱者。
      </p>
      <table className="admin-table">
        <thead>
          <tr>
            <SelectAll selection={selection} />
            <SortHeader sort={sort} column="subject">
              主旨
            </SortHeader>
            <th className="row-actions">動作</th>
            <SortHeader sort={sort} column="user">
              訂閱者
            </SortHeader>
            <SortHeader sort={sort} column="content">
              內容
            </SortHeader>
            <SortHeader sort={sort} column="schedule">
              排程
            </SortHeader>
            <SortHeader sort={sort} column="last">
              上次寄送
            </SortHeader>
            <SortHeader sort={sort} column="next">
              下次寄送
            </SortHeader>
            <th>狀態</th>
          </tr>
        </thead>
        <tbody>
          {sort.rows.map((sub) => (
            <tr key={sub.id} data-subscription={sub.id} className={selection.has(sub.id) ? "selected" : ""}>
              <SelectRow selection={selection} id={sub.id} name={name(sub)} />
              <NameCell icon={<Icon name="mail" />}>{sub.subject}</NameCell>
              <RowActions name={name(sub)} items={actions([sub], true)} />
              <td>{sub.user}</td>
              <td>
                {sub.report_name ?? "—"}
                {sub.view ? `／${sub.view}` : "（整份報表）"}
              </td>
              <td>{sub.schedule_name ?? sub.schedule}</td>
              <td>
                <LastRun item={sub.last_run} timezone={tz} />
              </td>
              <td>{sub.suspended ? "—" : when(sub.next_run, tz)}</td>
              <td>
                <TaskState
                  suspended={sub.suspended}
                  failures={sub.consecutive_failures}
                  problem={sub.suspended ? null : sub.problem}
                />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.subscriptions.length === 0 && <p className="hint">沒有訂閱。</p>}
      {editing && (
        <SubscriptionDialog schedules={schedules} subscription={editing} onClose={() => setEditing(null)} run={run} />
      )}
      {moving && (
        <Modal
          title={moving.length > 1 ? `變更排程（${moving.length} 個訂閱）` : "變更排程"}
          onClose={() => setMoving(null)}
        >
          <ScheduleChoice
            schedules={schedules}
            initial={moving[0].schedule}
            onClose={() => setMoving(null)}
            onSave={(schedule) =>
              run(() => forEach(moving, name, (s) => scheduleApi.updateSubscription(s.id, { schedule })), "已更新訂閱")
            }
          />
        </Modal>
      )}
      {removing && (
        <ConfirmDialog
          title={removing.length === 1 ? "取消訂閱" : `取消 ${removing.length} 個訂閱`}
          confirm="取消訂閱"
          message={`取消${removing.map((s) => ` ${s.user} 的「${s.subject}」`).join("、")}這${
            removing.length > 1 ? `${removing.length} 個` : "個"
          }訂閱？`}
          onClose={() => setRemoving(null)}
          onConfirm={() =>
            run(
              () => forEach(removing, name, (s) => scheduleApi.unsubscribe(s.id)),
              removing.length > 1 ? `已取消 ${removing.length} 個訂閱` : "已取消訂閱",
            )
          }
        />
      )}
    </>
  );
}

function ScheduleChoice({
  schedules,
  initial,
  onClose,
  onSave,
}: {
  schedules: ScheduleItem[];
  initial: string;
  onClose: () => void;
  onSave: (schedule: string) => Promise<boolean>;
}) {
  const [schedule, setSchedule] = useState(initial);
  return (
    <>
      <label className="admin-field">
        排程
        <select autoFocus value={schedule} onChange={(e) => setSchedule(e.target.value)}>
          {schedules.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}（{s.description ?? "無法辨識"}）
            </option>
          ))}
        </select>
      </label>
      <div className="dialog-actions">
        <button type="button" className="primary" onClick={() => void onSave(schedule).then((ok) => ok && onClose())}>
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </>
  );
}

function NewTaskDialog({ data, onClose, run }: { data: ScheduleOverview; onClose: () => void; run: Run }) {
  const reports = data.reports.filter((r) => r.datasources.length > 0);
  const schedules = data.schedules.filter((s) => s.kind !== "Subscription");
  const [report, setReport] = useState(reports[0]?.id ?? "");
  const [schedule, setSchedule] = useState(schedules[0]?.id ?? "");
  const [refresh, setRefresh] = useState("full");
  const chosen = reports.find((r) => r.id === report);
  return (
    <Modal title="新增萃取更新" onClose={onClose}>
      {reports.length === 0 ? (
        <p className="hint">沒有萃取型資料源的報表。</p>
      ) : (
        <>
          <label className="admin-field">
            報表
            <select value={report} onChange={(e) => setReport(e.target.value)}>
              {reports.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.name}
                  {r.published ? "" : "（fixtures）"}
                </option>
              ))}
            </select>
          </label>
          {chosen && <p className="hint">更新的資料源：{chosen.datasources.map((d) => d.caption).join("、")}</p>}
          <label className="admin-field">
            排程
            <select value={schedule} onChange={(e) => setSchedule(e.target.value)}>
              {schedules.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}（{s.description ?? "無法辨識"}）
                </option>
              ))}
            </select>
          </label>
          <label className="admin-field">
            更新方式
            <select value={refresh} onChange={(e) => setRefresh(e.target.value)}>
              <option value="full">完整更新</option>
              <option value="incremental">增量更新</option>
            </select>
          </label>
        </>
      )}
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          disabled={!report || !schedule}
          onClick={() =>
            void run(() => scheduleApi.createTask({ report, schedule, refresh }), "已新增萃取更新").then(
              (ok) => ok && onClose(),
            )
          }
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

function EditTaskDialog({
  data,
  task,
  onClose,
  run,
}: {
  data: ScheduleOverview;
  task: ExtractTaskItem;
  onClose: () => void;
  run: Run;
}) {
  const schedules = data.schedules.filter((s) => s.kind !== "Subscription");
  const [schedule, setSchedule] = useState(task.schedule);
  const [refresh, setRefresh] = useState(task.refresh);
  const [priority, setPriority] = useState<number | null>(task.priority);
  return (
    <Modal title={`萃取更新「${task.targets.join("、") || task.label}」`} onClose={onClose}>
      <label className="admin-field">
        排程
        <select value={schedule} onChange={(e) => setSchedule(e.target.value)}>
          {schedules.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}（{s.description ?? "無法辨識"}）
            </option>
          ))}
        </select>
      </label>
      <label className="admin-field">
        更新方式
        <select value={refresh} onChange={(e) => setRefresh(e.target.value as "full" | "incremental")}>
          <option value="full">完整更新</option>
          <option value="incremental">增量更新</option>
        </select>
      </label>
      <label className="admin-field">
        優先順序（空白時用排程的）
        <input
          type="number"
          min={1}
          max={100}
          value={priority ?? ""}
          onChange={(e) => setPriority(e.target.value ? Number(e.target.value) : null)}
        />
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() =>
            void run(() => scheduleApi.updateTask(task.id, { schedule, refresh, priority }), "已更新萃取更新").then(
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

/** 修改訂閱：主旨、排程、格式（管理員與「我的訂閱」共用）。 */
export function SubscriptionDialog({
  schedules,
  subscription,
  onClose,
  run,
}: {
  schedules: ScheduleItem[];
  subscription: SubscriptionItem;
  onClose: () => void;
  run: Run;
}) {
  const [subject, setSubject] = useState(subscription.subject);
  const [schedule, setSchedule] = useState(subscription.schedule);
  const [format, setFormat] = useState(
    subscription.attach_image && subscription.attach_pdf ? "both" : subscription.attach_pdf ? "pdf" : "image",
  );
  const [skipEmpty, setSkipEmpty] = useState(!subscription.send_if_view_empty);
  return (
    <Modal title={`訂閱「${subscription.subject}」`} onClose={onClose}>
      <label className="admin-field">
        主旨
        <input value={subject} onChange={(e) => setSubject(e.target.value)} />
      </label>
      <label className="admin-field">
        排程
        <select value={schedule} onChange={(e) => setSchedule(e.target.value)}>
          {schedules.map((s) => (
            <option key={s.id} value={s.id}>
              {s.name}（{s.description ?? "無法辨識"}）
            </option>
          ))}
        </select>
      </label>
      <label className="admin-field">
        格式
        <select value={format} onChange={(e) => setFormat(e.target.value)}>
          <option value="image">圖片</option>
          <option value="pdf">PDF</option>
          <option value="both">圖片與 PDF</option>
        </select>
      </label>
      <label>
        <input type="checkbox" checked={skipEmpty} onChange={(e) => setSkipEmpty(e.target.checked)} /> view
        沒有資料時不寄送
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() =>
            void run(
              () =>
                scheduleApi.updateSubscription(subscription.id, {
                  subject,
                  schedule,
                  attach_image: format !== "pdf",
                  attach_pdf: format !== "image",
                  send_if_view_empty: !skipEmpty,
                }),
              "已更新訂閱",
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

// ------------------------------------------------------------ 作業

const JOB_KINDS: [string, string][] = [
  ["extract", "萃取更新"],
  ["subscription", "訂閱"],
  ["alert", "資料警示"],
];
const JOB_SORTS: [string, string][] = [
  ["started:desc", "開始時間（新到舊）"],
  ["started:asc", "開始時間（舊到新）"],
  ["run:desc", "執行時間（長到短）"],
  ["queue:desc", "等候時間（長到短）"],
];

function seconds(from: string, to: string): number | null {
  const span = (Date.parse(to) - Date.parse(from)) / 1000;
  return Number.isFinite(span) ? Math.max(0, span) : null;
}

function span(value: number | null): string {
  if (value === null) return "—";
  if (value < 60) return `${Math.round(value)} 秒`;
  return `${(value / 60).toFixed(1)} 分`;
}

/**
 * 作業（Tableau Server 的 Jobs 頁）：排程器執行過的萃取更新、訂閱與資料警示的檢查。上面是完成與失敗的數量，
 * 右上的篩選按鈕打開篩選面板（工作、狀態、工作類型），欄名與「排序依據」都可以排序。
 */
export function JobsTab({ data, job, setJob }: { data: ScheduleOverview; job: string; setJob: (job: string) => void }) {
  const [runs, setRuns] = useState<RunItem[] | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [error, setError] = useState<string | null>(null);
  // 站台狀態頁的「萃取的背景工作」「非萃取的背景工作」帶著 ?type= 過來
  const [kind, setKind] = useState(() => {
    const asked = new URLSearchParams(window.location.search).get("type") ?? "";
    return asked === "other" || JOB_KINDS.some(([key]) => key === asked) ? asked : "";
  });
  const [status, setStatus] = useState("");
  const [filtering, setFiltering] = useState(job !== "" || kind !== "");
  const load = useCallback(() => {
    scheduleApi
      .runs(job || undefined)
      .then((loaded) => {
        setRuns(loaded);
        setError(null);
      })
      .catch((e: Error) => setError(e.message));
    // 警示的名稱只用來顯示：讀不到時紀錄照樣列出
    alertApi
      .all()
      .then((loaded) => setAlerts(loaded.alerts))
      .catch(() => setAlerts([]));
  }, [job]);
  useEffect(load, [load]);
  const labels = new Map<string, string>([
    ...data.extract_tasks.map((t): [string, string] => [t.job, `萃取更新：${t.targets.join("、") || t.label}`]),
    ...data.subscriptions.map((s): [string, string] => [s.job, `訂閱「${s.subject}」：${s.user}`]),
    ...alerts.map((a): [string, string] => [
      `alert:${a.id}`,
      `資料警示「${a.subject || a.description}」：${a.report_name ?? a.report}`,
    ]),
  ]);
  const kindOf = (id: string) => id.split(":", 1)[0];
  const kindName = (id: string) => JOB_KINDS.find(([key]) => key === kindOf(id))?.[1] ?? "工作";
  /** 立即重新整理（沒有排程、只執行一次的萃取更新）：id 是 extract:now:<更新方式>:<報表或 pds:資料源>。 */
  const once = (id: string) => {
    const found = /^extract:now:(full|incremental):(.+)$/.exec(id);
    if (!found) return null;
    const name = data.reports.find((r) => r.id === found[2])?.name ?? found[2];
    return `萃取更新：${name}（立即重新整理，${found[1] === "incremental" ? "增量" : "完整"}）`;
  };
  /** 清單上的名稱；工作已經刪除時只知道類型。 */
  const label = (id: string) => labels.get(id) ?? once(id) ?? `${kindName(id)}（已經刪除）`;
  /** 名稱去掉前面的類型（類型另外有一欄）。 */
  const subject = (id: string) => label(id).replace(/^(萃取更新：|訂閱|資料警示)/, "");
  const listed = (runs ?? []).filter(
    (item) => !kind || (kind === "other" ? kindOf(item.job) !== "extract" : kindOf(item.job) === kind),
  );
  const failed = listed.filter((item) => item.status !== "ok").length;
  const sort = useSort(
    listed.filter((item) => !status || (status === "ok") === (item.status === "ok")),
    {
      status: (item) => (item.status === "ok" ? "完成" : "失敗"),
      kind: (item) => kindName(item.job),
      name: (item) => subject(item.job),
      trigger: (item) => (item.trigger === "manual" ? "立即執行" : "排程"),
      started: (item) => item.started,
      run: (item) => seconds(item.started, item.finished),
      queue: (item) => seconds(item.due, item.started),
    },
    "started",
    true,
  );
  const sorting = `${sort.column}:${sort.descending ? "desc" : "asc"}`;
  return (
    <section className="admin-section">
      <p className="job-summary">
        <span data-count="failed">
          失敗的作業：<strong>{failed}</strong>
        </span>
        <span data-count="ok">
          完成的作業：<strong>{listed.length - failed}</strong>
        </span>
        <span data-count="queued">
          排隊中：<strong>{data.scheduler.queued.length}</strong>
        </span>
      </p>
      <div className="admin-actions">
        <button type="button" className="text-button" onClick={load}>
          重新整理
        </button>
        <span className="admin-filters">
          <label className="sort-by">
            排序依據
            <select
              aria-label="排序依據"
              value={sorting}
              onChange={(e) => {
                const [column, direction] = e.target.value.split(":");
                sort.set(column, direction === "desc");
              }}
            >
              {!JOB_SORTS.some(([key]) => key === sorting) && <option value={sorting}>欄名</option>}
              {JOB_SORTS.map(([key, text]) => (
                <option key={key} value={key}>
                  {text}
                </option>
              ))}
            </select>
          </label>
          <FilterButton
            open={filtering}
            active={job !== "" || kind !== "" || status !== ""}
            onToggle={() => setFiltering(!filtering)}
          />
        </span>
      </div>
      {error && <p className="error">{error}</p>}
      <FilterLayout
        open={filtering}
        panel={
          <>
            <label>
              工作
              <select aria-label="工作" value={job} onChange={(e) => setJob(e.target.value)}>
                <option value="">任何工作</option>
                {job && !labels.has(job) && <option value={job}>{label(job)}</option>}
                {[...labels].map(([id, text]) => (
                  <option key={id} value={id}>
                    {text}
                  </option>
                ))}
              </select>
            </label>
            <h3>進階篩選</h3>
            <label>
              狀態
              <select aria-label="狀態" value={status} onChange={(e) => setStatus(e.target.value)}>
                <option value="">任何狀態</option>
                <option value="ok">完成</option>
                <option value="failed">失敗</option>
              </select>
            </label>
            <label>
              工作類型
              <select aria-label="工作的類型" value={kind} onChange={(e) => setKind(e.target.value)}>
                <option value="">任何類型</option>
                {JOB_KINDS.map(([key, text]) => (
                  <option key={key} value={key}>
                    {text}
                  </option>
                ))}
                <option value="other">非萃取（訂閱與資料警示）</option>
              </select>
            </label>
          </>
        }
      >
        {runs && (
          <table className="admin-table">
            <thead>
              <tr>
                <SortHeader sort={sort} column="status">
                  狀態
                </SortHeader>
                <SortHeader sort={sort} column="kind">
                  工作類型
                </SortHeader>
                <SortHeader sort={sort} column="name">
                  工作
                </SortHeader>
                <SortHeader sort={sort} column="trigger">
                  觸發
                </SortHeader>
                <SortHeader sort={sort} column="started">
                  開始時間
                </SortHeader>
                <SortHeader sort={sort} column="run">
                  執行時間
                </SortHeader>
                <SortHeader sort={sort} column="queue">
                  等候時間
                </SortHeader>
                <th>說明</th>
              </tr>
            </thead>
            <tbody>
              {sort.rows.map((item, index) => (
                <tr key={index} data-run={item.job} data-status={item.status}>
                  <td className={`nowrap ${item.status === "ok" ? "run-ok" : "run-failed"}`}>
                    <span className="job-status" aria-hidden="true">
                      {item.status === "ok" ? "✓" : "✕"}
                    </span>
                    {item.status === "ok" ? "完成" : "失敗"}
                  </td>
                  <td className="nowrap">{kindName(item.job)}</td>
                  <td title={label(item.job)}>{subject(item.job)}</td>
                  <td className="nowrap">
                    {item.trigger === "manual" ? `立即執行（${item.requested_by ?? "—"}）` : "排程"}
                  </td>
                  <td className="nowrap">{when(item.started, data.timezone)}</td>
                  <td className="nowrap">{span(seconds(item.started, item.finished))}</td>
                  <td className="nowrap">{span(seconds(item.due, item.started))}</td>
                  <td className="run-detail">{item.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {runs && sort.rows.length === 0 && (
          <p className="hint">{runs.length === 0 ? "還沒有執行過的作業。" : "沒有符合的作業。"}</p>
        )}
        {runs && runs.length >= 200 && <p className="hint">只列出最近的 200 筆。</p>}
      </FilterLayout>
    </section>
  );
}

// ------------------------------------------------------------ 設定

/** 設定（Tableau Server 的站台設定頁）：站台的來源、排程的時區、同時執行的上限與排程器的狀態。 */
function SettingsTab({
  data,
  run,
  source,
  updated,
}: {
  data: ScheduleOverview;
  run: Run;
  source: string;
  updated: string;
}) {
  return (
    <section className="admin-section settings">
      <h2>一般</h2>
      <dl className="settings-list">
        <dt>站台的來源</dt>
        <dd>{source || "—"}</dd>
        <dt>最後修改</dt>
        <dd>{updated || "—"}</dd>
        {data.source && (
          <>
            <dt>排程的來源</dt>
            <dd>匯入自 {data.source}</dd>
          </>
        )}
      </dl>
      <h2>排程與背景工作</h2>
      <h3>萃取更新與訂閱的時區</h3>
      <TimezoneRow data={data} run={run} />
      <h3>同時執行的工作數</h3>
      <WorkersRow data={data} run={run} />
      <h3>排程器</h3>
      <SchedulerBanner data={data} />
    </section>
  );
}

/** 站台管理中排程相關的頁面（排程、工作、作業、設定）：共用排程資料與作業頁選的工作。 */
export function ScheduleTabs({
  tab,
  sub = "extracts",
  go,
  notify,
  onCount,
  source = "",
  updated = "",
}: {
  tab: "schedules" | "tasks" | "jobs" | "settings";
  sub?: TaskTab;
  go: (to: string) => void;
  notify: (notice: string | null, error: string | null) => void;
  onCount?: (schedules: number) => void;
  source?: string;
  updated?: string;
}) {
  const { data, error, reload } = useSchedules();
  const [job, setJob] = useState("");
  const count = data?.schedules.length;
  useEffect(() => {
    if (count !== undefined) onCount?.(count);
  }, [count, onCount]);
  const run: Run = useCallback(
    async (work, done) => {
      try {
        const result = (await work()) as { warning?: string } | undefined;
        notify(result?.warning ?? done ?? null, null);
        reload();
        return true;
      } catch (e) {
        notify(null, (e as Error).message);
        // 一次改多個時前面幾個可能已經改了：清單照樣重新讀取
        reload();
        return false;
      }
    },
    [notify, reload],
  );
  if (error) return <p className="error">{error}</p>;
  if (!data) return <p>載入中…</p>;
  if (tab === "schedules") return <SchedulesTab data={data} run={run} />;
  if (tab === "settings") return <SettingsTab data={data} run={run} source={source} updated={updated} />;
  if (tab === "tasks")
    return (
      <TasksTab
        data={data}
        sub={sub}
        go={go}
        run={run}
        showRuns={(id) => {
          setJob(id);
          go("/admin/jobs");
        }}
      />
    );
  return <JobsTab data={data} job={job} setJob={setJob} />;
}
