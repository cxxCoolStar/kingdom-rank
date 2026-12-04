const $ = (selector) => document.querySelector(selector);
let selectedFiles = [];
let currentRanking = null;

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function toast(message, isError = false) {
  const box = $("#toast");
  box.textContent = message;
  box.classList.toggle("error", isError);
  box.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => (box.hidden = true), isError ? 8000 : 4000);
}

/* ---------- Uiverse loader ---------- */
// kind: spinner（Codecite）| bars（ClawHack1）| dots（Shoh2008）| text（omar-alghaish）
// size: xs 按钮内 | sm 缩略图 | lg 图片加载 | xl 遮罩
function loader(kind, size = "lg", extra = "") {
  const wrap = el("span", `ld ld-${size} ${extra}`.trim());
  wrap.append($(`#tpl-${kind}`).content.firstElementChild.cloneNode(true));
  return wrap;
}

function mountLoaders(root = document) {
  root.querySelectorAll("[data-loader]").forEach((slot) => {
    if (!slot.childElementCount) slot.append($(`#tpl-${slot.dataset.loader}`).content.firstElementChild.cloneNode(true));
  });
}

// 按钮忙碌态：按钮内显示小号三点 loader，结束后恢复原文字
async function withBusy(button, text, task) {
  const original = [...button.childNodes];
  const wasDisabled = button.disabled;
  button.disabled = true;
  button.classList.add("busy");
  button.replaceChildren(loader("dots", "xs"), document.createTextNode(text));
  try {
    return await task();
  } finally {
    button.classList.remove("busy");
    button.replaceChildren(...original);
    button.disabled = wasDisabled;
  }
}

let overlayTimer = null;
function showOverlay(kind, text, { timer = false } = {}) {
  $("#overlay-loader").replaceChildren(loader(kind, "xl", "ld-glow"));
  $("#overlay-text").textContent = text;
  const timerText = $("#overlay-timer");
  clearInterval(overlayTimer);
  timerText.hidden = !timer;
  if (timer) {
    const start = Date.now();
    timerText.textContent = "已用时 0 秒";
    overlayTimer = setInterval(() => {
      timerText.textContent = `已用时 ${Math.round((Date.now() - start) / 1000)} 秒`;
    }, 1000);
  }
  $("#overlay").hidden = false;
}

function hideOverlay() {
  clearInterval(overlayTimer);
  $("#overlay").hidden = true;
  $("#overlay-loader").replaceChildren();
}

// 图片加载完成前显示 loader
function trackImage(img, loaderNode) {
  loaderNode.hidden = false;
  img.style.opacity = 0.25;
  const done = () => {
    loaderNode.hidden = true;
    img.style.opacity = 1;
  };
  img.onload = done;
  img.onerror = done;
}

function openLightbox(url) {
  const img = $("#lightbox img");
  trackImage(img, $("#lightbox-loading"));
  img.src = url;
  $("#lightbox").hidden = false;
}

function thumb(url, name, badgeClass, badgeText) {
  const card = el("div", "thumb");
  const box = el("div", "thumb-img");
  const img = el("img");
  const wait = loader("dots", "sm");
  img.loading = "lazy";
  img.alt = name;
  img.onload = img.onerror = () => {
    img.classList.add("loaded");
    wait.remove();
  };
  img.src = url;
  box.append(wait, img);
  const cap = el("div", "cap");
  cap.append(el("span", "", name));
  if (badgeText) cap.append(el("span", `badge ${badgeClass}`, badgeText));
  card.append(box, cap);
  card.addEventListener("click", () => openLightbox(url));
  return card;
}

/* ---------- 数据加载 ---------- */
async function loadOverview() {
  const response = await fetch("/api/overview");
  if (!response.ok) throw new Error("读取数据失败");
  const data = await response.json();
  const s = data.summary;
  $("#range").textContent = `统计范围：${s.range}`;
  $("#s-matches").textContent = s.matches;
  $("#s-players").textContent = s.players;
  $("#s-qualified").textContent = s.qualified;
  const pendingFiles = data.screenshots.flatMap((g) => g.files).filter((f) => f.status !== "registered");
  const badge = $("#pending-badge");
  badge.textContent = pendingFiles.length;
  badge.hidden = !pendingFiles.length;
  renderRankingDates(data.rankings);
  renderPending(pendingFiles);
  renderArchive(data.screenshots);
}

/* ---------- 标签页 ---------- */
const TABS = ["ranking", "entry", "archive"];

function switchTab(name) {
  if (!TABS.includes(name)) name = "ranking";
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.dataset.tab === name));
  TABS.forEach((t) => ($(`#tab-${t}`).hidden = t !== name));
  if (location.hash !== `#${name}`) history.replaceState(null, "", `#${name}`);
}

