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
const pressed = (el, yes) => el.setAttribute("aria-pressed", yes);
const checked = (id, yes) => $(id).setAttribute("aria-checked", !!yes);
const on = (id) => $(id).getAttribute("aria-checked") === "true";
const pickValue = (id) =>
  document.querySelector("#" + id + " [aria-pressed=true]")?.value;
const select = (id, value) =>
  all("#" + id + " button").forEach((b) => pressed(b, b.value === value));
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
  try {
    const [review, edits, terms] = await Promise.all([
      api(ed.base + "/text_review").catch(() => ({ grammar: [] })),
      ed.fillers ? Promise.resolve(null) : api(ed.base + "/display_edits").catch(() => null),
      api(ed.base + "/term_suggestions").catch(() => ({suggestions: []})),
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
    renderGrammarItems();
    renderFillerItems();
    ed.termItems = terms.suggestions || [];
    ed.termStatus = ed.termStatus || {};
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
      $("fallback").onclick = () => submit([reuse(job)]);
      openModal("detail");
      return;
    }
    const base = "/files/" + id;
    const [cues, checks] = await Promise.all([
      api(base + "/subtitles").catch(() => []),
      api(base + "/checks").catch(() => null),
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
    };
    state.editor = editor;
    await loadFillerAudit(editor);
    if (n !== editorIndex || state.editor !== editor) return;
    setupEditor(checks);
  } catch (e) {
    errorText(e);
  }
}
$("back").onclick = () => {
  if (
    state.editor.dirty &&
    !saveDraft() &&
    !confirm("草稿未能保存，仍要离开吗？")
  )
    return;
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
  $("duration").textContent = fmt(ed.duration);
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
  let draft = null;
  try {
    draft = JSON.parse(localStorage.getItem("studio-" + job.task_id));
  } catch {}
  if (draft?.cues?.length && draft.cues.length === draft.text?.length) {
    ed.cues = draft.cues;
    ed.retimed = true;
    renderCueRows(ed);
  }
  if (draft?.text?.length === ed.cues.length) {
    setEditorOptions(draft);
    if (Array.isArray(draft.fillerHidden)) {
      ed.fillerHidden = new Set(draft.fillerHidden);
    }
    ed.boxes.forEach((b, i) => {
      b.value = draft.text[i];
      fitBox(b);
    });
    changed(true);
    $("saved").textContent = "已恢复草稿";
    notice("已恢复本机草稿，可用右上角重置按钮还原。");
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
    box.onfocus = () => {
      player.pause();
      if (ed.index !== i) seek(c.start + 0.01, false);
    };
    box.oninput = () => {
      fitBox(box);
      changed(true);
    };
    ed.boxes.push(box);
    row.append(jump, box);
    $("lines").append(row);
  }
  ed.boxes.forEach(fitBox);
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
  $("edit-music-track").value = o.music_track === "deep" ? "restrained" : o.music_track || "bright";
  $("edit-music-volume").value = (o.music_volume ?? 1) * 100;
  paint();
}
function editorOptions() {
  const ed = state.editor;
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
    ...(on("bgm") ? {music_track: $("edit-music-track").value, music_volume: +$("edit-music-volume").value / 100} : {music_track: null, music_volume: null}),
  };
}
function saveDraft() {
  const ed = state.editor;
  try {
    localStorage.setItem(
      "studio-" + ed.job.task_id,
      JSON.stringify({
        ...editorOptions(),
        fillerHidden: Array.isArray(ed.fillers) ? [...ed.fillerHidden] : undefined,
        text: ed.boxes.map((b) => b.value),
        cues: ed.retimed ? ed.cues : undefined,
        clipCuts: ed.clipCuts || [],
        clipSelected: [...(ed.clipSelected || [])],
        clipSuggestions: ed.clipSuggestions || [],
      }),
    );
    $("saved").textContent = "已存本机草稿";
    ed.unsaved = false;
    return true;
  } catch {
    notice("浏览器没有可用草稿空间。请重新生成以保留修改。");
    return false;
  }
}
$("save").onclick = () => {
  if (saveDraft()) notice("草稿已保存到当前浏览器");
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
    !confirm("恢复此成片的字幕和设置，并移除当前浏览器中该成片的草稿？")
  )
    return;
  try {
    localStorage.removeItem("studio-" + ed.job.task_id);
  } catch {}
  ed.cues = structuredClone(ed.originalCues);
  ed.retimed = false;
  ed.index = -1;
  renderCueRows(ed);
  ed.boxes.forEach((b, i) => {
    b.value = ed.cues[i].text;
    fitBox(b);
  });
  ed.dirty = ed.unsaved = false;
  ed.clipCuts = [];
  ed.clipSelected = new Set();
  ed.clipUndo = [];
  renderClipReview();
  setEditorOptions(ed.job.options);
  $("saved").textContent = "已生成";
  showSource(false);
  $("query").value = "";
  $("query").oninput();
};
function changed(visual) {
  const ed = state.editor;
  ed.unsaved = ed.dirty = true;
  $("saved").textContent = "修改待生成";
  if (visual && !ed.clean && !ed.noClean) showSource(true);
  paint();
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
  if (!han.includes(font) || style.subtitle_scale > 100)
    scale = Math.min(scale, Math.floor(100 * usable / (px * profile.max_chars * (han.includes(font) ? .9 : 1.02))));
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
function sync(t, follow = true) {
  const ed = state.editor;
  $("now").textContent = fmt(t);
  $("cursor").style.left = (100 * t) / ed.duration + "%";
  $("scrub").value = t;
  const i = ed.cues.findIndex((c) => t >= c.start && t < c.end);
  if (i === ed.index) return;
  ed.boxes[ed.index]?.parentElement.classList.remove("on");
  ed.index = i;
  const row = ed.boxes[i]?.parentElement;
  if (row) {
    row.classList.add("on");
    if (follow && !$("lines").contains(document.activeElement))
      $("lines").scrollTop = row.offsetTop - $("lines").clientHeight * 0.4;
  }
  paint();
}
function seek(t, follow = true) {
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
$("reburn").onclick = () => {
  const ed = state.editor;
  const edited = ed.boxes.map((box, i) => ({
    ...ed.cues[i],
    text: box.value.trim(),
  }));
  const bad = edited.find((c) => c.text.split("\n").length > 2);
  if (bad)
    return errorText(Error("第 " + bad.index + " 条字幕最多保留两行文字，也可清空。"));
  const cuts = mergedClipCuts(ed);
  if (cuts.length && ed.duration - cuts.reduce((sum, c) => sum + c.end - c.start, 0) < .2)
    return notice("请至少保留 0.2 秒视频。");
  if (!saveDraft()) return;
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
$("edit-music-track").onchange = $("edit-music-volume").oninput = () => changed(false);
$("timing").onclick = (e) => {
  const action = e.target.closest("[data-edit]")?.dataset.edit;
  if (!action) return;
  const ed = state.editor,
    i = ed.index,
    c = ed.cues[i];
  if (!c) return notice("请先点击一条字幕的时间码。");
  ed.cues.forEach((cue, n) => (cue.text = ed.boxes[n].value.trim()));
  const next = ed.cues[i + 1],
    round = (t) => Math.round(t * 1000) / 1000;
  if (action === "split") {
    const chars = Array.from(c.text),
      cut = Math.ceil(chars.length / 2);
    if (chars.length < 2 || c.end - c.start < 0.4)
      return notice("至少需要两个字和 0.4 秒才能拆分。");
    const mid = round((c.start + c.end) / 2);
    ed.cues.splice(i + 1, 0, {
      ...c,
      text: chars.slice(cut).join("").trim(),
      start: mid,
    });
    c.text = chars.slice(0, cut).join("").trim();
    c.end = mid;
  } else if (action === "merge") {
    if (!next) return notice("已是最后一句。");
    c.text = (c.text + next.text).replace(/\n/g, "");
    c.end = next.end;
    ed.cues.splice(i + 1, 1);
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
  changed(true);
  seek(c.start + 0.01);
  $("query").oninput();
  if (action === "split") notice("已将第 " + (i + 1) + " 句拆分为两条字幕");
  else if (action === "merge") notice("已将第 " + (i + 1) + " 句与下一句合并");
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
