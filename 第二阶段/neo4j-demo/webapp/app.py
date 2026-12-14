# -*- coding: utf-8 -*-
"""gkxtp 知识图谱 Demo — 前端 Web 服务(Flask + Neo4j)。

蓝白主题可视化页面的后端,提供图谱查询 REST API 并托管静态前端页面。

启动方式:
    python3 app.py          # 默认监听 http://0.0.0.0:8765

环境变量:
    NEO4J_URI       默认 bolt://localhost:7688(docker-compose 映射的宿主机端口)
    NEO4J_USER      默认 neo4j
    NEO4J_PASSWORD  默认 Gkxtp@2026
    WEBAPP_PORT     默认 8765
"""
import os

from flask import Flask, jsonify, request, send_from_directory
from neo4j import GraphDatabase
from neo4j.graph import Node, Path, Relationship

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:7688")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "Gkxtp@2026")
WEBAPP_PORT = int(os.environ.get("WEBAPP_PORT", "8765"))

app = Flask(__name__, static_folder="static", static_url_path="/static")
driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def run(query, **params):
    with driver.session(database="neo4j") as session:
        return [dict(record) for record in session.run(query, **params)]


@app.get("/")
def index():
    return send_from_directory("static", "index.html")


@app.get("/api/health")
def health():
    run("RETURN 1")
    return jsonify(ok=True)


@app.get("/api/stats")
def stats():
    """图谱规模统计 + 机构成员数 Top 榜。"""
    rows = run(
        """
        MATCH (s:Scholar) WITH count(s) AS scholars
        MATCH (o:Organization) WITH scholars, count(o) AS organizations
        MATCH ()-[r:WORKED_AT]->()
        WITH scholars, organizations, count(r) AS relations
        MATCH (b:Scholar)-[:WORKED_AT]->()
        WITH scholars, organizations, relations, b, count(*) AS org_cnt
        WHERE org_cnt > 1
        RETURN scholars, organizations, relations, count(b) AS bridges
        """
    )
    top_orgs = run(
        """
        MATCH (s:Scholar)-[:WORKED_AT]->(o:Organization)
        RETURN o.org_key AS org_key,
               coalesce(o.name_zh, o.name_en) AS name,
               count(DISTINCT s) AS members
        ORDER BY members DESC, name LIMIT 10
        """
    )
    payload = rows[0] if rows else {"scholars": 0, "organizations": 0, "relations": 0, "bridges": 0}
    payload["top_orgs"] = top_orgs
    return jsonify(payload)


@app.get("/api/scholars")
def search_scholars():
    """按中/英文名模糊检索专家,默认按 H 指数降序返回榜单。"""
    q = (request.args.get("q") or "").strip()
    limit = min(int(request.args.get("limit", 15)), 50)
    rows = run(
        """
        MATCH (s:Scholar)
        WHERE $q = ''
           OR toLower(s.name_en) CONTAINS toLower($q)
           OR toLower(coalesce(s.name_zh, '')) CONTAINS toLower($q)
        OPTIONAL MATCH (s)-[:WORKED_AT]->(o:Organization)
        RETURN s.scholar_id AS scholar_id,
               coalesce(s.name_zh, s.name_en) AS name,
               s.name_en AS name_en,
               s.h_index AS h_index,
               s.paper_nums AS paper_nums,
               coalesce(s.current_org_zh, s.current_org_en) AS current_org,
               count(o) AS org_count
        ORDER BY coalesce(s.h_index, 0) DESC, name
        LIMIT $limit
        """,
        q=q,
        limit=limit,
    )
    return jsonify(rows)


def _scholar_profile(scholar_id):
    rows = run(
        """
        MATCH (s:Scholar {scholar_id: $sid})
        OPTIONAL MATCH (s)-[r:WORKED_AT]->(o:Organization)
        RETURN s.scholar_id AS scholar_id,
               s.name_en AS name_en,
               s.name_zh AS name_zh,
               s.h_index AS h_index,
               s.paper_nums AS paper_nums,
               s.citation_nums AS citation_nums,
               s.region AS region,
               coalesce(s.current_org_zh, s.current_org_en) AS current_org,
               s.bio_zh AS bio_zh,
               collect(DISTINCT {
                   org_key: o.org_key,
                   name: coalesce(o.name_zh, o.name_en),
                   position_zh: r.position_zh,
                   department_zh: r.department_zh,
                   start_time: r.start_time,
                   end_time: r.end_time,
                   is_current: r.is_current,
                   record_id: r.record_id
               }) AS orgs
        """,
        sid=scholar_id,
    )
    if not rows:
        return None
    row = rows[0]
    row["name"] = row["name_zh"] or row["name_en"]
    row["orgs"] = [o for o in row["orgs"] if o["org_key"] is not None]
    return row


@app.get("/api/scholar/<scholar_id>")
def scholar_detail(scholar_id):
    profile = _scholar_profile(scholar_id)
    if profile is None:
        return jsonify(error="scholar not found"), 404
    return jsonify(profile)


