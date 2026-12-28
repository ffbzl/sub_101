import { escapeHtml, formatScore } from "./utils.js";

const COLORS = {
  normal: "#168b73",
  anomaly: "#f05a36",
  threshold: "#7a8881",
  grid: "#e1e6df",
  text: "#738178",
  ink: "#14231e",
  amber: "#c78a24",
  track: "#e9ece6",
};

function niceTicks(minValue, maxValue, target = 4) {
  const min = Number(minValue);
  const max = Number(maxValue);
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [0, 1];
  if (min === max) {
    const delta = Math.abs(min) > 1 ? Math.abs(min) * 0.1 : 1;
    return niceTicks(min - delta, max + delta, target);
  }
  const rawStep = (max - min) / Math.max(1, target);
  const magnitude = 10 ** Math.floor(Math.log10(rawStep));
  const residual = rawStep / magnitude;
  const step = (residual <= 1 ? 1 : residual <= 2 ? 2 : residual <= 5 ? 5 : 10) * magnitude;
  const start = Math.floor(min / step) * step;
  const end = Math.ceil(max / step) * step;
  const ticks = [];
  for (let value = start; value <= end + step * 0.5; value += step) {
    ticks.push(Number(value.toPrecision(12)));
    if (ticks.length > 40) break;
  }
  return ticks;
}

function compactNumber(value) {
  const number = Number(value);
  if (!Number.isFinite(number)) return "";
  if (Math.abs(number) >= 1000) return number.toLocaleString("en-US");
  if (Math.abs(number) >= 10) return number.toFixed(1).replace(/\.0$/, "");
  return number.toFixed(2).replace(/0+$/, "").replace(/\.$/, "");
}

/**
 * Raw anomaly-score line with a per-point threshold line. Thresholds can step
 * when the active version changes, so the threshold is drawn as a polyline.
 */
export function scoreThresholdChart(points, { height = 292, ariaLabel = "异常分数与决策阈值趋势图" } = {}) {
  if (!points.length) return "";
  const width = 840;
  const margin = { left: 58, right: 20, top: 24, bottom: 38 };
  const plotW = width - margin.left - margin.right;
  const plotH = height - margin.top - margin.bottom;
  const values = points.flatMap((point) => [point.score, point.threshold]).filter(Number.isFinite);
  const rawMin = Math.min(...values);
  const rawMax = Math.max(...values);
  const pad = (rawMax - rawMin || Math.abs(rawMax) || 1) * 0.16;
  const ticks = niceTicks(rawMin - pad, rawMax + pad, 4);
  const yMin = ticks[0];
  const yMax = ticks[ticks.length - 1];
  const x = (index) => (points.length === 1 ? margin.left + plotW / 2 : margin.left + (index / (points.length - 1)) * plotW);
  const y = (value) => margin.top + ((yMax - value) / (yMax - yMin || 1)) * plotH;
  const scorePath = points.map((point, index) => `${index ? "L" : "M"}${x(index).toFixed(2)},${y(point.score).toFixed(2)}`).join(" ");
  const thresholdPath = points
    .map((point, index) => `${index ? "L" : "M"}${x(index).toFixed(2)},${y(point.threshold).toFixed(2)}`)
    .join(" ");
  const areaPath = `${scorePath} L${x(points.length - 1).toFixed(2)},${(margin.top + plotH).toFixed(2)} L${x(0).toFixed(2)},${(margin.top + plotH).toFixed(2)} Z`;
  const grid = ticks
    .map((tick) => {
      const yy = y(tick).toFixed(2);
      return `<line x1="${margin.left}" y1="${yy}" x2="${width - margin.right}" y2="${yy}" stroke="${COLORS.grid}" stroke-width="1"/>
        <text x="${margin.left - 10}" y="${Number(yy) + 3.5}" text-anchor="end" font-family="Cascadia Mono, Consolas, monospace" font-size="10.5" fill="${COLORS.text}">${escapeHtml(compactNumber(tick))}</text>`;
    })
    .join("");
  const xLabelIndexes = points.length === 1 ? [0] : [0, Math.floor((points.length - 1) / 2), points.length - 1];
  const xLabels = [...new Set(xLabelIndexes)]
    .map((index) => {
      const anchor = index === 0 ? "start" : index === points.length - 1 ? "end" : "middle";
      return `<text x="${x(index).toFixed(2)}" y="${height - 12}" text-anchor="${anchor}" font-family="Cascadia Mono, Consolas, monospace" font-size="10.5" fill="${COLORS.text}">#${points[index].eventId}</text>`;
    })
    .join("");
  const pointsMarkup = points
    .map((point, index) => {
      const cx = x(index).toFixed(2);
      const cy = y(point.score).toFixed(2);
      const tooltip = `事件 #${point.eventId} · ${point.isAnomaly ? "模型判异" : "模型判常"} · 分数 ${formatScore(point.score)} · 阈值 ${formatScore(point.threshold)} · 版本 v${point.version}`;
      if (point.isAnomaly) {
        return `<g>
          <circle cx="${cx}" cy="${cy}" r="8.5" fill="${COLORS.anomaly}" opacity=".13"/>
          <circle cx="${cx}" cy="${cy}" r="4" fill="${COLORS.anomaly}" stroke="#fbfaf6" stroke-width="1.8"><title>${escapeHtml(tooltip)}</title></circle>
        </g>`;
      }
      return `<circle cx="${cx}" cy="${cy}" r="3" fill="${COLORS.normal}" stroke="#fbfaf6" stroke-width="1.4"><title>${escapeHtml(tooltip)}</title></circle>`;
    })
    .join("");
  const endX = x(points.length - 1).toFixed(2);
  const endY = y(points[points.length - 1].score).toFixed(2);
  return `<svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="${escapeHtml(ariaLabel)}">
    <defs>
      <linearGradient id="score-area-gradient" x1="0" x2="0" y1="0" y2="1">
        <stop offset="0%" stop-color="${COLORS.normal}" stop-opacity=".16"/>
        <stop offset="100%" stop-color="${COLORS.normal}" stop-opacity="0"/>
      </linearGradient>
    </defs>
    ${grid}
    <path d="${areaPath}" fill="url(#score-area-gradient)"/>
    <path d="${thresholdPath}" fill="none" stroke="${COLORS.threshold}" stroke-width="1.7" stroke-dasharray="6 5" stroke-linecap="round"/>
    <path d="${scorePath}" fill="none" stroke="${COLORS.normal}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
    ${pointsMarkup}
    ${xLabels}
    <circle cx="${endX}" cy="${endY}" r="9" fill="none" stroke="${COLORS.ink}" stroke-opacity=".1"/>
  </svg>`;
}

