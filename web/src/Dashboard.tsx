import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { errorText, fileUrl } from "./api";
import { isDesktop } from "./desktop";
import { type ColorScale, discreteColor, rampBackground } from "./colorScale";
import { FilterControl, HighlighterControl, ParameterControl, SetControl } from "./Controls";
import { cssColor, displaySize, hasZoneBox, layoutDashboard, zoneBoxStyle } from "./layout";
import { deviceLayout, useDevice, withDeviceLayout } from "./device";
import { legendMember } from "./headerDrag";
import { PageControl, pagesOf } from "./PageControl";
import { applyPageSetup, loadPageSetup } from "./PageSetup";
import {
  actionUrl,
  applyHighlights,
  applySetActions,
  clearLegendHighlight,
  fieldKey,
  highlightsFor,
  nextSelection,
  parameterValue,
  runActions,
  keepMarks,
  pendingTitle,
  setCard,
  setDrill,
  setLegendMode,
  setSort,
  sourceActions,
  stateFor,
  legendActive,
  legendClicked,
  legendModes,
  toggleLegendHighlight,
  tooltipStateFor,
  type ViewState,
} from "./state";
import type {
  Action,
  Button,
  CaseInfo,
  Dashboard,
  FieldFilter,
  FilterValue,
  IR,
  Mark,
  Parameter,
  RenderResponse,
  Scalar,
  SetValue,
  TextStyle,
  Zone,
  ZoneTextRun,
} from "./types";
import type { ShapeLegend } from "./shapeImages";
import { animationFor } from "./markAnimation";
import { LegendModeButton, type MarkEvent, ShapeLegendView, visitSpecs, WorksheetView } from "./WorksheetView";

// Vega 預設的類別色（與 Vega-Lite 的 nominal 顏色相同）

const isFieldFilter = (f: { kind: string }): f is FieldFilter => f.kind !== "top_n" && f.kind !== "tuple";
const NO_SETS: Record<string, SetValue> = {};
const NO_HIGHLIGHTS: Record<string, { sheet: string; marks: Mark[] }> = {};

/** 篩選控制項的變更：同一篩選群組（套用到選取的工作表、全域篩選）的工作表一起更新。 */
export function applyFilter(
  ir: IR,
  sheetFilters: Record<string, Record<string, FilterValue>>,
  worksheet: string,
  key: string,
  value: FilterValue,
): Record<string, Record<string, FilterValue>> {
  const targets: [string, string][] = [[worksheet, key]];
  const own = ir.worksheets
    .find((w) => w.id === worksheet)
    ?.filters.filter(isFieldFilter)
    .find((f) => fieldKey(f.field) === key);
  if (own?.group) {
    for (const sheet of ir.worksheets) {
      for (const f of sheet.filters.filter(isFieldFilter)) {
        if (f.group === own.group && !(sheet.id === worksheet && fieldKey(f.field) === key)) {
          targets.push([sheet.id, fieldKey(f.field)]);
        }
      }
    }
  }
  const next = { ...sheetFilters };
  for (const [sheet, field] of targets) next[sheet] = { ...(next[sheet] ?? {}), [field]: value };
  return next;
}

export function caseState(ir: IR, info: CaseInfo | undefined): ViewState {
  if (!info) return { sheetFilters: {}, parameters: {}, actions: {}, selections: {} };
  // 網址參數的語意：套用到每一張用到該欄位的工作表
  const sheetFilters: Record<string, Record<string, FilterValue>> = {};
  for (const sheet of ir.worksheets) sheetFilters[sheet.id] = { ...info.state.filters };
  return {
    sheetFilters,
    parameters: { ...info.state.parameters },
    actions: {},
    selections: {},
    today: info.state.today ?? null,
  };
}

interface Props {
  workbook: string;
  ir: IR;
  dashboard: Dashboard;
  view: ViewState;
  onView: (view: ViewState) => void;
  /** 篩選動作的目標是另一個 dashboard、或切換動作時切換過去 */
  onNavigate: (target: { dashboard?: string | null; worksheet?: string | null; story?: string | null }) => void;
  cases: CaseInfo[];
  /** 伺服器可以直接產生 PDF：匯出 PDF 的按鈕直接下載（否則走瀏覽器的列印） */
  exportPdf?: boolean;
}

interface ActionMenu {
  worksheet: string;
  marks: Mark[];
  /** 點選的標記的維度與量值（網址動作代入用） */
  values: Record<string, Scalar>[];
  actions: Action[];
  x: number;
  y: number;
}

