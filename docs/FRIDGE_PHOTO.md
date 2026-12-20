# 冰箱与拿手菜拍照识别

## v2.6.0 第十一轮端云重构摘要

本版将端侧升级为端到端 128×128 QAT INT8 `DeviceFoodNet v3`（`dishmodel/`）配合独立 `dishvocab/` 分包内的 512 维开放词表残差 MLP 与居中文本去偏，云端引入 `CloudFoodNet R11`、`1408` 维 SWA 融合头、训练池文本枢纽去偏及冰箱包装 OCR/视觉干扰项修复，同时移除旧版冻结 MobileNet 权重与头部文件。端侧冷文件 1,031 张（`round9 + extra`）Top-1 由 475 升至 **617（59.8%）**、有效透明贴纸由 678 升至 **1,005（97.5%）**、中位耗时 **16.7–16.8 ms**；云端陌生菜 `round10-zeroshot`（300 张）Top-1 / Top-3 达 **77.3% / 89.3%**，非食物 `objects120` 安全率 **97.5%**，完整封面 `timing_104` 中位耗时降至 **117.8 ms**（24/104 在 50 ms 内完成识菜与抠图）。完整盲测表、分包体积、单线程 RSS 及边界说明见 [v2.6.0 端云视觉实测](VISION_260.md)。

## v2.5.0 第九轮实拍回放

本轮在同一台 Mac 上用旧提交 `2fa8d20` 和整合版分别回放两组共 1,031 张实拍图。按数据集中文菜名严格匹配首选，未返回结果也算未命中。训练图片与评测图片按文件摘要排重。旧类别测试中选取的 104 张封面图没有重复计入总数。评测结果用于决定保留哪些策略，不适合作为下一轮未见过的新图。分类编号存在历史映射和同名菜差异，这些比例仅描述这批图片。

| 路径 | 旧版首选命中 | 新版首选命中 | 旧版中位耗时 | 新版中位耗时 | 新版 P95 |
|---|---:|---:|---:|---:|---:|
| 本机，1,031 张 | 377 | 475 | 62.96 ms | 13.70 ms | 25.67 ms |
| 快识，1,031 张 | 529 | 661 | 112.58 ms | 89.82 ms | 93.46 ms |
| 完整云端封面，104 张 | 84 | 83 | 287.26 ms | 147.13 ms | 484.80 ms |

本机在 598 张原类别图上从 368 降到 367 张，另 433 张从 9 提至 108 张。扩充集中的 385 张对应本轮新增的 39 个名称，本机从 1 提至 100 张，快识从 19 提至 154 张。新增类别已参与训练，测试只使用留出的照片。对训练库未覆盖的任意新菜，没有准确率保证。详见[后端实测与复现](VISION_CLOUD_250.md)。

本机启用包内 SIMD 模块。文件就绪后计时，包含解码和候选生成。另有 678 张生成可解码的透明预览，其中位耗时为 21.41 ms，P95 为 33.74 ms。1,031 张中同时满足首选命中、透明预览生成且两项均在 50 ms 内的有 375 张，旧版为 0 张。透明像素校验不能说明盘沿是否完整。快识只返回识别建议，完整云端封面中同时满足首选正确与 50 ms 内完成抠图的为 0/104。所有后端数字来自本地 TestClient。

同一批 104 张还做了额外取景模拟。每张缩至长边 300 像素，重复投送同一静态帧，在回调完成后等待 128 和 34 毫秒。87 张在按键前已准备好识别或多菜判断，61 张首选正确，71 张生成透明预览。含模拟取景等待的中位耗时约 247 ms。静态回放缺少手抖、自动曝光、相机实时调度、微信绘制、手机性能、联网和冷启动等因素。不能据此承诺真机 50 ms。

本次本地照片另做多菜判断。159 份文件按内容去掉 10 份重复，余下 149 张。按目视判断用其中 99 张与 1,510 张来自训练集的单盘对照拟合线性分类器。43 张用于检查，另 7 张画面有歧义，只做回放。留出的 39 张多菜图中提示点选 35 张，4 张单品没有触发。用户指定的实拍图和截图单独复核，截图中的同一盘菜不计作多份独立样本。上述判断不代表点选后能准确说出每道菜的名字。用户照片、文件名和单张特征均不放入发布包。

## 新增食材和菜品

配置了后端时，新增食材和菜品默认使用「本机识别」。取景时只在设备内存中保留最近的缩小画面和短时匹配结果。稳定时在快门前算出候选与透明预览。快门前不联网传图。公开显示的取景提示要求两次匹配，低置信度的成片识别只在按快门后供核对。提示在停止接收画面 420 毫秒后过期。直接截帧要求最近画面仍然匹配，预计算照片最大帧龄 240 毫秒，普通截帧最大帧龄 100 毫秒。移动、隐藏或关闭会撤销旧预览。相机没有新鲜帧或画布编码不支持时调用原生快门。云端持久封面始终拍摄完整照片。点「只填名称」或「填菜名和建议」仍可跳过拍照与传图。

识别为多菜时显示整桌原图，点选任意一道可重新识别，也能用「选一道」手动开始。取点按等比显示和留白换算到原图，截取短边 45% 的正方形。重新点选会作废旧候选和旧快识。文本模式只有用户点选上传按钮时才发送选区缩略图。云端封面模式点选只改变识别范围，保存的封面仍由整张照片生成。

