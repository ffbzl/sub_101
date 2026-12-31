import { api } from "../api.js";
import { icon } from "../icons.js";
import { confirmDialog, openModal, serviceStateInfo, setButtonBusy, spinner, toast } from "../ui.js";
import { escapeHtml, formatDateTime } from "../utils.js";

const ACTION_LABELS = {
  "auth.register": "注册本机身份",
  "auth.login": "登录",
  "auth.logout": "退出登录",
  "models.promote": "转正模型",
  "models.readapt": "再适应（重新训练）",
  "models.fallback": "切换模型版本",
  "models.training_anomaly": "声明训练异常",
  "models.fine_tune": "提交模型反馈",
  "acquisition.start_device": "启动设备输入流",
  "acquisition.stop_device": "停止设备输入流",
  "acquisition.inject_anomaly": "注入异常候选",
  "acquisition.set_interval": "调整输入间隔",
  "acquisition.pause": "暂停自动输入",
  "acquisition.resume": "恢复自动输入",
  "system.start": "启动后台进程",
  "system.stop": "停止后台进程",
  "system.shutdown": "停止整个平台",
};

function badgeTone(stateTone) {
  return (
    {
      running: "success",
      starting: "info",
      stopped: "neutral",
      error: "danger",
      unreachable: "danger",
      stopping: "warning",
    }[stateTone] || "neutral"
  );
}

function processCard(process) {
  const info = serviceStateInfo(process.state);
  return `<article class="service-card service-card-${info.tone}">
    <span class="service-state-dot state-${info.tone}"></span>
    <div class="service-card-copy">
      <div class="service-card-title">
        <strong>${escapeHtml(process.label || process.name)}</strong>
        <span class="badge badge-${badgeTone(info.tone)}">${escapeHtml(info.label)}</span>
      </div>
      <p class="service-card-sub">${escapeHtml(process.module || "")}${process.version ? ` · v${escapeHtml(process.version)}` : ""}${process.pid ? ` · PID ${escapeHtml(process.pid)}` : ""}</p>
      ${process.error ? `<pre class="service-error">${escapeHtml(process.error)}</pre>` : ""}
    </div>
  </article>`;
}

function auditList(entries) {
  if (!entries.length) return `<p class="audit-empty">还没有操作留痕记录。</p>`;
  return `<ul class="audit-list">${entries
    .map(
      (entry) => `<li>
        <span class="audit-time">${escapeHtml(formatDateTime(entry.at).slice(5, 16))}</span>
        <div class="audit-copy"><strong>${escapeHtml(entry.actor?.name || "本机用户")} · ${escapeHtml(ACTION_LABELS[entry.action] || entry.action)}</strong><span>${escapeHtml(entry.target || "平台")}${entry.action === "auth.login" || entry.action === "auth.register" || entry.action === "auth.logout" ? ` · ${escapeHtml(entry.actor?.role || "")}` : ""}</span></div>
        <span class="audit-outcome ${entry.outcome === "error" ? "is-error" : ""}">${entry.outcome === "error" ? "失败" : "成功"}</span>
      </li>`,
    )
    .join("")}</ul>`;
}

