import type React from "react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { api } from "./api";
import {
  currentFilter,
  describeRelative,
  displayScalar,
  fieldCaption,
  fieldKey,
  findFilter,
  memberLabel,
  parameterLabel,
  PERIODS,
  relativeOf,
  selectedValues,
  type CardChoice,
} from "./state";
import type { FilterValue, IR, Parameter, PatternValue, QueryState, RelativeValue, Scalar, SetValue, Zone } from "./types";
import { parseWildcard, patternOf, WILDCARD_MATCHES } from "./wildcard";

interface FilterProps {
  ir: IR;
  workbook: string;
  zone: Zone;
  state: Record<string, FilterValue> | undefined;
  onChange: (key: string, value: FilterValue) => void;
  /** 「只顯示相關的值」的控制項：這張工作表目前的查詢狀態（其他篩選改變時重新取得可選值） */
  query?: QueryState;
  /** 檢視者在篩選卡的選單選的「顯示的值」：欄位鍵 → 選的項目；記在檢視狀態裡 */
  card?: Record<string, CardChoice>;
  onCard?: (key: string, choice: CardChoice) => void;
  /** 相對日期篩選實際的日期範圍（這張工作表查詢的回應）：欄位鍵 → 開始與結束日 */
  dates?: Record<string, { start: string; end: string }>;
}

/**
 * 醒目提示控制項（Tableau 的「醒目提示器」）：輸入時，名稱包含輸入文字的值的標記醒目、其餘淡化；
 * 也可以從清單中選一個值。清空即取消醒目提示。
 */
export function HighlighterControl({
  ir,
  workbook,
  zone,
  values,
  onChange,
}: {
  ir: IR;
  workbook: string;
  zone: Zone;
  values: Scalar[];
  onChange: (key: string, values: Scalar[]) => void;
}) {
  const use = zone.field!;
  const key = fieldKey(use);
  const [domain, setDomain] = useState<Scalar[]>([]);
  const [text, setText] = useState(() => (values.length === 1 ? memberLabel(ir, use, values[0]) : ""));
  useEffect(() => {
    api
      .domain(workbook, key, "values")
      .then((d) => setDomain(d.kind === "values" ? d.values : []))
      .catch(() => setDomain([]));
  }, [workbook, key]);
  const title = `醒目提示 ${fieldCaption(ir, use)}`;
  const listId = `highlighter-${zone.id}`;
  const update = (next: string) => {
    setText(next);
    const wanted = next.trim().toLowerCase();
    if (!wanted) return onChange(key, []);
    const exact = domain.filter((v) => memberLabel(ir, use, v).toLowerCase() === wanted);
    onChange(key, exact.length > 0 ? exact : domain.filter((v) => memberLabel(ir, use, v).toLowerCase().includes(wanted)));
  };
  return (
    <fieldset className="control highlighter" data-control="highlighter">
      <legend>{title}</legend>
      <input type="search" aria-label={title} placeholder={title} list={listId} value={text} onChange={(e) => update(e.target.value)} />
      <datalist id={listId}>
        {domain.map((v) => (
          <option key={JSON.stringify(v)} value={memberLabel(ir, use, v)} />
        ))}
      </datalist>
    </fieldset>
  );
}

/** 依 IR 的篩選控制項：單選、多選、範圍、日期範圍、輸入、相對日期、萬用字元比對。 */
export function FilterControl(props: FilterProps) {
  const { ir, zone } = props;
  const control = zone.control ?? "multi_list";
  if (control === "relative_date") return <RelativeDateControl {...props} />;
  // 卡片類型是萬用字元比對的一般篩選：輸入文字（還沒輸入時是所有的值）。只用在字串欄位上，其他型別是輸入值
  if (control === "wildcard") {
    const data = ir.datasources.flatMap((d) => d.fields).find((f) => f.id === zone.field?.field);
    if (data?.datatype === "string" && !zone.field?.date) return <WildcardControl {...props} original={null} />;
    return <SelectionControl {...props} zone={{ ...zone, control: "type_in" }} />;
  }
  if (control === "condition") {
    const use = zone.field!;
    const filter = findFilter(ir, zone.worksheet!, fieldKey(use));
    const field = ir.datasources.flatMap((d) => d.fields).find((f) => f.id === use.field);
    const pattern = filter?.kind === "condition" && field ? parseWildcard(filter.condition ?? "", field.name) : null;
    // 萬用字元比對：輸入文字；其他的條件（依公式、依欄位）：條件不變，控制項選的是先選取的成員
    if (pattern || props.state?.[fieldKey(use)]?.pattern) return <WildcardControl {...props} original={pattern} />;
    if (filter?.kind !== "condition") {
      return (
        <fieldset className="control" data-control={control}>
          <legend>{fieldCaption(ir, use)}</legend>
          <div className="fixed-filter">（找不到篩選）</div>
        </fieldset>
      );
    }
    return <SelectionControl {...props} zone={{ ...zone, control: "multi_list" }} shown="condition" />;
  }
  return <SelectionControl {...props} />;
}

