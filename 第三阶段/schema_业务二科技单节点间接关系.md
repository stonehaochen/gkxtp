# 业务二「科技单节点间接关系」图谱 Schema 设计与字段映射

对应业务要求：以单个科技专家为核心节点，挖掘知识图谱中的间接关联节点，
梳理**传递路径**、计算**关联强度**、标注**间接关系类型**。

设计原则：间接关系不在导入时物化，而是导入**直接关系边**，在查询时用
Cypher 路径分析（`shortestPath` / 变长路径）动态推理。因此只需要导入
"直接关系"所需的表，即备注所说"只处理业务真正需要的数据"。

> **Schema 命名（v2 定稿）**：4 类实体 `Scholar` / `Organization` / `Paper` / `ResearchField`，
> 5 类关系 `COAUTHOR_WITH` / `WORKED_AT` / `STUDIED_AT` / `PUBLISHED` / `RESEARCHES_IN`，
> 与组内共享演示图库（Browser http://211.81.248.211:49474，Bolt 47687）schema 完全一致。
> 本项目产出的 v2 数据子集与其同构，可随时经 `import_graph.py` 导入。

## 1. 实体（节点）

### 1.1 Scholar 学者（核心节点） `:Scholar`

来源表：`gkx.dwd_scholar`（主键 scholar_id）。每条记录带 `source_t_id`/`source_id`
溯源列，支持经 `verify_with_mysql.py` 回查主表逐字段核验。

| 图属性 | 类型 | 来源字段 | 说明 |
|---|---|---|---|
| scholar_id | String | dwd_scholar.scholar_id | 业务唯一标识，主键 |
| name / display_name | String | name_zh 优先，回退 name_en、scholar_id | 统一展示名（空串伪 NULL 已归一） |
| name_zh / name_en | String | dwd_scholar.name_zh / name_en | 中英文名 |
| region | String | dwd_scholar.region | 所在地区 |
| current_org_zh / current_org_en | String | dwd_scholar.scholar_org_name_zh / _en | 当前机构 |
| department_zh / department_en | String | dwd_scholar.scholar_department_name_zh / _en | 当前院系 |
| orc_id | String | dwd_scholar.orc_id | ORCID |
| bio_zh | String | dwd_scholar.bio_zh（截断 300 字） | 个人简介 |
| citation_nums / reference_nums | Integer | 同名列 | 被引 / 参考文献总数 |
| paper_nums | Integer | dwd_scholar.paper_nums | 论文数 |
| h_index | Integer | dwd_scholar.h_index | H 指数 |
| is_academician | Boolean | dwd_scholar_talent_flag.academician（MAX 聚合） | 是否院士（种子标记） |

### 1.2 Organization 机构（桥接节点） `:Organization`

来源：`dwd_scholar_work_experience` / `dwd_scholar_education_background` 的机构名称，
以及 `dwd_scholar.scholar_org_name_zh`；经**别名归一**（中英文简称/全称统一词典）
后以 `org_key` 为主键；再依次用 `dwd_org_heis_info`（国内高校）→
`dwd_research_institute_base_info`（国内科研机构）→ `dwd_forg_university_org_info`
（海外高校，按英文名）匹配补属性，`enriched_from` 标记补全来源。

注意：源库中学者表 `scholar_org_id` 大面积为空（已抽查验证），
因此**机构节点以归一后的机构名称 org_key 为主键**，属性能补多少算多少。

| 图属性 | 类型 | 来源字段 | 说明 |
|---|---|---|---|
| org_key | String | 机构名称经别名归一后的 key | 主键 |
| name_zh / name_en | String | 经历表 org_name_zh / org_name_en 或维度表 | |
| org_type | String | 名称推断（高校/科研机构/企业及其他）+ 维度表修正 | |
| country_or_province | String | heis.province / institute.province / forg.country | 可空 |
| city | String | 各维度表.city | 可空 |
| school_nature | String | dwd_org_heis_info.school_nature | 可空 |
| est_year | String | heis.est_year / institute.incorporation_date / forg.founded_year | 可空 |
| source_org_id / enriched_from | String | 维度表 org_id / 来源表名 | 仅存 CSV，用于核验 |

