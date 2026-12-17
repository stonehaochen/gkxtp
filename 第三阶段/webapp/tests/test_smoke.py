# -*- coding: utf-8 -*-
"""本地验证：打分公式单元测试 + Flask 接口冒烟测试（Mock 图数据，不需要真实 Neo4j）。

运行：cd webapp && python -m pytest tests/test_smoke.py -q
     或 python tests/test_smoke.py
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import scoring  # noqa: E402


# ----------------------------------------------------------------------
# 打分公式单元测试
# ----------------------------------------------------------------------

def test_edge_weight():
    assert abs(scoring.coauthor_edge_weight(3) - (1 - math.exp(-1))) < 1e-9   # ≈0.632
    assert abs(scoring.coauthor_edge_weight(10) - 0.9643) < 1e-3              # ≈0.964
    assert scoring.coauthor_edge_weight(79) > 0.9999                          # 逼近 1
    assert scoring.coauthor_edge_weight(0) == scoring.coauthor_edge_weight(1)


def test_2hop_weights_phase1_unchanged():
    # 第一阶段定稿口径必须原样保留
    assert abs(scoring.path_weight_2hop("indirect_coauthor", 1.0, 0.81) - 0.729) < 1e-9
    assert scoring.path_weight_2hop("same_paper") == 0.85
    assert scoring.path_weight_2hop("same_org") == 0.65
    assert scoring.path_weight_2hop("same_school") == 0.55
    assert scoring.path_weight_2hop("work_study_cross") == 0.50
    assert scoring.path_weight_2hop("same_field") == 0.45


def test_3hop_weights():
    w = lambda c: scoring.coauthor_edge_weight(c)
    # 全合作链：0.90 × w1w2w3 × 0.90
    got = scoring.path_weight_3hop(["COAUTHOR"] * 3, [79, 5, 10])
    expect = 0.81 * w(79) * w(5) * w(10)
    assert abs(got - expect) < 1e-9
    # 全同事链：0.65 × 0.90
    assert abs(scoring.path_weight_3hop(["WORKED"] * 3, []) - 0.585) < 1e-9
    # 合作×同事混合链：0.90 × 0.65 × 0.90 × w(c)
    got = scoring.path_weight_3hop(["COAUTHOR", "WORKED", "WORKED"], [20])
    assert abs(got - 0.9 * 0.65 * 0.9 * w(20)) < 1e-9
    # 3 跳必须弱于同强度的 2 跳（逐跳衰减生效）
    assert got < 0.90 * w(20)  # 对应 2 跳间接合作上限


def test_wangdong_kangfei_case():
    """复算 12/19 核验报告的算例：三条路径 → 饱和 → ≈83 分档。"""
    p1 = scoring.path_weight_2hop("indirect_coauthor", 1.0, w := scoring.coauthor_edge_weight(5))  # 0.729
    p2 = scoring.path_weight_2hop("indirect_coauthor", scoring.coauthor_edge_weight(10),
                                  scoring.coauthor_edge_weight(3))
    p3 = scoring.path_weight_2hop("same_field")
    W = p1 + p2 + p3
    score = scoring.saturation_score(W)
    assert abs(W - 1.7329) < 0.01 and 82 <= score <= 85, (W, score)


def test_saturation_monotonic_and_bounded():
    xs = [0.1, 0.5, 1.0, 2.0, 5.0, 50.0]
    ys = [scoring.saturation_score(x) for x in xs]
    assert all(a < b for a, b in zip(ys, ys[1:]))   # 单调
    assert ys[-1] <= 100 and ys[0] > 0


def test_rank_tiebreak():
    items = [
        {"strength_score": 79.3, "path_count": 2, "h_index": 62},
        {"strength_score": 79.3, "path_count": 5, "h_index": 40},
        {"strength_score": 83.2, "path_count": 3, "h_index": 10},
    ]
    ranked = scoring.rank_items(items)
    assert ranked[0]["strength_score"] == 83.2                    # 分数优先
    assert ranked[1]["path_count"] == 5                           # 同分比路径数
    assert ranked[2]["path_count"] == 2                           # h 指数不参与前两级


def test_whitelist_key_matching():
    """回归测试：Neo4j 关系类型必须正确归一化匹配白名单（修复过 COAUTHOR_WITH≠COAUTHOR 的 bug）。"""
    from graph_service import whitelist_key

    assert whitelist_key(("COAUTHOR_WITH", "COAUTHOR_WITH", "COAUTHOR_WITH")) == "coauthor_chain3"
    assert whitelist_key(("COAUTHOR_WITH", "WORKED_AT", "WORKED_AT")) == "coauthor_org_chain3"
    assert whitelist_key(("WORKED_AT",) * 4) == "org_chain3"      # 同事链穿机构，4 条边
    assert whitelist_key(("STUDIED_AT",) * 4) == "school_chain3"
    assert whitelist_key(("PUBLISHED", "RESEARCHES_IN", "WORKED_AT")) is None  # 非白名单组合
    assert whitelist_key(("STUDIED_AT", "WORKED_AT", "WORKED_AT")) is None     # 混合不在白名单
    assert whitelist_key(("WORKED_AT", "WORKED_AT", "COAUTHOR_WITH")) == "coauthor_org_chain3"  # 顺序无关


def test_rules_describe():
    r2 = scoring.describe_rules(2)
    r3 = scoring.describe_rules(3, {"beam_width": 25, "hop2_per_node": 30, "max_paths": 4000})
    assert all("3 跳" not in x["rule"] for x in r2)
    assert any("集束" in x["rule"] for x in r3) and len(r3) > len(r2)


def test_two_hop_paths_carry_structured_bridge_nodes():
    """2 跳原始路径也要带结构化的中间节点（类型、名称、ID）：画布按 ID 区分中间节点，不再靠解析描述文本。"""
    import graph_service as gs

    parse = gs.GraphService._parse_2hop_row
    r = parse("indirect_coauthor", {"t_id": "t1", "t_name": "T", "t_org": "某大学", "t_h_index": 1,
                                    "t_academician": 0, "t_papers": 1, "t_citations": 1,
                                    "m_id": "m1", "via_name": "王建华", "c1": 3, "c2": 5})
    assert r["via_nodes"] == [{"label": "Scholar", "name": "王建华", "id": "m1"}]
    assert r["path_desc"] == "经由 王建华（合作 3+5 篇）"
    row = {"t_id": "t1", "t_name": "T", "t_org": "某大学", "t_h_index": 1, "t_academician": 0,
           "t_papers": 1, "t_citations": 1, "m_id": "x1", "via_name": "X"}
    for key, label in (("same_paper", "Paper"), ("same_org", "Organization"), ("same_school", "Organization"),
                       ("work_study_cross", "Organization"), ("same_field", "ResearchField")):
        assert parse(key, row)["via_nodes"] == [{"label": label, "name": "X", "id": "x1"}], key
    # 论文没有中文名时名称为空，但仍然有 ID
    assert parse("same_paper", dict(row, via_name=None))["via_nodes"] == [{"label": "Paper", "name": None, "id": "x1"}]


def test_three_hop_raw_builds_via_nodes():
    """3 跳原始路径须携带结构化中间节点 via_nodes（画布连线依据），各白名单链路的节点类型、ID 正确。"""
    import graph_service as gs

    row = {"t_id": "t1", "t_name": "T", "t_org": "某大学", "t_h_index": 20, "t_academician": 0,
           "t_papers": 9, "t_citations": 99, "m1_name": "乙", "m2_name": "丙",
           "o1_name": "A校", "o2_name": "B校", "c1": 3, "c2": 3, "c3": 3}
    chains = {
        "coauthor_chain3": ["乙", "丙", "T"],        # 学者 → 学者
        "org_chain3": ["A校", "乙", "B校"],          # 机构 → 学者 → 机构
        "coauthor_org_chain3": ["乙", "A校", "T"],   # 学者 → 机构
        "school_chain3": ["A校", "乙", "B校"],       # 机构 → 学者 → 机构
    }
    chain_ids = {                                 # 与 chain 按位对应的节点 ID
        "coauthor_chain3": ["m_b", "m_c", "t1"],
        "org_chain3": ["org_a", "m_b", "org_b"],
        "coauthor_org_chain3": ["m_b", "org_a", "t1"],
        "school_chain3": ["org_a", "m_b", "org_b"],
    }
    asked = {}

    class Fake(gs.GraphService):
        def __init__(self):
            super().__init__(driver=None)

        def run(self, cypher, **params):
            if "LIMIT $bw" in cypher:
                return [{"mid": "m_a", "name": "甲"}, {"mid": "m_b", "name": "乙"}]
            for key, cy in gs.GraphService.QUERY_3HOP.items():
                if cy == cypher:
                    asked[key] = params
                    return [dict(row, chain=chains[key], chain_ids=chain_ids[key])]
            raise AssertionError("unexpected cypher")

    svc = Fake()
    paths = {p["indirect_type"]: p for p in
             svc.three_hop_raw("4384i7ov", {"beam_width": 25, "hop2_per_node": 30, "max_paths": 4000})}
    via = {k: [(v["label"], v["name"], v["id"]) for v in p["via_nodes"]] for k, p in paths.items()}
    assert via["coauthor_chain3"] == [("Scholar", "乙", "m_b"), ("Scholar", "丙", "m_c")]
    assert via["org_chain3"] == [("Organization", "A校", "org_a"), ("Scholar", "乙", "m_b"),
                                 ("Organization", "B校", "org_b")]
    assert via["coauthor_org_chain3"] == [("Scholar", "乙", "m_b"), ("Organization", "A校", "org_a")]
    assert via["school_chain3"] == [("Organization", "A校", "org_a"), ("Scholar", "乙", "m_b"),
                                    ("Organization", "B校", "org_b")]
    # 中间节点数恒比边数少 1，画布据此逐段连线
    assert all(len(p["via_nodes"]) == len(p["edges"]) - 1 for p in paths.values())
    # 四条查询都同时取回中间节点的 ID
    assert all("AS chain_ids" in cy for cy in gs.GraphService.QUERY_3HOP.values())
    # 合作链查询不得再依赖“第一位候选合作者”的名字参数（此前每条路径都记成同一个人）
    assert "m1names" not in gs.GraphService.QUERY_3HOP["coauthor_chain3"]
    assert "m1names" not in asked["coauthor_chain3"]
    assert asked["coauthor_chain3"]["m1ids"] == ["m_a", "m_b"]
    # 聚合后的榜单路径也要带出 via_nodes（含 ID）
    item = scoring.aggregate_paths([paths["org_chain3"]], paths["org_chain3"]["target"])
    assert item["paths"][0]["via_nodes"][0] == {"label": "Organization", "name": "A校", "id": "org_a"}


def test_three_hop_paths_are_deduplicated_by_bridge_ids():
    """3 跳路径去重按中间节点的 ID 比较（回归：曾按名称比较，同名的两个人被并成一条路径，
    路径数和分数都少算）。"""
    import graph_service as gs

    row = {"t_id": "t1", "t_name": "T", "t_org": "某大学", "t_h_index": 20, "t_academician": 0,
           "t_papers": 9, "t_citations": 99, "m1_name": "乙", "m2_name": "丙"}
    chain = ["乙", "丙", "T"]       # 两位都叫“乙”的合作者，经同一位“丙”通向同一位目标

    class Fake(gs.GraphService):
        def __init__(self, rows):
            super().__init__(driver=None)
            self.rows = rows

        def run(self, cypher, **params):
            if "LIMIT $bw" in cypher:
                return [{"mid": "m_b", "name": "乙"}]
            return self.rows if cypher == gs.GraphService.QUERY_3HOP["coauthor_chain3"] else []

    beam = {"beam_width": 25, "hop2_per_node": 30, "max_paths": 4000}
    two_people = [dict(row, chain=chain, chain_ids=["jia_1", "bing", "t1"], c1=3, c2=3, c3=3),
                  dict(row, chain=chain, chain_ids=["jia_2", "bing", "t1"], c1=3, c2=3, c3=3)]
    assert len(Fake(two_people).three_hop_raw("4384i7ov", beam)) == 2
    same_person_twice = [two_people[0], dict(two_people[0], c1=5)]
    kept = Fake(same_person_twice).three_hop_raw("4384i7ov", beam)
    assert len(kept) == 1 and kept[0]["edges"][0]["co_paper_count"] == 5     # 同一条路径出现两次，留权重最高的一条
    # 没有 chain_ids 的旧格式结果行：退回按名称比较
    assert len(Fake([dict(r, chain_ids=None) for r in two_people]).three_hop_raw("4384i7ov", beam)) == 1


def test_3hop_graph_payload_follows_via_nodes():
    """画布连线必须按结构化中间节点生成（回归：曾按描述文本解析，3 跳结果 0 连线或连错）。"""
    import app as app_module

    def item(sid, name, path, extra=None):
        paths = [path] + ([extra] if extra else [])
        return dict(T_INFO(name, "某大学", 30), scholar_id=sid, strength_score=42.5, paths=paths)

    org_chain = {"indirect_type": "跨机构同事链(3跳)", "weight": 0.5265,
                 "path_desc": "跨机构同事链：【大连理工大学】同事 甲 → 【东北大学】的 王强",
                 "via_nodes": [{"label": "Organization", "name": "大连理工大学"},
                               {"label": "Scholar", "name": "甲"},
                               {"label": "Organization", "name": "东北大学"}],
                 "edges": [{"rel": "WORKED_AT"}] * 4}
    bridge = {"indirect_type": "合作者引荐同事(3跳)", "weight": 0.5,
              "path_desc": "合作者引荐：合作者 乙（合作 9 篇）任职于【清华大学】，其同事 李四",
              "via_nodes": [{"label": "Scholar", "name": "乙"},
                            {"label": "Organization", "name": "清华大学"}],
              "edges": [{"rel": "COAUTHOR_WITH"}, {"rel": "WORKED_AT"}, {"rel": "WORKED_AT"}]}

    g = app_module.build_graph_payload(
        {"core_node": CORE, "items": [item("t1", "王强", org_chain), item("t2", "李四", bridge)]})
    assert {n["id"] for n in g["nodes"]} >= {
        "4384i7ov", "t1", "t2", "o:大连理工大学", "s:甲", "o:东北大学", "s:乙", "o:清华大学"}
    rels = {(l["source"], l["target"]): l["rel"] for l in g["links"]}
    assert rels == {
        ("4384i7ov", "o:大连理工大学"): "WORKED_AT", ("o:大连理工大学", "s:甲"): "WORKED_AT",
        ("s:甲", "o:东北大学"): "WORKED_AT", ("o:东北大学", "t1"): "WORKED_AT",
        ("4384i7ov", "s:乙"): "COAUTHOR_WITH", ("s:乙", "o:清华大学"): "WORKED_AT",
        ("o:清华大学", "t2"): "WORKED_AT",
    }
    # 中间节点与边数对不上的路径不画；没有 via_nodes 的旧格式路径也不再按 2 跳文本误连
    broken = dict(org_chain, edges=[{"rel": "WORKED_AT"}] * 3)
    legacy = {k: v for k, v in bridge.items() if k != "via_nodes"}
    for path in (broken, legacy):
        g = app_module.build_graph_payload({"core_node": CORE, "items": [item("t2", "李四", path)]})
        assert g["links"] == [], path["indirect_type"]

    # 弱路径：每位关联专家最强的一条路径一定画出（否则节点在图上没有连线）；
    # 第二条备选路径仍然要权重 >= 0.3 才画
    weak = dict(bridge, weight=0.12, indirect_type="间接合作者",
                via_nodes=[{"label": "Scholar", "name": "丙"}],
                edges=[{"rel": "COAUTHOR_WITH"}, {"rel": "COAUTHOR_WITH"}])
    strong = dict(weak, weight=0.6, via_nodes=[{"label": "Scholar", "name": "丁"}])
    g = app_module.build_graph_payload({"core_node": CORE, "items": [item("t3", "赵六", weak)]})
    assert [(l["source"], l["target"]) for l in g["links"]] == [("4384i7ov", "s:丙"), ("s:丙", "t3")]
    g = app_module.build_graph_payload({"core_node": CORE, "items": [item("t4", "钱七", strong, extra=weak)]})
    assert [(l["source"], l["target"]) for l in g["links"]] == [("4384i7ov", "s:丁"), ("s:丁", "t4")]   # 第二条弱路径不画
    assert all(n["id"] != "s:丙" for n in g["nodes"])


def test_graph_payload_tells_same_name_experts_apart():
    """同名的专家必须是不同的节点（回归：曾按姓名区分节点，同名的两位并成一个，
    与核心专家同名的关联专家还把核心专家顶掉，画布上就没有中心节点了）。"""
    import app as app_module

    core = dict(CORE, scholar_id="063j0n52", name="刘芳", org="广西大学")
    cross = {"indirect_type": "职教交叉关联", "weight": 0.6,
             "path_desc": "职教交叉于【广西大学】（我任职、对方求学）", "edges": [], "via_nodes": []}
    bridge = {"indirect_type": "间接合作者", "weight": 0.5,
              "path_desc": "经由 刘芳（合作 3+2 篇）", "edges": [], "via_nodes": []}

    def item(sid, name, score, path=cross):
        return dict(T_INFO(name, "某大学", 30), scholar_id=sid, strength_score=score, paths=[path])

    g = app_module.build_graph_payload({"core_node": core, "items": [
        item("705m6v41", "刘芳", 80.0),                       # 与核心专家同名，是另一个人
        item("a1", "许凤", 70.0), item("a2", "许凤", 60.0),    # 两位同名的关联专家
        item("b1", "陈晓", 55.0, bridge),                     # 经由一位同样叫“刘芳”的合作者
    ]})
    cores = [n for n in g["nodes"] if n.get("is_core")]
    assert [(n["id"], n["name"], n["org"]) for n in cores] == [("063j0n52", "刘芳", "广西大学")]
    experts = {n["id"]: n for n in g["nodes"] if n["label"] == "Scholar" and not n.get("is_mid")}
    assert set(experts) == {"063j0n52", "705m6v41", "a1", "a2", "b1"}
    assert [experts[k]["name"] for k in ("705m6v41", "a1", "a2")] == ["刘芳", "许凤", "许凤"]
    assert [experts[k]["score"] for k in ("705m6v41", "a1", "a2")] == [80.0, 70.0, 60.0]
    mids = [n for n in g["nodes"] if n.get("is_mid")]
    assert [n["name"] for n in mids if n["label"] == "Organization"] == ["广西大学"]
    bridges = [n for n in mids if n["label"] == "Scholar"]
    # 旧格式路径的中间节点从描述文本解析，姓名前面那个空格已去掉
    assert len(bridges) == 1 and bridges[0]["name"] == "刘芳" and bridges[0]["id"] not in experts
    bridge_id = bridges[0]["id"]
    assert len(g["nodes"]) == 7   # 核心 1 + 关联专家 4 + 中间节点 2
    # 每条连线的两端都是图里有的节点；每位关联专家都经自己的中间节点连到核心专家
    ids = {n["id"] for n in g["nodes"]}
    assert all(l["source"] in ids and l["target"] in ids for l in g["links"])
    rels = {(l["source"], l["target"]) for l in g["links"]}
    assert rels == {("063j0n52", "o:广西大学"), ("063j0n52", bridge_id), (bridge_id, "b1"),
                    * [("o:广西大学", t) for t in ("705m6v41", "a1", "a2")]}

    # 万一榜单里出现核心专家自己：仍然只有一个核心节点，不会被顶掉
    g = app_module.build_graph_payload({"core_node": core, "items": [item("063j0n52", "刘芳", 50.0)]})
    drawn = [(n["id"], n.get("is_core")) for n in g["nodes"] if n["label"] == "Scholar" and not n.get("is_mid")]
    assert drawn == [("063j0n52", True)]


def test_graph_payload_tells_same_name_bridges_apart():
    """同名的中间节点必须是不同的节点（回归：中间节点曾按名称区分，同名的两个人并成一个）。"""
    import app as app_module

    def hop2(bridge_id, name="刘芳"):
        return {"indirect_type": "间接合作者", "weight": 0.6, "path_desc": f"经由 {name}（合作 3+2 篇）",
                "edges": [], "via_nodes": [{"label": "Scholar", "name": name, "id": bridge_id}]}

    def hop3(person_id, name="刘芳"):
        return {"indirect_type": "跨机构同事链(3跳)", "weight": 0.5265, "path_desc": "跨机构同事链：…",
                "via_nodes": [{"label": "Organization", "name": "A校", "id": "org_a"},
                              {"label": "Scholar", "name": name, "id": person_id},
                              {"label": "Organization", "name": "B校", "id": "org_b"}],
                "edges": [{"rel": "WORKED_AT"}] * 4}

    def item(sid, name, path):
        return dict(T_INFO(name, "某大学", 30), scholar_id=sid, strength_score=50.0, paths=[path])

    g = app_module.build_graph_payload({"core_node": CORE, "items": [
        item("t1", "甲", hop2("liu_1")),      # 两位都叫“刘芳”的合作者，是两个不同的人
        item("t2", "乙", hop2("liu_2")),
        item("t3", "丙", hop3("liu_2")),      # 与 t2 的桥接者是同一个人，共用一个节点
        item("t4", "丁", hop3("liu_3")),      # 第三位“刘芳”
    ]})
    lius = [n for n in g["nodes"] if n["name"] == "刘芳"]
    assert sorted(n["id"] for n in lius) == ["s:liu_1", "s:liu_2", "s:liu_3"]
    assert all(n["is_mid"] and n["label"] == "Scholar" for n in lius)
    assert {n["id"] for n in g["nodes"] if n.get("is_mid")} == {
        "s:liu_1", "s:liu_2", "s:liu_3", "o:org_a", "o:org_b"}
    assert {(l["source"], l["target"]) for l in g["links"]} == {
        ("4384i7ov", "s:liu_1"), ("s:liu_1", "t1"),
        ("4384i7ov", "s:liu_2"), ("s:liu_2", "t2"),
        ("4384i7ov", "o:org_a"), ("o:org_a", "s:liu_2"), ("s:liu_2", "o:org_b"), ("o:org_b", "t3"),
        ("o:org_a", "s:liu_3"), ("s:liu_3", "o:org_b"), ("o:org_b", "t4"),
    }

    # 没有 ID 的中间节点（旧格式数据）退回按名称：从描述文本解析出来的和 via_nodes 里带的指向同一个节点，名称不带空格
    g = app_module.build_graph_payload({"core_node": CORE, "items": [item("t1", "甲", {
        "indirect_type": "间接合作者", "weight": 0.6, "path_desc": "经由 刘芳（合作 3+2 篇）", "edges": []})]})
    mids = [n for n in g["nodes"] if n.get("is_mid")]
    assert [(n["id"], n["name"]) for n in mids] == [("s:刘芳", "刘芳")]


# ----------------------------------------------------------------------
# Flask 冒烟测试（Mock 图服务）
# ----------------------------------------------------------------------

CORE = {"scholar_id": "4384i7ov", "name": "王栋", "name_en": "Wang Dong",
        "org": "大连理工大学", "h_index": 70, "is_academician": 0,
        "papers": 300, "citations": 9000, "bio": None,
        "source_table": "dwd_scholar", "source_t_id": "1"}

T_INFO = lambda n, org, h: {"scholar_id": n, "name": n, "org": org, "h_index": h,
                            "is_academician": 0, "papers": 100, "citations": 3000}


def _mk_service():
    import graph_service as gs

    class FakeService(gs.GraphService):
        def __init__(self):
            super().__init__(driver=None)

        def run(self, cypher, **params):
            return [{"ok": 1}]

        def overview(self):
            return {
                "node_types": [{"label": "Scholar", "count": 5000}],
                "rel_types": [{"label": "WORKED_AT", "count": 5891}],
                "node_total": 13052, "rel_total": 16581,
            }

        def search_scholars(self, kw, limit=10):
            return [{"scholar_id": "4384i7ov", "name": "王栋", "org": "大连理工大学",
                     "h_index": 70, "is_academician": 0}] if "王" in kw or "4384" in kw else []

        def get_scholar(self, sid):
            return CORE if sid == "4384i7ov" else None

        def direct_neighbors(self, sid):
            return [{"label": "Scholar", "mid": "x1", "name": "甲", "rel": "COAUTHOR_WITH"}] * 8

        def two_hop_raw(self, sid, type_keys=None):
            t = T_INFO("康飞", "大连理工大学", 55)
            return [
                {"indirect_type": "indirect_coauthor", "weight": 0.90 * 1.0 * scoring.coauthor_edge_weight(5),
                 "path_desc": "经由 郑明毅（合作 79+5 篇）", "edges": [], "target": t},
                {"indirect_type": "indirect_coauthor", "weight": 0.90 * scoring.coauthor_edge_weight(10) * scoring.coauthor_edge_weight(3),
                 "path_desc": "经由 合作者乙（合作 10+3 篇）", "edges": [], "target": t},
                {"indirect_type": "same_field", "weight": 0.45,
                 "path_desc": "共同研究方向【能量储存材料】", "edges": [], "target": t},
                {"indirect_type": "same_paper", "weight": 0.85,
                 "path_desc": "共同发表《某论文》", "edges": [], "target": T_INFO("杨凤林", "大连理工大学", 76)},
            ]

        def three_hop_raw(self, sid, beam):
            t = T_INFO("蒋百灵", "西安理工大学", 48)
            return [{"indirect_type": "coauthor_chain3",
                     "weight": scoring.path_weight_3hop(["COAUTHOR"] * 3, [79, 5, 10]),
                     "path_desc": "郑明毅 → 桥接者 → 蒋百灵（3 跳白名单链路）",
                     "edges": [{"rel": "COAUTHOR_WITH"}] * 3,
                     "via_nodes": [{"label": "Scholar", "name": "郑明毅"},
                                   {"label": "Scholar", "name": "桥接者"}],
                     "target": t}]

        def paths_between(self, a, b):
            return {"scholar_a": CORE, "scholar_b": T_INFO("康飞", "大连理工大学", 55),
                    "strength_score": 72.4, "path_count": 1, "paths": []}

    return FakeService()


def test_login_page_gate():
    """平台页面要登录后才能打开，账号在 config.WEB_USERS；登录只管页面，静态文件不受影响。"""
    import app as app_module

    c = app_module.app.test_client()
    name, password = next(iter(app_module.config.WEB_USERS.items()))

    # 未登录：首页跳到登录页；登录页本身和静态文件能打开
    r = c.get("/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/login")
    r = c.get("/login")
    assert r.status_code == 200 and 'id="login-form"' in r.get_data(as_text=True)
    assert c.get("/static/css/style.css").status_code == 200

    # 密码错误、用户名不存在：同一句提示（不透露哪些用户名存在），HTTP 401，仍然进不去首页
    for body in ({"username": name, "password": password + "0"}, {"username": "no-such-user", "password": "x"}):
        r = c.post("/login", json=body)
        assert r.status_code == 401 and r.get_json() == {"code": 1, "message": "用户名或密码错误", "data": None}
    assert c.get("/").status_code == 302

    # 登录成功：用户名两端的空格不算；之后能打开首页，首页带着用户名，且不允许浏览器缓存
    r = c.post("/login", json={"username": f"  {name} ", "password": password})
    assert r.status_code == 200 and r.get_json()["data"]["user"] == name
    r = c.get("/")
    assert r.status_code == 200 and name.encode() in r.data and "平台总览".encode() in r.data
    assert r.headers["Cache-Control"] == "no-store"
    # 已登录时再访问登录页：直接回首页
    assert c.get("/login").status_code == 302

    # 退出登录后进不去；表单方式提交也能登录
    assert c.post("/logout").get_json()["code"] == 0
    assert c.get("/").status_code == 302
    assert c.post("/login", data={"username": name, "password": password}).get_json()["code"] == 0
    assert c.get("/").status_code == 200


def test_flask_smoke():
    os.environ["TESTING"] = "1"
    import app as app_module

    app_module._service = _mk_service()
    app_module.get_service = lambda: app_module._service
    c = app_module.app.test_client()

    # 登录只管页面入口：接口不登录也能调用
    r = c.get("/api/graph/overview")
    assert r.get_json()["data"]["node_total"] == 13052
    r = c.get("/api/scholars/search?keyword=王栋")
    assert r.get_json()["data"][0]["name"] == "王栋"

    # 平台页面要先登录
    name, password = next(iter(app_module.config.WEB_USERS.items()))
    assert c.post("/login", json={"username": name, "password": password}).get_json()["code"] == 0
    r = c.get("/")
    assert r.status_code == 200 and "科技单节点间接关系".encode() in r.data

    # 主接口：2 跳（复算算例：康飞 3 条路径 → 83 分档）
    r = c.post("/api/v1/kg-construction/expert-indirect-relations/demo/structured-result",
               json={"core_node_id": "4384i7ov", "path_depth": 2, "min_strength": 0.0})
    j = r.get_json()
    assert j["code"] == 0
    sr = j["data"]["structuredResult"]
    kangfei = [x for x in sr["items"] if x["name"] == "康飞"][0]
    assert 82 <= kangfei["strength_score"] <= 85 and kangfei["path_count"] == 3
    assert j["data"]["rules"] and j["data"]["provenance"]["neo4j_uri"].startswith("bolt://")
    assert sr["graph"]["nodes"] and sr["graph"]["links"]

    # 主接口：3 跳 + 中文标签入参 + 阈值过滤
    r = c.post("/api/v1/kg-construction/expert-indirect-relations/demo/structured-result",
               json={"core_node_id": "4384i7ov", "relation_types": ["学术关联"],
                     "path_depth": 3, "min_strength": 0.3})
    j = r.get_json()
    assert j["code"] == 0
    assert j["data"]["structuredResult"]["pathDepth"] == 3
    assert any("集束" in x["rule"] for x in j["data"]["rules"])
    # 3 跳链路必须在画布数据中生成连线（回归：曾因标签“3跳”无空格而全部漏画）
    g3 = j["data"]["structuredResult"]["graph"]
    assert {(l["source"], l["target"]): l["rel"] for l in g3["links"]} == {
        ("4384i7ov", "s:郑明毅"): "COAUTHOR_WITH", ("s:郑明毅", "s:桥接者"): "COAUTHOR_WITH",
        ("s:桥接者", "蒋百灵"): "COAUTHOR_WITH"}

    # 参数校验
    assert c.post("/api/v1/kg-construction/expert-indirect-relations/demo/structured-result",
                  json={}).get_json()["code"] == 1
    assert c.post("/api/v1/kg-construction/expert-indirect-relations/demo/structured-result",
                  json={"core_node_id": "4384i7ov", "path_depth": 5}).get_json()["code"] == 1
    assert c.post("/api/v1/kg-construction/expert-indirect-relations/demo/structured-result",
                  json={"core_node_id": "4384i7ov", "min_strength": 150}).get_json()["code"] == 1
    # 0~100 口径：65 分阈值合法（关联强度满分为 100）
    assert c.post("/api/v1/kg-construction/expert-indirect-relations/demo/structured-result",
                  json={"core_node_id": "4384i7ov", "min_strength": 65}).get_json()["code"] == 0

    # GET 便捷形态与双专家核查
    r = c.get("/api/scholar/4384i7ov/indirect?depth=2&min_strength=0.6")
    assert r.get_json()["code"] == 0
    r = c.get("/api/path/between?a=4384i7ov&b=kangfei")
    assert r.get_json()["data"]["strength_score"] == 72.4

    # 只读 Cypher：写操作拦截
    assert c.post("/api/cypher", json={"cypher": "CREATE (n)"}).get_json()["code"] == 1
    assert c.post("/api/cypher", json={"cypher": "MATCH (n) RETURN n LIMIT 5"}).get_json()["code"] == 0

    # 退出登录后，平台页面又进不去了
    assert c.post("/logout").get_json()["code"] == 0
    assert c.get("/").status_code == 302


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print(f"PASS {fn.__name__}")
    print(f"\n全部 {len(fns)} 个测试通过 ✅")
