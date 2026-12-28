# 微信云托管访问 OpenAI 的合规海外中转部署指南

## 为什么不要在微信云托管里装 Clash Verge / 机场订阅？
1. **容器硬件与权限不支持**：云托管免费实例仅 `0.25 vCPU / 0.5 GB RAM`、非 root（`USER 10001`）、无 TUN/NET_ADMIN 权限，无法运行桌面客户端或内核级代理。
2. **安全与封号高风险**：第三方机场节点属于共享出口，既可能泄露 `OPENAI_API_KEY` 与家庭照片，也极易触发 OpenAI 风控封号或 `403`。
3. **平台合规限制**：内地云容器部署翻墙/代理服务违反云服务商条款。

## 推荐方案：自控海外 HTTPS API Relay（仅转发 `api.openai.com`）

### 选项 1：Cloudflare Workers（免费 10 万次/天 + 绑定自有域名）
```bash
cd deploy/openai-relay
npx wrangler login
npx wrangler secret put RELAY_TOKEN   # 设置一串随机密钥，与云托管 OPENAI_RELAY_TOKEN 一致
npx wrangler deploy
```
> 注意：`*.workers.dev` 在国内部分网络可能不可达，建议在 Cloudflare 控制台为该 Worker 绑定一个自有二级域名（如 `openai-relay.yourdomain.com`），并启用 `placement.mode = "smart"` 确保出口落在 OpenAI 支持地区（非中国大陆/香港）。

### 选项 2：自有海外区域云服务（新加坡 / 日本 / 美西轻量实例或 Serverless）
直接用 Nginx / Caddy 对 `https://api.openai.com/v1` 做单向 HTTPS 反向代理并校验 `X-Relay-Token`，或在海外区域托管一个极简转发表。

### 选项 3：已有 OpenAI 兼容 HTTPS 中转站（支持 `responses` / `chat_completions` 与自定义请求头）
如果已有支持 OpenAI `chat/completions` 或 `responses` 协议的 HTTPS 中转站（需公网 HTTPS 域名，后端会做 SSRF 校验）：
- `OPENAI_BASE_URL=https://<中转站域名>/v1`
- `OPENAI_API_KEY=<中转站 Bearer Token>`（仅通过云托管环境变量注入，严禁写入代码或镜像）
- `OPENAI_WIRE_API=responses`（或 `chat_completions`，默认 `chat_completions`）
- `OPENAI_EXTRA_HEADERS={"x-openai-actor-authorization":"local-image-extension"}`（按需配置，支持 JSON 对象或 `k=v;k2=v2`，仅发往自定义中转域名，禁止覆盖 `Authorization`/`Host` 等受保护请求头）
- `OPENAI_MODEL_MAIN` / `OPENAI_MODEL_VISION` / `OPENAI_MODEL_FAST` 填入经 `/v1/models` 实测可用的模型名。

### 云托管环境变量配置
在微信云托管「版本环境变量」中仅设置：
- `OPENAI_API_KEY=<你的 OpenAI Key 或中转站 Token>`
- `OPENAI_BASE_URL=https://<你的海外中转域名>/v1`
- `OPENAI_RELAY_TOKEN=<与 RELAY_TOKEN 一致的随机串，使用自有 Worker 时填写>`
- `OPENAI_WIRE_API=chat_completions`（中转站仅用 Responses 协议时填 `responses`）
- `OPENAI_EXTRA_HEADERS=`（中转站需要额外请求头时填 JSON，如 `{"x-custom":"value"}`）
- `OPENAI_ROUTING_PROFILE=task_v1`（按任务路由策略：`task_v1` 为默认推荐，`legacy` 为回滚模式；`task_v1` 下简单文本抽取和纯问答使用 `OPENAI_MODEL_FAST`，单件识图使用 `OPENAI_MODEL_VISION`，默认 `effort=none`。冰箱识图带备注、小字或高清图时使用 `low`。复杂排菜使用 `OPENAI_MODEL_MAIN`，长图菜谱与整箱盘点使用 `OPENAI_MODEL_VISION`）
- `OPENAI_TASK_ROUTES_JSON=`（可选，按任务精细覆盖路由的 JSON 对象，支持任务键 `vision_fridge`/`vision_recipe`/`scan_fridge_batch`/`parse_fridge_text`/`import_recipe`/`plan_fridge`/`plan_normal`/`agent_chat`/`legacy_ask_chef`/`legacy_inspire` 与字段 `model`（支持 `main`/`fast`/`vision` 别名或具体模型名）/`effort`/`max_tokens`/`timeout_s`/`detail`/`max_side`；配置畸形时自动安全回退默认值且不记录原文）
- `OPENAI_TIMEOUT_SECONDS=18.0`（上游调用超时基准秒数，各任务可在路由策略中收紧）
- `OPENAI_REASONING_EFFORT=low`（推理模型思考深度全局开关：`none`/`minimal`/`low`/`medium`/`high`/`off`，默认 `low`；`task_v1` 按任务分配推理深度。`legacy` 显式设置时所有任务使用该值，未设置时单件识图、整箱盘点和冰箱文本解析使用 `none`，其他任务默认 `low`。两个模式下 `off` 都会省略推理字段，上游不支持时自动降级并记忆）
- `OPENAI_VISION_DETAIL=auto`（单件识图清晰度：`low`/`auto`/`high`，默认 `auto`；菜品识别默认 `low`，整箱盘点与长图菜谱保持 `high`）
- `OPENAI_MONTHLY_BUDGET_USD=35.0`（月度软熔断上限，硬上限 `$40`）
- `OPENAI_DAILY_USER_LIMIT=60`（单用户每日 AI 调用次数上限）
- `OPENAI_MODEL_MAIN=gpt-4.1-mini`
- `OPENAI_MODEL_VISION=gpt-4.1-mini`
- `OPENAI_MODEL_FAST=gpt-4o-mini`
