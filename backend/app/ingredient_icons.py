from __future__ import annotations

import base64
import re
from functools import lru_cache
from pathlib import Path


_ICON_DIR = Path(__file__).resolve().parent / "data" / "ingredient_icons"
_KEYWORDS_BY_SLUG = {
    "tomato": "番茄 西红柿 圣女果",
    "egg": "鸡蛋 鸭蛋 鹌鹑蛋 皮蛋 咸蛋 蛋",
    "greens": "青菜 油菜 生菜 菠菜 空心菜 上海青 小白菜 油麦菜 茼蒿 芥蓝 菜心 韭菜 苋菜",
    "cabbage": "白菜 娃娃菜 包菜 卷心菜 甘蓝",
    "broccoli": "西兰花 西蓝花 花菜 菜花",
    "pork": "五花肉 猪肉 里脊 肉末 肉丝 瘦肉 培根 火腿 香肠 腊肉",
    "ribs": "排骨 猪蹄 筒骨",
    "beef": "牛腩 牛肉 肥牛 牛腱 牛排 羊肉 羊排",
    "chicken": "鸡胸 鸡腿 鸡翅 鸡肉 鸭肉 鸡爪",
    "fish": "鱼 鲈鱼 三文鱼 鳕鱼 带鱼 鲫鱼 草鱼 黄鱼",
    "shrimp": "虾 虾仁 蟹 蛤 贝 鱿鱼 生蚝 扇贝 海鲜",
    "tofu": "豆腐 豆干 豆皮 腐竹 千张 素鸡",
    "potato": "土豆 马铃薯 红薯 地瓜 紫薯 芋头",
    "carrot": "胡萝卜",
    "radish": "白萝卜 青萝卜 萝卜",
    "eggplant": "茄子",
    "cucumber": "黄瓜 青瓜 丝瓜 苦瓜",
    "melon": "冬瓜 西葫芦 葫芦 佛手瓜",
    "pumpkin": "南瓜",
    "corn": "玉米",
    "mushroom": "香菇 金针菇 平菇 杏鲍菇 口蘑 木耳 银耳 菌 菇 蘑菇",
    "pepper": "青椒 彩椒 红椒 辣椒 小米辣 小米椒 尖椒 灯笼椒 线椒 泡椒",
    "onion": "洋葱",
    "scallion": "小葱 大葱 葱 大蒜 蒜 生姜 姜 香菜 芹菜 西芹",
    "beans": "豆角 四季豆 荷兰豆 毛豆 豌豆 豆芽 黄豆 蚕豆 豇豆",
    "lotus": "莲藕 藕 山药 竹笋 春笋 冬笋 莴笋 芦笋",
    "noodle": "面条 挂面 拉面 意面 米粉 粉丝 粉条 河粉 年糕 宽粉",
    "rice": "大米 米饭 小米 黑米 糙米 燕麦 杂粮 糯米 米",
    "dumpling": "饺子 水饺 馄饨 云吞 包子 馒头 汤圆 烧卖",
    "milk": "牛奶 酸奶 奶酪 芝士 奶油 黄油 豆浆 炼乳",
    "fruit": "苹果 香蕉 橙子 柠檬 草莓 葡萄 梨 桃 蓝莓 猕猴桃 西瓜 芒果 橘子 柚子 水果",
    "seasoning": "盐 酱油 生抽 老抽 蚝油 醋 料酒 糖 冰糖 油 花椒 八角 豆瓣酱 番茄酱 火锅底料 沙拉酱 芝麻酱 淀粉 调料",
}
# Longer, more specific words take precedence over generic substrings.
_KEYWORDS = sorted(
    ((keyword, slug) for slug, words in _KEYWORDS_BY_SLUG.items() for keyword in words.split()),
    key=lambda entry: len(entry[0]),
    reverse=True,
)


def match_ingredient_slug(name: str) -> str:
    for keyword, slug in _KEYWORDS:
        if keyword in name:
            return slug
    return "default"


def match_ingredient_media_ref(name: str) -> str:
    return f"collab-media://ing_{match_ingredient_slug(name)}"


@lru_cache(maxsize=64)
def load_ingredient_icon_b64(slug: str) -> tuple[str, str] | None:
    if not re.fullmatch(r"[A-Za-z0-9_]{1,32}", slug):
        return None
    try:
        data = (_ICON_DIR / f"{slug}.png").read_bytes()
    except FileNotFoundError:
        return None
    return "image/png", base64.b64encode(data).decode("ascii")
