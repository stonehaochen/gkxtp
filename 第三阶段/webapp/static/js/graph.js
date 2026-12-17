/* 静态放射状关系图（原生 canvas 实现，无外部依赖，内网可用）
 *
 * 布局规则（位置一次算定，不做力学模拟，节点不会漂动）：
 *   · 核心专家固定在画布中心（略偏上，给底部的缩放条留出空间）；
 *   · 其余节点按“到核心专家的跳数”分层，由内到外一圈圈排开——中间桥接节点在内圈，
 *     关联专家在最外圈；
 *   · 左右对称：一个节点下面的各个分支，一样大的两个一左一右互为镜像，落单的放在中间
 *     （最大的一个居中，其余的哪边小放哪边，见 _kidOrder）。核心专家的各个一级分支以正上方为中心
 *     围成一圈，每个分支自己的下级再以它为中心展开——两边大小相近，一样大的分支正好对称；
 *   · 间距均匀：角度够分时，最外层的节点平分角度；不够分时优先分给名称宽的；
 *   · 图形先按正圆排，名称放不下时再换成扁一些的椭圆（用上画布左右两侧富余的空间）；
 *   · 角度优先分给最外圈的关联专家，保证它们及其名称放得下；内圈节点的名称尽量显示，
 *     几个候选位置都放不下的不显示（鼠标悬浮可查看）；
 *   · 名称不压节点、不互相重叠、不出画布、不压底部的缩放条；核心专家的名字写在节点内，
 *     较宽时分成两行；
 *   · 画布上只有节点、连线和名称，不绘制圈线（各层所在的椭圆轨道线）。
 *
 * 交互：滚轮/滑块缩放，按住画布拖动平移视图（只移动观察位置，不改变节点之间的相对位置），
 *       悬浮高亮该节点的路径。
 */
