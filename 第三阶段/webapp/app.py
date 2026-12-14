"""
第三阶段：科技单节点间接关系 — 真实业务知识图谱可视化与核验后端服务 (Flask + Gunicorn)

提供：
  - GET  /                                    首页
  - GET  /api/health                          Neo4j 连通状态检查
  - GET  /api/stats                           4 类实体与 5 类关系规模统计 + 热门机构/方向 Top 榜单
  - GET  /api/scholars?q=&limit=              专家检索（支持中英文姓名、机构、scholar_id）
  - GET  /api/scholar/<scholar_id>/network    单节点多关系子图（depth=1 全景 / depth=2 间接网络）
  - GET  /api/scholar/<scholar_id>/indirect   单节点多路径间接关系挖掘 + 关联强度综合评分 + 类型标注
  - GET  /api/entity/<label>/<key>            通用实体详情（Scholar / Organization / Paper / ResearchField）
  - POST /api/cypher                          只读 Cypher 查询控制台（自动阻止写操作）
  - GET  /api/verification                    加载 MySQL 源数据自动核验报告（verification_report.json）
"""

import json
import math
import os
import re
from collections import defaultdict

from flask import Flask, jsonify, render_template, request
from neo4j import GraphDatabase
from neo4j.graph import Node, Path, Relationship

app = Flask(__name__)

NEO4J_URI = os.environ.get("NEO4J_URI", "bolt://localhost:47687")
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "Gkxtp@2026")
REPORT_DIR = os.environ.get("REPORT_DIR", os.path.join(os.path.dirname(os.path.dirname(__file__)), "import"))

driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))

WRITE_KEYWORDS_RE = re.compile(
    r"\b(CREATE|MERGE|DELETE|DETACH|SET|REMOVE|DROP|ALTER|LOAD\s+CSV|CALL\s+dbms|CALL\s+apoc\.periodic)\b",
    re.IGNORECASE,
)

REL_CN_MAP = {
    "COAUTHOR_WITH": "论文合作",
    "WORKED_AT": "任职于",
    "STUDIED_AT": "求学于",
    "PUBLISHED": "发表论文",
    "RESEARCHES_IN": "研究方向",
}


def node_to_dict(node: Node) -> dict:
    labels = list(node.labels)
    label = labels[0] if labels else "Node"
    props = dict(node)
    if label == "Scholar":
        key = props.get("scholar_id", node.element_id)
        name = props.get("display_name") or props.get("name_zh") or props.get("name_en") or key
    elif label == "Organization":
        key = props.get("org_key", node.element_id)
        name = props.get("name_zh") or props.get("name_en") or key
    elif label == "Paper":
        key = props.get("paper_id", node.element_id)
        raw_t = props.get("title") or props.get("zh_name") or props.get("en_name") or f"Paper#{key}"
        name = raw_t[:28] + ("…" if len(raw_t) > 28 else "")
    elif label == "ResearchField":
        key = props.get("field_key", node.element_id)
        name = props.get("field_name") or key
    else:
        key = node.element_id
        name = str(key)
    return {
        "id": f"{label}:{key}",
        "element_id": node.element_id,
        "label": label,
        "key": str(key),
        "name": name,
        "props": props,
    }


def rel_to_dict(rel: Relationship, id_map: dict) -> dict:
    props = dict(rel)
    rtype = rel.type
    label_txt = REL_CN_MAP.get(rtype, rtype)
    if rtype == "COAUTHOR_WITH" and props.get("co_paper_count"):
        label_txt = f"合作({props['co_paper_count']}篇)"
    elif rtype == "WORKED_AT" and props.get("position_zh"):
        label_txt = f"任职·{props['position_zh'][:8]}"
    elif rtype == "STUDIED_AT" and props.get("degree_zh"):
        label_txt = f"求学·{props['degree_zh'][:8]}"
    elif rtype == "PUBLISHED" and props.get("year"):
        label_txt = f"发表({props['year']})"
    return {
        "source": id_map.get(rel.start_node.element_id, rel.start_node.element_id),
        "target": id_map.get(rel.end_node.element_id, rel.end_node.element_id),
        "type": rtype,
        "label": label_txt,
        "props": props,
    }