/**
 * 浮在 dashboard 上面的小視窗（相對日期的選項、篩選卡的選單）：以視窗座標定位在按鈕下方（下方放不下時往上開），
 * 捲動或視窗大小改變時跟著按鈕；點別的地方或按 Esc 收起來。inside：按鈕與小視窗所在的元素（點它裡面不算點別的地方）。
 */
function usePopup(
  open: boolean,
  close: () => void,
  anchor: React.RefObject<HTMLElement | null>,
  inside: React.RefObject<HTMLElement | null>,
): React.CSSProperties | null {
  const [style, setStyle] = useState<React.CSSProperties | null>(null);
  const closeRef = useRef(close);
  closeRef.current = close;
  useLayoutEffect(() => {
    if (!open) {
      setStyle(null);
      return;
    }
    const place = (event?: Event) => {
      const button = anchor.current;
      if (!button || (event?.target instanceof Node && inside.current?.contains(event.target))) return;
      const rect = button.getBoundingClientRect();
      const below = window.innerHeight - rect.bottom - POPUP_MARGIN;
      const above = rect.top - POPUP_MARGIN;
      const up = below < POPUP_ROOM && above > below;
      setStyle({
        left: Math.max(POPUP_MARGIN, Math.min(rect.left, window.innerWidth - POPUP_WIDTH - POPUP_MARGIN)),
        maxHeight: Math.max(POPUP_LEAST, Math.min(POPUP_HEIGHT, up ? above : below)),
        ...(up ? { bottom: window.innerHeight - rect.top + 1 } : { top: rect.bottom + 1 }),
      });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [open, anchor, inside]);
  useEffect(() => {
    if (!open) return;
    const outside = (event: MouseEvent) => {
      if (event.target instanceof Node && !inside.current?.contains(event.target)) closeRef.current();
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeRef.current();
    };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", key);
    };
  }, [open, inside]);
  return style;
}

interface MenuGroup {
  label: string;
  options: { label: string; checked: boolean; onSelect: () => void }[];
}

/**
 * 篩選卡右上角的選單（Tableau 篩選卡的下拉選單中檢視者可以改的：顯示哪些值、包含或排除、比對方式）：
 * 滑過控制項時出現，每一組選項擇一。
 */
function CardMenu({ title, groups }: { title: string; groups: MenuGroup[] }) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef<HTMLSpanElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const popup = usePopup(open, () => setOpen(false), buttonRef, wrapRef);
  if (groups.length === 0) return null;
  return (
    <span className="card-menu" ref={wrapRef} data-open={open ? "true" : undefined}>
      <button
        type="button"
        className="card-menu-button"
        ref={buttonRef}
        aria-label={`${title} 的選單`}
        aria-haspopup="menu"
        aria-expanded={open}
        title="篩選的選項"
        onClick={() => setOpen(!open)}
      >
        ▾
      </button>
      {open && (
        <div className="card-popup" role="menu" aria-label={`${title} 的選單`} style={popup ?? { visibility: "hidden" }}>
          {groups.map((group) => (
            <div key={group.label} role="group" aria-label={group.label} className="card-menu-group">
              {group.options.map((option) => (
                <button
                  key={option.label}
                  type="button"
                  role="menuitemradio"
                  aria-checked={option.checked}
                  onClick={() => {
                    option.onSelect();
                    setOpen(false);
                  }}
                >
                  <span aria-hidden className="check">{option.checked ? "✓" : ""}</span>
                  {option.label}
                </button>
              ))}
            </div>
          ))}
        </div>
      )}
    </span>
  );
}

const RELATIVE_PERIODS: [RelativeValue["period"], string][] = [
  ["year", "年"],
  ["quarter", "季"],
  ["month", "月"],
  ["week", "週"],
  ["day", "日"],
];
type RelativeChoice = "previous" | "current" | "next" | "to_date" | "last_n" | "next_n";

/** 相對日期的設定是選單裡的哪一項；不是其中任何一項時（例如 3 個月前到上個月）為 null。 */
function relativeChoice(value: RelativeValue): RelativeChoice | null {
  if (value.first === value.last) {
    if (value.first === 0) return value.include_future || value.period === "day" ? "current" : "to_date";
    if (value.first === -1) return "previous";
    if (value.first === 1) return "next";
    return null;
  }
  if (value.last === 0 && value.first < 0) return "last_n";
  if (value.first === 0 && value.last > 0) return "next_n";
  return null;
}

