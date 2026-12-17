# -*- coding: utf-8 -*-
"""业务二「科技单节点间接关系」数据子集抽取: MySQL -> CSV（v2 · 中规模扩容版）

读取 db.conf ([client] host/port/user/password) 连接 gkx 库，导出 CSV 到 export/。

抽取策略:
  1. 种子: 45 所国内及港澳头部高校/科研院所，工作经历 + 教育经历双路取候选，
     经 dwd_scholar 主表存在性校验后按 (h_index, paper_nums) 排序取 3000 核心种子；
  2. 扩展: 沿 dwd_scholar_coauthor 取 1 跳合作者，按（连接种子数, 高频合作数, 累计合作篇数）
     排序超量候选回查主表，凑齐 5000 闭合学者;
  3. 实体 4 类: Scholar / Organization / Paper / ResearchField；关系 5 类
     (与共享图库 schema 统一): COAUTHOR_WITH / WORKED_AT(含当前机构补边) /
     STUDIED_AT / PUBLISHED / RESEARCHES_IN;
  4. 论文模块: dwd_scholar_paper_relation 对主表关联率仅 ~10%，采用
     「超量候选(≤45000)回查 dwd_scholar_papers 内连接校验，只保留可核验论文」，
     图内合著论文(≥2 名图内学者发表)优先，上限 4500 篇;
  5. 工程优化: 千万级大表按小批次 IN + FORCE INDEX 索引扫描，4 线程并发抽取;
  6. 溯源与核验: 每条实体/关系均带 source_t_id / record_id / source_table，
     支持经 verify_with_mysql.py 自动回查 MySQL 源表逐字段核验。
"""
import configparser
import csv
import json
import math
import os
import re
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

import pymysql

DB_CONF = "db.conf"
OUT_DIR = "export"

TARGET_CORE_SEEDS = 3000
TARGET_TOTAL_SCHOLARS = 5000
TARGET_MAX_PAPERS = 4500
MAX_PAPER_CANDIDATES = 45000   # 论文超量回查上限(关联率~10%, 10 倍超量)
MAX_FIELDS_PER_SCHOLAR = 15
BIG_BATCH = 40                 # 千万级大表(dwd_scholar_coauthor / dwd_scholar_paper_relation)
MID_BATCH = 200
SMALL_BATCH = 500
MAX_WORKERS = 4
ENABLE_PAPERS = True

SEED_ORGS = [
    "清华大学", "北京大学", "浙江大学", "上海交通大学", "复旦大学",
    "中国科学技术大学", "南京大学", "哈尔滨工业大学", "中山大学", "华中科技大学",
    "武汉大学", "西安交通大学", "北京航空航天大学", "同济大学", "中国科学院大学",
    "中国科学院", "中国人民大学", "北京师范大学", "东南大学", "南开大学",
    "天津大学", "吉林大学", "山东大学", "四川大学", "深圳大学",
    "厦门大学", "中南大学", "大连理工大学", "华南理工大学", "北京理工大学",
    "东北大学", "电子科技大学", "重庆大学", "兰州大学", "西北工业大学",
    "西安电子科技大学", "北京邮电大学", "北京科技大学", "南京航空航天大学", "南京理工大学",
    "香港大学", "香港中文大学", "香港科技大学", "香港理工大学", "香港城市大学",
]

# 机构名称标准化词典（中英文简称/全称统一，避免同一机构拆成多个节点）
ORG_ALIAS_MAP = {
    "清华": "清华大学", "北大": "北京大学", "浙大": "浙江大学", "上交大": "上海交通大学",
    "中科大": "中国科学技术大学", "国科大": "中国科学院大学", "中科院": "中国科学院",
    "哈工大": "哈尔滨工业大学", "北航": "北京航空航天大学", "华科": "华中科技大学",
    "北理": "北京理工大学", "华工": "华南理工大学", "大工": "大连理工大学",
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
    "Chinese Academy of Sciences": "中国科学院",
    "Renmin University of China": "中国人民大学",
    "Beijing Normal University": "北京师范大学",
    "Southeast University": "东南大学",
    "Nankai University": "南开大学",
    "Tianjin University": "天津大学",
    "Jilin University": "吉林大学",
    "Shandong University": "山东大学",
    "Sichuan University": "四川大学",
    "Shenzhen University": "深圳大学",
    "Xiamen University": "厦门大学",
    "Central South University": "中南大学",
    "Dalian University of Technology": "大连理工大学",
    "South China University of Technology": "华南理工大学",
    "Beijing Institute of Technology": "北京理工大学",
    "Northeastern University": "东北大学",
    "University of Electronic Science and Technology of China": "电子科技大学",
    "Chongqing University": "重庆大学",
    "Lanzhou University": "兰州大学",
    "Northwestern Polytechnical University": "西北工业大学",
    "Xidian University": "西安电子科技大学",
    "Beijing University of Posts and Telecommunications": "北京邮电大学",
    "University of Science and Technology Beijing": "北京科技大学",
    "Nanjing University of Aeronautics and Astronautics": "南京航空航天大学",
    "Nanjing University of Science and Technology": "南京理工大学",
    "The University of Hong Kong": "香港大学",
    "The Chinese University of Hong Kong": "香港中文大学",
    "The Hong Kong University of Science and Technology": "香港科技大学",
    "The Hong Kong Polytechnic University": "香港理工大学",
    "City University of Hong Kong": "香港城市大学",
}