def serialize_value(val):
    if isinstance(val, Node):
        return node_to_dict(val)
    if isinstance(val, Relationship):
        return {"type": val.type, "props": dict(val)}
    if isinstance(val, Path):
        return f"Path(len={len(val.relationships)})"
    if isinstance(val, list):
        return [serialize_value(x) for x in val]
    if isinstance(val, dict):
        return {k: serialize_value(v) for k, v in val.items()}
    return val


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/health")
def api_health():
    try:
        with driver.session() as session:
            session.run("RETURN 1").single()
        return jsonify({"ok": True, "neo4j_uri": NEO4J_URI})
    except Exception as exc:
        return jsonify({"ok": False, "error": str(exc)}), 500


@app.route("/api/stats")
def api_stats():
    with driver.session() as session:
        nodes = {
            r["label"]: r["cnt"]
            for r in session.run("MATCH (n) RETURN labels(n)[0] AS label, count(n) AS cnt")
        }
        rels = {
            r["t"]: r["cnt"]
            for r in session.run("MATCH ()-[r]->() RETURN type(r) AS t, count(r) AS cnt")
        }
        top_orgs = [
            dict(r)
            for r in session.run(
                """
                MATCH (s:Scholar)-[:WORKED_AT|STUDIED_AT]->(o:Organization)
                RETURN o.org_key AS org_key, o.name_zh AS name_zh, o.org_type AS org_type,
                       count(DISTINCT s) AS scholar_cnt
                ORDER BY scholar_cnt DESC
                LIMIT 10
                """
            )
        ]
        top_fields = [
            dict(r)
            for r in session.run(
                """
                MATCH (s:Scholar)-[:RESEARCHES_IN]->(f:ResearchField)
                RETURN f.field_key AS field_key, f.field_name AS field_name,
                       count(DISTINCT s) AS scholar_cnt
                ORDER BY scholar_cnt DESC
                LIMIT 10
                """
            )
        ]
    return jsonify({
        "nodes": nodes,
        "relationships": rels,
        "total_nodes": sum(nodes.values()),
        "total_relationships": sum(rels.values()),
        "top_orgs": top_orgs,
        "top_fields": top_fields,
    })


@app.route("/api/scholars")
def api_scholars():
    q = (request.args.get("q") or "").strip()
    limit = min(int(request.args.get("limit", 25)), 60)
    with driver.session() as session:
        if q:
            rows = session.run(
                """
                MATCH (s:Scholar)
                WHERE toLower(s.display_name) CONTAINS toLower($q)
                   OR toLower(s.name_en) CONTAINS toLower($q)
                   OR toLower(s.name_zh) CONTAINS toLower($q)
                   OR toLower(s.current_org_zh) CONTAINS toLower($q)
                   OR s.scholar_id = $q
                OPTIONAL MATCH (s)-[:COAUTHOR_WITH]-(c:Scholar)
                WITH s, count(DISTINCT c) AS co_cnt
                RETURN s.scholar_id AS scholar_id, s.display_name AS display_name,
                       s.name_zh AS name_zh, s.name_en AS name_en,
                       s.current_org_zh AS current_org_zh, s.h_index AS h_index,
                       s.is_academician AS is_academician, co_cnt
                ORDER BY co_cnt DESC, s.h_index DESC
                LIMIT $limit
                """,
                q=q,
                limit=limit,
            )
        else:
            # 默认推荐多维度关系最丰富的示范专家
            rows = session.run(
                """
                MATCH (s:Scholar)
                OPTIONAL MATCH (s)-[:COAUTHOR_WITH]-(c:Scholar)
                WITH s, count(DISTINCT c) AS co_cnt
                WHERE co_cnt >= 2
                OPTIONAL MATCH (s)-[:STUDIED_AT]->(eo:Organization)
                WITH s, co_cnt, count(DISTINCT eo) AS edu_cnt
                OPTIONAL MATCH (s)-[:RESEARCHES_IN]->(f:ResearchField)
                WITH s, co_cnt, edu_cnt, count(DISTINCT f) AS field_cnt
                OPTIONAL MATCH (s)-[:PUBLISHED]->(p:Paper)
                WITH s, co_cnt, edu_cnt, field_cnt, count(DISTINCT p) AS paper_cnt
                RETURN s.scholar_id AS scholar_id, s.display_name AS display_name,
                       s.name_zh AS name_zh, s.name_en AS name_en,
                       s.current_org_zh AS current_org_zh, s.h_index AS h_index,
                       s.is_academician AS is_academician,
                       co_cnt, edu_cnt, field_cnt, paper_cnt
                ORDER BY (CASE WHEN edu_cnt > 0 THEN 1 ELSE 0 END)
                       + (CASE WHEN field_cnt > 0 THEN 1 ELSE 0 END)
                       + (CASE WHEN paper_cnt > 0 THEN 1 ELSE 0 END) DESC,
                         co_cnt DESC, s.h_index DESC
                LIMIT $limit
                """,
                limit=limit,
            )
        return jsonify({"scholars": [dict(r) for r in rows]})


