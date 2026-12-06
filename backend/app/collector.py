from __future__ import annotations

import csv
import gzip
import hashlib
import io
import json
import logging
import math
import os
import re
import stat
import struct
import tarfile
import zipfile
import zlib
from collections import deque
from collections.abc import Callable, Generator, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from contextvars import ContextVar
from datetime import datetime, timedelta, timezone
from fractions import Fraction
from pathlib import Path, PurePosixPath, PureWindowsPath
from threading import Lock
from time import monotonic, sleep
from typing import Any
from unicodedata import normalize
from urllib.parse import quote, unquote_plus, urlsplit

import httpx
from pydantic import ValidationError

from app.pricing import SHOPPING_PLATFORMS, ingredient_key
from app.schemas import (
    CityProfile, CookingStep, DishCategory, IngredientItem, LocationContextResponse, LocationPOIItem, MarketBenchmarkItem, NearbyMarketItem, Recipe,
    ScalingType, ShoppingPlatformId, StepPhase,
)
from app.store import Store

logger = logging.getLogger(__name__)

MAX_COLLECTOR_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 5000
MAX_ARCHIVE_TOTAL_BYTES = 64 * 1024 * 1024
_MAX_ARCHIVE_ENTRY_BYTES = 2_000_000
_MAX_TAR_METADATA_BYTES = 2 * 1024 * 1024
_MAX_TAR_METADATA_ENTRY_BYTES = 64 * 1024
_TAR_METADATA_TYPES = {tarfile.XHDTYPE, tarfile.XGLTYPE, tarfile.SOLARIS_XHDTYPE, tarfile.GNUTYPE_LONGNAME, tarfile.GNUTYPE_LONGLINK}
_SENSITIVE_QUERY_PARAMS = {
    "key", "api_key", "apikey", "x_api_key", "access_key", "token", "access_token", "auth_token", "refresh_token", "secret", "secret_key",
    "api_secret", "client_secret", "password", "signature",
}
_collector_request_active = ContextVar("collector_request_active", default=False)

_HOWTOCOOK_REPO = "Anduin2017/HowToCook"
_HOWTOCOOK_TREE = f"https://api.github.com/repos/{_HOWTOCOOK_REPO}/git/trees/master"
_HOWTOCOOK_RAW = f"https://raw.githubusercontent.com/{_HOWTOCOOK_REPO}/master/"
_HOWTOCOOK_SOURCE = f"https://github.com/{_HOWTOCOOK_REPO}/blob/master/"
_COOKLIKEHOC_REPO = "Gar-b-age/CookLikeHOC"
_YUNYOUJUN_REPO = "YunYouJun/cook"
_YUNYOUJUN_PATH = "packages/data/recipe.csv"
_YUNYOUJUN_URL = f"https://raw.githubusercontent.com/{_YUNYOUJUN_REPO}/main/{_YUNYOUJUN_PATH}"
_REVERSE_GEOCODE_URL = "https://api.bigdatacloud.net/data/reverse-geocode-client"
_AMAP_URL = "https://restapi.amap.com/v3"
_NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"
_PHOTON_URL = "https://photon.komoot.io/api/"
_WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
_MARKET_URL = "https://push2.eastmoney.com/api/qt/ulist.np/get"
_CPI_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
_CHINA_TIME = timezone(timedelta(hours=8))
_PUPU_CITIES = {"guangzhou", "shenzhen", "foshan", "dongguan", "zhuhai", "fuzhou", "xiamen", "wuhan", "chengdu"}
_QIXIAN_CITIES = {"beijing", "shanghai", "guangzhou", "shenzhen", "tianjin", "wuhan"}
_NEW_PLATFORM_CITIES = {"pupu": _PUPU_CITIES, "qixian": _QIXIAN_CITIES}
_DELIVERY_MINUTES = {"xiaoxiang": 35, "dingdong": 30, "hema": 40, "pupu": 30, "qixian": 40}

# 城市与平台系数是参考价模型的预设权重。
_CITY_DATA = (
    # 拼音代码、城市、区域、WGS-84 纬度、WGS-84 经度、城市系数、小象、叮咚、盒马、渠道特征
    ("shanghai", "上海", "华东", 31.2304, 121.4737, 1.18, .99, .97, 1.04, "叮咚前置仓覆盖密集"),
    ("beijing", "北京", "华北", 39.9042, 116.4074, 1.16, .96, 1.01, 1.05, "小象在主要城区覆盖较强"),
    ("shenzhen", "深圳", "华南", 22.5431, 114.0579, 1.18, .96, 1.01, 1.05, "小象在核心生活圈覆盖较强"),
    ("guangzhou", "广州", "华南", 23.1291, 113.2644, 1.10, .97, .99, 1.04, "多平台覆盖，水产供应丰富"),
    ("hangzhou", "杭州", "华东", 30.2741, 120.1551, 1.12, .99, .97, 1.04, "叮咚前置仓覆盖密集"),
    ("suzhou", "苏州", "华东", 31.2989, 120.5853, 1.08, 1.00, .97, 1.04, "叮咚在苏南主要城区覆盖较强"),
    ("nanjing", "南京", "华东", 32.0603, 118.7969, 1.07, .98, .97, 1.04, "叮咚与小象渠道并行"),
    ("xiamen", "厦门", "华东", 24.4798, 118.0894, 1.06, .98, 1.00, 1.04, "沿海水产供应丰富"),
    ("ningbo", "宁波", "华东", 29.8683, 121.5440, 1.06, .99, .97, 1.03, "叮咚在浙东重点城区覆盖较强"),
    ("wuhan", "武汉", "华中", 30.5928, 114.3055, .96, .95, 1.02, 1.03, "小象主打城区即时配送"),
    ("chengdu", "成都", "西南", 30.5728, 104.0668, .92, .95, 1.02, 1.03, "小象在主城区覆盖较强"),
    ("chongqing", "重庆", "西南", 29.5630, 106.5516, .92, .96, 1.03, 1.04, "小象在中心城区布局较多"),
    ("changsha", "长沙", "华中", 28.2282, 112.9388, .92, .95, 1.02, 1.03, "小象在城区即时零售占优"),
    ("xian", "西安", "西北", 34.3416, 108.9398, .92, .96, 1.03, 1.04, "小象在西安主要生活圈覆盖较强"),
    ("zhengzhou", "郑州", "华中", 34.7466, 113.6254, .93, .96, 1.02, 1.04, "小象在城区有较强覆盖"),
    ("qingdao", "青岛", "华东", 36.0671, 120.3826, .97, .97, 1.02, 1.04, "沿海本地水产供应丰富"),
    ("hefei", "合肥", "华东", 31.8206, 117.2272, .95, .97, .99, 1.04, "小象和叮咚覆盖主要生活圈"),
    ("tianjin", "天津", "华北", 39.0842, 117.2009, 1.03, .96, 1.02, 1.04, "小象在市区覆盖较强"),
    ("kunming", "昆明", "西南", 24.8801, 102.8329, .90, .97, 1.03, 1.04, "本地高原蔬菜供给丰富"),
    ("shenyang", "沈阳", "东北", 41.8057, 123.4315, .90, .97, 1.03, 1.04, "小象覆盖市内主要生活圈"),
    ("wuxi", "无锡", "华东", 31.4912, 120.3119, 1.04, .99, .97, 1.03, "叮咚在苏南主要城区覆盖较强"),
    ("nantong", "南通", "华东", 31.9802, 120.8943, 1.00, 1.00, .98, 1.04, "苏中与上海供应链联系紧密"),
    ("jiaxing", "嘉兴", "华东", 30.7450, 120.7555, 1.01, 1.00, .98, 1.03, "长三角前置仓供应链覆盖"),
    ("shaoxing", "绍兴", "华东", 30.0303, 120.5802, 1.00, .99, .98, 1.04, "浙北前置仓供应链较集中"),
    ("wenzhou", "温州", "华东", 27.9943, 120.6994, 1.03, .99, .98, 1.04, "浙南沿海水产供应丰富"),
    ("fuzhou", "福州", "华东", 26.0745, 119.2965, 1.01, .97, 1.01, 1.04, "闽东水产与本地蔬菜供应丰富"),
    ("foshan", "佛山", "华南", 23.0218, 113.1214, 1.02, .97, .99, 1.03, "广佛连片配送网络"),
    ("dongguan", "东莞", "华南", 23.0207, 113.7518, 1.04, .97, 1.00, 1.04, "广深供应链覆盖主要商圈"),
    ("zhuhai", "珠海", "华南", 22.2707, 113.5767, 1.04, .98, 1.00, 1.04, "珠江口沿海水产供应丰富"),
    ("nanning", "南宁", "华南", 22.8170, 108.3665, .91, .98, 1.03, 1.04, "本地蔬果供应充足"),
    ("haikou", "海口", "华南", 20.0440, 110.1983, 1.00, .99, 1.03, 1.05, "本地热带水果与岛外物流并行"),
    ("guiyang", "贵阳", "西南", 26.6470, 106.6302, .92, .97, 1.03, 1.04, "本地蔬菜和菌菇供应丰富"),
    ("nanchang", "南昌", "华东", 28.6820, 115.8579, .93, .97, 1.02, 1.04, "小象覆盖主要城区生活圈"),
    ("jinan", "济南", "华东", 36.6512, 117.1201, .96, .96, 1.02, 1.03, "小象在主要城区覆盖较强"),
    ("shijiazhuang", "石家庄", "华北", 38.0428, 114.5149, .93, .97, 1.02, 1.04, "京津冀供应链覆盖主要城区"),
    ("taiyuan", "太原", "华北", 37.8706, 112.5489, .92, .98, 1.03, 1.04, "城区即时零售相对集中"),
    ("dalian", "大连", "东北", 38.9140, 121.6147, .98, .98, 1.02, 1.04, "本地海产供应丰富"),
    ("changchun", "长春", "东北", 43.8171, 125.3235, .90, .98, 1.03, 1.04, "主要城区有即时配送覆盖"),
    ("harbin", "哈尔滨", "东北", 45.8038, 126.5349, .89, .98, 1.03, 1.05, "冬季蔬果供应依赖跨区域物流"),
    ("lanzhou", "兰州", "西北", 36.0611, 103.8343, .91, .98, 1.03, 1.05, "本地肉类与高原蔬菜渠道并行"),
    ("urumqi", "乌鲁木齐", "西北", 43.8256, 87.6168, .98, 1.00, 1.04, 1.06, "鲜果蔬供给随季节变化较大"),
    ("yinchuan", "银川", "西北", 38.4872, 106.2309, .92, .99, 1.03, 1.05, "本地肉禽与应季蔬菜供应丰富"),
    # 以下城市中心点取自高德城市地图，已换算为 WGS-84。
    ("jinhua", "金华", "华东", 29.0822, 119.6426, 1.00, .99, 1.01, 1.04, "浙中鲜笋与应季叶菜供应丰富"),
    ("yangzhou", "扬州", "华东", 32.3963, 119.4073, .98, .99, 1.01, 1.04, "江淮时蔬、淡水鱼虾与豆制品常见"),
    ("yantai", "烟台", "华东", 37.4636, 121.4426, .97, .98, 1.02, 1.04, "胶东贝类、鲜海鱼与应季苹果供应丰富"),
    ("luoyang", "洛阳", "华中", 34.6207, 112.4476, .92, .98, 1.03, 1.04, "豫西应季蔬菜与鲜蛋供应充足"),
    ("wuhu", "芜湖", "华东", 31.3544, 118.4277, .94, .98, 1.01, 1.04, "沿江淡水鱼虾、莲藕与时蔬常见"),
    ("mianyang", "绵阳", "西南", 31.4700, 104.6765, .91, .98, 1.03, 1.04, "川北时蔬、鲜猪肉与豆制品供应充足"),
    ("yichang", "宜昌", "华中", 30.6946, 111.2814, .93, .98, 1.03, 1.04, "峡江柑橘与本地淡水养殖鱼供应丰富"),
    ("changzhou", "常州", "华东", 31.8134, 119.9694, 1.02, .98, 1.01, 1.04, "太湖流域淡水鱼虾与应季叶菜常见"),
    ("quanzhou", "泉州", "华东", 24.8774, 118.6712, 1.00, .98, 1.02, 1.04, "闽南沿海鲜鱼、贝类与时蔬供应丰富"),
    ("zhongshan", "中山", "华南", 22.5197, 113.3870, 1.01, .98, 1.00, 1.04, "珠三角叶菜供应稳定，本地有特色脆肉鲩"),
)
CHINA_CITIES = {
    code: CityProfile(
        code=code, name=name, region=region, lat=lat, lng=lng, city_factor=factor,
        platform_multipliers={
            "xiaoxiang": xiaoxiang, "dingdong": dingdong, "hema": hema,
            "pupu": .93 if code in _PUPU_CITIES and region == "华南" else .95 if code in _PUPU_CITIES else 1.0,
            "qixian": .95 if code in _QIXIAN_CITIES else 1.0,
            "duoduo": 1.0,
        },
        strength_note=note,
    )
    for code, name, region, lat, lng, factor, xiaoxiang, dingdong, hema, note in _CITY_DATA
}

_WMO_LABELS = {
    0: "晴朗", 1: "晴间多云", 2: "多云", 3: "阴", 45: "雾", 48: "冻雾",
    51: "小毛毛雨", 53: "毛毛雨", 55: "密集毛毛雨", 56: "小冻毛毛雨", 57: "冻毛毛雨",
    61: "小雨", 63: "中雨", 65: "大雨", 66: "小冻雨", 67: "冻雨",
    71: "小雪", 73: "降雪", 75: "大雪", 77: "米雪",
    80: "小阵雨", 81: "阵雨", 82: "强阵雨", 85: "阵雪", 86: "强阵雪",
    95: "雷雨", 96: "雷雨伴冰雹", 99: "强雷雨伴冰雹",
}
# 各纬度带的每月估温，用于天气服务不可用时保留季节提示。
_MONTHLY_TEMPS = (
    (42, (-14, -9, 0, 9, 16, 21, 24, 22, 16, 8, -2, -11)),
    (37, (-3, 0, 7, 15, 21, 25, 27, 25, 21, 14, 6, 0)),
    (32, (3, 6, 11, 17, 22, 26, 28, 27, 23, 17, 11, 5)),
    (27, (7, 9, 14, 19, 23, 26, 29, 28, 24, 19, 14, 9)),
    (23, (13, 15, 18, 22, 25, 28, 29, 29, 27, 23, 19, 15)),
    (0, (17, 18, 21, 25, 28, 29, 30, 29, 28, 26, 23, 19)),
)


