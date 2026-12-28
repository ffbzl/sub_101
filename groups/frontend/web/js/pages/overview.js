import { api } from "../api.js";
import { scoreThresholdChart, outcomeDonut } from "../charts.js";
import { icon } from "../icons.js";
import { emptyState, renderEventTable } from "../ui.js";
import {
  escapeHtml,
  formatPercent,
  formatShortDateTime,
  greetingForHour,
  predictionPoints,
  summarizeEvents,
  todayLabel,
} from "../utils.js";

function loadingBlock() {
  return `<div class="skeleton skeleton-ribbon"></div>
    <div class="kpi-grid">${Array.from({ length: 4 }, () => `<div class="skeleton skeleton-kpi"></div>`).join("")}</div>
    <div class="dashboard-grid"><div class="skeleton skeleton-chart"></div><div class="skeleton skeleton-chart"></div></div>
    <div class="dashboard-lower"><div class="skeleton skeleton-table"></div><div class="skeleton skeleton-table"></div></div>`;
}

function kpiCard({ iconName, tone, label, value, meta, metaTone = "" }) {
  return `<article class="kpi-card kpi-${tone}">
    <span class="kpi-icon">${icon(iconName, { size: 19 })}</span>
    <div class="kpi-body">
      <span class="kpi-label">${escapeHtml(label)}</span>
      <strong class="kpi-value">${escapeHtml(value)}</strong>
      <span class="kpi-meta ${metaTone}">${escapeHtml(meta)}</span>
    </div>
  </article>`;
}

function legendRow(label, value, colorClass) {
  return `<div class="outcome-row"><span class="name"><i class="swatch ${colorClass}"></i>${escapeHtml(label)}</span><strong>${escapeHtml(value)}</strong></div>`;
}

