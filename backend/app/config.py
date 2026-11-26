from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent / "data"
SEED_RECIPES_PATH = DATA_DIR / "seed_recipes.json"


@dataclass(frozen=True)
class PlatformMeta:
    platform_id: str
    platform_name: str
    jump_mode: str
    wx_app_id: str | None
    wx_path: str | None
    price_multiplier: float      # 相对公开基准均价的平台常见价格指数
    delivery_threshold: float    # 常见免基础运费或起送门槛（元）
    base_delivery_fee: float     # 未达免邮线时的基础配送费（元）
    relay_instruction: str


# 合规平台唤起配置（注：上线前可在环境变量替换最新公开小程序 AppID）
PLATFORM_PROFILES: tuple[PlatformMeta, ...] = (
    PlatformMeta(
        platform_id="xiaoxiang",
        platform_name="美团·小象超市",
        jump_mode="wx_miniprogram",
        wx_app_id=os.getenv("XIAOXIANG_WX_APPID", "wx9fe2a6e64c9b2e13"),
        wx_path="pages/index/index",
        price_multiplier=0.98,
        delivery_threshold=29.0,
        base_delivery_fee=3.0,
        relay_instruction="已自动复制精准买菜搜索词，即将打开「美团/小象超市」小程序，点击顶部搜索框粘贴即可极速加购。",
    ),
    PlatformMeta(
        platform_id="dingdong",
        platform_name="叮咚买菜",
        jump_mode="wx_miniprogram",
        wx_app_id=os.getenv("DINGDONG_WX_APPID", "wx1e113254eda17715"),
        wx_path="pages/home/index",
        price_multiplier=1.00,
        delivery_threshold=29.0,
        base_delivery_fee=3.5,
        relay_instruction="已自动复制精准买菜搜索词，即将打开「叮咚买菜」小程序，粘贴搜索即可加入购物车买单。",
    ),
    PlatformMeta(
        platform_id="hema",
        platform_name="盒马鲜生",
        jump_mode="app_scheme_or_clipboard",
        wx_app_id=None,
        wx_path=None,
        price_multiplier=1.06,
        delivery_threshold=39.0,
        base_delivery_fee=5.0,
        relay_instruction="已为您复制完整精简采购清单，由于盒马主阵地位于独立 App/支付宝，请切换至「盒马 App」粘贴清单逐项加购。",
    ),
)