/** 選單的一項 → 相對日期的設定（與編輯器的篩選對話框相同：最近 N 個期間含本期）。 */
function relativeFor(period: RelativeValue["period"], choice: RelativeChoice, n: number): RelativeValue {
  const pick = choice === "to_date" && period === "day" ? "current" : choice;
  const [first, last] =
    pick === "previous" ? [-1, -1] : pick === "next" ? [1, 1] : pick === "last_n" ? [1 - n, 0] : pick === "next_n" ? [0, n - 1] : [0, 0];
  return { period, first, last, include_future: pick !== "to_date" };
}

/**
 * 相對日期的篩選卡（Tableau 的 Relative Date）：按鈕上是目前的設定（例如「最近 3 個月」），按了展開——選期間
 * （年、季、月、週、日）與範圍（上一期、本期、下一期、本期至今、最近 N 期、接下來 N 期），選了就套用。
 * 基準日不變（作者設定的固定日期，或今天）。
 */
function RelativeDateControl({ ir, zone, state, onChange, dates }: FilterProps) {
  const use = zone.field!;
  // 相對日期篩選一律以日期本身計算（與欄位實例的日期部分無關）
  const key = fieldKey({ ...use, date: null });
  const filter = findFilter(ir, zone.worksheet!, key);
  const value = state?.[key]?.relative ?? (filter?.kind === "relative_date" ? relativeOf(filter) : null);
  const title = fieldCaption(ir, { ...use, date: null });
  const [open, setOpen] = useState(false);
  const fieldRef = useRef<HTMLFieldSetElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const popup = usePopup(open, () => setOpen(false), buttonRef, fieldRef);
  // 「最近 1 個月」與「本月」是同一個設定：記下檢視者點的是哪一項，選單才不會跳到另一項
  const [picked, setPicked] = useState<RelativeChoice | null>(null);
  const [count, setCount] = useState<number | null>(null);
  // 正在輸入的 N：輸入框先照打的字顯示（清空再打也可以），是 1 到 9999 的整數時才套用
  const [typed, setTyped] = useState<{ which: string; text: string } | null>(null);
  if (!value) {
    return (
      <fieldset className="control" data-control="relative_date">
        <legend>{title}</legend>
        <div className="fixed-filter">（找不到篩選）</div>
      </fieldset>
    );
  }
  const derived = relativeChoice(value);
  const n = count ?? (derived === "last_n" ? 1 - value.first : derived === "next_n" ? value.last + 1 : 3);
  const same = (a: RelativeValue, b: RelativeValue) =>
    a.period === b.period && a.first === b.first && a.last === b.last && a.include_future === b.include_future;
  const choice = picked && same(relativeFor(value.period, picked, n), value) ? picked : derived;
  const apply = (period: RelativeValue["period"], next: RelativeChoice, amount: number) => {
    setPicked(next);
    setCount(amount);
    onChange(key, { relative: relativeFor(period, next, amount) });
  };
  const [unit, current, previous, following] = PERIODS[value.period] ?? PERIODS.day;
  const fixed: [RelativeChoice, string][] = [
    ["previous", previous],
    ["current", current],
    ["next", following],
    ...(value.period === "day" ? [] : ([["to_date", `${current}至今`]] as [RelativeChoice, string][])),
  ];
  const group = `relative-${zone.id}`;
  // 實際的日期範圍（Tableau 的篩選卡選單會顯示）：查詢回來才知道，改了設定之後等新的結果
  const found = dates?.[key];
  const range = found ? (found.end < found.start ? "（沒有符合的日期）" : `${dateText(found.start)} – ${dateText(found.end)}`) : null;
  const amount = (which: "last_n" | "next_n", label: string) => (
    <label>
      <input type="radio" name={group} checked={choice === which} onChange={() => apply(value.period, which, n)} />
      {label}
      <input
        type="number"
        min={1}
        max={9999}
        value={typed?.which === which ? typed.text : n}
        aria-label={`${label}幾${unit}`}
        onChange={(e) => {
          setTyped({ which, text: e.target.value });
          const parsed = Number(e.target.value);
          if (Number.isInteger(parsed) && parsed >= 1 && parsed <= 9999) apply(value.period, which, parsed);
        }}
        onBlur={() => setTyped(null)}
      />
      {unit}
    </label>
  );
  return (
    <fieldset className="control" data-control="relative_date" ref={fieldRef}>
      <legend>{title}</legend>
      <button
        type="button"
        className="dropdown"
        ref={buttonRef}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label={`${title}：${describeRelative(value)}`}
        title={range ?? undefined}
        onClick={() => setOpen(!open)}
      >
        <span className="summary">{describeRelative(value)}</span>
        <span aria-hidden>▾</span>
      </button>
      {open && (
        <div className="card-popup relative-popup" role="dialog" aria-label={`${title} 的相對日期`} style={popup ?? { visibility: "hidden" }}>
          {range && (
            <div className="relative-range" aria-label="日期範圍">
              {range}
            </div>
          )}
          <div className="relative-periods" role="group" aria-label="期間">
            {RELATIVE_PERIODS.map(([period, label]) => (
              <button
                key={period}
                type="button"
                aria-pressed={value.period === period}
                onClick={() => apply(period, choice ?? "current", n)}
              >
                {label}
              </button>
            ))}
          </div>
          {fixed.map(([which, label]) => (
            <label key={which}>
              <input type="radio" name={group} checked={choice === which} onChange={() => apply(value.period, which, n)} />
              {label}
            </label>
          ))}
          {amount("last_n", "最近")}
          {amount("next_n", "接下來")}
        </div>
      )}
    </fieldset>
  );
}

