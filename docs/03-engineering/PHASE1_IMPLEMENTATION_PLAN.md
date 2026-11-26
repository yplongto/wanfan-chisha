# 「几人食光」一期 MVP 工程实施细则与接口契约

## 1. 核心算法与数学模型细则

### 1.1 几人食非线性算量公式（`backend/app/services/scaling.py`）
设菜谱基准人数为 $B$（默认 $B=2$ 人食），目标用餐人数为 $N \in [1, 8]$，比例因子 $r = N / B$：

1. **主料（`linear`：肉禽水产、主要蔬菜）**：
   $$\text{amount}' = \text{round}(\text{amount} \times r^{0.92})$$
   多人同桌多道菜时单菜主料边际微降，避免剩菜浪费。
2. **辅料（`step`：葱姜蒜、干辣椒、香菜）**：
   按阶梯函数分段（$1\sim2$ 人 $\times 1.0$，$3\sim4$ 人 $\times 1.5$，$5\sim6$ 人 $\times 2.0$，$7\sim8$ 人 $\times 2.5$）。
3. **调味料与底油（`log`：盐、生抽、蚝油、白糖、食用油）**：
   $$\text{amount}' = \text{round}(\text{amount} \times (1 + 0.65 \ln(r)), 1) \quad (r \ge 1)$$
   当 $N=1$ 时保底 $\times 0.65$，防止 4~6 人食变成成倍死咸。
4. **分锅预警**：当 $N \ge 5$ 且菜品包含 `active_fry` 猛火快炒步骤时，自动注入烹饪提示：`“当前为 N 人食份量，家用炒锅建议分两锅翻炒，避免食材堆叠出水影响锅气”`。

---

### 1.2 多参数智能排菜策略（`backend/app/services/recommender.py`）
* **人数菜品配比槽位模板**：
  * `1人食`：2 道主菜（荤素按 `meat_ratio` 动态配比）
  * `2人食`：2 道主菜 + 1 道快手汤煲
  * `3~4人食`：3 道主菜 + 1 道汤煲
  * `5~6人食`：4 道主菜 + 1 道汤煲
  * `7~8人食`：5 道主菜 + 1 道汤煲
* **多目标打分模型**：
  $$\text{Score}(d) = 20 \cdot S_{\text{taste}}(d) + S_{\text{complexity}}(d) + S_{\text{flavor}}(d) + S_{\text{liked}}(d) + B_{\text{private}}(d) - P_{\text{recent}}(d)$$
  其中私域独家菜谱（`source_type == 'private'`）默认享有额外推荐激励分，周菜单中已出现菜谱触发防吃腻惩罚项 $P_{\text{recent}}$。

---

### 1.3 多菜并行统筹编排引擎（`backend/app/services/timeline.py`）
将单餐选中的多道菜步骤自动重组为四阶段最优厨房流水线：
1. **阶段 1（置顶抓腌）**：优先执行所有带 `is_marinate=true` 的抓腌/泡发步骤，利用后续备菜时间自然静置入味；
2. **阶段 2（煲蒸先行与后台并行）**：优先完成煲汤、清蒸、红烧慢炖菜的前置备菜并投入砂锅/蒸锅，后台计时与切炒其他菜完全重叠；
3. **阶段 3（集中净菜切配）**：一次性切完剩余快炒菜所有主辅料；
4. **阶段 4（先素后荤主灶快炒）**：按 `清爽素菜 -> 半荤半素 -> 浓油赤酱纯荤` 顺序依次猛火出锅，中途免频繁刷锅且保证全桌菜同步热腾腾上桌。

---

## 2. 一期 RESTful API 接口清单（`/api/v1`）

| 方法 | 路径 | 功能说明 | 对应源码模块 |
| :---: | :--- | :--- | :--- |
| `GET` | `/health` | 容器健康检查与微信云托管 `x-wx-openid` 注入状态校验 | `backend/app/main.py` |
| `GET` | `/api/v1/recipes` | 获取精选开源 + 私域结构化菜谱列表 | `backend/app/api/v1.py` |
| `GET` | `/api/v1/recipes/{id}/scaled` | 查询指定菜谱按 `1~8` 人食非线性换算后的配料克重与成本 | `backend/app/services/scaling.py` |
| `POST` | `/api/v1/meal-plans/generate` | 按人数、荤素比、复杂度、预算、忌口生成每日或每周菜单 | `backend/app/services/recommender.py` |
| `POST` | `/api/v1/meal-plans/swap` | 对单道不满意菜品同槽位一键“换一换” | `backend/app/services/recommender.py` |
| `POST` | `/api/v1/cooking/timeline` | 生成一餐多菜合并备菜与串并行统筹做菜时间轴 | `backend/app/services/timeline.py` |
| `POST` | `/api/v1/grocery-list/merge` | 跨菜同名食材合并、常备调料剔除、三平台预估报价与接力载荷 | `backend/app/services/grocery.py` |
| `GET` | `/api/v1/location/price-factor` | 基于小程序定位经纬度匹配城市生鲜物价校准系数 | `backend/app/api/v1.py` |
