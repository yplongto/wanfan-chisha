from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import json
import logging
import os
import secrets
import sqlite3
import threading
import time
from collections import Counter, defaultdict
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from functools import wraps
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeVar
from unicodedata import category

from anyio import CapacityLimiter, WouldBlock, fail_after, from_thread
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool

from app import dining_agent, openai_agent, photo_vision
from app.collab_rooms import (
    OriginalUnavailableError, RoomError, analyze_collab_media, chunk_upload_completes, decode_collab_image,
    get_collab_media, handle_collab_action, read_account_delete_gen, upload_collab_media,
)
from app.collector import CHINA_CITIES, resolve_location_context, search_location_pois, search_nearby_markets, sync_live_market_prices, sync_open_recipe_sources
from app.db_sync import SHUTDOWN_TIMEOUT, check_handover, flush_sync, get_sync_status, guarded_upgrade, needs_handover, restore_if_needed
from app.engine import (
    SCENE_PRESETS,
    LocatedSwapDishRequest as EngineLocatedSwapDishRequest,
    _copy_recipe_fields,
    _dietary_tags,
    _dish_value,
    _estimate_dish_protein,
    _grocery_stock,
    _load_seed_recipes,
    _matches_dietary_goal,
    _recipe_catalog,
    _scale_recipe,
    _seed_catalog,
    _shopping_prices,
    _social_ratings,
    _source_label,
    _take_fridge_stock,
    best_value_dishes,
    build_city_price_index,
    build_frequent_grocery_items,
    build_price_radar,
    build_recipe_detail,
    build_timeline,
    compare_dish_across_platforms,
    describe_default_menu,
    draw_blind_box,
    find_budget_swaps,
    generate_plan,
    get_all_recipes,
    get_cpi_metadata,
    get_seasonal_highlights,
    merge_grocery,
    optimize_meal_budget,
    rate_recipe,
    scale_recipe,
    swap_dish,
)
from app.llm import LLMOrchestrator
from app.pricing import SHOPPING_PLATFORMS, _unit_info, build_agent_cart_export, parse_receipt_text
from app.schemas import (
    AMapConfigStatus,
    AMapConfigUpdate,
    AgentCartTaskExport,
    AgentCartTaskRequest,
    AIChefAskRequest,
    AIChefAskResponse,
    AIFridgeRecipeRequest,
    AIFridgeRecipeResponse,
    AIInspireRequest,
    AIInspireResponse,
    BatchPriceCalibrationRequest,
    BatchPriceCalibrationResponse,
    BestValueDishesResponse,
    BlindBoxRequest,
    BlindBoxResponse,
    BudgetSwapResponse,
    CityPriceIndexResponse,
    CityProfile,
    CookingLog,
    CookingLogCreate,
    CookingLogSummary,
    DailySavingsPoint,
    DietaryGoal,
    DishCategory,
    DishCompareRequest,
    DishCompareResponse,
    DynamicDataStatus,
    DynamicSyncResponse,
    FavoriteRecipeItem,
    FavoriteUpsertRequest,
    FrequentGroceryResponse,
    FridgeBatchResponse,
    FridgeBatchUpsertRequest,
    FridgeBatchUpsertResponse,
    FridgeItem,
    FridgeItemCreate,
    FridgeItemPatch,
    FridgeScanImageRequest,
    FridgeTextParseRequest,
    GroceryCheckinRequest,
    GroceryListRequest,
    GroceryListResponse,
    LLMConfigStatus,
    LLMConfigUpdate,
    LocationContextResponse,
    LocationPOIItem,
    MealBudgetOptimizeRequest,
    MealBudgetOptimizeResponse,
    MealPlanRequest,
    MealPlanResponse,
    MenuCreateRequest,
    MenuDetail,
    MenuDishAddRequest,
    MenuDishEntry,
    MenuDishSwapRequest,
    MenuDishVoteRequest,
    MenuJoinRequest,
    MenuSummary,
    MenuUpdateRequest,
    NearbyMarketItem,
    OrchestratedTimelineResponse,
    PlannedDish,
    PriceObservation,
    PriceObservationCreate,
    PriceRadarResponse,
    PrivateRecipeCreate,
    ProfileDataClearRequest,
    ProfileDataClearResponse,
    ReceiptParseRequest,
    ReceiptParseResponse,
    Recipe,
    RecipeDetailResponse,
    RecipeNoteImportRequest,
    RecipeNoteImportResponse,
    RecipeSortBy,
    RecommendSourceId,
    RecommendationSource,
    RuntimeMetrics,
    SavedBasketCreate,
    SavedBasketItem,
    SavingsReportResponse,
    ScenePreset,
    SeasonalHighlightsResponse,
    SourceType,
    SwapDishRequest,
    SyncDataRequest,
    TimelineRequest,
    TopCookedDish,
    UserPreferences,
)
from app.photo_vision import analyze_food_photo, preview_recipe
from app.store import (
    MAX_EXCLUSIONS, MAX_FOOD_NAME_LENGTH, CustomRecipePermissionError, FridgeItemValidationError, MenuConflictError, MenuError, MenuNotFoundError,
    MenuPermissionError, MenuSnapshot, MenuValidationError, Store,
)

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
BOOT_TIME = time.monotonic()
_STORE_INIT_LOCK = threading.Lock()
_IDENTITY_REQUIRED_PATHS = (
    "/api/v1/fridge", "/api/v1/favorites", "/api/v1/menus", "/api/v1/recipes/private", "/api/v1/recipes/import-note",
    "/api/v1/preferences", "/api/v1/prices/calibrations", "/api/v1/prices/calibrate", "/api/v1/prices/trends", "/api/v1/prices/receipt-parse",
    "/api/v1/cooking-logs", "/api/v1/logs", "/api/v1/analytics/savings-report", "/api/v1/baskets", "/api/v1/profile/data",
    "/api/v1/grocery/frequent-items", "/api/v1/grocery/checkin-fridge", "/api/v1/ai", "/api/v1/data/sync",
    "/api/v1/collab/room", "/api/v1/collab/media", "/api/v1/collab/analyze-photo", "/api/v1/agent",
)


@asynccontextmanager
async def _lifespan(application: FastAPI) -> AsyncIterator[None]:
    if guarded_upgrade():
        # Let startup fail before readiness if the current database or the
        # independent recovery copy cannot be verified.
        await run_in_threadpool(_load_store, application)
    else:
        try:
            await run_in_threadpool(_load_store, application)
        except (OSError, sqlite3.Error) as error:
            logging.getLogger(__name__).warning("SQLite startup check failed (%s)", type(error).__name__)
    try:
        yield
    finally:
        deadline = time.monotonic() + SHUTDOWN_TIMEOUT
        try:
            await asyncio.wait_for(openai_agent.aclose_http_clients(), timeout=1.0)
        except TimeoutError:
            logging.getLogger(__name__).warning("HTTP client cleanup timed out during shutdown")
        if not await run_in_threadpool(openai_agent.wait_for_bg_releases, timeout=3.0):
            logging.getLogger(__name__).warning("Quota cleanup timed out during shutdown")
        if not await run_in_threadpool(flush_sync, timeout=max(0.0, deadline - time.monotonic())):
            logging.getLogger(__name__).warning("SQLite snapshot flush timed out during shutdown")


app = FastAPI(
    title="晚饭吃啥 (wanfan-chisha) 智能家庭餐饮决策与大模型调度 API",
    version="3.3.0",
    description="兼容微信小程序与极简 Web 端的智能排菜、我的冰箱库存、多菜并行统筹、买菜比价与多号池 LLM 调度服务",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.state.store = None
app.state.llm = None
app.state.affiliate_price_adapter = None
app.state.collector_transport = None
app.state.total_requests = 0
app.state.error_requests = 0
app.state.total_latency_ms = 0.0


def _current_db_path() -> str:
    return os.getenv(
        "DB_PATH",
        str(APP_DIR.parent / "data" / "wanfan_chisha.db"),
    )


def _load_store(application: FastAPI) -> Store:
    target_db = _current_db_path()
    store: Store | None = application.state.store
    if store is not None and store.db_path == target_db:
        return store
    with _STORE_INIT_LOCK:
        store = application.state.store
        if store is None or store.db_path != target_db:
            restore_if_needed(target_db)
            new_store = Store(target_db)
            if store is not None:
                store.close()
            application.state.store = store = new_store
            application.state.llm = None
        return store


def _get_store(request: Request) -> Store:
    return _load_store(request.app)


async def _aget_store(request: Request) -> Store:
    store: Store | None = request.app.state.store
    if store is not None and store.db_path == _current_db_path():
        return store
    return await run_in_threadpool(_load_store, request.app)


def get_runtime(request: Request, *, menu_id: str | None = None) -> tuple[Store, LLMOrchestrator, str]:
    store = _get_store(request)
    if request.app.state.llm is None:
        request.app.state.llm = LLMOrchestrator(store=store)
    openid = request.state.openid
    store.set_recipe_catalog_scope(openid, menu_id if menu_id is not None else request.path_params.get("menu_id"))
    return store, request.app.state.llm, openid


def _auth_required() -> bool:
    return os.getenv("WANFAN_REQUIRE_AUTH", "").strip().casefold() in {"true", "1"}


def _require_admin(request: Request) -> None:
    token = os.getenv("WANFAN_ADMIN_TOKEN", "")
    require_auth = _auth_required()
    authorized = hmac.compare_digest(request.headers.get("X-Admin-Token", "").encode(), token.encode()) if token else not require_auth
    if not authorized:
        raise HTTPException(status_code=403, detail="无权修改全局配置")
    if require_auth and not request.state.openid:
        raise HTTPException(status_code=401, detail="请先登录")


@app.middleware("http")
async def observability_and_identity_middleware(request: Request, call_next):
    t0 = time.perf_counter()
    require_auth = _auth_required()
    raw_openid = request.headers.get("x-wx-openid", "")
    if require_auth and raw_openid:
        gateway_token = os.getenv("WANFAN_TRUSTED_GATEWAY_TOKEN") or os.getenv("WANFAN_GATEWAY_SECRET")
        if gateway_token and not hmac.compare_digest(request.headers.get("X-Gateway-Token", "").encode(), gateway_token.encode()):
            raw_openid = ""
    clean_openid = "".join(char for char in raw_openid if category(char) != "Cc").strip()[:128]
    request.state.openid = clean_openid or ("" if require_auth else "dev_local_openid")
    try:
        path = request.url.path.rstrip("/")
        if require_auth and not clean_openid and request.method != "OPTIONS" and any(
            path == prefix or path.startswith(prefix + "/") for prefix in _IDENTITY_REQUIRED_PATHS
        ):
            response = JSONResponse(status_code=401, content={"detail": "请先登录"})
        elif path.startswith("/api/") and needs_handover() and not await run_in_threadpool(check_handover):
            response = JSONResponse(status_code=503, content={"detail": "云端快照尚未核对，暂时无法读写。"})
        else:
            response = await call_next(request)
    except Exception:
        request.app.state.total_requests += 1
        request.app.state.error_requests += 1
        request.app.state.total_latency_ms += (time.perf_counter() - t0) * 1000.0
        raise

    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    request.app.state.total_requests += 1
    if response.status_code >= 500:
        request.app.state.error_requests += 1
    request.app.state.total_latency_ms += elapsed_ms

    response.headers["X-User-OpenID-Mode"] = "cloudrun" if clean_openid else ("anonymous" if require_auth else "local-dev")
    response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.2f}"
    return response


@app.exception_handler(RequestValidationError)
async def handle_request_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    detail = []
    for error in exc.errors():
        loc = error["loc"]
        # Pydantic includes user-supplied mapping keys in error locations.
        if len(loc) > 2 and loc[0] == "body":
            field = loc[1]
            if field in {"ingredient_substitutions", "recipe_day_map"} or (field == "platform_coupons" and loc[2] not in SHOPPING_PLATFORMS):
                loc = loc[:2]
        detail.append({"loc": loc, "msg": error["msg"], "type": error["type"]})
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(CustomRecipePermissionError)
async def handle_custom_recipe_permission_error(request: Request, exc: CustomRecipePermissionError) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": str(exc)})


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


DISH_ASSETS_DIR = APP_DIR.parents[1] / "miniprogram" / "assets" / "dishes"
_DISH_ASSET_MEDIA_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".webp": "image/webp"}

if DISH_ASSETS_DIR.is_dir() and DISH_ASSETS_DIR.resolve() == DISH_ASSETS_DIR:
    def _dish_asset_path(filename: str) -> Path | None:
        path = DISH_ASSETS_DIR / filename
        if Path(filename).name != filename or "\\" in filename or "\x00" in filename or path.suffix.lower() not in _DISH_ASSET_MEDIA_TYPES:
            return None
        if path.is_symlink() or not path.is_file() or path.resolve().parent != DISH_ASSETS_DIR:
            return None
        return path

    @app.get("/assets/dishes/{filename}", include_in_schema=False)
    def serve_dish_asset(filename: str) -> FileResponse:
        path = _dish_asset_path(filename)
        if path is None:
            raise HTTPException(status_code=404, detail="未找到菜品图片")
        return FileResponse(path, media_type=_DISH_ASSET_MEDIA_TYPES[path.suffix.lower()], headers={"X-Content-Type-Options": "nosniff"})

    @app.get("/api/v1/assets/dishes", tags=["Recipes & Presets"])
    def list_dish_assets(request: Request) -> dict[str, int | str | list[str]]:
        files = sorted(path.name for path in DISH_ASSETS_DIR.iterdir() if _dish_asset_path(path.name) is not None) if DISH_ASSETS_DIR.is_dir() else []
        return {"count": len(files), "base_url": request.scope.get("root_path", "").rstrip("/") + "/assets/dishes/", "files": files}


@app.get("/", include_in_schema=False)
def serve_root():
    index_file = STATIC_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file, headers={"X-App-Version": app.version})
    return JSONResponse({"service": "晚饭吃啥 (wanfan-chisha)", "version": app.version, "health": "/health"})


@app.get("/health", tags=["System"])
def health_check(request: Request) -> dict[str, Any]:
    status = get_sync_status()
    if guarded_upgrade() and not (status["restored"] and status["backup_verified"]):
        raise HTTPException(status_code=503, detail="云端存储校验未通过。")
    try:
        store = _get_store(request)
        store.check_readable()
    except (OSError, sqlite3.Error) as exc:
        raise HTTPException(status_code=503, detail="SQLite 存储暂不可用") from exc
    try:
        recipes_count = len(_recipe_catalog(store))
    except Exception:
        recipes_count = len(_seed_catalog()[1])
    llm_ready = openai_agent.is_configured()
    cfg = openai_agent.load_config() if llm_ready else None
    return {
        "status": "ok",
        "service": "wanfan-chisha-backend",
        "version": app.version,
        "recipes_count": recipes_count,
        "city_count": len(CHINA_CITIES),
        "llm_ready": llm_ready,
        "llm_model": openai_agent.public_model_name(cfg, cfg.model_main) if cfg else "",
        "llm_unlimited": cfg.budget_unlimited if cfg else False,
        "openid": getattr(request.state, "openid", "dev_local_openid"),
        "storage_sync": status,
    }


