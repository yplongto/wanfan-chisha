# 02 · 极简高内聚架构、双引擎网关与跨端合规设计

> 本文档阐述「晚饭吃啥 (`wanfan-chisha`)」V1.0 的前后端高内聚收敛架构、**「快引擎 + 智引擎」双引擎协同机制**、多厂商大模型网关容灾设计，以及 iOS/Android 微信小程序兼容与生鲜三平台合规接力方案。

---

## 1. 极简高内聚系统全景架构

为兼顾单人敏捷维护与生产级稳定性，V1.0 摒弃冗余的多层样板抽象，前后端均采用职责正交的高内聚组织：

- **后端收敛为 5 个核心模块 (`backend/app/`)**：
  1. `schemas.py`：全链路唯一契约源（Pydantic v2 强校验模型，覆盖排菜、时间轴、买菜清单、打卡、大模型网关与运行时指标）。
  2. `store.py`：SQLite 持久化存储层（种子/私域菜谱合并加载、OpenID 级用户偏好、做菜手账打卡、LLM 响应持久化缓存）。
  3. `engine.py`：**快引擎**（非线性算量缩放、场景与冰箱加权排菜打分、多菜并行拓扑时间轴编排、买菜清单抵扣与三平台运费测算）。
  4. `llm.py`：**智引擎**（OpenAI 协议兼容多厂商调度网关、SQLite 语义缓存、超时熔断与无 Key 本地中文语义兜底引擎）。
  5. `main.py`：FastAPI 应用入口（微信云托管 `x-wx-openid` 免鉴权中间件、请求延迟/错误率指标采集、RESTful v1 路由及 `/` Web H5 交互预览托管）。
- **前端收敛为 4 Tab + 单一状态源 (`miniapp/src/`)**：
  - 基于 `uni-app + Vue 3 + TypeScript` 构建四大核心页（灵感排菜 `index` / 统筹跟做 `cooking` / 买菜清单 `grocery` / 美食手账与设置 `profile`），由单一 Pinia Store 统一驱动状态同步，主包体积严格控制在 `< 1.5MB`。

```mermaid
flowchart TB
    subgraph Clients["📱 多端接入层"]
        MP["微信小程序 (iOS & Android)<br/>uni-app + Vue 3 + Pinia 4-Tab"]
        H5["Web H5 实时交互预览台<br/>GET / (零构建内嵌页)"]
    end

    subgraph Gateway["🛡️ 边缘接入与网关层"]
        CR["微信云托管 CloudRun / Nginx<br/>x-wx-openid 注入 · Gzip · AI 防刷限流"]
    end

    subgraph Backend["⚙️ FastAPI 核心服务层 (backend/app)"]
        MAIN["main.py<br/>身份中间件 · 路由分发 · RuntimeMetrics"]
        FAST["⚡ 快引擎 engine.py<br/>非线性算量 · 场景排菜 · 拓扑统筹 · 清单比价"]
        SMART["🧠 智引擎 llm.py<br/>多厂商 LLM 网关 · SQLite 缓存 · 本地语义兜底"]
        STORE["💾 持久化层 store.py<br/>SQLite (偏好 / 打卡 / 私域菜谱 / LLM Cache)"]
    end

    subgraph External["🌐 多号池与外部生态层"]
        LLMS["多号池 OpenAI 兼容集群<br/>AGY号池 · Codex号池 · DeepSeek/通义/豆包/GLM/Kimi/Ollama"]
        FRESH["生鲜三平台合规接力<br/>小象超市 / 叮咚买菜 / 盒马鲜生"]
    end

    MP & H5 --> CR --> MAIN
    MAIN --> FAST
    MAIN --> SMART
    SMART -->|"解析为结构化 MealPlanRequest"| FAST
    FAST & SMART --> STORE
    SMART -.->|"按任务分级路由 + 60s 熔断故障转移"| LLMS
    MP -.->|"剪贴板关键词 + navigateToMiniProgram"| FRESH
```

---

