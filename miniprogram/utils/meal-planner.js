const { recipes, hzRecipes, allRecipes, getIngredientInfo } = require('./planner-recipes')
const { normalizeIngredients, ingredientSummary } = require('./ingredients')
const { isPantryIngredient } = require('./shopping')
const { AVOID_CATEGORY_PATTERNS, parseTasteAvoidText } = require('./onboarding')

const canonicalName = name => normalizeIngredients([{ name }])[0]?.name || name

const weeklyLabels = ['周一晚餐', '周二晚餐', '周三晚餐', '周四晚餐', '周五晚餐']
const categoryLabels = { meat: '荤菜', mixed: '荤素搭配', veg: '素菜', soup: '汤煲' }
const recipeSlot = category => category === 'soup' || category === 'veg' ? category : 'animal'
const quickPacks = {
  'braised-pork': { keyword: '本帮红烧肉快手菜 400g', estimateCents: 2990 },
  'kung-pao-chicken': { keyword: '宫保鸡丁冷藏净菜包 350g', estimateCents: 1990 },
  'steamed-fish': { keyword: '清蒸鲈鱼净菜 450g', estimateCents: 2680 },
  'pepper-pork': { keyword: '农家小炒肉切配净菜 350g', estimateCents: 1880 },
  'corn-ribs-soup': { keyword: '玉米排骨汤煲汤净菜组合 550g', estimateCents: 2890 },
}

const spicyPattern = /辣|麻辣|剁椒|泡椒|藤椒|水煮|毛血旺|尖椒|小米辣|干椒|青椒|杭椒|酸辣|香辣/

function matchesAvoidKeyword(fullText, keyword) {
  const clean = String(keyword || '').trim()
  if (!clean || clean === '无忌口') return false
  const stripped = clean.replace(/^不吃/, '').trim()
  if (!stripped) return false
  const pattern = AVOID_CATEGORY_PATTERNS[stripped]
  if (pattern && pattern.test(fullText)) return true
  return fullText.includes(stripped)
}

function settings(input = {}) {
  const servings = Number(input.servings)
  const ratio = Number(input.meatRatio)
  const complexity = Number(input.maxComp)
  const budget = Number(input.budget)
  const parsedText = typeof input.tasteAvoidText === 'string' && input.tasteAvoidText.trim()
    ? parseTasteAvoidText(input.tasteAvoidText)
    : null
  const flavors = [
    ...(Array.isArray(input.flavors) ? input.flavors : []),
    ...(parsedText ? parsedText.flavors : [])
  ]
  const rawAvoids = [
    ...(Array.isArray(input.avoidKeywords) ? input.avoidKeywords : []),
    ...(Array.isArray(input.avoidIngredients) ? input.avoidIngredients : []),
    ...(parsedText ? parsedText.avoidKeywords : [])
  ].filter(item => Boolean(item) && item !== '无忌口')
  const avoidKeywords = [...new Set(rawAvoids)]
  return {
    servings: Number.isInteger(servings) ? Math.min(8, Math.max(1, servings)) : 2,
    meatRatio: [-1, 0, 25, 50, 75, 100].includes(ratio) ? ratio : 50,
    maxComp: Number.isInteger(complexity) ? Math.min(5, Math.max(1, complexity)) : 3,
    budgetCents: Number.isFinite(budget) && budget > 0 ? Math.round(budget * 100) : Infinity,
    fridge: new Set((Array.isArray(input.fridgeNames) ? input.fridgeNames : []).map(canonicalName)),
    fridgeOnly: input.fridgeOnly === true,
    priorityFridge: new Set((Array.isArray(input.priorityFridgeNames) ? input.priorityFridgeNames : []).map(canonicalName)),
    excludedTitles: new Set(input.excludedTitles || []),
    pinnedTitles: input.pinnedTitles || [],
    previousTitles: new Set(input.previousTitles || []),
    flavors: new Set([...flavors, input.flavor].filter(flavor => typeof flavor === 'string').map(flavor => flavor.trim())),
    avoidSpicy: input.avoidSpicy === true || Boolean(parsedText?.avoidSpicy),
    avoidKeywords,
    excludeSeafood: input.excludeSeafood === true || Boolean(parsedText?.excludeSeafood) || avoidKeywords.some(k => /海鲜/.test(k)),
    mode: input.mode === 'weekly' ? 'weekly' : 'daily',
    recipeSource: ['hz', 'all', 'classic'].includes(input.recipeSource) ? input.recipeSource : 'hz',
    seed: String(input.seed ?? 'default'),
  }
}

function recipeLibraryFor(source) {
  if (source === 'classic') return recipes
  if (source === 'all') return allRecipes
  return hzRecipes
}