@app.route("/api/scholar/<scholar_id>/network")
def api_scholar_network(scholar_id: str):
    depth = int(request.args.get("depth", 1))
    rel_filter = (request.args.get("rels") or "").strip()
    allowed_rels = (
        {r.strip() for r in rel_filter.split(",") if r.strip()}
        if rel_filter
        else {"COAUTHOR_WITH", "WORKED_AT", "STUDIED_AT", "PUBLISHED", "RESEARCHES_IN"}
    )

    nodes_map = {}
    id_by_elem = {}
    rels_list = []
    seen_rels = set()

    def add_node(node: Node):
        d = node_to_dict(node)
        id_by_elem[node.element_id] = d["id"]
        if d["id"] not in nodes_map:
            nodes_map[d["id"]] = d
        return d

    def add_rel(rel: Relationship):
        if rel.type not in allowed_rels:
            return
        if rel.element_id in seen_rels:
            return
        seen_rels.add(rel.element_id)
        rels_list.append(rel_to_dict(rel, id_by_elem))

    with driver.session() as session:
        center_rec = session.run(
            "MATCH (s:Scholar {scholar_id: $sid}) RETURN s", sid=scholar_id
        ).single()
        if not center_rec:
            return jsonify({"error": "Scholar not found"}), 404

        center_node = add_node(center_rec["s"])
        center_node["is_center"] = True

        # 1 跳全部 5 类关系（按类别限流保证前端清晰不拥挤）
        queries_1hop = [
            ("COAUTHOR_WITH", "MATCH (s:Scholar {scholar_id: $sid})-[r:COAUTHOR_WITH]-(n:Scholar) RETURN r, n ORDER BY r.co_paper_count DESC LIMIT 18"),
            ("WORKED_AT", "MATCH (s:Scholar {scholar_id: $sid})-[r:WORKED_AT]->(n:Organization) RETURN r, n LIMIT 12"),
            ("STUDIED_AT", "MATCH (s:Scholar {scholar_id: $sid})-[r:STUDIED_AT]->(n:Organization) RETURN r, n LIMIT 10"),
            ("PUBLISHED", "MATCH (s:Scholar {scholar_id: $sid})-[r:PUBLISHED]->(n:Paper) RETURN r, n ORDER BY r.citations DESC LIMIT 12"),
            ("RESEARCHES_IN", "MATCH (s:Scholar {scholar_id: $sid})-[r:RESEARCHES_IN]->(n:ResearchField) RETURN r, n LIMIT 12"),
        ]
        for rtype, cypher in queries_1hop:
            if rtype not in allowed_rels:
                continue
            for rec in session.run(cypher, sid=scholar_id):
                add_node(rec["n"])
                add_rel(rec["r"])

        # 2 跳间接关系扩展（同机构同事 / 同校校友 / 间接合作者 / 同方向同行）
        if depth >= 2:
            queries_2hop = [
                ("COAUTHOR_WITH", """
                    MATCH (s:Scholar {scholar_id: $sid})-[r1:COAUTHOR_WITH]-(m:Scholar)-[r2:COAUTHOR_WITH]-(t:Scholar)
                    WHERE t <> s AND NOT (s)-[:COAUTHOR_WITH]-(t)
                    RETURN m, r1, r2, t
                    ORDER BY r1.co_paper_count + r2.co_paper_count DESC
                    LIMIT 16
                """),
                ("WORKED_AT", """
                    MATCH (s:Scholar {scholar_id: $sid})-[r1:WORKED_AT]->(m:Organization)<-[r2:WORKED_AT]-(t:Scholar)
                    WHERE t <> s
                    RETURN m, r1, r2, t
                    ORDER BY t.h_index DESC
                    LIMIT 12
                """),
                ("STUDIED_AT", """
                    MATCH (s:Scholar {scholar_id: $sid})-[r1:STUDIED_AT]->(m:Organization)<-[r2:STUDIED_AT]-(t:Scholar)
                    WHERE t <> s
                    RETURN m, r1, r2, t
                    ORDER BY t.h_index DESC
                    LIMIT 10
                """),
                ("RESEARCHES_IN", """
                    MATCH (s:Scholar {scholar_id: $sid})-[r1:RESEARCHES_IN]->(m:ResearchField)<-[r2:RESEARCHES_IN]-(t:Scholar)
                    WHERE t <> s
                    RETURN m, r1, r2, t
                    ORDER BY t.h_index DESC
                    LIMIT 10
                """),
            ]
            for rtype, cypher in queries_2hop:
                if rtype not in allowed_rels:
                    continue
                for rec in session.run(cypher, sid=scholar_id):
                    add_node(rec["m"])
                    add_node(rec["t"])
                    add_rel(rec["r1"])
                    add_rel(rec["r2"])

    return jsonify({
        "center": center_node,
        "nodes": list(nodes_map.values()),
        "links": rels_list,
    })


