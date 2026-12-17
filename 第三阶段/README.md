# 第三阶段（第一阶段交付）：科技单节点间接关系 — 真实业务图谱构建与核验

> **业务方向**：科技单节点间接关系  
> **数据规模方案**：**方案 B（中规模扩容档）**—— **4 类实体（13,052 节点）/ 5 类关系（16,581 条）**，合计 **29,633** 图元素  
> **12 月 19 日里程碑**：真实业务图谱可核验（完整 Schema 与字段映射规则 + Cypher 查询演示 + 全 5 类关系 10/10 MySQL 源数据逐字段核对）  
> **运行实例**：独立容器 `gkxtp2-phase3-neo4j-v2`（Neo4j 5.26 Community，已停用旧版 `第三阶段2` 容器并切换至全新端口）

---

## 一、在线访问入口（全新独立端口）

| 服务 | 访问地址 | 账号 / 说明 |
| :--- | :--- | :--- |
| **Web 前端平台（第二阶段前后端）** | http://211.81.248.211:49765 | 登录后使用，账号由平台管理员分配；启动与部署见 [前端后端开发说明.md](./前端后端开发说明.md) 第六节 |
| **Neo4j 5.26 Browser（Web UI）** | http://211.81.248.211:49474 | 浏览器直连，可直接复制核验报告中的 Cypher 查询演示图谱 |
| **Neo4j Bolt 协议端口** | `bolt://211.81.248.211:49687` | Username：`neo4j` / Password：`Gkxtp@2026` |
| **MySQL 源数据库（只读核验）** | `183.240.141.251:3318 / gkx` | 账号：`gkx_reader_zp`（密码配置于本地 `.env`，不入仓） |

---

## 二、核心交付文档导航

| 交付文件 | 内容说明 |
| :--- | :--- |
| [业务Schema与字段映射规则.md](./业务Schema与字段映射规则.md) | 4 类实体 + 5 类关系完整业务 Schema、唯一约束与索引、11 张 MySQL 源表逐字段映射与清洗溯源规则、以及单节点间接关系推理与三层关联强度评分的详细设计过程 |
| [数据抽取和挖掘流程.md](./数据抽取和挖掘流程.md) | MySQL 11 表 4 线程并发抽数、Neo4j 5.26 批量入库、单节点 6 类间接关系挖掘及 MySQL 10/10 自动核验全流程说明 |
| [Cypher查询与MySQL核验报告.md](./Cypher查询与MySQL核验报告.md) | 实测 Cypher 演示查询（实体/关系/属性、单节点 6 类间接关系、2 跳间接合作、同论文合著）及全 5 类关系 10/10 MySQL 源库逐字段核对记录与回查 SQL |
| [真实业务图谱构建预案.md](./真实业务图谱构建预案.md) | 第一阶段定稿构建方案（11 表选数分析、中规模扩容方案与实测规模） |
| [图谱业务分析与前端展示预案.md](./图谱业务分析与前端展示预案.md) | 面向 12 月 24 日里程碑的第二阶段图谱业务分析与前端展示设计预案 |
| [前端后端开发说明.md](./前端后端开发说明.md) | 【12 月 24 日 第二阶段交付】webapp 的文件清单、页面与交互、算法改动、验证情况、服务器部署步骤、修订记录 |
| [webapp/README.md](./webapp/README.md) | webapp 的启动、配置项、页面说明、接口一览与测试方法 |
| [项目结构与发展进度说明.md](./项目结构与发展进度说明.md) | 项目导读：进展、每个部分的作用、快速上手建议 |

---

## 三、目录结构

