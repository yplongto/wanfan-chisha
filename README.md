# 晚上吃啥儿 · 晚饭吃啥

面向个人和家庭的晚餐助手。微信原生小程序保留「晚上吃啥儿」的暖米色界面、拿手菜单、共享冰箱和周日历，可选接入「晚饭吃啥」的菜谱、排菜与比价后端。仓库也提供 FastAPI 驱动的 Web H5 预览和 uni-app 微信构建入口。

| 入口 | 位置 | 能力 |
| --- | --- | --- |
| 微信原生小程序 | `miniprogram/`、`project.config.json` | 本地菜单、几人食、冰箱、买菜清单、实拍菜图。可启用微信云开发和 FastAPI。 |
| 微信云开发 | `cloudfunctions/` | 多人菜单和共享冰箱、照片识别、授权服务实时报价。 |
| FastAPI 与 Web H5 | `backend/`、`backend/app/static/index.html` | 菜谱库、排菜引擎、比价与定位、跟做时间线、SQLite、LLM 网关和 H5。 |
| uni-app 微信小程序 | `miniapp/` | Vue 3、Pinia、TypeScript 实现的「菜单」「买菜」「我的」。 |

## 微信原生小程序

用微信开发者工具导入仓库根目录。可选择测试号，也可将自己的 AppID 填入 `project.config.json`。配置中的小程序目录为 `miniprogram/`，云函数目录为 `cloudfunctions/`。暖米色主题和 ChillRoundM 字体由 `miniprogram/app.wxss` 配置。

1. 在「拿手菜单」点「文字录入」，输入菜名和食材说明，点「识别食材」，核对名称和用量后保存。个人菜单保存在本机，首次打开的两道菜带「示例」标记。菜品左滑后点「删除」可移除。
2. 在「冰箱」输入已有食材，启用照片识别后也可拍照核对。每个菜单使用各自的库存，共享成员都可以放入或移除食材。切换菜单后，「拜托了冰箱」和买菜清单跟随当前菜单。访客和未启用云开发的个人库存保存在本机。
3. 在「设置」调整几人食、单餐预算、荤素、口味、难度，查看五日计划并汇总备菜。首页「给我推荐菜单」按这些设置更新所选日期的菜单。退出登录会切到访客模式，重新登录可恢复本机账号资料。
4. 「买菜清单」按食材名称和可换算的单位扣除库存。点食材可标记免买，长按可复制食材名。点平台卡可复制剩余待买清单，配置授权入口后可跳转。报价明细支持手动录入食材小计、配送和其他费用。

本地排菜的食材费用和净菜包价格来自内置参考值。可选菜和五日计划的重复程度随筛选条件变化。

### 连接 FastAPI 后端

