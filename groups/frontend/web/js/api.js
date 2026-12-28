export class ApiError extends Error {
  constructor(status, code, message) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

let csrfToken = null;

export function setCsrfToken(value) {
  csrfToken = value || null;
}

export async function api(path, options = {}) {
  const {
    method = "GET",
    body,
    csrf = false,
    redirectOnUnauthorized = true,
  } = options;
  const headers = { Accept: "application/json" };
  const init = {
    method,
    headers,
    credentials: "same-origin",
    cache: "no-store",
  };
  if (method !== "GET") {
    headers["Content-Type"] = "application/json";
    if (csrf && csrfToken) headers["X-CSRF-Token"] = csrfToken;
    init.body = JSON.stringify(body ?? {});
  }
  let response;
  try {
    response = await fetch(path, init);
  } catch {
    throw new ApiError(0, "network_error", "无法连接本机前端服务，请确认 LabMonitor 仍在运行");
  }
  let payload = null;
  try {
    payload = await response.json();
  } catch {
    payload = null;
  }
  if (!response.ok || !payload || payload.ok !== true) {
    const message = payload?.error?.message || `请求失败（HTTP ${response.status}）`;
    const code = payload?.error?.code || "request_failed";
    const error = new ApiError(response.status, code, message);
    if (
      response.status === 401 &&
      redirectOnUnauthorized &&
      !path.startsWith("/api/auth/")
    ) {
      window.dispatchEvent(new CustomEvent("lab:unauthorized"));
    }
    throw error;
  }
  return payload;
}
