from __future__ import annotations

import math

from app.config import PLATFORM_PROFILES
from app.models.schemas import (
    GroceryListRequest,
    GroceryListResponse,
    MergedGroceryItem,
    PlatformRelayConfig,
    ReadyToCookOption,
)
from app.services.scaling import load_recipes, scale_recipe_for_servings


def build_merged_grocery_list(req: GroceryListRequest) -> GroceryListResponse:
    """
    智能买菜清单引擎（合规替代落地方案）:
      1. 跨菜品按标准 ingredient_id 自动合并累加非线性换算后的克重
      2. 自动区分【生鲜必买清单】与【厨房常备调料折叠池（支持一键剔除省钱）】
      3. 支持将指定菜品切换为【快手净菜包】直接采购，自动免除该菜零散原料
      4. 输出三大平台参考预估报价、起送凑单差额与剪贴板接力跳转载荷
    """
    recipe_map = {r.id: r for r in load_recipes()}
    rtc_set = set(req.ready_to_cook_recipe_ids)
    excluded_ing_set = set(req.excluded_ingredient_ids)

    merged_bucket: dict[str, MergedGroceryItem] = {}
    ready_to_cook_items: list[ReadyToCookOption] = []
    rtc_total_cost = 0.0

    for rid in req.recipe_ids:
        recipe = recipe_map.get(rid)
        if not recipe:
            continue

        use_rtc = rid in rtc_set and recipe.ready_to_cook is not None
        if use_rtc and recipe.ready_to_cook is not None:
            packs = max(1, math.ceil(req.servings / recipe.base_servings))
            est_price = round(recipe.ready_to_cook.estimated_price * packs * req.city_tier_factor, 2)
            rtc_total_cost += est_price
            ready_to_cook_items.append(
                ReadyToCookOption(
                    sku_keyword=f"{recipe.ready_to_cook.sku_keyword} x{packs}",
                    estimated_price=est_price,
                    platforms=recipe.ready_to_cook.platforms,
                    saves_minutes=recipe.ready_to_cook.saves_minutes,
                )
            )
            continue

        scaled_dish = scale_recipe_for_servings(recipe, req.servings, req.city_tier_factor)
        for ing in scaled_dish.ingredients:
            if ing.ingredient_id in excluded_ing_set:
                continue
            existing = merged_bucket.get(ing.ingredient_id)
            if existing is None:
                amt = ing.scaled_amount
                unit_label = f"{int(amt) if amt.is_integer() else amt}{ing.unit}"
                merged_bucket[ing.ingredient_id] = MergedGroceryItem(
                    ingredient_id=ing.ingredient_id,
                    name=ing.name,
                    category=ing.category,
                    total_amount=amt,
                    unit=ing.unit,
                    is_pantry_staple=ing.is_pantry_staple,
                    is_optional=ing.is_optional,
                    used_in_dishes=[recipe.name],
                    substitutes=list(ing.substitutes),
                    estimated_cost=ing.estimated_cost,
                    search_keyword=f"{ing.name} {unit_label}",
                )
            else:
                new_amt = round(existing.total_amount + ing.scaled_amount, 1)
                existing.total_amount = new_amt
                existing.estimated_cost = round(existing.estimated_cost + ing.estimated_cost, 2)
                existing.is_optional = existing.is_optional and ing.is_optional
                if recipe.name not in existing.used_in_dishes:
                    existing.used_in_dishes.append(recipe.name)
                unit_label = f"{int(new_amt) if new_amt.is_integer() else new_amt}{existing.unit}"
                existing.search_keyword = f"{existing.name} {unit_label}"

    active_items: list[MergedGroceryItem] = []
    pantry_folded: list[MergedGroceryItem] = []

    for item in merged_bucket.values():
        if req.exclude_pantry_staples and item.is_pantry_staple:
            pantry_folded.append(item)
        else:
            active_items.append(item)

    # 按生鲜品类聚合排序，逛超市或搜平台更顺手
    cat_order = {"肉禽蛋": 1, "水产海鲜": 2, "新鲜蔬菜": 3, "豆制品与菌菇": 4, "厨房常备调料": 5}
    active_items.sort(key=lambda x: (cat_order.get(x.category, 9), -x.estimated_cost))

    ingredients_total = round(sum(x.estimated_cost for x in active_items) + rtc_total_cost, 2)

    # 生成一键复制剪贴板纯文本摘要（支持发微信或逐项搜索）
    lines = [f"🛒【几人食光 · 采购清单（{req.servings}人份）】"]
    for rtc in ready_to_cook_items:
        lines.append(f"⚡ [快手净菜] {rtc.sku_keyword} (约¥{rtc.estimated_price})")
    for it in active_items:
        amt_str = f"{int(it.total_amount) if it.total_amount.is_integer() else it.total_amount}{it.unit}"
        opt_tag = "(可选)" if it.is_optional else ""
        lines.append(f"• {it.name}{opt_tag} {amt_str} — 用于:{'/'.join(it.used_in_dishes)}")
    clipboard_summary = "\n".join(lines)

    # 生成小象超市、叮咚买菜、盒马鲜生的预估最终报价与起送凑单提示
    platform_quotes: list[PlatformRelayConfig] = []
    for pf in PLATFORM_PROFILES:
        basket_est = round(ingredients_total * pf.price_multiplier, 2)
        if basket_est <= 0:
            payable = 0.0
            gap = pf.delivery_threshold
        elif basket_est >= pf.delivery_threshold:
            payable = basket_est
            gap = 0.0
        else:
            payable = round(basket_est + pf.base_delivery_fee, 2)
            gap = round(pf.delivery_threshold - basket_est, 2)

        platform_quotes.append(
            PlatformRelayConfig(
                platform_id=pf.platform_id,  # type: ignore[arg-type]
                platform_name=pf.platform_name,
                jump_mode=pf.jump_mode,  # type: ignore[arg-type]
                wx_app_id=pf.wx_app_id,
                wx_path=pf.wx_path,
                delivery_threshold=pf.delivery_threshold,
                base_delivery_fee=pf.base_delivery_fee,
                estimated_basket_total=basket_est,
                estimated_payable_total=payable,
                free_shipping_gap=gap,
                relay_instruction=pf.relay_instruction,
            )
        )

    platform_quotes.sort(key=lambda q: q.estimated_payable_total)

    return GroceryListResponse(
        servings=req.servings,
        items=active_items,
        pantry_staples_folded=pantry_folded,
        ready_to_cook_items=ready_to_cook_items,
        clipboard_summary_text=clipboard_summary,
        estimated_ingredients_total=ingredients_total,
        platform_quotes=platform_quotes,
    )
