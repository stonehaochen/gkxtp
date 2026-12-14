"""
第三阶段：科技单节点间接关系 — MySQL 真实业务图谱抽取脚本 (ETL)

从课程 MySQL `gkx` 库抽取 4 类实体与 5 类关系的完整闭合业务图谱，导出标准 CSV 至 ../import/：
  实体（4类）：
    1. Scholar       <- dwd_scholar (+ dwd_scholar_talent_flag 院士标识补全)
    2. Organization  <- dwd_scholar_work_experience / dwd_scholar_education_background / dwd_scholar
                        (+ dwd_org_heis_info / dwd_research_institute_base_info / dwd_forg_university_org_info 属性补全)
    3. Paper         <- dwd_scholar_papers (经 dwd_scholar_paper_relation 内连接)
    4. ResearchField <- dwd_scholar_research_direction (按分号拆分为标准化研究方向实体)
  关系（5类）：
    1. COAUTHOR_WITH <- dwd_scholar_coauthor (Scholar -> Scholar，双端闭合去重，保留真实 MySQL t_id/id)
    2. WORKED_AT     <- dwd_scholar_work_experience (+ dwd_scholar 现任机构补齐，明确标注 source_table)
    3. STUDIED_AT    <- dwd_scholar_education_background
    4. PUBLISHED     <- dwd_scholar_paper_relation (内连接 dwd_scholar_papers)
    5. RESEARCHES_IN <- dwd_scholar_research_direction

每条实体与关系均保留 MySQL 源表主键 (source_t_id / record_id) 与 source_table，确保 100% 可回查核验。
"""

import csv
import json
import math
import os
import re
import time
from collections import defaultdict
from datetime import datetime

import pymysql

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PHASE3_DIR = os.path.dirname(SCRIPT_DIR)
IMPORT_DIR = os.path.join(PHASE3_DIR, "import")
os.makedirs(IMPORT_DIR, exist_ok=True)


def load_dotenv(path: str) -> None:
    """轻量读取 .env 文件（不覆盖已有环境变量）。"""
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

MYSQL_CONFIG = {
    "host": os.environ.get("GKX_MYSQL_HOST", "183.240.141.251"),
    "port": int(os.environ.get("GKX_MYSQL_PORT", "3318")),
    "user": os.environ.get("GKX_MYSQL_USER", "gkx_reader_zp"),
    "password": os.environ.get("GKX_MYSQL_PASSWORD", ""),
    "database": os.environ.get("GKX_MYSQL_DB", "gkx"),
    "charset": "utf8mb4",
    "connect_timeout": 15,
    "read_timeout": 120,
}

# 代表性国内头部高校作为核心种子机构，兼顾多机构流动与跨校合作网络密度
SEED_ORGS = [
    "清华大学",
    "北京大学",
    "浙江大学",
    "上海交通大学",
    "复旦大学",
    "中国科学技术大学",
    "南京大学",
    "哈尔滨工业大学",
    "中山大学",
    "华中科技大学",
    "武汉大学",
    "西安交通大学",
    "北京航空航天大学",
    "同济大学",
    "中国科学院大学",
    "中国人民大学",
    "北京师范大学",
    "东南大学",
    "南开大学",
    "天津大学",
]

# 机构名称标准化规则（合并明显别称/括号后缀噪声，保留原始名称可追溯）
ORG_ALIAS_MAP = {
    "清华": "清华大学",
    "北大": "北京大学",
    "浙大": "浙江大学",
    "上交大": "上海交通大学",
    "中科大": "中国科学技术大学",
    "国科大": "中国科学院大学",
    "哈工大": "哈尔滨工业大学",
    "北航": "北京航空航天大学",
    "华科": "华中科技大学",
    "Tsinghua University": "清华大学",
    "Peking University": "北京大学",
    "Zhejiang University": "浙江大学",
    "Shanghai Jiao Tong University": "上海交通大学",
    "Fudan University": "复旦大学",
    "University of Science and Technology of China": "中国科学技术大学",
    "Nanjing University": "南京大学",
    "Harbin Institute of Technology": "哈尔滨工业大学",
    "Sun Yat-sen University": "中山大学",
    "Huazhong University of Science and Technology": "华中科技大学",
    "Wuhan University": "武汉大学",
    "Xi'an Jiaotong University": "西安交通大学",
    "Beihang University": "北京航空航天大学",
    "Tongji University": "同济大学",
    "University of Chinese Academy of Sciences": "中国科学院大学",
    "Renmin University of China": "中国人民大学",
    "Beijing Normal University": "北京师范大学",
    "Southeast University": "东南大学",
    "Nankai University": "南开大学",
    "Tianjin University": "天津大学",
}


