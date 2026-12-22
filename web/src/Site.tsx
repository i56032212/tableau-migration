import { useEffect, useMemo, useRef, useState } from "react";
import {
  Icon,
  type IconName,
  MenuButton,
  RowActions,
  RowMenu,
  SelectAll,
  SelectionActions,
  SelectRow,
  type Sorting,
  SortHeader,
  useSelection,
} from "./adminList";
import { api, errorText } from "./api";
import { type Target, useContentManage } from "./ContentManage";
import { type DatasourceItem, datasourceApi } from "./Datasources";
import {
  datasourcePath,
  explorePath,
  Link,
  navigate,
  projectTrail,
  redirect,
  reportPath,
  usePageTitle,
  viewPath,
} from "./nav";
import { useExtracts } from "./ReportManage";
import { formatTime } from "./Server";
import type { DatasourceSummary, Me, ProjectInfo, WorkbookSummary } from "./types";
import { type FavoriteItem, type RecentItem, type ViewerAccess, viewerApi } from "./viewerApi";

/**
 * 伺服器上檢視者看到的頁面（版面照 Tableau Server）：首頁（我的最愛、最近檢視）、探索（依內容類型或一層一層的
 * Project 瀏覽）、報表頁（Tableau 的 workbook 頁：檢視、資料源、萃取更新的分頁）。都放在共用的外框（Shell.tsx）裡；
 * 桌面版的起始頁在 App.tsx。內容的管理（每一列的「…」、選取之後的「動作」、「新增」）在 ContentManage.tsx。
 */

type ViewKind = "dashboard" | "story" | "worksheet";
const VIEW_KINDS: Record<ViewKind, { label: string; path: "d" | "story" | "s" }> = {
  dashboard: { label: "dashboard", path: "d" },
  story: { label: "Story", path: "story" },
  worksheet: { label: "工作表", path: "s" },
};

/** 報表裡看得到的檢視（隱藏的工作表不列）：dashboard、Story、工作表。 */
function viewsOf(report: WorkbookSummary): { id: string; name: string; kind: ViewKind }[] {
  return [
    ...report.dashboards.map((d) => ({ id: d.id, name: d.name, kind: "dashboard" as const })),
    ...(report.stories ?? []).map((s) => ({ id: s.id, name: s.name, kind: "story" as const })),
    ...report.worksheets.filter((w) => !w.hidden).map((w) => ({ id: w.id, name: w.name, kind: "worksheet" as const })),
  ];
}

function time(value: string | null | undefined): number {
  const parsed = value ? Date.parse(value) : Number.NaN;
  return Number.isNaN(parsed) ? 0 : parsed;
}

/** 我的最愛（伺服器有報表庫、有登入的人才有；沒有時 favorites 是 null，畫面上不出現星號）。 */
function useFavorites(enabled: boolean) {
  const [favorites, setFavorites] = useState<FavoriteItem[] | null>(null);
  useEffect(() => {
    if (!enabled) return;
    viewerApi
      .favorites()
      .then(setFavorites)
      .catch(() => setFavorites(null));
  }, [enabled]);
  const has = (report: string, view: string | null) =>
    !!favorites?.some((f) => f.report === report && f.view === view);
  const toggle = (report: string, view: string | null) =>
    void viewerApi
      .setFavorite(report, view, !has(report, view))
      .then(setFavorites)
      .catch(() => undefined);
  return { favorites, has, toggle };
}

/** 我的最愛的星號（Tableau Server 內容名稱旁邊的星號）。 */
function Star({ on, label, onToggle }: { on: boolean; label: string; onToggle: () => void }) {
  return (
    <button
      type="button"
      className={`star${on ? " on" : ""}`}
      aria-pressed={on}
      aria-label={on ? `從我的最愛移除「${label}」` : `把「${label}」加入我的最愛`}
      title={on ? "從我的最愛移除" : "加入我的最愛"}
      onClick={onToggle}
    >
      {on ? "★" : "☆"}
    </button>
  );
}

// ------------------------------------------------------------ 首頁

/** 首頁上一張內容的卡片：圖示、名稱、下面一行小字，右邊可以放星號。 */
function Card({
  to,
  icon,
  name,
  sub,
  children,
}: {
  to: string;
  icon: IconName;
  name: string;
  sub?: string;
  children?: React.ReactNode;
}) {
  return (
    <li className="content-card">
      <Link to={to} className="card-link">
        <span className="card-icon">
          <Icon name={icon} />
        </span>
        <span className="card-text">
          <span className="card-name">{name}</span>
          {sub && <span className="card-sub">{sub}</span>}
        </span>
      </Link>
      {children}
    </li>
  );
}

const HOME_REPORTS = 12;

