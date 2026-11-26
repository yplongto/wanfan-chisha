from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.engine import (
    SCENE_PRESETS,
    build_timeline,
    generate_plan,
    get_all_recipes,
    merge_grocery,
    swap_dish,
)
from app.llm import LLMOrchestrator
from app.schemas import (
    AIChefAskRequest,
    AIChefAskResponse,
    AIFridgeRecipeRequest,
    AIFridgeRecipeResponse,
    AIInspireRequest,
    AIInspireResponse,
    CookingLog,
    CookingLogCreate,
    CookingLogSummary,
    DishCategory,
    GroceryListRequest,
    GroceryListResponse,
    LLMConfigStatus,
    LLMConfigUpdate,
    MealPlanRequest,
    MealPlanResponse,
    OrchestratedTimelineResponse,
    PlannedDish,
    Recipe,
    RuntimeMetrics,
    ScenePreset,
    SourceType,
    SwapDishRequest,
    TimelineRequest,
    UserPreferences,
)
from app.store import Store

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
BOOT_TIME = time.monotonic()

app = FastAPI(
    title="几人食光 (jiren-shiguang) 智能家庭餐饮决策与大模型调度 API",
    version="1.0.0",
    description="兼容微信小程序与 Web 工作台的智能排菜、多菜并行时间轴、买菜比价与多厂商 LLM 统一调度后端服务",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.state.store = None
app.state.llm = None
app.state.total_requests = 0
app.state.error_requests = 0
app.state.total_latency_ms = 0.0


def _current_db_path() -> str:
    return os.getenv(
        "DB_PATH",
        str(APP_DIR.parent / "data" / "jiren_shiguang.db"),
    )


def get_runtime(request: Request) -> tuple[Store, LLMOrchestrator, str]:
    target_db = _current_db_path()
    store: Store | None = request.app.state.store
    if store is None or store.db_path != target_db:
        if store is not None:
            store.close()
        store = Store(target_db)
        request.app.state.store = store
        request.app.state.llm = LLMOrchestrator(store=store)
    elif request.app.state.llm is None:
        request.app.state.llm = LLMOrchestrator(store=store)
    openid = getattr(request.state, "openid", None) or request.headers.get("x-wx-openid", "dev_local_openid")
    return store, request.app.state.llm, openid


@app.middleware("http")
async def observability_and_identity_middleware(request: Request, call_next):
    t0 = time.perf_counter()
    request.state.openid = request.headers.get("x-wx-openid", "dev_local_openid")
    try:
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

    response.headers["X-User-OpenID-Mode"] = "cloudrun" if "x-wx-openid" in request.headers else "local-dev"
    response.headers["X-Process-Time-Ms"] = f"{elapsed_ms:.2f}"
    return response


# ==================== Static & System ====================

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_root():
    index_file = STATIC_DIR / "index.html"
    if index_file.is_file():
        return FileResponse(index_file)
    return JSONResponse(
        {
            "service": "几人食光 (jiren-shiguang)",
            "version": "1.0.0",
            "docs": "/docs",
            "health": "/health",
        }
    )


@app.get("/health", tags=["System"])
def health_check(request: Request) -> dict[str, str]:
    return {
        "status": "ok",
        "service": "jiren-shiguang-backend",
        "version": "1.0.0",
        "openid": getattr(request.state, "openid", "dev_local_openid"),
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
        recipe_count=len(get_all_recipes(store)),
        cooking_logs_count=store.count_all_cooking_logs(),
        llm_stats=llm.get_stats(),
    )


# ==================== Presets & Recipes ====================

@app.get("/api/v1/presets", response_model=list[ScenePreset], tags=["Recipes & Presets"])
def list_presets() -> list[ScenePreset]:
    return SCENE_PRESETS


@app.get("/api/v1/recipes", response_model=list[Recipe], tags=["Recipes & Presets"])
def list_recipes(
    request: Request,
    category: DishCategory | None = None,
    lunchbox_only: bool = False,
    q: str | None = None,
) -> list[Recipe]:
    store, _, _ = get_runtime(request)
    recipes = get_all_recipes(store)
    if category is not None:
        recipes = [r for r in recipes if r.category == category]
    if lunchbox_only:
        recipes = [r for r in recipes if r.lunchbox_friendly]
    if q:
        kw = q.strip()
        recipes = [
            r for r in recipes
            if kw in r.name
            or any(kw in t for t in r.flavor_tags)
            or any(kw in ing.name for ing in r.ingredients)
        ]
    return recipes


@app.post("/api/v1/recipes/private", response_model=Recipe, tags=["Recipes & Presets"])
def create_private_recipe(recipe: Recipe, request: Request) -> Recipe:
    store, _, _ = get_runtime(request)
    private_recipe = recipe.model_copy(update={"source_type": SourceType.PRIVATE})
    return store.save_custom_recipe(private_recipe)


# ==================== Preferences & Location ====================

@app.get("/api/v1/preferences", response_model=UserPreferences, tags=["Preferences"])
def get_user_preferences(request: Request) -> UserPreferences:
    store, _, openid = get_runtime(request)
    return store.get_preferences(openid)


@app.put("/api/v1/preferences", response_model=UserPreferences, tags=["Preferences"])
def update_user_preferences(prefs: UserPreferences, request: Request) -> UserPreferences:
    store, _, openid = get_runtime(request)
    return store.save_preferences(openid, prefs)


@app.get("/api/v1/location/factor", tags=["Preferences"])
@app.get("/api/v1/location/price-factor", include_in_schema=False)
def get_location_factor(
    lat: float | None = Query(default=None),
    lng: float | None = Query(default=None),
    city: str | None = Query(default=None),
) -> dict[str, Any]:
    city_name = "标准城市生活圈"
    factor = 1.0

    if city:
        c = city.strip()
        if any(k in c for k in ("上海", "深圳")):
            city_name, factor = f"{c}核心生活圈", 1.18
        elif "北京" in c:
            city_name, factor = "北京市生活圈", 1.16
        elif any(k in c for k in ("杭州", "广州", "苏州")):
            city_name, factor = f"{c}生活圈", 1.10
        elif any(k in c for k in ("成都", "重庆", "长沙", "武汉", "西安")):
            city_name, factor = f"{c}生活圈", 0.92
    elif lat is not None and lng is not None:
        if 30.7 <= lat <= 31.9 and 120.8 <= lng <= 122.2:
            city_name, factor = "上海生活圈", 1.18
        elif 39.4 <= lat <= 41.1 and 115.4 <= lng <= 117.5:
            city_name, factor = "北京生活圈", 1.16
        elif 22.4 <= lat <= 22.9 and 113.7 <= lng <= 114.6:
            city_name, factor = "深圳生活圈", 1.18
        elif 22.9 <= lat <= 23.6 and 113.0 <= lng <= 113.8:
            city_name, factor = "广州生活圈", 1.10
        elif 29.8 <= lat <= 30.6 and 119.8 <= lng <= 120.6:
            city_name, factor = "杭州生活圈", 1.12
        elif 30.3 <= lat <= 31.0 and 103.7 <= lng <= 104.5:
            city_name, factor = "成都生活圈", 0.92

    return {
        "city_name": city_name,
        "city_factor": factor,
        "city_tier_factor": factor,
    }


# ==================== Meal Planning, Timeline & Grocery ====================

@app.post("/api/v1/plans/generate", response_model=MealPlanResponse, tags=["Core Engine"])
@app.post("/api/v1/meal-plans/generate", response_model=MealPlanResponse, include_in_schema=False)
def api_generate_plan(req: MealPlanRequest, request: Request) -> MealPlanResponse:
    store, _, openid = get_runtime(request)
    return generate_plan(req, store, openid=openid)


@app.post("/api/v1/plans/swap", response_model=PlannedDish, tags=["Core Engine"])
@app.post("/api/v1/meal-plans/swap", response_model=PlannedDish, include_in_schema=False)
def api_swap_dish(req: SwapDishRequest, request: Request) -> PlannedDish:
    store, _, _ = get_runtime(request)
    return swap_dish(req, store)


@app.post("/api/v1/timeline", response_model=OrchestratedTimelineResponse, tags=["Core Engine"])
@app.post("/api/v1/cooking/timeline", response_model=OrchestratedTimelineResponse, include_in_schema=False)
def api_build_timeline(req: TimelineRequest, request: Request) -> OrchestratedTimelineResponse:
    store, _, _ = get_runtime(request)
    return build_timeline(req, store)


@app.post("/api/v1/grocery", response_model=GroceryListResponse, tags=["Core Engine"])
@app.post("/api/v1/grocery-list/merge", response_model=GroceryListResponse, include_in_schema=False)
def api_merge_grocery(req: GroceryListRequest, request: Request) -> GroceryListResponse:
    store, _, _ = get_runtime(request)
    return merge_grocery(req, store)


# ==================== Cooking Logs ====================

@app.get("/api/v1/logs", response_model=CookingLogSummary, tags=["Cooking Logs"])
def get_cooking_logs(request: Request) -> CookingLogSummary:
    store, _, openid = get_runtime(request)
    return store.get_cooking_summary(openid)


@app.post("/api/v1/logs", response_model=CookingLog, tags=["Cooking Logs"])
def add_cooking_log(log_in: CookingLogCreate, request: Request) -> CookingLog:
    store, _, openid = get_runtime(request)
    return store.add_cooking_log(openid, log_in)


# ==================== LLM Gateway & AI Chef ====================

@app.get("/api/v1/llm/config", response_model=LLMConfigStatus, tags=["LLM Gateway"])
def get_llm_config(request: Request) -> LLMConfigStatus:
    _, llm, _ = get_runtime(request)
    return llm.get_status()


@app.put("/api/v1/llm/config", response_model=LLMConfigStatus, tags=["LLM Gateway"])
def update_llm_config(cfg: LLMConfigUpdate, request: Request) -> LLMConfigStatus:
    store, llm, _ = get_runtime(request)
    return llm.update_config(cfg, store=store)


@app.get("/api/v1/llm/pools", tags=["LLM Gateway"])
def get_llm_pools(request: Request) -> dict[str, Any]:
    _, llm, _ = get_runtime(request)
    return llm.get_pools_status()


@app.post("/api/v1/ai/inspire", response_model=AIInspireResponse, tags=["AI Chef"])
def ai_inspire(req: AIInspireRequest, request: Request) -> AIInspireResponse:
    store, llm, openid = get_runtime(request)
    return llm.inspire_meal_plan(req, store=store, openid=openid)


@app.post("/api/v1/ai/fridge-recipe", response_model=AIFridgeRecipeResponse, tags=["AI Chef"])
def ai_fridge_recipe(req: AIFridgeRecipeRequest, request: Request) -> AIFridgeRecipeResponse:
    store, llm, _ = get_runtime(request)
    return llm.create_fridge_recipe(req, store=store)


@app.post("/api/v1/ai/ask", response_model=AIChefAskResponse, tags=["AI Chef"])
def ai_ask_chef(req: AIChefAskRequest, request: Request) -> AIChefAskResponse:
    store, llm, _ = get_runtime(request)
    return llm.ask_chef(req, store=store)
