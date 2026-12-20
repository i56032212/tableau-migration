// 檢視上的排序圖示（Tableau：滑到座標軸、標題或欄位標籤上出現排序圖示，點了排序）：
// - 量值的座標軸標題、Measure Names 的標題：以這個量值排序對面架上最內層的維度——點一下由大到小、再點一下由小到大、
//   第三下清除（Tableau 的說明 Sort Data in a Visualization：所有情況都是這個順序）
// - 維度成員的標題（例如欄標題「East」）：滑到標題上才出現；以這個成員的資料排序對面架上最內層的維度
// - 離散維度的欄位標籤（座標軸的標題、多層列標題上方的欄名）：依字母順序——Z→A、A→Z、清除；旁邊的 ▾ 選單可以改選
//   檢視上的一個量值，圖示換成長條，再點圖示才排序（與 Tableau 相同：選了欄位只換圖示）
// 可以排序的地方與目前的排序由查詢服務給（RenderResponse.sorting，tmig.planner.viewsort）；這裡在畫好的圖上找出
// 對應的文字，在旁邊放按鈕。按鈕是疊在圖上的 HTML 元素：滑鼠在圖上時才顯示，正在排序的一直顯示。

import { fieldLabelsOf, headerAt, headersOf, mainEncoding, MEASURE_NAMES_KEY } from "./headerDrag";
import { nextOrder } from "./state";
import type { SortInfo, SortMember, SortValue } from "./types";

type Spec = Record<string, any>;
type Order = "asc" | "desc" | null;
type Kind = "measure" | "alphabetic" | "field" | "header";

interface Target {
  element: Element;
  /** 圖示旁邊的文字（座標軸的標題、量值的名稱、標題的成員） */
  text: string;
  /** 被排序的維度的名稱 */
  label: string;
  kind: Kind;
  /** 依什麼排序（按鈕的名稱） */
  what: string;
  order: Order;
  sort: (order: Order) => SortValue;
  /** 欄位標籤旁邊的選單：可以選來排序的量值與目前選的（null 是字母順序） */
  menu?: { field: string; choices: { key: string; label: string }[]; picked: string | null };
  /** 標題的圖示：滑到標題上才出現（正在以它排序的一直顯示） */
  hover?: boolean;
}

/** 欄位標籤的選單選了哪個量值（還沒排序時只記在畫面上）：圖的區塊 → 維度 → 量值的欄位鍵 */
const pickedFields = new WeakMap<HTMLElement, Map<string, string | null>>();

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

const sameWithin = (a: SortMember[], b: SortMember[]) =>
  a.length === b.length && a.every((m) => b.some((n) => n.key === m.key && JSON.stringify(n.value) === JSON.stringify(m.value)));

