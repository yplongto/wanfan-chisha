from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import re
import secrets
import sqlite3
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing, contextmanager
from datetime import date, datetime, timedelta, timezone
from typing import Any

from app import openai_agent
from app.db_sync import schedule_sync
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
_MEDIA_TYPES = ("image/jpeg", "image/png", "image/webp")
_PHASES = ("prep", "active_fry", "parallel_cook", "wait", "marinate")
_JS_WHITESPACE = "\x09\x0a\x0b\x0c\x0d\x20\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_DAY_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_WRITE_ACTIONS = (
    "create", "createMenu", "renameMenu", "deleteMenu", "deleteAccount", "join", "changeFridge", "batchFridge",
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
        if re.fullmatch(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)", text):
            return float(int(text, 0))
        if re.fullmatch(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?", text):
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
    step = value if isinstance(value, dict) else {}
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
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value):
        raise _invalid("菜品编号无效，请重新打开菜品。")
    return value


def _clean_photo(value: Any) -> str:
    photo = value.strip(_JS_WHITESPACE) if isinstance(value, str) else ""
    if not photo or len(_utf16(photo)) > 4096:
        return ""
    if photo.startswith(_MEDIA_PREFIX):
        return photo if _MEDIA_ID_PATTERN.fullmatch(photo[len(_MEDIA_PREFIX):]) else ""
    return photo if re.fullmatch(r"(?:cloud://|/assets/|https://)[^\s]+", photo) else ""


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
    if not re.fullmatch(r"[A-HJ-NP-Z2-9]{8}", code):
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
        if item.get("category") == "生活用品":
            ingredient["category"] = "生活用品"
        if item.get("kind") == "生活用品":
            ingredient["kind"] = "生活用品"
        if item.get("status") == "review":
            ingredient["status"] = "review"
        items.append(ingredient)
    return items


def _with_fridge_photo(item: Json) -> Json:
    return {**item, "photo": _clean_photo(item.get("photo")) or match_ingredient_media_ref(item["name"])}


def _merge_fridge_item(known: Json, item: Json, raw: Json) -> Json:
    stored = known if item["amount"] is None and known.get("amount") else item
    remark = item.get("remark") or known.get("remark")
    merged = {
        **stored, "storedDate": item["storedDate"], "photo": item.get("photo", known.get("photo")),
        **({"remark": remark} if remark else {}),
    }
    for field in ("kind", "category"):
        if item.get(field) == "生活用品" or known.get(field) == "生活用品":
            merged[field] = "生活用品"
    # The sanitizer only stores review. An explicit acknowledgement can clear
    # it even when an omitted amount makes us reuse the previous record.
    if raw.get("status") in ("ok", "verified", ""):
        merged.pop("status", None)
    elif item.get("status") == "review" or known.get("status") == "review":
        merged["status"] = "review"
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