/* ---------- 排行榜表格 ---------- */
const COLUMNS = [
  { key: "rank", title: "排名", cls: "rank", fmt: (r) => r.rank || "—" },
  { key: "name", title: "昵称", cls: "name", fmt: (r) => r.name },
  { key: "games", title: "游戏数", fmt: (r) => r.games },
  { key: "avg_score", title: "场均评分", cls: "score", fmt: (r) => r.avg_score.toFixed(2) },
  { key: "mvp", title: "MVP 数", fmt: (r) => r.mvp },
  { key: "win_mvp", title: "胜方 MVP", cls: "win-mvp", fmt: (r) => r.win_mvp },
  { key: "loss_mvp", title: "败方 MVP", cls: "loss-mvp", fmt: (r) => r.loss_mvp },
  { key: "win_rate", title: "胜率", fmt: (r) => `${(r.win_rate * 100).toFixed(2)}%` },
  { key: "kills", title: "总杀敌", fmt: (r) => r.kills },
  { key: "deaths", title: "总死亡", fmt: (r) => r.deaths },
  { key: "assists", title: "总助攻", fmt: (r) => r.assists },
  { key: "avg_kda", title: "场均杀敌 / 死亡 / 助攻", fmt: (r) => [r.avg_kills, r.avg_deaths, r.avg_assists].map((v) => v.toFixed(2)).join(" / ") },
];
let rankingData = null;
let sortState = { key: null, asc: false };
let rankingRequest = 0;

/* 比赛日选择条（改编自 Uiverse.io juyi_2230/hot-moth-33） */
const WEEKDAYS = ["周日", "周一", "周二", "周三", "周四", "周五", "周六"];
let matchDays = [];

function parseDay(date) {
  const [y, m, d] = date.split("-").map(Number);
  return { y, m, d, weekday: WEEKDAYS[new Date(y, m - 1, d).getDay()] };
}

function renderRankingDates(list) {
  const strip = $("#ranking-dates");
  strip.replaceChildren();
  matchDays = [...list].sort((a, b) => a.date.localeCompare(b.date)); // 时间线从左到右
  if (!matchDays.length) {
    strip.append(el("span", "muted", "还没有对局数据"));
    return;
  }
  strip.append(el("div", "indicator-line"));
  let lastMonth = null;
  matchDays.forEach((item) => {
    const day = parseDay(item.date);
    const button = el("button", "day-item");
    button.type = "button";
    button.dataset.date = item.date;
    button.title = `${item.date} ${day.weekday} · 当天 ${item.matches} 场`;
    const monthKey = `${day.y}-${day.m}`;
    if (monthKey !== lastMonth) button.append(el("span", "month-tag", `${day.m}月`));
    lastMonth = monthKey;
    button.append(el("div", "day-number", String(day.d)), el("div", "day-name", day.weekday), el("div", "indicator-dot"));
    button.addEventListener("click", () => loadRanking(item.date));
    strip.append(button);
  });
  const latest = matchDays[matchDays.length - 1].date;
  loadRanking(matchDays.some((item) => item.date === currentRanking) ? currentRanking : latest);
}

function markActiveDay(date) {
  const day = parseDay(date);
  $("#month-label").textContent = `${day.y} 年 ${day.m} 月`;
  document.querySelectorAll("#ranking-dates .day-item").forEach((item) => {
    const active = item.dataset.date === date;
    item.classList.toggle("day-active", active);
    if (active) {
      const scroller = $("#date-scroll");
      scroller.scrollTo({ left: item.offsetLeft - scroller.clientWidth / 2 + item.offsetWidth / 2, behavior: "smooth" });
    }
  });
}

async function loadRanking(date) {
  currentRanking = date;
  markActiveDay(date);
  const ticket = ++rankingRequest;
  $("#ranking-loading").hidden = false;
  $("#rank-table").classList.add("dim");
  try {
    const data = await (await fetch(`/api/ranking?date=${encodeURIComponent(date)}`)).json();
    if (ticket !== rankingRequest) return; // 已切换到其他日期
    rankingData = data;
    const day = parseDay(data.date);
    const today = matchDays.find((item) => item.date === data.date);
    const meta = $("#ranking-meta");
    meta.replaceChildren(
      el("b", "", `${day.m}月${day.d}日 ${day.weekday}`),
      document.createTextNode(` · 当天 ${today ? today.matches : 0} 场 · 截至当天累计 ${data.matches} 场 · ${data.players} 位玩家 · 正式上榜 ${data.qualified} 人`),
    );
    const download = $("#download-img");
    download.hidden = !data.image;
    if (data.image) {
      download.href = data.image;
      download.setAttribute("download", `内战战绩排行榜_${data.date}.png`);
    }
    $("#view-img-btn").disabled = !data.image;
    renderTable();
  } catch {
    if (ticket === rankingRequest) toast("读取排行榜失败", true);
  } finally {
    if (ticket === rankingRequest) {
      $("#ranking-loading").hidden = true;
      $("#rank-table").classList.remove("dim");
    }
  }
}

