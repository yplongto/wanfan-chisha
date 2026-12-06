from __future__ import annotations

import math
import re
import sys
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, replace
from decimal import ROUND_DOWN, Decimal
from unicodedata import normalize

from pydantic import ValidationError

from app.schemas import (
    AgentCartItem, AgentCartTaskExport, AgentCartTaskRequest, FulfillmentMode, GroceryListResponse,
    MAX_CALIBRATION_PACK_PRICE, MAX_CALIBRATION_PACK_SIZE, MIN_CALIBRATION_PACK_VALUE,
    IngredientItem, MergedGroceryItem, PriceObservation, PriceObservationCreate, PricePlatformId, PriceSource, ReadyToCookOption,
    PlatformJumpMode, ShoppingPlatformId,
)


@dataclass(frozen=True)
class ShoppingPlatform:
    name: str
    multiplier: float
    threshold: float
    fee: float
    jump_mode: PlatformJumpMode
    wx_app_id: str | None
    wx_path: str | None
    promo_tag: str
    fulfillment_mode: FulfillmentMode = "instant"
    delivery_eta_label: str = ""


SHOPPING_PLATFORMS: dict[ShoppingPlatformId, ShoppingPlatform] = {
    "xiaoxiang": ShoppingPlatform("美团小象超市", .98, 29.0, 3.0, "wx_miniprogram", "wx58110531c764b252", "pages/index/index", "美团红包·标品低价"),
    "dingdong": ShoppingPlatform("叮咚买菜", 1.0, 29.0, 3.5, "wx_miniprogram", "wx1e113254eda17715", "pages/home/index", "绿卡免邮·鲜活水产强"),
    "hema": ShoppingPlatform("盒马鲜生", 1.06, 39.0, 5.0, "app_scheme_or_clipboard", None, None, "日日鲜品质·海鲜烘焙"),
    "pupu": ShoppingPlatform("朴朴超市", 1.0, 19.0, 3.0, "wx_miniprogram", "wx12c9566e004f86b2", "pages/index/index", "低门槛起送·生鲜百货划算"),
    "qixian": ShoppingPlatform("京东七鲜", 1.0, 39.0, 5.0, "wx_miniprogram", "wx217b7e5f2335e28d", "pages/index/index", "击穿价·肉禽水产直降"),
    "duoduo": ShoppingPlatform(
        "多多买菜(次日自提)", 1.0, 0.0, 0.0, "wx_miniprogram", "wx325405523b26728b", "pages/index/index", "次日自提·0元起送极致低价",
        fulfillment_mode="next_day_pickup", delivery_eta_label="次日16点小区自提 · 0门槛",
    ),
}

# City-level estimates. Individual delivery addresses are checked by each platform at checkout.
STANDARD_CITY_NAME = "标准城市生活圈"
STANDARD_CITY_PLATFORMS = frozenset({"xiaoxiang", "dingdong", "hema", "duoduo"})
INSTANT_PLATFORM_CITIES: dict[ShoppingPlatformId, frozenset[str]] = {
    "xiaoxiang": frozenset("上海 北京 深圳 广州 廊坊 佛山 武汉 苏州 杭州 成都 常州 济南".split()),
    "dingdong": frozenset("上海 北京 广州 深圳 苏州 杭州 南京 无锡 南通 宁波 嘉兴 绍兴 合肥".split()),
    "hema": frozenset((
        "北京 天津 石家庄 唐山 邢台 保定 太原 上海 南京 无锡 徐州 常州 苏州 南通 连云港 淮安 盐城 扬州 镇江 泰州 宿迁 "
        "杭州 宁波 温州 嘉兴 湖州 绍兴 金华 衢州 台州 丽水 合肥 芜湖 淮南 马鞍山 滁州 宿州 六安 厦门 南昌 济南 青岛 淄博 "
        "东营 烟台 潍坊 泰安 威海 临沂 德州 菏泽 郑州 洛阳 新乡 濮阳 南阳 商丘 武汉 宜昌 长沙 株洲 衡阳 常德 广州 深圳 珠海 "
        "佛山 东莞 中山 重庆 成都 绵阳 遂宁 宜宾 贵阳 遵义 昆明 玉溪 西安 咸阳 渭南"
    ).split()),
    "pupu": frozenset("福州 厦门 深圳 广州 武汉 成都 佛山 福清 泉州 东莞 珠海".split()),
    "qixian": frozenset("北京 天津 廊坊 上海 广州 深圳 佛山 武汉".split()),
}