@app.get("/api/scholar/<scholar_id>/network")
def scholar_network(scholar_id):
    """单节点关系网络:depth=1 仅任职机构,depth=2 追加同机构间接同事。"""
    depth = 2 if request.args.get("depth") == "2" else 1
    profile = _scholar_profile(scholar_id)
    if profile is None:
        return jsonify(error="scholar not found"), 404

    orgs = profile["orgs"]
    org_keys = [o["org_key"] for o in orgs]

    colleagues = []
    truncated = False
    if depth == 2 and org_keys:
        rows = run(
            """
            UNWIND $keys AS k
            MATCH (o:Organization {org_key: k})<-[r:WORKED_AT]-(c:Scholar)
            WHERE c.scholar_id <> $sid
            RETURN c.scholar_id AS scholar_id,
                   coalesce(c.name_zh, c.name_en) AS name,
                   c.h_index AS h_index,
                   o.org_key AS org_key,
                   coalesce(o.name_zh, o.name_en) AS org_name,
                   r.position_zh AS position_zh,
                   r.start_time AS start_time,
                   r.end_time AS end_time,
                   r.is_current AS is_current
            ORDER BY coalesce(c.h_index, 0) DESC
            """,
            keys=org_keys,
            sid=scholar_id,
        )
        # 每个机构最多展示 15 位同事,防止大型机构刷屏
        per_org: dict = {}
        for row in rows:
            cap = per_org.setdefault(row["org_key"], 0)
            if cap >= 15:
                truncated = True
                continue
            per_org[row["org_key"]] = cap + 1
            colleagues.append(row)

    return jsonify(
        scholar=profile,
        colleagues=colleagues,
        truncated=truncated,
    )


@app.get("/api/scholar/<scholar_id>/indirect4")
def scholar_indirect4(scholar_id):
    """业务核心:4 跳跨机构桥接间接人脉路径。"""
    rows = run(
        """
        MATCH p = (s1:Scholar {scholar_id: $sid})-[:WORKED_AT]->(o1:Organization)
                  <-[:WORKED_AT]-(b:Scholar)-[:WORKED_AT]->(o2:Organization)
                  <-[:WORKED_AT]-(s2:Scholar)
        WHERE s1 <> b AND b <> s2 AND s1 <> s2 AND o1 <> o2
        RETURN coalesce(s1.name_zh, s1.name_en) AS core,
               coalesce(o1.name_zh, o1.name_en) AS org1,
               coalesce(b.name_zh, b.name_en) AS bridge,
               coalesce(o2.name_zh, o2.name_en) AS org2,
               coalesce(s2.name_zh, s2.name_en) AS target
        LIMIT 15
        """,
        sid=scholar_id,
    )
    return jsonify(paths=rows)


def _convert(value):
    """把 Neo4j 驱动类型(节点/关系/路径)转换为可 JSON 化的字典。"""
    if isinstance(value, Node):
        props = dict(value)
        name = (
            props.get("name_zh")
            or props.get("name_en")
            or props.get("scholar_id")
            or props.get("org_key")
        )
        return {
            "__type": "node",
            "eid": value.element_id,
            "labels": sorted(value.labels),
            "name": name,
            "props": props,
        }
    if isinstance(value, Relationship):
        return {
            "__type": "rel",
            "eid": value.element_id,
            "type": value.type,
            "start": value.start_node.element_id,
            "end": value.end_node.element_id,
            "props": dict(value),
        }
    if isinstance(value, Path):
        return {
            "__type": "path",
            "nodes": [_convert(n) for n in value.nodes],
            "rels": [_convert(r) for r in value.relationships],
        }
    if isinstance(value, list):
        return [_convert(v) for v in value]
    return value


@app.post("/api/cypher")
def run_cypher():
    """只读 Cypher 查询接口:execute_read 模式下写入语句会被 Neo4j 拒绝。"""
    body = request.get_json(silent=True) or {}
    query = (body.get("q") or "").strip()
    if not query:
        return jsonify(error="查询语句为空"), 400
    try:
        with driver.session() as session:
            records = session.execute_read(lambda tx: list(tx.run(query)))
    except Exception as e:  # noqa: BLE001 - 把 Cypher 语法/权限错误回显给前端
        return jsonify(error=str(e).strip().splitlines()[0][:600]), 200

    columns = list(records[0].keys()) if records else []
    rows = [{k: _convert(rec[k]) for k in rec.keys()} for rec in records[:200]]

    # 从返回值里收集节点 / 关系,供前端渲染查询结果子图
    collected_nodes: dict = {}
    collected_rels = []

    def walk(v):
        if isinstance(v, dict):
            t = v.get("__type")
            if t == "node":
                collected_nodes[v["eid"]] = v
            elif t == "rel":
                collected_rels.append(v)
            elif t == "path":
                for n in v["nodes"]:
                    collected_nodes[n["eid"]] = n
                for r in v["rels"]:
                    collected_rels.append(r)
            else:
                for x in v.values():
                    walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)

    for row in rows:
        for v in row.values():
            walk(v)

    return jsonify(
        columns=columns,
        rows=rows,
        truncated=len(records) > 200,
        graph={"nodes": list(collected_nodes.values()), "rels": collected_rels},
    )


@app.get("/api/org/<path:org_key>/scholars")
def org_scholars(org_key):
    """某机构下的专家任职列表。"""
    rows = run(
        """
        MATCH (s:Scholar)-[r:WORKED_AT]->(o:Organization {org_key: $key})
        RETURN s.scholar_id AS scholar_id,
               coalesce(s.name_zh, s.name_en) AS name,
               s.h_index AS h_index,
               r.position_zh AS position_zh,
               r.department_zh AS department_zh,
               r.start_time AS start_time,
               r.end_time AS end_time,
               r.is_current AS is_current
        ORDER BY coalesce(r.is_current, 0) DESC,
                 coalesce(s.h_index, 0) DESC
        """,
        key=org_key,
    )
    return jsonify(rows)


if __name__ == "__main__":
    driver.verify_connectivity()
    print(f" * Neo4j: {NEO4J_URI}")
    print(f" * Web UI: http://localhost:{WEBAPP_PORT}")
    app.run(host="0.0.0.0", port=WEBAPP_PORT, debug=False)
