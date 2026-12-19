# 后端识菜与抠图，第九轮复现

## 测试结果

在同一台 Mac 上用 FastAPI TestClient 顺序回放。基线为 `2fa8d20`，两轮均采用默认线程数和默认缓存策略。所有请求使用隔离的临时库，关闭云同步和外部识图。计时从发出首个本地请求到收到最后一个响应，包含模型加载、识别和接口处理。封面还包含分片、合成透明图和本地存储。手机拍摄、客户端压缩、微信网络、实际容器冷启动和屏幕显示均未计入。单次回放受系统负载影响。

| 测试集 | 首选命中，旧 → 新 | 前三命中，旧 → 新 | P50，毫秒 | P95，毫秒 |
|---|---:|---:|---:|---:|
| 快识，已有类别 598 张 | 492 → 488 | 545 → 540 | 116.56 → 56.95 | 157.23 → 95.70 |
| 快识，补充集 433 张 | 37 → 173 | 64 → 219 | 110.41 → 90.68 | 135.39 → 92.52 |
| 其中新增 39 类 385 张 | 19 → 154 | 39 → 194 | 110.96 → 90.71 | 136.88 → 92.52 |
| 两组快识合计 1,031 张 | 529 → 661 | 609 → 759 | 112.58 → 89.82 | 152.28 → 93.46 |
| 完整封面，已有类别子集 104 张 | 84 → 83 | 95 → 94 | 287.26 → 147.13 | 536.70 → 484.80 |

按中文名称严格匹配，拒识计入分母。新增 39 类已参加本轮训练，测试图片留出。已有类别首选少命中 4 张，扩充集多命中 136 张。补充集中的 385 张与封面子集中的 104 张都没有重复计入合计。合计准确率受两组照片的构成影响。此次未验证训练类别之外任意新菜的正确率。

快识首选命中且在 50 毫秒内的请求为 0 → 292。旧脚本的快识计数还要求生成 PNG，现已纠正，并用逐条记录复核旧值。完整封面两轮都生成了 104 张可解码、包含透明区、大小不超过 220 KiB 的 PNG，50 毫秒内识别正确并完成抠图的请求均为 0。格式合格无法证明边缘准确。云端完整封面仍有近半秒的长尾。

## 运行时变更

- 快识复用已优化的 MobileCLIP 编码器会话，默认在启动 OCR 或 U²-Net 前释放。只缓存模型参数。现有开关 `VISION_CACHE_MOBILECLIP=0` 可禁用复用，`1` 表示允许模型常驻。Linux 默认单线程，生产容器的内存峰值仍须单独核验。
- 快识缩略图在主分类器和细节分类器同意、语义无明显冲突时，可跳过中心裁剪。完整封面沿用原来的裁剪门槛。
- 新的 164 类分类器复用同一份 3,072 维图像特征。原分类器不确定时才考虑新增类别。动物、日用品和明确排除的背景沿用原判断。新增类别替换首选时保留原候选供核对，清空不匹配的主料。模型缺失时保留原分类结果。
- 在 330 个文字描述中新增彩椒炒肉、南瓜馒头和青菜丸子汤。彩椒候选同时核对两个视角的语义、餐盘中部的多色区域和纹理。无法确认肉类时不自动填入具体肉种。用户反馈照片用于排查和回放，不计入盲测。
- 单盘食物先尝试轻量分割。模型以 80×80 输入预测蒙版，前景大小、中心覆盖、像素不确定性均通过后才采用。用原图亮度细化遮罩，仅当椭圆和蒙版高度重合且照片边缘支持时修复盘沿。其余场景保留 256 和 320 像素的 U²-Net 回退，原有透明通道不重抠。第八轮 111 张历史子集有 61 张通过轻量筛选，与教师蒙版的交并比中位数为 0.923，均值 0.891。这里用缩小后的图像回放，与人工标注的分割测试有区别。
- 服务端不增加外部 API、付费接口、业务配置、数据库迁移或运行时依赖。三份新参数随 `backend/app/data` 进入已有镜像构建流程。构建环境必须能取得原有模型。服务端照片只交给本地模型处理。

