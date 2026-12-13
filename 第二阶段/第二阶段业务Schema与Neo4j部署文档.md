# 第二阶段：科技单节点间接关系 — 业务 Schema 设计与 Neo4j 小图谱部署指南

> **所选业务方向**：（2）科技单节点间接关系  
> **对应阶段**：2.2 第二阶段（小图谱练习，12月8日—12月12日）  
> **12月13日里程碑（小图谱可查询）**：提交业务图谱 Schema，使用 Cypher 查询查出两类实体之间的关系，并与 MySQL 样例数据核对。  
> **小组成员（第二组）**：徐陶慧、徐莹莹、石浩辰

---

## 一、业务需求分析（为什么选方向 2）

### 1. 业务目标
**科技单节点间接关系服务**以单个科技专家/人才（`Scholar`）为核心节点，挖掘知识图谱中与该节点存在间接关联的其他专家与机构节点，梳理间接关系的传递路径，计算关联强度，并对不同类型的间接关系进行标注，帮助用户全面洞察单个科技专家的间接社交网络与资源关联。

### 2. 基于 MySQL 数据完整度的选型依据
对 `gkx` 库（MySQL 8.0）的实测探查表明：
- 人才域核心表（`dwd_scholar`、`dwd_scholar_coauthor`、`dwd_scholar_paper_relation`、`dwd_scholar_work_experience`、`dwd_scholar_education_background`）共用统一主键 `scholar_id`。
  * `dwd_scholar` —— 专家基本信息主表
  * `dwd_scholar_coauthor` —— 合著关系（coauthor 就是"合著者"）
  * `dwd_scholar_paper_relation` —— 专家-论文关联
  * `dwd_scholar_work_experience` —— 工作经历
  * `dwd_scholar_education_background` —— 教育经历
- 由于测试库各表为独立抽样（跨表关联命中率约 10%），**必须采用“先内连接筛选高完整度闭合子集，再入图”的策略**，确保每个入图节点和关系在 MySQL 源库中都能 100% 溯源核对。
- 方向 2（科技单节点间接关系）能够天然整合学者合作、机构任职、高校求学等多维路径，最能体现图数据库（Neo4j）多跳路径遍历的优势。

---

## 二、业务图谱 Schema 设计

### 1. 小组完整业务 Schema（面向第三阶段全量业务）

为了支撑单节点多跳间接关系挖掘，小组整体业务图谱规划 **4 类实体** 与 **5 类关系**：

```mermaid
graph LR
    S1["Scholar (科技专家)"] -- "COAUTHOR_WITH<br/>(co_paper_count)" --> S2["Scholar (科技专家)"]
    S1 -- "WORKED_AT<br/>(start_time, end_time, is_current, dept, position)" --> O["Organization (机构/高校)"]
    S1 -- "STUDIED_AT<br/>(start_time, end_time, degree, major, dept)" --> O
    S1 -- "PUBLISHED<br/>(year, citations, publish_time)" --> P["Paper (学术论文)"]
    S1 -- "RESEARCHES_IN" --> F["ResearchField (研究方向)"]
```

#### 实体（Node）设计

| 实体标签 (Label) | 中文名 | 源表 | 唯一标识 (Key) | 核心属性 |
| :--- | :--- | :--- | :--- | :--- |
| `Scholar` | 科技专家 | `dwd_scholar` | `scholar_id` | `name_en`, `name_zh`, `region`, `current_org_zh`, `current_org_en`, `department_zh`, `orc_id`, `bio_zh`, `paper_nums`, `citation_nums`, `h_index` |
| `Organization` | 机构/高校 | `dwd_scholar_work_experience` / `dwd_scholar_education_background` | `org_key`（标准化机构名） | `name_zh`, `name_en`, `org_type` |
| `Paper` | 学术论文 | `dwd_scholar_papers` | `paper_id` | `zh_name`, `en_name`, `doi`, `publication_en_name`, `cover_date_start` |
| `ResearchField` | 研究方向 | `dwd_scholar_research_direction` | `field_name` | `field_name` |

#### 关系（Relationship）设计

