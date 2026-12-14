# 第三阶段：科技单节点间接关系 — 业务 Schema 设计、字段映射规则与团队汇报

> **业务方向**：（2）科技单节点间接关系（延续第二阶段选型）  
> **对应阶段**：第三阶段（真实业务图谱构建，12月19日里程碑：业务图谱可核验）  
> **小组成员（第二组）**：**石浩辰（组长）**、徐陶慧、徐莹莹  
> **部署环境**：`keg211`（`211.81.248.211`）独立第三阶段 Docker Compose 实例  
> - Web 可视化与核验系统：http://211.81.248.211:48765  
> - Neo4j Browser：http://211.81.248.211:47474 （Bolt：`bolt://211.81.248.211:47687`，账号 `neo4j` / 密码 `Gkxtp@2026`）

---

## 一、业务背景与第三阶段升级概览

**科技单节点间接关系服务**以单个科技专家（`Scholar`）为中心，基于知识图谱多跳路径遍历，发掘该专家与其他专家/机构之间未在单表中直接显式标注的**间接关联关系**，输出完整的传递路径、对间接关系进行语义类型标注（如间接合作者、同机构同事、同校校友、同论文合著、同方向同行、职教交叉关联），并综合多路径计算关联强度分。

相较于第二阶段的小图谱练习 Demo，第三阶段完成了面向真实业务的全面升级：

| 对比维度 | 第二阶段（小图谱 Demo） | 第三阶段（真实业务图谱） |
| :--- | :--- | :--- |
| **实体类型** | 2 类（`Scholar`、`Organization`） | **4 类**（`Scholar`、`Organization`、`Paper`、`ResearchField`） |
| **关系类型** | 1 类（`WORKED_AT`） | **5 类**（`COAUTHOR_WITH`、`WORKED_AT`、`STUDIED_AT`、`PUBLISHED`、`RESEARCHES_IN`） |
| **接入 MySQL 源表** | 2 张 | **11 张**（8 张科技人才域表 + 3 张机构维度补全表） |
| **图谱规模** | 336 节点 / 335 关系 | **4,472 节点 / 5,286 关系**（规模提升 13× ~ 16×） |
| **间接关系能力** | 仅支持同机构同事与跨机构任职桥接 | **支持 6 类 2 跳多路径聚合 + 关联强度综合打分（0~100）+ 关系类型标注** |
| **MySQL 溯源核验** | 人工抽查单类关系 | **全 5 类关系均携带 `source_t_id / record_id / source_table`，自动化 10/10 逐字段核验** |
| **部署架构** | Flask 开发服务器 `nohup` | **Docker Compose 统一编排（Neo4j 5.26 + Gunicorn 4 Workers + 离线 ECharts）** |

---

## 二、业务图谱 Schema 设计

### 1. 图谱概念模型（4 类实体 + 5 类关系）

```mermaid
graph LR
    S1["Scholar (科技专家)<br/>1,612 节点"] -- "COAUTHOR_WITH (355)<br/>co_paper_count, relation_weight" --> S2["Scholar (科技专家)"]
    S1 -- "WORKED_AT (1,936)<br/>position, dept, start/end_time, is_current" --> O["Organization (机构/高校)<br/>604 节点"]
    S1 -- "STUDIED_AT (662)<br/>degree, major, dept, start/end_time" --> O
    S1 -- "PUBLISHED (900)<br/>year, citations, publish_time" --> P["Paper (学术论文)<br/>896 节点"]
    S1 -- "RESEARCHES_IN (1,433)<br/>field_index" --> F["ResearchField (研究方向)<br/>1,360 节点"]
```

### 2. 唯一性约束与索引设计（Neo4j 5.26）

为保障重复导入的幂等性（`MERGE` 不产生重复实体）并加速单节点多跳查询与姓名检索，图谱创建了 **4 个唯一性约束** 与 **5 个高频属性索引**：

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