PLATFORM_CATEGORY_FACTORS = {
    "xiaoxiang": {"新鲜蔬菜": 0.96, "蛋品": 0.95, "肉禽蛋": 0.98},
    "dingdong": {"豆制品与菌菇": 0.96, "水产海鲜": 0.97},
    "hema": {"水产海鲜": 1.08, "肉禽蛋": 1.06, "蛋品": 1.02},
    "pupu": {"新鲜蔬菜": 0.94, "豆制品与菌菇": 0.96, "厨房常备调料": 0.96},
    "qixian": {"肉禽蛋": 0.94, "水产海鲜": 0.95, "蛋品": 0.97},
    "duoduo": {"新鲜蔬菜": 0.80, "蛋品": 0.82, "豆制品与菌菇": 0.84, "肉禽蛋": 0.86},
}
PriceOverrides = Mapping[tuple[PricePlatformId, str], PriceObservation]
_MAX_FINITE_PRICE = Decimal(str(sys.float_info.max))


@dataclass(frozen=True)
class PackSpec:
    size: float
    unit: str
    container: str = ""

    @property
    def label(self) -> str:
        quantity = f"{self.size:g}{self.unit}"
        return f"{quantity}/{self.container}" if self.container else quantity


# Canonical name and retail names, alongside the usual pack sold as one SKU.
_RETAIL_PRODUCTS = {
    "pork_belly": (PackSpec(350, "g", "盒"), ("五花肉", "带皮五花肉", "猪五花肉", "去皮五花肉")),
    "pork_ribs": (PackSpec(400, "g", "盒"), ("猪精肋排", "猪精肋排(剁段)", "猪肋排", "精肋排", "猪排骨", "排骨")),
    "pork_loin": (PackSpec(300, "g", "盒"), ("猪里脊肉", "猪里脊", "里脊肉")),
    "minced_pork": (PackSpec(300, "g", "盒"), ("猪瘦肉末", "猪肉末", "猪肉馅")),
    "beef_brisket": (PackSpec(500, "g", "盒"), ("牛腩", "谷饲牛腩块", "牛腩块")),
    "beef_tenderloin": (PackSpec(300, "g", "盒"), ("牛里脊", "牛里脊/上脑", "牛里脊肉", "黄牛里脊", "黄牛里脊肉")),
    "beef_roll": (PackSpec(250, "g", "盒"), ("肥牛卷", "肥牛片", "牛肉卷", "原切肥牛卷", "胸腩肥牛卷")),
    "chicken_wings": (PackSpec(500, "g", "袋"), ("鸡中翅", "鸡翅中", "鸡翅")),
    "chicken_thigh": (PackSpec(400, "g", "盒"), ("去骨鸡腿肉", "鸡腿肉")),
    "chicken_breast": (PackSpec(400, "g", "盒"), ("鸡胸肉", "鸡胸肉丁", "鸡胸肉片", "去皮鸡胸肉", "鸡大胸")),
    "egg": (PackSpec(6, "个", "盒"), ("鸡蛋", "鲜鸡蛋", "鲜蛋", "土鸡蛋")),
    "quail_egg": (PackSpec(10, "个", "盒"), ("鹌鹑蛋", "熟鹌鹑蛋")),
    "preserved_egg": (PackSpec(6, "个", "盒"), ("皮蛋", "松花蛋", "鸭皮蛋", "无铅皮蛋")),
    "salted_egg_yolk": (PackSpec(140, "g", "袋"), ("咸蛋黄", "咸鸭蛋黄", "生咸蛋黄", "生咸鸭蛋黄")),
    "pressed_egg": (PackSpec(150, "g", "袋"), ("鸡蛋干", "原味鸡蛋干")),
    "ham_sausage": (PackSpec(200, "g", "盒"), ("精肉火腿", "精肉火腿/午餐肉", "午餐肉")),
    "cantonese_sausage": (PackSpec(200, "g", "袋"), ("广式腊肠", "广味腊肠", "广式香肠", "腊肠")),
    "pork_meatballs": (PackSpec(300, "g", "袋"), ("猪肉丸", "冷冻猪肉丸", "猪肉丸子")),
    "sea_bass": (PackSpec(500, "g", "份"), ("鲈鱼", "鲜活加州鲈鱼(开背)", "加州鲈鱼")),
    "crucian_carp": (PackSpec(400, "g", "份"), ("鲫鱼", "鲜活鲫鱼")),
    "grass_carp": (PackSpec(500, "g", "份"), ("草鱼块", "草鱼段", "鲜切草鱼块", "草鱼")),
    "basa_fillet": (PackSpec(400, "g", "袋"), ("巴沙鱼柳", "巴沙鱼", "冷冻巴沙鱼柳", "无刺巴沙鱼柳")),
    "fresh_prawns": (PackSpec(300, "g", "份"), ("鲜虾", "鲜活基围虾/罗氏虾", "基围虾", "罗氏虾")),
    "river_shrimp": (PackSpec(250, "g", "份"), ("河虾", "鲜河虾", "鲜活河虾")),
    "shrimp_meat": (PackSpec(250, "g", "袋"), ("虾仁", "鲜冻大虾仁", "大虾仁")),
    "dried_shrimp_skin": (PackSpec(50, "g", "罐"), ("虾皮", "干虾皮", "淡干虾皮", "淡晒虾皮")),
    "dried_scallop": (PackSpec(50, "g", "袋"), ("干贝", "瑶柱", "干瑶柱")),
    "soft_tofu": (PackSpec(350, "g", "盒"), ("嫩豆腐", "内酯豆腐")),
    "firm_tofu": (PackSpec(350, "g", "盒"), ("老豆腐", "北豆腐", "卤水豆腐", "硬豆腐")),
    "dried_tofu": (PackSpec(200, "g", "袋"), ("豆干", "香干", "豆腐干", "五香豆干", "五香豆腐干")),
    "tofu_sheet": (PackSpec(250, "g", "袋"), ("干豆腐", "千张", "百叶", "鲜豆皮", "豆皮")),
    "tomato": (PackSpec(500, "g", "份"), ("番茄", "沙瓤番茄", "西红柿", "沙瓤西红柿")),
    "potato": (PackSpec(500, "g", "份"), ("土豆", "黄心土豆", "马铃薯")),
    "lettuce": (PackSpec(300, "g", "份"), ("生菜", "球生菜/罗马生菜", "球生菜", "罗马生菜")),
    "cabbage": (PackSpec(500, "g", "份"), ("包菜", "牛心包菜", "圆白菜", "卷心菜")),
    "napa_cabbage": (PackSpec(500, "g", "份"), ("大白菜", "黄心白菜")),
    "carrot": (PackSpec(500, "g", "份"), ("胡萝卜",)),
    "white_radish": (PackSpec(500, "g", "份"), ("白萝卜", "长白萝卜")),
    "onion": (PackSpec(500, "g", "份"), ("洋葱", "紫皮洋葱", "红洋葱", "黄洋葱", "黄皮洋葱")),
    "large_scallion": (PackSpec(200, "g", "份"), ("大葱", "铁杆大葱")),
    "broccoli": (PackSpec(300, "g", "份"), ("西兰花",)),
    "cauliflower": (PackSpec(500, "g", "份"), ("花菜", "菜花", "花椰菜", "松花菜", "散花菜")),
    "baby_napa_cabbage": (PackSpec(500, "g", "袋"), ("娃娃菜", "小娃娃菜", "黄心娃娃菜")),
    "eggplant": (PackSpec(400, "g", "份"), ("茄子", "长茄子", "紫长茄", "紫线茄")),
    "chives": (PackSpec(250, "g", "份"), ("韭菜", "青韭菜", "绿色韭菜")),
    "chinese_lettuce": (PackSpec(300, "g", "份"), ("油麦菜", "云南油麦菜")),
    "bok_choy": (PackSpec(300, "g", "份"), ("上海青", "油菜", "小油菜", "青梗小白菜")),
    "choy_sum": (PackSpec(300, "g", "份"), ("菜心", "广东菜心", "广式菜心", "油菜心")),
    "winter_melon": (PackSpec(800, "g", "份"), ("冬瓜", "鲜切冬瓜", "切片冬瓜")),
    "loofah": (PackSpec(400, "g", "份"), ("丝瓜", "嫩丝瓜", "有棱丝瓜", "棱角丝瓜")),
    "bitter_melon": (PackSpec(400, "g", "份"), ("苦瓜", "凉瓜", "青苦瓜")),
    "cucumber": (PackSpec(400, "g", "份"), ("黄瓜",)),
    "screw_pepper": (PackSpec(200, "g", "份"), ("螺丝椒",)),
    "green_pepper": (PackSpec(250, "g", "份"), ("青尖椒", "尖椒", "青椒", "青辣椒")),
    "bird_eye_chili": (PackSpec(50, "g", "盒"), ("小米辣", "小米椒", "鲜小米椒")),
    "cilantro": (PackSpec(100, "g", "份"), ("香菜", "芫荽")),
    "lotus_root": (PackSpec(400, "g", "份"), ("莲藕", "脆莲藕")),
    "chinese_yam": (PackSpec(400, "g", "份"), ("山药", "铁棍山药", "淮山")),
    "lipu_taro": (PackSpec(400, "g", "份"), ("荔浦芋头", "荔浦香芋", "槟榔芋", "荔浦芋头块")),
    "snow_peas": (PackSpec(200, "g", "份"), ("荷兰豆",)),
    "green_bean": (PackSpec(300, "g", "份"), ("豆角", "四季豆", "芸豆角", "白不老豆角")),
    "edamame": (PackSpec(300, "g", "袋"), ("毛豆仁", "青毛豆仁", "冷冻毛豆仁")),
    "mung_bean_sprouts": (PackSpec(300, "g", "袋"), ("绿豆芽", "银芽")),
    "spring_bamboo_shoot": (PackSpec(300, "g", "袋"), ("清水春笋", "清水笋片", "袋装春笋")),
    "sweet_corn": (PackSpec(400, "g", "份"), ("甜玉米", "水果甜玉米")),
    "lemon": (PackSpec(2, "个", "份"), ("柠檬", "黄柠檬")),
    "king_oyster_mushroom": (PackSpec(200, "g", "盒"), ("杏鲍菇",)),
    "button_mushroom": (PackSpec(200, "g", "盒"), ("口蘑", "白蘑菇", "白口蘑", "双孢菇", "白双孢菇")),
    "shimeji_mushroom": (PackSpec(150, "g", "盒"), ("白玉菇", "白玉菇/金针菇")),
    "enoki_mushroom": (PackSpec(150, "g", "袋"), ("金针菇", "白金针菇")),
    "shiitake": (PackSpec(300, "g", "盒"), ("鲜香菇", "香菇", "带根鲜香菇")),
    "dried_shiitake": (PackSpec(75, "g", "袋"), ("干香菇", "干小香菇")),
    "seaweed": (PackSpec(30, "g", "袋"), ("紫菜", "头水免洗紫菜")),
    "kelp_knots": (PackSpec(250, "g", "袋"), ("海带结", "鲜海带结", "盐渍海带结")),
    "vermicelli": (PackSpec(200, "g", "袋"), ("粉丝", "龙口绿豆粉丝", "绿豆粉丝")),
    "sweet_potato_noodles": (PackSpec(400, "g", "袋"), ("红薯粉条", "地瓜粉条", "纯红薯粉条", "粉条")),
    "konjac_knots": (PackSpec(250, "g", "袋"), ("魔芋结", "魔芋丝结", "魔芋粉丝结")),
    "rice": (PackSpec(1000, "g", "袋"), ("大米", "生大米", "粳米", "东北粳米", "东北大米")),
    "dry_noodles": (PackSpec(500, "g", "袋"), ("挂面", "细挂面", "宽挂面", "干面条", "龙须面", "龙须挂面")),
    "fresh_noodles": (PackSpec(500, "g", "袋"), ("鲜面条", "鲜面", "手擀面", "手擀式鲜面", "湿面条", "湿切面")),
    "kimchi": (PackSpec(400, "g", "袋"), ("辣白菜", "泡菜", "韩式泡菜", "韩式辣白菜")),
    "pickled_mustard": (PackSpec(80, "g", "袋"), ("榨菜", "榨菜丝")),
    "preserved_vegetables": (PackSpec(200, "g", "袋"), ("外婆菜", "湘西外婆菜", "湘味外婆菜", "农家外婆菜")),
    "pickled_long_bean": (PackSpec(250, "g", "袋"), ("酸豆角", "泡豆角", "酸豇豆")),
    "northeast_sauerkraut": (PackSpec(500, "g", "袋"), ("东北酸菜", "东北酸白菜", "东北酸菜丝")),
    "pickled_snow_mustard": (PackSpec(150, "g", "袋"), ("雪菜", "腌雪里蕻", "雪菜末")),
    "preserved_mustard_greens": (PackSpec(150, "g", "袋"), ("梅菜", "甜梅菜", "惠州甜梅菜")),
    "goji_berry": (PackSpec(100, "g", "袋"), ("枸杞", "枸杞子", "干枸杞")),
    "butter": (PackSpec(100, "g", "块"), ("无盐黄油", "黄油", "淡味黄油")),
    "scallion": (PackSpec(200, "g", "袋"), ("小葱", "香葱")),
    "garlic": (PackSpec(200, "g", "袋"), ("大蒜子", "大蒜")),
    "ginger": (PackSpec(200, "g", "袋"), ("生姜",)),
    "cooking_oil": (PackSpec(500, "ml", "瓶"), ("食用油",)),
    "light_soy": (PackSpec(500, "ml", "瓶"), ("生抽",)),
    "dark_soy": (PackSpec(500, "ml", "瓶"), ("老抽",)),
    "vinegar": (PackSpec(500, "ml", "瓶"), ("香醋",)),
    "white_rice_vinegar": (PackSpec(500, "ml", "瓶"), ("白米醋", "白醋")),
    "cooking_wine": (PackSpec(500, "ml", "瓶"), ("料酒", "烹饪黄酒")),
    "steamed_fish_soy": (PackSpec(500, "ml", "瓶"), ("蒸鱼豉油",)),
    "oyster_sauce": (PackSpec(200, "g", "袋"), ("蚝油",)),
    "salt": (PackSpec(200, "g", "袋"), ("食用盐",)),
    "sugar": (PackSpec(200, "g", "袋"), ("白砂糖",)),
    "rock_sugar": (PackSpec(200, "g", "袋"), ("黄冰糖", "冰糖")),
    "corn_starch": (PackSpec(200, "g", "袋"), ("玉米淀粉",)),
    "potato_starch": (PackSpec(250, "g", "袋"), ("土豆淀粉", "马铃薯淀粉")),
    "ketchup": (PackSpec(200, "g", "袋"), ("番茄酱",)),
    "doubanjiang": (PackSpec(200, "g", "袋"), ("郫县豆瓣酱", "豆瓣酱")),
    "gochujang": (PackSpec(200, "g", "盒"), ("韩式辣酱", "韩式辣椒酱")),
    "black_pepper": (PackSpec(35, "g", "瓶"), ("黑胡椒", "黑胡椒碎", "研磨黑胡椒", "黑胡椒粉")),
    "pepper_salt": (PackSpec(40, "g", "瓶"), ("椒盐", "椒盐粉", "花椒盐")),
    "soybean_paste": (PackSpec(200, "g", "瓶"), ("黄豆酱", "原味黄豆酱", "大豆酱")),
    "curry_block": (PackSpec(100, "g", "盒"), ("咖喱块", "咖喱料块")),
    "pickled_chili": (PackSpec(200, "g", "袋"), ("泡椒", "泡小米辣", "野山椒")),
    "chopped_chili": (PackSpec(210, "g", "瓶"), ("剁椒", "红剁椒", "剁辣椒")),
    "fermented_black_beans": (PackSpec(100, "g", "袋"), ("豆豉", "阳江豆豉", "黑豆豉")),
    "wood_ear": (PackSpec(50, "g", "袋"), ("干黑木耳", "干木耳")),
    "fried_peanuts": (PackSpec(100, "g", "袋"), ("花生米", "酒鬼花生米")),
    "cola": (PackSpec(330, "ml", "罐"), ("可乐", "含糖可乐")),
}
RETAIL_PACK_SPECS = {ingredient_id: product[0] for ingredient_id, product in _RETAIL_PRODUCTS.items()}
_INGREDIENT_ALIASES = {alias: names[0] for _, names in _RETAIL_PRODUCTS.values() for alias in names}
_PRODUCT_IDS = {names[0]: ingredient_id for ingredient_id, (_, names) in _RETAIL_PRODUCTS.items()}
# Fallback for new retail products when an ingredient has no recipe-level reference price.
_REFERENCE_PRICES_PER_GRAM = {
    "beef_tenderloin": 0.082,
    "bitter_melon": 0.014,
    "cantonese_sausage": 0.090,
    "chinese_yam": 0.020,
    "chopped_chili": 0.035,
    "cilantro": 0.030,
    "crucian_carp": 0.033,
    "dried_scallop": 0.360,
    "dried_shiitake": 0.160,
    "edamame": 0.024,
    "fermented_black_beans": 0.070,
    "firm_tofu": 0.010,
    "gochujang": 0.048,
    "goji_berry": 0.160,
    "grass_carp": 0.034,
    "green_pepper": 0.016,
    "kelp_knots": 0.019,
    "konjac_knots": 0.018,
    "lipu_taro": 0.023,
    "mung_bean_sprouts": 0.012,
    "napa_cabbage": 0.008,
    "northeast_sauerkraut": 0.014,
    "pickled_long_bean": 0.025,
    "pickled_mustard": 0.045,
    "pickled_snow_mustard": 0.030,
    "pork_loin": 0.042,
    "pork_meatballs": 0.043,
    "potato_starch": 0.025,
    "preserved_mustard_greens": 0.043,
    "preserved_vegetables": 0.039,
    "pressed_egg": 0.039,
    "river_shrimp": 0.092,
    "screw_pepper": 0.016,
    "spring_bamboo_shoot": 0.023,
    "tofu_sheet": 0.024,
}
_CATEGORY_PACKS = {
    "肉禽蛋": PackSpec(400, "g", "盒"),
    "水产海鲜": PackSpec(300, "g", "份"),
    "新鲜蔬菜": PackSpec(400, "g", "份"),
    "豆制品与菌菇": PackSpec(200, "g", "盒"),
    "厨房常备调料": PackSpec(200, "g", "袋"),
}
# Factors convert to grams, millilitres, or counts.
_UNITS = {
    "g": ("g", 1), "克": ("g", 1), "kg": ("g", 1000), "千克": ("g", 1000), "公斤": ("g", 1000), "斤": ("g", 500), "两": ("g", 50),
    "ml": ("ml", 1), "毫升": ("ml", 1), "l": ("ml", 1000), "升": ("ml", 1000),
    "个": ("个", 1), "颗": ("个", 1), "枚": ("个", 1), "只": ("个", 1),
}
_CONTAINER_UNITS = "盒包袋份瓶罐把条根"
# Approximate weight per piece, keyed by the canonical ingredient name.
_STOCK_GRAMS_PER_PIECE = {
    "番茄": 160, "鸡蛋": 50, "土豆": 200, "洋葱": 200, "胡萝卜": 150, "黄瓜": 200,
    "茄子": 220, "青尖椒": 60, "螺丝椒": 50, "柠檬": 90, "玉米": 250, "甜玉米": 250,
}


