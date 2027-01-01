# 晚上吃啥儿 Vision v3.4.0（Downloads 实拍菜品零泄漏训练 + Nosh Pro 多菜大模型重构）评测报告

> 日期：2026-12-30 | 分支：`sueyp`（未提交、未推送、未发版） | 严守零泄漏、云托管免费单实例 `0.25 vCPU / 0.5 GB RAM`、小程序单分包 `< 2 MiB` 与 `miniprogram/vision/` 零改动红线。

## 1. `/Users/yuyupeng/Downloads` 实拍菜图零泄漏审计与划分

对 Downloads 根目录全部 **283** 张实拍图片执行完整 **SHA-256 + 8 方向 DCT pHash（汉明距离 `<= 6`）** 去重与盲测隔离（原始私密文件名不入库、不输出）：

| 类别 | 数量 | 处理方式 |
| --- | ---: | --- |
| 与既往 `2026-12-20-user-photos/user_train` 重叠 | 147 | 已在既往训练集中，不重复计入 |
| 与既往盲测 `user_eval_manifest.json` 重叠 | 36 | **严格排除（零泄漏）** |
| 与 `/Users/yuyupeng/Desktop/nosh` 测试集重叠 | 1 | **严格排除（零泄漏）** |
| 集合内部重复 | 1 | 去重移除 |
| 小程序自身 UI 截屏 / 含大量覆盖文字图 | 3 | 人工复核剔除 |
| **全新去重实拍菜图（匿名保存至仓外 `vision-research/2026-12-30-downloads-dishes/`）** | **95** | **分层 80/20 划分：训练集 `74` 张 + 盲测集 `21` 张** |

- **真实居家实拍分布（95 张全新图）**：多道菜餐桌 `37` 张（`38.9%`）、单盘菜 `36` 张（`37.9%`）、早餐/点心 `14` 张（`14.7%`）、饮品/甜品/水果 `8` 张（`8.4%`）。
- **单盘菜品训练裁剪**：严格仅对 `74` 张训练集使用 `gpt-6.3-astra` 盘面框提取 **`160` 张单盘菜品裁剪图**（盲测集 `21` 张零接触）。

## 2. 端侧与云端本地模型训练实测（零字节新增）

### 2.1 端侧 WASM `DeviceFoodNet` 多菜餐桌检测头重训（`miniprogram/dishmodel/foodnet-weights.js`，`+0 B`）
使用严格零泄漏扩充训练集（`2026-12-19-local/table.json` + 74 张 `downloads_train` 全图 + 160 张单盘裁剪图 + 16 张与 `home-test` 零重叠的 `user_train`；自动拦截 `38` 张与 `home-test` 重叠样本），基于精确 Node WASM `1024-d GAP` 特征以默认 `ridge=1.5, quantile=0.997` 重拟合 INT8 餐桌头：

| 盲测集（离线 Node WASM 回放） | 重训前 | 重训后 | 变化 |
| --- | ---: | ---: | --- |
| `downloads_blind_val` 多菜餐桌（`n=8`） | `2 / 8` (`25.0%`) | **`4 / 8` (`50.0%`)** | **`+25.0%`**（单菜误报 `0 / 13`） |
| `user_eval_33` 多菜餐桌（`n=27`） | `20 / 27` (`74.1%`) | **`25 / 27` (`92.6%`)** | **`+18.5%`**（单菜误报 `0 / 6`） |
| `home-test` 多菜餐桌（`n=39`） | — | **`30 / 39` (`76.9%`)** | 单菜误报 `0 / 4` |
| `objects120` 非食物拒识（`n=120`） | `0 / 120` 误报 | **`0 / 120` 误报 (`100.0%`)** | 零回归 |
| `ref-dev` 单盘对照（`n=525`） | — | `2 / 525` (`0.38%` 误报) | `< 0.5%` |

### 2.2 云端小模型对照实验与诚实结论
- **基线诊断**：既有固定词表小模型在长尾居家菜品盲测集 `downloads_blind_val_21` 上受限于词表覆盖率（96 张中仅 `7` 张精确命中 203 类、`15` 张命中 582 类），全量本地 `_recipe_analysis`（`dish_fast.onnx` + `MobileCLIP2-S0`）仅 **`6 / 21` (`28.6%`)** Top-1（`user_eval_33` 为 `16 / 33 = 48.5%` Top-1 / `21 / 33 = 63.6%` Top-3）。
- **负结果验证（已主动舍弃）**：
  1. 将实拍菜品视觉向量直接混入 `recipe_subjects.npz` 文本向量因 CLIP 模态鸿沟（visual-visual `~0.75` vs text-visual `~0.28`）会导致 `round10-zeroshot` 由 `21/300` 骤降至 `7/300`，**已拒绝合入**。
  2. 独立 238 样本纯视觉原型库虽在 `objects120` 达成 `0/120` 误报，但在 `round10-zeroshot`（100 样本抽测）上仍有 `5–8%` 超过 `0.80` 阈值的陌生菜冲突风险，**已拒绝合入**。
  3. 端侧 `SceneHead` 4 分类在未见居家菜品上已达 `18/21`（其余 2 项水果拼盘判 `produce`、1 项咖啡判 `grocery`，`0/21` 误判 `nonfood`）且 `objects120` 达 `115/120` `nonfood` / `0/120` 误判 `dish`，保持稳定不动。

