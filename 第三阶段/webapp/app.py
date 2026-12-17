# -*- coding: utf-8 -*-
"""科技专家隐性关系与资源关联分析平台 — Flask 后端入口

启动：python app.py   （监听 0.0.0.0:49765，预案预留前端端口，不改动）
连接：bolt://211.81.248.211:49687（第一阶段 Neo4j 5.26 实例，不改动）

主要接口（对齐参考平台 API 形态）：
  GET  /api/graph/overview                       图谱实时规模（平台总览页）
  GET  /api/scholars/search?keyword=             专家模糊检索（姓名/ID/机构）
  GET  /api/scholars/representative              典型代表专家推荐（核验报告实测案例）
  POST /api/v1/kg-construction/expert-indirect-relations/demo/structured-result
       单节点多维间接关系推理（主接口：core_node_id / relation_types /
       path_depth / min_strength / top_k → structuredResult + provenance + rules）
  GET  /api/scholar/<sid>/indirect               同上接口的 GET 便捷形态
  GET  /api/path/between?a=&b=                   双专家隐性关联核查（评审回避）
  POST /api/cypher                               只读 Cypher 控制台（拦截写操作）
  GET  /api/verification                         第一阶段 MySQL 10/10 核验结果展示

页面（登录只管页面入口，/api 接口不登录也能调用）：
  GET  /                                         平台主页面（未登录跳转到登录页）
  GET / POST /login                              登录页 / 提交登录
  POST /logout                                   退出登录
"""

import hmac
import json
import os
import threading

from flask import Flask, jsonify, make_response, redirect, render_template, request, session, url_for

import config
import scoring
from graph_service import GraphService

app = Flask(__name__)
app.config["JSON_AS_ASCII"] = False
app.secret_key = config.SECRET_KEY   # 登录状态存在浏览器的 session cookie 里，用这个密钥签名

# ----------------------------------------------------------------------
# Neo4j 服务懒加载：应用启动不依赖图库在线，接口调用时才建立连接
# ----------------------------------------------------------------------

_service = None
_service_lock = threading.Lock()


def get_service() -> GraphService:
    global _service
    if _service is None:
        with _service_lock:
            if _service is None:
                from neo4j import GraphDatabase

                driver = GraphDatabase.driver(
                    config.NEO4J_URI,
                    auth=(config.NEO4J_USER, config.NEO4J_PASSWORD),
                    connection_timeout=10,
                    max_connection_pool_size=20,
                )
                driver.verify_connectivity()
                _service = GraphService(driver, config.NEO4J_DATABASE)
    return _service


# ----------------------------------------------------------------------
# 工具
# ----------------------------------------------------------------------

def ok(data=None, message="success"):
    return jsonify({"code": 0, "message": message, "data": data})


def fail(message, status=400):
    return jsonify({"code": 1, "message": str(message), "data": None}), status


def parse_types(raw_types):
    """relation_types 兼容中文标签 / 英文键 / 缺省全选。"""
    label_to_key = {v: k for k, v in scoring.TYPE_LABELS.items()}
    keys = []
    for t in raw_types or []:
        keys.append(label_to_key.get(t, t))
    valid = [k for k in keys if k in scoring.TYPE_COEFF_2HOP]
    return valid or list(scoring.TYPE_COEFF_2HOP.keys())


# 中间节点在画布数据中的键前缀：中间节点的键 = 类型前缀 + ID，不会与核心/目标专家的 scholar_id 撞上
MID_KEY_PREFIX = {"Scholar": "s", "Organization": "o", "Paper": "p", "ResearchField": "f"}

# 3 跳白名单链路的中文标签：这些路径只按结构化中间节点连线，不走 2 跳的文本解析分支
_3HOP_LABELS = {label for key, label in scoring.TYPE_LABELS.items()
                if key not in scoring.TYPE_COEFF_2HOP}


def _push_link(links: list, seen: set, a: str, b: str, rel: str, weight: float):
    """去重后追加一条画布连线。"""
    k = (a, b, rel)
    if k not in seen:
        seen.add(k)
        links.append({"source": a, "target": b, "rel": rel, "weight": round(weight, 3)})