/** 畫好的圖上可以放排序圖示的文字。chart 是圖的區塊（記著欄位標籤的選單選了什麼）。 */
export function sortTargets(
  chart: HTMLElement,
  svg: SVGSVGElement,
  spec: Spec,
  records: Record<string, unknown>[],
  dimensions: Record<string, string>,
  measures: Record<string, string>,
  sorting: SortInfo,
): Target[] {
  if (sorting.enabled === false) return [];
  const out: Target[] = [];
  const axes = new Map(sorting.axes.map((a) => [a.key, a]));
  const labels = new Map(sorting.labels.map((l) => [l.key, l]));
  const scoped = sorting.scoped ?? [];
  const scopedOrder = (field: string, by: string, within: SortMember[]) =>
    scoped.find((s) => s.field === field && s.by === by && sameWithin(s.within, within))?.order ?? null;
  const remembered = pickedFields.get(chart);
  const labelTarget = (element: Element, text: string, label: SortInfo["labels"][number]): Target => {
    const choices = label.choices ?? [];
    // 目前依量值排序的就是選了它；依字母順序排序的是選了字母順序；都沒有時是檢視者在選單選的
    const wanted = label.by ? label.by.key : label.order ? null : (remembered?.get(label.field) ?? null);
    const choice = choices.find((c) => c.key === wanted) ?? null;
    const menu = choices.length > 0 ? { field: label.field, choices, picked: choice?.key ?? null } : undefined;
    if (choice)
      return {
        element,
        text,
        label: label.label,
        kind: "field",
        what: `依「${choice.label}」排序 ${label.label}`,
        order: label.by?.key === choice.key ? label.by.order : null,
        sort: (order) => ({ field: label.field, by: choice.key, order, nested: false }),
        menu,
      };
    return {
      element,
      text,
      label: label.label,
      kind: "alphabetic",
      what: `依字母順序排序 ${label.label}`,
      order: label.order,
      sort: (order) => ({ field: label.field, by: null, order }),
      menu,
    };
  };
  svg.querySelectorAll("g.role-axis-title > text").forEach((element) => {
    const text = element.textContent?.trim() ?? "";
    const item = (element as any).__data__;
    const found = text ? encodingOf(spec, item?.mark?.group?.datum?.scale) : null;
    if (!found) return;
    const field = found.encoding[found.channel].field;
    if (typeof field !== "string") return;
    const axis = axes.get(measures[field]);
    if (axis) {
      out.push({
        element,
        text,
        label: axis.label,
        kind: "measure",
        what: `依「${text}」排序 ${axis.label}`,
        order: axis.order,
        sort: (order) => ({ field: axis.field, by: axis.key, order }),
      });
      return;
    }
    const column = field in dimensions ? field : field.endsWith("_label") && field.slice(0, -6) in dimensions ? field.slice(0, -6) : null;
    const label = column ? labels.get(dimensions[column]) : undefined;
    if (label) out.push(labelTarget(element, text, label));
  });
  // 多層列標題上方的欄位標籤（每一層一個）
  for (const { element, key } of fieldLabelsOf(svg, records, dimensions)) {
    const label = labels.get(key);
    const text = element.textContent?.trim() ?? "";
    if (label && text) out.push(labelTarget(element, text, label));
  }
  const names = sorting.measure_names;
  const headerInfo = sorting.headers ?? [];
  if (!names && headerInfo.length === 0) return out;
  const seen = new Set<string>();
  for (const header of headersOf(svg, spec, records, dimensions)) {
    const text = header.element.textContent?.trim() ?? "";
    if (header.where === "legend" || !text) continue;
    if (header.key === MEASURE_NAMES_KEY) {
      // Measure Names 的標題：這個量值排序對面架上的維度；在外層成員之下時（例如地區之下的各量值）只取那個成員的資料
      if (!names || header.where !== names.shelf || typeof header.value !== "number") continue;
      const key = names.keys[header.value];
      const within = header.path.filter((p) => p.key !== MEASURE_NAMES_KEY);
      const id = JSON.stringify([header.value, within]);
      if (!key || seen.has(id)) continue;
      seen.add(id);
      const index = header.value;
      out.push({
        element: header.element,
        text,
        label: names.label,
        kind: "measure",
        what: `依「${text}」排序 ${names.label}`,
        order: within.length > 0 ? scopedOrder(names.field, key, within) : (names.orders[index] ?? null),
        sort: (order) => ({ field: names.field, by: key, order, ...(within.length > 0 ? { within } : {}) }),
      });
      continue;
    }
    // 維度成員的標題：這個成員（與它外層的成員）的資料排序對面架上的維度
    const info = headerInfo.find((h) => h.shelf === header.where && h.keys.includes(header.key));
    if (!info) continue;
    const within = header.path.filter((p) => info.keys.includes(p.key));
    if (!within.some((p) => p.key === header.key)) continue;
    const order = scopedOrder(info.field, info.by, within);
    out.push({
      element: header.element,
      text,
      label: info.label,
      kind: "header",
      what: `依「${text}」的 ${info.by_label} 排序 ${info.label}`,
      order,
      sort: (next) => ({ field: info.field, by: info.by, order: next, within }),
      hover: order === null,
    });
  }
  return out;
}

