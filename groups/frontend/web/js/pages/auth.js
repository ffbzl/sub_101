import { api } from "../api.js";
import { brandMark, icon } from "../icons.js";
import { setButtonBusy, spinner, toast } from "../ui.js";
import { escapeHtml, initialsOf } from "../utils.js";

const ROLE_FALLBACK = [
  {
    id: "system_admin",
    label: "系统管理员",
    short: "统筹平台",
    description: "管理模型全生命周期、数据接入、后台进程与操作审计。",
    glyph: "shield",
  },
  {
    id: "lab_admin",
    label: "实验室管理员",
    short: "掌管实验设备",
    description: "查看训练中模型，执行转正、再适应（重新训练）、版本回退与数据接入。",
    glyph: "flask",
  },
  {
    id: "maintenance",
    label: "维修人员",
    short: "观察运行状态",
    description: "只读查看运行中模型、原始异常判定与监测事件。",
    glyph: "wrench",
  },
];

function storyHtml() {
  return `<section class="auth-story" aria-label="平台介绍">
    <div class="story-top">
      <div class="brand brand-on-dark">
        ${brandMark(38)}
        <div class="brand-copy"><strong>衡析</strong><span>LAB MONITOR</span></div>
      </div>
      <span class="local-pill"><i></i>仅本机运行</span>
    </div>
    <div class="story-copy">
      <p class="story-eyebrow">ISOLATION FOREST · LAB EQUIPMENT</p>
      <h1>让异常，<br><em>有迹可循。</em></h1>
      <p class="story-lead">基于孤立森林的实验室设备异常监测平台。把原始异常分数、决策阈值与模型版本放回同一条时间线上。</p>
    </div>
    <div class="story-visual" aria-hidden="true">
      <div class="visual-caption"><span>RAW SCORE STREAM</span><span>界面示意 · 非实时数据</span></div>
      <svg viewBox="0 0 660 220" preserveAspectRatio="none">
        <defs>
          <linearGradient id="story-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stop-color="#daf36b" stop-opacity=".22"/>
            <stop offset="100%" stop-color="#daf36b" stop-opacity="0"/>
          </linearGradient>
        </defs>
        <g stroke="rgba(238,247,232,.1)" stroke-width="1">
          <path d="M0 44H660M0 88H660M0 132H660M0 176H660"/>
          <path d="M110 0V220M220 0V220M330 0V220M440 0V220M550 0V220"/>
        </g>
        <path d="M0 132H660" stroke="#daf36b" stroke-opacity=".55" stroke-width="1.4" stroke-dasharray="5 6"/>
        <path d="M0 170 C38 158 58 164 86 151 S138 131 168 143 S220 160 256 138 S304 116 344 128 S394 157 426 134 S468 91 498 108 S534 160 574 139 S622 103 660 119 L660 220 L0 220 Z" fill="url(#story-fill)"/>
        <path class="story-wave" d="M0 170 C38 158 58 164 86 151 S138 131 168 143 S220 160 256 138 S304 116 344 128 S394 157 426 134 S468 91 498 108 S534 160 574 139 S622 103 660 119" fill="none" stroke="#daf36b" stroke-width="2.2" vector-effect="non-scaling-stroke"/>
        <circle cx="168" cy="143" r="3.4" fill="#daf36b" stroke="#10241e" stroke-width="1.5"/>
        <circle cx="344" cy="128" r="3.4" fill="#daf36b" stroke="#10241e" stroke-width="1.5"/>
        <circle cx="498" cy="108" r="13" fill="#f05a36" fill-opacity=".17"/>
        <circle cx="498" cy="108" r="5" fill="#f05a36" stroke="#fdfbf2" stroke-width="1.8"/>
        <circle cx="574" cy="139" r="3.4" fill="#daf36b" stroke="#10241e" stroke-width="1.5"/>
      </svg>
      <div class="visual-callout"><span>模型判异</span><strong>score ≥ threshold</strong></div>
    </div>
    <div class="story-points">
      <div class="story-point"><b>01</b><div><strong>看得见</strong><span>原始异常分数与当时阈值</span></div></div>
      <div class="story-point"><b>02</b><div><strong>调得准</strong><span>运行样本入集，再适应重新训练</span></div></div>
      <div class="story-point"><b>03</b><div><strong>可追溯</strong><span>每次再适应保存新版本</span></div></div>
    </div>
    <footer class="story-footer">异常判定来自模型模块原始输出 · 不替代告警工单等其他小组职责</footer>
  </section>`;
}

function loadingPanelHtml() {
  return `<div class="auth-card auth-card-loading"><div class="auth-loader">${spinner(24)}<span>正在读取本机身份…</span></div></div>`;
}

function errorPanelHtml(message) {
  return `<div class="auth-card auth-card-error">
    <span class="auth-error-icon">${icon("alert", { size: 22 })}</span>
    <h2>本机身份暂时无法读取</h2>
    <p>${escapeHtml(message)}</p>
    <button type="button" class="btn btn-primary" data-retry-options>${icon("refresh", { size: 16 })}再次读取</button>
  </div>`;
}