@app.route("/api/scholar/<scholar_id>/indirect")
def api_scholar_indirect(scholar_id: str):
    """
    核心业务接口：科技单节点间接关系挖掘
    聚合 6 种 2 跳间接路径 + 综合关联强度评分（0~100）+ 间接关系类型标注
    """
    aggregated = {}

    def merge_hit(target_dict: dict, tag: str, bridge_label: str, path_desc: str, raw_weight: float):
        tid = target_dict["scholar_id"]
        if tid not in aggregated:
            aggregated[tid] = {
                "scholar_id": tid,
                "display_name": target_dict["display_name"],
                "current_org_zh": target_dict["current_org_zh"],
                "h_index": target_dict["h_index"],
                "is_academician": target_dict["is_academician"],
                "tags": [],
                "paths": [],
                "raw_score": 0.0,
            }
        entry = aggregated[tid]
        if tag not in entry["tags"]:
            entry["tags"].append(tag)
        if len(entry["paths"]) < 4:
            entry["paths"].append({
                "tag": tag,
                "bridge": bridge_label,
                "desc": path_desc,
                "weight": round(raw_weight, 3),
            })
        entry["raw_score"] += raw_weight

    with driver.session() as session:
        # 1. 2 跳间接合作者（排除已直接合作）
        for r in session.run(
            """
            MATCH (s:Scholar {scholar_id: $sid})-[r1:COAUTHOR_WITH]-(m:Scholar)-[r2:COAUTHOR_WITH]-(t:Scholar)
            WHERE t <> s AND NOT (s)-[:COAUTHOR_WITH]-(t)
            RETURN t.scholar_id AS scholar_id, t.display_name AS display_name,
                   t.current_org_zh AS current_org_zh, t.h_index AS h_index,
                   t.is_academician AS is_academician,
                   m.display_name AS bridge_name,
                   r1.co_paper_count AS c1, r2.co_paper_count AS c2,
                   coalesce(r1.relation_weight, 0.5) * coalesce(r2.relation_weight, 0.5) AS w
            ORDER BY w DESC, t.h_index DESC
            LIMIT 40
            """,
            sid=scholar_id,
        ):
            merge_hit(
                dict(r),
                "间接合作者",
                r["bridge_name"],
                f"经由合作学者【{r['bridge_name']}】传递（合作 {r['c1']} 篇 → {r['c2']} 篇）",
                0.90 * float(r["w"] or 0.4),
            )

        # 2. 同论文合著（2 跳经 Paper）
        for r in session.run(
            """
            MATCH (s:Scholar {scholar_id: $sid})-[:PUBLISHED]->(p:Paper)<-[:PUBLISHED]-(t:Scholar)
            WHERE t <> s
            RETURN t.scholar_id AS scholar_id, t.display_name AS display_name,
                   t.current_org_zh AS current_org_zh, t.h_index AS h_index,
                   t.is_academician AS is_academician,
                   p.title AS paper_title
            ORDER BY t.h_index DESC
            LIMIT 25
            """,
            sid=scholar_id,
        ):
            title_short = (r["paper_title"] or "")[:36]
            merge_hit(dict(r), "同论文合著", title_short, f"共同发表论文《{title_short}》", 0.85)

        # 3. 同机构同事（2 跳经 WORKED_AT）
        for r in session.run(
            """
            MATCH (s:Scholar {scholar_id: $sid})-[:WORKED_AT]->(o:Organization)<-[:WORKED_AT]-(t:Scholar)
            WHERE t <> s
            RETURN t.scholar_id AS scholar_id, t.display_name AS display_name,
                   t.current_org_zh AS current_org_zh, t.h_index AS h_index,
                   t.is_academician AS is_academician,
                   o.name_zh AS org_name
            ORDER BY t.h_index DESC
            LIMIT 30
            """,
            sid=scholar_id,
        ):
            merge_hit(dict(r), "同机构同事", r["org_name"], f"共同任职于【{r['org_name']}】", 0.65)

        # 4. 同校校友（2 跳经 STUDIED_AT）
        for r in session.run(
            """
            MATCH (s:Scholar {scholar_id: $sid})-[:STUDIED_AT]->(o:Organization)<-[:STUDIED_AT]-(t:Scholar)
            WHERE t <> s
            RETURN t.scholar_id AS scholar_id, t.display_name AS display_name,
                   t.current_org_zh AS current_org_zh, t.h_index AS h_index,
                   t.is_academician AS is_academician,
                   o.name_zh AS org_name
            ORDER BY t.h_index DESC
            LIMIT 25
            """,
            sid=scholar_id,
        ):
            merge_hit(dict(r), "同校校友", r["org_name"], f"共同求学于【{r['org_name']}】", 0.55)

        # 5. 职教交叉关联（A 任职于某校，B 求学于同校，或反之）
        for r in session.run(
            """
            MATCH (s:Scholar {scholar_id: $sid})-[:WORKED_AT]->(o:Organization)<-[:STUDIED_AT]-(t:Scholar)
            WHERE t <> s
            RETURN t.scholar_id AS scholar_id, t.display_name AS display_name,
                   t.current_org_zh AS current_org_zh, t.h_index AS h_index,
                   t.is_academician AS is_academician,
                   o.name_zh AS org_name
            ORDER BY t.h_index DESC
            LIMIT 20
            """,
            sid=scholar_id,
        ):
            merge_hit(dict(r), "职教交叉关联", r["org_name"], f"在【{r['org_name']}】形成任职-求学交集", 0.50)

        # 6. 同研究方向同行（2 跳经 RESEARCHES_IN）
        for r in session.run(
            """
            MATCH (s:Scholar {scholar_id: $sid})-[:RESEARCHES_IN]->(f:ResearchField)<-[:RESEARCHES_IN]-(t:Scholar)
            WHERE t <> s
            RETURN t.scholar_id AS scholar_id, t.display_name AS display_name,
                   t.current_org_zh AS current_org_zh, t.h_index AS h_index,
                   t.is_academician AS is_academician,
                   f.field_name AS field_name
            ORDER BY t.h_index DESC
            LIMIT 25
            """,
            sid=scholar_id,
        ):
            merge_hit(dict(r), "同方向同行", r["field_name"], f"共同深耕研究方向【{r['field_name']}】", 0.45)

    results = []
    for item in aggregated.values():
        # 非线性平滑归一化到 0~100，多路径叠加得分更高
        item["strength_score"] = round(100.0 * (1.0 - math.exp(-item["raw_score"] * 1.05)), 1)
        item["path_count"] = len(item["paths"])
        results.append(item)

    results.sort(key=lambda x: (x["strength_score"], x["path_count"], x["h_index"]), reverse=True)
    return jsonify({"scholar_id": scholar_id, "total": len(results), "items": results[:30]})


