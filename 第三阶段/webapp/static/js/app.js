/* 前端交互逻辑：页签切换、右上角用户菜单；算法测试页：表单 → 调用后端 → 渲染结果详情六页签 + 图画布 */
(function () {
  "use strict";
  const $ = s => document.querySelector(s);
  const esc = s => String(s ?? "—").replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  let lastResponse = null;   // 最近一次成功分析的响应
  let lastRequest = null;    // 与之对应的请求体（结果详情 → API 页签展示）
  const fg = new RadialGraph($("#graph-canvas"));

  /* ---------- 页签：平台总览 / 算法测试 / 开发者接口 ---------- */
  const PAGES = ["overview", "test", "api"];
  document.querySelectorAll(".tab").forEach(t => t.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(x => x.classList.remove("active"));
    t.classList.add("active");
    PAGES.forEach(id => $("#tab-" + id).classList.toggle("hidden", t.dataset.tab !== id));
    document.dispatchEvent(new CustomEvent("tabshow", { detail: t.dataset.tab }));   // overview.js 收到后重新统计
  }));
  document.querySelectorAll(".subtab").forEach(t => t.addEventListener("click", () => {
    document.querySelectorAll(".subtab").forEach(x => x.classList.remove("active"));
    t.classList.add("active");
    renderResult(lastResponse, t.dataset.sub);
  }));

  /* ---------- toast ---------- */
  let toastTimer;
  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), 4000);
  }

  /* ---------- 初始化：开发者接口页的代码示例 ---------- */
  function init() {
    $("#curl-example").textContent =
`curl -X POST "/api/v1/kg-construction/expert-indirect-relations/demo/structured-result" \\
  -H "Content-Type: application/json" \\
  -d '{
    "core_node_id": "4384i7ov",
    "min_strength": 60,
    "path_depth": 2,
    "relation_types": ["间接合作者", "同机构同事", "同校校友", "职教交叉关联"]
  }'`;

    /* 在线核验入口（结果详情 → 溯源页签内渲染） */
  }

  /* ---------- 执行测试 ---------- */
  $("#btn-run").addEventListener("click", run);
  $("#f-min").addEventListener("keydown", e => { if (e.key === "Enter") run(); });

  /* ---------- 画布状态文字 ----------
     还没有图时，这行字只显示在画布中央（#canvas-empty）；出图后画布中央的提示隐藏，只在标题右边（#viz-status）显示 */
  const IDLE_STATUS = "暂无图数据，请填写参数并点击「执行测试」";
  let idleStatus = IDLE_STATUS;   // 上一次稳定下来的状态文字：查询失败时恢复成它，不会一直停在“图谱推理中”
  function showStatus(text) {
    $("#viz-status").textContent = text;
    $("#canvas-empty").textContent = text;
  }
  function settleStatus(text) { idleStatus = text; showStatus(text); }

  async function run() {
    const core = $("#f-core").value.trim();
    if (!core) { toast("请输入核心专家或人才节点 ID"); return; }
    if (core.length > 64 || /[\s!@#￥%&]/.test(core)) {
      toast("core_node_id 最多 64 个字符，且不能包含空格或 !@#￥%& 等异常字符"); return;
    }
    const typeSel = $("#f-types").value;
    if (!typeSel) { toast("请选择间接关系类型"); return; }
    const depthRaw = $("#f-depth").value.trim();
    const depth = depthRaw === "" ? 2 : parseInt(depthRaw, 10);  // 留空按默认的 2 跳
    if (depth !== 2 && depth !== 3) { toast("path_depth 仅支持 2 或 3，默认 2"); return; }
    const minRaw = $("#f-min").value.trim();
    let minStrength = 0;
    if (minRaw !== "") {
      minStrength = parseFloat(minRaw);
      if (isNaN(minStrength) || minStrength < 0 || minStrength > 100) {
        toast("min_strength 只能输入 0-100 范围内的数字（关联强度满分为 100）"); return;
      }
    }
    const body = {
      core_node_id: core,
      relation_types: [typeSel],
      path_depth: depth,
      min_strength: minStrength,
    };
    const btn = $("#btn-run");
    btn.disabled = true; btn.textContent = "分析中…";
    showStatus(depth === 3 ? "图谱推理中（深度 3 查询约需数秒，请稍候）…" : "图谱推理中…");
    try {
      const r = await fetch("/api/v1/kg-construction/expert-indirect-relations/demo/structured-result", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const j = await r.json();
      if (j.code !== 0) { toast(j.message || "分析失败"); showStatus(idleStatus); return; }
      lastResponse = j.data;
      lastRequest = body;
      $("#last-run").textContent = new Date().toLocaleTimeString("zh-CN");
      $("#canvas-empty").classList.add("hidden");   // 出图后不再显示画布中央的提示，状态文字改显示在标题右边
      $("#viz-status").classList.remove("hidden");
      settleStatus(`已渲染 ${j.data.structuredResult.graph.nodes.length} 节点 / ${j.data.structuredResult.graph.links.length} 边`);
      fg.setData(j.data.structuredResult.graph);
      renderResult(lastResponse, $(".subtab.active").dataset.sub);
    } catch (e) {
      toast("请求失败：" + e.message);
      showStatus(idleStatus);
    } finally {
      btn.disabled = false; btn.textContent = "执行测试";
    }
  }

  /* ---------- 下拉框未选择时，提示文字显示为与其他输入框默认提示相同的灰色 ---------- */
  const typeSelect = $("#f-types");
  function syncTypeColor() { typeSelect.classList.toggle("is-placeholder", typeSelect.value === ""); }
  typeSelect.addEventListener("change", syncTypeColor);
  window.addEventListener("pageshow", syncTypeColor);  // 浏览器恢复表单内容时不会触发 change
  syncTypeColor();

  $("#btn-reset").addEventListener("click", () => {
    $("#f-core").value = ""; $("#f-min").value = ""; $("#f-depth").value = "";
    $("#f-types").value = "";
    syncTypeColor();
  });

  /* ---------- 缩放 ---------- */
  $("#zoom-range").addEventListener("input", e => fg.setZoom(parseFloat(e.target.value)));
  document.querySelectorAll("[data-zoom]").forEach(b => b.addEventListener("click", () => {
    if (b.dataset.zoom === "in") fg.setZoom(fg.scale * 1.2);
    else if (b.dataset.zoom === "out") fg.setZoom(fg.scale * 0.83);
    else { fg.setZoom(1); fg.tx = 0; fg.ty = 0; }
  }));

  /* ---------- 节点悬浮卡片 ---------- */
  fg.onHover = n => {
    const card = $("#node-card");
    if (!n) { card.classList.add("hidden"); return; }
    card.innerHTML = `<b>${esc(n.name || n.id)}</b>
      ${n.org ? `<div class="row">机构：${esc(n.org)}</div>` : ""}
      ${n.h_index !== undefined && n.h_index !== null ? `<div class="row">H 指数：${esc(n.h_index)}</div>` : ""}
      ${n.score !== undefined ? `<div class="row">关联强度：${esc(n.score)} 分</div>` : ""}
      <div class="row">${n.is_core ? "核心节点" : n.is_mid ? "中间桥接节点" : "间接关联专家"}</div>`;
    card.classList.remove("hidden");
  };

  /* ---------- 结果详情渲染 ---------- */
  // 关联强度分三档（红 ≥ 80、黄 ≥ 60、绿 < 60），浅底色配同色文字，底色和文字色写在 style.css 的 .score-pill 里
  function pill(s) { return `<span class="score-pill s-${s >= 80 ? "red" : s >= 60 ? "amber" : "green"}">${s}</span>`; }

  function renderResult(data, sub) {
    const el = $("#result-body");
    if (!data) { el.innerHTML = '<div class="empty">暂无图数据，请填写参数并点击「执行测试」后查看结果</div>'; return; }
    const sr = data.structuredResult;
    if (sub === "summary") el.innerHTML = tplSummary(sr);
    else if (sub === "entities") el.innerHTML = tplEntities(sr);
    else if (sub === "relations") el.innerHTML = tplRelations(sr);
    else if (sub === "provenance") {
      el.innerHTML = tplProvenance(data);
      const bv = $("#btn-verify");
      if (bv) bv.addEventListener("click", loadVerification);
    }
    else if (sub === "rules") el.innerHTML = tplRules(data.rules);
    else if (sub === "api") el.innerHTML = tplApi(data);
    bindExpand(el);
  }

  function tplSummary(sr) {
    const c = sr.coreNode, s = sr.summary;
    const rep = sr.items.slice(0, 3).map(x =>
      `${esc(x.name)}（${pill(x.strength_score)}，${x.path_count} 条路径）`).join("、");
    const dist = Object.entries(s.type_distribution).map(([k, v]) => `<span class="tag">${esc(k)} × ${v}</span>`).join(" ");
    // 说明文字：3 跳不按所选关系类型筛选；单类型查询时固定权重会让分数全部相同
    const reqTypes = (lastRequest && lastRequest.relation_types) || [];
    const singleFixedType = sr.pathDepth === 2 && reqTypes.length === 1 && reqTypes[0] !== "indirect_coauthor";
    const allEqual = sr.items.length > 1 && sr.items.every(x => x.strength_score === sr.items[0].strength_score);
    const depthNote = sr.pathDepth === 3
      ? ' <span class="hint">（按 4 条白名单链路推理，不按上方所选的关系类型筛选）</span>' : "";
    const scoreNote = singleFixedType && allEqual
      ? ' <span class="hint">（单类型查询：这一类路径的权重是固定值，所以分数相同，同分时按 H 指数排序）</span>' : "";
    return `<table class="kv-table">
      <tr><th>核心节点</th><td><b>${esc(c.name)}</b>（${esc(c.scholar_id)}）｜ ${esc(c.org)} ｜ H 指数 ${esc(c.h_index)}</td></tr>
      <tr><th>路径分析深度</th><td>${sr.pathDepth} 跳${depthNote}</td></tr>
      <tr><th>直接关联节点</th><td>${s.direct_related_count}</td></tr>
      <tr><th>间接关联节点</th><td><b>${s.indirect_related_count}</b>（当前阈值 ${s.min_strength}，返回 Top ${s.returned_top_k}）</td></tr>
      <tr><th>代表传递路径</th><td>${rep || "—"}</td></tr>
      <tr><th>关系类型分布</th><td>${dist || "—"}</td></tr>
      <tr><th>关联强度</th><td>饱和映射 0~100 分：${sr.items.length ? `最高 ${sr.items[0].strength_score} 分 / 最低 ${sr.items[sr.items.length - 1].strength_score} 分` : "—"}${scoreNote}</td></tr>
    </table>
    <div class="path-line" style="margin-top:10px">业务结论：围绕核心专家 <b>${esc(c.name)}</b> 共挖掘出 <b>${s.indirect_related_count}</b> 位存在 2~3 跳隐性关联的专家；关联最强的前几位可作为<b>潜在合作引荐</b>与<b>评审回避核查</b>的优先对象。</div>`;
  }

  function tplEntities(sr) {
    const rows = sr.items.map((x, i) => `<tr>
      <td>${i + 1}</td><td><b>${esc(x.name)}</b>${x.is_academician ? ' <span class="tag">院士</span>' : ""}</td>
      <td>${esc(x.org)}</td><td>${esc(x.h_index)}</td>
      <td>${pill(x.strength_score)}</td><td>${x.path_count}</td>
      <td>${x.indirect_types.map(t => `<span class="tag">${esc(t)}</span>`).join("")}</td></tr>`).join("");
    return `<table class="tbl"><thead><tr><th>#</th><th>专家</th><th>机构</th><th>H指数</th><th>关联强度</th><th>路径数</th><th>关系类型</th></tr></thead><tbody>${rows || '<tr><td colspan="7" class="empty">无结果</td></tr>'}</tbody></table>`;
  }

  function tplRelations(sr) {
    if (!sr.items.length) return '<div class="empty">无结果</div>';
    return sr.items.map((x, i) => `<div class="item-block">
      <div class="item-head" data-expand="rel-${i}">
        <b>${i + 1}. ${esc(x.name)}</b> ${pill(x.strength_score)}
        <span class="meta">${esc(x.org)} ｜ ${x.path_count} 条路径 ｜ 点击展开/收起</span>
      </div>
      <div id="rel-${i}" class="hidden">
        ${x.paths.map(p => `<div class="path-line"><b>[${esc(p.indirect_type)} · 权重 ${p.weight}]</b> ${esc(p.path_desc)}</div>`).join("")}
      </div>
    </div>`).join("");
  }

  function tplProvenance(data) {
    const pv = data.provenance, sr = data.structuredResult;
    let rows = "";
    sr.items.forEach(x => x.paths.forEach(p => (p.edges || []).forEach(e => {
      rows += `<tr><td>${esc(x.name)}</td><td>${esc(p.indirect_type)}</td><td>${esc(e.rel)}</td>
        <td class="trace-code">${esc(e.source_table)}</td><td class="trace-code">${esc(e.source_t_id)}</td></tr>`;
    })));
    return `<div class="path-line" style="margin-bottom:10px">
      Neo4j：<b>${esc(pv.neo4j_uri)}</b> ｜ ${esc(pv.graph_scale)}<br>
      MySQL 源库：${esc(pv.mysql_source)}<br>
      ${esc(pv.trace_note)}（溯源字段：${pv.trace_fields.map(esc).join(" / ")}）</div>
    <div class="verify-box" id="verify-box">
      <button class="btn" id="btn-verify">▶ 在线核验对错：回放第一阶段 MySQL 10/10 逐字段核验</button>
      <span class="hint">抽 5 类关系各 2 条样本，凭 source_t_id 回查 MySQL 逐字段比对，证明图谱与源库一致</span>
      <div id="verify-result" style="margin-top:8px"></div>
    </div>
    <table class="tbl" style="margin-top:10px"><thead><tr><th>目标专家</th><th>路径类型</th><th>关系</th><th>source_table</th><th>source_t_id</th></tr></thead>
    <tbody>${rows || '<tr><td colspan="5" class="empty">无结果</td></tr>'}</tbody></table>`;
  }

  async function loadVerification() {
    const box = $("#verify-result");
    box.innerHTML = '<span class="hint">核验中…</span>';
    try {
      const j = await (await fetch("/api/verification")).json();
      if (j.code !== 0) { box.innerHTML = `<span style="color:var(--red)">${esc(j.message)}</span>`; return; }
      const v = j.data;
      const samples = (v.mysql_verification || []).map(s => `<tr>
        <td>${esc(s.rel_type)}</td><td class="trace-code">${esc(s.source_table)}</td>
        <td class="trace-code">${esc(s.source_t_id)}</td>
        <td style="color:${s.matched ? "var(--green)" : "var(--red)"};font-weight:700">${s.matched ? "✓ 一致" : "✗ 不一致"}</td></tr>`).join("");
      box.innerHTML = `<div class="path-line">
        核验时间：${esc(v.verified_at || "—")} ｜ 结果：<b style="color:var(--green)">${esc((v.verification_summary || {}).passed ?? (v.mysql_verification || []).filter(s=>s.matched).length)}/${(v.mysql_verification || []).length} 通过</b></div>
        <table class="tbl"><thead><tr><th>关系类型</th><th>源表</th><th>source_t_id</th><th>逐字段比对</th></tr></thead><tbody>${samples}</tbody></table>`;
    } catch (e) {
      box.innerHTML = `<span style="color:var(--red)">核验请求失败：${esc(e.message)}</span>`;
    }
  }

  function tplRules(rules) {
    return rules.map(r => `<div class="rule-block">
      <b>${esc(r.rule)}</b><div class="f">${esc(r.formula)}</div><div class="d">${esc(r.desc)}</div>
    </div>`).join("");
  }

  function tplApi(data) {
    return `<h3>请求</h3><pre class="code-block">${esc(JSON.stringify(lastRequest, null, 2))}</pre>
      <h3>响应（截断至榜单前 3 条）</h3><pre class="code-block">${esc(JSON.stringify(data.structuredResult.items.slice(0, 3), null, 2))}</pre>`;
  }

  function bindExpand(el) {
    el.querySelectorAll("[data-expand]").forEach(h => h.addEventListener("click", () => {
      const t = document.getElementById(h.dataset.expand);
      if (t) t.classList.toggle("hidden");
    }));
  }

  /* ---------- 右上角用户菜单：点用户名展开，点页面别处或按 Esc 收起；退出登录后回到登录页 ---------- */
  const userMenu = $("#user-menu"), userPop = $("#user-pop"), userBtn = $("#user-btn");
  function closeUserPop() {
    userPop.classList.add("hidden");
    userBtn.setAttribute("aria-expanded", "false");
  }
  userBtn.addEventListener("click", e => {
    e.stopPropagation();
    const hiddenNow = userPop.classList.toggle("hidden");
    userBtn.setAttribute("aria-expanded", String(!hiddenNow));
  });
  document.addEventListener("click", e => { if (!userMenu.contains(e.target)) closeUserPop(); });
  document.addEventListener("keydown", e => { if (e.key === "Escape") closeUserPop(); });
  $("#btn-logout").addEventListener("click", async () => {
    try { await fetch("/logout", { method: "POST" }); } catch (err) { /* 网络异常时也照样回登录页 */ }
    location.href = "/login";
  });

  init();
})();
