// 下載 PDF（Tableau Server 的 Download > PDF）：對話框選包含的範圍、縮放、紙張大小與方向，伺服器把檢視印成 PDF
// （tmig_service.pdf_export：以登入者的身分、帶著檢視器目前的狀態），瀏覽器直接下載，不經過列印對話框。
// 伺服器才有（/api/workbooks/{wb}/access 的 export_pdf）；桌面版與 Story 仍然走「頁面設定」與列印。

import { useState } from "react";
import { ApiError, errorText, UNAUTHORIZED_EVENT } from "./api";
import { Modal } from "./Server";
import type { ViewState } from "./state";
import type { IR } from "./types";

export type PdfScaling = "auto" | "width" | "height" | "percent";
export type PdfPaper = "A4" | "A3" | "A5" | "Letter" | "Legal" | "Tabloid";

export interface PdfOptions {
  paper: PdfPaper;
  orientation: "portrait" | "landscape";
  scaling: PdfScaling;
  percent: number;
}

const PAPERS: PdfPaper[] = ["A4", "A3", "A5", "Letter", "Legal", "Tabloid"];
const PERCENTS = [25, 50, 60, 75, 80, 90, 100, 200, 400];
const STORE = "tmig.pdf-download";
const DEFAULTS: PdfOptions = { paper: "A4", orientation: "portrait", scaling: "auto", percent: 100 };

/** 上一次下載選的紙張、方向與縮放（記在瀏覽器）。 */
export function loadPdfOptions(): PdfOptions {
  try {
    const stored = JSON.parse(window.localStorage.getItem(STORE) ?? "null") as Partial<PdfOptions> | null;
    const merged = { ...DEFAULTS, ...(stored ?? {}) };
    const valid =
      PAPERS.includes(merged.paper) &&
      (merged.orientation === "portrait" || merged.orientation === "landscape") &&
      ["auto", "width", "height", "percent"].includes(merged.scaling) &&
      PERCENTS.includes(merged.percent);
    return valid ? merged : DEFAULTS;
  } catch {
    return DEFAULTS;
  }
}

function storePdfOptions(options: PdfOptions): void {
  try {
    window.localStorage.setItem(STORE, JSON.stringify(options));
  } catch {
    // 不能用 localStorage 時只在這一次有效
  }
}

/** 請伺服器產生 PDF：views 是 dashboard 或工作表的 id（依序接成一份），state 是檢視器目前的狀態。 */
export async function requestPdf(
  workbook: string,
  views: string[],
  state: ViewState,
  options: PdfOptions,
): Promise<{ blob: Blob; name: string }> {
  const response = await fetch(`/api/workbooks/${encodeURIComponent(workbook)}/pdf`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ views, state, ...options }),
  });
  if (response.status === 401) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
  if (!response.ok) {
    let text = response.statusText;
    try {
      const body = await response.json();
      if (typeof body.detail === "string") text = body.detail;
    } catch {
      // 回應不是 JSON 時沿用狀態文字
    }
    throw new ApiError(response.status, text, text);
  }
  const disposition = response.headers.get("Content-Disposition") ?? "";
  const match = /filename\*=UTF-8''([^;]+)/.exec(disposition);
  return { blob: await response.blob(), name: match ? decodeURIComponent(match[1]) : "export.pdf" };
}

/** 產生並下載：回傳存下的檔名。 */
export async function downloadPdf(workbook: string, views: string[], state: ViewState, options: PdfOptions): Promise<string> {
  const { blob, name } = await requestPdf(workbook, views, state, options);
  const { saveFile } = await import("./exporter");
  return (await saveFile(name, blob, false)) ?? name;
}

type Include = "view" | "dashboard" | "workbook";

/**
 * 「下載 PDF」對話框（Tableau 的 Include、Scaling、Paper Size、Orientation）。
 * current：畫面上的 dashboard 或工作表；sheets：這個 dashboard 裡的工作表（單獨的工作表時是空的）。
 */