@app.get("/api/v1/metrics", response_model=RuntimeMetrics, tags=["System"])
def get_metrics(request: Request) -> RuntimeMetrics:
    store, llm, _ = get_runtime(request)
    total_req = max(0, int(request.app.state.total_requests))
    avg_lat = round(request.app.state.total_latency_ms / total_req, 2) if total_req > 0 else 0.0
    return RuntimeMetrics(
        status="healthy",
        uptime_seconds=round(time.monotonic() - BOOT_TIME, 2),
        total_requests=total_req,
        error_requests=int(request.app.state.error_requests),
        avg_latency_ms=avg_lat,
        recipe_count=len(_recipe_catalog(store)),
        cooking_logs_count=store.count_all_cooking_logs(),
        llm_stats=llm.get_stats(),
    )


# ==================== 我的冰箱 (My Fridge) ====================

@app.get("/api/v1/fridge", response_model=list[FridgeItem], tags=["My Fridge"])
def list_fridge(request: Request, menu_id: str | None = Query(default=None)) -> list[FridgeItem]:
    store, _, openid = get_runtime(request)
    return store.list_fridge_items(openid, menu_id=menu_id)


@app.post("/api/v1/fridge", response_model=FridgeItem, tags=["My Fridge"])
def add_fridge_item(item_in: FridgeItemCreate, request: Request, menu_id: str | None = Query(default=None)) -> FridgeItem:
    store, _, openid = get_runtime(request)
    return store.upsert_fridge_item(openid, item_in, menu_id=menu_id)


@app.post("/api/v1/fridge/batch", response_model=FridgeBatchUpsertResponse, tags=["My Fridge"])
def add_fridge_batch(req: FridgeBatchUpsertRequest, request: Request) -> FridgeBatchUpsertResponse:
    store, _, openid = get_runtime(request)
    added, items = store.upsert_fridge_batch(openid, req.items)
    return FridgeBatchUpsertResponse(added_count=len(added), items=items)


@app.patch("/api/v1/fridge/{item_id}", response_model=FridgeItem | None, tags=["My Fridge"])
@app.put("/api/v1/fridge/{item_id}", response_model=FridgeItem | None, include_in_schema=False)
def update_fridge_item(item_id: int, patch: FridgeItemPatch, request: Request, menu_id: str | None = Query(default=None)) -> FridgeItem | None:
    store, _, openid = get_runtime(request)
    return store.patch_fridge_item(openid, item_id, patch, menu_id=menu_id)


@app.delete("/api/v1/fridge/{item_id}", tags=["My Fridge"])
def remove_fridge_item(item_id: int, request: Request, menu_id: str | None = Query(default=None)) -> dict[str, bool]:
    store, _, openid = get_runtime(request)
    deleted = store.delete_fridge_item(openid, item_id, menu_id=menu_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="冰箱中未找到该食材")
    return {"ok": True}


@app.post("/api/v1/fridge/quick-text", response_model=FridgeBatchResponse, tags=["My Fridge"])
def add_fridge_by_text(req: FridgeTextParseRequest, request: Request, menu_id: str | None = Query(default=None)) -> FridgeBatchResponse:
    store, llm, openid = get_runtime(request)
    menu_id = menu_id if menu_id is not None else req.menu_id
    parsed = llm.parse_fridge_text(req.text)
    added, items = store.upsert_fridge_batch(openid, [p.model_copy(update={"nickname": req.nickname}) for p in parsed], menu_id=menu_id)
    return FridgeBatchResponse(
        added=added,
        items=items,
        dispatch_mode="rule_parser",
        message=f"已录入 {len(added)} 项食材" if added else "未能识别出食材名称，请按‘番茄 3颗’格式输入",
    )


def _validated_image_data_uri(image_base64: str | None) -> str | None:
    payload = (image_base64 or "").strip()
    declared_type = None
    if payload[:5].lower() == "data:":
        header, _, payload = payload.partition(",")
        declared_type, suffix, remainder = header[5:].lower().partition(";base64")
        if not suffix or remainder:
            return None
    try:
        image = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None
    if image.startswith(b"\xff\xd8\xff"):
        mime_type = "image/jpeg"
    elif image.startswith(b"\x89PNG\r\n\x1a\n"):
        mime_type = "image/png"
    elif image.startswith((b"GIF87a", b"GIF89a")):
        mime_type = "image/gif"
    elif image.startswith(b"RIFF") and image[8:12] == b"WEBP":
        mime_type = "image/webp"
    else:
        return None
    if declared_type is not None and declared_type != mime_type and (declared_type, mime_type) != ("image/jpg", "image/jpeg"):
        return None
    try:
        openai_agent.validate_image_bytes(image)
    except openai_agent.ImageResolutionError:
        return None
    return f"data:{mime_type};base64,{payload}"


@app.post("/api/v1/fridge/scan-image", response_model=FridgeBatchResponse, tags=["My Fridge"])
def scan_fridge_photo(req: FridgeScanImageRequest, request: Request, menu_id: str | None = Query(default=None)) -> FridgeBatchResponse:
    store, llm, openid = get_runtime(request)
    menu_id = menu_id if menu_id is not None else req.menu_id
    if menu_id is not None:
        store.is_default_menu(menu_id, openid)
    try:
        image = _validated_image_data_uri(req.image_base64)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if image is None:
        return FridgeBatchResponse(added=[], items=[], dispatch_mode="smart_fallback", message="未收到有效图片，请重新拍照或手动录入")
    parsed, msg, mode = llm.scan_fridge_image(image, req.note, db_path=store.db_path, openid=openid)
    if not parsed or mode != "live_llm":
        return FridgeBatchResponse(added=[], items=[], dispatch_mode=mode, message=msg)
    if req.auto_save:
        incoming = [p.model_copy(update={"nickname": req.nickname}) for p in parsed]
        added, items = store.upsert_fridge_batch(openid, incoming, menu_id=menu_id)
    else:
        added, items = [], store.list_fridge_items(openid, menu_id=menu_id)
    return FridgeBatchResponse(
        added=added,
        items=items,
        dispatch_mode=mode,
        message=msg,
    )


# ==================== Presets & Recipes ====================

@app.get("/api/v1/presets", response_model=list[ScenePreset], tags=["Recipes & Presets"])
def list_presets() -> list[ScenePreset]:
    return SCENE_PRESETS


def _recipe_minutes(recipe: Recipe) -> float:
    return sum(step.duration_minutes for step in recipe.steps)


def _recipe_reference_cost(recipe: Recipe) -> float:
    return sum(item.amount * item.ref_price_per_unit for item in recipe.ingredients if not item.is_pantry_staple)


def _recipe_reference_cost_key(recipe: Recipe) -> tuple[bool, float]:
    cost = _recipe_reference_cost(recipe)
    return cost == 0, cost


def _recipe_discovery_dish(recipe: Recipe, *, include_nutrition: bool) -> SimpleNamespace:
    # Supply the engine's scoring inputs at base servings without building checkout quotes.
    dish = SimpleNamespace(
        name=recipe.name, category=recipe.category, catalog_category=recipe.catalog_category, flavor_tags=recipe.flavor_tags,
        servings=recipe.base_servings, total_calories=recipe.calories_per_base_serving * recipe.base_servings,
        total_time_minutes=round(_recipe_minutes(recipe), 1), prep_complexity=recipe.prep_complexity, cook_complexity=recipe.cook_complexity,
        taste_score=recipe.taste_score, source_label=_source_label(recipe), source_url=recipe.source_url, estimated_protein_grams=0.0,
    )
    if include_nutrition:
        dish.ingredients = []
        for item in recipe.ingredients:
            _, unit_factor = _unit_info(item.unit)
            dish.ingredients.append(SimpleNamespace(
                ingredient_id=item.ingredient_id, name=item.name, category=item.category, unit=item.unit,
                scaled_amount=round(item.amount * unit_factor, 1) / unit_factor,
            ))
        dish.estimated_protein_grams = _estimate_dish_protein(dish)
        dish.dietary_tags = _dietary_tags(dish)
    return dish


def _matches_recipe_source(recipe_or_dish: Recipe | SimpleNamespace, source: RecommendSourceId) -> bool:
    # The engine scores every dish for all three communities before adding any open-source provenance.
    ratings = (recipe_or_dish.social_ratings[:3] if isinstance(recipe_or_dish, Recipe) and recipe_or_dish.social_ratings else _social_ratings(recipe_or_dish)[:3])
    best_score = max(rating.score for rating in ratings)
    label = (recipe_or_dish.source_label or "").strip()
    return any(
        rating.source == source and (label.startswith(rating.source_name) or rating.score == best_score >= 85)
        for rating in ratings
    )


def _recipe_matches_dietary_goal(recipe: Recipe, goal: DietaryGoal) -> bool:
    if goal == "high_protein":
        return "高蛋白" in recipe.dietary_tags or recipe.estimated_protein_grams / recipe.base_servings >= 12
    if goal == "solo_quick":
        return round(_recipe_minutes(recipe), 1) <= 18 and recipe.prep_complexity <= 2
    if goal == "low_carb":
        return "控糖低碳" in recipe.dietary_tags
    if goal == "gentle_family":
        return "老少皆宜" in recipe.dietary_tags
    return True


@app.get("/api/v1/recipes", response_model=list[Recipe], tags=["Recipes & Presets"])
def list_recipes(
    request: Request,
    category: DishCategory | None = None,
    lunchbox_only: bool = False,
    q: str | None = None,
    catalog_category: str | None = None,
    limit: int | None = Query(default=None, ge=1, le=500),
    source_type: SourceType | None = None,
    max_minutes: int | None = Query(default=None, ge=1, le=240),
    cuisine: str | None = None,
    sort_by: RecipeSortBy = Query(default="default", description="high_protein 按菜谱基准份量的预估蛋白质克数降序排列"),
    offset: int = Query(default=0, ge=0, le=5000),
    max_cost: float | None = Query(default=None, gt=0, le=500, allow_inf_nan=False),
    dietary_goal: DietaryGoal | None = Query(default=None),
    recommend_source: RecommendSourceId | None = Query(default=None, description="匹配平台来源标签，或该平台预估推荐度为三平台最高（含并列）且至少 85 分"),
) -> list[Recipe]:
    store, _, _ = get_runtime(request)
    recipes = list(_recipe_catalog(store))
    if category is not None:
        recipes = [r for r in recipes if r.category == category]
    if source_type is not None:
        recipes = [r for r in recipes if r.source_type == source_type]
    if catalog_category is not None:
        cat_clean = catalog_category.strip()
        recipes = [r for r in recipes if r.catalog_category == cat_clean]
    if cuisine is not None:
        cuisine_clean = cuisine.strip()
        recipes = [r for r in recipes if r.cuisine == cuisine_clean]
    if lunchbox_only:
        recipes = [r for r in recipes if r.lunchbox_friendly]
    if q:
        kw = q.strip().casefold()
        if kw:
            recipes = [
                r for r in recipes
                if kw in r.name.casefold()
                or any(kw in t.casefold() for t in r.flavor_tags)
                or any(kw in ing.name.casefold() for ing in r.ingredients)
            ]
    if max_minutes is not None:
        recipes = [r for r in recipes if r.steps and _recipe_minutes(r) <= max_minutes]
    if max_cost is not None:
        max_cost = round(max_cost, 2)
        recipes = [r for r in recipes if 0 < (cost := _recipe_reference_cost(r)) and round(cost, 2) <= max_cost]

    goal = dietary_goal or "all"
    sort_by_protein = sort_by == "high_protein"
    if goal != "all" or recommend_source is not None or sort_by_protein:
        # Catalog recipes are pre-rated for the active season; only rate unrated synthetic fixtures.
        rated = [r if r.social_ratings else rate_recipe(r) for r in recipes]
        if goal != "all":
            rated = [r for r in rated if _recipe_matches_dietary_goal(r, goal)]
        if recommend_source is not None:
            rated = [r for r in rated if _matches_recipe_source(r, recommend_source)]
        if sort_by_protein:
            rated.sort(key=lambda recipe: recipe.estimated_protein_grams, reverse=True)
        recipes = rated

    if sort_by == "fastest":
        recipes.sort(key=_recipe_minutes)
    elif sort_by == "tastiest":
        recipes.sort(key=lambda recipe: recipe.taste_score, reverse=True)
    elif sort_by == "cheapest":
        recipes.sort(key=_recipe_reference_cost_key)
    end = offset + limit if limit is not None else None
    results = []
    for recipe in recipes[offset:end]:
        rated_recipe = recipe if recipe.social_ratings else rate_recipe(recipe)
        results.append(rated_recipe.model_copy(update=_copy_recipe_fields(rated_recipe)))
    return results


@app.get("/api/v1/recipes/best-value", response_model=BestValueDishesResponse, tags=["Recipes & Presets"])
def api_best_value_dishes(
    request: Request,
    menu_id: str | None = Query(default=None),
    servings: int = Query(default=2, ge=1, le=8),
    budget_max: float | None = Query(default=None, ge=0, le=5000, allow_inf_nan=False, description="整道菜预计结算金额上限，含基础运费，0 表示无需采购"),
    city: str | None = None,
    district: str | None = None,
    poi_name: str | None = None,
    lat: float | None = Query(default=None, ge=-90.0, le=90.0, allow_inf_nan=False),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0, allow_inf_nan=False),
    source_filter: RecommendationSource | None = Query(default=None, description="社区筛选保留预估推荐度至少 85 分的菜品，开源来源按菜谱出处筛选"),
    limit: int = Query(default=12, ge=1, le=500),
    dietary_goal: DietaryGoal = Query(default="all"),
    seasonal_only: bool = Query(default=False),
) -> BestValueDishesResponse:
    store, _, openid = get_runtime(request, menu_id=menu_id)
    req = GroceryListRequest(recipe_ids=[], menu_id=menu_id, servings=servings, city=city, district=district, poi_name=poi_name, lat=lat, lng=lng)
    return best_value_dishes(
        req, budget_max, source_filter, limit, store, openid, request.app.state.affiliate_price_adapter,
        dietary_goal=dietary_goal, seasonal_only=seasonal_only,
    )