function sortValue(row, key) {
  if (key === "avg_kda") return row.avg_kills;
  if (key === "rank") return row.rank === "" ? Infinity : row.rank;
  return row[key];
}

function renderTable() {
  const table = $("#rank-table");
  const headRow = el("tr");
  COLUMNS.forEach((col) => {
    const th = el("th", "", col.title);
    if (sortState.key === col.key) th.classList.add("sorted", ...(sortState.asc ? ["asc"] : []));
    th.title = col.key === "rank" ? "点击恢复官方排名" : "点击按此列排序";
    th.addEventListener("click", () => {
      if (col.key === "rank") sortState = { key: null, asc: false }; // 回到官方排名
      else if (sortState.key === col.key) sortState.asc = !sortState.asc;
      else sortState = { key: col.key, asc: col.key === "name" };
      renderTable();
    });
    headRow.append(th);
  });
  table.tHead.replaceChildren(headRow);

  const showAll = $("#show-all").checked;
  let rows = rankingData ? rankingData.rows.filter((r) => showAll || r.qualified) : [];
  if (sortState.key) {
    const { key, asc } = sortState;
    rows = [...rows].sort((a, b) => {
      const x = sortValue(a, key);
      const y = sortValue(b, key);
      const cmp = typeof x === "string" ? x.localeCompare(y, "zh") : x - y;
      return asc ? cmp : -cmp;
    });
  }
  const body = table.tBodies[0];
  body.replaceChildren();
  let dividerShown = false;
  rows.forEach((r) => {
    if (!sortState.key && !r.qualified && !dividerShown) {
      dividerShown = true;
      const tr = el("tr", "divider");
      const td = el("td", "", "以下玩家场次不足（≤5 场），暂不参与排名");
      td.colSpan = COLUMNS.length;
      tr.append(td);
      body.append(tr);
    }
    const tr = el("tr", r.qualified ? (r.rank <= 3 ? "top" : "") : "short");
    COLUMNS.forEach((col) => {
      const td = el("td", col.cls || "");
      if (col.key === "rank" && r.qualified && r.rank <= 3) td.append(el("span", "", String(r.rank)));
      else td.textContent = col.fmt(r);
      tr.append(td);
    });
    body.append(tr);
  });
  if (!rows.length) {
    const tr = el("tr");
    const td = el("td", "muted", "暂无正式上榜玩家，可勾选“显示未上榜玩家”查看全部");
    td.colSpan = COLUMNS.length;
    tr.append(td);
    body.append(tr);
  }
}

/* ---------- 待识别与归档 ---------- */
function renderPending(files) {
  const list = $("#pending-list");
  list.replaceChildren();
  $("#pending-empty").hidden = files.length > 0;
  $("#pending-count").textContent = files.length ? `共 ${files.length} 张` : "";
  files.forEach((f) => {
    const card = thumb(f.url, f.name, f.status, `${f.path.split("/")[1]} · ${f.label}`);
    const button = el("button", "recognize", "识别");
    button.type = "button";
    button.addEventListener("click", (e) => { e.stopPropagation(); recognizeFile(f, card, button); });
    card.append(button);
    list.append(card);
  });
}

function renderArchive(groups) {
  const box = $("#archive");
  box.replaceChildren();
  if (!groups.length) {
    box.append(el("p", "muted", "还没有截图"));
    return;
  }
  groups.forEach((group, index) => {
    const day = el("details", "day");
    day.open = index === 0;
    const summary = el("summary");
    const pending = group.files.filter((f) => f.status !== "registered").length;
    summary.append(el("b", "", group.date), el("span", "muted", `${group.files.length} 张`));
    if (pending) summary.append(el("span", "badge pending", `${pending} 张未登记`));
    const grid = el("div", "thumbs");
    group.files.forEach((f) => grid.append(thumb(f.url, f.name, f.status, f.label)));
    day.append(summary, grid);
    box.append(day);
  });
}

/* ---------- 上传 ---------- */
function setFiles(files) {
  const allowed = /\.(jpe?g|png|webp)$/i;
  const rejected = [...files].filter((f) => !allowed.test(f.name));
  selectedFiles = selectedFiles.concat([...files].filter((f) => allowed.test(f.name)));
  if (rejected.length) toast(`已忽略不支持的文件：${rejected.map((f) => f.name).join("、")}`, true);
  const preview = $("#preview");
  preview.replaceChildren();
  selectedFiles.forEach((file) => {
    const url = URL.createObjectURL(file);
    preview.append(thumb(url, file.name, "pending", "待上传"));
  });
  $("#upload-btn").disabled = $("#clear-btn").disabled = !selectedFiles.length;
  $("#upload-btn").textContent = selectedFiles.length ? `上传 ${selectedFiles.length} 张` : "上传";
}

