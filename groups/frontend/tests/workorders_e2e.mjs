// Real Chrome E2E for the work_order 0.1.0 integration.
// Requires a running gateway with a fresh, empty runtime (runner script handles that).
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
  ["C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"].find((item) => fs.existsSync(item));
assert.ok(executablePath, "Chrome/Edge executable was not found; set CHROME_PATH");
const browser = await chromium.launch({ executablePath, headless: true });
const context = await browser.newContext({ viewport: { width: 1440, height: 1000 }, locale: "zh-CN" });
const page = await context.newPage();
page.setDefaultTimeout(25000);
const consoleMessages = [];
page.on("console", (message) => {
  if (message.type() === "error" || message.type() === "warning") consoleMessages.push(`${message.type()}: ${message.text()}`);
});
page.on("pageerror", (error) => consoleMessages.push(`pageerror: ${error.message}`));
const passed = [];
async function step(name, fn) {
  await fn();
  passed.push(name);
  console.log(`PASS ${String(passed.length).padStart(2, "0")} ${name}`);
}
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
async function poll(check, { timeout = 30000, interval = 250, label = "condition" } = {}) {
  const deadline = Date.now() + timeout;
  let last;
  while (Date.now() < deadline) {
    last = await check();
    if (last) return last;
    await sleep(interval);
  }
  throw new Error(`timed out waiting for ${label}`);
}
async function apiCall(method, urlPath, body) {
  return page.evaluate(
    async ({ method, urlPath, body }) => {
      const headers = { Accept: "application/json" };
      if (method !== "GET") {
        const me = await (await fetch("/api/auth/me", { credentials: "same-origin" })).json();
        if (!me.ok) throw new Error("not authenticated");
        headers["Content-Type"] = "application/json";
        headers["X-CSRF-Token"] = me.csrf;
      }
      const response = await fetch(urlPath, {
        method,
        headers,
        credentials: "same-origin",
        cache: "no-store",
        body: method === "GET" ? undefined : JSON.stringify(body ?? {}),
      });
      const payload = await response.json().catch(() => ({}));
      if (!response.ok || payload.ok !== true) {
        throw new Error(`${method} ${urlPath}: ${payload?.error?.message || `HTTP ${response.status}`}`);
      }
      return payload;
    },
    { method, urlPath, body },
  );
}
const noOverlay = () => page.waitForFunction(() => document.querySelectorAll(".modal-overlay").length === 0);
const clearToasts = () => page.evaluate(() => document.querySelectorAll(".toast").forEach((node) => node.remove()));
const waitToast = (text) => page.waitForFunction((wanted) => [...document.querySelectorAll(".toast-message")].some((node) => node.textContent.includes(wanted)), text);
const dialog = () => page.locator(".modal-overlay").last();
const dialogConfirm = () => dialog().locator(".modal-footer .btn-primary, .modal-footer .btn-danger").click();
const shot = async (name, options = {}) => {
  await clearToasts();
  await page.waitForTimeout(200);
  await page.screenshot({ path: path.join(screenshots, name), ...options });
};
async function logout(closeTargets) {
  await page.locator(".user-logout").click();
  await page.waitForSelector(".modal-overlay");
  await page.waitForTimeout(260);
  for (const checkbox of await page.locator("[data-logout-close]").all()) {
    await checkbox.setChecked(closeTargets.includes(await checkbox.getAttribute("value")));
  }
  await page.locator(".modal-overlay .modal-footer .btn-primary").click();
  await page.waitForSelector(".auth-shell");
  await noOverlay();
}
async function loginAccount(name) {
  await page.waitForSelector(".account-card");
  await page.locator(".account-card").filter({ hasText: name }).click();
  await page.waitForSelector(".app-shell");
  await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-running").length === 2);
}
async function gotoWorkOrders() {
  await page.locator("[data-route-link='workorders']").click();
  await page.waitForSelector("#wo-tabs .wo-tab");
}
async function openOrder(id) {
  await page.locator(".wo-order-card").filter({ hasText: id }).locator("[data-view-order]").click();
  await page.waitForSelector(".modal-overlay .wo-detail-head");
  await page.waitForTimeout(220);
}
async function orderAction(action) {
  await page.locator(`[data-order-action='${action}']`).click();
  await page.waitForFunction(() => document.querySelectorAll(".modal-overlay").length === 2);
}
async function waitOrderCard(id) {
  await page.locator(".wo-order-card").filter({ hasText: id }).waitFor();
}

