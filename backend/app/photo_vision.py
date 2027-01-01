from __future__ import annotations

import base64
import ctypes
import gc
import hashlib
import json
import logging
import math
import os
import re
import secrets
import sys
import threading
import time
import zlib
from collections import OrderedDict
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Literal, NotRequired, TypedDict
from unicodedata import normalize
from zipfile import BadZipFile

import httpx
import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageOps

from app import cutout_polish, dish_fast, dish_vision, fast_grocery, openai_agent, plate_matte, recipe_subject
from app.collector import _parse_ingredient
from app.fast_matte import fast_matte
from app.openai_agent import vision_item_key as _photo_ingredient_key
from app.photo_matte import closeup_mask, refine_mask, restore_package
from app.store import infer_fridge_defaults


_LOG = logging.getLogger(__name__)
# Serialize the whole local pipeline so waiting requests do not retain decoded images.
_MODEL_LOCK = threading.RLock()
_OPENAI_VISION_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="openai-vision")
_OPENAI_VISION_ADMISSION = threading.BoundedSemaphore(2)
_OCR_SUBJECT_BOX: ContextVar[tuple[int, int, int, int] | None] = ContextVar("ocr_subject_box", default=None)
_U2NET_SESSION = None
_U2NET_PATH: Path | None = None
_MOBILECLIP_SESSION = None
_MOBILECLIP_PATH: Path | None = None
# The slim Linux image uses glibc. Return free inference buffers between models on small workers.
_MALLOC_TRIM = getattr(ctypes.CDLL(None), "malloc_trim", None) if sys.platform == "linux" else None
_EMBEDDINGS_PATH = Path(__file__).resolve().parent / "data" / "ingredient_embeddings.npz"
_MAX_IMAGE_PIXELS = 4_000_000
_MAX_CUTOUT_PNG_BYTES = 220 * 1024
_MAX_HD_STICKER_PNG_BYTES = 240 * 1024
_ORIGINAL_IMAGE_CACHE: OrderedDict[str, tuple[str, bytes]] = OrderedDict()
_SOURCE_TOKEN_CACHE: OrderedDict[str, tuple[str, str, str, float, bytes]] = OrderedDict()
_ORIGINAL_IMAGE_LOCK = threading.Lock()
_MAX_ORIGINAL_IMAGES = 16
_MAX_ORIGINAL_IMAGE_BYTES = 600 * 1024
_LUT_6BIT = [round(round(z * 63 / 255) * 255 / 63) for z in range(256)] * 3 + list(range(256))
_MODES = {"fridge": 6, "recipe": 5}
_VISUAL_PRIOR_PENALTY = {
    **dict.fromkeys((
        "一次性手套", "湿巾", "抽纸", "垃圾袋", "密封袋", "冰袋", "保鲜膜", "烘焙纸", "锡纸",
        "洗发水", "沐浴露", "洗手液", "洗洁精", "洗衣液", "面膜", "护肤品", "牙膏", "药品", "矿泉水瓶",
    ), 0.075),
    **dict.fromkeys(("鸡精", "五香粉", "八角", "紫菜", "海带", "鹌鹑蛋", "鸭蛋", "皮蛋", "蛋白粉"), 0.060),
    **dict.fromkeys(("汤圆", "茶叶", "淀粉", "榨菜", "火锅底料", "红豆", "黄豆", "板栗", "红枣", "芋头"), 0.045),
}
_OCR_ALIASES = {
    "花生酱": ("四季宝", "skippy", "peanut butter"),
    "芝麻酱": ("麻酱", "sesame paste", "tahini"),
    "老干妈": ("油辣椒", "风味豆豉", "lao gan ma"),
    "生抽": ("味极鲜", "特级生抽", "light soy sauce"),
    "老抽": ("dark soy sauce",),
    "蚝油": ("oyster sauce", "上等耗油", "金标耗油", "海天耗油"),
    "沙拉酱": ("丘比", "蛋黄酱", "千岛酱", "mayonnaise"),
    "番茄酱": ("番茄沙司", "ketchup"),
    "豆瓣酱": ("郫县豆瓣", "郫县豆瓣酱"),
    "腐乳": ("豆腐乳",),
    "榨菜": ("乌江",),
    "香醋": ("镇江香醋",),
    "陈醋": ("老陈醋", "山西陈醋"),
    "炼乳": ("炼奶",),
    "咖喱块": ("咖喱", "百梦多"),
    "香油": ("芝麻油",),
    "酸奶": ("安慕希", "纯甄", "莫斯利安", "风味发酵乳", "风味酸乳", "发酵乳", "低温酸乳", "酸牛乳"),
    "牛奶": ("优诺", "鲜牛奶", "纯牛奶", "牛乳", "鲜牛乳", "巴氏杀菌乳", "巴氏杀菌牛乳", "巴氏杀菌鲜牛乳", "调制乳", "灭菌乳", "每日鲜语", "光明", "特仑苏", "金典"),
    "鸡琵琶腿": ("生鲜鸡琵琶腿", "琵琶腿", "鸡小腿", "鸡琵腿", "鸡琶腿", "chicken drumsticks", "chicken drumstick", "drumsticks", "drumstick", "drumsticys", "drumstics", "drumstcks"),
    "鸡胸肉": ("生鲜鸡胸肉", "鸡大胸", "鸡小胸", "chicken breast"),
    "鸡腿肉": ("无骨鸡腿肉", "去骨鸡腿肉", "鸡上腿"),
    "猪里脊": ("猪里脊肉", "小里脊", "猪通脊"),
    "番茄": ("圣女果", "小番茄", "西红柿"),
    "小葱": ("香葱",),
    "盐": ("食用盐", "食盐", "海盐", "精制盐", "加碘精制盐"),
    "红酸汤": ("玉梦红酸汤", "凯里红酸汤", "贵州红酸汤", "酸汤"),
    "豆腐": ("内酯豆腐", "嫩豆腐", "老豆腐", "北豆腐", "南豆腐", "卤水豆腐", "盒装豆腐", "绢豆腐", "千页豆腐"),
    "小米椒": ("小米辣", "鲜小米椒", "鲜小米辣"),
    "辣椒面": ("辣椒粉",),
    "猪肉梅干菜锅盔": ("梅干菜猪肉锅盔",),
    "肉桂面包": ("肉桂卷", "肉桂卷面包", "肉桂包", "肉桂吐司", "肉桂吐司面包"),
    "面包": ("欧包", "可颂", "吐司面包", "手撕面包"),
    "魔芋面": ("代餐魔芋面", "魔芋凉面", "魔芋丝"),
    "牛筋丸": ("牛肉丸", "潮汕牛筋丸", "手打牛筋丸"),
    "冻饺子": ("速冻水饺", "速冻饺子", "水饺", "手工水饺"),
    "苹果苏打": ("苹果苏打水", "苹果苏打气泡水", "苹果味苏打水", "苹果味苏打气泡水", "apple soda", "apple soda water"),
    "柑橘苏打": ("柑橘苏打水", "柑橘苏打气泡水", "柑橘味苏打水", "柑橘味苏打气泡水", "橘子苏打", "橘子苏打水", "citrus soda", "citrus soda water", "orange soda", "orange soda water"),
    "苏打水": ("气泡水", "苏打气泡水", "soda water"),
    "苹果汁": ("苹果nfc", "nfc苹果汁", "nfc果汁", "苹果原汁"),
    "白萝卜": ("白玉萝卜", "青萝卜"),
    "年糕": ("切片年糕", "水磨年糕", "宁波年糕"),
    "豆浆": ("醇豆浆", "豆奶", "豆乳", "豆浆饮料", "豆漿", "soy milk", "soymilk"),
    "椰奶": ("椰汁",),
    "芝士": ("干酪", "奶酪"),
    "淡奶油": ("稀奶油",),
    "锡纸": ("铝箔", "铝箔纸"),
    "厨房纸": ("厨房用纸", "厨房纸巾"),
    "抽纸": ("面巾纸",),
    "密封袋": ("保鲜袋", "自封袋"),
    "热水壶": ("电热水壶", "烧水壶", "电水壶", "恒温壶", "开水壶"),
    "水杯": ("杯子", "随行杯"),
    "吸管杯": ("带吸管杯",),
    "保温壶": ("保温水壶",),
    "茶壶": ("泡茶壶",),
    "油壶": ("喷油壶", "控油壶", "玻璃油壶"),
    "喷雾瓶": ("喷雾壶", "喷雾器"),
    "消毒液": ("消毒水", "消毒剂"),
    "酒精喷雾": ("75%酒精", "医用酒精", "消毒喷雾", "酒精消毒液"),
    "鼠标": ("无线鼠标", "有线鼠标"),
    "键盘": ("机械键盘", "无线键盘"),
    "桶装水": ("农夫山泉", "怡宝", "大桶水"),
    "矿泉水": ("饮用天然水", "饮用纯净水", "天然矿泉水", "饮用矿物质水"),
    "可乐": ("可口可乐", "百事可乐"),
}
_OCR_ALIAS_NAMES = {alias: name for name, aliases in _OCR_ALIASES.items() for alias in aliases}
_OCR_BRAND_ONLY_ALIASES = frozenset(("农夫山泉", "怡宝", "优诺", "光明", "丘比"))
_OCR_EXTRA_PRODUCTS = {
    **dict.fromkeys(("白醋", "菜籽油", "玉米油", "葵花籽油", "香醋", "豆浆", "红酸汤", "牛奶", "苹果苏打", "柑橘苏打", "苏打水", "苹果汁"), "瓶"),
    **dict.fromkeys(("鸡琵琶腿", "鸡胸肉", "鸡腿肉", "猪里脊", "魔芋面", "牛筋丸", "冻饺子", "年糕", "辣椒面", "芹菜碎"), "袋"),
    **dict.fromkeys(("锅盔", "猪肉梅干菜锅盔", "南瓜馒头", "肉桂面包", "面包"), "个"),
    "小米椒": "盒",
    "黄豆酱": "瓶",
    "蚝油": "瓶",
    "豆腐": "盒",
    "白萝卜": "根",
    "桶装水": "桶",
    "椰子水": "",
}
_CONTAINER_UNITS = {
    **dict.fromkeys((
        "水杯", "保温杯", "吸管杯", "马克杯", "玻璃杯", "杯子", "热水壶", "保温壶", "茶壶", "冷水壶",
        "保鲜盒", "收纳盒", "餐盒", "调料罐", "碗", "盘子", "厨房秤", "油壶", "鼠标", "键盘",
    ), "个"),
    **dict.fromkeys(("电饭煲", "空气炸锅", "咖啡机", "榨汁机"), "台"),
    "锅": "口",
    **dict.fromkeys(("矿泉水瓶", "喷雾瓶", "消毒液", "酒精喷雾"), "瓶"),
}
_HOUSEHOLD_PRODUCTS = _CONTAINER_UNITS.keys() | {
    "砧板", "菜板", "菜刀", "筷子", "勺子", "抹布", "洗碗海绵", "保鲜膜", "锡纸", "烘焙纸",
    "厨房纸", "抽纸", "垃圾袋", "密封袋", "一次性手套", "湿巾", "洗洁精", "洗碗块", "洗衣液",
    "洗发水", "沐浴露", "洗手液", "护肤品", "面膜", "牙膏", "药品", "冰袋",
}
_OCR_METADATA = re.compile(
    r"配料(?:表)?|营养(?:成分)?|生产(?:日期|商|厂家|企业|批号|地)|"
    r"(?:受|被)?委托(?:方|商|生产|加工)?|制造(?:商|企业)|经销(?:商|企业)|总经销|出品(?:商|方)|监制|"
    r"原?产地|保质期|(?:股份)?有限公司|地址|电话|热线|客服|网址|官网|邮编|"
    r"(?:产品|执行)?标准(?:号|代号)?|质量等级|许可证|"
    r"[贮储][存藏]|保存(?:方法|条件|方式)|开封后|"
    r"(?:食用|饮用|烹饪|加热|冲调)(?:方法|建议|提示|方式)|温馨提示|注意事项|"
    r"致敏(?:物质|原)?|过敏原|食品添加剂|固形物|氨基酸态氮"
)
_OCR_NUTRITION = re.compile(
    r"^\s*(?:蛋白质|(?:反式|饱和)?脂肪|碳水|能量|热量|膳食纤维|胆固醇|每\s*(?:100|份)|nrv\b|"
    r"(?:钠|钙|钾|铁|锌|维生素\s*[a-z]*)\s*[:\d])"
)
_OCR_QUALIFIERS = re.compile(r"原味|香甜|柔滑|特级|精选|风味|发酵|杀菌|添加|含量|低糖|低脂|无糖|零糖")
_OCR_NOISE = re.compile(
    r"正大食品|世界乒联|官方合作(?:伙伴)?|安心菜|生活饮用水|"
    r"非转基因(?:大豆|黄豆|菜籽|玉米|原料|有机)?|"
    r"(?:0|零|无|不)(?:添加|含)(?:[\u3400-\u9fff]{0,2}(?:蔗糖|白砂糖|白糖|砂糖|果糖|糖浆|糖|防腐剂|色素|香精|增稠剂|甜味剂|植脂末|反式脂肪酸?|卡路里|脂肪|盐))?|"
    r"(?:0|零|无|低)(?:蔗糖|白砂糖|白糖|反式脂肪酸?|脂肪|胆固醇|防腐剂|色素|香精)|"
    r"[\u3400-\u9fff]{1,4}(?<!净)含量\s*[≥>=:：]?\s*\d*(?:\.\d+)?%?|"
    r"[\u3400-\u9fff]{0,4}(?:自然|传统|古法|低温)发酵(?!乳)"
)
_OCR_PRODUCT_NAME = re.compile(
    r"[\u3400-\u9fff]{1,7}[腿翅胸排爪肚肝筋腱腩条片块丝丁馅丸饺包卷饼糕腐干皮竹汤煲粥面粉米线奶酪乳浆汁水茶咖酒醋油酱盐糖精料椒葱蒜姜菜瓜果豆菇菌笋藕薯芋蛋鱼虾蟹贝蛤蚝螺肉肠纸膜袋液膏盒罐杯壶]"
)
_OCR_HOUSEHOLD_SUFFIXES = tuple("盒壶杯锅碗盘袋膜纸机秤刀板布刷架桶瓶") + (
    "洗面奶", "沐浴露", "洗发水", "护手霜", "香皂", "牙膏",
)
_OCR_NEGATED_DISINFECTANT = re.compile(
    r"(?:无|不含有?|未含|零|0|不|未)\s*(?:添加)?\s*(?:75\s*%\s*)?"
    r"(?:医用酒精|酒精(?:消毒液|喷雾)?|消毒(?:液|水|剂|喷雾)?)"
)
_OCR_NON_HOUSEHOLD_WORD = re.compile(
    r"(?:^|[\u3400-\u9fff])(?:火锅|干锅|香锅|回锅|出锅|下锅|起锅|开锅|手机|主机|相机|生机|随机|开机|关机|待机|时机|良机)$|"
    r"^(?:每|开|拆|整|单|一|两|多|大|小|中|冷|热|冰|鲜|原|装)[瓶袋盒包杯碗桶罐盘]$|"
    r"^(?:大盘|拼盘|冷盘|果盘)$"
)
_OCR_PACKAGE_CONTAINER = re.compile(
    r"(?:[挤济]挤瓶|挤压瓶|挤瓶|玻璃瓶|塑料瓶|环保瓶|真空袋|铝箔袋|独立小?袋|包装袋|礼盒|彩盒|纸盒|包装盒|瓶罐|量贩桶|家庭桶)"
)
_OCR_GENERIC_LEGAL_CATEGORY = re.compile(
    r"(?:(?:半固态|固态|液态)?复合?调味料|调味料|调味酱|配料|原料|主料|辅料|调料|"
    r"(?:植物蛋白|碳酸|风味|果味|含乳|乳酸菌|固体|功能|运动)?饮料|"
    r"(?:酿造|配制)?食醋|汽水)"
)
_OCR_GENERIC_SUBTYPES = {
    "酱油": frozenset(("生抽", "老抽")),
    "面包": frozenset(("肉桂面包",)),
    "苏打水": frozenset(("苹果苏打", "柑橘苏打")),
    "果汁": frozenset(("苹果汁",)),
    "辣椒酱": frozenset(("老干妈",)),
}
_OCR_MEAT_CUTS = frozenset((
    "猪里脊", "五花肉", "排骨", "猪蹄", "肥牛", "牛腩", "鸡胸肉", "鸡琵琶腿", "鸡腿肉", "鸡腿", "鸡翅", "鸡爪",
))
# Keep punctuation and numbers as boundaries when joining fragments across OCR boxes.
_OCR_WORD = re.compile(r"[\u3400-\u9fff]+(?:nfc)?|nfc[\u3400-\u9fff]+|[a-z]+(?:[ -]+[a-z]+)*|[^\s\u3400-\u9fffa-z]+")
_OCR_UNITS = {
    "g": "克", "克": "克", "kg": "千克", "千克": "千克",
    "ml": "毫升", "mi": "毫升", "m1": "毫升", "毫升": "毫升", "l": "升", "升": "升", "枚": "个",
}
_OCR_AMOUNT_PATTERN = r"(\d+(?:\.\d+)?)\s*(千克|毫升|kg|ml|mi|m1|g|克|l|升|枚)(?![0-9a-z])"
_OCR_AMOUNT = re.compile(rf"(?<![0-9.a-z%/-]){_OCR_AMOUNT_PATTERN}")
_OCR_AMOUNT_LABEL = r"净含量|净重|规格|容量|net\s*wt|净量"
_OCR_LABELED_AMOUNT_PATTERN = r"(\d+(?:\.\d+)?)\s*(千克|毫升|kg|ml|mi|m1|g|克|l|i|升|枚)(?![0-9a-z])"
_OCR_LABELED_AMOUNT = re.compile(rf"(?:{_OCR_AMOUNT_LABEL})[\s:()]*{_OCR_LABELED_AMOUNT_PATTERN}")
_OCR_PARTIAL_AMOUNT = re.compile(
    rf"(?:({_OCR_AMOUNT_LABEL})[\s:()]*|(?<![0-9.a-z%/-]))"
    r"(\d+(?:\.\d+)?)\s*([mk毫千])?(?![0-9.a-z])"
)
_OCR_PARTIAL_UNITS = {"m": "毫升", "毫": "毫升", "k": "千克", "千": "千克"}
_OCR_JUICE_DETAIL = re.compile(r"\s*(?:100\s*%\s*|精选|纯)?(苹果|果汁)(?:含量)?(?:\s*[:≥]?\s*100\s*%)?\s*")
_OCR_APPLE_AMOUNT = re.compile(r"苹果\s*(?:净重|净含量)?\s*:?\s*\d+(?:\.\d+)?\s*(?:千克|克|kg|g|斤|个|颗|袋|盒)")
_RECIPE_DISH_TITLE = re.compile(r"[炒煎蒸炖焖烩拌][\u3400-\u9fff]+|红烧|清蒸|油炸|干锅|[汤羹煲炖焗]$")


