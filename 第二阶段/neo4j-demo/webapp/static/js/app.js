/* gkxtp 知识图谱前端逻辑(蓝白主题) */
"use strict";

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => document.querySelectorAll(sel);

const API = {
  stats: "/api/stats",
  scholars: (q, limit = 15) => `/api/scholars?q=${encodeURIComponent(q)}&limit=${limit}`,
  network: (id, depth) => `/api/scholar/${encodeURIComponent(id)}/network?depth=${depth}`,
  indirect4: (id) => `/api/scholar/${encodeURIComponent(id)}/indirect4`,
  orgScholars: (key) => `/api/org/${encodeURIComponent(key)}/scholars`,
};

/* ---------- 主题色(与 CSS 保持一致) ---------- */
const THEME = {
  blue700: "#1d4ed8",
  blue600: "#2563eb",
  blue500: "#3b82f6",
  blue100: "#dbeafe",
  ink: "#0f2540",
  ink2: "#46617d",
  ink3: "#8aa0b8",
  line: "#e2eaf4",
  edge: "#b9cdea",
};

/* ---------- 全局状态 ---------- */
const state = {
  scholarId: null,
  depth: 2,
  chart: null,
  searchTimer: null,
};

/* ---------- 工具 ---------- */
const esc = (s) =>
  String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const fmt = (n) => (n == null ? "–" : Number(n).toLocaleString("zh-CN"));

const initials = (name = "") => {
  const t = String(name).trim();
  if (!t) return "?";
  const parts = t.split(/\s+/);
  return parts.length > 1 ? parts[0][0] + parts[parts.length - 1][0] : t.slice(0, 2);
};

const timeSpan = (r) => {
  const start = r.start_time || "–";
  const end = r.is_current === 1 ? "至今" : r.end_time || "–";
  return `${start} ~ ${end}`;
};

async function getJSON(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`${res.status} ${url}`);
  return res.json();
}

/* ---------- 顶部状态 ---------- */
async function initStatus() {
  const chip = $("#conn-status");
  try {
    await getJSON("/api/health");
    chip.className = "status-chip status-ok";
    chip.innerHTML = '<i class="dot"></i>Neo4j 已连接';
  } catch {
    chip.className = "status-chip status-error";
    chip.innerHTML = '<i class="dot"></i>服务不可用';
  }
}

/* ---------- 统计卡片 + 机构榜 ---------- */
async function initStats() {
  const s = await getJSON(API.stats);
  $$("[data-stat]").forEach((el) => {
    const v = s[el.dataset.stat];
    el.textContent = v == null ? "–" : Number(v).toLocaleString("zh-CN");
  });

  const max = Math.max(...s.top_orgs.map((o) => o.members), 1);
  $("#org-list").innerHTML = s.top_orgs
    .map(
      (o, i) => `
      <li>
        <button class="row-btn org-row-btn" data-org="${esc(o.org_key)}" data-name="${esc(o.name)}">
          <span class="rank ${i < 3 ? "rank-top" : ""}">${i + 1}</span>
          <span class="row-main">
            <span class="row-name">${esc(o.name)}</span>
            <span class="bar-track"><span class="bar-fill" style="width:${(o.members / max) * 100}%"></span></span>
          </span>
          <span class="row-metric"><span class="num">${o.members}</span><div class="cap">位专家</div></span>
        </button>
      </li>`
    )
    .join("");
  $$(".org-row-btn").forEach((b) =>
    b.addEventListener("click", () => showOrgDetail(b.dataset.org, b.dataset.name))
  );
}

/* ---------- 专家列表 / 检索 ---------- */
async function loadScholarList(q = "") {
  const rows = await getJSON(API.scholars(q));
  $("#scholar-list").innerHTML = rows.length
    ? rows
        .map(
          (r) => `
        <li>
          <button class="scholar-row-btn row-btn ${r.scholar_id === state.scholarId ? "active" : ""}"
                  data-id="${esc(r.scholar_id)}">
            <span class="avatar">${esc(initials(r.name))}</span>
            <span class="row-main">
              <span class="row-name">${esc(r.name)}</span>
              <span class="row-sub">${esc(r.current_org || "—")}</span>
            </span>
            <span class="row-metric"><span class="num">${fmt(r.h_index)}</span><div class="cap">H 指数</div></span>
          </button>
        </li>`
        )
        .join("")
    : `<li class="muted" style="padding:10px 12px">未找到匹配的专家</li>`;

  $$(".scholar-row-btn").forEach((b) =>
    b.addEventListener("click", () => selectScholar(b.dataset.id))
  );
  return rows;
}

