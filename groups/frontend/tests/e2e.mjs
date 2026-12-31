// Real Chrome end-to-end acceptance for the frontend module.
// Requires a fresh, empty gateway runtime and a running gateway (for example LabMonitor.exe).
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
const browserCandidates = [
  process.env.CHROME_PATH,
  "C:/Program Files/Google/Chrome/Application/chrome.exe",
  "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
].filter(Boolean);
const executablePath = browserCandidates.find((item) => fs.existsSync(item));
assert.ok(executablePath, "Chrome/Edge executable was not found; set CHROME_PATH");

const browser = await chromium.launch({ executablePath, headless: true });
const context = await browser.newContext({
  viewport: { width: 1440, height: 1000 },
  locale: "zh-CN",
  acceptDownloads: true,
});
const page = await context.newPage();
page.setDefaultTimeout(20000);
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
  console.log(`PASS ${passed.length.toString().padStart(2, "0")} ${name}`);
}
const shot = async (name, { fullPage = true, settle = 250 } = {}) => {
  await page.waitForTimeout(settle);
  await page.evaluate(() => document.querySelectorAll(".toast").forEach((node) => node.remove()));
  await page.screenshot({ path: path.join(screenshots, `${name}.png`), fullPage });
};
const toastContains = async (text) => {
  await page.waitForFunction(
    (wanted) => [...document.querySelectorAll(".toast-message")].some((node) => node.textContent.includes(wanted)),
    text,
  );
};
const waitModalGone = () => page.waitForSelector(".modal-overlay", { state: "detached" });
const openServices = async () => {
  await page.locator(".service-mini").click();
  await page.waitForSelector(".service-card");
  await page.waitForTimeout(220);
};
const openLogoutDialog = async (closeTargets) => {
  await page.locator(".user-logout").click();
  await page.waitForSelector(".modal-overlay");
  await page.waitForTimeout(260);
  for (const checkbox of await page.locator("[data-logout-close]").all()) {
    await checkbox.setChecked(closeTargets.includes(await checkbox.getAttribute("value")));
  }
};
const submitLogout = async () => {
  await page.locator(".modal-footer .btn-primary").click();
};
const confirmLogout = async (closeTargets) => {
  await openLogoutDialog(closeTargets);
  await submitLogout();
};