class PhotoIngredient(TypedDict):
    name: str
    amount: float | None
    unit: str
    confidence: float
    kind: NotRequired[Literal["生活用品", "食材"]]
    production_date: NotRequired[str | None]
    expiry_date: NotRequired[str | None]
    expiry_source: NotRequired[Literal["printed", "calculated"] | None]
    shelf_life_days: NotRequired[int | None]
    box: NotRequired[list[int] | None]
    status: NotRequired[str]


def _find_model(filename: str) -> Path | None:
    configured = os.getenv("VISION_MODEL_DIR")
    folders = [Path("/app/models"), Path(__file__).resolve().parents[1] / "models"]
    if configured:
        folders.insert(0, Path(configured))
    return next((folder / filename for folder in folders if (folder / filename).is_file()), None)


def _mobileclip_model() -> Path | None:
    # The optimized graph also contains the complete vision head.
    return _find_model("mobileclip2_s0_vision.onnx") or _find_model("mobileclip2_s0_dishes_optimized.onnx")


def _session_options():
    import onnxruntime as ort

    options = ort.SessionOptions()
    # Keep small Linux workers single-threaded by default. Only parallelize
    # within one operator, and let idle threads sleep between photos.
    threads = os.getenv("VISION_CPU_THREADS", "3" if sys.platform == "darwin" else "1")
    options.intra_op_num_threads = min(int(threads), os.cpu_count() or 1) if threads in {"1", "2", "3", "4"} else 1
    if options.intra_op_num_threads > 1:
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    options.inter_op_num_threads = 1
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.enable_mem_pattern = False
    options.enable_cpu_mem_arena = False
    return options


def _release_package_reader() -> bool:
    clear = getattr(_package_reader, "cache_clear", None)
    info = getattr(_package_reader, "cache_info", None)
    if clear is None or (info is not None and not info().currsize):
        return False
    clear()
    return True


def _release_recipe_encoder() -> bool:
    global _MOBILECLIP_SESSION, _MOBILECLIP_PATH
    if _MOBILECLIP_SESSION is None:
        return False
    _MOBILECLIP_SESSION = _MOBILECLIP_PATH = None
    return True


def _release_u2net_session() -> bool:
    global _U2NET_SESSION, _U2NET_PATH
    if _U2NET_SESSION is None:
        return False
    _U2NET_SESSION = _U2NET_PATH = None
    return True


def _evict_for(target: Literal["u2net", "dish_fast", "mobileclip", "ocr"]) -> None:
    """Only the requested graph may stay warm, independently of the host allocator."""
    released = False
    if target != "mobileclip":
        released = _release_recipe_encoder() or released
    if target != "ocr":
        released = _release_package_reader() or released
    if target != "u2net":
        released = _release_u2net_session() or released
    if target != "dish_fast":
        released = dish_fast.release() or released
    if released:
        gc.collect(0)
        if _MALLOC_TRIM is not None:
            _MALLOC_TRIM(ctypes.c_size_t(0))


def _run_model(path: Path, inputs: Iterable[np.ndarray], *,
               enough: Callable[[np.ndarray], bool] | None = None) -> list[np.ndarray]:
    global _U2NET_PATH, _U2NET_SESSION, _MOBILECLIP_PATH, _MOBILECLIP_SESSION
    import onnxruntime as ort

    with _MODEL_LOCK:
        u2net = path.name in ("u2netp.onnx", "u2netp_recipe_256.onnx")
        optimized = path.name == "mobileclip2_s0_dishes_optimized.onnx"
        detailed = optimized or path.name == "mobileclip2_s0_dishes.onnx"
        mobileclip = detailed or path.name == "mobileclip2_s0_vision.onnx"
        # Cache only model parameters, never images. The default uses a
        # single slot for the optimized recipe encoder between quick requests.
        policy = os.getenv("VISION_CACHE_MOBILECLIP")
        keep_clip = mobileclip and (policy == "1" or (policy is None and optimized))
        trimmed = False
        if u2net:
            _evict_for("u2net")
        if u2net and path != _U2NET_PATH and _U2NET_SESSION is not None:
            _U2NET_SESSION = _U2NET_PATH = None
            trimmed = True
        if mobileclip:
            _evict_for("mobileclip")
        if mobileclip and (not keep_clip or path != _MOBILECLIP_PATH) and _MOBILECLIP_SESSION is not None:
            _MOBILECLIP_SESSION = _MOBILECLIP_PATH = None
            trimmed = True
        if trimmed:
            gc.collect(0)
            if _MALLOC_TRIM is not None:
                _MALLOC_TRIM(ctypes.c_size_t(0))
        session = _U2NET_SESSION if u2net else None
        if keep_clip:
            session = _MOBILECLIP_SESSION
        if session is None:
            options = _session_options()
            if optimized:
                options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_DISABLE_ALL
            session = ort.InferenceSession(str(path), sess_options=options, providers=["CPUExecutionProvider"])
            if u2net:
                _U2NET_SESSION, _U2NET_PATH = session, path
        try:
            input_name = session.get_inputs()[0].name
            output_name = "dish_features" if detailed else session.get_outputs()[0].name
            outputs = []
            for value in inputs:
                outputs.append(session.run([output_name], {input_name: value})[0])
                if enough is not None and len(outputs) == 1 and enough(outputs[0]):
                    break
            if keep_clip:
                _MOBILECLIP_SESSION, _MOBILECLIP_PATH = session, path
            return outputs
        except Exception:
            if keep_clip:
                _MOBILECLIP_SESSION = _MOBILECLIP_PATH = None
            raise
        finally:
            if not (u2net or keep_clip):
                del session
                # The recipe graph is released by reference counting. Collect
                # young cycles here and leave full-heap scans to Python.
                gc.collect(0 if detailed else 2)
            if _MALLOC_TRIM is not None:
                _MALLOC_TRIM(ctypes.c_size_t(0))


_REAL_RUN_MODEL = _run_model


_LEGACY_ORIGINAL_TTL_SECONDS = 600.0


def _cache_entry_parts(entry: Any) -> tuple[str | None, float | None, bytes]:
    if isinstance(entry, tuple):
        if len(entry) == 3:
            return entry[0], entry[1], entry[2]
        return entry[0], None, entry[1]
    return None, None, entry


def _drop_source_locked(token: str) -> None:
    owner, media_id, _, _, data = _SOURCE_TOKEN_CACHE.pop(token)
    # An older token must not remove a replacement or another live token's mirror.
    entry = _ORIGINAL_IMAGE_CACHE.get(media_id)
    if entry is not None:
        entry_owner, _, entry_data = _cache_entry_parts(entry)
        if entry_owner == owner and entry_data is data:
            if not any(o == owner and mid == media_id and blob is data
                       for o, mid, _, _, blob in _SOURCE_TOKEN_CACHE.values()):
                del _ORIGINAL_IMAGE_CACHE[media_id]


def _expire_sources_locked() -> None:
    now = time.monotonic()
    for token, (_, _, _, expires, _) in list(_SOURCE_TOKEN_CACHE.items()):
        if expires <= now:
            _drop_source_locked(token)
    for media_id, entry in list(_ORIGINAL_IMAGE_CACHE.items()):
        _, expires, _ = _cache_entry_parts(entry)
        if expires is not None and expires <= now:
            del _ORIGINAL_IMAGE_CACHE[media_id]


def _evict_originals_locked() -> None:
    mirrors = {(mid, owner, id(blob)) for owner, mid, _, _, blob in _SOURCE_TOKEN_CACHE.values()}
    legacy = {
        mid for mid, entry in _ORIGINAL_IMAGE_CACHE.items()
        if (parts := _cache_entry_parts(entry))[0] is None or (mid, parts[0], id(parts[2])) not in mirrors
    }
    while len(legacy) + len(_SOURCE_TOKEN_CACHE) > _MAX_ORIGINAL_IMAGES:
        if _ORIGINAL_IMAGE_CACHE and next(iter(_ORIGINAL_IMAGE_CACHE)) in legacy:
            evicted = _ORIGINAL_IMAGE_CACHE.popitem(last=False)[0]
            legacy.discard(evicted)
        elif _SOURCE_TOKEN_CACHE:
            _drop_source_locked(next(iter(_SOURCE_TOKEN_CACHE)))
        else:
            break


def _remember_original_locked(media_id: str, openid: str, data: bytes, *, expires_mono: float) -> None:
    if media_id.startswith("mt_"):
        return
    _ORIGINAL_IMAGE_CACHE[media_id] = (openid, expires_mono, data)
    _ORIGINAL_IMAGE_CACHE.move_to_end(media_id)
    _evict_originals_locked()


def store_original_source(
    media_id: str, data: bytes, *, openid: str, ttl_seconds: float = 600.0, deadline_mono: float | None = None,
) -> tuple[str, str]:
    """Issue an owner-bound credential. Only the monotonic deadline controls access."""
    if (not isinstance(openid, str) or not openid.strip() or not isinstance(media_id, str) or not media_id.strip()
            or not isinstance(data, bytes)
            or not 0 < len(data) <= _MAX_ORIGINAL_IMAGE_BYTES or not math.isfinite(ttl_seconds)
            or (deadline_mono is not None and not math.isfinite(deadline_mono))):
        raise ValueError("原图凭证参数无效。")
    token = secrets.token_urlsafe(24)
    digest = hashlib.sha256(data).hexdigest()
    with _ORIGINAL_IMAGE_LOCK:
        _expire_sources_locked()
        now_mono = time.monotonic()
        effective_deadline = now_mono + ttl_seconds
        if deadline_mono is not None:
            effective_deadline = min(effective_deadline, float(deadline_mono))
        remaining = effective_deadline - now_mono
        if remaining <= 0:
            return "", ""
        expires_at = datetime.now(timezone.utc) + timedelta(seconds=remaining)
        _SOURCE_TOKEN_CACHE[token] = (openid, media_id, digest, effective_deadline, data)
        if not media_id.startswith("mt_"):
            _remember_original_locked(media_id, openid, data, expires_mono=effective_deadline)
        else:
            _evict_originals_locked()
    return token, expires_at.isoformat()


def get_original_by_token_with_deadline(source_token: str, *, openid: str, media_id: str = "") -> tuple[bytes, float] | None:
    if (not isinstance(openid, str) or not openid.strip() or not isinstance(media_id, str)
            or not isinstance(source_token, str) or not source_token):
        return None
    with _ORIGINAL_IMAGE_LOCK:
        _expire_sources_locked()
        entry = _SOURCE_TOKEN_CACHE.get(source_token)
        if entry is None:
            return None
        owner, cached_media_id, _, expires, data = entry
        if owner != openid or (media_id and cached_media_id != media_id):
            return None
        if expires <= time.monotonic():
            _drop_source_locked(source_token)
            return None
        _SOURCE_TOKEN_CACHE.move_to_end(source_token)
        cached_entry = _ORIGINAL_IMAGE_CACHE.get(cached_media_id)
        if cached_entry is not None:
            c_owner, _, c_data = _cache_entry_parts(cached_entry)
            if c_owner == owner and c_data is data:
                _ORIGINAL_IMAGE_CACHE.move_to_end(cached_media_id)
        return data, expires


def get_original_by_token_with_ttl(source_token: str, *, openid: str, media_id: str = "") -> tuple[bytes, float] | None:
    found = get_original_by_token_with_deadline(source_token, openid=openid, media_id=media_id)
    if found is None:
        return None
    remaining = found[1] - time.monotonic()
    return (found[0], remaining) if remaining > 0 else None


def get_original_by_token(source_token: str, *, openid: str, media_id: str = "") -> bytes | None:
    found = get_original_by_token_with_deadline(source_token, openid=openid, media_id=media_id)
    return found[0] if found is not None else None


def discard_user_originals(openid: str) -> None:
    if not openid:
        return
    with _ORIGINAL_IMAGE_LOCK:
        for token, entry in list(_SOURCE_TOKEN_CACHE.items()):
            if entry[0] == openid:
                del _SOURCE_TOKEN_CACHE[token]
        for media_id, entry in list(_ORIGINAL_IMAGE_CACHE.items()):
            owner, _, _ = _cache_entry_parts(entry)
            if owner == openid:
                del _ORIGINAL_IMAGE_CACHE[media_id]


def cache_original_media(
    media_id: str, data: bytes, *, openid: str = "", ttl_seconds: float = _LEGACY_ORIGINAL_TTL_SECONDS,
    deadline_mono: float | None = None,
) -> None:
    """Keep compressed originals in memory only, bound to the original uploader and absolute monotonic deadline."""
    if (not media_id or media_id.startswith("mt_") or not data or len(data) > _MAX_ORIGINAL_IMAGE_BYTES
            or not math.isfinite(ttl_seconds) or ttl_seconds <= 0
            or (deadline_mono is not None and not math.isfinite(deadline_mono))):
        return
    with _ORIGINAL_IMAGE_LOCK:
        _expire_sources_locked()
        now_mono = time.monotonic()
        effective_deadline = now_mono + min(float(ttl_seconds), _LEGACY_ORIGINAL_TTL_SECONDS)
        if deadline_mono is not None:
            effective_deadline = min(effective_deadline, float(deadline_mono))
        if effective_deadline <= now_mono:
            return
        _remember_original_locked(media_id, openid, data, expires_mono=effective_deadline)


def get_original_media_with_deadline(media_id: str, *, openid: str | None = None) -> tuple[bytes, float] | None:
    with _ORIGINAL_IMAGE_LOCK:
        _expire_sources_locked()
        entry = _ORIGINAL_IMAGE_CACHE.get(media_id)
        if entry is None:
            return None
        owner, expires, data = _cache_entry_parts(entry)
        if openid is not None and (not owner or owner != openid):
            return None
        now_mono = time.monotonic()
        if expires is not None:
            if expires <= now_mono:
                del _ORIGINAL_IMAGE_CACHE[media_id]
                return None
            deadline = expires
        else:
            deadline = now_mono + _LEGACY_ORIGINAL_TTL_SECONDS
        _ORIGINAL_IMAGE_CACHE.move_to_end(media_id)
        return data, deadline


def get_original_media_with_ttl(media_id: str, *, openid: str | None = None) -> tuple[bytes, float] | None:
    found = get_original_media_with_deadline(media_id, openid=openid)
    if found is None:
        return None
    remaining = found[1] - time.monotonic()
    return (found[0], remaining) if remaining > 0 else None


def get_original_media(media_id: str, *, openid: str | None = None) -> bytes | None:
    found = get_original_media_with_deadline(media_id, openid=openid)
    return found[0] if found is not None else None


def discard_original_media(media_id: str) -> None:
    # A shared sticker can have independent source tokens for other uploaders.
    # Account deletion revokes only the departing user's tokens via discard_user_originals.
    with _ORIGINAL_IMAGE_LOCK:
        _ORIGINAL_IMAGE_CACHE.pop(media_id, None)


def _read_image(image_bytes: bytes) -> Image.Image:
    # Avoid decoding full-resolution images while an ONNX session is allocating inference buffers.
    with _MODEL_LOCK:
        try:
            with Image.open(BytesIO(image_bytes), formats=("JPEG", "PNG", "WEBP")) as image:
                if image.width * image.height > _MAX_IMAGE_PIXELS:
                    raise ValueError("图片像素过多，请缩小后再试。")
                image.draft("RGB", (960, 960))
                image.thumbnail((960, 960), Image.Resampling.LANCZOS)
                ImageOps.exif_transpose(image, in_place=True)
                has_alpha = "A" in image.getbands() or "transparency" in image.info
                return image.convert("RGBA" if has_alpha else "RGB")
        except (OSError, SyntaxError, Image.DecompressionBombError) as error:
            raise ValueError("无法读取图片。") from error


def _model_probability(rgb: Image.Image, path: Path) -> np.ndarray | None:
    side = 256 if path.name == "u2netp_recipe_256.onnx" else 320
    pixels = np.asarray(rgb.resize((side, side), Image.Resampling.BILINEAR), dtype=np.float32)
    pixels /= 255.0
    pixels -= np.array([0.485, 0.456, 0.406], dtype=np.float32)
    pixels /= np.array([0.229, 0.224, 0.225], dtype=np.float32)
    pixels = np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])
    output = _run_model(path, [pixels])[0][0, 0]
    low, high = float(output.min()), float(output.max())
    if not math.isfinite(high - low) or high - low < 1e-6:
        return None
    return (output - low) / (high - low)


def _model_mask(rgb: Image.Image, path: Path) -> Image.Image | None:
    normalized = _model_probability(rgb, path)
    if normalized is None:
        return None
    transition = np.clip((normalized - 0.18) / (0.62 - 0.18), 0.0, 1.0)
    alpha = (255 * transition**2 * (3 - 2 * transition)).astype(np.uint8)
    return Image.fromarray(alpha).resize(rgb.size, Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(0.6))


def _fusion_probability(
    rgb: Image.Image, pred: dish_fast.FastPrediction | None, attempted: set[str], *, parallel: bool, plated: bool,
    missing_soft_edges: bool = False,
) -> np.ndarray | None:
    """Use one additional graph at most, before any full-resolution refinement."""
    if attempted or getattr(pred, "alpha", None) is None:
        return None
    try:
        if not parallel:
            if not dish_fast._reliable_mask(pred.alpha, plated=plated):
                return None
            if not missing_soft_edges and not dish_fast.needs_matte_fusion(rgb, pred.alpha, plated=plated):
                return None
        path = _find_model("u2netp.onnx") if not plated else (
            _find_model("u2netp_recipe_256.onnx") or _find_model("u2netp.onnx")
        )
        if path is None:
            return None
        attempted.add("recipe" if path.name == "u2netp_recipe_256.onnx" else "u2net")
        # _run_model holds _MODEL_LOCK and calls _evict_for("u2net")
        # before allocating the session. Only the small FPN output survives.
        u2 = _model_probability(rgb, path)
        if u2 is not None and .01 < np.mean(u2 >= .45) < .97:
            return cutout_polish.fuse_fpn_u2net(pred.alpha, u2, rgb)
    except Exception as error:
        _LOG.warning("Optional U2NetP fusion unavailable (%s)", type(error).__name__)
    return None