function scaleAmount(base, item, servings) {
  if (servings === 2) return base
  const ratio = servings / 2
  let factor = ratio
  if (item.scale === 'seasoning') {
    factor = Math.max(0.55, 1 + 0.6 * Math.log(ratio))
  } else if (item.scale === 'aromatic') {
    factor = servings === 1 ? 0.75 : 1 + Math.ceil((servings - 2) / 2) / 2
  } else if (item.scale === 'liquid') {
    factor = ratio ** 0.85
  }

  const amount = base * factor
  return item.whole ? Math.max(1, Math.round(amount)) : Math.round(amount * 10) / 10
}

function availableRecipes(options) {
  const sourceList = recipeLibraryFor(options.recipeSource)
  return sourceList.filter(recipe => {
    if (recipe.stapleOnly && !options.fridgeOnly) return false
    if (recipe.complexity > options.maxComp || options.excludedTitles.has(recipe.title)) return false
    if (options.fridgeOnly) {
      const required = recipe.items.map(([name]) => canonicalName(name)).filter(name => !isPantryIngredient(name))
      if (!required.length || !required.every(name => options.fridge.has(name))) return false
    }
    if (options.avoidSpicy) {
      if ((recipe.tags || []).includes('微辣') || spicyPattern.test(recipe.title)) return false
    }
    if (options.avoidKeywords.length) {
      const fullText = `${recipe.title} ${recipe.items.map(([name]) => name).join(' ')}`
      for (const keyword of options.avoidKeywords) {
        if (matchesAvoidKeyword(fullText, keyword)) return false
      }
    }
    return recipe.items.every(([name]) => {
      const item = getIngredientInfo(name)
      return !(options.meatRatio === 0 && item.animal) && !(options.excludeSeafood && item.seafood)
    })
  }).map(recipe => {
    let cost = 0
    const scaled = recipe.items.map(([name, base]) => {
      const item = getIngredientInfo(name)
      const amount = scaleAmount(base, item, options.servings)
      cost += amount * item.price
      return { name, amount, unit: item.unit || '克' }
    })
    const slot = recipeSlot(recipe.category)
    const fridgeMatches = scaled.filter(item => options.fridge.has(canonicalName(item.name))).length
    const priorityMatches = scaled.filter(item => options.priorityFridge.has(canonicalName(item.name))).length
    return { ...recipe, scaled, slot, fridgeMatches, priorityMatches, costCents: Math.round(cost * 100) }
  })
}

function dishSlots(options, pool) {
  const { servings, meatRatio } = options
  const mains = servings <= 2 ? 2 : Math.ceil(servings / 2) + 1
  const effectiveRatio = meatRatio === -1 ? 50 : meatRatio
  const animal = Math.round(mains * effectiveRatio / 100)
  const counts = { animal, veg: mains - animal, soup: servings >= 2 ? 1 : 0 }
  let unmatched = options.pinnedTitles.length
  const lookup = recipeLibraryFor(options.recipeSource)
  for (const title of options.pinnedTitles) {
    const recipe = lookup.find(entry => entry.title === title) || allRecipes.find(entry => entry.title === title)
    if (!recipe || !counts[recipeSlot(recipe.category)]) continue
    counts[recipeSlot(recipe.category)] -= 1
    unmatched -= 1
  }
  return Object.keys(counts).flatMap(slot => {
    const reserved = Math.min(counts[slot], unmatched)
    unmatched -= reserved
    const available = pool.filter(recipe => recipe.slot === slot).length
    return Array(Math.min(available, counts[slot] - reserved)).fill(slot)
  })
}

function tieBreak(value) {
  let hash = 2166136261
  for (let i = 0; i < value.length; i += 1) {
    hash = Math.imul(hash ^ value.charCodeAt(i), 16777619)
  }
  return (hash >>> 0) / 4294967296
}

function rankRecipes(candidates, options, salt, useCounts, category) {
  return candidates.map(recipe => {
    const matches = recipe.tags.filter(tag => options.flavors.has(tag)).length
    const repeatPenalty = (useCounts.get(recipe.id) || 0) * 14
    const categoryBonus = recipe.category === category ? 3 : 0
    const staplePenalty = (recipe.dishType === '面食粉类' || recipe.dishType === '米饭杂粮') ? 4 : 0
    const variation = tieBreak(`${recipe.id}|${options.seed}|${salt}`) * 14
    const previousPenalty = options.previousTitles.has(recipe.title) ? 24 : 0
    const score = recipe.fridgeMatches * 22 + recipe.priorityMatches * 46 + matches * 16 + categoryBonus + variation - staplePenalty - repeatPenalty - previousPenalty
    return { recipe, score }
  }).sort((left, right) => right.score - left.score || left.recipe.costCents - right.recipe.costCents)
    .map(entry => entry.recipe)
}

