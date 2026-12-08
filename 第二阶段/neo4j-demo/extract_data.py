"""
从 MySQL gkx 数据库抽取高完整度的闭合子集（Scholar + Organization + WORKED_AT），
导出为 Neo4j 可直接导入的 CSV 文件到 ./import/ 目录。
"""

import csv
import os
import pymysql

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
IMPORT_DIR = os.path.join(BASE_DIR, "import")
os.makedirs(IMPORT_DIR, exist_ok=True)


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

# 选取国内代表性头部高校作为核心种子机构，拉出其双表完整学者及跨机构全部工作履历
SEED_ORGS = [
    "清华大学",
    "北京大学",
    "浙江大学",
    "上海交通大学",
    "复旦大学",
    "中国科学技术大学",
    "哈尔滨工业大学",
    "中山大学",
]


def clean_str(val):
    if val is None:
        return ""
    return " ".join(str(val).replace("\r", " ").replace("\n", " ").split()).strip()


def main():
    if not MYSQL_CONFIG["password"]:
        raise RuntimeError(
            "未检测到 MySQL 密码。请先复制 .env.example 为 .env 并填入 GKX_MYSQL_PASSWORD，"
            "或通过环境变量传入：GKX_MYSQL_PASSWORD=xxx uv run --with pymysql python3 extract_data.py"
        )
    conn = pymysql.connect(**MYSQL_CONFIG)
    try:
        with conn.cursor(pymysql.cursors.DictCursor) as cur:
            placeholders = ", ".join(["%s"] * len(SEED_ORGS))

            # 第一步：先在种子高校中筛选出在 dwd_scholar 和 dwd_scholar_work_experience
            # 双表均存在、且关键字段完整的学者 scholar_id
            print("[1/3] 筛选高完整度核心学者...")
            cur.execute(f"""
                SELECT DISTINCT s.scholar_id
                FROM dwd_scholar_work_experience w
                INNER JOIN dwd_scholar s ON w.scholar_id = s.scholar_id
                WHERE w.is_deleted = 0
                  AND s.is_deleted = 0
                  AND w.org_name_zh IN ({placeholders})
                  AND w.org_name_en IS NOT NULL AND w.org_name_en != ''
                  AND w.start_time IS NOT NULL AND w.start_time != ''
                  AND ((w.end_time IS NOT NULL AND w.end_time != '') OR w.is_current = 1)
                  AND w.position_zh IS NOT NULL AND w.position_zh != ''
                  AND s.name_en IS NOT NULL AND s.name_en != ''
                  AND s.bio_zh IS NOT NULL AND s.bio_zh != ''
                  AND s.h_index > 0
                LIMIT 300
            """, SEED_ORGS)
            scholar_ids = [r["scholar_id"] for r in cur.fetchall()]
            print(f"      命中高完整度学者数: {len(scholar_ids)}")

            if not scholar_ids:
                raise RuntimeError("未查询到符合条件的学者，请检查筛选条件。")

            sid_placeholders = ", ".join(["%s"] * len(scholar_ids))

            # 第二步：拉取这些学者的完整基础信息
            print("[2/3] 抽取 Scholar 实体数据...")
            cur.execute(f"""
                SELECT
                    scholar_id, name_en, name_zh, region,
                    scholar_org_name_zh, scholar_org_name_en,
                    scholar_department_name_zh, orc_id, bio_zh,
                    paper_nums, citation_nums, h_index
                FROM dwd_scholar
                WHERE is_deleted = 0 AND scholar_id IN ({sid_placeholders})
            """, scholar_ids)
            scholars = cur.fetchall()

            # 第三步：拉取这些学者的全部有效工作经历（包含跨机构履历，构成丰富的间接路径）
            print("[3/3] 抽取 WORKED_AT 关系与 Organization 实体数据...")
            cur.execute(f"""
                SELECT
                    id AS record_id,
                    scholar_id,
                    seq_no,
                    start_time,
                    end_time,
                    is_current,
                    org_name_zh,
                    org_name_en,
                    department_name_zh,
                    department_name_en,
                    position_zh,
                    position_en
                FROM dwd_scholar_work_experience
                WHERE is_deleted = 0
                  AND scholar_id IN ({sid_placeholders})
                  AND org_name_zh IS NOT NULL AND org_name_zh != ''
            """, scholar_ids)
            work_rows = cur.fetchall()
    finally:
        conn.close()

    # 整理 Organization 实体（按 org_name_zh 去重标准化）
    orgs_map = {}
    cleaned_works = []
    scholar_org_pairs = set()

    for w in work_rows:
        org_zh = clean_str(w["org_name_zh"])
        org_en = clean_str(w["org_name_en"])
        sid = clean_str(w["scholar_id"])
        if not org_zh:
            continue
        if org_zh not in orgs_map:
            orgs_map[org_zh] = {"org_key": org_zh, "name_zh": org_zh, "name_en": org_en}
        elif not orgs_map[org_zh]["name_en"] and org_en:
            orgs_map[org_zh]["name_en"] = org_en

        scholar_org_pairs.add((sid, org_zh))
        cleaned_works.append({
            "record_id": str(w["record_id"]),
            "source_table": "dwd_scholar_work_experience",
            "scholar_id": sid,
            "org_key": org_zh,
            "seq_no": w["seq_no"] if w["seq_no"] is not None else 0,
            "start_time": clean_str(w["start_time"]),
            "end_time": clean_str(w["end_time"]),
            "is_current": int(w["is_current"]) if w["is_current"] is not None else 0,
            "department_zh": clean_str(w["department_name_zh"]),
            "department_en": clean_str(w["department_name_en"]),
            "position_zh": clean_str(w["position_zh"]),
            "position_en": clean_str(w["position_en"]),
        })

    # 补全：若学者在 dwd_scholar 中的当前所属机构未出现在其 work_experience 抽样记录中，
    # 则补充一条来自 dwd_scholar 的当前任职关系，显著提升跨机构连通性与完整度
    supplemented_cnt = 0
    for s in scholars:
        sid = clean_str(s["scholar_id"])
        cur_org_zh = clean_str(s["scholar_org_name_zh"])
        cur_org_en = clean_str(s["scholar_org_name_en"])
        if cur_org_zh and (sid, cur_org_zh) not in scholar_org_pairs:
            if cur_org_zh not in orgs_map:
                orgs_map[cur_org_zh] = {"org_key": cur_org_zh, "name_zh": cur_org_zh, "name_en": cur_org_en}
            elif not orgs_map[cur_org_zh]["name_en"] and cur_org_en:
                orgs_map[cur_org_zh]["name_en"] = cur_org_en
            scholar_org_pairs.add((sid, cur_org_zh))
            cleaned_works.append({
                "record_id": f"scholar:{sid}",
                "source_table": "dwd_scholar",
                "scholar_id": sid,
                "org_key": cur_org_zh,
                "seq_no": 99,
                "start_time": "",
                "end_time": "",
                "is_current": 1,
                "department_zh": clean_str(s["scholar_department_name_zh"]),
                "department_en": "",
                "position_zh": "现任学者",
                "position_en": "Current Affiliation",
            })
            supplemented_cnt += 1

    # 写 scholars.csv
    scholars_csv = os.path.join(IMPORT_DIR, "scholars.csv")
    with open(scholars_csv, "w", newline="", encoding="utf-8") as f:
        fields = [
            "scholar_id", "name_en", "name_zh", "region",
            "current_org_zh", "current_org_en", "department_zh",
            "orc_id", "bio_zh", "paper_nums", "citation_nums", "h_index",
        ]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for s in scholars:
            writer.writerow({
                "scholar_id": clean_str(s["scholar_id"]),
                "name_en": clean_str(s["name_en"]),
                "name_zh": clean_str(s["name_zh"]),
                "region": clean_str(s["region"]),
                "current_org_zh": clean_str(s["scholar_org_name_zh"]),
                "current_org_en": clean_str(s["scholar_org_name_en"]),
                "department_zh": clean_str(s["scholar_department_name_zh"]),
                "orc_id": clean_str(s["orc_id"]),
                "bio_zh": clean_str(s["bio_zh"])[:300],
                "paper_nums": s["paper_nums"] or 0,
                "citation_nums": s["citation_nums"] or 0,
                "h_index": s["h_index"] or 0,
            })

    # 写 organizations.csv
    orgs_csv = os.path.join(IMPORT_DIR, "organizations.csv")
    with open(orgs_csv, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["org_key", "name_zh", "name_en"])
        writer.writeheader()
        for o in orgs_map.values():
            writer.writerow(o)

    # 写 worked_at.csv
    works_csv = os.path.join(IMPORT_DIR, "worked_at.csv")
    with open(works_csv, "w", newline="", encoding="utf-8") as f:
        fields = [
            "record_id", "source_table", "scholar_id", "org_key", "seq_no",
            "start_time", "end_time", "is_current",
            "department_zh", "department_en", "position_zh", "position_en",
        ]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for w in cleaned_works:
            writer.writerow(w)

    # 统计完整度报告
    multi_org_scholars = {}
    for w in cleaned_works:
        multi_org_scholars.setdefault(w["scholar_id"], set()).add(w["org_key"])
    bridge_cnt = sum(1 for orgs in multi_org_scholars.values() if len(orgs) >= 2)

    print("\n================ 数据抽取完成 ================")
    print(f"  Scholar 节点数     : {len(scholars)} -> {scholars_csv}")
    print(f"  Organization 节点数: {len(orgs_map)} -> {orgs_csv}")
    print(f"  WORKED_AT 关系数   : {len(cleaned_works)} (其中来自 dwd_scholar 补齐当前机构 {supplemented_cnt} 条) -> {works_csv}")
    print(f"  跨 >=2 所机构的学者: {bridge_cnt} (可用于多跳间接关系桥接)")


if __name__ == "__main__":
    main()
