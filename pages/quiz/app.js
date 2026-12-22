// kp 错题本页面：挂在 AstrBot 后台里，通过 AstrBotPluginPage 桥调用插件接口。
// 出题和批改在后台慢慢跑，这里每 2 秒问一次进度，免得单个请求超过 60 秒被掐掉。

const bridge = window.AstrBotPluginPage;
const app = document.getElementById("app");
const toastEl = document.getElementById("toast");

const TYPE_NAMES = { judge: "判断题", choice: "选择题", fix: "改错题", chart: "看盘题" };
const PILLAR_NAMES = ["年", "月", "日", "时"];
const LETTERS = "ABCDE";

const state = {
  view: "home", // home | do | result | cards
  tab: "sets",
  overview: null,
  cards: null,
  notes: null,
  summaries: null,
  set: null,
  index: 0,
  answers: {},
  waitingFor: null, // 正在等哪套题批改
  pollTimer: null,
  busy: false,
};

// ---------- 小工具 ----------
function esc(text) {
  return String(text ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function fmtTime(sec) {
  if (!sec) return "";
  const d = new Date(sec * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return `${d.getMonth() + 1}月${d.getDate()}日 ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

function fmtScore(n) {
  if (n === null || n === undefined) return "";
  return Number.isInteger(n) ? String(n) : n.toFixed(1);
}

let toastTimer = null;
function toast(text) {
  toastEl.textContent = text;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (toastEl.hidden = true), 3200);
}

function errText(err) {
  return (err && err.message) || String(err || "出错了");
}

function saveDraft() {
  if (!state.set) return;
  try {
    localStorage.setItem(`kp-quiz-draft-${state.set.id}`, JSON.stringify(state.answers));
  } catch (_) {
    /* 有的浏览器在 iframe 里不让用本地存储，忽略 */
  }
}

function loadDraft(id) {
  try {
    const raw = localStorage.getItem(`kp-quiz-draft-${id}`);
    return raw ? JSON.parse(raw) || {} : {};
  } catch (_) {
    return {};
  }
}

function dropDraft(id) {
  try {
    localStorage.removeItem(`kp-quiz-draft-${id}`);
  } catch (_) {
    /* 忽略 */
  }
}

function answered(q) {
  const v = state.answers[q.id];
  if (q.type === "judge") return typeof v === "boolean";
  if (q.type === "choice") return Number.isInteger(v);
  return typeof v === "string" && v.trim() !== "";
}

const ELEMENTS = {
  甲: "wood", 乙: "wood", 寅: "wood", 卯: "wood",
  丙: "fire", 丁: "fire", 巳: "fire", 午: "fire",
  戊: "earth", 己: "earth", 辰: "earth", 戌: "earth", 丑: "earth", 未: "earth",
  庚: "metal", 辛: "metal", 申: "metal", 酉: "metal",
  壬: "water", 癸: "water", 亥: "water", 子: "water",
};

function gzChar(c) {
  return `<span class="el-${ELEMENTS[c] || "none"}">${esc(c)}</span>`;
}

// 和后端事实包同一张藏干表，本气在前
const HIDDEN = {
  子: "癸", 丑: "己癸辛", 寅: "甲丙戊", 卯: "乙", 辰: "戊乙癸", 巳: "丙戊庚",
  午: "丁己", 未: "己丁乙", 申: "庚壬戊", 酉: "辛", 戌: "戊辛丁", 亥: "壬甲",
};
const STEM_ELEM = { 甲: "木", 乙: "木", 丙: "火", 丁: "火", 戊: "土", 己: "土", 庚: "金", 辛: "金", 壬: "水", 癸: "水" };
const GEN = { 木: "火", 火: "土", 土: "金", 金: "水", 水: "木" };
const CTRL = { 木: "土", 土: "水", 水: "火", 火: "金", 金: "木" };
const YANG_STEMS = "甲丙戊庚壬";

function shishen(day, x) {
  const de = STEM_ELEM[day];
  const xe = STEM_ELEM[x];
  if (!de || !xe) return "";
  const same = YANG_STEMS.includes(day) === YANG_STEMS.includes(x);
  if (de === xe) return same ? "比肩" : "劫财";
  if (GEN[de] === xe) return same ? "食神" : "伤官";
  if (GEN[xe] === de) return same ? "偏印" : "正印";
  if (CTRL[de] === xe) return same ? "偏财" : "正财";
  return same ? "七杀" : "正官";
}

// 一柱：柱名、天干十神、天干、地支、藏干和藏干十神
function pillarHtml(gz, day, label, cls, dayName) {
  const hidden = (HIDDEN[gz[1]] || "")
    .split("")
    .map((h) => `<span class="cang">${gzChar(h)}<i>${shishen(day, h)}</i></span>`)
    .join("");
  return `<div class="pillar ${cls || ""}">
    <small>${esc(label)}</small>
    <span class="ss">${dayName || shishen(day, gz[0])}</span>
    <span class="gz">${gzChar(gz[0])}</span>
    <span class="gz">${gzChar(gz[1])}</span>
    <span class="cangs">${hidden}</span>
  </div>`;
}

// 盘：上天干下地支，按五行上色，带十神和藏干。点大运、流年，放进盘的最左边（流年在大运左边）
const boards = [];
// 每张盘点了哪步运、哪个流年、流年那排开没开；按盘记住，做题时重画页面也不丢
const boardState = new Map();
const STEM_ORDER = "甲乙丙丁戊己庚辛壬癸";
const BRANCH_ORDER = "子丑寅卯辰巳午未申酉戌亥";

function yearGz(y) {
  return STEM_ORDER[(((y - 4) % 10) + 10) % 10] + BRANCH_ORDER[(((y - 4) % 12) + 12) % 12];
}

// 每步大运管哪几年：从这步的交运年到下一步的前一年，最后一步算十年
function yunYears(dayun, i) {
  const start = Number(dayun[i] && dayun[i].year);
  if (!start) return [];
  const next = Number(dayun[i + 1] && dayun[i + 1].year) || start + 10;
  const out = [];
  for (let y = start; y < next; y += 1) out.push(y);
  return out;
}

function yunOfYear(dayun, y) {
  for (let i = dayun.length - 1; i >= 0; i -= 1) {
    if (Number(dayun[i].year) && Number(dayun[i].year) <= y) return i;
  }
  return -1;
}

function getBoardState(chart) {
  if (!boardState.has(chart)) boardState.set(chart, { yun: -1, nian: 0, open: false });
  return boardState.get(chart);
}

function chartHtml(chart, info, keep = -1) {
  if (!chart) return "";
  const parts = String(chart).trim().split(/\s+/);
  const pillars = parts.slice(0, 4);
  const sex = parts[4] || "";
  if (pillars.length !== 4 || pillars.some((p) => p.length !== 2)) return `<p class="chart-note">${esc(chart)}</p>`;
  const day = pillars[2][0];
  let id = keep;
  if (id < 0) {
    id = boards.length;
    boards.push({ chart, info });
  }
  const st = getBoardState(chart);
  const dayun = ((info && info.dayun) || []).filter((d) => d && d.gz && d.gz.length === 2);
  const yun = st.yun >= 0 && dayun[st.yun] ? dayun[st.yun] : null;

  let cells = "";
  let cols = 4;
  if (st.nian) {
    cells += pillarHtml(yearGz(st.nian), day, "流年", "nian-col", "");
    cols += 1;
  }
  if (yun) {
    cells += pillarHtml(yun.gz, day, "大运", "yun-col", "");
    cols += 1;
  }
  const dayName = sex === "坤造" ? "元女" : sex === "乾造" ? "元男" : "日主";
  cells += pillars.map((p, i) => pillarHtml(p, day, `${PILLAR_NAMES[i]}柱`, i === 2 ? "day" : "", i === 2 ? dayName : "")).join("");

  const birth = info && info.birth ? info.birth.replace(/\s+/g, "") : "";
  const meta = [sex, birth, info && info.qiyun].filter(Boolean).map((x) => `<span>${esc(x)}</span>`).join("");

  let strip = "";
  if (dayun.length) {
    strip = `<div class="dayun"><small class="dayun-label">大运</small><div class="dayun-row">${dayun
      .map(
        (d, i) => `<button type="button" class="yun ${i === st.yun ? "on" : ""}" data-yun="${i}"><span class="yun-gz">${gzChar(d.gz[0])}${gzChar(d.gz[1])}</span><small>${esc(d.year || "")}</small><small>${esc(d.age || "")}</small></button>`,
      )
      .join("")}</div></div>`;
    // 流年那排：平时收着，点箭头展开；列的是点中那步运的十年，没点运就列现在这步运的
    let focus = st.yun;
    if (focus < 0) focus = yunOfYear(dayun, new Date().getFullYear());
    if (focus < 0) focus = 0;
    const years = yunYears(dayun, focus);
    if (years.length) {
      const list = st.open
        ? `<div class="dayun-row nian-row">${years
            .map((y) => {
              const gz = yearGz(y);
              return `<button type="button" class="yun nian ${y === st.nian ? "on" : ""}" data-nian="${y}" data-of="${focus}"><span class="yun-gz">${gzChar(gz[0])}${gzChar(gz[1])}</span><small>${y}</small></button>`;
            })
            .join("")}</div>`
        : "";
      strip += `<div class="dayun"><button type="button" class="nian-toggle ${st.open ? "open" : ""}" data-nian-toggle="1">流年<span class="arrow"></span></button>${list}</div>`;
    }
  }
  return `<div class="board" data-board="${id}"><div class="chart cols-${cols}">${cells}</div><div class="chart-meta">${meta}</div>${strip}</div>`;
}

// 点大运、流年、流年箭头：只重画这一张盘，题目里填了一半的答案不受影响
document.addEventListener("click", (e) => {
  const btn = e.target.closest && e.target.closest("[data-yun], [data-nian], [data-nian-toggle]");
  if (!btn) return;
  const board = btn.closest(".board");
  const b = board && boards[Number(board.dataset.board)];
  if (!b) return;
  const st = getBoardState(b.chart);
  const dayun = ((b.info && b.info.dayun) || []).filter((d) => d && d.gz && d.gz.length === 2);
  if (btn.dataset.nianToggle) {
    st.open = !st.open;
  } else if (btn.dataset.nian) {
    const y = Number(btn.dataset.nian);
    if (st.nian === y) {
      st.nian = 0;
    } else {
      st.nian = y;
      st.yun = Number(btn.dataset.of); // 流年连着它所在的那步运一起放进盘
    }
  } else {
    const i = Number(btn.dataset.yun);
    if (st.yun === i) {
      st.yun = -1;
      st.nian = 0;
    } else {
      st.yun = i;
      if (st.nian && !yunYears(dayun, i).includes(st.nian)) st.nian = 0;
    }
  }
  const oldYun = board.querySelector(".dayun-row:not(.nian-row)");
  const oldNian = board.querySelector(".nian-row");
  const yunScroll = oldYun ? oldYun.scrollLeft : 0;
  const nianScroll = oldNian ? oldNian.scrollLeft : 0;
  board.outerHTML = chartHtml(b.chart, b.info, Number(board.dataset.board));
  const fresh = document.querySelector(`.board[data-board="${board.dataset.board}"]`);
  const yunRow = fresh && fresh.querySelector(".dayun-row:not(.nian-row)");
  if (yunRow) yunRow.scrollLeft = yunScroll;
  const nianRow = fresh && fresh.querySelector(".nian-row");
  if (nianRow) {
    if (btn.dataset.nian) {
      nianRow.scrollLeft = nianScroll; // 点的就是这一排，留在原处
    } else {
      // 刚展开或换了运：滚到点中的那年，没点就滚到今年
      const target = nianRow.querySelector(".yun.on") || nianRow.querySelector(`[data-nian="${new Date().getFullYear()}"]`);
      if (target) nianRow.scrollLeft = Math.max(target.offsetLeft - nianRow.offsetLeft - 8, 0);
    }
  }
});

function verdictClass(v) {
  return { 对: "right", 部分对: "partial", 错: "wrong" }[v] || "gray";
}

function fmtAnswer(q, v) {
  if (q.type === "judge") return typeof v === "boolean" ? (v ? "对" : "错") : "";
  if (q.type === "choice") {
    return Number.isInteger(v) && q.options && q.options[v] !== undefined ? `${LETTERS[v]}. ${q.options[v]}` : "";
  }
  return typeof v === "string" ? v : "";
}

// ---------- 接口 ----------
const api = {
  overview: () => bridge.apiGet("quiz/overview"),
  job: () => bridge.apiGet("quiz/job"),
  generate: () => bridge.apiPost("quiz/generate", {}),
  set: (id) => bridge.apiGet(`quiz/sets/${id}`),
  submit: (id, answers) => bridge.apiPost(`quiz/sets/${id}/submit`, { answers }),
  regrade: (id) => bridge.apiPost(`quiz/sets/${id}/regrade`, {}),
  cards: () => bridge.apiGet("quiz/cards"),
  deleteCard: (id) => bridge.apiPost(`quiz/cards/${id}/delete`, {}),
  ask: (sid, qid) => bridge.apiPost(`quiz/sets/${sid}/ask/${qid}`, {}),
  notebook: () => bridge.apiGet("quiz/notebook"),
  summaries: () => bridge.apiGet("quiz/summaries"),
  summarize: () => bridge.apiPost("quiz/summarize", {}),
};

// ---------- 轮询后台任务 ----------
function stopPolling() {
  clearTimeout(state.pollTimer);
  state.pollTimer = null;
}

function startPolling() {
  stopPolling();
  const tick = async () => {
    let job;
    try {
      job = await api.job();
    } catch (err) {
      state.pollTimer = setTimeout(tick, 4000);
      return;
    }
    if (state.overview) state.overview.job = job;
    if (job.running) {
      updateJobBox(job);
      state.pollTimer = setTimeout(tick, 2000);
      return;
    }
    state.pollTimer = null;
    await onJobFinished(job);
  };
  state.pollTimer = setTimeout(tick, 1500);
}

async function onJobFinished(job) {
  if (job.error) toast(job.error);
  if (job.kind === "summary" && !job.error) {
    toast("总结写好了");
    if (state.view === "home") {
      state.tab = "sums";
      state.summaries = null;
      await refreshHome();
      return;
    }
  }
  if (job.kind === "generate" && !job.error && job.set_id) {
    toast(`第 ${job.set_id} 套题出好了`);
    if (state.view === "home") {
      await openSet(job.set_id);
      return;
    }
  }
  if (state.waitingFor) {
    const id = state.waitingFor;
    state.waitingFor = null;
    await openSet(id);
    return;
  }
  if (state.view === "home") await refreshHome();
}

function updateJobBox(job) {
  const box = document.getElementById("job-box");
  if (box) box.outerHTML = jobHtml(job);
  const step = document.getElementById("grade-step");
  if (step) step.textContent = job.step || "正在批改";
}

function jobHtml(job) {
  if (job && job.running) {
    const what = { grade: "批改中", summary: "总结中" }[job.kind] || "出题中";
    return `<div class="job" id="job-box"><div class="spinner"></div><div><b>${what}</b><br><span class="sub">${esc(job.step || "")}</span></div></div>`;
  }
  if (job && job.error && job.kind === "generate") {
    return `<div class="job error" id="job-box"><div>上次出题没成功：${esc(job.error)}</div></div>`;
  }
  return `<div id="job-box"></div>`;
}

// ---------- 首页 ----------
async function refreshHome() {
  try {
    state.overview = await api.overview();
  } catch (err) {
    app.innerHTML = `<p class="empty">打不开错题本：${esc(errText(err))}</p>`;
    return;
  }
  await loadTabData();
  renderHome();
  if (state.overview.job && state.overview.job.running && !state.pollTimer) startPolling();
}

function renderHome() {
  state.view = "home";
  const o = state.overview || { cards: 0, records: 0, pending: 0, notes: 0, sets: [], job: {} };
  const running = o.job && o.job.running;
  const tab = (key, name) => `<button data-tab="${key}" class="${state.tab === key ? "on" : ""}">${name}</button>`;
  app.innerHTML = `
    <section class="hero">
      ${themePickHtml()}
      <h1>kp 错题本</h1>
      <p>出题、批改、小乙的讲解都会发到 QQ 小窗</p>
      <div class="stats">
        <span class="stat"><b>${o.cards}</b>易错点</span>
        <span class="stat"><b>${o.notes || 0}</b>错题本</span>
        <span class="stat"><b>${o.records}</b>看盘记录</span>
        <span class="stat"><b>${o.pending}</b>待整理</span>
      </div>
    </section>
    <button class="big-btn" id="gen" ${running ? "disabled" : ""}>出一套新题</button>
    ${jobHtml(o.job)}
    <div class="tabs">${tab("sets", "套题")}${tab("notes", "错题本")}${tab("cards", "易错点")}${tab("sums", "总结")}</div>
    <div class="list" id="list">${listHtml()}</div>
  `;
  document.getElementById("gen").onclick = generate;
  app.querySelectorAll("[data-tab]").forEach((b) => {
    b.onclick = async () => {
      state.tab = b.dataset.tab;
      state.cards = null;
      state.notes = null;
      state.summaries = null;
      renderHome();
      await loadTabData();
      if (state.view === "home") {
        document.getElementById("list").innerHTML = listHtml();
        bindList();
      }
    };
  });
  bindList();
}

function listHtml() {
  if (state.tab === "cards") return cardsHtml(state.cards);
  if (state.tab === "notes") return notesHtml(state.notes);
  if (state.tab === "sums") return sumsHtml(state.summaries);
  return setsHtml((state.overview || {}).sets);
}

async function loadTabData() {
  try {
    if (state.tab === "cards") state.cards = (await api.cards()).cards || [];
    if (state.tab === "notes") state.notes = (await api.notebook()).notes || [];
    if (state.tab === "sums") state.summaries = await api.summaries();
  } catch (err) {
    if (state.tab === "sums") state.summaries = { charts: [], other: null, pending: 0 };
    if (state.tab === "cards") state.cards = [];
    if (state.tab === "notes") state.notes = [];
    toast(errText(err));
  }
}

// ---------- 总结过的盘 ----------
function fmtDay(sec) {
  const d = new Date(sec * 1000);
  return `${d.getMonth() + 1}月${d.getDate()}日`;
}

function mistakeHtml(m, k) {
  return `<div class="answer-box mine wrong"><span class="label">第 ${k + 1} 处</span><span class="pre">我当时：${esc(m.mine)}${m.right ? `\n正确：${esc(m.right)}` : ""}${m.why ? `\n为什么：${esc(m.why)}` : ""}</span></div>`;
}

function updateHtml(u) {
  return `<div class="update">
    <div class="update-head">${fmtTime(u.t)} 补的反馈</div>
    <div class="answer-box"><span class="label">原话</span><span class="pre">${esc(u.text)}</span></div>
    ${u.note ? `<div class="answer-box"><span class="label">这条反馈说明什么</span><span class="pre">${esc(u.note)}</span></div>` : ""}
    ${u.raw ? `<p class="sub">模型这次没分析成功，原话先记下了。</p>` : ""}
    ${(u.mistakes || []).length ? `<div class="row"><span class="label">新发现看错的地方</span></div>${u.mistakes.map(mistakeHtml).join("")}` : ""}
    ${(u.takeaways || []).length ? `<div class="answer-box"><span class="label">记住</span><span class="pre">${u.takeaways.map(esc).join("\n")}</span></div>` : ""}
  </div>`;
}

function sumItemHtml(it, open) {
  const mistakes = (it.mistakes || []).length
    ? it.mistakes.map(mistakeHtml).join("")
    : `<p class="sub">这次没有看错，或者没有表态。</p>`;
  const updates = (it.updates || []).length
    ? `<div class="row"><span class="label">后来补的反馈</span></div>${it.updates.map(updateHtml).join("")}`
    : "";
  const takeaways = (it.takeaways || []).length
    ? `<div class="answer-box"><span class="label">记住</span><span class="pre">${it.takeaways.map(esc).join("\n")}</span></div>`
    : "";
  return `<details class="sum-item" ${open ? "open" : ""}>
    <summary>${fmtTime(it.summary_created)} 的总结<span class="sub">　聊了 ${it.count} 段</span></summary>
    ${it.overview ? `<div class="answer-box"><span class="label">${it.chart ? "这张盘的看法" : "聊了什么"}</span><span class="pre">${esc(it.overview)}</span></div>` : ""}
    <div class="row"><span class="label">我错的地方</span></div>
    ${mistakes}
    ${takeaways}
    ${updates}
  </details>`;
}

function sumsHtml(data) {
  if (data === null || data === undefined) return `<p class="loading">正在打开总结……</p>`;
  const running = state.overview && state.overview.job && state.overview.job.running;
  const pending = data.pending || 0;
  const btn = `<button class="big-btn soft" id="summarize" ${pending && !running ? "" : "disabled"}>${
    pending ? `总结新的看盘记录（${pending} 条）` : "上次总结之后还没有新记录"
  }</button>`;
  const charts = data.charts || [];
  if (!charts.length && !data.other) {
    return `${btn}<p class="empty">还没有总结过。<br>私聊发“kp 总结”或者点上面的按钮，把看过的盘整理一遍。<br>之后有新的命主反馈，私聊发“kp 盘号 更新 反馈内容”就能并进去，盘号在看盘回复的开头。</p>`;
  }
  const cards = charts
    .map((g) => {
      const feedback = g.items.flatMap((it) => [
        ...(it.feedback || []),
        ...(it.updates || []).flatMap((u) => (u.feedback || []).map((f) => ({ ...f, added: u.t }))),
      ]);
      const fb = feedback.length
        ? `<div class="feedback"><span class="label">命主真实反馈</span>${feedback
            .map((f) => `<div class="fb-line"><span class="pre">${esc(f.fact)}</span>${f.added ? `<em class="fb-added">${fmtDay(f.added)}补</em>` : ""}${f.check ? `<small>${esc(f.check)}</small>` : ""}</div>`)
            .join("")}</div>`
        : "";
      return `<div class="card">
        <div class="q-head"><span class="q-no">${g.no ? `${g.no} 号盘` : "盘"}</span><span class="chip type">${esc(g.chart)}</span></div>
        <div class="sub">总结过 ${g.items.length} 次，最近聊到 ${fmtTime(g.last_t)}</div>
        ${chartHtml(g.chart, g.info)}
        ${fb}
        ${g.items.map((it, k) => sumItemHtml(it, k === 0)).join("")}
      </div>`;
    })
    .join("");
  const other = data.other
    ? `<div class="card"><div class="q-head"><span class="q-no">没带盘的问答</span></div>${data.other.items.map((it, k) => sumItemHtml(it, k === 0)).join("")}</div>`
    : "";
  return btn + cards + other;
}

async function summarize() {
  const b = document.getElementById("summarize");
  if (b) b.disabled = true;
  try {
    const res = await api.summarize();
    if (state.overview) state.overview.job = res.job;
    updateJobBox(res.job);
    toast(`开始总结 ${res.count} 条记录，写好了会在 QQ 小窗通知你`);
    startPolling();
  } catch (err) {
    toast(errText(err));
    if (b) b.disabled = false;
  }
}

function notesHtml(notes) {
  if (notes === null || notes === undefined) return `<p class="loading">正在打开错题本……</p>`;
  if (!notes.length) {
    return `<p class="empty">错题本还是空的。<br>交卷以后，在想弄明白的题下面点“问小乙”，这道题就会进错题本。</p>`;
  }
  return notes
    .map((n) => {
      const q = { type: n.type, options: n.options || [] };
      const mine = fmtAnswer(q, n.user_answer);
      const vc = verdictClass(n.verdict);
      const options = n.type === "choice" ? `<div class="row pre">${q.options.map((o, k) => `${LETTERS[k]}. ${esc(o)}`).join("\n")}</div>` : "";
      const topics = (n.card_topics || []).filter(Boolean);
      const xiaoyi = (n.xiaoyi || []).map((t) => `<div class="xiaoyi-node pre">${esc(t)}</div>`).join("");
      return `<div class="card">
        <div class="q-head">
          <span class="q-no">第 ${n.set_id} 套 第 ${n.no} 题</span>
          <span class="chip type">${TYPE_NAMES[n.type] || n.type}</span>
          ${n.verdict ? `<span class="chip ${vc}">${esc(n.verdict)}</span>` : ""}
        </div>
        <div class="sub">${fmtTime(n.set_created)} 的卷子</div>
        ${chartHtml(n.chart, n.chart_info)}
        <div class="stem pre">${esc(n.stem)}</div>
        ${options}
        <div class="answer-box mine ${vc}"><span class="label">你的答案</span><span class="pre">${mine ? esc(mine) : "没作答"}</span></div>
        <div class="answer-box"><span class="label">参考答案</span><span class="pre">${esc(fmtAnswer(q, n.answer))}</span></div>
        ${n.explanation ? `<div class="answer-box"><span class="label">解析</span><span class="pre">${esc(n.explanation)}</span></div>` : ""}
        ${topics.length ? `<div class="row"><span class="label">考点</span>${topics.map(esc).join("；")}</div>` : ""}
        <details class="xiaoyi"><summary>小乙的讲解</summary>${xiaoyi}</details>
      </div>`;
    })
    .join("");
}

function setsHtml(sets) {
  if (!sets || !sets.length) {
    return `<p class="empty">还没有题。点上面的按钮出第一套吧。</p>`;
  }
  return sets
    .map((s) => {
      let chip;
      if (s.status === "new") chip = `<span class="chip new">没做</span>`;
      else if (s.status === "grading") chip = `<span class="chip grading">批改中</span>`;
      else chip = `<span class="chip done">${fmtScore(s.score)} / ${s.total}</span>`;
      return `<button class="set-item status-${s.status}" data-set="${s.id}">
        <span><span class="title">第 ${s.id} 套</span><br><span class="sub">${fmtTime(s.created)}　${s.total} 道题</span></span>
        ${chip}
      </button>`;
    })
    .join("");
}

function cardsHtml(cards) {
  if (cards === null || cards === undefined) return `<p class="loading">正在加载易错点……</p>`;
  if (!cards.length) return `<p class="empty">还没有易错点。出一套题时会先从看盘记录里整理。</p>`;
  return cards
    .map(
      (c) => `<div class="card">
        <h3>${esc(c.topic)}</h3>
        <div class="chips">
          <span class="chip type">对话里出现 ${c.seen || 1} 次</span>
          <span class="chip ${c.quiz_wrong ? "wrong" : "gray"}">做题 对 ${c.quiz_right || 0} 错 ${c.quiz_wrong || 0}</span>
        </div>
        ${c.wrong ? `<div class="row"><span class="label">你当时</span><span class="pre">${esc(c.wrong)}</span></div>` : ""}
        ${c.right ? `<div class="row"><span class="label">正确</span><span class="pre">${esc(c.right)}</span></div>` : ""}
        ${c.basis ? `<div class="row"><span class="label">依据</span><span class="pre">${esc(c.basis)}</span></div>` : ""}
        ${c.chart ? `<div class="row"><span class="label">出自</span>${esc(c.chart)}</div>` : ""}
        <div class="card-actions"><button class="link-btn" data-del="${esc(c.id)}">这条不算，删掉</button></div>
      </div>`,
    )
    .join("");
}

function bindList() {
  app.querySelectorAll("[data-set]").forEach((b) => (b.onclick = () => openSet(Number(b.dataset.set))));
  app.querySelectorAll("[data-del]").forEach((b) => (b.onclick = () => deleteCard(b.dataset.del)));
  const sb = document.getElementById("summarize");
  if (sb) sb.onclick = summarize;
}

async function deleteCard(id) {
  const card = (state.cards || []).find((c) => c.id === id);
  if (!confirm(`删掉这条易错点？\n\n${card ? card.topic : id}\n\n删了以后不会再按它出题。`)) return;
  try {
    await api.deleteCard(id);
    state.cards = (state.cards || []).filter((c) => c.id !== id);
    if (state.overview) state.overview.cards = Math.max((state.overview.cards || 1) - 1, 0);
    toast("删掉了");
    renderHome();
  } catch (err) {
    toast(errText(err));
  }
}

async function generate() {
  const btn = document.getElementById("gen");
  if (btn) btn.disabled = true;
  try {
    const res = await api.generate();
    if (state.overview) state.overview.job = res.job;
    updateJobBox(res.job);
    toast("开始出题了，出好了会发 QQ 小窗");
    startPolling();
  } catch (err) {
    toast(errText(err));
    if (btn) btn.disabled = false;
  }
}

// ---------- 打开一套题 ----------
async function openSet(id) {
  stopPolling();
  let s;
  try {
    s = await api.set(id);
  } catch (err) {
    toast(errText(err));
    await refreshHome();
    return;
  }
  state.set = s;
  window.scrollTo(0, 0);
  if (s.status === "new") {
    state.answers = loadDraft(id);
    state.index = 0;
    renderDo();
  } else if (s.status === "grading") {
    state.waitingFor = id;
    renderGrading();
    startPolling();
  } else {
    dropDraft(id);
    renderResult();
  }
}

function backHome() {
  stopPolling();
  state.set = null;
  state.waitingFor = null;
  window.scrollTo(0, 0);
  refreshHome();
}

// ---------- 做题 ----------
function renderDo() {
  state.view = "do";
  const s = state.set;
  const qs = s.questions;
  const q = qs[state.index];
  const last = state.index === qs.length - 1;
  const pct = Math.round(((state.index + 1) / qs.length) * 100);

  let input = "";
  if (q.type === "judge") {
    const v = state.answers[q.id];
    input = `<div class="options judge">
      <button class="opt ${v === true ? "on" : ""}" data-judge="1">对</button>
      <button class="opt ${v === false ? "on" : ""}" data-judge="0">错</button>
    </div>`;
  } else if (q.type === "choice") {
    const v = state.answers[q.id];
    input = `<div class="options">${q.options
      .map(
        (o, i) =>
          `<button class="opt ${v === i ? "on" : ""}" data-choice="${i}"><span class="letter">${LETTERS[i]}</span><span class="pre">${esc(o)}</span></button>`,
      )
      .join("")}</div>`;
  } else {
    const hint = q.type === "fix" ? "指出错在哪，再写出正确的说法" : "写下你的判断和理由";
    input = `<textarea id="text" placeholder="${hint}">${esc(state.answers[q.id] || "")}</textarea>`;
  }

  const dots = qs
    .map(
      (x, i) =>
        `<button class="dot ${answered(x) ? "done" : ""} ${i === state.index ? "cur" : ""}" data-go="${i}">${i + 1}</button>`,
    )
    .join("");

  app.innerHTML = `
    <div class="topbar">
      <button class="back" id="back">返回</button>
      <span class="sub">第 ${s.id} 套　${state.index + 1} / ${qs.length}</span>
    </div>
    <div class="progress"><div style="width:${pct}%"></div></div>
    <div class="card">
      <span class="chip type">${TYPE_NAMES[q.type] || q.type}</span>
      ${chartHtml(q.chart, q.chart_info)}
      <div class="stem pre">${esc(q.stem)}</div>
      ${input}
    </div>
    <div class="dots">${dots}</div>
    <nav class="nav"><div class="nav-inner">
      <button id="prev" ${state.index === 0 ? "disabled" : ""}>上一题</button>
      ${last ? `<button class="submit" id="submit">交卷</button>` : `<button class="primary" id="next">下一题</button>`}
    </div></nav>
  `;

  document.getElementById("back").onclick = () => {
    saveDraft();
    backHome();
  };
  document.getElementById("prev").onclick = () => go(state.index - 1);
  const next = document.getElementById("next");
  if (next) next.onclick = () => go(state.index + 1);
  const submitBtn = document.getElementById("submit");
  if (submitBtn) submitBtn.onclick = submit;
  app.querySelectorAll("[data-go]").forEach((b) => (b.onclick = () => go(Number(b.dataset.go))));
  app.querySelectorAll("[data-judge]").forEach(
    (b) =>
      (b.onclick = () => {
        state.answers[q.id] = b.dataset.judge === "1";
        saveDraft();
        renderDo();
      }),
  );
  app.querySelectorAll("[data-choice]").forEach(
    (b) =>
      (b.onclick = () => {
        state.answers[q.id] = Number(b.dataset.choice);
        saveDraft();
        renderDo();
      }),
  );
  const text = document.getElementById("text");
  if (text) {
    text.oninput = () => {
      state.answers[q.id] = text.value;
      saveDraft();
      const dot = app.querySelector(`[data-go="${state.index}"]`);
      if (dot) dot.classList.toggle("done", text.value.trim() !== "");
    };
  }
}

function go(i) {
  if (i < 0 || i >= state.set.questions.length) return;
  state.index = i;
  window.scrollTo(0, 0);
  renderDo();
}

async function submit() {
  if (state.busy) return;
  const s = state.set;
  const missing = s.questions.map((q, i) => (answered(q) ? 0 : i + 1)).filter(Boolean);
  const msg = missing.length
    ? `还有 ${missing.length} 道没做（第 ${missing.join("、")} 题），没做的按错算。确定交卷？`
    : "确定交卷？交了就不能改了。";
  if (!confirm(msg)) return;

  const answers = {};
  for (const q of s.questions) {
    const v = state.answers[q.id];
    if (answered(q)) answers[q.id] = typeof v === "string" ? v.trim() : v;
  }
  state.busy = true;
  const btn = document.getElementById("submit");
  if (btn) btn.disabled = true;
  try {
    const res = await api.submit(s.id, answers);
    dropDraft(s.id);
    if (res.job && res.job.running && res.job.kind === "grade") {
      state.waitingFor = s.id;
      renderGrading(res.job.step);
      startPolling();
    } else {
      await openSet(s.id);
    }
  } catch (err) {
    toast(errText(err));
    if (btn) btn.disabled = false;
  } finally {
    state.busy = false;
  }
}

function renderGrading(step) {
  state.view = "grading";
  app.innerHTML = `
    <div class="topbar"><button class="back" id="back">返回</button><span class="sub">第 ${state.set.id} 套</span></div>
    <div class="job"><div class="spinner"></div><div><b>交卷成功</b><br><span class="sub" id="grade-step">${esc(step || "正在批改主观题")}</span></div></div>
    <p class="empty">判断题和选择题已经批好了，改错题和看盘题每道单独交给模型批。<br>全部批完会一起发 QQ 小窗通知你，可以先返回接着干别的。</p>
  `;
  document.getElementById("back").onclick = backHome;
}

// ---------- 成绩 ----------
function renderResult() {
  state.view = "result";
  const s = state.set;
  const results = s.results || {};
  const ungraded = s.questions.some((q) => (results[q.id] || {}).verdict === "未批改");
  const right = s.questions.filter((q) => (results[q.id] || {}).verdict === "对").length;

  const items = s.questions
    .map((q, i) => {
      const r = results[q.id] || {};
      const vc = verdictClass(r.verdict);
      const mine = fmtAnswer(q, (s.answers || {})[q.id]);
      const correct = fmtAnswer(q, q.answer);
      const topics = (q.card_topics || []).filter(Boolean);
      const options =
        q.type === "choice"
          ? `<div class="row pre">${q.options.map((o, k) => `${LETTERS[k]}. ${esc(o)}`).join("\n")}</div>`
          : "";
      return `<div class="card">
        <div class="q-head">
          <span class="q-no">${i + 1}</span>
          <span class="chip type">${TYPE_NAMES[q.type] || q.type}</span>
          <span class="chip ${vc}">${esc(r.verdict || "未批改")}</span>
        </div>
        ${chartHtml(q.chart, q.chart_info)}
        <div class="stem pre">${esc(q.stem)}</div>
        ${options}
        <div class="answer-box mine ${vc}"><span class="label">你的答案</span><span class="pre">${mine ? esc(mine) : "没作答"}</span></div>
        <div class="answer-box"><span class="label">参考答案</span><span class="pre">${esc(correct)}</span></div>
        ${r.comment && r.comment !== "没作答" ? `<div class="answer-box"><span class="label">批改意见</span><span class="pre">${esc(r.comment)}</span></div>` : ""}
        ${q.explanation ? `<div class="answer-box"><span class="label">解析</span><span class="pre">${esc(q.explanation)}</span></div>` : ""}
        ${topics.length ? `<div class="row"><span class="label">考点</span>${topics.map(esc).join("；")}</div>` : ""}
        <div class="card-actions">
          ${q.in_notebook ? `<span class="chip type">已进错题本</span>` : ""}
          <button class="ask-btn ${q.in_notebook ? "asked" : ""}" data-ask="${esc(q.id)}">问小乙</button>
        </div>
      </div>`;
    })
    .join("");

  app.innerHTML = `
    <div class="topbar"><button class="back" id="back">返回</button><span class="sub">第 ${s.id} 套　${fmtTime(s.created)}</span></div>
    <div class="score">
      <div class="num">${fmtScore(s.score)}</div>
      <div class="of">满分 ${s.questions.length}，全对 ${right} 道</div>
    </div>
    ${ungraded ? `<button class="big-btn teal" id="regrade">有题没批改成，重新批改</button>` : ""}
    <div class="list">${items}</div>
    <button class="big-btn" id="again">再来一套</button>
  `;
  document.getElementById("back").onclick = backHome;
  const re = document.getElementById("regrade");
  if (re) {
    re.onclick = async () => {
      re.disabled = true;
      try {
        await api.regrade(s.id);
        state.waitingFor = s.id;
        renderGrading("正在重新批改");
        startPolling();
      } catch (err) {
        toast(errText(err));
        re.disabled = false;
      }
    };
  }
  app.querySelectorAll("[data-ask]").forEach((b) => (b.onclick = () => askXiaoyi(b)));
  document.getElementById("again").onclick = async () => {
    state.set = null;
    state.tab = "sets";
    await refreshHome();
    await generate();
  };
}

async function askXiaoyi(btn) {
  const s = state.set;
  const q = s.questions.find((x) => x.id === btn.dataset.ask);
  if (!q) return;
  if (q.in_notebook) {
    toast("这道题已经进入错题本啦");
    return;
  }
  btn.disabled = true;
  try {
    const res = await api.ask(s.id, q.id);
    toast(res.message || "已经去问小乙了");
    if (res.state === "exists") {
      q.in_notebook = true;
      renderResult();
      return;
    }
    btn.textContent = "小乙在讲了";
    btn.classList.add("asked");
  } catch (err) {
    toast(errText(err));
  } finally {
    btn.disabled = false;
  }
}

// ---------- 启动 ----------
// 主题：自动（跟 AstrBot 后台走）、浅色、深色，选了记在这台设备上
const THEME_KEY = "kp-quiz-theme";
const THEMES = [["auto", "自动"], ["light", "浅色"], ["dark", "深色"]];
let themeChoice = "auto";
let hostDark = false;
try {
  themeChoice = localStorage.getItem(THEME_KEY) || "auto";
} catch (_) {
  /* 不让用本地存储就每次都用自动 */
}

function applyTheme() {
  const dark = themeChoice === "dark" || (themeChoice === "auto" && hostDark);
  document.documentElement.classList.toggle("dark", dark);
}

function themePickHtml() {
  return `<div class="theme-pick">${THEMES.map(
    ([k, name]) => `<button type="button" data-theme-pick="${k}" class="${themeChoice === k ? "on" : ""}">${name}</button>`,
  ).join("")}</div>`;
}

document.addEventListener("click", (e) => {
  const btn = e.target.closest && e.target.closest("[data-theme-pick]");
  if (!btn) return;
  themeChoice = btn.dataset.themePick;
  try {
    localStorage.setItem(THEME_KEY, themeChoice);
  } catch (_) {
    /* 存不下也照样切换，只是下次打开回到自动 */
  }
  applyTheme();
  btn.parentElement.outerHTML = themePickHtml();
});

async function boot() {
  if (!bridge) {
    app.innerHTML = `<p class="empty">这个页面要在 AstrBot 后台里打开。</p>`;
    return;
  }
  const ctx = await bridge.ready();
  hostDark = !!(ctx && ctx.isDark);
  applyTheme();
  if (typeof bridge.onContext === "function") {
    bridge.onContext((c) => {
      hostDark = !!(c && c.isDark);
      applyTheme();
    });
  }
  await refreshHome();
}

boot();