def ingredient_key(name: str, ingredient_id: str | None = None) -> str:
    key = re.sub(r"\s+", "", normalize("NFKC", name)).casefold()
    if ingredient_id in _RETAIL_PRODUCTS:
        return _RETAIL_PRODUCTS[ingredient_id][1][0]
    return _INGREDIENT_ALIASES.get(key, key)


def _unit_info(unit: str) -> tuple[str, int]:
    clean = normalize("NFKC", unit).strip().casefold()
    return _UNITS.get(clean, (clean, 1))


def _stock_measure(canonical: str, unit: str) -> tuple[str, int]:
    base, factor = _unit_info(unit)
    if base in {"根", "条"}:
        base = "个"
    if base == "个" and canonical in _STOCK_GRAMS_PER_PIECE:
        return "g", factor * _STOCK_GRAMS_PER_PIECE[canonical]
    return base, factor


def convert_amount(amount: float, from_unit: str, to_unit: str) -> float | None:
    from_base, from_factor = _unit_info(from_unit)
    to_base, to_factor = _unit_info(to_unit)
    return amount * from_factor / to_factor if from_base == to_base else None


_DISH_SUBSTITUTES = {
    "牛腩": ("去骨鸡腿肉", "猪里脊肉"),
    "猪精肋排": ("鸡中翅", "去骨鸡腿肉"),
    "鲜虾": ("虾仁", "嫩豆腐"),
    "鲈鱼": ("巴沙鱼柳", "嫩豆腐"),
    "肥牛卷": ("五花肉", "猪里脊肉"),
    "鸡中翅": ("去骨鸡腿肉",),
    "西兰花": ("包菜", "油麦菜"),
    "杏鲍菇": ("白玉菇", "金针菇"),
    "荷兰豆": ("黄瓜", "包菜"),
}
_SUBSTITUTE_REFERENCES = {
    "巴沙鱼柳": IngredientItem(ingredient_id="basa_fillet", name="巴沙鱼柳", category="水产海鲜", amount=400, ref_price_per_unit=0.032),
    "鸡胸肉": IngredientItem(ingredient_id="chicken_breast", name="鸡胸肉", category="肉禽蛋", amount=400, ref_price_per_unit=0.029),
}


