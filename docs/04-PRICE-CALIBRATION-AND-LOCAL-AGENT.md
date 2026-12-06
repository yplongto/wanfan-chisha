# 04 · 价格校准与个人自用端侧 Agent

路线 1 覆盖零售包装估价、单菜成本、实价校准和官方商品接入。路线 3 定义个人买菜任务的交接契约与端侧执行边界，并提供独立演练脚本。

## 1. 路线 1 · 生产合规架构

### L1 · 零售包装规格估价与单菜成本拆分

以菜谱的 `ingredient_id`、单位、`ref_price_per_unit` 和城市系数为估价基线。按常见零售规格推算净含量、包装单位和参考单包价。食材规格缺失时按品类或计量单位估算。克、毫升和个数分别在同一量纲内换算，盒、袋、把等包装单位需要已知净含量才能换算为另一单位。估算规格需在采购时核对。

| 核算项 | 计算与展示 |
| --- | --- |
| 食材用量成本 | 先沿用快引擎的非线性用量缩放，再以 `scaled_amount × 估算单位价` 逐项计价。展示用量、单位价、食材估价和来源。 |
| 每道菜明细 | 按 `recipe_id` 给出食材分项、单菜用量成本、预计补购成本与冰箱省钱金额。可用 `servings` 折算人均成本。净菜替代启用时按净菜估价计入采购。 |
| 整单包装支出 | 合并多道菜的同一食材，扣除可换算的冰箱库存后，按 `ceil(待购量 ÷ 每包装净含量)` 估算包装数。采购估价按整包装计，运费与起送差额单列。 |

例如一道菜需要 320 g 鸡胸肉，500 g 每袋参考价为 12 元，则这道菜的用量成本为 7.68 元，采购一袋预计支出 12 元。若另一道菜还需 100 g，整单汇总至 420 g 再取整，仍只需一袋。核对整单预算时应使用整单包装估价，直接相加各菜的独立包装估价可能重复计入同一袋食材。

`POST /api/v1/plans/generate` 返回 `days[].dishes[].estimated_dish_cost` 和菜内 `ingredients[].estimated_cost`。路线 1 在 `POST /api/v1/grocery` 中通过 `dish_cost_breakdowns` 提供逐菜拆分，通过 `estimated_checkout_total` 和 `platform_quotes` 展示整单包装估价及各平台含配送应付试算。分项保留 `price_source`、`pack_label` 和 `packs_needed` 等信息，便于核对价格来源和包装口径。

### L2 · 小票与实测价本地校准

实测价写入应用实例的本地 SQLite `price_observations`，按请求关联的 `openid` 隔离。表以 `(openid, ingredient_key, platform_id)` 为唯一键，更新时覆盖该食材与平台的上次校准值。记录保留食材名 `ingredient_name`、可选 `ingredient_id`、`pack_size`、`pack_unit`、`pack_price`、`unit_price`、`source` 和录入时间 `observed_at`。`platform_id` 可取 `xiaoxiang`、`dingdong`、`hema` 或通用的 `general`。生产环境的身份由受信网关注入。

| 接口 | 用法 |
| --- | --- |
| `GET /api/v1/prices/calibrations` | 查询本人已保存的校准记录，返回实测规格、单位价、来源和录入时间。 |
| `POST /api/v1/prices/calibrations` | 提交核对后的食材名、规格和单包实付价。可附 `ingredient_id`、`platform_id` 和 `source`，手工录入来源默认为 `manual`。 |
| `DELETE /api/v1/prices/calibrations/{obs_id}` | 删除本人的指定校准记录。 |
| `POST /api/v1/prices/receipt-parse` | 提交小票 `text`，可附 `platform_id`。例如 `叮咚买菜\n鸡腿肉 400g ¥12.80`。返回 `parsed` 候选和 `saved` 已保存记录。传 `auto_save: false` 先预览，再提交核对后的结果。`auto_save` 默认 `true`，适用于本人已核对的文本，匹配的商品行会在一个事务内写入。 |

