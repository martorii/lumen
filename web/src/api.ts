export interface Root {
  id: number;
  path: string;
  name: string;
}

export interface Entry {
  name: string;
  path: string;
  is_dir: boolean;
  size: number;
  mtime: number;
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, init);
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      detail = ((await response.json()) as { detail?: string }).detail ?? detail;
    } catch {
      /* keep the generic message */
    }
    throw new Error(detail);
  }
  return response.status === 204 ? (undefined as T) : ((await response.json()) as T);
}

const json = (body: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

export const api = {
  roots: () => request<Root[]>("/api/roots"),
  addRoot: (path: string) => request<Root>("/api/roots", json({ path })),
  removeRoot: (id: number) => request<void>(`/api/roots/${id}`, { method: "DELETE" }),
  list: (path: string) => request<Entry[]>(`/api/fs/list?path=${encodeURIComponent(path)}`),
  text: (path: string) =>
    request<{ path: string; text: string }>(`/api/fs/text?path=${encodeURIComponent(path)}`),
  open: (path: string) => request<void>("/api/fs/open", json({ path })),
  reveal: (path: string) => request<void>("/api/fs/reveal", json({ path })),
};