| 关系类型 (Type) | 起点 -> 终点 | 源表 | 核心属性 | 业务含义 |
| :--- | :--- | :--- | :--- | :--- |
| `COAUTHOR_WITH` | `Scholar -> Scholar` | `dwd_scholar_coauthor` | `co_paper_count` | 直接论文合作关系（1 跳直接边，2~3 跳推理间接合作） |
| `WORKED_AT` | `Scholar -> Organization` | `dwd_scholar_work_experience` | `record_id`, `seq_no`, `start_time`, `end_time`, `is_current`, `department_zh`, `department_en`, `position_zh`, `position_en` | 工作/任职经历（推理同事关系及跨机构间接跳板） |
| `STUDIED_AT` | `Scholar -> Organization` | `dwd_scholar_education_background` | `record_id`, `seq_no`, `start_time`, `end_time`, `degree_zh`, `major_zh`, `department_zh` | 教育经历（推理校友关系及校友网络跳板） |
| `PUBLISHED` | `Scholar -> Paper` | `dwd_scholar_paper_relation` | `year`, `citations`, `publish_time` | 学者发表论文（成果支撑与共同论文验证） |
| `RESEARCHES_IN` | `Scholar -> ResearchField` | `dwd_scholar_research_direction` | — | 学者研究方向（同领域关联标注） |

---

### 2. 本次小图谱练习 Demo Schema（两类实体 + 一个关系）

按照第二阶段要求（“每位同学选择两种实体和一个关系，用 Neo4j 建立一个简单的图谱，尽可能让图谱数据更加完整”），本 Demo 选取：

- **实体 1**：`Scholar`（科技专家）—— 来源于 `dwd_scholar`
- **实体 2**：`Organization`（机构/高校）—— 来源于 `dwd_scholar_work_experience`（按 `org_name_zh` 标准化去重）
- **关系 1**：`WORKED_AT`（任职于）—— 来源于 `dwd_scholar_work_experience`

#### 为什么选这组“两实体 + 一关系”做 Demo？
1. **严格满足两类实体 + 一个关系**：直接构成 `(:Scholar)-[:WORKED_AT]->(:Organization)` 二部图。
2. **天然支持单节点间接关系**：
   - **1 跳**：专家 → 任职机构；
   - **2 跳（间接关系：同机构同事）**：`Scholar A -> Organization <- Scholar B`；
   - **4 跳（间接关系：跨机构履历桥接）**：`Scholar A -> Org1 <- Scholar B -> Org2 <- Scholar C`。
3. **数据完整度接近 100%**：通过内连接筛选出在 `dwd_scholar` 与 `dwd_scholar_work_experience` 双表均存在、且具备中英文机构名、职位、起止时间、简介、H 指数的学者及跨多机构学者子集；每条边保留 MySQL 主键 `record_id`，随时可与源表核对。

---

## 三、环境准备与 Neo4j 部署步骤（Docker Compose）

### 0. 前置依赖
- **Docker** 与 **Docker Compose**（`docker compose version` 可正常输出）
- **uv**（推荐，自动管理临时 Python 依赖）或 **Python 3.9+**（手动安装 `pip install neo4j pymysql`）

### 1. 目录结构

```text
第二阶段/
├── 第二阶段业务Schema与Neo4j部署文档.md   # 本文档
└── neo4j-demo/
    ├── docker-compose.yml                # Neo4j 5.26 容器编排配置
    ├── .env.example                      # 环境变量模板（MySQL / Neo4j 配置）
    ├── extract_data.py                   # 从 MySQL 抽取高完整度子集并导出 CSV
    ├── import_graph.py                   # 导入 Neo4j + Cypher 查询 + MySQL 源数据核对
    ├── import/                           # 已抽取好的高完整度 CSV（可直接离线导入）
    │   ├── scholars.csv                  # 265 个科技专家节点
    │   ├── organizations.csv             # 71 个机构/高校节点
    │   └── worked_at.csv                 # 335 条任职关系（含 69 位跨机构桥接专家）
    ├── data/                             # Neo4j 运行时持久化数据（已加入 .gitignore）
    └── logs/                             # Neo4j 运行日志（已加入 .gitignore）
```

### 2. 启动 Neo4j 服务

克隆仓库后，在 `tmux` 会话或终端中进入 `第二阶段/neo4j-demo` 目录执行：

```bash
cd 第二阶段/neo4j-demo

# 启动 Neo4j 容器（后台运行）
docker compose up -d

# 查看容器状态（待 STATUS 变为 healthy 或运行稳定）
docker compose ps

# 查看启动日志（看到 "Remote interface available at http://localhost:7474/" 即就绪）
docker compose logs -f neo4j
```

- **Neo4j Browser（可视化界面）**：`http://211.81.248.211:7473`（容器内 7474，宿主机映射为 7473）
- **Bolt 连接地址**：`bolt://211.81.248.211:7688`（容器内 7687，宿主机映射为 7688）
- **默认账号 / 密码**：`neo4j` / `Gkxtp@2026`

### 3. 导入图谱数据（两种方式）

#### 方式 A：快速启动（推荐，使用仓库自带 CSV 直接入库，无需连 MySQL）

仓库 `import/` 目录已附带预先抽取清洗好的高完整度子集，直接执行导入即可：

