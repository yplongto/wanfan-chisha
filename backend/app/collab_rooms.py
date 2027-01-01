from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import os
import re
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any

from fastapi import HTTPException

from app import openai_agent, photo_vision
from app.db_sync import schedule_sync
from app.store import strict_fridge_key
from app.ingredient_icons import load_ingredient_icon_b64, match_ingredient_media_ref
from app.photo_vision import cutout_and_analyze_photo, remove_background_to_png


_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_MAX_DISHES = 50
_MAX_RECIPES = 120
_MAX_MEMBERS = 30
_MAX_FRIDGE_ITEMS = 80
_MAX_MEDIA_BYTES = 520 * 1024
_MAX_MEDIA_BASE64_LENGTH = 4 * ((_MAX_MEDIA_BYTES + 2) // 3)
_MAX_INLINE_CUTOUT_BYTES = 460 * 1024
_REMOVE_BG_UNSET = -1  # The legacy chunk column is NOT NULL. A final analysis request can supply the default.
_MEDIA_PREFIX = "collab-media://"
_MEDIA_ID_PATTERN = re.compile(r"(?:ing_[a-z0-9_]{1,32}|m_[a-f0-9]{16,32}|mt_[a-f0-9]{16,32})")
_TEMP_MEDIA_TTL_SECONDS = 30 * 60
# Keep credentials out of the SQLite receipts and their COS snapshots.
_SOURCE_RECEIPTS: dict[tuple[str, str], tuple[str, str, str]] = {}
_SOURCE_RECEIPT_LOCK = threading.Lock()
_SPOILED_REMARK_RE = openai_agent._SPOILED_REMARK_RE
_PERISHABLE_CAT_RE = re.compile(r"^(?:肉禽|肉类|水产|蛋奶|豆制品|乳品|蔬菜|新鲜蔬菜|蔬果|菌菇|水果|熟食)")
_WEAK_CAT_RE = re.compile(r"^(?:其他|其他食材|待分类|食材)?$")
_PERISHABLE_MEAT_RE = re.compile(
    r"猪|五花|培根|火腿|香肠|腊肠|烤肠|热狗|贡丸|鱼丸|和牛|牛腩|牛肋条|牛里脊|牛柳|牛腱|牛排|肥牛|牛肚|牛百叶|牛筋|牛尾|"
    r"牛仔骨|牛舌|牛胸|牛蛙|牛骨|牛蹄|牛杂|牛板筋|牛肝|牛心|牛肺|牛腰|牛脑|羊|鸡(?!蛋|精|粉|毛菜)|鸭(?!蛋)|鹅(?!蛋)|"
    r"琵琶腿|凤爪|排骨|小排|仔排|肋排|大骨|筒骨|棒骨|"
    r"肉|里脊|毛肚|肥肠|大肠|腰花|鱼(?!露)|虾|蟹|蛤|蚬|扇贝|鲜贝|青口|海虹|贻贝|带子|象拔蚌|生蚝|牡蛎|花甲|白贝|花贝|海鲜(?!菇)|"
    r"鱿|乌贼|花枝|笔管|鳝|鳗|泥鳅|田鸡|蛙腿|鲍鱼|海参|海胆|墨鱼|章鱼|八爪鱼|花螺|海螺|田螺|香螺|钉螺|东风螺|螺肉|蛏"
)
_PERISHABLE_FRESH_RE = re.compile(
    r"牛奶|鲜奶|纯奶|酸奶|奶油|黄油|牛油(?!果)|芝士|奶酪|干酪|奶皮|奶豆腐|牛乳|巴氏|"
    r"(?:脱脂|低脂|全脂|高钙|常温|灭菌|有机|儿童|早餐|舒化|水牛|牦牛|羊|马|骆驼|驼|鲜|纯|生|酸|风味|调制|发酵|复原)(?:牛)?[奶乳]|"
    r"豆腐|冻豆腐|豆干|香干|豆皮|豆花|千张|百叶|腐竹|豆芽|豆浆|素[鸡鸭鹅牛猪羊鱼虾蟹]肉?|素(?:火腿|香肠|腊肠|培根|排骨|肉)|"
    r"菜|菇|蘑|菌|笋|瓜|椒|茄|番茄|西红柿|土豆|马铃薯|洋芋|红薯|地瓜|紫薯|番薯|甘薯|山药|萝卜|葱|姜|蒜|芹|韭|藕|芋|"
    r"西兰花|西蓝花|花椰菜|甘蓝|芥蓝|茭白|秋葵|茼蒿|苦菊|香椿|花椒芽|花生芽|扁豆|四季豆|荷兰豆|甜豆|毛豆|豌豆|豆角|豆苗|木耳|银耳|百合|海带|玉米|魔芋|荸荠|马蹄|牛蒡|羊栖菜|羊角豆|芦笋|鱼腥草|"
    r"莓|果|梨|桃|杏|李|蕉|橙|橘|桔|柚|葡|提|芒|西瓜|猕猴桃|车厘子|樱桃|石榴|菠萝|凤梨|榴莲|荔枝|龙眼|杨梅|枇杷|柿子|冬枣|青枣|鲜枣|柠檬|青柠|金桔|山楂|山竹|芭乐|椰青|椰肉|羊角蜜|果肉|"
    r"熟食|卤|凉拌|沙拉|剩菜|剩饭|干锅|干煸|干炒|奶茶|果汁|西瓜汁|橙汁|柠檬茶|西米露|"
    r"饺|馄饨|包子|馒头|面包|吐司|蛋糕|牛角包|可颂|贝果|法棍|三明治|锅盔|肉桂卷|蛋挞|泡芙|布丁|蛋|鲜面|手擀面|碱水面|湿面|鲜米粉|湿米粉|米线|河粉|年糕"
)
_NON_MEAT_NAME_RE = re.compile(
    r"素[鸡鸭鹅牛猪羊鱼虾蟹]肉?|素(?:火腿|香肠|腊肠|培根|排骨|肉)|鸡枞菌|果肉|椰肉|肉桂|肉蔻|多肉|肉苁蓉|"
    r"(?:龙眼|桂圆|荔枝|红枣|枣|桃|杏|瓜|蒜|核桃|栗子|板栗|莲子|椰子|榴莲|芒果|柚子|橘子|橙子|山楂|仙人掌)肉|"
    r"羊栖菜|羊角蜜|羊角椒|羊角豆|牛角包|牛角椒|牛蒡|牛肝菌|牛心包菜|茶树菇|鸭梨|鸭屎香|蒸鱼豉油"
)
_HYDRATED_OR_COOKED_RE = re.compile(
    r"泡(?!(?:椒|菜|蒜|姜|萝卜|笋|豇豆|面|打粉))|"
    r"(?:已|已经|(?:用|以|拿)?(?:清|凉|冷|温|热|开)?水\s*)?浸(?:入|在|于)?(?:(?:清|凉|冷|温|热|开)?水(?:里[头边面]?|中|内)?)?\s*(?:泡|发|过|了|软|着|在|水|一整夜|整夜|一夜|一周|通宵|过夜|隔夜|[\d一二两三四五六七八九十半几整]+\s*(?:个)?(?:周|星期|礼拜|夜|宿|晚|天|日|小时|分钟|分|会儿))|"
    r"(?:清|凉|冷|温|热|开)水\s*浸|(?:在|放(?:在|入|进)?|养在|存(?:在|放于)?|置于)(?:清|凉|冷|温|热|开)?水(?:里[头边面]?|中|内)|(?:^|[，,、；;。！？!（(\s])(?:清|凉|冷|温|热|开)?水(?:里[头边面]?|中|内)(?=$|[，,、；;。！？!）)\s])|(?:清|凉|冷|温|热|开)?水(?:里[头边面]?|中|内)\s*(?:已经?|一直|持续|连续|整整|足足)?\s*(?:放|泡|浸|养|存|搁|留|待|呆|静置|[\d一二两三四五六七八九十半几]+\s*(?:天|日|周|星期|礼拜|小时|夜|晚)|一周)|(?:加|兑|添|倒)(?:清|凉|冷|温|热|开)?水后?\s*(?:放|泡|浸|养|存|发|静置)|泡水|过水|焯水|飞水|"
    r"冲(?:泡|好|调|开|过|了|的|饮|完)|调好|"
    r"发(?:好|过|了|透|软|完)|水发|"
    r"水煮|焯|汆|涮|凉拌(?!酱油|汁|料|醋|酱)|沙拉(?!酱)|白灼(?!汁)|红烧(?!酱油|汁|料|酱)|清蒸(?!酱油|豉油|汁)|清炒|爆炒|小炒|干煸|干锅|手撕|卤味|卤菜|烹饪|烹制|烹调|做熟|弄熟|熟透|"
    r"(?:已|已经|刚|现)(?:煮|焯|汆|涮|烧|炖|煲|蒸|炒|煎|烤|炸|焖|烩|焗|卤|拌|烫|泡|发|浸|熟|做|弄)|"
    r"(?:煮|烧|炖|煲|蒸|炒|煎|烤|炸|焖|烩|焗|卤|拌|烫)(?:熟|好|开|软|透|过|了|的|完|至)|"
    r"(?:^|[（(已半全做弄烧煮炖蒸炒煎烤炸烫焖卤\s]|已经)熟(?!油|芝麻|花生|核桃|杏仁|瓜子|腰果|坚果|地黄|普|茶)|熟食|熟的|喝剩|吃剩|剩菜|剩饭|隔夜|自制|现做"
)
_ALWAYS_CONDIMENT_RE = re.compile(
    r"(?:酱油|蚝油|豉油|香油|麻油|辣油|辣椒油|花椒油|藤椒油|葱油|蒜油|红油|食用油|花生油|菜籽油|大豆油|玉米油|橄榄油|调和油|色拉油|核桃油|亚麻籽油|芝麻油|料酒|米酒|醋|味精|鸡精|鱼露|鲜露|调味露|松露油|酱|膏|糖|罐头|淀粉|奶粉|奶精|炼乳|豆浆粉|奶茶粉|酸奶粉|咖啡粉|可可粉|布丁粉)$|"
    r"(?:胡椒|辣椒|孜然|花椒|五香|十三香|海椒|烤肉|蘸料|烧烤|拌料|调味)(?:面|粉|粒)$"
)
_FRESH_OVERRIDE_RE = re.compile(
    r"新鲜|鲜湿|水发|泡发|泡好|已泡|泡过|浸发|浸泡|泡软|泡了.{0,4}|冲泡|泡开|冲好|冲调|"
    r"煮熟|煮好|焯好|焯水|炖好|蒸熟|炒熟|烤熟|煎熟|炸熟|隔夜|"
    r"自制|现做|现榨|鲜榨|现磨|现煮|现炖|现拌|喝剩|吃剩|剩菜|剩饭|熟食|"
    r"湿(?=(?:米粉|河粉|米线|面|粉))|鲜(?!(?:酱油|味|精|粉|露|汁|酱|香))|"
    r"炒(?!(?:花生|瓜子|芝麻|葵花|南瓜子|核桃|栗子|板栗|松子|腰果|杏仁|坚果|蚕豆|黄豆|黑豆|绿豆|红豆|米$|茶|菜油))|"
    r"炖|煲|焖|烩|焗|蒸(?!(?:鱼豉油))|卤(?!(?:料|包|汁))|拌(?!(?:料|酱))|"
    r"凉拌|干锅|干煸|干炒|清炒|爆炒|小炒|红烧|清蒸|白灼|手撕|沙拉|色拉|卤味|卤菜|"
    r"米饭|白饭|杂粮饭|糙米饭|糯米饭|饭团|寿司|凉皮|米皮|凉粉|"
    r"盖饭|炒饭|拌饭|焖饭|炒面|拌面|汤面|炒粉|拌粉|汤粉|(?:汤|粥|羹)$|"
    r"牛奶|鲜奶|纯奶|酸奶|优酪乳|优格|奶酪|芝士|干酪|奶油|黄油|牛油(?!果)|牛乳|巴氏|酸乳|调制乳|发酵乳|"
    r"豆浆|奶茶|果汁|西瓜汁|橙汁|柠檬茶|西米露|杨枝甘露|银耳露|双皮奶|布丁|蛋糕|面包|吐司|三明治|饺子|水饺|馄饨|包子|馒头|馅|鸡蛋|鸭蛋|鹅蛋|鹌鹑蛋|蛋液|蛋黄|蛋白|鲜肉|肉末|肉馅|豆腐|豆干|豆皮|鲜虾|虾仁"
)
_DRIED_OR_CONDIMENT_RE = re.compile(
    r"^(?:干(?!(?:锅|煸|炒|烧|炸|煎|拌|蒸|捞|酪))|冻干|风干|晒干|脱水|腌|腊|酱|盐渍|糖渍|油浸)|"
    r"(?:菜|萝卜|笋|果|莓|桃|杏|梨|枣|梅|芒|葡|蕉|瓜|姜|蒜|葱)干$|"
    r"(?:面|米|薯|豆|藕|奶|椒|蒜|姜|葱|果|蛋|菜|菇|菌|芋|麦|淀|生)粉$|"
    r"(?:酱|醋|精|鱼露|鲜露|调味露|膏|糖|脯|脆|仁|籽|罐头)$|"
    r"(?:照烧|捞|黑椒|烧烤|卤|鲍|鸡|酸汤|蘸|调味|姜|蒜|葱|蚝)汁$|"
    r"(?:绿茶|红茶|乌龙茶|普洱茶|花茶|茉莉花茶|铁观音|龙井茶?|白茶|黑茶|黄茶|茶叶|茶包)$|"
    r"花椒(?!芽|叶|苗)|胡椒|麻椒|藤椒|八角|桂皮|香叶|小茴香|草果|罗汉果|白果|坚果|腰果|开心果|碧根果|夏威夷果|花生(?!芽|苗)|核桃(?!肉)|陈皮|"
    r"红枣|枸杞|银耳|木耳|腐竹|黄花菜|梅干菜|发菜|紫菜|海带|裙带菜|榨菜|咸菜|酸菜|泡菜|冬菜|雪菜|橄榄菜|(?:宜宾|碎米|腌|咸|酱)芽菜|^芽菜$|豆豉|腐乳|炼乳|奶粉|奶精"
)
_FRESH_RESTOCK_REMARK_RE = re.compile(
    r"(?:(?:今天|今日|刚刚|刚|现|已|已经|重新)?(?:新买|新购|刚买|刚购|重买|重新买|换新|今天买|今天购|刚到货|新添)|"
    r"(?:今天|今日|刚刚|刚|已|已经)补货|"
    r"旧.{0,6}(?:已扔|扔了|丢了|倒了|用完|吃完|喝完))"
)
_NEG_OR_FUTURE_RESTOCK_RE = re.compile(
    r"不|没|未|非|别|勿|无|否|败|缺|忘|取消|"
    r"明天|明日|明晚|后天|后日|下周|下星期|下个星期|下礼拜|下个礼拜|下月|下个月|周末|改天|回头|过[一二两三四五六七八九十\d]+(?:天|周|星期|礼拜|个月|月)|"
    r"打算|计划|准备|提醒|想要|需要|记得|待|即将|快要|将要|拟|暂|再补|再买|是否"
)
_FAILED_RESTOCK_RE = re.compile(
    r"(?:没|未|没有|未能|没能|买不|补不|抢不)(?:来得及(?:买|购|补|去)?|买到?|购|补|拿|送[到来]?|到货|抢到|成功|成|去|找|见|货|库存|现货|着|到)|"
    r"来不及(?:买|购|补|去)|漏买|还在路上|在路上|(?:让|被)(?:别人|人家|他人)?(?:买|抢)(?:走|光|完|空)|(?:老板|店员|店家|商家|超市|店里)说[^，,。；;！？!\n]{0,6}没(?:有|货|了)?|"
    r"(?:没有|无|缺|断)(?:货|存货|库存|现货|供应)|(?:店里|超市|市场|菜场|商家|柜台|货架|家里)(?:都|也)?(?:没|没有|无)|"
    r"一[盒瓶袋包斤个份颗只罐桶条块]?[^，,。；;！？!\n]{0,6}(?:都|也)?(?:没|没有|无)(?!过期|变质|坏|异味|问题|事)|"
    r"(?:缺货|断货|没货|没有货|无货|(?:售|卖|抢)[完光空尽罄]|(?:卖|售|抢)没了?|抢购一空|一扫而空|空空如也|买光|买完|买空|脱销|沽清|估清|断供|下架|失败|未成功|不成功|取消|退货|退款|忘了|忘记|买不到|没抢到|没买着|买不着|扑空|空手(?:而归)?|两手空空|关门|没开|白跑)"
)
_ADVERSATIVE_FAIL_RE = re.compile(
    r"(?:但是|但|可是|不过(?!敏)|然而|却|结果|可惜|无奈|只是)[^，,。；;！？!\n]{0,16}"
    r"(?:没有|没(?!过期|变质|坏|异味|问题|事|毛病)|未|无(?!异味|变质|问题)|缺|买不|补不|抢不|来不及|漏买|在路上|空手|两手空空|(?:售|卖|抢)[完光空尽罄]|(?:卖|售|抢)没了?|抢购一空|脱销|沽清|估清|取消|失败|忘|扑空|关门|白跑)"
)
_STALE_AGE_REMARK_RE = re.compile(
    r"已放|放了|囤了|存了|(?:上周|上星期|上个星期|上礼拜|上个礼拜)[一二三四五六日天]?|上个月|上月|去年|前年|"
    r"昨天|昨日|昨晚|昨夜|前天|前日|前晚|前夜|前些天|前些日子|前一阵子?|前阵子|前段时间|早些天|早些时候|好?几(?:多|来)?(?:个)?(?:天|日|周|星期|礼拜|月|年)(?:多|来|余|半)?(?:以|之)?前|半个?多?月(?:以|之)?前|"
    r"前\s*[一二两三四五六七八九十百半几数多\d]+\s*(?:多|来|余)?\s*(?:个(?:半|多)?)?\s*(?:天|日|周|星期|礼拜|月)|"
    r"[一二两三四五六七八九十百半几数多\d]+\s*(?:多|来|余)?\s*(?:个(?:半|多)?)?\s*(?:天|日|周|星期|礼拜|月|年)\s*(?:多|来|余|半)?\s*(?:以|之)?前|旧的|老的|剩下的"
)
_MONTH_PART_RE = re.compile(r"(?<!\d)(这个|本|这|当|上|去|1[0-2]|0?[1-9]|十[一二]?|[一二三四五六七八九])?\s*月(?:初|上旬|中旬|下旬|底|末)")
_CN_MONTH_DAY_RE = re.compile(r"(十[一二]?|[一二三四五六七八九])\s*月\s*(三十一|三十|二十[一二三四五六七八九]?|十[一二三四五六七八九]?|[一二三四五六七八九])\s*[日号]")
_CN_MONTH_MAP = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10, "十一": 11, "十二": 12}
_ANY_CAL_DATE_RE = re.compile(r"(\d{4})\s*[-/.年]\s*(\d{1,2})\s*[-/.月]\s*(\d{1,2})\s*[日号]?")
_MONTH_DAY_DATE_RE = re.compile(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})(?:\s*[日号]|(?!\d))|(?<![\d/.-])(\d{1,2})[/.-](\d{1,2})(?![\d/.-克斤两升毫盒瓶袋包份个枚只条根把棵颗片块罐碗杯听支gGkKmMlL%元])")


