# 业务二「科技单节点间接关系」图谱 Schema 设计与字段映射

对应业务要求：以单个科技专家为核心节点，挖掘知识图谱中的间接关联节点，
梳理**传递路径**、计算**关联强度**、标注**间接关系类型**。

设计原则：间接关系不在导入时物化，而是导入**直接关系边**，在查询时用
Cypher 路径分析（`shortestPath` / 变长路径）动态推理。因此只需要导入
"直接关系"所需的表，即备注所说"只处理业务真正需要的数据"。

## 1. 实体（节点）

### 1.1 Scholar 学者（核心节点） `:Scholar`

来源表：`gkx.dwd_scholar`（主键 scholar_id）

| 图属性 | 类型 | 来源字段 | 说明 |
|---|---|---|---|
| scholar_id | String | dwd_scholar.scholar_id | 业务唯一标识，主键 |
| name_zh | String | dwd_scholar.name_zh | 中文名 |
| name_en | String | dwd_scholar.name_en | 英文名 |
| org_name_zh | String | dwd_scholar.scholar_org_name_zh | 当前机构中文名 |
| org_name_en | String | dwd_scholar.scholar_org_name_en | 当前机构英文名 |
| department_zh | String | dwd_scholar.scholar_department_name_zh | 当前院系 |
| region | String | dwd_scholar.region | 所在地区 |
| orc_id | String | dwd_scholar.orc_id | ORCID |
| citation_nums | Integer | dwd_scholar.citation_nums | 被引总数（重要性权重） |
| paper_nums | Integer | dwd_scholar.paper_nums | 论文数 |
| h_index | Integer | dwd_scholar.h_index | H 指数 |
| is_academician | Boolean | dwd_scholar_talent_flag.academician | 是否院士（种子标记） |
| research_fields | String[] | dwd_scholar_research_direction.fields | 研究方向（聚合） |

### 1.2 Org 机构（桥接节点） `:Org`

来源：`dwd_scholar_work_experience` / `dwd_scholar_education_background` 的机构名称，
以及 `dwd_scholar.scholar_org_name_zh`；再用 `dwd_org_base_info` 按名称精确匹配补属性。

注意：源库中学者表 `scholar_org_id` 大面积为空（已抽查验证），
因此**机构节点以机构名称为主键**，属性能补多少算多少。

| 图属性 | 类型 | 来源字段 | 说明 |
|---|---|---|---|
| name | String | work_exp.org_name_zh（优先）/ education.org_name_zh / scholar.scholar_org_name_zh | 主键 |
| name_en | String | 对应 org_name_en | |
| province | String | dwd_org_base_info.province（按 name_cn 匹配） | 可空 |
| city | String | dwd_org_base_info.city（按 name_cn 匹配） | 可空 |
| org_type | String | dwd_org_base_info.org_type（按 name_cn 匹配） | 可空 |

### 1.3 Paper 论文（可选桥接节点） `:Paper`

来源表：`dwd_scholar_papers`（经关联表 `dwd_scholar_paper_relation` 挂接）。
已抽查发现 relation.paper_id 与 papers.id 的关联率待核验（验证查询在跑），
因此该模块做成开关：`ENABLE_PAPERS=False` 时跳过。合著关系已由 COAUTHOR 边
直接承载，论文节点只是增强解释性，非必需。

| 图属性 | 类型 | 来源字段 |
|---|---|---|
| paper_id | Integer | dwd_scholar_papers.id |
| title_zh | String | dwd_scholar_papers.zh_name |
| title_en | String | dwd_scholar_papers.en_name |
| doi | String | dwd_scholar_papers.doi |

### 1.4 Field 研究方向（桥接节点） `:Field`

来源表：`dwd_scholar_research_direction.fields`（分号分隔多值，炸开成边）。
用于发现"同领域但不相识"的潜在关联。注意：字段粒度很细（当前子集中
1629 个方向、1716 条边），只有 70 个方向被多名学者共享——这 70 个方向
正是潜在合作发现的演示素材（如「AI for Life Science」共享 11 人）。

| 图属性 | 类型 | 来源字段 |
|---|---|---|
| name | String | dwd_scholar_research_direction.fields（按分号拆分后的单项） |

## 2. 关系（边）

| 关系类型 | 方向 | 属性 | 来源表.字段 |
|---|---|---|---|
| `COAUTHOR` | (Scholar)→(Scholar) | co_paper_count（合作论文数→关联强度权重） | dwd_scholar_coauthor.scholar_id → co_scholar_id |
| `WORKED_AT` | (Scholar)→(Org) | start_time, end_time, is_current, position_zh, department_zh | dwd_scholar_work_experience.scholar_id + org_name_zh |
| `EDUCATED_AT` | (Scholar)→(Org) | start_time, end_time, degree_zh, major_zh, department_zh | dwd_scholar_education_background.scholar_id + org_name_zh |
| `CURRENT_ORG` | (Scholar)→(Org) | — | dwd_scholar.scholar_org_name_zh（当前机构，查询时可由 WORKED_AT.is_current 推导，导入时物化便于查询） |
| `AUTHORED`（可选） | (Scholar)→(Paper) | year, citations | dwd_scholar_paper_relation.scholar_id → paper_id |
| `HAS_FIELD` | (Scholar)→(Field) | — | dwd_scholar_research_direction.scholar_id + fields（分号拆分） |

