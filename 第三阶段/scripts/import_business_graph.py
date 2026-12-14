"""
第三阶段：科技单节点间接关系 — Neo4j 5.26 全量业务图谱批量导入脚本

从 ../import/ 读取清洗后的 9 个 CSV（4 类实体 + 5 类关系），执行：
  1. 创建 4 类实体的唯一性约束（Unique Constraint）与高频检索索引；
  2. 清空当前第三阶段专用 Neo4j 实例的旧数据；
  3. 分批 UNWIND + MERGE 导入 4 类实体节点（Scholar / Organization / Paper / ResearchField）；
  4. 分批 UNWIND + CREATE 导入 5 类关系（COAUTHOR_WITH / WORKED_AT / STUDIED_AT / PUBLISHED / RESEARCHES_IN）；
  5. 输出导入后的 Neo4j 节点/关系汇总统计。
"""

import csv
import os
import time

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


def read_csv(filename: str) -> list[dict]:
    path = os.path.join(IMPORT_DIR, filename)
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def chunked(seq, size: int = 1000):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def wait_for_neo4j(driver, timeout: int = 120) -> None:
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            with driver.session() as session:
                session.run("RETURN 1").single()
                return
        except Exception as exc:
            last_err = exc
            time.sleep(2)
    raise RuntimeError(f"Neo4j 未在 {timeout}s 内就绪: {last_err}")


def batch_execute(session, query: str, rows: list[dict], batch_size: int = 1000) -> None:
    for batch in chunked(rows, batch_size):
        session.run(query, rows=batch)


