# 冰箱拍照识别与抠图

原生小程序进入拍照模式时加载视觉分包。拍照后，本机识别和云端上传同时进行。用户可修改、移除首选，或点选另一项替换。首次聚焦编辑、切换、重拍和保存会阻止迟到的识别结果改写库存。共享照片仍需完成上传才能保存。成功保存单件物品后，当前冰箱在内存中保留最近最多 24 个视觉特征及对应名称，切换冰箱后清除。数量与照片不会进入这份临时记录。

后端合并上传接口为 `POST /api/v1/collab/media`，使用 `analyze_mode=fridge`、`remove_bg=true`。同一张照片只解码一次。

- `grocery` 使用 MobileNet 的局部纹理和颜色特征匹配已标注商品。相似度或领先幅度不足时转入文字与通用视觉识别。相似度不能解释为正确率。
- `ocr` 从当前照片取包装品名和净含量，按原图坐标读取标签。净含量可能与剩余量不同。
- `mobileclip` 处理难以确认的外观。单物体的其他猜测留在备选中。菜谱模式仍可返回多项食材。
- 抠图先评估背景和轮廓，有歧义时回退至 U²-NetP。已有透明通道的图片保留原始蒙版。返回居中的透明 PNG，最大 220 KiB。

## 本地回放

在仓库根目录，准备装有 `backend` 开发依赖的 Python 3.12 环境。将已标注照片按 `样本目录/期望食材名/照片.jpg` 存到仓库外，图片按小程序实际上传尺寸准备。下列第二条命令在缺少模型时会联网下载并校验 SHA-256。已有模型可跳过。

```sh
export VISION_MODEL_DIR="$HOME/.cache/wanfan-vision"
backend/.venv/bin/python backend/scripts/download_vision_models.py --dest "$VISION_MODEL_DIR"
backend/.venv/bin/python scripts/benchmark-fridge-photo.py "$HOME/fridge-validation" --rounds 3 --json "$HOME/fridge-results.json"
```

脚本在独立进程里关闭云同步和外部推理，使用临时 SQLite 和 FastAPI TestClient。计时覆盖第一个上传包到最终响应，包括序列化、分片、识别、抠图和写入。排除查找本地文件、手机相机、网络传输、服务启动和返回后的图片校验。每次分片使用新的上传号。首张计入统计，重复轮次会复用模型会话。逐图记录保存在指定 JSON 中，包含文件名和识别结果，请留在本地。

按首选名称严格匹配，空结果视为未命中。单独报告验证集、校准集和变换样本，避免把重复回放视为新增样本。透明度和文件大小只能筛查格式问题，还需在深浅背景上检查细梗、把手孔、包装边缘和阴影。正式部署应单独检验目标容器的内存、首次推理和网络时延。

## 重建视觉特征

常规运行直接读取随代码提交的模型文件。若需重新生成，在装有 Node.js 的开发环境下使用下列命令。第一条依赖构建工具 `onnx`，从原生分包中的 Google Coral MobileNet V1 权重导出 96 像素编码器。第二条需设置上述模型路径，输入目录结构与回放目录一致，且不得包含留出验证照片。命令会更新后端和原生端的模型文件。

```sh
backend/.venv/bin/python scripts/build-grocery-encoder.py
backend/.venv/bin/python scripts/build-grocery-model.py "$HOME/fridge-calibration"
```

照片原件、OCR 文本、条码、账号和菜单记录不属于特征库。模型及派生特征会随仓库分发，新增样本前应确认具备使用和分发权限。
