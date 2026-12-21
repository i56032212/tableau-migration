import { useEffect, useState } from "react";
import { Badge, Icon, type IconName, MenuButton, type MenuItem } from "./adminList";
import { redirect } from "./nav";
import { scheduleApi } from "./schedules";
import { DesktopTokensDialog } from "./Server";
import { UserBar } from "./Session";
import type { Me } from "./types";

/**
 * 整個站台共用的外框（版面照 Tableau Server）：左邊淺灰的導覽列——上面是首頁與探索，站台管理員在分隔線下面多了
 * 管理的區域——可以收合；上方是搜尋與登入的人。檢視器（開著一個 view）與編輯器不在這個外框裡。
 */

/** 導覽列上管理的區域（只有站台管理員看得到）；名稱與順序照 Tableau Server，「內容與權限」是平台自己的。 */
export const ADMIN_NAV: [string, string, IconName][] = [
  ["content", "內容與權限", "project"],
  ["users", "使用者", "users"],
  ["groups", "群組", "groups"],
  ["schedules", "排程", "schedules"],
  ["jobs", "作業", "jobs"],
  ["tasks", "工作", "tasks"],
  ["status", "站台狀態", "status"],
  ["settings", "設定", "settings"],
];

const NAV_COLLAPSED = "tmig.admin.nav.collapsed";

export function SiteShell({
  me,
  active,
  live,
  search: locationSearch,
  go,
  children,
}: {
  me: Me;
  /** 導覽列上目前的項目：home、explore，或管理的區域（users、groups…）；都不是時為 null */
  active: string | null;
  /** 目前是探索頁：搜尋框邊打邊篩選（其他頁面按 Enter 才到探索頁搜尋） */
  live: boolean;
  /** 網址的查詢字串 */
  search: string;
  go: (to: string) => void;
  children: React.ReactNode;
}) {
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(NAV_COLLAPSED) === "1");
  const query = live ? (new URLSearchParams(locationSearch).get("q") ?? "") : "";
  const [text, setText] = useState(query);
  // 換頁、按「上一頁」之後搜尋框跟著網址
  useEffect(() => setText(query), [query]);
  // 伺服器有排程管理時才有「我的訂閱」
  const [subscriptions, setSubscriptions] = useState<number | null>(null);
  const [tokens, setTokens] = useState(false);
  const user = me.user;
  useEffect(() => {
    if (!user) return;
    scheduleApi
      .mine()
      .then((data) => setSubscriptions(data.subscriptions.length))
      .catch(() => setSubscriptions(null));
  }, [user]);

  const link = (to: string) => (e: React.MouseEvent) => {
    if (e.metaKey || e.ctrlKey || e.shiftKey) return;
    e.preventDefault();
    go(to);
  };
  const toggleNav = () => {
    localStorage.setItem(NAV_COLLAPSED, collapsed ? "0" : "1");
    setCollapsed(!collapsed);
  };
  const entry = (key: string, to: string, label: string, icon: IconName) => (
    <a
      key={key}
      href={to}
      className={key === active ? "active" : ""}
      aria-current={key === active ? "page" : undefined}
      title={collapsed ? label : undefined}
      onClick={link(to)}
    >
      <Icon name={icon} />
      <span className="nav-label">{label}</span>
    </a>
  );
  const type = (value: string) => {
    setText(value);
    if (!live) return;
    // 探索頁：搜尋的字放在網址上（不留下每一個字的瀏覽紀錄），其他的條件照舊
    const params = new URLSearchParams(window.location.search);
    if (value) params.set("q", value);
    else params.delete("q");
    const rest = params.toString();
    redirect(`/explore${rest ? `?${rest}` : ""}`);
  };
  const mine: MenuItem[] = [];
  if (subscriptions !== null)
    mine.push({
      label: `我的訂閱${subscriptions ? `（${subscriptions}）` : ""}`,
      onSelect: () => go("/subscriptions"),
    });
  if (user && me.mode !== "none") mine.push({ label: "桌面版的登入…", onSelect: () => setTokens(true) });
  const name = user ? user.full_name || user.username : "";
  return (
    <div className={`admin-shell${collapsed ? " collapsed" : ""}`}>
      <nav className="admin-nav" aria-label="站台導覽">
        <button
          type="button"
          className="nav-collapse"
          aria-label={collapsed ? "展開導覽列" : "收合導覽列"}
          title={collapsed ? "展開導覽列" : "收合導覽列"}
          onClick={toggleNav}
        >
          {collapsed ? "›" : "‹"}
        </button>
        <div className="nav-brand" aria-hidden="true">
          <span className="nav-mark" />
        </div>
        {entry("home", "/", "首頁", "home")}
        {entry("explore", "/explore", "探索", "explore")}
        {user?.admin && (
          <>
            <hr />
            {ADMIN_NAV.map(([key, label, icon]) => entry(key, `/admin/${key}`, label, icon))}
          </>
        )}
      </nav>
      <div className="admin-body">
        <header className="admin-topbar">
          <form
            className="topbar-search"
            role="search"
            onSubmit={(e) => {
              e.preventDefault();
              if (!live) go(text.trim() ? `/explore?q=${encodeURIComponent(text.trim())}` : "/explore");
            }}
          >
            <Icon name="search" />
            <input
              type="search"
              aria-label="搜尋報表"
              placeholder="搜尋報表、dashboard 或工作表"
              value={text}
              onChange={(e) => type(e.target.value)}
            />
          </form>
          {user && (
            <span className="topbar-user">
              {mine.length > 0 ? (
                <MenuButton
                  label={<Badge name={name} />}
                  ariaLabel="我的內容"
                  title="我的內容"
                  className="user-menu"
                  items={mine}
                />
              ) : (
                <Badge name={name} />
              )}
              <UserBar me={me} />
            </span>
          )}
        </header>
        <main className="admin admin-main">{children}</main>
      </div>
      {tokens && <DesktopTokensDialog onClose={() => setTokens(false)} />}
    </div>
  );
}
