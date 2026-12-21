import { useCallback, useEffect, useState } from "react";
import { adminApi, DATASOURCE_CAPABILITIES, PermissionsDialog, type Rule, type Site } from "./Admin";
import { Icon, type MenuItem, RowActions } from "./adminList";
import { ApiError, request, UNAUTHORIZED_EVENT } from "./api";
import { ConfirmDialog } from "./dialogs";
import { download, Link } from "./nav";
import { formatTime, Modal } from "./Server";
import type { Me } from "./types";

// 伺服器上的 Published Data Source（tmig_service.datasource_api）：清單、發布、詳細資料、下載與管理

export interface DatasourceItem {
  id: string;
  name: string;
  content_url: string;
  project: string;
  project_path: string;
  owner: string;
  connection: string;
  extract: boolean;
  refreshed_at: string | null;
  version: number;
  published_at: string;
  rules: {
    grantee: { kind: "user" | "group"; name: string; domain?: string | null };
    capabilities: Record<string, "Allow" | "Deny">;
  }[];
  used_by: { id: string; name: string }[];
  can: Record<string, boolean>;
}

export interface DatasourceDetail extends DatasourceItem {
  versions: { version: number; published_at: string; publisher: string; comment: string; size: number }[];
  fields: { caption: string; role: string; datatype: string; formula: string | null; hidden: boolean }[];
  capabilities: Record<string, string>;
}

const json = (method: string, body: unknown) => ({ method, body: JSON.stringify(body) });
const path = (id: string) => `/api/datasources/${encodeURIComponent(id)}`;

