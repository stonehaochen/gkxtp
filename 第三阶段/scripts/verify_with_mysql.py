"""
第三阶段（第一阶段任务）：Cypher 查询演示与 MySQL 源数据自动化核验脚本

功能：
  1. 在 Neo4j 5.26 (bolt://localhost:49687) 执行实体统计、关系统计、4 类实体属性演示、
     代表性科技专家单节点多维间接关系（6 类 2 跳聚合打分）及 2 跳间接合作者查询；
  2. 从全部 5 类业务关系中各抽样 2 条真实关系（共 10 条样本），凭 source_t_id 回查 MySQL gkx 源表，
     逐字段比对起止节点 ID 与核心业务属性，输出 10/10 核验结果至 ../import/verification_report.json。
"""

import json
import math
import os
from collections import defaultdict
from datetime import datetime

import pymysql
from neo4j import GraphDatabase

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PHASE3_DIR = os.path.dirname(SCRIPT_DIR)
IMPORT_DIR = os.path.join(PHASE3_DIR, "import")


def load_dotenv(path: str) -> None:
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


load_dotenv(os.path.join(PHASE3_DIR, ".env"))

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:49687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "Gkxtp@2026")

MYSQL_CONFIG = {
    "host": os.environ.get("GKX_MYSQL_HOST", "183.240.141.251"),
    "port": int(os.environ.get("GKX_MYSQL_PORT", "3318")),
    "user": os.environ.get("GKX_MYSQL_USER", "gkx_reader_zp"),
    "password": os.environ.get("GKX_MYSQL_PASSWORD", ""),
    "database": os.environ.get("GKX_MYSQL_DB", "gkx"),
    "charset": "utf8mb4",
    "connect_timeout": 20,
    "read_timeout": 60,
}


def clean_str(val) -> str:
    if val is None:
        return ""
    return " ".join(str(val).replace("\r", " ").replace("\n", " ").split()).strip()