### 1.3 Paper 论文（桥接节点） `:Paper`

来源表：`dwd_scholar_papers`（经关联表 `dwd_scholar_paper_relation` 挂接）。

**纳入决策（v2 修订）**：relation→papers 主表关联率已核验仅 **10.01%**
（1459.7 万行中 1313.5 万条 paper_id 在主表无对应，系源库 ID 体系错位）。
v1 曾据此定性"不可构建"并关闭开关；v2 修订为：**关联率低意味着"拿不全"，
不等于"拿不到"**——改用「超量候选（≤45,000 个 paper_id，约 10 倍超量）回查
`dwd_scholar_papers` 内连接校验，只保留可核验论文」的闭合子集策略，
图内合著论文（≥2 名图内学者共同发表）优先，上限 4,500 篇。
因此每篇 :Paper 节点均 100% 可回源核验，代价仅是覆盖率（约 10% 命中率）。

| 图属性 | 类型 | 来源字段 |
|---|---|---|
| paper_id | String | dwd_scholar_papers.id |
| title / zh_name / en_name | String | zh_name / en_name（title 为统一展示标题） |
| authors | String | dwd_scholar_papers.authors（截断 300 字） |
| doi | String | dwd_scholar_papers.doi |
| publication_en_name | String | dwd_scholar_papers.publication_en_name |
| cover_date_start | String | dwd_scholar_papers.cover_date_start（截取日期部分） |
| paper_url / abstract_zh | String | 同名列（摘要截断 300 字，仅存 CSV） |

### 1.4 ResearchField 研究方向（桥接节点） `:ResearchField`

来源表：`dwd_scholar_research_direction.fields`（分号/中文分号分隔多值，炸开成边，
每位学者最多保留 15 项、单项长度 ≤80 字符）。
用于发现"同领域但不相识"的潜在关联。字段粒度很细，被多名学者共享的
方向正是潜在合作发现的演示素材（v1 基线：1629 个方向中仅 70 个被多名
学者共享，如「AI for Life Science」共享 11 人；v2 重跑后以实际数据为准）。

| 图属性 | 类型 | 来源字段 |
|---|---|---|
| field_key | String | 拆分后单项的小写形式，主键 |
| field_name | String | 拆分后单项原文 |

## 2. 关系（边）

| 关系类型 | 方向 | 属性 | 来源表.字段 |
|---|---|---|---|
| `COAUTHOR_WITH` | (Scholar)→(Scholar) | co_paper_count（pair 去重取最大值）、relation_weight=1-exp(-co_paper_count/3)（归一化强度） | dwd_scholar_coauthor.scholar_id → co_scholar_id |
| `WORKED_AT` | (Scholar)→(Organization) | seq_no, start_time, end_time, is_current, department_zh/en, position_zh/en | dwd_scholar_work_experience.scholar_id + org_name_zh；另含 dwd_scholar.scholar_org_name_zh 当前机构补边（record_id=scholar:{id}, seq_no=99, is_current=1，经历表无记录时补入，避免学者游离） |
| `STUDIED_AT` | (Scholar)→(Organization) | seq_no, start_time, end_time, is_current, degree_zh/en, major_zh/en, department_zh/en | dwd_scholar_education_background.scholar_id + org_name_zh |
| `PUBLISHED` | (Scholar)→(Paper) | year, citations, publish_time, publication_id | dwd_scholar_paper_relation.scholar_id → paper_id（仅保留经主表内连接校验的 paper_id，见 1.3；同一 scholar+paper 去重取被引最高） |
| `RESEARCHES_IN` | (Scholar)→(ResearchField) | field_index（方向在原字段串中的序号） | dwd_scholar_research_direction.scholar_id + fields（分号拆分，每人 ≤15 项） |

> 溯源：五类关系 CSV 每行均带 `record_id`（源表 id）、`source_t_id`、`source_table`，
> 供 `verify_with_mysql.py` 抽样回查 MySQL 逐字段核验。

