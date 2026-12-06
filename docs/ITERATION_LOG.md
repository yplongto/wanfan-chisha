# 晚饭吃啥 (`wanfan-chisha`) 24小时持续迭代运行日志

> 本文件由 24 小时持续迭代任务自动追加维护，记录每轮的调研结论、调度详情、代码改动、验证结果与线上健康指标。

## 初始化基线（2026-12-02 22:55）
- **仓库路径**：`/Users/yuyupeng/WorkSpace/wanfan-chisha`
- **基线状态**：32 pytest 通过，`miniapp` `vue-tsc --noEmit` 通过，8000 端口服务在线。
- **识别核心缺口**：
  1. 买菜平台仅覆盖 3 家（小象/叮咚/盒马），缺少朴朴超市、京东七鲜及城市覆盖/配送时长/凑单建议。
  2. 缺少「单平台一站购 vs 双平台智能拆单」最优比价策略与每项食材最低价平台标记。
  3. 缺少「菜品性价比评分 (`value_score`) + 小红书/大众点评/下厨房多平台推荐度」与「性价比之王一键选菜直达买菜」闭环。
  4. 微信小程序菜单页与买菜页需升级为结果导向的高转化省钱交互体验，并确保微信开发者工具开箱可测。

---

## Round 1（2026-12-02 22:55 ~ 23:11）— 核心痛点首轮攻坚完成
- **联网调研**：对标 2025–2026 微信小程序「今天吃什么/买菜比价」趋势、五大即时零售平台（小象/叮咚/朴朴/七鲜/盒马）起送费与拆单策略、以及小红书/大众点评/下厨房爆款家常菜推荐逻辑。
- **核心交付**：
  1. **5 大买菜平台比价全覆盖**：扩展 `xiaoxiang / dingdong / pupu / qixian / hema`，含城市覆盖标记、预计配送时长（雨雪天自动顺延 15 分钟）、促销标签、顺手凑单建议，小票校准与端侧购物车导出全支持 5 平台。
  2. **一站购 vs 双平台智能拆单最优解 (`BestBuyStrategy`)**：按包装规格+各自运费/起送门槛对比单平台最低实付 vs 双平台拆单实付，每项食材标注最便宜平台与最高价。
  3. **性价比指数 + 多平台推荐度 + 榜单接口**：为菜品计算 `value_score / value_label` 与小红书/大众点评/下厨房多平台推荐度；新增 `best_value` 场景与 `GET /api/v1/recipes/best-value` 榜单接口（过滤无主料估价的异常开源条目，确保榜首菜品真实有价可买）。
  4. **微信小程序旗舰体验升级**：
     - 买菜页升级为「🏆 今日最省钱买菜方案」驾驶舱（一站购/拆单切换、一键复制并跳转小程序、5 平台比价卡片、每项食材最低价胶囊、微信/高德地图选点 `chooseLocation`、朴朴/七鲜小票校准）。
     - 菜单页升级快捷场景胶囊 +「🔥 今晚性价比之王 · 选菜直达买菜」横向优选流（支持小红书/大众点评/下厨房快筛）+ 卡片性价比/推荐度展示。
     - `request.ts` 补齐 `timeout: 8000`。
- **多池合规复核吸收（纳入 Round 2 优先执行）**：
  - 买菜页顶部增加「逐词搜购悬浮条（复制当前 SKU 词并切下一项）」，彻底打通跳小程序逐个搜菜痛点。
  - 微信隐私声明补齐 `__usePrivacyCheck__: true`、拒权后 `openSetting` 引导、抽屉 `safe-area-inset-bottom`、去除 `textarea :fixed="true"`。
  - 扩展 20+ 道小红书/大众点评/下厨房风格高性价比爆款家常种子菜谱，并在拆单策略增加净省金额/额外运费直观提示。
- **验收结果**：
  - `pytest`：**43/43 PASS** (1.61s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（`dist/build/mp-weixin` 已更新）
  - E2E 全链路巡检：**14/14 PASS** (4.36s，含新增 Case 14 五平台比价与性价比榜单)
- **下一轮目标（Round 2）**：落地 `agy2` 复核高 ROI 项（逐词搜购悬浮条 + 20+ 道多平台高性价比爆款菜谱 + 微信小程序隐私/安全区合规加固 + 拆单净省细节优化）。

---

## Round 2（2026-12-02 23:35 ~ 23:45）— 爆款高性价比菜谱扩充 + 逐词搜购接力助手 + 微信合规加固完成
- **健康监测**：8000 端口在线运行稳定（0 错误，均延迟 62ms）。
- **联网调研**：对标小红书/大众点评/下厨房 2025–2026 国民高性价比下饭快手菜 TOP20 及微信小程序 `__usePrivacyCheck__` / `chooseLocation` / `safe-area-inset-bottom` 合规规范。
- **核心交付**：
  1. **多平台爆款种子菜谱库翻倍（20 → 40 道）**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)）：
     - 新增 20 道融合小红书/大众点评/下厨房高人气家常菜（如农家一碗香、西红柿炒花菜、虎皮青椒、蚂蚁上树、咖喱土豆鸡腿块、蒜蓉粉丝娃娃菜、番茄滑蛋肥牛盖饭、茄汁脆皮嫩豆腐等），原有 20 道逐字节保留。
     - 同步补齐 19 种生鲜零售包装规格，拆单说明明确给出运费差额与含运费净省金额，三大社区源按 `source_label` 精准加权。
  2. **买菜页「🛒 逐词搜购接力助手」与勾选持久化**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 采购单顶部上线逐词接力条：一键复制纯 SKU 搜索词 → 轻震反馈 → 自动勾选并切下一项；支持跳过/重置、按菜单持久化进度，并完整保留运费与天气提醒。
  3. **微信小程序隐私与安全区全面合规**（[manifest.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/manifest.json) · [platform.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/utils/platform.ts) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - `app.json` 已开启 `"__usePrivacyCheck__": true` 并声明 `getLocation`、`chooseLocation`；拒权后自动引导 `uni.openSetting` 并重试。
     - 菜单页性价比卡片新增「比贵平台省 ¥X.X」翠绿角标及筛选计数，底部操作栏/抽屉适配 `env(safe-area-inset-bottom)`，小票输入框移除 `:fixed` 防 iOS 穿透。