def _border_mask(rgb: Image.Image) -> Image.Image:
    with _MODEL_LOCK:
        pixels = np.array(rgb, dtype=np.float32)
        border = np.concatenate((pixels[0], pixels[-1], pixels[:, 0], pixels[:, -1]))
        color = np.median(border, axis=0)
        spread = np.percentile(np.linalg.norm(border - color, axis=1), 70)
        tolerance = float(np.clip(spread + 14, 25, 70))
        pixels -= color
        similar = np.einsum("ijk,ijk->ij", pixels, pixels) <= tolerance**2
        del pixels
        # The padded rim connects all four sides. Flood fill leaves enclosed color matches as foreground.
        padded = np.pad(similar.astype(np.uint8), 1, constant_values=1)
        try:
            import cv2
        except ImportError:
            fallback = Image.fromarray(padded).copy()
            ImageDraw.floodfill(fallback, (0, 0), 2)
            padded = np.asarray(fallback)
        else:
            cv2.setNumThreads(1)
            cv2.floodFill(padded, None, (0, 0), 2, flags=4)
        connected = padded[1:-1, 1:-1] == 2
        return Image.fromarray(np.where(connected, 0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(0.8))


def _usable_mask(alpha: Image.Image | np.ndarray) -> bool:
    return 0.03 <= np.mean(np.asarray(alpha) > 128) <= 0.97


def _refine_generated_mask(
    rgb: Image.Image, alpha: Image.Image, *, max_work: int = 448, min_contrast: float = 14.,
) -> Image.Image:
    """Keep the last usable segmentation if optional edge refinement fails."""
    try:
        refined = refine_mask(rgb, restore_package(rgb, alpha))
        if _usable_mask(refined):
            alpha = refined
        pixels = np.asarray(rgb, dtype=np.uint8)
        if min(rgb.size) >= 96 and float(pixels.std()) >= min_contrast:
            guided = cutout_polish.rgb_guided_alpha(
                pixels, np.asarray(alpha), max_work=max_work, low_cut=.26, high_cut=.70,
            )
            if _usable_mask(guided):
                alpha = Image.fromarray(guided, mode="L")
    except Exception as error:
        _LOG.warning("Generated mask refinement unavailable (%s)", type(error).__name__)
    return alpha


def _usable_cropped_mask(mask: Image.Image | np.ndarray) -> bool:
    """Tight crops can be entirely foreground, including rectangular packages."""
    pixels = np.asarray(mask)
    return bool(
        pixels.ndim == 2 and min(pixels.shape) >= 2 and pixels.dtype.kind in "uif"
        and np.isfinite(pixels).all() and pixels.min() >= 0 and pixels.max() <= 255
        and np.count_nonzero(pixels >= 96) >= 16
    )


def _valid_cutout(
    mask: Image.Image, bbox: tuple[int, int, int, int] | None, size: tuple[int, int], *,
    subject_box: tuple[int, int, int, int] | None = None,
) -> bool:
    """Check the polished crop against the original image, before adding a rim."""
    if bbox is None or not _usable_cropped_mask(mask):
        return False
    w, h = size
    x0, y0, x1, y1 = bbox
    if not (0 <= x0 < x1 <= w and 0 <= y0 < y1 <= h):
        return False
    foreground = np.asarray(mask) > 128
    density = float(foreground.mean())
    area = density * (x1 - x0) * (y1 - y0)
    minimum = .03 * w * h
    if subject_box is not None:
        left, top, right, bottom = subject_box
        if not (0 <= left < right <= w and 0 <= top < bottom <= h):
            return False
        # Polish can downsample the crop. Count actual foreground in the
        # intersection before the encoder recenters it and adds a white rim.
        mh, mw = foreground.shape
        sx, sy = mw / (x1 - x0), mh / (y1 - y0)
        ix0, iy0 = max(0, round((left - x0) * sx)), max(0, round((top - y0) * sy))
        ix1, iy1 = min(mw, round((right - x0) * sx)), min(mh, round((bottom - y0) * sy))
        if ix1 <= ix0 or iy1 <= iy0:
            return False
        minimum = .015 * (right - left) * (bottom - top)
        overlap = np.count_nonzero(foreground[iy0:iy1, ix0:ix1]) / (sx * sy)
        if overlap < max(16, minimum, .15 * area):
            return False
    return density >= .025 and max(16, minimum) <= area <= .97 * w * h


def _cutout_canvas(image: Image.Image, size: int, *, sticker: bool = False) -> Image.Image:
    subject_side = round(size * (0.78 if sticker else 0.88))
    scale = subject_side / max(image.size)
    width, height = (max(1, round(length * scale)) for length in image.size)
    canvas = Image.new("RGBA", (size, size))
    canvas.paste(image.resize((width, height), Image.Resampling.LANCZOS), ((size - width) // 2, (size - height) // 2))
    if sticker:
        try:
            bordered = cutout_polish.add_nosh_pro_sticker(canvas, border_ratio=0.030, shadow=True)
            if bordered is not canvas:
                return bordered
        except Exception as error:
            _LOG.warning("Sticker rim and shadow unavailable (%s)", type(error).__name__)
        # Flat graphics and installations without OpenCV retain the old framing.
        return _cutout_canvas(image, size)
    canvas.paste((0, 0, 0, 0), mask=canvas.getchannel("A").point([255] + [0] * 255))
    return canvas


def _png_bytes(image: Image.Image, *, strategy: int = -1, compress_level: int = 3) -> bytes:
    with BytesIO() as buffer:
        image.save(buffer, format="PNG", compress_level=compress_level, compress_type=strategy)
        return buffer.getvalue()


def _encode_generated_cutout(subject: Image.Image, side: int, *, fast: bool) -> tuple[bytes, bool, Image.Image]:
    """Keep generated stickers in truecolor, even on high-entropy packages."""
    # Use the HD budget for larger sources, including local fallback cutouts.
    if max(subject.size) >= 512:
        return _encode_hd_cutout(subject, start_side=512)
    while True:
        canvas = _cutout_canvas(subject, side, sticker=True)
        if fast:
            png = _png_bytes(canvas, strategy=zlib.Z_RLE, compress_level=1)
            if _MAX_CUTOUT_PNG_BYTES < len(png) <= _MAX_CUTOUT_PNG_BYTES * 1.18:
                png = _png_bytes(canvas)
        else:
            png = _png_bytes(canvas)
        if len(png) <= _MAX_CUTOUT_PNG_BYTES:
            return png, True, canvas
        # Resample the source, not the white rim or the shadow. Even uncompressed
        # 224px RGBA fits the cap, so the final lossless encode is bounded.
        if side <= 224:
            raise ValueError("Cutout exceeds PNG size limit")
        if not fast and side == 512:
            side = 448
        else:
            side = max(224, round(side * 0.95 * math.sqrt(_MAX_CUTOUT_PNG_BYTES / len(png))))


def _encode_fast_cutout(
    rgb: Image.Image, mask: Image.Image, *, isolated: bool = False, single_subject: bool = True,
    plated: bool = False, subject_box: tuple[int, int, int, int] | None = None,
) -> tuple[bytes, bool, Image.Image]:
    import cv2

    cv2.setNumThreads(1)
    # Primary-subject isolation + foreground edge decontamination + HD studio brightening
    pol_rgb, pol_mask, bbox = cutout_polish.polish_cutout(
        rgb, mask, isolate=not isolated, single_subject=single_subject or plated, allow_close_neighbors=plated, enhance=True,
        crop_output=True, target_max_side=600,
    )
    if not _valid_cutout(pol_mask, bbox, rgb.size, subject_box=subject_box):
        raise ValueError("Unusable primary subject")
    mask_np = np.asarray(pol_mask)
    x, y, width, height = cv2.boundingRect(mask_np)
    density = cv2.countNonZero(mask_np) / max(width, height)**2
    # Dense packages generally fit the byte budget on a smaller canvas.
    side = 448 if density > .56 else 512
    region = (x, y, x + width, y + height)
    subject = pol_rgb.crop(region)
    subject.putalpha(pol_mask.crop(region))
    return _encode_generated_cutout(subject, side, fast=True)


def remove_background_to_png(image_bytes: bytes) -> tuple[bytes, bool]:
    with _MODEL_LOCK:
        png, cutout, _ = _cutout_png(_read_image(image_bytes))
        return png, cutout


def _recipe_mask(rgb: Image.Image, base: Path) -> Image.Image | None:
    smaller = base.with_name("u2netp_recipe_256.onnx")
    if not smaller.is_file():
        return None
    try:
        alpha = _model_mask(rgb, smaller)
        if alpha is not None:
            # A plated dish should have a substantial interior. Retry the
            # full graph on clipped, tiny, off-center or diffuse masks.
            pixels = np.asarray(alpha)
            height, width = pixels.shape
            core = pixels[height // 3:2 * height // 3, width // 3:2 * width // 3]
            if (.12 <= np.mean(pixels > 128) <= .90 and np.mean(core > 192) >= .65
                    and np.mean((pixels > 32) & (pixels < 224)) < .14):
                return alpha
    except Exception as error:
        _LOG.warning("Recipe matte unavailable (%s)", type(error).__name__)
    return None


def _cutout_png(image: Image.Image, *, allow_fast: bool = False, familiar: bool = False,
                plated: bool = False, fast_pred=None, single_subject: bool = False,
                isolated_alpha: np.ndarray | None = None,
                subject_box: tuple[int, int, int, int] | None = None,
                attempted_masks: frozenset[str] = frozenset()) -> tuple[bytes, bool, Image.Image]:
    rgb = image if image.mode == "RGB" else image.convert("RGB")
    alpha = image.getchannel("A") if image.mode == "RGBA" else None
    generated = alpha is None or alpha.getextrema() == (255, 255)
    if generated:
        alpha = None
        if allow_fast and (fast_pred is not None or isolated_alpha is not None):
            try:
                if isolated_alpha is not None:
                    return _encode_fast_cutout(rgb, Image.fromarray(isolated_alpha), isolated=True, subject_box=subject_box)
                attempts = set(attempted_masks)
                fused = _fusion_probability(rgb, fast_pred, attempts, parallel=False, plated=plated)
                attempted_masks = frozenset(attempts)
                if fused is not None:
                    mask = dish_fast._refine_guided_mask(rgb, fused, use_plate_rim=plated)
                else:
                    mask = (dish_fast.mask_from_prediction(rgb, fast_pred) if plated
                            else dish_fast.ingredient_mask_from_prediction(rgb, fast_pred))
                if mask is not None:
                    return _encode_fast_cutout(rgb, mask, single_subject=single_subject, plated=plated, subject_box=subject_box)
            except Exception as error:
                _LOG.warning("Fast backbone matte unavailable (%s)", type(error).__name__)
        if allow_fast and min(rgb.size) >= 96:
            try:
                mask = fast_matte(rgb)
                if mask is None:
                    mask = closeup_mask(rgb, familiar=familiar)
                if mask is not None:
                    return _encode_fast_cutout(rgb, mask, single_subject=single_subject, plated=plated, subject_box=subject_box)
            except Exception as error:
                _LOG.warning("Fast matte unavailable (%s)", type(error).__name__)
        if plated and allow_fast:
            try:
                mask = plate_matte.predict(rgb)
                if mask is not None:
                    return _encode_fast_cutout(rgb, mask, single_subject=single_subject, plated=True, subject_box=subject_box)
            except Exception as error:
                _LOG.warning("Plate mask unavailable (%s)", type(error).__name__)
        if alpha is None and "u2net" not in attempted_masks and (path := _find_model("u2netp.onnx")) is not None:
            try:
                if plated and "recipe" not in attempted_masks:
                    alpha = _recipe_mask(rgb, path)
                if alpha is None:
                    alpha = _model_mask(rgb, path)
            except Exception as error:
                _LOG.warning("U2Net photo processing failed (%s)", type(error).__name__)
        if alpha is None or not _usable_mask(alpha):
            alpha = _border_mask(rgb)
            if not _usable_mask(alpha):
                alpha = None

        # Only generated masks need cleanup. Never alter user-supplied transparency.
        if alpha is not None:
            alpha = _refine_generated_mask(rgb, alpha)
            try:
                pol_rgb, pol_alpha, bbox = cutout_polish.polish_cutout(
                    rgb, alpha, isolate=True, single_subject=single_subject or plated, allow_close_neighbors=plated, enhance=True,
                    crop_output=True, target_max_side=600,
                )
            except Exception as error:
                _LOG.warning("Cutout polish unavailable (%s)", type(error).__name__)
            else:
                if _valid_cutout(pol_alpha, bbox, rgb.size, subject_box=subject_box):
                    pol_rgb.putalpha(pol_alpha)
                    return _encode_generated_cutout(pol_rgb, 512, fast=False)
                alpha = None

    box = alpha.getbbox() if alpha is not None else None
    if generated and box and subject_box and not _valid_cutout(alpha.crop(box), box, rgb.size, subject_box=subject_box):
        box = None
    if box is not None:
        image = image.crop(box)
        if generated:
            image.putalpha(alpha.crop(box))
    else:
        image = image.convert("RGBA")

    cutout = box is not None
    if generated and cutout:
        return _encode_generated_cutout(image, 512, fast=False)
    for size in (512, 448):
        canvas = _cutout_canvas(image, size)
        png = _png_bytes(canvas)
        if len(png) <= _MAX_CUTOUT_PNG_BYTES:
            return png, cutout, canvas

    return _compact_cutout(canvas, cutout)


def _compact_cutout(canvas: Image.Image, cutout: bool) -> tuple[bytes, bool, Image.Image]:
    # Preserve small print and the full alpha channel on textured packages.
    # Six bits per color channel still yields far more colors than a palette.
    reduced = canvas.point(_LUT_6BIT)
    compact = _png_bytes(reduced)
    if len(compact) <= _MAX_CUTOUT_PNG_BYTES:
        return compact, cutout, canvas

    # Keep the truecolor canvas for classification even when the stored PNG needs a palette.
    palette_source = canvas.resize((448, 448), Image.Resampling.LANCZOS) if canvas.width > 448 else canvas
    indexed = palette_source.quantize(colors=255, method=Image.Quantize.FASTOCTREE)
    # Reserve palette index 255 for fully transparent pixels so quantization cannot tint them.
    indexed.paste(255, mask=palette_source.getchannel("A").point([255] + [0] * 255))
    palette = indexed.getpalette("RGBA")
    palette.extend([0] * (1024 - len(palette)))
    palette[-4:] = [0, 0, 0, 0]
    indexed.putpalette(palette, rawmode="RGBA")
    return _png_bytes(indexed), cutout, canvas


_PANTRY_BIAS_BETA = 0.55


@lru_cache(maxsize=1)
def _ingredient_embeddings_full() -> tuple[list[str], list[str], np.ndarray, np.ndarray | None]:
    with np.load(_EMBEDDINGS_PATH, allow_pickle=False) as data:
        names = data["names"].tolist()
        # An explicitly blank unit means the packaging is unknown. Keep that
        # contract when a formerly OCR-only product joins the visual catalog.
        units = [
            "" if _OCR_EXTRA_PRODUCTS.get(name) == "" else unit
            for name, unit in zip(names, data["units"].tolist(), strict=True)
        ]
        emb = data["embeddings"].astype(np.float32)
        if emb.shape != (len(names), 512):
            raise ValueError("Invalid ingredient embedding dimensions")
        bias = data["text_bias"].astype(np.float32) if "text_bias" in data else None
        if bias is not None and (bias.shape != (len(names),) or not np.isfinite(bias).all()):
            bias = None
        shift = None
        if bias is not None:
            food_mask = np.array([n not in _HOUSEHOLD_PRODUCTS for n in names], dtype=bool)
            if food_mask.any():
                med = float(np.median(bias[food_mask]))
                shift = np.zeros(len(names), dtype=np.float32)
                shift[food_mask] = _PANTRY_BIAS_BETA * (bias[food_mask] - med)
        return names, units, emb, shift


@lru_cache(maxsize=1)
def _ingredient_embeddings() -> tuple[list[str], list[str], np.ndarray]:
    names, units, emb, _ = _ingredient_embeddings_full()
    return names, units, emb


@lru_cache(maxsize=1)
def _package_reader(factory):
    return factory(
        det_use_cuda=False, rec_use_cuda=False, cls_use_cuda=False, use_cls=False,
        intra_op_num_threads=1, inter_op_num_threads=1, det_limit_side_len=960, det_limit_type="max", max_side_len=960, rec_batch_num=1,
    )


def _subject_text_boxes(points: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """Use original-image OCR bounds before ranking, so clutter cannot displace subject text."""
    low, high = points.min(axis=1), points.max(axis=1)
    overlap = np.maximum(0, np.minimum(high, box[2:]) - np.maximum(low, box[:2]))
    return overlap.prod(axis=1) >= np.maximum(1., (high - low).prod(axis=1) * .25)


def _read_label(ocr, rgb: Image.Image, *, side: int = 544) -> list[tuple[str, float]]:
    import cv2

    cv2.setNumThreads(1)
    # Detect text at lower cost, then rectify the selected boxes on the original.
    # Bound the cost of a dense ingredients table and keep the original reading order.
    source = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
    short, long = sorted(rgb.size)
    side = min(1024, max(side, math.ceil(32 * long / max(1, short))))
    scale = min(1.0, side / long)
    if round(short * scale) < 32:
        return []
    preview = cv2.resize(source, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA) if scale < 1 else source
    boxes, _ = ocr.auto_text_det(preview)
    if boxes is None or len(boxes) == 0:
        return []
    points = np.asarray(boxes, dtype=np.float32) / scale
    heights = np.linalg.norm(points[:, 3] - points[:, 0], axis=1)
    widths = np.linalg.norm(points[:, 1] - points[:, 0], axis=1)
    valid = (heights > 3) & (widths > 3) & (widths <= heights * 22) & (heights <= widths * 22)
    if (box := _OCR_SUBJECT_BOX.get()) is not None:
        valid &= _subject_text_boxes(points, box)
    if not valid.any():
        return []
    heights, widths = heights[valid], widths[valid]
    ranks = np.minimum(heights, widths) * np.clip(widths / heights, 1, 4) ** .2
    selected = np.sort(np.argsort(-ranks, kind="stable")[:8])
    crops = ocr.get_crop_img_list(source, points[valid][selected])
    results, _ = ocr.text_rec(crops)
    return [(text, float(score)) for text, score, *_ in results]


def _ocr_extract_lines(rgb: Image.Image, *, allow_second_pass: bool = True) -> list[tuple[str, float]]:
    if min(rgb.size) < 30:
        return []
    with _MODEL_LOCK:
        try:
            import cv2
            from rapidocr_onnxruntime import RapidOCR

            cv2.setNumThreads(1)
            _evict_for("ocr")
            ocr = _package_reader(RapidOCR)
            if all(hasattr(ocr, name) for name in ("auto_text_det", "get_crop_img_list", "text_rec")):
                lines = _read_label(ocr, rgb, side=480 if allow_second_pass else 544)
                # If a label contains a brand/product text (not pure date stamps) but no
                # usable name or net quantity, re-check small print using a larger detector input.
                if allow_second_pass and lines and max(rgb.size) > 600:
                    text = " ".join(word for word, score in lines if score >= .55)
                    stripped = _OCR_METADATA.sub("", normalize("NFKC", text).casefold())
                    has_non_date_text = bool(re.search(r"[\u3400-\u9fff]{2,}|[a-z]{3,}", stripped))
                    needs_amount = (
                        re.search(r"净含量|净重|净量|规格|容量|称量|net\s*wt|优诺|牛乳|锅盔|清美|豆浆|红酸汤|魔芋|苏打|豆腐|鲜奶|牛奶|酸奶", text, re.I)
                        and not _OCR_AMOUNT.search(text.casefold())
                    )
                    if needs_amount or (has_non_date_text and not _parse_ocr_items(lines)):
                        extra = _read_label(ocr, rgb, side=672)
                        if extra:
                            extra_words = {word for word, _ in extra}
                            return extra + [line for line in lines if line[0] not in extra_words]
                return lines
            results, _ = ocr(rgb)
            if (box := _OCR_SUBJECT_BOX.get()) is not None:
                results = [line for line in results or [] if line[0] is not None]
                if not results:
                    return []
                valid = _subject_text_boxes(np.asarray([line[0] for line in results], dtype=np.float32), box)
                results = [line for line, keep in zip(results, valid) if keep]
            return [(text, float(score)) for _, text, score in results or []]
        except Exception as error:
            _package_reader.cache_clear()
            _LOG.warning("RapidOCR photo analysis failed (%s)", type(error).__name__)
            return []
        finally:
            if _MALLOC_TRIM is not None:
                _MALLOC_TRIM(ctypes.c_size_t(0))


@lru_cache(maxsize=1)
def _ocr_catalog() -> tuple[dict[str, str], dict[str, str], list[str]]:
    try:
        names, units, _ = _ingredient_embeddings()
    except (OSError, ValueError, KeyError):
        names, units = [], []
    units_by_name = {**dict(zip(names, units)), **_CONTAINER_UNITS, **_OCR_EXTRA_PRODUCTS}
    names_by_keyword = {**{name: name for name in units_by_name}, **_OCR_ALIAS_NAMES}
    keywords = sorted((key for key in names_by_keyword if len(key) >= 2), key=len, reverse=True)
    return units_by_name, names_by_keyword, keywords


def _ocr_product_words(words: list[tuple[str, float]], names: dict[str, str]) -> Iterable[tuple[str, float]]:
    # Join only complete catalog names. A weight or list separator ends the current label.
    max_length = max(map(len, names))
    index = 0
    while index < len(words):
        word, score = words[index]
        index += 1
        if not word[0].isalpha():
            continue
        candidate, confidence = word, score
        for end in range(index, len(words)):
            part, part_score = words[end]
            if not part[0].isalpha():
                break
            sep = " " if candidate[-1].isascii() and candidate[-1].isalpha() and part[0].isascii() and part[0].isalpha() else ""
            if len(candidate) + len(sep) + len(part) > max_length:
                break
            candidate += sep + part
            confidence = min(confidence, part_score)
            # Two complete products (e.g. 苹果 and 苏打水) can also spell a brand/flavor alias.
            if candidate in names and not (candidate in _OCR_ALIAS_NAMES and word in names and part in names):
                word, score, index = candidate, confidence, end + 1
        yield word, score


def _valid_ocr_amount(match: re.Match[str], *, labeled: bool) -> tuple[float, str] | None:
    amount = float(match[1])
    raw_unit = match[2]
    unit = "升" if labeled and raw_unit == "i" else _OCR_UNITS[raw_unit]
    if not (0 < amount <= 1_000_000):
        return None
    if raw_unit == "枚":
        return (amount, unit) if amount.is_integer() and amount <= 60 else None
    if labeled or unit in ("千克", "升") or amount >= 15:
        return amount, unit
    return None


class _PackageItems(list[PhotoIngredient]):
    """Keep incomplete measurements local to OCR, out of the returned ingredient fields."""

    def __init__(self, items: Iterable[PhotoIngredient], text: str, *, has_raw_text: bool = False):
        super().__init__(items)
        self.has_raw_text = has_raw_text
        remaining = _OCR_AMOUNT.sub(" ", _OCR_LABELED_AMOUNT.sub(" ", text))
        self.fragments = [
            (float(m[2]), _OCR_PARTIAL_UNITS.get(m[3]))
            for m in _OCR_PARTIAL_AMOUNT.finditer(remaining) if m[1] or m[3]
        ]

    def accepts_amount(self, amount: float, unit: str) -> bool:
        return all(amount == value and (not hint or unit == hint) for value, hint in self.fragments)


def _extract_ocr_amount(text: str) -> tuple[float, str] | None:
    for pattern, labeled in ((_OCR_LABELED_AMOUNT, True), (_OCR_AMOUNT, False)):
        amounts = {v for m in pattern.finditer(text) if (v := _valid_ocr_amount(m, labeled=labeled))}
        if amounts:
            return next(iter(amounts)) if len(amounts) == 1 else None
    return None


def _parse_ocr_items(lines: list[tuple[str, float]]) -> list[PhotoIngredient]:
    quantity_lines: list[str] = []
    words: list[tuple[str, float]] = []
    after_ingredient_header = False
    fragments = ((part, score) for text, score in lines for part in text.splitlines() if part.strip())
    for part, score in fragments:
        if score < 0.55:
            words.append(("/", score))
            continue
        line = normalize("NFKC", part).casefold().strip()
        label = _OCR_METADATA.search(line)
        if after_ingredient_header:
            if not label and not re.match(_OCR_AMOUNT_LABEL, line) and not _OCR_AMOUNT.search(line):
                after_ingredient_header = bool(re.search(r"[、,，(（]", line))
                continue
            after_ingredient_header = False
        if _OCR_NUTRITION.search(line):
            words.append(("/", score))
            continue
        if label:
            after_ingredient_header = label[0].startswith("配料") and not line[label.end():].strip(" :")
            line = line[:label.start()]
        quantity_lines.append(line)
        line = _OCR_LABELED_AMOUNT.sub(" / ", line)
        # Strip negated claims before the generic noise filter consumes 不含.
        line = _OCR_NEGATED_DISINFECTANT.sub(" ", re.split(_OCR_AMOUNT_LABEL, line, maxsplit=1)[0])
        line = _OCR_NOISE.sub(" ", line)
        line = re.sub(r"\s*nfc\s*", "nfc", line)
        # Resolve percentage-bearing aliases before numbers split OCR words.
        line = re.sub(r"(?<![0-9.])75\s*%\s*酒精(?:消毒液|喷雾)?", _OCR_ALIAS_NAMES["75%酒精"], line)
        line = re.sub(r"\d+(?:\.\d+)?\s*%\s*酒精(?:消毒液|喷雾)?", " ", line)
        words.extend((word, score) for word in _OCR_WORD.findall(line))
        if label:
            words.append(("/", score))

    if not quantity_lines:
        return []
    units, names, keywords = _ocr_catalog()
    items: dict[str, PhotoIngredient] = {}
    explicit_items: set[str] = set()
    flavor_sodas: set[str] = set()
    for word, score in _ocr_product_words(words, names):
        if word.endswith("有机"):
            word = word[:-2]
            if not word:
                continue
        if word not in names and word.endswith(("口味", "风味", "味")):
            if "苹果" in word:
                flavor_sodas.add("苹果苏打")
            elif any(citrus in word for citrus in ("柑橘", "橘子", "香橙")):
                flavor_sodas.add("柑橘苏打")
            continue
        if word not in names and _OCR_NON_HOUSEHOLD_WORD.search(word):
            continue
        household_suffix = word.endswith(_OCR_HOUSEHOLD_SUFFIXES)
        specialty_tea = word not in names and 2 < len(word) <= 6 and word.endswith(("红茶", "绿茶")) and not _OCR_QUALIFIERS.search(word)
        if specialty_tea:
            keyword = None
        else:
            keyword = word if word in names else next((
                key for key in keywords if word.endswith(key) and (not household_suffix or names[key] in _HOUSEHOLD_PRODUCTS)
            ), None)
        if keyword is not None and not household_suffix and (subtypes := _OCR_GENERIC_SUBTYPES.get(names[keyword])):
            specific = next((key for key in keywords if key in word and names[key] in subtypes), None)
            if specific is not None:
                keyword = specific
        if keyword is None and not specialty_tea and not household_suffix and not word.endswith(("奶粉", "乳粉", "茶粉")):
            keyword = next((key for key in keywords if key in word), None)
        unknown_household = keyword is None and household_suffix and 1 < len(word) <= 36
        if keyword is not None:
            name, confidence = names[keyword], round(score, 3)
        elif score >= 0.65 and (
            unknown_household or (_OCR_PRODUCT_NAME.fullmatch(word) and not _OCR_QUALIFIERS.search(word))
        ):
            name, confidence = word, round(min(0.9, score), 3)
        else:
            continue
        if keyword is None or keyword not in _OCR_BRAND_ONLY_ALIASES:
            explicit_items.add(name)
        if name not in items or items[name]["confidence"] < confidence:
            item: PhotoIngredient = {"name": name, "amount": None, "unit": units.get(name, ""), "confidence": confidence}
            if unknown_household:
                item["kind"] = "生活用品"
            items[name] = item

    if "苏打水" in items and len(flavor_sodas) == 1 and not ({"苹果苏打", "柑橘苏打"} & items.keys()):
        soda_name = next(iter(flavor_sodas))
        soda = items.pop("苏打水")
        items[soda_name] = {**soda, "name": soda_name, "unit": units.get(soda_name, "瓶")}
        explicit_items.add(soda_name)

    text = "\n".join(quantity_lines)
    detected_amount = _extract_ocr_amount(text)

    def _is_measured(item_name: str) -> bool:
        return bool(re.search(re.escape(item_name) + r"[ \t:：]*\d", text))

    # Multi-category brands (e.g. 农夫山泉 on NFC apple juice or 550ml water,
    # 光明/优诺 on yogurt) should yield to the specific product printed on the same label.
    if "桶装水" in items and "桶装水" not in explicit_items and len(items) > 1 and not _is_measured("桶装水"):
        if "矿泉水" in items and not _is_measured("矿泉水"):
            large_jug = detected_amount is not None and (
                (detected_amount[1] == "升" and detected_amount[0] >= 4)
                or (detected_amount[1] == "毫升" and detected_amount[0] >= 4000)
            )
            items.pop("矿泉水" if large_jug else "桶装水")
        else:
            items.pop("桶装水")
    if "牛奶" in items and "牛奶" not in explicit_items and not _is_measured("牛奶"):
        if {"酸奶", "冰淇淋", "黄油", "淡奶油", "芝士"} & items.keys():
            items.pop("牛奶")
    if "沙拉酱" in items and "沙拉酱" not in explicit_items and not _is_measured("沙拉酱"):
        if {"芝麻酱", "花生酱", "果酱"} & items.keys():
            items.pop("沙拉酱")

    # Packaging copy and legal product categories share the label with the food.
    # Keep separate items when their own quantities are present, e.g. a multi-product receipt.
    has_food = any(
        item["name"] not in _HOUSEHOLD_PRODUCTS and item.get("kind") != "生活用品"
        for item in items.values()
    )
    if has_food and len(items) > 1:
        has_specific_tea = any(name.endswith("茶") and name not in {"茶饮料", "茶叶"} for name in items)
        has_meat_cut = bool(_OCR_MEAT_CUTS & items.keys())
        for name in list(items):
            if len(items) == 1 or _is_measured(name):
                continue
            container = _OCR_PACKAGE_CONTAINER.fullmatch(name)
            generic_legal = _OCR_GENERIC_LEGAL_CATEGORY.fullmatch(name)
            brand_fragment = "蚝油" in items and re.fullmatch(r"海天.{1,3}汤", name)
            duplicate = (
                ("黄豆酱" in items and name == "黄豆")
                or ({"生抽", "老抽"} & items.keys() and name == "酱油")
                or ({"苹果苏打", "柑橘苏打"} & items.keys() and name == "苏打水")
                or (has_specific_tea and name == "茶饮料")
                or (has_meat_cut and re.fullmatch(r".*冷?鲜肉", name))
            )
            if container or generic_legal or brand_fragment or duplicate:
                items.pop(name)
    # Juice cartons repeat the fruit and the generic drink name. Keep separately measured fruit.
    if "苹果汁" in items:
        measured_apple = _OCR_APPLE_AMOUNT.search(text)
        for line in quantity_lines:
            label_text = re.split(_OCR_AMOUNT_LABEL, line, maxsplit=1)[0].replace("苹果汁", "")
            detail = _OCR_JUICE_DETAIL.fullmatch(_OCR_AMOUNT.sub("", label_text))
            if detail and not (detail[1] == "苹果" and measured_apple):
                items.pop(detail[1], None)

    result = _PackageItems(items.values(), text)
    if len(result) == 1:
        item = result[0]
        if item["name"] in _CONTAINER_UNITS or item.get("kind") == "生活用品":
            return result
        if detected_amount is not None and result.accepts_amount(*detected_amount):
            item.update(amount=detected_amount[0], unit=detected_amount[1])
    return result


def _vision_inputs(rgb: Image.Image, *, single_subject: bool) -> Iterable[np.ndarray]:
    width, height = rgb.size
    boxes = [(0, 0, width, height)]
    if single_subject:
        x, y = round(width * 0.10), round(height * 0.10)
        boxes.append((x, y, width - x, height - y))
    else:
        crop_width, crop_height = max(1, round(width * 0.65)), max(1, round(height * 0.65))
        boxes.extend((x, y, x + crop_width, y + crop_height) for y in (0, height - crop_height) for x in (0, width - crop_width))
    for box in boxes:
        crop = rgb.crop(box).resize((256, 256), Image.Resampling.BICUBIC)
        pixels = np.asarray(crop, dtype=np.float32) / 255.0
        yield np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])


@lru_cache(maxsize=1)
def _grocery_examples() -> tuple[np.ndarray, np.ndarray]:
    with np.load(_EMBEDDINGS_PATH.with_name("grocery_examples.npz"), allow_pickle=False) as data:
        return data["names"], data["vectors"].astype(np.float32)


def _grocery_match(views: np.ndarray, *, min_score: float = .74, min_margin: float = .045) -> PhotoIngredient | None:
    # Compare to labeled visual examples in the same image embedding space.
    # Require both absolute similarity and separation from other food names.
    try:
        names, vectors = _grocery_examples()
    except (OSError, ValueError, KeyError):
        return None
    if vectors.shape != (len(names), views.shape[1]) or not len(names):
        return None
    mean = views.mean(axis=0)
    scores = vectors @ (mean / max(float(np.linalg.norm(mean)), 1e-6))
    best = scores.argmax()
    score, name = float(scores[best]), str(names[best])
    margin = score - scores[names != name].max(initial=0)
    if not (score >= min_score and margin >= min_margin):
        return None
    return _grocery_item(name, score)


class _VisualIngredients(list[PhotoIngredient]):
    """Keep the views local to this prediction for an optional subject lookup."""
    views: np.ndarray
    gate_confidence: float | None = None


def _mobileclip_ingredients(
    rgb: Image.Image, path: Path, *, single_subject: bool = False, allow_examples: bool = False,
) -> _VisualIngredients:
    normalized = _visual_features(rgb, path, single_subject=single_subject)
    items = _rank_ingredients(normalized, single_subject=single_subject, allow_examples=allow_examples)
    if not isinstance(items, _VisualIngredients):
        items = _VisualIngredients(items)
    items.views = normalized
    return items


def _prefer_pet(result: dict, embedding: np.ndarray) -> None:
    """Only replace weaker visual guesses. Typed items have confidence 1 and OCR bypasses this step."""
    strongest = getattr(result["ingredients"], "gate_confidence", None)
    if strongest is None:
        strongest = max((item["confidence"] for item in result["ingredients"]), default=0.0)
    if strongest >= .28 or result.get("subject"):
        return
    try:
        ov = recipe_subject._open_vocab_summary(embedding, set())
        if (ov["top_group"] == "宠物" and ov["top_sim"] >= .22
                and ov["top_gap"] >= .015 and ov["top_sim"] > strongest):
            result["subject"] = {"name": ov["top_name"], "kind": "宠物", "source": "semantic"}
            result["ingredients"] = []
    except (OSError, ValueError, KeyError, IndexError) as error:
        _LOG.warning("Pet recognition unavailable (%s)", type(error).__name__)


def _clear_fridge_view(output: np.ndarray, *, extended: bool) -> bool:
    """Stop after view 1 in single-subject fridge mode when pantry score is already unambiguous."""
    try:
        vec = output[:, :512] if extended else output
        if vec.ndim != 2 or vec.shape[0] != 1:
            return False
        _, _, emb = _ingredient_embeddings()
        if vec.shape[1] != emb.shape[1]:
            return False
        norm = float(np.linalg.norm(vec))
        if not np.isfinite(norm) or norm <= 1e-6:
            return False
        unit_vec = (vec / norm).astype(np.float32)
        scores = _pantry_scores(unit_vec)[0]
        if len(scores) < 2:
            return False
        top2 = np.partition(scores, -2)[-2:]
        s1, s2 = float(top2[1]), float(top2[0])
        return bool((s1 >= 0.285 and s1 - s2 >= 0.025) or s1 >= 0.33)
    except Exception:
        return False


class _RecipeViews(np.ndarray):
    """Carry the early-exit vote with this exact, validated single view only."""
    unified: tuple


def _visual_features(rgb: Image.Image, path: Path, *, single_subject: bool, recipe: bool = False,
                     preview: bool = False) -> np.ndarray:
    def encode(source: Path, *, extended: bool = False) -> np.ndarray:
        inputs = _vision_inputs(rgb, single_subject=single_subject)
        early_vote = []
        if recipe:
            def enough(x):
                if extended:
                    return recipe_subject.clear_dish(x, preview=preview, unified_out=early_vote)
                return recipe_subject.clear_dish(x, preview=preview)

            outputs = _run_model(source, inputs, enough=enough)
        elif single_subject and _run_model is _REAL_RUN_MODEL:
            outputs = _run_model(source, inputs, enough=lambda x: _clear_fridge_view(x, extended=extended))
        else:
            outputs = _run_model(source, inputs)
        features = np.concatenate(outputs, axis=0)
        # The ordinary pantry encoder must match the validated 512-d catalog.
        # Check the complete extended tensor before taking its vision head.
        # Real MobileCLIP graphs have fixed output contracts. Synthetic callers
        # in the ranking unit tests may use a tiny embedding catalog, so only
        # those non-model paths inherit the catalog width.
        is_mobileclip_graph = (
            getattr(source, "is_file", lambda: False)()
            and source.name in {
            "mobileclip2_s0_vision.onnx", "mobileclip2_s0_dishes.onnx",
            "mobileclip2_s0_dishes_optimized.onnx",
            }
        )
        width = 3072 if extended else (
            512 if recipe or is_mobileclip_graph else _ingredient_embeddings()[2].shape[1]
        )
        if features.ndim != 2 or features.shape[1] != width or not np.isfinite(features).all():
            raise ValueError("Invalid MobileCLIP features")
        embedding = features[:, :512] if extended else features
        norms = np.linalg.norm(embedding, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms == 0).any():
            raise ValueError("Invalid MobileCLIP embeddings")
        embedding /= norms
        if early_vote and features.shape == (1, 3072):
            features = features.view(_RecipeViews)
            features.unified = early_vote[0]
        return features if recipe else embedding

    if getattr(path, "name", None) == "mobileclip2_s0_dishes_optimized.onnx":
        return encode(path, extended=True)
    if not recipe and getattr(path, "name", None) != "mobileclip2_s0_vision.onnx":
        return encode(path)
    # The cached recipe graph includes the same 512-dimensional vision head.
    filenames = ("mobileclip2_s0_dishes_optimized.onnx",)
    if recipe:
        filenames += ("mobileclip2_s0_dishes.onnx",)
    for filename in filenames:
        detailed = path.with_name(filename)
        if not detailed.is_file():
            continue
        try:
            return encode(detailed, extended=True)
        except Exception as error:
            # A failed run may have consumed either crop. Recreate the
            # generator so the original encoder sees the whole photo first.
            _LOG.warning("Extended encoder unavailable (%s)", type(error).__name__)
    return encode(path)


@lru_cache(maxsize=1)
def _pantry_prior(names: tuple[str, ...]) -> np.ndarray:
    return np.array([_VISUAL_PRIOR_PENALTY.get(name, 0.) for name in names], dtype=np.float32)


def _pantry_scores(normalized: np.ndarray) -> np.ndarray:
    """Calibrated safety scores, shared by reject, early exit, recipe and fast paths."""
    names, _, embeddings = _ingredient_embeddings()
    scores = np.einsum("ij,kj->ik", normalized, embeddings)
    real_names, _, _, shift = _ingredient_embeddings_full()
    if shift is not None and names == real_names and len(shift) == len(names):
        scores = scores - shift
    scores -= _pantry_prior(tuple(names))
    return scores


@lru_cache(maxsize=1)
def _pantry_visual_prototypes(path: Path, catalog: tuple[str, ...]):
    """Only accept a complete bank aligned to the current text vocabulary."""
    try:
        with np.load(path, allow_pickle=False) as data:
            names, ids, counts = data["names"], data["indices"], data["counts"]
            vectors, center = data["vectors"], data["global_center"]
            n = len(names)
            if (data["version"].item() != 1 or not 0 < n <= len(catalog)
                    or names.shape != (n,) or ids.shape != (n,) or counts.shape != (n,)
                    or ids.dtype.kind not in "iu" or counts.dtype.kind not in "iu" or np.any(counts < 8)
                    or len(set(ids.tolist())) != n or np.any(ids < 0) or np.any(ids >= len(catalog))
                    or names.tolist() != [catalog[i] for i in ids]
                    or vectors.shape != (n, 512) or center.shape != (512,)
                    or vectors.dtype != np.float32 or center.dtype != np.float32
                    or not np.isfinite(center).all() or not np.isfinite(vectors).all()
                    or not np.allclose(np.linalg.norm(vectors, axis=1), 1, atol=1e-4)):
                return None
        centered = vectors - center
        norms = np.linalg.norm(centered, axis=1)
        if np.any(norms < 1e-6) or not np.isfinite(norms).all():
            return None
        return dict(zip(ids.tolist(), centered / norms[:, None], strict=True)), center
    except (OSError, ValueError, KeyError, TypeError, EOFError, BadZipFile, zlib.error):
        return None


def _pantry_food_order(
    normalized: np.ndarray, names: list[str], safety: np.ndarray, eligible: np.ndarray,
) -> list[int]:
    """Sort admitted food candidates only. Visual similarity never opens a safety gate."""
    try:
        beta = float(os.getenv("VISION_PANTRY_RANK_BETA", "0"))
    except ValueError:
        beta = 0.0
    if not 0 <= beta <= 1:
        beta = 0.0
    catalog, _, _, shift = _ingredient_embeddings_full()
    rank = safety.copy()
    if shift is not None and names == catalog:
        rank += (1 - beta / _PANTRY_BIAS_BETA) * shift
    foods = [int(i) for i in np.argsort(-rank, kind="stable")
             if eligible[i] and names[i] not in _HOUSEHOLD_PRODUCTS]
    if len(foods) < 2 or normalized.shape[1] != 512 or os.getenv("VISION_PANTRY_VISUAL_RERANK", "1") == "0":
        return foods
    bank = _pantry_visual_prototypes(_EMBEDDINGS_PATH.with_name("pantry_visual_prototypes.npz"), tuple(names))
    if bank is None:
        return foods
    vectors, center = bank
    query = normalized.mean(axis=0) - center
    norm = float(np.linalg.norm(query))
    if norm > 1e-6:
        query /= norm
        for i in foods[:5]:
            if i in vectors:
                rank[i] = .78 * rank[i] + .22 * (query @ vectors[i])
        foods[:5] = sorted(foods[:5], key=lambda i: -rank[i])
    return foods


def _rank_ingredients(normalized: np.ndarray, *, single_subject: bool, allow_examples: bool = False) -> list[PhotoIngredient]:
    names, units, _ = _ingredient_embeddings()
    if single_subject and (match := _grocery_match(normalized)):
        return [match]
    if allow_examples and not single_subject:
        match = (
            _grocery_match(normalized[:1], min_score=.76, min_margin=.08)
            or _grocery_match(normalized, min_score=.76, min_margin=.08)
        )
        if match:
            return [match]
    scores = _pantry_scores(normalized)
    full = scores[0]
    peaks = scores[1:].max(axis=0) if len(scores) > 1 else full
    if single_subject:
        best_scores = np.maximum(full, peaks)
        first, second = np.argsort(-best_scores, kind="stable")[:2]
        candidates = {}
        # A single unfamiliar subject can produce many close, weak guesses
        # (e.g. a bread bag and raw poultry). Do not prefill that guess.
        gap = best_scores[first] - best_scores[second]
        if best_scores[first] >= 0.21 and (best_scores[first] >= 0.24 or gap >= 0.015):
            candidates[first] = float(best_scores[first])
            if best_scores[second] >= 0.21 and best_scores[first] - best_scores[second] <= 0.025:
                candidates[second] = float(best_scores[second])
    else:
        ranked_full = np.argsort(-full, kind="stable")
        candidates = {index: float(full[index]) for index in ranked_full[:3] if full[index] >= 0.20}
        for index in np.flatnonzero(peaks >= 0.235):
            candidates[index] = max(candidates.get(index, 0.0), float(peaks[index]))
        if not candidates:
            candidates = {index: float(full[index]) for index in ranked_full[:2] if full[index] >= 0.17}
    ordered = sorted(candidates, key=lambda i: -candidates[i])
    gate_confidence = round(candidates[ordered[0]], 3) if ordered else None
    # Keep the original acceptance, output count and household slots. Recipe
    # guesses use neither fridge option and retain the original calibration.
    if ordered and (single_subject or allow_examples) and names[ordered[0]] not in _HOUSEHOLD_PRODUCTS:
        if single_subject:
            safety = best_scores
            eligible = safety >= .21
        else:
            safety = np.where(peaks >= .235, np.maximum(full, peaks), full)
            eligible = safety >= (.20 if candidates[ordered[0]] >= .20 else .17)
        foods = iter(_pantry_food_order(normalized, names, safety, eligible))
        ordered = [i if names[i] in _HOUSEHOLD_PRODUCTS else next(foods) for i in ordered]
        candidates = {i: float(safety[i]) for i in ordered}
    items = _VisualIngredients(
        {"name": names[index], "amount": None, "unit": units[index], "confidence": round(candidates[index], 3)}
        for index in ordered
    )
    items.gate_confidence = gate_confidence
    return items


def _photo_ingredient_kind(name: str, detected: str | None) -> Literal["生活用品", "食材"]:
    return "生活用品" if name in _HOUSEHOLD_PRODUCTS or detected == "生活用品" or openai_agent.is_household_name(name) else "食材"


def _merge_ingredients(items: Iterable[PhotoIngredient], *, mode: str) -> list[PhotoIngredient]:
    unique: dict[str, PhotoIngredient] = {}
    for item in items:
        openai_agent.merge_vision_item(unique, _photo_ingredient_key(item["name"]), item, limit=_MODES[mode])
    if mode != "fridge":
        return list(unique.values())
    for item in unique.values():
        name = normalize("NFKC", item["name"]).casefold()
        name = _OCR_ALIAS_NAMES.get(name, name)
        item["kind"] = _photo_ingredient_kind(name, item.get("kind"))
        if default_unit := _CONTAINER_UNITS.get(name):
            unit = normalize("NFKC", item["unit"]).strip().casefold()
            if not unit or unit in _OCR_UNITS:
                item.update(amount=None, unit=default_unit)
    return list(unique.values())


def _text_ingredients(text: str, *, mode: str) -> list[PhotoIngredient]:
    items: list[PhotoIngredient] = []
    chunks = [chunk.strip() for chunk in re.split(r"[,，;；\r\n、。！？!]+|以及|和", normalize("NFKC", text)) if chunk.strip()]
    for chunk in chunks:
        if mode == "recipe" and (
            openai_agent.expand_avoid_terms([], chunk)
            or openai_agent.requests_all_veg(chunk)
            or re.search(r"过敏|不耐|忌口|不能吃|不能碰|不吃|不要放|别放|全素", chunk)
        ):
            continue
        if mode == "fridge" and (
            openai_agent.is_spoiled_text(chunk)
            or openai_agent.has_unsafe_consume_advice(chunk)
            or openai_agent.has_calendar_expiry_phrase(chunk)
        ):
            continue
        parsed = _parse_ingredient(chunk, allow_unmeasured=True)
        if parsed:
            item, measured = parsed
            if mode == "recipe" and len(chunks) == 1 and not measured and _RECIPE_DISH_TITLE.search(chunk):
                _, names, _ = _ocr_catalog()
                if chunk.casefold() not in names and item.name not in names:
                    continue
            unit = item.unit if measured else infer_fridge_defaults(item.name)[1]
            items.append({"name": item.name, "amount": item.amount if measured else None, "unit": unit, "confidence": 1.0})
    return items


def _color_ingredients(rgb: Image.Image) -> list[PhotoIngredient]:
    hsv = np.asarray(rgb.resize((64, 64), Image.Resampling.BILINEAR).convert("HSV"))
    hue, saturation, value = hsv.transpose(2, 0, 1)
    vivid = (saturation > 105) & (value > 70)
    bands = [
        ("番茄", "个", (hue <= 7) | (hue >= 248)),
        ("胡萝卜", "根", (hue > 7) & (hue <= 25)),
        ("香蕉", "根", (hue > 25) & (hue <= 44)),
        ("青菜", "把", (hue > 44) & (hue <= 108)),
    ]
    name, unit, share = max(((name, unit, np.mean(vivid & band)) for name, unit, band in bands), key=lambda item: item[2])
    return [{"name": name, "amount": None, "unit": unit, "confidence": round(float(share) * 0.35, 3)}] if share >= 0.12 else []


def _vision_llm(rgb: Image.Image, mode: str, text: str) -> list[PhotoIngredient] | None:
    for config in (("VISION_API_KEY", "VISION_MODEL", "VISION_API_BASE_URL"), ("LLM_API_KEY", "LLM_VISION_MODEL", "LLM_BASE_URL")):
        api_key, model, base_url = (os.getenv(name, "").strip() for name in config)
        if api_key and model and base_url:
            break
    else:
        return None

    image_buffer = BytesIO()
    rgb.save(image_buffer, format="JPEG", quality=85)
    data_url = "data:image/jpeg;base64," + base64.b64encode(image_buffer.getvalue()).decode("ascii")
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url += "/chat/completions"
    example: PhotoIngredient = {"name": "番茄", "amount": None, "unit": "个", "confidence": 0.8}
    subject = "菜谱照片中的食材"
    instructions = ""
    if mode == "fridge":
        subject = "冰箱照片中的食材、饮品包装及常见厨房日用品和生活用品"
        example["kind"] = "食材"
        instructions = "kind 只填写食材或生活用品，饮品归入食材。器皿的容量不作为库存数量。"
    prompt = (
        f"识别{subject}，最多返回 {_MODES[mode]} 项。"
        f'仅输出 JSON：{json.dumps({"ingredients": [example]}, ensure_ascii=False)}。'
        f"{instructions}无法辨认时返回空数组，数量不确定时用 null。"
    )
    response = httpx.post(
        url,
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "model": model,
            "max_tokens": 512,
            "messages": [
                {"role": "system", "content": prompt},
                {"role": "user", "content": [{"type": "text", "text": f"补充说明：{text}"}, {"type": "image_url", "image_url": {"url": data_url}}]},
            ],
        },
        timeout=8.0,
    )
    response.raise_for_status()
    content = response.json()["choices"][0]["message"]["content"].strip()
    if content.startswith("```"):
        content = content.removeprefix("```").removeprefix("json").removesuffix("```").strip()
    ingredients = json.loads(content)["ingredients"]
    if not isinstance(ingredients, list):
        raise ValueError("Invalid vision LLM ingredients")
    items: list[PhotoIngredient] = []
    for entry in ingredients:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"].strip():
            raise ValueError("Invalid vision LLM ingredient")
        amount = entry.get("amount")
        confidence = entry.get("confidence", 0.0)
        item: PhotoIngredient = {
            "name": entry["name"].strip()[:40],
            "amount": amount if type(amount) in (int, float) and 0 < amount <= 1_000_000 else None,
            "unit": str(entry.get("unit") or "")[:10],
            "confidence": round(float(confidence), 3) if type(confidence) in (int, float) and 0 <= confidence <= 1 else 0.0,
        }
        kind = "生活用品" if entry.get("category") == "生活用品" else entry.get("kind")
        if mode == "fridge" and kind in ("生活用品", "食材"):
            item["kind"] = kind
        items.append(item)
    return _merge_ingredients(items, mode=mode)


def _on_white(image: Image.Image) -> Image.Image:
    if image.mode == "RGB":
        return image
    rgb = Image.new("RGB", image.size, "white")
    rgb.paste(image, mask=image.getchannel("A"))
    return rgb


def _recognize_package(image: Image.Image, *, allow_second_pass: bool = True) -> list[PhotoIngredient]:
    try:
        rgb = _on_white(image)
        lines = _ocr_extract_lines(rgb) if allow_second_pass else _ocr_extract_lines(rgb, allow_second_pass=False)
        items = _parse_ocr_items(lines)
        if not isinstance(items, _PackageItems):
            items = _PackageItems(items, "")
        items.has_raw_text = bool(lines)
        if len(items) == 1:
            item = items[0]
            label = " ".join(text for text, confidence in lines if confidence >= .65)
            if item["name"] == "豆腐" and "老豆腐" in label:
                item["name"] = "老豆腐"
            if item["name"] == "牛奶" and re.search("鲜牛[奶乳]|巴氏杀菌牛?乳", label):
                item["name"] = "鲜牛奶"
        return items
    except Exception as error:
        _LOG.warning("Package recognition failed (%s)", type(error).__name__)
        return _PackageItems([], "", has_raw_text=True)


def _read_full_package(image: Image.Image, box: tuple[int, int, int, int] | None) -> list[PhotoIngredient]:
    # Keep the detector's original scale while tolerating a slightly clipped label.
    if box is None:
        return _recognize_package(image, allow_second_pass=False)
    x0, y0, x1, y1 = box
    pad = min(16, max(4, round(min(x1 - x0, y1 - y0) * .06)))
    token = _OCR_SUBJECT_BOX.set((x0 - pad, y0 - pad, x1 + pad, y1 + pad))
    try:
        return _recognize_package(image, allow_second_pass=False)
    finally:
        _OCR_SUBJECT_BOX.reset(token)


def _needs_package_amount(item: PhotoIngredient) -> bool:
    return (item.get("amount") is None
            and _photo_ingredient_kind(item["name"], item.get("kind")) == "食材")


def _local_analysis(image: Image.Image, recognized: list[PhotoIngredient], *, mode: str, text: str, single_subject: bool) -> dict:
    typed = _text_ingredients(text, mode=mode) if text else []
    # OCR sometimes truncates 小米椒 to 小米. A red package by itself
    # is not enough evidence to change a legible millet label.
    if single_subject and len(recognized) == 1 and recognized[0]["name"] == "小米":
        if path := _mobileclip_model():
            try:
                visual = _mobileclip_ingredients(_on_white(image), path, single_subject=True)
                if visual and visual[0]["name"] == "小米椒" and visual[0]["confidence"] >= .8:
                    item = recognized[0]
                    recognized = [{**item, "name": "小米椒", "unit": item["unit"] if item["amount"] else "袋"}]
            except Exception as error:
                _LOG.warning("Package cross-check failed (%s)", type(error).__name__)
    if recognized:
        res = {"ingredients": _merge_ingredients([*recognized, *typed], mode=mode), "engine": "ocr"}
        return openai_agent._sanitize_fridge_vision_result(res, text, today=openai_agent._now_china().date()) if mode == "fridge" else res
    rgb = _on_white(image)
    if ((mode == "recipe" and not _has_detail(rgb))
            or (mode == "fridge" and not single_subject and not _has_fridge_detail(rgb))):
        return {"engine": "fallback", "ingredients": _merge_ingredients(typed, mode=mode)}
    if (path := _mobileclip_model()) is not None:
        try:
            if mode == "fridge" and not single_subject:
                predicted = _mobileclip_ingredients(rgb, path, single_subject=False, allow_examples=True)
            else:
                predicted = _mobileclip_ingredients(rgb, path, single_subject=single_subject)
            result = {"ingredients": _merge_ingredients([*typed, *predicted], mode=mode), "engine": "mobileclip"}
            if mode == "fridge" and not typed and isinstance(predicted, _VisualIngredients):
                # Both the MobileCLIP and subsequent FastNet pet check must see
                # the original calibrated evidence, even after a food swap.
                if predicted.gate_confidence is not None:
                    ranked = _VisualIngredients(result["ingredients"])
                    ranked.gate_confidence = predicted.gate_confidence
                    result["ingredients"] = ranked
                mean = predicted.views.mean(axis=0)
                _prefer_pet(result, mean / max(float(np.linalg.norm(mean)), 1e-6))
            return result
        except Exception as error:
            _LOG.warning("MobileCLIP photo analysis failed (%s)", type(error).__name__)
    return {"ingredients": _merge_ingredients(typed or _color_ingredients(rgb), mode=mode), "engine": "fallback"}


def _subject_rgb(image: Image.Image) -> Image.Image | None:
    if image.mode != "RGBA":
        return image
    box = image.getchannel("A").point([0] * 96 + [255] * 160).getbbox()
    return _on_white(image.crop(box)) if box else None


def _fast_subject(image: Image.Image) -> fast_grocery.Match | None:
    """Match a full photo or the actual subject inside a transparent sticker."""
    try:
        import cv2

        cv2.setNumThreads(1)
        rgb = _subject_rgb(image)
        return fast_grocery.recognize(rgb) if rgb is not None else None
    except Exception as error:
        _LOG.warning("Grocery encoder unavailable (%s)", type(error).__name__)
        return None


def _grocery_item(name: str, similarity: float) -> PhotoIngredient:
    units, _, _ = _ocr_catalog()
    unit = units.get(name) or {"老豆腐": "盒", "鲜牛奶": "瓶"}.get(name, "")
    return {"name": name, "amount": None, "unit": unit, "confidence": round(min(similarity, .99), 3)}


def _fridge_evidence(image: Image.Image) -> tuple[fast_grocery.Match | None, list[PhotoIngredient]]:
    match = _fast_subject(image)
    # A close visual match to an unprinted item needs no text model.
    # Never infer a package's quantity from a previous photograph.
    if match and not match.check_label:
        same_sticker = image.mode == "RGBA" and match.similarity >= .98
        if same_sticker or not _may_have_label(_on_white(image)):
            return match, []
    recognized = _recognize_package(image)
    if match and match.name == "小米椒" and len(recognized) == 1 and recognized[0]["name"] == "小米":
        item = recognized[0]
        recognized = [{**item, "name": match.name, "unit": item["unit"] if item["amount"] else "袋"}]
    return match, recognized


def _dish_suggestion(image: Image.Image, text: str) -> dict | None:
    try:
        rgb = _subject_rgb(image)
        if rgb is None:
            return None
        match = dish_vision.recognize(rgb, sticker=image.mode == "RGBA")
    except (OSError, ValueError, KeyError, IndexError) as error:
        _LOG.warning("Dish catalog unavailable (%s)", type(error).__name__)
        return None
    if match is None:
        return None
    title, names = match
    typed = _text_ingredients(text, mode="recipe") if text else []
    # These are suggested ingredients of a visually similar recipe. Neither
    # record its amounts nor assign a probability to an individual ingredient.
    items: list[PhotoIngredient] = [
        {"name": name, "amount": None, "unit": "", "confidence": 0.0} for name in names
    ]
    return {"engine": "dish", "ingredients": _merge_ingredients([*typed, *items], mode="recipe"),
            "subject": {"name": title, "source": "dish", "kind": "食物", "items": names}}


def _matched_analysis(match: fast_grocery.Match, text: str) -> dict:
    typed = _text_ingredients(text, mode="fridge") if text else []
    item = _grocery_item(match.name, match.similarity)
    return {"engine": "grocery", "ingredients": _merge_ingredients([*typed, item], mode="fridge")}


def _may_have_label(image: Image.Image) -> bool:
    # A different face of the same package may contain a new product name
    # or amount. Always re-read printed labels from this photo.
    with _MODEL_LOCK:
        try:
            import cv2
            from rapidocr_onnxruntime import RapidOCR

            cv2.setNumThreads(1)
            _evict_for("ocr")
            reader = _package_reader(RapidOCR)
            scale = 160 / max(image.size)
            small = cv2.resize(np.asarray(image), None, fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
            boxes, _ = reader.auto_text_det(cv2.cvtColor(small, cv2.COLOR_RGB2BGR))
            if boxes is None or not len(boxes):
                return False
            if len(boxes) > 1:
                return True
            # An isolated tiny logo rarely carries a product name. Known printed
            # packages bypass this check and always run the full label reader.
            box = np.asarray(boxes[0], dtype=np.float32)
            return cv2.contourArea(box) > small.shape[0] * small.shape[1] * .025
        except Exception:
            return True
        finally:
            if _MALLOC_TRIM is not None:
                _MALLOC_TRIM(ctypes.c_size_t(0))


def _has_detail(rgb: Image.Image) -> bool:
    pixels = np.asarray(rgb.resize((48, 48)).convert("RGB"), dtype=np.int16)
    return sum(np.count_nonzero(np.abs(np.diff(pixels, axis=axis)).max(axis=2) > 8)
               for axis in (0, 1)) >= 12


def _has_fridge_detail(rgb: Image.Image) -> bool:
    """Reject flat frames before the five-view encoder or a color-only guess."""
    thumb = rgb.resize((48, 48), Image.Resampling.BILINEAR)
    gray = np.asarray(thumb.convert("L"), dtype=np.int16)
    pixels = np.asarray(thumb, dtype=np.int16)
    if gray.std() < 4 and pixels.std(axis=(0, 1)).max() < 6:
        return False
    # Channel gradients also retain subjects whose hue changes at constant luminance.
    return sum(np.count_nonzero(np.abs(np.diff(pixels, axis=axis)).max(axis=2) > 6)
               for axis in (0, 1)) >= 12


def _pepper_stir_fry(rgb, views, subject):
    """Check competing meat titles against both the description and the plate interior."""
    if not subject or subject["kind"] != "食物" or len(views) < 2:
        return subject
    words, _, _, vectors = recipe_subject._labels()
    title = "彩椒炒肉"
    if title not in words:
        return subject
    similarity = np.einsum("ij,kj->ik", views[:, :512], vectors)
    match = similarity[:, words.index(title)]
    if match.min() < .24 or match.mean() < similarity.mean(axis=0).max() - .012:
        return subject
    # Exclude decorative rims and require textured food with three distinct
    # colours. A red tablecloth and a single green pepper are insufficient.
    side = round(min(rgb.size) * .64)
    left, top = (rgb.width - side) // 2, (rgb.height - side) // 2
    center = rgb.crop((left, top, left + side, top + side)).resize((64, 64), Image.Resampling.BILINEAR)
    red, green, blue = np.asarray(center, np.float32).transpose(2, 0, 1)
    scarlet = (red > 145) & (green < red * .56) & (green > red * .16) & (blue < green * .65)
    yellow = (red > 160) & (green > red * .62) & (green < red * .90) & (blue < green * .34)
    leaf = (green > 65) & (green >= red * .90) & (green - blue > 32) & (blue < green * .65)
    if (np.mean(scarlet) < .025 or np.mean(yellow) < .025 or np.mean(leaf) < .025
            or np.mean(np.abs(np.diff(green)) > 18) < .06):
        return subject
    choices = [subject["name"], *subject.get("alternatives", []), "清炒彩椒"]
    return {"name": title, "kind": "食物", "source": "semantic", "tentative": True, "items": [],
            "alternatives": list(dict.fromkeys(c for c in choices if c != title))[:2]}


def _recipe_analysis(image: Image.Image, text: str, *, preview: bool = False,
                     fast_out: list | None = None, fast_pred=None) -> dict:
    """Only use local models here. This path also runs during a cover upload."""
    typed = _text_ingredients(text, mode="recipe") if text else []
    rgb = _subject_rgb(image)
    if rgb is None:
        return {"engine": "fallback", "ingredients": typed}
    path = _mobileclip_model()
    views = None
    block_guesses = False
    # Fast end-to-end RepViT-M0.9 path (~11ms Mac / ~25ms Linux): handles confident
    # in-distribution dishes immediately without loading 45MB MobileCLIP2-S0,
    # and passes logits + semantic mask forward when MobileCLIP2 ensemble or cutout runs.
    has_detail = min(rgb.size) >= 64 and _has_detail(rgb)
    if has_detail and (path is None or path.is_file()):
        try:
            if fast_pred is None:
                _evict_for("dish_fast")
                fast_pred = dish_fast.predict(rgb)
            if fast_out is not None and fast_pred is not None:
                fast_out.append(fast_pred)
            fast_subject = recipe_subject.evaluate_fast(fast_pred) if fast_pred is not None else None
            if fast_subject:
                names, units, _ = _ingredient_embeddings()
                suggested = []
                for name in fast_subject.get("items", []):
                    index = names.index(name) if name in names else None
                    suggested.append({"name": name, "amount": None,
                                      "unit": units[index] if index is not None else "",
                                      "confidence": 0.0})
                return {"engine": "fastnet", "subject": fast_subject,
                        "ingredients": _merge_ingredients([*typed, *suggested], mode="recipe")}
        except Exception as error:
            _LOG.warning("Fast recipe model unavailable (%s)", type(error).__name__)
    if has_detail and path:
        try:
            views = _visual_features(rgb, path, single_subject=True, recipe=True, preview=preview)
            pantry = _pantry_scores(views[:, :512])
            names, units, _ = _ingredient_embeddings()
            eval_kwargs = {"preview": preview}
            if isinstance(views, _RecipeViews):
                eval_kwargs["unified"] = views.unified
            if fast_pred is not None:
                eval_kwargs["fast_pred"] = fast_pred
            subject, block_guesses = recipe_subject.evaluate(views, pantry, names, _HOUSEHOLD_PRODUCTS, **eval_kwargs)
            if subject:
                subject = _pepper_stir_fry(rgb, views, subject)
                suggested = []
                for name in subject.get("items", []):
                    index = names.index(name) if name in names else None
                    suggested.append({"name": name, "amount": None, "unit": units[index] if index is not None else "",
                                      "confidence": round(float(pantry[:, index].max()), 3) if index is not None else 0.0})
                return {"engine": "mobileclip", "subject": subject,
                        "ingredients": _merge_ingredients([*typed, *suggested], mode="recipe")}
        except Exception as error:
            block_guesses = True
            _LOG.warning("Recipe subject unavailable (%s)", type(error).__name__)
    # Only run the full OCR reader for a package or an unresolved subject.
    recognized = _recognize_package(image)
    match = None if recognized else _fast_subject(image)
    if recognized or match:
        items = recognized or [_grocery_item(match.name, match.similarity)]
        result = {"engine": "ocr" if recognized else "grocery",
                  "ingredients": _merge_ingredients([*items, *typed], mode="recipe")}
        if len(items) == 1:
            name = items[0]["name"]
            kind = _photo_ingredient_kind(name, items[0].get("kind"))
            result["subject"] = {"name": name, "source": "package", "kind": "食物" if kind == "食材" else kind}
        return result
    if block_guesses:
        return {"engine": "fallback", "ingredients": typed}
    if views is not None:
        if len(views) < 2:
            return {"engine": "mobileclip", "ingredients": typed}
        # Preserve strong ingredient evidence without promoting an ingredient
        # list to a dish title. Never infer food from an arbitrary background.
        ingredients = [row for row in _rank_ingredients(views[:, :512], single_subject=False)
                       if row["confidence"] >= .255 and row["name"] not in _HOUSEHOLD_PRODUCTS]
        return {"engine": "mobileclip", "ingredients": _merge_ingredients([*typed, *ingredients], mode="recipe")}
    return _local_analysis(image, [], mode="recipe", text=text, single_subject=False)


def preview_recipe(image_bytes: bytes) -> dict:
    """Read a single small preview in memory. No cover, storage or remote provider."""
    with _MODEL_LOCK:
        image = _read_image(image_bytes)
        return _dish_suggestion(image, "") or _recipe_analysis(image, "", preview=True)


_PACKAGED_UNITS = frozenset({"瓶", "盒", "袋", "包", "罐", "桶", "听", "支", "管", "抽", "杯"})
_PACKAGED_ITEM_RE = re.compile(
    r"奶|乳|汁|茶|酒|酱|醋|饮|水|可乐|雪碧|苏打|咖啡|喷雾|消毒|洗洁|洗衣|洗发|沐浴|洗手|牙膏|纸巾|湿巾|"
    r"吐司|面包|豆腐|零食|饼干|薯片|罐头|芝士|黄油|奶油|鸡精|盐|糖|淀粉|调料|火锅底料|面条|挂面|速冻|汤圆|饺子"
)
_FRESH_PRODUCE_ITEMS = frozenset({
    "番茄", "西红柿", "圣女果", "青菜", "小青菜", "小白菜", "油菜", "大白菜", "娃娃菜",
    "包菜", "卷心菜", "紫甘蓝", "菠菜", "生菜", "油麦菜", "空心菜", "韭菜", "西兰花", "花菜", "菜花",
    "胡萝卜", "白萝卜", "土豆", "红薯", "紫薯", "芋头", "山药", "莲藕", "竹笋", "莴笋", "芦笋",
    "黄瓜", "西葫芦", "丝瓜", "苦瓜", "冬瓜", "南瓜", "贝贝南瓜", "茄子", "玉米",
    "青椒", "彩椒", "甜椒", "辣椒", "小米椒", "洋葱", "大蒜", "生姜", "小葱", "大葱", "芹菜", "香菜",
    "豆角", "四季豆", "豌豆", "荷兰豆", "毛豆", "豆芽", "秋葵", "茼蒿", "芥蓝", "豌豆苗", "蒜薹",
    "香菇", "金针菇", "木耳", "银耳", "杏鲍菇", "平菇", "口蘑", "鸡腿菇", "茶树菇", "蘑菇", "海带",
    "苹果", "青苹果", "香蕉", "橙子", "橘子", "柚子", "西柚", "柠檬", "青柠", "葡萄", "青提",
    "桃子", "油桃", "西瓜", "哈密瓜", "甜瓜", "芒果", "木瓜", "菠萝", "梨", "猕猴桃",
    "牛油果", "火龙果", "石榴", "椰子", "椰青", "百香果", "无花果", "山竹", "李子", "柿子",
})


def _is_packaged_fridge_item(name: str, unit: str = "") -> bool:
    if name in _CONTAINER_UNITS:
        return False
    if unit in _PACKAGED_UNITS:
        return True
    if infer_fridge_defaults(name)[1] in _PACKAGED_UNITS:
        return True
    return bool(_PACKAGED_ITEM_RE.search(name))


def _is_fresh_produce_item(name: str, unit: str = "") -> bool:
    if not name or name in _HOUSEHOLD_PRODUCTS or _is_packaged_fridge_item(name, unit):
        return False
    return name in _FRESH_PRODUCE_ITEMS


def _fast_fridge_analysis(fast_pred, text: str) -> dict | None:
    """Fast-path produce/pantry recognition using CloudFoodNet's 512-d CLIP embedding (~0.2ms).

    Only short-circuits MobileCLIP2 when top-1 similarity and margin are unambiguous and
    not challenged by non-food/pet subjects. Returns None to escalate ambiguous items.
    """
    if fast_pred is None or getattr(fast_pred, "clip_emb", None) is None:
        return None
    try:
        vec = fast_pred.clip_emb[None].astype(np.float32)
        names, units, _ = _ingredient_embeddings()
        if (gmatch := _grocery_match(vec, min_score=0.78, min_margin=0.06)) is not None:
            typed = _text_ingredients(text, mode="fridge") if text else []
            return {"ingredients": _merge_ingredients([*typed, gmatch], mode="fridge"), "engine": "fastnet"}
        scores = _pantry_scores(vec)[0]
        order = np.argsort(-scores, kind="stable")
        if len(order) < 2:
            return None
        first, second = int(order[0]), int(order[1])
        s1, s2 = float(scores[first]), float(scores[second])
        gap = s1 - s2
        if not ((s1 >= 0.285 and gap >= 0.032) or (s1 >= 0.320 and gap >= 0.020)):
            return None
        # Guard against non-food/pet/household bottles slipping into pantry food guesses
        if names[first] not in _HOUSEHOLD_PRODUCTS:
            ov = recipe_subject._open_vocab_summary(fast_pred.clip_emb, set(fast_pred.names))
            if ((ov.get("top_group") in ("宠物", "生活用品") and ov.get("top_sim", 0.0) >= s1 - 0.015)
                    or ov.get("best_nonfood_sim", 0.0) >= s1 - 0.015):
                return None
        typed = _text_ingredients(text, mode="fridge") if text else []
        predicted: list[PhotoIngredient] = [
            {"name": names[first], "amount": None, "unit": units[first], "confidence": round(s1, 3)}
        ]
        if s2 >= 0.22 and gap <= 0.032:
            predicted.append({"name": names[second], "amount": None, "unit": units[second], "confidence": round(s2, 3)})
        return {"ingredients": _merge_ingredients([*typed, *predicted], mode="fridge"), "engine": "fastnet"}
    except Exception as error:
        _LOG.debug("Fast fridge recognition unavailable (%s)", type(error).__name__)
        return None


def _sanitize_photo_result(result: dict, *, mode: str, text: str) -> dict:
    av = openai_agent.expand_avoid_terms([], text) if mode == "recipe" and text else []
    veg = openai_agent.requests_all_veg(text) if mode == "recipe" and text else False
    return openai_agent._sanitize_vision_toxic_chem(result, mode=mode, avoid_terms=av, all_veg=veg)


def _merge_openai_vision_result(raw: dict, *, mode: str, text: str, keep_subject_box: bool = False) -> dict:
    typed = _text_ingredients(text, mode=mode) if text else []
    merged = _merge_ingredients([*(raw.get("ingredients") or []), *typed], mode=mode)
    result: dict = {"engine": "openai_vision", "ingredients": merged}
    if isinstance(raw.get("items"), list):
        result["items"] = [dict(it) if isinstance(it, dict) else it for it in raw["items"]]
    if "subject" in raw and isinstance(raw["subject"], dict):
        result["subject"] = raw["subject"]
    if raw.get("tip"):
        result["tip"] = raw["tip"]
    if keep_subject_box and raw.get("subject_box") is not None:
        result["subject_box"] = raw["subject_box"]
    if mode == "fridge":
        result = openai_agent._sanitize_fridge_vision_result(result, text, today=openai_agent._now_china().date())
    return _sanitize_photo_result(result, mode=mode, text=text)


def _adaptive_sticker_start_side(subject: Image.Image, default_side: int = 512) -> int:
    """Avoid a second render for larger requested sizes on dense textures."""
    if default_side <= 512:
        return default_side
    thumb = subject.resize((96, 96), Image.Resampling.BILINEAR)
    arr = np.asarray(thumb, dtype=np.int16)
    alpha = arr[..., 3] > 32
    fill = float(alpha.mean())
    if fill < 0.62:
        return default_side
    rgb = arr[..., :3]
    dx = np.abs(np.diff(rgb, axis=1)).mean(axis=2)
    dy = np.abs(np.diff(rgb, axis=0)).mean(axis=2)
    edge_energy = float(dx[alpha[:, 1:]].mean() if alpha[:, 1:].any() else 0.0) + float(dy[alpha[1:, :]].mean() if alpha[1:, :].any() else 0.0)
    # Dense high-frequency textures benefit from a smaller first pass.
    if (fill >= 0.72 and edge_energy > 22.0) or (fill >= 0.62 and edge_energy > 30.0):
        return min(default_side, 512)
    return default_side


def _encode_hd_cutout(subject: Image.Image, *, start_side: int) -> tuple[bytes, bool, Image.Image]:
    """Render an HD Nosh Pro sticker with a white rim and warm shadow within the PNG budget."""
    side = _adaptive_sticker_start_side(subject, start_side)
    while True:
        canvas = _cutout_canvas(subject, side, sticker=True)
        png = _png_bytes(canvas, compress_level=4)
        if len(png) <= _MAX_HD_STICKER_PNG_BYTES:
            return png, True, canvas
        if side <= 256:
            raise ValueError("Cutout exceeds PNG size limit")
        side = max(256, round(side * 0.92 * math.sqrt(_MAX_HD_STICKER_PNG_BYTES / len(png))))


def _encode_nosh_pro_sticker(subject: Image.Image, *, start_side: int = 512) -> tuple[bytes, bool]:
    png, applied, _ = _encode_hd_cutout(subject, start_side=start_side)
    return png, applied


def _raw_fpn_alpha(
    rgb: Image.Image, pred: dish_fast.FastPrediction | None, mode: str, *, attempted: set[str] | None = None,
    parallel: bool = False,
) -> np.ndarray | None:
    """Keep all objects until semantic selection. Local box retries use only FPN."""
    if pred is None or not dish_fast._valid_mask(pred.alpha):
        return None
    mask = pred.alpha
    uncertainty = np.mean(mask * (1 - mask))
    if mask.max() < .65 or np.mean(mask > .45) > .97 or uncertainty > .115:
        return None
    if attempted is not None:
        # A strictly binary prediction has lost every soft boundary sample needed
        # for full-context matting. Keep it as the seed if a second graph is available.
        fused = _fusion_probability(
            rgb, pred, attempted, parallel=parallel, plated=mode == "recipe", missing_soft_edges=uncertainty == 0,
        )
        if fused is not None:
            mask = fused
    guided = cutout_polish.rgb_guided_alpha(rgb, mask)
    if np.count_nonzero(guided >= 96) < 16 or np.mean(guided > 128) > .97:
        return None
    return guided


@dataclass(frozen=True)
class _FullContextMatte:
    rgb: Image.Image
    alpha: np.ndarray | None
    fast_pred: dish_fast.FastPrediction | None
    source: Literal["fpn", "u2net", "border"] | None
    attempted_masks: frozenset[str] = frozenset()

    @property
    def fpn_pred(self) -> dish_fast.FastPrediction | None:
        # A rejected FPN mask can still have a useful classification embedding.
        return self.fast_pred if self.source == "fpn" else None


def _precompute_matte(
    rgb: Image.Image, mode: str, *, waiting_for_vision: Callable[[], bool] | None = None,
) -> _FullContextMatte:
    """Keep every plausible foreground component until we know the user's subject."""
    fast_pred = None
    attempted: set[str] = set()
    if min(rgb.size) >= 64 and _has_detail(rgb):
        try:
            _evict_for("dish_fast")
            fast_pred = dish_fast.predict(rgb)
            # Network latency alone never justifies evicting the FPN graph for U²-Net.
            raw = _raw_fpn_alpha(rgb, fast_pred, mode, attempted=attempted, parallel=False)
            if raw is not None:
                return _FullContextMatte(rgb, raw, fast_pred, "fpn", frozenset(attempted))
        except Exception as error:
            _LOG.warning("Full-context FPN matte unavailable (%s)", type(error).__name__)

    u2_path = _find_model("u2netp.onnx")
    alpha_img: Image.Image | None = None
    if u2_path is not None and "u2net" not in attempted:
        try:
            if mode == "recipe" and "recipe" not in attempted:
                attempted.add("recipe")
                alpha_img = _recipe_mask(rgb, u2_path)
            if alpha_img is None:
                attempted.add("u2net")
                alpha_img = _model_mask(rgb, u2_path)
        except Exception as error:
            _LOG.warning("Full-context U2NetP unavailable (%s)", type(error).__name__)
    source = "u2net"
    if alpha_img is None or not _usable_mask(alpha_img):
        source = "border"
        alpha_img = _border_mask(rgb)
        if not _usable_mask(alpha_img):
            return _FullContextMatte(rgb, None, fast_pred, None, frozenset(attempted))
    alpha_img = _refine_generated_mask(rgb, alpha_img, max_work=448, min_contrast=12.)
    return _FullContextMatte(rgb, np.asarray(alpha_img, dtype=np.uint8), fast_pred, source, frozenset(attempted))


def _full_context_raw_alpha(
    rgb: Image.Image, mode: str,
) -> tuple[np.ndarray | None, dish_fast.FastPrediction | None]:
    """For cutout alone, return the matte and only the prediction that produced it."""
    matte = _precompute_matte(rgb, mode)
    return matte.alpha, matte.fpn_pred


def _unboxed_primary_mask(
    rgb: Image.Image, raw: np.ndarray, fpn_pred: dish_fast.FastPrediction | None, *,
    single_subject: bool, plated: bool,
) -> tuple[np.ndarray | None, tuple[int, int, int, int] | None]:
    """Without semantic guidance, reapply local gates before using the full-context matte."""
    try:
        if fpn_pred is not None and not (dish_fast._can_refine_mask(rgb)
                                         and dish_fast._reliable_mask(fpn_pred.alpha, plated=plated)):
            return None, None
        alpha, box = cutout_polish.isolate_primary_subject(
            raw, rgb=rgb, single_subject=single_subject or plated, allow_close_neighbors=plated,
        )
        if box is not None and _usable_mask(alpha):
            return alpha, box
    except Exception as error:
        _LOG.warning("Precomputed subject isolation unavailable (%s)", type(error).__name__)
    return None, None


def _pixel_box(rgb: Image.Image, box: list[int]) -> tuple[int, int, int, int]:
    return tuple(round(v * side / 1000) for v, side in zip(box, rgb.size * 2))


def _expanded_box(rgb: Image.Image, box: tuple[int, int, int, int], ratio: float) -> tuple[int, int, int, int]:
    x0, y0, x1, y1 = box
    dx, dy = round((x1 - x0) * ratio), round((y1 - y0) * ratio)
    return max(0, x0 - dx), max(0, y0 - dy), min(rgb.width, x1 + dx), min(rgb.height, y1 + dy)


def _box_evidence(alpha: np.ndarray | None, box: tuple[int, int, int, int]) -> tuple[float, float, float, float]:
    """Measure coverage, spill, sustained edge crossings and weak/competing foreground."""
    import cv2

    if alpha is None:
        return 0., 1., 0., 0.
    x0, y0, x1, y1 = box
    local = alpha[y0:y1, x0:x1]
    hits = np.count_nonzero(local >= 96)
    strong = local >= 166
    # Probe outside the edge to ignore antialiasing and small box rounding errors.
    dx, dy = max(2, round(.04 * (x1 - x0))), max(2, round(.04 * (y1 - y0)))
    crossings = [0.]
    for plane, start, end, step, lo, hi in (
        (alpha, y0, y1, dy, x0, x1), (alpha.T, x0, x1, dx, y0, y1),
    ):
        if start >= step:
            crossings.append(np.mean(np.min(plane[start - step:start + 1, lo:hi], axis=0) >= 166))
        if end + step <= len(plane):
            crossings.append(np.mean(np.min(plane[end - 1:end + step, lo:hi], axis=0) >= 166))
    _, _, stats, _ = cv2.connectedComponentsWithStats(strong.view(np.uint8), connectivity=8)
    largest = stats[1:, cv2.CC_STAT_AREA].max(initial=0)
    pollution = (hits - largest) / max(1, hits)
    return hits / local.size, 1 - hits / max(1, np.count_nonzero(alpha >= 96)), max(crossings), pollution


def _box_envelope(cv2, gated: np.ndarray, box: tuple[int, int, int, int]) -> np.ndarray:
    """Feather the outer tenth, exempting confident paths to thin extensions."""
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    yy, xx = np.ogrid[:gated.shape[0], :gated.shape[1]]
    dx = np.maximum(x0 - xx, xx - x1 + 1).astype(np.float32) / bw
    dy = np.maximum(y0 - yy, yy - y1 + 1).astype(np.float32) / bh
    distance = np.maximum(dx, dy)
    envelope = cutout_polish._smoothstep((.22 - distance) / .10)
    high = (gated >= 166).view(np.uint8)
    outside = (distance > 0) & (high > 0)
    # A wide outside core (e.g. another cup) stops propagation, even if
    # a confident neck connects it to the selected subject.
    radius = max(3, round(min(bw, bh) * .055))
    core = cv2.morphologyEx(outside.view(np.uint8), cv2.MORPH_OPEN, None, iterations=radius,
                           borderType=cv2.BORDER_CONSTANT, borderValue=0)
    high[core > 0] = 0
    n, labels = cv2.connectedComponents(high, connectivity=8)
    if n > 1:
        hits = np.bincount(labels[y0:y1, x0:x1].ravel(), minlength=n)
        main = 1 + np.argmax(hits[1:])
        if hits[main] >= 4:
            envelope[labels == main] = 1.
    return np.rint(gated * envelope).astype(np.uint8)


def _clean_box_edges(cv2, rgb: Image.Image, region: tuple[int, int, int, int], gated: np.ndarray) -> None:
    """Remove only supported exterior shadows and thin bridges in box-local coordinates."""
    h, w = gated.shape
    if min(w, h) < 24:
        return
    scale = min(1., 320 / max(h, w))
    size = max(1, round(w * scale)), max(1, round(h * scale))
    work = cv2.resize(gated, size, interpolation=cv2.INTER_AREA) if scale < 1 else gated
    binary = (work >= 96).astype(np.uint8)
    drop = np.zeros_like(binary)
    if np.any((work > 0) & (work < 166)):
        pixels = np.asarray(rgb.crop(region))
        if scale < 1:
            pixels = cv2.resize(pixels, size, interpolation=cv2.INTER_AREA)
        _, shadow = cutout_polish._edge_and_shadow(pixels, work)
        drop[shadow] = 1
        binary[shadow] = 0
    # Only transfer explicit removals. Resampling the whole support would
    # erase one-pixel straws and handles that disappear at working resolution.
    drop |= binary - cutout_polish._detach_neck_appendages(binary)
    if drop.any():
        if scale < 1:
            drop = cv2.resize(drop, (w, h), interpolation=cv2.INTER_NEAREST)
        gated[drop != 0] = 0


def _apply_subject_box_guidance(
    raw_alpha: np.ndarray | None, rgb: Image.Image, subject_box: list[int], mode: str,
) -> np.ndarray | None:
    """Score real foreground pixels, then detach clutter even within a single component."""
    import cv2

    cv2.setNumThreads(1)
    w, h = rgb.size
    box = _pixel_box(rgb, subject_box)
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    if min(bw, bh) < 2:
        return None
    coverage, spill, edge_cut, pollution = _box_evidence(raw_alpha, box)
    if coverage < .22 or edge_cut > .28 or pollution > .35:
        # Retry only the FPN. Never recursively run the whole matte stack.
        left, top, right, bottom = _expanded_box(rgb, box, .45)
        if (left, top, right, bottom) == (0, 0, w, h):
            left, top, right, bottom = _expanded_box(rgb, box, .18)
        if (left, top, right, bottom) != (0, 0, w, h):
            try:
                crop = rgb.crop((left, top, right, bottom))
                model_input = crop
                if min(crop.size) < 48:
                    model_input = crop.resize((224, 224), Image.Resampling.BILINEAR)
                _evict_for("dish_fast")
                local = _raw_fpn_alpha(crop, dish_fast.predict(model_input), mode)
                if local is not None:
                    candidate = np.zeros((h, w), np.uint8)
                    candidate[top:bottom, left:right] = local
                    cov, outside, cut, noise = _box_evidence(candidate, box)
                    score = cov * (1 - outside) * (1 - noise) * (1 - .4 * cut)
                    baseline = coverage * (1 - spill) * (1 - pollution) * (1 - .4 * edge_cut)
                    if score > baseline and cov >= min(.22, .8 * coverage):
                        raw_alpha, coverage = candidate, cov
            except Exception as error:
                _LOG.warning("Local subject FPN unavailable (%s)", type(error).__name__)

    # Reject tiny incidental fragments inside a large semantic box (avoids blowing a 4x4 speck up to 640px).
    min_box_hits = max(16, int(bw * bh * 0.015))
    if raw_alpha is None or coverage * bw * bh < min_box_hits:
        return None
    # Bound the expensive distance and component maps to the useful envelope.
    region = _expanded_box(rgb, box, .22)
    left, top, right, bottom = region
    gated = raw_alpha[top:bottom, left:right].copy()
    x0, x1, y0, y1 = x0 - left, x1 - left, y0 - top, y1 - top
    inside = np.s_[y0:y1, x0:x1]
    _clean_box_edges(cv2, rgb, region, gated)
    if np.count_nonzero(gated) > np.count_nonzero(gated[inside]):
        gated = _box_envelope(cv2, gated, (x0, y0, x1, y1))

    # Select the primary subject inside the semantic box by box-centered overlap,
    # preventing an adjacent side object that also touches the box from staying attached.
    n, labels, stats, centroids = cv2.connectedComponentsWithStats((gated >= 96).astype(np.uint8), connectivity=8)
    hits = np.bincount(labels[inside].ravel(), minlength=n)
    box_cx, box_cy = (x0 + x1) * 0.5, (y0 + y1) * 0.5
    box_diag = max(4.0, math.hypot(bw, bh))
    best_cid = 0
    best_score = -1.0
    for cid in range(1, n):
        area = int(stats[cid, cv2.CC_STAT_AREA])
        h_in = int(hits[cid])
        if h_in < 4 or h_in < 0.15 * area:
            continue
        dist = math.hypot(float(centroids[cid][0]) - box_cx, float(centroids[cid][1]) - box_cy) / box_diag
        score = h_in * (0.25 + 0.75 * max(0.0, 1.0 - dist * 1.4))
        if score > best_score:
            best_score = score
            best_cid = cid
    if best_cid <= 0:
        return None
    keep = np.zeros(n, dtype=bool)
    keep[best_cid] = True
    # Keep closely-coupled sub-parts (e.g. disconnected handle/cap) only if inside box and near primary.
    primary_box = stats[best_cid]
    px0, py0 = int(primary_box[cv2.CC_STAT_LEFT]), int(primary_box[cv2.CC_STAT_TOP])
    px1, py1 = px0 + int(primary_box[cv2.CC_STAT_WIDTH]), py0 + int(primary_box[cv2.CC_STAT_HEIGHT])
    primary_area = int(primary_box[cv2.CC_STAT_AREA])
    near_pad = max(4, round(min(bw, bh) * .06))
    for cid in range(1, n):
        if cid == best_cid:
            continue
        area = int(stats[cid, cv2.CC_STAT_AREA])
        h_in = int(hits[cid])
        if h_in < 4 or h_in < 0.50 * area:
            continue
        cx0, cy0 = int(stats[cid, cv2.CC_STAT_LEFT]), int(stats[cid, cv2.CC_STAT_TOP])
        cx1, cy1 = cx0 + int(stats[cid, cv2.CC_STAT_WIDTH]), cy0 + int(stats[cid, cv2.CC_STAT_HEIGHT])
        gap = max(cx0 - px1, px0 - cx1, cy0 - py1, py0 - cy1, 0)
        if gap > near_pad:
            continue
        aligned = min(cx1, px1) > max(cx0, px0) or min(cy1, py1) > max(cy0, py0)
        short, long = sorted((cx1 - cx0, cy1 - cy0))
        dist = math.hypot(centroids[cid, 0] - box_cx, centroids[cid, 1] - box_cy) / box_diag
        part = .04 * primary_area <= area <= .65 * primary_area and short >= 6 and dist < .42
        paired = .35 * primary_area <= area <= 1.5 * primary_area and dist < .4
        slender = long >= max(short * 3, .08 * min(bw, bh)) and gap <= max(3, near_pad * .6)
        if part or (aligned and h_in >= .8 * area and (paired or slender)):
            keep[cid] = True
    support = cv2.dilate(keep[labels].astype(np.uint8), np.ones((7, 7), np.uint8))
    gated[(support == 0) | ((labels > 0) & ~keep[labels])] = 0
    if np.count_nonzero((gated >= 96)[inside]) < min_box_hits:
        return None
    cutout_polish.fill_enclosed_holes(gated, rgb.crop(region))
    if gated.shape == (h, w):
        return gated
    out = np.zeros((h, w), np.uint8)
    out[top:bottom, left:right] = gated
    return out


def _box_guided_hd_cutout(
    image_bytes: bytes,
    subject_box: list[int] | None,
    *,
    mode: str,
    start_side: int = 512,
    precomputed: _FullContextMatte | tuple[Image.Image, np.ndarray | None] | None = None,
    fpn_pred: dish_fast.FastPrediction | None = None,
) -> tuple[bytes, bool]:
    """Render the requested subject in original coordinates, including distant subjects."""
    with _MODEL_LOCK:
        if precomputed is None:
            image = _read_image(image_bytes)
            if image.mode == "RGBA" and image.getchannel("A").getextrema() != (255, 255):
                # On a cache miss the source can already be a finished sticker.
                # Reframing existing transparency would not apply the semantic box.
                return image_bytes, False
            precomputed = _precompute_matte(_on_white(image), mode)
        if isinstance(precomputed, _FullContextMatte):
            rgb, raw, fpn_pred = precomputed.rgb, precomputed.alpha, precomputed.fpn_pred
            attempted_masks = precomputed.attempted_masks
        else:
            rgb, raw = precomputed
            attempted_masks = frozenset()

        box = openai_agent._clean_subject_box(subject_box)
        if box:
            try:
                alpha = _apply_subject_box_guidance(raw, rgb, box, mode)
            except Exception as error:
                _LOG.warning("Subject box refinement unavailable (%s)", type(error).__name__)
                alpha = None
        elif raw is not None:
            alpha, _ = _unboxed_primary_mask(
                rgb, raw, fpn_pred, single_subject=mode == "fridge", plated=mode == "recipe",
            )
        else:
            alpha = None
        # A tiny object can cover far less than 3% of the *full* image.
        if alpha is not None:
            mask = Image.fromarray(alpha)
            try:
                polished, mask, bbox = cutout_polish.polish_cutout(
                    rgb, mask, isolate=False, enhance=True, crop_output=True, target_max_side=600,
                )
            except Exception as error:
                _LOG.warning("HD cutout polish unavailable (%s)", type(error).__name__)
                bbox = mask.getbbox()
                if bbox is not None:
                    polished, mask = rgb.crop(bbox), mask.crop(bbox)
            if _valid_cutout(mask, bbox, rgb.size, subject_box=_pixel_box(rgb, box) if box else None):
                polished.putalpha(mask)
                return _encode_nosh_pro_sticker(polished, start_side=start_side)

        # If both predictions missed, keep any last-resort segmentation
        # inside the semantic crop. Never restore an unrelated central object.
        retry_box = _pixel_box(rgb, box) if box else None
        if retry_box:
            region = _expanded_box(rgb, retry_box, .18)
            if region != (0, 0, *rgb.size) and region[2] > region[0] and region[3] > region[1]:
                x0, y0, x1, y1 = retry_box
                retry_box = (x0 - region[0], y0 - region[1], x1 - region[0], y1 - region[1])
                rgb = rgb.crop(region)
                attempted_masks = frozenset()
        png, cutout, _ = _cutout_png(rgb, allow_fast=True, plated=(mode == "recipe"),
                                     single_subject=mode == "fridge", attempted_masks=attempted_masks, subject_box=retry_box)
        return png, cutout


def refine_cutout_with_box(
    image_bytes: bytes, subject_box: list[int] | None, *, mode: str = "fridge",
) -> tuple[bytes, bool]:
    return _box_guided_hd_cutout(image_bytes, subject_box, mode=mode)


def _vision_timeout(mode: str, text: str) -> float:
    cfg = openai_agent.load_config()
    policy = openai_agent.resolve_task_policy(cfg, f"vision_{mode}", {"note": text})
    return openai_agent._call_timeout(cfg, policy.timeout_s)


def cutout_and_analyze_photo(
    image_bytes: bytes,
    *,
    mode: str,
    text: str = "",
    db_path: str | None = None,
    openid: str = "",
    allow_cache: bool = True,
    expected_delete_gen: int | None = None,
) -> tuple[bytes, bool, dict]:
    text = text[:2000].strip()
    decoded_image: Image.Image | None = None
    precomputed: _FullContextMatte | None = None
    can_use_openai = (
        mode in _MODES
        and openai_agent.is_vision_enabled()
        and (bool(db_path) or openai_agent._TEST_SYNC_TRANSPORT is not None)
    )
    if can_use_openai and _OPENAI_VISION_ADMISSION.acquire(blocking=False):
        admitted = True
        try:
            # Validate format & 4 MP pixel limit BEFORE dispatching a paid OpenAI request!
            with _MODEL_LOCK:
                decoded_image = _read_image(image_bytes)
                supplied_alpha = decoded_image.mode == "RGBA" and decoded_image.getchannel("A").getextrema() != (255, 255)
                orig_rgb = _on_white(decoded_image)
            vision_timeout = _vision_timeout(mode, text)
            vision_deadline = time.monotonic() + vision_timeout

            def _run_openai_vision(rgb: Image.Image) -> dict | None:
                try:
                    return openai_agent.analyze_photo_vision(
                        image_bytes,
                        predecoded_rgb=rgb,
                        mode=mode,  # type: ignore[arg-type]
                        text=text,
                        db_path=db_path,
                        openid=openid,
                        timeout_s=vision_timeout,
                        deadline=vision_deadline,
                        allow_cache=allow_cache,
                        expected_delete_gen=expected_delete_gen,
                    )
                finally:
                    _OPENAI_VISION_ADMISSION.release()

            # Ownership of admission token transfers to the worker task once submitted.
            future = _OPENAI_VISION_POOL.submit(_run_openai_vision, orig_rgb)
            admitted = False
            if not supplied_alpha:
                with _MODEL_LOCK:
                    try:
                        precomputed = _precompute_matte(orig_rgb, mode)
                    except Exception as error:
                        _LOG.warning("Full-context matte unavailable (%s)", type(error).__name__)
                        precomputed = _FullContextMatte(orig_rgb, None, None, None)
            wait_s = max(0., vision_deadline - time.monotonic())
            try:
                ai_result = future.result(timeout=wait_s)
            except openai_agent.AccountDeletedError:
                raise
            except Exception as error:
                if future.cancel():
                    _OPENAI_VISION_ADMISSION.release()
                _LOG.warning("OpenAI vision failed, falling back to local pipeline (%s)", type(error).__name__)
                ai_result = None
            if ai_result:
                if supplied_alpha:
                    with _MODEL_LOCK:
                        png, cutout, _ = _cutout_png(decoded_image, allow_fast=True, plated=mode == "recipe")
                else:
                    png, cutout = _box_guided_hd_cutout(
                        image_bytes, ai_result.get("subject_box"), mode=mode, precomputed=precomputed,
                    )
                return png, cutout, _merge_openai_vision_result(ai_result, mode=mode, text=text)
        finally:
            if admitted:
                _OPENAI_VISION_ADMISSION.release()

    with _MODEL_LOCK:
        image = decoded_image if decoded_image is not None else _read_image(image_bytes)
        attempted_masks = precomputed.attempted_masks if precomputed is not None else frozenset()
        if mode == "recipe":
            fast_holder: list = []
            pre_fast_pred = precomputed.fast_pred if precomputed is not None else None
            try:
                analysis = _dish_suggestion(image, text) or _recipe_analysis(
                    image, text, fast_out=fast_holder, fast_pred=pre_fast_pred,
                )
            except Exception as error:
                _LOG.warning("Recipe analysis failed (%s)", type(error).__name__)
                analysis = {}
            subject = analysis.get("subject") or {}
            plated = subject.get("kind") == "食物" and subject.get("source") in ("dish", "semantic")
            fallback_alpha = None
            mask_pred = fast_holder[0] if fast_holder else pre_fast_pred
            if precomputed is not None and precomputed.alpha is not None:
                fallback_alpha, _ = _unboxed_primary_mask(
                    precomputed.rgb, precomputed.alpha, precomputed.fpn_pred, single_subject=True, plated=plated,
                )
                # Never retry a rejected matte through the unisolated FPN path.
                mask_pred = None
            png, cutout, _ = _cutout_png(image, allow_fast=True, familiar=analysis.get("engine") == "grocery",
                                          plated=plated, single_subject=True, fast_pred=mask_pred,
                                          isolated_alpha=fallback_alpha, attempted_masks=attempted_masks)
            return png, cutout, analysis
        match = _fast_subject(image)
        orig_rgb = precomputed.rgb if precomputed is not None else (_on_white(image) if not match else None)
        fast_pred = precomputed.fast_pred if precomputed is not None and not match else None
        raw_alpha = precomputed.alpha if precomputed is not None else None
        isolated_alpha = pbox = ocr_crop = None
        supplied_alpha = image.mode == "RGBA" and image.getchannel("A").getextrema() != (255, 255)
        if precomputed is not None and raw_alpha is not None:
            isolated_alpha, pbox = _unboxed_primary_mask(
                precomputed.rgb, raw_alpha, precomputed.fpn_pred, single_subject=True, plated=False,
            )
        if not match and orig_rgb is not None and not supplied_alpha and min(orig_rgb.size) >= 64 and _has_detail(orig_rgb):
            try:
                if fast_pred is None:
                    _evict_for("dish_fast")
                    fast_pred = dish_fast.predict(orig_rgb)
                if raw_alpha is None:
                    attempts = set(attempted_masks)
                    fused = _fusion_probability(orig_rgb, fast_pred, attempts, parallel=False, plated=False)
                    attempted_masks = frozenset(attempts)
                    if fused is None:
                        isolated_alpha, pbox = dish_fast.primary_mask_and_box(orig_rgb, fast_pred)
                    else:
                        isolated_alpha, pbox = dish_fast.primary_mask_and_box(orig_rgb, fast_pred, fused=fused)
                if isolated_alpha is not None:
                    ocr_crop = cutout_polish.masked_ocr_crop(orig_rgb, isolated_alpha, pbox)
            except Exception as error:
                _LOG.warning("Fast fridge backbone unavailable (%s)", type(error).__name__)
        # Short-circuit expensive RapidOCR + MobileCLIP2 on unambiguous unpacked produce/vessels
        # that pass the lightweight label check, preserving full OCR for packaged items & text labels.
        fast_analysis = None
        skip_ocr = False
        unpacked_produce = False
        if not match and fast_pred is not None:
            fast_analysis = _fast_fridge_analysis(fast_pred, text)
            if fast_analysis is not None:
                fast_items = fast_analysis.get("ingredients") or []
                unpacked = bool(fast_items) and all(
                    _is_fresh_produce_item(it["name"], it.get("unit", "")) for it in fast_items
                )
                if unpacked and not _may_have_label(ocr_crop or orig_rgb or _on_white(image)):
                    skip_ocr = True
            else:
                # Even when CloudFoodNet is not confident enough to skip MobileCLIP2,
                # check if the top-1 pantry cue is clearly fresh unpacked produce with no text box
                # so we skip redundant full-image OCR retry (~60ms saved per fresh produce photo!).
                try:
                    p_names, p_units, _ = _ingredient_embeddings()
                    p_scores = _pantry_scores(fast_pred.clip_emb[None].astype(np.float32))[0]
                    top_p = int(np.argmax(p_scores))
                    if float(p_scores[top_p]) >= 0.215 and _is_fresh_produce_item(p_names[top_p], p_units[top_p]):
                        unpacked_produce = True
                except Exception:
                    pass
        # Run OCR on the isolated primary subject when available so background clutter
        # (laptops, neighboring packages) cannot hijack the main item.
        if skip_ocr:
            recognized = []
        elif unpacked_produce and not _may_have_label(ocr_crop or orig_rgb or _on_white(image)):
            recognized = []
        elif match and not match.check_label:
            same_sticker = image.mode == "RGBA" and match.similarity >= .98
            recognized = [] if (same_sticker or not _may_have_label(_on_white(image))) else _recognize_package(image)
        else:
            recognized = _recognize_package(ocr_crop or image)
            crop_had_text = bool(getattr(recognized, "has_raw_text", bool(recognized)))
            # A single full-image pass can recover clipped packaging. Skip the redundant
            # full-image pass ONLY when the subject crop is fresh produce AND crop OCR saw zero raw text.
            if ocr_crop is not None and (not unpacked_produce or crop_had_text) and (
                not recognized or any(_needs_package_amount(it) for it in recognized)
            ):
                full_items = _read_full_package(image, pbox)
                if not recognized:
                    recognized = full_items
                else:
                    by_name = {it["name"]: it for it in full_items if it.get("amount") is not None}
                    for item in recognized:
                        if _needs_package_amount(item) and (full := by_name.get(item["name"])):
                            if isinstance(recognized, _PackageItems) and not recognized.accepts_amount(full["amount"], full["unit"]):
                                continue
                            item.update(amount=full["amount"], unit=full["unit"] or item["unit"])
            if match and match.name == "小米椒" and len(recognized) == 1 and recognized[0]["name"] == "小米":
                item = recognized[0]
                recognized = [{**item, "name": match.name, "unit": item["unit"] if item["amount"] else "袋"}]
        # A sticker may be more salient than the peppers underneath.
        # Cross-check ambiguous OCR against the whole photo, before masking.
        original = None
        if len(recognized) == 1 and recognized[0]["name"] == "小米":
            original = ImageOps.pad(_on_white(image), (512, 512), color="white")
        png, cutout, canvas = _cutout_png(image, allow_fast=True, familiar=bool(match), single_subject=True,
                                         fast_pred=fast_pred if raw_alpha is None else None, isolated_alpha=isolated_alpha,
                                         attempted_masks=attempted_masks)
        del image
        try:
            if match and not recognized:
                analysis = _matched_analysis(match, text)
            elif not recognized and fast_analysis is not None:
                analysis = fast_analysis
            else:
                # Only blur/crop the surround when a smaller subject (<45% of frame) sits amid
                # table/kitchen clutter; close-up produce piles & grocery cartons need full context.
                fg_focus = None
                if not recognized and orig_rgb is not None and isolated_alpha is not None and pbox is not None:
                    frame_area = max(1, orig_rgb.width * orig_rgb.height)
                    if (pbox[2] - pbox[0]) * (pbox[3] - pbox[1]) < frame_area * 0.45:
                        fg_focus = cutout_polish.soft_foreground_focus(orig_rgb, isolated_alpha, pbox)
                analysis = _local_analysis(original or fg_focus or orig_rgb or canvas, recognized,
                                           mode=mode, text=text, single_subject=True)
            if not match and not recognized and fast_pred is not None:
                _prefer_pet(analysis, fast_pred.clip_emb)
            if mode == "fridge" and isinstance(analysis, dict):
                analysis = openai_agent._sanitize_fridge_vision_result(analysis, text, today=openai_agent._now_china().date())
        except Exception as error:
            _LOG.warning("Cutout analysis failed (%s)", type(error).__name__)
            analysis = {}
        return png, cutout, analysis


def analyze_food_photo(
    image_bytes: bytes,
    *,
    mode: str = "fridge",
    text: str = "",
    allow_external: bool = True,
    allow_openai: bool = False,
    db_path: str | None = None,
    openid: str = "",
    include_subject_box: bool = False,
    allow_cache: bool = True,
    expected_delete_gen: int | None = None,
) -> dict:
    if mode not in _MODES:
        raise ValueError("识图模式必须为 fridge 或 recipe。")
    text = text[:2000].strip()
    image = _read_image(image_bytes)
    single_subject = False
    if image.mode == "RGBA":
        alpha = image.getchannel("A")
        ix, iy = round(image.width * 0.07), round(image.height * 0.07)
        inner = alpha.crop((ix, iy, max(ix + 1, image.width - ix), max(iy + 1, image.height - iy)))
        total_transparent = alpha.histogram()[0] / max(1, image.width * image.height)
        inner_transparent = inner.histogram()[0] / max(1, inner.width * inner.height)
        single_subject = total_transparent >= 0.28 or inner_transparent >= 0.08
    rgb = _on_white(image)
    if (
        allow_openai
        and openai_agent.is_vision_enabled()
        and (bool(db_path) or openai_agent._TEST_SYNC_TRANSPORT is not None)
        and _OPENAI_VISION_ADMISSION.acquire(blocking=False)
    ):
        try:
            vision_timeout = _vision_timeout(mode, text)
            ai_result = openai_agent.analyze_photo_vision(
                image_bytes,
                predecoded_rgb=rgb,
                mode=mode,  # type: ignore[arg-type]
                text=text,
                db_path=db_path,
                openid=openid,
                timeout_s=vision_timeout,
                deadline=time.monotonic() + vision_timeout,
                allow_cache=allow_cache,
                expected_delete_gen=expected_delete_gen,
            )
            if ai_result is not None:
                return _merge_openai_vision_result(ai_result, mode=mode, text=text, keep_subject_box=include_subject_box)
        except openai_agent.AccountDeletedError:
            raise
        except Exception as error:
            _LOG.warning("OpenAI photo analysis failed, falling back to local pipeline (%s)", type(error).__name__)
        finally:
            _OPENAI_VISION_ADMISSION.release()
    if mode == "recipe":
        with _MODEL_LOCK:
            if suggestion := _dish_suggestion(image, text):
                return _sanitize_photo_result(suggestion, mode="recipe", text=text)
    try:
        if allow_external and (ingredients := _vision_llm(rgb, mode, text)) is not None:
            res = {"ingredients": ingredients, "engine": "vision_llm"}
            if mode == "fridge":
                res = openai_agent._sanitize_fridge_vision_result(res, text, today=openai_agent._now_china().date())
            return _sanitize_photo_result(res, mode=mode, text=text)
    except Exception as error:
        _LOG.warning("Vision LLM photo analysis failed (%s)", type(error).__name__)
    with _MODEL_LOCK:
        if mode == "recipe":
            return _sanitize_photo_result(_recipe_analysis(image, text), mode="recipe", text=text)
        if single_subject:
            match, recognized = _fridge_evidence(image)
            if match and not recognized:
                res = _matched_analysis(match, text)
                res = openai_agent._sanitize_fridge_vision_result(res, text, today=openai_agent._now_china().date())
                return _sanitize_photo_result(res, mode="fridge", text=text)
        else:
            recognized = _recognize_package(rgb)
        res = _local_analysis(rgb, recognized, mode=mode, text=text, single_subject=single_subject and mode == "fridge")
        if mode == "fridge":
            res = openai_agent._sanitize_fridge_vision_result(res, text, today=openai_agent._now_china().date())
        return _sanitize_photo_result(res, mode=mode, text=text)