@app.get("/api/v1/seasonal/highlights", response_model=SeasonalHighlightsResponse, tags=["Recipes & Presets"])
def api_seasonal_highlights(
    request: Request,
    menu_id: str | None = Query(default=None),
    month: int | None = Query(default=None, ge=1, le=12),
    servings: int = Query(default=2, ge=1, le=8),
    city: str | None = None,
    district: str | None = None,
    poi_name: str | None = None,
    lat: float | None = Query(default=None, ge=-90.0, le=90.0, allow_inf_nan=False),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0, allow_inf_nan=False),
    limit: int = Query(default=8, ge=1, le=500),
) -> SeasonalHighlightsResponse:
    store, _, openid = get_runtime(request, menu_id=menu_id)
    return get_seasonal_highlights(
        month, servings, city, district, poi_name, lat, lng, limit, store, openid, affiliate_adapter=request.app.state.affiliate_price_adapter,
        menu_id=menu_id,
    )


@app.post("/api/v1/recipes/{recipe_id}/compare", response_model=DishCompareResponse, tags=["Recipes & Presets"])
def api_compare_dish(recipe_id: str, req: DishCompareRequest, request: Request) -> DishCompareResponse:
    store, _, openid = get_runtime(request, menu_id=req.menu_id)
    comparison = compare_dish_across_platforms(
        recipe_id, req, store, openid, request.app.state.affiliate_price_adapter,
    )
    if comparison is None:
        raise HTTPException(status_code=404, detail="未找到该菜谱")
    return comparison


@app.get("/api/v1/recipes/{recipe_id}/budget-swaps", response_model=BudgetSwapResponse, tags=["Recipes & Presets"])
def api_budget_swaps(
    recipe_id: str,
    request: Request,
    servings: int = Query(default=2, ge=1, le=8),
    city: str | None = None,
    district: str | None = None,
    poi_name: str | None = None,
    lat: float | None = Query(default=None, ge=-90.0, le=90.0, allow_inf_nan=False),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0, allow_inf_nan=False),
    menu_id: str | None = None,
    exclude_recipe_ids: str = "",
    limit: int = Query(default=3, ge=1, le=6),
) -> BudgetSwapResponse:
    store, _, openid = get_runtime(request, menu_id=menu_id)
    req = GroceryListRequest(recipe_ids=[], menu_id=menu_id, servings=servings, city=city, district=district, poi_name=poi_name, lat=lat, lng=lng)
    exclusions = {recipe.strip() for recipe in exclude_recipe_ids.split(",") if recipe.strip()}
    response = find_budget_swaps(
        recipe_id, req, store, openid, exclude_recipe_ids=exclusions, limit=limit, affiliate_adapter=request.app.state.affiliate_price_adapter,
    )
    if response is None:
        raise HTTPException(status_code=404, detail="未找到该菜谱")
    return response


@app.post("/api/v1/recipes/private", response_model=Recipe, tags=["Recipes & Presets"])
def create_private_recipe(recipe: PrivateRecipeCreate, request: Request) -> Recipe:
    store, _, openid = get_runtime(request)
    private_recipe = recipe.model_copy(update={"source_type": SourceType.PRIVATE})
    return store.save_custom_recipe(private_recipe, owner_openid=openid)


@app.post("/api/v1/recipes/import-note", response_model=RecipeNoteImportResponse, tags=["Recipes & Presets"])
def api_import_recipe_note(req: RecipeNoteImportRequest, request: Request) -> RecipeNoteImportResponse:
    store, llm, openid = get_runtime(request)
    try:
        return llm.import_recipe_note(req, store, openid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/recipes/private", response_model=list[Recipe], tags=["Recipes & Presets"])
def list_private_recipes(request: Request) -> list[Recipe]:
    store, _, openid = get_runtime(request)
    return store.list_custom_recipes(openid)


@app.delete("/api/v1/recipes/private/{recipe_id}", tags=["Recipes & Presets"])
def delete_private_recipe(recipe_id: str, request: Request) -> dict[str, bool]:
    store, _, openid = get_runtime(request)
    if not store.delete_custom_recipe(recipe_id, openid):
        raise HTTPException(status_code=404, detail="未找到该私房菜谱")
    return {"ok": True}


@app.get("/api/v1/recipes/{recipe_id}", response_model=RecipeDetailResponse, tags=["Recipes & Presets"])
def api_recipe_detail(
    recipe_id: str,
    request: Request,
    servings: int = Query(default=2, ge=1, le=8),
    city: str | None = None,
    menu_id: str | None = None,
) -> RecipeDetailResponse:
    store, _, openid = get_runtime(request, menu_id=menu_id)
    detail = build_recipe_detail(recipe_id, servings, city, menu_id, openid, store)
    if detail is None:
        raise HTTPException(status_code=404, detail="未找到该菜谱")
    return detail


# ==================== Favorites ====================

def _favorite_items(
    store: Store, openid: str, favorites: list[tuple[sqlite3.Row, Recipe]], city: str | None = None,
) -> list[FavoriteRecipeItem]:
    if not favorites:
        return []
    req = GroceryListRequest(recipe_ids=[], city=city, pantry_ingredients=[])
    with store.read_cache_snapshot():
        fridge, pantry = _grocery_stock(req, store, openid)
        prices = _shopping_prices(req, store, openid)
        cooked_counts = store.get_cooked_recipe_counts(openid)

    items = []
    for favorite, recipe in favorites:
        dish = _scale_recipe(recipe, req.servings, prices.city_factor, price_overrides=prices.overrides)
        remaining_stock = {item.id: item.amount for item in fridge}
        stocked = [_take_fridge_stock(ingredient, fridge, remaining_stock, pantry)[0] for ingredient in dish.ingredients]
        value, _ = _dish_value(dish, stocked, prices, include_next_day=True)
        items.append(FavoriteRecipeItem(
            **dict(favorite), name=recipe.name, cuisine=recipe.cuisine, catalog_category=dish.catalog_category,
            total_minutes=round(dish.total_time_minutes), cooked_count=cooked_counts.get(recipe.id, 0),
            estimated_dish_cost=value.cheapest_dish_cost or 0.0, cheapest_platform_name=value.cheapest_platform_name,
        ))
    return items


@app.get("/api/v1/favorites", response_model=list[FavoriteRecipeItem], tags=["Favorites"])
def list_favorites(request: Request, city: str | None = None, signature_only: bool = False) -> list[FavoriteRecipeItem]:
    store, _, openid = get_runtime(request)
    rows = [row for row in store.list_favorites(openid) if not signature_only or row["is_signature"]]
    if not rows:
        return []
    recipes = {recipe.id: recipe for recipe in _recipe_catalog(store)}
    favorites = [(row, recipes[row["recipe_id"]]) for row in rows if row["recipe_id"] in recipes]
    return _favorite_items(store, openid, favorites, city)


@app.post("/api/v1/favorites/{recipe_id}", response_model=FavoriteRecipeItem, tags=["Favorites"])
def upsert_favorite(recipe_id: str, req: FavoriteUpsertRequest, request: Request) -> FavoriteRecipeItem:
    store, _, openid = get_runtime(request)
    # Serialize visibility checks and writes with private recipe deletion.
    with store._menu_transaction():
        recipe = next((recipe for recipe in _recipe_catalog(store) if recipe.id == recipe_id), None)
        if recipe is None:
            raise HTTPException(status_code=404, detail="未找到该菜谱")
        favorite = store.upsert_favorite(openid, recipe_id, req.is_signature, req.note)
    return _favorite_items(store, openid, [(favorite, recipe)])[0]


@app.delete("/api/v1/favorites/{recipe_id}", tags=["Favorites"])
def delete_favorite(recipe_id: str, request: Request) -> dict[str, bool]:
    store, _, openid = get_runtime(request)
    if not store.delete_favorite(openid, recipe_id):
        raise HTTPException(status_code=404, detail="未找到该收藏")
    return {"ok": True}


# ==================== Preferences & Location ====================

@app.get("/api/v1/preferences", response_model=UserPreferences, tags=["Preferences"])
def get_user_preferences(request: Request) -> UserPreferences:
    store, _, openid = get_runtime(request)
    return store.get_preferences(openid)


def _validate_food_lists(req: MealPlanRequest | UserPreferences | EngineLocatedSwapDishRequest) -> None:
    if len(req.excluded_ingredients) > MAX_EXCLUSIONS or len(req.pantry_ingredients) > 256:
        raise HTTPException(status_code=422, detail=f"忌口最多 {MAX_EXCLUSIONS} 项，冰箱食材最多 256 项。")
    if any(len(name) > MAX_FOOD_NAME_LENGTH for items in (req.excluded_ingredients, req.pantry_ingredients) for name in items):
        raise HTTPException(status_code=422, detail=f"每项食材或忌口最多 {MAX_FOOD_NAME_LENGTH} 个字符。")


@app.put("/api/v1/preferences", response_model=UserPreferences, tags=["Preferences"])
def update_user_preferences(prefs: UserPreferences, request: Request) -> UserPreferences:
    _validate_food_lists(prefs)
    store, _, openid = get_runtime(request)
    return store.save_preferences(openid, prefs)


@app.delete("/api/v1/profile/data", response_model=ProfileDataClearResponse, tags=["Profile"])
@app.post("/api/v1/profile/data/clear", response_model=ProfileDataClearResponse, tags=["Profile"])
def clear_profile_data(request: Request, req: ProfileDataClearRequest | None = None) -> ProfileDataClearResponse:
    if req is None or not req.confirm:
        raise HTTPException(status_code=400, detail="请确认后再执行清除操作")
    store, _, openid = get_runtime(request)
    counts = store.clear_user_data(openid)
    # Omit empty optional counts from the legacy response shape.
    if counts["preferences"] == 0:
        del counts["preferences"]
    if request.method == "DELETE" and counts["favorites"] == 0:
        del counts["favorites"]
    return ProfileDataClearResponse(deleted_counts=counts)


@app.get("/api/v1/location/cities", response_model=list[CityProfile], tags=["Preferences"])
def list_location_cities() -> list[CityProfile]:
    return list(CHINA_CITIES.values())


@app.get("/api/v1/location/search-poi", response_model=list[LocationPOIItem], tags=["Preferences"])
def search_location_poi(request: Request, keywords: str = Query(..., min_length=1, max_length=80), city: str | None = None) -> list[LocationPOIItem]:
    store, _, _ = get_runtime(request)
    return search_location_pois(keywords, city=city, store=store, transport=request.app.state.collector_transport)


@app.get("/api/v1/location/nearby-markets", response_model=list[NearbyMarketItem], tags=["Preferences"])
def list_nearby_markets(
    request: Request,
    lat: float | None = Query(default=None, ge=-90.0, le=90.0, allow_inf_nan=False),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0, allow_inf_nan=False),
    city: str | None = None,
    district: str | None = None,
    radius: int = Query(default=3000, ge=500, le=10000),
) -> list[NearbyMarketItem]:
    store, _, _ = get_runtime(request)
    return search_nearby_markets(lat, lng, city, district, radius, store=store, transport=request.app.state.collector_transport)


@app.get("/api/v1/location/amap-config", response_model=AMapConfigStatus, tags=["Preferences"])
def get_amap_config(request: Request) -> AMapConfigStatus:
    store, _, _ = get_runtime(request)
    key = store.get_amap_api_key()
    if not key:
        return AMapConfigStatus(has_api_key=False)
    masked = f"{key[:4]}****{key[-4:]}" if len(key) > 8 else "****"
    return AMapConfigStatus(has_api_key=True, masked_key=masked, provider_mode="amap_official")


@app.put("/api/v1/location/amap-config", response_model=AMapConfigStatus, tags=["Preferences"], dependencies=[Depends(_require_admin)])
def update_amap_config(req: AMapConfigUpdate, request: Request) -> AMapConfigStatus:
    store, _, _ = get_runtime(request)
    store.set_amap_api_key(req.api_key)
    return get_amap_config(request)


@app.get("/api/v1/location/factor", response_model=LocationContextResponse, tags=["Preferences"])
@app.get("/api/v1/location/price-factor", response_model=LocationContextResponse, include_in_schema=False)
def get_location_factor(
    request: Request,
    lat: float | None = Query(default=None, ge=-90.0, le=90.0, allow_inf_nan=False),
    lng: float | None = Query(default=None, ge=-180.0, le=180.0, allow_inf_nan=False),
    city: str | None = Query(default=None),
    live: bool = Query(default=True),
    poi_name: str | None = None,
    district: str | None = None,
) -> LocationContextResponse:
    store, _, _ = get_runtime(request)
    city_label = (city or "").strip()
    public_city = city_label.casefold() in CHINA_CITIES or any(
        city_label in (profile.name, f"{profile.name}市") for profile in CHINA_CITIES.values()
    )
    if public_city and lat is None and lng is None and not (poi_name or district):
        # Known city-center weather remains available to all users.
        store.set_recipe_catalog_scope("")
    return resolve_location_context(
        lat=lat, lng=lng, city=city, store=store, live_network=live, transport=request.app.state.collector_transport, poi_name=poi_name, district=district,
    )


@app.get("/api/v1/location/city-price-index", response_model=CityPriceIndexResponse, tags=["Preferences"])
def get_city_price_index(
    request: Request,
    city: str | None = None,
    district: str | None = None,
    poi_name: str | None = None,
    lat: float | None = Query(default=None, ge=-90, le=90, allow_inf_nan=False),
    lng: float | None = Query(default=None, ge=-180, le=180, allow_inf_nan=False),
) -> CityPriceIndexResponse:
    store, _, openid = get_runtime(request)
    return build_city_price_index(city, district, poi_name, lat, lng, openid, store)


def _dynamic_data_status(store: Store) -> DynamicDataStatus:
    recipes = _recipe_catalog(store)
    cpi, period = get_cpi_metadata(store)
    source_counts = store.count_synced_recipes_by_source()
    return DynamicDataStatus(
        total_recipes=len(recipes), seed_recipes=len(_seed_catalog()[1]), synced_oss_recipes=sum(source_counts.values()),
        private_recipes=len(store.list_custom_recipes()), category_counts=dict(Counter(recipe.catalog_category for recipe in recipes)),
        source_counts=source_counts,
        last_recipe_sync_at=store.last_recipe_sync_time(), market_benchmarks=store.list_market_snapshots(), cpi_yoy_pct=cpi,
        cpi_period=period, last_market_sync_at=store.last_market_sync_time(),
    )


@app.get("/api/v1/data/status", response_model=DynamicDataStatus, tags=["Dynamic Data"])
def get_dynamic_data_status(request: Request) -> DynamicDataStatus:
    store, _, _ = get_runtime(request)
    return _dynamic_data_status(store)


