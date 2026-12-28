import { icon } from "./icons.js";
import {
  escapeHtml,
  eventOutcomeInfo,
  firstPrediction,
  formatClockTime,
  formatDateTime,
  formatScore,
  inputKindLabel,
  provenanceLabel,
  triggerLabel,
} from "./utils.js";

const modalStack = [];
let modalUid = 0;

function focusableWithin(container) {
  return [...container.querySelectorAll(
    'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
  )].filter((element) => element.getClientRects().length > 0 && !element.hasAttribute("hidden"));
}

document.addEventListener("keydown", (event) => {
  const top = modalStack[modalStack.length - 1];
  if (!top) return;
  if (event.key === "Escape") {
    event.preventDefault();
    top.close();
    return;
  }
  if (event.key !== "Tab") return;
  const items = focusableWithin(top.card);
  if (!items.length) {
    event.preventDefault();
    top.card.focus();
    return;
  }
  const first = items[0];
  const last = items[items.length - 1];
  if (event.shiftKey && (document.activeElement === first || document.activeElement === top.card)) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
});

export function spinner(size = 16) {
  return `<svg class="spinner" width="${size}" height="${size}" viewBox="0 0 24 24" fill="none" aria-hidden="true"><circle cx="12" cy="12" r="8.5" stroke="currentColor" stroke-opacity=".2" stroke-width="2.6"/><path d="M20.5 12a8.5 8.5 0 0 0-8.5-8.5" stroke="currentColor" stroke-width="2.6" stroke-linecap="round"/></svg>`;
}

export function toast(message, kind = "success") {
  const stack = document.getElementById("toast-root");
  if (!stack) return;
  const iconName = { success: "checkCircle", info: "info", warning: "alert", error: "alert" }[kind] || "info";
  while (stack.children.length >= 4) stack.firstElementChild?.remove();
  const item = document.createElement("div");
  item.className = `toast toast-${kind}`;
  item.setAttribute("role", kind === "error" ? "alert" : "status");
  item.innerHTML = `<span class="toast-icon">${icon(iconName, { size: 18 })}</span><span class="toast-message"></span>`;
  item.querySelector(".toast-message").textContent = message;
  stack.appendChild(item);
  const remove = () => {
    if (!item.isConnected) return;
    item.classList.add("is-leaving");
    setTimeout(() => item.remove(), 220);
  };
  setTimeout(remove, kind === "error" ? 6500 : 4200);
  item.addEventListener("click", remove);
}

export function openModal({ title, eyebrow = "", body = "", size = "md", onClose = null, initialFocus = null }) {
  const previousFocus = document.activeElement;
  const uid = `modal-title-${++modalUid}`;
  const overlay = document.createElement("div");
  overlay.className = "modal-overlay";
  overlay.innerHTML = `
    <div class="modal-card modal-${size}" role="dialog" aria-modal="true" aria-labelledby="${uid}" tabindex="-1">
      <header class="modal-head">
        <div>
          ${eyebrow ? `<p class="eyebrow">${escapeHtml(eyebrow)}</p>` : ""}
          <h2 id="${uid}">${escapeHtml(title)}</h2>
        </div>
        <button type="button" class="modal-close" data-modal-close aria-label="关闭弹窗">${icon("x", { size: 19 })}</button>
      </header>
      <div class="modal-body"></div>
      <footer class="modal-footer"></footer>
    </div>`;
  const card = overlay.querySelector(".modal-card");
  const bodyEl = overlay.querySelector(".modal-body");
  const footerEl = overlay.querySelector(".modal-footer");
  if (body instanceof Node) bodyEl.appendChild(body);
  else bodyEl.innerHTML = body || "";
  let closed = false;
  const entry = { card, overlay, bodyEl, footerEl, close };
  function close() {
    if (closed) return;
    closed = true;
    const index = modalStack.indexOf(entry);
    if (index >= 0) modalStack.splice(index, 1);
    overlay.remove();
    if (!modalStack.length) document.body.classList.remove("modal-open");
    if (previousFocus instanceof HTMLElement && previousFocus.isConnected) {
      previousFocus.focus({ preventScroll: true });
    }
    if (typeof onClose === "function") onClose();
  }
  overlay.addEventListener("mousedown", (event) => {
    if (event.target === overlay) close();
  });
  overlay.querySelector("[data-modal-close]").addEventListener("click", close);
  document.body.appendChild(overlay);
  document.body.classList.add("modal-open");
  modalStack.push(entry);
  const focusTarget =
    (initialFocus && overlay.querySelector(initialFocus)) ||
    focusableWithin(card)[0] ||
    card;
  setTimeout(() => {
    if (!closed) focusTarget.focus({ preventScroll: true });
  }, 30);
  return { overlay, card, bodyEl, footerEl, close };
}