所有源数据均来自课程 MySQL `gkx` 库（`183.240.141.251:3318`），抽取脚本见 [extract_business_graph.py](file:///Users/stonehaochen/project/智谱深圳/第三阶段/scripts/extract_business_graph.py)，入库脚本见 [import_business_graph.py](file:///Users/stonehaochen/project/智谱深圳/第三阶段/scripts/import_business_graph.py)。

### 1. 全局通用清洗与溯源规则

1. **逻辑有效过滤**：所有源表均过滤 `is_deleted = 0`，存在 `status` 字段的表额外过滤 `status = 1`。
2. **空白与换行清洗**：所有字符串属性执行 `clean_str()`（将 `\r`/`\n` 替换为空格并折叠多余空白、去除首尾空格）；长文本简介/摘要截断至 300 字符以控制图库内存开销。
3. **数值类型强转**：`paper_nums`、`citation_nums`、`reference_nums`、`h_index`、`is_academician`、`co_paper_count`、`seq_no`、`is_current`、`year`、`citations`、`field_index` 转为 Neo4j 整型，`relation_weight` 转为浮点型。
4. **100% MySQL 溯源字段规则**：所有关系与核心实体均保留 `source_table`（源表名）、`source_t_id`（源表主键 `t_id`）及 `record_id`（源表业务主键 `id`），支持在任意时间按 `WHERE t_id = <source_t_id>` 毫秒级回查 MySQL 源记录。

---

### 2. 实体（Node）建立与字段映射规则

#### 实体 1：`Scholar`（科技专家，1,612 个节点）
- **建立规则**：以 `dwd_scholar` 为主表，按 `scholar_id` 作为唯一业务主键去重（若同一 `scholar_id` 存在多行，保留 `h_index` 最大的一行）；并左连接 `dwd_scholar_talent_flag`（按 `MAX(academician)` 聚合）补全院士标识。
- **字段映射表**：

| Neo4j 属性 | 类型 | MySQL 源表 | MySQL 源字段 | 映射与清洗规则 |
| :--- | :--- | :--- | :--- | :--- |
| `scholar_id` *(PK)* | String | `dwd_scholar` | `scholar_id` | 唯一约束主键，`clean_str()` |
| `source_t_id` | String | `dwd_scholar` | `t_id` | 源表物理主键，用于溯源核对 |
| `source_id` | String | `dwd_scholar` | `id` | 源表逻辑 ID |
| `name_en` | String | `dwd_scholar` | `name_en` | 英文姓名，`clean_str()` |
| `name_zh` | String | `dwd_scholar` | `name_zh` | 中文姓名，`clean_str()` |
| `display_name` | String | `dwd_scholar` | `name_zh` / `name_en` | 衍生展示名：`coalesce(非空 name_zh, 非空 name_en, scholar_id)` |
| `region` | String | `dwd_scholar` | `region` | 国家/地区代码（如 `CN`、`US`） |
| `current_org_zh` | String | `dwd_scholar` | `scholar_org_name_zh` | 当前所属中文机构 |
| `current_org_en` | String | `dwd_scholar` | `scholar_org_name_en` | 当前所属英文机构 |
| `department_zh` | String | `dwd_scholar` | `scholar_department_name_zh` | 当前所属中文院系 |
| `department_en` | String | `dwd_scholar` | `scholar_department_name_en` | 当前所属英文院系 |
| `orc_id` | String | `dwd_scholar` | `orc_id` | ORCID 学者唯一标识 |
| `bio_zh` | String | `dwd_scholar` | `bio_zh` | 中文简介，去除换行并截断至前 300 字符 |
| `paper_nums` | Integer | `dwd_scholar` | `paper_nums` | 论文数，空值置 `0` |
| `citation_nums` | Integer | `dwd_scholar` | `citation_nums` | 总被引次数，空值置 `0` |
| `reference_nums` | Integer | `dwd_scholar` | `reference_nums` | 参考文献引用总数，空值置 `0` |
| `h_index` | Integer | `dwd_scholar` | `h_index` | H 指数，空值置 `0` |
| `is_academician` | Integer | `dwd_scholar_talent_flag` | `academician` | `MAX(academician)`，未命中置 `0`（1=院士，0=否） |
| `source_table` | String | 常量 | — | 固定写入 `'dwd_scholar'` |

---

#### 实体 2：`Organization`（机构/高校，604 个节点）
- **建立规则**：
  1. **多源汇聚**：从 `dwd_scholar_work_experience`、`dwd_scholar_education_background` 及 `dwd_scholar` 当前机构字段抽取全部机构实体；
  2. **标准化主键 `org_key`**：优先取中文机构名 `org_name_zh`（为空时回退至 `org_name_en`），通过 `ORG_ALIAS_MAP` 别名词典将中英文常见简称/全称统一归一（如 `Tsinghua University` / `清华` → `清华大学`）；
  3. **三表维度画像补全**：按标准化机构名依次匹配 `dwd_org_heis_info`（国内高校）、`dwd_research_institute_base_info`（国内科研机构）、`dwd_forg_university_org_info`（全球/海外高校，若 `country='China'` 仍归类为 `高校`）；未命中维度表时按中英文关键词规则推断 `org_type`（`高校` / `科研机构` / `企业及其他`）。
- **字段映射表**：

| Neo4j 属性 | 类型 | MySQL 源表 | MySQL 源字段 | 映射与清洗规则 |
| :--- | :--- | :--- | :--- | :--- |
| `org_key` *(PK)* | String | 任职/教育/学者表 | `org_name_zh` / `org_name_en` | 唯一约束主键，`normalize_org_key()` 标准化去重 |
| `name_zh` | String | 任职/教育/学者表 | `org_name_zh` | 中文机构名（无中文名时回退 `org_key`） |
| `name_en` | String | 任职/教育/学者表 + 维度表 | `org_name_en` / `name_en` | 英文机构名，多源合并取首个非空值 |
| `org_type` | String | 机构维度表 + 规则推断 | `org_type` / 关键词 | 枚举：`高校` / `海外高校` / `科研机构` / `企业及其他` |
| `country_or_province` | String | `dwd_org_heis_info` / `dwd_research_institute_base_info` / `dwd_forg_university_org_info` | `province` / `country` | 国内机构填省份，海外高校填国家 |
| `city` | String | 3 张机构维度表 | `city` | 所在城市 |
| `school_nature` | String | `dwd_org_heis_info` | `school_nature` | 办学层次（如 `本科`） |
| `est_year` | String | 3 张机构维度表 | `est_year` / `incorporation_date` / `founded_year` | 建校/成立年份（取前 4 位年份） |
| `source_org_id` | String | 3 张机构维度表 | `org_id` | 维度表标准机构 ID |
| `enriched_from` | String | 元数据 | — | 记录实际命中的维度表名（便于画像溯源） |

---

#### 实体 3：`Paper`（学术论文，896 个节点）
- **建立规则**：仅对已在 `dwd_scholar_paper_relation` 中关联到闭合学者集合的 `paper_id`，回查 `dwd_scholar_papers`（`is_deleted = 0`）执行内连接建立节点，杜绝无源孤立论文节点；以 `dwd_scholar_papers.id` 作为唯一主键 `paper_id`。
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

#### 实体 4：`ResearchField`（研究方向，1,360 个节点）
- **建立规则**：从 `dwd_scholar_research_direction.fields` 字段按分号（兼容英文 `;` 与中文 `；`）拆分，过滤空串及长度超过 80 字符的异常描述，以全小写去空白串 `field_key = field_name.lower()` 作为唯一主键去重合并，保留首次出现的规范大小写作为 `field_name`。
- **字段映射表**：

| Neo4j 属性 | 类型 | MySQL 源表 | MySQL 源字段 | 映射与清洗规则 |
| :--- | :--- | :--- | :--- | :--- |
| `field_key` *(PK)* | String | `dwd_scholar_research_direction` | `fields`（拆分后小写） | 唯一约束主键（大小写无关去重） |
| `field_name` | String | `dwd_scholar_research_direction` | `fields`（拆分后原词） | 展示用规范研究方向名称 |
| `source_table` | String | 常量 | — | 固定写入 `'dwd_scholar_research_direction'` |

---

### 3. 关系（Relationship）建立与字段映射规则

#### 关系 1：`COAUTHOR_WITH`（论文合作，`Scholar -> Scholar`，355 条）
- **建立规则**：来源 `dwd_scholar_coauthor`（`is_deleted=0 AND status=1`），要求起点 `scholar_id` 与终点 `co_scholar_id` 均位于闭合 `Scholar` 集合中且 `scholar_id != co_scholar_id`。为避免无向合作在图中产生重复双向边，按无序对 `(min(s1,s2), max(s1,s2))` 去重，保留 `co_paper_count` 最大的一条真实 MySQL 记录及其原始方向与 `t_id/id`；查询时使用无向语法 `-[:COAUTHOR_WITH]-`。
- **属性映射**：

| Neo4j 属性 | 类型 | MySQL 源表与字段 | 规则说明 |
| :--- | :--- | :--- | :--- |
| `record_id` | String | `dwd_scholar_coauthor.id` | 源表业务主键 |
| `source_t_id` | String | `dwd_scholar_coauthor.t_id` | 源表物理主键 |
| `source_table` | String | 常量 `'dwd_scholar_coauthor'` | 数据来源标识 |
| `co_paper_count` | Integer | `dwd_scholar_coauthor.co_paper_count` | 两位学者合作论文篇数 |
| `relation_weight` | Float | 衍生公式 | `round(1 - exp(-co_paper_count / 3.0), 4)`，范围 `(0, 1)`，用于间接关系强度衰减计算 |

#### 关系 2：`WORKED_AT`（工作/任职经历，`Scholar -> Organization`，1,936 条）
- **建立规则**：
  1. 主体 1,004 条直接来源于 `dwd_scholar_work_experience`（`is_deleted=0 AND status=1`），按 `(scholar_id, org_key)` 建立有向边，每条经历独立建边以保留不同职位/时间段；
  2. 补齐 932 条：若学者在 `dwd_scholar` 中存在 `scholar_org_name_zh` 但其工作经历表抽样未覆盖该机构，则额外补建一条当前任职边，**显式标记 `source_table='dwd_scholar'` 与 `record_id='scholar:<scholar_id>'`**，既提升跨机构桥接连通度，又保持 100% 来源透明可核查。
- **属性映射**：

| Neo4j 属性 | 类型 | MySQL 源表与字段 | 规则说明 |
| :--- | :--- | :--- | :--- |
| `record_id` | String | `dwd_scholar_work_experience.id`（或 `scholar:<sid>`） | 源表主键 |
| `source_t_id` | String | `dwd_scholar_work_experience.t_id`（或 `dwd_scholar.t_id`） | 源表物理主键 |
| `source_table` | String | `'dwd_scholar_work_experience'` / `'dwd_scholar'` | 清晰区分经历表与主表补齐 |
| `seq_no` | Integer | `seq_no`（补齐边固定 `99`） | 学者内履历序号 |
| `start_time` / `end_time` | String | `start_time` / `end_time` | 任职起止时间（`YYYY.MM` 或 `YYYY`） |
| `is_current` | Integer | `is_current`（补齐边固定 `1`） | 是否仍在任职（1=是，0=否） |
| `department_zh` / `department_en` | String | `department_name_zh` / `department_name_en` | 所在院系/部门中英文 |
| `position_zh` / `position_en` | String | `position_zh` / `position_en` | 职位/职称中英文 |

#### 关系 3：`STUDIED_AT`（教育/求学经历，`Scholar -> Organization`，662 条）
- **建立规则**：来源于 `dwd_scholar_education_background`（`is_deleted=0 AND status=1`），将学者连接至经 `normalize_org_key()` 标准化后的 `Organization` 节点（与 `WORKED_AT` 共享同一批机构节点，从而天然支持“职教交叉关联”）。
- **属性映射**：`record_id` (`id`)、`source_t_id` (`t_id`)、`source_table` (`'dwd_scholar_education_background'`)、`seq_no`、`start_time`、`end_time`、`is_current`、`department_zh`、`department_en`、`degree_zh`、`degree_en`、`major_zh`、`major_en`。

#### 关系 4：`PUBLISHED`（论文发表，`Scholar -> Paper`，900 条）
- **建立规则**：来源于 `dwd_scholar_paper_relation`（`is_deleted=0 AND status=1`）内连接 `dwd_scholar_papers`（`is_deleted=0`）；抽取时优先保留被 ≥2 位图内学者共同发表的合著论文，再按每位学者 `citations DESC, year DESC` 取 Top 12 候选并回查 `dwd_scholar_papers`，按 `(scholar_id, paper_id)` 去重。
- **属性映射**：`record_id` (`id`)、`source_t_id` (`t_id`)、`source_table` (`'dwd_scholar_paper_relation'`)、`paper_id`、`year`（发表年份）、`citations`（被引次数）、`publish_time`（`YYYY-MM-DD`）、`publication_id`（期刊 ID）。

#### 关系 5：`RESEARCHES_IN`（研究方向，`Scholar -> ResearchField`，1,433 条）
- **建立规则**：来源于 `dwd_scholar_research_direction`（`is_deleted=0`），按分号拆分 `fields` 后为每个有效方向与学者建立唯一关系 `(scholar_id, field_key)`，记录该方向在原始 `fields` 串中的序号 `field_index`（从 1 开始）。
- **属性映射**：`record_id` (`id`)、`source_t_id` (`t_id`)、`source_table` (`'dwd_scholar_research_direction'`)、`field_index`。

---

## 四、抽数策略与 MySQL 大表性能优化

面对 `gkx` 库的特征（`dwd_scholar_coauthor` 达 2,975 万行、`dwd_scholar_paper_relation` 达 1,155 万行，且测试库各表存在约 10% 独立抽样），我们在 ETL 中采取了三项关键工程策略：

1. **双路种子 + 1 跳合作者滚雪球闭合扩展**：
   - 先从 20 所国内代表性头部高校的 `work_experience`（825 人）与 `education_background`（500 人）筛选出 1,287 名高完整度核心种子学者；
   - 再沿 `dwd_scholar_coauthor`（`co_paper_count >= 2`）向外扩展 1 跳并在 `dwd_scholar` 中核验存在性，吸收 325 名高频合作学者，形成 **1,612 名学者的高连通闭合子图**。
2. **小批次 `IN (40)` 规避 MySQL 优化器全表扫描**：
   - 实测发现当对 2,975 万行的 `dwd_scholar_coauthor` 使用 `IN (300)` 时，MySQL 优化器易放弃 `idx_scholar_id` 索引退化为全表扫描（耗时数分钟）；将批次控制在 `batch_size = 40` 后，单批走索引范围扫描仅耗时 **~0.07 秒**，完整 11 表抽数全流程在 **188.6 秒** 内完成。
3. **Neo4j `UNWIND` 分批导入**：
   - 按 1,000 条/批执行参数化 `UNWIND`，全部 4,472 个节点与 5,286 条关系导入 `keg211` Neo4j 仅耗时 **6.9 秒**。

---

## 五、单节点间接关系推理与关联强度计算规则

在第三阶段 Web 系统（[app.py](file:///Users/stonehaochen/project/智谱深圳/第三阶段/webapp/app.py) `/api/scholar/<scholar_id>/indirect`）与 Cypher 查询中，围绕单个中心学者 $s$ 挖掘以下 **6 类 2 跳间接关系**，并对同一目标学者 $t$ 聚合多条传递路径：

| 间接关系类型标注 | 图谱传递模式（2 跳） | 单条路径权重 $w_i$ |
| :--- | :--- | :--- |
| **间接合作者** | `(s)-[r1:COAUTHOR_WITH]-(m:Scholar)-[r2:COAUTHOR_WITH]-(t)`（排除已直接合作） | $0.90 \times r_1.\text{relation\_weight} \times r_2.\text{relation\_weight}$ |
| **同论文合著** | `(s)-[:PUBLISHED]->(p:Paper)<-[:PUBLISHED]-(t)` | $0.85$ |
| **同机构同事** | `(s)-[:WORKED_AT]->(o:Organization)<-[:WORKED_AT]-(t)` | $0.65$ |
| **同校校友** | `(s)-[:STUDIED_AT]->(o:Organization)<-[:STUDIED_AT]-(t)` | $0.55$ |
| **职教交叉关联** | `(s)-[:WORKED_AT]->(o:Organization)<-[:STUDIED_AT]-(t)` | $0.50$ |
| **同方向同行** | `(s)-[:RESEARCHES_IN]->(f:ResearchField)<-[:RESEARCHES_IN]-(t)` | $0.45$ |

对于目标学者 $t$ 的多条间接路径，先累加原始强度 $W(s,t) = \sum_i w_i$，再通过指数饱和函数平滑映射至 $[0, 100]$ 区间：

$$\text{StrengthScore}(s, t) = 100 \times \left(1 - e^{-1.05 \cdot W(s, t)}\right)$$

该公式保证：① 多维度间接路径叠加（例如既是同机构同事又是同校校友）显著高于单一路径；② 得分单调递增且天然有界（不会因某机构人数过多或研究方向重复而爆表）。

---

## 六、小组成员分工说明（组长：石浩辰）

> **当前状态说明**：组内成员第三阶段具体细化任务**暂未完成最终分配**（已先由组长石浩辰完成第三阶段 Schema 落地、MySQL 抽数入图、`keg211` 全套部署及自动化源库核验基线）。以下为面向 12 月 19 日里程碑评审与第四阶段演进的**建议分工方案（待组内会商确认）**：

| 成员 | 角色 | 当前已完成 / 建议负责模块 | 对应交付产出 |
| :--- | :--- | :--- | :--- |
| **石浩辰** | **组长** / 架构与数据工程 | 统筹第三阶段业务 Schema 定稿、字段映射规则编写、MySQL 11 表 ETL 抽数与大表性能调优、`keg211` Docker Compose 容器化部署（Neo4j + Gunicorn WebApp）及全 5 类关系自动核验 | `第三阶段/scripts/*`、`docker-compose.yml`、Schema 与核验文档、`keg211` 线上服务 |
| **徐陶慧** | 建议负责：前端交互与间接关系算法优化 | 结合第二阶段 Web 前端开发经验，进一步完善第三阶段多关系图谱交互体验（高密度节点防重叠、路径高亮、3~4 跳跨机构桥接查询视图）及关联强度打分权重调优 | `第三阶段/webapp/` 前端增强、答辩现场交互演示 |
| **徐莹莹** | 建议负责：数据质量治理与 Cypher 核验用例 | 负责机构/研究方向别名词典扩充、同名学者噪声排查、补充多跳 Cypher 业务查询场景用例、准备 12 月 19 日汇报 PPT 与现场 MySQL 实时核对演示 | 别名清洗规则补充、Cypher 测试集、里程碑答辩汇报材料 |

---

## 七、尚未解决的问题与后续优化方向

在真实 MySQL 数据入图与核验过程中，我们实际定位出以下 **5 项尚未完全解决的问题**，计划在后续迭代中逐步攻克：

1. **源库上游存在同名学者消歧噪声**：
   - 在 MySQL 源库核验中实际观察到，部分高频中文姓名专家的研究方向混入了跨学科噪声标签（例如南开大学陈军 `scholar_id=348e5669` 在源表 `dwd_scholar_research_direction` `t_id=9797080` 中除电池材料/电催化外，还混入了 `Stroke Neuroscience`、`Geospatial Information Science` 等不相关词条）。目前我们严格忠实于源库保留以保证可核验性，后续需引入基于学者简介/论文主题向量相似度的离群方向过滤算法。
2. **测试库分表抽样导致跨表关联稀疏**：
   - 课程 `gkx` 测试库各表为约 10% 独立抽样，导致部分高影响力学者在 `dwd_scholar_paper_relation` 与 `dwd_scholar_papers` 的内连接命中率仅约 10%，同时国内高校维度表 `dwd_org_heis_info` 仅含 338 所高校（部分 985 高校未收录，只能回退到 `dwd_forg_university_org_info` 或规则推断）。后续若接入全量生产库，可直接复用同一套 ETL 脚本实现无损扩容。
3. **机构实体与二级院系的细粒度归一化尚不完备**：
   - 当前 `ORG_ALIAS_MAP` 覆盖了主要头部高校的中英文名称，但对“中科院各研究所”“医院附属机构”“带括号分校/校区名”的自动实体对齐仍存在碎片化风险，后续可引入编辑距离 + 机构维度表模糊匹配 + 人工审核白名单。
4. **3~4 跳超长路径查询与大规模图谱渲染性能**：
   - 当中心学者位于清华大学（190 人）或北京大学（127 人）等超级节点（Supernode）时，无约束的 3~4 跳遍历会产生组合爆炸。当前 Web 端已通过按关系类型限流与 2 跳聚合规避超时，但针对超级节点的度剪枝（Degree Pruning）与时间重叠校验（仅在任职/就读时间有交集时视为强同事/强校友）尚未上线。
5. **组内分工与增量同步机制待落实**：
   - 组内三名成员的精细分工待周内组会最终确认；同时当前采用全量离线 CSV 抽数 + 批量覆盖入库模式，后续可基于 `dwd_*` 表的 `updated_time` 索引改造为定时增量同步（CDC / 增量 `MERGE`）。
