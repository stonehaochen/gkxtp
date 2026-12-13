# 第二阶段：Neo4j 小图谱 Demo 演示说明

> **所选业务方向**：（2）科技单节点间接关系  
> **Demo 结构**：两类实体 `Scholar`（265） + `Organization`（71），一类关系 `WORKED_AT`（335）

---

## 一、在线访问方式（校园网直连）

- **Web 前端可视化系统（推荐）**：http://211.81.248.211:8765 （无需登录）
- **Neo4j Browser（数据库控制台）**：http://211.81.248.211:7473
  - **Connect URL**：下拉选择 `bolt://`，地址填 `211.81.248.211:7688`
  - **Username**：`neo4j`
  - **Password**：`Gkxtp@2026`

> 端口变更详情与前后端架构说明见：[系统架构与部署变更记录.md](./系统架构与部署变更记录.md)

---

## 二、常用演示 Cypher 命令

### 1. 查看图谱规模
```cypher
MATCH (s:Scholar) WITH count(s) AS 专家数
MATCH (o:Organization) WITH 专家数, count(o) AS 机构数
MATCH ()-[r:WORKED_AT]->()
RETURN 专家数, 机构数, count(r) AS 任职关系数;
```

### 2. 查询两类实体之间的关系（带 MySQL 源记录 ID，用于核对）
```cypher
MATCH (s:Scholar)-[r:WORKED_AT]->(o:Organization)
WHERE r.source_table = 'dwd_scholar_work_experience'
RETURN s.scholar_id, s.name_en, r.position_zh, r.start_time, o.name_zh, r.record_id
ORDER BY s.h_index DESC
LIMIT 10;
```

### 3. 可视化展示清华大学专家任职关系网络
```cypher
MATCH p = (s:Scholar)-[r:WORKED_AT]->(o:Organization {name_zh: '清华大学'})
RETURN p LIMIT 25;
```

### 4. 单节点多跳间接关系（通过跨机构专家桥接的 4 跳路径）
```cypher
MATCH p = (s1:Scholar {scholar_id: '535g9545'})-[:WORKED_AT]->(o1:Organization)<-[:WORKED_AT]-(bridge:Scholar)-[:WORKED_AT]->(o2:Organization)<-[:WORKED_AT]-(s2:Scholar)
WHERE s1 <> bridge AND bridge <> s2 AND s1 <> s2 AND o1 <> o2
RETURN p LIMIT 10;
```

---

## 三、运行效果截图

执行上述查询后，Neo4j Browser 可视化图谱效果如下（中央为 `Organization` 节点“清华大学”，周围 25 个 `Scholar` 节点通过 `WORKED_AT` 关系关联）：

![Neo4j 小图谱演示效果](./images/neo4j-demo-tsinghua.jpg)
