import { api, setCsrfToken } from "./api.js";
import { brandMark, icon } from "./icons.js";
import { closeAllModals, setButtonBusy, openModal, serviceStateInfo, toast } from "./ui.js";
import { escapeHtml, formatShortDateTime, initialsOf, todayLabel } from "./utils.js";
import { mountAuth } from "./pages/auth.js";
import { mountOverview } from "./pages/overview.js";
import { mountModels } from "./pages/models.js";
import { mountAcquisition } from "./pages/acquisition.js";
import { mountAnalytics } from "./pages/analytics.js";
import { mountDatasets } from "./pages/datasets.js";
import { mountWorkOrders, openNotificationsModal } from "./pages/workorders.js";
import { openServicesModal } from "./pages/system.js";

const ROUTES = {
  overview: { title: "监测总览", label: "监测总览", icon: "grid", mount: mountOverview },
  models: { title: "模型管理", label: "模型管理", icon: "chip", mount: mountModels },
  acquisition: { title: "数据接入", label: "数据接入", icon: "plug", mount: mountAcquisition },
  analytics: { title: "监测分析", label: "监测分析", icon: "activity", mount: mountAnalytics },
  workorders: { title: "工单与维修", label: "工单与维修", icon: "wrench", mount: mountWorkOrders },
  datasets: { title: "数据集与来源", label: "数据集与来源", icon: "layers", mount: mountDatasets },
};
const NAV_ORDER = ["overview", "models", "acquisition", "analytics", "workorders", "datasets"];

const root = document.getElementById("root");
const state = {
  user: null,
  permissions: new Set(),
  csrf: null,
  services: null,
  runtime: null,
  gateway: null,
  serviceError: null,
  unreadNotifications: 0,
  route: null,
  cleanup: null,
  refreshHandler: null,
  serviceTimer: null,
  notificationsTimer: null,
  clockTimer: null,
};
let routeEpoch = 0;
let servicePollInFlight = false;
let notificationPollInFlight = false;
let loggingOut = false;
let shellEl = null;
let pageRoot = null;

function can(permission) {
  return state.permissions.has(permission);
}