> 说明：v1 曾设计独立的 `CURRENT_ORG` 边类型；v2 统一并入 `WORKED_AT`
> （当前机构以 is_current=1 的 WORKED_AT 承载），减少边类型冗余，查询侧
> 用 `WHERE r.is_current` 过滤即可。

## 3. 业务要求 → 图查询的映射

| 业务要求 | 图上实现 |
|---|---|
| 挖掘间接关联节点 | `MATCH (a:Scholar{scholar_id:$id}) MATCH p=(a)-[*2..4]-(b:Scholar) RETURN b` |
| 梳理传递路径 | 返回路径 p 本身，前端渲染每条路径的边序列 |
| 标注间接关系类型 | 按路径上的边类型组合分类：纯 COAUTHOR_WITH 链=合作者间接；含 WORKED_AT=同事链；含 STUDIED_AT=校友链；含 RESEARCHES_IN=同领域潜在关联；含 PUBLISHED=合著论文链 |
| 计算关联强度 | 直接边：co_paper_count 或 relation_weight；多跳：Σ(每边 co_paper_count/路径长度)，或路径条数 |

示例（合作者间接近邻，二跳）：

```cypher
MATCH (a:Scholar {scholar_id:'xxx'})-[c1:COAUTHOR_WITH]-(m)-[c2:COAUTHOR_WITH]-(b:Scholar)
WHERE b <> a AND NOT (a)--(b)
RETURN b.display_name, b.current_org_zh,
       c1.co_paper_count + c2.co_paper_count AS strength,
       m.display_name AS via
ORDER BY strength DESC LIMIT 20
```

## 4. 数据抽取范围（子集策略 · v2 中规模扩容版）

源库规模：dwd_scholar 48 万、coauthor 2975 万、paper_relation 1459.7 万、
patent_inventors 5225 万——不能全导。v2 目标规模约 5,000 学者 / 13,000+ 节点 / 16,000+ 边。

| 步骤 | 内容 | 目标规模 |
|---|---|---|
| 种子 | 45 所国内及港澳头部高校/院所，`dwd_scholar_work_experience` + `dwd_scholar_education_background` 双路取候选，经 `dwd_scholar` 主表校验后按 (h_index, paper_nums) 排序 | 3,000 核心种子 |
| 扩展 | 沿 `dwd_scholar_coauthor` 取 1 跳合作者，按（连接种子数, 高频合作数, 累计合作篇数）排序，超量候选回查主表校验后补足 | 合计 5,000 闭合学者 |
| 论文 | 图内学者 `dwd_scholar_paper_relation` 全扫 → 图内合著论文优先 + 个人代表作按被引排序 → 超量候选内连接 `dwd_scholar_papers` 校验 | ≤ 4,500 篇可核验 Paper |
| 机构 | 上述学者的当前/任职/教育机构名称去重，国内三表按中文名、海外表按英文名匹配补属性 | 随学者规模联动 |
| 方向 | `dwd_scholar_research_direction` 分号拆分，每人 ≤15 项 | 随学者规模联动 |

> v1 策略（院士 13 位 + 高被引 Top500 种子、二跳每合作者 Top5）产出的
> 1,972 学者 / 4,883 节点 / 2,560 边子集保留在 git 历史中作为基线；
> v1 的核心问题是院士种子在主表校验后仅剩 13 位、种子池过小导致图稀疏
> （623 条 COAUTHOR_WITH 边 / 1,972 人），二跳间接关系演示效果受限。

工程实现：千万级大表（coauthor / paper_relation）按 40 一批 IN + FORCE INDEX
索引范围扫描，4 线程并发抽取；同库同策略参考耗时约 5 分钟
（本脚本重跑后以 export/extract_summary.json 为准）。

专利/项目（姓名匹配、无 ID）不纳入；如第四阶段演示需要再作扩展。

## 5. CSV 清单（export/ 目录）