const SIZE = 14;
const MEASURE_TEXT = { desc: "由大到小", asc: "由小到大" };
const ORDER_TEXT: Record<Kind, { asc: string; desc: string }> = {
  measure: MEASURE_TEXT,
  field: MEASURE_TEXT,
  header: MEASURE_TEXT,
  alphabetic: { asc: "A 到 Z", desc: "Z 到 A" },
};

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
  const now = target.order ? `目前${ORDER_TEXT[target.kind][target.order]}` : "目前沒有這樣排序";
  const then = next ? `點一下改成${ORDER_TEXT[target.kind][next]}` : "點一下清除排序";
  node.setAttribute("aria-label", `${target.what}（${now}）`);
  node.title = `${target.what}：${now}，${then}`;
  if (target.kind === "alphabetic") {
    // 字母順序的圖示是兩個字母（Tableau 的 A-Z 圖示）：Z 到 A 時倒過來
    const letters = document.createElement("b");
    letters.textContent = target.order === "desc" ? "ZA" : "AZ";
    node.appendChild(letters);
  } else {
    // 圖示是三條橫線，長短由樣式依 data-order 決定（由大到小：由長到短；由小到大：由短到長；還沒排序：一樣長）。
    // 不用 <svg>：圖裡多出別的 svg，會被「.chart svg」這樣的選取（測試、比對畫面的工具）一起選到
    for (let i = 0; i < 3; i++) node.appendChild(document.createElement("i"));
  }
  // 不讓圖把這一下當成框選或點選標記
  node.addEventListener("mousedown", (event) => event.stopPropagation());
  node.addEventListener("click", (event) => {
    event.stopPropagation();
    onSort(target.sort(next));
  });
  return node;
}

/** 目前開著的欄位標籤選單（整個頁面只有一個）與它所在的圖 */
let openMenu: { chart: HTMLElement; close: () => void } | null = null;

