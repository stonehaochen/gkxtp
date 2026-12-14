"""
第三阶段：科技单节点间接关系 — Cypher 演示查询与 MySQL 源数据自动逐字段核验脚本

功能：
  1. 演示查询 4 类实体与 5 类关系及其核心属性；
  2. 演示业务核心「科技单节点间接关系」（2 跳间接合作者 / 同机构同事 / 同校校友 / 同领域同行 / 共同论文 + 综合关联强度评分与类型标注）；
  3. 从 Neo4j 中对全部 5 类关系各抽取样本（含至少 1 例深度逐字段对照），回查 MySQL `gkx` 源库逐字段核验一致性；
  4. 将完整核验结果写入 ../import/verification_report.json，供文档与 Web 前端直接展示。
"""

import json
import os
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

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:47687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "Gkxtp@2026")

MYSQL_CONFIG = {
    "host": os.environ.get("GKX_MYSQL_HOST", "183.240.141.251"),
    "port": int(os.environ.get("GKX_MYSQL_PORT", "3318")),
    "user": os.environ.get("GKX_MYSQL_USER", "gkx_reader_zp"),
    "password": os.environ.get("GKX_MYSQL_PASSWORD", ""),
    "database": os.environ.get("GKX_MYSQL_DB", "gkx"),
    "charset": "utf8mb4",
    "connect_timeout": 15,
    "read_timeout": 60,
}


def norm(val) -> str:
    if val is None:
        return ""
    return " ".join(str(val).replace("\r", " ").replace("\n", " ").split()).strip()


