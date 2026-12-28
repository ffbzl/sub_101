import { api } from "./api.js";
import { icon } from "./icons.js";
import { actionDialog, toast } from "./ui.js";
import { escapeHtml, formatScore } from "./utils.js";

const FEEDBACK_ACTIONS = new Set(["training_error", "false_positive", "false_negative"]);

function feedbackButton(action, label, event, sampleId, extraClass = "", title = "", prediction = null) {
  const score = prediction && Number.isFinite(Number(prediction.anomaly_score))
    ? ` data-score="${escapeHtml(prediction.anomaly_score)}"`
    : "";
  const anomaly = prediction
    ? ` data-is-anomaly="${prediction.is_anomaly === true ? "true" : "false"}"`
    : "";
  return `<button type="button" class="btn btn-sm model-feedback-button ${extraClass}" data-model-feedback="${action}" data-signature="${escapeHtml(event.signature)}" data-sample-id="${escapeHtml(sampleId)}"${score}${anomaly} title="${escapeHtml(title)}">${escapeHtml(label)}</button>`;
}

/**
 * Render model-layer feedback actions for one acquisition event.
 * Sample IDs are always passed back exactly as returned by the model layer.
 */
export function modelFeedbackActions(
  event,
  { canTrainingAnomaly = false, canFineTune = false } = {},
) {
  if (!event || event.ok === false || event.outcome_kind === "error") return "";
  const groups = [];

  if (event.outcome_kind === "training" && canTrainingAnomaly) {
    const sampleIds = Array.isArray(event.outcome?.sample_ids)
      ? event.outcome.sample_ids.filter((item) => typeof item === "string" && item)
      : [];
    if (sampleIds.length) {
      const buttons = sampleIds.map((sampleId, index) =>
        feedbackButton(
          "training_error",
          sampleIds.length > 1 ? `手动报错 #${index + 1}` : "手动报错",
          event,
          sampleId,
          "btn-secondary",
          "将该训练样本标记为真实异常，供转正时进行阈值校准",
        ),
      );
      groups.push(
        `<div class="model-feedback-group" data-feedback-group="training">${buttons.join("")}</div>`,
      );
    }
  }

  if (event.outcome_kind === "prediction" && canFineTune) {
    if (event.outcome?.feedback_available === false) {
      groups.push(
        `<div class="model-feedback-group"><span class="feedback-unavailable" title="模型层的近期预测反馈查找表暂不可用；预测结果本身仍然有效。">反馈暂不可用</span></div>`,
      );
    } else {
      const predictions = Array.isArray(event.outcome?.predictions) ? event.outcome.predictions : [];
      const buttons = [];
      predictions.forEach((prediction, index) => {
        const sampleId = prediction?.sample_id;
        if (typeof sampleId !== "string" || !sampleId) return;
        const suffix = predictions.length > 1 ? ` #${index + 1}` : "";
        const predictedAnomaly = prediction.is_anomaly === true;
        buttons.push(
          `<span class="model-feedback-pair">${feedbackButton(
            "false_positive",
            `正常值报错${suffix}`,
            event,
            sampleId,
            predictedAnomaly ? "btn-secondary is-suggested" : "btn-ghost",
            "真实正常但被模型判为异常：提高阈值使该样本改判正常",
            prediction,
          )}${feedbackButton(
            "false_negative",
            `异常漏报${suffix}`,
            event,
            sampleId,
            predictedAnomaly ? "btn-ghost" : "btn-secondary is-suggested",
            "真实异常但被模型判为正常：降低阈值使该样本改判异常",
            prediction,
          )}</span>`,
        );
      });
      if (buttons.length) {
        groups.push(
          `<div class="model-feedback-group" data-feedback-group="prediction">${buttons.join("")}</div>`,
        );
      }
    }
  }
  return groups.join("");
}