/** 欄位標籤旁邊的選單按鈕：選「字母順序」或檢視上的一個量值；選了只換圖示，點圖示才排序。 */
function menuButton(chart: HTMLElement, target: Target, refresh: () => void): HTMLButtonElement {
  const menu = target.menu!;
  const node = document.createElement("button");
  node.type = "button";
  node.className = "sort-menu-button";
  node.dataset.sortText = target.text;
  node.textContent = "▾";
  node.setAttribute("aria-haspopup", "menu");
  node.setAttribute("aria-expanded", "false");
  node.setAttribute("aria-label", `選擇 ${target.label} 依什麼排序`);
  node.title = `選擇 ${target.label} 依什麼排序`;
  node.addEventListener("mousedown", (event) => event.stopPropagation());
  node.addEventListener("click", (event) => {
    event.stopPropagation();
    if (openMenu) {
      openMenu.close();
      return;
    }
    const popup = document.createElement("div");
    popup.className = "card-popup sort-menu";
    popup.setAttribute("role", "menu");
    popup.setAttribute("aria-label", `${target.label} 依什麼排序`);
    const group = document.createElement("div");
    group.className = "card-menu-group";
    popup.appendChild(group);
    const close = () => {
      popup.remove();
      node.setAttribute("aria-expanded", "false");
      document.removeEventListener("mousedown", outside, true);
      document.removeEventListener("keydown", key, true);
      openMenu = null;
    };
    const outside = (e: MouseEvent) => {
      if (e.target instanceof Node && !popup.contains(e.target) && e.target !== node) close();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    const options: { key: string | null; label: string }[] = [{ key: null, label: "字母順序" }, ...menu.choices];
    for (const option of options) {
      const item = document.createElement("button");
      item.type = "button";
      item.setAttribute("role", "menuitemradio");
      item.setAttribute("aria-checked", String(option.key === menu.picked));
      const check = document.createElement("span");
      check.className = "check";
      check.setAttribute("aria-hidden", "true");
      check.textContent = option.key === menu.picked ? "✓" : "";
      item.append(check, option.label);
      item.addEventListener("click", () => {
        const picked = pickedFields.get(chart) ?? new Map<string, string | null>();
        picked.set(menu.field, option.key);
        pickedFields.set(chart, picked);
        close();
        refresh();
      });
      group.appendChild(item);
    }
    const box = node.getBoundingClientRect();
    document.body.appendChild(popup);
    const width = popup.offsetWidth;
    const height = popup.offsetHeight;
    const up = box.bottom + height + 8 > window.innerHeight && box.top - height > 8;
    Object.assign(popup.style, {
      left: `${Math.max(8, Math.min(box.left, window.innerWidth - width - 8))}px`,
      top: `${up ? box.top - height - 1 : box.bottom + 1}px`,
    });
    node.setAttribute("aria-expanded", "true");
    document.addEventListener("mousedown", outside, true);
    document.addEventListener("keydown", key, true);
    openMenu = { chart, close };
  });
  return node;
}

/** 按鈕放在文字的旁邊：橫的文字放在右邊，直的（轉了 90 度的座標軸標題）放在上面。box、frame 是視窗座標。 */
function position(box: DOMRect, frame: DOMRect, scrollLeft: number, scrollTop: number, shift = 0): { left: number; top: number } {
  const vertical = box.height > box.width * 1.5;
  const left = vertical ? box.left + (box.width - SIZE) / 2 : box.right + 3 + shift;
  let top = vertical ? box.top - SIZE - 3 - shift : box.top + (box.height - SIZE) / 2;
  if (vertical && top < frame.top) top = box.bottom + 3 + shift;
  return { left: left - frame.left + scrollLeft, top: top - frame.top + scrollTop };
}

/** 把疊在圖上的元素放到圖裡某個元素的旁邊（捲動時固定的標題蓋住原圖的地方，放進那一塊固定的區域裡、跟著它固定）。 */
export interface Placer {
  place: (anchor: Element, node: HTMLElement, shift?: number) => boolean;
  /** 原圖的元素在各個固定區域（原圖的複本）裡對應的元素 */
  twins: (anchor: Element) => Element[];
}

/**
 * 準備放疊在圖上的元素：chart 是 .chart 區塊，svg 是畫好的原圖。捲動時固定的標題（.frozen，原圖的複本）蓋住原圖的
 * 地方，以複本中對應的元素定位。
 */
export function placer(chart: HTMLElement, svg: SVGSVGElement): Placer {
  const frozen = Array.from(chart.querySelectorAll<HTMLElement>(".frozen")).sort(
    (a, b) => Number(b.style.zIndex || 0) - Number(a.style.zIndex || 0),
  );
  const index = new Map<Element, number>();
  if (frozen.length > 0) Array.from(svg.querySelectorAll("*")).forEach((element, i) => index.set(element, i));
  const copies = frozen.map((layer) => Array.from(layer.querySelector("svg")?.querySelectorAll("*") ?? []));
  const host = (svg.parentElement ?? chart) as HTMLElement;
  if (getComputedStyle(host).position === "static") host.style.position = "relative";
  // 固定的區域會裁掉超出它的內容（列標題那一欄常常只比欄名寬一點，放不下圖示）：圖示放在跟著它一起固定、
  // 但不裁切的一層裡（大小是零，疊在這一塊固定區域之上、下一塊之下）
  const controls = (layer: HTMLElement): HTMLElement => {
    if (!layer.style.top && !layer.style.left) return layer;
    const next = layer.nextElementSibling;
    if (next instanceof HTMLElement && next.classList.contains("frozen-controls")) return next;
    const box = document.createElement("div");
    box.className = "frozen-controls";
    Object.assign(box.style, { position: "sticky", top: layer.style.top, left: layer.style.left, width: "0", height: "0", zIndex: layer.style.zIndex });
    layer.after(box);
    return box;
  };
  return {
    twins(anchor) {
      const at = index.get(anchor);
      return at === undefined ? [] : copies.map((copy) => copy[at]).filter((twin) => twin !== undefined);
    },
    place(anchor, node, shift = 0) {
      for (let i = 0; i < frozen.length; i++) {
        const twin = copies[i][index.get(anchor) ?? -1];
        if (!twin) continue;
        const box = twin.getBoundingClientRect();
        const frame = frozen[i].getBoundingClientRect();
        // 以標題的中心判斷它在哪一層（文字的框常比字高，貼著固定區塊的邊時會超出一點）；最上面的那一層先比
        const x = (box.left + box.right) / 2;
        const y = (box.top + box.bottom) / 2;
        const inside = x >= frame.left && x <= frame.right && y >= frame.top && y <= frame.bottom;
        if (!inside || box.width === 0) continue;
        const at = position(box, frame, 0, 0, shift);
        Object.assign(node.style, { left: `${at.left}px`, top: `${at.top}px`, pointerEvents: "auto" });
        controls(frozen[i]).appendChild(node);
        return true;
      }
      const box = anchor.getBoundingClientRect();
      if (box.width === 0 && box.height === 0) return false;
      const at = position(box, host.getBoundingClientRect(), host.scrollLeft, host.scrollTop, shift);
      Object.assign(node.style, { left: `${at.left}px`, top: `${at.top}px` });
      host.appendChild(node);
      return true;
    },
  };
}

/** 滑到標題上才出現的圖示：圖的區塊 → 目前的監聽 */
const hovering = new WeakMap<HTMLElement, () => void>();

/** 拿掉圖上的排序按鈕與滑鼠的監聽（重畫之前、工作表卸載時）。 */
export function clearSortButtons(chart: HTMLElement): void {
  hovering.get(chart)?.();
  hovering.delete(chart);
  // 別張圖重畫時不關掉這張圖上開著的選單
  if (openMenu?.chart === chart) openMenu.close();
  chart.querySelectorAll(".sort-button, .sort-menu-button").forEach((node) => node.remove());
}

/**
 * 在圖（chart 是 .chart 區塊，svg 是畫好的原圖）上放排序的按鈕；先清掉上一次放的。標題的圖示（hover）只在指標
 * 滑到那個標題上時放上去。refresh：欄位標籤的選單選了別的欄位之後重新放一次（圖示跟著換）。
 */
export function placeSortButtons(
  chart: HTMLElement,
  svg: SVGSVGElement,
  targets: Target[],
  onSort: (sort: SortValue) => void,
  refresh: () => void,
): void {
  clearSortButtons(chart);
  if (targets.length === 0) return;
  const at = placer(chart, svg);
  for (const target of targets) {
    if (target.hover) continue;
    const node = button(target, onSort);
    if (!at.place(target.element, node) || !target.menu) continue;
    // 選單的按鈕接在排序圖示的後面
    at.place(target.element, menuButton(chart, target, refresh), node.offsetWidth + 1);
  }
  const hoverable = targets.filter((t) => t.hover);
  if (hoverable.length === 0) return;
  let shown: { target: Target; node: HTMLButtonElement } | null = null;
  let frame = 0;
  const hide = () => {
    shown?.node.remove();
    shown = null;
  };
  const move = (event: MouseEvent) => {
    const { clientX, clientY, target } = event;
    // 指標在圖示上：留著（從標題移到旁邊的圖示）
    if (shown && target instanceof Node && shown.node.contains(target)) return;
    cancelAnimationFrame(frame);
    frame = requestAnimationFrame(() => {
      const hit = headerAt(chart, svg, hoverable, clientX, clientY);
      if (hit === shown?.target) return;
      if (!hit && shown) {
        // 從標題移到旁邊的圖示途中（兩者之間有一點空隙）：先留著
        const box = shown.node.getBoundingClientRect();
        if (clientX >= box.left - 6 && clientX <= box.right + 6 && clientY >= box.top - 6 && clientY <= box.bottom + 6) return;
      }
      hide();
      if (!hit) return;
      const node = button(hit, onSort);
      node.dataset.hover = "true";
      if (placer(chart, svg).place(hit.element, node)) shown = { target: hit, node };
    });
  };
  const leave = () => {
    cancelAnimationFrame(frame);
    hide();
  };
  chart.addEventListener("mousemove", move);
  chart.addEventListener("mouseleave", leave);
  hovering.set(chart, () => {
    cancelAnimationFrame(frame);
    hide();
    chart.removeEventListener("mousemove", move);
    chart.removeEventListener("mouseleave", leave);
  });
}
