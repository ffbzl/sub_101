import { api } from "../api.js";
import { icon } from "../icons.js";
import { handleModelFeedbackClick } from "../model_feedback.js";
import {
  actionDialog,
  emptyState,
  openModal,
  setButtonBusy,
  toast,
} from "../ui.js";
import {
  escapeHtml,
  formatDateTime,
  formatNumber,
  formatScore,
  formatShortDateTime,
  initialsOf,
} from "../utils.js";

const FALLBACK_LABELS = {
  grades: { low: "提示", medium: "一般", high: "严重", critical: "紧急" },
  alert_statuses: {
    open: "待处理",
    acknowledged: "已确认",
    converted: "已转工单",
    resolved: "已解决",
    dismissed: "已忽略",
  },
  priorities: { low: "低", medium: "中", high: "高", critical: "紧急" },
  work_order_statuses: {
    open: "待派工",
    assigned: "已派工",
    in_progress: "处理中",
    completed: "待验收",
    closed: "已关闭",
    cancelled: "已取消",
  },
  health_bands: { healthy: "健康", watch: "需关注", degraded: "较差", critical: "危急", unknown: "未知" },
  repair_kinds: { note: "备注", diagnosis: "故障诊断", repair: "维修处理", part_replacement: "备件更换" },
  roles: { system_admin: "系统管理员", lab_admin: "实验室管理员", maintenance: "维修人员" },
};

const TABS = [
  { id: "health", label: "设备健康", icon: "activity" },
  { id: "alerts", label: "告警中心", icon: "alert" },
  { id: "orders", label: "维修工单", icon: "wrench" },
  { id: "team", label: "维修团队", icon: "users" },
  { id: "stats", label: "维修统计", icon: "chart" },
];
const ACTIONABLE_ALERT_STATUSES = ["open", "acknowledged"];
const ACTIVE_ORDER_STATUSES = ["open", "assigned", "in_progress", "completed"];
const ALERT_HISTORY_LABELS = {
  created: "告警创建",
  auto_assigned: "自动分派",
  escalated: "告警升级",
  acknowledged: "确认告警",
  assigned: "手动分派",
  converted: "转为工单",
  resolved: "告警解决",
  dismissed: "忽略告警",
  resolved_by_work_order: "随工单关闭",
  work_order_cancelled: "工单取消回退",
};
const ORDER_HISTORY_LABELS = {
  created: "工单创建",
  assigned: "派工",
  reassigned: "改派",
  claimed: "维修人员自领",
  accepted: "受理工单",
  completed: "完成报工",
  reopened: "退回重办",
  verified_closed: "验收关闭",
  cancelled: "取消工单",
};
const NOTIFY_KIND_LABELS = {
  alert_created: "新告警",
  alert_escalated: "告警升级",
  alert_assigned: "告警分派",
  work_order_created: "新建工单",
  work_order_assigned: "工单派工",
  work_order_completed: "工单待验收",
  work_order_reopened: "工单退回",
  work_order_closed: "工单关闭",
  work_order_cancelled: "工单取消",
};
const STALE_REASON_LABELS = {
  model_version_changed: "模型激活版本已变化，等待新版本预测确认",
  model_training: "模型仍处于训练期",
  model_artifacts_missing: "模型成果缺失，当前不可用",
  model_not_registered: "设备签名尚未在模型模块登记",
};
const PRIORITY_TONES = { low: "neutral", medium: "info", high: "warning", critical: "critical" };
const GRADE_TONES = { low: "info", medium: "warning", high: "danger", critical: "critical" };
const ALERT_STATUS_TONES = {
  open: "warning",
  acknowledged: "info",
  converted: "neutral",
  resolved: "success",
  dismissed: "neutral",
};
const ORDER_STATUS_TONES = {
  open: "warning",
  assigned: "info",
  in_progress: "progress",
  completed: "warning",
  closed: "success",
  cancelled: "neutral",
};
const HEALTH_TONES = { healthy: "success", watch: "warning", degraded: "danger", critical: "critical", unknown: "neutral" };
const MODEL_STATE_TONES = { active: "success", training: "warning", artifacts_missing: "danger", not_registered: "neutral" };
const REPAIR_KIND_TONES = { note: "neutral", diagnosis: "info", repair: "success", part_replacement: "warning" };

function minutesLabel(value) {
  if (value === null || value === undefined || !Number.isFinite(Number(value))) return "—";
  const number = Number(value);
  if (number >= 60) return `${number.toFixed(1)} 分钟（约 ${(number / 60).toFixed(1)} 小时）`;
  return `${number.toFixed(1)} 分钟`;
}

function badgeMarkup(text, tone) {
  return `<span class="badge badge-${tone}">${escapeHtml(text)}</span>`;
}

async function readDialogNote(bodyEl, id) {
  return bodyEl.querySelector(`#${id}`)?.value?.trim() || "";
}

