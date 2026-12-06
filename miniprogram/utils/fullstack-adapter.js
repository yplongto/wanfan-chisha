const { ingredientSummary } = require('./ingredients')
const { AVOID_CATEGORY_PATTERNS, parseTasteAvoidText } = require('./onboarding')
const { checkoutTarget, money } = require('./shopping')

const categoryLabels = { meat: '荤菜', mixed: '荤素搭配', veg: '素菜', soup: '汤煲', staple: '主食' }
const shoppingPlatforms = new Set(['xiaoxiang', 'dingdong', 'hema', 'pupu', 'qixian', 'duoduo'])
const list = value => Array.isArray(value) ? value : []
const text = value => typeof value === 'string' ? value.trim() : ''
const uniqueTexts = values => [...new Set(values.map(text).filter(Boolean))]
const priceText = cents => '¥' + money(cents)
const platformId = value => value === 'elephant' ? 'xiaoxiang' : text(value)
const platformIds = values => [...new Set(list(values).map(platformId).filter(id => shoppingPlatforms.has(id)))]

function number(value, fallback = 0) {
  if (typeof value !== 'number' && !text(value)) return fallback
  const parsed = Number(value)
  return Number.isFinite(parsed) ? parsed : fallback
}

function boundedInt(value, min, max, fallback) {
  return Math.min(max, Math.max(min, Math.round(number(value, fallback))))
}

function hashSeedToInt(seed) {
  const value = String(seed ?? '')
  let hash = 2166136261
  for (let i = 0; i < value.length; i += 1) {
    hash = Math.imul(hash ^ value.charCodeAt(i), 16777619)
  }
  return hash >>> 0
}

function yuanToCents(yuan) {
  const value = number(yuan)
  const amount = Math.abs(value)
  const cents = Math.round((amount + Number.EPSILON * amount) * 100)
  return Number.isSafeInteger(cents) && cents ? Math.sign(value) * cents : 0
}

function unitLabel(unit) {
  if (unit === 'g') return '克'
  if (unit === 'kg') return '千克'
  if (unit === 'ml') return '毫升'
  if (unit === 'l') return '升'
  return text(unit)
}

function adaptIngredient(item) {
  return {
    ingredientId: text(item.ingredient_id), name: text(item.name), category: text(item.category),
    amount: number(item.scaled_amount ?? item.amount), unit: unitLabel(item.unit),
    costCents: yuanToCents(item.estimated_cost), inFridge: item.in_fridge === true,
    pantry: item.is_pantry_staple === true, optional: item.is_optional === true,
    substitutes: list(item.substitutes)
  }
}

function adaptStep(step) {
  return {
    text: text(step.instruction), phase: step.is_marinate ? 'marinate' : text(step.phase),
    minutes: number(step.duration_minutes), timer: number(step.timer_seconds)
  }
}

