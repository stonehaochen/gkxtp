# 第三阶段：科技单节点间接关系 — 业务 Schema 设计与字段映射规则

> **业务方向**：科技单节点间接关系  
> **对应里程碑**：12 月 19 日（业务图谱可核验）  
> **数据规模方案**：**方案 B（中规模扩容档）**—— **4 类实体（13,052 节点）/ 5 类关系（16,581 条）**  
> **Neo4j 5.26 实例**：Browser `http://211.81.248.211:49474` | Bolt `bolt://211.81.248.211:49687`（账号 `neo4j` / 密码 `Gkxtp@2026`）  
> **MySQL 源库**：`183.240.141.251:3318 / gkx`（11 张真实业务表与维度表）

---

## 一、业务背景与图谱规模概览

**科技单节点间接关系服务**以单个科技专家或人才（`Scholar`）为核心节点，通过挖掘知识图谱中与该节点存在间接关联的其他节点，运用路径分析与关系传递算法，推理出核心节点与间接节点之间的潜在关联，梳理完整传递路径、计算间接关系关联强度，并对不同类型的间接关系进行语义标注。

本次基于课程 MySQL `gkx` 库按**方案 B（中规模扩容档）**完成了真实业务图谱构建，实测结果如下：

| 维度 | 实测指标 | 说明 |
| :--- | :--- | :--- |
| **接入 MySQL 源表** | **11 张** | 8 张 `dwd_scholar*` 科技人才域全表 + 3 张机构维度补全表 |
| **核心种子机构** | **45 所** | 国内及港澳代表性头部高校与中国科学院体系 |
| **实体规模** | **13,052 个节点** | `Scholar` 5,000 + `ResearchField` 3,419 + `Paper` 3,117 + `Organization` 1,516 |
| **关系规模** | **16,581 条关系** | `WORKED_AT` 5,891 + `RESEARCHES_IN` 3,751 + `PUBLISHED` 3,124 + `STUDIED_AT` 2,337 + `COAUTHOR_WITH` 1,478 |
| **图谱总元素** | **29,633** | 100% 强外键闭环，无孤立论文/无源关系 |
| **MySQL 抽数耗时** | **279.44 秒**（4 分 39 秒） | 4 线程只读连接池 + `FORCE INDEX` 小批次范围扫描 + 断线重试 |
| **Neo4j 导入耗时** | **6.69 秒** | 1,000 条/批 `UNWIND` 参数化批量入库 |
| **源库核验结果** | **10 / 10 通过** | 全 5 类关系逐字段回查 MySQL 100% 精确一致 |

---

## 二、业务图谱 Schema 设计

### 1. 图谱概念模型（4 类实体 + 5 类关系）

```mermaid
graph LR
    S1["Scholar (科技专家)<br/>5,000 节点"] -- "COAUTHOR_WITH (1,478)<br/>co_paper_count, relation_weight" --> S2["Scholar (科技专家)"]
    S1 -- "WORKED_AT (5,891)<br/>position, dept, start/end_time, is_current" --> O["Organization (机构/高校)<br/>1,516 节点"]
    S1 -- "STUDIED_AT (2,337)<br/>degree, major, dept, start/end_time" --> O
    S1 -- "PUBLISHED (3,124)<br/>year, citations, publish_time" --> P["Paper (学术论文)<br/>3,117 节点"]
    S1 -- "RESEARCHES_IN (3,751)<br/>field_index" --> F["ResearchField (研究方向)<br/>3,419 节点"]
```

### 2. Neo4j 5.26 唯一性约束与索引设计

为确保重复导入幂等（`MERGE` 不产生重复实体）并加速单节点多跳路径遍历与姓名检索，在入库前创建了 **4 个唯一性约束**与 **5 个高频属性索引**：

