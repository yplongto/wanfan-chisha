from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import re
import secrets
import sqlite3
from collections.abc import Callable
from contextlib import closing
from datetime import date, datetime, timezone
from typing import Any

from app.ingredient_icons import load_ingredient_icon_b64, match_ingredient_media_ref


_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_MAX_DISHES = 50
_MAX_RECIPES = 120
_MAX_MEMBERS = 30
_MAX_FRIDGE_ITEMS = 80
_MAX_MEDIA_BYTES = 320 * 1024
_MAX_MEDIA_BASE64_LENGTH = 4 * ((_MAX_MEDIA_BYTES + 2) // 3)
_MEDIA_PREFIX = "collab-media://"
_MEDIA_ID_PATTERN = re.compile(r"(?:ing_[a-z0-9_]{1,32}|m_[a-f0-9]{16,32})")
_MEDIA_TYPES = ("image/jpeg", "image/png", "image/webp")
_PHASES = ("prep", "active_fry", "parallel_cook", "wait", "marinate")
_JS_WHITESPACE = "\x09\x0a\x0b\x0c\x0d\x20\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"
_DAY_PATTERN = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_WRITE_ACTIONS = (
    "create", "createMenu", "renameMenu", "deleteMenu", "deleteAccount", "join", "changeFridge", "add", "update", "setPinned", "applyPlan", "remove",
    "addRecipe", "updateRecipe", "removeRecipe",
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
    photo = _clean_photo(dish.get("photo"))
    cleaned = {"id": _check_dish_id(dish_id), "title": title, "notes": _clean_text(dish.get("notes"), 1500, "菜品说明")}
    if isinstance(recipe_id, str) and (recipe_id := _slice_text(recipe_id, 64)):
        cleaned["backendRecipeId"] = recipe_id
    if remark:
        cleaned["remark"] = remark
    if photo:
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
        if photo := _clean_photo(item.get("photo")):
            ingredient["photo"] = photo
        stored_date = item.get("storedDate")
        if require_date or (stored_date is not None and stored_date != ""):
            ingredient["storedDate"] = _check_day(stored_date)
        items.append(ingredient)
    return items


def _with_fridge_photo(item: Json) -> Json:
    return {**item, "photo": _clean_photo(item.get("photo")) or match_ingredient_media_ref(item["name"])}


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
        return {"identity": self.identity, "name": name, "id": secrets.token_hex(16)}

    def _read_room(self, code: str) -> tuple[Json, Json | None]:
        room = self._room(code)
        if not room or room.get("retired"):
            raise _room_not_found()
        return room, self._member(room)

    @staticmethod
    def _require_member(member: Json | None) -> Json:
        if member is None:
            raise RoomError("ROOM_FORBIDDEN", "请先使用邀请码加入共享菜单。")
        return member

    @staticmethod
    def _check_owner(room: Json, member: Json | None) -> None:
        if member is None or room["members"][0]["id"] != member["id"]:
            raise RoomError("ROOM_FORBIDDEN", "只有菜单管理员可以执行此操作。")

    @staticmethod
    def _public_members(room: Json) -> list[Json]:
        return [{"id": member["id"], "name": member["name"]} for member in room["members"]]

    def _public_room(self, code: str, room: Json, member: Json) -> Json:
        public = {
            "code": code,
            "name": room["name"],
            "members": self._public_members(room),
            "dishes": _public_dishes(room["dishes"]),
            "recipes": _public_dishes(room.get("recipes", [])),
            "ownerId": room["members"][0]["id"],
            "selfId": member["id"],
            "revision": room["revision"],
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

    def _create(self, event: Json, *, independent: bool) -> Json:
        member = self._new_member(event.get("hostName"))
        name = _clean_text(event.get("name"), 36, "菜单名称", f"{member['name']}的菜单")
        recipes = _clean_menu_dishes(event.get("recipes"), member, recipes=True)
        room = {"name": name, "members": [member], "dishes": [], "recipes": recipes, "revision": 1}
        if not independent and event.get("accountMenu") is True:
            value = event.get("dayMenus")
            if not isinstance(value, dict):
                raise _invalid("无法读取账号菜单。")
            day_menus = {_check_day(day): _clean_menu_dishes(dishes, member) for day, dishes in value.items()}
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
        for _ in range(4):
            code = "".join(secrets.choice(_ALPHABET) for _ in range(8))
            if self._room(code) is None:
                self._save_room(code, room)
                return self._public_room(code, room, member)
        raise RoomError("ROOM_CREATE_FAILED", "暂时无法分配邀请码，请重试。")

    def _list_menus(self) -> list[Json]:
        rows = self.db.execute(
            """SELECT code, payload -> '$.name', json_extract(payload, '$.members[0].identity')
               FROM collab_rooms
               WHERE EXISTS (SELECT 1 FROM json_each(payload, '$.members') AS m WHERE json_extract(m.value, '$.identity') = ?)
               ORDER BY code""",
            (self.identity,),
        )
        return [{"code": code, "name": json.loads(name), "owned": owner == self.identity} for code, name, owner in rows]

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

    def _rename(self, code: str, value: Any) -> Json:
        name = _clean_text(value, 36, "菜单名称")
        if not name:
            raise _invalid("请填写菜单名称。")
        room, member = self._read_room(code)
        member = self._require_member(member)
        self._check_owner(room, member)
        return self._change_room(code, room, member, **({"name": name} if room["name"] != name else {}))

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
                room["dishes"] = [dish for dish in room["dishes"] if dish["authorId"] != member_id]
                room["recipes"] = [recipe for recipe in room.get("recipes", []) if recipe["authorId"] != member_id]
                if room.get("accountMenu"):
                    for day, dishes in room["dayMenus"].items():
                        room["dayMenus"][day] = [dish for dish in dishes if dish["authorId"] != member_id]
                room["revision"] += 1
                self._save_room(code, room)
            if len(entries) < 5:
                self.db.execute("DELETE FROM collab_fridges WHERE fridge_key = ?", (_fridge_key("personal", self.openid),))
                return
        # The cloud function keeps the completed batches when it asks the caller to retry.
        self.db.commit()
        raise RoomError("DELETE_PENDING", "还有共享资料需要清除，请再试一次。")

    def _resolve_fridge(self, raw_code: Any) -> str:
        if raw_code in (None, ""):
            return _fridge_key("personal", self.openid)
        code = _check_code(raw_code)
        _, member = self._read_room(code)
        self._require_member(member)
        return _fridge_key("menu", code)

    def _fridge(self, key: str) -> Json:
        row = self.db.execute("SELECT payload FROM collab_fridges WHERE fridge_key = ?", (key,)).fetchone()
        if row is None:
            return {"items": [], "revision": 0}
        snapshot = json.loads(row[0])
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
        key = self._resolve_fridge(event.get("code"))
        snapshot = self._fridge(key)
        if snapshot["revision"] or not _has_personal_seed(event):
            return snapshot
        items = [_with_fridge_photo(item) for item in _clean_fridge_items(event["seed"], require_date=False)]
        return self._save_fridge(key, list({item["name"]: item for item in items}.values()), 1)

    def _change_fridge(self, event: Json) -> Json:
        adding = "added" in event
        if adding == ("removed" in event):
            raise _invalid("请选择放入或移除食材。")
        added = _clean_fridge_items(event["added"], require_date=True) if adding else []
        removed = "" if adding else _clean_text(event["removed"], 36, "食材名")
        if not added and not removed:
            raise _invalid("请填写要放入或移除的食材。")
        key = self._resolve_fridge(event.get("code"))
        current = self._fridge(key)
        by_name = {item["name"]: item for item in current["items"]}
        for item in added:
            known = by_name.get(item["name"], {})
            stored = known if item["amount"] is None and known.get("amount") else item
            remark = item.get("remark") or known.get("remark")
            photo = item.get("photo") or known.get("photo") or match_ingredient_media_ref(item["name"])
            by_name[item["name"]] = {**stored, "storedDate": item["storedDate"], "photo": photo, **({"remark": remark} if remark else {})}
        if removed:
            by_name.pop(removed, None)
        if len(by_name) > _MAX_FRIDGE_ITEMS:
            raise RoomError("FRIDGE_FULL", "冰箱最多记录 80 种食材，移除一项后再添加。")
        items = list(by_name.values())
        return current if items == current["items"] else self._save_fridge(key, items, current["revision"] + 1)

    def _change_dishes(self, code: str, day: Any, change: DishChange, *, recipes: bool = False) -> Json:
        room, member = self._read_room(code)
        member = self._require_member(member)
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
        dish = _clean_dish(event.get("dish"), generate_id=True)

        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            existing = next((item for item in dishes if item["id"] == dish["id"]), None)
            if existing:
                if existing["authorId"] == member["id"] and _same_dish(existing, dish):
                    return None
                raise RoomError("DISH_EXISTS", "已有相同编号的菜品，请重新添加。")
            _check_menu_size(len(dishes) + 1, recipes=recipes)
            return [*dishes, _new_dish(dish, member)]

        return self._change_dishes(code, event.get("date"), change, recipes=recipes)

    def _update(self, code: str, event: Json, *, recipes: bool = False) -> Json:
        raw = event.get("dish")
        dish = _clean_dish(raw)

        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            existing = next((item for item in dishes if item["id"] == dish["id"]), None)
            if existing is None:
                raise RoomError("DISH_MISSING", "这道菜已被移除，请关闭编辑。")
            for field in ("remark", "backendRecipeId"):
                if field not in raw and existing.get(field):
                    dish[field] = existing[field]
            if _same_dish(existing, dish):
                return None
            _check_version(existing, raw.get("version"))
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
        dish_id = _check_dish_id(event.get("dishId"))
        pinned = event.get("pinned")
        if type(pinned) is not bool:
            raise _invalid("请选择是否置顶。")

        def change(dishes: list[Json], member: Json) -> list[Json] | None:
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
        planned = [{**_clean_dish(dish), "planned": True} for dish in _clean_list(event.get("dishes"), 8, "排菜结果")]
        if not planned or len({dish["id"] for dish in planned}) != len(planned):
            raise _invalid("排菜结果为空或菜品编号重复，请重新排菜。")

        def change(dishes: list[Json], member: Json) -> list[Json] | None:
            kept = [dish for dish in dishes if dish.get("pinned") is True or dish["authorId"] != member["id"] or not dish.get("planned")]
            kept_ids = {dish["id"] for dish in kept}
            names = {dish["title"] for dish in kept}
            by_id = {dish["id"]: dish for dish in dishes}
            for dish in planned:
                if dish["title"] in names:
                    continue
                previous = by_id.get(dish["id"])
                if dish["id"] in kept_ids or (previous is not None and not _same_dish(previous, dish)):
                    raise RoomError("DISH_EXISTS", "菜品编号冲突，请重新排菜。")
                kept.append(previous if previous is not None else _new_dish(dish, member))
                names.add(dish["title"])
            _check_menu_size(len(kept))
            return None if _json(kept) == _json(dishes) else kept

        return self._change_dishes(code, event.get("date"), change)

    def _remove(self, code: str, event: Json, *, recipes: bool = False) -> Json:
        dish_id = _check_dish_id(event.get("dishId"))

        def change(dishes: list[Json], member: Json) -> list[Json] | None:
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

        code = _check_code(event.get("code"))
        match action:
            case "preview":
                return self._preview(code, event.get("date"))
            case "join":
                return self._join(code, event.get("name"))
            case "get":
                room, member = self._read_room(code)
                return self._public_room(code, room, self._require_member(member))
            case "renameMenu":
                return self._rename(code, event.get("name"))
            case "deleteMenu":
                self._delete_menu(code)
                return None
            case "add" | "addRecipe":
                return self._add(code, event, recipes=action == "addRecipe")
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


def handle_collab_action(db_path: str, openid: str, payload: dict) -> dict:
    try:
        if not openid:
            raise RoomError("AUTH_REQUIRED", "请打开微信小程序后重试。")
        if not isinstance(payload, dict):
            raise _invalid("无法读取菜单操作。")
        action = payload.get("action")
        writing = action in _WRITE_ACTIONS or (action == "getFridge" and _has_personal_seed(payload))
        with closing(sqlite3.connect(db_path)) as db, db:
            db.execute("PRAGMA busy_timeout = 5000")
            db.execute("PRAGMA journal_mode = WAL").fetchone()
            db.execute("CREATE TABLE IF NOT EXISTS collab_rooms (code TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS collab_fridges (fridge_key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)")
            db.execute("BEGIN IMMEDIATE" if writing else "BEGIN")
            return {"room": _Rooms(db, openid).handle(payload)}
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
        """CREATE TABLE IF NOT EXISTS collab_media_owners (
               media_id TEXT NOT NULL,
               openid TEXT NOT NULL,
               PRIMARY KEY (media_id, openid)
           )"""
    )


def _matches_image_header(mime: str, data: bytes) -> bool:
    if mime == "image/jpeg":
        return data.startswith(b"\xff\xd8\xff")
    if mime == "image/png":
        return data.startswith(b"\x89PNG\r\n\x1a\n")
    return data.startswith(b"RIFF") and data[8:12] == b"WEBP"


def upload_collab_media(db_path: str, openid: str, payload: dict) -> dict:
    if not isinstance(payload, dict):
        raise ValueError("请提供图片上传数据。")
    mime = payload.get("mime")
    if mime not in _MEDIA_TYPES:
        raise ValueError("请选择 JPEG、PNG 或 WebP 图片。")
    encoded = payload.get("data_base64")
    if not isinstance(encoded, str):
        raise ValueError("图片数据必须是有效的 Base64。")
    if len(encoded) > _MAX_MEDIA_BASE64_LENGTH:
        raise ValueError("图片大小必须在 1 字节到 320 KB 之间。")
    try:
        data = base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise ValueError("图片数据必须是有效的 Base64。") from error
    size = len(data)
    if not 1 <= size <= _MAX_MEDIA_BYTES:
        raise ValueError("图片大小必须在 1 字节到 320 KB 之间。")
    if not _matches_image_header(mime, data):
        raise ValueError("图片内容与声明的格式不符。")

    media_id = f"m_{hashlib.sha256(data).hexdigest()[:20]}"
    with closing(sqlite3.connect(db_path)) as db, db:
        _ensure_media_table(db)
        db.execute(
            """INSERT INTO collab_media (media_id, mime, data_base64, size_bytes, owner_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(media_id) DO NOTHING""",
            (media_id, mime, base64.b64encode(data).decode("ascii"), size, openid, datetime.now(timezone.utc).isoformat()),
        )
        if openid:
            db.execute("INSERT OR IGNORE INTO collab_media_owners (media_id, openid) VALUES (?, ?)", (media_id, openid))
    return {"media_id": media_id, "ref": f"{_MEDIA_PREFIX}{media_id}", "mime": mime, "size_bytes": size}


def _can_read_user_media(db: sqlite3.Connection, openid: str, owner_id: str, media_id: str, ref: str) -> bool:
    if not openid or owner_id == openid:
        return True
    if db.execute("SELECT 1 FROM collab_media_owners WHERE media_id = ? AND openid = ?", (media_id, openid)).fetchone():
        return True
    identity = hashlib.sha256(f"dinner-member:{openid}".encode()).hexdigest()
    has_rooms = db.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'collab_rooms'").fetchone()
    if not has_rooms:
        return False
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
        if ref in raw:
            return True
        member_room_codes.append(code)
    if has_fridges:
        for code in member_room_codes:
            fridge_row = db.execute("SELECT payload FROM collab_fridges WHERE fridge_key = ?", (_fridge_key("room", code),)).fetchone()
            if fridge_row and ref in fridge_row[0]:
                return True
    return False


def get_collab_media(db_path: str, media_id: str, openid: str | None = None) -> dict | None:
    if not isinstance(media_id, str) or not _MEDIA_ID_PATTERN.fullmatch(media_id):
        return None
    ref = f"{_MEDIA_PREFIX}{media_id}"
    if media_id.startswith("ing_"):
        media = load_ingredient_icon_b64(media_id.removeprefix("ing_"))
    else:
        with closing(sqlite3.connect(db_path)) as db:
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
