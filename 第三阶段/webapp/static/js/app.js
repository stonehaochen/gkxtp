let chart = null;
let currentScholarId = null;
let currentDepth = 1;

const CATEGORY_MAP = {
  Center: { idx: 0, color: '#dc2626', size: 42 },
  Scholar: { idx: 1, color: '#2563eb', size: 28 },
  Organization: { idx: 2, color: '#059669', size: 32 },
  Paper: { idx: 3, color: '#d97706', size: 24 },
  ResearchField: { idx: 4, color: '#7c3aed', size: 24 },
};

const EDGE_COLORS = {
  COAUTHOR_WITH: '#2563eb',
  WORKED_AT: '#059669',
  STUDIED_AT: '#0d9488',
  PUBLISHED: '#d97706',
  RESEARCHES_IN: '#7c3aed',
};

const CYPHER_PRESETS = [
  {
    name: '图谱规模总览',
    query: `MATCH (n) WITH labels(n)[0] AS 实体类型, count(n) AS 数量
RETURN 实体类型, 数量 ORDER BY 数量 DESC;`,
  },
  {
    name: '5类关系分布',
    query: `MATCH ()-[r]->()
RETURN type(r) AS 关系类型, count(r) AS 数量, collect(DISTINCT r.source_table)[0..2] AS MySQL源表
ORDER BY 数量 DESC;`,
  },
  {
    name: '论文合作(含MySQL源ID)',
    query: `MATCH (s1:Scholar)-[r:COAUTHOR_WITH]->(s2:Scholar)
RETURN s1.scholar_id AS 学者1_ID, s1.display_name AS 学者1,
       s2.scholar_id AS 学者2_ID, s2.display_name AS 学者2,
       r.co_paper_count AS 合作论文数, r.relation_weight AS 关联权重,
       r.source_t_id AS MySQL_t_id, r.record_id AS MySQL_id
ORDER BY r.co_paper_count DESC LIMIT 15;`,
  },
  {
    name: '单节点2跳间接合作',
    query: `MATCH p = (s1:Scholar)-[r1:COAUTHOR_WITH]-(mid:Scholar)-[r2:COAUTHOR_WITH]-(s2:Scholar)
WHERE s1 <> s2 AND NOT (s1)-[:COAUTHOR_WITH]-(s2)
RETURN p LIMIT 18;`,
  },
  {
    name: '学历与任职跨机构路径',
    query: `MATCH p = (s:Scholar)-[:STUDIED_AT]->(o1:Organization), (s)-[:WORKED_AT]->(o2:Organization)
WHERE o1 <> o2
RETURN p LIMIT 20;`,
  },
  {
    name: '清华大学多维生态子图',
    query: `MATCH p = (s:Scholar)-[r:WORKED_AT|STUDIED_AT]->(o:Organization {name_zh: '清华大学'})
RETURN p LIMIT 30;`,
  },
];

function initChart() {
  const el = document.getElementById('graph-canvas');
  chart = echarts.init(el);
  window.addEventListener('resize', () => chart && chart.resize());
  chart.on('click', (params) => {
    if (params.dataType === 'node' && params.data) {
      const { label, key } = params.data;
      loadEntityDetail(label, key);
      if (label === 'Scholar' && key && key !== currentScholarId) {
        selectScholar(key);
      }
    }
  });
}

function getSelectedRels() {
  return Array.from(document.querySelectorAll('.filter-bar input[type="checkbox"]:checked'))
    .map((el) => el.value)
    .join(',');
}

