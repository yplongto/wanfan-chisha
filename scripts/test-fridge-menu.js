const assert = require('node:assert/strict')
const test = require('node:test')
const { readFileSync } = require('node:fs')
const { generatePlan, swapPlanDish } = require('../miniprogram/utils/meal-planner')
const { allRecipes, getIngredientInfo } = require('../miniprogram/utils/planner-recipes')
const { isPantryIngredient } = require('../miniprogram/utils/shopping')
const { normalizeIngredients } = require('../miniprogram/utils/ingredients')

const stock = '牛奶 豆浆 气泡水 生菜 白萝卜 老豆腐 鸡蛋 鸡腿肉 鸡胸肉 猪里脊 包子馒头 饺子 牛肋条 梅干菜饼'.split(' ')
const titles = dishes => dishes.map(dish => dish.title)
const foods = dish => normalizeIngredients(dish.ingredients).map(i => i.name).filter(n => !isPantryIngredient(n))
const protein = dish => foods(dish).find(n => /鸡(?!蛋)|猪|里脊|牛|排骨/.test(n))

// Load the registered Page, including the actual fridge, planner and local day-menu methods.
let page
global.Page = value => { page = value }
global.wx = { showToast() {} }
require('../miniprogram/pages/index/index')

function menu(planOptions = {}, names = stock, saved = []) {
  return {
    ...page,
    data: {
      ...page.data, tab: 'menu', menuDate: 'today', isToday: true,
      planOptions: { ...page.data.planOptions, ...planOptions },
      fridgeItems: names.map(name => ({ name, status: 'fresh' }))
    },
    local: { dayMenus: { today: saved } },
    setData(patch) { Object.assign(this.data, patch) },
    saveLocal(patch) { Object.assign(this.local, patch); return true },
    applyDishes(dishes) { this.setData({ dishes }) }
  }
}

function checkDinner(dishes, count) {
  assert.equal(dishes.length, count, titles(dishes).join(' / '))
  const seen = new Set()
  for (const dish of dishes) {
    assert.doesNotMatch(dish.title, /空气炸锅|电饭煲|伪炒饭|啫啫|爆汁/)
    for (const name of new Set(foods(dish))) {
      const key = /鸡(?!蛋)/.test(name) ? '鸡肉' : /豆腐$/.test(name) ? '豆腐' : name
      assert.ok(!seen.has(key), key + ' 重复 ' + titles(dishes).join(' / '))
      seen.add(key)
    }
  }
}

test('首页拜托冰箱连续换批，2 人一主一蔬一汤或蛋豆，3 人再加一道', async () => {
  const wxml = readFileSync(require.resolve('../miniprogram/pages/index/index.wxml'), 'utf8')
  assert.match(wxml, /bindtap="planFromFridge"/)
  for (const servings of [2, 3]) {
    const p = menu({ servings })
    const batches = new Set()
    const mains = new Set()
    let last = []
    for (let i = 0; i < 14; i++) {
      assert.equal(await p.planFromFridge(), true)
      const { dishes } = p.data
      checkDinner(dishes, servings + 1)
      const names = titles(dishes)
      assert.ok(stock.includes(protein(dishes[0])), names.join(' / '))
      assert.ok(dishes.some(d => !protein(d) && !/蛋|豆腐|汤|羹/.test(d.title)), names.join(' / '))
      assert.ok(dishes.some(d => /汤|羹|蛋|豆腐/.test(d.title)), names.join(' / '))
      assert.ok(names.filter(t => !last.includes(t)).length >= 2, [last, names].join(' -> '))
      assert.ok(dishes.filter(d => foods(d).some(n => stock.includes(n))).length >= servings)
      mains.add(names[0])
      batches.add(names.slice().sort().join('/'))
      last = names
    }
    assert.ok(mains.size >= 4)
    assert.ok(batches.size >= 7)
  }
})

test('人数、素食、忌口、偏荤和优先库存', async () => {
  for (const [index, count] of [2, 3, 4, 4, 5, 5, 6, 6].entries()) {
    const p = menu({ servings: index + 1 })
    await p.planFromFridge()
    checkDinner(p.data.dishes, count)
  }
  const vegan = menu({ meatRatio: 0 })
  await vegan.planFromFridge()
  checkDinner(vegan.data.dishes, 3)
  assert.ok(vegan.data.dishes.every(d => d.ingredients.every(i => !getIngredientInfo(i.name).animal)))
  const avoid = menu({ tasteAvoidText: '不吃鸡肉、鸡蛋、海鲜、葱蒜，不辣' })
  await avoid.planFromFridge()
  checkDinner(avoid.data.dishes, 3)
  for (const d of avoid.data.dishes) {
    assert.doesNotMatch(d.title + d.ingredients.map(i => i.name).join(' '), /鸡|鱼|虾|蚝|葱|蒜|辣|尖椒|青椒/)
  }
  const meat = menu({ meatRatio: 75 })
  meat.data.fridgeItems.find(i => i.name === '猪里脊').status = 'priority'
  await meat.planFromFridge()
  assert.equal(protein(meat.data.dishes[0]), '猪里脊')
  assert.equal(meat.data.dishes.filter(protein).length, 2)
})

test('锁定的菜占一个位置，同类主料不再推荐', async () => {
  const pin = { id: 'mine', pinned: true, title: '自制鸡排', ingredients: [{ name: '鸡胸肉' }] }
  const p = menu({}, stock, [pin])
  for (let i = 0; i < 3; i++) {
    await p.planFromFridge()
    checkDinner(p.data.dishes, 3)
    assert.equal(p.data.dishes[0], pin)
    assert.equal(p.data.dishes.filter(protein).length, 1)
  }
})

test('缺货通过菜单备注提示，严格库存模式不引入缺料', async () => {
  const p = menu({}, ['鸡胸肉', '土鸡蛋'])
  await p.planFromFridge()
  checkDinner(p.data.dishes, 3)
  assert.ok(p.data.dishes.some(d => d.remark?.includes('补买')))
  for (const d of p.data.dishes) {
    for (const item of foods(d).filter(n => !['鸡胸肉', '鸡蛋'].includes(n))) {
      assert.ok(d.remark?.includes(item), d.title + ' 缺 ' + item)
    }
  }
  const [strict] = generatePlan({ recipeSource: 'all', fridgeNames: stock, fridgeOnly: true })
  assert.ok(strict.dishes.length > 0)
  assert.ok(strict.dishes.every(d => foods(d).every(n => stock.includes(n))))
})

test('同步中、待复核或只有饮料时，不覆盖菜单', async () => {
  const saved = [{ title: '昨日推荐', planned: true }]
  const p = menu({}, ['气泡水', '鸡腿肉'], saved)
  p.data.fridgeStatus = 'loading'
  await p.planFromFridge()
  assert.equal(p.activeMenuDishes(), saved)
  p.data.fridgeStatus = 'ready'
  p.data.fridgeItems[1].status = 'review'
  await p.planFromFridge()
  assert.equal(p.activeMenuDishes(), saved)
})

test('普通推荐、周菜单和换菜仍兼容原接口', async () => {
  const p = menu({}, [])
  await p.planNormally()
  assert.equal(p.data.dishes.length, 3)
  const opts = { mode: 'weekly', recipeSource: 'classic', seed: 32 }
  const days = generatePlan(opts)
  assert.equal(days.length, 5)
  assert.deepEqual(generatePlan(opts), days)
  const [day] = days
  const [old] = day.dishes
  const [next] = swapPlanDish(days, day.id, old.id, opts)
  assert.notEqual(next.dishes[0].title, old.title)
  assert.ok(allRecipes.length > 0)
})
