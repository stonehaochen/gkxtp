"""
第三阶段（第一阶段任务）：科技单节点间接关系 — Neo4j 5.26 批量导入脚本

从 ../import/*.csv 读取清洗后的 4 类实体与 5 类关系 CSV，执行：
  1. 清空目标库（可选，默认 CLEAR_BEFORE_IMPORT=1 保证幂等干净重建）
  2. 创建 4 个唯一性约束与 5 个高频查询索引
  3. 按 1,000 条/批 UNWIND 参数化批量导入全部节点与关系
  4. 输出最终图谱规模核对统计
"""

import csv
import os
import time
from datetime import datetime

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
CLEAR_BEFORE_IMPORT = os.environ.get("CLEAR_BEFORE_IMPORT", "1") == "1"
BATCH_SIZE = 1000


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def read_csv(filename: str) -> list[dict]:
    path = os.path.join(IMPORT_DIR, filename)
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def to_int(val, default: int = 0) -> int:
    try:
        return int(val)
    except (ValueError, TypeError):
        return default


def to_float(val, default: float = 0.0) -> float:
    try:
        return float(val)
    except (ValueError, TypeError):
        return default


def run_batches(session, cypher: str, rows: list[dict], label: str) -> None:
    total = len(rows)
    if total == 0:
        log(f"  {label}: 0 条（跳过）")
        return
    for i in range(0, total, BATCH_SIZE):
        batch = rows[i : i + BATCH_SIZE]
        session.run(cypher, rows=batch).consume()
    log(f"  {label}: 导入完成 ({total} 条)")