export function PdfDialog({
  workbook,
  ir,
  current,
  sheets,
  view,
  onClose,
  onDone,
}: {
  workbook: string;
  ir: IR;
  current: { kind: "dashboard" | "worksheet"; id: string; name: string };
  sheets: { id: string; name: string }[];
  view: ViewState;
  onClose: () => void;
  onDone: (name: string) => void;
}) {
  const [options, setOptions] = useState<PdfOptions>(loadPdfOptions);
  const [include, setInclude] = useState<Include>("view");
  // 報表裡可以單獨開啟的 view：dashboard 與沒有隱藏的工作表（Story 的 PDF 走列印）
  const all = [
    ...ir.dashboards.map((d) => ({ id: d.id, name: d.name })),
    ...ir.worksheets.filter((w) => !w.hidden).map((w) => ({ id: w.id, name: w.name })),
  ];
  const listed = include === "dashboard" ? sheets : include === "workbook" ? all : [];
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<string | null>(null);
  const choose = (next: Include) => {
    setInclude(next);
    // 換範圍時先全選（Tableau 的清單可以全選、清除）
    setPicked(new Set((next === "dashboard" ? sheets : next === "workbook" ? all : []).map((s) => s.id)));
  };
  const views = include === "view" ? [current.id] : listed.filter((s) => picked.has(s.id)).map((s) => s.id);
  const set = (patch: Partial<PdfOptions>) => setOptions((now) => ({ ...now, ...patch }));
  const scalingValue = options.scaling === "percent" ? String(options.percent) : options.scaling;
  const download = async () => {
    setBusy(true);
    setFailure(null);
    storePdfOptions(options);
    try {
      const name = await downloadPdf(workbook, views, view, options);
      onDone(name);
      onClose();
    } catch (e) {
      setFailure(errorText(e));
      setBusy(false);
    }
  };
  return (
    <Modal title="下載 PDF" onClose={onClose}>
      <div className="pdf-download">
        <label className="admin-field">
          包含
          <select aria-label="包含" value={include} onChange={(e) => choose(e.target.value as Include)}>
            <option value="view">此檢視</option>
            {current.kind === "dashboard" && sheets.length > 0 && <option value="dashboard">此 dashboard 的特定工作表</option>}
            {all.length > 1 && <option value="workbook">此報表的特定工作表</option>}
          </select>
        </label>
        {include !== "view" && (
          <fieldset className="pdf-sheets">
            <legend>
              要下載的工作表（{views.length}／{listed.length}）
              <button type="button" className="link" onClick={() => setPicked(new Set(listed.map((s) => s.id)))}>
                全選
              </button>
              <button type="button" className="link" onClick={() => setPicked(new Set())}>
                清除
              </button>
            </legend>
            {listed.map((sheet) => (
              <label key={sheet.id} className="inline">
                <input
                  type="checkbox"
                  checked={picked.has(sheet.id)}
                  onChange={(e) => {
                    const next = new Set(picked);
                    if (e.target.checked) next.add(sheet.id);
                    else next.delete(sheet.id);
                    setPicked(next);
                  }}
                />{" "}
                {sheet.name}
              </label>
            ))}
          </fieldset>
        )}
        <label className="admin-field">
          縮放
          <select
            aria-label="縮放"
            value={scalingValue}
            onChange={(e) => {
              const value = e.target.value;
              if (value === "auto" || value === "width" || value === "height") set({ scaling: value });
              else set({ scaling: "percent", percent: Number(value) });
            }}
          >
            <option value="auto">自動</option>
            <option value="width">最多 1 頁寬</option>
            <option value="height">最多 1 頁高</option>
            {PERCENTS.map((percent) => (
              <option key={percent} value={String(percent)}>
                {percent}%
              </option>
            ))}
          </select>
        </label>
        <label className="admin-field">
          紙張大小
          <select aria-label="紙張大小" value={options.paper} onChange={(e) => set({ paper: e.target.value as PdfPaper })}>
            {PAPERS.map((paper) => (
              <option key={paper} value={paper}>
                {paper}
              </option>
            ))}
          </select>
        </label>
        <label className="admin-field">
          方向
          <select
            aria-label="方向"
            value={options.orientation}
            onChange={(e) => set({ orientation: e.target.value as PdfOptions["orientation"] })}
          >
            <option value="portrait">直向</option>
            <option value="landscape">橫向</option>
          </select>
        </label>
        {failure && (
          <p className="error" role="alert">
            {failure}
          </p>
        )}
        {busy && (
          <p className="hint" role="status">
            正在建立 PDF，檢視比較大時要等一下…
          </p>
        )}
        <div className="dialog-actions">
          <button type="button" className="primary" disabled={busy || views.length === 0} onClick={() => void download()}>
            {busy ? "建立中…" : "下載"}
          </button>
          <button type="button" onClick={onClose}>
            取消
          </button>
        </div>
      </div>
    </Modal>
  );
}
