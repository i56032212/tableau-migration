import { useState } from "react";
import { ApiError, request, UNAUTHORIZED_EVENT } from "./api";
import { Modal } from "./Server";

// 伺服器上的 Published Data Source（tmig_service.datasource_api）的 API 與發布的對話框。清單在探索
// （Site.tsx 的 ExplorePage）、資料源頁在 DatasourcePage.tsx、管理的動作在 ContentManage.tsx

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