class _Rooms:
    def __init__(self, db: sqlite3.Connection, openid: str):
        self.db = db
        self.openid = openid
        self.identity = hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest()
        self.changed_dishes = 0
        self.removed_dishes = 0

    def _room(self, code: str) -> Json | None:
        row = self.db.execute("SELECT payload FROM collab_rooms WHERE code = ?", (code,)).fetchone()
        return json.loads(row[0]) if row else None

    def _save_room(self, code: str, room: Json) -> None:
        self.db.execute(
            """INSERT INTO collab_rooms (code, payload, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(code) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at""",
            (code, _json(room), datetime.now(timezone.utc).isoformat()),
        )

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
        if not self.db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'collab_media'").fetchone():
            return
        readable_refs: set[str] | None = None
        for media_id in media_ids:
            row = self.db.execute("SELECT owner_id FROM collab_media WHERE media_id = ?", (media_id,)).fetchone()
            if row is None:
                continue
            owner_id = row[0]
            if not self.openid or owner_id == self.openid:
                continue
            if self.db.execute("SELECT 1 FROM collab_media_owners WHERE media_id = ? AND openid = ?", (media_id, self.openid)).fetchone():
                continue
            if readable_refs is None:
                readable_refs = _collect_member_readable_refs(self.db, self.openid)
            if f"{_MEDIA_PREFIX}{media_id}" not in readable_refs:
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
            """SELECT room.code, room.payload -> '$.name', member.key = 0,
                      member.key = 0 OR json_type(member.value, '$.canEdit') IS NOT 'false',
                      json_extract(room.payload, '$.accountMenu'), json_extract(room.payload, '$.independent'),
                      json_array_length(room.payload, '$.members')
               FROM collab_rooms AS room
               JOIN json_each(room.payload, '$.members') AS member ON json_extract(member.value, '$.identity') = ?
               ORDER BY room.code""",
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

    def _delete_account(self) -> None:
        for _ in range(8):
            entries = self.db.execute(
                """SELECT code, payload FROM collab_rooms
                   WHERE EXISTS (SELECT 1 FROM json_each(payload, '$.members') AS m WHERE json_extract(m.value, '$.identity') = ?)
                   ORDER BY code LIMIT 5""",
                (self.identity,),
            ).fetchall()
            for code, payload in entries:
                room = json.loads(payload)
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
                tables = {row[0] for row in self.db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                user_hash = hashlib.sha256(f"openai-user:{(self.openid or 'anonymous').strip()}".encode("utf-8")).hexdigest()[:16]
                if "collab_media_temp" in tables:
                    self.db.execute("DELETE FROM collab_media_temp WHERE owner_id = ?", (self.openid,))
                if "collab_media_chunks" in tables:
                    self.db.execute("DELETE FROM collab_media_chunks WHERE openid = ?", (self.openid,))
                if "collab_media_uploads" in tables:
                    self.db.execute("DELETE FROM collab_media_uploads WHERE openid = ?", (self.openid,))
                if "agent_applied_actions" in tables:
                    self.db.execute("DELETE FROM agent_applied_actions WHERE openid_hash = ?", (user_hash,))
                if "openai_response_cache" in tables:
                    cols = {row[1] for row in self.db.execute("PRAGMA table_info(openai_response_cache)")}
                    if "openid_hash" in cols:
                        self.db.execute("DELETE FROM openai_response_cache WHERE openid_hash = ?", (user_hash,))
                return
        # The caller commits the completed batches before asking the user to retry.
        raise RoomError("DELETE_PENDING", "还有共享资料需要清除，请再试一次。")

    def _resolve_fridge(self, raw_code: Any, *, require_edit: bool = False) -> str:
        if raw_code in (None, ""):
            return _fridge_key("personal", self.openid)
        code = _check_code(raw_code)
        room, member = self._read_room(code)
        if require_edit:
            self._require_editor(room, member)
        else:
            self._require_member(member)
        return _fridge_key("menu", code)

    def _fridge(self, key: str, *, known_revision: int | None = None) -> Json:
        row = self.db.execute("SELECT payload FROM collab_fridges WHERE fridge_key = ?", (key,)).fetchone()
        snapshot = json.loads(row[0]) if row else {"items": [], "revision": 0}
        if type(known_revision) is int and known_revision == snapshot["revision"]:
            return {"unchanged": True, "revision": snapshot["revision"]}
        snapshot["items"] = [_with_fridge_photo(item) for item in snapshot["items"]]
        return snapshot

    def _save_fridge(self, key: str, items: list[Json], revision: int) -> Json:
        snapshot = {"items": items, "revision": revision}
        self.db.execute(
            """INSERT INTO collab_fridges (fridge_key, payload, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(fridge_key) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at""",
            (key, _json(snapshot), datetime.now(timezone.utc).isoformat()),
        )
        return snapshot

    def _get_fridge(self, event: Json) -> Json:
        key = self._resolve_fridge(event.get("code"), require_edit=False)
        snapshot = self._fridge(key, known_revision=event.get("knownRevision"))
        if snapshot["revision"] or not _has_personal_seed(event):
            return snapshot
        cleaned_seed = _clean_fridge_items(event["seed"], require_date=False)
        self._authorize_media_refs(cleaned_seed)
        items = [_with_fridge_photo(item) for item in cleaned_seed]
        return self._save_fridge(key, list({item["name"]: item for item in items}.values()), 1)

    def _batch_fridge(self, event: Json) -> Json:
        """Atomically apply combined added + removed names to a fridge inside one transaction."""
        key = self._resolve_fridge(event.get("code"), require_edit=True)
        current = self._fridge(key)
        _check_fridge_revision(current, event)
        raw_added = event.get("added") or []
        raw_removed = event.get("removed") or []
        if not isinstance(raw_added, list) or not isinstance(raw_removed, list):
            raise _invalid("请提供有效的冰箱批量更新参数。")
        added = _clean_fridge_items(raw_added, require_date=True) if raw_added else []
        self._authorize_media_refs(added)
        removed = [_clean_text(name, 36, "食材名") for name in raw_removed[:_MAX_FRIDGE_ITEMS]]
        removed = [name for name in removed if name]
        if not added and not removed:
            raise _invalid("请填写要放入或移除的食材。")
        by_name = {item["name"]: item for item in current["items"]}
        for item, raw in zip(added, raw_added, strict=True):
            by_name[item["name"]] = _merge_fridge_item(by_name.get(item["name"], {}), item, raw)
        for name in removed:
            by_name.pop(name, None)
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
            if items[index].get("status") == "review" and raw_item.get("status") not in ("ok", "verified", ""):
                item["status"] = "review"
            if (items[index].get("kind") == "生活用品" or items[index].get("category") == "生活用品") and not raw_item.get("kind") and not raw_item.get("category"):
                item["kind"] = "生活用品"
                item["category"] = "生活用品"
            existing_photo = items[index]["photo"]
            if "photo" not in raw_item and existing_photo != match_ingredient_media_ref(original_name):
                item["photo"] = existing_photo
            items[index] = _with_fridge_photo(item)
        else:
            adding = "added" in event
            added = _clean_fridge_items(event["added"], require_date=True) if adding else []
            self._authorize_media_refs(added)
            removed = "" if adding else _clean_text(event["removed"], 36, "食材名")
            if not added and not removed:
                raise _invalid("请填写要放入或移除的食材。")
            by_name = {item["name"]: item for item in current["items"]}
            for item, raw in zip(added, event.get("added", []), strict=True):
                by_name[item["name"]] = _merge_fridge_item(by_name.get(item["name"], {}), item, raw)
            if removed:
                by_name.pop(removed, None)
            if len(by_name) > _MAX_FRIDGE_ITEMS:
                raise RoomError("FRIDGE_FULL", "冰箱最多记录 80 种食材，移除一项后再添加。")
            items = list(by_name.values())
        return current if items == current["items"] else self._save_fridge(key, items, current["revision"] + 1)

    def _change_dishes(self, code: str, day: Any, change: DishChange, *, recipes: bool = False) -> Json:
        room, member = self._read_room(code)
        member = self._require_editor(room, member)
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

        return self._change_dishes(code, event.get("date"), change)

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
            case "batchFridge":
                return self._batch_fridge(event)

        code = _check_code(event.get("code"))
        match action:
            case "preview":
                return self._preview(code, event.get("date"))
            case "join":
                return self._join(code, event.get("name"))
            case "get":
                room, member = self._read_room(code, distinguish_deleted=event.get("distinguishDeleted") is True)
                member = self._require_member(member)
                revision = event.get("knownRevision")
                if type(revision) is int and revision == room["revision"]:
                    can_edit = self._member_can_edit(room, member)
                    count = len(room["members"])
                    known_count = event.get("knownMemberCount", count)
                    if type(known_count) is int and known_count == count and event.get("knownCanEdit", can_edit) is can_edit:
                        return {
                            "unchanged": True, "code": code, "revision": revision,
                            "selfId": member["id"], "canEdit": can_edit, "memberCount": count,
                        }
                return self._public_room(code, room, member)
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


@contextmanager
def _ephemeral_media_transaction(db_path: str) -> Iterator[sqlite3.Connection]:
    """Local transaction for short-lived ephemeral vision media that must NOT trigger COS sync."""
    with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
        db.execute("PRAGMA busy_timeout = 5000")
        with db:
            yield db


@contextmanager
def _collab_transaction(db_path: str) -> Iterator[sqlite3.Connection]:
    with closing(sqlite3.connect(db_path)) as db:
        with db:
            yield db
        if db.total_changes:
            schedule_sync(db_path)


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


def handle_collab_action(
    db_path: str,
    openid: str,
    payload: dict,
    *,
    idempotency: tuple[str, str, str] | None = None,
    response_builder: Callable[[dict], dict] | None = None,
) -> dict:
    try:
        if not openid:
            raise RoomError("AUTH_REQUIRED", "请打开微信小程序后重试。")
        if not isinstance(payload, dict):
            raise _invalid("无法读取菜单操作。")
        action = payload.get("action")
        writing = action in _WRITE_ACTIONS or (action == "getFridge" and _has_personal_seed(payload)) or idempotency is not None
        with _collab_transaction(db_path) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.execute("CREATE TABLE IF NOT EXISTS collab_rooms (code TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS collab_fridges (fridge_key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)")
            if idempotency is not None:
                _ensure_agent_idempotency_table(db)
            db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
            try:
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
                            return {"__idempotent_replay__": {**parsed, "idempotent_replay": True}}
                rooms = _Rooms(db, openid)
                room_result = rooms.handle(payload)
                out: dict[str, Any] = {"room": room_result}
                # The agent and its replay receipt must use the same in-transaction counts.
                if response_builder is not None and action in ("applyPlan", "addBatch"):
                    out.update(changed_dishes=rooms.changed_dishes, removed_dishes=rooms.removed_dishes)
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
    encoded: Any,
    remove_bg: bool | None,
    mode: str | None,
    text: str,
    *,
    db_path: str | None = None,
    openid: str = "",
    validate_original: bool = True,
) -> tuple[str, bytes, bool | None, Json]:
    data = decode_collab_image(mime, encoded)
    with openai_agent.image_decode_errors():
        if mode:
            png, cutout, analysis = cutout_and_analyze_photo(data, mode=mode, text=text, db_path=db_path, openid=openid)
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