/** ISO 日期 → 2024/1/5（不補零，與檢視器其他地方的日期寫法相同）。 */
function dateText(iso: string): string {
  const [year, month, day] = iso.slice(0, 10).split("-").map(Number);
  return `${year}/${month}/${day}`;
}

const NO_PATTERN: PatternValue = { match: "contains", text: "", exclude: false };

/**
 * 萬用字元比對的篩選卡（Tableau 的 Wildcard Match）：輸入文字，按 Enter 或離開輸入框時套用；名稱符合的值留下
 * （不分大小寫）。開頭或結尾可以用 * 當萬用字元；清空就是所有的值。比對方式與包含／排除在右上角的選單。
 */
function WildcardControl({ ir, zone, state, onChange, original }: FilterProps & { original: PatternValue | null }) {
  const use = zone.field!;
  const key = fieldKey(use);
  const title = fieldCaption(ir, use);
  const value = state?.[key]?.pattern ?? original ?? NO_PATTERN;
  const [text, setText] = useState(value.text);
  // 別處改了（還原、套用自訂檢視）時輸入框跟著改
  useEffect(() => setText(value.text), [value.text]);
  const commit = (next: PatternValue) => {
    // 輸入的 * 已經換成比對方式：輸入框留下文字本身（文字沒變、只有比對方式變的時候也是）
    setText(next.text);
    if (next.match !== value.match || next.text !== value.text || next.exclude !== value.exclude) onChange(key, { pattern: next });
  };
  const label = WILDCARD_MATCHES.find(([match]) => match === value.match)?.[1] ?? "包含";
  return (
    <fieldset className="control" data-control="wildcard" data-match={value.match}>
      <legend>{title}</legend>
      <div className="wildcard">
        <input
          type="text"
          value={text}
          aria-label={`${title}：${value.exclude ? "排除" : ""}${label}`}
          placeholder={`${value.exclude ? "排除" : ""}${label}…`}
          onChange={(e) => setText(e.target.value)}
          onBlur={() => commit(patternOf(text, value))}
          onKeyDown={(e) => {
            if (e.key === "Enter") commit(patternOf(text, value));
          }}
        />
        {text !== "" && (
          <button
            type="button"
            className="wildcard-clear"
            aria-label={`清除 ${title} 的文字`}
            title="清除"
            // 按下時輸入框還沒失去焦點：先清掉，免得失去焦點時又套用舊的文字
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              setText("");
              commit({ ...value, text: "" });
            }}
          >
            ✕
          </button>
        )}
      </div>
      {/* 選單放在控制項之後（畫面上的位置由樣式決定）：鍵盤先到控制項本身 */}
      <CardMenu
        title={title}
        groups={[
          {
            label: "比對方式",
            options: WILDCARD_MATCHES.map(([match, name]) => ({
              label: name,
              checked: value.match === match,
              onSelect: () => commit({ ...value, match, text: text.trim() }),
            })),
          },
          ...(zone.options?.menu_exclude === false
            ? []
            : [
                {
                  label: "包含或排除",
                  options: [
                    { label: "包含符合的值", checked: !value.exclude, onSelect: () => commit({ ...value, exclude: false, text: text.trim() }) },
                    { label: "排除符合的值", checked: value.exclude, onSelect: () => commit({ ...value, exclude: true, text: text.trim() }) },
                  ],
                },
              ]),
        ]}
      />
    </fieldset>
  );
}