## 离线核验与重建

本轮研究库在仓库外。将 `SAMPLES` 指向含清单和照片的目录，`VISION_MODEL_DIR` 指向准备好的模型目录。数据源、使用限制和原模型准备步骤见 [拍照识别说明](FRIDGE_PHOTO.md)。投产前应核实训练数据和模型授权。留出集如果用于后续调参，下一轮须再留新图。

`round9-cloud.json` 含 30,725 张回放训练图和 7,603 张新增训练图，共 38,328 张。有 4,200 张训练图曾单独划出做开发对照，最终模型使用完整训练清单。轻量分割沿用 `round8-matte-train.json`，4,320 张训练照片中有 4,272 张通过教师蒙版筛查。分类和分割分别使用 `checkpoints-97512/cloud164.npz` 与 `checkpoints-97512/plate15.npz`。参数散列和结果见 `verification-97512-cloud.json`，逐张请求记录见 `replay-97512/cloud-*.json`。

从项目根目录运行以下测试。快识或抠图有未命中时，基准脚本仍会写出完整报告并返回退出码 1。请检查报告中的 `errors` 和计数。封面子集按类别取文件名排序第一张。

```sh
PY=backend/.venv/bin/python
"$PY" -m pytest -q backend/tests/test_photo_vision.py backend/tests/test_photo_matte.py
"$PY" scripts/benchmark-fridge-photo.py "$SAMPLES/round9-validation" --mode preview --json "$BUILD_DIR/known.json"
"$PY" scripts/benchmark-fridge-photo.py "$SAMPLES/round9-extra-validation" --mode preview --json "$BUILD_DIR/extra.json"
"$PY" - <<'PY'
import os
from pathlib import Path
source = Path(os.environ["SAMPLES"]) / "round9-validation"
out = Path(os.environ["BUILD_DIR"]) / "timing"
out.mkdir(exist_ok=False)
for folder in sorted(p for p in source.iterdir() if p.is_dir()):
    first = min(folder.glob("*.jpg"))
    (out / folder.name).mkdir()
    (out / folder.name / first.name).symlink_to(first.resolve())
PY
"$PY" scripts/benchmark-fridge-photo.py "$BUILD_DIR/timing" --mode recipe --json "$BUILD_DIR/cover.json"
```

下列命令会替换工作区中的模型文件。需要额外安装构建依赖 `onnx`、`tokenizers`。将 `TEXT_DIR` 指向经校验的 MobileCLIP 文本编码器和分词器目录。三份模型已在独立临时目录重新导出，逐字节比对通过。

```sh
"$PY" - <<'PY'
import os, runpy
from pathlib import Path
import numpy as np
with np.load(Path(os.environ["SAMPLES"]) / "checkpoints-97512/cloud164.npz", allow_pickle=False) as model:
    runpy.run_path("scripts/build-dish-detail.py")["export"](model, expanded=True)
PY
"$PY" scripts/build-cloud-plate.py --checkpoint "$SAMPLES/checkpoints-97512/plate15.npz"
"$PY" scripts/build-recipe-subjects.py "$TEXT_DIR"
```

要从训练照片重新训练，另需 PyTorch 和已存在的输出目录 `BUILD_DIR`。原训练使用 GPU 加速提取特征与教师蒙版，CPU 重跑可能有数值差异。

```sh
"$PY" scripts/build-dish-detail.py "$SAMPLES/round9-cloud.json" "$VISION_MODEL_DIR/mobileclip2_s0_dishes_optimized.onnx" --expanded --save "$BUILD_DIR/cloud164.npz"
"$PY" scripts/build-cloud-plate.py --manifest "$SAMPLES/round8-matte-train.json" --teacher "$VISION_MODEL_DIR/u2netp_recipe_256.onnx" --save "$BUILD_DIR/plate15.npz"
```