| 文件 | 内容 | Neo4j 目标 |
|---|---|---|
| scholars.csv | 学者节点（19 列，含 source_t_id/source_id 溯源列、bio_zh、指标） | CREATE (:Scholar) |
| organizations.csv | 机构节点（org_key 主键，含别名归一 + 维度表补全字段与 enriched_from 标记） | CREATE (:Organization) |
| papers.csv | Paper 节点（经主表内连接校验的可核验子集，含 authors/摘要） | CREATE (:Paper) |
| research_fields.csv | 研究方向节点（field_key 主键） | CREATE (:ResearchField) |
| coauthor_with.csv | COAUTHOR_WITH 边（pair 去重，含 relation_weight） | COAUTHOR_WITH |
| worked_at.csv | WORKED_AT 边（含当前机构补边，is_current=1, seq_no=99） | WORKED_AT |
| studied_at.csv | STUDIED_AT 边 | STUDIED_AT |
| published.csv | PUBLISHED 边（仅引用已核验 paper_id） | PUBLISHED |
| researches_in.csv | RESEARCHES_IN 边（每人 ≤15 项，含 field_index） | RESEARCHES_IN |
| extract_summary.json | 本次抽取的规模统计与亮点指标（回填文档用） | — |
| verification_report.json | verify_with_mysql.py 的抽样回源核验报告 | — |
| seeds.txt | v1 遗留种子缓存（v2 不再使用，仅存档） | — |

> v2 起所有实体/关系行均带 `source_t_id`（+`record_id`/`source_table`）溯源列，
> 这是自动回源核验（`verify_with_mysql.py`）的数据基础。

## 6. 附：Neo4j 导入 Cypher（映射规则规格说明）

> **规格与实现的说明**：实际导入通过 `etl/import_graph.py`（Python Bolt 驱动，
> 逐 CSV 批量 UNWIND 执行，含 `--reset` 清库重导与 `--verify-only` 全量校验）完成，
> 转换规则与本节 LOAD CSV 骨架一一对应（同源同目标、同类型转换、同索引定义）。
> 本节骨架保留作为映射规则的**可执行规格说明**：节点属性来自 CSV 哪一列、
> 类型如何转换（如 `toInteger`）、边如何按两端键定位挂接，均以此节为准。
> **本节语句不应向线上库执行**——数据已由 import_graph.py 导入，骨架使用
> 无条件 CREATE，重复执行将产生重复节点/边。