## 2. 「快引擎 + 智引擎」双引擎协同设计

若将排菜与算量完全交给大模型，极易出现 **“6 人份食盐翻 3 倍变齁咸”、“并发响应慢达 5~8 秒”、“单一接口限流欠费导致服务中断”** 三大顽疾。V1.0 采用 **智引擎理解意图与创编、快引擎锁定确定性交付** 的双引擎范式：

### 2.1 ⚡ 快引擎 (`engine.py`)：毫秒级确定性计算与安全护栏

1. **三段式非线性食材缩放模型 (`ScalingType`)**  
   设目标用餐人数为 $S \in [1, 8]$，菜谱基准人数为 $S_0$（默认 2 人），人数倍率 $r = S / S_0$：
   - **主料微阻尼缩放 (`linear`)**：肉禽海鲜、蔬菜、豆制品满足 $W(S) = W_0 \cdot r^{0.92}$，兼顾饱腹感与大锅热容。
   - **辅料阶梯缩放 (`step`)**：葱、姜、蒜等去腥提香辅料按倍率分段取整（$1.0\times \to 1.5\times \to 2.0\times \to 2.5\times$），避免小份切半瓣蒜或大份葱姜成堆。
   - **浓味调料对数阻尼 (`log`)**：当 $r \ge 1$ 时，盐、生抽、蚝油等按对数曲线收敛：
     $$W(S) = W_0 \cdot \bigl(1 + 0.65 \cdot \ln(r)\bigr)$$
     例如 2 人扩至 6 人（$r = 3$）时，主料放大约 $2.75$ 倍，而食盐仅放大约 $1.71$ 倍（远低于线性 3 倍）；同时若菜品含 `active_fry` 爆炒阶段且 $S \ge 5$，自动附加家用炒锅 `wok_warning` 分两锅快炒预警。
2. **多菜并行拓扑时间轴编排 (`OrchestratedTimelineResponse`)**  
   - 将所有菜品步骤拆解为三类相位：**备菜切配 (`prep`)**、**后台并行蒸炖 (`parallel_cook`)**、**独占灶眼快炒 (`active_fry`)**。
   - 编排器优先置顶 `is_marinate = True` 的腌制抓浆步骤（利用后续切配时间自然入味），紧接着点火启动耗时最长的 `parallel_cook` 煲汤/炖肉任务，并在其后台焖炖时间窗内紧凑穿插其余菜品的备菜与猛火快炒，确保热菜出锅即齐席，精确输出节省分钟数 `saved_minutes`。
3. **冰箱双端联动与三平台凑单核算 (`GroceryListResponse`)**  
   - 跨菜品同名食材自动合并克重，油盐酱醋折叠至 `pantry_staples_folded`；命中 `pantry_ingredients` 的食材自动标记 `in_fridge = True` 免买并累加 `saved_by_fridge_amount`，同步输出小象超市、叮咚买菜、盒马鲜生的起送门槛与免邮差额 `free_shipping_gap`。

### 2.2 🧠 智引擎 (`llm.py`)：多号池优先级路由、熔断防雪崩与按任务分级调度

智引擎全面遵循标准 OpenAI Chat Completions 协议，统一纳管 **自有聚合号池（`agy_pool`、`codex_pool`）+ 主流商业云厂商 API + 本地私有 Ollama + 本地语义规则兜底 (`smart_fallback`)**：