- **本机识别**只用图片生成可编辑的建议，保存时只提交文字。拍摄和选图使用低分辨率或压缩输入，用户的相册原图保持不变。首次识别优先走快速比对。菜品首拍先核对相似菜、包装和果蔬，再用设备上的 MobileNet 识别食物、物品和动物。可以手动修改结果。净含量无法从配色可靠推断，不复用旧记录的数量。共享冰箱仍按原流程同步库存，已有云服务的计费规则不变。
- **云端快识**仅用于新增菜品。拍照前可以直接选，拍完也可以点「仅这次上传缩略图到云端识别」。只发一张长边不超过 384 像素的 JPEG，不上传备注。请求使用 `POST /api/v1/collab/analyze-photo/recipe-preview`。服务在内存中处理，不保存图片或生成封面，不调用外部识图服务。下一次拍摄回到本机模式。旧后端无法识别新接口时，仍可本机识别和手填。
- **云端抠图**会上传照片，新增时同时在本机识别。新增菜品在上传的最后一个分片请求 `analyze_mode=recipe`，后端在抠图前识别原图，返回同一次上传的图片引用、主料和可选名称。自动上传不携带草稿备注。首个候选出现后可立即编辑。共享照片须完成上传才能保存。云端食材补充可单独请求，等待期间可继续填写，改名、选入食材、重拍或保存都会撤销尚未返回的建议。编辑已有物品的配图仍使用原有上传流程。未配置后端的独立本地冰箱继续在设备上保存照片。
- 包装先在中心寻找彩色瓶身，按纵向六段与包装样本比对。部分细长瓶额外在首条建议出现后生成临时透明预览，保留侧面阴影或轮廓不可靠时可查看原图。
- 菜品先按画面中心的六个区域比较颜色分布。同时核对明暗图案，必要时再查第二个取景范围。新增拿手菜保存成功后，本机在内存中最多保留当前菜单的 24 份外观特征。相似照片可以复用仍在拿手菜单里的菜名和食材名。切换菜单、账号或页面重载后不依赖这些记录。主料来自相似菜品，点选才加入草稿。图像无法确认完整配方，未标注主料的参考图不给出食材建议。
- 整图匹配出现相近候选时，额外比对包装上下两端，减少旋转瓶身导致的标签变化。只有局部特征和整图颜色支持同一名称，且它也在整图领先候选中时，才使用这项建议。
- 拍照时先核对成片和预览的分区颜色，画面不符则重新推理。计时从按下内置快门或选图完成时开始。「拍摄」到相机返回文件，「首个建议」到候选的 setData 回调，「本机抠图预览」与「抠图显示」取对应图片组件的 load 回调。截帧另外标出画面距快门的时间。点选从用户触碰起重新计时。组件加载事件不能直接测量屏幕扫描显示的时刻。首次聚焦编辑、切换、重拍或保存后，迟到结果不会改写输入。
- 「上次确认」来自成功保存的单件物品，最多保留 24 个特征与名称。「相似库存」最多使用 80 张当前冰箱已缓存在本机的单品照片，排除一图多物、默认插画和生活用品。这两种匹配都不复用数量，切换冰箱后清空内存中的记录。取景时不写入文件，未按快门不会上传。

冰箱的后端合并上传接口为 `POST /api/v1/collab/media`，使用 `analyze_mode=fridge`、`remove_bg=true`。同一张照片只解码一次。

- `grocery` 使用 MobileNet 的局部纹理和颜色特征匹配已标注商品。相似度或领先幅度不足时转入文字与通用视觉识别。相似度不能解释为正确率。
- `dish` 比对菜品特征，推荐主料，保留手动填写的数量。
- `ocr` 从当前照片取包装品名和净含量，按原图坐标读取标签。净含量可能与剩余量不同。
- `mobileclip` 处理难以确认的外观。单物体的弱匹配且领先幅度不足时不预填，其他相近结果留在备选中。菜谱模式仍可返回多项食材。
- 抠图先评估背景和轮廓，有歧义时回退至 U²-NetP。单盘封面先尝试 80 像素的快速分割模型，质量不足时尝试 256 像素的分割模型。前景过小、占比过大、中心缺失、过渡区域过宽或模型异常时回退到原 320 像素模型。普通冰箱物品和未识别照片直接保留原分割流程。已有透明通道的图片保留原始蒙版。返回居中的透明 PNG，最大 220 KiB。

本机透明预览最长边 224 像素，成片分割模型的预览最长边 176 像素。缺少相机帧时也可从成片直接预测。若轮廓过小、过大、偏心、过渡模糊、原图已有遮罩或画布不可用，继续显示原图。预览只供编辑页查看，截帧模式下原图切换到未抠图的截帧，完整照片仍打开原拍摄文件。共享封面沿用完整上传，云端封面就绪后移除临时预览。切换页面、重拍或后台操作不能让旧预览覆盖新草稿。

## 菜名候选与验证

第九轮新增 7,603 张训练照片和 39 个菜名，图库累计 97,512 张训练图，覆盖 164 类。新增设备分类器使用 26,765 张训练图。以下为原有 125 类的建模背景。云端根据 30,725 张训练图计算缩略图专用的逐类相似度基准，完整封面保留先前的 28,642 张基准。设备保留原区域模型，用小程序画布离线回放选择融合方式，未把这两轮的所有图片重新训练到原区域模型中。它们与原有物体、包装和动物识别并行提供证据。模型覆盖范围有交集，类别数不能相加。相似的鱼类、肉类和汤菜仍可能混淆。出现“识别结果不确定”时请从候选中选择，或直接填写。

