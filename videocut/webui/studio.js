"use strict";
const $ = (id) => document.getElementById(id),
  all = (s) => Array.from(document.querySelectorAll(s));
const token = document.querySelector("meta[name=session]").content;
const icon = (key, size = 18) =>
  '<svg aria-hidden="true" width="' +
  size +
  '" height="' +
  size +
  '" viewBox="0 0 24 24">' +
  icons[key] +
  "</svg>";
const esc = (s) =>
  String(s)
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
const fmt = (t) =>
  [Math.floor(t / 60), Math.floor(t % 60)]
    .map((n) => String(n).padStart(2, "0"))
    .join(":");
const fmtTenth = CueTime.formatTenth;
const fmtSecondsTenth = CueTime.formatSecondsTenth;
const pressed = (el, yes) => el.setAttribute("aria-pressed", yes);
const checked = (id, yes) => $(id).setAttribute("aria-checked", !!yes);
const on = (id) => $(id).getAttribute("aria-checked") === "true";
const pickValue = (id) =>
  document.querySelector("#" + id + " [aria-pressed=true]")?.value;
const select = (id, value) => {
  const element = $(id);
  if (element?.tagName === "SELECT") element.value = String(value);
  else all("#" + id + " button").forEach((b) => pressed(b, b.value === value));
};
const player = $("player");
const state = {
  features: {},
  ready: false,
  pro: false,
  configured: false,
  busy: false,
  files: [],
  jobs: [],
  paused: false,
  page: "home",
  filter: "all",
  editor: null,
  returnTo: "home",
  watch: null,
  fonts: [],
  fontMeta: {},
  reference: null,
};
let toastTimer,
  refreshTimer,
  requestIndex = 0,
  editorIndex = 0;
function notice(text) {
  const box = $("toast");
  clearTimeout(toastTimer);
  box.hidden = false;
  box.textContent = text;
  box.classList.remove("pop");
  void box.offsetWidth;
  box.classList.add("pop");
  toastTimer = setTimeout(() => {
    box.hidden = true;
    box.classList.remove("pop");
  }, 4800);
}
function errorText(error) {
  const dlg = document.querySelector("dialog[open]");
  if (dlg) dlg.querySelector(".failure").textContent = error.message;
  else if (state.page === "home") $("message").textContent = error.message;
  else notice(error.message);
}
async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: { "X-Videocut-Token": token, ...options.headers },
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.error || "处理失败，请重试。");
  return data;
}
const post = (path, data) =>
  api(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
function fontEntry(choice) {
  const value = String(choice || "").trim();
  if (!value) return null;
  if (value.startsWith("pack:")) {
    return state.fonts.find((item) => item.id === value.slice(5)) || null;
  }
  const folded = value.toLowerCase();
  return (
    state.fonts.find((item) => {
      const names = [
        item.family,
        item.label,
        item.ass_family,
        ...(item.faces || []).map((face) => face.full_name || face.gdi_family),
      ];
      return names.some((name) => name && String(name).toLowerCase() === folded);
    }) || null
  );
}
function ensureFontFaces(entry) {
  const alias = "vc-font-" + entry.id;
  const id = "vc-font-faces-" + entry.id;
  if (document.getElementById(id)) return alias;
  const style = document.createElement("style");
  style.id = id;
  style.textContent = (entry.faces || [])
    .map((face) => {
      const type = String(face.file || "").toLowerCase().endsWith(".otf")
        ? "opentype"
        : "truetype";
      const weight = face.variable ? "100 900" : String(face.weight || 400);
      return (
        '@font-face{font-family:"' +
        alias +
        '";src:url("/api/fonts/face/' +
        entry.id +
        "/" +
        face.face_id +
        '") format("' +
        type +
        '");font-weight:' +
        weight +
        ";font-style:" +
        (face.italic ? "italic" : "normal") +
        ";font-display:swap}"
      );
    })
    .join("\n");
  document.head.append(style);
  return alias;
}
function fontFamilyFor(choice, fallback) {
  const entry = fontEntry(choice);
  if (entry) {
    return '"' + ensureFontFaces(entry) + '", "Microsoft YaHei", "Source Han Sans SC", sans-serif';
  }
  const raw = String(choice || fallback || "Source Han Sans SC");
  const family = raw
    .replaceAll("Source Han Sans SC Medium", "Source Han Sans SC")
    .replaceAll('"', '\\"');
  return '"' + family + '", "Source Han Sans SC", "Microsoft YaHei", sans-serif';
}
function fillFontSelect(select, emptyLabel = "跟随字幕样式") {
  const previous = select.value;
  const builtins = ["Source Han Sans SC", "Microsoft YaHei", "SimHei"];
  select.replaceChildren(new Option(emptyLabel, ""));
  for (const family of builtins) select.add(new Option(family, family));
  for (const [label, family] of Object.entries(state.fontAliases || {})) {
    if (!builtins.includes(family)) select.add(new Option(label + ((state.styleFonts || []).includes(family) ? "" : "（未安装）"), family));
  }
  const groups = new Map();
  for (const entry of state.fonts) {
    const category = entry.category || "其他";
    if (!groups.has(category)) groups.set(category, []);
    groups.get(category).push(entry);
  }
  const order = ["01_黑体", "02_宋体楷体", "03_展示手写", "04_英文", "其他"];
  const sorted = [...groups.keys()].sort((a, b) => {
    const ia = order.indexOf(a), ib = order.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
  });
  for (const category of sorted) {
    const group = document.createElement("optgroup");
    group.label = category;
    for (const entry of groups.get(category)) {
      const suffix = entry.has_cjk === false ? "（缺中文）" : "";
      group.append(new Option((entry.label || entry.family) + suffix, "pack:" + entry.id));
    }
    select.append(group);
  }
  if (previous && ![...select.options].some((option) => option.value === previous)) {
    select.add(new Option(previous.replace(/^pack:/, "字体包 · "), previous));
  }
  select.value = previous;
}
function setFonts(payload) {
  state.fonts = Array.isArray(payload?.families) ? payload.families : [];
  state.fontMeta = payload || {};
  fillFontSelect($("font"));
  fillFontSelect($("edit-font"), "跟随字幕样式");
  const count = state.fonts.length;
  $("font-library").textContent = count
    ? "已载入 " + count + " 个字体家族 / " + (state.fontMeta.face_count || 0) + " 个文件"
    : state.fontMeta.archive
      ? "尚未导入，点击按钮读取素材包"
      : "未找到字体素材包 ZIP";
  $("import-fonts").textContent = count ? "重新导入字体素材包" : "导入字体素材包";
}
async function loadFonts() {
  try {
    setFonts(await api("/api/fonts"));
  } catch (error) {
    $("font-library").textContent = "字体素材库暂不可用：" + error.message;
  }
}
async function importFonts() {
  $("import-fonts").disabled = true;
  $("font-library").textContent = "正在读取并建立字体索引…";
  try {
    let result;
    try {
      result = await post("/api/fonts/import", {});
    } catch (error) {
      const path = prompt(
        "没有自动找到字体素材包。请输入本机 ZIP 文件的完整路径（留空取消）：",
      );
      if (!path) throw error;
      result = await post("/api/fonts/import", { path });
    }
    setFonts(result);
    notice(
      "已导入 " + result.family_count + " 个字体家族，可在字体下拉框中选择。",
    );
    if (state.editor) paint();
  } catch (error) {
    $("font-library").textContent = error.message;
    notice(error.message);
  } finally {
    $("import-fonts").disabled = false;
  }
}
async function loadFillerAudit(ed) {
  try {
    const data = await api(ed.base + "/display_edits");
    if (state.editor !== ed) return;
    ed.fillers = Array.isArray(data.fillers) ? data.fillers : [];
    ed.fillerHidden = new Set(data.hidden_filler_ids || []);
  } catch {
    if (state.editor === ed) {
      ed.fillers = [];
      ed.fillerHidden = new Set();
    }
  }
}
function fillerOptionLists(ed) {
  if (!ed || !Array.isArray(ed.fillers)) {
    return { hidden_filler_ids: [], visible_filler_ids: [] };
  }
  const hideByDefault = $("edit-hide-fillers").checked;
  const hidden = [], visible = [];
  for (const item of ed.fillers) {
    const desired = ed.fillerHidden?.has(item.id);
    const byDefault = hideByDefault && item.default_hidden;
    if (desired && !byDefault) hidden.push(item.id);
    else if (!desired && byDefault) visible.push(item.id);
  }
  return { hidden_filler_ids: hidden, visible_filler_ids: visible };
}
function grammarLocation(ed, item) {
  const index = ed.cues.findIndex((cue) => cue.index === item.cue_from);
  const box = ed.boxes[index];
  if (!box) return null;
  const lines = box.value.split("\n");
  const row = (item.row_from || 1) - 1;
  const column = item.column;
  if (
    row < 0 ||
    row >= lines.length ||
    !Number.isInteger(column) ||
    column < 0 ||
    column >= lines[row].length
  )
    return null;
  return { index, box, lines, row, column };
}
function setGrammarStatus(item, action) {
  const ed = state.editor;
  if (!ed) return;
  const failure = document.querySelector("#local-review-dialog .failure");
  const location = grammarLocation(ed, item);
  ed.grammarStatus = ed.grammarStatus || {};
  if (action === "reject") {
    if (location) {
      if (
        ed.grammarStatus[item.id] === "accepted" &&
        location.lines[location.row][location.column] === item.after
      ) {
        location.lines[location.row] =
          location.lines[location.row].slice(0, location.column) +
          item.before +
          location.lines[location.row].slice(location.column + 1);
        location.box.value = location.lines.join("\n");
        fitBox(location.box);
        ed.cues[location.index].text = location.box.value;
        changed(true);
      }
    }
    ed.grammarStatus[item.id] = "rejected";
    failure.textContent = "";
    renderGrammarItems();
    return;
  }
  if (!location) {
    failure.textContent = "字幕文本已变化，无法定位这个字；请还原成片后再试。";
    return;
  }
  const current = location.lines[location.row][location.column];
  if (action === "undo") {
    if (current !== item.before && current !== item.after) {
      failure.textContent = "该位置文字已被手动修改，无法撤销这条建议。";
      return;
    }
    if (current === item.after) {
      location.lines[location.row] =
        location.lines[location.row].slice(0, location.column) +
        item.before +
        location.lines[location.row].slice(location.column + 1);
      location.box.value = location.lines.join("\n");
      fitBox(location.box);
      ed.cues[location.index].text = location.box.value;
      changed(true);
    }
    ed.grammarStatus[item.id] = "pending";
    failure.textContent = "";
    renderGrammarItems();
    return;
  }
  // action === "accept"
  if (current !== item.before && current !== item.after) {
    failure.textContent = "该位置文字已被手动修改，请改回后再采用。";
    return;
  }
  if (current === item.before) {
    location.lines[location.row] =
      location.lines[location.row].slice(0, location.column) +
      item.after +
      location.lines[location.row].slice(location.column + 1);
    location.box.value = location.lines.join("\n");
    fitBox(location.box);
    ed.cues[location.index].text = location.box.value;
    changed(true);
  }
  ed.grammarStatus[item.id] = "accepted";
  failure.textContent = "";
  renderGrammarItems();
}
function renderGrammarItems() {
  const ed = state.editor;
  const host = $("local-grammar");
  if (!ed || !host) return;
  host.replaceChildren();
  const items = ed.grammarItems || [];
  if (!items.length) {
    const p = document.createElement("p");
    p.className = "help";
    p.textContent = "没有本地“的/地/得”校对建议。";
    host.append(p);
    return;
  }
  for (const item of items) {
    const row = document.createElement("div");
    row.className = "grammar-row";
    const info = document.createElement("div");
    info.className = "grammar-info";
    info.textContent =
      "第 " +
      item.cue_from +
      " 条 · " +
      item.before +
      " → " +
      item.after +
      " · " +
      (ed.grammarStatus?.[item.id] || "pending");
    const sentence = document.createElement("small");
    sentence.textContent =
      (item.sentence || "").trim() +
      (item.reason ? "　" + item.reason : "") +
      (item.char_start != null
        ? "　字级时间：" + item.char_start.toFixed(2) + "–" + item.char_end.toFixed(2) + " 秒"
        : "");
    info.append(document.createElement("br"), sentence);
    const actions = document.createElement("div");
    actions.className = "grammar-actions";
    for (const [action, label] of [
      ["accept", "采用"],
      ["reject", "拒绝"],
      ["undo", "撤销"],
    ]) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "soft";
      b.textContent = label;
      b.onclick = () => setGrammarStatus(item, action);
      actions.append(b);
    }
    row.append(info, actions);
    host.append(row);
  }
}
function renderFillerItems() {
  const ed = state.editor;
  const host = $("local-fillers");
  if (!ed || !host) return;
  host.replaceChildren();
  const items = ed.fillers || [];
  if (!items.length) {
    const p = document.createElement("p");
    p.className = "help";
    p.textContent = "没有语气词处理记录。";
    host.append(p);
    return;
  }
  for (const item of items) {
    const row = document.createElement("label");
    row.className = "switch";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.checked = ed.fillerHidden?.has(item.id) || false;
    input.onchange = () => {
      if (input.checked) ed.fillerHidden?.add(item.id);
      else ed.fillerHidden?.delete(item.id);
      changed(false);
    };
    const span = document.createElement("span");
    span.textContent =
      item.text +
      "　" +
      (item.context || "") +
      (item.answer_like ? "　（可能为答复，默认保留）" : "");
    row.append(input, span);
    host.append(row);
  }
}
async function loadLocalReview() {
  const ed = state.editor;
  if (!ed) return;
  const failure = document.querySelector("#local-review-dialog .failure");
  failure.textContent = "";
  $("local-grammar").textContent = "正在读取本地校对建议…";
  $("local-fillers").textContent = "正在读取语气词记录…";
  $("local-terms").textContent = "正在读取本地术语建议…";
  try {
    const [review, edits, terms] = await Promise.all([
      api(ed.base + "/text_review").catch(() => ({ grammar: [] })),
      ed.fillers ? Promise.resolve(null) : api(ed.base + "/display_edits").catch(() => null),
      api(ed.base + "/term_suggestions").catch(() => ({ suggestions: [] })),
    ]);
    if (ed !== state.editor) return;
    if (edits) {
      ed.fillers = Array.isArray(edits.fillers) ? edits.fillers : [];
      ed.fillerHidden = new Set(edits.hidden_filler_ids || []);
    }
    ed.grammarItems = review.grammar || [];
    ed.grammarStatus = ed.grammarStatus || {};
    for (const item of ed.grammarItems)
      if (!(item.id in ed.grammarStatus)) ed.grammarStatus[item.id] = "pending";
    ed.termItems = Array.isArray(terms) ? terms : terms.suggestions || [];
    ed.termStatus = ed.termStatus || {};
    for (const item of ed.termItems)
      if (!(item.id in ed.termStatus)) ed.termStatus[item.id] = "pending";
    renderGrammarItems();
    renderFillerItems();
    renderTermItems();
  } catch (error) {
    failure.textContent = error.message;
  }
}
function termLocation(ed, item, expected) {
  const candidates = [];
  for (const [index, cue] of ed.cues.entries()) {
    if (item.start < cue.start - .1 || item.end > cue.end + .1) continue;
    const box = ed.boxes[index], position = box.value.indexOf(expected);
    if (position >= 0 && box.value.indexOf(expected, position + 1) < 0)
      candidates.push({box, index, position});
  }
  return candidates.length === 1 ? candidates[0] : null;
}
function setTermStatus(item, action) {
  const ed = state.editor, status = ed.termStatus[item.id] || "pending";
  const undo = action === "undo" || (action === "reject" && status === "accepted");
  const before = undo ? item.after : item.before, after = undo ? item.before : item.after;
  if (action !== "reject" || status === "accepted") {
    const match = termLocation(ed, item, before);
    if (!match) {
      $("local-review-dialog").querySelector(".failure").textContent = "该术语已被修改、重复出现或跨字幕条，无法唯一定位，请手动核对。";
      return;
    }
    match.box.value = match.box.value.slice(0, match.position) + after + match.box.value.slice(match.position + before.length);
    ed.cues[match.index].text = match.box.value;
    fitBox(match.box); changed(true);
  }
  ed.termStatus[item.id] = action === "accept" ? "accepted" : action === "reject" ? "rejected" : "pending";
  $("local-review-dialog").querySelector(".failure").textContent = "";
  renderTermItems();
}
function renderTermItems() {
  const ed = state.editor, host = $("local-terms");
  host.replaceChildren();
  if (!ed.termItems.length) host.textContent = "没有待确认的术语建议。";
  for (const item of ed.termItems) {
    const row = document.createElement("div"), info = document.createElement("div"), actions = document.createElement("div");
    row.className = "grammar-row"; info.className = "grammar-info"; actions.className = "grammar-actions";
    const title = document.createElement("b"), reason = document.createElement("small");
    title.textContent = `${fmt(item.start)} · ${item.before} → ${item.after} · ${{accepted: "已采用", rejected: "已保留", pending: "待确认"}[ed.termStatus[item.id] || "pending"]}`;
    reason.textContent = item.reason || "同音术语候选，需核对原声";
    info.append(title, reason);
    for (const [action, label] of [["accept", "采用"], ["reject", "保留原文"], ["undo", "撤销"]]) {
      const button = document.createElement("button"); button.className = "soft"; button.textContent = label;
      button.disabled = action === "accept" && ed.termStatus[item.id] === "accepted";
      if (action === "undo") button.disabled = ed.termStatus[item.id] !== "accepted";
      button.onclick = () => setTermStatus(item, action); actions.append(button);
    }
    const jump = document.createElement("button"); jump.className = "soft"; jump.textContent = "定位原句";
    jump.onclick = () => { closeModal(); seek(item.start); };
    actions.append(jump); row.append(info, actions); host.append(row);
  }
}
function closeModal() {
  document.querySelector("dialog[open]")?.close();
}
function openModal(id) {
  closeModal();
  player.pause();
  if (id === "export") {
    const changed = state.editor.dirty;
    $("reburn").hidden = !changed;
    $("downloads").hidden = changed;
    $("export-note").textContent = changed
      ? "修改尚未烧录。重新生成会复用转写并保留原成片，完成后可下载新版本。"
      : "请核对成片与检查记录。音画同步与字幕准确性仍需人工确认。";
  }
  $(id).querySelector(".failure").textContent = "";
  $(id).showModal();
}
for (const el of all("[data-i]"))
  el.insertAdjacentHTML("afterbegin", icon(el.dataset.i));
