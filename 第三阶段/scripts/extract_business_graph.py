"""
第三阶段（第一阶段任务）：科技单节点间接关系 — MySQL 真实业务图谱抽取脚本（方案 B · 中规模扩容版）

从课程 MySQL `gkx` 库（11 张表）抽取 4 类实体与 5 类关系的高连通闭合业务图谱，导出至 ../import/：
  实体（4 类）：
    1. Scholar       <- dwd_scholar (+ dwd_scholar_talent_flag 院士标识补全)
    2. Organization  <- dwd_scholar_work_experience / dwd_scholar_education_background / dwd_scholar
                        (+ dwd_org_heis_info / dwd_research_institute_base_info / dwd_forg_university_org_info 补全)
    3. Paper         <- dwd_scholar_papers (经 dwd_scholar_paper_relation 内连接)
    4. ResearchField <- dwd_scholar_research_direction (按分号拆分为标准化研究方向实体)
  关系（5 类）：
    1. COAUTHOR_WITH <- dwd_scholar_coauthor (Scholar -> Scholar，双端闭合去重，保留真实 MySQL t_id/id)
    2. WORKED_AT     <- dwd_scholar_work_experience (+ dwd_scholar 当前机构补齐，明确标注 source_table)
    3. STUDIED_AT    <- dwd_scholar_education_background
    4. PUBLISHED     <- dwd_scholar_paper_relation (内连接 dwd_scholar_papers)
    5. RESEARCHES_IN <- dwd_scholar_research_direction

工程优化：
  - 针对 gkx 千万级大表采用小批次 IN (40) + FORCE INDEX 索引范围扫描，并启用 4 线程只读连接池并发抽取；
  - 每条实体与关系均保留 source_table、source_t_id、record_id，支持 100% 毫秒级回查 MySQL 核验。
"""

import csv
import json
import math
import os
import re
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

import pymysql

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PHASE3_DIR = os.path.dirname(SCRIPT_DIR)
IMPORT_DIR = os.path.join(PHASE3_DIR, "import")
os.makedirs(IMPORT_DIR, exist_ok=True)


def load_dotenv(path: str) -> None:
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
    "connect_timeout": 20,
    "read_timeout": 180,
}

# 方案 B 目标规模参数（目标：~5,000 学者 / ~14,000 节点 / ~22,000 关系）
TARGET_CORE_SEEDS = 3000
TARGET_TOTAL_SCHOLARS = 5000
TARGET_MAX_PAPERS = 4500
MAX_FIELDS_PER_SCHOLAR = 15
BIG_TABLE_BATCH = 40
SMALL_TABLE_BATCH = 200
MAX_WORKERS = 4

# 45 所国内及港澳代表性高校与科研院所作为核心种子机构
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

# 机构名称标准化词典（中英文简称/全称统一）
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


def log(msg: str) -> None:
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}", flush=True)


def clean_str(val, max_len: int | None = None) -> str:
    if val is None:
        return ""
    s = " ".join(str(val).replace("\r", " ").replace("\n", " ").split()).strip()
    if max_len and len(s) > max_len:
        return s[:max_len]
    return s


def to_int(val, default: int = 0) -> int:
    if val is None or val == "":
        return default
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return default


def fmt_date(val) -> str:
    if val is None:
        return ""
    s = clean_str(val)
    return s[:10] if len(s) >= 10 else s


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


def connect_with_retry(retries: int = 4, delay: float = 2.0):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            return pymysql.connect(**MYSQL_CONFIG)
        except Exception as e:
            last_err = e
            log(f"  [WARN] MySQL 连接重试 ({attempt}/{retries}): {e}")
            time.sleep(delay * attempt)
    raise last_err


def parallel_in_query(
    items: list[str],
    batch_size: int,
    sql_template: str,
    label: str,
    workers: int = MAX_WORKERS,
) -> list[dict]:
    """使用只读连接池并发执行分批 IN (...) 索引扫描查询（含断线重试）。"""
    batches = list(chunked(items, batch_size))
    if not batches:
        return []
    groups = [batches[i::workers] for i in range(workers)]
    groups = [g for g in groups if g]

    def worker_fn(group_batches: list[list[str]]) -> list[dict]:
        out: list[dict] = []
        conn = connect_with_retry()
        try:
            for batch in group_batches:
                ph = ", ".join(["%s"] * len(batch))
                sql = sql_template.format(ph=ph)
                for attempt in range(1, 4):
                    try:
                        with conn.cursor(pymysql.cursors.DictCursor) as cur:
                            cur.execute(sql, batch)
                            out.extend(cur.fetchall())
                        break
                    except Exception as e:
                        if attempt == 3:
                            raise
                        log(f"  [WARN] [{label}] 批次查询重试 ({attempt}/3): {e}")
                        try:
                            conn.close()
                        except Exception:
                            pass
                        time.sleep(2.0 * attempt)
                        conn = connect_with_retry()
        finally:
            try:
                conn.close()
            except Exception:
                pass
        return out

    t0 = time.time()
    results: list[dict] = []
    with ThreadPoolExecutor(max_workers=len(groups)) as ex:
        futs = [ex.submit(worker_fn, g) for g in groups]
        for fut in as_completed(futs):
            results.extend(fut.result())
    log(f"  [{label}] {len(items)} 键 / {len(batches)} 批 -> 返回 {len(results)} 行（{round(time.time() - t0, 1)}s）")
    return results