@app.post("/api/v1/data/sync", response_model=DynamicSyncResponse, tags=["Dynamic Data"])
def sync_dynamic_data(req: SyncDataRequest, request: Request) -> DynamicSyncResponse:
    store, _, _ = get_runtime(request)
    transport = request.app.state.collector_transport
    synced = sync_open_recipe_sources(
        store, max_recipes=req.max_recipes, categories=req.categories, sources=req.sources, transport=transport,
    ) if req.sync_recipes else 0
    market = sync_live_market_prices(store, transport=transport)[0] if req.sync_market else 0
    status = _dynamic_data_status(store)
    return DynamicSyncResponse(
        synced_recipes_added_or_updated=synced, total_recipes=status.total_recipes, market_items_updated=market,
        message=f"已更新 {synced} 道开源菜谱和 {market} 项行情数据。", status=status,
    )


# ==================== Meal Planning, Timeline & Grocery ====================

@app.post("/api/v1/plans/generate", response_model=MealPlanResponse, tags=["Core Engine"])
@app.post("/api/v1/meal-plans/generate", response_model=MealPlanResponse, include_in_schema=False)
def api_generate_plan(req: MealPlanRequest, request: Request) -> MealPlanResponse:
    _validate_food_lists(req)
    store, _, openid = get_runtime(request, menu_id=req.menu_id)
    return generate_plan(req, store, openid=openid)


@app.post("/api/v1/plans/blind-box", response_model=BlindBoxResponse, tags=["Core Engine"])
def api_draw_blind_box(req: BlindBoxRequest, request: Request) -> BlindBoxResponse:
    store, _, openid = get_runtime(request, menu_id=req.menu_id)
    return draw_blind_box(req, store, openid=openid, affiliate_adapter=request.app.state.affiliate_price_adapter)


@app.post("/api/v1/plans/optimize-budget", response_model=MealBudgetOptimizeResponse, tags=["Core Engine"])
def api_optimize_meal_budget(req: MealBudgetOptimizeRequest, request: Request) -> MealBudgetOptimizeResponse:
    store, _, openid = get_runtime(request, menu_id=req.menu_id)
    return optimize_meal_budget(req, openid, store, affiliate_adapter=request.app.state.affiliate_price_adapter)


class LocatedSwapDishRequest(EngineLocatedSwapDishRequest):
    lat: float | None = Field(default=None, ge=-90.0, le=90.0, allow_inf_nan=False)
    lng: float | None = Field(default=None, ge=-180.0, le=180.0, allow_inf_nan=False)


@app.post("/api/v1/plans/swap", response_model=PlannedDish, tags=["Core Engine"])
@app.post("/api/v1/meal-plans/swap", response_model=PlannedDish, include_in_schema=False)
def api_swap_dish(req: LocatedSwapDishRequest, request: Request) -> PlannedDish:
    _validate_food_lists(req)
    store, _, openid = get_runtime(request, menu_id=req.menu_id)
    return swap_dish(req, store, openid=openid)


@app.post("/api/v1/timeline", response_model=OrchestratedTimelineResponse, tags=["Core Engine"])
@app.post("/api/v1/cooking/timeline", response_model=OrchestratedTimelineResponse, include_in_schema=False)
def api_build_timeline(req: TimelineRequest, request: Request) -> OrchestratedTimelineResponse:
    store, _, openid = get_runtime(request, menu_id=req.menu_id)
    if req.menu_id is not None:
        store.is_default_menu(req.menu_id, openid)
    return build_timeline(req, store)


@app.post("/api/v1/grocery", response_model=GroceryListResponse, tags=["Core Engine"])
@app.post("/api/v1/grocery/list", response_model=GroceryListResponse, include_in_schema=False)
@app.post("/api/v1/grocery-list/merge", response_model=GroceryListResponse, include_in_schema=False)
def api_merge_grocery(req: GroceryListRequest, request: Request) -> GroceryListResponse:
    store, _, openid = get_runtime(request, menu_id=req.menu_id)
    return merge_grocery(req, store, openid=openid, affiliate_adapter=request.app.state.affiliate_price_adapter)


@app.get("/api/v1/grocery/frequent-items", response_model=FrequentGroceryResponse, tags=["Core Engine"])
def api_frequent_grocery_items(
    request: Request,
    city: str | None = None,
    menu_id: str | None = None,
    limit: int = Query(default=12, ge=1, le=24),
) -> FrequentGroceryResponse:
    store, _, openid = get_runtime(request, menu_id=menu_id)
    return build_frequent_grocery_items(city, menu_id, openid, store, limit)


@app.post("/api/v1/grocery/checkin-fridge", response_model=FridgeBatchResponse, tags=["Core Engine"])
def api_grocery_checkin_fridge(req: GroceryCheckinRequest, request: Request) -> FridgeBatchResponse:
    store, _, openid = get_runtime(request)
    purchases = [FridgeItemCreate(**item.model_dump(), nickname=req.nickname) for item in req.items]
    added, items = store.upsert_fridge_batch(openid, purchases, menu_id=req.menu_id)
    destination = "菜单共享冰箱" if req.menu_id else "我的冰箱"
    return FridgeBatchResponse(added=added, items=items, message=f"已将 {len(added)} 项已购食材放入{destination}")


@app.post("/api/v1/grocery/export-agent-task", response_model=AgentCartTaskExport, tags=["Core Engine"])
def api_export_agent_task(req: AgentCartTaskRequest, request: Request) -> AgentCartTaskExport:
    quote_req = req.model_copy(update={"include_next_day": True}) if SHOPPING_PLATFORMS[req.target_platform].fulfillment_mode == "next_day_pickup" else req
    grocery = api_merge_grocery(quote_req, request)
    return build_agent_cart_export(req, grocery)


# ==================== Collaborative Menus ====================

menu_router = APIRouter(prefix="/api/v1/menus", tags=["Collaborative Menus"])

_MENU_ERROR_STATUS = {
    MenuNotFoundError: 404,
    MenuPermissionError: 403,
    MenuValidationError: 400,
    FridgeItemValidationError: 422,
    MenuConflictError: 409,
}


@app.exception_handler(MenuError)
async def handle_menu_error(request: Request, exc: MenuError) -> JSONResponse:
    return JSONResponse(status_code=_MENU_ERROR_STATUS[type(exc)], content={"detail": str(exc)})


def _menu_recipe_catalog(store: Store) -> dict[str, Recipe]:
    return {recipe.id: recipe for recipe in _recipe_catalog(store)}


def _menu_detail(store: Store, openid: str, snapshot: MenuSnapshot, recipes: dict[str, Recipe] | None = None) -> MenuDetail:
    detail = MenuDetail(**snapshot.summary.model_dump(), members=snapshot.members, activities=snapshot.activities)
    detail.fridge_items = store.list_fridge_items(openid, menu_id=detail.id)
    detail.fridge_item_count = len(detail.fridge_items)
    if not snapshot.dishes:
        return detail

    store.set_recipe_catalog_scope(openid, detail.id)
    if recipes is None or any(entry["recipe_id"] not in recipes for entry in snapshot.dishes):
        recipes = _menu_recipe_catalog(store)
    servings = detail.servings
    entries = [entry for entry in snapshot.dishes if entry["recipe_id"] in recipes]
    selected = [recipes[entry["recipe_id"]] for entry in entries]
    dishes = describe_default_menu(selected, servings, store, openid, list(recipes.values()), menu_id=detail.id, fridge_items=detail.fridge_items)
    detail.dishes = [MenuDishEntry(**entry, dish=dish) for entry, dish in zip(entries, dishes)]
    detail.dish_count = len(detail.dishes)

    # Menu snapshots can contain more dishes than a client may submit to the timeline endpoint.
    timeline_request = TimelineRequest.model_construct(recipe_ids=[entry.recipe_id for entry in detail.dishes], servings=servings)
    timeline = build_timeline(timeline_request, store)
    detail.total_estimated_cost = round(sum(entry.dish.estimated_dish_cost for entry in detail.dishes), 2)
    detail.cost_per_person = round(detail.total_estimated_cost / servings, 2)
    detail.total_calories = sum(entry.dish.total_calories for entry in detail.dishes)
    detail.calories_per_person = round(detail.total_calories / servings)
    detail.serial_time_minutes = timeline.serial_total_minutes
    detail.orchestrated_time_minutes = timeline.orchestrated_total_minutes
    detail.fridge_hits = list(dict.fromkeys(item for entry in detail.dishes for item in entry.dish.fridge_matched_items))
    return detail


@menu_router.get("", response_model=list[MenuSummary])
def list_menus(request: Request) -> list[MenuSummary]:
    store, _, openid = get_runtime(request)
    menus = store.list_user_menus(openid)
    if menus and menus[0].is_default and menus[0].my_role == "owner":
        return menus
    plan = generate_plan(MealPlanRequest(), store, openid=openid)
    default_menu = MenuCreateRequest(
        title="我的默认菜单", servings=plan.servings, recipe_ids=[dish.recipe_id for dish in plan.days[0].dishes],
    )
    store.ensure_default_menu(openid, default_menu, _menu_recipe_catalog(store))
    return store.list_user_menus(openid)


@menu_router.post("", response_model=MenuDetail)
def create_menu(req: MenuCreateRequest, request: Request) -> MenuDetail:
    store, _, openid = get_runtime(request)
    recipes = _menu_recipe_catalog(store)
    return _menu_detail(store, openid, store.create_menu(openid, req, recipes), recipes)


@menu_router.post("/join", response_model=MenuDetail)
def join_menu(req: MenuJoinRequest, request: Request) -> MenuDetail:
    store, _, openid = get_runtime(request)
    return _menu_detail(store, openid, store.join_menu(openid, req))


@menu_router.get("/{menu_id}", response_model=MenuDetail)
def get_menu(menu_id: str, request: Request) -> MenuDetail:
    store, _, openid = get_runtime(request)
    return _menu_detail(store, openid, store.get_user_menu(menu_id, openid))


@menu_router.get("/{menu_id}/fridge", response_model=list[FridgeItem])
def list_menu_fridge(menu_id: str, request: Request) -> list[FridgeItem]:
    return list_fridge(request, menu_id=menu_id)


@menu_router.post("/{menu_id}/fridge", response_model=FridgeItem)
def add_menu_fridge_item(menu_id: str, item_in: FridgeItemCreate, request: Request) -> FridgeItem:
    return add_fridge_item(item_in, request, menu_id=menu_id)


@menu_router.post("/{menu_id}/fridge/batch", response_model=FridgeBatchUpsertResponse)
def add_menu_fridge_batch(menu_id: str, req: FridgeBatchUpsertRequest, request: Request) -> FridgeBatchUpsertResponse:
    store, _, openid = get_runtime(request, menu_id=menu_id)
    added, items = store.upsert_fridge_batch(openid, req.items, menu_id=menu_id)
    return FridgeBatchUpsertResponse(added_count=len(added), items=items)


@menu_router.patch("/{menu_id}/fridge/{item_id}", response_model=FridgeItem | None)
@menu_router.put("/{menu_id}/fridge/{item_id}", response_model=FridgeItem | None, include_in_schema=False)
def update_menu_fridge_item(menu_id: str, item_id: int, patch: FridgeItemPatch, request: Request) -> FridgeItem | None:
    return update_fridge_item(item_id, patch, request, menu_id=menu_id)


@menu_router.delete("/{menu_id}/fridge/{item_id}")
def remove_menu_fridge_item(menu_id: str, item_id: int, request: Request) -> dict[str, bool]:
    return remove_fridge_item(item_id, request, menu_id=menu_id)


@menu_router.post("/{menu_id}/fridge/quick-text", response_model=FridgeBatchResponse)
def add_menu_fridge_by_text(menu_id: str, req: FridgeTextParseRequest, request: Request) -> FridgeBatchResponse:
    return add_fridge_by_text(req, request, menu_id=menu_id)


@menu_router.post("/{menu_id}/fridge/scan-image", response_model=FridgeBatchResponse)
def scan_menu_fridge_photo(menu_id: str, req: FridgeScanImageRequest, request: Request) -> FridgeBatchResponse:
    return scan_fridge_photo(req, request, menu_id=menu_id)


@menu_router.patch("/{menu_id}", response_model=MenuDetail)
@menu_router.put("/{menu_id}", response_model=MenuDetail, include_in_schema=False)
def update_menu(menu_id: str, req: MenuUpdateRequest, request: Request) -> MenuDetail:
    store, _, openid = get_runtime(request)
    recipes = _menu_recipe_catalog(store)
    return _menu_detail(store, openid, store.update_menu(menu_id, openid, req, recipes), recipes)


@menu_router.delete("/{menu_id}", response_model=dict[str, bool])
def delete_menu(menu_id: str, request: Request, expected_version: int | None = None) -> dict[str, bool]:
    store, _, openid = get_runtime(request)
    store.delete_menu(menu_id, openid, expected_version)
    return {"ok": True}


@menu_router.post("/{menu_id}/leave", response_model=dict[str, bool])
def leave_menu(menu_id: str, request: Request, expected_version: int | None = None) -> dict[str, bool]:
    store, _, openid = get_runtime(request)
    store.leave_menu(menu_id, openid, expected_version)
    return {"ok": True}


@menu_router.delete("/{menu_id}/members/{member_openid}", response_model=MenuDetail)
def remove_menu_member(menu_id: str, member_openid: str, request: Request, expected_version: int | None = None) -> MenuDetail:
    store, _, openid = get_runtime(request)
    return _menu_detail(store, openid, store.remove_menu_member(menu_id, openid, member_openid, expected_version))


@menu_router.post("/{menu_id}/invite-code/reset", response_model=MenuDetail)
def reset_menu_invite_code(menu_id: str, request: Request, expected_version: int | None = None) -> MenuDetail:
    store, _, openid = get_runtime(request)
    return _menu_detail(store, openid, store.reset_menu_invite_code(menu_id, openid, expected_version))


@menu_router.post("/{menu_id}/dishes", response_model=MenuDetail)
def add_menu_dish(menu_id: str, req: MenuDishAddRequest, request: Request) -> MenuDetail:
    store, _, openid = get_runtime(request)
    recipes = _menu_recipe_catalog(store)
    return _menu_detail(store, openid, store.add_menu_dish(menu_id, openid, req, recipes), recipes)