| `provider_id` | 通道定位与名称 | 默认/示例 `base_url` | 默认快/推理模型 | 默认多模态视觉模型 |
| :--- | :--- | :--- | :--- | :--- |
| `agy_pool` | **AGY 号池**（高并发极速 & 多模态主力池） | `AGY_POOL_BASE_URL` | `gemini-2.5-flash` | `gemini-2.5-flash` |
| `codex_pool` | **Codex 号池**（强 JSON Schema & 逻辑推理池） | `CODEX_POOL_BASE_URL` | `codex-mini-latest` | `gpt-4o-mini` |
| `deepseek` | DeepSeek 官方商业云 | `https://api.deepseek.com/v1` | `deepseek-chat` | `deepseek-chat` |
| `qwen` | 阿里云百炼通义千问 | `https://dashscope.aliyuncs.com/compatible-mode/v1` | `qwen-plus` | `qwen-vl-plus` |
| `doubao` | 火山方舟豆包 | `https://ark.cn-beijing.volces.com/api/v3` | `doubao-pro-32k` | `doubao-vision-pro-32k` |
| `zhipu` | 智谱清言 GLM | `https://open.bigmodel.cn/api/paas/v4` | `glm-4-flash` | `glm-4v-flash` |
| `kimi` | Moonshot Kimi | `https://api.moonshot.cn/v1` | `moonshot-v1-8k` | `moonshot-v1-8k` |
| `openai` | OpenAI Compatible 通用通道 | `https://api.openai.com/v1` | `gpt-4o-mini` | `gpt-4o-mini` |
| `ollama` | 本地 Ollama 免 Key 私有引擎 | `http://127.0.0.1:11434/v1` | `qwen2.5:7b` | `llava` |

#### 1) 按任务复杂度与模态分级调度 (`Task-Tiered Model Dispatch`)
针对不同厨房交互场景的延迟敏感度与结构化精度诉求，网关将 AI 请求划分为三大任务层级精准派发：
- **`fast_intent`（`< 1.5s` 极速意图交互层）**：服务于 **一句话自然语言灵感点菜 (`/api/v1/ai/inspire`)** 与 **厨房实时救急问答 (`/api/v1/ai/ask`)**。要求首字响应极快，优先派发至 `agy_pool` 高速 Flash 模型或 `deepseek-chat` / `qwen-plus`。
- **`structured_gen`（强 Schema 结构化生成与推理层）**：服务于 **冰箱剩菜动态菜谱创编 (`/api/v1/ai/fridge-recipe`)**、非标开源/私房菜谱 ETL 结构化清洗及周度营养与预算诊断。要求 100% 严守嵌套 Pydantic JSON Schema 与克重配比逻辑，优先派发至擅长结构化指令遵循与推理的 **`codex_pool`（Codex 号池）**。
- **`vision_multimodal`（Phase 2/3 多模态视觉感知层）**：服务于 **成品菜拍照去背景抠图与热量估算**、**冰箱开箱拍照食材盘点**、**生鲜超市小票 OCR 自动入库**。优先路由至支持原生图文理解的 **`agy_pool` 多模态模型** 或 `qwen-vl-plus` / `doubao-vision-pro-32k`。

#### 2) 多号池故障转移链与 60s 熔断冷却 (`Multi-Pool Failover & Circuit Breaker`)
通过环境变量 `LLM_FAILOVER_CHAIN=agy_pool,codex_pool,deepseek,smart_fallback` 构建零单点故障弹性链路：
- **L1 SQLite 持久化缓存命中 (`cache_hit`)**：归一化任务类型与请求体计算 SHA-256 摘要，命中则 `< 5ms` 零 Token 直接返回。
- **L2 多号池优先级顺延与 `60s` 熔断器 (`live_llm`)**：按任务首选池与故障转移链依次尝试可用节点；一旦某号池返回 **`HTTP 429`（并发或配额限流）、`5xx` 网关异常或超时**，调度器立即将该号池标记为熔断隔离 **冷却 `60s` (`cooldown = 60s`)**，后续请求零等待跳过故障池直达下一健康节点（如 `agy_pool` 限流 → 秒切 `codex_pool` → 再切 `deepseek` 商业云），冷却期满自动半开探测恢复。
- **L3 无 Key / 全网断连本地语义兜底 (`smart_fallback`)**：当所有远端号池未配置 Key 或全部处于熔断窗口时，无缝回退至内置中文厨房语义引擎（解析人数/预算/生理期暖胃/忌口/冰箱食材并联动 `engine.py` 快引擎算量），保障核心业务 **100% 可用、零白屏报错**。