```bash
# 使用 uv（推荐，免配置虚拟环境）
uv run --with neo4j --with pymysql python3 import_graph.py

# 若无 uv，可使用 python3（需先 pip install neo4j pymysql）
# python3 import_graph.py
```

#### 方式 B：完整流程（连接 MySQL 重新抽数 + 入库 + 自动回查核对）

为避免将课程数据库密码泄露到公开仓库，MySQL 密码通过 `.env` 或环境变量传入：

```bash
# 1. 复制环境变量模板并填入真实 GKX_MYSQL_PASSWORD（.env 已被 .gitignore 忽略）
cp .env.example .env
# 编辑 .env 填入课程提供的 MySQL 密码

# 2. 从 MySQL 抽取高完整度闭合子集到 import/*.csv
uv run --with pymysql python3 extract_data.py

# 3. 导入 Neo4j 并自动回查 MySQL 源表逐字段核对
uv run --with neo4j --with pymysql python3 import_graph.py
```

> **抽数策略说明**：
> 1. 在 MySQL `gkx` 库中内连接 `dwd_scholar` 与 `dwd_scholar_work_experience`（`is_deleted = 0`），筛选清北浙上交复旦中科大哈工大中大等 8 所头部高校中双表字段完整的学者；
> 2. 拉出这些学者的全部历史工作经历，并对 `dwd_scholar` 中记录的当前所属机构进行补齐（标记 `source_table='dwd_scholar'`），从而形成 **265 专家 / 71 机构 / 335 条任职关系 / 69 位跨机构桥接专家** 的高连通小图谱；
> 3. 每条关系均保留 `record_id` 与 `source_table`，确保 100% 可回查 MySQL 源数据。

### 4. 常用运维与排错命令

```bash
# 停止容器（保留 data/ 中的图谱数据）
docker compose down

# 彻底重置图谱数据并重启
docker compose down && rm -rf data logs && docker compose up -d
```

- **端口冲突**：当前 `docker-compose.yml` 已将宿主机端口映射为 `7473/7688`（避开服务器上其他 Neo4j 实例占用的 7474/7687）；如仍冲突，可继续修改左侧宿主机端口，并同步设置环境变量 `NEO4J_URI=bolt://localhost:<bolt端口>`。
- **首次启动较慢**：首次执行 `docker compose up -d` 会拉取约 340MB 的 `neo4j:5.26-community` 镜像并初始化数据库；`import_graph.py` 内置了 90 秒自动等待就绪逻辑，无需手动重试。

---

## 四、现场演示常用 Cypher 查询（12月13日里程碑）

打开 `http://localhost:7473` 登录后，可直接复制以下 Cypher 执行：

### 1. 查看图谱规模（节点与关系数量）
```cypher
MATCH (s:Scholar) WITH count(s) AS scholar_cnt
MATCH (o:Organization) WITH scholar_cnt, count(o) AS org_cnt
MATCH ()-[r:WORKED_AT]->()
RETURN scholar_cnt AS 专家数, org_cnt AS 机构数, count(r) AS 任职关系数;
```

### 2. 查询两类实体之间的关系（Scholar -[:WORKED_AT]-> Organization）
```cypher
MATCH (s:Scholar)-[r:WORKED_AT]->(o:Organization)
RETURN s.scholar_id AS 学者ID,
       coalesce(nullIf(s.name_zh, ''), s.name_en) AS 专家姓名,
       r.position_zh AS 职位,
       r.start_time AS 开始时间,
       CASE WHEN r.is_current = 1 THEN '至今' ELSE r.end_time END AS 结束时间,
       o.name_zh AS 机构名称,
       r.record_id AS MySQL源记录ID
LIMIT 20;
```

### 3. 可视化查看某高校的专家任职子图（用于截图/演示）
```cypher
MATCH p = (s:Scholar)-[r:WORKED_AT]->(o:Organization {name_zh: '清华大学'})
RETURN p
LIMIT 30;
```

**实测可视化效果截图**：

![清华大学专家任职图谱效果](./images/neo4j-demo-tsinghua.jpg)

### 4. 业务核心：单节点间接关系查询（2 跳同机构同事）
```cypher
MATCH (s1:Scholar)-[r1:WORKED_AT]->(o:Organization)<-[r2:WORKED_AT]-(s2:Scholar)
WHERE s1 <> s2 AND o.name_zh = '清华大学'
RETURN s1.name_en AS 核心专家,
       o.name_zh AS 桥接机构,
       s2.name_en AS 间接关联专家,
       r1.start_time + '~' + CASE WHEN r1.is_current=1 THEN '至今' ELSE r1.end_time END AS 核心专家时段,
       r2.start_time + '~' + CASE WHEN r2.is_current=1 THEN '至今' ELSE r2.end_time END AS 关联专家时段
LIMIT 20;
```