def ingredient_search_keyword(name: str) -> str:
    return re.split(r"[/／(（]", name, maxsplit=1)[0].strip()


def substitute_ingredients(item: MergedGroceryItem, catalog: Mapping[str, IngredientItem]) -> Iterator[IngredientItem]:
    source = ingredient_key(item.name, item.ingredient_id)
    seen = {source}
    for name in (*_DISH_SUBSTITUTES.get(source, ()), *item.substitutes):
        name = name.strip()
        key = ingredient_key(name)
        if not key or key in seen:
            continue
        seen.add(key)
        reference = catalog.get(key) or _SUBSTITUTE_REFERENCES.get(key)
        if reference:
            yield reference.model_copy(update={"name": name})
        else:
            yield IngredientItem(ingredient_id=_PRODUCT_IDS.get(key, key), name=name, category=item.category, amount=1, unit=item.unit)


def _size_in_unit(pack_spec: PackSpec, unit: str) -> Decimal | None:
    pack_base, pack_factor = _unit_info(pack_spec.unit)
    base, factor = _unit_info(unit)
    if pack_base != base:
        return None
    return Decimal(str(pack_spec.size)) * pack_factor / factor


def infer_pack_spec(ingredient: IngredientItem) -> PackSpec:
    product_id = _PRODUCT_IDS.get(ingredient_key(ingredient.name, ingredient.ingredient_id))
    spec = RETAIL_PACK_SPECS.get(product_id or "")
    if spec and _size_in_unit(spec, ingredient.unit) is not None:
        return spec
    base_unit, _ = _unit_info(ingredient.unit)
    if base_unit == "g":
        return _CATEGORY_PACKS[ingredient.category]
    if base_unit == "ml":
        return PackSpec(500, "ml", "瓶")
    if base_unit == "个":
        return PackSpec(1, "个")
    return PackSpec(1, ingredient.unit)


