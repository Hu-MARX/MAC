import { notify } from "./notifications.js?v=phase19";

const UI_PROTOCOL_VERSION = 2;
let compatibilityPromise = Promise.resolve(false);

async function request(method, path, body) {
  const controller = new AbortController();
  const timeoutMs = method === "GET" ? 30000 : 600000;
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  let response;
  try {
    response = await fetch(path, {
      method,
      cache: method === "GET" ? "no-store" : "default",
      headers: body === undefined
        ? undefined
        : { "Content-Type": "application/json" },
      body: body === undefined ? undefined : JSON.stringify(body),
      signal: controller.signal,
    });
  } catch (cause) {
    const error = new Error(
      cause?.name === "AbortError"
        ? "请求超时，请重试"
        : "无法连接到 MAC 服务");
    error.code = cause?.name === "AbortError"
      ? "REQUEST_TIMEOUT"
      : "NETWORK_ERROR";
    error.path = path;
    throw error;
  } finally {
    clearTimeout(timeout);
  }

  if (!response.ok) {
    const text = await response.text();
    let detail = text;
    let code = `HTTP_${response.status}`;
    try {
      const parsed = JSON.parse(text);
      if (typeof parsed.detail === "object") {
        detail = parsed.detail.message || text;
        code = parsed.detail.code || code;
      } else {
        detail = parsed.detail || text;
      }
    } catch {}
    const error = new Error(String(detail || `HTTP ${response.status}`));
    error.status = response.status;
    error.code = code;
    error.path = path;
    throw error;
  }
  return response.json();
}

async function checkCompatibility() {
  const status = document.querySelector("#compat-status");
  for (let attempt = 0; attempt < 3; attempt += 1) {
    try {
      const meta = await request(
        "GET", `/api/meta?ui=${UI_PROTOCOL_VERSION}&attempt=${attempt}`);
      if (meta.protocol_version !== UI_PROTOCOL_VERSION) {
        status.hidden = false;
        status.textContent = "前后端协议版本不一致，请重启 MAC 后刷新页面";
        return false;
      }
      status.hidden = true;
      status.textContent = "";
      return true;
    } catch {
      if (attempt < 2) {
        await new Promise((resolve) => setTimeout(resolve, 500));
      }
    }
  }
  status.hidden = false;
  status.textContent = "MAC 服务暂时不可用，请稍后刷新页面";
  return false;
}

export function initializeApi() {
  compatibilityPromise = checkCompatibility();
  return compatibilityPromise;
}

export const api = {
  async get(path) {
    return request("GET", path);
  },

  async send(method, path, body, options = {}) {
    try {
      const compatible = await compatibilityPromise;
      if (!compatible) {
        const error = new Error("前后端版本不一致，请重启 MAC 服务");
        error.code = "PROTOCOL_MISMATCH";
        throw error;
      }
      return await request(method, path, body);
    } catch (error) {
      if (!options.silent) {
        const staleServer = error.status === 404 &&
          error.message.toLowerCase() === "not found";
        notify(staleServer
          ? "当前服务仍在运行旧版本代码，请关闭 MAC 服务窗口后重新启动，再重试此操作。"
          : `请求失败 ${error.status || ""}: ${error.message}`);
      }
      throw error;
    }
  },
};
