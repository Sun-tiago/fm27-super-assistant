/* 球探 — embedded page module of the FM超级助手 workbench (vanilla JS, no deps) */
(function () {
  "use strict";

  const RF_DEFAULT = {
    ageMin: "", ageMax: "", caMin: "", caMax: "", paMin: "", paMax: "",
    gapMin: "", valueMax: "", wageMax: "", contractMax: "",
    // v1.12 transfer-related filters
    loanStatus: "", squadStatus: "", expiring: "", freeAgent: "",
    hasOffer: "", moved: "", listedStatus: "",
  };
  const LOAN_STATUS_CHIPS = [["", "不限"], ["out", "本队外租"], ["in", "本队租入"], ["on_loan", "租借中"], ["not_loan", "非租借"]];
  const SQUAD_STATUS_CHIPS = ["核心球员", "重要球员", "常规首发", "轮换球员", "边缘球员", "冗余球员", "突破新秀", "储备新秀", "青年球员", "主力门将", "替补门将"];
  const TRANSFER_FLAG_CHIPS = [["expiring", "合同≤1年"], ["freeAgent", "自由身"], ["hasOffer", "活跃报价"], ["moved", "近期转会"]];
  // 游戏自带名单标记，由合同 e39 位掩码解析（bit0=转会名单，bit1=租借名单）
  const LISTED_STATUS_CHIPS = [["", "不限"], ["listed", "转会名单"], ["loan_listed", "租借名单"], ["both", "两者都在"]];
  const LISTING_AVAILABLE = true;
  function loadRankFilters() {
    try { return Object.assign({}, RF_DEFAULT, JSON.parse(localStorage.getItem("sa_rank_filters") || "{}")); } catch (e) { return Object.assign({}, RF_DEFAULT); }
  }
  function saveRankFilters() {
    try { localStorage.setItem("sa_rank_filters", JSON.stringify(S.rankFilters || RF_DEFAULT)); } catch (e) { /* ignore */ }
  }

  const S = {
    token: window.__SCOUT_TOKEN__ || "",
    status: null, config: null, meta: null, desktop: {},
    ov: null, sv: null, watch: { groups: [], items: [] },
    rank: null, rankCache: {}, rankLoading: false,
    rankPage: 1, rankPageSize: Number(localStorage.getItem("sa_rank_ps") || 25) || 25,
    rankRealistic: localStorage.getItem("sa_realistic") !== "0",
    rankAge: localStorage.getItem("sa_rank_age") || "",
    rankFilters: loadRankFilters(), rankMore: false,
    affordable: null, affPage: 1, affPageSize: 6,
    needsOpen: {}, outOpen: false, chOpen: false,
    tab: localStorage.getItem("sa_tab") || "overview",
    rankMetric: localStorage.getItem("sa_metric") || "score",
    rankPos: "",
    squadPos: localStorage.getItem("sa_squad_pos") || "ALL",
    squadSort: localStorage.getItem("sa_squad_sort") || "role_score",
    theme: "system",
    searchQ: "", searchRes: null, searchTimer: null,
    detail: null,
    loading: true, error: null, tabErr: null, bootStage: "",
    shellMounted: false,
    lastStatusAt: 0,
    mounted: false, inited: false, tickTimer: null, pollTimer: null,
    ROOT: null,
  };

  // ------------------------------------------------------------------ utils
  const $ = (s, r) => (r || S.ROOT || document).querySelector(s);
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ASSET_V = encodeURIComponent(window.__SCOUT_VERSION__ || "0");
  const logoSrc = () => `/static/logo.png?v=${ASSET_V}`;
  const n1 = (v) => (v == null || isNaN(Number(v)) ? "—" : (Math.round(Number(v) * 10) / 10).toFixed(1).replace(/\.0$/, ""));
  const fmtStar = (v) => (v == null ? "—" : Number(v).toFixed(1));
  const fmtMoney = (v) => {
    if (v == null || v === "") return "—";
    const n = Number(v);
    if (!isFinite(n)) return "—";
    const a = Math.abs(n);
    if (a >= 1e6) return (n / 1e6).toFixed(2).replace(/\.?0+$/, "") + "M";
    if (a >= 1e3) return (n / 1e3).toFixed(1).replace(/\.0$/, "") + "K";
    return String(Math.round(n));
  };
  const fmtTime = (iso) => {
    if (!iso) return "—";
    const s = String(iso);
    return s.length >= 16 ? s.slice(5, 16).replace("T", " ") : s;
  };
  const ICONS = {
    pin: '<path d="M9 3h6l-1.2 5.2L16.5 11v1.6h-9V11l2.7-2.8L9 3z"/><path d="M12 12.6V21"/>',
    refresh: '<path d="M20.5 12a8.5 8.5 0 1 1-2.5-6"/><path d="M20.5 3.5V8h-4.5"/>',
    expand: '<path d="M14.5 3.5H20.5V9.5"/><path d="M9.5 20.5H3.5V14.5"/><path d="M20.5 3.5l-6.5 6.5"/><path d="M3.5 20.5L10 14"/>',
    power: '<path d="M12 3v8.5"/><path d="M6.6 6.8a7.5 7.5 0 1 0 10.8 0"/>',
    search: '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
    x: '<path d="M18 6L6 18M6 6l12 12"/>',
    back: '<path d="M14.5 5.5L8 12l6.5 6.5"/>',
    star: '<path d="M12 3.2l2.7 5.5 6 .9-4.35 4.25 1.03 6-5.38-2.83L6.6 19.85l1.03-6L3.3 9.6l6-.9L12 3.2z"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2.2"/><path d="M5 15V6a2.5 2.5 0 0 1 2.5-2.5H16"/>',
    trash: '<path d="M4 7h16"/><path d="M9.5 7V4.2h5V7"/><path d="M6.5 7l.9 12.3h9.2L17.5 7"/>',
    window: '<rect x="3" y="4.5" width="18" height="15" rx="2.6"/><path d="M3 9.5h18"/>',
    whistle: '<circle cx="9" cy="14" r="5"/><path d="M14 11h7v4h-5"/>',
  };
  function ic(name) {
    return `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS[name] || ""}</svg>`;
  }
  function starSvg(filled) {
    return `<svg viewBox="0 0 24 24" fill="${filled ? "currentColor" : "none"}" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${ICONS.star}</svg>`;
  }
  function star5(v) {
    if (v == null || isNaN(Number(v))) return "—";
    const val = Math.max(0, Math.min(5, Number(v)));
    const pct = ((val / 5) * 100).toFixed(1);
    return `<span class="star5" title="${val.toFixed(1)} / 5 星"><span class="s5bg">★★★★★</span><span class="s5fg" style="width:${pct}%">★★★★★</span></span>`;
  }
  function apiImg(kind, uid) { return `/api/img/${kind}/${uid}?token=${encodeURIComponent(S.token)}`; }
  function asAva(uid, name, group, cls) {
    const fb = esc(String(name || "?").trim().slice(0, 1) || "?");
    const g = String(group || "").toLowerCase();
    return `<span class="as-ava ${g} ${cls || ""}"><span>${fb}</span>${uid ? `<img loading="lazy" src="${apiImg("face", uid)}" alt="" onerror="this.style.display='none'">` : ""}</span>`;
  }
  function asCrest(uid, name, size) {
    const fb = esc(String(name || "?").trim().slice(0, 1) || "?");
    const img = uid ? `<img class="as-crest" src="${apiImg("club", uid)}" alt="" loading="lazy" onerror="this.remove()">` : "";
    return `<span class="as-crest-wrap ${size || "sm"}"><span class="as-crest-fb">${fb}</span>${img}</span>`;
  }

  async function api(path, opt) {
    opt = opt || {};
    const headers = { "X-Scout-Token": S.token };
    if (opt.body) headers["Content-Type"] = "application/json";
    const url = path.startsWith("/api/") ? path : "/api" + path;
    const res = await fetch(url, { method: opt.method || "GET", headers, body: opt.body ? JSON.stringify(opt.body) : undefined });
    let data = null;
    try { data = await res.json(); } catch (e) { /* ignore */ }
    if (!res.ok) throw new Error((data && data.error) || ("HTTP " + res.status));
    return data;
  }

  function toast(msg, ms) {
    const el = $("#as-toast");
    if (!el) return;
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(el._t);
    el._t = setTimeout(() => el.classList.remove("show"), ms || 2200);
  }

  // ------------------------------------------------------------------ labels
  const GROUP_ZH = { GK: "门将", DEF: "后防", MID: "中场", ATT: "前场" };
  function groupLabel(g) { return (S.meta && S.meta.pos_group_zh && S.meta.pos_group_zh[g]) || GROUP_ZH[g] || g || ""; }
  function posZh(code) {
    if (!code) return "—";
    return (S.meta && S.meta.positions && S.meta.positions[code]) || code;
  }
  let _posGroupMap = null;
  function groupFromPos(pos) {
    if (!pos) return "";
    if (!_posGroupMap) {
      _posGroupMap = {};
      const pg = (S.meta && S.meta.pos_groups) || {};
      Object.keys(pg).forEach((g) => {
        const arr = pg[g] || [];
        arr.forEach((c) => { _posGroupMap[c] = g; });
      });
    }
    return _posGroupMap[pos] || "";
  }
  function posClass(g) { return ({ GK: "gk", DEF: "def", MID: "mid", ATT: "att" }[g] || ""); }
  function roleLabel(d, key) {
    if (!key) return "";
    const info = d && d.role_info && d.role_info[key];
    if (info && info.label) return info.label;
    const roles = (S.meta && S.meta.roles) || [];
    const r = roles.find((x) => x.key === key);
    return (r && r.label) || key;
  }
  function jobBadge(label) {
    const s = String(label || "职员");
    if (s.length <= 2) return s;
    if (s.includes("教练")) return "教练";
    if (s.includes("总监")) return "总监";
    if (s.includes("球探")) return "球探";
    if (s.includes("分析师") || s.includes("分析")) return "分析";
    if (s.includes("队医") || s.includes("医疗")) return "医疗";
    if (s.includes("经理") || s.includes("主管")) return "主管";
    return s.slice(0, 2);
  }
  function presetLabel(key) {
    const list = (S.meta && S.meta.presets) || [];
    const x = list.find((p) => p.key === key);
    return x ? x.label : "综合";
  }
  function tagPill(t) {
    const cls = ["顶级新星", "高潜新秀", "成长型"].includes(t) ? "purple"
      : ["顶级即战力", "即战力", "同级顶尖", "高性价比"].includes(t) ? "blue"
        : ["伤病隐患", "伤缺中"].includes(t) ? "red"
          : ["合同年", "到期在即", "自由身", "赛季高光"].includes(t) ? "orange"
            : ["精神属性突出", "体能充沛", "大心脏", "速度型", "制空优势", "组织核心", "定位球专长", "多面手", "双足均衡"].includes(t) ? "green"
              : ["本队青训"].includes(t) ? "blue"
                : ["本国青训"].includes(t) ? "green" : "plain";
    return `<span class="pill ${cls}">${esc(t)}</span>`;
  }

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
  function radarSvg(axes, attrs, title) {
    const values = axes.map((ax) => {
      const vals = ax.keys.map((k) => (attrs || {})[k]).filter((v) => v != null && v !== "" && !isNaN(Number(v))).map(Number);
      return vals.length ? vals.reduce((s, v) => s + v, 0) / vals.length : 0;
    });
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
  function footLabel(p) {
    const l = Number(p.left_foot || 0), r = Number(p.right_foot || 0);
    if (l >= 14 && r >= 14) return "双足";
    return l > r ? "左脚" : "右脚";
  }

  // ------------------------------------------------------------------ ranking metrics
  const RANKS = [
    { id: "score", label: "综合", params: { sort: "score" }, hint: "综合推荐分", metric: (r) => n1(r.score), mlabel: "综合", star: "balanced" },
    { id: "ca", label: "CA", params: { sort: "ca" }, hint: "当前能力", metric: (r) => (r.ca == null ? "—" : String(r.ca)), mlabel: "CA", star: "ready", dropCapa: true },
    { id: "pa", label: "PA", params: { sort: "pa" }, hint: "潜力上限", metric: (r) => (r.pa == null ? "—" : String(r.pa)), mlabel: "PA", star: "potential", dropCapa: true },
    { id: "wonder", label: "新星", params: { age_max: 21, pa_min: 150, gap_min: 20, sort: "growth" }, hint: "≤21岁 · PA≥150 · 差值≥20", metric: (r) => "+" + Math.max(0, (r.pa || 0) - (r.ca || 0)), mlabel: "空间", star: "prospect" },
    { id: "ready", label: "即战力", params: { sort: "ready" }, hint: "即战力分", metric: (r) => n1(r.ready), mlabel: "即战", star: "ready" },
    { id: "value", label: "性价比", params: { sort: "cost" }, hint: "效率对身价与薪资", metric: (r) => n1(r.score), mlabel: "评分", star: "value" },
    { id: "contract", label: "合同年", params: { contract_max: 1, sort: "score" }, hint: "合同剩余 ≤1 年", metric: (r) => (r.contract_years == null ? "—" : r.contract_years + "年"), mlabel: "合同", star: "balanced" },
  ];
  function currentRank() { return RANKS.find((r) => r.id === S.rankMetric) || RANKS[0]; }

  // ------------------------------------------------------------------ data loaders
  async function loadAll() {
    const [ov, sv, wl] = await Promise.all([api("/overview"), api("/squad"), api("/watchlist")]);
    S.ov = ov; S.sv = sv; S.watch = wl || { groups: [], items: [] };
    S.rank = null; S.rankCache = {}; S.affordable = null; S.affPage = 1; S.needsOpen = {}; S.outOpen = false; S.chOpen = false; S.tabErr = null;
    if (S.tab === "rank") await loadRank(true);
    if (S.tab === "needs") await loadAffordable(true);
  }

  function affKey() {
    const sv = S.sv || {};
    return `${sv.club && sv.club.uid}|${S.affPage}|${S.affPageSize}`;
  }

  async function loadAffordable(force) {
    const sv = S.sv;
    if (!sv) return;
    const key = affKey();
    if (!force && S.affordable && S.affordable.key === key) return;
    const params = new URLSearchParams({
      page: String(S.affPage), page_size: String(S.affPageSize),
      preset: (S.ov && S.ov.preset) || (S.status && S.status.default_preset) || "balanced",
      star_scope: (S.ov && S.ov.star_scope) || (S.status && S.status.star_scope) || "abs",
    });
    const q = await api("/targets?" + params.toString());
    S.affordable = Object.assign({ key }, q);
  }

  function rankKey() {
    return [S.rankMetric, S.rankPos, S.rankAge, S.rankRealistic ? 1 : 0, S.rankPage, S.rankPageSize, JSON.stringify(S.rankFilters || {})].join("|");
  }

  async function loadRank(force) {
    const m = currentRank();
    const key = rankKey();
    S.rankCache = S.rankCache || {};
    if (!force && S.rankCache[key]) { S.rank = S.rankCache[key]; return; }
    const params = new URLSearchParams(Object.assign({ page: String(S.rankPage), page_size: String(S.rankPageSize) }, m.params));
    if (S.rankPos) params.set("pos", S.rankPos);
    if (S.rankAge === "u21") params.set("age_max", "21");
    else if (S.rankAge === "22-25") { params.set("age_min", "22"); params.set("age_max", "25"); }
    else if (S.rankAge === "26-29") { params.set("age_min", "26"); params.set("age_max", "29"); }
    else if (S.rankAge === "30") params.set("age_min", "30");
    // explicit numeric range filters override metric defaults / age chip presets
    const f = S.rankFilters || {};
    const num = (v) => v !== "" && v != null && isFinite(Number(v));
    if (num(f.ageMin)) params.set("age_min", String(Math.round(Number(f.ageMin))));
    if (num(f.ageMax)) params.set("age_max", String(Math.round(Number(f.ageMax))));
    if (num(f.caMin)) params.set("ca_min", String(Math.round(Number(f.caMin))));
    if (num(f.caMax)) params.set("ca_max", String(Math.round(Number(f.caMax))));
    if (num(f.paMin)) params.set("pa_min", String(Math.round(Number(f.paMin))));
    if (num(f.paMax)) params.set("pa_max", String(Math.round(Number(f.paMax))));
    if (num(f.gapMin)) params.set("gap_min", String(Math.round(Number(f.gapMin))));
    if (num(f.valueMax)) params.set("value_max", String(Math.round(Number(f.valueMax) * 1e6)));
    if (num(f.wageMax)) params.set("wage_max", String(Math.round(Number(f.wageMax) * 1e3)));
    if (num(f.contractMax)) params.set("contract_max", String(Number(f.contractMax)));
    // v1.12 transfer filters
    if (f.loanStatus) params.set("loan_status", f.loanStatus);
    if (f.squadStatus) params.set("squad_status", f.squadStatus);
    if (f.expiring === "1") params.set("expiring", "1");
    if (f.freeAgent === "1") params.set("free_agent", "1");
    if (f.hasOffer === "1") params.set("has_offer", "1");
    if (f.moved === "1") params.set("moved", "1");
    if (f.listedStatus) params.set("listed_status", f.listedStatus);
    if (S.rankRealistic) params.set("realistic", "1");
    const q = await api("/players?" + params.toString());
    const ps = q.page_size || S.rankPageSize;
    S.rank = {
      key, rows: q.rows || [], total: q.total || 0, page: q.page || S.rankPage, page_size: ps,
      pages: Math.max(1, Math.ceil((q.total || 0) / ps)), metric: m, note: q.note || "",
      realism_applied: !!q.realism_applied, hidden_unrealistic: q.hidden_unrealistic || 0,
      realism_ctx: q.realism_ctx || {},
    };
    S.rankCache[key] = S.rank;
    S.tabErr = null;
  }

  async function loadTab(tab, force) {
    try {
      S.tabErr = null;
      if (tab === "overview" || tab === "needs") {
        if (!S.ov || force) S.ov = await api("/overview");
        if (!S.sv || force) S.sv = await api("/squad");
        if (tab === "needs") await loadAffordable(force);
      } else if (tab === "rank") {
        await loadRank(force);
      } else if (tab === "watch") {
        S.watch = (await api("/watchlist")) || { groups: [], items: [] };
      }
    } catch (e) {
      S.tabErr = e.message || String(e);
    }
  }

  // ------------------------------------------------------------------ status polling
  async function pollStatus() {
    if (!S.mounted) return;
    let st;
    try {
      st = await api("/status");
    } catch (e) {
      if (S.status) { S.status.has_data = false; S.loading = true; S.bootStage = "连接中断，正在重试…"; render(); }
      return;
    }
    const prev = S.status || {};
    S.status = st;
    S.lastStatusAt = Date.now();
    if (!st.has_data) {
      if (!S.loading || S.shellMounted) { S.loading = true; S.shellMounted = false; }
      S.bootStage = (st.refresh && st.refresh.running) ? "正在解析存档…" : "正在读取数据…";
      render();
      return;
    }
    if (S.loading) {
      try { await loadAll(); S.error = null; } catch (e) { S.error = e.message || String(e); }
      S.loading = false;
      render();
      return;
    }
    const running = st.refresh && st.refresh.running;
    const wasRunning = prev.refresh && prev.refresh.running;
    if (running) { paintProgress(); updateTop(false); return; }
    if (wasRunning && !running) {
      if (st.refresh && st.refresh.error) toast("刷新失败：" + st.refresh.error, 3600);
      else toast("数据已更新（游戏日期 " + (st.game_date || "") + "）");
      try { await loadAll(); } catch (e) { toast(e.message || String(e)); }
      render();
      return;
    }
    if (prev.data_updated_at && st.data_updated_at !== prev.data_updated_at) {
      try { await loadAll(); } catch (e) { /* ignore */ }
      render();
      return;
    }
    paintProgress();
    updateTop(true);
  }

  // ------------------------------------------------------------------ shell
  const TABS = [["overview", "概览"], ["squad", "阵容"], ["needs", "引援"], ["rank", "排行"], ["watch", "关注"]];

  function mountShell() {
    $("#asst").innerHTML = `
      <div id="as-top"></div>
      <div id="as-progress" hidden></div>
      <div class="as-search">
        ${ic("search")}
        <input id="as-q" type="search" placeholder="搜索球员 / 职员（中英文）" autocomplete="off" spellcheck="false">
        <button class="as-qclear" id="as-qclear" data-act="clear-search" hidden title="清空">${ic("x")}</button>
        <kbd>Ctrl K</kbd>
      </div>
      <div class="seg as-tabs" id="as-tabs"></div>
      <div class="as-content" id="as-content"></div>
      <div class="as-foot" id="as-foot"></div>`;
    S.shellMounted = true;
  }

  function updateTop(light) {
    const el = $("#as-top");
    if (!el) return;
    const st = S.status || {};
    const rf = st.refresh || {};
    const club = S.ov && S.ov.club;
    const liveCls = rf.running ? "busy" : (rf.error ? "err" : "");
    const tt = fmtTime(st.data_updated_at);
    const liveTxt = rf.running ? `刷新中 ${Math.round(rf.pct || 0)}%` : (rf.error ? "刷新失败" : `已更新 ${tt.length >= 11 ? tt.slice(6) : tt}`);
    const html = `
      <div class="as-top">
        <div class="as-logo"><img src="${logoSrc()}" alt=""></div>
        <div class="as-id">
          <b>球探</b>
          <div class="sub"><span class="live ${liveCls}">${esc(liveTxt)}</span><i class="sep"></i><span>${esc(club ? club.short : "待解析")}</span><i class="sep"></i><span>${esc(st.game_date || "—")}</span></div>
        </div>
        <div class="as-tools">
          <button class="as-ib" data-act="refresh" title="立即刷新存档">${rf.running ? '<span class="spin"></span>' : ic("refresh")}</button>
        </div>
      </div>`;
    if (light && el.dataset.sig === html) return;
    el.innerHTML = html;
    el.dataset.sig = html;
  }

  function renderTabs() {
    const el = $("#as-tabs");
    if (!el) return;
    const n = (S.watch && S.watch.items && S.watch.items.length) || 0;
    el.innerHTML = TABS.map(([id, label]) => `<button class="${S.tab === id ? "active" : ""}" data-tab="${id}">${label}${id === "watch" && n ? `<span class="bcount">${n}</span>` : ""}</button>`).join("");
  }

  function renderFoot() {
    const el = $("#as-foot");
    if (!el) return;
    const st = S.status || {};
    const counts = st.counts || {};
    el.innerHTML = `<span>${counts.players ? Number(counts.players).toLocaleString() + " 名球员" : ""}${counts.staff ? " · " + Number(counts.staff).toLocaleString() + " 名职员" : ""}</span><span class="grow"></span><span>球探 · 数据与工作台同步</span>`;
  }

  function paintProgress() {
    const el = $("#as-progress");
    if (!el) return;
    const st = S.status || {};
    const rf = st.refresh || {};
    if (rf.running) {
      el.hidden = false;
      const pct = Math.max(0, Math.min(100, Number(rf.pct || 0)));
      el.innerHTML = `<div class="as-prog"><div class="row"><span class="spin" style="width:11px;height:11px;border:2px solid currentColor;border-right-color:transparent;border-radius:50%;display:inline-block;animation:as-spin .7s linear infinite"></span><span>${esc(rf.stage || "正在解析存档")} ${Math.round(pct)}%</span></div><div class="track"><i style="width:${pct}%"></i></div></div>`;
    } else if (st.pending_new_save) {
      el.hidden = false;
      el.innerHTML = `<div class="as-prog"><div class="row"><span>检测到较新存档（同一游戏月，未重算）</span><span style="margin-left:auto"><button class="as-link" data-act="refresh">立即刷新</button></span></div></div>`;
    } else {
      el.hidden = true;
      el.innerHTML = "";
    }
  }

  function skeletonHtml(n) {
    let out = "";
    for (let i = 0; i < (n || 2); i++) out += `<div class="as-skel" style="height:${i === 0 ? 86 : 120}px"></div>`;
    return out;
  }

  // ------------------------------------------------------------------ row builders
  function defaultSub(r) {
    const parts = [];
    if (r.club) parts.push(r.club);
    parts.push(r.pos_zh || posZh(r.best_pos || r.pos));
    if (r.age != null) parts.push(r.age + "岁");
    if (r.nation) parts.push(r.nation);
    if (r.role) parts.push(r.role);
    return parts.join(" · ");
  }

  // CA / PA are rendered as two separate, right-aligned columns everywhere (v1.5)
  function capaCols(r) {
    return `<span class="as-capa" title="CA 当前能力 · PA 潜力上限"><span class="ca" title="CA 当前能力">${r.ca == null ? "—" : r.ca}</span><span class="pa" title="PA 潜力上限">${r.pa == null ? "—" : r.pa}</span></span>`;
  }
  function colHead(o) {
    o = o || {};
    let h = `<span class="as-colhead" title="CA 当前能力 · PA 潜力上限">`;
    if (o.metric) h += `<span class="ph-metric"></span>`;
    h += `<span class="as-caph"><span class="as-hca">CA</span><span class="as-hpa">PA</span></span>`;
    if (o.star) h += `<span class="ph-star"></span>`;
    if (o.pill) h += `<span class="ph-pill"></span>`;
    if (o.rem) h += `<span class="ph-rem"></span>`;
    h += `</span>`;
    return h;
  }

  function realismHint(r) {
    if (!r || r.realistic !== false) return "";
    return (r.unrealistic_reasons || [])[0] || "超出范围";
  }

  function saPagerHtml(page, pageSize, total, attr, sizes, selId) {
    const pages = Math.max(1, Math.ceil((total || 0) / pageSize));
    if (!total) return "";
    const sizeOpts = (sizes || [25, 50, 100]).map((n) => `<option value="${n}" ${n === pageSize ? "selected" : ""}>${n}/页</option>`).join("");
    return `<div class="as-pager"><span>共 ${total} 人 · 第 ${page}/${pages} 页</span><span class="grow"></span>
      <button class="as-pg" ${attr}="${page - 1}" ${page <= 1 ? "disabled" : ""}>上一页</button>
      <button class="as-pg" ${attr}="${page + 1}" ${page >= pages ? "disabled" : ""}>下一页</button>
      <select class="input as-sel as-ps" id="${selId}">${sizeOpts}</select></div>`;
  }

  const AGE_CHIPS = [["", "全部年龄"], ["u21", "≤21"], ["22-25", "22-25"], ["26-29", "26-29"], ["30", "30+"]];

  function playerRowHtml(r, o) {
    o = o || {};
    const g = o.group || r.pos_group || groupFromPos(r.pos);
    let left = "";
    if (o.rank != null) left += `<span class="as-rank-no ${o.rank <= 3 ? "top3" : ""}">${o.rank}</span>`;
    if (o.avatar !== false) left += asAva(r.uid, r.name || r.display_name, g);
    left += `<span class="as-pos ${posClass(g)}">${esc(o.posText || r.pos || "—")}</span>`;
    const subTxt = (o.sub || defaultSub(r)) + (realismHint(r) ? " · " + realismHint(r) : "");
    const ts = r.transfer_status || {};
    const listedBadges = (ts.listed ? '<span class="as-listed" title="在转会名单">转会名单</span>' : "") + (ts.loan_listed ? '<span class="as-listed loan" title="在租借名单">租借名单</span>' : "");
    left += `<div class="as-nmwrap"><div class="as-nm">${esc(r.name || r.display_name || "")}${r.injured ? '<span class="warn" title="伤缺中"></span>' : ""}${r.hg ? '<span class="as-hg club" title="本队青训">本队青训</span>' : (r.hg_nation ? '<span class="as-hg nation" title="本国青训">本国青训</span>' : "")}${listedBadges}${o.pick ? '<span class="as-pick">首选</span>' : ""}</div><div class="as-sub">${esc(subTxt)}</div>${o.note ? `<div class="as-note">${esc(o.note)}</div>` : ""}</div>`;
    let right = "";
    if (o.metric) right += `<div class="as-metric"><b>${esc(o.metric)}</b><small>${esc(o.metricLabel || "")}</small></div>`;
    if (o.showCapa !== false) right += capaCols(r);
    if (o.star != null && o.star !== undefined) right += `<span class="as-star">${star5(o.star)}</span>`;
    if (o.right) right += o.right;
    return `<div class="as-row${o.pick ? " pick" : ""}" data-player="${r.uid}">${left}<div class="as-right">${right}</div></div>`;
  }

  // ------------------------------------------------------------------ content renderers
  function renderContent() {
    const el = $("#as-content");
    if (!el) return;
    if (S.searchQ && S.searchQ.trim()) { renderSearch(el); return; }
    try {
      if (S.tab === "overview") el.innerHTML = htmlOverview();
      else if (S.tab === "squad") el.innerHTML = htmlSquad();
      else if (S.tab === "needs") el.innerHTML = htmlNeeds();
      else if (S.tab === "rank") el.innerHTML = htmlRanking();
      else if (S.tab === "watch") el.innerHTML = htmlWatch();
      else el.innerHTML = "";
    } catch (e) {
      el.innerHTML = `<div class="as-card"><div class="as-empty"><div class="big">${ic("whistle")}</div>页面渲染出错<br><span class="hint">${esc(e.message || String(e))}</span></div></div>`;
    }
  }

  function htmlOverview() {
    const ov = S.ov, sv = S.sv, st = S.status || {};
    if (!ov || !ov.has_club) {
      return `<div class="as-card"><div class="as-empty"><div class="big">${ic("whistle")}</div>执教球队信息待解析<br><span class="hint">请确认存档中正在执教一支球队</span></div></div>`;
    }
    const club = ov.club || {};
    const sm = ov.summary || {};
    const budget = ov.budget || st.budget || null;
    const rows = (sv && sv.rows) || [];
    const cy = rows.filter((r) => r.contract_years != null && r.contract_years <= 1).length;
    const weak = sm.weak_groups || [];
    let h = "";

    const advice = ov.advice || [];
    if (advice.length) {
      const p = advice[0], rest = advice.slice(1);
      const levelTxt = { high: "优先", medium: "建议", low: "关注", ok: "正常" };
      h += `<div class="as-card as-focus">
        <div class="as-card-title"><b>本期重点</b><span class="hint">按处理优先级排序</span></div>
        <div class="as-focus-main lvl-${esc(p.level)}" ${p.action ? `data-adv='${esc(JSON.stringify(p.action))}'` : ""}>
          <div class="as-focus-top"><span class="as-focus-tag">${esc(p.tag || "")}</span><span class="as-focus-lv">${levelTxt[p.level] || ""}</span></div>
          <div class="as-focus-title">${esc(p.title)}</div>
          <div class="as-focus-detail">${esc(p.detail || "")}</div>
          <div class="as-focus-foot">${p.metric && p.metric !== "OK" ? `<span class="as-focus-metric">${esc(p.metric)}</span>` : `<span class="as-focus-ok">✓ 达标</span>`}<span class="as-link">${esc(p.cta || "查看")} →</span></div>
        </div>
        ${rest.length ? `<div class="as-focus-list">${rest.map((a) => `<div class="as-focus-item lvl-${esc(a.level)}" ${a.action ? `data-adv='${esc(JSON.stringify(a.action))}'` : ""}>
          <span class="as-focus-tag">${esc(a.tag || "")}</span>
          <div class="as-focus-it"><div class="as-focus-it-title">${esc(a.title)}</div><div class="as-focus-it-detail">${esc(a.detail || "")}</div></div>
          ${a.metric && a.metric !== "OK" ? `<span class="as-focus-m">${esc(a.metric)}</span>` : ""}
        </div>`).join("")}</div>` : ""}
      </div>`;
    }

    if (budget) {
      h += `<div class="as-card">
        <div class="as-card-title"><b>预算余量</b><span class="hint">随存档刷新 · ${esc(budget.month || "")}</span></div>
        <div class="as-kpis">
          <div class="as-kpi accent"><div class="t">转会预算余量</div><div class="v">${fmtMoney(budget.transfer_budget_remaining)}</div><div class="s">账户余额 ${fmtMoney(budget.balance)}</div></div>
          <div class="as-kpi green"><div class="t">周薪空间</div><div class="v">${fmtMoney(budget.wage_room_weekly)}<small>/周</small></div><div class="s">预算 ${fmtMoney(budget.wage_budget_weekly)} · 工资单 ${fmtMoney(budget.wage_payroll_weekly)}</div></div>
        </div>
      </div>`;
    }

    h += `<div class="as-card">
      <div class="as-card-title">${asCrest(club.uid, club.short, "md")}<b>${esc(club.short || "")}</b><span class="hint">${esc(club.league || "未归类")}${club.last_league_position ? " · 上季第 " + club.last_league_position : ""}</span><span class="right"><span class="pill plain">${esc(sm.formation || "")}</span></span></div>
      <div class="as-kpis">
        <div class="as-kpi"><div class="t">一线队人数</div><div class="v">${sm.n == null ? "—" : sm.n}<small>人</small></div><div class="s">均龄 ${n1(sm.avg_age)} 岁 · 周薪 ${fmtMoney(sm.total_wage)}</div></div>
        <div class="as-kpi"><div class="t">平均 CA · 最高</div><div class="v">${n1(sm.avg_ca)}<small>最高 ${club.max_ca == null ? "—" : club.max_ca}</small></div><div class="s">身价总和 ${fmtMoney(club.value_sum)}</div></div>
        <div class="as-kpi ${cy ? "orange" : ""}"><div class="t">合同年（≤1 年）</div><div class="v">${cy}<small>人</small></div><div class="s">${cy ? "下方有续约 / 出售建议" : "合同到期平稳"}</div></div>
        <div class="as-kpi ${weak.length ? "red" : ""}"><div class="t">位置短板</div><div class="v" style="font-size:14.5px;margin-top:5px">${weak.length ? weak.map(groupLabel).join("、") : "全部达标"}</div><div class="s">${weak.length ? "在「引援」查看候选" : "4 个位置组均可用"}</div></div>
      </div>
    </div>`;

    const chg = ov.changes || {};
    const ownUpAll = chg.up_own || [], ownDownAll = chg.down_own || [];
    const chCounts = chg.counts || {};
    if (chg.available && (ownUpAll.length || ownDownAll.length || (chg.summary_own && chg.summary_own.ca_changed))) {
      const allUp = ownUpAll, allDown = ownDownAll;
      const up = S.chOpen ? allUp : allUp.slice(0, 3), down = S.chOpen ? allDown : allDown.slice(0, 2);
      const moreCh = allUp.length > 3 || allDown.length > 2;
      h += `<div class="as-card" id="as-changes"><div class="as-card-title"><b>本月 CA 变化（本队）</b><span class="hint">较上次快照${ov.changes.prev_game_date ? "（" + esc(ov.changes.prev_game_date) + "）" : ""} · ↑${chCounts.own_up == null ? allUp.length : chCounts.own_up} · ↓${chCounts.own_down == null ? allDown.length : chCounts.own_down}</span>${moreCh ? `<button class="as-link" data-ch-toggle>${S.chOpen ? "收起" : `展开全部（${allUp.length + allDown.length}）`}</button>` : ""}<span class="as-colhead" title="CA 当前能力"><span class="as-hca">CA</span></span></div><div class="as-list">`;
      up.forEach((x) => {
        h += `<div class="as-row" data-player="${x.uid}">${asAva(x.uid, x.name, "")}<span class="as-pos" style="color:var(--red);background:rgba(224,53,43,.10);border-color:rgba(224,53,43,.18)">+${x.delta}</span><div class="as-nmwrap"><div class="as-nm">${esc(x.name)}</div><div class="as-sub">${esc(x.club || "")}</div></div><div class="as-right"><span class="as-capa" title="CA 当前能力"><span class="ca">${x.now == null ? "—" : x.now}</span></span></div></div>`;
      });
      down.forEach((x) => {
        h += `<div class="as-row" data-player="${x.uid}">${asAva(x.uid, x.name, "")}<span class="as-pos" style="color:var(--green);background:rgba(40,167,69,.12);border-color:rgba(40,167,69,.2)">${x.delta}</span><div class="as-nmwrap"><div class="as-nm">${esc(x.name)}</div><div class="as-sub">${esc(x.club || "")}</div></div><div class="as-right"><span class="as-capa" title="CA 当前能力"><span class="ca">${x.now == null ? "—" : x.now}</span></span></div></div>`;
      });
      h += `</div></div>`;
    }

    const outs = (sv && sv.out_list) || [];
    if (outs.length) {
      const showOuts = S.outOpen ? outs : outs.slice(0, 4);
      h += `<div class="as-card" id="as-outlist"><div class="as-card-title"><b>离队 / 续约建议</b><span class="hint">共 ${outs.length} 条</span>${outs.length > 4 ? `<button class="as-link" data-out-toggle>${S.outOpen ? "收起" : "展开全部"}</button>` : ""}</div><div class="as-list">`;
      showOuts.forEach((r) => {
        h += playerRowHtml(r, {
          posText: r.pos, group: r.pos_group,
          sub: `${r.age}岁 · ${(r.reasons || []).join("/")} · 周薪 ${fmtMoney(r.wage)}`,
          showCapa: false, star: r.stars ? r.stars.rec : null,
          right: `<span class="as-pill-s plain">${esc(r.action || "评估")}</span>`,
        });
      });
      h += `</div></div>`;
    }

    const xi = ov.best_xi;
    if (xi && xi.slots && xi.slots.length) {
      const tac = xi.tactic || {};
      h += `<div class="as-card"><div class="as-card-title"><b>最佳阵容</b><span class="hint">${esc(tac.formation || "")}${tac.mentality_zh ? " · " + esc(tac.mentality_zh) : ""}</span><button class="as-link" data-tab="squad">阵容 →</button>${colHead({ star: true })}</div><div class="as-list">`;
      xi.slots.forEach((sl) => {
        const p = sl.starter;
        if (!p) {
          h += `<div class="as-gap-row"><span class="as-pos att">${esc(sl.pos || "")}</span><div class="as-nmwrap"><div class="as-nm">缺口 · ${esc(sl.role_zh || "")}</div><div class="as-sub">该位置待补强</div></div></div>`;
          return;
        }
        const stReady = (p.stars_abs && p.stars_abs.ready) != null ? p.stars_abs.ready : (p.stars && p.stars.ready);
        h += `<div class="as-row" data-player="${p.uid}">
          ${asAva(p.uid, p.name, p.pos_group || groupFromPos(sl.pos))}
          <span class="as-pos ${posClass(p.pos_group || groupFromPos(sl.pos))}">${esc(sl.pos || p.pos || "")}</span>
          <div class="as-nmwrap"><div class="as-nm">${esc(p.name)}${p.injured ? '<span class="warn" title="伤缺中"></span>' : ""}</div><div class="as-sub">${esc(sl.role_zh || "")}${p.age != null ? " · " + p.age + "岁" : ""} · 角色分 ${n1(sl.starter_score != null ? sl.starter_score : p.role_score)}</div></div>
          <div class="as-right">${capaCols(p)}<span class="as-star">${star5(stReady)}</span></div>
        </div>`;
      });
      h += `</div></div>`;
    }
    return h;
  }

  function htmlSquad() {
    const sv = S.sv;
    if (!sv) return skeletonHtml(2);
    const rows = (sv.rows || []).filter((r) => S.squadPos === "ALL" || r.pos_group === S.squadPos);
    const sortKey = S.squadSort;
    const sorted = rows.slice().sort((a, b) => {
      const av = a[sortKey] == null ? -1 : a[sortKey];
      const bv = b[sortKey] == null ? -1 : b[sortKey];
      return bv - av;
    });
    const sorts = [["role_score", "角色分"], ["ca", "CA"], ["pa", "PA"], ["score", "综合"], ["age", "年龄"], ["value", "身价"], ["wage", "周薪"]];
    let h = `<div class="as-chiprow">
      ${[["ALL", "全部"], ["GK", "门将"], ["DEF", "后防"], ["MID", "中场"], ["ATT", "前场"]].map(([k, l]) => `<button class="as-chip ${S.squadPos === k ? "on" : ""}" data-squadpos="${k}">${l}</button>`).join("")}
      <select class="input as-sel" id="as-squad-sort" title="排序">${sorts.map(([k, l]) => `<option value="${k}" ${sortKey === k ? "selected" : ""}>按${l}</option>`).join("")}</select>
    </div>`;
    h += `<div class="as-card">
      <div class="as-card-title"><b>一线队阵容</b><span class="hint">${sorted.length} 人 · 均CA ${n1(sv.summary.avg_ca)} · 均龄 ${n1(sv.summary.avg_age)} · 周薪 ${fmtMoney(sv.summary.total_wage)}</span>${colHead({ star: true })}</div>
      <div class="as-list">`;
    if (!sorted.length) h += `<div class="as-empty">该位置组名单为空</div>`;
    sorted.forEach((r) => {
      h += playerRowHtml(r, {
        posText: r.pos, group: r.pos_group,
        sub: `${r.age}岁 · ${r.nation ? r.nation + " · " : ""}${r.role || r.pos_zh} · 角色 ${n1(r.role_score)}`,
        star: r.stars ? r.stars.ready : null,
      });
    });
    h += `</div></div>`;
    return h;
  }

  function htmlNeeds() {
    const sv = S.sv;
    if (!sv) return skeletonHtml(2);
    const weak = (sv.summary && sv.summary.weak_groups) || [];
    const diag = sv.diagnosis || {};
    let h = "";
    weak.forEach((g) => {
      const dg = diag[g] || {};
      const cands = (sv.needs && sv.needs[g]) || [];
      const total = (sv.needs_total && sv.needs_total[g]) != null ? sv.needs_total[g] : cands.length;
      const open = !!S.needsOpen[g];
      const show = open ? cands : cands.slice(0, 4);
      h += `<div class="as-card"><div class="as-card-title"><b>${groupLabel(g)} · 需补强</b><span class="hint">可用 ${dg.ready_count == null ? "—" : dg.ready_count}/${dg.required == null ? "—" : dg.required} · 最佳 ${n1(dg.best)} · 候选 ${total} 人</span>${colHead({ metric: true, star: true, pill: true })}</div>`;
      if (!cands.length) h += `<div class="as-empty" style="padding:16px">当前预算与声望范围内无合适候选</div>`;
      else {
        h += `<div class="as-list">`;
        show.forEach((c, ci) => {
          h += playerRowHtml(c, {
            posText: c.pos, group: c.pos_group, pick: ci === 0,
            sub: `${c.club || "自由身"} · ${c.age}岁 · 角色 ${n1(c.role_score)} · 身价 ${fmtMoney(c.value)}`,
            star: c.stars ? c.stars.rec : null,
            metric: `${c.delta_role > 0 ? "+" : ""}${n1(c.delta_role)}`, metricLabel: "角色差",
            right: `<span class="as-pill-s ${c.affordable === false ? "over" : c.affordable === true ? "ok" : "plain"}">${c.affordable === false ? "超预算" : c.affordable === true ? "可签" : "—"}</span>`,
          });
        });
        h += `</div>`;
        if (cands.length > 4) h += `<div class="as-more-row"><button class="as-link" data-needs-toggle="${g}">${open ? "收起" : `展开全部（${cands.length}）`}</button></div>`;
      }
      h += `</div>`;
    });

    h += `<div class="as-card"><div class="as-card-title"><b>位置组现状</b><span class="hint">点击查看该位置排行</span></div>`;
    ["GK", "DEF", "MID", "ATT"].forEach((g) => {
      const d = diag[g];
      if (!d) return;
      const pct = Math.max(0, Math.min(100, Number(d.best) || 0));
      h += `<div class="as-group-row ${d.weak ? "weak" : ""}" data-gpos="${g}"><span class="gname">${groupLabel(g)}</span><div class="gtrack"><i style="width:${pct}%"></i></div><span class="gval"><b>${n1(d.best)}</b> · ${d.ready_count == null ? "—" : d.ready_count}/${d.required == null ? "—" : d.required}</span></div>`;
    });
    h += `</div>`;

    const rctx = sv.realism_ctx || {};
    const budgetTxt = rctx.has_budget ? `预算 ${fmtMoney(rctx.transfer_budget)} · 周薪空间 ${fmtMoney(rctx.wage_room)}/周` : "未读取到预算";
    if (S.affordable && S.affordable.rows && S.affordable.rows.length) {
      const a = S.affordable;
      h += `<div class="as-card"><div class="as-card-title"><b>现实可负担升级目标</b><span class="hint">${rctx.club_short ? esc(rctx.club_short) + " · " : ""}${budgetTxt} · 共 ${a.total} 人</span>${colHead({ metric: true, star: true })}</div><div class="as-list">`;
      a.rows.forEach((r, ri) => {
        h += playerRowHtml(r, {
          posText: r.pos, group: r.pos_group, pick: ri === 0,
          sub: `${r.club} · ${r.age}岁 · 身价 ${fmtMoney(r.value)} · ${r.role || r.pos_zh} · 角色差 ${r.delta_role > 0 ? "+" : ""}${n1(r.delta_role)}`,
          star: r.stars ? r.stars.rec : null,
          metric: n1(r.score), metricLabel: "评分",
        });
      });
      h += `</div>${saPagerHtml(a.page, a.page_size, a.total, "data-affpage", [6, 10, 20], "as-aff-ps")}</div>`;
    } else if (S.affordable && !S.affordable.total) {
      h += `<div class="as-card"><div class="as-card-title"><b>现实可负担升级目标</b></div><div class="as-empty" style="padding:14px">当前预算与声望范围内无更高适配目标</div></div>`;
    } else if (rctx && rctx.has_budget === false) {
      h += `<div class="as-card"><div class="as-card-title"><b>现实可负担升级目标</b></div><div class="as-empty" style="padding:14px">当前存档的转会预算数据为空</div></div>`;
    }
    return h;
  }

  function htmlRanking() {
    const m = currentRank();
    const key = rankKey();
    if (!S.rank || S.rank.key !== key) {
      if (!S.rankLoading) {
        S.rankLoading = true;
        loadRank().then(() => {
          S.rankLoading = false;
          if (S.tab === "rank" && !S.searchQ) renderContent();
        }).catch((e) => {
          S.rankLoading = false; S.tabErr = e.message || String(e);
          if (S.tab === "rank" && !S.searchQ) renderContent();
        });
      }
      return skeletonHtml(2);
    }
    let h = `<div class="as-chiprow primary">${RANKS.map((x) => `<button class="as-chip ${S.rankMetric === x.id ? "on" : ""}" data-metric="${x.id}">${x.label}</button>`).join("")}</div>`;
    h += `<div class="as-chiprow">${[["", "全部位置"], ["GK", "门将"], ["DEF", "后防"], ["MID", "中场"], ["ATT", "前场"]].map(([k, l]) => `<button class="as-chip ${S.rankPos === k ? "on" : ""}" data-rankpos="${k}">${l}</button>`).join("")}
      <button class="as-chip ${S.rankRealistic ? "on" : ""}" data-rank-realistic title="按当前执教俱乐部的转会预算、周薪空间与声望过滤">${S.rankRealistic ? "现实目标 ✓" : "现实目标"}</button></div>`;
    const f = S.rankFilters || {};
    const rng = (rf, min, max, step) => `<input class="as-num" data-rf="${rf}" type="number" inputmode="decimal"${min != null ? ` min="${min}"` : ""}${max != null ? ` max="${max}"` : ""}${step ? ` step="${step}"` : ""} placeholder="—" value="${esc(f[rf] || "")}" aria-label="${rf}">`;
    h += `<div class="as-filterbar">
      <span class="as-fg"><label>年龄</label>${rng("ageMin", 14, 45)}<i>–</i>${rng("ageMax", 14, 45)}</span>
      <span class="as-fg"><label>CA</label>${rng("caMin", 0, 200)}<i>–</i>${rng("caMax", 0, 200)}</span>
      <span class="as-fg"><label>PA</label>${rng("paMin", 0, 200)}<i>–</i>${rng("paMax", 0, 200)}</span>
      <button class="as-chip ${S.rankMore ? "on" : ""}" data-rank-more>${S.rankMore ? "收起筛选 ▴" : "更多筛选 ▾"}</button>
      <button class="as-link" data-rank-reset>清空筛选</button>
    </div>`;
    if (S.rankMore) {
      h += `<div class="as-filterbar adv">
        <span class="as-fg"><label>成长空间≥</label>${rng("gapMin", 0, 200)}</span>
        <span class="as-fg"><label>身价≤</label>${rng("valueMax", 0, null, 0.5)}<i>M</i></span>
        <span class="as-fg"><label>周薪≤</label>${rng("wageMax", 0, null, 1)}<i>K</i></span>
        <span class="as-fg"><label>合同≤</label>${rng("contractMax", 0, null, 0.5)}<i>年</i></span>
      </div>`;
      // v1.12 转会条件区块
      const sq = new Set((f.squadStatus || "").split(",").filter(Boolean));
      h += `<div class="as-filterbar adv tf-panel">`;
      h += `<span class="as-fg tf-row"><label>实际租借</label>${LOAN_STATUS_CHIPS.map(([k, l]) =>
        `<button class="as-chip tf-chip ${(f.loanStatus || "") === k ? "on" : ""}" data-tf="loanStatus" data-tfv="${k}">${l}</button>`).join("")}</span>`;
      h += `<span class="as-fg tf-row"><label>地位</label>${SQUAD_STATUS_CHIPS.map((k) =>
        `<button class="as-chip tf-chip ${sq.has(k) ? "on" : ""}" data-tf="squadStatus" data-tfv="${k}">${k}</button>`).join("")}</span>`;
      h += `<span class="as-fg tf-row"><label>状态</label>${TRANSFER_FLAG_CHIPS.map(([k, l]) =>
        `<button class="as-chip tf-chip ${f[k] === "1" ? "on" : ""}" data-tf="${k}" data-tfv="${f[k] === "1" ? "" : "1"}">${l}</button>`).join("")}</span>`;
      if (LISTING_AVAILABLE) {
        h += `<span class="as-fg tf-row"><label>转会/租借名单</label>${LISTED_STATUS_CHIPS.map(([k, l]) =>
          `<button class="as-chip tf-chip ${(f.listedStatus || "") === k ? "on" : ""}" data-tf="listedStatus" data-tfv="${k}">${l}</button>`).join("")}</span>`;
      }
      h += `</div>`;
    }
    h += `<div class="as-chiprow">${AGE_CHIPS.map(([k, l]) => `<button class="as-chip ${S.rankAge === k ? "on" : ""}" data-rankage="${k}">${l}</button>`).join("")}</div>`;
    if (S.rank.realism_applied) {
      const rc = S.rank.realism_ctx || {};
      h += `<div class="as-notice"><span>现实目标 · ${esc(rc.club_short || "本队")}（声望 ${rc.club_rep || "—"}${rc.has_budget ? ` · 转会预算 ${fmtMoney(rc.transfer_budget)} · 周薪空间 ${fmtMoney(rc.wage_room)}/周` : ""}）· 隐藏 ${S.rank.hidden_unrealistic || 0} 人</span><button class="as-link" data-rank-realistic>查看全体</button></div>`;
    }
    h += `<div class="as-card"><div class="as-card-title"><b>${m.label}排行</b><span class="hint">${esc(m.hint)} · 共 ${S.rank.total} 人</span>${m.dropCapa ? "" : colHead({ metric: true, star: true })}</div><div class="as-list">`;
    if (!S.rank.rows.length) h += `<div class="as-empty">调整筛选条件以查看结果</div>`;
    const offset = (S.rank.page - 1) * S.rank.page_size;
    S.rank.rows.forEach((r, i) => {
      const stars = r.stars_abs || (r.stars ? { balanced: r.stars.rec, ready: r.stars.ready, potential: r.stars.potential } : {});
      const sv = m.star ? stars[m.star] : null;
      h += playerRowHtml(r, {
        rank: offset + i + 1, posText: r.pos, group: r.pos_group,
        sub: `${r.club || "自由身"} · ${r.age}岁 · ${r.nation ? r.nation + " · " : ""}${r.role || r.pos_zh}`,
        showCapa: !m.dropCapa,
        metric: m.metric(r), metricLabel: m.mlabel,
        star: sv != null ? sv : (r.stars ? r.stars.rec : null),
      });
    });
    h += `</div>${saPagerHtml(S.rank.page, S.rank.page_size, S.rank.total, "data-rankpage", [25, 50, 100], "as-rank-ps")}</div>`;
    return h;
  }

  function htmlWatch() {
    const wl = S.watch || { groups: [], items: [] };
    const items = wl.items || [];
    if (!items.length) {
      return `<div class="as-card"><div class="as-empty"><div class="big">${ic("star")}</div>关注名单为空<br><span class="hint">在球员详情点击 ☆ 加入关注<br>刷新存档后显示 CA / PA 与转会变化</span></div></div>`;
    }
    const order = ["清退", "冬窗目标", "待考察", "青训", "默认"].concat(wl.groups || []);
    const groups = [];
    items.forEach((it) => { const g = it.group || "默认"; if (!groups.includes(g)) groups.push(g); });
    groups.sort((a, b) => {
      const ia = order.indexOf(a), ib = order.indexOf(b);
      return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib);
    });
    let h = "";
    if (wl.changed_count) h += `<div class="as-card tight" style="background:var(--accent-soft)"><div class="row" style="display:flex;align-items:center;gap:6px;font-size:12px"><b style="color:var(--accent)">${wl.changed_count} 名关注对象有变化</b><span class="hint" style="margin-left:auto;color:var(--muted)">CA/PA 或转会</span></div></div>`;
    groups.forEach((g) => {
      const list = items.filter((it) => (it.group || "默认") === g);
      const hasPlayer = list.some((it) => !it.missing && (it.type || "player") !== "staff");
      h += `<div class="as-card"><div class="as-card-title"><b>${esc(g)}</b><span class="hint">${list.length} 人</span>${hasPlayer ? colHead({ star: true, rem: true }) : ""}</div><div class="as-list">`;
      list.forEach((it) => {
        const isStaff = it.type === "staff";
        const row = it.row || {};
        const uid = it.uid;
        const delta = it.change && it.change.ca ? `<span class="delta-${it.change.ca > 0 ? "up" : "down"}">${it.change.ca > 0 ? "+" + it.change.ca : it.change.ca}</span>` : "";
        if (it.missing) {
          h += `<div class="as-row"><div class="as-nmwrap"><div class="as-nm">已不在数据中</div><div class="as-sub">UID ${esc(uid)}</div></div><button class="as-rem" data-remove="${uid}" title="移出关注">${ic("trash")}</button></div>`;
          return;
        }
        if (isStaff) {
          h += `<div class="as-row" data-staff="${uid}">${asAva(uid, row.name, "mid")}<span class="as-pos mid">${esc(jobBadge(row.job_label))}</span><div class="as-nmwrap"><div class="as-nm">${esc(row.name || "")}</div><div class="as-sub">${esc(row.job_label || "")} · ${esc(row.club || "自由身")}${it.note ? " · " + esc(it.note) : ""}</div></div><button class="as-rem" data-remove="${uid}" title="移出关注">${ic("trash")}</button></div>`;
          return;
        }
        const sub = `${row.club || "自由身"} · ${row.pos_zh || posZh(row.pos)}${row.age != null ? " · " + row.age + "岁" : ""}`;
        h += `<div class="as-row" data-player="${uid}">
          ${asAva(uid, row.name, row.pos_group)}
          <span class="as-pos ${posClass(row.pos_group)}">${esc(row.pos || "—")}</span>
          <div class="as-nmwrap"><div class="as-nm">${esc(row.name || "")}${delta}</div><div class="as-sub">${esc(sub)}</div>${it.note ? `<div class="as-note">备注：${esc(it.note)}</div>` : ""}</div>
          <div class="as-right">${capaCols(row)}<span class="as-star">${star5(row.stars ? row.stars.rec : null)}</span></div>
          <button class="as-rem" data-remove="${uid}" title="移出关注">${ic("trash")}</button>
        </div>`;
      });
      h += `</div></div>`;
    });
    return h;
  }

  function renderSearch(el) {
    const q = S.searchQ.trim();
    const res = S.searchRes;
    if (!res) {
      el.innerHTML = `<div class="as-card"><div class="as-empty" style="padding:18px">正在搜索「${esc(q)}」…</div></div>`;
      return;
    }
    let h = "";
    const players = res.players || [];
    const staff = res.staff || [];
    if (players.length) {
      h += `<div class="as-card"><div class="as-card-title"><b>球员</b><span class="hint">${players.length} 条匹配 · 按综合推荐</span>${colHead({})}</div><div class="as-list">`;
      players.forEach((p) => {
        h += `<div class="as-row" data-player="${p.uid}">
          ${asAva(p.uid, p.name, groupFromPos(p.pos))}
          <span class="as-pos ${posClass(groupFromPos(p.pos))}">${esc(p.pos || "—")}</span>
          <div class="as-nmwrap"><div class="as-nm">${esc(p.name)}</div><div class="as-sub">${esc(p.club || "自由身")} · ${esc(posZh(p.pos))}</div></div>
          <div class="as-right">${capaCols(p)}</div>
        </div>`;
      });
      h += `</div></div>`;
    }
    if (staff.length) {
      h += `<div class="as-card"><div class="as-card-title"><b>职员</b><span class="hint">点击查看职员档案</span></div><div class="as-list">`;
      staff.forEach((s) => {
        h += `<div class="as-row" data-staff="${s.uid}">
          ${asAva(s.uid, s.name, "mid")}
          <span class="as-pos mid">${esc(jobBadge(s.job))}</span>
          <div class="as-nmwrap"><div class="as-nm">${esc(s.name)}</div><div class="as-sub">${esc(s.job || "职员")} · ${esc(s.club || "自由身")}</div></div>
          <div class="as-right"><span class="as-link">职员档案 ↗</span></div>
        </div>`;
      });
      h += `</div></div>`;
    }
    if (!h) {
      h = `<div class="as-card"><div class="as-empty"><div class="big">${ic("search")}</div>无匹配「${esc(q)}」的球员或职员<br><span class="hint">可尝试英文姓或名，例如 Saka、Haaland</span></div></div>`;
    }
    el.innerHTML = h;
  }

  // ------------------------------------------------------------------ detail overlay
  function isWatched(uid) {
    return ((S.watch && S.watch.items) || []).some((it) => String(it.uid) === String(uid) && (it.type || "player") === "player");
  }

  async function openPlayer(uid) {
    S.detail = { kind: "player", uid, loading: true, data: null, error: null };
    renderOverlay();
    try {
      const d = await api(`/player/${uid}`);
      if (!S.detail || S.detail.uid !== uid) return;
      S.detail = { kind: "player", uid, loading: false, data: d, error: null };
    } catch (e) {
      if (!S.detail || S.detail.uid !== uid) return;
      S.detail = { kind: "player", uid, loading: false, data: null, error: e.message || String(e) };
    }
    renderOverlay();
    const body = $("#as-overlay .as-dbody");
    if (body) body.scrollTop = 0;
  }

  function closeDetail() {
    S.detail = null;
    renderOverlay();
  }

  function renderOverlay() {
    const el = $("#as-overlay");
    if (!el) return;
    if (!S.detail) { el.style.display = "none"; el.innerHTML = ""; return; }
    el.style.display = "block";
    if (S.detail.error) {
      el.innerHTML = `<div class="as-detail"><div class="as-dhead"><button class="as-ib" data-act="back" title="返回">${ic("back")}</button><div class="dt"><b>加载失败</b><span>${esc(String(S.detail.uid))}</span></div></div><div class="as-dbody"><div class="as-card"><div class="as-empty">${esc(S.detail.error)}</div></div></div></div>`;
      return;
    }
    if (S.detail.loading || !S.detail.data) {
      el.innerHTML = `<div class="as-detail"><div class="as-dhead"><button class="as-ib" data-act="back" title="返回">${ic("back")}</button><div class="dt"><b>加载中…</b><span>球员详情</span></div></div><div class="as-dbody"><div class="as-skel" style="height:130px"></div><div class="as-skel" style="height:200px"></div></div></div>`;
      return;
    }
    renderPlayerDetail(el, S.detail.data);
  }

  const GK_ONLY = ["handling", "aerial_reach", "command_of_area", "communication", "kicking", "throwing", "one_on_ones", "reflexes", "eccentricity", "rushing_out", "punching"];
  const OUTFIELD_ONLY = ["corners", "crossing", "dribbling", "finishing", "free_kick_taking", "heading", "long_shots", "long_throws", "marking", "off_the_ball", "passing", "penalty_taking", "tackling", "technique"];
  const HIDDEN_ATTR = ["dirtiness", "injury_proneness", "versatility"];

  function attrRowHtml(x, isKey) {
    const v = Math.max(0, Math.min(20, Number(x.v) || 0));
    const cls = v >= 16 ? "hi" : v >= 13 ? "" : v >= 10 ? "lo" : "bad";
    return `<div class="as-attr ${cls}${isKey ? " is-key" : ""}"><span class="an">${esc(x.label)}</span><span class="track"><i style="width:${(v / 20) * 100}%"></i></span><span class="av">${Math.round(v)}</span></div>`;
  }
  function scoreCard(t, v, s, starVal) {
    const sub = starVal !== undefined ? star5(starVal) : esc(s || "");
    return `<div class="as-score"><div class="t">${esc(t)}</div><div class="v">${esc(v)}</div><div class="s">${sub}</div></div>`;
  }
  function kvRow(k, v) {
    return `<div class="as-kv"><span>${esc(k)}</span><b>${esc(v)}</b></div>`;
  }

  function renderPlayerDetail(el, d) {
    const p = d.player || {};
    const preset = d.preset || (S.config && S.config.settings && S.config.settings.default_preset) || "balanced";
    const ps = p.preset_scores || {};
    const recScore = ps[preset];
    const stars = p.stars_abs || {};
    const starRec = stars[preset] != null ? stars[preset] : stars.balanced;
    const starReady = stars.ready;
    const starPot = stars.potential;
    const watched = isWatched(p.uid);
    const club = p.club_short || (d.club && d.club.short) || "自由身";
    const league = (d.league && d.league.short) || "";
    const attrs = p.attrs || {};
    const attrZh = (S.meta && S.meta.attr_zh) || {};
    let keys = Object.keys(attrs).filter((k) => !HIDDEN_ATTR.includes(k));
    if (p.pos_group === "GK") keys = keys.filter((k) => !OUTFIELD_ONLY.includes(k));
    else keys = keys.filter((k) => !GK_ONLY.includes(k));
    const all = keys.map((k) => ({ k, v: Number(attrs[k] == null ? 0 : attrs[k]), label: attrZh[k] || k })).filter((x) => !isNaN(x.v));
    const sorted = all.slice().sort((a, b) => b.v - a.v);
    const strengths = sorted.slice(0, 6);
    const topKeys = new Set(strengths.map((x) => x.k));
    const weaknesses = sorted.slice().reverse().filter((x) => !topKeys.has(x.k)).slice(0, 3);
    const keyAttrs = d.key_attrs || [];
    const keySet = new Set(keyAttrs.map((k) => k.key));
    const roles = Object.entries(p.role_scores || {}).sort((a, b) => b[1] - a[1]).slice(0, 5).map(([k, v]) => ({
      label: (d.role_info && d.role_info[k] && d.role_info[k].label) || k, v: Number(v) || 0,
    }));
    const natTxt = (p.nation_zh || p.nation || "—") + (((p.second_nations_zh || p.second_nations || []).length) ? " / " + (p.second_nations_zh || p.second_nations).join("、") : "");
    const hgClub = (p.hg_club != null) ? !!p.hg_club : !!(d.managed_uid && (p.home_grown_clubs || []).includes(d.managed_uid));
    const hgNat = (p.hg_nation != null) ? !!p.hg_nation : (p.hg_nation === true);
    const hgTxt = (hgClub ? "本队青训" : (hgNat ? "本国青训" : "非本国青训")) + (((p.home_grown_nations_zh || []).length) ? " · 青训国家 " + (p.home_grown_nations_zh || []).join("、") : "");
    const keyCards = keyAttrs.length ? `<div class="as-card">
          <div class="as-card-title"><b>重点属性</b><span class="hint">${esc(d.role_label || "最佳角色")}关键属性 · 当前 / 角色目标</span></div>
          <div class="as-keygrid">${keyAttrs.map((k) => {
            const val = Number(k.value || 0); const tgt = Number(k.target || 0);
            const stZh = { hit: "达标", near: "接近", gap: "短板" }[k.status] || "";
            return `<div class="as-keyattr ${esc(k.status)}">
              <div class="ka-top"><span class="ka-name">${esc(k.label)}</span><span class="ka-val">${Math.round(val)}<span style="font-size:11px;font-weight:500;color:var(--secondaryLabel)"> / ${Math.round(tgt)}</span></span></div>
              <div class="ka-meta"><span class="ka-track"><i style="width:${Math.max(0, Math.min(100, Math.round(val * 5)))}%"></i></span><span>${stZh}${k.status !== "hit" && k.gap ? " −" + Math.round(k.gap) : ""}</span></div>
            </div>`;
          }).join("")}</div>
        </div>` : "";
    const footTxt = footLabel(p);
    const tags = (p.tags || []).filter((t) => !["左脚", "右脚", "双足", footTxt].includes(t)).slice(0, 4).map(tagPill).join("");
    const height = p.height_cm ? `${p.height_cm} cm` : "";
    const contractTxt = p.contract_years != null ? `${p.contract_years} 年${p.contract_end ? "（" + p.contract_end + "）" : ""}` : "—";
    const ri = d.realism || {};
    const realTxt = ri.own_club ? "本队球员" : (ri.realistic ? "可签（预算与声望范围内）" : "超出范围：" + ((ri.reasons || []).join("、") || "—"));
    const realCls = ri.own_club ? "blue" : (ri.realistic ? "green" : "red");

    el.innerHTML = `<div class="as-detail">
      <div class="as-dhead">
        <button class="as-ib" data-act="back" title="返回">${ic("back")}</button>
        ${asAva(p.uid, p.display_name || p.name_en, p.pos_group, "lg")}
        <div class="dt"><b>${esc(p.display_name || p.name_zh || p.name_en || "")}</b><span>${esc(p.name_en || "")}</span></div>
        <div class="as-tools">
          <button class="as-ib ${watched ? "on" : ""}" data-act="watch-toggle" data-uid="${p.uid}" title="${watched ? "移出关注" : "加入关注"}">${starSvg(watched)}</button>
          <button class="as-ib" data-act="copy" title="复制姓名">${ic("copy")}</button>
          <button class="as-ib" data-act="open-workbench" data-uid="${p.uid}" title="在球员页查看">${ic("window")}</button>
        </div>
      </div>
      <div class="as-dbody">
        <div class="as-card">
          <div class="as-hero-sub">${asCrest(d.club ? d.club.uid : p.club_uid, club, "sm")}<b>${esc(club)}</b>${league ? `<span>${esc(league)}</span>` : ""}${d.squad_best != null ? `<span>同位置队内最佳 ${n1(d.squad_best)}</span>` : ""}</div>
          <div class="as-pills">
            <span class="pill plain">${p.age != null ? p.age + " 岁" : "—"}</span>
            <span class="pill plain">${esc(natTxt)}</span>
            <span class="pill blue">${esc(posZh(p.best_pos))}</span>
            ${height ? `<span class="pill plain">${height}</span>` : ""}
            <span class="pill plain">${footLabel(p)}</span>
            ${hgClub ? '<span class="pill blue">本队青训</span>' : (hgNat ? '<span class="pill green">本国青训</span>' : "")}
            ${(p.transfer_status || {}).listed ? '<span class="pill green">转会名单</span>' : ""}
            ${(p.transfer_status || {}).loan_listed ? '<span class="pill green">租借名单</span>' : ""}
            ${tags}
          </div>
          ${p.reason ? `<div class="as-reason" style="margin-top:9px">${esc(p.reason)}</div>` : ""}
        </div>
        <div class="as-score-grid">
          ${scoreCard("CA 当前能力", p.ca == null ? "—" : String(p.ca), "")}
          ${scoreCard("PA 潜力上限", p.pa == null ? "—" : String(p.pa), "")}
          ${scoreCard("最佳角色分", n1(p.best_role_score), roleLabel(d, p.best_role))}
          ${scoreCard("即战力", n1(p.ready), "", starReady)}
          ${scoreCard("潜力上限", n1(p.potential), "", starPot)}
          ${scoreCard(presetLabel(preset) + "推荐", n1(recScore), "", starRec)}
        </div>
        <div class="as-card">
          <div class="as-card-title"><b>能力雷达</b><span class="hint">0–20 属性均值</span></div>
          <div class="as-radar-wrap">${radarSvg(p.pos_group === "GK" ? RADAR_GK : RADAR_PLAYER, attrs, "能力雷达")}</div>
        </div>
        ${keyCards}
        <div class="as-card">
          <div class="as-card-title"><b>优势属性</b><span class="hint">前 6 项${p.pos_group === "GK" ? " · 门将属性" : ""}</span></div>
          ${strengths.map((x) => attrRowHtml(x, keySet.has(x.k))).join("") || `<div class="as-empty" style="padding:12px">—</div>`}
        </div>
        <div class="as-card">
          <div class="as-card-title"><b>短板提示</b><span class="hint">低值属性</span></div>
          ${weaknesses.map((x) => attrRowHtml(x, keySet.has(x.k))).join("") || `<div class="as-empty" style="padding:12px">—</div>`}
        </div>
        <div class="as-card">
          <div class="as-card-title"><b>最佳角色前 5</b><span class="hint">评分 0–100</span></div>
          ${roles.map((r) => `<div class="as-role-row"><span class="rn">${esc(r.label)}</span><div class="rtrack"><i style="width:${Math.max(0, Math.min(100, r.v))}%"></i></div><span class="rv">${n1(r.v)}</span></div>`).join("")}
        </div>
        <div class="as-card">
          <div class="as-card-title"><b>合同与身价</b></div>
          ${d.realism ? `<div class="as-kv"><span>可签性</span><b><span class="pill ${realCls}">${esc(realTxt)}</span></b></div>` : ""}
          ${kvRow("身价", p.value == null ? "未知" : fmtMoney(p.value))}
          ${kvRow("周薪", p.wage == null ? "—" : fmtMoney(p.wage) + " /周")}
          ${kvRow("合同", contractTxt)}
          ${kvRow("国籍", natTxt)}
          ${kvRow("青训资格", hgTxt)}
          ${p.injured ? kvRow("状态", "伤缺中") : ""}
          ${p.on_loan ? kvRow("租借", p.loan_out ? "外租中" : "租入") : ""}
        </div>
        <div class="as-dactions">
          <button class="btn ${watched ? "" : "primary"}" data-act="watch-toggle" data-uid="${p.uid}">${watched ? "移出关注" : "☆ 加入关注"}</button>
          <button class="btn" data-act="open-workbench" data-uid="${p.uid}">球员页详情 ↗</button>
        </div>
      </div>
    </div>`;
  }

  // ------------------------------------------------------------------ actions
  function updateTopOnly() { updateTop(false); }

  async function doRefresh() {
    try {
      const r = await api("/refresh", { method: "POST", body: {} });
      if (r.status) S.status = r.status;
      paintProgress();
      updateTopOnly();
      toast(r.started ? "已开始刷新存档" : "正在刷新中…");
    } catch (e) {
      toast("刷新失败：" + (e.message || e));
    }
  }

  async function openWorkbench(playerUid, staffUid) {
    if (S.detail) closeDetail();
    if (window.FMScoutApp) {
      try {
        if (staffUid != null && window.FMScoutApp.openStaff) { await window.FMScoutApp.openStaff(Number(staffUid)); return; }
        if (playerUid != null && window.FMScoutApp.openPlayer) { await window.FMScoutApp.openPlayer(Number(playerUid)); return; }
      } catch (e) { toast(e.message || String(e)); return; }
    }
    toast("请在左侧导航打开对应页面");
  }

  async function toggleWatch(uid) {
    const on = isWatched(uid);
    try {
      const res = await api("/watchlist", { method: "POST", body: on ? { action: "remove", uid } : { action: "add", uid, type: "player", group: "默认" } });
      if (res && res.watchlist) S.watch = res.watchlist;
      else S.watch = await api("/watchlist");
      toast(on ? "已移出关注" : "已加入关注");
      if (window.FMScoutApp && window.FMScoutApp.refreshWatchBadge) window.FMScoutApp.refreshWatchBadge();
      renderOverlay();
      renderTabs();
      if (S.tab === "watch" && !S.searchQ) renderContent();
    } catch (e) {
      toast("操作失败：" + (e.message || e));
    }
  }

  async function removeWatch(uid) {
    try {
      const res = await api("/watchlist", { method: "POST", body: { action: "remove", uid } });
      if (res && res.watchlist) S.watch = res.watchlist;
      else S.watch = await api("/watchlist");
      toast("已移出关注");
      if (window.FMScoutApp && window.FMScoutApp.refreshWatchBadge) window.FMScoutApp.refreshWatchBadge();
      if (S.detail && String(S.detail.uid) === String(uid)) renderOverlay();
      renderTabs();
      if (S.tab === "watch" && !S.searchQ) renderContent();
    } catch (e) {
      toast("移除失败：" + (e.message || e));
    }
  }

  async function copyText(text) {
    try {
      if (navigator.clipboard && window.isSecureContext) {
        await navigator.clipboard.writeText(text);
        return true;
      }
    } catch (e) { /* fallback below */ }
    try {
      const ta = document.createElement("textarea");
      ta.value = text; ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      const ok = document.execCommand("copy");
      ta.remove();
      return ok;
    } catch (e) { return false; }
  }

  function clearSearch() {
    S.searchQ = ""; S.searchRes = null;
    clearTimeout(S.searchTimer);
    const q = $("#as-q");
    if (q) { q.value = ""; }
    const c = $("#as-qclear");
    if (c) c.hidden = true;
    renderContent();
  }

  async function switchTab(tab) {
    clearSearch();
    S.tab = tab;
    localStorage.setItem("sa_tab", tab);
    if (tab === "needs") { S.affPage = 1; S.needsOpen = {}; }
    if (tab === "rank") { S.rankPage = 1; }
    renderTabs();
    const c = $("#as-content");
    if (c) { c.innerHTML = skeletonHtml(2); c.scrollTop = 0; }
    await loadTab(tab);
    renderContent();
    const c2 = $("#as-content");
    if (c2) c2.scrollTop = 0;
  }

  async function reloadTab() {
    const c = $("#as-content");
    if (c) c.innerHTML = skeletonHtml(2);
    S.ov = null; S.sv = null;
    await loadTab(S.tab, true);
    renderContent();
  }

  // ------------------------------------------------------------------ events
  document.addEventListener("click", async (e) => {
    if (!S.ROOT) return;
    const t = e.target;
    if (!t || !t.closest || !t.closest("#sa-root")) return;

    const rem = t.closest("[data-remove]");
    if (rem) { e.stopPropagation(); await removeWatch(rem.dataset.remove); return; }

    const actEl = t.closest("[data-act]");
    if (actEl) {
      const act = actEl.dataset.act;
      if (act === "refresh") { await doRefresh(); return; }
      if (act === "back") { closeDetail(); return; }
      if (act === "watch-toggle") { await toggleWatch(Number(actEl.dataset.uid)); return; }
      if (act === "open-workbench") { await openWorkbench(Number(actEl.dataset.uid)); return; }
      if (act === "copy") {
        const nm = S.detail && S.detail.data && S.detail.data.player ? S.detail.data.player.display_name : "";
        const ok = await copyText(nm || "");
        toast(ok ? "已复制姓名" : "复制失败");
        return;
      }
      if (act === "clear-search") { clearSearch(); const q = $("#as-q"); if (q) q.focus(); return; }
      if (act === "retry-boot") { if (window.FMScoutApp && window.FMScoutApp.go) window.FMScoutApp.go("#/assistant"); else location.reload(); return; }
      if (act === "retry-tab") { await reloadTab(); return; }
    }

    const tabEl = t.closest("[data-tab]");
    if (tabEl) {
      if (tabEl.dataset.tab === S.tab && !S.detail) {
        const c = $("#as-content"); if (c) c.scrollTop = 0;
        return;
      }
      await switchTab(tabEl.dataset.tab);
      return;
    }

    const sp = t.closest("[data-squadpos]");
    if (sp) {
      S.squadPos = sp.dataset.squadpos; localStorage.setItem("sa_squad_pos", S.squadPos);
      renderContent(); return;
    }

    const advEl = t.closest("[data-adv]");
    if (advEl) {
      let act = {};
      try { act = JSON.parse(advEl.dataset.adv || "{}") || {}; } catch (err) { act = {}; }
      if (act.type === "needs") { await switchTab("needs"); return; }
      if (act.type === "squad") { await switchTab("squad"); return; }
      if (act.type === "outlist") {
        S.outOpen = true; renderContent();
        const node = $("#as-outlist"); if (node) node.scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      if (act.type === "changes") {
        S.chOpen = true; renderContent();
        const node = $("#as-changes"); if (node) node.scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
      return;
    }

    const met = t.closest("[data-metric]");
    if (met) {
      S.rankMetric = met.dataset.metric; localStorage.setItem("sa_metric", S.rankMetric);
      S.rankPage = 1; S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent(); return;
    }

    const rp = t.closest("[data-rankpos]");
    if (rp) {
      S.rankPos = rp.dataset.rankpos; S.rankPage = 1; S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent(); return;
    }

    const ra = t.closest("[data-rankage]");
    if (ra) {
      const k = ra.dataset.rankage;
      S.rankAge = k; localStorage.setItem("sa_rank_age", S.rankAge);
      const f = S.rankFilters || (S.rankFilters = {});
      if (k === "u21") { f.ageMin = ""; f.ageMax = "21"; }
      else if (k === "22-25") { f.ageMin = "22"; f.ageMax = "25"; }
      else if (k === "26-29") { f.ageMin = "26"; f.ageMax = "29"; }
      else if (k === "30") { f.ageMin = "30"; f.ageMax = ""; }
      else { f.ageMin = ""; f.ageMax = ""; }
      saveRankFilters();
      S.rankPage = 1; S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent(); return;
    }

    const rm = t.closest("[data-rank-more]");
    if (rm) { S.rankMore = !S.rankMore; renderContent(); return; }

    const tf = t.closest("[data-tf]");
    if (tf) {
      const key = tf.dataset.tf, val = tf.dataset.tfv || "";
      const f = S.rankFilters || (S.rankFilters = {});
      if (key === "squadStatus") {
        const s = new Set((f.squadStatus || "").split(",").filter(Boolean));
        if (s.has(val)) s.delete(val); else s.add(val);
        f.squadStatus = Array.from(s).join(",");
      } else {
        f[key] = val;
      }
      saveRankFilters();
      S.rankPage = 1; S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent(); return;
    }

    const rreset = t.closest("[data-rank-reset]");
    if (rreset) {
      S.rankFilters = Object.assign({}, RF_DEFAULT);
      S.rankAge = ""; localStorage.setItem("sa_rank_age", "");
      saveRankFilters();
      S.rankPage = 1; S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent(); return;
    }

    const rr = t.closest("[data-rank-realistic]");
    if (rr) {
      S.rankRealistic = !S.rankRealistic;
      localStorage.setItem("sa_realistic", S.rankRealistic ? "1" : "0");
      S.rankPage = 1; S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent(); return;
    }

    const rpg = t.closest("[data-rankpage]");
    if (rpg && !rpg.disabled) {
      S.rankPage = Math.max(1, Number(rpg.dataset.rankpage) || 1);
      S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent(); return;
    }

    const apg = t.closest("[data-affpage]");
    if (apg && !apg.disabled) {
      S.affPage = Math.max(1, Number(apg.dataset.affpage) || 1);
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadAffordable(true);
      renderContent(); return;
    }

    const nt = t.closest("[data-needs-toggle]");
    if (nt) {
      const g = nt.dataset.needsToggle;
      S.needsOpen[g] = !S.needsOpen[g];
      renderContent(); return;
    }

    const ot = t.closest("[data-out-toggle]");
    if (ot) { S.outOpen = !S.outOpen; renderContent(); return; }

    const ct = t.closest("[data-ch-toggle]");
    if (ct) { S.chOpen = !S.chOpen; renderContent(); return; }

    const gp = t.closest("[data-gpos]");
    if (gp) {
      S.rankPos = gp.dataset.gpos; S.rankMetric = "score"; localStorage.setItem("sa_metric", S.rankMetric);
      S.rankPage = 1; S.rank = null;
      await switchTab("rank");
      return;
    }

    const pl = t.closest("[data-player]");
    if (pl) { await openPlayer(Number(pl.dataset.player)); return; }

    const stf = t.closest("[data-staff]");
    if (stf) { await openWorkbench(null, Number(stf.dataset.staff)); return; }
  });

  document.addEventListener("change", async (e) => {
    if (!S.ROOT) return;
    if (e.target && e.target.id === "as-squad-sort") {
      S.squadSort = e.target.value;
      localStorage.setItem("sa_squad_sort", S.squadSort);
      renderContent();
    }
    if (e.target && e.target.id === "as-rank-ps") {
      S.rankPageSize = Number(e.target.value) || 25;
      localStorage.setItem("sa_rank_ps", String(S.rankPageSize));
      S.rankPage = 1; S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent();
    }
    if (e.target && e.target.id === "as-aff-ps") {
      S.affPageSize = Number(e.target.value) || 6;
      S.affPage = 1;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadAffordable(true);
      renderContent();
    }
    if (e.target && e.target.dataset && e.target.dataset.rf) {
      const key = e.target.dataset.rf;
      const f = S.rankFilters || (S.rankFilters = {});
      f[key] = e.target.value.trim();
      if (key === "ageMin" || key === "ageMax") S.rankAge = "";
      saveRankFilters();
      S.rankPage = 1; S.rank = null;
      const c = $("#as-content"); if (c) c.innerHTML = skeletonHtml(2);
      await loadRank();
      renderContent();
    }
  });

  function handleSearchInput(v) {
    S.searchQ = v || "";
    const clr = $("#as-qclear");
    if (clr) clr.hidden = !S.searchQ;
    clearTimeout(S.searchTimer);
    if (!S.searchQ.trim()) { S.searchRes = null; renderContent(); return; }
    S.searchRes = null;
    renderContent();
    const applied = S.searchQ;
    S.searchTimer = setTimeout(async () => {
      const q = applied.trim();
      if (!q || S.searchQ !== applied) return;
      try {
        const res = await api("/search?q=" + encodeURIComponent(q));
        if (S.searchQ === applied) { S.searchRes = res; renderContent(); }
      } catch (err) {
        if (S.searchQ === applied) { S.searchRes = { players: [], staff: [], error: err.message }; renderContent(); }
      }
    }, 200);
  }

  document.addEventListener("input", (e) => {
    if (!S.ROOT) return;
    if (e.target && e.target.id === "as-q") handleSearchInput(e.target.value);
  });

  document.addEventListener("keydown", async (e) => {
    if (!S.ROOT) return;
    const target = e.target;
    const typing = target && /INPUT|TEXTAREA|SELECT/.test(target.tagName || "");
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
      e.preventDefault();
      const q = $("#as-q"); if (q) { q.focus(); q.select(); }
      return;
    }
    if (e.key === "Escape") {
      if (S.detail) { closeDetail(); return; }
      const q = $("#as-q");
      if (q && q.value) { clearSearch(); q.blur(); return; }
      return;
    }
    if (e.key === "Enter" && target && target.id === "as-q") {
      const first = S.searchRes && S.searchRes.players && S.searchRes.players[0];
      if (first) { e.preventDefault(); await openPlayer(first.uid); }
      return;
    }
    if (typing) return;
    if (e.key === "/") {
      e.preventDefault();
      const q = $("#as-q"); if (q) q.focus();
      return;
    }
    if (e.key.toLowerCase() === "r") { await doRefresh(); return; }
  });

  // ------------------------------------------------------------------ boot render
  function bootLoadingHtml() {
    const st = S.status;
    const rf = (st && st.refresh) || {};
    const pct = rf.running ? Math.max(0, Math.min(100, Math.round(rf.pct || 0))) : 0;
    const stage = rf.running ? (rf.stage || "正在解析存档…") : (S.bootStage || "正在连接本地数据…");
    return `<div class="as-boot">
      <div class="logo-big"><img src="${logoSrc()}" alt=""></div>
      <h2>${rf.running ? "正在解析存档…" : "球探"}</h2>
      <p>${esc(stage)}${rf.running ? " · " + pct + "%" : ""}</p>
      <div class="track"><i style="width:${rf.running ? Math.max(5, pct) : 16}%"></i></div>
      <p style="font-size:11px;color:var(--muted2)">${rf.running ? "首次解析约需 20–40 秒，完成后自动进入" : "正在准备球探数据"}</p>
    </div>`;
  }

  function bootErrorHtml(msg) {
    return `<div class="as-boot">
      <div class="logo-big"><img src="${logoSrc()}" alt=""></div>
      <h2>球探服务连接中断</h2>
      <div class="card-error">${esc(msg || "未知错误")}</div>
      <p style="font-size:11px;color:var(--muted2)">请确认 FM超级助手 正在运行，然后重试</p>
      <button class="btn primary" data-act="retry-boot">重试</button>
    </div>`;
  }

  function render() {
    if (!S.ROOT) return;
    const root = $("#asst");
    if (!root) return;
    if (S.error && !S.status) { root.innerHTML = bootErrorHtml(S.error); return; }
    if (!S.status || !S.status.has_data || S.loading) { root.innerHTML = bootLoadingHtml(); S.shellMounted = false; return; }
    if (!S.shellMounted) mountShell();
    updateTop(false);
    renderTabs();
    renderFoot();
    paintProgress();
    renderContent();
    renderOverlay();
  }

  async function initOnce() {
    S.inited = true;
    try { S.config = await api("/config"); } catch (e) { /* ignore */ }
    try { S.desktop = await api("/desktop/state"); } catch (e) { S.desktop = {}; }
    try { S.meta = await api("/meta"); } catch (e) { /* ignore */ }
    try { S.status = await api("/status"); } catch (e) { S.error = "球探服务连接中断：" + (e.message || e); S.loading = false; return; }
    if (!S.status.has_data) {
      S.loading = true;
      S.bootStage = "正在解析存档…";
      return;
    }
    try { await loadAll(); S.error = null; } catch (e) { S.error = e.message || String(e); }
    S.loading = false;
  }

  function stopTimers() {
    if (S.tickTimer) { clearInterval(S.tickTimer); S.tickTimer = null; }
    if (S.pollTimer) { clearInterval(S.pollTimer); S.pollTimer = null; }
  }

  function startTimers() {
    stopTimers();
    S.tickTimer = setInterval(() => { if (S.mounted && S.loading) pollStatus(); }, 1200);
    S.pollTimer = setInterval(() => { if (S.mounted) pollStatus(); }, 3000);
  }

  async function mount(rootEl, params) {
    if (!rootEl) return;
    S.ROOT = rootEl;
    S.mounted = true;
    S.shellMounted = false;
    S.detail = null;
    S.ROOT.innerHTML = `<div id="asst"></div><div id="as-overlay"></div><div id="as-toast" class="as-toast"></div>`;
    params = params || {};
    if (TABS.some(([id]) => id === params.tab)) S.tab = params.tab;
    if (params.rank_metric) S.rankMetric = params.rank_metric;
    if (params.rank_pos) S.rankPos = params.rank_pos;
    if (!S.inited) {
      render();
      await initOnce();
    } else if (S.status && S.status.has_data) {
      render();
      loadAll().then(() => { if (S.mounted) render(); }).catch(() => {});
    } else {
      S.loading = true;
      render();
    }
    if (!S.mounted) return;
    render();
    startTimers();
    if (params.q) {
      const qEl = $("#as-q");
      if (qEl) { qEl.value = params.q; handleSearchInput(params.q); }
    }
    if (params.open_player) openPlayer(Number(params.open_player));
    if (params.tab === "rank" || params.tab === "needs") {
      loadTab(S.tab).then(() => { if (S.mounted) renderContent(); }).catch(() => {});
    }
  }

  function unmount() {
    if (!S.mounted) return;
    S.mounted = false;
    stopTimers();
    clearTimeout(S.searchTimer);
    S.detail = null;
    S.ROOT = null;
    S.shellMounted = false;
  }

  function isMounted() { return !!S.mounted; }

  document.addEventListener("visibilitychange", () => {
    if (!document.hidden && S.mounted) pollStatus();
  });

  window.FMSuperAssistant = { mount, unmount, isMounted };
})();
