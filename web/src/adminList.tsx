import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

// 站台管理的清單共用的版面與操作方式（照 Tableau Server 的使用者、群組、排程頁）：清單上方是「新增」按鈕、
// 「全選」「清除全部」、選取的數量與「動作」選單；每一列前面勾選，名稱前面有圖示，名稱後面的「…」選單對那一列
// 操作；欄名可以點來排序；右上的篩選按鈕打開右邊的篩選面板。

export interface MenuItem {
  label: string;
  onSelect: () => void;
  disabled?: boolean;
  /** 刪除、移除這一類：用警示的顏色，並排在分隔線下面 */
  danger?: boolean;
  /** 上面畫分隔線（Tableau 的動作選單分成幾組） */
  divided?: boolean;
  title?: string;
}

/** 下拉選單的按鈕。選單以視窗座標定位（清單的容器可以橫向捲動，選單不能被它切掉）。 */
export function MenuButton({
  label,
  ariaLabel,
  items,
  disabled = false,
  className = "menu-button",
  align = "left",
  title,
}: {
  label: React.ReactNode;
  ariaLabel?: string;
  items: MenuItem[];
  disabled?: boolean;
  className?: string;
  align?: "left" | "right";
  title?: string;
}) {
  const [open, setOpen] = useState(false);
  const [place, setPlace] = useState<React.CSSProperties | null>(null);
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (!open || !button.current || !menu.current) {
      setPlace(null);
      return;
    }
    const anchor = button.current.getBoundingClientRect();
    const size = menu.current.getBoundingClientRect();
    const below = anchor.bottom + 2 + size.height <= window.innerHeight;
    const left = align === "right" ? anchor.right - size.width : anchor.left;
    setPlace({
      top: below ? anchor.bottom + 2 : Math.max(4, anchor.top - 2 - size.height),
      left: Math.max(4, Math.min(left, window.innerWidth - size.width - 4)),
    });
  }, [open, align]);
  // 定好位置（看得到）之後才能把焦點移進選單
  const placed = place !== null;
  useEffect(() => {
    if (placed) menu.current?.querySelector<HTMLButtonElement>("[role=menuitem]:not(:disabled)")?.focus();
  }, [placed]);
  useEffect(() => {
    if (!open) return;
    const close = () => setOpen(false);
    const outside = (e: MouseEvent) => {
      const target = e.target as Node;
      if (!menu.current?.contains(target) && !button.current?.contains(target)) close();
    };
    document.addEventListener("mousedown", outside);
    window.addEventListener("resize", close);
    window.addEventListener("scroll", close, true);
    return () => {
      document.removeEventListener("mousedown", outside);
      window.removeEventListener("resize", close);
      window.removeEventListener("scroll", close, true);
    };
  }, [open]);
  const onKey = (e: React.KeyboardEvent) => {
    if (!open) return;
    if (e.key === "Escape") {
      e.stopPropagation();
      setOpen(false);
      button.current?.focus();
      return;
    }
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    e.preventDefault();
    const entries = [...(menu.current?.querySelectorAll<HTMLButtonElement>("[role=menuitem]:not(:disabled)") ?? [])];
    const at = entries.indexOf(document.activeElement as HTMLButtonElement);
    const next = e.key === "ArrowDown" ? at + 1 : at - 1;
    entries[(next + entries.length) % entries.length]?.focus();
  };
  return (
    <>
      <button
        type="button"
        ref={button}
        className={className}
        aria-label={ariaLabel}
        aria-haspopup="menu"
        aria-expanded={open}
        disabled={disabled}
        title={title}
        onClick={() => setOpen(!open)}
        onKeyDown={onKey}
      >
        {label}
      </button>
      {open && (
        <div
          className="list-menu"
          role="menu"
          aria-label={ariaLabel ?? (typeof label === "string" ? label : undefined)}
          ref={menu}
          style={place ?? { visibility: "hidden" }}
          onKeyDown={onKey}
        >
          {items.map((item, index) => (
            <button
              key={item.label}
              type="button"
              role="menuitem"
              className={[
                item.danger ? "danger" : "",
                index > 0 && (item.divided || (item.danger && !items[index - 1]?.danger)) ? "divided" : "",
              ]
                .filter(Boolean)
                .join(" ")}
              disabled={item.disabled}
              title={item.title}
              onClick={() => {
                setOpen(false);
                item.onSelect();
              }}
            >
              {item.label}
            </button>
          ))}
        </div>
      )}
    </>
  );
}