function minimumCost(slots, candidates) {
  const costsBySlot = {}
  for (const { slot, costCents } of candidates) {
    if (!costsBySlot[slot]) costsBySlot[slot] = []
    costsBySlot[slot].push(costCents)
  }
  Object.values(costsBySlot).forEach(costs => costs.sort((a, b) => b - a))
  return slots.reduce((total, slot) => total + (costsBySlot[slot]?.pop() ?? Infinity), 0)
}

function chooseDay(pool, slots, options, dayId, useCounts) {
  let available = pool
  let spent = 0
  return slots.map((slot, index) => {
    const remaining = slots.slice(index + 1)
    const candidates = available.filter(recipe => recipe.slot === slot)
    const ranked = rankRecipes(candidates, options, dayId + '-' + index, useCounts)
    const candidate = ranked.find(recipe => {
      const reserve = minimumCost(remaining, available.filter(other => other.id !== recipe.id))
      return spent + recipe.costCents + reserve <= options.budgetCents
    }) || ranked.slice().sort((left, right) => left.costCents - right.costCents)[0]
    spent += candidate.costCents
    available = available.filter(recipe => recipe.id !== candidate.id)
    return candidate
  })
}

const priceText = cents => '¥' + (cents / 100).toFixed(2)

function plannedDish(recipe, id, options) {
  const steps = recipe.steps.map(step => ({ ...step }))
  const notes = steps.map((step, index) => `${index + 1}. ${step.text}`)
  if (options.servings >= 5 && steps.some(step => step.phase === 'active_fry')) {
    notes.push('人数较多时可分批炒制，并按每批份量调整时间。')
  }
  const dish = {
    id,
    recipeId: recipe.id,
    title: recipe.title,
    photo: recipe.photo || '',
    cuisine: recipe.cuisine,
    fridgeMatches: recipe.fridgeMatches,
    priorityMatches: recipe.priorityMatches,
    tags: recipe.tags.slice(),
    complexity: recipe.complexity,
    notes: notes.join('\n'),
    ingredients: recipe.scaled.map(item => ({ ...item })),
    hint: ingredientSummary(recipe.scaled),
    steps,
    category: recipe.category,
    categoryLabel: categoryLabels[recipe.category],
    costCents: recipe.costCents,
    priceText: priceText(recipe.costCents),
  }
  const pack = options.excludeSeafood ? null : quickPacks[recipe.id]
  if (pack) {
    const packs = Math.ceil(options.servings / 2)
    dish.quickPack = { keyword: pack.keyword, packs, amount: packs, unit: '包', priceText: priceText(packs * pack.estimateCents) }
  }
  return dish
}

function withDayCosts(day, options) {
  const costCents = day.dishes.reduce((sum, dish) => sum + dish.costCents, 0)
  return { ...day, costCents, costText: priceText(costCents), overBudget: costCents > options.budgetCents }
}

function generatePlan(input) {
  const options = settings(input)
  const pool = availableRecipes(options)
  const slots = dishSlots(options, pool)
  const useCounts = new Map()
  const labels = options.mode === 'weekly' ? weeklyLabels : ['今日晚餐']
  return labels.map((label, dayIndex) => {
    const id = `dinner-${dayIndex + 1}`
    const picked = chooseDay(pool, slots, options, id, useCounts)
    const dishes = picked.map((recipe, dishIndex) => {
      useCounts.set(recipe.id, (useCounts.get(recipe.id) || 0) + 1)
      return plannedDish(recipe, `${id}-dish-${dishIndex + 1}`, options)
    })
    return withDayCosts({ id, label, dishes }, options)
  })
}

function swapPlanDish(days, dayId, dishId, input) {
  const options = settings(input)
  const day = days.find(entry => entry.id === dayId)
  const old = day?.dishes.find(dish => dish.id === dishId)
  if (!old) return days
  const blocked = new Set(day.dishes.map(dish => dish.recipeId))
  const slot = recipeSlot(old.category)
  const candidates = availableRecipes(options).filter(recipe => recipe.slot === slot && !blocked.has(recipe.id))
  if (!candidates.length) return days

  const useCounts = new Map()
  days.forEach(entry => entry.dishes.forEach(dish => {
    useCounts.set(dish.recipeId, (useCounts.get(dish.recipeId) || 0) + 1)
  }))
  const ranked = rankRecipes(candidates, options, dayId + '-' + old.recipeId, useCounts, old.category)
  const otherCost = day.dishes.reduce((sum, dish) => sum + (dish.id === dishId ? 0 : dish.costCents), 0)
  const selected = ranked.find(recipe => otherCost + recipe.costCents <= options.budgetCents)
    || ranked.slice().sort((left, right) => left.costCents - right.costCents)[0]
  const dishes = day.dishes.map(dish => dish.id === dishId ? plannedDish(selected, dishId, options) : dish)
  return days.map(entry => entry === day ? withDayCosts({ ...day, dishes }, options) : entry)
}

module.exports = { generatePlan, swapPlanDish }