function adaptDish(recipe) {
  const backendRecipeId = text(recipe.recipe_id ?? recipe.id)
  const ingredients = list(recipe.scaled_ingredients ?? recipe.ingredients).map(adaptIngredient)
  const steps = list(recipe.steps).map(adaptStep)
  const tips = text(recipe.tips)
  const notes = steps.map((step, index) => `${index + 1}. ${step.text}`)
  if (tips) notes.push(tips)
  const category = text(recipe.category)
  const referenceCost = list(recipe.ingredients).reduce((sum, item) => sum + number(item.amount) * number(item.ref_price_per_unit), 0)
  const costCents = yuanToCents(recipe.estimated_dish_cost ?? recipe.cheapest_dish_cost ?? referenceCost)
  const fridgeNames = list(recipe.fridge_matched_names ?? recipe.fridge_matched_items)
  const dish = {
    id: backendRecipeId, recipeId: backendRecipeId, backendRecipeId,
    title: text(recipe.name), cuisine: text(recipe.cuisine), photo: '', category,
    categoryLabel: Object.hasOwn(categoryLabels, category) ? categoryLabels[category] : category, catalogCategory: text(recipe.catalog_category),
    tags: list(recipe.flavor_tags), dietaryTags: list(recipe.dietary_tags),
    complexity: Math.max(number(recipe.prep_complexity), number(recipe.cook_complexity)),
    difficultyLabel: text(recipe.difficulty_label), tasteScore: number(recipe.taste_score),
    notes: notes.join('\n'), tips, steps, ingredients, hint: ingredientSummary(ingredients),
    costCents, priceText: priceText(costCents),
    servings: number(recipe.servings ?? recipe.base_servings, 2), baseServings: number(recipe.base_servings, 2),
    totalMinutes: number(recipe.total_minutes ?? recipe.total_time_minutes, steps.reduce((sum, step) => sum + step.minutes, 0)),
    lunchboxFriendly: recipe.lunchbox_friendly === true,
    caloriesPerServing: number(recipe.calories_per_serving ?? recipe.calories_per_base_serving),
    totalCalories: number(recipe.total_calories), estimatedProteinGrams: number(recipe.estimated_protein_grams),
    fridgeNames, fridgeMatches: fridgeNames.length, fridgeCoverageRatio: number(recipe.fridge_coverage_ratio),
    sourceLabel: text(recipe.source_label), sourceType: text(recipe.source_type), sourceUrl: text(recipe.source_url),
    familyTip: text(recipe.family_tip), wokWarning: text(recipe.wok_warning), seasonalTag: text(recipe.seasonal_tag),
    cheapestPlatformId: platformId(recipe.cheapest_platform_id), cheapestPlatformName: text(recipe.cheapest_platform_name)
  }
  const ready = recipe.ready_to_cook
  if (ready?.sku_keyword) {
    const packs = Math.ceil(dish.servings / dish.baseServings)
    dish.quickPack = {
      keyword: ready.sku_keyword, packs, amount: packs, unit: '包',
      priceText: priceText(yuanToCents(number(ready.estimated_price) * packs)),
      selected: recipe.use_ready_to_cook === true
    }
  }
  return dish
}

function adaptRecipeListItem(recipe) {
  return {
    ...adaptDish(recipe),
    valueScore: number(recipe.value_score), valueLabel: text(recipe.value_label),
    socialRatings: list(recipe.social_ratings).map(rating => ({
      source: rating.source, sourceName: rating.source_name, score: rating.score,
      heatLabel: rating.heat_label, highlightTag: rating.highlight_tag
    }))
  }
}

function adaptRecipeDetail(detail) {
  return {
    ...adaptDish(detail),
    platformRatings: list(detail.platform_ratings).map(({ platform, score, badge, reason }) => ({ platform, score, badge, reason }))
  }
}

function adaptWeeklyBudget(summary) {
  if (!summary) return null
  return {
    totalDays: summary.total_days, totalDishes: summary.total_dishes, uniqueCuisinesCount: summary.unique_cuisines_count,
    cuisineVarietyLabel: summary.cuisine_variety_label, bestPlatformName: summary.best_platform_name,
    estimatedWeekCheckoutTotalCents: yuanToCents(summary.estimated_week_checkout_total),
    estimatedPerMealCostCents: yuanToCents(summary.estimated_per_meal_cost),
    estimatedPerPersonPerMealCents: yuanToCents(summary.estimated_per_person_per_meal),
    estimatedSavingsVsTakeoutCents: yuanToCents(summary.estimated_savings_vs_takeout),
    buyNowCount: summary.buy_now_count, buyNowTotalCents: yuanToCents(summary.buy_now_total), buyNowPreview: list(summary.buy_now_preview),
    midweekTopupCount: summary.midweek_topup_count, midweekTopupTotalCents: yuanToCents(summary.midweek_topup_total),
    midweekTopupPreview: list(summary.midweek_topup_preview), weeklySharePlanText: summary.weekly_share_plan_text,
    dailyEstimates: list(summary.daily_estimates).map(day => ({
      recipeDay: day.day_index, label: day.day_label, dishNames: list(day.dish_names),
      costCents: yuanToCents(day.estimated_cost), totalMinutes: day.total_minutes
    }))
  }
}