def _client(transport: httpx.BaseTransport | None) -> httpx.Client:
    return httpx.Client(
        transport=transport,
        timeout=httpx.Timeout(18.0, connect=10.0),
        follow_redirects=False,
        headers={"User-Agent": "wanfan-chisha-data-collector/1.0"},
    )


def _redact_url(url: str | httpx.URL) -> str:
    text = str(url)
    parts = urlsplit(text)
    fields = re.split(r"([&;])", parts.query)
    for index, field in enumerate(fields):
        key, equals, _ = field.partition("=")
        if equals and unquote_plus(key).casefold().replace("-", "_") in _SENSITIVE_QUERY_PARAMS:
            fields[index] = f"{key}=***"
    query = "".join(fields)
    return parts._replace(query=query).geturl() if query != parts.query else text


def _outside_collector_request(record: logging.LogRecord) -> bool:
    return not _collector_request_active.get()


# HTTPX logs raw URLs and httpcore can trace response headers, including reflected credentials.
for _http_logger in ("httpx", "httpcore.connection", "httpcore.http11", "httpcore.http2", "httpcore.proxy", "httpcore.socks"):
    logging.getLogger(_http_logger).addFilter(_outside_collector_request)


class _CollectorRequestError(httpx.HTTPError):
    pass


def _get_response(client: httpx.Client, url: str, **params: str | float | int) -> httpx.Response:
    try:
        request = client.build_request("GET", url, params=params or None, headers={"Accept-Encoding": "identity"})
        display_url = _redact_url(request.url)
    except (httpx.InvalidURL, ValueError):
        raise _CollectorRequestError("采集请求 URL 无效") from None
    token = _collector_request_active.set(True)
    try:
        with closing(client.send(request, stream=True, follow_redirects=False)) as response:
            status = response.status_code
            logger.info("采集请求 %s HTTP %d", display_url, status)
            if 300 <= status < 400:
                raise _CollectorRequestError(f"采集重定向已阻止 ({display_url}, HTTP {status})")
            if not response.is_success:
                raise _CollectorRequestError(f"采集请求失败 ({display_url}, HTTP {status})")
            # Consume the wire stream without an unbounded HTTP content decoder.
            if response.headers.get("Content-Encoding", "identity").strip().lower() != "identity":
                raise _CollectorRequestError(f"采集响应使用了不支持的 HTTP 内容编码 ({display_url})")
            length = response.headers.get("Content-Length")
            if length is not None and int(length) > MAX_COLLECTOR_RESPONSE_BYTES:
                raise _CollectorRequestError(f"采集响应超过 {MAX_COLLECTOR_RESPONSE_BYTES} 字节 ({display_url})")
            body = bytearray()
            chunks = response.iter_bytes(chunk_size=65536) if response.is_stream_consumed else response.iter_raw()
            for chunk in chunks:
                if len(body) + len(chunk) > MAX_COLLECTOR_RESPONSE_BYTES:
                    raise _CollectorRequestError(f"采集响应超过 {MAX_COLLECTOR_RESPONSE_BYTES} 字节 ({display_url})")
                body.extend(chunk)
            headers = {"Content-Type": response.headers["Content-Type"]} if "Content-Type" in response.headers else None
            return httpx.Response(status, content=bytes(body), headers=headers)
    except _CollectorRequestError:
        raise
    except Exception as exc:
        raise _CollectorRequestError(f"采集请求失败 ({display_url}, {type(exc).__name__})") from None
    finally:
        _collector_request_active.reset(token)


def _json_payload(client: httpx.Client, url: str, **params: str | float | int) -> Any:
    try:
        return _get_response(client, url, **params).json()
    except _CollectorRequestError as exc:
        logger.debug("%s", exc)
    except (httpx.HTTPError, RecursionError, ValueError) as exc:
        logger.debug("采集响应解析失败 (%s)", type(exc).__name__)
    return None


def _get_json(client: httpx.Client, url: str, **params: str | float | int) -> dict[str, Any]:
    payload = _json_payload(client, url, **params)
    return payload if isinstance(payload, dict) else {}


def _number(value: Any) -> float | None:
    if isinstance(value, str):
        value = value.strip().removesuffix("%").replace(",", "")
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _city_profile(name: str) -> CityProfile | None:
    return CHINA_CITIES.get(name.casefold()) or next(
        (city for city in CHINA_CITIES.values() if name == city.name or f"{city.name}市" in name), None,
    )


def estimate_platform_service(platform_id: ShoppingPlatformId, location: LocationContextResponse | None) -> tuple[bool, str, int]:
    city = location.city_name if location else "标准城市生活圈"
    if SHOPPING_PLATFORMS[platform_id].fulfillment_mode == "next_day_pickup":
        return True, f"{city}支持次日自提，具体自提点以平台为准。", 24 * 60
    profile = _city_profile(city)
    coverage = _NEW_PLATFORM_CITIES.get(platform_id)
    if coverage is not None and (profile is None or profile.code not in coverage):
        return False, f"{city}暂无覆盖估算，配送范围以平台地址校验为准。", 0
    minutes = _DELIVERY_MINUTES[platform_id]
    note = f"{city}城市级覆盖估算，具体地址以平台为准。"
    if location and any(word in f"{location.weather_label} {location.delivery_weather_note}" for word in ("雨", "雪", "冰雹")):
        minutes += 15
    return True, note, minutes


def location_platform_multipliers(city_name: str, micro_factor: float) -> dict[str, float]:
    profile = _city_profile(city_name)
    if micro_factor == 1.0:
        return dict(profile.platform_multipliers) if profile else {}
    multipliers = profile.platform_multipliers if profile else {pid: 1.0 for pid in SHOPPING_PLATFORMS}
    adjustments = (
        {"xiaoxiang": 1.01, "dingdong": .98, "hema": .98, "pupu": .99, "qixian": .99} if micro_factor > 1
        else {"xiaoxiang": .98, "dingdong": 1.02, "hema": 1.03, "pupu": 1.01, "qixian": 1.01}
    )
    return {platform: round(multiplier * adjustments.get(platform, 1.0), 3) for platform, multiplier in multipliers.items()}


def wgs84_to_gcj02(lat: float, lng: float) -> tuple[float, float]:
    """Convert (latitude, longitude) from WGS-84 to GCJ-02 within China."""
    if not (0.8293 <= lat <= 55.8271 and 72.004 <= lng <= 137.8347):
        return lat, lng
    x, y = lng - 105, lat - 35
    shared = (20 * math.sin(6 * x * math.pi) + 20 * math.sin(2 * x * math.pi)) * 2 / 3
    dlat = -100 + 2 * x + 3 * y + .2 * y * y + .1 * x * y + .2 * math.sqrt(abs(x)) + shared
    dlat += (20 * math.sin(y * math.pi) + 40 * math.sin(y * math.pi / 3)) * 2 / 3
    dlat += (160 * math.sin(y * math.pi / 12) + 320 * math.sin(y * math.pi / 30)) * 2 / 3
    dlng = 300 + x + 2 * y + .1 * x * x + .1 * x * y + .1 * math.sqrt(abs(x)) + shared
    dlng += (20 * math.sin(x * math.pi) + 40 * math.sin(x * math.pi / 3)) * 2 / 3
    dlng += (150 * math.sin(x * math.pi / 12) + 300 * math.sin(x * math.pi / 30)) * 2 / 3
    a, ee = 6378245.0, .006693421622965943
    phi = math.radians(lat)
    magic = 1 - ee * math.sin(phi) ** 2
    dlat = math.degrees(dlat * magic ** 1.5 / (a * (1 - ee)))
    dlng = math.degrees(dlng * math.sqrt(magic) / (a * math.cos(phi)))
    return lat + dlat, lng + dlng


def gcj02_to_wgs84(lat: float, lng: float) -> tuple[float, float]:
    wgs_lat, wgs_lng = lat, lng
    for _ in range(8):
        guess_lat, guess_lng = wgs84_to_gcj02(wgs_lat, wgs_lng)
        dy, dx = guess_lat - lat, guess_lng - lng
        if max(abs(dy), abs(dx)) < 1e-9:
            break
        wgs_lat -= dy
        wgs_lng -= dx
    return wgs_lat, wgs_lng