function SelectionControl({ ir, workbook, zone, state, onChange, query, shown, card, onCard }: FilterProps & { shown?: string }) {
  const use = zone.field!;
  const key = fieldKey(use);
  const control = zone.control ?? "multi_list";
  const isRange = control === "range_slider" || control === "date_range";
  const [domain, setDomain] = useState<Scalar[]>([]);
  const [bounds, setBounds] = useState<{ min: Scalar; max: Scalar } | null>(null);
  const [open, setOpen] = useState(control !== "multi_dropdown");
  const value = currentFilter(ir, zone.worksheet!, key, state);

  const options = zone.options ?? {};
  // 只顯示相關的值、內容中的所有值：帶著工作表上其他篩選目前的狀態（自己的選取不算）；檢視者可以在篩選卡的
  // 選單改（只在這個畫面上，不存進報表）
  // （選的項目記在檢視狀態裡，跟著分享連結與自訂檢視；沒有接上檢視狀態的地方只記在這個元件裡）
  const [local, setLocal] = useState<CardChoice>({});
  const choice = onCard ? (card?.[key] ?? {}) : local;
  const setScopeChoice = (next: "all" | "relevant" | "context") => (onCard ? onCard(key, { scope: next }) : setLocal({ scope: next }));
  const scope = choice.scope ?? (zone.relevant ? "relevant" : options.context_values ? "context" : "all");
  const scoped = scope === "all" ? null : scope;
  // 選單選了「排除值」：與作者開了「顯示包含／排除」相同，勾選的是要排除的值。套用之後檢視狀態裡這個欄位就是排除
  // （不必另外記）；這裡記的是還沒套用（有「套用」按鈕的卡片）的那一段
  const [excludeChosen, setExcludeChosen] = useState(false);
  const relevant = useMemo(() => {
    if (!scoped || isRange || !query || !zone.worksheet) return null;
    const { [key]: _own, ...filters } = query.filters ?? {};
    return JSON.stringify({ worksheet: zone.worksheet, state: { ...query, filters }, scope: scoped });
  }, [scoped, zone.worksheet, isRange, query, key]);
  // 顯示套用按鈕：勾選先記在草稿，按「套用」才送出；搜尋：只列出名稱包含輸入文字的成員
  const [draft, setDraft] = useState<FilterValue | null>(null);
  const [search, setSearch] = useState("");
  // 多選下拉的選單浮在 dashboard 上面（與 Tableau 相同），不受篩選區塊的大小限制：以視窗座標定位在按鈕
  // 下方（下方放不下時往上開），捲動或視窗大小改變時跟著按鈕；點別的地方或按 Esc 收起來
  const dropdown = control === "multi_dropdown";
  const fieldRef = useRef<HTMLFieldSetElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const [popup, setPopup] = useState<React.CSSProperties | null>(null);
  useLayoutEffect(() => {
    if (!dropdown || !open) {
      setPopup(null);
      return;
    }
    const place = (event?: Event) => {
      const button = buttonRef.current;
      // 選單自己的捲動不必重新定位
      if (!button || (event?.target instanceof Node && fieldRef.current?.contains(event.target))) return;
      const rect = button.getBoundingClientRect();
      const below = window.innerHeight - rect.bottom - POPUP_MARGIN;
      const above = rect.top - POPUP_MARGIN;
      const up = below < POPUP_ROOM && above > below;
      setPopup({
        left: rect.left,
        minWidth: rect.width,
        maxWidth: Math.max(rect.width, POPUP_WIDTH),
        maxHeight: Math.max(POPUP_LEAST, Math.min(POPUP_HEIGHT, up ? above : below)),
        ...(up ? { bottom: window.innerHeight - rect.top + 1 } : { top: rect.bottom + 1 }),
      });
    };
    place();
    window.addEventListener("resize", place);
    window.addEventListener("scroll", place, true);
    return () => {
      window.removeEventListener("resize", place);
      window.removeEventListener("scroll", place, true);
    };
  }, [dropdown, open]);
  useEffect(() => {
    if (!dropdown || !open) return;
    const outside = (event: MouseEvent) => {
      if (event.target instanceof Node && !fieldRef.current?.contains(event.target)) setOpen(false);
    };
    const key = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", key);
    };
  }, [dropdown, open]);
  useEffect(() => {
    let cancelled = false;
    api
      .domain(workbook, key, isRange ? "range" : "values", relevant ? JSON.parse(relevant) : undefined)
      .then((d) => {
        if (cancelled) return;
        if (d.kind === "values") setDomain(d.values);
        else setBounds({ min: d.min, max: d.max });
      })
      .catch(() => {
        if (!cancelled) setDomain([]);
      });
    return () => {
      cancelled = true;
    };
  }, [workbook, key, isRange, relevant]);

  const title = fieldCaption(ir, use);
  if (isRange) {
    const kind = control === "date_range" ? "date" : "number";
    const update = (side: "min" | "max", text: string) => {
      const parsed: Scalar = text === "" ? null : kind === "number" ? Number(text) : text;
      onChange(key, { min: side === "min" ? parsed : value.min ?? null, max: side === "max" ? parsed : value.max ?? null });
    };
    return (
      <fieldset className="control" data-control={control}>
        <legend>{title}</legend>
        <div className="range">
          <input
            type={kind}
            value={value.min === null || value.min === undefined ? "" : String(value.min).slice(0, 10)}
            min={bounds?.min === null || bounds?.min === undefined ? undefined : String(bounds.min).slice(0, 10)}
            onChange={(e) => update("min", e.target.value)}
            aria-label={`${title} 最小值`}
          />
          <span>～</span>
          <input
            type={kind}
            value={value.max === null || value.max === undefined ? "" : String(value.max).slice(0, 10)}
            max={bounds?.max === null || bounds?.max === undefined ? undefined : String(bounds.max).slice(0, 10)}
            onChange={(e) => update("max", e.target.value)}
            aria-label={`${title} 最大值`}
          />
        </div>
      </fieldset>
    );
  }

  const label = (v: Scalar) => memberLabel(ir, use, v);
  const single = control === "single_dropdown" || control === "single_list" || control === "single_slider";
  const pending = options.show_apply === true && !single && control !== "type_in";
  const shownValue = pending && draft ? draft : value;
  // 排除（顯示包含／排除，或檢視者在選單選了排除值）：勾選的是要排除的值。檢視狀態裡這個欄位是排除時，也是檢視者
  // 選的（控制項平常只送出包含或全部）：重新載入、從分享連結或自訂檢視開啟之後照樣以排除顯示
  const excluding = (options.show_exclude === true || excludeChosen || state?.[key]?.mode === "exclude") && shownValue.mode === "exclude";
  const selected = excluding
    ? domain.filter((d) => (shownValue.values ?? []).some((v) => JSON.stringify(v) === JSON.stringify(d)))
    : selectedValues(shownValue, domain);
  const selectedKeys = new Set(selected.map((v) => JSON.stringify(v)));
  const emit = (next: FilterValue) => (pending ? setDraft(next) : onChange(key, next));
  const setSelection = (values: Scalar[]) => {
    if (excluding) emit({ mode: "exclude", values });
    else if (values.length === domain.length) emit({ mode: "all", values: [] });
    else emit({ mode: "include", values });
  };
  const showAll = options.show_all !== false;
  const sheet = ir.worksheets.find((w) => w.id === zone.worksheet);
  const hasContext = sheet?.filters.some((f) => f.stage === "context" && !(f.kind !== "tuple" && fieldKey(f.field) === key)) ?? false;
  const menu: MenuGroup[] = [
    {
      label: "顯示的值",
      options: [
        { label: "資料庫中的所有值", checked: scope === "all", onSelect: () => setScopeChoice("all") },
        { label: "只顯示相關的值", checked: scope === "relevant", onSelect: () => setScopeChoice("relevant") },
        ...(hasContext || scope === "context"
          ? [{ label: "內容中的所有值", checked: scope === "context", onSelect: () => setScopeChoice("context") }]
          : []),
      ],
    },
  ];
  // 作者關掉「顯示包含／排除」的篩選卡，選單上沒有這兩項
  if (!single && control !== "type_in" && options.menu_exclude !== false) {
    menu.push({
      label: "包含或排除",
      options: [
        {
          label: "包含值",
          checked: !excluding,
          // 切換時勾選的值不變：排除 → 包含
          onSelect: () => excluding && emit(selected.length === 0 ? { mode: "all", values: [] } : { mode: "include", values: selected }),
        },
        {
          label: "排除值",
          checked: excluding,
          onSelect: () => {
            setExcludeChosen(true);
            if (!excluding) emit({ mode: "exclude", values: shownValue.mode === "include" ? selected : shownValue.mode === "exclude" ? (shownValue.values ?? []) : [] });
          },
        },
      ],
    });
  }
  const shownAs = shown ?? control;

  if (single) {
    const current = value.mode === "include" && selected.length === 1 ? JSON.stringify(selected[0]) : "__all__";
    return (
      <fieldset className="control" data-control={shownAs}>
        <legend>{title}</legend>
        <select
          value={current}
          onChange={(e) =>
            e.target.value === "__all__"
              ? onChange(key, { mode: "all", values: [] })
              : onChange(key, { mode: "include", values: [JSON.parse(e.target.value) as Scalar] })
          }
        >
          {showAll ? <option value="__all__">（全部）</option> : current === "__all__" && <option value="__all__" disabled>（請選擇）</option>}
          {domain.map((v) => (
            <option key={JSON.stringify(v)} value={JSON.stringify(v)}>
              {label(v)}
            </option>
          ))}
        </select>
        <CardMenu title={title} groups={menu} />
      </fieldset>
    );
  }

  if (control === "type_in") {
    return (
      <fieldset className="control" data-control={control}>
        <legend>{title}</legend>
        <input
          type="text"
          placeholder="以逗號分隔多個值"
          defaultValue={value.mode === "include" ? (value.values ?? []).map(displayScalar).join(",") : ""}
          onBlur={(e) => {
            const values = e.target.value.split(",").map((v) => v.trim()).filter(Boolean);
            onChange(key, values.length ? { mode: "include", values } : { mode: "all", values: [] });
          }}
        />
      </fieldset>
    );
  }

  const summary =
    (excluding ? "排除：" : "") +
    (selected.length === domain.length ? "（全部）" : selected.length === 0 ? "（無）" : selected.map(label).join("、"));
  const searchable = options.show_search !== false && domain.length > SEARCH_FROM;
  const term = search.trim().toLowerCase();
  const listed = searchable && term ? domain.filter((v) => label(v).toLowerCase().includes(term)) : domain;
  return (
    <fieldset className="control" data-control={shownAs} ref={fieldRef}>
      <legend>{title}</legend>
      {dropdown && (
        <button type="button" className="dropdown" onClick={() => setOpen(!open)} aria-expanded={open} ref={buttonRef}>
          <span className="summary">{summary}</span>
          <span aria-hidden>▾</span>
        </button>
      )}
      {open && (
        <div
          className={dropdown ? "options floating" : "options"}
          // 位置在版面完成後才知道：之前先不顯示，避免閃一下
          style={dropdown ? (popup ?? { visibility: "hidden" }) : undefined}
        >
          {searchable && <input type="search" className="control-search" aria-label={`搜尋 ${title}`} placeholder="搜尋" value={search} onChange={(e) => setSearch(e.target.value)} />}
          {options.show_exclude === true && (
            <label className="control-exclude" title="勾選的值改為排除">
              <input
                type="checkbox"
                checked={excluding}
                onChange={(e) =>
                  // 切換時勾選的值不變：包含 ↔ 排除
                  emit(e.target.checked ? { mode: "exclude", values: shownValue.mode === "include" ? selected : [] } : selected.length === 0 ? { mode: "all", values: [] } : { mode: "include", values: selected })
                }
              />
              排除
            </label>
          )}
          {showAll && (
            <label>
              <input
                type="checkbox"
                checked={selected.length === domain.length && domain.length > 0}
                onChange={(e) => setSelection(e.target.checked ? domain : [])}
              />
              （全部）
            </label>
          )}
          {listed.map((v) => {
            const id = JSON.stringify(v);
            return (
              <label key={id}>
                <input
                  type="checkbox"
                  checked={selectedKeys.has(id)}
                  onChange={(e) => {
                    const next = e.target.checked
                      ? domain.filter((d) => selectedKeys.has(JSON.stringify(d)) || JSON.stringify(d) === id)
                      : selected.filter((d) => JSON.stringify(d) !== id);
                    setSelection(next);
                  }}
                />
                {label(v)}
              </label>
            );
          })}
          {pending && (
            <div className="control-apply">
              <button
                type="button"
                className="primary"
                disabled={draft === null}
                onClick={() => {
                  if (draft) onChange(key, draft);
                  setDraft(null);
                }}
              >
                套用
              </button>
              <button type="button" disabled={draft === null} onClick={() => setDraft(null)}>
                取消
              </button>
            </div>
          )}
        </div>
      )}
      <CardMenu title={title} groups={menu} />
    </fieldset>
  );
}