def _strip_calendar_expiry_phrases(raw: str) -> str:
    s = openai_agent._CALENDAR_UNTIL_RE.sub("", raw)
    s = openai_agent._CALENDAR_EXPIRY_RE.sub("", s)
    s = openai_agent._MONTH_DAY_UNTIL_RE.sub("", s)
    return openai_agent._MONTH_DAY_EXPIRY_RE.sub("", s)


def _has_past_non_expiry_date(raw: str, today_dt: date) -> bool:
    if not raw:
        return False
    rem = _strip_calendar_expiry_phrases(raw)
    if not rem:
        return False
    for m in _ANY_CAL_DATE_RE.finditer(rem):
        try:
            if date(int(m.group(1)), int(m.group(2)), int(m.group(3))) < today_dt:
                return True
        except ValueError:
            pass
    for m in _MONTH_DAY_DATE_RE.finditer(rem):
        try:
            mo = int(m.group(1) or m.group(3))
            da = int(m.group(2) or m.group(4))
            d = date(today_dt.year, mo, da)
            diff = (today_dt - d).days
            if diff < -180:
                diff = (today_dt - date(today_dt.year - 1, mo, da)).days
            if 1 <= diff <= 180:
                return True
        except ValueError:
            pass
    for m in _CN_MONTH_DAY_RE.finditer(rem):
        mo = _CN_MONTH_MAP.get(m.group(1), 0)
        dstr = m.group(2)
        if dstr in _CN_MONTH_MAP:
            da = _CN_MONTH_MAP[dstr]
        elif dstr == "三十":
            da = 30
        elif dstr == "三十一":
            da = 31
        elif dstr == "二十":
            da = 20
        elif dstr.startswith("二十") and len(dstr) == 3:
            da = 20 + _CN_MONTH_MAP.get(dstr[2], 0)
        elif dstr.startswith("十") and len(dstr) == 2:
            da = 10 + _CN_MONTH_MAP.get(dstr[1], 0)
        else:
            da = 0
        if 1 <= mo <= 12 and 1 <= da <= 31:
            try:
                d = date(today_dt.year, mo, da)
                diff = (today_dt - d).days
                if diff < -180:
                    diff = (today_dt - date(today_dt.year - 1, mo, da)).days
                if 1 <= diff <= 180:
                    return True
            except ValueError:
                pass
    for m in _MONTH_PART_RE.finditer(rem):
        tok = m.group(1) or "本"
        if tok in ("这个", "本", "这", "当"):
            mo = today_dt.month
        elif tok in ("上", "去"):
            mo = 12 if today_dt.month == 1 else today_dt.month - 1
        elif tok.isdigit():
            mo = int(tok)
        else:
            mo = _CN_MONTH_MAP.get(tok, 0)
        if 1 <= mo <= 12:
            if "初" in m.group(0) or "上旬" in m.group(0):
                approx_day = 1
            elif "中旬" in m.group(0):
                approx_day = 11
            else:
                approx_day = 21
            try:
                d = date(today_dt.year, mo, approx_day)
                diff = (today_dt - d).days
                if diff < -180:
                    diff = (today_dt - date(today_dt.year - 1, mo, approx_day)).days
                if 1 <= diff <= 180:
                    return True
            except ValueError:
                pass
    return False


def _has_stale_or_failed_remark(remark: str, *, today: date | None = None) -> bool:
    raw = str(remark or "").strip()
    if not raw:
        return False
    today_dt = today or openai_agent._now_china().date()
    return bool(
        _FAILED_RESTOCK_RE.search(raw)
        or _ADVERSATIVE_FAIL_RE.search(raw)
        or _STALE_AGE_REMARK_RE.search(raw)
        or _has_past_non_expiry_date(raw, today_dt)
    )


def _is_explicit_ack(raw: Json) -> bool:
    if raw.get("fromScan") is True:
        return False
    return raw.get("status") in ("ok", "verified", "")


def _is_explicit_fresh_restock(remark: str, *, today: date | None = None) -> bool:
    raw = str(remark or "").strip()
    if (
        not raw
        or re.search(r"[?？吗么]", raw)
        or openai_agent.is_spoiled_text(raw, today=today)
        or _STALE_AGE_REMARK_RE.search(raw)
        or _FAILED_RESTOCK_RE.search(raw)
        or _ADVERSATIVE_FAIL_RE.search(raw)
    ):
        return False
    today_dt = today or openai_agent._now_china().date()
    rem = _strip_calendar_expiry_phrases(raw)
    for m in _ANY_CAL_DATE_RE.finditer(rem):
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if d != today_dt:
                return False
        except ValueError:
            pass
    for m in _MONTH_DAY_DATE_RE.finditer(rem):
        try:
            mo = int(m.group(1) or m.group(3))
            da = int(m.group(2) or m.group(4))
            date(today_dt.year, mo, da)
            if (mo, da) != (today_dt.month, today_dt.day):
                return False
        except ValueError:
            pass
    if _MONTH_PART_RE.search(rem) or _CN_MONTH_DAY_RE.search(rem):
        return False
    return any(
        _FRESH_RESTOCK_REMARK_RE.search(c) and not _NEG_OR_FUTURE_RESTOCK_RE.search(c)
        for c in re.split(r"[，,。；;！？!\n]+", raw) if c.strip()
    )
_DRY_STAPLE_RE = re.compile(
    r"^(?:米|盐|糖|油|面|大米|小米|糯米|糙米|黑米|紫米|红米|薏米|燕麦|藜麦|玉米碴|挂面|意面|意大利面|通心粉|方便面|泡面|粉丝|粉条|干面|"
    r"赤小豆|红豆|绿豆|黄豆|黑豆|芸豆|鹰嘴豆|食盐|食用盐|海盐|粗盐|精盐|白砂糖|绵白糖|红糖|冰糖|小苏打|酵母|泡打粉)$"
)


def _is_dry_pantry_name(name: Any) -> bool:
    raw = str(name or "").strip()
    if not raw:
        return False
    if _HYDRATED_OR_COOKED_RE.search(raw):
        return False
    if _ALWAYS_CONDIMENT_RE.search(raw):
        return True
    if _FRESH_OVERRIDE_RE.search(raw):
        return False
    return bool(_DRIED_OR_CONDIMENT_RE.search(raw) or _DRY_STAPLE_RE.search(raw))


def _is_fresh_perishable_name(name: Any) -> bool:
    raw = str(name or "").strip()
    if not raw:
        return False
    if _HYDRATED_OR_COOKED_RE.search(raw):
        return True
    if _ALWAYS_CONDIMENT_RE.search(raw):
        return False
    if _FRESH_OVERRIDE_RE.search(raw):
        return True
    if not _PERISHABLE_FRESH_RE.search(raw):
        return False
    return not _DRIED_OR_CONDIMENT_RE.search(raw)


def _is_perishable_fridge_item(name: Any, category: Any, old_category: Any = "", remark: Any = "") -> bool:
    cat = str(category or "").strip()
    old_cat = str(old_category or "").strip()
    if cat == "生活用品" or old_cat == "生活用品":
        return False
    if remark and _HYDRATED_OR_COOKED_RE.search(str(remark)):
        return True
    raw_name = str(name or "").strip()
    clean_meat = openai_agent._PLANT_FALSE_POSITIVE_RE.sub("", _NON_MEAT_NAME_RE.sub("", raw_name))
    # Meat/seafood names override mistaken pantry classifications (e.g. 鸡胸肉 misclassified as 粮油).
    if clean_meat and _PERISHABLE_MEAT_RE.search(clean_meat):
        return True
    if _PERISHABLE_CAT_RE.search(cat) or _PERISHABLE_CAT_RE.search(old_cat):
        return True
    # Obviously fresh produce/mushrooms/dairy (excluding dried/condiments) keep protection even if misclassified as 粮油.
    if _is_fresh_perishable_name(raw_name):
        return True
    if not (_WEAK_CAT_RE.fullmatch(cat) and _WEAK_CAT_RE.fullmatch(old_cat)):
        return False
    return bool(raw_name and not _is_dry_pantry_name(raw_name))


def purge_user_source_caches(openid: str) -> None:
    """Revoke in-memory original-photo caches, source tokens, and upload receipts for a user."""
    if not openid:
        return
    photo_vision.discard_user_originals(openid)
    with _SOURCE_RECEIPT_LOCK:
        for key in list(_SOURCE_RECEIPTS):
            if key[0] == openid:
                del _SOURCE_RECEIPTS[key]
_MEDIA_TYPES = ("image/jpeg", "image/png", "image/webp")
_PHASES = ("prep", "active_fry", "parallel_cook", "wait", "marinate")
_JS_WHITESPACE = "\x09\x0a\x0b\x0c\x0d\x20\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_DAY_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_HEX_NUM_RE = re.compile(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)")
_DEC_NUM_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_DISH_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_PHOTO_URL_RE = re.compile(r"(?:cloud://|/assets/|https://)[^\s]+")
_CODE_RE = re.compile(r"[A-HJ-NP-Z2-9]{8}")
_UPLOAD_ID_RE = re.compile(r"[A-Za-z0-9_-]{8,64}")
_BASE64_CHUNK_RE = re.compile(r"[A-Za-z0-9+/=]+")
_WRITE_ACTIONS = (
    "create", "createMenu", "renameMenu", "deleteMenu", "deleteAccount", "join", "changeFridge", "batchFridge", "updateFridge",
    "add", "addBatch", "update", "setPinned", "applyPlan", "remove",
    "addRecipe", "addRecipeBatch", "updateRecipe", "removeRecipe", "setMemberPermission",
)
_LOG = logging.getLogger(__name__)

Json = dict[str, Any]
DishChange = Callable[[list[Json], Json], list[Json] | None]


class RoomError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class OriginalUnavailableError(RuntimeError):
    pass


_ORIGINAL_EXPIRED = "原图缓存已过期，请重新拍照后再精抠。"


def _invalid(message: str) -> RoomError:
    return RoomError("INVALID_INPUT", message)


def _room_not_found() -> RoomError:
    return RoomError("ROOM_NOT_FOUND", "没有找到这个共享菜单，请确认邀请码。")


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=True, separators=(",", ":"))


def _utf16(value: str) -> bytes:
    return value.encode("utf-16-le", errors="surrogatepass")


def _slice_text(value: str, limit: int) -> str:
    return _utf16(value.strip(_JS_WHITESPACE))[: 2 * limit].decode("utf-16-le", errors="surrogatepass")


def _clean_text(value: Any, limit: int, label: str, fallback: str = "") -> str:
    if value is None:
        return fallback
    if not isinstance(value, str):
        raise _invalid(f"请填写有效的{label}。")
    text = value.strip(_JS_WHITESPACE)
    if len(_utf16(text)) > 2 * limit:
        raise _invalid(f"{label}最多可填 {limit} 个字符。")
    return text or fallback


def _clean_list(value: Any, limit: int, label: str) -> list:
    if value is None:
        return []
    if not isinstance(value, list) or len(value) > limit:
        raise _invalid(f"{label}最多可填 {limit} 项。")
    return value


def _truthy(value: Any) -> bool:
    # Empty objects and arrays are truthy in JavaScript.
    return isinstance(value, (dict, list)) or bool(value)


def _number_from_text(value: str) -> float:
    text = value.strip(_JS_WHITESPACE)
    try:
        if _HEX_NUM_RE.fullmatch(text):
            return float(int(text, 0))
        if _DEC_NUM_RE.fullmatch(text):
            return float(text)
    except OverflowError:
        pass
    return math.nan


def _positive_number(value: Any, limit: int, *, clamp: bool = False) -> int | float:
    if type(value) not in (int, float):
        return 0
    try:
        number = float(value)
    except OverflowError:
        return 0
    if not 0 < number < math.inf:
        return 0
    if number > limit:
        return limit if clamp else 0
    return int(number) if number.is_integer() else number


def _clean_ingredient(value: Any) -> Json:
    item = value if isinstance(value, dict) else {}
    name = _clean_text(item.get("name"), 36, "食材名")
    if not name:
        raise _invalid("请补齐食材名称。")
    amount = item.get("amount")
    if amount is not None and amount != "":
        amount = _positive_number(_number_from_text(amount) if isinstance(amount, str) else amount, 1000000)
        if not amount:
            raise _invalid("食材用量应为大于 0 的数字，适量可留空。")
    else:
        amount = None
    return {"name": name, "amount": amount, "unit": _clean_text(item.get("unit"), 16, "食材单位")}


def _clean_step(value: Any) -> Json:
    step = {"text": value} if isinstance(value, str) else (value if isinstance(value, dict) else {})
    text = _clean_text(step.get("text"), 300, "做法")
    if not text:
        raise _invalid("做法步骤需要填写内容。")
    phase = step.get("phase")
    return {
        "text": text,
        "phase": phase if phase in _PHASES else "",
        "minutes": _positive_number(step.get("minutes"), 240, clamp=True),
        "timer": _positive_number(step.get("timer"), 14400, clamp=True),
    }


def _check_dish_id(value: Any) -> str:
    if not isinstance(value, str) or not _DISH_ID_RE.fullmatch(value):
        raise _invalid("菜品编号无效，请重新打开菜品。")
    return value


def _clean_photo(value: Any) -> str:
    photo = value.strip(_JS_WHITESPACE) if isinstance(value, str) else ""
    if not photo or len(_utf16(photo)) > 4096:
        return ""
    if photo.startswith(_MEDIA_PREFIX):
        return photo if _MEDIA_ID_PATTERN.fullmatch(photo[len(_MEDIA_PREFIX):]) else ""
    return photo if _PHOTO_URL_RE.fullmatch(photo) else ""


def _clean_dish(value: Any, *, generate_id: bool = False) -> Json:
    dish = value if isinstance(value, dict) else {}
    title = _clean_text(dish.get("title"), 60, "菜名")
    if not title:
        raise _invalid("请填写菜名。")
    dish_id = dish.get("id")
    if not _truthy(dish_id):
        dish_id = secrets.token_hex(16) if generate_id else ""
    remark = _clean_text(dish.get("remark"), 300, "备注")
    recipe_id = dish.get("backendRecipeId")
    raw_photo = dish.get("photo")
    photo = _clean_photo(raw_photo)
    cleaned = {"id": _check_dish_id(dish_id), "title": title, "notes": _clean_text(dish.get("notes"), 1500, "菜品说明")}
    if isinstance(recipe_id, str) and (recipe_id := _slice_text(recipe_id, 64)):
        cleaned["backendRecipeId"] = recipe_id
    if remark:
        cleaned["remark"] = remark
    if photo or raw_photo == "":
        cleaned["photo"] = photo
    cleaned["ingredients"] = [_clean_ingredient(item) for item in _clean_list(dish.get("ingredients"), 40, "每道菜的食材")]
    for flag in ("planned", "pinned"):
        if dish.get(flag) is True:
            cleaned[flag] = True
    if _truthy(dish.get("steps")):
        cleaned["steps"] = [_clean_step(step) for step in _clean_list(dish["steps"], 30, "每道菜的步骤")]
    return cleaned