/**
 * 首頁（Tableau Server 的 Home）：我的最愛、最近檢視，下面是站台上的報表（最多 12 份，其餘到「探索」看）。
 * 之前首頁的網址（/?project=、/?q=）換到探索頁。
 */
export function SiteHome({ me, search }: { me: Me; search: string }) {
  const [workbooks, setWorkbooks] = useState<WorkbookSummary[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [recents, setRecents] = useState<RecentItem[] | null>(null);
  const { favorites, toggle } = useFavorites(!!me.user);
  const legacy = useMemo(() => {
    const params = new URLSearchParams(search);
    return params.has("project") || params.has("q");
  }, [search]);
  useEffect(() => {
    if (legacy) redirect(`/explore${search}`);
  }, [legacy, search]);
  useEffect(() => {
    api
      .workbooks()
      .then(setWorkbooks)
      .catch((e: Error) => setError(e.message));
    if (me.user)
      viewerApi
        .recents()
        .then(setRecents)
        .catch(() => setRecents(null));
  }, [me.user]);
  if (legacy) return null;
  // 報表庫的報表以發布時的名稱顯示（與報表清單相同）
  const reportName = (report: string, fallback: string) => workbooks?.find((w) => w.id === report)?.name ?? fallback;
  const viewLink = (report: string, view: string) => {
    const kind = workbooks && viewsOf(workbooks.find((w) => w.id === report) ?? EMPTY).find((v) => v.id === view)?.kind;
    return kind ? viewPath(report, VIEW_KINDS[kind].path, view) : `/w/${encodeURIComponent(report)}`;
  };
  // 站台上的報表：看的人多的排前面，其次是最近修改的
  const popular = [...(workbooks ?? [])]
    .sort(
      (a, b) =>
        (b.visits ?? 0) - (a.visits ?? 0) ||
        time(b.modified_at) - time(a.modified_at) ||
        a.name.localeCompare(b.name, "zh-Hant"),
    )
    .slice(0, HOME_REPORTS);
  return (
    <>
      <h1>首頁</h1>
      {error && <p className="error">無法連到查詢服務：{error}</p>}
      {favorites && favorites.length > 0 && (
        <section className="home-section" aria-label="我的最愛">
          <h2>我的最愛</h2>
          <ul className="content-cards">
            {favorites.map((f) => {
              const report = reportName(f.report, f.report_name);
              const label = f.view_name ? `${report}／${f.view_name}` : report;
              return (
                <Card
                  key={`${f.report}:${f.view ?? ""}`}
                  to={f.view ? viewLink(f.report, f.view) : reportPath(f.report)}
                  icon={f.view ? "view" : "workbook"}
                  name={f.view_name ?? report}
                  sub={f.view_name ? report : "報表"}
                >
                  <Star on label={label} onToggle={() => toggle(f.report, f.view)} />
                </Card>
              );
            })}
          </ul>
        </section>
      )}
      {recents && recents.length > 0 && (
        <section className="home-section" aria-label="最近檢視">
          <h2>最近檢視</h2>
          <ul className="content-cards">
            {recents.map((r) => (
              <Card
                key={`${r.report}:${r.view}`}
                to={viewLink(r.report, r.view)}
                icon="view"
                name={r.view_name}
                sub={reportName(r.report, r.report_name)}
              />
            ))}
          </ul>
        </section>
      )}
      {workbooks && workbooks.length > 0 && (
        <section className="home-section" aria-label="報表">
          <h2>
            報表
            <Link to="/explore?type=workbooks" className="see-all">
              查看全部（{workbooks.length}）
            </Link>
          </h2>
          <ul className="content-cards">
            {popular.map((wb) => (
              <Card
                key={wb.id}
                to={reportPath(wb.id)}
                icon="workbook"
                name={wb.name}
                sub={[wb.project_name, wb.owner].filter(Boolean).join("・") || undefined}
              />
            ))}
          </ul>
        </section>
      )}
      {workbooks?.length === 0 && (
        <p className="hint">
          {me.mode === "none" ? "fixtures 中沒有報表。" : "沒有可以檢視的報表；請向報表的擁有者申請權限。"}
        </p>
      )}
    </>
  );
}

const EMPTY: WorkbookSummary = { id: "", workbook: "", name: "", dashboards: [], worksheets: [], unsupported: 0 };

// ------------------------------------------------------------ 探索

type SortColumn = "name" | "owner" | "modified" | "visits";
const SORT_KEY = "tmig.home.sort";
const SORTS: { value: SortColumn; label: string }[] = [
  { value: "name", label: "名稱" },
  { value: "owner", label: "擁有者" },
  { value: "modified", label: "最近修改" },
  { value: "visits", label: "檢視次數" },
];
/** 第一次依這一欄排序時的方向：修改時間與檢視次數是大的在前 */
const DESCENDING: Record<SortColumn, boolean> = { name: false, owner: false, modified: true, visits: true };

type ContentType = "projects" | "workbooks" | "views" | "datasources";

interface Row {
  key: string;
  /** tableau：Tableau 匯入、還沒發布到這裡的 workbook（只有站台管理員在 Project 的頁面看得到，用來設權限） */
  kind: "project" | "workbook" | "tableau" | "datasource" | ViewKind;
  name: string;
  /** 連到哪裡；還沒發布的 workbook 沒有地方可以連 */
  to?: string;
  /** 所在的 Project（報表與檢視） */
  project?: { id: string; name: string } | null;
  /** 所在的報表（檢視） */
  report?: WorkbookSummary;
  owner?: string | null;
  modified?: string | null;
  visits?: number | null;
  /** 裡面有什麼（Project 的報表數、報表的檢視數；資料源是用到它的報表數） */
  contents?: string;
  /** 資料源：連線的種類，與萃取最後更新的時間（Live 連線沒有） */
  connection?: string;
  refreshed?: string | null;
  unsupported?: number;
  /** 我的最愛的對象 */
  favorite?: { report: string; view: string | null };
  /** 可以管理的對象（「…」選單與勾選）；能做什麼由 ContentManage 決定 */
  target?: Target;
}

const KIND_NAMES: Record<Row["kind"], string> = {
  project: "Project",
  workbook: "報表",
  tableau: "報表",
  datasource: "資料源",
  dashboard: "dashboard",
  story: "Story",
  worksheet: "工作表",
};
const KIND_ICONS: Record<Row["kind"], IconName> = {
  project: "project",
  workbook: "workbook",
  tableau: "workbook",
  datasource: "datasource",
  dashboard: "view",
  story: "view",
  worksheet: "view",
};

/**
 * 探索（Tableau Server 的 Explore）：最上層依內容類型列出（最上層的 Project、所有報表、所有檢視、所有資料源），
 * 點 Project 一層一層進去（裡面的 Project、報表與資料源列在同一張清單）；清單可以排序，上方的搜尋框邊打邊找全部的
 * 報表、檢視與資料源。能管理內容的人（報表與資料源的擁有者、Project 的負責人、站台管理員）在清單上勾選後用「動作」
 * 一次處理多個，或用每一列名稱後面的「…」；「新增」建立 Project 與發布資料源。
 */
export function ExplorePage({ me, search: locationSearch }: { me: Me; search: string }) {
  const [workbooks, setWorkbooks] = useState<WorkbookSummary[] | null>(null);
  const [projects, setProjects] = useState<ProjectInfo[]>([]);
  const [error, setError] = useState<string | null>(null);
  // 看得到的 Published Data Source；伺服器沒有資料源庫、沒有登入的人時為 null（不列這一類）
  const [sources, setSources] = useState<DatasourceItem[] | null>(null);
  const { favorites, has, toggle } = useFavorites(!!me.user);
  const [sort, setSort] = useState<{ column: SortColumn; descending: boolean }>(() => {
    const saved = window.localStorage.getItem(SORT_KEY);
    const column = SORTS.some((s) => s.value === saved) ? (saved as SortColumn) : "name";
    return { column, descending: DESCENDING[column] };
  });
  // 管理的動作（改名、移動、刪除…）做完之後重新讀取（畫面不先清掉）
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    void revision;
    api
      .workbooks()
      .then(setWorkbooks)
      .catch((e: Error) => setError(e.message));
    api
      .projects()
      .then(setProjects)
      .catch(() => setProjects([]));
    if (me.user)
      datasourceApi
        .list()
        .then(setSources)
        .catch(() => setSources(null));
  }, [me.user, revision]);

  const params = new URLSearchParams(locationSearch);
  const text = (params.get("q") ?? "").trim();
  const query = text.toLowerCase();
  const matches = (value: string | null | undefined) => !!value && value.toLowerCase().includes(query);
  const project = projects.find((p) => p.id === params.get("project")) ?? null;
  // 刪掉目前所在的 Project 之後回到上一層：「已刪除」留在畫面上，不跟著換頁清掉
  const keepMessage = useRef(false);
  const manage = useContentManage({
    me,
    datasources: sources !== null,
    onChanged: (change) => {
      setRevision((n) => n + 1);
      if (change.ok && change.action === "delete" && project && change.targets.some((t) => t.id === project.id)) {
        keepMessage.current = true;
        navigate(explorePath(project.parent ?? undefined));
      }
    },
  });
  const forget = manage.clear;
  // 換到另一個 Project、另一類內容或搜尋時（locationSearch 變了），清掉上一頁的訊息
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (keepMessage.current) keepMessage.current = false;
    else forget();
  }, [forget, locationSearch]);
  const asked = params.get("type");
  const type: ContentType =
    asked === "projects" || asked === "workbooks" || asked === "views" || (asked === "datasources" && me.user)
      ? asked
      : projects.length > 0
        ? "projects"
        : "workbooks";
  const all = workbooks ?? [];
  const published = sources ?? [];
  const sortable = all.reduce(
    (found, wb) => ({
      name: true,
      owner: found.owner || !!wb.owner,
      modified: found.modified || !!wb.modified_at,
      visits: found.visits || (wb.visits !== null && wb.visits !== undefined),
    }),
    // 資料源都有擁有者與發布的時間
    { name: true, owner: published.length > 0, modified: published.length > 0, visits: false },
  );
  const column: SortColumn = sortable[sort.column] ? sort.column : "name";
  const descending = sortable[sort.column] ? sort.descending : false;
  const choose = (next: SortColumn, flip?: boolean) => {
    setSort({ column: next, descending: flip ?? DESCENDING[next] });
    window.localStorage.setItem(SORT_KEY, next);
  };
  const sorting: Sorting<Row> = {
    rows: [],
    column,
    descending,
    toggle: (c) => choose(c as SortColumn, c === column ? !descending : undefined),
    set: (c, d) => choose(c as SortColumn, d),
  };

  // 這個 Project（含下層）裡的報表數
  const within = (id: string) => all.filter((wb) => projectTrail(projects, wb.project).some((p) => p.id === id)).length;
  const projectRow = (p: ProjectInfo): Row => ({
    key: `project:${p.id}`,
    kind: "project",
    name: p.name,
    to: explorePath(p.id),
    owner: p.owner,
    contents: `${within(p.id)} 份報表`,
    target: { kind: "project", id: p.id, name: p.name },
  });
  // Tableau 匯入、還沒發布到報表庫的 workbook（站台管理員才有這份資料）：權限可以先設好
  const pending = (manage.site?.workbooks ?? []).filter((w) => !w.published);
  /** 沒有發布到報表庫、直接放在伺服器上的報表：權限是同一個 Project 裡同名的 Tableau workbook 的 */
  const imported = (wb: WorkbookSummary) =>
    pending.find((w) => w.project === wb.project && w.name.toLowerCase() === wb.name.toLowerCase());
  const reportTarget = (wb: WorkbookSummary): Target | undefined => {
    if (wb.published) return { kind: "report", id: wb.id, name: wb.name, published: wb.published };
    const workbook = imported(wb);
    return workbook && { kind: "tableau", id: workbook.id, name: wb.name };
  };
  const reportRow = (wb: WorkbookSummary): Row => ({
    key: `workbook:${wb.id}`,
    kind: "workbook",
    name: wb.name,
    to: reportPath(wb.id),
    project: wb.project && wb.project_name ? { id: wb.project, name: wb.project_name } : null,
    owner: wb.owner,
    modified: wb.modified_at,
    visits: wb.visits,
    contents: `${viewsOf(wb).length} 個檢視`,
    unsupported: wb.unsupported,
    favorite: { report: wb.id, view: null },
    target: reportTarget(wb),
  });
  const sourceRow = (item: DatasourceItem): Row => ({
    key: `datasource:${item.id}`,
    kind: "datasource",
    name: item.name,
    to: datasourcePath(item.id),
    project: { id: item.project, name: projects.find((p) => p.id === item.project)?.name ?? item.project_path },
    owner: item.owner,
    modified: item.published_at,
    contents: `用於 ${item.used_by.length} 份報表`,
    connection: item.connection,
    refreshed: item.refreshed_at,
    target: {
      kind: "datasource",
      id: item.id,
      name: item.name,
      source: { version: item.version, can_download: !!item.can.ExportXml },
    },
  });
  const viewRows = (wb: WorkbookSummary): Row[] =>
    viewsOf(wb).map((view) => ({
      key: `view:${wb.id}:${view.id}`,
      kind: view.kind,
      name: view.name,
      to: viewPath(wb.id, VIEW_KINDS[view.kind].path, view.id),
      project: wb.project && wb.project_name ? { id: wb.project, name: wb.project_name } : null,
      report: wb,
      owner: wb.owner,
      modified: wb.modified_at,
      favorite: { report: wb.id, view: view.id },
    }));

  let rows: Row[];
  if (query) {
    // 搜尋：全部的報表（名稱、擁有者、Project 的名稱）、資料源（名稱、擁有者）與檢視（名稱），不限目前的 Project
    rows = [
      ...all.filter((wb) => matches(wb.name) || matches(wb.owner) || matches(wb.project_name)).map(reportRow),
      ...published.filter((item) => matches(item.name) || matches(item.owner)).map(sourceRow),
      ...all.flatMap(viewRows).filter((row) => matches(row.name)),
    ];
  } else if (project) {
    const here = all.filter((wb) => wb.project === project.id);
    const served = new Set(here.map((wb) => imported(wb)?.id));
    rows = [
      ...projects.filter((p) => p.parent === project.id).map(projectRow),
      ...here.map(reportRow),
      ...pending
        .filter((w) => w.project === project.id && !served.has(w.id))
        .map(
          (w): Row => ({
            key: `tableau:${w.id}`,
            kind: "tableau",
            name: w.name,
            owner: w.owner,
            target: { kind: "tableau", id: w.id, name: w.name },
          }),
        ),
      ...published.filter((item) => item.project === project.id).map(sourceRow),
    ];
  } else if (type === "projects") {
    rows = projects.filter((p) => !p.parent).map(projectRow);
  } else if (type === "views") {
    rows = all.flatMap(viewRows);
  } else if (type === "datasources") {
    rows = published.map(sourceRow);
  } else {
    rows = all.map(reportRow);
  }
  const rank = (row: Row) => ({ project: 0, workbook: 1, tableau: 2, datasource: 3 })[row.kind as string] ?? 4;
  const byName = (a: Row, b: Row) => a.name.localeCompare(b.name, "zh-Hant");
  const compare: Record<SortColumn, (a: Row, b: Row) => number> = {
    name: byName,
    owner: (a, b) => (a.owner ?? "").localeCompare(b.owner ?? "", "zh-Hant"),
    modified: (a, b) => time(a.modified) - time(b.modified),
    visits: (a, b) => (a.visits ?? 0) - (b.visits ?? 0),
  };
  rows.sort(
    (a, b) =>
      // Project 在前、報表其次（還沒發布的在發布了的後面）、再來是資料源、檢視最後；沒有擁有者的排在最後
      rank(a) - rank(b) ||
      (column === "owner" ? Number(!a.owner) - Number(!b.owner) : 0) ||
      compare[column](a, b) * (descending ? -1 : 1) ||
      byName(a, b),
  );

  const starred = favorites !== null && rows.some((r) => r.favorite);
  // 每一列的「…」選單，與可以勾選的列（Project、報表庫的報表與資料源中，登入者至少能做一件事的）
  const menus = new Map(rows.map((r) => [r.key, r.target ? manage.rowItems(r.target) : []]));
  const showMenu = rows.some((r) => (menus.get(r.key)?.length ?? 0) > 0);
  const selectable = rows.filter((r) => r.target && r.target.kind !== "tableau" && manage.can(r.target));
  const selectableKeys = new Set(selectable.map((r) => r.key));
  const selection = useSelection(selectable.map((r) => r.key));
  const chosen = selectable.filter((r) => selection.has(r.key)).map((r) => r.target as Target);
  const newItems = query ? [] : manage.newItems(project?.id ?? null);
  const projectItems = project && !query ? manage.rowItems({ kind: "project", id: project.id, name: project.name }) : [];
  const showProject = !project && rows.some((r) => r.project);
  const showReport = rows.some((r) => r.report);
  const showContents = rows.some((r) => r.contents);
  // 只有資料源的清單（「所有資料源」）多列連線與萃取更新的時間（Tableau 的 Connects to 與 Live／Last extract）
  const showConnection = rows.length > 0 && rows.every((r) => r.kind === "datasource");
  // 清單裡沒有一列有值的欄不列（Project 沒有擁有者與修改時間、檢視沒有各自的檢視次數）
  const showOwner = rows.some((r) => r.owner);
  const showModified = rows.some((r) => r.modified);
  const showVisits = rows.some((r) => r.visits !== null && r.visits !== undefined);
  const trail = projectTrail(projects, project?.id);
  const counts: Record<ContentType, number> = {
    projects: projects.filter((p) => !p.parent).length,
    workbooks: all.length,
    views: all.reduce((n, wb) => n + viewsOf(wb).length, 0),
    datasources: published.length,
  };
  usePageTitle(project && !query ? project.name : "探索");
  const clear = () => {
    const rest = new URLSearchParams(locationSearch);
    rest.delete("q");
    const kept = rest.toString();
    navigate(`/explore${kept ? `?${kept}` : ""}`);
  };
  return (
    <div className="explore">
      {project && !query && (
        <nav className="admin-crumb" aria-label="導覽路徑">
          <Link to="/explore">探索</Link>
          {trail.map((p) => (
            <span key={p.id}>
              <span className="sep">/</span>
              {p.id === project.id ? <span>{p.name}</span> : <Link to={explorePath(p.id)}>{p.name}</Link>}
            </span>
          ))}
        </nav>
      )}
      <div className="explore-head">
        {project && !query ? (
          <div>
            <div className="report-title">
              <h1 className="content-title">
                <span className="content-icon">
                  <Icon name="project" />
                </span>
                {project.name}
              </h1>
              {projectItems.length > 0 && <RowMenu name={project.name} items={projectItems} />}
            </div>
            {project.owner && (
              <dl className="content-meta">
                <div>
                  <dt>擁有者</dt>
                  <dd>{project.owner}</dd>
                </div>
              </dl>
            )}
          </div>
        ) : (
          <h1>探索</h1>
        )}
        {!project && !query && workbooks && (
          <select
            aria-label="內容類型"
            className="content-type"
            value={type}
            onChange={(e) => navigate(`/explore?type=${e.target.value}`)}
          >
            {projects.length > 0 && <option value="projects">最上層的 Project（{counts.projects}）</option>}
            <option value="workbooks">所有報表（{counts.workbooks}）</option>
            <option value="views">所有檢視（{counts.views}）</option>
            {sources !== null && <option value="datasources">所有資料源（{counts.datasources}）</option>}
          </select>
        )}
      </div>
      {error && <p className="error">無法連到查詢服務：{error}</p>}
      {query && (
        <p className="search-summary">
          搜尋「{text}」：
          {rows.length > 0 ? `${rows.length} 筆` : `找不到符合的報表${sources !== null ? "、檢視或資料源" : "或檢視"}`}
          <button type="button" className="link" onClick={clear}>
            清除搜尋
          </button>
        </p>
      )}
      {manage.messages}
      {workbooks && (!query || selectable.length > 0) && (
        <div className="admin-actions explore-tools">
          {newItems.length > 0 && (
            <MenuButton
              label={
                <>
                  新增<span className="caret" aria-hidden="true">▾</span>
                </>
              }
              ariaLabel="新增"
              className="primary"
              items={newItems}
            />
          )}
          {selectable.length > 0 && <SelectionActions selection={selection} items={manage.bulkItems(chosen)} />}
          {!query && (
            <label className="sort-by">
              排序依據
              <select aria-label="排序依據" value={column} onChange={(e) => choose(e.target.value as SortColumn)}>
                {SORTS.filter((s) => sortable[s.value]).map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
      )}
      {!query && project && rows.length === 0 && (
        <p className="hint">{projectItems.length > 0 ? "這個 Project 裡還沒有內容。" : "這個 Project 裡沒有你可以看的內容。"}</p>
      )}
      {!query && !project && type === "datasources" && sources?.length === 0 && (
        <p className="hint">還沒有發布到伺服器的資料源。</p>
      )}
      {!query && !project && type !== "datasources" && workbooks?.length === 0 && rows.length === 0 && (
        <p className="hint">
          {me.mode === "none" ? "fixtures 中沒有報表。" : "沒有可以檢視的報表；請向報表的擁有者申請權限。"}
        </p>
      )}
      {rows.length > 0 && (
        <div className="table-scroll">
          <table className="admin-table explore-table">
            <thead>
              <tr>
                {selectable.length > 0 && <SelectAll selection={selection} />}
                {starred && <th className="star-cell" aria-label="我的最愛" />}
                <SortHeader sort={sorting} column="name">
                  名稱
                </SortHeader>
                {showMenu && <th className="row-actions" aria-label="動作" />}
                <th>類型</th>
                {showContents && <th>內容</th>}
                {showConnection && <th>連線</th>}
                {showConnection && <th>萃取更新</th>}
                {showReport && <th>報表</th>}
                {showProject && <th>Project</th>}
                {showOwner && (
                  <SortHeader sort={sorting} column="owner">
                    擁有者
                  </SortHeader>
                )}
                {showModified && (
                  <SortHeader sort={sorting} column="modified">
                    修改時間
                  </SortHeader>
                )}
                {showVisits && (
                  <SortHeader sort={sorting} column="visits">
                    檢視次數
                  </SortHeader>
                )}
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr
                  key={row.key}
                  className={selection.has(row.key) ? "selected" : undefined}
                  data-kind={row.kind}
                  data-report={row.kind === "workbook" ? row.favorite?.report : undefined}
                  data-project={row.kind === "project" ? row.key.slice("project:".length) : undefined}
                  data-workbook={row.kind === "tableau" ? row.key.slice("tableau:".length) : undefined}
                  data-datasource={row.kind === "datasource" ? row.key.slice("datasource:".length) : undefined}
                >
                  {selectable.length > 0 &&
                    (selectableKeys.has(row.key) ? (
                      <SelectRow selection={selection} id={row.key} name={row.name} />
                    ) : (
                      <td className="select-cell" />
                    ))}
                  {starred && (
                    <td className="star-cell">
                      {row.favorite && (
                        <Star
                          on={has(row.favorite.report, row.favorite.view)}
                          label={row.report ? `${row.report.name}／${row.name}` : row.name}
                          onToggle={() => row.favorite && toggle(row.favorite.report, row.favorite.view)}
                        />
                      )}
                    </td>
                  )}
                  <td className="name-cell">
                    <span className="name-wrap">
                      <Icon name={KIND_ICONS[row.kind]} />
                      <span className="name-text">
                        {row.to ? <Link to={row.to}>{row.name}</Link> : row.name}
                        {row.kind === "tableau" && (
                          <span className="tb-tag" title="Tableau 匯入的 workbook，還沒有發布到這裡；權限可以先設好">
                            還沒發布
                          </span>
                        )}
                        {!!row.unsupported && (
                          <span className="tb-tag" title={`有 ${row.unsupported} 筆不支援的元素`}>
                            不支援 {row.unsupported}
                          </span>
                        )}
                      </span>
                    </span>
                  </td>
                  {showMenu &&
                    ((menus.get(row.key)?.length ?? 0) > 0 ? (
                      <RowActions name={row.name} items={menus.get(row.key) ?? []} />
                    ) : (
                      <td className="row-actions" />
                    ))}
                  <td className="nowrap">{KIND_NAMES[row.kind]}</td>
                  {showContents && <td className="nowrap">{row.contents ?? ""}</td>}
                  {showConnection && <td className="nowrap">{row.connection ?? ""}</td>}
                  {showConnection && <td className="nowrap">{row.refreshed ? formatTime(row.refreshed) : "—"}</td>}
                  {showReport && <td>{row.report && <Link to={reportPath(row.report.id)}>{row.report.name}</Link>}</td>}
                  {showProject && <td>{row.project && <Link to={explorePath(row.project.id)}>{row.project.name}</Link>}</td>}
                  {showOwner && <td>{row.owner ?? ""}</td>}
                  {showModified && <td className="nowrap">{row.modified ? formatTime(row.modified) : ""}</td>}
                  {showVisits && (
                    <td title={row.visits !== null && row.visits !== undefined ? "最近 90 天的檢視次數" : undefined}>
                      {row.visits ?? ""}
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {manage.dialogs}
    </div>
  );
}

// ------------------------------------------------------------ 報表頁

type ReportTab = "views" | "datasources" | "extracts";

/**
 * 報表頁（Tableau Server 的 workbook 頁）：上面是導覽路徑、名稱、我的最愛的星號、「…」選單（下載、版本紀錄，
 * 能管理的人還有改名、移動、權限、擁有者、刪除）與詳細資料（擁有者、修改時間、版本、檢視次數）；下面是分頁——
 * 檢視、資料源、萃取更新。
 */
export function ReportPage({ workbook, me }: { workbook: string; me: Me }) {
  const [report, setReport] = useState<WorkbookSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [projects, setProjects] = useState<ProjectInfo[]>([]);
  // 資料源：沒有檢視報表定義的權限時不列（null）
  const [sources, setSources] = useState<DatasourceSummary[] | null>(null);
  const [access, setAccess] = useState<ViewerAccess | null>(null);
  const [tab, setTab] = useState<ReportTab>("views");
  // 改名、移動、換擁有者之後重新讀取（畫面不先清掉）
  const [revision, setRevision] = useState(0);
  const { has, toggle } = useFavorites(!!access?.store);
  useEffect(() => {
    setReport(null);
    setError(null);
    setTab("views");
  }, [workbook]);
  useEffect(() => {
    void revision;
    api
      .workbookSummary(workbook)
      .then(setReport)
      .catch((e: unknown) => setError(errorText(e)));
    api
      .projects()
      .then(setProjects)
      .catch(() => setProjects([]));
    api
      .datasources(workbook)
      .then(setSources)
      .catch(() => setSources(null));
    viewerApi
      .access(workbook)
      .then(setAccess)
      .catch(() => setAccess(null));
  }, [workbook, revision]);
  const manageable = !!report?.published && !!me.user;
  const manage = useContentManage({
    me,
    onChanged: (change) => {
      // 沒做成的修改不重新讀取：失敗的原因與對話框留在畫面上
      if (!change.ok) return;
      if (change.action === "delete") navigate("/explore");
      else setRevision((n) => n + 1);
    },
  });
  const extract = useExtracts({ kind: "report", id: workbook, enabled: manageable, revision, name: report?.name });
  usePageTitle(report?.name);
  if (error)
    return (
      <>
        <nav className="admin-crumb" aria-label="導覽路徑">
          <Link to="/explore">探索</Link>
        </nav>
        <p className="error">找不到這份報表：{error}</p>
        <p>
          <Link to="/explore">回到探索</Link>
        </p>
      </>
    );
  if (!report) return <p>載入中…</p>;
  const views = viewsOf(report);
  const tabs: [ReportTab, string, number][] = [["views", "檢視", views.length]];
  if (sources && sources.length > 0) tabs.push(["datasources", "資料源", sources.length]);
  if (manageable && extract.extracts) tabs.push(["extracts", "萃取更新", extract.extractCount]);
  const items = report.published
    ? manage.rowItems({ kind: "report", id: workbook, name: report.name, published: report.published })
    : [];
  const current = tabs.some(([key]) => key === tab) ? tab : "views";
  const details: [string, React.ReactNode][] = [];
  if (report.owner) details.push(["擁有者", report.owner]);
  if (report.modified_at) details.push(["修改時間", formatTime(report.modified_at)]);
  if (report.visits !== null && report.visits !== undefined)
    details.push(["檢視次數", <span title="最近 90 天的檢視次數">{report.visits} 次</span>]);
  return (
    <div className="report-page">
      <nav className="admin-crumb" aria-label="導覽路徑">
        <Link to="/explore">探索</Link>
        {projectTrail(projects, report.project).map((p) => (
          <span key={p.id}>
            <span className="sep">/</span>
            <Link to={explorePath(p.id)}>{p.name}</Link>
          </span>
        ))}
        <span className="sep">/</span>
        <span>{report.name}</span>
      </nav>
      <div className="content-head">
        <span className="content-icon large">
          <Icon name="workbook" />
        </span>
        <div>
          <div className="report-title">
            <h1>{report.name}</h1>
            {access?.store && <Star on={has(workbook, null)} label={report.name} onToggle={() => toggle(workbook, null)} />}
            {items.length > 0 && <RowMenu name={report.name} items={items} />}
          </div>
          <dl className="content-meta">
            {details.map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          {report.published && (
            <p className="content-version">
              第 {report.published.version} 版，{report.published.publisher} 發布於{" "}
              {formatTime(report.published.published_at)}
            </p>
          )}
        </div>
      </div>
      {report.unsupported > 0 && <div className="error">有 {report.unsupported} 筆不支援的元素</div>}
      {manage.messages}
      <nav className="tabs underline" aria-label="報表的內容">
        {tabs.map(([key, label, count]) => (
          <button
            key={key}
            type="button"
            className={key === current ? "active" : ""}
            aria-current={key === current ? "page" : undefined}
            onClick={() => setTab(key)}
          >
            {label}
            <span className="tab-count">{count}</span>
          </button>
        ))}
      </nav>
      {current === "views" && (
        <section className="admin-section table-scroll" aria-label="檢視">
          {views.length === 0 ? (
            <p className="hint">這份報表裡沒有你可以看的檢視。</p>
          ) : (
            <table className="admin-table">
              <thead>
                <tr>
                  {access?.store && <th className="star-cell" aria-label="我的最愛" />}
                  <th>名稱</th>
                  <th>類型</th>
                  <th>順序</th>
                </tr>
              </thead>
              <tbody>
                {views.map((view, index) => (
                  <tr key={`${view.kind}:${view.id}`} data-view={view.id}>
                    {access?.store && (
                      <td className="star-cell">
                        <Star
                          on={has(workbook, view.id)}
                          label={`${report.name}／${view.name}`}
                          onToggle={() => toggle(workbook, view.id)}
                        />
                      </td>
                    )}
                    <td className="name-cell">
                      <span className="name-wrap">
                        <Icon name="view" />
                        <Link to={viewPath(workbook, VIEW_KINDS[view.kind].path, view.id)}>{view.name}</Link>
                      </span>
                    </td>
                    <td>{VIEW_KINDS[view.kind].label}</td>
                    <td>{index + 1}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
      {current === "datasources" && sources && (
        <section className="admin-section table-scroll" aria-label="資料源">
          <table className="admin-table">
            <thead>
              <tr>
                <th>名稱</th>
                <th>連線</th>
              </tr>
            </thead>
            <tbody>
              {sources.map((d) => (
                <tr key={d.id} data-datasource={d.id}>
                  <td className="name-cell">
                    <span className="name-wrap">
                      <Icon name="datasource" />
                      <Link to={viewPath(workbook, "ds", d.id)}>{d.caption || d.name}</Link>
                    </span>
                  </td>
                  <td>
                    {d.published
                      ? "伺服器上的資料源"
                      : { extract: "萃取", live: "即時連線", file: "檔案" }[d.connection.kind]}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {current === "extracts" && <section className="admin-section">{extract.extracts}</section>}
      {manage.dialogs}
    </div>
  );
}