function adaptPlanResponse(planRes, fallbackMeta = {}) {
  const budgetCents = yuanToCents(fallbackMeta.budget ?? fallbackMeta.budget_per_meal)
  const days = list(planRes.days).map((day, index) => {
    const dayIndex = number(day.day_index, index)
    const recipeDay = dayIndex + 1
    const id = `dinner-${recipeDay}`
    const dishes = list(day.dishes).map((dish, dishIndex) => ({ ...adaptDish(dish), id: `${id}-dish-${dishIndex + 1}`, recipeDay }))
    const costCents = day.total_estimated_cost == null
      ? dishes.reduce((sum, dish) => sum + dish.costCents, 0) : yuanToCents(day.total_estimated_cost)
    return {
      id, dayIndex, label: text(day.day_label) || (index === 0 ? '今日晚餐' : `第 ${recipeDay} 天`), dishes,
      costCents, costText: priceText(costCents), overBudget: budgetCents > 0 && costCents > budgetCents,
      costPerPersonCents: yuanToCents(day.cost_per_person), totalCalories: day.total_calories,
      caloriesPerPerson: day.calories_per_person, serialMinutes: day.serial_time_minutes,
      orchestratedMinutes: day.orchestrated_time_minutes, fridgeHits: list(day.fridge_hits),
      algorithmSummary: text(day.algorithm_summary), weatherContext: text(day.weather_context)
    }
  })
  return {
    days, mode: planRes.mode ?? fallbackMeta.mode ?? 'daily', servings: planRes.servings ?? fallbackMeta.servings ?? 2,
    appliedPreset: planRes.applied_preset ?? null,
    totalCostCents: planRes.total_estimated_cost == null ? days.reduce((sum, day) => sum + day.costCents, 0) : yuanToCents(planRes.total_estimated_cost),
    weeklyBudgetSummary: adaptWeeklyBudget(planRes.weekly_budget_summary)
  }
}

function adaptTakeoutComparison(comparison) {
  if (!comparison) return null
  return {
    selfCookCostCents: yuanToCents(comparison.self_cook_cost), estimatedTakeoutCostCents: yuanToCents(comparison.estimated_takeout_cost),
    savedVsTakeoutCents: yuanToCents(comparison.saved_vs_takeout), savedPct: comparison.saved_pct,
    funEquivalent: comparison.fun_equivalent, selfCookCalories: comparison.self_cook_calories,
    estimatedTakeoutCalories: comparison.estimated_takeout_calories
  }
}

function adaptBlindBoxResponse(res) {
  return {
    theme: res.theme, themeLabel: res.theme_label, servings: res.servings, dishes: list(res.dishes).map(adaptDish),
    budgetCents: yuanToCents(res.budget), withinBudget: res.within_budget === true,
    budgetRemainingCents: yuanToCents(res.budget_remaining), funTagline: res.fun_tagline,
    cheapestPlatformId: platformId(res.cheapest_platform_id), cheapestPlatformName: res.cheapest_platform_name,
    cheapestPayableTotalCents: yuanToCents(res.cheapest_payable_total), savingsVsHighestCents: yuanToCents(res.savings_vs_highest_platform),
    takeoutComparison: adaptTakeoutComparison(res.takeout_comparison)
  }
}

function adaptBudgetOptimizeResponse(res) {
  return {
    city: res.city, servings: res.servings,
    currentRecipeIds: list(res.current_recipe_ids), optimizedRecipeIds: list(res.optimized_recipe_ids),
    currentPayableTotalCents: yuanToCents(res.current_payable_total), optimizedPayableTotalCents: yuanToCents(res.optimized_payable_total),
    estimatedSavingsCents: yuanToCents(res.estimated_savings), savingsPercent: res.savings_percent,
    currentPackCount: res.current_pack_count, optimizedPackCount: res.optimized_pack_count, packsSaved: res.packs_saved,
    currentBestPlatformName: res.current_best_platform_name, optimizedBestPlatformName: res.optimized_best_platform_name,
    sharedIngredientsReused: list(res.shared_ingredients_reused), alreadyOptimal: res.already_optimal === true, summaryNote: res.summary_note,
    swaps: list(res.swaps).map(swap => ({
      fromRecipeId: swap.from_recipe_id, fromName: swap.from_name, backendRecipeId: swap.to_recipe_id,
      toRecipeId: swap.to_recipe_id, toName: swap.to_name, toCuisine: swap.to_cuisine, toTotalMinutes: swap.to_total_minutes,
      sharedIngredients: list(swap.shared_ingredients), reason: swap.swap_reason
    }))
  }
}

function platformValues(values, convert) {
  return Object.fromEntries(Object.entries(values || {}).filter(([key]) => key !== 'elephant' || !Object.hasOwn(values, 'xiaoxiang'))
    .map(([key, value]) => [platformId(key), convert(value)]))
}

