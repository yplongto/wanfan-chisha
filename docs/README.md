# 📁 「几人食光」设计文档与原型中心索引

本目录按 **产品规划 -> 系统架构 -> 工程契约 -> 交互原型** 四个维度对项目全周期设计资产进行了结构化分类归档：

## 1. 产品需求与路线图（`01-product/`）
* **[PRD_AND_BRAINSTORM.md](./01-product/PRD_AND_BRAINSTORM.md)**：「几人食光」品牌命名释义、核心业务闭环、十大需求难度评估矩阵及四大维度功能发散拓展。
* **[ROADMAP.md](./01-product/ROADMAP.md)**：一期 MVP 执行清单与二期（口味记忆+拍照实物抠图手账）、三期（BMR 热量精算+月度财务账本）、四期（CPS 联盟比价深化+清冰箱+家庭餐桌）完整待办储备池。

## 2. 系统架构、双端兼容与运维合规（`02-architecture/`）
* **[SYSTEM_ARCHITECTURE.md](./02-architecture/SYSTEM_ARCHITECTURE.md)**：个人独立开发全栈选型（`Python FastAPI + uni-app Vue3 + OpenAPI-TS`）、分层架构图、开源+私域菜谱清洗管线、二期视觉异步时序图与核心领域 ER 模型。
* **[CROSS_PLATFORM_AND_COMPLIANCE.md](./02-architecture/CROSS_PLATFORM_AND_COMPLIANCE.md)**：iOS/Android 双端六大兼容避坑方案、为何无法跨小程序/App 授权自动加购的技术剖析、合规三级买菜接力方案及小程序提审三大生死红线。
* **[DEVOPS_AND_CLOUDRUN.md](./02-architecture/DEVOPS_AND_CLOUDRUN.md)**：一日双峰潮汐流量特征、微信云托管（WeChat CloudRun）低成本冷启动与 Serverless K8s 演进路线、AI 抠图与大模型成本熔断策略。

## 3. 工程实施与接口规范（`03-engineering/`）
* **[PHASE1_IMPLEMENTATION_PLAN.md](./03-engineering/PHASE1_IMPLEMENTATION_PLAN.md)**：烹饪非线性算量数学模型、多目标排菜打分函数、多菜串并行统筹流水线算法与 `/api/v1` 接口契约清单。

## 4. 可交互高保真原型（`04-prototypes/`）
* **[mvp_preview.html](./04-prototypes/mvp_preview.html)**：一期 MVP 独立可交互界面原型（克隆仓库后直接在任意浏览器双击打开即可交互体验：1~8 人食排菜、调料非线性缩放对比、多菜统筹计时器、跨菜合并清单及小象/叮咚/盒马剪贴板接力弹窗）。
