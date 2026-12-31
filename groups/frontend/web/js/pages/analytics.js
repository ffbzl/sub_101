import { api } from "../api.js";
import { outcomeDonut, scoreHistogram, scoreThresholdChart } from "../charts.js";
import { icon } from "../icons.js";
import { handleModelFeedbackClick, modelFeedbackActions } from "../model_feedback.js";
import { emptyState, renderEventTable, toast } from "../ui.js";
import {
  downloadText,
  escapeHtml,
  eventsToCsv,
  firstPrediction,
  formatPercent,
  formatShortDateTime,
  predictionPoints,
  summarizeEvents,
} from "../utils.js";

function optionList(options, selected) {
  return options
    .map(
      (option) =>
        `<option value="${escapeHtml(option.value)}" ${String(option.value) === String(selected) ? "selected" : ""}>${escapeHtml(option.label)}</option>`,
    )
    .join("");
}

function outcomeMatches(event, filter) {
  const prediction = firstPrediction(event);
  const error = !event.ok || event.outcome_kind === "error";
  if (filter === "anomaly") return !error && event.outcome_kind === "prediction" && prediction?.is_anomaly === true;
  if (filter === "normal") return !error && event.outcome_kind === "prediction" && prediction?.is_anomaly === false;
  if (filter === "training") return !error && event.outcome_kind === "training";
  if (filter === "error") return error;
  return true;
}

function matrixFor(events) {
  const rows = {
    normal: { normal: 0, anomaly: 0, training: 0, error: 0, total: 0 },
    anomaly: { normal: 0, anomaly: 0, training: 0, error: 0, total: 0 },
  };
  for (const event of events) {
    const row = rows[event.input_kind === "anomaly" ? "anomaly" : "normal"];
    const error = !event.ok || event.outcome_kind === "error";
    const prediction = firstPrediction(event);
    let key = "error";
    if (!error && event.outcome_kind === "training") key = "training";
    else if (!error && event.outcome_kind === "prediction" && prediction) {
      key = prediction.is_anomaly ? "anomaly" : "normal";
    }
    row[key] += 1;
    row.total += 1;
  }
  return rows;
}

function analyticsSkeleton() {
  return `<div class="analytics-kpis">${Array.from({ length: 4 }, () => `<div class="skeleton skeleton-kpi-sm"></div>`).join("")}</div>
    <div class="analytics-charts"><div class="skeleton skeleton-chart"></div><div class="skeleton skeleton-chart"></div></div>
    <div class="analytics-secondary"><div class="skeleton skeleton-chart-sm"></div><div class="skeleton skeleton-chart-sm"></div></div>
    <div class="skeleton skeleton-table"></div>`;
}

