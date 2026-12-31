import { api } from "../api.js";
import { icon } from "../icons.js";
import { handleModelFeedbackClick, modelFeedbackActions } from "../model_feedback.js";
import {
  confirmDialog,
  emptyState,
  outcomeBadge,
  setButtonBusy,
  toast,
} from "../ui.js";
import {
  escapeHtml,
  firstPrediction,
  formatClockTime,
  formatInterval,
  formatScore,
  formatShortDateTime,
  inputKindLabel,
  provenanceLabel,
} from "../utils.js";

let profileCache = null;

function lastOutcomeBadge(stream) {
  const kind = stream.last_outcome_kind;
  if (!kind) return `<span class="badge badge-neutral">尚无事件</span>`;
  if (kind === "error") return `<span class="badge badge-danger">上次调用失败</span>`;
  if (kind === "training") return `<span class="badge badge-warning">上次：训练接收</span>`;
  if (kind === "prediction") return `<span class="badge badge-success">上次：已返回预测</span>`;
  return `<span class="badge badge-neutral">${escapeHtml(kind)}</span>`;
}

function profilePreviewHtml(profile) {
  if (!profile) return `<span class="field-hint">请选择一个数据配置查看其特征口径。</span>`;
  return `<div class="preview-head"><span class="badge ${profile.equipment_class === "laboratory_equipment" ? "badge-success" : "badge-info"}">${escapeHtml(profile.equipment_class_label)}</span><strong>${escapeHtml(profile.display_name)}</strong></div>
    <p>${escapeHtml(profile.description)}</p>
    <div class="preview-tags">
      <span><b>${escapeHtml(profile.channels_count ?? profile.channels?.length ?? "—")}</b> 路通道</span>
      <span><b>${escapeHtml(profile.feature_dim ?? "—")}</b> 维特征</span>
      <span>窗口 ${escapeHtml(profile.window_size ?? "—")} / 步长 ${escapeHtml(profile.stride ?? "—")}</span>
      <span>基线 <b>${escapeHtml(profile.baseline_windows ?? "—")}</b> 窗</span>
      <span>源异常 <b>${escapeHtml(profile.anomaly_windows ?? "—")}</b> 窗</span>
    </div>
    <span class="preview-provenance">${escapeHtml(profile.provenance_summary)}</span>`;
}