def _save_media(db: sqlite3.Connection, openid: str, mime: str, data: bytes, cutout: bool | None, *, ephemeral: bool = False) -> Json:
    size = len(data)
    encoded = base64.b64encode(data).decode("ascii")
    if ephemeral:
        now_ts = time.time()
        media_id = f"mt_{hashlib.sha256(f'{openid}:{now_ts}:{secrets.token_hex(6)}'.encode() + data[:256]).hexdigest()[:20]}"
        db.execute(
            """INSERT INTO collab_media_temp (media_id, mime, data_base64, size_bytes, owner_id, expires_at, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (media_id, mime, encoded, size, openid, now_ts + _TEMP_MEDIA_TTL_SECONDS, datetime.now(timezone.utc).isoformat()),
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


def _completed_media_upload(db: sqlite3.Connection, upload: tuple[str, str], mode: str | None) -> Json | None:
    # Both callers hold BEGIN IMMEDIATE, including when upgrading a restored snapshot.
    columns = {column[1] for column in db.execute("PRAGMA table_info(collab_media_uploads)")}
    if "cutout" not in columns:
        db.execute("ALTER TABLE collab_media_uploads ADD COLUMN cutout INTEGER")
    if "analysis" not in columns:
        db.execute("ALTER TABLE collab_media_uploads ADD COLUMN analysis TEXT")
    if "ephemeral" not in columns:
        db.execute("ALTER TABLE collab_media_uploads ADD COLUMN ephemeral INTEGER NOT NULL DEFAULT 0")
    row = db.execute(
        """SELECT u.media_id, u.mime, u.size_bytes, u.cutout,
                  CASE WHEN u.cutout IS NOT NULL AND u.size_bytes <= ? THEN COALESCE(m.data_base64, t.data_base64) END, u.analysis
           FROM collab_media_uploads u
           LEFT JOIN collab_media m ON m.media_id = u.media_id
           LEFT JOIN collab_media_temp t ON t.media_id = u.media_id
           WHERE u.openid = ? AND u.upload_id = ?""",
        (_MAX_INLINE_CUTOUT_BYTES, *upload),
    ).fetchone()
    if row is None:
        return None
    result = _media_upload_result(*row[:5])
    if mode and row[5]:
        analysis = json.loads(row[5])
        if analysis["mode"] == mode:
            result.update(engine=analysis["engine"], ingredients=analysis["ingredients"])
            if "subject" in analysis:
                result["subject"] = analysis["subject"]
            if "tip" in analysis:
                result["tip"] = analysis["tip"]
    return result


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
) -> Json:
    upload_id = payload.get("upload_id")
    if not isinstance(upload_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", upload_id):
        raise ValueError("图片分片上传编号无效。")
    total_chunks = payload.get("total_chunks")
    if type(total_chunks) is not int or not 1 <= total_chunks <= 16:
        raise ValueError("图片分片总数必须在 1 到 16 之间。")
    chunk_index = payload.get("chunk_index")
    if type(chunk_index) is not int or not 0 <= chunk_index < total_chunks:
        raise ValueError("图片分片序号无效。")
    encoded = payload.get("data_base64")
    if not isinstance(encoded, str) or not 1 <= len(encoded) <= 80000 or not re.fullmatch(r"[A-Za-z0-9+/=]+", encoded):
        raise ValueError("图片分片必须是有效的 Base64，且长度不能超过 80000。")

    upload = (openid, upload_id)
    tx_ctx = _ephemeral_media_transaction if ephemeral else _collab_transaction
    with tx_ctx(db_path) as db:
        _ensure_media_table(db)
        db.execute("BEGIN IMMEDIATE")
        # Check and migrate under the same write lock so upgrades can accept concurrent uploads.
        chunk_cols = {column[1] for column in db.execute("PRAGMA table_info(collab_media_chunks)")}
        if "remove_bg" not in chunk_cols:
            db.execute("ALTER TABLE collab_media_chunks ADD COLUMN remove_bg INTEGER NOT NULL DEFAULT 0")
        if "ephemeral" not in chunk_cols:
            db.execute("ALTER TABLE collab_media_chunks ADD COLUMN ephemeral INTEGER NOT NULL DEFAULT 0")
        now = datetime.now(timezone.utc)
        cutoff = (now - timedelta(minutes=30)).isoformat()
        completed = _completed_media_upload(db, upload, mode)
        if completed is not None:
            return completed
        existing = db.execute(
            "SELECT total_chunks, mime, MAX(remove_bg), MAX(ephemeral) FROM collab_media_chunks WHERE openid = ? AND upload_id = ? GROUP BY total_chunks, mime", upload,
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
            if remove_bg is None:
                remove_bg = previous
        db.execute("DELETE FROM collab_media_chunks WHERE created_at < ?", (cutoff,))
        db.execute("DELETE FROM collab_media_uploads WHERE created_at < ?", (cutoff,))
        setting = _REMOVE_BG_UNSET if remove_bg is None else int(remove_bg)
        db.execute(
            """INSERT INTO collab_media_chunks (openid, upload_id, chunk_index, total_chunks, mime, chunk_data, created_at, remove_bg, ephemeral)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(openid, upload_id, chunk_index) DO UPDATE SET chunk_data = excluded.chunk_data, remove_bg = excluded.remove_bg, ephemeral = excluded.ephemeral""",
            (*upload, chunk_index, total_chunks, mime, encoded, now.isoformat(), setting, int(ephemeral)),
        )
        received = db.execute("SELECT COUNT(*) FROM collab_media_chunks WHERE openid = ? AND upload_id = ?", upload).fetchone()[0]
        if received < total_chunks:
            return {"upload_id": upload_id, "received": received, "total_chunks": total_chunks, "complete": False}

        chunks = db.execute(
            "SELECT chunk_data FROM collab_media_chunks WHERE openid = ? AND upload_id = ? ORDER BY chunk_index", upload,
        )
        assembled = "".join(chunk for (chunk,) in chunks)
        db.execute("DELETE FROM collab_media_chunks WHERE openid = ? AND upload_id = ?", upload)
    # Run image decoding and background removal outside the SQLite write lock so concurrent menu/fridge edits stay fast.
    mime, data, cutout, analysis = _prepare_media(
        mime, assembled, remove_bg, mode, text, db_path=db_path, openid=openid, validate_original=validate_original,
    )
    with tx_ctx(db_path) as db:
        _ensure_media_table(db)
        db.execute("BEGIN IMMEDIATE")
        completed = _completed_media_upload(db, upload, mode)
        if completed is not None:
            return completed
        saved = _save_media(db, openid, mime, data, cutout, ephemeral=ephemeral)
        # Keep the result only on the uploader's expiring receipt, never on the shared media.
        db.execute(
            """INSERT OR IGNORE INTO collab_media_uploads (openid, upload_id, media_id, mime, size_bytes, created_at, cutout, analysis, ephemeral)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*upload, saved["media_id"], mime, saved["size_bytes"], now.isoformat(), cutout, _json({"mode": mode, **analysis}) if analysis else None, int(ephemeral)),
        )
        return {**saved, **analysis}