function roleOptionHtml(role, { active, count = null, compact = false } = {}) {
  return `<button type="button" class="role-option ${active ? "is-active" : ""} ${compact ? "is-compact" : ""}" data-role-option="${escapeHtml(role.id)}" aria-pressed="${active ? "true" : "false"}" title="${escapeHtml(role.description || "")}">
    <span class="role-glyph">${icon(role.glyph || "user", { size: compact ? 17 : 20 })}</span>
    <span class="role-copy"><strong>${escapeHtml(role.label)}</strong><small>${escapeHtml(role.short || "")}</small></span>
    ${compact ? (active ? `<span class="role-check">${icon("check", { size: 15 })}</span>` : "") : `<span class="role-count">${count ?? 0}</span>`}
  </button>`;
}

function authPanelHtml(options, mode, activeRole, draft) {
  const roles = options.roles?.length ? options.roles : ROLE_FALLBACK;
  const accounts = options.accounts || [];
  const roleAccounts = accounts.filter((account) => account.role === activeRole);
  const activeRoleInfo = roles.find((role) => role.id === activeRole) || roles[0];
  let content = "";
  if (mode === "login") {
    content = `
      <p class="auth-step"><span>01</span> 选择身份类型</p>
      <div class="role-grid" role="group" aria-label="选择身份类型">
        ${roles.map((role) => roleOptionHtml(role, { active: role.id === activeRole, count: accounts.filter((item) => item.role === role.id).length })).join("")}
      </div>
      <p class="auth-step auth-step-spaced"><span>02</span> 选择本机账号 <em>${escapeHtml(activeRoleInfo.label)}</em></p>
      ${
        roleAccounts.length
          ? `<div class="account-list">
              ${roleAccounts
                .map(
                  (account) => `<button type="button" class="account-card" data-account="${escapeHtml(account.id)}">
                    <span class="avatar">${escapeHtml(initialsOf(account.name))}</span>
                    <span class="account-copy">
                      <strong>${escapeHtml(account.name)}</strong>
                      <span>工号 ${escapeHtml(account.employee_id)}${account.department ? ` · ${escapeHtml(account.department)}` : ""}</span>
                    </span>
                    <span class="account-arrow">${icon("arrowRight", { size: 17 })}</span>
                  </button>`,
                )
                .join("")}
            </div>
            <div id="auth-error" class="form-error" role="alert" hidden></div>
            <p class="auth-microcopy">${icon("lock", { size: 13 })} 当前阶段不设密码，点击账号即可进入。</p>`
          : `<div class="account-empty">
              <span class="empty-icon">${icon(activeRoleInfo.glyph || "user", { size: 20 })}</span>
              <strong>这个身份还没有本机账号</strong>
              <p>注册只保存姓名、工号与部门，不会上传到外部。</p>
              <button type="button" class="btn btn-secondary btn-sm" data-goto-register>${icon("plus", { size: 15 })}注册该身份</button>
            </div>`
      }`;
  } else {
    content = `
      <form id="register-form" class="register-form" autocomplete="off" novalidate>
        <p class="auth-step"><span>01</span> 选择身份类型</p>
        <div class="role-grid role-grid-compact" role="group" aria-label="选择注册身份">
          ${roles.map((role) => roleOptionHtml(role, { active: role.id === activeRole, compact: true })).join("")}
        </div>
        <div class="auth-form-grid">
          <div class="form-field">
            <label for="reg-name" class="field-label">姓名</label>
            <input id="reg-name" name="name" class="field-input" type="text" value="${escapeHtml(draft.name)}" placeholder="如：林知远" maxlength="32" minlength="2" required>
          </div>
          <div class="form-field">
            <label for="reg-employee" class="field-label">工号</label>
            <input id="reg-employee" name="employee_id" class="field-input" type="text" value="${escapeHtml(draft.employee_id)}" placeholder="如：LAB-2026-01" maxlength="24" pattern="[A-Za-z0-9][A-Za-z0-9_\\-]{1,23}" title="2–24 位字母、数字、短横线或下划线，以字母或数字开头" required>
          </div>
        </div>
        <div class="form-field">
          <label for="reg-department" class="field-label">所属实验室 / 部门 <span class="field-optional">选填</span></label>
          <input id="reg-department" name="department" class="field-input" type="text" value="${escapeHtml(draft.department)}" placeholder="如：过程控制实验室" maxlength="48">
        </div>
        <div class="auth-note">
          <span>${icon("lock", { size: 16 })}</span>
          <p><strong>本机身份 · 不设置密码</strong><span>当前阶段仅在本机保存姓名、工号、身份与部门；请勿填入真实敏感信息。</span></p>
        </div>
        <div id="auth-error" class="form-error" role="alert" hidden></div>
        <button type="submit" class="btn btn-primary btn-block auth-submit">${icon("arrowRight", { size: 17 })}创建身份并进入</button>
        <p class="auth-switch">已有本机账号？<button type="button" class="btn-link" data-auth-tab="login">返回登录</button></p>
      </form>`;
  }
  return `<div class="auth-card" aria-labelledby="auth-title">
    <div class="auth-card-head">
      <p class="eyebrow">IDENTITY GATE</p>
      <h2 id="auth-title">选择身份，进入监测台</h2>
      <p>${escapeHtml(activeRoleInfo.description || "本机身份入口，不设置密码。")}</p>
    </div>
    <div class="auth-tabs" role="tablist" aria-label="登录或注册">
      <button type="button" class="auth-tab ${mode === "login" ? "is-active" : ""}" data-auth-tab="login" role="tab" aria-selected="${mode === "login"}">登录</button>
      <button type="button" class="auth-tab ${mode === "register" ? "is-active" : ""}" data-auth-tab="register" role="tab" aria-selected="${mode === "register"}">注册</button>
    </div>
    <div class="auth-tabpanel" role="tabpanel">
      ${content}
    </div>
  </div>`;
}