# 离线索引记录小区或商圈的 GCJ-02 参考点。注释中的高德 POI ID 可在 amap.com/place 查询。
# 城市、省、区、名称、街道、地址、商圈、纬度、经度。
_POI_INDEX = (
    ("上海", "上海市", "静安区", "世纪花苑", "彭浦镇", "沪太路909弄", "大宁", 31.272381, 121.433584),  # B00155L2P7
    ("上海", "上海市", "浦东新区", "汤臣一品", "陆家嘴街道", "花园石桥路28弄", "陆家嘴", 31.233010, 121.501529),  # B001558I9G
    ("上海", "上海市", "浦东新区", "张江高科", "张江镇", "张江高科技园区", "张江", 31.201879, 121.580777),  # B001558AXG
    ("上海", "上海市", "徐汇区", "徐家汇", "徐家汇街道", "漕溪北路", "徐家汇", 31.191698, 121.438133),  # BS10873608
    ("北京", "北京市", "朝阳区", "望京西园", "望京街道", "望京街", "望京", 40.004173, 116.474395),  # B000A844UJ
    ("北京", "北京市", "昌平区", "天通苑", "天通苑北街道", "立汤路", "天通苑", 40.075248, 116.412890),  # BV10013446
    ("北京", "北京市", "海淀区", "中关村", "中关村街道", "中关村大街", "中关村", 39.983991, 116.316467),  # BV10013410
    ("北京", "北京市", "朝阳区", "国贸", "建外街道", "建国门外大街1号", "国贸", 39.910885, 116.459134),  # B0LKP5ZIV6
    ("深圳", "广东省", "南山区", "华润城润府", "粤海街道", "铜鼓路与金铜路交汇处", "科技园", 22.549, 113.957),  # 一期参考点
    ("深圳", "广东省", "南山区", "科技园", "粤海街道", "科苑路", "科技园", 22.545900, 113.948639),  # B0FFHOSWRV
    ("广州", "广东省", "天河区", "珠江新城", "猎德街道", "花城大道", "珠江新城", 23.125975, 113.326525),  # B0FFHSJPVI
    ("广州", "广东省", "天河区", "天河公园", "员村街道", "黄埔大道中23号", "员村", 23.128003, 113.366739),  # B00140H465
    ("杭州", "浙江省", "余杭区", "未来科技城", "仓前街道", "文一西路", "未来科技城", 30.288144, 120.001372),  # B0H3RZEZ8O
    ("杭州", "浙江省", "余杭区", "翡翠城梧桐郡", "五常街道", "五常大道325号、338号", "翡翠城", 30.245700, 120.016800),  # B0FFL9EQN2
    ("成都", "四川省", "锦江区", "成都太古里", "春熙路街道", "中纱帽街8号", "春熙路", 30.653358, 104.083809),  # B0FFF6X49V
    ("成都", "四川省", "双流区", "麓湖生态城", "华阳街道", "天府大道南段", "麓湖", 30.467941, 104.070299),  # B0FFI7FD27
    ("成都", "四川省", "武侯区", "玉林小区", "玉林街道", "玉林横街7号", "玉林", 30.6264, 104.0597),  # 玉林片区参考点
    ("武汉", "湖北省", "洪山区", "光谷广场", "关山街道", "珞喻路与民族大道交汇处", "光谷", 30.506016, 114.398936),  # BV10060895
    ("南京", "江苏省", "秦淮区", "新街口步行街", "洪武路街道", "中山南路", "新街口", 32.040268, 118.785524),  # B00190AALZ
    ("苏州", "江苏省", "吴中区", "东方之门", "金鸡湖街道", "星港街199号", "湖西", 31.316770, 120.679983),  # B0LR3UDAXC
    ("重庆", "重庆市", "渝中区", "解放碑步行街", "解放碑街道", "民族路", "解放碑", 29.557253, 106.575329),  # B0FFG33I2E
    ("青岛", "山东省", "市南区", "五四广场", "香港中路街道", "东海西路", "香港中路", 36.062740, 120.384576),  # B021402991
    ("长沙", "湖南省", "芙蓉区", "五一广场", "定王台街道", "五一大道", "五一商圈", 28.196500, 112.977340),  # B02DB066DT
    ("合肥", "安徽省", "蜀山区", "天鹅湖体育公园", "荷叶地街道", "天鹅湖路", "政务区", 31.813446, 117.224195),  # B0FFHGWU52
)
# 高德公开 POI 参考点，可通过 https://www.amap.com/place/{id} 核对名称、地址及 GCJ-02 坐标。
# POI ID、城市、区县、名称、地址、纬度、经度。
_WET_MARKET_INDEX = (
    ("B00155ICH5", "上海", "徐汇区", "尚上鲜·复中市集", "复兴中路1239号", 31.212552, 121.457963),
    ("B001538D44", "上海", "徐汇区", "双峰菜市场", "双峰路300号", 31.181745, 121.448297),
    ("B00155MVT4", "上海", "浦东新区", "御桥农贸市场", "北蔡镇", 31.165881, 121.556306),
    ("B00156EMKE", "上海", "杨浦区", "上海国京农贸市场", "国京路100号", 31.311153, 121.512888),
    ("B000A5BC19", "北京", "朝阳区", "三源里菜市场", "顺源里2号楼东侧", 39.951186, 116.456948),
    ("B000A7ONAF", "北京", "东城区", "朝内南小街菜市场", "朝阳门南小街121号", 39.920805, 116.425634),
    ("B0FFG8QZKV", "广州", "越秀区", "东川新街市", "东川路92号", 23.123445, 113.286940),
    ("B00141JFSX", "广州", "荔湾区", "广州天嘉市场", "赤岗西约路458号", 23.050776, 113.214170),
    ("B02F37W7IO", "深圳", "南山区", "蛇口市场", "渔村路49号", 22.486269, 113.928235),
    ("B0FFJRXDC5", "深圳", "福田区", "福田农产品批发市场", "梅林街110号", 22.562938, 114.036012),
    ("B023B08XN7", "杭州", "西湖区", "文三路农贸市场", "马塍路10-11号", 30.276191, 120.147867),
    ("B0FFGFW71O", "杭州", "拱墅区", "杭州长板巷农副产品综合市场", "长板巷30号", 30.289999, 120.155045),
    ("B001C7TH9F", "成都", "武侯区", "玉林综合市场", "玉林西街12号", 30.626418, 104.059689),
    ("B001C7YB93", "成都", "锦江区", "东城菜市场", "东四横街34号附147号", 30.639516, 104.100629),
    ("B0FFFFP471", "武汉", "东西湖区", "团结生鲜市场（三秀路店）", "吴家山三秀路龙耀华府旁", 30.611157, 114.146713),
    ("B0FFF2SMGS", "武汉", "黄陂区", "四季美综合市场", "汉口北大道与环湖路交叉口西420米", 30.717124, 114.344992),
    ("B0FFI9LKRD", "南京", "秦淮区", "三七八巷农贸市场", "平江府路80-1号", 32.014828, 118.790949),
    ("B0FFFCVMQA", "苏州", "姑苏区", "双塔市集", "石匠弄2号", 31.306840, 120.635401),
    ("B020006B59", "苏州", "姑苏区", "万家邻里新民桥菜市场", "广济路236号", 31.319177, 120.602566),
    ("B0017031CE", "重庆", "渝中区", "棉花街农贸市场", "棉花街18号", 29.561787, 106.582788),
    ("B0FFJYEUYS", "长沙", "开福区", "沙湖桥农贸市场", "刘家冲109号", 28.228986, 112.995143),
    ("B0HUHCM9WC", "长沙", "岳麓区", "锦尚生鲜市场D区", "银杉路锦尚生鲜市场", 28.237472, 112.950578),
    ("B02270JJY3", "合肥", "庐阳区", "白水坝菜市场", "北一环路入口与白一巷交叉口东南100米", 31.878618, 117.280773),
    ("B022716KUS", "合肥", "蜀山区", "大铺头菜市场", "井岗镇荷花东路", 31.854599, 117.187019),
    ("B0JG9C6ZWG", "厦门", "思明区", "第八市场（八市）", "开禾路44号", 24.457902, 118.075017),
    ("B02500451M", "厦门", "思明区", "西林农贸市场", "西林路4号", 24.476198, 118.141395),
    ("B021412FQ2", "青岛", "市南区", "馨大众团岛农贸市场", "四川路31号", 36.061199, 120.298243),
    ("B021406LES", "青岛", "市南区", "青岛水产品批发市场", "莘县路37号", 36.073479, 120.315369),
    ("B0FFKHMQE1", "宁波", "鄞州区", "东海菜市场", "桑田路与民安路交叉口北150米", 29.874866, 121.592768),
    ("B023E078DH", "宁波", "镇海区", "庄市菜场", "鑫隆花园2期", 29.922977, 121.616676),
    ("B001D08WEI", "西安", "碑林区", "东区市场", "文艺路地铁站B口步行270米", 34.239090, 108.954431),
    ("B0IAJX7Y3B", "西安", "碑林区", "南柳巷早市", "丽都名园西1门旁", 34.256677, 108.951611),
    ("B00161205X", "天津", "南开区", "南开地华里菜市场", "中孚路1号", 39.084797, 117.127144),
    ("B00160EFKL", "天津", "河西区", "体北菜市场", "环湖东路与体院北道交叉口北80米", 39.079236, 117.193950),
    ("B017307ID8", "郑州", "金水区", "经八路农贸市场", "经八路11-8号", 34.775632, 113.668996),
    ("B0GKOU924N", "郑州", "金水区", "文化路农贸市场", "时代公寓1号门旁", 34.794401, 113.665374),
    ("B0FFHI0BBJ", "昆明", "五华区", "大观篆新农贸市场", "篆塘路69号", 25.036678, 102.692314),
    ("B0FFHJTF45", "昆明", "官渡区", "关上蔬菜水产品交易市场", "雨龙路921号", 25.007946, 102.754368),
    ("B0HADDBXPP", "沈阳", "沈河区", "大东副食品商场", "东顺城街100号", 41.796487, 123.463922),
    ("B0FFHWR96O", "沈阳", "大东区", "204市场", "黎明三街和睦南一路29号", 41.807381, 123.493366),
    ("B0FFGITR7J", "大连", "沙河口区", "马栏广场农贸市场", "马栏广场地铁站B口步行100米", 38.920326, 121.553491),
    ("B0FFG2THP4", "大连", "中山区", "桃源市场", "桃源桥与解放路交叉口东南50米", 38.884830, 121.654259),
    ("B0FFGGDCFP", "福州", "台江区", "福州南台农贸市场", "老药洲街116号", 26.056661, 119.317887),
    ("B024F036QJ", "福州", "鼓楼区", "庆城农贸市场", "庆城路31号", 26.088558, 119.304969),
    ("B0303063VW", "南宁", "西乡塘区", "五里亭农贸市场", "广西大学地铁站L口步行190米", 22.830856, 108.295531),
    ("B03030TLED", "南宁", "青秀区", "埌西市场", "桂春路10号", 22.806736, 108.364439),
    ("B035301IWC", "贵阳", "南明区", "二戈寨集贸市场", "富源南路186号", 26.508868, 106.732307),
    ("B035302PSB", "贵阳", "云岩区", "三桥综合批发市场", "松坡路19号", 26.586324, 106.663263),
    ("B021306RJT", "济南", "市中区", "济南海鲜大市场", "小梁庄街257号", 36.642451, 116.987683),
    ("B021307IH3", "济南", "济阳区", "新济阳农贸市场", "经一路40号", 36.977567, 117.213519),
    ("B01C3004B5", "哈尔滨", "道里区", "道里菜市场（新一百店）", "尚志大街57号新一百旁", 45.769721, 126.625752),
    ("B01C301765", "哈尔滨", "南岗区", "革新综合市场", "文教街57-3号", 45.752471, 126.665807),
    ("B038202C8O", "海口", "美兰区", "东门市场", "新民东路与大东路交叉口西60米", 20.041206, 110.347280),
    ("B0I6PDLWXI", "海口", "琼山区", "凤翔农贸市场", "城南路与城南一横路交叉口东60米", 19.985955, 110.350667),
    ("B0JAOUV6FF", "长春", "南关区", "永兴市场", "大马路100号", 43.892465, 125.342836),
    ("B0FFF3LN0H", "长春", "朝阳区", "桂林路市场", "桂林路市场3094号", 43.866638, 125.319271),
    ("B015F039KK", "太原", "万柏林区", "迎西菜市场", "太重苏联专家楼东南门南80米", 37.860444, 112.506305),
    ("B0FFI77ZIV", "太原", "小店区", "幸福汇菜市场", "真武路162号幸福天街B1层", 37.728066, 112.576697),
    ("B02410316K", "温州", "鹿城区", "大南门农贸市场", "虞师里81号", 28.008140, 120.662325),
    ("B0I63CZDML", "温州", "瓯海区", "梧田新农贸市场", "月乐东街11号", 27.976799, 120.688476),
)
_CORE_DISTRICTS = frozenset((
    "静安 黄浦 徐汇 长宁 朝阳 海淀 东城 西城 南山 福田 罗湖 天河 越秀 西湖 上城 拱墅 滨江 "
    "秦淮 鼓楼 建邺 玄武 锦江 青羊 高新 高新技术产业开发 武侯 姑苏 工业园 苏州工业园 "
    "江汉 武昌 江岸 洪山 雁塔 碑林 渝中 江北 南岸 市南 芙蓉 岳麓 天心"
).split())
_OUTLYING_DISTRICTS = frozenset("崇明 金山 密云 延庆 平谷 增城 从化 临安 桐庐 淳安 新津 蒲江 大邑 新洲 黄陂".split())
_CORE_BUSINESS_AREAS = ("陆家嘴", "汤臣一品", "静安寺", "徐家汇", "国贸", "中关村", "珠江新城", "金融街", "春熙路", "太古里", "光谷广场", "深圳湾")
_MUNICIPALITIES = {"北京", "上海", "天津", "重庆"}
_NOMINATIM_LOCK = Lock()
_NOMINATIM_INTERVAL = 0.9
_nominatim_next_request = 0.0
_nominatim_cache: dict[tuple[str, str], tuple[float, list[LocationPOIItem]]] = {}


def _amap_key(store: Store | None) -> str:
    if store is not None:
        return store.get_amap_api_key()
    return os.getenv("AMAP_WEB_SERVICE_KEY", "").strip() or os.getenv("AMAP_API_KEY", "").strip()


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _objects(value: Any) -> Iterator[dict[str, Any]]:
    return (row for row in value if isinstance(row, dict)) if isinstance(value, list) else iter(())


def _coordinates(lat: Any, lng: Any) -> tuple[float, float] | None:
    y, x = _number(lat), _number(lng)
    return (y, x) if y is not None and x is not None and -90 <= y <= 90 and -180 <= x <= 180 else None


def _place_key(text: str) -> str:
    return "".join(char for char in normalize("NFKC", text).casefold() if char.isalnum())


def _indexed_pois(keywords: str, city: str) -> Iterator[tuple[LocationPOIItem, str]]:
    profile = _city_profile(city)
    city_key = _place_key(profile.name if profile else city.removesuffix("市"))
    key = _place_key(keywords)
    if not key:
        return
    for city_name, province, district, name, street, address, area, lat, lng in _POI_INDEX:
        if city_key and city_key != _place_key(city_name):
            continue
        name_key = _place_key(name)
        local_key = key.removeprefix(city_name).removeprefix("市").removeprefix(district)
        if local_key and (local_key in name_key or local_key == _place_key(area)):
            yield LocationPOIItem(
                id="local_" + hashlib.sha256(f"{city_name}/{name}".encode()).hexdigest()[:12], name=name,
                address=f"{street}{address}", province=province, city=f"{city_name}市", district=district,
                business_area=area, lat=lat, lng=lng, source="amap_compatible",
            ), street


def _amap_pois(client: httpx.Client, keywords: str, city: str, api_key: str) -> list[LocationPOIItem]:
    data = _get_json(
        client, f"{_AMAP_URL}/place/text", key=api_key, keywords=keywords, city=city, citylimit="false",
        types="120000|120300|120302|190400", offset=10, extensions="all",
    )
    if str(data.get("status")) != "1":
        return []
    results = []
    for row in _objects(data.get("pois")):
        longitude, _, latitude = _text(row.get("location")).partition(",")
        coords = _coordinates(latitude, longitude)
        name, poi_id = _text(row.get("name")), _text(row.get("id"))
        if not (coords and name and poi_id):
            continue
        province = _text(row.get("pname"))
        results.append(LocationPOIItem(
            id=poi_id, name=name, address=_text(row.get("address")), province=province,
            city=_text(row.get("cityname")) or (province if province.removesuffix("市") in _MUNICIPALITIES else ""),
            district=_text(row.get("adname")), business_area=_text(row.get("business_area")) or _text(row.get("businessarea")),
            lat=coords[0], lng=coords[1],
        ))
    return results[:10]


def _normalize_chinese_poi_address(address: dict[str, Any], display_name: str, city_hint: str) -> tuple[str, str, str, str]:
    def fields(*names: str) -> tuple[str, ...]:
        return tuple(_text(address.get(name)) for name in names)

    def is_district(name: str) -> bool:
        return name.endswith(("区", "县", "旗")) and not name.endswith(("小区", "社区", "自治区", "特别行政区", "地区")) and name != "市辖区"

    def prefecture_name(name: str) -> str:
        profile = _city_profile(name)
        if profile and name.casefold() in {profile.code, profile.name}:
            return f"{profile.name}市"
        return name if name.endswith(("市", "州", "地区", "盟")) else ""

    parts = tuple(part.strip() for part in re.split(r"[,，]", display_name)[1:])
    province = _text(address.get("state")) or _text(address.get("province"))
    if not province:
        province = next(
            (name for name in reversed(parts) if name.endswith(("省", "自治区", "特别行政区")) or name.removesuffix("市") in _MUNICIPALITIES), "",
        )

    locality = _text(address.get("city"))
    district_fields = fields("city_district", "district", "county")
    local_fields = fields("suburb", "town", "township", "quarter")
    prefecture, state_district, municipality = fields("prefecture", "state_district", "municipality")
    # 展示地址由小到大排列，从末尾开始找市，避免把县级市当成上级城市。
    city_candidates = (prefecture, state_district, *reversed(parts), municipality, locality)
    prefecture_names = (prefecture_name(name) for name in city_candidates if name and name not in district_fields and name != province)
    city = province if province.removesuffix("市") in _MUNICIPALITIES else next(filter(None, prefecture_names), "")
    if not city:
        city = next(
            (name for name in (city_hint, locality) if name and name not in district_fields and not name.endswith(("区", "县", "旗", "街道", "镇", "乡", "省"))),
            "",
        )
    city = prefecture_name(city) or city

    district = next((name for name in (*district_fields, locality, *local_fields, state_district, municipality, *parts) if is_district(name)), "")
    if not district and city:
        district = next((name for name in (*district_fields, locality, *parts) if name.endswith("市") and name not in {city, province}), "")

    area = next((name for name in fields("business_area", "neighbourhood", "neighborhood", "quarter") if name and not is_district(name)), "")
    if not area:
        area = next((name for name in (*local_fields, *district_fields, locality, *parts) if name.endswith(("街道", "镇", "乡"))), "")
    return province, city, district, area


def _nominatim_pois(client: httpx.Client, keywords: str, city: str, transport: httpx.BaseTransport | None) -> list[LocationPOIItem]:
    global _nominatim_next_request
    cache_key = city, keywords
    if transport is None:
        with _NOMINATIM_LOCK:
            now = monotonic()
            cached = _nominatim_cache.get(cache_key)
            if cached and now < cached[0]:
                return [item.model_copy() for item in cached[1]]
            wait = min(_NOMINATIM_INTERVAL, _nominatim_next_request - now)
            if wait > 0:
                sleep(wait)
            _nominatim_next_request = monotonic() + _NOMINATIM_INTERVAL
    rows = _json_payload(client, _NOMINATIM_URL, **{
        "q": f"{city} {keywords}" if city else keywords, "countrycodes": "cn", "addressdetails": 1, "limit": 8,
        "accept-language": "zh-CN", "format": "jsonv2",
    })
    results = []
    for row in _objects(rows):
        coords = _coordinates(row.get("lat"), row.get("lon"))
        address = _mapping(row.get("address"))
        display = _text(row.get("display_name"))
        name = _text(row.get("name")) or re.split(r"[,，]", display, maxsplit=1)[0]
        if not (coords and name):
            continue
        province, locality, district, area = _normalize_chinese_poi_address(address, display, city)
        osm_type, osm_id = _text(row.get("osm_type")), row.get("osm_id")
        fallback_id = row.get("place_id") or hashlib.sha256(f"{name}/{coords}".encode()).hexdigest()[:12]
        place_id = f"osm_{osm_type}_{osm_id}" if osm_type and osm_id else f"osm_{fallback_id}"
        lat, lng = wgs84_to_gcj02(*coords)
        results.append(LocationPOIItem(
            id=place_id, name=name, address=display, province=province, city=locality, district=district, business_area=area,
            lat=lat, lng=lng, source="amap_compatible",
        ))
    if transport is None and isinstance(rows, list):
        with _NOMINATIM_LOCK:
            if cache_key not in _nominatim_cache and len(_nominatim_cache) >= 128:
                del _nominatim_cache[next(iter(_nominatim_cache))]
            _nominatim_cache[cache_key] = (monotonic() + 3600, [item.model_copy() for item in results])
    return results