def _new_dish(dish: Json, member: Json) -> Json:
    return {**dish, "authorId": member["id"], "authorName": member["name"], "version": 1}


def _clean_menu_dishes(value: Any, member: Json, *, recipes: bool = False) -> list[Json]:
    limit, label = (_MAX_RECIPES, "共享拿手菜") if recipes else (_MAX_DISHES, "菜单菜品")
    dishes = [_new_dish(_clean_dish(dish, generate_id=True), member) for dish in _clean_list(value, limit, label)]
    if len({dish["id"] for dish in dishes}) != len(dishes):
        raise _invalid("菜单含有重复的菜品编号。")
    return dishes


def _public_dishes(dishes: list[Json]) -> list[Json]:
    cleaned = []
    for dish in dishes:
        if "photo" in dish and (photo := _clean_photo(dish["photo"])) != dish["photo"]:
            dish = {key: value for key, value in dish.items() if key != "photo"}
            if photo:
                dish["photo"] = photo
        cleaned.append(dish)
    return cleaned


def _check_code(value: Any) -> str:
    code = value.strip(_JS_WHITESPACE).upper() if isinstance(value, str) else ""
    if not _CODE_RE.fullmatch(code):
        raise RoomError("INVALID_CODE", "请输入 8 位菜单邀请码。")
    return code


def _check_day(value: Any) -> str:
    if isinstance(value, str) and _DAY_PATTERN.fullmatch(value):
        try:
            # JavaScript's ISO calendar includes year zero, a leap year.
            date.fromisoformat("2000" + value[4:] if value.startswith("0000") else value)
            return value
        except ValueError:
            pass
    raise _invalid("请选择有效的菜单日期。")


PANTRY_CATEGORIES = frozenset({"粮油", "粮油干货", "粮油调料", "调味品", "厨房常备调料", "干货", "米面粮油"})
_FRIDGE_CATEGORIES = PANTRY_CATEGORIES | set(openai_agent._PERISHABLE_CAT_RANK) | {"其他", "饮品零食"}
_FRIDGE_DATES = ("expiryDate", "productionDate")
_EXPIRY_SOURCES = frozenset({"printed", "calculated", "manual"})


def _account_identity(openid: str) -> str:
    return hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest()


def _account_delete_gen(db: sqlite3.Connection, openid: str) -> int:
    if not openid:
        return 0
    row = db.execute(
        "SELECT gen FROM collab_account_deletions WHERE identity = ?",
        (_account_identity(openid),),
    ).fetchone()
    return int(row[0]) if row else 0


def read_account_delete_gen(db_path: str, openid: str) -> int:
    if not openid:
        return 0
    with _collab_transaction(db_path, sync=False) as db:
        return _account_delete_gen(db, openid)


def _bump_account_delete_gen(db: sqlite3.Connection, identity: str) -> None:
    db.execute(
        """INSERT INTO collab_account_deletions (identity, gen) VALUES (?, 1)
           ON CONFLICT(identity) DO UPDATE SET gen = gen + 1""",
        (identity,),
    )


def _clean_fridge_items(value: Any, *, require_date: bool) -> list[Json]:
    if not isinstance(value, list):
        raise _invalid("请提供有效的冰箱食材清单。")
    if len(value) > _MAX_FRIDGE_ITEMS:
        raise RoomError("FRIDGE_FULL", "冰箱最多记录 80 种食材。")
    items = []
    for item in value:
        ingredient = _clean_ingredient(item)
        remark = item.get("remark")
        if isinstance(remark, str) and (remark := _slice_text(remark, 200)):
            ingredient["remark"] = remark
        raw_photo = item.get("photo")
        photo = _clean_photo(raw_photo)
        if photo or raw_photo == "":
            ingredient["photo"] = photo
        stored_date = item.get("storedDate")
        if require_date or (stored_date is not None and stored_date != ""):
            ingredient["storedDate"] = _check_day(stored_date)
        for field in _FRIDGE_DATES:
            if field not in item or item[field] in (None, ""):
                continue  # Only an explicit field on an existing record can clear a date.
            value_iso = openai_agent.validate_iso_date(item[field])
            if not value_iso:
                raise _invalid("保质期日期无效，请使用 YYYY-MM-DD 格式。")
            ingredient[field] = value_iso
        raw_source = item.get("expirySource")
        if ingredient.get("expiryDate") and isinstance(raw_source, str) and raw_source.strip() in _EXPIRY_SOURCES:
            ingredient["expirySource"] = raw_source.strip()
        category = item.get("category")
        if isinstance(category, str) and category.strip() in _FRIDGE_CATEGORIES:
            ingredient["category"] = category.strip()
        if item.get("kind") == "生活用品" or openai_agent.is_household_name(ingredient["name"]):
            ingredient["kind"] = "生活用品"
            ingredient["category"] = "生活用品"
        if item.get("status") == "review":
            ingredient["status"] = "review"
        items.append(ingredient)
    return items


def _with_fridge_photo(item: Json) -> Json:
    return {**item, "photo": _clean_photo(item.get("photo")) or match_ingredient_media_ref(item["name"])}


def _merge_fridge_dates(merged: Json, known: Json, item: Json, raw: Json) -> None:
    # Quantity selection must never determine which batch's expiry survives.
    is_scan = raw.get("fromScan") is True
    old_prod = known.get("productionDate")
    has_prod = ("productionDate" in raw) and (not is_scan or raw.get("productionDate") not in (None, ""))
    new_prod = item.get("productionDate") if has_prod else old_prod
    old_exp = known.get("expiryDate")
    has_exp = ("expiryDate" in raw) and (not is_scan or raw.get("expiryDate") not in (None, ""))
    new_exp = item.get("expiryDate") if has_exp else old_exp
    old_src = known.get("expirySource")
    has_src = ("expirySource" in raw) and (not is_scan or raw.get("expirySource") not in (None, ""))
    new_src = (
        item.get("expirySource")
        if (has_src or has_exp)
        else old_src
    )
    diff_prod = bool(old_prod and new_prod and old_prod != new_prod)
    if diff_prod:
        merged["productionDate"] = min(old_prod, new_prod)
        merged["status"] = "review"
        old_exp_present = bool(old_exp)
        new_exp_explicit = has_exp
        new_exp_present = bool(item.get("expiryDate")) if new_exp_explicit else False
        if old_exp_present and new_exp_present:
            if old_exp < new_exp:
                merged["expiryDate"] = old_exp
                chosen_src = old_src
            elif new_exp < old_exp:
                merged["expiryDate"] = new_exp
                chosen_src = new_src
            else:
                merged["expiryDate"] = old_exp
                chosen_src = old_src if old_src in ("printed", "manual") else (new_src or old_src)
        elif old_exp_present:
            # Keep old batch's expiry ONLY if old batch is the older production batch and wasn't explicitly cleared.
            if old_prod < new_prod and not (new_exp_explicit and not item.get("expiryDate")):
                merged["expiryDate"] = old_exp
                chosen_src = old_src
            else:
                merged.pop("expiryDate", None)
                chosen_src = None
        elif new_exp_present:
            # Keep new batch's expiry ONLY if new batch is the older production batch.
            if new_prod < old_prod:
                merged["expiryDate"] = new_exp
                chosen_src = new_src
            else:
                merged.pop("expiryDate", None)
                chosen_src = None
        else:
            merged.pop("expiryDate", None)
            chosen_src = None
    else:
        if new_prod:
            merged["productionDate"] = new_prod
        else:
            merged.pop("productionDate", None)
        if not new_exp:
            merged.pop("expiryDate", None)
            chosen_src = None
        elif old_exp and old_exp != new_exp:
            merged["status"] = "review"
            if old_exp < new_exp:
                merged["expiryDate"] = old_exp
                chosen_src = old_src
            else:
                merged["expiryDate"] = new_exp
                chosen_src = new_src
        else:
            merged["expiryDate"] = new_exp
            chosen_src = old_src if (old_exp == new_exp and old_src in ("printed", "manual")) else (new_src or old_src)
    if merged.get("expiryDate") and chosen_src in _EXPIRY_SOURCES:
        merged["expirySource"] = chosen_src
    else:
        merged.pop("expirySource", None)


_HYDRATED_LONG_REMARK_RE = re.compile(
    r"(?:泡|浸|放|存|养|搁|留|待|呆|静置|水(?:里[头边面]?|中|内))[^，,。；;！？!\n]{0,6}"
    r"(?:一整夜|整夜|一夜|过夜|隔夜|通宵|一周|一个?(?:星期|礼拜)|好几天|几天|"
    r"[二两三四五六七八九十2-9]\s*(?:个?[天日周晚夜宿]|个?(?:星期|礼拜))|"
    r"[1-9]\d+\s*[天日周]|(?:2[4-9]|[3-9]\d|二十[四五六七八九]|[三四五六七八九]十)\s*小时)"
)


def is_hydrated_stale(name: str, remark: str, stored_date: str | None, today_dt: date | None = None) -> bool:
    nm = str(name or "").strip()
    rem = str(remark or "").strip()
    if not ((rem and _HYDRATED_OR_COOKED_RE.search(rem)) or (nm and _HYDRATED_OR_COOKED_RE.search(nm))):
        return False
    if rem and (_HYDRATED_LONG_REMARK_RE.search(rem) or _has_stale_or_failed_remark(rem)):
        return True
    stored_str = str(stored_date or "").strip()[:10]
    if not stored_str:
        return False
    try:
        ref_dt = today_dt or openai_agent._now_china().date()
        age_days = (ref_dt - date.fromisoformat(stored_str)).days
        clean_nm = _NON_MEAT_NAME_RE.sub("", nm)
        remind = 1 if _PERISHABLE_MEAT_RE.search(clean_nm) else 3
        return age_days >= remind + 2
    except ValueError:
        return False


def _apply_persisted_spoilage_guard(entry: Json) -> None:
    """Persist review/household safety flags & scrub unsafe advice whenever stored expiryDate is past, remark declares spoilage, or name is a household chemical."""
    name = str(entry.get("name") or "").strip()
    if name and openai_agent.is_household_name(name):
        entry["kind"] = "生活用品"
        entry["category"] = "生活用品"
    today_dt = openai_agent._now_china().date()
    today_iso = today_dt.isoformat()
    exp = entry.get("expiryDate")
    exp_past = bool(isinstance(exp, str) and exp[:10] < today_iso)
    rem = str(entry.get("remark") or "").strip()
    rem_spoiled = openai_agent.is_spoiled_text(rem, today=today_dt)
    name_spoiled = bool(name and openai_agent.is_spoiled_text(name, today=today_dt))
    hydrated_stale = is_hydrated_stale(name, rem, entry.get("storedDate"), today_dt)
    if exp_past or rem_spoiled or name_spoiled or hydrated_stale:
        entry["status"] = "review"
    if rem and (exp_past or rem_spoiled or name_spoiled or hydrated_stale or entry.get("status") == "review"):
        cleaned = openai_agent.sanitize_spoiled_remark(rem, is_spoiled=True, today=today_dt)
        if cleaned != rem:
            entry["remark"] = cleaned


def _has_sticky_safety_remark(remark: str) -> bool:
    return bool(
        remark and (
            openai_agent.is_spoiled_text(remark)
            or openai_agent.has_calendar_expiry_phrase(remark)
            or _HYDRATED_OR_COOKED_RE.search(remark)
        )
    )


def _merge_fridge_item(known: Json, item: Json, raw: Json) -> Json:
    stored = known if item["amount"] is None and known.get("amount") else item
    known_remark = known.get("remark") or ""
    item_remark = item.get("remark") or ""
    ack = _is_explicit_ack(raw)
    known_spoiled = bool(known_remark and openai_agent.is_spoiled_text(known_remark))
    known_sticky = bool(known_remark and _has_sticky_safety_remark(known_remark))
    is_explicit_restock_rem = raw.get("fromScan") is not True and (raw.get("freshBatch") is True or _is_explicit_fresh_restock(item_remark))
    if (
        known_sticky
        and (known_spoiled or not is_explicit_restock_rem)
        and not ack
        and known_remark not in item_remark
    ):
        if known_spoiled and openai_agent.is_spoiled_text(item_remark):
            remark = item_remark
        elif item_remark and not known_spoiled and (openai_agent.is_spoiled_text(item_remark) or is_hydrated_stale(item["name"], item_remark, item.get("storedDate"))):
            remark = f"{item_remark}；{known_remark}"[:200]
        else:
            remark = known_remark if not item_remark else f"{known_remark}；{item_remark}"[:200]
    else:
        remark = item_remark or known_remark
    merged = {
        **stored, "photo": item.get("photo", known.get("photo")),
        **({"remark": remark} if remark else {}),
    }
    new_stored = item.get("storedDate")
    old_stored = known.get("storedDate")
    if new_stored:
        merged["storedDate"] = new_stored
    elif old_stored:
        merged["storedDate"] = old_stored
    else:
        merged.pop("storedDate", None)
    chosen_cat, cat_conflict = openai_agent.pick_perishable_category(known.get("category"), item.get("category"))
    if chosen_cat:
        merged["category"] = chosen_cat
    for field in ("kind", "category"):
        if item.get(field) == "生活用品" or known.get(field) == "生活用品":
            merged[field] = "生活用品"
    # The sanitizer only stores review. An explicit non-scan acknowledgement can clear
    # it even when an omitted amount makes us reuse the previous record.
    if ack:
        merged.pop("status", None)
    elif item.get("status") == "review" or known.get("status") == "review" or cat_conflict:
        merged["status"] = "review"
    _merge_fridge_dates(merged, known, item, raw)
    # Preserve earlier storedDate when keeping a calculated shelf-life estimate,
    # keeping a review-flagged record, or re-scanning an existing perishable item
    # with omitted/decreased/same amount or stale/failed remark without explicit restock.
    if old_stored and merged.get("storedDate") and old_stored < merged["storedDate"]:
        omitted_or_same_or_scan = (
            item["amount"] is None
            or (known.get("amount") is not None and item["amount"] <= known.get("amount"))
            or raw.get("fromScan") is True
            or _has_stale_or_failed_remark(item_remark)
        )
        is_explicit_restock = (
            raw.get("fromScan") is not True
            and not openai_agent.is_spoiled_text(item_remark)
            and (raw.get("freshBatch") is True or _is_explicit_fresh_restock(item_remark))
        )
        keep_for_calc = merged.get("expirySource") == "calculated"
        hyd_any = bool(
            _HYDRATED_OR_COOKED_RE.search(str(merged.get("name") or ""))
            or _HYDRATED_OR_COOKED_RE.search(str(merged.get("remark") or ""))
        )
        keep_for_perishable = (
            not ack
            and (
                (not is_explicit_restock and hyd_any)
                or (not merged.get("expiryDate") and known.get("status") == "review")
                or (
                    not is_explicit_restock
                    and omitted_or_same_or_scan
                    and _is_perishable_fridge_item(merged.get("name"), merged.get("category"), known.get("category"), merged.get("remark"))
                )
            )
        )
        if keep_for_calc or keep_for_perishable:
            merged["storedDate"] = old_stored
    _apply_persisted_spoilage_guard(merged)
    return _with_fridge_photo(merged)


def _same_dish(first: Json, second: Json) -> bool:
    return (
        first["title"] == second["title"]
        and first["notes"] == second["notes"]
        and _clean_photo(first.get("photo")) == _clean_photo(second.get("photo"))
        and all(first.get(key, "") == second.get(key, "") for key in ("remark", "backendRecipeId"))
        and (first.get("planned") is True) == (second.get("planned") is True)
        and _json(first["ingredients"]) == _json(second["ingredients"])
        and _json(first.get("steps", [])) == _json(second.get("steps", []))
    )


def _check_version(dish: Json, expected: Any) -> None:
    if expected is not None and (type(expected) not in (int, float) or dish["version"] != expected):
        raise RoomError("DISH_CONFLICT", "这道菜刚被其他成员修改，请关闭编辑后重新打开。")


def _check_fridge_revision(current: Json, event: Json, *, allow_initialize_only: bool = False) -> None:
    if "expectedRevision" not in event or (allow_initialize_only and event.get("initializeOnly") is True):
        return
    expected = event["expectedRevision"]
    if type(expected) is not int or current["revision"] != expected:
        raise RoomError("FRIDGE_CONFLICT", "冰箱库存已被其他成员更新，请刷新后重试。")


def _check_menu_size(size: int, *, recipes: bool = False) -> None:
    limit, label = (_MAX_RECIPES, "共享拿手菜") if recipes else (_MAX_DISHES, "共享菜单")
    if size > limit:
        raise RoomError("MENU_FULL", f"{label}最多添加 {limit} 道菜。")


def _fridge_key(scope: str, identity: str) -> str:
    return hashlib.sha256(f"dinner-fridge:{scope}:{identity}".encode()).hexdigest()[:32]


