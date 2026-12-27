/* FM超级助手 — vanilla SPA (no build step, no external deps); 球探 page is embedded via FMSuperAssistant */
(function () {
  "use strict";

  // ------------------------------------------------------------------ state
  const S = {
    token: window.__SCOUT_TOKEN__ || "",
    mode: window.__SCOUT_MODE__ || "app",
    meta: null,
    status: null,
    watchlist: null,
    wlSet: new Set(),
    compare: JSON.parse(localStorage.getItem("scout_compare") || "[]"),
    preset: localStorage.getItem("scout_preset") || "balanced",
    scope: localStorage.getItem("scout_scope") || "abs",
    teamSlots: (() => { try { const v = JSON.parse(localStorage.getItem("scout_team_slots_v2") || "null"); return Array.isArray(v) ? v.map(Number) : []; } catch (e) { return []; } })(),
    changesScope: localStorage.getItem("scout_changes_scope") || "own",
    theme: localStorage.getItem("scout_theme") || "system",
    ov: null, squad: null, xi: null, xiKey: null,
    training: { data: null, plan: null, variant: "match_sat", weekIdx: null, exportResult: null,
      live: { data: null, loading: false, error: null, team: 0, week: null, preview: null, confirm: false, result: null } },
    detailUid: null, drawerOpen: false, staffDetailUid: null,
    paletteOpen: false, paletteSel: 0, paletteItems: [],
    playerSel: null,
    renderSeq: 0,
    ui: {
      players: Object.assign({
        tab: "rank", type: "score", q: "", league: "", pos: "", role: "",
        age_min: "", age_max: "", ca_min: "", ca_max: "", pa_min: "", pa_max: "",
        value_max: "", wage_max: "", contract_max: "", gap_min: "", foot: "",
        realistic: true, affordable: false,
        pool: "active", tags: [], page: 1, sort: "", order: "", page_size: 50, leagueId: "", sortUser: false,
      }, JSON.parse(localStorage.getItem("scout_ui_players") || "{}")),
      staff: Object.assign({ view: "my", job: "coach", freeOnly: false, realistic: true, q: "", page: 1, category: "", sort: "score", order: "desc" }, JSON.parse(localStorage.getItem("scout_ui_staff") || "{}")),
      watch: { group: "全部" },
      playersLoaded: false, staffLoaded: false,
    },
  };

  // ------------------------------------------------------------------ utils
  const $ = (sel, root) => (root || document).querySelector(sel);
  const $$ = (sel, root) => Array.from((root || document).querySelectorAll(sel));
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ASSET_V = encodeURIComponent(window.__SCOUT_VERSION__ || "0");
  const logoSrc = () => `/static/logo.png?v=${ASSET_V}`;
  const n1 = (v) => (v == null ? "—" : (Math.round(Number(v) * 10) / 10).toFixed(1).replace(/\.0$/, ""));
  const int = (v) => (v == null || v === "" ? "—" : String(Math.round(Number(v))));
  const fmtMoney = (v) => {
    if (v == null || v === "") return "—";
    const n = Number(v);
    if (!isFinite(n)) return "—";
    const a = Math.abs(n);
    if (a >= 1e6) return (n / 1e6).toFixed(2).replace(/\.?0+$/, "") + "M";
    if (a >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K";
    return String(Math.round(n));
  };
  const star5 = (v, color) => {
    if (v == null || isNaN(Number(v))) return "—";
    const val = Math.max(0, Math.min(5, Number(v)));
    const pct = ((val / 5) * 100).toFixed(1);
    return `<span class="star5"${color ? ` style="--starc:${color}"` : ""} title="${val.toFixed(1)} / 5 星"><span class="s5bg">★★★★★</span><span class="s5fg" style="width:${pct}%">★★★★★</span></span>`;
  };
  const starsHtml = (v, color) => star5(v, color);
  const imgUrl = (kind, uid) => `/api/img/${kind}/${uid}?token=${encodeURIComponent(S.token)}`;
  const avatarHtml = (uid, name, group, cls) => {
    const fb = esc(String(name || "?").trim().slice(0, 1) || "?");
    const g = String(group || "").toLowerCase();
    return `<span class="ava ${g} ${cls || ""}"><span class="ava-fb">${fb}</span>${uid ? `<img loading="lazy" src="${imgUrl("face", uid)}" alt="" onerror="this.style.display='none'">` : ""}</span>`;
  };
  const crestHtml = (uid, name) => {
    const fb = esc(String(name || "?").trim().slice(0, 1) || "?");
    if (!uid) return `<span class="crest-fallback">${fb}</span>`;
    return `<img class="crest-img" src="${imgUrl("club", uid)}" alt="" loading="lazy" onerror="this.style.display='none';this.nextElementSibling.style.display='grid'"><span class="crest-fallback" style="display:none">${fb}</span>`;
  };
  const deltaSpan = (d) => (d == null || d === 0 ? "" : `<span class="${d > 0 ? "delta-up" : "delta-down"}">${d > 0 ? "+" + d : d}</span>`);
  const posZh = (code) => (code && S.meta && S.meta.positions[code]) || code || "—";
  const groupZh = (g) => (S.meta && S.meta.pos_group_zh[g]) || g || "";
  const tagPill = (t) => {
    const cls = ["顶级新星", "高潜新秀", "成长型"].includes(t) ? "purple"
      : ["顶级即战力", "即战力", "同级顶尖", "高性价比"].includes(t) ? "blue"
        : ["伤病隐患", "伤缺中"].includes(t) ? "red"
          : ["合同年", "到期在即", "自由身", "赛季高光"].includes(t) ? "orange"
            : ["精神属性突出", "体能充沛", "大心脏", "速度型", "制空优势", "组织核心", "定位球专长", "多面手", "双足均衡"].includes(t) ? "green"
              : ["本队青训"].includes(t) ? "blue"
                : ["本国青训"].includes(t) ? "green" : "plain";
    return `<span class="pill ${cls}">${esc(t)}</span>`;
  };
  const tagsHtml = (tags, max) => (tags || []).slice(0, max || 99).map(tagPill).join("") + ((tags || []).length > (max || 99) ? `<span class="pill plain">+${tags.length - (max || 99)}</span>` : "");
  const presetLabel = (p) => { const x = S.meta && S.meta.presets.find((q) => q.key === p); return x ? x.label : p; };
  const toast = (msg, ms) => {
    let el = $("#toast");
    if (!el) { el = document.createElement("div"); el.id = "toast"; el.className = "toast"; document.body.appendChild(el); }
    el.textContent = msg; el.classList.add("show");
    clearTimeout(el._t); el._t = setTimeout(() => el.classList.remove("show"), ms || 2200);
  };
  const debounce = (fn, ms) => { let t; return (...a) => { clearTimeout(t); t = setTimeout(() => fn(...a), ms); }; };
  const saveUi = () => {
    try {
      localStorage.setItem("scout_ui_players", JSON.stringify(S.ui.players));
      localStorage.setItem("scout_ui_staff", JSON.stringify(S.ui.staff));
      localStorage.setItem("scout_compare", JSON.stringify(S.compare));
      localStorage.setItem("scout_preset", S.preset);
      localStorage.setItem("scout_scope", S.scope);
    } catch (e) {}
  };

  // ------------------------------------------------------------------ radar chart (0–20 attribute averages)
  const RADAR_PLAYER = [
    { label: "进攻", keys: ["finishing", "off_the_ball", "long_shots", "composure", "dribbling"] },
    { label: "技术", keys: ["technique", "first_touch", "dribbling", "crossing", "passing"] },
    { label: "控球", keys: ["first_touch", "composure", "balance", "technique"] },
    { label: "视野", keys: ["vision", "passing", "decisions", "flair"] },
    { label: "速度", keys: ["pace", "acceleration"] },
    { label: "身体", keys: ["strength", "stamina", "jumping_reach", "natural_fitness", "agility"] },
    { label: "精神", keys: ["determination", "work_rate", "teamwork", "leadership", "bravery"] },
    { label: "防守", keys: ["tackling", "marking", "positioning", "concentration", "heading"] },
  ];
  const RADAR_GK = [
    { label: "扑救", keys: ["reflexes", "handling", "one_on_ones"] },
    { label: "制空", keys: ["aerial_reach", "jumping_reach", "command_of_area"] },
    { label: "出球", keys: ["kicking", "throwing", "passing"] },
    { label: "意识", keys: ["positioning", "anticipation", "concentration", "decisions"] },
    { label: "精神", keys: ["determination", "work_rate", "leadership", "bravery", "composure"] },
    { label: "速度", keys: ["agility", "acceleration"] },
    { label: "身体", keys: ["strength", "natural_fitness", "balance"] },
    { label: "沟通", keys: ["communication", "teamwork"] },
  ];
  const RADAR_STAFF = [
    { label: "战术", keys: ["tactical_knowledge", "tactical", "set_pieces"] },
    { label: "训练", keys: ["attacking", "defending", "fitness", "possession", "technical"] },
    { label: "识人", keys: ["judging_player_ability", "judging_player_potential", "judging_staff_ability"] },
    { label: "管理", keys: ["people_management", "motivating", "authority", "determination"] },
    { label: "青训", keys: ["working_with_youngsters", "adaptability"] },
    { label: "分析", keys: ["analysing_data"] },
    { label: "医疗", keys: ["physiotherapy", "sports_science"] },
    { label: "谈判", keys: ["negotiating"] },
  ];
  function radarValues(attrs, axes) {
    return axes.map((ax) => {
      const vals = ax.keys.map((k) => attrs[k]).filter((v) => v != null && v !== "" && !isNaN(Number(v))).map(Number);
      return vals.length ? vals.reduce((s, v) => s + v, 0) / vals.length : 0;
    });
  }
  function radarSvg(axes, attrs, title) {
    const values = radarValues(attrs || {}, axes);
    const labels = axes.map((a) => a.label);
    const W = 360, H = 268, cx = 180, cy = 132, R = 88, max = 20;
    const n = labels.length;
    const ang = (i) => (-Math.PI / 2) + (i * 2 * Math.PI) / n;
    const pt = (i, r) => [cx + Math.cos(ang(i)) * r, cy + Math.sin(ang(i)) * r];
    let rings = "", spokes = "", texts = "";
    [0.25, 0.5, 0.75, 1].forEach((f) => {
      const pts = labels.map((_, i) => pt(i, R * f).map((x) => x.toFixed(1)).join(",")).join(" ");
      rings += `<polygon points="${pts}" class="rd-ring"/>`;
    });
    labels.forEach((_, i) => { const p = pt(i, R); spokes += `<line x1="${cx}" y1="${cy}" x2="${p[0].toFixed(1)}" y2="${p[1].toFixed(1)}" class="rd-spoke"/>`; });
    const vpts = values.map((v, i) => pt(i, R * Math.max(0.05, Math.min(1, (Number(v) || 0) / max))));
    const poly = vpts.map((p) => p.map((x) => x.toFixed(1)).join(",")).join(" ");
    const dots = vpts.map((p) => `<circle cx="${p[0].toFixed(1)}" cy="${p[1].toFixed(1)}" r="3.4" class="rd-dot"/>`).join("");
    labels.forEach((lb, i) => {
      const p = pt(i, R + 24);
      const cos = Math.cos(ang(i)), sin = Math.sin(ang(i));
      const anchor = Math.abs(cos) < 0.35 ? "middle" : (cos > 0 ? "start" : "end");
      const dy = sin < -0.5 ? -6 : (sin > 0.5 ? 14 : 4);
      const val = Math.round(Number(values[i]) || 0);
      texts += `<text x="${p[0].toFixed(1)}" y="${(p[1] + dy).toFixed(1)}" text-anchor="${anchor}" class="rd-lb"><tspan class="rd-name">${esc(lb)}</tspan><tspan class="rd-val" dx="4">${val}</tspan></text>`;
    });
    return `<svg class="radar" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title || "能力雷达")}">${rings}${spokes}<polygon points="${poly}" class="rd-area"/>${dots}${texts}</svg>`;
  }

  async function api(path, opts) {
    opts = opts || {};
    const url = new URL("/api" + path, location.origin);
    if (opts.params) for (const [k, v] of Object.entries(opts.params)) if (v !== undefined && v !== null && v !== "") url.searchParams.set(k, v);
    const headers = { "X-Scout-Token": S.token };
    let body;
    if (opts.body !== undefined) { headers["Content-Type"] = "application/json"; body = JSON.stringify(opts.body); }
    const res = await fetch(url, { method: opts.method || (opts.body !== undefined ? "POST" : "GET"), headers, body });
    let data = null;
    try { data = await res.json(); } catch (e) {}
    if (!res.ok || (data && data.error)) throw new Error((data && data.error) || ("HTTP " + res.status));
    return data;
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(() => toast("已复制：" + text.slice(0, 40))).catch(() => fallbackCopy(text));
    } else fallbackCopy(text);
  }
  function fallbackCopy(text) {
    const ta = document.createElement("textarea"); ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0"; document.body.appendChild(ta);
    ta.select(); try { document.execCommand("copy"); toast("已复制：" + text.slice(0, 40)); } catch (e) { toast("复制失败"); }
    document.body.removeChild(ta);
  }

  // ------------------------------------------------------------------ theme
  function applyTheme() {
    let t = S.theme;
    if (t === "system") t = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
    document.documentElement.setAttribute("data-theme", t);
  }

  // ------------------------------------------------------------------ routing
  function parseHash() {
    let h = location.hash.slice(1) || "/overview";
    if (!h.startsWith("/")) h = "/" + h;
    const [path, qs] = h.split("?");
    const params = {};
    new URLSearchParams(qs || "").forEach((v, k) => { params[k] = v; });
    let name = path.replace(/^\//, "") || "overview";
    if (S.mode === "ranking") name = "players";
    return { path: name, params };
  }
  function go(hash) { if (location.hash === hash) render(); else location.hash = hash; }

  const NAV = [
    { id: "overview", label: "概览", icon: "M3 10.5 12 3l9 7.5V21H3z", hash: "#/overview", title: "我的球队" },
    { id: "assistant", label: "球探", icon: "M11 3l1.8 4.4L17.2 9.2l-4.4 1.8L11 15.4l-1.8-4.4L4.8 9.2l4.4-1.8zM18 14.5l.9 2.2 2.2.9-2.2.9-.9 2.2-.9-2.2-2.2-.9 2.2-.9z", hash: "#/assistant", title: "球探" },
    { id: "training", label: "训练", icon: "M6 8v8M18 8v8M3 10v4M21 10v4M6 12h12", hash: "#/training", title: "训练" },
    { id: "players", label: "球员", icon: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8Zm-7 7c1-3.5 4-5 7-5s6 1.5 7 5", hash: "#/players", title: "球员" },
    { id: "staff", label: "职员", icon: "M4 6h16v12H4zM8 10h8M8 14h5", hash: "#/staff", title: "职员" },
    { id: "watchlist", label: "关注名单", icon: "M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z", hash: "#/watchlist", title: "关注名单" },
    { id: "settings", label: "设置", icon: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Zm8-3-1.8-.6-.4-1 1-1.6-1.4-1.4-1.6 1-1-.4L14 6h-2l-.6 1.8-1 .4-1.6-1L7.4 8.6l1 1.6-.4 1L6 12l1.8.6.4 1-1 1.6 1.4 1.4 1.6-1 1 .4L12 18h2l.6-1.8 1-.4 1.6 1 1.4-1.4-1-1.6.4-1z", hash: "#/settings", title: "设置" },
  ];

  // ------------------------------------------------------------------ chrome
  function iconSvg(d) { return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${d}"/></svg>`; }

  function chromeHtml(route) {
    const st = S.status || {};
    const isRank = S.mode === "ranking";
    const navHtml = NAV.map((n) => `<button class="nav-item ${route.path === n.id || (route.path === "compare" && n.id === "watchlist") ? "active" : ""}" data-act="go" data-hash="${n.hash}">
      ${iconSvg(n.icon)}<span class="lbl">${n.label}</span>${n.id === "watchlist" && S.wlSet.size ? `<span class="badge">${S.wlSet.size}</span>` : ""}</button>`).join("");
    const side = isRank ? "" : `<aside class="sidebar">
      <div class="brand"><div class="logo"><img src="${logoSrc()}" alt="FM超级助手"></div><div class="name">FM超级助手</div><div class="ver">v${esc((S.meta && S.meta.app_version) || "")}</div></div>
      <div class="nav">${navHtml}</div>
      <div class="nav-section">当前存档</div>
      <div class="side-foot">
        <b>${esc(st.save_name || "—")}</b><br>
        游戏日期 ${esc(st.game_date || "—")}<br>
        球员 ${st.n_players_active || 0} · 职员 ${st.n_staff || 0}
      </div>
      <div class="spacer"></div>
      <div class="side-foot">本地离线运行<br>读取本机存档数据</div>
    </aside>`;
    return `${side}<div class="main"><div class="topbar" id="topbar">${topbarInner(route)}</div><div class="view" id="view"><div class="empty">加载中…</div></div></div>`;
  }

  function topbarInner(route) {
    const st = S.status || {};
    const r = st.refresh || {};
    const nav = NAV.find((n) => n.id === route.path);
    const title = S.mode === "ranking" ? "球员排行" : (route.path === "compare" ? "球员对比" : (nav ? nav.title : "FM超级助手"));
    const running = r.running;
    const modeLabel = { month: "按游戏月刷新", always: "每次存档刷新", manual: "仅手动刷新" }[st.refresh_mode] || "";
    const pending = st.pending_new_save;
    let banner = "";
    if (pending && !running) banner = `<span class="pill orange" title="检测到较新存档但未重算">新存档 ${esc((pending.game_date || "").slice(5))} · 未重算</span>`;
    const compareN = S.compare.length;
    const canCollapse = !!(st.overlay && st.overlay.enabled) && S.mode !== "ranking";
    const prog = running ? `<div class="progress-line"><div class="bar" style="width:${Math.max(3, r.pct || 0)}%"></div></div>` : "";
    return `
      <div class="page-title">${esc(title)}</div>
      <div class="meta"><span>${esc(st.save_name || "")}</span><span class="dot"></span><span>游戏日期 ${esc(st.game_date || "—")}</span><span class="dot"></span><span>数据 ${esc((st.data_updated_at || "").replace("T", " ").slice(5, 16))}</span>${pending && !running ? `<span class="dot"></span>${banner}` : ""}</div>
      <div class="grow"></div>
      <div class="right">
        ${compareN ? `<button class="btn sm" data-act="go" data-hash="#/compare">对比 ${compareN}</button>` : ""}
        <button class="btn sm" data-act="palette" title="搜索 / 命令 (⌘K)">${iconSvg("M10.5 18a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15Zm5.5-1.5 4.5 4.5")}<span class="muted">⌘K</span></button>
        <button class="btn icon" data-act="theme" title="切换主题">${iconSvg("M12 3v2m0 14v2M3 12h2m14 0h2M5.6 5.6l1.4 1.4m10 10 1.4 1.4m0-12.8-1.4 1.4m-10 10L5.6 18.4M12 8a4 4 0 1 0 0 8 4 4 0 0 0 0-8Z")}</button>
        <button class="btn primary" data-act="refresh" ${running ? "disabled" : ""} title="立即完整刷新（忽略月份节流）">${running ? `<span class="spin"></span>${esc(r.stage || "刷新中")} ${r.pct || 0}%` : `${iconSvg("M20 11a8 8 0 1 0-2.3 6.3M20 4v7h-7")}刷新`}</button>
        ${canCollapse ? `<button class="btn sm" data-act="collapse" id="btn-collapse" title="收起为悬浮球（隐藏窗口，后台继续运行）">${iconSvg("M4 5h16v14H4zM15.2 14.2a1.8 1.8 0 1 0 3.6 0 1.8 1.8 0 0 0-3.6 0Z")}<span>收起为悬浮球</span></button>` : ""}
      </div>${prog}`;
  }

  function updateTopbar() {
    const tb = $("#topbar"); if (!tb) return;
    tb.innerHTML = topbarInner(parseHash());
  }

  function renderLoading() {
    document.body.classList.remove("mode-assistant");
    const st = S.status || {};
    const r = st.refresh || {};
    const pct = r.pct || 0;
    const err = r.error;
    $("#app").innerHTML = `<div class="loading-screen"><div class="box">
      <div class="ring"><img src="${logoSrc()}" alt=""></div>
      <h1>FM超级助手</h1>
      <p>${err ? "解析失败" : (r.running ? (esc(r.stage || "正在解析存档") + "…") : "准备解析存档…")}</p>
      ${err ? `<div class="banner warn" style="justify-content:center">${esc(err)}</div>
        <button class="btn primary" data-act="refresh">重试</button>` : `<div class="pl-track"><i style="width:${pct}%"></i></div>
        <p class="small muted" style="margin-top:16px">读取存档 → 解析球员 / 职员 / 战术 / 财务 → 生成快照（首次约 25–35 秒）</p>`}
      ${!err ? `<p class="small muted" style="margin-top:16px">后续启动直接读取本地快照（约 2 秒）。</p>` : ""}
    </div></div>`;
  }

  // ------------------------------------------------------------------ render dispatcher
  async function render() {
    const route = parseHash();
    if (!S.status) return;
    if (!S.status.has_data) { renderLoading(); return; }
    if (window.FMSuperAssistant && window.FMSuperAssistant.isMounted && window.FMSuperAssistant.isMounted()) window.FMSuperAssistant.unmount();
    if (!S.meta) { try { S.meta = await api("/meta"); } catch (e) { toast(e.message); return; } }
    if (!S.watchlist) { try { S.watchlist = await api("/watchlist"); syncWlSet(); } catch (e) {} }
    const seq = ++S.renderSeq;
    const prevView = $("#view");
    const samePath = S.lastPath === route.path;
    const keepScroll = samePath && prevView ? prevView.scrollTop : 0;
    S.lastPath = route.path;
    document.body.classList.toggle("mode-ranking", S.mode === "ranking");
    document.body.classList.toggle("mode-assistant", S.mode !== "ranking" && route.path === "assistant");
    $("#app").innerHTML = chromeHtml(route);
    const viewEl = $("#view");
    try {
      if (route.path === "overview") await viewOverview(viewEl, route.params, seq);
      else if (route.path === "assistant") await viewAssistant(viewEl, route.params, seq);
      else if (route.path === "training") await viewTraining(viewEl, route.params, seq);
      else if (route.path === "players") await viewPlayers(viewEl, route.params, seq);
      else if (route.path === "staff") await viewStaff(viewEl, route.params, seq);
      else if (route.path === "watchlist") await viewWatchlist(viewEl, route.params, seq);
      else if (route.path === "compare") await viewCompare(viewEl, route.params, seq);
      else if (route.path === "settings") await viewSettings(viewEl, route.params, seq);
      else await viewOverview(viewEl, {}, seq);
      if (seq === S.renderSeq && keepScroll) viewEl.scrollTop = keepScroll;
    } catch (e) {
      if (seq === S.renderSeq) viewEl.innerHTML = `<div class="empty"><div class="big">⚠︎</div>${esc(e.message || e)}</div>`;
    }
  }
  function setView(seq, html) { if (seq !== S.renderSeq) return false; const v = $("#view"); if (v) v.innerHTML = html; return true; }

  async function viewAssistant(el, params, seq) {
    if (seq !== S.renderSeq) return;
    el.innerHTML = `<div id="sa-root" class="sa-root"></div>`;
    const host = document.getElementById("sa-root");
    if (!window.FMSuperAssistant) { el.innerHTML = `<div class="empty"><div class="big">⚠︎</div>球探模块未加载</div>`; return; }
    await window.FMSuperAssistant.mount(host, params || {});
  }

  function syncWlSet() {
    S.wlSet = new Set();
    if (S.watchlist && S.watchlist.items) for (const it of S.watchlist.items) S.wlSet.add(String(it.uid));
  }
  function isWatched(uid) { return S.wlSet.has(String(uid)); }

  async function refreshWatchlist() {
    try { S.watchlist = await api("/watchlist"); syncWlSet(); } catch (e) {}
  }
  async function toggleWatch(uid, type, extra) {
    if (isWatched(uid)) {
      const r = await api("/watchlist", { method: "POST", body: { action: "remove", uid } });
      S.watchlist = r.watchlist; syncWlSet(); toast("已移出关注名单");
    } else {
      const r = await api("/watchlist", { method: "POST", body: Object.assign({ action: "add", uid, type: type || "player", group: "默认" }, extra || {}) });
      S.watchlist = r.watchlist; syncWlSet(); toast("已加入关注名单");
    }
    updateTopbar();
    // refresh star icons in current DOM
    $$(`[data-act="watch"][data-uid="${uid}"]`).forEach((b) => { b.classList.toggle("on", isWatched(uid)); });
  }
  function addCompare(uid) {
    if (S.compare.includes(uid)) { toast("已在对比列表"); return; }
    if (S.compare.length >= 4) { toast("最多对比 4 人"); return; }
    S.compare.push(uid); saveUi(); toast("已加入对比（" + S.compare.length + "/4）"); updateTopbar();
  }

  // ------------------------------------------------------------------ shared table builders
  function presetScoreCell(r) {
    return `<div class="flex"><b>${n1(r.score)}</b><span class="bar-mini"><i style="width:${Math.max(0, Math.min(100, r.score || 0))}%"></i></span></div>`;
  }
  function realismCell(r) {
    if (r.own_club) return `<span class="pill blue" title="当前执教俱乐部球员">本队</span>`;
    if (r.realistic) return `<span class="pill green" title="身价与周薪在本队预算内，俱乐部与球员声望在可及范围">可签</span>`;
    const reasons = (r.unrealistic_reasons || []).filter(Boolean);
    const why = reasons.join(" · ") || "超出范围";
    const cls = reasons.some((x) => x.includes("声望")) ? "orange" : "red";
    return `<span class="pill ${cls}" title="${esc(why)}">${esc(reasons[0] || "超出范围")}</span>`;
  }
  function rowActions(r, type) {
    return `<div class="row-actions">
      <button class="iconbtn ${isWatched(r.uid) ? "on" : ""}" data-act="watch" data-uid="${r.uid}" data-type="${type || "player"}" title="关注/取消关注">${iconSvg("M12 3l2.7 5.6 6.1.9-4.4 4.3 1 6.1L12 17l-5.4 2.9 1-6.1L3.2 9.5l6.1-.9z")}</button>
      ${type === "staff" ? "" : `<button class="iconbtn" data-act="compare" data-uid="${r.uid}" title="加入对比">${iconSvg("M4 6h7v12H4zM13 6h7v12h-7z")}</button>`}
      <button class="iconbtn" data-act="copy" data-kind="${type || "player"}" data-uid="${r.uid}" title="复制姓名">${iconSvg("M9 9h10v10H9zM5 15V5h10")}</button>
    </div>`;
  }
  function playerTableHtml(rows, opts) {
    opts = opts || {};
    const cols = opts.cols || ["rank", "name", "pos", "age", "ca", "score", "stars", "role", "tags", "value", "wage", "contract", "act"];
    const sortable = opts.sortable || {};
    const th = (key, label, cls) => {
      let arr = "";
      if (sortable[key]) {
        if (opts.sort === key) arr = `<span class="arr">${opts.order === "asc" ? "▲" : "▼"}</span>`;
        return `<th class="${cls || ""} sortable" data-sort="${key}">${label}${arr}</th>`;
      }
      return `<th class="${cls || ""}">${label}</th>`;
    };
    const head = `<tr>
      ${cols.includes("rank") ? `<th class="num">#</th>` : ""}
      ${cols.includes("name") ? th("name", "球员", "sticky-name") : ""}
      ${cols.includes("club") ? `<th>俱乐部</th>` : ""}
      ${cols.includes("realism") ? `<th title="与本队预算、周薪空间和声望匹配">可签</th>` : ""}
      ${cols.includes("pos") ? `<th>位置</th>` : ""}
      ${cols.includes("nation") ? `<th>国籍</th>` : ""}
      ${cols.includes("age") ? th("age", "年龄", "num") : ""}
      ${cols.includes("ca") ? th("ca", "CA", "num") : ""}
      ${cols.includes("ca") ? th("pa", "PA", "num") : ""}
      ${cols.includes("score") ? th("score", (opts.presetLabel || "推荐"), "num") : ""}
      ${cols.includes("stars") ? `<th>即战力★ / 潜力★ / 推荐★</th>` : ""}
      ${cols.includes("role") ? th("role", "最佳角色", "") : ""}
      ${cols.includes("tags") ? `<th>标签</th>` : ""}
      ${cols.includes("value") ? th("value", "身价", "num") : ""}
      ${cols.includes("wage") ? th("wage", "周薪", "num") : ""}
      ${cols.includes("contract") ? th("contract", "合同", "num") : ""}
      ${cols.includes("act") ? `<th></th>` : ""}
    </tr>`;
    const body = rows.map((r, i) => {
      const rank = opts.offset != null ? opts.offset + i + 1 : i + 1;
      return `<tr data-player="${r.uid}" class="${S.playerSel === r.uid ? "selected" : ""}">
        ${cols.includes("rank") ? `<td class="num rank-num">${rank}</td>` : ""}
        ${cols.includes("name") ? `<td class="name sticky-name"><div class="name-cell">${avatarHtml(r.uid, r.name || r.name_en, r.pos_group)}<div class="name-txt"><div>${esc(r.name)} ${r.injured ? '<span class="dot-warn" title="伤缺中"></span>' : ""}</div><div class="sub">${esc(r.name_en || "")}${r.loan_out ? ` · <span class="pill orange pill-loan">外租</span>${esc(r.club || "")}${r.loan_end ? " · 至 " + esc(r.loan_end) : ""}` : (r.loan_in ? ' · <span class="pill orange pill-loan">租入</span>' : "")}</div></div></div></td>` : ""}
        ${cols.includes("club") ? `<td><div class="club-cell">${r.club_uid ? crestHtml(r.club_uid, r.club) : ""}<span>${esc(r.club || "自由身")}</span></div><div class="sub">${esc(r.league || "")}${r.own_club ? "" : ` ${realismCell(r)}`}</div></td>` : ""}
        ${cols.includes("realism") ? `<td>${realismCell(r)}</td>` : ""}
        ${cols.includes("pos") ? `<td><span class="pill plain">${esc(r.pos_zh)}</span></td>` : ""}
        ${cols.includes("nation") ? `<td class="nation-cell">${esc(r.nation || "—")}${(r.second_nations && r.second_nations.length) ? `<span class="nat2"> · ${esc(r.second_nations.join("、"))}</span>` : ""}</td>` : ""}
        ${cols.includes("age") ? `<td class="num">${r.age}</td>` : ""}
        ${cols.includes("ca") ? `<td class="num ca-cell">${r.ca == null ? "—" : r.ca}${r.dca ? ` ${deltaSpan(r.dca)}` : ""}</td><td class="num pa-cell">${r.pa == null ? "—" : r.pa}${r.dpa ? ` ${deltaSpan(r.dpa)}` : ""}</td>` : ""}
        ${cols.includes("score") ? `<td class="num">${presetScoreCell(r)}</td>` : ""}
        ${cols.includes("stars") ? `<td>${starsHtml(r.stars.ready, "var(--orange)")} ${starsHtml(r.stars.potential, "var(--purple)")} ${starsHtml(r.stars.rec, "var(--accent)")}</td>` : ""}
        ${cols.includes("role") ? `<td><div>${esc(r.role)}</div><div class="sub">${n1(r.role_score)}</div></td>` : ""}
        ${cols.includes("tags") ? `<td class="tags">${tagsHtml(r.tags, opts.tagMax || 4)}</td>` : ""}
        ${cols.includes("value") ? `<td class="num">${r.value == null ? '<span class="muted2">未知</span>' : fmtMoney(r.value)}</td>` : ""}
        ${cols.includes("wage") ? `<td class="num">${r.wage == null ? "—" : fmtMoney(r.wage)}</td>` : ""}
        ${cols.includes("contract") ? `<td class="num">${r.contract_years == null ? "—" : (r.contract_years <= 1 ? `<span class="pill orange">${r.contract_years.toFixed(1)}年</span>` : r.contract_years.toFixed(1) + "年")}</td>` : ""}
        ${cols.includes("act") ? `<td>${rowActions(r, "player")}</td>` : ""}
      </tr>`;
    }).join("");
    return `<div class="table-wrap"><table class="tb ${opts.compact ? "compact" : ""}"><thead>${head}</thead><tbody>${rows.length ? body : `<tr><td colspan="20"><div class="empty">调整筛选条件以查看结果</div></td></tr>`}</tbody></table></div>`;
  }
  function staffTableHtml(rows, opts) {
    opts = opts || {};
    const showCurrent = opts.showCurrent;
    const body = rows.map((r, i) => `<tr data-staff="${r.uid}" data-job="${esc(r.score_job || r.job || "")}">
      ${opts.rank ? `<td class="num rank-num">${r.rank || (i + 1)}</td>` : ""}
      <td class="name sticky-name"><div class="name-cell">${avatarHtml(r.uid, r.name || r.name_en, "mid")}<div class="name-txt"><div>${esc(r.name)}${r.free_agent ? ' <span class="pill green">自由身</span>' : ""}</div><div class="sub">${esc(r.name_en || "")}</div></div></div></td>
      <td><div>${esc(r.job_label || "—")}</div><div class="sub">${esc(r.job_category || "")}</div></td>
      ${showCurrent ? `<td><div>${esc(r.club_short || r.club || "自由身")}</div><div class="sub">${esc(r.current_job_label || "")}</div></td>` : ""}
      <td class="num"><div class="flex"><b>${n1(r.score)}</b><span class="bar-mini"><i style="width:${Math.max(0, Math.min(100, r.score || 0))}%"></i></span></div></td>
      <td>${starsHtml(r.stars, "var(--orange)")}</td>
      <td class="num">${r.game_rating_valid === false && r.game_rating != null ? `<span class="muted2" title="存档 job_ratings 为 ${r.game_rating}（占位/未评定），不计入综合分">未评定</span>` : (r.game_rating == null ? "—" : r.game_rating + "/20")}</td>
      <td class="num">${r.custom_score == null ? "—" : n1(r.custom_score)}</td>
      <td class="num">${r.age}</td>
      <td class="num">${r.wage == null ? "—" : fmtMoney(r.wage)}</td>
      <td class="tags">${tagsHtml(r.tags, 3)}</td>
      <td>${rowActions({ uid: r.uid, name: r.name }, "staff")}</td>
    </tr>`).join("");
    return `<div class="table-wrap"><table class="tb"><thead><tr>
      ${opts.rank ? `<th class="num">#</th>` : ""}
      <th class="sticky-name">职员</th><th>当前岗位</th>${showCurrent ? "<th>现俱乐部 / 现岗位</th>" : ""}
      <th class="num">综合</th><th>星级</th><th class="num">游戏评级</th><th class="num">岗位适配</th><th class="num">年龄</th><th class="num">周薪</th><th>标签</th><th></th>
    </tr></thead><tbody>${rows.length ? body : `<tr><td colspan="12"><div class="empty">调整筛选条件以查看结果</div></td></tr>`}</tbody></table></div>`;
  }
  function pagerHtml(page, pageSize, total) {
    const pages = Math.max(1, Math.ceil(total / pageSize));
    return `<div class="pager">
      <span>共 ${total} 条 · 第 ${page}/${pages} 页</span>
      <button class="btn sm" data-page="${page - 1}" ${page <= 1 ? "disabled" : ""}>上一页</button>
      <button class="btn sm" data-page="${page + 1}" ${page >= pages ? "disabled" : ""}>下一页</button>
      <select class="input" data-pagesize style="height:26px;font-size:12px">${[25, 50, 100].map((n) => `<option value="${n}" ${n === pageSize ? "selected" : ""}>${n}/页</option>`).join("")}</select>
    </div>`;
  }

  // ------------------------------------------------------------------ overview
  async function viewOverview(el, params, seq) {
    const q = { preset: S.preset, star_scope: S.scope };
    if (S.teamSlots && S.teamSlots.length) q.team_slots = S.teamSlots.join(",");
    const clubParam = params.club ? { club: params.club } : {};
    const [ovRaw, sqRaw] = await Promise.all([api("/overview", { params: { ...q, ...clubParam } }), api("/squad", { params: { ...q, ...clubParam } })]);
    if (seq !== S.renderSeq) return;
    let ov = ovRaw, sq = sqRaw;
    if (ov.team_slots) {
      S.teamSlots = ov.team_slots.slice();
      try { localStorage.setItem("scout_team_slots_v2", JSON.stringify(S.teamSlots)); } catch (e) {}
    }
    S.ov = ov; S.squad = sq;
    if (!ov.has_club) { el.innerHTML = `<div class="empty">未识别到执教俱乐部</div>`; return; }
    const c = ov.club, sm = sq.summary, presets = S.meta.presets;
    const presetSeg = `<div class="seg" data-preset-seg>${presets.map((p) => `<button class="${p.key === S.preset ? "active" : ""}" data-preset="${p.key}" title="${esc(p.desc)}">${esc(p.label)}</button>`).join("")}</div>`;
    const scopeSeg = `<div class="seg" data-scope-seg><button class="${S.scope === "abs" ? "active" : ""}" data-scope="abs">绝对星级</button><button class="${S.scope === "league" ? "active" : ""}" data-scope="league">联赛内星级</button></div>`;

    const buildCardsHtml = (data) => (data.cards || []).map((k, i) => `<div class="kcard kind-${esc(k.kind || "")}" data-card="${i}" data-action="${esc(JSON.stringify(k.action || null))}">
      <div class="k-title">${esc(k.title)}</div><div class="k-value">${esc(k.value)}</div><div class="k-sub">${esc(k.sub)}</div></div>`).join("");
    const cards = buildCardsHtml(ov);
    const ADV_LABEL = { high: "优先", medium: "建议", low: "关注", ok: "正常" };
    const advItem = (a) => `<div class="adv-item lvl-${esc(a.level)}" data-adv='${esc(JSON.stringify(a.action || null))}'>
        <span class="adv-tag">${esc(a.tag || "")}</span>
        <div class="adv-body"><div class="adv-title">${esc(a.title)}</div><div class="adv-detail">${esc(a.detail || "")}</div></div>
        ${a.metric && a.metric !== "OK" ? `<span class="adv-metric">${esc(a.metric)}</span>` : ""}
        ${a.cta ? `<span class="adv-cta">${esc(a.cta)} →</span>` : ""}
      </div>`;
    const buildAdviceHtml = (data) => {
      const advice = data.advice || [];
      if (!advice.length) return "";
      const p = advice[0], rest = advice.slice(1);
      return `<div class="focus-panel" id="ov-focus">
        <div class="focus-head"><span class="focus-kicker">本期重点</span><span class="focus-sub">按处理优先级排序</span></div>
        <div class="focus-grid">
          <div class="adv-main lvl-${esc(p.level)}" data-adv='${esc(JSON.stringify(p.action || null))}'>
            <div class="adv-main-top"><span class="adv-tag">${esc(p.tag || "")}</span><span class="adv-level">${ADV_LABEL[p.level] || ""}</span></div>
            <div class="adv-main-title">${esc(p.title)}</div>
            <div class="adv-main-detail">${esc(p.detail || "")}</div>
            <div class="adv-main-foot">${p.metric && p.metric !== "OK" ? `<span class="adv-metric-big">${esc(p.metric)}</span>` : `<span class="adv-ok-mark">✓ 达标</span>`}<button class="btn primary sm" type="button">${esc(p.cta || "查看")}</button></div>
          </div>
          <div class="adv-list">${rest.map(advItem).join("") || `<div class="adv-empty">当前无其他待办事项</div>`}</div>
        </div>
      </div>`;
    };
    const adviceHtml = buildAdviceHtml(ov);

    const xi = ov.best_xi;
    const xiHtml = xi ? renderBestXi(xi) : "";
    const tacticOpts = [];
    (xi.tactics || []).forEach((t) => tacticOpts.push(`<option value="tactic:${t.index}" ${xi.tactic.index === t.index && !String(params.formation || "").startsWith("f:") ? "selected" : ""}>${esc(t.name)}（${esc(t.formation)} · ${esc(t.mentality_zh || "")}）</option>`));
    (xi.formations || []).forEach((f) => tacticOpts.push(`<option value="f:${f}" ${params.formation === f ? "selected" : ""}>预设阵型 ${esc(f)}</option>`));

    const buildNeedsHtml = (sq) => {
      const needGroups = Object.keys(sq.needs || {});
      const needsHtml = needGroups.length ? needGroups.map((g) => {
        const dg = sq.diagnosis[g];
        const rows = sq.needs[g];
        const total = (sq.needs_total && sq.needs_total[g]) != null ? sq.needs_total[g] : rows.length;
        return `<div class="card tight" style="margin-top:12px">
          <div class="section-head"><h2>${esc(dg.zh)}补强候选</h2><span class="sub">现有最佳角色分 ${n1(dg.best)} · 可用 ${dg.ready_count}/${dg.required} 人 · 候选 ${total} 人</span></div>
          <div class="table-wrap"><table class="tb compact"><thead><tr><th>球员</th><th>俱乐部</th><th>年龄</th><th class="num">CA</th><th class="num">PA</th><th class="num">角色分</th><th class="num">差值</th><th class="num">适配分</th><th class="num">身价</th><th class="num">周薪</th><th>可签</th><th></th></tr></thead><tbody>
          ${rows.map((r, ri) => `<tr data-player="${r.uid}" class="${ri === 0 ? "row-pick" : ""}">
            <td class="name"><div class="name-cell">${avatarHtml(r.uid, r.name, r.pos_group)}<div class="name-txt"><div>${esc(r.name)}${ri === 0 ? ' <span class="pill blue">首选</span>' : ""}</div><div class="sub">${esc(r.name_en || "")}</div></div></div></td><td><div class="club-cell">${r.club_uid ? crestHtml(r.club_uid, r.club) : ""}<span>${esc(r.club)}</span></div><div class="sub">${esc(r.league || "")}</div></td><td>${r.age}</td>
            <td class="num ca-cell">${r.ca == null ? "—" : r.ca}</td><td class="num pa-cell">${r.pa == null ? "—" : r.pa}</td><td class="num">${n1(r.role_score)}</td><td class="num"><b class="${r.delta_role >= 0 ? "delta-up" : "delta-down"}">${r.delta_role >= 0 ? "+" : ""}${n1(r.delta_role)}</b></td>
            <td class="num"><b>${n1(r.fit)}</b></td><td class="num">${r.value == null ? '<span class="muted2">未知</span>' : fmtMoney(r.value)}</td><td class="num">${r.wage == null ? "—" : fmtMoney(r.wage)}</td>
            <td>${sq.is_managed ? realismCell(r) : "—"}</td>
            <td>${rowActions(r, "player")}</td></tr>`).join("")}
          </tbody></table></div></div>`;
      }).join("") : `<div class="card tight" style="margin-top:12px"><div class="empty">各位置组均达标</div></div>`;
      const up = sq.upgrade_targets || [];
      const upHtml = up.length ? `<div class="card tight" style="margin-top:12px">
          <div class="section-head"><h2>现实可负担升级目标</h2><span class="sub">共 ${sq.upgrade_total || up.length} 人 · 展示前 ${Math.min(10, up.length)} 人 · 完整列表见「球探 → 引援」</span></div>
          <div class="table-wrap"><table class="tb compact"><thead><tr><th>球员</th><th>俱乐部</th><th>位置</th><th class="num">年龄</th><th class="num">CA</th><th class="num">PA</th><th class="num">角色分</th><th class="num">差值</th><th class="num">适配分</th><th class="num">身价</th><th class="num">周薪</th><th>可签</th><th></th></tr></thead><tbody>
          ${up.slice(0, 10).map((r, ri) => `<tr data-player="${r.uid}" class="${ri === 0 ? "row-pick" : ""}">
            <td class="name"><div class="name-cell">${avatarHtml(r.uid, r.name, r.pos_group)}<div class="name-txt"><div>${esc(r.name)}${ri === 0 ? ' <span class="pill blue">首选</span>' : ""}</div><div class="sub">${esc(r.name_en || "")}</div></div></div></td><td><div class="club-cell">${r.club_uid ? crestHtml(r.club_uid, r.club) : ""}<span>${esc(r.club)}</span></div><div class="sub">${esc(r.league || "")}</div></td><td><span class="pill plain">${esc(r.pos_zh)}</span></td><td class="num">${r.age}</td>
            <td class="num ca-cell">${r.ca == null ? "—" : r.ca}</td><td class="num pa-cell">${r.pa == null ? "—" : r.pa}</td><td class="num">${n1(r.role_score)}</td><td class="num">${r.delta_role >= 0 ? "+" + n1(r.delta_role) : n1(r.delta_role)}</td>
            <td class="num"><b>${n1(r.fit)}</b></td><td class="num">${r.value == null ? '<span class="muted2">未知</span>' : fmtMoney(r.value)}</td><td class="num">${r.wage == null ? "—" : fmtMoney(r.wage)}</td>
            <td>${realismCell(r)}</td>
            <td>${rowActions(r, "player")}</td></tr>`).join("")}
          </tbody></table></div></div>` : "";
      return needsHtml + upHtml;
    };
    const needsHtml = buildNeedsHtml(sq);

    const buildOutHtml = (sq) => {
      const outRows = sq.out_list || [];
      return outRows.length ? `<div class="table-wrap"><table class="tb compact"><thead><tr><th>球员</th><th>建议</th><th>原因</th><th>年龄</th><th>位置</th><th class="num">CA</th><th class="num">PA</th><th class="num">角色分</th><th class="num">周薪</th><th>合同</th></tr></thead><tbody>
        ${outRows.map((r) => `<tr data-player="${r.uid}"><td class="name">${esc(r.name)}</td>
          <td><span class="pill ${/出售|离队/.test(r.action) ? "red" : r.action === "外租锻炼" ? "purple" : r.action === "启动续约" ? "blue" : "orange"}">${esc(r.action)}</span></td>
          <td>${r.reasons.map((x) => `<span class="pill plain">${esc(x)}</span>`).join(" ")}</td>
          <td>${r.age}</td><td>${esc(r.pos_zh)}</td><td class="num ca-cell">${r.ca == null ? "—" : r.ca}</td><td class="num pa-cell">${r.pa == null ? "—" : r.pa}</td><td class="num">${n1(r.role_score)}</td><td class="num">${r.wage == null ? "—" : fmtMoney(r.wage)}</td><td>${r.contract_years == null ? "—" : r.contract_years.toFixed(1) + "年"}</td></tr>`).join("")}
        </tbody></table></div>` : `<div class="empty">当前阵容无需调整</div>`;
    };
    const outHtml = buildOutHtml(sq);

    const buildAgeHtml = (sq) => {
      const ageS = sq.age_structure || {};
      const maxAge = Math.max(1, ...Object.values(ageS));
      return `<div class="bars">${Object.entries(ageS).map(([k, v]) => `<div class="row"><span class="lb">${k}</span><span class="track"><i style="width:${Math.round(100 * v / maxAge)}%"></i></span><span class="val">${v}</span></div>`).join("")}</div>`;
    };
    const buildWageHtml = (sq) => {
      const w = sq.wage_structure || { total_weekly: 0, top: [] };
      return `<div class="section-head"><h2>薪资前 5</h2><span class="sub">总周薪 ${fmtMoney(w.total_weekly)}</span></div>
        ${(w.top || []).length ? w.top.map((r) => `<div class="flex small" style="padding:3px 0;cursor:pointer" data-player="${r.uid}"><span>${esc(r.name)}</span><span class="muted">${esc(r.role)} · CA ${r.ca}</span><span class="right"><b>${fmtMoney(r.wage)}</b>/周</span></div>`).join("") : `<div class="muted small">薪资数据加载中</div>`}`;
    };
    const buildRegHtml = (sq) => {
      const reg = sq.registration || {};
      return `<div class="section-head"><h2>注册与青训</h2></div>
        <div class="stat-grid">
          <div class="stat"><div class="v">${reg.squad_size}</div><div class="t">阵容人数</div></div>
          <div class="stat"><div class="v">${reg.home_grown}</div><div class="t">本队青训</div></div>
          <div class="stat"><div class="v">${reg.u21}</div><div class="t">≤21 岁</div></div>
          <div class="stat"><div class="v">${reg.non_hg}</div><div class="t">非本队青训</div></div>
        </div>`;
    };
    const buildSquadMeta = (sq) => {
      const s = sq.summary || {};
      return `${s.n} 人 · 平均年龄 ${s.avg_age == null ? "—" : s.avg_age} · 平均 CA ${s.avg_ca == null ? "—" : s.avg_ca} · 总周薪 ${fmtMoney(s.total_wage)}${sq.summary.n_all != null && sq.summary.n_all !== s.n ? ` · 全俱乐部 ${sq.summary.n_all} 人` : ""}`;
    };
    const teamPickHtml = (sq.is_national || !(sq.teams || []).length) ? "" : `<div class="team-pick" id="team-pick">${sq.teams.map((t) => {
      const checked = (sq.team_slots || []).includes(t.slot);
      const empty = (t.count || 0) === 0;
      return `<label class="team-check ${checked ? "on" : ""} ${empty ? "disabled" : ""}" title="${esc(t.label)} · ${t.count || 0} 人"><input type="checkbox" data-team-slot="${t.slot}" ${checked ? "checked" : ""} ${empty ? "disabled" : ""}><span>${esc(t.label)}</span><span class="tc-count">${t.count || 0}</span></label>`;
    }).join("")}</div>`;
    const ch = ov.changes;
    const buildChangesHtml = (ch, scope) => {
      if (!ch || !ch.available) return `<div class="muted small">已记录首个快照，下次刷新后显示月度变化。</div>`;
      const isOwn = scope !== "all";
      const ownLabel = (ch && ch.scope_label) || "本队";
      const up = (isOwn ? ch.up_own : ch.up) || [];
      const down = (isOwn ? ch.down_own : ch.down) || [];
      const sm = (isOwn ? ch.summary_own : ch.summary) || {};
      const upHtml = up.length ? up.map((x) => `<div class="flex" style="padding:4px 0"><span data-player="${x.uid}" style="cursor:pointer">${esc(x.name)}</span><span class="muted small">${esc(x.club)}</span><span class="right delta-up">+${x.delta}</span></div>`).join("") : `<div class="muted small">${isOwn ? ownLabel + "本月 CA 持平" : "—"}</div>`;
      const downHtml = down.length ? down.map((x) => `<div class="flex" style="padding:4px 0"><span data-player="${x.uid}" style="cursor:pointer">${esc(x.name)}</span><span class="muted small">${esc(x.club)}</span><span class="right delta-down">${x.delta}</span></div>`).join("") : `<div class="muted small">${isOwn ? ownLabel + "本月 CA 持平" : "—"}</div>`;
      const summary = isOwn
        ? `${ownLabel}汇总：CA 变化 ${sm.ca_changed || 0} 人 · PA 变化 ${sm.pa_changed || 0} 人 · 转入/转出 ${sm.moved || 0} 人`
        : `汇总：CA 变化 ${sm.ca_changed || 0} 人 · PA 变化 ${sm.pa_changed || 0} 人 · 转会 ${sm.moved || 0} 人 · 新增 ${sm.new || 0} · 消失 ${sm.removed || 0}`;
      return `<div class="grid2">
        <div><h3 class="small muted" style="margin:0 0 6px">CA 上涨</h3>${upHtml}</div>
        <div><h3 class="small muted" style="margin:0 0 6px">CA 下跌</h3>${downHtml}</div>
      </div><div class="small muted" style="margin-top:8px">${summary}</div>`;
    };
    const changesHtml = buildChangesHtml(ch, S.changesScope);

    const html = `
    <div class="view-inner">
      <div class="club-head">
        <div class="crest">${crestHtml(c.uid, c.short || c.name)}</div>
        <div><h1>${esc(c.name)}</h1><div class="sub">${esc(c.league || "未归类联赛")} · ${ov.is_managed ? "我的球队" : "查看俱乐部"} · 声望 ${esc(c.reputation == null ? "—" : c.reputation)} · 上季排名 ${esc(c.last_league_position == null ? "—" : c.last_league_position)}</div></div>
        <div class="grow"></div>
        <div class="flex wrap">${presetSeg}${scopeSeg}</div>
      </div>

      <div class="cards-row" id="ov-cards" style="margin-top:16px">${cards}</div>
      <div id="ov-advice-wrap">${adviceHtml}</div>

      <div class="section">
        <div class="section-head"><h2>最佳阵容</h2><span class="sub" id="ov-xi-sub">${esc(xi ? (xi.tactic.name + " · " + xi.tactic.formation + " · " + (xi.tactic.mentality_zh || "")) : "")} · 点击卡片查看详情</span><span class="grow"></span>
          <select class="input" id="tactic-sel" title="切换战术/阵型">${tacticOpts.join("")}</select>
        </div>
        <div class="card pitch-card">${xiHtml}</div>
      </div>

      <div class="section">
        <div class="section-head"><h2>引援建议</h2><span class="sub">按位置短板排序，附可选签约候选</span></div>
        <div id="ov-needs">${needsHtml}</div>
      </div>

      <div class="section">
        <div class="section-head"><h2>离队 / 续约 / 外租建议</h2><span class="sub" id="ov-out-sub">共 ${(sq.out_list || []).length} 项</span></div>
        <div class="card tight" id="ov-outlist">${outHtml}</div>
      </div>

      <div class="section grid3">
        <div class="card tight"><div class="section-head"><h2>年龄结构</h2></div>
          <div id="ov-ages">${buildAgeHtml(sq)}</div>
        </div>
        <div class="card tight" id="ov-wage">${buildWageHtml(sq)}</div>
        <div class="card tight" id="ov-reg">${buildRegHtml(sq)}</div>
      </div>

      <div class="section">
        <div class="section-head"><h2>阵容</h2><span class="sub" id="ov-squad-meta">${buildSquadMeta(sq)}</span><span class="grow"></span>
          ${teamPickHtml}
          <input class="input" id="squad-filter" placeholder="筛选姓名/位置/标签…" style="width:190px">
        </div>
        <div class="card" style="padding:8px 10px" id="squad-table">${squadTableHtml(sq.rows, ov)}</div>
      </div>

      <div class="section" id="ov-changes-section">
        <div class="section-head"><h2>月度变化</h2><span class="sub" id="ov-changes-sub">${ch.available ? "对比上一次快照" + (ch.scope_label ? " · " + esc(ch.scope_label) : "") : ""}</span><span class="grow"></span>
          <div class="seg" title="变化范围"><button class="${S.changesScope === "own" ? "active" : ""}" data-changes-scope-btn="own">本队</button><button class="${S.changesScope === "all" ? "active" : ""}" data-changes-scope-btn="all">全部</button></div>
        </div>
        <div class="card tight" id="ov-changes">${changesHtml}</div>
      </div>
    </div>`;

    if (!setView(seq, html)) return;

    // bind overview events
    el.querySelectorAll("[data-preset]").forEach((b) => b.addEventListener("click", () => { S.preset = b.dataset.preset; saveUi(); render(); }));
    el.querySelectorAll("[data-scope]").forEach((b) => b.addEventListener("click", () => { S.scope = b.dataset.scope; saveUi(); render(); }));
    const tsel = $("#tactic-sel");
    if (tsel) tsel.addEventListener("change", async () => {
      const v = tsel.value;
      let p = { preset: S.preset, star_scope: S.scope };
      const tsNow = (sq.team_slots || []).join(","); if (tsNow) p.team_slots = tsNow;
      if (v.startsWith("tactic:")) p.tactic = v.split(":")[1]; else p.formation = v.split(":")[1];
      if (params.club) p.club = params.club;
      const xi2 = await api("/bestxi", { params: p });
      S.xi = xi2;
      const box = el.querySelector(".pitch-card");
      if (box) { box.innerHTML = renderBestXi(xi2); bindXi(el, xi2); }
    });
    bindXi(el, xi);
    const scrollFor = (act) => {
      act = act || {};
      const map = { changes: "#ov-changes-section", outlist: "#ov-outlist", registration: "#ov-reg", squad: "#squad-table", needs: "#ov-needs" };
      const t = $(map[act.type] || "#ov-needs", el);
      if (!t) return;
      t.scrollIntoView({ behavior: "smooth", block: "start" });
      t.classList.add("flash");
      setTimeout(() => t.classList.remove("flash"), 1500);
    };
    const bindOverviewClicks = () => {
      $$(".kcard", el).forEach((card) => card.addEventListener("click", () => scrollFor(JSON.parse(card.dataset.action || "null"))));
      $$("[data-adv]", el).forEach((node) => node.addEventListener("click", (e) => {
        e.stopPropagation();
        scrollFor(JSON.parse(node.dataset.adv || "null"));
      }));
    };
    bindOverviewClicks();
    $$("[data-changes-scope-btn]", el).forEach((b) => b.addEventListener("click", () => {
      S.changesScope = b.dataset.changesScopeBtn;
      try { localStorage.setItem("scout_changes_scope", S.changesScope); } catch (e) {}
      $$("[data-changes-scope-btn]", el).forEach((x) => x.classList.toggle("active", x.dataset.changesScopeBtn === S.changesScope));
      const box = $("#ov-changes", el);
      if (box) box.innerHTML = buildChangesHtml(ov.changes, S.changesScope);
    }));
    // squad table client sort/filter
    let sqSort = { key: "role_score", order: "desc" };
    const renderSq = () => {
      const qstr = ($("#squad-filter") ? $("#squad-filter").value : "").trim().toLowerCase();
      let rows = sq.rows.slice();
      if (qstr) rows = rows.filter((r) => (r.name + " " + r.name_en + " " + r.role + " " + r.tags.join(" ")).toLowerCase().includes(qstr));
      rows.sort((a, b) => {
        let va = a[sqSort.key], vb = b[sqSort.key];
        if (va == null) va = -1e9; if (vb == null) vb = -1e9;
        if (typeof va === "string") return sqSort.order === "asc" ? va.localeCompare(vb) : vb.localeCompare(va);
        return sqSort.order === "asc" ? va - vb : vb - va;
      });
      const box = $("#squad-table");
      if (box) { box.innerHTML = squadTableHtml(rows, ov); bindSquadSort(); }
    };
    const bindSquadSort = () => {
      $$("#squad-table th.sortable").forEach((th) => th.addEventListener("click", () => {
        const k = th.dataset.sort;
        if (sqSort.key === k) sqSort.order = sqSort.order === "desc" ? "asc" : "desc"; else { sqSort.key = k; sqSort.order = k === "name" || k === "age" ? "asc" : "desc"; }
        renderSq();
      }));
    };
    bindSquadSort();
    const sf = $("#squad-filter"); if (sf) sf.addEventListener("input", debounce(renderSq, 120));
    const syncTeamPick = () => {
      const box = el.querySelector("#team-pick");
      if (!box) return;
      const teams = ov.teams || [];
      const sel = ov.team_slots || [];
      box.querySelectorAll("label.team-check").forEach((l) => {
        const inp = l.querySelector("input");
        const slot = Number(inp.dataset.teamSlot);
        const t = teams.find((x) => x.slot === slot);
        const empty = t ? (t.count || 0) === 0 : false;
        inp.disabled = empty;
        inp.checked = sel.includes(slot);
        if (t) l.querySelector(".tc-count").textContent = t.count || 0;
        l.classList.toggle("disabled", empty);
        l.classList.toggle("on", inp.checked);
      });
    };
    const applyOverview = async (nextSlots) => {
      const viewBox = $("#view");
      const anchorEl = el.querySelector("#team-pick") || el.querySelector("#squad-table");
      const anchorTop = anchorEl ? anchorEl.getBoundingClientRect().top : 0;
      const p = { preset: S.preset, star_scope: S.scope };
      if (nextSlots && nextSlots.length) p.team_slots = nextSlots.join(",");
      if (params.club) p.club = params.club;
      const tselNow = $("#tactic-sel");
      if (tselNow) {
        if (tselNow.value.startsWith("tactic:")) { const ti = tselNow.value.split(":")[1]; if (ti && ti !== "0") p.tactic = ti; }
        else if (tselNow.value.startsWith("f:")) p.formation = tselNow.value.split(":")[1];
      }
      const [ov2, sq2] = await Promise.all([api("/overview", { params: p }), api("/squad", { params: p })]);
      if (seq !== S.renderSeq) return;
      ov = ov2; sq = sq2; S.ov = ov2; S.squad = sq2;
      S.teamSlots = (ov2.team_slots || []).slice();
      try { localStorage.setItem("scout_team_slots_v2", JSON.stringify(S.teamSlots)); } catch (e) {}
      const cardsEl = el.querySelector("#ov-cards"); if (cardsEl) cardsEl.innerHTML = buildCardsHtml(ov2);
      const advWrap = el.querySelector("#ov-advice-wrap"); if (advWrap) advWrap.innerHTML = buildAdviceHtml(ov2);
      bindOverviewClicks();
      if (ov2.best_xi) {
        const xiSub = el.querySelector("#ov-xi-sub");
        if (xiSub) xiSub.textContent = `${ov2.best_xi.tactic.name} · ${ov2.best_xi.tactic.formation} · ${ov2.best_xi.tactic.mentality_zh || ""} · 点击卡片查看详情`;
        const pitchBox = el.querySelector(".pitch-card"); if (pitchBox) pitchBox.innerHTML = renderBestXi(ov2.best_xi);
      }
      const metaEl = el.querySelector("#ov-squad-meta"); if (metaEl) metaEl.textContent = buildSquadMeta(sq2);
      const needsEl = el.querySelector("#ov-needs"); if (needsEl) needsEl.innerHTML = buildNeedsHtml(sq2);
      const outEl = el.querySelector("#ov-outlist"); if (outEl) outEl.innerHTML = buildOutHtml(sq2);
      const outSub = el.querySelector("#ov-out-sub"); if (outSub) outSub.textContent = `共 ${(sq2.out_list || []).length} 项`;
      const ageEl = el.querySelector("#ov-ages"); if (ageEl) ageEl.innerHTML = buildAgeHtml(sq2);
      const wageEl = el.querySelector("#ov-wage"); if (wageEl) wageEl.innerHTML = buildWageHtml(sq2);
      const regEl = el.querySelector("#ov-reg"); if (regEl) regEl.innerHTML = buildRegHtml(sq2);
      const chBox = el.querySelector("#ov-changes"); if (chBox) chBox.innerHTML = buildChangesHtml(ov2.changes, S.changesScope);
      const chSub = el.querySelector("#ov-changes-sub");
      if (chSub) chSub.textContent = ov2.changes.available ? "对比上一次快照" + (ov2.changes.scope_label ? " · " + ov2.changes.scope_label : "") : "";
      syncTeamPick();
      renderSq();
      const anchorNow = el.querySelector("#team-pick") || el.querySelector("#squad-table");
      if (viewBox && anchorEl && anchorNow) {
        const delta = anchorNow.getBoundingClientRect().top - anchorTop;
        if (delta) viewBox.scrollTop += delta;
      }
    };
    const bindTeamPick = () => {
      el.querySelectorAll("#team-pick input[data-team-slot]").forEach((cb) => cb.addEventListener("change", async () => {
        const box = el.querySelector("#team-pick");
        if (!box || cb.dataset.busy) return;
        const picked = [...box.querySelectorAll("input[data-team-slot]")].filter((x) => x.checked && !x.disabled).map((x) => Number(x.dataset.teamSlot));
        if (!picked.length) { cb.checked = true; toast("至少选择一支队伍"); return; }
        cb.dataset.busy = "1";
        box.querySelectorAll("label.team-check").forEach((l) => l.classList.toggle("on", !!l.querySelector("input").checked));
        try {
          await applyOverview(picked);
        } catch (e) {
          toast(e.message || String(e));
          syncTeamPick();
        } finally {
          delete cb.dataset.busy;
        }
      }));
    };
    bindTeamPick();
  }

  // ------------------------------------------------------------------ live training calendar (v1.11)
  const TR_LIVE_ACT = { change: "将写入", same: "已一致", keep_past: "已过 · 保持", keep_match: "比赛/出行 · 保持", keep_unknown: "未知码 · 保持", keep_locked: "锁定 · 保持", invalid: "无法写入" };
  function trLiveSessHtml(labels, cls) {
    return (labels || []).map((z) => `<div class="tr-sess ${cls}">${esc(z)}</div>`).join("");
  }
  function trLiveInnerHtml() {
    const tr = S.training; const L = tr.live || {};
    if (L.loading) return `<div class="tr-live-state"><span class="spin"></span><b>正在连接运行中的 FM27，定位本队训练日历…</b><div class="sub">首次读取需要扫描游戏内存，约 20–30 秒；读到后会记住位置，之后秒开。</div></div>`;
    if (L.error) return `<div class="tr-live-state err"><b>${esc(L.error)}</b><div class="sub">请确认 FM27 正在运行并已载入存档，然后重试。</div><button class="btn sm" data-live-refresh="1" type="button">重新连接</button></div>`;
    const d = L.data;
    if (!d) return `<div class="tr-live-state"><b>直接调整运行中的游戏</b><div class="sub">读取你当前执教球队在游戏里的训练日历，选择一周套用训练模板并直接写入游戏：只改未来训练日，比赛 / 出行 / 锁定日保持原样；写入前自动备份存档，写入后可一键撤销。</div><button class="btn primary sm" data-live-load="1" type="button">读取游戏中的训练日历</button></div>`;
    if (!d.connected) return `<div class="tr-live-state err"><b>${esc(d.error || "未连接")}</b><div class="sub">请确认 FM27 正在运行并已载入存档。</div><button class="btn sm" data-live-refresh="1" type="button">重试</button></div>`;
    const clubName = (tr.data && tr.data.club && tr.data.club.name) || ("俱乐部 UID " + d.club_uid);
    const curTeam = (L.team == null ? 0 : L.team);
    const teamChips = (d.teams || []).map((t) => `<button type="button" class="tr-vchip ${t.index === curTeam ? "on" : ""}" data-live-team="${t.index}"><b>${esc(t.label)}${t.own ? " · 主队" : ""}</b><span>${t.players} 人</span></button>`).join("");
    const weeks = d.weeks || [];
    const weekRows = weeks.length ? weeks.map((w) => {
      const ms = (w.match_days || []).map((x) => `<span class="tr-fx">${esc(x)} 比赛</span>`).join("") || `<span class="tr-fx none">无比赛</span>`;
      const wr = (w.day_info || []).filter((x) => x.state === "writable").length;
      return `<button type="button" class="tr-week ${L.week === w.week_start ? "on" : ""}" data-live-week="${esc(w.week_start)}">
        <span class="tr-wk-label">${esc(w.label)}${w.is_current ? ' <span class="pill blue">本周</span>' : ""}</span>
        <span class="tr-wk-mid">${ms}</span>
        <span class="tr-wk-right"><span class="pill ${w.variant === "match_wed_sat" ? "orange" : w.variant === "no_match" ? "plain" : "blue"}">${esc(w.variant_name)}</span><span class="sub">可改 ${wr} 天</span></span>
      </button>`;
    }).join("") : `<div class="empty">没有可读的周记录</div>`;
    const pv = L.preview;
    let previewHtml = "";
    if (pv && pv.ok) {
      const vn = (d.variants || []).find((x) => x.key === pv.variant);
      const cells = (pv.days || []).map((x) => {
        const cls = x.action === "change" ? "will" : x.action === "keep_match" ? "match" : x.action === "same" ? "rest" : "";
        const body = x.action === "change"
          ? `<div class="tr-oldsess">${trLiveSessHtml(x.old_zh, "tr-sess-rest")}</div><div class="tr-livearrow">↓</div><div class="tr-newsess">${trLiveSessHtml(x.new_zh, "tr-sess-tac")}</div>`
          : `<div class="tr-newsess">${trLiveSessHtml(x.old_zh, x.action === "keep_match" ? "tr-sess-match" : "tr-sess-rest")}</div>`;
        return `<div class="tr-day ${cls}" title="${esc(x.reason || "")}"><div class="tr-day-h">${esc(x.weekday)} ${esc(x.date.slice(5))}</div>${body}<div class="tr-liveact">${esc(TR_LIVE_ACT[x.action] || x.action)}</div></div>`;
      }).join("");
      const actions = pv.will_write
        ? (L.confirm
          ? `<button type="button" class="btn primary sm" data-live-apply-confirm="1">确认写入 ${pv.changed_days} 天（先备份存档）</button><button type="button" class="btn sm ghost" data-live-cancel="1">取消</button>`
          : `<button type="button" class="btn primary sm" data-live-apply="1">写入本周</button><button type="button" class="btn sm ghost" data-live-cancel="1">关闭预览</button>`)
        : `<span class="sub">该周与模板一致，无需写入</span>`;
      previewHtml = `<div class="tr-livediff">
        <div class="tr-livehead"><b>${esc(pv.week_start)} 周 · 模板「${esc(vn ? vn.name : pv.variant)}」</b><span class="sub">将修改 ${pv.changed_days} 天 · ${pv.changed_slots} 节课程；只写未来训练日</span></div>
        <div class="tr-weekgrid tr-livegrid">${cells}</div>
        <div class="tr-liveactions">${actions}</div>
      </div>`;
    }
    const rs = L.result;
    let resultHtml = "";
    if (rs && rs.ok) {
      resultHtml = `<div class="tr-exportres"><b>${esc(rs.message || "写入完成")}</b>${rs.backup ? ` · 存档备份 <code>${esc(rs.backup)}</code>` : " · 未找到存档文件，未做备份（仅内存写入）"}<div class="sub">游戏内训练日历界面会在下一次「继续」后显示新安排；训练按写入的周记录执行。</div></div>`;
    } else if (rs && rs.error) {
      resultHtml = `<div class="tr-liveerr">${esc(rs.error)}</div>`;
    }
    const undoRow = (d.undo && d.undo.available)
      ? `<div class="tr-undo"><span>上次写入：${esc(d.undo.entry.ts || "")} · ${esc(d.undo.entry.week_start || "")} 周 · ${esc(d.undo.entry.team_label || "")}（${d.undo.entry.n_patches || 0} 天）</span><button type="button" class="btn sm" data-live-undo="1">撤销上次写入</button></div>`
      : "";
    const scanNote = d.scan_seconds ? `首次定位 ${d.scan_seconds}s · ` : "";
    return `<div class="tr-livehead">
        <span class="pill green">FM27 已连接</span>
        <span>游戏日期 <b>${esc(d.game_date)}</b></span>
        <span>${esc(clubName)}</span>
        <span>${d.can_write ? "可写入" : "只读（无写入权限）"}</span>
        <span class="sub">${scanNote}共 ${d.total_weeks || 0} 周记录</span>
        <span class="grow"></span>
        <button type="button" class="btn sm" data-live-refresh="1">刷新</button>
      </div>
      <div class="tr-vchips">${teamChips}</div>
      <div class="tr-liveweeks">${weekRows}</div>
      ${previewHtml}${resultHtml}${undoRow}`;
  }

  // ------------------------------------------------------------------ training page (v1.10: community training plan)
  const TR_STATE_CLS = { great: "green", good: "blue", ok: "plain", low: "orange", injured: "red" };
  const TR_CAT_CLS = (s) => {
    if (s.match) return "match";
    if (s.rest) return "rest";
    if ((s.cat || "").includes("战术理解")) return "tac";
    if ((s.cat || "").includes("球技")) return "dev";
    if ((s.cat || "").includes("身体")) return "phy";
    if ((s.cat || "").includes("额外")) return "extra";
    return "plain";
  };
  const TR_FOCUS_CLS = (k) => ({ quickness: "blue", gk_shot_stopping: "green", endurance: "purple", resistance: "orange" }[k] || "plain");

  function trPlanText(d, plan) {
    if (!plan) return "";
    const ind = plan.individual || {};
    const lines = [`${(d.club && d.club.name) || ""} · 训练计划（社区实测方案 · 游戏日期 ${plan.game_date || "—"}）`];
    lines.push("", "【周训练模板】");
    (plan.variants || []).forEach((v) => lines.push(`- ${v.name}（${v.session_count} 节，${v.train_days} 个训练日）：${v.desc}`));
    lines.push("", "【训练强度】训练 → 训练强度：");
    (plan.intensity.bands || []).forEach((b) => lines.push(`- ${b.zh} → ${b.setting_zh}`));
    lines.push("", "【个人训练重点】训练 → 个人训练 → 汇总：");
    (ind.rows || []).slice(0, 12).forEach((r) => lines.push(`- ${r.name}（${r.team_label} · ${r.pos_zh}）：${r.focus_zh}（${r.focus_en}）· 个人强度 ${r.intensity}`));
    if ((ind.rows || []).length > 12) lines.push(`- …共 ${ind.summary.total} 人（非门将 速度，门将 门将扑救）`);
    lines.push("", "【导入训练包】把导出的 .fmf 放入：", plan.schedules_dir || "", "游戏内：训练 → 概要 → 赛程重点 → 创建新计划 → 左上角「日程」→「定制日程」→「载入」。");
    return lines.join("\n");
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) { await navigator.clipboard.writeText(text); return true; }
    } catch (e) {}
    try {
      const ta = document.createElement("textarea"); ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select(); const ok = document.execCommand("copy"); ta.remove(); return ok;
    } catch (e) { return false; }
  }

  async function viewTraining(el, params, seq) {
    const tr = S.training;
    const [data, plan] = await Promise.all([api("/training"), api("/training/plan")]);
    if (seq !== S.renderSeq) return;
    tr.data = data;
    tr.plan = plan;
    if (!tr.variant || !(plan.variants || []).some((v) => v.key === tr.variant)) tr.variant = "match_sat";
    if (tr.weekIdx == null || tr.weekIdx === undefined) {
      const cw = (plan.weeks || []).find((w) => w.is_current) || (plan.weeks || [])[0];
      tr.weekIdx = cw ? cw.week_index : null;
    }
    if (!data.has_club) { el.innerHTML = `<div class="empty">未识别到执教俱乐部</div>`; return; }

    const paint = () => {
      const d = tr.data; const p = tr.plan;
      const v = (p.variants || []).find((x) => x.key === tr.variant) || (p.variants || [])[0] || { days: [] };
      const weeks = p.weeks || [];
      const curWeek = weeks.find((w) => w.is_current) || weeks[0] || null;
      const curVariant = curWeek ? ((p.variants || []).find((x) => x.key === curWeek.variant) || null) : null;
      const ind = p.individual || { rows: [], summary: {} };
      const sumInd = ind.summary || {};
      const focusCounts = sumInd.focus_counts || {};
      const focusTxt = Object.keys(focusCounts).map((k) => `${esc(k)} <b>${focusCounts[k]}</b> 人`).join(" · ") || "—";

      const cards = `
        <div class="tr-card">
          <div class="t">本周推荐模板</div>
          <div class="v" style="font-size:20px;line-height:1.35">${esc(curVariant ? curVariant.name : "—")}</div>
          <div class="tr-breaks"><span>${curWeek ? esc(curWeek.label) : "—"}</span>${curWeek && curWeek.matches && curWeek.matches.length ? `<span>赛程 <b>${curWeek.matches.length}</b> 场</span>` : "<span>无比赛</span>"}</div>
          <div class="s">${curWeek ? esc(curWeek.reason || "") : ""}</div>
        </div>
        <div class="tr-card">
          <div class="t">周训练日程模板</div>
          <div class="v">${(p.variants || []).length}<span class="u"> 套（可导出 .fmf）</span></div>
          <div class="tr-breaks"><span>一线队 <b>6</b> 套</span><span>青训 <b>1</b> 套</span></div>
          <div class="s">赛后次日全休 · 双赛减量至 4 节</div>
        </div>
        <div class="tr-card">
          <div class="t">个人训练重点</div>
          <div class="v">${sumInd.total || 0}<span class="u"> 人（含梯队）</span></div>
          <div class="tr-breaks">${focusTxt}</div>
          <div class="s">个人强度保持「自动」</div>
        </div>
        <div class="tr-card">
          <div class="t">训练强度设置</div>
          <div class="v" style="font-size:17px;line-height:1.5">不做安排 × 3 档<br>双倍强度 × 2 档</div>
          <div class="tr-breaks"><span>非常差 / 差 / 一般 → <b>不做安排</b></span><span>良好 / 优秀 → <b>双倍强度</b></span></div>
          <div class="s">按体能状况五档自动执行，触发赛后一日休</div>
        </div>`;

      const schemeChips = (p.scheme && p.scheme.principles || []).map((x) => `<span class="tr-principle">${esc(x)}</span>`).join("");
      const fxNote = p.fixture_source === "snapshot" ? "" : `<div class="tr-hint">当前快照未记录赛程，下面按「周六比赛周」默认推荐；刷新一次数据（新解析会保存赛程）后可按真实赛程自动匹配周模板。</div>`;
      const weekRows = weeks.length ? weeks.map((w) => {
        const vv = (p.variants || []).find((x) => x.key === w.variant);
        const ms = (w.matches || []).map((m) => `<span class="tr-fx">${esc(m.weekday)} ${esc(m.venue)} ${esc(m.competition ? m.competition + " · " : "")}${esc(m.opponent)}</span>`).join("") || `<span class="tr-fx none">无比赛</span>`;
        return `<button type="button" class="tr-week ${tr.weekIdx === w.week_index ? "on" : ""}" data-tr-weekidx="${w.week_index}" data-tr-week="${esc(w.variant)}">
          <span class="tr-wk-label">${esc(w.label)}${w.is_current ? ` <span class="pill blue">本周</span>` : ""}</span>
          <span class="tr-wk-mid">${ms}</span>
          <span class="tr-wk-right"><span class="pill ${w.variant === "match_wed_sat" ? "orange" : w.variant === "no_match" ? "plain" : "blue"}">${esc(vv ? vv.name : w.variant)}</span><span class="sub">${esc(w.reason || "")}</span></span>
        </button>`;
      }).join("") : `<div class="empty">暂无日期数据</div>`;

      const variantChips = (p.variants || []).map((x) => `<button type="button" class="tr-vchip ${x.key === tr.variant ? "on" : ""}" data-tr-variant="${esc(x.key)}"><b>${esc(x.name)}</b><span>${x.session_count} 节 · ${x.train_days} 训练日</span></button>`).join("");

      const dayGrid = `<div class="tr-weekgrid">${(v.days || []).map((day) => `<div class="tr-day ${day.rest_day ? "rest" : ""} ${day.match_day ? "match" : ""}">
          <div class="tr-day-h">${esc(day.weekday)}</div>
          ${day.sessions.map((s) => `<div class="tr-sess tr-sess-${TR_CAT_CLS(s)}" title="${esc(s.en)}${s.cat ? " · " + esc(s.cat) : ""}">${esc(s.match ? "比赛" : s.rest ? "休息" : s.zh)}</div>`).join("")}
        </div>`).join("")}</div>`;

      const intBands = (p.intensity.bands || []).map((b) => `<div class="tr-intband">
          <span class="pill ${b.color === "red" ? "red" : b.color === "green" ? "green" : "orange"}">${esc(b.zh)}</span>
          <span class="tr-intarrow">→</span>
          <b class="${b.setting === "double" ? "tr-double" : "tr-nowork"}">${esc(b.setting_zh)}</b>
        </div>`).join("");

      const indRows = (ind.rows || []).map((r) => `<tr data-player="${r.uid}" class="tr-indrow">
          <td class="name"><div class="name-cell">${avatarHtml(r.uid, r.name, r.pos_group)}<div class="name-txt"><div>${esc(r.name)}</div><div class="sub">${esc(r.team_label)} · ${r.age != null ? r.age + "岁" : "—"} · ${esc(r.pos_zh)}</div></div></div></td>
          <td class="num">${r.ca == null ? "—" : r.ca}</td><td class="num">${r.pa == null ? "—" : r.pa}</td>
          <td class="num">${r.pace == null ? "—" : r.pace} / ${r.acceleration == null ? "—" : r.acceleration}</td>
          <td><span class="pill ${TR_FOCUS_CLS(r.focus_key)} tr-focuspill" title="${esc(r.focus_en)}${r.focus_trains ? " · " + esc(r.focus_trains) : ""}">${esc(r.focus_zh)}</span><span class="sub tr-focusen">${esc(r.focus_en)}</span></td>
          <td class="tr-why">${esc(r.why || "")}</td>
          <td><span class="pill plain">${esc(r.intensity)}</span></td>
        </tr>`).join("") || `<tr><td colspan="7"><div class="empty">暂无球员</div></td></tr>`;

      const diagRows = (d.rows || []).map((r) => {
        const focusHtml = (r.focus || []).map((f) => `<span class="pill plain tr-focus-pill" title="角色关键属性 ${esc(f.label)}：当前 ${f.value}${f.target != null ? `，角色目标 ${f.target}` : ""}，训练组 ${esc(f.unit)}">${esc(f.label)} <b>${f.value}</b>${f.target != null ? `<i>→</i>${f.target}` : ""}</span>`).join(" ");
        const partsTitle = `${r.status_text}${r.dca == null ? "" : " · 本月 CA " + (r.dca > 0 ? "+" : "") + r.dca}`;
        return `<tr data-player="${r.uid}" class="tr-diagrow">
          <td class="name"><div class="name-cell">${avatarHtml(r.uid, r.name, r.pos_group)}<div class="name-txt"><div>${esc(r.name)} ${r.injured ? '<span class="pill red">伤缺</span>' : ""}</div><div class="sub">${r.age}岁 · ${esc(r.nation || "—")} · ${esc(r.pos_zh)}${r.team_label ? " · " + esc(r.team_label) : ""}</div></div></div></td>
          <td class="num ca-cell">${r.ca == null ? "—" : r.ca}</td>
          <td class="num pa-cell">${r.pa == null ? "—" : r.pa}</td>
          <td class="tr-scorecell" title="${esc(partsTitle)}">
            <div class="tr-scoreline"><b>${r.score}</b><span class="pill ${TR_STATE_CLS[r.state.key] || "plain"}">${esc(r.state.label)}</span></div>
            <div class="sub">态度 ${Math.round(r.parts.attitude)} · 身体 ${Math.round(r.parts.body)} · 成长 ${Math.round(r.parts.growth)}</div>
          </td>
          <td class="tr-focuscell"><div class="tr-focus">${focusHtml || '<span class="small muted">角色关键属性达标</span>'}</div><div class="sub">${(r.units || []).length ? "训练组：" + esc(r.units.slice(0, 2).join("、")) : ""}</div></td>
          <td><span class="pill plain">${esc(r.intensity && r.intensity.label ? r.intensity.label : "正常")}</span></td>
        </tr>`;
      }).join("") || `<tr><td colspan="6"><div class="empty">当前没有球员数据</div></tr>`;

      const res = tr.exportResult;
      const exportRes = res ? `<div class="tr-exportres" id="tr-export-res">
          <b>已导出 ${(res.files || []).length} 个训练日程文件</b> → <code>${esc(res.dir || "")}</code>
          <div class="tr-files">${(res.files || []).map((f) => `<span class="tr-file"><b>${esc(f.name)}</b><i>${f.session_count} 节/周 · ${f.bytes} B</i></span>`).join("")}</div>
        </div>` : "";
      const steps = (res && res.steps) || p.export_steps || [];

      el.innerHTML = `<div class="view-inner training-view">
        <div class="tr-top">
          <div><h1 class="tr-title">训练计划中心</h1><div class="sub tr-sub">${esc((d.club && d.club.name) || "")} · 社区实测方案（ZaZ / harvestgreen22）· 游戏日期 ${esc(p.game_date || d.game_date || "—")}</div></div>
          <div class="grow"></div>
          <button class="btn sm" id="tr-copy-plan" type="button">复制训练计划</button>
        </div>
        <div class="tr-notes"><div class="tr-principles">${schemeChips}</div></div>
        <div class="tr-cards">${cards}</div>

        <div class="section" id="tr-live">
          <div class="section-head"><h2>实时写入运行中的 FM27</h2><span class="sub">直接读取并修改游戏中本队的训练日历（只写未来训练日；写前备份存档、可一键撤销）</span></div>
          <div class="card tr-livecard"><div id="tr-live-inner">${trLiveInnerHtml()}</div></div>
        </div>

        <div class="section">
          <div class="section-head"><h2>本周与未来 6 周</h2><span class="sub">按赛程推荐对应的周模板；点击任意一周可切换下方预览</span></div>
          <div class="card tr-weeklist">${fxNote}${weekRows}</div>
        </div>

        <div class="section">
          <div class="section-head"><h2>周训练日程模板</h2><span class="sub">${esc(v.name || "")} · ${esc(v.team || "")} · ${v.session_count} 节 / ${v.train_days} 个训练日${v.match_days && v.match_days.length ? " · 比赛日 " + esc(v.match_days.join("、")) : ""}</span><span class="grow"></span><span class="sub">${esc(v.when || "")}</span></div>
          <div class="tr-vchips">${variantChips}</div>
          <div class="card tr-variantcard">
            <div class="tr-vdesc">${esc(v.desc || "")}</div>
            ${dayGrid}
          </div>
        </div>

        <div class="section">
          <div class="section-head"><h2>导出训练包到游戏</h2><span class="sub">生成 7 个 .fmf 周日程文件，游戏内「定制日程 → 载入」直接套用</span></div>
          <div class="card tr-exportcard">
            <div class="tr-exportline">
              <div class="tr-exportdir">目标文件夹：<code>${esc(p.schedules_dir || "")}</code><div class="sub">已存在同名文件会被覆盖；不会改动你的其他训练日程文件。</div></div>
              <button class="btn primary" id="tr-export" type="button">导出训练包（7 个 .fmf）</button>
            </div>
            ${exportRes}
            <ol class="tr-steps">${steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>
          </div>
        </div>

        <div class="section">
          <div class="section-head"><h2>训练强度设置</h2><span class="sub">游戏内：训练 → 训练强度（全队按体能状况分档）</span></div>
          <div class="card tr-intcard">
            <div class="tr-intbands">${intBands}</div>
            <div class="tr-intnote">${esc(p.intensity.rule || "")}<div class="sub">${esc(p.intensity.note || "")}</div></div>
          </div>
        </div>

        <div class="section">
          <div class="section-head"><h2>个人训练重点</h2><span class="sub">游戏内：训练 → 个人训练 → 汇总（共 ${sumInd.total || 0} 人；非门将「速度」，门将「门将扑救」，个人强度保持「自动」）</span></div>
          <div class="card tr-tablecard" style="padding:8px 10px">
            <div class="table-wrap"><table class="tb compact tr-table tr-indtable"><thead><tr>
              <th class="sticky-name">球员</th><th class="num">CA</th><th class="num">PA</th><th class="num">速度 / 爆发</th><th>建议训练重点</th><th>说明</th><th>个人强度</th>
            </tr></thead><tbody>${indRows}</tbody></table></div>
          </div>
        </div>

        <div class="section">
          <div class="section-head"><h2>球员训练表现（诊断）</h2><span class="sub">按可读数据建模的训练表现与重点属性诊断，作为轮换与减量的参考</span></div>
          <div class="card tr-tablecard" style="padding:8px 10px">
            <div class="table-wrap"><table class="tb compact tr-table"><thead><tr>
              <th class="sticky-name">球员</th><th class="num">CA</th><th class="num">PA</th><th>训练表现</th><th>重点属性与训练组</th><th>参考强度</th>
            </tr></thead><tbody>${diagRows}</tbody></table></div>
          </div>
        </div>
      </div>`;
      bindPaint();
    };

    const bindPaint = () => {
      el.querySelectorAll("[data-tr-variant]").forEach((b) => b.addEventListener("click", () => { tr.variant = b.dataset.trVariant; tr.weekIdx = null; paint(); }));
      el.querySelectorAll("[data-tr-week]").forEach((b) => b.addEventListener("click", () => {
        tr.variant = b.dataset.trWeek; tr.weekIdx = Number(b.dataset.trWeekidx); paint();
        const box = el.querySelector(".tr-variantcard"); if (box) box.scrollIntoView({ block: "nearest", behavior: "smooth" });
      }));
      el.querySelectorAll(".tr-indtable tr[data-player], .tr-diagrow").forEach((rowEl) => rowEl.addEventListener("click", (e) => {
        if (e.target.closest("button,select,input")) return;
        const uid = Number(rowEl.dataset.player); if (uid) openPlayer(uid);
      }));
      const copyBtn = el.querySelector("#tr-copy-plan");
      if (copyBtn) copyBtn.addEventListener("click", async () => {
        const ok = await copyText(trPlanText(tr.data, tr.plan));
        toast(ok ? "训练计划已复制" : "复制失败，请手动复制");
      });
      const expBtn = el.querySelector("#tr-export");
      if (expBtn) expBtn.addEventListener("click", async () => {
        expBtn.disabled = true; expBtn.innerHTML = `<span class="spin"></span>正在导出…`;
        try {
          const res = await api("/training/export-pack", { method: "POST", body: {} });
          tr.exportResult = res;
          toast(`已导出 ${(res.files || []).length} 个训练日程文件到 schedules`, 4000);
          paint();
        } catch (e) {
          toast(e.message || String(e), 4500);
          paint();
        }
      });
      bindLive(el);
    };

    function liveRepaint(el) {
      const box = el.querySelector("#tr-live-inner");
      if (!box) return;
      box.innerHTML = trLiveInnerHtml();
      bindLive(el);
    }

    function loadLive(el, force) {
      const L = tr.live;
      L.loading = true; L.error = null; L.preview = null; L.confirm = false;
      liveRepaint(el);
      api("/training/live", { params: { team: L.team, weeks: 8, ...(force ? { r: Date.now() } : {}) } })
        .then((res) => {
          L.loading = false; L.data = res;
          if (res && res.connected === false && res.error) L.error = res.error;
          liveRepaint(el);
        })
        .catch((e) => { L.loading = false; L.error = e.message || String(e); liveRepaint(el); });
    }

    function bindLive(el) {
      const box = el.querySelector("#tr-live-inner");
      if (!box) return;
      const L = tr.live;
      const on = (sel, fn) => box.querySelectorAll(sel).forEach((b) => b.addEventListener("click", fn));
      on("[data-live-load], [data-live-refresh]", () => { L.result = null; L.week = null; loadLive(el, true); });
      on("[data-live-team]", (e) => {
        L.team = Number(e.currentTarget.dataset.liveTeam); L.week = null; L.preview = null; L.result = null;
        loadLive(el, true);
      });
      on("[data-live-week]", async (e) => {
        const ws = e.currentTarget.dataset.liveWeek;
        L.week = ws; L.preview = null; L.confirm = false; L.result = null; liveRepaint(el);
        const w = ((L.data && L.data.weeks) || []).find((x) => x.week_start === ws);
        if (!w) return;
        try {
          const pv = await api("/training/live/preview", { body: { team: L.team, week_start: ws, variant: w.variant } });
          L.preview = pv; liveRepaint(el);
          const boxEl = el.querySelector(".tr-livediff"); if (boxEl) boxEl.scrollIntoView({ block: "nearest", behavior: "smooth" });
        } catch (err) { L.result = { error: err.message || String(err) }; liveRepaint(el); }
      });
      on("[data-live-apply]", () => { L.confirm = true; liveRepaint(el); });
      on("[data-live-cancel]", () => { L.confirm = false; L.preview = null; liveRepaint(el); });
      on("[data-live-apply-confirm]", async (e) => {
        const pv = L.preview;
        if (!pv || !pv.ok) return;
        e.currentTarget.disabled = true;
        try {
          const res = await api("/training/live/apply", { body: { team: L.team, week_start: pv.week_start, variant: pv.variant, expected_days: pv.current } });
          L.result = { ok: true, message: res.message, backup: res.backup };
          L.confirm = false; L.preview = null;
          toast(res.message || "已写入", 4000);
        } catch (err) { L.result = { error: err.message || String(err) }; L.confirm = false; }
        loadLive(el, false);
      });
      on("[data-live-undo]", async (e) => {
        e.currentTarget.disabled = true;
        try {
          const res = await api("/training/live/undo", { body: {} });
          L.result = { ok: true, message: res.message || "已撤销" };
          toast(res.message || "已撤销", 3500);
        } catch (err) { L.result = { error: err.message || String(err) }; }
        loadLive(el, false);
      });
    }

    paint();
    if (!tr.live.data && !tr.live.loading) loadLive(el, false);
  }

  function squadTableHtml(rows, ov) {
    // reuse playerTableHtml with sortable headers
    return playerTableHtml(rows, { offset: null, presetLabel: presetLabel(S.preset), sortable: { name: 1, age: 1, ca: 1, pa: 1, score: 1, role: 1, value: 1, wage: 1, contract: 1 }, sort: null, order: "desc", cols: ["name", "pos", "nation", "age", "ca", "score", "stars", "role", "tags", "value", "wage", "contract", "act"] })
      .replace('data-sort="name"', 'data-sort="name"').replace('data-sort="score"', 'data-sort="score"').replace('data-sort="role"', 'data-sort="role_score"');
  }

  function renderBestXi(xi) {
    if (!xi) return `<div class="empty">战术数据加载中</div>`;
    const sideOf = (pos) => {
      if (!pos) return 1;
      if (["WBL", "DL", "ML", "AML"].includes(pos)) return 0;
      if (["WBR", "DR", "MR", "AMR"].includes(pos)) return 2;
      return 1;
    };
    // Formation digits drive the rows (defence → attack), so a 4-4-2 renders as
    // 2 forwards / 4 midfielders / 4 defenders / goalkeeper rather than 4-2-2-2.
    const digits = (String((xi.tactic && xi.tactic.formation) || "").match(/\d+/g) || []).map(Number);
    const outfield = xi.slots.filter((s) => s.pos !== "GK");
    const gkSlots = xi.slots.filter((s) => s.pos === "GK");
    const wbAsDef = !digits.length || (digits[0] || 4) >= 5;
    const depthOf = (pos) => {
      if (!pos) return 3;
      if (pos === "DL" || pos === "DC" || pos === "DR") return 1;
      if (pos === "WBL" || pos === "WBR") return wbAsDef ? 1 : 2.5;
      if (pos === "DM") return 2;
      if (pos === "MC" || pos === "ML" || pos === "MR") return 3;
      if (pos === "AML" || pos === "AMC" || pos === "AMR") return 4;
      if (pos === "ST") return 5;
      return 3;
    };
    const bySide = (a, b) => (sideOf(a.pos) - sideOf(b.pos)) || ((a.number || 0) - (b.number || 0));
    const byDepth = (a, b) => (depthOf(a.pos) - depthOf(b.pos)) || bySide(a, b);
    const lineGroups = [];
    const digitSum = digits.reduce((a, b) => a + b, 0);
    if (digits.length && digits.every((d) => d > 0) && digitSum === outfield.length) {
      const sorted = outfield.slice().sort(byDepth);
      let at = 0;
      digits.forEach((n) => { const g = sorted.slice(at, at + n); at += n; g.sort(bySide); lineGroups.push(g); });
    } else {
      const buckets = new Map();
      outfield.slice().sort(byDepth).forEach((sl) => {
        const k = depthOf(sl.pos);
        if (!buckets.has(k)) buckets.set(k, []);
        buckets.get(k).push(sl);
      });
      Array.from(buckets.keys()).sort((a, b) => b - a).forEach((k) => lineGroups.push(buckets.get(k).sort(bySide)));
    }
    const posCls = (g) => ({ GK: "gk", DEF: "def", MID: "mid", ATT: "att" }[g] || "");
    const slotHtml = (s) => {
      const st = s.starter;
      const alts = [s.backup ? `替补：${s.backup.name}（CA ${s.backup.ca}）` : "", s.third ? `第三：${s.third.name}（CA ${s.third.ca}）` : ""].filter(Boolean).join(" · ") || "替补待定";
      if (!st) {
        return `<div class="slot gap" data-slot="${s.number}" title="该位置待补强">
          <span class="s-gap-ic">＋</span>
          <div class="s-body">
            <div class="s-top"><span class="s-pos">${esc(s.pos_zh)}</span><b class="s-role">${esc(s.role_zh)}</b></div>
            <div class="s-name">缺口</div>
            <div class="s-meta"><span class="muted">待补强</span></div>
          </div>
        </div>`;
      }
      return `<div class="slot" data-slot="${s.number}" data-player="${st.uid}" title="${esc(st.name + " · " + alts)}">
        ${st.injured ? '<span class="s-inj" title="伤缺中"></span>' : ""}
        ${avatarHtml(st.uid, st.name, st.pos_group, "slot-ava")}
        <div class="s-body">
          <div class="s-top"><span class="s-pos ${posCls(st.pos_group)}">${esc(s.pos_zh)}${s.pos_filled ? ' <i class="s-infer">推断</i>' : ""}</span><b class="s-role">${esc(s.role_zh)}</b></div>
          <div class="s-name">${esc(st.name)}</div>
          <div class="s-meta">
            <span class="s-ca" title="CA 当前能力">CA ${st.ca == null ? "—" : st.ca}</span>
            <span class="s-pa" title="PA 潜力上限">PA ${st.pa == null ? "—" : st.pa}</span>
          </div>
          <div class="s-star-row">${starsHtml(st.stars.rec, "var(--accent)")}</div>
        </div>
      </div>`;
    };
    // Render from attack (top) to goalkeeper (bottom).
    const displayLines = [...lineGroups.slice().reverse(), ...(gkSlots.length ? [gkSlots] : [])].filter((g) => g.length);
    const rows = displayLines.map((g) => `<div class="pitch-row" data-line="${g[0].pos_group || ""}" data-count="${g.length}">${g.map(slotHtml).join("")}</div>`).join("");
    const bench = (xi.bench || []).slice(0, 8).map((b) => `<span class="bench-pill" data-player="${b.uid}">${avatarHtml(b.uid, b.name, b.pos_group, "xs")}<span class="bn">${esc(b.name)}</span><span class="bm">${esc(b.pos_zh)} · CA ${b.ca == null ? "—" : b.ca} · PA ${b.pa == null ? "—" : b.pa}</span></span>`).join("");
    return `<div class="pitch" data-formation="${esc((xi.tactic && xi.tactic.formation) || "")}">
      <svg class="pitch-lines" viewBox="0 0 720 640" preserveAspectRatio="none" aria-hidden="true">
        <rect x="24" y="24" width="672" height="592"/>
        <line x1="24" y1="320" x2="696" y2="320"/>
        <circle cx="360" cy="320" r="82"/>
        <circle cx="360" cy="320" r="3.5" class="fill"/>
        <rect x="156" y="24" width="408" height="128"/>
        <rect x="252" y="24" width="216" height="52"/>
        <circle cx="360" cy="92" r="3" class="fill"/>
        <path d="M 300 152 A 82 82 0 0 0 420 152"/>
        <rect x="156" y="488" width="408" height="128"/>
        <rect x="252" y="564" width="216" height="52"/>
        <circle cx="360" cy="548" r="3" class="fill"/>
        <path d="M 300 488 A 82 82 0 0 1 420 488"/>
      </svg>
      <div class="pitch-inner">${rows}</div>
    </div>${bench ? `<div class="bench"><span class="bench-label">替补</span>${bench}</div>` : ""}`;
  }
  function bindXi(el, xi) {
    // nothing extra: slots carry data-player handled by global click
  }

  // ------------------------------------------------------------------ players
  const RANK_TYPES = [
    { id: "score", label: "综合推荐", desc: "按当前预设的综合评分排序", params: { sort: "score" } },
    { id: "ca", label: "CA 榜", desc: "按当前能力值 CA 排序", params: { sort: "ca" } },
    { id: "pa", label: "PA 榜", desc: "按潜力上限 PA 排序", params: { sort: "pa" } },
    { id: "wonder", label: "新星", desc: "≤21 岁、PA≥150 且成长空间≥20，按成长空间排序", params: { age_max: 21, pa_min: 150, gap_min: 20, sort: "growth" } },
    { id: "ready", label: "即战力", desc: "按即战力分排序", params: { sort: "ready" } },
    { id: "value", label: "性价比", desc: "按性价比效率排序；身价未知球员不参与", params: { sort: "cost" } },
    { id: "role", label: "位置/角色最佳", desc: "按所选角色的角色分排序", params: { sort: "role" } },
    { id: "contract", label: "合同年/免签", desc: "合同剩余 ≤1 年，按预设分排序", params: { contract_max: 1, sort: "score" } },
    { id: "free", label: "自由身", desc: "无俱乐部球员", params: { pool: "free", sort: "score" } },
  ];

  async function viewPlayers(el, params, seq) {
    const ui = S.ui.players;
    if (params.tab) ui.tab = params.tab;
    if (params.type) { ui.type = params.type; ui.sort = ""; ui.order = ""; }
    if (params.league) { ui.tab = "league"; ui.leagueId = params.league; }
    if (params.q != null && params.q !== "") { ui.tab = "search"; ui.q = params.q; }
    saveUi();

    if (ui.tab === "league") return viewLeagueTab(el, seq);

    const seg = `<div class="seg" data-tab-seg>${[["rank", "排行"], ["league", "联赛"], ["search", "搜索"]].map(([k, l]) => `<button class="${ui.tab === k ? "active" : ""}" data-tab="${k}">${l}</button>`).join("")}</div>`;
    let content = "";
    const type = RANK_TYPES.find((t) => t.id === ui.type) || RANK_TYPES[0];
    const q = {};
    if (ui.tab === "rank") Object.assign(q, type.params);
    if (ui.q) q.q = ui.q;
    if (ui.league && ui.tab !== "search") q.league = ui.league;
    if (ui.pos) q.pos = ui.pos;
    if (ui.role) q.role = ui.role;
    if (ui.age_min) q.age_min = ui.age_min;
    if (ui.age_max) q.age_max = ui.age_max;
    if (ui.ca_min) q.ca_min = ui.ca_min;
    if (ui.ca_max) q.ca_max = ui.ca_max;
    if (ui.pa_min) q.pa_min = ui.pa_min;
    if (ui.pa_max) q.pa_max = ui.pa_max;
    if (ui.gap_min) q.gap_min = ui.gap_min;
    if (ui.value_max !== "" && ui.value_max != null && isFinite(Number(ui.value_max))) q.value_max = Math.round(Number(ui.value_max) * 1e6);
    if (ui.wage_max !== "" && ui.wage_max != null && isFinite(Number(ui.wage_max))) q.wage_max = Math.round(Number(ui.wage_max) * 1e3);
    if (ui.contract_max !== "" && ui.contract_max != null && isFinite(Number(ui.contract_max))) q.contract_max = ui.contract_max;
    if (ui.foot) q.foot = ui.foot;
    if (ui.realistic) q.realistic = 1;
    if (ui.affordable) q.affordable = 1;
    if (ui.pool && ui.pool !== "active" && !(ui.tab === "rank" && ui.type === "free")) q.pool = ui.pool;
    if (ui.tags && ui.tags.length) { q.tags = ui.tags.join(","); q.tag_mode = "and"; }
    q.preset = S.preset; q.star_scope = S.scope;
    q.page = ui.page || 1; q.page_size = ui.page_size || 50;
    if (ui.sort) { q.sort = ui.sort; q.order = ui.order || "desc"; } else if (ui.order) q.order = ui.order;
    const res = await api("/players", { params: q });
    if (seq !== S.renderSeq) return;

    const posOpts = [`<option value="">全部位置</option>`]
      .concat(Object.entries(S.meta.pos_group_zh).map(([k, v]) => `<option value="${k}" ${ui.pos === k ? "selected" : ""}>${v}（${k}）</option>`))
      .concat(Object.entries(S.meta.positions).map(([k, v]) => `<option value="${k}" ${ui.pos === k ? "selected" : ""}>${v}</option>`)).join("");
    const leagueOpts = `<option value="">全部联赛</option>` + ((S.status.leagues || []).map((l) => `<option value="${l.id}" ${String(ui.league) === String(l.id) ? "selected" : ""}>${esc(l.short)}</option>`).join(""));
    const roleOpts = `<option value="">全部角色</option>` + S.meta.roles.map((r) => `<option value="${esc(r.key)}" ${ui.role === r.key ? "selected" : ""}>${esc(r.label)}</option>`).join("");
    const tagMenu = S.meta.tags.map((t) => `<label class="${ui.tags.includes(t) ? "on" : ""}"><input type="checkbox" data-tag="${esc(t)}" ${ui.tags.includes(t) ? "checked" : ""} style="display:none">${esc(t)}</label>`).join("");
    const budget = S.status && S.status.budget;
    const budgetHint = budget && budget.transfer_budget_remaining != null
      ? `本队预算：转会 ${fmtMoney(budget.transfer_budget_remaining)} · 周薪空间 ${fmtMoney(budget.wage_room_weekly)}/周`
      : "本队预算数据为空，按声望范围筛选";

    const typeChips = ui.tab === "rank" ? `<div class="flex wrap" style="margin-bottom:10px;gap:6px">
        ${RANK_TYPES.map((t) => `<button class="btn sm ${ui.type === t.id ? "primary" : ""}" data-rtype="${t.id}">${esc(t.label)}</button>`).join("")}
        <span class="grow"></span><span class="small muted" style="max-width:520px">${esc(type.desc)}</span>
        <button class="btn sm" data-act="open-ranking" title="在新窗口打开本榜单">${iconSvg("M14 4h6v6M20 4l-9 9M10 6H5v13h13v-5")} 独立窗口</button>
      </div>` : "";

    const filterBar = `<div class="filters">
      <input class="input" id="p-q" placeholder="搜索姓名 / 俱乐部…" value="${esc(ui.q || "")}" style="width:170px">
      <select class="input" id="p-league">${leagueOpts}</select>
      <select class="input" id="p-pos">${posOpts}</select>
      <select class="input" id="p-role" title="按可踢该角色筛选">${roleOpts}</select>
      <select class="input" id="p-preset" title="推荐预设">${S.meta.presets.map((p) => `<option value="${p.key}" ${S.preset === p.key ? "selected" : ""}>预设：${esc(p.label)}</option>`).join("")}</select>
      <div class="seg" title="星级范围"><button class="${S.scope === "abs" ? "active" : ""}" data-pscope="abs">绝对★</button><button class="${S.scope === "league" ? "active" : ""}" data-pscope="league">联赛内★</button></div>
      <label class="check-pill ${ui.realistic ? "on" : ""}" title="${esc(budgetHint)}；现实目标：身价、周薪与声望均在本队可及范围"><input type="checkbox" id="p-realistic" ${ui.realistic ? "checked" : ""}> 现实目标</label>
      <label class="check-pill ${ui.affordable ? "on" : ""}" title="仅看身价与周薪在本队预算内的球员"><input type="checkbox" id="p-affordable" ${ui.affordable ? "checked" : ""}> 预算内</label>
    </div>
    <div class="filters filters-adv">
      <span class="fg"><span class="lab">年龄</span><input class="input" id="p-age-min" type="number" min="14" max="45" placeholder="最小" value="${esc(ui.age_min || "")}"><span class="dash">–</span><input class="input" id="p-age-max" type="number" min="14" max="45" placeholder="最大" value="${esc(ui.age_max || "")}"></span>
      <span class="fg"><span class="lab">CA</span><input class="input" id="p-ca-min" type="number" min="0" max="200" placeholder="最小" value="${esc(ui.ca_min || "")}"><span class="dash">–</span><input class="input" id="p-ca-max" type="number" min="0" max="200" placeholder="最大" value="${esc(ui.ca_max || "")}"></span>
      <span class="fg"><span class="lab">PA</span><input class="input" id="p-pa-min" type="number" min="0" max="200" placeholder="最小" value="${esc(ui.pa_min || "")}"><span class="dash">–</span><input class="input" id="p-pa-max" type="number" min="0" max="200" placeholder="最大" value="${esc(ui.pa_max || "")}"></span>
      <span class="fg"><span class="lab">成长空间≥</span><input class="input" id="p-gap" type="number" min="0" max="200" value="${esc(ui.gap_min || "")}"></span>
      <span class="fg"><span class="lab">身价≤</span><input class="input" id="p-value" type="number" min="0" step="0.5" placeholder="0.0" value="${esc(ui.value_max || "")}"><span class="unit">M</span></span>
      <span class="fg"><span class="lab">周薪≤</span><input class="input" id="p-wage" type="number" min="0" step="1" placeholder="0" value="${esc(ui.wage_max || "")}"><span class="unit">K</span></span>
      <span class="fg"><span class="lab">合同≤</span><input class="input" id="p-contract" type="number" min="0" step="0.5" placeholder="0" value="${esc(ui.contract_max || "")}"><span class="unit">年</span></span>
      <span class="fg"><select class="input" id="p-foot" title="惯用脚"><option value="">惯用脚不限</option>${[["left", "左脚"], ["right", "右脚"], ["both", "双足"]].map(([k, l]) => `<option value="${k}" ${ui.foot === k ? "selected" : ""}>${l}</option>`).join("")}</select></span>
      <div class="tagpick"><button class="btn sm" id="tag-btn">标签${ui.tags.length ? `（${ui.tags.length}）` : ""} ▾</button><div class="menu" id="tag-menu" style="display:none">${tagMenu}</div></div>
      <span class="fg"><select class="input" id="p-pool" title="候选范围">${[["active", "现役男足（默认）"], ["all", "全部（含退役/女足）"], ["youth", "青年队"], ["free", "自由身"], ["women", "女足"]].map(([k, l]) => `<option value="${k}" ${ui.pool === k ? "selected" : ""}>${l}</option>`).join("")}</select></span>
      <button class="btn sm" id="p-budget-fill" title="${esc(budgetHint)}">按预算填充</button>
      <button class="btn sm ghost" id="p-clear">清空筛选</button>
    </div>`;

    const sortMap = { ca: "ca", pa: "pa", age: "age", score: "score", role: "role", value: "value", wage: "wage", contract: "contract", name: "name" };
    const table = playerTableHtml(res.rows, {
      offset: (res.page - 1) * res.page_size, presetLabel: "推荐（" + presetLabel(S.preset) + "）",
      sortable: sortMap, sort: ui.sort || (ui.tab === "rank" && !ui.sort ? (type.params.sort || "") : (ui.sort || "")),
      order: ui.order || (ui.tab === "rank" && !ui.order ? defaultOrder(type.params.sort || ui.sort) : (ui.order || "desc")),
      cols: ["rank", "name", "club", "pos", "nation", "age", "ca", "score", "stars", "role", "tags", "value", "wage", "contract", "act"],
      tagMax: 3,
    });
    const noteParts = res.note ? String(res.note).split("　|　").filter(Boolean) : [];
    const noteBanner = noteParts.length ? `<div class="banner ${res.realism_applied ? "realism" : ""}"><div class="banner-chips">${noteParts.map((t) => `<span>${esc(t)}</span>`).join("")}</div><span class="grow"></span>${res.realism_applied ? `<button class="btn sm" id="show-all-realistic">查看全体球员</button>` : ""}${res.hidden_active ? `<button class="btn sm" id="show-all-pool">显示全部</button>` : ""}</div>` : "";
    content = `${typeChips}${filterBar}${noteBanner}
      <div class="card" style="padding:8px 12px">
        ${ui.tab === "search" && !ui.q ? `<div class="banner" style="margin:6px 4px">输入中文名、英文名或俱乐部名开始搜索；也可用 <span class="kbd">⌘K</span> 全局搜索。</div>` : ""}
        ${table}
      </div>
      ${pagerHtml(res.page, res.page_size, res.total)}`;

    const html = `<div class="view-inner">
      <div class="section-head" style="margin-bottom:12px"><h2>球员</h2>${seg}<span class="sub">共 ${res.total} 名球员符合条件</span></div>
      ${content}
    </div>`;
    if (!setView(seq, html)) return;

    // bindings
    $$("[data-tab]", el).forEach((b) => b.addEventListener("click", () => { ui.tab = b.dataset.tab; ui.page = 1; saveUi(); render(); }));
    $$("[data-rtype]", el).forEach((b) => b.addEventListener("click", () => { ui.type = b.dataset.rtype; ui.sort = ""; ui.order = ""; ui.page = 1; ui.category = ""; saveUi(); render(); }));
    $$("[data-pscope]", el).forEach((b) => b.addEventListener("click", () => { S.scope = b.dataset.pscope; saveUi(); render(); }));
    const bind = (id, ev, fn) => { const n = $(id, el); if (n) n.addEventListener(ev, fn); };
    const bindField = (id, key, ev) => bind(id, ev || "change", () => { const n = $(id, el); if (!n) return; ui[key] = n.type === "checkbox" ? n.checked : n.value.trim(); ui.page = 1; saveUi(); render(); });
    bind("#p-q", "input", debounce(() => { ui.q = $("#p-q", el).value.trim(); ui.page = 1; if (ui.tab !== "search") { ui.tab = "search"; } saveUi(); render(); }, 280));
    bind("#p-league", "change", () => { ui.league = $("#p-league", el).value; ui.page = 1; saveUi(); render(); });
    bind("#p-pos", "change", () => { ui.pos = $("#p-pos", el).value; ui.page = 1; saveUi(); render(); });
    bind("#p-role", "change", () => { ui.role = $("#p-role", el).value; ui.page = 1; saveUi(); render(); });
    bindField("#p-age-min", "age_min"); bindField("#p-age-max", "age_max");
    bindField("#p-ca-min", "ca_min"); bindField("#p-ca-max", "ca_max");
    bindField("#p-pa-min", "pa_min"); bindField("#p-pa-max", "pa_max");
    bindField("#p-gap", "gap_min");
    bindField("#p-value", "value_max"); bindField("#p-wage", "wage_max"); bindField("#p-contract", "contract_max");
    bindField("#p-foot", "foot");
    bindField("#p-realistic", "realistic", "change");
    bindField("#p-affordable", "affordable", "change");
    bind("#p-pool", "change", () => { ui.pool = $("#p-pool", el).value; ui.page = 1; saveUi(); render(); });
    bind("#p-preset", "change", () => { S.preset = $("#p-preset", el).value; saveUi(); render(); });
    bind("#p-budget-fill", "click", () => {
      const b = S.status && S.status.budget;
      if (!b || b.transfer_budget_remaining == null) { toast("未读取到本队预算"); return; }
      ui.value_max = String(Math.floor(Number(b.transfer_budget_remaining) / 1e5) / 10);
      if (b.wage_room_weekly != null) ui.wage_max = String(Math.round(Number(b.wage_room_weekly) / 1e3));
      ui.realistic = true; ui.affordable = true; ui.page = 1; saveUi(); render();
    });
    bind("#p-clear", "click", () => {
      ui.q = ""; ui.league = ""; ui.pos = ""; ui.role = "";
      ui.age_min = ""; ui.age_max = ""; ui.ca_min = ""; ui.ca_max = ""; ui.pa_min = ""; ui.pa_max = "";
      ui.gap_min = ""; ui.value_max = ""; ui.wage_max = ""; ui.contract_max = ""; ui.foot = "";
      ui.realistic = false; ui.affordable = false;
      ui.tags = []; ui.pool = "active"; ui.page = 1; ui.sort = ""; ui.order = ""; ui.sortUser = false; saveUi(); render();
    });
    bind("#tag-btn", "click", (e) => { e.stopPropagation(); const m = $("#tag-menu", el); m.style.display = m.style.display === "none" ? "flex" : "none"; });
    $$("#tag-menu input", el).forEach((c) => c.addEventListener("change", () => { const t = c.dataset.tag; if (c.checked) { if (!ui.tags.includes(t)) ui.tags.push(t); } else ui.tags = ui.tags.filter((x) => x !== t); ui.page = 1; saveUi(); render(); }));
    const sa = $("#show-all-pool", el); if (sa) sa.addEventListener("click", () => { ui.pool = "all"; ui.page = 1; saveUi(); render(); });
    const sr = $("#show-all-realistic", el); if (sr) sr.addEventListener("click", () => { ui.realistic = false; ui.affordable = false; ui.page = 1; saveUi(); render(); });
    // sort headers
    $$("th.sortable", el).forEach((th) => th.addEventListener("click", () => {
      const key = th.dataset.sort;
      if (ui.sort === key) ui.order = (ui.order === "desc" || !ui.order) ? "asc" : "desc"; else { ui.sort = key; ui.order = key === "name" || key === "age" ? "asc" : "desc"; }
      ui.sortUser = true; ui.page = 1; saveUi(); render();
    }));
    // pager
    $$("[data-page]", el).forEach((b) => b.addEventListener("click", () => { ui.page = Math.max(1, Number(b.dataset.page)); saveUi(); render(); el.scrollTop = 0; }));
    const ps = $("[data-pagesize]", el); if (ps) ps.addEventListener("change", () => { ui.page_size = Number(ps.value); ui.page = 1; saveUi(); render(); });
    const op = el.querySelector('[data-act="open-ranking"]');
    if (op) op.addEventListener("click", (e) => {
      e.stopPropagation();
      const p = new URLSearchParams({ tab: "rank", type: ui.type, preset: S.preset, scope: S.scope, page_size: 100 });
      if (ui.pos) p.set("pos", ui.pos);
      if (ui.role) p.set("role", ui.role);
      window.open("/ranking?" + p.toString() + "#/players?tab=rank&type=" + ui.type, "_blank", "width=1280,height=860");
    });
  }
  function defaultOrder(sort) { return ["name", "age", "contract"].includes(sort) ? "asc" : "desc"; }

  async function viewLeagueTab(el, seq) {
    const ui = S.ui.players;
    const seg = `<div class="seg">${[["rank", "排行"], ["league", "联赛"], ["search", "搜索"]].map(([k, l]) => `<button class="${ui.tab === k ? "active" : ""}" data-tab="${k}">${l}</button>`).join("")}</div>`;
    if (!ui.leagueId) {
      const data = await api("/leagues");
      if (seq !== S.renderSeq) return;
      const html = `<div class="view-inner">
        <div class="section-head" style="margin-bottom:12px"><h2>球员 · 联赛</h2>${seg}<span class="sub">共 ${data.leagues.length} 个联赛</span></div>
        <div class="league-grid">${data.leagues.map((l) => `<div class="league-card" data-league="${l.id}">
          <div class="ln">${esc(l.short)}</div><div class="ls">${esc(l.name)}</div>
          <div class="brand" style="padding:0;gap:0"><div class="big">${l.avg_ca == null ? "—" : n1(l.avg_ca)}</div></div>
          <div class="ls">俱乐部平均 CA · ${l.club_count} 家俱乐部</div>
        </div>`).join("")}</div></div>`;
      if (!setView(seq, html)) return;
      $$("[data-tab]", el).forEach((b) => b.addEventListener("click", () => { ui.tab = b.dataset.tab; ui.page = 1; saveUi(); render(); }));
      $$("[data-league]", el).forEach((c) => c.addEventListener("click", () => { ui.leagueId = c.dataset.league; saveUi(); render(); }));
      return;
    }
    const data = await api("/league/" + ui.leagueId, { params: { preset: S.preset, star_scope: S.scope } });
    if (seq !== S.renderSeq) return;
    const lg = data.league;
    const table = data.table.map((r) => `<tr data-club="${r.club_uid || ""}" style="${r.is_managed ? "background:var(--accent-soft)" : ""}">
      <td class="num"><b>${r.position}</b></td><td class="name"><div class="club-cell">${r.club_uid ? crestHtml(r.club_uid, r.club) : ""}<span>${esc(r.club)}</span></div> ${r.is_managed ? '<span class="pill blue">我的球队</span>' : ""}</td>
      <td class="num">${r.played}</td><td class="num">${r.won}</td><td class="num">${r.drawn}</td><td class="num">${r.lost}</td><td class="num">${r.gf}:${r.ga}</td><td class="num"><b>${r.points}</b></td>
      <td class="num">${r.avg_ca == null ? "—" : n1(r.avg_ca)}</td><td class="num">${r.avg_age == null ? "—" : r.avg_age}</td></tr>`).join("");
    const clubsHtml = data.clubs.map((c) => `<tr data-club="${c.uid}">
      <td class="name"><div class="club-cell">${crestHtml(c.uid, c.short || c.name)}<span>${esc(c.name)}</span></div></td><td class="num">${c.avg_ca == null ? "—" : n1(c.avg_ca)}</td><td class="num">${c.avg_age == null ? "—" : c.avg_age}</td><td class="num">${c.max_ca || "—"}</td><td class="num">${c.reputation == null ? "—" : c.reputation}</td><td class="num">${fmtMoney(c.value_sum)}</td></tr>`).join("");
    const html = `<div class="view-inner">
      <div class="section-head" style="margin-bottom:12px"><h2>球员 · 联赛</h2>${seg}<span class="grow"></span>
        <button class="btn sm" id="lg-back">← 全部联赛</button>
      </div>
      <div class="club-head"><div class="crest crest-fallback">${esc((lg.short || "?").slice(0, 1))}</div><div><h1>${esc(lg.short)}</h1><div class="sub">${esc(lg.name)} · ${lg.club_count} 家俱乐部 · 平均 CA ${lg.avg_ca == null ? "—" : n1(lg.avg_ca)}</div></div>
      <div class="grow"></div><div class="flex wrap"><select class="input" id="lg-club">${data.clubs.map((c) => `<option value="${c.uid}">${esc(c.short)}</option>`).join("")}</select><button class="btn" id="lg-go">查看俱乐部阵容</button></div></div>
      <div class="two-col" style="margin-top:16px">
        <div class="card tight"><div class="section-head"><h2>积分榜</h2></div>
          <div class="table-wrap"><table class="tb compact"><thead><tr><th class="num">#</th><th>俱乐部</th><th class="num">赛</th><th class="num">胜</th><th class="num">平</th><th class="num">负</th><th class="num">进:失</th><th class="num">分</th><th class="num">均CA</th><th class="num">均龄</th></tr></thead><tbody>${table || `<tr><td colspan="10"><div class="empty">积分榜数据加载中</div></td></tr>`}</tbody></table></div>
        </div>
        <div class="card tight"><div class="section-head"><h2>俱乐部</h2><span class="sub">按平均 CA 排序</span></div>
          <div class="table-wrap" style="max-height:420px"><table class="tb compact"><thead><tr><th>俱乐部</th><th class="num">均CA</th><th class="num">均龄</th><th class="num">最高CA</th><th class="num">声望</th><th class="num">总身价</th></tr></thead><tbody>${clubsHtml}</tbody></table></div>
        </div>
      </div>
      <div class="section"><div class="section-head"><h2>联赛前 12（按${esc(presetLabel(S.preset))}）</h2></div>
        <div class="card" style="padding:8px 10px">${playerTableHtml(data.top_players, { cols: ["rank", "name", "club", "pos", "age", "ca", "score", "stars", "role", "tags", "act"], presetLabel: presetLabel(S.preset) })}</div>
      </div>
    </div>`;
    if (!setView(seq, html)) return;
    $$("[data-tab]", el).forEach((b) => b.addEventListener("click", () => { ui.tab = b.dataset.tab; saveUi(); render(); }));
    const bk = $("#lg-back", el); if (bk) bk.addEventListener("click", () => { ui.leagueId = ""; saveUi(); render(); });
    const lgGo = $("#lg-go", el); if (lgGo) lgGo.addEventListener("click", () => go("#/overview?club=" + $("#lg-club", el).value));
    $$("[data-club]", el).forEach((r) => r.addEventListener("click", (e) => { if (e.target.closest("[data-act]")) return; const uid = r.dataset.club; if (uid) go("#/overview?club=" + uid); }));
  }

  // ------------------------------------------------------------------ staff
  async function viewStaff(el, params, seq) {
    const ui = S.ui.staff;
    if (params.view) ui.view = params.view;
    if (params.job) ui.job = params.job;
    saveUi();
    const seg = `<div class="seg">${[["my", "我的职员"], ["hire", "雇佣推荐"], ["replace", "替代建议"]].map(([k, l]) => `<button class="${ui.view === k ? "active" : ""}" data-sview="${k}">${l}</button>`).join("")}</div>`;
    let body = "";
    if (ui.view === "my") {
      const catSeg = `<button class="btn sm ${!ui.category ? "primary" : ""}" data-cat="">全部</button>` + (S.meta.job_categories || []).map((c) => `<button class="btn sm ${ui.category === c ? "primary" : ""}" data-cat="${esc(c)}">${esc(c)}</button>`).join("");
      const qparams = { view: "my", q: ui.q, category: ui.category };
      const data = await api("/staff", { params: qparams });
      if (seq !== S.renderSeq) return;
      const groups = S.meta.job_categories || [];
      const byCat = {}; groups.forEach((g) => byCat[g] = []);
      data.rows.forEach((r) => { const c = byCat[r.job_category] ? r.job_category : "其他"; (byCat[c] = byCat[c] || []).push(r); });
      body = `<div class="filters"><input class="input" id="s-q" placeholder="搜索职员…" value="${esc(ui.q || "")}" style="width:200px"><div class="jobbar" style="margin:0">${catSeg}</div>
        <span class="grow"></span><span class="small muted">共 ${data.total} 人</span></div>
        ${data.note ? `<div class="banner"><span>${esc(data.note)}</span></div>` : ""}
        ${data.weak && data.weak.length ? `<div class="banner warn"><span>薄弱岗位（评分 &lt;75）：${data.weak.slice(0, 5).map((r) => esc(r.name + " · " + r.job_label + " " + n1(r.score))).join("；")}</span><span class="grow"></span><button class="btn sm" data-sview="replace">查看替代建议</button></div>` : ""}
        ${groups.map((g) => byCat[g] && byCat[g].length ? `<div class="group-head">${esc(g)}<span class="cnt">${byCat[g].length} 人</span></div><div class="card" style="padding:8px 10px">${staffTableHtml(byCat[g], {})}</div>` : "").join("")}
        ${byCat["其他"] && byCat["其他"].length ? `<div class="group-head">其他</div><div class="card" style="padding:8px 10px">${staffTableHtml(byCat["其他"], {})}</div>` : ""}`;
    } else if (ui.view === "hire") {
      const jobOpts = S.meta.jobs.map((j) => `<option value="${j.job}" ${ui.job === j.job ? "selected" : ""}>${esc(j.category)} · ${esc(j.label)}</option>`).join("");
      const qparams = { view: "hire", job: ui.job, free_only: ui.freeOnly ? 1 : 0, realistic: ui.realistic ? 1 : 0, q: ui.q, page: ui.page, page_size: 50, sort: ui.sort, order: ui.order };
      const data = await api("/staff", { params: qparams });
      if (seq !== S.renderSeq) return;
      const rctx = data.realism_ctx || {};
      const rnote = rctx.club_short ? `本队「${esc(rctx.club_short)}」声望 ${rctx.club_rep || "—"}${rctx.has_budget ? ` · 转会预算 ${fmtMoney(rctx.transfer_budget)} · 周薪空间 ${fmtMoney(rctx.wage_room)}/周` : " · 声望范围"}` : "";
      body = `<div class="filters">
          <span class="lab">目标岗位</span><select class="input" id="s-job">${jobOpts}</select>
          <label class="small flex" style="gap:8px"><input type="checkbox" id="s-free" ${ui.freeOnly ? "checked" : ""}> 仅自由身</label>
          <label class="check-pill ${ui.realistic ? "on" : ""}" title="仅显示声望与周薪在本队可及范围内的职员"><input type="checkbox" id="s-realistic" ${ui.realistic ? "checked" : ""}> 仅现实候选</label>
          <input class="input" id="s-q" placeholder="搜索职员 / 俱乐部…" value="${esc(ui.q || "")}" style="width:190px">
          <span class="grow"></span>
          <select class="input" id="s-sort">${[["score", "按综合评分"], ["game", "按游戏评级"], ["custom", "按岗位适配"], ["wage", "按周薪"], ["age", "按年龄"]].map(([k, l]) => `<option value="${k}" ${ui.sort === k ? "selected" : ""}>${l}</option>`).join("")}</select>
          <button class="btn sm" id="s-order">${ui.order === "asc" ? "升序 ↑" : "降序 ↓"}</button>
        </div>
        <div class="banner"><div class="banner-chips"><span>岗位：${esc(data.job_label)}</span>${rnote ? `<span>${rnote}</span>` : ""}${data.realistic_only && data.hidden_unrealistic ? `<span>已隐藏 ${data.hidden_unrealistic} 名超出范围候选</span>` : ""}<span>共 ${data.total} 人</span></div></div>
        <div class="card" style="padding:8px 12px">${staffTableHtml(data.rows, { rank: true, showCurrent: true })}</div>
        ${pagerHtml(data.page, data.page_size, data.total)}`;
    } else {
      const data = await api("/staff", { params: { view: "replace", realistic: ui.realistic ? 1 : 0 } });
      if (seq !== S.renderSeq) return;
      const rctx = data.realism_ctx || {};
      body = `<div class="filters">
          <label class="check-pill ${ui.realistic ? "on" : ""}" title="仅显示俱乐部声望与周薪在本队可及范围的候选"><input type="checkbox" id="s-realistic" ${ui.realistic ? "checked" : ""}> 仅现实候选</label>
          <span class="small muted">在岗评分与候选对比（角色差相对当前最佳）${rctx.club_short ? ` · 本队「${esc(rctx.club_short)}」声望 ${rctx.club_rep || "—"}` : ""}</span>
        </div>
        <div class="banner"><span>共 ${data.groups.length} 个可提升岗位</span></div>
        ${data.groups.length ? data.groups.map((g) => `<div class="card tight" style="margin-top:12px">
          <div class="section-head"><h2>${esc(g.job_label)}</h2><span class="sub">${esc(g.category || "")} · 当前最佳 ${n1(g.best_current)} · 现实候选 ${g.candidates_total != null ? g.candidates_total : g.candidates.length} 人</span></div>
          <div class="replace-grid">
            <div><h3 class="small muted" style="margin:0 0 4px">在岗</h3>${staffTableHtml(g.current, {})}</div>
            <div><h3 class="small muted" style="margin:0 0 4px">替代候选（按提升幅度）</h3>
              <div class="table-wrap"><table class="tb compact replace-cand"><thead><tr><th>候选</th><th>现俱乐部/岗位</th><th class="num">评分</th><th class="num">差值</th><th class="num">周薪</th><th></th></tr></thead><tbody>
              ${g.candidates.map((c) => `<tr data-staff="${c.uid}" data-job="${esc(g.job || "")}"><td class="name"><div class="name-cell">${avatarHtml(c.uid, c.name, "mid")}<div class="name-txt"><div>${esc(c.name)}${c.free_agent ? ' <span class="pill green">自由身</span>' : ""}${c.realistic === false ? ` <span class="pill orange" title="${esc((c.unrealistic_reasons || []).join(" · "))}">超出范围</span>` : ""}</div><div class="sub">${esc(c.name_en || "")}</div></div></div></td><td><div>${esc(c.club_short || c.club || "自由身")}</div><div class="sub">${esc(c.current_job_label || "")}</div></td><td class="num"><b>${n1(c.score)}</b></td><td class="num"><span class="pill green">+${n1(c.delta)}</span></td><td class="num">${c.wage == null ? "—" : fmtMoney(c.wage)}</td><td>${rowActions({ uid: c.uid, name: c.name }, "staff")}</td></tr>`).join("")}
              </tbody></table></div>
            </div>
          </div></div>`).join("") : `<div class="empty">当前条件下候选名单为空，可关闭「仅现实候选」查看全部。</div>`}`;
    }
    const html = `<div class="view-inner">
      <div class="section-head" style="margin-bottom:12px"><h2>职员</h2>${seg}<span class="sub">岗位模板覆盖 ${S.meta.jobs.length} 类可聘岗位</span></div>
      ${body}
    </div>`;
    if (!setView(seq, html)) return;
    $$("[data-sview]", el).forEach((b) => b.addEventListener("click", () => { ui.view = b.dataset.sview; ui.page = 1; saveUi(); render(); }));
    $$("[data-cat]", el).forEach((b) => b.addEventListener("click", () => { ui.category = b.dataset.cat; saveUi(); render(); }));
    const bq = (id, ev, fn) => { const n = $(id, el); if (n) n.addEventListener(ev, fn); };
    bq("#s-q", "input", debounce(() => { ui.q = $("#s-q", el).value.trim(); ui.page = 1; saveUi(); render(); }, 300));
    bq("#s-job", "change", () => { ui.job = $("#s-job", el).value; ui.page = 1; saveUi(); render(); });
    bq("#s-free", "change", () => { ui.freeOnly = $("#s-free", el).checked; ui.page = 1; saveUi(); render(); });
    bq("#s-realistic", "change", () => { ui.realistic = $("#s-realistic", el).checked; ui.page = 1; saveUi(); render(); });
    bq("#s-sort", "change", () => { ui.sort = $("#s-sort", el).value; ui.page = 1; saveUi(); render(); });
    bq("#s-order", "click", () => { ui.order = ui.order === "asc" ? "desc" : "asc"; saveUi(); render(); });
    $$("[data-page]", el).forEach((b) => b.addEventListener("click", () => { ui.page = Math.max(1, Number(b.dataset.page)); saveUi(); render(); el.scrollTop = 0; }));
  }

  // ------------------------------------------------------------------ watchlist
  async function viewWatchlist(el, params, seq) {
    const wl = await api("/watchlist");
    if (seq !== S.renderSeq) return;
    S.watchlist = wl; syncWlSet();
    const ui = S.ui.watch;
    const groups = ["全部"].concat(wl.groups || []);
    let items = wl.items || [];
    if (ui.group && ui.group !== "全部") items = items.filter((x) => (x.group || "默认") === ui.group);
    const players = items.filter((x) => x.type !== "staff"), staff = items.filter((x) => x.type === "staff");
    const chips = groups.map((g) => `<button class="btn sm ${ui.group === g ? "primary" : ""}" data-wgroup="${esc(g)}">${esc(g)}${g === "全部" ? `（${wl.items.length}）` : ""}</button>`).join("");
    const itemHtml = (it) => {
      if (it.missing) return `<div class="wl-item"><div class="w-name">${esc(it.name || it.uid)}</span></div><span class="pill red">当前存档中不存在</span><button class="btn sm" data-wremove="${it.uid}">移除</button></div>`;
      const r = it.row;
      const ch = it.change || {};
      const isStaff = it.type === "staff";
      return `<div class="wl-item">
        <div class="w-name" style="cursor:pointer" data-${isStaff ? "staff" : "player"}="${r.uid}">${esc(r.name)}<div class="sub small muted">${esc(isStaff ? (r.job_label || "") + " · " + (r.club_short || r.club || "自由身") : r.club + " · " + r.pos_zh + " · " + r.age + "岁")}</div></div>
        ${isStaff ? `<div class="small">评分 <b>${n1(r.score)}</b> · ${starsHtml(r.stars, "var(--orange)")}</div>` : `<div class="small">CA <b>${r.ca == null ? "—" : r.ca}</b> · PA <b>${r.pa == null ? "—" : r.pa}</b> · 评分 <b>${n1(r.score)}</b> · ${starsHtml(r.stars.rec, "var(--accent)")}</div>`}
        ${!isStaff && (ch.ca || ch.pa || ch.club_moved) ? `<span class="pill purple">变化：${ch.ca ? "CA " + (ch.ca > 0 ? "+" + ch.ca : ch.ca) : ""}${ch.pa ? " PA " + (ch.pa > 0 ? "+" + ch.pa : ch.pa) : ""}${ch.club_moved ? " 转会" : ""}</span>` : (r.dca ? `<span class="pill purple">CA ${r.dca > 0 ? "+" + r.dca : r.dca}</span>` : "")}
        <div class="tags">${tagsHtml(r.tags, 3)}</div>
        <div class="wl-actions">
          <select class="input" data-wgroup-sel="${it.uid}" style="height:26px;font-size:12px">${(wl.groups || []).map((g) => `<option ${((it.group || "默认") === g) ? "selected" : ""}>${esc(g)}</option>`).join("")}</select>
          <input class="input wl-note" data-wnote="${it.uid}" placeholder="备注…" value="${esc(it.note || "")}" style="height:26px;font-size:12px;width:170px">
          <button class="btn sm" data-wremove="${it.uid}">移除</button>
        </div>
      </div>`;
    };
    const html = `<div class="view-inner">
      <div class="section-head" style="margin-bottom:12px"><h2>关注名单</h2><div class="flex wrap">${chips}</div><span class="grow"></span>
        ${S.compare.length ? `<span class="small muted">对比篮子：${S.compare.length}/4</span><button class="btn sm primary" data-act="go" data-hash="#/compare">开始对比</button><button class="btn sm" id="clear-compare">清空对比</button>` : `<span class="small muted">在列表里点“对比”图标加入对比（最多 4 人）</span>`}
      </div>
      ${wl.changed_count ? `<div class="banner"><span>有 ${wl.changed_count} 名关注对象在上次刷新中发生变化（CA、PA 与转会）</span></div>` : ""}
      <div class="card" style="padding:4px 6px">
        ${players.length ? players.map(itemHtml).join("") : `<div class="empty"><div class="big">☆</div>在球员列表、最佳阵容或球员详情中点击星标即可关注</div>`}
      </div>
      ${staff.length ? `<div class="section"><div class="section-head"><h2>关注的职员</h2></div><div class="card" style="padding:4px 6px">${staff.map(itemHtml).join("")}</div></div>` : ""}
    </div>`;
    if (!setView(seq, html)) return;
    $$("[data-wgroup]", el).forEach((b) => b.addEventListener("click", () => { ui.group = b.dataset.wgroup; render(); }));
    $$("[data-wgroup-sel]", el).forEach((s) => s.addEventListener("change", async () => {
      const uid = s.dataset.wgroupSel; const it = (wl.items || []).find((x) => String(x.uid) === uid) || {};
      await api("/watchlist", { method: "POST", body: { action: "add", uid, type: it.type || "player", group: s.value, note: it.note || "", priority: it.priority || 0 } });
      toast("已移动到分组：" + s.value); await refreshWatchlist(); render();
    }));
    $$("[data-wnote]", el).forEach((inp) => inp.addEventListener("change", async () => {
      const uid = inp.dataset.wnote; const it = (wl.items || []).find((x) => String(x.uid) === uid) || {};
      await api("/watchlist", { method: "POST", body: { action: "add", uid, type: it.type || "player", group: it.group || "默认", note: inp.value, priority: it.priority || 0 } });
      toast("备注已保存"); await refreshWatchlist();
    }));
    $$("[data-wremove]", el).forEach((b) => b.addEventListener("click", async (e) => {
      e.stopPropagation();
      await api("/watchlist", { method: "POST", body: { action: "remove", uid: b.dataset.wremove } });
      toast("已移除"); await refreshWatchlist(); updateTopbar(); render();
    }));
    const cc = $("#clear-compare", el); if (cc) cc.addEventListener("click", () => { S.compare = []; saveUi(); updateTopbar(); render(); });
  }

  // ------------------------------------------------------------------ compare
  async function viewCompare(el, params, seq) {
    let uids = S.compare.slice();
    if (params.uids) uids = params.uids.split(",").map((x) => Number(x)).filter(Boolean);
    if (!uids.length) {
      el.innerHTML = `<div class="view-inner"><div class="section-head"><h2>球员对比</h2></div><div class="card"><div class="empty"><div class="big">⇄</div>从球员列表、最佳阵容或关注名单加入对比（最多 4 人）<div style="margin-top:16px"><button class="btn primary" data-act="go" data-hash="#/players">去选球员</button></div></div></div></div>`;
      return;
    }
    const data = await api("/compare", { params: { uids: uids.join(","), preset: S.preset, star_scope: S.scope } });
    if (seq !== S.renderSeq) return;
    const ps = data.players;
    const n = ps.length;
    const names = ps.map((p) => p.row.name);
    const bestOf = (vals, higherBetter) => {
      const nums = vals.map((v) => (v == null ? null : Number(v)));
      const valid = nums.filter((v) => v != null);
      if (!valid.length) return { best: new Set(), worst: new Set() };
      const mx = Math.max(...valid), mn = Math.min(...valid);
      if (mx === mn) return { best: new Set(), worst: new Set() };
      const best = new Set(), worst = new Set();
      nums.forEach((v, i) => {
        if (v == null) return;
        const isBest = higherBetter ? v === mx : v === mn;
        const isWorst = higherBetter ? v === mn : v === mx;
        if (isBest) best.add(i); if (isWorst) worst.add(i);
      });
      return { best, worst };
    };
    const cmpRow = (label, vals, higherBetter, fmt) => {
      const { best, worst } = bestOf(vals, higherBetter !== false);
      return `<tr><td class="rowlab">${esc(label)}</td>${vals.map((v, i) => `<td class="${best.has(i) ? "best" : worst.has(i) ? "worst" : ""}">${v == null ? "—" : esc(fmt ? fmt(v) : v)}</td>`).join("")}</tr>`;
    };
    // conclusion
    const top = ps.map((p) => ({ name: p.row.name, score: p.row.score || 0, role: p.row.role_score || 0, ca: p.row.ca || 0, pa: p.row.pa || 0 })).sort((a, b) => b.score - a.score);
    const lead = top[0], tail = top[top.length - 1];
    const diffTxt = (k, label) => { const a = ps[0], b = ps[1]; if (!b || !a) return ""; const d = (a.row[k] || 0) - (b.row[k] || 0); return Math.abs(d) >= 2 ? `${a.row.name} ${label}${d > 0 ? "高" : "低"} ${Math.abs(Math.round(d))}` : ""; };
    const diffs = [diffTxt("role_score", "角色分"), diffTxt("ca", "CA"), diffTxt("pa", "PA"), diffTxt("ready", "即战力")].filter(Boolean);
    const concl = `${lead.name} 综合评分最高（${n1(lead.score)}）${ps.length > 1 && diffs.length ? "；" + diffs.join("，") : ""}${ps.length > 1 && !diffs.length ? "；对比双方关键指标接近" : ""}。`;
    const attrCats = [
      ["技术", ["corners", "crossing", "dribbling", "finishing", "first_touch", "free_kick_taking", "heading", "long_shots", "long_throws", "marking", "passing", "penalty_taking", "tackling", "technique", "throwing"]],
      ["精神", ["aggression", "anticipation", "bravery", "composure", "concentration", "decisions", "determination", "flair", "leadership", "off_the_ball", "positioning", "teamwork", "vision", "work_rate", "consistency", "important_matches"]],
      ["身体", ["acceleration", "agility", "balance", "jumping_reach", "natural_fitness", "pace", "stamina", "strength"]],
      ["门将", ["aerial_reach", "command_of_area", "communication", "eccentricity", "handling", "kicking", "one_on_ones", "punching", "reflexes", "rushing_out"]],
      ["隐藏", ["dirtiness", "injury_proneness", "versatility"]],
    ];
    const PER_ZH = { adaptability: "适应力", ambition: "雄心", loyalty: "忠诚", pressure: "抗压", professionalism: "职业素养", sportsmanship: "体育精神", temperament: "情绪", controversy: "争议" };
    const attrZh = S.meta.attr_zh;
    let attrHtml = "";
    attrCats.forEach(([cat, keys]) => {
      const rows = keys.map((k) => {
        const vals = ps.map((p) => p.attrs[k]);
        return cmpRow(attrZh[k] || k, vals, true, (v) => Math.round(v));
      }).join("");
      attrHtml += `<div class="group-head" style="margin-top:14px">${cat}</div><div class="card tight"><table class="cmp-table"><tbody>${rows}</tbody></table></div>`;
    });
    const persRows = Object.keys(PER_ZH).map((k) => cmpRow(PER_ZH[k], ps.map((p) => p.personality[k]), true, (v) => Math.round(v))).join("");
    const featRows = [["角色契合", "role"], ["CA", "ca"], ["成长空间", "growth"], ["精神", "mental"], ["耐久", "durability"], ["身体", "physical"], ["性价比效率", "cost"]].map(([l, k]) => cmpRow(l, ps.map((p) => p.features[k]), true, (v) => n1(v))).join("");
    const baseRows = [
      cmpRow("位置", ps.map((p) => p.row.pos_zh), true),
      cmpRow("国籍", ps.map((p) => (p.row.nation || "—") + ((p.row.second_nations || []).length ? " / " + p.row.second_nations.join("、") : "")), true),
      cmpRow("青训资格", ps.map((p) => (p.row.hg ? "本队青训" : (p.row.hg_nation ? "本国青训" : "—"))), true),
      cmpRow("年龄", ps.map((p) => p.row.age), false, (v) => v + "岁"),
      cmpRow("CA", ps.map((p) => p.row.ca), true, (v) => Math.round(v)),
      cmpRow("PA", ps.map((p) => p.row.pa), true, (v) => Math.round(v)),
      cmpRow("预设分（" + presetLabel(S.preset) + "）", ps.map((p) => p.row.score), true, (v) => n1(v)),
      cmpRow("即战力", ps.map((p) => p.row.ready), true, (v) => n1(v)),
      cmpRow("潜力", ps.map((p) => p.row.potential), true, (v) => n1(v)),
      cmpRow("最佳角色", ps.map((p) => p.row.role_score), true, (v) => n1(v)),
      cmpRow("推荐★（" + (S.scope === "abs" ? "绝对" : "联赛内") + "）", ps.map((p) => p.stars_abs ? (S.scope === "abs" ? p.stars_abs : p.stars_league) : null), true, (v) => v ? "★ " + (v[S.preset] || v.balanced || 0).toFixed(1) : "—"),
      cmpRow("身价", ps.map((p) => p.value), true, fmtMoney),
      cmpRow("周薪", ps.map((p) => p.wage), false, (v) => v == null ? "—" : fmtMoney(v) + "/周"),
      cmpRow("合同剩余", ps.map((p) => p.contract_years), true, (v) => n1(v) + "年"),
    ].join("");
    const html = `<div class="view-inner">
      <div class="section-head" style="margin-bottom:12px"><h2>球员对比</h2><span class="sub">${n} 人 · 预设「${esc(presetLabel(S.preset))}」 · 星级范围「${S.scope === "abs" ? "绝对" : "联赛内"}」 · 绿色标记每行最优</span><span class="grow"></span>
        <button class="btn sm" data-act="go" data-hash="#/watchlist">回到关注名单</button></div>
      <div class="banner"><span>结论：${esc(concl)}</span></div>
      <div class="card tight"><div class="compare-head" style="gap:18px;flex-wrap:wrap">
        ${ps.map((p) => `<div class="flex" style="align-items:flex-start"><div><div style="font-weight:700;font-size:15px;cursor:pointer" data-player="${p.row.uid}">${esc(p.row.name)}</div><div class="small muted">${esc(p.row.club)} · ${esc(p.row.pos_zh)} · ${p.row.age}岁 · CA ${p.row.ca == null ? "—" : p.row.ca} · PA ${p.row.pa == null ? "—" : p.row.pa}</div><div class="small muted">${esc(p.row.role)} · 评分 ${n1(p.row.score)}</div></div></div>`).join("")}
      </div></div>
      <div class="two-col" style="margin-top:14px">
        <div class="card tight"><div class="section-head"><h2>基础对比</h2></div><table class="cmp-table"><thead><tr><th class="rowlab"></th>${names.map((x) => `<th>${esc(x)}</th>`).join("")}</tr></thead><tbody>${baseRows}</tbody></table></div>
        <div class="card tight"><div class="section-head"><h2>评分特征拆解</h2><span class="sub">预设 = 特征加权平均</span></div><table class="cmp-table"><tbody>${featRows}</tbody></table></div>
      </div>
      ${attrHtml}
      <div class="group-head" style="margin-top:14px">性格</div><div class="card tight"><table class="cmp-table"><tbody>${persRows}</tbody></table></div>
    </div>`;
    if (!setView(seq, html)) return;
  }

  // ------------------------------------------------------------------ settings
  async function viewSettings(el, params, seq) {
    const [cfg, st] = await Promise.all([api("/config"), Promise.resolve(S.status)]);
    if (seq !== S.renderSeq) return;
    const s = cfg.settings;
    const saves = st.saves || [];
    const modeOpts = [["month", "按游戏月份（默认）", "跨游戏月自动重算；同月新存档仅提示"], ["always", "每次存档刷新", "检测到新存档即完整重算"], ["manual", "仅手动刷新", "新存档到达时提示，由你手动刷新"]];
    const b = st.budget || {};
    const warns = st.warnings || [];
    const html = `<div class="view-inner" style="max-width:980px">
      <div class="section-head"><h2>设置</h2><span class="sub">设置保存在本机</span></div>

      <div class="card"><div class="section-head"><h2>存档</h2><span class="sub">扫描目录：${esc(st.games_dir || "")}</span></div>
        <div class="card tight" style="box-shadow:none;background:var(--secondarySystemBackground);border:0">
          ${saves.map((sv) => `<div class="save-row">
            <input type="radio" name="savepick" value="${esc(sv.path)}" ${sv.selected ? "checked" : ""}>
            <div><div style="font-weight:600">${esc(sv.name)} ${sv.is_backup ? '<span class="pill plain">备份</span>' : ""}</div><div class="small muted">${sv.size_mb} MB · 修改于 ${esc(sv.mtime.replace("T", " "))}</div></div>
            <span class="grow"></span>${sv.selected ? '<span class="pill blue">当前</span>' : ""}
          </div>`).join("") || `<div class="muted small">扫描目录中无 .fm 存档</div>`}
        </div>
        <div class="flex" style="margin-top:16px"><button class="btn primary" id="apply-save">切换所选存档并解析</button><span class="small muted">切换后完整重新解析（约 30 秒），存档保持原样</span></div>
      </div>

      <div class="card"><div class="section-head"><h2>刷新</h2><span class="sub">待机时每 ${s.poll_interval} 秒检查一次存档时间戳</span></div>
        ${modeOpts.map(([k, l, d]) => `<label class="flex" style="align-items:flex-start;padding:8px 0;cursor:pointer"><input type="radio" name="rmode" value="${k}" ${s.refresh_mode === k ? "checked" : ""}><div><div style="font-weight:600">${l}</div><div class="small muted">${d}</div></div></label>`).join("")}
        <div class="hr"></div>
        <div class="flex"><span class="small muted">检查间隔</span><select class="input" id="poll-sel">${[3, 5, 10, 15, 30].map((x) => `<option value="${x}" ${Number(s.poll_interval) === x ? "selected" : ""}>${x} 秒</option>`).join("")}</select><span class="small muted">仅检查时间戳</span></div>
      </div>

      <div class="card"><div class="section-head"><h2>界面与默认项</h2></div>
        <div class="two-col">
          <div><div class="small muted" style="margin-bottom:8px">主题</div>
            <div class="seg" id="theme-seg">${[["system", "跟随系统"], ["light", "浅色"], ["dark", "深色"]].map(([k, l]) => `<button class="${(S.theme === k) ? "active" : ""}" data-theme-set="${k}">${l}</button>`).join("")}</div></div>
          <div><div class="small muted" style="margin-bottom:8px">默认推荐预设</div><select class="input" id="def-preset">${S.meta.presets.map((p) => `<option value="${p.key}" ${s.default_preset === p.key ? "selected" : ""}>${esc(p.label)}</option>`).join("")}</select></div>
          <div><div class="small muted" style="margin-bottom:8px">默认星级范围</div><div class="seg" id="scope-seg">${[["abs", "绝对星级"], ["league", "联赛内星级"]].map(([k, l]) => `<button class="${s.star_scope === k ? "active" : ""}" data-def-scope="${k}">${l}</button>`).join("")}</div></div>
          <div><div class="small muted" style="margin-bottom:8px">快捷提示</div><div class="small muted"><span class="kbd">⌘K</span>/<span class="kbd">/</span> 搜索命令 · <span class="kbd">R</span> 刷新 · <span class="kbd">Esc</span> 关闭 · <span class="kbd">W</span> 关注选中球员</div></div>
        </div>
      </div>

      <div class="card"><div class="section-head"><h2>预算</h2><span class="sub">随存档刷新自动更新</span></div>
        ${b.transfer_budget_remaining != null ? `<div class="stat-grid">
          <div class="stat"><div class="v">${fmtMoney(b.transfer_budget_remaining)}</div><div class="t">转会预算余额</div></div>
          <div class="stat"><div class="v">${fmtMoney(b.wage_room_weekly)}</div><div class="t">周薪空间 / 周</div></div>
          <div class="stat"><div class="v">${fmtMoney(b.wage_budget_weekly)}</div><div class="t">周薪预算 / 周</div></div>
          <div class="stat"><div class="v">${fmtMoney(b.wage_payroll_weekly)}</div><div class="t">当前工资单 / 周</div></div>
          <div class="stat"><div class="v">${fmtMoney(b.balance)}</div><div class="t">俱乐部余额</div></div>
          <div class="stat"><div class="v">${esc(b.month || "—")}</div><div class="t">财务月份</div></div>
        </div>` : `<div class="muted small">当前存档的俱乐部财务数据为空。</div>`}
      </div>

      <div class="card"><div class="section-head"><h2>数据与关于</h2></div>
        <table class="kv-table">
          <tr><td>数据目录</td><td><span class="mono small">${esc(cfg.data_dir)}</span></td></tr>
          <tr><td>快照数据库</td><td>${(cfg.db_size / 1e6).toFixed(1)} MB · 最新快照 1 份 · 历史快照 6 份</td></tr>
          <tr><td>当前版本</td><td>FM超级助手 v${esc(cfg.app_version)}</td></tr>
          <tr><td>存档构建</td><td>${esc(st.build || "—")} · 数据库 ${esc(st.db_version || "—")}</td></tr>
          <tr><td>数据规模</td><td>球员 ${st.counts ? st.counts.players : "—"} · 职员 ${st.counts ? st.counts.staff : "—"}（含自由身 ${st.counts ? st.counts.free_agents : "—"}）· 联赛 ${st.counts ? st.counts.leagues : "—"} · 战术 ${st.counts ? st.counts.tactics : "—"}</td></tr>
        </table>
        ${warns.length ? `<div class="banner warn" style="margin-top:12px"><span>解析警告：${esc(warns.join("；"))}</span></div>` : ""}
        <div class="small muted" style="margin-top:12px">仅读取本机存档与游戏数据库副本；存档更新后自动同步快照。</div>
      </div>
    </div>`;
    if (!setView(seq, html)) return;
    const apply = $("#apply-save", el);
    if (apply) apply.addEventListener("click", async () => {
      const picked = el.querySelector('input[name="savepick"]:checked');
      if (!picked) return;
      try { await api("/select-save", { body: { path: picked.value } }); toast("已切换存档，正在重新解析…"); } catch (e) { toast(e.message); }
    });
    $$('input[name="rmode"]', el).forEach((r) => r.addEventListener("change", async () => { await api("/config", { body: { refresh_mode: r.value } }); S.status.refresh_mode = r.value; toast("刷新模式已更新"); }));
    const ps = $("#poll-sel", el); if (ps) ps.addEventListener("change", async () => { await api("/config", { body: { poll_interval: Number(ps.value) } }); S.status.poll_interval = Number(ps.value); toast("检查间隔已更新"); });
    const dp = $("#def-preset", el); if (dp) dp.addEventListener("change", async () => { await api("/config", { body: { default_preset: dp.value } }); S.status.default_preset = dp.value; toast("默认预设已更新"); });
    // Theme / star-scope changes update in place: no page re-render, viewport stays where it is.
    $$("[data-theme-set]", el).forEach((b) => b.addEventListener("click", async () => {
      S.theme = b.dataset.themeSet;
      localStorage.setItem("scout_theme", S.theme); applyTheme();
      $$("#theme-seg button", el).forEach((x) => x.classList.toggle("active", x.dataset.themeSet === S.theme));
      try { await api("/config", { body: { theme: S.theme } }); } catch (e) {}
      toast("主题已更新");
    }));
    $$("[data-def-scope]", el).forEach((b) => b.addEventListener("click", async () => {
      const v = b.dataset.defScope;
      try { await api("/config", { body: { star_scope: v } }); } catch (e) { toast(e.message); return; }
      S.status.star_scope = v;
      $$("#scope-seg button", el).forEach((x) => x.classList.toggle("active", x.dataset.defScope === v));
      toast("默认星级范围已更新");
    }));
  }

  // ------------------------------------------------------------------ player detail drawer
  const ATTR_GROUPS = [
    ["技术", ["corners", "crossing", "dribbling", "finishing", "first_touch", "free_kick_taking", "heading", "long_shots", "long_throws", "marking", "passing", "penalty_taking", "tackling", "technique", "throwing"]],
    ["精神", ["aggression", "anticipation", "bravery", "composure", "concentration", "decisions", "determination", "flair", "leadership", "off_the_ball", "positioning", "teamwork", "vision", "work_rate", "consistency", "important_matches"]],
    ["身体", ["acceleration", "agility", "balance", "jumping_reach", "natural_fitness", "pace", "stamina", "strength"]],
    ["门将", ["aerial_reach", "command_of_area", "communication", "eccentricity", "handling", "kicking", "one_on_ones", "punching", "reflexes", "rushing_out"]],
    ["隐藏", ["dirtiness", "injury_proneness", "versatility"]],
  ];
  const PERS_ZH = { adaptability: "适应力", ambition: "雄心", loyalty: "忠诚", pressure: "抗压", professionalism: "职业素养", sportsmanship: "体育精神", temperament: "情绪", controversy: "争议" };
  const SEASON_LABELS = [["matches", "出场"], ["starts", "首发"], ["minutes", "分钟"], ["average_rating", "平均评分"], ["goals", "进球"], ["assists", "助攻"], ["expected_goals", "xG"], ["expected_assists", "xA"], ["key_passes", "关键传球"], ["progressive_passes", "推进传球"], ["dribbles", "成功盘带"], ["tackles_completed", "抢断成功"], ["interceptions", "拦截"], ["passes_completed", "传球成功"]];
  const WAGE_UNIT = "每周";

  function attrRowHtml(label, v, inverse, isKey) {
    const val = v == null ? null : Number(v);
    const pct = val == null ? 0 : Math.max(0, Math.min(20, val));
    const lvl = val == null ? "" : (inverse ? (val >= 13 ? "lv-bad" : val <= 8 ? "lv-high" : "") : (val >= 18 ? "lv-top" : val >= 15 ? "lv-high" : val >= 12 ? "" : val >= 9 ? "lv-low" : "lv-bad"));
    const blocks = Array.from({ length: 20 }, (_, i) => `<i class="${i < Math.round(pct) ? "on" : ""}"></i>`).join("");
    return `<div class="arow${isKey ? " is-key" : ""}"><span class="an">${esc(label)}</span><span class="abar ${lvl}">${blocks}</span><span class="av">${val == null ? "—" : Math.round(val)}</span></div>`;
  }
  function attrGroupHtml(p, keyAttrs) {
    let out = "";
    const keySet = new Set((keyAttrs || []).map((k) => k.key));
    ATTR_GROUPS.forEach(([g, keys]) => {
      const rows = keys.map((k) => attrRowHtml(S.meta.attr_zh[k] || k, p.attrs[k], false, keySet.has(k))).join("");
      out += `<div class="attr-group"><h4>${g}</h4><div class="attr-cols">${rows}</div></div>`;
    });
    const pers = Object.keys(PERS_ZH).map((k) => attrRowHtml(PERS_ZH[k], p.personality[k], k === "controversy")).join("");
    out += `<div class="attr-group"><h4>性格</h4><div class="attr-cols">${pers}</div></div>`;
    return out;
  }
  function keyAttrsHtml(keyAttrs) {
    if (!keyAttrs || !keyAttrs.length) return `<div class="small muted">该位置暂无角色关键属性定义</div>`;
    const zh = { hit: "达标", near: "接近", gap: "短板" };
    return `<div class="key-attrs">${keyAttrs.map((k) => {
      const val = Number(k.value || 0);
      const pct = Math.max(0, Math.min(100, Math.round((val / 20) * 100)));
      const tgtPct = Math.max(0, Math.min(100, Math.round((Number(k.target || 0) / 20) * 100)));
      return `<div class="key-attr ${esc(k.status)}">
        <div class="ka-top"><span class="ka-name">${esc(k.label)}</span><span class="ka-val">${Math.round(val)}<span style="font-size:11px;font-weight:500;color:var(--secondaryLabel)"> / 目标 ${Math.round(Number(k.target || 0))}</span></span></div>
        <div class="ka-meta"><span class="ka-track"><i style="width:${pct}%"></i></span><span class="ka-tag">${zh[k.status] || ""}${k.status !== "hit" && k.gap ? ` −${Math.round(k.gap)}` : ""}</span></div>
      </div>`;
    }).join("")}</div>`;
  }
  function youthQualHtml(p, d) {
    const hgClub = (p.hg_club != null) ? !!p.hg_club : !!(d.managed_uid && (p.home_grown_clubs || []).includes(d.managed_uid));
    const hgNat = !!p.hg_nation;
    const pills = [];
    if (hgClub) pills.push('<span class="youth-pill hg-club">本队青训</span>');
    if (hgNat) pills.push('<span class="youth-pill hg-nation">本国青训</span>');
    if (!pills.length) pills.push('<span class="youth-pill hg-none">非本国青训</span>');
    const subs = [];
    const hgc = p.home_grown_clubs || [];
    if (hgc.length && (d.managed_uid == null || !hgc.includes(d.managed_uid))) subs.push(`青训俱乐部 ${hgc.length} 家`);
    const gn = p.home_grown_nations_zh || [];
    if (gn.length) subs.push("青训国家 " + esc(gn.join("、")));
    return pills.join(" ") + (subs.length ? `<div class="small muted" style="margin-top:3px">${subs.join(" · ")}</div>` : "");
  }
  function nationText(p) {
    const n = p.nation_zh || p.nation || "";
    const sec = p.second_nations_zh || p.second_nations || [];
    return (n || "—") + (sec.length ? " / " + sec.join("、") : "");
  }

  async function openPlayer(uid) {
    try {
      const d = await api("/player/" + uid, { params: { preset: S.preset, star_scope: S.scope } });
      S.detailUid = uid; S.drawerOpen = true;
      S.detailName = d.player.display_name; S.detailNameEn = d.player.name_en || "";
      S.playerSel = uid;
      $$("#view tr.selected").forEach((tr) => tr.classList.remove("selected"));
      const tr = $(`#view tr[data-player="${uid}"]`); if (tr) tr.classList.add("selected");
      renderPlayerDrawer(d);
    } catch (e) { toast(e.message); }
  }

  function renderPlayerDrawer(d) {
    const p = d.player, r = p;
    const c = d.club;
    const presets = S.meta.presets;
    const sc = p.preset_scores[S.preset] || 0;
    const stars = p.stars_abs, starsL = p.stars_league;
    const roleLabel = (k) => (S.meta.roles.find((x) => x.key === k) || {}).label || k;
    const roles = Object.entries(p.role_scores || {}).sort((a, b) => b[1] - a[1]).slice(0, 8);
    const posChips = Object.entries(p.positions || {}).filter(([, v]) => v >= 9).sort((a, b) => b[1] - a[1]).map(([k, v]) => `<span class="pos-chip"><b>${posZh(k)}</b><span class="m"><i style="width:${Math.min(100, v * 5)}%"></i></span>${v}</span>`).join("");
    const featWeights = (S.meta.presets.find((x) => x.key === S.preset) || {}).weights || {};
    const featRows = [["role", "角色契合"], ["ca", "当前能力 CA"], ["growth", "成长空间"], ["mental", "精神/性格"], ["durability", "耐久/伤病"], ["physical", "身体"], ["cost", "性价比效率"]].map(([k, l]) => {
      const v = p.features[k];
      return `<div class="row"><span class="lb" title="${l}">${l}</span><span class="track"><i style="width:${v == null ? 0 : Math.max(0, Math.min(100, v))}%"></i></span><span class="val">${v == null ? "—" : n1(v)}</span></div>`;
    }).join("");
    const season = p.season || {};
    const seasonRows = (kind, label) => {
      const s = season[kind]; if (!s) return "";
      return `<tr><td style="color:var(--muted)">${label}</td>${SEASON_LABELS.map(([k]) => `<td class="num" style="text-align:right;padding-left:10px">${s[k] == null ? "—" : (k === "average_rating" ? n1(s[k]) : (k === "expected_goals" || k === "expected_assists" ? n1(s[k]) : Math.round(s[k])))}</td>`).join("")}</tr>`;
    };
    const hasSeason = season.overall && (season.overall.minutes || 0) > 0;
    const seasonTable = hasSeason ? `<div class="table-wrap"><table class="tb compact"><thead><tr><th></th>${SEASON_LABELS.map(([, l]) => `<th class="num">${l}</th>`).join("")}</tr></thead><tbody>
        ${seasonRows("overall", "总体")}${seasonRows("league", "联赛")}
      </tbody></table></div>` : `<div class="small muted">本赛季出场数据为空</div>`;
    const budget = S.status && S.status.budget;
    const budgetTxt = budget && p.value && budget.transfer_budget_remaining ? `（占转会预算余额 ${Math.round(100 * p.value / budget.transfer_budget_remaining)}%）` : "";
    const ri = d.realism || {};
    const rctx = d.realism_ctx || {};
    const realTxt = ri.own_club ? "本队球员" : (ri.realistic ? "可签（预算与声望范围内）" : `超出范围：${(ri.reasons || []).join("、") || "—"}`);
    const realCls = ri.own_club ? "blue" : (ri.realistic ? "green" : "red");
    const realCtx = rctx.club_short ? `${esc(rctx.club_short)}：声望 ${rctx.club_rep || "—"} · 转会预算 ${fmtMoney(rctx.transfer_budget)} · 周薪空间 ${fmtMoney(rctx.wage_room)}/周` : "";
    const cYear = p.contract_years;
    const hist = d.history || [];
    let histHtml = "";
    if (hist.length > 1) {
      const vals = hist.map((h) => h.ca || 0);
      const mn = Math.min(...vals), mx = Math.max(...vals);
      const W = 520, H = 62, P = 6;
      const pts = vals.map((v, i) => `${P + (i * (W - 2 * P)) / (vals.length - 1)},${H - P - ((v - mn) / Math.max(1, mx - mn)) * (H - 2 * P)}`).join(" ");
      histHtml = `<div class="dsec"><h3>CA 轨迹（${hist.length} 次快照）</h3><svg class="mini-chart" viewBox="0 0 ${W} ${H}" preserveAspectRatio="none"><polyline points="${pts}" fill="none" stroke="var(--accent)" stroke-width="2"/></svg><div class="small muted">${hist.map((h) => `${esc((h.game_date || "").slice(5))} · CA ${h.ca}`).join(" → ")}</div></div>`;
    }
    const html = `
      <div class="drawer-head">
        ${avatarHtml(p.uid, p.display_name || p.name_en, p.pos_group, "lg")}
        <div style="flex:1;min-width:0">
          <h2>${esc(p.display_name)} ${p.injured ? '<span class="pill red">伤缺中</span>' : ""}${p.on_loan ? '<span class="pill orange">租借</span>' : ""}</h2>
          <div class="en">${esc(p.name_en)} · ${c ? `<a href="#/overview?club=${c.uid}" data-act="close-drawer-link">${esc(c.name)}</a>（${esc(c.league)}）` : "自由身"}</div>
          <div class="meta-line" style="margin-top:6px">
            <span>年龄 <b>${p.age}</b></span><span>国籍 <b>${esc(nationText(p))}</b></span><span>位置 <b>${esc(posZh(p.best_pos))}</b></span><span>身高 <b>${p.height_cm || "—"}cm</b></span>
            <span>惯用脚 <b>${(p.left_foot >= 15 && p.right_foot >= 15) ? "双足" : (p.left_foot > p.right_foot ? "左脚" : "右脚")}（${p.left_foot}/${p.right_foot}）</b></span>
            <span>俱乐部 <b>${c ? esc(c.short) : "无"}</b></span>
          </div>
          <div class="badges">${tagsHtml(p.tags, 12)}</div>
        </div>
        <button class="btn icon close" data-act="close-drawer">✕</button>
      </div>
      <div class="drawer-body">
        <div class="drawer-actions">
          <button class="btn sm ${isWatched(p.uid) ? "primary" : ""}" data-act="watch" data-uid="${p.uid}" data-type="player">${isWatched(p.uid) ? "★ 已关注" : "☆ 加入关注"}</button>
          <button class="btn sm" data-act="compare" data-uid="${p.uid}">加入对比</button>
          <button class="btn sm" data-act="copy" data-kind="player" data-uid="${p.uid}" data-mode="zh">复制中文名</button>
          <button class="btn sm" data-act="copy" data-kind="player" data-uid="${p.uid}" data-mode="en">复制英文名</button>
          <button class="btn sm" data-act="copy" data-kind="player" data-uid="${p.uid}" data-mode="full">复制复合信息</button>
        </div>

        <div class="dsec"><h3>评分（预设：${esc(presetLabel(S.preset))}）</h3>
          <div class="score-cards">
            <div class="score-card"><div class="t">综合推荐</div><div class="v">${n1(sc)}</div><div class="s">★${(stars[S.preset] || 0).toFixed(1)} 绝对 · ★${(starsL[S.preset] || 0).toFixed(1)} 联赛内</div></div>
            <div class="score-card"><div class="t">即战力</div><div class="v">${n1(p.ready)}</div><div class="s">★${(stars.ready || 0).toFixed(1)} 绝对 · ★${(starsL.ready || 0).toFixed(1)} 联赛内</div></div>
            <div class="score-card"><div class="t">潜力</div><div class="v">${n1(p.potential)}</div><div class="s">★${(stars.potential || 0).toFixed(1)} 绝对 · ★${(starsL.potential || 0).toFixed(1)} 联赛内</div></div>
            <div class="score-card"><div class="t">最佳角色</div><div class="v">${n1(p.best_role_score)}</div><div class="s">${esc(roleLabel(p.best_role))}${d.squad_best != null ? ` · 队内同位置最佳 ${n1(d.squad_best)}` : ""}</div></div>
          </div>
          <div class="small muted" style="margin-top:8px"><span title="当前能力">当前能力 CA <b>${p.ca == null ? "—" : p.ca}</b></span> · <span title="潜力上限">潜力 PA <b>${p.pa == null ? "—" : p.pa}</b></span> · 成长空间 ${(p.pa || 0) - (p.ca || 0)}</div>
          <div class="bars" style="margin-top:8px">${featRows}</div>
        </div>

        <div class="dsec"><h3>能力雷达</h3>
          <div class="radar-card">${radarSvg(p.pos_group === "GK" ? RADAR_GK : RADAR_PLAYER, p.attrs || {}, "能力雷达")}</div>
        </div>

        <div class="dsec"><h3>最佳角色前 8（当前可踢位置内）</h3><div class="role-chips">${roles.map(([k, v], i) => `<span class="role-chip ${i === 0 ? "top" : ""}">${esc(roleLabel(k))} <b>${n1(v)}</b></span>`).join("") || '<span class="muted small">无</span>'}</div></div>

        <div class="dsec"><h3>位置熟练度（≥9 才计为可踢）</h3><div class="pos-chips">${posChips || '<span class="muted small">—</span>'}</div></div>

        <div class="dsec"><h3>属性 · 重点属性（${esc(d.role_label || "最佳角色")}）</h3>
          ${keyAttrsHtml(d.key_attrs)}
          <div class="small muted" style="margin:10px 0 2px">全部属性（<span style="color:var(--systemBlue);font-weight:650">★</span> 为角色关键属性）</div>
          ${attrGroupHtml(p, d.key_attrs)}
        </div>

        <div class="dsec"><h3>本赛季数据</h3>${seasonTable}</div>

        <div class="dsec"><h3>合同与身价</h3>
          <table class="kv-table">
            <tr><td>可签性</td><td><span class="pill ${realCls}">${esc(realTxt)}</span>${realCtx ? `<div class="sub small muted" style="margin-top:3px">${realCtx}</div>` : ""}</td></tr>
            <tr><td>身价</td><td>${p.value == null ? '<span class="muted">未知</span>' : fmtMoney(p.value) + budgetTxt}</td></tr>
            <tr><td>周薪</td><td>${p.wage == null ? "—" : fmtMoney(p.wage) + " / 周"}</td></tr>
            <tr><td>合同到期</td><td>${esc(p.contract_end || "—")}${cYear != null ? `（剩余 ${cYear.toFixed(1)} 年）` : ""}</td></tr>
            <tr><td>球队地位</td><td>${esc(p.squad_status || "—")}</td></tr>
            <tr><td>加盟日期</td><td>${esc(p.join_date || "—")}</td></tr>
            <tr><td>租借 / 外租</td><td>${p.on_loan ? (p.loan_out ? `外租至 ${esc(c ? c.short : (p.club_short || "—"))}${p.loan_end ? "（至 " + esc(p.loan_end) + "）" : ""}` : "租入" + (p.loan_parent ? "（母队 " + esc(p.loan_parent) + "）" : "")) : "否"}</td></tr>
            <tr><td>国籍</td><td>${esc(nationText(p))}</td></tr>
            <tr><td>青训资格</td><td>${youthQualHtml(p, d)}</td></tr>
            <tr><td>状态</td><td>士气 ${p.morale_raw == null ? "—" : p.morale_raw} · 体能 ${p.condition == null ? "—" : p.condition}% · 比赛锐利度 ${p.sharpness == null ? "—" : p.sharpness}%${p.sus_suspended ? " · 停赛中" : ""}</td></tr>
          </table>
        </div>

        <div class="dsec"><h3>球员特点</h3>
          ${p.traits && p.traits.length ? `<div class="role-chips" style="margin-bottom:8px">${p.traits.map((t) => `<span class="pill plain">${esc(t)}</span>`).join("")}</div>` : ""}
          ${p.reason ? `<div class="reason-box">${esc(p.reason)}</div>` : ""}
        </div>
        ${histHtml}
        ${p.injury && (p.injury.history_count || p.injury.current) ? `<div class="dsec"><h3>伤病</h3><div class="small muted">当前伤病：${p.injury.current ? "是" : "否"} · 近两年伤病记录 ${p.injury.history_count || 0} 次（严重 ${p.injury.history_major || 0} 次${p.injury.history_last ? "，最近 " + esc(p.injury.history_last) : ""}）</div></div>` : ""}
      </div>`;
    const ov = $("#overlays");
    ov.innerHTML = `<div class="scrim show" data-act="close-drawer"></div><aside class="drawer show" id="drawer">${html}</aside>`;
  }

  function closeDrawer() {
    const ov = $("#overlays"); if (ov) ov.innerHTML = "";
    S.drawerOpen = false; S.detailUid = null;
  }

  // ------------------------------------------------------------------ staff drawer
  async function openStaff(uid, job) {
    try {
      const d = await api("/staff/" + uid, { params: job ? { job } : {} });
      S.staffDetailUid = uid; S.drawerOpen = true;
      S.staffName = d.staff.display_name; S.staffNameEn = d.staff.name_en || "";
      const s = d.staff, sc = d.score, si = d.scoring || {};
      const ratingInvalid = si.rating_valid === false && si.rating != null;
      const attrs = s.attrs || {};
      const attrsHtml = Object.entries(attrs).sort((a, b) => (S.meta.staff_attr_zh[a[0]] ? 0 : 1) - (S.meta.staff_attr_zh[b[0]] ? 0 : 1)).map(([k, v]) => attrRowHtml(S.meta.staff_attr_zh[k] || k, v)).join("");
      const prefZh = { attacking: "进攻倾向", business: "商业", directness: "直接性", interference: "干预", patience: "耐心", trigger_press: "压迫触发", resources: "资源", buying_players: "买人", mind_games: "心理战", flexibility: "灵活性", hardness_of_training: "训练强度", squad_rotation: "轮换", tempo: "节奏", width: "宽度" };
      const prefs = Object.entries(s.preferences || {}).map(([k, v]) => `<span class="pos-chip"><b>${esc(prefZh[k] || k)}</b> ${v}</span>`).join("");
      const prof = (d.profile || []).map((x) => `<tr><td>${esc(x.category)} · ${esc(x.label)}</td><td class="num">${x.rating_valid === false ? '<span class="muted2">未评定</span>' : (x.game == null ? "—" : n1(x.game))}</td><td class="num">${x.custom == null ? "—" : n1(x.custom)}</td><td class="num"><b>${n1(x.total)}</b></td><td>${starsHtml(scoringStars(x.total))}</td></tr>`).join("");
      const html = `<div class="drawer-head">${avatarHtml(s.uid, s.display_name || s.name_en, "mid", "lg")}<div style="flex:1;min-width:0">
          <h2>${esc(s.display_name)} ${s.free_agent ? '<span class="pill green">自由身</span>' : ""}</h2>
          <div class="en">${esc(s.name_en)} · ${esc(s.job_label || "无岗位")} · ${s.club_name ? esc(s.club_name) : "自由身"}</div>
          <div class="meta-line" style="margin-top:8px"><span>年龄 <b>${s.age}</b></span><span>CA <b>${s.ca == null ? "—" : s.ca}</b></span><span>PA <b>${s.pa == null ? "—" : s.pa}</b></span></div>
          <div class="badges">${tagsHtml(s.tags, 8)}</div>
        </div><button class="btn icon close" data-act="close-drawer">✕</button></div>
        <div class="drawer-body">
          <div class="drawer-actions">
            <button class="btn sm ${isWatched(s.uid) ? "primary" : ""}" data-act="watch" data-uid="${s.uid}" data-type="staff">${isWatched(s.uid) ? "★ 已关注" : "☆ 加入关注"}</button>
            <button class="btn sm" data-act="copy" data-kind="staff" data-uid="${s.uid}" data-mode="zh">复制中文名</button>
            <button class="btn sm" data-act="copy" data-kind="staff" data-uid="${s.uid}" data-mode="en">复制英文名</button>
          </div>
          <div class="dsec"><h3>评分</h3>
            <div class="score-cards">
              <div class="score-card"><div class="t">综合评分</div><div class="v">${n1(sc.total)}</div><div class="s">${starsHtml(scoringStars(sc.total))}</div></div>
              <div class="score-card"><div class="t">岗位适配分</div><div class="v">${sc.custom == null ? "—" : n1(sc.custom)}</div><div class="s">岗位关键属性</div></div>
              <div class="score-card"><div class="t">游戏评级</div><div class="v">${sc.rating == null ? "—" : (ratingInvalid ? '<span style="font-size:15px">未评定</span>' : sc.rating + "/20")}</div><div class="s">${ratingInvalid ? "存档值 " + si.rating + " · 未评定" : "折算 " + (sc.game == null ? "—" : n1(sc.game))}</div></div>
              <div class="score-card"><div class="t">${si.job && si.job !== s.job ? "评分岗位" : "当前岗位"}</div><div class="v" style="font-size:15px">${esc(si.job_label || s.job_label || "—")}</div><div class="s">${esc(s.job_category || ((si.job && si.job !== s.job) ? "按该岗位评分" : ""))}</div></div>
            </div>
            ${s.reason ? `<div class="reason-box" style="margin-top:8px">${esc(s.reason)}</div>` : ""}
          </div>
          <div class="dsec"><h3>能力雷达</h3><div class="radar-card">${radarSvg(RADAR_STAFF, attrs, "能力雷达")}</div></div>
          <div class="dsec"><h3>各岗位适配</h3>
            <div class="table-wrap"><table class="tb compact"><thead><tr><th>岗位</th><th class="num">评级折算</th><th class="num">适配分</th><th class="num">综合</th><th>星级</th></tr></thead><tbody>${prof}</tbody></table></div>
          </div>
          <div class="dsec"><h3>职员属性</h3><div class="attr-group"><div class="attr-cols">${attrsHtml}</div></div></div>
          ${prefs ? `<div class="dsec"><h3>执教偏好</h3><div class="pos-chips">${prefs}</div></div>` : ""}
          <div class="dsec"><h3>合同</h3><table class="kv-table">
            <tr><td>当前状态</td><td>${s.free_agent ? "自由身" : "在职"}</td></tr>
            <tr><td>周薪</td><td>${s.wage == null ? "—" : fmtMoney(s.wage) + " / 周"}</td></tr>
            <tr><td>合同到期</td><td>${esc(s.contract_end || "—")}</td></tr>
            <tr><td>候选名单</td><td>${s.in_club_lists ? "已列入" : "未列入"}</td></tr>
          </table></div>
        </div>`;
      $("#overlays").innerHTML = `<div class="scrim show" data-act="close-drawer"></div><aside class="drawer show" id="drawer">${html}</aside>`;
    } catch (e) { toast(e.message); }
  }
  function scoringStars(s) {
    if (s == null) return 0;
    const t = [[88, 5], [82, 4.5], [75, 4], [68, 3.5], [60, 3], [52, 2.5], [44, 2], [36, 1.5], [28, 1]];
    for (const [th, v] of t) if (s >= th) return v;
    return 0.5;
  }

  // ------------------------------------------------------------------ command palette
  function paletteOpen() {
    if (!S.meta) return;
    S.paletteOpen = true;
    const navItems = [{ label: "概览 · 我的球队", sub: "页面", act: "go", data: "#/overview" }, { label: "球探", sub: "页面", act: "go", data: "#/assistant" }, { label: "训练", sub: "页面", act: "go", data: "#/training" }, { label: "球员 · 排行", sub: "页面", act: "go", data: "#/players" }, { label: "职员", sub: "页面", act: "go", data: "#/staff" }, { label: "关注名单", sub: "页面", act: "go", data: "#/watchlist" }, { label: "设置", sub: "页面", act: "go", data: "#/settings" }, { label: "立即刷新数据", sub: "动作", act: "refresh" }, { label: "切换主题 浅/深", sub: "动作", act: "theme" }, { label: "收起为悬浮球", sub: "动作", act: "collapse", data: "" }];
    S.paletteItems = navItems.map((x) => ({ kind: "nav", label: x.label, sub: x.sub, act: x.act, data: x.data }));
    const ov = $("#overlays");
    ov.innerHTML = `<div class="palette show" id="palette"><div class="box">
      <div class="pin">${iconSvg("M10.5 18a7.5 7.5 0 1 0 0-15 7.5 7.5 0 0 0 0 15Zm5.5-1.5 4.5 4.5")}<input id="palette-input" placeholder="搜索球员 / 职员 / 俱乐部 / 联赛，或输入 > 执行动作…" autocomplete="off"><span class="kbd">Esc</span></div>
      <div class="plist" id="palette-list"></div>
      <div class="pfoot"><span><span class="kbd">↑↓</span> 选择</span><span><span class="kbd">Enter</span> 打开</span><span><span class="kbd">Esc</span> 关闭</span></div>
    </div></div>`;
    renderPalette("");
    const inp = $("#palette-input");
    inp.focus();
    const run = debounce(async () => {
      const q = inp.value.trim();
      if (!q) {
        S.paletteItems = navItems.map((x) => ({ kind: "nav", label: x.label, sub: x.sub, act: x.act, data: x.data }));
        S.paletteSel = 0; renderPalette(""); return;
      }
      if (q.startsWith(">")) {
        const acts = [{ label: "立即刷新数据", sub: "动作", act: "refresh" }, { label: "切换主题", sub: "动作", act: "theme" }, { label: "打开设置", sub: "页面", act: "go", data: "#/settings" }].filter((a) => a.label.includes(q.slice(1).trim()));
        S.paletteItems = acts.map((x) => ({ kind: "nav", label: x.label, sub: x.sub, act: x.act, data: x.data }));
        S.paletteSel = 0; renderPalette(""); return;
      }
      try {
        const res = await api("/search", { params: { q } });
        const items = [];
        res.players.forEach((p) => items.push({ kind: "player", label: p.name, sub: `球员 · ${p.club || "自由身"} · ${p.pos || ""} · CA ${p.ca == null ? "—" : p.ca} · PA ${p.pa == null ? "—" : p.pa}`, act: "player", data: p.uid }));
        res.staff.forEach((p) => items.push({ kind: "staff", label: p.name, sub: `职员 · ${p.job || ""} · ${p.club}`, act: "staff", data: p.uid }));
        res.leagues.forEach((l) => items.push({ kind: "league", label: l.short, sub: "联赛", act: "league", data: l.id }));
        res.clubs.forEach((c) => items.push({ kind: "club", label: c.short, sub: `俱乐部 · 平均 CA ${c.avg_ca == null ? "—" : c.avg_ca}`, act: "club", data: c.uid }));
        S.paletteItems = items; S.paletteSel = 0; renderPalette(q);
      } catch (e) { toast(e.message); }
    }, 140);
    inp.addEventListener("input", run);
    inp.addEventListener("keydown", (e) => {
      if (e.key === "ArrowDown") { e.preventDefault(); S.paletteSel = Math.min(S.paletteItems.length - 1, S.paletteSel + 1); renderPalette(inp.value.trim()); }
      else if (e.key === "ArrowUp") { e.preventDefault(); S.paletteSel = Math.max(0, S.paletteSel - 1); renderPalette(inp.value.trim()); }
      else if (e.key === "Enter") { e.preventDefault(); paletteRun(S.paletteItems[S.paletteSel]); }
      else if (e.key === "Escape") { closePalette(); }
    });
  }
  function renderPalette(q) {
    const list = $("#palette-list"); if (!list) return;
    const items = S.paletteItems || [];
    if (!items.length) { list.innerHTML = `<div class="empty">${q ? "无匹配结果" : "输入关键词开始搜索"}</div>`; return; }
    const groups = { player: "球员", staff: "职员", club: "俱乐部", league: "联赛", nav: q ? "动作/导航" : "快捷" };
    let html = "", last = null;
    items.forEach((it, i) => {
      if (it.kind !== last) { html += `<div class="pgroup">${groups[it.kind] || ""}</div>`; last = it.kind; }
      html += `<div class="pitem ${i === S.paletteSel ? "sel" : ""}" data-pi="${i}"><span>${esc(it.label)}</span><span class="p-sub">${esc(it.sub || "")}</span></div>`;
    });
    list.innerHTML = html;
    $$(".pitem", list).forEach((el) => el.addEventListener("click", () => paletteRun(items[Number(el.dataset.pi)])));
  }
  async function paletteRun(it) {
    if (!it) return;
    if (it.act === "go") { closePalette(); go(it.data); }
    else if (it.act === "refresh") { closePalette(); doRefresh(); }
    else if (it.act === "theme") { closePalette(); toggleTheme(); }
    else if (it.act === "collapse") { closePalette(); await doCollapse(); }
    else if (it.act === "player") { closePalette(); await openPlayer(it.data); }
    else if (it.act === "staff") { closePalette(); await openStaff(it.data); }
    else if (it.act === "club") { closePalette(); go("#/overview?club=" + it.data); }
    else if (it.act === "league") { closePalette(); S.ui.players.tab = "league"; S.ui.players.leagueId = it.data; saveUi(); go("#/players?tab=league&league=" + it.data); }
  }
  function closePalette() { S.paletteOpen = false; const ov = $("#overlays"); if (ov && !$("#drawer")) ov.innerHTML = ""; else if (ov) { const p = $("#palette"); if (p) p.remove(); } }

  // ------------------------------------------------------------------ actions
  async function doRefresh() {
    try { const r = await api("/refresh", { body: {} }); toast(r.started ? "已开始刷新数据…" : "刷新进行中，请稍候"); }
    catch (e) { toast(e.message); }
  }
  function toggleTheme() {
    S.theme = S.theme === "dark" ? "light" : S.theme === "light" ? "dark" : (matchMedia("(prefers-color-scheme: dark)").matches ? "light" : "dark");
    localStorage.setItem("scout_theme", S.theme); applyTheme();
    api("/config", { body: { theme: S.theme } }).catch(() => {});
    toast("主题：" + ({ light: "浅色", dark: "深色", system: "跟随系统" }[S.theme] || S.theme));
  }
  async function doCollapse() {
    try {
      const r = await api("/desktop/collapse", { body: {} });
      if (r && r.ok && r.running) toast("已收起为悬浮球", 2000);
    } catch (e) { toast(e.message || "无法收起为悬浮球"); }
  }

  // delegated clicks
  document.addEventListener("click", async (e) => {
    if (e.target && e.target.closest && e.target.closest("#sa-root")) return; // 球探 page handles its own interactions
    const actEl = e.target.closest("[data-act]");
    if (actEl) {
      const act = actEl.dataset.act;
      if (act === "go") { e.preventDefault(); go(actEl.dataset.hash); return; }
      if (act === "refresh") { doRefresh(); return; }
      if (act === "theme") { toggleTheme(); return; }
      if (act === "collapse") { await doCollapse(); return; }
      if (act === "palette") { paletteOpen(); return; }
      if (act === "watch") { e.preventDefault(); e.stopPropagation(); await toggleWatch(Number(actEl.dataset.uid), actEl.dataset.type || "player"); updateTopbar(); return; }
      if (act === "compare") { e.preventDefault(); e.stopPropagation(); addCompare(Number(actEl.dataset.uid)); return; }
      if (act === "copy") {
        e.preventDefault(); e.stopPropagation();
        const uid = Number(actEl.dataset.uid), kind = actEl.dataset.kind || "player", mode = actEl.dataset.mode || "zh";
        const src = kind === "staff" ? (S.watchlist && (S.watchlist.items || []).find((x) => Number(x.uid) === uid)) : null;
        let name = "", nameEn = "";
        if (kind === "staff") {
          const row = (S.watchlist && (S.watchlist.items || []).find((x) => Number(x.uid) === uid) || {}).row;
          name = row ? row.name : (src && src.name) || (S.staffDetailUid === uid ? S.staffName : ("职员 #" + uid)); nameEn = row ? row.name_en || "" : (S.staffDetailUid === uid ? S.staffNameEn : "");
        } else {
          const tr = actEl.closest("tr"); const nm = tr ? tr.querySelector("td.name") : null;
          name = nm ? nm.childNodes[0].textContent.trim() : (S.detailUid === uid ? S.detailName : ("球员 #" + uid));
          nameEn = nm && nm.querySelector(".sub") ? nm.querySelector(".sub").textContent.split("·")[0].trim() : (S.detailUid === uid ? S.detailNameEn : "");
        }
        if (mode === "en") copyText(nameEn || name); else if (mode === "full") copyText(`${name}${nameEn ? " (" + nameEn + ")" : ""}`); else copyText(name);
        return;
      }
      if (act === "close-drawer") { closeDrawer(); return; }
      if (act === "close-drawer-link") { closeDrawer(); return; }
    }
    // player row click
    const pr = e.target.closest("tr[data-player]");
    if (pr && !e.target.closest("button, a, select, input")) { openPlayer(Number(pr.dataset.player)); return; }
    const sr = e.target.closest("tr[data-staff]");
    if (sr && !e.target.closest("button, a, select, input")) { openStaff(Number(sr.dataset.staff), sr.dataset.job || ""); return; }
    const pe = e.target.closest("[data-player]");
    if (pe && !e.target.closest("button, a, select, input, tr")) {
      const slot = pe.closest(".slot");
      if (slot) { slot.classList.toggle("sel"); }
      openPlayer(Number(pe.dataset.player)); return;
    }
    const se = e.target.closest("[data-staff]");
    if (se && !e.target.closest("button, a, select, input, tr, [data-staff-sel]")) { openStaff(Number(se.dataset.staff), se.dataset.job || ""); return; }
    // close palette when clicking backdrop
    if (e.target.closest("#palette") && !e.target.closest(".box")) closePalette();
  });

  document.addEventListener("keydown", (e) => {
    if (e.target && e.target.closest && e.target.closest("#sa-root")) return;
    if (document.body.classList.contains("mode-assistant")) return; // 球探 page owns shortcuts on its page
    const typing = /INPUT|TEXTAREA|SELECT/.test((e.target && e.target.tagName) || "");
    if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") { e.preventDefault(); if (S.paletteOpen) closePalette(); else paletteOpen(); return; }
    if (e.key === "Escape") { if (S.paletteOpen) { closePalette(); return; } if (S.drawerOpen) closeDrawer(); return; }
    if (typing) return;
    if (e.key === "/") { e.preventDefault(); paletteOpen(); return; }
    if (e.key.toLowerCase() === "r") { doRefresh(); return; }
    if (e.key.toLowerCase() === "w" && S.playerSel) { toggleWatch(Number(S.playerSel), "player"); return; }
    if (e.key === "?") { toast("快捷键：⌘K 或 / 搜索 · R 刷新 · W 关注 · Esc 关闭", 3500); }
  });
  window.addEventListener("hashchange", () => { closeDrawer(); render(); });
  window.addEventListener("resize", () => {});

  // ------------------------------------------------------------------ SSE
  function connectSSE() {
    if (location.search.indexOf("nosse") >= 0) return; // screenshot/debug helper
    try {
      const es = new EventSource(`/api/events?token=${encodeURIComponent(S.token)}`);
      es.addEventListener("status", (ev) => {
        try {
          const st = JSON.parse(ev.data);
          const prev = S.status || { refresh: {} };
          const wasRunning = prev.refresh && prev.refresh.running;
          S.status = st;
          if (!st.has_data) { renderLoading(); return; }
          if (st.refresh && st.refresh.running) { updateTopbar(); return; }
          if (wasRunning && !st.refresh.running) {
            if (st.refresh.error) toast("刷新失败：" + st.refresh.error, 4000);
            else { toast("数据已更新（游戏日期 " + (st.game_date || "") + "）"); }
            refreshWatchlist().then(() => render());
            return;
          }
          updateTopbar();
          if (st.pending_new_save) { /* banner in topbar already */ }
        } catch (err) {}
      });
      es.addEventListener("data", async (ev) => {
        try {
          toast("数据已更新（游戏日期 " + (JSON.parse(ev.data).game_date || "") + "）");
          await refreshWatchlist();
          render();
        } catch (err) {}
      });
    } catch (e) {}
  }

  // ------------------------------------------------------------------ public hooks for the 球探 page
  window.FMScoutApp = {
    openPlayer,
    openStaff,
    go,
    toast,
    refreshWatchBadge: () => { refreshWatchlist().then(() => updateTopbar()).catch(() => {}); },
  };

  // ------------------------------------------------------------------ boot
  async function boot() {
    const qp = new URLSearchParams(location.search);
    if (qp.get("theme")) S.theme = qp.get("theme");
    applyTheme();
    if (window.matchMedia) {
      try { window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (S.theme === "system") applyTheme(); }); } catch (e) {}
    }
    if (S.mode === "ranking" && !location.hash) location.hash = "#/players?tab=rank";
    try {
      S.status = await api("/status");
    } catch (e) {
      $("#app").innerHTML = `<div class="loading-screen"><div class="box"><h1>本地服务连接中断</h1><p>${esc(e.message)}</p></div></div>`;
      return;
    }
    if (S.status.saves) {
      // noop
    }
    if (!S.status.has_data) {
      renderLoading();
      connectSSE();
      return;
    }
    try {
      S.meta = await api("/meta");
      S.watchlist = await api("/watchlist"); syncWlSet();
    } catch (e) { toast(e.message); }
    connectSSE();
    await render();
    const op = qp.get("open_player") || qp.get("open_staff");
    if (op) { if (qp.get("open_staff")) openStaff(Number(qp.get("open_staff"))); else openPlayer(Number(qp.get("open_player"))); }
  }

  boot();
})();