### 5. 业务核心：单节点多跳间接关系（通过跨机构专家桥接的 4 跳间接人脉）
```cypher
MATCH p = (s1:Scholar)-[:WORKED_AT]->(o1:Organization)<-[:WORKED_AT]-(bridge:Scholar)-[:WORKED_AT]->(o2:Organization)<-[:WORKED_AT]-(s2:Scholar)
WHERE s1 <> bridge AND bridge <> s2 AND s1 <> s2 AND o1 <> o2
RETURN s1.name_en AS 核心专家,
       o1.name_zh AS 机构1,
       bridge.name_en AS 桥接专家,
       o2.name_zh AS 机构2,
       s2.name_en AS 间接目标专家
LIMIT 15;
```

---

## 五、与 MySQL 源数据核对方法

在 Cypher 查询结果中任选一条关系的 `MySQL源记录ID`（`r.record_id`）和 `学者ID`（`s.scholar_id`），在 MySQL 中执行：

```sql
SELECT s.scholar_id, s.name_en, s.name_zh, s.h_index,
       w.id AS record_id, w.org_name_zh, w.department_name_zh,
       w.position_zh, w.start_time, w.end_time, w.is_current
FROM dwd_scholar_work_experience w
JOIN dwd_scholar s ON w.scholar_id = s.scholar_id
WHERE w.id = <替换为Neo4j查出的record_id>;
```

核对专家姓名、机构名称、职位、起止时间是否完全一致即可通过验收。

---

## 六、蓝白主题前端可视化页面（webapp/）

除 Neo4j Browser 外，项目自带一个 **蓝白配色** 的自研前端页面，以"单节点间接关系洞察"为核心交互，比 Neo4j Browser 更贴合业务演示场景。

### 1. 页面功能

| 区域 | 内容 |
| :--- | :--- |
| 顶部统计卡 | 专家数 / 机构数 / 任职关系数 / 跨机构桥接专家数（实时查询 Neo4j） |
| 关系网络图 | ECharts 力导图：中心专家（深蓝大节点）→ 任职机构（白底蓝圈）→ 同机构间接同事（蓝实心，大小按 H 指数）；支持 1 跳 / 2 跳切换、缩放、拖拽、悬停查看职位与时间段 |
| 专家检索 | 支持中 / 英文姓名模糊搜索，默认按 H 指数降序展示榜单 |
| 专家详情卡 | H 指数 / 论文数 / 引用数、简介、任职经历时间线（含在职标记） |
| 间接关系列表 | 2 跳同机构同事（可点击切换中心节点） |
| 跨机构桥接路径 | 4 跳间接人脉路径链：核心专家 → 机构1 → 桥接专家 → 机构2 → 间接目标专家 |
| Cypher 查询控制台 | 页面内直接编写运行 Cypher 查询两类实体关系：预设示例查询、Ctrl+Enter 运行、结果表格展示；返回节点/路径时自动渲染为子图；只读模式（写入被拒绝） |
| 机构专家数 Top 10 | 榜单 + 比例条，点击查看机构全部成员 |

页面整体效果：

![webapp 页面总览](./images/webapp-overview.png)

### 2. 启动方式

```bash
# 前置：Neo4j 容器已启动（docker compose up -d）且已完成图谱导入
cd 第二阶段/neo4j-demo

# 首次运行安装依赖（服务器 Python 受 PEP 668 管理时需加 --break-system-packages）
pip3 install --user -r webapp/requirements.txt

# 启动（默认端口 8765，可通过 WEBAPP_PORT 环境变量修改）
python3 webapp/app.py

# 浏览器打开
# http://localhost:8765
```

### 3. REST API 一览

| 接口 | 说明 |
| :--- | :--- |
| `GET /api/stats` | 图谱规模统计 + 机构成员数 Top 10 |
| `GET /api/scholars?q=&limit=` | 按中 / 英文姓名模糊检索专家 |
| `GET /api/scholar/{scholar_id}` | 专家画像（指标 + 简介 + 任职经历） |
| `GET /api/scholar/{scholar_id}/network?depth=1\|2` | 单节点关系网络（depth=2 含同机构间接同事） |
| `GET /api/scholar/{scholar_id}/indirect4` | 4 跳跨机构桥接间接人脉路径 |
| `GET /api/org/{org_key}/scholars` | 某机构下的专家任职列表 |
| `POST /api/cypher` | 只读 Cypher 查询，返回表格数据 + 图子结构（供控制台使用） |

> 连接配置通过环境变量覆盖：`NEO4J_URI`（默认 `bolt://localhost:7688`）、`NEO4J_USER`、`NEO4J_PASSWORD`、`WEBAPP_PORT`。
