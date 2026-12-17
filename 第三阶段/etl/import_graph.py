# -*- coding: utf-8 -*-
"""业务二「科技单节点间接关系」: export/ CSV -> Neo4j 导入与校验脚本

用法(在 etl/ 目录下):
    pip install neo4j
    python import_graph.py                          # 导入 + 校验
    python import_graph.py --reset                  # 先清空库再导入
    python import_graph.py --verify-only            # 只做数量/闭合性校验

连接参数读环境变量(默认连本机容器):
    NEO4J_URI      默认 bolt://localhost:7688
    NEO4J_USER     默认 neo4j
    NEO4J_PASSWORD 默认 Gkxtp@2026

导入顺序(调优关键): 节点 -> 唯一性约束/索引 -> 等索引 ONLINE -> 边 -> 校验。
边的每一行都要 MATCH 两端节点, 索引必须先建好, 否则是全表扫描。
CSV 列结构与 extract_csv.py 的产出一致（9 个文件）。
"""
import argparse
import csv
import os
import sys
import time

from neo4j import GraphDatabase

CSV_DIR = "export"
BATCH = 1000  # UNWIND 每批行数


def env(k, d):
    return os.environ.get(k, d)


def load_csv(name):
    path = os.path.join(CSV_DIR, name)
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def chunks(seq, size=BATCH):
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def run_batches(session, cypher, rows):
    t0 = time.time()
    for ch in chunks(rows):
        session.execute_write(lambda tx, c=ch: tx.run(cypher, rows=c).consume())
    return time.time() - t0


