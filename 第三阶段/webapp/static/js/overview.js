/* 平台总览页：图谱规模（实体 / 关系总量）和两张构成饼图。
   数据来自 /api/graph/overview，打开这一页时实时查询图库。
   饼图用原生 canvas 绘制，无外部依赖。颜色与算法测试页的图谱一致（graph.js 导出的 NODE_COLOR / LINK_COLOR）：
   同一类实体 / 关系在全平台是同一个颜色。 */
(function () {
  'use strict';
  const $ = s => document.querySelector(s);
  const NODE_COLOR = window.NODE_COLOR || {}, LINK_COLOR = window.LINK_COLOR || {};
  const NODE_NAME = window.NODE_TYPE_NAME || {};
  // 关系类型的中文名（图谱页只给实体类型配了中文名）
  const REL_NAME = { COAUTHOR_WITH: '合作发表', PUBLISHED: '发表论文', WORKED_AT: '任职于', STUDIED_AT: '求学于', RESEARCHES_IN: '研究方向' };
  const OTHER = '#8a93a3';   // 数据里出现上面没有的类型时用灰色
  const PAD = 22;            // 饼图四周的留白：放不进扇形的百分比写在外侧
  const TAU = Math.PI * 2, START = -Math.PI / 2;   // 从 12 点方向开始，顺时针
  const Q = String.fromCharCode(39);
  const FAMILY = Q + 'PingFang SC' + Q + ', ' + Q + 'Microsoft YaHei' + Q + ', ' + Q + 'Segoe UI' + Q + ', sans-serif';
  const fmt = n => Number(n || 0).toLocaleString('en-US');
  const css = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const wrap = a => ((a + Math.PI) % TAU + TAU) % TAU - Math.PI;   // 角差，落到 (-π, π]

  /* ---------- 一张饼图：canvas + 图例 + 悬浮提示 ---------- */
  function makePie(host) {
    const cv = document.createElement('canvas');
    cv.setAttribute('role', 'img');
    const list = document.createElement('ul');
    list.className = 'ov-legend';
    const tip = document.createElement('div');
    tip.className = 'ov-tip hidden';
    host.append(cv, list, tip);
    const pie = { host, cv, list, tip, parts: [], total: 0, unit: '', hover: null };

    cv.addEventListener('mousemove', e => {
      const i = pick(pie, e);
      if (i === null) { setHover(pie, null); return; }
      setHover(pie, i);
      // 提示框跟着鼠标；靠右放不下就换到指针左边
      const b = cv.getBoundingClientRect(), h = host.getBoundingClientRect(), x = e.clientX - b.left;
      let left = b.left - h.left + x + 14;
      if (left + tip.offsetWidth > h.width - 4) left = b.left - h.left + x - tip.offsetWidth - 14;
      tip.style.left = left + 'px';
      tip.style.top = Math.max(0, b.top - h.top + e.clientY - b.top - tip.offsetHeight / 2) + 'px';
    });
    cv.addEventListener('mouseleave', () => setHover(pie, null));
    // 页签切换、窗口缩放时 canvas 尺寸变化，重画
    if (window.ResizeObserver) new ResizeObserver(() => draw(pie)).observe(cv);
    return pie;
  }

  function setData(pie, rows, colors, names, unit) {
    const sorted = rows.slice().sort((a, b) => b.count - a.count);   // 从大到小，顺时针排
    const total = sorted.reduce((s, r) => s + r.count, 0);
    pie.parts = sorted.map(r => ({
      label: r.label, name: names[r.label] || r.label, color: colors[r.label] || OTHER,
      count: r.count, pct: total ? r.count / total * 100 : 0,
    }));
    pie.total = total;
    pie.unit = unit;
    renderLegend(pie);
    // 读屏软件用：把每一项的名称、数量、占比念出来
    cvLabel(pie, pie.parts.map(p => p.name + ' ' + fmt(p.count) + '（' + p.pct.toFixed(1) + '%）').join('；'));
    pie.hover = null;
    draw(pie);
  }

  function cvLabel(pie, text) {
    const title = pie.host.parentNode.querySelector('h3');
    pie.cv.setAttribute('aria-label', (title ? title.textContent + '：' : '') + text);
  }

  /* 图例即数据表：每一行 = 色点、名称（中文 + 图谱里的标签）、数量、占比 */
  function renderLegend(pie) {
    pie.list.textContent = '';
    pie.parts.forEach((p, i) => {
      const li = document.createElement('li');
      const dot = document.createElement('i');
      dot.style.background = p.color;
      const nm = document.createElement('span');
      nm.className = 'nm';
      nm.textContent = p.name;
      if (p.label !== p.name) {
        const small = document.createElement('small');
        small.textContent = p.label;
        nm.appendChild(small);
      }
      const ct = document.createElement('span');
      ct.className = 'ct';
      ct.textContent = fmt(p.count);
      const pc = document.createElement('span');
      pc.className = 'pc';
      pc.textContent = p.pct.toFixed(1) + '%';
      li.append(dot, nm, ct, pc);
      li.addEventListener('mouseenter', () => setHover(pie, i));
      li.addEventListener('mouseleave', () => setHover(pie, null));
      pie.list.appendChild(li);
    });
  }

  function setHover(pie, i) {
    if (pie.hover === i) return;
    pie.hover = i;
    draw(pie);
    pie.list.querySelectorAll('li').forEach((li, k) => li.classList.toggle('on', k === i));
    pie.tip.classList.toggle('hidden', i === null);
    if (i === null) return;
    const p = pie.parts[i], b = document.createElement('b'), s = document.createElement('span');
    b.textContent = fmt(p.count) + ' ' + pie.unit;   // 值在前，名称在后
    s.textContent = p.name + ' · ' + p.pct.toFixed(1) + '%';
    pie.tip.textContent = '';
    pie.tip.append(b, s);
  }

  function pick(pie, e) {
    if (!pie.parts.length) return null;
    const b = pie.cv.getBoundingClientRect(), S = pie.cv.clientWidth;
    const x = e.clientX - b.left - S / 2, y = e.clientY - b.top - S / 2;
    if (Math.hypot(x, y) > S / 2 - PAD + 6) return null;
    const d = (Math.atan2(y, x) - START + TAU * 2) % TAU;   // 从 12 点方向起顺时针转过的角度（canvas 的 y 轴向下）
    let acc = 0;
    for (let i = 0; i < pie.parts.length; i++) {
      acc += pie.parts[i].count / (pie.total || 1) * TAU;
      if (d < acc) return i;
    }
    return pie.parts.length - 1;
  }

  // 以 (x, y) 为中心、宽 w 高 h 的文字框是否完整落在这块扇形里，且离每条边都有余量（左右 5 像素、上下 2 像素）；
  // 放不下就不往扇形里写，改写在外侧。文字框是水平的，四个角都要落在扇形的夹角范围内、离两条半径边足够远
  function inside(x, y, w, h, cx, cy, a0, a1, rMax) {
    const span = a1 - a0;   // 小于半圈时才需要看夹角；一块超过半圈时只需看离圆心多远
    for (const sx of [-1, 1]) {
      for (const sy of [-1, 1]) {
        const px = x + sx * (w / 2 + 5), py = y + sy * (h / 2 + 2);
        const dx = px - cx, dy = py - cy, r = Math.hypot(dx, dy);
        if (r > rMax) return false;
        if (span < Math.PI) {
          const fromStart = wrap(Math.atan2(dy, dx) - a0);   // 这个角相对起始边转过的角度
          if (fromStart < 0 || fromStart > span) return false;   // 夹角上已经出了扇形
          if (r * Math.sin(fromStart) < 2 || r * Math.sin(span - fromStart) < 2) return false;   // 离半径边太近
        }
      }
    }
    return true;
  }

  function draw(pie) {
    const cv = pie.cv, dpr = window.devicePixelRatio || 1, S = cv.clientWidth;
    if (!S) return;   // 页签还没显示出来（宽为 0）时先不画，显示出来后 ResizeObserver 会再调
    if (cv.width !== Math.round(S * dpr)) { cv.width = cv.height = Math.round(S * dpr); }
    const ctx = cv.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, S, S);
    const surface = css('--card') || '#ffffff';
    const cx = S / 2, cy = S / 2, R = S / 2 - PAD, parts = pie.parts, total = pie.total;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    if (!total) {
      ctx.beginPath(); ctx.arc(cx, cy, R, 0, TAU);
      ctx.fillStyle = surface; ctx.fill();
      ctx.strokeStyle = css('--border'); ctx.lineWidth = 1; ctx.stroke();
      ctx.fillStyle = css('--text-3'); ctx.font = '13px ' + FAMILY;
      ctx.fillText('暂无数据', cx, cy);
      return;
    }

    let a = START;
    const arcs = parts.map(p => { const s = a; a += p.count / total * TAU; return [s, a]; });
    const liftOf = i => i === pie.hover ? 4 : 0;   // 悬浮的扇形向外挪一点

    // 扇形：相邻扇形之间由 2 像素的底色描边隔开；有悬浮项时其余扇形变淡
    parts.forEach((p, i) => {
      const mid = (arcs[i][0] + arcs[i][1]) / 2, lift = liftOf(i);
      const ox = Math.cos(mid) * lift, oy = Math.sin(mid) * lift;
      ctx.beginPath();
      ctx.moveTo(cx + ox, cy + oy);
      ctx.arc(cx + ox, cy + oy, R, arcs[i][0], arcs[i][1]);
      ctx.closePath();
      ctx.globalAlpha = pie.hover === null || i === pie.hover ? 1 : 0.45;
      ctx.fillStyle = p.color;
      ctx.fill();
      ctx.globalAlpha = 1;
      ctx.strokeStyle = surface; ctx.lineWidth = 2; ctx.lineJoin = 'round';
      ctx.stroke();
    });

    // 百分比：放得进扇形就写在扇形里（白字）；放不下的写在外侧（灰字，带一小段引线）
    ctx.font = '600 12px ' + FAMILY;
    const outside = [];
    parts.forEach((p, i) => {
      const mid = (arcs[i][0] + arcs[i][1]) / 2, lift = liftOf(i);
      const text = p.pct.toFixed(1) + '%', w = ctx.measureText(text).width;
      const x = cx + Math.cos(mid) * (R * 0.62 + lift), y = cy + Math.sin(mid) * (R * 0.62 + lift);
      if (inside(x, y, w, 12, cx, cy, arcs[i][0], arcs[i][1], R - 3)) {
        ctx.fillStyle = '#ffffff';
        ctx.fillText(text, x, y);
      } else {
        outside.push({ i, text, mid, w, x: cx + Math.cos(mid) * (R + 16), y: cy + Math.sin(mid) * (R + 16) });
      }
    });
    // 外侧标签彼此放不下、或会出画布时不画（数值在图例里都有）；一小段引线把它和对应的扇形连起来
    ctx.strokeStyle = css('--text-3'); ctx.lineWidth = 1;
    ctx.fillStyle = css('--text-2');
    const kept = [];
    outside.sort((m, n) => parts[n.i].pct - parts[m.i].pct).forEach(o => {
      const clash = kept.some(k => Math.abs(k.y - o.y) < 16 && Math.abs(k.x - o.x) < (k.w + o.w) / 2 + 6);
      const inCanvas = o.x - o.w / 2 >= 0 && o.x + o.w / 2 <= S && o.y - 8 >= 0 && o.y + 8 <= S;
      if (clash || !inCanvas) return;
      kept.push(o);
      ctx.beginPath();
      ctx.moveTo(cx + Math.cos(o.mid) * (R + 3), cy + Math.sin(o.mid) * (R + 3));
      ctx.lineTo(cx + Math.cos(o.mid) * (R + 11), cy + Math.sin(o.mid) * (R + 11));
      ctx.stroke();
      ctx.fillText(o.text, o.x, o.y);
    });
  }

  /* ---------- 规模数字与连接状态 ---------- */
  function setStatus(good) {
    const dot = $('#ov-dot');
    dot.classList.toggle('ok', good);
    dot.classList.toggle('bad', !good);
    $('#ov-status-text').textContent = good
      ? '图数据库连接正常 · 统计时间 ' + new Date().toLocaleTimeString('zh-CN', { hour12: false })
      : '图数据库连接异常 · 请稍后刷新重试';
    document.querySelectorAll('.dot[data-live]').forEach(d => d.classList.toggle('ok', good));
  }

  function fill(id, value) {
    $(id).textContent = value === null ? '—' : fmt(value);
  }

  const nodePie = makePie($('#ov-pie-node')), relPie = makePie($('#ov-pie-rel'));
  let pending = null;   // 正在进行的请求，避免重复统计

  function load() {
    if (pending) return pending;
    pending = (async () => {
      try {
        const j = await (await fetch('/api/graph/overview')).json();
        if (j.code !== 0 || !j.data) throw new Error(j.message || '接口返回异常');
        const d = j.data;
        fill('#ov-node-total', d.node_total);
        fill('#ov-node-kinds', (d.node_types || []).length);
        fill('#ov-rel-total', d.rel_total);
        fill('#ov-rel-kinds', (d.rel_types || []).length);
        setData(nodePie, d.node_types || [], NODE_COLOR, NODE_NAME, '个实体');
        setData(relPie, d.rel_types || [], LINK_COLOR, REL_NAME, '条关系');
        setStatus(true);
      } catch (e) {
        ['#ov-node-total', '#ov-node-kinds', '#ov-rel-total', '#ov-rel-kinds'].forEach(id => fill(id, null));
        setStatus(false);
      }
    })().finally(() => { pending = null; });
    return pending;
  }

  // 切到“平台总览”页签时重新统计（app.js 每次切换页签都会广播 tabshow 事件）
  document.addEventListener('tabshow', e => { if (e.detail === 'overview') load(); });

  load();
})();