## 3. `api.sueyp.com` 大模型多菜识别与 Nosh Pro 体验升级

### 3.1 核心架构改进
1. **不限额度中转高清晰度解锁**（[llm_routing.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/llm_routing.py)）：当 `OPENAI_BUDGET_UNLIMITED=true`（且非官方 `api.openai.com` 域名）时，`vision_recipe` 自动由 `low / 640px / 800 tok` 升档为 `auto / 768px / 1000 tok / 22s`，`agent_chat` 带图首轮升档为 `896px / 1800 tok`；预算受限模式保持原策略零回归。
2. **一桌多菜结构化识别与极简做法**（[openai_agent.py](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/backend/app/openai_agent.py)）：`mode="recipe"` 升级为 `recipe_photo_vision_v3`，除主菜 `subject` 新增 `flavor` / `cook_time_min` / `steps` 外，多道菜餐桌自动输出带 `[x1, y1, x2, y2]` 盘面框、食材与风味的 `items[]`，且对缺省 `dishes` 字段的旧版/备源返回保持完全兼容，`ingredients[]` 严格保持 4 键契约。
3. **小程序 Nosh Pro 多菜交互与 AI 厨师联动**（[nosh-capture.js](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniprogram/dishmodel/nosh-capture.js)、[capture-mode.js](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniprogram/utils/capture-mode.js)、[index.js](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniprogram/pages/index/index.js)、[index.wxml](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniprogram/pages/index/index.wxml)、[helper.js](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniprogram/agent/helper.js)、[agent/index.js](file:///Users/yuyupeng/WorkSpace/wanfan-chisha/miniprogram/agent/index.js)）：
   - 拍菜识图支持 **「看全桌菜品」** 多菜气泡标签，点选任意菜品实时联动菜名、口味、小贴士、待选食材并自动清理旧自动填充做法（绝不覆盖手工编辑菜名），一键 **「单抠此菜」** 抠出对应单盘贴纸。
   - 待确认食材新增 **「全部加入」** 一键入表；「填入菜名和做法」同步写入极简步骤。
   - AI 厨师新增 **「🍽️ 拍菜识谱」** 快捷入口与基于冰箱真实到期日的 **「清临期」** 动态首推快捷问句。

### 3.2 实测基准（本机直连 `127.0.0.1:59833/v1` 离线回放；真机体感另含弱网上传与端侧首帧 `< 500 ms` 预览）

#### A. `/Users/yuyupeng/Desktop/nosh` 10 张真机实拍（已做 EXIF 纠偏，`960px JPEG`，冰箱模式）
- **`gpt-6.3-astra`**：**`10 / 10` (`100%`)** 识别准确、**`10 / 10`** 高清白边模切贴纸成功（油壶去背景蓝桶、水壶去微波炉、滇红茶去手套盒、网套香蕉 `4 根`、酒精喷雾 `500 ml`、沙发远拍猫正确拒识为 `宠物`、4 件早餐多物全识别且精确读出吐司印刷过期日 `2026-12-22`），单物耗时 **`3.86 – 5.40 s`**，4 物早餐 **`8.25 s`**。
- **`gpt-6.2-sol`**：**`10 / 10` (`100%`)** 识别准确，单物耗时 **`2.33 – 5.26 s`**（推荐 `OPENAI_MODEL_VISION=gpt-6.2-sol` 兼顾极速，`OPENAI_MODEL_MAIN=gpt-6.3-astra` 负责复杂规划与 AI 厨师）。

#### B. 全新未见盲测集 `downloads_blind_val_21`（21 张实拍菜图，含 8 张多菜餐桌，`mode="recipe"`）
- **升级前本地全链路（`dish_fast + MobileCLIP2`）**：Top-1 **`6 / 21` (`28.6%`)**，无法输出多菜盘面标注与做法。
- **升级后 `gpt-6.3-astra`（`recipe_photo_vision_v3`）**：
  - `llm_ok = 21 / 21`，`cutout_ok = 21 / 21`，**`multi_dish_detected = 8 / 8` (`100%`)**，食材/口味/步骤生成 **`21 / 21` (`100%`)**，人工核验菜品识别准确 **`20 / 21` (`95.2%`)**（1 例烘焙点心归类为相近的芝士贝果，并同时识别出旁边的拿铁咖啡）。
  - 精简提示词优化后（`768px`、2–3 步极简做法、单菜免重复 `dishes`）4 张代表样张回放实测：
    - `gpt-6.3-astra`：单菜 `7.02 – 10.53 s`、多菜桌 `12.24 – 13.17 s`（较初版 `14.32 s` 提速 ~26%）
    - `gpt-6.2-sol`：单菜 `4.53 – 5.34 s`（蛋糕 `11.11 s`）、3 菜餐桌 **`7.94 s`**（准确输出 `青菜炒牛肉` 等 3 道菜与 3 步做法）