SQL_SCHOLAR = """
    SELECT t_id, id, scholar_id, name_en, name_zh, region,
           scholar_org_name_zh, scholar_org_name_en,
           scholar_department_name_zh, scholar_department_name_en,
           orc_id, bio_zh, paper_nums, citation_nums, reference_nums, h_index
    FROM dwd_scholar FORCE INDEX (idx_scholar_id)
    WHERE is_deleted = 0 AND scholar_id IN ({ph})
"""
SQL_COAUTHOR = """
    SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count
    FROM dwd_scholar_coauthor FORCE INDEX (idx_scholar_id)
    WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
"""
SQL_WORK_EXP = """
    SELECT t_id, id, scholar_id, seq_no, start_time, end_time, is_current,
           org_name_zh, org_name_en, department_name_zh, department_name_en,
           position_zh, position_en
    FROM dwd_scholar_work_experience FORCE INDEX (idx_scholar_id)
    WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
"""
SQL_EDU = """
    SELECT t_id, id, scholar_id, seq_no, start_time, end_time, is_current,
           org_name_zh, org_name_en, department_name_zh, department_name_en,
           degree_zh, degree_en, major_zh, major_en
    FROM dwd_scholar_education_background FORCE INDEX (idx_scholar_id)
    WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
"""
SQL_PAPER_REL = """
    SELECT t_id, id, scholar_id, paper_id, year, citations, publish_time, publication_id
    FROM dwd_scholar_paper_relation FORCE INDEX (idx_scholar_id)
    WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
"""
SQL_PAPERS = """
    SELECT t_id, id, zh_name, en_name, authors, doi,
           publication_en_name, cover_date_start, paper_url, zh_abstract
    FROM dwd_scholar_papers FORCE INDEX (idx_id)
    WHERE is_deleted = 0 AND id IN ({ph})
"""
SQL_FIELDS = """
    SELECT t_id, id, scholar_id, fields
    FROM dwd_scholar_research_direction FORCE INDEX (idx_scholar_id)
    WHERE is_deleted = 0 AND scholar_id IN ({ph})
"""
SQL_ACADEMICIAN = """
    SELECT scholar_id, MAX(academician) AS is_aca
    FROM dwd_scholar_talent_flag FORCE INDEX (idx_scholar_id)
    WHERE is_deleted = 0 AND scholar_id IN ({ph})
    GROUP BY scholar_id
"""


