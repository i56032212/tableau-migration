// IR v0.3 中檢視器會用到的部分（完整定義見 kernel/schema/ir-0.3.schema.json）

import type { AnimationSetting } from "./markAnimation";

export type Scalar = string | number | boolean | null;

export interface DateDerivation {
  kind: "part" | "trunc";
  unit: string;
}

export interface FieldUse {
  field: string;
  agg: string | null;
  date: DateDerivation | null;
  continuous: boolean;
  table_calc: string | null;
  /** 預測的結果類型（量值膠囊的「預測結果」）：trend、precision、precision_percent、quality、upper、lower、
   * none；沒有（null）為實際值與預測值 */
  forecast?: string | null;
}

/** 別名：維度成員或參數值的顯示名稱（只改變顯示，篩選仍用原始值）。 */
export interface MemberAlias {
  value: Scalar;
  label: string;
}

/** 集合的定義（只列出檢視器用到的部分：層級與固定成員） */
export interface FieldSet {
  levels: FieldUse[];
  rule: {
    kind: "members" | "top_n" | "condition" | "combined";
    mode?: "include" | "exclude" | "all";
    /** 固定成員的集合：各成員在各層級的值 */
    members?: Scalar[][];
    /** Top N 與條件集合：排名或條件之前先選取的成員（「一般」分頁） */
    values?: Scalar[];
  };
}

export interface DataField {
  id: string;
  name: string;
  caption: string;
  role: "dimension" | "measure";
  datatype: string;
  format: string | null;
  aliases?: MemberAlias[];
  /** 集合（TRUE／FALSE，顯示為 In／Out） */
  set?: FieldSet | null;
  /** 日期欄位自訂的會計年度起始月（null 沿用資料源） */
  fiscal_year_start?: number | null;
}

export interface Datasource {
  id: string;
  caption: string;
  fields: DataField[];
  /** 日期屬性：週起始日、會計年度起始月 */
  settings?: { week_start: string; fiscal_year_start?: number };
}

export interface Allowed {
  kind: "all" | "list" | "range";
  values?: Scalar[];
  min?: Scalar;
  max?: Scalar;
  step?: number | null;
}

export interface Parameter {
  id: string;
  name: string;
  caption: string;
  datatype: string;
  allowed: Allowed;
  value: Scalar;
  aliases?: MemberAlias[];
}

export interface FieldFilter {
  kind: "categorical" | "range" | "top_n" | "condition" | "relative_date";
  id: string;
  field: FieldUse;
  stage: string;
  mode?: "include" | "exclude" | "all";
  values?: Scalar[];
  ranges?: MemberRange[];
  /** 開啟報表時篩選到最新的值（伺服器開啟報表時已代入目前的最大值） */
  latest?: boolean;
  min?: Scalar;
  max?: Scalar;
  include_null?: boolean;
  /** 篩選群組：同一群組的篩選一起變更（套用到選取的工作表、全域篩選） */
  group?: string | null;
  /** 條件篩選的公式 */
  condition?: string;
  /** 相對日期：期間與範圍（例如最近 3 個月為 month、-2、0） */
  period?: "year" | "quarter" | "month" | "week" | "day";
  first?: number;
  last?: number;
  /** 相對日期：false 時只保留到基準日（年初至今） */
  include_future?: boolean;
  anchor?: string | null;
}

/** 多欄位篩選：篩選動作的目標、排除選取的標記 */
export interface TupleFilter {
  kind: "tuple";
  id: string;
  fields: FieldUse[];
  stage: string;
  mode: "include" | "exclude" | "all";
  tuples: Scalar[][];
  action: string | null;
  /** 跨資料源的篩選動作：fields 各欄位在來源工作表的資料源中對應的欄位 id */
  source_fields?: string[] | null;
  group?: string | null;
}

export type Filter = FieldFilter | TupleFilter;

/** 篩選動作：選取（或滑過）來源工作表的標記時，以標記的欄位值篩選目標工作表 */
export interface UrlField {
  placeholder: string;
  /** 欄位鍵；參數為 param:<參數 id> */
  key: string;
}