/* ---------- 图谱渲染 ---------- */
function buildChart() {
  if (state.chart) return state.chart;
  const el = $("#graph");
  const chart = echarts.init(el);
  chart.on("click", (params) => {
    if (params.dataType !== "node") return;
    const d = params.data;
    if (d.kind === "scholar") selectScholar(d.id);
    else if (d.kind === "org") showOrgDetail(d.orgKey, d.name);
  });
  state.chart = chart;
  window.addEventListener("resize", () => chart.resize());
  return chart;
}

function renderNetwork(payload) {
  const chart = buildChart();
  const scholar = payload.scholar;
  const coreName = scholar.name || scholar.name_en;

  /* 节点:中心专家 / 机构(白底蓝圈)/ 间接同事(蓝实心) */
  const nodes = [
    {
      id: `s:${scholar.scholar_id}`,
      name: coreName,
      kind: "scholar",
      id_: scholar.scholar_id,
      symbolSize: 52,
      symbol: "circle",
      itemStyle: { color: THEME.blue700, borderColor: "#fff", borderWidth: 3,
                   shadowBlur: 12, shadowColor: "rgba(29,78,216,.45)" },
      label: { show: true, fontWeight: 700, fontSize: 13, color: THEME.blue700,
               position: "bottom", distance: 6 },
      h_index: scholar.h_index,
    },
  ];
  const links = [];

  const orgSize = (n) => Math.min(64, 30 + n * 1.2);
  const orgMemberCnt = new Map();
  scholar.orgs.forEach((o) => orgMemberCnt.set(o.org_key, 1));
  (payload.colleagues || []).forEach((c) =>
    c.org_key != null && orgMemberCnt.set(c.org_key, (orgMemberCnt.get(c.org_key) || 0) + 1)
  );

  scholar.orgs.forEach((o) => {
    nodes.push({
      id: `o:${o.org_key}`,
      name: o.name,
      kind: "org",
      orgKey: o.org_key,
      symbolSize: orgSize(orgMemberCnt.get(o.org_key) || 1),
      symbol: "circle",
      itemStyle: { color: "#ffffff", borderColor: THEME.blue600, borderWidth: 2.5,
                   shadowBlur: 6, shadowColor: "rgba(37,99,235,.18)" },
      label: { show: true, color: THEME.ink2, fontSize: 12, fontWeight: 600,
               position: "top", distance: 6 },
    });
    links.push({
      source: `s:${scholar.scholar_id}`,
      target: `o:${o.org_key}`,
      lineStyle: { color: THEME.blue500, width: 2.4 },
      label: o.position_zh ? { show: false, formatter: o.position_zh } : undefined,
      rel: o,
    });
  });

  const seen = new Set();
  (payload.colleagues || []).forEach((c) => {
    if (c.org_key == null) return;
    const nid = `s:${c.scholar_id}`;
    if (!seen.has(nid)) {
      seen.add(nid);
      nodes.push({
        id: nid,
        name: c.name,
        kind: "scholar",
        id_: c.scholar_id,
        symbolSize: 16 + Math.min(c.h_index || 0, 50) * 0.35,
        symbol: "circle",
        itemStyle: { color: THEME.blue600, borderColor: "#fff", borderWidth: 1.5 },
        label: { show: true, color: THEME.ink2, fontSize: 10.5, position: "bottom", distance: 4 },
        h_index: c.h_index,
      });
    }
    links.push({
      source: nid,
      target: `o:${c.org_key}`,
      lineStyle: { color: THEME.edge, width: 1.4 },
      rel: c,
    });
  });

  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "item",
        confine: true,
        backgroundColor: "#ffffff",
        borderColor: THEME.line,
        padding: [8, 12],
        textStyle: { color: THEME.ink, fontSize: 12 },
        formatter: (p) => {
          if (p.dataType === "edge") {
            const r = p.data.rel || {};
            return [
              `<b style="color:${THEME.blue700}">${esc(r.position_zh || "任职")}</b>`,
              esc(timeSpan(r)),
              r.department_zh ? esc(r.department_zh) : "",
            ].filter(Boolean).join("<br>");
          }
          const d = p.data;
          if (d.kind === "org") return `<b style="color:${THEME.blue700}">${esc(d.name)}</b><br><span style="color:${THEME.ink3}">机构 · 点击查看成员</span>`;
          const h = d.h_index != null ? `<br>H 指数:${fmt(d.h_index)}` : "";
          return `<b style="color:${THEME.blue700}">${esc(d.name)}</b>${h}<br><span style="color:${THEME.ink3}">点击查看 TA 的网络</span>`;
        },
      },
      series: [
        {
          type: "graph",
          layout: "force",
          roam: true,
          draggable: true,
          nodes,
          links,
          force: { repulsion: 380, edgeLength: [70, 150], gravity: 0.06, friction: 0.16 },
          emphasis: { focus: "adjacency", itemStyle: { shadowBlur: 10 } },
          edgeSymbol: ["none", "arrow"],
          edgeSymbolSize: 6,
          label: { fontFamily: "PingFang SC, Microsoft YaHei, sans-serif" },
          lineStyle: { curveness: 0, color: THEME.edge },
        },
      ],
    },
    { notMerge: true }
  );

  $("#graph-hint").style.display = "none";
  const orgN = scholar.orgs.length;
  const colN = (payload.colleagues || []).length;
  $("#graph-summary").textContent =
    state.depth === 2
      ? `${coreName}:任职机构 ${orgN} 个 · 同机构间接同事 ${colN} 位${payload.truncated ? "(已截断)" : ""} · 滚轮缩放 / 拖拽平移 / 点击节点查看详情`
      : `${coreName}:任职机构 ${orgN} 个 · 滚轮缩放 / 拖拽平移 / 点击节点查看详情`;
}