/** 一列的「…」選單。 */
export function RowMenu({ name, items }: { name: string; items: MenuItem[] }) {
  return <MenuButton label="…" ariaLabel={`「${name}」的動作`} items={items} className="row-menu-button" />;
}

/** 名稱後面那一欄的「…」（Tableau 的 Actions 欄）。 */
export function RowActions({ name, items }: { name: string; items: MenuItem[] }) {
  return (
    <td className="row-actions">
      <RowMenu name={name} items={items} />
    </td>
  );
}

export type IconName =
  | "home"
  | "explore"
  | "users"
  | "groups"
  | "schedules"
  | "jobs"
  | "tasks"
  | "status"
  | "settings"
  | "filter"
  | "project"
  | "workbook"
  | "view"
  | "datasource"
  | "mail"
  | "bell"
  | "search";

const ICONS: Record<IconName, React.ReactNode> = {
  home: <path d="M2 7.6 8 2.6l6 5M3.6 6.6v6.9h8.8V6.6M6.6 13.5V9.6h2.8v3.9" />,
  explore: (
    <>
      <circle cx="8" cy="8" r="6" />
      <path d="M10.3 5.7 9 9l-3.3 1.3L7 7z" />
    </>
  ),
  users: (
    <>
      <circle cx="6" cy="5.4" r="2.2" />
      <path d="M2 13.2c0-2.3 1.8-4 4-4s4 1.7 4 4z" />
      <path d="M10.3 3.6a1.9 1.9 0 0 1 0 3.7M11.2 9.3c1.7.4 2.8 1.9 2.8 3.9h-2" />
    </>
  ),
  groups: (
    <>
      <circle cx="3.6" cy="5.2" r="1.4" />
      <circle cx="8" cy="5.2" r="1.4" />
      <circle cx="12.4" cy="5.2" r="1.4" />
      <path d="M1.4 11.6c0-1.5 1-2.6 2.2-2.6s2.2 1.1 2.2 2.6zM5.8 11.6c0-1.5 1-2.6 2.2-2.6s2.2 1.1 2.2 2.6zM10.2 11.6c0-1.5 1-2.6 2.2-2.6s2.2 1.1 2.2 2.6z" />
    </>
  ),
  schedules: (
    <>
      <rect x="2" y="3" width="12" height="11" rx="1" />
      <path d="M2 6.4h12M5 1.8v2.4M11 1.8v2.4M5 9h1.4M7.4 9h1.4M9.8 9h1.4M5 11.4h1.4M7.4 11.4h1.4" />
    </>
  ),
  jobs: (
    <>
      <path d="M8 14H3.5V2h5.2L11.5 4.8V7M8.5 2v3h3" />
      <circle cx="11.2" cy="11.2" r="3" />
      <path d="M11.2 9.7v1.6l1.1.7" />
    </>
  ),
  tasks: (
    <>
      <rect x="3" y="2.8" width="10" height="11.2" rx="1" />
      <path d="M6 1.8h4v2H6zM5.4 7.4h1M8 7.4h2.8M5.4 10.4h1M8 10.4h2.8" />
    </>
  ),
  status: (
    <>
      <path d="M11.4 7V3.2H1.8v7h6.4M3.8 12.6h4.6" />
      <path d="M12.2 8.6l2.4 4.4H9.8zM12.2 10.4v1.2" />
    </>
  ),
  settings: (
    <>
      <circle cx="8" cy="8" r="2.2" />
      <path d="M8 1.6v1.8M8 12.6v1.8M1.6 8h1.8M12.6 8h1.8M3.5 3.5l1.3 1.3M11.2 11.2l1.3 1.3M3.5 12.5l1.3-1.3M11.2 4.8l1.3-1.3" />
    </>
  ),
  filter: <path d="M2.4 3h11.2L9.4 8.2v4.4l-2.8 1V8.2z" />,
  project: <path d="M1.8 4.2c0-.6.4-1 1-1h3.4l1.4 1.6h5.6c.6 0 1 .4 1 1v6.4c0 .6-.4 1-1 1H2.8c-.6 0-1-.4-1-1z" />,
  workbook: (
    <>
      <rect x="2.6" y="2" width="10.8" height="12" rx="1" />
      <path d="M5.4 11.2V8.4M8 11.2V5.4M10.6 11.2V7.2" />
    </>
  ),
  view: (
    <>
      <rect x="2" y="2.6" width="12" height="10.8" rx="1" />
      <path d="M4.4 10.6 7 7.4l2 1.8 2.6-3.6" />
    </>
  ),
  datasource: (
    <>
      <ellipse cx="8" cy="4" rx="5" ry="2" />
      <path d="M3 4v8c0 1.1 2.2 2 5 2s5-.9 5-2V4M3 8c0 1.1 2.2 2 5 2s5-.9 5-2" />
    </>
  ),
  mail: (
    <>
      <rect x="2" y="3.4" width="12" height="9.2" rx="1" />
      <path d="M2.4 4.2 8 8.8l5.6-4.6" />
    </>
  ),
  bell: <path d="M8 2.2a3.6 3.6 0 0 0-3.6 3.6V9L3 11.4h10L11.6 9V5.8A3.6 3.6 0 0 0 8 2.2zM6.6 13.2a1.5 1.5 0 0 0 2.8 0" />,
  search: (
    <>
      <circle cx="7" cy="7" r="4.2" />
      <path d="M10.2 10.2 14 14" />
    </>
  ),
};

