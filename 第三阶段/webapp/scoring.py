# -*- coding: utf-8 -*-
"""
科技单节点间接关系 — 三层关联强度评分引擎（第二阶段前后端共用）

评分语言与第一阶段定稿完全一致，保证口径可延续、分数可与 12/19 核验报告互认：
  第一层 边权归一化      w(r) = 1 - e^(-c/3)          （仅 COAUTHOR_WITH 有天然强度度量）
  第二层 单路径传递权重  2 跳：乘法衰减 / 5 类固定系数
                        3 跳：白名单元路径 × 逐跳额外衰减 EXTRA_HOP_DECAY^(L-2)
  第三层 多路径饱和融合  StrengthScore = 100 × (1 - e^(-1.05 × W))，W = Σ 路径权重
  排序                  (strength_score, path_count, h_index) 降序（同分裁决）

第二阶段算法进阶（本文件新增，只影响 path_depth=3 的结果，不改动 2 跳定稿行为）：
  1. 3 跳不开放任意组合，仅允许 4 条白名单元路径（合作链延伸 / 跨机构同事链 /
     合作者引荐同事 / 跨校校友链），见 WHITELIST_3HOP；
  2. 3 跳路径在 2 跳口径基础上，每多一跳多乘一次 EXTRA_HOP_DECAY=0.90，
     保证“边强相同”时 3 跳路径天然排在 2 跳路径之后（绕远路不加分）；
  3. 3 跳枚举采用集束搜索（beam search），剪枝参数见 config.py，不暴露给前端。
"""

import math

# ----------------------------------------------------------------------
# 第一层：边权归一化
# ----------------------------------------------------------------------

def coauthor_edge_weight(co_paper_count: float) -> float:
    """合作边权 w = 1 - e^(-c/3)，c 为合著篇数。c<=0 时视为 1 篇。"""
    c = max(float(co_paper_count or 0), 1.0)
    return 1.0 - math.exp(-c / 3.0)


# ----------------------------------------------------------------------
# 第二层：单路径传递权重
# ----------------------------------------------------------------------

# 6 类 2 跳元路径的传递系数（第一阶段定稿口径，不得改动）
TYPE_COEFF_2HOP = {
    "indirect_coauthor": 0.90,   # 间接合作者（乘法衰减 0.90 × w1 × w2）
    "same_paper": 0.85,          # 同论文合著
    "same_org": 0.65,            # 同机构同事
    "same_school": 0.55,         # 同校校友
    "work_study_cross": 0.50,    # 职教交叉关联
    "same_field": 0.45,          # 同方向同行
}

# 中文标签（前端展示用）
TYPE_LABELS = {
    "indirect_coauthor": "间接合作者",
    "same_paper": "同论文合著",
    "same_org": "同机构同事",
    "same_school": "同校校友",
    "work_study_cross": "职教交叉关联",
    "same_field": "同方向同行",
    # 3 跳白名单新增类型
    "coauthor_chain3": "合作链延伸(3跳)",
    "org_chain3": "跨机构同事链(3跳)",
    "coauthor_org_chain3": "合作者引荐同事(3跳)",
    "school_chain3": "跨校校友链(3跳)",
}

# 3 跳逐跳额外衰减：每多一跳多乘 0.90，使 3 跳路径天然弱于同强度的 2 跳路径
EXTRA_HOP_DECAY = 0.90

# 3 跳白名单元路径。每条记录：
#   key          类型键
#   edges        边类型序列（COAUTHOR / WORKED / STUDIED；同事/校友链穿机构节点，为 4 条边）
#   rels         对应 Neo4j 关系类型序列
#   desc         业务含义说明（写入 rules 输出）
WHITELIST_3HOP = [
    {
        "key": "coauthor_chain3",
        "edges": ("COAUTHOR", "COAUTHOR", "COAUTHOR"),
        "rels": ("COAUTHOR_WITH", "COAUTHOR_WITH", "COAUTHOR_WITH"),
        "desc": "合作链延伸：s 的合作者的合作者（二度人脉引荐链）",
    },
    {
        "key": "org_chain3",
        "edges": ("WORKED", "WORKED", "WORKED", "WORKED"),
        "rels": ("WORKED_AT", "WORKED_AT", "WORKED_AT", "WORKED_AT"),
        "desc": "跨机构同事链：s 的同事 m 在另一机构的同事（穿过机构节点，排除直接同事）",
    },
    {
        "key": "coauthor_org_chain3",
        "edges": ("COAUTHOR", "WORKED", "WORKED"),
        "rels": ("COAUTHOR_WITH", "WORKED_AT", "WORKED_AT"),
        "desc": "合作者引荐同事：经合作者 m 任职机构桥接到该机构的同事 t",
    },
    {
        "key": "school_chain3",
        "edges": ("STUDIED", "STUDIED", "STUDIED", "STUDIED"),
        "rels": ("STUDIED_AT", "STUDIED_AT", "STUDIED_AT", "STUDIED_AT"),
        "desc": "跨校校友链：s 的校友 m 在另一学校的校友（穿过机构节点，排除同校）",
    },
]

# 各边类型的“单边传递系数”——3 跳混合路径按边类型逐边取系数
EDGE_TYPE_COEFF = {
    "COAUTHOR": 0.90,
    "WORKED": 0.65,
    "STUDIED": 0.55,
}


def path_weight_2hop(type_key: str, w1: float = 1.0, w2: float = 1.0) -> float:
    """2 跳路径权重（第一阶段定稿口径）。

    indirect_coauthor: 0.90 × w1 × w2（乘法衰减）
    其余 5 类:         固定系数，不随属性衰减
    """
    coeff = TYPE_COEFF_2HOP[type_key]
    if type_key == "indirect_coauthor":
        return coeff * float(w1) * float(w2)
    return coeff


