from __future__ import annotations

import base64
import re
from functools import lru_cache
from pathlib import Path
from unicodedata import normalize


_ICON_DIR = Path(__file__).resolve().parent / "data" / "ingredient_icons"
_SLUG_ALIASES = {"pepper": "bell_pepper", "fruit": "apple"}
_KEYWORDS_BY_SLUG = {
    "tomato": "番茄 西红柿 圣女果",
    "fried_egg": "煎蛋 荷包蛋",
    "egg": "鸡蛋 鸭蛋 鹌鹑蛋 皮蛋 咸蛋 蛋",
    "spinach": "菠菜",
    "salad": "沙拉菜 混合生菜 盘子",
    "greens": "青菜 油菜 生菜 空心菜 上海青 小白菜 油麦菜 茼蒿 芥蓝 菜心 韭菜 苋菜 榨菜",
    "cabbage": "大白菜 白菜 娃娃菜",
    "round_cabbage": "包菜 卷心菜 甘蓝 紫甘蓝",
    "broccoli": "西兰花 西蓝花 花菜 菜花",
    "pork": "五花肉 猪肉 里脊 肉末 肉丝 瘦肉",
    "bacon": "培根 腊肉 咸肉",
    "ribs": "排骨 肋排 小排",
    "bone_meat": "猪蹄 筒骨 大骨 羊排",
    "steak": "牛排",
    "beef": "牛肉 牛腩 肥牛 牛腱 羊肉",
    "drumstick": "鸡腿 鸭腿 鸡琵琶腿 琵琶腿 鸡小腿 鸡上腿",
    "chicken": "鸡翅 鸡胸 鸡肉 鸭肉 鸡爪",
    "sausage": "香肠 火腿 烤肠 热狗",
    "fishball": "鱼丸 丸子 肉丸 牛筋丸 牛肉丸",
    "fish": "鱼 鲈鱼 三文鱼 鳕鱼 带鱼 鲫鱼 草鱼 黄鱼",
    "lobster": "小龙虾 龙虾",
    "crab": "螃蟹 蟹 大闸蟹",
    "squid": "鱿鱼 章鱼 墨鱼",
    "oyster": "生蚝 牡蛎 扇贝 蛤 花甲 贝 海鲜",
    "shrimp": "虾 虾仁 基围虾",
    "dried_tofu": "豆干 香干",
    "yuba": "腐竹 豆皮 千张 素鸡",
    "tofu": "豆腐 嫩豆腐 北豆腐",
    "sweet_potato": "红薯 地瓜 紫薯",
    "potato": "土豆 马铃薯",
    "carrot": "胡萝卜",
    "radish": "白萝卜 青萝卜 萝卜",
    "yam": "山药 芋头",
    "lotus": "莲藕 藕",
    "bamboo_shoot": "竹笋 春笋 冬笋 莴笋 芦笋",
    "eggplant": "茄子",
    "cucumber": "黄瓜 青瓜",
    "winter_melon": "冬瓜",
    "melon": "西葫芦 丝瓜 苦瓜 葫芦 佛手瓜",
    "pumpkin": "南瓜",
    "corn": "玉米",
    "shiitake": "香菇 花菇",
    "enoki": "金针菇",
    "wood_ear": "木耳 黑木耳 银耳",
    "king_oyster": "杏鲍菇 平菇",
    "mushroom": "口蘑 菌 菇 蘑菇",
    "kelp": "海带 紫菜",
    "chili": "小米辣 辣椒 小米椒 尖椒 线椒 泡椒 朝天椒",
    "bell_pepper": "青椒 彩椒 红椒 甜椒 灯笼椒",
    "onion": "洋葱",
    "garlic": "大蒜 蒜",
    "ginger": "生姜 姜",
    "celery": "芹菜 西芹 香菜",
    "scallion": "小葱 大葱 葱",
    "green_beans": "豆角 四季豆 豇豆",
    "bean_sprouts": "豆芽 黄豆芽 绿豆芽",
    "pea": "豌豆 荷兰豆 毛豆",
    "beans": "黄豆 红豆 绿豆 蚕豆 豆类",
    "avocado": "牛油果",
    "spaghetti": "意面 意大利面",
    "ramen": "拉面 方便面",
    "noodle": "面条 挂面 米粉 粉丝 粉条 河粉 宽粉 魔芋面 魔芋凉面 魔芋丝 筷子",
    "rice_cake": "年糕 魔芋",
    "rice": "大米 米饭 小米 黑米 糙米 燕麦 杂粮 糯米 米 碗 锅 勺子",
    "dumpling": "饺子 水饺 馄饨 云吞 包子 馒头 汤圆 烧卖",
    "croissant": "牛角包 可颂",
    "flatbread": "手抓饼 煎饼 烙饼 饼 菜板",
    "bread": "吐司 面包 肉桂面包 肉桂卷 肉桂包 欧包 贝果 法棍",
    "yogurt": "酸奶",
    "cheese": "奶酪 芝士",
    "butter": "黄油 奶油",
    "milk_box": "盒装奶 豆浆 豆奶 豆乳 豆漿 soymilk 椰奶 椰汁 果汁 苹果汁 饮料 茶饮料 抽纸 面巾纸 湿巾 厨房纸 厨房用纸 保鲜膜 锡纸 铝箔 烘焙纸 垃圾袋 密封袋 保鲜袋 一次性手套",
    "milk": "牛奶 炼乳",
    "green_apple": "青苹果",
    "apple": "苹果 水果",
    "banana": "香蕉",
    "orange": "橙子 橘子 砂糖橘 柚子",
    "lime": "青柠",
    "lemon": "柠檬",
    "strawberry": "草莓",
    "blueberry": "蓝莓",
    "grape": "葡萄 提子",
    "peach": "桃子 水蜜桃 桃",
    "watermelon": "西瓜",
    "cantaloupe": "哈密瓜 甜瓜 蜜瓜",
    "mango": "芒果",
    "pineapple": "菠萝 凤梨",
    "pear": "梨 雪梨",
    "cherry": "樱桃 车厘子",
    "kiwi": "猕猴桃 奇异果",
    "coconut": "椰子 椰青",
    "peanut": "花生 坚果",
    "chestnut": "板栗 栗子",
    "honey": "蜂蜜",
    "salt": "盐 糖 冰糖 花椒 八角 淀粉",
    "cooking_oil": "食用油 花生油 橄榄油 菜籽油 玉米油 葵花籽油 香油 芝麻油 辣椒油 洗洁精 洗衣液 矿泉水 油",
    "sauce_jar": "番茄酱 豆瓣酱 蚝油 老干妈 辣椒酱 沙拉酱 花生酱 芝麻酱 甜面酱 黄豆酱 果酱 腐乳 酱 调料罐 保鲜盒 水杯 保温杯 咖啡 牙膏 洗碗块",
    "hotpot": "火锅底料 汤底 红酸汤",
    "canned": "午餐肉 罐头 可乐 雪碧 啤酒 苏打水 苹果苏打 柑橘苏打 气泡水",
    "seasoning": "酱油 生抽 老抽 醋 料酒 调料",
    "default": (
        "热水壶 烧水壶 电水壶 恒温壶 开水壶 保温壶 茶壶 冷水壶 保温水壶 吸管杯 马克杯 玻璃杯 杯子 随行杯 "
        "桶装水 大桶水 农夫山泉 怡宝 矿泉水瓶 电饭煲 空气炸锅 咖啡机 榨汁机 厨房秤 砧板 菜刀 抹布 洗碗海绵 餐盒 "
        "洗发水 沐浴露 洗手液 护肤品 面膜 药品 冰袋 咖啡豆 蛋白粉"
    ),
}
# A product suffix breaks ties between equally long keywords, as in 草莓果酱.
_KEYWORDS = tuple(
    (keyword, slug) for slug, words in _KEYWORDS_BY_SLUG.items() for keyword in words.split()
) + (("soy milk", "milk_box"),)


def match_ingredient_slug(name: str) -> str:
    name = normalize("NFKC", name).casefold()
    matches = ((keyword, slug) for keyword, slug in _KEYWORDS if keyword in name)
    _, slug = max(matches, key=lambda match: (len(match[0]), name.endswith(match[0])), default=("", "default"))
    return slug


def match_ingredient_media_ref(name: str) -> str:
    return f"collab-media://ing_{match_ingredient_slug(name)}"


@lru_cache(maxsize=256)
def load_ingredient_icon_b64(slug: str) -> tuple[str, str] | None:
    if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", slug):
        return None
    slug = _SLUG_ALIASES.get(slug, slug)
    try:
        data = (_ICON_DIR / f"{slug}.png").read_bytes()
    except FileNotFoundError:
        return None
    return "image/png", base64.b64encode(data).decode("ascii")