function adaptGroceryItem(item) {
  const name = text(item.name)
  const unit = unitLabel(item.unit)
  const totalAmount = number(item.total_amount)
  const deductedAmount = number(item.fridge_deducted_amount)
  const stockCovered = item.in_fridge === true
  const sourceTitles = list(item.used_in_dishes)
  return {
    key: JSON.stringify([name, unit]), ingredientId: text(item.ingredient_id), name, unit,
    amount: stockCovered ? null : totalAmount, quantity: totalAmount ? `${totalAmount}${unit}` : '适量',
    deducted: deductedAmount ? `${deductedAmount}${unit}` : '', stockCovered, inFridge: stockCovered || deductedAmount > 0,
    pantry: item.is_pantry_staple === true, optional: item.is_optional === true,
    sourceTitles, sourceLabel: sourceTitles.join(' · '), category: item.category,
    estimate: yuanToCents(item.estimated_cost), estimatedPackCostCents: yuanToCents(item.estimated_pack_cost),
    packsNeeded: item.packs_needed, packLabel: item.pack_label, priceSource: item.price_source, searchKeyword: item.search_keyword,
    substitutes: list(item.substitutes), substitutedFrom: item.substituted_from, buyBatch: item.buy_batch,
    aisleId: item.aisle_id, aisleLabel: item.aisle_label, aisleOrder: item.aisle_order,
    storageTip: item.storage_tip, unitPriceLabel: item.unit_price_label,
    platformPackCostsCents: platformValues(item.platform_pack_costs, yuanToCents),
    cheapestPlatformId: platformId(item.cheapest_platform_id), cheapestPlatformName: item.cheapest_platform_name
  }
}

function configuredTarget(targets, id) {
  if (Object.hasOwn(targets, id)) return checkoutTarget(targets[id])
  return id === 'xiaoxiang' && Object.hasOwn(targets, 'elephant') ? checkoutTarget(targets.elephant) : null
}

function adaptBestBuyStrategy(strategy, targets) {
  if (!strategy) return null
  return {
    mode: strategy.recommended_mode, headline: strategy.headline, reason: strategy.reason,
    bestSinglePlatformId: platformId(strategy.best_single_platform_id), bestSinglePlatformName: strategy.best_single_platform_name,
    bestSinglePayableTotalCents: yuanToCents(strategy.best_single_payable_total),
    highestSinglePayableTotalCents: yuanToCents(strategy.highest_single_payable_total), savingsVsHighestCents: yuanToCents(strategy.savings_vs_highest),
    splitTotalPayableCents: yuanToCents(strategy.split_total_payable), splitSavesVsSingleCents: yuanToCents(strategy.split_saves_vs_single),
    nextDayPlatformId: platformId(strategy.next_day_platform_id), nextDayPlatformName: strategy.next_day_platform_name,
    nextDayPayableTotalCents: yuanToCents(strategy.next_day_payable_total), nextDayExtraSavingsCents: yuanToCents(strategy.next_day_extra_savings),
    splitLegs: list(strategy.split_legs).map(leg => {
      const key = platformId(leg.platform_id)
      return {
        key, name: leg.platform_name, target: configuredTarget(targets, key),
        itemNames: list(leg.item_names), clipboardText: leg.clipboard_text,
        goodsCents: yuanToCents(leg.estimated_checkout_basket_total), feeCents: yuanToCents(leg.delivery_fee),
        totalCents: yuanToCents(leg.estimated_checkout_payable_total), freeShippingGapCents: yuanToCents(leg.free_shipping_gap),
        relayInstruction: leg.relay_instruction
      }
    })
  }
}