export async function mountAnalytics(container, ctx) {
  let disposed = false;
  let pollTimer = null;
  const canTrainingAnomaly = ctx.can("models.training_anomaly");
  const canFineTune = ctx.can("models.fine_tune");
  const canGiveFeedback = canTrainingAnomaly || canFineTune;
  const state = {
    events: [],
    loading: true,
    error: null,
    fetchedAt: null,
    filters: { signature: "all", input: "all", outcome: "all", range: "120" },
  };

  function filteredEvents() {
    const signatures = new Set(state.events.map((event) => event.signature));
    if (state.filters.signature !== "all" && !signatures.has(state.filters.signature)) {
      state.filters.signature = "all";
    }
    let list = [...state.events].sort((a, b) => a.event_id - b.event_id);
    if (state.filters.signature !== "all") list = list.filter((event) => event.signature === state.filters.signature);
    if (state.filters.input !== "all") list = list.filter((event) => event.input_kind === state.filters.input);
    if (state.filters.outcome !== "all") list = list.filter((event) => outcomeMatches(event, state.filters.outcome));
    const range = Number(state.filters.range);
    if (Number.isFinite(range) && range > 0) list = list.slice(-range);
    return list;
  }

  function pageHtml() {
    const loaded = !state.loading || state.fetchedAt;
    const header = `<section class="page-heading">
      <div>
        <p class="eyebrow">SIGNAL ANALYSIS</p>
        <h1>监测分析</h1>
        <p class="page-subtitle">在同一条时间线上对照异常分数、当时阈值、输入来源与模型版本；本页展示模型原始结果，健康度与告警请见“工单与维修”。</p>
      </div>
      <div class="page-actions">
        <span class="last-updated">${state.fetchedAt ? `上次更新 ${escapeHtml(formatShortDateTime(state.fetchedAt))}` : "正在读取…"}</span>
        <button type="button" class="btn btn-secondary" data-action="refresh-analytics">${icon("refresh", { size: 16 })}刷新事件</button>
      </div>
    </section>`;
    const errorHtml = state.error
      ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>事件历史暂不可用${state.events.length ? "，下方为上一次读取结果" : ""}</strong><span>${escapeHtml(state.error)}</span></div>${ctx.can("system.manage") ? `<button type="button" class="btn btn-sm btn-secondary" data-action="open-services">${icon("server", { size: 14 })}管理后台服务</button>` : ""}</div>`
      : "";
    if (!loaded) {
      return `${header}<div id="analytics-content">${analyticsSkeleton()}</div>`;
    }
    if (!state.events.length) {
      return `${header}${errorHtml}<section class="panel">${emptyState({
        iconName: "chart",
        title: "还没有可分析的监测事件",
        text: "在“数据接入”启动设备输入流后，正常样本、异常候选、模型判定与调用错误都会进入事件历史。",
        actionHtml: ctx.can("acquisition.control") ? `<a class="btn btn-primary btn-sm" href="#/acquisition">${icon("plug", { size: 15 })}前往数据接入</a>` : "",
      })}</section>`;
    }
    const filtered = filteredEvents();
    const signatures = [...new Set(state.events.map((event) => event.signature))].sort((a, b) => a.localeCompare(b, "zh-CN"));
    const summary = summarizeEvents(filtered);
    const points = predictionPoints(filtered);
    const matrix = matrixFor(filtered);
    const legend = `<div class="chart-legend">
      <span class="legend-item"><i class="legend-line solid"></i>异常分数（原始输出）</span>
      <span class="legend-item"><i class="legend-line dashed"></i>当时的判定阈值</span>
      <span class="legend-item"><i class="legend-dot normal"></i>模型判常</span>
      <span class="legend-item"><i class="legend-dot anomaly"></i>模型判异</span>
    </div>`;
    const scoreChart = points.length
      ? `<div class="chart-wrap">${scoreThresholdChart(points, { height: 320 })}</div>${legend}`
      : emptyState({
          iconName: "activity",
          title: "当前筛选下没有原始预测",
          text: "训练接收或调用失败不会产生异常分数；请调整输入、判定筛选或等待模型转正。",
        });
    const donut = summary.total
      ? `<div class="outcome-layout">
          <div class="donut-box">${outcomeDonut(summary, { size: 178 })}</div>
          <div class="outcome-list">
            <div class="outcome-row"><span class="name"><i class="swatch swatch-normal"></i>模型判常</span><strong>${summary.normal}</strong></div>
            <div class="outcome-row"><span class="name"><i class="swatch swatch-anomaly"></i>模型判异</span><strong>${summary.anomaly}</strong></div>
            <div class="outcome-row"><span class="name"><i class="swatch swatch-training"></i>训练接收</span><strong>${summary.training}</strong></div>
            <div class="outcome-row"><span class="name"><i class="swatch swatch-error"></i>调用失败</span><strong>${summary.errors}</strong></div>
          </div>
        </div>
        <p class="panel-footnote">判异率按原始预测事件计算：${summary.predictions ? formatPercent(summary.anomaly / summary.predictions) : "—"}（${summary.anomaly} / ${summary.predictions}）。这是描述性统计，不是检出率或误报率评估。</p>`
      : emptyState({ iconName: "chart", title: "当前筛选下没有事件" });
    const histogram = points.length
      ? `<div class="chart-wrap">${scoreHistogram(points, { bins: 10, height: 238 })}</div>
          <div class="chart-legend"><span class="legend-item"><i class="legend-block normal"></i>模型判常</span><span class="legend-item"><i class="legend-block anomaly"></i>模型判异</span><span class="legend-item">横轴为 original anomaly_score</span></div>`
      : emptyState({ iconName: "chart", title: "暂无分数可分布", text: "至少需要一条模型返回的原始预测。" });
    const matrixRows = [
      ["normal", "正常样本"],
      ["anomaly", "异常候选"],
    ]
      .map(
        ([key, label]) => `<tr>
          <th scope="row">${escapeHtml(label)}<small>${matrix[key].total} 条</small></th>
          <td class="matrix-cell matrix-normal">${matrix[key].normal}</td>
          <td class="matrix-cell matrix-anomaly">${matrix[key].anomaly}</td>
          <td class="matrix-cell matrix-training">${matrix[key].training}</td>
          <td class="matrix-cell matrix-error">${matrix[key].error}</td>
        </tr>`,
      )
      .join("");
    const matrixHtml = `<div class="table-wrap matrix-wrap"><table class="data-table matrix-table">
      <thead><tr><th>输入候选</th><th>模型判常</th><th>模型判异</th><th>训练接收</th><th>调用失败</th></tr></thead>
      <tbody>${matrixRows}</tbody>
    </table></div>
    <p class="panel-footnote">“异常候选”是数据获取层的输入来源，不等同于模型判异；训练接收不计入正常。</p>`;
    const table = renderEventTable([...filtered].sort((a, b) => b.event_id - a.event_id), {
      compact: false,
      renderActions: canGiveFeedback
        ? (event) => modelFeedbackActions(event, { canTrainingAnomaly, canFineTune })
        : null,
      actionHeader: "模型反馈",
    });
    return `${header}
      ${errorHtml}
      <section class="panel filter-bar" aria-label="事件筛选">
        <div class="filter-field"><label for="filter-signature" class="field-label">设备签名</label><select id="filter-signature" class="field-input field-input-sm" data-filter="signature">${optionList([{ value: "all", label: `全部设备（${signatures.length}）` }, ...signatures.map((signature) => ({ value: signature, label: signature }))], state.filters.signature)}</select></div>
        <div class="filter-field"><label for="filter-input" class="field-label">输入来源</label><select id="filter-input" class="field-input field-input-sm" data-filter="input">${optionList([{ value: "all", label: "全部输入" }, { value: "normal", label: "正常样本" }, { value: "anomaly", label: "异常候选" }], state.filters.input)}</select></div>
        <div class="filter-field"><label for="filter-outcome" class="field-label">判定结果</label><select id="filter-outcome" class="field-input field-input-sm" data-filter="outcome">${optionList([{ value: "all", label: "全部结果" }, { value: "anomaly", label: "模型判异" }, { value: "normal", label: "模型判常" }, { value: "training", label: "训练接收" }, { value: "error", label: "调用失败" }], state.filters.outcome)}</select></div>
        <div class="filter-field"><label for="filter-range" class="field-label">时间线范围</label><select id="filter-range" class="field-input field-input-sm" data-filter="range">${optionList([{ value: "30", label: "最近 30 条事件" }, { value: "60", label: "最近 60 条事件" }, { value: "120", label: "最近 120 条事件" }, { value: "200", label: "全部最多 200 条" }], state.filters.range)}</select></div>
        <div class="filter-actions"><span class="filter-count">显示 <strong>${filtered.length}</strong> / ${state.events.length} 条事件</span><button type="button" class="btn btn-secondary btn-sm" data-action="export-csv" ${filtered.length ? "" : "disabled"}>${icon("download", { size: 15 })}导出 CSV</button></div>
      </section>
      <div class="analytics-kpis">
        <div class="mini-stat"><span>模型判异</span><strong class="tone-danger">${summary.anomaly}</strong><small>原始 is_anomaly = true</small></div>
        <div class="mini-stat"><span>模型判常</span><strong class="tone-success">${summary.normal}</strong><small>原始 is_anomaly = false</small></div>
        <div class="mini-stat"><span>训练接收</span><strong class="tone-warning">${summary.training}</strong><small>未产生预测结果</small></div>
        <div class="mini-stat"><span>调用失败</span><strong class="${summary.errors ? "tone-danger" : ""}">${summary.errors}</strong><small>不当作正常样本</small></div>
      </div>
      <div class="analytics-charts">
        <section class="panel chart-panel">
          <header class="panel-head"><div><p class="panel-kicker">SCORE × THRESHOLD</p><h2 class="panel-title">异常分数 × 当时阈值</h2></div><span class="panel-chip">${points.length} 条原始预测</span></header>
          <p class="panel-subtitle">每个点是一次样本的原始 <code>anomaly_score</code>；虚线连接当时版本的阈值，切换版本时会随之变化。</p>
          ${scoreChart}
        </section>
        <section class="panel outcome-panel">
          <header class="panel-head"><div><p class="panel-kicker">OUTCOME MIX</p><h2 class="panel-title">结果构成</h2></div><span class="panel-chip">${summary.total} 条事件</span></header>
          <p class="panel-subtitle">区分四种互斥结果；调用失败保留为失败。</p>
          ${donut}
        </section>
      </div>
      <div class="analytics-secondary">
        <section class="panel">
          <header class="panel-head"><div><p class="panel-kicker">SCORE DISTRIBUTION</p><h2 class="panel-title">异常分数分布</h2></div></header>
          <p class="panel-subtitle">按原始分数分箱堆叠，观察判异点落在分布的哪些位置。</p>
          ${histogram}
        </section>
        <section class="panel">
          <header class="panel-head"><div><p class="panel-kicker">INPUT × OUTCOME</p><h2 class="panel-title">输入候选 × 原始判定</h2></div></header>
          <p class="panel-subtitle">把“送进来了什么”和“模型返回了什么”交叉核对。</p>
          ${matrixHtml}
        </section>
      </div>
      <section class="panel analysis-table-panel">
        <header class="panel-head"><div><p class="panel-kicker">EVENT LEDGER</p><h2 class="panel-title">事件明细</h2></div><span class="panel-chip">${filtered.length} 条</span></header>
        ${table}
        ${canGiveFeedback ? `<p class="panel-footnote">模型反馈仅由管理员提交：训练回执可“报告训练期异常”（模型级声明，不选择或标记具体样本；报告后转正拟合按训练例含异常值处理，未报告按训练例纯正常值处理），预测可按真实情况提交“正常值报错”（false_positive）或“异常漏报”（false_negative）。预测反馈只调整阈值并保存一个新版本。</p>` : ""}
      </section>`;
  }

  function render() {
    container.innerHTML = pageHtml();
  }

  async function loadData() {
    try {
      const response = await api("/api/acquisition/history?limit=200");
      if (disposed) return;
      state.events = response.events || [];
      state.error = null;
      state.loading = false;
      state.fetchedAt = new Date();
    } catch (error) {
      if (disposed) return;
      state.error = error.message || "无法读取事件历史";
      state.loading = false;
    }
    render();
  }

  function exportCsv() {
    const events = filteredEvents();
    if (!events.length) {
      toast("当前筛选下没有可导出的事件", "info");
      return;
    }
    const stamp = new Date().toISOString().replace(/[-:]/g, "").slice(0, 15);
    downloadText(`lab-monitor-events-${stamp}.csv`, eventsToCsv(events), "text/csv;charset=utf-8");
    toast(`已导出 ${events.length} 条事件`, "success");
  }

  async function onClick(event) {
    if (await handleModelFeedbackClick(event, ctx, { onChanged: loadData })) return;
    const button = event.target.closest("[data-action]");
    if (!button) return;
    if (button.dataset.action === "refresh-analytics") loadData();
    else if (button.dataset.action === "export-csv") exportCsv();
    else if (button.dataset.action === "open-services") ctx.openServicesModal();
  }

  function onChange(event) {
    const field = event.target.closest("[data-filter]");
    if (!field) return;
    state.filters[field.dataset.filter] = field.value;
    render();
  }

  function onServicesChanged() {
    if (!disposed) loadData();
  }

  container.addEventListener("click", onClick);
  container.addEventListener("change", onChange);
  document.addEventListener("lab:services-changed", onServicesChanged);
  ctx.setRefresh(loadData);
  render();
  await loadData();
  pollTimer = setInterval(() => {
    if (!disposed && !document.hidden && !document.querySelector(".modal-overlay")) loadData();
  }, 4000);

  return () => {
    disposed = true;
    if (pollTimer) clearInterval(pollTimer);
    container.removeEventListener("click", onClick);
    container.removeEventListener("change", onChange);
    document.removeEventListener("lab:services-changed", onServicesChanged);
  };
}