function parseRoute() {
  return location.hash.replace(/^#\/?/, "").split("?")[0] || "overview";
}

function stopTimers() {
  if (state.serviceTimer) clearInterval(state.serviceTimer);
  if (state.notificationsTimer) clearInterval(state.notificationsTimer);
  if (state.clockTimer) clearInterval(state.clockTimer);
  state.serviceTimer = null;
  state.notificationsTimer = null;
  state.clockTimer = null;
}

function clearPage() {
  ++routeEpoch;
  if (typeof state.cleanup === "function") {
    try {
      state.cleanup();
    } catch {
      // A page cleanup must not prevent leaving it.
    }
  }
  state.cleanup = null;
  state.refreshHandler = null;
  state.route = null;
}

function applySession(payload) {
  state.user = payload.user;
  state.permissions = new Set(payload.permissions || []);
  state.csrf = payload.csrf || null;
  setCsrfToken(state.csrf);
}

async function pollServices() {
  if (!state.user || servicePollInFlight) return;
  servicePollInFlight = true;
  try {
    const data = await api("/api/system/processes");
    if (!state.user) return;
    state.services = data.processes || [];
    state.runtime = data.runtime || null;
    state.gateway = data.gateway || null;
    state.serviceError = null;
    updateServiceMini();
    window.dispatchEvent(new CustomEvent("lab:services-updated"));
  } catch (error) {
    if (error?.status !== 401 && state.user) {
      state.serviceError = error?.message || "无法读取后台服务状态";
      updateServiceMini();
    }
  } finally {
    servicePollInFlight = false;
  }
}

function updateServiceMini() {
  shellEl?.querySelectorAll("[data-service-row]").forEach((row) => {
    const name = row.dataset.serviceRow;
    const process = (state.services || []).find((item) => item.name === name);
    const dot = row.querySelector(".service-dot");
    const label = row.querySelector(".service-state");
    if (!process) {
      dot.className = "service-dot state-unknown";
      label.textContent = state.serviceError ? "不可用" : "检查中";
      return;
    }
    const info = serviceStateInfo(process.state);
    dot.className = `service-dot state-${info.tone}`;
    label.textContent = info.label;
  });
}

function updateClock() {
  const el = document.getElementById("topbar-date");
  if (el) el.textContent = todayLabel();
}

function updateNotificationsBadge() {
  const badge = document.getElementById("notification-badge");
  if (!badge) return;
  const count = Number(state.unreadNotifications) || 0;
  badge.hidden = count <= 0;
  badge.textContent = count > 99 ? "99+" : String(count);
  const button = badge.closest(".notification-button");
  if (button) {
    button.setAttribute(
      "aria-label",
      count > 0 ? `站内通知，${count} 条未读` : "站内通知",
    );
  }
}

async function pollNotifications() {
  if (!state.user || notificationPollInFlight) return;
  notificationPollInFlight = true;
  try {
    const response = await api("/api/work-orders/notifications?limit=1");
    if (!state.user) return;
    state.unreadNotifications = Number(response.unread_count) || 0;
    updateNotificationsBadge();
  } catch {
    // Notification polling must not disturb the active workspace.
  } finally {
    notificationPollInFlight = false;
  }
}

function buildShell() {
  const user = state.user;
  const navHtml = NAV_ORDER.map((key, index) => {
    const def = ROUTES[key];
    return `<a class="nav-item" href="#/${key}" data-route-link="${key}">
      <span class="nav-icon">${icon(def.icon, { size: 18 })}</span>
      <span class="nav-label">${escapeHtml(def.label)}</span>
      <span class="nav-index">${String(index + 1).padStart(2, "0")}</span>
    </a>`;
  }).join("");
  root.innerHTML = `<div class="app-shell" id="app-shell">
    <div class="sidebar-scrim" data-shell-action="close-nav"></div>
    <aside class="sidebar" aria-label="主导航">
      <div class="brand brand-on-dark sidebar-brand">
        ${brandMark(38)}
        <div class="brand-copy"><strong>衡析</strong><span>LAB MONITOR</span></div>
      </div>
      <div class="nav-group">
        <p class="nav-group-label">工作台 / WORKSPACE</p>
        <nav class="nav">${navHtml}</nav>
      </div>
      <div class="sidebar-spacer"></div>
      <button type="button" class="service-mini" data-shell-action="open-services" aria-label="查看后台服务">
        <span class="service-mini-head"><span>后台服务</span>${icon("chevronRight", { size: 14 })}</span>
        <span class="service-row" data-service-row="model"><span class="service-name"><i class="service-dot state-unknown"></i>模型模块进程</span><strong class="service-state">检查中</strong></span>
        <span class="service-row" data-service-row="acquisition"><span class="service-name"><i class="service-dot state-unknown"></i>数据获取进程</span><strong class="service-state">检查中</strong></span>
      </button>
      <div class="user-card">
        <span class="avatar">${escapeHtml(initialsOf(user.name))}</span>
        <div class="user-copy"><strong title="${escapeHtml(user.name)}">${escapeHtml(user.name)}</strong><span>${escapeHtml(user.role_label)} · ${escapeHtml(user.employee_id)}</span></div>
        <button type="button" class="icon-button user-logout" data-shell-action="logout" aria-label="退出登录" title="退出登录">${icon("logout", { size: 17 })}</button>
      </div>
    </aside>
    <main class="main">
      <header class="topbar">
        <div class="topbar-left">
          <button type="button" class="icon-button menu-toggle" data-shell-action="toggle-nav" aria-label="打开导航">${icon("menu", { size: 20 })}</button>
          <div class="crumb"><span>工作台</span>${icon("chevronRight", { size: 12 })}<strong id="topbar-title">监测总览</strong></div>
        </div>
        <div class="topbar-right">
          <span class="topbar-date" id="topbar-date"></span>
          <button type="button" class="icon-button notification-button" data-shell-action="notifications" aria-label="站内通知" title="站内通知">
            ${icon("bell", { size: 18 })}
            <span class="notification-badge" id="notification-badge" hidden>0</span>
          </button>
          <button type="button" class="btn btn-ghost btn-sm topbar-refresh" data-shell-action="refresh">${icon("refresh", { size: 15 })}刷新</button>
        </div>
      </header>
      <div id="page-root" class="page-root"></div>
    </main>
  </div>`;
  shellEl = root.querySelector(".app-shell");
  pageRoot = root.querySelector("#page-root");
  updateClock();
  updateServiceMini();
  updateNotificationsBadge();
}

function setActiveRoute(route) {
  shellEl?.querySelectorAll("[data-route-link]").forEach((link) => {
    const active = link.dataset.routeLink === route;
    link.classList.toggle("is-active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
  const title = ROUTES[route]?.title || "监测总览";
  const topbarTitle = document.getElementById("topbar-title");
  if (topbarTitle) topbarTitle.textContent = title;
  document.title = `${title} · 衡析`;
}

function closeMobileNav() {
  shellEl?.classList.remove("nav-open");
}

function pageFailure(error) {
  if (!pageRoot) return;
  pageRoot.innerHTML = `<section class="panel">${emptyFallback(error)}</section>`;
}

function emptyFallback(error) {
  return `<div class="empty-state">
    <span class="empty-icon">${icon("alert", { size: 20 })}</span>
    <h3>页面暂时无法显示</h3>
    <p>${escapeHtml(error?.message || "未知错误")}</p>
    <button type="button" class="btn btn-secondary btn-sm" data-page-retry>${icon("refresh", { size: 15 })}重试</button>
  </div>`;
}

function renderRoute() {
  if (!state.user || !pageRoot) return;
  let route = parseRoute();
  if (!ROUTES[route]) {
    route = "overview";
    history.replaceState(null, "", "#/overview");
  }
  closeMobileNav();
  if (typeof state.cleanup === "function") {
    try {
      state.cleanup();
    } catch {
      // ignore page cleanup failures
    }
  }
  state.cleanup = null;
  state.refreshHandler = null;
  state.route = route;
  const epoch = ++routeEpoch;
  setActiveRoute(route);
  window.scrollTo({ top: 0, left: 0 });
  const pageCtx = Object.create(baseCtx);
  pageCtx.isCurrent = () => epoch === routeEpoch && Boolean(state.user);
  pageCtx.setRefresh = (fn) => {
    if (epoch === routeEpoch) state.refreshHandler = fn;
  };
  let result;
  try {
    result = ROUTES[route].mount(pageRoot, pageCtx);
  } catch (error) {
    pageFailure(error);
    return;
  }
  Promise.resolve(result)
    .then((cleanup) => {
      if (typeof cleanup === "function") {
        if (epoch === routeEpoch) state.cleanup = cleanup;
        else cleanup();
      }
    })
    .catch((error) => {
      if (epoch === routeEpoch) pageFailure(error);
    });
}

async function refreshCurrentPage(button) {
  if (button) button.disabled = true;
  try {
    if (typeof state.refreshHandler === "function") await state.refreshHandler();
    else renderRoute();
  } catch (error) {
    toast(error?.message || "刷新失败", "error");
  } finally {
    if (button?.isConnected) button.disabled = false;
  }
}

function openLogoutDialog() {
  if (!state.user || document.querySelector(".modal-overlay")) return;
  const user = state.user;
  const modal = openModal({
    title: "退出登录",
    eyebrow: "END LOCAL SESSION",
    size: "sm",
    body: `<div class="logout-user"><span class="avatar">${escapeHtml(initialsOf(user.name))}</span><div><strong>${escapeHtml(user.name)}</strong><span>${escapeHtml(user.role_label)} · 工号 ${escapeHtml(user.employee_id)}</span></div></div>
      <p class="dialog-text">退出登录前，请选择是否同时关闭后台的模型模块进程与数据获取模块进程。</p>
      <div class="check-list">
        <label class="check-option">
          <input type="checkbox" data-logout-close value="model" checked>
          <span class="check-copy"><strong>同时关闭模型模块进程</strong><small>停止模型查询、转正、再适应与回退；若数据获取进程继续运行，下一次采样会记录模型调用失败。</small></span>
        </label>
        <label class="check-option">
          <input type="checkbox" data-logout-close value="acquisition" checked>
          <span class="check-copy"><strong>同时关闭数据获取模块进程</strong><small>停止定时采样与异常候选注入；模型模块进程可以继续独立运行。</small></span>
        </label>
      </div>
      <p class="dialog-hint">${icon("info", { size: 14 })} 不勾选任何一项时，仅清除本页登录会话；两个后台进程继续运行，下次登录可接着使用已有模型与数据流。</p>
      <div class="modal-error" id="logout-error" role="alert" hidden></div>`,
  });
  const cancelButton = document.createElement("button");
  cancelButton.type = "button";
  cancelButton.className = "btn btn-ghost";
  cancelButton.textContent = "取消";
  const confirmButton = document.createElement("button");
  confirmButton.type = "button";
  confirmButton.className = "btn btn-primary";
  confirmButton.innerHTML = `${icon("logout", { size: 16 })}<span>退出登录</span>`;
  modal.footerEl.append(cancelButton, confirmButton);
  cancelButton.addEventListener("click", () => modal.close());
  confirmButton.addEventListener("click", async () => {
    const errorEl = modal.bodyEl.querySelector("#logout-error");
    errorEl.hidden = true;
    const closeTargets = [...modal.bodyEl.querySelectorAll("[data-logout-close]:checked")].map(
      (checkbox) => checkbox.value,
    );
    loggingOut = true;
    setButtonBusy(confirmButton, true, closeTargets.length ? "正在退出并停止进程…" : "正在退出…");
    cancelButton.disabled = true;
    try {
      const result = await api("/api/auth/logout", {
        method: "POST",
        body: { close: closeTargets },
        csrf: true,
      });
      loggingOut = false;
      modal.close();
      handleLoggedOut(result);
    } catch (error) {
      loggingOut = false;
      setButtonBusy(confirmButton, false);
      cancelButton.disabled = false;
      errorEl.hidden = false;
      errorEl.textContent = error.message || "退出登录失败，请重试";
    }
  });
  setTimeout(() => confirmButton.focus({ preventScroll: true }), 60);
}

function handleLoggedOut(result) {
  const closed = result?.closed || [];
  let message = "已退出登录；后台进程保持运行";
  if (closed.length === 2) message = "已退出登录；模型模块进程与数据获取进程已关闭";
  else if (closed.includes("model")) message = "已退出登录；模型模块进程已关闭";
  else if (closed.includes("acquisition")) message = "已退出登录；数据获取进程已关闭";
  showAuth({ message });
}

function showGatewayStopped() {
  ++routeEpoch;
  stopTimers();
  closeAllModals();
  if (typeof state.cleanup === "function") {
    try {
      state.cleanup();
    } catch {
      // ignore
    }
  }
  state.cleanup = null;
  state.user = null;
  state.permissions = new Set();
  state.csrf = null;
  state.unreadNotifications = 0;
  notificationPollInFlight = false;
  setCsrfToken(null);
  history.replaceState(null, "", location.pathname);
  document.getElementById("toast-root")?.replaceChildren();
  document.body.classList.remove("shell-mode", "nav-open");
  document.title = "服务已停止 · 衡析";
  root.innerHTML = `<main class="stopped-screen">
    <div class="stopped-card">
      ${brandMark(52)}
      <p class="eyebrow">LOCAL SERVICE STOPPED</p>
      <h1>平台服务已停止</h1>
      <p>前端网关、模型模块进程与数据获取进程已关闭。本机身份、模型成果与操作留痕仍保存在磁盘；监测事件历史随数据获取进程停止而清空。</p>
      <div class="stopped-actions">
        <button type="button" class="btn btn-primary" data-action="reload-after-stop">${icon("refresh", { size: 16 })}重新检测服务</button>
      </div>
      <p class="stopped-hint">也可以关闭此页面，再次双击文件夹根目录的 <code>LabMonitor.exe</code> 启动服务。</p>
    </div>
  </main>`;
  root.querySelector('[data-action="reload-after-stop"]')?.addEventListener("click", () => location.reload());
}

function showAuth({ message = null } = {}) {
  ++routeEpoch;
  stopTimers();
  closeAllModals();
  if (typeof state.cleanup === "function") {
    try {
      state.cleanup();
    } catch {
      // ignore
    }
  }
  state.cleanup = null;
  state.refreshHandler = null;
  state.route = null;
  state.user = null;
  state.permissions = new Set();
  state.csrf = null;
  state.services = null;
  state.runtime = null;
  state.gateway = null;
  state.serviceError = null;
  state.unreadNotifications = 0;
  servicePollInFlight = false;
  notificationPollInFlight = false;
  loggingOut = false;
  shellEl = null;
  pageRoot = null;
  setCsrfToken(null);
  history.replaceState(null, "", location.pathname);
  document.body.classList.remove("shell-mode", "nav-open");
  root.innerHTML = "";
  mountAuth(root, { onAuthenticated: handleAuthenticated });
  if (message) toast(message, "info");
}

async function handleAuthenticated(session, meta = {}) {
  applySession(session);
  toast(`欢迎，${state.user.name}`, "success");
  enterApp();
}

function enterApp() {
  document.body.classList.add("shell-mode");
  buildShell();
  bindShell();
  if (!location.hash || !ROUTES[parseRoute()]) history.replaceState(null, "", "#/overview");
  pollServices();
  pollNotifications();
  state.serviceTimer = setInterval(() => {
    if (!document.hidden) pollServices();
  }, 3000);
  state.notificationsTimer = setInterval(() => {
    if (!document.hidden) pollNotifications();
  }, 6000);
  state.clockTimer = setInterval(updateClock, 30000);
  renderRoute();
}

function bindShell() {
  if (!shellEl) return;
  shellEl.addEventListener("click", async (event) => {
    const actionEl = event.target.closest("[data-shell-action]");
    if (actionEl) {
      const action = actionEl.dataset.shellAction;
      if (action === "toggle-nav") shellEl.classList.toggle("nav-open");
      else if (action === "close-nav") closeMobileNav();
      else if (action === "open-services") baseCtx.openServicesModal();
      else if (action === "notifications") baseCtx.openNotificationsModal();
      else if (action === "logout") openLogoutDialog();
      else if (action === "refresh") await refreshCurrentPage(actionEl);
      return;
    }
    const navLink = event.target.closest("[data-route-link]");
    if (navLink) closeMobileNav();
  });
  shellEl.addEventListener("keydown", (event) => {
    if (event.key === "Escape") closeMobileNav();
  });
}

const baseCtx = {
  get user() {
    return state.user;
  },
  get permissions() {
    return state.permissions;
  },
  can,
  getServices: () => state.services,
  refreshServices: pollServices,
  refreshNotifications: pollNotifications,
  openServicesModal: () => openServicesModal(baseCtx, { onGatewayStopped: showGatewayStopped }),
  openNotificationsModal: () =>
    openNotificationsModal(baseCtx, { onChanged: pollNotifications }),
  onGatewayStopped: showGatewayStopped,
  // Per-page methods are attached on the prototype-derived context in renderRoute.
  setRefresh() {},
  isCurrent: () => Boolean(state.user),
};

window.addEventListener("hashchange", () => {
  if (state.user) renderRoute();
});
window.addEventListener("lab:unauthorized", () => {
  if (state.user && !loggingOut) showAuth({ message: "登录已失效，请重新选择本机身份" });
});

async function boot() {
  try {
    const session = await api("/api/auth/session", { redirectOnUnauthorized: false });
    if (session.authenticated) {
      applySession(session);
      enterApp();
    } else {
      showAuth();
    }
  } catch {
    showAuth();
  }
}

document.addEventListener("click", (event) => {
  if (event.target.closest("[data-page-retry]")) renderRoute();
});

boot();