function dialogFor(action, signature, button) {
  const predictionLine = button?.dataset?.score
    ? `<div class="dialog-summary"><span class="summary-label">本次预测</span><strong>${escapeHtml(formatScore(button.dataset.score))}</strong><span class="summary-meta">当前阈值下模型判为“${button.dataset.isAnomaly === "true" ? "异常" : "正常"}”；反馈只调整阈值，不重训森林。</span></div>`
    : "";
  const signatureBlock = (meta) => `<div class="dialog-summary">
      <span class="summary-label">设备签名</span>
      <strong>${escapeHtml(signature)}</strong>
      <span class="summary-meta">${meta}</span>
    </div>`;

  if (action === "training_error") {
    return {
      title: "标记训练异常样本",
      eyebrow: "TRAINING ERROR · MANUAL LABEL",
      confirmLabel: "标记为异常样本",
      body: `${signatureBlock("样本引用来自模型训练回执，按原样回传，不会改写原始特征。")}
        <p class="dialog-text">该样本会加入训练异常标签；模型转正时仍在全部样本上拟合森林，并将初始阈值校准到使这些手动异常样本判为异常。后续显式预测反馈仍可调整阈值。</p>
        <div class="callout callout-warning"><span class="callout-icon">${icon("alert", { size: 16 })}</span><div><span>仅训练期可用；不会暂停或重置 24 小时自动转正期限。重复声明同一条样本是幂等的。</span></div></div>`,
    };
  }

  if (action === "false_positive") {
    return {
      title: "报告正常值误报",
      eyebrow: "FEEDBACK · FALSE POSITIVE",
      confirmLabel: "提交正常值报错",
      body: `${signatureBlock("把本次预测视为“真实正常、模型误报异常”。")}
        ${predictionLine}
        <p class="dialog-text">模型层会把阈值抬高到该样本分数之上，使这条样本改判为正常；只调整阈值，不重新拟合孤立森林。每次反馈都会保存一个新版本（即使阈值原本已满足），旧版本可回退。</p>
        <div class="callout callout-info"><span class="callout-icon">${icon("info", { size: 16 })}</span><div><span>预测回执中的样本引用可能因滚动窗口淘汰而失效；失效时接口会返回 404，请对新预测重新反馈。</span></div></div>`,
    };
  }

  return {
    title: "报告异常漏报",
    eyebrow: "FEEDBACK · FALSE NEGATIVE",
    confirmLabel: "提交异常漏报",
    body: `${signatureBlock("把本次预测视为“真实异常、模型漏报”。")}
      ${predictionLine}
      <p class="dialog-text">模型层会把阈值降到该样本分数，使这条样本改判为异常；只调整阈值，不重新拟合孤立森林。每次反馈都会保存一个新版本（即使阈值原本已满足），旧版本可回退。</p>
      <div class="callout callout-info"><span class="callout-icon">${icon("info", { size: 16 })}</span><div><span>预测回执中的样本引用可能因滚动窗口淘汰而失效；失效时接口会返回 404，请对新预测重新反馈。</span></div></div>`,
  };
}

function friendlyFeedbackError(error) {
  const messages = {
    feedback_request_error: "反馈请求缺少样本引用，或样本引用与特征不一致。请刷新事件后重试。",
    unknown_sample_error: "该样本已超出近期反馈窗口或不属于当前模型，请对新产生的预测重新反馈。",
    feedback_store_error: "近期预测反馈查找表不可用；预测结果仍然有效，请联系管理员检查模型存储。",
    model_not_active_error: "模型当前不在运行中状态，无法提交预测反馈。",
    model_not_training_error: "模型已不在训练期（可能已自动转正），不能再声明训练异常；请改用预测反馈。",
  };
  const message = error?.code ? messages[error.code] : "";
  return message ? new Error(message) : error;
}

/** Handle a click on a feedback button and refresh the surrounding event view. */
export async function handleModelFeedbackClick(event, ctx, { onChanged } = {}) {
  const button = event.target.closest("[data-model-feedback]");
  if (!button) return false;
  const action = button.dataset.modelFeedback;
  const signature = button.dataset.signature || "";
  const sampleId = button.dataset.sampleId || "";
  if (!FEEDBACK_ACTIONS.has(action) || !signature || !sampleId) return true;
  const dialog = dialogFor(action, signature, button);
  await actionDialog({
    ...dialog,
    onConfirm: async () => {
      try {
        const endpoint = action === "training_error" ? "/api/models/training-errors" : "/api/models/fine-tune";
        const body =
          action === "training_error"
            ? { signature, sample_id: sampleId }
            : { signature, feedback_type: action, sample_id: sampleId };
        const response = await api(endpoint, { method: "POST", body, csrf: true });
        const result = response.result || {};
        if (action === "training_error") {
          toast(
            result.newly_labeled
              ? `已标记训练异常；当前共 ${result.training_anomaly_count ?? "—"} 条异常标签`
              : "该训练样本此前已标记为异常（幂等）",
            result.newly_labeled ? "success" : "info",
          );
        } else {
          const label = action === "false_positive" ? "正常值报错" : "异常漏报";
          if (result.applied) {
            toast(
              `已应用${label}：v${result.previous_version ?? "—"} → v${result.version}，阈值 ${formatScore(result.old_threshold)} → ${formatScore(result.new_threshold)}`,
              "success",
            );
          } else {
            toast(
              `已保存${label}反馈并生成 v${result.version}；目标判定已满足，阈值保持 ${formatScore(result.new_threshold)}`,
              "info",
            );
          }
        }
        if (typeof onChanged === "function") await onChanged();
        return response;
      } catch (error) {
        throw friendlyFeedbackError(error);
      }
    },
  });
  return true;
}
