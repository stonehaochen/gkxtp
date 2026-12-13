# gkxtp — 2026 智谱深圳第二实习组知识图谱项目

> **小组成员（第二组）**：徐陶慧、徐莹莹、石浩辰  
> **所选业务方向**：（2）科技单节点间接关系

---

## 目录结构

```text
.
├── 第一阶段/
│   ├── 第一阶段介绍.md
│   ├── 第一阶段部署指南.md
│   └── docker-gkxtp/
│       ├── docker-compose.yml
│       ├── log.txt			    # docker compose 实验运行日志
│       └── ps.txt			    # 容器进程记录
├── 第二阶段/
│   ├── 第二阶段业务Schema与Neo4j部署文档.md   # 业务分析、Schema 设计、部署与 Cypher 核验指南
│   └── neo4j-demo/
│       ├── docker-compose.yml                # Neo4j 5.26 一键启动编排
│       ├── .env.example                      # 环境变量模板
│       ├── extract_data.py                   # 从 MySQL gkx 库抽取高完整度闭合子集
│       ├── import_graph.py                   # 导入 Neo4j + Cypher 查询 + MySQL 核对
│       ├── webapp/                           # 蓝白主题前端可视化（Flask + ECharts）
│       │   ├── app.py                        # 图谱查询 REST API + 静态页面托管
│       │   ├── requirements.txt
│       │   └── static/                       # index.html / css / js / 本地 echarts
│       └── import/                           # 已抽取好的 CSV（265 专家 / 71 机构 / 335 关系）
└── 第三阶段/                                  # 预留（真实业务全量图谱构建）
```

---

## 快速启动（第二阶段 Neo4j 小图谱 Demo）

完整说明与 Schema 设计请查看：[第二阶段/第二阶段业务Schema与Neo4j部署文档.md](第二阶段/第二阶段业务Schema与Neo4j部署文档.md)

前端可视化页面的改动清单与快速使用指南：[第二阶段/前端页面改动说明与快速使用指南.md](第二阶段/前端页面改动说明与快速使用指南.md)

```bash
# 1. 进入第二阶段 Neo4j Demo 目录并启动数据库
cd 第二阶段/neo4j-demo
docker compose up -d

# 2. 直接使用仓库自带的高完整度 CSV 导入图谱（无需配置 MySQL 密码）
uv run --with neo4j --with pymysql python3 import_graph.py

# 3. 浏览器打开 Neo4j Browser 查看图谱
#    地址: http://localhost:7473
#    账号: neo4j
#    密码: Gkxtp@2026

# 4. 启动蓝白主题前端可视化页面（推荐）
pip3 install --user --break-system-packages -r webapp/requirements.txt   # 首次运行安装依赖
python3 webapp/app.py
#    浏览器打开: http://localhost:8765
```

如需连接课程 MySQL 源库重新抽数或执行源库回查核对：

```bash
cp .env.example .env
# 在 .env 中填入 GKX_MYSQL_PASSWORD 后执行：
uv run --with pymysql python3 extract_data.py
uv run --with neo4j --with pymysql python3 import_graph.py
```