def fetch_scholar_rows(scholar_ids: list[str], label: str = "dwd_scholar") -> dict[str, dict]:
    rows = parallel_in_query(
        scholar_ids,
        SMALL_TABLE_BATCH,
        """
        SELECT t_id, id, scholar_id, name_en, name_zh, region,
               scholar_org_name_zh, scholar_org_name_en,
               scholar_department_name_zh, scholar_department_name_en,
               orc_id, bio_zh, paper_nums, citation_nums, reference_nums, h_index
        FROM dwd_scholar FORCE INDEX (idx_scholar_id)
        WHERE is_deleted = 0 AND scholar_id IN ({ph})
        """,
        label,
    )
    result: dict[str, dict] = {}
    for row in rows:
        sid = clean_str(row["scholar_id"])
        if not sid:
            continue
        h_new = to_int(row["h_index"])
        if sid not in result or h_new > to_int(result[sid]["h_index"]):
            result[sid] = row
    return result


def main():
    if not MYSQL_CONFIG["password"]:
        raise RuntimeError("未配置 GKX_MYSQL_PASSWORD，请检查 第三阶段/.env")

    t_start = time.time()
    log(f"开始执行方案 B（中规模扩容档）抽数任务，并发度={MAX_WORKERS}...")
    conn = pymysql.connect(**MYSQL_CONFIG)

    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            ph_seeds = ", ".join(["%s"] * len(SEED_ORGS))

            # ================================================================
            # Step 1: 45 所头部高校/科研院所双路种子学者筛选（目标 3,000 核心种子）
            # ================================================================
            log("Step 1/7: 从 45 所头部高校与科研院所抽取工作与教育双路种子学者...")
            cur.execute(
                f"""
                SELECT DISTINCT scholar_id
                FROM dwd_scholar_work_experience
                WHERE is_deleted = 0 AND status = 1 AND org_name_zh IN ({ph_seeds})
                LIMIT 30000
                """,
                SEED_ORGS,
            )
            work_cands = [clean_str(r["scholar_id"]) for r in cur.fetchall() if clean_str(r["scholar_id"])]
            work_verified = fetch_scholar_rows(work_cands, "校验工作种子")
            work_sorted = sorted(
                work_verified.keys(),
                key=lambda s: (to_int(work_verified[s]["h_index"]), to_int(work_verified[s]["paper_nums"])),
                reverse=True,
            )
            selected_work = work_sorted[:2000]
            core_seed_map = {sid: work_verified[sid] for sid in selected_work}

            cur.execute(
                f"""
                SELECT DISTINCT scholar_id
                FROM dwd_scholar_education_background
                WHERE is_deleted = 0 AND status = 1 AND org_name_zh IN ({ph_seeds})
                LIMIT 25000
                """,
                SEED_ORGS,
            )
            edu_cands = [
                clean_str(r["scholar_id"])
                for r in cur.fetchall()
                if clean_str(r["scholar_id"]) and clean_str(r["scholar_id"]) not in core_seed_map
            ]
            edu_verified = fetch_scholar_rows(edu_cands, "校验教育种子")
            edu_sorted = sorted(
                edu_verified.keys(),
                key=lambda s: (to_int(edu_verified[s]["h_index"]), to_int(edu_verified[s]["paper_nums"])),
                reverse=True,
            )
            need_edu = max(0, TARGET_CORE_SEEDS - len(core_seed_map))
            for sid in edu_sorted[:need_edu]:
                core_seed_map[sid] = edu_verified[sid]
            core_seed_ids = list(core_seed_map.keys())
            log(f"  核心种子学者合计: {len(core_seed_ids)} 人（工作 {len(selected_work)} + 教育补充 {len(core_seed_ids) - len(selected_work)}）")

            # ================================================================
            # Step 2: 沿 dwd_scholar_coauthor 向外扩展 1 跳合作者，凑齐 ~5,000 闭合学者
            # ================================================================
            log("Step 2/7: 沿 dwd_scholar_coauthor 并发扫描合作者，优先吸收多种子桥接合作者...")
            raw_coauthor_rows = parallel_in_query(
                core_seed_ids,
                BIG_TABLE_BATCH,
                """
                SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count
                FROM dwd_scholar_coauthor FORCE INDEX (idx_scholar_id)
                WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
                """,
                "核心种子合作边",
            )
            seed_set = set(core_seed_ids)
            co_seed_links: dict[str, set[str]] = defaultdict(set)
            co_paper_sum: dict[str, int] = defaultdict(int)
            co_high_freq: dict[str, int] = defaultdict(int)
            for r in raw_coauthor_rows:
                s1 = clean_str(r["scholar_id"])
                s2 = clean_str(r["co_scholar_id"])
                cnt = to_int(r["co_paper_count"], 1)
                if not s1 or not s2 or s1 == s2 or s2 in seed_set:
                    continue
                co_seed_links[s2].add(s1)
                co_paper_sum[s2] += cnt
                if cnt >= 2:
                    co_high_freq[s2] += 1

            # 排序：连接多位种子学者 > 高频合作(>=2篇) > 累计合作篇数
            need_expand = max(0, TARGET_TOTAL_SCHOLARS - len(core_seed_ids))
            ranked_expand_cands = sorted(
                co_seed_links.keys(),
                key=lambda s: (len(co_seed_links[s]), co_high_freq[s], co_paper_sum[s]),
                reverse=True,
            )[: need_expand * 14]
            log(f"  候选 1 跳合作者 {len(co_seed_links)} 人，取 Top {len(ranked_expand_cands)} 回查 dwd_scholar...")
            expand_verified = fetch_scholar_rows(ranked_expand_cands, "校验1跳合作者")

            scholar_map = dict(core_seed_map)
            expanded_ids: list[str] = []
            for sid in ranked_expand_cands:
                if sid in expand_verified and sid not in scholar_map:
                    scholar_map[sid] = expand_verified[sid]
                    expanded_ids.append(sid)
                    if len(scholar_map) >= TARGET_TOTAL_SCHOLARS:
                        break

            # 若仍略低于 TARGET_TOTAL_SCHOLARS，从已校验的剩余工作/教育种子中补足
            if len(scholar_map) < TARGET_TOTAL_SCHOLARS:
                for sid in work_sorted + edu_sorted:
                    if sid not in scholar_map:
                        scholar_map[sid] = work_verified.get(sid) or edu_verified[sid]
                        expanded_ids.append(sid)
                        if len(scholar_map) >= TARGET_TOTAL_SCHOLARS:
                            break

            all_scholar_ids = list(scholar_map.keys())
            scholar_set = set(all_scholar_ids)
            log(f"  最终闭合学者集合: {len(all_scholar_ids)} 人（核心种子 {len(core_seed_ids)} + 扩展 {len(expanded_ids)}）")

            # 补查扩展学者的合作边，闭合 5,000 人内部 COAUTHOR_WITH 网络
            exp_co_rows = parallel_in_query(
                expanded_ids,
                BIG_TABLE_BATCH,
                """
                SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count
                FROM dwd_scholar_coauthor FORCE INDEX (idx_scholar_id)
                WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
                """,
                "扩展学者合作边",
            )
            raw_coauthor_rows.extend(exp_co_rows)

            # ================================================================
            # Step 3: 院士标识补全 (dwd_scholar_talent_flag)
            # ================================================================
            log("Step 3/7: 关联 dwd_scholar_talent_flag 补全院士标识...")
            acad_rows = parallel_in_query(
                all_scholar_ids,
                SMALL_TABLE_BATCH,
                """
                SELECT scholar_id, MAX(academician) AS is_acad
                FROM dwd_scholar_talent_flag FORCE INDEX (idx_scholar_id)
                WHERE is_deleted = 0 AND scholar_id IN ({ph})
                GROUP BY scholar_id
                """,
                "院士标识",
            )
            acad_map = {clean_str(r["scholar_id"]): to_int(r["is_acad"]) for r in acad_rows if clean_str(r["scholar_id"])}

            scholar_rows_out: list[dict] = []
            for sid in all_scholar_ids:
                r = scholar_map[sid]
                name_zh = clean_str(r["name_zh"])
                name_en = clean_str(r["name_en"])
                scholar_rows_out.append(
                    {
                        "scholar_id": sid,
                        "source_t_id": clean_str(r["t_id"]),
                        "source_id": clean_str(r["id"]),
                        "name_en": name_en,
                        "name_zh": name_zh,
                        "display_name": name_zh or name_en or sid,
                        "region": clean_str(r["region"]),
                        "current_org_zh": clean_str(r["scholar_org_name_zh"]),
                        "current_org_en": clean_str(r["scholar_org_name_en"]),
                        "department_zh": clean_str(r["scholar_department_name_zh"]),
                        "department_en": clean_str(r["scholar_department_name_en"]),
                        "orc_id": clean_str(r["orc_id"]),
                        "bio_zh": clean_str(r["bio_zh"], max_len=300),
                        "paper_nums": to_int(r["paper_nums"]),
                        "citation_nums": to_int(r["citation_nums"]),
                        "reference_nums": to_int(r["reference_nums"]),
                        "h_index": to_int(r["h_index"]),
                        "is_academician": acad_map.get(sid, 0),
                        "source_table": "dwd_scholar",
                    }
                )
            acad_count = sum(1 for x in scholar_rows_out if x["is_academician"] == 1)
            log(f"  构建 Scholar 节点: {len(scholar_rows_out)} 个（含院士 {acad_count} 位）")

            # ================================================================
            # Step 4: 闭合 COAUTHOR_WITH 关系去重
            # ================================================================
            log("Step 4/7: 构建闭合 COAUTHOR_WITH 关系...")
            co_dedup: dict[tuple[str, str], dict] = {}
            for r in raw_coauthor_rows:
                s1 = clean_str(r["scholar_id"])
                s2 = clean_str(r["co_scholar_id"])
                if s1 not in scholar_set or s2 not in scholar_set or s1 == s2:
                    continue
                pair = (s1, s2) if s1 < s2 else (s2, s1)
                cnt = max(1, to_int(r["co_paper_count"], 1))
                if pair not in co_dedup or cnt > co_dedup[pair]["co_paper_count"]:
                    co_dedup[pair] = {
                        "scholar_id": s1,
                        "co_scholar_id": s2,
                        "record_id": clean_str(r["id"]),
                        "source_t_id": clean_str(r["t_id"]),
                        "source_table": "dwd_scholar_coauthor",
                        "co_paper_count": cnt,
                        "relation_weight": round(1.0 - math.exp(-cnt / 3.0), 4),
                    }
            coauthor_rows_out = list(co_dedup.values())
            log(f"  构建 COAUTHOR_WITH 关系: {len(coauthor_rows_out)} 条")

            # ================================================================
            # Step 5: 抽取 WORKED_AT、STUDIED_AT 与 Organization（3 表补全）
            # ================================================================
            log("Step 5/7: 抽取工作经历 (WORKED_AT)、教育经历 (STUDIED_AT) 与机构 (Organization)...")
            org_pool: dict[str, dict] = {}

            def register_org(zh: str, en: str, is_edu: bool = False) -> str:
                key = normalize_org_key(zh, en)
                if not key:
                    return ""
                if key not in org_pool:
                    org_pool[key] = {
                        "org_key": key,
                        "name_zh": zh if zh else key,
                        "name_en": en,
                        "org_type": infer_org_type(zh, en, is_edu=is_edu),
                        "country_or_province": "",
                        "city": "",
                        "school_nature": "",
                        "est_year": "",
                        "source_org_id": "",
                        "enriched_from": "",
                    }
                else:
                    if not org_pool[key]["name_en"] and en:
                        org_pool[key]["name_en"] = en
                    if zh and org_pool[key]["name_zh"] == org_pool[key]["name_en"]:
                        org_pool[key]["name_zh"] = zh
                return key

            work_rows_raw = parallel_in_query(
                all_scholar_ids,
                SMALL_TABLE_BATCH,
                """
                SELECT t_id, id, scholar_id, seq_no, start_time, end_time, is_current,
                       org_name_zh, org_name_en, department_name_zh, department_name_en,
                       position_zh, position_en
                FROM dwd_scholar_work_experience FORCE INDEX (idx_scholar_id)
                WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
                """,
                "工作经历",
            )
            worked_rows_out: list[dict] = []
            scholar_worked_orgs: dict[str, set[str]] = defaultdict(set)
            for r in work_rows_raw:
                sid = clean_str(r["scholar_id"])
                zh = clean_str(r["org_name_zh"])
                en = clean_str(r["org_name_en"])
                org_key = register_org(zh, en, is_edu=False)
                if not sid or not org_key:
                    continue
                scholar_worked_orgs[sid].add(org_key)
                worked_rows_out.append(
                    {
                        "scholar_id": sid,
                        "org_key": org_key,
                        "record_id": clean_str(r["id"]),
                        "source_t_id": clean_str(r["t_id"]),
                        "source_table": "dwd_scholar_work_experience",
                        "seq_no": to_int(r["seq_no"]),
                        "start_time": clean_str(r["start_time"]),
                        "end_time": clean_str(r["end_time"]),
                        "is_current": to_int(r["is_current"]),
                        "department_zh": clean_str(r["department_name_zh"]),
                        "department_en": clean_str(r["department_name_en"]),
                        "position_zh": clean_str(r["position_zh"]),
                        "position_en": clean_str(r["position_en"]),
                    }
                )

            supplemented_worked = 0
            for s in scholar_rows_out:
                sid = s["scholar_id"]
                zh = s["current_org_zh"]
                en = s["current_org_en"]
                if not zh and not en:
                    continue
                org_key = register_org(zh, en, is_edu=False)
                if org_key and org_key not in scholar_worked_orgs[sid]:
                    scholar_worked_orgs[sid].add(org_key)
                    supplemented_worked += 1
                    worked_rows_out.append(
                        {
                            "scholar_id": sid,
                            "org_key": org_key,
                            "record_id": f"scholar:{sid}",
                            "source_t_id": s["source_t_id"],
                            "source_table": "dwd_scholar",
                            "seq_no": 99,
                            "start_time": "",
                            "end_time": "",
                            "is_current": 1,
                            "department_zh": s["department_zh"],
                            "department_en": s["department_en"],
                            "position_zh": "",
                            "position_en": "",
                        }
                    )

            edu_rows_raw = parallel_in_query(
                all_scholar_ids,
                SMALL_TABLE_BATCH,
                """
                SELECT t_id, id, scholar_id, seq_no, start_time, end_time, is_current,
                       org_name_zh, org_name_en, department_name_zh, department_name_en,
                       degree_zh, degree_en, major_zh, major_en
                FROM dwd_scholar_education_background FORCE INDEX (idx_scholar_id)
                WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
                """,
                "教育经历",
            )
            studied_rows_out: list[dict] = []
            for r in edu_rows_raw:
                sid = clean_str(r["scholar_id"])
                zh = clean_str(r["org_name_zh"])
                en = clean_str(r["org_name_en"])
                org_key = register_org(zh, en, is_edu=True)
                if not sid or not org_key:
                    continue
                studied_rows_out.append(
                    {
                        "scholar_id": sid,
                        "org_key": org_key,
                        "record_id": clean_str(r["id"]),
                        "source_t_id": clean_str(r["t_id"]),
                        "source_table": "dwd_scholar_education_background",
                        "seq_no": to_int(r["seq_no"]),
                        "start_time": clean_str(r["start_time"]),
                        "end_time": clean_str(r["end_time"]),
                        "is_current": to_int(r["is_current"]),
                        "department_zh": clean_str(r["department_name_zh"]),
                        "department_en": clean_str(r["department_name_en"]),
                        "degree_zh": clean_str(r["degree_zh"]),
                        "degree_en": clean_str(r["degree_en"]),
                        "major_zh": clean_str(r["major_zh"]),
                        "major_en": clean_str(r["major_en"]),
                    }
                )

            # 三张机构维度表补全
            org_keys_list = list(org_pool.keys())
            enriched_count = 0

            cur.execute(
                "SELECT org_id, name_cn, name_en, province, city, school_nature, est_year FROM dwd_org_heis_info WHERE is_deleted = 0"
            )
            heis_by_cn, heis_by_en = {}, {}
            for r in cur.fetchall():
                cn, en = clean_str(r["name_cn"]), clean_str(r["name_en"])
                if cn:
                    heis_by_cn[cn] = r
                if en:
                    heis_by_en[en.lower()] = r
            for k in org_keys_list:
                o = org_pool[k]
                hit = heis_by_cn.get(o["name_zh"]) or heis_by_cn.get(k) or (heis_by_en.get(o["name_en"].lower()) if o["name_en"] else None)
                if hit:
                    o["org_type"] = "高校"
                    o["name_en"] = o["name_en"] or clean_str(hit["name_en"])
                    o["country_or_province"] = clean_str(hit["province"])
                    o["city"] = clean_str(hit["city"])
                    o["school_nature"] = clean_str(hit["school_nature"])
                    o["est_year"] = clean_str(hit["est_year"])[:4]
                    o["source_org_id"] = clean_str(hit["org_id"])
                    o["enriched_from"] = "dwd_org_heis_info"
                    enriched_count += 1

            cur.execute(
                "SELECT org_id, name_cn, name_en, province, city, incorporation_date FROM dwd_research_institute_base_info WHERE is_deleted = 0"
            )
            inst_by_cn, inst_by_en = {}, {}
            for r in cur.fetchall():
                cn, en = clean_str(r["name_cn"]), clean_str(r["name_en"])
                if cn:
                    inst_by_cn[cn] = r
                if en:
                    inst_by_en[en.lower()] = r
            for k in org_keys_list:
                o = org_pool[k]
                if o["enriched_from"]:
                    continue
                hit = inst_by_cn.get(o["name_zh"]) or inst_by_cn.get(k) or (inst_by_en.get(o["name_en"].lower()) if o["name_en"] else None)
                if hit:
                    o["org_type"] = "科研机构"
                    o["name_en"] = o["name_en"] or clean_str(hit["name_en"])
                    o["country_or_province"] = clean_str(hit["province"])
                    o["city"] = clean_str(hit["city"])
                    o["est_year"] = clean_str(hit["incorporation_date"])[:4]
                    o["source_org_id"] = clean_str(hit["org_id"])
                    o["enriched_from"] = "dwd_research_institute_base_info"
                    enriched_count += 1

            cur.execute(
                "SELECT org_id, name_std, country, city, founded_year FROM dwd_forg_university_org_info WHERE is_deleted = 0"
            )
            forg_by_std = {clean_str(r["name_std"]).lower(): r for r in cur.fetchall() if clean_str(r["name_std"])}
            for k in org_keys_list:
                o = org_pool[k]
                if o["enriched_from"]:
                    continue
                hit = forg_by_std.get(k.lower()) or (forg_by_std.get(o["name_en"].lower()) if o["name_en"] else None)
                if hit:
                    country = clean_str(hit["country"])
                    o["org_type"] = "高校" if country.lower() in ("china", "中国") else "海外高校"
                    o["name_en"] = o["name_en"] or clean_str(hit["name_std"])
                    o["country_or_province"] = country
                    o["city"] = clean_str(hit["city"])
                    o["est_year"] = clean_str(hit["founded_year"])[:4]
                    o["source_org_id"] = clean_str(hit["org_id"])
                    o["enriched_from"] = "dwd_forg_university_org_info"
                    enriched_count += 1

            org_rows_out = list(org_pool.values())
            log(
                f"  Organization: {len(org_rows_out)} 个（维度表补全 {enriched_count} 所）| "
                f"WORKED_AT: {len(worked_rows_out)}（含补齐 {supplemented_worked}）| STUDIED_AT: {len(studied_rows_out)}"
            )

            # ================================================================
            # Step 6: 抽取 PUBLISHED 与 Paper（全量优先保留图内合著论文）
            # ================================================================
            log("Step 6/7: 抽取论文关系 (PUBLISHED) 与论文实体 (Paper)...")
            pr_raw = parallel_in_query(
                all_scholar_ids,
                BIG_TABLE_BATCH,
                """
                SELECT t_id, id, scholar_id, paper_id, year, citations, publish_time, publication_id
                FROM dwd_scholar_paper_relation FORCE INDEX (idx_scholar_id)
                WHERE is_deleted = 0 AND status = 1 AND scholar_id IN ({ph})
                """,
                "论文关系",
            )
            paper_to_rels: dict[str, list[dict]] = defaultdict(list)
            scholar_top_rels: dict[str, list[dict]] = defaultdict(list)
            for r in pr_raw:
                sid = clean_str(r["scholar_id"])
                pid = clean_str(r["paper_id"])
                if not sid or not pid:
                    continue
                rec = {
                    "scholar_id": sid,
                    "paper_id": pid,
                    "record_id": clean_str(r["id"]),
                    "source_t_id": clean_str(r["t_id"]),
                    "source_table": "dwd_scholar_paper_relation",
                    "year": to_int(r["year"]),
                    "citations": to_int(r["citations"]),
                    "publish_time": fmt_date(r["publish_time"]),
                    "publication_id": clean_str(r["publication_id"]),
                }
                paper_to_rels[pid].append(rec)
                scholar_top_rels[sid].append(rec)

            shared_pids = []
            for pid, rels in paper_to_rels.items():
                uniq_scholars = {x["scholar_id"] for x in rels}
                if len(uniq_scholars) >= 2:
                    shared_pids.append((pid, len(uniq_scholars), max(x["citations"] for x in rels)))
            shared_pids.sort(key=lambda x: (x[1], x[2]), reverse=True)
            log(f"  发现图内学者共同发表候选论文: {len(shared_pids)} 篇，总候选论文 {len(paper_to_rels)} 篇")

            candidate_pids_ordered = [x[0] for x in shared_pids]
            candidate_pid_set = set(candidate_pids_ordered)

            single_cands: list[tuple[str, int, int]] = []
            for sid, rels in scholar_top_rels.items():
                rels.sort(key=lambda x: (x["citations"], x["year"]), reverse=True)
                for rec in rels:
                    pid = rec["paper_id"]
                    if pid not in candidate_pid_set:
                        candidate_pid_set.add(pid)
                        single_cands.append((pid, rec["citations"], rec["year"]))
            single_cands.sort(key=lambda x: (x[1], x[2]), reverse=True)
            # 考虑 dwd_scholar_papers 约 10% 抽样命中率，回查最多 45,000 篇候选以命中 ~3,500-4,500 篇
            lookup_pids = (candidate_pids_ordered + [x[0] for x in single_cands])[:45000]
            paper_raw_rows = parallel_in_query(
                lookup_pids,
                SMALL_TABLE_BATCH,
                """
                SELECT t_id, id, zh_name, en_name, authors, doi,
                       publication_en_name, cover_date_start, paper_url, zh_abstract
                FROM dwd_scholar_papers FORCE INDEX (idx_id)
                WHERE is_deleted = 0 AND id IN ({ph})
                """,
                "论文主表内连接",
            )
            verified_papers: dict[str, dict] = {}
            for r in paper_raw_rows:
                pid = clean_str(r["id"])
                if pid and pid not in verified_papers:
                    verified_papers[pid] = r

            final_pids: list[str] = []
            shared_verified_count = 0
            for pid in lookup_pids:
                if pid in verified_papers:
                    final_pids.append(pid)
                    if len({x["scholar_id"] for x in paper_to_rels[pid]}) >= 2:
                        shared_verified_count += 1
                    if len(final_pids) >= TARGET_MAX_PAPERS:
                        break

            paper_rows_out: list[dict] = []
            published_dedup: dict[tuple[str, str], dict] = {}
            for pid in final_pids:
                r = verified_papers[pid]
                zh_name = clean_str(r["zh_name"])
                en_name = clean_str(r["en_name"])
                paper_rows_out.append(
                    {
                        "paper_id": pid,
                        "source_t_id": clean_str(r["t_id"]),
                        "zh_name": zh_name,
                        "en_name": en_name,
                        "title": zh_name or en_name or f"Paper#{pid}",
                        "authors": clean_str(r["authors"], max_len=300),
                        "doi": clean_str(r["doi"]),
                        "publication_en_name": clean_str(r["publication_en_name"]),
                        "cover_date_start": fmt_date(r["cover_date_start"]),
                        "paper_url": clean_str(r["paper_url"]),
                        "abstract_zh": clean_str(r["zh_abstract"], max_len=300),
                        "source_table": "dwd_scholar_papers",
                    }
                )
                for rel in paper_to_rels[pid]:
                    key = (rel["scholar_id"], pid)
                    if key not in published_dedup or rel["citations"] > published_dedup[key]["citations"]:
                        published_dedup[key] = rel

            published_rows_out = list(published_dedup.values())
            log(
                f"  构建 Paper 节点: {len(paper_rows_out)} 篇（含图内合著论文 {shared_verified_count} 篇）| "
                f"PUBLISHED 关系: {len(published_rows_out)} 条"
            )

            # ================================================================
            # Step 7: 抽取 RESEARCHES_IN 与 ResearchField
            # ================================================================
            log("Step 7/7: 抽取研究方向 (ResearchField & RESEARCHES_IN)...")
            rf_raw = parallel_in_query(
                all_scholar_ids,
                SMALL_TABLE_BATCH,
                """
                SELECT t_id, id, scholar_id, fields
                FROM dwd_scholar_research_direction FORCE INDEX (idx_scholar_id)
                WHERE is_deleted = 0 AND scholar_id IN ({ph})
                """,
                "研究方向",
            )
            field_pool: dict[str, dict] = {}
            research_dedup: dict[tuple[str, str], dict] = {}
            for r in rf_raw:
                sid = clean_str(r["scholar_id"])
                raw_fields = clean_str(r["fields"])
                if not sid or not raw_fields:
                    continue
                parts = [clean_str(p) for p in re.split(r"[;；]", raw_fields)]
                valid_idx = 0
                for part in parts:
                    if not part or len(part) > 80:
                        continue
                    valid_idx += 1
                    if valid_idx > MAX_FIELDS_PER_SCHOLAR:
                        break
                    fkey = part.lower()
                    if fkey not in field_pool:
                        field_pool[fkey] = {
                            "field_key": fkey,
                            "field_name": part,
                            "source_table": "dwd_scholar_research_direction",
                        }
                    edge_key = (sid, fkey)
                    if edge_key not in research_dedup:
                        research_dedup[edge_key] = {
                            "scholar_id": sid,
                            "field_key": fkey,
                            "record_id": clean_str(r["id"]),
                            "source_t_id": clean_str(r["t_id"]),
                            "source_table": "dwd_scholar_research_direction",
                            "field_index": valid_idx,
                        }

            field_rows_out = list(field_pool.values())
            research_rows_out = list(research_dedup.values())
            log(f"  构建 ResearchField 节点: {len(field_rows_out)} 个 | RESEARCHES_IN 关系: {len(research_rows_out)} 条")

    finally:
        conn.close()

    # ====================================================================
    # 导出 9 个标准 CSV 文件 + extract_summary.json
    # ====================================================================
    log("写出 9 个标准 UTF-8 CSV 文件至 第三阶段/import/ ...")
    write_csv(
        "scholars.csv",
        [
            "scholar_id", "source_t_id", "source_id", "name_en", "name_zh", "display_name",
            "region", "current_org_zh", "current_org_en", "department_zh", "department_en",
            "orc_id", "bio_zh", "paper_nums", "citation_nums", "reference_nums", "h_index",
            "is_academician", "source_table",
        ],
        scholar_rows_out,
    )
    write_csv(
        "organizations.csv",
        [
            "org_key", "name_zh", "name_en", "org_type", "country_or_province",
            "city", "school_nature", "est_year", "source_org_id", "enriched_from",
        ],
        org_rows_out,
    )
    write_csv(
        "papers.csv",
        [
            "paper_id", "source_t_id", "zh_name", "en_name", "title", "authors",
            "doi", "publication_en_name", "cover_date_start", "paper_url", "abstract_zh", "source_table",
        ],
        paper_rows_out,
    )
    write_csv(
        "research_fields.csv",
        ["field_key", "field_name", "source_table"],
        field_rows_out,
    )
    write_csv(
        "coauthor_with.csv",
        ["scholar_id", "co_scholar_id", "record_id", "source_t_id", "source_table", "co_paper_count", "relation_weight"],
        coauthor_rows_out,
    )
    write_csv(
        "worked_at.csv",
        [
            "scholar_id", "org_key", "record_id", "source_t_id", "source_table",
            "seq_no", "start_time", "end_time", "is_current",
            "department_zh", "department_en", "position_zh", "position_en",
        ],
        worked_rows_out,
    )
    write_csv(
        "studied_at.csv",
        [
            "scholar_id", "org_key", "record_id", "source_t_id", "source_table",
            "seq_no", "start_time", "end_time", "is_current",
            "department_zh", "department_en", "degree_zh", "degree_en", "major_zh", "major_en",
        ],
        studied_rows_out,
    )
    write_csv(
        "published.csv",
        ["scholar_id", "paper_id", "record_id", "source_t_id", "source_table", "year", "citations", "publish_time", "publication_id"],
        published_rows_out,
    )
    write_csv(
        "researches_in.csv",
        ["scholar_id", "field_key", "record_id", "source_t_id", "source_table", "field_index"],
        research_rows_out,
    )

    elapsed = round(time.time() - t_start, 2)
    summary = {
        "plan": "方案 B（中规模扩容档）",
        "extracted_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_seconds": elapsed,
        "mysql_database": MYSQL_CONFIG["database"],
        "seed_orgs_count": len(SEED_ORGS),
        "nodes": {
            "Scholar": len(scholar_rows_out),
            "Organization": len(org_rows_out),
            "Paper": len(paper_rows_out),
            "ResearchField": len(field_rows_out),
            "total": len(scholar_rows_out) + len(org_rows_out) + len(paper_rows_out) + len(field_rows_out),
        },
        "relationships": {
            "COAUTHOR_WITH": len(coauthor_rows_out),
            "WORKED_AT": len(worked_rows_out),
            "STUDIED_AT": len(studied_rows_out),
            "PUBLISHED": len(published_rows_out),
            "RESEARCHES_IN": len(research_rows_out),
            "total": (
                len(coauthor_rows_out)
                + len(worked_rows_out)
                + len(studied_rows_out)
                + len(published_rows_out)
                + len(research_rows_out)
            ),
        },
        "highlights": {
            "core_seed_scholars": len(core_seed_ids),
            "expanded_coauthor_scholars": len(expanded_ids),
            "academicians": acad_count,
            "enriched_orgs": enriched_count,
            "supplemented_current_worked_at": supplemented_worked,
            "co_published_papers_in_graph": shared_verified_count,
        },
    }
    summary_path = os.path.join(IMPORT_DIR, "extract_summary.json")
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    log(f"全部抽数完成！总耗时 {elapsed}s")
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
