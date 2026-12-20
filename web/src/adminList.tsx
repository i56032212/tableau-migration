import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";

// 站台管理的清單共用的操作方式（照 Tableau Server）：每一列前面勾選，清單上方的「動作」選單對選取的項目
// 一次操作，每一列最後的「…」選單對那一列操作。

export interface MenuItem {
  label: string;
  onSelect: () => void;
  disabled?: boolean;
  /** 刪除、移除這一類：用警示的顏色，並排在分隔線下面 */
  danger?: boolean;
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
              className={[item.danger ? "danger" : "", item.danger && !items[index - 1]?.danger ? "divided" : ""]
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
  return <MenuButton label="…" ariaLabel={`「${name}」的動作`} items={items} className="row-menu-button" align="right" />;
}

export interface Selection {
  keys: Set<string>;
  count: number;
  has: (key: string) => boolean;
  toggle: (key: string) => void;
  toggleAll: () => void;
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

/** 清單上方的「動作」選單與選取的數量。 */
export function SelectionActions({ selection, items, unit = "項" }: { selection: Selection; items: MenuItem[]; unit?: string }) {
  return (
    <>
      <MenuButton
        label="動作 ▾"
        ariaLabel="動作"
        items={items}
        disabled={selection.count === 0}
        title={selection.count === 0 ? "先勾選要處理的項目" : undefined}
      />
      <span className="hint selection-count" aria-live="polite">
        {selection.count > 0 ? `已選取 ${selection.count} ${unit}` : ""}
      </span>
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