_PLATFORM_PATTERN = re.compile(
    r"(?P<xiaoxiang>(?:美团)?小象(?:超市)?)|(?P<dingdong>叮咚(?:买菜)?)|(?P<hema>盒马(?:鲜生)?)"
    r"|(?P<pupu>朴朴(?:超市)?)|(?P<qixian>(?:京东)?七鲜(?:超市)?)|(?P<duoduo>拼多多买菜|多多(?:买菜)?)"
)
_NUMBER = r"[0-9]+(?:\.[0-9]+)?"
_RECEIPT_ITEM = re.compile(
    rf"(?P<name>[^\d¥]+?)\s*[:：]?\s*[（(]?\s*(?P<size>{_NUMBER})\s*"
    rf"(?P<unit>{'|'.join(_UNITS)}|[{_CONTAINER_UNITS}片块])\s*(?:[/／]\s*[{_CONTAINER_UNITS}片块])?\s*[)）]?\s*"
    rf"[:：]?\s*(?:实付\s*[:：]?\s*)?¥?\s*(?P<price>{_NUMBER})\s*(?:元|块钱?)?",
    re.IGNORECASE,
)


def parse_receipt_text(text: str, explicit_platform: PricePlatformId | None = None) -> tuple[PricePlatformId, list[PriceObservationCreate]]:
    normalized = normalize("NFKC", text)
    platform_match = _PLATFORM_PATTERN.search(normalized)
    platform = explicit_platform or (platform_match.lastgroup if platform_match else None) or "general"
    parsed: list[PriceObservationCreate] = []
    for line in re.split(r"[,;、\r\n]+", normalized):
        line = re.sub(r"^(?:\s*[0-9]+[.、)]\s*)", "", line.strip())
        line = _PLATFORM_PATTERN.sub("", line, count=1).strip(" \t:-")
        match = _RECEIPT_ITEM.fullmatch(line)
        if not match:
            continue
        name = ingredient_key(match["name"])
        try:
            observation = PriceObservationCreate(
                ingredient_name=name, platform_id=platform, pack_size=float(match["size"]),
                pack_unit=match["unit"].lower(), pack_price=float(match["price"]), source="receipt",
            )
        except ValidationError:
            continue
        parsed.append(observation)
    return platform, parsed


