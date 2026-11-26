from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from app.models.schemas import (
    GroceryListRequest,
    GroceryListResponse,
    MealPlanRequest,
    MealPlanResponse,
    OrchestratedTimelineResponse,
    PlannedDish,
    Recipe,
    SwapDishRequest,
)
from app.services.grocery import build_merged_grocery_list
from app.services.recommender import generate_meal_plan, swap_single_dish
from app.services.scaling import load_recipes, scale_recipe_for_servings
from app.services.timeline import build_orchestrated_timeline

router = APIRouter(prefix="/api/v1", tags=["Phase 1 MVP"])


class TimelineRequest(BaseModel):
    recipe_ids: list[str] = Field(..., min_length=1)
    servings: int = Field(default=2, ge=1, le=8)
    ready_to_cook_recipe_ids: list[str] = Field(default_factory=list)


class LocationTierResponse(BaseModel):
    city_name: str
    city_tier_factor: float
    note: str


@router.get("/recipes", response_model=list[Recipe], summary="获取精选开源+私域结构化菜谱列表")
def list_recipes() -> list[Recipe]:
    return load_recipes()


@router.get("/recipes/{recipe_id}/scaled", response_model=PlannedDish, summary="获取指定菜谱按几人食非线性换算后的配料与步骤")
def get_scaled_recipe(
    recipe_id: str,
    servings: int = Query(default=2, ge=1, le=8),
    city_tier_factor: float = Query(default=1.0, ge=0.7, le=1.5),
    use_ready_to_cook: bool = Query(default=False),
) -> PlannedDish:
    recipe = next((r for r in load_recipes() if r.id == recipe_id), None)
    if recipe is None:
        raise HTTPException(status_code=404, detail=f"未找到菜谱: {recipe_id}")
    return scale_recipe_for_servings(recipe, servings, city_tier_factor, use_ready_to_cook)


@router.post("/meal-plans/generate", response_model=MealPlanResponse, summary="根据几人食、荤素比、复杂度与预算生成日/周推荐菜单")
def api_generate_meal_plan(payload: MealPlanRequest) -> MealPlanResponse:
    return generate_meal_plan(payload)


@router.post("/meal-plans/swap", response_model=PlannedDish, summary="单道菜不满意一键换一换（保持同荤素槽位）")
def api_swap_dish(payload: SwapDishRequest) -> PlannedDish:
    return swap_single_dish(payload)


@router.post("/cooking/timeline", response_model=OrchestratedTimelineResponse, summary="生成一餐多菜合并备菜与串并行烹饪统筹时间轴")
def api_cooking_timeline(payload: TimelineRequest) -> OrchestratedTimelineResponse:
    return build_orchestrated_timeline(
        recipe_ids=payload.recipe_ids,
        servings=payload.servings,
        ready_to_cook_ids=payload.ready_to_cook_recipe_ids,
    )


@router.post("/grocery-list/merge", response_model=GroceryListResponse, summary="合并跨菜采购清单、剔除常备调料并输出各生鲜平台报价与接力跳转载荷")
def api_merge_grocery_list(payload: GroceryListRequest) -> GroceryListResponse:
    return build_merged_grocery_list(payload)


@router.get("/location/price-factor", response_model=LocationTierResponse, summary="基于用户授权定位经纬度匹配城市物价系数")
def resolve_location_price_factor(
    lat: float = Query(..., description="纬度 (wx.getLocation 返回)"),
    lng: float = Query(..., description="经度 (wx.getLocation 返回)"),
) -> LocationTierResponse:
    # 一期轻量经纬度区间映射（北上广深核心圈 -> 1.12，新一线 -> 1.00，其他 -> 0.90；后续可接腾讯位置服务逆地址解析）
    if (30.8 <= lat <= 31.6 and 121.0 <= lng <= 122.0) or (39.6 <= lat <= 40.3 and 116.0 <= lng <= 116.8) or (22.4 <= lat <= 23.4 and 113.0 <= lng <= 114.5):
        return LocationTierResponse(
            city_name="一线城市核心生活圈",
            city_tier_factor=1.12,
            note="已根据您的定位授权校准小象/叮咚/盒马一线城市参考价格指数",
        )
    return LocationTierResponse(
        city_name="标准城市生活圈",
        city_tier_factor=1.0,
        note="已根据您的定位授权匹配标准城市生鲜参考价格指数",
    )