for (const el of all(".logo"))
  el.innerHTML =
    '<svg viewBox="0 0 40 40" width="36" height="36" aria-hidden="true"><path fill="currentColor" d="M4 10Q3 3 10 6L22 13 12 32Q4 38 4 29Z M25 14L35 19Q39 21 34 24L15 34Z"/></svg>拾言剪辑';
for (const el of all("dialog")) {
  el.insertAdjacentHTML(
    "afterbegin",
    '<button class="icon close" data-close aria-label="关闭">' +
      icon("x") +
      "</button>",
  );
  el.insertAdjacentHTML(
    "beforeend",
    '<div role="alert" class="failure"></div>',
  );
}
for (const b of all("[data-close]")) b.onclick = closeModal;
for (const b of all("[data-dialog]"))
  b.onclick = () => openModal(b.dataset.dialog);
for (const b of all("[data-nav]"))
  b.onclick = () => {
    const page = b.dataset.nav;
    if (b.getAttribute("aria-current")==="page") return;
    if(state.page==="editor" && state.editor?.unsaved && !saveDraft() &&
       !confirm("草稿未能保存，仍要离开吗？"))return;
    if (page === "refine") {
      enterRefinement();
      return;
    }
    go(page === "add" ? "home" : page);
    if (page === "add") $("pick").click();
  };
for (const b of all(".toggle"))
  b.onclick = () => {
    const next = !on(b.id);
    checked(b.id, next);
    if (b.id === "audio")
      $("audio-mode").value = on("audio") ? "normalize" : "original";
    if (b.closest("#editor")) {
      if (b.id === "denoise" && on("denoise")) checked("normalize", true);
      if (!on("normalize")) checked("denoise", false);
      changed(false);
    } else updateControls();
    const label = b.getAttribute("aria-label");
    if (label) notice((next ? "已开启" : "已关闭") + label);
  };

function go(page, keep = false) {
  if (state.page === "editor" && page !== "editor") {
    player.pause();
    stopReel();
    editorIndex++;
    player.removeAttribute("src");
    player.load();
  }
  if (!keep) {
    state.filter = "all";
    $("find").value = "";
  }
  closeModal();
  $("cleanup").hidden = page !== "history";
  state.page = page;
  state.watch = null;
  const panel = page === "history" ? "queue" : page;
  for (const id of ["home", "queue", "editor", "empty-editor"])
    $(id).hidden = panel !== id;
  document.body.className = {
    home: "A",
    queue: "C",
    editor: "B",
    "empty-editor": "B",
  }[panel];
  const current = ["empty-editor","editor"].includes(page) ? "refine" : page;
  for(const b of all("#app-nav [data-nav]")){
    if(b.dataset.nav===current)b.setAttribute("aria-current","page");
    else b.removeAttribute("aria-current");
  }
  if (panel === "queue") renderJobs();
  window.scrollTo(0, 0);
}
function updateControls() {
  const { busy, files, ready, pro, configured } = state;
  $("controls").disabled = busy;
  $("pick").disabled = $("replace").disabled = $("file").disabled = busy;
  $("generate").disabled =
    busy ||
    !ready ||
    !files.length ||
    (pro && (!configured || files.length > 1));
  $("generate").innerHTML =
    icon("wand-sparkles") +
    (busy
      ? "正在处理…"
      : (pro && !$("auto").checked) || (!pro && $("local-review").checked)
        ? "生成精简建议"
        : files.length > 1
          ? "生成 " + files.length + " 条成片"
          : "生成成片");
  const sense = $("asr").value === "sensevoice";
  // SenseVoice has no hotword prompt, but C still uses the entered terms for
  // offline, context-checked suggestions; never discard the user's term list.
  $("hotword").disabled = false;
  if ($("asr-hint")) {
    $("asr-hint").textContent = state.features.lite
      ? "当前为轻量版，仅内置 SenseVoice；如需 Paraformer 热词识别，请使用完整版。"
      : sense
        ? "SenseVoice 速度较快；如需热词直接增强识别，请切换到 Paraformer。"
        : "Paraformer 支持直接热词增强，专名与易错词识别更准。";
  }
  if ($("hotword-hint")) {
    $("hotword-hint").textContent = sense
      ? "SenseVoice 不直接支持模型热词；显示层仅纠正有依据的近音字，常用词保留原文，可在本地校对中确认。"
      : "空格分隔专名或易错词（如：拾言），Paraformer 识别时会直接优先匹配。";
  }
  $("model-info").textContent =
    (sense ? "SenseVoice · 热词用于本地近音纠写" : "Paraformer") +
    ($("punctuation").checked ? " · 模型补标点" : " · 自动分行");
  $("sound-info").textContent = {
    normalize: "统一响度",
    denoise: "统一响度，轻度降噪",
    original: "保留原响度",
  }[$("audio-mode").value];
  checked("audio", $("audio-mode").value !== "original");
  $("drop").classList.toggle("picked", !!files.length);
  $("replace").hidden = !files.length;
  $("pick-title").textContent = files.length
    ? "已导入 " + files.length + " 条视频"
    : "拖放视频到这里";
  $("pick").innerHTML = icon("plus") + (files.length ? "继续添加" : "选择视频");
  $("fileinfo").textContent =
    pro && files.length > 1
      ? "进阶版请逐条审阅，批量出片请选择快剪。"
      : files.length
        ? "可继续添加，也可移除单条视频"
        : "支持 MP4、MOV，可多选，每条最大 2 GB";
  $("files").innerHTML = files
    .map(
      (f, i) =>
        '<div class="row">' +
        icon("video") +
        '<b class="grow">' +
        esc(f.name) +
        "</b><small>" +
        fmt(f.media.duration) +
        '</small><button aria-label="移除视频" class="icon" data-remove="' +
        i +
        '">' +
        icon("x") +
        "</button></div>",
    )
    .join("");
  updateReference();
}
const referenceFormatLabels = {
  text: "文本",
  docx: "Word",
  docm: "Word",
  doc: "Word",
  pdf: "PDF",
  "pdf-ocr": "PDF·OCR",
  rtf: "RTF",
  odt: "ODT",
  pptx: "PPTX",
  xlsx: "XLSX",
  html: "HTML",
  "image-ocr": "图片·OCR",
  word: "Word",
  libreoffice: "Office/LibreOffice",
  antiword: "Word",
};
function updateReference() {
  const reference = state.reference;
  const pick = $("reference-pick");
  const clear = $("reference-clear");
  if (reference) {
    const format = reference.format
      ? referenceFormatLabels[reference.format] || reference.format.toUpperCase()
      : "";
    $("reference-info").textContent =
      "已选择：" + reference.name + (format ? " · " + format : "") +
      " · " + Number(reference.chars || 0) +
      " 字；同音按文稿校正，其余以人声为准";
    pick.textContent = "更换 ›";
    clear.hidden = false;
  } else {
    $("reference-info").textContent =
      "可选：支持 Word、PDF、图片和常见文档；同音按文稿校正，其余以人声为准";
    pick.textContent = "选择 ›";
    clear.hidden = true;
  }
  pick.disabled = clear.disabled = state.busy;
  $("reference-file").disabled = state.busy;
}
function busy(v) {
  state.busy = v;
  updateControls();
}
$("files").onclick = (e) => {
  const b = e.target.closest("[data-remove]");
  if (b && !state.busy) {
    state.files.splice(+b.dataset.remove, 1);
    updateControls();
  }
};
$("replace").onclick = () => {
  state.files = [];
  $("message").textContent = "";
  updateControls();
};
$("pick").onclick = () => $("file").click();
$("file").onchange = () => {
  importFiles([...$("file").files]);
  $("file").value = "";
};
for (const k of ["dragover", "drop"])
  window.addEventListener(k, (e) => e.preventDefault());
$("drop").ondragover = () => $("drop").classList.add("over");
$("drop").ondragleave = () => $("drop").classList.remove("over");
$("drop").ondrop = (e) => {
  $("drop").classList.remove("over");
  importFiles([...e.dataTransfer.files]);
};
async function importFiles(files) {
  if (!files.length || state.busy) return;
  busy(true);
  let problems = [];
  for (const f of files) {
    $("message").textContent = "正在导入 " + f.name;
    try {
      if (!/\.(mp4|mov)$/i.test(f.name) || !f.size || f.size > 2147483648)
        throw Error("请选择 2 GB 以内的非空 MP4 或 MOV。");
      const item = await api("/api/import", {
        method: "POST",
        headers: {
          "X-Filename": encodeURIComponent(f.name),
          "Content-Type": "application/octet-stream",
        },
        body: f,
      });
      state.files.push(item);
    } catch (e) {
      problems.push(f.name + " · " + e.message);
    }
  }
  $("message").textContent = problems.join("　");
  busy(false);
}
async function uploadReference(file) {
  if (!file || state.busy) return;
  try {
    if (!file.size) throw Error("参考文稿文件为空。");
    const limit = Number(state.features.reference_text?.max_bytes || 20 * 1024 * 1024);
    if (file.size > limit) throw Error("参考文稿文件不能超过 20 MB。");
    busy(true);
    $("reference-info").textContent = "正在提取 " + file.name + " 的文字…";
    const result = await api("/api/reference", {
      method: "POST",
      headers: {
        "X-Filename": encodeURIComponent(file.name),
        "Content-Type": "application/octet-stream",
      },
      body: file,
    });
    state.reference = result;
    notice("参考文稿已加载；同音按文稿校正，文稿与声音不同处仍以人声为准。");
  } catch (e) {
    errorText(e);
  } finally {
    busy(false);
  }
}
$("reference-pick").onclick = () => $("reference-file").click();
$("reference-file").onchange = () => {
  const file = $("reference-file").files[0];
  $("reference-file").value = "";
  if (file) uploadReference(file);
};
$("reference-clear").onclick = () => {
  state.reference = null;
  $("reference-file").value = "";
  updateReference();
  notice("已移除参考文稿；这次生成将只按人声识别。");
};
function orientation(value) {
  select("target-orient", value);
  $("fit-mode-wrap").hidden = !value;
  $("fit-mode").querySelector("[value=auto]").disabled = value !== "portrait";
  if (value !== "portrait" && $("fit-mode").value === "auto")
    $("fit-mode").value = "blurpad";
}
for (const b of all("#target-orient button"))
  b.onclick = () => orientation(b.value);
$("settings").onchange =
  $("settings").onclose =
  $("auto").onchange =
    updateControls;
$("import-fonts").onclick = importFonts;
$("line-mode").onchange = updateControls;
$("hide-fillers").onchange = updateControls;
$("edit-line-mode").onchange = () => changed(false);
$("edit-hide-fillers").onchange = () => {
  const ed = state.editor;
  if (ed && Array.isArray(ed.fillers)) {
    ed.fillerHidden = new Set(
      $("edit-hide-fillers").checked
        ? ed.fillers.filter((item) => item.default_hidden).map((item) => item.id)
        : [],
    );
    renderFillerItems();
  }
  changed(false);
};
$("local-review-open").onclick = async () => {
  if (!state.editor) return;
  openModal("local-review-dialog");
  await loadLocalReview();
};
$("provider").onchange = () =>
  ($("base-label").hidden = $("provider").value !== "compatible");
async function mode(pro, announce = false) {
  state.pro = pro;
  $("local-row").hidden = pro;
  pressed($("quick"), !pro);
  pressed($("pro"), pro);
  $("advanced").hidden = !pro;
  $("mode-note").innerHTML = pro
    ? "<b>自配大模型 API · 单条精简模式</b><p>额外解锁 <em>AI 语义删重录/废话</em>、<em>自动应用精简</em> 与 <em>AI 同音错字检查</em>（不支持批量队列）。仅发送转写文本与片段编号，音视频留在本机。</p>"
    : "<b>纯本机离线 · 支持批量队列</b><p>已含自动字幕、模板、人声优化与本机卡顿检测；相比进阶版（自配 API）不含 <em>AI 语义删重录/废话</em>、<em>自动应用精简</em> 与 <em>AI 同音错字检查</em>。</p>";
  if (announce)
    notice(
      pro
        ? "已切换为进阶版（解锁 AI 语义精简与同音错字检查）"
        : "已切换为快剪模式（纯本机离线，支持批量）",
    );
  updateControls();
  if (!pro) return;
  try {
    const s = await api("/api/advanced/settings");
    state.configured = s.configured;
    $("config").open = !s.configured;
    if (s.configured) {
      $("provider").value = s.provider;
      $("model").value = s.model;
      $("base").value = s.base_url || "";
    }
    $("provider").onchange();
    $("config-status").textContent = s.configured
      ? "已配置 " + s.model
      : "请先测试并保存模型服务。";
  } catch (e) {
    state.configured = false;
    $("config-status").textContent = e.message;
  }
  updateControls();
}
$("pro").onclick = () => mode(true, true);
$("quick").onclick = () => mode(false, true);
$("save-settings").onclick = async () => {
  busy(true);
  $("config-status").textContent = "正在测试连接…";
  try {
    const s = await post("/api/advanced/settings", {
      provider: $("provider").value,
      model: $("model").value,
      base_url: $("base").value,
      key: $("key").value,
    });
    state.configured = s.configured;
    $("key").value = "";
    $("config-status").textContent = "已保存 " + s.model;
    $("config").open = false;
  } catch (e) {
    $("config-status").textContent = e.message;
  } finally {
    busy(false);
  }
};
$("reset").onclick = () => {
  $("audio-mode").value = "denoise";
  $("asr").value = state.features.lite ? "sensevoice" : "paraformer-zh";
  $("hotword").value = $("chapters").value = "";
  state.reference = null;
  $("reference-file").value = "";
  $("preset").value = "default";
  $("local-review").checked = false;
  $("font").value = "";
  for (const id of ["auto", "music", "punctuation", "speakers"])
    $(id).checked = false;
  $("hide-fillers").checked = false;
  $("line-mode").value = "double";
  checked("trim", false);
  orientation("");
  $("fit-mode").value = "blurpad";
  mode(false);
  notice("已恢复默认出片设置");
};
$("generate").onclick = () => {
  const orient = pickValue("target-orient");
  const options = {
    mode: state.pro ? "advanced" : "quick",
    auto_apply: state.pro && $("auto").checked,
    trim_silence: on("trim"),
    target_orientation: orient || null,
    fit_mode: orient ? $("fit-mode").value : "off",
    asr: $("asr").value,
    hotword: $("hotword").disabled ? "" : $("hotword").value.trim(),
    reference_id: state.reference?.reference_id || "",
    audio_mode: $("audio-mode").value,
    punctuation: $("punctuation").checked,
    speakers: $("speakers").checked,
    music: $("music").checked,
    ...($("music").checked ? {music_track: $("music-track").value, music_volume: +$("music-volume").value / 100} : {}),
    chapters: $("chapters").value,
    preset: $("preset").value,
    font: $("font").value,
    hide_fillers: $("hide-fillers").checked,
    line_mode: $("line-mode").value,
    local_review: !state.pro && $("local-review").checked,
  };
  submit(
    state.files.map((f) => ({ ...options, import_id: f.import_id })),
    true,
  );
};
function reuse(job) {
  const o = job.options;
  return {
    import_id: job.request_key.split(":")[0],
    mode: "quick",
    asr: o.model_name,
    hotword: o.hotword,
    reference_id: o.reference_id || "",
    trim_silence: o.trim_silence,
    fit_mode: o.fit_mode,
    target_orientation: o.target_orientation,
    speakers: o.speakers || false,
    music: o.music || false,
    ...(o.music ? {music_track: o.music_track || "bright", music_volume: o.music_volume ?? 1} : {}),
    chapters: o.chapters || "",
    audio_mode: o.audio_mode,
    punctuation: o.punctuation || false,
    preset: o.preset,
    subtitle_style: o.subtitle_style || {},
    font: o.font || "",
    hide_fillers: o.hide_fillers || false,
    line_mode: o.line_mode || "double",
    hidden_filler_ids: o.hidden_filler_ids || [],
    visible_filler_ids: o.visible_filler_ids || [],
    subtitle_scale: o.subtitle_scale || 100,
    subtitle_bottom: o.subtitle_bottom,
  };
}
async function submit(batch, fromHome = false) {
  if (state.busy || !batch.length) return;
  busy(true);
  let last;
  try {
    for (const options of batch) {
      last = await post("/api/jobs", {
        ...options,
        enqueue: options.mode === "quick",
      });
      if (fromHome) state.files.shift();
    }
    go("queue");
    state.watch = batch.length === 1 && !state.paused ? last.task_id : null;
    $("message").textContent = "";
  } catch (e) {
    errorText(e);
  } finally {
    busy(false);
    refresh();
  }
}
const labels = {
  running: "处理中",
  queued: "等待中",
  completed: "已完成",
  failed: "失败",
  cancelled: "已移出",
};
const active = (j) => ["running", "queued"].includes(j.status);
const status = (j) =>
  j.status === "completed" && j.action === "review"
    ? "待审阅"
    : labels[j.status] || j.status;