function clearFiles() {
  selectedFiles = [];
  $("#file-input").value = "";
  setFiles([]);
}

function upload(event) {
  event.preventDefault();
  const date = $("#match-date").value;
  if (!date || !selectedFiles.length) return;
  const form = new FormData();
  form.append("date", date);
  selectedFiles.forEach((file) => form.append("files", file));

  showOverlay("spinner", "上传中 0%");
  const xhr = new XMLHttpRequest();
  xhr.open("POST", "/api/upload");
  xhr.upload.onprogress = (e) => {
    if (e.lengthComputable) $("#overlay-text").textContent = `上传中 ${Math.round((e.loaded / e.total) * 100)}%`;
  };
  xhr.onload = async () => {
    hideOverlay();
    let data = {};
    try { data = JSON.parse(xhr.responseText); } catch { /* 非 JSON 响应 */ }
    if (xhr.status === 200 && data.ok) {
      toast(`已上传 ${data.saved.length} 张到 战绩截图/${date}/，等待识别登记`);
      clearFiles();
      await loadOverview();
    } else {
      toast(data.error || `上传失败（HTTP ${xhr.status}）`, true);
    }
  };
  xhr.onerror = () => {
    hideOverlay();
    toast("上传失败：无法连接本地服务", true);
  };
  xhr.send(form);
}

/* ---------- 重新生成排行榜 ---------- */
async function regenerate() {
  await withBusy($("#regen-btn"), "生成中", async () => {
    showOverlay("bars", "正在重算排名并生成排行榜…", { timer: true });
    try {
      const response = await fetch("/api/regenerate", { method: "POST" });
      const data = await response.json();
      if (data.ok) {
        toast(data.output || "排行榜已更新");
        await loadOverview();
      } else {
        toast([data.error, data.output].filter(Boolean).join("\n"), true);
      }
    } catch {
      toast("请求失败：无法连接本地服务", true);
    } finally {
      hideOverlay();
    }
  });
}

/* ---------- 识别接口设置 ---------- */
const MODEL_SUGGESTIONS = {
  anthropic: ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5"],
  openai: ["gpt-5.5", "gpt-5.4", "gpt-4.1", "gpt-4o", "claude-opus-5-5"],
};
const PROTOCOL_LABELS = { anthropic: "Anthropic 协议", openai: "OpenAI 协议" };
let settings = null;

async function loadSettings() {
  settings = await (await fetch("/api/settings")).json();
  const providerSelect = $("#set-provider");
  providerSelect.replaceChildren();
  Object.entries(settings.providers).forEach(([key, info]) => {
    const option = el("option", "", info.label);
    option.value = key;
    providerSelect.append(option);
  });
  providerSelect.value = settings.provider;
  fillProtocols(settings.protocol);
  $("#set-base").value = settings.base_url;
  $("#set-model").value = settings.model;
  $("#set-key").value = "";
  $("#set-key").placeholder = settings.has_key ? `已保存（${settings.key_hint}），留空则不修改` : "粘贴 API Key";
  const status = $("#settings-status");
  status.textContent = settings.has_key ? "已配置" : "未配置";
  status.className = `badge ${settings.has_key ? "ready" : "pending"}`;
  $("#setup-banner").hidden = settings.has_key;
  $("#settings-dot").hidden = settings.has_key;
  const img = settings.image;
  $("#img-share").checked = img.share;
  $("#img-model").value = img.model;
  $("#img-base").value = img.base_url;
  $("#img-key").value = "";
  $("#img-key").placeholder = img.has_key ? `已保存（${img.key_hint}），留空则不修改` : "粘贴 API Key";
  toggleImageFields();
}

function toggleImageFields() {
  document.querySelectorAll(".img-own").forEach((n) => (n.hidden = $("#img-share").checked));
}

function fillProtocols(selected) {
  const info = settings.providers[$("#set-provider").value];
  const select = $("#set-protocol");
  select.replaceChildren();
  info.protocols.forEach((p) => {
    const option = el("option", "", PROTOCOL_LABELS[p]);
    option.value = p;
    select.append(option);
  });
  select.value = info.protocols.includes(selected) ? selected : info.protocols[0];
  select.disabled = info.protocols.length < 2;
  $("#signup-link").hidden = !info.signup_url;
  if (info.signup_url) $("#signup-link").href = info.signup_url;
  fillModels();
}

function fillModels() {
  const list = $("#model-options");
  list.replaceChildren();
  MODEL_SUGGESTIONS[$("#set-protocol").value].forEach((m) => {
    const option = el("option");
    option.value = m;
    list.append(option);
  });
}

function onProviderChange() {
  const info = settings.providers[$("#set-provider").value];
  $("#set-base").value = info.base_url;
  fillProtocols(info.protocols[0]);
  if (!$("#set-model").value) $("#set-model").value = MODEL_SUGGESTIONS[$("#set-protocol").value][0];
}

