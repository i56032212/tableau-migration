// 檢視上的排序圖示（Tableau：滑到座標軸、標題或欄位標籤上出現排序圖示，點了排序）：
// - 量值的座標軸標題、Measure Names 的標題：以這個量值排序對面架上最內層的維度——點一下由大到小、再點一下由小到大、
//   第三下清除（Tableau 的說明 Sort Data in a Visualization：所有情況都是這個順序）
// - 離散維度的座標軸標題（欄位標籤）：依字母順序——Z→A、A→Z、清除
// 可以排序的地方與目前的排序由查詢服務給（RenderResponse.sorting，tmig.planner.viewsort）；這裡在畫好的圖上找出
// 對應的文字，在旁邊放按鈕。按鈕是疊在圖上的 HTML 元素：滑鼠在圖上時才顯示，正在排序的一直顯示。

import { headersOf, mainEncoding, MEASURE_NAMES_KEY } from "./headerDrag";
import { nextOrder } from "./state";
import type { SortInfo, SortValue } from "./types";

type Spec = Record<string, any>;
type Order = "asc" | "desc" | null;

interface Target {
  element: Element;
  /** 圖示旁邊的文字（座標軸的標題、量值的名稱） */
  text: string;
  /** 被排序的維度的名稱 */
  label: string;
  kind: "measure" | "alphabetic";
  order: Order;
  sort: (order: Order) => SortValue;
}

/** 座標軸的尺度名稱（x、concat_0_y、layer_1_y…）→ 它所屬的那一格的編碼與是 x 還是 y。 */
function encodingOf(spec: Spec, scale: unknown): { encoding: Record<string, any>; channel: "x" | "y" } | null {
  if (typeof scale !== "string") return null;
  const parts = scale.split("_");
  const channel = parts.pop();
  if (channel !== "x" && channel !== "y") return null;
  let node: Spec | undefined = spec;
  for (let i = 0; i < parts.length && node; i++) {
    const name = parts[i];
    if (name === "child") node = node.spec;
    else if (name === "concat") node = (node.hconcat ?? node.vconcat ?? node.concat)?.[Number(parts[++i])];
    else if (name === "layer") node = node.layer?.[Number(parts[++i])];
    else return null;
  }
  if (!node) return null;
  const encoding = node.encoding?.[channel] ? node.encoding : mainEncoding(node);
  return encoding?.[channel] ? { encoding, channel } : null;
}

/** 畫好的圖上可以放排序圖示的文字。 */
export function sortTargets(
  svg: SVGSVGElement,
  spec: Spec,
  records: Record<string, unknown>[],
  dimensions: Record<string, string>,
  measures: Record<string, string>,
  sorting: SortInfo,
): Target[] {
  const out: Target[] = [];
  const axes = new Map(sorting.axes.map((a) => [a.key, a]));
  const labels = new Map(sorting.labels.map((l) => [l.key, l]));
  svg.querySelectorAll("g.role-axis-title > text").forEach((element) => {
    const text = element.textContent?.trim() ?? "";
    const item = (element as any).__data__;
    const found = text ? encodingOf(spec, item?.mark?.group?.datum?.scale) : null;
    if (!found) return;
    const field = found.encoding[found.channel].field;
    if (typeof field !== "string") return;
    const axis = axes.get(measures[field]);
    if (axis) {
      out.push({ element, text, label: axis.label, kind: "measure", order: axis.order, sort: (order) => ({ field: axis.field, by: axis.key, order }) });
      return;
    }
    const column = field in dimensions ? field : field.endsWith("_label") && field.slice(0, -6) in dimensions ? field.slice(0, -6) : null;
    const label = column ? labels.get(dimensions[column]) : undefined;
    if (label) out.push({ element, text, label: label.label, kind: "alphabetic", order: label.order, sort: (order) => ({ field: label.field, by: null, order }) });
  });
  const names = sorting.measure_names;
  if (names) {
    const seen = new Set<number>();
    for (const header of headersOf(svg, spec, records, dimensions)) {
      if (header.key !== MEASURE_NAMES_KEY || header.where !== names.shelf || typeof header.value !== "number") continue;
      const key = names.keys[header.value];
      if (!key || seen.has(header.value)) continue;
      seen.add(header.value);
      const index = header.value;
      out.push({
        element: header.element,
        text: header.element.textContent?.trim() ?? "",
        label: names.label,
        kind: "measure",
        order: names.orders[index] ?? null,
        sort: (order) => ({ field: names.field, by: key, order }),
      });
    }
  }
  return out;
}

const SIZE = 14;
const ORDER_TEXT = { measure: { desc: "由大到小", asc: "由小到大" }, alphabetic: { asc: "A 到 Z", desc: "Z 到 A" } };