def wait_indexes_online(driver, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        with driver.session() as s:
            states = [r["state"] for r in s.run("SHOW INDEXES YIELD state")]
        if states and all(x == "ONLINE" for x in states):
            return time.time() - t0
        time.sleep(2)
    raise TimeoutError("indexes not ONLINE in %ss" % timeout)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="导入前清空整个库")
    ap.add_argument("--verify-only", action="store_true", help="只校验不导入")
    args = ap.parse_args()

    driver = GraphDatabase.driver(
        env("NEO4J_URI", "bolt://localhost:7688"),
        auth=(env("NEO4J_USER", "neo4j"), env("NEO4J_PASSWORD", "Gkxtp@2026")))
    driver.verify_connectivity()

    scholars = load_csv("scholars.csv")
    orgs = load_csv("organizations.csv")
    fields = load_csv("research_fields.csv")
    coauthor = load_csv("coauthor_with.csv")
    work_exp = load_csv("worked_at.csv")
    education = load_csv("studied_at.csv")
    sfr = load_csv("researches_in.csv")
    papers_path = os.path.join(CSV_DIR, "papers.csv")
    published_path = os.path.join(CSV_DIR, "published.csv")
    papers = load_csv("papers.csv") if os.path.exists(papers_path) else []
    published = load_csv("published.csv") if os.path.exists(published_path) else []

    expect_nodes = {"Scholar": len(scholars), "Organization": len(orgs), "ResearchField": len(fields)}
    expect_rels = {"COAUTHOR_WITH": len(coauthor), "WORKED_AT": len(work_exp),
                   "STUDIED_AT": len(education), "RESEARCHES_IN": len(sfr)}
    if papers:
        expect_nodes["Paper"] = len(papers)
        expect_rels["PUBLISHED"] = len(published)

    with driver.session() as s:
        if args.verify_only:
            check(s, expect_nodes, expect_rels)
            return finish(driver)

        if args.reset:
            t = time.time()
            s.run("MATCH (n) DETACH DELETE n").consume()
            print(f"reset: cleared db ({time.time()-t:.1f}s)")

        # 1. 节点
        t = run_batches(s, """
            UNWIND $rows AS r
            CREATE (:Scholar {scholar_id:r.scholar_id,
              name:coalesce(nullif(r.name_zh,''), nullif(r.name_en,''), r.scholar_id),
              display_name:r.display_name, name_zh:r.name_zh, name_en:r.name_en,
              region:r.region, current_org_zh:r.current_org_zh, current_org_en:r.current_org_en,
              department_zh:r.department_zh, orc_id:r.orc_id,
              paper_nums:toInteger(r.paper_nums), citation_nums:toInteger(r.citation_nums),
              reference_nums:toInteger(r.reference_nums), h_index:toInteger(r.h_index),
              is_academician:r.is_academician='1'})""", scholars)
        print(f"Scholar nodes: {len(scholars)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r
            CREATE (:Organization {org_key:r.org_key, name_zh:r.name_zh, name_en:r.name_en,
              org_type:r.org_type, country_or_province:r.country_or_province, city:r.city,
              school_nature:r.school_nature, est_year:r.est_year})""", orgs)
        print(f"Organization nodes: {len(orgs)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r CREATE (:ResearchField {field_key:r.field_key,
              field_name:r.field_name})""", fields)
        print(f"ResearchField nodes: {len(fields)} ({t:.1f}s)")

        if papers:
            t = run_batches(s, """
                UNWIND $rows AS r
                CREATE (:Paper {paper_id:r.paper_id, title:r.title, zh_name:r.zh_name,
                  en_name:r.en_name, authors:r.authors, doi:r.doi,
                  publication_en_name:r.publication_en_name,
                  cover_date_start:r.cover_date_start})""", papers)
            print(f"Paper nodes: {len(papers)} ({t:.1f}s)")

        # 2. 约束 + 索引(边导入前必须 ONLINE)
        s.run("CREATE CONSTRAINT scholar_id IF NOT EXISTS "
              "FOR (x:Scholar) REQUIRE x.scholar_id IS UNIQUE").consume()
        s.run("CREATE CONSTRAINT org_key IF NOT EXISTS "
              "FOR (x:Organization) REQUIRE x.org_key IS UNIQUE").consume()
        s.run("CREATE CONSTRAINT field_key IF NOT EXISTS "
              "FOR (x:ResearchField) REQUIRE x.field_key IS UNIQUE").consume()
        if papers:
            s.run("CREATE CONSTRAINT paper_id IF NOT EXISTS "
                  "FOR (x:Paper) REQUIRE x.paper_id IS UNIQUE").consume()
        t = wait_indexes_online(driver)
        print(f"indexes ONLINE ({t:.1f}s)")

        # 3. 边
        t = run_batches(s, """
            UNWIND $rows AS r
            MATCH (a:Scholar {scholar_id:r.scholar_id})
            MATCH (b:Scholar {scholar_id:r.co_scholar_id})
            CREATE (a)-[:COAUTHOR_WITH {co_paper_count:toInteger(r.co_paper_count),
              relation_weight:toFloat(r.relation_weight)}]->(b)""", coauthor)
        print(f"COAUTHOR_WITH edges: {len(coauthor)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r
            MATCH (a:Scholar {scholar_id:r.scholar_id})
            MATCH (o:Organization {org_key:r.org_key})
            CREATE (a)-[:WORKED_AT {seq_no:toInteger(r.seq_no), start_time:r.start_time,
              end_time:r.end_time, is_current:toInteger(r.is_current)=1,
              department_zh:r.department_zh, position_zh:r.position_zh}]->(o)""", work_exp)
        print(f"WORKED_AT edges: {len(work_exp)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r
            MATCH (a:Scholar {scholar_id:r.scholar_id})
            MATCH (o:Organization {org_key:r.org_key})
            CREATE (a)-[:STUDIED_AT {seq_no:toInteger(r.seq_no), start_time:r.start_time,
              end_time:r.end_time, is_current:toInteger(r.is_current)=1,
              degree_zh:r.degree_zh, major_zh:r.major_zh,
              department_zh:r.department_zh}]->(o)""", education)
        print(f"STUDIED_AT edges: {len(education)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r
            MATCH (a:Scholar {scholar_id:r.scholar_id})
            MATCH (x:ResearchField {field_key:r.field_key})
            CREATE (a)-[:RESEARCHES_IN {field_index:toInteger(r.field_index)}]->(x)""", sfr)
        print(f"RESEARCHES_IN edges: {len(sfr)} ({t:.1f}s)")

        if papers:
            t = run_batches(s, """
                UNWIND $rows AS r
                MATCH (a:Scholar {scholar_id:r.scholar_id})
                MATCH (p:Paper {paper_id:r.paper_id})
                CREATE (a)-[:PUBLISHED {year:toInteger(r.year), citations:toInteger(r.citations),
                  publish_time:r.publish_time}]->(p)""", published)
            print(f"PUBLISHED edges: {len(published)} ({t:.1f}s)")

        check(s, expect_nodes, expect_rels)
    return finish(driver)


def check(s, expect_nodes, expect_rels):
    print("\n===== 校验 =====")
    ok = True
    for label, want in expect_nodes.items():
        got = s.run(f"MATCH (n:{label}) RETURN count(n) AS c").single()["c"]
        good = got == want
        ok &= good
        print(f"{'OK' if good else 'FAIL'}  :{label}  db={got}  csv={want}")

    for rel, want in expect_rels.items():
        got = s.run(f"MATCH ()-[r:{rel}]->() RETURN count(r) AS c").single()["c"]
        good = got == want
        ok &= good
        print(f"{'OK' if good else 'FAIL'}  :{rel}  db={got}  csv={want}")

    dangling = s.run("MATCH (a)-[r]->(b) WHERE a IS NULL OR b IS NULL "
                     "RETURN count(r) AS c").single()["c"]
    ok &= dangling == 0
    print(f"{'OK' if dangling == 0 else 'FAIL'}  悬空边  db={dangling}  期望=0")

    seeds = s.run("MATCH (x:Scholar {is_academician:true}) RETURN count(x) AS c").single()["c"]
    print(f"info  院士种子节点: {seeds}")

    # 业务查询抽测: 任一学者的二跳间接关联(有合作边的学者才跑得出结果)
    sample = s.run("MATCH (x:Scholar)-[:COAUTHOR_WITH]-() RETURN x.scholar_id AS scholar_id LIMIT 1").single()
    if sample:
        t = time.time()
        recs = s.run("""
            MATCH (a:Scholar {scholar_id:$sid})-[c1:COAUTHOR_WITH]-(m)-[c2:COAUTHOR_WITH]-(b:Scholar)
            WHERE b <> a AND NOT (a)--(b)
            RETURN b.display_name AS name, c1.co_paper_count + c2.co_paper_count AS strength
            ORDER BY strength DESC LIMIT 10""", sid=sample["scholar_id"]).data()
        print(f"info  二跳间接关联抽测({sample['scholar_id']}): {len(recs)} 条, {time.time()-t:.2f}s")
        for r in recs[:3]:
            print(f"      {r['name']}  strength={r['strength']}")

    print("\nRESULT:", "ALL PASS" if ok else "HAS FAILURES")
    return ok


def finish(driver):
    driver.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