/** 線條的小圖示（自己畫的，不是 Tableau 的圖示）。 */
export function Icon({ name }: { name: IconName }) {
  return (
    <svg className="tb-icon" viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" focusable="false">
      {ICONS[name]}
    </svg>
  );
}

/** 名稱前面的標記：使用者是圓的、群組是方的，裡面是名稱開頭的一兩個字。 */
export function Badge({ name, shape = "circle" }: { name: string; shape?: "circle" | "square" }) {
  const words = name.trim().split(/[\s._-]+/).filter(Boolean);
  const ascii = words.every((w) => /^[\x20-\x7e]+$/.test(w));
  const text = ascii
    ? (words.length > 1 ? words[0][0] + words[1][0] : (words[0] ?? "?").slice(0, 2)).toUpperCase()
    : [...name.trim()].slice(0, 1).join("");
  return (
    <span className={`tb-badge ${shape}`} aria-hidden="true">
      {text}
    </span>
  );
}

/** 名稱那一格：圖示加名稱（名稱通常是可以點的連結）。 */
export function NameCell({ icon, children }: { icon: React.ReactNode; children: React.ReactNode }) {
  return (
    <td className="name-cell">
      <span className="name-wrap">
        {icon}
        <span className="name-text">{children}</span>
      </span>
    </td>
  );
}

export interface Sorting<T> {
  rows: T[];
  column: string;
  descending: boolean;
  toggle: (column: string) => void;
  set: (column: string, descending: boolean) => void;
}

/** 清單的排序：點欄名依那一欄排序，再點一次反過來。文字不分大小寫，沒有值的排在最後。 */
export function useSort<T>(
  rows: T[],
  columns: Record<string, (row: T) => string | number | null | undefined>,
  initial: string,
  initialDescending = false,
): Sorting<T> {
  const [column, setColumn] = useState(initial);
  const [descending, setDescending] = useState(initialDescending);
  const value = columns[column] ?? columns[initial];
  const sorted = [...rows].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    if (x == null || x === "") return y == null || y === "" ? 0 : 1;
    if (y == null || y === "") return -1;
    const order =
      typeof x === "number" && typeof y === "number"
        ? x - y
        : String(x).localeCompare(String(y), "zh-Hant", { numeric: true, sensitivity: "base" });
    return descending ? -order : order;
  });
  return {
    rows: sorted,
    column,
    descending,
    toggle: (next) => {
      if (next === column) setDescending(!descending);
      else {
        setColumn(next);
        setDescending(false);
      }
    },
    set: (next, down) => {
      setColumn(next);
      setDescending(down);
    },
  };
}

/** 可以排序的欄名：目前依這一欄排序時前面有箭頭。 */
export function SortHeader<T>({
  sort,
  column,
  children,
  className,
}: {
  sort: Sorting<T>;
  column: string;
  children: React.ReactNode;
  className?: string;
}) {
  const active = sort.column === column;
  return (
    <th className={className} aria-sort={active ? (sort.descending ? "descending" : "ascending") : undefined}>
      <button type="button" className={`sort-header${active ? " active" : ""}`} onClick={() => sort.toggle(column)}>
        <span className="sort-arrow" aria-hidden="true">
          {active ? (sort.descending ? "↓" : "↑") : ""}
        </span>
        {children}
      </button>
    </th>
  );
}

