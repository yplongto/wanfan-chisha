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

### 云托管环境变量配置
在微信云托管「版本环境变量」中仅设置：
- `OPENAI_API_KEY=<你的 OpenAI Key>`
- `OPENAI_BASE_URL=https://<你的海外中转域名>/v1`
- `OPENAI_RELAY_TOKEN=<与 RELAY_TOKEN 一致的随机串>`
- `OPENAI_MONTHLY_BUDGET_USD=35.0`
- `OPENAI_MODEL_MAIN=gpt-4.1-mini`
- `OPENAI_MODEL_VISION=gpt-4.1-mini`
- `OPENAI_MODEL_FAST=gpt-4.1-nano`
