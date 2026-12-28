const { deductFridgeStock, money } = require('./shopping')
const shoppingControlsData = {
 hidePantry: true,
 visibleShopping: [],
 hiddenPantryCount: 0
}
function refresh(page) {
 if (page.syncShoppingView) page.syncShoppingView()
 else page.applyDishes(page.activeMenuDishes())
 page.loadShoppingOffers()
}
const shoppingControls = {
 toggleIngredient(event) {
  const key = event.currentTarget.dataset.key
  if (this.data.shopping.find(i => i.key === key)?.stockCovered) return
  if (!this.skippedIngredients.delete(key)) this.skippedIngredients.add(key)
  refresh(this)
 },
 decorateShopping(items) {
  const { room, menuCode, menuDate, basketScope } = this.data
  const scope = JSON.stringify([this.storageKey, room?.code || menuCode, room?.selfId, menuDate, basketScope])
  const saved = this.haveIngredients ||= new Map()
  const old = saved.get(scope)
  const confirmed = old instanceof Map ? old : new Map((old || []).map(k => [k, true]))
  if (this.shoppingScope && scope !== this.shoppingScope) this.skippedIngredients = new Set(confirmed.keys())
  const next = new Map()
  for (const { key, amount, unit, unknownCount = 0 } of items) {
   if (!this.skippedIngredients.has(key)) continue
   const prev = confirmed.get(key)
   if (!prev || prev === true) next.set(key, { amount, unit, unknownCount })
   else if (prev.unit === unit && amount <= prev.amount && unknownCount <= prev.unknownCount) next.set(key, prev)
  }
  this.shoppingScope = scope
  saved.set(scope, next)
  this.skippedIngredients = new Set(next.keys())
  const shopping = deductFridgeStock(items, this.data.fridgeItems || []).map(item => {
   const manuallySkipped = this.skippedIngredients.has(item.key)
   const alreadyHave = item.stockCovered || manuallySkipped
   const hidden = this.data.hidePantry && item.pantry
   return {
    ...item, alreadyHave, picked: !alreadyHave && !hidden,
    stockNote: item.stockCovered ? '冰箱已有免买'
     : manuallySkipped ? '已标记免买'
     : item.deducted ? `已抵冰箱${item.deducted}`
     : item.inFridge ? '有库存，请核对用量和单位' : '',
    estimateText: alreadyHave ? '¥0' : item.estimate === null ? '—' : `¥${money(item.estimate)}`
   }
  })
  const visibleShopping = shopping.filter(item => !this.data.hidePantry || !item.pantry)
  visibleShopping.sort((a, b) => Number(a.alreadyHave) - Number(b.alreadyHave))
  return {
   shopping,
   visibleShopping,
   selectedCount: visibleShopping.filter(item => item.picked).length,
   hiddenPantryCount: shopping.length - visibleShopping.length
  }
 },
 togglePantry(event) {
  const value = event?.detail?.value
  const hidePantry = typeof value === 'boolean' ? value : !this.data.hidePantry
  if (hidePantry === this.data.hidePantry) return
  this.setData({ hidePantry })
  refresh(this)
 },
 copyShoppingList() {
  const items = this.pickedItems()
  if (!items.length) {
   wx.showToast({ title: '请先选择需要买的食材。', icon: 'none' })
   return
  }
  const lines = items.map(({ name, quantity, sourceLabel }) =>
   `• ${name} ${quantity}${sourceLabel ? `（用于 ${sourceLabel}）` : ''}`
  )
  wx.setClipboardData({ data: [`买菜清单（${items.length} 项）`, ...lines].join('\n') })
  return true
 },
 copyIngredient(event) {
  const key = event.currentTarget.dataset.key
  const item = this.data.shopping.find(ingredient => ingredient.key === key)
  if (item) wx.setClipboardData({ data: item.name })
 }
}
module.exports = { shoppingControlsData, shoppingControls }