export interface UrlAction {
  template: string;
  fields: UrlField[];
  escape: boolean;
  delimiter: string;
  /** 開啟的位置：auto＝dashboard 上有網頁物件時載入其中，否則新分頁；browser＝新分頁；zone＝指定的網頁物件 */
  target?: "auto" | "browser" | "zone";
  /** target 為 zone 時，網頁物件的區塊 id */
  zone?: string | null;
}

export interface ParameterAction {
  parameter: string;
  /** 來源欄位的欄位鍵 */
  field: string;
  aggregation: string;
  clearing: "keep" | "assign";
  clear_value: Scalar;
}

export interface SetAction {
  target: string;
  behavior: "assign" | "add" | "remove";
  clearing: "keep" | "add_all" | "remove_all";
}

export interface Action {
  id: string;
  name: string;
  caption: string;
  kind: "filter" | "highlight" | "url" | "parameter" | "navigate" | "set";
  url?: UrlAction | null;
  parameter?: ParameterAction | null;
  /** 集合動作：以選取的標記改變集合的成員 */
  set_action?: SetAction | null;
  /** 醒目提示動作：比對的欄位（欄位的顯示名稱）；空的表示所有欄位 */
  highlight?: { fields: string[] } | null;
  /** 切換動作的目標工作表 */
  target_worksheet?: string | null;
  /** 切換動作的目標 Story */
  target_story?: string | null;
  activation: "select" | "hover" | "menu";
  /** 只在這個 dashboard 上執行；null 表示任何地方都執行 */
  dashboard: string | null;
  sources: string[];
  targets: string[];
  /** 目標是另一個 dashboard 時，執行後切換過去 */
  target_dashboard: string | null;
  clearing: "show_all" | "exclude_all" | "keep";
  single_select: boolean;
}

export interface Worksheet {
  id: string;
  name: string;
  /** 這張工作表的動畫（格式＞動畫；沒有設定的項目沿用活頁簿的預設，見 markAnimation.ts） */
  animation?: AnimationSetting | null;
  /** 自訂的標題（各段文字，可以代入參數與欄位的值）；空的時標題就是工作表的名稱 */
  title?: unknown[];
  datasource: string;
  filters: Filter[];
  /** 頁面架：每一頁是這個維度的一個值 */
  pages?: FieldUse | null;
  /** 工作表上顯示的篩選與參數控制項（顯示篩選、顯示參數） */
  controls?: SheetControl[];
  /** 存檔時的頁；null 為第一頁 */
  page?: Scalar;
  /** 隱藏的工作表：檢視器的工作表清單不列出（編輯時仍看得到） */
  hidden?: boolean;
  /** 工作表分頁的顏色 */
  tab_color?: string | null;
}

export type ZoneKind =
  | "container"
  | "worksheet"
  | "filter"
  | "parameter"
  | "legend"
  | "page"
  | "highlighter"
  | "text"
  | "image"
  | "title"
  | "blank"
  | "button"
  | "web"
  /** 集合控制項（顯示集合）：field 為集合欄位 */
  | "set";

/** dashboard 按鈕：導覽、顯示或隱藏區塊、匯出。 */
export interface Button {
  action: "navigate" | "toggle" | "export";
  target_dashboard: string | null;
  target_worksheet: string | null;
  /** 導覽到 Story */
  target_story?: string | null;
  zones: string[];
  export: "pdf" | "image" | "powerpoint" | null;
  caption: string | null;
  tooltip: string | null;
  /** .twbx 內的圖片；toggle 時為區塊顯示中的圖片 */
  image: string | null;
  image_hidden: string | null;
  color: string | null;
  background: string | null;
}

/** 一段文字的格式（Tableau 格式化文字的 run） */
export interface TextStyle {
  bold?: boolean | null;
  italic?: boolean | null;
  underline?: boolean | null;
  /** 字級（pt） */
  size?: number | null;
  color?: string | null;
  font?: string | null;
  align?: "left" | "center" | "right" | null;
}

/** 文字物件與標題的一段：文字或參數的值 */
export interface ZoneTextRun {
  text?: string | null;
  parameter?: string | null;
  style?: TextStyle | null;
}

