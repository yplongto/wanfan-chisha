# 晚上吃啥儿（wanfan-chisha）项目工作规则

## 1. 会话交接与上下文恢复
- 新会话涉及发版、模型迭代、视觉排障或架构改动前，**先读取** `~/Library/Application Support/wanfan-chisha/HANDOFF.md` 恢复最新发版基线、线上状态与待办；非必要不回翻历史会话日志。
- 每次完成重大迭代或线上发版后，同步覆写更新上述 `HANDOFF.md`（控制在 ~50 行内，仅保留当前有效事实与下一阶段入口）；详细评测数据记录在 `docs/VISION_*.md`。

## 2. 仓库结构速览
- `miniprogram/`：原生微信小程序（主包 + `vision` / `dishmodel` / `dishvocab` 独立分包）
- `backend/`：FastAPI 后端（ONNX 识别/抠图、协作菜单与冰箱状态持久化，部署于微信云托管）
- `scripts/`：打包部署、端侧 WASM/权重构建、静态检查与 JS 回归测试
- `docs/`：各版本视觉与架构说明文档

## 3. 硬性红线
1. **成本红线**：严禁接入任何付费 API（**`sueyp_agent` 分支例外**：仅允许接入用户指定的官方 OpenAI API，且必须配置月度预算软熔断与密钥环境变量隔离；其余一切付费 API 仍严禁接入）；云托管严格维持免费单实例规格（`0.25 vCPU / 0.5 GB RAM`、1 实例、端口 `8000`）。
2. **线上数据红线**：任何升级不得清空或覆盖线上数据库；新版本上线后须先只读核验 `GET /health` 与 `POST /api/v1/collab/room {"action":"listMenus"}` 确认数据完好，再清理旧版本。
3. **分包与 WASM 预算**：小程序任意单分包严格 `< 2,097,152 B`（2 MiB），总包 `< 20 MiB`。`miniprogram/vision/` 字节余量极紧，新端侧逻辑优先放 `miniprogram/dishmodel/` 或 `miniprogram/utils/`；扩充端侧词表前须核对 `scripts/vision-kernels.c` 静态缓冲区上限。
4. **零泄漏与诚实评测**：严禁使用盲测验证集或真机反馈图参与训练；新增训练样本须做 SHA-256 与 8 方向 pHash（<= 6）去重。汇报数据时区分离线回放耗时与真机实测耗时，不虚报 100% 未见准确率；不输出凭据、`openid` 或私有照片文件名。
5. **打包与推送约定**：
   - 云托管部署包使用 `scripts/package-cloudrun-upgrade.py <dest.zip>`（位置参数，无 `--output`）。
   - 推送大体积模型权重变更时使用 `git -c http.postBuffer=524288000 -c http.version=HTTP/1.1 push`。

## 4. 交付前必跑验证
- 后端单测：`backend/.venv/bin/pytest -q backend/tests/`
- 前端/端侧 JS 单测：`node --test scripts/test-*.js`
- 小程序静态与分包检查：`python3 scripts/check_native_miniprogram.py`

## 5. Codex 独立审计改进闭环（每次迭代必留）
- 每次会话开展代码改进、架构重构或发版前收口，**只保留 Codex 6.3 Astra Ultra 独立只读审计**（移除 Antigravity 独立审计；`FLEET_LEAF=1` 时禁二次派发）：
  1. **Codex 6.3 Astra Ultra 独立只读审计**：按 `~/.agents/FLEET.md` 调用 `python3 ~/.agents/dispatch.py`（模型 `gpt-6.3-astra`、档位 `ultra`、默认继承 `config.toml` 标准速度且不传 `tier=fast`，批处理 JSON 中显式写明 `"model":"gpt-6.3-astra","effort":"ultra"`；只读不加 `--write`、仅传脱敏信息，可按 `review` / `architecture` 并行扇出）独立审计当前项目代码，分析实测存在的问题、优化方向与改进点，汇报末尾附「本次调度」行。
  2. **核验与落地收口**：主控按精确 `file:line` 与实测证据复核 Codex 审计发现，剔除误报、按 P0/P1/P2 整合改进方案；修复落地并跑通必跑验证后，按需再触发 Codex 6.3 Astra Ultra 复核收口。
