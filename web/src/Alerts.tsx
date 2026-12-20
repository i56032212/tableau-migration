import { useCallback, useEffect, useState } from "react";
import {
  forEach,
  Icon,
  type MenuItem,
  NameCell,
  RowActions,
  SelectAll,
  SelectionActions,
  SelectRow,
  useSelection,
} from "./adminList";
import { ConfirmDialog } from "./dialogs";
import { alertApi, type AlertItem, type AlertOptions, when } from "./schedules";
import { Modal } from "./Server";
import { stateFor, type ViewState } from "./state";
import type { IR } from "./types";

// 資料警示（與 Tableau 的 data-driven alert 相同）：工具列的「警示」與警示清單

function numberText(value: number): string {
  return Number.isInteger(value)
    ? value.toLocaleString("en-US")
    : value.toLocaleString("en-US", { maximumFractionDigits: 2 });
}

/** 工具列的「警示」：選擇工作表的量值、條件與門檻。 */
export function AlertButton({
  workbook,
  view,
  ir,
  sheets,
  state,
}: {
  workbook: string;
  view: string;
  ir: IR;
  sheets: { id: string; name: string }[];
  state: ViewState;
}) {
  const [open, setOpen] = useState(false);
  const [done, setDone] = useState<string | null>(null);
  if (sheets.length === 0) return null;
  return (
    <>
      <button type="button" onClick={() => setOpen(true)}>
        警示
      </button>
      {done && <span className="success">{done}</span>}
      {open && (
        <AlertDialog
          workbook={workbook}
          view={view}
          ir={ir}
          sheets={sheets}
          state={state}
          onClose={() => setOpen(false)}
          onDone={(message) => {
            setOpen(false);
            setDone(message);
          }}
        />
      )}
    </>
  );
}