export function openServicesModal(ctx, { onGatewayStopped } = {}) {
  const canManage = ctx.can("system.manage");
  const canAudit = ctx.can("audit.read");
  const canShutdown = ctx.can("system.shutdown");
  let disposed = false;
  let busy = false;
  let timer = null;
  const state = { data: null, error: null, audit: [], auditError: null, loading: true };

  const modal = openModal({
    title: "后台服务",
    eyebrow: "LOCAL PROCESS ORCHESTRATION",
    size: "lg",
    body: `<div class="loading-inline">${spinner(18)}<span>正在读取本机进程状态…</span></div>`,
    onClose: () => {
      disposed = true;
      if (timer) clearInterval(timer);
    },
  });
  const body = modal.bodyEl;

  function render() {
    if (disposed) return;
    if (state.loading && !state.data) {
      body.innerHTML = `<div class="loading-inline">${spinner(18)}<span>正在读取本机进程状态…</span></div>`;
      return;
    }
    if (state.error && !state.data) {
      body.innerHTML = `<div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 17 })}</span><div><strong>无法读取后台服务状态</strong><span>${escapeHtml(state.error)}</span></div></div>
        <button type="button" class="btn btn-secondary btn-sm" data-svc-action="refresh">${icon("refresh", { size: 15 })}重试</button>`;
      return;
    }
    const data = state.data;
    const processes = data.processes || [];
    const runtime = data.runtime || {};
    const gateway = data.gateway || {};
    const running = processes.filter((item) => item.state === "running").length;
    const anyRunning = processes.some((item) => ["running", "starting", "unreachable"].includes(item.state));
    const anyStarting = processes.some((item) => item.state === "starting");
    const allRunning = processes.length > 0 && running === processes.length;
    const startLabel = anyStarting ? "后台进程启动中…" : running === 0 ? "启动后台服务" : "启动缺失的服务";
    body.innerHTML = `
      <div class="service-overview">
        <div><p class="panel-kicker">PROCESS STATUS</p><h3>${running} / ${processes.length} 个后台进程运行中</h3></div>
        <span class="badge ${allRunning ? "badge-success" : anyStarting ? "badge-info" : "badge-warning"}">${allRunning ? "数据管道完整" : anyStarting ? "正在启动" : "部分服务未就绪"}</span>
      </div>
      <div class="service-list">${processes.map(processCard).join("")}</div>
      <div class="runtime-grid">
        <div><span>前端网关</span><strong>v${escapeHtml(gateway.version || "0.5.0")} · PID ${escapeHtml(gateway.pid || "—")}</strong></div>
        <div><span>模型底层 / scikit-learn</span><strong>${escapeHtml(runtime.model_layer_version || "—")} / ${escapeHtml(runtime.sklearn_version || "—")}</strong></div>
        <div><span>数据获取模块</span><strong>${escapeHtml(runtime.data_acquisition_version || "—")}</strong></div>
        <div class="runtime-wide"><span>运行数据目录（仓库外）</span><strong class="mono-small">${escapeHtml(runtime.data_dir || "—")}</strong></div>
      </div>
      ${
        canManage
          ? `<div class="service-action-row">
              ${running < processes.length ? `<button type="button" class="btn btn-primary" data-svc-action="start" ${anyStarting ? "disabled" : ""}>${anyStarting ? spinner(15) : icon("play", { size: 15 })}${escapeHtml(startLabel)}</button>` : ""}
              ${anyRunning ? `<button type="button" class="btn btn-ghost-danger" data-svc-action="stop">${icon("stop", { size: 15 })}停止全部后台进程</button>` : ""}
              <button type="button" class="btn btn-ghost" data-svc-action="refresh">${icon("refresh", { size: 15 })}刷新</button>
            </div>
            <p class="service-hint">“模型模块进程”与“数据获取进程”均为独立子进程；数据获取进程只通过受保护的本地接口调用模型公开的 <code>process</code>。前端网关异常退出时，两者会自动结束，避免留下重复写者。</p>`
          : `<div class="callout callout-info"><span class="callout-icon">${icon("eye", { size: 16 })}</span><div><span>当前身份只读查看服务状态；启动、停止与平台关闭由系统管理员或实验室管理员操作。</span></div></div>`
      }
      ${
        canAudit
          ? `<section class="audit-section">
              <div class="section-head"><div><p class="panel-kicker">OPERATION TRACE</p><h3>最近操作留痕</h3></div><button type="button" class="btn btn-sm btn-ghost" data-svc-action="refresh">${icon("refresh", { size: 14 })}刷新</button></div>
              ${state.auditError ? `<div class="callout callout-warning"><span>${escapeHtml(state.auditError)}</span></div>` : auditList(state.audit)}
            </section>`
          : ""
      }
      ${
        canShutdown
          ? `<section class="shutdown-section">
              <div><strong>停止整个平台</strong><span>同时终止前端网关、模型模块进程与数据获取进程；网页将不可用，可再次双击 <code>LabMonitor.exe</code> 重新启动。</span></div>
              <button type="button" class="btn btn-danger btn-sm" data-svc-action="shutdown">${icon("power", { size: 15 })}停止整个平台</button>
            </section>`
          : ""
      }`;
  }

  async function refresh() {
    if (disposed || busy) return;
    const results = await Promise.allSettled([
      api("/api/system/processes"),
      canAudit ? api("/api/audit?limit=8") : Promise.resolve({ entries: [] }),
    ]);
    if (disposed) return;
    if (results[0].status === "fulfilled") {
      state.data = results[0].value;
      state.error = null;
    } else {
      state.error = results[0].reason?.message || "无法读取后台服务状态";
    }
    if (results[1].status === "fulfilled") {
      state.audit = results[1].value.entries || [];
      state.auditError = null;
    } else {
      state.auditError = results[1].reason?.message || "无法读取操作留痕";
    }
    state.loading = false;
    render();
  }

  async function notifyServicesChanged() {
    if (typeof ctx.refreshServices === "function") {
      try {
        await ctx.refreshServices();
      } catch {
        // The page-level refresh below still reflects the process action.
      }
    }
    document.dispatchEvent(new CustomEvent("lab:services-changed"));
  }

  async function startServices(button) {
    if (busy) return;
    busy = true;
    setButtonBusy(button, true, "正在启动后台进程…");
    try {
      await api("/api/system/start", {
        method: "POST",
        body: { targets: ["model", "acquisition"] },
        csrf: true,
      });
      toast("后台服务已按顺序启动", "success");
    } catch (error) {
      toast(error.message || "启动后台服务失败", "error");
    } finally {
      busy = false;
      await notifyServicesChanged();
      await refresh();
    }
  }

  async function stopServices() {
    if (busy) return;
    const confirmed = await confirmDialog({
      title: "停止全部后台进程？",
      eyebrow: "STOP BACKGROUND HOSTS",
      body: `<p class="dialog-text">数据获取进程会先停止采样并释放模型端口，随后模型模块进程会关闭并持久化当前状态。模型成果与训练样本不会删除；已保存的账号与事件历史保持在本机。</p>`,
      confirmLabel: "停止全部后台进程",
      tone: "danger",
    });
    if (!confirmed || disposed) return;
    busy = true;
    try {
      await api("/api/system/stop", {
        method: "POST",
        body: { targets: ["model", "acquisition"] },
        csrf: true,
      });
      toast("后台进程已停止；可在本窗口重新启动", "info");
    } catch (error) {
      toast(error.message || "停止后台进程失败", "error");
    } finally {
      busy = false;
      await notifyServicesChanged();
      await refresh();
    }
  }

  async function shutdownPlatform() {
    if (busy) return;
    const confirmed = await confirmDialog({
      title: "停止整个平台？",
      eyebrow: "SHUT DOWN GATEWAY",
      body: `<p class="dialog-text">前端网关会先响应本次请求，然后停止数据获取与模型模块进程并退出。当前网页将无法继续访问；本机身份、模型成果与操作留痕会保留。再次双击根目录的 <code>LabMonitor.exe</code> 即可重新启动服务。</p>`,
      confirmLabel: "停止平台并退出",
      tone: "danger",
    });
    if (!confirmed || disposed) return;
    busy = true;
    try {
      await api("/api/system/shutdown", { method: "POST", body: {}, csrf: true });
      modal.close();
      if (typeof onGatewayStopped === "function") onGatewayStopped();
    } catch (error) {
      busy = false;
      toast(error.message || "停止平台失败", "error");
    }
  }

  body.addEventListener("click", async (event) => {
    const button = event.target.closest("[data-svc-action]");
    if (!button) return;
    if (button.dataset.svcAction === "start") await startServices(button);
    else if (button.dataset.svcAction === "stop") await stopServices();
    else if (button.dataset.svcAction === "shutdown") await shutdownPlatform();
    else if (button.dataset.svcAction === "refresh") await refresh();
  });

  refresh();
  timer = setInterval(() => {
    if (!disposed && !busy && !document.hidden) refresh();
  }, 2500);
  return modal;
}