/* ---------- 详情面板 ---------- */
function renderScholarDetail(s) {
  const card = $("#detail-card");
  card.hidden = false;
  $("#detail-name").textContent = s.name || s.name_en;
  $("#detail-tag").textContent = "Scholar · 科技专家";

  const stats = `
    <div class="mini-stats">
      <div class="mini-stat"><div class="v">${fmt(s.h_index)}</div><div class="k">H 指数</div></div>
      <div class="mini-stat"><div class="v">${fmt(s.paper_nums)}</div><div class="k">论文数</div></div>
      <div class="mini-stat"><div class="v">${fmt(s.citation_nums)}</div><div class="k">引用数</div></div>
    </div>`;

  const bio = s.bio_zh ? `<p class="bio">${esc(s.bio_zh.slice(0, 140))}${s.bio_zh.length > 140 ? "…" : ""}</p>` : "";

  const timeline = s.orgs.length
    ? `
      <div class="section-title">任职经历(${s.orgs.length})</div>
      <ul class="timeline">
        ${s.orgs
          .map(
            (o) => `
          <li>
            <div class="tl-org">${esc(o.name)}</div>
            <div class="tl-meta">
              ${esc(o.position_zh || "—")}${o.department_zh ? " · " + esc(o.department_zh) : ""}<br>
              ${esc(timeSpan(o))}${o.is_current === 1 ? ' <span class="tl-now">在职</span>' : ""}
            </div>
          </li>`
          )
          .join("")}
      </ul>`
    : "";

  $("#detail-body").innerHTML = `
    <div class="detail-head">
      <span class="avatar avatar-lg">${esc(initials(s.name || s.name_en))}</span>
      <div>
        <h3 class="detail-name-zh">${esc(s.name || s.name_en)}</h3>
        <div class="detail-org">${esc(s.current_org || s.region || "—")}</div>
      </div>
    </div>
    ${stats}${bio}${timeline}`;
}

function renderIndirect(colleagues, truncated) {
  const card = $("#indirect-card");
  if (!colleagues.length) {
    card.hidden = false;
    $("#indirect-list").innerHTML = '<li class="muted" style="padding:8px 12px">暂无同机构间接同事</li>';
    return;
  }
  card.hidden = false;
  $("#indirect-list").innerHTML =
    (truncated ? '<li class="muted" style="padding:4px 12px 0;font-size:12px">结果较多,已按机构截取</li>' : "") +
    colleagues
      .map(
        (c) => `
      <li data-id="${esc(c.scholar_id)}" title="点击查看 TA 的网络">
        <span class="row-main">
          <span class="row-name">${esc(c.name)}</span>
          <span class="row-sub">${esc(c.position_zh || "—")} · ${esc(timeSpan(c))}</span>
        </span>
        <span class="chip">${esc(c.org_name)}</span>
      </li>`
      )
      .join("");
  $$("#indirect-list li[data-id]").forEach((li) =>
    li.addEventListener("click", () => selectScholar(li.dataset.id))
  );
}