本机在一次 MobileNet 推理中读取第 22 层的 10×10 局部特征和第 26 层的 512 维全局特征。区域模型使用每个位置及其周围 3×3 邻域，结合均值、均方根和全图特征排序。训练时，设备模型同时学习数据集标签和本地后端模型在训练图上的输出。每个训练批次约 60% 用主视角，40% 用中心裁剪，与拍照时的两种取景对应。两视角融合后若仍无结果，仅在单视角证据充分、画面接近菜品时保留待核对的菜名，清空主料建议。推理只用设备上的模型。区域模型不确定时，把相邻 2×2 个位置合成 25 个区域，用平均值和最大值分别保留颜色分布和局部纹理。区域和上下文模型共用一次 MobileNet 推理，旧纹理模型仅在上下文模型不可用时参与复核。对有足够食物证据的两视角采用等权融合。按原训练类别频率对候选作小幅校准。类别接近时再看局部裁剪。新模型不可用时，仍可用原区域模型与纹理模型。若只有一张图有有效纹理特征，就保留这张图的评分。两张图都缺少食物证据时不因结果相同就认定菜名。候选仍要点选确认。模型参数按输出通道缩放到 8 位。旧版线性分类器保留在 `weights.js`，为纹理权重不可读、特征缺失或标签顺序不一致时提供回退。

Wi-Fi 下首页预取 `vision` 分包，进入菜品相机后再按需加载 `dishmodel`。冷启动时，每个视角在特征就绪后最多再等待 65 毫秒。首个视角没赶上加载时，仍可独立采用第二个视角的分类。分包不可用时原有物体识别继续工作。拍到明显的动物或物品时保留通用模型结果。普通餐具与明确的成菜结果冲突时，页面优先展示菜品。

后端在一次 MobileCLIP2-S0 推理里读取 512 维全图表示、两个中间层的均值与标准差和投影前的特征。新旧细节分类器共享这 3,072 维输入。第五轮将微调模型与其训练起点等权平均，再沿用第四轮的类别权重与旧分类器合并，编译成单个 1,024 维隐藏层。新旧模型只需一次图像编码。再与原有分类器和文字标签交叉核对。食材和通用物体判断仍使用原来的全图表示。扩展图缺失或输出无效时可重试原图模型，细节权重不可用时保留原有分类器。整图判断充分且没有明确的语义冲突时可跳过中心裁剪。有冲突时会检查第二个视角，对无法确认的菜名保留备选并抑制主料建议。单张照片仍可能混淆汤菜、粥类和面点。其余场景再比较中心区域，匹配 180 类菜品与饮品、76 类物品和场景及 64 类动物，另设 7 个排除项。背景、文字等排除项不会进入菜品分类，包装仍可尝试读取文字。已有的 261 个食材和用品标签、相似菜品库、包装匹配与 OCR 仍参与识别。名称放在可选的 `subject` 中，`ingredients` 仍只表示主料建议。接近的候选通过 `tentative` 和 `alternatives` 提示用户核对。菜名和食材需要点选，保存前可修改。动物、用品不作为菜名或食材。单张图无法可靠区分所有菜式、品种和用料。