function fullShellHtml(panelHtml) {
  return `<div class="auth-shell">
    ${storyHtml()}
    <main class="auth-panel">
      <div class="auth-panel-top"><span><i></i>本地服务 · 127.0.0.1</span><span>v0.5.0</span></div>
      <div class="auth-panel-inner">
        ${panelHtml}
        <p class="auth-footnote">${icon("info", { size: 13 })} 身份信息仅保存在这台电脑，不发送到外部服务。</p>
      </div>
    </main>
  </div>`;
}

export async function mountAuth(root, ctx) {
  document.title = "身份入口 · 衡析";
  let options = null;
  let loadError = null;
  let mode = "login";
  let activeRole = "system_admin";
  const draft = { name: "", employee_id: "", department: "" };

  function render() {
    const panel = loadError
      ? errorPanelHtml(loadError)
      : options
        ? authPanelHtml(options, mode, activeRole, draft)
        : loadingPanelHtml();
    root.innerHTML = fullShellHtml(panel);
    bindShell();
  }

  function showError(message) {
    const el = root.querySelector("#auth-error");
    if (!el) return;
    el.hidden = !message;
    el.textContent = message || "";
  }

  async function loadOptions() {
    loadError = null;
    render();
    try {
      options = await api("/api/auth/options", { redirectOnUnauthorized: false });
    } catch (error) {
      loadError = error.message || "无法读取本机身份";
      render();
      return false;
    }
    render();
    return true;
  }

  async function login(button) {
    const userId = button.dataset.account;
    if (!userId) return;
    showError("");
    setButtonBusy(button, true, "正在进入…");
    try {
      const session = await api("/api/auth/login", {
        method: "POST",
        body: { user_id: userId },
        redirectOnUnauthorized: false,
      });
      const account = options?.accounts?.find((item) => item.id === userId);
      await ctx.onAuthenticated(session, { mode: "login", name: account?.name });
    } catch (error) {
      setButtonBusy(button, false);
      showError(error.message || "登录失败，请重试");
    }
  }

  async function register(form) {
    showError("");
    if (!form.checkValidity()) {
      form.reportValidity();
      return;
    }
    const submit = form.querySelector('button[type="submit"]');
    const payload = {
      name: form.elements.name.value,
      employee_id: form.elements.employee_id.value,
      department: form.elements.department.value,
      role: activeRole,
    };
    setButtonBusy(submit, true, "正在创建身份…");
    try {
      const session = await api("/api/auth/register", {
        method: "POST",
        body: payload,
        redirectOnUnauthorized: false,
      });
      toast(`已创建本机身份「${payload.name}」`, "success");
      await ctx.onAuthenticated(session, { mode: "register", name: payload.name });
    } catch (error) {
      setButtonBusy(submit, false);
      showError(error.message || "注册失败，请重试");
    }
  }

  function bindShell() {
    const shell = root.querySelector(".auth-shell");
    if (!shell) return;
    shell.addEventListener("click", (event) => {
      const target = event.target.closest("button");
      if (!target) return;
      if (target.dataset.retryOptions !== undefined) {
        loadOptions();
        return;
      }
      if (target.dataset.authTab) {
        if (mode !== target.dataset.authTab) {
          mode = target.dataset.authTab;
          if (mode === "login" && options) activeRole = activeRole || options.roles?.[0]?.id;
          render();
        }
        return;
      }
      if (target.dataset.roleOption) {
        activeRole = target.dataset.roleOption;
        render();
        return;
      }
      if (target.dataset.gotoRegister !== undefined) {
        mode = "register";
        render();
        setTimeout(() => root.querySelector("#reg-name")?.focus(), 30);
        return;
      }
      if (target.dataset.account) {
        login(target);
      }
    });
    shell.addEventListener("input", (event) => {
      const field = event.target;
      if (field instanceof HTMLInputElement && field.name in draft) {
        draft[field.name] = field.value;
        showError("");
      }
    });
    shell.addEventListener("submit", (event) => {
      const form = event.target;
      if (form instanceof HTMLFormElement && form.id === "register-form") {
        event.preventDefault();
        register(form);
      }
    });
  }

  render();
  await loadOptions();
}