export function DashboardView({ workbook, ir, dashboard: base, view, onView, onNavigate, exportPdf }: Props) {
  // 裝置專屬版面：手機、平板上改用那個裝置的版面（區塊參照同樣的工作表與控制項）
  const device = useDevice();
  const layout = deviceLayout(base, device);
  const dashboard = useMemo(() => withDeviceLayout(base, device), [base, device]);
  const [renders, setRenders] = useState<Record<string, RenderResponse>>({});
  const unsupported = useMemo(() => new Map(ir.unsupported.map((u) => [u.source_ref, u.reason])), [ir]);

  const onRendered = useCallback((response: RenderResponse) => {
    setRenders((current) => ({ ...current, [response.worksheet]: response }));
  }, []);

  useEffect(() => setRenders({}), [workbook, dashboard.id]);
  // 雙向的圖例：各工作表上選取的標記所屬的圖例項目（圖例區塊跟著醒目）
  const [legendSelection, setLegendSelection] = useState<Record<string, Record<string, Scalar[]>>>({});
  const onLegendSelection = useCallback((worksheet: string, values: Record<string, Scalar[]>) => {
    setLegendSelection((current) => ({ ...current, [worksheet]: values }));
  }, []);
  useEffect(() => setLegendSelection({}), [workbook, dashboard.id]);

  const setFilter = (worksheet: string, key: string, value: FilterValue) =>
    onView({ ...view, sheetFilters: applyFilter(ir, view.sheetFilters, worksheet, key, value) });
  const setParameter = (id: string, value: Scalar) =>
    onView({ ...view, parameters: { ...view.parameters, [id]: value } });

  // 篩選動作：點選觸發「選取」與「選單」動作，滑過觸發「滑過」動作
  const [menu, setMenu] = useState<ActionMenu | null>(null);
  useEffect(() => setMenu(null), [workbook, dashboard.id]);
  const dashboardRef = useRef<HTMLDivElement>(null);
  const hasActions = (worksheet: string) =>
    (["select", "hover", "menu"] as const).some((a) => sourceActions(ir, worksheet, dashboard.id, a).length > 0);
  const parameterValues = () => {
    const values: Record<string, Scalar> = {};
    for (const p of ir.parameters) values[p.id] = p.id in view.parameters ? view.parameters[p.id] : p.value;
    return values;
  };
  /** 參數動作：回傳更新後的參數（沒有變化時回傳原物件）。 */
  const applyParameters = (actions: Action[], values: Record<string, Scalar>[], current: Record<string, Scalar>) => {
    let next = current;
    for (const action of actions) {
      if (action.kind !== "parameter" || !action.parameter) continue;
      const value = parameterValue(action, values);
      if (value !== undefined && next[action.parameter.parameter] !== value) {
        next = { ...next, [action.parameter.parameter]: value };
      }
    }
    return next;
  };
  // 網址動作載入的網頁（網頁物件的區塊 id → 網址）；切換 dashboard 時回到原本的網址
  const [webUrls, setWebUrls] = useState<Record<string, string>>({});
  useEffect(() => setWebUrls({}), [workbook, dashboard.id]);
  /** 網址動作開啟的位置（Tableau 的 URL Target）：dashboard 上網頁物件的區塊 id；null 為新分頁。
   * 預設（auto）有網頁物件時載入第一個；指定的網頁物件不在這個版面（例如裝置版面）時也是。 */
  const webTarget = (action: Action): string | null => {
    const target = action.url?.target ?? "auto";
    if (target === "browser") return null;
    const webs: Zone[] = [];
    const visit = (zones: Zone[]) =>
      zones.forEach((z) => {
        if (z.kind === "web") webs.push(z);
        visit(z.children);
      });
    visit(dashboard.zones);
    return (webs.find((z) => target === "zone" && z.id === action.url?.zone) ?? webs[0])?.id ?? null;
  };
  /** 執行網址動作：載入網頁物件（只有 http、https 的網址），否則在新分頁開啟（hover 時不開新分頁）。 */
  const openUrl = (action: Action, values: Record<string, Scalar>[], newTab = true) => {
    const url = actionUrl(action, values, parameterValues());
    const zone = /^https?:\/\//i.test(url) ? webTarget(action) : null;
    if (zone) setWebUrls((current) => (current[zone] === url ? current : { ...current, [zone]: url }));
    else if (newTab) window.open(url, "_blank", "noopener");
  };
  const navigateTo = (actions: Action[]) => {
    for (const action of actions) {
      if (action.kind === "navigate") {
        onNavigate({ dashboard: action.target_dashboard, worksheet: action.target_worksheet, story: action.target_story });
        return;
      }
    }
  };
  const onMarks = (worksheet: string, event: MarkEvent) => {
    if (event.kind === "click") {
      // 依類別選取（工具提示中點維度的值）以它的標記取代整個選取
      const marks = event.marks ?? nextSelection(view.selections[worksheet] ?? [], event.mark, event.additive);
      const selectActions = sourceActions(ir, worksheet, dashboard.id, "select");
      const result = runActions(selectActions, marks, view.actions);
      const values = marks.length > 0 && event.values ? [event.values] : [];
      onView({
        ...view,
        actions: result.actions,
        selections: { ...view.selections, [worksheet]: marks },
        parameters: applyParameters(selectActions, values, view.parameters),
        sets: applySetActions(ir, selectActions, marks, view.sets ?? {}),
        highlights: applyHighlights(selectActions, worksheet, marks, view.highlights ?? NO_HIGHLIGHTS),
        legendHighlights: clearLegendHighlight(view, worksheet),
      });
      // 選取時執行的網址動作：載入 dashboard 的網頁物件，或在新分頁開啟（點選的當下開啟，瀏覽器不會擋）
      for (const action of selectActions) {
        if (action.kind === "url" && values.length > 0) openUrl(action, values);
      }
      const menuActions = sourceActions(ir, worksheet, dashboard.id, "menu");
      const origin = dashboardRef.current?.getBoundingClientRect();
      setMenu(
        marks.length > 0 && menuActions.length > 0 && origin
          ? { worksheet, marks, values, actions: menuActions, x: event.x - origin.left, y: event.y - origin.top }
          : null,
      );
      if (result.navigate && result.navigate !== dashboard.id) onNavigate({ dashboard: result.navigate });
      else if (marks.length > 0) navigateTo(selectActions);
      return;
    }
    const hover = sourceActions(ir, worksheet, dashboard.id, "hover");
    if (hover.length === 0) return;
    const marks = event.kind === "hover" && event.mark ? [event.mark] : [];
    const values = event.kind === "hover" && event.values ? [event.values] : [];
    // 暫留時執行的網址動作：只載入 dashboard 的網頁物件（不開新分頁）
    for (const action of hover) {
      if (action.kind === "url" && values.length > 0) openUrl(action, values, false);
    }
    const result = runActions(hover, marks, view.actions);
    const parameters = applyParameters(hover, values, view.parameters);
    const sets = applySetActions(ir, hover, marks, view.sets ?? NO_SETS);
    const highlights = applyHighlights(hover, worksheet, marks, view.highlights ?? NO_HIGHLIGHTS);
    if (
      JSON.stringify(result.actions) !== JSON.stringify(view.actions) ||
      parameters !== view.parameters ||
      sets !== (view.sets ?? NO_SETS) ||
      highlights !== (view.highlights ?? NO_HIGHLIGHTS)
    ) {
      onView({ ...view, actions: result.actions, parameters, sets, highlights });
    }
  };
  const runMenu = (action: Action) => {
    if (!menu) return;
    const result = runActions([action], menu.marks, view.actions);
    onView({
      ...view,
      actions: result.actions,
      parameters: applyParameters([action], menu.values, view.parameters),
      sets: applySetActions(ir, [action], menu.marks, view.sets ?? {}),
      highlights: applyHighlights([action], menu.worksheet, menu.marks, view.highlights ?? NO_HIGHLIGHTS),
    });
    setMenu(null);
    if (result.navigate && result.navigate !== dashboard.id) onNavigate({ dashboard: result.navigate });
    else navigateTo([action]);
  };

  // 自動與範圍尺寸：依可用空間重排；量到尺寸之前不繪製，避免工作表先以參考尺寸查詢與繪製
  const fixed = !dashboard.sizing || dashboard.sizing === "fixed";
  const wrapperRef = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState<[number, number] | null>(null);
  useLayoutEffect(() => {
    if (fixed) return;
    const element = wrapperRef.current;
    if (!element) return;
    const measure = () => {
      const rect = element.getBoundingClientRect();
      const height = Math.max(window.innerHeight - rect.top - 24, 320);
      setAvailable([Math.floor(rect.width), Math.floor(height)]);
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [fixed]);
  // 手機上沒有裝置版面的 dashboard 顯示預設版面：隨畫面調整大小的（自動，或沒有下限的範圍）不壓到比作者
  // 設計的尺寸小——壓進手機的寬度圖表就看不到了；超出畫面的部分在區塊中捲動（固定大小的本來就是原尺寸）
  const floor =
    device === "phone" && !layout && (dashboard.sizing === "automatic" || (dashboard.sizing === "range" && !dashboard.min_size))
      ? dashboard.size
      : null;
  const [width, height] = fixed
    ? [dashboard.size.width, dashboard.size.height]
    : available
      ? displaySize(dashboard, Math.max(available[0], floor?.width ?? 0), Math.max(available[1], floor?.height ?? 0))
      : [0, 0];
  const boxes = useMemo(() => layoutDashboard(dashboard, width, height), [dashboard, width, height]);

  // 顯示／隱藏按鈕切換過的區塊（相對於 IR 中的初始狀態）
  const [toggled, setToggled] = useState<Set<string>>(() => new Set());
  useEffect(() => setToggled(new Set()), [workbook, dashboard.id]);
  const isHidden = (zone: Zone) => Boolean(zone.hidden) !== toggled.has(zone.id);
  // 匯出 PDF 的按鈕按了之後伺服器要幾秒才產生好：期間按鈕不能再按
  const [exporting, setExporting] = useState(false);
  const onButton = (button: Button) => {
    if (exporting && button.action === "export") return;
    if (button.action === "navigate") {
      onNavigate({ dashboard: button.target_dashboard, worksheet: button.target_worksheet, story: button.target_story });
    } else if (button.action === "toggle") {
      const next = new Set(toggled);
      for (const id of button.zones) {
        if (next.has(id)) next.delete(id);
        else next.add(id);
      }
      setToggled(next);
    } else if (button.export === "pdf" && exportPdf) {
      // 伺服器上：直接下載這個 dashboard 的 PDF（Tableau 的下載按鈕按了就下載），帶著目前的篩選與參數；
      // 紙張、方向與縮放是上一次在「下載 PDF」對話框選的
      setExporting(true);
      void import("./PdfDownload")
        .then(({ downloadPdf, loadPdfOptions }) => downloadPdf(workbook, [dashboard.id], view, loadPdfOptions()))
        .catch((e: unknown) => window.alert(`無法匯出：${errorText(e)}`))
        .finally(() => setExporting(false));
    } else if (button.export === "pdf") {
      // 依記下的頁面設定（紙張、方向、縮放）列印
      applyPageSetup(loadPageSetup(), document.querySelector<HTMLElement>(".page .dashboard, .page .story"));
      window.print();
    } else if (button.export === "image" || button.export === "powerpoint") {
      // 匯出這個 dashboard（與 Tableau 的匯出按鈕相同，畫面上目前的狀態）
      const element = dashboardRef.current;
      if (element) {
        const kind = button.export;
        void import("./exporter")
          .then(({ exportView }) => exportView(element, kind, dashboard.name, isDesktop()))
          .catch((e: unknown) => window.alert(`無法匯出：${errorText(e)}`));
      }
    }
  };
  const zoneById = new Map<string, Zone>();
  const index = (zones: Zone[]) =>
    zones.forEach((z) => {
      zoneById.set(z.id, z);
      index(z.children);
    });
  index(dashboard.zones);

  const flat: Zone[] = [];
  const collect = (zones: Zone[], hidden: boolean) =>
    zones.forEach((z) => {
      // 隱藏的區塊（含其中的子區塊）不繪製
      const self = hidden || isHidden(z);
      if (!self) flat.push(z);
      collect(z.children, self);
    });
  collect(dashboard.zones, false);
  const ready = fixed || available !== null;

  return (
    <div className="dashboard-wrapper" ref={wrapperRef}>
      <div
        className="dashboard"
        data-sizing={dashboard.sizing ?? "fixed"}
        data-device={layout?.device ?? "default"}
        style={{ width, height, background: cssColor(dashboard.background) }}
        ref={dashboardRef}
      >
      {ready && flat
        // 容器只畫背景與框線（在子區塊之下）；沒有的不畫
        .filter((z) => z.kind !== "container" || hasZoneBox(z.style))
        .map((zone) => {
          const box = boxes.get(zone.id) ?? { x: zone.x, y: zone.y, w: zone.w, h: zone.h };
          return (
          <div
            key={zone.id}
            className={`zone zone-${zone.kind}`}
            data-zone={zone.id}
            style={{ left: box.x, top: box.y, width: box.w, height: box.h }}
          >
            <div className="zone-box" style={zoneBoxStyle(zone.style)}>
            {zone.kind === "container" ? null : unsupported.has(zone.source_ref) ? (
              <div className="placeholder unsupported">未支援：{unsupported.get(zone.source_ref)}</div>
            ) : (
              <ZoneContent
                zone={zone}
                workbook={workbook}
                ir={ir}
                dashboard={dashboard}
                view={view}
                renders={renders}
                // 與 Tableau 相同，dashboard 上的工作表不畫圖例（圖例是另外的區塊）
                hideLegend
                onRendered={onRendered}
                legendSelection={legendSelection}
                onLegendSelection={onLegendSelection}
                onMarks={zone.worksheet && hasActions(zone.worksheet) ? (e) => onMarks(zone.worksheet!, e) : undefined}
                setFilter={setFilter}
                setParameter={setParameter}
                onView={onView}
                onButton={onButton}
                webUrl={webUrls[zone.id]}
                targetsShown={
                  zone.button?.action === "toggle"
                    ? zone.button.zones.some((id) => {
                        const target = zoneById.get(id);
                        return target !== undefined && !isHidden(target);
                      })
                    : true
                }
              />
            )}
            </div>
          </div>
          );
        })}
      {menu && (
        <div className="action-menu" role="menu" style={{ left: menu.x, top: menu.y }}>
          {menu.actions.map((action) =>
            action.kind === "url" && webTarget(action) ? (
              // 載入 dashboard 的網頁物件
              <button
                type="button"
                role="menuitem"
                key={action.id}
                onClick={() => {
                  openUrl(action, menu.values);
                  setMenu(null);
                }}
              >
                {action.caption || "開啟連結"}
              </button>
            ) : action.kind === "url" ? (
              <a
                role="menuitem"
                key={action.id}
                href={actionUrl(action, menu.values, parameterValues())}
                target="_blank"
                rel="noopener noreferrer"
                onClick={() => setMenu(null)}
              >
                {action.caption || "開啟連結"}
              </a>
            ) : (
              <button type="button" role="menuitem" key={action.id} onClick={() => runMenu(action)}>
                {action.caption}
              </button>
            ),
          )}
          <button type="button" className="link" onClick={() => setMenu(null)}>
            關閉
          </button>
        </div>
      )}
      </div>
    </div>
  );
}

interface ZoneProps {
  zone: Zone;
  workbook: string;
  ir: IR;
  dashboard: Dashboard;
  view: ViewState;
  renders: Record<string, RenderResponse>;
  hideLegend: boolean;
  onRendered: (response: RenderResponse) => void;
  /** 雙向的圖例：各工作表上選取的標記所屬的圖例項目（工作表 id → 欄位鍵 → 值） */
  legendSelection: Record<string, Record<string, Scalar[]>>;
  onLegendSelection: (worksheet: string, values: Record<string, Scalar[]>) => void;
  onMarks?: (event: MarkEvent) => void;
  setFilter: (worksheet: string, key: string, value: FilterValue) => void;
  setParameter: (id: string, value: Scalar) => void;
  onView: (view: ViewState) => void;
  onButton: (button: Button) => void;
  /** 網頁物件：網址動作載入的網址（沒有時是區塊自己的網址） */
  webUrl?: string;
  /** 顯示／隱藏按鈕的區塊目前是否顯示 */
  targetsShown: boolean;
}

function ZoneContent({
  zone,
  workbook,
  ir,
  dashboard,
  view,
  renders,
  hideLegend,
  onRendered,
  legendSelection,
  onLegendSelection,
  onMarks,
  setFilter,
  setParameter,
  onView,
  onButton,
  webUrl,
  targetsShown,
}: ZoneProps) {
  switch (zone.kind) {
    case "worksheet":
      return (
        <WorksheetView
          workbook={workbook}
          worksheet={zone.worksheet!}
          animation={animationFor(ir, zone.worksheet!)}
          name={pendingTitle(ir, zone.worksheet!)}
          state={stateFor(ir, zone.worksheet!, view)}
          hideLegend={hideLegend}
          showTitle={zone.show_title !== false}
          showCaption={zone.show_caption === true}
          fit={zone.fit}
          onRendered={onRendered}
          onMarks={onMarks}
          selected={onMarks ? view.selections[zone.worksheet!] : undefined}
          highlighted={highlightsFor(ir, zone.worksheet!, view)}
          onDrill={(key, delta) => onView(setDrill(view, zone.worksheet!, key, delta))}
          tooltipState={(target, mark) => tooltipStateFor(ir, zone.worksheet!, target, view, mark)}
          onKeep={(mode, marks) => onView(keepMarks(view, zone.worksheet!, mode, marks))}
          pinAbove={sourceActions(ir, zone.worksheet!, dashboard.id, "menu").length > 0}
          onSort={(sort) => onView(setSort(view, zone.worksheet!, sort))}
          onLegend={(key, value, additive) => {
            const next = legendClicked(view, zone.worksheet!, key, value, additive);
            if (next !== view) onView(next);
          }}
          legendModes={legendModes(ir, view, zone.worksheet!, dashboard.id)}
          onLegendMode={(key, twoWay) => onView(setLegendMode(view, zone.worksheet!, key, twoWay))}
          onLegendSelection={(values) => onLegendSelection(zone.worksheet!, values)}
        />
      );
    case "filter":
      return untitled(
        zone,
        <FilterControl
          ir={ir}
          workbook={workbook}
          zone={zone}
          state={view.sheetFilters[zone.worksheet!]}
          onChange={(key, value) => setFilter(zone.worksheet!, key, value)}
          // 檢視者可以在篩選卡的選單改成只顯示相關的值：一律帶著這張工作表目前的狀態
          query={stateFor(ir, zone.worksheet!, view)}
          card={view.cards?.[zone.worksheet!]}
          onCard={(key, choice) => onView(setCard(view, zone.worksheet!, key, choice))}
          dates={renders[zone.worksheet!]?.relative_dates}
        />,
      );
    case "parameter": {
      const parameter = ir.parameters.find((p) => p.id === zone.parameter);
      if (!parameter) return <div className="placeholder unsupported">找不到參數 {zone.parameter}</div>;
      const value = zone.parameter! in view.parameters ? view.parameters[zone.parameter!] : parameter.value;
      return untitled(
        zone,
        <ParameterControl
          parameter={parameter}
          control={zone.control}
          value={value}
          onChange={(v) => setParameter(parameter.id, v)}
        />,
      );
    }
    case "legend":
      return (
        <Legend
          workbook={workbook}
          response={renders[zone.worksheet!]}
          kind={zone.legend}
          active={legendActive(view, zone.worksheet!, legendSelection[zone.worksheet!])}
          onPick={(key, value, additive) => onView(toggleLegendHighlight(view, zone.worksheet!, key, value, additive))}
          modes={legendModes(ir, view, zone.worksheet!, dashboard.id)}
          onMode={(key, twoWay) => onView(setLegendMode(view, zone.worksheet!, key, twoWay))}
        />
      );
    case "page":
      return <PageControl workbook={workbook} worksheet={zone.worksheet!} {...pagesOf(ir, zone.worksheet!)} view={view} onView={onView} />;
    case "set":
      return (
        <SetControl
          ir={ir}
          workbook={workbook}
          field={zone.field!.field}
          value={view.sets?.[zone.field!.field]}
          onChange={(value) => onView({ ...view, sets: { ...(view.sets ?? {}), [zone.field!.field]: value } })}
        />
      );
    case "highlighter":
      return (
        <HighlighterControl
          ir={ir}
          workbook={workbook}
          zone={zone}
          values={view.highlighters?.[zone.worksheet!]?.[fieldKey(zone.field!)] ?? []}
          onChange={(key, values) =>
            onView({
              ...view,
              highlighters: {
                ...view.highlighters,
                [zone.worksheet!]: { ...view.highlighters?.[zone.worksheet!], [key]: values },
              },
            })
          }
        />
      );
    case "title":
      return (
        <div className="title" style={{ ...defaultText(dashboard), ...richAlign(zone.content) }}>
          {zone.content?.length ? (
            <RichText runs={zone.content} ir={ir} values={view.parameters} />
          ) : (
            (zone.text ?? dashboard.name)
          )}
        </div>
      );
    case "text":
      return (
        // 文字在區塊中垂直置中（與 Tableau 的文字物件相同；文字比區塊高時從上面開始，不切掉開頭）
        <div className="text" style={{ ...defaultText(dashboard), ...richAlign(zone.content) }}>
          <div className="text-body">{zone.content?.length ? <RichText runs={zone.content} ir={ir} values={view.parameters} /> : zone.text}</div>
        </div>
      );
    case "image":
      return <ZoneImage workbook={workbook} path={zone.image} />;
    case "web": {
      // 只嵌入 http(s) 網頁；沙箱中的網頁不能存取檢視器。網址動作載入的網址優先；
      // 沒有網址的網頁物件在動作載入之前是空白的
      const url = webUrl ?? zone.url ?? "";
      if (/^https?:\/\//i.test(url)) {
        return (
          <iframe
            className="zone-web"
            src={url}
            title={url}
            data-url={url}
            sandbox="allow-scripts allow-same-origin allow-popups allow-forms"
            referrerPolicy="no-referrer"
          />
        );
      }
      return url ? <div className="placeholder">網頁：{url}</div> : <div className="zone-web empty" />;
    }
    case "button":
      return <DashboardButton workbook={workbook} button={zone.button!} shown={targetsShown} onClick={onButton} />;
    default:
      return null;
  }
}

/** 圖片區塊。報表中找不到這張圖片（或還沒有選圖片）時與 Tableau 相同是空的，不顯示瀏覽器的破圖示；
 * 編輯器另外寫出找不到的檔名（見 styles.css 的 .dash-canvas .zone-image.missing）。 */
function ZoneImage({ workbook, path }: { workbook: string; path: string | null | undefined }) {
  const [failed, setFailed] = useState<string | null>(null);
  if (!path || failed === path) {
    return <div className="zone-image missing" data-missing={path ? `找不到圖片：${path}` : "還沒有選圖片"} />;
  }
  return <img className="zone-image" src={fileUrl(workbook, path)} alt="" onError={() => setFailed(path)} />;
}

const EXPORT_LABELS = { pdf: "匯出 PDF", image: "匯出圖片", powerpoint: "匯出 PowerPoint" };

function DashboardButton({
  workbook,
  button,
  shown,
  onClick,
}: {
  workbook: string;
  button: Button;
  shown: boolean;
  onClick: (button: Button) => void;
}) {
  // 匯出：PDF 以瀏覽器列印另存，圖片與 PowerPoint 由檢視器畫出 dashboard
  const disabled = false;
  const image = button.action === "toggle" && !shown && button.image_hidden ? button.image_hidden : button.image;
  const label = button.caption ?? (button.export ? EXPORT_LABELS[button.export] : null);
  const title = disabled ? "新平台不支援此匯出" : (button.tooltip ?? label ?? undefined);
  return (
    <button
      type="button"
      className={`dashboard-button${image ? " image" : ""}`}
      data-action={button.action}
      data-shown={button.action === "toggle" ? String(shown) : undefined}
      disabled={disabled}
      title={title}
      style={image ? undefined : { color: button.color ?? undefined, background: button.background ?? undefined }}
      onClick={() => onClick(button)}
    >
      {image ? <img src={fileUrl(workbook, image)} alt={label ?? title ?? ""} /> : (label ?? "按鈕")}
    </button>
  );
}

function Legend({
  workbook,
  response,
  kind,
  active,
  onPick,
  modes,
  onMode,
}: {
  workbook: string;
  response: RenderResponse | undefined;
  kind: string | null;
  /** 這張工作表上圖例正在醒目提示的值：欄位鍵 → 值 */
  active?: Record<string, Scalar[]>;
  /** 點了項目：醒目提示這個值的標記（additive：按住 Ctrl／⌘／Shift） */
  onPick?: (key: string, value: Scalar, additive: boolean) => void;
  /** 圖例醒目提示的模式：欄位鍵 → 是否雙向 */
  modes?: Record<string, boolean>;
  /** 按了圖例上的醒目提示按鈕（切換單向、雙向） */
  onMode?: (key: string, twoWay: boolean) => void;
}) {
  const spec = response?.spec as Record<string, any> | undefined;
  // 形狀的圖例：各成員的形狀（內建的形狀或自訂的圖片）
  const shapes = spec?.usermeta?.shape_legend as ShapeLegend | undefined;
  if (kind === "shape" && shapes && spec)
    return <ShapeLegendView workbook={workbook} legend={shapes} picking={onPick ? { spec, active, onPick, modes, onMode } : undefined} />;
  // 參考線、色帶等圖層包住主圖時，顏色在第一個依欄位著色的圖層（色帶的顏色是固定值）
  let color: Record<string, any> | undefined;
  if (spec)
    visitSpecs(spec, (node) => {
      if (node.encoding?.color?.field) color ??= node.encoding.color;
    });
  if (!spec || !color) return <div className="legend" />;
  const scale = color.scale as ColorScale | undefined;
  const field = String(color.field);
  const rows = spec.data.values as Record<string, unknown>[];
  if (kind === "color" && color.type === "quantitative" && scale?.range?.length) {
    // 連續色彩：色帶與資料的最小值、最大值（總計不計入，與色階的範圍相同）
    const numbers = rows
      .filter((row) => !row.__total && typeof row[field] === "number")
      .map((row) => row[field] as number);
    if (numbers.length > 0) {
      const low = Math.min(...numbers);
      const high = Math.max(...numbers);
      const text = (value: number) => {
        const row = rows.find((r) => r[field] === value);
        const label = row?.[`${field}_label`];
        return label === undefined || label === null ? String(value) : String(label);
      };
      return (
        <div className="legend">
          <div className="legend-title">{color.title}</div>
          <div className="legend-ramp" style={{ background: rampBackground(scale, low, high) }} />
          <div className="legend-range">
            <span>{text(low)}</span>
            <span>{text(high)}</span>
          </div>
        </div>
      );
    }
  }
  if (kind !== "color" || color.type !== "nominal") {
    return <div className="legend"><div className="legend-title">{color.title}</div></div>;
  }
  // 依比例尺的順序（欄位的排序，與工作表上的圖例相同）；比例尺沒有的值接在後面，依資料的順序
  const values: string[] = (scale?.domain ?? []).map(String);
  for (const row of rows) {
    const label = String(row[field]);
    if (!values.includes(label)) values.push(label);
  }
  const members = values.map((v) => (onPick ? legendMember(spec, field, v) : null));
  const lit = (member: { key: string; value: Scalar } | null) =>
    member !== null && (active?.[member.key] ?? []).some((x) => JSON.stringify(x) === JSON.stringify(member.value));
  const legendKey = members.find((m) => m !== null)?.key;
  return (
    <div className="legend" data-highlighting={members.some(lit) ? "true" : undefined}>
      <div className="legend-title">
        {color.title}
        {onMode && legendKey !== undefined && (
          <LegendModeButton twoWay={modes?.[legendKey] === true} onToggle={() => onMode(legendKey, modes?.[legendKey] !== true)} />
        )}
      </div>
      {values.map((v, i) => {
        const member = members[i];
        if (!member || !onPick) {
          return (
            <div className="legend-item" key={v}>
              <span className="swatch" style={{ background: discreteColor(scale, v, i) }} />
              {v}
            </div>
          );
        }
        // 點圖例的項目：醒目提示這個值的標記（再點一次取消）
        const pick = (additive: boolean) => onPick(member.key, member.value, additive);
        return (
          <div
            className="legend-item"
            key={v}
            role="button"
            tabIndex={0}
            aria-pressed={lit(member)}
            title="點一下醒目提示這個項目的標記，再點一下取消"
            onClick={(e) => pick(e.ctrlKey || e.metaKey || e.shiftKey)}
            onKeyDown={(e) => {
              if (e.key !== "Enter" && e.key !== " ") return;
              e.preventDefault();
              pick(e.ctrlKey || e.metaKey || e.shiftKey);
            }}
          >
            <span className="swatch" style={{ background: discreteColor(scale, v, i) }} />
            {v}
          </div>
        );
      })}
    </div>
  );
}

/** 參數顯示的值：有別名時用別名（例如 week → WEEK），否則為值本身。 */
export function parameterText(parameter: Parameter, value: Scalar | undefined): string {
  const current = value === undefined ? parameter.value : value;
  const alias = parameter.aliases?.find((a) => a.value === current);
  if (alias) return alias.label;
  return current === null || current === undefined ? "" : String(current);
}

const TABLEAU_WEIGHTS: Record<string, number> = {
  Light: 300,
  Book: 400,
  Regular: 400,
  Medium: 500,
  Semibold: 600,
  Bold: 700,
};

/** 文字物件與標題預設的字型與顏色：活頁簿格式的「全部」字型（各段自己的格式優先）。 */
function defaultText(dashboard: Dashboard): React.CSSProperties {
  const css: React.CSSProperties = {};
  if (dashboard.text_font) css.fontFamily = `"${dashboard.text_font}", var(--tableau-font)`;
  if (dashboard.text_color) css.color = dashboard.text_color;
  return css;
}

/** 控制項的區塊關掉了標題（show-title='false'）時不顯示標題。 */
function untitled(zone: Zone, control: React.ReactElement): React.ReactElement {
  return zone.show_title === false ? <div className="control-untitled">{control}</div> : control;
}

function runStyle(style: TextStyle | null | undefined): React.CSSProperties | undefined {
  if (!style) return undefined;
  const css: React.CSSProperties = {};
  if (style.bold) css.fontWeight = 700;
  if (style.italic) css.fontStyle = "italic";
  if (style.underline) css.textDecoration = "underline";
  if (style.size) css.fontSize = `${style.size}pt`;
  if (style.color) css.color = style.color;
  if (style.font) {
    // Tableau 自帶的字型（Tableau Bold、Tableau Medium…）以字重近似，其他字型照名稱
    const weight = /^Tableau (\w+)$/.exec(style.font)?.[1];
    if (weight && weight in TABLEAU_WEIGHTS) css.fontWeight = style.bold ? 700 : TABLEAU_WEIGHTS[weight];
    else css.fontFamily = `"${style.font}", var(--tableau-font)`;
  }
  return css;
}

/** 文字物件的段落對齊：取第一段有寫的對齊。 */
function richAlign(runs: ZoneTextRun[] | undefined): React.CSSProperties | undefined {
  const align = runs?.find((r) => r.style?.align)?.style?.align;
  return align ? { textAlign: align } : undefined;
}

/** 文字物件與標題：各段的格式，參數換成目前的值（與 Tableau 相同，切換參數時跟著變）。 */
function RichText({ runs, ir, values }: { runs: ZoneTextRun[]; ir: IR; values: Record<string, Scalar> }) {
  return (
    <>
      {runs.map((run, i) => {
        let text = run.text ?? "";
        if (run.parameter) {
          const parameter = ir.parameters.find((p) => p.id === run.parameter);
          text = parameter ? parameterText(parameter, values[run.parameter]) : "";
        }
        return (
          <span key={i} style={runStyle(run.style)}>
            {text}
          </span>
        );
      })}
    </>
  );
}