def import_all(driver) -> None:
    t0 = time.time()
    scholars = read_csv("scholars.csv")
    orgs = read_csv("organizations.csv")
    papers = read_csv("papers.csv")
    fields = read_csv("research_fields.csv")

    coauthors = read_csv("coauthor_with.csv")
    works = read_csv("worked_at.csv")
    edus = read_csv("studied_at.csv")
    published = read_csv("published.csv")
    researches = read_csv("researches_in.csv")

    # 类型转换，保证数值属性在 Neo4j 中为整型/浮点型（便于排序、聚合与关联强度计算）
    for s in scholars:
        s["paper_nums"] = int(s["paper_nums"] or 0)
        s["citation_nums"] = int(s["citation_nums"] or 0)
        s["reference_nums"] = int(s["reference_nums"] or 0)
        s["h_index"] = int(s["h_index"] or 0)
        s["is_academician"] = int(s["is_academician"] or 0)

    for c in coauthors:
        c["co_paper_count"] = int(c["co_paper_count"] or 1)
        c["relation_weight"] = float(c["relation_weight"] or 0.5)

    for w in works:
        w["seq_no"] = int(w["seq_no"] or 0)
        w["is_current"] = int(w["is_current"] or 0)

    for e in edus:
        e["seq_no"] = int(e["seq_no"] or 0)
        e["is_current"] = int(e["is_current"] or 0)

    for p in published:
        p["year"] = int(p["year"] or 0)
        p["citations"] = int(p["citations"] or 0)

    for r in researches:
        r["field_index"] = int(r["field_index"] or 0)

    with driver.session() as session:
        print("[1/6] 创建实体唯一性约束与检索索引...")
        constraints_and_indexes = [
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
        for cypher in constraints_and_indexes:
            session.run(cypher)

        print("[2/6] 清空当前实例旧数据（分批删除避免大事务 OOM）...")
        while True:
            deleted = session.run(
                "MATCH (n) WITH n LIMIT 10000 DETACH DELETE n RETURN count(n) AS cnt"
            ).single()["cnt"]
            if deleted == 0:
                break

        print(
            f"[3/6] 批量导入 4 类实体节点: Scholar={len(scholars)}, Organization={len(orgs)}, "
            f"Paper={len(papers)}, ResearchField={len(fields)}..."
        )
        batch_execute(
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
        )

        batch_execute(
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
        )

        batch_execute(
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
        )

        batch_execute(
            session,
            """
            UNWIND $rows AS row
            MERGE (f:ResearchField {field_key: row.field_key})
            SET f.field_name = row.field_name,
                f.source_table = row.source_table
            """,
            fields,
        )

        print(
            f"[4/6] 批量导入 COAUTHOR_WITH ({len(coauthors)}) / WORKED_AT ({len(works)}) / "
            f"STUDIED_AT ({len(edus)})..."
        )
        batch_execute(
            session,
            """
            UNWIND $rows AS row
            MATCH (s1:Scholar {scholar_id: row.scholar_id})
            MATCH (s2:Scholar {scholar_id: row.co_scholar_id})
            CREATE (s1)-[:COAUTHOR_WITH {
                record_id: row.record_id,
                source_t_id: row.source_t_id,
                source_table: row.source_table,
                co_paper_count: row.co_paper_count,
                relation_weight: row.relation_weight
            }]->(s2)
            """,
            coauthors,
        )

        batch_execute(
            session,
            """
            UNWIND $rows AS row
            MATCH (s:Scholar {scholar_id: row.scholar_id})
            MATCH (o:Organization {org_key: row.org_key})
            CREATE (s)-[:WORKED_AT {
                record_id: row.record_id,
                source_t_id: row.source_t_id,
                source_table: row.source_table,
                seq_no: row.seq_no,
                start_time: row.start_time,
                end_time: row.end_time,
                is_current: row.is_current,
                department_zh: row.department_zh,
                department_en: row.department_en,
                position_zh: row.position_zh,
                position_en: row.position_en
            }]->(o)
            """,
            works,
        )

        batch_execute(
            session,
            """
            UNWIND $rows AS row
            MATCH (s:Scholar {scholar_id: row.scholar_id})
            MATCH (o:Organization {org_key: row.org_key})
            CREATE (s)-[:STUDIED_AT {
                record_id: row.record_id,
                source_t_id: row.source_t_id,
                source_table: row.source_table,
                seq_no: row.seq_no,
                start_time: row.start_time,
                end_time: row.end_time,
                is_current: row.is_current,
                department_zh: row.department_zh,
                department_en: row.department_en,
                degree_zh: row.degree_zh,
                degree_en: row.degree_en,
                major_zh: row.major_zh,
                major_en: row.major_en
            }]->(o)
            """,
            edus,
        )

        print(f"[5/6] 批量导入 PUBLISHED ({len(published)}) / RESEARCHES_IN ({len(researches)})...")
        batch_execute(
            session,
            """
            UNWIND $rows AS row
            MATCH (s:Scholar {scholar_id: row.scholar_id})
            MATCH (p:Paper {paper_id: row.paper_id})
            CREATE (s)-[:PUBLISHED {
                record_id: row.record_id,
                source_t_id: row.source_t_id,
                source_table: row.source_table,
                paper_id: row.paper_id,
                year: row.year,
                citations: row.citations,
                publish_time: row.publish_time,
                publication_id: row.publication_id
            }]->(p)
            """,
            published,
        )

        batch_execute(
            session,
            """
            UNWIND $rows AS row
            MATCH (s:Scholar {scholar_id: row.scholar_id})
            MATCH (f:ResearchField {field_key: row.field_key})
            CREATE (s)-[:RESEARCHES_IN {
                record_id: row.record_id,
                source_t_id: row.source_t_id,
                source_table: row.source_table,
                field_index: row.field_index
            }]->(f)
            """,
            researches,
        )

        print("[6/6] 统计 Neo4j 图谱导入结果...")
        node_stats = list(
            session.run("MATCH (n) RETURN labels(n)[0] AS label, count(n) AS cnt ORDER BY cnt DESC")
        )
        rel_stats = list(
            session.run("MATCH ()-[r]->() RETURN type(r) AS rel_type, count(r) AS cnt ORDER BY cnt DESC")
        )
        print(f"\n================ Neo4j 导入完成（耗时 {time.time() - t0:.1f}s）================")
        print("实体节点统计:")
        for r in node_stats:
            print(f"  - {r['label']:15s}: {r['cnt']}")
        print("关系边统计:")
        for r in rel_stats:
            print(f"  - {r['rel_type']:15s}: {r['cnt']}")


def main() -> None:
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    try:
        print(f"正在连接 Neo4j ({NEO4J_URI})...")
        wait_for_neo4j(driver)
        print("Neo4j 已就绪！")
        import_all(driver)
    finally:
        driver.close()


if __name__ == "__main__":
    main()
