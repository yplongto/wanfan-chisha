# 「几人食光」前后端、数据清洗与 AI 系统架构设计

## 1. 个人独立开发技术栈选型决策

针对 **“个人独立开发 + 开源菜谱 ETL 清洗 + 个性化推荐算法 + 二期视觉抠图/多模态 AI”** 的全周期特征，采用高产研比单兵作战栈：

* **跨端小程序前端**：`uni-app (Vue 3 + TypeScript + Pinia + Vite)`
  * 主力编译兼容 iOS/Android 的微信小程序，未来可高复用拓展支付宝小程序（打通盒马生态）与原生 App。
* **统一后端与算法服务**：`Python 3.12 + FastAPI + SQLModel (SQLAlchemy 2.0 + Pydantic v2) + ARQ (轻量异步队列)`
  * **单语言全链路零割裂**：离线菜谱清洗脚本、非线性食材算量、推荐打分矩阵、以及二期的图像分割与多模态大模型调用全部共享同一套 Pydantic 模型，免去同时维护 Node.js 与 Python 双后端的运维负担。
  * **全栈类型安全同构**：利用 FastAPI 原生导出的 `OpenAPI 3.1 JSON`，前端通过 `openapi-typescript` 一键生成 100% 类型安全的 TypeScript 接口定义（`npm run gen:api`）。
* **极简存储底座**：`PostgreSQL 16 (含 pgvector 向量插件)` + `Redis 7` + `腾讯云 COS + CDN`。

---

## 2. 总体分层架构图

```mermaid
flowchart TD
    subgraph OfflineETL["离线/后台数据摄入管线 (Python ETL)"]
        OSSRecipe["开源菜谱源 (HowToCook / CookLikeHOC 等)"]
        PrivateRecipe["私域菜谱内容 (YAML / Markdown / 表单导入)"]
        LLM_Clean["结构化清洗管线 (Pydantic 强校验补全克重/平替/复杂度)"]
        OSSRecipe --> LLM_Clean
        PrivateRecipe -->|"高优标记 source=private"| LLM_Clean
    end

    subgraph Client["客户端层 (uni-app + Vue3 + TypeScript)"]
        MP["微信小程序 (iOS / Android)"]
        SDK["自动生成 OpenAPI TypeScript SDK"]
        MP --- SDK
    end

    subgraph Backend["统一后端服务 (Python 3.12 + FastAPI 模块化单体)"]
        AuthMod["微信免密鉴权与用户偏好模块"]
        RecipeMod["菜谱检索、非线性算量与食材平替模块"]
        TimelineMod["多菜并行统筹步骤编排引擎"]
        RecMod["多目标排菜推荐引擎 (规则过滤 + 加权打分 + 向量召回)"]
        CartMod["买菜清单合并去重与合规接力模块"]
        FutureWorker["ARQ 异步任务模块 (二期识图抠图 / 三期OCR记账)"]
    end

    subgraph Storage["高性价比存储层"]
        PG[("PostgreSQL 16 + pgvector (业务与向量一体)")]
        Redis[("Redis 7 (缓存 + ARQ 任务队列)")]
        COS[("腾讯云 COS + CDN (菜谱图与二期透明贴纸)")]
    end

    LLM_Clean -->|"批量幂等入库"| PG
    Client -->|"HTTPS / CloudRun 内网调用"| Backend
    Client -->|"图片加速"| COS
    Backend --> PG
    Backend --> Redis
    Backend --> COS
```

---

## 3. 开源菜谱清洗 + 私域菜谱融合管线（ETL Pipeline）

为彻底解决传统菜谱“盐少许、油适量”无法做几人食动态算量和买菜合并的痛点，建立标准数据摄入管线（见 `backend/scripts/etl_recipes.py`）：