@dataclass(frozen=True)
class RetailPackQuote:
    pack_spec: PackSpec
    pack_price: float


class AffiliatePriceAdapter:
    """Extension point for authenticated, read-only quotes from an official affiliate API."""

    def __init__(self, api_keys: Mapping[PricePlatformId, str]) -> None:
        self._api_keys = api_keys

    def lookup(self, ingredient: IngredientItem, platform_id: PricePlatformId) -> RetailPackQuote | None:
        api_key = self._api_keys.get(platform_id, "").strip()
        if platform_id != "general" and api_key:
            return self.fetch_pack(ingredient, platform_id, api_key)
        return None

    def fetch_pack(self, ingredient: IngredientItem, platform_id: PricePlatformId, api_key: str) -> RetailPackQuote | None:
        """Platform adapters can override this method and return None when a quote is unavailable."""
        return None


@dataclass(frozen=True)
class IngredientPricing:
    unit_price: float
    pack_spec: PackSpec
    pack_price: float
    packs_needed: int
    pack_cost: float
    price_source: PriceSource
    calibration: PriceObservation | None = None

    @property
    def is_priced(self) -> bool:
        return self.pack_price > 0 and self.unit_price > 0

    def packs_for_quantity(self, amount: float, unit: str) -> int:
        size = _size_in_unit(self.pack_spec, unit)
        assert size is not None
        return _packs_needed(amount, size)

    def cost_for_quantity(self, amount: float, unit: str) -> float:
        return round(self.pack_price * self.packs_for_quantity(amount, unit), 2)

    def for_split_purchase(self, early: float, late: float, unit: str) -> IngredientPricing:
        packs_needed = self.packs_for_quantity(early, unit) + self.packs_for_quantity(late, unit)
        return replace(self, packs_needed=packs_needed, pack_cost=round(self.pack_price * packs_needed, 2))


