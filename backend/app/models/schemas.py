from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class DishCategory(str, Enum):
    MEAT = "meat"          # 纯荤硬菜
    MIXED = "mixed"        # 半荤半素下饭菜
    VEG = "veg"            # 清爽素菜
    SOUP = "soup"          # 汤羹煲类


class ScalingType(str, Enum):
    LINEAR = "linear"      # 主料：按人数近似线性缩放 (r^0.92)
    STEP = "step"          # 辅料（葱姜蒜等）：按人数阶梯分段缩放
    LOG = "log"            # 调味料与底油：对数曲线平滑缩放，避免多人过咸过油


class StepPhase(str, Enum):
    PREP = "prep"                    # 备菜切配/腌制（可跨菜合并提前做）
    PARALLEL_COOK = "parallel_cook"  # 炖煮/蒸制/电饭煲（后台并行不占主炒锅）
    ACTIVE_FRY = "active_fry"        # 独占炒锅翻炒（建议按先素后荤串行出锅）


class SourceType(str, Enum):
    OSS = "oss"            # 开源菜谱清洗入库 (如 HowToCook / CookLikeHOC)
    PRIVATE = "private"    # 私域独家菜谱导入 (推荐引擎享额外加权)


class IngredientItem(BaseModel):
    ingredient_id: str = Field(..., description="标准食材唯一标识，用于跨菜合并采购清单")
    name: str = Field(..., description="食材标准名称")
    category: Literal["肉禽蛋", "水产海鲜", "新鲜蔬菜", "豆制品与菌菇", "厨房常备调料"]
    amount: float = Field(..., gt=0, description="基准人数下的标准用量")
    unit: str = Field(default="g", description="计量单位，如 g / ml / 个")
    scaling_type: ScalingType = Field(default=ScalingType.LINEAR)
    is_optional: bool = Field(default=False, description="是否为可选配菜材料")
    is_pantry_staple: bool = Field(
        default=False, description="是否为家中常备油盐葱姜蒜（买菜清单默认可一键剔除）"
    )
    substitutes: list[str] = Field(default_factory=list, description="缺货或忌口平替食材建议")
    ref_price_per_unit: float = Field(
        default=0.0, ge=0.0, description="每单位基准参考单价（元），用于估算单餐及采购成本"
    )


class CookingStep(BaseModel):
    step_no: int
    phase: StepPhase
    instruction: str = Field(..., description="具体操作步骤说明")
    duration_minutes: float = Field(default=2.0, gt=0, description="预计耗时（分钟）")
    is_marinate: bool = Field(default=False, description="是否为静置腌制/泡发步骤（统筹时优先置顶）")
    timer_seconds: int | None = Field(default=None, description="跟做模式精确倒计时秒数")


class ReadyToCookOption(BaseModel):
    """快手菜/净菜替代方案（支持一键切换免备菜购买）"""
    sku_keyword: str = Field(..., description="平台快手菜精准搜索词，如 '宫保鸡丁净菜包 350g'")
    estimated_price: float = Field(..., gt=0, description="快手菜参考单份均价（元）")
    platforms: list[str] = Field(
        default_factory=lambda: ["小象超市", "叮咚买菜", "盒马鲜生"],
        description="常见在售生鲜平台",
    )
    saves_minutes: int = Field(default=15, description="预计节省备菜切配分钟数")


class Recipe(BaseModel):
    id: str
    name: str
    cuisine: str = Field(..., description="菜系，如 家常菜 / 川湘菜 / 粤菜 / 江浙菜 / 轻食")
    category: DishCategory
    source_type: SourceType = Field(default=SourceType.OSS)
    base_servings: int = Field(default=2, ge=1, description="菜谱基准人数（默认2人食）")
    taste_score: float = Field(default=4.5, ge=1.0, le=5.0, description="好吃度/口碑评分 (1~5)")
    prep_complexity: int = Field(default=2, ge=1, le=5, description="备菜切配复杂程度 (1=免切极简 ~ 5=精细刀工)")
    cook_complexity: int = Field(default=2, ge=1, le=5, description="炒菜操作复杂程度 (1=有手就会 ~ 5=火候功夫菜)")
    flavor_tags: list[str] = Field(default_factory=list, description="口味标签，如 酸甜 / 微辣 / 咸鲜 / 清淡 / 下饭")
    calories_per_base_serving: int = Field(default=320, description="基准单人份预估热量 (kcal，三期深化使用)")
    ingredients: list[IngredientItem]
    steps: list[CookingStep]
    ready_to_cook: ReadyToCookOption | None = Field(default=None)
    tips: str | None = Field(default=None, description="大厨关键窍门")


class ScaledIngredient(IngredientItem):
    scaled_amount: float = Field(..., description="按目标用餐人数非线性换算后的用量")
    estimated_cost: float = Field(..., description="按城市系数换算后的预计花费（元）")


class PlannedDish(BaseModel):
    recipe_id: str
    name: str
    cuisine: str
    category: DishCategory
    source_type: SourceType
    taste_score: float
    prep_complexity: int
    cook_complexity: int
    flavor_tags: list[str]
    servings: int
    estimated_dish_cost: float
    total_time_minutes: float
    use_ready_to_cook: bool = Field(default=False, description="用户是否勾选改买快手净菜包")
    ready_to_cook: ReadyToCookOption | None = None
    wok_warning: str | None = Field(default=None, description="多人份分锅翻炒提示")
    ingredients: list[ScaledIngredient]
    steps: list[CookingStep]


class PlanMode(str, Enum):
    DAILY = "daily"
    WEEKLY = "weekly"


