# 第三阶段：Cypher 查询演示与 MySQL 源数据核验报告

> **里程碑对应**：12月19日里程碑（业务图谱可核验）—— 查询演示实体、关系及属性，并挑选关系与 MySQL 源数据逐字段核对。  
> **核验时间**：2026-12-14 02:20:37  
> **Neo4j 实例**：`bolt://211.81.248.211:47687`（容器 `gkxtp2-phase3-neo4j`，Neo4j 5.26 Community）  
> **MySQL 源库**：`183.240.141.251:3318/gkx`  
> **Web 展示与核验页**：http://211.81.248.211:48765  
> **自动化核验脚本**：[verify_with_mysql.py](file:///Users/stonehaochen/project/智谱深圳/第三阶段/scripts/verify_with_mysql.py) | 原始核验 JSON：[verification_report.json](file:///Users/stonehaochen/project/智谱深圳/第三阶段/import/verification_report.json)

---

## 一、图谱总体规模查询演示

### 1. 查询 4 类实体数量分布
```cypher
MATCH (n)
RETURN labels(n)[0] AS 实体类型, count(n) AS 节点数
ORDER BY 节点数 DESC;
```

**实测输出**：

| 实体类型 (Label) | 中文含义 | 节点数 |
| :--- | :--- | ---: |
| `Scholar` | 科技专家（含 2 位院士） | 1,612 |
| `ResearchField` | 研究方向 | 1,360 |
| `Paper` | 学术论文 | 896 |
| `Organization` | 机构 / 高校（维度表补全 49 所） | 604 |
| **合计** | **4 类业务实体** | **4,472** |

### 2. 查询 5 类关系数量与 MySQL 源表分布
```cypher
MATCH ()-[r]->()
RETURN type(r) AS 关系类型, count(r) AS 关系数, collect(DISTINCT r.source_table) AS MySQL源表
ORDER BY 关系数 DESC;
```

**实测输出**：

| 关系类型 (Type) | 业务含义 | 关系数 | MySQL 源表 (`source_table`) |
| :--- | :--- | ---: | :--- |
| `WORKED_AT` | 任职于机构/高校 | 1,936 | `dwd_scholar_work_experience` (1,004), `dwd_scholar` (932) |
| `RESEARCHES_IN` | 从事研究方向 | 1,433 | `dwd_scholar_research_direction` |
| `PUBLISHED` | 发表学术论文 | 900 | `dwd_scholar_paper_relation` (内连接 `dwd_scholar_papers`) |
| `STUDIED_AT` | 求学于高校/机构 | 662 | `dwd_scholar_education_background` |
| `COAUTHOR_WITH` | 学者论文合作 | 355 | `dwd_scholar_coauthor` |
| **合计** | **5 类业务关系** | **5,286** | **覆盖 11 张真实业务/维度表** |

---

## 二、实体、关系及属性查询演示（可直接复制至 Neo4j Browser）

### 1. 实体与属性查询（以 4 类实体为例）

```cypher
// 1) Scholar 实体属性查询（按 H 指数降序）
MATCH (s:Scholar)
RETURN s.scholar_id AS 学者ID, s.display_name AS 姓名, s.current_org_zh AS 当前机构,
       s.h_index AS H指数, s.paper_nums AS 论文数, s.citation_nums AS 被引数,
       s.is_academician AS 是否院士, s.source_t_id AS MySQL_t_id
ORDER BY s.h_index DESC
LIMIT 10;

// 2) Organization 实体属性查询（含维度表补全属性）
MATCH (s:Scholar)-[:WORKED_AT|STUDIED_AT]->(o:Organization)
RETURN o.name_zh AS 机构名称, o.name_en AS 英文名, o.org_type AS 类型,
       o.country_or_province AS 地区, o.enriched_from AS 补全来源,
       count(DISTINCT s) AS 关联学者数
ORDER BY 关联学者数 DESC
LIMIT 10;

// 3) Paper 实体与 PUBLISHED 关系属性查询（高被引论文）
MATCH (s:Scholar)-[r:PUBLISHED]->(p:Paper)
WHERE p.doi <> ''
RETURN s.display_name AS 学者, p.paper_id AS 论文ID, p.title AS 论文标题,
       p.publication_en_name AS 期刊, p.doi AS DOI,
       r.year AS 年份, r.citations AS 被引次数, r.source_t_id AS MySQL_t_id
ORDER BY r.citations DESC
LIMIT 10;

// 4) ResearchField 实体与 RESEARCHES_IN 关系查询
MATCH (s:Scholar)-[r:RESEARCHES_IN]->(f:ResearchField)
RETURN f.field_name AS 研究方向, count(DISTINCT s) AS 专家数
ORDER BY 专家数 DESC
LIMIT 10;
```

### 2. 核心业务演示：科技单节点间接关系查询

#### 演示 A：以代表性多维节点 **张远航**（`scholar_id='0s46o832'`，北京大学，H 指数 91）为中心的全景间接关系

该节点同时具备 `COAUTHOR_WITH`(2)、`WORKED_AT`(1)、`STUDIED_AT`(1)、`PUBLISHED`(2)、`RESEARCHES_IN`(10) 全部 5 类关系：

```cypher
// 可视化张远航 1 跳全部 5 类关系全景子图
MATCH p = (s:Scholar {scholar_id: '0s46o832'})-[r]-(n)
RETURN p
LIMIT 40;
```

通过 Web API `/api/scholar/0s46o832/indirect` 聚合 6 类 2 跳间接路径并计算关联强度，共发现 **49 位间接关联专家**，排名前列为同时具备多重间接路径的专家：
- **程强**（关联强度 `83.2`）：`[同机构同事]` + `[同校校友]` + `[职教交叉关联]`（均经由【北京大学】叠加）
- **陈英玉**（关联强度 `83.2`）：`[同机构同事]` + `[同校校友]` + `[职教交叉关联]`
- **邹鸿**（关联强度 `83.2`）：`[同机构同事]` + `[同校校友]` + `[职教交叉关联]`
- **刘天博**（山东大学前沿交叉科学青岛研究院，H 指数 `125`）：`[同校校友]`（`张远航 -[:STUDIED_AT]-> 北京大学 <-[:STUDIED_AT]- 刘天博`）
- **张金超**（河北大学，H 指数 `50`）：`[同机构同事]`（`张远航 -[:WORKED_AT]-> 北京大学 <-[:WORKED_AT]- 张金超`）

#### 演示 B：2 跳间接合作者（`COAUTHOR_WITH` 2 跳，排除直接合作）
```cypher
MATCH p = (s1:Scholar)-[r1:COAUTHOR_WITH]-(mid:Scholar)-[r2:COAUTHOR_WITH]-(s2:Scholar)
WHERE s1 <> s2 AND NOT (s1)-[:COAUTHOR_WITH]-(s2)
RETURN s1.display_name AS 核心专家, s1.current_org_zh AS 机构1,
       mid.display_name AS 桥接合作者,
       r1.co_paper_count AS 首段合作篇数, r2.co_paper_count AS 次段合作篇数,
       s2.display_name AS 间接合作专家, s2.current_org_zh AS 机构2
ORDER BY r1.co_paper_count + r2.co_paper_count DESC
LIMIT 10;
```

**实测结果摘录**：

| 核心专家 | 机构 1 | 桥接合作者 | 合作篇数（段1 / 段2） | 间接合作专家 | 机构 2 |
| :--- | :--- | :--- | :---: | :--- | :--- |
| 刘坤 (`jr9S5W9uJ`) | 上海交通大学 | Ic Brock | 99 / 44 | 苏军 (`NVqmrIA4G`) | 中山大学 |
| 乔晓光 (`90y35844`) | 哈尔滨工业大学 | 郑明毅 | 79 / 5 | 蒋百灵 (`eA5617826`) | 西安理工大学 |
| Zhang Wencheng (`368126v3`) | 中国人民武装警察部队后勤学院 | 冯亚凯 | 60 / 2 | 李颖 (`v922145z`) | 天津工业大学 |

#### 演示 C：2 跳共同发表论文关系（`Scholar -> Paper <- Scholar`）
```cypher
MATCH (s1:Scholar)-[r1:PUBLISHED]->(p:Paper)<-[r2:PUBLISHED]-(s2:Scholar)
WHERE s1.scholar_id < s2.scholar_id
RETURN s1.display_name AS 学者1, s2.display_name AS 学者2,
       p.paper_id AS 论文ID, p.title AS 论文标题, r1.year AS 年份, r1.citations AS 被引数
ORDER BY r1.citations DESC
LIMIT 10;
```

**实测结果摘录**：
- `Jón Atli Benediktsson` ↔ `Mingmin Chi`：共同发表《遥感中的多源和多时相数据融合：技术现状综合综述》（`paper_id=26615115`，2019 年，被引 482 次）
- `周强` ↔ `Qian Hongwu`：共同发表《尼曼-皮克病C1型（NPC1）介导的胆固醇转运与埃博拉病毒感染的结构解析》（`paper_id=9638338`，2016 年，被引 209 次）

---

## 三、与 MySQL 源数据核对（12月19日里程碑核心核验）

按照里程碑要求，我们不仅挑选了**重点示范案例**做逐字段明细对照，更通过自动化核验脚本 `verify_with_mysql.py` 对**全部 5 类业务关系各抽 2 例（共 10 例）**执行了 MySQL 实库回查，结果 **10/10 全部一致（PASS）**。

### 1. 重点示范案例逐字段核对（2 例精选）

#### 重点案例 ①：`WORKED_AT` 任职关系（陈军 — 南开大学）

- **Neo4j Cypher 查询语句**：
  ```cypher
  MATCH (s:Scholar {scholar_id: '348e5669'})-[r:WORKED_AT {source_t_id: '14127730'}]->(o:Organization)
  RETURN s.scholar_id, s.name_zh, s.name_en, o.name_zh,
         r.source_t_id, r.record_id, r.position_zh, r.start_time, r.end_time, r.is_current;
  ```
- **MySQL 源库回查 SQL**：
  ```sql
  SELECT w.t_id, w.id, w.scholar_id, s.name_en, s.name_zh,
         w.org_name_zh, w.position_zh, w.start_time, w.end_time, w.is_current
  FROM dwd_scholar_work_experience w
  JOIN dwd_scholar s ON w.scholar_id = s.scholar_id
  WHERE w.t_id = 14127730;
  ```
- **逐字段核对结果**：

| 核对字段 | Neo4j 查询值 | MySQL 源库查询值 | 核对结论 |
| :--- | :--- | :--- | :---: |
| 源表物理主键 (`source_t_id` / `t_id`) | `14127730` | `14127730` | ✅ 一致 |
| 源表业务主键 (`record_id` / `id`) | `1383` | `1383` | ✅ 一致 |
| 学者 ID (`scholar_id`) | `348e5669` | `348e5669` | ✅ 一致 |
| 专家中英文名 (`name_zh` / `name_en`) | `陈军` / `Jun Chen` | `陈军` / `Jun Chen` | ✅ 一致 |
| 任职机构 (`org_zh` / `org_name_zh`) | `南开大学` | `南开大学` | ✅ 一致 |
| 职位 (`position_zh`) | `院长` | `院长` | ✅ 一致 |
| 起止时间 (`start_time` ~ `end_time`) | `2016.01` ~ `2019.07` | `2016.01` ~ `2019.07` | ✅ 一致 |
| 是否现任 (`is_current`) | `0` | `0` | ✅ 一致 |

---

#### 重点案例 ②：`PUBLISHED` 论文发表关系（封东来 — Nature 高引论文）

- **Neo4j Cypher 查询语句**：
  ```cypher
  MATCH (s:Scholar {scholar_id: 'sw77z280'})-[r:PUBLISHED {source_t_id: '23495940'}]->(p:Paper)
  RETURN s.scholar_id, s.display_name, p.paper_id, p.title, p.doi,
         r.source_t_id, r.record_id, r.year, r.citations;
  ```
- **MySQL 源库回查 SQL**：
  ```sql
  SELECT pr.t_id, pr.id, pr.scholar_id, pr.paper_id, pr.year, pr.citations,
         p.zh_name, p.en_name, p.doi
  FROM dwd_scholar_paper_relation pr
  JOIN dwd_scholar_papers p ON pr.paper_id = p.id
  WHERE pr.t_id = 23495940 AND p.is_deleted = 0;
  ```
- **逐字段核对结果**：

| 核对字段 | Neo4j 查询值 | MySQL 源库查询值 | 核对结论 |
| :--- | :--- | :--- | :---: |
| 源表主键 (`source_t_id` / `record_id`) | `23495940` / `59400705` | `23495940` / `59400705` | ✅ 一致 |
| 学者 (`scholar_id` / 姓名) | `sw77z280` / `封东来` | `sw77z280` | ✅ 一致 |
| 论文 ID (`paper_id`) | `10121026` | `10121026` | ✅ 一致 |
| 论文标题 (`title` / `zh_name`) | `高温超导体中普遍存在强电子声子耦合的证据` | `高温超导体中普遍存在强电子声子耦合的证据` | ✅ 一致 |
| DOI (`doi`) | `10.1038/35087518` | `10.1038/35087518` | ✅ 一致 |
| 发表年份 / 被引次数 (`year` / `citations`) | `2001` / `1113` | `2001` / `1113` | ✅ 一致 |

---

### 2. 全部 5 类关系自动化核验总表（10/10 PASS）

| # | 关系类型 | MySQL 源表 | 源表 `t_id` | 图谱核心三元组与关键属性 | 核验结果 |
| :---: | :--- | :--- | :--- | :--- | :---: |
| 1 | `COAUTHOR_WITH` | `dwd_scholar_coauthor` | `138668560` | `(孙军 31q2b465) -[:COAUTHOR_WITH {co_paper_count: 185}]-> (刘刚 2b59r165)` | ✅ PASS |
| 2 | `COAUTHOR_WITH` | `dwd_scholar_coauthor` | `157292220` | `(刘雨溪 73w6l136) -[:COAUTHOR_WITH {co_paper_count: 182}]-> (邓积光 65616a49)` | ✅ PASS |
| 3 | `WORKED_AT` | `dwd_scholar_work_experience` | `14127730` | `(陈军 348e5669) -[:WORKED_AT {position: 院长, 2016.01~2019.07}]-> (南开大学)` | ✅ PASS |
| 4 | `WORKED_AT` | `dwd_scholar_work_experience` | `16082890` | `(黄维 t22h749w) -[:WORKED_AT {position: 首席科学家, 2020.04~至今}]-> (教育部柔性电子前沿科学中心)` | ✅ PASS |
| 5 | `STUDIED_AT` | `dwd_scholar_education_background` | `4351320` | `(李伟 8Oi8X1G5) -[:STUDIED_AT {degree: 凝聚态物理学士, 2003~2007}]-> (中国科学技术大学)` | ✅ PASS |
| 6 | `STUDIED_AT` | `dwd_scholar_education_background` | `5797020` | `(Jiujun Zhang t4992855) -[:STUDIED_AT {degree: 学士, major: 物理化学, 1978~1982}]-> (北京大学)` | ✅ PASS |
| 7 | `PUBLISHED` | `dwd_scholar_paper_relation` | `14337750` | `(Peiying Li s4484924) -[:PUBLISHED {year: 2012, citations: 1563}]-> (Paper 25831203)` | ✅ PASS |
| 8 | `PUBLISHED` | `dwd_scholar_paper_relation` | `23495940` | `(封东来 sw77z280) -[:PUBLISHED {year: 2001, citations: 1113, doi: 10.1038/35087518}]-> (Paper 10121026)` | ✅ PASS |
| 9 | `RESEARCHES_IN` | `dwd_scholar_research_direction` | `9797080` | `(陈军 348e5669) -[:RESEARCHES_IN {field_index: 4}]-> (Field Emission Technology)` | ✅ PASS |
| 10 | `RESEARCHES_IN` | `dwd_scholar_research_direction` | `9797080` | `(陈军 348e5669) -[:RESEARCHES_IN {field_index: 6}]-> (Stroke Neuroscience)` | ✅ PASS |

> 以上 10 条核验记录与对应的 MySQL 回查 SQL 已同步接入第三阶段 Web 前端系统（http://211.81.248.211:48765 页面底部「MySQL 源库逐字段核验报告」板块），支持现场汇报一键对照演示。

---

## 四、`keg211` 线上部署与端到端健康自检记录

### 1. 容器运行状态（`docker compose ps`）
```text
NAME                   IMAGE                  COMMAND                   SERVICE   STATUS                    PORTS
gkxtp2-phase3-neo4j    neo4j:5.26-community   "tini -g -- /startup…"   neo4j     Up (healthy)              0.0.0.0:47474->7474/tcp, 0.0.0.0:47687->7687/tcp
gkxtp2-phase3-webapp   gkxtp2-phase3-webapp   "gunicorn -w 4 -b 0.…"   webapp    Up                        0.0.0.0:48765->8765/tcp
```

### 2. Web API 与只读安全实测结果
- `GET /api/health` → `{"ok": true, "neo4j_uri": "bolt://host.docker.internal:47687"}`
- `GET /api/stats` → 返回 4 类实体（4,472）与 5 类关系（5,286）实时计数
- `GET /api/scholar/0s46o832/network?depth=2` → 返回 38 节点 / 38 边多关系交互子图
- `GET /api/scholar/0s46o832/indirect` → 返回 49 位间接关联专家、关系类型标注及综合关联强度分
- `GET /api/verification` → 返回 `10/10 PASS` 源库核验明细
- `POST /api/cypher`（写操作拦截测试 `CREATE (n:Test) RETURN n`）→ 返回 `HTTP 403` 成功拒绝写操作
