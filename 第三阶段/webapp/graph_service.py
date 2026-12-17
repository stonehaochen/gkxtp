# -*- coding: utf-8 -*-
"""科技单节点间接关系 — Neo4j 图查询服务

职责：把 Cypher 查询、2 跳全枚举、3 跳集束搜索、双专家路径核查封装为与图驱动
无关的业务方法；打分一律调用 scoring.py，本文件不做任何权重计算以外的数学。
"""

import logging
from collections import defaultdict

from scoring import (
    TYPE_COEFF_2HOP,
    WHITELIST_3HOP,
    aggregate_paths,
    path_weight_2hop,
    path_weight_3hop,
    rank_items,
)

logger = logging.getLogger(__name__)

# 目标/中间专家信息统一取值片段
SCHOLAR_FIELDS = (
    "t.scholar_id AS t_id, t.display_name AS t_name, t.current_org_zh AS t_org, "
    "t.h_index AS t_h_index, t.is_academician AS t_academician, "
    "t.paper_nums AS t_papers, t.citation_nums AS t_citations"
)

# 2 跳元路径 Cypher（6 类，口径与第一阶段 verify_with_mysql.py 一致）
QUERY_2HOP = {
    "indirect_coauthor": (
        "MATCH (s:Scholar {scholar_id:$sid})-[r1:COAUTHOR_WITH]-(m:Scholar)-[r2:COAUTHOR_WITH]-(t:Scholar) "
        "WHERE s <> t AND NOT (s)-[:COAUTHOR_WITH]-(t) "
        "RETURN " + SCHOLAR_FIELDS + ", m.scholar_id AS m_id, m.display_name AS via_name, "
        "r1.co_paper_count AS c1, r2.co_paper_count AS c2, r1.relation_weight AS w1, r2.relation_weight AS w2, "
        "r1.source_table AS st1, r1.source_t_id AS tid1, r2.source_table AS st2, r2.source_t_id AS tid2"
    ),
    "same_paper": (
        "MATCH (s:Scholar {scholar_id:$sid})-[:PUBLISHED]->(p:Paper)<-[:PUBLISHED]-(t:Scholar) "
        "WHERE s <> t "
        "RETURN " + SCHOLAR_FIELDS + ", p.paper_id AS m_id, p.zh_name AS via_name, "
        "p1s.year AS y1, p2s.citations AS cit, p1s.source_table AS st1, p1s.source_t_id AS tid1, "
        "p2s.source_table AS st2, p2s.source_t_id AS tid2"
    ),
    "same_org": (
        "MATCH (s:Scholar {scholar_id:$sid})-[r1:WORKED_AT]->(o:Organization)<-[r2:WORKED_AT]-(t:Scholar) "
        "WHERE s <> t "
        "RETURN " + SCHOLAR_FIELDS + ", o.org_key AS m_id, o.name_zh AS via_name, "
        "r1.position_zh AS pos1, r2.position_zh AS pos2, "
        "r1.source_table AS st1, r1.source_t_id AS tid1, r2.source_table AS st2, r2.source_t_id AS tid2"
    ),
    "same_school": (
        "MATCH (s:Scholar {scholar_id:$sid})-[r1:STUDIED_AT]->(o:Organization)<-[r2:STUDIED_AT]-(t:Scholar) "
        "WHERE s <> t "
        "RETURN " + SCHOLAR_FIELDS + ", o.org_key AS m_id, o.name_zh AS via_name, "
        "r1.degree_zh AS deg1, r2.degree_zh AS deg2, "
        "r1.source_table AS st1, r1.source_t_id AS tid1, r2.source_table AS st2, r2.source_t_id AS tid2"
    ),
    "work_study_cross": (
        "MATCH (s:Scholar {scholar_id:$sid})-[r1:WORKED_AT]->(o:Organization)<-[r2:STUDIED_AT]-(t:Scholar) "
        "WHERE s <> t "
        "RETURN " + SCHOLAR_FIELDS + ", o.org_key AS m_id, o.name_zh AS via_name, "
        "r1.position_zh AS pos1, r2.degree_zh AS deg2, "
        "r1.source_table AS st1, r1.source_t_id AS tid1, r2.source_table AS st2, r2.source_t_id AS tid2"
    ),
    "same_field": (
        "MATCH (s:Scholar {scholar_id:$sid})-[r1:RESEARCHES_IN]->(f:ResearchField)<-[r2:RESEARCHES_IN]-(t:Scholar) "
        "WHERE s <> t "
        "RETURN " + SCHOLAR_FIELDS + ", f.field_key AS m_id, f.field_name AS via_name, "
        "r1.source_table AS st1, r1.source_t_id AS tid1, r2.source_table AS st2, r2.source_t_id AS tid2"
    ),
}