@app.route("/api/entity/<label>/<path:key>")
def api_entity_detail(label: str, key: str):
    key_field_map = {
        "Scholar": "scholar_id",
        "Organization": "org_key",
        "Paper": "paper_id",
        "ResearchField": "field_key",
    }
    if label not in key_field_map:
        return jsonify({"error": "Unsupported label"}), 400
    kfield = key_field_map[label]

    with driver.session() as session:
        rec = session.run(
            f"MATCH (n:{label} {{{kfield}: $key}}) RETURN n", key=key
        ).single()
        if not rec:
            return jsonify({"error": "Entity not found"}), 404
        entity = node_to_dict(rec["n"])

        relations = defaultdict(list)
        for r in session.run(
            f"""
            MATCH (n:{label} {{{kfield}: $key}})-[rel]-(m)
            RETURN type(rel) AS rtype, properties(rel) AS rprops,
                   labels(m)[0] AS mlabel, properties(m) AS mprops
            LIMIT 60
            """,
            key=key,
        ):
            mprops = r["mprops"]
            mlabel = r["mlabel"]
            if mlabel == "Scholar":
                mname = mprops.get("display_name") or mprops.get("name_en") or mprops.get("scholar_id")
                mkey = mprops.get("scholar_id")
            elif mlabel == "Organization":
                mname = mprops.get("name_zh") or mprops.get("org_key")
                mkey = mprops.get("org_key")
            elif mlabel == "Paper":
                mname = mprops.get("title") or mprops.get("paper_id")
                mkey = mprops.get("paper_id")
            else:
                mname = mprops.get("field_name") or mprops.get("field_key")
                mkey = mprops.get("field_key")
            relations[r["rtype"]].append({
                "target_label": mlabel,
                "target_key": str(mkey),
                "target_name": mname,
                "rel_props": r["rprops"],
            })

    return jsonify({"entity": entity, "relations": dict(relations)})