async function postSettings() {
  const body = {
    provider: $("#set-provider").value, protocol: $("#set-protocol").value,
    base_url: $("#set-base").value.trim(), model: $("#set-model").value.trim(),
    api_key: $("#set-key").value.trim(),
    image: {
      share: $("#img-share").checked, model: $("#img-model").value.trim(),
      base_url: $("#img-base").value.trim(), api_key: $("#img-key").value.trim(),
    },
  };
  const response = await fetch("/api/settings", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json();
  if (!data.ok) {
    toast(data.error, true);
    return false;
  }
  await loadSettings();
  return true;
}

function openSettings() {
  $("#settings-modal").hidden = false;
  if (!settings || !settings.has_key) $("#set-key").focus();
}

const closeSettings = () => ($("#settings-modal").hidden = true);

async function saveSettings(event) {
  event.preventDefault();
  await withBusy($("#save-btn"), "保存中", async () => {
    try {
      if (await postSettings()) {
        toast("识别接口设置已保存");
        closeSettings();
      }
    } catch {
      toast("请求失败：无法连接本地服务", true);
    }
  });
}

async function testSettings() {
  await withBusy($("#test-btn"), "连接中", async () => {
    try {
      if (!(await postSettings())) return;
      const data = await (await fetch("/api/settings/test", { method: "POST" })).json();
      toast(data.ok ? `连接成功，模型回复：${data.reply || "（空）"}` : data.error, !data.ok);
    } catch {
      toast("请求失败：无法连接本地服务", true);
    }
  });
}

/* ---------- 识别与核对 ---------- */
let reviewFile = null;
let checkTimer = null;

async function recognizeFile(file, card, button) {
  if (!settings || !settings.has_key) {
    toast("请先完成识别接口设置，填写 API Key 并保存", true);
    openSettings();
    return;
  }
  // 截图卡片上叠加旋转弧 loader，同时用遮罩显示大号 loader 和已用时间
  const cardLoader = loader("spinner", "sm");
  card.classList.add("working");
  card.querySelector(".thumb-img").append(cardLoader);
  await withBusy(button, "识别中", async () => {
    showOverlay("spinner", "模型正在识读截图，通常需要 10～60 秒…", { timer: true });
    try {
      const response = await fetch("/api/recognize", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ file: file.path }),
      });
      const data = await response.json();
      if (!data.ok) {
        toast(data.error || "识别失败", true);
        return;
      }
      openReview(file, data);
    } catch {
      toast("请求失败：无法连接本地服务", true);
    } finally {
      hideOverlay();
      card.classList.remove("working");
      cardLoader.remove();
    }
  });
}

function numberCell(key, value) {
  const td = el("td", "num");
  const input = el("input");
  input.type = "number";
  input.min = "0";
  if (key === "score") input.step = "0.1";
  input.dataset.key = key;
  input.value = value ?? "";
  td.append(input);
  return td;
}

function buildTeam(table, players) {
  table.querySelectorAll("thead, tbody").forEach((n) => n.remove());
  const thead = el("thead");
  const head = el("tr");
  ["#", "昵称", "评分", "杀敌", "死亡", "助攻", "MVP"].forEach((t) => head.append(el("th", "", t)));
  thead.append(head);
  const tbody = el("tbody");
  for (let slot = 1; slot <= 5; slot += 1) {
    const p = players.find((x) => x.slot === slot) || {};
    const tr = el("tr");
    tr.dataset.slot = slot;
    tr.append(el("td", "muted", String(slot)));
    const nameTd = el("td");
    const name = el("input");
    name.dataset.key = "name";
    name.setAttribute("list", "known-names");
    name.value = p.name || "";
    nameTd.append(name);
    tr.append(nameTd, numberCell("score", p.score), numberCell("kills", p.kills), numberCell("deaths", p.deaths), numberCell("assists", p.assists));
    const mvpTd = el("td", "mvp");
    const mvp = el("input");
    mvp.type = "checkbox";
    mvp.dataset.key = "mvp";
    mvp.checked = !!p.mvp;
    mvpTd.append(mvp);
    tr.append(mvpTd);
    tbody.append(tr);
  }
  table.append(thead, tbody);
}

function openReview(file, data) {
  reviewFile = file;
  const d = data.draft;
  $("#review-file").textContent = file.name;
  trackImage($("#review-img"), $("#review-img-loading"));
  $("#review-img").src = file.url;
  const form = $("#review-form");
  ["date", "time", "duration", "result", "left_kills", "right_kills"].forEach((k) => {
    form.elements[k].value = d[k] ?? "";
  });
  document.querySelectorAll("table.team").forEach((table) => {
    buildTeam(table, d.players.filter((p) => p.side === table.dataset.side));
  });
  const names = $("#known-names");
  names.replaceChildren();
  (data.known_names || []).forEach((n) => {
    const option = el("option");
    option.value = n;
    names.append(option);
  });
  $("#review-notes").hidden = !d.notes;
  $("#review-notes").textContent = d.notes ? `模型备注：${d.notes}` : "";
  renderIssues(data.errors, data.warnings);
  markFirstPerson();
  $("#review").hidden = false;
}