`scripts/recipe-subjects.tsv` 保存中文名称、英文描述和部分常见主料。文本向量保存在 `backend/app/data/recipe_subjects.npz`，菜品分类参数保存在 `backend/app/data/dish_head.npz` 和 `backend/app/data/dish_detail.npz`。重建时需在本机安装构建依赖 `tokenizers`，从 [MobileCLIP2-S0 ONNX 导出](https://huggingface.co/felixhrdyn/mobileclip2-s0-onnx/tree/99ca0cde6c76c0c56fcfeace07eb3a340ba17fc0) 获取 `text_model.onnx` 和 `tokenizer.json`，将两个文件保存在仓库外的同一目录。生成脚本先校验文件哈希，文本模型不用部署。

```sh
backend/.venv/bin/python scripts/build-recipe-subjects.py "$HOME/vision-build"
```

## 设备加速和回放

`scripts/vision-kernels.c` 是包内 WebAssembly 的源码。构建使用支持 wasm32 的 clang 和 wasm-ld，或通过 `ZIG` 指定 Zig 编译器。小程序在 WXWebAssembly 不可用、加载中或执行失败时回到原生 JavaScript 路径。浮点投影有舍入差异，需同时比较最终输出。字体由 WOFF 转为 WOFF2，保留全部 1,172 个字符映射和原字宽，给计算模块腾出主包空间。

```sh
sh scripts/build-vision-kernels.sh
node --test scripts/test-*.js
node scripts/benchmark-fridge-device.js "$SAMPLES/round9-validation" 1 recipes --file-only --simd --sticker
node scripts/benchmark-fridge-device.js "$SAMPLES/round9-extra-validation" 1 recipes --file-only --simd --sticker
node scripts/benchmark-fridge-device.js "$BUILD_DIR/timing" 1 recipes --simd --shutter --sticker
```

回放需要 `@napi-rs/canvas`。去掉 `--simd` 可以对照 JS 回退。多菜模型从本地 JSON 清单读取 `[图片路径, 0或1, 分组]`，1 表示多菜。训练仅读取 `home-train` 和 `ref-train`，另用 `ref-dev` 校准阈值，其他分组保留评估。对不确定的图片用 -1 跳过。

```sh
node scripts/meal-scene-features.js "$BUILD_DIR/table.json" > "$BUILD_DIR/table-features.jsonl"
backend/.venv/bin/python scripts/build-meal-scene.py "$BUILD_DIR/table-features.jsonl" miniprogram/utils/meal-scene-weights.js
```

## 实拍图来源及重建

本轮是本地非商业识别实验。实拍参考图及清单存放在项目之外，未放入小程序、后端或版本库。训练清单按来源分为三组。

| 来源 | 去重后训练张数 | 范围 |
|---|---:|---|
| [ChineseFoodNet](https://sites.google.com/view/chinesefoodnet/) 的 [Kaggle 副本](https://www.kaggle.com/datasets/yihfeng/chinesefoodnet) | 94,634 | 按编号抽样，对可疑类别抽看，选取可解释的类别 |
| PatZer0 的 [16 Famous Chinese Dishes](https://www.kaggle.com/datasets/patzer0/16-famous-chinese-dishes) | 2,078 | 使用训练划分，合并同名菜 |
| JieZh2 的 [Common Chinese Food](https://www.kaggle.com/datasets/jiezh2/common-chinese-food) | 800 | 只作训练，过滤大量重复和变换样本 |

[ChineseFoodNet 作者说明](https://sites.google.com/view/chinesefoodnet/)限定了数据库的非商业研究和教育用途。公开发布或商用前，应核实数据授权覆盖范围，必要时换用获授权的训练集重建。第三方图像版权归原作者。类别名称来自原数据、[分类映射](https://huggingface.co/Albertbeta123/resnet-50-chinese-food/blob/main/metadata.json)和样本核对。部分编号按抽样画面归为宽泛菜名，未逐图人工标注。

清单使用 UTF-8 JSON 数组，每行记录为 `[相对路径, 菜名]`。先固定评测图，再按文件内容与感知哈希筛除重复和部分翻转图。相同来源的不同构图仍可能相似。训练时只传训练清单，每类至少 10 张，共至少 3 类。安装项目后端依赖和构建专用的 `onnx`、`scikit-learn`、`torch`，并准备 Node.js。线上推理无需 PyTorch。前两条命令重建原有 26,752 张训练的回退模型，可在参数已存在时跳过。接着用已校验的 MobileCLIP 文件生成扩展图，再依次训练后端和本机模型。下面的 41,335 张清单用于复现第三轮基线，已有基线检查点时可以跳过训练。

```sh
backend/.venv/bin/python scripts/build-dish-texture.py --checkpoint "$SAMPLES/checkpoints-97512/device26.npz"
backend/.venv/bin/python scripts/build-dish-heads.py "$SAMPLES/train-server-26752.json" "$VISION_MODEL_DIR/mobileclip2_s0_vision.onnx" --server-only
backend/.venv/bin/python backend/scripts/prepare_dish_encoder.py --dest "$VISION_MODEL_DIR"
backend/.venv/bin/python scripts/build-dish-detail.py "$SAMPLES/train-detail-41335.json" "$VISION_MODEL_DIR/mobileclip2_s0_dishes.onnx"
backend/.venv/bin/python scripts/build-regional-dishes.py "$SAMPLES/train-41335.json" "$VISION_MODEL_DIR/mobileclip2_s0_dishes.onnx"
```

### 第八轮训练与导出

第七轮的新增区域权重在历史样本上不稳定，没有替换设备模型。第八轮复用训练完成的分割检查点，将卷积和批归一化合并，按输出通道量化为 8 位权重。教师模型根据 4,320 张训练照生成参考蒙版，剔除过小和接近全图的蒙版后保留 4,272 张。设备运行时仅使用 JavaScript 和随包系数，无需下载模型或访问外部推理接口。

在项目根目录执行以下命令会更新当前工作区的参数。使用已保存的检查点可复现本次设备模型导出。最后一条命令在临时数据集上可通过 `--manifest "$SAMPLES/round8-matte-train.json" --teacher "$VISION_MODEL_DIR/u2netp_recipe_256.onnx"` 替换 `--checkpoint` 及其参数来重新训练。原训练用了部分 GPU 计算，重训受数值精度影响。

```sh
backend/.venv/bin/python scripts/build-dish-centers.py "$SAMPLES/round8-centers.json" "$VISION_MODEL_DIR/mobileclip2_s0_dishes_optimized.onnx" --preview
backend/.venv/bin/python scripts/build-dish-context.py "$SAMPLES/round5-all-train.json" --prior-only
backend/.venv/bin/python scripts/build-dish-preview.py --checkpoint "$SAMPLES/checkpoints-89909/mini42.npz"
```

完整封面使用 `dish_centers.npz`，快识使用 `dish_preview_centers.npz`。缺少快识参数时可回退到完整封面的类别中心。将现有 `checkpoints-89909/centers.npz` 用 `numpy.load(..., allow_pickle=False)` 读取，传给 `scripts/build-dish-centers.py` 的 `export(params, preview=True)` 可以按字节复现快识参数。三项导出均已在隔离目录复核。参数清单和 SHA-256 见 `verification-89909.json`。

### 第六轮训练与导出

本机区域模型把新训练权重的 25% 与上一版的 75% 合并后再量化。原纹理和 25 区域模型继续使用第五轮的导出。后端沿用现有两路分类器共享的一次编码，调整为 8% 基础分数和 92% 细节分数。新数据训练的教师模型在开发集上直接替换时没有稳定提升，保留在仓库外。完整清单为 `round6-all-train.json`，第四、五轮的分类器均需保留。

下列命令会更新小程序分类参数和派生的分割模型，应在有备份的构建目录中运行。先将教师模型导出到临时文件，以免覆盖服务中的分类器。

```sh
BUILD_DIR="$(mktemp -d)"
backend/.venv/bin/python backend/scripts/prepare_recipe_mask.py --dest "$VISION_MODEL_DIR"
backend/.venv/bin/python scripts/build-dish-detail.py "$SAMPLES/round6-incremental.json" \
  "$VISION_MODEL_DIR/mobileclip2_s0_dishes_optimized.onnx" \
  --resume "$SAMPLES/checkpoints-80164/starting-cloud.npz" --save "$BUILD_DIR/expert.npz" --train-only
backend/.venv/bin/python scripts/build-regional-dishes.py "$SAMPLES/round6-incremental.json" \
  "$VISION_MODEL_DIR/mobileclip2_s0_dishes_optimized.onnx" --resume "$SAMPLES/checkpoints-61633/phone10.npz" \
  --teacher "$BUILD_DIR/expert.npz" --adapt 0.25 --save "$BUILD_DIR/phone.npz"
```

`checkpoints-80164/starting-cloud.npz` 由 `update_expert` 合并第四轮 `cloud14.npz` 与第五轮 `expert.npz` 得到。训练使用了部分 GPU 特征。重训存在浮点差异，另用保存的检查点验证了本机导出与本次模型逐字节一致。分割模型从校验过的 `u2netp.onnx` 派生，Docker 构建会自动运行转换。

### 第五轮训练与导出

图片、训练清单和原始检查点都存放在仓库外。设备训练清单 `round5-device.json` 每条含相对路径、标签和视角编号。0 为普通取景，1 为中心裁剪，2 为双线性缩小。每张照片仅出现一次。设备模型读取原来 26,752 张纹理训练图的标签频次，用来校准旧纹理模型。保留 `region-weights.js`、`texture.js` 和 `weights.js`。

后端更新清单是 `round5-incremental.json`。合并时继续用原始两份清单计算第四轮的类别比例，以减小数据覆盖变化对旧类别的影响。命令需在有既有权重和构建依赖的项目根目录运行，会更新两端的分类参数。完整训练耗时和浮点差异与硬件有关。

```sh
BUILD_DIR="$(mktemp -d)"
ENCODER="$VISION_MODEL_DIR/mobileclip2_s0_dishes_optimized.onnx"
backend/.venv/bin/python backend/scripts/prepare_dish_encoder.py --dest "$VISION_MODEL_DIR" --optimize
backend/.venv/bin/python scripts/build-dish-context.py "$SAMPLES/round5-device.json" "$SAMPLES/train-device-26752.json" \
  --save "$BUILD_DIR/coarse24.npz"
backend/.venv/bin/python scripts/build-dish-detail.py "$SAMPLES/round5-incremental.json" "$ENCODER" \
  --resume "$SAMPLES/checkpoints-61633/cloud14.npz" --base-head "$SAMPLES/checkpoints-41335/complete22.npz" \
  --previous-manifest "$SAMPLES/train-41335.json" --base-split "$SAMPLES/incremental-38187.json" \
  --save "$BUILD_DIR/expert.npz"
```

第五轮训练检查点见 `$SAMPLES/checkpoints-70684`，哈希值见 `verification-70684.json`。在临时目录重新导出，两个参数文件都与工作目录逐字节一致。从三种视角各取 10 个训练输入，构建脚本产生的 25 区域特征与训练缓存一致。

### 第四轮回放和增量训练

第四轮完整清单为 `train-61633.json`，本次训练只传含 38,187 条记录的 `incremental-38187.json`。基线检查点放在 `$SAMPLES/checkpoints-41335`。另建输出目录，保留基线和此次训练的原始权重。训练环境使用 PyTorch，应用只用量化后的系数。以下命令会更新工作目录的两份分类参数，应在有备份的构建目录中运行。

```sh
BUILD_DIR="$(mktemp -d)"
ENCODER="$VISION_MODEL_DIR/mobileclip2_s0_dishes_optimized.onnx"
backend/.venv/bin/python backend/scripts/prepare_dish_encoder.py --dest "$VISION_MODEL_DIR" --optimize
backend/.venv/bin/python scripts/build-dish-detail.py "$SAMPLES/incremental-38187.json" "$ENCODER" \
  --resume "$SAMPLES/checkpoints-41335/complete22.npz" --previous-manifest "$SAMPLES/train-41335.json" \
  --save "$BUILD_DIR/cloud14.npz"
backend/.venv/bin/python scripts/build-regional-dishes.py "$SAMPLES/incremental-38187.json" "$ENCODER" \
  --resume "$SAMPLES/checkpoints-41335/reg21.npz" --teacher "$BUILD_DIR/cloud14.npz" \
  --save "$BUILD_DIR/phone10.npz"
```

构建阶段用目标环境的 ONNX Runtime 预先合并运算，校验数值后才替换文件。Docker 构建使用相同脚本。运行时依次尝试预优化图、原扩展图和基础模型，缺少扩展图时仍可使用旧版分类。默认不在请求间缓存 MobileCLIP 会话。本轮检查点放在仓库外的 `checkpoints-61633`，使用 `verification-61633.json` 核验文件。训练特征部分来自 GPU，重新训练可能有数值差异。用保存的检查点重新导出时，两端参数文件均与本次工作目录逐字节一致。

纹理层导出前会核对 `weights.js` 的类别和顺序。修改类别时，在独立的构建目录中先移开旧的 `texture.js` 和 `region-weights.js`，再用不带 `--server-only` 的完整构建生成新的线性分类器和后端模型，最后依次重建纹理、细节和区域模型并复测。设备、随机数实现和图像解码的差异可能使重新训练的参数略有不同。此次部分训练特征通过 Mac GPU 计算，已在 44 张图片上与 ONNX Runtime 对照，最小余弦相似度大于 0.9999。

新菜识别、缩略图快识和共享照片复查均只在设备或当前后端内运行。即使其他功能配置了第三方模型，也不向其转发这些照片。Linux 默认单线程，macOS 默认最多三线程。可用 `VISION_CPU_THREADS` 在 1 到 4 之间选择。默认在连续快识之间保留优化版编码器，启动 OCR 或 U²-Net 前释放。设 `VISION_CACHE_MOBILECLIP=0` 可禁用，设为 `1` 可强制复用。原图、文字和预测结果不会保存在该会话缓存中。

## 评测边界

### 第八轮独立实拍图

本轮从 ChineseFoodNet 验证划分新增 425 张照片（`round8-validation`），覆盖 111 个分类器已学过的名称。先冻结候选方案，再用同一批新图比较是否保留改动。这组照片参与了最终验收和上线前取舍，后续不再视为全新样本。上轮 525 张、此前 439 张等作为开发对照。全库 89,909 张训练图与 4,992 张评测图的 SHA-256 无交集。八种翻转和旋转的感知哈希筛查仍无法排除所有相似构图或错误标签。

| 路径 | 首选 | 前三 | 误认 | 无候选 | 中位耗时 | P95 |
|---|---:|---:|---:|---:|---:|---:|
| 本机原版 | 241 | 287 | 112 | 72 | 67.3 ms | 133.5 ms |
| 本机本轮 | 246 | 293 | 106 | 73 | 59.8 ms | 118.0 ms |
| 快识原版 | 328 | 366 | 92 | 5 | 120.8 ms | 136.4 ms |
| 快识本轮 | 332 | 365 | 88 | 5 | 104.2 ms | 108.6 ms |

本机改对 6 张，退步 1 张，快识改对 4 张，无原先正确的照片退步。快识前三少 1 张，本机无候选多 1 张。最初的 44 张混合图上本机从 16 降至 15，快识仍为 30。120 张动物和物品上本机和快识仍分别命中 73 和 93 张。对 439 张历史菜图强制复核局部后首选命中未变，中位耗时从约 65 增至 130 毫秒，因此保留按需复核。

每类取文件名排序首张，得到 111 张子集。模拟连续两帧取景，52 张复用菜名，拍后中位 0.98 毫秒。69 张生成透明预览，生成成功时从文件就绪到预览的中位为 7.46 毫秒，P95 为 158.22 毫秒。其中 37 张复用取景蒙版，中位 4.53 毫秒，P95 为 7.63 毫秒，31 张首选正确。111 张中共 24 张在 5 毫秒内产生透明预览。所有照片的拍后候选中位由 83.9 变为 85.9 毫秒，计入两帧和模拟间隔后为 335.8 毫秒。另走完整后端抠图，首选两版均命中 89 张，透明 PNG 校验全部通过，中位由 285.1 变为 266.5 毫秒，P95 由 519.1 变为 503.2 毫秒。

69 张成功预览与 256 像素教师模型的前景交并比中位为 87.1%，最低为 12.0%，有 3 张低于 50%。此项只说明蒙版与参考模型的一致性，不是人工标注精度。全部测试均为 Mac 离线回放，未包含微信快门、网络、分包下载、真实界面绘制。测试程序使用临时 SQLite 并关闭云同步，不访问生产数据。

```sh
node scripts/benchmark-fridge-device.js "$SAMPLES/round8-validation" 1 recipes --file-only
node scripts/benchmark-fridge-device.js "$SUBSET" 1 recipes --preview-only --sticker
backend/.venv/bin/python scripts/benchmark-fridge-photo.py "$SAMPLES/round8-validation" --mode preview --json "$HOME/recipe-quick.json"
backend/.venv/bin/python scripts/benchmark-fridge-photo.py "$SUBSET" --mode recipe --json "$HOME/recipe-cut.json"
```

`$SUBSET` 是上述 111 张子集的目录，文件名见 `round8-subset.json`。回放脚本输出含本地文件名，保留在项目外。后端命中率不足 100% 时脚本会返回非零退出码，需另核对响应状态、命中数与图片格式。

### 第五轮独立实拍图

从 ChineseFoodNet 验证划分另取 562 张实拍图，覆盖 115 个训练过的菜名。对新增样本的八种旋转、镜像变换进行感知哈希筛查，并重新计算全部 74,287 个文件的 SHA-256。70,684 张训练图片与 3,603 张评测图片无相同文件。感知哈希不能排除全部相似构图。上轮 797 张和之前的 395 张本轮用于选择策略，不属于新增验收样本。

| 模式 | 首选命中 | 前三命中 | 误认 | 无候选 | 中位耗时 | P95 |
|---|---:|---:|---:|---:|---:|---:|
| 本机上一版 | 317 | 374 | 149 | 96 | 63.1 ms | 131.5 ms |
| 本机第五轮 | 322 | 384 | 148 | 92 | 66.0 ms | 133.4 ms |
| 快识上一版 | 424 | 456 | 122 | 16 | 121.2 ms | 142.4 ms |
| 快识第五轮 | 436 | 470 | 115 | 11 | 119.8 ms | 123.5 ms |

按相同图片配对，本机改对 15 张、退步 10 张，快识改对 16 张、退步 4 张。误认且没有提示核对的数量，本机从 37 降至 36，快识从 35 降至 30。快识仍会混淆南瓜粥和白粥、吐司和面包。本机中位耗时增加约 3 毫秒。以上为 Mac 本地回放，不能说明手机拍摄、微信网络、分包下载或线上容器的实际时延。

每类按文件名排序取第一张，合计 115 张。该子集上完整抠图首选两版均为 83 张，前三由 86 张提高到 89 张，误认从 26 张增加到 27 张。透明 PNG 校验均为 115 张通过。当前版完整抠图中位耗时 336.45 毫秒。会话复用实验下快识中位耗时 86.89 毫秒，首选和备选不变。未更改默认运行配置。

### 第四轮独立实拍图

从 ChineseFoodNet 验证划分另取 797 张照片（`unseen-797`），覆盖 117 个已学过的菜名。新增图片先按八种旋转与翻转的感知哈希去重。全库 61,633 张训练图与 3,041 张评测图的 SHA-256 没有交集。旧 395 张已用于本轮模型选择，不能再作为独立验收。以下结果来自同一台 Mac 上按中文名严格计分的回放，未含微信网络、分包下载、相机或真机渲染。

| 模式 | 首选命中 | 前三命中 | 误认 | 无候选 | 中位耗时 | P95 |
|---|---:|---:|---:|---:|---:|---:|
| 本机识别上一轮 | 417 | 501 | 209 | 171 | 66.1 ms | 128.1 ms |
| 本机识别当前 | 466 | 539 | 183 | 148 | 62.2 ms | 125.9 ms |
| 云端快识上一轮 | 580 | 637 | 193 | 24 | 131.1 ms | 149.4 ms |
| 云端快识当前 | 595 | 642 | 177 | 25 | 119.6 ms | 160.1 ms |

本机改对 69 张，退步 20 张。快识改对 19 张，退步 4 张。本机未标记为待核对的误认由 48 张降到 39 张，快识由 71 张降到 65 张。吐司与面包、炸酱面与凉面仍有混淆。快识 P95 有所上升。

每类按文件名取第一张，共 117 张，复测完整抠图。首选由 79 张提高到 80 张，中位耗时由 370.8 降至 361.4 毫秒，全部通过透明 PNG 校验。该组是 797 张的子集，不增加独立样本数。复用模型会话的快识在同一子集上中位为 89.4 毫秒，首选和备选不变。默认仍按请求释放会话。

### 第三轮历史结果

第三轮从 ChineseFoodNet 验证划分新增 395 张独立验收图（`validation-395`），涵盖模型已学过的 102 个菜名。每类按文件名排序取第一张，另做 102 张完整抠图对照。这是同组子集，不能重复计数。旧的 283 张、197 张及 245 张单列回放。新增图先做八种旋转和翻转的感知哈希筛查，再核对 SHA-256。当时的 41,335 张训练图与 2,244 张评测图没有相同文件。评测衡量陌生照片的识别效果，不能推断从未训练的任意菜名也有相同表现。

2026 年 12 月 18 日在同一台 Mac 上依次回放新旧版。首选和前三均以全部 395 张为分母，未返回菜名也计为未命中。表中耗时为本机离线程序或本地后端请求，不包含微信网络、手机相机和分包下载。

| 模式 | 首选命中 | 前三命中 | 误认 | 无候选 | 中位耗时 | P95 |
|---|---:|---:|---:|---:|---:|---:|
| 本机上一版 | 159 | 206 | 116 | 120 | 109.0 ms | 114.4 ms |
| 本机本轮 | 202 | 242 | 103 | 90 | 69.7 ms | 128.3 ms |
| 快识上一版 | 263 | 302 | 123 | 9 | 133.6 ms | 139.2 ms |
| 快识本轮 | 292 | 322 | 94 | 9 | 133.7 ms | 139.3 ms |

本机改对 49 张、退步 6 张，快识改对 33 张、退步 4 张。本机遇到难例时会复核第二个视角，尾部耗时有所增加。两端仍会混淆罗宋汤与番茄牛腩、南瓜粥与白粥。抠图子集首选由 74 张提高到 81 张，新旧版各有 102 张通过透明 PNG 格式校验，本轮完整请求中位耗时 380.1 毫秒。单独在本机启用会话复用后，395 张快识的首选、候选与核对提示完全一致，中位耗时 83.4 毫秒，P95 为 94.9 毫秒。没有改动线上配置。

本地 `eval-final.json` 对应 1,249 张评测照片，其中包括最初 44 张混合图片和用于比较模型的中餐样本。`independent-checks.json` 另记 197 张中餐和 120 张通用图片。中餐从 50 个训练范围内的类别另取，排除了与前述样本感知哈希相同或接近的图片。通用图片从 [fastai Imagenette](https://github.com/fastai/imagenette) 的验证集按类各取 12 张，涵盖鱼、狗和八类物品或场景。它们仅作本机回放，不随代码分发。测试对象是新照片，未评估识别所有未知菜名的能力。

两端均按中文名称严格匹配。第一候选命中计入首选，前两项备选也可计入前三。拒识仍在分母内。核对未命中结果时应分别检查误报、无候选和名称粒度，如「清炒西兰花」与「西兰花」。本机回放的权重已经加载，云端回放不包括微信网络与容器冷启动，耗时不可直接当作手机拍照耗时。

## 本地回放

在仓库根目录，准备装有 `backend` 开发依赖的 Python 3.12 环境。将已标注照片按 `样本目录/期望食材名/照片.jpg` 存到仓库外，图片按小程序实际上传尺寸准备。下列第二条命令在缺少模型时会联网下载并校验 SHA-256。若模型已在本机 `backend/models/`，可跳过前两条，后端会自动查找。模型文件不提交到 Git。

```sh
export VISION_MODEL_DIR="$HOME/.cache/wanfan-vision"
backend/.venv/bin/python backend/scripts/download_vision_models.py --dest "$VISION_MODEL_DIR"
backend/.venv/bin/python scripts/benchmark-fridge-photo.py "$HOME/fridge-validation" --rounds 3 --json "$HOME/fridge-results.json"
```

拿手菜回放用 `--mode preview` 验证快识，或用 `--mode recipe` 验证完整抠图上传。快识的计时从缩略图编码完成后开始，按名称和备选统计，跳过透明 PNG 校验。只要有首选未命中或接口失败，脚本会以状态码 1 退出，详细结果仍会保存。

脚本在独立进程里关闭云同步和外部推理，使用临时 SQLite 和 FastAPI TestClient。计时覆盖第一个上传包到最终响应，包括序列化、分片、识别、抠图和写入。排除查找本地文件、手机相机、网络传输、服务启动和返回后的图片校验。每次分片使用新的上传号。首张计入统计，重复轮次会复用模型会话。逐图记录保存在指定 JSON 中，包含文件名和识别结果，请留在本地。

按首选名称严格匹配，空结果视为未命中。单独报告验证集、校准集和变换样本，避免把重复回放视为新增样本。透明度和文件大小只能筛查格式问题，还需在深浅背景上检查细梗、把手孔、包装边缘和阴影。正式部署应单独检验目标容器的内存、首次推理和网络时延。

## 本机识别回放

用 Node.js 和独立的画布依赖回放同一个样本目录。依赖只供本机验证，微信小程序不需要安装。输出包含本地文件名，请放在仓库外。

```sh
qa_dir=$(mktemp -d)
npm install --prefix "$qa_dir" --no-fund --no-audit --ignore-scripts @napi-rs/canvas@0.1.80
NODE_PATH="$qa_dir/node_modules" node scripts/benchmark-fridge-device.js "$HOME/fridge-validation" 3 > "$HOME/fridge-device-results.json"
NODE_PATH="$qa_dir/node_modules" node scripts/benchmark-fridge-device.js "$HOME/dish-validation" 3 recipes > "$HOME/dish-device-results.json"
```

`file` 模拟选图完成，`preview` 先从同一张图片生成两帧静止的低分辨率画面。加 `--file-only` 可只测文件首拍，`--preview-only` 只测预识别。后者额外记录预览时间、是否复用、复用子集中位耗时以及含预览计算和帧间等待的总耗时。两组的拍后耗时都从文件就绪开始，覆盖解码、画面比对或重新识别及候选组装。拍后耗时不包括分包加载、预取景、快门、文件生成和微信界面绘制。真实取景可能有移动和曝光差异。分别统计首选命中、未给出候选和错误首选，未给出候选也计入总数。

## 重建视觉特征

常规运行直接读取随代码提交的模型文件。若需重新生成，在装有 Node.js 的开发环境下使用下列命令。第一条依赖构建工具 `onnx`，从原生分包中的 Google Coral MobileNet V1 权重导出 96 像素编码器。第二条需设置上述模型路径，输入目录结构与回放目录一致，且不得包含留出验证照片。命令会更新后端和原生端的模型文件。

```sh
backend/.venv/bin/python scripts/build-grocery-encoder.py
backend/.venv/bin/python scripts/build-grocery-model.py "$HOME/fridge-calibration"
```

照片原件、OCR 文本、条码、账号和菜单记录不属于特征库。模型及派生特征会随仓库分发，新增样本前应确认具备使用和分发权限。

## 重建快速比对数据

用仓库外的 JSON 数组记录获授权的参考图，每项包含 `file`、`name`、`dish` 和可选的 `items` 主料数组。相对路径从清单目录解析。脚本还会读内置的 300 张菜图。只传入建库图，留出照片和顾客的私人库存不应加入。

```sh
NODE_PATH="$qa_dir/node_modules" node scripts/build-quick-vision.js "$HOME/vision-calibration/manifest.json"
```

脚本同时生成小程序特征库和后端菜品特征库。输出含名称、可选主料及量化的统计特征，不含图像文件和元数据。两端须同步更新。已有图片和相同照片的截屏、旋转版、重新抠图版均不属于独立验证样本。对近似菜品应分别报告误认与未识别，避免把拒识全部算作正确。
