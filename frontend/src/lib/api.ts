/**
 * Typed client for the Conversa REST API (docs/ARCHITECTURE.md, HTTP API).
 *
 * Studio endpoints need the admin token; it lives in localStorage so a
 * reload keeps you signed in. Storage can throw (private mode, blocked
 * cookies), so every access is guarded.
 */
import { API_URL } from "@/lib/utils";

export const TOKEN_KEY = "conversa-admin-token";

export function getToken(): string {
  try {
    return localStorage.getItem(TOKEN_KEY) ?? "";
  } catch {
    return "";
  }
}

export function setToken(token: string): void {
  try {
    localStorage.setItem(TOKEN_KEY, token);
  } catch {}
}

export function clearToken(): void {
  try {
    localStorage.removeItem(TOKEN_KEY);
  } catch {}
}

/** 401: the token is missing or wrong. The Studio shows its sign-in screen. */
export class Unauthorized extends Error {
  constructor() {
    super("Admin access required");
    this.name = "Unauthorized";
  }
}

/** Any other non-2xx response; `detail` is FastAPI's error detail (422 → pydantic errors). */
export class ApiError extends Error {
  constructor(
    public status: number,
    public detail: unknown,
  ) {
    super(describeDetail(detail) || `Request failed (${status})`);
    this.name = "ApiError";
  }
}

/** The server couldn't be reached at all. */
export class NetworkError extends Error {
  constructor() {
    super(`Can't reach the Conversa server at ${API_URL}.`);
    this.name = "NetworkError";
  }
}

type Method = "GET" | "POST" | "PUT" | "DELETE";

export async function api<T>(
  path: string,
  { method = "GET", body, signal }: { method?: Method; body?: unknown; signal?: AbortSignal } = {},
): Promise<T> {
  const headers: Record<string, string> = {};
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";

  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      cache: "no-store",
      signal,
    });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") throw e;
    throw new NetworkError();
  }

  if (res.status === 401) throw new Unauthorized();
  const text = await res.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" && "detail" in data ? (data as { detail: unknown }).detail : data;
    throw new ApiError(res.status, detail);
  }
  return data as T;
}

export type ValidationIssue = { path: string; message: string };

// Location prefixes that only say where in the request the field was.
const LOC_NOISE = new Set(["body", "config", "query", "path"]);

/**
 * Flatten a 422 detail into readable "field: message" issues. Handles
 * FastAPI's request validation list and a plain pydantic `errors()` list.
 */
export function validationIssues(detail: unknown): ValidationIssue[] {
  if (!Array.isArray(detail)) return [];
  return detail.flatMap((item) => {
    if (!item || typeof item !== "object") return [];
    const { loc, msg } = item as { loc?: unknown[]; msg?: unknown };
    const parts = (Array.isArray(loc) ? loc : []).filter((p) => !LOC_NOISE.has(String(p)));
    const path = parts.map((p, i) => (typeof p === "number" ? `[${p}]` : `${i ? "." : ""}${p}`)).join("");
    return [{ path, message: String(msg ?? "Invalid value").replace(/^Value error, /, "") }];
  });
}

function describeDetail(detail: unknown): string {
  if (typeof detail === "string") return detail;
  const issues = validationIssues(detail);
  if (issues.length) return issues.map((i) => (i.path ? `${i.path}: ${i.message}` : i.message)).join("; ");
  return "";
}

/** A short message for any error thrown by `api()`. */
export function errorMessage(e: unknown): string {
  if (e instanceof Error) return e.message;
  return String(e);
}