function renderPaths(paths) {
  const card = $("#path-card");
  card.hidden = !paths.length;
  if (!paths.length) return;
  $("#path-list").innerHTML = paths
    .map(
      (p) => `
      <li>
        <div class="path-chain">
          <span class="path-node">${esc(p.core)}</span><span class="path-arrow">→</span>
          <span class="path-org">${esc(p.org1)}</span><span class="path-arrow">→</span>
          <span class="path-node">${esc(p.bridge)}</span><span class="path-arrow">→</span>
          <span class="path-org">${esc(p.org2)}</span><span class="path-arrow">→</span>
          <span class="path-node">${esc(p.target)}</span>
        </div>
      </li>`
    )
    .join("");
}

async function showOrgDetail(orgKey, orgName) {
  const card = $("#detail-card");
  card.hidden = false;
  $("#detail-name").textContent = orgName;
  $("#detail-tag").textContent = "Organization · 机构";
  $("#detail-body").innerHTML = '<p class="bio">加载成员中…</p>';
  $("#indirect-card").hidden = true;
  $("#path-card").hidden = true;
  try {
    const rows = await getJSON(API.orgScholars(orgKey));
    $("#detail-body").innerHTML = `
      <div class="section-title">任职专家(${rows.length})</div>
      <ul class="scholar-list">
        ${rows
          .map(
            (r) => `
          <li>
            <button class="row-btn" data-id="${esc(r.scholar_id)}">
              <span class="avatar">${esc(initials(r.name))}</span>
              <span class="row-main">
                <span class="row-name">${esc(r.name)}</span>
                <span class="row-sub">${esc(r.position_zh || "—")} · ${esc(timeSpan(r))}</span>
              </span>
              <span class="row-metric"><span class="num">${fmt(r.h_index)}</span><div class="cap">H 指数</div></span>
            </button>
          </li>`
          )
          .join("")}
      </ul>`;
    $$("#detail-body .row-btn[data-id]").forEach((b) =>
      b.addEventListener("click", () => selectScholar(b.dataset.id))
    );
  } catch {
    $("#detail-body").innerHTML = '<p class="bio">成员加载失败,请检查后端服务。</p>';
  }
}

/* ---------- 选择专家 ---------- */
async function selectScholar(scholarId) {
  state.scholarId = scholarId;
  $$(".scholar-row-btn").forEach((b) =>
    b.classList.toggle("active", b.dataset.id === scholarId)
  );
  try {
    const [net, paths] = await Promise.all([
      getJSON(API.network(scholarId, state.depth)),
      getJSON(API.indirect4(scholarId)),
    ]);
    renderNetwork(net);
    renderScholarDetail(net.scholar);
    if (state.depth === 2) renderIndirect(net.colleagues, net.truncated);
    else $("#indirect-card").hidden = true;
    renderPaths(paths.paths);
  } catch (e) {
    console.error(e);
    $("#graph-summary").textContent = "加载失败,请确认后端与 Neo4j 服务已启动。";
  }
}

/* ---------- Cypher 查询控制台 ---------- */
const PRESETS = [
  {
    name: "两类实体关系",
    q: `MATCH (s:Scholar)-[r:WORKED_AT]->(o:Organization)
RETURN coalesce(s.name_zh, s.name_en) AS 专家姓名,
       r.position_zh AS 职位,
       o.name_zh AS 机构名称,
       r.start_time AS 开始时间
LIMIT 20`,
  },
  {
    name: "图谱规模",
    q: `MATCH (s:Scholar) WITH count(s) AS 专家数
MATCH (o:Organization) WITH 专家数, count(o) AS 机构数
MATCH ()-[r:WORKED_AT]->()
RETURN 专家数, 机构数, count(r) AS 任职关系数`,
  },
  {
    name: "同机构同事(2 跳)",
    q: `MATCH (s1:Scholar)-[r1:WORKED_AT]->(o:Organization)<-[r2:WORKED_AT]-(s2:Scholar)
WHERE s1 <> s2 AND o.name_zh = '清华大学'
RETURN s1.name_en AS 核心专家, o.name_zh AS 桥接机构, s2.name_en AS 间接关联专家
LIMIT 15`,
  },
  {
    name: "清华大学子图(可视化)",
    q: `MATCH p = (s:Scholar)-[:WORKED_AT]->(o:Organization {name_zh: '清华大学'})
RETURN p LIMIT 30`,
  },
];