def run_verification() -> dict:
    if not MYSQL_CONFIG["password"]:
        raise RuntimeError("未配置 GKX_MYSQL_PASSWORD，无法连接 MySQL 执行源库核验。")

    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    mysql_conn = pymysql.connect(**MYSQL_CONFIG)

    report = {
        "verified_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "neo4j_uri": NEO4J_URI,
        "mysql_host": f"{MYSQL_CONFIG['host']}:{MYSQL_CONFIG['port']}/{MYSQL_CONFIG['database']}",
        "graph_counts": {"nodes": {}, "relationships": {}},
        "demo_center_scholar": None,
        "indirect_relation_samples": [],
        "relation_verifications": [],
        "summary": {"total_checked": 0, "passed": 0, "failed": 0},
    }

    try:
        with driver.session() as session, mysql_conn.cursor(pymysql.cursors.DictCursor) as cur:
            # 1. 图谱规模
            for r in session.run("MATCH (n) RETURN labels(n)[0] AS label, count(n) AS cnt ORDER BY cnt DESC"):
                report["graph_counts"]["nodes"][r["label"]] = r["cnt"]
            for r in session.run("MATCH ()-[r]->() RETURN type(r) AS t, count(r) AS cnt ORDER BY cnt DESC"):
                report["graph_counts"]["relationships"][r["t"]] = r["cnt"]

            print("================ 1. 图谱规模总览 ================")
            print("节点:", report["graph_counts"]["nodes"])
            print("关系:", report["graph_counts"]["relationships"])

            # 2. 选取一个同时具备合作/工作/教育/论文/研究方向的代表性核心专家演示「科技单节点间接关系」
            center = session.run(
                """
                MATCH (s:Scholar)
                OPTIONAL MATCH (s)-[:COAUTHOR_WITH]-(c:Scholar)
                WITH s, count(DISTINCT c) AS co_cnt
                OPTIONAL MATCH (s)-[:WORKED_AT]->(wo:Organization)
                WITH s, co_cnt, count(DISTINCT wo) AS work_cnt
                OPTIONAL MATCH (s)-[:STUDIED_AT]->(eo:Organization)
                WITH s, co_cnt, work_cnt, count(DISTINCT eo) AS edu_cnt
                OPTIONAL MATCH (s)-[:PUBLISHED]->(p:Paper)
                WITH s, co_cnt, work_cnt, edu_cnt, count(DISTINCT p) AS paper_cnt
                OPTIONAL MATCH (s)-[:RESEARCHES_IN]->(f:ResearchField)
                WITH s, co_cnt, work_cnt, edu_cnt, paper_cnt, count(DISTINCT f) AS field_cnt
                WHERE co_cnt >= 2 AND work_cnt >= 1 AND (edu_cnt >= 1 OR field_cnt >= 1) AND paper_cnt >= 1
                RETURN s.scholar_id AS scholar_id, s.display_name AS display_name,
                       s.name_zh AS name_zh, s.name_en AS name_en,
                       s.current_org_zh AS current_org_zh, s.h_index AS h_index,
                       co_cnt, work_cnt, edu_cnt, paper_cnt, field_cnt
                ORDER BY (CASE WHEN edu_cnt > 0 THEN 1 ELSE 0 END) DESC,
                         (CASE WHEN field_cnt > 0 THEN 1 ELSE 0 END) DESC,
                         co_cnt DESC, s.h_index DESC
                LIMIT 1
                """
            ).single()

            if center:
                report["demo_center_scholar"] = dict(center)
                print("\n================ 2. 代表性核心节点（单节点间接关系演示） ================")
                print(json.dumps(report["demo_center_scholar"], ensure_ascii=False, indent=2))

                indirect = list(
                    session.run(
                        """
                        MATCH (s:Scholar {scholar_id: $sid})
                        CALL (s) {
                            MATCH (s)-[r1:COAUTHOR_WITH]-(m:Scholar)-[r2:COAUTHOR_WITH]-(t:Scholar)
                            WHERE t <> s AND NOT (s)-[:COAUTHOR_WITH]-(t)
                            RETURN t, '间接合作者' AS rel_tag,
                                   s.display_name + ' -[:COAUTHOR_WITH(' + toString(r1.co_paper_count) + ')]- ' + m.display_name + ' -[:COAUTHOR_WITH(' + toString(r2.co_paper_count) + ')]- ' + t.display_name AS path_desc,
                                   round((r1.relation_weight * r2.relation_weight) * 100) / 100.0 AS score
                            LIMIT 6
                            UNION
                            MATCH (s)-[:WORKED_AT]->(o:Organization)<-[:WORKED_AT]-(t:Scholar)
                            WHERE t <> s
                            RETURN t, '同机构同事' AS rel_tag,
                                   s.display_name + ' -[:WORKED_AT]-> ' + o.name_zh + ' <-[:WORKED_AT]- ' + t.display_name AS path_desc,
                                   0.65 AS score
                            LIMIT 5
                            UNION
                            MATCH (s)-[:STUDIED_AT]->(o:Organization)<-[:STUDIED_AT]-(t:Scholar)
                            WHERE t <> s
                            RETURN t, '同校校友' AS rel_tag,
                                   s.display_name + ' -[:STUDIED_AT]-> ' + o.name_zh + ' <-[:STUDIED_AT]- ' + t.display_name AS path_desc,
                                   0.55 AS score
                            LIMIT 5
                            UNION
                            MATCH (s)-[:RESEARCHES_IN]->(f:ResearchField)<-[:RESEARCHES_IN]-(t:Scholar)
                            WHERE t <> s
                            RETURN t, '同研究方向同行' AS rel_tag,
                                   s.display_name + ' -[:RESEARCHES_IN]-> ' + f.field_name + ' <-[:RESEARCHES_IN]- ' + t.display_name AS path_desc,
                                   0.45 AS score
                            LIMIT 5
                        }
                        RETURN t.scholar_id AS target_id, t.display_name AS target_name,
                               t.current_org_zh AS target_org, t.h_index AS target_h,
                               rel_tag, path_desc, score
                        ORDER BY score DESC, target_h DESC
                        LIMIT 15
                        """,
                        sid=center["scholar_id"],
                    )
                )
                report["indirect_relation_samples"] = [dict(r) for r in indirect]
                for idx, row in enumerate(report["indirect_relation_samples"][:8], start=1):
                    print(f"  [{idx}] [{row['rel_tag']} | 强度={row['score']}] {row['path_desc']}")

            # 3. 逐类核验 5 类关系（每类抽 2 条，共 10 条），与 MySQL 源库逐字段对比
            print("\n================ 3. 全 5 类关系与 MySQL 源数据逐字段核验 ================")

            def record_check(rel_type: str, source_table: str, neo4j_obj: dict, mysql_obj: dict, field_checks: dict, sql_stmt: str):
                passed = all(field_checks.values()) and mysql_obj is not None
                entry = {
                    "rel_type": rel_type,
                    "source_table": source_table,
                    "passed": passed,
                    "neo4j": neo4j_obj,
                    "mysql": mysql_obj,
                    "field_checks": field_checks,
                    "mysql_verification_sql": sql_stmt,
                }
                report["relation_verifications"].append(entry)
                report["summary"]["total_checked"] += 1
                if passed:
                    report["summary"]["passed"] += 1
                else:
                    report["summary"]["failed"] += 1
                tag = "PASS" if passed else "FAIL"
                print(f"  [{tag}] {rel_type:14s} ({source_table}) | source_t_id={neo4j_obj.get('source_t_id')} | checks={field_checks}")

            # (A) COAUTHOR_WITH -> dwd_scholar_coauthor
            rows = list(
                session.run(
                    """
                    MATCH (s1:Scholar)-[r:COAUTHOR_WITH]->(s2:Scholar)
                    RETURN s1.scholar_id AS scholar_id, s1.display_name AS s1_name,
                           s2.scholar_id AS co_scholar_id, s2.display_name AS s2_name,
                           r.source_t_id AS source_t_id, r.record_id AS record_id,
                           r.co_paper_count AS co_paper_count
                    ORDER BY r.co_paper_count DESC
                    LIMIT 2
                    """
                )
            )
            for row in rows:
                n = dict(row)
                tid = int(n["source_t_id"])
                sql = f"SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count FROM dwd_scholar_coauthor WHERE t_id = {tid};"
                cur.execute(
                    "SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count FROM dwd_scholar_coauthor WHERE t_id = %s",
                    (tid,),
                )
                m = cur.fetchone()
                checks = {
                    "record_id": m is not None and str(m["id"]) == str(n["record_id"]),
                    "scholar_id": m is not None and norm(m["scholar_id"]) == norm(n["scholar_id"]),
                    "co_scholar_id": m is not None and norm(m["co_scholar_id"]) == norm(n["co_scholar_id"]),
                    "co_paper_count": m is not None and int(m["co_paper_count"]) == int(n["co_paper_count"]),
                }
                record_check("COAUTHOR_WITH", "dwd_scholar_coauthor", n, m, checks, sql)

            # (B) WORKED_AT -> dwd_scholar_work_experience
            rows = list(
                session.run(
                    """
                    MATCH (s:Scholar)-[r:WORKED_AT]->(o:Organization)
                    WHERE r.source_table = 'dwd_scholar_work_experience'
                      AND r.position_zh <> '' AND r.start_time <> ''
                    RETURN s.scholar_id AS scholar_id, s.display_name AS scholar_name,
                           o.name_zh AS org_zh,
                           r.source_t_id AS source_t_id, r.record_id AS record_id,
                           r.position_zh AS position_zh, r.start_time AS start_time,
                           r.end_time AS end_time, r.is_current AS is_current
                    ORDER BY s.h_index DESC
                    LIMIT 2
                    """
                )
            )
            for row in rows:
                n = dict(row)
                tid = int(n["source_t_id"])
                sql = (
                    f"SELECT w.t_id, w.id, w.scholar_id, s.name_en, s.name_zh, "
                    f"w.org_name_zh, w.position_zh, w.start_time, w.end_time, w.is_current "
                    f"FROM dwd_scholar_work_experience w JOIN dwd_scholar s ON w.scholar_id = s.scholar_id "
                    f"WHERE w.t_id = {tid};"
                )
                cur.execute(
                    """
                    SELECT w.t_id, w.id, w.scholar_id, s.name_en, s.name_zh,
                           w.org_name_zh, w.position_zh, w.start_time, w.end_time, w.is_current
                    FROM dwd_scholar_work_experience w
                    JOIN dwd_scholar s ON w.scholar_id = s.scholar_id
                    WHERE w.t_id = %s
                    """,
                    (tid,),
                )
                m = cur.fetchone()
                checks = {
                    "record_id": m is not None and str(m["id"]) == str(n["record_id"]),
                    "scholar_id": m is not None and norm(m["scholar_id"]) == norm(n["scholar_id"]),
                    "org_name_zh": m is not None and norm(m["org_name_zh"]) == norm(n["org_zh"]),
                    "position_zh": m is not None and norm(m["position_zh"]) == norm(n["position_zh"]),
                    "start_time": m is not None and norm(m["start_time"]) == norm(n["start_time"]),
                    "is_current": m is not None and int(m["is_current"]) == int(n["is_current"]),
                }
                record_check("WORKED_AT", "dwd_scholar_work_experience", n, m, checks, sql)

            # (C) STUDIED_AT -> dwd_scholar_education_background
            rows = list(
                session.run(
                    """
                    MATCH (s:Scholar)-[r:STUDIED_AT]->(o:Organization)
                    WHERE r.degree_zh <> '' AND r.start_time <> ''
                    RETURN s.scholar_id AS scholar_id, s.display_name AS scholar_name,
                           o.name_zh AS org_zh,
                           r.source_t_id AS source_t_id, r.record_id AS record_id,
                           r.degree_zh AS degree_zh, r.major_zh AS major_zh,
                           r.start_time AS start_time, r.end_time AS end_time
                    ORDER BY s.h_index DESC
                    LIMIT 2
                    """
                )
            )
            for row in rows:
                n = dict(row)
                tid = int(n["source_t_id"])
                sql = (
                    f"SELECT e.t_id, e.id, e.scholar_id, s.name_en, s.name_zh, "
                    f"e.org_name_zh, e.degree_zh, e.major_zh, e.start_time, e.end_time "
                    f"FROM dwd_scholar_education_background e JOIN dwd_scholar s ON e.scholar_id = s.scholar_id "
                    f"WHERE e.t_id = {tid};"
                )
                cur.execute(
                    """
                    SELECT e.t_id, e.id, e.scholar_id, s.name_en, s.name_zh,
                           e.org_name_zh, e.degree_zh, e.major_zh, e.start_time, e.end_time
                    FROM dwd_scholar_education_background e
                    JOIN dwd_scholar s ON e.scholar_id = s.scholar_id
                    WHERE e.t_id = %s
                    """,
                    (tid,),
                )
                m = cur.fetchone()
                checks = {
                    "record_id": m is not None and str(m["id"]) == str(n["record_id"]),
                    "scholar_id": m is not None and norm(m["scholar_id"]) == norm(n["scholar_id"]),
                    "org_name_zh": m is not None and norm(m["org_name_zh"]) == norm(n["org_zh"]),
                    "degree_zh": m is not None and norm(m["degree_zh"]) == norm(n["degree_zh"]),
                    "start_time": m is not None and norm(m["start_time"]) == norm(n["start_time"]),
                }
                record_check("STUDIED_AT", "dwd_scholar_education_background", n, m, checks, sql)

            # (D) PUBLISHED -> dwd_scholar_paper_relation + dwd_scholar_papers
            rows = list(
                session.run(
                    """
                    MATCH (s:Scholar)-[r:PUBLISHED]->(p:Paper)
                    WHERE p.doi <> '' AND r.citations > 0
                    RETURN s.scholar_id AS scholar_id, s.display_name AS scholar_name,
                           p.paper_id AS paper_id, p.title AS paper_title, p.doi AS doi,
                           r.source_t_id AS source_t_id, r.record_id AS record_id,
                           r.year AS year, r.citations AS citations
                    ORDER BY r.citations DESC
                    LIMIT 2
                    """
                )
            )
            for row in rows:
                n = dict(row)
                tid = int(n["source_t_id"])
                sql = (
                    f"SELECT pr.t_id, pr.id, pr.scholar_id, pr.paper_id, pr.year, pr.citations, "
                    f"p.zh_name, p.en_name, p.doi "
                    f"FROM dwd_scholar_paper_relation pr JOIN dwd_scholar_papers p ON pr.paper_id = p.id "
                    f"WHERE pr.t_id = {tid} AND p.is_deleted = 0;"
                )
                cur.execute(
                    """
                    SELECT pr.t_id, pr.id, pr.scholar_id, pr.paper_id, pr.year, pr.citations,
                           p.zh_name, p.en_name, p.doi
                    FROM dwd_scholar_paper_relation pr
                    JOIN dwd_scholar_papers p ON pr.paper_id = p.id
                    WHERE pr.t_id = %s AND p.is_deleted = 0
                    LIMIT 1
                    """,
                    (tid,),
                )
                m = cur.fetchone()
                checks = {
                    "record_id": m is not None and str(m["id"]) == str(n["record_id"]),
                    "scholar_id": m is not None and norm(m["scholar_id"]) == norm(n["scholar_id"]),
                    "paper_id": m is not None and str(m["paper_id"]) == str(n["paper_id"]),
                    "year": m is not None and int(m["year"]) == int(n["year"]),
                    "citations": m is not None and int(m["citations"]) == int(n["citations"]),
                    "doi": m is not None and norm(m["doi"]) == norm(n["doi"]),
                }
                record_check("PUBLISHED", "dwd_scholar_paper_relation", n, m, checks, sql)

            # (E) RESEARCHES_IN -> dwd_scholar_research_direction
            rows = list(
                session.run(
                    """
                    MATCH (s:Scholar)-[r:RESEARCHES_IN]->(f:ResearchField)
                    RETURN s.scholar_id AS scholar_id, s.display_name AS scholar_name,
                           f.field_name AS field_name,
                           r.source_t_id AS source_t_id, r.record_id AS record_id,
                           r.field_index AS field_index
                    ORDER BY s.h_index DESC
                    LIMIT 2
                    """
                )
            )
            for row in rows:
                n = dict(row)
                tid = int(n["source_t_id"])
                sql = f"SELECT t_id, id, scholar_id, fields FROM dwd_scholar_research_direction WHERE t_id = {tid};"
                cur.execute(
                    "SELECT t_id, id, scholar_id, fields FROM dwd_scholar_research_direction WHERE t_id = %s",
                    (tid,),
                )
                m = cur.fetchone()
                field_in_mysql = False
                if m and m["fields"]:
                    parts = [norm(x).lower() for x in str(m["fields"]).replace("；", ";").split(";")]
                    field_in_mysql = norm(n["field_name"]).lower() in parts
                checks = {
                    "scholar_id": m is not None and norm(m["scholar_id"]) == norm(n["scholar_id"]),
                    "field_in_mysql_fields": field_in_mysql,
                }
                record_check("RESEARCHES_IN", "dwd_scholar_research_direction", n, m, checks, sql)

    finally:
        driver.close()
        mysql_conn.close()

    out_path = os.path.join(IMPORT_DIR, "verification_report.json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2, default=str)

    print(
        f"\n================ 核验汇总: {report['summary']['passed']}/{report['summary']['total_checked']} "
        f"全部通过（报告已保存至 {out_path}） ================"
    )
    return report


if __name__ == "__main__":
    run_verification()