export const datasourceApi = {
  list: () => request<DatasourceItem[]>("/api/datasources"),
  detail: (id: string) => request<DatasourceDetail>(path(id)),
  update: (id: string, body: Record<string, unknown>) => request<DatasourceItem>(path(id), json("PATCH", body)),
  remove: (id: string) => request<void>(path(id), { method: "DELETE" }),
  downloadUrl: (id: string, version: number) => `${path(id)}/versions/${version}/download`,
  async publish(file: File, name: string, project: string, comment: string): Promise<DatasourceItem> {
    // 網頁上傳：同名（或同一個網址名稱）的資料源直接覆蓋成新的版本（與 Tableau Server 的網頁上傳相同）
    const query = new URLSearchParams({ name, project, comment, overwrite: "true" });
    const response = await fetch(`/api/datasources/publish?${query}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    });
    if (response.status === 401) window.dispatchEvent(new Event(UNAUTHORIZED_EVENT));
    if (!response.ok) {
      let text = response.statusText;
      try {
        const body = await response.json();
        if (typeof body.detail === "string") text = body.detail;
      } catch {
        // 回應不是 JSON 時沿用狀態文字
      }
      throw new ApiError(response.status, text, `${response.status} ${text}`);
    }
    return (await response.json()) as DatasourceItem;
  },
};

export function PublishDatasourceDialog({
  projects,
  onClose,
  onDone,
}: {
  projects: { id: string; path: string }[];
  onClose: () => void;
  onDone: (item: DatasourceItem) => void;
}) {
  const [file, setFile] = useState<File | null>(null);
  const [name, setName] = useState("");
  const [project, setProject] = useState(projects[0]?.id ?? "default");
  const [comment, setComment] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return (
    <Modal title="發布資料源" onClose={onClose}>
      <div className="publish-form">
        <label>
          資料源檔案（.tdsx、.tds，或桌面版的 .tmigds）
          <input
            type="file"
            aria-label="資料源檔案"
            accept=".tdsx,.tds,.tmigds"
            onChange={(e) => {
              const chosen = e.target.files?.[0] ?? null;
              setFile(chosen);
              if (chosen && !name) setName(chosen.name.replace(/\.(tdsx?|tmigds)$/i, ""));
            }}
          />
        </label>
        <label>
          名稱
          <input aria-label="資料源名稱" value={name} onChange={(e) => setName(e.target.value)} />
        </label>
        {projects.length > 0 && (
          <label>
            Project
            <select aria-label="Project" value={project} onChange={(e) => setProject(e.target.value)}>
              {projects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.path}
                </option>
              ))}
            </select>
          </label>
        )}
        <label>
          版本說明（選填）
          <textarea aria-label="版本說明" rows={2} value={comment} onChange={(e) => setComment(e.target.value)} />
        </label>
        <p className="hint">
          與 Tableau
          相同，同一個網址名稱的資料源再發布為新版本；連到它的報表改用伺服器上的萃取（萃取更新一次，每份報表都看到新的資料）。
        </p>
        {error && <p className="error">{error}</p>}
      </div>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          disabled={!file || !name.trim() || busy}
          onClick={() => {
            if (!file) return;
            setBusy(true);
            datasourceApi
              .publish(file, name.trim(), project, comment)
              .then(onDone)
              .catch((e: Error) => setError(e.message))
              .finally(() => setBusy(false));
          }}
        >
          {busy ? "發布中…" : "發布"}
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

function DetailDialog({ id, onClose }: { id: string; onClose: () => void }) {
  const [detail, setDetail] = useState<DatasourceDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    datasourceApi
      .detail(id)
      .then(setDetail)
      .catch((e: Error) => setError(e.message));
  }, [id]);
  return (
    <Modal title={detail ? `資料源「${detail.name}」` : "資料源"} onClose={onClose} wide>
      {error && <p className="error">{error}</p>}
      {!detail && !error && <p>載入中…</p>}
      {detail && (
        <>
          <p className="hint">
            {detail.project_path}；擁有者 {detail.owner}；{detail.connection}
            {detail.refreshed_at ? `；萃取更新於 ${formatTime(detail.refreshed_at)}` : ""}
          </p>
          <h3>欄位</h3>
          {detail.fields.length === 0 ? (
            <p className="hint">沒有「連線」的權限時不顯示欄位。</p>
          ) : (
            <table className="list">
              <thead>
                <tr>
                  <th>名稱</th>
                  <th>角色</th>
                  <th>型別</th>
                  <th>公式</th>
                </tr>
              </thead>
              <tbody>
                {detail.fields
                  .filter((f) => !f.hidden)
                  .map((f) => (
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
          <h3>版本</h3>
          <table className="list">
            <thead>
              <tr>
                <th>版本</th>
                <th>發布</th>
                <th>發布的人</th>
                <th>說明</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {detail.versions.map((v) => (
                <tr key={v.version}>
                  <td>第 {v.version} 版</td>
                  <td>{formatTime(v.published_at)}</td>
                  <td>{v.publisher}</td>
                  <td>{v.comment}</td>
                  <td>
                    {detail.can.ExportXml && (
                      <a href={datasourceApi.downloadUrl(detail.id, v.version)} download>
                        下載
                      </a>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}
    </Modal>
  );
}

/** 改名、移到其他 Project、換擁有者（站台管理員）。 */
function DatasourceDialog({
  site,
  datasource,
  onClose,
  run,
}: {
  site: Site;
  datasource: DatasourceItem;
  onClose: () => void;
  run: (work: () => Promise<unknown>, done: string) => Promise<boolean>;
}) {
  const [name, setName] = useState(datasource.name);
  const [project, setProject] = useState(datasource.project);
  const [owner, setOwner] = useState(datasource.owner);
  return (
    <Modal title={`資料源「${datasource.name}」`} onClose={onClose}>
      <label className="admin-field">
        名稱
        <input value={name} onChange={(e) => setName(e.target.value)} />
      </label>
      <label className="admin-field">
        Project
        <select value={project} onChange={(e) => setProject(e.target.value)}>
          {site.projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.path}
            </option>
          ))}
        </select>
      </label>
      <label className="admin-field">
        擁有者
        <select value={owner} onChange={(e) => setOwner(e.target.value)}>
          {site.users.map((u) => (
            <option key={`${u.domain ?? ""}\\${u.name}`} value={u.name}>
              {u.full_name ? `${u.full_name}（${u.name}）` : u.name}
            </option>
          ))}
        </select>
      </label>
      <div className="dialog-actions">
        <button
          type="button"
          className="primary"
          onClick={() =>
            void run(() => datasourceApi.update(datasource.id, { name, project, owner }), "已更新資料源").then(
              (ok) => ok && onClose(),
            )
          }
        >
          儲存
        </button>
        <button type="button" onClick={onClose}>
          取消
        </button>
      </div>
    </Modal>
  );
}

/**
 * 資料源頁面（探索的「所有資料源」）：看得到的 Published Data Source、用到它的報表；每一列名稱後面的「…」下載、
 * 刪除，站台管理員還可以改名、移動、換擁有者與設權限。
 */
export function DatasourcesPage({ me }: { me: Me }) {
  const [items, setItems] = useState<DatasourceItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [publishing, setPublishing] = useState(false);
  const [showing, setShowing] = useState<string | null>(null);
  const [removing, setRemoving] = useState<DatasourceItem | null>(null);
  const [editing, setEditing] = useState<{ kind: "details" | "permissions"; item: DatasourceItem } | null>(null);
  // 站台管理員：改名、移動、換擁有者與設權限要從站台的 Project、使用者與群組中選
  const admin = !!me.user?.admin;
  const [site, setSite] = useState<Site | null>(null);
  useEffect(() => {
    if (admin)
      adminApi
        .site()
        .then(setSite)
        .catch(() => setSite(null));
  }, [admin]);
  const [projects, setProjects] = useState<{ id: string; path: string; can_publish: boolean }[]>([]);
  const reload = useCallback(() => {
    datasourceApi
      .list()
      .then(setItems)
      .catch((e: Error) => setError(e.message));
  }, []);
  useEffect(reload, [reload]);
  useEffect(() => {
    request<{ id: string; path: string; can_publish: boolean }[]>("/api/projects")
      .then(setProjects)
      .catch(() => setProjects([]));
  }, []);
  const publishable = projects.filter((p) => p.can_publish);
  /** 執行一個修改：成功後重新讀取，失敗時顯示原因。 */
  const run = async (work: () => Promise<unknown>, done: string): Promise<boolean> => {
    try {
      await work();
      setNotice(done);
      setError(null);
      reload();
      return true;
    } catch (e) {
      setError((e as Error).message);
      return false;
    }
  };
  const actions = (item: DatasourceItem): MenuItem[] => {
    const found: MenuItem[] = [];
    if (item.can.ExportXml)
      found.push({ label: "下載", onSelect: () => download(datasourceApi.downloadUrl(item.id, item.version)) });
    if (site) {
      found.push({
        label: "重新命名／移動／擁有者…",
        divided: true,
        onSelect: () => setEditing({ kind: "details", item }),
      });
      if (item.can.ChangePermissions)
        found.push({ label: "權限…", onSelect: () => setEditing({ kind: "permissions", item }) });
    }
    if (item.can.Delete) found.push({ label: "刪除…", danger: true, onSelect: () => setRemoving(item) });
    return found;
  };
  const menus = new Map((items ?? []).map((item) => [item.id, actions(item)]));
  const showMenu = [...menus.values()].some((found) => found.length > 0);
  return (
    <>
      <nav className="admin-crumb" aria-label="導覽路徑">
        <Link to="/explore">探索</Link>
      </nav>
      <h1>
        資料源
        {items && <span className="admin-count">{items.length}</span>}
      </h1>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      {notice && <p className="success">{notice}</p>}
      <section className="admin-section standalone">
        {publishable.length > 0 && (
          <div className="admin-actions">
            <button type="button" className="primary" onClick={() => setPublishing(true)}>
              發布資料源…
            </button>
          </div>
        )}
        {items && items.length === 0 && <p className="hint">還沒有發布到伺服器的資料源。</p>}
        {items && items.length > 0 && (
          <table className="admin-table">
            <thead>
              <tr>
                <th>名稱</th>
                {showMenu && <th className="row-actions" aria-label="動作" />}
                <th>Project</th>
                <th>擁有者</th>
                <th>連線</th>
                <th>萃取更新</th>
                <th>用到的報表</th>
              </tr>
            </thead>
            <tbody>
              {items.map((item) => (
                <tr key={item.id} data-datasource={item.id}>
                  <td className="name-cell">
                    <span className="name-wrap">
                      <Icon name="datasource" />
                      <span className="name-text">
                        <button type="button" className="link" onClick={() => setShowing(item.id)}>
                          {item.name}
                        </button>{" "}
                        <span className="hint">第 {item.version} 版</span>
                      </span>
                    </span>
                  </td>
                  {showMenu &&
                    ((menus.get(item.id)?.length ?? 0) > 0 ? (
                      <RowActions name={item.name} items={menus.get(item.id) ?? []} />
                    ) : (
                      <td className="row-actions" />
                    ))}
                  <td>{item.project_path}</td>
                  <td>{item.owner}</td>
                  <td>{item.connection}</td>
                  <td>{item.refreshed_at ? formatTime(item.refreshed_at) : "—"}</td>
                  <td>
                    {item.used_by.map((r, i) => (
                      <span key={r.id}>
                        {i > 0 && "、"}
                        <Link to={`/w/${encodeURIComponent(r.id)}/views`}>{r.name}</Link>
                      </span>
                    ))}
                    {item.used_by.length === 0 && <span className="hint">—</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </section>
      {publishing && (
        <PublishDatasourceDialog
          projects={publishable}
          onClose={() => setPublishing(false)}
          onDone={(item) => {
            setPublishing(false);
            setNotice(`已發布「${item.name}」第 ${item.version} 版`);
            reload();
          }}
        />
      )}
      {showing && <DetailDialog id={showing} onClose={() => setShowing(null)} />}
      {editing?.kind === "details" && site && (
        <DatasourceDialog site={site} datasource={editing.item} onClose={() => setEditing(null)} run={run} />
      )}
      {editing?.kind === "permissions" && site && (
        <PermissionsDialog
          title={`資料源「${editing.item.name}」的權限`}
          site={site}
          capabilities={DATASOURCE_CAPABILITIES}
          rules={editing.item.rules as Rule[]}
          locked={false}
          onClose={() => setEditing(null)}
          onSave={(rules) => run(() => datasourceApi.update(editing.item.id, { rules }), "已更新權限")}
        />
      )}
      {removing && (
        <ConfirmDialog
          title="刪除資料源"
          message={`刪除資料源「${removing.name}」與它的每一版？用到它的報表改用報表裡的資料。`}
          onClose={() => setRemoving(null)}
          onConfirm={() => run(() => datasourceApi.remove(removing.id), "已刪除資料源")}
        />
      )}
    </>
  );
}
