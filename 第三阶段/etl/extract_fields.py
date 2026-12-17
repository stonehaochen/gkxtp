# -*- coding: utf-8 -*-
"""补抽 Field 研究方向: 仅为 export/scholars.csv 中的学者生成
scholar_field_rel.csv 和 fields.csv"""
import configparser
import csv
import io
import os

import pymysql

OUT = "export"

cp = configparser.ConfigParser()
cp.read("db.conf", encoding="utf-8")
c = dict(cp["client"])
conn = pymysql.connect(host=c["host"], port=int(c.get("port", "3306")), user=c["user"],
                       password=c.get("password", ""), database=c.get("database", "gkx"),
                       charset="utf8mb4")
cur = conn.cursor()

with io.open(os.path.join(OUT, "scholars.csv"), encoding="utf-8") as f:
    ids = [row["scholar_id"] for row in csv.DictReader(f)]
print("scholars:", len(ids))

w_fr = open(os.path.join(OUT, "scholar_field_rel.csv"), "w", encoding="utf-8", newline="")
wf = csv.writer(w_fr)
wf.writerow(["scholar_id", "field"])
w_f = open(os.path.join(OUT, "fields.csv"), "w", encoding="utf-8", newline="")
wff = csv.writer(w_f)
wff.writerow(["name"])

field_set = set()
n_rel = 0
for i in range(0, len(ids), 500):
    ch = ids[i:i + 500]
    ph = ",".join(["%s"] * len(ch))
    cur.execute(
        f"SELECT scholar_id, fields FROM dwd_scholar_research_direction "
        f"WHERE is_deleted=0 AND fields IS NOT NULL AND fields<>'' "
        f"AND scholar_id IN ({ph})", ch)
    for sid, fs in cur.fetchall():
        for x in fs.split(";"):
            x = x.strip()
            if x:
                wf.writerow([sid, x])
                field_set.add(x)
                n_rel += 1

for x in sorted(field_set):
    wff.writerow([x])
w_fr.close()
w_f.close()
print(f"rel rows: {n_rel}, distinct fields: {len(field_set)}")
conn.close()