def build_graph_payload(analysis: dict) -> dict:
    """把分析结果组装为前端关系图（放射状布局）的 nodes + links。

    节点的 id 只用来让连线找到两端的节点，不是显示用的名称：核心专家和关联专家用 scholar_id，
    中间节点用“类型前缀:名称”，名称只放在 name 字段里。图谱里有同名的专家（不同的人、同一个名字），
    如果按姓名区分，同名的两位会并成一个节点，与核心专家同名的还会顶掉核心专家（画布上就没有中心节点了）。
    """
    core = analysis["core_node"]
    core_id = core["scholar_id"]
    nodes = {
        core_id: {
            "id": core_id, "label": "Scholar", "is_core": True,
            "name": core.get("name"), "org": core.get("org"),
            "h_index": core.get("h_index"),
        }
    }
    links = []
    seen_links = set()
    for item in analysis["items"]:
        tid = item["scholar_id"]
        if tid not in nodes:   # 查询已排除核心专家自己；万一出现在榜单里，就沿用核心节点，不另画一个，更不能顶掉它
            nodes[tid] = {
                "id": tid, "label": "Scholar", "is_core": False,
                "name": item.get("name"), "org": item.get("org"),
                "h_index": item.get("h_index"),
                "score": item["strength_score"],
                "scholar_id": tid,
            }
        _collect_path_nodes(item, nodes, links, seen_links, core_id, tid)
    return {"nodes": list(nodes.values()), "links": links}


def _mid_key(v: dict) -> str:
    """中间节点在画布数据中的键：类型前缀 + ID；没有 ID 的旧格式数据退回用名称。
    图谱里有同名的学者，只按名称区分会把两个人并成一个节点。"""
    prefix = MID_KEY_PREFIX.get(v["label"], "x")
    ident = v.get("id")
    return f"{prefix}:{ident if ident not in (None, '') else (v.get('name') or '')}"


def _add_mid(nodes: dict, v: dict) -> str:
    """取出一个中间节点（图里还没有就新建），返回它的键。"""
    key = _mid_key(v)
    if key not in nodes:
        nodes[key] = {"id": key, "label": v["label"], "is_mid": True, "name": v.get("name") or ""}
    return key


def _collect_path_nodes(item: dict, nodes: dict, links: list, seen: set,
                        core_id: str, target_id: str):
    """从条目的代表路径中提取中间节点与边（含中间学者/机构/论文/方向）。

    路径里带着结构化的中间节点 via_nodes（类型、名称、ID），中间节点按 ID 区分。
    """
    for idx, p in enumerate(item["paths"][:2]):
        # 最强的一条路径一定画出，保证每位关联专家都连在图上；
        # 第二条备选路径只在权重 >= 0.3 时画，控制画布密度
        if idx > 0 and p["weight"] < 0.3:
            continue
        via = p.get("via_nodes") or []
        edges = p.get("edges") or []
        if p["indirect_type"] in _3HOP_LABELS:
            # 3 跳白名单链路：核心 → 中间节点（学者/机构）… → 目标，每段连线的类型取自路径的 edges
            if not via or len(via) != len(edges) - 1 or not all(v.get("name") for v in via):
                continue  # 缺少结构化中间节点或与边数对不上时不画，避免连错
            chain = [core_id] + [_add_mid(nodes, v) for v in via] + [target_id]
            for i, e in enumerate(edges):
                _push_link(links, seen, chain[i], chain[i + 1],
                           e.get("rel") or "RELATED", p["weight"])
        else:
            # 2 跳：核心 → 中间节点 → 目标，两段连线的类型由路径类型决定。
            # 中间节点取路径里的结构化字段；没有的旧格式数据按路径类型从描述文本里解析
            if via:
                mid_key = _add_mid(nodes, via[0])
            else:
                mid_name, mid_label = _extract_mid(p["indirect_type"], p["path_desc"])
                if mid_name is None:
                    continue
                mid_key = _add_mid(nodes, {"label": mid_label, "name": mid_name})
            _push_link(links, seen, core_id, mid_key, _edge_label_1(p["indirect_type"]), p["weight"])
            _push_link(links, seen, mid_key, target_id, _edge_label_2(p["indirect_type"]), p["weight"])