export async function mountAcquisition(container, ctx) {
  let disposed = false;
  let pollTimer = null;
  const canControl = ctx.can("acquisition.control");
  const canTrainingAnomaly = ctx.can("models.training_anomaly");
  const canFineTune = ctx.can("models.fine_tune");
  const state = {
    status: null,
    events: [],
    profiles: profileCache || [],
    errors: [],
    loading: true,
    submitting: false,
    fetchedAt: null,
    signatureTouched: false,
  };
  let refs = {};

  const headerHtml = `
    <section class="page-heading">
      <div>
        <p class="eyebrow">DATA ACQUISITION</p>
        <h1>数据接入</h1>
        <p class="page-subtitle">从预保存数据集抽样并加工为定长数值特征，按间隔送入模型；可立刻注入一条异常数据并观察模型原始结果与告警。</p>
      </div>
      <div class="page-actions">
        <span class="last-updated" id="acq-updated">正在读取…</span>
        <button type="button" class="btn btn-secondary" data-action="refresh-acquisition">${icon("refresh", { size: 16 })}刷新状态</button>
      </div>
    </section>`;

  function pageMarkup() {
    const controlDeck = canControl
      ? `<section class="panel control-deck">
          <div class="scheduler-block">
            <p class="panel-kicker">INPUT SCHEDULER</p>
            <div class="scheduler-state"><span class="scheduler-dot" id="scheduler-dot"></span><div><h2 id="scheduler-title">正在读取…</h2><p id="scheduler-copy">正在连接数据获取进程。</p></div></div>
          </div>
          <div class="interval-editor">
            <label for="interval-input" class="field-label">正常样本输入间隔</label>
            <div class="input-row">
              <div class="input-suffix"><input id="interval-input" type="number" min="0.05" max="86400" step="0.05" inputmode="decimal" autocomplete="off" aria-label="正常样本输入间隔（秒）"><span>秒</span></div>
              <button type="button" class="btn btn-secondary" data-action="apply-interval">应用间隔</button>
            </div>
            <p class="field-hint">范围 0.05–86400 秒；修改后所有流的下次到期时间重排为“现在 + 新间隔”。</p>
          </div>
          <div class="deck-actions">
            <button type="button" class="btn btn-secondary" id="pause-btn" data-action="pause-toggle">${icon("pause", { size: 16 })}暂停自动输入</button>
            <button type="button" class="btn btn-accent" id="inject-btn" data-action="inject-selected" title="立刻送入一条异常数据：有标注的数据集选取一条已标注异常窗，无标注的数据集由随机生成脚本生成一条异常数据">${icon("zap", { size: 16 })}立刻注入一条异常数据</button>
          </div>
        </section>`
      : `<section class="panel control-deck readonly-deck">
          <div class="scheduler-block">
            <p class="panel-kicker">INPUT SCHEDULER</p>
            <div class="scheduler-state"><span class="scheduler-dot" id="scheduler-dot"></span><div><h2 id="scheduler-title">正在读取…</h2><p id="scheduler-copy">正在连接数据获取进程。</p></div></div>
          </div>
          <div class="interval-editor readonly-interval"><span class="field-label">正常样本输入间隔</span><strong id="interval-readonly">—</strong><p class="field-hint">只读显示；输入间隔由管理员维护。</p></div>
          <div class="deck-actions"><span class="readonly-pill">${icon("lock", { size: 15 })}只读视图</span></div>
        </section>`;
    const leftForm = canControl
      ? `<section class="panel start-panel">
          <header class="panel-head">
            <div><p class="panel-kicker">NEW DATA STREAM</p><h2 class="panel-title">启动设备数据输入</h2></div>
            <span class="panel-chip">首条样本立即送入</span>
          </header>
          <p class="panel-subtitle">选择一个预保存的数据配置。首次出现的新签名会让模型进入训练期；已激活签名则立即返回原始预测。</p>
          <form id="start-form" class="start-form" autocomplete="off">
            <div class="form-grid">
              <div class="form-field">
                <label for="profile-select" class="field-label">数据配置</label>
                <select id="profile-select" class="field-input" name="profile_id" required><option value="">正在读取数据配置…</option></select>
              </div>
              <div class="form-field">
                <label for="signature-input" class="field-label">设备签名</label>
                <input class="field-input" id="signature-input" name="signature" type="text" required maxlength="120" placeholder="选择数据配置后自动填入" autocomplete="off">
                <span class="field-hint">原样传给模型模块；请保持同一设备类型始终使用同一签名。</span>
              </div>
            </div>
            <div class="profile-preview" id="profile-preview"><span class="field-hint">正在读取数据配置…</span></div>
            <button type="submit" class="btn btn-primary btn-block" id="start-submit">${icon("play", { size: 16 })}开始输入</button>
          </form>
        </section>`
      : `<section class="panel start-panel readonly-start">
          <span class="empty-icon">${icon("lock", { size: 20 })}</span>
          <h2>数据接入为只读</h2>
          <p>当前身份可以查看数据配置、活动输入流和监测事件，但不能启动或停止输入流、调整间隔或注入异常候选。</p>
        </section>`;
    return `${headerHtml}
      <div id="acq-notice"></div>
      ${controlDeck}
      <div class="acq-layout">
        <div class="acq-left">
          ${leftForm}
          <div id="streams-area"><section class="panel"><div class="loading-inline">正在读取活动数据流…</div></section></div>
        </div>
        <aside class="acq-right">
          <div id="acq-recent"><section class="panel"><div class="loading-inline">正在读取最近事件…</div></section></div>
          <section class="panel note-panel">
            <header class="panel-head"><div><p class="panel-kicker">READING THE SIGNALS</p><h2 class="panel-title">如何阅读这些结果</h2></div></header>
            <ul class="hint-list">
              <li><span>${icon("info", { size: 15 })}</span><p><strong>训练接收 ≠ 正常判定。</strong>训练期只累积样本；模型转正后才返回 <code>PredictionBatch</code>。</p></li>
              <li><span>${icon("zap", { size: 15 })}</span><p><strong>每次点击只注入一条。</strong>按钮立刻送入一条异常数据并展示模型原始判定，不会围绕判异结果自动重试；模型仍可能判为正常，训练期只返回“训练接收”。</p></li>
              <li><span>${icon("layers", { size: 15 })}</span><p><strong>来源可追溯。</strong>数据集有标注时，从已标注异常窗口中选取一条；无标注的液压配置没有异常记录可选，由随机生成脚本生成一条异常数据（<code>random_generated_anomaly</code>，不是真实故障标注）。</p></li>
              <li><span>${icon("clock", { size: 15 })}</span><p><strong>训练与反馈。</strong>模型首次收到数据满 24 小时后，在下一次查询或输入时自动转正。管理员可在下方事件中对训练回执“报告训练期异常”（模型级声明，不标记具体样本；报告后按训练例含异常值拟合，未报告按纯正常值拟合），或对预测提交“正常值报错/异常漏报”；预测反馈只调整阈值并保存新版本，不重新拟合森林。</p></li>
              <li><span>${icon("shield", { size: 15 })}</span><p><strong>边界清晰。</strong>本页只展示模型原始结果；健康度、告警分级与维修工单由“工单与维修”工作区基于这些结果另行计算与管理。</p></li>
            </ul>
          </section>
        </aside>
      </div>`;
  }

  container.innerHTML = pageMarkup();
  refs = {
    notice: container.querySelector("#acq-notice"),
    dot: container.querySelector("#scheduler-dot"),
    title: container.querySelector("#scheduler-title"),
    copy: container.querySelector("#scheduler-copy"),
    intervalInput: container.querySelector("#interval-input"),
    intervalReadonly: container.querySelector("#interval-readonly"),
    pauseBtn: container.querySelector("#pause-btn"),
    injectBtn: container.querySelector("#inject-btn"),
    profileSelect: container.querySelector("#profile-select"),
    signatureInput: container.querySelector("#signature-input"),
    preview: container.querySelector("#profile-preview"),
    form: container.querySelector("#start-form"),
    submitBtn: container.querySelector("#start-submit"),
    streamsArea: container.querySelector("#streams-area"),
    recentArea: container.querySelector("#acq-recent"),
    updated: container.querySelector("#acq-updated"),
  };

  function selectedProfile() {
    const id = refs.profileSelect?.value;
    return state.profiles.find((profile) => profile.profile_id === id) || state.profiles[0] || null;
  }

  function updatePreview() {
    if (!refs.preview) return;
    refs.preview.innerHTML = profilePreviewHtml(selectedProfile());
  }

  function populateProfiles() {
    if (!canControl || !refs.profileSelect) {
      updatePreview();
      return;
    }
    const select = refs.profileSelect;
    const previous = select.value;
    if (!state.profiles.length) {
      select.innerHTML = `<option value="">暂无可用数据配置</option>`;
      refs.preview.innerHTML = profilePreviewHtml(null);
      updateFormDisabled();
      return;
    }
    select.innerHTML = state.profiles
      .map(
        (profile) =>
          `<option value="${escapeHtml(profile.profile_id)}">${escapeHtml(profile.display_name)}</option>`,
      )
      .join("");
    const chosen = state.profiles.some((profile) => profile.profile_id === previous)
      ? previous
      : state.profiles[0].profile_id;
    select.value = chosen;
    if (refs.signatureInput && (!state.signatureTouched || !refs.signatureInput.value)) {
      refs.signatureInput.value = selectedProfile()?.signature || "";
      state.signatureTouched = false;
    }
    updatePreview();
    updateFormDisabled();
  }

  function updateFormDisabled() {
    if (refs.submitBtn) {
      refs.submitBtn.disabled = Boolean(
        state.submitting || !state.status || !state.profiles.length || !refs.profileSelect?.value,
      );
    }
  }

  function renderNotice() {
    if (!refs.notice) return;
    let markup = "";
    if (!canControl) {
      markup += `<div class="callout callout-info readonly-banner"><span class="callout-icon">${icon("lock", { size: 17 })}</span><div><strong>只读视图 · 维修人员</strong><span>当前身份仅可查看采样状态、数据流与监测事件，不能控制后台采样。</span></div></div>`;
    }
    if (state.errors.length) {
      markup += `<div class="callout callout-warning">
        <span class="callout-icon">${icon("alert", { size: 17 })}</span>
        <div><strong>数据获取状态暂不可用</strong><span>${state.errors.map(escapeHtml).join("；")}</span></div>
        ${canControl ? `<button type="button" class="btn btn-sm btn-secondary" data-action="open-services">${icon("server", { size: 14 })}管理后台服务</button>` : ""}
      </div>`;
    }
    refs.notice.innerHTML = markup;
  }

  function renderControls() {
    const status = state.status;
    const streams = Array.isArray(status?.streams) ? status.streams : [];
    const paused = Boolean(status?.paused);
    if (refs.dot) refs.dot.className = `scheduler-dot ${status ? (paused ? "is-paused" : "is-live") : "is-offline"}`;
    if (refs.title) {
      refs.title.textContent = !status ? "数据获取进程未连接" : paused ? "自动输入已暂停" : "正在按间隔采样";
    }
    if (refs.copy) {
      refs.copy.textContent = !status
        ? "启动后台服务后，这里会自动显示调度状态。"
        : streams.length
          ? `${streams.length} 条活动输入流；${paused ? "自动定时暂停，显式启动与异常注入仍会立即执行。" : "按输入间隔向模型送入正常样本。"}`
          : "暂无活动输入流；启动后首条样本会立即送入模型。";
    }
    if (canControl) {
      if (refs.intervalInput && status && document.activeElement !== refs.intervalInput) {
        refs.intervalInput.value = String(status.interval_seconds ?? "");
      }
      if (refs.pauseBtn) {
        refs.pauseBtn.innerHTML = paused
          ? `${icon("play", { size: 16 })}恢复自动输入`
          : `${icon("pause", { size: 16 })}暂停自动输入`;
        refs.pauseBtn.disabled = !status;
      }
      if (refs.injectBtn) {
        refs.injectBtn.disabled = !status || !streams.length;
        refs.injectBtn.title = streams.length ? "" : "请先启动至少一条设备输入流";
      }
      const applyButton = container.querySelector('[data-action="apply-interval"]');
      if (applyButton && !applyButton.dataset.originalHtml) applyButton.disabled = !status;
    } else if (refs.intervalReadonly) {
      refs.intervalReadonly.textContent = status ? formatInterval(status.interval_seconds) : "—";
    }
    updateFormDisabled();
  }

  function renderStreams() {
    const status = state.status;
    const streams = Array.isArray(status?.streams) ? status.streams : [];
    const paused = Boolean(status?.paused);
    if (!streams.length) {
      refs.streamsArea.innerHTML = `<section class="panel">
        <header class="panel-head"><div><p class="panel-kicker">ACTIVE STREAMS</p><h2 class="panel-title">活动输入流</h2></div><span class="panel-chip">0 条</span></header>
        ${emptyState({
          iconName: "plug",
          title: status ? "尚未启动任何输入流" : "等待数据获取进程",
          text: status
            ? canControl
              ? "在上方选择数据配置并开始输入；新签名会自动登记到模型模块，当前阶段不需要手动构造特征。"
              : "当前没有活动的设备输入流。"
            : "服务恢复后，活动输入流会自动显示。",
          actionHtml: canControl && status ? `<button type="button" class="btn btn-secondary btn-sm" data-action="focus-start">${icon("plus", { size: 15 })}选择配置</button>` : "",
        })}
      </section>`;
      return;
    }
    refs.streamsArea.innerHTML = `<section class="panel">
      <header class="panel-head">
        <div><p class="panel-kicker">ACTIVE STREAMS</p><h2 class="panel-title">活动输入流</h2></div>
        <span class="panel-chip">${streams.length} 条活动流</span>
      </header>
      <p class="panel-subtitle">每条活动流会按输入间隔接收正常样本；“注入”会立即送入一条异常数据（有标注取已标注异常，无标注随机生成），不受定时器约束，也不会重排下次到期时间。</p>
      <div class="stream-grid">
        ${streams
          .map((stream) => {
            const isTarget = status.target_stream_id === stream.stream_id;
            const statusLabel = paused ? "已暂停" : isTarget ? "当前目标流" : "采样中";
            const statusTone = paused ? "warning" : isTarget ? "info" : "success";
            const nextDue = paused
              ? "自动定时输入已暂停"
              : typeof stream.next_due_in_seconds === "number"
                ? `下次正常采样约 ${stream.next_due_in_seconds.toFixed(2)}s 后`
                : "等待下次调度";
            return `<article class="stream-card">
              <div class="stream-card-head">
                <div><p class="panel-kicker">${escapeHtml(stream.profile_id)}</p><h3>${escapeHtml(stream.signature)}</h3></div>
                <span class="badge badge-${statusTone}">${escapeHtml(statusLabel)}</span>
              </div>
              <div class="stream-meta"><code>${escapeHtml(stream.stream_id)}</code><span>${escapeHtml(stream.display_name || "")}</span></div>
              <div class="stream-stats">
                <div><span>已送事件</span><strong>${escapeHtml(stream.events_sent)}</strong></div>
                <div><span>正常样本</span><strong>${escapeHtml(stream.normal_samples_sent)}</strong></div>
                <div><span>异常候选</span><strong>${escapeHtml(stream.anomaly_injections)}</strong></div>
                <div><span>调用失败</span><strong class="${stream.model_errors ? "text-danger" : ""}">${escapeHtml(stream.model_errors)}</strong></div>
              </div>
              <div class="stream-footer">
                <span class="stream-next">${escapeHtml(nextDue)}</span>
                <div class="stream-actions">
                  ${lastOutcomeBadge(stream)}
                  ${
                    canControl
                      ? `<button type="button" class="btn btn-sm btn-secondary" data-action="stream-inject" data-stream-id="${escapeHtml(stream.stream_id)}" title="为该流立刻送入一条异常数据">${icon("zap", { size: 13 })}注入</button>
                         <button type="button" class="btn btn-sm btn-ghost-danger" data-action="stream-stop" data-stream-id="${escapeHtml(stream.stream_id)}">${icon("stop", { size: 13 })}停止</button>`
                      : ""
                  }
                </div>
              </div>
            </article>`;
          })
          .join("")}
      </div>
    </section>`;
  }

  function renderRecent() {
    const recent = state.events.slice(-8).reverse();
    const feed = recent.length
      ? `<div class="event-feed">
          ${recent
            .map((event) => {
              const prediction = firstPrediction(event);
              const error = !event.ok || event.outcome_kind === "error";
              const feedback = modelFeedbackActions(event, { canTrainingAnomaly, canFineTune });
              const detail = prediction
                ? `分数 ${formatScore(prediction.anomaly_score)} · 阈值 ${formatScore(event.outcome.threshold)}`
                : event.outcome_kind === "training"
                  ? `训练期累计 ${event.outcome?.total_samples ?? "—"} 个样本`
                  : escapeHtml((event.error || "模型调用失败").slice(0, 80));
              return `<article class="event-feed-item">
                <div class="feed-top">
                  <span class="feed-time">#${escapeHtml(event.event_id)} · ${escapeHtml(formatClockTime(event.occurred_at))}</span>
                  ${outcomeBadge(event)}
                </div>
                <strong class="feed-sig" title="${escapeHtml(event.signature)}">${escapeHtml(event.signature)}</strong>
                <div class="feed-bottom">
                  <span>${escapeHtml(inputKindLabel(event.input_kind))} · ${escapeHtml(provenanceLabel(event.provenance))}</span>
                  <span class="feed-score ${error ? "text-danger" : ""}">${escapeHtml(detail)}</span>
                </div>
                ${feedback ? `<div class="feed-feedback">${feedback}</div>` : ""}
              </article>`;
            })
            .join("")}
        </div>`
      : emptyState({
          iconName: "activity",
          title: "还没有监测事件",
          text: "首条样本送入模型后，原始结果会出现在这里。",
        });
    refs.recentArea.innerHTML = `<section class="panel recent-panel">
      <header class="panel-head">
        <div><p class="panel-kicker">LIVE EVENT TAIL</p><h2 class="panel-title">最近事件</h2></div>
        <a class="panel-link" href="#/analytics">完整分析 ${icon("arrowRight", { size: 14 })}</a>
      </header>
      ${feed}
    </section>`;
  }

  function renderData() {
    if (refs.updated) {
      refs.updated.textContent = state.fetchedAt ? `上次更新 ${formatShortDateTime(state.fetchedAt)}` : "正在读取…";
    }
    renderNotice();
    renderControls();
    renderStreams();
    renderRecent();
  }

  async function loadData() {
    const tasks = [
      api("/api/acquisition/status"),
      api("/api/acquisition/history?limit=50"),
      ...(!state.profiles.length ? [api("/api/profiles")] : []),
    ];
    const results = await Promise.allSettled(tasks);
    if (disposed) return;
    const errors = [];
    if (results[0].status === "fulfilled") state.status = results[0].value.status || null;
    else errors.push(results[0].reason?.message || "无法读取数据获取状态");
    if (results[1].status === "fulfilled") state.events = results[1].value.events || [];
    else errors.push(results[1].reason?.message || "无法读取事件历史");
    if (tasks.length > 2) {
      if (results[2].status === "fulfilled") {
        const profiles = results[2].value.profiles || [];
        if (profiles.length && !state.profiles.length) {
          state.profiles = profiles;
          profileCache = profiles;
          populateProfiles();
        }
      } else if (!state.profiles.length) {
        errors.push(results[2].reason?.message || "无法读取数据配置");
      }
    }
    state.errors = [...new Set(errors)];
    state.loading = false;
    state.fetchedAt = new Date();
    renderData();
  }

  function announceEvent(prefix, event) {
    if (!event) {
      toast(`${prefix}，但没有收到事件回执`, "error");
      return;
    }
    if (!event.ok) {
      toast(`${prefix}，但模型调用失败：${event.error || "未知错误"}`, "error");
      return;
    }
    if (event.outcome_kind === "training") {
      toast(`${prefix}；模型仍在训练期，样本已计入训练接收，转正后再试`, "info");
      return;
    }
    if (event.outcome_kind === "prediction") {
      const prediction = firstPrediction(event);
      if (prediction?.is_anomaly) {
        toast(
          `${prefix}：模型判定为异常（分数 ${formatScore(prediction.anomaly_score)}，阈值 ${formatScore(event.outcome.threshold)}）；告警将在“工单与维修”中按规则生成或累计`,
          "warning",
        );
      } else {
        toast(
          `${prefix}：模型判定为正常（分数 ${formatScore(prediction?.anomaly_score)}，阈值 ${formatScore(event.outcome.threshold)}）；未生成告警，可在事件上报告“异常漏报”`,
          "success",
        );
      }
      return;
    }
    toast(`${prefix}：${event.outcome_kind || "已处理"}`, "info");
  }

  async function applyInterval(button) {
    const raw = refs.intervalInput?.value?.trim() || "";
    const seconds = Number(raw);
    if (!raw || !Number.isFinite(seconds)) {
      toast("请输入有效的输入间隔（秒）", "error");
      return;
    }
    setButtonBusy(button, true, "应用中…");
    try {
      const response = await api("/api/acquisition/interval", {
        method: "POST",
        body: { seconds },
        csrf: true,
      });
      if (refs.intervalInput) refs.intervalInput.value = String(response.interval_seconds);
      toast(`正常样本输入间隔已更新为 ${formatInterval(response.interval_seconds)}`, "success");
      await loadData();
    } catch (error) {
      toast(error.message || "调整输入间隔失败", "error");
    } finally {
      if (!disposed) setButtonBusy(button, false);
    }
  }

  async function togglePause(button) {
    const paused = Boolean(state.status?.paused);
    setButtonBusy(button, true, paused ? "恢复中…" : "暂停中…");
    try {
      await api(paused ? "/api/acquisition/resume" : "/api/acquisition/pause", {
        method: "POST",
        body: {},
        csrf: true,
      });
      toast(paused ? "自动定时输入已恢复" : "自动定时输入已暂停；显式操作仍可执行", "info");
      await loadData();
    } catch (error) {
      toast(error.message || "切换采样状态失败", "error");
    } finally {
      if (!disposed) {
        delete button.dataset.originalHtml;
        button.disabled = false;
        renderControls();
      }
    }
  }

  async function injectSelected(button) {
    setButtonBusy(button, true, "注入中…");
    try {
      const response = await api("/api/acquisition/inject", {
        method: "POST",
        body: {},
        csrf: true,
      });
      announceEvent("已完成异常注入", response.event);
      await loadData();
    } catch (error) {
      toast(error.message || "注入异常候选失败", "error");
    } finally {
      if (!disposed) setButtonBusy(button, false);
    }
  }

  async function injectStream(streamId, button) {
    setButtonBusy(button, true, "注入中…");
    try {
      const response = await api("/api/acquisition/inject", {
        method: "POST",
        body: { stream_id: streamId },
        csrf: true,
      });
      announceEvent("已完成异常注入", response.event);
      await loadData();
    } catch (error) {
      toast(error.message || "注入异常候选失败", "error");
    } finally {
      if (!disposed) setButtonBusy(button, false);
    }
  }

  async function stopStream(streamId) {
    const confirmed = await confirmDialog({
      title: "停止这条输入流？",
      eyebrow: "STOP STREAM",
      body: `<p class="dialog-text">停止后不再为该设备签名定时送入正常样本；已保存的模型、成果和事件不会删除。如有其它活动流，当前目标流会转为最后剩余的流。</p><div class="dialog-summary"><span class="summary-label">stream_id</span><strong>${escapeHtml(streamId)}</strong></div>`,
      confirmLabel: "停止输入流",
      tone: "danger",
    });
    if (!confirmed || disposed) return;
    try {
      await api("/api/acquisition/stop", {
        method: "POST",
        body: { stream_id: streamId },
        csrf: true,
      });
      toast(`已停止输入流 ${streamId}`, "success");
      await loadData();
    } catch (error) {
      toast(error.message || "停止输入流失败", "error");
    }
  }

  async function startStream(event) {
    event.preventDefault();
    if (!canControl || state.submitting || !refs.form) return;
    const profileId = refs.profileSelect?.value;
    const signature = refs.signatureInput?.value ?? "";
    if (!profileId) {
      toast("请选择一个可用的数据配置", "error");
      return;
    }
    state.submitting = true;
    updateFormDisabled();
    setButtonBusy(refs.submitBtn, true, "正在启动…");
    try {
      const response = await api("/api/acquisition/start", {
        method: "POST",
        body: { profile_id: profileId, signature },
        csrf: true,
      });
      announceEvent("已启动数据流，首条样本已送入", response.event);
      await loadData();
    } catch (error) {
      toast(error.message || "启动数据输入失败", "error");
    } finally {
      state.submitting = false;
      if (!disposed) {
        setButtonBusy(refs.submitBtn, false);
        updateFormDisabled();
      }
    }
  }

  async function onClick(event) {
    if (await handleModelFeedbackClick(event, ctx, { onChanged: loadData })) return;
    const button = event.target.closest("[data-action]");
    if (!button) return;
    const action = button.dataset.action;
    if (action === "refresh-acquisition") await loadData();
    else if (action === "open-services") ctx.openServicesModal();
    else if (action === "apply-interval") await applyInterval(button);
    else if (action === "pause-toggle") await togglePause(button);
    else if (action === "inject-selected") await injectSelected(button);
    else if (action === "stream-inject") await injectStream(button.dataset.streamId, button);
    else if (action === "stream-stop") await stopStream(button.dataset.streamId);
    else if (action === "focus-start") {
      refs.profileSelect?.scrollIntoView({ behavior: "smooth", block: "center" });
      refs.profileSelect?.focus({ preventScroll: true });
    }
  }

  function onChange(event) {
    if (event.target === refs.profileSelect) {
      const profile = selectedProfile();
      if (profile && refs.signatureInput) {
        refs.signatureInput.value = profile.signature;
        state.signatureTouched = false;
      }
      updatePreview();
      updateFormDisabled();
    }
  }

  function onInput(event) {
    if (event.target === refs.signatureInput) state.signatureTouched = true;
  }

  function onSubmit(event) {
    if (event.target === refs.form) startStream(event);
  }

  function onServicesChanged() {
    if (!disposed) loadData();
  }

  container.addEventListener("click", onClick);
  container.addEventListener("change", onChange);
  container.addEventListener("input", onInput);
  container.addEventListener("submit", onSubmit);
  document.addEventListener("lab:services-changed", onServicesChanged);
  ctx.setRefresh(() => loadData());

  populateProfiles();
  renderData();
  await loadData();
  pollTimer = setInterval(() => {
    if (!disposed && !document.hidden && !document.querySelector(".modal-overlay")) loadData();
  }, 1500);

  return () => {
    disposed = true;
    if (pollTimer) clearInterval(pollTimer);
    container.removeEventListener("click", onClick);
    container.removeEventListener("change", onChange);
    container.removeEventListener("input", onInput);
    container.removeEventListener("submit", onSubmit);
    document.removeEventListener("lab:services-changed", onServicesChanged);
  };
}
