# 几人食光 (`jiren-shiguang`) V1.0

> 面向独居青年、情侣与小家庭的 **「AI 灵感点菜 + 确定性非线性排菜 + 多菜并行统筹跟做 + 冰箱抵扣比价买菜 + 食光省钱手账」** 全栈解决方案（兼容 iOS / Android 微信小程序与 Web H5 实时预览）。

---

## ✨ V1.0 核心能力速览

- **🧠 快智双引擎与多号池容灾架构**：**智引擎**支持 **`AGY 号池 (agy_pool)` + `Codex 号池 (codex_pool)` + 主流商业云 API（DeepSeek / 通义千问 / 豆包 / GLM / Kimi）+ 本地 Ollama + `smart_fallback` 语义兜底** 多级优先级路由（`429/5xx` 自动触发 `60s` 熔断冷却切换），并按 `fast_intent`（极速点菜/救急问答）、`structured_gen`（冰箱创编/菜谱清洗）与 `vision_multimodal`（拍菜估热量/冰箱与小票识别）分级调度；**快引擎**负责毫秒级非线性调料缩放、多约束打分与拓扑编排。
- **🍱 五大一键食光场景预设**：内置双人快手晚餐、打工人次日带饭便当（自动过滤易黄变与亚硝酸盐风险绿叶菜 `lunchbox_friendly`）、暖胃轻养、周末家宴（5 人以上自动触发 32cm 炒锅分锅预警 `wok_warning`）与高蛋白轻食。
- **🧊 冰箱库存排菜加权与买菜清单双端联动**：优先消耗冰箱现有食材，合并买菜清单自动标记免买并实时核算 `saved_by_fridge_amount`（清冰箱省钱金额），同步输出 **小象超市 / 叮咚买菜 / 盒马鲜生** 起送凑单比价与剪贴板授权接力。
- **⏱️ 多菜并行拓扑时间轴 & 省钱手账**：自动前置腌制、挂起煲蒸长任务并穿插爆炒，支持厨房屏幕常亮跟做与累计对比外卖省钱打卡 (`estimated_takeout_saved`)。

---

## 🗂️ 仓库全景目录导航

```text
jiren-shiguang/
├── docs/                                    # 📚 零冗余核心架构与产品文档中心
│   ├── 01-PRODUCT-AND-ROADMAP.md            # 品牌定位、V1 五大亮点、十大需求映射矩阵与 Phase 1~4 路线图
│   ├── 02-ARCHITECTURE-AND-LLM.md           # 极简高内聚架构、多号池分级智引擎网关、双端兼容与生鲜合规方案
│   └── 03-DEVOPS-AND-MONITORING.md          # 本地运行、Docker/微信云托管潮汐扩缩容、CI 与持续监控指南
│
├── backend/                                 # ⚙️ 后端核心服务与菜谱清洗管线 (Python 3.12 + FastAPI + SQLite WAL)
│   ├── app/
│   │   ├── schemas.py                       # 全链路 Pydantic v2 强类型领域与网关契约
│   │   ├── store.py                         # SQLite 持久化层 (偏好 / 打卡 / 私域菜谱 / LLM 缓存)
│   │   ├── engine.py                        # 快引擎 (非线性算量 / 场景排菜 / 并行时间轴 / 买菜抵扣比价)
│   │   ├── llm.py                           # 智引擎 (AGY/Codex多号池故障转移 + 缓存 + 无 Key 本地兜底)
│   │   ├── main.py                          # FastAPI 路由、微信云托管身份中间件、运行时指标与 Web 托管
│   │   ├── static/                          # 零构建内嵌 Web H5 交互预览工作台 (GET /)
│   │   └── data/                            # 20 道精校开源/私房种子菜谱库与私域 YAML 模板
│   ├── scripts/etl_recipes.py               # HowToCook Markdown 与私域 YAML 菜谱强校验入库工具
│   └── tests/                               # 单元与全接口契约自动化测试套件
│
├── miniapp/                                 # 📱 微信小程序跨端客户端 (uni-app + Vue 3 + Pinia + TypeScript)
│   └── src/
│       ├── pages/                           # 四大主包 Tab (index 排菜 / cooking 跟做 / grocery 清单 / profile 手账)
│       ├── stores/                          # 单一 Pinia 全局状态源
│       └── utils/                           # iOS/Android 兼容、防息屏常亮与生鲜三平台剪贴板接力工具
│
├── deploy/                                  # 🐳 生产级容器化与云托管部署配置
│   ├── Dockerfile                           # Python 3.12-slim 生产镜像 (内置 /health 探针与 /app/data 卷)
│   ├── docker-compose.yml                   # 一键编排 API 服务、持久化卷与可选 Nginx 防刷网关
│   ├── cloudrun.json                        # 微信云托管早晚潮汐弹性扩缩容与双号池容灾配置
│   └── nginx.conf                           # 反向代理、Gzip 压缩与 /api/v1/ai/ 限流防刷规则
│
├── scripts/
│   └── verify_e2e_and_monitor.py            # 🔍 8 大业务场景端到端验收 + 持续健康指标巡检脚本
└── .github/workflows/ci.yml                 # 🤖 GitHub Actions 三阶段自动化验证流水线
```