```cypher
CREATE CONSTRAINT scholar_id_unique IF NOT EXISTS FOR (s:Scholar) REQUIRE s.scholar_id IS UNIQUE;
CREATE CONSTRAINT org_key_unique IF NOT EXISTS FOR (o:Organization) REQUIRE o.org_key IS UNIQUE;
CREATE CONSTRAINT paper_id_unique IF NOT EXISTS FOR (p:Paper) REQUIRE p.paper_id IS UNIQUE;
CREATE CONSTRAINT field_key_unique IF NOT EXISTS FOR (f:ResearchField) REQUIRE f.field_key IS UNIQUE;

CREATE INDEX scholar_name_zh_idx IF NOT EXISTS FOR (s:Scholar) ON (s.name_zh);
CREATE INDEX scholar_name_en_idx IF NOT EXISTS FOR (s:Scholar) ON (s.name_en);
CREATE INDEX scholar_h_index_idx IF NOT EXISTS FOR (s:Scholar) ON (s.h_index);
CREATE INDEX org_name_zh_idx IF NOT EXISTS FOR (o:Organization) ON (o.name_zh);
CREATE INDEX field_name_idx IF NOT EXISTS FOR (f:ResearchField) ON (f.field_name);
```

---

## 三、字段映射规则（实体、关系与属性的建立规则）