function fmtCell(v) {
  if (v == null) return "<span class='muted'>–</span>";
  if (typeof v === "object") {
    if (v.__type === "node")
      return `<b style="color:${THEME.blue700}">●</b> ${esc(v.name ?? v.eid)} <span class="muted">(${esc(v.labels.join(":"))})</span>`;
    if (v.__type === "rel") return `<span class="muted">—[:${esc(v.type)}]→</span>`;
    if (v.__type === "path")
      return esc(v.nodes.map((n) => n.name).join(" → "));
    if (Array.isArray(v)) return esc(v.map(fmtPlain).join(", "));
    return esc(JSON.stringify(v, null, 0).slice(0, 120));
  }
  return esc(String(v));
}
const fmtPlain = (v) =>
  typeof v === "object" && v ? (v.name ?? v.type ?? JSON.stringify(v)) : String(v);

function renderQueryGraph(graph) {
  const chart = buildChart();
  if (!graph.nodes.length) return false;

  const nodes = graph.nodes.map((n) => {
    const isOrg = n.labels.includes("Organization");
    const isScholar = n.labels.includes("Scholar");
    const h = Number(n.props.h_index) || 0;
    return {
      id: n.eid,
      name: n.name ?? n.labels[0],
      kind: isOrg ? "org" : isScholar ? "scholar" : "other",
      orgKey: isOrg ? n.props.org_key : undefined,
      id_: isScholar ? n.props.scholar_id : undefined,
      symbolSize: isOrg ? 44 : isScholar ? 20 + Math.min(h, 60) * 0.4 : 18,
      symbol: "circle",
      itemStyle: isOrg
        ? { color: "#ffffff", borderColor: THEME.blue600, borderWidth: 2.5 }
        : isScholar
        ? { color: THEME.blue600, borderColor: "#fff", borderWidth: 1.5 }
        : { color: "#cbd5e1", borderColor: "#fff", borderWidth: 1.5 },
      label: { show: true, color: isOrg ? THEME.ink2 : THEME.ink2, fontSize: isOrg ? 12 : 10.5,
               position: "bottom", distance: 4 },
      h_index: isScholar ? n.props.h_index : undefined,
    };
  });

  const links = graph.rels
    .filter((r) => graph.nodes.some((n) => n.eid === r.start) && graph.nodes.some((n) => n.eid === r.end))
    .map((r) => ({
      source: r.start,
      target: r.end,
      name: r.type,
      lineStyle: { color: THEME.edge, width: 1.6 },
      label: { show: false, formatter: r.type },
      rel: { position_zh: r.props.position_zh, start_time: r.props.start_time,
             end_time: r.props.end_time, is_current: r.props.is_current },
    }));

  chart.setOption(
    {
      backgroundColor: "transparent",
      tooltip: {
        trigger: "item",
        confine: true,
        backgroundColor: "#ffffff",
        borderColor: THEME.line,
        textStyle: { color: THEME.ink, fontSize: 12 },
        formatter: (p) => {
          if (p.dataType === "edge") {
            const r = p.data.rel || {};
            return [
              `<b style="color:${THEME.blue700}">${esc(p.data.name || "关系")}</b>`,
              r.position_zh ? esc(r.position_zh) : "",
              r.start_time ? esc(timeSpan(r)) : "",
            ].filter(Boolean).join("<br>");
          }
          const d = p.data;
          if (d.kind === "org") return `<b style="color:${THEME.blue700}">${esc(d.name)}</b><br><span style="color:${THEME.ink3}">机构 · 点击查看成员</span>`;
          if (d.kind === "scholar") {
            const h = d.h_index != null ? `<br>H 指数:${fmt(d.h_index)}` : "";
            return `<b style="color:${THEME.blue700}">${esc(d.name)}</b>${h}<br><span style="color:${THEME.ink3}">点击查看 TA 的网络</span>`;
          }
          return esc(d.name);
        },
      },
      series: [
        {
          type: "graph",
          layout: "force",
          roam: true,
          draggable: true,
          nodes,
          links,
          force: { repulsion: 380, edgeLength: [70, 150], gravity: 0.06, friction: 0.16 },
          emphasis: { focus: "adjacency" },
          edgeSymbol: ["none", "arrow"],
          edgeSymbolSize: 6,
          label: { fontFamily: "PingFang SC, Microsoft YaHei, sans-serif" },
          lineStyle: { curveness: 0, color: THEME.edge },
        },
      ],
    },
    { notMerge: true }
  );
  $("#graph-hint").style.display = "none";
  $("#graph-summary").textContent = `Cypher 查询结果子图:${nodes.length} 节点 / ${links.length} 关系 · 滚轮缩放 / 拖拽平移 / 点击节点查看详情`;
  return true;
}