try {
  await step("fresh identity entry: three roles, no password field", async () => {
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForSelector(".auth-shell");
    assert.equal((await page.title()).includes("身份入口"), true);
    assert.equal(await page.locator("input[type='password']").count(), 0);
    assert.equal(await page.locator("[data-role-option]").count(), 3);
    assert.equal(await page.locator(".account-card").count(), 0, "E2E must run against a fresh runtime directory");
    await shot("01-auth", { settle: 420 });
  });

  await step("register a local system administrator without a password", async () => {
    await page.locator("[data-auth-tab='register']").click();
    await page.locator("#reg-name").fill("林知远");
    await page.locator("#reg-employee").fill("ADM-2026-01");
    await page.locator("#reg-department").fill("过程控制实验室");
    await shot("02-register");
    await page.locator("#register-form button[type='submit']").click();
    await page.waitForSelector(".app-shell");
    await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-running").length === 2);
    assert.equal(await page.locator("#topbar-title").innerText(), "监测总览");
  });

  await step("start a real data stream and receive the training receipt", async () => {
    await page.locator("[data-route-link='acquisition']").click();
    await page.waitForSelector("#profile-select option[value='lab_batch_distillation']", { state: "attached", timeout: 30000 });
    await page.locator("#interval-input").fill("0.2");
    await page.locator("[data-action='apply-interval']").click();
    await toastContains("已更新为 0.20 秒");
    await page.locator("#start-submit").click();
    await page.waitForSelector(".stream-card");
    await toastContains("训练期");
    assert.match(await page.locator(".stream-card").innerText(), /已送事件/);
    await shot("03-acquisition-training");
  });

  await step("promote the training model to active v1", async () => {
    await page.locator("[data-route-link='models']").click();
    await page.waitForSelector(".model-card");
    await page.waitForSelector("#model-detail .detail-title-block");
    assert.match(await page.locator("#model-detail .detail-tags").innerText(), /训练中/);
    await page.locator("[data-model-action='promote']").click();
    await page.waitForSelector(".modal-overlay");
    await page.waitForTimeout(260);
    await page.locator(".modal-footer .btn-primary").click();
    await waitModalGone();
    await page.waitForFunction(() => document.querySelector("#model-detail .detail-tags")?.textContent.includes("运行中"));
    await toastContains("已转正，生成版本 v1");
    assert.match(await page.locator("#model-detail .artifact-table").innerText(), /v1/);
  });

  await step("inject anomaly candidates and read raw predictions", async () => {
    await page.locator("[data-route-link='acquisition']").click();
    await page.waitForSelector(".stream-card");
    await page.waitForTimeout(700);
    await page.locator("[data-action='inject-selected']").click();
    await toastContains("模型判定为");
    await page.waitForTimeout(350);
    await page.locator("[data-action='inject-selected']").click();
    await page.waitForTimeout(350);
    assert.equal(await page.locator(".event-feed-item").count() > 0, true);
    assert.match(await page.locator(".event-feed").innerText(), /模型判异|模型判常/);
    await shot("04-acquisition");
  });

  await step("readapt retrains on the sliding dataset, then fall back to v1 via the UI", async () => {
    await page.locator("[data-route-link='models']").click();
    await page.waitForSelector("[data-model-action='readapt']");
    await page.locator("[data-model-action='readapt']").click();
    await page.waitForSelector("#readapt-contamination");
    assert.equal(await page.locator("#readapt-contamination").inputValue(), "0.05");
    await page.locator("#readapt-contamination").fill("0.1");
    await page.locator(".modal-footer .btn-primary").click();
    await waitModalGone();
    await page.waitForFunction(() => document.querySelector(".artifact-table")?.textContent.includes("v2"));
    await toastContains("再适应完成");
    await page.waitForSelector("[data-model-action='fallback']");
    await page.locator("[data-model-action='fallback']").click();
    await page.waitForSelector("input[name='fallback-version']");
    assert.equal(await page.locator("input[name='fallback-version']").first().inputValue(), "1");
    await page.locator(".modal-footer .btn-primary").click();
    await waitModalGone();
    await page.waitForFunction(() => document.querySelector(".artifact-table tr.is-current-row")?.textContent.includes("v1"));
    await toastContains("v1");
    assert.equal(await page.locator(".artifact-table tbody tr").count(), 2);
    assert.match(await page.locator("#model-detail .metric-grid").innerText(), /滑动训练集\s*[1-9]\d*/);
    await shot("05-models");
  });

  await step("dashboard visualizes raw scores, thresholds and outcomes", async () => {
    await page.locator("[data-route-link='overview']").click();
    await page.waitForSelector(".chart-panel .chart-svg");
    await page.waitForTimeout(600);
    const kpis = await page.locator(".kpi-value").allInnerTexts();
    assert.equal(Number(kpis[0]) >= 1, true);
    assert.equal(Number(kpis[1]), 1);
    assert.equal(Number(kpis[2]) >= 10, true);
    assert.equal(await page.locator(".outcome-panel svg").count(), 1);
    assert.match(await page.locator(".chart-legend").innerText(), /当时的判定阈值/);
    await shot("06-overview");
  });

  await step("analytics filters, matrix, histogram and CSV export work", async () => {
    await page.locator("[data-route-link='analytics']").click();
    await page.waitForSelector(".full-table");
    assert.equal(await page.locator(".analytics-charts .chart-svg").count(), 1);
    assert.equal(await page.locator(".analytics-secondary .chart-svg").count(), 1);
    const rowsBefore = await page.locator(".full-table tbody tr").count();
    assert.equal(rowsBefore > 0, true);
    await page.locator("#filter-input").selectOption("anomaly");
    await page.waitForTimeout(250);
    const anomalyRows = await page.locator(".full-table tbody tr").count();
    assert.equal(anomalyRows >= 2 && anomalyRows < rowsBefore, true, "input filter must narrow the ledger");
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.locator("[data-action='export-csv']").click(),
    ]);
    assert.match(download.suggestedFilename(), /^lab-monitor-events-.*\.csv$/);
    const downloadPath = await download.path();
    assert.equal(fs.statSync(downloadPath).size > 100, true);
    await page.locator("#filter-input").selectOption("all");
    await page.waitForTimeout(250);
    await shot("07-analytics");
  });

  await step("dataset provenance cards render all five public profiles", async () => {
    await page.locator("[data-route-link='datasets']").click();
    await page.waitForSelector(".profile-card");
    assert.equal(await page.locator(".profile-card").count(), 5);
    const text = await page.locator(".profile-grid").innerText();
    assert.match(text, /实验室设备/);
    assert.match(text, /泛机械设备/);
    assert.match(text, /超低温冰箱/);
    assert.match(await page.locator(".source-banner").innerText(), /运行时不联网/);
    assert.match(await page.locator(".source-banner").innerText(), /5 份预保存配置/);
    await shot("08-datasets");
  });

  await step("logout asks about background processes and closes both when checked", async () => {
    await openLogoutDialog(["model", "acquisition"]);
    await shot("09-logout-dialog", { fullPage: false, settle: 10 });
    await submitLogout();
    await page.waitForSelector(".auth-shell");
    await toastContains("模型模块进程与数据获取进程已关闭");
    assert.equal(await page.locator(".modal-overlay").count(), 0);
  });

  await step("login again after closing both; restart services from the service dialog", async () => {
    await page.waitForSelector(".account-card");
    await page.locator(".account-card").first().click();
    await page.waitForSelector(".app-shell");
    await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-stopped").length === 2);
    await openServices();
    assert.match(await page.locator(".service-list").innerText(), /模型模块进程[\s\S]*已停止/);
    assert.match(await page.locator(".service-list").innerText(), /数据获取进程[\s\S]*已停止/);
    await page.locator("[data-svc-action='start']").click();
    await page.waitForFunction(() => document.querySelectorAll(".service-card .badge-success").length === 2, null, { timeout: 45000 });
    await page.waitForTimeout(250);
    await shot("10-services", { fullPage: false });
    await page.locator(".modal-close").click();
    await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-running").length === 2);
  });

  await step("logout without closing keeps both hosts running for the next role", async () => {
    await confirmLogout([]);
    await page.waitForSelector(".auth-shell");
    await toastContains("后台进程保持运行");
  });

  await step("maintenance role is read-only in models and acquisition pages", async () => {
    await page.locator("[data-auth-tab='register']").click();
    await page.locator("[data-role-option='maintenance']").click();
    await page.locator("#reg-name").fill("周予安");
    await page.locator("#reg-employee").fill("MNT-2026-88");
    await page.locator("#reg-department").fill("设备保障处");
    await page.locator("#register-form button[type='submit']").click();
    await page.waitForSelector(".app-shell");
    await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-running").length === 2);
    await page.locator("[data-route-link='models']").click();
    await page.waitForSelector(".model-card");
    await page.waitForSelector("#model-detail .detail-title-block");
    assert.equal(await page.locator(".readonly-pill").count(), 1);
    assert.equal(await page.locator("[data-model-action]").count(), 0);
    assert.equal(await page.locator("#model-filters .filter-tab").count(), 1);
    await page.locator("[data-route-link='acquisition']").click();
    await page.waitForSelector(".readonly-start");
    assert.equal(await page.locator("#start-form").count(), 0);
    assert.equal(await page.locator("#inject-btn").count(), 0);
    assert.equal(await page.locator("#pause-btn").count(), 0);
    assert.equal(await page.locator(".readonly-banner").count(), 1);
    assert.equal(await page.locator("[data-model-feedback]").count(), 0);
    await shot("11-acquisition-readonly");
  });

  await step("system administrator restarts and finally shuts down the whole platform", async () => {
    await confirmLogout([]);
    await page.waitForSelector(".auth-shell");
    await page.locator("[data-role-option='system_admin']").click();
    await page.waitForSelector(".account-card");
    await page.locator(".account-card").first().click();
    await page.waitForSelector(".app-shell");
    await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-running").length === 2);
    await openServices();
    await page.locator("[data-svc-action='shutdown']").click();
    await page.waitForFunction(() => document.querySelectorAll(".modal-overlay").length === 2);
    await page.locator(".modal-overlay").last().locator(".modal-footer .btn-danger").click();
    await page.waitForSelector(".stopped-screen", { timeout: 20000 });
    assert.match(await page.locator(".stopped-screen").innerText(), /平台服务已停止/);
    await page.screenshot({ path: path.join(screenshots, "12-stopped.png"), fullPage: true });
  });

  await step("no unexpected browser errors were logged", async () => {
    const pageErrors = consoleMessages.filter((message) => message.startsWith("pageerror:"));
    assert.deepEqual(pageErrors, [], "no uncaught page exceptions are allowed");
    const unexpected = consoleMessages.filter(
      (message) =>
        !message.includes("503 (Service Unavailable)") &&
        !message.includes("502 (Bad Gateway)"),
    );
    assert.deepEqual(unexpected, [], `unexpected console output: ${unexpected.join(" | ")}`);
  });

  console.log(`E2E PASSED: ${passed.length} checks; screenshots in ${screenshots}`);
} catch (error) {
  console.error("E2E FAILED:", error);
  console.error("console messages:", consoleMessages);
  await page.screenshot({ path: path.join(screenshots, "e2e-failure.png"), fullPage: true }).catch(() => {});
  process.exitCode = 1;
} finally {
  await browser.close();
}