@menu_router.post("/{menu_id}/dishes/swap", response_model=MenuDetail)
def swap_menu_dish(menu_id: str, req: MenuDishSwapRequest, request: Request) -> MenuDetail:
    store, _, openid = get_runtime(request)
    recipes = _menu_recipe_catalog(store)

    def recommend(servings: int, existing_ids: list[str]) -> str:
        swap = SwapDishRequest(
            current_recipe_id=req.current_recipe_id, exclude_recipe_ids=existing_ids, servings=servings, lunchbox_only=req.lunchbox_only, menu_id=menu_id,
        )
        return swap_dish(swap, store, openid=openid).recipe_id

    snapshot = store.swap_menu_dish(menu_id, openid, req, recipes, recommend)
    return _menu_detail(store, openid, snapshot, recipes)


@menu_router.delete("/{menu_id}/dishes/{recipe_id}", response_model=MenuDetail)
def delete_menu_dish(menu_id: str, recipe_id: str, request: Request, expected_version: int | None = None) -> MenuDetail:
    store, _, openid = get_runtime(request)
    recipes = _menu_recipe_catalog(store)
    return _menu_detail(store, openid, store.delete_menu_dish(menu_id, openid, recipe_id, recipes, expected_version), recipes)


@menu_router.post("/{menu_id}/dishes/{recipe_id}/vote", response_model=MenuDetail)
def vote_menu_dish(
    menu_id: str, recipe_id: str, request: Request, req: MenuDishVoteRequest | None = None, expected_version: int | None = None,
) -> MenuDetail:
    store, _, openid = get_runtime(request)
    recipes = _menu_recipe_catalog(store)
    snapshot = store.vote_menu_dish(menu_id, openid, recipe_id, req or MenuDishVoteRequest(), recipes, expected_version)
    return _menu_detail(store, openid, snapshot, recipes)


app.include_router(menu_router)


@app.post("/api/v1/collab/room", tags=["Collaborative Menus"])
def collab_room(request: Request, payload: Any = Body(default=None)) -> Response:
    result = handle_collab_action(_get_store(request).db_path, request.state.openid, payload)
    # A cloud-function UTF-16 slice can end on one half of a surrogate pair.
    return Response(content=json.dumps(result, ensure_ascii=True, separators=(",", ":")), media_type="application/json")


_MAX_COLLAB_MEDIA_REQUEST_BYTES = 768 * 1024
_VISION_WAIT_SECONDS = 15.0
_VISION_SLOTS: RunVar[CapacityLimiter] = RunVar("local_vision_slots")
_VISION_ADMISSION: RunVar[CapacityLimiter] = RunVar("vision_admission")
_ANALYSIS_ADMISSION: RunVar[CapacityLimiter] = RunVar("photo_analysis_admission")
_AGENT_ADMISSION: RunVar[CapacityLimiter] = RunVar("agent_admission")
_AGENT_MEDIA_ADMISSION: RunVar[CapacityLimiter] = RunVar("agent_media_admission")


@contextmanager
def _admit_vision(scope: RunVar[CapacityLimiter], capacity: int) -> Iterator[None]:
    limit = scope.get(None)
    if limit is None:
        limit = CapacityLimiter(capacity)
        scope.set(limit)
    try:
        limit.acquire_nowait()
    except WouldBlock as exc:
        raise HTTPException(status_code=429, detail="识图请求繁忙，请稍后重试") from exc
    try:
        yield
    except openai_agent.AgentBusyError as exc:
        raise HTTPException(status_code=429, detail="识图请求繁忙，请稍后重试") from exc
    finally:
        limit.release()


def _vision_entry(handler: Callable) -> Callable:
    """Bound collab vision/media requests before buffering, including queued work."""
    @wraps(handler)
    async def admitted(request: Request) -> dict:
        with _admit_vision(_VISION_ADMISSION, 10):
            return await handler(request)
    return admitted


_VisionResult = TypeVar("_VisionResult")


async def _run_photo_analysis(func: Callable[..., _VisionResult], *args: Any, **kwargs: Any) -> _VisionResult:
    # Leave four of the ten admissions available for uploads during a network stall.
    with _admit_vision(_ANALYSIS_ADMISSION, 6):
        return await run_in_threadpool(func, *args, **kwargs)


async def _claim_vision_slot(borrower: object) -> CapacityLimiter:
    slots = _VISION_SLOTS.get(None)
    if slots is None:
        slots = CapacityLimiter(4)
        _VISION_SLOTS.set(slots)
    try:
        with fail_after(_VISION_WAIT_SECONDS):
            await slots.acquire_on_behalf_of(borrower)
    except TimeoutError as error:
        raise HTTPException(status_code=429, detail="识图请求繁忙，请稍后重试") from error
    return slots


async def _run_local_vision(func: Callable[..., _VisionResult], *args: Any, **kwargs: Any) -> _VisionResult:
    borrower = object()
    slots = await _claim_vision_slot(borrower)
    try:
        return await run_in_threadpool(func, *args, **kwargs)
    finally:
        slots.release_on_behalf_of(borrower)


@contextmanager
def _vision_slot_from_thread() -> Iterator[None]:
    borrower = object()
    slots = from_thread.run(_claim_vision_slot, borrower)
    try:
        yield
    finally:
        from_thread.run_sync(slots.release_on_behalf_of, borrower)


def _refine_after_analysis(data: bytes, box: list[int], *, mode: str) -> tuple[bytes, bool]:
    # Render on the current AnyIO worker without waiting for a second thread.
    with _vision_slot_from_thread():
        return photo_vision.refine_cutout_with_box(data, box, mode=mode)


async def _read_collab_photo_payload(request: Request) -> Any:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > _MAX_COLLAB_MEDIA_REQUEST_BYTES:
                raise HTTPException(status_code=413, detail="上传图片请求过大，请压缩后再试。")
        except ValueError:
            pass
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > _MAX_COLLAB_MEDIA_REQUEST_BYTES:
            raise HTTPException(status_code=413, detail="上传图片请求过大，请压缩后再试。")
        body.extend(chunk)
    try:
        return await run_in_threadpool(json.loads, body)
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise HTTPException(status_code=422, detail="请提供有效的图片上传 JSON 数据。") from error


@app.post("/api/v1/collab/media", tags=["Collaborative Menus"])
@_vision_entry
async def collab_media_upload(request: Request) -> dict:
    """单包或完成上传的分片可在 JSON 中附带 analyze_mode（fridge 或 recipe）和 analyze_text。

    识别成功时，媒体响应同时包含 engine 和 ingredients。显式 remove_bg=false 时保留原图。
    """
    store = await _aget_store(request)
    initial_delete_gen = await run_in_threadpool(read_account_delete_gen, store.db_path, request.state.openid)
    payload = await _read_collab_photo_payload(request)
    if await run_in_threadpool(read_account_delete_gen, store.db_path, request.state.openid) != initial_delete_gen:
        return JSONResponse(status_code=409, content={"detail": "账号资料已清理，本次上传已取消。", "code": "ACCOUNT_DELETED"})
    is_chunk = isinstance(payload, dict) and "upload_id" in payload
    if is_chunk:
        uses_vision = await run_in_threadpool(
            chunk_upload_completes, store.db_path, request.state.openid, payload,
        )
    else:
        uses_vision = isinstance(payload, dict) and (
            bool(payload.get("analyze_mode")) or payload.get("remove_bg") is True or payload.get("photo_flow") == 2
        )
    runner = _run_local_vision if uses_vision else run_in_threadpool
    try:
        return await runner(
            upload_collab_media, store.db_path, request.state.openid, payload,
            validate_original=True, prepare_guard=_vision_slot_from_thread if (is_chunk and not uses_vision) else None,
            initial_delete_gen=initial_delete_gen,
        )
    except openai_agent.AccountDeletedError as error:
        return JSONResponse(status_code=409, content={"detail": str(error), "code": "ACCOUNT_DELETED"})
    except RoomError as error:
        return JSONResponse(status_code=409, content={"detail": str(error), "code": error.code})
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.get("/api/v1/collab/media/{media_id}", tags=["Collaborative Menus"])
def collab_media_get(request: Request, media_id: str) -> dict:
    media = get_collab_media(_get_store(request).db_path, media_id, openid=request.state.openid)
    if media is None:
        raise HTTPException(status_code=404, detail="找不到这张图片。")
    return media


@app.post("/api/v1/collab/analyze-photo/recipe-preview", tags=["Collaborative Menus"])
@_vision_entry
async def collab_recipe_preview(request: Request) -> dict:
    """仅识别用户主动提交的缩略图，不写入菜单、照片库或外部服务。"""
    payload = await _read_collab_photo_payload(request)
    encoded = payload.get("data_base64") if isinstance(payload, dict) else None
    if not isinstance(encoded, str) or len(encoded) > 76000:
        raise HTTPException(status_code=422, detail="请提供压缩的菜品缩略图。")
    try:
        data = await run_in_threadpool(decode_collab_image, payload.get("mime"), encoded)
        with openai_agent.image_decode_errors():
            return await _run_local_vision(preview_recipe, data)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@app.post("/api/v1/collab/analyze-photo", tags=["Collaborative Menus"])
@_vision_entry
async def collab_analyze_photo(request: Request) -> dict:
    store = await _aget_store(request)
    initial_delete_gen = await run_in_threadpool(read_account_delete_gen, store.db_path, request.state.openid)
    payload = await _read_collab_photo_payload(request)
    if await run_in_threadpool(read_account_delete_gen, store.db_path, request.state.openid) != initial_delete_gen:
        return JSONResponse(status_code=409, content={"detail": "账号资料已清理，本次请求已取消。", "code": "ACCOUNT_DELETED"})
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请提供图片识别数据。")
    mode, note = payload.get("mode", "fridge"), payload.get("text", "")
    if mode not in ("fridge", "recipe", "cutout"):
        raise HTTPException(status_code=422, detail="识图模式必须为 fridge、recipe 或 cutout。")
    cutout_mode = payload.get("cutout_mode")
    if "cutout_mode" in payload and cutout_mode not in ("fridge", "recipe"):
        raise HTTPException(status_code=422, detail="抠图模式必须为 fridge 或 recipe。")
    source_token = payload.get("source_token")
    if "source_token" in payload and not isinstance(source_token, str):
        raise HTTPException(status_code=422, detail="原图凭证必须为文字。")
    if "refine_cutout" in payload and type(payload["refine_cutout"]) is not bool:
        raise HTTPException(status_code=422, detail="精抠设置必须为布尔值。")
    if not isinstance(note, str):
        raise HTTPException(status_code=422, detail="补充说明必须为文字。")
    local_only = mode == "cutout" or "subject_box" in payload
    try:
        box = openai_agent.validate_strict_subject_box(payload.get("subject_box")) if local_only else None
        if local_only and payload.get("refine_cutout") is False:
            raise ValueError("指定选区时不能关闭精抠。")
        if (local_only or source_token is not None) and "media_id" not in payload:
            raise ValueError("请提供原图对应的媒体编号。")
        if "media_id" in payload:
            # The outer admission and OpenAI's semaphore bound network work.
            # Reserve local slots only for a user-selected or detected box.
            runner = _run_local_vision if local_only else _run_photo_analysis
            result = await runner(
                analyze_collab_media, store.db_path, request.state.openid, payload["media_id"],
                mode=mode, text=note, refine_cutout=payload.get("refine_cutout") is True,
                source_token=source_token, subject_box=box, cutout_mode=cutout_mode,
                refine_fn=None if local_only else _refine_after_analysis,
                initial_delete_gen=initial_delete_gen,
            )
            if result is None:
                raise HTTPException(status_code=404, detail="找不到这张图片。")
            return result
        data = await run_in_threadpool(decode_collab_image, payload.get("mime"), payload.get("data_base64"))
        # Legacy general-purpose external providers stay disabled on collab routes;
        # only the authorized sueyp_agent OpenAI vision integration may run here.
        with openai_agent.image_decode_errors():
            runner = _run_photo_analysis if openai_agent.is_vision_enabled() else _run_local_vision
            return await runner(
                analyze_food_photo,
                data,
                mode=mode,
                text=note,
                allow_external=False,
                allow_openai=True,
                db_path=store.db_path,
                openid=request.state.openid,
                expected_delete_gen=initial_delete_gen,
            )
    except openai_agent.AccountDeletedError as error:
        return JSONResponse(status_code=409, content={"detail": str(error), "code": "ACCOUNT_DELETED"})
    except OriginalUnavailableError as error:
        return JSONResponse(status_code=409, content={"detail": str(error), "code": "ORIGINAL_UNAVAILABLE"})
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


# ==================== Saved Baskets ====================

_BUILTIN_BASKETS = (
    SavedBasketItem(
        id="builtin_budget_classics", name="💰 两人¥28下饭经典篮", servings=2,
        recipe_ids=["oss_hongshaorou", "oss_shousibaocai", "oss_fanqiedoufujuntang"],
        note="红烧肉配手撕包菜和番茄豆腐汤。", is_builtin=True,
    ),
    SavedBasketItem(
        id="builtin_high_protein", name="💪 极省高蛋白健身篮", servings=2,
        recipe_ids=["oss_gongbaojiding", "oss_mapodoufu", "oss_jiucaichaodan"],
        note="鸡肉、豆腐和鸡蛋搭配，补充蛋白质。", is_builtin=True,
    ),
    SavedBasketItem(
        id="builtin_quick_15m", name="⚡ 15分钟双人快手篮", servings=2,
        recipe_ids=["priv_huotuichaofan", "oss_youmaicai"],
        note="快手焖饭配蒜蓉油麦菜，适合工作日。", is_builtin=True,
    ),
)


def _saved_basket_details(recipe_ids: list[str], servings: int, recipes: dict[str, Recipe]) -> dict[str, list[str] | float]:
    # A saved basket can outlive a catalog recipe.
    dishes = [scale_recipe(recipes[recipe_id], servings) for recipe_id in recipe_ids if recipe_id in recipes]
    return {
        "dish_names": [dish.name for dish in dishes],
        "estimated_cost": round(sum((dish.estimated_dish_cost for dish in dishes), start=0.0), 2),
    }


@app.get("/api/v1/baskets", response_model=list[SavedBasketItem], tags=["Saved Baskets"])
def list_baskets(request: Request) -> list[SavedBasketItem]:
    store, _, openid = get_runtime(request)
    recipes = {recipe.id: recipe for recipe in _recipe_catalog(store)}
    baskets = [*store.list_saved_baskets(openid), *_BUILTIN_BASKETS]
    return [basket.model_copy(update=_saved_basket_details(basket.recipe_ids, basket.servings, recipes)) for basket in baskets]


@app.post("/api/v1/baskets", response_model=SavedBasketItem, tags=["Saved Baskets"])
def create_basket(req: SavedBasketCreate, request: Request) -> SavedBasketItem:
    store, _, openid = get_runtime(request)
    recipes = {recipe.id: recipe for recipe in _recipe_catalog(store)}
    for recipe_id in req.recipe_ids:
        if recipe_id not in recipes:
            raise HTTPException(status_code=400, detail=f"菜谱不存在：{recipe_id}")
    details = _saved_basket_details(req.recipe_ids, req.servings, recipes)
    return store.create_saved_basket(openid, req).model_copy(update=details)