function collectDraft() {
  const form = $("#review-form");
  const draft = {};
  ["date", "time", "duration", "result", "left_kills", "right_kills"].forEach((k) => {
    draft[k] = form.elements[k].value.trim();
  });
  draft.players = [];
  document.querySelectorAll("table.team").forEach((table) => {
    table.querySelectorAll("tbody tr").forEach((tr) => {
      const p = { side: table.dataset.side, slot: Number(tr.dataset.slot) };
      tr.querySelectorAll("input").forEach((input) => {
        p[input.dataset.key] = input.type === "checkbox" ? input.checked : input.value.trim();
      });
      draft.players.push(p);
    });
  });
  return draft;
}

function markFirstPerson() {
  document.querySelectorAll("table.team tbody tr").forEach((tr) => {
    tr.classList.toggle("me", tr.querySelector('[data-key="name"]').value.trim() === "龙timenosee");
  });
}

function renderIssues(errors, warnings) {
  const list = $("#review-issues");
  list.replaceChildren();
  errors.forEach((t) => list.append(el("li", "error", `✗ ${t}`)));
  warnings.forEach((t) => list.append(el("li", "warn", `! ${t}`)));
  if (!errors.length) list.append(el("li", "ok", "✓ 校验通过：每队 5 人、击杀与比分一致、已找到第一视角。确认无误后点“确认登记”。"));
  $("#review-submit").disabled = errors.length > 0;
}

function showChecking() {
  const list = $("#review-issues");
  if (list.querySelector(".checking")) return;
  const item = el("li", "checking");
  item.append(loader("dots", "xs"), document.createTextNode("正在重新校验…"));
  list.prepend(item);
  $("#review-submit").disabled = true;
}

function scheduleCheck() {
  markFirstPerson();
  showChecking();
  clearTimeout(checkTimer);
  checkTimer = setTimeout(async () => {
    try {
      const response = await fetch("/api/check", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file: reviewFile.path, draft: collectDraft() }),
      });
      const data = await response.json();
      renderIssues(data.errors, data.warnings);
    } catch {
      renderIssues(["校验请求失败：无法连接本地服务"], []);
    }
  }, 400);
}

function closeReview() {
  $("#review").hidden = true;
  reviewFile = null;
}

async function submitReview(event) {
  event.preventDefault();
  await withBusy($("#review-submit"), "登记中", async () => {
    showOverlay("bars", "正在登记对局并重算排行榜…", { timer: true });
    try {
      const response = await fetch("/api/register", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ file: reviewFile.path, draft: collectDraft() }),
      });
      const data = await response.json();
      if (data.ok) {
        closeReview();
        toast(`已登记：${data.saved}\n${data.output}`);
        currentRanking = null;
        await loadOverview();
      } else {
        toast(data.error || "登记失败", true);
      }
    } catch {
      toast("请求失败：无法连接本地服务", true);
    } finally {
      hideOverlay();
    }
  });
}

/* ---------- 获取模型列表 ---------- */
function modelRequestBody(purpose) {
  const share = $("#img-share").checked;
  if (purpose === "image" && !share) {
    return { purpose, share, base_url: $("#img-base").value.trim(), api_key: $("#img-key").value.trim() };
  }
  return { purpose, share, protocol: $("#set-protocol").value, base_url: $("#set-base").value.trim(), api_key: $("#set-key").value.trim() };
}

async function fetchModels(button) {
  const { target, purpose } = button.dataset;
  await withBusy(button, "获取中", async () => {
    try {
      const data = await postJSON("/api/models", modelRequestBody(purpose));
      if (!data.ok) return toast(data.error, true);
      if (!data.models.length) return toast("该接口没有返回任何模型", true);
      renderPicker(target, purpose, data.models);
      if (purpose === "chat") {
        const list = $("#model-options");
        list.replaceChildren(...data.models.filter((m) => m.kind === "chat").map((m) => Object.assign(el("option"), { value: m.id })));
      }
    } catch {
      toast("请求失败：无法连接本地服务", true);
    }
  });
}