const date = (j) =>
  new Date(j.created_at * 1000).toLocaleString("zh-CN", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
const symbol = {
  completed: "circle-check",
  failed: "circle-alert",
  queued: "clock-3",
  running: "loader-circle",
  cancelled: "x",
};
const button = (act, key, label) =>
  '<button class="icon" data-act="' +
  act +
  '" aria-label="' +
  label +
  '" title="' +
  label +
  '">' +
  icon(key) +
  "</button>";
function thumb(j, i) {
  return j.status === "completed" && i < 5
    ? '<video class="thumb" preload="metadata" muted playsinline src="/files/' +
        j.task_id +
        '/video#t=0.15"></video>'
    : '<span class="thumb">' + icon("file-video", 23) + "</span>";
}
function renderJobs() {
  const jobs = state.jobs,
    history = state.page === "history";
  const rows = history
    ? jobs.filter((j) => !active(j))
    : [...jobs.filter(active).reverse(), ...jobs.filter((j) => !active(j))];
  const pending = jobs.filter(active),
    running = jobs.find((j) => j.status === "running");
  const recent = jobs.slice(0, 2);
  $("nactive").textContent = pending.length || "";
  $("recent").innerHTML =
    recent
      .map(
        (j, i) =>
          '<button class="recent" data-job="' +
          j.task_id +
          '">' +
          thumb(j, i) +
          '<span class="grow">' +
          esc(j.video_name) +
          "<small>" +
          date(j) +
          '</small></span><span class="status ' +
          j.status +
          '">' +
          icon(symbol[j.status], 15) +
          status(j) +
          "</span>" +
          icon("chevron-right", 16) +
          "</button>",
      )
      .join("") ||
    '<p class="empty">还没有剪辑记录。生成后可在这里继续校对和导出。</p>';
  if (!["queue", "history"].includes(state.page)) return;
  $("queue-title").textContent = history ? "历史记录" : "批量工作台";
  $("queue-desc").textContent = history
    ? "浏览已生成的历史成片，重新进入精修、下载或清理无用缓存。"
    : "查看当前队列进度、暂停或继续批量任务，随时打开成片精修。";
  const lead = rows[0];
  $("process").textContent = history
    ? "本机历史"
    : state.paused
      ? "队列已暂停"
      : running
        ? "正在" + running.stage
        : pending.length
          ? "等待处理"
          : "当前没有进行中的任务";
  $("featured").textContent = history
    ? rows.length + " 条记录"
    : lead && pending.length
      ? lead.video_name
      : state.paused
        ? "等待继续"
        : jobs.length
          ? "队列已处理完毕"
          : "准备好第一条视频";
  $("summary").textContent = history
    ? "已完成 " +
      rows.filter((j) => j.status === "completed").length +
      " 条，失败 " +
      rows.filter((j) => j.status === "failed").length +
      " 条"
    : state.paused && running
      ? "当前视频完成后暂停后续任务"
      : "等待 " +
        pending.filter((j) => j.status === "queued").length +
        " 条　·　已完成 " +
        jobs.filter((j) => j.status === "completed").length +
        " 条";
  const pause = !history && (pending.length || state.paused);
  $("hero").innerHTML = pause
    ? state.paused
      ? icon("play") + "继续队列"
      : icon("pause") + "暂停队列"
    : icon("plus") + "新建剪辑";
  $("hero").onclick = async () => {
    if (!pause) return go("home");
    try {
      const nextPaused = !state.paused;
      await post("/api/queue", { paused: nextPaused });
      state.watch = null;
      await refresh();
      notice(
        nextPaused
          ? "队列已暂停，当前视频完成后停止后续任务"
          : "队列已继续处理",
      );
    } catch (e) {
      errorText(e);
    }
  };
  const q = $("find").value.trim().toLowerCase(),
    filtered = rows.filter((j) => j.video_name.toLowerCase().includes(q));
  const types = history
    ? ["all", "completed", "failed", "cancelled"]
    : ["all", "running", "queued", "completed", "failed"];
  const match = (j, s) => s === "all" || j.status === s;
  document.querySelector("#filters .choose").innerHTML = types
    .map(
      (s) =>
        '<button data-filter="' +
        s +
        '" aria-pressed="' +
        (s === state.filter) +
        '">' +
        (labels[s] || "全部") +
        " <span>" +
        filtered.filter((j) => match(j, s)).length +
        "</span></button>",
    )
    .join("");
  let waiting = 0;
  $("queue-list").innerHTML =
    filtered
      .filter((j) => match(j, state.filter))
      .map((j, i) => {
        const ok = j.status === "completed",
          wait = j.status === "queued";
        const progress = wait
          ? "排队第 " + ++waiting + " 位"
          : ok
            ? "可预览与保存"
            : j.status === "running"
              ? j.stage
              : j.message;
        const primary = ok
          ? button("open", "circle-play", "校对与导出")
          : wait
            ? button("cancel", "x", "移出队列")
            : j.status === "running"
              ? button("cancel", "square", "终止当前任务")
              : button("details", "eye", "查看任务");
        const secondary = ok
          ? '<a class="icon" download="' +
            esc(j.video_name) +
            '.mp4" aria-label="下载成片" href="/files/' +
            j.task_id +
            '/video">' +
            icon("download") +
            "</a>"
          : wait
            ? button("details", "ellipsis", "详情")
            : "";
        return (
          '<div class="job" data-job="' +
          j.task_id +
          '"><div class="line">' +
          thumb(j, i) +
          '<div class="grow"><b title="' +
          esc(j.video_name) +
          '">' +
          esc(j.video_name) +
          "</b><small>" +
          date(j) +
          '</small></div></div><span class="status ' +
          j.status +
          '">' +
          icon(symbol[j.status], 16) +
          status(j) +
          '</span><div class="length">' +
          esc(progress) +
          '</div><div class="buttons">' +
          primary +
          (history
            ? button("delete", "trash-2", "删除这条历史任务及成片")
            : secondary) +
          "</div></div>"
        );
      })
      .join("") || '<p class="nothing">暂无符合条件的任务</p>';
}
async function refresh() {
  const n = ++requestIndex;
  clearTimeout(refreshTimer);
  try {
    const { jobs, paused } = await api("/api/jobs");
    if (n !== requestIndex) return;
    const changed =
      state.paused !== paused ||
      JSON.stringify(state.jobs) !== JSON.stringify(jobs);
    state.jobs = jobs;
    state.paused = paused;
    if (changed || n === 1) renderJobs();
    const watch = jobs.find((j) => j.task_id === state.watch);
    if (watch && !active(watch) && state.page === "queue") {
      state.watch = null;
      await openJob(watch.task_id);
    }
  } catch (e) {
    if (n === requestIndex) notice("任务列表暂时不可用，正在重试。");
  } finally {
    if (n === requestIndex)
      refreshTimer = setTimeout(
        refresh,
        state.jobs.some(active) ? 2000 : 12000,
      );
  }
}
$("filters").onclick = (e) => {
  const el = e.target.closest("button");
  if (el) {
    state.filter = el.dataset.filter;
    state.watch = null;
    renderJobs();
  }
};
$("find").oninput = () => {
  state.watch = null;
  renderJobs();
};
$("open-settings").onclick = () => {
  go("home");
  openModal("settings");
};
$("queue-list").onclick = $("recent").onclick = async (e) => {
  if (e.target.closest("a")) return;
  const id = e.target.closest("[data-job]")?.dataset.job;
  if (!id) return;
  state.watch = null;
  if (e.target.closest("[data-act=delete]")) {
    if (!confirm("删除此任务的成片、字幕和记录？原始视频会保留。")) return;
    try {
      await api("/api/jobs/" + id, { method: "DELETE" });
      localStorage.removeItem("studio-" + id);
      await refresh();
    } catch (err) {
      errorText(err);
    }
    return;
  }
  if (e.target.closest("[data-act=cancel]")) {
    if (!confirm("终止这条任务？已经完成的其他任务不受影响。")) return;
    try {
      await post("/api/jobs/" + id + "/cancel", {});
      await refresh();
    } catch (err) {
      errorText(err);
    }
  } else await openJob(id);
};
async function openJob(id) {
  const n = ++editorIndex;
  try {
    const job = await api("/api/jobs/" + id);
    if (n !== editorIndex) return;
    if (job.status !== "completed") {
      $("job-info").textContent = job.stage + " · " + job.message;
      $("log").hidden = !(job.status === "failed" && job.task_dir);
      $("log").href = "/files/" + id + "/log";
      $("fallback").hidden =
        job.status !== "failed" || job.options.mode !== "advanced";
      $("fallback").onclick = () => {
        const preserved = {};
        for (const key of ["manual_cuts", "speed", "speed_ranges", "transitions", "silence_ids", "candidates", "decisions", "reburn_task", "rebuild_plan", "edited_subtitles", "allow_empty_subtitles"])
          if (job.options[key] != null) preserved[key] = job.options[key];
        submit([{...reuse(job), ...preserved, mode: "quick", auto_apply: false,
          base_task: job.options.base_task || job.options.reburn_task || job.task_id}]);
      };
      openModal("detail");
      return;
    }
    const base = "/files/" + id;
    const [cues, checks, draftInfo, candidates, plans, cardReviews] = await Promise.all([
      api(base + "/subtitles").catch(() => []),
      api(base + "/checks").catch(() => null),
      api("/api/jobs/" + id + "/edit-draft").catch(() => ({ draft: null })),
      api("/api/jobs/" + id + "/candidates").catch(() => ({ candidates: [], impact: [] })),
      api("/api/jobs/" + id + "/plans").catch(() => ({ plans: [] })),
      job.result.card_review ? api(base + "/card_review").catch(() => []) : Promise.resolve([]),
    ]);
    if (n !== editorIndex) return;
    state.returnTo = state.page;
    go("editor", true);
    const name =
      state.jobs.find((j) => j.task_id === id)?.video_name || "口播成片";
    const editor = {
      job,
      cues,
      base,
      dirty: false,
      clean: false,
      index: -1,
      boxes: [],
      name,
      draftVersion: draftInfo?.draft?.version ?? null,
      serverDraft: draftInfo?.draft || null,
      candidates: candidates?.candidates || [],
      cardReviews: cardReviews || [],
      candidateImpact: candidates?.impact || [],
      plans: plans?.plans || [],
      decisions: {},
      manualCuts: Array.isArray(job.options?.manual_cuts) ? job.options.manual_cuts.map((c) => ({ ...c })) : [],
      silenceIds: Array.isArray(job.options?.silence_ids) ? [...job.options.silence_ids] : [],
      speed: job.options?.speed || 1,
      transitions: Array.isArray(job.options?.transitions) ? [...job.options.transitions] : [],
      saveState: "ready",
      undo: [],
    };
    state.editor = editor;
    await loadFillerAudit(editor);
    if (n !== editorIndex || state.editor !== editor) return;
    setupEditor(checks);
  } catch (e) {
    errorText(e);
  }
}
$("back").onclick = async () => {
  if (state.editor.dirty) {
    if (!saveDraft()) {
      if (!confirm("草稿未能保存，仍要离开吗？")) return;
    } else {
      await persistServerDraft(state.editor);
    }
  }
  go(state.returnTo, true);
};
$("quit").onclick = async () => {
  try {
    if (state.busy) throw Error("请等待导入或提交结束。");
    await post("/api/shutdown", {});
    clearTimeout(refreshTimer);
    requestIndex++;
    document.body.innerHTML =
      '<main class="wrap"><h1>拾言剪辑已退出</h1><p>可以关闭这个页面。下次使用时请重新打开拾言剪辑。</p></main>';
  } catch (e) {
    errorText(e);
  }
};
function setupEditor(report) {
  const ed = state.editor,
    { job, cues, base, name } = ed,
    r = job.result;
  $("project").textContent = name;
  $("count").textContent = cues.length;
  $("saved").textContent = "已生成";
  $("draft-note").textContent = $("diff").textContent = "";
  $("warnings").textContent = (r.warnings || []).join("\n");
  const labels = {
    passed: "通过",
    failed: "未通过",
    partial: "部分检查完成",
    not_tested: "未测",
  };
  $("checks").textContent =
    report?.checks
      ?.map(
        (c) =>
          c.category +
          " · " +
          (labels[c.status] || c.status) +
          "\n" +
          (c.message || ""),
      )
      .join("\n\n") || "暂无检查记录。";
  for (const [id, key] of Object.entries({
    "video-download": "video",
    "srt-download": "srt",
    "speaker-file": "speakers",
    "checks-download": "checks",
    "text-review-download": "text_review",
    "transcript-download": "transcript",
    "mapped-transcript-download": "mapped_transcript",
    "display-transcript-download": "display_transcript",
    "display-edits-download": "display_edits",
    "reference-text-download": "reference_text",
    "reference-alignment-download": "reference_alignment",
    "term-suggestions-download": "term_suggestions",
    "content-candidates-download": "content_candidates",
    "speech-protections-download": "speech_protections",
    "speaker-report-download": "speaker_report",
  })) {
    const link = $(id);
    link.href = base + "/" + key;
    link.hidden = !r[key];
  }
  $("reference-report").hidden = !(r.reference_text || r.reference_alignment);
  ed.originalCues = structuredClone(cues);
  if (r.layout_report && ["interview", "steps", "quote"].includes(job.options?.preset))
    api(base + "/layout_report").then(data => {
      if (ed !== state.editor || ed.retimed) return;
      ed.autoRows = job.options.preset === "interview" ? data.style?.layout_rows || {} : {};
      ed.layoutShifts = Object.fromEntries(data.cues.map(c => [c.cue_id, c.layout?.shift_up || 0]));
      paint();
    }).catch(() => {});
  if (r.highlights)
    api(base + "/highlights")
      .then((data) => {
        if (ed !== state.editor) return;
        ed.highlights = Object.fromEntries(
          (data.highlights || []).map((h) => [h.index, h.highlight_word]),
        );
        paint();
      })
      .catch(() => {});
  const stem = name.replace(/\.[^.]+$/, "");
  $("video-download").download = stem + "-拾言剪辑.mp4";
  $("srt-download").download = stem + "-字幕.srt";
  $("query").hidden = true;
  $("query").value = "";
  renderCueRows(ed);
  const noiseRows = (r.silence_candidates || []).map(s => ({...s, silence: true, text: s.kind, reason: s.protect_reason || "请试听前后文，确认无人声后勾选"}));
  const reviewRows = [...(r.suggestions || []), ...noiseRows];
  $("review").hidden = r.mode !== "advanced" && r.action !== "review" && !noiseRows.length;
  $("review").textContent =
    r.action === "review" ? "审阅精简建议" : "查看精简记录";
  $("suggestions").replaceChildren();
  const syncApply = () => {
    const n = document.querySelectorAll("#suggestions input:checked").length;
    $("apply").disabled = !n;
    $("apply").textContent = n
      ? "应用所选建议并生成（已选 " + n + " 项）"
      : "请先勾选上方建议后再生成";
  };
  syncApply();
  $("apply").hidden = !reviewRows.length || (r.action !== "review" && !noiseRows.length);
  if (!reviewRows.length)
    $("suggestions").textContent = "没有可精简的原话。";
  for (const s of reviewRows) {
    const label = document.createElement("label"),
      review = s.silence || r.action === "review";
    if (review) {
      const box = document.createElement("input");
      box.type = "checkbox";
      box.value = s.id;
      box.dataset.silence = s.silence ? "true" : "false";
      box.disabled = s.silence && !s.deletable;
      box.onchange = syncApply;
      label.append(box);
    }
    label.append(
      document.createTextNode(
        (review
          ? ""
          : r.applied_ids.includes(s.id)
            ? "已剪去 · "
            : "已保留 · ") +
          s.start.toFixed(2) +
          "–" +
          s.end.toFixed(2) +
          " 秒　「" +
          s.text +
          "」",
      ),
    );
    const why = document.createElement("small");
    why.textContent = s.kind + " · " + s.reason;
    label.append(why);
    const listen = document.createElement("button");
    listen.type = "button";
    listen.textContent = "试听原声";
    listen.className = "soft";
    listen.onclick = (e) => {
      e.preventDefault();
      const audio = $("review-audio");
      pauseOtherAudio(audio);
      audio.onloadedmetadata = null;
      const play = () => {
        audio.currentTime = Math.max(0, s.start - 1);
        audio.play().catch(() => notice("原声暂时无法播放"));
      };
      audio.ontimeupdate = () => {
        if (audio.currentTime >= s.end + 1) audio.pause();
      };
      if (audio.getAttribute("src") !== base + "/source_video") {
        audio.onloadedmetadata = play;
        audio.src = base + "/source_video";
      } else play();
    };
    label.append(listen);
    $("suggestions").append(label);
  }
  const meta = r.output_media || r.input_media;
  ed.duration = meta.duration;
  ed.width = meta.width;
  ed.height = meta.height;
  $("dimensions").textContent = meta.width + " × " + meta.height;
  $("duration").textContent = fmtTenth(ed.duration);
  $("duration-seconds").textContent =
    "（总 " + fmtSecondsTenth(ed.duration) + " 秒）";
  $("scrub").max = ed.duration;
  document.querySelector(".ticks").innerHTML = Array.from(
    { length: 9 },
    (_, i) =>
      '<span style="left:' +
      i * 11.7 +
      '%">' +
      fmt(i * 0.117 * ed.duration) +
      "</span>",
  ).join("");
  document.querySelector(".wave").replaceChildren();
  api(base + "/waveform")
    .then((values) => {
      if (state.editor === ed)
        document.querySelector(".wave").innerHTML = values
          .map((n) => '<i style="height:' + Math.max(3, n) + '%"></i>')
          .join("");
    })
    .catch(() => {
      if (state.editor === ed)
        document.querySelector(".wave").textContent = "波形暂不可用";
    });
  setEditorOptions(job.options);
  $("speed").textContent = "1.0 ×";
  player.defaultPlaybackRate = 1;
  player.muted = false;
  $("mute").innerHTML = icon("volume-2");
  sync(0);
  showSource(false, 0);
  drawReel(base + "/video", ed.duration);
  ed.decisions = Object.fromEntries(
    (ed.candidates || []).map((row) => [row.id, row.decision || "pending"]),
  );
  renderPlanEditor(ed);
  renderSilences(ed);
  renderCandidates(ed);
  renderPlans(ed);
  let draft = ed.serverDraft;
  let fromServer = Boolean(draft);
  try {
    const localDraft = JSON.parse(localStorage.getItem("studio-" + job.task_id));
    if (!draft || (localDraft?.saved_at || 0) > (draft.saved_at || 0)) {
      draft = localDraft || draft;
      fromServer = !localDraft;
    }
  } catch {}
  if (draft) {
    restoreDraft(ed, draft);
    $("saved").textContent = fromServer ? "已恢复草稿 · 版本 " + draft.version : "已恢复旧本机草稿";
    notice(fromServer ? "已恢复服务器草稿，可继续编辑。" : "已恢复旧本机草稿，保存后将迁移到本机服务。");
    if (!fromServer) saveDraft();
  } else {
    ed.saveState = "ready";
  }
  if ((r.action === "review" && r.suggestions?.length) || noiseRows.length) openModal("suggest");
  ed.clipCuts = draft?.clipCuts || [];
  ed.clipSelected = new Set(draft?.clipSelected || []);
  ed.clipSuggestions = draft?.clipSuggestions || [];
  ed.clipUndo = [];
  ed.clipReady = false;
  renderClipReview();
  loadClipReview(ed);
}
function restoreDraft(ed, draft) {
  if (Array.isArray(draft.candidates)) ed.candidates = structuredClone(draft.candidates);
  if (draft.cues?.length && draft.cues.length === draft.text?.length) {
    ed.cues = structuredClone(draft.cues);
    ed.retimed = true;
    renderCueRows(ed);
  } else if (draft.cues?.length) {
    renderCueRows(ed);
  }
  if (Array.isArray(draft.text) && draft.text.length === ed.cues.length) {
    ed.boxes.forEach((b, i) => {
      b.value = draft.text[i] == null ? "" : String(draft.text[i]);
      fitBox(b);
    });
  }
  const legacyKeys = ["preset", "font", "subtitle_scale", "subtitle_bottom", "subtitle_style",
    "manual_cuts", "silence_ids", "speed", "speed_ranges", "transitions", "music", "music_track",
    "music_volume", "audio_mode"];
  const options = draft.options ||
    (legacyKeys.some((key) => key in draft) ? draft : null);
  if (options) {
    setEditorOptions(options);
    if (Array.isArray(draft.fillerHidden)) {
      ed.fillerHidden = new Set(draft.fillerHidden);
    } else if (Array.isArray(ed.fillers)) {
      const hidden = $("edit-hide-fillers").checked
        ? ed.fillers.filter((item) => item.default_hidden).map((item) => item.id)
        : [];
      const next = new Set(hidden);
      for (const id of options.visible_filler_ids || []) next.delete(id);
      for (const id of options.hidden_filler_ids || []) next.add(id);
      ed.fillerHidden = next;
    }
    renderFillerItems();
    if (Array.isArray(options.manual_cuts)) ed.manualCuts = options.manual_cuts.map((c) => ({ ...c }));
    if (Array.isArray(options.silence_ids)) ed.silenceIds = [...options.silence_ids];
    if (options.speed) ed.speed = options.speed;
    if (Array.isArray(options.transitions)) ed.transitions = [...options.transitions];
  }
  if (Array.isArray(draft.decisions)) {
    for (const row of draft.decisions) {
      if (row && row.id) ed.decisions[row.id] = row.decision;
    }
  } else if (draft.decisions && typeof draft.decisions === "object") {
    ed.decisions = { ...ed.decisions, ...draft.decisions };
  }
  const hadChange = (draft.text?.length === ed.cues.length);
  if (hadChange || draft.cues || draft.options) {
    ed.dirty = true;
    ed.unsaved = false;
    paint();
    renderPlanEditor(ed);
    renderSilences(ed);
    renderCandidates(ed);
  }
}
// Manual deletion and review use the current clean video's time axis.
function mergedClipCuts(ed) {
  const rows = [...(ed.clipCuts || []), ...(ed.clipSuggestions || [])
    .filter(s => s.deletable && ed.clipSelected?.has(s.id))]
    .map(s => ({start: +s.start, end: +s.end})).sort((a, b) => a.start - b.start);
  const merged = [];
  for (const row of rows) {
    const last = merged.at(-1);
    if (last && row.start <= last.end) last.end = Math.max(last.end, row.end);
    else merged.push({...row});
  }
  return merged;
}
const clipTime = t => fmt(t) + "." + String(Math.round((t % 1) * 100)).padStart(2, "0");
function clipCheckpoint(ed) {
  ed.clipUndo.push({cuts: structuredClone(ed.clipCuts), selected: [...ed.clipSelected]});
  if (ed.clipUndo.length > 100) ed.clipUndo.shift();
}
function clipChanged() {
  state.editor.dirty = state.editor.unsaved = true;
  $("saved").textContent = "剪切待生成";
  renderClipReview();
}
function clipListen(start, end) {
  const video = $("clip-player");
  video.currentTime = Math.max(0, start - .6);
  video.ontimeupdate = () => { if (video.currentTime >= end + .6) video.pause(); };
  video.play().catch(() => notice("视频正在加载，请点击播放器播放。"));
}
function renderClipReview() {
  const ed = state.editor;
  if (!ed) return;
  $("clip-ranges").replaceChildren();
  for (const [i, cut] of (ed.clipCuts || []).entries()) {
    const row = document.createElement("div");
    row.className = "clip-item";
    const text = document.createElement("span");
    text.textContent = `${clipTime(cut.start)}–${clipTime(cut.end)} · ${(cut.end - cut.start).toFixed(2)} 秒`;
    const listen = document.createElement("button"), restore = document.createElement("button");
    listen.textContent = "试听"; listen.className = restore.className = "soft";
    listen.onclick = () => clipListen(cut.start, cut.end);
    restore.textContent = "恢复保留";
    restore.onclick = () => { clipCheckpoint(ed); ed.clipCuts.splice(i, 1); clipChanged(); };
    row.append(text, listen, restore);
    $("clip-ranges").append(row);
  }
  if (!ed.clipCuts?.length) $("clip-ranges").textContent = "尚未手动选段。播放到起点和终点分别标记，然后加入删除列表。";
  $("clip-suggestions").replaceChildren();
  for (const suggestion of ed.clipSuggestions || []) {
    const row = document.createElement("div"), label = document.createElement("label");
    row.className = "clip-item";
    const box = document.createElement("input");
    box.type = "checkbox"; box.checked = ed.clipSelected.has(suggestion.id);
    box.disabled = !suggestion.deletable;
    box.onchange = () => {
      clipCheckpoint(ed);
      if (box.checked) ed.clipSelected.add(suggestion.id); else ed.clipSelected.delete(suggestion.id);
      clipChanged();
    };
    const text = document.createElement("span"), why = document.createElement("small");
    text.textContent = `${clipTime(suggestion.start)}–${clipTime(suggestion.end)} · ${suggestion.kind || "待确认"} ${suggestion.text || ""}`;
    why.textContent = suggestion.reason + (suggestion.deletable ? " · 待你确认" : " · 已保护，不删除");
    label.append(box, text, why);
    const listen = document.createElement("button");
    listen.className = "soft"; listen.textContent = "试听前后文";
    listen.onclick = () => clipListen(suggestion.start, suggestion.end);
    row.append(label, listen);
    $("clip-suggestions").append(row);
  }
  const cuts = mergedClipCuts(ed), removed = cuts.reduce((sum, c) => sum + c.end - c.start, 0);
  $("clip-impact").textContent = `待删除 ${cuts.length} 段（重叠已合并），预计缩短 ${removed.toFixed(2)} 秒；生成后约 ${Math.max(0, ed.duration - removed).toFixed(2)} 秒。`;
  $("clip-submit").disabled = !cuts.length || ed.duration - removed < .2;
  $("clip-submit").textContent = cuts.length ? `应用剪切并生成 · 缩短 ${removed.toFixed(2)} 秒` : "请选择要删除的片段";
  $("clip-undo").disabled = !ed.clipUndo?.length;
  const count = (ed.clipSuggestions || []).filter(s => s.deletable).length;
  $("clip-count").textContent = ed.clipReady ? `${count} 条` : ed.clipLoading ? "检测中…" : "待检测";
  $("clip-overview").replaceChildren();
  const summary = document.createElement("b");
  summary.textContent = ed.clipReady ? `剪切建议 ${count} 条 · 已选 ${ed.clipSelected.size} 条` : ed.clipLoading ? "正在检测语气词、重复与疑似无人声…" : "剪切建议未完成检测 · 点击查看或重试";
  $("clip-overview").append(summary);
  for (const item of (ed.clipSuggestions || []).filter(s => s.deletable).slice(0, 3)) {
    const button = document.createElement("button");
    button.className = "soft";
    button.textContent = `${clipTime(item.start)} ${item.kind || "待确认"} · 查看建议`;
    button.onclick = () => openClipEditor(true);
    $("clip-overview").append(button);
  }
}
async function loadClipReview(ed, refresh = false) {
  if (ed.clipLoading) return;
  ed.clipLoading = true;
  $("clip-detect").disabled = true;
  $("clip-review-status").textContent = "正在本机检测语气词、重说和疑似无人声，原片不会被自动修改…";
  renderClipReview();
  try {
    const report = await post(`/api/jobs/${ed.job.task_id}/cut-suggestions`, {refresh});
    if (state.editor !== ed) return;
    ed.clipSuggestions = report.suggestions;
    ed.clipReady = true;
    const ids = new Set(report.suggestions.filter(s => s.deletable).map(s => s.id));
    ed.clipSelected = new Set([...ed.clipSelected].filter(id => ids.has(id)));
    $("clip-review-status").textContent = report.suggestions.length ? report.note : "本地检测未发现可靠候选。仍可手动剪段；语义废话建议需配置进阶 API。";
  } catch (error) {
    if (state.editor === ed) $("clip-review-status").textContent = "建议检测未完成：" + error.message + "。可重试，也可以手动选段。";
  } finally {
    ed.clipLoading = false;
    if (state.editor === ed) { $("clip-detect").disabled = false; renderClipReview(); }
  }
}
function openClipEditor(review = false) {
  const ed = state.editor, video = $("clip-player");
  player.pause();
  const url = ed.base + "/clean_source";
  if (video.getAttribute("src") !== url) {
    video.src = url;
    video.onloadedmetadata = () => { video.currentTime = Math.min(player.currentTime, video.duration); };
  } else video.currentTime = player.currentTime;
  $("clip-feedback").textContent = "可手动输入秒数，或用播放器定位后标记。字幕清空只隐藏文字；此处会剪掉音画。";
  $("clip-start").max = $("clip-end").max = ed.duration;
  openModal("clip-editor");
  if (review) $("clip-review-status").scrollIntoView({block: "nearest"});
}
$("manual-cut-open").onclick = () => openClipEditor();
$("clip-review-open").onclick = () => openClipEditor(true);
$("clip-mark-start").onclick = () => { $("clip-start").value = $("clip-player").currentTime.toFixed(2); };
$("clip-mark-end").onclick = () => { $("clip-end").value = $("clip-player").currentTime.toFixed(2); };
$("clip-add").onclick = () => {
  const ed = state.editor, start = +$("clip-start").value, end = +$("clip-end").value;
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end - start < .02 || end > ed.duration)
    return $("clip-feedback").textContent = "起点必须早于终点，至少选择 0.02 秒，并且不能超出片长。";
  clipCheckpoint(ed); ed.clipCuts.push({start, end}); clipChanged();
  $("clip-feedback").textContent = "已加入删除列表；点击下方“应用剪切并生成”才会生效。";
};
$("clip-undo").onclick = () => {
  const ed = state.editor, previous = ed.clipUndo.pop();
  if (previous) { ed.clipCuts = previous.cuts; ed.clipSelected = new Set(previous.selected); clipChanged(); }
};
$("clip-detect").onclick = () => loadClipReview(state.editor, true);
$("clip-submit").onclick = () => $("reburn").click();
$("clip-editor").addEventListener("close", () => { $("clip-player").pause(); });