@app.delete("/api/v1/baskets/{basket_id}", tags=["Saved Baskets"])
def delete_basket(basket_id: str, request: Request) -> dict[str, bool]:
    if any(basket.id == basket_id for basket in _BUILTIN_BASKETS):
        raise HTTPException(status_code=400, detail="内置菜篮不可删除")
    store, _, openid = get_runtime(request)
    if not store.delete_saved_basket(openid, basket_id):
        raise HTTPException(status_code=404, detail="未找到该菜篮")
    return {"ok": True}


# ==================== Grocery Price Calibration ====================

@app.get("/api/v1/prices/calibrations", response_model=list[PriceObservation], tags=["Prices"])
def list_price_calibrations(request: Request) -> list[PriceObservation]:
    store, _, openid = get_runtime(request)
    return store.list_price_observations(openid)


@app.get("/api/v1/prices/trends", response_model=list[PriceObservation], tags=["Prices"])
def list_price_trends(request: Request, limit: int = Query(default=30, ge=1, le=100)) -> list[PriceObservation]:
    store, _, openid = get_runtime(request)
    return store.list_price_observations(openid, limit=limit)


@app.get("/api/v1/prices/radar", response_model=PriceRadarResponse, tags=["Prices"])
def get_price_radar(
    request: Request, city: str | None = None, month: int | None = Query(default=None, ge=1, le=12), limit: int = Query(default=8, ge=1, le=16),
) -> PriceRadarResponse:
    store, _, openid = get_runtime(request)
    return build_price_radar(city, openid, store, month=month, limit=limit)


@app.post("/api/v1/prices/calibrations", response_model=PriceObservation, tags=["Prices"])
@app.post("/api/v1/prices/calibrate", response_model=PriceObservation, include_in_schema=False)
def save_price_calibration(obs: PriceObservationCreate, request: Request) -> PriceObservation:
    store, _, openid = get_runtime(request)
    return store.upsert_price_observation(openid, obs)


@app.post("/api/v1/prices/calibrate/batch", response_model=BatchPriceCalibrationResponse, tags=["Prices"])
def save_batch_price_calibrations(req: BatchPriceCalibrationRequest, request: Request) -> BatchPriceCalibrationResponse:
    """保存用户实测包装价，沿用单条校准的用户和平台范围。单条保存失败时继续处理其他项。"""
    store, _, openid = get_runtime(request)
    saved = store.upsert_price_observations_best_effort(
        openid,
        req.items,
        on_error=lambda index, exc: logging.getLogger(__name__).warning(
            "Price calibration failed at item %d (%s)", index, type(exc).__name__,
        ),
    )
    return BatchPriceCalibrationResponse(calibrated_count=len(saved), items=saved)


@app.delete("/api/v1/prices/calibrations/{obs_id}", tags=["Prices"])
def delete_price_calibration(obs_id: int, request: Request) -> dict[str, bool]:
    store, _, openid = get_runtime(request)
    if not store.delete_price_observation(openid, obs_id):
        raise HTTPException(status_code=404, detail="未找到该价格校准记录")
    return {"ok": True}


@app.post("/api/v1/prices/receipt-parse", response_model=ReceiptParseResponse, tags=["Prices"])
def api_parse_receipt(req: ReceiptParseRequest, request: Request) -> ReceiptParseResponse:
    store, _, openid = get_runtime(request)
    platform, parsed = parse_receipt_text(req.text, req.platform_id)
    saved = store.upsert_price_observations(openid, parsed) if req.auto_save and parsed else []
    message = f"已保存 {len(saved)} 项价格" if saved else f"识别出 {len(parsed)} 项价格，请核对后保存。"
    if not parsed:
        message = "未识别到食材价格，请提供品名、包装规格和实付金额。"
    return ReceiptParseResponse(platform_id=platform, parsed=parsed, saved=saved, message=message)


# ==================== Cooking Logs ====================

_CHINA_TIME = timezone(timedelta(hours=8))


@app.get("/api/v1/logs", response_model=CookingLogSummary, tags=["Cooking Logs"])
@app.get("/api/v1/cooking-logs", response_model=CookingLogSummary, tags=["Cooking Logs"])
def get_cooking_logs(request: Request) -> CookingLogSummary:
    store, _, openid = get_runtime(request)
    return store.get_cooking_summary(openid)


@app.post("/api/v1/logs", response_model=CookingLog, tags=["Cooking Logs"])
def add_cooking_log(log_in: CookingLogCreate, request: Request) -> CookingLog:
    store, _, openid = get_runtime(request)

    def resolve_usages() -> list[tuple[str, float, str]]:
        store.set_recipe_catalog_scope(openid, log_in.menu_id)
        by_id = {r.id: r for r in _recipe_catalog(store)}
        usages: list[tuple[str, float, str]] = []
        for rid in log_in.recipe_ids:
            if rid in by_id:
                scaled = scale_recipe(by_id[rid], log_in.servings)
                for si in scaled.ingredients:
                    if not si.is_pantry_staple:
                        usages.append((si.name, si.scaled_amount, si.unit))
        return usages

    return store.add_cooking_log(openid, log_in, resolve_usages=resolve_usages if log_in.recipe_ids else None)


@app.get("/api/v1/analytics/savings-report", response_model=SavingsReportResponse, tags=["Analytics"])
def get_savings_report(request: Request, days: int = Query(default=7, ge=7, le=30)) -> SavingsReportResponse:
    store, _, openid = get_runtime(request)
    today = datetime.now(_CHINA_TIME).date()
    chart_start = today - timedelta(days=days - 1)
    month_dates = [today - timedelta(days=offset) for offset in range(29, -1, -1)]
    points_by_date = {day: DailySavingsPoint(date=day.isoformat(), label=day.strftime("%m/%d")) for day in month_dates}
    dish_ratings: dict[str, list[int]] = defaultdict(list)

    # Bound the scan to the 30-day window via idx_cooking_logs_created (with a 1-day buffer for naive timestamps).
    since_utc = (datetime.combine(month_dates[0], datetime.min.time(), _CHINA_TIME).astimezone(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%S")
    for log in store.list_cooking_logs(openid, limit=-1, since=since_utc):
        logged_at = datetime.fromisoformat(log.created_at)
        if logged_at.tzinfo is None:
            logged_at = logged_at.replace(tzinfo=timezone.utc)
        log_date = logged_at.astimezone(_CHINA_TIME).date()
        point = points_by_date.get(log_date)
        if point is None:
            continue
        # Match Store.get_cooking_summary's takeout estimate for logged meals.
        takeout_cost = max(log.total_cost * 2.1, log.servings * 28.0)
        point.meals += 1
        point.self_cook_cost += log.total_cost
        point.estimated_takeout_cost += takeout_cost
        point.saved_amount += max(0.0, takeout_cost - log.total_cost)
        if log_date >= chart_start:
            for dish_name in set(log.dish_names):
                dish_ratings[dish_name].append(log.rating)

    month_points = list(points_by_date.values())
    week_points = month_points[-7:]
    chart_points = month_points[-days:]
    weekly_meals = sum(point.meals for point in week_points)
    weekly_saved = round(sum(point.saved_amount for point in week_points), 2)
    chart_meals = sum(point.meals for point in chart_points)
    chart_spent = sum(point.self_cook_cost for point in chart_points)

    headline = "完成首顿开饭打卡，自动点亮你的 7 日省钱柱状图！"
    if weekly_meals:
        coffee_cups = int(weekly_saved // 30)
        equivalent = f"相当于多赚 {coffee_cups} 杯精品咖啡！" if coffee_cups else "给咖啡基金添了一笔！"
        headline = f"近 7 天自炊 {weekly_meals} 顿，比点外卖多省 ¥{weekly_saved:.2f}，{equivalent}"

    top_dishes = sorted(dish_ratings.items(), key=lambda item: (-len(item[1]), item[0]))[:3]
    return SavingsReportResponse(
        days=days,
        weekly_meals=weekly_meals,
        weekly_spent=round(sum(point.self_cook_cost for point in week_points), 2),
        weekly_saved=weekly_saved,
        monthly_meals=sum(point.meals for point in month_points),
        monthly_spent=round(sum(point.self_cook_cost for point in month_points), 2),
        monthly_saved=round(sum(point.saved_amount for point in month_points), 2),
        avg_cost_per_meal=round(chart_spent / chart_meals, 2) if chart_meals else 0.0,
        fun_headline=headline,
        daily_points=[
            point.model_copy(update={
                "self_cook_cost": round(point.self_cook_cost, 2),
                "estimated_takeout_cost": round(point.estimated_takeout_cost, 2),
                "saved_amount": round(point.saved_amount, 2),
            })
            for point in chart_points
        ],
        top_cooked_dishes=[
            TopCookedDish(dish_name=name, count=len(ratings), avg_rating=round(sum(ratings) / len(ratings), 2))
            for name, ratings in top_dishes
        ],
    )


# ==================== LLM Gateway & AI Chef ====================

@app.get("/api/v1/llm/config", response_model=LLMConfigStatus, tags=["LLM Gateway"])
def get_llm_config(request: Request) -> LLMConfigStatus:
    _, llm, _ = get_runtime(request)
    return llm.get_status()


@app.put("/api/v1/llm/config", response_model=LLMConfigStatus, tags=["LLM Gateway"], dependencies=[Depends(_require_admin)])
def update_llm_config(cfg: LLMConfigUpdate, request: Request) -> LLMConfigStatus:
    store, llm, _ = get_runtime(request)
    try:
        return llm.update_config(cfg, store=store)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.get("/api/v1/llm/pools", tags=["LLM Gateway"])
def get_llm_pools(request: Request) -> dict[str, Any]:
    _, llm, _ = get_runtime(request)
    return llm.get_pools_status()


@app.post("/api/v1/ai/inspire", response_model=AIInspireResponse, tags=["AI Chef"])
def ai_inspire(req: AIInspireRequest, request: Request) -> AIInspireResponse:
    store, llm, openid = get_runtime(request, menu_id=req.menu_id)
    return llm.inspire_meal_plan(req, store=store, openid=openid, affiliate_adapter=request.app.state.affiliate_price_adapter)


@app.post("/api/v1/ai/fridge-recipe", response_model=AIFridgeRecipeResponse, tags=["AI Chef"])
def ai_fridge_recipe(req: AIFridgeRecipeRequest, request: Request) -> AIFridgeRecipeResponse:
    store, llm, openid = get_runtime(request)
    try:
        return llm.create_fridge_recipe(req, store=store, openid=openid)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="现有食材无法生成符合忌口要求的菜谱，请换一组食材。") from exc


@app.post("/api/v1/ai/ask", response_model=AIChefAskResponse, tags=["AI Chef"])
def ai_ask_chef(req: AIChefAskRequest, request: Request) -> AIChefAskResponse:
    store, llm, openid = get_runtime(request)
    return llm.ask_chef(req, store=store, openid=openid)


# ==================== OpenAI Family Dining Agent (sueyp_agent) ====================

_MAX_AGENT_JSON_BYTES = 64 * 1024


def _agent_entry(seconds: float, *, media_bounded: bool = False) -> Callable:
    """Bound agent routes independently from local collab vision guards, sharing a single deadline."""
    def decorate(handler: Callable) -> Callable:
        @wraps(handler)
        async def bounded(request: Request) -> dict[str, Any]:
            agent_limit = _AGENT_ADMISSION.get(None)
            if agent_limit is None:
                agent_limit = CapacityLimiter(16)
                _AGENT_ADMISSION.set(agent_limit)
            try:
                agent_limit.acquire_nowait()
            except WouldBlock as exc:
                raise HTTPException(status_code=429, detail="AI 请求繁忙，请稍后重试。") from exc
            media_limit: CapacityLimiter | None = None
            if media_bounded:
                content_length = request.headers.get("content-length")
                is_small_text = False
                if content_length is not None:
                    try:
                        is_small_text = int(content_length) <= _MAX_AGENT_JSON_BYTES
                    except ValueError:
                        is_small_text = False
                if not is_small_text:
                    media_limit = _AGENT_MEDIA_ADMISSION.get(None)
                    if media_limit is None:
                        media_limit = CapacityLimiter(8)
                        _AGENT_MEDIA_ADMISSION.set(media_limit)
                    try:
                        media_limit.acquire_nowait()
                    except WouldBlock as exc:
                        agent_limit.release()
                        raise HTTPException(status_code=429, detail="AI 请求繁忙，请稍后重试。") from exc
            loop = asyncio.get_running_loop()
            deadline = loop.time() + seconds
            request.state.agent_deadline = time.monotonic() + seconds
            try:
                async with asyncio.timeout_at(deadline):
                    result = await handler(request)
                    if not isinstance(result, dict):
                        return result
                    # Budget is optional telemetry. Do not lose a finished result to a locked ledger.
                    if openai_agent.load_config().budget_unlimited:
                        result["meta"] = {**(result.get("meta") or {}), "budget_unlimited": True, "remaining_usd": None}
                        return result
                    try:
                        async with asyncio.timeout_at(min(deadline - 0.02, loop.time() + 0.2)):
                            store = await _aget_store(request)
                            remaining = await asyncio.to_thread(openai_agent.remaining_budget_usd, store.db_path)
                            if remaining is not None:
                                meta = result.get("meta")
                                if not isinstance(meta, dict):
                                    meta = {}
                                    result["meta"] = meta
                                meta["remaining_usd"] = remaining
                    except (TimeoutError, sqlite3.Error, OSError):
                        pass
                    return result
            except TimeoutError as exc:
                if request.url.path.endswith("/plan"):
                    result = {"engine": "fallback", "reason": "timeout", "message": "排菜超时，请稍后重试。", "dishes": []}
                    if openai_agent.load_config().budget_unlimited:
                        result["meta"] = {"budget_unlimited": True, "remaining_usd": None}
                    return result
                raise HTTPException(status_code=504, detail="处理超时，请稍后重试。") from exc
            except openai_agent.AgentBusyError as exc:
                raise HTTPException(status_code=429, detail="AI 请求繁忙，请稍后重试。") from exc
            except openai_agent.ImageInputError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            finally:
                if media_limit is not None:
                    media_limit.release()
                agent_limit.release()
        return bounded
    return decorate


class _AgentPlanInput(BaseModel):
    mode: str = Field(default="normal", pattern=r"^(fridge|normal)$")
    room_code: str | None = Field(default=None, max_length=16)
    fridge_room_code: str | None = Field(default=None, max_length=16)
    fridge_scope: str = Field(default="auto", pattern=r"^(auto|local|personal_cloud|room)$")
    date: str | None = Field(default=None, max_length=16)
    servings: int | None = Field(default=None, ge=1, le=8)
    meat_ratio: int | None = Field(default=None, ge=-1, le=100)
    budget: float | None = Field(default=None, ge=0, le=10000)
    taste_avoid_text: str = Field(default="", max_length=300)
    avoid_keywords: list[str] = Field(default_factory=list, max_length=30)
    fridge_items: list[dict[str, Any]] | None = Field(default=None, max_length=80)
    favorite_recipes: list[str] = Field(default_factory=list, max_length=120)
    kept_titles: list[str] = Field(default_factory=list, max_length=50)
    recent_titles: list[str] = Field(default_factory=list, max_length=60)
    prompt: str = Field(default="", max_length=600)


class _AgentParseFridgeInput(BaseModel):
    text: str = Field(..., min_length=1)


class _AgentApplyActionInput(BaseModel):
    action_id: str | None = Field(default=None, max_length=80)
    type: str = Field(..., pattern=r"^(add_dishes|replace_planned_dishes|update_fridge|save_recipes)$")
    payload: dict[str, Any]
    room_code: str | None = Field(default=None, max_length=16)
    fridge_room_code: str | None = Field(default=None, max_length=16)
    fridge_scope: str = Field(default="auto", pattern=r"^(auto|local|personal_cloud|room)$")
    plan_options: dict[str, Any] | None = None


async def _read_bounded_json(request: Request, *, max_bytes: int = _MAX_AGENT_JSON_BYTES) -> Any:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise HTTPException(status_code=413, detail="请求内容过大，请精简后再试。")
        except ValueError:
            pass
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > max_bytes:
            raise HTTPException(status_code=413, detail="请求内容过大，请精简后再试。")
        body.extend(chunk)
    if not body:
        return {}
    try:
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError) as error:
        raise HTTPException(status_code=422, detail="请提供有效的 JSON 数据。") from error


def _extract_optional_agent_image(db_path: str, openid: str, payload: dict[str, Any]) -> bytes | None:
    if payload.get("media_id"):
        media = get_collab_media(db_path, str(payload["media_id"]), openid=openid)
        if media is None:
            raise HTTPException(status_code=404, detail="找不到这张图片。")
        data = decode_collab_image(media.get("mime"), media.get("data_base64"))
    elif payload.get("data_base64"):
        data = decode_collab_image(payload.get("mime", "image/jpeg"), payload.get("data_base64"))
    else:
        return None
    # Configured requests decode once during vision preprocessing. Fallbacks may skip it entirely.
    if not openai_agent.is_configured():
        openai_agent.validate_image_bytes(data)
    return data


@app.get("/api/v1/agent/status", tags=["Dining Agent"])
def api_agent_status(request: Request) -> dict[str, Any]:
    store = _get_store(request)
    return openai_agent.get_status(store.db_path, request.state.openid)


@app.post("/api/v1/agent/plan", tags=["Dining Agent"])
@_agent_entry(22.0)
async def api_agent_plan(request: Request) -> dict[str, Any]:
    plan_deadline = request.state.agent_deadline
    store = await _aget_store(request)
    openid = request.state.openid
    initial_delete_gen = await run_in_threadpool(read_account_delete_gen, store.db_path, openid)
    raw_payload = await _read_bounded_json(request, max_bytes=_MAX_AGENT_JSON_BYTES)
    if await run_in_threadpool(read_account_delete_gen, store.db_path, openid) != initial_delete_gen:
        return JSONResponse(status_code=409, content={"detail": "账号资料已清理，本次请求已取消。", "code": "ACCOUNT_DELETED"})
    if not isinstance(raw_payload, dict):
        raise HTTPException(status_code=422, detail="请提供有效的排菜参数。")
    try:
        req = _AgentPlanInput.model_validate(raw_payload)
        if req.date and datetime.strptime(req.date, "%Y-%m-%d").date().isoformat() != req.date:
            raise ValueError("请选择有效的菜单日期。")
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="排菜参数格式无效，请检查日期、人数、荤素比例或模式。") from exc
    if not openai_agent.is_configured():
        return {"engine": "fallback", "reason": "not_configured", "dishes": []}
    context = await run_in_threadpool(
        dining_agent.load_agent_context,
        store.db_path,
        openid,
        room_code=req.room_code,
        fridge_room_code=req.fridge_room_code,
        target_date=req.date,
        client_context=raw_payload,
        fridge_scope=req.fridge_scope,  # type: ignore[arg-type]
    )
    opts = context["plan_options"]
    servings = req.servings if req.servings is not None else int(opts["servings"] or 2)
    meat_ratio = req.meat_ratio if req.meat_ratio is not None else int(opts["meat_ratio"])
    budget = req.budget if req.budget is not None else opts["budget"]
    taste_avoid = "。".join(dict.fromkeys(t for t in (req.taste_avoid_text, opts["taste_avoid_text"]) if t))
    avoid_keywords = list(dict.fromkeys([*req.avoid_keywords, *(str(k) for k in opts["avoid_keywords"])]))
    kept_titles = list(req.kept_titles or [d["title"] for d in context["day_dishes"] if d.get("pinned") or not d.get("planned")])
    recent_titles = list(dict.fromkeys([*req.recent_titles, *context["recent_titles"]]))
    favorites = list(dict.fromkeys([*req.favorite_recipes, *context["recipes"]]))
    # Authoritative scope-resolved and household/review-filtered fridge items from load_agent_context.
    fridge_items = context["fridge"]
    try:
        plan_avoids = openai_agent.expand_avoid_terms(avoid_keywords, taste_avoid, req.prompt)
        plan_allergies = openai_agent.expand_avoid_terms(avoid_keywords, taste_avoid, req.prompt, allergies_only=True)
        plan_all_veg = (meat_ratio == 0) or openai_agent.requests_all_veg(taste_avoid, req.prompt, *avoid_keywords)
        dining_agent._record_active_constraints(
            store.db_path, openid, context.get("room_code") or "", plan_avoids, False,
            global_terms=plan_allergies, expected_delete_gen=initial_delete_gen, raise_on_error=True,
        )
        plan_today_dt = datetime.strptime(context["today"], "%Y-%m-%d").date()
        if req.prompt and context.get("fridge") and (
            openai_agent.has_calendar_expiry_phrase(req.prompt)
            or openai_agent.is_spoiled_text(req.prompt, today=plan_today_dt, explicit_only=True)
        ):
            openai_agent._apply_spoiled_context_to_items(
                context["fridge"], req.prompt, today=plan_today_dt, allow_single_fallback=False,
            )
            for f_entry in context["fridge"]:
                if f_entry.get("expiryDate") and not f_entry.get("expiry_date"):
                    f_entry["expiry_date"] = f_entry["expiryDate"]
                    if f_entry.get("expirySource") and not f_entry.get("expiry_source"):
                        f_entry["expiry_source"] = f_entry["expirySource"]
                    try:
                        dl = (datetime.strptime(str(f_entry["expiry_date"])[:10], "%Y-%m-%d").date() - plan_today_dt).days
                        f_entry["days_left"] = dl
                        f_entry["expiring_soon"] = dl <= 2
                    except ValueError:
                        pass
                if f_entry.get("status") == "review" or openai_agent.is_spoiled_text(str(f_entry.get("remark") or ""), today=plan_today_dt):
                    f_entry["expiring_soon"] = False
        result = await openai_agent.generate_smart_plan_async(
            mode=req.mode,  # type: ignore[arg-type]
            servings=servings,
            meat_ratio=meat_ratio,
            budget=float(budget) if budget not in (None, "") else None,
            taste_avoid_text=taste_avoid,
            avoid_keywords=avoid_keywords,
            fridge_items=fridge_items,
            favorite_recipes=favorites,
            kept_titles=kept_titles,
            recent_titles=recent_titles,
            user_prompt=req.prompt,
            target_date=context["target_date"],
            db_path=store.db_path,
            openid=openid,
            deadline=plan_deadline,
            expected_delete_gen=initial_delete_gen,
            dish_sanitizer=lambda d, av, veg: dining_agent._strip_expired_dish_matches(
                [d], context, context["target_date"], avoid_terms=av, all_veg=veg,
                spoiled_context_text=req.prompt,
            ),
        )
        dining_agent.sanitize_plan_result_for_expired_stock(
            result, context, context["target_date"],
            avoid_terms=plan_avoids, all_veg=plan_all_veg,
            user_prompt=req.prompt,
        )
        if not result.get("dishes"):
            return {"engine": "fallback", "reason": "no_compliant_dishes", "dishes": []}
        return result
    except dining_agent.ConstraintStorageBusyError as exc:
        return JSONResponse(status_code=503, content={"detail": str(exc), "code": "STORAGE_BUSY", "retryable": True})
    except openai_agent.AccountDeletedError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "code": "ACCOUNT_DELETED"})
    except openai_agent.AgentBusyError:
        raise
    except openai_agent.OpenAIQuotaError as exc:
        return {"engine": "fallback", "reason": exc.code, "message": str(exc), "dishes": []}
    except Exception as exc:
        logging.getLogger(__name__).warning("Agent smart plan failed, signaling fallback (%s)", type(exc).__name__)
        return {"engine": "fallback", "reason": "upstream_error", "dishes": []}