class MealPlanRequest(BaseModel):
    mode: PlanMode = Field(default=PlanMode.DAILY, description="每日菜单或每周菜单")
    days: int = Field(default=1, ge=1, le=7, description="排菜天数 (daily=1, weekly=3~7)")
    servings: int = Field(default=2, ge=1, le=8, description="几人食用餐人数 (1~8人)")
    meat_ratio: float = Field(
        default=0.5, ge=0.0, le=1.0, description="荤菜偏重比例 (0.0全素 ~ 0.5均衡 ~ 1.0无肉不欢)"
    )
    max_prep_complexity: int = Field(default=3, ge=1, le=5, description="可接受最高备菜复杂度 (1~5)")
    max_cook_complexity: int = Field(default=3, ge=1, le=5, description="可接受最高做菜复杂度 (1~5)")
    min_taste_score: float = Field(default=4.2, ge=1.0, le=5.0, description="好吃度门槛")
    budget_per_meal: float | None = Field(default=60.0, gt=0, description="单餐目标预算上限（元）")
    preferred_flavors: list[str] = Field(default_factory=list, description="个人偏好口味或菜系关键词")
    liked_recipe_ids: list[str] = Field(default_factory=list, description="用户收藏喜爱的菜谱ID")
    excluded_ingredients: list[str] = Field(default_factory=list, description="忌口食材关键词，如 香菜 / 虾")
    city_tier_factor: float = Field(
        default=1.0, ge=0.7, le=1.5, description="基于定位授权匹配的城市物价系数 (一线1.15 / 新一线1.0 / 二三线0.88)"
    )


class DailyMealPlan(BaseModel):
    day_index: int = Field(..., description="第几天 (1~7)")
    day_label: str = Field(..., description="日期标签，如 今日晚餐 / 周一")
    dishes: list[PlannedDish]
    total_estimated_cost: float
    serial_time_minutes: float = Field(..., description="若一道道串行做完所需耗时")
    orchestrated_time_minutes: float = Field(..., description="经统筹并行编排后的预计总耗时")


class MealPlanResponse(BaseModel):
    servings: int
    mode: PlanMode
    days: list[DailyMealPlan]
    total_estimated_cost: float


class SwapDishRequest(BaseModel):
    current_recipe_id: str
    exclude_recipe_ids: list[str] = Field(default_factory=list)
    target_category: DishCategory | None = None
    servings: int = Field(default=2, ge=1, le=8)
    max_prep_complexity: int = Field(default=4, ge=1, le=5)
    max_cook_complexity: int = Field(default=4, ge=1, le=5)
    preferred_flavors: list[str] = Field(default_factory=list)
    excluded_ingredients: list[str] = Field(default_factory=list)
    city_tier_factor: float = Field(default=1.0)


class TimelineNode(BaseModel):
    order: int
    start_minute: float
    end_minute: float
    phase: StepPhase
    phase_label: str
    recipe_id: str
    dish_name: str
    action: str
    parallel_hint: str | None = Field(default=None, description="并行统筹提示，如 '煲汤期间同步切配其他菜'")
    timer_seconds: int | None = None


class OrchestratedTimelineResponse(BaseModel):
    servings: int
    dish_count: int
    serial_total_minutes: float
    orchestrated_total_minutes: float
    saved_minutes: float
    keep_screen_on_recommended: bool = True
    nodes: list[TimelineNode]


class MergedGroceryItem(BaseModel):
    ingredient_id: str
    name: str
    category: str
    total_amount: float
    unit: str
    is_pantry_staple: bool
    is_optional: bool
    used_in_dishes: list[str]
    substitutes: list[str]
    estimated_cost: float
    search_keyword: str = Field(..., description="复制至剪贴板用于生鲜小程序精准搜索的词条")


class PlatformRelayConfig(BaseModel):
    """合规平台接力唤起配置（授权地理位置 + 剪贴板复制关键词 + 唤起目标小程序/App）"""
    platform_id: Literal["xiaoxiang", "dingdong", "hema"]
    platform_name: str
    jump_mode: Literal["wx_miniprogram", "app_scheme_or_clipboard"]
    wx_app_id: str | None = Field(default=None, description="目标微信小程序 AppID (用于 wx.navigateToMiniProgram)")
    wx_path: str | None = Field(default=None, description="目标小程序搜索或首页路径")
    delivery_threshold: float = Field(..., description="常见起送门槛（元）")
    base_delivery_fee: float = Field(..., description="基础配送费（元）")
    estimated_basket_total: float = Field(..., description="结合平台定位的价格指数估算整单商品总价（元）")
    estimated_payable_total: float = Field(..., description="含配送费/凑单提示后的预计实付（元）")
    free_shipping_gap: float = Field(default=0.0, description="距离免配送费/起送门槛差额（元）")
    relay_instruction: str = Field(..., description="用户端一键复制并跳转的操作说明")


class GroceryListRequest(BaseModel):
    recipe_ids: list[str]
    ready_to_cook_recipe_ids: list[str] = Field(
        default_factory=list, description="勾选改为直接购买快手净菜包的菜谱ID列表"
    )
    servings: int = Field(default=2, ge=1, le=8)
    exclude_pantry_staples: bool = Field(default=True, description="是否剔除家里已有的油盐葱姜蒜常备调料")
    excluded_ingredient_ids: list[str] = Field(
        default_factory=list, description="用户手动勾选‘家里已有’无需购买的食材ID"
    )
    city_tier_factor: float = Field(default=1.0, ge=0.7, le=1.5)


class GroceryListResponse(BaseModel):
    servings: int
    items: list[MergedGroceryItem]
    pantry_staples_folded: list[MergedGroceryItem]
    ready_to_cook_items: list[ReadyToCookOption]
    clipboard_summary_text: str = Field(..., description="一键复制全量采购清单纯文本（可发微信家庭群或粘贴搜索）")
    estimated_ingredients_total: float
    platform_quotes: list[PlatformRelayConfig]