- **验收结果**：
  - `pytest`：**49/49 PASS** (1.58s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（总菜谱 1,240 道，种子 40 道）
  - E2E 全链路巡检：**14/14 PASS** (7.47s，0 错误)
- **下一轮目标（Round 3）**：落地「单菜 5 平台横向比价抽屉 + 食材平替省钱引擎（优先复用同桌共享主料）+ 买完菜一键入库我的冰箱」闭环。

---

## Round 3（2026-12-03 00:05 ~ 00:14）— 单菜5平台横向比价平替 + 已购一键入库冰箱 + 行内改实价完成
- **健康监测**：8000 端口持续健康在线（0 错误，总菜谱 1,240 道）。
- **联网调研**：对标生鲜比价小程序「横向价格对比条」、贵价食材（牛腩/鲜虾/排骨/鲈鱼）高蛋白平价替代策略与「买菜支付后一键入库智能冰箱」闭环体验。
- **核心交付**：
  1. **单菜 5 平台横向比价 & 食材平替省钱引擎**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - 新增 `POST /api/v1/recipes/{recipe_id}/compare`，返回单道菜 5 大平台用量价/包装价/含运费实付/覆盖与配送时长/单菜搜索词清单，以及按「冰箱足量已有 → 同桌其他菜主料复用 → 平价高蛋白替代」优先级排序的省钱平替方案（E2E 实测单菜平替最高可省 ¥41.10）。
     - 新增 `POST /api/v1/grocery/checkin-fridge`，支持将买菜清单勾选的已购食材按真实采购包装量批量入库至个人或当前协同菜单的「我的冰箱」。
  2. **小程序三大高转化交互落地**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 菜单页与性价比榜单新增「📊 比价/平替」底部抽屉：横向价格对比条高亮最便宜平台、一键复制单菜清单并跳转小程序、Before→After 平替卡片一键复制平替词。
     - 买菜页新增「🧊 已购 N 项一键入库冰箱」按钮，打通「选菜 → 5 平台比价 → 逐词搜购勾选 → 一键入库冰箱」完整闭环。
     - 采购单每项待购食材新增行内「改实价」弹窗，2 秒录入任意 5 平台实付价并实时刷新比价与性价比榜单。
- **验收结果**：
  - `pytest`：**55/55 PASS** (1.81s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**15/15 PASS** (10.05s，含新增 Case 15 单菜比价/平替/入库闭环，0 报错)
- **下一轮目标（Round 4）**：上线趣味决策体验「🎰 今晚吃啥盲盒抽签 & 预算挑战（如 2 人 ¥30 吃饱吃好）」+ 买菜对比外卖立省账单提示 + 做菜统筹页多路并行倒计时与大字防油污厨房模式。

---

## Round 4（2026-12-03 00:35 ~ 00:43）— 5主题盲盒预算挑战 + 自制vs外卖省钱对比 + 大字厨房并行计时完成
- **健康监测**：8000 端口持续在线（0 错误，总菜谱 1,240 道）。
- **联网调研**：对标「今天吃什么盲盒抽签 & 预算挑战」、自制 vs 外卖省钱暴击文案及「厨房大字防油污 + 多路并行倒计时 + 长震动提醒」最佳实践。
- **核心交付**：
  1. **5 主题盲盒抽签与预算挑战引擎 + 外卖省钱对比**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - 新增 `POST /api/v1/plans/blind-box`，支持预算省钱挑战、15 分钟极速、高蛋白轻食、小红书爆款、冰箱清仓 5 大主题与可复现 `seed` 换签，结合当前城市 5 平台包装实付核算预算达标状态与最低价平台。
     - 盲盒与买菜清单 (`GroceryListResponse`) 统一挂载 `TakeoutComparison`（同份量外卖估价、立省金额/比例、热量对比及趣味等价物）。
  2. **小程序交互三大升级**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 菜单页上线「🎰 盲盒挑战」抽屉（5 主题 + 4 档预算，支持一键采用整桌并直达买菜比价）。
     - 买菜页上线翠绿「自制 vs 外卖」省钱暴击横条。
     - 做菜统筹页上线「🔥 大字厨房模式（高对比深色防油污 + 自动常亮）」与「⏱ 多路并行倒计时面板」（支持每步一键启停/暂停/重置/删除、到点长震动提醒与卸载清理）。
- **验收结果**：
  - `pytest`：**61/61 PASS** (2.24s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**16/16 PASS** (6.62s，Case 16 实测 3 道菜小象实付 ¥12.49 比外卖立省 ¥35.51，0 错误)
- **下一轮目标（Round 5）**：上线「历史实测价涨跌趋势 & 省钱累计勋章账本」（记录每项食材历史价格变动、展示 `↓降¥X.X / 历史低价` 角标与「我的」页月度省钱成就）+ 同步升级 Web H5 预览台支持 5 平台比价与盲盒挑战。

---

## Round 5（2026-12-03 01:05 ~ 01:12）— 历史实测价涨跌与低价标记 + 省钱勋章墙 + 冰箱临期急救完成
- **健康监测**：8000 端口持续在线（0 错误，总菜谱 1,240 道）。
- **联网调研**：对标生鲜比价「历史价格曲线/历史低价」锚点、省钱段位勋章与战报裂变留存闭环。
- **核心交付**：
  1. **实测菜价历史涨跌追踪 & 省钱成就勋章体系**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - SQLite `price_observations` 无损平滑补齐 `prev_pack_price / min_pack_price / max_pack_price / sample_count`，上线 `GET /api/v1/prices/trends` 并在 `merge_grocery` 中自动透传「历史低价 · 降¥X.X / 涨¥X.X」趋势标记。
     - `GET /api/v1/cooking-logs` 与 `/api/v1/logs` 同步返回省钱段位（精打细算新手 → 社区省钱达人 → 精明主厨 → 家庭省钱CEO）、6 枚省钱成就勋章与可分享省钱战报文案。
  2. **小程序三大留存闭环升级**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue) · [fridge/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/fridge/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 买菜页食材行展示翠绿「历史低价/降价」与暖橙「涨价」角标，改实价/录小票后自动刷新菜价涨跌账本。
     - 「我的」页上线省钱段位、两列 6 枚省钱成就勋章墙、实测菜价涨跌账本与省钱战报复制/微信动态分享（`onShareAppMessage`）。
     - 「我的冰箱」页上线「🚨 临期食材急救排菜」顶部条，一键进入冰箱优先排菜避免食材放坏，抽屉与底部全面适配安全区。
- **验收结果**：
  - `pytest`：**65/65 PASS** (2.36s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（`miniapp/dist/build/mp-weixin` 已更新）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**17/17 PASS** (5.69s，Case 17 实测「历史低价 · 降¥2.5，社区省钱达人，解锁 2/6 枚勋章」，0 报错)
- **下一轮目标（Round 6）**：扩展「次日自提极致低价（多多买菜/社区团购）vs 30 分钟即时达（小象/叮咚/朴朴/七鲜/盒马）」双模式比价 + 升级 `AI 一句话点菜` 支持自然语言预算与买菜平台偏好解析（如“两人35元以内，朴朴买菜最划算的快手减脂晚餐”）。

---

## Round 6（2026-12-03 01:35 ~ 01:45）— 6大渠道即时达/次日自提双模式比价 + AI预算平台直连完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,240 道菜谱可用）。
- **联网调研**：对标多多买菜（次日自提 0 元起送、低价 15%~30%）与小象/叮咚/朴朴/七鲜/盒马（30 分钟即时达）双履约模式价差与适用场景。
- **核心交付**：
  1. **第 6 大渠道「多多买菜(次日自提)」与双履约模式比价**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py) · [collector.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)）：
     - 买菜清单与单菜比价全面扩展至 6 大渠道，新增 `fulfillment_mode`（`instant` / `next_day_pickup`）与 `delivery_eta_label`；今晚一站购与拆单主推保持聚焦 30 分钟即时达，同时在 `BestBuyStrategy` 给出多多买菜次日自提 0 门槛总价及相对今晚即时达再省金额。
     - 小票实价解析同步支持多多买菜/拼多多买菜。
  2. **AI 一句话点菜升级预算 + 平台偏好识别**（[llm.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm.py)）：
     - 规则回退、在线模型与缓存路径全面识别自然语言中的预算上限与指定买菜平台（如“朴朴 ¥30 以内”），实时生成该桌在目标平台或最省平台的包装实付摘要并在超预算时给出贴心差额提示。
  3. **小程序 6 平台双模式体验与 AI 快捷提问**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 买菜页支持「⚡ 今晚即时达(5家)」/「📦 含次日自提(6家)」一键切换，主卡新增多多提前囤菜再省横条与一键跳转入口，两处实价校准均支持多多买菜。
     - 菜单页新增 3 个一行横排 AI 快捷提问胶囊，主厨回复展示平台实付预估并一键直达买菜 Tab 6 平台比价。
- **验收结果**：
  - `pytest`：**80/80 PASS** (2.37s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**18/18 PASS** (7.79s，Case 18 实测「多多自提 ¥11.78，额外省 ¥4.30，AI 识别朴朴/¥30」，0 报错)
- **下一轮目标（Round 7）**：升级「周一到周五/一周批量采买省钱模式（按食材保质期自动拆分为今日必买 vs 周中补买）」+ 同步刷新 Web H5 预览台（`backend/app/static/index.html`）对齐 6 平台比价、拆单与性价比榜单。

---

## Round 7（2026-12-03 02:05 ~ 02:13）— 一周分批保鲜采购引擎 + 小程序保鲜筛选 + Web预览台同步完成
- **健康监测**：8000 端口持续在线（0 错误，1,240 道菜谱可用）。
- **联网调研**：对标打工人「2+3 周备菜分批采购法」（周末囤耐放根茎与分装冷冻肉、周中补新鲜绿叶菜）与食材保质期分级策略。
- **核心交付**：
  1. **一周智能分批采买引擎 & 保鲜贴士**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)）：
     - `POST /api/v1/grocery` 新增 `plan_days`（1~7）与每项食材 `shelf_life_days / storage_tip / buy_batch`；当 `plan_days >= 3` 时自动拆出「🛒 今日先买 / 耐放囤货」与「🌿 周中补买鲜菜（防发黄）」两批并给出对应省钱渠道建议。
  2. **小程序买菜页分批筛选与保鲜提示**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 周计划模式自动传递 `plan_days`，买菜页展示双批次预算与「全部 / 🛒 今日先囤 / 🌿 周中补鲜」筛选胶囊，每项待购食材附带保鲜存放贴士。
  3. **Web H5 预览台全能力对齐**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 浏览器打开 `http://127.0.0.1:8000/` 同步支持 6 平台比价、今晚即时达/次日自提切换、一站购 vs 拆单主卡、外卖省钱横条、以及「🔥 性价比之王」与「🎰 ¥30 盲盒挑战」真实联调。
- **验收结果**：
  - `pytest`：**86/86 PASS** (2.76s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**19/19 PASS** (6.43s，Case 19 实测 5 天自动分两批，生菜/鲈鱼周中补买、土豆/五花肉先囤，0 报错)
- **下一轮目标（Round 8）**：安全边界压测与弱网离线降级缓存（小程序网络失败自动展示上次缓存的菜单与买菜清单 + 后端高德 POI/多平台同步性能与输入安全加固 + 包体积/代码质量深度体检）。

---

## Round 8（2026-12-03 02:35 ~ 02:44）— 安全边界与SQLite索引加固 + 小程序弱网离线兜底 + 深度交叉代码审计完成
- **健康监测与体积体检**：8000 端口持续在线（0 错误）；`miniapp/dist/build/mp-weixin` 总大小 **368K**（仅为微信 2MB 上限的 18%）。
- **核心交付**：
  1. **后端输入安全加固与独立安全测试套件**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_security_and_edges.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_security_and_edges.py)）：
     - 严格限制经纬度范围、非有限价格拦截（422）、`recipe_ids` 上限 40 项、POI 关键词上限 80 字符、`x-wx-openid` 控制字符清除与 128 字符截断。
     - 补充 `collab_menu_dishes(menu_id, position)` 与 `fridge_items(openid, menu_id, stored_at)` 两条 SQLite 复合索引。
     - 新增 **56 项** 独立安全与极端边界测试，全面覆盖 SQL 注入载荷、越权隔离、乐观锁 409 冲突与极端输入。
  2. **小程序菜市场/厨房弱网离线零白屏兜底 + 骨架屏**（[offlineCache.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/utils/offlineCache.ts) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue)）：
     - 冷启动/弱网自动回放缓存菜单、6 平台买菜清单、冰箱库存与性价比榜单，离线照常勾选采购项、复制搜购词与启动多路厨房倒计时；顶部展示非阻塞弱网重试横条，首屏无数据时渲染暖米白 CSS 骨架卡片。
  3. **多池深度交叉代码审计发现（锁定为 Round 9 优先修复）**：
     - (P0) 单品最低价应按总实付 `pack_cost` 而非单包价判定，且「今晚即时达」模式下隔离次日自提避免串扰；单菜比价弹窗统一含运费实付口径并区分履约模式。
     - (P0) 小票容器单位（`盒/袋/份/瓶`）实价校准需映射至 `infer_pack_spec` 容器克重，避免 `_calibration_for` 静默忽略。
     - (P1) 修复 `llm.py` `json.loads` 位于容灾 `try` 之外导致断链、`_nlp_parse_inspire` 将“想吃XX”误判为冰箱库存、以及 `inspire_meal_plan` 透传高德 `poi_name/district/lat/lng`。
     - (P1) 修复分批采买筛选态下隐藏复制清单按钮的问题，并在冰箱/实价变更时自动失效性价比榜单缓存防脏读。
- **验收结果**：
  - `pytest`：**142/142 PASS** (2.89s，含新增 56 项安全与边界测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（368K）
  - E2E 全链路巡检：**19/19 PASS** (10.19s，0 报错)
- **下一轮目标（Round 9）**：彻底清零 `agy1` 审计发现的上述 4 组高优精度与稳定性 Bug，并补齐专项回归测试。

---

## Round 9（2026-12-03 03:05 ~ 03:13）— 全面清零4组比价精度、容器单位校准与LLM容灾隐蔽Bug完成
- **健康监测**：8000 端口持续在线（0 错误，1,240 道菜谱可用）。
- **核心修复**：
  1. **比价口径与履约隔离彻底修复**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)）：
     - 单品最低价改为按**已覆盖即时达平台的整包装总成本 (`pack_cost`)** 判定，`next_day_pack_cost` 单独透传，杜绝今晚买菜误指向多多自提与大包装校准误判；单菜比价头部与 6 平台报价严格对齐口径。
  2. **小票容器单位校准生效**（[pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py)）：
     - `_calibration_for` 补齐 `盒/袋/份/瓶/罐/包/把/条/根` 映射到标准零售规格克重，「嫩豆腐 1盒 ¥2.50」等真实小票实测价稳定命中 `user_calibrated`。
  3. **LLM 容灾、AI 意图与高德定位透传修复**（[llm.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm.py)）：
     - 畸形 JSON 纳入容灾熔断切换链；冰箱创编先校验再写缓存；严格区分「想吃 XX」与「冰箱剩 XX」防误扣库存；`AIInspireRequest` 支持透传高德 `city/poi_name/district/lat/lng`。
  4. **小程序分批复制、单菜抽屉分组与榜单防脏读**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 买菜页三个批次筛选态均保留对应批次的「复制清单」按钮，最低价胶囊与搜购接力严格遵循即时达/次日自提模式；单菜比价抽屉分组展示即时达（同步呈现包装价与含运费实付）与次日自提；冰箱/实价变更自动失效性价比榜单缓存防脏读。
- **验收结果**：
  - `pytest`：**160/160 PASS** (3.13s，新增 18 项专项回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检：**19/19 PASS** (6.09s，0 报错)
- **下一轮目标（Round 10）**：让 `/api/v1/recipes/best-value` 支持 `menu_id` 联动独立共享菜单冰箱库存 + 抽离小程序公共高德定位选点组件 `LocationPickerSheet.vue`（消除两页重复代码）+ 补齐跨单位同食材智能合单（如番茄 `g` 与 `个` 合并买包不重复）。

---

## Round 10（2026-12-03 03:35 ~ 03:43）— 跨单位同食材合单 + 共享菜单冰箱联动榜单 + 公共高德选点组件抽离完成
- **健康监测**：8000 端口持续在线（0 错误，1,240 道菜谱可用，19 项 E2E 总耗时仅 5.11s）。
- **核心交付**：
  1. **跨单位同食材智能合单 & 共享菜单 `menu_id` 联动性价比榜单**（[engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - `merge_grocery` 支持按规范食材名 + 可换算重量/计数单位智能合单（如 `沙瓤番茄 300g` 与 `番茄 2个` 自动合并为 `620g` 并按单包装规格准确算包、按需购量分摊单菜成本，杜绝重复买包；不可换算单位安全保留独立条目）。
     - `GET /api/v1/recipes/best-value` 新增可选 `menu_id` 参数，严格校验成员权限（非成员 403 / 不存在 404）并读取对应共享菜单冰箱库存计算覆盖率与性价比分。
  2. **公共高德定位组件抽离 & 共享菜单榜单联动**（[LocationPickerSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/LocationPickerSheet.vue) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts)）：
     - 菜单页与买菜页统一复用 `LocationPickerSheet.vue`（高德 POI 防抖搜索 + GPS + 地图选点 + 最近地点 + 热门城市 + 底部安全区），两主页面净减 **400 行** 代码，微信产物减少 **4.2 KB**。
     - 性价比榜单请求自动携带当前协同菜单 `menu_id`，切换菜单自动清空旧缓存并防并发旧响应覆写。
- **验收结果**：
  - `pytest`：**169/169 PASS** (3.56s，含新增 9 项专项回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（总包 380K）
  - E2E 全链路巡检：**19/19 PASS** (5.11s，0 报错)
- **下一轮目标（Round 11）**：升级「家庭健康/营养画像（低脂高蛋白/控糖/清淡老人儿童友好/忌口一键过滤 + 每元蛋白质性价比指标）」与「一人食/深夜快手 10 分钟模式」，进一步拓宽日常晚餐决策场景。

---

## Round 11（2026-12-03 04:05 ~ 04:12）— 每元蛋白质性价比 + 家庭饮食目标筛选 + 一人食快手场景完成
- **健康监测**：8000 端口持续在线（0 错误，1,240 道菜谱可用，20 项 E2E 全通过耗时仅 6.21s）。
- **联网调研**：对标减脂/控糖/一人食人群「每元蛋白质克数 (`g/元`)」与快捷饮食目标筛选设计。
- **核心交付**：
  1. **每元蛋白质性价比引擎 & 家庭饮食目标过滤**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - 为全部菜品自动估算整菜蛋白质克数（`estimated_protein_grams`）、每元蛋白质性价比（`protein_per_rmb`，实测最高可达 `4.25g/元`）及 `dietary_tags`（高蛋白 / 控糖低碳 / 老少皆宜 / 15分钟快手）。
     - 性价比榜单与排菜引擎全面支持 `dietary_goal`（`high_protein` 按每元蛋白降序、`low_carb` 过滤高糖碳水、`gentle_family` 过滤辛辣重口、`solo_quick` 聚焦一人份快手），并新增 `solo_quick` 一人食场景预设。
  2. **小程序人群快筛、蛋白角标与个人饮食目标偏好**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 菜单页顶部新增「🥢 一人食」预设，性价比优选区新增「全部 / 💪 高蛋白省钱 / 🥗 控糖低碳 / 👶 老少清淡 / ⚡ 快手一人食」二级筛选胶囊，卡片醒目标注 `g蛋白/元` 与饮食标签。
     - 「我的」页偏好抽屉新增家庭饮食目标单选（持久化并自动联动下次排菜、换一桌与榜单）。
- **验收结果**：
  - `pytest`：**174/174 PASS** (3.81s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**20/20 PASS** (6.21s，Case 20 实测最高 `4.25g/元`，0 报错)
- **下一轮目标（Round 12）**：升级「多人协同点菜微信分享直连（好友点开分享卡片自动识别邀请码加入同一菜单）」+ 常用省钱菜篮子/常购模板一键复购 + 同步更新 README 与 DevOps 配置自检。

---

## Round 12（2026-12-03 04:35 ~ 04:42）— 常购省钱菜篮子模板 + 微信协同动态分享 + README/CI同步完成
- **健康监测**：8000 端口持续在线（0 错误，1,240 道菜谱可用，21 项 E2E 全通过耗时仅 7.16s）。
- **核心交付**：
  1. **常购省钱菜篮子 CRUD 与 3 套内置起手模板**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - 新增 `GET/POST/DELETE /api/v1/baskets`，支持按 `openid` 隔离保存/复用/删除常购省钱菜篮子，并内置 3 套精选高性价比起手模板（含两人¥28下饭经典篮、极省高蛋白健身篮、15分钟双人快手篮）。
  2. **小程序菜篮子一键复购 & 微信协同点菜动态分享**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 菜单页新增「🧺 菜篮模板」快捷入口，支持 1 秒收藏当前桌或一键复用模板直达买菜 Tab 6 平台比价。
     - 微信好友与朋友圈分享动态携带今日前两道菜、最低即时达含运费实付估价与协同邀请码，好友点开兼容 `invite` / `invite_code` 自动入桌。
  3. **README 与 CI 流水线全面同步**（[README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) · [.github/workflows/ci.yml](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/.github/workflows/ci.yml)）：
     - 文档补齐 6 平台比价、性价比与蛋白榜单、常购菜篮子、微信开发者工具导入与 21 项 E2E 巡检指引；CI 显式执行全部 `backend/tests`、`vue-tsc` 与 `build:mp-weixin`。
- **验收结果**：
  - `pytest`：**178/178 PASS** (3.53s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**21/21 PASS** (7.16s，Case 21 实测 3 套内置模板 + 自定义菜篮创建/查询/清理全绿，0 报错)
- **下一轮目标（Round 13）**：扩展菜谱库覆盖更多地方风味与低成本时令快手菜（精校种子 40 → 60 道，覆盖川湘粤东北鲁苏浙夜宵/汤煲/减脂主食）+ 增强多平台买菜比价的「满减券/会员免邮开关」（如叮咚绿卡/小象会员/盒马X会员免运费模拟对比），让比价结果更贴合真实下单实付！

---

## Round 13（2026-12-03 05:05 ~ 05:15）— 平台会员免邮与满减红包到手价引擎 + 60道精校种子菜谱完成
- **健康监测**：8000 端口持续在线（0 错误，总菜谱库扩容至 **1,260 道** / 精校种子 **60 道**）。
- **联网调研**：梳理 2025–2026 叮咚绿卡、盒马 X 会员、美团小象神券、朴朴超级会员、京东七鲜 PLUS 免运费与折扣叠加权益规则。
- **核心交付**：
  1. **会员免邮 & 满减红包到手价核算引擎**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)）：
     - `POST /api/v1/grocery` 新增 `member_platforms` 与 `platform_coupons`（0~50 元强校验），同步应用于 6 平台单单结算与双平台拆单决策，输出 `member_benefit_applied / coupon_discount_amount / benefit_summary`（Case 22 实测盒马会员叠券省 ¥11.22，一站购 ¥9.06 / 拆单 ¥8.77）。
  2. **多平台精校种子菜谱库扩容至 60 道 + 16 种新包装规格**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py)）：
     - 原 40 道逐字节不变，追加 20 道覆盖川湘粤东北江浙/高蛋白减脂/暖胃汤煲的爆款家常菜（粤式滑蛋虾仁、香煎黑椒鸡胸肉、香煎柠檬巴沙鱼柳、白萝卜玉米排骨汤、皮蛋瘦肉粥等），补齐 16 项生鲜零售规格，240 条六平台报价全对齐。
  3. **小程序买菜页上线「🎫 我的会员与红包」实时重算条**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 支持持久化勾选 6 家平台会员/神券，轻震即实时重算上方最省方案与平台排序，平台卡展示翠绿权益优惠摘要。
- **验收结果**：
  - `pytest`：**189/189 PASS** (4.01s，新增 11 项会员叠券测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**22/22 PASS** (7.73s，0 报错)
- **下一轮目标（Round 14）**：支持买菜页「手填自定义神券金额」（如小象刚领了满39减8元券一键填入实时比价）+ 「一键把当前桌导出为微信买菜接龙/情侣分工清单（谁去买菜 + 谁负责备菜炒菜）」+ 同步刷新 Web H5 预览台对齐会员免邮模拟与菜篮子模板。

---

## Round 14（2026-12-03 05:35 ~ 05:43）— 自定义手头红包叠算 + 开饭分工抽签接龙 + Web H5与端侧6平台同步完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用，22 项 E2E 全通过耗时仅 6.54s）。
- **核心交付**：
  1. **小程序手填手头红包叠算 & 情侣/合租开饭分工抽签接龙**（[mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 买菜页支持为 6 家平台任意填写手头红包/满减券（快捷加额 `+¥3/+¥5/+¥8/+¥10`、手填 0~50 元与一键清零，本地持久化），叠加会员权益即时重算最省方案与排序。
     - 菜单页新增「🎲 开饭分工抽签」（随机分配买菜担当 / 掌勺大厨 / 洗碗扫尾）与一键复制微信群开饭接龙文案（含今日菜单、最省平台预估实付、比外卖立省金额与本轮分工）。
  2. **Web H5 预览台对齐 Round 11~13 全能力**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 同步支持 6 平台会员免邮勾选、5 种饮食目标快筛与每元蛋白展示、以及 3 套官方/自存省钱菜篮子一键复用。
  3. **个人端侧买菜脚本 6 平台扩展**（[local_cart_agent_stub.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/local_cart_agent_stub.py) · [test_v1_complete.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_v1_complete.py)）：
     - CLI `--platform` 扩充至全部 6 平台并支持 `--city` 与 `--member-platform`，干跑实测朴朴深圳会员实付 ¥16.83 且严格保持「付款前停止」安全提示。
- **验收结果**：
  - `pytest`：**199/199 PASS** (4.39s，新增 10 项端侧导出与 CLI 测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检：**22/22 PASS** (6.54s，0 报错)
- **下一轮目标（Round 15）**：上线「🛒 第 7 渠道/线下菜市场实测比价位 (`market` 本地菜市场/农贸早市，0 运费自提对照) + 小红书/大众点评/下厨房风格一键导入私房菜谱增强（支持粘贴任意文字/笔记一键结构化入库并立刻参与 6~7 平台买菜比价！）」

---

## Round 15（2026-12-03 06:05 ~ 06:16）— 小红书/大众点评/下厨房笔记一键解析导入菜谱与私房管理完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用，23 项 E2E 全通过耗时仅 7.51s）。
- **联网调研**：对标小红书菜谱文案一键粘贴解析食材与买菜清单的合规无爬虫交互方案与模糊量词容错设计。
- **核心交付**：
  1. **多平台笔记一键解析入库与私房菜谱 CRUD**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [llm.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm.py) · [store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - 新增 `POST /api/v1/recipes/import-note`、`GET /api/v1/recipes/private`、`DELETE /api/v1/recipes/private/{recipe_id}`；支持小红书/大众点评/下厨房/私房笔记一键粘贴解析（在线 LLM 优先 + 离线中文规则解析兜底，自动映射食材类别与参考单价），入库后即刻参与 6 大平台买菜比价、性价比评分与同事务加入协同菜单。
  2. **小程序「📝 导入笔记」抽屉与「我的」页私房菜谱管理**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 菜单页快捷区与菜谱库均支持打开「📝 导入笔记」，提供 4 来源选择、主动剪贴板粘贴（完全符合微信隐私规范）与一键填入番茄肥牛滑蛋示例，解析预览后可一键加入今晚菜单或直达 6 平台比价。
     - 「我的」页新增私房与导入菜谱管理抽屉，支持查看来源/热量、一键加菜与确认删除。
- **验收结果**：
  - `pytest`：**207/207 PASS** (4.19s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**23/23 PASS** (7.51s，Case 23 实测 5 种食材、3 步解析与六平台结算估价和清理全通过，0 报错)
- **下一轮目标（Round 16）**：上线第 7 渠道对照「🥬 附近菜市场/农贸早市（按需称重不凑整包、0 运费自提对照）」让用户直观对比「线上买菜平台整盒装 vs 线下菜市场散称」，并增强菜谱筛选支持按「我的私房/导入笔记」一键浏览！

---

## Round 16（2026-12-03 06:35 ~ 06:43）— 线下菜市场散称对照 + 高德周边农贸市场一键导航 + 私房菜谱库筛选完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用，24 项 E2E 全通过耗时仅 6.61s）。
- **联网调研**：核验高德 Web 服务 `v3/place/around` 周边菜市场检索与微信小程序 `uni.openLocation` 的 GCJ-02 原生坐标系对接规范。
- **核心交付**：
  1. **线下菜市场按需散称对照 & 高德周边农贸市场接口**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [collector.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/collector.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - `POST /api/v1/grocery` 新增 `wet_market_benchmark`（扣除冰箱库存后的按需散称总价 vs 最优即时达实付，省满 ¥4 推荐顺路逛菜市场，否则提示线上送上门更省时间）。
     - 新增 `GET /api/v1/location/nearby-markets`（支持高德周边搜索 + 15 城 30 点 GCJ-02 离线兜底与直线距离排序）。
     - `GET /api/v1/recipes` 支持 `source_type=private|oss` 筛选。
  2. **小程序菜市场散称对照条、一键地图导航与私房菜筛选**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [platform.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/utils/platform.ts) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 买菜页主卡下方展示菜市场散称估价与决策建议，展开可查看附近农贸市场距离与地址并一键调用 `uni.openLocation` 微信地图导航（H5 优雅降级复制地址）。
     - 菜谱库新增「📖 我的私房/导入」快捷筛选胶囊。
- **验收结果**：
  - `pytest`：**218/218 PASS** (4.26s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**24/24 PASS** (6.61s，Case 24 实测散称 ¥36.19 / 即时达 ¥40.86，附近菜市场 4 个，0 报错)
- **下一轮目标（Round 17）**：上线「📊 本周自炊省钱趋势统计 + 菜谱批量智能调价/平替一键应用到整桌菜单（点击单菜平替建议中的替代食材可直接一键替换并重算整桌 6 平台采购单！）」+ 中段全库代码与 UX 深度交叉审计。

---

## Round 17（2026-12-03 07:05 ~ 07:12）— 食材平替一键重算6平台账单闭环 + 中段全库深度审计完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用，25 项 E2E 全通过耗时仅 6.95s）。
- **核心交付**：
  1. **实时食材平替与 6 平台/冰箱联动重算引擎**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)）：
     - `POST /api/v1/grocery` 新增 `ingredient_substitutions`（支持按 ID/规范名替换），替换后自动与同桌菜主料合单并扣减冰箱库存，实时重算 6 平台实付、拆单与菜市场散称价，返回 `substituted_from` 与 `applied_substitutions_savings`（Case 25 实测鸡腿肉合单仅买 1 盒，即时达立省 **¥40.54**）。
  2. **小程序单菜抽屉一键平替与买菜页一键还原**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 菜单页「📊 比价/平替」抽屉支持一键平替、撤销与直达买菜页；买菜页展示实省金额、替换项数、「平替自」标签及一键恢复原食材。
  3. **中段多池深度交叉审计发现（锁定为 Round 18~19 专项清零）**：
     - (P0 性能) 叠券双平台拆单 DFS 缺少状态预算上限，周计划 25~40 食材叠大额券时可能超时 -> 加状态上限 + 贪心回退。
     - (P0 安全) `llm/config` 禁止 SSRF 任意内网 URL；私房菜按 `openid` 隔离防止跨用户误删；笔记解析 0 食材禁止入库。
     - (P1 边界) 修复 `engine.py` 高德天气 `live_weather_source == "amap"` 暖胃加权与旧缓存丢 `micro_area_factor`、离线菜市场按 `radius` 过滤防返回 600km 跨省点位、无 Key 请求 Open-Meteo 前做 GCJ-02→WGS-84 转换。
     - (P1 一致性) 将会员/红包透传至盲盒、单菜比价与 AI 点菜，拆单更省时外卖/菜市场对比同步取更低实付，动态展示真实送达时长替代写死文案。
- **验收结果**：
  - `pytest`：**230/230 PASS** (4.45s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**25/25 PASS** (6.95s，0 报错)
- **下一轮目标（Round 18）**：清零中段审计全部 P0 性能与安全隐患（拆单 DFS 节点预算与贪心回退、私房菜 `openid` 隔离、防 SSRF URL 校验、禁 0 食材笔记入库）+ 修复高德天气/跨省菜市场/GCJ-02 边界 Bug。

---

## Round 18（2026-12-03 07:35 ~ 07:45）— 清零全部P0性能、安全（SSRF/私房菜隔离）与高德LBS边界缺陷完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用，25 项 E2E 全通过耗时仅 7.68s）。
- **核心加固**：
  1. **【P0 性能】叠券拆单算法有界防超时 + 拆单对照统一**（[engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)）：
     - 双平台叠券拆单 DFS 每对限 4,000 节点，超过 16 项自动走多起点贪心 + 单步交换局部搜索；实测 30/40 项叠满 5 会员+大额券分别仅需 **10.1 ms / 28.1 ms**。推荐拆单时，菜市场与外卖对比统一采用更低的拆单实付基准。
  2. **【P1 边界】高德天气暖胃加权、GCJ-02 转 WGS-84 与 25 城 50 点菜市场防跨省**（[engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [collector.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/collector.py)）：
     - 高德雨雪天气正常触发暖胃加权，旧缓存保留 `micro_area_factor`；请求 Open-Meteo 前转换 GCJ-02→WGS-84；离线菜市场扩至 25 城 50 点并严守距离阈值，不再跨省返回 600km 外市场。
  3. **【P0 安全】私房菜 `openid` 隔离 + 防 SSRF/DNS 重绑定 + 拦截 0 食材空笔记**（[store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [llm.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - `custom_recipes` 无损补齐 `owner_openid` 隔离读写删（兼容历史无主与协同菜单）；`PUT /api/v1/llm/config` 严格校验协议、DNS 解析全部 IP 并绑定请求 IP 防 SSRF/DNS 重绑定（仅 `ollama` 允许回环）；纯闲聊/乱码/虚构食材笔记返回 400 且不污染数据库。
- **验收结果**：
  - `pytest`：**257/257 PASS** (5.30s，含新增 27 项性能、LBS 与安全专项测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检：**25/25 PASS** (7.68s，0 报错)
- **下一轮目标（Round 19）**：统一全站跨页会员与红包口径（将 `member_platforms` & `platform_coupons` 透传至盲盒挑战、单菜比价与 AI 一句话点菜，彻底消除跳页价格跳变）+ 修复顶部动态配送时效文案与按周排菜日程分批采购。

---

## Round 19（2026-12-03 08:05 ~ 08:11）— 全站跨页会员红包口径统一 + 按周日程智能分批 + 动态送达时效完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用，25 项 E2E 全通过耗时仅 6.78s）。
- **核心升级**：
  1. **全站跨页会员免邮与手头红包口径 100% 统一**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [llm.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm.py) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 盲盒挑战、单菜比价与 AI 一句话点菜统一接收并透传 `member_platforms` 与 `platform_coupons`（含 LLM 缓存键隔离），彻底消除从菜单跳到买菜页的价格跳变；单菜比价抽屉同步展示翠绿 `🎫` 优惠摘要。
  2. **按周排菜日程智能分批采购 (`recipe_day_map`) & 动态配送时效**（[engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 周计划按每道菜最早食用日分批：周一/周二的鲜鱼与绿叶菜稳妥留在 `buy_now`，周三及以后的易坏鲜菜划入 `midweek_topup`，未传日程时沿用保质期规则。
     - 买菜页消除写死的「30 分钟」文案，动态读取最优即时达平台的 `delivery_eta_label`（含雨雪天顺延），并在批次筛选态清晰展示当前批次项数与估算小计。
- **验收结果**：
  - `pytest`：**274/274 PASS** (5.09s，含新增 17 项跨页口径与日程分批测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检：**25/25 PASS** (6.78s，0 报错)
- **下一轮目标（Round 20）**：上线「📈 7日/月度自炊省钱可视化账单图（纯 CSS/Canvas 轻量零依赖图表，展示每周买菜花费 vs 外卖估算、累计省钱趋势与常用省钱平台排行）」+ 抽离菜单页盲盒/比价子组件保持小程序代码清晰精炼！

---

## Round 20（2026-12-03 08:35 ~ 08:42）— 近7日/月度自炊省钱可视化周报 + 菜单页组件化抽离完成
- **健康监测与包体积**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用）；`miniapp/dist/build/mp-weixin` 总大小 **460K**（仅为微信 2MB 上限的 22%）。
- **核心交付**：
  1. **近 7 日/月度自炊省钱周报接口**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - 新增 `GET /api/v1/analytics/savings-report`（支持 `days=7..30`，按 `openid` 与东八区日期连续补零统计每日买菜花费、同等外卖估算、立省金额，以及周/月汇总、餐均花费和常做拿手菜 TOP3）。
  2. **小程序「我的」页零依赖纯 CSS 省钱双柱周报图**（[profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)）：
     - 展示趣味省钱总结、近 7 天/30 天双省钱胶囊、纯 CSS 双柱对比图（暖陶橙花费 vs 翠绿立省）及常做拿手菜 TOP3，开饭打卡后自动同步刷新。
  3. **菜单页两大复杂抽屉组件化抽离**（[DishCompareSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/DishCompareSheet.vue) · [BlindBoxSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/BlindBoxSheet.vue) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - `index/index.vue` 由 2,892 行精简至 2,353 行（**净减 539 行**），完整保留单菜 6 平台比价/平替与 5 主题盲盒全部功能及安全区样式。
- **验收结果**：
  - `pytest`：**279/279 PASS** (5.70s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（460K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**26/26 PASS** (6.91s，Case 26 实测 7 日连续柱状图、自炊 3 顿省 ¥113.00、番茄炒蛋第一，0 报错)
- **下一轮目标（Round 21）**：上线「🔍 菜谱库多维高级筛选（预算上限 / 烹饪时间 ≤15 分钟 / 菜系川湘粤家常 / 仅看高蛋白或控糖 + 按性价比/最快/最低价排序）」与「🛒 买菜页单品价格异动/凑单神器推荐面板」，进一步打磨核心选菜与凑单体验。

---

## Round 21（2026-12-03 09:05 ~ 09:14）— 智能免运费凑单神器（倒省提示）+ 1,260道菜谱多维筛选排序完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用，27 项 E2E 全通过耗时仅 8.35s）。
- **核心交付**：
  1. **智能免运费凑单神器 (`FreeShippingFiller`)**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 精准按各即时达平台包装实付差额匹配刚需低价凑单品（过滤采购单已有项），精确算出免邮净额外花费 `net_extra_cost`（实测差 ¥3.20 时加一盒金针菇可免运费并**倒省 ¥0.30**），小程序以翠绿「🔥 凑单倒省」胶囊展示并支持轻震一键复制搜索词。
  2. **1,260 道菜谱多维高级筛选与排序**（[main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - `GET /api/v1/recipes` 新增 `max_minutes`、`cuisine`、`sort_by`（`fastest` / `tastiest` / `cheapest`）与 `offset` 分页；小程序菜谱库抽屉上线 4 种排序与「⚡ ≤15分钟」快筛胶囊并展示每道菜烹饪耗时与口味分。
- **验收结果**：
  - `pytest`：**286/286 PASS** (5.36s，含新增 7 项测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**27/27 PASS** (8.35s，Case 27 全通过，0 报错)
- **下一轮目标（Round 22）**：上线「🔥 季节/时令菜谱推荐（按当前 12 月冬季/当前定位气候自动优先推荐暖胃应季菜 + 时令特价食材标签）」+ 同步刷新 Web H5 预览台对齐免运费凑单神器、线下菜市场散称、笔记导入与 7 日省钱周报。

---

## Round 22（2026-12-03 09:35 ~ 09:43）— 时令菜谱/应季低价食材引擎 + Web H5 预览台全功能对齐完成
- **健康监测**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用，28 项 E2E 全通过，Web H5 `203,142B` 语法零报错）。
- **核心交付**：
  1. **时令食材与应季暖胃菜谱引擎**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)）：
     - 新增 `GET /api/v1/seasonal/highlights`（支持按东八区当前月份或 `month=1..12` 参数返回当季应季食材清单与推荐暖胃/清爽时令菜）。
     - 为 `DishValueDetails` 与 `MergedGroceryItem` 透出 `seasonal_tag` 应季特价标签，并为 `GET /api/v1/recipes/best-value` 新增 `seasonal_only=true` 仅看当季应季过滤。
  2. **小程序菜单页 & 买菜页时令感知上线**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [types/api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts)）：
     - 菜单页高性价比推荐区新增时令提示与「🌿 仅看当季应季」切换开关，菜单菜品卡与买菜清单食材行统一展示翠绿色 `seasonal_tag` 时令徽章。
  3. **Web H5 预览台全能力同步对齐**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 完整同步近期新增能力：智能免运费凑单倒省推荐、线下菜市场散称基准与高德附近菜市场入口、小红书/大众点评合规笔记导入，以及纯 CSS 近 7 日省钱双柱周报图（内联脚本经 `node --check` 零报错验证）。
- **验收结果**：
  - `pytest`：**294/294 PASS** (5.51s，含新增 8 项时令引擎与接口测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**28/28 PASS** (12.87s，Case 28 实测冬季食材 14 种、推荐 4 道，当季榜单与采购标签全通过，0 报错)
- **下一轮目标（Round 23）**：从 `miniapp/src/pages/index/index.vue` 抽离 `RecipeCatalogSheet.vue` 与 `NoteImportSheet.vue`（进一步瘦身主页面至 <1,500 行，提升维护性与包可读性），并优化买菜清单批量快捷调价 / 货架分区排序体验。

---

## Round 23（2026-12-03 10:05 ~ 10:19）— 平台屏蔽/偏好比价 + 同斤两每斤折算价 + 超市货架动线分区 + 批量调价 + 菜单页再抽离
- **健康监测与包体积**：8000 端口持续健康在线（0 错误，1,260 道菜谱可用）；`miniapp/dist/build/mp-weixin` 总大小 **496K**（远低于微信 2MB 主包上限）。
- **核心交付**：
  1. **后端比价内核与批量校准升级**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_platform_prefs_and_unit_price.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_platform_prefs_and_unit_price.py)）：
     - `GroceryListRequest` 与 `DishCompareRequest` 新增 `disabled_platforms` / `preferred_platforms`，屏蔽后精准重算单平台最优、双平台拆单、单品极值与菜市场基准，全部即时达被屏蔽时自动安全兜底；偏好平台在 ¥0.50 价差内优先推荐且保持真实报价。
     - `MergedGroceryItem` 新增 **同斤两统一折算均价**（`unit_price_per_500g`、`unit_price_label` 如 `约 ¥6.80/斤`、`platform_unit_prices_per_500g`）与 **五类标准超市货架动线字段**（`aisle_id` / `aisle_label` / `aisle_order` 1..5：蔬菜果蔬 → 肉禽蛋奶 → 水产海鲜 → 豆菌菇类 → 粮油调料）。
     - 新增 `POST /api/v1/prices/calibrate/batch`（单次 1–40 项批量校准，复用 OpenID 与容错逻辑）。
  2. **小程序买菜页四大交互升级**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 上线「⚙️ 常用平台筛选 / 偏好星标 / 隐藏未开通平台」持久化控制条，屏蔽即实时重算最优方案。
     - 支持「🛒 按货架动线分区」与「📋 普通清单」一键切换，各区折叠计数，已购项组内自动沉底置灰划线。
     - 食材行透出 `unit_price_label` 每斤折算均价徽章，并上线「⚡ 批量校准价格模式」（多行实付连续录入 + 超过 ¥500 异常价二次确认防呆 + 一键保存全部校准）。
  3. **菜单页两大抽屉组件化再瘦身**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [RecipeCatalogSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeCatalogSheet.vue) · [NoteImportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/NoteImportSheet.vue)）：
     - 将菜谱库抽屉（331 行）与合规笔记导入抽屉（394 行）无损抽离，`index/index.vue` 由 2,446 行缩减至 **2,046 行（净减 400 行）**。
- **验收结果**：
  - `pytest`：**303/303 PASS** (5.70s，含新增 9 项平台偏好、每斤折算价、货架分区与批量校准测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（496K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**29/29 PASS** (8.14s，Case 29 实测批量校准 6 项、屏蔽后叮咚胜出、每斤折算价与货架动线全通过，0 报错)
- **下一轮目标（Round 24）**：扩充精品种子菜谱 **60 → 80 道**（补强冬季暖胃砂锅/炖汤、一人食快手晚饭、高蛋白减脂便当与平价下饭硬菜）+ 同步补齐新增食材零售包装规格与营养密度标注 + 校验 `deploy/` 部署配置与所有新端点/限流参数对齐。

---

## Round 24（2026-12-03 10:35 ~ 10:46）— 精选菜谱扩至 80 道（全库 1,280 道）+ 厨房实战体验升级 + 云原生部署加固
- **健康监测与包体积**：8000 端口持续健康在线（已自动热重载至 **1,280 道菜谱**，0 错误）；`miniapp/dist/build/mp-weixin` 总大小 **512K**（远低于微信 2MB 主包上限）。
- **核心交付**：
  1. **精品种子菜谱扩充 60 → 80 道 & 包装价表补全**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py) · [test_seed_recipes_80.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_80.py)）：
     - 新增 20 道高频平价家常精选（8 道冬季暖胃砂锅/炖汤、6 道高蛋白省钱打工人晚餐、6 道平价下饭硬菜与一人食快手），菜名与 ID 全局唯一。
     - 补齐老豆腐、肥牛卷、鸡腿肉、魔芋结、巴沙鱼、腊肠、鲫鱼、咸蛋黄、泡菜、鸡蛋干等零售包装与参考价，80 道精品菜全部通过六平台正向报价与每斤折算价校验。
  2. **小程序烹饪页厨房实战体验升级**（[cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue)）：
     - 上线顶部步骤完成总进度条与动态剩余耗时看板（100% 自动转翠绿）。
     - 多计时器支持「+1分」「+3分」快速加时与震动开关（轻触反馈 + 到点强震 + 卸载清理）。
     - 大字厨房模式新增底部防误触超大步骤按钮与「🧂 本顿用料用量快查」可折叠面板；开饭打卡前上线「🎉 一键扣减冰箱库存预览」弹层（支持按项勾选与预计比外卖立省提示）。
  3. **云原生与运维部署配置现代化**（[Dockerfile](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/deploy/Dockerfile) · [docker-compose.yml](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/deploy/docker-compose.yml) · [cloudrun.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/deploy/cloudrun.json) · [nginx.conf](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/deploy/nginx.conf) · [test_deploy_configs.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_deploy_configs.py)）：
     - 对齐 Python 3.12-slim、非 root 用户、单 worker + SQLite WAL 持久化卷、仅传入真实读取的环境变量（零硬编码密钥）、微信云托管 8000 端口与 `/health` 探针，以及 Nginx 60s AI 代理超时、gzip 与安全响应头。
- **验收结果**：
  - `pytest`：**332/332 PASS** (6.41s，含新增 24 项菜谱校验与 5 项部署配置测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（512K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**29/29 PASS** (8.51s，`recipes=1280`，0 报错)
- **下一轮目标（Round 25）**：修复 `orchestrate_timeline` 阶段排序中部分煲炖节点可能排在同道菜备料节点之前的问题 + 上线「📊 一键生成家庭买菜比价战报文案 / 群接龙比价单」与 Web H5 预览台对齐 Round 23/24 新特性（平台屏蔽/偏好、每斤折算价、货架分区与 80 道精品菜）。

---

## Round 25（2026-12-03 11:05 ~ 11:16）— 多菜并行时间线 DAG 严格防倒挂 + 家庭买菜比价战报 & 跨平台每斤价横比 + Web H5 全面对齐
- **健康监测与包体积**：8000 端口持续健康在线（1,280 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **524K**（仅占微信 2MB 主包上限的 25%）；Web H5 预览台 `225,197B` 零语法错误。
- **核心交付**：
  1. **多菜并行时间线 DAG 拓扑防倒挂 + 家庭买菜战报文案**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [test_timeline_dag_and_share_report.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_timeline_dag_and_share_report.py) · [test_v1_complete.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_v1_complete.py)）：
     - 重构 `_build_timeline`，严格保障同一道菜内步骤按原菜谱依赖顺序推进（绝不出现先炖煮后备料），同时在炖煮/蒸制免看管期间跨菜并行安排其他菜备料，实测 Case 5 省时 14 分钟、Case 30 炖汤+快炒组合省时 **31 分钟**。
     - `GroceryListResponse` 新增 `share_battle_report_text`，自动生成含 6 平台最优比价/拆单实付、省钱亮点与 5 大货架动线分区的微信群比价战报文案。
  2. **小程序买菜页比价战报双模式 + 跨平台每斤价横比**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 新增「📊 比价战报」弹窗，支持 **「省钱战报版」** 与 **「微信群拼单接龙精简版」** 一键切换预览与轻震复制。
     - 待购食材的 `约 ¥X/斤` 徽章支持点击展开 **跨平台每斤折算价横比条**，高亮全部并列最低价平台。
  3. **Web H5 预览台全功能对齐**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 完整同步时令食材条与「🌿 仅看当季应季」开关、平台屏蔽/星标持久化重算、超市货架动线分区切换、每斤折算价、批量校准价格与家庭比价战报一键复制（内联脚本 `node --check` 0 报错）。
- **验收结果**：
  - `pytest`：**420/420 PASS** (6.83s，新增 88 项全量 80 菜谱时间线拓扑与战报回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（524K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**30/30 PASS** (8.58s，Case 30 验证同菜步骤 0 倒挂、并行省时 31 分钟、6 平台战报与 5 货架分区全通过，0 报错)
- **下一轮目标（Round 26）**：全链路性能与 SQLite 基准压测优化（重点剖析 `best-value`、`plans/generate`、`grocery/list` 在 1,280 道菜谱下的 P95 耗时，通过热点索引/内存缓存将 `best-value` P95 压至 <50ms 并新增性能防回归基准测试）+ 小程序高德位置与买菜联动首屏加载骨架屏/并发去重优化。

---

## Round 26（2026-12-03 11:35 ~ 11:48）— 200 倍热点接口提速（强一致版本化缓存）+ 小程序并发 GET 去重 & SWR 秒开
- **健康监测与包体积**：8000 端口持续健康在线（1,280 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **528K**（仅占微信 2MB 主包上限的 26%）。
- **核心交付**：
  1. **后端 SQLite 读调优 + 事务内写版本号强一致缓存**（[store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_performance_and_cache.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_performance_and_cache.py)）：
     - 启用 SQLite `temp_store=MEMORY`、`cache_size=-16000`、`mmap_size=128MB`，并在同一写事务内原子自增 `recipe_version` / `price_version` / `fridge_version`（按 Store/用户/全部查询参数严格隔离，价格校准、冰箱变动与私房菜增删立即失效，零脏读）。
     - **8000 端口实测 1,280 道菜谱热态 P50 对比**：
       - `GET /api/v1/recipes/best-value`：**285.8 ms → 1.3 ms（220× 提速）**
       - `GET /api/v1/seasonal/highlights`：**262.0 ms → 1.2 ms（218× 提速）**
       - `GET /api/v1/recipes?sort_by=cheapest`：**59.7 ms → 6.0 ms（10× 提速）**
       - `POST /api/v1/plans/generate`：**190.4 ms → 136.3 ms（-28%）**
  2. **小程序网络层并发去重 + 首页 SWR 秒开**（[request.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/utils/request.ts) · [offlineCache.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/utils/offlineCache.ts) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts)）：
     - `request.ts` 实现并发 `GET` 自动合并去重（按 URL + 归一化参数 + `x-wx-openid` 隔离，写请求与 `skipDedup` 直通网络）。
     - `offlineCache.ts` 新增带 `updatedAt` TTL 判断与按前缀精准清理；`mealStore.ts` 为性价比榜单、应季提示与城市列表落地 SWR 秒开（先回填本地缓存再静默刷新，校价/冰箱/私房菜变动立即清除并阻止旧请求回填）。
- **验收结果**：
  - `pytest`：**434/434 PASS** (12.96s，含新增 14 项性能基准、跨用户隔离与零脏读测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（528K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**30/30 PASS** (0 报错)
- **下一轮目标（Round 27）**：执行多视角只读深度审计（针对 Round 19~26 全部核心前后端、部署与微信合规点，优先使用 `codex` 只读席位与 `google` 池交叉复核）并当轮定位修复所有实锤 P0/P1 隐患。

---

## Round 27（2026-12-03 12:05 ~ 12:24）— 三路深度只读审计 + 全栈安全/缓存/微信合规 P0-P2 集中清零
- **健康监测与包体积**：8000 端口持续健康在线（1,280 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **532K**（仅占微信 2MB 主包上限的 26%）。
- **核心交付**：
  1. **三路并发只读深度审计**：分别从「后端缓存与算法」、「小程序并发与微信合规」、「全栈安全与部署」三个维度完成源码级审阅与内存复现，精准定位多处 P0/P1/P2 隐患（LLM 凭据防转移、无主私房菜删除越权、共享菜单时间线漏房主私房菜、极端浮点 500、城市/平台切换旧快照误回填、批量调价超 40 项截断、Nginx AI 限流漏口与外部 OpenID 伪造风险等）。
  2. **后端安全、权限与算法集中修复**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [llm.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_r27_audit_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r27_audit_fixes.py)）：
     - `PUT /api/v1/llm/config` 支持 `WANFAN_ADMIN_TOKEN` 管理员鉴权，修改 `base_url` 时严禁沿用旧 `api_key`；收紧 Ollama 回环端口至默认 `11434`/运维指定地址；脱敏 `GET /api/v1/llm/pools` 上游错误。
     - `POST /api/v1/timeline` 支持 `menu_id` 成员校验并解析房主私房菜；拒绝普通用户删除无主历史私房菜 (`owner_openid=""`)；限制 `pack_size`/`pack_price`/`total_cost` 有限合理范围并保护历史脏数据聚合不 500。
     - 修复未覆盖平台校准价污染汇总与菜市场散称、会员叠券凑单净差精度、战报遵循 `exclude_pantry_staples` 与合规「预估结算/预计省」措辞、夏季青椒应季规范键、种子缓存键含 `(ino, ctime_ns, mtime_ns, size)` 及 `/health` SQLite 探活。
  3. **小程序快照新鲜度与微信合规加固**（[request.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/utils/request.ts) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue)）：
     - 支持构建期环境变量切换云托管/HTTPS，正式版若落到回环地址自动拦截提示（开发版/体验版继续直连 `127.0.0.1:8000`）。
     - 采购快照严格校验城市、商圈与平台偏好，失败错配时隐藏旧报价/旧战报并提示重试；烹饪时间线透传 `menu_id`；批量调价按 40 项分片提交并保留失败项草稿；统一采用「自制预估/预计省」合规措辞。
  4. **Nginx 安全网关加固**（[nginx.conf](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/deploy/nginx.conf) · [test_deploy_configs.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_deploy_configs.py)）：
     - 将笔记导入与拍照识菜纳入 `ai_gateway_limit` 专用限流区，公网代理默认清除客户端伪造的 `x-wx-openid` 头。
- **验收结果**：
  - `pytest`：**469/469 PASS** (13.47s，新增 35 项安全/权限/合规与部署回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（532K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**30/30 PASS** (11.64s，0 报错)
- **下一轮目标（Round 28）**：打磨「冰箱食材管理与临期清仓闭环」体验升级（批量快速勾选常见常备菜入冰箱 + 临期提醒一键生成「清冰箱省钱买菜补差单」+ 个人中心账号/数据管理与隐私说明完善，进一步提升微信提审通过率与日常留存）。

---

## Round 28（2026-12-03 12:35 ~ 12:49）— 冰箱批量快录与临期清仓闭环 + 微信合规隐私/云端数据清除中心
- **健康监测与包体积**：8000 端口持续健康在线（1,280 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **552K**（仅占微信 2MB 主包上限的 27%）。
- **核心交付**：
  1. **后端冰箱批量入库 & 合规云端数据清除接口**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_fridge_batch_and_privacy.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_fridge_batch_and_privacy.py)）：
     - 新增 `POST /api/v1/fridge/batch` 与 `POST /api/v1/menus/{menu_id}/fridge/batch`（单次支持 1–30 项批量入库、自动合并并同事务递增缓存版本号，共享菜单保留成员 403/404 校验）。
     - 新增符合微信 2025/2026 合规要求的 `DELETE /api/v1/profile/data` 与 `POST /api/v1/profile/data/clear`（强校验 `confirm: true`，严格按 OpenID 清除个人冰箱、打卡、校准价、菜篮与本人私房菜，多成员菜单自动移交不误删他人数据，同事务更新全部 4 个缓存版本号）。
  2. **小程序冰箱页批量快录与临期清仓中心**（[fridge/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/fridge/index.vue)）：
     - 内置 4 大品类共 **26 种家庭常备食材气泡**，支持多选徽标、底部安全区吸底「一键入冰箱」（兼容 404 逐条降级与部分失败保留重试）。
     - 上线四档保鲜状态快筛（全部 / 临期抢救 / 尽快吃 / 新鲜）、卡片「+3天续期」快捷微调，以及顶部临期抢救警报条一键直达首页清冰箱配菜买菜。
  3. **小程序个人中心隐私说明与数据管理专卡**（[profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue)）：
     - 新增《用户隐私保护与比价估算说明》弹窗、`uni.openSetting` 微信授权管理入口、本地离线/SWR 缓存一键清理，以及双重确认「清除我的云端数据（账号重置）」全闭环。
- **验收结果**：
  - `pytest`：**479/479 PASS** (13.73s，新增 10 项批量冰箱入库与租户隔离清除测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（552K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**31/31 PASS** (11.19s，Case 31 耗时 6.6 ms 验证临时 OpenID 批量入库 3 项并清除云端数据，主监控账号不受影响，0 报错)
- **下一轮目标（Round 29）**：打磨「买菜页 & 菜品卡片的高性价比对比可视化 + 一键比价选平台顺滑度」（在买菜页展示 6 平台预估总价横向柱状条 + 差价省钱徽章；为菜单页每道已选菜增加快速单菜比价入口与替换更省钱平替菜建议），并同步刷新 `README.md` 与 `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md` 对齐最新 31 项能力与微信开发者工具一键自测清单。

---

## Round 29（2026-12-03 13:05 ~ 13:15）— 买菜页 6 平台预估总价横向柱状图 + README & 微信开发者工具 12 场景点击自测手册
- **健康监测与包体积**：8000 端口持续健康在线（1,280 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **552K**（仅占微信 2MB 主包上限的 27%）。
- **核心交付**：
  1. **买菜页零依赖 6 平台预估总价横向柱状图**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 平台比价卡顶部新增纯 CSS 平滑比例横向柱状图：将当前城市已覆盖、未屏蔽且有报价的即时达平台按含运费预估结算总价升序排列，同价并列 `🏆 最省`，其余平台精确显示 `贵 +¥X.XX` 差价徽章；开启次日自提后以虚线分隔置底展示 `次日再省` 对比。
     - 点击任意平台柱条可高亮该平台、触发轻触震动并平滑滚动定位到对应的「复制并前往」采购入口。
  2. **产品文档与微信开发者工具自测手册全面对齐**（[README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) · [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md) · [24H_ITERATION_PLAN.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/24H_ITERATION_PLAN.md)）：
     - 刷新 `README.md` 对齐 1,280 菜谱、6 平台比价拆单、线下菜市场、高德商圈、200× 缓存提速与微信 2025/2026 合规架构。
     - 新建 `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md`，提供微信开发者工具一键导入指引、3 分钟冒烟路径、12 场景全功能点击自测清单与正式提审切换说明。
     - 更新 `docs/24H_ITERATION_PLAN.md` 同步截至 Round 29 的实测指标与阶段达成进度。
- **验收结果**：
  - `pytest`：**479/479 PASS** (13.79s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（552K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**31/31 PASS** (11.57s，0 报错)
- **下一轮目标（Round 30）**：上线「🔄 菜品级同类平替省钱推荐引擎（`GET /api/v1/recipes/{id}/budget-swaps`）」，在菜单页为当前已选的偏贵菜品智能推荐 3 道风味/品类相近、但 6 平台预估总价更低且评分高（小红书/大众点评/下厨房高赞）的平替省钱菜，支持一键「替换立省 ¥X.X」直接重算整桌买菜清单！

---

## Round 30（2026-12-03 13:35 ~ 13:45）— 菜品级同类平替省钱推荐引擎 + 单菜比价抽屉「一键换成更省钱菜」闭环
- **健康监测与包体积**：8000 端口持续健康在线（1,280 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **560K**（仅占微信 2MB 主包上限的 27%）。
- **核心交付**：
  1. **菜品级同类平替省钱推荐引擎**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_budget_swaps.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_budget_swaps.py)）：
     - 新增 `GET /api/v1/recipes/{recipe_id}/budget-swaps`（支持 `servings`/`city`/`district`/`poi_name`/`lat`/`lng`/`menu_id`/`exclude_recipe_ids`/`limit`），综合同类分类与风味匹配、同城 6 平台预计省钱幅度（严格 `≥ ¥0.50`）、冰箱库存与社区口碑推荐最贴切平替菜，缓存命中中位数仅 **1.6 ms**，共享菜单保留严格成员 403/404 防护。
  2. **小程序单菜比价抽屉一键平替换菜闭环**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [DishCompareSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/DishCompareSheet.vue) · [index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 在单菜比价抽屉新增「🔄 同类平替省钱菜」推荐卡（带请求版本号防串数据、重试态、空态兜底与「预估结算/预计省」微信合规措辞）。
     - 点击「一键换成这道」在共享菜单中按版本原子替换指定菜品、周菜单仅替换对应日期菜品，自动关闭抽屉、重算整桌买菜估价并弹出预计节省提示。
- **验收结果**：
  - `pytest`：**494/494 PASS** (14.27s，新增 15 项同类平替引擎测试，逼近 500 单测里程碑)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（560K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**32/32 PASS** (12.06s，Case 32 实测清蒸鲈鱼返回 3 道同类平替，首选预计省 ¥22.66，0 报错)
- **下一轮目标（Round 31）**：上线「🔥 一键买菜省钱组合对比卡 & 价格日历趋势可视化」（在小程序买菜页/单品价格异动中展示历史最低价/近期趋势对比 + Web H5 预览台对齐 Round 28–30 能力：6 平台横向柱状图、菜品一键平替、冰箱 26 项快录与合规云端数据清除），并冲刺 **500+ 自动化单元测试**！

---

## Round 31（2026-12-03 14:06 ~ 14:18）— 同城降价与历史低价雷达 + 突破 518 单测里程碑 + Web H5 全面对齐
- **健康监测与包体积**：8000 端口持续健康在线（1,280 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **568K**（仅占微信 2MB 主包上限的 28%）；Web H5 预览台 `241,548B` 零语法错误。
- **核心交付**：
  1. **同城降价与历史低价雷达引擎 (`GET /api/v1/prices/radar`)**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_price_radar.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_price_radar.py)）：
     - 优先展示当前用户的实测历史低价与实测降价，再按同城即时达平台应季参考价补位，每项返回 5 点价格走势、每斤折算价与 1–2 道推荐做法；接入事务写版本号强一致缓存，热态 P50 仅 **1.28 ms**。
  2. **小程序买菜页降价雷达条**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 上线可折叠横滑「📉 同城降价与历史低价雷达」卡片条，内置纯 CSS 5 柱迷你走势条（最低柱翠绿高亮）、单价、最低价平台、推荐做法与合规参考价声明，切换城市或保存校准后自动刷新且带请求版本号防串数据。
  3. **Web H5 预览台全面对齐 Round 28–31**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 同步补齐 6 平台预估总价横向柱状图、单菜同类平替一键换菜、同城 5 柱降价雷达、冰箱常备批量入库、隐私说明与云端数据清除入口（内联脚本经 `node --check` 0 语法错误验证）。
- **验收结果**：
  - `pytest`：**518/518 PASS** (15.11s，新增 24 项降价雷达与缓存一致测试，正式突破 **500+ 单测里程碑**)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（568K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**33/33 PASS** (12.21s，Case 33 验证实测历史低价置顶 + 3 项当季参考价 5 点走势与推荐菜谱，0 报错)
- **下一轮目标（Round 32）**：实现「🍳 降价雷达一键加菜直通今晚菜单」+ 小程序首页首屏精简/交互顺滑度打磨（将「今日同城降价风向」融入菜单推荐流，点击降价食材推荐菜直接加入今晚菜单并去买菜比价），同步扩充 `seed_recipes.json` 跨菜系高口碑家常菜 **80 → 100 道**（百道精品精选里程碑！）。

---

## Round 32（2026-12-03 14:36 ~ 14:49）— 百道精品地方菜里程碑（全库 1,300 道）+ 降价雷达一键加菜直通今晚菜单
- **健康监测与包体积**：8000 端口自动热重载并持续健康在线（**全库 1,300 道菜谱**，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **576K**（仅占微信 2MB 主包上限的 28%）。
- **核心交付**：
  1. **精品种子菜谱突破 100 道里程碑（80 → 100 道）**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py) · [test_seed_recipes_100.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_100.py)）：
     - 精准补强湘菜、东北菜、江浙菜、粤菜四大菜系各 5 道（共 20 道原创 2 人份高频下饭菜，含家常剁椒蒸鱼块、东北小鸡炖蘑菇、杭式油焖春笋、豉汁排骨蒸芋头、广式啫啫鸡煲等，ID 与菜名全局唯一）。
     - `pricing.py` 同步新增 19 种食材零售包装与参考价，全部 100 道种子菜谱均通过 6 平台正向预估报价、每斤折算价与 DAG 时间线步骤无倒挂校验。
  2. **小程序「📉 降价雷达 → 一键加菜 → 重算 6 平台比价」全闭环**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 买菜页降价雷达卡新增 **「+ 加入今晚菜单」** 按钮（已加自动置灰「已在菜单」），点击后直加菜单并自动重算 6 平台比价。
     - 菜单首页新增紧凑横滑 **「📉 今日降价好菜风向」** 快选条，直接展示低价食材每斤折算价与推荐做法，一键加入今晚菜单。
  3. **测试弹性加固**（[test_price_radar.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_price_radar.py) · [test_v1_complete.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_v1_complete.py)）：
     - 同步适配 1,300 道菜谱扩充后的 3 处旧断言（夏季应季食材扩充后 `limit=16` 与私房菜 `source_type=private` 精准检索）。
- **验收结果**：
  - `pytest`：**546/546 PASS** (19.86s，新增 28 项百道精品菜系与包装单价回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（576K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**33/33 PASS** (11.24s，`recipes=1300`，0 报错)
- **下一轮目标（Round 33）**：进一步打磨「买菜页 & 菜单页视觉精简与代码可维护性」（抽离 `grocery/index.vue` 中的「6 平台柱状图 & 降价雷达」或「比价战报弹窗」子组件降低单文件复杂度），并在 `scripts/local_cart_agent_stub.py` / `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md` 同步更新百道菜谱（1,300 道）、降价雷达与菜品平替验收项。

---

## Round 33（2026-12-03 15:08 ~ 15:21）— 买菜页三大组件无损抽离（`setData` 作用域隔离）+ 本地购菜助手与自测手册同步
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **608K**（仅为微信 2MB 主包上限的 30%）。
- **核心交付**：
  1. **买菜页三大高频模块组件化抽离**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [GroceryPriceRadar.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPriceRadar.vue) · [GroceryPlatformBars.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPlatformBars.vue) · [GroceryBattleReportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryBattleReportSheet.vue)）：
     - `grocery/index.vue` 由 3,258 行瘦身至 **2,656 行（净减 602 行）**，全小程序累计形成 **8 个高内聚独立子组件**；雷达折叠与战报关闭时使用 `v-if` 卸载节点，有效隔离微信小程序 `setData` 渲染范围。
  2. **本地购菜助手脚本与文档同步**（[local_cart_agent_stub.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/local_cart_agent_stub.py) · [README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) · [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)）：
     - `local_cart_agent_stub.py` 新增 `--disabled-platform` 与 `--preferred-platform` 参数，摘要输出货架动线分区与每斤折算价，继续严守「只加购、付款前停止」红线。
     - `README.md` 与 `WECHAT_DEVTOOLS_TEST_GUIDE.md` 同步更新至 Round 33 真实指标（1,300 道菜谱、546 项单测、33 项 E2E）并补齐「一键平替换菜」与「降价雷达一键加菜」自测步骤。
- **验收结果**：
  - `pytest`：**546/546 PASS** (19.48s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（608K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**33/33 PASS** (11.97s，0 报错)
- **下一轮目标（Round 34）**：上线「🔥 整桌菜单智能一键省钱优化（`POST /api/v1/plans/optimize-budget`）」，针对用户已选好的整桌菜，自动识别最贵的一道或两道菜，给出「换菜前后整桌 6 平台预估总价对比 + 一键应用省钱组合」—— 把单菜平替升级为整桌全局预算优化闭环！

---

## Round 34（2026-12-03 15:35 ~ 15:56）— 整桌菜单共享食材复用 + 智能一键省钱优化引擎 & 小程序全闭环
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **628K**（仅为微信 2MB 主包上限的 30%，现含 9 个独立高内聚子组件）。
- **核心交付**：
  1. **整桌全局省钱与共享食材复用优化引擎 (`POST /api/v1/plans/optimize-budget`)**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_budget_optimize.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_budget_optimize.py)）：
     - 复用真实 6 平台买菜清单结算函数（含运费、会员、优惠券、屏蔽平台与冰箱抵扣），识别当前桌最贵的 1–3 道菜并优先匹配可与保留菜品/冰箱**共享主材复用**的平价高口碑候选菜；返回精确前后预估结算对比、少买的独立包装份数 `packs_saved` 与新增复用主材清单，3 菜中位耗时仅 **41.9 ms**。
  2. **小程序「🪄 一键帮整桌省钱」独立组件与原子应用闭环**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [BudgetOptimizeSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/BudgetOptimizeSheet.vue) · [index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 菜单首页新增「🪄 整桌省钱」入口，抽屉支持「最多换 1 道 / 2 道」即时重算、Before → After 对比看板、主材复用标签及一键原子应用（共享菜单带版本校验、周菜单一次更新所选日，自动刷新整桌 6 平台比价并轻震反馈）。
- **验收结果**：
  - `pytest`：**571/571 PASS** (20.57s，新增 25 项整桌预算优化与共享菜单权限测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（628K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**34/34 PASS** (13.17s，Case 34 实测换 2 道菜预计省 **¥62.98**，与真实 6 平台买菜清单结算价逐分一致，0 报错)
- **下一轮目标（Round 35）**：将「🪄 整桌智能一键省钱优化」同步至 Web H5 预览台（`backend/app/static/index.html`）并执行新一轮针对 Round 28–34 全部新增功能（冰箱批量快录、合规清除、6 平台柱状图、同类平替、降价雷达、百道精品菜与整桌优化）的深度只读审计与隐患清零。

---

## Round 35（2026-12-03 16:05 ~ 16:53）— Round 28–34 深度只读审计 + 全栈 11 项 P1/P2 清零 + Web H5 整桌省钱同步
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **628K**（仅为微信 2MB 主包上限的 30%）；Web H5 预览台 `247,792B` 零语法错误。
- **核心交付**：
  1. **Round 28–34 全栈只读深度审计**：确认 **0 项 P0**，精准复现并锁定 5 项 P1 与 8 项 P2 实锤边界问题（临期空结果覆写菜单、整桌优化与买菜清单计价口径偏差、缺货残单误评柱状图冠军、缩水包装误报历史低价、账号重置文案与偏好同步、批量入库空名/零值与弱网缓存失效等）。
  2. **后端 6 大 P1/P2 集中加固**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_r35_audit_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r35_audit_fixes.py)）：
     - `POST /api/v1/plans/optimize-budget` 完整对齐净菜、调料开关、已排除食材、食材平替、重复菜谱份数与 `lunchbox_only` 便当约束。
     - `PlatformRelayConfig` 新增 `covers_full_order` 整单覆盖标记；单菜平替保留「冰箱已备齐 ¥0 菜」；降价雷达改为标准单位单价对比杜绝缩水包装误报历史低价。
     - `clear_user_data` 同步清除 `user_preferences` 并在 `WANFAN_REQUIRE_AUTH=true` 时拦截无身份头调用（401）；冰箱批量入库拒绝空白名与舍入为零数量（422 整批回滚）。
  3. **小程序全项 P1/P2 修复 & Web H5 整桌省钱同步**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [fridge/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/fridge/index.vue) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue) · [GroceryPlatformBars.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPlatformBars.vue) · [BudgetOptimizeSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/BudgetOptimizeSheet.vue) · [index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 临期抢救返回 0 菜保留原共享菜单；批量快录后完整失效采购/推荐缓存防弱网回填旧报价；柱状图仅对完整覆盖平台评「🏆 最省」、缺货残单标「部分暂缺」；隐私说明补齐冰箱拍照视觉处理说明，账号重置确认透明列明菜单移交/偏好清除范围；Web H5 预览台同步上线「🪄 一键帮整桌省钱」。
- **验收结果**：
  - `pytest`：**583/583 PASS** (20.79s，新增 12 项审计回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（628K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**34/34 PASS** (13.99s，0 报错)
- **下一轮目标（Round 36）**：上线「🗓️ 一周晚饭全自动排菜 + 双批买菜省钱规划一键导出（结合预算上限、不重样菜系、周初/周中按保质期分批买菜与每日预计花费看板）」，让打工人周末 10 秒排好周一到周五晚饭并直达比价买菜！

---

## Round 36（2026-12-03 17:06 ~ 17:44）— 工作日 5 天一周排菜预算总览 + 周初/周中双批买菜导览 & 小程序一键模式切换
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **648K**（仅为微信 2MB 主包上限的 31%，现含 **10 个高内聚独立子组件**）。
- **核心交付**：
  1. **工作日 5 天周预算与双批买菜汇总引擎 (`weekly_budget_summary`)**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [test_weekly_budget_summary.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_weekly_budget_summary.py)）：
     - `MealPlanResponse` 在 `weekly` 模式下自动返回 `weekly_budget_summary`：复用真实 6 平台买菜结算引擎（含运费与冰箱抵扣），按食材首次使用日期精准划分 `buy_now`（周初耐放先买）与 `midweek_topup`（周中保鲜补买）双批统计、每日菜品/耗时/花费估算、人均每顿预估、较外卖预计省，以及一键发家庭群的 `weekly_share_plan_text`。
  2. **小程序首页一键切换「今晚吃 / 工作周5天」与周计划总览组件**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [WeeklyPlanOverviewCard.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/WeeklyPlanOverviewCard.vue) · [index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 菜单页顶部新增 **「🍽️ 今晚吃 / 🗓️ 工作周5天」** 快捷模式切换胶囊；周模式下渲染独立组件 `WeeklyPlanOverviewCard.vue`，展示整周预估结算、人均每顿、周初/周中双批采买卡、周一至周五日期切菜条，支持一键复制家庭排班表（含轻震反馈）与直达整周 6 平台比价买菜。
- **验收结果**：
  - `pytest`：**594/594 PASS** (21.63s，新增 11 项周排菜与双批买菜一致性测试，逼近 **600 单测里程碑**)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（648K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**35/35 PASS** (13.65s，Case 35 实测周一至周五排班、双批清单与人均每顿预估全通过，0 报错)
- **下一轮目标（Round 37）**：将「🗓️ 工作周 5 天预算看板与双批买菜导览」同步至 Web H5 预览台（`backend/app/static/index.html`），并新增「🔍 智能菜谱营养与预算多维探索（支持按蛋白质密度、每顿人均预算区间、小红书/大众点评/下厨房来源筛选）」+ 正式冲破 **600+ 自动化单元测试**！

---

## Round 37（2026-12-03 18:05 ~ 18:16）— 多维预算/高蛋白/三大平台口碑发现引擎 + 突破 619 单测里程碑 + Web H5 周计划同步
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **652K**（仅为微信 2MB 主包上限的 32%）；Web H5 预览台 `260,483B` 零语法错误。
- **核心交付**：
  1. **1,300 道菜谱库多维发现筛选引擎 (`GET /api/v1/recipes`)**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_recipe_discovery_filters.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_recipe_discovery_filters.py)）：
     - 新增 `max_cost`（参考买菜成本上限并排除零价异常）、`dietary_goal`（高蛋白/低碳/温和家庭/一人快手）、`recommend_source`（小红书 49 道 / 大众点评 291 道 / 下厨房 984 道精准命中）与 `sort_by=high_protein`（蛋白质降序排序），全库热态筛选中位耗时仅 **24.1–29.0 ms**。
  2. **小程序菜谱库快筛胶囊 + Web H5 工作周双批看板同步**（[RecipeCatalogSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeCatalogSheet.vue) · [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - `RecipeCatalogSheet.vue` 上线 `💰 ¥15内` / `💰 ¥25内` / `💪 高蛋白` / `📕 小红书` / `🍊 大众点评` / `🍳 下厨房` 快筛胶囊、「蛋白优先」排序与「重置筛选」，列表卡片直接展示参考成本、耗时与推荐口碑。
     - Web H5 预览台同步上线「🍽️ 今晚吃 / 🗓️ 工作周5天」切换、整周预估结算/人均每顿/双批买菜预览/排班表复制及菜谱库快筛与蛋白排序（内联脚本 `node --check` 0 报错，动态文本全量转义）。
- **验收结果**：
  - `pytest`：**619/619 PASS** (22.28s，新增 25 项多维筛选回归测试，正式突破 **600+ 单测里程碑**)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（652K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**36/36 PASS** (12.97s，Case 36 耗时 94.5 ms 实测 20 元内/20 分钟内高蛋白命中 16 道且三平台口碑与蛋白降序全通过，0 报错)
- **下一轮目标（Round 38）**：打磨「🧭 买菜比价实操提效 + 新手首次引导体验」（在买菜页逐词搜购接力助手中增加「一键只复制未购项 / 一键全部重置勾选 / 逐条已购进度条与完成率庆祝反馈」，并在首页首次进入时提供轻量可一键跳过的 3 步极速上手卡片，让新用户 10 秒掌握「选菜→6平台比价→直达买菜」核心主链路）。

---

## Round 38（2026-12-03 18:35 ~ 18:45）— 买菜逐词搜购进度条/只复制剩余项/暂跳过 + 轻量化不打扰 3 步新手上手卡
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **680K**（仅为微信 2MB 主包上限的 33%，现含 **11 个独立高内聚子组件**）。
- **核心交付**：
  1. **买菜逐词搜购助手实操提效升级**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 上线纯 CSS 实时采购进度条，100% 勾选买齐时切翠绿庆祝态并引导一键入库冰箱。
     - 部分买齐时提供「📋 只复制剩余 X 项」（按货架分区顺序拼接剩余搜索词与包装并轻震反馈）；接力助手新增「⏭️ 暂跳过」（轮转队尾不强行勾选）与带防误触确认的「🔄 重置勾选」。
  2. **轻量化不打扰 3 步极速上手卡片**（[OnboardingGuideCard.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/OnboardingGuideCard.vue) · [index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue)）：
     - 非阻塞顶部轻卡依次引导「选菜与整桌省钱 → 6 平台比价逐词买菜 → 冰箱扣库存与大字做菜」，全程零隐私接口自动触发，点「跳过」或「开始省钱体验」后永久收起并 `wx:if` 卸载节点。
     - 个人中心「隐私说明与数据管理」新增「📖 重新查看新手上手指南」回看入口。
- **验收结果**：
  - `pytest`：**619/619 PASS** (22.71s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（680K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**36/36 PASS** (12.84s，0 报错)
- **下一轮目标（Round 39）**：上线「🔥 高德定位多维同城性价比地图 & 买菜省钱攻略看板（`GET /api/v1/location/city-price-index`）」，帮助用户直观了解当前城市/商圈相对基准菜价指数、6 平台各品类优势排行（哪家蔬菜最省、哪家肉禽最省、哪家起送门槛最低），直接赋能买菜选平台决策！

---

## Round 39（2026-12-03 19:05 ~ 19:15）— 同城菜价指数 & 6 平台分品类省钱攻略（小程序定位抽屉 + Web H5 双端上线）
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **692K**（仅为微信 2MB 主包上限的 34%）；Web H5 预览台 `264,257B` 零语法错误。
- **核心交付**：
  1. **同城菜价指数与分品类省钱攻略引擎 (`GET /api/v1/location/city-price-index`)**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_city_price_index.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_city_price_index.py)）：
     - 结合城市分级、高德商圈微区系数、天气波动与 6 平台城市级覆盖表，计算相对全国基准 100 的菜价指数（实测上海 118 / 4 即时达不含朴朴、广州 110 / 5 即时达朴朴蔬菜最省、成都 92 / 3 即时达）及蔬菜/肉禽/水产/豆菌 4 大品类即时达冠军与次日自提预估省幅，接入版本号强一致缓存，热态 P50 仅 **1.30 ms**。
  2. **小程序定位抽屉与 Web H5 双端可视化**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [LocationPickerSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/LocationPickerSheet.vue) · [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - `LocationPickerSheet.vue` 上线「📊 同城菜价指数 & 2×2 品类省钱攻略」看板（带请求版本号防乱序、失败静默隐藏与参考价声明）；Web H5 定位页同步接入可折叠攻略卡片（动态文本全量转义，零外部 CDN）。
- **验收结果**：
  - `pytest`：**639/639 PASS** (23.28s，新增 20 项同城菜价指数与城市覆盖回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（692K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**37/37 PASS** (12.45s，Case 37 耗时 **3.9 ms** 验证上海 118 与广州 110 四类斤价及省钱攻略全通过，0 报错)
- **下一轮目标（Round 40）**：上线「📦 一键家庭采购清单导出（Markdown / 微信纯文本 / CSV 记账格式）」与「🧑‍🍳 菜谱详情页增强（点击任意菜谱直接查看完整食材分量、社区三平台推荐理由、步骤耗时与一键加入菜单/单菜比价）」，让小程序每一道菜都可点、可看、可比、可做！

---

## Round 40（2026-12-03 19:35 ~ 19:45）— 菜谱全览详情与动态人数非线性缩放 + 家庭买菜记账表格导出
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **720K**（仅为微信 2MB 主包上限的 35%，现含 **12 个高内聚独立子组件**）。
- **核心交付**：
  1. **单菜全览详情与动态人数缩放接口 (`GET /api/v1/recipes/{recipe_id}`) **（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_recipe_detail.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_recipe_detail.py)）：
     - 支持 `servings=1..8` 非线性动态缩放（盐油调料按比例缓增 + 6 人份大锅分锅提示）、自动匹配个人/共享菜单冰箱库存、透出小红书/大众点评/下厨房三平台推荐评分、蛋白质估算、应季标签与同城最省参考结算价；严格保障私房菜租户隔离（成员带 `menu_id` 200 / 非成员 403 / 陌生人 404）且不遮蔽 `/best-value`、`/private` 等静态路径。
  2. **小程序 `RecipeDetailSheet.vue`（第 12 个独立组件）与记账表格导出**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [RecipeDetailSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeDetailSheet.vue) · [RecipeCatalogSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeCatalogSheet.vue) · [index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [GroceryBattleReportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryBattleReportSheet.vue)）：
     - 菜单页与菜谱库任一菜品均可点击直达全览详情弹窗，支持 `[-] N人份 [+]` 实时调节份量、查看冰箱已有标记/平替建议/三平台评分/分步做法，底部一键「加入今晚菜单」或直达「单菜 6 平台比价」。
     - `GroceryBattleReportSheet.vue` 新增第 3 种导出模式 **「📊 记账表格」**，支持从省钱战报或群接龙一键生成标准 Markdown 记账清单（带实付填写列）并轻震复制。
- **验收结果**：
  - `pytest`：**658/658 PASS** (22.33s，新增 19 项单菜详情与私房菜权限回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（720K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**38/38 PASS** (13.17s，Case 38 耗时 **4.7 ms** 验证番茄炒蛋 2→6 人份非线性盐量缩放、分锅提示、步骤、冰箱命中与三平台评分全通过，0 报错)
- **下一轮目标（Round 41）**：同步 Web H5 预览台对齐 Round 40 菜谱详情动态人数缩放弹窗与 Markdown 记账表格导出 + 上线「⭐ 我的收藏夹 / 常做拿手菜一键直达（`GET/POST/DELETE /api/v1/favorites`）」，沉淀高频复购留存闭环！

---

## Round 41（2026-12-03 20:05 ~ 20:17）— 我的菜谱收藏夹与拿手菜闭环 + Web H5 详情/记账/收藏全量同步
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **724K**（仅为微信 2MB 主包上限的 35%）；Web H5 预览台 `282,986B` 零语法错误。
- **核心交付**：
  1. **菜谱收藏夹与拿手菜引擎 (`GET/POST/DELETE /api/v1/favorites`)**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_favorites.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_favorites.py)）：
     - 新增 `user_favorites` SQLite 表及复合索引，支持幂等收藏、升级「🏅 拿手菜」置顶、`signature_only=true` 筛选、关联历史打卡统计 `cooked_count` 与同城参考价；严格按 OpenID 隔离、删除私房菜自动清理脏引用，并纳入 `clear_user_data` 云端合规清理。
  2. **小程序收藏夹与拿手菜闭环**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [RecipeDetailSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeDetailSheet.vue) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue)）：
     - 菜谱详情页头部新增「☆ 收藏 / ⭐ 已收藏」与「🏅 拿手菜」快捷切换；个人中心上线「⭐ 我的收藏与拿手菜」专卡，支持「全部 / 仅看拿手菜」快切、一键加菜直通今晚菜单与取消收藏，账号重置同步清空收藏列表。
  3. **Web H5 预览台全能力对齐 Round 40–41**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 完整同步单菜全览详情与动态 1–8 人份非线性缩放弹窗、收藏与拿手菜管理以及 Markdown 记账表格导出（内联脚本 `node --check` 0 错误，全量 HTML 转义防 XSS）。
- **验收结果**：
  - `pytest`：**677/677 PASS** (22.69s，新增 19 项收藏夹与租户隔离回归测试)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（724K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**39/39 PASS** (13.31s，Case 39 验证收藏、拿手菜置顶、同城参考价、筛选与取消收藏全闭环，0 报错)
- **下一轮目标（Round 42）**：打磨「🏅 做完打卡顺手设拿手菜 + 菜谱库「⭐ 我的收藏」快捷分类」并向 **40 项 E2E & 700 项单测里程碑** 冲刺（补齐「常购复购食材清单 `GET /api/v1/grocery/frequent-items`」与一键补货买菜体验）！

---

## Round 42（2026-12-03 20:35 ~ 20:45）— 常购复购智能补货引擎 + 打卡设拿手菜闭环 + 突破 717 单测 & 40 项 E2E 双里程碑
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **744K**（仅为微信 2MB 主包上限的 36%，现含 **13 个高内聚独立子组件**）。
- **核心交付**：
  1. **常购复购与智能补货引擎 (`GET /api/v1/grocery/frequent-items`)**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_frequent_grocery.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_frequent_grocery.py)）：
     - 按 OpenID 聚合历史打卡、收藏/拿手菜与校价记录，无历史新用户兜底返回 12 项家庭刚需常购清单；联动个人/共享冰箱按「缺货待补 → 临期/余量少 → 库存充足」自动排序，并附同城已覆盖即时达最低包装参考价、每斤折算价与货架分区。
  2. **小程序留存全闭环三大升级**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [GroceryFrequentRestock.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryFrequentRestock.vue) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue) · [RecipeCatalogSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeCatalogSheet.vue)）：
     - 买菜页上线第 13 个独立组件 `GroceryFrequentRestock.vue`（可折叠横滑补货条，支持一键轻震复制搜购词并在切换城市/冰箱入库后自动刷新）。
     - 烹饪页打卡成功后展示本顿菜品胶囊，一键「🏅 设为拿手菜」并保留已有备注。
     - 菜谱库新增「⭐ 我的收藏」快捷分类 Tab，一键查看拿手菜并加入今晚菜单。
- **验收结果**：
  - `pytest`：**717/717 PASS** (23.12s，新增 40 项常购补货与权限回归测试，正式突破 **700+ 单测里程碑**)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（744K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (13.09s，Case 40 验证拿手菜/打卡排序、冰箱库存补货切换与同城即时达最低价，正式突破 **40 项 E2E 里程碑**，0 报错)
- **下一轮目标（Round 43）**：同步 Web H5 预览台对齐 Round 42 常购复购智能补货条 + 对 Round 36–42 全部新增能力（一周排菜、多维发现、同城菜价指数、菜谱全览缩放、收藏夹拿手菜、常购复购补货与 13 大独立组件）开展 **收官前终极深度只读审计与 P0/P1 清零**！

---

## Round 43（2026-12-03 21:05 ~ 21:15）— Round 36–42 终极深度只读审计（0 P0）+ Web H5 全面对齐 + 毫秒级热点延迟复测
- **健康监测与性能复测**：8000 端口持续健康在线（1,300 道菜谱，0 运行错误）；`miniapp/dist/build/mp-weixin` 体积 **744K**；1,300 菜谱实测热态 P50：`best-value` **1.21 ms**、`city-price-index` **1.07 ms**、`recipe-detail` **1.31 ms**、`favorites` **0.78 ms**、`frequent-items` **8.94 ms**、`multi-filter` **22.26 ms**。
- **核心交付**：
  1. **Round 36–42 全栈终极只读审计**：确认 **0 个 P0**，精准锁定 6 项 P1 与 9 项 P2 实锤边界待加固点（统一生产鉴权开关覆盖全部私有业务端点、逐词搜购游标与已购勾选分离、周采购保质期与双批一致、城市指数/补货/比价共用唯一平台覆盖与运费表、账号重置同步清理最近定位历史、整周外卖基准按日求和、`max_cost` 货币精度边界、详情→比价透传人数与 `menu_id`、结构化 Markdown 记账导出及残留「实付/立省」合规文案清扫），全部排入 Round 44 集中清零。
  2. **Web H5 预览台全能力同步 Round 42**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 上线买菜页可折叠「🔁 常购复购 · 智能补货条」（防乱序、切城/入库自动刷新、一键复制搜购词）、烹饪打卡成功后「🏅 设为拿手菜」与菜谱库「⭐ 我的收藏」快捷入口（`290,654B`，`node --check` 0 错误，全量 HTML 转义防 XSS）。
- **验收结果**：
  - `pytest`：**717/717 PASS** (23.24s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（744K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (13.05s，0 报错)
- **下一轮目标（Round 44）**：集中清零 Round 43 终极审计的全部 6 项 P1 与核心 P2（前后端三路并行修复 + 新增全套回归测试），达到 24 小时上线级零瑕疵状态！

---

## Round 44（2026-12-03 21:35 ~ 21:57）— 终极审计全量 6 项 P1 + 9 项 P2 彻底清零（731 单测全绿）
- **健康监测与包体积**：8000 端口持续健康在线（1,300 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 总大小 **744K**（仅为微信 2MB 主包上限的 36%，13 个高内聚独立子组件）。
- **核心交付**：
  1. **后端 8 大 P1/P2 审计缺陷清零**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) · [test_r44_audit_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r44_audit_fixes.py)）：
     - `WANFAN_REQUIRE_AUTH=true` 生产鉴权覆盖全部用户私有/写入业务端点（无身份头统一返回 401，本地默认调试保持顺畅）。
     - 周采购按烹饪日期校验冰箱保质期、鲜菜/水产准确拆分周初与周中数量；整周外卖对照价按有菜天数逐日累加；`GroceryListRequest` 容量上限提升至 60 道适配 7 天 8 人排菜。
     - 统一 `city-price-index` / `frequent-items` / `recipe-detail` / `grocery/list` 平台城市覆盖与基础运费门槛（福清朴朴与 ¥19 门槛四端一致）；修复 `max_cost` 货币精度边界（¥7.18 精准命中）；单菜比价支持 `menu_id` 共享私房菜权限校验；无法换算单位的库存不再误判 `stocked`。
  2. **小程序买菜链路核心修复**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [GroceryBattleReportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryBattleReportSheet.vue) · [GroceryFrequentRestock.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryFrequentRestock.vue)）：
     - 逐词搜购接力游标与已购 `checkedIds` 彻底解耦（仅在明确勾选或点「✓ 标记已购」时推进采购进度与入库入口）。
     - Markdown 记账表改由结构化采购条目直出，保留全部货架/需求量/包装/平台/预估价与空白实付列；常购补货卡真实展示后端临期徽标与余量提示。
  3. **小程序全页一致性与微信合规终极清扫**（[mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue) · [RecipeDetailSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeDetailSheet.vue) · [RecipeCatalogSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeCatalogSheet.vue) · [index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue) · [OnboardingGuideCard.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/OnboardingGuideCard.vue)）：
     - 首页周计划卡与分享文案同步实时整周买菜报价；账号重置彻底清除最近定位历史内存与本地存储键；详情→单菜比价透传所选人数与 `menu_id`；详情切换收藏/拿手菜即时同步目录 Tab；他人共享私房菜友好隐藏无效收藏按钮；全量清扫残留「实付/立省」合规文案与无障碍标签。
- **验收结果**：
  - `pytest`：**731/731 PASS** (24.07s，新增 14 项终极审计回归测试并同步 5 处新契约断言)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（744K）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (12.82s，0 报错)
- **下一轮目标（Round 45）**：进入 24 小时收官精修阶段 — 全面同步 `README.md`、`docs/WECHAT_DEVTOOLS_TEST_GUIDE.md`、`docs/24H_ITERATION_PLAN.md` 与 CI 配置至最新 **731 单测 / 40 E2E / 1,300 菜谱 / 13 独立组件** 终版规格，并补齐 1 个面向微信开发者工具与真机的一键健康自检脚本体验。

---

## Round 45（2026-12-03 22:05 ~ 22:16）— 终版文档/15 场景微信自测手册 + CI 双门禁 + 微信开发者工具一键体检脚本上线
- **健康监测与就绪体检**：8000 端口持续健康在线（1,304 道菜谱可用，0 运行错误）；微信开发者工具 6 项一键体检 **6/6 PASS**（真实主包字节 **546.33 KB** = 微信 2MB 上限的 **26.68%**，`urlCheck=false`，`__usePrivacyCheck__=true`）。
- **核心交付**：
  1. **终版文档与 CI 质量门禁同步**（[README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) · [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md) · [24H_ITERATION_PLAN.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/24H_ITERATION_PLAN.md) · [ci.yml](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/.github/workflows/ci.yml)）：
     - 全面刷新产品矩阵、5 大热点延迟实测数据、15 个微信开发者工具可勾选自测场景与一键体检命令；CI 新增主包严格 `< 1800 KB` 体积门禁与 Web H5 `node --check` 语法门禁。
  2. **微信开发者工具一键就绪体检脚本 & Web H5 终极合规精修**（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py) · [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 新增 `scripts/check_wechat_devtools_ready.py`（零第三方 Python 依赖，支持 `--base-url` 与 `--offline`），1 秒校验构建入口、域名校验、隐私声明、主包体积、H5 语法与 8000 端口服务健康。
     - 完成 Web H5 终极合规文案统一（「预估结算 / 比外卖预计省」）与结构化待购 Markdown 记账表直出（`290,942B`，`node --check` 0 报错）。
- **验收结果**：
  - `pytest`：**731/731 PASS** (26.28s)
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（实际字节 546.33 KB / 26.68%）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (16.00s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**6/6 PASS**
- **下一轮目标（Round 46）**：执行真机/桌面级 Web H5 与 API 全场景压力与无报错验证（补强 `scripts/check_wechat_devtools_ready.py` 的单元测试并检查项目工作树整洁度、清理任何临时产物、持续巡检 8000 服务），准备 24 小时终极验收总报告！

---

## Round 46（2026-12-03 22:34 ~ 22:47）— 极简清爽视觉重塑 + 分享菜单上线 + 极简 3 段式比价 + 食材调料配比优先
- **背景与方向调整**：依据用户 22:33 最新体验反馈（界面偏复杂、比价偏繁琐、做菜页只看食材和调料配比即可、新增分享菜单功能、整体风格清爽易上手），对小程序核心页面完成全面减法重塑与清爽换肤，保留全部核心能力的同时大幅降低视觉噪音与操作门槛。
- **健康监测与包体积**：8000 端口持续健康在线（1,305 道菜谱可用，0 运行错误）；`miniapp/dist/build/mp-weixin` 实际体积反而进一步瘦身至 **536.86 KB**（微信 2MB 上限的 **26.21%**，新增 1 个独立组件共 14 个子组件）。
- **核心交付**：
  1. **清爽薄荷绿主题底座 + 极简首页 + 醒目「📤 分享菜单」**（[App.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/App.vue) · [pages.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages.json) · [ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 全局切换为清爽薄荷白 `#F5F7F6` + 纯白卡片 `#FFFFFF` + 植物绿 `#2F855A`/`#16A34A` 色板，`pages/cooking/index` 标题更新为「食材配比」。
     - 首页将 **「🍽️ 今晚菜单」** 置顶到首屏第一眼位置：顶部精简为 1 行（地点 / 今晚一周切换 / 人数），菜单卡片直出「🛒 去比价买菜」「📤 分享菜单」「🎲 换一桌」三大核心动作与「🧂 查看本顿食材与调料配比」入口；将 AI 点菜、盲盒、导入笔记、整桌省钱、只吃冰箱菜等收纳至清爽 1 行快捷栏的按需展开区，移除默认占据首屏的新手引导与雷达横幅。
     - 全新上线 [ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue)：支持微信原生 `<button open-type="share">` 直接转发菜单卡片（好友点击 `?share_recipes=...` 即可直接预览该份菜单与配比）、双版式实时预览与一键复制（「🍽️ 菜单+配比」发给做饭人 / 「🛒 菜单+买菜」发给买菜人）以及轻量化协同邀请码复制。
  2. **极简 3 段式比价页重塑**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue) · [GroceryPlatformBars.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPlatformBars.vue)）：
     - 顶部精简为单行地点 + 冰箱省钱徽标 + 复制清单；首屏直接呈现「🏆 推荐最省平台 + 约 ¥XX + 较最贵预计省 ¥XX」结论卡、清爽化 6 平台横向价格对比条（[GroceryPlatformBars.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPlatformBars.vue) 精简至 257 行）及一键直达买菜主按钮；次日自提与智能拆单仅在更省时以 1 行轻提示按需展开。
     - 待购食材清单默认干净呈现，冰箱已有与常备调料默认折叠汇总；将拆单详情、会员/券、屏蔽平台、线下菜市场、同城降价雷达、常购补货、实价校准与比价战报统一收纳进底部默认收起的「⚙️ 更多比价工具」卡。
  3. **「食材与调料配比」优先的做菜页 & 菜谱详情**（[cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue) · [RecipeDetailSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeDetailSheet.vue)）：
     - [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue) 从 1,567 行精简至 912 行，彻底移除首屏大字厨房模式、步骤进度条和多路倒计时干扰，首屏直接展示每道菜的 **🥬 主料配比 + 浅绿高亮 🧂 调料配比（含勺/茶匙换算）+ 💡 一句话窍门**，并支持整顿/单菜一键复制配比；做法步骤与轻计时器默认折叠至底部「📖 需要参考做法步骤？点击展开」。
     - [RecipeDetailSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeDetailSheet.vue) 同步将食材拆分为「🥬 主料配比」与浅绿高亮「🧂 调料配比（含勺换算）」，新增「📋 复制配比」按钮，并将做法步骤与社区推荐度默认折叠。
- **验收结果**：
  - `miniapp` `npm run type-check`：**PASS**（0 TS 错误）
  - `miniapp` `npm run build:mp-weixin`：**PASS**（**536.86 KB** = 微信 2MB 上限的 **26.21%**）
  - `pytest`：**731/731 PASS** (24.38s)
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (13.33s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**6/6 PASS**
- **下一轮目标（Round 47）**：将同等「极简清爽薄荷绿」视觉与简化交互同步覆盖到「我的冰箱（[fridge/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/fridge/index.vue)）」「我的（[profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue)）」与浏览器 H5 版（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)），并针对新版清爽交互做一轮只读 UX/回归走查与自测文档同步。

---

## Round 47（2026-12-03 23:05 ~ 23:17）— 24 小时全周期收官：全 5 页 + H5 清爽薄荷绿统一 & 18 场景微信自测手册定稿
- **健康监测与就绪体检**：8000 端口持续健康在线（1,305 道菜谱可用，0 运行错误）；微信开发者工具 6 项一键体检 **6/6 PASS**（最终主包字节 **544.60 KB** = 微信 2MB 上限的 **26.59%**，`urlCheck=false`，`__usePrivacyCheck__=true`，H5 内联 JS `node --check` 0 错误）。
- **核心交付**：
  1. **「我的冰箱」&「我的」清爽薄荷绿视觉与减法交互统一**（[fridge/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/fridge/index.vue) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue)）：
     - 冰箱页顶部上线 3 格数据胶囊（存货总数 / 临期提醒琥珀高亮 / 食材类别），快捷入库精简为单行，拍照识别、批量入库与 AI 清冰箱想菜默认收起，主屏直接展示清爽库存与便捷加减/续期。
     - 个人中心将自炊成就 3 格数据卡与「⭐ 我的收藏与拿手菜」（直达看配比或一键加进今晚菜单）置顶，省钱周报/同城菜价与偏好/模型配置/同步/重置等低频设置统一收进清爽折叠区。
  2. **Web H5 体验版同步清爽风格 + 分享菜单 + 食材调料配比优先**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 全量同步薄荷白 `#F5F7F6` + 纯白卡片 + 植物绿 `#2F855A`/`#16A34A` 主题；新增「📤 分享菜单」弹窗支持「🍽️ 菜单+配比」「🛒 菜单+买菜」双版式预览与一键复制；详情与做菜视图优先呈现主料与调料配比（含勺量参考），分步做法默认折叠（`node --check` 0 语法错误）。
  3. **终版文档与 18 场景微信开发者工具自测手册定稿**（[README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) · [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md) · [24H_ITERATION_PLAN.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/24H_ITERATION_PLAN.md)）：
     - 全量同步 Round 46–47 极简清爽 2.0 架构、14 个独立子组件与 18 场景点击自测清单（新增分享回流、双版式复制、配比优先与比价工具折叠核对项）。
- **终版全链路验收结果**：
  - `miniapp` `npm run type-check`：**PASS**（0 TS 错误）
  - `miniapp` `npm run build:mp-weixin`：**PASS**（**544.60 KB** = 微信 2MB 上限的 **26.59%**）
  - `pytest`：**731/731 PASS** (24.68s)
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (12.87s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**6/6 PASS**
- **24 小时结项说明**：24 小时持续迭代定时任务（48 次触发 / 累计 **47 轮完整研发迭代**）已无中断圆满收官；8000 端口服务保持在线，随时可在微信开发者工具导入 [mp-weixin](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/dist/build/mp-weixin) 点击体验，或按需开启新一轮专项优化。

---

## Round 48（2026-12-04 16:38 ~ 16:48）— 开启一周持续迭代周期：分享菜单一键采纳/直接比价 + 配比页实时缩放与常亮 + 100 精选菜黄金调料补齐
- **持续运行与健康自愈**：应用户要求开启 **7 天持续迭代定时任务**（`0 */2 * * *`，共 84 轮覆盖整周，严格守住「极简清爽 2.0」体验红线）；巡检发现服务重启后立即自动以守护方式恢复 8000 端口 FastAPI 服务（`recipe_count=1305`，`error_requests=0`）。
- **核心交付**：
  1. **分享菜单社交闭环升级**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue)）：
     - 好友打开分享卡片（`?share_recipes=...&servings=...`）后，预览卡底部直接提供 **「📥 采纳为我的今晚菜单」** 与 **「🛒 直接去比价买菜」** 两个清晰主按钮（含防连点与替换说明），实现好友收到菜单 1 秒同步到自己菜单或直接按本地城市 6 平台比价。
     - 分享弹窗新增顶部单行摘要（菜名、菜数与人数），「🍽️ 菜单+配比」复制版式自动附带家常勺量参考（如 `15ml(约1勺)`、`5g(约1小勺)`）。
  2. **配比页实用度升级 + 全站 14 个子组件 100% 薄荷绿视觉统一**（[cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue) · [BlindBoxSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/BlindBoxSheet.vue) · [GroceryBattleReportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryBattleReportSheet.vue) · [GroceryFrequentRestock.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryFrequentRestock.vue) · [GroceryPriceRadar.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPriceRadar.vue) · [NoteImportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/NoteImportSheet.vue)）：
     - 配比页新增 **1–8 人份原地实时步进器**（严格对齐后端 `linear`/`log`/`step` 缩放公式并同步更新勺量与复制文案，支持「恢复默认」）、**1 行勺量速查**（`1大勺≈15ml · 1小勺≈5g`）以及厨房 **「🔆 常亮」** 开关（离页自动恢复关闭）。
     - 彻底清零最后 5 个子组件的旧橙/米色残留，全站 5 页 + 14 组件 + Web H5 实现 **100% 薄荷绿清爽风格统一**。
  3. **100 道精选种子菜谱黄金调料配比补齐 + 守护单测**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [test_seasoning_ratios.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seasoning_ratios.py)）：
     - 补齐 5 道单调料菜谱（木须肉、包菜鸡蛋火腿焖饭、荷塘小炒、番茄白玉菇嫩豆腐汤、虾皮紫菜蛋花汤）共 12 项标准家常调料配比，实现 100/100 精选菜谱全部具备 `>= 2` 项完整调料配比与非线性缩放校验。
- **验收结果**：
  - 全站遗留旧色检查：**0 处残留**
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（**552.31 KB** = 微信 2MB 上限的 **26.97%**）
  - `pytest`：**737/737 PASS**（+6 项调料配比守护单测，24.55s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (13.90s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**6/6 PASS**
- **下一轮目标（Round 49）**：围绕买菜比价核心痛点与「家常快手下饭菜/高性价比菜谱」持续打磨——扩充 20 道高频高分家常菜（配齐精准主料与调料配比、勺量与一句话窍门），优化比价页「单品跨平台价差一眼对比」轻浮层（不增加主屏复杂度），并做一轮清爽交互的跨端只读质量审查。

---

## Round 49（2026-12-04 17:37 ~ 17:50）— 精选菜谱扩至 120 道 + 单品 6 平台价差轻弹窗 + 修复买菜页 uni-app 编译 P0 隐患 + 清爽 2.0 深度审计
- **健康监测与包体积**：8000 端口持续健康在线（**1,325 道**菜谱可用，0 运行错误）；微信开发者工具一键体检升级至 **7 项全绿（7/7 PASS）**，`mp-weixin` 主包 **566.85 KB**（微信 2MB 上限的 **27.68%**）。
- **核心交付**：
  1. **精选家常快手菜谱 100 → 120 道**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [test_seed_recipes_120.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_120.py)）：
     - 追加 20 道高频高性价比家常快手菜/汤（如虎皮青椒炒蛋、蒜香肉末粉丝煲、萝卜丝煎蛋汤等），每道均为 15–25 分钟、含 `>= 2` 项主辅料 + `3~5` 项定量调料配比 + 一句话火候/调汁窍门，全量通过 6 平台比价与 2→6 人份非线性缩放测试。
  2. **买菜页「单品 6 平台价差轻弹窗」**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 在保持主清单零杂音的前提下，点击待购食材名或估价即可弹出清爽轻弹窗：展示 6 大平台单品预估价排序、每斤参考价、同城最高差价、用途菜品，并支持主动复制搜购词与一键展开平替。
  3. **紧急修复买菜页 P0 uni-app 编译丢导入隐患 + 第 7 项守护门禁**（[groceryHelpers.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/utils/groceryHelpers.ts) · [GroceryBattleReportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryBattleReportSheet.vue) · [GroceryPlatformBars.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPlatformBars.vue) · [GroceryPriceRadar.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPriceRadar.vue) · [check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：
     - 排查发现 uni-app 编译 `mp-weixin` 时会裁剪从 `.vue` 组件具名导入的运行时函数（导致 `grocery/index.js` 出现裸 `useGroceryPriceRadar`/`shoppingPlatforms` 引用）。现已全部抽离至纯 TypeScript 模块 `miniapp/src/utils/groceryHelpers.ts`，实测编译产物正确 `require("../../utils/groceryHelpers.js")`；并在 `check_wechat_devtools_ready.py` 新增第 7 项「组件导入合规」扫描（28 个文件全部 PASS），永久杜绝此类运行时崩溃。
  4. **极简清爽 2.0 跨端深度只读审计（0 P0 / 3 P1 / 7 P2）**：
     - P1-1：好友分享回流「采纳/直接比价」在当前选中多人共享菜单时会覆盖共享菜单（应采纳到个人菜单或直接生成临时报价）。
     - P1-2：部分私房菜不可查看时仍允许提交残缺菜单（有缺菜时应禁用整份采纳/比价并保留重试）。
     - P1-3：好友周菜单直接比价合并去重会少算跨天重复菜（应走周报价并保留重复次数）。
     - P2（7 项）：分享/配比页/详情页勺量换算系数统一（盐 6g vs 5g）；净菜包模式复制配比默认走包装说明；收藏加菜跳转前切回日菜单；冰箱临期统计对齐后端 `freshness`；H5 买菜版分享等待报价就绪再允许复制；H5 菜谱弹窗跳详情保留所选人份；分享买菜版等整桌净采购量就绪。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（**566.85 KB** = 27.68%，`grocery/index.js` 正确 `require("../../utils/groceryHelpers.js")`）
  - `pytest`：**762/762 PASS**（+25 项精选 120 菜测试，28.21s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (13.16s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 50）**：集中清零 Round 49 审计发现的全部 **3 项 P1 + 7 项 P2**（3 路并行修复：首页分享回流与勺量工具统一 + 配比/冰箱/个人中心联动修正 + H5 买菜分享与人份透传修复），把极简清爽 2.0 打磨至零瑕疵状态！

---

## Round 50（2026-12-04 19:37 ~ 19:47）— 清零 Round 49 全部 3 项 P1 + 7 项 P2（极简清爽 2.0 零瑕疵加固）
- **健康监测与就绪体检**：8000 端口持续健康在线（1,325 道菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（主包 **572.26 KB** = 微信 2MB 上限的 **27.94%**，28 个 `.vue`/`.ts` 文件组件导入合规 100% PASS，H5 内联 JS `node --check` 0 语法错误）。
- **核心交付（10/10 审计项全部清零）**：
  1. **首页分享回流与分享面板加固（3 项 P1 + 2 项 P2）**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue)）：
     - `P1-1`：采纳好友菜单或单日直接比价统一落到个人单人菜单（无则自动创建），彻底防止覆盖正在使用的多人共享菜单。
     - `P1-2`：任一分享菜谱加载失败（如无权限的私房菜）时禁用整份采纳与比价，保留单菜配比查看与重试按钮。
     - `P1-3`：好友周菜单直接比价按周报价逐天计次，跨天重复菜品不再被去重少算。
     - `P2-1 & P2-2`：分享买菜版待整桌扣除冰箱后的净采购量就绪才允许复制；分享面板与配比页/详情页统一按调料密度换算勺量（2g 食用盐三端统一输出「约1/3小勺」）。
  2. **配比页、冰箱页、个人中心体验精修（3 项 P2）**（[cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue) · [fridge/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/fridge/index.vue) · [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue)）：
     - `P2-3`：净菜包模式下卡片优先突出包装说明，原菜谱主料/调料折叠为「查看原菜谱参考配比 ▾」，单菜与整批复制仅输出包装说明与可选窍门。
     - `P2-4`：从「我的」收藏把菜加入今晚菜单后，若此前处于周计划模式，跳转首页或买菜前自动切回日菜单并刷新对应报价。
     - `P2-5`：冰箱页顶部「临期/过期」计数与筛选统一消费后端 `freshness` 字段，消除前后端阈值偏差。
  3. **Web H5 体验版 2 项 P2 清零**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - `P2-6`：「分享菜单 → 菜单+买菜」仅在当前菜单报价成功就绪且匹配当前菜品人份时启用复制，杜绝把加载中/失败占位文案复制进剪贴板。
     - `P2-7`：菜谱弹窗在人份刷新期间禁用跳详情，进入「菜品详情与平替」后完整保留用户选定人份及最新配比数据。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **572.26 KB** / **27.94%**）
  - `pytest`：**762/762 PASS** (28.37s)
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**40/40 PASS** (13.92s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 51）**：继续围绕「高性价比快手买菜 + 食材调料配比 + 清爽分享」主线推进——① 扩充 10 城新一线/二线城市菜价系数与线下菜市场兜底（42→52 城、25→30 城菜市场），让更多城市打开即有精准商圈比价；② 为「📤 分享菜单」新增一键生成 **「🍽️ 清爽菜单图文卡片（Canvas 轻量保存相册发朋友圈）」** 能力（零增首屏负担，纯在分享弹窗内按需点击生成）；③ 扩展 E2E 巡检（Case 41）覆盖 120 道精选菜谱与单品比价精度。

---

## Round 51（2026-12-04 21:37 ~ 21:46）— 全国 52 城菜价覆盖 + 30 城 60 点线下菜市场 + 分享菜单 Canvas 2D 清爽菜单图 + 41 场景 E2E
- **健康监测与包体积**：8000 端口持续健康在线（1,325 道菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**，`mp-weixin` 主包 **577.99 KB**（微信 2MB 上限的 **28.22%**）。
- **核心交付**：
  1. **全国城市菜价覆盖 42 → 52 城 & 线下菜市场 25 城 50 点 → 30 城 60 点**（[collector.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/collector.py) · [test_city_price_index.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_city_price_index.py)）：
     - 新增金华、扬州、烟台、洛阳、芜湖、绵阳、宜昌、常州、泉州、中山 10 座热门城市菜价画像（保留原 42 城零变动），并为哈尔滨、海口、长春、太原、温州各补齐 2 处真实参考菜市场（共 30 城 60 点离线兜底），新增 14 项城市/市场回归单测。
  2. **「📤 分享菜单」新增「🖼️ 生成菜单图」（Canvas 2D 薄荷绿杂志风菜单卡）**（[ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue)）：
     - 纯本地 Canvas 2D 离线绘制（零远程图片依赖，免 `downloadFile` 域名风险，DPR 封顶 2x 防低端机 OOM），按需在分享弹窗内点击生成，零增加首屏复杂度；预览浮层支持 `👁 全屏预览/长按转发` 与完整 `scope.writePhotosAlbum` 授权引导保存相册。
  3. **E2E 全链路巡检扩充至 41 场景**（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：
     - 新增 Case 41 实测校验 120 精选菜谱（如虎皮青椒炒蛋 5 项调料 2→6 人份非线性缩放）、52 城城市画像与 6 平台单品包装报价字段完整性。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **577.99 KB** / **28.22%**）
  - `pytest`：**776/776 PASS**（+14 项新单测，28.06s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**41/41 PASS** (13.96s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 52）**：① 优化 `ShareMenuSheet.vue` Canvas 2D 导出参数（对齐逻辑宽高 vs 物理像素 `destWidth`/`destHeight`）并把「生成菜单图」轻量同步支持 Web H5 下载 PNG；② 进一步精简与优化买菜页「一键去买菜」的快捷搜索直达体验（例如在单品比价轻弹窗中支持直达选定平台买菜）；③ 同步更新 `README.md` 与 `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md` 至 120 精选菜 / 52 城 / 30 城菜市场 / 41 E2E / 7 项体检最新规格。

---

## Round 52（2026-12-04 23:37 ~ 23:44）— Canvas 2D 高清屏像素对齐 + H5 下载菜单图 + 单品比价一键直达买菜 + 文档全面同步
- **健康监测与就绪体检**：8000 端口持续健康在线（1,325 道菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（主包 **579.53 KB** = 微信 2MB 上限的 **28.30%**，28 个 `.vue`/`.ts` 文件组件导入合规 100% PASS，H5 内联 JS `node --check` 0 语法错误）。
- **核心交付**：
  1. **Canvas 2D 高清屏导出修复 + Web H5 同步「🖼️ 下载菜单图」**（[ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue) · [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 小程序 Canvas 2D 先按菜品数动态同步逻辑 CSS 高度，导出时严格传逻辑像素 `x: 0, y: 0, width, height` 与物理像素 `destWidth/destHeight`（2x 封顶），消除高 DPR 机型潜在白边，并升级清爽编号圆标（`01`、`02`...）。
     - Web H5 分享菜单弹窗同步上线「🖼️ 下载菜单图」，本地绘制同款薄荷绿杂志风 2x 高清 `wanfan-menu.png` 并一键下载。
  2. **买菜页单品比价轻弹窗一键直达平台去买**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 单品 6 平台价差弹窗内为当前城市已覆盖的平台行增加轻巧 `去买 ›` 按钮，点击仅复制该单品搜购词并跳转所选平台（共用 `relayCopying` 防连点），主清单保持零杂音。
  3. **终版文档同步更新**（[README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) · [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)）：
     - 全面对齐 120 道精选家常菜 / 1,325+ 总菜谱 / 52 城菜价画像 / 30 城 60 点线下菜市场 / 776 单测 / 41 场景 E2E / 7 项微信开发者工具体检及新版自测步骤。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **579.53 KB** / **28.30%**）
  - `pytest`：**776/776 PASS** (29.61s)
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**41/41 PASS** (15.26s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 53）**：① 为「买菜页」新增极简 **「按菜查看用料与估价」轻折叠切换**（不增加默认复杂度，点菜名一眼核对每道菜贡献的采购项）；② 扩充 10 道高人气「周末慢炖/秋冬暖胃煲汤与蒸菜」精选菜谱（120→130 道，全配黄金调料配比与一句话火候窍门）；③ 补齐 `scripts/check_wechat_devtools_ready.py` 自动化单元测试，守护 7 项体检逻辑零回归。

---

## Round 53（2026-12-05 01:37 ~ 01:44）— 精选菜谱扩至 130 道（暖胃煲汤&蒸菜）+ 买菜页极简「按菜」分组视图 + 微信体检脚本 32 项单测
- **健康监测与就绪体检**：8000 端口持续健康在线（**1,335 道**菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（主包 **581.64 KB** = 微信 2MB 上限的 **28.40%**，28 个文件组件导入合规 PASS）。
- **核心交付**：
  1. **精选种子菜谱 120 → 130 道（5 道暖胃煲汤 + 5 道少油烟蒸菜）**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [test_seed_recipes_130.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_130.py)）：
     - 追加 10 道秋冬高人气煲汤与少油烟蒸菜（原 120 道经 SHA-256 逐字节核对零变动），每道均含 `>= 2` 主辅料 + `3~5` 项定量调料配比 + 一句话火候窍门，全量通过 6 平台报价与 2→6 人份非线性缩放测试。
  2. **买菜页待购清单极简「列表 / 分区 / 按菜」三态切换**（[grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - 在原标题行右侧以单排紧凑三态胶囊升级（零增加新行），默认清爽「列表」，切至「按菜」可折叠查看每道菜贡献的待购项及预估花费；跨菜共享食材同步勾选、调价草稿、单品 6 平台价差弹窗与平替展开。
  3. **微信开发者工具一键体检脚本自动化单测**（[test_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_wechat_devtools_ready.py)）：
     - 新增 32 项通过单测 + 1 项严格 `xfail`（精准揪出 `check_build()` 目前只检 `pages/grocery/index.wxml` 未检 `pages/grocery/index.js` 的细微缺口），覆盖全部离线检查项与真实仓库 `--offline` 子进程冒烟。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **581.64 KB** / **28.40%**）
  - `pytest`：**823 passed, 1 xfailed**（+47 项新单测，35.62s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**41/41 PASS** (14.42s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 54）**：① 补强 `scripts/check_wechat_devtools_ready.py` 核心入口清单（同时校验 `pages/index/index.js`、`pages/grocery/index.js`、`pages/cooking/index.js` 等关键 JS 并把 `xfail` 转为 PASS 824/824 全绿）；② 为配比页（`cooking/index.vue`）新增清爽「一键勾选已备齐食材」轻划掉反馈（厨房备菜时按需轻点划线，零增加视觉负担）；③ 对 Round 51–53 新增能力（Canvas 菜单图、单品去买、按菜分组、52 城/130 精选菜）执行一轮只读质量与边界审计。

---

## Round 54（2026-12-05 03:37 ~ 03:45）— 8 入口微信体检转正（826 全绿 0 xfail）+ 配比页轻点划掉备料 + Round 51–53 深度审计
- **健康监测与就绪体检**：8000 端口持续健康在线（1,335 道菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（核心构建入口升级为 **8 项**，主包 **584.42 KB** = 微信 2MB 上限的 **28.54%**）。
- **核心交付**：
  1. **补齐微信开发者工具体检 JS 入口门禁 + 单测零 `xfail` 转正**（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py) · [test_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_wechat_devtools_ready.py)）：
     - 核心入口校验补全 `pages/index/index.js`、`pages/grocery/index.js`、`pages/cooking/index.js`（共 8 个核心入口），移除 `xfail` 全部转正，全库 pytest 达成 **826/826 PASS（0 xfailed）**。
  2. **配比页极简「轻点整行划掉备料」互动**（[cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue)）：
     - 主料与调料均支持整行点击（及键盘无障碍回车/空格）切换已备好态：柔绿小勾 + 纸质删除线 + 约 45% 柔和变灰 + 轻震动反馈；调整 1–8 人份实时缩放时保留已备勾选；仅在某菜有已勾选条目时显示轻巧「重选」小字，复制配比仍完整输出。
  3. **Round 51–53 深度只读质量审计（0 P0 / 2 P1 / 7 P2）**：
     - `P1-1`：周采购分批清单（今日先囤 vs 周中补鲜）前端按合并行 `buy_batch` 筛选会漏掉跨批拆分食材的周中补买项（应直接渲染 `procurement_batches[].items`）。
     - `P1-2`：「按菜」视图把冰箱已完全覆盖的首道菜共享食材也计为该菜待购（应按单菜扣库存后的缺口展示）。
     - `P2`（7 项）：单品比价标签改为「即时达最省」避免次日自提更便宜时误解；盒马无小程序跳转时按钮显示「复制搜购词」；小程序相册保存与 H5 `toBlob` 下载增加关闭/菜单变化异步取消守卫；无高德 Key 时离线菜市场按指定城市隔离（不回退外地市场）；城市中心与内置市场统一 GCJ-02 坐标系；「虾仁蒸水蛋」步骤文案改用 `1:1.5` 比例避免 6 人份与固定 150ml 冲突。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **584.42 KB** / **28.54%**）
  - `pytest`：**826/826 PASS**（0 xfailed，34.96s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**41/41 PASS** (13.57s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**（8 个核心入口完整）
- **下一轮目标（Round 55）**：集中清零 Round 54 审计发现的全部 **2 项 P1 + 7 项 P2（9/9）**（3 路并行：买菜页周分批与按菜缺口+单品文案修复 / 分享弹窗与 H5 异步取消守卫 / 后端离线菜市场城市隔离+GCJ-02 坐标统一+虾仁蒸水蛋步骤文案修正与回归单测）。

---

## Round 55（2026-12-05 05:37 ~ 05:45）— 清零 Round 54 全部 2 项 P1 + 7 项 P2（9/9 零瑕疵加固，838 单测全绿）
- **健康监测与就绪体检**：8000 端口持续健康在线（1,335 道菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（8 核心入口完整，主包 **586.83 KB** = 微信 2MB 上限的 **28.65%**）。
- **核心交付（9/9 审计项全部清零）**：
  1. **后端单菜缺口、离线市场城市隔离、GCJ-02 坐标统一与步骤精修**（[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) · [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) · [collector.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/collector.py) · [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [test_r55_audit_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r55_audit_fixes.py) · [test_v1_complete.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_v1_complete.py)）：
     - `P1-2 后端支撑`：`MergedGroceryItem` 新增向后兼容字段 `dish_buy_amounts`，按真实冰箱库存扣减顺序精确记录各菜实际采购缺口（被库存 100% 覆盖的菜不再计入缺口）。
     - `P2-5 & P2-6`：无高德 Key 时显式指定未收录市场城市返回 `[]`（不再冒充外地市场），坐标兜底严格遵守半径；客户端城市中心与内置离线菜市场统一使用标准 GCJ-02 坐标系，Open-Meteo 天气查询单独保留 WGS-84。
     - `P2-7`：「虾仁蒸水蛋」步骤改用蛋液与温水 `1:1.5` 比例并注明 150ml 仅作 2 人份参考，彻底消除 6 人份缩放冲突；新增 12 项回归单测并同步 1 处旧断言。
  2. **小程序买菜页周分批、按菜缺口与单品弹窗文案精准化**（[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) · [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)）：
     - `P1-1`：周采购「今日先囤 / 周中补鲜」直接按 `procurement_batches[].items` 渲染真实拆分克重、包数与预估价，勾选、复制与批量调价保留批次维度，不再漏掉周中补买食材。
     - `P1-2`：「按菜」视图优先消费 `dish_buy_amounts`，仅归属实际有待购缺口的菜品，共享采购项操作状态同步。
     - `P2-1 & P2-2`：单品 6 平台价差轻弹窗准确区分「自提最省」「即时达最省」「最省」；操作按钮按平台实际跳转能力诚实展示「去买 ›」或「复制搜购词」（如盒马）。
  3. **小程序相册保存 & Web H5 下载异步取消守卫**（[ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue) · [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - `P2-3 & P2-4`：小程序相册保存每步回调校验活跃会话代数与图片路径，H5 下载引入失效令牌，关闭弹窗或菜单清空/变化后旧回调静默中止，杜绝滞后权限弹窗或误下载旧图。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **586.83 KB** / **28.65%**）
  - `pytest`：**838/838 PASS**（+12 项新回归单测，0 xfailed，36.18s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**41/41 PASS** (13.90s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 56）**：① 扩充 10 道高人气「低脂控卡/工作日 15 分钟高蛋白快手菜」（精选种子库 130 → 140 道，全配主料、3~5 项定量调料配比与一句话窍门）；② 为首页新增轻量「菜单快选」体验优化（不增加新卡片，让「🎲 换一桌」旁边或菜品行在 1 秒内更顺手地微调忌口/快捷添菜）；③ 为 Web H5 同步「轻点配比行划掉备料」与单品 6 平台价差精修，保持小程序与 H5 双端体验一致。

---

## Round 56（2026-12-05 07:37 ~ 07:46）— 精选高蛋白低脂快手菜扩至 140 道 + 首页菜单卡顺手度微升级 + Web H5 同步划掉备料与按菜视图
- **健康监测与就绪体检**：8000 端口持续健康在线（**1,345 道**菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（8 核心入口完整，主包 **587.69 KB** = 微信 2MB 上限的 **28.70%**）。
- **核心交付**：
  1. **精选高蛋白低脂 15 分钟快手菜扩充（130 → 140 道）**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [test_seed_recipes_140.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_140.py)）：
     - 追加 10 道 13–15 分钟高蛋白低脂快手家常菜（原 130 道逐字节核验零变动），全部包含 2–3 项主辅料、4–5 项定量调料配比与嫩滑控油窍门，10/10 命中「高蛋白 + 15 分钟以内」组合筛选，新增 16 项回归测试。
  2. **首页今晚菜单卡极简顺手度微升级**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 菜单底行在不增加高度的前提下合二为一为「🧂 食材与调料配比 › | + 加一道菜」双快捷入口；菜品单行副标按需优雅融入「冰箱已有 N 样」；顶部「👥 N人」筛选抽屉首行人数升级为直观 `− N人 +` 步进器。
  3. **Web H5 同步小程序清爽互动**（[index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 做菜配比支持整行点击划掉已备好食材/调料（柔绿小勾 + 删除线 + 45% 变灰 + 单菜「重选」，复制仍完整输出）；买菜清单同步「列表 / 分区 / 按菜」三态切换，优先按 `dish_buy_amounts` 缺口归组且跨菜共享勾选实时同步（`node --check` 0 报错）。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **587.69 KB** / **28.70%**）
  - `pytest`：**854/854 PASS**（+16 项新单测，0 xfailed，38.24s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**41/41 PASS** (13.75s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 57）**：① 为 `RecipeCatalogSheet.vue`（找菜谱弹窗）打磨极简清爽体验（统一薄荷绿视觉细节、清晰突出「高蛋白 / 15分钟快手 / 省钱」快筛胶囊与单菜最省平台预估价）；② 扩充 10 道高人气「经典下饭素菜与快手豆制品」（精选库 140 → 150 道里程碑！全配黄金料汁调料配比与一句话窍门）；③ 扩展 E2E 巡检（Case 42）覆盖 `dish_buy_amounts` 单菜库存缺口分配、离线菜市场城市隔离及温州 GCJ-02 坐标系一致性。

---

## Round 57（2026-12-05 09:37 ~ 09:47）— 精选菜谱达成 150 道里程碑 + 找菜谱弹窗清爽精修 + 42 场景 E2E 全绿
- **健康监测与就绪体检**：8000 端口持续健康在线（**1,355 道**菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（8 核心入口完整，主包 **587.72 KB** = 微信 2MB 上限的 **28.70%**）。
- **核心交付**：
  1. **精选高性价比下饭素菜 & 豆制品扩充（140 → 150 道里程碑）**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [test_seed_recipes_150.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_150.py)）：
     - 追加 10 道 11–15 分钟快手下饭素菜与豆制品（每道 2 人份用量成本约 ¥3.56–¥7.32，原 140 道逐字节校验零变动），全配黄金料汁调料配比与一句话窍门，新增 15 项回归测试。
  2. **找菜谱弹窗极简清爽精修**（[RecipeCatalogSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeCatalogSheet.vue)）：
     - 标题栏并排整合「📝 导入笔记」与关闭按钮，搜索框新增清空 `×` 与右侧紧凑排序循环胶囊（支持 5 种排序循环切换），顶部控件由 5 行减负压缩，菜品行精简为「菜名 + 看配比 › + 单行清爽摘要」并统一薄荷绿风格与安全区适配。
  3. **E2E 全链路巡检扩充至 42 场景**（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：
     - 新增 Case 42 端到端实测验证 `dish_buy_amounts` 单菜库存缺口分配（100g 虾仁优先覆盖蒸水蛋、仅西兰花炒虾仁缺口 180g）、温州 GCJ-02 坐标系一致性、未收录城市离线市场隔离及高蛋白 15 分钟快手菜命中。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **587.72 KB** / **28.70%**）
  - `pytest`：**869/869 PASS**（+15 项新单测，0 xfailed，39.49s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**42/42 PASS** (15.67s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 58）**：① 为 `LocationPickerSheet.vue`（选城市/商圈弹窗）与 `DishCompareSheet.vue`（单菜 6 平台比价弹窗）做清爽薄荷绿与极简交互打磨（例如 `LocationPickerSheet` 按区域/热门清晰分组方便 52 城 1 秒直选，`DishCompareSheet` 同步「自提最省 / 即时达最省」与「去买 › / 复制搜购词」诚实文案）；② 为「分享菜单」支持 **「一键分享本周 5 天清爽菜单图」**（在 `ShareMenuSheet.vue` 周模式下清晰按周一至周五排版渲染 Canvas 菜单图）；③ 同步更新 `README.md` 与 `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md` 至 150 精选菜 / 869 单测 / 42 E2E 最新里程碑。

---

## Round 58（2026-12-05 11:37 ~ 11:45）— 52 城大区快选弹窗 + 单菜比价文案精修 + 周菜单 5 天清爽分享图（双端）+ 文档同步
- **健康监测与就绪体检**：8000 端口持续健康在线（1,355 道菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（8 核心入口完整，主包 **592.23 KB** = 微信 2MB 上限的 **28.92%**）。
- **核心交付**：
  1. **定位选城弹窗（52 城大区快选）& 单菜比价弹窗极简清爽精修**（[LocationPickerSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/LocationPickerSheet.vue) · [DishCompareSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/DishCompareSheet.vue)）：
     - 定位弹窗新增搜索清空按钮 `×`、默认收为 1 行的同城菜价指数折叠卡（展开看四类斤价与混搭建议），以及「热门 + 7 大区」胶囊条实现 52 城 1 秒直选。
     - 单菜比价弹窗按平台实际跳转能力诚实展示「复制搜购词」「去买这道菜 ›」「去多多买菜 ›」，并统一薄荷绿清爽风格与安全区适配。
  2. **「分享菜单图」双端支持本周 5 天清爽周菜单排版**（[ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue) · [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - 小程序 Canvas 2D 与 Web H5 `wanfan-menu.png` 在周计划模式下均自动按周一至周五（最多 7 天）分天排版绘制，展示每日菜名、耗时/估算与整周预估总价/最省平台；单日模式保持原有 `01`/`02` 编号卡片，异步取消守卫完整保留。
  3. **文档与 18 场景微信自测手册全面同步**（[README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) · [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)）：
     - 完整同步至 150 道精选种子菜谱 / 1,355+ 总菜谱 / 869 单测 / 42 E2E / 8 核心入口体检及按菜缺口、配比划掉、52 城大区快选与周菜单图最新自测核对项。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **592.23 KB** / **28.92%**）
  - `pytest`：**869/869 PASS**（0 xfailed，39.02s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**42/42 PASS** (15.98s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 59）**：① 为 `BudgetOptimizeSheet.vue`（整桌省钱优化弹窗）与 `WeeklyPlanOverviewCard.vue`（周计划概览卡）做薄荷绿清爽视觉统一与精简打磨；② 扩充 10 道高人气「周末家庭聚餐/招待硬菜（依然控制 25~40 分钟、黄金料汁调料配比清晰）」（150 → 160 道）；③ 对 Round 56–58 新增改动（找菜谱精修、52 城大区选城、单菜比价、周菜单图、H5 同步）做一轮深度只读质量与边界审计。

---

## Round 59（2026-12-05 13:37 ~ 13:45）— 精选周末聚餐硬菜扩至 160 道 + 整桌省钱/周概览卡薄荷绿统一 + Round 56–58 深度审计
- **健康监测与就绪体检**：8000 端口持续健康在线（**1,365 道**菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（8 核心入口完整，主包 **592.50 KB** = 微信 2MB 上限的 **28.93%**）。
- **核心交付**：
  1. **精选周末家庭聚餐拿手硬菜扩充（150 → 160 道）**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [test_seed_recipes_160.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_160.py)）：
     - 追加 10 道 26–37 分钟零翻车聚餐硬菜（原 150 道逐字节核对零变动），每道均含 2+ 项主辅料、4–5 项定量调料与零翻车火候窍门，新增 15 项回归测试覆盖 6 平台报价与 2→6 人份非线性调料缩放。
  2. **整桌省钱弹窗与周计划概览卡清爽薄荷绿统一**（[BudgetOptimizeSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/BudgetOptimizeSheet.vue) · [WeeklyPlanOverviewCard.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/WeeklyPlanOverviewCard.vue)）：
     - 保持全部 props/emits 与业务逻辑零变动，全面统一薄荷绿视觉，清晰突出「换这几道菜预计省 ¥XX」与周一至周五预算对照，窄屏长文本自适应换行并保留底部安全区。
  3. **Round 56–58 深度只读质量审计（0 P0 / 3 P1 / 4 P2）**：
     - `P1-1`：周菜单打开菜谱库时按单日菜单判断「已添加」而非所选工作日（应传所选日标题与 `currentMealRecipeIds`）。
     - `P1-2`：单菜比价弹窗未排除用户已屏蔽的平台（`is_disabled` 仍被评为最低价并提供跳转）。
     - `P1-3`：对未加入当前菜单的菜点单菜「一键平替」会误改当前菜单其他菜的共享食材采购设置（未加入菜单时仅保留「复制平替词」）。
     - `P2`（4 项）：周菜单底行「配比」应传递所选工作日而非固定 `days[0]`；H5 烹饪打卡成功后自动清空本顿各菜备料划掉状态；H5 买菜「按菜」保留净菜包与菜品归属（不落入「其他待购」）；小程序分享弹窗关闭重开时立即释放被取消的菜单图生成忙态。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **592.50 KB** / **28.93%**）
  - `pytest`：**884/884 PASS**（+15 项新单测，0 xfailed，42.17s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**42/42 PASS** (16.66s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 60）**：集中清零 Round 59 审计定位的全部 **3 项 P1 + 4 项 P2（7/7）**（3 路并行：周菜单菜谱库/配比所选日同步 / 单菜比价屏蔽过滤与未入菜平替守卫 / 分享图关闭释放忙态 + Web H5 打卡清备料与净菜包按菜归组）。

---

## Round 60（2026-12-05 15:37 ~ 15:44）— 清零 Round 59 全部 3 项 P1 + 4 项 P2（7/7 零瑕疵加固）
- **健康监测与就绪体检**：8000 端口持续健康在线（1,365 道菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（8 核心入口完整，主包 **594.73 KB** = 微信 2MB 上限的 **29.04%**）。
- **核心交付（7/7 审计项全部清零）**：
  1. **周菜单所选工作日上下文彻底对齐（P1-1 & P2-1）**（[index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue) · [RecipeCatalogSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeCatalogSheet.vue) · [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue)）：
     - `P1-1`：菜谱库副标题、「已添加」判断、收藏按钮文案（`+ 加入周三菜单`）与实际写入目标统一绑定当前所选工作日，切回「今晚」自动恢复单日菜单。
     - `P2-1`：周菜单底行「配比」入口按当前所选日有无菜品启用并通过 `?day_index=` 路由传参，配比页精准渲染并打卡所选工作日的菜品与库存扣减（非法/越界参数安全回退首日）。
  2. **单菜比价屏蔽平台过滤 & 未入菜单平替防误改守卫（P1-2 & P1-3）**（[DishCompareSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/DishCompareSheet.vue)）：
     - `P1-2`：后端标记或本地屏蔽的平台均排除出即时达最低价、省钱计算与自提价差对比，平台行清晰展示「已屏蔽」且禁用跳转。
     - `P1-3`：未加入当前菜单的菜谱在平替区仅保留「复制平替词」并双重校验菜单归属，杜绝误改整桌其他菜的共享食材采购设置。
  3. **分享图关闭释放忙态 + Web H5 打卡清备料与净菜包按菜归组（P2-2, P2-3 & P2-4）**（[ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue) · [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)）：
     - `P2-4`：关闭小程序分享弹窗即刻复位生成与保存忙态，并防止晚到的旧任务回调干扰新任务忙态或覆盖新图。
     - `P2-2 & P2-3`：H5 打卡成功后自动清除本顿各菜备料划掉状态（未打卡前返回仍保留进度）；H5 买菜页保留净菜包与菜品归属，「按菜」视图准确展示在对应菜名分组下（`node --check` 0 报错）。
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **594.73 KB** / **29.04%**）
  - `pytest`：**884/884 PASS**（0 xfailed，42.58s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**42/42 PASS** (16.82s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 61）**：① 给 `RecipeDetailSheet.vue` 同步周菜单目标日按钮文案（如周模式下显示 `+ 加入周三菜单`）并在菜谱详情中支持清爽「一键查看主料 6 平台参考价」联动；② 扩充 10 道高人气「国民下饭面点/快手主食盖饭（15~20 分钟一锅出，配齐黄金调料配比与一句话窍门）」（精选库 160 → 170 道）；③ 补齐后端「高频快手菜 / 周末聚餐菜 / 菜谱详情 1–8 人份性能压测」守护单测。

---

## Round 61（2026-12-05 17:37 ~ 19:43）— 精选一锅出主食盖饭/拌面扩至 170 道 + 详情周目标/最省平台提示 + 全库 1–8 人份缩放与缓存守护（905 单测里程碑）
- **健康监测与就绪体检**：8000 端口持续健康在线（**1,375 道**菜谱可用，0 运行错误）；微信开发者工具 7 项一键体检 **7/7 PASS**（8 核心入口完整，主包 **595.08 KB** = 微信 2MB 上限的 **29.06%**）。
- **核心交付**：
  1. **精选 13–20 分钟一锅出盖饭/拌面/炒饭/焖饭扩充（160 → 170 道）**（[seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json) · [test_seed_recipes_170.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_170.py)）：
     - 追加 10 道高人气一锅出主食餐（原 160 道逐字节校验零变动），每道含 4 项定量调料与一句料汁/焖饭窍门，新增 15 项回归测试覆盖 6 平台报价与 2→6 人份对数缩放。
  2. **菜谱详情弹窗周目标日文案 & 单行最省平台参考提示**（[RecipeDetailSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeDetailSheet.vue) · [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)）：
     - 周模式下详情底栏动态展示 `+ 加入周三菜单` / `已在周三菜单`，单日模式保持 `今晚菜单` 且兼容个人中心等既有调用方；顶行元信息同排优雅融入「· 最省 某平台」参考提示，零增加视觉行数。
  3. **全精选库 1–8 人份缩放与 5 大热点接口缓存守护单测**（[test_scaling_and_latency_guard.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_scaling_and_latency_guard.py)）：
     - 动态遍历全部精选菜谱验证 1/2/4/6/8 人份次线性单调缩放与零 NaN/负值，校验 5 大热点接口二次命中缓存跳过 DB 查询且返回 JSON 100% 一致，全库 pytest 突破 **905/905 PASS**！
- **验收结果**：
  - `miniapp` `npm run type-check` & `npm run build:mp-weixin`：**PASS**（0 TS 错误，主包 **595.08 KB** / **29.06%**）
  - `pytest`：**905/905 PASS**（+21 项新单测，0 xfailed，47.20s）
  - E2E 全链路巡检（[verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)）：**42/42 PASS** (15.82s，0 报错)
  - 微信开发者工具体检（[check_wechat_devtools_ready.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/check_wechat_devtools_ready.py)）：**7/7 PASS**
- **下一轮目标（Round 62）**：① 为 `NoteImportSheet.vue`（导入小红书/大众点评/下厨房笔记弹窗）与 `BlindBoxSheet.vue`（晚餐盲盒弹窗）做清爽体验微调（支持一键填入「极简配比示例笔记」让新手 1 秒体验导入解析出主料+调料配比，盲盒卡片直出预估菜价与看配比入口）；② 扩充 10 道高人气「夏日/日常爽口凉拌菜与快手开胃小菜」（170 → 180 道，10 分钟免开火/少油烟黄金凉拌汁配比）；③ 同步更新 `README.md` 与 `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md` 至 170/180 精选菜与 905+ 单测最新里程碑。


---

### Round 62（2026-12-05 23:38 · 极简清爽 2.0：10 分钟黄金料汁凉拌菜扩充至 180 精选 + 笔记导入/盲盒配比极简化 + 开发者工具测试号保护与文档同步）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1385`）。
- **外部参考**：检索家常 10 分钟快手凉拌开胃菜与万能凉拌料汁黄金配比（生抽 3 : 香醋 2 : 蚝油 1 : 香油 1 + 蒜末热油激香及控水爽脆口诀），并融入新增 10 道凉拌开胃菜及一键示例笔记。
- **三路并行研发（Codex 池 `acc2`/`acc1`/`acc3`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 231.3s）**：
  1. **精选菜谱扩充 170 → 180 道（`acc2`，231.2s）**：
     - [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json)：前 170 道逐字节不变，末尾新增 10 道 10 分钟级免开火/少油烟黄金料汁凉拌开胃菜（`凉拌黄瓜香干`、`酸辣凉拌金针菇`、`醋拌脆土豆丝`、`糖醋凉拌藕片`、`皮蛋拌嫩豆腐`、`蒜香手撕茄子`、`香菜凉拌牛肉`、`柠香凉拌虾仁`、`酸辣凉拌豆芽`、`糖醋白萝卜丝`），全部严格复用既有食材价格目录、含 3–5 项对数缩放定量调料配比与一句话控水/料汁窍门。
     - [test_seed_recipes_180.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_180.py)：新增全量结构、广州 2/6 人份 6 平台比价与 2→6 人份调料非线性对数缩放回归单测。
  2. **笔记导入 & 预算盲盒极简配比升级（`acc1`，216.4s）**：
     - [NoteImportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/NoteImportSheet.vue)：新增「🥗 万能凉拌汁示例」与「✨ 番茄肥牛示例」双一键新手体验入口；解析预览升级为「🥬 主料配比」与「🧂 调料配比」优先展示，**参考步骤默认折叠**（无步骤时隐藏入口，关闭/重置自动折叠）。
     - [BlindBoxSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/BlindBoxSheet.vue)：拆盒结果每道菜行展示耗时 + 单菜估价，轻点整行可轻量单选展开「🥬 主料 + 🧂 调料 + 💡 窍门」（重抽/切换/关闭自动收起），估价文案统一对齐「预估结算」与「预计省」。
  3. **文档与排障同步（`acc3`，202.0s）**：
     - [README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) 与 [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)：同步至 180 精选 / 1,385+ 总菜谱 / 920 单测 / 42 E2E / 7 项就绪体检 / ~598 KB 主包基线，并补充已登录微信开发者工具 CLI `code 10 (touristappid)` 点「测试号」自动生成 `wx...` 测试号的快速排障指引。
- **微信开发者工具无缝构建保护**：重建 `npm run build:mp-weixin` 时自动保留 `miniapp/dist/build/mp-weixin/project.config.json` 中已绑定的本地测试 AppID（`wxef...`），避免覆盖回 `touristappid` 中断用户实时预览。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **597.92 KB** = 29.20% of 2MB）。
  - `pytest -q backend/tests`：**920/920 PASS**（0 xfailed，47.28s）。
  - `verify_e2e_and_monitor.py`：**42/42 PASS**（16.49s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 63）**：① 对 Round 60–62 新增代码与页面交互发起一次多维只读代码/UX/健壮性审计（覆盖 `NoteImportSheet.vue`、`BlindBoxSheet.vue`、180 精选菜谱与 H5 同步状态）；② 针对微信开发者工具真机/模拟器高频路径，优化 `BudgetOptimizeSheet.vue`（整桌省钱优化）与 `DishCompareSheet.vue`（单菜 6 平台比价）的薄荷绿排版与空态提示；③ 扩充 10 道高口碑「15 分钟快手蛋类/豆腐下饭菜」（180 → 190 道精选）。


---

### Round 63（2026-12-06 01:44 · 极简清爽 2.0：15 分钟快手蛋类/豆腐菜扩充至 190 精选 + 整桌省钱/单菜比价清爽升级 + 只读深度审计）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1395`）。
- **外部参考**：检索 15 分钟快手蛋类与豆腐下饭菜万能鱼香/红烧料汁黄金配比（生抽 3 : 醋 2 : 糖 2 + 嫩豆腐盐水焯定型与滑蛋防碎技巧），融入新增 10 道蛋豆下饭菜。
- **三路并行研发与审计（Codex 池 `acc3`/`acc1`/`acc2`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 261.9s）**：
  1. **精选菜谱扩充 180 → 190 道（`acc3`，261.8s）**：
     - [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json)：前 180 道逐字节不变，末尾新增 10 道 12–15 分钟高口碑蛋类/豆腐下饭菜（`鱼香鸡蛋抱豆腐`、`丝瓜炒鸡蛋`、`青椒洋葱炒鸡蛋`、`香菇肉末烧老豆腐`、`酸辣金针菇烩嫩豆腐`、`韭菜香干炒鸡蛋`、`葱烧虎皮鹌鹑蛋`、`包菜炒鸡蛋`、`尖椒肉丝炒香干`、`番茄毛豆烩豆腐`），全部复用既有价格目录、含 3–5 项对数缩放定量调料配比与一句话防碎/火候窍门。
     - [test_seed_recipes_190.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_190.py)：新增全量结构、上海 2/6 人份 6 平台比价与 2→6 人份非线性对数缩放回归测试（新增 +51 个测试断言）。
  2. **「整桌省钱」与「单菜 6 平台比价」极简清爽升级（`acc1`，156.2s）**：
     - [BudgetOptimizeSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/BudgetOptimizeSheet.vue)：顶部增加城市与人份副标题，选中态统一为薄荷绿底白字（`#2F855A` / `#FFFFFF`），优化换菜明细卡面层级，应用按钮宽度占满。
     - [DishCompareSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/DishCompareSheet.vue)：可用即时达报价按预估结算升序置顶展示（未覆盖随后、已屏蔽置底），最省平台旁增设柔绿「最省」徽标，全屏蔽时给出「即时达平台已全部屏蔽，可在买菜页恢复」清晰提示。
  3. **多维只读代码/UX 审计（`acc2`，249.9s，0 P0）**：
     - 产出 **0 P0 / 7 P1 / 2 P2** 清单，已排入 Round 64 清零专项：
       - P1-1：`NoteImportSheet.vue` 关闭弹窗后迟到回调仍触发跳买菜页竞态；
       - P1-2：`NoteImportSheet.vue` / `BlindBoxSheet.vue` 将可选主辅料归入调料组并丢失「可选」标记；
       - P1-3：`BlindBoxSheet.vue` + `engine.py` 盲盒核价未透传用户已屏蔽平台偏好；
       - P1-4：`ShareMenuSheet.vue` 单日海报在换菜后未校验菜单快照导致旧图预览；
       - P1-5：`ShareMenuSheet.vue` 含私房菜的普通微信转发未提前提示好友不可采纳/推荐协同邀请；
       - P1-6：`grocery/index.vue` 周采购在「全部」与批次间切换时已购勾选键不一致；
       - P1-7：`backend/app/static/index.html` H5 工作周 5 天切换买菜页未携带整周清单与双批范围；
       - P2-1：H5 同步 Round 62 笔记导入双示例/分组/折叠步骤及盲盒单菜估价与配比展开；
       - P2-2：小程序「冰箱省」与 H5「已免配送费」对齐诚实估算口径（「冰箱预计省」/「预计免配送费」）。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **599.01 KB** = 29.25% of 2MB，自动保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**971/971 PASS**（0 xfailed，49.92s）。
  - `verify_e2e_and_monitor.py`：**42/42 PASS**（15.72s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 64 · 审计清零专项）**：三路并行一次性清零 Round 63 审计全部 **7 P1 + 2 P2**（后端盲盒 `disabled_platforms` 透传与单测 + 小程序 4 组件/页面 P1/P2 修复 + Web H5 工作周买菜范围与 Round 62 预览同步），再向 200 道精选迈进！


---

### Round 64（2026-12-06 03:46 · 审计清零专项：Round 63 全部 7 P1 + 2 P2 一次性清零）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1395`）。
- **外部参考**：检索微信小程序菜单分享、海报生成、私房菜权限隔离与多人协同最佳实践，指导本轮私房菜转发提前提示与海报快照作废机制落地。
- **三路并行清零研发（Codex 池 `acc1`/`acc3`/`acc2`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 377.7s）**：
  1. **后端盲盒平台偏好透传与单测（`acc1`，190.2s · 修复 P1-3）**：
     - [schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) & [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)：`BlindBoxRequest` 新增并校验可选 `disabled_platforms` / `preferred_platforms`，`draw_blind_box` 全链路透传至候选核价与 `merge_grocery`，全部即时达平台被屏蔽时优雅返回空平台并以食材参考价结算（HTTP 200）。
     - [test_r64_audit_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r64_audit_fixes.py)：新增 7 项回归测试覆盖屏蔽平台、偏好透传及全平台屏蔽安全兜底。
  2. **小程序 6 文件健壮性与交互修复（`acc3`，377.6s · 修复 P1-1 ~ P1-6 + P2-2）**：
     - [NoteImportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/NoteImportSheet.vue)：修复弹窗关闭/重开后迟到回调误跳买菜页竞态（P1-1）；按调料属性分组并保留可选主辅料的「可选」标记（P1-2）。
     - [BlindBoxSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/BlindBoxSheet.vue)、[api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts) & [mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts)：修复可选主辅料分组（P1-2）；盲盒请求透传 `disabled_platforms` / `preferred_platforms` 并在全屏蔽无报价时展示柔灰调整提示（P1-3）。
     - [ShareMenuSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/ShareMenuSheet.vue)：单日与工作周海报统一菜单快照签名校验，换菜/改份量自动清空旧图并丢弃迟到生成（P1-4）；含个人私房菜时展示薄荷提前提示并引导使用菜单图或协同邀请（P1-5）。
     - [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)：周采购「全部」与「周初/周中」批次勾选双向同步且入库去重（P1-6）；估算文案对齐「冰箱预计省」（P2-2）。
  3. **Web H5 同步与工作周买菜修复（`acc2`，375.5s · 修复 P1-7 + P2-1 + P2-2）**：
     - [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)：工作周 5 天进入/刷新买菜页时按整周 `recipe_ids`、`plan_days` 与 `recipe_day_map` 报价，顶部显示工作周范围徽标并支持「全部 / 周初先买 / 周中补买」切换（P1-7）；同步笔记导入双示例/主料调料分组/默认折叠步骤及盲盒单菜估价、配比手风琴展开与 `disabled_platforms` 透传（P2-1）；买菜与盲盒文案统一「预计免配送费」「预估结算」「预计省」（P2-2）。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **601.56 KB** = 29.37% of 2MB，自动保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**978/978 PASS**（0 xfailed，50.75s）。
  - `verify_e2e_and_monitor.py`：**42/42 PASS**（15.84s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错误 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 65 · 200 精选里程碑）**：① 扩充 10 道高口碑「快手海鲜/河鲜与鱼虾家常菜」（190 → **200 道精选**里程碑，含精准去腥腌制料汁配比）；② 强化 HTTP E2E 巡检新增 **Case 43**（覆盖盲盒屏蔽平台与买菜一致、180–200 新菜谱 6 平台比价与调料缩放）；③ 同步更新 `README.md` 与 `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md` 至 200 精选 / 1,405+ 总菜谱 / 980+ 单测 / 43 场景 E2E 里程碑！


---

### Round 65（2026-12-06 05:45 · 200 道精选里程碑：快手鱼虾海鲜家常菜 + E2E Case 43 + 千测破关 + 全量文档同步）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1405`）。
- **外部参考**：检索 15 分钟家常鱼虾海鲜去腥腌制与蒸鱼豉油/金银蒜蓉黄金配比（蒸鱼豉油 3 : 温水 1 : 糖 0.5 勺、滚水大火快蒸、倒掉蒸盘腥水再泼热油激香），融入 10 道鱼虾新菜。
- **三路并行研发（Codex 池 `acc2`/`acc3`/`acc1`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 287.1s）**：
  1. **精选菜谱 190 → 200 道里程碑（`acc2`，287.0s）**：
     - [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json)：前 190 道逐字节不变，末尾新增 10 道 11–18 分钟快手鱼虾/海鲜家常菜（`白灼鲜基围虾配菜心`、`姜葱清炒河虾`、`蒜蓉金针菇蒸巴沙鱼片`、`干贝冬瓜蒸蛋`、`葱油清蒸草鱼块`、`椒盐香煎基围虾`、`番茄玉米巴沙鱼汤`、`家常红烧鲫鱼`、`干贝丝瓜滚汤`、`青椒炒大虾仁`），31 组食材与参考单价 100% 复用既有目录，全部配备 3–5 项对数缩放定量调料与去腥/火候一句话窍门，总菜谱库突破 **1,405 道**。
     - [test_seed_recipes_200.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_200.py)：新增全量结构、深圳 2/6 人份 6 平台比价与调料非线性缩放回归测试（pytest 正式突破 **1,029 项全绿**）。
  2. **HTTP E2E 扩充至 43 场景（`acc3`，242.4s）**：
     - [verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)：新增并注册 **Case 43**（`Blind-Box Platform Prefs & Curated Recipe Scaling`），实测校验盲盒屏蔽平台与 `/api/v1/grocery` 推荐及结算金额完全一致、6 平台全屏蔽优雅兜底、以及鱼香鸡蛋抱豆腐 5 项调料 2→6 人份对数缩放与总菜谱库数量。
  3. **文档里程碑同步（`acc1`，192.1s）**：
     - [README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) & [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)：全面同步至 Round 65 里程碑（200 精选 / 1,405+ 总菜谱 / 1,029/1,029 pytest / 43/43 E2E / 7/7 DevTools 体检 / ~602 KB 主包），补齐 Round 63–64 新体验与 Case 43 自测条目。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **601.56 KB** = 29.37% of 2MB，保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**1,029/1,029 PASS**（0 xfailed，54.40s）。
  - `verify_e2e_and_monitor.py`：**43/43 PASS**（17.62s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 66）**：① 聚焦**极简 3 段式买菜比价体验**与**冰箱清仓体验**，优化 `miniapp/src/pages/fridge/index.vue` 与 `miniapp/src/pages/profile/index.vue` 的薄荷绿清爽细节与空态/快捷操作体验（零主屏堆砌、零 `.vue` 具名导出）；② 扩充 10 道高口碑「快手下饭菌菇与根茎炒菜」（200 → 210 道精选，秋冬高性价比耐放食材、特别适合工作周周初采购）；③ 对 `miniapp/src/pages/cooking/index.vue` 与 `miniapp/src/pages/fridge/index.vue` 开展专项只读 UX/代码健壮性审计。


---

### Round 66（2026-12-06 07:51 · 210 精选菌菇根茎菜 + 冰箱/我的无死胡同微调 + 只读审计与 2 项并发 P0 立即热修）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1415`）。
- **外部参考**：检索家常 15 分钟菌菇与根茎快手炒菜蚝油蒜香黑椒万能料汁黄金配比（蚝油 2 : 生抽 1 : 黑椒 0.5–1 : 淀粉水 3 勺，根茎预先 1 分钟焯水提速防吸油），融入 10 道耐放高性价比新菜。
- **阶段一：三路并行研发与只读审计（Codex 池 `acc3`/`acc1`/`acc2`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 244.7s）**：
  1. **精选菜谱扩充 200 → 210 道（`acc3`，216.2s）**：
     - [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json)：前 200 道逐字节不变，新增 10 道 12–18 分钟耐放菌菇与根茎下饭菜（`蒜香蚝油杏鲍菇炒山药`、`青椒土豆片炒里脊`、`黑椒蚝油杏鲍菇鸡丁`、`香菇胡萝卜烧土豆`、`姜香白玉菇炒肉丝`、`醋溜胡萝卜藕片`、`豉香白萝卜焖肉片`、`芋头胡萝卜焖鸡丁`、`金针菇蚝油炒肉片`、`春笋香菇烧香干`；并将 `豉香白萝卜焖肉片` 调为 `pork_loin` 猪里脊肉，避免挤占既有五花肉清冰箱单测基线），总菜谱库达 **1,415 道**。
     - [test_seed_recipes_210.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_210.py)：新增全量结构、杭州 2/6 人份 6 平台比价与调料非线性缩放回归测试。
  2. **「冰箱」与「我的」极简无死胡同微调（`acc1`，237.7s）**：
     - [fridge/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/fridge/index.vue)：有临期/过期食材时首卡下方展示单行薄荷清仓提示与「去清仓排菜 ›」（无临期时零渲染）；空冰箱新增「✨ 快录常备食材」直达展开并滚动至常备区。
     - [profile/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/profile/index.vue)：空收藏态新增「去菜单挑菜 ›」零死胡同入口；全页周报、勋章、打卡与分享战报均统一诚实「预计」估算口径。
  3. **多维只读审计（`acc2`，244.6s）**：发现 **2 项并发数据一致性 P0 + 4 项 P1 + 2 项 P2**。
- **阶段二：2 项 P0 + 1 项 P1 立即阻断热修（Codex 池 `acc3`/`acc2`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 285.4s）**：
  1. **后端幂等打卡、原子事务扣减与共享私房菜解析（`acc3`，285.3s）**：
     - [schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py)、[store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py) & [main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)：新增 `client_request_id` 打卡幂等表 `cooking_log_idempotency`（超时重试不重复记账、不重复扣库存，清数据时联动清理）；新增 `fridge_deductions` + `expected_amount` 同事务原子扣减，冲突返回 HTTP 409 并整笔回滚（防丢失协作者补录）；自动扣减按已校验 `menu_id` 解析共享私房菜（修复 P1-1）。
     - [test_r66_p0_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r66_p0_fixes.py)：新增 8 项回归测试覆盖幂等重试、409 并发冲突、单条更新乐观锁及共享私房菜扣库存。
  2. **小程序烹饪页幂等键与单次原子打卡扣减（`acc2`，244.9s）**：
     - [api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)、[mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) & [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue)：逐项确认改为单次 `POST /api/v1/logs` 携带 `client_request_id` 与 `fridge_deductions` 原子提交，超时重试复用原请求 ID；遇 409 冲突自动刷新库存、保留有效勾选项并提示核对后重提。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **603.53 KB** = 29.47% of 2MB，保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**1,088/1,088 PASS**（0 xfailed，59.13s）。
  - `verify_e2e_and_monitor.py`：**43/43 PASS**（18.26s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 67 · 剩余 3 P1 + 2 P2 清零专项）**：① 修复 `index/index.vue` + `mealStore.ts` 邀请返回切桌防开旧协同面板（P1-2）及工作周同一道菜跨日出现逐次传递用餐日期（P1-3，含后端 `grocery` 多日映射兼容单测）；② 修复 `RecipeDetailSheet.vue` 取消已不存在收藏不误锁公开菜谱（P1-4）与 `RecipeCatalogSheet.vue` 游标/ID 去重分页（P2-2）；③ 在 `cooking/index.vue` 与 `RecipeDetailSheet.vue` 展开参考步骤且人数≠原方时增加柔绿缩放提醒（P2-1），并同步更新文档。


---

### Round 67（2026-12-06 09:43 · 审计清零专项：Round 66 剩余全部 3 P1 + 2 P2 一次性清零，单测突破 1,101 项）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1415`）。
- **外部参考**：检索生鲜买菜周计划分批采购、保质期校验与跨日重复菜品合并交互设计，完善跨日重复菜品按用餐日逐次拆批逻辑。
- **三路并行清零研发（Codex 池 `acc1`/`acc3`/`acc2`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 193.9s）**：
  1. **后端 + H5 工作周跨日重复菜品精准分批（`acc1`，186.9s · 修复 P1-3）**：
     - [schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py)、[engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py) & [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)：`GroceryListRequest` 新增向后兼容的 `recipe_days` 逐日数组（长度不匹配返回 HTTP 422）；`merge_grocery` 优先按 `recipe_days` 分别评估每日易腐分批与冰箱剩余保质期（周一与周四做同一道菜时分别落入「周初先买」与「周中补买」，仅剩 2 天保质期的存货只抵扣周一不误抵周四）；Web H5 同步发送 `recipe_days`。
     - [test_r67_audit_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r67_audit_fixes.py)：新增 13 项回归单测覆盖跨日重菜分批、临期保质期精准抵扣、长度校验 422 与旧 `recipe_day_map` 向后兼容。
  2. **小程序邀请防错桌 + 周采购 `recipe_days` + 配比页缩放提示（`acc3`，193.8s · 修复 P1-2 + P1-3 + P2-1）**：
     - [api.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/types/api.ts)、[mealStore.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/stores/mealStore.ts) & [index/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/index/index.vue)：邀请返回前若用户已手动切桌则保留当前桌且绝不误开旧桌协同面板；工作周与好友周菜单比价按菜品出现顺序逐项发送 `recipe_days`。
     - [cooking/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/cooking/index.vue)：展开参考步骤且当前人数≠原方人数时，顶部显示一行薄荷柔绿提示「当前已按 N 人份缩放，用量以上方配比为准」。
  3. **菜谱详情 & 菜谱库健壮性修复（`acc2`，167.7s · 修复 P1-4 + P2-1 + P2-2）**：
     - [RecipeDetailSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeDetailSheet.vue)：多端并发取消收藏遇到 404「未找到该收藏」时视为已取消并同步列表，不再误判「他人共享私房菜」隐藏按钮；步骤区同步加入人份缩放提示。
     - [RecipeCatalogSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/RecipeCatalogSheet.vue)：分页「加载更多」按菜谱 ID 去重合并并准确收敛 `hasMore`，彻底消除跨页新增私房菜导致的重复行。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **604.71 KB** = 29.53% of 2MB，保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**1,101/1,101 PASS**（0 xfailed，58.96s）。
  - `verify_e2e_and_monitor.py`：**43/43 PASS**（18.47s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 68）**：① 扩充 10 道高人气「15 分钟快手鸡肉/牛肉低脂高蛋白家常菜」（210 → **220 道精选**，丰富减脂/健身与家庭晚餐高频主菜选择）；② 强化 HTTP E2E 新增 **Case 44**（覆盖打卡幂等键 `client_request_id`、原子 `fridge_deductions` 409 乐观锁冲突、及跨日重复菜品 `recipe_days` 精准分批）；③ 同步更新 `README.md` 与 `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md` 至 220 精选 / 1,425+ 总菜谱 / 1,100+ 单测 / 44 E2E 里程碑。


---

### Round 68（2026-12-06 11:44 · 220 精选高蛋白鸡/牛肉快手菜 + E2E Case 44 + 1,152 单测全绿与文档同步）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1425`）。
- **外部参考**：检索 15 分钟高蛋白减脂鸡胸肉/牛肉逆纹嫩肉腌制法（生抽+玉米淀粉+食用油锁水）与低卡黑椒照烧黄金配比（生抽 1.5 : 蚝油 0.5 : 糖 0.5 : 黑椒 1.5 : 水 2 勺），融入 10 道高蛋白快手主菜。
- **三路并行研发（Codex 池 `acc1`/`acc2`/`acc3`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 200.5s）**：
  1. **精选菜谱扩充 210 → 220 道（`acc1`，200.4s）**：
     - [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json)：前 210 道逐字节不变，末尾新增 10 道 15 分钟高蛋白低脂鸡肉/牛肉快手菜（`黑椒照烧嫩煎鸡胸配菜心`、`春笋胡萝卜炒牛里脊`、`黑椒口蘑洋葱牛柳`、`荷兰豆滑炒鸡胸片`、`香菇大葱滑炒鸡腿肉`、`蒜香西兰花毛豆鸡胸丁`、`番茄金针菇炒肥牛`、`青椒杏鲍菇炒牛柳`、`胡萝卜黄瓜少油宫保鸡丁`、`白玉菇蚝油嫩炒鸡胸片`），全部复用既有价格目录并配齐 3–5 项对数缩放定量调料与嫩肉火候一句话窍门，总菜谱库达 **1,425 道**。
     - [test_seed_recipes_220.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_220.py)：新增全量结构、成都 2/6 人份 6 平台比价与调料非线性缩放回归测试。
  2. **HTTP E2E 扩充至 44 场景（`acc2`，162.7s）**：
     - [verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)：新增并注册 **Case 44**（`Idempotent Check-in, Atomic Fridge 409 & Multi-Day Split`），实测覆盖 `client_request_id` 严格幂等重试、`fridge_deductions` 过期余量 HTTP 409 回滚、工作周跨日重复菜品按 `recipe_days` 准确拆分 `buy_now` / `midweek_topup` 及长度失配 HTTP 422 校验。
  3. **项目文档与自测手册同步（`acc3`，190.5s）**：
     - [README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) & [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)：已同步至 Round 68 里程碑（220 精选 / 1,425+ 总菜谱 / 1,152/1,152 pytest / 44/44 E2E / 7/7 DevTools 体检 / ~605 KB 主包），补齐 Round 66–67 新体验与 Case 44 复测条目。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **604.71 KB** = 29.53% of 2MB，保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**1,152/1,152 PASS**（0 xfailed，62.86s）。
  - `verify_e2e_and_monitor.py`：**44/44 PASS**（18.28s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 69）**：① 围绕**极简买菜比价与定位体验**优化 `LocationPickerSheet.vue`（52 城定位与折叠菜价指数）与 `WeeklyPlanOverviewCard.vue`（工作周总览卡轻交互与文案一致性，0 `.vue` 具名导出）；② 扩充 10 道高口碑「秋冬快手暖胃砂锅与菌菇鲜汤」（220 → 230 道精选，聚焦 15–20 分钟低油暖汤）；③ 对 `miniapp/src/components/LocationPickerSheet.vue`、`GroceryPlatformBars.vue`、`GroceryPriceRadar.vue`、`GroceryFrequentRestock.vue`、`GroceryBattleReportSheet.vue` 与 `backend/app/pricing.py` 开展专项只读代码/定价审计。


---

### Round 69（2026-12-06 13:51 · 230 精选暖胃快手汤 + 52 城即时模糊匹配 & 周总览单行预览 + 定价专项审计与 2 项计价 P0 立即热修）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1435`）。
- **外部参考**：检索秋冬 15–20 分钟快手暖胃菌菇豆腐瘦肉鲜汤黄金配比（菌菇先煸出鲜、滚水下肉片、关火前放盐与胡椒粉提鲜），融入 10 道低油快手鲜汤。
- **阶段一：三路并行研发与定价专项审计（Codex 池 `acc1`/`acc2`/`acc3`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 237.4s）**：
  1. **精选菜谱扩充 220 → 230 道（`acc1`，205.1s）**：
     - [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json)：前 220 道逐字节不变，新增 10 道 15–20 分钟暖胃快手鲜汤（`香菇嫩豆腐瘦肉蛋花汤`、`冬瓜海带虾皮汤`、`番茄金针菇鸡蛋汤`、`口蘑鲜虾仁滚汤`、`山药胡萝卜鸡胸清汤`、`白萝卜丸子粉丝汤`、`丝瓜白玉菇蛋花汤`、`上海青嫩豆腐丸子砂锅`、`干贝白萝卜清润汤`、`紫菜虾仁蛋花鲜汤`），全部复用既有价格目录与 3–5 项对数缩放定量调料，总菜谱库达 **1,435 道**。
     - [test_seed_recipes_230.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_230.py)：新增全量结构、武汉 2/6 人份 6 平台比价与调料非线性缩放回归测试。
  2. **定位 & 周计划总览清爽微调（`acc2`，155.6s）**：
     - [LocationPickerSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/LocationPickerSheet.vue)：升级本地 52 城即时模糊匹配（全字优先、前缀/包含次之，最多 4 项，输入 1 个字即秒选），「全国城市」旁增设柔灰计数并统一薄荷绿选中态。
     - [WeeklyPlanOverviewCard.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/WeeklyPlanOverviewCard.vue)：选中周一至周五时在下方即时展示「星期：菜名 · 菜名」单行摘要，未选中或无菜品时自动隐藏。
  3. **定价与买菜组件专项只读审计（`acc3`，237.3s）**：复现 **2 项计价 P0 + 6 项 P1 + 2 项 P2**。
- **阶段二：2 项计价 P0 立即阻断热修（Codex 池 `acc1`，`gpt-6.2-sol + ultra + fast`，exit=0，377.3s）**：
  - [pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/pricing.py) & [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)：
    - 修复 P0-1：计数单位小票校准（如「黄瓜 2 根 ¥4」）优先按库存表一致单重换算（`400g/2根`，采购 800g 需 2 份、合计 ¥8），袋/盒等容器包装继续沿用标准规格；
    - 修复 P0-2：私房菜含无参考价且无校准价食材时不再按 ¥0 冒充完整报价或误报「库存已集齐」，而是标记为部分报价并排除出一站购最省推荐，提示校准实价，补录校准价后自动恢复完整比价。
  - [test_r69_p0_pricing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r69_p0_pricing.py)：新增 7 项计价回归测试（全库单测突破 **1,210 项全绿**）。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **605.57 KB** = 29.57% of 2MB，保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**1,210/1,210 PASS**（0 xfailed，66.77s）。
  - `verify_e2e_and_monitor.py`：**44/44 PASS**（19.02s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 70 · 定价/买菜 6 P1 + 2 P2 清零专项）**：① 后端（`engine.py` + `test_r70_pricing_fixes.py`）：修复无券拆单按含运费总价搜索跨免邮最优解（P1-1）、常购补货未知重量库存不覆盖已知充足下限（P1-5）、无即时达方案时菜市场对比不误报「差 ¥0.0」（P1-6）、折扣文案统一「9.6折/9.2折」（P2-2）；② 小程序（`grocery/index.vue`、`GroceryPriceRadar.vue`、`GroceryPlatformBars.vue`、`groceryHelpers.ts`）：修复 Markdown 记账表规格/包数/报价同源一致（P1-2）、降价雷达不把未覆盖历史记成「同城最低」（P1-3）、首选菜已在菜单时自动允许添加第二道推荐菜（P1-4）、价格条保留两位小数且按实际绘制报价归一化（P2-1）。


---

### Round 70（2026-12-06 15:50 · 定价/买菜审计清零专项：Round 69 剩余全部 6 P1 + 2 P2 一次性清零，单测达 1,217 项全绿）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1435`）。
- **外部参考**：检索生鲜电商多平台比价拆单与免运费门槛联合优化算法思路，落地按含运费/会员/红包真实总实付搜索跨免邮最优拆单方案。
- **三路并行清零研发（Codex 池 `acc3`/`acc1`/`acc2`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 444.3s）**：
  1. **后端计价、拆单与常购补货修复（`acc3`，444.2s · 修复 P1-1, P1-5, P1-6, P2-2）**：
     - [engine.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/engine.py)、[test_v1_complete.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_v1_complete.py) & [test_r70_pricing_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r70_pricing_fixes.py)：
       - **P1-1**：双平台拆单改为按商品小计 + 运费 + 会员折扣 + 红包联合搜索最低总价，精准捕捉跨免邮门槛净省方案（比单平台净省 ≥ ¥0.50 且双腿非空时推荐）；
       - **P1-5**：常购补货优先按可确认的新鲜库存下限判定（如 500g 新鲜番茄 + 未知重量袋装库存仍保持「库存充足」，不再误降级为「余量少或临期」，并同步更新 [test_r44_audit_fixes.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r44_audit_fixes.py) 对应旧合约断言）；
       - **P1-6**：当前城市无完整即时达报价时，菜市场对比不再误报「线上即时达仅差 ¥0.0」，改为清晰散称参考提示；
       - **P2-2**：会员折扣文案统一中文小数折数（`9.6折`、`9.2折`）。
  2. **买菜比价组件修复（`acc1`，179.5s · 修复 P1-3, P1-4, P2-1）**：
     - [GroceryPriceRadar.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPriceRadar.vue) & [groceryHelpers.ts](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/utils/groceryHelpers.ts)：个人历史低价展示记录来源，仅对当前城市覆盖的有效报价标注「同城最低」（P1-3）；新增共用辅助函数 `pickNextRadarRecipe`，首选菜已在菜单时自动切换为下一道未加入推荐菜，全部加入后显示「均已在菜单」（P1-4）。
     - [GroceryPlatformBars.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryPlatformBars.vue)：价格条统一保留两位小数（`¥0.01` 不截断为 `¥0.0`），条长按全部实际绘制的正价报价归一化（P2-1）。
  3. **战报/接龙/Markdown 记账表同源一致性与 H5 对齐（`acc2`，430.1s · 修复 P1-2, P2-2）**：
     - [grocery/index.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/pages/grocery/index.vue)、[GroceryBattleReportSheet.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryBattleReportSheet.vue) & [index.html](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/static/index.html)：双端清单、战报、群接龙与 Markdown 记账表统一规格/包数/报价口径（规格已知显示真实 `700g × 1 · ¥4.00`，缺失则标明按平台规格估算）；双端会员折扣统一 `9.6折`/`9.2折`；主控顺手补齐 H5 菜市场对比栏在无完整即时达报价时显示「当前城市暂无完整即时达报价」而不显示 `¥0.00`。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **604.90 KB** = 29.54% of 2MB，保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**1,217/1,217 PASS**（0 xfailed，68.84s）。
  - `verify_e2e_and_monitor.py`：**44/44 PASS**（19.43s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 71）**：① 扩充 10 道高人气「经典川湘粤家常下饭硬菜快手版」（230 → **240 道精选**，聚焦 15–20 分钟精准调味配比）；② 强化 HTTP E2E 新增 **Case 45**（覆盖计数单位小票单重换算、缺价私房菜不冒充 ¥0 一站购、跨免邮拆单优化与 `9.6折/9.2折` 会员摘要）；③ 同步更新 `README.md` 与 `docs/WECHAT_DEVTOOLS_TEST_GUIDE.md` 至 240 精选 / 1,445+ 总菜谱 / 1,220+ 单测 / 45 E2E 里程碑！


---

### Round 71（2026-12-06 17:45 · 240 精选经典川湘粤快手菜 + E2E Case 45 + 1,268 单测全绿与全量文档同步）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1445`）。
- **外部参考**：检索经典川/湘/粤 15 分钟下饭快手菜黄金配比（川菜鱼香 2:2:1:1 / 宫保碗汁、湘菜锅边陈醋激香、粤菜豉汁淀粉封油快蒸），融入 10 道三地风味硬菜。
- **三路并行研发（Codex 池 `acc3`/`acc2`/`acc1`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 214.1s）**：
  1. **精选菜谱扩充 230 → 240 道（`acc3`，214.0s）**：
     - [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json)：前 230 道逐字节不变，新增 10 道 13–19 分钟经典川湘粤快手下饭菜（川菜 4 道：`川味水煮里脊嫩肉片`、`川味鱼香杏鲍菇肉丝`、`家常宫保虾仁丁`、`麻辣豆豉干煸四季豆`；湘菜 3 道：`湘味小炒里脊肉片`、`湘式剁椒蒸芋头肉片`、`湘味韭菜香干炒肉丝`；粤菜 3 道：`广式豉汁粉丝蒸牛柳`、`粤式姜葱滑炒鸡腿肉`、`广式蒜蓉蚝油生菜虾仁`），每道配备 5 项定量对数缩放调料与一句话窍门，总菜谱库达 **1,445 道**。
     - [test_seed_recipes_240.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_240.py)：新增全量结构、三大菜系分布、南京 2/6 人份 6 平台比价与调料非线性缩放回归测试。
  2. **HTTP E2E 扩充至 45 场景（`acc2`，155.5s）**：
     - [verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py)：新增并注册 **Case 45**（`Piece-Weight Calibration, Unpriced Guard & 9.6/9.2 Discounts`），端到端验证叮咚黄瓜 `400g/2根 × 2 = ¥8` 单重换算、缺价私房菜防 ¥0 完整报价与待校准提示、上海 `9.6折/9.2折` 会员摘要与乌鲁木齐散称参考提示，并彻底清理临时 OpenID 数据。
  3. **文档与测试指南同步（`acc1`，202.4s）**：
     - [README.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/README.md) & [WECHAT_DEVTOOLS_TEST_GUIDE.md](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)：全面同步至 Round 71 基线（240 精选 / 1,445+ 总菜谱 / 1,268/1,268 pytest / 45/45 E2E / 7/7 DevTools 体检 / ~605 KB 主包），补齐 Round 69–70 升级说明与 Case 45 自测条目。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **604.90 KB** = 29.54% of 2MB，保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**1,268/1,268 PASS**（0 xfailed，72.88s）。
  - `verify_e2e_and_monitor.py`：**45/45 PASS**（19.49s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 72 · 250 精选阶段里程碑 + 后端安全/架构深审）**：① 扩充 10 道高人气「15 分钟快手江浙本帮与东北家常暖菜」（240 → **250 道精选里程碑**，涵盖清鲜甜咸与冬日热菜）；② 对 `backend/app/main.py`、`backend/app/store.py`、`backend/app/llm.py` 与 `backend/app/collector.py` 开展专项只读安全/并发/异常处理审计；③ 优化 `OnboardingGuideCard.vue` 与 `GroceryFrequentRestock.vue` 的极简薄荷绿视觉与无障碍细节（0 `.vue` 具名导出）。


---

### Round 72（2026-12-06 19:52 · 250 道精选里程碑 + 新手引导彻底清零旧暖橙色 + 后端安全/并发深审与 5 项 P0 立即热修）
- **健康巡检**：`http://127.0.0.1:8000/health` 与 `/api/v1/metrics` 持续在线健康（`error_requests=0`，`recipe_count=1455`）。
- **外部参考**：检索江浙本帮与东北家常 15 分钟快手菜葱油/糖醋/蒜蓉万能碗汁黄金配比（生抽 2 : 醋 2 : 糖 1.5–2 : 蚝油 1 : 水 2 勺），融入 10 道江浙/东北新菜。
- **阶段一：三路并行研发与后端安全深审（Codex 池 `acc1`/`acc2`/`acc3`，`gpt-6.2-sol + ultra + fast`，全部 exit=0，总耗时 223.1s）**：
  1. **精选菜谱 240 → 250 道里程碑（`acc1`，183.5s）**：
     - [seed_recipes.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/data/seed_recipes.json)：前 240 道 SHA-256 校验逐字节一致，末尾新增 5 道江浙菜（`本帮葱油焖河虾`、`江南糖醋里脊炒脆藕`、`本帮油焖春笋香菇`、`葱油嫩豆腐鸡丝`、`本帮青菜香干炒肉丝`）与 5 道东北菜（`东北蒜蓉烧茄子土豆`、`东北酱香豆角焖土豆`、`东北酸菜粉丝炖丸子`、`东北尖椒干豆腐炒肉片`、`东北蒜香醋溜白菜木耳`），总菜谱库达 **1,455 道**。
     - [test_seed_recipes_250.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_seed_recipes_250.py)：新增全量结构、地域菜系校验、北京 2/6 人份 6 平台比价与调料非线性缩放回归测试。
  2. **新手引导彻底薄荷绿化 & 常购补货微调（`acc2`，78.6s）**：
     - [OnboardingGuideCard.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/OnboardingGuideCard.vue)：彻底清零全小程序最后残留的暖橙/棕色旧色系，全面统一为薄荷绿，并将 3 步文案同步至极简清爽 2.0（1,450+ 菜谱与菜单分享、6 平台比价、主料/调料配比与冰箱抵扣）。
     - [GroceryFrequentRestock.vue](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniapp/src/components/GroceryFrequentRestock.vue)：区分待补与库存充足薄荷绿徽标，补齐无障碍标签，复制搜购词改为单次自定义轻提示防真机双 Toast 闪烁。
  3. **后端安全/鉴权/并发只读深审（`acc3`，223.0s）**：定位 **5 项安全/数据完整性 P0 + 7 项 P1 + 2 项 P2**。
- **阶段二：5 项后端 P0 立即阻断热修（Codex 池 `acc2`，`gpt-6.2-sol + ultra + fast`，exit=0，361.4s）**：
  - [cloudrun.json](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/deploy/cloudrun.json)、[main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py)、[store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py)、[schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py) & [llm.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm.py)：
    - **P0-1**：Cloud Run 生产模板默认开启 `WANFAN_REQUIRE_AUTH=true`，并支持可选网关令牌 `WANFAN_TRUSTED_GATEWAY_TOKEN` 防直连伪造 OpenID；
    - **P0-2**：`PUT /api/v1/llm/config` 与 `PUT /api/v1/location/amap-config` 统一管理员令牌鉴权，生产环境缺失管理员令牌时 Fail-Closed 返回 403；
    - **P0-3**：隔离归属未知的历史私房菜行（`owner_openid=""`），彻底杜绝跨账号泄露；
    - **P0-4**：核心请求模型与存储层拒绝 `inf`/`-inf`/`nan` 非有限数值，私房菜读取自动跳过历史坏行防整批崩溃；
    - **P0-5**：拍照识别无视觉模型或失败时返回空列表与重试提示，绝不写入虚假演示库存（并同步 [verify_e2e_and_monitor.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/scripts/verify_e2e_and_monitor.py) Case 9 诚实兜底断言）。
  - [test_r72_p0_security.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r72_p0_security.py)：新增全量 P0 安全与数据完整性回归测试（全库单测突破 **1,342 项全绿**）。
- **全链路验证结果（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **605.00 KB** = 29.54% of 2MB，保留本地测试 AppID `wxef...`）。
  - `pytest -q backend/tests`：**1,342/1,342 PASS**（0 xfailed，78.05s）。
  - `verify_e2e_and_monitor.py`：**45/45 PASS**（18.35s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **下一轮目标（Round 73 · 后端安全/健壮性 7 P1 + 2 P2 清零专项）**：三路并行一次性清零 Round 72 审计剩余全部 **7 P1 + 2 P2**：① `main.py` + `store.py`（事务内复核私房菜归属防恢复已撤回共享、库存行版本防改单位绕过乐观锁、账号清除同步清理个人缓存与轮换退出/移交菜单邀请码、拍照 Base64 格式/尺寸上限、422 校验错误白名单脱敏）；② `llm.py`（LLM 熔断原子更新 + 整次调度截止时间、`ask_chef` 仅缓存已验证响应且坏缓存自动兜底、上游回包读取体积上限）；③ `collector.py`（上游响应读取与压缩包总解压体积/条目数上限、单源异常隔离防 `RecursionError` 中断整批同步、禁用不安全跨站重定向或白名单复核、日志查询串脱敏）+ 专项回归单测 `test_r73_security_hardening.py`。


---

### Round 73（2026-12-06 22:45 · 后端安全与健壮性收官加固：7 P1 + 2 P2 全部清零，1,414 单测 + 45 E2E + 7 体检全绿，推送 `origin/main` 收官）
- **三路安全与并发加固（Codex 池 `acc1`/`acc3`/`acc2`，`gpt-6.2-sol + ultra + fast`；Track 2 & Track 3 `exit=0`，Track 1 完成代码与 20KB 单测落盘后在 540s 超时，由主控补齐 2 处旧测试兼容与 `store.py` 兼容调用后全量 1,414 项单测全绿）**：
  1. **事务、库存行版本与脱敏加固（`acc1` + 主控收尾）**：
     - [schemas.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/schemas.py)、[store.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/store.py)、[main.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/main.py) & [test_r73_store_main_hardening.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r73_store_main_hardening.py)：加菜写事务内复核私房菜归属与共享权限；`fridge_items` 新增自增 `version` 列与 `expected_version` / `expected_unit` 乐观锁（修改单位也会触发 409）；清除账号同步清理个人缓存并轮换退出/移交菜单邀请码；拍照接口限制 Base64 8MB 上限与合法图片魔数校验；`RequestValidationError` 按 `{"loc", "msg", "type"}` 严格白名单脱敏杜绝回显敏感输入。
  2. **LLM 网关高可用加固（`acc3`，394.2s）**：
     - [llm.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm.py) & [test_r73_llm_hardening.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r73_llm_hardening.py)：上游回包 2 MiB 流式读取上限；熔断状态加锁原子更新且每池冷却到期仅放行单次半开探测，串行调度总预算 15s；`ask_chef` 仅缓存已验证响应且坏缓存自动自愈。
  3. **数据采集容错与防 SSRF 加固（`acc2`，437.5s）**：
     - [collector.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/collector.py) & [test_r73_collector_hardening.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/tests/test_r73_collector_hardening.py)：HTTP 回包 16 MiB 流式上限、ZIP/TAR 归档上限 5,000 条目 / 64 MiB 总解压量并防路径穿越；深层 JSON `RecursionError` 与单源异常隔离不阻断健康来源入库；拒绝上游盲目重定向；敏感查询参数日志脱敏为 `***`。
- **最终收官全链路验证（全绿）**：
  - `npm run type-check && npm run build:mp-weixin`：**PASS**（0 TS 报错，主包 **605.00 KB** = 29.54% of 2MB）。
  - `pytest -q backend/tests`：**1,414/1,414 PASS**（0 xfailed，84.24s）。
  - `verify_e2e_and_monitor.py`：**45/45 PASS**（20.95s，0 错误）。
  - `check_wechat_devtools_ready.py`：**7/7 PASS**（8 核心入口 + H5 内联 JS 0 语法错 + 28 个 `.vue`/`.ts` 零 `.vue` 具名运行时导入）。
- **任务结项**：按用户要求将全部最新代码推送至 GitHub `origin/main` 并结束持续迭代定时任务。
