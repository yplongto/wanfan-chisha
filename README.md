# 几人食光 (`jiren-shiguang`)

面向个人、情侣与小家庭的 **「几人食智能排菜 + 多菜统筹跟做 + 买菜比价清单 + 食光手账与健康记账」** 微信小程序（兼容 iOS & Android 双端）。

---

## 🗂️ 仓库全量分类目录导航

```text
jiren-shiguang/
├── docs/                                         # 📚 设计文档与交互原型中心（按四大模块分类）
│   ├── README.md                                 # 文档中心总索引
│   ├── 01-product/                               # 📦 产品需求、命名定位与四期路线图
│   │   ├── PRD_AND_BRAINSTORM.md                 # 十大核心需求拆解、发散拓展、难度评估与命名释义
│   │   └── ROADMAP.md                            # Phase 1 (MVP) ~ Phase 4 完整迭代路线图与待办清单
│   ├── 02-architecture/                          # 🏗️ 系统架构、双端兼容合规与运维部署
│   │   ├── SYSTEM_ARCHITECTURE.md                # Python FastAPI + uni-app 全栈架构、ETL管线与ER模型
│   │   ├── CROSS_PLATFORM_AND_COMPLIANCE.md      # iOS/Android 兼容避坑、生鲜比价壁垒与合规授权接力方案
│   │   └── DEVOPS_AND_CLOUDRUN.md                # 潮汐流量特征、微信云托管部署与 AI 成本熔断策略
│   ├── 03-engineering/                           # 🛠️ 工程实施与数学/接口契约
│   │   └── PHASE1_IMPLEMENTATION_PLAN.md         # 非线性算量公式、排菜打分、并行统筹编排与 API 清单
│   └── 04-prototypes/                            # 🎨 可交互界面原型
│       └── mvp_preview.html                      # 一期 MVP 高保真交互原型（浏览器双击即可离线运行体验）
│
├── backend/                                      # ⚙️ 后端服务与菜谱清洗管线 (Python 3.12 + FastAPI)
│   ├── app/
│   │   ├── api/v1.py                             # RESTful API 路由层
│   │   ├── models/schemas.py                     # 核心领域 Pydantic 模型
│   │   ├── services/                             # 四大核心引擎 (scaling / recommender / timeline / grocery)
│   │   └── data/                                 # 结构化种子菜谱库与私域菜谱 YAML 录入模板
│   ├── scripts/etl_recipes.py                    # 开源 HowToCook Markdown 与私域 YAML 清洗入库工具
│   ├── tests/test_mvp_flow.py                    # 端到端自动化单元测试套件
│   └── Dockerfile                                # 微信云托管 (WeChat CloudRun) 生产容器镜像配置
│
├── miniapp/                                      # 📱 微信小程序跨端客户端 (uni-app + Vue 3 + TypeScript)
│   └── src/
│       ├── pages/                                # 一期核心三主包 Tab (排菜 index / 统筹 cooking / 清单 grocery)
│       ├── subpackages/                          # 二期手账 (journal) 与三期热量账本 (analytics) 异步分包目录
│       ├── stores/mealPlan.ts                    # Pinia 全局状态机
│       └── utils/                                # 双端兼容、防息屏与合规买菜授权接力封装 (platform / request)
│
└── docker-compose.yml                            # 🐳 本地一键拉起 PostgreSQL 16 (pgvector) + Redis 7 + FastAPI
```

---

## 🚀 快速体验与本地开发指南

### 1. 直接体验可交互 UI 原型
无需安装任何依赖，直接在浏览器中打开 **[docs/04-prototypes/mvp_preview.html](./docs/04-prototypes/mvp_preview.html)**，即可交互测试 1~8 人食非线性调料缩放、单菜换一换、多菜并行计时器及小象/叮咚/盒马剪贴板接力唤起流程。

### 2. 启动后端 API 与单元测试 (`Python 3.12 + FastAPI`)

```bash
cd backend
pip install -e ".[dev]"

# 运行端到端单元测试
pytest -v

# 启动本地 API 服务 (访问 http://127.0.0.1:8000/docs 查看交互式接口文档)
uvicorn app.main:app --reload --port 8000
```

### 3. 运行开源与私域菜谱清洗工具 (`ETL`)

```bash
cd backend
# 校验私域独家 YAML 菜谱模板
python scripts/etl_recipes.py --private app/data/private_recipe_template.yaml --dry-run

# 转换开源 HowToCook 风格精确克重 Markdown 菜谱
python scripts/etl_recipes.py --oss-md path/to/recipe.md --dry-run
```

### 4. 编译微信小程序前端 (`uni-app + Vue 3 + TypeScript`)

```bash
cd miniapp
npm install

# 从本地启动的 FastAPI 自动生成全类型安全的 TypeScript 接口定义
npm run gen:api

# 编译微信小程序（使用微信开发者工具导入 miniapp/dist/dev/mp-weixin）
npm run dev:mp-weixin
```
