// Real Chrome E2E for the model_layer 0.2.0 model-level training anomaly report.
// Requires a fresh runtime and a running gateway (runner starts one).
import assert from "node:assert/strict";
import fs from "node:fs";
import { createRequire } from "node:module";
import path from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_CORE || "playwright-core");
const here = path.dirname(fileURLToPath(import.meta.url));
const screenshots = path.join(here, "..", "docs", "screenshots");
fs.mkdirSync(screenshots, { recursive: true });
const baseUrl = process.env.LAB_MONITOR_URL || "http://127.0.0.1:8770";
const executablePath =
  process.env.CHROME_PATH ||
  ["C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"].find((item) =>
    fs.existsSync(item),
  );
assert.ok(executablePath, "Chrome/Edge executable was not found; set CHROME_PATH");

const browser = await chromium.launch({ executablePath, headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: "zh-CN" });
const page = await context.newPage();
page.setDefaultTimeout(25000);
const consoleMessages = [];
page.on("console", (message) => {
  if (message.type() === "error" || message.type() === "warning") {
    consoleMessages.push(`${message.type()}: ${message.text()}`);
  }
});
page.on("pageerror", (error) => consoleMessages.push(`pageerror: ${error.message}`));

const passed = [];
async function step(name, fn) {
  await fn();
  passed.push(name);
  console.log(`PASS ${String(passed.length).padStart(2, "0")} ${name}`);
}
const waitToast = (text, timeout = 25000) =>
  page.waitForFunction(
    (wanted) => [...document.querySelectorAll(".toast-message")].some((node) => node.textContent.includes(wanted)),
    text,
    { timeout },
  );
const clearToasts = () =>
  page.evaluate(() => document.querySelectorAll(".toast").forEach((node) => node.remove()));
const noOverlay = () => page.waitForSelector(".modal-overlay", { state: "detached" });
const shot = async (name, { fullPage = true, settle = 280 } = {}) => {
  await page.waitForTimeout(settle);
  await clearToasts();
  await page.screenshot({ path: path.join(screenshots, `${name}.png`), fullPage });
};

async function modelInfo(signature) {
  return page.evaluate(async (sig) => {
    const response = await fetch(`/api/models/detail?signature=${encodeURIComponent(sig)}`);
    const payload = await response.json();
    if (!payload.ok) throw new Error(payload.error?.message || "model detail request failed");
    return payload;
  }, signature);
}

async function waitForModel(signature, predicate, description) {
  let last = null;
  for (let attempt = 0; attempt < 120; attempt += 1) {
    try {
      last = await modelInfo(signature);
      if (predicate(last)) return last;
    } catch {
      // The model page can be mid-navigation/reload while polling.
    }
    await page.waitForTimeout(150);
  }
  throw new Error(`${description}; last=${JSON.stringify(last?.model || last)}`);
}