function adaptGroceryResponse(res, platformTargets = {}) {
  const bestBuyStrategy = adaptBestBuyStrategy(res.best_buy_strategy, platformTargets)
  const platformQuotes = list(res.platform_quotes).map(quote => {
    const key = platformId(quote.platform_id)
    const totalCents = yuanToCents(quote.estimated_checkout_payable_total ?? quote.estimated_payable_total)
    const available = quote.is_covered_in_city !== false && quote.is_disabled !== true
    const complete = available && quote.covers_full_order !== false
    const best = complete && key === bestBuyStrategy?.bestSinglePlatformId
    return {
      key, name: quote.platform_name, target: available ? configuredTarget(platformTargets, key) : null,
      totalCents, goodsCents: yuanToCents(quote.estimated_checkout_basket_total ?? quote.estimated_basket_total),
      freeShippingGapCents: yuanToCents(quote.checkout_free_shipping_gap ?? quote.free_shipping_gap),
      price: complete ? priceText(totalCents) : '—', best, complete, available,
      caption: best ? '最省' : text(quote.coverage_note) || text(quote.relay_instruction),
      pricing_mode: quote.pricing_mode, deliveryEtaLabel: quote.delivery_eta_label, fulfillmentMode: quote.fulfillment_mode,
      calibratedItemCount: quote.calibrated_item_count, totalBuyItemCount: quote.total_buy_item_count,
      couponDiscountCents: yuanToCents(quote.coupon_discount_amount), benefitSummary: quote.benefit_summary,
      dishQuotes: list(quote.dish_quotes).map(dish => ({
        backendRecipeId: dish.recipe_id, title: dish.dish_name,
        usageCostCents: yuanToCents(dish.estimated_usage_cost), checkoutCostCents: yuanToCents(dish.estimated_checkout_cost)
      }))
    }
  })
  const wetMarket = res.wet_market_benchmark
  return {
    servings: res.servings, items: list(res.items).map(adaptGroceryItem), pantryStaplesFolded: list(res.pantry_staples_folded).map(adaptGroceryItem),
    readyToCookItems: list(res.ready_to_cook_items).map(item => ({
      keyword: item.sku_keyword, estimatedPriceCents: yuanToCents(item.estimated_price), platforms: list(item.platforms), savesMinutes: item.saves_minutes
    })),
    platformQuotes, bestBuyStrategy, takeoutComparison: adaptTakeoutComparison(res.takeout_comparison),
    clipboardSummaryText: res.clipboard_summary_text, shareBattleReportText: res.share_battle_report_text,
    estimatedIngredientsTotalCents: yuanToCents(res.estimated_ingredients_total), estimatedCheckoutTotalCents: yuanToCents(res.estimated_checkout_total),
    savedByFridgeCents: yuanToCents(res.saved_by_fridge_amount), substitutionSavingsCents: yuanToCents(res.applied_substitutions_savings),
    pricing_disclaimer: res.pricing_disclaimer, calibratedItemsCount: res.calibrated_items_count,
    locationSummary: res.location_summary, marketIndexNote: res.market_index_note,
    dishCostBreakdowns: list(res.dish_cost_breakdowns).map(dish => ({
      backendRecipeId: dish.recipe_id, title: dish.dish_name, servings: dish.servings,
      usageCostCents: yuanToCents(dish.usage_cost), checkoutCostCents: yuanToCents(dish.checkout_cost),
      fridgeSavedCents: yuanToCents(dish.fridge_saved), calibratedItemsCount: dish.calibrated_items_count,
      ingredients: list(dish.ingredients).map(item => ({
        ingredientId: item.ingredient_id, name: item.name, amount: item.amount, unit: unitLabel(item.unit),
        usageCostCents: yuanToCents(item.usage_cost), packCostCents: yuanToCents(item.pack_cost), packLabel: item.pack_label,
        inFridge: item.in_fridge === true, priceSource: item.price_source
      }))
    })),
    wetMarketBenchmark: wetMarket ? {
      looseWeightTotalCents: yuanToCents(wetMarket.loose_weight_total), bestInstantPayableTotalCents: yuanToCents(wetMarket.best_instant_payable_total),
      savesVsBestInstantCents: yuanToCents(wetMarket.saves_vs_best_instant), worthWalking: wetMarket.worth_walking === true,
      advice: wetMarket.advice, tip: wetMarket.tip
    } : null,
    procurementBatches: list(res.procurement_batches).map(batch => ({
      id: batch.batch_id, title: batch.title, subtitle: batch.subtitle, itemNames: list(batch.item_names),
      estimatedCheckoutTotalCents: yuanToCents(batch.estimated_checkout_total), recommendedChannelHint: batch.recommended_channel_hint,
      items: list(batch.items).map(item => ({
        ingredientId: item.ingredient_id, name: item.name, amount: item.amount, unit: unitLabel(item.unit),
        packsNeeded: item.packs_needed, estimatedPackCostCents: yuanToCents(item.estimated_pack_cost)
      }))
    }))
  }
}