@app.post("/api/v1/agent/parse-fridge", tags=["Dining Agent"])
@_agent_entry(16.0)
async def api_agent_parse_fridge(request: Request) -> dict[str, Any]:
    store = await _aget_store(request)
    initial_delete_gen = await run_in_threadpool(read_account_delete_gen, store.db_path, request.state.openid)
    raw_payload = await _read_bounded_json(request, max_bytes=_MAX_AGENT_JSON_BYTES)
    if await run_in_threadpool(read_account_delete_gen, store.db_path, request.state.openid) != initial_delete_gen:
        return JSONResponse(status_code=409, content={"detail": "账号资料已清理，本次请求已取消。", "code": "ACCOUNT_DELETED"})
    if not isinstance(raw_payload, dict):
        raise HTTPException(status_code=422, detail="请先输入要放入冰箱的食材描述。")
    try:
        req = _AgentParseFridgeInput.model_validate(raw_payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="请先输入要放入冰箱的食材描述。") from exc
    text = req.text.strip()[:1200]
    if not text:
        raise HTTPException(status_code=422, detail="请先输入要放入冰箱的食材描述。")
    text_has_spoiled = openai_agent.is_spoiled_text(text)
    parsed = None if text_has_spoiled else LLMOrchestrator.parse_fridge_text(text, strict=True)
    result = None
    if not parsed and openai_agent.is_configured():
        try:
            result = await openai_agent.parse_fridge_natural_text_async(
                text, db_path=store.db_path, openid=request.state.openid, deadline=request.state.agent_deadline,
                expected_delete_gen=initial_delete_gen,
            )
        except openai_agent.AccountDeletedError as exc:
            return JSONResponse(status_code=409, content={"detail": str(exc), "code": "ACCOUNT_DELETED"})
        except openai_agent.AgentBusyError:
            raise
        except Exception as exc:
            logging.getLogger(__name__).warning("Agent fridge parse fallback (%s)", type(exc).__name__)
    if result is None:
        try:
            parsed = parsed or LLMOrchestrator.parse_fridge_text(text, preserve_clauses=True)
        except (ValueError, OverflowError) as exc:
            raise HTTPException(status_code=422, detail="食材描述格式无效，请精简后再试。") from exc
        items: list[dict[str, Any]] = []
        for p in parsed:
            pname = str(p.name or "").strip()
            if not pname:
                continue
            # Do not convert standalone advice or expiry-date metadata ("保质期至2026-12-30", "可以煮沸再喝")
            # or standalone spoilage phrases ("保质期已过", "两样都已经过期了") into fake edible food items;
            # attach expiry metadata onto the preceding item and drop pure advice clauses cleanly.
            if openai_agent._is_pure_calendar_ref_clause(pname):
                if (
                    items
                    and not openai_agent._ORDINAL_SPOILED_REF_RE.search(pname)
                    and not openai_agent._PLURAL_SPOILED_REF_RE.search(pname)
                    and not openai_agent._FORMER_SPOILED_REF_RE.search(pname)
                ):
                    m_cal_only = openai_agent._CALENDAR_ANY_RE.search(pname)
                    cal_iso = openai_agent._resolve_cal_match_iso(m_cal_only, openai_agent._now_china().date()) if m_cal_only else None
                    if cal_iso:
                        prev_it = items[-1]
                        prev_it["expiryDate"] = cal_iso
                        prev_it["expirySource"] = "manual"
                        prev_rem = str(prev_it.get("remark") or "").strip()
                        prev_it["remark"] = f"{pname}；{prev_rem}".rstrip("；")[:100]
                        if openai_agent.is_spoiled_text(pname):
                            prev_it["status"] = "review"
                continue
            if (
                (openai_agent.has_unsafe_consume_advice(pname) and not openai_agent.is_spoiled_text(pname))
                or openai_agent.re.fullmatch(
                    r"(?:闻起来|看起来|尝起来|看上去|闻上去|尝上去|闻着|看着|尝着|感觉|觉得)?(?:应该|一般|其实|基本)?(?:都|也|还)?(?:没问题|没事|没(?:有)?异味|没(?:有)?变味|没(?:有)?坏|没(?:有)?结块|正常|还行|挺好的?|好的?)",
                    pname,
                )
            ):
                continue
            pname_spoiled = openai_agent.is_spoiled_text(pname)
            cleaned_no_ref = openai_agent._strip_pure_spoiled_clause(pname) if pname_spoiled else pname
            if pname_spoiled and not cleaned_no_ref:
                if (
                    items
                    and not openai_agent._ORDINAL_SPOILED_REF_RE.search(pname)
                    and not openai_agent._PLURAL_SPOILED_REF_RE.search(pname)
                    and not openai_agent._FORMER_SPOILED_REF_RE.search(pname)
                    and not openai_agent._LATTER_SPOILED_REF_RE.search(pname)
                ):
                    prev_it = items[-1]
                    prev_it["status"] = "review"
                    prev_rem = str(prev_it.get("remark") or "").strip()
                    prev_it["remark"] = f"{pname}；{prev_rem}".rstrip("；")[:100]
                continue
            item_row: dict[str, Any] = {
                "name": pname, "amount": p.amount, "unit": p.unit, "storedDate": p.stored_at or "",
            }
            if pname_spoiled:
                item_row["name"] = cleaned_no_ref[:36] or pname
                item_row["status"] = "review"
                item_row["remark"] = openai_agent.sanitize_spoiled_remark(pname[:100], is_spoiled=True)
            if openai_agent.is_household_name(item_row["name"]):
                item_row["kind"] = "生活用品"
                item_row["category"] = "生活用品"
            items.append(item_row)
        openai_agent._apply_spoiled_context_to_items(items, text)
        result = {"engine": "rule_parser", "summary": f"已用本地规则识别 {len(items)} 项食材", "items": items}
    items = result["items"]
    for it in items:
        if isinstance(it, dict) and openai_agent.is_household_name(it.get("name")):
            it["kind"] = "生活用品"
            it["category"] = "生活用品"
    if isinstance(result.get("summary"), str):
        result["summary"] = openai_agent.sanitize_fridge_summary(result["summary"], items, text)
    result["action"] = None
    if len(items) > 25:
        result["summary"] = "一次最多放入 25 项食材，请分批录入。"
    elif items:
        result["action"] = {
            "id": "act_parse_" + secrets.token_hex(6),
            "type": "update_fridge",
            "title": f"放入冰箱（{len(items)} 项）",
            "summary": result["summary"],
            "payload": {"added": items, "removed_names": []},
        }
    else:
        result["summary"] = "未识别出食材，请按「番茄3个」的格式重新输入。"
    return result


