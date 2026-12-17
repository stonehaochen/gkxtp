# -*- coding: utf-8 -*-
"""科技单节点间接关系前后端服务 — 配置

连接目标沿用第一阶段部署，不作任何改动：
  · Neo4j Bolt   : bolt://211.81.248.211:49687（容器 gkxtp2-phase3-neo4j-v2）
  · 前端 Web 端口: 49765（预案预留端口）
密码等敏感配置优先读环境变量 / 项目根目录 .env，代码内默认值仅作演示兜底。
"""

import os

# ---- 项目路径 ----
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 第三阶段/
IMPORT_DIR = os.path.join(BASE_DIR, "import")
VERIFICATION_JSON = os.path.join(IMPORT_DIR, "verification_report.json")


def _load_dotenv() -> None:
    """读取 第三阶段/.env（若存在），不覆盖已有环境变量。"""
    path = os.path.join(BASE_DIR, ".env")
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


_load_dotenv()

# ---- Neo4j 连接（沿用第一阶段实例，不改动） ----
NEO4J_URI = os.environ.get("NEO4J_URI_REMOTE", os.environ.get("NEO4J_URI", "bolt://211.81.248.211:49687"))
NEO4J_USER = os.environ.get("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.environ.get("NEO4J_PASSWORD", "Gkxtp@2026")
NEO4J_DATABASE = os.environ.get("NEO4J_DATABASE", "neo4j")

# ---- Web 服务 ----
WEB_HOST = os.environ.get("WEB_HOST", "0.0.0.0")
WEB_PORT = int(os.environ.get("WEB_PORT", "49765"))  # 预案预留前端端口，不改动

# ---- 登录（平台页面的入口） ----
# 登录账号：用户名 → 密码。代码里的默认值只是演示账号；正式部署前用环境变量 WEB_USERS 换掉，
# 格式 "用户名:密码,用户名:密码"
WEB_USERS = {}
for _item in os.environ.get("WEB_USERS", "admin:admin123").split(","):
    if ":" in _item:
        _name, _password = _item.split(":", 1)
        WEB_USERS[_name.strip()] = _password
# 登录状态（浏览器 session）的签名密钥：正式部署前用环境变量 SECRET_KEY 换成一串随机字符
SECRET_KEY = os.environ.get("SECRET_KEY", "gkxtp-webapp-demo-secret-key")

# ---- 3 跳集束搜索剪枝参数（不暴露给前端） ----
BEAM_PARAMS = {
    "beam_width": int(os.environ.get("BEAM_WIDTH", "25")),      # 第 1 跳保留的强直接节点数
    "hop2_per_node": int(os.environ.get("HOP2_PER_NODE", "30")),  # 第 2 跳每节点保留的强边数
    "max_paths": int(os.environ.get("MAX_PATHS", "4000")),      # 3 跳路径总数上限
}

# ---- 业务参数 ----
DEFAULT_TOP_K = 20
MAX_TOP_K = 100
REPRESENTATIVE_SCHOLARS = ["4384i7ov", "r3103060"]  # 王栋 / 翁维正（核验报告实测案例）