function renderGraph(nodes, links) {
  if (!chart) initChart();
  const categories = [
    { name: '核心专家', itemStyle: { color: CATEGORY_MAP.Center.color } },
    { name: '科技专家', itemStyle: { color: CATEGORY_MAP.Scholar.color } },
    { name: '机构/高校', itemStyle: { color: CATEGORY_MAP.Organization.color } },
    { name: '学术论文', itemStyle: { color: CATEGORY_MAP.Paper.color } },
    { name: '研究方向', itemStyle: { color: CATEGORY_MAP.ResearchField.color } },
  ];

  const graphNodes = nodes.map((n) => {
    const catKey = n.is_center ? 'Center' : (CATEGORY_MAP[n.label] ? n.label : 'Scholar');
    const cfg = CATEGORY_MAP[catKey];
    return {
      id: n.id,
      name: n.name,
      label: n.label,
      key: n.key,
      props: n.props || {},
      category: cfg.idx,
      symbolSize: cfg.size,
      itemStyle: {
        color: cfg.color,
        borderColor: '#ffffff',
        borderWidth: n.is_center ? 3 : 1.5,
      },
    };
  });

  const graphLinks = links.map((l) => ({
    source: l.source,
    target: l.target,
    value: l.label,
    relType: l.type,
    props: l.props || {},
    lineStyle: {
      color: EDGE_COLORS[l.type] || '#94a3b8',
      width: l.type === 'COAUTHOR_WITH' ? 2.2 : 1.5,
      curveness: 0.14,
      opacity: 0.82,
    },
  }));

  chart.setOption({
    tooltip: {
      trigger: 'item',
      formatter: (params) => {
        if (params.dataType === 'node') {
          const d = params.data;
          const p = d.props || {};
          if (d.label === 'Scholar') {
            return `<b>${d.name}</b> (${d.label})<br/>ID: ${p.scholar_id || ''}<br/>机构: ${p.current_org_zh || '-'}<br/>H指数: ${p.h_index ?? '-'} | 论文: ${p.paper_nums ?? '-'}`;
          }
          if (d.label === 'Organization') {
            return `<b>${d.name}</b> (${p.org_type || '机构'})<br/>英文: ${p.name_en || '-'}<br/>地区: ${p.country_or_province || '-'} ${p.city || ''}`;
          }
          if (d.label === 'Paper') {
            return `<b>${p.title || d.name}</b><br/>期刊: ${p.publication_en_name || '-'}<br/>DOI: ${p.doi || '-'}`;
          }
          return `<b>${d.name}</b> (${d.label})`;
        }
        if (params.dataType === 'edge') {
          const d = params.data;
          const tid = d.props?.source_t_id ? `<br/>MySQL t_id: ${d.props.source_t_id}` : '';
          return `<b>${d.relType}</b> (${d.value})${tid}`;
        }
        return '';
      },
    },
    series: [
      {
        type: 'graph',
        layout: 'force',
        roam: true,
        draggable: true,
        data: graphNodes,
        links: graphLinks,
        categories,
        edgeSymbol: ['none', 'arrow'],
        edgeSymbolSize: [0, 7],
        label: {
          show: true,
          position: 'right',
          fontSize: 11,
          color: '#1e293b',
          formatter: '{b}',
        },
        labelLayout: { hideOverlap: true },
        edgeLabel: {
          show: graphLinks.length <= 45,
          fontSize: 10,
          color: '#475569',
          formatter: (p) => p.data.value || '',
        },
        emphasis: {
          focus: 'adjacency',
          lineStyle: { width: 3.5 },
        },
        force: {
          repulsion: 420,
          edgeLength: [95, 165],
          gravity: 0.08,
        },
      },
    ],
  }, true);

  document.getElementById('graph-meta').textContent = `当前画布：${graphNodes.length} 个实体节点 / ${graphLinks.length} 条关系边`;
}

function resetGraphZoom() {
  if (currentScholarId) reloadNetwork();
}

function setDepth(d) {
  currentDepth = d;
  document.getElementById('btn-depth-1').className = d === 1 ? 'btn btn-primary' : 'btn btn-outline';
  document.getElementById('btn-depth-2').className = d === 2 ? 'btn btn-primary' : 'btn btn-outline';
  reloadNetwork();
}

async function reloadNetwork() {
  if (!currentScholarId) return;
  const rels = getSelectedRels();
  const res = await fetch(`/api/scholar/${encodeURIComponent(currentScholarId)}/network?depth=${currentDepth}&rels=${encodeURIComponent(rels)}`);
  const data = await res.json();
  if (data.error) return;
  document.getElementById('active-scholar-label').textContent =
    `中心：${data.center.name} (${data.center.props.current_org_zh || data.center.key})`;
  renderGraph(data.nodes, data.links);
}

async function selectScholar(scholarId) {
  currentScholarId = scholarId;
  document.querySelectorAll('#scholar-list .list-item').forEach((el) => {
    el.classList.toggle('active', el.dataset.sid === scholarId);
  });
  await Promise.all([
    reloadNetwork(),
    loadIndirectRelations(scholarId),
    loadEntityDetail('Scholar', scholarId),
  ]);
}

function tagClass(tag) {
  if (tag.includes('合作')) return 't-co';
  if (tag.includes('同事') || tag.includes('职教')) return 't-work';
  if (tag.includes('校友')) return 't-edu';
  if (tag.includes('论文')) return 't-paper';
  return 't-field';
}

