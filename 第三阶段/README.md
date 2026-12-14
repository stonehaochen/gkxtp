# 第三阶段：科技单节点间接关系 — 真实业务图谱构建与核验

> **小组成员（第二组）**：石浩辰（组长）、徐陶慧、徐莹莹  
> **所选业务方向**：（2）科技单节点间接关系  
> **里程碑目标（12月19日）**：提交真实业务图谱及字段映射规则（实体、关系、属性建立规则），查询演示实体/关系/属性，并挑选关系与 MySQL 源数据核对。  
> **线上部署服务器**：`keg211`（`211.81.248.211`，与第二阶段演示实例 `7473/7688/8765` 完全隔离）

---

## 一、在线访问入口（校园网直连）

| 服务 | 访问地址 | 账号 / 说明 |
| :--- | :--- | :--- |
| **第三阶段 Web 可视化与核验系统** | http://211.81.248.211:48765 | 无需登录，支持 4 类实体 / 5 类关系图谱交互、单节点间接关系挖掘与关联强度评分、Cypher 只读控制台与 MySQL 核验报告展示 |
| **第三阶段 Neo4j Browser** | http://211.81.248.211:47474 | Connect URL：`bolt://211.81.248.211:47687`<br/>Username：`neo4j` / Password：`Gkxtp@2026` |

---

## 二、目录结构

```text
第三阶段/
├── README.md                             # 本文件（入口汇总与一键运维指南）
├── 第三阶段业务Schema与字段映射规则.md     # 完整 Schema 设计、4实体+5关系逐字段映射规则、清洗标准化规则、成员分工与未解决问题
├── 第三阶段Cypher查询与MySQL核验报告.md    # 实体/关系/属性 Cypher 演示查询、单节点间接关系查询、全 5 类关系 MySQL 源库逐字段实测核对
├── docker-compose.yml                    # Neo4j 5.26 (47474/47687) + Flask/Gunicorn WebApp (48765) 编排
├── .env.example                          # MySQL 与 Neo4j 环境变量模板（不含真实密码）
├── scripts/
│   ├── extract_business_graph.py         # 从 MySQL gkx 库抽取 4 类实体 + 5 类关系闭合业务图谱 -> import/*.csv
│   ├── import_business_graph.py          # 批量导入 Neo4j 5.26（含唯一性约束与索引）
│   └── verify_with_mysql.py              # 执行 Cypher 演示查询 + 全 5 类关系自动回查 MySQL 逐字段核验
├── import/                               # 清洗后的真实业务 CSV（9 个数据文件 + 抽数/核验 JSON 报告）
└── webapp/                               # 第三阶段 Web 可视化与核验系统（Flask + Gunicorn + ECharts）
```

---

## 三、在 `keg211` 上复现 / 更新步骤

```bash
cd /data1/shihaochen/gkstp/第三阶段

# 1. 构建 Web 应用镜像并启动 Neo4j + WebApp
DOCKER_BUILDKIT=0 docker build --network=host -t gkxtp2-phase3-webapp ./webapp
docker compose up -d --no-build
docker compose ps

# 2. （可选）从 MySQL gkx 重新抽取数据（需先 cp .env.example .env 并填入 GKX_MYSQL_PASSWORD）
uv run --with pymysql python3 scripts/extract_business_graph.py

# 3. 批量导入 Neo4j 5.26（端口 47687）
NEO4J_URI=bolt://localhost:47687 uv run --with neo4j python3 scripts/import_business_graph.py

# 4. 执行 Cypher 演示查询与全 5 类关系 MySQL 源库自动核验
NEO4J_URI=bolt://localhost:47687 uv run --with neo4j --with pymysql python3 scripts/verify_with_mysql.py
```