function renderPicker(target, purpose, models) {
  const panel = $(`#picker-${target}`);
  const input = $(`#${target}`);
  const preferred = models.filter((m) => m.kind === purpose);
  const others = models.filter((m) => m.kind !== purpose);
  const titles = purpose === "image"
    ? ["画图模型（推荐）", "其他模型"]
    : ["对话 / 识别模型（推荐，需支持看图）", "画图模型（不能用于识别）"];

  const head = el("div", "picker-head");
  const search = el("input");
  search.placeholder = "搜索模型名…";
  const close = el("button", "close", "×");
  close.type = "button";
  close.addEventListener("click", () => (panel.hidden = true));
  head.append(search, el("span", "muted", `共 ${models.length} 个模型，点击选择`), close);

  const groups = [];
  [[titles[0], preferred], [titles[1], others]].forEach(([title, list]) => {
    if (!list.length) return;
    const chips = el("div", "chips");
    list.forEach((m) => {
      const chip = el("button", "model-chip", m.id);
      chip.type = "button";
      chip.dataset.id = m.id;
      if (m.kind !== purpose) chip.append(el("span", "tag", purpose === "image" ? "" : "画图"));
      chip.classList.toggle("selected", m.id === input.value.trim());
      chip.addEventListener("click", () => {
        input.value = m.id;
        panel.querySelectorAll(".model-chip").forEach((c) => c.classList.toggle("selected", c === chip));
        panel.hidden = true;
        toast(`已选择模型 ${m.id}，记得点“保存设置”`);
      });
      chips.append(chip);
    });
    const group = el("div");
    group.append(el("div", "group-title", `${title} · ${list.length}`), chips);
    groups.push(group);
  });
  search.addEventListener("input", () => {
    const keyword = search.value.trim().toLowerCase();
    panel.querySelectorAll(".model-chip").forEach((c) => (c.hidden = keyword && !c.dataset.id.toLowerCase().includes(keyword)));
  });
  panel.replaceChildren(head, ...groups);
  panel.hidden = false;
  search.focus();
}

/* ---------- 卡通海报 ---------- */
const HERO_MEMORY_KEY = "kingdom-rank-heroes";
const DEFAULT_HEROES = { "Ns~peanut": "百里守约" };
let posterState = { illustration: null, plan: null };

function heroMemory() {
  try {
    return { ...DEFAULT_HEROES, ...JSON.parse(localStorage.getItem(HERO_MEMORY_KEY) || "{}") };
  } catch {
    return { ...DEFAULT_HEROES };
  }
}

function rememberHero(name, hero) {
  const memory = heroMemory();
  memory[name] = hero;
  localStorage.setItem(HERO_MEMORY_KEY, JSON.stringify(memory));
}

function openPoster() {
  if (!rankingData || !rankingData.rows.length) return;
  const select = $("#poster-player");
  const previous = select.value;
  select.replaceChildren();
  rankingData.rows.forEach((r) => {
    const option = el("option", "", r.qualified ? `第 ${r.rank} 名 · ${r.name}（${r.avg_score.toFixed(2)}）` : `未上榜 · ${r.name}（${r.games} 场）`);
    option.value = r.name;
    select.append(option);
  });
  const names = rankingData.rows.map((r) => r.name);
  select.value = names.includes(previous) ? previous : names.includes("Ns~peanut") ? "Ns~peanut" : names[0];
  $("#poster-date").textContent = `截至 ${rankingData.date}`;
  onPosterPlayerChange();
  $("#poster-modal").hidden = false;
}

const closePoster = () => ($("#poster-modal").hidden = true);

function onPosterPlayerChange() {
  $("#poster-hero").value = heroMemory()[$("#poster-player").value] || "";
  $("#poster-quote").value = "";
  posterState = { illustration: null, plan: null };
  $("#poster-recompose-btn").disabled = true;
}

function posterBody() {
  return {
    date: rankingData.date, name: $("#poster-player").value, hero: $("#poster-hero").value.trim(),
    style: document.querySelector('input[name="poster-style"]:checked').value, quote: $("#poster-quote").value.trim(),
  };
}

async function postJSON(url, body) {
  const response = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return response.json();
}

async function planQuote() {
  await withBusy($("#poster-plan-btn"), "想台词中", async () => {
    try {
      const data = await postJSON("/api/poster/plan", posterBody());
      if (!data.ok) return toast(data.error, true);
      posterState.plan = { hero: posterBody().hero, hero_look: data.hero_look, mascot: data.mascot };
      $("#poster-quote").value = data.quote;
    } catch {
      toast("请求失败：无法连接本地服务", true);
    }
  });
}

function showPoster(data) {
  const img = $("#poster-img");
  $("#poster-empty").hidden = true;
  img.hidden = false;
  trackImage(img, $("#poster-loading"));
  img.src = data.url;
  $("#poster-download").href = data.url;
  $("#poster-download").setAttribute("download", data.path.split("/").pop());
  $("#poster-actions").hidden = false;
  $("#poster-quote").value = data.quote;
}