/** 清單右上的篩選按鈕：打開、收起右邊的篩選面板。有篩選條件時按鈕上有標記。 */
export function FilterButton({ open, active, onToggle }: { open: boolean; active: boolean; onToggle: () => void }) {
  return (
    <button
      type="button"
      className={`filter-button${open ? " open" : ""}${active ? " active" : ""}`}
      aria-label="篩選"
      aria-pressed={open}
      title={open ? "收起篩選" : "篩選"}
      onClick={onToggle}
    >
      <Icon name="filter" />
    </button>
  );
}

/** 清單與右邊的篩選面板。 */
export function FilterLayout({
  open,
  panel,
  children,
}: {
  open: boolean;
  panel: React.ReactNode;
  children: React.ReactNode;
}) {
  return (
    <div className={`filter-layout${open ? " open" : ""}`}>
      <div className="filter-main">{children}</div>
      {open && (
        <aside className="filter-panel" aria-label="篩選">
          {panel}
        </aside>
      )}
    </div>
  );
}

export interface Selection {
  keys: Set<string>;
  count: number;
  has: (key: string) => boolean;
  toggle: (key: string) => void;
  toggleAll: () => void;
  selectAll: () => void;
  clear: () => void;
  all: boolean;
}

/** 清單的選取。清單重新讀取後已經不在清單上的項目不再算選取。 */
export function useSelection(listed: string[]): Selection {
  const [chosen, setChosen] = useState<Set<string>>(() => new Set());
  const signature = listed.join("\n");
  // 以內容（signature）判斷清單有沒有變：listed 每次重畫都是新的陣列
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const keys = useMemo(() => new Set(listed.filter((k) => chosen.has(k))), [signature, chosen]);
  return {
    keys,
    count: keys.size,
    has: (key) => keys.has(key),
    toggle: (key) => {
      const next = new Set(keys);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      setChosen(next);
    },
    toggleAll: () => setChosen(keys.size === listed.length ? new Set() : new Set(listed)),
    selectAll: () => setChosen(new Set(listed)),
    clear: () => setChosen(new Set()),
    all: listed.length > 0 && keys.size === listed.length,
  };
}

/** 表頭的「全選」：只選了一部分時是不確定的狀態。 */
export function SelectAll({ selection }: { selection: Selection }) {
  const box = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (box.current) box.current.indeterminate = selection.count > 0 && !selection.all;
  }, [selection.count, selection.all]);
  return (
    <th className="select-cell">
      <input type="checkbox" ref={box} aria-label="全選" checked={selection.all} onChange={selection.toggleAll} />
    </th>
  );
}

export function SelectRow({ selection, id, name }: { selection: Selection; id: string; name: string }) {
  return (
    <td className="select-cell">
      <input
        type="checkbox"
        aria-label={`選取 ${name}`}
        checked={selection.has(id)}
        onChange={() => selection.toggle(id)}
      />
    </td>
  );
}

/** 清單上方的「全選」「清除全部」、選取的數量與「動作」選單；後面三個有選取時才出現（與 Tableau Server 相同）。 */
export function SelectionActions({ selection, items }: { selection: Selection; items: MenuItem[] }) {
  return (
    <>
      <button type="button" className="text-button" onClick={selection.selectAll}>
        全選
      </button>
      {selection.count > 0 && (
        <button type="button" className="text-button" onClick={selection.clear}>
          清除全部
        </button>
      )}
      <span className="selection-count" aria-live="polite">
        {selection.count > 0 ? `已選取 ${selection.count} 個項目` : ""}
      </span>
      {selection.count > 0 && (
        <MenuButton
          label={
            <>
              動作<span className="caret" aria-hidden="true">▾</span>
            </>
          }
          ariaLabel="動作"
          items={items}
          className="text-button"
        />
      )}
    </>
  );
}

/** 對多個項目依序執行同一個修改；其中一個失敗就停下來，錯誤訊息帶上是哪一個。 */
export async function forEach<T>(items: T[], name: (item: T) => string, work: (item: T) => Promise<unknown>) {
  for (const item of items) {
    try {
      await work(item);
    } catch (e) {
      const message = (e as Error).message;
      throw new Error(items.length > 1 ? `${name(item)}：${message}` : message);
    }
  }
}