export function closeAllModals() {
  while (modalStack.length) modalStack[modalStack.length - 1].close();
}

export function setButtonBusy(button, isBusy, busyText = "处理中…") {
  if (!button) return;
  if (isBusy) {
    if (!button.dataset.originalHtml) button.dataset.originalHtml = button.innerHTML;
    button.disabled = true;
    button.innerHTML = `${spinner(15)}<span>${escapeHtml(busyText)}</span>`;
  } else {
    if (button.dataset.originalHtml) {
      button.innerHTML = button.dataset.originalHtml;
      delete button.dataset.originalHtml;
    }
    button.disabled = false;
  }
}

export function actionDialog({
  title,
  eyebrow = "",
  body = "",
  confirmLabel = "确认",
  cancelLabel = "取消",
  tone = "primary",
  onConfirm,
  onReady = null,
}) {
  return new Promise((resolve) => {
    let settled = false;
    let modal = null;
    const finish = (value) => {
      if (settled) return;
      settled = true;
      modal?.close();
      resolve(value);
    };
    modal = openModal({
      title,
      eyebrow,
      body: `${body}<div class="modal-error" data-dialog-error role="alert" hidden></div>`,
      onClose: () => {
        if (!settled) {
          settled = true;
          resolve(null);
        }
      },
    });
    const errorEl = modal.bodyEl.querySelector("[data-dialog-error]");
    const cancelButton = document.createElement("button");
    cancelButton.type = "button";
    cancelButton.className = "btn btn-ghost";
    cancelButton.textContent = cancelLabel;
    const confirmButton = document.createElement("button");
    confirmButton.type = "button";
    confirmButton.className = `btn btn-${tone}`;
    confirmButton.innerHTML = `${icon(tone === "danger" ? "alert" : "check", { size: 16 })}<span>${escapeHtml(confirmLabel)}</span>`;
    modal.footerEl.append(cancelButton, confirmButton);
    const setError = (message) => {
      if (!message) {
        errorEl.hidden = true;
        errorEl.textContent = "";
      } else {
        errorEl.hidden = false;
        errorEl.textContent = message;
      }
    };
    const setBusy = (flag) => {
      setButtonBusy(confirmButton, flag, "处理中…");
      cancelButton.disabled = flag;
    };
    cancelButton.addEventListener("click", () => finish(null));
    confirmButton.addEventListener("click", async () => {
      setError("");
      setBusy(true);
      try {
        const value = await onConfirm(modal.bodyEl);
        finish(value);
      } catch (error) {
        setBusy(false);
        setError(error?.message || "操作失败，请稍后重试");
      }
    });
    if (typeof onReady === "function") {
      onReady({
        bodyEl: modal.bodyEl,
        footerEl: modal.footerEl,
        cancelButton,
        confirmButton,
        setError,
        setBusy,
      });
    }
    setTimeout(() => confirmButton.focus({ preventScroll: true }), 60);
  });
}

export async function confirmDialog(options) {
  const result = await actionDialog({
    ...options,
    onConfirm: async () => true,
  });
  return result === true;
}

export function emptyState({ iconName = "folder", title, text = "", actionHtml = "" }) {
  return `<div class="empty-state">
    <span class="empty-icon">${icon(iconName, { size: 21 })}</span>
    <h3>${escapeHtml(title)}</h3>
    ${text ? `<p>${escapeHtml(text)}</p>` : ""}
    ${actionHtml}
  </div>`;
}

export function outcomeBadge(event) {
  const info = eventOutcomeInfo(event);
  return `<span class="badge badge-${info.tone}">${escapeHtml(info.label)}</span>`;
}

