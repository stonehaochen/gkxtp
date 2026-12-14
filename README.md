# gkxtp — 2026 智谱深圳第二实习组知识图谱项目

> **小组成员（第二组）**：**石浩辰（组长）**、徐陶慧、徐莹莹  
> **所选业务方向**：（2）科技单节点间接关系

---

## 线上服务入口（`keg211` · 校园网直连）

| 阶段 | 服务 | 访问地址 | 账号 / 说明 |
| :--- | :--- | :--- | :--- |
| **第三阶段（最新·真实业务图谱）** | **Web 可视化与单节点间接关系系统** | http://211.81.248.211:48765 | 4 类实体（4,472）/ 5 类关系（5,286），含 6 类间接路径强度评分、Cypher 控制台与 MySQL 10/10 核验报告 |
| **第三阶段（最新·真实业务图谱）** | **Neo4j 5.26 Browser** | http://211.81.248.211:47474 | Bolt：`bolt://211.81.248.211:47687`<br/>账号：`neo4j` / 密码：`Gkxtp@2026` |
| **第二阶段（小图谱 Demo）** | Web 展示页 | http://211.81.248.211:8765 | 2 类实体（265 专家 / 71 机构）/ 1 类关系（335） |
| **第二阶段（小图谱 Demo）** | Neo4j Browser | http://211.81.248.211:7473 | Bolt：`bolt://211.81.248.211:7688` |

---

## 目录结构

```text
.
├── 第一阶段/
│   ├── 第一阶段介绍.md
│   ├── 第一阶段部署指南.md
│   └── docker-demo/
│       └── docker-compose.yml
├── 第二阶段/
│   ├── 第二阶段业务Schema与Neo4j部署文档.md     # 第二阶段业务分析、小图谱 Schema 与部署指南
│   ├── 第二阶段后端数据处理与前端搭建流程.md    # 第二阶段后端数据处理与前端搭建完整流程
│   ├── 前端页面改动说明与快速使用指南.md        # 第二阶段前端可视化页面的改动清单与使用指南
│   ├── demo展示.md                              # 第二阶段演示查询与截图
│   ├── 系统架构与部署变更记录.md                # 第二阶段 keg211 架构与端口记录
│   └── neo4j-demo/                              # 第二阶段 2 实体 1 关系小图谱源码与 CSV
│       ├── docker-compose.yml
│       ├── .env.example
│       ├── extract_data.py
│       ├── import_graph.py
│       ├── webapp/                              # 蓝白主题前端可视化（Flask + ECharts）
│       └── import/                              # 265 专家 / 71 机构 / 335 关系
└── 第三阶段/                                    # 第三阶段真实业务图谱（4 实体 + 5 关系，部署于 keg211）
    ├── README.md                                # 第三阶段入口汇总与复现指南
    ├── 第三阶段业务Schema与字段映射规则.md       # 完整 Schema、逐字段映射规则、分工与未解决问题
    ├── 第三阶段Cypher查询与MySQL核验报告.md      # Cypher 演示查询 + 全 5 类关系 10/10 MySQL 源库核验
    ├── docker-compose.yml                       # Neo4j 5.26 (47474/47687) + Flask/Gunicorn WebApp (48765)
    ├── .env.example                             # 环境变量模板（不含真实密码）
    ├── scripts/
    │   ├── extract_business_graph.py            # MySQL 11 表真实业务图谱抽取脚本
    │   ├── import_business_graph.py             # Neo4j 5.26 批量导入与约束索引脚本
    │   └── verify_with_mysql.py                 # Cypher 演示 + MySQL 逐字段自动核验脚本
    ├── import/                                  # 清洗后的真实业务 CSV（9 个数据文件 + 抽数/核验报告）
    └── webapp/                                  # 第三阶段多关系图谱 Web 可视化系统（Flask + Gunicorn + ECharts）
```

---

## 快速启动（第三阶段 · 真实业务图谱）

完整 Schema、字段映射规则与核验明细请查看：
- [第三阶段/第三阶段业务Schema与字段映射规则.md](第三阶段/第三阶段业务Schema与字段映射规则.md)
- [第三阶段/第三阶段Cypher查询与MySQL核验报告.md](第三阶段/第三阶段Cypher查询与MySQL核验报告.md)

```bash
cd 第三阶段

# 1. 构建 Web 应用镜像并启动 Neo4j + WebApp（默认端口 47474 / 47687 / 48765）
DOCKER_BUILDKIT=0 docker build --network=host -t gkxtp2-phase3-webapp ./webapp
docker compose up -d --no-build

# 2. 使用仓库已清洗好的真实业务 CSV 导入 Neo4j
NEO4J_URI=bolt://localhost:47687 uv run --with neo4j python3 scripts/import_business_graph.py

# 3. 如需重新连接课程 MySQL 源库抽数或执行源库回查核验：
cp .env.example .env
# 在 .env 中填入 GKX_MYSQL_PASSWORD 后执行：
uv run --with pymysql python3 scripts/extract_business_graph.py
NEO4J_URI=bolt://localhost:47687 uv run --with neo4j --with pymysql python3 scripts/verify_with_mysql.py
```

---

## 快速启动（第二阶段 · 小图谱 Demo）

- 完整说明与 Schema 设计：[第二阶段/第二阶段业务Schema与Neo4j部署文档.md](第二阶段/第二阶段业务Schema与Neo4j部署文档.md)
- 前端可视化改动说明与使用指南：[第二阶段/前端页面改动说明与快速使用指南.md](第二阶段/前端页面改动说明与快速使用指南.md)
- 后端数据处理与前端搭建流程：[第二阶段/第二阶段后端数据处理与前端搭建流程.md](第二阶段/第二阶段后端数据处理与前端搭建流程.md)