# same_paper 查询里的关系变量需要在 MATCH 中命名
QUERY_2HOP["same_paper"] = QUERY_2HOP["same_paper"].replace(
    "-[:PUBLISHED]->", "-[p1s:PUBLISHED]->"
).replace(
    "<-[:PUBLISHED]-", "<-[p2s:PUBLISHED]-"
)

# 2 跳路径的可读描述模板（与核验报告口径一致）
DESC_2HOP = {
    "indirect_coauthor": lambda r: f"经由 {r['via_name']}（合作 {r['c1']}+{r['c2']} 篇）",
    "same_paper": lambda r: f"共同发表《{(r['via_name'] or '')[:50]}》",
    "same_org": lambda r: f"共同任职于【{r['via_name']}】",
    "same_school": lambda r: f"共同求学于【{r['via_name']}】",
    "work_study_cross": lambda r: f"职教交叉于【{r['via_name']}】（我任职、对方求学）",
    "same_field": lambda r: f"共同研究方向【{r['via_name']}】",
}

# 2 跳元路径的中间节点类型（画布上中间节点的标签），与 DESC_2HOP 的描述一一对应
MID_LABEL_2HOP = {
    "indirect_coauthor": "Scholar",
    "same_paper": "Paper",
    "same_org": "Organization",
    "same_school": "Organization",
    "work_study_cross": "Organization",
    "same_field": "ResearchField",
}

# Neo4j 关系类型 → 白名单边类型 归一化
def norm_edge(rel: str) -> str:
    return "COAUTHOR" if rel == "COAUTHOR_WITH" else rel.replace("_AT", "")


# 3 跳白名单的模式集合（边类型多重集，顺序无关）
WHITELIST_KEY_BY_SET = {}
for _p in WHITELIST_3HOP:
    _k = tuple(sorted(_p["edges"]))
    WHITELIST_KEY_BY_SET[_k] = _p["key"]
WHITELIST_SETS = set(WHITELIST_KEY_BY_SET.keys())


def whitelist_key(rels) -> str | None:
    """把 3 段 Neo4j 关系类型序列归一化后匹配白名单，返回类型键或 None。"""
    key = tuple(sorted(norm_edge(r) for r in rels))
    return WHITELIST_KEY_BY_SET.get(key)

# 直接边剪枝强度（非合作边无篇数，用其传递系数近似直接强度）
PRUNE_STRENGTH = {"COAUTHOR_WITH": None, "WORKED_AT": 0.65, "STUDIED_AT": 0.55}