## 3. 业务要求 → 图查询的映射

| 业务要求 | 图上实现 |
|---|---|
| 挖掘间接关联节点 | `MATCH (a:Scholar{scholar_id:$id}) MATCH p=(a)-[*2..4]-(b:Scholar) RETURN b` |
| 梳理传递路径 | 返回路径 p 本身，前端渲染每条路径的边序列 |
| 标注间接关系类型 | 按路径上的边类型组合分类：纯 COAUTHOR 链=合作者间接；含 WORKED_AT=同事链；含 EDUCATED_AT=校友链；含 HAS_FIELD=同领域潜在关联 |
| 计算关联强度 | 直接边：co_paper_count；多跳：Σ(每边 co_paper_count/路径长度)，或路径条数 |

示例（合作者间接近邻，二跳）：

```cypher
MATCH (a:Scholar {scholar_id:'xxx'})-[c1:COAUTHOR]-(m)-[c2:COAUTHOR]-(b:Scholar)
WHERE b <> a AND NOT (a)--(b)
RETURN b.name_zh, b.org_name_zh,
       c1.co_paper_count + c2.co_paper_count AS strength,
       m.name_zh AS via
ORDER BY strength DESC LIMIT 20
```

## 4. 数据抽取范围（子集策略）

源库规模：dwd_scholar 48 万、coauthor 2975 万、patent_inventors 5225 万——不能全导。

| 步骤 | 内容 | 预估规模 |
|---|---|---|
| 种子 | dwd_scholar_talent_flag.academician=1 的院士（162 位） | ~162 |
| 一跳 | 种子的全部合作者（COAUTHOR 边） | ≤ 2 万边 |
| 二跳 | 每个合作者按 co_paper_count 取 Top5 的合作者 | ≤ 10 万边 |
| 节点 | 种子+一跳+二跳涉及的全部 scholar | ≤ 10 万 |
| 机构 | 上述学者的当前/任职/教育机构名称去重，匹配 dwd_org_base_info 补省市 | ~2 万 |

专利/项目（姓名匹配、无 ID）不纳入首版；如第四阶段演示需要再作扩展。

## 5. CSV 清单（export/ 目录）

| 文件 | 内容 | Neo4j 目标 |
|---|---|---|
| scholars.csv | 全部学者节点 | CREATE (:Scholar) |
| coauthor_rel.csv | COAUTHOR 边（含一跳+二跳） | COAUTHOR |
| work_exp.csv | WORKED_AT 边数据 | WORKED_AT |
| education.csv | EDUCATED_AT 边数据 | EDUCATED_AT |
| fields.csv | 研究方向节点（去重后 1629 个） | CREATE (:Field) |
| scholar_field_rel.csv | HAS_FIELD 边数据（1716 条） | HAS_FIELD |
| orgs.csv | 机构节点（含补全属性） | CREATE (:Org) |
| research_dir.csv | 研究方向（聚合进 Scholar 属性） | — |
| talent_flag.csv | 院士标记（聚合进 Scholar 属性） | — |
| authored_rel.csv / papers.csv | 可选，论文模块 | AUTHORED / :Paper |

## 6. 附：Neo4j 导入 Cypher（LOAD CSV 骨架）

```cypher
// 节点
LOAD CSV WITH HEADERS FROM 'file:///scholars.csv' AS r
CREATE (:Scholar {scholar_id:r.scholar_id, name_zh:r.name_zh, name_en:r.name_en,
  org_name_zh:r.org_name_zh, citation_nums:toInteger(r.citation_nums), h_index:toInteger(r.h_index),
  is_academician:r.is_academician='1', research_fields:split(r.research_fields,';')});
CREATE INDEX FOR (s:Scholar) ON (s.scholar_id);
LOAD CSV WITH HEADERS FROM 'file:///orgs.csv' AS r
CREATE (:Org {name:r.name, province:r.province, city:r.city, org_type:r.org_type});
CREATE INDEX FOR (o:Org) ON (o.name);
// 关系
LOAD CSV WITH HEADERS FROM 'file:///coauthor_rel.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (b:Scholar {scholar_id:r.co_scholar_id})
CREATE (a)-[:COAUTHOR {co_paper_count:toInteger(r.co_paper_count)}]->(b);
LOAD CSV WITH HEADERS FROM 'file:///work_exp.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (o:Org {name:r.org_name})
CREATE (a)-[:WORKED_AT {start_time:r.start_time, end_time:r.end_time,
  is_current:r.is_current='1', position_zh:r.position_zh, department_zh:r.department_zh}]->(o);
LOAD CSV WITH HEADERS FROM 'file:///education.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (o:Org {name:r.org_name})
CREATE (a)-[:EDUCATED_AT {start_time:r.start_time, end_time:r.end_time,
  degree_zh:r.degree_zh, major_zh:r.major_zh, department_zh:r.department_zh}]->(o);
LOAD CSV WITH HEADERS FROM 'file:///fields.csv' AS r
CREATE (:Field {name:r.name});
CREATE INDEX FOR (x:Field) ON (x.name);
LOAD CSV WITH HEADERS FROM 'file:///scholar_field_rel.csv' AS r
MATCH (a:Scholar {scholar_id:r.scholar_id}) MATCH (x:Field {name:r.field})
CREATE (a)-[:HAS_FIELD]->(x);
```