async function runCypher() {
  const q = $("#cypher-input").value.trim();
  const errBox = $("#cypher-error");
  const resultBox = $("#cypher-result");
  errBox.hidden = true;
  resultBox.hidden = true;
  if (!q) {
    errBox.textContent = "请输入 Cypher 查询语句";
    errBox.hidden = false;
    return;
  }
  const btn = $("#cypher-run");
  btn.disabled = true;
  btn.textContent = "查询中…";
  try {
    const res = await fetch("/api/cypher", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ q }),
    });
    const data = await res.json();
    if (data.error) {
      errBox.textContent = data.error;
      errBox.hidden = false;
      return;
    }
    /* 表格 */
    const tbl = $("#cypher-table");
    if (data.columns.length) {
      tbl.innerHTML =
        `<thead><tr>${data.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr></thead>` +
        `<tbody>${data.rows
          .map((r) => `<tr>${data.columns.map((c) => `<td>${fmtCell(r[c])}</td>`).join("")}</tr>`)
          .join("")}</tbody>`;
    } else {
      tbl.innerHTML = `<tbody><tr><td class="muted">查询执行成功,无返回行(或为写入/管理语句)</td></tr></tbody>`;
    }
    resultBox.hidden = false;

    /* 若返回值中含节点/路径,同步渲染为上方关系网络图 */
    const drawn = renderQueryGraph(data.graph);
    const graphNote = drawn
      ? ` · <span class="cypher-graph-note">已将 ${data.graph.nodes.length} 个节点渲染到上方关系网络图</span>`
      : "";
    $("#cypher-summary").innerHTML =
      `返回 ${data.rows.length} 行${data.truncated ? "(仅展示前 200 行)" : ""} · ${data.columns.length} 列${graphNote}`;
  } catch (e) {
    errBox.textContent = "请求失败:" + e.message;
    errBox.hidden = false;
  } finally {
    btn.disabled = false;
    btn.textContent = "运行查询";
  }
}

function initCypherConsole() {
  $("#cypher-presets").innerHTML = PRESETS.map(
    (p, i) => `<button class="preset" data-i="${i}">${esc(p.name)}</button>`
  ).join("");
  $$(".preset").forEach((b) =>
    b.addEventListener("click", () => {
      $("#cypher-input").value = PRESETS[Number(b.dataset.i)].q;
      runCypher();
    })
  );
  $("#cypher-run").addEventListener("click", runCypher);
  $("#cypher-input").addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
      e.preventDefault();
      runCypher();
    }
  });
  /* 默认填充:两类实体关系查询 */
  $("#cypher-input").value = PRESETS[0].q;
}

/* ---------- 初始化 ---------- */
async function init() {
  initStatus();
  initCypherConsole();
  await initStats();
  const rows = await loadScholarList("");
  if (rows.length) await selectScholar(rows[0].scholar_id);

  $("#search-input").addEventListener("input", (e) => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => loadScholarList(e.target.value.trim()), 300);
  });

  $("#depth-seg").addEventListener("click", (e) => {
    const btn = e.target.closest(".seg-btn");
    if (!btn || !state.scholarId) return;
    state.depth = Number(btn.dataset.depth);
    $$(".seg-btn").forEach((b) => {
      const on = b === btn;
      b.classList.toggle("active", on);
      b.setAttribute("aria-selected", on);
    });
    selectScholar(state.scholarId);
  });
}

init().catch((e) => console.error("init failed:", e));