async function loadIndirectRelations(scholarId) {
  const wrap = document.getElementById('indirect-list');
  wrap.innerHTML = '<div class="muted">正在计算多路径间接关系与关联强度...</div>';
  const res = await fetch(`/api/scholar/${encodeURIComponent(scholarId)}/indirect`);
  const data = await res.json();
  document.getElementById('indirect-count').textContent = `共发现 ${data.total} 位间接关联专家`;
  if (!data.items || data.items.length === 0) {
    wrap.innerHTML = '<div class="muted">暂无 2 跳间接关联专家</div>';
    return;
  }
  wrap.innerHTML = data.items.map((item) => `
    <div class="list-item" onclick="selectScholar('${item.scholar_id}')">
      <div class="item-top">
        <span class="item-title">${item.display_name} ${item.is_academician ? '🎓院士' : ''}</span>
        <span class="score-pill">强度 ${item.strength_score}</span>
      </div>
      <div class="item-meta">${item.current_org_zh || '未知机构'} · H指数 ${item.h_index ?? 0}</div>
      <div class="rel-tags">
        ${item.tags.map((t) => `<span class="rel-tag ${tagClass(t)}">${t}</span>`).join('')}
      </div>
      ${item.paths.slice(0, 2).map((p) => `<div class="path-line">↳ ${p.desc}</div>`).join('')}
    </div>
  `).join('');
}

async function loadEntityDetail(label, key) {
  const box = document.getElementById('entity-detail');
  const res = await fetch(`/api/entity/${encodeURIComponent(label)}/${encodeURIComponent(key)}`);
  const data = await res.json();
  if (data.error) {
    box.textContent = data.error;
    return;
  }
  const props = data.entity.props || {};
  const priorityKeys = [
    'scholar_id', 'display_name', 'name_zh', 'name_en', 'current_org_zh', 'department_zh',
    'h_index', 'paper_nums', 'citation_nums', 'is_academician', 'orc_id',
    'org_key', 'org_type', 'country_or_province', 'city', 'school_nature', 'est_year', 'enriched_from',
    'paper_id', 'title', 'publication_en_name', 'doi', 'cover_date_start', 'authors',
    'field_name', 'source_table', 'source_t_id', 'bio_zh',
  ];
  const rows = priorityKeys
    .filter((k) => props[k] !== undefined && props[k] !== null && String(props[k]) !== '')
    .map((k) => `<div class="kv-k">${k}</div><div class="kv-v">${escapeHtml(String(props[k]))}</div>`)
    .join('');

  box.innerHTML = `<div style="margin-bottom:6px;font-weight:700;color:#1e3a8a">[${label}] ${escapeHtml(data.entity.name)}</div><div class="kv-grid">${rows}</div>`;
}

function escapeHtml(s) {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

async function searchScholars() {
  const q = document.getElementById('search-input').value.trim();
  const res = await fetch(`/api/scholars?q=${encodeURIComponent(q)}&limit=25`);
  const data = await res.json();
  const list = document.getElementById('scholar-list');
  if (!data.scholars || data.scholars.length === 0) {
    list.innerHTML = '<div class="muted">未检索到匹配专家</div>';
    return;
  }
  list.innerHTML = data.scholars.map((s) => `
    <div class="list-item ${s.scholar_id === currentScholarId ? 'active' : ''}" data-sid="${s.scholar_id}" onclick="selectScholar('${s.scholar_id}')">
      <div class="item-top">
        <span class="item-title">${escapeHtml(s.display_name)} ${s.is_academician ? '🎓' : ''}</span>
        <span class="muted">H=${s.h_index ?? 0} · 合作=${s.co_cnt ?? 0}</span>
      </div>
      <div class="item-meta">${escapeHtml(s.current_org_zh || '—')} · ID: ${s.scholar_id}</div>
    </div>
  `).join('');

  if (!currentScholarId && data.scholars.length > 0) {
    selectScholar(data.scholars[0].scholar_id);
  }
}

async function loadHealthAndStats() {
  const badge = document.getElementById('health-badge');
  try {
    const h = await (await fetch('/api/health')).json();
    if (h.ok) {
      badge.className = 'badge badge-ok';
      badge.textContent = 'Neo4j 已连接';
    } else {
      badge.className = 'badge badge-err';
      badge.textContent = 'Neo4j 连接失败';
    }
  } catch {
    badge.className = 'badge badge-err';
    badge.textContent = '服务不可达';
  }

  const stats = await (await fetch('/api/stats')).json();
  document.getElementById('stat-scholars').textContent = stats.nodes.Scholar ?? 0;
  document.getElementById('stat-orgs').textContent = stats.nodes.Organization ?? 0;
  document.getElementById('stat-papers').textContent = stats.nodes.Paper ?? 0;
  document.getElementById('stat-fields').textContent = stats.nodes.ResearchField ?? 0;
  document.getElementById('stat-rels').textContent = stats.total_relationships ?? 0;

  const r = stats.relationships || {};
  document.getElementById('stat-rels-detail').textContent =
    `合作 ${r.COAUTHOR_WITH || 0} · 任职 ${r.WORKED_AT || 0} · 求学 ${r.STUDIED_AT || 0} · 论文 ${r.PUBLISHED || 0} · 方向 ${r.RESEARCHES_IN || 0}`;

  const orgBox = document.getElementById('top-orgs-list');
  orgBox.innerHTML = (stats.top_orgs || []).map((o) => `
    <span class="org-pill" onclick="queryOrg('${o.name_zh.replace(/'/g, "\\'")}')">
      ${escapeHtml(o.name_zh)} (${o.scholar_cnt})
    </span>
  `).join('');
}

function queryOrg(orgName) {
  const q = `MATCH p = (s:Scholar)-[r:WORKED_AT|STUDIED_AT]->(o:Organization {name_zh: '${orgName}'}) RETURN p LIMIT 30;`;
  document.getElementById('cypher-input').value = q;
  runCypher();
}

function initPresets() {
  const row = document.getElementById('preset-row');
  row.innerHTML = CYPHER_PRESETS.map((p, idx) =>
    `<button class="preset-btn" onclick="applyPreset(${idx})">${p.name}</button>`
  ).join('');
  document.getElementById('cypher-input').value = CYPHER_PRESETS[2].query;
  document.getElementById('cypher-input').addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') runCypher();
  });
  document.getElementById('search-input').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') searchScholars();
  });
}