export function scoreHistogram(points, { bins = 10, height = 238 } = {}) {
  if (!points.length) return "";
  const scores = points.map((point) => point.score);
  let min = Math.min(...scores);
  let max = Math.max(...scores);
  if (min === max) {
    min -= Math.abs(min || 1) * 0.1;
    max += Math.abs(max || 1) * 0.1;
  }
  const step = (max - min) / bins;
  const bucketNormal = Array(bins).fill(0);
  const bucketAnomaly = Array(bins).fill(0);
  for (const point of points) {
    const index = Math.min(bins - 1, Math.max(0, Math.floor((point.score - min) / step)));
    if (point.isAnomaly) bucketAnomaly[index] += 1;
    else bucketNormal[index] += 1;
  }
  const totals = bucketNormal.map((value, index) => value + bucketAnomaly[index]);
  const maxTotal = Math.max(1, ...totals);
  const width = 520;
  const margin = { left: 42, right: 14, top: 18, bottom: 34 };
  const plotW = width - margin.left - margin.right;
  const plotH = height - margin.top - margin.bottom;
  const ticksY = niceTicks(0, maxTotal, 3).filter((value) => value >= 0);
  const yMax = Math.max(...ticksY, maxTotal);
  const y = (value) => margin.top + plotH - (value / yMax) * plotH;
  const band = plotW / bins;
  const gap = Math.min(5, band * 0.16);
  const grid = ticksY
    .map((tick) => {
      const yy = y(tick).toFixed(2);
      return `<line x1="${margin.left}" y1="${yy}" x2="${width - margin.right}" y2="${yy}" stroke="${COLORS.grid}" stroke-width="1"/>
        <text x="${margin.left - 8}" y="${Number(yy) + 3.5}" text-anchor="end" font-family="Cascadia Mono, Consolas, monospace" font-size="10.5" fill="${COLORS.text}">${escapeHtml(Math.round(tick))}</text>`;
    })
    .join("");
  const bars = totals
    .map((total, index) => {
      const xLeft = margin.left + index * band + gap / 2;
      const barW = Math.max(1, band - gap);
      const anomalyH = (bucketAnomaly[index] / yMax) * plotH;
      const normalH = (bucketNormal[index] / yMax) * plotH;
      const baseY = margin.top + plotH;
      const normalY = baseY - normalH;
      const anomalyY = normalY - anomalyH;
      const lower = min + index * step;
      const upper = lower + step;
      const title = `分数 ${formatScore(lower, 3)} – ${formatScore(upper, 3)}：正常 ${bucketNormal[index]} 条，异常 ${bucketAnomaly[index]} 条`;
      return `<g><title>${escapeHtml(title)}</title>
        <rect x="${xLeft.toFixed(2)}" y="${(baseY - (total / yMax) * plotH).toFixed(2)}" width="${barW.toFixed(2)}" height="${Math.max(0, (total / yMax) * plotH).toFixed(2)}" rx="2.5" fill="${COLORS.track}" opacity=".65"/>
        <rect x="${xLeft.toFixed(2)}" y="${normalY.toFixed(2)}" width="${barW.toFixed(2)}" height="${normalH.toFixed(2)}" rx="2" fill="${COLORS.normal}"/>
        <rect x="${xLeft.toFixed(2)}" y="${anomalyY.toFixed(2)}" width="${barW.toFixed(2)}" height="${anomalyH.toFixed(2)}" rx="2" fill="${COLORS.anomaly}"/>
      </g>`;
    })
    .join("");
  const xLabels = [0, Math.floor((bins - 1) / 2), bins - 1].map((index) => {
    const value = min + (index + 0.5) * step;
    const xx = margin.left + index * band + band / 2;
    const anchor = index === 0 ? "start" : index === bins - 1 ? "end" : "middle";
    const tx = index === 0 ? margin.left : index === bins - 1 ? width - margin.right : xx;
    return `<text x="${tx.toFixed(2)}" y="${height - 12}" text-anchor="${anchor}" font-family="Cascadia Mono, Consolas, monospace" font-size="10.5" fill="${COLORS.text}">${escapeHtml(formatScore(value, 2))}</text>`;
  });
  return `<svg class="chart-svg" viewBox="0 0 ${width} ${height}" role="img" aria-label="异常分数分布直方图">
    ${grid}${bars}${xLabels.join("")}
  </svg>`;
}