def _photon_pois(client: httpx.Client, keywords: str, city: str) -> list[LocationPOIItem]:
    data = _get_json(client, _PHOTON_URL, q=f"{city} {keywords}" if city else keywords, limit=8, countrycode="CN")
    results = []
    for feature in _objects(data.get("features")):
        properties = _mapping(feature.get("properties"))
        geometry = _mapping(feature.get("geometry"))
        point = geometry.get("coordinates")
        if geometry.get("type") != "Point" or not isinstance(point, list) or len(point) < 2:
            continue
        coords = _coordinates(point[1], point[0])
        name = _text(properties.get("name"))
        if not (coords and name):
            continue
        display = _text(properties.get("display_name"))
        province, locality, district, area = _normalize_chinese_poi_address(properties, display, city)
        street = _text(properties.get("street")) + _text(properties.get("housenumber"))
        osm_type, osm_id = _text(properties.get("osm_type")), properties.get("osm_id")
        place_id = f"photon_{osm_type}_{osm_id}" if osm_type and osm_id else "photon_" + hashlib.sha256(f"{name}/{coords}".encode()).hexdigest()[:12]
        lat, lng = wgs84_to_gcj02(*coords)
        results.append(LocationPOIItem(
            id=place_id, name=name, address=display or ", ".join(filter(None, (name, street, area, district, locality, province))),
            province=province, city=locality, district=district, business_area=area, lat=lat, lng=lng, source="amap_compatible",
        ))
    return results


def search_location_pois(
    keywords: str, city: str | None = None, store: Store | None = None, transport: httpx.BaseTransport | None = None,
) -> list[LocationPOIItem]:
    keywords, city_hint = _text(keywords), _text(city)
    keyword_key = _place_key(keywords)
    if not keyword_key:
        return []
    named_city = next((profile.name for profile in CHINA_CITIES.values() if keyword_key.startswith(profile.name)), "")
    search_city = "" if named_city else city_hint
    profile = _city_profile(city_hint)
    preferred_city = _place_key(named_city or (profile.name if profile else city_hint.removesuffix("市")))
    exact_names = {keyword_key}
    if named_city:
        exact_names.add(keyword_key.removeprefix(named_city).removeprefix("市"))

    api_key = _amap_key(store)
    with _client(transport) as client:
        client.timeout = httpx.Timeout(8.0, connect=4.0)
        results = _amap_pois(client, keywords, search_city, api_key) if api_key else []
        if not results:
            for scope in (search_city, "") if search_city else ("",):
                results = _nominatim_pois(client, keywords, scope, transport) or _photon_pois(client, keywords, scope)
                results.extend(poi for poi, _ in _indexed_pois(keywords, scope))
                if results:
                    break
    places: dict[tuple[str, str, str], LocationPOIItem] = {}
    for poi in results:
        places.setdefault((_place_key(poi.city.removesuffix("市")), _place_key(poi.district), _place_key(poi.name)), poi)
    ranked = sorted(places, key=lambda place: (bool(preferred_city) and place[0] != preferred_city, place[2] not in exact_names))
    return [places[place] for place in ranked[:10]]