def _packs_needed(amount: float, size_in_recipe_units: Decimal) -> int:
    return math.ceil(Decimal(str(amount)) / size_in_recipe_units)


def _calibration_for(
    ingredient: IngredientItem, platform_id: PricePlatformId, overrides: PriceOverrides, inferred_spec: PackSpec,
) -> tuple[RetailPackQuote, PriceObservation] | None:
    canonical = ingredient_key(ingredient.name, ingredient.ingredient_id)
    for key in (ingredient.ingredient_id, canonical):
        observation = overrides.get((platform_id, key))
        if observation is None:
            continue
        if not (
            MIN_CALIBRATION_PACK_VALUE <= observation.pack_size <= MAX_CALIBRATION_PACK_SIZE
            and MIN_CALIBRATION_PACK_VALUE <= observation.pack_price <= MAX_CALIBRATION_PACK_PRICE
        ):
            continue
        spec = PackSpec(observation.pack_size, observation.pack_unit)
        base_unit, _ = _unit_info(spec.unit)
        if _size_in_unit(spec, ingredient.unit) is None:
            stock_unit, stock_factor = _stock_measure(canonical, spec.unit)
            if stock_unit == "g" and _unit_info(ingredient.unit)[0] == "g":
                size, unit = float(Decimal(str(spec.size)) * stock_factor), stock_unit
            elif len(base_unit) == 1 and (base_unit in _CONTAINER_UNITS or base_unit == inferred_spec.container):
                size, unit = spec.size * inferred_spec.size, inferred_spec.unit
            else:
                continue
            if not math.isfinite(size):
                continue
            count_unit = normalize("NFKC", spec.unit).strip()
            container = count_unit if spec.size == 1 else f"{spec.size:g}{count_unit}"
            spec = PackSpec(size, unit, container)
        elif base_unit in {"g", "ml", "个"}:
            spec = PackSpec(spec.size, spec.unit, inferred_spec.container)
        return RetailPackQuote(spec, observation.pack_price), observation
    return None