(function () {
  "use strict";

  // 实体 / 关系的颜色。平台总览页的构成饼图用同一套颜色（文件末尾导出），所以同一类实体在全平台是同一个颜色；
  // 研究方向用偏浅的紫 #a678e0：和学者的蓝相邻时（例如按大小排的饼图）仍然分得开
  const COLOR = {
    Scholar: "#2563eb", Organization: "#0f7b52", Paper: "#b45309",
    ResearchField: "#a678e0",
  };
  const TYPE_NAME = { Scholar: "学者", Organization: "机构", Paper: "论文", ResearchField: "研究方向" };
  const REL_COLOR = {
    COAUTHOR_WITH: "#2563eb", PUBLISHED: "#b45309", WORKED_AT: "#0f7b52",
    STUDIED_AT: "#0aa06e", RESEARCHES_IN: "#a678e0", RELATED: "#8a93a3",
  };
  const SURFACE = "#fbfcfe";   // 画布底色（与 style.css 的 .canvas-wrap 一致）
  const TEXT = "#5b6472";
  const FAMILY = "'PingFang SC', 'Microsoft YaHei', 'Segoe UI', sans-serif";
  const font = px => px + "px " + FAMILY;
  const FONT = font(11);
  const TAU = Math.PI * 2, TOP = -Math.PI / 2;
  // 每层节点的子节点扇区的最大张角（度）：限制扇形展开范围，使连线不会从核心专家身上穿过
  const CAP = [0, 260, 250, 250, 250, 250, 250, 250].map(d => d * Math.PI / 180);

  // 一组子节点顺时针排开时的起点（相对该节点的正方向，单位与 widths 相同）。kidOrder 里依次是
  // 左边的分支（从下往上）、居中的分支、右边的分支，所以起点 = 居中分支的一半宽度 + 左边各分支的宽度之和，再取负。
  // even = 只有左右两个分支、没有居中的：两个分支的分界线落在正方向上，所以起点是总宽度的一半
  const sectorStart = (widths, leftCount, even) => {
    if (even) return -widths.reduce((s, w) => s + w, 0) / 2;
    let s = 0;
    for (let i = 0; i <= leftCount; i++) s += i === leftCount ? widths[i] / 2 : widths[i];
    return -s;
  };

  class RadialGraph {
    constructor(canvas) {
      this.canvas = canvas;
      this.ctx = canvas.getContext("2d");
      this.nodes = []; this.links = []; this.adj = [];
      this.children = []; this.depth = []; this.parent = []; this.via = [];
      this.ring = []; this.K = 0;
      this.scale = 1; this.tx = 0; this.ty = 0;
      this.W = 0; this.H = 0; this.cx = 0; this.cy = 0;
      this.hover = null; this.onHover = null;
      // 窗口尺寸变化时重新排布（布局依赖画布大小）
      if (window.ResizeObserver) new ResizeObserver(() => this.refresh()).observe(canvas);
      this._bind();
    }

    setData(graph) {
      const src = (graph && graph.nodes) || [], links = (graph && graph.links) || [];
      const idx = new Map();
      this.nodes = src.map((n, i) => {
        idx.set(n.id, i);
        const full = String(n.name || n.id || "").trim() || String(n.id || "");   // 名称前后的空格不算（数据里有的名字带空格）
        const maxLen = n.is_mid ? 12 : 14;
        const text = full.length > maxLen ? full.slice(0, maxLen) + "…" : full;
        return Object.assign({}, n, { text });
      });
      this.links = [];
      links.forEach(l => {
        const s = idx.get(l.source), t = idx.get(l.target);
        if (s !== undefined && t !== undefined && s !== t)
          this.links.push({ s, t, rel: l.rel || "RELATED", extra: false });
      });
      this.adj = this.nodes.map(() => []);
      this.links.forEach((l, i) => {
        this.adj[l.s].push({ to: l.t, link: i });
        this.adj[l.t].push({ to: l.s, link: i });
      });
      this.hover = null; this.scale = 1; this.tx = 0; this.ty = 0;
      this.ctx.font = FONT;
      this.nodes.forEach(n => { n.tw = Math.ceil(this.ctx.measureText(n.text).width); });
      this._legend();
      this.refresh();
    }

    /* 重新排布并绘制（_layout 结束时名称已放好） */
    refresh() {
      if (this.nodes.length && this._layout()) this._draw();
    }

    /* ---------- 布局 ---------- */
    _layout() {
      const ns = this.nodes, N = ns.length, cv = this.canvas;
      this.W = cv.clientWidth; this.H = cv.clientHeight;
      if (!N || !this.W || !this.H) return false;
      let root = ns.findIndex(n => n.is_core);
      if (root < 0) root = 0;
      this.root = root;

      // ---- 以核心专家为起点做广度优先遍历：得到每个节点的跳数、父节点和层次树 ----
      const depth = new Array(N).fill(-1), parent = new Array(N).fill(-1);
      const via = new Array(N).fill(-1), order = [root];
      const children = ns.map(() => []);
      depth[root] = 0;
      for (let qi = 0; qi < order.length; qi++) {
        const v = order[qi];
        for (const a of this.adj[v]) if (depth[a.to] < 0) {
          depth[a.to] = depth[v] + 1; parent[a.to] = v; via[a.to] = a.link;
          children[v].push(a.to); order.push(a.to);
        }
      }
      let K = 0;
      for (let i = 0; i < N; i++) K = Math.max(K, depth[i]);
      for (let i = 0; i < N; i++) if (depth[i] < 0) {   // 与核心专家不连通的节点：放到最外圈
        depth[i] = Math.max(1, K); parent[i] = root; children[root].push(i); order.push(i);
      }
      this.depth = depth; this.parent = parent; this.via = via;
      this.children = children; this.order = order; this.K = K;
      const tree = new Set();
      for (let i = 0; i < N; i++) if (via[i] >= 0) tree.add(via[i]);
      this.links.forEach((l, i) => { l.extra = !tree.has(i); });   // 不在层次树上的连线 = 备选路径
      // 每个节点下最外层节点的个数（“叶子”数）：衡量分支的大小，决定各分支排在哪一侧、分到多大角度
      const leaf = new Array(N).fill(1);
      for (let i = order.length - 1; i >= 0; i--) {
        const v = order[i];
        if (children[v].length) { let s = 0; for (const c of children[v]) s += leaf[c]; leaf[v] = s; }
      }
      this.leaf = leaf;
      this.kidOrder = this._kidOrder();

      // ---- 核心专家的名字写在节点内（名字较宽时节点会放大）----
      const core = ns[root];
      core.r = 30;
      this._coreName();

      // ---- 图形形状：从最“圆”的开始试，由圆到扁逐个排一遍，取名称显示效果最好的（一样好时取最圆的）----
      const shapes = this._shapes();
      let best = null, bestQ = Infinity;
      for (const sh of shapes) {
        this._geometry(sh);
        const q = this._arrange();
        // 一个被挤到压住别处的名称，按三个没显示出来的名称算
        const score = q.hidden + 3 * q.forced;
        if (score < bestQ) { bestQ = score; best = sh; }
        if (!score) break;
      }
      this._geometry(best);
      this._arrange();
      return true;
    }

    /* 图形外圈的候选形状，由圆到扁：画布留给图形的范围内先按正圆排，再用上左右两侧富余的空间 */
    _shapes() {
      const ax = Math.max(110, this.W / 2 - 112), ay = Math.max(80, this.H / 2 - 78);
      const R = Math.min(ax, ay);
      const steps = Math.abs(ax - ay) < 8 ? [0] : [0, 0.15, 0.3, 0.45, 0.6, 0.8, 1];
      return steps.map(s => ({ rx: R + (ax - R) * s, ry: R + (ay - R) * s }));
    }

    /* 按给定形状确定各圈的位置和节点大小。底部中间有缩放条，图形整体略向上移 */
    _geometry(sh) {
      const K = this.K, ns = this.nodes, Rx = sh.rx, Ry = sh.ry;
      this.cx = this.W / 2; this.cy = this.H / 2 - 10;
      // 第一圈与核心专家之间留出空隙，其余各圈由内到外均匀排开
      const rx1 = Math.max(ns[this.root].r + 22, Math.min(96, Rx * 0.42)), ry1 = Math.max(ns[this.root].r + 22, Math.min(80, Ry * 0.44));
      this.ring = [];
      for (let k = 1; k <= K; k++) {
        const t = K === 1 ? 1 : (k - 1) / (K - 1);
        this.ring[k] = { rx: rx1 + (Rx - rx1) * t, ry: ry1 + (Ry - ry1) * t };
      }

      // 节点半径：层数多时缩小，保证圈与圈之间留出空隙；
      // 画布较窄时圈与圈挨得更近，再按圈间距等比缩小，相邻两圈的节点才不会叠在一起
      const compact = K >= 3;
      const ringGap = K > 1 ? (Rx - rx1) / (K - 1) : Infinity;
      const fit = Math.min(1, (ringGap - 6) / (compact ? 25 : 29));
      const rMid = Math.max(7, Math.round((compact ? 10 : 12) * fit)), rTarget = Math.max(10, Math.round((compact ? 15 : 17) * fit));
      ns.forEach(n => { if (!n.is_core) n.r = n.is_mid ? rMid : rTarget; });
    }

    /* 分配角度并放名称。返回名称的显示情况，供挑选图形形状用：
       forced = 实在放不下、只能照常显示的最外圈名称数；hidden = 没有显示名称的节点数 */
    _arrange() {
      const ns = this.nodes, N = ns.length;
      // 角度分配：反复几轮，让每个关联专家分到的角度够放下自己和名称
      let weight = new Array(N).fill(1);
      for (let it = 0; it < 6; it++) {
        this._sectors(weight);
        const next = this._angleNeeds();
        const settled = next.every((x, i) => Math.abs(x - weight[i]) < 0.015 * Math.max(x, weight[i], 0.01));
        weight = next;
        if (settled) break;
      }

      // 排布并放名称。最外圈关联专家的名称必须显示：谁放不下，就给它加大角度后重排
      const boost = new Array(N).fill(1);
      for (let round = 0; ; round++) {
        this._sectors(weight.map((w, i) => w * boost[i]));
        this._separate();
        this._position();
        this._placeLabels();
        const hidden = ns.filter((n, i) => this.depth[i] > 0 && !n.tag).length;
        const missing = ns.map((n, i) => i).filter(i => this.depth[i] > 0 && this.depth[i] === this.K && !ns[i].tag);
        if (!missing.length) return { forced: 0, hidden };
        if (round >= 4) { this._showOuter(missing); return { forced: missing.length, hidden }; }   // 实在放不下：照常显示
        for (const i of missing) boost[i] *= 1.6;
      }
    }

    /* 各节点的子节点排列顺序（从该节点的正方向看，顺时针）。只在收到数据后排一次：结果只取决于图本身，
       与画布大小、图形形状无关。目标有两个：左右对称、连线短。
       · 一样大的两个分支一右一左，互为镜像；落单的分支放在中间——最大的一个居中（核心专家的各个一级分支
         以正上方为中心），其余的从中间往外排，哪边小放哪边。这样两边的分支大小相近，一样大的正好对称。
         核心专家的一级分支围成一圈，落单的分支多出一个时放正下方；其余节点的子分支只排在朝外的一侧
         （绕到朝向核心专家的一边，连线会穿过核心专家），恰好两个时一左一右分居正方向两侧；
       · 分支之间如果有备选路径（细连线），相连的分支要尽量挨着，连线才不会横跨半张图。
       一种排法的代价 = 备选路径跨越的角度 + 从外往里左右对应的两个分支大小之差 × 90°（大小按分支下最外层节点的个数算）。
       分支不多（8 个以内）时全部排法都试，取代价最小的（代价相同时取先出现的，结果固定）；
       分支很多时（一个桥接节点下挂着许多关联专家）从按大小配对的排法出发，再两两交换位置、代价下降就保留。
       结果 kidOrder[v] 里依次是：左边的分支（从下往上）、居中的分支（第 kidLeft[v] 个）、右边的分支、正下方的一个 */
    _kidOrder() {
      const { children, nodes, leaf, order, depth, root } = this, N = nodes.length;
      const kidOrder = nodes.map(() => []), kidLeft = new Array(N).fill(0), kidEven = new Array(N).fill(false);
      const MISMATCH = Math.PI / 2;     // 左右对应的两个分支每差一个最外层节点，相当于连线多跨 90°
      // 自最深的节点起往上处理：排一个节点的子节点时，各子分支内部的排列已经定了
      for (let oi = order.length - 1; oi >= 0; oi--) {
        const p = order[oi], all = children[p];
        if (all.length < 2) { kidOrder[p] = all.slice(); continue; }
        const kids = all.slice().sort((a, b) => leaf[b] - leaf[a]), n = kids.length, ring = p === root;
        if (n === 2 && !ring) {          // 恰好两个子分支：一左一右分居正方向两侧，不分居中的
          kidOrder[p] = [kids[1], kids[0]]; kidLeft[p] = 1; kidEven[p] = true; continue;
        }
        const total = leaf[p];
        // 一个子分支的扇区最大占整个一圈的比例（核心专家的各一级分支不限，限的是它们下面的节点），
        // 以及该节点扇区大小的估计（换算连线的角度用）
        const capFrac = CAP[Math.min(depth[p] + (ring ? 1 : 0), CAP.length - 1)] / TAU;
        const sector = ring ? TAU : CAP[Math.min(depth[p], CAP.length - 1)];
        // 先按大小配对：一样大的两个一右一左（right、left 里都是从中间往外）；落单的放中间，最大的一个居中
        const rPairs = [], lPairs = [], singles = [];
        for (let i = 0; i < n; i++) {
          if (i + 1 < n && leaf[kids[i]] === leaf[kids[i + 1]]) { rPairs.push(kids[i]); lPairs.push(kids[i + 1]); i++; }
          else singles.push(kids[i]);
        }
        if (!singles.length) singles.push(lPairs.pop());       // 全都配成了对：最大的一个拿出来居中
        const centre = singles[0];
        const bottom = ring && singles.length % 2 === 0 ? singles.pop() : null;
        const right = [], left = [];
        let rs = 0, ls = 0;
        for (let i = 1; i < singles.length; i++) {             // 落单的其余分支：从中间往外，哪边小放哪边
          const u = singles[i];
          if (rs <= ls) { right.push(u); rs += leaf[u]; } else { left.push(u); ls += leaf[u]; }
        }
        right.push(...rPairs); left.push(...lPairs);           // 配成对的排在两侧的外面
        const nR = right.length, nL = left.length, m = nR + nL;
        kidLeft[p] = nL;

        // 各节点属于哪个子分支、在分支扇区内的大致位置（0 = 逆时针一端，1 = 顺时针一端）
        const owner = new Int32Array(N).fill(-1), at = new Float64Array(N);
        const walk = (v, c, pos, span) => {          // pos = v 的扇区中心、span = v 的扇区大小，都以其所属分支的扇区为单位
          const ks = kidOrder[v], w = ks.map(k => leaf[k] / leaf[v]);
          let a = pos + span * sectorStart(w, kidLeft[v], kidEven[v]);
          ks.forEach((k, i) => {
            const mid = a + span * w[i] / 2;
            owner[k] = c; at[k] = mid; walk(k, c, mid, span * w[i]); a += span * w[i];
          });
        };
        kids.forEach(k => { owner[k] = k; at[k] = 0.5; walk(k, k, 0.5, 1); });
        // 连接不同子分支的备选路径
        const cross = [];
        for (const l of this.links)
          if (l.extra && l.s !== p && l.t !== p && owner[l.s] >= 0 && owner[l.t] >= 0 && owner[l.s] !== owner[l.t]) cross.push(l);

        // 一种排法记作 perm = [右边的分支, 左边的分支]（都不含居中和正下方的）。代价里各分支扇区的大小和中心位置按叶子数估算
        const seqOf = perm => [...perm.slice(nR).reverse(), centre, ...perm.slice(0, nR), ...(bottom ? [bottom] : [])];
        const w = new Float64Array(n), mid = new Float64Array(n), slot = new Int32Array(N);
        const cost = perm => {
          const seq = seqOf(perm);
          for (let i = 0; i < n; i++) { slot[seq[i]] = i; w[i] = leaf[seq[i]] / total; }
          let a = sectorStart(w, nL);
          for (let i = 0; i < n; i++) { mid[i] = a + w[i] / 2; a += w[i]; }
          const ang = x => { const s = slot[owner[x]]; return mid[s] + Math.min(w[s], capFrac) * (at[x] - 0.5); };
          let c = 0;
          for (const l of cross) { const d = Math.abs(ang(l.s) - ang(l.t)) % 1; c += Math.min(d, 1 - d) * sector; }
          for (let i = 0; i < Math.min(nR, nL); i++) c += MISMATCH * Math.abs(leaf[perm[nR - 1 - i]] - leaf[perm[m - 1 - i]]);
          return c;
        };
        const pool = [...right, ...left];
        let best = pool.slice(), bestCost = cost(best);
        if (m <= 7) {
          const used = new Array(m).fill(false), cur = [];
          (function rec() {
            if (cur.length === m) {
              const c = cost(cur);
              if (c < bestCost - 1e-9) { bestCost = c; best = cur.slice(); }
              return;
            }
            for (let i = 0; i < m; i++) {
              // 没有备选路径时，一样大的分支互换是同一种排法，不重复试
              if (used[i] || (!cross.length && i > 0 && !used[i - 1] && leaf[pool[i]] === leaf[pool[i - 1]])) continue;
              used[i] = true; cur.push(pool[i]); rec(); cur.pop(); used[i] = false;
            }
          })();
        } else {
          for (let pass = 0; pass < 4; pass++) {
            let improved = false;
            for (let i = 0; i < m; i++) for (let j = i + 1; j < m; j++) {
              [best[i], best[j]] = [best[j], best[i]];
              const c = cost(best);
              if (c < bestCost - 1e-9) { bestCost = c; improved = true; } else [best[i], best[j]] = [best[j], best[i]];
            }
            if (!improved) break;
          }
        }
        kidOrder[p] = seqOf(best);
      }
      this.kidLeft = kidLeft; this.kidEven = kidEven;
      return kidOrder;
    }

    /* 按角度算出各节点在所属圈上的位置（核心专家在画布正中心） */
    _position() {
      this.nodes.forEach((n, i) => {
        if (this.depth[i] === 0) { n.x = this.cx; n.y = this.cy; return; }
        const r = this.ring[this.depth[i]];
        n.x = this.cx + r.rx * Math.cos(n.angle);
        n.y = this.cy + r.ry * Math.sin(n.angle);
      });
    }

    /* 核心专家的名字写在节点内。名字较宽（多为英文姓名）时按空格分成上下两行；
       仍放不下就把节点适当放大，保证名字完整显示、不被裁掉 */
    _coreName() {
      const n = this.nodes[this.root], ctx = this.ctx;
      const width = s => ctx.measureText(s).width;
      const room = () => 2 * n.r - 16;                    // 节点内放名字的可用宽度
      ctx.font = FONT;
      let lines = [n.text], w = n.tw;
      const parts = n.text.split(" ").filter(Boolean);
      if (w > room() && parts.length > 1) {
        let best = null, head = "";
        for (let k = 1; k < parts.length; k++) {          // 在最接近中间的空格处断行
          head += (head ? " " : "") + parts[k - 1];
          const tail = parts.slice(k).join(" "), a = width(head), b = width(tail);
          if (!best || Math.abs(a - b) < best.diff) best = { lines: [head, tail], w: Math.max(a, b), diff: Math.abs(a - b) };
        }
        lines = best.lines; w = best.w;
      }
      n.lines = lines;
      if (w <= room()) return;
      n.r = Math.min(44, w / 2 + 12);                     // 还是放不下：适当放大节点
      if (w <= room()) return;
      n.fontPx = Math.max(9, Math.round(110 * room() / w) / 10);   // 很长的名字：缩小字号
      ctx.font = font(n.fontPx);
      n.lines = lines.map(s => {                          // 缩小后仍放不下：截短
        let out = "";
        for (const ch of s) { if (width(out + ch + "…") > room()) break; out += ch; }
        return out || s.charAt(0);
      });
      ctx.font = FONT;
    }

    /* 最外圈节点名称的标准位置：朝外放——正上方/正下方居中，左右两侧靠边对齐 */
    _outerTag(n) {
      const c = Math.cos(n.angle), s = Math.sin(n.angle);
      return Math.abs(c) < 0.35 ? { x: n.x, y: s < 0 ? n.y - n.r - 13 : n.y + n.r + 13, align: "center" }
        : c > 0 ? { x: n.x + n.r + 6, y: n.y, align: "left" } : { x: n.x - n.r - 6, y: n.y, align: "right" };
    }

    _showOuter(list) {
      for (const i of list) this.nodes[i].tag = this._outerTag(this.nodes[i]);
    }

    /* 某一圈上某个角度处，每弧度对应的弧长（椭圆） */
    _arc(k, th) {
      const r = this.ring[k];
      return Math.hypot(r.rx * Math.sin(th), r.ry * Math.cos(th));
    }

    /* 按“子树权重”划分扇区：各节点的子节点按 _kidOrder 排出的顺序顺时针排开，扇区按权重分摊，
       居中的分支落在该节点的正方向上（核心专家的在正上方），其余的左右对称排在两边；有最大张角限制 */
    _sectors(weight) {
      const { nodes, children, order, depth } = this, N = nodes.length;
      const sw = new Array(N).fill(0);
      for (let i = order.length - 1; i >= 0; i--) {      // 自底向上汇总子树权重
        const v = order[i], kids = children[v];
        let s = 0;
        for (const c of kids) s += sw[c];
        sw[v] = kids.length ? Math.max(s, weight[v]) : weight[v];
      }
      const angle = new Array(N).fill(TOP);
      const place = (v, a0, w) => {
        angle[v] = a0 + w / 2;
        const kids = this.kidOrder[v];
        if (!kids.length) return;
        // 有最大张角限制；起点让居中的分支落在 v 的正方向上（见 sectorStart）
        const eff = Math.min(w, CAP[Math.min(depth[v], CAP.length - 1)]);
        let total = 0;
        for (const c of kids) total += sw[c];
        const ws = kids.map(c => eff * sw[c] / total);
        let a = angle[v] + sectorStart(ws, this.kidLeft[v], this.kidEven[v]);
        kids.forEach((c, i) => { place(c, a, ws[i]); a += ws[i]; });
      };
      const top = this.kidOrder[this.root];
      let total = 0;
      for (const c of top) total += sw[c];
      const ws = top.map(c => TAU * sw[c] / total);
      let a = TOP + sectorStart(ws, this.kidLeft[this.root]);   // 居中的分支落在正上方
      top.forEach((c, i) => { place(c, a, ws[i]); a += ws[i]; });
      this.nodes.forEach((n, i) => { n.angle = angle[i]; });
    }

    /* 每个节点沿所在圈“需要”的角度（弧度）。最外圈的关联专家在正上方/正下方要放横向名称，
       按名称宽度算；其余节点只按节点大小算——角度优先留给关联专家，内圈名称另行见缝插针。
       空间宽裕时叶子节点平分角度（间距才均匀）：算一条“平分线”，需要比它小的叶子节点都提到这条线上，
       需要比它大的保留自己的需要 */
    _angleNeeds() {
      const { depth, children } = this;
      const need = this.nodes.map((n, i) => {
        if (depth[i] === 0) return 0;
        const outer = depth[i] === this.K && !children[i].length;         // 只有最外圈的关联专家按方位放名称
        const horizontal = outer && Math.abs(Math.cos(n.angle)) < 0.35;
        return (horizontal ? n.tw + 12 : 2 * n.r + 12) / this._arc(depth[i], n.angle);
      });
      const leaves = [];
      this.nodes.forEach((n, i) => { if (depth[i] > 0 && !children[i].length) leaves.push(need[i]); });
      leaves.sort((a, b) => a - b);
      // 叶子节点能分到的总角度：各一级分支按叶子数分摊一整圈，但一个分支下的节点最多展开 CAP[1]，
      // 再往里每一层最多展开 CAP[2]（见 _sectors）
      const units = children[this.root], totalLeaf = this.leaf[this.root];
      const cap = this.K >= 3 ? CAP[2] : CAP[1];
      let room = 0;
      for (const u of units) room += Math.min(TAU * this.leaf[u] / totalLeaf, cap);
      // 平分线 level：需要比它小的叶子节点都提到这条线上，各叶子节点的 max(需要, level) 之和正好是 room。
      // 从“全部叶子都在线上”试起：线太低（第 k 大的需要超过了它）就把它拿下来、保留自己的需要，重算
      let level = 0, below = room;
      if (leaves.reduce((s, x) => s + x, 0) <= room) for (let k = leaves.length; k > 0; k--) {
        level = below / k;
        if (leaves[k - 1] <= level) break;
        below -= leaves[k - 1];
      }
      // 空间宽裕时叶子节点大致平分角度（间距才均匀）；空间紧张时 level 很低，仍按平均值托底
      const floor = Math.max(level, leaves.length ? leaves.reduce((s, x) => s + x, 0) / leaves.length : 0);
      return need.map(x => Math.max(x, floor));
    }

    /* 逐圈检查：相邻节点的间距不小于两个节点的半径之和（再加一点空隙）。
       在相邻节点间最大的空隙处把圈“剪开”，当成一段弧，从原始角度出发做最小的推移 */
    _separate() {
      const ns = this.nodes;
      for (let k = 2; k <= this.K; k++) {
        const list = ns.map((n, i) => i).filter(i => this.depth[i] === k);
        if (list.length < 2) continue;
        // 上一步算出的角度有的没有归一（例如 -203°），先归一再排序，圈上的先后顺序才正确
        const norm = a => ((a + Math.PI) % TAU + TAU) % TAU - Math.PI;       // 归一到 (-180°, 180°]
        const ang = new Map(list.map(i => [i, norm(ns[i].angle)]));
        list.sort((a, b) => ang.get(a) - ang.get(b));
        let cut = 0, gap = -Infinity;
        for (let i = 0; i < list.length; i++) {
          const g = (i === list.length - 1 ? ang.get(list[0]) + TAU : ang.get(list[i + 1])) - ang.get(list[i]);
          if (g > gap) { gap = g; cut = (i + 1) % list.length; }
        }
        const seq = cut === 0 ? list : list.slice(cut).concat(list.slice(0, cut));
        const a = seq.map(i => ang.get(i));
        for (let i = 1; i < a.length; i++) while (a[i] < a[i - 1]) a[i] += TAU;
        // 相邻两节点的间距要求：弧长按两端中较小的一端算（偏保守）；
        // 顺推、逆推用同一个值，两个方向的推移才不会来回拉扯
        const sep = i => (ns[seq[i]].r + ns[seq[i + 1]].r + 6) / Math.min(this._arc(k, a[i]), this._arc(k, a[i + 1]));
        for (let pass = 0; pass < 200; pass++) {
          let moved = false;
          for (let i = 0; i < a.length - 1; i++) {                 // 顺时针推
            const need = sep(i);
            if (a[i + 1] < a[i] + need - 1e-6) { a[i + 1] = a[i] + need; moved = true; }
          }
          for (let i = a.length - 2; i >= 0; i--) {                // 逆时针推
            const need = sep(i);
            if (a[i] > a[i + 1] - need + 1e-6) { a[i] = a[i + 1] - need; moved = true; }
          }
          if (!moved) break;
        }
        seq.forEach((i, p) => { ns[i].angle = norm(a[p]); });
      }
    }

    /* ---------- 标签：最外圈的先放，内圈的见缝插针；出画布、压到缩放条/节点/已有标签的位置不用 ---------- */
    /* 节点名称的候选位置（按优先顺序） */
    _cands(i) {
      const n = this.nodes[i], c = Math.cos(n.angle), s = Math.sin(n.angle), out = s < 0 ? -1 : 1;
      const radial = toOut => ({ x: n.x, y: n.y + (toOut ? n.r + 13 : -(n.r + 13)) * out, align: "center" });
      if (this.depth[i] === this.K) {
        // 最外圈：按方位朝外放（正上方/正下方居中，两侧左右对齐）。
        // 上方/下方的名称被占时再往外挪一点；两侧的名称被占时改放到正上方/正下方（沿圈方向横着放容易压到旁边的节点）
        const base = this._outerTag(n);
        return Math.abs(c) < 0.35
          ? [base, Object.assign({}, base, { y: base.y + 16 * out }), Object.assign({}, base, { y: base.y + 28 * out })]
          : [base, radial(true), Object.assign({}, base, { x: base.x + (c >= 0 ? 16 : -16) })];
      }
      // 内圈：先放在背离上级连线的一侧，依次尝试 一侧 → 径向朝外 → 另一侧 → 径向朝内；
      // 都被占时，上方/下方的位置再横移一点（先朝画布中心，再背离中心；先挪 10 像素，再挪 18 像素）
      const par = this.parent[i] >= 0 ? this.nodes[this.parent[i]] : null;
      let right = -s >= 0;                                    // 默认：顺时针一侧
      if (par && Math.abs(par.x - n.x) > 8) right = par.x < n.x;
      const side = toRight => toRight ? { x: n.x + n.r + 5, y: n.y, align: "left" } : { x: n.x - n.r - 5, y: n.y, align: "right" };
      const slide = (p, d) => Object.assign({}, p, { x: p.x + d * (n.x >= this.cx ? -1 : 1) });
      return [side(right), radial(true), side(!right), radial(false),
        slide(radial(true), 10), slide(radial(false), 10), slide(radial(true), -10), slide(radial(false), -10),
        slide(radial(true), 18), slide(radial(false), 18), slide(radial(true), -18), slide(radial(false), -18)];
    }

    _placeLabels() {
      const ns = this.nodes, boxes = [];
      // 与缩放条之间留 2 像素；与已有名称之间：同一行并排的两个横排名称留 8 像素（不会连成一句），其余留 2 像素
      const hit = (b, o, m) => b.x - m < o.x + o.w && b.x + b.w + m > o.x && b.y - m < o.y + o.h && b.y + b.h + m > o.y;
      const bar = { x: this.cx - 118, y: this.H - 48, w: 236, h: 48 };   // 底部缩放条占的位置
      const blocked = b =>
        b.x < 2 || b.y < 2 || b.x + b.w > this.W - 2 || b.y + b.h > this.H - 2 || hit(b, bar, 2) ||
        boxes.some(o => hit(b, o, b.row && o.row && Math.abs(b.y - o.y) < 12 ? 8 : 2)) ||
        ns.some(n => {
          const px = Math.max(b.x, Math.min(n.x, b.x + b.w)), py = Math.max(b.y, Math.min(n.y, b.y + b.h));
          return (px - n.x) ** 2 + (py - n.y) ** 2 < (n.r + 3) ** 2;
        });
      const box = (p, tw) => p.align === "center" ? { x: p.x - tw / 2, y: p.y - 6, w: tw, h: 12 }
        : p.align === "left" ? { x: p.x, y: p.y - 6, w: tw, h: 12 }
        : { x: p.x - tw, y: p.y - 6, w: tw, h: 12 };
      // row：横排的名称（正上方/正下方居中的最外圈名称）——这类名称左右紧挨时会连成一句，需要更大间隔
      // 每个节点的候选位置只算一次（放名称的过程中节点位置不变）
      const cand = ns.map((n, i) => this._cands(i).map(p => ({ p, b: box(p, n.tw) })));
      const put = (i, row) => {
        for (const c of cand[i]) {
          const b = Object.assign({}, c.b, { row: row && c.p.align === "center" });
          if (!blocked(b)) { ns[i].tag = c.p; boxes.push(b); return true; }
        }
        return false;
      };

      ns.forEach(n => { n.tag = null; });
      // 最外圈的关联专家最要紧，先放
      ns.forEach((n, i) => { if (this.depth[i] === this.K) put(i, true); });
      // 内圈：每放一个之前，先挑“剩余可选位置最少”的节点——最挑位置的先挑，其余的再见缝插针。
      // 新放的名称离某个节点的全部候选位置都较远时，它的可选位置数不会变，不必重算
      const left = [];
      ns.forEach((n, i) => {
        if (this.depth[i] > 0 && this.depth[i] < this.K) {
          const xs = cand[i].map(c => c.b.x), ys = cand[i].map(c => c.b.y);
          left.push({
            i, x0: Math.min(...xs), y0: Math.min(...ys),
            x1: Math.max(...cand[i].map(c => c.b.x + c.b.w)), y1: Math.max(...cand[i].map(c => c.b.y + c.b.h)),
            n: cand[i].filter(c => !blocked(c.b)).length,
          });
        }
      });
      while (left.length) {
        let pick = 0;
        for (let k = 1; k < left.length; k++) if (left[k].n < left[pick].n) pick = k;
        const e = left[pick], placed = boxes.length;
        put(e.i, false);
        left.splice(pick, 1);
        if (boxes.length === placed) continue;             // 没放下的名称不占位置
        const b = boxes[boxes.length - 1];
        for (const o of left) {
          if (o.x0 - 8 < b.x + b.w && o.x1 + 8 > b.x && o.y0 - 8 < b.y + b.h && o.y1 + 8 > b.y)
            o.n = cand[o.i].filter(c => !blocked(c.b)).length;
        }
      }
    }

    /* ---------- 绘制 ---------- */
    _draw() {
      const cv = this.canvas, ctx = this.ctx, dpr = window.devicePixelRatio || 1;
      const W = this.W, H = this.H;
      if (!W || !H || !this.nodes.length || !this.ring.length) return;
      if (cv.width !== Math.round(W * dpr) || cv.height !== Math.round(H * dpr)) {
        cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
      }
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, W, H);
      ctx.save();
      ctx.translate(this.cx + this.tx, this.cy + this.ty);
      ctx.scale(this.scale, this.scale);
      ctx.translate(-this.cx, -this.cy);

      const emph = this._emphasis();
      ctx.lineCap = "round";

      // 连线：备选路径更细更淡；悬浮时只突出相关路径
      const drawLink = (l, i) => {
        const a = this.nodes[l.s], b = this.nodes[l.t];
        const on = emph && emph.links.has(i);
        ctx.globalAlpha = emph ? (on ? 1 : 0.08) : l.extra ? 0.22 : 0.55;
        ctx.strokeStyle = REL_COLOR[l.rel] || "#8a93a3";
        ctx.lineWidth = on ? 2.5 : l.extra ? 1.25 : 1.75;
        const dx = b.x - a.x, dy = b.y - a.y, d = Math.hypot(dx, dy) || 1, ux = dx / d, uy = dy / d;
        ctx.beginPath();
        ctx.moveTo(a.x + ux * (a.r + 2), a.y + uy * (a.r + 2));
        ctx.lineTo(b.x - ux * (b.r + 2), b.y - uy * (b.r + 2));
        ctx.stroke();
      };
      this.links.forEach((l, i) => { if (!emph || !emph.links.has(i)) drawLink(l, i); });
      if (emph) this.links.forEach((l, i) => { if (emph.links.has(i)) drawLink(l, i); });
      ctx.globalAlpha = 1;

      // 节点：底色描边让节点与连线之间留一圈空隙；关联专家外侧的一圈颜色表示强度分档
      this.nodes.forEach((n, i) => {
        ctx.globalAlpha = emph && !emph.nodes.has(i) ? 0.22 : 1;
        if (n.is_core) { ctx.shadowColor = "rgba(37,99,235,.4)"; ctx.shadowBlur = 16; }
        ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, TAU);
        ctx.fillStyle = n.is_core ? "#1d4ed8" : (COLOR[n.label] || "#888");
        ctx.fill();
        ctx.shadowBlur = 0;
        ctx.lineWidth = 2; ctx.strokeStyle = SURFACE; ctx.stroke();
        if (!n.is_core && !n.is_mid && n.score !== undefined) {
          ctx.beginPath(); ctx.arc(n.x, n.y, n.r + 2, 0, TAU);
          ctx.lineWidth = 2;
          ctx.strokeStyle = n.score >= 80 ? "#c23b3b" : n.score >= 60 ? "#b45309" : "#0f7b52";
          ctx.stroke();
        }
      });

      // 标签：浅色描边，压在连线上也能看清
      ctx.font = FONT; ctx.textBaseline = "middle"; ctx.lineJoin = "round";
      this.nodes.forEach((n, i) => {
        const faded = emph && !emph.nodes.has(i);
        if (this.depth[i] === 0) {
          ctx.globalAlpha = 1; ctx.textAlign = "center"; ctx.fillStyle = "#fff";
          const px = n.fontPx || 11, lines = n.lines || [n.text];
          ctx.font = font(px);
          lines.forEach((s, k) => ctx.fillText(s, n.x, n.y + (k - (lines.length - 1) / 2) * (px + 2) + 0.5));
          ctx.font = FONT;
          return;
        }
        if (!n.tag) return;
        ctx.globalAlpha = faded ? 0.25 : 1;
        ctx.textAlign = n.tag.align;
        ctx.lineWidth = 3; ctx.strokeStyle = "rgba(251,252,254,.94)";
        ctx.strokeText(n.text, n.tag.x, n.tag.y);
        ctx.fillStyle = TEXT; ctx.fillText(n.text, n.tag.x, n.tag.y);
      });
      ctx.globalAlpha = 1;
      ctx.restore();
    }

    /* 悬浮高亮范围：该节点、它到核心专家的路径、它下面的整个分支，以及与这些节点相连的备选路径 */
    _emphasis() {
      if (this.hover === null || this.hover === undefined) return null;
      const nodes = new Set([this.hover]), links = new Set(), stack = [this.hover];
      for (let v = this.hover; this.depth[v] > 0; v = this.parent[v]) {
        links.add(this.via[v]); nodes.add(this.parent[v]);
      }
      while (stack.length) {
        const v = stack.pop();
        for (const c of this.children[v]) { links.add(this.via[c]); nodes.add(c); stack.push(c); }
      }
      this.links.forEach((l, i) => { if (nodes.has(l.s) && nodes.has(l.t)) links.add(i); });
      return { nodes, links };
    }

    _legend() {
      const el = document.getElementById("viz-legend");
      if (!el) return;
      const used = [...new Set(this.nodes.map(n => n.label))];
      el.innerHTML = used.map(lb =>
        `<span><i style="background:${COLOR[lb] || "#888"}"></i>${TYPE_NAME[lb] || lb}</span>`).join("");
    }

    /* ---------- 缩放、平移与悬浮 ---------- */
    _bind() {
      const cv = this.canvas;
      let drag = null;                       // 正在拖动画布时的起点
      const pick = e => {
        const b = cv.getBoundingClientRect();
        const x = (e.clientX - b.left - this.cx - this.tx) / this.scale + this.cx;
        const y = (e.clientY - b.top - this.cy - this.ty) / this.scale + this.cy;
        let best = null, bd = Infinity;
        this.nodes.forEach((n, i) => {
          const d = Math.hypot(n.x - x, n.y - y);
          if (d <= Math.max(16, n.r + 6) && d < bd) { bd = d; best = i; }
        });
        return best;
      };
      const hover = e => {
        const i = this.nodes.length ? pick(e) : null;
        cv.style.cursor = i === null ? "default" : "pointer";
        if (i === this.hover) return;
        this.hover = i; this._draw();
        this.onHover && this.onHover(i === null ? null : this.nodes[i]);
      };
      cv.addEventListener("mousemove", e => { if (!drag) hover(e); });

      // 按住画布拖动 = 平移视图：只改变观察位置，节点之间的相对位置不变
      cv.addEventListener("mousedown", e => {
        e.preventDefault();
        drag = { x: e.clientX, y: e.clientY, tx: this.tx, ty: this.ty };
      });
      window.addEventListener("mousemove", e => {
        if (!drag) return;
        const room = half => half - 60 + (this.scale - 1) * 260;    // 放大后允许把外圈拖进画面
        const clamp = (t, half) => Math.max(-room(half), Math.min(room(half), t));
        this.tx = clamp(drag.tx + e.clientX - drag.x, this.W / 2);
        this.ty = clamp(drag.ty + e.clientY - drag.y, this.H / 2);
        cv.style.cursor = "grabbing";
        this._draw();
      });
      window.addEventListener("mouseup", e => {
        if (!drag) return;
        drag = null;
        if (e.target === cv) hover(e); else cv.style.cursor = "default";
      });
      cv.addEventListener("mouseleave", () => {
        if (this.hover === null) return;
        this.hover = null; this._draw();
        this.onHover && this.onHover(null);
      });
      cv.addEventListener("wheel", e => {
        e.preventDefault();
        this.setZoom(this.scale * (e.deltaY < 0 ? 1.12 : 0.89));
      }, { passive: false });
    }

    setZoom(v) {
      // 缩放比例按滑块的步长（0.05）取整，滑块位置与实际比例始终一致
      this.scale = Math.min(3, Math.max(0.3, Math.round(v / 0.05) * 0.05));
      this.tx = 0; this.ty = 0;
      const r = document.getElementById("zoom-range");
      if (r) r.value = this.scale;
      this._draw();
    }
  }

  window.RadialGraph = RadialGraph;
  window.ForceGraph = RadialGraph;   // 兼容旧名称
  window.NODE_COLOR = COLOR;
  window.LINK_COLOR = REL_COLOR;        // 供平台总览页的“关系类型构成”饼图使用
  window.NODE_TYPE_NAME = TYPE_NAME;    // 供平台总览页的图例使用
})();