def compute_indirect_for_scholar(session, scholar_id: str) -> dict:
    """围绕单个科技专家聚合 6 类 2 跳间接关系并计算 0~100 关联强度。"""
    target_info: dict[str, dict] = {}
    target_paths: dict[str, list[dict]] = defaultdict(list)

    def add_path(t_rec, rel_label: str, via_type: str, via_name: str, weight: float, detail: str):
        tid = t_rec["scholar_id"]
        if tid == scholar_id:
            return
        if tid not in target_info:
            target_info[tid] = {
                "scholar_id": tid,
                "display_name": t_rec["display_name"],
                "current_org_zh": t_rec["current_org_zh"],
                "h_index": t_rec["h_index"],
            }
        target_paths[tid].append(
            {
                "indirect_type": rel_label,
                "via_type": via_type,
                "via_name": via_name,
                "weight": round(weight, 4),
                "detail": detail,
            }
        )

    # 1. 间接合作者 (2跳 COAUTHOR_WITH，排除已直接合作)
    rows = session.run(
        """
        MATCH (s:Scholar {scholar_id: $sid})-[r1:COAUTHOR_WITH]-(m:Scholar)-[r2:COAUTHOR_WITH]-(t:Scholar)
        WHERE s <> t AND NOT (s)-[:COAUTHOR_WITH]-(t)
        RETURN t.scholar_id AS scholar_id, t.display_name AS display_name,
               t.current_org_zh AS current_org_zh, t.h_index AS h_index,
               m.display_name AS via_name, r1.relation_weight AS w1, r2.relation_weight AS w2,
               r1.co_paper_count AS c1, r2.co_paper_count AS c2
        LIMIT 300
        """,
        sid=scholar_id,
    ).data()
    for r in rows:
        w = 0.90 * float(r["w1"]) * float(r["w2"])
        add_path(r, "间接合作者", "Scholar", r["via_name"], w, f"经由 {r['via_name']}（合作 {r['c1']}+{r['c2']} 篇）")

    # 2. 同论文合著
    rows = session.run(
        """
        MATCH (s:Scholar {scholar_id: $sid})-[:PUBLISHED]->(p:Paper)<-[:PUBLISHED]-(t:Scholar)
        WHERE s <> t
        RETURN t.scholar_id AS scholar_id, t.display_name AS display_name,
               t.current_org_zh AS current_org_zh, t.h_index AS h_index,
               p.title AS via_name
        LIMIT 300
        """,
        sid=scholar_id,
    ).data()
    for r in rows:
        add_path(r, "同论文合著", "Paper", r["via_name"][:60], 0.85, f"共同发表《{r['via_name'][:50]}》")

    # 3. 同机构同事
    rows = session.run(
        """
        MATCH (s:Scholar {scholar_id: $sid})-[:WORKED_AT]->(o:Organization)<-[:WORKED_AT]-(t:Scholar)
        WHERE s <> t
        RETURN DISTINCT t.scholar_id AS scholar_id, t.display_name AS display_name,
               t.current_org_zh AS current_org_zh, t.h_index AS h_index,
               o.name_zh AS via_name
        LIMIT 500
        """,
        sid=scholar_id,
    ).data()
    for r in rows:
        add_path(r, "同机构同事", "Organization", r["via_name"], 0.65, f"共同任职于【{r['via_name']}】")

    # 4. 同校校友
    rows = session.run(
        """
        MATCH (s:Scholar {scholar_id: $sid})-[:STUDIED_AT]->(o:Organization)<-[:STUDIED_AT]-(t:Scholar)
        WHERE s <> t
        RETURN DISTINCT t.scholar_id AS scholar_id, t.display_name AS display_name,
               t.current_org_zh AS current_org_zh, t.h_index AS h_index,
               o.name_zh AS via_name
        LIMIT 500
        """,
        sid=scholar_id,
    ).data()
    for r in rows:
        add_path(r, "同校校友", "Organization", r["via_name"], 0.55, f"共同求学于【{r['via_name']}】")

    # 5. 职教交叉关联
    rows = session.run(
        """
        MATCH (s:Scholar {scholar_id: $sid})-[:WORKED_AT]->(o:Organization)<-[:STUDIED_AT]-(t:Scholar)
        WHERE s <> t
        RETURN DISTINCT t.scholar_id AS scholar_id, t.display_name AS display_name,
               t.current_org_zh AS current_org_zh, t.h_index AS h_index,
               o.name_zh AS via_name
        LIMIT 500
        """,
        sid=scholar_id,
    ).data()
    for r in rows:
        add_path(r, "职教交叉关联", "Organization", r["via_name"], 0.50, f"职教交叉于【{r['via_name']}】")

    # 6. 同方向同行
    rows = session.run(
        """
        MATCH (s:Scholar {scholar_id: $sid})-[:RESEARCHES_IN]->(f:ResearchField)<-[:RESEARCHES_IN]-(t:Scholar)
        WHERE s <> t
        RETURN DISTINCT t.scholar_id AS scholar_id, t.display_name AS display_name,
               t.current_org_zh AS current_org_zh, t.h_index AS h_index,
               f.field_name AS via_name
        LIMIT 500
        """,
        sid=scholar_id,
    ).data()
    for r in rows:
        add_path(r, "同方向同行", "ResearchField", r["via_name"], 0.45, f"共同研究方向【{r['via_name']}】")

    ranked = []
    type_counts = defaultdict(int)
    for tid, paths in target_paths.items():
        w_sum = sum(p["weight"] for p in paths)
        score = round(100.0 * (1.0 - math.exp(-1.05 * w_sum)), 1)
        labels = sorted({p["indirect_type"] for p in paths})
        for lb in labels:
            type_counts[lb] += 1
        ranked.append(
            {
                **target_info[tid],
                "strength_score": score,
                "path_count": len(paths),
                "indirect_types": labels,
                "paths": paths[:5],
            }
        )
    ranked.sort(key=lambda x: (x["strength_score"], x["path_count"], x["h_index"]), reverse=True)
    return {
        "total_indirect_scholars": len(ranked),
        "type_distribution": dict(type_counts),
        "top_15": ranked[:15],
    }


