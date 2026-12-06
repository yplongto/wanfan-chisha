# 晚饭吃啥（wanfan-chisha）

面向独居青年、情侣和小家庭的晚餐助手。用微信小程序或 Web H5 预览排菜、比价买菜、管理库存和跟做。

## 产品功能

- **薄荷绿界面**。小程序 **5 页、14 个组件**统一薄荷绿风格，Web H5 沿用薄荷白 `#F5F7F6`、纯白卡片与植物绿 `#2F855A` / `#16A34A`。
- **1,455+ 道菜谱，内置 250 道精选**。覆盖家常快手、秋冬暖胃鲜汤与蒸菜、15 分钟高蛋白低脂鸡/牛肉菜、下饭素菜与豆制品、快手一锅饭/盖饭/拌面、10 分钟黄金料汁凉拌开胃菜、15 分钟蛋类/豆腐菜、快手鱼虾海鲜菜、耐放菌菇根茎菜及经典川/湘/粤/江浙/东北风味快手菜。每道精选菜都提供精准主料用量、多项定量调料配比和一句话窍门。
- **今晚菜单与找菜谱**。菜单卡底行并排放置「🧂 食材与调料配比 ›」和「+ 加一道菜」，筛选抽屉首行用 `− N人 +` 步进器调人数。「找菜谱」弹窗顶部紧凑，支持一键清空搜索、循环切换排序和按菜谱 ID 分页去重，菜品行可直接点「看配比 ›」。支持收藏、拿手菜和 AI 点菜，多端同时取消同一道菜的收藏时会同步为已取消。小程序整桌省钱显示当前城市和人份，换菜档位以薄荷绿标记选中态。单菜比价自动置顶最低的可用即时达报价，标注「最省」。
- **笔记导入与预算盲盒**。可一键填入「番茄肥牛」或「万能凉拌汁」示例，解析预览按主料和调料分组展示配比，步骤默认折叠。小程序盲盒估价沿用买菜页的平台屏蔽与偏好设置，菜品行显示单菜估价，轻点可展开配比与窍门。
- **配比与备菜**。配比页即时缩放 **1–8 人份**，支持勺量速查、厨房常亮、整顿和单菜配比复制。整行轻点即可勾选已备主料或调料，显示柔绿小勾和删除线，小程序轻震反馈。点「重选」可清除单菜的勾选，Web H5 同步备菜交互。净菜包模式按包装说明展示与复制。参考步骤默认折叠，展开时如当前人份与原方不同，会提示以上方缩放后的配比为准。
- **待购清单与比价**。支持「列表 / 分区 / 按菜」三态切换，按菜视图按 `dish_buy_amounts` 显示抵扣库存后的缺口。工作周同一道菜跨日出现时，按 `recipe_days` 逐日抵扣仍在保质期内的库存，再将缺口分到对应采购批次。清单按 `procurement_batches[].items` 显示批次用量，小程序整周与周初、周中批次的勾选双向同步。Web H5 支持「全部 / 周初先买 / 周中补买」切换。单品可对比 6 平台的同城价差和每斤参考价，区分「自提最省」「即时达最省」，按平台能力提供「去买 ›」或「复制搜购词」。拆单、会员券、线下菜市场与实价校准可在「⚙️ 更多比价工具」展开。
- **定位与同城菜价**。定位弹窗支持 **52 城**大区快选和折叠查看同城菜价指数。城市中心与 **30 城 60 点**离线菜市场统一使用 GCJ-02 坐标。指定未收录城市时，离线结果为空，有在线结果时仅显示同城菜市场。
- **单日与工作周菜单分享**。可复制「🍽️ 菜单+配比」或「🛒 菜单+买菜」。小程序的单日和工作周菜单图均校验菜单快照，换菜或改人份后旧图失效。含个人私房菜时提前提示，可改发菜单图或协同邀请。菜单图支持全屏预览、长按转发及授权后保存，Web H5 可下载 PNG，关闭弹窗会取消未完成的生成或下载。好友打开微信菜单卡片可预览配比、采纳至个人菜单或直接比价，周菜单比价计入同一道菜的跨天用量。加入邀请等待期间手动切桌时，邀请返回后保留当前桌，旧桌协同面板保持关闭。 [分享组件](./miniapp/src/components/ShareMenuSheet.vue)
- **库存与省钱记录**。已购食材按包装量入库。冰箱有临期食材时显示一键清仓排菜提示，空冰箱可直达 **26 项**常备食材快录。采购清单可逐词搜购、导出 Markdown 记账表，并支持常购补货。「我的」可查看 7 日省钱周报，空收藏可一键去菜单挑菜，也提供新手指南回看、微信授权管理、缓存清理和账号数据清除。
- **烹饪打卡与库存扣减**。`client_request_id` 确保同一次打卡重试只记一次、只扣一次。`fridge_deductions` 与打卡在同一事务内按预期余量做乐观锁扣减。协作者先修改库存时返回 HTTP 409，整笔回滚，小程序自动刷新余量并提示重新确认。