/** 成員超過這個數目的多選清單顯示搜尋的輸入框。 */
const SEARCH_FROM = 10;
/** 多選下拉的選單：最高的高度、最窄時可以放寬到的寬度、與視窗邊緣的距離（像素）。 */
const POPUP_HEIGHT = 320;
const POPUP_WIDTH = 240;
const POPUP_MARGIN = 8;
/** 按鈕下方不到這個高度、而上方比較寬敞時往上開；再怎麼擠也至少這麼高（可以捲動）。 */
const POPUP_ROOM = 160;
const POPUP_LEAST = 60;

/**
 * 集合控制項（Tableau 2020.2 的「顯示集合」）：列出集合所在維度的值，勾選的是集合的成員；改變後使用這個集合的
 * 工作表（In／Out、依集合的計算）跟著改變。只支援固定成員、單一維度的集合。
 */
export function SetControl({
  ir,
  workbook,
  field,
  value,
  onChange,
}: {
  ir: IR;
  workbook: string;
  /** 集合欄位的 id */
  field: string;
  /** 目前的成員（集合動作或這個控制項改過的）；沒有時為集合原本的成員 */
  value: SetValue | undefined;
  onChange: (value: SetValue) => void;
}) {
  const data = ir.datasources.flatMap((d) => d.fields).find((f) => f.id === field);
  const level = data?.set?.levels[0];
  const key = level ? fieldKey(level) : "";
  const [domain, setDomain] = useState<Scalar[]>([]);
  useEffect(() => {
    if (!key) return;
    let cancelled = false;
    api
      .domain(workbook, key, "values")
      .then((d) => !cancelled && setDomain(d.kind === "values" ? d.values : []))
      .catch(() => !cancelled && setDomain([]));
    return () => {
      cancelled = true;
    };
  }, [workbook, key]);
  if (!data?.set || !level) return <div className="placeholder unsupported">找不到集合 {field}</div>;
  const rule = data.set.rule;
  const levels = data.set.levels;
  if (levels.length > 1) {
    // 多個維度的集合：列出的成員組合可以勾選或取消（集合原本的成員就是可選的範圍）
    const tuples = rule.members ?? [];
    const now: SetValue = value ?? { mode: "include", members: tuples };
    const chosen = new Set(now.members.map((m) => JSON.stringify(m)));
    const pick = (tuple: Scalar[], on: boolean) =>
      onChange({ mode: "include", members: tuples.filter((t) => (JSON.stringify(t) === JSON.stringify(tuple) ? on : chosen.has(JSON.stringify(t)))) });
    return (
      <fieldset className="control" data-control="set" data-set={field}>
        <legend>{data.caption}</legend>
        <div className="options">
          {tuples.map((tuple) => (
            <label key={JSON.stringify(tuple)}>
              <input type="checkbox" checked={chosen.has(JSON.stringify(tuple))} onChange={(e) => pick(tuple, e.target.checked)} />
              {tuple.map((v, i) => memberLabel(ir, levels[i] ?? level, v)).join("、")}
            </label>
          ))}
        </div>
      </fieldset>
    );
  }
  // Top N 與條件集合：控制項改的是「一般」分頁的選取（排名或條件之前先選取的成員），全部時等同沒有排除任何成員
  const saved: SetValue =
    rule.kind === "members"
      ? { mode: rule.mode === "exclude" ? "exclude" : "include", members: rule.members ?? [] }
      : rule.mode === "include" || rule.mode === "exclude"
        ? { mode: rule.mode, members: (rule.values ?? []).map((v) => [v]) }
        : { mode: "exclude", members: [] };
  const current: SetValue = value ?? saved;
  const listed = new Set(current.members.map((m) => JSON.stringify(m[0] ?? null)));
  const inSet = (v: Scalar) => listed.has(JSON.stringify(v)) !== (current.mode === "exclude");
  const toggle = (v: Scalar, on: boolean) => {
    const members = domain.filter((d) => (JSON.stringify(d) === JSON.stringify(v) ? on : inSet(d))).map((d) => [d]);
    onChange({ mode: "include", members });
  };
  return (
    <fieldset className="control" data-control="set" data-set={field} data-rule={rule.kind}>
      <legend>{data.caption}</legend>
      {rule.kind !== "members" && <div className="hint">{rule.kind === "top_n" ? "勾選的成員中再取前（後）N 名" : "勾選的成員中符合條件的"}</div>}
      <div className="options">
        {domain.map((v) => (
          <label key={JSON.stringify(v)}>
            <input type="checkbox" checked={inSet(v)} onChange={(e) => toggle(v, e.target.checked)} />
            {memberLabel(ir, level, v)}
          </label>
        ))}
      </div>
    </fieldset>
  );
}