export function renderEventTable(
  events,
  { compact = true, renderActions = null, actionHeader = "操作" } = {},
) {
  const ordered = [...events].sort((a, b) => b.event_id - a.event_id);
  const hasActions = typeof renderActions === "function";
  const actionHeaderHtml = hasActions ? `<th>${escapeHtml(actionHeader)}</th>` : "";
  const actionCell = (event) => {
    if (!hasActions) return "";
    const markup = renderActions(event);
    return `<td class="event-actions-cell">${markup || `<span class="cell-sub">—</span>`}</td>`;
  };
  if (!ordered.length) {
    return emptyState({
      iconName: "activity",
      title: "还没有监测事件",
      text: "启动一条设备输入流后，样本事件与模型原始结果会出现在这里。",
    });
  }
  if (compact) {
    return `<div class="table-wrap">
      <table class="data-table event-table compact-table${hasActions ? " has-model-actions" : ""}">
        <thead><tr><th>时间</th><th>设备 / 输入</th><th>判定</th><th>异常分数</th>${actionHeaderHtml}</tr></thead>
        <tbody>
          ${ordered
            .map((event) => {
              const prediction = firstPrediction(event);
              const error = event.ok === false || event.outcome_kind === "error";
              const sub =
                event.outcome_kind === "training"
                  ? `累计 ${event.outcome?.total_samples ?? "—"} 样本`
                  : prediction
                    ? `阈值 ${formatScore(event.outcome.threshold)} · v${event.outcome.model_version}`
                    : error
                      ? "模型调用未成功"
                      : "";
              return `<tr>
                <td><div class="cell-mono">${escapeHtml(formatClockTime(event.occurred_at))}</div><div class="cell-sub">#${escapeHtml(event.event_id)}</div></td>
                <td><div class="sig-cell" title="${escapeHtml(event.signature)}">${escapeHtml(event.signature)}</div><div class="cell-sub">${escapeHtml(inputKindLabel(event.input_kind))} · ${escapeHtml(provenanceLabel(event.provenance))}</div></td>
                <td>${outcomeBadge(event)}${error && event.error ? `<div class="cell-sub error-clip" title="${escapeHtml(event.error)}">${escapeHtml(event.error)}</div>` : ""}</td>
                <td><div class="cell-mono">${prediction ? escapeHtml(formatScore(prediction.anomaly_score)) : "—"}</div><div class="cell-sub">${escapeHtml(sub)}</div></td>
                ${actionCell(event)}
              </tr>`;
            })
            .join("")}
        </tbody>
      </table>
    </div>`;
  }
  return `<div class="table-wrap">
    <table class="data-table event-table full-table${hasActions ? " has-model-actions" : ""}">
      <thead><tr><th>事件</th><th>时间</th><th>设备 / 配置</th><th>输入 / 来源</th><th>判定</th><th>异常分数</th><th>阈值</th><th>模型版本</th>${actionHeaderHtml}</tr></thead>
      <tbody>
        ${ordered
          .map((event) => {
            const prediction = firstPrediction(event);
            const error = event.ok === false || event.outcome_kind === "error";
            return `<tr>
              <td><div class="cell-mono">#${escapeHtml(event.event_id)}</div><div class="cell-sub">${escapeHtml(triggerLabel(event.trigger))}</div></td>
              <td><div class="cell-mono">${escapeHtml(formatDateTime(event.occurred_at))}</div></td>
              <td><div class="sig-cell" title="${escapeHtml(event.signature)}">${escapeHtml(event.signature)}</div><div class="cell-sub">${escapeHtml(event.profile_id)}</div></td>
              <td><div>${escapeHtml(inputKindLabel(event.input_kind))}</div><div class="cell-sub">${escapeHtml(provenanceLabel(event.provenance))}${event.source_label === null || event.source_label === undefined ? "" : ` · 源标签 ${escapeHtml(event.source_label)}`}</div></td>
              <td>${outcomeBadge(event)}${error && event.error ? `<div class="cell-sub error-clip" title="${escapeHtml(event.error)}">${escapeHtml(event.error)}</div>` : ""}</td>
              <td><div class="cell-mono">${prediction ? escapeHtml(formatScore(prediction.anomaly_score)) : "—"}</div>${event.outcome_kind === "training" ? `<div class="cell-sub">累计 ${escapeHtml(event.outcome?.total_samples ?? "—")} 样本</div>` : ""}</td>
              <td><div class="cell-mono">${prediction ? escapeHtml(formatScore(event.outcome.threshold)) : "—"}</div></td>
              <td><div class="cell-mono">${prediction ? `v${escapeHtml(event.outcome.model_version)}` : "—"}</div><div class="cell-sub">${prediction ? escapeHtml(formatScore(event.outcome.contamination, 3)) : ""}</div></td>
              ${actionCell(event)}
            </tr>`;
          })
          .join("")}
      </tbody>
    </table>
  </div>`;
}

export function serviceStateInfo(state) {
  const map = {
    running: { label: "运行中", tone: "running" },
    starting: { label: "启动中", tone: "starting" },
    stopped: { label: "已停止", tone: "stopped" },
    error: { label: "异常", tone: "error" },
    unreachable: { label: "无响应", tone: "unreachable" },
    stopping: { label: "停止中", tone: "stopping" },
  };
  return map[state] || { label: "未知", tone: "stopped" };
}
