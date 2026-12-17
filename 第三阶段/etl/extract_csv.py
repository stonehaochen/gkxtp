# -*- coding: utf-8 -*-
"""业务二「科技单节点间接关系」数据子集抽取: MySQL -> CSV
读取 db.conf ([client] host/port/user/password) 连接 gkx 库,
按 schema_业务二科技单节点间接关系.md 的子集策略导出 CSV 到 export/。
"""
import configparser
import csv
import os
import sys
import time

import pymysql

DB_CONF = "db.conf"
OUT_DIR = "export"
BATCH = 500          # IN 查询每批 id 数
SEED_LIMIT = 500     # 种子专家上限(院士13 + 高被引)
H2_TOP = 5           # 二跳: 每个合作者最多取多少合作者
ENABLE_PAPERS = False  # 论文模块开关(relation->papers 关联率待核验)


def get_conn():
    cp = configparser.ConfigParser()
    cp.read(DB_CONF, encoding="utf-8")
    c = dict(cp["client"])
    return pymysql.connect(
        host=c["host"], port=int(c.get("port", "3306")), user=c["user"],
        password=c.get("password", ""), database=c.get("database", "gkx"),
        charset="utf8mb4", cursorclass=pymysql.cursors.Cursor,
    )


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


def chunks(seq, size=BATCH):
    seq = list(seq)
    for i in range(0, len(seq), size):
        yield seq[i:i + size]