interface ParameterProps {
  parameter: Parameter;
  control: string | null;
  value: Scalar;
  onChange: (value: Scalar) => void;
}

export function ParameterControl({ parameter, control, value, onChange }: ParameterProps) {
  const { allowed, datatype } = parameter;
  const numeric = datatype === "integer" || datatype === "real";
  const parse = (text: string): Scalar =>
    numeric ? (datatype === "integer" ? Number.parseInt(text, 10) : Number(text)) : text;
  const options = useMemo(() => allowed.values ?? [], [allowed.values]);

  if (allowed.kind === "list") {
    return (
      <fieldset className="control" data-control={control ?? "single_dropdown"}>
        <legend>{parameter.caption}</legend>
        <select value={JSON.stringify(value)} onChange={(e) => onChange(JSON.parse(e.target.value) as Scalar)}>
          {options.map((v) => (
            <option key={JSON.stringify(v)} value={JSON.stringify(v)}>
              {parameterLabel(parameter, v)}
            </option>
          ))}
        </select>
      </fieldset>
    );
  }
  if (allowed.kind === "range" && numeric && control === "single_slider") {
    return (
      <fieldset className="control" data-control="single_slider">
        <legend>
          {parameter.caption}：<strong>{parameterLabel(parameter, value)}</strong>
        </legend>
        <input
          type="range"
          min={Number(allowed.min ?? 0)}
          max={Number(allowed.max ?? 100)}
          step={allowed.step ?? 1}
          value={Number(value)}
          onChange={(e) => onChange(parse(e.target.value))}
        />
      </fieldset>
    );
  }
  return (
    <fieldset className="control" data-control={control ?? "type_in"}>
      <legend>{parameter.caption}</legend>
      <input
        type={numeric ? "number" : datatype === "date" ? "date" : "text"}
        value={value === null ? "" : String(value)}
        min={allowed.kind === "range" && allowed.min !== null ? String(allowed.min) : undefined}
        max={allowed.kind === "range" && allowed.max !== null ? String(allowed.max) : undefined}
        onChange={(e) => onChange(e.target.value === "" ? null : parse(e.target.value))}
      />
    </fieldset>
  );
}