```text
第三阶段/
├── README.md                              # 本文件（交付总览、端口与复现指南）
├── 真实业务图谱构建预案.md                  # 第一阶段定稿构建预案
├── 图谱业务分析与前端展示预案.md            # 第二阶段前端演示与业务分析预案（12月24日）
├── 前端后端开发说明.md                      # 【12月24日 第二阶段交付】webapp 说明：页面、算法改动、验证与部署步骤
├── 项目结构与发展进度说明.md                # 项目导读：进展、每个部分的作用、快速上手
├── webapp/                                  # 第二阶段前后端（Flask + 原生 JS/canvas，端口 49765）
│   ├── app.py / config.py / scoring.py / graph_service.py
│   ├── templates/（登录页 + 平台主页面）
│   ├── static/（css / js：关系图与饼图为原生 canvas）
│   ├── tests/test_smoke.py
│   └── README.md
├── 业务Schema与字段映射规则.md              # 【12月19日核心交付】Schema、逐字段映射与间接关系详细设计
├── 数据抽取和挖掘流程.md                   # 【12月19日核心交付】MySQL 抽数、Neo4j 入库与间接关系挖掘全流程
├── Cypher查询与MySQL核验报告.md            # 【12月19日核心交付】Cypher 演示与 MySQL 10/10 核验报告
├── docker-compose.yml                     # Neo4j 5.26 独立编排（端口 49474 / 49687）
├── .env.example                           # 环境变量模板（不含真实密码）
├── scripts/
│   ├── extract_business_graph.py          # MySQL 11 表 4 线程索引并发抽数脚本
│   ├── import_business_graph.py           # Neo4j 5.26 约束/索引创建与 UNWIND 批量导入脚本
│   └── verify_with_mysql.py               # Cypher 演示查询 + 全 5 类关系 MySQL 自动核验脚本
└── import/
    ├── scholars.csv                       # 5,000 条 Scholar 实体
    ├── organizations.csv                  # 1,516 条 Organization 实体（维度表补全 99 所）
    ├── papers.csv                         # 3,117 条 Paper 实体
    ├── research_fields.csv                # 3,419 条 ResearchField 实体
    ├── coauthor_with.csv                  # 1,478 条 COAUTHOR_WITH 关系
    ├── worked_at.csv                      # 5,891 条 WORKED_AT 关系
    ├── studied_at.csv                     # 2,337 条 STUDIED_AT 关系
    ├── published.csv                      # 3,124 条 PUBLISHED 关系
    ├── researches_in.csv                  # 3,751 条 RESEARCHES_IN 关系
    ├── extract_summary.json               # 抽数规模与耗时统计快照
    └── verification_report.json           # 完整 Cypher 实测结果与 MySQL 10/10 核验明细 JSON
```

---

## 四、图谱实测规模总览（方案 B）

| 类别 | 类型名 | 数量 | 主要来源 MySQL 表 |
| :--- | :--- | ---: | :--- |
| **实体** | `Scholar`（科技专家） | **5,000** | `dwd_scholar` + `dwd_scholar_talent_flag`（含 2 位院士） |
| **实体** | `ResearchField`（研究方向） | **3,419** | `dwd_scholar_research_direction` |
| **实体** | `Paper`（学术论文） | **3,117** | `dwd_scholar_papers`（内连接 `dwd_scholar_paper_relation`） |
| **实体** | `Organization`（机构/高校） | **1,516** | 任职/教育/学者表 + 3 张机构维度表（补全 99 所） |
| **实体合计** | **4 类业务实体** | **13,052** | — |
| **关系** | `WORKED_AT`（任职于） | **5,891** | `dwd_scholar_work_experience` (2,447) + `dwd_scholar` 补齐 (3,444) |
| **关系** | `RESEARCHES_IN`（从事方向） | **3,751** | `dwd_scholar_research_direction` |
| **关系** | `PUBLISHED`（发表论文） | **3,124** | `dwd_scholar_paper_relation` |
| **关系** | `STUDIED_AT`（求学于） | **2,337** | `dwd_scholar_education_background` |
| **关系** | `COAUTHOR_WITH`（论文合作） | **1,478** | `dwd_scholar_coauthor` |
| **关系合计** | **5 类业务关系** | **16,581** | **覆盖 11 张真实业务/维度表，MySQL 核验 10/10 通过** |

---

## 五、一键复现与核验命令

```bash
cd /data1/shihaochen/gkstp/第三阶段

# 1. 启动全新独立 Neo4j 5.26 容器（端口 49474 / 49687）
docker compose up -d
docker compose ps

# 2. （可选）从 MySQL gkx 重新抽取方案 B 业务图谱数据（需配置 .env 中 GKX_MYSQL_PASSWORD）
cp .env.example .env
/data1/shihaochen/miniconda3/bin/python3 scripts/extract_business_graph.py

# 3. 批量导入 Neo4j 5.26（约 6.7 秒完成 13,052 节点 + 16,581 关系）
/data1/shihaochen/miniconda3/bin/python3 scripts/import_business_graph.py

# 4. 运行 Cypher 演示查询与全 5 类关系 MySQL 源库自动核验
/data1/shihaochen/miniconda3/bin/python3 scripts/verify_with_mysql.py

# 5. 启动前端平台（端口 49765）。正式部署前先在 .env 中设置 WEB_USERS（登录账号）和 SECRET_KEY，
#    并用 gunicorn 启动 —— 完整步骤见 前端后端开发说明.md 第六节
cd webapp && pip install -r requirements.txt
python3 app.py
```
