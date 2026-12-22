import { useEffect } from "react";
import type { ProjectInfo } from "./types";

// 頁面之間共用的路徑、換頁與連結（路由本身在 App.tsx）

export function navigate(to: string) {
  window.history.pushState(null, "", to);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** 換到另一個網址，不留下目前這一頁的紀錄（按「上一頁」不會回到轉址的那一頁）。 */
export function redirect(to: string) {
  window.history.replaceState(null, "", to);
  window.dispatchEvent(new PopStateEvent("popstate"));
}

/** 檢視（dashboard、工作表、Story）、資料源分頁與編輯器的網址。 */
export function viewPath(
  workbook: string,
  kind: "d" | "s" | "story" | "ds" | "edit" | "edit-d" | "edit-story" | "edit-ds",
  id: string,
): string {
  return `/w/${encodeURIComponent(workbook)}/${kind}/${encodeURIComponent(id)}`;
}

/** 報表頁（Tableau Server 的 workbook 頁）：這份報表的檢視、資料源與詳細資料。 */
export function reportPath(workbook: string): string {
  return `/w/${encodeURIComponent(workbook)}/views`;
}

/** 探索頁；給 Project 時是那個 Project 的頁面。 */
export function explorePath(project?: string | null): string {
  return project ? `/explore?project=${encodeURIComponent(project)}` : "/explore";
}

/** 探索裡資料源的清單（「所有資料源」）。 */
export const ALL_DATASOURCES = "/explore?type=datasources";

/** 資料源頁（Tableau Server 的 data source 頁）：用到它的報表、欄位與版本。 */
export function datasourcePath(id: string): string {
  return `/datasources/${encodeURIComponent(id)}`;
}

/** Project 與它的上層（由上而下）。 */
export function projectTrail(projects: ProjectInfo[], id: string | null | undefined): ProjectInfo[] {
  const trail: ProjectInfo[] = [];
  let current = projects.find((p) => p.id === id);
  while (current && !trail.includes(current)) {
    trail.unshift(current);
    const parent = current.parent;
    current = parent ? projects.find((p) => p.id === parent) : undefined;
  }
  return trail;
}

/** 以瀏覽器的下載開啟一個網址（選單的項目是按鈕，不是連結）。 */
export function download(url: string) {
  const link = document.createElement("a");
  link.href = url;
  link.download = "";
  document.body.appendChild(link);
  link.click();
  link.remove();
}

export const APP_TITLE = "Tableau 移轉檢視器";

/**
 * 瀏覽器分頁的標題（Tableau Server 是 view 的名稱）：這一頁的名稱，分頁、書籤與瀏覽紀錄才分得出是哪一份；
 * 離開這一頁時改回平台的名稱。桌面版的視窗標題是外殼的，不跟著變。
 */
export function usePageTitle(title: string | null | undefined): void {
  useEffect(() => {
    document.title = title || APP_TITLE;
    return () => {
      document.title = APP_TITLE;
    };
  }, [title]);
}

export function Link({ to, children, className }: { to: string; children: React.ReactNode; className?: string }) {
  return (
    <a
      href={to}
      className={className}
      onClick={(e) => {
        if (e.metaKey || e.ctrlKey || e.shiftKey) return;
        e.preventDefault();
        navigate(to);
      }}
    >
      {children}
    </a>
  );
}