export async function mountWorkOrders(container, ctx) {
  let disposed = false;
  let pollTimer = null;
  const st = {
    meta: null,
    tab: "health",
    alertFilters: { scope: "active", grade: "", signature: "" },
    orderFilters: { scope: "active", priority: "", signature: "" },
    health: null,
    alerts: { items: [], total: 0, error: null, loadedAt: null },
    orders: { items: [], total: 0, error: null, loadedAt: null, devices: [] },
    team: { technicians: [], accounts: [], error: null, loadedAt: null },
    stats: { data: null, policy: null, error: null, loadedAt: null },
    techCache: [],
  };

  container.innerHTML = `
    <section class="page-heading">
      <div>
        <p class="eyebrow">WORK ORDERS &amp; MAINTENANCE</p>
        <h1>工单与维修</h1>
        <p class="page-subtitle">健康度与告警分级由工单与维修模块依据模型原始结果计算；在此确认告警、转为工单、派工受理、登记检修记录与验收闭环。</p>
      </div>
      <div class="page-actions">
        <span class="last-updated" id="wo-updated">正在读取…</span>
        <button type="button" class="btn btn-secondary" data-action="refresh-workorders">${icon("refresh", { size: 16 })}刷新</button>
      </div>
    </section>
    <div class="panel wo-tabs-panel"><div id="wo-tabs" class="wo-tabs" role="tablist" aria-label="工单与维修工作区"></div></div>
    <div id="wo-content"></div>`;
  const tabsEl = container.querySelector("#wo-tabs");
  const content = container.querySelector("#wo-content");
  const updatedEl = container.querySelector("#wo-updated");

  const label = (kind, code) =>
    st.meta?.labels?.[kind]?.[code] ??
    FALLBACK_LABELS[kind]?.[code] ??
    code ??
    "—";
  const can = (permission) => Boolean(st.meta?.permissions?.includes(permission));
  const canModelFeedback = ctx.can("models.fine_tune");
  const badge = badgeMarkup;
  const isMaintenance = () => ctx.user.role === "maintenance";
  const isRegisteredTechnician = () =>
    st.techCache.some((tech) => tech.employee_id === ctx.user.employee_id && tech.active);
  const setUpdated = (date) => {
    updatedEl.textContent = date ? `上次更新 ${formatShortDateTime(date)}` : "正在读取…";
  };
  const params = (obj) => {
    const query = new URLSearchParams();
    Object.entries(obj).forEach(([key, value]) => {
      if (value !== undefined && value !== null && value !== "") query.set(key, String(value));
    });
    const text = query.toString();
    return text ? `?${text}` : "";
  };
  const loadingHtml = (text = "正在读取…") =>
    `<section class="panel"><div class="loading-inline">${icon("refresh", { size: 18, className: "spin-soft" })}<span>${escapeHtml(text)}</span></div></section>`;
  const setLoading = (text) => {
    content.innerHTML = loadingHtml(text);
  };
  const errorPanel = (title, message, retryAction = "refresh-workorders") => `<section class="panel">
      ${emptyState({
        iconName: "alert",
        title,
        text: message,
        actionHtml: `<button type="button" class="btn btn-secondary btn-sm" data-action="${retryAction}">${icon("refresh", { size: 15 })}重试</button>`,
      })}
    </section>`;

  function renderTabs() {
    tabsEl.innerHTML = TABS.map(
      (tab) => `<button type="button" class="wo-tab ${st.tab === tab.id ? "is-active" : ""}" role="tab" aria-selected="${st.tab === tab.id}" data-wo-tab="${tab.id}">
        ${icon(tab.icon, { size: 16 })}<span>${escapeHtml(tab.label)}</span>
      </button>`,
    ).join("");
  }

  async function fetchTechnicians() {
    const response = await api("/api/work-orders/technicians");
    st.techCache = response.technicians || [];
    return st.techCache;
  }

  function activeTechnicians() {
    return st.techCache.filter((tech) => tech.active);
  }

  function technicianOptions(selected = "", { allowEmpty = false, emptyLabel = "暂不派工", activeOnly = true } = {}) {
    const list = activeOnly ? activeTechnicians() : st.techCache;
    const options = list
      .map(
        (tech) =>
          `<option value="${escapeHtml(tech.employee_id)}" ${tech.employee_id === selected ? "selected" : ""}>${escapeHtml(tech.name)}（${escapeHtml(tech.employee_id)}）${tech.on_duty ? "" : " · 非当班"} · 负载 ${escapeHtml(tech.load)}/${escapeHtml(tech.max_open_work_orders)}</option>`,
      )
      .join("");
    return `${allowEmpty ? `<option value="">${escapeHtml(emptyLabel)}</option>` : ""}${options}`;
  }

  // ------------------------------------------------------------------ tabs
  async function loadCurrentTab(showLoading) {
    if (!st.meta) return;
    if (st.tab === "health") await loadHealth(showLoading);
    else if (st.tab === "alerts") await loadAlerts(showLoading);
    else if (st.tab === "orders") await loadOrders(showLoading);
    else if (st.tab === "team") await loadTeam(showLoading);
    else if (st.tab === "stats") await loadStats(showLoading);
  }

  async function refreshAfterChange() {
    if (typeof ctx.refreshNotifications === "function") ctx.refreshNotifications();
    await loadCurrentTab(false);
  }

  // ---------------------------------------------------------------- health
  async function loadHealth(showLoading) {
    if (showLoading) setLoading("正在读取设备健康状态…");
    const results = await Promise.allSettled([
      api("/api/work-orders/state"),
      api("/api/work-orders/statistics"),
      api("/api/work-orders/alerts?active_only=1&limit=5"),
      api("/api/work-orders?active_only=1&limit=5"),
      api("/api/work-orders/policy"),
    ]);
    if (disposed) return;
    const [stateResult, statsResult, alertsResult, ordersResult, policyResult] = results;
    if (stateResult.status !== "fulfilled") {
      st.health = {
        error: stateResult.reason?.message || "无法读取设备健康状态",
        loadedAt: new Date(),
      };
    } else {
      st.health = {
        state: stateResult.value,
        stats: statsResult.status === "fulfilled" ? statsResult.value : null,
        activeAlerts: alertsResult.status === "fulfilled" ? alertsResult.value.alerts || [] : [],
        activeOrders: ordersResult.status === "fulfilled" ? ordersResult.value.work_orders || [] : [],
        policy: policyResult.status === "fulfilled" ? policyResult.value : null,
        error: null,
        loadedAt: new Date(),
      };
    }
    setUpdated(st.health.loadedAt);
    renderHealth();
  }

  function summaryCard(iconName, tone, labelText, value, meta) {
    return `<article class="kpi-card kpi-${tone}">
      <span class="kpi-icon">${icon(iconName, { size: 19 })}</span>
      <div class="kpi-body"><span class="kpi-label">${escapeHtml(labelText)}</span><strong class="kpi-value">${escapeHtml(value)}</strong><span class="kpi-meta">${escapeHtml(meta)}</span></div>
    </article>`;
  }

  function staleReasonText(reasons) {
    if (!Array.isArray(reasons) || !reasons.length) return "暂不可用";
    return reasons.map((reason) => STALE_REASON_LABELS[reason] || reason).join("；");
  }

  function healthCard(device) {
    const model = device.model;
    const health = device.health;
    const band = health.band || "unknown";
    const score = health.available ? Number(health.score) : null;
    const width = score !== null && Number.isFinite(score) ? Math.max(0, Math.min(100, score)) : 0;
    const latest = health.latest_observation;
    const reason = health.available
      ? ""
      : health.stale
        ? staleReasonText(health.stale_reasons)
        : health.last_known_score !== null || latest
          ? staleReasonText(health.stale_reasons)
          : "尚无该设备的预测观测，等待模型激活并接收数据后计算。";
    const activeAlertCount = device.alerts?.active_count ?? 0;
    const activeOrderCount = device.work_orders?.active_count ?? 0;
    return `<article class="panel health-card band-${escapeHtml(band)}">
      <div class="health-card-head">
        <div class="health-title">
          <p class="panel-kicker">DEVICE HEALTH · ${escapeHtml(model.state_label || model.state)}</p>
          <h3>${escapeHtml(device.signature)}</h3>
          <div class="wo-tags">${badge(model.state_label || model.state, MODEL_STATE_TONES[model.state] || "neutral")}${health.available ? badge(label("health_bands", band), HEALTH_TONES[band] || "neutral") : badge("当前健康分不可用", "neutral")}</div>
        </div>
        <div class="health-score-box">
          <div class="health-score">${score === null ? "—" : escapeHtml(score.toFixed(1))}</div>
          <span class="health-unit">/ 100 · ${escapeHtml(label("health_bands", band))}</span>
        </div>
      </div>
      <div class="health-bar"><i style="width:${width.toFixed(1)}%"></i></div>
      ${reason ? `<div class="health-reason">${icon(health.stale ? "clock" : "info", { size: 15 })}<span>${escapeHtml(reason)}${health.last_known_score !== null && health.last_known_score !== undefined ? ` · 旧分 ${escapeHtml(formatScore(health.last_known_score, 1))}（仅供参考）` : ""}</span></div>` : ""}
      <div class="health-meta">
        <span>模型 ${escapeHtml(model.state_label || model.state)}${model.active_version ? ` · v${escapeHtml(model.active_version)}` : ""}</span>
        <span>观测 <b>${escapeHtml(health.observation_count ?? 0)}</b> / ${escapeHtml(health.window_size ?? 0)}</span>
        <span>判异 <b>${escapeHtml(health.anomaly_count ?? 0)}</b></span>
      </div>
      ${latest ? `<div class="health-latest">
        <span>最新预测 ${escapeHtml(formatShortDateTime(latest.occurred_at))}</span>
        <span>${latest.is_anomaly ? "模型判异" : "模型判常"}${latest.is_anomaly ? ` · 告警等级 ${escapeHtml(label("grades", latest.grade))}` : ""}</span>
        <span>分数 <b>${escapeHtml(formatScore(latest.anomaly_score))}</b> / 阈值 ${escapeHtml(formatScore(latest.threshold))}</span>
        <span>v${escapeHtml(latest.model_version)}</span>
      </div>` : ""}
      <div class="health-card-foot">
        <div class="wo-inline-counts"><span>活跃告警 <b class="${activeAlertCount ? "tone-danger" : ""}">${escapeHtml(activeAlertCount)}</b></span><span>活跃工单 <b>${escapeHtml(activeOrderCount)}</b></span></div>
        <button type="button" class="btn btn-sm btn-ghost" data-go-alert-tab="${escapeHtml(device.signature)}">告警 ${icon("arrowRight", { size: 13 })}</button>
        <button type="button" class="btn btn-sm btn-ghost" data-go-order-tab="${escapeHtml(device.signature)}">工单 ${icon("arrowRight", { size: 13 })}</button>
      </div>
    </article>`;
  }

  function renderHealth() {
    const snapshot = st.health;
    if (!snapshot) return;
    if (snapshot.error) {
      content.innerHTML = `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 18 })}</span><div><strong>实时设备健康状态暂不可用</strong><span>${escapeHtml(snapshot.error)}</span><span>告警、工单、维修团队与统计读取不依赖模型宿主，可继续在对应标签查看。</span></div></div>
        <div class="wo-error-actions">
          <button type="button" class="btn btn-secondary btn-sm" data-action="refresh-workorders">${icon("refresh", { size: 15 })}重试</button>
          ${ctx.can("system.manage") ? `<button type="button" class="btn btn-secondary btn-sm" data-action="open-services">${icon("server", { size: 15 })}管理后台服务</button>` : ""}
          <button type="button" class="btn btn-ghost btn-sm" data-wo-tab="alerts">查看告警中心 ${icon("arrowRight", { size: 14 })}</button>
        </div>`;
      return;
    }
    const { state, stats, activeAlerts, activeOrders } = snapshot;
    const summary = state.summary || {};
    const healthCounts = summary.health_counts || {};
    const modelStates = summary.model_states || {};
    const totals = stats?.totals || {};
    const alertPreview = activeAlerts.length
      ? activeAlerts
          .map(
            (alert) => `<button type="button" class="wo-mini-row" data-view-alert="${escapeHtml(alert.id)}">
              <span class="wo-mini-main"><strong>${escapeHtml(alert.device_signature)}</strong><small>${escapeHtml(alert.id)} · ${escapeHtml(label("grades", alert.grade))}告警 · ${escapeHtml(alert.responsible_name || "未分派")} </small></span>
              <span class="wo-mini-side">${badge(label("alert_statuses", alert.status), ALERT_STATUS_TONES[alert.status] || "neutral")}</span>
            </button>`,
          )
          .join("")
      : `<p class="wo-muted-empty">当前没有活跃告警。</p>`;
    const orderPreview = activeOrders.length
      ? activeOrders
          .map(
            (order) => `<button type="button" class="wo-mini-row" data-view-order="${escapeHtml(order.id)}">
              <span class="wo-mini-main"><strong>${escapeHtml(order.title)}</strong><small>${escapeHtml(order.id)} · ${escapeHtml(order.device_signature)} · ${escapeHtml(label("priorities", order.priority))}优先级</small></span>
              <span class="wo-mini-side">${badge(label("work_order_statuses", order.status), ORDER_STATUS_TONES[order.status] || "neutral")}</span>
            </button>`,
          )
          .join("")
      : `<p class="wo-muted-empty">当前没有活跃工单。</p>`;
    const devices = state.devices || [];
    content.innerHTML = `
      <div class="kpi-grid">
        ${summaryCard("activity", "teal", "监测设备", String(summary.device_count ?? devices.length), `健康 ${healthCounts.healthy ?? 0} · 需关注 ${healthCounts.watch ?? 0} · 较差 ${healthCounts.degraded ?? 0} · 危急 ${healthCounts.critical ?? 0}`)}
        ${summaryCard("alert", "coral", "活跃告警", String(summary.active_alert_count ?? 0), `累计告警 ${totals.alerts ?? "—"} · 已解决/忽略 ${(totals.alerts ?? 0) - (totals.active_alerts ?? 0)}`)}
        ${summaryCard("wrench", "amber", "活跃工单", String(summary.active_work_order_count ?? 0), `累计工单 ${totals.work_orders ?? "—"} · 已关闭 ${totals.closed_work_orders ?? "—"}`)}
        ${summaryCard("users", "blue", "维修团队", `${totals.active_technicians ?? "—"} / ${totals.technicians ?? "—"}`, "启用 / 已登记 · 在“维修团队”维护名册")}
      </div>
      <div class="wo-health-layout">
        <div>
          <div class="wo-section-head">
            <div><p class="panel-kicker">CURRENT DEVICE STATE</p><h2 class="panel-title">设备健康与状态</h2></div>
            <button type="button" class="btn btn-sm btn-ghost" data-action="view-policy">${icon("info", { size: 15 })}查看计算口径</button>
          </div>
          ${devices.length ? `<div class="health-grid">${devices.map(healthCard).join("")}</div>` : `<section class="panel">${emptyState({ iconName: "activity", title: "还没有可展示的设备", text: "模型模块登记模型或数据获取产生预测观测后，工单与维修模块会在这里汇总健康度。", actionHtml: `<a class="btn btn-secondary btn-sm" href="#/acquisition">${icon("plug", { size: 15 })}前往数据接入</a>` })}</section>`}
        </div>
        <aside class="wo-health-side">
          <section class="panel">
            <header class="panel-head"><div><p class="panel-kicker">ACTIVE ALERTS</p><h2 class="panel-title">当前活跃告警</h2></div><button type="button" class="panel-link wo-plain-link" data-wo-tab="alerts">全部 ${icon("arrowRight", { size: 13 })}</button></header>
            <div class="wo-mini-list">${alertPreview}</div>
          </section>
          <section class="panel">
            <header class="panel-head"><div><p class="panel-kicker">ACTIVE WORK ORDERS</p><h2 class="panel-title">活跃工单</h2></div><button type="button" class="panel-link wo-plain-link" data-wo-tab="orders">全部 ${icon("arrowRight", { size: 13 })}</button></header>
            <div class="wo-mini-list">${orderPreview}</div>
          </section>
          <section class="panel wo-policy-mini">
            <header class="panel-head"><div><p class="panel-kicker">MODEL STATE MIX</p><h2 class="panel-title">模型状态构成</h2></div></header>
            <div class="wo-kv-row"><span>运行中</span><strong>${escapeHtml(modelStates.active ?? 0)}</strong></div>
            <div class="wo-kv-row"><span>训练中</span><strong>${escapeHtml(modelStates.training ?? 0)}</strong></div>
            <div class="wo-kv-row"><span>成果缺失</span><strong>${escapeHtml(modelStates.artifacts_missing ?? 0)}</strong></div>
            <div class="wo-kv-row"><span>未登记模型</span><strong>${escapeHtml(modelStates.not_registered ?? 0)}</strong></div>
          </section>
        </aside>
      </div>`;
  }

  // ---------------------------------------------------------------- alerts
  function alertQuery() {
    const f = st.alertFilters;
    return params({
      limit: 200,
      active_only: f.scope === "active" ? 1 : undefined,
      status: f.scope !== "active" && f.scope !== "any" ? f.scope : undefined,
      grade: f.grade,
      signature: f.signature.trim() || undefined,
    });
  }

  async function loadAlerts(showLoading) {
    if (showLoading) setLoading("正在读取告警…");
    try {
      const response = await api(`/api/work-orders/alerts${alertQuery()}`);
      if (disposed) return;
      st.alerts.items = response.alerts || [];
      st.alerts.total = response.total || 0;
      st.alerts.error = null;
    } catch (error) {
      if (disposed) return;
      st.alerts.error = error.message || "无法读取告警列表";
    }
    st.alerts.loadedAt = new Date();
    setUpdated(st.alerts.loadedAt);
    renderAlerts();
  }

  function alertFilterBar() {
    const f = st.alertFilters;
    const scopeOptions = [
      ["active", "全部活跃告警"],
      ["any", "全部状态"],
      ...(st.meta?.orders?.alert_statuses || []).map((code) => [code, label("alert_statuses", code)]),
    ];
    const gradeOptions = [["", "全部等级"], ...(st.meta?.orders?.grades || []).map((code) => [code, label("grades", code)])];
    return `<section class="panel filter-bar wo-filter-bar" aria-label="告警筛选">
      <div class="filter-field"><label class="field-label" for="wo-alert-scope">告警范围</label><select id="wo-alert-scope" class="field-input field-input-sm" data-wo-filter="alert" data-wo-filter-key="scope">${scopeOptions.map(([value, text]) => `<option value="${escapeHtml(value)}" ${f.scope === value ? "selected" : ""}>${escapeHtml(text)}</option>`).join("")}</select></div>
      <div class="filter-field"><label class="field-label" for="wo-alert-grade">告警等级</label><select id="wo-alert-grade" class="field-input field-input-sm" data-wo-filter="alert" data-wo-filter-key="grade">${gradeOptions.map(([value, text]) => `<option value="${escapeHtml(value)}" ${f.grade === value ? "selected" : ""}>${escapeHtml(text)}</option>`).join("")}</select></div>
      <div class="filter-field"><label class="field-label" for="wo-alert-signature">设备签名</label><input id="wo-alert-signature" class="field-input field-input-sm" type="search" placeholder="精确匹配设备签名" value="${escapeHtml(f.signature)}" data-wo-filter="alert" data-wo-filter-key="signature" data-wo-filter-input></div>
      <div class="filter-actions"><button type="button" class="btn btn-secondary btn-sm" data-action="apply-wo-filter">${icon("search", { size: 15 })}筛选</button><button type="button" class="btn btn-ghost btn-sm" data-action="reset-wo-filter">重置</button></div>
    </section>`;
  }

  function alertActionsFor(alert) {
    const actions = [];
    if (!ACTIONABLE_ALERT_STATUSES.includes(alert.status)) return actions;
    if (can("alerts.acknowledge") && alert.status === "open") actions.push({ action: "ack", label: "确认", icon: "check" });
    if (can("alerts.assign")) actions.push({ action: "assign", label: "分派", icon: "users" });
    if (can("alerts.resolve")) actions.push({ action: "resolve", label: "标记解决", icon: "checkCircle" });
    if (can("alerts.dismiss")) actions.push({ action: "dismiss", label: "忽略", icon: "x" });
    if (can("work_orders.create")) actions.push({ action: "convert", label: "转为工单", icon: "wrench", tone: "primary" });
    return actions;
  }

  function alertActionButtonsHtml(alert, { showView = true } = {}) {
    const view = showView
      ? `<button type="button" class="btn btn-sm btn-secondary" data-action="view-alert" data-alert-id="${escapeHtml(alert.id)}">${icon("eye", { size: 14 })}查看详情</button>`
      : "";
    const actions = alertActionsFor(alert)
      .map(
        (item) =>
          `<button type="button" class="btn btn-sm ${item.tone === "primary" ? "btn-primary" : item.action === "dismiss" ? "btn-ghost-danger" : "btn-secondary"}" data-alert-action="${item.action}" data-alert-id="${escapeHtml(alert.id)}">${icon(item.icon, { size: 14 })}${escapeHtml(item.label)}</button>`,
      )
      .join("");
    const orderButton = alert.work_order_id
      ? `<button type="button" class="btn btn-sm btn-ghost" data-open-order="${escapeHtml(alert.work_order_id)}">${icon("wrench", { size: 14 })}查看工单 ${escapeHtml(alert.work_order_id)}</button>`
      : "";
    return `${view}${alertModelFeedbackButtonHtml(alert)}${actions}${orderButton}`;
  }

  function alertModelFeedbackButtonHtml(alert) {
    if (!canModelFeedback) return "";
    const reference = alert.model_feedback;
    if (reference?.available && typeof reference.sample_id === "string" && reference.sample_id) {
      const score =
        reference.anomaly_score !== null && reference.anomaly_score !== undefined
          ? reference.anomaly_score
          : alert.latest_score;
      return `<button type="button" class="btn btn-sm btn-secondary model-feedback-button alert-model-feedback-button" data-alert-model-feedback="${escapeHtml(alert.id)}" data-model-feedback="false_positive" data-signature="${escapeHtml(reference.signature || alert.device_signature)}" data-sample-id="${escapeHtml(reference.sample_id)}" data-score="${escapeHtml(score)}" data-is-anomaly="true" title="将触发本告警的模型样本报告为正常值误报；只调整阈值并生成新模型版本，不改变告警状态">${icon("alert", { size: 14 })}报告误判</button>`;
    }
    return `<button type="button" class="btn btn-sm btn-ghost model-feedback-button alert-model-feedback-button" data-alert-model-feedback="${escapeHtml(alert.id)}" disabled title="该告警的模型样本引用已不可用（预测已过期或模型存储已重置）；新的判异观测到达后可再次快捷反馈">${icon("alert", { size: 14 })}暂无可反馈样本</button>`;
  }

  function alertCardHtml(alert) {
    const source = alert.source || {};
    return `<article class="wo-card alert-card grade-${escapeHtml(alert.grade)}">
      <div class="wo-card-head">
        <div class="wo-card-id"><span class="wo-id">${escapeHtml(alert.id)}</span>${badge(`${label("grades", alert.grade)}告警`, GRADE_TONES[alert.grade] || "warning")}${badge(label("alert_statuses", alert.status), ALERT_STATUS_TONES[alert.status] || "neutral")}</div>
        <span class="wo-card-time">${escapeHtml(formatShortDateTime(alert.last_seen_at || alert.created_at))}</span>
      </div>
      <h3 class="wo-card-title">${escapeHtml(alert.device_signature)}</h3>
      <div class="wo-card-facts">
        <span><small>出现次数</small><strong>${escapeHtml(alert.occurrences)}</strong></span>
        <span><small>最近异常分数</small><strong>${escapeHtml(formatScore(alert.latest_score))}</strong></span>
        <span><small>当时阈值</small><strong>${escapeHtml(formatScore(alert.threshold))}</strong></span>
        <span><small>模型版本</small><strong>v${escapeHtml(alert.model_version)}</strong></span>
      </div>
      <div class="wo-card-sub">责任人：${escapeHtml(alert.responsible_name ? `${alert.responsible_name}（${alert.responsible_employee_id}）` : "未分派")}${alert.work_order_id ? ` · 关联工单 ${escapeHtml(alert.work_order_id)}` : ""}${source.provenance ? ` · 来源 ${escapeHtml(source.provenance)}` : ""}</div>
      <div class="wo-card-actions">${alertActionButtonsHtml(alert)}</div>
    </article>`;
  }

  function renderAlerts() {
    const items = st.alerts.items || [];
    const error = st.alerts.error
      ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>告警列表刷新失败</strong><span>${escapeHtml(st.alerts.error)}</span></div></div>`
      : "";
    const body = items.length
      ? `<div class="wo-card-list">${items.map(alertCardHtml).join("")}</div>`
      : st.alerts.error
        ? ""
        : `<section class="panel">${emptyState({
            iconName: "alert",
            title: "当前筛选下没有告警",
            text: "告警由工单与维修模块根据模型原始判异自动生成；新异常或调整筛选后再查看。",
            actionHtml: `<a class="btn btn-secondary btn-sm" href="#/acquisition">${icon("plug", { size: 15 })}前往数据接入</a>`,
          })}</section>`;
    content.innerHTML = `${alertFilterBar()}${error}
      <div class="wo-list-head"><span>共 <strong>${escapeHtml(st.alerts.total)}</strong> 条匹配告警${st.alerts.total > items.length ? `，显示最新 ${items.length} 条` : ""}</span><span class="last-updated">${escapeHtml(formatShortDateTime(st.alerts.loadedAt))}</span></div>
      ${body}`;
  }

  function alertDetailHtml(alert) {
    const source = alert.source || {};
    const history = Array.isArray(alert.history) ? alert.history : [];
    const resolution = alert.resolution;
    const resolutionText = resolution
      ? resolution.kind === "dismissed"
        ? `忽略原因：${resolution.note || "—"}`
        : resolution.kind === "work_order_closed"
          ? `随工单 ${resolution.work_order_id || "—"} 验收关闭${resolution.note ? `：${resolution.note}` : ""}`
          : `人工解决${resolution.note ? `：${resolution.note}` : ""}`
      : "";
    return `<div class="wo-detail-head">
        <div><p class="panel-kicker">ALERT · ${escapeHtml(alert.id)}</p><h3>${escapeHtml(alert.device_signature)}</h3><div class="wo-tags">${badge(`${label("grades", alert.grade)}告警`, GRADE_TONES[alert.grade] || "warning")}${badge(label("alert_statuses", alert.status), ALERT_STATUS_TONES[alert.status] || "neutral")}${badge(`累计 ${alert.occurrences} 次`, "neutral")}</div></div>
      </div>
      <div class="kv-grid">
        <div><span>首次出现</span><strong>${escapeHtml(formatDateTime(alert.first_seen_at))}</strong></div>
        <div><span>最近出现</span><strong>${escapeHtml(formatDateTime(alert.last_seen_at))}</strong></div>
        <div><span>最高等级</span><strong>${escapeHtml(label("grades", alert.max_grade))}</strong></div>
        <div><span>责任人</span><strong>${escapeHtml(alert.responsible_name ? `${alert.responsible_name}（${alert.responsible_employee_id}）` : "未分派")}</strong></div>
        <div><span>最新异常分数</span><strong>${escapeHtml(formatScore(alert.latest_score))}</strong></div>
        <div><span>最大异常分数</span><strong>${escapeHtml(formatScore(alert.max_score))}</strong></div>
        <div><span>当时阈值 / 污染率</span><strong>${escapeHtml(formatScore(alert.threshold))} / ${escapeHtml(formatScore(alert.contamination, 3))}</strong></div>
        <div><span>模型版本 / 成果</span><strong>v${escapeHtml(alert.model_version)} · ${escapeHtml(alert.artifact_id)}</strong></div>
        <div><span>关联工单</span><strong>${escapeHtml(alert.work_order_id || "—")}</strong></div>
        <div><span>告警来源</span><strong>${escapeHtml([source.stream_id, source.input_kind, source.provenance].filter(Boolean).join(" · ") || "—")}</strong></div>
      </div>
      ${resolutionText ? `<div class="callout callout-info"><span class="callout-icon">${icon("info", { size: 16 })}</span><div><span>${escapeHtml(resolutionText)}</span></div></div>` : ""}
      <div class="wo-detail-section"><h4>告警历史</h4>
        ${history.length ? `<div class="timeline">${history.map((item) => `<div class="timeline-item"><span class="timeline-dot"></span><div class="timeline-copy"><div class="timeline-head"><strong>${escapeHtml(ALERT_HISTORY_LABELS[item.action] || item.action)}</strong><span>${escapeHtml(formatDateTime(item.at))}</span></div><p>${escapeHtml(item.by ? item.by.name : "系统自动")}${item.note ? ` · ${escapeHtml(item.note)}` : ""}</p></div></div>`).join("")}</div>` : `<p class="wo-muted-empty">没有历史记录。</p>`}
      </div>`;
  }

  async function runAlertAction(action, alert, modal = null) {
    let result = null;
    const aid = encodeURIComponent(alert.id);
    if (action === "ack") {
      result = await actionDialog({
        title: "确认告警",
        eyebrow: `ALERT ${alert.id}`,
        body: `<div class="dialog-summary"><span class="summary-label">设备</span><strong>${escapeHtml(alert.device_signature)}</strong><span class="summary-meta">${escapeHtml(label("grades", alert.grade))}告警 · 累计 ${escapeHtml(alert.occurrences)} 次</span></div><div class="form-field"><label class="field-label" for="wo-dialog-note">确认备注 <span class="field-optional">选填</span></label><textarea class="field-input wo-textarea" id="wo-dialog-note" rows="3" maxlength="2000" placeholder="例如：已联系值班人员，准备到场确认"></textarea></div>`,
        confirmLabel: "确认告警",
        onConfirm: async (bodyEl) => {
          const note = await readDialogNote(bodyEl, "wo-dialog-note");
          return api(`/api/work-orders/alerts/${aid}/ack`, { method: "POST", body: { note: note || null }, csrf: true });
        },
      });
      if (result) toast(`告警 ${alert.id} 已确认`, "success");
    } else if (action === "resolve") {
      result = await actionDialog({
        title: "标记告警已解决",
        eyebrow: `ALERT ${alert.id}`,
        body: `<p class="dialog-text">直接解决仅适用于待处理/已确认告警。若告警已转为工单，请验收关闭该工单来完成闭环。</p><div class="form-field"><label class="field-label" for="wo-dialog-note">解决说明 <span class="field-optional">选填</span></label><textarea class="field-input wo-textarea" id="wo-dialog-note" rows="3" maxlength="2000" placeholder="记录排查结果或恢复情况"></textarea></div>`,
        confirmLabel: "标记解决",
        onConfirm: async (bodyEl) => {
          const note = await readDialogNote(bodyEl, "wo-dialog-note");
          return api(`/api/work-orders/alerts/${aid}/resolve`, { method: "POST", body: { note: note || null }, csrf: true });
        },
      });
      if (result) toast(`告警 ${alert.id} 已标记解决`, "success");
    } else if (action === "dismiss") {
      result = await actionDialog({
        title: "忽略告警",
        eyebrow: `ALERT ${alert.id}`,
        body: `<p class="dialog-text">忽略后该告警不再计入活跃告警；若后续再次出现模型判异，会新建告警。请填写判断依据。</p><div class="form-field"><label class="field-label" for="wo-dialog-note">忽略原因（必填）</label><textarea class="field-input wo-textarea" id="wo-dialog-note" rows="3" maxlength="2000" placeholder="例如：现场核实为传感器瞬时干扰，已恢复正常"></textarea></div>`,
        confirmLabel: "忽略告警",
        tone: "danger",
        onConfirm: async (bodyEl) => {
          const reason = await readDialogNote(bodyEl, "wo-dialog-note");
          if (!reason) throw new Error("请填写忽略原因");
          return api(`/api/work-orders/alerts/${aid}/dismiss`, { method: "POST", body: { reason }, csrf: true });
        },
      });
      if (result) toast(`告警 ${alert.id} 已忽略`, "info");
    } else if (action === "assign") {
      const techs = await fetchTechnicians();
      if (!activeTechnicians().length) {
        toast("暂无可分派的启用维修人员，请先在“维修团队”登记", "info");
        return;
      }
      result = await actionDialog({
        title: "分派告警责任人",
        eyebrow: `ALERT ${alert.id}`,
        body: `<div class="dialog-summary"><span class="summary-label">设备</span><strong>${escapeHtml(alert.device_signature)}</strong><span class="summary-meta">${escapeHtml(label("grades", alert.grade))}告警 · ${escapeHtml(alert.id)}</span></div><div class="form-field"><label class="field-label" for="wo-dialog-tech">维修人员</label><select id="wo-dialog-tech" class="field-input">${technicianOptions(alert.responsible_employee_id || "")}</select><span class="field-hint">允许指派启用但非当班的维修人员；改派会通知新责任人。</span></div>`,
        confirmLabel: "确认分派",
        onConfirm: async (bodyEl) => {
          const employeeId = bodyEl.querySelector("#wo-dialog-tech")?.value;
          if (!employeeId) throw new Error("请选择维修人员");
          return api(`/api/work-orders/alerts/${aid}/assign`, { method: "POST", body: { employee_id: employeeId }, csrf: true });
        },
      });
      if (result) toast(`告警 ${alert.id} 已分派`, "success");
    } else if (action === "convert") {
      await fetchTechnicians();
      const priorityOptions = (st.meta.orders.priorities || []).map(
        (code) => `<option value="${escapeHtml(code)}" ${code === alert.grade ? "selected" : ""}>${escapeHtml(label("priorities", code))}</option>`,
      ).join("");
      result = await actionDialog({
        title: "告警转为维修工单",
        eyebrow: `ALERT ${alert.id} → WORK ORDER`,
        body: `<div class="dialog-summary"><span class="summary-label">来源告警</span><strong>${escapeHtml(alert.id)} · ${escapeHtml(alert.device_signature)}</strong><span class="summary-meta">${escapeHtml(label("grades", alert.grade))}告警 · 累计 ${escapeHtml(alert.occurrences)} 次 · 最新分数 ${escapeHtml(formatScore(alert.latest_score))}</span></div>
          <div class="wo-form-grid">
            <div class="form-field"><label class="field-label" for="wo-convert-priority">工单优先级</label><select id="wo-convert-priority" class="field-input">${priorityOptions}</select></div>
            <div class="form-field"><label class="field-label" for="wo-convert-assignee">责任人 <span class="field-optional">沿用告警责任人 / 暂不派工</span></label><select id="wo-convert-assignee" class="field-input">${technicianOptions("", { allowEmpty: true, emptyLabel: "沿用告警责任人或暂不派工" })}</select></div>
          </div>
          <div class="form-field"><label class="field-label" for="wo-convert-title">工单标题 <span class="field-optional">选填</span></label><input id="wo-convert-title" class="field-input" type="text" maxlength="120" placeholder="留空则由模块生成默认标题"></div>
          <div class="form-field"><label class="field-label" for="wo-convert-description">故障描述 <span class="field-optional">选填</span></label><textarea id="wo-convert-description" class="field-input wo-textarea" rows="3" maxlength="4000" placeholder="留空则由模块附带告警上下文生成说明"></textarea></div>
          <p class="dialog-hint">${icon("info", { size: 14 })} 告警转工单是幂等的：重复操作会返回同一张活跃工单。截止时间默认按优先级 SLA 计算。</p>`,
        confirmLabel: "创建维修工单",
        onConfirm: async (bodyEl) => {
          const body = {
            priority: bodyEl.querySelector("#wo-convert-priority")?.value,
            assignee_employee_id: bodyEl.querySelector("#wo-convert-assignee")?.value || null,
            title: bodyEl.querySelector("#wo-convert-title")?.value.trim() || null,
            description: bodyEl.querySelector("#wo-convert-description")?.value.trim() || null,
          };
          return api(`/api/work-orders/alerts/${aid}/convert`, { method: "POST", body, csrf: true });
        },
      });
      if (result) toast(`已由告警 ${alert.id} 创建工单 ${result.id}`, "success");
    }
    if (result === null) return;
    if (modal) modal.close();
    await refreshAfterChange();
  }

  async function openAlertDetail(alertId) {
    try {
      const alert = await api(`/api/work-orders/alerts/${encodeURIComponent(alertId)}`);
      const modal = openModal({
        title: `告警 ${alert.id}`,
        eyebrow: "ALERT DETAIL",
        size: "lg",
        body: alertDetailHtml(alert),
      });
      const footer = modal.footerEl;
      footer.innerHTML = `${alertActionButtonsHtml(alert, { showView: false })}<button type="button" class="btn btn-ghost" data-wo-detail-close>关闭</button>`;
      footer.addEventListener("click", async (event) => {
        if (
          await handleModelFeedbackClick(event, ctx, {
            onChanged: async () => {
              modal.close();
              await refreshAfterChange();
            },
          })
        ) {
          return;
        }
        const closeButton = event.target.closest("[data-wo-detail-close]");
        if (closeButton) {
          modal.close();
          return;
        }
        const orderButton = event.target.closest("[data-open-order]");
        if (orderButton) {
          modal.close();
          await openWorkOrderDetail(orderButton.dataset.openOrder);
          return;
        }
        const actionButton = event.target.closest("[data-alert-action]");
        if (actionButton) await runAlertAction(actionButton.dataset.alertAction, alert, modal);
      });
    } catch (error) {
      toast(error.message || "无法读取告警详情", "error");
    }
  }

  // ---------------------------------------------------------------- orders
  function orderQuery() {
    const f = st.orderFilters;
    return params({
      limit: 200,
      active_only: f.scope === "active" ? 1 : undefined,
      status: f.scope !== "active" && f.scope !== "any" ? f.scope : undefined,
      priority: f.priority,
      signature: f.signature.trim() || undefined,
    });
  }

  async function loadOrders(showLoading) {
    if (showLoading) setLoading("正在读取维修工单…");
    const [ordersResult, techResult, stateResult] = await Promise.allSettled([
      api(`/api/work-orders${orderQuery()}`),
      fetchTechnicians(),
      api("/api/work-orders/state"),
    ]);
    if (disposed) return;
    if (ordersResult.status === "fulfilled") {
      st.orders.items = ordersResult.value.work_orders || [];
      st.orders.total = ordersResult.value.total || 0;
      st.orders.error = null;
    } else {
      st.orders.error = ordersResult.reason?.message || "无法读取维修工单";
    }
    st.orders.devices = stateResult.status === "fulfilled" ? stateResult.value.devices || [] : [];
    st.orders.loadedAt = new Date();
    setUpdated(st.orders.loadedAt);
    renderOrders();
  }

  function orderFilterBar() {
    const f = st.orderFilters;
    const scopeOptions = [
      ["active", "全部活跃工单"],
      ["any", "全部状态"],
      ...(st.meta?.orders?.work_order_statuses || []).map((code) => [code, label("work_order_statuses", code)]),
    ];
    const priorityOptions = [["", "全部优先级"], ...(st.meta?.orders?.priorities || []).map((code) => [code, label("priorities", code)])];
    return `<section class="panel filter-bar wo-filter-bar" aria-label="工单筛选">
      <div class="filter-field"><label class="field-label" for="wo-order-scope">工单范围</label><select id="wo-order-scope" class="field-input field-input-sm" data-wo-filter="order" data-wo-filter-key="scope">${scopeOptions.map(([value, text]) => `<option value="${escapeHtml(value)}" ${f.scope === value ? "selected" : ""}>${escapeHtml(text)}</option>`).join("")}</select></div>
      <div class="filter-field"><label class="field-label" for="wo-order-priority">优先级</label><select id="wo-order-priority" class="field-input field-input-sm" data-wo-filter="order" data-wo-filter-key="priority">${priorityOptions.map(([value, text]) => `<option value="${escapeHtml(value)}" ${f.priority === value ? "selected" : ""}>${escapeHtml(text)}</option>`).join("")}</select></div>
      <div class="filter-field"><label class="field-label" for="wo-order-signature">设备签名</label><input id="wo-order-signature" class="field-input field-input-sm" type="search" placeholder="精确匹配设备签名" value="${escapeHtml(f.signature)}" data-wo-filter="order" data-wo-filter-key="signature" data-wo-filter-input></div>
      <div class="filter-actions"><button type="button" class="btn btn-secondary btn-sm" data-action="apply-wo-filter">${icon("search", { size: 15 })}筛选</button><button type="button" class="btn btn-ghost btn-sm" data-action="reset-wo-filter">重置</button>${can("work_orders.create") ? `<button type="button" class="btn btn-primary btn-sm" data-action="create-work-order">${icon("plus", { size: 15 })}手工建单</button>` : ""}</div>
    </section>`;
  }

  function orderCardHtml(order) {
    return `<article class="wo-card wo-order-card status-${escapeHtml(order.status)}">
      <div class="wo-card-head">
        <div class="wo-card-id"><span class="wo-id">${escapeHtml(order.id)}</span>${badge(`${label("priorities", order.priority)}优先级`, PRIORITY_TONES[order.priority] || "neutral")}${badge(label("work_order_statuses", order.status), ORDER_STATUS_TONES[order.status] || "neutral")}${order.overdue ? badge("已逾期", "danger") : ""}</div>
        <span class="wo-card-time">${escapeHtml(formatShortDateTime(order.created_at))}</span>
      </div>
      <h3 class="wo-card-title">${escapeHtml(order.title)}</h3>
      <p class="wo-card-device">${escapeHtml(order.device_signature)} <span>· ${order.source === "alert" ? `来源告警 ${escapeHtml(order.source_alert_id || "")}` : "手工建单"}</span></p>
      <div class="wo-card-facts">
        <span><small>责任人</small><strong>${escapeHtml(order.assignee_name || "未派工")}</strong></span>
        <span><small>截止时间</small><strong>${escapeHtml(formatShortDateTime(order.due_at))}</strong></span>
        <span><small>维修记录</small><strong>${escapeHtml(order.record_count)}</strong></span>
        <span><small>退回重办</small><strong>${escapeHtml(order.reopen_count)}</strong></span>
      </div>
      <div class="wo-card-actions"><button type="button" class="btn btn-sm btn-secondary" data-view-order="${escapeHtml(order.id)}">${icon("eye", { size: 14 })}查看与处理</button></div>
    </article>`;
  }

  function renderOrders() {
    const items = st.orders.items || [];
    const unregistered = isMaintenance() && st.techCache.length >= 0 && !isRegisteredTechnician();
    const maintenanceNote = unregistered
      ? `<div class="callout callout-info"><span class="callout-icon">${icon("info", { size: 17 })}</span><div><strong>您的工号尚未登记为启用的维修人员</strong><span>仍可查看工单与告警；联系系统管理员/实验室管理员在“维修团队”登记您的工号后，才能自领、受理、填写维修记录与完成报工。</span></div></div>`
      : "";
    const error = st.orders.error
      ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>工单列表刷新失败</strong><span>${escapeHtml(st.orders.error)}</span></div></div>`
      : "";
    const body = items.length
      ? `<div class="wo-card-list">${items.map(orderCardHtml).join("")}</div>`
      : st.orders.error
        ? ""
        : `<section class="panel">${emptyState({
            iconName: "wrench",
            title: "当前筛选下没有维修工单",
            text: can("work_orders.create") ? "可由活跃告警一键转单，或手工创建维修工单。" : "有告警转单或管理员建单后，会出现在这里。",
            actionHtml: can("work_orders.create") ? `<button type="button" class="btn btn-primary btn-sm" data-action="create-work-order">${icon("plus", { size: 15 })}手工建单</button>` : "",
          })}</section>`;
    content.innerHTML = `${orderFilterBar()}${maintenanceNote}${error}
      <div class="wo-list-head"><span>共 <strong>${escapeHtml(st.orders.total)}</strong> 条匹配工单${st.orders.total > items.length ? `，显示最新 ${items.length} 条` : ""}</span><span class="last-updated">${escapeHtml(formatShortDateTime(st.orders.loadedAt))}</span></div>
      ${body}`;
  }

  function orderActionsFor(order) {
    const actions = [];
    const status = order.status;
    const maintenance = isMaintenance();
    const registered = isRegisteredTechnician();
    const mine = order.assignee_employee_id === ctx.user.employee_id;
    if (maintenance) {
      if (registered && status === "open" && !order.assignee_employee_id && can("work_orders.claim")) actions.push({ action: "claim", label: "自领工单", icon: "hand", tone: "primary" });
      if (registered && status === "assigned" && mine && can("work_orders.accept")) actions.push({ action: "accept", label: "受理工单", icon: "play", tone: "primary" });
      if (registered && status === "in_progress" && mine && can("work_orders.complete")) actions.push({ action: "complete", label: "完成报工", icon: "checkCircle", tone: "primary" });
      if (registered && status === "in_progress" && mine && can("work_orders.record")) actions.push({ action: "record", label: "添加检修记录", icon: "fileText" });
    } else {
      if (can("work_orders.assign") && ["open", "assigned", "in_progress"].includes(status)) actions.push({ action: "assign", label: order.assignee_employee_id ? "改派" : "派工", icon: "users", tone: "primary" });
      if (can("work_orders.record") && !["closed", "cancelled"].includes(status)) actions.push({ action: "record", label: "添加检修记录", icon: "fileText" });
      if (can("work_orders.verify") && status === "completed") actions.push({ action: "verify", label: "验收关闭", icon: "checkCircle", tone: "primary" });
      if (can("work_orders.reopen") && status === "completed") actions.push({ action: "reopen", label: "退回重办", icon: "rotate" });
      if (can("work_orders.cancel") && !["closed", "cancelled"].includes(status)) actions.push({ action: "cancel", label: "取消工单", icon: "x", tone: "danger" });
    }
    return actions;
  }

  function orderDetailHtml(order) {
    const records = Array.isArray(order.repair_records) ? order.repair_records : [];
    const history = Array.isArray(order.history) ? order.history : [];
    const context = order.alert_context;
    const unregisteredNote = isMaintenance() && !isRegisteredTechnician()
      ? `<div class="callout callout-info"><span class="callout-icon">${icon("info", { size: 17 })}</span><div><strong>尚未登记为启用维修人员</strong><span>管理员在“维修团队”登记您的工号后，才能自领、受理、填写记录或完成报工。</span></div></div>`
      : "";
    return `<div class="wo-detail-head">
        <div><p class="panel-kicker">${escapeHtml(order.id)} · ${order.source === "alert" ? `来源告警 ${escapeHtml(order.source_alert_id || "—")}` : "手工建单"}</p><h3>${escapeHtml(order.title)}</h3><div class="wo-tags">${badge(`${label("priorities", order.priority)}优先级`, PRIORITY_TONES[order.priority] || "neutral")}${badge(label("work_order_statuses", order.status), ORDER_STATUS_TONES[order.status] || "neutral")}${ACTIVE_ORDER_STATUSES.includes(order.status) ? badge("活跃", "info") : badge("已终态", "neutral")}${order.overdue ? badge("已逾期", "danger") : ""}</div></div>
      </div>
      ${unregisteredNote}
      <div class="kv-grid">
        <div><span>设备签名</span><strong>${escapeHtml(order.device_signature)}</strong></div>
        <div><span>责任人</span><strong>${escapeHtml(order.assignee_name ? `${order.assignee_name}（${order.assignee_employee_id}）` : "未派工")}</strong></div>
        <div><span>创建人</span><strong>${escapeHtml(order.created_by?.name || "—")}</strong></div>
        <div><span>截止时间</span><strong>${escapeHtml(formatDateTime(order.due_at))}</strong></div>
        <div><span>创建时间</span><strong>${escapeHtml(formatDateTime(order.created_at))}</strong></div>
        <div><span>受理时间</span><strong>${escapeHtml(order.accepted_at ? formatDateTime(order.accepted_at) : "—")}</strong></div>
        <div><span>完成报工</span><strong>${escapeHtml(order.completed_at ? formatDateTime(order.completed_at) : "—")}</strong></div>
        <div><span>验收关闭</span><strong>${escapeHtml(order.closed_at ? formatDateTime(order.closed_at) : "—")}</strong></div>
        <div><span>维修记录 / 退回次数</span><strong>${escapeHtml(order.record_count)} / ${escapeHtml(order.reopen_count)}</strong></div>
      </div>
      <div class="wo-detail-section"><h4>故障描述</h4><p class="wo-preline">${escapeHtml(order.description || "（无补充描述）")}</p></div>
      ${context ? `<div class="wo-detail-section"><h4>来源告警上下文</h4><div class="kv-grid"><div><span>告警</span><strong>${escapeHtml(context.alert_id)} · ${escapeHtml(label("grades", context.grade))}</strong></div><div><span>累计次数</span><strong>${escapeHtml(context.occurrences)}</strong></div><div><span>最新 / 最大分数</span><strong>${escapeHtml(formatScore(context.latest_score))} / ${escapeHtml(formatScore(context.max_score))}</strong></div><div><span>当时阈值 / 污染率</span><strong>${escapeHtml(formatScore(context.threshold))} / ${escapeHtml(formatScore(context.contamination, 3))}</strong></div><div><span>模型版本 / 成果</span><strong>v${escapeHtml(context.model_version)} · ${escapeHtml(context.artifact_id)}</strong></div><div><span>最近出现</span><strong>${escapeHtml(formatDateTime(context.last_seen_at))}</strong></div></div></div>` : ""}
      ${order.resolution_summary ? `<div class="callout callout-success"><span class="callout-icon">${icon("checkCircle", { size: 16 })}</span><div><strong>处理摘要</strong><span>${escapeHtml(order.resolution_summary)}</span></div></div>` : ""}
      ${order.cancel_reason ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 16 })}</span><div><strong>取消原因</strong><span>${escapeHtml(order.cancel_reason)}</span></div></div>` : ""}
      <div class="wo-detail-section"><h4>维修记录（${records.length}）</h4>
        ${records.length ? `<div class="record-list">${records.map((record) => `<article class="record-item"><div class="record-head"><div>${badge(record.kind_label || label("repair_kinds", record.kind), REPAIR_KIND_TONES[record.kind] || "neutral")}<span class="record-id">${escapeHtml(record.id)}</span></div><span>${escapeHtml(formatDateTime(record.created_at))}</span></div><p class="wo-preline">${escapeHtml(record.content)}</p>${Array.isArray(record.parts) && record.parts.length ? `<div class="parts-row">${record.parts.map((part) => `<span class="part-chip">${escapeHtml(part.name)} × ${escapeHtml(part.quantity)}${part.unit ? ` ${escapeHtml(part.unit)}` : ""}</span>`).join("")}</div>` : ""}<small>记录人：${escapeHtml(record.author?.name || "—")}${record.author?.employee_id ? `（${escapeHtml(record.author.employee_id)}）` : ""}</small></article>`).join("")}</div>` : `<p class="wo-muted-empty">还没有维修记录。</p>`}
      </div>
      <div class="wo-detail-section"><h4>流转历史</h4>
        ${history.length ? `<div class="timeline">${history.map((item) => `<div class="timeline-item"><span class="timeline-dot"></span><div class="timeline-copy"><div class="timeline-head"><strong>${escapeHtml(ORDER_HISTORY_LABELS[item.action] || item.action)}${item.status ? ` · ${escapeHtml(label("work_order_statuses", item.status))}` : ""}</strong><span>${escapeHtml(formatDateTime(item.at))}</span></div><p>${escapeHtml(item.by?.name || "系统")}${item.note ? ` · ${escapeHtml(item.note)}` : ""}</p></div></div>`).join("")}</div>` : `<p class="wo-muted-empty">没有流转历史。</p>`}
      </div>`;
  }

  async function runOrderAction(action, order, modal = null) {
    let result = null;
    const wid = encodeURIComponent(order.id);
    if (action === "assign") {
      await fetchTechnicians().catch(() => st.techCache);
      if (!activeTechnicians().length) {
        toast("暂无可派工的启用维修人员，请先在“维修团队”登记", "info");
        return;
      }
      result = await actionDialog({
        title: order.assignee_employee_id ? "改派维修工单" : "分派维修工单",
        eyebrow: `WORK ORDER ${order.id}`,
        body: `<div class="dialog-summary"><span class="summary-label">${escapeHtml(order.id)}</span><strong>${escapeHtml(order.title)}</strong><span class="summary-meta">设备 ${escapeHtml(order.device_signature)} · ${escapeHtml(label("work_order_statuses", order.status))}</span></div><div class="form-field"><label class="field-label" for="wo-dialog-tech">维修人员</label><select id="wo-dialog-tech" class="field-input">${technicianOptions(order.assignee_employee_id || "")}</select><span class="field-hint">进行中工单改派后会回到“已派工”，需新责任人重新受理。</span></div>`,
        confirmLabel: order.assignee_employee_id ? "确认改派" : "确认派工",
        onConfirm: async (bodyEl) => {
          const employeeId = bodyEl.querySelector("#wo-dialog-tech")?.value;
          if (!employeeId) throw new Error("请选择维修人员");
          return api(`/api/work-orders/${wid}/assign`, { method: "POST", body: { employee_id: employeeId }, csrf: true });
        },
      });
      if (result) toast(`工单 ${order.id} 已派给 ${result.assignee_name || "维修人员"}`, "success");
    } else if (action === "claim") {
      result = await actionDialog({
        title: "自领维修工单",
        eyebrow: `WORK ORDER ${order.id}`,
        body: `<div class="dialog-summary"><span class="summary-label">${escapeHtml(order.id)}</span><strong>${escapeHtml(order.title)}</strong><span class="summary-meta">${escapeHtml(order.device_signature)} · ${escapeHtml(label("priorities", order.priority))}优先级</span></div><p class="dialog-text">自领后该工单责任人将变为您（${escapeHtml(ctx.user.name)}，${escapeHtml(ctx.user.employee_id)}），随后需要受理并开始处理。</p>`,
        confirmLabel: "确认自领",
        onConfirm: async () => api(`/api/work-orders/${wid}/claim`, { method: "POST", body: {}, csrf: true }),
      });
      if (result) toast(`已自领工单 ${order.id}，请继续受理`, "success");
    } else if (action === "accept") {
      result = await actionDialog({
        title: "受理维修工单",
        eyebrow: `WORK ORDER ${order.id}`,
        body: `<p class="dialog-text">确认受理后工单进入“处理中”，可添加故障诊断、维修处理与备件更换记录，完成后提交处理摘要报工。</p>`,
        confirmLabel: "确认受理",
        onConfirm: async () => api(`/api/work-orders/${wid}/accept`, { method: "POST", body: {}, csrf: true }),
      });
      if (result) toast(`已受理工单 ${order.id}，当前状态：处理中`, "success");
    } else if (action === "complete") {
      result = await actionDialog({
        title: "完成报工",
        eyebrow: `WORK ORDER ${order.id}`,
        body: `<div class="dialog-summary"><span class="summary-label">${escapeHtml(order.id)}</span><strong>${escapeHtml(order.title)}</strong><span class="summary-meta">${escapeHtml(order.device_signature)}</span></div><div class="form-field"><label class="field-label" for="wo-dialog-note">处理摘要（必填）</label><textarea class="field-input wo-textarea" id="wo-dialog-note" rows="4" maxlength="2000" placeholder="记录处理结果、试运行情况或建议"></textarea></div><p class="dialog-hint">${icon("info", { size: 14 })} 报工后工单进入“待验收”，需管理员验收关闭或退回重办。</p>`,
        confirmLabel: "提交处理摘要",
        onConfirm: async (bodyEl) => {
          const summary = await readDialogNote(bodyEl, "wo-dialog-note");
          if (!summary) throw new Error("请填写处理摘要");
          return api(`/api/work-orders/${wid}/complete`, { method: "POST", body: { resolution_summary: summary }, csrf: true });
        },
      });
      if (result) toast(`工单 ${order.id} 已报工，等待管理员验收`, "success");
    } else if (action === "record") {
      result = await actionDialog({
        title: "添加检修记录",
        eyebrow: `WORK ORDER ${order.id}`,
        body: `<div class="dialog-summary"><span class="summary-label">${escapeHtml(order.id)}</span><strong>${escapeHtml(order.title)}</strong><span class="summary-meta">${escapeHtml(order.device_signature)} · ${escapeHtml(label("work_order_statuses", order.status))}</span></div>
          <div class="form-field"><label class="field-label" for="wo-record-kind">记录类型</label><select id="wo-record-kind" class="field-input">${(st.meta.orders.repair_kinds || []).map((code) => `<option value="${escapeHtml(code)}">${escapeHtml(label("repair_kinds", code))}</option>`).join("")}</select></div>
          <div class="form-field"><label class="field-label" for="wo-record-content">检修内容（必填）</label><textarea class="field-input wo-textarea" id="wo-record-content" rows="4" maxlength="2000" placeholder="记录诊断、维修动作、测试结果等"></textarea></div>
          <div id="wo-parts-section" hidden>
            <div class="wo-parts-head"><span class="field-label">备件更换清单（至少一项）</span><button type="button" class="btn btn-sm btn-secondary" id="wo-add-part">${icon("plus", { size: 14 })}添加备件</button></div>
            <div id="wo-parts-rows"></div>
          </div>
          <p class="dialog-hint">${icon("info", { size: 14 })} 记录追加后不可修改或删除；备件只登记名称、数量与单位，不涉及库存扣减。</p>`,
        confirmLabel: "保存检修记录",
        onReady: ({ bodyEl }) => {
          const kindSelect = bodyEl.querySelector("#wo-record-kind");
          const partsSection = bodyEl.querySelector("#wo-parts-section");
          const rows = bodyEl.querySelector("#wo-parts-rows");
          const addRow = () => {
            const row = document.createElement("div");
            row.className = "wo-part-edit-row";
            row.innerHTML = `<input class="field-input" type="text" placeholder="备件名称" data-part="name" maxlength="80"><input class="field-input" type="number" placeholder="数量" data-part="quantity" min="0.01" step="any" inputmode="decimal"><input class="field-input" type="text" placeholder="单位（选填）" data-part="unit" maxlength="16"><button type="button" class="icon-button" data-remove-part aria-label="移除备件">${icon("x", { size: 16 })}</button>`;
            rows.appendChild(row);
          };
          kindSelect.addEventListener("change", () => {
            partsSection.hidden = kindSelect.value !== "part_replacement";
            if (!partsSection.hidden && rows.children.length === 0) addRow();
          });
          bodyEl.querySelector("#wo-add-part").addEventListener("click", addRow);
          rows.addEventListener("click", (event) => {
            const removeButton = event.target.closest("[data-remove-part]");
            if (!removeButton) return;
            removeButton.closest(".wo-part-edit-row")?.remove();
          });
        },
        onConfirm: async (bodyEl) => {
          const kind = bodyEl.querySelector("#wo-record-kind")?.value || "note";
          const content = bodyEl.querySelector("#wo-record-content")?.value.trim() || "";
          if (!content) throw new Error("请填写检修内容");
          let parts = null;
          if (kind === "part_replacement") {
            parts = [];
            for (const row of bodyEl.querySelectorAll(".wo-part-edit-row")) {
              const name = row.querySelector("[data-part='name']")?.value.trim() || "";
              const quantityRaw = row.querySelector("[data-part='quantity']")?.value || "";
              const unit = row.querySelector("[data-part='unit']")?.value.trim() || "";
              if (!name) throw new Error("请填写每一项备件名称，或移除空行");
              const quantity = Number(quantityRaw);
              if (!Number.isFinite(quantity) || quantity <= 0) throw new Error("备件数量必须是大于 0 的数值");
              parts.push({ name, quantity, unit: unit || null });
            }
            if (!parts.length) throw new Error("备件更换记录至少需要一项备件");
          }
          return api(`/api/work-orders/${wid}/records`, { method: "POST", body: { content, kind, parts }, csrf: true });
        },
      });
      if (result) toast(`已为工单 ${order.id} 添加${label("repair_kinds", result.kind)}记录`, "success");
    } else if (action === "verify") {
      result = await actionDialog({
        title: "验收关闭工单",
        eyebrow: `WORK ORDER ${order.id}`,
        body: `<div class="dialog-summary"><span class="summary-label">${escapeHtml(order.id)}</span><strong>${escapeHtml(order.title)}</strong><span class="summary-meta">${escapeHtml(order.assignee_name || "—")} 的报工摘要：${escapeHtml(order.resolution_summary || "—")}</span></div><p class="dialog-text">验收关闭后工单进入终态；若来源告警仍为“已转工单”且指向本单，会同时标记为已解决。</p><div class="form-field"><label class="field-label" for="wo-dialog-note">验收备注 <span class="field-optional">选填</span></label><textarea class="field-input wo-textarea" id="wo-dialog-note" rows="3" maxlength="2000" placeholder="验收意见或试运行情况"></textarea></div>`,
        confirmLabel: "验收并关闭",
        onConfirm: async (bodyEl) => {
          const note = await readDialogNote(bodyEl, "wo-dialog-note");
          return api(`/api/work-orders/${wid}/verify`, { method: "POST", body: { note: note || null }, csrf: true });
        },
      });
      if (result) toast(`工单 ${order.id} 已验收关闭`, "success");
    } else if (action === "reopen") {
      result = await actionDialog({
        title: "退回重办",
        eyebrow: `WORK ORDER ${order.id}`,
        body: `<p class="dialog-text">仅待验收工单可退回，退回后回到“处理中”，责任人需重新处理并报工；退回次数会累计。</p><div class="form-field"><label class="field-label" for="wo-dialog-note">退回原因（必填）</label><textarea class="field-input wo-textarea" id="wo-dialog-note" rows="3" maxlength="2000" placeholder="说明未通过验收的原因"></textarea></div>`,
        confirmLabel: "确认退回",
        tone: "danger",
        onConfirm: async (bodyEl) => {
          const reason = await readDialogNote(bodyEl, "wo-dialog-note");
          if (!reason) throw new Error("请填写退回原因");
          return api(`/api/work-orders/${wid}/reopen`, { method: "POST", body: { reason }, csrf: true });
        },
      });
      if (result) toast(`工单 ${order.id} 已退回重办`, "info");
    } else if (action === "cancel") {
      result = await actionDialog({
        title: "取消维修工单",
        eyebrow: `WORK ORDER ${order.id}`,
        body: `<p class="dialog-text">取消后工单进入终态；若来源告警仍指向本单，会回到“待处理”。该动作不可撤销。</p><div class="form-field"><label class="field-label" for="wo-dialog-note">取消原因（必填）</label><textarea class="field-input wo-textarea" id="wo-dialog-note" rows="3" maxlength="2000" placeholder="说明取消原因"></textarea></div>`,
        confirmLabel: "取消工单",
        tone: "danger",
        onConfirm: async (bodyEl) => {
          const reason = await readDialogNote(bodyEl, "wo-dialog-note");
          if (!reason) throw new Error("请填写取消原因");
          return api(`/api/work-orders/${wid}/cancel`, { method: "POST", body: { reason }, csrf: true });
        },
      });
      if (result) toast(`工单 ${order.id} 已取消`, "info");
    }
    if (result === null) return;
    if (modal) modal.close();
    await refreshAfterChange();
  }

  async function openWorkOrderDetail(orderId) {
    try {
      const order = await api(`/api/work-orders/${encodeURIComponent(orderId)}`);
      await fetchTechnicians().catch(() => st.techCache);
      const modal = openModal({
        title: `工单 ${order.id}`,
        eyebrow: "WORK ORDER DETAIL",
        size: "xl",
        body: orderDetailHtml(order),
      });
      const footer = modal.footerEl;
      const actions = orderActionsFor(order);
      footer.innerHTML = `${actions.map((item) => `<button type="button" class="btn ${item.tone === "primary" ? "btn-primary" : item.tone === "danger" ? "btn-ghost-danger" : "btn-secondary"}" data-order-action="${item.action}">${icon(item.icon, { size: 15 })}${escapeHtml(item.label)}</button>`).join("")}<button type="button" class="btn btn-ghost" data-wo-detail-close>关闭</button>`;
      footer.addEventListener("click", async (event) => {
        if (event.target.closest("[data-wo-detail-close]")) {
          modal.close();
          return;
        }
        const actionButton = event.target.closest("[data-order-action]");
        if (actionButton) await runOrderAction(actionButton.dataset.orderAction, order, modal);
      });
    } catch (error) {
      toast(error.message || "无法读取工单详情", "error");
    }
  }

  async function openCreateOrderDialog() {
    if (!can("work_orders.create")) return;
    await fetchTechnicians().catch(() => st.techCache);
    const devices = st.orders.devices || [];
    const deviceList = devices.map((device) => `<option value="${escapeHtml(device.signature)}"></option>`).join("");
    const priorityOptions = (st.meta.orders.priorities || []).map(
      (code) => `<option value="${escapeHtml(code)}" ${code === "medium" ? "selected" : ""}>${escapeHtml(label("priorities", code))}</option>`,
    ).join("");
    const result = await actionDialog({
      title: "手工创建维修工单",
      eyebrow: "NEW MANUAL WORK ORDER",
      body: `<div class="wo-form-grid">
          <div class="form-field"><label class="field-label" for="wo-new-signature">设备签名（必填）</label><input id="wo-new-signature" class="field-input" type="text" list="wo-device-options" maxlength="120" placeholder="选择已有设备或输入签名"><datalist id="wo-device-options">${deviceList}</datalist></div>
          <div class="form-field"><label class="field-label" for="wo-new-priority">优先级</label><select id="wo-new-priority" class="field-input">${priorityOptions}</select></div>
        </div>
        <div class="form-field"><label class="field-label" for="wo-new-title">工单标题（必填）</label><input id="wo-new-title" class="field-input" type="text" maxlength="120" placeholder="例如：间歇精馏装置定期检修"></div>
        <div class="form-field"><label class="field-label" for="wo-new-description">故障 / 检修说明 <span class="field-optional">选填</span></label><textarea id="wo-new-description" class="field-input wo-textarea" rows="3" maxlength="4000" placeholder="描述现象、检查建议或注意事项"></textarea></div>
        <div class="form-field"><label class="field-label" for="wo-new-assignee">责任人 <span class="field-optional">可选，留空则进入待派工</span></label><select id="wo-new-assignee" class="field-input">${technicianOptions("", { allowEmpty: true, emptyLabel: "暂不派工（待派工或维修人员自领）" })}</select></div>
        <p class="dialog-hint">${icon("info", { size: 14 })} 截止时间由模块按优先级 SLA 自动计算；设备签名无需存在于模型清单中。</p>`,
      confirmLabel: "创建工单",
      onConfirm: async (bodyEl) => {
        const signature = bodyEl.querySelector("#wo-new-signature")?.value.trim() || "";
        const title = bodyEl.querySelector("#wo-new-title")?.value.trim() || "";
        if (!signature) throw new Error("请填写设备签名");
        if (!title) throw new Error("请填写工单标题");
        const body = {
          signature,
          title,
          description: bodyEl.querySelector("#wo-new-description")?.value.trim() || null,
          priority: bodyEl.querySelector("#wo-new-priority")?.value || "medium",
          assignee_employee_id: bodyEl.querySelector("#wo-new-assignee")?.value || null,
        };
        return api("/api/work-orders", { method: "POST", body, csrf: true });
      },
    });
    if (result) {
      toast(`工单 ${result.id} 已创建`, "success");
      await refreshAfterChange();
    }
  }

  // ------------------------------------------------------------------ team
  async function loadTeam(showLoading) {
    if (showLoading) setLoading("正在读取维修团队…");
    const results = await Promise.allSettled([
      api("/api/work-orders/technicians"),
      api("/api/auth/options"),
    ]);
    if (disposed) return;
    const [techResult, optionsResult] = results;
    if (techResult.status === "fulfilled") {
      st.team.technicians = techResult.value.technicians || [];
      st.techCache = st.team.technicians;
      st.team.error = null;
    } else {
      st.team.error = techResult.reason?.message || "无法读取维修人员名册";
    }
    st.team.accounts =
      optionsResult.status === "fulfilled"
        ? (optionsResult.value.accounts || []).filter((account) => account.role === "maintenance")
        : [];
    st.team.loadedAt = new Date();
    setUpdated(st.team.loadedAt);
    renderTeam();
  }

  function techCardHtml(tech) {
    const load = Number(tech.load) || 0;
    const capacity = Math.max(1, Number(tech.max_open_work_orders) || 1);
    const width = Math.min(100, (load / capacity) * 100);
    return `<article class="panel tech-card ${tech.active ? "" : "is-inactive"}">
      <div class="tech-head">
        <div class="tech-identity"><span class="avatar">${escapeHtml(initialsOf(tech.name))}</span><div><h3>${escapeHtml(tech.name)}</h3><span>${escapeHtml(tech.employee_id)}${tech.department ? ` · ${escapeHtml(tech.department)}` : ""}</span></div></div>
        <div class="wo-tags">${tech.active ? badge("启用", "success") : badge("已停用", "neutral")}${tech.on_duty ? badge("当班", "info") : badge("非当班", "neutral")}${tech.available_for_assignment ? badge("可自动分派", "success") : badge("不可自动分派", "neutral")}</div>
      </div>
      <div class="wo-bar-line"><span>当前负载</span><strong>${escapeHtml(tech.load)} / ${escapeHtml(tech.max_open_work_orders)}</strong></div>
      <div class="wo-bar-track"><i class="${width >= 85 ? "bar-danger" : width >= 60 ? "bar-warning" : ""}" style="width:${width.toFixed(1)}%"></i></div>
      <div class="tech-stats"><span>活跃工单 <b>${escapeHtml(tech.active_work_order_count)}</b></span><span>待处理告警 <b>${escapeHtml(tech.active_alert_count)}</b></span></div>
      <div class="tech-skills">${Array.isArray(tech.skills) && tech.skills.length ? tech.skills.map((skill) => `<span class="mini-chip">${escapeHtml(skill)}</span>`).join("") : `<span class="field-hint">未登记技能标签</span>`}</div>
      ${can("technicians.manage") ? `<div class="tech-actions"><button type="button" class="btn btn-sm btn-secondary" data-edit-tech="${escapeHtml(tech.employee_id)}">${icon("sliders", { size: 14 })}编辑档案</button></div>` : ""}
    </article>`;
  }

  function renderTeam() {
    const techs = st.team.technicians || [];
    const error = st.team.error
      ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>维修人员名册刷新失败</strong><span>${escapeHtml(st.team.error)}</span></div></div>`
      : "";
    const body = techs.length
      ? `<div class="tech-grid">${techs.map(techCardHtml).join("")}</div>`
      : st.team.error
        ? ""
        : `<section class="panel">${emptyState({
            iconName: "users",
            title: "维修人员名册为空",
            text: "维修人员账号由身份入口注册；管理员需在这里将对应工号登记到维修名册，之后维修人员才能自领、受理和完成工单。",
            actionHtml: can("technicians.manage") ? `<button type="button" class="btn btn-primary btn-sm" data-action="register-technician">${icon("plus", { size: 15 })}登记首位维修人员</button>` : "",
          })}</section>`;
    content.innerHTML = `<div class="callout callout-info"><span class="callout-icon">${icon("info", { size: 17 })}</span><div><strong>身份在前端，档案在本模块</strong><span>本机注册的维修人员账号不会自动获得派工能力；需由管理员登记为启用维修人员。停用前请先改派其未关闭工单并处理其责任告警。</span></div></div>
      <div class="wo-list-head"><span>共 <strong>${techs.length}</strong> 名已登记维修人员</span>${can("technicians.manage") ? `<button type="button" class="btn btn-primary btn-sm" data-action="register-technician">${icon("plus", { size: 15 })}登记维修人员</button>` : `<span class="last-updated">仅管理员可维护名册</span>`}</div>
      ${error}${body}`;
  }

  function parseSkills(text) {
    return [...new Set(String(text || "").split(/[,，\n]/).map((item) => item.trim()).filter(Boolean))];
  }

  async function openRegisterTechnicianDialog() {
    if (!can("technicians.manage")) return;
    let accounts = st.team.accounts || [];
    if (!accounts.length) {
      try {
        const options = await api("/api/auth/options");
        accounts = (options.accounts || []).filter((account) => account.role === "maintenance");
      } catch {
        accounts = [];
      }
    }
    const availableAccounts = accounts.filter(
      (account) => !(st.techCache || []).some((tech) => tech.employee_id === account.employee_id),
    );
    const result = await actionDialog({
      title: "登记维修人员",
      eyebrow: "TECHNICIAN ROSTER",
      body: `${availableAccounts.length ? `<div class="form-field"><label class="field-label" for="wo-tech-account">从本机维修人员账号填入 <span class="field-optional">选填</span></label><select id="wo-tech-account" class="field-input"><option value="">手工填写</option>${availableAccounts.map((account) => `<option value="${escapeHtml(account.id)}">${escapeHtml(account.name)} · ${escapeHtml(account.employee_id)}${account.department ? ` · ${escapeHtml(account.department)}` : ""}</option>`).join("")}</select><span class="field-hint">仅读取身份入口公开的账号信息用于填充，不会修改前端用户文件。</span></div>` : ""}
        <div class="wo-form-grid">
          <div class="form-field"><label class="field-label" for="wo-tech-name">姓名（必填）</label><input id="wo-tech-name" class="field-input" type="text" maxlength="32" placeholder="维修人员姓名"></div>
          <div class="form-field"><label class="field-label" for="wo-tech-employee">工号（必填）</label><input id="wo-tech-employee" class="field-input" type="text" maxlength="24" placeholder="例如：MNT-001"></div>
        </div>
        <div class="form-field"><label class="field-label" for="wo-tech-department">部门 <span class="field-optional">选填</span></label><input id="wo-tech-department" class="field-input" type="text" maxlength="48" placeholder="例如：设备处"></div>
        <div class="form-field"><label class="field-label" for="wo-tech-skills">技能标签 <span class="field-optional">逗号分隔</span></label><input id="wo-tech-skills" class="field-input" type="text" maxlength="300" placeholder="例如：精馏，液压，电气"></div>
        <div class="wo-form-grid">
          <div class="form-field"><label class="field-label" for="wo-tech-capacity">最大同时负载</label><input id="wo-tech-capacity" class="field-input" type="number" min="1" max="100" step="1" value="5"></div>
          <div class="form-field wo-check-field"><label class="check-option"><input type="checkbox" id="wo-tech-duty" checked><span class="check-copy"><strong>当班</strong><small>当班且启用的维修人员才参与自动分派</small></span></label></div>
        </div>`,
      confirmLabel: "登记到名册",
      onReady: ({ bodyEl }) => {
        const picker = bodyEl.querySelector("#wo-tech-account");
        picker?.addEventListener("change", () => {
          const account = availableAccounts.find((item) => item.id === picker.value);
          if (!account) return;
          bodyEl.querySelector("#wo-tech-name").value = account.name || "";
          bodyEl.querySelector("#wo-tech-employee").value = account.employee_id || "";
          bodyEl.querySelector("#wo-tech-department").value = account.department || "";
        });
      },
      onConfirm: async (bodyEl) => {
        const name = bodyEl.querySelector("#wo-tech-name")?.value.trim() || "";
        const employeeId = bodyEl.querySelector("#wo-tech-employee")?.value.trim() || "";
        if (!name) throw new Error("请填写维修人员姓名");
        if (!employeeId) throw new Error("请填写工号");
        const capacity = Number(bodyEl.querySelector("#wo-tech-capacity")?.value);
        if (!Number.isInteger(capacity) || capacity < 1 || capacity > 100) throw new Error("最大同时负载必须是 1–100 的整数");
        const body = {
          employee_id: employeeId,
          name,
          department: bodyEl.querySelector("#wo-tech-department")?.value.trim() || null,
          skills: parseSkills(bodyEl.querySelector("#wo-tech-skills")?.value),
          on_duty: Boolean(bodyEl.querySelector("#wo-tech-duty")?.checked),
          max_open_work_orders: capacity,
        };
        return api("/api/work-orders/technicians", { method: "POST", body, csrf: true });
      },
    });
    if (result) {
      toast(`已将 ${result.name}（${result.employee_id}）登记为维修人员`, "success");
      await refreshAfterChange();
    }
  }

  async function openEditTechnicianDialog(employeeId) {
    const tech = (st.team.technicians || []).find((item) => item.employee_id === employeeId);
    if (!tech) {
      toast("未找到该维修人员", "error");
      return;
    }
    const result = await actionDialog({
      title: `编辑维修人员 · ${tech.name}`,
      eyebrow: `TECHNICIAN ${tech.employee_id}`,
      body: `<div class="wo-form-grid">
          <div class="form-field"><label class="field-label" for="wo-tech-name">姓名</label><input id="wo-tech-name" class="field-input" type="text" maxlength="32" value="${escapeHtml(tech.name)}"></div>
          <div class="form-field"><label class="field-label" for="wo-tech-employee">工号</label><input id="wo-tech-employee" class="field-input" type="text" value="${escapeHtml(tech.employee_id)}" disabled></div>
        </div>
        <div class="form-field"><label class="field-label" for="wo-tech-department">部门 <span class="field-optional">留空清除</span></label><input id="wo-tech-department" class="field-input" type="text" maxlength="48" value="${escapeHtml(tech.department || "")}"></div>
        <div class="form-field"><label class="field-label" for="wo-tech-skills">技能标签 <span class="field-optional">逗号分隔</span></label><input id="wo-tech-skills" class="field-input" type="text" maxlength="300" value="${escapeHtml((tech.skills || []).join("，"))}"></div>
        <div class="wo-form-grid">
          <div class="form-field"><label class="field-label" for="wo-tech-capacity">最大同时负载</label><input id="wo-tech-capacity" class="field-input" type="number" min="1" max="100" step="1" value="${escapeHtml(tech.max_open_work_orders)}"></div>
          <div class="form-field wo-check-field"><label class="check-option"><input type="checkbox" id="wo-tech-duty" ${tech.on_duty ? "checked" : ""}><span class="check-copy"><strong>当班</strong><small>参与自动分派</small></span></label><label class="check-option"><input type="checkbox" id="wo-tech-active" ${tech.active ? "checked" : ""}><span class="check-copy"><strong>启用</strong><small>仍有未关闭工单或责任告警时不可停用</small></span></label></div>
        </div>`,
      confirmLabel: "保存档案",
      onConfirm: async (bodyEl) => {
        const name = bodyEl.querySelector("#wo-tech-name")?.value.trim() || "";
        if (!name) throw new Error("请填写维修人员姓名");
        const capacity = Number(bodyEl.querySelector("#wo-tech-capacity")?.value);
        if (!Number.isInteger(capacity) || capacity < 1 || capacity > 100) throw new Error("最大同时负载必须是 1–100 的整数");
        const body = {
          name,
          department: bodyEl.querySelector("#wo-tech-department")?.value.trim() || null,
          skills: parseSkills(bodyEl.querySelector("#wo-tech-skills")?.value),
          on_duty: Boolean(bodyEl.querySelector("#wo-tech-duty")?.checked),
          active: Boolean(bodyEl.querySelector("#wo-tech-active")?.checked),
          max_open_work_orders: capacity,
        };
        return api(`/api/work-orders/technicians/${encodeURIComponent(tech.employee_id)}`, { method: "PATCH", body, csrf: true });
      },
    });
    if (result) {
      toast(`维修人员 ${result.name} 的档案已更新`, "success");
      await refreshAfterChange();
    }
  }

  // ----------------------------------------------------------------- stats
  async function loadStats(showLoading) {
    if (showLoading) setLoading("正在读取维修统计…");
    const [statsResult, policyResult] = await Promise.allSettled([
      api("/api/work-orders/statistics"),
      api("/api/work-orders/policy"),
    ]);
    if (disposed) return;
    if (statsResult.status === "fulfilled") {
      st.stats.data = statsResult.value;
      st.stats.error = null;
    } else {
      st.stats.error = statsResult.reason?.message || "无法读取维修统计";
    }
    st.stats.policy = policyResult.status === "fulfilled" ? policyResult.value : st.stats.policy;
    st.stats.loadedAt = new Date();
    setUpdated(st.stats.loadedAt);
    renderStats();
  }

  function barRows(counts, order, labelKind) {
    const values = order.map((code) => Number(counts?.[code] || 0));
    const max = Math.max(1, ...values);
    return `<div class="wo-bars">${order.map((code, index) => `<div class="wo-bar-row"><span class="wo-bar-label">${escapeHtml(label(labelKind, code))}</span><div class="wo-bar-track"><i style="width:${((values[index] / max) * 100).toFixed(1)}%"></i></div><strong>${escapeHtml(values[index])}</strong></div>`).join("")}</div>`;
  }

  function renderStats() {
    const snapshot = st.stats;
    if (!snapshot) return;
    if (snapshot.error && !snapshot.data) {
      content.innerHTML = errorPanel("维修统计暂时不可用", snapshot.error);
      return;
    }
    const data = snapshot.data;
    const totals = data.totals || {};
    const faults = data.device_faults || [];
    const parts = data.parts_usage || [];
    const error = snapshot.error
      ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>统计刷新失败，显示上一次读取结果</strong><span>${escapeHtml(snapshot.error)}</span></div></div>`
      : "";
    content.innerHTML = `${error}
      <div class="kpi-grid">
        ${summaryCard("alert", "coral", "告警总数", String(totals.alerts ?? 0), `活跃 ${totals.active_alerts ?? 0} · 已处理/忽略 ${(totals.alerts ?? 0) - (totals.active_alerts ?? 0)}`)}
        ${summaryCard("wrench", "amber", "维修工单", String(totals.work_orders ?? 0), `活跃 ${totals.active_work_orders ?? 0} · 已关闭 ${totals.closed_work_orders ?? 0}`)}
        ${summaryCard("fileText", "teal", "维修记录", String(totals.repair_records ?? 0), "含诊断、维修处理与备件更换记录")}
        ${summaryCard("users", "blue", "维修人员", `${totals.active_technicians ?? 0} / ${totals.technicians ?? 0}`, "启用 / 已登记")}
      </div>
      <div class="wo-stat-highlight">
        <section class="panel wo-metric-highlight"><p class="panel-kicker">MEAN TIME TO REPAIR</p><span class="wo-metric-label">平均修复时长（MTTR）</span><strong>${escapeHtml(minutesLabel(data.mttr_minutes))}</strong><small>样本 ${escapeHtml(data.mttr_sample_size ?? 0)} 张工单 · 按创建到完成报工计算，取消工单不计</small></section>
        <section class="panel wo-metric-highlight"><p class="panel-kicker">MEAN RESPONSE</p><span class="wo-metric-label">平均受理响应时长</span><strong>${escapeHtml(minutesLabel(data.mean_response_minutes))}</strong><small>样本 ${escapeHtml(data.mean_response_sample_size ?? 0)} 张工单 · 按创建到受理计算</small></section>
      </div>
      <div class="analytics-secondary wo-stats-grid">
        <section class="panel"><header class="panel-head"><div><p class="panel-kicker">ALERTS BY GRADE</p><h2 class="panel-title">告警等级分布</h2></div></header>${barRows(data.alerts_by_grade, st.meta.orders.grades, "grades")}</section>
        <section class="panel"><header class="panel-head"><div><p class="panel-kicker">ALERTS BY STATUS</p><h2 class="panel-title">告警状态分布</h2></div></header>${barRows(data.alerts_by_status, st.meta.orders.alert_statuses, "alert_statuses")}</section>
        <section class="panel"><header class="panel-head"><div><p class="panel-kicker">WORK ORDERS BY STATUS</p><h2 class="panel-title">工单状态分布</h2></div></header>${barRows(data.work_orders_by_status, st.meta.orders.work_order_statuses, "work_order_statuses")}</section>
        <section class="panel"><header class="panel-head"><div><p class="panel-kicker">WORK ORDERS BY PRIORITY</p><h2 class="panel-title">工单优先级分布</h2></div></header>${barRows(data.work_orders_by_priority, st.meta.orders.priorities, "priorities")}</section>
      </div>
      <div class="analytics-secondary wo-stats-grid">
        <section class="panel"><header class="panel-head"><div><p class="panel-kicker">REPAIR RECORD KINDS</p><h2 class="panel-title">检修记录类型</h2></div></header>${barRows(data.repair_records_by_kind, st.meta.orders.repair_kinds, "repair_kinds")}</section>
        <section class="panel"><header class="panel-head"><div><p class="panel-kicker">PARTS USAGE</p><h2 class="panel-title">备件更换用量</h2></div><span class="panel-chip">${parts.length} 种</span></header>${parts.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>备件</th><th>单位</th><th>累计用量</th><th>出现次数</th></tr></thead><tbody>${parts.map((part) => `<tr><td class="cell-primary">${escapeHtml(part.name)}</td><td>${escapeHtml(part.unit || "—")}</td><td class="cell-mono">${escapeHtml(formatNumber(part.quantity))}</td><td class="cell-mono">${escapeHtml(part.occurrences)}</td></tr>`).join("")}</tbody></table></div>` : `<p class="wo-muted-empty">尚无备件更换登记。维修人员或管理员可在工单中添加“备件更换”记录。</p>`}</section>
      </div>
      <section class="panel wo-fault-panel">
        <header class="panel-head"><div><p class="panel-kicker">DEVICE FAULTS</p><h2 class="panel-title">设备故障频次与工单统计</h2></div><span class="panel-chip">${faults.length} 台设备</span></header>
        ${faults.length ? `<div class="table-wrap"><table class="data-table"><thead><tr><th>设备签名</th><th>累计告警</th><th>未解决告警</th><th>累计工单</th></tr></thead><tbody>${faults.map((fault) => `<tr><td class="sig-cell" title="${escapeHtml(fault.signature)}">${escapeHtml(fault.signature)}</td><td class="cell-mono">${escapeHtml(fault.alert_count)}</td><td class="cell-mono ${fault.unresolved_alert_count ? "tone-danger" : ""}">${escapeHtml(fault.unresolved_alert_count)}</td><td class="cell-mono">${escapeHtml(fault.work_order_count)}</td></tr>`).join("")}</tbody></table></div>` : `<p class="wo-muted-empty">尚无告警或工单记录。</p>`}
        <p class="panel-footnote">统计为全量累计口径，不按时间窗过滤；MTTR 与平均响应时长保留模块定义，前端不重新计算。</p>
      </section>`;
  }

  // ---------------------------------------------------------------- policy
  function policyHtml(policy) {
    const health = policy.health || {};
    const alerts = policy.alerts || {};
    const sla = policy.sla || {};
    return `<div class="wo-detail-section"><h4>健康度计算</h4><div class="kv-grid">
        <div><span>滑动窗口</span><strong>${escapeHtml(health.window_size)} 条预测观测</strong></div>
        <div><span>时间衰减</span><strong>${escapeHtml(health.decay)}</strong></div>
        <div><span>相对超额比下限</span><strong>${escapeHtml(health.scale_floor)}</strong></div>
        <div><span>异常严重度下限</span><strong>${escapeHtml(health.severity_floor)}</strong></div>
        <div><span>严重度半饱和点</span><strong>${escapeHtml(health.severity_half_point)}</strong></div>
        <div><span>分档阈值</span><strong>健康 ≥ ${escapeHtml(health.healthy_min)} · 需关注 ≥ ${escapeHtml(health.watch_min)} · 较差 ≥ ${escapeHtml(health.degraded_min)} · 危急 &lt; ${escapeHtml(health.degraded_min)}</strong></div>
      </div>
      <p class="wo-muted-note">仅模型 is_anomaly=true 的预测参与负担计算；健康度按最近窗口加权；新模型版本会重置健康窗口，旧版本分数不混入。训练接收与失败调用不计入。</p></div>
      <div class="wo-detail-section"><h4>告警分级（相对超额比）</h4><div class="kv-grid">
        <div><span>提示 / 一般 / 严重 边界</span><strong>&lt; ${escapeHtml(alerts.low_max_ratio)} / &lt; ${escapeHtml(alerts.medium_max_ratio)} / &lt; ${escapeHtml(alerts.high_max_ratio)}</strong></div>
        <div><span>≥ ${escapeHtml(alerts.high_max_ratio)}</span><strong>紧急</strong></div>
        <div><span>自动分派告警</span><strong>${policy.auto_assign_alerts ? "已开启（按负载/当班/容量）" : "未开启"}</strong></div>
        <div><span>去重历史上限</span><strong>${escapeHtml(policy.dedupe_history_size)} 条事件键</strong></div>
      </div>
      <p class="wo-muted-note">anomaly_score 是原始连续分数，不是概率；严重度按相对当前阈值的超额比例计算，不重算模型 is_anomaly。</p></div>
      <div class="wo-detail-section"><h4>工单 SLA（默认截止时长）</h4><div class="kv-grid">
        <div><span>低优先级</span><strong>${escapeHtml(sla.low_minutes)} 分钟</strong></div>
        <div><span>中优先级</span><strong>${escapeHtml(sla.medium_minutes)} 分钟</strong></div>
        <div><span>高优先级</span><strong>${escapeHtml(sla.high_minutes)} 分钟</strong></div>
        <div><span>紧急优先级</span><strong>${escapeHtml(sla.critical_minutes)} 分钟</strong></div>
      </div></div>`;
  }

  async function openPolicyModal() {
    try {
      const policy = st.health?.policy || (await api("/api/work-orders/policy"));
      openModal({ title: "健康度、告警分级与 SLA 口径", eyebrow: "WORK ORDER POLICY", size: "lg", body: policyHtml(policy) });
    } catch (error) {
      toast(error.message || "无法读取策略", "error");
    }
  }

  // ------------------------------------------------------------ interactions
  function filteredAlertById(id) {
    return (st.alerts.items || []).find((alert) => alert.id === id);
  }

  function applyVisibleFilter(kind) {
    const input = content.querySelector(
      `[data-wo-filter="${kind}"][data-wo-filter-input]`,
    );
    if (!input) return;
    const bucket = kind === "alert" ? st.alertFilters : st.orderFilters;
    bucket[input.dataset.woFilterKey] = input.value || "";
  }

  async function onClick(event) {
    if (await handleModelFeedbackClick(event, ctx, { onChanged: refreshAfterChange })) return;
    const tabButton = event.target.closest("[data-wo-tab]");
    if (tabButton) {
      if (!st.meta) return;
      const next = tabButton.dataset.woTab;
      if (TABS.some((tab) => tab.id === next) && next !== st.tab) {
        st.tab = next;
        renderTabs();
        await loadCurrentTab(true);
      }
      return;
    }
    const goAlertTab = event.target.closest("[data-go-alert-tab]");
    if (goAlertTab) {
      st.tab = "alerts";
      st.alertFilters = { scope: "any", grade: "", signature: goAlertTab.dataset.goAlertTab || "" };
      renderTabs();
      await loadAlerts(true);
      return;
    }
    const goOrderTab = event.target.closest("[data-go-order-tab]");
    if (goOrderTab) {
      st.tab = "orders";
      st.orderFilters = { scope: "any", priority: "", signature: goOrderTab.dataset.goOrderTab || "" };
      renderTabs();
      await loadOrders(true);
      return;
    }
    const alertActionButton = event.target.closest("[data-alert-action]");
    if (alertActionButton) {
      const alert = filteredAlertById(alertActionButton.dataset.alertId);
      if (alert) await runAlertAction(alertActionButton.dataset.alertAction, alert);
      return;
    }
    const viewAlertButton = event.target.closest('[data-action="view-alert"]');
    if (viewAlertButton) {
      await openAlertDetail(viewAlertButton.dataset.alertId);
      return;
    }
    const viewAlertMini = event.target.closest("[data-view-alert]");
    if (viewAlertMini) {
      await openAlertDetail(viewAlertMini.dataset.viewAlert);
      return;
    }
    const viewOrderMini = event.target.closest("[data-view-order]");
    if (viewOrderMini) {
      await openWorkOrderDetail(viewOrderMini.dataset.viewOrder);
      return;
    }
    const openOrder = event.target.closest("[data-open-order]");
    if (openOrder) {
      await openWorkOrderDetail(openOrder.dataset.openOrder);
      return;
    }
    const editTech = event.target.closest("[data-edit-tech]");
    if (editTech) {
      await openEditTechnicianDialog(editTech.dataset.editTech);
      return;
    }
    const actionButton = event.target.closest("[data-action]");
    if (!actionButton) return;
    const action = actionButton.dataset.action;
    if (action === "refresh-workorders") {
      actionButton.disabled = true;
      try {
        if (!st.meta) await boot();
        else await loadCurrentTab(true);
      } finally {
        if (actionButton.isConnected) actionButton.disabled = false;
      }
    } else if (action === "retry-workorders-meta") {
      await boot();
    } else if (action === "open-services") {
      ctx.openServicesModal();
    } else if (action === "view-policy") {
      await openPolicyModal();
    } else if (action === "apply-wo-filter") {
      const kind = st.tab === "alerts" ? "alert" : "order";
      applyVisibleFilter(kind);
      if (kind === "alert") await loadAlerts(false);
      else await loadOrders(false);
    } else if (action === "reset-wo-filter") {
      if (st.tab === "alerts") {
        st.alertFilters = { scope: "active", grade: "", signature: "" };
        await loadAlerts(false);
      } else if (st.tab === "orders") {
        st.orderFilters = { scope: "active", priority: "", signature: "" };
        await loadOrders(false);
      }
    } else if (action === "create-work-order") {
      await openCreateOrderDialog();
    } else if (action === "register-technician") {
      await openRegisterTechnicianDialog();
    }
  }

  function onChange(event) {
    const control = event.target.closest("[data-wo-filter]");
    if (!control) return;
    const kind = control.dataset.woFilter;
    const bucket = kind === "alert" ? st.alertFilters : st.orderFilters;
    bucket[control.dataset.woFilterKey] = control.value || "";
    // Text inputs commit on Enter / the filter button, not on blur.
    if (control.hasAttribute("data-wo-filter-input")) return;
    if (kind === "alert") loadAlerts(false);
    else loadOrders(false);
  }

  async function onKeydown(event) {
    if (event.key !== "Enter") return;
    const control = event.target.closest("[data-wo-filter-input]");
    if (!control) return;
    event.preventDefault();
    applyVisibleFilter(control.dataset.woFilter);
    if (control.dataset.woFilter === "alert") await loadAlerts(false);
    else await loadOrders(false);
  }

  function onServicesChanged() {
    if (!disposed && st.tab === "health" && st.meta) loadHealth(false);
  }

  async function boot() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
    renderTabs();
    setLoading("正在读取工单与维修模块…");
    try {
      st.meta = await api("/api/work-orders/meta");
    } catch (error) {
      if (disposed) return;
      st.meta = null;
      setUpdated(null);
      content.innerHTML = errorPanel("工单与维修模块暂时不可用", error.message || "无法读取模块元数据", "retry-workorders-meta");
      return;
    }
    if (disposed) return;
    renderTabs();
    await loadCurrentTab(true);
    if (disposed) return;
    pollTimer = setInterval(() => {
      if (disposed || document.hidden || document.querySelector(".modal-overlay")) return;
      const active = document.activeElement;
      if (active && content.contains(active) && active.matches("input, select, textarea")) return;
      loadCurrentTab(false);
    }, 4500);
  }

  container.addEventListener("click", onClick);
  container.addEventListener("change", onChange);
  container.addEventListener("keydown", onKeydown);
  document.addEventListener("lab:services-changed", onServicesChanged);
  ctx.setRefresh(() => (st.meta ? loadCurrentTab(true) : boot()));
  await boot();

  return () => {
    disposed = true;
    if (pollTimer) clearInterval(pollTimer);
    container.removeEventListener("click", onClick);
    container.removeEventListener("change", onChange);
    container.removeEventListener("keydown", onKeydown);
    document.removeEventListener("lab:services-changed", onServicesChanged);
  };
}