def upload_collab_media(
    db_path: str, openid: str, payload: dict, *, analyze_mode: str | None = None, analyze_text: str = "",
    validate_original: bool = False,
) -> dict:
    """HTTP uploads validate raw originals too. Internal storage-only callers retain header validation."""
    if not isinstance(payload, dict):
        raise ValueError("请提供图片上传数据。")
    mime = payload.get("mime")
    remove_bg = payload.get("remove_bg")
    if "remove_bg" in payload and not isinstance(remove_bg, bool):
        raise ValueError("抠图设置必须为布尔值。")
    ephemeral = bool(payload.get("ephemeral") is True)
    if "ephemeral" in payload and not isinstance(payload.get("ephemeral"), bool):
        raise ValueError("临时图片标记必须为布尔值。")
    analyze_mode = payload.get("analyze_mode", analyze_mode)
    analyze_text = payload.get("analyze_text", analyze_text)
    if ("analyze_mode" in payload or analyze_mode is not None) and analyze_mode not in ("fridge", "recipe"):
        raise ValueError("识图模式必须为 fridge 或 recipe。")
    if not isinstance(analyze_text, str):
        raise ValueError("补充说明必须为文字。")
    if "upload_id" in payload:
        if mime not in _MEDIA_TYPES:
            raise ValueError("请选择 JPEG、PNG 或 WebP 图片。")
        return _upload_media_chunk(
            db_path, openid, mime, payload, remove_bg, analyze_mode, analyze_text,
            ephemeral=ephemeral, validate_original=validate_original,
        )
    mime, data, cutout, analysis = _prepare_media(
        mime, payload.get("data_base64"), remove_bg, analyze_mode, analyze_text,
        db_path=db_path, openid=openid, validate_original=validate_original,
    )
    if ephemeral:
        # Ephemeral uploads are short-lived vision inputs; avoid triggering COS sync on temp media alone.
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            with db:
                _ensure_media_table(db)
                return {**_save_media(db, openid, mime, data, cutout, ephemeral=True), **analysis}
    with _collab_transaction(db_path) as db:
        _ensure_media_table(db)
        return {**_save_media(db, openid, mime, data, cutout), **analysis}