录入时使用商品行折扣后的单包实付价。若小票列的是多包合计，先核对件数再折算单包价格。运费、赠品和无法分摊的订单优惠单独核对。`pack_price ÷ pack_size` 得到观测单位价，购买用量按同量纲换算。平台估价优先取本人同平台的可比规格，其次查通用校准。实测价已体现购买地价格，直接用于同口径估算。缺少可比校准时查已授权的 L3 报价，最后回退至 L1。

小票图片可先在本机 OCR，再将核对后的商品行作为文本提交。持久化数据仅保留校准所需的商品字段，应用日志也应排除小票原图、订单号、手机号和支付信息。

### L3 · 官方联盟与开放平台 API 接入点

`AffiliatePriceAdapter.fetch_pack` 预留服务端官方报价查询。后续接入时按 `ingredient_id`、搜索词、地区和所需规格查询已授权货品，并由官方转链能力提供单品直达链接。报价携带平台、SKU、包装净含量、价格条件和报价时间。规格、地区和有效期可核实时才纳入同口径比价，并以来源和时间展示。

- 淘宝联盟预留已授权商品查询及官方转链，单品链接采用联盟返回的结果。[淘宝联盟官方入口](https://aff.alimama.com/)
- 美团联盟预留获准业务的商品匹配与推广链接，仅在合作权限覆盖目标 SKU 且官方可生成单品链接时展示直达入口。[美团联盟官方入口](https://union.meituan.com/)
- 京东联盟预留获准的 SKU 查询和商品转链，将报价和单品直达链接关联到同一 SKU。[京东联盟开放平台接入说明](https://jos.jd.com/doc/channel.htm?id=994)

上线以实际取得的应用资质、推广位、可用字段和跳转权限为准。密钥留在服务端，遵守平台的数据使用、缓存与展示约定，向用户标明推广链接。无授权、无货或报价失效时使用 L2 或 L1，并提供现有的手动搜索接力。用户通过官方链接自行打开商品页。

## 2. 路线 3 · 个人自用端侧 GUI Agent 预留方案

**仅限个人自用，严禁打包进公开微信小程序。** 用户在本人设备和本人零售账号上主动发起一次任务。导出和执行仅限本机或经本人授权的私有环境。公开部署应在网关阻断外部任务导出请求，公开小程序仅提供路线 1 的比价与手动接力。

### 2.1 · 本机交接契约

`POST /api/v1/grocery/export-agent-task` 接收 `application/json`，成功时返回 `200` 和任务 JSON。导出沿用买菜清单的合并与冰箱抵扣，按选定平台计算包装和单包价格上限。只有 `items` 和 `ready_to_cook_items` 都为空时，才表示无需采购。导出过程只生成清单。

请求示例

```json
{
  "recipe_ids": ["oss_gongbaojiding"],
  "servings": 2,
  "target_platform": "xiaoxiang",
  "price_tolerance_ratio": 1.25
}
```

请求包含菜谱 ID 数组 `recipe_ids`。`servings` 为 1 至 8 的整数，默认 `2`。`target_platform` 可取 `xiaoxiang`（小象超市，默认）、`dingdong`（叮咚买菜）或 `hema`（盒马鲜生）。`price_tolerance_ratio` 为有限正数，默认 `1.25`，表示单包参考价上浮最多 25%。还可传 `ready_to_cook_recipe_ids`、`pantry_ingredients`、`excluded_ingredient_ids`（默认均为空数组）、`exclude_pantry_staples`（默认 `true`）和 `city_tier_factor`（默认 `1.0`，范围 `0.7` 至 `1.5`）。

响应字段示例

```json
{
  "schema_version": "wanfan-local-cart-agent/v1",
  "usage_scope": "personal_self_use_only",
  "target_platform": "xiaoxiang",
  "platform_name": "美团小象超市",
  "servings": 2,
  "stop_before_payment": true,
  "safety_notice": "仅供本人购物使用，付款前由本人核对并确认。",
  "estimated_checkout_payable_total": 15.80,
  "items": [
    {
      "ingredient_id": "chicken_thigh",
      "name": "去骨鸡腿肉",
      "search_keyword": "去骨鸡腿肉",
      "required_amount": 260,
      "unit": "g",
      "pack_label": "400g/盒",
      "packs_needed": 1,
      "max_acceptable_pack_price": 16.00,
      "substitutes": ["鸡胸肉"],
      "used_in_dishes": ["家常宫保鸡丁"]
    }
  ],
  "ready_to_cook_items": []
}
```

- `schema_version: wanfan-local-cart-agent/v1`、`usage_scope: personal_self_use_only` 和 `stop_before_payment: true` 是交接的必填固定值。执行器仅接受支持的版本和作用域，并要求停止标记严格为 JSON 布尔值 `true`。任务 JSON 禁止携带零售账号凭证、地址、付款方式或点击指令。
- `target_platform`、`platform_name` 和 `servings` 供本人核对。`safety_notice` 为展示文案。`estimated_checkout_payable_total` 是所选平台的整单预计应付，含估算配送费，金额单位为人民币元。
- `items[]` 内的 `ingredient_id`、`name` 和 `search_keyword` 用于食材识别和检索。`required_amount`、`unit` 是抵扣后的待购量，`pack_label`、`packs_needed` 是参考包装规格和数量。`substitutes` 和 `used_in_dishes` 供本人核对。`ready_to_cook_items[]` 单列可在目标平台购买的净菜，包含 `sku_keyword`、`estimated_price`、`platforms` 和 `saves_minutes`。
- `max_acceptable_pack_price` 为同规格单包价格上限，按 `参考单包价 × price_tolerance_ratio` 向下截至分。应先核对商品规格、覆盖所需数量的包数和实际折扣条件。报价超限、上限为零、包装规格不同或商品无法可靠匹配时暂停该项。净菜缺少单包上限，替换商品或增减件数也应由本人确认。

### 2.2 · 端侧接入与人工接管

三种接入方式共享同一流程。本人启动任务并检查目标平台和清单 → 在已登录的官方页面上读屏比价 → 按最少可用整包装数把合格商品加入购物车 → 核对购物车和费用 → **强制停在结算核对页，由本人接管并确认付款**。

| 自用执行器 | 接入方式 |
| --- | --- |
| 本机 Phone Agent | 在本人手机上导入任务 JSON，手动打开目标平台。本人授权读取当前商品界面，在前台完成搜索、规格比价和加购。 |
| Android 无障碍助手 | 本人手动开启无障碍服务并触发指定任务。将读取和交互限定在目标应用的前台商品页与购物车，通过可访问性标签确认控件、数量和状态。 |
| 桌面浏览器助手 | 本人在浏览器内打开官方站点并登录。助手在明确授权的标签页读取页面内容，使用普通页面交互搜索和加购，限定在已确认的官方站点。 |

加购前对照购物车已有件数，加购后读回 SKU、规格和数量。状态异常或页面变化时暂停核对，避免重试造成重复加购。结算核对页只允许查看金额和配送信息。若进入核对页的动作可能提交订单或触发支付，应在购物车停止交给本人。

执行器必须禁止点击提交订单、确认支付或任何免密下单入口，禁止获取或自动输入支付密码、验证码，也不得代做人脸或指纹确认。遇到登录验证、授权弹窗、无法辨认的按钮、价格跳变或库存变化时暂停，由本人接管。端侧仅使用平台允许的前台交互，禁止绕过验证码和风控、调用未授权私有接口或批量采集商品信息。

### 2.3 · 运行独立演练脚本

从仓库根目录使用 Python 3.12 环境运行，依赖 `httpx`。`--dry-run` 默认开启，脚本只请求本项目 API、打印核对表与演练步骤，并可导出 JSON。脚本没有平台点击或下单能力。

```bash
python3.12 -m pip install httpx
python3.12 scripts/local_cart_agent_stub.py --recipes oss_gongbaojiding,oss_qingzhengluyu \
  --servings 2 --platform xiaoxiang --tolerance 1.25 \
  --output-json /tmp/wanfan-cart-task.json --dry-run
```

`--base-url` 默认为 `http://127.0.0.1:8000`，需指向提供任务导出接口的后端。省略 `--recipes` 时调用 `POST /api/v1/plans/generate` 取得今日推荐菜，再以菜谱 ID 请求导出。`--platform` 对应 `target_platform`，`--tolerance` 对应 `price_tolerance_ratio`。接口错误和无效任务会终止演练。