async function generatePoster(event) {
  event.preventDefault();
  if (!settings || !settings.image.ready) {
    toast("请先在“识别设置”里配置图片生成接口", true);
    openSettings();
    return;
  }
  const body = posterBody();
  rememberHero(body.name, body.hero);
  // “AI 想一句”时已得到的英雄外观、吉祥物描述直接复用，省一次对话调用
  if (posterState.plan && posterState.plan.hero === body.hero) Object.assign(body, { hero_look: posterState.plan.hero_look, mascot: posterState.plan.mascot });
  await withBusy($("#poster-gen-btn"), "画图中", async () => {
    showOverlay("spinner", "AI 正在画卡通海报，大约需要 30～90 秒…", { timer: true });
    try {
      const data = await postJSON("/api/poster", body);
      if (!data.ok) return toast(data.error, true);
      posterState.illustration = data.illustration;
      $("#poster-recompose-btn").disabled = false;
      showPoster(data);
      toast(`海报已保存：${data.path}`);
    } catch {
      toast("请求失败：无法连接本地服务", true);
    } finally {
      hideOverlay();
    }
  });
}

async function recomposePoster() {
  if (!posterState.illustration) return;
  const body = { ...posterBody(), illustration: posterState.illustration };
  rememberHero(body.name, body.hero);
  await withBusy($("#poster-recompose-btn"), "排版中", async () => {
    try {
      const data = await postJSON("/api/poster/recompose", body);
      if (!data.ok) return toast(data.error, true);
      showPoster(data);
      toast(`已重新排版：${data.path}`);
    } catch {
      toast("请求失败：无法连接本地服务", true);
    }
  });
}

/* ---------- 事件绑定 ---------- */
$("#img-share").addEventListener("change", toggleImageFields);
document.querySelectorAll(".fetch-models").forEach((b) => b.addEventListener("click", () => fetchModels(b)));
$("#poster-btn").addEventListener("click", openPoster);
$("#poster-close").addEventListener("click", closePoster);
$("#poster-player").addEventListener("change", onPosterPlayerChange);
$("#poster-plan-btn").addEventListener("click", planQuote);
$("#poster-form").addEventListener("submit", generatePoster);
$("#poster-recompose-btn").addEventListener("click", recomposePoster);
$("#poster-img").addEventListener("click", () => openLightbox($("#poster-img").src));
document.querySelectorAll(".tab").forEach((t) => t.addEventListener("click", () => switchTab(t.dataset.tab)));
window.addEventListener("hashchange", () => switchTab(location.hash.slice(1)));
$("#settings-btn").addEventListener("click", openSettings);
$("#banner-settings").addEventListener("click", openSettings);
$("#settings-close").addEventListener("click", closeSettings);
$("#settings-modal").addEventListener("click", (e) => { if (e.target === e.currentTarget) closeSettings(); });
$("#show-all").addEventListener("change", renderTable);
$("#month-selector").addEventListener("click", () => { if (matchDays.length) loadRanking(matchDays[matchDays.length - 1].date); });
$("#view-img-btn").addEventListener("click", () => { if (rankingData && rankingData.image) openLightbox(rankingData.image); });
$("#settings-form").addEventListener("submit", saveSettings);
$("#set-provider").addEventListener("change", onProviderChange);
$("#set-protocol").addEventListener("change", fillModels);
$("#test-btn").addEventListener("click", testSettings);
$("#review-form").addEventListener("input", scheduleCheck);
$("#review-form").addEventListener("submit", submitReview);
$("#review-close").addEventListener("click", closeReview);
$("#review-cancel").addEventListener("click", closeReview);
$("#review-img").addEventListener("click", () => openLightbox($("#review-img").src));
const drop = $("#drop");
["dragenter", "dragover"].forEach((type) =>
  drop.addEventListener(type, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((type) =>
  drop.addEventListener(type, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => setFiles(e.dataTransfer.files));
$("#file-input").addEventListener("change", (e) => { setFiles(e.target.files); e.target.value = ""; });
$("#clear-btn").addEventListener("click", clearFiles);
$("#upload-form").addEventListener("submit", upload);
$("#regen-btn").addEventListener("click", regenerate);
$("#lightbox").addEventListener("click", () => ($("#lightbox").hidden = true));
document.addEventListener("keydown", (e) => {
  if (e.key !== "Escape") return;
  if (!$("#lightbox").hidden) $("#lightbox").hidden = true;
  else if (!$("#settings-modal").hidden) closeSettings();
  else if (!$("#poster-modal").hidden) closePoster();
});

// 表头吸顶位置 = 标签栏实际高度
const syncTabsHeight = () => document.documentElement.style.setProperty("--tabs-h", `${$(".tabs").offsetHeight}px`);
window.addEventListener("resize", syncTabsHeight);
syncTabsHeight();

mountLoaders();
switchTab(location.hash.slice(1));
Promise.all([loadOverview(), loadSettings()])
  .catch((error) => toast(error.message, true))
  .finally(() => setTimeout(() => {
    const boot = $("#boot");
    boot.classList.add("done");
    setTimeout(() => boot.remove(), 500);
  }, 400));
