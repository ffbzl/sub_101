import assert from "node:assert/strict";
import test from "node:test";
import { outcomeDonut, scoreHistogram, scoreThresholdChart } from "../web/js/charts.js";
import {
  escapeHtml,
  eventsToCsv,
  firstPrediction,
  formatPercent,
  formatRemainingSeconds,
  formatScore,
  predictionPoints,
  promotionModeLabel,
  summarizeEvents,
} from "../web/js/utils.js";

function event(id, kind, options = {}) {
  const base = {
    event_id: id,
    occurred_at: "2026-12-28T02:00:00.000+00:00",
    signature: options.signature || "设备-A",
    profile_id: "lab_batch_distillation",
    trigger: options.trigger || "scheduled",
    input_kind: options.inputKind || "normal",
    provenance: options.provenance || "normal_pool",
    source_label: options.sourceLabel ?? null,
    outcome_kind: kind,
    outcome: null,
    ok: options.ok ?? true,
    error: options.error ?? null,
    feature_dim: 72,
  };
  if (kind === "prediction") {
    base.outcome = {
      kind: "prediction",
      signature: base.signature,
      model_version: options.version || 1,
      artifact_id: `${base.signature}_v${options.version || 1}`,
      threshold: options.threshold ?? 0.5,
      contamination: options.contamination ?? 0.05,
      predictions: [
        {
          is_anomaly: options.anomaly ?? false,
          anomaly_score: options.score ?? 0.42,
        },
      ],
    };
  } else if (kind === "training") {
    base.outcome = {
      kind: "training",
      signature: base.signature,
      accepted_count: 1,
      total_samples: options.total ?? id,
      feature_dim: 72,
    };
  }
  return base;
}

test("summarizeEvents keeps training, failure and prediction outcomes distinct", () => {
  const summary = summarizeEvents([
    event(1, "training", { total: 1 }),
    event(2, "training", { total: 2 }),
    event(3, "prediction", { anomaly: false, score: 0.45 }),
    event(4, "prediction", { anomaly: true, score: 0.61, inputKind: "anomaly", provenance: "source_anomaly", sourceLabel: 0 }),
    event(5, "error", { ok: false, error: "RemoteModelCallError: unavailable" }),
  ]);
  assert.deepEqual(summary, {
    total: 5,
    predictions: 2,
    normal: 1,
    anomaly: 1,
    training: 2,
    errors: 1,
    inputNormal: 4,
    inputAnomaly: 1,
  });
  assert.equal(firstPrediction(event(4, "prediction", { anomaly: true, score: 0.61 }))?.is_anomaly, true);
  assert.equal(firstPrediction(event(1, "training")), null);
});

test("predictionPoints preserves per-event version and threshold", () => {
  const points = predictionPoints([
    event(8, "prediction", { score: 0.47, threshold: 0.52, version: 2, contamination: 0.1 }),
    event(3, "training"),
    event(1, "error", { ok: false }),
    event(5, "prediction", { score: 0.58, threshold: 0.5, anomaly: true }),
  ]);
  assert.deepEqual(points.map((point) => point.eventId), [5, 8]);
  assert.equal(points[1].threshold, 0.52);
  assert.equal(points[1].version, 2);
  assert.equal(points[1].contamination, 0.1);
  assert.equal(points[0].isAnomaly, true);
});

test("CSV export escapes quotes, commas and newlines", () => {
  const csv = eventsToCsv([
    event(9, "error", {
      ok: false,
      signature: '设备,"特别"\n名称',
      error: 'first line\nsecond "quoted" line',
    }),
  ]);
  const lines = csv.split("\r\n");
  assert.match(csv, /"设备,""特别""/);
  assert.ok(csv.startsWith("event_id,occurred_at,signature,"));
  assert.equal(csv.endsWith("\r\n"), true);
  assert.ok(csv.includes('"first line\nsecond ""quoted"" line"'));
  assert.ok(lines.length > 2);
});

test("formatting and escaping helpers keep raw score semantics", () => {
  assert.equal(formatScore(-0.123456), "-0.1235");
  assert.equal(formatScore(null), "—");
  assert.equal(formatPercent(0.1, 2), "10.00%");
  assert.equal(escapeHtml('<script a="x">&\''), "&lt;script a=&quot;x&quot;&gt;&amp;&#39;");
});

test("promotion and feedback countdown helpers keep time semantics clear", () => {
  assert.equal(formatRemainingSeconds(86400), "1 天 0 小时");
  assert.equal(formatRemainingSeconds(86399.9), "23 小时 59 分");
  assert.equal(formatRemainingSeconds(90061), "1 天 1 小时");
  assert.equal(formatRemainingSeconds(59), "59 秒");
  assert.equal(formatRemainingSeconds(0), "少于 1 秒");
  assert.equal(formatRemainingSeconds(null), "—");
  assert.equal(formatRemainingSeconds(-1), "—");
  assert.equal(promotionModeLabel("manual"), "管理员手动转正");
  assert.equal(promotionModeLabel("auto_24h"), "24 小时自动转正");
  assert.equal(promotionModeLabel("legacy"), "旧版成果");
  assert.equal(promotionModeLabel(null), "—");
});

test("chart renderers draw raw score, per-point threshold and safe empty states", () => {
  const points = predictionPoints([
    event(1, "prediction", { score: 0.41, threshold: 0.5 }),
    event(2, "prediction", { score: 0.62, threshold: 0.52, anomaly: true }),
    event(3, "prediction", { score: 0.48, threshold: 0.46, version: 2 }),
  ]);
  const chart = scoreThresholdChart(points);
  assert.match(chart, /^<svg /);
  assert.match(chart, /stroke-dasharray="6 5"/);
  assert.match(chart, /模型判异/);
  assert.equal((chart.match(/<circle /g) || []).length >= 5, true);
  assert.equal(scoreThresholdChart([]), "");
  const histogram = scoreHistogram(points);
  assert.match(histogram, /^<svg /);
  assert.match(histogram, /异常分数分布直方图/);
  const donut = outcomeDonut({ normal: 3, anomaly: 1, training: 2, errors: 0 }, { size: 120 });
  assert.match(donut, /width="120"/);
  assert.match(donut, />6</);
  assert.doesNotMatch(donut, /NaN/);
  const emptyDonut = outcomeDonut({ normal: 0, anomaly: 0, training: 0, errors: 0 });
  assert.doesNotMatch(emptyDonut, /NaN/);
});
