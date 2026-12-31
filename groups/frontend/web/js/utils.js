// Pure formatting/aggregation helpers shared by pages and tests.
export function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function sum(values) {
  return values.reduce((total, value) => total + Number(value || 0), 0);
}

export function formatNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return new Intl.NumberFormat("zh-CN").format(number);
}

export function formatScore(value, digits = 4) {
  const number = Number(value);
  if (value === null || value === undefined || value === "" || !Number.isFinite(number)) return "—";
  return number.toFixed(digits);
}

export function formatPercent(value, digits = 1) {
  const number = Number(value);
  if (value === null || value === undefined || value === "" || !Number.isFinite(number)) return "—";
  return `${(number * 100).toFixed(digits)}%`;
}

export function formatInterval(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return `${number.toFixed(2)} 秒`;
}

export function formatRemainingSeconds(value) {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  if (!Number.isFinite(number) || number < 0) return "—";
  const total = Math.floor(number);
  if (total <= 0) return "少于 1 秒";
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const seconds = total % 60;
  if (days > 0) return `${days} 天 ${hours} 小时`;
  if (hours > 0) return `${hours} 小时 ${minutes} 分`;
  if (minutes > 0) return `${minutes} 分 ${seconds} 秒`;
  return `${seconds} 秒`;
}

export function promotionModeLabel(mode) {
  return (
    {
      manual: "管理员手动转正",
      auto_24h: "24 小时自动转正",
      legacy: "旧版成果",
    }[mode] || mode || "—"
  );
}

function asDate(value) {
  if (!value) return null;
  const date = value instanceof Date ? value : new Date(value);
  return Number.isNaN(date.getTime()) ? null : date;
}

const pad = (value) => String(value).padStart(2, "0");

export function formatDateTime(value) {
  const date = asDate(value);
  if (!date) return "—";
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export function formatShortDateTime(value) {
  const date = asDate(value);
  if (!date) return "—";
  return `${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}

export function formatClockTime(value) {
  const date = asDate(value);
  if (!date) return "—";
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
}

export function greetingForHour(hour = new Date().getHours()) {
  if (hour < 6) return "夜深了";
  if (hour < 12) return "上午好";
  if (hour < 14) return "中午好";
  if (hour < 18) return "下午好";
  return "晚上好";
}

export function todayLabel(date = new Date()) {
  try {
    return new Intl.DateTimeFormat("zh-CN", {
      month: "long",
      day: "numeric",
      weekday: "long",
    }).format(date);
  } catch {
    return "";
  }
}

export function initialsOf(name) {
  const chars = [...String(name || "").trim()];
  return chars.length ? chars[0].toUpperCase() : "?";
}

export function roleLabel(role, options) {
  return options?.roles?.find((item) => item.id === role)?.label || role || "—";
}

export function modelStatusInfo(status) {
  if (status === "active") return { label: "运行中", tone: "active" };
  if (status === "training") return { label: "训练中", tone: "training" };
  return { label: "未知", tone: "neutral" };
}

export function firstPrediction(event) {
  const predictions = event?.outcome?.predictions;
  return Array.isArray(predictions) && predictions.length ? predictions[0] : null;
}

export function eventOutcomeInfo(event) {
  if (!event || event.ok === false || event.outcome_kind === "error") {
    return { label: "调用失败", tone: "danger", key: "error" };
  }
  if (event.outcome_kind === "training") {
    return { label: "训练接收", tone: "warning", key: "training" };
  }
  if (event.outcome_kind === "prediction") {
    const prediction = firstPrediction(event);
    if (prediction?.is_anomaly) return { label: "模型判异", tone: "danger", key: "anomaly" };
    return { label: "模型判常", tone: "success", key: "normal" };
  }
  return { label: "未完成", tone: "neutral", key: "unknown" };
}

export function triggerLabel(trigger) {
  return (
    {
      start_device: "启动首条",
      scheduled: "定时采样",
      immediate_anomaly: "立即注入",
    }[trigger] || trigger || "—"
  );
}

export function provenanceLabel(provenance) {
  return (
    {
      normal_pool: "基线正常池",
      source_anomaly: "源标注异常窗",
      random_generated_anomaly: "随机生成异常数据",
      synthetic_feature_shift: "合成特征扰动",
    }[provenance] || provenance || "—"
  );
}

export function inputKindLabel(kind) {
  return (
    {
      normal: "正常样本",
      anomaly: "异常候选",
    }[kind] || kind || "—"
  );
}

export function summarizeEvents(events) {
  const result = {
    total: events.length,
    predictions: 0,
    normal: 0,
    anomaly: 0,
    training: 0,
    errors: 0,
    inputNormal: 0,
    inputAnomaly: 0,
  };
  for (const event of events) {
    if (event.input_kind === "anomaly") result.inputAnomaly += 1;
    else result.inputNormal += 1;
    if (!event.ok || event.outcome_kind === "error") {
      result.errors += 1;
      continue;
    }
    if (event.outcome_kind === "training") {
      result.training += 1;
      continue;
    }
    if (event.outcome_kind === "prediction" && firstPrediction(event)) {
      result.predictions += 1;
      if (firstPrediction(event).is_anomaly) result.anomaly += 1;
      else result.normal += 1;
    }
  }
  return result;
}

export function predictionPoints(events) {
  return events
    .filter(
      (event) =>
        event.ok &&
        event.outcome_kind === "prediction" &&
        firstPrediction(event) &&
        Number.isFinite(Number(firstPrediction(event).anomaly_score)),
    )
    .map((event) => {
      const prediction = firstPrediction(event);
      return {
        eventId: event.event_id,
        time: event.occurred_at,
        signature: event.signature,
        inputKind: event.input_kind,
        provenance: event.provenance,
        trigger: event.trigger,
        score: Number(prediction.anomaly_score),
        threshold: Number(event.outcome.threshold),
        isAnomaly: Boolean(prediction.is_anomaly),
        version: event.outcome.model_version,
        artifactId: event.outcome.artifact_id,
        contamination: Number(event.outcome.contamination),
      };
    })
    .sort((a, b) => a.eventId - b.eventId);
}

export function median(values) {
  const sorted = values.map(Number).filter(Number.isFinite).sort((a, b) => a - b);
  if (!sorted.length) return null;
  const middle = Math.floor(sorted.length / 2);
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
}

function csvCell(value) {
  const text = value === null || value === undefined ? "" : String(value);
  return /[",\r\n]/.test(text) ? `"${text.replaceAll('"', '""')}"` : text;
}

export function eventsToCsv(events) {
  const header = [
    "event_id",
    "occurred_at",
    "signature",
    "profile_id",
    "trigger",
    "input_kind",
    "provenance",
    "source_label",
    "ok",
    "outcome_kind",
    "is_anomaly",
    "anomaly_score",
    "threshold",
    "model_version",
    "artifact_id",
    "error",
  ];
  const rows = events.map((event) => {
    const prediction = firstPrediction(event);
    return [
      event.event_id,
      event.occurred_at,
      event.signature,
      event.profile_id,
      event.trigger,
      event.input_kind,
      event.provenance,
      event.source_label,
      event.ok,
      event.outcome_kind,
      prediction ? prediction.is_anomaly : "",
      prediction ? prediction.anomaly_score : "",
      event.outcome?.threshold ?? "",
      event.outcome?.model_version ?? "",
      event.outcome?.artifact_id ?? "",
      event.error ?? "",
    ];
  });
  return [header, ...rows].map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";
}

export function downloadText(filename, text, mime = "text/plain;charset=utf-8") {
  const blob = new Blob([mime.includes("csv") ? "\ufeff" : "", text], { type: mime });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}