function adaptCitiesByRegion(cities) {
  const groups = new Map()
  for (const city of list(cities)) {
    const region = text(city.region) || '其他'
    if (!groups.has(region)) groups.set(region, { region, cities: [] })
    groups.get(region).cities.push({
      code: city.code, name: city.name, region, lat: city.lat, lng: city.lng, cityFactor: city.city_factor,
      platformMultipliers: platformValues(city.platform_multipliers, number), strengthNote: city.strength_note
    })
  }
  return [...groups.values()]
}

function adaptPriceRadar(res) {
  return {
    city: res.city, month: res.month, calibratedCount: res.calibrated_count, disclaimer: res.disclaimer,
    items: list(res.items).map(item => ({
      name: item.ingredient_name, signalType: item.signal_type, signalBadge: item.signal_badge,
      currentPackPriceCents: yuanToCents(item.current_pack_price), referenceHighPriceCents: yuanToCents(item.reference_high_price),
      dropAmountCents: yuanToCents(item.drop_amount), dropPercent: item.drop_percent,
      packLabel: item.pack_label, unitPriceLabel: item.unit_price_label, isCalibrated: item.is_calibrated === true,
      cheapestPlatformId: platformId(item.cheapest_platform_id), cheapestPlatformName: item.cheapest_platform_name,
      trendPointsCents: list(item.trend_points).map(yuanToCents), recommendedRecipeIds: list(item.recommended_recipe_ids),
      recommendedRecipeNames: list(item.recommended_recipe_names), tip: item.tip
    }))
  }
}

function adaptTimelineResponse(res) {
  return {
    servings: res.servings, dishCount: res.dish_count, serialTotalMinutes: res.serial_total_minutes,
    orchestratedTotalMinutes: res.orchestrated_total_minutes, savedMinutes: res.saved_minutes,
    keepScreenOnRecommended: res.keep_screen_on_recommended === true,
    nodes: list(res.nodes).map(node => ({
      order: node.order, startMinute: node.start_minute, endMinute: node.end_minute, phase: node.phase, phaseLabel: node.phase_label,
      backendRecipeId: node.recipe_id, dishName: node.dish_name, action: node.action, parallelHint: node.parallel_hint, timer: number(node.timer_seconds)
    }))
  }
}

function adaptSavingsReport(res) {
  return {
    days: res.days, weeklyMeals: res.weekly_meals, weeklySpentCents: yuanToCents(res.weekly_spent), weeklySavedCents: yuanToCents(res.weekly_saved),
    monthlyMeals: res.monthly_meals, monthlySpentCents: yuanToCents(res.monthly_spent), monthlySavedCents: yuanToCents(res.monthly_saved),
    avgCostPerMealCents: yuanToCents(res.avg_cost_per_meal), funHeadline: res.fun_headline,
    dailyPoints: list(res.daily_points).map(point => ({
      date: point.date, label: point.label, meals: point.meals, selfCookCostCents: yuanToCents(point.self_cook_cost),
      estimatedTakeoutCostCents: yuanToCents(point.estimated_takeout_cost), savedAmountCents: yuanToCents(point.saved_amount)
    })),
    topCookedDishes: list(res.top_cooked_dishes).map(dish => ({ dishName: dish.dish_name, count: dish.count, avgRating: dish.avg_rating }))
  }
}

function locationFields(input) {
  const cityTierFactor = number(input.cityTierFactor ?? input.cityFactor, 1)
  return {
    menu_id: text(input.menuId) || undefined, city: text(input.city || input.area) || undefined,
    poi_name: text(input.poiName) || undefined, district: text(input.district) || undefined,
    lat: number(input.lat, null) ?? undefined, lng: number(input.lng, null) ?? undefined,
    city_tier_factor: Math.max(0.7, Math.min(1.5, cityTierFactor))
  }
}

function pantryNames(input) {
  return uniqueTexts([...list(input.pantryIngredients), ...list(input.fridgeNames), ...list(input.priorityFridgeNames)])
}