def _has_personal_seed(event: Json) -> bool:
    return event.get("code") in (None, "") and event.get("seed") is not None and event["seed"] != []


def _photo_ids(entries: Iterable[Json]) -> set[str]:
    return {
        photo[len(_MEDIA_PREFIX):] for entry in entries
        if isinstance(entry, dict) and isinstance(photo := entry.get("photo"), str)
        and photo.startswith(_MEDIA_PREFIX + "m_") and _MEDIA_ID_PATTERN.fullmatch(photo[len(_MEDIA_PREFIX):])
    }


def _room_photo_ids(room: Json) -> set[str]:
    groups = [room.get("dishes", []), room.get("recipes", []), *room.get("dayMenus", {}).values()]
    return _photo_ids(entry for group in groups for entry in group)


def _index_photos(db: sqlite3.Connection, code: str, ids: set[str], *, fridge: bool = False) -> None:
    # A photo can be shared by both a dish and the fridge. Clearing one source
    # must neither revoke the other nor require reading the other JSON document.
    source = 2 if fridge else 1
    db.execute("DELETE FROM collab_media_refs WHERE code = ? AND sources = ?", (code, source))
    db.execute("UPDATE collab_media_refs SET sources = ? WHERE code = ? AND sources = 3", (3 - source, code))
    db.executemany(
        """INSERT INTO collab_media_refs (media_id, code, sources) VALUES (?, ?, ?)
           ON CONFLICT(media_id, code) DO UPDATE SET sources = sources | excluded.sources""",
        ((media_id, code, source) for media_id in ids),
    )


def _index_room(db: sqlite3.Connection, code: str, room: Json, updated: str) -> None:
    db.execute("DELETE FROM collab_room_members WHERE code = ?", (code,))
    if room.get("retired"):
        db.execute("DELETE FROM collab_room_meta WHERE code = ?", (code,))
        db.execute("DELETE FROM collab_media_refs WHERE code = ?", (code,))
        return
    members = room.get("members", [])
    db.executemany(
        """INSERT INTO collab_room_members (identity, code, is_owner, can_edit, updated_at, member_id)
           VALUES (?, ?, ?, ?, ?, ?)""",
        ((m["identity"], code, i == 0, i == 0 or m.get("canEdit", True) is not False, updated, m["id"])
         for i, m in enumerate(members)),
    )
    db.execute(
        """INSERT INTO collab_room_meta (code, revision, fridge_revision, updated_at, name, account_menu, independent, member_count)
           VALUES (?, ?, 0, ?, ?, ?, ?, ?)
           ON CONFLICT(code) DO UPDATE SET revision = excluded.revision, updated_at = excluded.updated_at,
           name = excluded.name, account_menu = excluded.account_menu, independent = excluded.independent,
           member_count = excluded.member_count""",
        (code, room.get("revision", 0), updated, _json(room.get("name", "")), bool(room.get("accountMenu")),
         bool(room.get("independent")), len(members)),
    )
    _index_photos(db, code, _room_photo_ids(room))