1. **开源种子库精选**：优先选用精确到克重的 `HowToCook`（MIT 协议）与 `CookLikeHOC`（老乡鸡菜品溯源开源整理版）。
2. **结构化增强字段**：
   * **标准食材归一（`ingredient_id`）**：将同义食材归并至统一 ID，保障跨菜买菜清单精准累加克重；
   * **非线性缩放分类（`scaling_type`）**：区分主料（`linear`）、葱姜蒜辅料（`step`）、油盐酱醋调料（`log`）；
   * **平替食材字典（`substitutes`）**：提供缺货或忌口替代建议；
   * **统筹阶段标注（`phase`）**：拆分为 `prep`（备菜切配/腌制）、`parallel_cook`（煲蒸慢炖不占炒锅）、`active_fry`（独占主灶猛火快炒）。
3. **私域独家菜谱无缝接入**：按 `backend/app/data/private_recipe_template.yaml` 规范录入私域菜谱，标记 `source_type = 'private'`，在排菜推荐引擎中自动享有高优先级加分激励。

---

## 4. 二期视觉异步链路时序图（拍照识图 + 实物抠图 + 合规审核）

```mermaid
sequenceDiagram
    actor User as 用户 (iOS/Android)
    participant MP as 微信小程序前端
    participant OSS as 对象存储 COS/OSS
    participant API as FastAPI 后端服务
    participant MQ as Redis (ARQ 队列)
    participant AI as Python 异步视觉任务

    User->>MP: 拍摄做好的菜品照片
    MP->>MP: 客户端压缩长边<=1440px并修正EXIF旋转
    MP->>API: 请求上传临时签名凭证
    MP->>OSS: 直传原图至临时目录
    MP->>API: 提交打卡任务 (携带图片URL、用餐人数)
    API->>MQ: 投递异步任务 (安全审核 + 识图 + 抠图)
    API-->>MP: 立即返回 taskId

    MQ->>AI: 消费视觉任务
    AI->>AI: 1. 调用微信 mediaCheckAsync 校验图片内容合规
    par 并行 AI 视觉处理
        AI->>AI: 2a. 美食主体分割抠图 + 边缘羽化 -> 输出透明WebP/PNG存入OSS
    and
        AI->>AI: 2b. 多模态LLM识别菜名、估算份量与烹饪隐形油量热量
    end
    AI->>API: 回调写入透明贴纸URL、预估热量与食材标签
    MP->>API: 轮询接收完成通知
    API-->>MP: 返回白边实物贴纸图 + 热量/价格确认卡片
    User->>MP: 微调份量比例与花费，确认保存至食光手账
```

---

## 5. 核心领域数据模型（ER 概览）

```mermaid
erDiagram
    USER ||--o{ FAMILY_MEMBER : "joins"
    FAMILY ||--o{ FAMILY_MEMBER : "contains"
    USER ||--|| HEALTH_PROFILE : "has (三期: BMR/TDEE/忌口)"
    USER ||--|| TASTE_PROFILE : "evolves (一/二期: 口味向量/菜系权重)"

    RECIPE ||--|{ RECIPE_INGREDIENT : "requires"
    INGREDIENT ||--o{ RECIPE_INGREDIENT : "maps_to (一期: 含平替与缩放系数)"
    INGREDIENT ||--o{ PLATFORM_PRICE_REF : "has_quotes (一/四期: 参考价与平台比价)"

    FAMILY ||--o{ MEAL_PLAN : "schedules (一期: 日/周菜单)"
    MEAL_PLAN ||--|{ MEAL_PLAN_ITEM : "includes (一期: 人数缩放系数)"
    MEAL_PLAN ||--|| GROCERY_LIST : "generates (一期: 合并去重清单)"

    USER ||--o{ DIET_LOG : "records (二期: 每餐打卡)"
    DIET_LOG ||--|{ DISH_STICKER : "stores (二期: 成品原图/抠图PNG/点评)"
    USER ||--o{ EXPENSE_RECORD : "tracks (三期: 买菜账单/摊销花费)"
```
