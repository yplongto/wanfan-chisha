# 「几人食光」一期 MVP 工程实施计划（Implementation Plan）

## 1. 一期 MVP 交付边界与核心目标

围绕个人独立开发高产研比原则，首期聚焦跑通 **「开源/私域菜谱清洗入库 -> 几人食多维参数智能排菜 -> 多菜统筹防息屏跟做 -> 智能合并去重买菜清单 & 合规授权接力跳转」** 端到端闭环。

* **技术栈锁定**：
  * **后端与数据管线**：`Python 3.12` + `FastAPI` + `Pydantic v2 / SQLModel` + `PostgreSQL 16 (pgvector)` + `Redis 7 (ARQ)`
  * **跨端小程序前端**：`uni-app (Vue 3 + TypeScript + Pinia + Vite)` + `openapi-typescript` 自动类型同步
  * **部署目标**：本地 `Docker Compose` 一键联调，生产对接 **微信云托管（WeChat CloudRun）**

---

## 2. 仓库目录结构规划

```text
jiren-shiguang/
├── docs/
│   ├── ARCHITECTURE.md           # 整体系统架构、双端兼容与合规设计
│   ├── ROADMAP.md                # Phase 1 (MVP) ~ Phase 4 完整需求储备池
│   └── IMPLEMENTATION_PLAN.md    # 一期 MVP 工程实施计划与接口契约
├── backend/                      # FastAPI 后端服务与菜谱 ETL 管线
│   ├── app/
│   │   ├── main.py               # 应用入口、微信云托管 openid 注入识别
│   │   ├── config.py             # 环境与城市物价默认系数配置
│   │   ├── models/schemas.py     # 核心领域模型 (Recipe, MealPlan, Timeline, GroceryList)
│   │   ├── services/
│   │   │   ├── scaling.py        # 几人食非线性算量引擎 (linear / step / log)
│   │   │   ├── recommender.py    # 多目标加权排菜与同类型“换一换”服务
│   │   │   ├── timeline.py       # 多菜备菜合并与串并行烹饪时间轴编排引擎
│   │   │   └── grocery.py        # 同名食材合并、常备调料折叠与合规平台跳转生成
│   │   ├── data/                 # 精选结构化种子菜谱与私域录入 YAML 模板
│   │   └── api/v1.py             # REST API 路由与 OpenAPI 导出
│   ├── scripts/etl_recipes.py    # HowToCook/CookLikeHOC 开源 Markdown 与私域 YAML 清洗脚本
│   ├── tests/test_mvp_flow.py    # 核心算法与接口端到端自动化测试
│   ├── pyproject.toml
│   └── Dockerfile                # 微信云托管生产容器配置
├── miniapp/                      # uni-app (Vue 3 + TS) 微信小程序客户端
│   ├── src/
│   │   ├── manifest.json         # 小程序权限声明 (地理位置 scope.userLocation)
│   │   ├── pages.json            # 核心三 Tab 主包 + 二/三期预留异步分包配置
│   │   ├── utils/
│   │   │   ├── platform.ts       # iOS/Android 安全区、防息屏、合规剪贴板接力跳转封装
│   │   │   └── request.ts        # 本地开发 HTTP / 云托管 callContainer 自适应封装
│   │   ├── stores/mealPlan.ts    # Pinia 全局排菜与采购清单状态机
│   │   └── pages/
│   │       ├── index/index.vue   # 智能排菜页 (人数/荤素比/复杂度/预算/换一换)
│   │       ├── cooking/index.vue # 统筹跟做页 (合并备菜/串并行时间轴/常亮大字卡片)
│   │       └── grocery/index.vue # 买菜清单页 (合并克重/常备剔除/小象叮咚盒马接力唤起)
│   └── package.json              # 含 gen:api 自动同步后端 OpenAPI 类型脚本
└── docker-compose.yml            # 本地开发基础设施编排
```

---

## 3. 核心算法与模块设计细则

