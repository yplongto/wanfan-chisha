const { deductFridgeStock, money } = require('./shopping')

const shoppingControlsData = {
  hidePantry: true,
  visibleShopping: [],
  hiddenPantryCount: 0
}

const shoppingControls = {
  decorateShopping(items) {
    const shopping = deductFridgeStock(items, this.data.fridgeItems).map(item => {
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
    this.applyDishes(this.activeMenuDishes())
    this.loadShoppingOffers()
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
