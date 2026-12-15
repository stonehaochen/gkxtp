# 第三阶段：Cypher 查询演示与 MySQL 源数据核验报告

> **里程碑对应**：12 月 19 日里程碑（业务图谱可核验）—— 查询演示实体、关系及属性，并挑选关系与 MySQL 源数据逐字段核对  
> **核验时间**：2026-12-15 20:36  
> **数据规模方案**：方案 B（中规模扩容档）—— **13,052 节点 / 16,581 关系**  
> **Neo4j 5.26 实例**：Browser `http://211.81.248.211:49474` | Bolt `bolt://211.81.248.211:49687`（容器 `gkxtp2-phase3-neo4j-v2`）  
> **MySQL 源库**：`183.240.141.251:3318 / gkx`  
> **自动核验脚本**：[verify_with_mysql.py](file:///data1/shihaochen/gkstp/第三阶段/scripts/verify_with_mysql.py) | 原始核验 JSON：[verification_report.json](file:///data1/shihaochen/gkstp/第三阶段/import/verification_report.json)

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
| `Scholar` | 科技专家（含 2 位院士） | 5,000 |
| `ResearchField` | 研究方向 | 3,419 |
| `Paper` | 学术论文 | 3,117 |
| `Organization` | 机构 / 高校（维度表补全 99 所） | 1,516 |
| **合计** | **4 类业务实体** | **13,052** |

### 2. 查询 5 类关系数量与 MySQL 源表分布

```cypher
MATCH ()-[r]->()
RETURN type(r) AS 关系类型, count(r) AS 关系数, collect(DISTINCT r.source_table) AS MySQL源表
ORDER BY 关系数 DESC;
```

**实测输出**：

| 关系类型 (Type) | 业务含义 | 关系数 | MySQL 源表 (`source_table`) |
| :--- | :--- | ---: | :--- |
| `WORKED_AT` | 任职于机构/高校 | 5,891 | `dwd_scholar_work_experience` (2,447), `dwd_scholar` (3,444) |
| `RESEARCHES_IN` | 从事研究方向 | 3,751 | `dwd_scholar_research_direction` |
| `PUBLISHED` | 发表学术论文 | 3,124 | `dwd_scholar_paper_relation` (内连接 `dwd_scholar_papers`) |
| `STUDIED_AT` | 求学于高校/机构 | 2,337 | `dwd_scholar_education_background` |
| `COAUTHOR_WITH` | 学者论文合作 | 1,478 | `dwd_scholar_coauthor` |
| **合计** | **5 类业务关系** | **16,581** | **覆盖 11 张真实业务/维度表** |

---

## 二、实体、关系及属性 Cypher 演示查询（可直接复制至 Neo4j Browser）

### 1. `Scholar` 实体与核心属性查询（按 H 指数 Top 5 实测摘录）

```cypher
MATCH (s:Scholar)
RETURN s.scholar_id AS 学者ID, s.display_name AS 姓名, s.current_org_zh AS 当前机构,
       s.h_index AS H指数, s.paper_nums AS 论文数, s.citation_nums AS 被引数,
       s.source_t_id AS MySQL_t_id
ORDER BY s.h_index DESC
LIMIT 10;
```

| 学者 ID | 姓名 | 当前机构 | H 指数 | 论文数 | 被引数 | MySQL `t_id` |
| :--- | :--- | :--- | ---: | ---: | ---: | :--- |
| `348e5669` | 陈军 | 南开大学 | 286 | 2,099 | 328,858 | `73280` |
| `Go9205287` | Peter R Hobson | 伦敦玛丽女王大学 | 232 | 147 | 245,535 | `8578220` |
| `t22h749w` | 黄维 | 中山大学 | 200 | 2,513 | 204,177 | `2560000` |
| `g16X217u` | Chuan He | 芝加哥大学 | 186 | 305 | 164,761 | `3087070` |
| `XYz3419E` | Paul K Chu | 香港城市大学 | 166 | 1,817 | 150,296 | `4066290` |

### 2. `Organization` 实体属性与学者集聚度查询

```cypher
MATCH (s:Scholar)-[:WORKED_AT|STUDIED_AT]->(o:Organization)
RETURN o.name_zh AS 机构名称, o.name_en AS 英文名, o.org_type AS 类型,
       o.country_or_province AS 地区, o.enriched_from AS 维度表补全来源,
       count(DISTINCT s) AS 关联学者数
ORDER BY 关联学者数 DESC
LIMIT 10;
```

**实测前 6 所高校**：清华大学（320 人）、北京大学（218 人）、浙江大学（200 人，`dwd_forg_university_org_info` 补全）、哈尔滨工业大学（170 人，黑龙江省，`dwd_org_heis_info` 补全）、上海交通大学（162 人）、复旦大学（144 人，上海市，`dwd_org_heis_info` 补全）。

### 3. `Paper` 实体与 `PUBLISHED` 关系属性查询

```cypher
MATCH (s:Scholar)-[r:PUBLISHED]->(p:Paper)
WHERE p.doi <> ''
RETURN s.display_name AS 学者, p.paper_id AS 论文ID, p.title AS 论文标题,
       p.publication_en_name AS 期刊, p.doi AS DOI,
       r.year AS 年份, r.citations AS 被引次数, r.source_t_id AS MySQL_t_id
ORDER BY r.citations DESC
LIMIT 5;
```

| 学者 | 论文 ID | 论文标题 | 期刊 | 年份 | 被引数 | MySQL `t_id` |
| :--- | :--- | :--- | :--- | ---: | ---: | :--- |
| Peiying Li | `25831203` | 小胶质细胞/巨噬细胞极化动力学揭示局灶性脑缺血后损伤扩展的新机制 | Stroke 43(11) | 2012 | 1,563 | `14337750` |
| 封东来 | `10121026` | 高温超导体中普遍存在强电子声子耦合的证据 | Nature | 2001 | 1,113 | `23495940` |
| 余刚 | `15261935` | 生物质快速热解制备生物炭的改性及其在去除水溶液中四环素的应用 | Bioresource Technology | 2012 | 680 | `191620` |
| 黄佳琦 | `29146406` | 用于无枝晶锂金属负极的人工软硬保护层 | Adv. Funct. Mater. | 2018 | 677 | `15902500` |
| 陈军 | `15303474` | 用于从人体运动中收集生物机械能的集成多层摩擦纳米发电机 | ACS Nano | 2013 | 653 | `110700` |

### 4. `ResearchField` 实体与 `RESEARCHES_IN` 关系查询

```cypher
MATCH (s:Scholar)-[r:RESEARCHES_IN]->(f:ResearchField)
RETURN f.field_name AS 研究方向, count(DISTINCT s) AS 专家数
ORDER BY 专家数 DESC
LIMIT 10;
```

**实测热门方向**：`AI for Life Science`（16 人）、`Electrocatalysis`（9 人）、`Computer Vision`（8 人）、`Photocatalysis`（8 人）、`Heterogeneous Catalysis`（7 人）、`Supercapacitors`（6 人）、`Object Detection`（6 人）。

---

## 三、核心业务查询演示：科技单节点间接关系

### 演示 A：代表性多维节点全景间接关系

#### 案例 1：**王栋**（`scholar_id='4384i7ov'`，大连理工大学，H 指数 `70`）
在 Neo4j Browser 可视化其 1 跳与 2 跳关联网络：
```cypher
MATCH p = (s:Scholar {scholar_id: '4384i7ov'})-[r]-(n)
RETURN p
LIMIT 40;
```
经 6 类 2 跳间接关系聚合打分，共挖掘出 **104 位间接关联专家**，同时命中 **5 类间接关系**（`同机构同事` 63、`同校校友` 52、`职教交叉关联` 52、`同论文合著` 1、`间接合作者` 1）：
- **康飞**（大连理工大学，H=45，关联强度 **`83.2`**）：`[同机构同事]` + `[同校校友]` + `[职教交叉关联]`（经由【大连理工大学】3 路径叠加）；
- **杨凤林**（大连理工大学，H=74，关联强度 **`79.3`**）：`[同论文合著]`（共同发表《上流式非织造生物膜反应器中影响厌氧产酸预处理的多种因素》）+ `[同机构同事]`；
- **吴棱**（福州大学，H=76，关联强度 **`66.8`**）：跨机构校友与职教交叉关联（`王栋 -> 大连理工大学 <- 吴棱`）；
- **杨绍贵**（南京师范大学，H=56，关联强度 **`66.8`**）：跨机构校友与职教交叉关联。

#### 案例 2：**翁维正**（`scholar_id='r3103060'`，厦门大学，H 指数 `34`）
共挖掘出 **79 位间接关联专家**，同时命中 **5 类间接关系**（`间接合作者` 2、`同机构同事` 46、`同校校友` 30、`职教交叉关联` 30、`同方向同行` 10）：
- **任斌**（厦门大学，H=103，关联强度 **`83.2`**）：`[同机构同事]` + `[同校校友]` + `[职教交叉关联]`；
- **蔡林涛**（中国科学院大学，H=66，关联强度 **`66.8`**）：经由【厦门大学】形成跨机构 `[同校校友]` + `[职教交叉关联]`。

---

### 演示 B：2 跳间接合作者挖掘（`COAUTHOR_WITH` 2 跳，排除已直接合作）

```cypher
MATCH (s1:Scholar)-[r1:COAUTHOR_WITH]-(mid:Scholar)-[r2:COAUTHOR_WITH]-(s2:Scholar)
WHERE s1.scholar_id < s2.scholar_id AND NOT (s1)-[:COAUTHOR_WITH]-(s2)
  AND s1.name_zh <> '' AND mid.name_zh <> '' AND s2.name_zh <> ''
RETURN s1.display_name AS 核心专家, s1.current_org_zh AS 机构1,
       mid.display_name AS 桥接合作者,
       r1.co_paper_count AS 首段合作篇数, r2.co_paper_count AS 次段合作篇数,
       s2.display_name AS 间接合作专家, s2.current_org_zh AS 机构2
ORDER BY (r1.co_paper_count + r2.co_paper_count) DESC
LIMIT 10;
```

**实测结果摘录（Top 6）**：

| 核心专家 | 机构 1 | 桥接合作者 | 首段合作篇数 | 次段合作篇数 | 间接合作专家 | 机构 2 |
| :--- | :--- | :--- | ---: | ---: | :--- | :--- |
| 乔晓光 | 哈尔滨工业大学 | 郑明毅 | 79 | 5 | 蒋百灵 | 西安理工大学 |
| 刘震宇 | 中国科学院大学 | 谭建荣 | 25 | 45 | 冯毅雄 | 浙江大学 |
| 张彩霞 | 北京工业大学 | 刘志峰 | 10 | 57 | 程强 | 北京工业大学 |
| 青勇权 | 东北大学 | 刘常升 | 42 | 8 | 韩恩厚 | 北京科技大学 |
| 陈耀强 | 四川大学 | 胡常伟 | 4 | 43 | 李建梅 | 四川大学 |
| 焦梦改 | 郑州大学 | 王颖 | 5 | 39 | 曹学强 | 武汉理工大学 |

---

### 演示 C：同论文合著间接关联挖掘

```cypher
MATCH (s1:Scholar)-[r1:PUBLISHED]->(p:Paper)<-[r2:PUBLISHED]-(s2:Scholar)
WHERE s1.scholar_id < s2.scholar_id
RETURN s1.display_name AS 专家1, s2.display_name AS 专家2,
       p.paper_id AS 论文ID, p.title AS 共同论文标题,
       r1.year AS 年份, r1.citations AS 被引数
ORDER BY r1.citations DESC
LIMIT 10;
```

**实测命中 7 组图内同论文合著关系**（摘录前 4 组）：
1. **Jón Atli Benediktsson ↔ Mingmin Chi**：《遥感中的多源和多时相数据融合：技术现状综合综述》（2019，被引 `482`）；
2. **周强 ↔ Qian Hongwu**：《尼曼-皮克病C1型（NPC1）介导的胆固醇转运与埃博拉病毒感染的结构解析》（2016，被引 `209`）；
3. **Shahid Zaman ↔ 黄磊**：《用于氧还原电催化的一维铂基纳米结构的合理设计与合成》（2022，被引 `111`）；
4. **杨凤林 ↔ 王栋**：《上流式非织造生物膜反应器中影响厌氧产酸预处理的多种因素》（2013，被引 `4`）。

---

## 四、MySQL 源数据逐字段核验（全 5 类关系 · 10 / 10 通过）

为满足 12 月 19 日里程碑“挑关系与 MySQL 源数据核对”的要求，脚本 [verify_with_mysql.py](file:///data1/shihaochen/gkstp/第三阶段/scripts/verify_with_mysql.py) 从全部 **5 类业务关系**中各抽样 2 条（共 **10 条真实关系**），按 Neo4j 关系属性中的 `source_t_id` 回查课程 MySQL `gkx` 源表，逐字段核对结果如下：

### 1. 核验总表（10 / 10 全部一致）

| # | 关系类型 | MySQL 源表 | `source_t_id` | Neo4j 关系记录 | MySQL 源表实时查询值 | 核验结论 |
| :---: | :--- | :--- | :--- | :--- | :--- | :---: |
| 1 | `COAUTHOR_WITH` | `dwd_scholar_coauthor` | `138668560` | 孙军(`31q2b465`)→刘刚(`2b59r165`), `id=92333524`, `co_paper_count=185` | `id=92333524`, `scholar_id=31q2b465`, `co_scholar_id=2b59r165`, `co_paper_count=185` | **一致 ✅** |
| 2 | `COAUTHOR_WITH` | `dwd_scholar_coauthor` | `157292220` | 刘雨溪(`73w6l136`)→邓积光(`65616a49`), `id=92820881`, `co_paper_count=182` | `id=92820881`, `scholar_id=73w6l136`, `co_scholar_id=65616a49`, `co_paper_count=182` | **一致 ✅** |
| 3 | `WORKED_AT` | `dwd_scholar_work_experience` | `14127730` | 陈军(`348e5669`)→南开大学, `id=1383`, 职位=`院长`, `2016.01~2019.07` | `id=1383`, `scholar_id=348e5669`, `org_name_zh=南开大学`, `position_zh=院长`, `2016.01~2019.07` | **一致 ✅** |
| 4 | `WORKED_AT` | `dwd_scholar_work_experience` | `16082890` | 黄维(`t22h749w`)→教育部柔性电子前沿科学中心, `id=3398148`, 职位=`首席科学家`, `2020.04~` | `id=3398148`, `scholar_id=t22h749w`, `org_name_zh=教育部柔性电子前沿科学中心`, `position_zh=首席科学家`, `2020.04` | **一致 ✅** |
| 5 | `STUDIED_AT` | `dwd_scholar_education_background` | `4351320` | 李伟(`8Oi8X1G5`)→中国科学技术大学, `id=2326`, 学位=`凝聚态物理学士`, `2003` | `id=2326`, `scholar_id=8Oi8X1G5`, `org_name_zh=中国科学技术大学`, `degree_zh=凝聚态物理学士`, `start_time=2003` | **一致 ✅** |
| 6 | `STUDIED_AT` | `dwd_scholar_education_background` | `5797740` | 刘天博(`813o815W`)→北京大学, `id=2565584`, 学位=`理学博士`, 专业=`理论物理`, `2010.09` | `id=2565584`, `scholar_id=813o815W`, `org_name_zh=北京大学`, `degree_zh=理学博士`, `major_zh=理论物理`, `start_time=2010.09` | **一致 ✅** |
| 7 | `PUBLISHED` | `dwd_scholar_paper_relation` | `23495940` | 封东来(`sw77z280`)→论文`10121026`, `id=59400705`, `year=2001`, `citations=1113` | `id=59400705`, `scholar_id=sw77z280`, `paper_id=10121026`, `year=2001`, `citations=1113` | **一致 ✅** |
| 8 | `PUBLISHED` | `dwd_scholar_paper_relation` | `191620` | 余刚(`535g9545`)→论文`15261935`, `id=1115965`, `year=2012`, `citations=680` | `id=1115965`, `scholar_id=535g9545`, `paper_id=15261935`, `year=2012`, `citations=680` | **一致 ✅** |
| 9 | `RESEARCHES_IN` | `dwd_scholar_research_direction` | `9797080` | 陈军(`348e5669`)→`Rechargeable Battery Materials`, `id=5529`, `field_index=1` | `id=5529`, `scholar_id=348e5669`, `fields` 首项=`Rechargeable Battery Materials` | **一致 ✅** |
| 10 | `RESEARCHES_IN` | `dwd_scholar_research_direction` | `9797080` | 陈军(`348e5669`)→`Incremental Sheet Forming`, `id=5529`, `field_index=7` | `id=5529`, `scholar_id=348e5669`, `fields` 第 7 项=`Incremental Sheet Forming` | **一致 ✅** |

---

### 2. 现场答辩实时核对演示示例（以 #3 `WORKED_AT` 与 #1 `COAUTHOR_WITH` 为例）

答辩现场可同步在 **Neo4j Browser**（`http://211.81.248.211:49474`）与 **MySQL 客户端**（`183.240.141.251:3318/gkx`）执行以下语句完成秒级交叉核验：

**（1）Neo4j 端 Cypher 查询**
```cypher
// 核验示例 1：陈军在南开大学的任职关系
MATCH (s:Scholar {scholar_id: '348e5669'})-[r:WORKED_AT {source_t_id: '14127730'}]->(o:Organization)
RETURN s.scholar_id, s.display_name, o.name_zh, r.record_id, r.source_t_id,
       r.position_zh, r.start_time, r.end_time, r.source_table;

// 核验示例 2：孙军与刘刚的论文合作关系
MATCH (s1:Scholar {scholar_id: '31q2b465'})-[r:COAUTHOR_WITH {source_t_id: '138668560'}]->(s2:Scholar)
RETURN s1.scholar_id, s1.display_name, s2.scholar_id, s2.display_name,
       r.record_id, r.source_t_id, r.co_paper_count, r.relation_weight;
```

**（2）MySQL `gkx` 端回查 SQL**
```sql
-- 核验示例 1：回查 dwd_scholar_work_experience
SELECT t_id, id, scholar_id, org_name_zh, position_zh, start_time, end_time
FROM dwd_scholar_work_experience
WHERE t_id = 14127730;

-- 核验示例 2：回查 dwd_scholar_coauthor
SELECT t_id, id, scholar_id, co_scholar_id, co_paper_count
FROM dwd_scholar_coauthor
WHERE t_id = 138668560;
```

两端查询结果在主键 `t_id/id`、学者 ID、机构名、职位、起止时间、合作论文数等字段上 **100% 精确一致**。