def _collect_member_readable_refs(db: sqlite3.Connection, openid: str) -> set[str]:
    refs: set[str] = set()
    identity = hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest()
    has_rooms = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'collab_rooms'").fetchone()
    if not has_rooms:
        return refs
    has_fridges = bool(db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'collab_fridges'").fetchone())
    room_rows = db.execute("SELECT code, payload FROM collab_rooms WHERE payload LIKE ?", (f"%{identity}%",)).fetchall()
    member_room_codes: list[str] = []
    for code, raw in room_rows:
        try:
            room = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if room.get("retired"):
            continue
        members = room.get("members") if isinstance(room.get("members"), list) else []
        if not any(isinstance(m, dict) and m.get("identity") == identity for m in members):
            continue
        collections = [room.get("dishes"), room.get("recipes")]
        day_menus = room.get("dayMenus")
        if isinstance(day_menus, dict):
            collections.extend(day_menus.values())
        for entries in collections:
            if isinstance(entries, list):
                for item in entries:
                    if isinstance(item, dict) and isinstance(item.get("photo"), str):
                        refs.add(item["photo"])
        member_room_codes.append(code)
    if has_fridges:
        for code in member_room_codes:
            fridge_row = db.execute("SELECT payload FROM collab_fridges WHERE fridge_key = ?", (_fridge_key("menu", code),)).fetchone()
            if not fridge_row:
                continue
            try:
                fridge = json.loads(fridge_row[0])
            except json.JSONDecodeError:
                continue
            items = fridge.get("items") if isinstance(fridge, dict) else None
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict) and isinstance(item.get("photo"), str):
                        refs.add(item["photo"])
    return refs