```mermaid
flowchart TD
    REQ["📥 收到 AI 厨房请求 (/api/v1/ai/*)"] --> CACHE{"🗄️ L1: SQLite 语义缓存命中?"}
    CACHE -- "命中 (cache_hit <5ms)" --> ENGINE_LINK

    CACHE -- "未命中" --> TIER{"🧭 按任务类型分级路由 (Task Tiering)"}
    TIER -- "fast_intent (<1.5s)<br/>自然语言点菜 / 救急问答" --> P_AGY["🏊 AGY 号池 (agy_pool)<br/>极速 Flash 通道"]
    TIER -- "structured_gen (JSON Schema)<br/>冰箱创编 / 菜谱清洗 / 营养诊断" --> P_CODEX["🧩 Codex 号池 (codex_pool)<br/>强结构化与推理通道"]
    TIER -- "vision_multimodal (Phase 2/3)<br/>菜品抠图热量 / 冰箱拍照 / 小票OCR" --> P_VIS["👁️ AGY 多模态池 / Qwen-VL / Doubao-Vision"]

    P_AGY -- "429 / 5xx / 超时<br/>触发 60s 熔断冷却" --> P_CODEX
    P_VIS -- "429 / 5xx / 超时<br/>触发 60s 熔断冷却" --> P_CLOUD
    P_CODEX -- "429 / 5xx / 超时 或 无Key<br/>触发 60s 熔断冷却" --> P_CLOUD["☁️ 商业云 API 兜底池<br/>DeepSeek / 通义千问 / 豆包 / GLM"]

    P_AGY & P_CODEX & P_VIS & P_CLOUD -- "200 OK & Pydantic 校验通过<br/>(live_llm + 写入缓存)" --> ENGINE_LINK

    P_CLOUD -- "未配 Key 或上游全熔断" --> FALLBACK["🛡️ L3: 本地中文语义兜底引擎<br/>(smart_fallback 毫秒级零依赖响应)"]
    FALLBACK --> ENGINE_LINK["⚡ 联动快引擎 engine.py 确定性算量与返回"]
```

---

## 3. 核心 RESTful API 契约速览

「多菜单与好友协同」分组为设计契约，菜单字段与同步规则见下方设计小节。