function buildGeneratePlanPayload(plannerState = {}, options = {}) {
  const input = { ...(plannerState.planOptions || plannerState), ...options }
  const mode = input.mode === 'weekly' ? 'weekly' : 'daily'
  const rawRatio = number(input.meatRatio, 50)
  const budget = number(input.budget)
  const parsed = parseTasteAvoidText(input.tasteAvoidText)
  const avoids = [...list(input.avoidKeywords), ...list(input.avoidIngredients), ...list(input.excludedIngredients), ...parsed.avoidKeywords]
    .map(item => text(item).replace(/^不吃/, '').trim()).filter(item => item !== '无忌口')
  if (input.avoidSpicy || parsed.avoidSpicy) avoids.push('辣椒', '小米辣', '泡椒', '剁椒', '尖椒', '杭椒', '花椒', '藤椒')
  if (input.excludeSeafood || parsed.excludeSeafood) avoids.push('海鲜')
  const excluded = avoids.flatMap(item => Object.hasOwn(AVOID_CATEGORY_PATTERNS, item) ? AVOID_CATEGORY_PATTERNS[item].source.split('|') : [item])
  return {
    ...locationFields(input),
    mode, days: mode === 'weekly' ? boundedInt(input.days, 1, 7, 5) : 1, servings: boundedInt(input.servings, 1, 8, 2),
    meat_ratio: rawRatio < 0 ? 0.5 : Math.min(100, rawRatio) / 100,
    max_prep_complexity: boundedInt(input.maxPrepComplexity ?? input.maxComp, 1, 5, 3),
    max_cook_complexity: boundedInt(input.maxCookComplexity ?? input.maxComp, 1, 5, 3),
    budget_per_meal: budget > 0 ? budget : null, lunchbox_only: input.lunchboxOnly === true, fridge_only: input.fridgeOnly === true,
    pantry_ingredients: pantryNames(input), preferred_flavors: uniqueTexts([...list(input.flavors), input.flavor, ...parsed.flavors]),
    excluded_ingredients: uniqueTexts(excluded), liked_recipe_ids: uniqueTexts(list(input.likedRecipeIds)),
    preset_id: text(input.presetId) || undefined, dietary_goal: text(input.dietaryGoal) || undefined,
    weather_temp_c: number(input.weatherTempC, null) ?? undefined,
    variation_seed: input.seed == null ? undefined : hashSeedToInt(input.seed)
  }
}

function buildGroceryPayload(dishes, options = {}) {
  const selected = list(dishes).map((dish, index) => ({ dish, index, id: text(dish?.backendRecipeId) })).filter(entry => entry.id)
  const recipeIds = selected.map(entry => entry.id)
  const readyIds = new Set(list(options.readyToCookRecipeIds))
  const recipeDays = selected.map(({ dish, index, id }) => boundedInt(options.recipeDays?.[index] ?? options.recipeDayMap?.[id] ?? dish.recipeDay, 1, 7, 1))
  const planDays = boundedInt(options.planDays, 1, 7, Math.max(1, ...recipeDays))
  const coupons = platformValues(options.platformCoupons, value => number(value, NaN))
  return {
    ...locationFields(options),
    recipe_ids: recipeIds, servings: boundedInt(options.servings ?? selected[0]?.dish.servings, 1, 8, 2),
    plan_days: planDays, ...(planDays > 1 ? { recipe_days: recipeDays } : {}),
    ready_to_cook_recipe_ids: [...new Set(selected.filter(({ dish, id }) => dish.quickPack?.selected || readyIds.has(id)).map(entry => entry.id))],
    exclude_pantry_staples: options.excludePantryStaples !== false, include_next_day: options.includeNextDay !== false,
    disabled_platforms: platformIds(options.disabledPlatforms), preferred_platforms: platformIds(options.preferredPlatforms),
    member_platforms: platformIds(options.memberPlatforms),
    platform_coupons: Object.fromEntries(Object.entries(coupons).filter(([id, value]) => shoppingPlatforms.has(id) && value >= 0 && value <= 50)),
    pantry_ingredients: pantryNames(options), excluded_ingredient_ids: uniqueTexts(list(options.excludedIngredientIds)),
    ingredient_substitutions: options.ingredientSubstitutions || {}, lunchbox_only: options.lunchboxOnly === true
  }
}

module.exports = {
  hashSeedToInt,
  yuanToCents,
  adaptRecipeListItem,
  adaptRecipeDetail,
  adaptPlanResponse,
  adaptBlindBoxResponse,
  adaptBudgetOptimizeResponse,
  adaptGroceryResponse,
  adaptCitiesByRegion,
  adaptPriceRadar,
  adaptTimelineResponse,
  adaptSavingsReport,
  buildGeneratePlanPayload,
  buildGroceryPayload
}