/** 篩選控制項的自訂：值的範圍（內容中的所有值）與顯示的項目。 */
export interface ControlOptions {
  context_values?: boolean;
  show_all?: boolean;
  show_search?: boolean;
  show_exclude?: boolean;
  /** 篩選卡的選單上有「包含值／排除值」（預設有；作者關掉「顯示包含／排除」時為 false） */
  menu_exclude?: boolean;
  show_apply?: boolean;
}

/** 工作表上顯示的控制項：單獨檢視工作表時顯示在檢視的旁邊。 */
export interface SheetControl {
  kind: "filter" | "parameter" | "set";
  field?: FieldUse | null;
  parameter?: string | null;
  control: string;
  relevant?: boolean;
  options?: ControlOptions | null;
}

/** 工作表的顯示大小（Tableau 的「調整」）。 */
export type FitMode = "standard" | "fit_width" | "fit_height" | "entire_view";

/** 區塊的格式：外距（框線之外）、框線、背景與內距（框線之內），單位為像素；依序為上、右、下、左。 */
export interface ZoneStyle {
  background: string | null;
  border: "none" | "solid" | "dashed" | "dotted";
  border_width: number;
  border_color: string | null;
  margin: [number, number, number, number];
  padding: [number, number, number, number];
}

export interface Zone {
  id: string;
  kind: ZoneKind;
  x: number;
  y: number;
  w: number;
  h: number;
  worksheet: string | null;
  field: FieldUse | null;
  parameter: string | null;
  control: string | null;
  legend: string | null;
  text: string | null;
  /** 文字物件與標題的內容（參數換成目前的值、附格式）；空的時只用 text */
  content?: ZoneTextRun[];
  image: string | null;
  button?: Button | null;
  /** 網頁區塊的網址 */
  url?: string | null;
  children: Zone[];
  /** container 的排列：tiled＝各自定位，horizontal／vertical＝沿方向排列 */
  layout?: "tiled" | "horizontal" | "vertical" | null;
  /** 固定大小（像素），沿父容器的排列方向 */
  fixed?: number | null;
  /** 水平或垂直容器的「平均分配內容」 */
  distribute?: boolean;
  /** 篩選控制項「只顯示相關的值」 */
  relevant?: boolean;
  /** 篩選控制項的自訂 */
  options?: ControlOptions | null;
  /** 工作表區塊是否顯示說明（Caption） */
  show_caption?: boolean;
  hidden?: boolean;
  show_title?: boolean;
  /** 沒有時表示沒有外距、內距、框線與背景 */
  style?: ZoneStyle | null;
  /** 工作表區塊中的顯示大小；沒有時依工作表本身 */
  fit?: FitMode | null;
  source_ref: string;
}

export interface Size {
  width: number;
  height: number;
}

export type Device = "desktop" | "tablet" | "phone";

/** 裝置專屬版面：手機、平板或桌面上改用的版面（區塊參照預設版面上同樣的工作表與控制項） */
export interface DeviceLayout {
  device: Device;
  /** default：與預設版面相同；fit_width：寬度隨畫面、高度固定（上下捲動） */
  sizing: "default" | "fixed" | "automatic" | "fit_width";
  size: Size;
  auto_generated?: boolean;
  zones: Zone[];
}

export interface Dashboard {
  id: string;
  name: string;
  size: Size;
  sizing?: "fixed" | "automatic" | "range";
  min_size?: Size | null;
  max_size?: Size | null;
  /** dashboard 的背景顏色；沒有時為白色 */
  background?: string | null;
  /** 文字物件與標題沒有指定字型、顏色時用的字型與顏色（活頁簿格式的「全部」字型） */
  text_font?: string | null;
  text_color?: string | null;
  zones: Zone[];
  layouts?: DeviceLayout[];
}

export interface Unsupported {
  source_ref: string;
  reason: string;
}

/** 故事點記下的篩選動作選取：以這些標記執行動作（篩選目標工作表） */
export interface StoryAction {
  action: string;
  marks: Mark[];
}