def main():
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    driver.verify_connectivity()
    conn = pymysql.connect(**MYSQL_CONFIG)

    report = {
        "verified_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "neo4j_uri": NEO4J_URI,
        "mysql_source": f"{MYSQL_CONFIG['host']}:{MYSQL_CONFIG['port']}/{MYSQL_CONFIG['database']}",
        "graph_overview": {},
        "demo_queries": {},
        "mysql_verification": [],
    }

    try:
        with driver.session() as session, conn.cursor(pymysql.cursors.DictCursor) as cur:
            # 1. 图谱总体统计
            node_counts = session.run(
                "MATCH (n) RETURN labels(n)[0] AS label, count(n) AS count ORDER BY count DESC"
            ).data()
            rel_counts = session.run(
                """
                MATCH ()-[r]->()
                RETURN type(r) AS type, count(r) AS count, collect(DISTINCT r.source_table) AS source_tables
                ORDER BY count DESC
                """
            ).data()
            worked_breakdown = session.run(
                """
                MATCH ()-[r:WORKED_AT]->()
                RETURN r.source_table AS source_table, count(r) AS count
                ORDER BY count DESC
                """
            ).data()
            report["graph_overview"] = {
                "nodes": node_counts,
                "total_nodes": sum(x["count"] for x in node_counts),
                "relationships": rel_counts,
                "total_relationships": sum(x["count"] for x in rel_counts),
                "worked_at_breakdown": worked_breakdown,
            }

            # 2. 四类实体演示查询
            report["demo_queries"]["top_scholars"] = session.run(
                """
                MATCH (s:Scholar)
                RETURN s.scholar_id AS scholar_id, s.display_name AS display_name,
                       s.current_org_zh AS current_org_zh, s.h_index AS h_index,
                       s.paper_nums AS paper_nums, s.citation_nums AS citation_nums,
                       s.is_academician AS is_academician, s.source_t_id AS source_t_id
                ORDER BY s.h_index DESC
                LIMIT 10
                """
            ).data()

            report["demo_queries"]["top_organizations"] = session.run(
                """
                MATCH (s:Scholar)-[:WORKED_AT|STUDIED_AT]->(o:Organization)
                RETURN o.name_zh AS name_zh, o.name_en AS name_en, o.org_type AS org_type,
                       o.country_or_province AS region, o.enriched_from AS enriched_from,
                       count(DISTINCT s) AS scholar_count
                ORDER BY scholar_count DESC
                LIMIT 10
                """
            ).data()

            report["demo_queries"]["top_papers"] = session.run(
                """
                MATCH (s:Scholar)-[r:PUBLISHED]->(p:Paper)
                WHERE p.doi <> ''
                RETURN s.display_name AS scholar, p.paper_id AS paper_id, p.title AS title,
                       p.publication_en_name AS venue, p.doi AS doi,
                       r.year AS year, r.citations AS citations, r.source_t_id AS source_t_id
                ORDER BY r.citations DESC
                LIMIT 10
                """
            ).data()

            report["demo_queries"]["top_fields"] = session.run(
                """
                MATCH (s:Scholar)-[:RESEARCHES_IN]->(f:ResearchField)
                RETURN f.field_name AS field_name, count(DISTINCT s) AS scholar_count
                ORDER BY scholar_count DESC
                LIMIT 10
                """
            ).data()

            # 3. 寻找命中最多间接关系类型的代表性核心专家，展示单节点全景间接关系
            spotlight_candidates = session.run(
                """
                MATCH (s:Scholar)
                WHERE s.name_zh <> '' AND s.current_org_zh <> ''
                WITH s,
                     COUNT { (s)-[:COAUTHOR_WITH]-()-[:COAUTHOR_WITH]-(t:Scholar) WHERE t <> s AND NOT (s)-[:COAUTHOR_WITH]-(t) } AS ind_co,
                     COUNT { (s)-[:PUBLISHED]->()<-[:PUBLISHED]-(t:Scholar) WHERE t <> s } AS ind_pb,
                     COUNT { (s)-[:WORKED_AT]->()<-[:WORKED_AT]-(t:Scholar) WHERE t <> s } AS ind_wk,
                     COUNT { (s)-[:STUDIED_AT]->()<-[:STUDIED_AT]-(t:Scholar) WHERE t <> s } AS ind_ed,
                     COUNT { (s)-[:WORKED_AT]->()<-[:STUDIED_AT]-(t:Scholar) WHERE t <> s } AS ind_cross,
                     COUNT { (s)-[:RESEARCHES_IN]->()<-[:RESEARCHES_IN]-(t:Scholar) WHERE t <> s } AS ind_rf
                WITH s, ind_co, ind_pb, ind_wk, ind_ed, ind_cross, ind_rf,
                     (CASE WHEN ind_co > 0 THEN 1 ELSE 0 END +
                      CASE WHEN ind_pb > 0 THEN 1 ELSE 0 END +
                      CASE WHEN ind_wk > 0 THEN 1 ELSE 0 END +
                      CASE WHEN ind_ed > 0 THEN 1 ELSE 0 END +
                      CASE WHEN ind_cross > 0 THEN 1 ELSE 0 END +
                      CASE WHEN ind_rf > 0 THEN 1 ELSE 0 END) AS types_hit
                WHERE types_hit >= 4
                RETURN s.scholar_id AS scholar_id, s.display_name AS display_name,
                       s.current_org_zh AS current_org_zh, s.h_index AS h_index,
                       s.is_academician AS is_academician,
                       types_hit, ind_co, ind_pb, ind_wk, ind_ed, ind_cross, ind_rf
                ORDER BY types_hit DESC, (CASE WHEN ind_co > 0 THEN 1 ELSE 0 END) DESC, s.h_index DESC
                LIMIT 5
                """
            ).data()
            report["demo_queries"]["spotlight_candidates"] = spotlight_candidates
            if spotlight_candidates:
                hero = spotlight_candidates[0]
                report["demo_queries"]["spotlight_hero"] = hero
                report["demo_queries"]["spotlight_indirect"] = compute_indirect_for_scholar(
                    session, hero["scholar_id"]
                )
            if len(spotlight_candidates) >= 2:
                hero2 = spotlight_candidates[1]
                report["demo_queries"]["spotlight_hero_2"] = hero2
                report["demo_queries"]["spotlight_indirect_2"] = compute_indirect_for_scholar(
                    session, hero2["scholar_id"]
                )

            # 4. 2 跳间接合作者 Top 10（COAUTHOR_WITH 2 跳，排除已直接合作）
            report["demo_queries"]["indirect_coauthors_top10"] = session.run(
                """
                MATCH (s1:Scholar)-[r1:COAUTHOR_WITH]-(mid:Scholar)-[r2:COAUTHOR_WITH]-(s2:Scholar)
                WHERE s1.scholar_id < s2.scholar_id AND NOT (s1)-[:COAUTHOR_WITH]-(s2)
                  AND s1.name_zh <> '' AND mid.name_zh <> '' AND s2.name_zh <> ''
                RETURN s1.scholar_id AS s1_id, s1.display_name AS scholar1, s1.current_org_zh AS org1,
                       mid.display_name AS bridge_scholar,
                       r1.co_paper_count AS papers_1, r2.co_paper_count AS papers_2,
                       s2.scholar_id AS s2_id, s2.display_name AS scholar2, s2.current_org_zh AS org2
                ORDER BY (r1.co_paper_count + r2.co_paper_count) DESC
                LIMIT 10
                """
            ).data()

            # 5. 图内同论文合著 Top 10
            report["demo_queries"]["co_published_top10"] = session.run(
                """
                MATCH (s1:Scholar)-[r1:PUBLISHED]->(p:Paper)<-[r2:PUBLISHED]-(s2:Scholar)
                WHERE s1.scholar_id < s2.scholar_id
                RETURN s1.display_name AS scholar1, s2.display_name AS scholar2,
                       p.paper_id AS paper_id, p.title AS title,
                       r1.year AS year, r1.citations AS citations
                ORDER BY r1.citations DESC
                LIMIT 10
                """
            ).data()

            # ================================================================
            # 6. 全 5 类关系 × 2 条 = 10 条样本 MySQL 源库逐字段核验
            # ================================================================
            checks = []

            # 6.1 COAUTHOR_WITH (2 条)
            co_samples = session.run(
                """
                MATCH (s1:Scholar)-[r:COAUTHOR_WITH]->(s2:Scholar)
                WHERE s1.name_zh <> '' AND s2.name_zh <> ''
                RETURN s1.scholar_id AS s1_id, s1.display_name AS s1_name,
                       s2.scholar_id AS s2_id, s2.display_name AS s2_name,
                       r.record_id AS record_id, r.source_t_id AS source_t_id,
                       r.source_table AS source_table, r.co_paper_count AS co_paper_count
                ORDER BY r.co_paper_count DESC
                LIMIT 2
                """
            ).data()
            for sp in co_samples:
                cur.execute(
                    "SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count FROM dwd_scholar_coauthor WHERE t_id = %s",
                    (sp["source_t_id"],),
                )
                row = cur.fetchone()
                matched = (
                    row is not None
                    and clean_str(row["id"]) == sp["record_id"]
                    and clean_str(row["scholar_id"]) == sp["s1_id"]
                    and clean_str(row["co_scholar_id"]) == sp["s2_id"]
                    and int(row["co_paper_count"]) == int(sp["co_paper_count"])
                )
                checks.append(
                    {
                        "rel_type": "COAUTHOR_WITH",
                        "source_table": "dwd_scholar_coauthor",
                        "source_t_id": sp["source_t_id"],
                        "neo4j": sp,
                        "mysql": {k: clean_str(v) for k, v in row.items()} if row else None,
                        "matched": matched,
                    }
                )

            # 6.2 WORKED_AT (2 条，来自 dwd_scholar_work_experience)
            wk_samples = session.run(
                """
                MATCH (s:Scholar)-[r:WORKED_AT]->(o:Organization)
                WHERE r.source_table = 'dwd_scholar_work_experience' AND s.name_zh <> '' AND r.position_zh <> ''
                RETURN s.scholar_id AS scholar_id, s.display_name AS scholar_name,
                       o.org_key AS org_key, o.name_zh AS org_name,
                       r.record_id AS record_id, r.source_t_id AS source_t_id,
                       r.source_table AS source_table, r.position_zh AS position_zh,
                       r.start_time AS start_time, r.end_time AS end_time
                ORDER BY s.h_index DESC
                LIMIT 2
                """
            ).data()
            for sp in wk_samples:
                cur.execute(
                    """
                    SELECT t_id, id, scholar_id, org_name_zh, position_zh, start_time, end_time
                    FROM dwd_scholar_work_experience WHERE t_id = %s
                    """,
                    (sp["source_t_id"],),
                )
                row = cur.fetchone()
                matched = (
                    row is not None
                    and clean_str(row["id"]) == sp["record_id"]
                    and clean_str(row["scholar_id"]) == sp["scholar_id"]
                    and clean_str(row["position_zh"]) == sp["position_zh"]
                    and clean_str(row["start_time"]) == sp["start_time"]
                )
                checks.append(
                    {
                        "rel_type": "WORKED_AT",
                        "source_table": "dwd_scholar_work_experience",
                        "source_t_id": sp["source_t_id"],
                        "neo4j": sp,
                        "mysql": {k: clean_str(v) for k, v in row.items()} if row else None,
                        "matched": matched,
                    }
                )

            # 6.3 STUDIED_AT (2 条)
            ed_samples = session.run(
                """
                MATCH (s:Scholar)-[r:STUDIED_AT]->(o:Organization)
                WHERE s.name_zh <> '' AND r.degree_zh <> ''
                RETURN s.scholar_id AS scholar_id, s.display_name AS scholar_name,
                       o.org_key AS org_key, o.name_zh AS org_name,
                       r.record_id AS record_id, r.source_t_id AS source_t_id,
                       r.source_table AS source_table, r.degree_zh AS degree_zh,
                       r.major_zh AS major_zh, r.start_time AS start_time
                ORDER BY s.h_index DESC
                LIMIT 2
                """
            ).data()
            for sp in ed_samples:
                cur.execute(
                    """
                    SELECT t_id, id, scholar_id, org_name_zh, degree_zh, major_zh, start_time
                    FROM dwd_scholar_education_background WHERE t_id = %s
                    """,
                    (sp["source_t_id"],),
                )
                row = cur.fetchone()
                matched = (
                    row is not None
                    and clean_str(row["id"]) == sp["record_id"]
                    and clean_str(row["scholar_id"]) == sp["scholar_id"]
                    and clean_str(row["degree_zh"]) == sp["degree_zh"]
                    and clean_str(row["major_zh"]) == sp["major_zh"]
                )
                checks.append(
                    {
                        "rel_type": "STUDIED_AT",
                        "source_table": "dwd_scholar_education_background",
                        "source_t_id": sp["source_t_id"],
                        "neo4j": sp,
                        "mysql": {k: clean_str(v) for k, v in row.items()} if row else None,
                        "matched": matched,
                    }
                )

            # 6.4 PUBLISHED (2 条)
            pb_samples = session.run(
                """
                MATCH (s:Scholar)-[r:PUBLISHED]->(p:Paper)
                WHERE s.name_zh <> '' AND p.doi <> ''
                RETURN s.scholar_id AS scholar_id, s.display_name AS scholar_name,
                       p.paper_id AS paper_id, p.title AS paper_title,
                       r.record_id AS record_id, r.source_t_id AS source_t_id,
                       r.source_table AS source_table, r.year AS year, r.citations AS citations
                ORDER BY r.citations DESC
                LIMIT 2
                """
            ).data()
            for sp in pb_samples:
                cur.execute(
                    """
                    SELECT t_id, id, scholar_id, paper_id, year, citations
                    FROM dwd_scholar_paper_relation WHERE t_id = %s
                    """,
                    (sp["source_t_id"],),
                )
                row = cur.fetchone()
                matched = (
                    row is not None
                    and clean_str(row["id"]) == sp["record_id"]
                    and clean_str(row["scholar_id"]) == sp["scholar_id"]
                    and clean_str(row["paper_id"]) == sp["paper_id"]
                    and int(row["citations"] or 0) == int(sp["citations"])
                )
                checks.append(
                    {
                        "rel_type": "PUBLISHED",
                        "source_table": "dwd_scholar_paper_relation",
                        "source_t_id": sp["source_t_id"],
                        "neo4j": sp,
                        "mysql": {k: clean_str(v) for k, v in row.items()} if row else None,
                        "matched": matched,
                    }
                )

            # 6.5 RESEARCHES_IN (2 条)
            rf_samples = session.run(
                """
                MATCH (s:Scholar)-[r:RESEARCHES_IN]->(f:ResearchField)
                WHERE s.name_zh <> ''
                RETURN s.scholar_id AS scholar_id, s.display_name AS scholar_name,
                       f.field_key AS field_key, f.field_name AS field_name,
                       r.record_id AS record_id, r.source_t_id AS source_t_id,
                       r.source_table AS source_table, r.field_index AS field_index
                ORDER BY s.h_index DESC
                LIMIT 2
                """
            ).data()
            for sp in rf_samples:
                cur.execute(
                    """
                    SELECT t_id, id, scholar_id, fields
                    FROM dwd_scholar_research_direction WHERE t_id = %s
                    """,
                    (sp["source_t_id"],),
                )
                row = cur.fetchone()
                matched = (
                    row is not None
                    and clean_str(row["id"]) == sp["record_id"]
                    and clean_str(row["scholar_id"]) == sp["scholar_id"]
                    and sp["field_name"].lower() in clean_str(row["fields"]).lower()
                )
                checks.append(
                    {
                        "rel_type": "RESEARCHES_IN",
                        "source_table": "dwd_scholar_research_direction",
                        "source_t_id": sp["source_t_id"],
                        "neo4j": sp,
                        "mysql": {k: clean_str(v) for k, v in row.items()} if row else None,
                        "matched": matched,
                    }
                )

            passed = sum(1 for c in checks if c["matched"])
            report["mysql_verification"] = checks
            report["verification_summary"] = {
                "total_checked": len(checks),
                "passed": passed,
                "pass_rate": f"{passed}/{len(checks)}",
            }

    finally:
        driver.close()
        conn.close()

    out_path = os.path.join(IMPORT_DIR, "verification_report.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print(f"核验完成！结果已写入 {out_path}")
    print(f"图谱规模: {report['graph_overview']['total_nodes']} 节点 / {report['graph_overview']['total_relationships']} 关系")
    print(f"MySQL 源库核验通过率: {report['verification_summary']['pass_rate']}")
    if "spotlight_hero" in report["demo_queries"]:
        hero = report["demo_queries"]["spotlight_hero"]
        ind = report["demo_queries"]["spotlight_indirect"]
        print(
            f"代表性中心专家: {hero['display_name']} ({hero['scholar_id']}, {hero['current_org_zh']}, H={hero['h_index']}) -> "
            f"发现 {ind['total_indirect_scholars']} 位间接关联专家，分布: {ind['type_distribution']}"
        )


if __name__ == "__main__":
    main()