// -------------------------------------------------------------- notifications
function notifyTone(level) {
  return level === "critical" ? "critical" : level === "warning" ? "warning" : "info";
}

export function openNotificationsModal(ctx, { onChanged } = {}) {
  let disposed = false;
  let items = [];
  let unreadCount = 0;
  let loading = true;
  let error = null;
  let busy = false;
  const modal = openModal({
    title: "站内通知",
    eyebrow: "NOTIFICATION INBOX",
    size: "md",
    body: `<div class="loading-inline">${icon("refresh", { size: 18, className: "spin-soft" })}<span>正在读取通知…</span></div>`,
    onClose: () => {
      disposed = true;
    },
  });
  const body = modal.bodyEl;
  const footer = modal.footerEl;

  function render() {
    if (disposed) return;
    if (loading && !items.length) {
      body.innerHTML = `<div class="loading-inline">${icon("refresh", { size: 18, className: "spin-soft" })}<span>正在读取通知…</span></div>`;
    } else if (error && !items.length) {
      body.innerHTML = `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>通知暂时无法读取</strong><span>${escapeHtml(error)}</span></div></div><button type="button" class="btn btn-secondary btn-sm" data-notify-retry>${icon("refresh", { size: 15 })}重试</button>`;
    } else {
      body.innerHTML = `${error ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><span>${escapeHtml(error)}</span></div></div>` : ""}
        ${items.length ? `<div class="notify-list">${items.map((item) => `<article class="notify-item ${item.read ? "" : "is-unread"}">
            <div class="notify-head"><span class="notify-dot"></span><div class="notify-title"><strong>${escapeHtml(item.title)}</strong><span>${escapeHtml(NOTIFY_KIND_LABELS[item.kind] || item.kind)}${item.device_signature ? ` · ${escapeHtml(item.device_signature)}` : ""}</span></div><div class="notify-side">${badgeMarkup(item.level === "critical" ? "紧急" : item.level === "warning" ? "提醒" : "信息", notifyTone(item.level))}${item.read ? "" : `<button type="button" class="btn btn-sm btn-secondary" data-notify-read="${escapeHtml(item.id)}">标记已读</button>`}</div></div>
            <p>${escapeHtml(item.message)}</p>
            <small>${escapeHtml(formatShortDateTime(item.created_at))} · ${item.audience === "admins" ? "管理员受众" : `维修人员 ${escapeHtml(item.recipient_name || item.recipient_employee_id || "")}`}${item.work_order_id ? ` · 工单 ${escapeHtml(item.work_order_id)}` : ""}${item.alert_id ? ` · 告警 ${escapeHtml(item.alert_id)}` : ""}</small>
          </article>`).join("")}</div>` : emptyState({ iconName: "bell", title: "暂无站内通知", text: "告警分派、工单派工、完成待验收、关闭或退回等业务动作会生成站内通知。" })}`;
    }
    footer.innerHTML = `<button type="button" class="btn btn-ghost" data-notify-action="read-all" ${unreadCount > 0 && !busy ? "" : "disabled"}>${icon("check", { size: 15 })}全部标为已读（${unreadCount}）</button><button type="button" class="btn btn-secondary" data-notify-close>关闭</button>`;
  }

  async function load(showLoading = false) {
    if (showLoading) {
      loading = true;
      render();
    }
    try {
      const response = await api("/api/work-orders/notifications?limit=50");
      if (disposed) return;
      items = response.notifications || [];
      unreadCount = Number(response.unread_count) || 0;
      error = null;
    } catch (err) {
      if (disposed) return;
      error = err.message || "无法读取通知";
    }
    loading = false;
    render();
    if (typeof ctx.refreshNotifications === "function") ctx.refreshNotifications();
    if (typeof onChanged === "function") onChanged();
  }

  async function markRead(id) {
    if (busy) return;
    busy = true;
    try {
      await api(`/api/work-orders/notifications/${encodeURIComponent(id)}/read`, { method: "POST", body: {}, csrf: true });
      await load(false);
    } catch (err) {
      toast(err.message || "标记已读失败", "error");
    } finally {
      busy = false;
      render();
    }
  }

  async function markAllRead() {
    if (busy || unreadCount <= 0) return;
    busy = true;
    try {
      await api("/api/work-orders/notifications/read-all", { method: "POST", body: {}, csrf: true });
      toast("全部可见通知已标记为已读", "success");
      await load(false);
    } catch (err) {
      toast(err.message || "全部标记已读失败", "error");
    } finally {
      busy = false;
      render();
    }
  }

  body.addEventListener("click", async (event) => {
    if (event.target.closest("[data-notify-retry]")) {
      await load(true);
      return;
    }
    const readButton = event.target.closest("[data-notify-read]");
    if (readButton) await markRead(readButton.dataset.notifyRead);
  });
  footer.addEventListener("click", async (event) => {
    if (event.target.closest("[data-notify-close]")) {
      modal.close();
      return;
    }
    if (event.target.closest('[data-notify-action="read-all"]')) await markAllRead();
  });
  render();
  load(false);
}