@app.post("/api/v1/agent/import-recipe", tags=["Dining Agent"])
@_agent_entry(22.0, media_bounded=True)
async def api_agent_import_recipe(request: Request) -> dict[str, Any]:
    store = await _aget_store(request)
    openid = request.state.openid
    initial_delete_gen = await run_in_threadpool(read_account_delete_gen, store.db_path, openid)
    payload = await _read_collab_photo_payload(request)
    if await run_in_threadpool(read_account_delete_gen, store.db_path, openid) != initial_delete_gen:
        return JSONResponse(status_code=409, content={"detail": "账号资料已清理，本次请求已取消。", "code": "ACCOUNT_DELETED"})
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请提供菜谱文字或照片。")
    text = str(payload.get("text") or "").strip()[:4000]
    try:
        image_bytes = await run_in_threadpool(_extract_optional_agent_image, store.db_path, openid, payload)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if not text and image_bytes is None:
        raise HTTPException(status_code=422, detail="请粘贴菜谱文案或上传一张菜品照片。")
    if text and openai_agent.text_leaks_toxic_chem(text):
        raise HTTPException(status_code=422, detail="菜谱包含不可食用的生活用品或化学品，已拦截。")
    try:
        servings = max(1, min(8, int(payload.get("servings") or 2)))
    except (TypeError, ValueError):
        servings = 2
    if openai_agent.is_configured():
        try:
            allow_cache = not str(payload.get("media_id") or "").startswith("mt_")
            result = await openai_agent.import_recipe_async(
                text=text, image_bytes=image_bytes, servings=servings, db_path=store.db_path, openid=openid,
                deadline=request.state.agent_deadline, allow_cache=allow_cache, expected_delete_gen=initial_delete_gen,
            )
            dish = result["dish"]
            if openai_agent._dish_has_household_chem(dish):
                raise HTTPException(status_code=422, detail="菜谱包含不可食用的生活用品或化学品，已拦截。")
            result["action"] = {
                "id": "act_recipe_" + secrets.token_hex(6),
                "type": "save_recipes",
                "title": f"收藏拿手菜 · {dish['title']}",
                "summary": dish.get("remark") or f"含 {len(dish.get('ingredients') or [])} 项食材与 {len(dish.get('steps') or [])} 步做法",
                "payload": {"recipes": [dish]},
            }
            return result
        except HTTPException:
            raise
        except openai_agent.AccountDeletedError as exc:
            return JSONResponse(status_code=409, content={"detail": str(exc), "code": "ACCOUNT_DELETED"})
        except openai_agent.OpenAIQuotaError as exc:
            raise HTTPException(status_code=429, detail=str(exc)) from exc
        except openai_agent.InvalidAgentResponse as exc:
            if "不可食用" in str(exc):
                raise HTTPException(status_code=422, detail=str(exc)) from exc
            logging.getLogger(__name__).warning("Agent import recipe fallback (%s)", type(exc).__name__)
        except (openai_agent.AgentBusyError, openai_agent.ImageInputError):
            raise
        except Exception as exc:
            logging.getLogger(__name__).warning("Agent import recipe fallback (%s)", type(exc).__name__)
    if not text:
        if openai_agent.is_configured():
            raise HTTPException(status_code=502, detail="未能从照片整理出完整菜谱，请重拍或补充文字。")
        raise HTTPException(status_code=503, detail="当前未配置 OpenAI 视觉模型，无法直接从图片反推菜谱。")
    _, llm, _ = await run_in_threadpool(get_runtime, request)
    try:
        # Pure local rule fallback: never re-dispatch a second paid LLM request after OpenAI fallback.
        imported = await run_in_threadpool(
            lambda: llm.import_recipe_note(
                RecipeNoteImportRequest(text=text, save_to_private=False), store, openid, use_llm=False,
            )
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    rec = imported.recipe
    dish = {
        "title": rec.name,
        "category": "mixed",
        "remark": imported.message,
        "notes": "\n".join(f"{i + 1}. {s.instruction}" for i, s in enumerate(rec.steps)),
        "ingredients": [{"name": ing.name, "amount": ing.amount, "unit": ing.unit} for ing in rec.ingredients],
        "steps": [{"phase": s.phase.value, "text": s.instruction, "minutes": int(round(s.duration_minutes or 3))} for s in rec.steps],
    }
    if openai_agent._dish_has_household_chem(dish):
        raise HTTPException(status_code=422, detail="菜谱包含不可食用的生活用品或化学品，已拦截。")
    if openai_agent._dish_has_spoiled_advice(dish) or (
        text and openai_agent.recipe_text_has_spoiled_use(text)
    ):
        raise HTTPException(status_code=422, detail="菜谱包含过期食材食用建议，已拦截。")
    return {
        "engine": "rule_parser",
        "dish": dish,
        "action": {
            "id": "act_recipe_rule_" + secrets.token_hex(6),
            "type": "save_recipes",
            "title": f"收藏拿手菜 · {dish['title']}",
            "summary": imported.message,
            "payload": {"recipes": [dish]},
        },
    }


@app.post("/api/v1/agent/scan-fridge-batch", tags=["Dining Agent"])
@_agent_entry(24.0, media_bounded=True)
async def api_agent_scan_fridge_batch(request: Request) -> dict[str, Any]:
    store = await _aget_store(request)
    openid = request.state.openid
    initial_delete_gen = await run_in_threadpool(read_account_delete_gen, store.db_path, openid)
    payload = await _read_collab_photo_payload(request)
    if await run_in_threadpool(read_account_delete_gen, store.db_path, openid) != initial_delete_gen:
        return JSONResponse(status_code=409, content={"detail": "账号资料已清理，本次请求已取消。", "code": "ACCOUNT_DELETED"})
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请上传冰箱或菜篮照片。")
    try:
        image_bytes = await run_in_threadpool(_extract_optional_agent_image, store.db_path, openid, payload)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if image_bytes is None:
        raise HTTPException(status_code=422, detail="缺少有效图片数据。")
    note = str(payload.get("note") or "")[:300]
    if not openai_agent.is_configured():
        try:
            local = await _run_local_vision(analyze_food_photo, image_bytes, mode="fridge", text=note, allow_external=False)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        today = datetime.now(_CHINA_TIME).date().isoformat()
        items = [
            {
                "name": item["name"], "amount": item.get("amount"), "unit": item.get("unit") or "",
                "storedDate": today, **dining_agent._fridge_flags(item),
                **{key: item[key] for key in ("expiry_date", "production_date", "expiry_source", "box") if key in item},
            }
            for item in (local.get("ingredients") or [])
        ]
        openai_agent._apply_spoiled_context_to_items(items, note)
        return {
            "engine": local.get("engine", "fallback"),
            "summary": f"当前未启用 OpenAI，已通过本地引擎识别 {len(items)} 项",
            "items": items,
            "action": {
                "id": "act_scan_local_" + secrets.token_hex(6),
                "type": "update_fridge",
                "title": f"放入冰箱（{len(items)} 项）",
                "summary": "本地识图结果，确认后写入冰箱",
                "payload": {"added": items, "removed_names": [], "fromScan": True},
            } if items else None,
        }
    try:
        allow_cache = not str(payload.get("media_id") or "").startswith("mt_")
        result = await openai_agent.scan_fridge_batch_async(
            image_bytes, note=note, db_path=store.db_path, openid=openid, deadline=request.state.agent_deadline,
            allow_cache=allow_cache, expected_delete_gen=initial_delete_gen,
        )
    except openai_agent.AccountDeletedError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "code": "ACCOUNT_DELETED"})
    except openai_agent.OpenAIQuotaError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc
    except (openai_agent.AgentBusyError, openai_agent.ImageInputError):
        raise
    except Exception as exc:
        logging.getLogger(__name__).warning("Batch fridge scan failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=502, detail="批量盘点暂时不可用，请稍后重试或使用单件拍照。") from exc
    items = result["items"]
    if isinstance(result.get("summary"), str):
        result["summary"] = openai_agent.sanitize_fridge_summary(result["summary"], items, note)
    result["action"] = {
        "id": "act_scan_" + secrets.token_hex(6),
        "type": "update_fridge",
        "title": f"批量放入冰箱（{len(items)} 项）",
        "summary": result["summary"],
        "payload": {"added": items, "removed_names": [], "fromScan": True},
    } if items else None
    return result


@app.post("/api/v1/agent/chat", tags=["Dining Agent"])
@_agent_entry(dining_agent._AGENT_CHAT_DEADLINE_SECONDS, media_bounded=True)
async def api_agent_chat(request: Request) -> dict[str, Any]:
    store = await _aget_store(request)
    openid = request.state.openid
    initial_delete_gen = await run_in_threadpool(read_account_delete_gen, store.db_path, openid)
    payload = await _read_collab_photo_payload(request)
    if await run_in_threadpool(read_account_delete_gen, store.db_path, openid) != initial_delete_gen:
        return JSONResponse(status_code=409, content={"detail": "账号资料已清理，本次请求已取消。", "code": "ACCOUNT_DELETED"})
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请提供有效的对话请求。")
    raw_room_code = payload.get("room_code")
    raw_fridge_room_code = payload.get("fridge_room_code")
    raw_date = payload.get("date")
    raw_fridge_scope = payload.get("fridge_scope", "auto")
    if raw_room_code is not None and (not isinstance(raw_room_code, str) or len(raw_room_code) > 16):
        raise HTTPException(status_code=422, detail="房间邀请码格式无效。")
    if raw_fridge_room_code is not None and (not isinstance(raw_fridge_room_code, str) or len(raw_fridge_room_code) > 16):
        raise HTTPException(status_code=422, detail="冰箱房间邀请码格式无效。")
    if raw_date is not None and (not isinstance(raw_date, str) or len(raw_date) > 16):
        raise HTTPException(status_code=422, detail="日期格式无效。")
    if raw_fridge_scope not in ("auto", "local", "personal_cloud", "room"):
        raise HTTPException(status_code=422, detail="冰箱作用域格式无效。")
    message = str(payload.get("message") or "").strip()
    try:
        image_bytes = await run_in_threadpool(_extract_optional_agent_image, store.db_path, openid, payload)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    if not message and image_bytes is None:
        raise HTTPException(status_code=422, detail="请输入你想吃什么或附上一张照片。")
    history = payload.get("history") if isinstance(payload.get("history"), list) else []
    raw_session_id = payload.get("session_id") or payload.get("conversation_id")
    session_id = raw_session_id.strip()[:64] if isinstance(raw_session_id, str) else ""
    try:
        return await dining_agent.run_agent_chat_async(
            db_path=store.db_path,
            openid=openid,
            message=message,
            deadline=request.state.agent_deadline,
            history=history,
            room_code=raw_room_code,
            fridge_room_code=raw_fridge_room_code,
            target_date=raw_date,
            client_context=payload.get("context") if isinstance(payload.get("context"), dict) else None,
            image_bytes=image_bytes,
            fridge_scope=raw_fridge_scope,  # type: ignore[arg-type]
            expected_delete_gen=initial_delete_gen,
            session_id=session_id,
        )
    except dining_agent.ConstraintStorageBusyError as exc:
        return JSONResponse(status_code=503, content={"detail": str(exc), "code": "STORAGE_BUSY", "retryable": True})
    except openai_agent.AccountDeletedError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "code": "ACCOUNT_DELETED"})
    except openai_agent.ImageInputError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="日期或对话参数无效，请检查后重试。") from exc


@app.post("/api/v1/agent/apply-action", tags=["Dining Agent"])
async def api_agent_apply_action(request: Request) -> dict[str, Any]:
    store = await _aget_store(request)
    openid = request.state.openid
    initial_delete_gen = await run_in_threadpool(read_account_delete_gen, store.db_path, openid)
    raw_payload = await _read_bounded_json(request, max_bytes=_MAX_AGENT_JSON_BYTES)
    if await run_in_threadpool(read_account_delete_gen, store.db_path, openid) != initial_delete_gen:
        return JSONResponse(status_code=409, content={"detail": "账号资料已清理，请刷新后重试。", "code": "ACCOUNT_DELETED"})
    if not isinstance(raw_payload, dict):
        raise HTTPException(status_code=422, detail="请提供有效的操作确认数据。")
    try:
        req = _AgentApplyActionInput.model_validate(raw_payload)
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="缺少操作类型或有效负载。") from exc
    try:
        return await run_in_threadpool(
            dining_agent.apply_agent_action,
            db_path=store.db_path,
            openid=openid,
            action_type=req.type,
            payload=req.payload,
            room_code=req.room_code,
            fridge_room_code=req.fridge_room_code,
            action_id=req.action_id,
            fridge_scope=req.fridge_scope,  # type: ignore[arg-type]
            expected_delete_gen=initial_delete_gen,
            plan_options=req.plan_options,
        )
    except dining_agent.ConstraintStorageBusyError as exc:
        return JSONResponse(status_code=503, content={"detail": str(exc), "code": "STORAGE_BUSY", "retryable": True})
    except openai_agent.AccountDeletedError as exc:
        return JSONResponse(status_code=409, content={"detail": str(exc), "code": "ACCOUNT_DELETED"})
    except dining_agent.ActionValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except dining_agent.ActionConflictError as exc:
        return JSONResponse(status_code=400, content={"detail": str(exc), "code": exc.code})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logging.getLogger(__name__).warning("Apply agent action failed (%s)", type(exc).__name__)
        raise HTTPException(status_code=500, detail="执行操作失败，请稍后重试。") from exc