function AlertDialog({
  workbook,
  view,
  ir,
  sheets,
  state,
  onClose,
  onDone,
}: {
  workbook: string;
  view: string;
  ir: IR;
  sheets: { id: string; name: string }[];
  state: ViewState;
  onClose: () => void;
  onDone: (message: string) => void;
}) {
  const [sheet, setSheet] = useState(sheets[0].id);
  const [options, setOptions] = useState<AlertOptions | null>(null);
  const [measure, setMeasure] = useState("");
  const [condition, setCondition] = useState("above");
  const [threshold, setThreshold] = useState("");
  const [frequency, setFrequency] = useState("data");
  const [subject, setSubject] = useState("");
  const [others, setOthers] = useState<string[]>([]);
  const [includeMe, setIncludeMe] = useState(true);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    setOptions(null);
    setError(null);
    alertApi
      .options(workbook, sheet, stateFor(ir, sheet, state))
      .then((loaded) => {
        setOptions(loaded);
        const first = loaded.measures[0];
        setMeasure(first?.key ?? "");
        setThreshold(first ? String(Math.round(first.max)) : "");
      })
      .catch((e: Error) => setError(e.message));
  }, [workbook, sheet, ir, state]);
  const chosen = options?.measures.find((m) => m.key === measure);
  const submit = () => {
    const value = Number(threshold);
    if (!Number.isFinite(value)) {
      setError("門檻要是數字");
      return;
    }
    const recipients = options?.can_add_others ? [...(includeMe ? [options.username] : []), ...others] : undefined;
    alertApi
      .create({
        report: workbook,
        view,
        worksheet: sheet,
        measure,
        condition,
        threshold: value,
        frequency,
        subject,
        recipients,
        state: stateFor(ir, sheet, state),
      })
      .then((created) => onDone(`已建立警示：${created.description}`))
      .catch((e: Error) => setError(e.message));
  };
  return (
    <Modal title="建立資料警示" onClose={onClose}>
      <div className="publish-form">
        {sheets.length > 1 && (
          <label>
            工作表
            <select aria-label="工作表" value={sheet} onChange={(e) => setSheet(e.target.value)}>
              {sheets.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.name}
                </option>
              ))}
            </select>
          </label>
        )}
        {!options && !error && <p>載入中…</p>}
        {options && options.measures.length === 0 && <p className="hint">這張工作表沒有可以設定警示的量值。</p>}
        {options && options.measures.length > 0 && (
          <>
            <label>
              量值
              <select
                aria-label="量值"
                value={measure}
                onChange={(e) => {
                  setMeasure(e.target.value);
                  const next = options.measures.find((m) => m.key === e.target.value);
                  if (next) setThreshold(String(Math.round(next.max)));
                }}
              >
                {options.measures.map((m) => (
                  <option key={m.key} value={m.key}>
                    {m.name}
                  </option>
                ))}
              </select>
            </label>
            {chosen && (
              <p className="hint">
                目前的範圍：{numberText(chosen.min)} – {numberText(chosen.max)}
              </p>
            )}
            <div className="row">
              <label>
                條件{" "}
                <select aria-label="條件" value={condition} onChange={(e) => setCondition(e.target.value)}>
                  {Object.entries(options.conditions).map(([key, label]) => (
                    <option key={key} value={key}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                門檻{" "}
                <input
                  aria-label="門檻"
                  inputMode="decimal"
                  value={threshold}
                  onChange={(e) => setThreshold(e.target.value)}
                />
              </label>
            </div>
            <label>
              寄送頻率
              <select aria-label="寄送頻率" value={frequency} onChange={(e) => setFrequency(e.target.value)}>
                {Object.entries(options.frequencies).map(([key, label]) => (
                  <option key={key} value={key}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              主旨（選填）
              <input aria-label="警示的主旨" value={subject} onChange={(e) => setSubject(e.target.value)} />
            </label>
            {options.can_add_others && (
              <fieldset>
                <legend>收件人</legend>
                <label className="inline">
                  <input type="checkbox" checked={includeMe} onChange={(e) => setIncludeMe(e.target.checked)} /> 我自己
                </label>
                <div className="checklist">
                  {options.users
                    .filter((u) => u !== options.username)
                    .map((name) => (
                      <label key={name}>
                        <input
                          type="checkbox"
                          checked={others.includes(name)}
                          onChange={(e) =>
                            setOthers(e.target.checked ? [...others, name] : others.filter((o) => o !== name))
                          }
                        />{" "}
                        {name}
                      </label>
                    ))}
                </div>
              </fieldset>
            )}
            {!options.email && !options.can_add_others && (
              <p className="error">你在站台中沒有 email，收不到警示；請站台管理員在使用者中加上 email。</p>
            )}
            <p className="hint">
              萃取更新後檢查（Live
              連線每小時檢查）；每位收件人以自己看得到的資料判斷，條件成立時寄信。篩選與參數為目前畫面上的。
            </p>
          </>
        )}
        {error && <p className="error">{error}</p>}
      </div>
      <div className="dialog-actions">
        <button type="button" className="primary" disabled={!measure || !threshold.trim()} onClick={submit}>
          建立
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

type Run = (work: () => Promise<unknown>, done?: string) => Promise<boolean>;

/** 警示的報表與 view：給人看的名稱（發布時的名稱），報表已經不在時才是網址裡的代號。 */
function alertTarget(alert: AlertItem): string {
  const report = alert.report_name ?? alert.report;
  return alert.view_name ? `${report}／${alert.view_name}` : report;
}

function AlertState({ alert }: { alert: AlertItem }) {
  if (alert.suspended)
    return (
      <span className="warn-text">
        暫停{alert.consecutive_failures ? `（連續失敗 ${alert.consecutive_failures} 次）` : ""}
      </span>
    );
  if (alert.consecutive_failures) return <span className="warn-text">連續失敗 {alert.consecutive_failures} 次</span>;
  return <>正常</>;
}

/** 警示清單：我的訂閱（admin 為 false）與站台管理的工作（admin 為 true：可以勾選，用「動作」一次處理）。 */
export function AlertsTable({
  admin,
  timezone,
  run,
  showRuns,
  onCount,
  version = 0,
}: {
  admin: boolean;
  timezone: string | null;
  run: Run;
  showRuns?: (job: string) => void;
  onCount?: (count: number) => void;
  version?: number;
}) {
  const [alerts, setAlerts] = useState<AlertItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<AlertItem[] | null>(null);
  const reload = useCallback(() => {
    (admin ? alertApi.all() : alertApi.mine())
      .then((data) => {
        setAlerts(data.alerts);
        onCount?.(data.alerts.length);
      })
      .catch((e: Error) => setError(e.message));
  }, [admin, onCount]);
  useEffect(reload, [reload, version]);
  const selection = useSelection((alerts ?? []).map((a) => a.id));
  const act = (work: () => Promise<unknown>, done: string) => void run(work, done).then(() => reload());
  const name = (alert: AlertItem) => alert.subject || alert.description;
  if (error) return <p className="error">{error}</p>;
  if (!alerts) return <p>載入中…</p>;
  if (alerts.length === 0)
    return <p className="hint">{admin ? "沒有資料警示。" : "沒有資料警示：在報表的工具列按「警示」。"}</p>;
  const check = (list: AlertItem[]) => {
    // 排程器有沒有在執行要等排入佇列的回應才知道：先在這裡記下，訊息由 notice 帶出去
    let running = true;
    const queued = `已${list.length > 1 ? `把 ${list.length} 個警示` : ""}排入佇列`;
    void run(async () => {
      await forEach(list, name, async (a) => {
        running = (await alertApi.check(a.id)).scheduler.running;
      });
      return { warning: `${queued}${running ? "，排程器會在幾秒內檢查" : "；排程器沒有在執行，啟動後才會檢查"}` };
    }, `${queued}，排程器會在幾秒內檢查`).then(() => reload());
  };
  const suspend = (list: AlertItem[], suspended: boolean) =>
    act(
      () =>
        forEach(
          list.filter((a) => a.suspended !== suspended),
          name,
          (a) => alertApi.update(a.id, { suspended }),
        ),
      suspended ? "已暫停" : "已繼續",
    );
  const actions = (list: AlertItem[], single: boolean): MenuItem[] => [
    { label: "立即檢查", onSelect: () => check(list) },
    ...(!single || !list[0].suspended
      ? [{ label: "暫停", disabled: list.every((a) => a.suspended), onSelect: () => suspend(list, true) }]
      : []),
    ...(!single || list[0].suspended
      ? [{ label: "繼續", disabled: list.every((a) => !a.suspended), onSelect: () => suspend(list, false) }]
      : []),
    ...(single && showRuns ? [{ label: "紀錄", onSelect: () => showRuns(`alert:${list[0].id}`) }] : []),
    { label: "刪除…", danger: true, onSelect: () => setRemoving(list) },
  ];
  return (
    <>
      {admin && (
        <div className="admin-actions">
          <SelectionActions
            selection={selection}
            items={actions(
              alerts.filter((a) => selection.has(a.id)),
              false,
            )}
          />
        </div>
      )}
      <table className="admin-table">
        <thead>
          <tr>
            {admin && <SelectAll selection={selection} />}
            <th>條件</th>
            {admin && <th className="row-actions">動作</th>}
            <th>報表</th>
            {admin && <th>擁有者</th>}
            <th>收件人</th>
            <th>頻率</th>
            <th>上次檢查</th>
            <th>狀態</th>
            {!admin && <th />}
          </tr>
        </thead>
        <tbody>
          {alerts.map((alert) => {
            const manage = admin || alert.mine;
            return (
              <tr key={alert.id} data-alert={alert.id} className={admin && selection.has(alert.id) ? "selected" : ""}>
                {admin && <SelectRow selection={selection} id={alert.id} name={name(alert)} />}
                {admin ? (
                  <NameCell icon={<Icon name="bell" />}>
                    {alert.subject ? `${alert.subject}（${alert.description}）` : alert.description}
                  </NameCell>
                ) : (
                  <td>{alert.subject ? `${alert.subject}（${alert.description}）` : alert.description}</td>
                )}
                {admin && <RowActions name={name(alert)} items={actions([alert], true)} />}
                <td>{alertTarget(alert)}</td>
                {admin && <td>{alert.owner}</td>}
                <td>{alert.recipients.join("、")}</td>
                <td>{alert.frequency_name}</td>
                <td>{when(alert.last_checked, timezone)}</td>
                <td>
                  <AlertState alert={alert} />
                </td>
                {!admin && (
                  <td className="actions">
                    {manage && (
                      <>
                        <button type="button" className="link" onClick={() => check([alert])}>
                          立即檢查
                        </button>
                        <button type="button" className="link" onClick={() => suspend([alert], !alert.suspended)}>
                          {alert.suspended ? "繼續" : "暫停"}
                        </button>
                      </>
                    )}
                    {!manage && (
                      <button
                        type="button"
                        className="link"
                        onClick={() => act(() => alertApi.leave(alert.id), "已不再收到這個警示")}
                      >
                        不再收到
                      </button>
                    )}
                    {manage && (
                      <button type="button" className="link danger-link" onClick={() => setRemoving([alert])}>
                        刪除
                      </button>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
      {removing && (
        <ConfirmDialog
          title={removing.length === 1 ? "刪除資料警示" : `刪除 ${removing.length} 個資料警示`}
          message={`刪除資料警示「${removing.map(name).join("、")}」？`}
          onClose={() => setRemoving(null)}
          onConfirm={() =>
            run(
              () => forEach(removing, name, (a) => alertApi.remove(a.id)),
              removing.length > 1 ? `已刪除 ${removing.length} 個資料警示` : "已刪除資料警示",
            ).then((ok) => (reload(), ok))
          }
        />
      )}
    </>
  );
}