| 领域分类 | HTTP 方法与路径 | 请求 / 响应核心模型 (`schemas.py`) | 说明 |
| :--- | :--- | :--- | :--- |
| **系统与监控** | `GET /` | `text/html` | 零构建内嵌 Web H5 交互预览工作台 |
| **系统与监控** | `GET /health` | `{"status": "ok", "openid": ...}` | 容器与云托管健康探针，支持 `x-wx-openid` 透传验证 |
| **系统与监控** | `GET /api/v1/metrics` | `RuntimeMetrics` | 实时运行指标（Uptime、请求数、错误数、延迟、LLM 统计） |
| **快引擎排菜** | `GET /api/v1/presets` | `list[ScenePreset]` | 获取五大一键用餐场景预设列表 |
| **快引擎排菜** | `GET /api/v1/recipes` | `list[Recipe]` | 查询全量开源与私域结构化菜谱库 |
| **快引擎排菜** | `POST /api/v1/plans/generate` | `MealPlanRequest` → `MealPlanResponse` | 多约束排菜、冰箱命中加权、非线性算量与分锅预警 |
| **快引擎排菜** | `POST /api/v1/plans/swap` | `SwapDishRequest` → `PlannedDish` | 同品类排除式单菜“换一换” |
| **多菜单与好友协同** | `GET/POST /api/v1/menus` | `list[MenuSummary]` / `MenuCreateRequest` → `MenuDetail` | 列出本人默认/自建及已加入的菜单，或新建菜单 |
| **多菜单与好友协同** | `GET/PATCH/PUT/DELETE /api/v1/menus/{menu_id}` | `MenuDetail` / `MenuUpdateRequest` → `MenuDetail` / `{"ok": true}` | 查看详情、编辑菜单（`PUT` 兼容微信小程序 `uni.request`）或房主删除非默认菜单 |
| **多菜单与好友协同** | `POST /api/v1/menus/join` | `MenuJoinRequest` → `MenuDetail` | 凭 6 位邀请码加入成为 `editor`，重复加入幂等返回详情 |
| **多菜单与好友协同** | `POST /api/v1/menus/{menu_id}/leave` | 可选 `expected_version` → `{"ok": true}` | `editor` 主动退出已加入菜单 |
| **多菜单与好友协同** | `DELETE /api/v1/menus/{menu_id}/members/{member_openid}` | 可选 `expected_version` → `MenuDetail` | `owner` 移除成员并自动轮换邀请码，防止旧码重新加入 |
| **多菜单与好友协同** | `POST /api/v1/menus/{menu_id}/invite-code/reset` | 可选 `expected_version` → `MenuDetail` | `owner` 手动重置邀请码，旧码随即失效 |
| **多菜单与好友协同** | `POST /api/v1/menus/{menu_id}/dishes` / `DELETE /api/v1/menus/{menu_id}/dishes/{recipe_id}` | `MenuDishAddRequest` → `MenuDetail` | 向当前菜单加菜或移除指定菜品 |
| **多菜单与好友协同** | `POST /api/v1/menus/{menu_id}/dishes/swap` | `MenuDishSwapRequest` → `MenuDetail` | 替换菜单中某道菜（支持指定菜谱或快引擎自动换菜） |
| **多菜单与好友协同** | `POST /api/v1/menus/{menu_id}/dishes/{recipe_id}/vote` | `MenuDishVoteRequest` → `MenuDetail` | 切换本人对指定菜品的「想吃」投票并可附带口味备注 |
| **统筹与买菜** | `POST /api/v1/timeline` | `TimelineRequest` → `OrchestratedTimelineResponse` | 多菜并行拓扑时间轴与省时分钟数计算 |
| **统筹与买菜** | `POST /api/v1/grocery` | `GroceryListRequest` → `GroceryListResponse` | 合并采购清单、冰箱抵扣金额与生鲜三平台比价接力 |
| **智引擎网关** | `GET/PUT /api/v1/llm/config` | `LLMConfigUpdate` → `LLMConfigStatus` | 查看或在线热切换大模型厂商、模型名与 API Key |
| **智引擎网关** | `POST /api/v1/ai/inspire` | `AIInspireRequest` → `AIInspireResponse` | 一句话自然语言点菜（联动快引擎输出完整菜单） |
| **智引擎网关** | `POST /api/v1/ai/fridge-recipe` | `AIFridgeRecipeRequest` → `AIFridgeRecipeResponse` | 冰箱边角料自由创编结构化菜谱（可选保存私域库） |
| **智引擎网关** | `POST /api/v1/ai/ask` | `AIChefAskRequest` → `AIChefAskResponse` | 厨房实时烹饪技巧与翻车补救问答 |
| **偏好与手账** | `GET/PUT /api/v1/preferences` | `UserPreferences` | 按用户 OpenID 读写默认人数、忌口与冰箱常驻食材 |
| **偏好与手账** | `GET/POST /api/v1/logs` | `CookingLogCreate` → `CookingLogSummary` | 记录做菜打卡并累计测算比点外卖节省金额 |

### 3.1 多菜单管理与好友协同编辑