function button(target: Target, onSort: (sort: SortValue) => void): HTMLButtonElement {
  // Tableau 的說明（Sort Data in a Visualization）：所有情況都是點一下遞減、兩下遞增、三下清除；
  // 字母順序也一樣，第一下是遞減（Z 到 A）
  const next = nextOrder(target.order);
  const node = document.createElement("button");
  node.type = "button";
  node.className = "sort-button";
  node.dataset.sort = target.kind;
  node.dataset.sortText = target.text;
  if (target.order) node.dataset.order = target.order;
  const what = target.kind === "measure" ? `依「${target.text}」排序 ${target.label}` : `依字母順序排序 ${target.label}`;
  const now = target.order ? `目前${ORDER_TEXT[target.kind][target.order]}` : "目前沒有這樣排序";
  const then = next ? `點一下改成${ORDER_TEXT[target.kind][next]}` : "點一下清除排序";
  node.setAttribute("aria-label", `${what}（${now}）`);
  node.title = `${what}：${now}，${then}`;
  // 圖示是三條橫線，長短由樣式依 data-order 決定（由大到小：由長到短；由小到大：由短到長；還沒排序：一樣長）。
  // 不用 <svg>：圖裡多出別的 svg，會被「.chart svg」這樣的選取（測試、比對畫面的工具）一起選到
  for (let i = 0; i < 3; i++) node.appendChild(document.createElement("i"));
  // 不讓圖把這一下當成框選或點選標記
  node.addEventListener("mousedown", (event) => event.stopPropagation());
  node.addEventListener("click", (event) => {
    event.stopPropagation();
    onSort(target.sort(next));
  });
  return node;
}

/** 按鈕放在文字的旁邊：橫的文字放在右邊，直的（轉了 90 度的座標軸標題）放在上面。box、frame 是視窗座標。 */
function position(box: DOMRect, frame: DOMRect, scrollLeft: number, scrollTop: number): { left: number; top: number } {
  const vertical = box.height > box.width * 1.5;
  const left = vertical ? box.left + (box.width - SIZE) / 2 : box.right + 3;
  let top = vertical ? box.top - SIZE - 3 : box.top + (box.height - SIZE) / 2;
  if (vertical && top < frame.top) top = box.bottom + 3;
  return { left: left - frame.left + scrollLeft, top: top - frame.top + scrollTop };
}

/**
 * 在圖（chart 是 .chart 區塊，svg 是畫好的原圖）上放排序的按鈕；先清掉上一次放的。捲動時固定的標題（.frozen，原圖的
 * 複本）蓋住原圖的地方，按鈕放進那一塊固定的區域裡、跟著它固定。
 */
export function placeSortButtons(chart: HTMLElement, svg: SVGSVGElement, targets: Target[], onSort: (sort: SortValue) => void): void {
  chart.querySelectorAll(".sort-button").forEach((node) => node.remove());
  if (targets.length === 0) return;
  const frozen = Array.from(chart.querySelectorAll<HTMLElement>(".frozen")).sort(
    (a, b) => Number(b.style.zIndex || 0) - Number(a.style.zIndex || 0),
  );
  const index = new Map<Element, number>();
  if (frozen.length > 0) Array.from(svg.querySelectorAll("*")).forEach((element, i) => index.set(element, i));
  const copies = frozen.map((layer) => Array.from(layer.querySelector("svg")?.querySelectorAll("*") ?? []));
  const host = (svg.parentElement ?? chart) as HTMLElement;
  if (getComputedStyle(host).position === "static") host.style.position = "relative";
  for (const target of targets) {
    const node = button(target, onSort);
    let placed = false;
    for (let i = 0; i < frozen.length && !placed; i++) {
      const twin = copies[i][index.get(target.element) ?? -1];
      if (!twin) continue;
      const box = twin.getBoundingClientRect();
      const frame = frozen[i].getBoundingClientRect();
      // 以標題的中心判斷它在哪一層（文字的框常比字高，貼著固定區塊的邊時會超出一點）；最上面的那一層先比
      const x = (box.left + box.right) / 2;
      const y = (box.top + box.bottom) / 2;
      const inside = x >= frame.left && x <= frame.right && y >= frame.top && y <= frame.bottom;
      if (!inside || box.width === 0) continue;
      const at = position(box, frame, 0, 0);
      Object.assign(node.style, { left: `${at.left}px`, top: `${at.top}px`, pointerEvents: "auto" });
      frozen[i].appendChild(node);
      placed = true;
    }
    if (placed) continue;
    const box = target.element.getBoundingClientRect();
    if (box.width === 0 && box.height === 0) continue;
    const at = position(box, host.getBoundingClientRect(), host.scrollLeft, host.scrollTop);
    Object.assign(node.style, { left: `${at.left}px`, top: `${at.top}px` });
    host.appendChild(node);
  }
}
