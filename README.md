# 几人食光 (jiren-shiguang) — 智能菜单推荐、统筹跟做与买菜清单微信小程序

兼容 **iOS 与 Android** 双端的高粘性日常饮食生活微信小程序（个人独立开发高产研比全栈架构）。

## 📚 核心设计文档

* 📐 **[整体架构与双端兼容设计](./docs/ARCHITECTURE.md)**：前后端分层、iOS/Android 六大兼容避坑指南、跨平台生鲜比价合规破局方案、微信云托管潮汐弹性运维。
* 🗓️ **[分期迭代路线图与需求储备池](./docs/ROADMAP.md)**：一期 MVP 执行清单 + 二期（口味记忆与拍照实物抠图手账）+ 三期（BMR 热量精算与月度财务账本）+ 四期（CPS 联盟比价与家庭共享餐桌）。
* 🛠️ **[一期 MVP 工程实施计划](./docs/IMPLEMENTATION_PLAN.md)**：烹饪非线性算量公式、多目标排菜打分、多菜串并行统筹编排与 API 契约。

---

## 🚀 快速启动指南（Phase 1 MVP）

### 1. 启动后端 API 与验证测试 (`Python 3.12 + FastAPI`)

```bash
cd backend
pip install -e ".[dev]"

# 运行自动化单元测试（验证非线性算量、多参数排菜、多菜并行统筹、跨菜买菜合并）
pytest -v

# 启动本地开发 API 服务 (http://127.0.0.1:8000/docs 查看交互式 Swagger 文档)
uvicorn app.main:app --reload --port 8000
```

### 2. 开源菜谱清洗与私域菜谱导入管线 (`ETL`)

```bash
cd backend
# 校验并预览私域独家 YAML 菜谱导入
python scripts/etl_recipes.py --private app/data/private_recipe_template.yaml --dry-run

# 解析开源 HowToCook 风格精确克重 Markdown 菜谱
python scripts/etl_recipes.py --oss-md path/to/recipe.md --dry-run
```

### 3. 启动微信小程序前端 (`uni-app + Vue 3 + TypeScript`)

```bash
cd miniapp
npm install

# 一键从 FastAPI 自动生成 100% 类型安全的 TypeScript 接口定义
npm run gen:api

# 编译微信小程序端（使用微信开发者工具导入 miniapp/dist/dev/mp-weixin）
npm run dev:mp-weixin
```

### 4. 本地容器化全栈拉起 (`PostgreSQL 16 pgvector + Redis 7 + FastAPI`)

```bash
docker compose up --build
```