def main():
    t0 = time.time()
    log(f"连接 Neo4j: {NEO4J_URI} ...")
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    driver.verify_connectivity()

    try:
        with driver.session() as session:
            if CLEAR_BEFORE_IMPORT:
                log("清空现有图谱数据（分批删除）...")
                while True:
                    res = session.run(
                        "MATCH (n) WITH n LIMIT 10000 DETACH DELETE n RETURN count(*) AS deleted"
                    ).single()
                    if not res or res["deleted"] == 0:
                        break

            log("创建 4 个唯一性约束与 5 个高频查询索引...")
            schema_stmts = [
                "CREATE CONSTRAINT scholar_id_unique IF NOT EXISTS FOR (s:Scholar) REQUIRE s.scholar_id IS UNIQUE",
                "CREATE CONSTRAINT org_key_unique IF NOT EXISTS FOR (o:Organization) REQUIRE o.org_key IS UNIQUE",
                "CREATE CONSTRAINT paper_id_unique IF NOT EXISTS FOR (p:Paper) REQUIRE p.paper_id IS UNIQUE",
                "CREATE CONSTRAINT field_key_unique IF NOT EXISTS FOR (f:ResearchField) REQUIRE f.field_key IS UNIQUE",
                "CREATE INDEX scholar_name_zh_idx IF NOT EXISTS FOR (s:Scholar) ON (s.name_zh)",
                "CREATE INDEX scholar_name_en_idx IF NOT EXISTS FOR (s:Scholar) ON (s.name_en)",
                "CREATE INDEX scholar_h_index_idx IF NOT EXISTS FOR (s:Scholar) ON (s.h_index)",
                "CREATE INDEX org_name_zh_idx IF NOT EXISTS FOR (o:Organization) ON (o.name_zh)",
                "CREATE INDEX field_name_idx IF NOT EXISTS FOR (f:ResearchField) ON (f.field_name)",
            ]
            for stmt in schema_stmts:
                session.run(stmt).consume()
            session.run("CALL db.awaitIndexes(30)").consume()

            # 1. 导入 4 类实体节点
            log("Step 1/2: 导入 4 类实体节点...")
            scholars = read_csv("scholars.csv")
            for r in scholars:
                r["paper_nums"] = to_int(r["paper_nums"])
                r["citation_nums"] = to_int(r["citation_nums"])
                r["reference_nums"] = to_int(r["reference_nums"])
                r["h_index"] = to_int(r["h_index"])
                r["is_academician"] = to_int(r["is_academician"])
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MERGE (s:Scholar {scholar_id: row.scholar_id})
                SET s.source_t_id = row.source_t_id,
                    s.source_id = row.source_id,
                    s.name_en = row.name_en,
                    s.name_zh = row.name_zh,
                    s.display_name = row.display_name,
                    s.region = row.region,
                    s.current_org_zh = row.current_org_zh,
                    s.current_org_en = row.current_org_en,
                    s.department_zh = row.department_zh,
                    s.department_en = row.department_en,
                    s.orc_id = row.orc_id,
                    s.bio_zh = row.bio_zh,
                    s.paper_nums = row.paper_nums,
                    s.citation_nums = row.citation_nums,
                    s.reference_nums = row.reference_nums,
                    s.h_index = row.h_index,
                    s.is_academician = row.is_academician,
                    s.source_table = row.source_table
                """,
                scholars,
                "Scholar",
            )

            orgs = read_csv("organizations.csv")
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MERGE (o:Organization {org_key: row.org_key})
                SET o.name_zh = row.name_zh,
                    o.name_en = row.name_en,
                    o.org_type = row.org_type,
                    o.country_or_province = row.country_or_province,
                    o.city = row.city,
                    o.school_nature = row.school_nature,
                    o.est_year = row.est_year,
                    o.source_org_id = row.source_org_id,
                    o.enriched_from = row.enriched_from
                """,
                orgs,
                "Organization",
            )

            papers = read_csv("papers.csv")
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MERGE (p:Paper {paper_id: row.paper_id})
                SET p.source_t_id = row.source_t_id,
                    p.zh_name = row.zh_name,
                    p.en_name = row.en_name,
                    p.title = row.title,
                    p.authors = row.authors,
                    p.doi = row.doi,
                    p.publication_en_name = row.publication_en_name,
                    p.cover_date_start = row.cover_date_start,
                    p.paper_url = row.paper_url,
                    p.abstract_zh = row.abstract_zh,
                    p.source_table = row.source_table
                """,
                papers,
                "Paper",
            )

            fields = read_csv("research_fields.csv")
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MERGE (f:ResearchField {field_key: row.field_key})
                SET f.field_name = row.field_name,
                    f.source_table = row.source_table
                """,
                fields,
                "ResearchField",
            )

            # 2. 导入 5 类业务关系
            log("Step 2/2: 导入 5 类业务关系...")
            coauthors = read_csv("coauthor_with.csv")
            for r in coauthors:
                r["co_paper_count"] = to_int(r["co_paper_count"], 1)
                r["relation_weight"] = to_float(r["relation_weight"], 0.2835)
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MATCH (s1:Scholar {scholar_id: row.scholar_id})
                MATCH (s2:Scholar {scholar_id: row.co_scholar_id})
                MERGE (s1)-[r:COAUTHOR_WITH {record_id: row.record_id}]->(s2)
                SET r.source_t_id = row.source_t_id,
                    r.source_table = row.source_table,
                    r.co_paper_count = row.co_paper_count,
                    r.relation_weight = row.relation_weight
                """,
                coauthors,
                "COAUTHOR_WITH",
            )

            worked = read_csv("worked_at.csv")
            for r in worked:
                r["seq_no"] = to_int(r["seq_no"])
                r["is_current"] = to_int(r["is_current"])
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MATCH (s:Scholar {scholar_id: row.scholar_id})
                MATCH (o:Organization {org_key: row.org_key})
                MERGE (s)-[r:WORKED_AT {record_id: row.record_id, source_table: row.source_table}]->(o)
                SET r.source_t_id = row.source_t_id,
                    r.seq_no = row.seq_no,
                    r.start_time = row.start_time,
                    r.end_time = row.end_time,
                    r.is_current = row.is_current,
                    r.department_zh = row.department_zh,
                    r.department_en = row.department_en,
                    r.position_zh = row.position_zh,
                    r.position_en = row.position_en
                """,
                worked,
                "WORKED_AT",
            )

            studied = read_csv("studied_at.csv")
            for r in studied:
                r["seq_no"] = to_int(r["seq_no"])
                r["is_current"] = to_int(r["is_current"])
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MATCH (s:Scholar {scholar_id: row.scholar_id})
                MATCH (o:Organization {org_key: row.org_key})
                MERGE (s)-[r:STUDIED_AT {record_id: row.record_id}]->(o)
                SET r.source_t_id = row.source_t_id,
                    r.source_table = row.source_table,
                    r.seq_no = row.seq_no,
                    r.start_time = row.start_time,
                    r.end_time = row.end_time,
                    r.is_current = row.is_current,
                    r.department_zh = row.department_zh,
                    r.department_en = row.department_en,
                    r.degree_zh = row.degree_zh,
                    r.degree_en = row.degree_en,
                    r.major_zh = row.major_zh,
                    r.major_en = row.major_en
                """,
                studied,
                "STUDIED_AT",
            )

            published = read_csv("published.csv")
            for r in published:
                r["year"] = to_int(r["year"])
                r["citations"] = to_int(r["citations"])
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MATCH (s:Scholar {scholar_id: row.scholar_id})
                MATCH (p:Paper {paper_id: row.paper_id})
                MERGE (s)-[r:PUBLISHED {record_id: row.record_id}]->(p)
                SET r.source_t_id = row.source_t_id,
                    r.source_table = row.source_table,
                    r.paper_id = row.paper_id,
                    r.year = row.year,
                    r.citations = row.citations,
                    r.publish_time = row.publish_time,
                    r.publication_id = row.publication_id
                """,
                published,
                "PUBLISHED",
            )

            researches = read_csv("researches_in.csv")
            for r in researches:
                r["field_index"] = to_int(r["field_index"], 1)
            run_batches(
                session,
                """
                UNWIND $rows AS row
                MATCH (s:Scholar {scholar_id: row.scholar_id})
                MATCH (f:ResearchField {field_key: row.field_key})
                MERGE (s)-[r:RESEARCHES_IN {field_index: row.field_index, record_id: row.record_id}]->(f)
                SET r.source_t_id = row.source_t_id,
                    r.source_table = row.source_table
                """,
                researches,
                "RESEARCHES_IN",
            )

            # 3. 核对最终图谱统计
            log("核对 Neo4j 图谱实时统计:")
            node_stats = session.run(
                "MATCH (n) RETURN labels(n)[0] AS label, count(n) AS cnt ORDER BY cnt DESC"
            ).data()
            rel_stats = session.run(
                "MATCH ()-[r]->() RETURN type(r) AS rel_type, count(r) AS cnt ORDER BY cnt DESC"
            ).data()
            total_nodes = sum(x["cnt"] for x in node_stats)
            total_rels = sum(x["cnt"] for x in rel_stats)
            for x in node_stats:
                log(f"  [Node] {x['label']:15s}: {x['cnt']}")
            log(f"  [Node] TOTAL          : {total_nodes}")
            for x in rel_stats:
                log(f"  [Rel ] {x['rel_type']:15s}: {x['cnt']}")
            log(f"  [Rel ] TOTAL          : {total_rels}")
            log(f"导入全部完成，耗时 {round(time.time() - t0, 2)}s")
    finally:
        driver.close()


if __name__ == "__main__":
    main()