const SIG = "工单E2E-循环泵";
const TECH_ID = "WO-E2E-MNT";
try {
  await step("fresh entry; register administrator through the identity UI", async () => {
    await page.goto(baseUrl, { waitUntil: "networkidle" });
    await page.waitForSelector(".auth-shell");
    assert.equal(await page.locator(".account-card").count(), 0, "work-order E2E requires a fresh runtime");
    await page.locator("[data-auth-tab='register']").click();
    await page.locator("#reg-name").fill("工单E2E管理员");
    await page.locator("#reg-employee").fill("WO-E2E-ADM");
    await page.locator("#reg-department").fill("集成测试实验室");
    await page.locator("#register-form button[type='submit']").click();
    await page.waitForSelector(".app-shell");
    await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-running").length === 2);
  });

  await step("admin registers a maintainer in the work-order roster via UI", async () => {
    await gotoWorkOrders();
    await page.locator("#wo-tabs [data-wo-tab='team']").click();
    await page.waitForSelector('[data-action="register-technician"]');
    await page.locator('[data-action="register-technician"]').first().click();
    await page.waitForSelector("#wo-tech-employee");
    await dialog().locator("#wo-tech-name").fill("工单E2E维修员");
    await dialog().locator("#wo-tech-employee").fill(TECH_ID);
    await dialog().locator("#wo-tech-department").fill("设备处");
    await dialog().locator("#wo-tech-skills").fill("循环泵，振动分析");
    await dialogConfirm();
    await noOverlay();
    await waitToast("登记为维修人员");
    await page.locator(".tech-card").filter({ hasText: TECH_ID }).waitFor();
    assert.match(await page.locator(".tech-card").innerText(), /启用[\s\S]*当班/);
  });

  let alertId;
  let alertOrderId;
  let manualOrderId;

  await step("real predictions create an alert; quick misjudgment feedback and linked work order work", async () => {
    const started = await apiCall("POST", "/api/acquisition/interval", { seconds: 0.05 });
    assert.equal(started.interval_seconds, 0.05);
    const firstEvent = (await apiCall("POST", "/api/acquisition/start", { profile_id: "lab_circulation_loop_skab", signature: SIG })).event;
    const streamId = firstEvent.stream_id;
    assert.equal(firstEvent.outcome_kind, "training");
    await poll(async () => {
      const models = (await apiCall("GET", "/api/models?status=training")).models;
      const model = models.find((item) => item.signature === SIG);
      return Boolean(model && model.training_samples >= 4);
    }, { label: "training samples" });
    await apiCall("POST", "/api/models/promote", { signature: SIG });
    await poll(async () => {
      const state = await apiCall("GET", "/api/work-orders/state");
      const device = state.devices.find((item) => item.signature === SIG);
      return Boolean(device && device.health.available && device.health.observation_count >= 2 && device.health.latest_observation.model_version === 1);
    }, { label: "work-order health for v1" });
    let alert = null;
    for (let attempt = 0; attempt < 50 && !alert; attempt += 1) {
      await apiCall("POST", "/api/acquisition/inject", { stream_id: streamId });
      const alerts = (await apiCall("GET", "/api/work-orders/alerts?active_only=1&limit=10")).alerts;
      alert = alerts.find((item) => ["open", "acknowledged"].includes(item.status)) || null;
    }
    assert.ok(alert, "real anomalous predictions did not generate an alert");
    alertId = alert.id;
    assert.equal(alert.responsible_employee_id, TECH_ID, "auto assignment should use the roster");
    assert.equal(alert.model_feedback?.available, true, "alert should expose a model feedback sample");
    const feedbackSampleId = alert.model_feedback.sample_id;
    const modelBefore = await apiCall("GET", `/api/models/detail?signature=${encodeURIComponent(SIG)}`);
    await page.locator("#wo-tabs [data-wo-tab='health']").click();
    await page.waitForSelector(".health-card");
    assert.match(await page.locator(".health-card").filter({ hasText: SIG }).innerText(), /健康|需关注|较差|危急/);
    await shot("13-workorders-health.png", { fullPage: true });
    await page.locator("#wo-tabs [data-wo-tab='alerts']").click();
    await page.waitForSelector(".alert-card");
    const alertCard = page.locator(".alert-card").filter({ hasText: alertId });
    assert.match(await alertCard.innerText(), /待处理|已确认/);
    await shot("14-workorders-alerts.png", { fullPage: true });
    await clearToasts();
    const feedbackButton = alertCard.locator("[data-alert-model-feedback]");
    assert.equal(await feedbackButton.isEnabled(), true);
    await feedbackButton.click();
    await page.waitForSelector(".modal-overlay");
    assert.match(
      await dialog().locator(".modal-body").innerText(),
      /真实正常、模型误报异常/,
    );
    await dialogConfirm();
    await noOverlay();
    await waitToast("正常值报错");
    await poll(
      async () => {
        const detail = await apiCall(
          "GET",
          `/api/models/detail?signature=${encodeURIComponent(SIG)}`,
        );
        return detail.model.active_version === modelBefore.model.active_version + 1;
      },
      { label: "alert quick feedback version" },
    );
    const modelAfter = await apiCall("GET", `/api/models/detail?signature=${encodeURIComponent(SIG)}`);
    assert.equal(modelAfter.model.feedback_count, 1);
    assert.equal(modelAfter.artifacts.find((item) => item.version === 2)?.feedback_count, 1);
    assert.equal(
      alert.model_feedback.sample_id,
      feedbackSampleId,
      "alert quick feedback must use the sample reference from the alert",
    );
    await clearToasts();
    if (await alertCard.locator("[data-alert-action='ack']").count()) {
      await alertCard.locator("[data-alert-action='ack']").click();
      await dialog().locator("#wo-dialog-note").fill("E2E 确认：值班人员已复核");
      await dialogConfirm();
      await noOverlay();
      await waitToast("已确认");
    }
    await clearToasts();
    await page.locator(".alert-card").filter({ hasText: alertId }).locator("[data-alert-action='convert']").click();
    await page.waitForSelector("#wo-convert-priority");
    await dialog().locator("#wo-convert-title").fill("E2E 转单：循环泵异常检查");
    await dialog().locator("#wo-convert-description").fill("由告警中心界面转为维修工单。");
    await dialogConfirm();
    await noOverlay();
    await waitToast(`已由告警 ${alertId} 创建工单`);
    const orders = (await apiCall("GET", "/api/work-orders?limit=200")).work_orders;
    const alertOrder = orders.find((item) => item.source_alert_id === alertId && item.status !== "cancelled");
    assert.ok(alertOrder, "converted work order missing");
    alertOrderId = alertOrder.id;

    await page.locator("#wo-tabs [data-wo-tab='orders']").click();
    await page.waitForSelector(".wo-order-card");
    await waitOrderCard(alertOrderId);
    await clearToasts();
    await page.locator('[data-action="create-work-order"]').first().click();
    await page.waitForSelector("#wo-new-signature");
    await dialog().locator("#wo-new-signature").fill("手动点检-真空泵-E2E");
    await dialog().locator("#wo-new-title").fill("冷却水阀定期检查");
    await dialog().locator("#wo-new-description").fill("由管理员在工单页面手工创建。");
    await dialog().locator("#wo-new-priority").selectOption("high");
    await dialogConfirm();
    await noOverlay();
    await waitToast("已创建");
    const afterCreate = (await apiCall("GET", "/api/work-orders?limit=200")).work_orders;
    const manual = afterCreate.find((item) => item.title === "冷却水阀定期检查");
    assert.ok(manual, "manual work order missing");
    manualOrderId = manual.id;
    assert.equal(manual.source, "manual");
    await waitOrderCard(manualOrderId);
  });

  await step("admin logs out without closing hosts; maintainer registers and logs in", async () => {
    await logout([]);
    await waitToast("后台进程保持运行");
    await page.locator("[data-auth-tab='register']").click();
    await page.locator("[data-role-option='maintenance']").click();
    await page.locator("#reg-name").fill("工单E2E维修员");
    await page.locator("#reg-employee").fill(TECH_ID);
    await page.locator("#reg-department").fill("设备处");
    await page.locator("#register-form button[type='submit']").click();
    await page.waitForSelector(".app-shell");
    await page.waitForFunction(() => document.querySelectorAll(".service-dot.state-running").length === 2);
    await gotoWorkOrders();
    await page.locator("#wo-tabs [data-wo-tab='orders']").click();
    await page.waitForSelector(".wo-order-card");
    await waitOrderCard(alertOrderId);
    await waitOrderCard(manualOrderId);
  });

  await step("maintainer accepts, records a part replacement and completes the alert work order", async () => {
    await openOrder(alertOrderId);
    await orderAction("accept");
    await dialogConfirm();
    await noOverlay();
    await waitToast(`已受理工单 ${alertOrderId}`);
    await waitOrderCard(alertOrderId);
    await openOrder(alertOrderId);
    await orderAction("record");
    await dialog().locator("#wo-record-kind").selectOption("part_replacement");
    await dialog().locator("#wo-parts-section").waitFor({ state: "visible" });
    await dialog().locator("[data-part='name']").fill("密封圈 40mm");
    await dialog().locator("[data-part='quantity']").fill("2");
    await dialog().locator("[data-part='unit']").fill("件");
    await dialog().locator("#wo-record-content").fill("更换冷却水阀密封圈并做泄漏测试，无渗漏。");
    await dialogConfirm();
    await noOverlay();
    await waitToast("添加备件更换记录");
    await waitOrderCard(alertOrderId);
    await openOrder(alertOrderId);
    await orderAction("complete");
    await dialog().locator("#wo-dialog-note").fill("更换密封圈并试运行 10 分钟，压力稳定、无渗漏。");
    await dialogConfirm();
    await noOverlay();
    await waitToast("已报工，等待管理员验收");
    await waitOrderCard(alertOrderId);
    const detail = await apiCall("GET", `/api/work-orders/${alertOrderId}`);
    assert.equal(detail.status, "completed");
    assert.equal(detail.repair_records.length, 1);
    assert.equal(detail.repair_records[0].kind, "part_replacement");
    await openOrder(alertOrderId);
    await shot("15-workorders-order.png", { fullPage: false });
    await page.locator("[data-wo-detail-close]").click();
    await noOverlay();
  });

  await step("maintainer claims and accepts the manual work order; marks notifications read", async () => {
    await openOrder(manualOrderId);
    await orderAction("claim");
    await dialogConfirm();
    await noOverlay();
    await waitToast(`已自领工单 ${manualOrderId}`);
    await waitOrderCard(manualOrderId);
    await openOrder(manualOrderId);
    await orderAction("accept");
    await dialogConfirm();
    await noOverlay();
    await waitToast(`已受理工单 ${manualOrderId}`);
    await waitOrderCard(manualOrderId);
    assert.equal((await apiCall("GET", `/api/work-orders/${manualOrderId}`)).status, "in_progress");
    const badge = page.locator("#notification-badge");
    await badge.waitFor({ state: "visible" });
    await page.locator("[data-shell-action='notifications']").click();
    await page.waitForSelector(".modal-overlay .notify-list");
    assert.equal(await page.locator("[data-notify-read]").count() > 0, true);
    await page.locator('[data-notify-action="read-all"]').click();
    await page.waitForFunction(() => document.querySelector('[data-notify-action="read-all"]')?.disabled === true);
    await page.locator("[data-notify-close]").click();
    await noOverlay();
    await page.waitForFunction(() => document.querySelector("#notification-badge")?.hasAttribute("hidden"));
  });

  await step("admin verifies the linked order, resolves its alert, cancels manual order and edits roster", async () => {
    await logout([]);
    await page.waitForSelector(".account-card");
    await loginAccount("工单E2E管理员");
    await gotoWorkOrders();
    await page.locator("#wo-tabs [data-wo-tab='orders']").click();
    await page.waitForSelector(".wo-order-card");
    await openOrder(alertOrderId);
    assert.equal(await page.locator("[data-order-action='verify']").count(), 1);
    await orderAction("verify");
    await dialog().locator("#wo-dialog-note").fill("E2E 验收通过，现场复查无渗漏。");
    await clearToasts();
    await dialogConfirm();
    await noOverlay();
    await waitToast("已验收关闭");
    const resolvedAlert = await apiCall("GET", `/api/work-orders/alerts/${alertId}`);
    assert.equal(resolvedAlert.status, "resolved");
    assert.equal(resolvedAlert.resolution.kind, "work_order_closed");
    assert.equal(resolvedAlert.resolution.work_order_id, alertOrderId);
    await page.locator("#wo-order-scope").selectOption("any");
    await page.waitForFunction((id) => {
      const card = [...document.querySelectorAll(".wo-order-card")].find((node) => node.textContent.includes(id));
      return Boolean(card && card.textContent.includes("已关闭"));
    }, alertOrderId);

    await openOrder(manualOrderId);
    assert.equal(await page.locator("[data-order-action='cancel']").count(), 1);
    await orderAction("cancel");
    await dialog().locator("#wo-dialog-note").fill("E2E：计划改期，取消工单");
    await clearToasts();
    await dialogConfirm();
    await noOverlay();
    await waitToast("已取消");
    await page.waitForFunction((id) => {
      const card = [...document.querySelectorAll(".wo-order-card")].find((node) => node.textContent.includes(id));
      return Boolean(card && card.textContent.includes("已取消"));
    }, manualOrderId);

    await page.locator("#wo-tabs [data-wo-tab='team']").click();
    await page.waitForSelector(".tech-card");
    await clearToasts();
    await page.locator("[data-edit-tech]").first().click();
    await dialog().locator("#wo-tech-duty").uncheck();
    await dialogConfirm();
    await noOverlay();
    await waitToast("档案已更新");
    await page.waitForFunction(() => document.querySelector(".tech-card")?.textContent.includes("非当班"));
    await clearToasts();
    await page.locator("[data-edit-tech]").first().click();
    await dialog().locator("#wo-tech-duty").check();
    await dialogConfirm();
    await noOverlay();
    await waitToast("档案已更新");
    await page.waitForFunction(() =>
      [...document.querySelectorAll(".tech-card .wo-tags .badge")].some(
        (node) => node.textContent.trim() === "当班",
      ),
    );

    await page.locator("#wo-tabs [data-wo-tab='health']").click();
    await page.waitForSelector("[data-action='view-policy']");
    await page.locator("[data-action='view-policy']").click();
    await page.waitForSelector(".modal-overlay .wo-detail-section");
    assert.match(await page.locator(".modal-overlay .modal-body").innerText(), /健康度计算[\s\S]*告警分级[\s\S]*SLA/);
    await page.locator(".modal-close").click();
    await noOverlay();

    await page.locator("#wo-tabs [data-wo-tab='stats']").click();
    await page.waitForSelector(".wo-metric-highlight");
    const statsText = await page.locator("#wo-content").innerText();
    assert.match(statsText, /平均修复时长（MTTR）/);
    assert.match(statsText, /密封圈 40mm/);
    assert.match(statsText, /已关闭/);
    await shot("16-workorders-stats.png", { fullPage: true });

    await clearToasts();
    await page.locator("[data-shell-action='notifications']").click();
    await page.waitForSelector(".modal-overlay .notify-list");
    assert.equal(await page.locator("[data-notify-read]").count() > 0, true);
    await page.locator('[data-notify-action="read-all"]').click();
    await page.waitForFunction(() => document.querySelector('[data-notify-action="read-all"]')?.disabled === true);
    await page.locator("[data-notify-close]").click();
    await noOverlay();
    await page.waitForFunction(() => document.querySelector("#notification-badge")?.hasAttribute("hidden"));
  });

  await step("no unexpected browser errors were logged", async () => {
    const pageErrors = consoleMessages.filter((message) => message.startsWith("pageerror:"));
    assert.deepEqual(pageErrors, []);
    assert.deepEqual(consoleMessages, []);
  });
  console.log(`WORK-ORDER E2E PASSED: ${passed.length} checks; screenshots in ${screenshots}`);
} catch (error) {
  console.error("WORK-ORDER E2E FAILED:", error);
  console.error("console messages:", consoleMessages);
  await page.screenshot({ path: path.join(screenshots, "workorders-e2e-failure.png"), fullPage: true }).catch(() => {});
  process.exitCode = 1;
} finally {
  await browser.close();
}