所有源数据均来自课程 MySQL `gkx` 库（`183.240.141.251:3318`），抽取脚本见 [extract_business_graph.py](file:///data1/shihaochen/gkstp/第三阶段/scripts/extract_business_graph.py)，入库脚本见 [import_business_graph.py](file:///data1/shihaochen/gkstp/第三阶段/scripts/import_business_graph.py)。

### 1. 全局通用清洗与溯源规则

1. **有效记录过滤**：全部源表严格过滤 `is_deleted = 0`；含状态字段的表额外过滤 `status = 1`。
2. **空白与长文本清洗**：所有字符串属性均经 `clean_str()` 清除 `\r`/`\n` 并折叠连续空白；`bio_zh`、`authors`、`abstract_zh` 等长文本统一截断至前 300 字符。
3. **数值强类型转换**：`paper_nums`、`citation_nums`、`reference_nums`、`h_index`、`is_academician`、`co_paper_count`、`seq_no`、`is_current`、`year`、`citations`、`field_index` 转为 Neo4j `Integer`；`relation_weight` 转为 `Float`。
4. **100% MySQL 溯源字段规则**：所有关系与核心实体均保留 `source_table`（MySQL 源表名）、`source_t_id`（源表物理主键 `t_id`）及 `record_id`（源表业务主键 `id`），可在任意时间按 `WHERE t_id = <source_t_id>` 毫秒级回查 MySQL 源库逐字段核对。

---

### 2. 实体（Node）建立与字段映射规则

#### 实体 1：`Scholar`（科技专家，5,000 个节点）
- **建立规则**：以 `dwd_scholar` 为主表，按 `scholar_id` 作为唯一约束主键去重（若同一 `scholar_id` 存在多条记录，保留 `h_index` 最大的一条）；再关联 `dwd_scholar_talent_flag`（按 `MAX(academician)` 聚合）补全院士标识。
- **字段映射表**：

| Neo4j 属性 | 类型 | MySQL 源表 | MySQL 源字段 | 映射与清洗规则 |
| :--- | :--- | :--- | :--- | :--- |
| `scholar_id` *(PK)* | String | `dwd_scholar` | `scholar_id` | 唯一约束主键，`clean_str()` |
| `source_t_id` | String | `dwd_scholar` | `t_id` | 源表物理主键（溯源核验用） |
| `source_id` | String | `dwd_scholar` | `id` | 源表逻辑 ID |
| `name_en` | String | `dwd_scholar` | `name_en` | 英文姓名，`clean_str()` |
| `name_zh` | String | `dwd_scholar` | `name_zh` | 中文姓名，`clean_str()` |
| `display_name` | String | `dwd_scholar` | `name_zh` / `name_en` | 衍生展示名：`coalesce(非空 name_zh, 非空 name_en, scholar_id)` |
| `region` | String | `dwd_scholar` | `region` | 国家/地区代码（如 `CN`、`US`） |
| `current_org_zh` | String | `dwd_scholar` | `scholar_org_name_zh` | 当前所属中文机构 |
| `current_org_en` | String | `dwd_scholar` | `scholar_org_name_en` | 当前所属英文机构 |
| `department_zh` | String | `dwd_scholar` | `scholar_department_name_zh` | 当前所属中文院系 |
| `department_en` | String | `dwd_scholar` | `scholar_department_name_en` | 当前所属英文院系 |
| `orc_id` | String | `dwd_scholar` | `orc_id` | ORCID 学者标识 |
| `bio_zh` | String | `dwd_scholar` | `bio_zh` | 中文简介，去除换行并截断至前 300 字符 |
| `paper_nums` | Integer | `dwd_scholar` | `paper_nums` | 论文数，空值置 `0` |
| `citation_nums` | Integer | `dwd_scholar` | `citation_nums` | 总被引次数，空值置 `0` |
| `reference_nums` | Integer | `dwd_scholar` | `reference_nums` | 参考文献引用总数，空值置 `0` |
| `h_index` | Integer | `dwd_scholar` | `h_index` | H 指数，空值置 `0` |
| `is_academician` | Integer | `dwd_scholar_talent_flag` | `academician` | `MAX(academician)`，未命中置 `0`（1=院士，0=否） |
| `source_table` | String | 常量 | — | 固定写入 `'dwd_scholar'` |

---

#### 实体 2：`Organization`（机构/高校，1,516 个节点）
- **建立规则**：
  1. **多源汇聚**：汇总 `dwd_scholar_work_experience`、`dwd_scholar_education_background` 及 `dwd_scholar` 当前机构字段中的全部机构；
  2. **标准化唯一主键 `org_key`**：优先采用中文机构名 `org_name_zh`（为空时回退至 `org_name_en`），通过 `ORG_ALIAS_MAP` 别名词典合并中英文简称/全称（如 `Tsinghua University` / `清华` → `清华大学`，`Chinese Academy of Sciences` / `中科院` → `中国科学院`）；
  3. **三张维度表画像补全（实际精准补全 99 所核心机构）**：依次匹配 `dwd_org_heis_info`（国内高校）、`dwd_research_institute_base_info`（国内科研院所）、`dwd_forg_university_org_info`（全球/海外高校，若 `country='China'` 仍归类为 `高校`）；未命中维度表时按中英文关键词推断 `org_type`。
- **字段映射表**：

| Neo4j 属性 | 类型 | MySQL 源表 | MySQL 源字段 | 映射与清洗规则 |
| :--- | :--- | :--- | :--- | :--- |
| `org_key` *(PK)* | String | 经历表 / 学者表 | `org_name_zh` / `org_name_en` | 唯一约束主键，`normalize_org_key()` 标准化去重 |
| `name_zh` | String | 经历表 / 学者表 | `org_name_zh` | 中文机构名（无中文名时回退 `org_key`） |
| `name_en` | String | 经历表 / 学者表 / 维度表 | `org_name_en` / `name_en` / `name_std` | 英文机构名，多源合并补全 |
| `org_type` | String | 维度表 + 规则推断 | `org_type` / 关键词 | 枚举：`高校` / `海外高校` / `科研机构` / `企业及其他` |
| `country_or_province` | String | 3 张机构维度表 | `province` / `country` | 国内机构填省份，海外高校填国家 |
| `city` | String | 3 张机构维度表 | `city` | 所在城市 |
| `school_nature` | String | `dwd_org_heis_info` | `school_nature` | 办学层次（如 `本科`） |
| `est_year` | String | 3 张机构维度表 | `est_year` / `incorporation_date` / `founded_year` | 建校/成立年份（截取前 4 位） |
| `source_org_id` | String | 3 张机构维度表 | `org_id` | 维度表标准机构 ID |
| `enriched_from` | String | 元数据 | — | 记录实际命中的维度表名（便于画像溯源） |

---

#### 实体 3：`Paper`（学术论文，3,117 个节点）
- **建立规则**：仅对已在 `dwd_scholar_paper_relation` 中关联到 5,000 名闭合学者的候选 `paper_id`（优先保留被 ≥2 位图内学者共同发表的合著论文），回查 `dwd_scholar_papers`（`is_deleted = 0`）执行内连接建点，杜绝无源孤立论文节点；以 `dwd_scholar_papers.id` 作为唯一约束主键 `paper_id`。
- **字段映射表**：

| Neo4j 属性 | 类型 | MySQL 源表 | MySQL 源字段 | 映射与清洗规则 |
| :--- | :--- | :--- | :--- | :--- |
| `paper_id` *(PK)* | String | `dwd_scholar_papers` | `id` | 唯一约束主键（对应 `paper_relation.paper_id`） |
| `source_t_id` | String | `dwd_scholar_papers` | `t_id` | 源表物理主键 |
| `zh_name` | String | `dwd_scholar_papers` | `zh_name` | 论文中文标题 |
| `en_name` | String | `dwd_scholar_papers` | `en_name` | 论文英文标题 |
| `title` | String | `dwd_scholar_papers` | `zh_name` / `en_name` | 衍生展示标题：`coalesce(非空 zh_name, 非空 en_name, 'Paper#'+id)` |
| `authors` | String | `dwd_scholar_papers` | `authors` | 作者列表，截断至前 300 字符 |
| `doi` | String | `dwd_scholar_papers` | `doi` | DOI 编号 |
| `publication_en_name` | String | `dwd_scholar_papers` | `publication_en_name` | 发表期刊/会议名称 |
| `cover_date_start` | String | `dwd_scholar_papers` | `cover_date_start` | 发表日期，格式化为 `YYYY-MM-DD` |
| `paper_url` | String | `dwd_scholar_papers` | `paper_url` | 论文原始链接 |
| `abstract_zh` | String | `dwd_scholar_papers` | `zh_abstract` | 中文摘要，截断至前 300 字符 |
| `source_table` | String | 常量 | — | 固定写入 `'dwd_scholar_papers'` |

---

#### 实体 4：`ResearchField`（研究方向，3,419 个节点）
- **建立规则**：从 `dwd_scholar_research_direction.fields` 字段按分号（兼容英文 `;` 与中文 `；`）拆分，过滤空串及长度超过 80 字符的异常描述（每位学者最多保留前 15 个有效方向），以全小写串 `field_key = field_name.lower()` 作为唯一约束主键去重合并，保留首次出现的规范大小写作为 `field_name`。
- **字段映射表**：

| Neo4j 属性 | 类型 | MySQL 源表 | MySQL 源字段 | 映射与清洗规则 |
| :--- | :--- | :--- | :--- | :--- |
| `field_key` *(PK)* | String | `dwd_scholar_research_direction` | `fields`（拆分后小写） | 唯一约束主键（大小写无关去重） |
| `field_name` | String | `dwd_scholar_research_direction` | `fields`（拆分后原词） | 展示用规范研究方向名称 |
| `source_table` | String | 常量 | — | 固定写入 `'dwd_scholar_research_direction'` |

---

### 3. 关系（Relationship）建立与字段映射规则

#### 关系 1：`COAUTHOR_WITH`（论文合作，`Scholar -> Scholar`，1,478 条）
- **建立规则**：来源 `dwd_scholar_coauthor`（`is_deleted=0 AND status=1`），要求起止学者均位于 5,000 人闭合 `Scholar` 集合中且 `scholar_id != co_scholar_id`。为避免无向合作在图中产生重复双向边，按无序对 `(min(s1,s2), max(s1,s2))` 去重，保留 `co_paper_count` 最大的一条真实 MySQL 记录及其原始方向和 `t_id/id`；查询时使用无向语法 `-[:COAUTHOR_WITH]-`。
- **属性映射**：

| Neo4j 属性 | 类型 | MySQL 源表与字段 | 规则说明 |
| :--- | :--- | :--- | :--- |
| `record_id` | String | `dwd_scholar_coauthor.id` | 源表业务主键 |
| `source_t_id` | String | `dwd_scholar_coauthor.t_id` | 源表物理主键 |
| `source_table` | String | 常量 `'dwd_scholar_coauthor'` | 数据来源标识 |
| `co_paper_count` | Integer | `dwd_scholar_coauthor.co_paper_count` | 两位学者合作论文篇数 |
| `relation_weight` | Float | 衍生公式 | `round(1 - exp(-co_paper_count / 3.0), 4)`，范围 `(0, 1)`，用于间接关系强度衰减计算 |

#### 关系 2：`WORKED_AT`（工作/任职经历，`Scholar -> Organization`，5,891 条）
- **建立规则**：
  1. 主体 **2,447 条**直接来源于 `dwd_scholar_work_experience`（`is_deleted=0 AND status=1`），按每条经历独立建边以完整保留不同职位与时间段；
  2. 补齐 **3,444 条**：若学者在 `dwd_scholar` 主表存在现任机构 `scholar_org_name_zh` 但其工作经历表抽样未覆盖该机构，则补建一条当前任职边，**显式标记 `source_table='dwd_scholar'`、`record_id='scholar:<scholar_id>'`、`source_t_id=dwd_scholar.t_id`**，兼顾跨机构连通性与 100% 溯源透明度。
- **属性映射**：`record_id`、`source_t_id`、`source_table`、`seq_no`（补齐边固定 `99`）、`start_time`、`end_time`、`is_current`（补齐边固定 `1`）、`department_zh`、`department_en`、`position_zh`、`position_en`。

#### 关系 3：`STUDIED_AT`（教育/求学经历，`Scholar -> Organization`，2,337 条）
- **建立规则**：来源于 `dwd_scholar_education_background`（`is_deleted=0 AND status=1`），将学者连接至标准化 `Organization` 节点（与 `WORKED_AT` 共享同一批机构节点，从而天然支撑“职教交叉关联”）。
- **属性映射**：`record_id` (`id`)、`source_t_id` (`t_id`)、`source_table` (`'dwd_scholar_education_background'`)、`seq_no`、`start_time`、`end_time`、`is_current`、`department_zh`、`department_en`、`degree_zh`、`degree_en`、`major_zh`、`major_en`。

#### 关系 4：`PUBLISHED`（论文发表，`Scholar -> Paper`，3,124 条）
- **建立规则**：来源于 `dwd_scholar_paper_relation`（`is_deleted=0 AND status=1`）内连接 `dwd_scholar_papers`（`is_deleted=0`）；优先保留图内 ≥2 位学者共同发表的合著论文（实际命中 7 篇合著论文），再补充图内学者全部可内连接的高被引论文，按 `(scholar_id, paper_id)` 去重。
- **属性映射**：`record_id` (`id`)、`source_t_id` (`t_id`)、`source_table` (`'dwd_scholar_paper_relation'`)、`paper_id`、`year`、`citations`、`publish_time`（`YYYY-MM-DD`）、`publication_id`。

#### 关系 5：`RESEARCHES_IN`（研究方向，`Scholar -> ResearchField`，3,751 条）
- **建立规则**：来源于 `dwd_scholar_research_direction`（`is_deleted=0`），按分号拆分 `fields` 后为每个有效方向建立唯一边 `(scholar_id, field_key)`，记录该方向在原始串中的 1-based 序号 `field_index`。
- **属性映射**：`record_id` (`id`)、`source_t_id` (`t_id`)、`source_table` (`'dwd_scholar_research_direction'`)、`field_index`。

---

## 四、方案 B 抽数策略与大表性能优化

面对 `gkx` 库千万级大表（`dwd_scholar_coauthor` 2,975 万行、`dwd_scholar_paper_relation` 1,155 万行）与各表 ~10% 独立抽样的特征，本次 ETL 采用了四项关键工程优化：

1. **45 所头部高校双路种子 + 多种子桥接合作者滚雪球扩展**：
   - 先从 45 所国内及港澳高校/中科院系的工作经历（19,058 候选 → 校验命中 1,857）与教育经历（24,088 候选 → 校验命中 2,108）精选 **3,000 名核心种子学者**；
   - 再沿 `dwd_scholar_coauthor` 向外扫描 15,544 名 1 跳合作候选者，按 `(连接种子数 DESC, 高频合作次数 DESC, 累计合作篇数 DESC)` 排序回查 `dwd_scholar`，吸收 2,000 名扩展学者，组成 **5,000 名高连通闭合学者集合**，内部 `COAUTHOR_WITH` 边达 **1,478 条**。
2. **强制索引范围扫描（`FORCE INDEX` + 小批次 `IN (40)`）**：
   - 在千万级表上显式指定 `FORCE INDEX (idx_scholar_id)` 并控制批次为 40，彻底避免 MySQL 优化器误判退化为全表扫描。
3. **4 线程只读连接池 + 自动断线重试**：
   - 使用 `ThreadPoolExecutor(max_workers=4)` 并发执行分批查询，并为公网连接内置 4 次指数退避重试机制（实测自动容错 1 次公网瞬时超时），全部 11 表方案 B 抽数仅耗时 **279.44 秒**。
4. **Neo4j `UNWIND` 参数化批量入库**：
   - 按 1,000 条/批写入 Neo4j 5.26，全部 **13,052 个节点与 16,581 条关系**入库仅耗时 **6.69 秒**。

---

## 五、单节点间接关系推理与关联强度评分规则的详细设计过程

为严格落实“科技单节点间接关系”服务定义，本图谱将业务需求拆解为 **“锚点定位 → 元路径传递推理 → 三层强度计算 → 语义标注与可解释输出”** 四个完整阶段（代码实现见 [verify_with_mysql.py](file:///data1/shihaochen/gkstp/第三阶段/scripts/verify_with_mysql.py)）。

### 1. 业务定义与图谱推理设计的逐句映射

| 业务定义核心表述 | 在本图谱中的落地机制 |
| :--- | :--- |
| **以单个科技专家或人才作为核心节点** | 以任意单个 `Scholar` 节点 $s$ 作为 Ego-Network 锚点，依托 `scholar_id` 唯一约束索引毫秒级定位起点。 |
| **挖掘知识图谱中与该节点存在间接关联的其他节点** | 超越传统单表 1 跳直查，在 4 类实体 + 5 类关系组成的异构图谱上开展 **2 跳元路径（Meta-Path）扩展**，发掘原始单表中未显式记录联系的潜在关联专家 $t$；其中合作传递显式使用 `NOT (s)-[:COAUTHOR_WITH]-(t)` 排除已直接合作者，确保结果是真正的“间接发现”。 |
| **运用路径分析与关系传递算法，梳理传递路径** | 设计 **6 条具备明确现实语义的 2 跳元路径**，完整保留每条传递链 `s -[r1]-> 中间桥接节点 <-[r2]- t`（中间学者/高校/论文/方向及对应 `source_t_id`）。 |
| **计算间接关系的关联强度** | 构造 **“边权归一化 → 路径传递衰减 → 多路径饱和融合”** 三层评分模型，将异构多路径统一量化为 $[0, 100)$ 关联强度分。 |
| **对不同类型的间接关系进行标注** | 对每位间接关联专家同步输出**间接关系类型标签集合**、**传递路径明细**与**综合强度分**，全面刻画单个科技专家的间接社交网络与资源关联。 |

---

### 2. 六类间接关系传递路径的设计逻辑

我们将间接关联划分为 **同质人脉传递（人 → 人 → 人）** 与 **异构载体桥接（人 → 机构/论文/方向 → 人）** 两大机制，并按现实学术社交紧密度梯度排序：

| 序号 | 间接关系类型标注 | 传递机制 | 图谱 2 跳元路径模式 | 业务语义与设计依据 | 单路径权重 $w_i$ |
| :---: | :--- | :--- | :--- | :--- | :---: |
| 1 | **间接合作者** | 同质人脉传递 | `(s)-[r1:COAUTHOR_WITH]-(m:Scholar)-[r2:COAUTHOR_WITH]-(t)`（排除已直接合作） | “合作者的合作者”，通过共同信任的中间学者 `m` 传递科研社交纽带，最具合作引荐价值 | $0.90 \times w(r_1) \times w(r_2)$ |
| 2 | **同论文合著** | 成果载体桥接 | `(s)-[:PUBLISHED]->(p:Paper)<-[:PUBLISHED]-(t)` | 共同署名同一篇学术论文的强事实关联，同时可弥补合作关系表抽样遗漏 | $0.85$ |
| 3 | **同机构同事** | 组织载体桥接 | `(s)-[:WORKED_AT]->(o:Organization)<-[:WORKED_AT]-(t)` | 曾任或现任同一高校/院所，具备线下同事协作与机构内部人脉基础 | $0.65$ |
| 4 | **同校校友** | 教育载体桥接 | `(s)-[:STUDIED_AT]->(o:Organization)<-[:STUDIED_AT]-(t)` | 共享求学经历，形成跨机构的校友与师门网络 | $0.55$ |
| 5 | **职教交叉关联** | 跨关系组织桥接 | `(s)-[:WORKED_AT]->(o:Organization)<-[:STUDIED_AT]-(t)` | 因 `WORKED_AT` 与 `STUDIED_AT` 共享标准化 `Organization` 节点，天然支持推理“一方任教、一方求学”的潜在师生或院系人脉 | $0.50$ |
| 6 | **同方向同行** | 兴趣载体桥接 | `(s)-[:RESEARCHES_IN]->(f:ResearchField)<-[:RESEARCHES_IN]-(t)` | 细分研究领域重合，代表潜在学术同行或同行评审专家（属于较泛的弱关联） | $0.45$ |

---

### 3. 关联强度评分的三层数学构造逻辑

#### 第一层：直接合作边权重归一化（边际效益递减）
对于 `COAUTHOR_WITH` 关系上的合作论文数 $c = \text{co\_paper\_count}$，不直接使用原始篇数，而是通过指数饱和函数映射到 $(0, 1)$ 区间：

$$w(r) = 1 - e^{-\frac{c}{3}}$$

- **构造理由**：合作 1 篇（$w \approx 0.2835$）到 3 篇（$w \approx 0.6321$）再到 6 篇（$w \approx 0.8647$），体现了从“偶然合作”到“稳定合作”的显著跃迁；而合作 50 篇与 80 篇均属于高度紧密的长期合作（均趋近 $1.0$），归一化可防止极高频边在数值上碾压其他维度。

#### 第二层：单条路径传递权重（语义梯度 + 乘法逐跳衰减）
- **同质 2 跳传递（间接合作者）**：采用乘法衰减 $w_i = 0.90 \times w(r_1) \times w(r_2)$。
  - **构造理由**：体现社交网络中的“关系传递衰减规律”——只有首段与次段合作均紧密时，桥接引荐强度才高（如两段均合作 10 篇以上，$w_i \approx 0.85$）；只要其中任意一段仅偶然合作 1 篇（$0.28$），传递权重便大幅衰减（$\approx 0.24$），避免弱连带虚高。
- **异构 2 跳桥接**：按学术互动概率与社交亲密度赋予梯度基础权重：`0.85`（同论文合著）> `0.65`（同机构同事）> `0.55`（同校校友）> `0.50`（职教交叉关联）> `0.45`（同方向同行）。

#### 第三层：多路径融合与 $[0, 100)$ 有界饱和映射
同一对专家 $(s, t)$ 常同时存在多条不同维度的间接传递路径。先对所有间接路径原始权重求和 $W(s, t) = \sum_{i=1}^{k} w_i$，再经指数饱和函数平滑映射到 $[0, 100)$ 区间：

$$\text{StrengthScore}(s, t) = 100 \times \left(1 - e^{-1.05 \cdot W(s, t)}\right)$$

- **构造理由与实测分级验证**：
  1. **多维证据叠加显著提权**：在当前 13,052 节点图谱的实测结果中，不同组合呈现出清晰合理的分值梯度：
     - **单一弱关联**（仅 `同方向同行`，如 $W = 0.45$）：得分 **`37.7`**；
     - **双路径跨机构关联**（如大连理工**王栋**与福州大学**吴棱**：`同校校友 0.55 + 职教交叉关联 0.50`，累计 $W = 1.05$）：得分 **`66.8`**；
     - **强学术 + 同事叠加**（如**王栋**与**杨凤林**：`同论文合著 0.85 + 同机构同事 0.65`，累计 $W = 1.50$）：得分 **`79.3`**；
     - **三路径同机构深度叠加**（如**王栋**与**康飞**、厦门大学**翁维正**与**任斌**：`同机构同事 0.65 + 同校校友 0.55 + 职教交叉关联 0.50`，累计 $W = 1.70$）：得分 **`83.2`**。
  2. **天然有界且单调收敛**：无论共享多少条细分路径，得分始终平滑收敛于 $[0, 100)$ 区间不会溢出，便于前端排行榜排序、风险阈值划分（如 `>= 60` 分提示评审回避）及跨专家横向对比。

---

### 4. 算法可扩展方向（预留至第二阶段业务分析增强）

当前三层模型已完整满足第一阶段“业务图谱可核验 + 多维间接推理可解释”的目标；在第二阶段前端分析中可进一步平滑引入以下两项权重修正因子：
1. **桥接节点稀疏度惩罚（Adamic-Adar / IDF 思想）**：大型综合高校（如清华大学关联 320 位学者）的“同机构”区分度低于小型专业研究所，可引入 $\frac{1}{\log(1 + \text{deg}(o))}$ 降低超级枢纽节点带来的泛化噪声；
2. **履历时间窗口重叠系数**：在 `WORKED_AT` / `STUDIED_AT` 路径上比对双方 `start_time ~ end_time`，同期共事或同届校友给予更高权重，相隔十余年则适当衰减。
