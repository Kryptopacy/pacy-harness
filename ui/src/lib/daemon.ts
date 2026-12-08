// Shared daemon URL resolution & authenticated fetch for the dashboard.
//
// Priority:
//   1. NEXT_PUBLIC_DAEMON_HTTP_URL / NEXT_PUBLIC_DAEMON_WS_URL (build-time,
//      set by docker-compose for deployments)
//   2. Derived pair: give one and the other is inferred (http <-> ws)
//   3. localhost:8765 (local dev default)

import { getCredential } from "./auth";

export function daemonHttpUrl(): string {
  const explicit = process.env.NEXT_PUBLIC_DAEMON_HTTP_URL;
  if (explicit) return explicit.replace(/\/+$/, "");
  const ws = process.env.NEXT_PUBLIC_DAEMON_WS_URL;
  if (ws) {
    return ws.replace(/^ws/, "http").replace(/\/ws\/?$/, "").replace(/\/+$/, "");
  }
  return "http://localhost:8765";
}

export function daemonWsUrl(path: string = "/ws"): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  const explicit = process.env.NEXT_PUBLIC_DAEMON_WS_URL;
  if (explicit && normalizedPath === "/ws") return explicit;
  return daemonHttpUrl().replace(/^http/, "ws") + normalizedPath;
}

export async function authedFetch(
  pathOrUrl: string,
  init: RequestInit = {}
): Promise<Response> {
  const token = await getCredential();
  const headers = new Headers(init.headers);
  if (token) {
    headers.set("Authorization", `Bearer ${token}`);
    headers.set("X-Pacy-Token", token);
  }
  const url = pathOrUrl.startsWith("http")
    ? pathOrUrl
    : `${daemonHttpUrl()}${pathOrUrl.startsWith("/") ? pathOrUrl : `/${pathOrUrl}`}`;
  return fetch(url, { ...init, headers });
}
