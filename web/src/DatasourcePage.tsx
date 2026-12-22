import { useEffect, useState } from "react";
import { Icon, RowMenu } from "./adminList";
import { api, errorText } from "./api";
import { useContentManage } from "./ContentManage";
import { type DatasourceDetail, datasourceApi } from "./Datasources";
import { ALL_DATASOURCES, explorePath, Link, navigate, projectTrail, reportPath, usePageTitle } from "./nav";
import { useExtracts } from "./ReportManage";
import { formatTime } from "./Server";
import type { Me, ProjectInfo } from "./types";

type Tab = "workbooks" | "extracts" | "fields" | "versions";

/**
 * 資料源頁（Tableau Server 的 data source 頁）：上面是導覽路徑、名稱、「…」選單（下載，能管理的人還有改名、移動、
 * 權限、擁有者、重新整理萃取、刪除）與詳細資料（擁有者、連線、萃取更新的時間、版本）；下面是分頁——用到的報表
 * （Tableau 的 Connected Workbooks）、萃取更新（Extract Refreshes：能排的人才有，萃取型的資料源才有）、欄位、版本。
 */
export function DatasourcePage({ id, me }: { id: string; me: Me }) {
  const [detail, setDetail] = useState<DatasourceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [projects, setProjects] = useState<ProjectInfo[]>([]);
  const [tab, setTab] = useState<Tab>("workbooks");
  // 改名、移動、換擁有者之後重新讀取（畫面不先清掉）
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    setDetail(null);
    setError(null);
    setTab("workbooks");
  }, [id]);
  useEffect(() => {
    void revision;
    datasourceApi
      .detail(id)
      .then(setDetail)
      .catch((e: unknown) => setError(errorText(e)));
    api
      .projects()
      .then(setProjects)
      .catch(() => setProjects([]));
  }, [id, revision]);
  const manage = useContentManage({
    me,
    datasources: true,
    onChanged: (change) => {
      // 沒做成的修改不重新讀取：失敗的原因與對話框留在畫面上
      if (!change.ok) return;
      if (change.action === "delete") navigate(ALL_DATASOURCES);
      else setRevision((n) => n + 1);
    },
  });
  // 能不能排由伺服器決定：不能排的人、Live 的資料源沒有這個分頁
  const extract = useExtracts({
    kind: "datasource",
    id,
    enabled: !!me.user && !!detail?.extract,
    revision,
    name: detail?.name,
  });
  const schedulable = !!extract.extracts;
  useEffect(() => {
    // 交給別人、移走之後不能再排：分頁不見了就回到第一個
    if (!schedulable) setTab((current) => (current === "extracts" ? "workbooks" : current));
  }, [schedulable]);
  usePageTitle(detail?.name);
  if (error)
    return (
      <>
        <nav className="admin-crumb" aria-label="導覽路徑">
          <Link to="/explore">探索</Link>
        </nav>
        <p className="error">找不到這個資料源：{error}</p>
        <p>
          <Link to={ALL_DATASOURCES}>回到資料源的清單</Link>
        </p>
      </>
    );
  if (!detail) return <p>載入中…</p>;
  const items = manage.rowItems({
    kind: "datasource",
    id: detail.id,
    name: detail.name,
    source: { version: detail.version, can_download: !!detail.can.ExportXml },
  });
  const trail = projectTrail(projects, detail.project);
  const latest = detail.versions[0];
  const fields = detail.fields.filter((f) => !f.hidden);
  const tabs: [Tab, string, number][] = [
    ["workbooks", "用到的報表", detail.used_by.length],
    ...(schedulable ? [["extracts", "萃取更新", extract.extractCount] as [Tab, string, number]] : []),
    ["fields", "欄位", fields.length],
    ["versions", "版本", detail.versions.length],
  ];
  const details: [string, React.ReactNode][] = [
    ["擁有者", detail.owner],
    ["連線", detail.connection],
  ];
  if (detail.extract) details.push(["萃取更新", detail.refreshed_at ? formatTime(detail.refreshed_at) : "—"]);
  return (
    <div className="report-page datasource-page">
      <nav className="admin-crumb" aria-label="導覽路徑">
        <Link to="/explore">探索</Link>
        {trail.length > 0 ? (
          trail.map((p) => (
            <span key={p.id}>
              <span className="sep">/</span>
              <Link to={explorePath(p.id)}>{p.name}</Link>
            </span>
          ))
        ) : (
          <span>
            <span className="sep">/</span>
            {detail.project_path}
          </span>
        )}
        <span className="sep">/</span>
        <span>{detail.name}</span>
      </nav>
      <div className="content-head">
        <span className="content-icon large">
          <Icon name="datasource" />
        </span>
        <div>
          <div className="report-title">
            <h1>{detail.name}</h1>
            {items.length > 0 && <RowMenu name={detail.name} items={items} />}
          </div>
          <dl className="content-meta">
            {details.map(([label, value]) => (
              <div key={label}>
                <dt>{label}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          {latest && (
            <p className="content-version">
              第 {latest.version} 版，{latest.publisher} 發布於 {formatTime(latest.published_at)}
            </p>
          )}
        </div>
      </div>
      {manage.messages}
      <nav className="tabs underline" aria-label="資料源的內容">
        {tabs.map(([key, label, count]) => (
          <button
            key={key}
            type="button"
            className={key === tab ? "active" : ""}
            aria-current={key === tab ? "page" : undefined}
            onClick={() => setTab(key)}
          >
            {label}
            <span className="tab-count">{count}</span>
          </button>
        ))}
      </nav>
      {tab === "workbooks" && (
        <section className="admin-section table-scroll" aria-label="用到的報表">
          {detail.used_by.length === 0 ? (
            <p className="hint">沒有你看得到的報表用到這個資料源。</p>
          ) : (
            <table className="admin-table">
              <thead>
                <tr>
                  <th>名稱</th>
                </tr>
              </thead>
              <tbody>
                {detail.used_by.map((r) => (
                  <tr key={r.id} data-report={r.id}>
                    <td className="name-cell">
                      <span className="name-wrap">
                        <Icon name="workbook" />
                        <Link to={reportPath(r.id)}>{r.name}</Link>
                      </span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
      {tab === "extracts" && schedulable && <section className="admin-section">{extract.extracts}</section>}
      {tab === "fields" && (
        <section className="admin-section table-scroll" aria-label="欄位">
          {fields.length === 0 ? (
            <p className="hint">沒有「連線」的權限時不顯示欄位。</p>
          ) : (
            <table className="admin-table">
              <thead>
                <tr>
                  <th>名稱</th>
                  <th>角色</th>
                  <th>型別</th>
                  <th>公式</th>
                </tr>
              </thead>
              <tbody>
                {fields.map((f) => (
                  <tr key={f.caption}>
                    <td>{f.caption}</td>
                    <td>{f.role === "measure" ? "量值" : "維度"}</td>
                    <td>{f.datatype}</td>
                    <td className="formula">{f.formula ?? ""}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </section>
      )}
      {tab === "versions" && (
        <section className="admin-section table-scroll" aria-label="版本">
          <table className="admin-table">
            <thead>
              <tr>
                <th>版本</th>
                <th>發布</th>
                <th>發布的人</th>
                <th>說明</th>
                {detail.can.ExportXml && <th aria-label="下載" />}
              </tr>
            </thead>
            <tbody>
              {detail.versions.map((v) => (
                <tr key={v.version} data-version={v.version}>
                  <td>第 {v.version} 版</td>
                  <td className="nowrap">{formatTime(v.published_at)}</td>
                  <td>{v.publisher}</td>
                  <td>{v.comment}</td>
                  {detail.can.ExportXml && (
                    <td>
                      <a href={datasourceApi.downloadUrl(detail.id, v.version)} download>
                        下載
                      </a>
                    </td>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      )}
      {manage.dialogs}
    </div>
  );
}
