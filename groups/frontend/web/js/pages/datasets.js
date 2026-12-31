import { api } from "../api.js";
import { icon } from "../icons.js";
import { emptyState } from "../ui.js";
import { escapeHtml, formatNumber } from "../utils.js";

function safeLink(url) {
  const text = String(url || "");
  return /^https?:\/\//i.test(text) ? text : "";
}

function profileCard(profile, index) {
  const isLab = profile.equipment_class === "laboratory_equipment";
  const channels = Array.isArray(profile.channels) ? profile.channels : [];
  const source = profile.source || {};
  const sourceUrl = safeLink(source.url);
  const channelsMarkup = channels
    .map(
      (channel) =>
        `<span class="channel-tag" title="${escapeHtml(channel.description || channel.name)}">${escapeHtml(channel.name)}${channel.unit ? `<em>${escapeHtml(channel.unit)}</em>` : ""}</span>`,
    )
    .join("");
  return `<article class="profile-card">
    <div class="profile-index">${String(index + 1).padStart(2, "0")}</div>
    <div class="profile-head">
      <span class="badge ${isLab ? "badge-success" : "badge-info"}">${escapeHtml(profile.equipment_class_label || "数据配置")}</span>
      <h2>${escapeHtml(profile.display_name)}</h2>
    </div>
    <p class="profile-desc">${escapeHtml(profile.description)}</p>
    <div class="profile-stats">
      <div class="profile-stat"><span>输入通道</span><strong>${escapeHtml(channels.length || profile.channels_count || "—")}</strong></div>
      <div class="profile-stat"><span>特征维度</span><strong>${escapeHtml(profile.feature_dim ?? "—")}</strong></div>
      <div class="profile-stat"><span>基线窗口</span><strong>${escapeHtml(formatNumber(profile.baseline_windows))}</strong></div>
      <div class="profile-stat"><span>源异常窗口</span><strong>${escapeHtml(profile.anomaly_windows === 0 ? "0" : formatNumber(profile.anomaly_windows))}</strong></div>
    </div>
    <div class="profile-tags">
      <span>窗口 <b>${escapeHtml(profile.window_size ?? "—")}</b> / 步长 <b>${escapeHtml(profile.stride ?? "—")}</b></span>
      <span>特征统计 <b>${escapeHtml((profile.stats || []).join(" · "))}</b></span>
      <span>异常注入 <b>${escapeHtml(profile.anomaly_injection_source === "source_anomaly" ? "源标注异常窗" : profile.anomaly_injection_source === "random_generated_anomaly" ? "随机生成异常数据（无标注）" : profile.anomaly_injection_source === "source_anomaly_unavailable" ? "标注中无完整异常窗" : "合成特征扰动")}</b></span>
      <span>缩放 <b>${escapeHtml(profile.feature_config?.scaler || "robust_median_mad")}</b></span>
    </div>
    <div class="profile-provenance">
      <h3>来源与使用口径</h3>
      <p>${escapeHtml(profile.provenance_summary || "")}</p>
    </div>
    <details class="channel-details">
      <summary><span>${icon("layers", { size: 15 })}通道清单（${channels.length}）</span><span class="summary-hint">展开查看</span></summary>
      <div class="channel-tags">${channelsMarkup || `<span class="field-hint">无通道信息</span>`}</div>
    </details>
    <div class="profile-source">
      <div class="source-copy">
        <span>${escapeHtml(source.provider || "来源未注明")}</span>
        <strong>${escapeHtml(source.dataset_title || "")}</strong>
        <span>${escapeHtml([source.version, source.license].filter(Boolean).join(" · "))}</span>
      </div>
      ${sourceUrl ? `<a class="source-link" href="${escapeHtml(sourceUrl)}" target="_blank" rel="noopener noreferrer">访问来源 ${icon("arrowUpRight", { size: 14 })}</a>` : ""}
    </div>
  </article>`;
}

function pageHeader(ctx) {
  return `<section class="page-heading">
    <div>
      <p class="eyebrow">DATASETS &amp; PROVENANCE</p>
      <h1>数据集与来源</h1>
      <p class="page-subtitle">这里只展示数据获取模块公开清单中的预保存数据配置、特征加工口径与可追溯来源。</p>
    </div>
    <div class="page-actions">
      <button type="button" class="btn btn-secondary" data-action="refresh-datasets">${icon("refresh", { size: 16 })}重新读取</button>
    </div>
  </section>`;
}

function sourceBanner(profileCount) {
  const countLabel = profileCount > 0 ? `${profileCount} 份预保存配置` : "预保存配置";
  return `<section class="source-banner">
    <span class="source-banner-icon">${icon("layers", { size: 22 })}</span>
    <div>
      <h2>${escapeHtml(countLabel)} · 运行时不联网</h2>
      <p>数据仅用于开发联调，界面不展示原始特征矩阵。源标签只用于追溯；真正送入模型的是归一化后的定长数值特征。标记为“泛机械设备”的配置不冒充实验室设备。</p>
    </div>
    <span class="source-badge">${icon("lock", { size: 14 })}本地数据</span>
  </section>`;
}

function datasetSkeleton() {
  return `<div class="profile-grid">${Array.from({ length: 2 }, () => `<div class="skeleton skeleton-profile"></div>`).join("")}</div>`;
}

export async function mountDatasets(container, ctx) {
  let disposed = false;
  let profiles = [];
  let loading = true;
  let error = null;

  function render() {
    let body = "";
    if (loading) {
      body = datasetSkeleton();
    } else if (error) {
      body = `<section class="panel">${emptyState({
        iconName: "alert",
        title: "数据配置暂时无法读取",
        text: error,
        actionHtml: `<button type="button" class="btn btn-secondary btn-sm" data-action="refresh-datasets">${icon("refresh", { size: 15 })}重试</button>`,
      })}</section>`;
    } else if (!profiles.length) {
      body = `<section class="panel">${emptyState({
        iconName: "layers",
        title: "暂无可展示的数据配置",
        text: "数据获取模块的清单尚未加载，请确认其进程已启动。",
      })}</section>`;
    } else {
      body = `<div class="profile-grid">${profiles.map(profileCard).join("")}</div>`;
    }
    container.innerHTML = `${pageHeader(ctx)}
      ${sourceBanner(profiles.length)}
      ${error && profiles.length ? `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>刷新失败，正在显示上一次读取结果</strong><span>${escapeHtml(error)}</span></div></div>` : ""}
      ${body}
      <div class="data-footnote">
        <span>${icon("info", { size: 14 })}前端模块 v0.5.0 · 仅通过公开接口读取配置、模型与事件，不修改数据获取模块的清单或快照。</span>
        <span>来源链接需主动点击才会访问外部网络；平台运行时不发起外部请求。</span>
      </div>`;
  }

  async function loadProfiles() {
    try {
      const response = await api("/api/profiles");
      if (disposed) return;
      profiles = response.profiles || [];
      error = null;
    } catch (err) {
      if (disposed) return;
      error = err.message || "无法读取数据配置";
    }
    loading = false;
    render();
  }

  function onClick(event) {
    if (event.target.closest('[data-action="refresh-datasets"]')) loadProfiles();
  }

  function onServicesChanged() {
    if (!disposed) loadProfiles();
  }

  container.addEventListener("click", onClick);
  document.addEventListener("lab:services-changed", onServicesChanged);
  ctx.setRefresh(loadProfiles);
  render();
  await loadProfiles();
  return () => {
    disposed = true;
    container.removeEventListener("click", onClick);
    document.removeEventListener("lab:services-changed", onServicesChanged);
  };
}
