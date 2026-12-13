const assert = require('node:assert/strict')
const test = require('node:test')
const fs = require('node:fs')
const path = require('node:path')
const { allRecipes, searchRecipes, getIngredientInfo } = require('../miniprogram/utils/planner-recipes')
const { describe } = require('../miniprogram/utils/photo-review')

test('only fully specified home recipes enter the planner, legacy entries remain searchable', () => {
  assert.ok(allRecipes.length >= 80)
  assert.equal(new Set(allRecipes.map(r => r.title)).size, allRecipes.length)
  assert.equal(new Set(searchRecipes.map(r => r.id)).size, searchRecipes.length)
  assert.ok(searchRecipes.length >= 460)
  assert.ok(searchRecipes.some(r => r.id.startsWith('xhs') && !r.steps.length))
  for (const recipe of allRecipes) {
    assert.ok(recipe.home && recipe.items.length > 0 && recipe.steps.length >= 2, recipe.title)
    assert.ok(['mixed', 'meat', 'veg', 'soup'].includes(recipe.category), recipe.title)
    for (const [name, amount] of recipe.items) assert.ok(name && Number.isFinite(amount) && amount > 0, recipe.title)
    for (const s of recipe.steps) {
      assert.ok(s.text && s.minutes > 0 && s.timer >= 0, recipe.title)
      assert.doesNotMatch(s.text, /按家常火候|洗净切配备用/)
    }
    if (recipe.photo) assert.ok(fs.existsSync(path.join(__dirname, '../miniprogram', recipe.photo)), recipe.title)
  }
})

test('selected seeds keep serving sizes and units and exclude private entries', () => {
  const seed = require('../backend/app/data/seed_recipes.json')
  for (const r of allRecipes.filter(r => r.id.startsWith('oss_'))) {
    const row = seed.find(s => s.id === r.id)
    assert.equal(row.source_type, 'oss')
    assert.equal(row.base_servings, 2)
    row.ingredients.forEach(({ amount, unit }, i) => {
      const [name, qty] = r.items[i]
      assert.equal(amount, qty)
      assert.equal(getIngredientInfo(name).unit || '克', ({g:'克', ml:'毫升'})[unit] || unit, name)
    })
  }
})

test('fridge categories distinguish drinks, meat cuts and prepared staples', () => {
  for (const [name, kind] of Object.entries({ 气泡水:'饮品零食', 猪里脊:'肉禽', 牛肋条:'肉禽', 梅干菜饼:'主食', 生菜:'蔬菜菌菇', 老豆腐:'蛋奶豆品' })) {
    assert.equal(describe(name).kind, kind, name)
  }
})

test('dish search fills cooking directions for home recipes and ingredients for legacy references', t => {
  let definition
  global.Page = page => { definition = page }
  global.wx = { showToast() {} }
  t.after(() => { delete global.Page; delete global.wx })
  require('../miniprogram/pages/index/index')
  const page = {
    ...definition,
    data: { ...definition.data },
    setData(patch) { Object.assign(this.data, patch) }
  }

  page.editDishSearch({ detail: { value: '青椒肉丝' } })
  const home = page.data.dishSearchResults.find(item => item.title === '青椒肉丝')
  assert.ok(home)
  assert.doesNotMatch(home.meta, /配料参考/)
  page.fillDishFromSearch({ currentTarget: { dataset: { id: home.id } } })
  assert.equal(page.data.draft.title, home.title)
  assert.match(page.data.draft.notes, /^1\. .+\n2\. .+/)

  page.editDishSearch({ detail: { value: '酸汤肥牛' } })
  const legacy = page.data.dishSearchResults.find(item => item.title === '酸汤肥牛')
  assert.ok(legacy)
  assert.match(legacy.meta, /配料参考/)
  page.fillDishFromSearch({ currentTarget: { dataset: { id: legacy.id } } })
  assert.equal(page.data.draft.title, legacy.title)
  assert.ok(page.data.draft.ingredients.some(item => item.name === '肥牛'))
  assert.equal(page.data.draft.notes, '')
})