def resolve_ingredient_pricing(
    ingredient: IngredientItem,
    amount: float,
    city_factor: float = 1.0,
    platform_id: PricePlatformId = "general",
    platform_multiplier: float = 1.0,
    overrides: PriceOverrides | None = None,
    affiliate_adapter: AffiliatePriceAdapter | None = None,
    market_category_factor: float = 1.0,
) -> IngredientPricing:
    """For reference estimates, platform_multiplier can include a city and platform category factor."""
    spec = infer_pack_spec(ingredient)
    calibrated = _calibration_for(ingredient, platform_id, overrides, spec) if overrides else None
    if calibrated is None and overrides and platform_id != "general":
        calibrated = _calibration_for(ingredient, "general", overrides, spec)
    quote, observation = calibrated if calibrated else (None, None)
    source: PriceSource = "user_calibrated" if quote else "reference_estimate"
    if quote is None and affiliate_adapter is not None:
        live_quote = affiliate_adapter.lookup(ingredient, platform_id)
        if live_quote and live_quote.pack_spec.size > 0 and math.isfinite(live_quote.pack_spec.size):
            if live_quote.pack_price > 0 and math.isfinite(live_quote.pack_price) and _size_in_unit(live_quote.pack_spec, ingredient.unit):
                quote, source = live_quote, "affiliate_api"

    if quote:
        spec = quote.pack_spec
    size_in_recipe_units = _size_in_unit(spec, ingredient.unit)
    assert size_in_recipe_units is not None
    reference_unit_price = ingredient.ref_price_per_unit
    if quote is None and not reference_unit_price:
        product_id = _PRODUCT_IDS.get(ingredient_key(ingredient.name, ingredient.ingredient_id), "")
        reference_unit_price = _REFERENCE_PRICES_PER_GRAM.get(product_id, 0.0) * (convert_amount(1, ingredient.unit, "g") or 0.0)
    unit_price = (
        quote.pack_price / float(size_in_recipe_units)
        if quote else reference_unit_price * city_factor * market_category_factor * platform_multiplier
    )
    pack_price = round(quote.pack_price if quote else unit_price * float(size_in_recipe_units), 2)
    packs_needed = _packs_needed(amount, size_in_recipe_units)
    return IngredientPricing(unit_price, spec, pack_price, packs_needed, round(pack_price * packs_needed, 2), source, observation)


def resolve_summary_pricing(
    ingredient: IngredientItem, amount: float, city_factor: float, overrides: PriceOverrides,
) -> IngredientPricing:
    summary = resolve_ingredient_pricing(ingredient, amount, city_factor, overrides=overrides)
    if summary.price_source == "reference_estimate" and overrides:
        for platform in SHOPPING_PLATFORMS:
            priced = resolve_ingredient_pricing(ingredient, amount, city_factor, platform, overrides=overrides)
            if priced.price_source == "user_calibrated":
                return priced
    return summary


def needs_purchase(item: MergedGroceryItem) -> bool:
    return not item.in_fridge and not item.is_pantry_staple and item.total_amount > 0


def available_on_platform(item: ReadyToCookOption, platform_id: PricePlatformId) -> bool:
    for platform in item.platforms:
        detected = _PLATFORM_PATTERN.search(platform)
        if platform == platform_id or (detected and detected.lastgroup == platform_id):
            return True
    return False


def build_agent_cart_export(req: AgentCartTaskRequest, grocery_resp: GroceryListResponse) -> AgentCartTaskExport:
    platform = next(quote for quote in grocery_resp.platform_quotes if quote.platform_id == req.target_platform)
    items: list[AgentCartItem] = []
    for item in grocery_resp.items:
        if not needs_purchase(item):
            continue
        label, packs_needed = item._platform_packs.get(req.target_platform, (item.pack_label, item.packs_needed))
        reference_pack_price = item.estimated_pack_cost / item.packs_needed if item.packs_needed else 0.0
        pack_price = item.platform_pack_prices.get(req.target_platform, reference_pack_price)
        limit = min(Decimal(str(pack_price)) * Decimal(str(req.price_tolerance_ratio)), _MAX_FINITE_PRICE)
        limit_in_cents = (limit * 100).to_integral_value(rounding=ROUND_DOWN)
        items.append(AgentCartItem(
            ingredient_id=item.ingredient_id, name=item.name, search_keyword=item.search_keyword,
            required_amount=item.total_amount, unit=item.unit, pack_label=label, packs_needed=packs_needed,
            max_acceptable_pack_price=float(limit_in_cents / 100),
            substitutes=item.substitutes, used_in_dishes=item.used_in_dishes,
        ))
    return AgentCartTaskExport(
        target_platform=req.target_platform, platform_name=platform.platform_name, servings=grocery_resp.servings,
        safety_notice="仅供本人购物使用。只在符合单包价格上限时加入购物车，到付款前停止，由本人核对并确认。",
        estimated_checkout_payable_total=platform.estimated_checkout_payable_total,
        items=items, ready_to_cook_items=[item for item in grocery_resp.ready_to_cook_items if available_on_platform(item, req.target_platform)],
    )