function renderCueRows(ed) {
  const cues = ed.cues;
  ed.boxes = [];
  ed.caret = null;
  $("count").textContent = cues.length;
  $("lines").replaceChildren();
  $("lines").scrollTop = 0;
  if (!cues.length) $("lines").textContent = "没有可编辑的字幕。";
  for (const [i, c] of cues.entries()) {
    const row = document.createElement("div");
    row.className = "cue";
    const jump = document.createElement("button");
    jump.textContent = fmt(c.start);
    jump.title = c.start.toFixed(2) + " – " + c.end.toFixed(2) + " 秒";
    jump.onclick = () => seek(c.start + 0.01, false);
    const box = document.createElement("textarea");
    box.value = c.text;
    box.rows = c.text.split("\n").length;
    box.spellcheck = false;
    box.setAttribute("aria-label", "字幕 " + (i + 1));
    const rememberCaret = () => {
      if (state.editor !== ed) return;
      ed.caret = { index: i, position: box.selectionStart };
    };
    box.addEventListener("focus", rememberCaret);
    box.addEventListener("click", rememberCaret);
    box.addEventListener("keyup", rememberCaret);
    box.addEventListener("select", rememberCaret);
    box.addEventListener("blur", rememberCaret);
    box.onfocus = () => {
      player.pause();
      if (ed.index !== i) seek(c.start + 0.01, false);
    };
    box.oninput = () => {
      fitBox(box);
      rememberCaret();
      changed(true);
    };
    ed.boxes.push(box);
    row.append(jump, box);
    $("lines").append(row);
  }
  ed.boxes.forEach(fitBox);
  setCueTimeFields();
}
function setCueTimeFields() {
  const ed = state.editor;
  const cue = ed?.cues?.[ed.index];
  const start = $("cue-start"),
    end = $("cue-end"),
    apply = $("cue-apply");
  if (!start || !end || !apply) return;
  start.disabled = end.disabled = apply.disabled = !cue;
  start.value = cue ? cue.start.toFixed(2) : "";
  end.value = cue ? cue.end.toFixed(2) : "";
}
function fitBox(b) {
  b.style.height = "auto";
  b.style.height = b.scrollHeight + "px";
}
// Keep only explicit choices in drafts. Resolve the rest against the active template.
const inks = { text_color: "正文", accent_color: "高亮", outline_color: "描边", box_color: "底板" };
let choices = {};
const currentTemplate = () => state.presets.find(p => p.id === pickValue("looks"))?.template;
function readSubtitlePanel() {
  return {
    preset: pickValue("looks"),
    font: $("edit-font").value,
    subtitle_scale: +$("size").value,
    subtitle_bottom: +$("pos").value,
    subtitle_style: { ...choices },
  };
}
function writeSubtitlePanel(o) {
  choices = { ...o.subtitle_style };
  select("looks", o.preset || "default");
  if (o.font && !Array.from($("edit-font").options).some(x => x.value === o.font))
    $("edit-font").add(new Option(o.font, o.font));
  $("edit-font").value = o.font || "";
  $("size").value = o.subtitle_scale || 100;
  $("pos").value = o.subtitle_bottom ?? Math.round(100 * (currentTemplate()?.bottom_margin_ratio ?? .15));
  syncSubtitlePanel();
}
function resolvedTemplate() {
  return { ...currentTemplate(), ...state.palettes[choices.palette], ...choices };
}
function syncSubtitlePanel() {
  const t = resolvedTemplate();
  $("palette").value = choices.palette || "";
  $("weight").value = choices.font_weight || "";
  $("sub-effects").value = choices.effects == null ? "" : choices.effects ? "on" : "off";
  for (const key of Object.keys(inks)) {
    $(key).value = $("hex-" + key).value = t[key];
  }
  $("opacity").value = Math.round(t.box_opacity * 100);
  $("opacity-value").textContent = $("opacity").value + "%";
  all("[data-reset]").forEach(b => b.disabled = !(b.dataset.reset in choices));
}
function changeChoice(key, value) {
  if (value === "") delete choices[key];
  else choices[key] = value;
  syncSubtitlePanel();
  changed(true);
}
function initSubtitlePanel(styles) {
  state.palettes = styles.palettes;
  state.styleFonts = styles.fonts;
  state.fontAliases = styles.font_aliases;
  state.fontRatios = styles.font_ratios;
  for (const id of ["font", "edit-font"]) {
    const menu = $(id);
    for (const [label, family] of Object.entries(state.fontAliases)) {
      const existing = Array.from(menu.options).find(o => o.value === family);
      const option = existing || new Option(label, family);
      option.textContent = label + (state.styleFonts.includes(family) ? "" : "（未安装）");
      if (!existing) menu.add(option);
    }
  }
  for (const [id, field] of Object.entries({
    "person-name": "speaker", "person-side": "side", "step-number": "number", "step-title": "title", "step-zone": "zone",
  })) {
    $(id).oninput = e => {
      const ed = state.editor, index = ed.cues[ed.index]?.index;
      if (!index) return;
      let value = e.target.value.replace(/[{}\\]/g, "");
      if (field === "number") value = value.replace(/[^0-9]/g, "");
      e.target.value = value;
      const rows = structuredClone(choices.layout_rows || {});
      const row = rows[index] ||= {};
      if (value) row[field] = value;
      else delete row[field];
      choices.layout_rows = rows;
      changed(true);
    };
  }
  for (const name of Object.keys(styles.palettes)) $("palette").add(new Option(name, name));
  for (const [key, label] of Object.entries(inks)) {
    const row = document.createElement("div");
    row.className = "ink-row";
    row.innerHTML = `<label for="${key}">${label}</label>
      <input type="color" id="${key}">
      <input type="text" id="hex-${key}" aria-label="${label} HEX" required
        maxlength="7" pattern="#[0-9A-Fa-f]{6}" title="请输入 # 和六位十六进制颜色">
      <button data-reset="${key}" aria-label="恢复${label}">恢复</button>`;
    $("swatches").append(row);
    const hex = $("hex-" + key);
    $(key).oninput = e => changeChoice(key, e.target.value.toUpperCase());
    hex.oninput = () => {
      if (hex.validity.valid) changeChoice(key, hex.value.toUpperCase());
    };
    hex.onblur = () => {
      if (!hex.validity.valid) {
        notice("颜色格式应为 # 加六位十六进制数，已保留原色");
        syncSubtitlePanel();
      }
    };
  }
  all("[data-reset]").forEach(b => b.onclick = () => changeChoice(b.dataset.reset, ""));
  $("palette").onchange = e => {
    for (const key of [...Object.keys(inks), "box_opacity"]) delete choices[key];
    changeChoice("palette", e.target.value);
  };
  $("opacity").oninput = e => changeChoice("box_opacity", +e.target.value / 100);
  $("weight").onchange = e => changeChoice("font_weight", +e.target.value || "");
  $("sub-effects").onchange = e => changeChoice("effects", e.target.value === "" ? "" : e.target.value === "on");
  $("reset-template").onclick = () => {
    writeSubtitlePanel({ preset: pickValue("looks") });
    changed(true);
  };
  $("reset-size").onclick = () => { $("size").value = 100; changed(true); };
  $("reset-pos").onclick = () => {
    $("pos").value = Math.round(currentTemplate().bottom_margin_ratio * 100);
    changed(true);
  };
}
function setEditorOptions(o) {
  $("edit-line-mode").value = o.line_mode || "double";
  $("edit-hide-fillers").checked = !!o.hide_fillers;
  writeSubtitlePanel(o);
  checked("normalize", o.audio_mode !== "original");
  checked("denoise", o.audio_mode === "denoise");
  checked("bgm", o.music);
  if (o.music_track) select("edit-music-track", o.music_track === "deep" ? "restrained" : o.music_track);
  if (o.music_volume != null) $("edit-music-volume").value = Math.round((o.music_volume ?? 1) * 100);
  if (o.speed) select("edit-speed", String(o.speed));
  const ed = state.editor;
  if (Array.isArray(o.manual_cuts)) {
    ed.manualCuts = o.manual_cuts.map((c) => ({ start: +c.start, end: +c.end }));
  }
  ed.speedRanges = Array.isArray(o.speed_ranges)
    ? o.speed_ranges
        .filter((r) => r && Number.isFinite(+r.start) && Number.isFinite(+r.end))
        .map((r) => ({ start: +r.start, end: +r.end, speed: +r.speed || 1 }))
    : [];
  if (Array.isArray(o.silence_ids)) ed.silenceIds = [...o.silence_ids];
  if (Array.isArray(o.transitions)) ed.transitions = o.transitions.map((t) => ({ ...t }));
  const first = ed.transitions?.[0];
  select("edit-transition", first?.kind || "hard");
  select("transition-ms", String(first?.duration_ms || 180));
  renderPlanEditor(ed);
  renderSilences(ed);
  paint();
}
function editorOptions() {
  const ed = state.editor;
  const cuts = ed?.manualCuts || [];
  const kind = $("edit-transition")?.value || "hard";
  const ms = +$("transition-ms")?.value || 180;
  const transitions = cuts.map((c) => ({ at: +c.end, kind, duration_ms: kind === "xfade" ? ms : 0 }));
  if (ed) ed.transitions = transitions;
  const filler = fillerOptionLists(ed);
  return {
    ...readSubtitlePanel(),
    hide_fillers: $("edit-hide-fillers").checked,
    line_mode: $("edit-line-mode").value,
    hidden_filler_ids: filler.hidden_filler_ids,
    visible_filler_ids: filler.visible_filler_ids,
    audio_mode: on("denoise")
      ? "denoise"
      : on("normalize")
        ? "normalize"
        : "original",
    music: on("bgm"),
    ...(on("bgm") ? {
      music_track: $("edit-music-track")?.value || "calm",
      music_volume: Number($("edit-music-volume")?.value ?? 100) / 100,
    } : {music_track: null, music_volume: null}),
    manual_cuts: cuts.map((c) => ({ start: +c.start, end: +c.end })),
    speed: +(ed?.speed || 1),
    speed_ranges: (ed?.speedRanges || []).map((r) => ({
      start: +r.start, end: +r.end, speed: +r.speed,
    })),
    transitions,
    silence_ids: [...(ed?.silenceIds || [])],
    trim_silence: Boolean(ed?.job.options.trim_silence || ed?.silenceIds?.length),
    allow_empty_subtitles: true,
  };
}
function draftPayload(ed) {
  const baseTask = ed.job.result?.base_task || ed.job.options?.reburn_task || ed.job.task_id;
  const regenerated = Boolean(ed.job.result?.base_task || ed.job.options?.reburn_task);
  return {
    base_version: ed.draftVersion ?? 0,
    base_task: baseTask,
    ...(regenerated ? { result_task: ed.job.task_id } : {}),
    text: ed.boxes.map((b) => b.value),
    cues: ed.cues,
    candidates: structuredClone(ed.candidates || []),
    clipCuts: ed.clipCuts || [],
    clipSelected: [...(ed.clipSelected || [])],
    clipSuggestions: ed.clipSuggestions || [],
    options: editorOptions(),
    decisions: Object.entries(ed.decisions || {})
      .filter(([, d]) => d && d !== "pending")
      .map(([id, decision]) => ({ id, decision })),
  };
}
async function persistServerDraft(ed) {
  if (!ed || ed !== state.editor) return null;
  if (ed.saveInFlight) {
    ed.saveAgain = true;
    return ed.saveInFlight;
  }
  const run = async () => {
    const revision = ed.editRevision || 0;
    ed.saveState = "saving";
    $("saved").textContent = "正在保存草稿…";
    try {
      const saved = await post("/api/jobs/" + ed.job.task_id + "/edit-draft", draftPayload(ed));
      if (ed !== state.editor) return;
      ed.serverDraft = saved;
      ed.draftVersion = saved.version;
      ed.saveState = saved.result_task ? "result" : "saved";
      ed.unsaved = (ed.editRevision || 0) !== revision;
      if (ed.unsaved) ed.saveAgain = true;
      $("saved").textContent =
        (saved.result_task ? "已保存 · 成片版本 " : "已保存草稿 · 尚未重新生成，版本 ") +
        saved.version;
      $("draft-note").textContent = saved.base_task
        ? "原任务 " + saved.base_task.slice(0, 8) + "…"
        : "";
    } catch (e) {
      if (ed !== state.editor) return;
      ed.saveState = /草稿已被更新/.test(e.message) ? "conflict" : "failed";
      ed.unsaved = true;
      $("saved").textContent = ed.saveState === "conflict" ? "草稿冲突，请刷新" : "服务器保存失败";
      notice("草稿保存到服务器失败：" + e.message + "。本机浏览器副本仍保留，请勿关闭页面。");
    }
  };
  ed.saveInFlight = (async () => {
    try {
      do {
        ed.saveAgain = false;
        await run();
      } while (ed.saveAgain && ed === state.editor);
      return !["failed", "conflict"].includes(ed.saveState);
    } finally {
      ed.saveInFlight = null;
    }
  })();
  return ed.saveInFlight;
}
let draftTimer = null;
function queueServerDraft(ed) {
  clearTimeout(draftTimer);
  draftTimer = setTimeout(() => persistServerDraft(ed), 500);
}
function saveDraft(quiet = true) {
  const ed = state.editor;
  try {
    localStorage.setItem(
      "studio-" + ed.job.task_id,
      JSON.stringify({
        saved_at: Date.now() / 1000,
        ...editorOptions(),
        fillerHidden: Array.isArray(ed.fillers) ? [...ed.fillerHidden] : undefined,
        text: ed.boxes.map((b) => b.value),
        cues: ed.retimed ? ed.cues : undefined,
        decisions: ed.decisions,
        clipCuts: ed.clipCuts || [],
        clipSelected: [...(ed.clipSelected || [])],
        clipSuggestions: ed.clipSuggestions || [],
      }),
    );
  } catch {
    notice("浏览器没有可用草稿空间。请重新生成以保留修改。");
    return false;
  }
  ed.unsaved = true;
  if (quiet) queueServerDraft(ed);
  else persistServerDraft(ed);
  return true;
}
$("save").onclick = () => {
  if (saveDraft(false)) notice("正在保存草稿到服务器…");
};
window.addEventListener("beforeunload", (e) => {
  if (state.page === "editor" && state.editor?.unsaved && !saveDraft()) {
    e.preventDefault();
    e.returnValue = "";
  }
});
$("revert").onclick = () => {
  const ed = state.editor;
  if (
    ed.dirty &&
    !confirm("恢复此成片的字幕和设置，并移除当前服务器和浏览器中的草稿？")
  )
    return;
  try {
    localStorage.removeItem("studio-" + ed.job.task_id);
  } catch {}
  api("/api/jobs/" + ed.job.task_id + "/edit-draft", { method: "DELETE" })
    .then(() => {
      if (ed === state.editor) {
        ed.draftVersion = null;
        ed.serverDraft = null;
      }
    })
    .catch(() => {});
  ed.cues = structuredClone(ed.originalCues);
  ed.retimed = false;
  ed.index = -1;
  renderCueRows(ed);
  ed.boxes.forEach((b, i) => {
    b.value = ed.cues[i].text;
    fitBox(b);
  });
  ed.dirty = ed.unsaved = false;
  ed.decisions = Object.fromEntries(
    (ed.candidates || []).map((row) => [row.id, row.decision || "pending"]),
  );
  ed.manualCuts = [];
  ed.silenceIds = [];
  ed.speed = 1;
  ed.transitions = [];
  ed.clipCuts = [];
  ed.clipSelected = new Set();
  ed.clipUndo = [];
  renderClipReview();
  setEditorOptions(ed.job.options);
  renderCandidates(ed);
  $("saved").textContent = "已生成 · 草稿已清除";
  showSource(false);
  $("query").value = "";
  $("query").oninput();
};
const candidateLabels = {
  cut: "剪段",
  correction: "纠字",
  chapter: "章节卡",
  highlight: "重点项",
  speaker: "说话人",
};
function sourceDuration(ed) {
  return ed?.job.result?.input_media?.duration || ed?.duration || 0;
}
function playSourceRange(start, end) {
  const ed = state.editor;
  if (!ed) return;
  pauseOtherAudio($("review-audio"));
  player.pause();
  const audio = $("review-audio");
  const url = ed.base + "/source_video";
  const begin = () => {
    audio.currentTime = Math.max(0, start);
    audio.ontimeupdate = () => {
      if (audio.currentTime >= end) {
        audio.pause();
        audio.ontimeupdate = null;
      }
    };
    audio.play().catch(() => notice("原声暂时无法播放"));
  };
  if (audio.getAttribute("src") !== url) {
    audio.onloadedmetadata = begin;
    audio.src = url;
  } else begin();
}
function pauseOtherAudio(except) {
  for (const node of [
    player, $("review-audio"), $("music-preview"),
    $("compare-source"), $("compare-final"),
  ]) {
    if (node && node !== except && !node.paused) node.pause();
  }
}
function renderPlanEditor(ed) {
  const box = $("cuts");
  if (!box) return;
  ed.sourceDuration = sourceDuration(ed);
  select("edit-speed", String(ed.speed || 1));
  const cuts = [...(ed.manualCuts || [])].sort((a, b) => a.start - b.start);
  box.replaceChildren();
  if (!cuts.length) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = "还没有手动剪段。可在时间轴上拖动选区，或输入原片起止秒数后加入。";
    box.append(p);
  }
  cuts.forEach((cut, index) => {
    const row = document.createElement("div");
    row.className = "candidate-row";
    const span = document.createElement("span");
    span.textContent =
      "剪段 " + (index + 1) + " · " + cut.start.toFixed(2) + "–" + cut.end.toFixed(2) +
      " 秒（缩短 " + (cut.end - cut.start).toFixed(2) + " 秒）";
    const listen = document.createElement("button");
    listen.type = "button";
    listen.className = "soft";
    listen.textContent = "听前后";
    listen.onclick = () => playSourceRange(Math.max(0, cut.start - 1), cut.end + 1);
    const del = document.createElement("button");
    del.type = "button";
    del.className = "soft";
    del.textContent = "删除";
    del.onclick = () => {
      pushUndo(ed);
      ed.manualCuts = ed.manualCuts.filter((c) => c !== cut);
      changed();
      renderPlanEditor(ed);
    };
    row.append(span, listen, del);
    box.append(row);
  });
  renderSpeedRanges(ed);
  const selected = ed.selection;
  const marker = $("selection");
  if (marker) {
    const total = ed.sourceDuration || ed.duration || 1;
    if (selected && selected[1] > selected[0]) {
      marker.hidden = false;
      marker.style.left = (100 * selected[0]) / total + "%";
      marker.style.width = (100 * (selected[1] - selected[0])) / total + "%";
    } else marker.hidden = true;
  }
}
function renderSpeedRanges(ed) {
  const box = $("speed-ranges");
  if (!box) return;
  box.replaceChildren();
  const rows = ed.speedRanges || [];
  if (!rows.length) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = "还没有选段变速。可先在时间轴拖选或填写起止秒数，再选择倍速后加入。";
    box.append(p);
    return;
  }
  rows.forEach((range, index) => {
    const row = document.createElement("div");
    row.className = "candidate-row";
    const span = document.createElement("span");
    span.textContent =
      "变速 " + (index + 1) + " · " + range.start.toFixed(2) + "–" + range.end.toFixed(2) +
      " 秒 · " + range.speed + "×（预计 " +
      ((range.end - range.start) / (range.speed || 1)).toFixed(2) + " 秒）";
    const listen = document.createElement("button");
    listen.type = "button";
    listen.className = "soft";
    listen.textContent = "听前后";
    listen.onclick = () => playSourceRange(Math.max(0, range.start - 1), range.end + 1);
    const del = document.createElement("button");
    del.type = "button";
    del.className = "soft";
    del.textContent = "删除";
    del.onclick = () => {
      pushUndo(ed);
      ed.speedRanges = (ed.speedRanges || []).filter((r) => r !== range);
      changed();
      renderPlanEditor(ed);
    };
    row.append(span, listen, del);
    box.append(row);
  });
}
function pushUndo(ed) {
  ed.undo = ed.undo || [];
  ed.undo.push({
    cuts: structuredClone(ed.manualCuts || []),
    silences: [...(ed.silenceIds || [])],
    speedRanges: structuredClone(ed.speedRanges || []),
    speed: ed.speed || 1,
    transitions: structuredClone(ed.transitions || []),
  });
  if (ed.undo.length > 50) ed.undo.shift();
}
function renderSilences(ed) {
  const box = $("silences");
  if (!box) return;
  const rows = ed.job.result?.silence_candidates || [];
  const applied = new Set(ed.job.result?.applied_silences || []);
  box.replaceChildren();
  if (!rows.length) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = ed.job.options.trim_silence
      ? "这个任务没有检测到可剪的无人声片段。"
      : "这个任务未开启精简停顿；候选需要重新生成并开启无人声审阅。";
    box.append(p);
    return;
  }
  const summary = document.createElement("p");
  summary.className = "hint";
  const selected = rows.filter((r) => ed.silenceIds?.includes(r.id) && r.deletable);
  const predicted = selected.reduce((sum, r) => sum + (r.saving ?? (r.end - r.start)), 0);
  const orig = ed.job.result?.input_media?.duration;
  const out = ed.job.result?.output_media?.duration;
  const cutsTotal = (ed.manualCuts || []).reduce((sum, c) => sum + (c.end - c.start), 0);
  const actualShorten = orig && out ? Math.max(0, orig - out) : null;
  const predictedTotal = predicted + cutsTotal;
  summary.textContent =
    "候选 " + rows.length + " 处；可剪 " + rows.filter((r) => r.deletable).length +
    " 处；当前勾选停顿预计缩短 " + predicted.toFixed(2) + " 秒、手动剪段 " +
    cutsTotal.toFixed(2) + " 秒，合计预计 " + predictedTotal.toFixed(2) + " 秒（未含变速/转场）" +
    (actualShorten != null
      ? "；上次成片实际缩短 " + actualShorten.toFixed(2) + " 秒（原片 " +
        orig.toFixed(2) + " → 成片 " + out.toFixed(2) + " 秒）" +
        "，与预计差 " + (predictedTotal - actualShorten).toFixed(2) + " 秒"
      : "");
  box.append(summary);
  for (const row of rows) {
    const card = document.createElement("div");
    card.className = "candidate-row";
    const label = document.createElement("label");
    const check = document.createElement("input");
    check.type = "checkbox";
    check.checked = selected.includes(row);
    check.disabled = !row.deletable;
    check.onchange = () => {
      pushUndo(ed);
      const set = new Set(ed.silenceIds || []);
      if (check.checked) set.add(row.id);
      else set.delete(row.id);
      ed.silenceIds = [...set];
      changed();
      renderSilences(ed);
    };
    label.append(check, document.createTextNode(
      " " + row.start.toFixed(2) + "–" + row.end.toFixed(2) + " 秒 · " + (row.kind || "停顿") +
      " · 时长 " + (row.duration ?? row.end - row.start).toFixed(2) + " 秒 · 可缩短 " +
      (row.saving ?? row.end - row.start).toFixed(2) + " 秒" +
      (applied.has(row.id) ? " · 上次已剪" : ""),
    ));
    const why = document.createElement("small");
    why.textContent = row.deletable
      ? "可删除（确认后才会剪）"
      : "受保护，不能删除：" + (row.protect_reason || "保护规则");
    const listen = document.createElement("button");
    listen.type = "button";
    listen.className = "soft";
    listen.textContent = "听前后";
    listen.onclick = () => playSourceRange(Math.max(0, row.start - 1), row.end + 1);
    card.append(label, why, listen);
    box.append(card);
  }
}
function renderCandidates(ed) {
  const box = $("candidates");
  if (!box) return;
  box.replaceChildren();
  const rows = ed.candidates || [];
  if (!rows.length) {
    const p = document.createElement("p");
    p.className = "hint";
    p.textContent = "这个任务没有候选方案。";
    box.append(p);
    return;
  }
  const impactById = Object.fromEntries((ed.candidateImpact || []).map((r) => [r.id, r]));
  for (const row of rows) {
    const card = document.createElement("div");
    card.className = "candidate-row";
    const decision = ed.decisions?.[row.id] || row.decision || "pending";
    card.dataset.decision = decision;
    const title = document.createElement("b");
    title.textContent =
      (candidateLabels[row.type] || row.type) + " · " + row.start.toFixed(2) + "–" + row.end.toFixed(2) + " 秒";
    const quote = document.createElement("div");
    quote.textContent =
      "原话：" + (row.quote || row.text || "（无原话文本）") +
      (row.type === "correction" ? " → 建议：" + (row.text || "") : "");
    const impact = impactById[row.id];
    const info = document.createElement("small");
    info.textContent =
      (row.reason ? row.reason + " · " : "") +
      "来源 " + (row.source || "model") +
      (row.confidence != null ? " · 置信度 " + row.confidence : "") +
      (impact ? " · 删除后缩短 " + (impact.saving || 0).toFixed(2) + " 秒" +
        (impact.mapped_start != null ? " · 剪后位置 " + impact.mapped_start.toFixed(2) + "–" + impact.mapped_end.toFixed(2) + " 秒" : " · 原话位于已剪区") : "");
    const cardReview = (ed.cardReviews || []).find(c => c.id === row.id);
    if (cardReview?.review_reason) info.textContent += " · 卡片待复核：" + cardReview.review_reason;
    const controls = document.createElement("div");
    const selectEl = document.createElement("select");
    for (const [value, text] of [["pending", "未决"], ["accepted", "接受"], ["rejected", "拒绝"]]) {
      const option = document.createElement("option");
      option.value = value;
      option.textContent = text;
      if (value === decision) option.selected = true;
      selectEl.append(option);
    }
    selectEl.onchange = () => {
      ed.decisions = ed.decisions || {};
      ed.decisions[row.id] = selectEl.value;
      card.dataset.decision = selectEl.value;
      changed();
      saveDraft();
    };
    const listen = document.createElement("button");
    listen.type = "button";
    listen.className = "soft";
    listen.textContent = "听原话";
    listen.onclick = () => playSourceRange(Math.max(0, row.start - 0.8), row.end + 0.8);
    controls.append(selectEl, listen);
    if (row.type === "chapter" || row.type === "highlight" || row.type === "speaker") {
      const textInput = document.createElement("input");
      textInput.type = "text";
      textInput.value = row.text || "";
      textInput.placeholder = "卡片/说话人文字";
      textInput.oninput = () => { row.text = textInput.value; changed(); };
      const startInput = document.createElement("input");
      startInput.type = "number"; startInput.step = "0.01"; startInput.value = row.start;
      startInput.oninput = () => { row.start = +startInput.value; changed(); };
      const endInput = document.createElement("input");
      endInput.type = "number"; endInput.step = "0.01"; endInput.value = row.end;
      if (row.type === "highlight") row.evidence_end ??= row.end;
      endInput.oninput = () => {
        if (row.type === "highlight" && +endInput.value < row.evidence_end) {
          endInput.value = row.end;
          return notice("重点卡片不能早于原话说完的时间。");
        }
        row.end = +endInput.value; changed();
      };
      controls.append(textInput, startInput, endInput);
    }
    card.append(title, quote, info, controls);
    box.append(card);
  }
}
function renderPlans(ed) {
  const list = $("plans");
  if (!list) return;
  list.replaceChildren();
  for (const plan of ed.plans || []) {
    const option = document.createElement("option");
    option.value = String(plan.version);
    option.textContent =
      "版本 " + plan.version + " · " + plan.label +
      (plan.state === "regenerated" ? "（已成片）" : "（草稿）");
    list.append(option);
  }
  if (!(ed.plans || []).length) {
    const option = document.createElement("option");
    option.value = "";
    option.textContent = "还没有保存的版本方案";
    list.append(option);
  }
  $("plan-restore").disabled = !(ed.plans || []).length;
}
function candidateDecisions(ed) {
  return Object.entries(ed.decisions || {})
    .filter(([, d]) => d && d !== "pending")
    .map(([id, decision]) => ({ id, decision }));
}
function addManualCut() {
  const ed = state.editor;
  const start = +$("cut-start").value, end = +$("cut-end").value;
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start) {
    return errorText(Error("剪段起止无效：请填写 0 到原片时长之间的起止秒数。"));
  }
  if (end > sourceDuration(ed) + 0.05) {
    return errorText(Error("剪段终点不能超过原片时长 " + sourceDuration(ed).toFixed(2) + " 秒。"));
  }
  pushUndo(ed);
  ed.manualCuts = [...(ed.manualCuts || []), { start, end }];
  changed();
  renderPlanEditor(ed);
}
$("cut-add").onclick = addManualCut;
$("cut-undo").onclick = () => {
  const ed = state.editor;
  const last = (ed.undo || []).pop();
  if (!last) return notice("没有可撤销的剪段操作。");
  ed.manualCuts = last.cuts;
  ed.silenceIds = last.silences;
  if (Array.isArray(last.speedRanges)) ed.speedRanges = last.speedRanges;
  if (last.speed) ed.speed = last.speed;
  if (Array.isArray(last.transitions)) ed.transitions = last.transitions;
  select("edit-speed", String(ed.speed || 1));
  changed();
  renderPlanEditor(ed);
  renderSilences(ed);
};
$("cut-clear").onclick = () => {
  const ed = state.editor;
  if (!(ed.manualCuts || []).length) return;
  pushUndo(ed);
  ed.manualCuts = [];
  changed();
  renderPlanEditor(ed);
};
function applySelectionFromInputs() {
  const ed = state.editor;
  const start = +$("cut-start").value, end = +$("cut-end").value;
  if (Number.isFinite(start) && Number.isFinite(end) && end > start) {
    ed.selection = [start, end];
  }
  renderPlanEditor(ed);
}
$("cut-start").oninput = $("cut-end").oninput = applySelectionFromInputs;
function addSpeedRange() {
  const ed = state.editor;
  if (!ed) return;
  const start = +$("cut-start").value, end = +$("cut-end").value;
  const speed = +$("range-speed").value;
  if (!Number.isFinite(start) || !Number.isFinite(end) || start < 0 || end <= start) {
    return errorText(Error("变速选区起止无效：请先选区或填写原片起止秒数。"));
  }
  if (end > sourceDuration(ed) + 0.05) {
    return errorText(Error("变速选区终点不能超过原片时长 " + sourceDuration(ed).toFixed(2) + " 秒。"));
  }
  if (![0.5, 1, 1.5, 2].includes(speed)) {
    return errorText(Error("倍速仅支持 0.5、1、1.5、2 倍。"));
  }
  const conflict = (ed.speedRanges || []).some(
    (r) => !(end <= r.start + 1e-6 || start >= r.end - 1e-6),
  );
  if (conflict) return errorText(Error("变速选区与已有选区重叠，请先删除重叠的选区。"));
  pushUndo(ed);
  ed.speedRanges = [...(ed.speedRanges || []), { start, end, speed }]
    .sort((a, b) => a.start - b.start);
  changed();
  renderPlanEditor(ed);
}
$("speed-range-add").onclick = addSpeedRange;
$("edit-speed").onchange = () => {
  if (!state.editor) return;
  pushUndo(state.editor);
  state.editor.speed = +$("edit-speed").value;
  changed();
};
const syncTransition = () => {
  const ed = state.editor;
  const kind = $("edit-transition").value;
  const ms = +$("transition-ms").value;
  const changedPlan = (ed.transitions || []).some((r) => (r.kind || "hard") !== kind) ||
    (kind === "xfade" && (ed.transitions || []).some((r) => r.duration_ms !== ms));
  if (!changedPlan) return;
  pushUndo(ed);
  changed();
  renderPlanEditor(ed);
};
$("edit-transition").onchange = $("transition-ms").onchange = syncTransition;
$("plan-apply").onclick = async () => {
  const ed = state.editor;
  if (!ed || state.busy) return;
  if (!saveDraft() || await persistServerDraft(ed) === false) return;
  submit([{
    ...reuse(ed.job), ...editorOptions(), mode: "quick", local_review: false,
    auto_apply: false, base_task: ed.job.task_id,
    reburn_task: ed.job.task_id, rebuild_plan: true,
    edited_subtitles: ed.boxes.map((box, i) => ({...ed.cues[i], text: box.value})),
    candidates: ed.candidates || [], decisions: candidateDecisions(ed),
    allow_empty_subtitles: true,
  }]);
};
$("save-plan").onclick = async () => {
  const ed = state.editor;
  if (!ed) return;
  try {
    const plan = await post("/api/jobs/" + ed.job.task_id + "/plans", {
      label: $("plan-label").value.trim() || "方案 " + ((ed.plans || []).length + 1),
      decisions: candidateDecisions(ed),
      options: editorOptions(),
      snapshot: draftPayload(ed),
    });
    ed.plans = [...(ed.plans || []), plan];
    renderPlans(ed);
    notice("已保存版本方案 " + plan.version + "。");
  } catch (e) { errorText(e); }
};
$("plan-restore").onclick = async () => {
  const ed = state.editor;
  const version = $("plans").value;
  if (!ed || !version) return;
  if (ed.dirty && !confirm("恢复所选版本会覆盖当前编辑内容，继续吗？")) return;
  try {
    const data = await post("/api/jobs/" + ed.job.task_id + "/plans/" + version + "/restore", {base_version: ed.draftVersion ?? 0});
    if (ed !== state.editor) return;
    ed.decisions = Object.fromEntries((data.plan?.decisions || []).map((d) => [d.id, d.decision]));
    ed.draftVersion = data.draft?.version ?? ed.draftVersion;
    ed.serverDraft = data.draft || ed.serverDraft;
    restoreDraft(ed, data.draft || {});
    $("saved").textContent = "已恢复版本方案 " + version + " · 草稿版本 " + (ed.draftVersion ?? "?");
    renderPlans(ed);
    renderCandidates(ed);
    notice("已恢复版本方案 " + version + " 的文字、候选与剪辑设置。");
  } catch (e) { errorText(e); }
};
(() => {
  const track = document.querySelector(".timeline .track");
  if (!track) return;
  let down = null;
  const at = (event) => {
    const rect = track.getBoundingClientRect();
    const ratio = Math.min(1, Math.max(0, (event.clientX - rect.left) / rect.width));
    return ratio * sourceDuration(state.editor);
  };
  track.addEventListener("pointerdown", (event) => {
    if (state.page !== "editor" || !state.editor || event.target === $("scrub")) return;
    down = at(event);
    track.setPointerCapture?.(event.pointerId);
  });
  track.addEventListener("pointermove", (event) => {
    if (down == null || state.page !== "editor") return;
    const current = at(event);
    state.editor.selection = [Math.min(down, current), Math.max(down, current)];
    $("cut-start").value = state.editor.selection[0].toFixed(2);
    $("cut-end").value = state.editor.selection[1].toFixed(2);
    renderPlanEditor(state.editor);
  });
  track.addEventListener("pointerup", (event) => {
    if (down == null) return;
    down = null;
    track.releasePointerCapture?.(event.pointerId);
  });
})();
$("listen-source").onclick = () => {
  const ed = state.editor;
  if (!ed) return;
  if (ed.originalMode) {
    showSource(false);
    notice("已切回成片预览。");
    return;
  }
  pauseOtherAudio(player);
  const at = player.currentTime;
  ed.originalMode = true;
  ed.clean = true;
  $("sub").hidden = true;
  $("preview").innerHTML = "成片预览" + icon("refresh-cw", 15);
  player.onloadedmetadata = () => {
    if (ed !== state.editor) return;
    player.currentTime = Math.max(0, Math.min(at, sourceDuration(ed) - 0.05));
    player.play().catch(() => {});
  };
  player.src = ed.base + "/source_video";
};
function resetMusicButtons() {
  $("bgm-preview").textContent = "试听配乐";
  $("bgm-mix-preview").textContent = "试听成片混音";
}
function playMusicPreview(url, mode, button) {
  const ed = state.editor;
  if (!ed) return;
  const audio = $("music-preview");
  if (!audio.paused && audio.dataset.mode === mode) {
    audio.pause();
    return;
  }
  pauseOtherAudio(audio);
  audio.dataset.mode = mode;
  audio.onended = audio.onpause = resetMusicButtons;
  if (audio.getAttribute("src") !== url) {
    audio.onloadedmetadata = () => audio.play().catch(() => notice("音频暂时无法播放"));
    audio.src = url;
    button.textContent = "正在准备试听…";
  } else {
    audio.currentTime = 0;
    audio.play().catch(() => notice("音频暂时无法播放"));
    button.textContent = "停止试听";
  }
  audio.onplaying = () => (button.textContent = "停止试听");
}
$("bgm-preview").onclick = () => {
  playMusicPreview(
    "/api/music/" + ($("edit-music-track").value || "calm"),
    "track",
    $("bgm-preview"),
  );
};
$("bgm-mix-preview").onclick = () => {
  const ed = state.editor;
  if (!ed) return;
  const params = new URLSearchParams({
    track: $("edit-music-track").value || "calm",
    volume: (Number($("edit-music-volume").value ?? 100) / 100).toFixed(2),
    voice: on("denoise") ? "denoise" : on("normalize") ? "normalize" : "original",
    start: Math.max(0, player.currentTime || 0).toFixed(2),
    seconds: "10",
  });
  playMusicPreview(
    "/api/jobs/" + ed.job.task_id + "/music-preview?" + params.toString(),
    "mix",
    $("bgm-mix-preview"),
  );
};
player.addEventListener("play", () => {
  pauseOtherAudio(player);
});
function changed(visual, seekTime) {
  if (state.editor) state.editor.editRevision = (state.editor.editRevision || 0) + 1;
  const ed = state.editor;
  ed.unsaved = ed.dirty = true;
  $("saved").textContent = "修改待生成";
  if (visual && !ed.clean && !ed.noClean) showSource(true, seekTime);
  paint();
  saveDraft();
}
function drawType(node, t, font, px, unit, scale = 100) {
  const han = font.startsWith("Source Han");
  const ratio = han ? 1.448 : state.fontRatios[font] || 1;
  const stroke = t.outline_ratio * px;
  const padding = t.box_opacity ? Math.ceil(px * .2) : 0;
  const length = node.id === "sub" ? "cqw" : "px";
  Object.assign(node.style, {
    fontFamily: han ? "Source Han Sans SC" : font,
    fontWeight: t.font_weight,
    fontSize: px / ratio * unit + length,
    lineHeight: px * unit + length,
    color: t.text_color,
    backgroundColor: t.box_color + Math.round(255 * t.box_opacity).toString(16).padStart(2, "0"),
    padding: padding * unit + length,
    webkitTextStroke: stroke ? 2 * stroke * unit + length + " " + t.outline_color + "C9" : "0 transparent",
    textShadow: t.box_opacity || !t.shadow_opacity ? "none" :
      "0 " + px * .05 * unit + length + " " + px * .1 * unit + length + " " +
      t.shadow_color + Math.round(t.shadow_opacity * 255).toString(16).padStart(2, "0"),
  });
  if (node.id === "sub") node.style.transform = "translateX(-50%) scaleX(" + scale / 100 + ")";
}
function sample(node, t, font) {
  node.innerHTML = "实践队走访了 <em>12</em> 个社区";
  if (t.layout) {
    node.dataset.layout = t.layout;
    node.dataset.title = t.layout === "steps" ? "01  社区走访" : t.layout === "interview" ? "说话人" : "";
  } else delete node.dataset.layout;
  node.querySelector("em").style.color = t.accent_color;
  drawType(node, t, font, node.classList.contains("preset") ? 13 : 17, 1);
}
function drawLayout(ed, t, px, margin, pad, bottom, usable, scale) {
  const sub = $("sub"), tag = $("layout-tag"), mode = t.layout;
  const index = ed.cues[ed.index]?.index;
  const row = { ...ed.autoRows?.[index], ...choices.layout_rows?.[index] };
  $("layout-fields").hidden = !mode;
  $("person-fields").hidden = mode !== "interview";
  $("step-fields").hidden = mode !== "steps";
  Object.assign(sub.style, { left: "50%", right: "auto", textAlign: "center" });
  tag.hidden = true;
  if (!mode) return;
  $("layout-hint").textContent = t.label + (index ? " · 第 " + index + " 条" : " · 请选择字幕");
  $("layout-note").textContent = {
    steps: "操作区在下方时选「字幕靠上」，靠下时可调距底边。",
    interview: "只修改当前条。未知身份显示「说话人」，过长的姓名会缩略。",
    quote: "合为一行展示，过长时请先拆分字幕。",
  }[mode];
  for (const [id, value] of Object.entries({
    "person-name": row.speaker || "", "person-side": row.side || "left",
    "step-number": row.number || "", "step-title": row.title || "", "step-zone": row.zone || "lower",
  })) {
    $(id).disabled = !index;
    if ($(id).value !== value) $(id).value = value;
  }
  if (!index || !sub.textContent) return;
  const unit = n => 100 * n / ed.width + "cqw";
  const side = mode === "quote" ? "center" : mode === "steps" ? "left" : row.side || "left";
  const h = Math.ceil(px * (mode === "quote" ? .14 : .86));
  if (mode === "quote") {
    sub.textContent = sub.textContent.replace(/\n/g, " ");
    const advance = Array.from(sub.textContent).reduce((n, c) =>
      n + (/\s/.test(c) ? .43 : /[MWmw@%]/.test(c) ? 1.02 : c.charCodeAt(0) < 128 ? .74 : .9), 0);
    let width = Math.ceil(advance * px * scale / 100);
    if (sub.style.fontFamily.indexOf("Source Han") < 0) width = Math.ceil(width * 1.14);
    scale = Math.min(scale, Math.floor(scale * usable / Math.max(width, 1)));
    if (scale < 30) $("layout-note").textContent = "此句过长，请拆分后导出。";
  } else {
    sub.style.left = "auto";
    sub.style[side] = unit(margin + (t.box_opacity ? 0 : pad));
    sub.style.textAlign = side;
  }
  const origin = side === "center" ? "50%" : side;
  sub.style.transformOrigin = origin;
  sub.style.transform = (side === "center" ? "translateX(-50%) " : "") + "scaleX(" + scale / 100 + ")";
  tag.hidden = false;
  const lines = sub.textContent.split("\n").length;
  const gap = lines * px + 2 * pad;
  if (mode === "steps" && row.zone === "upper") {
    bottom = ed.height - Math.ceil(ed.height * .08) - h - pad - gap - (t.box_opacity ? pad : 0);
    sub.style.bottom = unit(bottom);
  }
  const saved = ed.job.options;
  if (!ed.retimed && ed.layoutShifts?.[index] && saved?.preset === mode &&
      (saved.subtitle_scale || 100) === +$("size").value &&
      (saved.subtitle_bottom || 15) === +$("pos").value &&
      saved.subtitle_style?.layout_rows?.[index]?.zone === row.zone) {
    bottom += ed.layoutShifts[index];
    sub.style.bottom = unit(bottom);
  }
  const tagBottom = bottom + (t.box_opacity ? pad : 0) + gap;
  Object.assign(tag.style, {
    left: side === "center" ? "50%" : side === "left" ? unit(margin + pad) : "auto",
    right: side === "right" ? unit(margin + pad) : "auto",
    transform: side === "center" ? "translateX(-50%)" : "none",
    bottom: unit(tagBottom), height: unit(h), lineHeight: unit(h),
    width: mode === "quote" ? unit(Math.round(px * 1.8)) : "auto",
    background: mode === "quote" ? t.accent_color : "none",
    color: t.accent_color, fontFamily: sub.style.fontFamily, fontWeight: t.font_weight,
    fontSize: unit(h * parseFloat(sub.style.fontSize) / parseFloat(sub.style.lineHeight)),
    webkitTextStroke: unit(.09 * px) + " " + t.outline_color + "CC",
  });
  const title = mode === "steps" ? row.title || "操作步骤" : row.speaker || "说话人";
  const limit = Math.min(12, Math.max(4, Math.floor(usable / px) - 5));
  const chars = Array.from(title);
  const label = chars.length > limit ? chars.slice(0, limit - 1).join("") + "…" : title;
  tag.textContent = mode === "interview" ? label : "";
  if (mode === "steps") {
    const span = document.createElement("span");
    span.style.color = t.text_color;
    span.style.fontSize = ".84em";
    span.textContent = label;
    tag.replaceChildren(String(row.number || index).padStart(2, "0") + "  ", span);
  }
}
function paint() {
  const ed = state.editor, style = readSubtitlePanel(), sub = $("sub");
  $("sz").textContent = style.subtitle_scale + "%";
  $("ps").textContent = style.subtitle_bottom + "%";
  sub.textContent = ed.boxes[ed.index]?.value || "";
  if (!currentTemplate()) return;
  const template = resolvedTemplate();
  const profile = template[ed.width >= ed.height ? "landscape" : "portrait"];
  const han = ["Source Han Sans SC Medium", "Source Han Sans SC"];
  const requested = style.font || template.font_windows;
  const preferred = han[Number(template.font_weight === 700)];
  const alias = state.fontAliases || {};
  const imported = fontEntry(style.font);
  const wanted = imported ? ensureFontFaces(imported) : han.includes(requested) ? preferred : alias[requested] || requested;
  const available = state.styleFonts || [];
  const font = imported || available.includes(wanted) ? wanted :
    available.includes(preferred) ? preferred : available[0];
  if (han.includes(font)) template.font_weight = font === han[1] ? 700 : 500;
  $("font-note").dataset.warning = String(font !== wanted);
  $("font-note").textContent = !font ? "没有可用字体，请恢复内置字体" :
    (font !== wanted ? "缺少 " + wanted + "，已替换为 " : "使用 ") + font + " · " + template.font_weight;
  if (!font) return;
  const sampleNode = $("type-sample");
  const signature = JSON.stringify(style);
  if (sampleNode.dataset.signature !== signature) {
    sample(sampleNode, template, font);
    sampleNode.dataset.signature = signature;
  }
  // Match Python round() for exact half pixels.
  const raw = Math.min(ed.width, ed.height) * (profile.font_short_edge_ratio * (style.subtitle_scale / 100));
  const px = raw % 2 === .5 ? Math.floor(raw) : Math.round(raw);
  const pad = Math.ceil(px * .2), outline = px * template.outline_ratio;
  const margin = Math.ceil(ed.width * (profile.side_margin_ratio ?? template.side_margin_ratio));
  const usable = ed.width - 2 * (margin + pad + Math.ceil(outline));
  let scale = template.scale_x;
  scale = Math.min(scale, Math.floor(100 * usable / (px * profile.max_chars * (han.includes(font) ? .9 : 1.02))));
  const englishLines = sub.textContent.split("\n");
  if (englishLines.every(line => /[A-Za-z]/.test(line) && !/[\u3400-\u9fff]/.test(line))) {
    const units = Math.max(...englishLines.map(line => Array.from(line).reduce((sum, char) =>
      sum + (/\s/.test(char) ? .43 : "MWmw@%".includes(char) ? 1.02 : char.codePointAt(0) < 128 ? .74 : 1.1), 0)));
    scale = Math.min(scale, Math.floor(100 * usable / Math.max(1, px * units)));
  }
  drawType(sub, template, font, px, 100 / ed.width, scale);
  const bottom = Math.ceil(ed.height * style.subtitle_bottom / 100) +
    (template.box_opacity ? 0 : pad) + Math.ceil(outline + (template.box_opacity ? 0 : px * .1));
  sub.style.transformOrigin = "center";
  sub.style.bottom = 100 * bottom / ed.height + "%";
  drawLayout(ed, template, px, margin, pad, bottom, usable, scale);
  sub.style.maxWidth = "none";
  sub.style.visibility = sub.textContent ? "visible" : "hidden";
  const word = ed.highlights?.[ed.cues[ed.index]?.index];
  const ix = word ? sub.textContent.indexOf(word) : -1;
  if (ix >= 0 && !ed.retimed) {
    const text = sub.textContent,
      mark = document.createElement("em");
    mark.textContent = word;
    mark.style.color = template.accent_color;
    sub.replaceChildren(text.slice(0, ix), mark, text.slice(ix + word.length));
  }
}
$("pos").oninput = $("size").oninput = () => changed(true);
$("looks").onclick = (e) => {
  const b = e.target.closest("button");
  if (b) {
    select("looks", b.value);
    syncSubtitlePanel();
    changed(true);
    const label = b.querySelector("small")?.textContent || b.value;
    notice("已切换字幕模板：" + label);
  }
};
function fitPlayer() {
  const ed = state.editor;
  if (state.page !== "editor" || !ed) return;
  const screen = document.querySelector(".screen"),
    film = document.querySelector(".film");
  const w = Math.min(
    screen.clientWidth - 24,
    ((screen.clientHeight - 24) * ed.width) / ed.height,
  );
  film.style.width = w + "px";
  film.style.height = (w * ed.height) / ed.width + "px";
}
new ResizeObserver(fitPlayer).observe(document.querySelector(".screen"));
new ResizeObserver(() => {
  if (state.page === "editor") state.editor.boxes.forEach(fitBox);
}).observe($("lines"));
function showSource(clean, t = player.currentTime) {
  const ed = state.editor;
  const playing = !player.paused;
  ed.originalMode = false;
  ed.clean = clean;
  $("sub").hidden = !clean;
  $("preview").innerHTML =
    (clean ? "编辑预览 · 近似效果" : "成片预览") + icon("refresh-cw", 15);
  $("preview").disabled = ed.noClean || !ed.job.result.clean_source;
  fitPlayer();
  player.onloadedmetadata = () => {
    if (ed !== state.editor) return;
    seek(t);
    if (playing) player.play().catch(() => {});
  };
  player.onerror = () => {
    if (state.page !== "editor" || state.editor !== ed) return;
    if (clean) {
      ed.noClean = true;
      showSource(false, t);
      notice("浏览器无法播放无字幕素材，已切回成片。修改可重新烧录。");
    } else notice("浏览器无法播放成片，请下载后查看。");
  };
  player.src = ed.base + (clean ? "/clean_source" : "/video");
}
$("preview").onclick = () => showSource(!state.editor.clean);
$("compare").onclick = () => {
  const ed = state.editor;
  if (!ed) return;
  const t = Math.max(0, player.currentTime || 0);
  const dialog = $("compare-dialog");
  const source = $("compare-source"), finalVideo = $("compare-final");
  pauseOtherAudio(source);
  player.pause();
  $("compare-note").textContent =
    "原片与最近一次候选方案成片已定位到当前时间 " + fmt(t) +
    "；原片无字幕，候选方案成片含当前导出效果。";
  source.src = ed.base + "/source_video";
  finalVideo.src = ed.base + "/video";
  source.onloadedmetadata = () => {
    source.currentTime = Math.min(t, Number.isFinite(source.duration) ? source.duration : t);
  };
  finalVideo.onloadedmetadata = () => {
    finalVideo.currentTime = Math.min(t, Number.isFinite(finalVideo.duration) ? finalVideo.duration : t);
  };
  dialog.showModal();
};
$("compare-dialog").addEventListener("close", () => {
  $("compare-source").pause();
  $("compare-final").pause();
});
function sync(t, follow = true) {
  const ed = state.editor;
  $("now").textContent = fmtTenth(t);
  $("cursor").style.left = (100 * t) / ed.duration + "%";
  $("scrub").value = t;
  const i = ed.cues.findIndex((c) => t >= c.start && t < c.end);
  if (i === ed.index) return;
  ed.boxes[ed.index]?.parentElement.classList.remove("on");
  ed.index = i;
  setCueTimeFields();
  const row = ed.boxes[i]?.parentElement;
  if (row) {
    row.classList.add("on");
    if (follow && !$("lines").contains(document.activeElement))
      $("lines").scrollTop = row.offsetTop - $("lines").clientHeight * 0.4;
  }
  paint();
}
function seek(t, follow = true) {
  pauseOtherAudio(player);
  player.currentTime = t;
  sync(t, follow);
}
player.ontimeupdate = () => {
  if (state.page === "editor") sync(player.currentTime);
};
$("scrub").oninput = () => seek(+$("scrub").value);
$("prev").onclick = () =>
  seek(
    (state.editor.cues.findLast((c) => c.start < player.currentTime - 0.15)
      ?.start || 0) + 0.01,
  );