def _haversine_km(lat: float, lng: float, other_lat: float, other_lng: float) -> float:
    lat1, lat2 = math.radians(lat), math.radians(other_lat)
    half_delta_lng = math.radians(lng - other_lng) / 2
    haversine = math.sin((lat1 - lat2) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(half_delta_lng) ** 2
    return 12742 * math.asin(math.sqrt(min(1.0, haversine)))


def _amap_nearby_markets(client: httpx.Client, lat: float, lng: float, radius: int, api_key: str) -> list[NearbyMarketItem]:
    data = _get_json(
        client, f"{_AMAP_URL}/place/around", key=api_key, keywords="菜市场|农贸市场", location=f"{lng},{lat}", radius=radius, offset=10,
    )
    if str(data.get("status")) != "1":
        return []
    markets = []
    for row in _objects(data.get("pois")):
        longitude, _, latitude = _text(row.get("location")).partition(",")
        coords = _coordinates(latitude, longitude)
        name, poi_id = _text(row.get("name")), _text(row.get("id"))
        if not (coords and name and poi_id) or _haversine_km(lat, lng, *coords) * 1000 > radius:
            continue
        province = _text(row.get("pname"))
        distance = _number(row.get("distance"))
        markets.append(NearbyMarketItem(
            id=poi_id, name=name, address=_text(row.get("address")), district=_text(row.get("adname")),
            city=_text(row.get("cityname")) or (province if province.removesuffix("市") in _MUNICIPALITIES else ""),
            distance_meters=round(distance) if distance is not None and distance >= 0 else None, lat=coords[0], lng=coords[1],
        ))
    return markets[:10]


def search_nearby_markets(
    lat: float | None, lng: float | None, city: str | None, district: str | None, radius: int = 3000,
    store: Store | None = None, transport: httpx.BaseTransport | None = None,
) -> list[NearbyMarketItem]:
    coords = _coordinates(lat, lng)
    if coords and (api_key := _amap_key(store)):
        with _client(transport) as client:
            client.timeout = httpx.Timeout(8.0, connect=4.0)
            markets = _amap_nearby_markets(client, *coords, radius, api_key)
        if markets:
            return markets

    city_hint, district_hint = _text(city), _text(district)
    profile = _city_profile(city_hint)
    city_name = profile.name if profile else city_hint.removesuffix("市")
    if city_hint and not any(row[1] == city_name for row in _WET_MARKET_INDEX):
        return []
    nearby = _nearby_city(*coords) if coords and city_hint else None
    # Keep the city-wide catalog for local city queries and bound coordinate fallback by the requested radius.
    same_city_limit = max(radius * 4, 30_000) if nearby and nearby.name == city_name else radius
    candidates = (
        (row, _haversine_km(*coords, row[5], row[6]) * 1000 if coords else 0.0)
        for row in _WET_MARKET_INDEX
    )
    markets = [
        NearbyMarketItem(
            id=poi_id, name=name, address=address, district=area, city=f"{locality}市", lat=market_lat, lng=market_lng, source="builtin",
            distance_meters=round(distance) if coords else None,
        )
        for (poi_id, locality, area, name, address, market_lat, market_lng), distance in candidates
        if distance <= (same_city_limit if locality == city_name else radius)
    ]
    if coords:
        markets.sort(key=lambda market: market.distance_meters or 0)
    city_matches = [market for market in markets if market.city == f"{city_name}市"]
    district_scope = city_matches if city_hint else markets
    district_matches = [market for market in district_scope if district_hint in (market.district, market.district[:-1])]
    if scoped_markets := district_matches or city_matches:
        return scoped_markets[:10]
    fallback_city = markets[0].city if coords and markets else "上海市"
    return [market for market in markets if market.city == fallback_city][:10]


def _nearby_city(lat: float, lng: float) -> CityProfile | None:
    lat, lng = gcj02_to_wgs84(lat, lng)

    def distance(city: CityProfile) -> float:
        return _haversine_km(lat, lng, city.lat, city.lng)

    nearest = min(CHINA_CITIES.values(), key=distance)
    return nearest if distance(nearest) <= 65 else None


def _reverse_geocode(client: httpx.Client, lat: float, lng: float) -> tuple[str, str, str]:
    data = _get_json(client, _REVERSE_GEOCODE_URL, latitude=lat, longitude=lng, localityLanguage="zh")
    province = _text(data.get("principalSubdivision"))
    locality = _text(data.get("locality"))
    city = _text(data.get("city")) or locality
    province_profile = _city_profile(province)
    if province_profile and province_profile.code in {"beijing", "shanghai", "tianjin", "chongqing"}:
        city = province
    district = _text(data.get("district")) or _text(data.get("districtName"))
    info = data.get("localityInfo")
    administrative = info.get("administrative") if isinstance(info, dict) else None
    if not district and isinstance(administrative, list):
        names = [_text(item.get("name")) for item in administrative if isinstance(item, dict)]
        district = next((name for name in reversed(names) if name.endswith(("区", "县", "旗")) and not name.endswith("自治区")), "")
    if not district and locality.removesuffix("市") not in {city.removesuffix("市"), province.removesuffix("市")}:
        district = locality
    return city, district, province


def _amap_reverse_geocode(client: httpx.Client, lat: float, lng: float, api_key: str) -> dict[str, str]:
    data = _get_json(client, f"{_AMAP_URL}/geocode/regeo", key=api_key, location=f"{lng},{lat}", extensions="all")
    result = _mapping(data.get("regeocode")) if str(data.get("status")) == "1" else {}
    address = _mapping(result.get("addressComponent"))
    if not address:
        return {}
    province = _text(address.get("province"))
    neighborhood = _text(_mapping(address.get("neighborhood")).get("name"))
    aoi_names = [_text(row.get("name")) for row in _objects(result.get("aois")) if _text(row.get("name"))]
    aoi_name = next((name for name in aoi_names if name.endswith(("小区", "花苑", "公寓", "社区", "家园"))), aoi_names[0] if aoi_names else "")
    business_area = next((_text(row.get("name")) for row in _objects(address.get("businessAreas")) if _text(row.get("name"))), "")
    return {
        "city": _text(address.get("city")) or province, "district": _text(address.get("district")), "province": province,
        "street": _text(address.get("township")) or _text(_mapping(address.get("streetNumber")).get("street")),
        "poi": neighborhood or aoi_name or _text(_mapping(address.get("building")).get("name")),
        "address": _text(result.get("formatted_address")), "adcode": _text(address.get("adcode")), "area": business_area,
    }


def _amap_weather(client: httpx.Client, adcode: str, api_key: str) -> dict[str, Any]:
    data = _get_json(client, f"{_AMAP_URL}/weather/weatherInfo", key=api_key, city=adcode, extensions="base")
    if str(data.get("status")) != "1":
        return {}
    current = next(_objects(data.get("lives")), {})
    return {"temperature_2m": current.get("temperature_float") or current.get("temperature"), "label": _text(current.get("weather"))}


def _micro_area_factor(district: str, poi_name: str, business_area: str) -> float:
    district_name = _text(district)
    district_key = re.sub(r"(?:新区|自治县|区|县|市)$", "", district_name)
    if district_key in _OUTLYING_DISTRICTS:
        return .95
    if {district_key, district_name.removesuffix("区")} & _CORE_DISTRICTS:
        return 1.04
    if any(area in f"{poi_name}/{business_area}" for area in _CORE_BUSINESS_AREAS):
        return 1.04
    return 1.0


def resolve_location_context(
    lat: float | None = None,
    lng: float | None = None,
    city: str | None = None,
    store: Store | None = None,
    live_network: bool = True,
    transport: httpx.BaseTransport | None = None,
    *,
    poi_name: str | None = None,
    district: str | None = None,
    reuse_cached_weather: bool = False,
) -> LocationContextResponse:
    """Resolve a city and local price factors, with GCJ-02 coordinates for AMap."""
    city_hint = _text(city)
    poi_hint, district_hint = _text(poi_name), _text(district)
    coordinates = _coordinates(lat, lng)
    api_key = _amap_key(store) if live_network or reuse_cached_weather else ""
    indexed, street = next(_indexed_pois(poi_hint, city_hint), (None, ""))
    poi = indexed
    if poi_hint and not coordinates and live_network:
        matches = search_location_pois(poi_hint, city_hint, store, transport)
        poi = next((item for item in matches if _place_key(item.name) == _place_key(poi_hint)), matches[0] if matches else indexed)
        if indexed and poi and (poi.name != indexed.name or poi.city.removesuffix("市") != indexed.city.removesuffix("市")):
            street = ""
    nearby = _nearby_city(*coordinates) if coordinates else None
    profile = _city_profile(city_hint) or (_city_profile(poi.city) if poi else None) or nearby
    chosen_point = coordinates or ((poi.lat, poi.lng) if poi else None)
    city_center = (profile.lat, profile.lng) if profile and not chosen_point else None
    lat, lng = chosen_point or (wgs84_to_gcj02(*city_center) if city_center else (None, None))

    geocoded_city = poi.city if poi else ""
    province = poi.province if poi else ""
    district_name = district_hint or (poi.district if poi else "")
    resolved_poi = poi.name if poi else poi_hint
    business_area = poi.business_area if poi else ""
    formatted_address = f"{poi.city}{poi.district}{poi.address}" if poi and poi.id.startswith("local_") else (poi.address if poi else "")
    adcode = ""
    official = False
    current: dict[str, Any] = {}
    weather_source = "builtin"
    cache_key = legacy_key = ""
    if (live_network or reuse_cached_weather) and lat is not None and lng is not None:
        # City-only weather cache keys use the WGS-84 center stored in the catalog.
        cache_lat, cache_lng = city_center or (lat, lng)
        legacy_key = f"{cache_lat:.3f},{cache_lng:.3f}:{city_hint}"
        provider_key = hashlib.sha256(api_key.encode()).hexdigest()[:12] if api_key else "compatible"
        cache_key = json.dumps(["v2", round(cache_lat, 5), round(cache_lng, 5), city_hint, poi_hint, district_hint, provider_key], ensure_ascii=False)
        if store is not None:
            cached = store.get_cached_location(cache_key)
            if cached is not None:
                try:
                    context = LocationContextResponse.model_validate(cached)
                except ValidationError:
                    logger.debug("忽略格式无效的天气缓存")
                else:
                    context.platform_multipliers = {
                        **location_platform_multipliers(context.city_name, context.micro_area_factor), **context.platform_multipliers,
                    }
                    return context.model_copy(update={"lat": lat, "lng": lng})

    if live_network and lat is not None and lng is not None:
        with _client(transport) as client:
            client.timeout = httpx.Timeout(3.0, connect=2.0)
            weather_lat, weather_lng = city_center or gcj02_to_wgs84(lat, lng)
            if api_key:
                regeo = _amap_reverse_geocode(client, lat, lng, api_key)
                if regeo:
                    official = True
                    geocoded_city, province, adcode = regeo["city"] or geocoded_city, regeo["province"] or province, regeo["adcode"]
                    profile = _city_profile(city_hint) or _city_profile(geocoded_city) or profile
                    district_name = district_hint or regeo["district"] or district_name
                    resolved_poi = (poi.name if poi else poi_hint) or regeo["poi"]
                    street, formatted_address = regeo["street"] or street, regeo["address"] or formatted_address
                    business_area = regeo["area"] or business_area
                    if adcode:
                        current = _amap_weather(client, adcode, api_key)
                        if _number(current.get("temperature_2m")) is not None:
                            weather_source = "amap"
            if not official and coordinates and nearby is None and not poi:
                geocoded_city, geocoded_district, province = _reverse_geocode(client, weather_lat, weather_lng)
                district_name = district_hint or geocoded_district
                profile = profile or _city_profile(geocoded_city)
            if weather_source != "amap":
                weather = _get_json(
                    client, _WEATHER_URL, latitude=weather_lat, longitude=weather_lng,
                    current="temperature_2m,apparent_temperature,precipitation,weather_code", timezone="Asia/Shanghai",
                )
                current = _mapping(weather.get("current"))
                if _number(current.get("temperature_2m")) is not None:
                    weather_source = "open-meteo"

    month = datetime.now(_CHINA_TIME).month
    season = ("冬季", "春季", "夏季", "秋季")[(month % 12) // 3]
    temperature = _number(current.get("temperature_2m"))
    apparent_temperature = _number(current.get("apparent_temperature"))
    weather_code = _number(current.get("weather_code"))
    live_weather = temperature is not None
    label = (_text(current.get("label")) or _WMO_LABELS.get(weather_code, "实时天气")) if live_weather else "季节估温"
    precipitation = _number(current.get("precipitation")) or 0.0
    rain_or_snow = weather_code is not None and weather_code >= 51 and weather_code in _WMO_LABELS
    is_wet = live_weather and (precipitation > 0 or rain_or_snow or any(word in _text(current.get("label")) for word in ("雨", "雪", "冰雹")))
    if temperature is None:
        latitude = abs(lat) if lat is not None else 31.0
        temperature = next(temps[month - 1] for minimum_latitude, temps in _MONTHLY_TEMPS if latitude >= minimum_latitude)

    cold = temperature < 8
    delivery_note = ""
    if is_wet or cold:
        condition = "雨雪及低温" if is_wet and cold else "雨雪天气" if is_wet else "低温"
        prefix = f"当前{condition}" if live_weather else "按季节估算气温偏低"
        delivery_note = f"{prefix}，生鲜配送可能延迟，建议提前下单或凑满免邮。"

    factor = profile.city_factor if profile else 1.0
    micro_factor = _micro_area_factor(district_name, resolved_poi, business_area)
    city_name = profile.name if profile else geocoded_city or city_hint or "标准城市生活圈"
    context = LocationContextResponse(
        city_name=city_name,
        district_name=district_name, region=province or (profile.region if profile else ""), lat=lat, lng=lng,
        city_factor=factor, city_tier_factor=factor, weather_temp_c=temperature,
        apparent_temp_c=apparent_temperature if live_weather else None, weather_label=label,
        is_rainy_or_cold=is_wet or cold, season_tag=season, platform_multipliers=location_platform_multipliers(city_name, micro_factor),
        delivery_weather_note=delivery_note, live_weather_source=weather_source,
        poi_name=resolved_poi, street_name=street, formatted_address=formatted_address, adcode=adcode,
        micro_area_factor=micro_factor, effective_price_factor=round(factor * micro_factor, 3),
        location_provider="高德地图开放平台" if official else "高德地图兼容定位",
    )
    if store is not None and cache_key and live_weather:
        payload = context.model_dump()
        if not api_key or official:
            store.set_cached_location(cache_key, payload)
        if not (poi_hint or district_hint):
            store.set_cached_location(legacy_key, payload)
    return context


_RECIPE_CATEGORIES = {
    "meat_dish": "荤菜硬菜",
    "aquatic": "水产海鲜",
    "semi-finished": "快手小炒",
    "vegetable_dish": "时令素菜",
    "soup": "暖心汤羹",
    "staple": "主食面饭",
    "breakfast": "早餐轻食",
}
_MARKDOWN_HEADING = re.compile(r"^\s{0,3}(#{1,6})[ \t]+(.+)$")
_LIST_MARKER = re.compile(r"^\s*(?:[-+*]\s+|\d+(?:\.(?!\d)|[)）、])\s*)")
_INGREDIENT_GROUP = re.compile(r"^(?:主料|辅料|配料|调料|调味料|食材|材料|原料)\s*:\s*")
_TOOL_OR_NOTE_GROUP = re.compile(r"^(?:工具|厨具|餐具|注|备注|提示|注意)\s*:")
_CHINESE_NUMERALS = dict(zip("零一二三四五六七八九两半", (0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 2, .5)))
_QUANTITY = r"(?:\d+(?:\s*/\s*\d+|\.\d+)?|\.\d+|[一二两三四五六七八九]?十[一二三四五六七八九]?|[零一二两三四五六七八九半])"
_UNITS = (
    "千克|公斤|kg|毫升|ml|克|g|升|l|斤|两|茶匙|汤匙|小勺|大勺|勺|杯|"
    "个|颗|枚|只|根|条|片|瓣|段|节|朵|把|棵|株|头|块|张|撮|袋|包|盒|份|罐|瓶"
)
_AMOUNT = re.compile(
    rf"(?P<first>{_QUANTITY})(?:\s*(?:(?:{_UNITS})(?![a-z])\s*)?[-~～—至到]\s*(?P<last>{_QUANTITY}))?"
    rf"\s*(?P<unit>{_UNITS})(?![a-z])",
    re.IGNORECASE,
)
_FUZZY_AMOUNT = re.compile(r"适量|少许|少量|若干|一点(?:点)?|酌量")
_TOOL_NAME = re.compile(
    r"(?:锅|煲|烤箱|蒸箱|炸锅|微波炉|烤盘|蒸笼|炒铲|锅铲|铲|砧板|案板|刀|筷子|叉子|勺子|"
    r"漏勺|滤网|容器|碗|盘子|盆|打蛋器|料理机|破壁机|搅拌机|模具|电子秤|纸|保鲜膜|牙签|竹签)$",
)
_NOT_AN_INGREDIENT = re.compile(
    r"^(?:注|如[果需]|建议|使用|需要|根据|可选$|每|总量|以下|一般|当所有|食用人数|份量|时间|最后|准备|步骤|\d+\s*人)",
)
_FOOD_NAME = re.compile(r"[\u3400-\u9fffA-Za-z0-9·/ -]{1,24}")
_WEIGHT_UNITS = {"千克": 1000, "公斤": 1000, "kg": 1000, "斤": 500, "两": 50, "克": 1, "g": 1}
_VOLUME_UNITS = {"升": 1000, "l": 1000, "毫升": 1, "ml": 1, "茶匙": 5, "小勺": 5, "汤匙": 15, "大勺": 15, "勺": 10, "杯": 240}
_PIECE_WEIGHTS = {
    "根": 120, "条": 180, "片": 10, "瓣": 5, "段": 15, "节": 80, "朵": 15, "把": 100, "棵": 120,
    "株": 80, "头": 50, "块": 50, "张": 30, "撮": 2, "袋": 200, "包": 200, "盒": 250, "份": 200, "罐": 250, "瓶": 300,
}
_PANTRY = re.compile(
    r"白糖|砂糖|冰糖|红糖|糖浆|味精|鸡精|味极鲜|豆瓣酱|番茄酱|甜面酱|辣椒酱|沙拉酱|豆豉$|花椒|八角|桂皮|香叶|孜然|"
    r"胡椒|十三香|蚝油|鱼露|虾酱|料酒|黄酒|白酒|淀粉|生粉|干辣椒|酱汁|酱料|^(?:糖|油)$|(?:盐|醋|酱油|生抽|老抽)$|"
    r"^(?:食用|色拉|菜籽|大豆|花生|芝麻|玉米|橄榄|植物|麻|香|猪|牛|鸡|黄)油$|^调味料$|蚕豆酱|牛肉汁|剁椒",
)
_WATER = re.compile(r"^(?:饮用|纯净|清|开|凉|热|冷|温|冰)?水$")
_AROMATICS = re.compile(
    r"^(?:大|小|香|青)?葱(?:白|段|花|丝)?$|^(?:老|生|嫩)?姜(?:片|丝|末)?$|^(?:大|独头)?蒜(?:头|瓣|泥|末|子)?$|^香菜$",
)
_LEAFY_GREENS = (
    "生菜", "油麦菜", "小青菜", "青菜", "菠菜", "空心菜", "茼蒿", "苋菜", "菜心", "小白菜", "鸡毛菜", "小油菜", "芥蓝", "上海青",
    "绿叶菜", "大白菜", "韭菜",
)
_MEATS = ("猪", "牛腩", "牛排", "牛腱", "牛筋", "羊", "鸡", "鸭", "鹅", "排骨", "骨头", "五花", "肉", "火腿", "培根", "腊肠", "香肠")
_SEAFOOD = ("鱼", "鲈", "鳕", "鲤", "鲫", "鳝", "虾", "蟹", "蛤", "蚝", "扇贝", "鲍", "海鲜", "鱿", "海参")
_BEANS = ("豆腐", "豆干", "豆皮", "豆制品", "豆芽", "腐竹", "千张", "菌", "菇", "木耳", "紫菜", "花生", "大豆", "黄豆")
_CUISINES = {
    "川菜": ("川味", "四川", "鱼香", "宫保", "麻婆", "回锅肉", "水煮鱼", "口水鸡"),
    "湘菜": ("湖南", "湘味", "剁椒", "小炒肉"),
    "粤菜": ("广式", "广东", "粤式", "白切鸡", "白灼", "豉汁", "煲仔"),
    "鲁菜": ("山东", "鲁式", "葱烧海参"),
    "江浙菜": ("苏式", "杭帮", "上海", "本帮", "西湖", "清炖狮子头", "东坡肉"),
    "东北菜": ("东北", "锅包肉", "地三鲜"),
    "陕菜": ("陕西", "陕北", "油泼面", "肉夹馍"),
    "闽菜": ("福建", "闽南", "闽式", "佛跳墙"),
    "徽菜": ("徽派", "徽州", "臭鳜鱼"),
    "日式": ("日式", "寿司", "照烧", "丼"),
    "韩式": ("韩式", "韩国"),
    "西式": ("法式", "美式", "意式", "意大利", "意面", "披萨", "三明治", "奶油蘑菇"),
}
_FLAVORS = {
    "香辣": ("香辣", "麻辣", "剁椒", "辣子", "辣椒", "豆瓣酱"),
    "酸甜": ("糖醋", "酸甜", "咕噜", "番茄酱"),
    "蒜香浓郁": ("蒜香", "蒜蓉"),
    "浓油赤酱": ("红烧", "酱烧", "卤"),
    "清淡": ("清蒸", "白灼", "清汤", "白切"),
}
_CALORIES = re.compile(
    r"(?P<per_person>每(?:人|份)(?:份)?)?\s*(?:预估)?(?:卡路里|热量)\s*[:：]\s*(?P<kcal>[\d,.]+)\s*(?:大卡|千卡|kcal)", re.IGNORECASE,
)
_SERVING_COUNT = r"(?:\d+|[一两二三四五六七八九十])"
_SERVINGS = re.compile(
    rf"(?:(?:够|供|适合|按|用量|份量|食用人数)\s*[:：]?\s*({_SERVING_COUNT})(?:\s*[-~～—至到]\s*{_SERVING_COUNT})?\s*[人位]|"
    rf"({_SERVING_COUNT})\s*人份)",
)
_STEP_HEADING = re.compile(r"^(?:操作|(?:制作|烹饪)?步骤|制作(?:过程|方法|$)|烹饪过程|做法)")
_ALTERNATE_METHOD_HEADING = re.compile(r"^(?:方法|做法|方案)\s*[二三四五2-9]")
_DURATION = re.compile(r"(\d+(?:\.\d+)?)(?:\s*[-~～—至到]\s*\d+(?:\.\d+)?)?\s*(小时|分钟|秒)")


def _markdown_text(text: str) -> str:
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return text.replace("\x60", "").replace("**", "").replace("__", "").strip()


def _recipe_folder(source_path: str) -> str:
    parts = PurePosixPath(source_path).parts
    if parts and parts[0] == "dishes":
        parts = parts[1:]
    return parts[0] if len(parts) > 1 and parts[0] in _RECIPE_CATEGORIES else ""


def _quantity(value: str) -> float:
    if value in _CHINESE_NUMERALS:
        return _CHINESE_NUMERALS[value]
    tens, separator, ones = value.partition("十")
    if separator:
        return 10 * _CHINESE_NUMERALS.get(tens, 1) + _CHINESE_NUMERALS.get(ones, 0)
    return float(Fraction(re.sub(r"\s+", "", value)))


def _ingredient_values(name: str, match: re.Match[str] | None, pantry: bool) -> tuple[float, str]:
    if match is None:
        if _WATER.fullmatch(name):
            return 250.0, "ml"
        return (5.0 if pantry else 200.0), "g"

    amount = _quantity(match["first"])
    if match["last"]:
        amount = (amount + _quantity(match["last"])) / 2
    unit = match["unit"].lower()
    if unit in _WEIGHT_UNITS:
        return amount * _WEIGHT_UNITS[unit], "g"
    if unit in _VOLUME_UNITS:
        return amount * _VOLUME_UNITS[unit], "ml"
    if unit in _PIECE_WEIGHTS:
        weight = _PIECE_WEIGHTS[unit]
        if pantry:
            weight = min(weight, 15 if unit in {"根", "块"} else 5)
            if name in {"香叶", "桂皮"} and unit == "片":
                weight = 2
        return amount * weight, "g"
    return amount, "个"


def _parse_ingredient(line: str, allow_unmeasured: bool) -> tuple[IngredientItem, bool] | None:
    optional = "可选" in line or "可省" in line

    def keep_parenthetical_quantity(match: re.Match[str]) -> str:
        text = match[1].strip().removeprefix("约").strip()
        quantity = _AMOUNT.match(text) or _FUZZY_AMOUNT.match(text)
        return f" {quantity[0]}" if quantity else ""

    line = re.sub(r"\(([^()]*)\)", keep_parenthetical_quantity, line).strip().removeprefix("未过期的").strip()
    if _NOT_AN_INGREDIENT.search(line):
        return None
    name, separator, detail = line.partition(":")
    amount = _AMOUNT.search(detail if separator else line)
    fuzzy = _FUZZY_AMOUNT.search(detail if separator else line)
    quantity_match = amount or fuzzy
    if not separator and quantity_match is not None:
        name = line[:quantity_match.start()].strip()
        if not name or name in {"约", "大约"}:
            name = line[quantity_match.end():].strip()
            if not allow_unmeasured:
                name = name.removeprefix("的").strip()
    if not amount and not fuzzy and not allow_unmeasured:
        return None
    name = re.sub(r"(?:大?约|少量|若干)$", "", name.strip(" -：:，、")).strip()
    if not _FOOD_NAME.fullmatch(name) or not re.search(r"[A-Za-z\u3400-\u9fff]", name):
        return None
    if _TOOL_NAME.search(name) or _NOT_AN_INGREDIENT.search(name) or "的用量" in name or len(name.split()) > 3:
        return None

    key = ingredient_key(name)
    is_aromatic = bool(_AROMATICS.match(key))
    is_water = bool(_WATER.fullmatch(key))
    is_pantry = is_aromatic or is_water or bool(_PANTRY.search(key))
    if is_pantry:
        category, scaling, price = "厨房常备调料", ScalingType.STEP if is_aromatic else ScalingType.LOG, .015
    elif any(word in key for word in _SEAFOOD):
        category, scaling, price = "水产海鲜", ScalingType.LINEAR, .055
    elif any(word in key for word in _MEATS) or ("蛋" in key and "蛋白粉" not in key) or key in {"牛奶", "酸奶", "奶酪", "淡奶油"}:
        category, scaling, price = "肉禽蛋", ScalingType.LINEAR, .042
    elif any(word in key for word in _BEANS):
        category, scaling, price = "豆制品与菌菇", ScalingType.LINEAR, .018
    else:
        category, scaling, price = "新鲜蔬菜", ScalingType.LINEAR, .012

    try:
        quantity, unit = _ingredient_values(key, amount, is_pantry)
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    if not math.isfinite(quantity) or quantity <= 0:
        return None
    if is_water:
        price = 0.0
        key = "水"
    elif unit == "个":
        price = .9 if "蛋" in key else price * (500 if category == "肉禽蛋" else 100)
    item = IngredientItem(
        ingredient_id="ing_" + hashlib.sha256(key.encode()).hexdigest()[:12],
        name=name, category=category, amount=quantity, unit=unit, scaling_type=scaling,
        is_optional=optional, is_pantry_staple=is_pantry, ref_price_per_unit=price,
    )
    return item, amount is not None


def _recipe_ingredient_records(sections: dict[str, list[str]]) -> dict[str, tuple[IngredientItem, bool]]:
    ingredients: dict[str, tuple[IngredientItem, bool]] = {}
    for heading, lines in sections.items():
        calculation = heading.startswith("计算")
        if not calculation and not heading.startswith(("必备原料", "原料", "食材", "配料", "材料", "主料", "辅料", "调料")):
            continue
        for raw in lines:
            line = normalize("NFKC", _markdown_text(_LIST_MARKER.sub("", raw))).replace("⁄", "/")
            if not line or _TOOL_OR_NOTE_GROUP.match(line) or raw.lstrip().startswith(("!", "#", "<", ">")):
                continue
            if line.startswith("|"):
                cells = [cell.strip() for cell in line.strip("|").split("|")]
                if len(cells) < 2 or not (_AMOUNT.search(cells[1]) or _FUZZY_AMOUNT.search(cells[1])):
                    continue
                line = f"{cells[0]}: {cells[1]}"
            line = re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", _INGREDIENT_GROUP.sub("", line))
            for part in re.split(r"[,;、](?![^()]*\))", line):
                parsed = _parse_ingredient(part.strip(), allow_unmeasured=not calculation)
                if parsed is None:
                    continue
                item, quantified = parsed
                previous = ingredients.get(item.ingredient_id)
                if previous is None or quantified > previous[1] or (calculation and quantified == previous[1]):
                    ingredients[item.ingredient_id] = parsed
    return ingredients


def _recipe_steps(sections: dict[str, list[str]]) -> list[CookingStep]:
    instructions: list[str] = []
    for heading, lines in sections.items():
        if not _STEP_HEADING.match(heading):
            continue
        list_indent = None
        for line in lines:
            stripped = line.strip()
            if stripped.startswith("### ") and _ALTERNATE_METHOD_HEADING.match(stripped[4:].strip()):
                break
            if not stripped or stripped.startswith(("!", "#", "<", "|")):
                continue
            marker = _LIST_MARKER.match(line)
            instruction = _markdown_text(line[marker.end():] if marker else line)
            if marker:
                instruction = _LIST_MARKER.sub("", instruction, count=1)
            if not instruction:
                continue
            indent = len(line) - len(line.lstrip())
            if list_indent is not None and indent > list_indent:
                instructions[-1] += "\n" + instruction
            else:
                instructions.append(instruction)
                list_indent = indent if marker else None

    steps: list[CookingStep] = []
    for instruction in instructions:
        duration_match = _DURATION.search(normalize("NFKC", instruction))
        seconds = 0
        if duration_match:
            seconds = (_number(duration_match[1]) or 0.0) * {"小时": 3600, "分钟": 60, "秒": 1}[duration_match[2]]
            if not math.isfinite(seconds):
                seconds = 0
        is_marinate = any(word in instruction for word in ("腌制", "腌渍", "腌", "泡发"))
        if any(word in instruction for word in ("炒", "煎", "炸", "爆香", "收汁")):
            phase = StepPhase.ACTIVE_FRY
        elif any(word in instruction for word in ("煮", "炖", "焖", "煲", "蒸", "烤", "空气炸锅")):
            phase = StepPhase.PARALLEL_COOK
        else:
            phase = StepPhase.PREP
        steps.append(CookingStep(
            step_no=len(steps) + 1, phase=phase, instruction=instruction, duration_minutes=seconds / 60 if seconds > 0 else 3.0,
            is_marinate=is_marinate, timer_seconds=math.ceil(seconds) if seconds > 0 else None,
        ))
    return steps


def _markdown_sections(md_text: str) -> tuple[str, dict[str, list[str]]]:
    sections: dict[str, list[str]] = {"": []}
    name = ""
    section = ""
    source_lines = re.sub(r"<!--.*?-->", "", md_text.lstrip("\ufeff"), flags=re.DOTALL).splitlines()
    for line in source_lines:
        heading = _MARKDOWN_HEADING.match(line)
        if heading:
            title = _markdown_text(heading[2].rstrip("#").strip())
            if heading[1] == "#" and not name:
                name = title.removesuffix("的做法").strip()
                continue
            if heading[1] == "##":
                section = title
                sections.setdefault(section, [])
                continue
        sections[section].append(line)

    return name, sections


def _open_recipe(
    name: str, ingredients: list[IngredientItem], steps: list[CookingStep], *,
    recipe_id: str, source_url: str, source_label: str, folder: str = "", base_servings: int = 2,
    difficulty: int = 2, calories: int = 280, tags: list[str] | None = None, tips: str | None = None,
) -> Recipe:
    ingredient_categories = {item.category for item in ingredients if not item.is_optional}
    has_meat = bool(ingredient_categories & {"肉禽蛋", "水产海鲜"})
    has_veg = bool(ingredient_categories & {"新鲜蔬菜", "豆制品与菌菇"})
    if folder == "soup" or not folder and (name.endswith(("汤", "羹")) or tags and "汤" in tags):
        category = DishCategory.SOUP
    elif folder in {"staple", "breakfast"} or not folder and (name.endswith(("饭", "面", "粥", "面条")) or tags and "主食" in tags):
        category = DishCategory.STAPLE
    elif has_meat:
        category = DishCategory.MIXED if has_veg else DishCategory.MEAT
    else:
        category = DishCategory.VEG
    catalog_category = _RECIPE_CATEGORIES.get(folder) or {
        DishCategory.SOUP: "暖心汤羹", DishCategory.STAPLE: "主食面饭", DishCategory.MEAT: "荤菜硬菜",
        DishCategory.MIXED: "快手小炒", DishCategory.VEG: "时令素菜",
    }[category]
    if not folder and category in {DishCategory.MEAT, DishCategory.MIXED} and "水产海鲜" in ingredient_categories and "肉禽蛋" not in ingredient_categories:
        catalog_category = "水产海鲜"

    cuisine = next((style for style, keywords in _CUISINES.items() if any(word in name for word in keywords)), "家常菜")
    ingredient_names = "、".join(item.name for item in ingredients)
    flavor_tags = [tag for tag, words in _FLAVORS.items() if any(word in f"{name}、{ingredient_names}" for word in words)]
    if category == DishCategory.SOUP:
        flavor_tags += ["汤煲", "暖胃"]
    elif folder in {"semi-finished", "breakfast"}:
        flavor_tags.append("快手")
    elif not flavor_tags:
        flavor_tags.append("清淡" if category == DishCategory.VEG else "咸鲜")
    lunchbox_friendly = not any(leaf in f"{name}、{ingredient_names}" for leaf in _LEAFY_GREENS) and not (
        "清蒸" in name and (folder == "aquatic" or "水产海鲜" in ingredient_categories or "鱼" in name)
    )

    return Recipe(
        id=recipe_id, name=name, cuisine=cuisine, category=category,
        catalog_category=catalog_category, source_url=source_url, source_label=source_label,
        base_servings=base_servings, prep_complexity=difficulty, cook_complexity=difficulty, calories_per_base_serving=calories,
        flavor_tags=list(dict.fromkeys([*flavor_tags, *(tags or [])])), lunchbox_friendly=lunchbox_friendly, ingredients=ingredients, steps=steps, tips=tips,
    )


def parse_howtocook_markdown_text(md_text: str, source_path: str) -> Recipe | None:
    """Parse a HowToCook source document that has both ingredients and steps."""
    name, sections = _markdown_sections(md_text)
    listed = _recipe_ingredient_records(sections)
    steps = _recipe_steps(sections)
    if not name or not steps or not (len(listed) >= 2 or any(measured for _, measured in listed.values())):
        return None
    ingredients = [item for item, _ in listed.values()]

    metadata = normalize("NFKC", _markdown_text("\n".join(sections[""])))
    ingredients_text = normalize("NFKC", "\n".join(line for heading, lines in sections.items() if heading.startswith("计算") for line in lines))
    servings = _SERVINGS.search(f"{metadata}\n{ingredients_text}")
    base_servings = max(1, int(_quantity(servings[1] or servings[2]))) if servings else 2
    calories = _CALORIES.search(metadata)
    kcal = _number(calories["kcal"]) if calories else None
    stars = re.search(r"难度\s*[:：]?\s*([★☆]+)", metadata)
    return _open_recipe(
        name, ingredients, steps, recipe_id="oss_htc_" + hashlib.sha256(source_path.encode()).hexdigest()[:16],
        source_url=_HOWTOCOOK_SOURCE + quote(source_path), source_label="HowToCook", folder=_recipe_folder(source_path),
        base_servings=base_servings, difficulty=min(5, max(1, stars[1].count("★"))) if stars else 2,
        calories=round(kcal / (1 if calories["per_person"] else base_servings)) if kcal is not None else 280,
    )


_RecipeRecord = tuple[Recipe, str, str]


def _is_recipe_markdown(path: str) -> bool:
    file = PurePosixPath(path)
    return not file.is_absolute() and ".." not in file.parts and file.suffix.lower() == ".md" and file.stem.lower() not in {"readme", "index"}


class _ArchiveError(ValueError):
    pass


class _ArchiveBudget:
    def __init__(self) -> None:
        self.entries = 0
        self.total_bytes = 0

    def add_entry(self) -> None:
        self.entries += 1
        if self.entries > MAX_ARCHIVE_ENTRIES:
            raise _ArchiveError("归档条目数超过上限")

    def check_member(self, name: str, size: int) -> None:
        path = PureWindowsPath(name)
        if path.anchor or ".." in path.parts or "\\" in name or "\0" in name:
            raise _ArchiveError("归档条目路径不安全")
        if size < 0:
            raise _ArchiveError("归档条目大小无效")
        self.total_bytes += size
        if self.total_bytes > MAX_ARCHIVE_TOTAL_BYTES:
            raise _ArchiveError("归档总解压字节超过上限")


class _BoundedTarStream:
    def __init__(self, stream: gzip.GzipFile) -> None:
        self.stream = stream
        self.remaining = MAX_ARCHIVE_TOTAL_BYTES

    def read(self, size: int) -> bytes:
        chunk = self.stream.read(min(size, self.remaining + 1))
        self.remaining -= len(chunk)
        if self.remaining < 0:
            raise _ArchiveError("归档总解压字节超过上限")
        return chunk


def _archive_recipe_path(name: str, include: Callable[[str], bool]) -> str:
    path = name if include(name) else name.partition("/")[2]
    return path if _is_recipe_markdown(path) and include(path) else ""


def _check_zip_index(content: bytes) -> None:
    # Use the same ZIP64-aware directory bounds as ZipFile, then count headers before ZipInfo allocation.
    end_record = zipfile._EndRecData(io.BytesIO(content))
    if not end_record:
        raise zipfile.BadZipFile("Missing central directory")
    end = end_record[zipfile._ECD_LOCATION]
    offset = end - end_record[zipfile._ECD_SIZE]
    if not 0 <= offset <= end <= len(content):
        raise zipfile.BadZipFile("Invalid central directory bounds")
    budget = _ArchiveBudget()
    while offset < end:
        budget.add_entry()
        if offset + zipfile.sizeCentralDir > end:
            raise zipfile.BadZipFile("Truncated central directory header")
        header = struct.unpack_from(zipfile.structCentralDir, content, offset)
        if header[zipfile._CD_SIGNATURE] != zipfile.stringCentralDir:
            raise zipfile.BadZipFile("Invalid central directory header")
        offset += zipfile.sizeCentralDir + header[zipfile._CD_FILENAME_LENGTH] + header[zipfile._CD_EXTRA_FIELD_LENGTH] + header[zipfile._CD_COMMENT_LENGTH]
    if offset != end:
        raise zipfile.BadZipFile("Truncated central directory entry")


def _archive_documents(content: bytes, include: Callable[[str], bool]) -> Generator[tuple[str, bytes], None, None]:
    budget = _ArchiveBudget()
    if content.startswith((b"PK\x03\x04", b"PK\x05\x06")):
        _check_zip_index(content)
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            for member in archive.infolist():
                budget.check_member(member.orig_filename, member.file_size)
                if member.filename != member.orig_filename:
                    budget.check_member(member.filename, 0)
            for member in archive.infolist():
                if member.is_dir() or stat.S_ISLNK(member.external_attr >> 16) or member.file_size > _MAX_ARCHIVE_ENTRY_BYTES:
                    continue
                if path := _archive_recipe_path(member.filename, include):
                    if member.compress_type not in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED} or member.flag_bits & 1:
                        raise _ArchiveError("归档条目使用了不支持的压缩或加密格式")
                    with archive.open(member) as document:
                        yield path, document.read(_MAX_ARCHIVE_ENTRY_BYTES + 1)
        return

    metadata_bytes = 0

    class BoundedTarInfo(tarfile.TarInfo):
        def _proc_member(self, archive: tarfile.TarFile) -> tarfile.TarInfo:
            nonlocal metadata_bytes
            # tarfile parses extension headers before yielding members, so bound these reads here.
            budget.add_entry()
            if self.type == tarfile.GNUTYPE_SPARSE:
                raise _ArchiveError("归档包含不支持的稀疏条目")
            if self.type in _TAR_METADATA_TYPES:
                metadata_bytes += self.size
                if not 0 <= self.size <= _MAX_TAR_METADATA_ENTRY_BYTES or metadata_bytes > _MAX_TAR_METADATA_BYTES:
                    raise _ArchiveError("归档元数据超过上限")
            return super()._proc_member(archive)

        def _proc_gnusparse_10(self, member: tarfile.TarInfo, pax_headers: dict[str, str], archive: tarfile.TarFile) -> None:
            raise _ArchiveError("归档包含不支持的稀疏条目")

    # Count expanded TAR bytes, including headers and padding skipped by tarfile.
    with (
        gzip.GzipFile(fileobj=io.BytesIO(content)) as stream,
        tarfile.open(fileobj=_BoundedTarStream(stream), mode="r|", tarinfo=BoundedTarInfo) as archive,
    ):
        for member in archive:
            budget.check_member(member.name, member.size)
            if not member.isfile() or member.issparse() or member.size > _MAX_ARCHIVE_ENTRY_BYTES:
                continue
            if path := _archive_recipe_path(member.name, include):
                with archive.extractfile(member) as document:
                    yield path, document.read()


def _markdown_archive(
    client: httpx.Client, repo: str, branch: str, include: Callable[[str], bool], parser: Callable[[str, str], Recipe | None],
) -> list[_RecipeRecord]:
    records: list[_RecipeRecord] = []
    url = f"https://codeload.github.com/{repo}/tar.gz/refs/heads/{branch}"
    try:
        content = _get_response(client, url).content
        with closing(_archive_documents(content, include)) as documents:
            for path, document in documents:
                recipe = parser(document.decode("utf-8-sig", errors="replace"), path)
                if recipe:
                    records.append((recipe, repo, path))
    except (httpx.HTTPError, _ArchiveError, tarfile.TarError, zipfile.BadZipFile, OSError, EOFError, zlib.error) as exc:
        reason = str(exc) if isinstance(exc, (_CollectorRequestError, _ArchiveError)) else type(exc).__name__
        logger.warning("菜谱归档读取失败 (%s): %s", repo, reason)
        return []
    return records


def _howtocook_tree_recipes(client: httpx.Client, selected: set[str], max_recipes: int) -> list[_RecipeRecord]:
    data = _get_response(client, _HOWTOCOOK_TREE, recursive=1).json()
    if not isinstance(data, dict) or not isinstance(data.get("tree"), list):
        raise ValueError("HowToCook 响应缺少有效的目录列表")
    tree = data["tree"]
    candidates: dict[str, set[str]] = {folder: set() for folder in _RECIPE_CATEGORIES if folder in selected}
    for entry in _objects(tree):
        path = _text(entry.get("path"))
        folder = _recipe_folder(path)
        if entry.get("type", "blob") == "blob" and folder in candidates and _is_recipe_markdown(path):
            candidates[folder].add(path)
    paths = {
        folder: deque(sorted(entries, key=lambda path: hashlib.sha256(path.encode()).digest()))
        for folder, entries in candidates.items() if entries
    }

    def fetch(path: str) -> _RecipeRecord | None:
        try:
            response = _get_response(client, _HOWTOCOOK_RAW + quote(path))
        except httpx.HTTPError as exc:
            logger.debug("跳过获取失败的 HowToCook 菜谱 (%s)", type(exc).__name__)
            return None
        recipe = parse_howtocook_markdown_text(response.text, path)
        return (recipe, _HOWTOCOOK_REPO, path) if recipe else None

    records: list[_RecipeRecord] = []
    counts = dict.fromkeys(paths, 0)
    attempts_left = max_recipes + max(8, max_recipes // 2)
    with ThreadPoolExecutor(max_workers=8) as pool:
        while paths and len(records) < max_recipes and attempts_left:
            batch: list[str] = []
            pending_counts = counts.copy()
            for _ in range(min(max_recipes - len(records), attempts_left, 24)):
                if not paths:
                    break
                folder = min(paths, key=pending_counts.__getitem__)
                batch.append(paths[folder].popleft())
                pending_counts[folder] += 1
                if not paths[folder]:
                    del paths[folder]
            attempts_left -= len(batch)
            for record in pool.map(fetch, batch):
                if record:
                    records.append(record)
                    counts[_recipe_folder(record[2])] += 1
    return records


def _howtocook_recipes(client: httpx.Client, max_recipes: int, categories: list[str] | None, prefer_archive: bool) -> list[_RecipeRecord]:
    selected = {folder for folder, label in _RECIPE_CATEGORIES.items() if categories is None or folder in categories or label in categories}
    if not selected:
        return []
    if prefer_archive:
        records = _markdown_archive(client, _HOWTOCOOK_REPO, "master", lambda path: _recipe_folder(path) in selected, parse_howtocook_markdown_text)
        if records:
            grouped = {folder: deque() for folder in _RECIPE_CATEGORIES if folder in selected}
            for record in sorted(records, key=lambda row: hashlib.sha256(row[2].encode()).digest()):
                grouped[_recipe_folder(record[2])].append(record)
            balanced: list[_RecipeRecord] = []
            while len(balanced) < max_recipes and any(grouped.values()):
                balanced.extend(group.popleft() for group in grouped.values() if group)
            return balanced[:max_recipes]
    return _howtocook_tree_recipes(client, selected, max_recipes)


_HOC_FOLDERS = {
    "炒菜": "semi-finished", "炖菜": "", "蒸菜": "", "砂锅菜": "", "煮锅": "", "汤": "soup",
    "主食": "staple", "早餐": "breakfast", "凉拌": "", "卤菜": "", "烫菜": "", "炸品": "",
}
_HOC_BATCH = re.compile(r"[(（]\s*([1-9]\d{0,2}|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])\s*份\s*[)）]")
_HOC_KCAL = re.compile(r"(?:能量|热量|卡路里)[^\d\n]*(\d[\d,.]*)\s*(kcal|千卡|大卡|kj|千焦)", re.IGNORECASE)
_HOC_ITEM_ALIASES = {
    "鸡蛋": ("蛋液", "鸡蛋液"), "玉米淀粉": ("水淀粉", "淀粉"), "混合剁椒": ("剁椒",),
    "牛腩汤料包": ("牛腩汤料",), "蒜子": ("蒜瓣", "蒜头"), "水": ("开水", "白开水", "清水", "冷水", "温水", "热水"),
    "葱": ("葱花", "葱段"), "姜": ("姜丝", "姜片"),
}


def _hoc_quantity_factor(steps: list[CookingStep], total_weight: float) -> tuple[list[str], list[float]]:
    instructions = [normalize("NFKC", step.instruction) for step in steps]
    portion_counts = [max((_quantity(match[1]) for match in _HOC_BATCH.finditer(line)), default=0) for line in instructions]
    batch_size = max(portion_counts, default=0)
    mixed_batches = len({count for count in portion_counts if count}) > 1
    if batch_size > 0:
        scale = [2 / (count or (2 if mixed_batches else batch_size)) for count in portion_counts]
    else:
        scale = [600 / total_weight if total_weight > 1200 else 1.0] * len(steps)
    return instructions, scale


def _hoc_ingredients_and_steps(
    listed: dict[str, tuple[IngredientItem, bool]], steps: list[CookingStep],
) -> tuple[list[IngredientItem], list[CookingStep], bool]:
    ingredients = {ingredient_key(item.name): item for item, _ in listed.values()}
    explicit = {ingredient_key(item.name) for item, measured in listed.values() if measured}
    aliases = {name: key for key, item in ingredients.items() for name in (key, item.name)}
    step_only = ("盐", "糖", "白糖", "清水", "水", "鸡精", "料酒", "生抽", "老抽", "蚝油", "葱花", "姜片", "红椒丁")
    for name in step_only:
        aliases.setdefault(name, ingredient_key(name))
    for key, variants in _HOC_ITEM_ALIASES.items():
        if key in ingredients or key == "水":
            aliases.update({variant: key for variant in variants})
    names = "|".join(re.escape(name) for name in sorted(aliases, key=len, reverse=True))
    after, before = re.compile(rf"^\s*({names})"), re.compile(rf"({names})(?:\s*\([^()]*\))?\s*[:：]?\s*$")
    measurements: list[list[tuple[re.Match[str], str | None, IngredientItem | None]]] = []
    raw_totals: dict[str, float] = {key: ingredients[key].amount for key in explicit if ingredients[key].unit in {"g", "ml"}}
    for step in steps:
        line = normalize("NFKC", step.instruction)
        found = []
        for match in _AMOUNT.finditer(line):
            if match["unit"] == "份":
                continue
            # A quantity followed by an ingredient takes precedence over suffix notation such as 盐2g.
            name = after.match(line[match.end():]) or before.search(line[:match.start()])
            key = aliases[name[1]] if name else None
            parsed = _parse_ingredient(f"{ingredients[key].name if key in ingredients else name[1]}: {match[0]}", False) if name else None
            item = parsed[0] if parsed else None
            if item and item.unit in {"g", "ml"} and key not in explicit:
                raw_totals[key] = raw_totals.get(key, 0) + item.amount
            found.append((match, key, item))
        measurements.append(found)

    lines, scale = _hoc_quantity_factor(steps, sum(raw_totals.values()))
    scaled: dict[tuple[str, str], IngredientItem] = {}
    scaled_steps = []
    for step, line, factor, measured in zip(steps, lines, scale, measurements):
        if len(step.instruction) == len(line):
            line = step.instruction
        for match, key, item in reversed(measured):
            if key is not None and item is not None and key not in explicit:
                index = key, item.unit
                amount = item.amount * factor + (scaled[index].amount if index in scaled else 0)
                scaled[index] = item.model_copy(update={"amount": amount})
            if factor != 1 and (item or match["unit"].lower() in _WEIGHT_UNITS or match["unit"].lower() in _VOLUME_UNITS):
                start, end = match.span()
                try:
                    first = _quantity(match["first"]) * factor
                    last = f"–{_quantity(match['last']) * factor:.3g}" if match["last"] else ""
                except (ValueError, ZeroDivisionError, OverflowError):
                    continue
                line = f"{line[:start]}{first:.3g}{last}{match['unit']}{line[end:]}"
        if factor != 1:
            line = _HOC_BATCH.sub("（2份）", line)
        scaled_steps.append(step.model_copy(update={"instruction": line}))

    results = []
    for key, item in ingredients.items():
        used = [value for (measured_key, _), value in scaled.items() if key == measured_key]
        if used:
            results.extend(used)
        elif key in explicit:
            results.append(item.model_copy(update={"amount": round(item.amount * min(scale, default=1), 3)}))
        else:
            results.append(item)
    results.extend(value for (key, _), value in scaled.items() if key not in ingredients)
    return [item.model_copy(update={"amount": float(f"{item.amount:.3g}")}) for item in results], scaled_steps, any(factor != 1 for factor in scale)


def parse_cooklikehoc_markdown_text(md_text: str, source_path: str) -> Recipe | None:
    folder = source_path.split("/", 1)[0]
    if folder not in _HOC_FOLDERS:
        return None
    name, sections = _markdown_sections(md_text)
    listed, steps = _recipe_ingredient_records(sections), _recipe_steps(sections)
    if not name or not listed or not steps:
        return None
    ingredients, steps, scaled = _hoc_ingredients_and_steps(listed, steps)
    nutrition = normalize("NFKC", "\n".join(line for section, lines in sections.items() if section.startswith("营养成分") for line in lines))
    value = _HOC_KCAL.search(nutrition)
    kcal = _number(value[1]) if value else None
    calories = 0
    tips = ["按两人用量折算了原文批量配方。"] if scaled else []
    if kcal is not None and value is not None:
        if value[2].casefold() in {"kj", "千焦"}:
            kcal /= 4.184
        if re.search(r"100\s*(?:g|克)", nutrition, re.IGNORECASE):
            weight = sum(item.amount for item in ingredients if item.unit in {"g", "ml"})
            calories = round(kcal * weight / 200)
            tips.append(f"原文标示每100克约{kcal:g}千卡。每人份热量按原料用量估算。")
        else:
            calories = round(kcal)
    else:
        tips.append("原文未提供热量数据。")
    return _open_recipe(
        name, ingredients, steps, recipe_id="oss_hoc_" + hashlib.sha256(source_path.encode()).hexdigest()[:16],
        source_url=f"https://github.com/{_COOKLIKEHOC_REPO}/blob/main/{quote(source_path)}", source_label="老乡鸡开源溯源",
        folder=_HOC_FOLDERS[folder], calories=calories, tips="".join(tips),
    )


def _cooklikehoc_recipes(client: httpx.Client, categories: list[str] | None) -> list[_RecipeRecord]:
    if categories == []:
        return []

    def include(path: str) -> bool:
        return path.split("/", 1)[0] in _HOC_FOLDERS and "/" in path

    records = _markdown_archive(client, _COOKLIKEHOC_REPO, "main", include, parse_cooklikehoc_markdown_text)
    return [
        row for row in sorted(records, key=lambda row: row[2]) if categories is None or row[0].catalog_category in categories
        or row[2].split("/", 1)[0] in categories or _HOC_FOLDERS[row[2].split("/", 1)[0]] in categories
    ]


_CSV_LIST = re.compile(r"[、，,;；]")
_NON_SAVORY_CSV_TAGS = {"饮品", "饮料", "甜品", "甜点", "烘焙"}
_DESSERT_OR_DRINK = re.compile(
    r"(?:奶茶|果汁|气泡水|冰沙|奶昔|鸡尾酒|冰淇淋|甜品|甜点|蛋糕|布丁|慕斯|蛋挞|曲奇|甜甜圈|马卡龙|饼干|舒芙蕾|蜂蜜小面包)(?:$|[（(])",
)
_CSV_METHODS = {
    "炒": (StepPhase.ACTIVE_FRY, "热锅下油，按熟成速度分批下主料翻炒至熟。", 6),
    "煎": (StepPhase.ACTIVE_FRY, "锅底薄薄抹油，按原食谱整形后煎至两面上色并熟透。", 8),
    "炸": (StepPhase.ACTIVE_FRY, "按原食谱处理食材表面水分和裹料，分批炸至熟透，捞出沥油。", 10),
    "蒸": (StepPhase.PARALLEL_COOK, "按原食谱摆盘或整形，水开上汽后蒸至食材熟透。", 15),
    "焖": (StepPhase.PARALLEL_COOK, "按原食谱加液体，盖盖焖至食材熟透，留意收汁情况。", 18),
    "炖": (StepPhase.PARALLEL_COOK, "加水煮开后转小火炖至主料软熟，出锅前调味。", 35),
    "煮": (StepPhase.PARALLEL_COOK, "水开后按食材熟成速度下锅，煮至需要的熟度。", 12),
    "拌": (StepPhase.PREP, "将需要加热的食材先煮熟，按原食谱调汁，加入处理好的主料拌匀。", 8),
    "烤": (StepPhase.PARALLEL_COOK, "按原食谱设置烤箱或空气炸锅的温度和时间，烤至食材熟透。", 25),
    "卤": (StepPhase.PARALLEL_COOK, "按原食谱调配卤汁，放入处理好的食材煮熟后浸泡入味。", 30),
    "腌": (StepPhase.PREP, "按原食谱备料、调味和冷藏腌制，食用前确认食材已按原做法处理。", 10),
    "油泼": (StepPhase.ACTIVE_FRY, "主料先煮熟，按原食谱备调料，确认容器干燥耐热后淋油拌匀。", 10),
    "微波加热": (StepPhase.PARALLEL_COOK, "将食材放入可微波容器，按原食谱的火力和时间加热至熟。", 8),
}
_AIR_FRY_STEP = (StepPhase.PARALLEL_COOK, "按原食谱设置空气炸锅的温度和时间，分批加热至食材熟透。", 18)
_RICE_COOKER_STEP = (StepPhase.PARALLEL_COOK, "按原食谱把食材和液体放入电饭煲，选择对应程序并确认食材熟透。", 25)
_CSV_METHOD_ALIASES = {
    "爆炒": "炒", "清蒸": "蒸", "煲": "炖", "烧": "焖", "凉拌": "拌", "烙": "煎", "烘烤": "烤", "烘": "烤", "焗": "烤", "腌制": "腌", "水煮": "煮", "灼": "煮",
}
_STARCH_AMOUNTS = {"米": (140, "g"), "米饭": (300, "g"), "面食": (180, "g"), "方便面": (160, "g"), "面包": (100, "g")}


def _csv_ingredients(stuff: list[str]) -> list[IngredientItem]:
    ingredients: dict[str, IngredientItem] = {}
    for name in stuff:
        parsed = _parse_ingredient(normalize("NFKC", name), True)
        if parsed is None:
            continue
        item, measured = parsed
        if item.ingredient_id in ingredients:
            continue
        if not measured:
            key = ingredient_key(item.name)
            if key in _STARCH_AMOUNTS:
                amount, unit = _STARCH_AMOUNTS[key]
            elif key in {"鸡蛋", "鸭蛋"}:
                amount, unit = 2, "个"
            elif item.is_pantry_staple:
                amount, unit = item.amount, item.unit
            else:
                amount, unit = max(40, round(450 / max(2, len(stuff)))), "g"
            item = item.model_copy(update={"amount": amount, "unit": unit, "ref_price_per_unit": .9 if unit == "个" else item.ref_price_per_unit})
        ingredients[item.ingredient_id] = item
    return list(ingredients.values())


def _csv_recipe(row: dict[str, str], line_no: int) -> Recipe | None:
    name = _text(row.get("name"))
    tags = [tag.strip() for tag in _CSV_LIST.split(_text(row.get("tags"))) if tag.strip()]
    if not name or set(tags) & _NON_SAVORY_CSV_TAGS or _DESSERT_OR_DRINK.search(name):
        return None
    ingredients = _csv_ingredients([name.strip() for name in _CSV_LIST.split(_text(row.get("stuff"))) if name.strip()])
    if not ingredients:
        return None
    bv, link = _text(row.get("bv")), _text(row.get("link"))
    is_video = bool(re.fullmatch(r"BV[A-Za-z0-9]+|av\d+", bv))
    if is_video:
        source_url = f"https://www.bilibili.com/video/{bv}"
    else:
        source_url = f"https://github.com/{_YUNYOUJUN_REPO}/blob/main/{_YUNYOUJUN_PATH}#L{line_no}"
        if link.startswith("https://"):
            try:
                source_url = _redact_url(link)
            except ValueError:
                pass

    methods = [part.strip() for part in _CSV_LIST.split(_text(row.get("methods"))) if part.strip()]
    if not methods:
        inferred = next((method for method in (*_CSV_METHOD_ALIASES, *_CSV_METHODS) if method in name), "")
        methods = [inferred] if inferred else []
    methods = list(dict.fromkeys(_CSV_METHOD_ALIASES.get(method, method) for method in methods))
    cooking = [method for method in methods if method in _CSV_METHODS]
    ingredient_names = "、".join(item.name for item in ingredients)
    instructions = [(StepPhase.PREP, f"备好{ingredient_names}，按原食谱的要求清洗、切配或整形。", 5)]
    is_plain_starch = all(ingredient_key(item.name) in _STARCH_AMOUNTS for item in ingredients)
    if cooking and not is_plain_starch and not any(word in name for word in ("甜", "奶黄", "蜜汁", "水果")):
        pantry = ["盐: 2g"]
        if any(method in {"炒", "煎", "炸", "油泼"} for method in cooking):
            pantry.append("食用油: 10ml")
        if any(method in {"炒", "焖", "卤", "拌"} for method in cooking):
            pantry += ["生抽: 8ml", "大蒜: 5g"]
        if any(method in {"炖", "蒸", "焖", "卤"} for method in cooking) and any(item.category in {"肉禽蛋", "水产海鲜"} for item in ingredients):
            pantry += ["葱: 8g", "姜: 5g"]
        added = [item for item in _csv_ingredients(pantry) if item.ingredient_id not in {source.ingredient_id for source in ingredients}]
        ingredients.extend(item.model_copy(update={"is_optional": True}) for item in added)
        if added:
            names = "、".join(item.name for item in added)
            instructions.append((StepPhase.PREP, f"可按口味准备{names}，用量和入锅顺序以原食谱为准。", 2))
    tools = _text(row.get("tools"))
    method_steps = {}
    if "空气炸锅" in f"{name}/{tools}":
        method_steps.update(dict.fromkeys(("炸", "烤"), _AIR_FRY_STEP))
    if "电饭煲" in name or tools == "电饭煲":
        method_steps.update(dict.fromkeys(("炖", "焖", "煮"), _RICE_COOKER_STEP))
    instructions.extend(dict.fromkeys(method_steps.get(method, _CSV_METHODS[method]) for method in cooking))
    if not cooking:
        instructions.append((StepPhase.PREP, "打开原食谱查看完整做法，并按原做法处理和加热食材。", 5))
    steps = [
        CookingStep(step_no=i, phase=phase, instruction=instruction, duration_minutes=duration)
        for i, (phase, instruction, duration) in enumerate(instructions, 1)
    ]
    difficulty = {"简单": 2, "普通": 3, "困难": 4}.get(_text(row.get("difficulty")), 2)
    folder = "breakfast" if any(tag in {"早餐", "早饭"} for tag in tags) else ""
    row_id = _text(row.get("id")) or str(line_no)
    return _open_recipe(
        name, ingredients, steps, recipe_id="oss_yyj_" + hashlib.sha256(f"{row_id}/{name}".encode()).hexdigest()[:16],
        source_url=source_url, source_label="食用手册·B站实测" if is_video else "食用手册", folder=folder, difficulty=difficulty, calories=0, tags=tags,
        tips="菜名、主料和做法标签来自食用手册。两人用量、调料与步骤为家用参考。CSV 未提供热量，完整配方请查看来源。",
    )


def _yunyoujun_recipes(client: httpx.Client, categories: list[str] | None) -> list[_RecipeRecord]:
    if categories == []:
        return []
    response = _get_response(client, _YUNYOUJUN_URL)
    stream = io.StringIO(response.content.decode("utf-8-sig"), newline="")
    reader = csv.DictReader(stream)
    records = []
    for row in reader:
        recipe = _csv_recipe(row, reader.line_num)
        if recipe and (categories is None or recipe.catalog_category in categories or recipe.category.value in categories or any(
            folder in categories and label == recipe.catalog_category for folder, label in _RECIPE_CATEGORIES.items()
        )):
            records.append((recipe, _YUNYOUJUN_REPO, f"{_YUNYOUJUN_PATH}#L{reader.line_num}"))
    return records


def _recipe_name_key(name: str) -> str:
    normalized = normalize("NFKC", name).strip().removesuffix("的做法").replace("西红柿", "番茄").replace("炒鸡蛋", "炒蛋")
    return _place_key(normalized)


def sync_open_recipe_sources(
    store: Store, max_recipes: int = 1150, categories: list[str] | None = None,
    sources: list[str] | None = None, transport: httpx.BaseTransport | None = None,
) -> int:
    """Fetch independent sources concurrently and commit the prioritized batch once."""
    source_order = ("howtocook", "cooklikehoc", "yunyoujun_cook")
    enabled = set(source_order if sources is None else sources)
    selected = [source for source in source_order if source in enabled]
    if not selected or max_recipes <= 0 or categories == []:
        return 0
    seed_recipes = json.loads((Path(__file__).parent / "data" / "seed_recipes.json").read_text(encoding="utf-8"))
    seen = {_recipe_name_key(recipe["name"]) for recipe in seed_recipes}
    records: list[_RecipeRecord] = []
    with _client(transport) as client, ThreadPoolExecutor(max_workers=len(selected)) as pool:
        fetchers = {
            "howtocook": lambda: _howtocook_recipes(client, max_recipes + len(seen), categories, prefer_archive=True),
            "cooklikehoc": lambda: _cooklikehoc_recipes(client, categories),
            "yunyoujun_cook": lambda: _yunyoujun_recipes(client, categories),
        }
        futures = {source: pool.submit(fetchers[source]) for source in selected}
        for source, future in futures.items():
            source_records: dict[str, _RecipeRecord] = {}
            try:
                for record in future.result():
                    recipe, _, _ = record
                    key = _recipe_name_key(recipe.name)
                    if key and key not in seen and len(records) + len(source_records) < max_recipes:
                        source_records.setdefault(key, record)
            except Exception as exc:
                reason = str(exc) if isinstance(exc, _CollectorRequestError) else type(exc).__name__
                logger.warning("菜谱来源同步失败 (%s): %s", source, reason)
                continue
            seen.update(source_records)
            records.extend(source_records.values())
    return store.upsert_synced_recipes(records)


def sync_howtocook_recipes(
    store: Store, max_recipes: int = 64, categories: list[str] | None = None, transport: httpx.BaseTransport | None = None,
) -> int:
    """Keep single-source callers and GitHub Tree fixtures compatible."""
    if max_recipes <= 0:
        return 0
    if max_recipes > 400 and transport is None:
        return sync_open_recipe_sources(store, max_recipes, categories)
    with _client(transport) as client:
        try:
            records = _howtocook_recipes(client, max_recipes, categories, prefer_archive=transport is None)
        except (httpx.HTTPError, RecursionError, ValueError) as exc:
            logger.warning("菜谱来源同步失败 (howtocook): %s", type(exc).__name__)
            return 0
    return store.upsert_synced_recipes(records)


# 以期货主连为上游成本信号。鸡蛋按 500kg 报价，其余按吨。
_MARKET_CONTRACTS = {
    "114.lhm": ("生猪", "肉禽蛋", "元/吨", 10000),
    "114.jdm": ("鸡蛋", "肉禽蛋", "元/500kg", 3300),
    "114.cm": ("玉米", "新鲜蔬菜", "元/吨", 2200),
    "114.am": ("豆一", "豆制品与菌菇", "元/吨", 4800),
    "115.pkm": ("花生", "豆制品与菌菇", "元/吨", 8500),
    "115.srm": ("白糖", "厨房常备调料", "元/吨", 6000),
    "115.apm": ("苹果", "新鲜蔬菜", "元/吨", 8000),
}
_MARKET_BY_CODE = {secid.split(".")[1]: contract for secid, contract in _MARKET_CONTRACTS.items()}


def _market_items(data: dict[str, Any], observed_at: str) -> list[MarketBenchmarkItem]:
    quotes = data.get("data")
    rows = quotes.get("diff") if isinstance(quotes, dict) else None
    if isinstance(rows, dict):
        rows = list(rows.values())
    items: dict[str, MarketBenchmarkItem] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        code = _text(row.get("f12")).lower().rsplit(".", 1)[-1]
        contract = _MARKET_BY_CODE.get(code)
        price = _number(row.get("f2"))
        if contract is None or price is None or price <= 0:
            continue
        name, category, unit, baseline = contract
        change_pct = _number(row.get("f3"))
        if change_pct is None:
            previous = _number(row.get("f18"))
            absolute_change = _number(row.get("f4"))
            if not previous and absolute_change is not None:
                previous = price - absolute_change
            change_pct = (_number((price / previous - 1) * 100) or 0.0) if previous and previous > 0 else 0.0
        # Dampen futures deviations before passing them through to retail estimates.
        multiplier = min(1.15, max(.88, 1 + .35 * (price / baseline - 1) + .002 * change_pct))
        items[code] = MarketBenchmarkItem(
            commodity_code=code, commodity_name=name, category=category, latest_price=price, unit=unit,
            change_pct=change_pct, price_multiplier=round(multiplier, 4), source="东方财富期货主连", observed_at=observed_at,
        )
    return list(items.values())


def sync_live_market_prices(
    store: Store, transport: httpx.BaseTransport | None = None,
) -> tuple[int, float | None, str | None]:
    """Store usable futures quotes and the latest published national CPI."""
    observed_at = datetime.now(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")
    with _client(transport) as client:
        data = _get_json(client, _MARKET_URL, fltt=2, fields="f12,f14,f2,f3,f4,f18", secids=",".join(_MARKET_CONTRACTS))
        cpi_data = _get_json(
            client, _CPI_URL, reportName="RPT_ECONOMY_CPI", columns="REPORT_DATE,TIME,NATIONAL_SAME,CITY_SAME",
            pageSize=1, sortColumns="REPORT_DATE", sortTypes=-1,
        )

    items = _market_items(data, observed_at)
    items_updated = store.upsert_market_snapshots(items) if items else 0

    result = cpi_data.get("result")
    rows = result.get("data") if isinstance(result, dict) else None
    if not isinstance(rows, list) or not rows or not isinstance(rows[0], dict):
        return items_updated, None, None
    row = rows[0]
    cpi_yoy_pct = _number(row.get("NATIONAL_SAME"))
    cpi_period = _text(row.get("TIME")) or _text(row.get("REPORT_DATE"))[:7]
    if cpi_yoy_pct is None or not cpi_period:
        return items_updated, None, None
    store.set_setting("cpi_meta", json.dumps({"cpi_yoy_pct": cpi_yoy_pct, "cpi_period": cpi_period}, ensure_ascii=False))
    return items_updated, cpi_yoy_pct, cpi_period