def _extract_mid(indirect_type: str, desc: str):
    """从旧格式 2 跳路径的描述文本中提取中间节点的名称与类型标签，返回 (名称, 标签)。

    只在路径没有结构化的 via_nodes 时才用。名称去掉首尾空格：“经由 某某（合作 … 篇）”里姓名前面带着一个空格。
    """
    if "经由" in desc:
        return desc[2:].split("（")[0].strip(), "Scholar"
    if "共同发表" in desc:
        name = desc.split("《")[1].split("》")[0].strip() if "《" in desc else None
        return name, "Paper"
    if "任职于" in desc or "求学于" in desc or "职教交叉" in desc:
        name = desc.split("【")[1].split("】")[0].strip() if "【" in desc else None
        return name, "Organization"
    if "研究方向" in desc:
        name = desc.split("【")[1].split("】")[0].strip() if "【" in desc else None
        return name, "ResearchField"
    return None, None


def _edge_label_1(t):
    return {"间接合作者": "COAUTHOR_WITH", "同论文合著": "PUBLISHED",
            "同机构同事": "WORKED_AT", "同校校友": "STUDIED_AT",
            "职教交叉关联": "WORKED_AT", "同方向同行": "RESEARCHES_IN"}.get(t, "RELATED")


def _edge_label_2(t):
    return {"间接合作者": "COAUTHOR_WITH", "同论文合著": "PUBLISHED",
            "同机构同事": "WORKED_AT", "同校校友": "STUDIED_AT",
            "职教交叉关联": "STUDIED_AT", "同方向同行": "RESEARCHES_IN"}.get(t, "RELATED")


# ----------------------------------------------------------------------
# 页面
# ----------------------------------------------------------------------

@app.before_request
def page_needs_login():
    """平台页面要先登录；/api 接口和静态文件不受影响。"""
    if request.endpoint == "index" and not session.get("user"):
        return redirect(url_for("login"))


@app.route("/")
def index():
    resp = make_response(render_template("index.html", user=session.get("user")))
    resp.headers["Cache-Control"] = "no-store"   # 退出登录后，浏览器的“后退”不应再显示平台页面
    return resp


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        if session.get("user"):
            return redirect(url_for("index"))
        resp = make_response(render_template("login.html"))
        resp.headers["Cache-Control"] = "no-store"
        return resp

    data = request.get_json(silent=True) or request.form
    name = str(data.get("username") or "").strip()
    password = str(data.get("password") or "")
    expected = config.WEB_USERS.get(name)
    # 用户名不存在和密码错误返回同一句话，不透露哪些用户名存在
    if expected is None or not hmac.compare_digest(expected.encode("utf-8"), password.encode("utf-8")):
        return fail("用户名或密码错误", 401)
    session.clear()
    session["user"] = name
    return ok({"user": name}, "登录成功")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return ok(message="已退出登录")


# ----------------------------------------------------------------------
# API
# ----------------------------------------------------------------------

@app.route("/api/health")
def health():
    try:
        get_service().run("RETURN 1 AS ok")
        return ok({"status": "up", "neo4j": config.NEO4J_URI})
    except Exception as e:  # noqa: BLE001
        return ok({"status": "down", "error": str(e)})


@app.route("/api/graph/overview")
def graph_overview():
    try:
        return ok(get_service().overview())
    except Exception as e:  # noqa: BLE001
        return fail(f"图库连接失败：{e}", 503)


@app.route("/api/scholars/search")
def scholars_search():
    kw = request.args.get("keyword", "")
    limit = min(int(request.args.get("limit", 10)), 30)
    try:
        return ok(get_service().search_scholars(kw, limit))
    except Exception as e:  # noqa: BLE001
        return fail(f"图库连接失败：{e}", 503)


@app.route("/api/scholars/representative")
def scholars_representative():
    out = []
    for sid in config.REPRESENTATIVE_SCHOLARS:
        try:
            s = get_service().get_scholar(sid)
            if s:
                out.append(s)
        except Exception:  # noqa: BLE001
            pass
    return ok(out)


@app.route("/api/scholar/<scholar_id>/indirect")
def scholar_indirect_get(scholar_id):
    """同一引擎的 GET 便捷形态（预案接口规划第 2 条）。"""
    types_raw = [t for t in request.args.get("types", "").split(",") if t]
    body = {
        "core_node_id": scholar_id,
        "relation_types": types_raw,
        "path_depth": request.args.get("depth", 2),
        "min_strength": request.args.get("min_strength", 0),
        "top_k": request.args.get("top_k", config.DEFAULT_TOP_K),
    }
    return _run_indirect_analysis(body)