---

## 🚀 快速启动指南

### 1. 配置环境变量与多号池大模型网关（可选，无 Key 开箱即用）

```bash
cp .env.example .env
```

编辑 `.env` 即可配置 **`AGY 号池 + Codex 号池 + 商业云 API` 自动故障转移链**（**全部留空 Key 时自动启用 `smart_fallback` 本地语义兜底引擎，所有功能零中断可用**）：

```ini
LLM_FAILOVER_CHAIN=agy_pool,codex_pool,deepseek,smart_fallback

# 主力号池 1：AGY 号池 (极速意图 fast_intent & 视觉多模态 vision_multimodal)
AGY_POOL_BASE_URL=http://127.0.0.1:8317/v1
AGY_POOL_API_KEY=sk-your-agy-pool-key
AGY_POOL_MODEL=gemini-2.5-flash

# 主力号池 2：Codex 号池 (强 JSON 结构化生成 structured_gen & 逻辑推理)
CODEX_POOL_BASE_URL=http://127.0.0.1:8318/v1
CODEX_POOL_API_KEY=sk-your-codex-pool-key
CODEX_POOL_MODEL=codex-mini-latest

# 商业云兜底通道：DeepSeek / 阿里云百炼通义千问 / 火山方舟豆包 / 本地 Ollama
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_API_KEY=sk-your-deepseek-key
LLM_FAST_MODEL=deepseek-chat
```

### 2. 本地一键启动后端与 Web 交互预览台

```bash
cd backend
pip install -e ".[dev]"
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

- 打开浏览器访问 **`http://127.0.0.1:8000/`** 即可直接交互体验完整排菜、AI 灵感主厨、统筹跟做、买菜比价与食光手账；
- 访问 **`http://127.0.0.1:8000/docs`** 查看 Swagger OpenAPI 文档。

### 3. 启动微信小程序前端 (`uni-app + Vue 3`)

```bash
cd miniapp
npm install
npm run dev:mp-weixin
# 使用微信开发者工具导入 miniapp/dist/dev/mp-weixin 目录即可真机预览 (iOS & Android)
```

### 4. Docker Compose 一键容器化部署

```bash
# 启动 API 容器与 SQLite 持久化数据卷
docker compose -f deploy/docker-compose.yml up -d --build

# 如需同时启用 Nginx 防刷限流网关 (--profile gateway)
GATEWAY_PORT=8080 docker compose -f deploy/docker-compose.yml --profile gateway up -d --build
```

---

## 🧪 全链路验证与监控巡检命令

```bash
# 1. 后端单元测试与私域 YAML 菜谱 ETL 强校验
cd backend && pytest -v
python scripts/etl_recipes.py --private app/data/private_recipe_template.yaml --dry-run

# 2. 小程序前端 TypeScript 严格类型检查
cd ../miniapp && npm run type-check

# 3. 端到端 8 大核心业务场景验收 + 可观测性零错误断言 (需后端运行在 8000 端口)
cd .. && python3 scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000

# 4. 线上持续健康与 LLM 网关指标巡检守护 (例如持续监控 60 秒)
python3 scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000 --watch-seconds 60
```

---

## 📖 延伸阅读

1. [01 · 产品定位、V1 设计亮点与四期演进路线图](./docs/01-PRODUCT-AND-ROADMAP.md)
2. [02 · 极简高内聚架构、双引擎网关与跨端合规设计](./docs/02-ARCHITECTURE-AND-LLM.md)
3. [03 · 部署运维、潮汐扩缩容与端到端监控指南](./docs/03-DEVOPS-AND-MONITORING.md)
