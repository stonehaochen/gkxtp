# -*- coding: utf-8 -*-
"""业务二「科技单节点间接关系」: export/ CSV -> Neo4j 导入与校验脚本

用法(在 etl/ 目录下):
    pip install neo4j
    python import_graph.py                          # 导入 + 校验
    python import_graph.py --reset                  # 先清空库再导入
    python import_graph.py --verify-only            # 只做数量/闭合性校验

连接参数读环境变量(默认连本机容器):
    NEO4J_URI      默认 bolt://localhost:7687
    NEO4J_USER     默认 neo4j
    NEO4J_PASSWORD 默认 Gkxtp@2026

导入顺序(调优关键): 节点 -> 唯一性约束/索引 -> 等索引 ONLINE -> 边 -> 校验。
边的每一行都要 MATCH 两端节点, 索引必须先建好, 否则是全表扫描。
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
        env("NEO4J_URI", "bolt://localhost:7687"),
        auth=(env("NEO4J_USER", "neo4j"), env("NEO4J_PASSWORD", "Gkxtp@2026")))
    driver.verify_connectivity()

    scholars = load_csv("scholars.csv")
    orgs = load_csv("orgs.csv")
    fields = load_csv("fields.csv")
    coauthor = load_csv("coauthor_rel.csv")
    work_exp = load_csv("work_exp.csv")
    education = load_csv("education.csv")
    sfr = load_csv("scholar_field_rel.csv")

    expect_nodes = {"Scholar": len(scholars), "Org": len(orgs), "Field": len(fields)}
    expect_rels = {"COAUTHOR": len(coauthor), "WORKED_AT": len(work_exp),
                   "EDUCATED_AT": len(education), "HAS_FIELD": len(sfr)}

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
            CREATE (:Scholar {scholar_id:r.scholar_id, name_zh:r.name_zh, name_en:r.name_en,
              org_name_zh:r.org_name_zh, citation_nums:toInteger(r.citation_nums),
              h_index:toInteger(r.h_index), is_academician:r.is_academician='1',
              research_fields:split(r.research_fields,';')})""", scholars)
        print(f"Scholar nodes: {len(scholars)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r
            CREATE (:Org {name:r.name, name_en:r.name_en,
              province:r.province, city:r.city, org_type:r.org_type})""", orgs)
        print(f"Org nodes: {len(orgs)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r CREATE (:Field {name:r.name})""", fields)
        print(f"Field nodes: {len(fields)} ({t:.1f}s)")

        # 2. 约束 + 索引(边导入前必须 ONLINE)
        s.run("CREATE CONSTRAINT scholar_id IF NOT EXISTS "
              "FOR (x:Scholar) REQUIRE x.scholar_id IS UNIQUE").consume()
        s.run("CREATE CONSTRAINT org_name IF NOT EXISTS "
              "FOR (x:Org) REQUIRE x.name IS UNIQUE").consume()
        s.run("CREATE CONSTRAINT field_name IF NOT EXISTS "
              "FOR (x:Field) REQUIRE x.name IS UNIQUE").consume()
        t = wait_indexes_online(driver)
        print(f"indexes ONLINE ({t:.1f}s)")

        # 3. 边
        t = run_batches(s, """
            UNWIND $rows AS r
            MATCH (a:Scholar {scholar_id:r.scholar_id})
            MATCH (b:Scholar {scholar_id:r.co_scholar_id})
            CREATE (a)-[:COAUTHOR {co_paper_count:toInteger(r.co_paper_count)}]->(b)""", coauthor)
        print(f"COAUTHOR edges: {len(coauthor)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r
            MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (o:Org {name:r.org_name})
            CREATE (a)-[:WORKED_AT {start_time:r.start_time, end_time:r.end_time,
              is_current:r.is_current='1', position_zh:r.position_zh,
              department_zh:r.department_zh}]->(o)""", work_exp)
        print(f"WORKED_AT edges: {len(work_exp)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r
            MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (o:Org {name:r.org_name})
            CREATE (a)-[:EDUCATED_AT {start_time:r.start_time, end_time:r.end_time,
              degree_zh:r.degree_zh, major_zh:r.major_zh,
              department_zh:r.department_zh}]->(o)""", education)
        print(f"EDUCATED_AT edges: {len(education)} ({t:.1f}s)")

        t = run_batches(s, """
            UNWIND $rows AS r
            MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (x:Field {name:r.field})
            CREATE (a)-[:HAS_FIELD]->(x)""", sfr)
        print(f"HAS_FIELD edges: {len(sfr)} ({t:.1f}s)")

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

    # 业务查询抽测: 任一院士的二跳间接关联(有合作边的学者才跑得出结果)
    sample = s.run("MATCH (x:Scholar)-[:COAUTHOR]-() RETURN x.scholar_id AS scholar_id LIMIT 1").single()
    if sample:
        t = time.time()
        recs = s.run("""
            MATCH (a:Scholar {scholar_id:$sid})-[c1:COAUTHOR]-(m)-[c2:COAUTHOR]-(b:Scholar)
            WHERE b <> a AND NOT (a)--(b)
            RETURN b.name_en AS name, c1.co_paper_count + c2.co_paper_count AS strength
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