1. 按[本地启动](#本地启动-fastapi-和-web-h5)运行后端，先确认 `GET /health` 返回 `"status":"ok"`。
2. 编辑 `miniprogram/config.js` 的 `apiBaseUrl`，或在小程序「设置 → 全栈后端连接与健康检查」保存当前设备的服务地址。开发者工具模拟器可使用 `http://127.0.0.1:8000`，调试时在「详情 → 本地设置」关闭合法域名检查。真机和发布版使用设备可访问的 HTTPS 地址，并在微信公众平台将域名加入 `request` 合法域名。填写服务基地址，客户端自动附加 `/api/v1`。
3. 重新编译后，在开发者工具 Network 面板查看 `/health` 和所用功能的 `/api/v1/...` 请求。将 `apiBaseUrl` 留空并清除设备保存的服务地址，即可使用本地和已配置的微信云开发功能。

原生端通过 `backend-client.js` 请求 FastAPI，`fullstack-adapter.js` 转换菜谱标识、食材、排菜、比价、定位、时间线和省钱报告。后端菜谱标识保存在 `backendRecipeId`，供共享菜单、买菜和跟做复用。`cloudEnvId` 用于微信云开发，可与 `apiBaseUrl` 同时配置。

### 微信云开发

用自己的微信小程序 AppID 开通云开发，将环境 ID 填入 `miniprogram/config.js` 的 `cloudEnvId`。在微信开发者工具右键分别上传并部署需要的云函数，选择云端安装依赖，使用 Node.js 18 或更高版本。

| 云函数 | 功能 | 环境变量与部署设置 |
| --- | --- | --- |
| `menuRoom` | 多人菜单与共享冰箱 | 使用当前云环境。创建 `menu_rooms` 和 `menu_fridges` 文档集合，均设为「仅管理员可读写」或等效规则 `{"read": false, "write": false}`。客户端通过云函数按菜单成员身份读写。 |
| `analyzeRecipe` | 照片识别 | 设置 `VISION_API_BASE_URL`、`VISION_API_KEY`、`VISION_MODEL`。云存储限创建者读写，云函数超时至少 45 秒。 |
| `comparePrices` | 实时比价 | 设置 `PRICE_BRIDGE_URL`，按需设置 `PRICE_BRIDGE_TOKEN`。云函数超时至少 10 秒。 |

在「设置 → 管理菜单」创建和切换多个菜单，每个菜单拥有独立的日期餐单、成员和邀请码。管理员可以改名、发微信邀请或复制邀请码，并可在确认后删除菜单。对方从「加入共享菜单」输入邀请码即可加入，首页下拉菜单也能切换个人与共享菜单。已有部署需更新 `menuRoom`，以启用多菜单及删除后的邀请码失效功能。

「我的菜单」首次同步冰箱时可以导入本机旧库存。已有云端库存时会直接载入云端记录。共享菜单分别维护各自的库存，删除共享菜单也会删除它的库存。

#### 照片识别

| 环境变量 | 用途 |
| --- | --- |
| `VISION_API_BASE_URL` | 支持 Chat Completions 的视觉服务 HTTPS 基地址，函数会附加 `/chat/completions`。 |
| `VISION_API_KEY` | 视觉服务密钥，仅保存在云端。 |
| `VISION_MODEL` | 支持 Base64 `image_url` 输入的视觉模型名称。 |

可拍摄成品菜、食材单或菜谱，也可从相册选图。支持 JPEG、PNG、WebP，单张上限 6 MB。识别时云函数将照片和所填菜谱文字发给配置的视觉模型，尝试结束后清理临时文件。上线时在小程序隐私保护指引中说明选图、上传和所用服务。保存前可逐项修订照片里难以确认的用量。

#### 实时报价与购买接入

`PRICE_BRIDGE_URL` 填已获平台授权的 HTTPS 报价接口完整地址。报价服务负责按配送区域搜索商品、匹配规格和用量、计算商品与配送费用，并返回平台允许使用的购买入口。`comparePrices` 发起 JSON POST，配置 `PRICE_BRIDGE_TOKEN` 时带 `Authorization: Bearer <token>`。

```json
{
  "area": "上海市浦东新区陆家嘴",
  "items": [
    {"name": "番茄", "amount": 2, "unit": "个", "unmeasured": false},
    {"name": "鸡蛋", "amount": null, "unit": "", "unmeasured": true}
  ]
}
```

服务返回 HTTP 200 和 `offers` 数组，`goodsCents`、`feeCents` 的单位为整数分。`coveredCount` 只计算能足量配送的清单项。同一平台可以返回多家门店，客户端最多展示 30 条实时结果。无匹配时返回 `{"offers": []}`。

```json
{
  "offers": [
    {
      "provider": "平台名",
      "seller": "门店名",
      "goodsCents": 1590,
      "feeCents": 300,
      "coveredCount": 2,
      "target": {"appId": "wx0000000000000000", "path": "pages/example/index"}
    }
  ]
}
```

示例的 AppID 和路径是占位值。生产服务应返回已授权的 `{appId, path}`。点平台卡或「复制并购买」会复制待买清单，再由微信确认跳转。可在 `miniprogram/config.js` 的 `shoppingPlatformTargets` 中按 `elephant`、`dingdong`、`hema` 配置授权入口。仅提供 HTTPS 购买链接时，返回 `"target":{"url":"https://example.com/product"}`，用户可从报价明细复制链接。实际金额以平台结算为准。

美团闪购、淘宝闪购和京东秒送的商品、报价和购买能力取决于具体资质、所获权限与供给范围。生产接入需配置平台授权服务。[美团联盟](https://union.meituan.com/) · [淘宝闪购开放平台](https://developer.alibaba.com/docs/api.htm?apiId=66416) · [京东秒送开放平台](https://opendj.jd.com/)

上线前用两台手机检查邀请码加入和并发编辑、照片权限与配额、报价区域与金额以及购买路径。跨小程序跳转以微信真机结果为准。[微信跳转说明](https://developers.weixin.qq.com/miniprogram/dev/api/navigate/wx.navigateToMiniProgram.html)

## FastAPI 全栈功能

- **250 道内置精选菜谱**。包括家常快手、鲜汤蒸菜、高蛋白低脂、素菜豆制品、一锅饭、凉拌菜和经典地方菜。提供定量主料、调料配比和窍门。支持搜索、筛选、收藏、私房菜与笔记导入。从 H5「我的 → 实时菜谱与行情数据同步」可扩展开源菜谱，并在 `/api/v1/data/status` 查看同步状态。
- **排菜、盲盒与整桌省钱**。支持今晚和工作周菜单、预算与口味、冰箱优先、换菜和预算盲盒。整桌优化比较换菜前后的预估结算金额，双平台拆单计入运费、会员优惠和优惠券。
- **配比与跟做**。配比支持 1–8 人份缩放、主料和调料勾选、净菜包说明、计时与厨房常亮。时间线按菜品和阶段安排可并行的步骤，方便一顿做多道菜。
- **6 平台比价和 52 城定位**。覆盖美团小象超市、叮咚买菜、盒马鲜生、朴朴超市、京东七鲜和多多买菜。支持城市模糊搜索、同城价差和菜价指数、市场价参考、自提与即时达区分、每斤参考价、实价校准与降价雷达。配送地址和付款金额以平台页面为准。微信云函数的实时报价走上文的授权接口。
- **买菜、分享和记录**。清单按列表、分区或菜品展示，使用冰箱库存抵扣，支持周初采购和周中补买、常购补货及导出。菜单可复制配比或买菜清单，也可生成分享图。开饭打卡支持 `client_request_id` 幂等和带版本校验的库存扣减，历史餐费可查看省钱报告。 [动态数据与定位估价](./docs/05-DYNAMIC-DATA-AND-RECOMMENDATION.md) · [实价校准与端侧接入](./docs/04-PRICE-CALIBRATION-AND-LOCAL-AGENT.md)

FastAPI 提供 `/health` 和 `/api/v1` 接口，SQLite 保存用户、菜单、库存和价格数据，LLM 网关提供外部模型配置和本地兜底。带菜品图库的仓库运行环境通过 `GET /api/v1/assets/dishes` 列出已排序的文件，图片通过 `/assets/dishes/<filename>` 访问。 [架构与大模型配置](./docs/02-ARCHITECTURE-AND-LLM.md)

### 本地启动 FastAPI 和 Web H5

在仓库根目录运行，使用 Python 3.12。

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

另开终端执行 `curl -fsS http://127.0.0.1:8000/health`。浏览器打开 `http://127.0.0.1:8000/` 进入 H5，可操作排菜、预算盲盒、配比与备菜、买菜比价。查看 `http://127.0.0.1:8000/docs` 的 OpenAPI 接口文档。可直接从仓库打开 `dinner-preview.html` 预览暖米色交互原型。

默认使用本地 SQLite。配置 `AMAP_WEB_SERVICE_KEY` 或外部模型时，可参考 `.env.example` 在根目录创建 `.env`，再向 Uvicorn 命令追加 `--env-file ../.env`。

### 构建 uni-app 微信小程序

```bash
cd miniapp
npm install
npm run build:mp-weixin
```

1. 保持 FastAPI 运行。在微信开发者工具导入 `miniapp/dist/build/mp-weixin`。可用界面上的「测试号」生成 AppID，也可将自己的 AppID 填入 `miniapp/src/manifest.json` 的 `mp-weixin.appid` 后重新构建。已登录时，CLI 使用默认 `touristappid` 可能返回 `code 10`，可改用界面导入并选择测试号。
2. 在「详情 → 本地设置」关闭合法域名等校验，编译后在「菜单」和「买菜」检查发往本地后端的 `/api/v1/` 请求。真机使用手机可访问的后端。 [冒烟测试、场景自测与提审](./docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)

## Docker 与微信云托管部署（CloudRun）

从仓库根目录运行。Compose 默认将后端发布到 `127.0.0.1:8000`，SQLite 保存在命名卷 `wanfan_chisha_data`。按需启用 Nginx 网关示例。 [Compose 配置](./deploy/docker-compose.yml)

```bash
docker compose -f deploy/docker-compose.yml up -d --build
curl -fsS http://127.0.0.1:8000/health
```

```bash
GATEWAY_PORT=8080 docker compose -f deploy/docker-compose.yml --profile gateway up -d --build
curl -fsS http://127.0.0.1:8080/health
```

微信云托管以仓库根目录为构建上下文，使用 `deploy/Dockerfile`，服务名 `wanfan-chisha-api`，容器端口 `8000`，探针 `/health`。模板使用单实例和单个 Uvicorn worker。SQLite 和 WAL 位于 `/app/data`，更换实例前做一致性备份，持久盘须支持本地文件锁并允许 UID `10001` 写入。当前 Docker 镜像打包后端及 H5。若需容器提供菜品图库 API，将 `miniprogram/assets/dishes` 以只读卷挂载到 `/miniprogram/assets/dishes`。 [Dockerfile](./deploy/Dockerfile) · [微信云托管模板](./deploy/cloudrun.json)

**已有微信云托管单实例的升级**　仅限实例本地磁盘为空、已启用对象存储同步且有有效业务快照的环境。执行 `python3 scripts/package-cloudrun-upgrade.py /tmp/upgrade.zip` 从已提交代码打包。升级包在镜像中设置 `CLOUDRUN_SNAPSHOT_GUARD`，校验快照并在同一存储的 `collab-state/backups/` 下按发布提交保留一份副本。副本占用存储、请求次数和下载流量，发布前核对免费额度。新环境初始化或挂载已有数据库的实例继续使用普通镜像。

切换前确认旧实例没有待同步写入，避免新旧实例同时写库。新版先保持零流量，只检查 `/health` 的 `restored` 与 `backup_verified`。一次切换至新实例后，首个业务请求再次比对快照，检查 `handover_checked` 和业务数据。快照变化会阻止该实例继续服务。保护校验不能替代多实例写锁。发生异常时先核对两边的同步状态，避免让持有旧数据的实例直接接管新写入。

生产后端设置 `WANFAN_REQUIRE_AUTH=true`，由可信网关校验微信身份并注入 OpenID。原生端的 `apiBaseUrl` 指向网关的 HTTPS 地址，私有数据请求需要经网关认证。uni-app 正式版可启用 `VITE_USE_WX_CLOUDRUN` 并指定环境与服务，或使用正式 HTTPS `VITE_API_BASE_URL` 配合可信网关。提审前用两个账号验证数据隔离，确认缺少可信身份的私有请求返回 HTTP 401。 [正式版构建与鉴权验收](./docs/WECHAT_DEVTOOLS_TEST_GUIDE.md#正式上线与微信提审)

## 自动化测试与体检

从仓库根目录运行。原生集成测试和静态体检需要 PATH 中有 Node.js，CI 使用 Node.js 22。

```bash
backend/.venv/bin/pytest backend/tests/test_master_fullstack_integration.py
backend/.venv/bin/pytest backend/tests
python3 scripts/check_native_miniprogram.py
```

原生集成测试使用临时 SQLite 和 FastAPI TestClient 验证真实接口，再在 Node.js 中校验原生适配器、元转分、菜谱标识及请求默认值。静态体检检查项目配置、暖米色主题、两端 JS 语法、原生 `require` 和 WXML 引用及客户端路由，并报告原生目录体积。

```bash
(cd backend && .venv/bin/python scripts/etl_recipes.py --private app/data/private_recipe_template.yaml --dry-run)
(cd miniapp && npm run type-check && npm run build:mp-weixin)
backend/.venv/bin/python scripts/check_wechat_devtools_ready.py
```

微信开发者工具体检依赖已运行的后端和已构建的 uni-app 产物。在独立测试实例运行全链路 HTTP E2E，可继续巡检 60 秒。

```bash
backend/.venv/bin/python scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000
backend/.venv/bin/python scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000 --watch-seconds 60 --interval 5
```

GitHub Actions 在推送到 `main`、向 `main` 发起 PR 或手动触发时运行三组检查。

1. 后端 pytest、ETL 试跑、原生小程序完整性校验。
2. uni-app 类型检查和微信构建，主包体积严格小于 1,800 KB（1,843,200 字节），用 `node --check` 校验 H5 内联脚本。
3. 构建生产 Docker 镜像，容器健康检查通过后运行全量 HTTP E2E。

[CI 工作流](./.github/workflows/ci.yml)