@app.route("/api/cypher", methods=["POST"])
def api_cypher():
    payload = request.get_json(silent=True) or {}
    query = (payload.get("query") or "").strip()
    if not query:
        return jsonify({"error": "查询语句不能为空"}), 400
    if WRITE_KEYWORDS_RE.search(query):
        return jsonify({"error": "控制台仅支持只读查询，已拒绝写操作语句"}), 403

    try:
        with driver.session() as session:
            result = session.run(query)
            columns = list(result.keys())
            rows = []
            nodes_map = {}
            id_by_elem = {}
            rels_list = []
            seen_rels = set()

            def collect_obj(obj):
                if isinstance(obj, Node):
                    d = node_to_dict(obj)
                    id_by_elem[obj.element_id] = d["id"]
                    nodes_map.setdefault(d["id"], d)
                elif isinstance(obj, Relationship):
                    collect_obj(obj.start_node)
                    collect_obj(obj.end_node)
                    if obj.element_id not in seen_rels:
                        seen_rels.add(obj.element_id)
                        rels_list.append(rel_to_dict(obj, id_by_elem))
                elif isinstance(obj, Path):
                    for n in obj.nodes:
                        collect_obj(n)
                    for rel in obj.relationships:
                        collect_obj(rel)
                elif isinstance(obj, list):
                    for x in obj:
                        collect_obj(x)

            for idx, record in enumerate(result):
                if idx >= 100:
                    break
                row_out = {}
                for col in columns:
                    val = record[col]
                    collect_obj(val)
                    row_out[col] = serialize_value(val)
                rows.append(row_out)

        return jsonify({
            "columns": columns,
            "rows": rows,
            "graph": {"nodes": list(nodes_map.values()), "links": rels_list},
        })
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/verification")
def api_verification():
    path = os.path.join(REPORT_DIR, "verification_report.json")
    if not os.path.exists(path):
        return jsonify({"available": False, "message": "尚未生成 verification_report.json"})
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    return jsonify({"available": True, "report": data})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8765, debug=False)