$("next").onclick = () =>
  seek(
    (state.editor.cues.find((c) => c.start > player.currentTime + 0.05)
      ?.start || 0) + 0.01,
  );
$("play").onclick = player.onclick = () =>
  player.paused
    ? player.play().catch(() => notice("视频正在加载，请稍后重试"))
    : player.pause();
player.onplay = () => ($("play").innerHTML = icon("pause"));
player.onpause = () => ($("play").innerHTML = icon("play"));
$("mute").onclick = () => {
  player.muted = !player.muted;
  $("mute").innerHTML = icon(player.muted ? "volume-x" : "volume-2");
};
$("large").onclick = () =>
  document.fullscreenElement
    ? document.exitFullscreen()
    : document
        .querySelector(".screen")
        .requestFullscreen()
        .catch(() => notice("当前浏览器不支持全屏"));
$("speed").onclick = () => {
  player.defaultPlaybackRate = player.playbackRate =
    player.playbackRate >= 2 ? 1 : player.playbackRate + 0.25;
  $("speed").textContent = player.playbackRate + " ×";
};
$("search").onclick = () => {
  const q = $("query");
  q.hidden = !q.hidden;
  if (q.hidden) {
    q.value = "";
    q.oninput();
  } else q.focus();
};
$("query").oninput = () => {
  for (const b of state.editor.boxes) {
    b.parentNode.hidden = !b.value.includes($("query").value);
    if (!b.parentNode.hidden) fitBox(b);
  }
};
document.addEventListener("keydown", (e) => {
  if (
    state.page === "editor" &&
    e.code === "Space" &&
    !document.querySelector("dialog[open]") &&
    !e.target.matches("button,input,textarea,a,select")
  ) {
    e.preventDefault();
    $("play").click();
  }
});
let reel;
function stopReel() {
  if (!reel) return;
  reel.onseeked = reel.onloadedmetadata = null;
  reel.removeAttribute("src");
  reel.load();
  reel = null;
}
function drawReel(src, duration) {
  stopReel();
  const canvas = document.querySelector(".strip"),
    ctx = canvas.getContext("2d");
  ctx.clearRect(0, 0, canvas.width, canvas.height);
  const v = (reel = document.createElement("video"));
  v.muted = true;
  v.preload = "metadata";
  let index = 0;
  const count = 24;
  v.onloadedmetadata = () => (v.currentTime = duration / (2 * count));
  v.onseeked = () => {
    const side = Math.min(v.videoWidth, v.videoHeight);
    ctx.drawImage(
      v,
      (v.videoWidth - side) / 2,
      (v.videoHeight - side) * 0.32,
      side,
      side,
      56 * index,
      0,
      56,
      60,
    );
    if (++index === count) stopReel();
    else v.currentTime = (duration * (index + 0.5)) / count;
  };
  v.src = src;
}
$("reburn").onclick = async () => {
  const ed = state.editor;
  const edited = ed.boxes.map((box, i) => ({
    ...ed.cues[i],
    text: box.value.replace(/\r\n?/g, "\n"),
  }));
  const cuts = mergedClipCuts(ed);
  if (ed.job.options.rebuild_plan) {
    const plan = ed.job.result.plan?.segments || [];
    const sourceAt = time => {
      const part = plan.find(p => time >= p.out_start - .001 && time <= p.out_end + .001);
      return part ? part.start + (time - part.out_start) * part.speed : time;
    };
    ed.manualCuts = [...(ed.manualCuts || []), ...cuts.map(c => ({start: sourceAt(c.start), end: sourceAt(c.end)}))];
    $("clip-editor").close(); $("export").close();
    return $("plan-apply").click();
  }
  if (cuts.length && ed.duration - cuts.reduce((sum, c) => sum + c.end - c.start, 0) < .2)
    return notice("请至少保留 0.2 秒视频。");
  if (!saveDraft()) return;
  if (await persistServerDraft(ed) === false) return;
  $("clip-editor").close();
  $("export").close();
  submit([
    {
      ...reuse(ed.job),
      ...editorOptions(),
      reburn_task: ed.job.task_id,
      edited_subtitles: edited,
      allow_empty_subtitles: true,
      manual_cuts: cuts,
      base_task: ed.job.task_id,
      ...(cuts.length ? {chapters: ""} : {}),
    },
  ]);
};
$("apply").onclick = () => {
  const ed = state.editor;
  if (ed.dirty)
    return errorText(
      Error("请先保存草稿并还原成片。精简会基于原始转写重新分行。"),
    );
  const boxes = all("#suggestions input:checked");
  const selected = boxes.filter(x => x.dataset.silence !== "true").map(x => Number(x.value));
  const silence = boxes.filter(x => x.dataset.silence === "true").map(x => x.value);
  if (!selected.length && !silence.length) return;
  $("suggest").close();
  submit([
    {
      ...reuse(ed.job),
      mode: ed.job.options.mode,
      auto_apply: false,
      local_review: false,
      ...(silence.length ? {trim_silence: true, silence_ids: silence} : {}),
      review_task: selected.length ? ed.job.task_id : undefined,
      selected_ids: selected,
    },
  ]);
};
$("draft").onclick = async () => {
  const ed = state.editor;
  $("draft").disabled = true;
  $("draft-note").textContent = "正在保存视频和独立字幕轨…";
  try {
    const data = await post("/api/jobs/" + ed.job.task_id + "/draft", {});
    if (ed === state.editor)
      $("draft-note").textContent = "草稿目录　" + data.folder;
  } catch (e) {
    $("draft-note").textContent = e.message;
  } finally {
    $("draft").disabled = false;
  }
};
$("correct").onclick = async () => {
  const ed = state.editor,
    box = $("diff");
  $("correct").disabled = true;
  box.textContent = "正在核对字幕…";
  try {
    const { suggestions } = await post(
      "/api/jobs/" + ed.job.task_id + "/correct",
      {},
    );
    if (ed !== state.editor) return;
    box.textContent = suggestions.length
      ? "请逐条确认，重新生成后生效。"
      : "没有符合条件的同音字建议。";
    for (const item of suggestions) {
      const row = document.createElement("div"),
        b = document.createElement("button");
      b.textContent = "采用";
      b.className = "soft";
      row.textContent =
        "#" + item.index + "　" + item.before + " → " + item.after;
      b.onclick = () => {
        const target = ed.boxes[item.index - 1];
        if (target?.value !== item.before) b.textContent = "原文已改，跳过";
        else {
          target.value = item.after;
          fitBox(target);
          changed(true);
          b.textContent = "已采用";
        }
        b.disabled = true;
      };
      row.append(b);
      box.append(row);
    }
  } catch (e) {
    box.textContent = e.message;
  } finally {
    $("correct").disabled = false;
  }
};
async function boot() {
  refresh();
  try {
    const [f, styles, health] = await Promise.all([
      api("/api/features"),
      api("/api/presets?studio=1"),
      api("/api/health"),
    ]);
    state.features = f;
    state.presets = styles.presets;
    initSubtitlePanel(styles);
    if (f.installer) {
      $("update-status").hidden = false;
      $("update-status").textContent =
        "已下载新版，请退出工具后运行 " + f.installer;
    }
    $("sense").disabled = !f.sensevoice;
    $("punctuation").disabled = !f.punctuation;
    $("speakers").disabled = !f.speakers;
    if (f.lite) {
      $("asr").value = "sensevoice";
      $("asr").options[0].disabled = true;
    }
    const looks = document.querySelector("#looks .choose");
    for (const p of styles.presets) {
      $("preset").add(new Option(p.label || p.name, p.id));
      const b = document.createElement("button");
      b.value = p.id;
      b.title = p.label;
      b.innerHTML =
        '<span class="preset"></span><small>' +
        esc(p.label || p.name) +
        "</small>";
      sample(b.firstChild, p.template, p.template.font_windows);
      looks.append(b);
    }
    state.ready = health.ready;
    $("environment").textContent = health.ready ? "" : health.issues.join(" ");
  } catch (e) {
    $("environment").textContent = "本机服务不可用，请重新启动。" + e.message;
  }
  await loadFonts();
  updateControls();
}
async function enterRefinement() {
  const origin = state.page;
  try {
    const { jobs } = await api("/api/jobs");
    if (origin !== state.page) return;
    state.jobs = jobs;
    const recent = jobs.find((job) => job.status === "completed");
    if (recent) await openJob(recent.task_id);
    else {
      go("empty-editor");
      notice("暂无已完成成片，请先在工作台生成一条视频");
    }
  } catch (error) {
    errorText(error);
  }
}
$("suggest").addEventListener("close", () => $("review-audio").pause());
$("edit-font").onchange = () => {
  changed(true);
  notice($("font-note").textContent);
};
$("edit-music-track").onchange = $("edit-music-volume").oninput = () => {
  $("music-preview").pause();
  resetMusicButtons();
  changed(false);
};
function applyCueTimes(ed, i, c, next) {
  const oldStart = c.start,
    oldEnd = c.end,
    startText = $("cue-start").value.trim(),
    endText = $("cue-end").value.trim(),
    startChanged = startText !== oldStart.toFixed(2),
    endChanged = endText !== oldEnd.toFixed(2);
  if (!startChanged && !endChanged) {
    notice("没有修改起止时间。");
    return false;
  }
  const newStart = startChanged ? CueTime.parseInput(startText) : oldStart,
    newEnd = endChanged ? CueTime.parseInput(endText) : oldEnd;
  if (!Number.isFinite(newStart) || !Number.isFinite(newEnd)) {
    notice("请输入有效时间（秒数或 00:00.0）。");
    return false;
  }
  const checked = CueTime.validateChange({
    oldStart,
    oldEnd,
    newStart,
    newEnd,
    duration: ed.duration,
    prevEnd: ed.cues[i - 1]?.end ?? 0,
    nextStart: next?.start ?? ed.duration,
  });
  if (!checked.ok) {
    notice(checked.error);
    return false;
  }
  c.start = checked.start;
  c.end = checked.end;
  return true;
}
for (const id of ["cue-start", "cue-end"]) {
  $(id).onfocus = () => player.pause();
  $(id).onkeydown = (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      $("cue-apply").click();
    }
  };
}
$("timing").addEventListener("toggle", () => {
  if (!$("timing").open) return;
  player.pause();
  setCueTimeFields();
});
$("timing").onclick = (e) => {
  const action = e.target.closest("[data-edit]")?.dataset.edit;
  if (!action) return;
  const ed = state.editor,
    i = ed.index,
    c = ed.cues[i];
  if (!c) return notice("请先点击一条字幕的时间码。");
  const rawText = action === "split" ? ed.boxes[i].value : "",
    rawCaret =
      action === "split"
        ? ed.caret?.index === i
          ? ed.caret.position
          : ed.boxes[i].selectionStart
        : null;
  ed.cues.forEach((cue, n) => (cue.text = ed.boxes[n].value.trim()));
  const prev = ed.cues[i - 1],
    next = ed.cues[i + 1],
    round = (t) => Math.round(t * 1000) / 1000;
  if (action === "apply-time") {
    if (!applyCueTimes(ed, i, c, next)) return;
  } else if (action === "split") {
    const parts = CueTime.splitAtCursor(rawText, rawCaret),
      span = c.end - c.start;
    if (!parts)
      return notice("请先在当前字幕文字中放置光标，且光标两侧都要有文字。");
    if (span < 0.4) return notice("至少需要 0.4 秒才能拆分。");
    const mid = round(
      Math.min(
        c.end - 0.2,
        Math.max(c.start + 0.2, c.start + span * parts.ratio),
      ),
    );
    ed.cues.splice(i + 1, 0, {
      ...c,
      text: parts.after,
      start: mid,
    });
    c.text = parts.before;
    c.end = mid;
  } else if (action === "merge") {
    if (!next) return notice("已是最后一句。");
    c.text = (c.text + next.text).replace(/\n/g, "");
    c.end = next.end;
    ed.cues.splice(i + 1, 1);
  } else if (action === "snap-start") {
    const target = prev ? prev.end : 0;
    if (target > c.end - 0.2 + 0.0001)
      return notice(
        prev ? "上句终点太靠近本句终点，无法贴合。" : "本句时长不足 0.2 秒，无法贴合视频开头。",
      );
    if (Math.abs(target - c.start) < 0.0001) return notice("起点已经贴齐。");
    c.start = round(target);
  } else if (action === "snap-end") {
    const target = next ? next.start : ed.duration;
    if (target < c.start + 0.2 - 0.0001)
      return notice(
        next ? "下句起点太靠近本句起点，无法贴合。" : "本句时长不足 0.2 秒，无法贴合视频结尾。",
      );
    if (Math.abs(target - c.end) < 0.0001) return notice("终点已经贴齐。");
    c.end = round(target);
  } else {
    const field = action.slice(0, -1),
      t = round(c[field] + (action.endsWith("+") ? 0.1 : -0.1));
    const min = field === "start" ? ed.cues[i - 1]?.end || 0 : c.start + 0.2;
    const max = field === "start" ? c.end - 0.2 : (next?.start ?? ed.duration);
    if (t < min - 0.0001 || t > max + 0.0001)
      return notice("已到相邻字幕或最短时长边界。");
    c[field] = t;
  }
  if (action === "split" || action === "merge") {
    const rows = ed.cues.map((_, n) => {
      const old = n <= i ? n : action === "split" ? n - 1 : n + 1;
      return [n + 1, { ...ed.autoRows?.[old + 1], ...choices.layout_rows?.[old + 1] }];
    });
    choices.layout_rows = Object.fromEntries(rows);
    ed.autoRows = {};
  }
  ed.retimed = true;
  ed.cues.forEach((cue, n) => (cue.index = n + 1));
  ed.index = -1;
  renderCueRows(ed);
  changed(true, c.start + 0.01);
  seek(c.start + 0.01);
  $("query").oninput();
  if (action === "split")
    notice("已将第 " + (i + 1) + " 句按光标位置拆分为两条字幕");
  else if (action === "merge") notice("已将第 " + (i + 1) + " 句与下一句合并");
  else if (action === "snap-start")
    notice(
      prev
        ? "已将第 " + (i + 1) + " 句起点贴齐上句终点"
        : "已将第 " + (i + 1) + " 句起点对齐视频开头",
    );
  else if (action === "snap-end")
    notice(
      next
        ? "已将第 " + (i + 1) + " 句终点贴齐下句起点"
        : "已将第 " + (i + 1) + " 句终点对齐视频结尾",
    );
  else
    notice(
      "第 " +
        (i + 1) +
        " 句时间已调整为 " +
        c.start.toFixed(2) +
        "s – " +
        c.end.toFixed(2) +
        "s",
    );
};
$("cleanup").onclick = async () => {
  if (state.busy || state.files.length || state.reference)
    return notice("请先处理或移除工作台上待提交的视频或参考文稿。");
  if (!confirm("清理无任务引用的导入文件和遗留结果？已记录的任务会保留。"))
    return;
  try {
    const r = await post("/api/storage/cleanup", {});
    const total = (r.removed_imports || 0) + (r.removed_orphans || 0);
    notice(
      total
        ? `已清理 ${r.removed_imports || 0} 个导入文件、${r.removed_orphans || 0} 个遗留结果，释放 ${Number(r.freed_mb || 0).toFixed(1)} MB`
        : "当前没有可清理的冗余缓存文件",
    );
    await refresh();
  } catch (e) {
    errorText(e);
  }
};
boot().then(() => {
  if (location.hash === "#refine") enterRefinement();
});
window.addEventListener("hashchange", () => {
  if (location.hash === "#refine" && state.page !== "editor") enterRefinement();
});
$("plan-open").onclick = () => {
  $("edit-plan").open = true;
  $("edit-plan").scrollIntoView({block: "nearest", behavior: "smooth"});
};
$("candidate-refresh").onclick = async () => {
  const ed = state.editor;
  try {
    const data = await api("/api/jobs/" + ed.job.task_id + "/candidates");
    if (state.editor !== ed) return;
    const old = new Map((ed.candidates || []).map(c => [c.id, c]));
    ed.candidates = data.candidates.map(c => old.get(c.id) || c);
    ed.candidateImpact = data.impact || [];
    renderCandidates(ed);
    notice(ed.candidates.length ? "已读取 " + ed.candidates.length + " 条候选，默认不应用。" : "未发现有完整原话依据的候选，可继续手动剪辑。");
  } catch (error) { errorText(error); }
};