try {
  await step("fresh identity entry; register a system administrator", async () => {
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForSelector(".auth-shell");
    assert.equal(await page.locator(".account-card").count(), 0, "model-feature E2E requires a fresh runtime");
    await page.locator("[data-auth-tab='register']").click();
    await page.locator("#reg-name").fill("模型反馈验收员");
    await page.locator("#reg-employee").fill("MF-E2E-01");
    await page.locator("#reg-department").fill("模型评测实验室");
    await page.locator("#register-form button[type='submit']").click();
    await page.waitForSelector(".app-shell");
    await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-running").length === 2);
  });

  let signature = "";
  await step("start a stream and report a training anomaly through the UI", async () => {
    await page.locator("[data-route-link='acquisition']").click();
    await page.waitForSelector("#profile-select option[value='lab_circulation_loop_skab']", { state: "attached" });
    await page.locator("#interval-input").fill("0.05");
    await page.locator("[data-action='apply-interval']").click();
    await waitToast("已更新为 0.05 秒");
    await page.locator("#profile-select").selectOption("lab_circulation_loop_skab");
    signature = await page.locator("#signature-input").inputValue();
    assert.ok(signature);
    await page.locator("#start-submit").click();
    await page.waitForSelector(".stream-card");
    await waitToast("训练期");
    await page.waitForSelector("#acq-recent [data-model-feedback='training_error']", { timeout: 30000 });
    await page.locator("#acq-recent [data-model-feedback='training_error']").first().click();
    await page.waitForSelector(".modal-overlay");
    const dialogText = await page.locator(".modal-overlay .modal-body").innerText();
    assert.match(dialogText, /不选择、不标记任何具体异常样本/);
    assert.match(dialogText, /训练例中有异常值/);
    assert.match(dialogText, /不会暂停或重置 24 小时自动转正期限/);
    await page.locator(".modal-overlay .modal-footer .btn-primary").click();
    await noOverlay();
    await waitToast("已报告训练期异常");
    const declared = await waitForModel(
      signature,
      (payload) =>
        payload.model.dataset_has_anomalies === true
        && payload.model.fit_mode === "contains_anomalies",
      "model-level training anomaly report was not persisted",
    );
    assert.equal(declared.model.dataset_has_anomalies, true);
    assert.equal(declared.model.status, "training");
  });

  await step("model detail shows the 24h deadline and model-level anomaly report", async () => {
    await page.locator("[data-route-link='models']").click();
    await page.waitForSelector("#model-detail .detail-title-block");
    await page.waitForFunction(() => document.querySelector("#model-detail")?.textContent.includes("训练中"));
    const detailText = await page.locator("#model-detail").innerText();
    assert.match(detailText, /训练期已报告异常/);
    assert.match(detailText, /24 小时自动转正/);
    assert.match(detailText, /自动转正期限/);
    assert.match(detailText, /约剩余/);
    assert.match(await page.locator(".model-info-grid").innerText(), /训练期异常报告：已报告/);
    assert.match(await page.locator(".model-info-grid").innerText(), /训练例中有异常值/);
    const current = await modelInfo(signature);
    assert.ok(current.model.auto_promote_at);
    assert.ok(current.model.auto_promote_remaining_seconds > 0);
    await shot("17-model-training-feedback");
  });

  await step("promote the training model to active v1", async () => {
    await page.locator("[data-model-action='promote']").click();
    await page.waitForSelector(".modal-overlay");
    await page.locator(".modal-overlay .modal-footer .btn-primary").click();
    await noOverlay();
    await page.waitForFunction(() => document.querySelector("#model-detail .detail-tags")?.textContent.includes("运行中"));
    await waitToast("已转正，生成版本 v1");
    const current = await waitForModel(
      signature,
      (payload) => payload.model.status === "active" && payload.model.active_version === 1,
      "manual promotion did not create v1",
    );
    assert.equal(current.model.training_anomaly_count, 0);
    assert.equal(current.model.dataset_has_anomalies, true);
    assert.equal(current.model.fit_mode, "contains_anomalies");
    assert.equal(current.model.promotion_mode, "manual");
    assert.equal(current.artifacts[0].training_anomaly_count, 0);
    assert.equal(current.artifacts[0].fit_mode, "contains_anomalies");
  });

  await step("report a false positive via the prediction feedback button", async () => {
    await clearToasts();
    await page.locator("[data-route-link='acquisition']").click();
    await page.waitForSelector(".stream-card");
    await page.waitForSelector("#acq-recent [data-model-feedback='false_positive']", { timeout: 30000 });
    assert.ok((await page.locator("#acq-recent [data-model-feedback='false_positive']").count()) >= 2);
    assert.ok((await page.locator("#acq-recent [data-model-feedback='false_negative']").count()) >= 2);
    await page.locator("#acq-recent [data-model-feedback='false_positive']").first().click();
    await page.waitForSelector(".modal-overlay");
    const dialogText = await page.locator(".modal-overlay .modal-body").innerText();
    assert.match(dialogText, /真实正常、模型误报异常/);
    assert.match(dialogText, /阈值/);
    await page.locator(".modal-overlay .modal-footer .btn-primary").click();
    await noOverlay();
    await waitToast("正常值报错");
    const current = await waitForModel(
      signature,
      (payload) => payload.model.active_version === 2,
      "false-positive feedback did not create v2",
    );
    assert.equal(current.model.feedback_count, 1);
    assert.equal(current.artifacts.find((artifact) => artifact.version === 2)?.feedback_count, 1);
  });

  await step("report a false negative via the UI; both feedback types create versions", async () => {
    await clearToasts();
    await page.waitForSelector("#acq-recent [data-model-feedback='false_negative']");
    await page.locator("#acq-recent [data-model-feedback='false_negative']").first().click();
    await page.waitForSelector(".modal-overlay");
    const dialogText = await page.locator(".modal-overlay .modal-body").innerText();
    assert.match(dialogText, /真实异常、模型漏报/);
    await page.locator(".modal-overlay .modal-footer .btn-primary").click();
    await noOverlay();
    await waitToast("异常漏报");
    const current = await waitForModel(
      signature,
      (payload) => payload.model.active_version === 3,
      "false-negative feedback did not create v3",
    );
    assert.equal(current.model.feedback_count, 2);
    assert.equal(current.model.dataset_has_anomalies, true);
  });

  await step("model detail displays applied feedback and artifact feedback counts", async () => {
    await clearToasts();
    await page.locator("[data-route-link='models']").click();
    await page.waitForSelector("#model-detail .detail-title-block");
    await page.waitForFunction(() => document.querySelector("#model-detail .detail-tags")?.textContent.includes("反馈 2"));
    const detailText = await page.locator("#model-detail").innerText();
    assert.match(detailText, /训练期已报告异常/);
    assert.match(detailText, /反馈 2/);
    assert.match(detailText, /当前成果反馈 2 条/);
    assert.match(await page.locator(".artifact-table").innerText(), /反馈 2/);
    assert.equal(await page.locator(".artifact-table tbody tr").count(), 3);
    await shot("18-model-feedback-applied");
  });

  await step("no unexpected browser errors were logged", async () => {
    assert.deepEqual(consoleMessages, []);
  });

  console.log(`MODEL FEATURE E2E PASSED: ${passed.length} checks; screenshots in ${screenshots}`);
} catch (error) {
  console.error("MODEL FEATURE E2E FAILED:", error);
  console.error("console messages:", consoleMessages);
  await page.screenshot({ path: path.join(screenshots, "model-features-e2e-failure.png"), fullPage: true }).catch(() => {});
  process.exitCode = 1;
} finally {
  await browser.close();
}