/** 故事點記下的工作表篩選：取代同一欄位的篩選 */
export interface StoryFilter {
  worksheet: string;
  field: FieldUse;
  /** range：一段範圍（滑桿、日期範圍），min、max 為 null 表示該側不設限 */
  mode: "include" | "exclude" | "range";
  values: Scalar[];
  min?: Scalar;
  max?: Scalar;
  /** range：範圍之外也保留 Null 值；null 或省略表示與工作表的篩選相同 */
  include_null?: boolean | null;
}

/** 故事點記下的工作表狀態（排序、欄列架、註解、座標軸與地圖的範圍）：由查詢服務套用（QueryState.story） */
export interface StorySheet {
  worksheet: string;
}

/** 故事點上的文字物件：浮在故事點內容上的說明文字（位置與大小為像素） */
export interface StoryNote {
  text: ZoneTextRun[];
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Story 的格式：底色、標題、導覽與文字物件的樣式 */
export interface StoryFormat {
  background?: string | null;
  title_color?: string | null;
  title_size?: number | null;
  title_align?: "left" | "center" | "right" | null;
  navigator_background?: string | null;
  navigator_color?: string | null;
  note_background?: string | null;
  note_color?: string | null;
}

/** 故事點記下的選取：工作表上醒目顯示的標記 */
export interface StorySelection {
  worksheet: string;
  marks: Mark[];
}

/** 故事點：顯示一個 dashboard 或工作表，以及與預設不同的篩選與選取 */
export interface StoryPoint {
  id: string;
  caption: string;
  dashboard: string | null;
  worksheet: string | null;
  actions: StoryAction[];
  filters: StoryFilter[];
  selections: StorySelection[];
  /** 故事點記下的參數值 */
  parameters?: Record<string, Scalar>;
  /** 故事點改過的 dashboard 文字物件：區塊 id → 內容 */
  texts?: Record<string, ZoneTextRun[]>;
  /** 故事點上的文字物件 */
  notes?: StoryNote[];
  /** 故事點記下的頁面架目前的頁：工作表 id → 頁面欄位的值 */
  pages?: Record<string, Scalar>;
  /** 故事點記下的工作表狀態 */
  sheets?: StorySheet[];
}

export interface Story {
  id: string;
  name: string;
  /** 標題的文字；null 表示不顯示標題 */
  title: string | null;
  size: { width: number; height: number };
  navigation: "caption" | "number" | "dots";
  arrows: boolean;
  /** Story 的格式；null 為預設 */
  format?: StoryFormat | null;
  points: StoryPoint[];
  /** 開啟時顯示的故事點；null 表示第一個 */
  active: string | null;
}

export interface IR {
  ir_version: string;
  /** animation：活頁簿預設的動畫（格式＞動畫）；沒有時為關 */
  workbook: { id: string; name: string; animation?: AnimationSetting | null };
  datasources: Datasource[];
  parameters: Parameter[];
  worksheets: Worksheet[];
  dashboards: Dashboard[];
  actions: Action[];
  stories?: Story[];
  unsupported: Unsupported[];
}

// ---------------------------------------------------------------- 查詢服務

export interface FilterValue {
  mode?: "include" | "exclude" | "all";
  values?: Scalar[];
  min?: Scalar;
  max?: Scalar;
  /** 相對日期篩選的設定（檢視者在控制項上改的） */
  relative?: RelativeValue;
  /** 萬用字元比對：比對方式與輸入的文字（條件的公式由查詢服務產生） */
  pattern?: PatternValue;
  /** 工作表原本的篩選中連續的成員（只用於顯示控制項的勾選，不送給查詢服務） */
  ranges?: MemberRange[];
}

/** 相對日期：基準日所在期間往前（負數）或往後的 first 到 last 個期間，例如最近 3 個月為 month、-2、0 */
export interface RelativeValue {
  period: "year" | "quarter" | "month" | "week" | "day";
  first: number;
  last: number;
  /** false 時只保留到基準日（年初至今） */
  include_future: boolean;
}

/** 萬用字元比對（不分大小寫）；text 是空的時不比對 */
export interface PatternValue {
  match: "contains" | "starts" | "ends" | "exact";
  text: string;
  exclude: boolean;
}

/** 檢視者在檢視上改的排序：field 是被排序的維度，by 是排序依據的量值的欄位鍵（null 為字母順序），order 為 null 是清除 */
export interface SortValue {
  field: string;
  by: string | null;
  order: "asc" | "desc" | null;
  /** 依量值排序時是否為巢狀排序（預設是）：從欄位標籤選一個量值排序時不是 */
  nested?: boolean;
  /** 從標題排序：排序值只取這些維度成員的資料 */
  within?: SortMember[];
}

/** 從標題排序時限定的維度成員 */
export interface SortMember {
  key: string;
  value: Scalar;
}

/** 檢視上可以放排序圖示的地方與目前的排序（tmig.planner.viewsort 的 sort_info） */
export interface SortInfo {
  /** 作者有沒有關掉排序控制項（工作表選單的「顯示排序控制項」）；false 時沒有任何圖示 */
  enabled?: boolean;
  /** 量值的座標軸：key 是量值的欄位鍵，field、label 是被排序的維度 */
  axes: { key: string; shelf: "rows" | "columns"; field: string; label: string; order: "asc" | "desc" | null }[];
  /** 離散維度的欄位標籤：依字母順序（order），或從選單選一個量值（choices）排序——by 是目前依哪一個量值 */
  labels: {
    key: string;
    shelf: "rows" | "columns";
    field: string;
    label: string;
    order: "asc" | "desc" | null;
    choices?: { key: string; label: string }[];
    by?: { key: string; order: "asc" | "desc" } | null;
  }[];
  /** 維度成員的標題：shelf 上這些維度（keys，由外層到內層）的標題可以排序對面架上的維度 field，依量值 by */
  headers?: { shelf: "rows" | "columns"; keys: string[]; field: string; label: string; by: string; by_label: string }[];
  /** 目前限定成員的排序（從標題排的） */
  scoped?: { field: string; by: string; order: "asc" | "desc"; within: SortMember[] }[];
  /** Measure Names 的標題：各量值的欄位鍵（依 Measure Values 卡上的順序）與被排序的維度 */
  measure_names: {
    shelf: "rows" | "columns";
    field: string;
    label: string;
    keys: (string | null)[];
    orders: ("asc" | "desc" | null)[];
  } | null;
}

/** 連續的一段成員（含頭尾） */
export interface MemberRange {
  start: Scalar;
  end: Scalar;
}

/** 選取的一個標記：欄位鍵 → 值 */
export type Mark = Record<string, Scalar>;

/** 集合的成員：include 為列出的成員在集合中，exclude 為列出的以外在集合中 */
export interface SetValue {
  mode: "include" | "exclude";
  members: Scalar[][];
}

export interface QueryState {
  filters: Record<string, FilterValue>;
  parameters: Record<string, Scalar>;
  /** 篩選動作的選取：動作 id → 選取的標記 */
  actions?: Record<string, Mark[]>;
  /** 集合動作改變後的成員：集合 id → 成員 */
  sets?: Record<string, SetValue>;
  /** 相對日期篩選的基準日（yyyy-mm-dd）；省略時由查詢服務決定 */
  today?: string | null;
  /** 頁面架目前的頁：工作表 id → 頁面欄位的值 */
  pages?: Record<string, Scalar>;
  /** 階層的切入：欄、列架上一組階層欄位最上層的欄位鍵 → 向下多顯示的層數（負數收合存檔時的下層） */
  drill?: Record<string, number>;
  /** 在另一張工作表的工具提示中顯示（Viz in Tooltip）：來源工作表與滑過的標記 */
  tooltip?: { source: string; mark: Mark } | null;
  /** 地圖平移、縮放後的顯示範圍（只影響地圖的繪製） */
  viewport?: { west: number; south: number; east: number; north: number } | null;
  /** 工具提示的「只保留」「排除」：依序套用在這張工作表上 */
  marks?: MarkSelection[];
  /** 在故事點中顯示：查詢服務套用故事點記下的工作表狀態 */
  story?: { story: string; point: string };
  /** 檢視者在檢視上改的排序 */
  sorts?: SortValue[];
}

/** 工具提示的命令按鈕：只保留或排除選取的標記 */
export interface MarkSelection {
  mode: "keep" | "exclude";
  marks: Mark[];
}

/** 工具提示中的工作表（Viz in Tooltip）：滑過標記時顯示，以標記的值篩選 */
export interface TooltipSheetInfo {
  worksheet: string;
  name: string;
  max_width: number;
  max_height: number;
}

/** 檢視器的切入控制項：工作表欄、列架上可以向下切入或向上收合的一組階層 */
export interface DrillControl {
  /** 這組階層最上層的欄位鍵（QueryState.drill 的鍵） */
  key: string;
  shelf: "rows" | "columns";
  /** 目前顯示的最下層，例如 Sub-Category、QUARTER(Order Date) */
  label: string;
  /** 最上層 */
  head: string;
  /** 向下切入時加入（或日期值改成）的下一層 */
  next: string | null;
  /** 目前切入的層數 */
  delta: number;
  can_down: boolean;
  can_up: boolean;
}

export interface WorkbookSummary {
  id: string;
  workbook: string;
  name: string;
  dashboards: { id: string; name: string }[];
  /** hidden：隱藏的工作表（只在 dashboard、Story 中使用），清單不列出 */
  worksheets: { id: string; name: string; hidden?: boolean }[];
  stories?: { id: string; name: string }[];
  unsupported: number;
  /** 所在的 Project（id 與完整的名稱，例如「Sales / 華北」）；沒有 Project 的報表為 null */
  project?: string | null;
  project_name?: string | null;
  /** 擁有者的使用者名稱 */
  owner?: string | null;
  /** 最後修改的時間：發布的報表是目前這一版的發布時間，其餘是報表定義的修改時間 */
  modified_at?: string | null;
  /** 最近 90 天的檢視次數；伺服器沒有使用紀錄時為 null */
  visits?: number | null;
  /** 發布到報表庫的報表（fixtures 的報表為 null） */
  published?: {
    project: string;
    project_name: string;
    version: number;
    published_at: string;
    publisher: string;
    can_download: boolean;
    can_overwrite: boolean;
  } | null;
}

/** 探索依 Project 瀏覽：看得到的報表所在的 Project 與它們的上層（站台管理員是全部的 Project）。 */
export interface ProjectInfo {
  id: string;
  name: string;
  parent: string | null;
  /** 完整的名稱，例如「Sales / 華北」 */
  path: string;
  owner?: string | null;
}

export interface CaseInfo {
  name: string;
  note: string | null;
  url_params: Record<string, Scalar>;
  state: QueryState;
}

/** Tableau 的網址（/views/<workbook>/<view>）對應的報表與 view；找到報表但找不到 view 時 kind、id 為 null。 */
export interface TableauView {
  workbook: string;
  name: string;
  matched: "exported" | "name";
  kind: "d" | "s" | "story" | null;
  id: string | null;
  view_name: string | null;
  view_matched: "exported" | "name" | null;
}

/** 檢視的網址參數（Tableau 的 ?欄位=值）轉成的狀態，與沒有套用的參數（名稱與原因）。 */
export interface UrlState {
  state: QueryState;
  applied: string[];
  ignored: { name: string; reason: string }[];
}

export interface RenderResponse {
  worksheet: string;
  name?: string;
  /** 工作表的標題：自訂標題代入目前的參數值；沒有自訂標題時為工作表名稱 */
  title?: string;
  /** 工作表的說明（Caption）：自訂的文字或自動產生的說明 */
  caption?: string | null;
  /** 工作表本身是否顯示說明（單獨檢視時；dashboard 的區塊各自決定） */
  caption_shown?: boolean;
  /** 工作表是否顯示摘要卡（各量值的筆數、總和、平均、最小值、最大值與中位數） */
  summary_shown?: boolean;
  rows: number;
  mark?: string;
  spec: Record<string, unknown> | null;
  unsupported: string | null;
  /** 畫圖的附註：全部（編輯器列出來） */
  notes: string[];
  /** 附註中「作者要的東西沒有畫出來、算不出來或畫得不同」的那些：檢視器在工作表上標示（其餘是單純的說明） */
  warnings?: string[];
  applied?: string[];
  skipped?: string[];
  /** 階層的切入控制項（依存檔的工作表） */
  drill?: DrillControl[];
  /** 檢視上可以排序的座標軸、欄位標籤與目前的排序 */
  sorting?: SortInfo | null;
  /** 相對日期篩選實際的日期範圍：欄位鍵 → 開始與結束日（含） */
  relative_dates?: Record<string, { start: string; end: string }>;
  /** 工具提示中的工作表 */
  tooltip_sheets?: TooltipSheetInfo[];
  table?: { keys: string[]; headers: string[]; rows: string[][]; raw: string[][]; roles?: string[] };
  /** 叢集與預測的模型摘要（編輯器的「描述叢集」「描述預測」） */
  describe?: { cluster?: unknown; forecast?: unknown };
}

export type Domain =
  | { kind: "values"; values: Scalar[] }
  | { kind: "range"; min: Scalar; max: Scalar };

// ---------------------------------------------------------------- 身分驗證

export interface UserInfo {
  username: string;
  full_name: string | null;
  domain: string | null;
  groups: string[];
  /** Tableau 的站台角色（使用者目錄中有時） */
  site_role?: string | null;
  /** 站台管理員：可以使用站台管理 */
  admin?: boolean;
}

/** /api/me：身分驗證的模式與目前的登入者 */
export interface Me {
  /** desktop：桌面版的本機引擎（登入者為作業系統的帳號） */
  mode: "none" | "dev" | "proxy" | "oidc" | "desktop";
  user: UserInfo | null;
  /** oidc：登入的網址 */
  login?: string;
  /** dev：可以切換的使用者 */
  users?: string[];
  /** 已經驗證過身分、但這個帳號不能使用時的原因（例如 SSO 的帳號不在使用者目錄中）；這時 user 為 null */
  denied?: string;
}

/** 桌面版開啟中的檔案 */
export interface DesktopDocument {
  id: string;
  name: string;
  /** 開啟的檔案 */
  source: string;
  kind: "twbx" | "twb" | "package";
  /** 最近一次存成的報表套件 */
  saved: string | null;
  /** 編輯器改過、還沒儲存 */
  modified?: boolean;
  /** 從伺服器開啟或發布到伺服器的報表；version 為之後發布時的基準版本 */
  server?: {
    url: string;
    report: string;
    version: number;
    project: string;
    project_name: string;
    name: string;
  } | null;
}

export interface DesktopOpened {
  document: DesktopDocument;
  already_open: boolean;
  unsupported_count: number;
  unsupported: string[];
}

export interface DesktopSaved {
  document: DesktopDocument;
  path: string;
  size: number;
  datasources: string[];
  files: string[];
  missing_files: string[];
}

/** 桌面版連到的伺服器 */
export interface ServerStatus {
  url: string | null;
  username: string | null;
  name: string | null;
  signed_in: boolean;
  /** 正在等使用者在瀏覽器中核准 */
  pending: boolean;
  error: string | null;
}

export interface ServerProject {
  id: string;
  name: string;
  path: string;
  can_publish: boolean;
}

/** 伺服器上的 Published Data Source（桌面版用到的部分） */
export interface ServerDatasource {
  id: string;
  name: string;
  content_url: string;
  project: string;
  project_path: string;
  version: number;
  extract: boolean;
  can: Record<string, boolean>;
}

/** 桌面版：報表的資料源，與已經連到的伺服器上的資料源（看得到時） */
export interface DesktopDatasource {
  id: string;
  caption: string;
  connection: "extract" | "live" | "file";
  /** 連到的伺服器上的資料源的網址名稱 */
  content_url: string | null;
  server: ServerDatasource | null;
}

export interface DatasourcePublishResult {
  datasource: ServerDatasource;
  /** 報表改用了發布的資料源 */
  linked: boolean;
  address: string;
}

export interface ServerReport {
  id: string;
  name: string;
  project: string;
  project_name: string;
  owner: string;
  version: number;
  published_at: string;
  publisher: string;
  comment: string;
  url: string;
  can_download: boolean;
  can_overwrite: boolean;
}

export interface VersionRecord {
  version: number;
  published_at: string;
  publisher: string;
  comment: string;
  size: number;
  sha256: string;
  restored_from: number | null;
}

export interface ReportDetail extends ServerReport {
  /** 由新到舊 */
  versions: VersionRecord[];
}

export interface ReportChange {
  kind: "datasource" | "field" | "parameter" | "worksheet" | "dashboard" | "action" | "story";
  id: string;
  name: string;
  change: "added" | "removed" | "changed";
  parent: string | null;
  text: string;
}

export interface CheckProblem {
  level: "error" | "warning";
  message: string;
  worksheet: string | null;
}

export interface PublishResult {
  report: ServerReport;
  version: VersionRecord;
  problems: CheckProblem[];
  /** 伺服器上的報表網址（桌面版） */
  address?: string;
}

/** 發布或回復失敗時伺服器回應的 detail */
export interface PublishFailure {
  error: "exists" | "conflict" | "checks" | "package" | "name" | "project" | "comment" | "too_large";
  message: string;
  problems?: CheckProblem[];
  report?: ServerReport | null;
  latest?: VersionRecord;
  base_version?: number | null;
  server_changes?: ReportChange[];
  local_changes?: ReportChange[];
  overwrite_changes?: ReportChange[];
}

export interface DesktopToken {
  id: string;
  label: string;
  created_at: string;
  expires_at: string;
  last_used_at: string | null;
  current: boolean;
}

/** 資料源分頁：連線、資料表與關聯、欄位與資料源篩選（與完整的報表定義相同要下載 workbook 的權限）。 */
export interface DatasourceConnection {
  kind: "extract" | "live" | "file";
  /** 檔案型資料源（Excel、文字檔）在 .twbx 內的檔案 */
  files?: string[];
  /** 跨資料庫的 join：檔案型資料源中也有資料庫的資料表 */
  federated?: boolean;
  /** 跨資料庫的 join 中各資料庫的連線 */
  connections?: DatasourceConnection[];
  /** 連線類型的顯示名稱，例如「Tableau 萃取（Hyper）」「PostgreSQL」 */
  type: string;
  file?: string;
  table?: string;
  /** 萃取的來源資料庫 */
  source?: DatasourceConnection | null;
  refresh?: string | null;
  row_limit?: number | null;
  dbclass?: string;
  connection_id?: string;
  server?: string | null;
  port?: number | null;
  database?: string | null;
  schema?: string | null;
  http_path?: string | null;
  authentication?: string | null;
  supported?: boolean;
}

export interface DatasourceTable {
  /** Relationship 模型的邏輯資料表 id；單一資料表或 join 樹時為 null */
  id: string | null;
  caption: string;
  physical: { name: string; source: string; sql: string | null }[];
  joins: { type: string; label: string; left: string[]; right: string[]; on: string[] }[];
}

export interface DatasourceField {
  id: string;
  caption: string;
  name: string;
  role: "dimension" | "measure";
  datatype: string;
  kind: "column" | "calc" | "set";
  table: string | null;
  column: string | null;
  formula: string | null;
  default_agg: string | null;
  format: string | null;
  hidden: boolean;
  aliases: number;
}

export interface DatasourceSummary {
  id: string;
  caption: string;
  name: string;
  connection: DatasourceConnection;
  published: { content_url: string; site: string | null; revision: string | null } | null;
  model: boolean;
  tables: DatasourceTable[];
  relationships: { left: string; right: string; on: string[] }[];
  fields: DatasourceField[];
  filters: { id: string; stage: "extract" | "datasource"; text: string }[];
}

/** 資料源分頁的資料預覽：前 limit 列原始資料（套用資料源篩選與列層級權限）。 */
export interface DatasourcePreview {
  datasource: string;
  table: string | null;
  columns: { field: string; caption: string; datatype: string; role: string; calculated: boolean }[];
  rows: Scalar[][];
  /** 資料源篩選後的總列數（萃取）；Live 連線為 null */
  total: number | null;
  limit: number;
}