### 3.1 几人食非线性算量公式（`services/scaling.py`）
设菜谱基准人数为 $B$（默认 $B=2$ 人食），目标用餐人数为 $N \in [1, 8]$，比例因子 $r = N / B$：
1. **主料（`linear`：肉禽水产、主要蔬菜）**：$\text{amount}' = \text{round}(\text{amount} \times r^{0.92})$（多人同桌多道菜时单菜主料边际微降，避免剩菜浪费）。
2. **辅料（`step`：葱姜蒜、干辣椒、香菜）**：按阶梯函数分段（$1\sim2$ 人 $\times 1.0$，$3\sim4$ 人 $\times 1.5$，$5\sim6$ 人 $\times 2.0$，$7\sim8$ 人 $\times 2.5$）。
3. **调味料与底油（`log`：盐、生抽、蚝油、白糖、食用油）**：$\text{amount}' = \text{round}(\text{amount} \times (1 + 0.65 \ln(r)), 1)$（当 $r \ge 1$ 时对数增长；当 $N=1$ 时保底 $\times 0.65$），防止 4 人食变成双倍死咸。
4. **分锅预警**：当 $N \ge 5$ 且菜品包含 `active_fry` 猛火快炒步骤时，自动注入烹饪提示：`“当前为 N 人份量，建议家用炒锅分两锅翻炒以防出水影响锅气”`。

### 3.2 多参数智能排菜策略（`services/recommender.py`）
* **人数菜品配比模板**：
  * `1人食`：1 荤（或半荤半素一锅端）+ 1 快手素菜
  * `2人食`：1 荤 + 1 素 + 1 可选快手汤
  * `3~4人食`：2 荤 + 1~2 素 + 1 汤（支持按用户设定的 `meat_ratio` 荤素偏重动态微调荤素槽位数）
  * `5~8人食`：3~4 荤 + 2~3 素 + 1 汤
* **综合打分函数**：
  $$\text{Score}(d) = w_{\text{taste}} \cdot S_{\text{taste}}(d) + w_{\text{ease}} \cdot S_{\text{complexity\_match}}(d) + w_{\text{budget}} \cdot S_{\text{budget}}(d) + w_{\text{pref}} \cdot S_{\text{user\_pref}}(d) + B_{\text{private}}(d)$$
  其中私域独家菜谱 `source_type == 'private'` 默认享有额外加权激励 $B_{\text{private}}$。

### 3.3 多菜并行统筹步骤编排（`services/timeline.py`）
将单餐选中的 $K$ 道菜拆解为三阶段流水线，最大化压缩厨房总耗时：
1. **阶段一：集中备菜池（Merged Prep）**：合并所有菜品的切配、洗菜、腌制动作（腌制类置顶最先做，利用后续切菜时间自然入味）。
2. **阶段二：后台并行炖煮/蒸制（Parallel Background Cook）**：提取电饭煲、砂锅煲汤、上锅清蒸等不占用主炒锅的步骤先行启动计时。
3. **阶段三：主灶串行快炒（Sequential Active Wok）**：遵循 **“先炒清淡素菜（免洗锅或简单冲锅） -> 再炒浓油赤酱重口荤菜”** 顺序依次出锅，确保所有菜上桌时均保持热腾腾状态。

### 3.4 合规买菜清单与平台接力协议（`services/grocery.py`）
* 按 `ingredient_id` 跨菜累加缩放后的采购克重，标记 `is_pantry_staple`（油盐酱醋葱姜蒜淀粉等常备品默认可一键剔除）。
* 结合用户授权定位所得城市物价系数 `city_price_factor`（如一线城市 `1.15`，新一线 `1.0`，二三线 `0.88`）输出预估采购区间与快手菜替代提示。
* 返回各大平台合规跳转元数据（叮咚买菜小程序、美团小象超市小程序 `appId` + 搜索关键词剪贴板负载；盒马 App Scheme / 淘系口令接力提示）。

---

## 4. 一期实施里程碑步骤

1. **Step 1（数据与清洗层）**：完成标准菜谱 Schema、精选种子菜谱库（覆盖荤菜、半荤半素、素菜、汤羹及快手菜）与 `etl_recipes.py` 开源/私域转换工具。
2. **Step 2（核心引擎与 API 层）**：实现 `scaling`、`recommender`、`timeline`、`grocery` 四大核心服务及 FastAPI `/api/v1/*` 接口，编写 `pytest` 单元测试全覆盖。
3. **Step 3（跨端小程序层）**：搭建 `uni-app` 三大主包页面、双端导航/安全区/防息屏工具类、合规授权（定位+剪贴板）买菜平台唤起交互与 OpenAPI 类型生成脚本。
4. **Step 4（容器化与联调验证）**：提供 `Dockerfile`、`docker-compose.yml` 与完整联调测试验证。
