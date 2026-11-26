# 03 · 部署运维、潮汐扩缩容与端到端监控指南

> 本文档覆盖「几人食光 (`jiren-shiguang`)」V1.0 从本地零依赖启动、Docker Compose 容器编排、微信云托管（WeChat CloudRun）潮汐弹性部署，到 GitHub Actions CI 与 `/api/v1/metrics` 持续监控巡检的完整工程化闭环。

---

## 1. 本地一键启动指南（零外部数据库依赖）

后端默认采用内置 SQLite (`WAL` 并发模式) 持久化数据，无需提前安装 PostgreSQL 或 Redis，克隆仓库即可运行：

```bash
# 1. 复制环境变量模板（不填 LLM_API_KEY 也可通过本地语义兜底引擎 100% 正常运行）
cp .env.example .env

# 2. 安装后端依赖并启动 API 与内嵌 Web 预览工作台
cd backend
pip install -e ".[dev]"
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

启动后即可访问：
- **Web H5 交互预览工作台**：`http://127.0.0.1:8000/`
- **OpenAPI 交互式接口文档**：`http://127.0.0.1:8000/docs`
- **健康探针与运行时指标**：`http://127.0.0.1:8000/health` · `http://127.0.0.1:8000/api/v1/metrics`

如需联调微信小程序客户端 (`uni-app + Vue 3`)：

```bash
cd miniapp
npm install
npm run type-check      # TypeScript 全量静态类型校验
npm run dev:mp-weixin   # 编译产物位于 miniapp/dist/dev/mp-weixin，使用微信开发者工具导入
```

---

## 2. Docker & Docker Compose 容器化生产部署

### 2.1 独立构建生产镜像 (`deploy/Dockerfile`)
镜像基于 `python:3.12-slim` 构建，必须以 **仓库根目录** 作为构建上下文：

```bash
docker build -f deploy/Dockerfile -t jiren-shiguang-api:v1.0 .
docker run -d --name jiren-api -p 8000:8000 -v jiren_data:/app/data jiren-shiguang-api:v1.0
```

### 2.2 Docker Compose 编排与 Nginx 防刷网关 (`deploy/docker-compose.yml`)
- **标准单机模式**（拉起后端服务 + `app_data` 命名卷持久化 `/app/data/jiren_shiguang.db`）：
  ```bash
  docker compose -f deploy/docker-compose.yml up -d --build
  ```
- **开启 Nginx 反向代理与防刷网关 (`--profile gateway`)**：
  ```bash
  GATEWAY_PORT=8080 docker compose -f deploy/docker-compose.yml --profile gateway up -d --build
  ```
  `deploy/nginx.conf` 内置双重防护：
  1. **AI 网关防刷限流**：对 `/api/v1/ai/` 启用 `limit_req_zone`（`15r/m, burst=6`），超限立即返回 `HTTP 429` 保护上游大模型 Token 额度；
  2. **弱网 Gzip 压缩与身份透传**：对 JSON / HTML 开启 Gzip 压缩，并安全透传 `x-wx-openid` 请求头。

---

## 3. 微信云托管 (WeChat CloudRun) 潮汐弹性部署方案

家庭买菜与做饭具有极强的 **早晚双峰潮汐特征**：

```mermaid
flowchart LR
    T1["🌙 00:00 - 08:30<br/>低谷期: 实例缩容至 0<br/>零闲置算力成本"] --> T2["🥬 09:00 - 11:30<br/>早高峰: 买菜排菜波峰<br/>秒级扩容 1~4 实例"]
    T2 --> T3["☕ 13:00 - 16:00<br/>午间平峰: 维持 1 实例"]
    T3 --> T4["🍳 16:30 - 20:00<br/>晚高峰: 下班统筹做菜洪峰<br/>弹性扩容至最高 8 实例"]
    T4 --> T1
```

### 3.1 `deploy/cloudrun.json` 核心规格设计
- **潮汐自动扩缩容 (`minNum: 0, maxNum: 8`)**：夜间无访问自动缩容至 `0` 实例按量计费；早晚做饭高峰期当 CPU 超过 `65%` 或内存超过 `75%` 时自动水平扩容。
- **极速冷启动 (`1 vCPU / 2 GiB`)**：精简版 `python:3.12-slim` + FastAPI 进程启动耗时 `< 1.5s`，配合 `/health` 探针平滑承接首请求。
- **天然免鉴权与安全内网链路**：小程序端通过 `wx.cloud.callContainer` 调用时，微信网关自动注入经官方签名的 `x-wx-openid` 请求头，无需公网暴露域名或自行维护登录态 Session。
- **多实例存储演进提示**：单实例或挂载微信云托管 CFS 共享盘至 `/app/data` 时可直接沿用 SQLite；当日常并发规模扩展至多实例高频写入时，仅需替换 `store.py` 连接驱动即可平滑迁移至云托管 Serverless MySQL / PostgreSQL。

---

## 4. GitHub Actions 三阶段 CI 流水线 (`.github/workflows/ci.yml`)

每次向 `main` 分支推送代码或发起 Pull Request 时，自动触发三级质量门禁：

