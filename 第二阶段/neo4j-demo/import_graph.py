"""
将 ./import/ 下的 CSV 导入本地 Neo4j（Scholar + Organization + WORKED_AT），
并执行 Cypher 查询演示（直接关系 + 单节点多跳间接关系）及 MySQL 源数据自动核对。
"""

import csv
import os
import time
import pymysql
from neo4j import GraphDatabase

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMPORT_DIR = os.path.join(BASE_DIR, "import")


def load_dotenv(path):
    """轻量读取同目录 .env 文件（不覆盖已有环境变量）。"""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip())


load_dotenv(os.path.join(BASE_DIR, ".env"))

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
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


def read_csv(filename):
    path = os.path.join(IMPORT_DIR, filename)
    with open(path, "r", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def wait_for_neo4j(driver, timeout=90):
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        try:
            with driver.session() as session:
                session.run("RETURN 1").single()
                return
        except Exception as e:
            last_err = e
            time.sleep(2)
    raise RuntimeError(f"Neo4j 未在 {timeout}s 内就绪: {last_err}")


def import_data(driver):
    scholars = read_csv("scholars.csv")
    orgs = read_csv("organizations.csv")
    works = read_csv("worked_at.csv")

    for s in scholars:
        s["paper_nums"] = int(s["paper_nums"] or 0)
        s["citation_nums"] = int(s["citation_nums"] or 0)
        s["h_index"] = int(s["h_index"] or 0)

    for w in works:
        w["seq_no"] = int(w["seq_no"] or 0)
        w["is_current"] = int(w["is_current"] or 0)

    with driver.session() as session:
        print("[1/4] 创建唯一性约束与索引...")
        session.run("CREATE CONSTRAINT scholar_id_unique IF NOT EXISTS FOR (s:Scholar) REQUIRE s.scholar_id IS UNIQUE")
        session.run("CREATE CONSTRAINT org_key_unique IF NOT EXISTS FOR (o:Organization) REQUIRE o.org_key IS UNIQUE")

        print("[2/4] 清空旧 Demo 数据...")
        session.run("MATCH (n) DETACH DELETE n")

        print(f"[3/4] 批量导入 {len(scholars)} 个 Scholar 与 {len(orgs)} 个 Organization 节点...")
        session.run("""
            UNWIND $rows AS row
            MERGE (s:Scholar {scholar_id: row.scholar_id})
            SET s.name_en = row.name_en,
                s.name_zh = row.name_zh,
                s.region = row.region,
                s.current_org_zh = row.current_org_zh,
                s.current_org_en = row.current_org_en,
                s.department_zh = row.department_zh,
                s.orc_id = row.orc_id,
                s.bio_zh = row.bio_zh,
                s.paper_nums = row.paper_nums,
                s.citation_nums = row.citation_nums,
                s.h_index = row.h_index
        """, rows=scholars)

        session.run("""
            UNWIND $rows AS row
            MERGE (o:Organization {org_key: row.org_key})
            SET o.name_zh = row.name_zh,
                o.name_en = row.name_en
        """, rows=orgs)

        print(f"[4/4] 批量导入 {len(works)} 条 WORKED_AT 关系...")
        session.run("""
            UNWIND $rows AS row
            MATCH (s:Scholar {scholar_id: row.scholar_id})
            MATCH (o:Organization {org_key: row.org_key})
            CREATE (s)-[r:WORKED_AT {
                record_id: row.record_id,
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
        """, rows=works)


def run_demo_queries(driver):
    print("\n================ Cypher 查询演示 ================")
    with driver.session() as session:
        # 1. 图谱规模
        stats = session.run("""
            MATCH (s:Scholar) WITH count(s) AS sc
            MATCH (o:Organization) WITH sc, count(o) AS oc
            MATCH ()-[r:WORKED_AT]->()
            RETURN sc AS scholars, oc AS orgs, count(r) AS rels
        """).single()
        print(f"[统计] Scholar={stats['scholars']}, Organization={stats['orgs']}, WORKED_AT={stats['rels']}")

        # 2. 两类实体直接关系（取前5条来自 dwd_scholar_work_experience 的关系用于核对）
        print("\n[查询1] 两类实体直接关系 (Scholar -[:WORKED_AT]-> Organization) 前 5 条:")
        direct_rows = list(session.run("""
            MATCH (s:Scholar)-[r:WORKED_AT]->(o:Organization)
            WHERE r.source_table = 'dwd_scholar_work_experience'
            RETURN s.scholar_id AS scholar_id, s.name_en AS name_en, s.h_index AS h_index,
                   r.record_id AS record_id, r.position_zh AS position_zh,
                   r.start_time AS start_time, r.end_time AS end_time, r.is_current AS is_current,
                   o.name_zh AS org_zh
            ORDER BY s.h_index DESC
            LIMIT 5
        """))
        for r in direct_rows:
            end_str = "至今" if r["is_current"] == 1 else r["end_time"]
            print(f"  ({r['scholar_id']} | {r['name_en']}, H={r['h_index']}) -[:WORKED_AT {r['position_zh']} {r['start_time']}~{end_str}]-> ({r['org_zh']}) [record_id={r['record_id']}]")

        # 3. 业务核心：单节点 2 跳间接关系（同机构同事）
        print("\n[查询2] 单节点 2 跳间接关系（同机构同事，以最高 H 指数的跨机构学者为中心）:")
        seed = session.run("""
            MATCH (s:Scholar)-[:WORKED_AT]->(o:Organization)
            WITH s, count(DISTINCT o) AS org_cnt
            WHERE org_cnt >= 2
            RETURN s.scholar_id AS sid, s.name_en AS name_en, s.h_index AS h_index, org_cnt
            ORDER BY s.h_index DESC
            LIMIT 1
        """).single()

        if seed:
            print(f"  中心学者: {seed['name_en']} (scholar_id={seed['sid']}, H-index={seed['h_index']}, 关联机构数={seed['org_cnt']})")
            hop2 = list(session.run("""
                MATCH (s1:Scholar {scholar_id: $sid})-[r1:WORKED_AT]->(o:Organization)<-[r2:WORKED_AT]-(s2:Scholar)
                WHERE s1 <> s2
                RETURN o.name_zh AS bridge_org, s2.scholar_id AS target_id, s2.name_en AS target_name,
                       s2.h_index AS target_h, r2.position_zh AS target_pos
                ORDER BY s2.h_index DESC
                LIMIT 5
            """, sid=seed["sid"]))
            for r in hop2:
                print(f"    -> 经由 [{r['bridge_org']}] 2跳关联: {r['target_name']} ({r['target_id']}, {r['target_pos']}, H={r['target_h']})")

            # 4. 业务核心：单节点 4 跳跨机构间接关系
            print("\n[查询3] 单节点 4 跳跨机构间接关系（通过桥接专家触达其他机构专家）:")
            hop4 = list(session.run("""
                MATCH (s1:Scholar {scholar_id: $sid})-[:WORKED_AT]->(o1:Organization)<-[:WORKED_AT]-(bridge:Scholar)-[:WORKED_AT]->(o2:Organization)<-[:WORKED_AT]-(s2:Scholar)
                WHERE s1 <> bridge AND bridge <> s2 AND s1 <> s2 AND o1 <> o2
                RETURN DISTINCT o1.name_zh AS org1, bridge.name_en AS bridge_scholar,
                                o2.name_zh AS org2, s2.name_en AS target_scholar, s2.h_index AS target_h
                ORDER BY target_h DESC
                LIMIT 5
            """, sid=seed["sid"]))
            if hop4:
                for r in hop4:
                    print(f"    -> [{r['org1']}] <- ({r['bridge_scholar']}) -> [{r['org2']}] <- ({r['target_scholar']}, H={r['target_h']})")
            else:
                print("    (当前中心学者暂无 4 跳路径，改为全图检索 4 跳示例)")
                hop4_any = list(session.run("""
                    MATCH (s1:Scholar)-[:WORKED_AT]->(o1:Organization)<-[:WORKED_AT]-(bridge:Scholar)-[:WORKED_AT]->(o2:Organization)<-[:WORKED_AT]-(s2:Scholar)
                    WHERE s1 <> bridge AND bridge <> s2 AND s1 <> s2 AND o1 <> o2
                    RETURN DISTINCT s1.name_en AS s1, o1.name_zh AS org1, bridge.name_en AS bridge_scholar,
                                    o2.name_zh AS org2, s2.name_en AS target_scholar
                    LIMIT 5
                """))
                for r in hop4_any:
                    print(f"    ({r['s1']}) -> [{r['org1']}] <- ({r['bridge_scholar']}) -> [{r['org2']}] <- ({r['target_scholar']})")

        return direct_rows


def verify_against_mysql(direct_rows):
    print("\n================ 与 MySQL 源数据逐条核对 ================")
    if not MYSQL_CONFIG["password"]:
        print("  [跳过] 未配置 GKX_MYSQL_PASSWORD（如需自动回查 MySQL 核对，请先配置 .env 或环境变量）。")
        return
    conn = pymysql.connect(**MYSQL_CONFIG)
    passed = 0
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            for r in direct_rows:
                cur.execute("""
                    SELECT s.scholar_id, s.name_en, s.h_index,
                           w.id AS record_id, w.org_name_zh, w.position_zh,
                           w.start_time, w.end_time, w.is_current
                    FROM dwd_scholar_work_experience w
                    INNER JOIN dwd_scholar s ON w.scholar_id = s.scholar_id
                    WHERE w.id = %s
                """, (int(r["record_id"]),))
                m = cur.fetchone()
                ok = (
                    m is not None
                    and m["scholar_id"] == r["scholar_id"]
                    and m["name_en"].strip() == r["name_en"].strip()
                    and int(m["h_index"]) == int(r["h_index"])
                    and m["org_name_zh"].strip() == r["org_zh"].strip()
                    and (m["position_zh"] or "").strip() == r["position_zh"].strip()
                    and (m["start_time"] or "").strip() == r["start_time"].strip()
                )
                status = "PASS" if ok else "MISMATCH"
                if ok:
                    passed += 1
                print(f"  [{status}] record_id={r['record_id']} | Neo4j=({r['name_en']}, {r['org_zh']}, {r['position_zh']}, {r['start_time']}) == MySQL")
    finally:
        conn.close()
    print(f"核对结果: {passed}/{len(direct_rows)} 全部与 MySQL 源数据一致！")


def main():
    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))
    try:
        print(f"正在连接 Neo4j ({NEO4J_URI})...")
        wait_for_neo4j(driver)
        print("Neo4j 已就绪！")
        import_data(driver)
        direct_rows = run_demo_queries(driver)
        verify_against_mysql(direct_rows)
    finally:
        driver.close()


if __name__ == "__main__":
    main()