- **数据模型**由四张 SQLite 表组成：`collab_menus` 保存菜单 `title`、创建者、默认标记、用餐人数、邀请码与 `version`；`collab_menu_members` 按 `(menu_id, openid)` 保存昵称与角色（`owner` / `editor`）；`collab_menu_dishes` 按 `(menu_id, recipe_id)` 保存菜品顺序、添加人、成员投票数组与单菜备注；`collab_menu_activities` 记录最近操作动态。详情响应（`MenuDetail`）实时按菜单人数与当前查看者的冰箱库存及实测校准价动态计算每道菜分量、总价与串/并行耗时。
- **默认个人菜单**在用户首次拉取 `GET /api/v1/menus` 时按 OpenID 事务幂等创建，每人始终保留一份默认菜单（不允许删除），同时支持新建多份菜单并在「默认 / 自建 / 加入的好友菜单」之间一键切换。
- **邀请、权限与生产安全边界**：成员身份在生产环境依赖微信云托管（CloudRun）网关注入的可信 `x-wx-openid`（公网直连部署时不得向不可信客户端透传外部伪造的 `x-wx-openid`）。非成员访问/修改菜单均返回 `403`；好友凭 6 位邀请码或微信分享卡片加入后成为 `editor`，可与 `owner` 一同加菜、换菜、删菜、调整人数/菜单与投票；删除非默认菜单、手动重置邀请码和移除成员为 `owner` 专属权限，且移除成员时会在同一事务内自动轮换邀请码防止旧码重新加入。
- **乐观并发与全端联动**：写接口支持传入 `expected_version`，在 SQLite `BEGIN IMMEDIATE` 事务内原子校验版本、写入变更、追加动态并递增 `version`，冲突时返回 `409 Conflict` 引导客户端刷新。多人菜单在线预览时会自动轮询检测版本变化并实时联动重算「做菜」并行时间轴与「买菜」清单。

---

## 4. iOS / Android 微信小程序双端兼容与生鲜三平台合规方案

### 4.1 iOS & Android 双端体验一致性保障 (`miniapp/src/utils/platform.ts`)
1. **严格遵守 iOS 虚拟支付规范**：小程序内不包含任何会员付费墙、AI 点数购买或虚拟打赏入口，所有排菜、统筹与 AI 辅助功能面向用户直接开放，彻底规避微信小程序 iOS 端审核驳回风险。
2. **厨房跟做屏幕常亮保护**：进入统筹跟做模式时自动调用 `uni.setKeepScreenOn({ keepScreenOn: true })`，防止用户双手沾水沾油时手机锁屏黑屏；H5 浏览器预览环境下自动捕获降级不中断交互。
3. **定位授权最小化与优雅回退**：仅在用户主动校准区域菜价时按 `gcj02` 坐标系申请定位；若用户拒绝授权，立即静默回退至 `city_tier_factor = 1.0` 标准城市生活圈参考价。
4. **安全区域与大字号交互**：底部导航与浮动操作栏全面适配 `env(safe-area-inset-bottom)`，计时器触发按钮保证 `>= 44pt` 舒适触控热区。

### 4.2 生鲜三平台（小象超市 / 叮咚买菜 / 盒马鲜生）合规授权接力
由于主流即时零售平台均设有高强度设备指纹与风控签名，违规爬虫抓取实时价格既脆弱又存在法律风险。V1.0 采用 **100% 合规透明的“基准价格测算 + 剪贴板授权接力”方案**：
- **透明凑单试算**：基于菜谱标准克重单价与城市系数估算篮子金额 (`estimated_basket_total`)，结合小象超市、叮咚买菜、盒马鲜生的公开免邮门槛 (`delivery_threshold`) 与基础运费 (`base_delivery_fee`)，清晰提示“还差 X 元免运费”或“已满免邮门槛”。
- **差异化顺滑跳转 (`relayToGroceryPlatform`)**：
  - **小象超市 (`xiaoxiang`) / 叮咚买菜 (`dingdong`)**：采用 `wx_miniprogram` 模式，经用户点击确认后自动将待买净菜/生鲜关键词写入系统剪贴板，并调用 `uni.navigateToMiniProgram` 直接拉起对应微信小程序（需在 `manifest.json` 的 `navigateToMiniProgramAppIdList` 声明对应 AppID）。
  - **盒马鲜生 (`hema`)**：针对盒马核心履约集中于原生 App 的生态现状，采用 `app_scheme_or_clipboard` 模式，一键生成带勾选分量的清爽采购文本至剪贴板，引导用户在盒马 App 搜索框粘贴极速加购。