class GraphService:
    """Neo4j 只读查询服务。driver 由 app.py 注入，便于测试时替换。"""

    def __init__(self, driver, database: str = "neo4j"):
        self.driver = driver
        self.database = database

    # ------------------------------------------------------------------
    # 基础执行
    # ------------------------------------------------------------------

    def run(self, cypher: str, **params) -> list:
        def _tx(tx):
            return [dict(r) for r in tx.run(cypher, **params)]

        with self.driver.session(database=self.database) as session:
            return session.execute_read(_tx)

    # ------------------------------------------------------------------
    # 图谱规模与专家检索
    # ------------------------------------------------------------------

    def overview(self) -> dict:
        nodes = self.run(
            "MATCH (n) RETURN labels(n)[0] AS label, count(n) AS cnt ORDER BY cnt DESC"
        )
        rels = self.run(
            "MATCH ()-[r]->() RETURN type(r) AS rel, count(r) AS cnt ORDER BY cnt DESC"
        )
        return {
            "node_types": [{"label": n["label"], "count": n["cnt"]} for n in nodes],
            "rel_types": [{"label": r["rel"], "count": r["cnt"]} for r in rels],
            "node_total": sum(n["cnt"] for n in nodes),
            "rel_total": sum(r["cnt"] for r in rels),
        }

    def search_scholars(self, keyword: str, limit: int = 10) -> list:
        kw = (keyword or "").strip()
        if not kw:
            return []
        rows = self.run(
            "MATCH (s:Scholar) WHERE s.scholar_id = $kw OR s.name_zh CONTAINS $kw "
            "OR s.name_en CONTAINS $kw OR s.current_org_zh CONTAINS $kw "
            "RETURN s.scholar_id AS scholar_id, s.display_name AS name, "
            "s.current_org_zh AS org, s.h_index AS h_index, s.is_academician AS is_academician "
            "ORDER BY s.h_index DESC LIMIT $limit",
            kw=kw, limit=limit,
        )
        return rows

    def get_scholar(self, scholar_id: str) -> dict:
        rows = self.run(
            "MATCH (s:Scholar {scholar_id:$sid}) "
            "RETURN s.scholar_id AS scholar_id, s.display_name AS name, s.name_en AS name_en, "
            "s.current_org_zh AS org, s.h_index AS h_index, s.is_academician AS is_academician, "
            "s.paper_nums AS papers, s.citation_nums AS citations, s.bio_zh AS bio, "
            "s.source_table AS source_table, s.source_t_id AS source_t_id",
            sid=scholar_id,
        )
        return rows[0] if rows else None

    def direct_neighbors(self, scholar_id: str) -> list:
        """直接邻居（1 跳）数量与明细，用于摘要统计与画布中心层。"""
        rows = self.run(
            "MATCH (s:Scholar {scholar_id:$sid})-[r]-(m) "
            "RETURN labels(m)[0] AS label, coalesce(m.scholar_id, m.org_key, m.paper_id, m.field_key) AS mid, "
            "coalesce(m.display_name, m.name_zh, m.zh_name, m.field_name) AS name, "
            "type(r) AS rel, r.source_table AS source_table, r.source_t_id AS source_t_id",
            sid=scholar_id,
        )
        return rows

    # ------------------------------------------------------------------
    # 2 跳全枚举（第一阶段定稿口径）
    # ------------------------------------------------------------------

    def two_hop_raw(self, scholar_id: str, type_keys=None) -> list:
        """按选定类型执行 6 类元路径查询，返回统一格式的原始路径列表。"""
        type_keys = type_keys or list(QUERY_2HOP.keys())
        raw = []
        for key in type_keys:
            cypher = QUERY_2HOP.get(key)
            if not cypher:
                continue
            for r in self.run(cypher, sid=scholar_id):
                raw.append(self._parse_2hop_row(key, r))
        return raw

    @staticmethod
    def _parse_2hop_row(type_key: str, r: dict) -> dict:
        """把一条 2 跳 Cypher 结果行解析为统一路径结构（含目标专家信息与溯源）。"""
        return {
            "indirect_type": type_key,
            "weight": path_weight_2hop(
                type_key,
                r.get("w1") if r.get("w1") is not None else 1.0,
                r.get("w2") if r.get("w2") is not None else 1.0,
            ),
            "path_desc": DESC_2HOP[type_key](r),
            "edges": GraphService._provenance_edges(type_key, r),
            "via_id": r.get("m_id"),
            "via_name": r.get("via_name"),
            # 结构化的中间节点（类型、名称、ID）：画布按 ID 区分中间节点。图谱里有同名的学者，
            # 只按名称区分会把两个人并成一个节点
            "via_nodes": [{"label": MID_LABEL_2HOP[type_key], "name": r.get("via_name"), "id": r.get("m_id")}],
            "target": {
                "scholar_id": r["t_id"], "name": r["t_name"], "org": r["t_org"],
                "h_index": r["t_h_index"], "is_academician": r["t_academician"],
                "papers": r["t_papers"], "citations": r["t_citations"],
            },
        }

    @staticmethod
    def _provenance_edges(type_key: str, r: dict) -> list:
        """把一条 2 跳路径拆成两段边的溯源明细（source_table + source_t_id）。"""

        def seg(st, tid):
            return {
                "source_table": st,
                "source_t_id": str(tid) if tid is not None else None,
            }

        if type_key == "indirect_coauthor":
            return [
                {"rel": "COAUTHOR_WITH", "co_paper_count": r.get("c1"), **seg(r.get("st1"), r.get("tid1"))},
                {"rel": "COAUTHOR_WITH", "co_paper_count": r.get("c2"), **seg(r.get("st2"), r.get("tid2"))},
            ]
        if type_key == "same_paper":
            rel = "PUBLISHED"
        elif type_key in ("same_org", "work_study_cross"):
            rel = "WORKED_AT"
        elif type_key == "same_school":
            rel = "STUDIED_AT"
        else:
            rel = "RESEARCHES_IN"
        return [
            {"rel": rel, **seg(r.get("st1"), r.get("tid1"))},
            {"rel": rel, **seg(r.get("st2"), r.get("tid2"))},
        ]

    # ------------------------------------------------------------------
    # 3 跳白名单链路（第二阶段新增）
    # ------------------------------------------------------------------

    # 注意本图谱的建模范式：COAUTHOR_WITH 连接学者↔学者，而 WORKED_AT / STUDIED_AT
    # 连接学者→机构。因此“同事链/校友链”的 3 跳扩展实际穿过机构节点（4 条边），
    # 须按模式直接下 Cypher，而不能沿学者-学者边逐跳走。
    QUERY_3HOP = {
        # P1 合作链延伸：s 的合作者的合作者（二度人脉引荐链），m1 用集束剪枝
        "coauthor_chain3": (
            "UNWIND $m1ids AS m1id "
            "MATCH (s:Scholar {scholar_id:$sid})-[r1:COAUTHOR_WITH]-(m1:Scholar {scholar_id:m1id}) "
            "-[r2:COAUTHOR_WITH]-(m2:Scholar)-[r3:COAUTHOR_WITH]-(t:Scholar) "
            "WHERE s <> t AND m1 <> m2 AND t <> m1 AND t <> s "
            "RETURN t.scholar_id AS t_id, t.display_name AS t_name, t.current_org_zh AS t_org, "
            "t.h_index AS t_h_index, t.is_academician AS t_academician, t.paper_nums AS t_papers, "
            "t.citation_nums AS t_citations, m1.display_name AS m1_name, m2.display_name AS m2_name, "
            "r1.co_paper_count AS c1, r2.co_paper_count AS c2, r3.co_paper_count AS c3, "
            "r1.source_table AS st1, r1.source_t_id AS tid1, r2.source_table AS st2, r2.source_t_id AS tid2, "
            "r3.source_table AS st3, r3.source_t_id AS tid3, "
            "[m1.display_name, m2.display_name, t.display_name] AS chain, "
            "[m1.scholar_id, m2.scholar_id, t.scholar_id] AS chain_ids"
        ),
        # P2 跨机构同事链：s 的同事 m 在另一机构的同事 t（4 条边，穿过两个机构）
        "org_chain3": (
            "MATCH (s:Scholar {scholar_id:$sid})-[r1:WORKED_AT]->(o1:Organization) "
            "<-[r2:WORKED_AT]-(m:Scholar)-[r3:WORKED_AT]->(o2:Organization) "
            "<-[r4:WORKED_AT]-(t:Scholar) "
            "WHERE s <> t AND o1 <> o2 AND NOT (s)-[:WORKED_AT]->(o2) AND NOT (t)-[:WORKED_AT]->(o1) "
            "RETURN t.scholar_id AS t_id, t.display_name AS t_name, t.current_org_zh AS t_org, "
            "t.h_index AS t_h_index, t.is_academician AS t_academician, t.paper_nums AS t_papers, "
            "t.citation_nums AS t_citations, m.display_name AS m1_name, o1.name_zh AS o1_name, "
            "o2.name_zh AS o2_name, "
            "r1.source_table AS st1, r1.source_t_id AS tid1, r2.source_table AS st2, r2.source_t_id AS tid2, "
            "r3.source_table AS st3, r3.source_t_id AS tid3, r4.source_table AS st4, r4.source_t_id AS tid4, "
            "[o1.name_zh, m.display_name, o2.name_zh] AS chain, "
            "[o1.org_key, m.scholar_id, o2.org_key] AS chain_ids"
        ),
        # P3 合作者引荐同事：s 的合作者 m1 任职机构的同事 t（排除 s 自己的任职机构）
        "coauthor_org_chain3": (
            "MATCH (s:Scholar {scholar_id:$sid})-[rc:COAUTHOR_WITH]-(m1:Scholar) "
            "-[rw1:WORKED_AT]->(o:Organization)<-[rw2:WORKED_AT]-(t:Scholar) "
            "WHERE t <> s AND t <> m1 AND NOT (s)-[:WORKED_AT]->(o) "
            "RETURN t.scholar_id AS t_id, t.display_name AS t_name, t.current_org_zh AS t_org, "
            "t.h_index AS t_h_index, t.is_academician AS t_academician, t.paper_nums AS t_papers, "
            "t.citation_nums AS t_citations, m1.display_name AS m1_name, o.name_zh AS o1_name, "
            "rc.co_paper_count AS c1, "
            "rc.source_table AS st1, rc.source_t_id AS tid1, rw1.source_table AS st2, rw1.source_t_id AS tid2, "
            "rw2.source_table AS st3, rw2.source_t_id AS tid3, "
            "[m1.display_name, o.name_zh, t.display_name] AS chain, "
            "[m1.scholar_id, o.org_key, t.scholar_id] AS chain_ids"
        ),
        # P4 跨校校友链：s 的校友 m 在另一学校的校友 t
        "school_chain3": (
            "MATCH (s:Scholar {scholar_id:$sid})-[r1:STUDIED_AT]->(o1:Organization) "
            "<-[r2:STUDIED_AT]-(m:Scholar)-[r3:STUDIED_AT]->(o2:Organization) "
            "<-[r4:STUDIED_AT]-(t:Scholar) "
            "WHERE s <> t AND o1 <> o2 AND NOT (s)-[:STUDIED_AT]->(o2) AND NOT (t)-[:STUDIED_AT]->(o1) "
            "RETURN t.scholar_id AS t_id, t.display_name AS t_name, t.current_org_zh AS t_org, "
            "t.h_index AS t_h_index, t.is_academician AS t_academician, t.paper_nums AS t_papers, "
            "t.citation_nums AS t_citations, m.display_name AS m1_name, o1.name_zh AS o1_name, "
            "o2.name_zh AS o2_name, "
            "r1.source_table AS st1, r1.source_t_id AS tid1, r2.source_table AS st2, r2.source_t_id AS tid2, "
            "r3.source_table AS st3, r3.source_t_id AS tid3, r4.source_table AS st4, r4.source_t_id AS tid4, "
            "[o1.name_zh, m.display_name, o2.name_zh] AS chain, "
            "[o1.org_key, m.scholar_id, o2.org_key] AS chain_ids"
        ),
    }

    # 各白名单模式的路径描述模板与权重边类型
    DESC_3HOP = {
        "coauthor_chain3": lambda r: f"合作链延伸：{r['m1_name']}（合作 {r['c1']} 篇）→ {r['m2_name']}（合作 {r['c2']} 篇）→ {r['t_name']}（合作 {r['c3']} 篇）",
        "org_chain3": lambda r: f"跨机构同事链：【{r['o1_name']}】同事 {r['m1_name']} → 【{r['o2_name']}】的 {r['t_name']}",
        "coauthor_org_chain3": lambda r: f"合作者引荐：合作者 {r['m1_name']}（合作 {r['c1']} 篇）任职于【{r['o1_name']}】，其同事 {r['t_name']}",
        "school_chain3": lambda r: f"跨校校友链：【{r['o1_name']}】校友 {r['m1_name']} → 【{r['o2_name']}】的 {r['t_name']}",
    }
    EDGE_TYPES_3HOP = {
        "coauthor_chain3": ["COAUTHOR", "COAUTHOR", "COAUTHOR"],
        "org_chain3": ["WORKED", "WORKED", "WORKED", "WORKED"],
        "coauthor_org_chain3": ["COAUTHOR", "WORKED", "WORKED"],
        "school_chain3": ["STUDIED", "STUDIED", "STUDIED", "STUDIED"],
    }

    # 各白名单链路的中间节点类型（顺序：核心专家 → 中间节点… → 目标专家），
    # 与查询返回的 chain（中间节点名称序列）按位对应，供前端画布还原链路
    VIA_LABELS_3HOP = {
        "coauthor_chain3": ["Scholar", "Scholar"],
        "org_chain3": ["Organization", "Scholar", "Organization"],
        "coauthor_org_chain3": ["Scholar", "Organization"],
        "school_chain3": ["Organization", "Scholar", "Organization"],
    }

    def three_hop_raw(self, scholar_id: str, beam: dict) -> list:
        """按 4 条白名单模式枚举 3 跳链路。

        合作链可能爆炸（合作网络稠密），故第 1 跳用集束剪枝只保留 Top-N 强直接
        合作者；机构/校友链天然穿过机构维度表（全图仅 1,516 机构），直接 Cypher
        即可控。返回与 two_hop_raw 相同结构的原始路径列表。
        """
        sid = scholar_id
        max_paths = beam["max_paths"]

        # 集束剪枝只作用于合作链：保留 Top-N 强直接合作者
        co_m1 = self.run(
            "MATCH (s:Scholar {scholar_id:$sid})-[r:COAUTHOR_WITH]-(m:Scholar) "
            "WHERE m.scholar_id <> $sid "
            "RETURN m.scholar_id AS mid, m.display_name AS name, r.relation_weight AS w "
            "ORDER BY w DESC LIMIT $bw",
            sid=sid, bw=beam["beam_width"],
        )
        m1_ids = [r["mid"] for r in co_m1]

        paths = []
        for key, cypher in self.QUERY_3HOP.items():
            params = {"sid": sid}
            if key == "coauthor_chain3":
                if not m1_ids:
                    continue
                params.update({"m1ids": m1_ids})
            try:
                rows = self.run(cypher, **params)
            except Exception as e:  # noqa: BLE001
                logger.warning("3 跳模式 %s 查询失败: %s", key, e)
                continue
            for r in rows:
                edge_types = self.EDGE_TYPES_3HOP[key]
                co_counts = [r["c1"]] if key == "coauthor_org_chain3" else (
                    [r["c1"], r["c2"], r["c3"]] if key == "coauthor_chain3" else []
                )
                rels = (
                    ["COAUTHOR_WITH"] * 3 if key == "coauthor_chain3"
                    else ["COAUTHOR_WITH", "WORKED_AT", "WORKED_AT"] if key == "coauthor_org_chain3"
                    else ["WORKED_AT"] * 4 if key == "org_chain3"
                    else ["STUDIED_AT"] * 4
                )
                tid_keys = [k for k in ("tid1", "tid2", "tid3", "tid4") if r.get(k) is not None]
                # 中间节点名称序列：3 条边的链路 chain 末位是目标专家，4 条边的链路 chain
                # 则全为中间节点；统一取“边数 − 1”个，即两个端点之间的全部中间节点。
                # chain_ids 是同一条链上各节点的 ID，与 chain 按位对应（没有这个字段的结果行退回用名称）
                via_names = tuple(r.get("chain", []))[: len(rels) - 1]
                via_ids = tuple(r.get("chain_ids") or r.get("chain", []))[: len(rels) - 1]
                paths.append(
                    {
                        "indirect_type": key,
                        "weight": path_weight_3hop(edge_types, co_counts),
                        "path_desc": self.DESC_3HOP[key](r),
                        "edges": [
                            {"rel": rels[i], "co_paper_count": co_counts[i] if i < len(co_counts) else None,
                             "source_table": r.get(f"st{i+1}"),
                             "source_t_id": str(r.get(f"tid{i+1}")) if r.get(f"tid{i+1}") is not None else None}
                            for i in range(len(rels))
                        ],
                        "target": {
                            "scholar_id": r["t_id"], "name": r["t_name"], "org": r["t_org"],
                            "h_index": r["t_h_index"], "is_academician": r["t_academician"],
                            "papers": r["t_papers"], "citations": r["t_citations"],
                        },
                        "via_nodes": [
                            {"label": lb, "name": nm, "id": vid}
                            for lb, nm, vid in zip(self.VIA_LABELS_3HOP[key], via_names, via_ids)
                        ],
                        "via_ids": via_ids,
                        "via_names": via_names,
                    }
                )
        # 路径去重与总量控制：同一 (目标, 类型, 中间节点序列) 只留权重最高一条。
        # 中间节点序列按 ID 比较：同名的两个人是两条不同的路径，不能并成一条
        dedup = {}
        for p in paths:
            k = (p["target"]["scholar_id"], p["indirect_type"], p["via_ids"])
            if k not in dedup or p["weight"] > dedup[k]["weight"]:
                dedup[k] = p
        unique = sorted(dedup.values(), key=lambda x: x["weight"], reverse=True)
        return unique[:max_paths]

    # ------------------------------------------------------------------
    # 汇总分析入口
    # ------------------------------------------------------------------

    def indirect_analysis(self, scholar_id: str, type_keys=None, path_depth: int = 2,
                          min_strength: float = 0.0, top_k: int = 20, beam: dict = None) -> dict:
        """单节点多维间接关系推理：输入条件 → 图谱推理 → 结构化结果。"""
        beam = beam or {}
        core = self.get_scholar(scholar_id)
        if not core:
            raise KeyError(f"scholar_id {scholar_id} 不存在于图谱")

        if path_depth == 3:
            raw = self.three_hop_raw(scholar_id, beam)
        else:
            raw = self.two_hop_raw(scholar_id, type_keys)

        # 按目标专家聚合
        grouped = defaultdict(list)
        for p in raw:
            tid = p["target"]["scholar_id"] if "target" in p else None
            grouped[tid].append(p)

        items = []
        for tid, plist in grouped.items():
            info = plist[0].get("target") or {
                "scholar_id": tid,
                "name": None, "org": None, "h_index": None,
                "is_academician": None, "papers": None, "citations": None,
            }
            if info.get("name") is None:
                fetched = self.get_scholar(tid)
                if fetched:
                    info = {
                        "scholar_id": tid, "name": fetched.get("name"),
                        "org": fetched.get("org"), "h_index": fetched.get("h_index"),
                        "is_academician": fetched.get("is_academician"),
                        "papers": fetched.get("papers"), "citations": fetched.get("citations"),
                    }
            items.append(aggregate_paths(plist, info))

        items = rank_items(items)
        threshold = float(min_strength)  # 入参与分数同为 0~100 刻度，直接过滤
        filtered = [x for x in items if x["strength_score"] >= threshold]
        total_hit = len(filtered)
        top = filtered[:top_k]

        type_dist = defaultdict(int)
        for x in filtered:
            for lb in x["indirect_types"]:
                type_dist[lb] += 1

        neighbors = self.direct_neighbors(scholar_id)
        direct_ids = {n["mid"] for n in neighbors}

        return {
            "core_node": core,
            "path_depth": path_depth,
            "summary": {
                "direct_related_count": len(direct_ids),
                "indirect_related_count": total_hit,
                "type_distribution": dict(type_dist),
                "returned_top_k": len(top),
                "min_strength": min_strength,
            },
            "items": top,
        }

    # ------------------------------------------------------------------
    # 双专家隐性关联核查
    # ------------------------------------------------------------------

    def paths_between(self, scholar_a: str, scholar_b: str) -> dict:
        """返回 A、B 之间全部 2~3 跳连接路径（含溯源），服务评审回避核查。"""
        info_a, info_b = self.get_scholar(scholar_a), self.get_scholar(scholar_b)
        if not info_a or not info_b:
            raise KeyError("起点或目标学者不存在")
        raw = self.two_hop_raw(scholar_a)
        paths2 = [p for p in raw if p["target"]["scholar_id"] == scholar_b]
        # 3 跳：只查全合作链（最常用引荐链路）
        rows = self.run(
            "MATCH (a:Scholar {scholar_id:$a})-[r1:COAUTHOR_WITH]-(m1:Scholar)"
            "-[r2:COAUTHOR_WITH]-(m2:Scholar)-[r3:COAUTHOR_WITH]-(b:Scholar {scholar_id:$b}) "
            "WHERE a <> b AND a <> m2 AND b <> m1 AND m1 <> m2 AND NOT (a)-[:COAUTHOR_WITH]-(b) "
            "RETURN m1.scholar_id AS m1_id, m1.display_name AS m1_name, r1.co_paper_count AS c1, "
            "r1.relation_weight AS w1, r1.source_table AS st1, r1.source_t_id AS tid1, "
            "m2.scholar_id AS m2_id, m2.display_name AS m2_name, r2.co_paper_count AS c2, "
            "r2.relation_weight AS w2, r2.source_table AS st2, r2.source_t_id AS tid2, "
            "r3.co_paper_count AS c3, r3.relation_weight AS w3, "
            "r3.source_table AS st3, r3.source_t_id AS tid3",
            a=scholar_a, b=scholar_b,
        )
        paths3 = []
        for r in rows:
            paths3.append(
                {
                    "indirect_type": "coauthor_chain3",
                    "weight": path_weight_3hop(["COAUTHOR"] * 3, [r["c1"], r["c2"], r["c3"]]),
                    "path_desc": f"{r['m1_name']} → {r['m2_name']} → {info_b['name']}（3 跳引荐链）",
                    "edges": [
                        {"rel": "COAUTHOR_WITH", "co_paper_count": r["c1"],
                         "source_table": r["st1"], "source_t_id": str(r["tid1"]) if r["tid1"] else None},
                        {"rel": "COAUTHOR_WITH", "co_paper_count": r["c2"],
                         "source_table": r["st2"], "source_t_id": str(r["tid2"]) if r["tid2"] else None},
                        {"rel": "COAUTHOR_WITH", "co_paper_count": r["c3"],
                         "source_table": r["st3"], "source_t_id": str(r["tid3"]) if r["tid3"] else None},
                    ],
                }
            )
        all_paths = paths2 + paths3
        score = None
        if all_paths:
            from scoring import saturation_score

            score = saturation_score(sum(p["weight"] for p in all_paths))
        return {
            "scholar_a": info_a,
            "scholar_b": info_b,
            "strength_score": score,
            "path_count": len(all_paths),
            "paths": sorted(all_paths, key=lambda p: p["weight"], reverse=True)[:20],
        }

    # ------------------------------------------------------------------
    # 只读 Cypher 控制台
    # ------------------------------------------------------------------

    FORBIDDEN = ("CREATE", "MERGE", "DELETE", "DETACH", "SET ", "REMOVE", "DROP",
                 "LOAD CSV", "FOREACH", "CALL ", "CALL dbms")

    def read_only_cypher(self, cypher: str, limit: int = 200) -> list:
        cy = cypher.strip()
        up = cy.upper()
        if not up.startswith(("MATCH", "OPTIONAL", "RETURN", "UNWIND")):
            raise ValueError("只允许只读查询（须以 MATCH / OPTIONAL / UNWIND / RETURN 开头）")
        for kw in self.FORBIDDEN:
            if kw in up:
                raise ValueError(f"检测到写操作关键字 {kw.strip()}，已拦截")
        if "RETURN" not in up:
            raise ValueError("查询必须包含 RETURN 子句")
        if "LIMIT" not in up:
            cy = f"{cy} LIMIT {limit}"
        return self.run(cy)