function applyPreset(idx) {
  document.getElementById('cypher-input').value = CYPHER_PRESETS[idx].query;
  runCypher();
}

async function runCypher() {
  const query = document.getElementById('cypher-input').value.trim();
  const statusEl = document.getElementById('cypher-status');
  const tableWrap = document.getElementById('cypher-table-wrap');
  statusEl.textContent = '执行中...';
  try {
    const res = await fetch('/api/cypher', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ query }),
    });
    const data = await res.json();
    if (!res.ok || data.error) {
      statusEl.textContent = `错误：${data.error || '查询失败'}`;
      tableWrap.innerHTML = '';
      return;
    }
    statusEl.textContent = `返回 ${data.rows.length} 行（若含图谱节点/路径已同步渲染至上方画布）`;
    if (data.graph && data.graph.nodes && data.graph.nodes.length > 0) {
      renderGraph(data.graph.nodes, data.graph.links || []);
    }
    if (data.columns.length === 0) {
      tableWrap.innerHTML = '';
      return;
    }
    const thead = `<tr>${data.columns.map((c) => `<th>${escapeHtml(c)}</th>`).join('')}</tr>`;
    const tbody = data.rows.map((r) => `<tr>${data.columns.map((c) => {
      const v = r[c];
      const text = typeof v === 'object' && v !== null ? JSON.stringify(v) : String(v ?? '');
      return `<td>${escapeHtml(text.slice(0, 120))}</td>`;
    }).join('')}</tr>`).join('');
    tableWrap.innerHTML = `<table><thead>${thead}</thead><tbody>${tbody}</tbody></table>`;
  } catch (err) {
    statusEl.textContent = `请求异常：${err.message}`;
  }
}

async function loadVerification() {
  const res = await fetch('/api/verification');
  const data = await res.json();
  const statEl = document.getElementById('stat-verify');
  const metaEl = document.getElementById('verify-meta');
  const listEl = document.getElementById('verify-list');

  if (!data.available) {
    statEl.textContent = '待核验';
    metaEl.textContent = data.message || '尚未运行核验脚本';
    return;
  }
  const rep = data.report;
  statEl.textContent = `${rep.summary.passed}/${rep.summary.total_checked} PASS`;
  metaEl.textContent = `核验时间：${rep.verified_at} | MySQL 源库：${rep.mysql_host} | 覆盖全部 5 类业务关系`;

  listEl.innerHTML = rep.relation_verifications.map((item) => {
    const checks = Object.entries(item.field_checks)
      .map(([k, ok]) => `<span class="rel-tag ${ok ? 't-work' : ''}">${k}: ${ok ? '✓' : '✗'}</span>`)
      .join(' ');
    return `
      <div class="verify-item">
        <div class="verify-head">
          <strong>${item.rel_type} <span class="muted">← ${item.source_table}</span></strong>
          <span class="${item.passed ? 'verify-pass' : 'verify-fail'}">${item.passed ? '逐字段一致 PASS' : '存在差异'}</span>
        </div>
        <div class="rel-tags">${checks}</div>
        <div class="item-meta">Neo4j 摘录：${escapeHtml(JSON.stringify(item.neo4j))}</div>
        <div class="verify-sql">${escapeHtml(item.mysql_verification_sql)}</div>
      </div>
    `;
  }).join('');
}

window.addEventListener('DOMContentLoaded', async () => {
  initChart();
  initPresets();
  await Promise.all([loadHealthAndStats(), searchScholars(), loadVerification()]);
});