def log(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def clean_str(val, max_len=None):
    if val is None:
        return ""
    s = " ".join(str(val).replace("\r", " ").replace("\n", " ").split()).strip()
    if max_len and len(s) > max_len:
        return s[:max_len]
    return s


def to_int(val, default=0):
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default


def fmt_date(val):
    s = clean_str(val)
    return s[:10] if len(s) >= 10 else s


def normalize_org_key(name_zh, name_en):
    zh, en = clean_str(name_zh), clean_str(name_en)
    raw = zh if zh else en
    if not raw:
        return ""
    if raw in ORG_ALIAS_MAP:
        return ORG_ALIAS_MAP[raw]
    if en in ORG_ALIAS_MAP and not zh:
        return ORG_ALIAS_MAP[en]
    return raw


def infer_org_type(name_zh, name_en, is_edu=False):
    text = f"{name_zh} {name_en}".lower()
    if any(k in text for k in ["大学", "学院", "university", "college", "school of", "polytechnic"]):
        return "高校"
    if any(k in text for k in ["研究院", "研究所", "科学院", "实验室", "中心", "institute", "laboratory", "academy", "center", "centre", "hospital", "医院"]):
        return "科研机构"
    if is_edu:
        return "高校"
    return "企业及其他"


def get_conn():
    cp = configparser.ConfigParser()
    cp.read(DB_CONF, encoding="utf-8")
    c = dict(cp["client"])
    return pymysql.connect(
        host=c["host"], port=int(c.get("port", "3306")), user=c["user"],
        password=c.get("password", ""), database=c.get("database", "gkx"),
        charset="utf8mb4", connect_timeout=20, read_timeout=180,
    )


def chunks(seq, size):
    seq = list(seq)
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


class Writer:
    def __init__(self, name, header):
        self.path = os.path.join(OUT_DIR, name)
        self.f = open(self.path, "w", encoding="utf-8", newline="")
        self.w = csv.writer(self.f)
        self.w.writerow(header)
        self.n = 0

    def row(self, r):
        self.w.writerow(["" if v is None else str(v).replace("\t", " ").replace("\n", " ") for v in r])
        self.n += 1

    def close(self):
        self.f.close()
        print(f"  {self.path}: {self.n} rows")
        return self.n


def parallel_in_query(items, batch_size, sql_template, label):
    """分批 IN (...) + FORCE INDEX 并发查询，含断线重试。"""
    batches = list(chunks(items, batch_size))
    if not batches:
        return []
    groups = [batches[i::MAX_WORKERS] for i in range(MAX_WORKERS)]
    groups = [g for g in groups if g]

    def worker_fn(group_batches):
        out = []
        conn = get_conn()
        try:
            for batch in group_batches:
                sql = sql_template.format(ph=",".join(["%s"] * len(batch)))
                for attempt in range(1, 4):
                    try:
                        with conn.cursor() as cur:
                            cur.execute(sql, batch)
                            out.extend(cur.fetchall())
                        break
                    except Exception as e:
                        if attempt == 3:
                            raise
                        log(f"  [WARN] [{label}] 批次重试 ({attempt}/3): {e}")
                        try:
                            conn.close()
                        except Exception:
                            pass
                        time.sleep(2.0 * attempt)
                        conn = get_conn()
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return out

    t0 = time.time()
    results = []
    with ThreadPoolExecutor(max_workers=len(groups)) as ex:
        futs = [ex.submit(worker_fn, g) for g in groups]
        for fut in as_completed(futs):
            results.extend(fut.result())
    log(f"  [{label}] {len(items)} 键 / {len(batches)} 批 -> {len(results)} 行 ({time.time()-t0:.1f}s)")
    return results


def fetch_scholar_rows(scholar_ids):
    """按 scholar_id 回查主表，同 id 多行取 h_index 最高者；返回 {sid: row}。"""
    rows = parallel_in_query(scholar_ids, SMALL_BATCH, SQL_SCHOLAR, "校验主表")
    result = {}
    for row in rows:
        sid = clean_str(row[2])
        if not sid:
            continue
        if sid not in result or to_int(row[15]) > to_int(result[sid][15]):
            result[sid] = row
    return result


def main():
    if not os.path.exists(DB_CONF):
        raise RuntimeError("缺少 db.conf，请按 db.conf.example 配置 MySQL 连接")
    os.makedirs(OUT_DIR, exist_ok=True)
    t_start = time.time()
    conn = get_conn()
    cur = conn.cursor()

    # ------------------------------------------------------------------
    # Step 1: 45 所头部高校双路种子 -> 3000 核心种子
    # ------------------------------------------------------------------
    log(f"Step 1/7: 45 所高校/院所工作+教育双路种子筛选（目标 {TARGET_CORE_SEEDS}）...")
    ph = ",".join(["%s"] * len(SEED_ORGS))
    cur.execute(
        f"SELECT DISTINCT scholar_id FROM dwd_scholar_work_experience "
        f"WHERE is_deleted = 0 AND status = 1 AND org_name_zh IN ({ph}) LIMIT 30000",
        SEED_ORGS)
    work_cands = [clean_str(r[0]) for r in cur.fetchall() if clean_str(r[0])]
    work_verified = fetch_scholar_rows(work_cands)
    work_sorted = sorted(work_verified, key=lambda s: (to_int(work_verified[s][15]), to_int(work_verified[s][12])), reverse=True)
    core_map = {sid: work_verified[sid] for sid in work_sorted[:2000]}

    cur.execute(
        f"SELECT DISTINCT scholar_id FROM dwd_scholar_education_background "
        f"WHERE is_deleted = 0 AND status = 1 AND org_name_zh IN ({ph}) LIMIT 25000",
        SEED_ORGS)
    edu_cands = [clean_str(r[0]) for r in cur.fetchall()
                 if clean_str(r[0]) and clean_str(r[0]) not in core_map]
    edu_verified = fetch_scholar_rows(edu_cands)
    edu_sorted = sorted(edu_verified, key=lambda s: (to_int(edu_verified[s][15]), to_int(edu_verified[s][12])), reverse=True)
    for sid in edu_sorted[: max(0, TARGET_CORE_SEEDS - len(core_map))]:
        core_map[sid] = edu_verified[sid]
    core_ids = list(core_map)
    log(f"  核心种子 {len(core_ids)} 人（工作 {min(2000, len(work_sorted))} + 教育补充 {len(core_ids) - min(2000, len(work_sorted))}）")

    # ------------------------------------------------------------------
    # Step 2: 1 跳合作者扩展 -> 5000 闭合学者
    # ------------------------------------------------------------------
    log(f"Step 2/7: 沿合著表扩展 1 跳合作者（目标 {TARGET_TOTAL_SCHOLARS}）...")
    seed_set = set(core_ids)
    raw_co_rows = parallel_in_query(core_ids, BIG_BATCH, SQL_COAUTHOR, "核心种子合作边")
    co_seed_links = defaultdict(set)
    co_high_freq = defaultdict(int)
    co_paper_sum = defaultdict(int)
    for _t, _i, s1, s2, cnt in raw_co_rows:
        s1, s2 = clean_str(s1), clean_str(s2)
        cnt = to_int(cnt, 1)
        if not s1 or not s2 or s1 == s2 or s2 in seed_set:
            continue
        co_seed_links[s2].add(s1)
        co_paper_sum[s2] += cnt
        if cnt >= 2:
            co_high_freq[s2] += 1

    need = max(0, TARGET_TOTAL_SCHOLARS - len(core_ids))
    expand_cands = sorted(co_seed_links,
                          key=lambda s: (len(co_seed_links[s]), co_high_freq[s], co_paper_sum[s]),
                          reverse=True)[: need * 14]
    expand_verified = fetch_scholar_rows(expand_cands)
    scholar_map = dict(core_map)
    expanded_ids = []
    for sid in expand_cands:
        if sid in expand_verified and sid not in scholar_map:
            scholar_map[sid] = expand_verified[sid]
            expanded_ids.append(sid)
            if len(scholar_map) >= TARGET_TOTAL_SCHOLARS:
                break
    if len(scholar_map) < TARGET_TOTAL_SCHOLARS:
        for sid in work_sorted + edu_sorted:
            if sid not in scholar_map and (sid in work_verified or sid in edu_verified):
                scholar_map[sid] = work_verified.get(sid) or edu_verified[sid]
                expanded_ids.append(sid)
                if len(scholar_map) >= TARGET_TOTAL_SCHOLARS:
                    break
    all_ids = list(scholar_map)
    scholar_set = set(all_ids)
    log(f"  闭合学者集合 {len(all_ids)} 人（核心 {len(core_ids)} + 扩展 {len(expanded_ids)}）")

    # 补查扩展学者的合作边，闭合图内合作网络
    raw_co_rows.extend(parallel_in_query(expanded_ids, BIG_BATCH, SQL_COAUTHOR, "扩展学者合作边"))

    # ------------------------------------------------------------------
    # Step 3: 学者节点行 + 院士标识
    # ------------------------------------------------------------------
    log("Step 3/7: 学者节点与院士标识...")
    acad_rows = parallel_in_query(all_ids, SMALL_BATCH, SQL_ACADEMICIAN, "院士标识")
    acad_map = {clean_str(r[0]): to_int(r[1]) for r in acad_rows if clean_str(r[0])}

    # ------------------------------------------------------------------
    # Step 4: 闭合 COAUTHOR_WITH 边（pair 去重取最大合作篇数）
    # ------------------------------------------------------------------
    log("Step 4/7: 闭合 COAUTHOR_WITH 边...")
    co_dedup = {}
    for _t, rid, s1, s2, cnt in raw_co_rows:
        s1, s2 = clean_str(s1), clean_str(s2)
        if s1 not in scholar_set or s2 not in scholar_set or s1 == s2:
            continue
        pair = (s1, s2) if s1 < s2 else (s2, s1)
        cnt = max(1, to_int(cnt, 1))
        if pair not in co_dedup or cnt > co_dedup[pair][4]:
            co_dedup[pair] = (clean_str(_t), clean_str(rid), s1, s2, cnt)
    coauthor_rows = []
    for t_id, rid, s1, s2, cnt in co_dedup.values():
        coauthor_rows.append((s1, s2, rid, t_id, "dwd_scholar_coauthor", cnt,
                              round(1.0 - math.exp(-cnt / 3.0), 4)))
    log(f"  COAUTHOR_WITH 边 {len(coauthor_rows)} 条")

    # ------------------------------------------------------------------
    # Step 5: 工作经历 / 教育经历 / 机构节点（含当前机构补 WORKED_AT）
    # ------------------------------------------------------------------
    log("Step 5/7: 工作/教育经历与机构节点...")
    org_pool = {}

    def register_org(zh, en, is_edu=False):
        key = normalize_org_key(zh, en)
        if not key:
            return ""
        zh, en = clean_str(zh), clean_str(en)
        if key not in org_pool:
            org_pool[key] = {
                "name_zh": zh if zh else key, "name_en": en,
                "org_type": infer_org_type(zh, en, is_edu=is_edu),
                "country_or_province": "", "city": "", "school_nature": "",
                "est_year": "", "source_org_id": "", "enriched_from": "",
            }
        else:
            if not org_pool[key]["name_en"] and en:
                org_pool[key]["name_en"] = en
            if zh and org_pool[key]["name_zh"] == org_pool[key]["name_en"]:
                org_pool[key]["name_zh"] = zh
        return key

    work_rows_raw = parallel_in_query(all_ids, MID_BATCH, SQL_WORK_EXP, "工作经历")
    worked_rows = []
    sid_orgs = defaultdict(set)
    for t_id, rid, sid, seq, st, et, ic, zhn, enn, dzh, den, pz, pen in work_rows_raw:
        sid, key = clean_str(sid), register_org(zhn, enn)
        if not sid or not key:
            continue
        sid_orgs[sid].add(key)
        worked_rows.append((sid, key, clean_str(rid), clean_str(t_id), "dwd_scholar_work_experience",
                            to_int(seq), clean_str(st), clean_str(et), to_int(ic, 0),
                            clean_str(dzh), clean_str(den), clean_str(pz), clean_str(pen)))

    supplemented = 0
    for sid in all_ids:
        r = scholar_map[sid]
        zh, en = clean_str(r[6]), clean_str(r[7])
        if not zh and not en:
            continue
        key = register_org(zh, en)
        if key and key not in sid_orgs[sid]:
            sid_orgs[sid].add(key)
            supplemented += 1
            worked_rows.append((sid, key, f"scholar:{sid}", clean_str(r[0]), "dwd_scholar",
                                99, "", "", 1, clean_str(r[8]), clean_str(r[9]), "", ""))

    edu_rows_raw = parallel_in_query(all_ids, MID_BATCH, SQL_EDU, "教育经历")
    edu_rows = []
    for t_id, rid, sid, seq, st, et, ic, zhn, enn, dzh, den, dzg, deg, mzj, maj in edu_rows_raw:
        sid, key = clean_str(sid), register_org(zhn, enn, is_edu=True)
        if not sid or not key:
            continue
        edu_rows.append((sid, key, clean_str(rid), clean_str(t_id), "dwd_scholar_education_background",
                         to_int(seq), clean_str(st), clean_str(et), to_int(ic, 0),
                         clean_str(dzh), clean_str(den), clean_str(dzg), clean_str(deg),
                         clean_str(mzj), clean_str(maj)))
    log(f"  WORKED_AT {len(worked_rows)} 条（含当前机构补边 {supplemented}）| STUDIED_AT {len(edu_rows)} 条")

    # 机构属性补全: 国内高校表 -> 国内科研机构表 -> 海外高校表，依次匹配
    org_keys_list = list(org_pool)
    enriched = 0
    cur.execute("SELECT org_id, name_cn, name_en, province, city, school_nature, est_year "
                "FROM dwd_org_heis_info WHERE is_deleted = 0")
    heis_cn, heis_en = {}, {}
    for r in cur.fetchall():
        cn, en = clean_str(r[1]), clean_str(r[2])
        if cn:
            heis_cn[cn] = r
        if en:
            heis_en[en.lower()] = r
    for k in org_keys_list:
        o = org_pool[k]
        hit = heis_cn.get(o["name_zh"]) or heis_cn.get(k) or (heis_en.get(o["name_en"].lower()) if o["name_en"] else None)
        if hit:
            o["org_type"] = "高校"
            o["name_en"] = o["name_en"] or clean_str(hit[2])
            o["country_or_province"] = clean_str(hit[3])
            o["city"] = clean_str(hit[4])
            o["school_nature"] = clean_str(hit[5])
            o["est_year"] = clean_str(hit[6])[:4]
            o["source_org_id"] = clean_str(hit[0])
            o["enriched_from"] = "dwd_org_heis_info"
            enriched += 1

    cur.execute("SELECT org_id, name_cn, name_en, province, city, incorporation_date "
                "FROM dwd_research_institute_base_info WHERE is_deleted = 0")
    inst_cn, inst_en = {}, {}
    for r in cur.fetchall():
        cn, en = clean_str(r[1]), clean_str(r[2])
        if cn:
            inst_cn[cn] = r
        if en:
            inst_en[en.lower()] = r
    for k in org_keys_list:
        o = org_pool[k]
        if o["enriched_from"]:
            continue
        hit = inst_cn.get(o["name_zh"]) or inst_cn.get(k) or (inst_en.get(o["name_en"].lower()) if o["name_en"] else None)
        if hit:
            o["org_type"] = "科研机构"
            o["name_en"] = o["name_en"] or clean_str(hit[2])
            o["country_or_province"] = clean_str(hit[3])
            o["city"] = clean_str(hit[4])
            o["est_year"] = clean_str(hit[5])[:4]
            o["source_org_id"] = clean_str(hit[0])
            o["enriched_from"] = "dwd_research_institute_base_info"
            enriched += 1

    cur.execute("SELECT org_id, name_std, country, city, founded_year "
                "FROM dwd_forg_university_org_info WHERE is_deleted = 0")
    forg_std = {clean_str(r[1]).lower(): r for r in cur.fetchall() if clean_str(r[1])}
    for k in org_keys_list:
        o = org_pool[k]
        if o["enriched_from"]:
            continue
        hit = forg_std.get(k.lower()) or (forg_std.get(o["name_en"].lower()) if o["name_en"] else None)
        if hit:
            country = clean_str(hit[2])
            o["org_type"] = "高校" if country.lower() in ("china", "中国") else "海外高校"
            o["name_en"] = o["name_en"] or clean_str(hit[1])
            o["country_or_province"] = country
            o["city"] = clean_str(hit[3])
            o["est_year"] = clean_str(hit[4])[:4]
            o["source_org_id"] = clean_str(hit[0])
            o["enriched_from"] = "dwd_forg_university_org_info"
            enriched += 1
    log(f"  Organization {len(org_pool)} 个（维度表补全 {enriched} 所）")

    # ------------------------------------------------------------------
    # Step 6: 论文模块（超量回查 + 内连接校验）
    # ------------------------------------------------------------------
    paper_rows = []
    authored_rows = []
    n_shared_verified = 0
    if ENABLE_PAPERS:
        log("Step 6/7: 论文抽取（合著优先，超量回查内连接校验）...")
        pr_raw = parallel_in_query(all_ids, BIG_BATCH, SQL_PAPER_REL, "论文关系")
        paper_to_rels = defaultdict(list)
        scholar_top_rels = defaultdict(list)
        for _t, rid, sid, pid, yr, cit, ptime, pubid in pr_raw:
            sid, pid = clean_str(sid), clean_str(pid)
            if not sid or not pid or sid not in scholar_set:
                continue
            rec = {"sid": sid, "pid": pid, "rid": clean_str(rid), "t_id": clean_str(_t),
                   "year": to_int(yr), "cit": to_int(cit),
                   "ptime": fmt_date(ptime), "pubid": clean_str(pubid)}
            paper_to_rels[pid].append(rec)
            scholar_top_rels[sid].append(rec)

        # 优先: 图内 ≥2 名学者共同发表的论文（按合作人数、被引排序）
        shared = [(pid, len({x["sid"] for x in rels}), max(x["cit"] for x in rels))
                  for pid, rels in paper_to_rels.items()]
        shared = [x for x in shared if x[1] >= 2]
        shared.sort(key=lambda x: (x[1], x[2]), reverse=True)
        shared_pids = [x[0] for x in shared]
        log(f"  图内合著候选论文 {len(shared_pids)} 篇，总候选 {len(paper_to_rels)} 篇")

        # 补充: 每位学者按被引取个人代表作
        cand_set = set(shared_pids)
        single = []
        for sid, rels in scholar_top_rels.items():
            rels.sort(key=lambda x: (x["cit"], x["year"]), reverse=True)
            for rec in rels:
                if rec["pid"] not in cand_set:
                    cand_set.add(rec["pid"])
                    single.append((rec["pid"], rec["cit"], rec["year"]))
        single.sort(key=lambda x: (x[1], x[2]), reverse=True)

        # 超量回查主表内连接: 关联率约 10%，取 10 倍候选只保留可核验者
        lookup_pids = (shared_pids + [x[0] for x in single])[:MAX_PAPER_CANDIDATES]
        paper_raw = parallel_in_query(lookup_pids, MID_BATCH, SQL_PAPERS, "论文主表内连接")
        verified = {}
        for r in paper_raw:
            pid = clean_str(r[1])
            if pid and pid not in verified:
                verified[pid] = r

        final_pids = []
        for pid in lookup_pids:
            if pid in verified:
                final_pids.append(pid)
                if len({x["sid"] for x in paper_to_rels[pid]}) >= 2:
                    n_shared_verified += 1
                if len(final_pids) >= TARGET_MAX_PAPERS:
                    break

        pub_dedup = {}
        for pid in final_pids:
            r = verified[pid]
            zh_name, en_name = clean_str(r[2]), clean_str(r[3])
            paper_rows.append((pid, clean_str(r[0]), zh_name, en_name,
                               zh_name or en_name or f"Paper#{pid}",
                               clean_str(r[4], max_len=300), clean_str(r[5]),
                               clean_str(r[6]), fmt_date(r[7]), clean_str(r[8]),
                               clean_str(r[9], max_len=300), "dwd_scholar_papers"))
            for rec in paper_to_rels[pid]:
                key = (rec["sid"], pid)
                if key not in pub_dedup or rec["cit"] > pub_dedup[key]["cit"]:
                    pub_dedup[key] = rec
        authored_rows = [(v["sid"], v["pid"], v["rid"], v["t_id"], "dwd_scholar_paper_relation",
                          v["year"], v["cit"], v["ptime"], v["pubid"]) for v in pub_dedup.values()]
        log(f"  Paper {len(paper_rows)} 篇（含图内合著 {n_shared_verified} 篇）| PUBLISHED {len(authored_rows)} 条")
    else:
        log("Step 6/7: 论文模块已关闭 (ENABLE_PAPERS=False)")

    # ------------------------------------------------------------------
    # Step 7: 研究方向（每人最多 MAX_FIELDS_PER_SCHOLAR 项）
    # ------------------------------------------------------------------
    log("Step 7/7: 研究方向抽取...")
    rf_raw = parallel_in_query(all_ids, MID_BATCH, SQL_FIELDS, "研究方向")
    field_pool = {}
    research_dedup = {}
    for _t, rid, sid, fs in rf_raw:
        sid = clean_str(sid)
        if sid not in scholar_set or not fs:
            continue
        parts = [clean_str(p) for p in re.split(r"[;；]", clean_str(fs))]
        valid_idx = 0
        for part in parts:
            if not part or len(part) > 80:
                continue
            valid_idx += 1
            if valid_idx > MAX_FIELDS_PER_SCHOLAR:
                break
            fkey = part.lower()
            if fkey not in field_pool:
                field_pool[fkey] = part
            edge_key = (sid, fkey)
            if edge_key not in research_dedup:
                research_dedup[edge_key] = (sid, fkey, clean_str(rid), clean_str(_t), valid_idx)
    field_rows = [(k, v, "dwd_scholar_research_direction") for k, v in field_pool.items()]
    sfr_rows = list(research_dedup.values())
    log(f"  ResearchField {len(field_rows)} 个 | RESEARCHES_IN {len(sfr_rows)} 条")

    conn.close()

    # ------------------------------------------------------------------
    # 导出 CSV（列结构与共享图库格式一致，9 个文件）
    # ------------------------------------------------------------------
    log("写出 CSV 至 export/ ...")
    n_scholars = Writer("scholars.csv",
                        ["scholar_id", "source_t_id", "source_id", "name_en", "name_zh",
                         "display_name", "region", "current_org_zh", "current_org_en",
                         "department_zh", "department_en", "orc_id", "bio_zh",
                         "paper_nums", "citation_nums", "reference_nums", "h_index",
                         "is_academician", "source_table"])
    for sid in all_ids:
        r = scholar_map[sid]
        name_zh, name_en = clean_str(r[4]), clean_str(r[3])
        n_scholars.row([sid, clean_str(r[0]), clean_str(r[1]), name_en, name_zh,
                        name_zh or name_en or sid, clean_str(r[5]),
                        clean_str(r[6]), clean_str(r[7]),
                        clean_str(r[8]), clean_str(r[9]), clean_str(r[10]),
                        clean_str(r[11], max_len=300),
                        to_int(r[12]), to_int(r[13]), to_int(r[14]), to_int(r[15]),
                        acad_map.get(sid, 0), "dwd_scholar"])
    n_scholars.close()

    w = Writer("organizations.csv",
               ["org_key", "name_zh", "name_en", "org_type", "country_or_province",
                "city", "school_nature", "est_year", "source_org_id", "enriched_from"])
    for k in org_keys_list:
        o = org_pool[k]
        w.row([k, o["name_zh"], o["name_en"], o["org_type"], o["country_or_province"],
               o["city"], o["school_nature"], o["est_year"], o["source_org_id"], o["enriched_from"]])
    n_orgs = w.close()

    n_papers = n_authored = 0
    if ENABLE_PAPERS:
        w = Writer("papers.csv",
                   ["paper_id", "source_t_id", "zh_name", "en_name", "title", "authors", "doi",
                    "publication_en_name", "cover_date_start", "paper_url", "abstract_zh", "source_table"])
        for row in paper_rows:
            w.row(row)
        n_papers = w.close()

        w = Writer("published.csv",
                   ["scholar_id", "paper_id", "record_id", "source_t_id", "source_table",
                    "year", "citations", "publish_time", "publication_id"])
        for row in authored_rows:
            w.row(row)
        n_authored = w.close()

    w = Writer("research_fields.csv", ["field_key", "field_name", "source_table"])
    for row in field_rows:
        w.row(row)
    n_fields = w.close()

    w = Writer("coauthor_with.csv",
               ["scholar_id", "co_scholar_id", "record_id", "source_t_id", "source_table",
                "co_paper_count", "relation_weight"])
    for row in coauthor_rows:
        w.row(row)
    n_co = w.close()

    w = Writer("worked_at.csv",
               ["scholar_id", "org_key", "record_id", "source_t_id", "source_table",
                "seq_no", "start_time", "end_time", "is_current",
                "department_zh", "department_en", "position_zh", "position_en"])
    for row in worked_rows:
        w.row(row)
    n_work = w.close()

    w = Writer("studied_at.csv",
               ["scholar_id", "org_key", "record_id", "source_t_id", "source_table",
                "seq_no", "start_time", "end_time", "is_current",
                "department_zh", "department_en", "degree_zh", "degree_en",
                "major_zh", "major_en"])
    for row in edu_rows:
        w.row(row)
    n_edu = w.close()

    w = Writer("researches_in.csv",
               ["scholar_id", "field_key", "record_id", "source_t_id", "source_table", "field_index"])
    for row in sfr_rows:
        w.row(row)
    n_sfr = w.close()

    summary = {
        "plan": "v2 中规模扩容版",
        "extracted_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_seconds": round(time.time() - t_start, 2),
        "nodes": {"Scholar": n_scholars.n, "Organization": n_orgs.n, "Paper": n_papers,
                  "ResearchField": n_fields.n,
                  "total": n_scholars.n + n_orgs.n + n_papers + n_fields.n},
        "relationships": {"COAUTHOR_WITH": n_co, "WORKED_AT": n_work, "STUDIED_AT": n_edu,
                          "PUBLISHED": n_authored, "RESEARCHES_IN": n_sfr.n,
                          "total": n_co + n_work + n_edu + n_authored + n_sfr.n},
        "highlights": {"core_seeds": len(core_ids), "expanded_scholars": len(expanded_ids),
                       "supplemented_current_worked_at": supplemented,
                       "co_published_papers_in_graph": n_shared_verified,
                       "enriched_orgs": enriched},
    }
    with open(os.path.join(OUT_DIR, "extract_summary.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    log(f"全部抽数完成，总耗时 {summary['elapsed_seconds']}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