def day_plan_digest(dishes: list[Json]) -> str:
    canonical = json.dumps(_public_dishes(dishes), sort_keys=True, ensure_ascii=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def _resolve_removals(names: Iterable[str], stock: dict[str, Json], *, allow_synonyms: bool = False) -> list[str]:
    if not allow_synonyms:
        return list(dict.fromkeys(name for name in names if name in stock))
    # Prefer the exact stock key if a household keeps both variants separately.
    aliases = {strict_fridge_key(name): name for name in reversed(stock)}
    return list(dict.fromkeys(
        actual for name in names if (actual := name if name in stock else aliases.get(strict_fridge_key(name)))
    ))


class _Rooms:
    def __init__(self, db: sqlite3.Connection, openid: str, *, allow_synonym_removal: bool = False):
        self.db = db
        self.openid = openid
        self.identity = hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest()
        self.allow_synonym_removal = allow_synonym_removal
        self.changed_dishes = 0
        self.removed_dishes = 0
        self.changed_items: list[Json] = []
        self.removed_names: list[str] = []
        self.fridge_code: str | None = None

    def _room(self, code: str) -> Json | None:
        row = self.db.execute("SELECT payload FROM collab_rooms WHERE code = ?", (code,)).fetchone()
        return json.loads(row[0]) if row else None

    def _save_room(self, code: str, room: Json) -> None:
        updated = datetime.now(timezone.utc).isoformat()
        self.db.execute(
            """INSERT INTO collab_rooms (code, payload, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(code) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at""",
            (code, _json(room), updated),
        )
        _index_room(self.db, code, room, updated)

    def _member(self, room: Json) -> Json | None:
        return next((member for member in room["members"] if member["identity"] == self.identity), None)

    def _new_member(self, value: Any) -> Json:
        name = _clean_text(value, 24, "昵称")
        if not name:
            raise _invalid("请填写你的昵称。")
        # Generate once per room membership, as the cloud function does.
        return {"identity": self.identity, "name": name, "id": secrets.token_hex(16), "canEdit": True}

    def _read_room(self, code: str, *, distinguish_deleted: bool = False) -> tuple[Json, Json | None]:
        room = self._room(code)
        if distinguish_deleted and room and room.get("retired"):
            raise RoomError("ROOM_DELETED", "管理员已删除这个菜单。")
        if not room or room.get("retired"):
            raise _room_not_found()
        return room, self._member(room)

    @staticmethod
    def _require_member(member: Json | None) -> Json:
        if member is None:
            raise RoomError("ROOM_FORBIDDEN", "请先使用邀请码加入共享菜单。")
        return member

    @staticmethod
    def _is_owner(room: Json, member: Json | None) -> bool:
        return member is not None and room["members"][0]["id"] == member["id"]

    @staticmethod
    def _member_can_edit(room: Json, member: Json | None) -> bool:
        return _Rooms._is_owner(room, member) or (member is not None and member.get("canEdit", True) is not False)

    @staticmethod
    def _require_editor(room: Json, member: Json | None) -> Json:
        member = _Rooms._require_member(member)
        if not _Rooms._member_can_edit(room, member):
            raise RoomError("ROOM_FORBIDDEN", "你当前仅有查看权限，无法修改共享菜单。")
        return member

    @staticmethod
    def _check_owner(room: Json, member: Json | None) -> None:
        if not _Rooms._is_owner(room, member):
            raise RoomError("ROOM_FORBIDDEN", "只有菜单管理员可以执行此操作。")

    @staticmethod
    def _public_members(room: Json) -> list[Json]:
        return [
            {"id": member["id"], "name": member["name"], "canEdit": index == 0 or member.get("canEdit", True) is not False}
            for index, member in enumerate(room["members"])
        ]

    def _public_room(self, code: str, room: Json, member: Json) -> Json:
        public = {
            "code": code,
            "name": room["name"],
            "fridgeName": room.get("fridgeName", ""),
            "recipesName": room.get("recipesName", ""),
            "members": self._public_members(room),
            "dishes": _public_dishes(room["dishes"]),
            "recipes": _public_dishes(room.get("recipes", [])),
            "ownerId": room["members"][0]["id"],
            "selfId": member["id"],
            "canEdit": self._member_can_edit(room, member),
            "revision": room["revision"],
            "independent": bool(room.get("independent", False)),
        }
        if room.get("accountMenu"):
            public.update(accountMenu=True, dayMenus={day: _public_dishes(dishes) for day, dishes in room["dayMenus"].items()})
        return public

    def _change_room(self, code: str, room: Json, member: Json, **change: Any) -> Json:
        if change:
            room = {**room, **change, "revision": room["revision"] + 1}
            self._save_room(code, room)
        return self._public_room(code, room, member)

    def _account_slot(self) -> tuple[str, Json | None]:
        for attempt in range(32):
            digest = hashlib.sha256(f"dinner-account-v1:{self.openid}:{attempt}".encode()).digest()
            code = "".join(_ALPHABET[byte % len(_ALPHABET)] for byte in digest[:8])
            room = self._room(code)
            if room is None or (room.get("accountMenu") and not room.get("independent") and room["members"][0]["identity"] == self.identity):
                return code, room
        raise RoomError("ROOM_CREATE_FAILED", "暂时无法打开账号菜单，请重试。")

    def _authorize_media_refs(self, entries: Iterable[Json]) -> None:
        media_ids: set[str] = set()
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            photo = _clean_photo(entry.get("photo"))
            if photo.startswith(f"{_MEDIA_PREFIX}mt_"):
                raise RoomError("MEDIA_FORBIDDEN", "临时识图照片不能保存为永久封面。")
            if photo.startswith(f"{_MEDIA_PREFIX}m_"):
                media_ids.add(photo[len(_MEDIA_PREFIX):])
        if not media_ids:
            return
        ids_list = list(media_ids)
        placeholders = ",".join("?" for _ in ids_list)
        rows = self.db.execute(
            f"SELECT media_id, owner_id FROM collab_media WHERE media_id IN ({placeholders})",
            ids_list,
        ).fetchall()
        for media_id, owner_id in rows:
            if not _can_read_user_media(self.db, self.openid, owner_id, media_id):
                raise RoomError("MEDIA_FORBIDDEN", "无权引用该照片。")

    def _create(self, event: Json, *, independent: bool) -> Json:
        member = self._new_member(event.get("hostName"))
        name = _clean_text(event.get("name"), 36, "菜单名称", f"{member['name']}的菜单")
        recipes = _clean_menu_dishes(event.get("recipes"), member, recipes=True)
        self._authorize_media_refs(recipes)
        fridge_name = _clean_text(event.get("fridgeName"), 36, "冰箱名称")
        recipes_name = _clean_text(event.get("recipesName"), 36, "拿手菜单名称")
        room = {"name": name, "fridgeName": fridge_name, "recipesName": recipes_name, "members": [member], "dishes": [], "recipes": recipes, "revision": 1}
        if not independent and event.get("accountMenu") is True:
            value = event.get("dayMenus")
            if not isinstance(value, dict):
                raise _invalid("无法读取账号菜单。")
            day_menus = {_check_day(day): _clean_menu_dishes(dishes, member) for day, dishes in value.items()}
            for day_list in day_menus.values():
                self._authorize_media_refs(day_list)
            code, existing = self._account_slot()
            if existing:
                return self._public_room(code, existing, existing["members"][0])
            room.update(accountMenu=True, dayMenus=day_menus)
            self._save_room(code, room)
            return self._public_room(code, room, member)
        if independent:
            room.update(accountMenu=True, dayMenus={}, independent=True)
        else:
            room["dishes"] = _clean_menu_dishes(event.get("dishes"), member)
            self._authorize_media_refs(room["dishes"])
        for _ in range(4):
            code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
            if self._room(code) is None:
                self._save_room(code, room)
                return self._public_room(code, room, member)
        raise RoomError("ROOM_CREATE_FAILED", "暂时无法分配邀请码，请重试。")

    def _list_menus(self) -> list[Json]:
        rows = self.db.execute(
            """SELECT m.code, r.name, m.is_owner, m.can_edit, r.account_menu, r.independent, r.member_count
               FROM collab_room_members m JOIN collab_room_meta r ON r.code = m.code
               WHERE m.identity = ? ORDER BY m.code""",
            (self.identity,),
        )
        return [
            {"code": code, "name": json.loads(name), "owned": bool(owned), "canEdit": bool(can_edit),
             "accountMenu": bool(account_menu), "independent": bool(independent), "memberCount": member_count}
            for code, name, owned, can_edit, account_menu, independent, member_count in rows
        ]

    def _preview(self, code: str, day: Any) -> Json:
        room, member = self._read_room(code)
        account_menu = room.get("accountMenu", False)
        if account_menu:
            days = room["dayMenus"]
            dishes = days.get(day) if isinstance(day, str) and _DAY_PATTERN.fullmatch(day) else None
            count = len(dishes) if dishes is not None else sum(map(len, days.values()))
        else:
            count = len(room["dishes"])
        return {
            "code": code,
            "name": room["name"],
            "fridgeName": room.get("fridgeName", ""),
            "recipesName": room.get("recipesName", ""),
            "ownerName": room["members"][0]["name"] or "好友",
            "memberCount": len(room["members"]),
            "members": self._public_members(room),
            "dishCount": count,
            "alreadyMember": member is not None,
            "accountMenu": account_menu,
        }

    def _join(self, code: str, name: Any) -> Json:
        joining = self._new_member(name)
        room, member = self._read_room(code)
        if member is not None:
            return self._public_room(code, room, member)
        if len(room["members"]) >= _MAX_MEMBERS:
            raise RoomError("ROOM_FULL", f"这个菜单最多支持 {_MAX_MEMBERS} 人协作，无法再加入。")
        return self._change_room(code, room, joining, members=[*room["members"], joining])

    def _rename(self, code: str, event: Json) -> Json:
        room, member = self._read_room(code)
        member = self._require_editor(room, member)
        names = {"name": "菜单名称", "fridgeName": "冰箱名称", "recipesName": "拿手菜单名称"}
        if not any(field in event for field in names):
            raise _invalid("请填写要修改的名称。")
        patch = {}
        for field, label in names.items():
            if field in event:
                value = _clean_text(event.get(field), 36, label)
                if field == "name" and not value:
                    raise _invalid("请填写菜单名称。")
                if room.get(field, "") != value:
                    patch[field] = value
        return self._change_room(code, room, member, **patch)

    def _set_member_permission(self, code: str, event: Json) -> Json:
        room, member = self._read_room(code)
        self._check_owner(room, member)
        member = self._require_member(member)
        can_edit = event.get("canEdit")
        if type(can_edit) is not bool:
            raise _invalid("请指定成员编辑权限。")
        member_id = event.get("memberId")
        if not isinstance(member_id, str) or not member_id.strip(_JS_WHITESPACE):
            raise _invalid("请选择要修改权限的成员。")
        target = next((candidate for candidate in room["members"] if candidate["id"] == member_id), None)
        if target is None:
            raise _invalid("没有找到该成员。")
        if self._is_owner(room, target):
            raise _invalid("菜单管理员始终拥有编辑权限。")
        if self._member_can_edit(room, target) == can_edit:
            return self._public_room(code, room, member)
        target["canEdit"] = can_edit
        return self._change_room(code, room, member, members=room["members"])

    def _retire(self, code: str) -> None:
        self.db.execute("DELETE FROM collab_fridges WHERE fridge_key = ?", (_fridge_key("menu", code),))
        self._save_room(code, {"retired": True})

    def _delete_menu(self, code: str) -> None:
        room = self._room(code)
        if room is None:
            raise _room_not_found()
        if not room.get("retired"):
            self._check_owner(room, self._member(room))
            self._retire(code)

    def _purge_owned_media(self) -> None:
        purge_user_source_caches(self.openid)
        self.db.execute("DELETE FROM collab_media_temp WHERE owner_id = ?", (self.openid,))
        self.db.execute("DELETE FROM collab_media_chunks WHERE openid = ?", (self.openid,))
        self.db.execute("DELETE FROM collab_media_uploads WHERE openid = ?", (self.openid,))
        self.db.execute("DELETE FROM collab_media_owners WHERE openid = ?", (self.openid,))
        # Identical uploads share a content ID. Preserve any other uploader's independent copy.
        owned = dict(self.db.execute(
            """SELECT m.media_id, (SELECT o.openid FROM collab_media_owners o
                                   WHERE o.media_id = m.media_id LIMIT 1)
               FROM collab_media m WHERE m.owner_id = ?""", (self.openid,),
        ))
        unused = {media_id for media_id, other in owned.items() if other is None}
        if unused:
            # Older writers can omit or leave stale collab_media_refs. Only exact photo
            # fields in live rooms and their shared fridges keep an otherwise private image.
            shared_fridges = set()
            for code, payload in self.db.execute("SELECT code, payload FROM collab_rooms"):
                room = json.loads(payload)
                if room.get("retired"):
                    continue
                unused.difference_update(_room_photo_ids(room))
                if not unused:
                    break
                shared_fridges.add(_fridge_key("menu", code))
            if unused and shared_fridges:
                for key, payload in self.db.execute("SELECT fridge_key, payload FROM collab_fridges"):
                    if key in shared_fridges:
                        unused.difference_update(_photo_ids(json.loads(payload).get("items", [])))
                        if not unused:
                            break
        for media_id in owned:
            photo_vision.discard_original_media(media_id)
        self.db.executemany("DELETE FROM collab_media WHERE media_id = ?", ((mid,) for mid in unused))
        # A retained shared photo is readable through current membership only.
        self.db.executemany(
            "UPDATE collab_media SET owner_id = ? WHERE media_id = ?",
            ((other or "", mid) for mid, other in owned.items() if mid not in unused),
        )

    def _delete_account(self) -> None:
        for _ in range(8):
            entries = self.db.execute(
                """SELECT code FROM collab_room_members WHERE identity = ? ORDER BY code LIMIT 5""",
                (self.identity,),
            ).fetchall()
            for (code,) in entries:
                room, _ = self._read_room(code)
                member_id = self._require_member(self._member(room))["id"]
                members = room["members"]
                if len(members) == 1 or (room.get("accountMenu") and members[0]["id"] == member_id):
                    self._retire(code)
                    continue
                room["members"] = [member for member in members if member["id"] != member_id]
                if members[0]["id"] == member_id:
                    room["members"][0]["canEdit"] = True
                room["dishes"] = [dish for dish in room["dishes"] if dish["authorId"] != member_id]
                room["recipes"] = [recipe for recipe in room.get("recipes", []) if recipe["authorId"] != member_id]
                if room.get("accountMenu"):
                    for day, dishes in room["dayMenus"].items():
                        room["dayMenus"][day] = [dish for dish in dishes if dish["authorId"] != member_id]
                room["revision"] += 1
                self._save_room(code, room)
            if len(entries) < 5:
                self.db.execute("DELETE FROM collab_fridges WHERE fridge_key = ?", (_fridge_key("personal", self.openid),))
                openai_agent.purge_user_data_on_conn(self.db, self.openid)
                self._purge_owned_media()
                _bump_account_delete_gen(self.db, self.identity)
                return
        # The caller commits the completed batches before asking the user to retry.
        photo_vision.discard_user_originals(self.openid)
        _bump_account_delete_gen(self.db, self.identity)
        raise RoomError("DELETE_PENDING", "还有共享资料需要清除，请再试一次。")

    def _membership(self, code: str) -> tuple | None:
        return self.db.execute(
            """SELECT r.revision, r.fridge_revision, m.member_id, m.can_edit, r.member_count
               FROM collab_room_members m JOIN collab_room_meta r ON r.code = m.code
               WHERE m.identity = ? AND m.code = ?""", (self.identity, code),
        ).fetchone()

    def _resolve_fridge(self, raw_code: Any, *, require_edit: bool = False) -> str:
        if raw_code in (None, ""):
            self.fridge_code = ""
            return _fridge_key("personal", self.openid)
        code = _check_code(raw_code)
        # Legacy writers may change membership without updating the lookup index.
        room, member = self._read_room(code)
        if require_edit:
            self._require_editor(room, member)
        else:
            self._require_member(member)
        self.fridge_code = code
        return _fridge_key("menu", code)

    def _fridge(self, key: str, *, known_revision: int | None = None) -> Json:
        row = self.db.execute("SELECT payload FROM collab_fridges WHERE fridge_key = ?", (key,)).fetchone()
        snapshot = json.loads(row[0]) if row else {"items": [], "revision": 0}
        if type(known_revision) is int and known_revision == snapshot["revision"]:
            return {"unchanged": True, "revision": snapshot["revision"]}
        out_items = []
        for entry in snapshot["items"]:
            item_copy = _with_fridge_photo(entry)
            _apply_persisted_spoilage_guard(item_copy)
            out_items.append(item_copy)
        snapshot["items"] = out_items
        return snapshot

    def _save_fridge(self, key: str, items: list[Json], revision: int) -> Json:
        snapshot = {"items": items, "revision": revision}
        updated = datetime.now(timezone.utc).isoformat()
        self.db.execute(
            """INSERT INTO collab_fridges (fridge_key, payload, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(fridge_key) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at""",
            (key, _json(snapshot), updated),
        )
        if self.fridge_code:
            self.db.execute(
                "UPDATE collab_room_meta SET fridge_revision = ?, fridge_updated_at = ? WHERE code = ?",
                (revision, updated, self.fridge_code),
            )
            _index_photos(self.db, self.fridge_code, _photo_ids(items), fridge=True)
        return snapshot

    def _get_fridge(self, event: Json) -> Json:
        key = self._resolve_fridge(event.get("code"), require_edit=False)
        revision = event.get("sinceRevision", event.get("knownRevision"))
        row = self.db.execute("SELECT payload FROM collab_fridges WHERE fridge_key = ?", (key,)).fetchone()
        if row is not None:
            raw_snap = json.loads(row[0])
            raw_items = raw_snap.get("items") or []
            upgraded: list[Json] = []
            transitioned = False
            for entry in raw_items:
                before = dict(entry)
                after = dict(entry)
                _apply_persisted_spoilage_guard(after)
                if after != before:
                    transitioned = True
                upgraded.append(after)
            if transitioned:
                new_snap = self._save_fridge(key, upgraded, raw_snap.get("revision", 0) + 1)
                return {**new_snap, "items": [_with_fridge_photo(item) for item in new_snap["items"]]}
            if type(revision) is int and revision == raw_snap.get("revision", 0) and (raw_snap.get("revision", 0) > 0 or not _has_personal_seed(event)):
                return {"unchanged": True, "revision": revision}
            return {**raw_snap, "items": [_with_fridge_photo(item) for item in raw_items]}
        if type(revision) is int and not _has_personal_seed(event) and revision == 0:
            return {"unchanged": True, "revision": 0}
        snapshot = {"items": [], "revision": 0}
        if not _has_personal_seed(event):
            return snapshot
        cleaned_seed = _clean_fridge_items(event["seed"], require_date=False)
        self._authorize_media_refs(cleaned_seed)
        seed_scan = event.get("fromScan") is True
        by_name = {}
        for item, raw in zip(cleaned_seed, event["seed"], strict=True):
            raw_eff = {**raw, "fromScan": True} if seed_scan and isinstance(raw, dict) else raw
            by_name[item["name"]] = _merge_fridge_item(by_name.get(item["name"], {}), item, raw_eff)
        return self._save_fridge(key, list(by_name.values()), 1)

    def _batch_fridge(self, event: Json) -> Json:
        """Atomically apply combined added + removed names to a fridge inside one transaction."""
        key = self._resolve_fridge(event.get("code"), require_edit=True)
        current = self._fridge(key)
        _check_fridge_revision(current, event)
        raw_added = event.get("added") or []
        raw_removed = event.get("removed", event.get("removed_names", []))
        if not isinstance(raw_added, list) or not isinstance(raw_removed, list):
            raise _invalid("请提供有效的冰箱批量更新参数。")
        added = _clean_fridge_items(raw_added, require_date=True) if raw_added else []
        self._authorize_media_refs(added)
        if len(raw_removed) > _MAX_FRIDGE_ITEMS:
            raise _invalid("一次最多移除 80 种食材。")
        removed = [_clean_text(name, 36, "食材名") for name in raw_removed]
        removed = [name for name in removed if name]
        if not added and not removed:
            raise _invalid("请填写要放入或移除的食材。")
        if {strict_fridge_key(i["name"]) for i in added}.intersection(map(strict_fridge_key, removed)):
            raise _invalid("同一批次不能同时放入和移除同一种食材。")
        before = {item["name"]: item for item in current["items"]}
        self.removed_names = _resolve_removals(
            removed, before, allow_synonyms=self.allow_synonym_removal or "expectedRevision" in event,
        )
        by_name = before.copy()
        event_scan = event.get("fromScan") is True
        for item, raw in zip(added, raw_added, strict=True):
            raw_eff = {**raw, "fromScan": True} if event_scan and isinstance(raw, dict) else raw
            by_name[item["name"]] = _merge_fridge_item(by_name.get(item["name"], {}), item, raw_eff)
        for name in self.removed_names:
            del by_name[name]
        self.changed_items = [item for name, item in by_name.items() if before.get(name) != item]
        if len(by_name) > _MAX_FRIDGE_ITEMS:
            raise RoomError("FRIDGE_FULL", "冰箱最多记录 80 种食材，移除一项后再添加。")
        items = list(by_name.values())
        return current if items == current["items"] else self._save_fridge(key, items, current["revision"] + 1)

    def _change_fridge(self, event: Json) -> Json:
        key = self._resolve_fridge(event.get("code"), require_edit=True)
        if sum(field in event for field in ("added", "removed", "updated")) != 1:
            raise _invalid("请选择放入、修改或移除食材。")
        current = self._fridge(key)
        _check_fridge_revision(current, event, allow_initialize_only=True)
        if event.get("initializeOnly") is True:
            room, member = self._read_room(_check_code(event.get("code")))
            self._check_owner(room, member)
            if "added" not in event:
                raise _invalid("请选择要分享的食材。")
            # BEGIN IMMEDIATE serializes the check and first copy with all fridge edits.
            if current["revision"] or current["items"]:
                return current
        if "updated" in event:
            updated = event["updated"]
            if not isinstance(updated, dict):
                raise _invalid("请提供有效的食材修改数据。")
            original_name = _clean_text(updated.get("originalName"), 36, "原食材名")
            if not original_name:
                raise _invalid("请填写原食材名。")
            raw_item = updated.get("item")
            item = _clean_fridge_items([raw_item], require_date=True)[0]
            self._authorize_media_refs([item])
            items = current["items"].copy()
            index = next((index for index, existing in enumerate(items) if existing["name"] == original_name), None)
            if index is None:
                raise RoomError("FRIDGE_ITEM_MISSING", "这项食材已被移除。")
            if item["name"] != original_name and any(existing["name"] == item["name"] for existing in items):
                raise RoomError("FRIDGE_ITEM_EXISTS", "冰箱里已有同名食材，请更换名称。")
            is_scan_u = bool(
                (isinstance(raw_item, dict) and raw_item.get("fromScan") is True)
                or updated.get("fromScan") is True
                or event.get("fromScan") is True
            )
            raw_eff_u = {**raw_item, "fromScan": True} if is_scan_u and isinstance(raw_item, dict) else raw_item
            ack_u = _is_explicit_ack(raw_eff_u)
            if items[index].get("status") == "review" and not ack_u:
                item["status"] = "review"
            old_remark = items[index].get("remark") or ""
            new_remark = item.get("remark") or ""
            old_spoiled = bool(old_remark and openai_agent.is_spoiled_text(old_remark))
            old_sticky = bool(old_remark and _has_sticky_safety_remark(old_remark))
            is_restock_u = not is_scan_u and (raw_eff_u.get("freshBatch") is True or _is_explicit_fresh_restock(new_remark))
            if old_sticky and not ack_u and (old_spoiled or not is_restock_u) and old_remark not in new_remark:
                if old_spoiled and openai_agent.is_spoiled_text(new_remark):
                    item["status"] = "review"
                else:
                    new_risk_u = bool(new_remark and not old_spoiled and (openai_agent.is_spoiled_text(new_remark) or is_hydrated_stale(item["name"], new_remark, item.get("storedDate"))))
                    item["remark"] = old_remark if not new_remark else (f"{new_remark}；{old_remark}" if new_risk_u else f"{old_remark}；{new_remark}")[:200]
                    if old_spoiled or new_risk_u:
                        item["status"] = "review"
            if items[index].get("kind") == "生活用品" or items[index].get("category") == "生活用品":
                if "kind" not in raw_eff_u or raw_eff_u.get("kind") == "生活用品":
                    item["kind"] = "生活用品"
                    item["category"] = "生活用品"
            if "category" not in item and "category" not in raw_eff_u and items[index].get("category"):
                item["category"] = items[index]["category"]
            if is_scan_u:
                _merge_fridge_dates(item, items[index], item, raw_eff_u)
            else:
                for field in _FRIDGE_DATES:
                    if field not in raw_eff_u and field in items[index]:
                        item[field] = items[index][field]
                if item.get("expiryDate"):
                    raw_src = raw_eff_u.get("expirySource")
                    same_exp = item["expiryDate"] == items[index].get("expiryDate")
                    if isinstance(raw_src, str) and raw_src.strip() in _EXPIRY_SOURCES:
                        item["expirySource"] = raw_src.strip()
                    elif ("expirySource" not in raw_eff_u or raw_src is None) and ("expiryDate" not in raw_eff_u or same_exp) and items[index].get("expirySource") in _EXPIRY_SOURCES:
                        item["expirySource"] = items[index]["expirySource"]
                else:
                    item.pop("expirySource", None)
            old_stored_u = items[index].get("storedDate")
            new_stored_u = item.get("storedDate")
            rem_u = str(item.get("remark") or "").strip()
            known_amt_u = items[index].get("amount")
            amt_decreased_or_scan = (
                is_scan_u
                or (known_amt_u is not None and item["amount"] is not None and item["amount"] < known_amt_u)
                or _has_stale_or_failed_remark(new_remark)
            )
            hyd_u = bool(
                _HYDRATED_OR_COOKED_RE.search(str(items[index].get("name") or ""))
                or _HYDRATED_OR_COOKED_RE.search(str(item.get("name") or ""))
                or _HYDRATED_OR_COOKED_RE.search(rem_u or old_remark)
            )
            if (
                old_stored_u
                and new_stored_u
                and old_stored_u < new_stored_u
                and not ack_u
                and (is_scan_u or raw_eff_u.get("freshBatch") is not True)
                and (
                    item.get("expirySource") == "calculated"
                    or (not is_restock_u and hyd_u)
                    or (
                        not is_restock_u
                        and (bool(rem_u) or amt_decreased_or_scan)
                        and _is_perishable_fridge_item(item.get("name"), item.get("category"), items[index].get("category"), rem_u or old_remark)
                    )
                )
            ):
                item["storedDate"] = old_stored_u
            existing_photo = items[index]["photo"]
            if "photo" not in raw_item and existing_photo != match_ingredient_media_ref(original_name):
                item["photo"] = existing_photo
            _apply_persisted_spoilage_guard(item)
            items[index] = _with_fridge_photo(item)
        else:
            adding = "added" in event
            added = _clean_fridge_items(event["added"], require_date=True) if adding else []
            self._authorize_media_refs(added)
            removed = "" if adding else _clean_text(event["removed"], 36, "食材名")
            if not added and not removed:
                raise _invalid("请填写要放入或移除的食材。")
            by_name = {item["name"]: item for item in current["items"]}
            event_scan = event.get("fromScan") is True
            for item, raw in zip(added, event.get("added", []), strict=True):
                raw_eff = {**raw, "fromScan": True} if event_scan and isinstance(raw, dict) else raw
                by_name[item["name"]] = _merge_fridge_item(by_name.get(item["name"], {}), item, raw_eff)
            if removed:
                by_name.pop(removed, None)
            if len(by_name) > _MAX_FRIDGE_ITEMS:
                raise RoomError("FRIDGE_FULL", "冰箱最多记录 80 种食材，移除一项后再添加。")
            items = list(by_name.values())
        return current if items == current["items"] else self._save_fridge(key, items, current["revision"] + 1)

    def _change_dishes(
        self, code: str, day: Any, change: DishChange, *, recipes: bool = False, plan: Json | None = None,
    ) -> Json:
        room, member = self._read_room(code)
        member = self._require_editor(room, member)
        if plan is not None and "expectedRevision" in plan:
            expected = plan["expectedRevision"]
            unchanged_day = (
                room.get("accountMenu") and "expectedDayDigest" in plan
                and plan["expectedDayDigest"] == day_plan_digest(room["dayMenus"].get(_check_day(day), []))
            )
            if type(expected) is not int or (expected != room["revision"] and not (unchanged_day and 0 < expected < room["revision"])):
                raise RoomError("PLAN_CONFLICT", "菜单已被其他成员更新，请刷新后重新排菜。")
        if recipes:
            dishes = change(room.get("recipes", []), member)
            patch = {} if dishes is None else {"recipes": dishes}
        elif room.get("accountMenu"):
            key = _check_day(day)
            dishes = change(room["dayMenus"].get(key, []), member)
            patch = {} if dishes is None else {"dayMenus": {**room["dayMenus"], key: dishes}}
        else:
            dishes = change(room["dishes"], member)
            patch = {} if dishes is None else {"dishes": dishes}
        return self._change_room(code, room, member, **patch)

    def _add(self, code: str, event: Json, *, recipes: bool = False) -> Json:
        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            dish = _clean_dish(event.get("dish"), generate_id=True)
            self._authorize_media_refs([dish])
            existing = next((item for item in dishes if item["id"] == dish["id"]), None)
            if existing:
                if existing["authorId"] == member["id"] and _same_dish(existing, dish):
                    return None
                raise RoomError("DISH_EXISTS", "已有相同编号的菜品，请重新添加。")
            _check_menu_size(len(dishes) + 1, recipes=recipes)
            return [*dishes, _new_dish(dish, member)]

        return self._change_dishes(code, event.get("date"), change, recipes=recipes)

    def _add_batch(self, code: str, event: Json, *, recipes: bool = False) -> Json:
        """Atomically append multiple dishes/recipes inside one transaction (all-or-nothing)."""
        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            raw_list = _clean_list(event.get("dishes"), 10, "菜品列表")
            if not raw_list:
                raise _invalid("没有可添加的菜品。")
            cleaned = [_clean_dish(item, generate_id=True) for item in raw_list]
            self._authorize_media_refs(cleaned)
            if len({d["id"] for d in cleaned}) != len(cleaned):
                raise _invalid("批量添加中含有重复的菜品编号。")
            next_dishes = list(dishes)
            by_id = {item["id"]: item for item in next_dishes}
            for dish in cleaned:
                existing = by_id.get(dish["id"])
                if existing:
                    if existing["authorId"] == member["id"] and _same_dish(existing, dish):
                        continue
                    raise RoomError("DISH_EXISTS", "已有相同编号的菜品，请重新添加。")
                next_dishes.append(_new_dish(dish, member))
                by_id[dish["id"]] = next_dishes[-1]
            _check_menu_size(len(next_dishes), recipes=recipes)
            self.changed_dishes = len(next_dishes) - len(dishes)
            return next_dishes if self.changed_dishes else None

        return self._change_dishes(code, event.get("date"), change, recipes=recipes)

    def _update(self, code: str, event: Json, *, recipes: bool = False) -> Json:
        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            raw_dish = event.get("dish")
            dish = _clean_dish(raw_dish)
            self._authorize_media_refs([dish])
            existing = next((item for item in dishes if item["id"] == dish["id"]), None)
            if existing is None:
                raise RoomError("DISH_MISSING", "这道菜已被移除，请关闭编辑。")
            for field in ("remark", "backendRecipeId"):
                if field not in raw_dish and existing.get(field):
                    dish[field] = existing[field]
            if "photo" not in raw_dish and "photo" in existing:
                dish["photo"] = existing["photo"]
            if _same_dish(existing, dish):
                return None
            _check_version(existing, raw_dish.get("version"))
            updated = {
                **dish,
                "pinned": existing.get("pinned") is True,
                "authorId": existing["authorId"],
                "authorName": existing["authorName"],
                "version": existing["version"] + 1,
            }
            return [updated if item["id"] == dish["id"] else item for item in dishes]

        return self._change_dishes(code, event.get("date"), change, recipes=recipes)

    def _set_pinned(self, code: str, event: Json) -> Json:
        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            dish_id = _check_dish_id(event.get("dishId"))
            pinned = event.get("pinned")
            if type(pinned) is not bool:
                raise _invalid("请选择是否置顶。")
            existing = next((item for item in dishes if item["id"] == dish_id), None)
            if existing is None:
                raise RoomError("DISH_MISSING", "这道菜已被移除。")
            if (existing.get("pinned") is True) == pinned:
                return None
            _check_version(existing, event.get("version"))
            updated = {**existing, "pinned": pinned, "version": existing["version"] + 1}
            if pinned:
                return [updated, *(item for item in dishes if item["id"] != dish_id)]
            return [updated if item["id"] == dish_id else item for item in dishes]

        return self._change_dishes(code, event.get("date"), change)

    def _apply_plan(self, code: str, event: Json) -> Json:
        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            planned = [{**_clean_dish(dish), "planned": True} for dish in _clean_list(event.get("dishes"), 8, "排菜结果")]
            self._authorize_media_refs(planned)
            if not planned or len({dish["id"] for dish in planned}) != len(planned):
                raise _invalid("排菜结果为空或菜品编号重复，请重新排菜。")
            kept = [dish for dish in dishes if dish.get("pinned") is True or dish["authorId"] != member["id"] or not dish.get("planned")]
            kept_ids = {dish["id"] for dish in kept}
            names = {dish["title"] for dish in kept}
            by_id = {dish["id"]: dish for dish in dishes}
            additions: list[Json] = []
            for dish in planned:
                if dish["title"] in names:
                    continue
                previous = by_id.get(dish["id"])
                if dish["id"] in kept_ids or (previous is not None and not _same_dish(previous, dish)):
                    raise RoomError("DISH_EXISTS", "菜品编号冲突，请重新排菜。")
                additions.append(previous if previous is not None else _new_dish(dish, member))
                names.add(dish["title"])
            # Never wipe existing planned dishes when every incoming dish duplicates already-kept dishes.
            if not additions:
                return None
            kept.extend(additions)
            _check_menu_size(len(kept))
            self.changed_dishes = sum(dish["id"] not in by_id for dish in additions)
            self.removed_dishes = len(dishes) + self.changed_dishes - len(kept)
            return None if _json(kept) == _json(dishes) else kept

        return self._change_dishes(code, event.get("date"), change, plan=event)

    def _remove(self, code: str, event: Json, *, recipes: bool = False) -> Json:
        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            dish_id = _check_dish_id(event.get("dishId"))
            existing = next((item for item in dishes if item["id"] == dish_id), None)
            if existing is None:
                return None
            _check_version(existing, event.get("version"))
            return [dish for dish in dishes if dish["id"] != dish_id]

        return self._change_dishes(code, event.get("date"), change, recipes=recipes)

    def handle(self, event: Json) -> Json | list[Json] | None:
        action = event.get("action")
        match action:
            case "create" | "createMenu":
                return self._create(event, independent=action == "createMenu")
            case "listMenus":
                return self._list_menus()
            case "getOwnedMenu":
                code, room = self._account_slot()
                return self._public_room(code, room, room["members"][0]) if room else None
            case "deleteAccount":
                self._delete_account()
                return None
            case "getFridge":
                return self._get_fridge(event)
            case "changeFridge":
                return self._change_fridge(event)
            case "batchFridge" | "updateFridge":
                return self._batch_fridge(event)

        code = _check_code(event.get("code"))
        match action:
            case "preview":
                return self._preview(code, event.get("date"))
            case "join":
                return self._join(code, event.get("name"))
            case "get":
                revision = event.get("sinceRevision", event.get("knownRevision"))
                if type(revision) is int and (membership := self._membership(code)) and membership[0] == revision:
                    _, _, member_id, editable, count = membership
                    can_edit = bool(editable)
                    known_count = event.get("knownMemberCount", count)
                    if type(known_count) is int and known_count == count and event.get("knownCanEdit", can_edit) is can_edit:
                        return {
                            "unchanged": True, "code": code, "revision": revision,
                            "selfId": member_id, "canEdit": can_edit, "memberCount": count,
                        }
                room, member = self._read_room(code, distinguish_deleted=event.get("distinguishDeleted") is True)
                return self._public_room(code, room, self._require_member(member))
            case "renameMenu":
                return self._rename(code, event)
            case "setMemberPermission":
                return self._set_member_permission(code, event)
            case "deleteMenu":
                self._delete_menu(code)
                return None
            case "add" | "addRecipe":
                return self._add(code, event, recipes=action == "addRecipe")
            case "addBatch" | "addRecipeBatch":
                return self._add_batch(code, event, recipes=action == "addRecipeBatch")
            case "update" | "updateRecipe":
                return self._update(code, event, recipes=action == "updateRecipe")
            case "setPinned":
                return self._set_pinned(code, event)
            case "applyPlan":
                return self._apply_plan(code, event)
            case "remove" | "removeRecipe":
                return self._remove(code, event, recipes=action == "removeRecipe")
            case _:
                raise RoomError("INVALID_ACTION", "无法识别的菜单操作。")


_SCHEMA_LOCK = threading.Lock()
_SCHEMA_CACHE: dict[tuple[str, int, int], int] = {}


def _init_collab_schema(db: sqlite3.Connection) -> None:
    db.execute("CREATE TABLE IF NOT EXISTS collab_rooms (code TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS collab_fridges (fridge_key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)")
    db.execute("CREATE TABLE IF NOT EXISTS collab_account_deletions (identity TEXT PRIMARY KEY, gen INTEGER NOT NULL DEFAULT 0)")
    _ensure_media_table(db)
    _ensure_agent_idempotency_table(db)
    db.execute(
        """CREATE TABLE IF NOT EXISTS agent_user_constraints (
            openid_hash TEXT NOT NULL,
            room_code TEXT NOT NULL,
            avoid_json TEXT NOT NULL,
            all_veg INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,
            PRIMARY KEY (openid_hash, room_code)
        )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS agent_conversation_windows (
            window_key TEXT PRIMARY KEY,
            openid_hash TEXT NOT NULL,
            avoid_json TEXT NOT NULL,
            all_veg INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL
        )"""
    )
    db.execute("""CREATE TABLE IF NOT EXISTS collab_room_members (
        identity TEXT, code TEXT, is_owner INTEGER, can_edit INTEGER, updated_at TEXT, member_id TEXT,
        PRIMARY KEY (identity, code))""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_collab_room_members_code ON collab_room_members(code)")
    db.execute("""CREATE TABLE IF NOT EXISTS collab_room_meta (
        code TEXT PRIMARY KEY, revision INTEGER, fridge_revision INTEGER, updated_at TEXT,
        name TEXT, account_menu INTEGER, independent INTEGER, member_count INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS collab_media_refs (
        media_id TEXT, code TEXT, sources INTEGER NOT NULL DEFAULT 1, PRIMARY KEY (media_id, code))""")
    db.execute("CREATE INDEX IF NOT EXISTS idx_collab_media_refs_code ON collab_media_refs(code)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_collab_media_chunks_created ON collab_media_chunks(created_at)")
    db.execute("CREATE INDEX IF NOT EXISTS idx_collab_media_uploads_created ON collab_media_uploads(created_at)")
    for table, additions in (
        ("collab_room_meta", (("fridge_updated_at", "TEXT"),)),
        ("collab_media_chunks", (("remove_bg", "INTEGER NOT NULL DEFAULT 0"), ("ephemeral", "INTEGER NOT NULL DEFAULT 0"),
                                 ("target_ephemeral", "INTEGER"), ("photo_flow", "INTEGER NOT NULL DEFAULT 0"))),
        ("collab_media_uploads", (("cutout", "INTEGER"), ("analysis", "TEXT"), ("ephemeral", "INTEGER NOT NULL DEFAULT 0"))),
    ):
        columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        for column, definition in additions:
            if column not in columns:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    # One room at a time, in the same transaction as schema creation. Older
    # writers only update the source tables, so rebuild stale metadata too.
    for code, raw, updated in db.execute(
        """SELECT r.code, r.payload, r.updated_at FROM collab_rooms r
           LEFT JOIN collab_room_meta m ON r.code = m.code
           WHERE m.updated_at IS NOT r.updated_at""",
    ):
        room = json.loads(raw)
        _index_room(db, code, room, updated)
    # Menu and fridge writes have independent clocks. A missing row also
    # invalidates the former fridge references, even when the menu is unchanged.
    for code, revision, updated in db.execute("SELECT code, fridge_revision, fridge_updated_at FROM collab_room_meta"):
        fkey = _fridge_key("menu", code)
        row = db.execute(
            "SELECT json_extract(payload, '$.revision'), updated_at FROM collab_fridges WHERE fridge_key = ?",
            (fkey,),
        ).fetchone()
        current, modified = row or (0, None)
        if current == revision and modified == updated:
            continue
        payload_row = db.execute("SELECT payload FROM collab_fridges WHERE fridge_key = ?", (fkey,)).fetchone() if row else None
        payload = payload_row[0] if payload_row else None
        db.execute("UPDATE collab_room_meta SET fridge_revision = ?, fridge_updated_at = ? WHERE code = ?",
                   (current, modified, code))
        _index_photos(db, code, _photo_ids(json.loads(payload)["items"]) if payload else set(), fridge=True)


_REQUIRED_COLLAB_TABLES = frozenset({
    "collab_rooms", "collab_fridges", "collab_account_deletions",
    "collab_room_members", "collab_room_meta", "collab_media_refs",
    "collab_media", "collab_media_temp", "collab_media_owners",
    "collab_media_chunks", "collab_media_uploads", "agent_applied_actions",
    "agent_user_constraints", "agent_conversation_windows",
})


def _collab_schema_ready(db: sqlite3.Connection) -> bool:
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if not _REQUIRED_COLLAB_TABLES.issubset(tables):
        return False
    for table, required_cols in (
        ("collab_room_meta", ("fridge_updated_at",)),
        ("collab_media_chunks", ("remove_bg", "ephemeral", "target_ephemeral", "photo_flow")),
        ("collab_media_uploads", ("cutout", "analysis", "ephemeral")),
    ):
        cols = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
        if not set(required_cols).issubset(cols):
            return False
    # If any room row is out-of-sync with collab_room_meta (legacy writer), still run full sync init.
    stale_meta = db.execute(
        """SELECT 1 FROM collab_rooms r
           LEFT JOIN collab_room_meta m ON r.code = m.code
           WHERE m.updated_at IS NOT r.updated_at LIMIT 1"""
    ).fetchone()
    return stale_meta is None


@contextmanager
def _collab_transaction(db_path: str, *, sync: bool = True) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
        if sync:
            db.execute("PRAGMA synchronous = NORMAL")
        db.execute("PRAGMA temp_store = MEMORY")
        stat = os.stat(db_path)
        key = (os.path.abspath(db_path), stat.st_dev, stat.st_ino)
        version = db.execute("PRAGMA schema_version").fetchone()[0]
        if _SCHEMA_CACHE.get(key) != version:
            with _SCHEMA_LOCK:
                cur_ver = db.execute("PRAGMA schema_version").fetchone()[0]
                if _SCHEMA_CACHE.get(key) != cur_ver:
                    if _collab_schema_ready(db):
                        _SCHEMA_CACHE[key] = cur_ver
                    else:
                        db.execute("PRAGMA journal_mode = WAL").fetchone()
                        with db:
                            db.execute("BEGIN IMMEDIATE")
                            _init_collab_schema(db)
                            cur_ver = db.execute("PRAGMA schema_version").fetchone()[0]
                        if len(_SCHEMA_CACHE) >= 32:
                            _SCHEMA_CACHE.pop(next(iter(_SCHEMA_CACHE)))
                        _SCHEMA_CACHE[key] = cur_ver
        before = db.total_changes
        with db:
            yield db
        if sync and db.total_changes != before:
            schedule_sync(db_path)


def read_room_and_fridge_snapshot(db_path: str, code: str, identity: str) -> Json:
    """Read the public room and its shared stock from one authenticated SQLite snapshot."""
    if not identity:
        raise RoomError("AUTH_REQUIRED", "请打开微信小程序后重试。")
    code = _check_code(code)
    with _collab_transaction(db_path, sync=False) as db:
        db.execute("BEGIN")
        rooms = _Rooms(db, identity)
        room, member = rooms._read_room(code)
        public = rooms._public_room(code, room, rooms._require_member(member))
        fridge = rooms._fridge(_fridge_key("menu", code))
        return {"room": public, "fridge": fridge, "room_revision": public["revision"], "fridge_revision": fridge["revision"]}


def _ensure_agent_idempotency_table(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS agent_applied_actions (
               openid_hash TEXT NOT NULL,
               action_id TEXT NOT NULL,
               scope_key TEXT NOT NULL DEFAULT '',
               response_json TEXT NOT NULL,
               created_at TEXT NOT NULL,
               PRIMARY KEY (openid_hash, action_id)
           )"""
    )
    cols = {row[1] for row in db.execute("PRAGMA table_info(agent_applied_actions)")}
    if "scope_key" not in cols:
        db.execute("ALTER TABLE agent_applied_actions ADD COLUMN scope_key TEXT NOT NULL DEFAULT ''")
    db.execute("CREATE INDEX IF NOT EXISTS idx_agent_applied_actions_created ON agent_applied_actions(created_at)")


def handle_collab_action(
    db_path: str,
    openid: str,
    payload: dict,
    *,
    idempotency: tuple[str, str, str] | None = None,
    response_builder: Callable[[dict], dict] | None = None,
    expected_delete_gen: int | None = None,
    pre_commit_check: Callable[[sqlite3.Connection], None] | None = None,
) -> dict:
    try:
        if not openid:
            raise RoomError("AUTH_REQUIRED", "请打开微信小程序后重试。")
        if not isinstance(payload, dict):
            raise _invalid("无法读取菜单操作。")
        action = payload.get("action")
        writing = action in _WRITE_ACTIONS or (action == "getFridge" and _has_personal_seed(payload)) or idempotency is not None
        with _collab_transaction(db_path) as db:
            db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
            try:
                if expected_delete_gen is not None and _account_delete_gen(db, openid) != expected_delete_gen:
                    raise RoomError("ACCOUNT_DELETED", "账号资料已清理，请刷新后重试。")
                if idempotency is not None:
                    user_hash, action_id, scope_key = idempotency
                    row = db.execute(
                        "SELECT scope_key, response_json FROM agent_applied_actions WHERE openid_hash = ? AND action_id = ?",
                        (user_hash, action_id),
                    ).fetchone()
                    if row is not None:
                        stored_scope = str(row[0] or "")
                        if stored_scope and stored_scope != scope_key:
                            raise RoomError("ACTION_CONFLICT", "该操作编号已被用于其他目标或内容，请重新生成确认卡片。")
                        parsed = json.loads(row[1])
                        if isinstance(parsed, dict):
                            if action in ("getFridge", "updateFridge", "batchFridge", "changeFridge"):
                                _Rooms(db, openid)._resolve_fridge(payload.get("code"), require_edit=action != "getFridge")
                            return {"__idempotent_replay__": {**parsed, "idempotent_replay": True}}
                if pre_commit_check is not None:
                    pre_commit_check(db)
                rooms = _Rooms(db, openid, allow_synonym_removal=idempotency is not None)
                room_result = rooms.handle(payload)
                out: dict[str, Any] = {"room": room_result}
                # The agent and its replay receipt must use the same in-transaction counts.
                if response_builder is not None and action in ("applyPlan", "addBatch"):
                    out.update(changed_dishes=rooms.changed_dishes, removed_dishes=rooms.removed_dishes)
                if action == "updateFridge" or (action == "batchFridge" and response_builder is not None):
                    out.update(added=rooms.changed_items, removed=rooms.removed_names,
                               added_count=len(rooms.changed_items), removed_count=len(rooms.removed_names))
                if idempotency is not None:
                    user_hash, action_id, scope_key = idempotency
                    built = response_builder(out) if response_builder is not None else out
                    compact = {k: v for k, v in built.items() if k not in {"room", "fridge"}}
                    now = datetime.now(timezone(timedelta(hours=8)))
                    cutoff = (now - timedelta(days=14)).isoformat(timespec="seconds")
                    db.execute(
                        """INSERT OR IGNORE INTO agent_applied_actions (openid_hash, action_id, scope_key, response_json, created_at)
                           VALUES (?, ?, ?, ?, ?)""",
                        (user_hash, action_id, scope_key, json.dumps(compact, ensure_ascii=False), now.isoformat(timespec="seconds")),
                    )
                    db.execute(
                        "DELETE FROM agent_applied_actions WHERE rowid IN (SELECT rowid FROM agent_applied_actions WHERE created_at < ? LIMIT 100)",
                        (cutoff,),
                    )
                return out
            except RoomError as error:
                if error.code != "DELETE_PENDING":
                    raise
                return {"room": None, "code": error.code, "error": str(error)}
    except RoomError as error:
        return {"room": None, "code": error.code, "error": str(error)}
    except (sqlite3.Error, json.JSONDecodeError) as error:
        sqlite_code = getattr(error, "sqlite_errorcode", 0)
        if (sqlite_code & 0xFF) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
            return {"room": None, "code": "ROOM_BUSY", "error": "其他成员正在修改菜单，请重试。"}
        _LOG.error("Collaborative menu database operation failed: %s", getattr(error, "sqlite_errorname", type(error).__name__))
        return {"room": None, "code": "ROOM_UNAVAILABLE", "error": "共享菜单暂时不可用，请稍后重试。"}


def _ensure_media_table(db: sqlite3.Connection) -> None:
    db.execute(
        """CREATE TABLE IF NOT EXISTS collab_media (
               media_id TEXT PRIMARY KEY,
               mime TEXT NOT NULL,
               data_base64 TEXT NOT NULL,
               size_bytes INTEGER NOT NULL,
               owner_id TEXT NOT NULL,
               created_at TEXT NOT NULL
           )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS collab_media_temp (
               media_id TEXT PRIMARY KEY,
               mime TEXT NOT NULL,
               data_base64 TEXT NOT NULL,
               size_bytes INTEGER NOT NULL,
               owner_id TEXT NOT NULL,
               expires_at REAL NOT NULL,
               created_at TEXT NOT NULL
           )"""
    )
    db.execute("CREATE INDEX IF NOT EXISTS idx_collab_media_temp_expires ON collab_media_temp (expires_at)")
    db.execute(
        """CREATE TABLE IF NOT EXISTS collab_media_owners (
               media_id TEXT NOT NULL,
               openid TEXT NOT NULL,
               PRIMARY KEY (media_id, openid)
           )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS collab_media_chunks (
               openid TEXT NOT NULL,
               upload_id TEXT NOT NULL,
               chunk_index INTEGER NOT NULL,
               total_chunks INTEGER NOT NULL,
               mime TEXT NOT NULL,
               chunk_data TEXT NOT NULL,
               created_at TEXT NOT NULL,
               remove_bg INTEGER NOT NULL DEFAULT 0,
               ephemeral INTEGER NOT NULL DEFAULT 0,
               target_ephemeral INTEGER,
               photo_flow INTEGER NOT NULL DEFAULT 0,
               PRIMARY KEY (openid, upload_id, chunk_index)
           )"""
    )
    db.execute(
        """CREATE TABLE IF NOT EXISTS collab_media_uploads (
               openid TEXT NOT NULL,
               upload_id TEXT NOT NULL,
               media_id TEXT NOT NULL,
               mime TEXT NOT NULL,
               size_bytes INTEGER NOT NULL,
               created_at TEXT NOT NULL,
               cutout INTEGER,
               analysis TEXT,
               ephemeral INTEGER NOT NULL DEFAULT 0,
               PRIMARY KEY (openid, upload_id)
           )"""
    )


def _matches_image_header(mime: str, data: bytes) -> bool:
    if mime == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    return data.startswith(b"RIFF") and data[8:12] == b"WEBP"


def decode_collab_image(mime: Any, encoded: Any) -> bytes:
    if mime not in _MEDIA_TYPES:
        raise ValueError("请选择 JPEG、PNG 或 WebP 图片。")
    if not isinstance(encoded, str):
        raise ValueError("图片数据必须是有效的 Base64。")
    if len(encoded) > _MAX_MEDIA_BASE64_LENGTH:
        raise ValueError(f"图片大小必须在 1 字节到 {_MAX_MEDIA_BYTES // 1024} KB 之间。")
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise ValueError("图片数据必须是有效的 Base64。") from error
    if not 1 <= len(data) <= _MAX_MEDIA_BYTES:
        raise ValueError(f"图片大小必须在 1 字节到 {_MAX_MEDIA_BYTES // 1024} KB 之间。")
    if not _matches_image_header(mime, data):
        raise ValueError("图片内容与声明的格式不符。")
    return data


def _prepare_media(
    mime: str,
    data: bytes,
    remove_bg: bool | None,
    mode: str | None,
    text: str,
    *,
    db_path: str | None = None,
    openid: str = "",
    validate_original: bool = True,
    ephemeral: bool = False,
    expected_delete_gen: int | None = None,
) -> tuple[str, bytes, bool | None, Json]:
    with openai_agent.image_decode_errors():
        if mode:
            png, cutout, analysis = cutout_and_analyze_photo(
                data, mode=mode, text=text, db_path=db_path, openid=openid,
                allow_cache=not ephemeral, expected_delete_gen=expected_delete_gen,
            )
            if remove_bg is False:
                return mime, data, None, analysis
            return "image/png", png, cutout, analysis
        if remove_bg:
            png, cutout = remove_background_to_png(data)
            return "image/png", png, cutout, {}
    if validate_original:
        openai_agent.validate_image_bytes(data)
    return mime, data, None, {}


def _media_upload_result(media_id: str, mime: str, size: int, cutout: int | None, encoded: str | None) -> Json:
    result = {"media_id": media_id, "ref": f"{_MEDIA_PREFIX}{media_id}", "mime": mime, "size_bytes": size}
    if cutout is not None:
        result["cutout"] = bool(cutout)
        if size <= _MAX_INLINE_CUTOUT_BYTES and encoded is not None:
            result["data_base64"] = encoded
    return result


def _owns_original(db: sqlite3.Connection, openid: str, media_id: str) -> bool:
    # Sharing or re-uploading the sticker does not grant access to the original background.
    return bool(openid and db.execute(
        "SELECT 1 FROM collab_media WHERE media_id = ? AND owner_id = ?", (media_id, openid),
    ).fetchone())


def _save_media(
    db: sqlite3.Connection, openid: str, mime: str, data: bytes, cutout: bool | None, *,
    ephemeral: bool = False, expires_by: float | None = None,
) -> Json:
    size = len(data)
    encoded = base64.b64encode(data).decode("ascii")
    if ephemeral:
        now_ts = time.time()
        expires_at = now_ts + _TEMP_MEDIA_TTL_SECONDS
        if expires_by is not None:
            expires_at = min(expires_at, expires_by)
        media_id = f"mt_{hashlib.sha256(f'{openid}:{now_ts}:{secrets.token_hex(6)}'.encode() + data[:256]).hexdigest()[:20]}"
        db.execute(
            """INSERT INTO collab_media_temp (media_id, mime, data_base64, size_bytes, owner_id, expires_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (media_id, mime, encoded, size, openid, expires_at, datetime.now(timezone.utc).isoformat()),
        )
        db.execute(
            "DELETE FROM collab_media_temp WHERE media_id IN (SELECT media_id FROM collab_media_temp WHERE expires_at < ? LIMIT 50)",
            (now_ts,),
        )
        return _media_upload_result(media_id, mime, size, cutout, encoded)
    media_id = f"m_{hashlib.sha256(data).hexdigest()[:20]}"
    db.execute(
        """INSERT INTO collab_media (media_id, mime, data_base64, size_bytes, owner_id, created_at)
           VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(media_id) DO NOTHING""",
        (media_id, mime, encoded, size, openid, datetime.now(timezone.utc).isoformat()),
    )
    if openid:
        db.execute("INSERT OR IGNORE INTO collab_media_owners (media_id, openid) VALUES (?, ?)", (media_id, openid))
    return _media_upload_result(media_id, mime, size, cutout, encoded)


def _attach_original_source(
    db: sqlite3.Connection, openid: str, saved: Json, original: bytes, *, upload_id: str = "", legacy: bool = False,
    deadline_mono: float | None = None,
) -> None:
    """Bind only the bytes supplied by this uploader, while account deletion is serialized."""
    if not openid or "cutout" not in saved:
        return
    media_id = saved["media_id"]
    if deadline_mono is not None and deadline_mono <= photo_vision.time.monotonic():
        return
    # A legacy retry can switch from a single request to chunks. The sticker
    # hash alone is insufficient: verify the actual owner-bound source bytes.
    single_key = (openid, ":" + media_id)
    receipt = None
    if legacy and upload_id:
        with _SOURCE_RECEIPT_LOCK:
            receipt = _SOURCE_RECEIPTS.get(single_key)
    if media_id.startswith("mt_"):
        row = db.execute(
            "SELECT expires_at FROM collab_media_temp WHERE media_id = ? AND owner_id = ?", (media_id, openid),
        ).fetchone()
        remaining = row[0] - time.time() if row else 0
        if remaining <= 0:
            return
        token, expires = photo_vision.store_original_source(
            media_id, original, openid=openid, ttl_seconds=min(600.0, remaining), deadline_mono=deadline_mono,
        )
    elif receipt and photo_vision.get_original_by_token(receipt[1], openid=openid, media_id=media_id) == original:
        _, token, expires = receipt
    else:
        token, expires = photo_vision.store_original_source(
            media_id, original, openid=openid, ttl_seconds=600.0, deadline_mono=deadline_mono,
        )
    if token:
        saved.update(source_token=token, source_expires_at=expires)
        if upload_id or legacy:
            key = (openid, upload_id) if upload_id else single_key
            with _SOURCE_RECEIPT_LOCK:
                if len(_SOURCE_RECEIPTS) >= 128:
                    _SOURCE_RECEIPTS.pop(next(iter(_SOURCE_RECEIPTS)))
                _SOURCE_RECEIPTS[key] = media_id, token, expires


def _completed_media_upload(db: sqlite3.Connection, upload: tuple[str, str], mode: str | None) -> Json | None:
    row = db.execute(
        """SELECT u.media_id, u.mime, u.size_bytes, u.cutout,
                  CASE WHEN u.cutout IS NOT NULL AND u.size_bytes <= ? THEN COALESCE(m.data_base64, t.data_base64) END, u.analysis,
                  u.ephemeral, t.expires_at
           FROM collab_media_uploads u
           LEFT JOIN collab_media m ON m.media_id = u.media_id
           LEFT JOIN collab_media_temp t ON t.media_id = u.media_id AND t.owner_id = u.openid
           WHERE u.openid = ? AND u.upload_id = ?""",
        (_MAX_INLINE_CUTOUT_BYTES, *upload),
    ).fetchone()
    if row is None:
        return None
    if row[6] and (row[7] is None or row[7] <= time.time()):
        db.execute("DELETE FROM collab_media_uploads WHERE openid = ? AND upload_id = ?", upload)
        return None
    result = _media_upload_result(*row[:5])
    with _SOURCE_RECEIPT_LOCK:
        receipt = _SOURCE_RECEIPTS.get(upload)
    if receipt and receipt[0] == row[0]:
        _, token, expires = receipt
        if photo_vision.get_original_by_token(token, openid=upload[0], media_id=row[0]) is not None:
            result.update(source_token=token, source_expires_at=expires)
    if mode and row[5]:
        analysis = json.loads(row[5])
        if isinstance(analysis, dict) and analysis.get("mode") == mode:
            for key, value in analysis.items():
                if key != "mode":
                    result[key] = value
    return result


def chunk_upload_completes(db_path: str, openid: str, payload: Json) -> bool:
    """Return True if this chunk upload will assemble and run vision, regardless of arrival order."""
    upload_id = payload.get("upload_id")
    total_chunks = payload.get("total_chunks")
    chunk_index = payload.get("chunk_index")
    if (
        not isinstance(upload_id, str)
        or not _UPLOAD_ID_RE.fullmatch(upload_id)
        or type(total_chunks) is not int
        or not 1 <= total_chunks <= 16
        or type(chunk_index) is not int
        or not 0 <= chunk_index < total_chunks
    ):
        return False
    req_vision = bool(payload.get("analyze_mode")) or payload.get("remove_bg") is True or payload.get("photo_flow") == 2
    if total_chunks == 1:
        return req_vision
    try:
        with _collab_transaction(db_path, sync=False) as db:
            row = db.execute(
                """SELECT COUNT(*), MAX(remove_bg), MAX(COALESCE(photo_flow, 0))
                   FROM collab_media_chunks WHERE openid = ? AND upload_id = ? AND chunk_index != ?""",
                (openid, upload_id, chunk_index),
            ).fetchone()
        other = int(row[0] or 0)
        prior_vision = row[1] == 1 or row[2] == 2
        return (other + 1 >= total_chunks) and (req_vision or prior_vision)
    except sqlite3.Error:
        return True


def _assembled_chunks(db: sqlite3.Connection, upload: tuple[str, str]) -> str:
    chunks = db.execute(
        "SELECT chunk_data FROM collab_media_chunks WHERE openid = ? AND upload_id = ? ORDER BY chunk_index", upload,
    )
    return "".join(chunk for (chunk,) in chunks)


def _upload_media_chunk(
    db_path: str,
    openid: str,
    mime: str,
    payload: Json,
    remove_bg: bool | None,
    mode: str | None,
    text: str,
    *,
    ephemeral: bool = False,
    validate_original: bool = True,
    photo_flow: int = 0,
    prepare_guard: Callable[[], AbstractContextManager[None]] | None = None,
    initial_delete_gen: int | None = None,
) -> Json:
    upload_id = payload.get("upload_id")
    if not isinstance(upload_id, str) or not _UPLOAD_ID_RE.fullmatch(upload_id):
        raise ValueError("图片分片上传编号无效。")
    total_chunks = payload.get("total_chunks")
    if type(total_chunks) is not int or not 1 <= total_chunks <= 16:
        raise ValueError("图片分片总数必须在 1 到 16 之间。")
    chunk_index = payload.get("chunk_index")
    if type(chunk_index) is not int or not 0 <= chunk_index < total_chunks:
        raise ValueError("图片分片序号无效。")
    encoded = payload.get("data_base64")
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= 80000 or not _BASE64_CHUNK_RE.fullmatch(encoded):
        raise ValueError("图片分片必须是有效的 Base64，且长度不能超过 80000。")

    upload = (openid, upload_id)
    # Keep cutout, photo_flow=2, ephemeral, and analyze_mode chunks local (no sync trigger).
    # Unset remove_bg (-1) chunks are also scrubbed from COS snapshots by db_sync until completed.
    local_chunks = ephemeral or remove_bg is True or photo_flow == 2 or bool(mode)
    with _collab_transaction(db_path, sync=not local_chunks) as db:
        db.execute("BEGIN IMMEDIATE")
        current_gen = _account_delete_gen(db, openid)
        if initial_delete_gen is not None and current_gen != initial_delete_gen:
            raise RoomError("ACCOUNT_DELETED", "账号资料已清理，本次上传已取消。")
        delete_gen = initial_delete_gen if initial_delete_gen is not None else current_gen
        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(minutes=30)).isoformat()
        completed = _completed_media_upload(db, upload, mode)
        if completed is not None:
            return completed
        existing = db.execute(
            """SELECT total_chunks, mime, MAX(remove_bg), MAX(COALESCE(target_ephemeral, ephemeral)),
                      MAX(ephemeral), MAX(COALESCE(photo_flow, 0))
               FROM collab_media_chunks WHERE openid = ? AND upload_id = ? GROUP BY total_chunks, mime""", upload,
        ).fetchone()
        if existing is not None:
            previous = None if existing[2] == _REMOVE_BG_UNSET else bool(existing[2])
            expected = previous if previous is not None or mode else False
            if (
                existing[:2] != (total_chunks, mime)
                or bool(existing[3]) != bool(ephemeral)
                or (remove_bg is not None and expected is not None and remove_bg != expected)
            ):
                raise ValueError("同一次上传的图片分片总数、格式、抠图和临时标记必须一致。")
            existing_flow = int(existing[5] or 0)
            if existing_flow == 2 and mode is not None:
                raise ValueError("两段式上传第一阶段不支持同时识图。")
            if existing_flow == 2:
                photo_flow = 2
            if remove_bg is None:
                remove_bg = previous
            local_chunks = local_chunks or bool(existing[4])
        if photo_flow == 2:
            remove_bg = True
            mode = None
        db.execute("DELETE FROM collab_media_chunks WHERE created_at < ?", (cutoff,))
        db.execute("DELETE FROM collab_media_uploads WHERE created_at < ?", (cutoff,))
        setting = _REMOVE_BG_UNSET if remove_bg is None else int(remove_bg)
        db.execute(
            """INSERT INTO collab_media_chunks (openid, upload_id, chunk_index, total_chunks, mime, chunk_data, created_at,
                                                remove_bg, ephemeral, target_ephemeral, photo_flow)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(openid, upload_id, chunk_index) DO UPDATE SET chunk_data = excluded.chunk_data,
               remove_bg = excluded.remove_bg, ephemeral = excluded.ephemeral,
               target_ephemeral = excluded.target_ephemeral, photo_flow = MAX(collab_media_chunks.photo_flow, excluded.photo_flow)""",
            (*upload, chunk_index, total_chunks, mime, encoded, now.isoformat(), setting, int(local_chunks), int(ephemeral), photo_flow),
        )
        received = db.execute("SELECT COUNT(*) FROM collab_media_chunks WHERE openid = ? AND upload_id = ?", upload).fetchone()[0]
        if received < total_chunks:
            return {"upload_id": upload_id, "received": received, "total_chunks": total_chunks, "complete": False}

        assembled = _assembled_chunks(db, upload)
    # Run image decoding and background removal outside the SQLite write lock so concurrent menu/fridge edits stay fast.
    def _discard_unchanged_chunks() -> None:
        with _collab_transaction(db_path, sync=not local_chunks) as db:
            db.execute("BEGIN IMMEDIATE")
            if _assembled_chunks(db, upload) == assembled:
                db.execute("DELETE FROM collab_media_chunks WHERE openid = ? AND upload_id = ?", upload)

    try:
        original = decode_collab_image(mime, assembled)
    except ValueError:
        # Bad Base64, size or header cannot be fixed by retrying vision. Never
        # discard a replacement upload that arrived during validation.
        _discard_unchanged_chunks()
        raise
    try:
        if (mode or remove_bg) and prepare_guard is not None:
            with prepare_guard():
                with _collab_transaction(db_path, sync=False) as db:
                    if _account_delete_gen(db, openid) != delete_gen:
                        raise RoomError("ACCOUNT_DELETED", "账号资料已清理，本次上传已取消。")
                mime, data, cutout, analysis = _prepare_media(
                    mime, original, remove_bg, mode, text, db_path=db_path, openid=openid,
                    validate_original=validate_original, ephemeral=ephemeral, expected_delete_gen=delete_gen,
                )
        else:
            mime, data, cutout, analysis = _prepare_media(
                mime, original, remove_bg, mode, text, db_path=db_path, openid=openid,
                validate_original=validate_original, ephemeral=ephemeral, expected_delete_gen=delete_gen,
            )
    except openai_agent.ImageInputError:
        _discard_unchanged_chunks()
        raise
    with _collab_transaction(db_path, sync=not ephemeral) as db:
        db.execute("BEGIN IMMEDIATE")
        if _account_delete_gen(db, openid) != delete_gen:
            raise RoomError("ACCOUNT_DELETED", "账号资料已清理，本次上传已取消。")
        completed = _completed_media_upload(db, upload, mode)
        if completed is not None:
            return completed
        if _assembled_chunks(db, upload) != assembled:
            raise ValueError("图片分片已变更或过期，请重新上传。")
        saved = _save_media(db, openid, mime, data, cutout, ephemeral=ephemeral)
        # Keep the result only on the uploader's expiring receipt, never on the shared media.
        db.execute(
            """INSERT OR IGNORE INTO collab_media_uploads (openid, upload_id, media_id, mime, size_bytes, created_at, cutout, analysis, ephemeral)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*upload, saved["media_id"], mime, saved["size_bytes"], now.isoformat(), cutout, _json({"mode": mode, **analysis}) if analysis else None, int(ephemeral)),
        )
        db.execute("DELETE FROM collab_media_chunks WHERE openid = ? AND upload_id = ?", upload)
        _attach_original_source(db, openid, saved, original, upload_id=upload_id, legacy=photo_flow != 2)
    return {**saved, **analysis}


def upload_collab_media(
    db_path: str, openid: str, payload: dict, *, analyze_mode: str | None = None, analyze_text: str = "",
    validate_original: bool = False,
    prepare_guard: Callable[[], AbstractContextManager[None]] | None = None,
    initial_delete_gen: int | None = None,
) -> dict:
    """HTTP uploads validate raw originals too. Internal storage-only callers retain header validation."""
    if not isinstance(payload, dict):
        raise ValueError("请提供图片上传数据。")
    mime = payload.get("mime")
    remove_bg = payload.get("remove_bg")
    if "remove_bg" in payload and not isinstance(remove_bg, bool):
        raise ValueError("抠图设置必须为布尔值。")
    photo_flow = 0
    if "photo_flow" in payload:
        if type(payload["photo_flow"]) is not int or payload["photo_flow"] != 2:
            raise ValueError("图片上传流程参数无效。")
        if remove_bg is False:
            raise ValueError("两段式上传需要开启抠图。")
        remove_bg = True
        photo_flow = 2
    ephemeral = bool(payload.get("ephemeral") is True)
    if "ephemeral" in payload and not isinstance(payload.get("ephemeral"), bool):
        raise ValueError("临时图片标记必须为布尔值。")
    analyze_mode = payload.get("analyze_mode", analyze_mode)
    analyze_text = payload.get("analyze_text", analyze_text)
    if ("analyze_mode" in payload or analyze_mode is not None) and analyze_mode not in ("fridge", "recipe"):
        raise ValueError("识图模式必须为 fridge 或 recipe。")
    if not isinstance(analyze_text, str):
        raise ValueError("补充说明必须为文字。")
    if photo_flow == 2:
        analyze_mode = None  # Step 1 only renders the sticker. Analysis is a separate request.
    if "upload_id" in payload:
        if mime not in _MEDIA_TYPES:
            raise ValueError("请选择 JPEG、PNG 或 WebP 图片。")
        return _upload_media_chunk(
            db_path, openid, mime, payload, remove_bg, analyze_mode, analyze_text,
            ephemeral=ephemeral, validate_original=validate_original,
            photo_flow=photo_flow, prepare_guard=prepare_guard, initial_delete_gen=initial_delete_gen,
        )
    original = decode_collab_image(mime, payload.get("data_base64"))
    with _collab_transaction(db_path, sync=False) as db:
        current_gen = _account_delete_gen(db, openid)
        if initial_delete_gen is not None and current_gen != initial_delete_gen:
            raise RoomError("ACCOUNT_DELETED", "账号资料已清理，本次上传已取消。")
        delete_gen = initial_delete_gen if initial_delete_gen is not None else current_gen
    mime, data, cutout, analysis = _prepare_media(
        mime, original, remove_bg, analyze_mode, analyze_text,
        db_path=db_path, openid=openid, validate_original=validate_original,
        ephemeral=ephemeral, expected_delete_gen=delete_gen,
    )
    with _collab_transaction(db_path, sync=not ephemeral) as db:
        db.execute("BEGIN IMMEDIATE")
        if _account_delete_gen(db, openid) != delete_gen:
            raise RoomError("ACCOUNT_DELETED", "账号资料已清理，本次上传已取消。")
        saved = _save_media(db, openid, mime, data, cutout, ephemeral=ephemeral)
        _attach_original_source(db, openid, saved, original, legacy=photo_flow != 2)
    return {**saved, **analysis}


def _can_read_user_media(db: sqlite3.Connection, openid: str, owner_id: str, media_id: str) -> bool:
    if not openid or owner_id == openid:
        return True
    if db.execute("SELECT 1 FROM collab_media_owners WHERE media_id = ? AND openid = ?", (media_id, openid)).fetchone():
        return True
    identity = hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest()
    # Use the index to prioritize candidates. Access is granted only by a
    # current membership and an exact photo field in this transaction's snapshot.
    candidates = db.execute(
        """SELECT m.code, r.payload FROM collab_room_members m
           JOIN collab_rooms r ON r.code = m.code
           LEFT JOIN collab_media_refs refs ON refs.code = m.code AND refs.media_id = ?
           WHERE m.identity = ? ORDER BY refs.media_id IS NULL""", (media_id, identity),
    )
    for code, raw in candidates:
        in_room_raw = media_id in raw
        fridge_row = None
        if not in_room_raw:
            fridge_row = db.execute(
                "SELECT payload FROM collab_fridges WHERE fridge_key = ? AND instr(payload, ?) > 0",
                (_fridge_key("menu", code), media_id),
            ).fetchone()
            if fridge_row is None:
                continue
        room = json.loads(raw)
        if room.get("retired") or not any(m.get("identity") == identity for m in room.get("members", [])):
            continue
        if in_room_raw and media_id in _room_photo_ids(room):
            return True
        if fridge_row is None:
            fridge_row = db.execute(
                "SELECT payload FROM collab_fridges WHERE fridge_key = ? AND instr(payload, ?) > 0",
                (_fridge_key("menu", code), media_id),
            ).fetchone()
        if fridge_row and media_id in _photo_ids(json.loads(fridge_row[0]).get("items", [])):
            return True
    return False


def _authorized_media(
    db: sqlite3.Connection, openid: str | None, media_id: str, *, include_data: bool = False,
) -> Json | None:
    """Check access in the caller's transaction. Rechecks need no image blob."""
    if media_id.startswith("ing_"):
        icon = load_ingredient_icon_b64(media_id.removeprefix("ing_"))
        return {"mime": icon[0], "data_base64": icon[1]} if icon else None
    fields = ", mime, data_base64" if include_data else ""
    if media_id.startswith("mt_"):
        row = db.execute(
            f"SELECT owner_id, expires_at{fields} FROM collab_media_temp WHERE media_id = ?", (media_id,),
        ).fetchone()
        if row is None or row[1] <= time.time() or (openid and row[0] != openid):
            return None
    else:
        row = db.execute(
            f"SELECT owner_id, NULL{fields} FROM collab_media WHERE media_id = ?", (media_id,),
        ).fetchone()
        if row is None or (openid and not _can_read_user_media(db, openid, row[0], media_id)):
            return None
    media = {"expires_at": row[1]} if row[1] is not None else {}
    if include_data:
        media.update(mime=row[2], data_base64=row[3])
    return media


def get_collab_media(db_path: str, media_id: str, openid: str | None = None) -> dict | None:
    if not isinstance(media_id, str) or not _MEDIA_ID_PATTERN.fullmatch(media_id):
        return None
    with _collab_transaction(db_path, sync=False) as db:
        db.execute("BEGIN")
        media = _authorized_media(db, openid, media_id, include_data=True)
    if media is None:
        return None
    return {
        "media_id": media_id, "ref": f"{_MEDIA_PREFIX}{media_id}",
        "mime": media["mime"], "data_base64": media["data_base64"],
    }


def analyze_collab_media(
    db_path: str, openid: str, media_id: str, *, mode: str = "fridge", text: str = "", refine_cutout: bool = False,
    source_token: str | None = None, subject_box: list[int] | None = None, cutout_mode: str | None = None,
    refine_fn: Callable[..., tuple[bytes, bool]] | None = None,
    initial_delete_gen: int | None = None,
) -> dict | None:
    """Use fresh authorization snapshots before and after vision, and inside the sticker write."""
    if not openid or not isinstance(media_id, str) or not _MEDIA_ID_PATTERN.fullmatch(media_id):
        return None
    local_only = subject_box is not None or mode == "cutout"
    if local_only:
        subject_box = openai_agent.validate_strict_subject_box(subject_box)
    ephemeral = media_id.startswith("mt_")
    with _collab_transaction(db_path, sync=False) as db:
        db.execute("BEGIN")
        current_gen = _account_delete_gen(db, openid)
        if initial_delete_gen is not None and current_gen != initial_delete_gen:
            raise openai_agent.AccountDeletedError("账号资料已清理，本次请求已取消。")
        delete_gen = initial_delete_gen if initial_delete_gen is not None else current_gen
        source = _authorized_media(db, openid, media_id, include_data=source_token is None and not local_only)
        if source is None:
            return None
        source_expires_at = source.get("expires_at")
        source_deadline_mono: float | None = None
        if source_token is not None:
            found = photo_vision.get_original_by_token_with_deadline(source_token, openid=openid, media_id=media_id)
            data, source_deadline_mono = found if found is not None else (None, None)
        elif not local_only and _owns_original(db, openid, media_id):
            found = photo_vision.get_original_media_with_deadline(media_id, openid=openid)
            data, source_deadline_mono = found if found is not None else (None, None)
        else:
            data = None
    if data is None:
        if local_only or source_token is not None:
            raise OriginalUnavailableError(_ORIGINAL_EXPIRED)
        data = decode_collab_image(source["mime"], source["data_base64"])

    png, cutout = b"", False
    with openai_agent.image_decode_errors():
        if local_only:
            result = {"engine": "local_cutout", "cutout": False}
            box = subject_box
        else:
            result = photo_vision.analyze_food_photo(
                data, mode=mode, text=text, allow_external=False, allow_openai=True,
                db_path=db_path, openid=openid, include_subject_box=refine_cutout, allow_cache=not ephemeral,
                expected_delete_gen=delete_gen,
            )
            detected = result.pop("subject_box", None)
            box = openai_agent._clean_subject_box(detected) if refine_cutout else None
        if box is not None:
            render = refine_fn or photo_vision.refine_cutout_with_box
            render_mode = cutout_mode or (mode if mode in ("fridge", "recipe") else "fridge")
            try:
                png, cutout = render(data, box, mode=render_mode)
            except (RuntimeError, OSError, ValueError) as error:
                if not local_only or isinstance(error, (TimeoutError, openai_agent.AgentBusyError)):
                    raise
                _LOG.warning("Local cutout failed (%s)", type(error).__name__)

    with _collab_transaction(db_path, sync=False) as db:
        db.execute("BEGIN")
        if _account_delete_gen(db, openid) != delete_gen:
            raise openai_agent.AccountDeletedError("账号资料已清理，本次请求已取消。")
        if _authorized_media(db, openid, media_id) is None:
            return None
        if source_token is not None and photo_vision.get_original_by_token_with_deadline(
            source_token, openid=openid, media_id=media_id,
        ) is None:
            raise OriginalUnavailableError(_ORIGINAL_EXPIRED)
    if not cutout:
        return result

    with _collab_transaction(db_path, sync=not ephemeral) as db:
        db.execute("BEGIN IMMEDIATE")
        if _account_delete_gen(db, openid) != delete_gen:
            raise openai_agent.AccountDeletedError("账号资料已清理，本次请求已取消。")
        current = _authorized_media(db, openid, media_id)
        if current is None:
            return None
        effective_deadline: float | None = None
        if source_token is not None:
            live = photo_vision.get_original_by_token_with_deadline(source_token, openid=openid, media_id=media_id)
            if live is None or source_deadline_mono is None:
                raise OriginalUnavailableError(_ORIGINAL_EXPIRED)
            effective_deadline = min(source_deadline_mono, live[1])
            if effective_deadline <= photo_vision.time.monotonic():
                raise OriginalUnavailableError(_ORIGINAL_EXPIRED)
        elif not local_only and not ephemeral and source_deadline_mono is not None:
            live = photo_vision.get_original_media_with_deadline(media_id, openid=openid)
            if live is None or live[0] != data:
                raise OriginalUnavailableError(_ORIGINAL_EXPIRED)
            effective_deadline = min(source_deadline_mono, live[1])
            if effective_deadline <= photo_vision.time.monotonic():
                raise OriginalUnavailableError(_ORIGINAL_EXPIRED)
        if ephemeral:
            source_expires_at = min(source_expires_at, current["expires_at"])
        saved = _save_media(
            db, openid, "image/png", png, True, ephemeral=ephemeral, expires_by=source_expires_at,
        )
        if effective_deadline is not None and effective_deadline <= photo_vision.time.monotonic():
            # Roll back derived sticker if the original expired while saving (token OR legacy cache).
            raise OriginalUnavailableError(_ORIGINAL_EXPIRED)
        if not local_only and source_token is not None and effective_deadline is not None:
            _attach_original_source(db, openid, saved, data, deadline_mono=effective_deadline)
            if "source_token" in saved:
                result.update(source_token=saved["source_token"], source_expires_at=saved["source_expires_at"])
        elif (not local_only and not ephemeral and effective_deadline is not None
              and _owns_original(db, openid, saved["media_id"])):
            photo_vision.cache_original_media(
                saved["media_id"], data, openid=openid, deadline_mono=effective_deadline,
            )
    result.update(
        refined_ref=saved["ref"], refined_media_id=saved["media_id"], refined_mime=saved["mime"], cutout=True,
    )
    if "data_base64" in saved:
        result["refined_data_base64"] = saved["data_base64"]
    return result