def path_weight_3hop(edge_types, coauthor_counts) -> float:
    """3 跳白名单路径权重 = Π(边类型系数，同类型只计一次) × Π(合作边权) × 0.90^(L-2)。

    设计意图：
      · 同类型系数去重相乘——路径的“含金量”由它涉猎的关系种类决定；
      · 合作边仍按篇数衰减（w = 1 - e^(-c/3)），非合作边无天然强度不衰减；
      · 0.90^(L-2) 逐跳额外衰减，L=3 时即多乘一次 0.90。
    示例：全合作链 → 0.90 × w1w2w3 × 0.90 = 0.81·w1w2w3；
          全同事链 → 0.65 × 0.90 = 0.585；
          合作×同事 → 0.90 × 0.65 × 0.90 = 0.5265。
    """
    weight = 1.0
    for t in set(edge_types):
        weight *= EDGE_TYPE_COEFF[t]
    for c in coauthor_counts:
        weight *= coauthor_edge_weight(c)
    weight *= EXTRA_HOP_DECAY ** (len(edge_types) - 2)
    return weight


# ----------------------------------------------------------------------
# 第三层：多路径饱和融合与排序
# ----------------------------------------------------------------------

def saturation_score(w_sum: float) -> float:
    """StrengthScore = 100 × (1 - e^(-1.05 × W))，保留 1 位小数（与第一阶段一致）。"""
    return round(100.0 * (1.0 - math.exp(-1.05 * float(w_sum))), 1)


def rank_items(items: list) -> list:
    """(strength_score, path_count, h_index) 三键降序（同分裁决，与第一阶段一致）。"""
    return sorted(
        items,
        key=lambda x: (x["strength_score"], x["path_count"], x.get("h_index") or 0),
        reverse=True,
    )


def aggregate_paths(raw_paths: list, target_info: dict) -> dict:
    """把命中同一目标专家 t 的所有路径聚合为一个榜单条目。

    raw_paths: 每条含 indirect_type / weight / path_desc / edges(溯源明细)
    target_info: t 的基础信息（scholar_id / name / org / h_index ...）
    """
    w_sum = sum(p["weight"] for p in raw_paths)
    labels = sorted({TYPE_LABELS[p["indirect_type"]] for p in raw_paths})
    type_keys = sorted({p["indirect_type"] for p in raw_paths})
    paths_sorted = sorted(raw_paths, key=lambda p: p["weight"], reverse=True)
    item = dict(target_info)
    item.update(
        {
            "strength_score": saturation_score(w_sum),
            "w_sum": round(w_sum, 4),
            "path_count": len(raw_paths),
            "indirect_types": labels,
            "type_keys": type_keys,
            "paths": [
                {
                    "indirect_type": TYPE_LABELS[p["indirect_type"]],
                    "weight": round(p["weight"], 4),
                    "path_desc": p["path_desc"],
                    "edges": p.get("edges", []),
                    "via_nodes": p.get("via_nodes", []),  # 结构化中间节点：类型、名称、ID（画布连线用）
                }
                for p in paths_sorted[:5]  # 每个目标专家最多展开 5 条代表路径
            ],
        }
    )
    return item


# ----------------------------------------------------------------------
# 规则说明输出（前端“算法”页签与 API rules 字段共用）
# ----------------------------------------------------------------------

def describe_rules(path_depth: int, beam_params: dict = None) -> list:
    """生成本次分析应用的规则清单（可追溯、可解释）。"""
    rules = [
        {
            "rule": "边权归一化",
            "formula": "w(r) = 1 - e^(-c/3)",
            "desc": "仅 COAUTHOR_WITH 边按合著篇数衰减，其余边无天然强度度量不衰减",
        },
        {
            "rule": "2 跳传递系数",
            "formula": "间接合作 0.90×w1×w2；同论文合著 0.85；同机构同事 0.65；同校校友 0.55；职教交叉 0.50；同方向同行 0.45",
            "desc": "第一阶段 12/19 定稿口径，未改动",
        },
        {
            "rule": "多路径饱和融合",
            "formula": "StrengthScore = 100 × (1 - e^(-1.05 × Σ路径权重))",
            "desc": "边际递减：奖励“又多又强”，惩罚单纯数量堆叠",
        },
        {
            "rule": "排序规则",
            "formula": "ORDER BY strength_score DESC, path_count DESC, h_index DESC",
            "desc": "分数相同依次按支撑路径数、h 指数裁决",
        },
    ]
    if path_depth == 3:
        wl = "；".join(r["desc"] for r in WHITELIST_3HOP)
        rules.append(
            {
                "rule": "3 跳白名单元路径",
                "formula": "仅 4 条：合作链延伸 / 跨机构同事链 / 合作者引荐同事 / 跨校校友链",
                "desc": wl,
            }
        )
        rules.append(
            {
                "rule": "3 跳逐跳衰减",
                "formula": "路径权重 × 0.90^(L-2)，L 为跳数",
                "desc": "边强相同时 3 跳路径天然排在 2 跳之后（绕远路不加分）",
            }
        )
        rules.append(
            {
                "rule": "3 跳集束搜索剪枝",
                "formula": f"第1跳保留 Top {beam_params.get('beam_width')} 强直接节点；"
                           f"第2跳每节点保留 Top {beam_params.get('hop2_per_node')} 强边；"
                           f"路径总数上限 {beam_params.get('max_paths')}",
                "desc": "集束搜索 beam search：每跳只携带最强候选前进，控制计算规模",
            }
        )
    return rules