```cypher
// ========== 一、节点导入 ==========
// 通用模式：LOAD CSV 逐行读入 CSV（每行绑定变量 r）→ CREATE 建节点 →
// 属性从 r.列名 取值；CSV 中均为文本，故数值/布尔列需显式转换。

// 【1】Scholar 学者节点（来源 scholars.csv）
// 类型转换规则：
//   paper_nums / citation_nums / reference_nums / h_index  文本 -> 整数（toInteger）
//   is_academician                                         '1'   -> 布尔 true（种子标记）
//   name/display_name 为统一展示名：中文名优先，空串伪 NULL 用 nullif 归一后回退
LOAD CSV WITH HEADERS FROM 'file:///scholars.csv' AS r
CREATE (:Scholar {scholar_id:r.scholar_id,
  name:coalesce(nullif(r.name_zh,''), nullif(r.name_en,''), r.scholar_id),
  display_name:r.display_name, name_zh:r.name_zh, name_en:r.name_en,
  region:r.region, current_org_zh:r.current_org_zh, current_org_en:r.current_org_en,
  department_zh:r.department_zh, orc_id:r.orc_id,
  paper_nums:toInteger(r.paper_nums), citation_nums:toInteger(r.citation_nums),
  reference_nums:toInteger(r.reference_nums), h_index:toInteger(r.h_index),
  is_academician:r.is_academician='1'});
// 索引：scholar_id 是业务主键，所有后续边挂接、演示查询都按它定位，必须建索引
CREATE INDEX FOR (s:Scholar) ON (s.scholar_id);

// 【2】Organization 机构节点（来源 organizations.csv）
// 主键 org_key：机构名称经别名归一（简称/英文名统一）后的 key
// （因源库 scholar_org_id 大面积缺失，见第 1 节的治理说明）；
// province/city/school_nature/est_year 由维度表按名称匹配补全，允许为空
LOAD CSV WITH HEADERS FROM 'file:///organizations.csv' AS r
CREATE (:Organization {org_key:r.org_key, name_zh:r.name_zh, name_en:r.name_en,
  org_type:r.org_type, country_or_province:r.country_or_province, city:r.city,
  school_nature:r.school_nature, est_year:r.est_year});
CREATE INDEX FOR (o:Organization) ON (o.org_key);

// ========== 二、关系导入 ==========
// 通用模式：CSV 只存两端的键（scholar_id+co_scholar_id / scholar_id+org_key），
// 因此每行先 MATCH 定位两端已有节点，再 CREATE 连边并挂属性；
// 边属性（合作论文数、起止时间、职位、学位等）承载"关联强度"与解释信息。

// 【3】COAUTHOR_WITH 合作者边（来源 coauthor_with.csv）
// co_paper_count = 合作论文数，relation_weight = 1-exp(-co_paper_count/3) 归一化强度
LOAD CSV WITH HEADERS FROM 'file:///coauthor_with.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (b:Scholar {scholar_id:r.co_scholar_id})
CREATE (a)-[:COAUTHOR_WITH {co_paper_count:toInteger(r.co_paper_count),
  relation_weight:toFloat(r.relation_weight)}]->(b);

// 【4】WORKED_AT 任职边（来源 worked_at.csv）
// 起止时间、是否现任、职位、院系 -> 支撑"同事链"类间接关系
LOAD CSV WITH HEADERS FROM 'file:///worked_at.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (o:Organization {org_key:r.org_key})
CREATE (a)-[:WORKED_AT {seq_no:toInteger(r.seq_no), start_time:r.start_time,
  end_time:r.end_time, is_current:toInteger(r.is_current)=1,
  department_zh:r.department_zh, position_zh:r.position_zh}]->(o);

// 【5】STUDIED_AT 教育经历边（来源 studied_at.csv）
// 学位、专业、院系 -> 支撑"校友链"类间接关系
LOAD CSV WITH HEADERS FROM 'file:///studied_at.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (o:Organization {org_key:r.org_key})
CREATE (a)-[:STUDIED_AT {seq_no:toInteger(r.seq_no), start_time:r.start_time,
  end_time:r.end_time, is_current:toInteger(r.is_current)=1,
  degree_zh:r.degree_zh, major_zh:r.major_zh, department_zh:r.department_zh}]->(o);

// 【6】ResearchField 研究方向节点（来源 research_fields.csv）
// 由 dwd_scholar_research_direction.fields 按分号拆分而来，field_key 为小写形式主键
LOAD CSV WITH HEADERS FROM 'file:///research_fields.csv' AS r
CREATE (:ResearchField {field_key:r.field_key, field_name:r.field_name});
CREATE INDEX FOR (x:ResearchField) ON (x.field_key);

// 【7】RESEARCHES_IN 研究方向边（来源 researches_in.csv）
// 一位学者的分号串拆出多条边 -> 支撑"同领域潜在关联"类间接关系
LOAD CSV WITH HEADERS FROM 'file:///researches_in.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (x:ResearchField {field_key:r.field_key})
CREATE (a)-[:RESEARCHES_IN {field_index:toInteger(r.field_index)}]->(x);

// 【8】Paper 论文节点（来源 papers.csv）
// 仅含经 dwd_scholar_papers 主表内连接校验的 paper_id（见 1.3 纳入决策）
LOAD CSV WITH HEADERS FROM 'file:///papers.csv' AS r
CREATE (:Paper {paper_id:r.paper_id, title:r.title, zh_name:r.zh_name, en_name:r.en_name,
  authors:r.authors, doi:r.doi, publication_en_name:r.publication_en_name,
  cover_date_start:r.cover_date_start});
CREATE INDEX FOR (p:Paper) ON (p.paper_id);

// 【9】PUBLISHED 发表边（来源 published.csv）
// year/citations/publish_time 承载论文时间与影响力 -> 支撑"合著论文链"类间接关系
LOAD CSV WITH HEADERS FROM 'file:///published.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (p:Paper {paper_id:r.paper_id})
CREATE (a)-[:PUBLISHED {year:toInteger(r.year), citations:toInteger(r.citations),
  publish_time:r.publish_time}]->(p);
```