def _can_read_user_media(db: sqlite3.Connection, openid: str, owner_id: str, media_id: str, ref: str) -> bool:
    if not openid or owner_id == openid:
        return True
    if db.execute("SELECT 1 FROM collab_media_owners WHERE media_id = ? AND openid = ?", (media_id, openid)).fetchone():
        return True
    return ref in _collect_member_readable_refs(db, openid)


def get_collab_media(db_path: str, media_id: str, openid: str | None = None) -> dict | None:
    if not isinstance(media_id, str) or not _MEDIA_ID_PATTERN.fullmatch(media_id):
        return None
    ref = f"{_MEDIA_PREFIX}{media_id}"
    if media_id.startswith("ing_"):
        media = load_ingredient_icon_b64(media_id.removeprefix("ing_"))
    elif media_id.startswith("mt_"):
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            _ensure_media_table(db)
            row = db.execute(
                "SELECT mime, data_base64, owner_id, expires_at FROM collab_media_temp WHERE media_id = ?",
                (media_id,),
            ).fetchone()
            if row is None:
                return None
            mime, data_base64, owner_id, expires_at = row
            if float(expires_at) <= time.time():
                return None
            if openid is not None and openid and owner_id != openid:
                return None
            media = (mime, data_base64)
    else:
        with closing(sqlite3.connect(db_path, timeout=5.0)) as db:
            db.execute("PRAGMA busy_timeout = 5000")
            _ensure_media_table(db)
            row = db.execute("SELECT mime, data_base64, owner_id FROM collab_media WHERE media_id = ?", (media_id,)).fetchone()
            if row is None:
                return None
            mime, data_base64, owner_id = row
            if openid is not None and not _can_read_user_media(db, openid, owner_id, media_id, ref):
                return None
            media = (mime, data_base64)
    if media is None:
        return None
    mime, data_base64 = media
    return {"media_id": media_id, "ref": ref, "mime": mime, "data_base64": data_base64}
