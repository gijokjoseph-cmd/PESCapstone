const TOKEN_KEY = "eaa_admin_token";

export function getAdminToken(): string {
  return typeof window === "undefined" ? "" : window.localStorage.getItem(TOKEN_KEY) ?? "";
}

export function setAdminToken(token: string) {
  window.localStorage.setItem(TOKEN_KEY, token);
}

export async function api<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "Content-Type": "application/json", "x-admin-token": getAdminToken() },
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error ?? `Request failed (${res.status})`);
  return data as T;
}

export const pct = (v: number | null | undefined) => (v === null || v === undefined ? "n/a" : `${Math.round(v * 100)}%`);

export async function uploadFile<T>(file: File, params: Record<string, string>): Promise<T> {
  const query = new URLSearchParams({ action: "upload", filename: file.name, ...params });
  const res = await fetch(`/api/docs?${query}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream", "x-admin-token": getAdminToken() },
    body: file,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error ?? `Upload failed (${res.status})`);
  return data as T;
}
export const num = (v: number | null | undefined, d = 2) => (v === null || v === undefined ? "n/a" : v.toFixed(d));