export function outcomeDonut(counts, { size = 170 } = {}) {
  const segments = [
    { key: "normal", value: counts.normal || 0, color: COLORS.normal },
    { key: "anomaly", value: counts.anomaly || 0, color: COLORS.anomaly },
    { key: "training", value: counts.training || 0, color: COLORS.amber },
    { key: "errors", value: counts.errors || 0, color: "#9aa59e" },
  ];
  const total = segments.reduce((accumulator, item) => accumulator + item.value, 0);
  const radius = 56;
  const circumference = 2 * Math.PI * radius;
  let offset = 0;
  const arcs = segments
    .filter((segment) => segment.value > 0)
    .map((segment) => {
      const length = (segment.value / total) * circumference;
      const markup = `<circle cx="80" cy="80" r="${radius}" fill="none" stroke="${segment.color}" stroke-width="17" stroke-dasharray="${length.toFixed(2)} ${(circumference - length).toFixed(2)}" stroke-dashoffset="${(-offset).toFixed(2)}" transform="rotate(-90 80 80)"/>`;
      offset += length;
      return markup;
    })
    .join("");
  return `<svg width="${size}" height="${size}" viewBox="0 0 160 160" role="img" aria-label="事件结果构成环形图">
    <circle cx="80" cy="80" r="${radius}" fill="none" stroke="${COLORS.track}" stroke-width="17"/>
    ${arcs}
    <text x="80" y="75" text-anchor="middle" font-family="Bahnschrift, Microsoft YaHei UI, sans-serif" font-size="28" font-weight="600" fill="${COLORS.ink}">${total}</text>
    <text x="80" y="96" text-anchor="middle" font-family="Microsoft YaHei UI, sans-serif" font-size="10.5" fill="${COLORS.text}">已记录事件</text>
  </svg>`;
}
