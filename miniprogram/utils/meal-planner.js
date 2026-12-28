const { recipes, hzRecipes, allRecipes, getIngredientInfo } = require('./planner-recipes')
const { normalizeIngredients, ingredientSummary, analyzeText } = require('./ingredients')
const { isPantryIngredient } = require('./shopping')
const { AVOID_CATEGORY_PATTERNS, animalText, veganForbidden, parseTasteAvoidText, splitAvoid } = require('./onboarding')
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
const spicyPattern = /辣|剁椒|泡椒|藤椒|毛血旺|尖椒|干椒|青椒|杭椒|豆瓣酱/
const broader = {
 牛肉: ['牛腩','牛肋条','肥牛','牛里脊','牛腱','牛肉末'], 猪肉: ['五花肉','猪里脊','猪肉馅','猪瘦肉'],
 鸡肉: ['鸡腿肉','鸡胸肉','鸡翅','鸡腿'], 豆腐: ['老豆腐','嫩豆腐'], 青菜: ['油麦菜','小白菜'],
 萝卜: ['白萝卜'], 鲜虾: ['虾仁'], 虾仁: ['鲜虾']
}
function stockSet(names) {
 const exact = new Set((Array.isArray(names) ? names : []).map(canonicalName))
 const others = new Set([...exact].flatMap(name => broader[name] || []))
 return name => exact.has(name) ? 2 : others.has(name) ? 1 : 0
}
function family(name) {
 if (/蛋/.test(name)) return '蛋'
 if (/豆腐$/.test(name)) return '豆腐'
 if (/鸡/.test(name)) return '鸡肉'
 if (/牛/.test(name)) return '牛肉'
 if (/猪|五花肉|排骨|大排|大骨|里脊/.test(name)) return '猪肉'
 return name
}
function fridgeParts(category, items) {
 const foods = items.map(item => canonicalName(item.name)).filter(name => !isPantryIngredient(name))
 const keys = foods.map(family)
 const meat = foods.find((name, i) => keys[i] !== '蛋' && !/菇|菌/.test(name) && getIngredientInfo(name).animal)
 if (category === 'soup') keys.push('汤')
 const side = !meat && keys.some(key => /蛋|豆腐|腐竹/.test(key))
 const slot = category === 'soup' || side ? 'soup' : meat ? 'animal' : 'veg'
 return { foods, keys, meat, slot }
}
function retainedDish(title, input, fridgeMenu) {
 const recipe = allRecipes.find(entry => entry.title === title)
 if (fridgeMenu) {
  const kept = input.kept?.find(dish => dish.title === title)
  const items = kept?.ingredients?.length ? kept.ingredients
   : recipe ? recipe.items.map(([name]) => ({ name })) : analyzeText(title)
  if (items.length) return fridgeParts(recipe?.category || kept?.category, items)
 }
 return { slot: recipe && recipeSlot(recipe.category), keys: [] }
}
const negFoodNouns = new Set([
 ...Object.keys(AVOID_CATEGORY_PATTERNS),
 ...allRecipes.flatMap(r => r.items.map(([name]) => name)),
 '葱','姜','蒜','葱花','蒜末','蒜蓉','姜丝','姜片','辣椒','小米辣','干辣椒','花椒','胡椒','芝麻','醋','盐','糖','油','酱油','生抽','老抽','蚝油','料酒','味精','鸡精','香油','芝麻油','花生油','花生碎','花生米','花生酱','奶酪','奶油','芝士','黄油','酸奶','虾皮','海米','干贝','瑶柱','豆腐','豆干','豆皮','腐竹','百叶','千张','香菇','木耳'
])
function negated(text, index) {
 const prefix = text.slice(Math.max(0, index - 18), index)
 let m = /(?:已?避开|不包?含|不放|不加|免放|不使用|不用|没有)(?:任何)?$/.exec(prefix)
 if (m) return !/(?:不能|不可|不得|不可以|并非|不是|不)$/.test(prefix.slice(0, m.index))
 m = /(?:已?避开|不包?含|不放|不加|免放|不使用|不用|没有)([^，,。；;！？\n]{1,12})[和与及、或]$/.exec(prefix)
 if (!m || /(?:不能|不可|不得|不可以|并非|不是|不)$/.test(prefix.slice(0, m.index))) return false
 const parts = m[1].split('、')
 return parts.length >= 1 && parts.length <= 3 && parts.every(p => negFoodNouns.has(p))
}
function avoidTest(word) {
 const pattern = word === '全素' ? veganForbidden : AVOID_CATEGORY_PATTERNS[word]
 const re = pattern?.test && new RegExp(pattern.source, 'g')
 return (food, prose) => {
  if (!re) {
   if (food.includes(word)) return true
   for (let i = prose.indexOf(word); i >= 0; i = prose.indexOf(word, i + 1)) {
    if (!negated(prose, i)) return true
   }
   return false
  }
  if (pattern.test(food)) return true
  if (!(pattern instanceof RegExp)) prose = animalText(prose)
  re.lastIndex = 0
  let match
  while ((match = re.exec(prose))) if (!negated(prose, match.index)) return true
  return false
 }
}
function allowed(dish, names, options) {
 const { checks, avoidSpicy } = options
 if (!checks.length && !avoidSpicy) return true
 const extra = [dish.remark, dish.reason, dish.notes, ...(Array.isArray(dish.steps) ? dish.steps.map(s => s?.text || s) : [])]
  .join('\n').replace(/[ \t\u200b]+/g, '')
 const food = [dish.title, ...names, ...names.map(canonicalName)].join('\n').replace(/[ \t\u200b]+/g, '')
 if (avoidSpicy && (spicyPattern.test(food + '\n' + extra) || /水煮/.test(dish.title) || dish.tags?.includes('微辣'))) return false
 return !checks.some(test => test(food, extra))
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
 ].flatMap(splitAvoid).filter(item => item && item !== '无忌口')
 const allVeg = ratio === 0 || input.allVeg || parsedText?.allVeg
 const excludeSeafood = input.excludeSeafood === true || rawAvoids.some(w => w === '海鲜' || w === '水产' || w === '水产海鲜' || w === '海产品')
 if (allVeg) rawAvoids.push('全素')
 if (excludeSeafood) rawAvoids.push('海鲜')
 const checks = [...new Set([...rawAvoids, ...rawAvoids.map(canonicalName)])].map(avoidTest)
 const fridgeMenu = input.fridgeMenu === true || input.fridgeOnly === true
 const pinned = (input.pinnedTitles || []).map(title => retainedDish(title, input, fridgeMenu))
 return {
  servings: Number.isInteger(servings) ? Math.min(8, Math.max(1, servings)) : 2,
  meatRatio: allVeg ? 0 : [-1, 25, 50, 75, 100].includes(ratio) ? ratio : 50,
  maxComp: Number.isInteger(complexity) ? Math.min(5, Math.max(1, complexity)) : 5,
  budgetCents: Number.isFinite(budget) && budget > 0 ? Math.round(budget * 100) : Infinity,
  fridge: stockSet(input.fridgeNames),
  fridgeOnly: input.fridgeOnly === true,
  fridgeMenu,
  pinned,
  used: new Set(pinned.flatMap(dish => dish.keys)),
  recent: input.recent || [],
  priorityFridge: stockSet(input.priorityFridgeNames),
  excludedTitles: new Set(input.excludedTitles || []),
  previousTitles: new Set(input.previousTitles || []),
  flavors: new Set([...flavors, input.flavor].filter(flavor => typeof flavor === 'string').map(flavor => flavor.trim())),
  avoidSpicy: input.avoidSpicy === true || Boolean(parsedText?.avoidSpicy),
  checks, excludeSeafood,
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
  if (options.excludedTitles.has(recipe.title)) return false
  if (options.fridgeMenu && (recipe.complexity > options.maxComp || !recipe.steps?.length ||
   /空气炸锅|电饭煲|啫啫|伪炒饭|爆汁|万能|懒人|温沙拉|蔬菜卷|土豆粉/.test(recipe.title))) return false
  return allowed(recipe, recipe.items.map(([name]) => name), options)
 }).map(recipe => {
  let cost = 0
  const scaled = recipe.items.map(([name, base]) => {
   const item = getIngredientInfo(name)
   const amount = scaleAmount(base, item, options.servings)
   cost += amount * item.price
   return { name, amount, unit: item.unit || '克' }
  })
  const parts = options.fridgeMenu ? fridgeParts(recipe.category, scaled)
   : { slot: recipeSlot(recipe.category), foods: scaled.map(item => canonicalName(item.name)) }
  const { foods, meat, keys } = parts
  if (options.fridgeMenu) {
   const missing = foods.filter(name => !options.fridge(name))
   const limit = options.fridgeOnly ? 0 : recipe.home && missing.length < foods.length ? 2 : 1
   if (!foods.length || missing.length > limit || missing.includes(meat) ||
    keys.some(key => options.used.has(key)) || keys.length !== new Set(keys).size) return null
   parts.missing = missing
  }
  const fridgeMatches = foods.filter(options.fridge).length
  const priorityMatches = foods.filter(options.priorityFridge).length
  const exactMatches = foods.filter(name => options.fridge(name) === 2).length
  return { ...recipe, scaled, ...parts, exactMatches, fridgeMatches, priorityMatches, costCents: Math.round(cost * 100) }
 }).filter(Boolean)
}
function dishSlots(options, pool) {
 const { servings, meatRatio } = options
 const mains = servings <= 2 ? 2 : Math.ceil(servings / 2) + 1
 const effectiveRatio = meatRatio === -1 ? 50 : meatRatio
 const animal = options.fridgeMenu && meatRatio === 25 ? Math.floor((mains + 1) / 4) : Math.round(mains * effectiveRatio / 100)
 const counts = { animal, veg: mains - animal, soup: servings >= 2 ? 1 : 0 }
 let unmatched = options.pinned.length
 for (const { slot } of options.pinned) {
  if (!counts[slot]) continue
  counts[slot] -= 1
  unmatched -= 1
 }
 return Object.keys(counts).flatMap(slot => {
  const reserved = Math.min(counts[slot], unmatched)
  unmatched -= reserved
  const available = options.fridgeMenu ? pool.length : pool.filter(recipe => recipe.slot === slot).length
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
 const { fridgeMenu, recent } = options
 const lastMain = fridgeMenu && options.servings <= 2 &&
  candidates.find(recipe => recipe.slot === 'animal' && options.previousTitles.has(recipe.title))
 return candidates.map(recipe => {
  const matches = recipe.tags.filter(tag => options.flavors.has(tag)).length
  const repeatPenalty = (useCounts.get(recipe.id) || 0) * 14
  const categoryBonus = recipe.category === category ? 3 : 0
  const staplePenalty = (recipe.dishType === '面食粉类' || recipe.dishType === '米饭杂粮') ? 4 : 0
  const variation = tieBreak(`${recipe.id}|${options.seed}|${salt}`) * 14
  let score = recipe.exactMatches * 3 + recipe.priorityMatches * 46 + matches * 16 + categoryBonus + variation - staplePenalty - repeatPenalty
  if (options.previousTitles.has(recipe.title)) score -= fridgeMenu ? 200 : 24
  if (fridgeMenu) {
   if (lastMain && family(recipe.meat) === family(lastMain.meat)) score -= 40
   const index = recent.lastIndexOf(recipe.title)
   if (index >= 0) score -= Math.max(0, 86 - (recent.length - index) * 4)
   score += (recipe.home ? 54 : 0) + (matches ? 64 : 0) + recipe.fridgeMatches * 8 - recipe.missing.length * 26
  } else {
   score += recipe.fridgeMatches * 22
  }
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
function prefer(candidates, condition) {
 const matches = candidates.filter(condition)
 return matches.length ? matches : candidates
}
function chooseDay(pool, slots, options, dayId, useCounts) {
 let available = pool
 let spent = 0
 let missing = 0
 const picked = slots.map((slot, index) => {
  const remaining = slots.slice(index + 1)
  let candidates = available.filter(recipe => recipe.slot === slot)
  if (options.fridgeMenu) {
   if (!candidates.length) candidates = available.filter(recipe => recipe.slot !== 'animal')
   candidates = prefer(candidates, recipe => recipe.fridgeMatches)
   if (slot === 'animal' && !candidates.some(recipe => recipe.meat)) {
    candidates = prefer(candidates, recipe => recipe.category !== 'soup')
    candidates = prefer(candidates, recipe => recipe.slot === 'soup')
   }
   candidates = prefer(candidates, recipe => !recipe.missing.length || missing + recipe.missing.length <= 2)
  }
  if (!candidates.length) return null
  const ranked = rankRecipes(candidates, options, dayId + '-' + index, useCounts)
  const rest = recipe => available.filter(other => options.fridgeMenu
   ? !other.keys.some(key => recipe.keys.includes(key)) : other.id !== recipe.id)
  let candidate = ranked.find(recipe => {
   if (options.budgetCents === Infinity) return true
   const reserve = minimumCost(remaining, rest(recipe))
   return spent + recipe.costCents + reserve <= options.budgetCents
  })
  if (!candidate) {
   const lowest = Math.min(...ranked.map(recipe => recipe.costCents))
   candidate = ranked.find(recipe => recipe.costCents <= lowest * (options.fridgeMenu ? 1.1 : 1))
  }
  if (!candidate) return null
  spent += candidate.costCents
  if (options.fridgeMenu) missing += candidate.missing.length
  available = rest(candidate)
  return candidate
 }).filter(Boolean)
 return options.fridgeMenu && !picked.some(recipe => recipe.fridgeMatches) ? [] : picked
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
  ...(recipe.missing?.length ? { remark: '需补买：' + recipe.missing.join('、') } : {}),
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
 if (!old || old.pinned) return days
 const blocked = new Set(day.dishes.map(dish => dish.recipeId))
 let slot = recipeSlot(old.category)
 if (options.fridgeMenu) {
  for (const dish of day.dishes) {
   const parts = fridgeParts(dish.category, dish.ingredients || [])
   if (dish === old) slot = parts.slot
   else parts.keys.forEach(key => options.used.add(key))
  }
 }
 let candidates = availableRecipes(options).filter(recipe => recipe.slot === slot && !blocked.has(recipe.id))
 if (options.fridgeMenu) candidates = prefer(candidates, recipe => recipe.fridgeMatches)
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
function isDishAllowedByOptions(dish, input) {
 if (!dish || typeof dish.title !== 'string' || !dish.title.trim()) return false
 const names = Array.isArray(dish.ingredients) ? dish.ingredients.map(i => typeof i === 'string' ? i : i?.name).filter(Boolean) : []
 return allowed(dish, names, settings(input))
}
module.exports = { generatePlan, swapPlanDish, isDishAllowedByOptions }
