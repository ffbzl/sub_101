import { api } from "../api.js";
import { icon } from "../icons.js";
import { actionDialog, emptyState, toast } from "../ui.js";
import {
  escapeHtml,
  formatDateTime,
  formatNumber,
  formatPercent,
  formatRemainingSeconds,
  formatScore,
  modelStatusInfo,
  promotionModeLabel,
} from "../utils.js";

function metricTile(label, value, extraClass = "") {
  return `<div class="metric-tile"><span>${escapeHtml(label)}</span><strong class="${extraClass}">${escapeHtml(value)}</strong></div>`;
}

function fitModeLabel(mode) {
  if (mode === "pure_normal") return "训练例为纯正常值";
  if (mode === "contains_anomalies") return "训练例中有异常值";
  return "旧版成果（含异常值假设）";
}

function detailSkeleton() {
  return `<div class="detail-skeleton">
    <div class="skeleton" style="width:38%;height:14px"></div>
    <div class="skeleton" style="width:72%;height:30px;margin-top:14px"></div>
    <div class="skeleton" style="width:48%;height:14px;margin-top:12px"></div>
    <div class="skeleton" style="height:86px;margin-top:28px"></div>
    <div class="skeleton" style="height:170px;margin-top:22px"></div>
  </div>`;
}

export async function mountModels(container, ctx) {
  let disposed = false;
  let pollTimer = null;
  const canTraining = ctx.can("models.training.read");
  const canPromote = ctx.can("models.promote");
  const canReadapt = ctx.can("models.readapt");
  const canFallback = ctx.can("models.fallback");
  const canTrainingAnomaly = ctx.can("models.training_anomaly");
  const canFineTune = ctx.can("models.fine_tune");
  const state = {
    models: [],
    selected: null,
    detail: null,
    filter: canTraining ? "all" : "active",
    search: "",
    notice: null,
  };

  container.innerHTML = `
    <section class="page-heading">
      <div>
        <p class="eyebrow">MODELS &amp; THRESHOLDS</p>
        <h1>模型管理</h1>
        <p class="page-subtitle">查看设备-模型表、报告训练期设备异常、转正或等待训练模型自动转正、基于最新滑动训练集再适应（重新训练），或在现存成果之间切换；管理员可通过事件反馈微调阈值。</p>
      </div>
      <div class="page-actions">
        <button type="button" class="btn btn-secondary" data-action="refresh-models">${icon("refresh", { size: 16 })}刷新模型</button>
      </div>
    </section>
    ${!canTraining ? `<div class="callout callout-info readonly-banner"><span class="callout-icon">${icon("lock", { size: 17 })}</span><div><strong>只读视图 · 维修人员</strong><span>当前身份仅可查看运行中模型与现存成果，不能查看训练中模型，也不能执行转正、异常声明、反馈微调、再适应或回退操作。</span></div></div>` : ""}
    <div id="models-notice"></div>
    <div class="models-layout">
      <aside class="panel model-browser">
        <header class="browser-head">
          <div><p class="panel-kicker">DEVICE → MODEL</p><h2 class="panel-title">模型清单</h2></div>
          <span class="panel-chip" id="model-count">0</span>
        </header>
        <div class="search-box">
          ${icon("search", { size: 17 })}
          <input id="model-search" type="search" placeholder="搜索设备签名" aria-label="搜索设备签名" autocomplete="off">
        </div>
        <div class="filter-tabs" id="model-filters" role="group" aria-label="按模型状态筛选"></div>
        <div class="model-list" id="model-list"></div>
      </aside>
      <section class="model-detail" id="model-detail"></section>
    </div>`;

  const noticeEl = container.querySelector("#models-notice");
  const countEl = container.querySelector("#model-count");
  const filterEl = container.querySelector("#model-filters");
  const listEl = container.querySelector("#model-list");
  const detailEl = container.querySelector("#model-detail");
  const searchEl = container.querySelector("#model-search");

  function filters() {
    return canTraining
      ? [
          { id: "all", label: "全部" },
          { id: "active", label: "运行中" },
          { id: "training", label: "训练中" },
        ]
      : [{ id: "active", label: "运行中" }];
  }

  function visibleModels() {
    const keyword = state.search.trim().toLowerCase();
    return state.models.filter((model) => {
      if (state.filter !== "all" && model.status !== state.filter) return false;
      return !keyword || String(model.signature).toLowerCase().includes(keyword);
    });
  }

  function ensureSelection() {
    const visible = visibleModels();
    if (!state.selected || !visible.some((model) => model.signature === state.selected)) {
      const next = visible[0]?.signature || null;
      if (next !== state.selected) {
        state.selected = next;
        state.detail = null;
        return true;
      }
    }
    return false;
  }

  function renderNotice() {
    noticeEl.innerHTML = state.notice
      ? `<div class="callout callout-warning">
          <span class="callout-icon">${icon("alert", { size: 17 })}</span>
          <div><strong>模型信息暂不可用</strong><span>${escapeHtml(state.notice)}</span></div>
          <button type="button" class="btn btn-sm btn-secondary" data-action="refresh-models">${icon("refresh", { size: 14 })}重试</button>
        </div>`
      : "";
  }

  function renderFilters() {
    filterEl.innerHTML = filters()
      .map(
        (item) => `<button type="button" class="filter-tab ${state.filter === item.id ? "is-active" : ""}" data-model-filter="${item.id}" aria-pressed="${state.filter === item.id}">${escapeHtml(item.label)}</button>`,
      )
      .join("");
  }

  function renderList() {
    const visible = visibleModels();
    countEl.textContent = visible.length === state.models.length ? String(visible.length) : `${visible.length} / ${state.models.length}`;
    if (!visible.length) {
      listEl.innerHTML = state.models.length
        ? emptyState({ iconName: "search", title: "没有符合条件的模型", text: "换一个状态筛选，或清空搜索词再试。" })
        : emptyState({
            iconName: "chip",
            title: state.notice ? "无法读取模型清单" : "暂无设备-模型",
            text: state.notice
              ? "模型模块进程就绪后会自动显示这里的条目。"
              : canTraining
                ? "在“数据接入”启动一个设备签名后，模型模块会自动登记训练中模型。"
                : "目前没有运行中的模型。",
            actionHtml: canTraining ? `<a class="btn btn-secondary btn-sm" href="#/acquisition">${icon("plug", { size: 15 })}前往数据接入</a>` : "",
          });
      return;
    }
    listEl.innerHTML = visible
      .map((model) => {
        const info = modelStatusInfo(model.status);
        const meta =
          model.status === "training"
            ? `${model.training_samples} 个样本${model.feature_dim ? ` · ${model.feature_dim} 维` : ""}`
            : `v${model.active_version ?? "—"} · 阈值 ${formatScore(model.threshold)}`;
        return `<button type="button" class="model-card ${state.selected === model.signature ? "is-active" : ""}" data-select-signature="${escapeHtml(model.signature)}" aria-pressed="${state.selected === model.signature}">
          <span class="model-card-top">
            <span class="model-glyph">${icon("chip", { size: 16 })}</span>
            <span class="badge badge-${info.tone}">${escapeHtml(info.label)}</span>
          </span>
          <strong class="model-sig">${escapeHtml(model.signature)}</strong>
          <span class="model-card-meta"><span>${escapeHtml(meta)}</span><span>${icon("chevronRight", { size: 14 })}</span></span>
        </button>`;
      })
      .join("");
  }

  function renderDetail() {
    const detail = state.detail;
    if (!state.selected) {
      detailEl.innerHTML = emptyState({
        iconName: "chip",
        title: state.notice ? "模型模块尚未就绪" : "选择一个模型查看详情",
        text: state.notice
          ? "请先启动或恢复后台服务；模型清单会在就绪后自动刷新。"
          : "详情面板会展示当前阈值、污染率、可用成果版本与可执行的生命周期操作。",
        actionHtml: state.notice ? `<button type="button" class="btn btn-secondary btn-sm" data-action="refresh-models">${icon("refresh", { size: 15 })}重新读取</button>` : "",
      });
      return;
    }
    if (!detail || (detail.signature === state.selected && detail.loading)) {
      detailEl.innerHTML = detailSkeleton();
      return;
    }
    if (detail.signature !== state.selected) {
      detailEl.innerHTML = detailSkeleton();
      return;
    }
    if (detail.error && !detail.model) {
      detailEl.innerHTML = emptyState({
        iconName: "alert",
        title: "模型详情读取失败",
        text: detail.error,
        actionHtml: `<button type="button" class="btn btn-secondary btn-sm" data-action="retry-detail">${icon("refresh", { size: 15 })}重试</button>`,
      });
      return;
    }
    const model = detail.model;
    const artifacts = [...(detail.artifacts || [])].sort((a, b) => b.version - a.version);
    const info = modelStatusInfo(model.status);
    const active = model.status === "active";
    const missing = active && !(model.available_versions || []).length;
    const currentVersion = active && !missing ? model.active_version : null;
    const otherVersions = artifacts.filter((artifact) => artifact.version !== currentVersion);
    const currentArtifact = artifacts.find((artifact) => artifact.version === currentVersion);
    const sampleLabel = active ? "滑动训练集" : "训练样本";
    const sampleValue = active
      ? formatNumber(model.dataset_samples ?? 0)
      : formatNumber(model.training_samples);
    const config = model.config || {};
    const configText = `n_estimators=${config.n_estimators ?? "—"} · 初始污染率=${(Number(config.contamination ?? 0) * 100).toFixed(2).replace(/\.00$/, "")}% · random_state=${config.random_state ?? "None"} · training set capacity=${config.dataset_capacity ?? model.dataset_capacity ?? "—"}`;
    const datasetCapacity = Number(model.dataset_capacity || 0);
    const datasetSamples = Number(model.dataset_samples || 0);
    const datasetEvicted = Number(model.dataset_evicted || 0);
    const pendingTraining = Number(model.pending_training_samples || 0);
    const feedbackCount = Number(model.feedback_count || 0);
    const datasetHasAnomalies = Boolean(model.dataset_has_anomalies);
    const fitModeText = fitModeLabel(model.fit_mode);
    const autoPromoteAt = model.auto_promote_at || "";
    const autoRemaining = formatRemainingSeconds(model.auto_promote_remaining_seconds);
    const modeLabel = promotionModeLabel(model.promotion_mode);
    const autoDeadlineCopy = autoPromoteAt
      ? `首次接收数据满 24 小时后，会在 <strong>${escapeHtml(formatDateTime(autoPromoteAt))}</strong> 到期后的下一次模型查询或数据输入时自动拟合并生成 v1（当前约剩余 ${escapeHtml(autoRemaining)}）。`
      : "首次接收数据满 24 小时后，会在下一次模型查询或数据输入时自动拟合并生成 v1。";

    let actions = "";
    if (active && !missing && canReadapt) {
      actions += `<button type="button" class="btn btn-primary" data-model-action="readapt">${icon("sliders", { size: 16 })}再适应（重新训练）</button>`;
    }
    if (active && !missing && canFallback && otherVersions.length) {
      actions += `<button type="button" class="btn btn-secondary" data-model-action="fallback">${icon("rotate", { size: 16 })}切换版本</button>`;
    }
    if (!active && canPromote) {
      actions += `<button type="button" class="btn btn-primary" data-model-action="promote">${icon("zap", { size: 16 })}转正并生成 v1</button>`;
    }
    if (!active && canTrainingAnomaly && !datasetHasAnomalies) {
      actions += `<button type="button" class="btn btn-secondary" data-model-action="report-training-error">${icon("alert", { size: 16 })}报告训练期异常</button>`;
    }
    if (!canPromote && !canReadapt && !canFallback && !(!active && canTrainingAnomaly && !datasetHasAnomalies)) {
      actions = `<span class="readonly-pill">${icon("eye", { size: 15 })}只读访问</span>`;
    }

    let stateNote = "";
    if (!active) {
      stateNote = `<div class="callout callout-info detail-callout">
        <span class="callout-icon">${icon("info", { size: 17 })}</span>
        <div><strong>模型仍在训练期</strong><span>它只接收并累积训练样本，不产生对外预测，也不存在可回退的版本成果。管理员可提前手动转正；${autoDeadlineCopy}</span></div>
      </div>`;
      if (canTrainingAnomaly) {
        stateNote += `<div class="callout callout-info detail-callout"><span class="callout-icon">${icon("info", { size: 17 })}</span><div><strong>训练期异常报告</strong><span>若训练期设备出现过异常，可点击“报告训练期异常”（也可在“数据接入”或“监测分析”的训练回执上操作）。该报告是模型级的：不选择、不标记具体异常样本；报告后转正拟合按“训练例中有异常值”处理，未报告则按“训练例为纯正常值”处理。报告不会暂停或重置 24 小时自动转正期限，重复报告是幂等的。</span></div></div>`;
      }
    } else if (missing) {
      stateNote = `<div class="callout callout-danger detail-callout">
        <span class="callout-icon">${icon("alert", { size: 17 })}</span>
        <div><strong>成果缺失 · 当前激活模型不可用</strong><span>设备-模型表仍登记为运行中，但磁盘上没有可用的已提交成果。请交由管理员排查存储，不要把该模型当作正常，也不要尝试自动重建。</span></div>
      </div>`;
    } else {
      stateNote = `<div class="callout callout-success detail-callout">
        <span class="callout-icon">${icon("checkCircle", { size: 17 })}</span>
        <div><strong>运行中 · 正在使用 v${escapeHtml(currentVersion)}</strong><span>成果来源：${escapeHtml(modeLabel)}。运行期每次预测的输入都会进入滑动训练集（当前 ${escapeHtml(formatNumber(datasetSamples))} / ${escapeHtml(formatNumber(datasetCapacity))} 条，已淘汰 ${escapeHtml(formatNumber(datasetEvicted))} 条，待再训练 ${escapeHtml(formatNumber(pendingTraining))} 条）；再适应会在最新训练集上重新拟合森林并保存递增版本，反馈微调仍只调整阈值。回退会同时恢复所选成果的训练集快照，不消费新版本号。${canFineTune ? "管理员可在“数据接入”或“监测分析”的事件明细中提交正常值报错或异常漏报。" : ""}</span></div>
      </div>`;
    }

    const artifactsMarkup = artifacts.length
      ? `<div class="table-wrap artifact-table"><table class="data-table">
          <thead><tr><th>版本</th><th>阈值</th><th>污染率</th><th>训练样本</th><th>拟合依据 / 反馈</th><th>创建时间</th><th>操作</th></tr></thead>
          <tbody>
            ${artifacts
              .map((artifact) => {
                const current = active && artifact.version === currentVersion;
                return `<tr class="${current ? "is-current-row" : ""}">
                  <td><div class="cell-primary cell-mono">v${escapeHtml(artifact.version)}</div><div class="cell-sub">${current ? "当前激活 · " : ""}${escapeHtml(promotionModeLabel(artifact.promotion_mode))}</div></td>
                  <td><span class="cell-mono">${escapeHtml(formatScore(artifact.threshold))}</span></td>
                  <td><span class="cell-mono">${escapeHtml(formatPercent(artifact.contamination, 2))}</span></td>
                  <td><span class="cell-mono">${escapeHtml(formatNumber(artifact.training_samples))}</span></td>
                  <td><div class="cell-sub">${escapeHtml(fitModeLabel(artifact.fit_mode))} · 反馈 ${escapeHtml(formatNumber(artifact.feedback_count || 0))}</div></td>
                  <td><span class="cell-mono">${escapeHtml(formatDateTime(artifact.created_at))}</span></td>
                  <td>${
                    current
                      ? `<span class="badge badge-success">${icon("check", { size: 12 })}正在使用</span>`
                      : active && canFallback
                        ? `<button type="button" class="btn btn-sm btn-secondary" data-fallback-version="${escapeHtml(artifact.version)}">${icon("rotate", { size: 13 })}切换至此版本</button>`
                        : `<span class="cell-sub">历史成果</span>`
                  }</td>
                </tr>`;
              })
              .join("")}
          </tbody>
        </table></div>`
      : `<div class="artifact-empty">${icon("layers", { size: 18 })}<span>尚无版本化成果。${active ? "当前模型处于成果缺失状态。" : "转正后会生成第一份成果 v1。"}</span></div>`;

    detailEl.innerHTML = `
      ${detail.error ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>刷新失败，正在显示上一次读取结果</strong><span>${escapeHtml(detail.error)}</span></div></div>` : ""}
      <div class="detail-top">
        <div class="detail-title-block">
          <div class="detail-tags">
            <span class="badge badge-${info.tone}">${escapeHtml(info.label)}</span>
            ${missing ? `<span class="badge badge-danger">成果缺失</span>` : ""}
            ${datasetHasAnomalies ? `<span class="badge badge-warning">训练期已报告异常</span>` : ""}
            ${feedbackCount > 0 ? `<span class="badge badge-info">反馈 ${escapeHtml(feedbackCount)}</span>` : ""}
            ${active && model.promotion_mode ? `<span class="badge badge-neutral">${escapeHtml(modeLabel)}</span>` : ""}
            ${!active && autoPromoteAt ? `<span class="badge badge-info">24 小时自动转正</span>` : ""}
            <span class="badge badge-neutral">${escapeHtml(model.feature_dim ? `${model.feature_dim} 维特征` : "特征维度未定")}</span>
          </div>
          <p class="detail-kicker">设备签名</p>
          <h2>${escapeHtml(model.signature)}</h2>
          <p class="detail-sub">创建于 ${escapeHtml(formatDateTime(model.created_at))} · 最后更新 ${escapeHtml(formatDateTime(model.updated_at))}</p>
        </div>
        <div class="detail-actions">${actions}</div>
      </div>
      ${stateNote}
      <div class="metric-grid">
        ${metricTile("特征维度", model.feature_dim ? `${model.feature_dim} 维` : "—")}
        ${metricTile(sampleLabel, sampleValue)}
        ${metricTile("拟合依据", fitModeText)}
        ${metricTile("当前激活版本", currentVersion ? `v${currentVersion}` : "—")}
        ${metricTile("当前异常阈值", formatScore(model.threshold))}
        ${metricTile("当前污染率", formatPercent(model.contamination, 2))}
      </div>
      <div class="detail-section">
        <div class="section-head">
          <div><p class="panel-kicker">VERSIONED ARTIFACTS</p><h3>成果版本</h3></div>
          <span class="panel-chip">${artifacts.length} 个现存成果</span>
        </div>
        ${artifactsMarkup}
      </div>
      <div class="model-info-grid">
        <div class="info-note"><span class="info-label">创建配置</span><p>${escapeHtml(configText)}</p></div>
        <div class="info-note"><span class="info-label">自动转正与来源</span><p>${active ? `转正来源：${escapeHtml(modeLabel)}${model.promotion_mode === "auto_24h" && autoPromoteAt ? `；自动转正期限 ${escapeHtml(formatDateTime(autoPromoteAt))}（仅用于溯源，不会再次触发）` : ""}` : `自动转正期限：${autoPromoteAt ? escapeHtml(formatDateTime(autoPromoteAt)) : "—"}（约剩余 ${escapeHtml(autoRemaining)}）`}</p></div>
        <div class="info-note"><span class="info-label">训练期异常声明与反馈</span><p>训练期异常报告：${datasetHasAnomalies ? "已报告" : "未报告"} · 转正拟合依据：${escapeHtml(fitModeText)} · 当前成果反馈 ${escapeHtml(formatNumber(feedbackCount))} 条 · 滑动训练集 ${escapeHtml(formatNumber(datasetSamples))}/${escapeHtml(formatNumber(datasetCapacity))}（累计淘汰 ${escapeHtml(formatNumber(datasetEvicted))}，待再训练 ${escapeHtml(formatNumber(pendingTraining))}）</p></div>
        <div class="info-note"><span class="info-label">原始结果语义</span><p><code>anomaly_score</code> 可能为负，不是概率；判异使用模型返回的 <code>is_anomaly</code> 与对应版本的阈值。</p></div>
      </div>`;
  }

  async function loadDetail() {
    const signature = state.selected;
    if (!signature) {
      state.detail = null;
      renderDetail();
      return;
    }
    if (!state.detail || state.detail.signature !== signature) {
      state.detail = { signature, loading: true, model: null, artifacts: [], error: null };
      renderDetail();
    }
    try {
      const response = await api(`/api/models/detail?signature=${encodeURIComponent(signature)}`);
      if (disposed || state.selected !== signature) return;
      state.detail = {
        signature,
        loading: false,
        model: response.model,
        artifacts: response.artifacts || [],
        error: null,
      };
      renderDetail();
    } catch (error) {
      if (disposed || state.selected !== signature) return;
      state.detail = {
        signature,
        loading: false,
        model: state.detail?.model || null,
        artifacts: state.detail?.artifacts || [],
        error: error.message || "无法读取模型详情",
      };
      renderDetail();
    }
  }

  async function loadModels() {
    try {
      const response = await api("/api/models");
      if (disposed) return;
      state.models = response.models || [];
      state.notice = null;
      if (!canTraining) state.filter = "active";
      const selectionChanged = ensureSelection();
      renderNotice();
      renderFilters();
      renderList();
      if (state.selected) await loadDetail();
      else renderDetail();
    } catch (error) {
      if (disposed) return;
      state.notice = error.message || "无法读取模型清单";
      if (!state.models.length) {
        state.selected = null;
        state.detail = null;
      }
      renderNotice();
      renderFilters();
      renderList();
      renderDetail();
    }
  }

  async function refreshModels() {
    await loadModels();
  }

  async function promoteModel(model) {
    const fitBasis = model.dataset_has_anomalies
      ? "训练例中有异常值（管理员已报告训练期异常）：仍用全部训练样本拟合森林，并按配置的污染率以历史分数高分位计算阈值。"
      : "训练例为纯正常值（未报告训练期异常）：阈值严格高于全部训练样本分数，训练样本全部判为正常。";
    await actionDialog({
      title: "转正模型",
      eyebrow: "LIFECYCLE · TRAINING → ACTIVE",
      body: `<div class="dialog-summary">
          <span class="summary-label">设备签名</span>
          <strong>${escapeHtml(model.signature)}</strong>
          <span class="summary-meta">${escapeHtml(model.feature_dim || "—")} 维特征 · 已累积 ${escapeHtml(model.training_samples)} 个样本</span>
        </div>
        <p class="dialog-text">转正会用当前训练样本拟合一次孤立森林，拟合依据为${escapeHtml(fitBasis)}转正后生成首份成果 <code>v1</code>，模型立即参与数据获取进程的后续预测，不能主动降回训练期。</p>
        <div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 16 })}</span><div><span>模型层不判断样本是否充分。请先确认当前设备已积累足够的历史数据，再执行此操作。</span></div></div>`,
      confirmLabel: "转正并生成 v1",
      onConfirm: async () => {
        const response = await api("/api/models/promote", {
          method: "POST",
          body: { signature: model.signature },
          csrf: true,
        });
        toast(`模型已转正，生成版本 v${response.activation.version}`, "success");
        await refreshModels();
        return response;
      },
    });
  }

  async function reportTrainingError(model) {
    await actionDialog({
      title: "报告训练期设备异常",
      eyebrow: "TRAINING ERROR · MODEL-LEVEL REPORT",
      body: `<div class="dialog-summary">
          <span class="summary-label">设备签名</span>
          <strong>${escapeHtml(model.signature)}</strong>
          <span class="summary-meta">已累积 ${escapeHtml(model.training_samples)} 个训练样本</span>
        </div>
        <p class="dialog-text">该报告是模型级的：不选择、不标记任何具体异常样本，也不追加或改写训练数据。报告后，转正拟合将基于“训练例中有异常值”，按配置的污染率以历史分数高分位计算初始阈值；未报告时按“训练例为纯正常值”处理。</p>
        <div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 16 })}</span><div><span>仅训练期可报告；不会暂停或重置 24 小时自动转正期限。重复报告是幂等的。</span></div></div>`,
      confirmLabel: "报告训练期异常",
      onConfirm: async () => {
        const response = await api("/api/models/training-errors", {
          method: "POST",
          body: { signature: model.signature },
          csrf: true,
        });
        const result = response.result || {};
        toast(
          result.newly_reported
            ? "已报告训练期异常：转正拟合将按训练样本含异常值处理"
            : "此前已报告训练期异常（幂等）",
          result.newly_reported ? "success" : "info",
        );
        await refreshModels();
        return response;
      },
    });
  }

  async function readaptModel(model) {
    const current = Number(model.contamination ?? model.config?.contamination ?? 0.05);
    await actionDialog({
      title: "再适应（重新训练）",
      eyebrow: "REFIT ON LATEST TRAINING SET",
      body: `<div class="dialog-summary">
          <span class="summary-label">设备签名</span>
          <strong>${escapeHtml(model.signature)}</strong>
          <span class="summary-meta">当前 v${escapeHtml(model.active_version)} · 阈值 ${escapeHtml(formatScore(model.threshold))} · 污染率 ${escapeHtml(formatPercent(model.contamination, 2))}</span>
        </div>
        <div class="form-field">
          <label class="field-label" for="readapt-contamination">本次污染率 contamination</label>
          <input class="field-input" id="readapt-contamination" type="number" min="0.001" max="0.5" step="0.001" value="${escapeHtml(current)}" inputmode="decimal" autocomplete="off">
          <span class="field-hint">必须在 (0, 0.5] 内。当前按“${escapeHtml(fitModeLabel(model.fit_mode))}”拟合；不改变污染率时保持当前拟合假设。显式传入新的污染率会按“训练例中有异常值”的分位假设重新训练与校准阈值。显式传入的值只保存到新成果，旧成果的污染率不会被改写。</span>
        </div>
        <p class="dialog-text">再适应会在最新滑动训练集（当前激活成果的历史快照 + 激活后运行时输入，超过容量后先进先出淘汰）上重新拟合孤立森林、重算阈值并重评反馈，然后保存一个版本号更大的新成果并设为激活版本。当前滑动训练集 ${escapeHtml(formatNumber(datasetSamples))}/${escapeHtml(formatNumber(datasetCapacity))} 条，其中 ${escapeHtml(formatNumber(pendingTraining))} 条尚未参与训练。</p>`,
      confirmLabel: "重新训练并保存新版本",
      onConfirm: async (bodyEl) => {
        const input = bodyEl.querySelector("#readapt-contamination");
        const value = Number(input?.value);
        if (!Number.isFinite(value) || value <= 0 || value > 0.5) {
          throw new Error("污染率必须在 (0, 0.5] 内，例如 0.05 或 0.1");
        }
        const body = { signature: model.signature };
        // 纯正常拟合下，仅点击再适应而不改变污染率时保持纯正常假设；
        // 只有用户显式改变污染率，才切换到“训练例中有异常值”的分位校准。
        if (!(model.fit_mode === "pure_normal" && value === current)) {
          body.contamination = value;
        }
        const response = await api("/api/models/readapt", {
          method: "POST",
          body,
          csrf: true,
        });
        const activation = response.activation;
        toast(`再适应完成：v${activation.previous_version ?? "—"} → v${activation.version}`, "success");
        await refreshModels();
        return response;
      },
    });
  }

  async function fallbackModel(model, preferredVersion = null) {
    const artifacts = (state.detail?.artifacts || []).filter(
      (artifact) => artifact.version !== model.active_version,
    );
    if (!artifacts.length) {
      toast("除当前激活版本外，没有其他现存成果可供切换", "info");
      return;
    }
    const sorted = [...artifacts].sort((a, b) => b.version - a.version);
    const initial = sorted.some((artifact) => artifact.version === preferredVersion)
      ? preferredVersion
      : sorted[0].version;
    await actionDialog({
      title: "切换模型版本",
      eyebrow: "ACTIVE POINTER · KEEP ARTIFACTS",
      body: `<div class="dialog-summary">
          <span class="summary-label">设备签名</span>
          <strong>${escapeHtml(model.signature)}</strong>
          <span class="summary-meta">当前激活 v${escapeHtml(model.active_version)} · 共 ${artifacts.length + 1} 个现存成果</span>
        </div>
        <div class="choice-list" role="radiogroup" aria-label="选择要切换到的版本">
          ${sorted
            .map(
              (artifact) => `<label class="choice-row">
                <input type="radio" name="fallback-version" value="${escapeHtml(artifact.version)}" ${artifact.version === initial ? "checked" : ""}>
                <span class="choice-copy"><strong>v${escapeHtml(artifact.version)}<em>${artifact.version < model.active_version ? "较早版本" : "较新版本"}</em></strong><small>阈值 ${escapeHtml(formatScore(artifact.threshold))} · 污染率 ${escapeHtml(formatPercent(artifact.contamination, 2))} · ${escapeHtml(formatDateTime(artifact.created_at))}</small></span>
              </label>`,
            )
            .join("")}
        </div>
        <p class="dialog-text">回退只把当前激活指针切到所选成果，不修改或删除任何成果，也不消费新版本号；后续再适应仍会生成更大的版本号。预测返回的实际版本才是生效版本。</p>`,
      confirmLabel: "切换激活版本",
      onConfirm: async (bodyEl) => {
        const selected = bodyEl.querySelector('input[name="fallback-version"]:checked');
        if (!selected) throw new Error("请选择一个历史版本");
        const version = Number(selected.value);
        const response = await api("/api/models/fallback", {
          method: "POST",
          body: { signature: model.signature, version },
          csrf: true,
        });
        const activation = response.activation;
        toast(
          activation.version === version
            ? `当前激活版本已切换为 v${activation.version}`
            : `已请求 v${version}，模型实际采用 v${activation.version}`,
          "success",
        );
        await refreshModels();
        return response;
      },
    });
  }

  async function onClick(event) {
    const refresh = event.target.closest('[data-action="refresh-models"]');
    if (refresh) {
      await loadModels();
      return;
    }
    if (event.target.closest('[data-action="retry-detail"]')) {
      await loadDetail();
      return;
    }
    const card = event.target.closest("[data-select-signature]");
    if (card) {
      const signature = card.dataset.selectSignature;
      if (signature && signature !== state.selected) {
        state.selected = signature;
        state.detail = null;
        renderList();
        await loadDetail();
      }
      return;
    }
    const filterButton = event.target.closest("[data-model-filter]");
    if (filterButton) {
      state.filter = filterButton.dataset.modelFilter || (canTraining ? "all" : "active");
      const changed = ensureSelection();
      renderFilters();
      renderList();
      if (changed) await loadDetail();
      return;
    }
    const actionButton = event.target.closest("[data-model-action]");
    if (actionButton && state.detail?.model) {
      const model = state.detail.model;
      if (actionButton.dataset.modelAction === "promote") await promoteModel(model);
      else if (actionButton.dataset.modelAction === "report-training-error") await reportTrainingError(model);
      else if (actionButton.dataset.modelAction === "readapt") await readaptModel(model);
      else if (actionButton.dataset.modelAction === "fallback") await fallbackModel(model);
      return;
    }
    const fallbackButton = event.target.closest("[data-fallback-version]");
    if (fallbackButton && state.detail?.model) {
      await fallbackModel(state.detail.model, Number(fallbackButton.dataset.fallbackVersion));
    }
  }

  searchEl.addEventListener("input", async () => {
    state.search = searchEl.value;
    const changed = ensureSelection();
    renderList();
    if (changed) await loadDetail();
  });
  container.addEventListener("click", onClick);
  const onServicesChanged = () => {
    if (!disposed) loadModels();
  };
  document.addEventListener("lab:services-changed", onServicesChanged);
  ctx.setRefresh(refreshModels);

  renderFilters();
  listEl.innerHTML = detailSkeleton();
  detailEl.innerHTML = detailSkeleton();
  await loadModels();
  pollTimer = setInterval(() => {
    if (!disposed && !document.hidden && !document.querySelector(".modal-overlay")) loadModels();
  }, 5000);

  return () => {
    disposed = true;
    if (pollTimer) clearInterval(pollTimer);
    container.removeEventListener("click", onClick);
    document.removeEventListener("lab:services-changed", onServicesChanged);
  };
}
