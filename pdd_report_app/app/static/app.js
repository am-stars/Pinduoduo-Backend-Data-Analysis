const state = { health: null, dashboard: null, slots: [], models: [], presets: [], bots: [], chats: [], runs: [], storage: {} };
const DEFAULT_FEISHU_MESSAGE_TEMPLATE = "拼多多商品推广报告已生成：{slot}";
const $ = (id) => document.getElementById(id);
const field = (form, name) => form.elements.namedItem(name);

async function request(path, options = {}) {
  const res = await fetch(path, { headers: {"Content-Type": "application/json"}, ...options });
  if (!res.ok) {
    let message = await res.text();
    try {
      const body = JSON.parse(message);
      message = Array.isArray(body.detail)
        ? body.detail.map(item => item.msg || JSON.stringify(item)).join("\n")
        : body.detail || message;
    } catch (_) {}
    const error = new Error(message);
    error.status = res.status;
    throw error;
  }
  return res.status === 204 ? null : res.json();
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function showNotice(message, kind = "info") {
  const node = $("notice");
  node.textContent = message;
  node.className = `notice ${kind}`;
  node.hidden = false;
  clearTimeout(showNotice.timer);
  showNotice.timer = setTimeout(() => { node.hidden = true; }, 6000);
}
function statusLabel(status) {
  return ({success:"成功", success_with_warning:"部分成功", failed:"失败", running:"运行中"})[status] || status || "—";
}
function triggerLabel(source) {
  return ({manual:"手动", scheduled:"定时", catchup:"启动补跑"})[source] || source || "—";
}
function formatDate(value) {
  if (!value) return "—";
  return String(value).replace("T", " ").slice(0, 16);
}
function formatDuration(value) {
  if (value == null) return "—";
  return value < 60 ? `${Math.round(value)} 秒` : `${Math.floor(value / 60)}分 ${Math.round(value % 60)}秒`;
}
function empty(text) { return `<div class="empty">${escapeHtml(text)}</div>`; }
function renderFeishuMessage(template, slotName, now = new Date()) {
  const date = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  const time = `${String(now.getHours()).padStart(2, "0")}:${String(now.getMinutes()).padStart(2, "0")}`;
  return String(template || DEFAULT_FEISHU_MESSAGE_TEMPLATE)
    .replaceAll("{slot}", slotName || "时段名称")
    .replaceAll("{date}", date)
    .replaceAll("{time}", time);
}

async function loadAll({quiet = false} = {}) {
  if (!quiet) $("refreshBtn").disabled = true;
  try {
    const [health, dashboard, slots, models, presets, bots, chats, runs, storage] = await Promise.all([
      request("/api/health"), request("/api/dashboard"), request("/api/slots"),
      request("/api/model-profiles"), request("/api/model-presets"), request("/api/feishu-bots"),
      request("/api/feishu-chats"), request("/api/runs"), request("/api/system/storage")
    ]);
    Object.assign(state, {health, dashboard, slots, models, presets, bots, chats, runs, storage});
    renderAll();
    $("serviceDot").classList.add("ok");
    $("serviceText").textContent = "服务正常";
    $("serviceRoot").textContent = health.root;
  } catch (error) {
    $("serviceText").textContent = "连接失败";
    showNotice(`数据加载失败：${error.message}`, "error");
    throw error;
  } finally {
    $("refreshBtn").disabled = false;
    $("appLoader").classList.add("done");
  }
}

function renderAll() {
  renderDashboard(); renderSlots(); renderModels(); renderFeishu(); renderRuns(); renderStorage();
  if (!["slotDialog", "modelDialog", "chatDialog"].some(id => $(id).open)) populateSelects();
}

function renderStorage() {
  const labels = {business:"业务根目录",screenshots:"截图目录",archive:"归档目录",reports:"报告目录",database:"配置数据库",logs:"运行日志"};
  $("storageLocations").innerHTML = Object.entries(state.storage).map(([key,item]) => `<div class="storage-item"><strong>${labels[key] || key}</strong><small title="${escapeHtml(item.path)}">${escapeHtml(item.path)}</small><div class="entity-actions"><button class="button secondary small" data-action="open-location" data-key="${key}">打开</button><button class="text-button" data-action="copy-location" data-path="${escapeHtml(item.path)}">复制路径</button></div></div>`).join("");
}

function renderDashboard() {
  const d = state.dashboard;
  const latest = d.latest_run;
  const cards = [
    ["启用任务", d.enabled_slots, `${d.schedule_count} 个每日时间点`],
    ["下次运行", d.next_run ? formatDate(d.next_run).slice(5) : "暂无", d.timezone],
    ["默认模型", d.default_model?.model || "未设置", d.default_model?.name || "请先配置"],
    ["飞书目标", d.feishu_target_count, "已启用机器人与群"]
  ];
  $("summaryCards").innerHTML = cards.map(([label, value, hint]) => `<article class="stat-card"><span class="label">${escapeHtml(label)}</span><strong class="value">${escapeHtml(value)}</strong><small>${escapeHtml(hint)}</small></article>`).join("");
  const upcoming = [...state.slots].filter(s => s.enabled && s.next_run).sort((a,b) => a.next_run.localeCompare(b.next_run)).slice(0, 5);
  $("upcomingRuns").innerHTML = upcoming.length ? upcoming.map(slot => `<div class="stack-item"><div><strong>${escapeHtml(slot.name)}</strong><small>${escapeHtml(slot.folder_path)}</small></div><div><span class="badge primary">${formatDate(slot.next_run)}</span></div></div>`).join("") : empty("暂无已启用的定时任务");
  $("latestActivity").innerHTML = latest ? `<div class="entity-body"><div class="inline-meta"><strong>${escapeHtml(latest.slot_name)}</strong><span class="status ${escapeHtml(latest.status)}">${statusLabel(latest.status)}</span></div><div class="meta-row"><b>触发方式</b>${triggerLabel(latest.trigger_source)}</div><div class="meta-row"><b>开始时间</b>${formatDate(latest.started_at)}</div><div class="meta-row"><b>执行耗时</b>${formatDuration(latest.duration_seconds)}</div></div><button class="button secondary small" data-action="run-detail" data-id="${latest.id}">查看详情</button>` : empty("还没有运行记录");
}

function renderSlots() {
  $("slotCards").innerHTML = state.slots.length ? state.slots.map(slot => {
    const run = slot.last_run;
    return `<article class="entity-card"><div class="entity-head"><div><h3>${escapeHtml(slot.name)}</h3><p>${escapeHtml(slot.folder_path)}</p></div><span class="badge ${slot.enabled ? "success" : ""}">${slot.enabled ? "已启用" : "已停用"}</span></div><div class="entity-body"><div class="meta-row"><b>运行时间</b><div class="time-tags">${slot.run_times.map(t => `<span class="time-tag">${escapeHtml(t)}</span>`).join("")}</div></div><div class="meta-row"><b>分析模型</b>${escapeHtml(slot.model_profile_name || "全局默认模型")}</div><div class="meta-row"><b>飞书提示</b>${escapeHtml(renderFeishuMessage(slot.feishu_message_template, slot.name))}</div><div class="meta-row"><b>发送群</b>${slot.feishu_chat_ids.length} 个目标</div><div class="meta-row"><b>下次运行</b>${formatDate(slot.next_run)}</div><div class="meta-row"><b>最近结果</b>${run ? `<span class="status ${escapeHtml(run.status)}">${statusLabel(run.status)}</span>` : "尚未运行"}</div></div><div class="entity-actions"><button class="button primary small" data-action="run-slot" data-id="${slot.id}">立即运行</button><button class="button secondary small" data-action="edit-slot" data-id="${slot.id}">编辑</button><button class="button danger small" data-action="delete-slot" data-id="${slot.id}">删除</button></div></article>`;
  }).join("") : empty("尚未创建时段任务");
}

function renderModels() {
  $("modelCards").innerHTML = state.models.length ? state.models.map(model => `<article class="entity-card"><div class="entity-head"><div><h3>${escapeHtml(model.name)}</h3><p>${escapeHtml(model.provider)} · ${escapeHtml(model.base_url)}</p></div><div class="time-tags">${model.is_default ? '<span class="badge primary">全局默认</span>' : ''}<span class="badge ${model.enabled ? "success" : ""}">${model.enabled ? "可用" : "停用"}</span></div></div><div class="entity-body"><div class="meta-row"><b>模型</b>${escapeHtml(model.model)}</div><div class="meta-row"><b>凭证</b>${escapeHtml(model.api_key_display)}</div><div class="meta-row"><b>超时</b>${model.timeout_seconds} 秒</div></div><div class="entity-actions"><button class="button primary small" data-action="test-model" data-id="${model.id}">能力测试</button><button class="button secondary small" data-action="fetch-models" data-id="${model.id}">获取列表</button>${model.is_default ? '' : `<button class="button secondary small" data-action="default-model" data-id="${model.id}">设为默认</button>`}<button class="button secondary small" data-action="edit-model" data-id="${model.id}">编辑</button><button class="button danger small" data-action="delete-model" data-id="${model.id}">删除</button></div></article>`).join("") : empty("尚未配置模型");
}

function renderFeishu() {
  $("botCards").innerHTML = state.bots.length ? state.bots.map(bot => `<div class="stack-item"><div><strong>${escapeHtml(bot.name)}</strong><small>App ID：${escapeHtml(bot.app_id_display)} · ${bot.enabled ? "已启用" : "已停用"}</small></div><div class="entity-actions"><button class="button secondary small" data-action="test-bot" data-id="${bot.id}">测试</button><button class="button secondary small" data-action="edit-bot" data-id="${bot.id}">编辑</button><button class="button danger small" data-action="delete-bot" data-id="${bot.id}">删除</button></div></div>`).join("") : empty("尚未添加机器人");
  $("chatCards").innerHTML = state.chats.length ? state.chats.map(chat => `<div class="stack-item"><div><strong>${escapeHtml(chat.name)}</strong><small>${escapeHtml(chat.bot_name)} · ${escapeHtml(chat.chat_id)} · ${chat.enabled && chat.bot_enabled ? "已启用" : "已停用"}</small></div><div class="entity-actions"><button class="button primary small" data-action="test-chat" data-id="${chat.id}">测试发送</button><button class="button secondary small" data-action="edit-chat" data-id="${chat.id}">编辑</button><button class="button danger small" data-action="delete-chat" data-id="${chat.id}">删除</button></div></div>`).join("") : empty("尚未添加发送群");
}

function renderRuns() {
  $("runsBody").innerHTML = state.runs.length ? state.runs.map(run => `<tr><td>#${run.id}</td><td>${escapeHtml(run.slot_name)}</td><td>${triggerLabel(run.trigger_source)}</td><td><span class="status ${escapeHtml(run.status)}">${statusLabel(run.status)}</span></td><td>${formatDate(run.started_at)}</td><td>${formatDuration(run.duration_seconds)}</td><td><button class="button secondary small" data-action="run-detail" data-id="${run.id}">详情</button></td></tr>`).join("") : `<tr><td colspan="7">${empty("暂无运行记录")}</td></tr>`;
}

function populateSelects() {
  $("slotModelSelect").innerHTML = '<option value="">使用全局默认模型</option>' + state.models.filter(m => m.enabled).map(m => `<option value="${m.id}">${escapeHtml(m.name)} · ${escapeHtml(m.model)}</option>`).join("");
  $("slotChatOptions").innerHTML = state.chats.filter(c => c.enabled && c.bot_enabled).length ? state.chats.filter(c => c.enabled && c.bot_enabled).map(c => `<label class="check-option"><input type="checkbox" name="feishu_chat_ids" value="${c.id}"><span>${escapeHtml(c.name)}<small>${escapeHtml(c.bot_name)}</small></span></label>`).join("") : '<span class="field-hint">暂无可用群，可稍后配置</span>';
  $("providerSelect").innerHTML = state.presets.map(p => `<option value="${escapeHtml(p.id)}">${escapeHtml(p.name)}</option>`).join("");
  $("chatBotSelect").innerHTML = state.bots.map(b => `<option value="${b.id}">${escapeHtml(b.name)}</option>`).join("");
}

function addTime(value = "09:00") {
  const row = document.createElement("div");
  row.className = "time-entry";
  row.innerHTML = `<input type="time" name="run_time_item" value="${escapeHtml(value)}" required><button type="button" aria-label="删除时间">×</button>`;
  row.querySelector("button").addEventListener("click", () => { if ($("timeList").children.length > 1) row.remove(); });
  $("timeList").appendChild(row);
}

function resetForm(form) {
  form.reset(); form.querySelector('[name="id"]').value = "";
  const error = form.querySelector("[data-error]"); if (error) error.textContent = "";
}
function updateFeishuMessagePreview() {
  const form = $("slotForm");
  const template = field(form, "feishu_message_template").value;
  const slotName = field(form, "name").value.trim() || "时段名称";
  $("feishuMessagePreview").textContent = `发送预览：${renderFeishuMessage(template, slotName)}`;
}
function openSlot(slot = null) {
  const form = $("slotForm"); resetForm(form); $("timeList").innerHTML = ""; populateSelects();
  $("slotDialogTitle").textContent = slot ? "编辑时段任务" : "新建时段任务";
  if (slot) {
    field(form, "id").value = slot.id; field(form, "name").value = slot.name; field(form, "folder_path").value = slot.folder_path;
    field(form, "model_profile_id").value = slot.model_profile_id || ""; field(form, "enabled").checked = Boolean(slot.enabled);
    field(form, "feishu_message_template").value = slot.feishu_message_template || DEFAULT_FEISHU_MESSAGE_TEMPLATE;
    slot.run_times.forEach(addTime);
    slot.feishu_chat_ids.forEach(id => { const input = form.querySelector(`[name="feishu_chat_ids"][value="${id}"]`); if (input) input.checked = true; });
    inspectFolder(slot.folder_path);
  } else { field(form, "enabled").checked = true; field(form, "feishu_message_template").value = DEFAULT_FEISHU_MESSAGE_TEMPLATE; addTime("09:00"); $("folderInspect").textContent = "留空会自动创建截图、归档和报告目录；首次成功运行后会生成“往前截图”"; }
  updateFeishuMessagePreview();
  $("slotDialog").showModal();
}
function openModel(model = null) {
  const form = $("modelForm"); resetForm(form); populateSelects();
  $("modelDialogTitle").textContent = model ? "编辑模型" : "添加模型";
  field(form, "api_key_env").required = !model;
  if (model) {
    field(form, "id").value = model.id; field(form, "name").value = model.name; field(form, "provider").value = model.provider;
    field(form, "base_url").value = model.base_url; field(form, "model").value = model.model; field(form, "api_key_env").value = "";
    field(form, "api_key_env").placeholder = `留空保持不变（当前：${model.api_key_display}）`;
    field(form, "timeout_seconds").value = model.timeout_seconds; field(form, "enabled").checked = Boolean(model.enabled); field(form, "is_default").checked = Boolean(model.is_default);
  } else { applyPreset(state.presets[0]); field(form, "enabled").checked = true; field(form, "api_key_env").placeholder = "例如 OPENAI_API_KEY"; }
  $("modelDialog").showModal();
}
function openBot(bot = null) {
  const form = $("botForm"); resetForm(form); $("botDialogTitle").textContent = bot ? "编辑机器人" : "添加机器人";
  field(form, "app_id_env").required = !bot; field(form, "app_secret_env").required = !bot;
  if (bot) { field(form, "id").value = bot.id; field(form, "name").value = bot.name; field(form, "app_id_env").value = ""; field(form, "app_secret_env").value = ""; field(form, "app_id_env").placeholder = `留空保持 ${bot.app_id_display}`; field(form, "app_secret_env").placeholder = `留空保持 ${bot.app_secret_display}`; field(form, "enabled").checked = Boolean(bot.enabled); }
  else { field(form, "enabled").checked = true; field(form, "app_id_env").placeholder = "FEISHU_APP_ID"; field(form, "app_secret_env").placeholder = "FEISHU_APP_SECRET"; }
  $("botDialog").showModal();
}
function openChat(chat = null) {
  const form = $("chatForm"); resetForm(form); populateSelects(); $("chatDialogTitle").textContent = chat ? "编辑发送群" : "添加发送群";
  if (!state.bots.length) { showNotice("请先添加飞书应用机器人", "error"); return; }
  if (chat) { field(form, "id").value = chat.id; field(form, "bot_id").value = chat.bot_id; field(form, "name").value = chat.name; field(form, "chat_id").value = chat.chat_id; field(form, "enabled").checked = Boolean(chat.enabled); }
  else field(form, "enabled").checked = true;
  $("chatDialog").showModal();
}

function applyPreset(preset) {
  if (!preset) return;
  const form = $("modelForm");
  if (preset.base_url) field(form, "base_url").value = preset.base_url;
  if (!field(form, "api_key_env").value) field(form, "api_key_env").value = preset.key_hint;
}

async function inspectFolder(path) {
  const hint = $("folderInspect");
  if (!path) { hint.textContent = "留空会自动创建截图、归档和报告目录；首次成功运行后会生成“往前截图”"; hint.className = "field-hint"; return; }
  hint.textContent = "正在检查目录..."; hint.className = "field-hint";
  try {
    const info = await request(`/api/folders/inspect?path=${encodeURIComponent(path)}`);
    if (!info.exists || !info.is_directory || !info.readable) {
      hint.textContent = "目录不存在或不可读取；保存时会尝试创建"; hint.className = "field-hint bad";
    } else if (info.complete && info.writable) {
      hint.textContent = `检查通过：${info.image_count} 张图片，最新完整组 ${info.latest_group_key}`; hint.className = "field-hint good";
    } else if (!info.writable) {
      hint.textContent = "目录可读取但不可写入，运行后将无法归档截图"; hint.className = "field-hint bad";
    } else {
      hint.textContent = `目录可用，识别 ${info.recognized_count} 张；缺少：${info.missing.join("、") || "完整同批截图"}`; hint.className = "field-hint bad";
    }
  } catch (error) { hint.textContent = error.message; hint.className = "field-hint bad"; }
}

async function submitJson(form, path, payload, method) {
  const errorNode = form.querySelector("[data-error]"); errorNode.textContent = "";
  const submit = form.querySelector('[type="submit"]'); submit.disabled = true;
  try { await request(path, {method, body: JSON.stringify(payload)}); form.closest("dialog").close(); await loadAll({quiet:true}); showNotice("配置已保存", "success"); }
  catch (error) { errorNode.textContent = error.message; }
  finally { submit.disabled = false; }
}

$("slotForm").addEventListener("submit", event => {
  event.preventDefault(); const form = event.currentTarget; const fd = new FormData(form); const id = fd.get("id");
  const payload = {name: fd.get("name"), folder_path: fd.get("folder_path") || null, run_times: fd.getAll("run_time_item"), enabled: fd.get("enabled") === "on", model_profile_id: fd.get("model_profile_id") ? Number(fd.get("model_profile_id")) : null, feishu_chat_ids: fd.getAll("feishu_chat_ids").map(Number), feishu_message_template: fd.get("feishu_message_template")};
  submitJson(form, id ? `/api/slots/${id}` : "/api/slots", payload, id ? "PATCH" : "POST");
});
$("modelForm").addEventListener("submit", event => {
  event.preventDefault(); const form = event.currentTarget; const fd = new FormData(form); const id = fd.get("id");
  const payload = {name: fd.get("name"), provider: fd.get("provider"), base_url: fd.get("base_url"), model: fd.get("model"), timeout_seconds: Number(fd.get("timeout_seconds")), enabled: fd.get("enabled") === "on", is_default: fd.get("is_default") === "on"};
  if (fd.get("api_key_env")) payload.api_key_env = fd.get("api_key_env");
  submitJson(form, id ? `/api/model-profiles/${id}` : "/api/model-profiles", payload, id ? "PATCH" : "POST");
});
$("botForm").addEventListener("submit", event => {
  event.preventDefault(); const form = event.currentTarget; const fd = new FormData(form); const id = fd.get("id");
  const payload = {name: fd.get("name"), enabled: fd.get("enabled") === "on"};
  if (fd.get("app_id_env")) payload.app_id_env = fd.get("app_id_env"); if (fd.get("app_secret_env")) payload.app_secret_env = fd.get("app_secret_env");
  submitJson(form, id ? `/api/feishu-bots/${id}` : "/api/feishu-bots", payload, id ? "PATCH" : "POST");
});
$("chatForm").addEventListener("submit", event => {
  event.preventDefault(); const form = event.currentTarget; const fd = new FormData(form); const id = fd.get("id");
  submitJson(form, id ? `/api/feishu-chats/${id}` : "/api/feishu-chats", {bot_id:Number(fd.get("bot_id")), name:fd.get("name"), chat_id:fd.get("chat_id"), enabled:fd.get("enabled") === "on"}, id ? "PATCH" : "POST");
});

$("addTimeBtn").addEventListener("click", () => addTime("12:00"));
field($("slotForm"), "name").addEventListener("input", updateFeishuMessagePreview);
field($("slotForm"), "feishu_message_template").addEventListener("input", updateFeishuMessagePreview);
$("providerSelect").addEventListener("change", event => applyPreset(state.presets.find(p => p.id === event.target.value)));
field($("slotForm"), "folder_path").addEventListener("change", event => inspectFolder(event.target.value));
$("pickFolderBtn").addEventListener("click", async () => {
  const btn = $("pickFolderBtn"); btn.disabled = true;
  try { const folderInput = field($("slotForm"), "folder_path"); const result = await request("/api/system/select-folder", {method:"POST", body:JSON.stringify({initial_path:folderInput.value})}); if (result.selected) { folderInput.value = result.path; await inspectFolder(result.path); } }
  catch (error) { showNotice(error.message, "error"); } finally { btn.disabled = false; }
});

document.addEventListener("click", async event => {
  const closer = event.target.closest("[data-close]");
  if (closer) { closer.closest("dialog").close(); return; }
  const open = event.target.closest("[data-open]");
  if (open) { const id = open.dataset.open; if (id === "slotDialog") openSlot(); if (id === "modelDialog") openModel(); if (id === "botDialog") openBot(); if (id === "chatDialog") openChat(); return; }
  const button = event.target.closest("[data-action]"); if (!button) return;
  const id = Number(button.dataset.id), action = button.dataset.action;
  const find = (items) => items.find(item => item.id === id);
  try {
    if (action === "open-location") { await request("/api/system/open-location", {method:"POST", body:JSON.stringify({key:button.dataset.key})}); return; }
    if (action === "copy-location") { await navigator.clipboard.writeText(button.dataset.path); showNotice("路径已复制", "success"); return; }
    if (action === "edit-slot") return openSlot(find(state.slots));
    if (action === "edit-model") return openModel(find(state.models));
    if (action === "edit-bot") return openBot(find(state.bots));
    if (action === "edit-chat") return openChat(find(state.chats));
    if (action.startsWith("delete-") && !confirm("确定删除这项配置吗？此操作不能撤销。")) return;
    button.disabled = true;
    if (action === "run-slot") { await request(`/api/slots/${id}/run`, {method:"POST"}); showNotice("任务已加入后台队列", "success"); setTimeout(() => loadAll({quiet:true}), 1200); return; }
    if (action === "delete-slot") await request(`/api/slots/${id}`, {method:"DELETE"});
    if (action === "delete-model") await request(`/api/model-profiles/${id}`, {method:"DELETE"});
    if (action === "delete-bot") await request(`/api/feishu-bots/${id}`, {method:"DELETE"});
    if (action === "delete-chat") await request(`/api/feishu-chats/${id}`, {method:"DELETE"});
    if (action === "default-model") { await request(`/api/model-profiles/${id}/default`, {method:"POST"}); showNotice("全局默认模型已更新", "success"); }
    if (action === "test-model") { const result = await request(`/api/model-profiles/${id}/test`, {method:"POST"}); const vision = result.vision?.ok ? `图片通过（${result.vision.elapsed_ms}ms）` : `图片失败：${result.vision?.error || "未知错误"}`; showNotice(`文本通过（${result.text.elapsed_ms}ms）；${vision}`, result.vision?.ok ? "success" : "error"); }
    if (action === "fetch-models") { const result = await request(`/api/model-profiles/${id}/models`); $("remoteModels").innerHTML = result.models.map(m => `<option value="${escapeHtml(m)}"></option>`).join(""); openModel(find(state.models)); showNotice(`已获取 ${result.count} 个模型，可在模型名称中选择`, "success"); return; }
    if (action === "test-bot") { await request(`/api/feishu-bots/${id}/test`, {method:"POST"}); showNotice("机器人测试消息已发送", "success"); }
    if (action === "test-chat") { await request(`/api/feishu-chats/${id}/test`, {method:"POST"}); showNotice("群测试消息已发送", "success"); }
    if (action === "run-detail") { const run = await request(`/api/runs/${id}`); $("runDialogTitle").textContent = `${run.slot_name} · 运行 #${run.id}`; $("runDetail").innerHTML = `<div class="detail-grid"><div class="detail-tile"><small>状态</small><strong>${statusLabel(run.status)}</strong></div><div class="detail-tile"><small>触发方式</small><strong>${triggerLabel(run.trigger_source)}</strong></div><div class="detail-tile"><small>执行耗时</small><strong>${formatDuration(run.duration_seconds)}</strong></div><div class="detail-tile"><small>计划时间</small><strong>${formatDate(run.scheduled_for)}</strong></div><div class="detail-tile"><small>开始时间</small><strong>${formatDate(run.started_at)}</strong></div><div class="detail-tile"><small>生成文件</small><strong>${run.artifacts.length} 个</strong></div></div><p class="meta-row"><b>结果消息</b>${escapeHtml(run.message || "—")}</p><h3 style="margin:18px 0 8px">运行日志</h3><pre class="log-view">${escapeHtml(run.log_tail || "暂无日志")}</pre>`; $("runDialog").showModal(); return; }
    await loadAll({quiet:true});
  } catch (error) { showNotice(error.message, "error"); } finally { button.disabled = false; }
});

const titles = {overview:["CONTROL CENTER","运行概览"], slots:["SCHEDULES","时段任务"], models:["MODEL PROFILES","模型配置"], feishu:["DELIVERY CHANNELS","飞书发送"], runs:["EXECUTION HISTORY","运行记录"]};
function navigate(view) {
  if (!titles[view]) view = "overview";
  document.querySelectorAll(".view").forEach(node => node.classList.toggle("active", node.id === `view-${view}`));
  document.querySelectorAll(".nav-item").forEach(node => node.classList.toggle("active", node.dataset.view === view));
  $("pageEyebrow").textContent = titles[view][0]; $("pageTitle").textContent = titles[view][1]; document.body.classList.remove("menu-open");
}
window.addEventListener("hashchange", () => navigate(location.hash.slice(1)));
$("menuBtn").addEventListener("click", () => document.body.classList.toggle("menu-open"));
$("refreshBtn").addEventListener("click", () => loadAll().then(() => showNotice("数据已刷新", "success")));
setInterval(() => { $("nowText").textContent = new Intl.DateTimeFormat("zh-CN", {dateStyle:"medium", timeStyle:"short", hour12:false}).format(new Date()); }, 1000);
setInterval(() => loadAll({quiet:true}).catch(() => {}), 30000);
navigate(location.hash.slice(1));

async function inspectLegacy() {
  const info = await request("/api/setup/inspect-legacy", {method:"POST", body:JSON.stringify({path:$("legacyPath").value})});
  const mb = (info.bytes / 1024 / 1024).toFixed(1);
  $("legacySummary").textContent = info.valid ? `检测到有效旧项目：${info.files} 个文件，约 ${mb} MB。迁移只复制，不删除原目录。` : "未检测到有效旧项目数据库，请检查目录。";
  $("migrateSetupBtn").disabled = !info.valid;
  return info;
}
async function pollMigration() {
  const status = await request("/api/setup/migrate/status");
  const total = Math.max(1, status.total_bytes || 1), pct = Math.min(100, Math.round((status.copied_bytes || 0) / total * 100));
  $("migrationBar").style.width = `${pct}%`;
  $("migrationDetail").textContent = `${status.copied_files || 0} 个文件 · ${pct}%${status.current ? ` · ${status.current}` : ""}`;
  if (status.status === "complete") { $("migrationTitle").textContent = "迁移完成，正在进入控制台..."; setTimeout(() => location.reload(), 700); return; }
  if (status.status === "failed") { $("migrationTitle").textContent = `迁移失败：${(status.errors || []).join("；")}`; return; }
  setTimeout(pollMigration, 500);
}
$("inspectLegacyBtn").addEventListener("click", event => { event.preventDefault(); inspectLegacy().catch(e => showNotice(e.message,"error")); });
$("freshSetupBtn").addEventListener("click", async () => { if (!confirm("确定不迁移旧数据并全新开始吗？")) return; await request("/api/setup/complete",{method:"POST"}); location.reload(); });
$("migrateSetupBtn").addEventListener("click", async () => { $("setupChoose").hidden=true; $("setupProgress").hidden=false; await request("/api/setup/migrate",{method:"POST",body:JSON.stringify({path:$("legacyPath").value})}); pollMigration(); });

async function bootstrap() {
  try {
    const setup = await request("/api/setup/status");
    if (setup.required) {
      $("appLoader").classList.add("done");
      $("setupDialog").showModal();
      $("setupDialog").addEventListener("cancel", e => e.preventDefault());
      if (setup.default_legacy?.path) $("legacyPath").value = setup.default_legacy.path;
      await inspectLegacy();
      return;
    }
    await loadAll();
  } catch (error) { showNotice(error.message,"error"); $("appLoader").classList.add("done"); }
}
bootstrap();