def in_ph(n):
    return ",".join(["%s"] * n)


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    conn = get_conn()
    cur = conn.cursor()
    t0 = time.time()

    # 1. 种子: 院士 + 高被引学者 并集 (带缓存, 避免重复排序)
    cache = os.path.join(OUT_DIR, "seeds.txt")
    if os.path.exists(cache):
        with open(cache, encoding="utf-8") as f:
            seeds = [line.strip() for line in f if line.strip()]
        n_aca = -1
    else:
        cur.execute(
            "SELECT s.scholar_id FROM dwd_scholar s JOIN dwd_scholar_talent_flag f "
            "ON f.scholar_id=s.scholar_id "
            "WHERE f.academician=1 AND f.is_deleted=0 AND s.is_deleted=0")
        seeds = set(r[0] for r in cur.fetchall())
        n_aca = len(seeds)
        cur.execute(
            "SELECT scholar_id FROM dwd_scholar WHERE is_deleted=0 "
            "ORDER BY citation_nums DESC LIMIT %s", (SEED_LIMIT,))
        seeds.update(r[0] for r in cur.fetchall())
        seeds = sorted(seeds)
        with open(cache, "w", encoding="utf-8") as f:
            f.write("\n".join(seeds))
    print(f"seeds: {len(seeds)} (academicians {n_aca}, top-cited {SEED_LIMIT}) ({time.time()-t0:.0f}s)")

    # 2+3. 一跳 + 二跳合作边(先攒内存, 等学者主表校验后再过滤写出)
    co_rows = []
    neighbor_ids = set()
    for ch in chunks(seeds):
        cur.execute(
            f"SELECT scholar_id, co_scholar_id, co_paper_count FROM dwd_scholar_coauthor "
            f"WHERE is_deleted=0 AND scholar_id IN ({in_ph(len(ch))}) "
            f"ORDER BY co_paper_count DESC", ch)
        for r in cur.fetchall():
            if r[1] == r[0] or not r[1]:
                continue
            co_rows.append(tuple(r))
            neighbor_ids.add(r[1])
    print(f"1-hop neighbors: {len(neighbor_ids)} ({time.time()-t0:.0f}s)")

    neighbor_list = sorted(neighbor_ids)
    h2_ids = set()
    for ch in chunks(neighbor_list):
        cur.execute(
            f"SELECT scholar_id, co_scholar_id, co_paper_count FROM ("
            f"  SELECT scholar_id, co_scholar_id, co_paper_count,"
            f"         ROW_NUMBER() OVER (PARTITION BY scholar_id ORDER BY co_paper_count DESC) rn"
            f"  FROM dwd_scholar_coauthor WHERE is_deleted=0 AND scholar_id IN ({in_ph(len(ch))})"
            f") t WHERE rn <= %s", ch + [H2_TOP])
        for r in cur.fetchall():
            if r[1] == r[0] or not r[1]:
                continue
            co_rows.append(tuple(r))
            h2_ids.add(r[1])
    all_ids = sorted(set(seeds) | neighbor_ids | h2_ids)
    print(f"2-hop adds {len(h2_ids)}; coauthor rows {len(co_rows)}; "
          f"all scholar ids: {len(all_ids)} ({time.time()-t0:.0f}s)")

    # 4. 学者节点: 先查主表, 用真实存在的 id 集合过滤所有引用(合作边表引用了
    #    大量主表不存在的学者, 必须在导出前丢弃, 保证各 CSV 间 id 自洽)
    scholar_rows = []
    for ch in chunks(all_ids):
        cur.execute(
            f"SELECT scholar_id, name_zh, name_en, scholar_org_name_zh, citation_nums, h_index "
            f"FROM dwd_scholar WHERE is_deleted=0 AND scholar_id IN ({in_ph(len(ch))})", ch)
        scholar_rows.extend(cur.fetchall())
    valid_ids = set(r[0] for r in scholar_rows)
    print(f"scholars in main table: {len(valid_ids)}/{len(all_ids)} "
          f"(dangling refs dropped: {len(all_ids)-len(valid_ids)}) ({time.time()-t0:.0f}s)")

    w_co = Writer("coauthor_rel.csv", ["scholar_id", "co_scholar_id", "co_paper_count"])
    for sid, csid, cnt in co_rows:
        if sid in valid_ids and csid in valid_ids:
            w_co.row([sid, csid, cnt])
    w_co.close()

    talent = set()
    for ch in chunks(sorted(valid_ids)):
        cur.execute(f"SELECT scholar_id FROM dwd_scholar_talent_flag "
                    f"WHERE academician=1 AND is_deleted=0 AND scholar_id IN ({in_ph(len(ch))})", ch)
        talent.update(r[0] for r in cur.fetchall())
    research = {}
    w_fr = Writer("scholar_field_rel.csv", ["scholar_id", "field"])
    field_set = set()
    for ch in chunks(sorted(valid_ids)):
        cur.execute(f"SELECT scholar_id, fields FROM dwd_scholar_research_direction "
                    f"WHERE is_deleted=0 AND fields IS NOT NULL AND fields<>'' "
                    f"AND scholar_id IN ({in_ph(len(ch))})", ch)
        for sid, fs in cur.fetchall():
            for f in fs.split(";"):
                f = f.strip()
                if f:
                    research.setdefault(sid, []).append(f)
                    w_fr.row([sid, f])
                    field_set.add(f)
    w_fr.close()
    w_f = Writer("fields.csv", ["name"])
    for f in sorted(field_set):
        w_f.row([f])
    w_f.close()

    w_s = Writer("scholars.csv", ["scholar_id", "name_zh", "name_en", "org_name_zh",
                                  "citation_nums", "h_index", "is_academician", "research_fields"])
    for r in scholar_rows:
        w_s.row(list(r) + ["1" if r[0] in talent else "0", ";".join(research.get(r[0], []))])
    w_s.close()
    print(f"scholars done ({time.time()-t0:.0f}s)")

    # 5. 任职/教育边 + 机构名收集
    org_names = {}
    valid_list = sorted(valid_ids)
    w_we = Writer("work_exp.csv", ["scholar_id", "org_name", "org_name_en", "start_time",
                                   "end_time", "is_current", "position_zh", "department_zh"])
    for ch in chunks(valid_list):
        cur.execute(
            f"SELECT scholar_id, org_name_zh, org_name_en, start_time, end_time, is_current, "
            f"position_zh, department_name_zh FROM dwd_scholar_work_experience "
            f"WHERE is_deleted=0 AND org_name_zh IS NOT NULL AND org_name_zh<>'' "
            f"AND scholar_id IN ({in_ph(len(ch))})", ch)
        for r in cur.fetchall():
            w_we.row(r)
            org_names.setdefault(r[1], r[2] or "")
    w_we.close()
    print(f"work_exp done ({time.time()-t0:.0f}s)")

    w_ed = Writer("education.csv", ["scholar_id", "org_name", "org_name_en", "start_time",
                                    "end_time", "degree_zh", "major_zh", "department_zh"])
    for ch in chunks(valid_list):
        cur.execute(
            f"SELECT scholar_id, org_name_zh, org_name_en, start_time, end_time, degree_zh, "
            f"major_zh, department_name_zh FROM dwd_scholar_education_background "
            f"WHERE is_deleted=0 AND org_name_zh IS NOT NULL AND org_name_zh<>'' "
            f"AND scholar_id IN ({in_ph(len(ch))})", ch)
        for r in cur.fetchall():
            w_ed.row(r)
            org_names.setdefault(r[1], r[2] or "")
    w_ed.close()
    # 学者当前机构也作为 Org 节点(承载 CURRENT_ORG 边)
    for ch in chunks(valid_list):
        cur.execute(f"SELECT scholar_id, scholar_org_name_zh, scholar_org_name_en "
                    f"FROM dwd_scholar WHERE is_deleted=0 AND scholar_org_name_zh<>'' "
                    f"AND scholar_id IN ({in_ph(len(ch))})", ch)
        for sid, zn, en in cur.fetchall():
            if zn:
                org_names.setdefault(zn, en or "")
    print(f"org names: {len(org_names)} ({time.time()-t0:.0f}s)")

    # 6. 机构节点: 国内三表按中文名、海外表按英文名 依次匹配补属性
    names = sorted(org_names)
    org_props = {}
    ORG_SOURCES = [
        # (表, 匹配键, 属性列: (province, city, org_type))
        ("dwd_org_heis_info", "name_cn", "univ_type"),
        ("dwd_research_institute_base_info", "name_cn", "org_type"),
        ("dwd_org_base_info", "name_cn", "org_type"),
    ]
    for tbl, key_col, type_col in ORG_SOURCES:
        todo = [n for n in names if n not in org_props]
        if not todo:
            break
        try:
            for ch in chunks(todo, 200):
                cur.execute(
                    f"SELECT {key_col}, MAX(province), MAX(city), MAX({type_col}) FROM ("
                    f"  SELECT {key_col}, province, city, {type_col} FROM {tbl} "
                    f"  WHERE is_deleted=0 AND {key_col} IN ({in_ph(len(ch))}) LIMIT 5000"
                    f") t GROUP BY {key_col}", ch)
                for nm, pv, ct, tp in cur.fetchall():
                    if nm not in org_props:
                        org_props[nm] = (pv, ct, tp)
        except pymysql.err.MySQLError as e:
            print(f"  warn: {tbl} match failed: {e}")
    # 海外机构: 按英文名匹配, country 作 province
    en_names = {org_names[n].strip(): n for n in names if org_names.get(n, "").strip()}
    en_names.pop("", None)
    todo_en = [e for e in sorted(en_names) if en_names[e] not in org_props]
    try:
        for ch in chunks(todo_en, 200):
            cur.execute(
                f"SELECT name_en, MAX(country), MAX(city), MAX(company_type) FROM ("
                f"  SELECT name_en, country, city, company_type FROM dwd_forg_base_info "
                f"  WHERE is_deleted=0 AND name_en IN ({in_ph(len(ch))}) LIMIT 5000"
                f") t GROUP BY name_en", ch)
            for nm, pv, ct, tp in cur.fetchall():
                org_props.setdefault(en_names[nm], (pv, ct, tp))
    except pymysql.err.MySQLError as e:
        print(f"  warn: dwd_forg_base_info match failed: {e}")
    w_o = Writer("orgs.csv", ["name", "name_en", "province", "city", "org_type"])
    for nm in names:
        pv, ct, tp = org_props.get(nm, ("", "", ""))
        w_o.row([nm, org_names.get(nm, ""), pv, ct, tp])
    w_o.close()
    print(f"orgs done, matched {len(org_props)}/{len(names)} ({time.time()-t0:.0f}s)")

    # 7. 可选: 论文模块
    if ENABLE_PAPERS:
        w_a = Writer("authored_rel.csv", ["scholar_id", "paper_id", "year", "citations"])
        paper_ids = set()
        for ch in chunks(seeds + neighbor_list[:2000]):
            cur.execute(f"SELECT scholar_id, paper_id, year, citations FROM dwd_scholar_paper_relation "
                        f"WHERE is_deleted=0 AND scholar_id IN ({in_ph(len(ch))}) "
                        f"ORDER BY citations DESC LIMIT 200000", ch)
            for r in cur.fetchall():
                w_a.row(r)
                paper_ids.add(r[1])
        w_a.close()
        w_p = Writer("papers.csv", ["paper_id", "title_zh", "title_en", "doi"])
        for ch in chunks(sorted(paper_ids)):
            cur.execute(f"SELECT id, zh_name, en_name, doi FROM dwd_scholar_papers "
                        f"WHERE id IN ({in_ph(len(ch))})", ch)
            for r in cur.fetchall():
                w_p.row(r)
        w_p.close()
        print(f"papers done ({time.time()-t0:.0f}s)")

    conn.close()
    print(f"ALL DONE in {time.time()-t0:.0f}s")


if __name__ == "__main__":
    sys.exit(main())