def clean_str(val) -> str:
    if val is None:
        return ""
    return " ".join(str(val).replace("\r", " ").replace("\n", " ").split()).strip()


def normalize_org_key(name_zh: str, name_en: str) -> str:
    zh = clean_str(name_zh)
    en = clean_str(name_en)
    raw = zh if zh else en
    if not raw:
        return ""
    if raw in ORG_ALIAS_MAP:
        return ORG_ALIAS_MAP[raw]
    if en in ORG_ALIAS_MAP and not zh:
        return ORG_ALIAS_MAP[en]
    return raw


def infer_org_type(name_zh: str, name_en: str, is_edu: bool = False) -> str:
    text = f"{name_zh} {name_en}".lower()
    if any(k in text for k in ["大学", "学院", "university", "college", "school of", "polytechnic", "mit", "caltech", "eth "]):
        return "高校"
    if any(k in text for k in ["研究院", "研究所", "科学院", "实验室", "中心", "institute", "laboratory", "academy", "center", "centre", "hospital", "医院"]):
        return "科研机构"
    if is_edu:
        return "高校"
    return "企业及其他"


def chunked(seq, size: int):
    for i in range(0, len(seq), size):
        yield seq[i : i + size]


def write_csv(filename: str, fieldnames: list[str], rows: list[dict]) -> str:
    path = os.path.join(IMPORT_DIR, filename)
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for r in rows:
            writer.writerow(r)
    return path