@app.route("/api/v1/kg-construction/expert-indirect-relations/demo/structured-result",
           methods=["POST"])
def expert_indirect_relations():
    """主分析接口：输入条件 → 图谱推理 → structuredResult + provenance + rules。"""
    body = request.get_json(silent=True) or {}
    return _run_indirect_analysis(body)


def _run_indirect_analysis(body: dict):
    """POST 主接口与 GET 便捷形态共用的分析逻辑。"""
    core_id = (body.get("core_node_id") or "").strip()
    if not core_id:
        return fail("缺少必填参数 core_node_id（核心专家或人才节点 ID）")
    type_keys = parse_types(body.get("relation_types"))
    try:
        depth = int(body.get("path_depth") or 2)
    except (TypeError, ValueError):
        return fail("path_depth 仅支持 2 或 3")
    if depth not in (2, 3):
        return fail("path_depth 仅支持 2 或 3")
    min_strength = body.get("min_strength")
    if min_strength is None or min_strength == "":
        min_strength = 0.0
    try:
        min_strength = float(min_strength)
    except (TypeError, ValueError):
        return fail("min_strength 须为 0-100 的数字（与关联强度满分 100 同刻度，如 65 表示仅返回 65 分以上）")
    if not 0 <= min_strength <= 100:
        return fail("min_strength 只能输入 0-100 范围内的数字")
    try:
        top_k = min(int(body.get("top_k") or config.DEFAULT_TOP_K), config.MAX_TOP_K)
    except (TypeError, ValueError):
        top_k = config.DEFAULT_TOP_K

    try:
        svc = get_service()
        analysis = svc.indirect_analysis(
            core_id, type_keys, depth, min_strength, top_k, config.BEAM_PARAMS
        )
    except KeyError as e:
        return fail(str(e), 404)
    except Exception as e:  # noqa: BLE001
        return fail(f"图库连接失败：{e}", 503)

    data = {
        "structuredResult": {
            "coreNode": analysis["core_node"],
            "pathDepth": analysis["path_depth"],
            "summary": analysis["summary"],
            "items": analysis["items"],
            "graph": build_graph_payload(analysis),
        },
        "provenance": {
            "neo4j_uri": config.NEO4J_URI,
            "graph_scale": "13,052 节点 / 16,581 关系（12/19 MySQL 10/10 核验通过）",
            "trace_fields": ["source_table", "source_t_id"],
            "trace_note": "每条路径明细的 edges 数组携带 MySQL 源表与物理主键，可逐字段回查核验",
            "mysql_source": "183.240.141.251:3318 / gkx（只读账号）",
        },
        "rules": scoring.describe_rules(depth, config.BEAM_PARAMS),
    }
    return ok(data)


@app.route("/api/path/between")
def path_between():
    a = request.args.get("a", "").strip()
    b = request.args.get("b", "").strip()
    if not a or not b:
        return fail("缺少参数 a / b（两位专家的 scholar_id）")
    try:
        return ok(get_service().paths_between(a, b))
    except KeyError as e:
        return fail(str(e), 404)
    except Exception as e:  # noqa: BLE001
        return fail(f"图库连接失败：{e}", 503)


@app.route("/api/cypher", methods=["POST"])
def cypher_console():
    cy = (request.get_json(silent=True) or {}).get("cypher", "")
    if not cy.strip():
        return fail("缺少 cypher 查询语句")
    try:
        rows = get_service().read_only_cypher(cy)
    except ValueError as e:
        return fail(str(e))
    except Exception as e:  # noqa: BLE001
        return fail(f"执行失败：{e}", 503)
    return ok({"columns": list(rows[0].keys()) if rows else [], "rows": rows[:200]})


@app.route("/api/verification")
def verification():
    if not os.path.exists(config.VERIFICATION_JSON):
        return fail("未找到 verification_report.json", 404)
    with open(config.VERIFICATION_JSON, "r", encoding="utf-8") as f:
        return ok(json.load(f))


@app.errorhandler(404)
def not_found(_):
    return fail("接口不存在", 404)


if __name__ == "__main__":
    app.run(host=config.WEB_HOST, port=config.WEB_PORT, debug=False)