export async function mountOverview(container, ctx) {
  let disposed = false;
  let pollTimer = null;
  let state = {
    loading: true,
    models: [],
    status: null,
    events: [],
    errors: [],
    fetchedAt: null,
  };
  const canTraining = ctx.can("models.training.read");
  const canControl = ctx.can("acquisition.control");

  container.innerHTML = `
    <section class="page-heading">
      <div>
        <p class="eyebrow">MONITORING OVERVIEW</p>
        <h1>${escapeHtml(greetingForHour())}，${escapeHtml(ctx.user.name)}</h1>
        <p class="page-subtitle">这是实验室设备当前的运行切面。所有异常判定与分数均来自模型模块原始输出。</p>
      </div>
      <div class="page-actions">
        <span class="last-updated" id="overview-updated">正在读取…</span>
        <button type="button" class="btn btn-secondary" data-action="refresh-overview">${icon("refresh", { size: 16 })}刷新数据</button>
      </div>
    </section>
    <div id="overview-content">${loadingBlock()}</div>`;
  const content = container.querySelector("#overview-content");
  const updatedEl = container.querySelector("#overview-updated");

  async function loadData() {
    const results = await Promise.allSettled([
      api("/api/models"),
      api("/api/acquisition/status"),
      api("/api/acquisition/history?limit=200"),
    ]);
    if (disposed) return;
    const errors = [];
    let models = state.models;
    let status = state.status;
    let events = state.events;
    if (results[0].status === "fulfilled") models = results[0].value.models || [];
    else errors.push({ source: "模型模块", message: results[0].reason?.message || "无法读取模型列表" });
    if (results[1].status === "fulfilled") status = results[1].value.status || null;
    else errors.push({ source: "数据获取进程", message: results[1].reason?.message || "无法读取采样状态" });
    if (results[2].status === "fulfilled") events = results[2].value.events || [];
    else errors.push({ source: "事件历史", message: results[2].reason?.message || "无法读取监测事件" });
    state = {
      loading: false,
      models,
      status,
      events,
      errors,
      fetchedAt: new Date(),
    };
    render();
  }

  function render() {
    const { models, status, events, errors, fetchedAt } = state;
    const processes = ctx.getServices() || [];
    const runningProcesses = processes.filter((item) => item.state === "running").length;
    const starting = processes.some((item) => item.state === "starting");
    const activeModels = models.filter((model) => model.status === "active");
    const trainingModels = models.filter((model) => model.status === "training");
    const missingArtifacts = activeModels.filter((model) => !(model.available_versions || []).length).length;
    const summary = summarizeEvents(events);
    const points = predictionPoints(events).slice(-60);
    const streams = Array.isArray(status?.streams) ? status.streams : [];
    const paused = Boolean(status?.paused);
    const interval = status?.interval_seconds;
    const latestTimestamp = events.length ? formatShortDateTime(events[events.length - 1].occurred_at) : "";
    updatedEl.textContent = fetchedAt ? `上次更新 ${formatShortDateTime(fetchedAt)}` : "";
    if (status?.target_stream_id) {
      updatedEl.title = `当前目标流：${status.target_stream_id}`;
    }

    let ribbonState = { tone: "live", title: "模型与数据管道已就绪", copy: "" };
    if (starting) {
      ribbonState = { tone: "starting", title: "后台服务正在启动…", copy: "模型模块与数据获取进程就绪后，这里会自动刷新。" };
    } else if (runningProcesses >= 2) {
      ribbonState = {
        tone: "live",
        title: "模型与数据管道已就绪",
        copy: streams.length
          ? `${streams.length} 条数据流正在按间隔送入样本；${paused ? "自动输入当前已暂停" : "自动采样运行中"}。`
          : "尚无活动数据流。前往“数据接入”选择数据配置，启动第一条设备输入流。",
      };
    } else if (runningProcesses === 1) {
      ribbonState = { tone: "warning", title: "部分后台服务正在运行", copy: "请在侧栏“后台服务”中启动缺失进程，恢复完整数据管道。" };
    } else if (!errors.length && !state.loading && fetchedAt) {
      ribbonState = { tone: "error", title: "后台服务未就绪", copy: "模型与数据获取进程当前不可用。请打开“后台服务”启动，或查看本机日志。" };
    }

    const errorsHtml = errors.length
      ? `<div class="callout callout-warning overview-warning">
          <span class="callout-icon">${icon("alert", { size: 17 })}</span>
          <div><strong>部分数据暂不可用，页面仍在自动重试。</strong><span>${errors.map((item) => `${escapeHtml(item.source)}：${escapeHtml(item.message)}`).join("；")}</span></div>
          ${ctx.can("system.manage") ? `<button type="button" class="btn btn-sm btn-secondary" data-action="open-services">${icon("server", { size: 15 })}管理后台服务</button>` : ""}
        </div>`
      : "";

    const chartMarkup = points.length
      ? `<div class="chart-wrap">${scoreThresholdChart(points, { height: 286 })}</div>
          <div class="chart-legend">
            <span class="legend-item"><i class="legend-line solid"></i>异常分数（原始输出）</span>
            <span class="legend-item"><i class="legend-line dashed"></i>当时的判定阈值</span>
            <span class="legend-item"><i class="legend-dot normal"></i>模型判常</span>
            <span class="legend-item"><i class="legend-dot anomaly"></i>模型判异</span>
          </div>`
      : emptyState({
          iconName: "activity",
          title: "等待模型给出第一份预测",
          text: "新签名会先进入训练期。管理员确认样本充分并转正后，原始异常分数与当时阈值会在这里叠加呈现。",
          actionHtml: canControl ? `<a class="btn btn-secondary btn-sm" href="#/acquisition">${icon("plug", { size: 15 })}前往数据接入</a>` : "",
        });

    const outcomeMarkup =
      summary.total > 0
        ? `<div class="outcome-layout">
            <div class="donut-box">${outcomeDonut(summary)}</div>
            <div class="outcome-list">
              ${legendRow("模型判常", String(summary.normal), "swatch-normal")}
              ${legendRow("模型判异", String(summary.anomaly), "swatch-anomaly")}
              ${legendRow("训练接收", String(summary.training), "swatch-training")}
              ${legendRow("调用失败", String(summary.errors), "swatch-error")}
            </div>
          </div>
          <p class="panel-footnote">只统计数据获取进程最近保存的事件。训练接收与调用失败不计入模型正常判定。</p>`
        : emptyState({
            iconName: "chart",
            title: "还没有可汇总的事件",
            text: "样本送入模型后，这里会按训练接收、模型判常、模型判异与调用失败四种结果统计。",
          });

    const recentMarkup = events.length
      ? renderEventTable(events.slice(-8).reverse(), { compact: true })
      : emptyState({
          iconName: "activity",
          title: "尚无监测事件",
          text: canControl ? "在“数据接入”启动设备输入流后，事件会实时出现在这里。" : "管理员启动设备输入流后，监测事件会出现在这里。",
          actionHtml: canControl ? `<a class="btn btn-secondary btn-sm" href="#/acquisition">${icon("plus", { size: 15 })}启动数据输入</a>` : "",
        });

    const streamsMarkup = streams.length
      ? `<div class="stream-snapshot">
          ${streams
            .map(
              (stream) => `<div class="stream-snap">
                <div class="stream-snap-head">
                  <div><strong>${escapeHtml(stream.display_name || stream.profile_id)}</strong><span>${escapeHtml(stream.signature)}</span></div>
                  <span class="badge ${paused ? "badge-warning" : "badge-success"}">${paused ? "已暂停" : "采样中"}</span>
                </div>
                <div class="stream-snap-meta">
                  <span>已送 <b>${escapeHtml(stream.events_sent)}</b> 条</span>
                  <span>异常候选 <b>${escapeHtml(stream.anomaly_injections)}</b></span>
                  <span>失败 <b class="${stream.model_errors ? "text-danger" : ""}">${escapeHtml(stream.model_errors)}</b></span>
                </div>
              </div>`,
            )
            .join("")}
        </div>
        <a class="panel-link" href="#/acquisition">查看数据接入 ${icon("arrowRight", { size: 14 })}</a>`
      : emptyState({
          iconName: "plug",
          title: "没有活动数据流",
          text: canControl ? "选择预保存数据配置，启动您的第一条设备输入流。" : "当前没有活动数据流。",
          actionHtml: canControl ? `<a class="btn btn-primary btn-sm" href="#/acquisition">${icon("plus", { size: 15 })}配置数据接入</a>` : "",
        });

    content.innerHTML = `
      ${errorsHtml}
      <div class="status-ribbon ribbon-${ribbonState.tone}">
        <div class="ribbon-main">
          <span class="ribbon-pulse"></span>
          <div><h2>${escapeHtml(ribbonState.title)}</h2><p>${escapeHtml(ribbonState.copy)}</p></div>
        </div>
        <div class="ribbon-facts">
          <div><span>活动数据流</span><strong>${streams.length}</strong></div>
          <div><span>输入间隔</span><strong>${interval === undefined ? "—" : `${Number(interval).toFixed(2)}s`}</strong></div>
          ${canTraining ? `<div><span>待转正模型</span><strong>${trainingModels.length}</strong></div>` : `<div><span>已记录事件</span><strong>${summary.total}</strong></div>`}
          <div><span>模型判异</span><strong class="${summary.anomaly ? "fact-anomaly" : ""}">${summary.anomaly}</strong></div>
        </div>
      </div>

      <div class="kpi-grid">
        ${kpiCard({
          iconName: "chip",
          tone: "teal",
          label: "运行中模型",
          value: String(activeModels.length),
          meta:
            missingArtifacts > 0
              ? `其中 ${missingArtifacts} 个缺少可用成果`
              : canTraining
                ? trainingModels.length
                  ? `另有 ${trainingModels.length} 个模型处于训练期`
                  : activeModels.length
                    ? "全部模型均已转正"
                    : "尚无已登记的设备模型"
                : "仅展示已激活且有成果的模型",
          metaTone: missingArtifacts > 0 ? "text-danger" : "",
        })}
        ${kpiCard({
          iconName: "plug",
          tone: "blue",
          label: "活动数据流",
          value: String(streams.length),
          meta: !streams.length ? "等待在数据接入中创建" : paused ? "自动输入已暂停" : `目标流 ${status.target_stream_id || "—"}`,
        })}
        ${kpiCard({
          iconName: "activity",
          tone: "amber",
          label: "已记录监测事件",
          value: String(summary.total),
          meta: `预测 ${summary.predictions} · 训练 ${summary.training} · 失败 ${summary.errors}`,
        })}
        ${kpiCard({
          iconName: "zap",
          tone: "coral",
          label: "模型判异事件",
          value: String(summary.anomaly),
          meta: summary.predictions
            ? `占全部原始预测 ${formatPercent(summary.anomaly / summary.predictions)}${latestTimestamp ? ` · 最近事件 ${latestTimestamp}` : ""}`
            : "尚无原始预测结果",
        })}
      </div>

      <div class="dashboard-grid">
        <section class="panel chart-panel">
          <header class="panel-head">
            <div><p class="panel-kicker">SCORE × THRESHOLD</p><h2 class="panel-title">异常分数 × 决策阈值</h2></div>
            <span class="panel-chip">${points.length ? `最近 ${points.length} 条原始预测` : "原始预测"}</span>
          </header>
          <p class="panel-subtitle">分数越高越异常，不是概率；是否判异以模型返回的 <code>is_anomaly</code> 为准，阈值线会随版本变化。</p>
          ${chartMarkup}
        </section>
        <section class="panel outcome-panel">
          <header class="panel-head">
            <div><p class="panel-kicker">OUTCOME MIX</p><h2 class="panel-title">事件结果构成</h2></div>
          </header>
          <p class="panel-subtitle">最近 ${summary.total} 条已记录事件的原始结果分布。</p>
          ${outcomeMarkup}
        </section>
      </div>

      <div class="dashboard-lower">
        <section class="panel">
          <header class="panel-head">
            <div><p class="panel-kicker">RECENT EVENTS</p><h2 class="panel-title">最近监测事件</h2></div>
            <a class="panel-link" href="#/analytics">查看监测分析 ${icon("arrowRight", { size: 14 })}</a>
          </header>
          ${recentMarkup}
        </section>
        <section class="panel">
          <header class="panel-head">
            <div><p class="panel-kicker">ACTIVE STREAMS</p><h2 class="panel-title">数据流快照</h2></div>
            <span class="panel-chip">${streams.length} 条</span>
          </header>
          ${streamsMarkup}
        </section>
      </div>`;
  }

  function onClick(event) {
    const actionButton = event.target.closest("[data-action]");
    if (!actionButton) return;
    if (actionButton.dataset.action === "refresh-overview") {
      actionButton.disabled = true;
      loadData().finally(() => {
        if (!disposed) actionButton.disabled = false;
      });
    } else if (actionButton.dataset.action === "open-services") {
      ctx.openServicesModal();
    }
  }

  function onServicesChanged() {
    if (!disposed) loadData();
  }

  function onServicesUpdated() {
    if (disposed) return;
    if (state.errors.length) loadData();
    else render();
  }

  container.addEventListener("click", onClick);
  document.addEventListener("lab:services-changed", onServicesChanged);
  window.addEventListener("lab:services-updated", onServicesUpdated);
  ctx.setRefresh(() => loadData());
  await loadData();
  pollTimer = setInterval(() => {
    if (!disposed && !document.hidden && !document.querySelector(".modal-overlay")) loadData();
  }, 3000);

  return () => {
    disposed = true;
    if (pollTimer) clearInterval(pollTimer);
    container.removeEventListener("click", onClick);
    document.removeEventListener("lab:services-changed", onServicesChanged);
    window.removeEventListener("lab:services-updated", onServicesUpdated);
  };
}