def main():
    if not MYSQL_CONFIG["password"]:
        raise RuntimeError(
            "未检测到 MySQL 密码。请配置第三阶段/.env 中的 GKX_MYSQL_PASSWORD，或通过环境变量传入。"
        )

    t_start = time.time()
    conn = pymysql.connect(**MYSQL_CONFIG)

    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            ph_seeds = ", ".join(["%s"] * len(SEED_ORGS))

            # ================================================================
            # Step 1: 筛选核心种子学者（工作经历 + 教育经历双路覆盖，高完整度）
            # ================================================================
            print("[1/7] 筛选核心种子学者（兼顾工作经历、教育经历与研究方向覆盖）...")
            cur.execute(
                f"""
                SELECT DISTINCT s.scholar_id
                FROM dwd_scholar_work_experience w
                INNER JOIN dwd_scholar s ON w.scholar_id = s.scholar_id
                WHERE w.is_deleted = 0 AND w.status = 1
                  AND s.is_deleted = 0 AND s.status = 1
                  AND w.org_name_zh IN ({ph_seeds})
                  AND s.name_en IS NOT NULL AND s.name_en != ''
                  AND s.h_index >= 8
                LIMIT 1000
                """,
                SEED_ORGS,
            )
            work_seed_sids = [r["scholar_id"] for r in cur.fetchall()]

            cur.execute(
                f"""
                SELECT DISTINCT s.scholar_id
                FROM dwd_scholar_education_background e
                INNER JOIN dwd_scholar s ON e.scholar_id = s.scholar_id
                WHERE e.is_deleted = 0 AND e.status = 1
                  AND s.is_deleted = 0 AND s.status = 1
                  AND e.org_name_zh IN ({ph_seeds})
                  AND s.name_en IS NOT NULL AND s.name_en != ''
                  AND s.h_index >= 12
                LIMIT 500
                """,
                SEED_ORGS,
            )
            edu_seed_sids = [r["scholar_id"] for r in cur.fetchall()]

            core_sids = sorted(set(work_seed_sids) | set(edu_seed_sids))
            print(
                f"      工作经历种子: {len(work_seed_sids)}，教育经历种子: {len(edu_seed_sids)}，"
                f"合并核心种子学者: {len(core_sids)}"
            )

            # ================================================================
            # Step 2: 1 跳合作者滚雪球闭合扩展（构建稠密合作关系网）
            # 使用 batch_size=40，避免 MySQL 在 2975万行大表上退化为全表扫描
            # ================================================================
            print("[2/7] 按 40 批次查询合作者并执行 1 跳滚雪球闭合扩展...")
            t2 = time.time()
            raw_coauthors_step1 = []
            for batch in chunked(core_sids, 40):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count
                    FROM dwd_scholar_coauthor
                    WHERE is_deleted = 0 AND status = 1
                      AND scholar_id IN ({bph})
                      AND co_paper_count >= 2
                    """,
                    batch,
                )
                raw_coauthors_step1.extend(cur.fetchall())

            core_set = set(core_sids)
            ext_score = defaultdict(lambda: [0, 0])  # [deg_in_core, total_co_papers]
            for r in raw_coauthors_step1:
                co_id = clean_str(r["co_scholar_id"])
                if co_id and co_id not in core_set:
                    ext_score[co_id][0] += 1
                    ext_score[co_id][1] += int(r["co_paper_count"] or 1)

            # 按与核心集合的连接度与合作论文数排序，取候选并在 dwd_scholar 中验证存在性
            ranked_ext = [
                cid
                for cid, _ in sorted(
                    ext_score.items(), key=lambda kv: (kv[1][0], kv[1][1]), reverse=True
                )[:8000]
            ]

            verified_ext_sids = []
            for batch in chunked(ranked_ext, 200):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT scholar_id
                    FROM dwd_scholar
                    WHERE is_deleted = 0 AND status = 1
                      AND scholar_id IN ({bph})
                    """,
                    batch,
                )
                verified_ext_sids.extend(r["scholar_id"] for r in cur.fetchall())
                if len(verified_ext_sids) >= 1200:
                    break

            verified_ext_sids = sorted(set(verified_ext_sids))[:1200]
            all_sids = sorted(core_set | set(verified_ext_sids))
            all_sid_set = set(all_sids)
            print(
                f"      1 跳合作记录: {len(raw_coauthors_step1)}，核验有效外部合作学者: {len(verified_ext_sids)}，"
                f"闭合学者全集: {len(all_sids)} ({time.time()-t2:.1f}s)"
            )

            # ================================================================
            # Step 3: 抽取 Scholar 实体（dwd_scholar + dwd_scholar_talent_flag）
            # ================================================================
            print("[3/7] 抽取 Scholar 实体属性与院士标识...")
            scholar_rows_raw = []
            for batch in chunked(all_sids, 200):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT
                        t_id, id, scholar_id, name_en, name_zh, region,
                        scholar_org_name_zh, scholar_org_name_en,
                        scholar_department_name_zh, scholar_department_name_en,
                        orc_id, bio_zh, paper_nums, citation_nums, reference_nums, h_index
                    FROM dwd_scholar
                    WHERE is_deleted = 0 AND status = 1
                      AND scholar_id IN ({bph})
                    """,
                    batch,
                )
                scholar_rows_raw.extend(cur.fetchall())

            # 去重（若同一 scholar_id 有多条记录保留 h_index/paper_nums 最大的一条）
            scholar_by_id = {}
            for s in scholar_rows_raw:
                sid = clean_str(s["scholar_id"])
                if sid not in scholar_by_id or (s["h_index"] or 0) > (scholar_by_id[sid]["h_index"] or 0):
                    scholar_by_id[sid] = s

            # 院士标识补全
            academician_map = {}
            for batch in chunked(list(scholar_by_id.keys()), 200):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT scholar_id, MAX(academician) AS is_academician
                    FROM dwd_scholar_talent_flag
                    WHERE is_deleted = 0 AND scholar_id IN ({bph})
                    GROUP BY scholar_id
                    """,
                    batch,
                )
                for r in cur.fetchall():
                    academician_map[clean_str(r["scholar_id"])] = int(r["is_academician"] or 0)

            all_sids = sorted(scholar_by_id.keys())
            all_sid_set = set(all_sids)
            print(
                f"      Scholar 实体去重后: {len(all_sids)}，"
                f"其中院士标识命中: {sum(1 for v in academician_map.values() if v == 1)} 位"
            )

            # ================================================================
            # Step 4: 抽取 WORKED_AT / STUDIED_AT 及 Organization 实体并补全属性
            # ================================================================
            print("[4/7] 抽取 WORKED_AT、STUDIED_AT 与 Organization 实体并做机构画像补全...")
            work_rows = []
            edu_rows = []
            for batch in chunked(all_sids, 200):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT
                        t_id, id AS record_id, scholar_id, seq_no,
                        start_time, end_time, is_current,
                        org_name_zh, org_name_en,
                        department_name_zh, department_name_en,
                        position_zh, position_en
                    FROM dwd_scholar_work_experience
                    WHERE is_deleted = 0 AND status = 1
                      AND scholar_id IN ({bph})
                    """,
                    batch,
                )
                work_rows.extend(cur.fetchall())

                cur.execute(
                    f"""
                    SELECT
                        t_id, id AS record_id, scholar_id, seq_no,
                        start_time, end_time, is_current,
                        org_name_zh, org_name_en,
                        department_name_zh, department_name_en,
                        degree_zh, degree_en, major_zh, major_en
                    FROM dwd_scholar_education_background
                    WHERE is_deleted = 0 AND status = 1
                      AND scholar_id IN ({bph})
                    """,
                    batch,
                )
                edu_rows.extend(cur.fetchall())

            # 加载 3 张小型机构维度表用于属性补全
            cur.execute("""
                SELECT org_id, name_cn, name_en, province, city, school_nature, est_year
                FROM dwd_org_heis_info
                WHERE is_deleted = 0
            """)
            heis_by_zh = {}
            for r in cur.fetchall():
                k = clean_str(r["name_cn"])
                if k:
                    heis_by_zh[k] = r

            cur.execute("""
                SELECT org_id, name_cn, name_en, province, city, org_type, incorporation_date
                FROM dwd_research_institute_base_info
                WHERE is_deleted = 0
            """)
            inst_by_zh = {}
            for r in cur.fetchall():
                k = clean_str(r["name_cn"])
                if k:
                    inst_by_zh[k] = r

            cur.execute("""
                SELECT org_id, name_std, country, city, founded_year
                FROM dwd_forg_university_org_info
                WHERE is_deleted = 0
            """)
            forg_by_en = {}
            for r in cur.fetchall():
                k = clean_str(r["name_std"]).lower()
                if k:
                    forg_by_en[k] = r

            orgs_map = {}

            def register_org(name_zh: str, name_en: str, is_edu: bool = False) -> str:
                okey = normalize_org_key(name_zh, name_en)
                if not okey:
                    return ""
                zh = clean_str(name_zh) or (okey if re.search(r"[\u4e00-\u9fff]", okey) else "")
                en = clean_str(name_en)
                if okey not in orgs_map:
                    orgs_map[okey] = {
                        "org_key": okey,
                        "name_zh": zh or okey,
                        "name_en": en,
                        "org_type": infer_org_type(zh or okey, en, is_edu=is_edu),
                        "country_or_province": "",
                        "city": "",
                        "school_nature": "",
                        "est_year": "",
                        "source_org_id": "",
                        "enriched_from": "",
                    }
                else:
                    if not orgs_map[okey]["name_en"] and en:
                        orgs_map[okey]["name_en"] = en
                    if is_edu and orgs_map[okey]["org_type"] == "企业及其他":
                        orgs_map[okey]["org_type"] = "高校"
                return okey

            cleaned_works = []
            scholar_org_pairs = set()
            for w in work_rows:
                sid = clean_str(w["scholar_id"])
                okey = register_org(w["org_name_zh"], w["org_name_en"], is_edu=False)
                if not okey or sid not in all_sid_set:
                    continue
                scholar_org_pairs.add((sid, okey))
                cleaned_works.append({
                    "record_id": str(w["record_id"]),
                    "source_t_id": str(w["t_id"]),
                    "source_table": "dwd_scholar_work_experience",
                    "scholar_id": sid,
                    "org_key": okey,
                    "seq_no": int(w["seq_no"] or 0),
                    "start_time": clean_str(w["start_time"]),
                    "end_time": clean_str(w["end_time"]),
                    "is_current": int(w["is_current"] or 0),
                    "department_zh": clean_str(w["department_name_zh"]),
                    "department_en": clean_str(w["department_name_en"]),
                    "position_zh": clean_str(w["position_zh"]),
                    "position_en": clean_str(w["position_en"]),
                })

            # 补齐学者当前机构（源自 dwd_scholar，明确标注 source_table='dwd_scholar' 便于溯源）
            supplemented_works = 0
            for sid, s in scholar_by_id.items():
                cur_zh = clean_str(s["scholar_org_name_zh"])
                cur_en = clean_str(s["scholar_org_name_en"])
                okey = register_org(cur_zh, cur_en, is_edu=False)
                if okey and (sid, okey) not in scholar_org_pairs:
                    scholar_org_pairs.add((sid, okey))
                    cleaned_works.append({
                        "record_id": f"scholar:{sid}",
                        "source_t_id": str(s["t_id"]),
                        "source_table": "dwd_scholar",
                        "scholar_id": sid,
                        "org_key": okey,
                        "seq_no": 99,
                        "start_time": "",
                        "end_time": "",
                        "is_current": 1,
                        "department_zh": clean_str(s["scholar_department_name_zh"]),
                        "department_en": clean_str(s["scholar_department_name_en"]),
                        "position_zh": "现任学者",
                        "position_en": "Current Affiliation",
                    })
                    supplemented_works += 1

            cleaned_edus = []
            for e in edu_rows:
                sid = clean_str(e["scholar_id"])
                okey = register_org(e["org_name_zh"], e["org_name_en"], is_edu=True)
                if not okey or sid not in all_sid_set:
                    continue
                cleaned_edus.append({
                    "record_id": str(e["record_id"]),
                    "source_t_id": str(e["t_id"]),
                    "source_table": "dwd_scholar_education_background",
                    "scholar_id": sid,
                    "org_key": okey,
                    "seq_no": int(e["seq_no"] or 0),
                    "start_time": clean_str(e["start_time"]),
                    "end_time": clean_str(e["end_time"]),
                    "is_current": int(e["is_current"] or 0),
                    "department_zh": clean_str(e["department_name_zh"]),
                    "department_en": clean_str(e["department_name_en"]),
                    "degree_zh": clean_str(e["degree_zh"]),
                    "degree_en": clean_str(e["degree_en"]),
                    "major_zh": clean_str(e["major_zh"]),
                    "major_en": clean_str(e["major_en"]),
                })

            # 用机构维度表补全 Organization 属性
            enriched_org_cnt = 0
            for okey, o in orgs_map.items():
                if okey in heis_by_zh:
                    h = heis_by_zh[okey]
                    o["org_type"] = "高校"
                    o["name_en"] = o["name_en"] or clean_str(h["name_en"])
                    o["country_or_province"] = clean_str(h["province"])
                    o["city"] = clean_str(h["city"])
                    o["school_nature"] = clean_str(h["school_nature"])
                    o["est_year"] = clean_str(h["est_year"])
                    o["source_org_id"] = clean_str(h["org_id"])
                    o["enriched_from"] = "dwd_org_heis_info"
                    enriched_org_cnt += 1
                elif okey in inst_by_zh:
                    ins = inst_by_zh[okey]
                    o["org_type"] = "科研机构"
                    o["name_en"] = o["name_en"] or clean_str(ins["name_en"])
                    o["country_or_province"] = clean_str(ins["province"])
                    o["city"] = clean_str(ins["city"])
                    o["est_year"] = clean_str(ins["incorporation_date"])[:4]
                    o["source_org_id"] = clean_str(ins["org_id"])
                    o["enriched_from"] = "dwd_research_institute_base_info"
                    enriched_org_cnt += 1
                elif o["name_en"].lower() in forg_by_en:
                    fu = forg_by_en[o["name_en"].lower()]
                    country = clean_str(fu["country"])
                    o["org_type"] = "高校" if country.lower() in ("china", "cn", "中国") else "海外高校"
                    o["country_or_province"] = country
                    o["city"] = clean_str(fu["city"])
                    o["est_year"] = clean_str(fu["founded_year"])
                    o["source_org_id"] = clean_str(fu["org_id"])
                    o["enriched_from"] = "dwd_forg_university_org_info"
                    enriched_org_cnt += 1

            print(
                f"      Organization: {len(orgs_map)} (维度表补全 {enriched_org_cnt}), "
                f"WORKED_AT: {len(cleaned_works)} (含当前机构补齐 {supplemented_works}), "
                f"STUDIED_AT: {len(cleaned_edus)}"
            )

            # ================================================================
            # Step 5: 抽取闭合 COAUTHOR_WITH 关系（含扩展学者之间的完整闭合合作边）
            # ================================================================
            print("[5/7] 抽取闭合 COAUTHOR_WITH 合作关系...")
            t5 = time.time()
            # 对扩展学者也拉一次合作边，确保闭合子图内合作关系完整
            raw_coauthors_all = list(raw_coauthors_step1)
            for batch in chunked(verified_ext_sids, 40):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count
                    FROM dwd_scholar_coauthor
                    WHERE is_deleted = 0 AND status = 1
                      AND scholar_id IN ({bph})
                      AND co_paper_count >= 1
                    """,
                    batch,
                )
                raw_coauthors_all.extend(cur.fetchall())

            # 也补充 core_sids 的 co_paper_count == 1 但在闭合集合内的边？已有 >=2 很干净，再按无向对去重保留最强边与真实主键
            coauthor_best = {}
            for r in raw_coauthors_all:
                s1 = clean_str(r["scholar_id"])
                s2 = clean_str(r["co_scholar_id"])
                if not s1 or not s2 or s1 == s2:
                    continue
                if s1 not in all_sid_set or s2 not in all_sid_set:
                    continue
                cnt = int(r["co_paper_count"] or 1)
                pair_key = (s1, s2) if s1 < s2 else (s2, s1)
                prev = coauthor_best.get(pair_key)
                if prev is None or cnt > prev["co_paper_count"]:
                    weight = round(1.0 - math.exp(-cnt / 3.0), 4)
                    coauthor_best[pair_key] = {
                        "record_id": str(r["id"]),
                        "source_t_id": str(r["t_id"]),
                        "source_table": "dwd_scholar_coauthor",
                        "scholar_id": s1,
                        "co_scholar_id": s2,
                        "co_paper_count": cnt,
                        "relation_weight": weight,
                    }

            cleaned_coauthors = list(coauthor_best.values())
            print(f"      闭合 COAUTHOR_WITH 关系: {len(cleaned_coauthors)} ({time.time()-t5:.1f}s)")

            # ================================================================
            # Step 6: 抽取 RESEARCHES_IN 关系与 ResearchField 实体
            # ================================================================
            print("[6/7] 抽取 RESEARCHES_IN 关系与 ResearchField 实体...")
            dir_rows = []
            for batch in chunked(all_sids, 200):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT t_id, id AS record_id, scholar_id, fields
                    FROM dwd_scholar_research_direction
                    WHERE is_deleted = 0 AND scholar_id IN ({bph})
                      AND fields IS NOT NULL AND fields != ''
                    """,
                    batch,
                )
                dir_rows.extend(cur.fetchall())

            fields_map = {}
            cleaned_researches = []
            seen_sf = set()
            for r in dir_rows:
                sid = clean_str(r["scholar_id"])
                if sid not in all_sid_set:
                    continue
                raw_fields = clean_str(r["fields"]).replace("；", ";")
                parts = [clean_str(p) for p in raw_fields.split(";")]
                for idx, fname in enumerate(parts, start=1):
                    if not fname or len(fname) > 80:
                        continue
                    fkey = fname.lower()
                    if fkey not in fields_map:
                        fields_map[fkey] = {
                            "field_key": fkey,
                            "field_name": fname,
                            "source_table": "dwd_scholar_research_direction",
                        }
                    if (sid, fkey) not in seen_sf:
                        seen_sf.add((sid, fkey))
                        cleaned_researches.append({
                            "record_id": str(r["record_id"] if r["record_id"] is not None else r["t_id"]),
                            "source_t_id": str(r["t_id"]),
                            "source_table": "dwd_scholar_research_direction",
                            "scholar_id": sid,
                            "field_key": fkey,
                            "field_index": idx,
                        })

            print(
                f"      ResearchField 实体: {len(fields_map)}, "
                f"RESEARCHES_IN 关系: {len(cleaned_researches)}"
            )

            # ================================================================
            # Step 7: 抽取 PUBLISHED 关系与 Paper 实体（优先保留高引与多学者合著论文）
            # ================================================================
            print("[7/7] 抽取 PUBLISHED 关系与 Paper 实体（内连接 dwd_scholar_papers）...")
            t7 = time.time()
            # 先按 batch=40 拉取学者的论文关系（每位学者最多保留高引前 15 篇候选以控规模）
            paper_rel_by_scholar = defaultdict(list)
            paper_to_scholars = defaultdict(set)
            for batch in chunked(all_sids, 40):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT t_id, id AS record_id, scholar_id, paper_id, year, citations, publish_time, publication_id
                    FROM dwd_scholar_paper_relation
                    WHERE is_deleted = 0 AND status = 1
                      AND scholar_id IN ({bph})
                    """,
                    batch,
                )
                for r in cur.fetchall():
                    sid = clean_str(r["scholar_id"])
                    pid = int(r["paper_id"])
                    paper_rel_by_scholar[sid].append(r)
                    paper_to_scholars[pid].add(sid)

            # 优先保留“多学者合著论文” + 每位学者按被引数排序 Top 12 篇，保证合著网络与成果丰富度
            shared_pids = {pid for pid, ss in paper_to_scholars.items() if len(ss) >= 2}
            candidate_rels = []
            for sid, rels in paper_rel_by_scholar.items():
                rels_sorted = sorted(
                    rels,
                    key=lambda x: (1 if int(x["paper_id"]) in shared_pids else 0, int(x["citations"] or 0), int(x["year"] or 0)),
                    reverse=True,
                )
                candidate_rels.extend(rels_sorted[:12])

            candidate_pids = sorted({int(r["paper_id"]) for r in candidate_rels})
            print(
                f"      候选论文关系: {len(candidate_rels)}，候选论文 ID: {len(candidate_pids)} "
                f"(其中多学者合著候选 {len(shared_pids)})，开始回查 dwd_scholar_papers..."
            )

            papers_by_id = {}
            for batch in chunked(candidate_pids, 200):
                bph = ", ".join(["%s"] * len(batch))
                cur.execute(
                    f"""
                    SELECT
                        t_id, id AS paper_id, zh_name, en_name, authors,
                        doi, publication_en_name, cover_date_start, paper_url, zh_abstract
                    FROM dwd_scholar_papers
                    WHERE is_deleted = 0 AND id IN ({bph})
                    """,
                    batch,
                )
                for p in cur.fetchall():
                    pid = int(p["paper_id"])
                    if pid not in papers_by_id:
                        zh_t = clean_str(p["zh_name"])
                        en_t = clean_str(p["en_name"])
                        papers_by_id[pid] = {
                            "paper_id": str(pid),
                            "source_t_id": str(p["t_id"]),
                            "zh_name": zh_t,
                            "en_name": en_t,
                            "title": zh_t or en_t or f"Paper#{pid}",
                            "authors": clean_str(p["authors"])[:300],
                            "doi": clean_str(p["doi"]),
                            "publication_en_name": clean_str(p["publication_en_name"]),
                            "cover_date_start": str(p["cover_date_start"])[:10] if p["cover_date_start"] else "",
                            "paper_url": clean_str(p["paper_url"]),
                            "abstract_zh": clean_str(p["zh_abstract"])[:300],
                            "source_table": "dwd_scholar_papers",
                        }

            cleaned_published = []
            seen_sp = set()
            used_pids = set()
            for r in candidate_rels:
                sid = clean_str(r["scholar_id"])
                pid = int(r["paper_id"])
                if pid not in papers_by_id or sid not in all_sid_set:
                    continue
                if (sid, pid) in seen_sp:
                    continue
                seen_sp.add((sid, pid))
                used_pids.add(pid)
                cleaned_published.append({
                    "record_id": str(r["record_id"]),
                    "source_t_id": str(r["t_id"]),
                    "source_table": "dwd_scholar_paper_relation",
                    "scholar_id": sid,
                    "paper_id": str(pid),
                    "year": int(r["year"] or 0),
                    "citations": int(r["citations"] or 0),
                    "publish_time": str(r["publish_time"])[:10] if r["publish_time"] else "",
                    "publication_id": str(r["publication_id"] or ""),
                })

            cleaned_papers = [papers_by_id[pid] for pid in sorted(used_pids)]
            print(
                f"      Paper 实体: {len(cleaned_papers)}, "
                f"PUBLISHED 关系: {len(cleaned_published)} ({time.time()-t7:.1f}s)"
            )
    finally:
        conn.close()

    # ================================================================
    # 整理 Scholar 输出行并写出全部 9 个 CSV 文件
    # ================================================================
    cleaned_scholars = []
    for sid in all_sids:
        s = scholar_by_id[sid]
        n_zh = clean_str(s["name_zh"])
        n_en = clean_str(s["name_en"])
        cleaned_scholars.append({
            "scholar_id": sid,
            "source_t_id": str(s["t_id"]),
            "source_id": str(s["id"]),
            "name_en": n_en,
            "name_zh": n_zh,
            "display_name": n_zh or n_en or sid,
            "region": clean_str(s["region"]),
            "current_org_zh": clean_str(s["scholar_org_name_zh"]),
            "current_org_en": clean_str(s["scholar_org_name_en"]),
            "department_zh": clean_str(s["scholar_department_name_zh"]),
            "department_en": clean_str(s["scholar_department_name_en"]),
            "orc_id": clean_str(s["orc_id"]),
            "bio_zh": clean_str(s["bio_zh"])[:300],
            "paper_nums": int(s["paper_nums"] or 0),
            "citation_nums": int(s["citation_nums"] or 0),
            "reference_nums": int(s["reference_nums"] or 0),
            "h_index": int(s["h_index"] or 0),
            "is_academician": academician_map.get(sid, 0),
            "source_table": "dwd_scholar",
        })

    write_csv(
        "scholars.csv",
        [
            "scholar_id", "source_t_id", "source_id", "name_en", "name_zh", "display_name",
            "region", "current_org_zh", "current_org_en", "department_zh", "department_en",
            "orc_id", "bio_zh", "paper_nums", "citation_nums", "reference_nums",
            "h_index", "is_academician", "source_table",
        ],
        cleaned_scholars,
    )
    write_csv(
        "organizations.csv",
        [
            "org_key", "name_zh", "name_en", "org_type", "country_or_province",
            "city", "school_nature", "est_year", "source_org_id", "enriched_from",
        ],
        list(orgs_map.values()),
    )
    write_csv(
        "papers.csv",
        [
            "paper_id", "source_t_id", "zh_name", "en_name", "title", "authors",
            "doi", "publication_en_name", "cover_date_start", "paper_url",
            "abstract_zh", "source_table",
        ],
        cleaned_papers,
    )
    write_csv(
        "research_fields.csv",
        ["field_key", "field_name", "source_table"],
        list(fields_map.values()),
    )
    write_csv(
        "coauthor_with.csv",
        [
            "record_id", "source_t_id", "source_table",
            "scholar_id", "co_scholar_id", "co_paper_count", "relation_weight",
        ],
        cleaned_coauthors,
    )
    write_csv(
        "worked_at.csv",
        [
            "record_id", "source_t_id", "source_table", "scholar_id", "org_key",
            "seq_no", "start_time", "end_time", "is_current",
            "department_zh", "department_en", "position_zh", "position_en",
        ],
        cleaned_works,
    )
    write_csv(
        "studied_at.csv",
        [
            "record_id", "source_t_id", "source_table", "scholar_id", "org_key",
            "seq_no", "start_time", "end_time", "is_current",
            "department_zh", "department_en", "degree_zh", "degree_en",
            "major_zh", "major_en",
        ],
        cleaned_edus,
    )
    write_csv(
        "published.csv",
        [
            "record_id", "source_t_id", "source_table", "scholar_id", "paper_id",
            "year", "citations", "publish_time", "publication_id",
        ],
        cleaned_published,
    )
    write_csv(
        "researches_in.csv",
        [
            "record_id", "source_t_id", "source_table",
            "scholar_id", "field_key", "field_index",
        ],
        cleaned_researches,
    )

    summary = {
        "extracted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_seconds": round(time.time() - t_start, 2),
        "mysql_database": MYSQL_CONFIG["database"],
        "nodes": {
            "Scholar": len(cleaned_scholars),
            "Organization": len(orgs_map),
            "Paper": len(cleaned_papers),
            "ResearchField": len(fields_map),
            "total": len(cleaned_scholars) + len(orgs_map) + len(cleaned_papers) + len(fields_map),
        },
        "relationships": {
            "COAUTHOR_WITH": len(cleaned_coauthors),
            "WORKED_AT": len(cleaned_works),
            "STUDIED_AT": len(cleaned_edus),
            "PUBLISHED": len(cleaned_published),
            "RESEARCHES_IN": len(cleaned_researches),
            "total": (
                len(cleaned_coauthors)
                + len(cleaned_works)
                + len(cleaned_edus)
                + len(cleaned_published)
                + len(cleaned_researches)
            ),
        },
        "highlights": {
            "academicians": sum(1 for s in cleaned_scholars if s["is_academician"] == 1),
            "enriched_orgs": enriched_org_cnt,
            "supplemented_current_worked_at": supplemented_works,
        },
    }
    with open(os.path.join(IMPORT_DIR, "extract_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("\n================ 第三阶段业务图谱抽取完成 ================")
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