## Round 69–70 体验与计价升级

- 定位支持 **52 城**即时模糊匹配，输入 1 字即出候选。工作周总览用单行预览选中日的菜品。
- 小票计数单位按食材单重换算，如黄瓜 `400g/2根`。缺价私房食材自动从完整报价中隔离，并提示校准实价。双平台拆单比较计入运费、会员优惠和红包后的总实付，在免邮门槛两侧搜索最优方案。
- 战报、群接龙和 Markdown 记账表共用规格与报价口径。降价雷达区分记录来源，加菜后自动推荐下一道尚未加入的菜。价格条统一保留两位小数，各端会员折扣统一为叮咚绿卡 `9.6折`、盒马 X 会员 `9.2折`。

## Round 73 验收

`pytest` **1,414/1,414 PASS**（0 xfailed），HTTP E2E 全链路巡检 **45/45 PASS**。覆盖 250 道精选菜谱、生产鉴权与防 SSRF/压缩炸弹/422 脱敏加固、幂等打卡与行版本乐观锁、计数小票单重换算、缺价私房菜隔离及 `9.6折/9.2折` 会员摘要。 [E2E 巡检脚本](./scripts/verify_e2e_and_monitor.py)

微信开发者工具一键就绪体检 **7/7 PASS**，覆盖 **8 个核心构建入口**及组件导入合规检查。微信小程序主包约 **605 KB**，约占微信 **2 MB** 上限的 **29.5%**。 [就绪体检脚本](./scripts/check_wechat_devtools_ready.py) · [核心入口与自测说明](./docs/WECHAT_DEVTOOLS_TEST_GUIDE.md#导入前准备)

Round 43 的历史热态 P50 实测使用了当时的 **1,300 道**公开菜谱。

| 热点接口 | 热态 P50 |
| --- | ---: |
| `best-value` | **1.21 ms** |
| `city-price-index` | **1.07 ms** |
| `recipe-detail` | **1.31 ms** |
| `favorites` | **0.78 ms** |
| `frequent-items` | **8.94 ms** |

## 本地启动

### 后端与 Web H5 预览

在仓库根目录运行。需要 Python 3.12，后端默认使用本地 SQLite。

```bash
cd backend
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

另开终端，运行 `curl -fsS http://127.0.0.1:8000/health`，确认返回 `"status":"ok"`。浏览器打开 `http://127.0.0.1:8000/` 进入 H5 预览台，`http://127.0.0.1:8000/docs` 查看接口。初次启动内置 **240 道**精选菜谱。从「我的 → 实时菜谱与行情数据同步」下载开源菜谱，并在 `/api/v1/data/status` 核对同步数量。Round 71 验收时总菜谱库为 **1,445+ 道**。

默认可用本地 AI 兜底。配置高德 `AMAP_WEB_SERVICE_KEY` 或外部模型时，可按仓库根目录的 `.env.example` 创建 `.env`，再在上面的 Uvicorn 命令后追加 `--env-file ../.env`。 [架构与大模型配置](./docs/02-ARCHITECTURE-AND-LLM.md) · [动态数据与定位估价](./docs/05-DYNAMIC-DATA-AND-RECOMMENDATION.md)

### 微信开发者工具

已有构建产物时可直接导入。需要重建时，从仓库根目录运行以下命令，CI 使用 Node.js 22。

```bash
cd miniapp
npm install
npm run build:mp-weixin
```

1. 保持后端运行。在开发者工具选择「导入项目」，目录填 **`miniapp/dist/build/mp-weixin`**。本地产物的 `project.config.json` 使用 `touristappid` 和 `setting.urlCheck: false`，可用测试号做模拟器联调。

   已登录微信账号时，用开发者工具 CLI `open --project` 打开默认的 `touristappid` 会提示 `code 10`（不存在此 AppID）。在界面点「+ 导入」并选择 `miniapp/dist/build/mp-weixin`，再点 AppID 旁的「测试号」即可自动生成专属 `wx...` 测试号运行，也可将自己的 `wx...` AppID 填入 `miniapp/src/manifest.json` 的 `mp-weixin.appid` 后重新构建。

2. 在「详情 → 本地设置」开启「不校验合法域名、web-view（业务域名）、TLS 版本以及 HTTPS 证书」，点击「编译」。
3. 在模拟器打开「菜单」和「买菜」，在调试器 Network 核对发往 `http://127.0.0.1:8000` 的 `/api/v1/` 请求。真机联调使用手机可访问的后端。 [3 分钟冒烟、18 场景点击自测与提审清单](./docs/WECHAT_DEVTOOLS_TEST_GUIDE.md)

## 全量测试与巡检

以下命令块各自从仓库根目录运行。

```bash
cd backend
source .venv/bin/activate
python -m pytest -v tests
python scripts/etl_recipes.py --private app/data/private_recipe_template.yaml --dry-run
```

```bash
cd miniapp
npm run type-check
npm run build:mp-weixin
```

后端运行后，在独立测试实例上执行 45 场景 HTTP E2E。需要在验收后额外巡检 60 秒时使用第二条命令。

```bash
backend/.venv/bin/python scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000
backend/.venv/bin/python scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000 --watch-seconds 60 --interval 5
```

后端和小程序构建产物就绪后，从仓库根目录运行微信开发者工具一键体检。

```bash
backend/.venv/bin/python scripts/check_wechat_devtools_ready.py
```

GitHub Actions 对推送到 `main`、目标为 `main` 的 PR 和手动触发运行全量 pytest、菜谱 ETL 试跑、小程序类型检查和微信构建。构建后按主包文件字节合计校验体积严格小于 **1,800 KB**（1,843,200 字节），并用 `node --check` 检查 `backend/app/static/index.html` 的内联脚本。Docker 容器通过健康检查后运行全量 E2E。 [CI 工作流](./.github/workflows/ci.yml)

## Docker 与微信云托管发布

从仓库根目录运行。Compose 默认将后端发布到本机 `127.0.0.1:8000`，SQLite 保存在命名卷 `wanfan_chisha_data`。可选 Nginx 网关示例使用本机 8080。

```bash
docker compose -f deploy/docker-compose.yml up -d --build
curl -fsS http://127.0.0.1:8000/health
```

```bash
GATEWAY_PORT=8080 docker compose -f deploy/docker-compose.yml --profile gateway up -d --build
curl -fsS http://127.0.0.1:8080/health
```

微信云托管以仓库根目录为构建上下文，使用 `deploy/Dockerfile`，服务名 `wanfan-chisha-api`，容器端口 `8000`，探针 `/health`。当前模板将最小与最大实例数都设为 1，容器运行单个 Uvicorn worker。SQLite 库和 WAL 位于 `/app/data`，更换实例前做一致性备份，持久盘需支持本地文件锁并允许 UID `10001` 写入。小程序正式版重新构建时开启 `VITE_USE_WX_CLOUDRUN` 并指定环境与服务，或配置正式 HTTPS `VITE_API_BASE_URL` 与可信身份网关。 [Compose 配置](./deploy/docker-compose.yml) · [云托管模板](./deploy/cloudrun.json) · [正式版构建与提审](./docs/WECHAT_DEVTOOLS_TEST_GUIDE.md#正式上线与微信提审)

生产后端设置 `WANFAN_REQUIRE_AUTH=true`，由所选网关注入校验后的 OpenID。体验版提审前用两个测试账号验证各自数据可读写，并验证缺少可信身份的私有请求返回 HTTP 401。 [正式版鉴权验收](./docs/WECHAT_DEVTOOLS_TEST_GUIDE.md#上传前勾选)

## 仓库导航

- `backend/` 包含 FastAPI、排菜和比价引擎、LLM 网关、SQLite 与 H5 预览台。 [架构说明](./docs/02-ARCHITECTURE-AND-LLM.md)
- `miniapp/` 包含 uni-app、Vue 3、Pinia 和 TypeScript 微信小程序，底栏为「菜单」「买菜」「我的」。
- `scripts/` 包含 HTTP E2E 巡检和个人自用买菜任务预览。 [实价校准与端侧接入](./docs/04-PRICE-CALIBRATION-AND-LOCAL-AGENT.md)
- `deploy/` 包含 Docker、Compose、Nginx 及微信云托管模板。