| 阶段 Job | 运行环境 | 自动化校验内容 |
| :--- | :--- | :--- |
| **Job 1: `backend-unit-and-etl`** | Python 3.12 | 运行 `pytest -v` 全套单元与契约测试 + 执行 `etl_recipes.py --private app/data/private_recipe_template.yaml --dry-run` 验证菜谱清洗管线 |
| **Job 2: `miniapp-typecheck`** | Node.js 22 | 安装前端依赖并执行 `npm run type-check` (`vue-tsc --noEmit`)，杜绝跨端组件类型漂移 |
| **Job 3: `docker-e2e-verification`** | Docker + Python 3.12 | 构建 `deploy/Dockerfile` 生产镜像 → 启动容器等待 `/health` 就绪 → 执行 `scripts/verify_e2e_and_monitor.py` 跑通 8 大业务场景与指标零错误断言 |

---

## 5. 可观测性指标与持续健康巡检指南

### 5.1 核心监控端点说明
1. **`GET /health`（存活与身份链路探针）**
   - 返回 `{"status": "ok", "service": "jiren-shiguang-backend", "openid": "..."}`；
   - 响应头 `X-User-OpenID-Mode` 自动标识当前请求处于 `cloudrun`（携带 `x-wx-openid`）还是 `local-dev` 模式。
2. **`GET /api/v1/metrics`（业务与大模型网关实时指标 `RuntimeMetrics`）**
   - **服务黄金指标**：`uptime_seconds`（运行时长）、`total_requests`（累计请求量）、`error_requests`（`5xx` 异常请求数）、`avg_latency_ms`（全局平均响应耗时）。
   - **业务资产指标**：`recipe_count`（当前生效的开源+私域菜谱总数）、`cooking_logs_count`（累计做菜打卡餐数）。
   - **大模型网关指标 (`llm_stats`)**：实时追踪 `active_provider`（活跃厂商）、`dispatch_mode`（调度模式）、`calls_total`（累计网关调用）、`live_success`（远端模型成功数）、`cache_hits`（SQLite 缓存命中数）、`fallbacks`（本地语义兜底次数）与 `total_tokens`（累计 Token 消耗）。

### 5.2 端到端多场景验收与持续监控脚本 (`scripts/verify_e2e_and_monitor.py`)

仓库内置零侵入巡检工具，支持 **单次 8 场景全量验收** 与 **线上周期巡检守护** 两种模式：

```bash
# 模式 A：单次执行全部 8 个核心业务与技术验收用例（CI 与发版前必跑，任一失败返回非 0 退出码）
python3 scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000

# 模式 B：先完成 8 场景验收，随后持续监控 120 秒（每 5 秒采样一次 /health 与 /api/v1/metrics）
python3 scripts/verify_e2e_and_monitor.py --base-url http://127.0.0.1:8000 --watch-seconds 120 --interval 5
```

脚本内置的 **8 大强断言业务场景**：
1. **Case 1**：`/health` 存活探针与微信云托管 `x-wx-openid` 身份透传校验；
2. **Case 2**：`lunchbox` 带饭便当场景安全校验（100% `lunchbox_friendly == True` 且绿叶菜 `oss_suanrongshengcai` 被严格排除）；
3. **Case 3**：6 人家宴非线性调料缩放（盐/生抽对数阻尼不翻 3 倍）与爆炒菜 `wok_warning` 分锅预警；
4. **Case 4**：冰箱库存（番茄+鸡蛋）优先排菜命中与买菜清单 `saved_by_fridge_amount > 0` 自动抵扣 + 小象/叮咚/盒马三平台报价返回；
5. **Case 5**：多菜并行时间轴编排（`saved_minutes > 0` 且腌制步骤置顶优先）；
6. **Case 6**：AI 灵感主厨自然语言点菜（解析复杂生理期暖胃诉求并联动快引擎输出菜单）；
7. **Case 7**：AI 清冰箱边角料菜谱创编（火腿+包菜+鸡蛋）与厨房救急问答（炒糖色发苦补救）；
8. **Case 8**：用户偏好与做菜打卡 SQLite 持久化闭环（校验 `estimated_takeout_saved > 0`）、`/` Web H5 首页 `200 OK` 交付，以及 `/api/v1/metrics` 确认 `error_requests == 0` 且 `llm_stats` 完整记录。

### 5.3 线上巡检阈值与运维处置建议

| 监控指标 | 健康基线 | 告警阈值 | 推荐处置动作 |
| :--- | :--- | :--- | :--- |
| `error_requests` 增量 | `0` | 连续 2 个采样周期 `> 0` | 检查容器标准输出日志与 `/app/data` 磁盘空间或文件写权限 |
| 快引擎接口 `avg_latency_ms` | `< 30 ms` | `> 200 ms` | 检查云托管实例 CPU 负载，适当下调 `cloudrun.json` 扩容阈值至 `55%` |
| `llm_stats` 兜底率突增 | 无 Key 时 100%；有 Key 时 `< 5%` | 有 Key 生产环境 `> 20%` | 检查当前厂商 API 余额或限流状态，通过 `PUT /api/v1/llm/config` 热切至备选厂商（如 DeepSeek ↔ 通义千问） |
