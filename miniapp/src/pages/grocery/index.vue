<template>
  <view class="page-wrap grocery-page">
    <view class="row-between grocery-context">
      <button class="location-button" :aria-label="'选择买菜地点，当前' + store.locationPlace" @tap="locationOpen = true">
        📍 {{ store.locationPlace }} ›
      </button>
      <template v-if="store.groceryRecipe">
        <text class="scope-label">单菜比价 · {{ store.groceryRecipe.name }}</text>
        <button class="pill context-action" :disabled="scopePending || locationBusy" @tap="showFullMenu">看整桌</button>
      </template>
      <template v-else-if="store.grocery">
        <text v-if="store.grocery.saved_by_fridge_amount > 0" class="badge best-badge fridge-saving">
          冰箱预计省{{ formatEstimate(store.grocery.saved_by_fridge_amount) }}
        </text>
        <button class="pill context-action" @tap="copyShoppingList">📋 复制清单</button>
      </template>
    </view>
    <view v-if="store.isOfflineMode" class="row-between offline-banner">
      <text aria-live="polite">📡 弱网/离线兜底 · 展示缓存数据 ({{ store.offlineCacheTime }})</text>
      <button class="offline-retry" :disabled="store.retryingOnlineSync" @tap="store.retryOnlineSync()">
        {{ store.retryingOnlineSync ? '同步中…' : '重试同步' }}
      </button>
    </view>
    <view v-if="store.groceryQuoteStale || (store.groceryQuoteLoading && !store.grocery)" class="row-between offline-banner">
      <text aria-live="polite">{{ store.groceryQuoteLoading ? '正在加载当前报价…' : '采购报价已过期，请重新加载当前地点和平台的报价。' }}</text>
      <button
        class="offline-retry"
        :loading="store.groceryQuoteLoading"
        :disabled="store.groceryQuoteLoading || locationBusy || scopePending"
        @tap="store.refreshTimelineAndGrocery()"
      >重试加载</button>
    </view>

    <template v-if="store.grocery">
      <view class="card recommendation-card" aria-live="polite">
        <template v-if="!store.groceryQuoteStale && oneStopPlatform">
          <view class="row-between recommendation-heading">
            <text class="recommendation-title">🏆 推荐 {{ oneStopPlatform.platform_name }}</text>
            <text class="recommendation-total"><text class="estimate-prefix">约</text> {{ formatEstimate(oneStopPlatform.estimated_checkout_payable_total) }}</text>
          </view>
          <view class="row-wrap recommendation-note">
            <text class="muted-text">{{ recommendationDelivery }}</text>
            <text v-if="recommendationSavings > 0" class="badge best-badge">较最贵预计省 {{ formatEstimate(recommendationSavings) }}</text>
          </view>
        </template>
        <text v-else class="section-title">
          {{ store.groceryQuoteStale ? '平台比价' : hasShoppingItems ? '暂无即时达一站购推荐' : '这份清单无需下单' }}
        </text>
        <template v-if="!store.groceryQuoteStale">
          <button v-if="showPickupHint && nextDayOffer"
            class="saving-hint row-between" aria-label="查看次日自提方案" @tap="openBuyingTool('pickup')">
            <text>📦 次日自提约 {{ formatEstimate(nextDayOffer.total) }}</text>
            <text>查看自提 ›</text>
          </button>
          <button v-else-if="splitLegs.length && (splitSavings > 0 || !oneStopPlatform)"
            class="saving-hint row-between" aria-label="查看智能拆单方案" @tap="openBuyingTool('split')">
            <text>💡 {{ oneStopPlatform ? '拆单预计再省 ' + formatEstimate(splitSavings) : '拆单可买齐 · 约 ' + formatEstimate(splitTotal) }}</text>
            <text>查看拆单 ›</text>
          </button>
        </template>
        <GroceryPlatformBars
          :quotes="platformBarQuotes"
          :active-platform-id="selectedPricePlatform"
          :stale="store.groceryQuoteStale"
          @select-platform="buyFromPriceBar"
        />
        <button
          v-if="oneStopPlatform && !store.groceryQuoteStale"
          class="primary recommendation-buy"
          :disabled="scopePending || locationBusy || relayCopying || checkinPending"
          @tap="onRelayPlatform(oneStopPlatform)"
        >🛒 复制清单去 {{ oneStopPlatform.platform_name }} 买菜</button>
      </view>

      <view id="grocery-shopping-list" class="card shopping-card">
        <view class="row-between title-row">
          <text class="section-title">待购食材 ({{ checkedCount }}/{{ purchasableItems.length }})</text>
          <view class="shopping-views" aria-label="待购清单视图">
            <button
              v-for="view in shoppingViews"
              :key="view.id"
              :class="['shopping-view', { 'shopping-view-active': shoppingView === view.id }]"
              :aria-pressed="shoppingView === view.id"
              @tap="selectShoppingView(view.id)"
            >{{ view.label }}</button>
          </view>
        </view>
        <view v-if="hasProcurementBatches" class="row-wrap batch-filters">
          <button
            v-for="filter in availableBatchFilters"
            :key="filter.id"
            :class="['pill', { 'strategy-selected': selectedBatch === filter.id }]"
            :aria-pressed="selectedBatch === filter.id"
            :disabled="relayCopying || checkinPending || calibrationAction === 'batch'"
            @tap="selectBatch(filter.id)"
          >{{ filter.label }}</button>
        </view>
        <text v-if="selectedProcurementBatch" class="progress-text block batch-subtotal" aria-live="polite">
          当前批次 {{ purchasableItems.length }} 项 · 约 {{ formatMoney(selectedProcurementBatch.estimated_checkout_total) }}
        </text>

        <view v-if="substitutionCount" class="row-between substitution-banner">
          <text>已平替 {{ substitutionCount }} 项<text v-if="substitutionSavings > 0"> · 预计省 {{ formatEstimate(substitutionSavings) }}</text></text>
          <button class="text-button" :disabled="scopePending || locationBusy || checkinPending || relayCopying" @tap="restoreOriginalIngredients">恢复原食材</button>
        </view>
        <view v-if="batchPriceMode" class="row-between batch-price-hint">
          <text class="muted-text">填写每项食材的实际付款金额</text>
          <button class="text-button" :disabled="calibrationAction !== null" @tap="toggleBatchPriceMode">退出调价</button>
        </view>
        <text v-if="!purchasableItems.length" class="muted-text block empty">
          {{ selectedBatch === 'all' ? '没有需要单买的食材。' : '这批暂无待购食材。' }}
        </text>
        <view v-for="group in groupedItems" :key="group.id" class="grocery-group">
          <button
            v-if="shoppingView !== 'list'"
            class="group-title grocery-group-header row-between"
            :aria-expanded="!foldedGroupIds.includes(group.id)"
            @tap="toggleShoppingGroup(group.id)"
          >
            <text class="grocery-group-label">{{ group.label }}</text>
            <text class="muted-text grocery-group-meta">
              {{ group.remaining }} 项待购<text v-if="group.checkoutCost != null"> · 约{{ formatEstimate(group.checkoutCost) }}</text>
              {{ foldedGroupIds.includes(group.id) ? '▾' : '▴' }}
            </text>
          </button>
          <template v-if="!foldedGroupIds.includes(group.id)">
            <view v-for="item in group.items" :key="`${group.id}:${groceryItemKey(item)}`" class="grocery-item">
              <view :class="['grocery-row', { 'grocery-row-checked': checkedKeys.has(groceryItemKey(item)) }]">
                <button
                  :class="['check-button', { checked: checkedKeys.has(groceryItemKey(item)) }]"
                  :aria-label="checkedKeys.has(groceryItemKey(item)) ? '取消已购 ' + item.name : '标为已购 ' + item.name"
                  :aria-pressed="checkedKeys.has(groceryItemKey(item))"
                  :disabled="checkinPending"
                  @tap="toggleChecked(groceryItemKey(item))"
                >{{ checkedKeys.has(groceryItemKey(item)) ? '✓' : '' }}</button>
                <view v-if="batchPriceMode" class="grocery-main">
                  <text class="grocery-item-name block">{{ item.name }}</text>
                  <text class="muted-text block">{{ groceryItemQuantity(item, group.dish, true) }}</text>
                </view>
                <button
                  v-else
                  class="grocery-main item-compare-trigger"
                  :aria-label="`${item.name}，${groceryItemQuantity(item, group.dish)}，查看单品比价`"
                  @tap="itemCompareKey = groceryItemKey(item)"
                >
                  <text class="grocery-item-name block">{{ item.name }}</text>
                  <text class="muted-text block">{{ groceryItemQuantity(item, group.dish) }}</text>
                </button>
                <button
                  v-if="item.substitutes.length && !item.substituted_from && !batchPriceMode"
                  class="text-button item-substitute"
                  :aria-expanded="substituteKey === groceryItemKey(item)"
                  :disabled="scopePending || locationBusy || checkinPending || relayCopying"
                  @tap="substituteKey = substituteKey === groceryItemKey(item) ? null : groceryItemKey(item)"
                >平替</button>
                <view v-if="batchPriceMode && !checkedKeys.has(groceryItemKey(item))" class="batch-price-field">
                  <text>¥</text>
                  <input
                    class="batch-price-input"
                    type="digit"
                    :value="batchPriceDrafts[groceryItemKey(item)] ?? ''"
                    :placeholder="batchPricePlaceholder(item)"
                    :aria-label="`${item.name}实际付款金额`"
                    :disabled="calibrationAction !== null"
                    :maxlength="12"
                    :focus="batchPriceFocus === `${group.id}:${groceryItemKey(item)}`"
                    :confirm-type="nextBatchPriceRows.has(`${group.id}:${groceryItemKey(item)}`) ? 'next' : 'done'"
                    @input="onBatchPriceInput(groceryItemKey(item), $event)"
                    @confirm="focusNextBatchPrice(`${group.id}:${groceryItemKey(item)}`)"
                    @blur="clearBatchPriceFocus(`${group.id}:${groceryItemKey(item)}`)"
                  />
                </view>
                <text v-else-if="batchPriceMode" class="item-price">约{{ formatMoney(referenceItemOffer(item).amount) }}</text>
                <button
                  v-else
                  class="item-price item-compare-trigger"
                  :aria-label="`${item.name}，预估${itemEstimateLabel(item)}，查看单品比价`"
                  @tap="itemCompareKey = groceryItemKey(item)"
                >约{{ itemEstimateLabel(item) }}</button>
              </view>
              <view v-if="substituteKey === groceryItemKey(item) && !batchPriceMode" class="row-wrap substitute-options">
                <button
                  v-for="name in item.substitutes"
                  :key="name"
                  class="pill"
                  :disabled="scopePending || locationBusy || checkinPending || relayCopying"
                  @tap="applySubstitute(item, name)"
                >换成{{ name }}</button>
              </view>
            </view>
          </template>
        </view>
        <view v-if="selectedBatch === 'all' && store.grocery.ready_to_cook_items.length" class="grocery-group">
          <text class="group-title">已选净菜包</text>
          <view v-for="item in store.grocery.ready_to_cook_items" :key="item.sku_keyword" class="detail-row row-between">
            <view>
              <text class="detail-name">{{ item.sku_keyword }}</text>
              <text class="muted-text block">{{ formatMoney(item.estimated_price) }} · 省 {{ item.saves_minutes }} 分钟洗切</text>
            </view>
            <button class="text-button" @tap="copySingle(item.sku_keyword)">复制词</button>
          </view>
        </view>
        <view v-if="checkedCount > 0" class="row-wrap shopping-actions">
          <button v-if="remainingItems.length > 0" class="pill" :disabled="relayCopying || checkinPending" @tap="copyRemainingItems">
            📋 只复制剩余 {{ remainingItems.length }} 项
          </button>
          <button class="text-button" :disabled="relayCopying || checkinPending" @tap="confirmResetChecked">
            🔄 重置勾选
          </button>
        </view>
        <button
          v-if="checkedCount > 0"
          class="pill fridge-checkin"
          :loading="checkinPending"
          :disabled="checkinPending || relayCopying || scopePending || locationBusy"
          @tap="checkinPurchasedItems"
        >🧊 已购 {{ checkedCount }} 项一键入库冰箱</button>

        <view v-for="{ id, label, items } in stockedGroups" :key="id" class="stock-group">
          <button class="row-between fold-trigger" :aria-expanded="stockOpen[id]" @tap="stockOpen[id] = !stockOpen[id]">
            <text>{{ label }} ({{ items.length }}项)</text>
            <text>{{ stockOpen[id] ? '▴' : '▾' }}</text>
          </button>
          <template v-if="stockOpen[id]">
            <view v-for="item in items" :key="groceryItemKey(item)" class="row-between stock-row">
              <button
                :class="['check-button', { checked: confirmedStockKeys.includes(groceryItemKey(item)) }]"
                :aria-label="'核对已有 ' + item.name"
                :aria-pressed="confirmedStockKeys.includes(groceryItemKey(item))"
                @tap="toggleStockCheck(groceryItemKey(item))"
              >{{ confirmedStockKeys.includes(groceryItemKey(item)) ? '✓' : '' }}</button>
              <text class="stock-name">{{ item.name }}</text>
              <text class="muted-text">{{ item.total_amount }}{{ item.unit }}</text>
            </view>
          </template>
        </view>
      </view>
      <view v-if="batchPriceMode" class="batch-price-spacer">
        <view class="row-between batch-price-bar">
          <text class="batch-price-count" aria-live="polite">{{ batchPriceFeedback || `已修改 ${batchPriceEntries.length} 项` }}</text>
          <button
            class="primary batch-price-save"
            :loading="calibrationAction === 'batch'"
            :disabled="calibrationAction !== null || !batchPriceEntries.length"
            @tap="saveBatchPrices"
          >保存全部校准</button>
        </view>
      </view>
    </template>
    <view v-else-if="store.loading || store.locating" aria-busy="true" aria-label="正在加载采购单">
      <view v-for="card in 2" :key="card" class="card loading-card">
        <view class="loading-title" />
        <view class="loading-line" />
        <view class="loading-line loading-short" />
      </view>
    </view>
    <view v-else-if="!store.groceryQuoteStale && !store.groceryQuoteLoading" class="card empty muted-text">
      菜单选好后，这里会生成采购单。
    </view>


    <view class="card more-tools">
      <button class="row-between fold-trigger tools-trigger" :aria-expanded="moreToolsOpen" @tap="moreToolsOpen = !moreToolsOpen">
        <view>
          <text class="section-title block">⚙️ 更多比价工具</text>
          <text class="muted-text block">拆单详情 · 会员/券 · 屏蔽平台 · 菜市场 · 降价雷达 · 实价校准</text>
        </view>
        <text aria-hidden="true">{{ moreToolsOpen ? '▴' : '▾' }}</text>
      </button>
      <view v-if="moreToolsOpen" class="tools-content">
        <view class="tool-section row-wrap">
          <button class="pill" :disabled="locationBusy" @tap="locationPicker?.pickMapPoint()">🗺 地图选点</button>
          <button class="pill" @tap="openReceipt">🧾 实价校准 / 小票核对</button>
          <button v-if="store.grocery" class="pill" @tap="openSharePreview">📊 比价战报</button>
          <button v-if="store.grocery" class="pill" @tap="copyShoppingList">复制{{ batchListNames[selectedBatch] }}</button>
        </view>
        <view v-if="store.grocery?.location_summary || store.grocery?.market_index_note" class="tool-section">
          <text v-if="store.grocery.location_summary" class="muted-text block">{{ store.grocery.location_summary }}</text>
          <text v-if="store.grocery.market_index_note" class="muted-text block">{{ store.grocery.market_index_note }}</text>
        </view>

        <view v-if="store.grocery && !store.groceryQuoteStale" id="grocery-split-details" class="tool-section">
          <button class="row-between fold-trigger" :aria-expanded="splitDetailsOpen" @tap="splitDetailsOpen = !splitDetailsOpen">
            <text>🔀 智能双平台拆单</text>
            <text>{{ splitDetailsOpen ? '▴' : '▾' }}</text>
          </button>
          <template v-if="splitDetailsOpen">
            <template v-if="splitLegs.length">
              <view class="row-wrap">
                <text class="detail-money">预估结算 {{ formatMoney(splitTotal) }}</text>
                <text v-if="splitSavings > 0" class="badge best-badge">较一站购预计省 {{ formatMoney(splitSavings) }}</text>
              </view>
              <text v-if="splitReason" class="muted-text block">{{ splitReason }}</text>
              <view v-for="leg in splitLegs" :key="leg.platform_id" class="split-leg">
                <view class="row-between">
                  <text class="detail-name">{{ leg.platform_name }}</text>
                  <text class="detail-money">{{ formatMoney(leg.estimated_checkout_payable_total) }}</text>
                </view>
                <text class="muted-text block">{{ leg.item_names.join('、') }}</text>
                <view class="row-between split-leg-actions">
                  <text class="muted-text">运费 {{ formatMoney(leg.delivery_fee) }}</text>
                  <button class="pill" @tap="relaySplitLeg(leg)">复制该单并跳转 ›</button>
                </view>
              </view>
            </template>
            <text v-else class="muted-text block">当前清单暂无可用的双平台拆单方案。</text>
          </template>
        </view>

        <view v-if="nextDayOffer && !store.groceryQuoteStale" id="grocery-pickup-details" class="tool-section row-between pickup-offer">
          <view>
            <text class="detail-name block">📦 {{ nextDayOffer.platform.platform_name }}次日自提</text>
            <text class="muted-text block">
              预估结算 {{ formatMoney(nextDayOffer.total) }} · 免运费<text v-if="nextDayOffer.savings > 0"> · 较即时达预计省 {{ formatMoney(nextDayOffer.savings) }}</text>
            </text>
          </view>
          <button class="pill" @tap="onRelayPlatform(nextDayOffer.platform)">复制清单去自提 ›</button>
        </view>
        <view :class="['market-comparison', { 'market-worth-walking': wetMarketBenchmark?.worth_walking }]">
          <view class="row-between market-summary">
            <view v-if="wetMarketBenchmark" class="market-details">
              <text class="market-title block">🥬 菜市场按需散称约 ¥{{ wetMarketBenchmark.loose_weight_total.toFixed(1) }}</text>
              <text class="market-advice block">{{ estimateCopy(wetMarketBenchmark.advice) }}</text>
            </view>
            <text v-else class="market-title">🥬 菜市场</text>
            <button class="pill market-button" :aria-expanded="nearbyMarketsOpen" @tap="nearbyMarketsOpen = !nearbyMarketsOpen">
              {{ nearbyMarketsOpen ? '收起菜市场 ⌃' : '🗺 附近菜市场 ›' }}
            </button>
          </view>
          <view v-if="nearbyMarketsOpen" class="market-list">
            <view v-if="store.nearbyMarketsStatus === 'idle'" class="row-between market-row">
              <text class="muted-text">选择地点后查看附近菜市场。</text>
              <button class="pill market-button" @tap="locationOpen = true">选择地点</button>
            </view>
            <text v-else-if="store.nearbyMarketsStatus === 'loading'" class="muted-text" aria-live="polite">正在查找附近菜市场…</text>
            <view v-else-if="store.nearbyMarketsStatus === 'error'" class="row-between market-row">
              <text class="muted-text">附近菜市场加载失败。</text>
              <button class="pill market-button" @tap="store.loadNearbyMarkets()">重试</button>
            </view>
            <text v-else-if="!store.nearbyMarkets.length" class="muted-text">当前地点附近暂无菜市场。</text>
            <template v-else>
              <view v-for="market in store.nearbyMarkets" :key="market.id" class="row-between market-row">
                <view class="market-details">
                  <view class="row-wrap market-identity">
                    <text class="detail-name">{{ market.name }}</text>
                    <text v-if="market.distance_meters != null" class="muted-text">距 {{ formatMarketDistance(market.distance_meters) }}</text>
                  </view>
                  <text v-if="market.address" class="muted-text block">{{ market.address }}</text>
                </view>
                <button class="pill market-button" :aria-label="`导航到${market.name}`" @tap="openMapNavigation(market)">🧭 去导航</button>
              </view>
            </template>
          </view>
        </view>
        <GroceryPriceRadar
          :expanded="radarOpen"
          :added-recipe-ids="radarMenuRecipeIds"
          :add-busy="radarAddBusy"
          :radar="radar"
          @toggle="radarOpen = !radarOpen"
          @add-recipe="addRadarDish"
        />
        <GroceryFrequentRestock :restock="frequentRestock" />
        <view v-if="store.grocery" class="tool-section">
          <text class="section-title">会员、红包与平台偏好</text>
          <view class="platform-preferences">
            <button class="row-between platform-preferences-toggle" :aria-expanded="platformPreferencesOpen" @tap="platformPreferencesOpen = !platformPreferencesOpen">
              <text>⚙️ 平台筛选 / 常用偏好</text>
              <text>{{ platformPreferencesOpen ? '⌃' : '⌄' }}</text>
            </button>
            <view v-if="platformPreferencesOpen" class="platform-preferences-body">
              <view class="row-between platform-preference-row">
                <text>隐藏未开通平台</text>
                <switch :checked="store.hideUnavailablePlatforms" color="#16a34a" aria-label="隐藏未开通平台" @change="toggleHideUnavailable" />
              </view>
              <view
                v-for="row in allPlatformRows"
                :key="row.id"
                :class="['row-between', 'platform-preference-row', { 'platform-muted': row.disabled || row.unavailable }]"
              >
                <view class="platform-preference-name">
                  <text>{{ row.name }}</text>
                  <text v-if="row.disabled" class="badge">已屏蔽</text>
                  <text v-else-if="row.unavailable" class="badge">未开通</text>
                </view>
                <view class="row-wrap platform-preference-actions">
                  <button
                    :class="['pill', 'platform-star', { 'platform-starred': row.preferred }]"
                    :aria-label="`${row.preferred ? '取消常用' : '设为常用'}${row.name}`"
                    :aria-pressed="row.preferred"
                    @tap="store.togglePreferredPlatform(row.id)"
                  >{{ row.preferred ? '⭐' : '☆' }}</button>
                  <button class="pill" :aria-label="`${store.disabledPlatforms.includes(row.id) ? '启用' : '屏蔽'}${row.name}`" @tap="store.toggleDisabledPlatform(row.id)">
                    {{ store.disabledPlatforms.includes(row.id) ? '启用' : '屏蔽' }}
                  </button>
                </view>
              </view>
            </view>
          </view>
          <view class="member-options">
            <text class="member-heading">🎫 已有会员/神券（点选即更新预估）</text>
            <view class="row-wrap member-chips">
              <button
                v-for="{ id, label } in memberOptions"
                :key="id"
                :class="['pill', 'member-chip', { 'member-selected': store.memberPlatforms.includes(id) }]"
                :aria-pressed="store.memberPlatforms.includes(id)"
                :disabled="scopePending || locationBusy"
                @tap="onToggleMemberPlatform(id)"
              >{{ label }}</button>
            </view>
          </view>
          <view class="coupon-options">
            <button
              class="row-between coupon-toggle"
              :aria-expanded="couponOpen"
              @tap="toggleCouponOptions"
            >
              <text>🧧 填手头红包</text>
              <view class="row-wrap coupon-badge">
                <text v-if="couponSummary.count" class="badge">已填 {{ couponSummary.count }} 张券 · {{ formatMoney(couponSummary.total) }}</text>
                <text aria-hidden="true">{{ couponOpen ? '⌃' : '⌄' }}</text>
              </view>
            </button>
            <view v-if="couponOpen" class="coupon-fields">
              <text class="muted-text">按平台填 0–50 元，可叠加会员权益</text>
              <view class="row-wrap coupon-chips">
                <button
                  v-for="id in shoppingPlatforms"
                  :key="id"
                  :class="['pill', { 'coupon-selected': couponPlatform === id }]"
                  :aria-pressed="couponPlatform === id"
                  @tap="onSelectCouponPlatform(id)"
                >{{ id === 'duoduo' ? '多多买菜' : pricePlatformLabels[id] }}{{ store.platformCoupons[id] ? ' ' + formatMoney(store.platformCoupons[id] ?? 0) : '' }}</button>
              </view>
              <view class="row-wrap coupon-chips">
                <button
                  v-for="amount in couponPresets"
                  :key="amount"
                  class="pill"
                  :disabled="scopePending || locationBusy"
                  @tap="addCouponAmount(amount)"
                >+¥{{ amount }}</button>
              </view>
              <view class="row-wrap coupon-chips">
                <input
                  :value="couponAmount"
                  class="coupon-amount"
                  type="digit"
                  :maxlength="8"
                  placeholder="手填金额（元）"
                  aria-label="手填红包金额（元）"
                  confirm-type="done"
                  :disabled="scopePending || locationBusy"
                  @input="onCouponAmountInput"
                  @blur="applyCouponInput()"
                  @confirm="applyCouponInput()"
                />
                <button
                  class="pill"
                  :disabled="(!couponSummary.count && !couponAmount) || scopePending || locationBusy"
                  @tap="onClearCoupons"
                >清零全部</button>
              </view>
            </view>
            <view v-if="store.couponPricingPending" class="row-wrap coupon-status" aria-live="polite">
              <text class="muted-text">正在更新红包报价…</text>
            </view>
          </view>
          <view class="row-wrap fulfillment-tabs">
            <button
              :class="['pill', { 'fulfillment-selected': !store.includeNextDayQuotes }]"
              :aria-pressed="!store.includeNextDayQuotes"
              @tap="chooseFulfillment(false)"
            >⚡ 今晚即时达{{ bestInstantEta ? ` · ${bestInstantEta}` : '' }}{{ store.grocery ? ` (${availableInstantCount}家)` : '' }}</button>
            <button
              :class="['pill', { 'fulfillment-selected': store.includeNextDayQuotes }]"
              :aria-pressed="store.includeNextDayQuotes"
              @tap="chooseFulfillment(true)"
            >📦 含次日自提{{ store.grocery && store.includeNextDayQuotes ? ` (${availablePlatformCount}家)` : '' }}</button>
          </view>
        </view>
        <template v-if="store.grocery">
          <view class="tool-section">
            <view class="row-wrap">
              <button
                v-if="batchPriceMode || remainingItems.length"
                class="pill"
                :aria-pressed="batchPriceMode"
                :disabled="calibrationAction !== null"
                @tap="toggleBatchPriceMode"
              >{{ batchPriceMode ? '退出调价' : '⚡ 批量调价' }}</button>
              <button v-if="pantryItems.length"
                class="pill" :disabled="scopePending || locationBusy || store.groceryQuoteLoading" @tap="onToggleStaples"
              >{{ store.excludePantryStaples ? '常备调料加入待购' : '常备调料设为免买' }}</button>
            </view>
            <button class="row-between fold-trigger" :aria-expanded="ingredientDetailsOpen" @tap="ingredientDetailsOpen = !ingredientDetailsOpen">
              <text>食材价格明细</text>
              <text>{{ ingredientDetailsOpen ? '▴' : '▾' }}</text>
            </button>
            <template v-if="ingredientDetailsOpen">
              <text v-if="!purchasableItems.length" class="muted-text">当前清单暂无待购食材。</text>
              <view v-for="item in purchasableItems" :key="groceryItemKey(item)" class="detail-row">
                <view class="row-between">
                  <text class="detail-name">{{ item.name }}</text>
                  <button v-if="item.search_keyword" class="text-button" @tap="copySingle(item.search_keyword)">复制词</button>
                </view>
                <view class="row-wrap">
                  <text v-if="item.seasonal_tag?.trim()" class="badge">🌿 {{ item.seasonal_tag }}</text>
                  <text v-if="item.is_optional" class="badge">可选</text>
                  <text v-if="item.substituted_from" class="badge best-badge">平替自 {{ item.substituted_from }}</text>
                  <text v-if="item.fridge_deducted_amount > 0" class="badge best-badge">冰箱已抵 {{ item.fridge_deducted_amount }}{{ item.unit }}</text>
                </view>
                <text v-if="item.used_in_dishes?.length" class="muted-text block">{{ item.used_in_dishes.join(' · ') }}</text>
                <view class="row-wrap package-row">
                  <text v-if="!item.in_fridge">
                    {{ groceryItemOffer(item).pack || '按需购买' }}
                    <template v-if="groceryItemOffer(item).platform"> · {{ groceryItemOffer(item).platform }}</template>
                    · 约 {{ formatMoney(groceryItemOffer(item).amount) }}
                  </text>
                  <button
                    v-if="(itemUnitPrices.get(groceryItemKey(item))?.length ?? 0) >= 2"
                    class="badge unit-price-badge unit-price-toggle"
                    :aria-expanded="expandedUnitPriceKey === groceryItemKey(item)"
                    @tap="toggleUnitPrices(groceryItemKey(item))"
                  >
                    <text>{{ groceryItemOffer(item).unitPrice || '各平台折算价' }}</text>
                    <text aria-hidden="true">{{ expandedUnitPriceKey === groceryItemKey(item) ? '⌃' : '⌄' }}</text>
                  </button>
                  <text v-else-if="groceryItemOffer(item).unitPrice" class="badge unit-price-badge">{{ groceryItemOffer(item).unitPrice }}</text>
                  <text v-if="!groceryItemOffer(item).platform" :class="['badge', { 'best-badge': item.price_source === 'user_calibrated' }]">
                    {{ priceSourceLabels[item.price_source] }}
                  </text>
                  <text
                    v-if="item.price_trend_label?.trim()"
                    class="badge price-trend-badge"
                    :class="{
                      'trend-down': item.is_historical_low || (item.price_delta ?? 0) < 0,
                      'trend-up': !item.is_historical_low && (item.price_delta ?? 0) > 0,
                    }"
                  >{{ item.price_trend_label }}</text>
                  <button v-if="!batchPriceMode" class="text-button quick-price-button" :disabled="calibrationAction !== null" @tap="openQuickPrice(item)">
                    改实价
                  </button>
                </view>
                <scroll-view
                  v-if="expandedUnitPriceKey === groceryItemKey(item) && (itemUnitPrices.get(groceryItemKey(item))?.length ?? 0) >= 2"
                  scroll-x
                  class="unit-price-comparison"
                  aria-label="各平台每斤折算价"
                >
                  <view class="unit-price-offers">
                    <text
                      v-for="offer in itemUnitPrices.get(groceryItemKey(item))"
                      :key="offer.id"
                      :class="['badge', 'unit-price-offer', { 'best-badge': offer.isLowest }]"
                    >{{ offer.name }} {{ formatMoney(offer.price) }}/斤{{ offer.isLowest ? ' · 最低' : '' }}</text>
                  </view>
                </scroll-view>
                <text v-if="!itemPrices.get(groceryItemKey(item))?.lowestPackOffer && itemPrices.get(groceryItemKey(item))?.lowestLabel" class="badge best-badge ingredient-best">
                  {{ itemPrices.get(groceryItemKey(item))?.lowestLabel }}
                </text>
                <text v-if="itemPrices.get(groceryItemKey(item))?.pickupLabel" class="badge pickup-label ingredient-best">
                  {{ itemPrices.get(groceryItemKey(item))?.pickupLabel }}
                </text>
                <text v-if="item.substitutes.length" class="muted-text block">可替换为{{ item.substitutes.join('、') }}</text>
                <view
                  v-if="!item.in_fridge && (item.storage_tip || item.buy_batch === 'midweek_topup')"
                  class="row-wrap muted-text storage-tip"
                >
                  <text v-if="item.storage_tip">🧊 {{ item.storage_tip }}</text>
                  <text v-if="item.buy_batch === 'midweek_topup'" class="badge best-badge">周中补鲜</text>
                </view>
              </view>
            </template>
          </view>
          <view v-if="relayItems.length" class="shopping-relay">
            <view class="row-wrap relay-heading">
              <text class="relay-title">🛒 逐词搜购接力</text>
              <text class="relay-count">待购 {{ remainingItems.length }} 项 · 待搜 {{ relaySearchItems.length }} 项</text>
            </view>
            <view v-if="currentRelayItem" class="row-wrap relay-product">
              <text class="relay-keyword">{{ currentRelayItem.search_keyword }}</text>
              <text>{{ currentRelayItem.total_amount }}{{ currentRelayItem.unit }}</text>
              <text v-if="currentRelayPrice?.lowestLabel" class="badge best-badge">{{ currentRelayPrice.lowestLabel }}</text>
              <text v-if="currentRelayPrice?.pickupLabel" class="badge pickup-label">{{ currentRelayPrice.pickupLabel }}</text>
            </view>
            <view v-if="relayPurchaseItem" class="row-wrap relay-actions">
              <text v-if="copiedRelayItem" class="relay-message">已复制「{{ copiedRelayItem.search_keyword }}」</text>
              <button
                class="pill relay-jump"
                :aria-label="'标记已购 ' + relayPurchaseItem.name"
                :disabled="relayCopying || checkinPending"
                @tap="markRelayPurchased(groceryItemKey(relayPurchaseItem))"
              >✓ 标记已购</button>
            </view>
            <view class="row-wrap relay-actions">
              <button
                v-if="currentRelayItem"
                class="primary relay-next"
                :loading="relayCopying"
                :disabled="relayCopying || checkinPending"
                @tap="copyRelayKeyword"
              >复制搜购词并下一项 ›</button>
              <button v-if="relayTarget" class="pill relay-jump" :disabled="relayCopying" @tap="openRelayPlatform">去最省平台 ›</button>
            </view>
            <view v-if="relaySearchItems.length > 1 || !currentRelayItem" class="row-wrap relay-tools">
              <button v-if="currentRelayItem" class="text-button" :disabled="relayCopying || checkinPending" @tap="skipRelayItem">⏭️ 暂跳过</button>
              <button v-else class="text-button" :disabled="relayCopying || checkinPending" @tap="resetRelay">重新接力</button>
            </view>
          </view>
          <view class="tool-section">
            <button class="row-between fold-trigger" :aria-expanded="platformDetailsOpen" @tap="platformDetailsOpen = !platformDetailsOpen">
              <text>各平台报价详情</text>
              <text>{{ platformDetailsOpen ? '▴' : '▾' }}</text>
            </button>
            <template v-if="platformDetailsOpen">
            <button
              v-if="store.grocery && store.hideUnavailablePlatforms && hiddenPlatformCount > 0"
              class="text-button hidden-platform-toggle"
              :aria-expanded="showHiddenPlatforms"
              @tap="showHiddenPlatforms = !showHiddenPlatforms"
            >{{ showHiddenPlatforms ? '收起未开通/已屏蔽平台 ⌃' : `已隐藏 ${hiddenPlatformCount} 个未开通/已屏蔽平台，点击展开` }}</button>
            <view
              v-for="{ id, name, quote: platform, pickup, eta, disabled, unavailable, preferred } in (store.grocery ? platformRows : [])"
              :key="id"
              :class="['platform-card', {
                'best-deal': id === oneStopPlatform?.platform_id,
                'platform-muted': disabled || unavailable,
                'platform-card-selected': id === selectedPricePlatform,
              }]"
            >
              <view class="row-between title-row">
                <view class="row-wrap">
                  <text class="platform-name">{{ name }}</text>
                  <text v-if="preferred" class="badge platform-starred">⭐ 常用</text>
                  <text v-if="id === oneStopPlatform?.platform_id" class="badge best-badge">推荐一站购</text>
                </view>
                <text v-if="disabled" class="badge">已屏蔽</text>
                <text v-else-if="platform" class="badge" :class="{ 'best-badge': platform.is_covered_in_city === true }">
                  {{ coverageLabel(platform, pickup) }}
                </text>
              </view>
              <text v-if="eta" :class="['badge', 'platform-eta', { 'pickup-label': pickup }]">{{ eta }}</text>
              <text v-if="platform?.coverage_note" class="muted-text block">{{ platform.coverage_note }}</text>
              <view v-if="platform?.benefit_summary" class="row-wrap member-benefit-row">
                <text class="badge member-benefit">🎫 {{ estimateCopy(platform.benefit_summary) }}</text>
              </view>
              <template v-if="platform && hasCheckoutQuote(platform)">
                <view class="row-wrap price-row">
                  <text class="platform-payable">{{ formatMoney(platform.estimated_checkout_payable_total) }}</text>
                  <text class="muted-text">包装预估结算 · {{ pricingModeLabels[platform.pricing_mode] }}</text>
                </view>
                <view class="row-wrap platform-tags">
                  <text v-if="platform.promo_tag" class="badge promo-badge">{{ platform.promo_tag }}</text>
                  <text v-if="platformSavings(platform) > 0" class="badge best-badge">较最贵平台预计省 {{ formatMoney(platformSavings(platform)) }}</text>
                </view>
                <text class="muted-text block">用量摊算 {{ formatMoney(platform.estimated_payable_total) }}</text>
                <text class="muted-text block">
                  包装商品 {{ formatMoney(platform.estimated_checkout_basket_total) }} · {{ checkoutShippingText(platform) }}
                </text>
                <view v-if="platform.smart_fillers?.length" class="filler-suggestions">
                  <text class="filler-heading">🔥 免运费凑单神器</text>
                  <view class="row-wrap">
                    <button
                      v-for="filler in platform.smart_fillers"
                      :key="filler.name"
                      :class="['pill', 'filler-pill', 'smart-filler-pill', { 'filler-saving': filler.net_extra_cost <= 0 }]"
                      @tap="copyFiller(filler)"
                    >
                      <text v-if="filler.net_extra_cost <= 0">🔥 凑单预计省 ¥{{ Math.abs(filler.net_extra_cost).toFixed(1) }} · {{ filler.name }} ({{ filler.pack_label }} ¥{{ filler.estimated_price }})</text>
                      <text v-else>凑 {{ filler.name }} ¥{{ filler.estimated_price }} · 预计多花 ¥{{ filler.net_extra_cost.toFixed(1) }} 免运费</text>
                    </button>
                  </view>
                </view>
                <view v-else-if="platform.checkout_free_shipping_gap > 0 && platform.filler_suggestions?.length" class="row-wrap filler-suggestions">
                  <text class="muted-text">顺手凑单</text>
                  <button v-for="item in platform.filler_suggestions" :key="item" class="pill filler-pill" @tap="copyFiller(item)">{{ item }}</button>
                </view>
                <view :id="`grocery-purchase-${id}`" class="row-between platform-actions">
                  <button
                    v-if="platform.dish_quotes.length"
                    class="text-button"
                    @tap="expandedPlatform = expandedPlatform === id ? null : id"
                  >{{ expandedPlatform === id ? '收起分摊 ⌃' : '按菜分摊 ⌄' }}</button>
                  <button class="pill relay-button" @tap="onRelayPlatform(platform)">
                    复制并前往{{ selectedPricePlatform === id ? name : '' }} ›
                  </button>
                </view>
                <view v-if="expandedPlatform === id" class="platform-costs">
                  <view v-for="(dish, dishIndex) in platform.dish_quotes" :key="dishIndex" class="detail-row row-between">
                    <text>{{ dish.dish_name }}</text>
                    <text class="muted-text">包装 {{ formatMoney(dish.estimated_checkout_cost) }} · 用量 {{ formatMoney(dish.estimated_usage_cost) }}</text>
                  </view>
                </view>
              </template>
              <text v-else-if="!disabled && !platform?.coverage_note" class="muted-text block">当前清单暂无报价</text>
            </view>
            <text v-if="store.grocery?.pricing_disclaimer" class="muted-text pricing-note">{{ store.grocery.pricing_disclaimer }}</text>
            </template>
          </view>
          <view v-if="store.grocery.dish_cost_breakdowns.length" class="tool-section">
            <text class="section-title">每道菜成本明细</text>
            <view v-for="(dish, dishIndex) in store.grocery.dish_cost_breakdowns" :key="dishIndex" class="detail-row">
              <view class="row-between">
                <text class="detail-name">{{ dish.dish_name }}</text>
                <text class="detail-money">{{ formatMoney(dish.checkout_cost) }}</text>
              </view>
              <view class="row-wrap muted-text">
                <text>用量 {{ formatMoney(dish.usage_cost) }}</text>
                <text v-if="dish.fridge_saved > 0">冰箱食材预计省 {{ formatMoney(dish.fridge_saved) }}</text>
                <text v-if="dish.calibrated_items_count > 0">实测 {{ dish.calibrated_items_count }} 项</text>
              </view>
            </view>
          </view>
          <view v-if="hasProcurementBatches" class="tool-section">
            <text class="section-title">📅 一周智能分批采买（防放坏）</text>
            <view v-for="batch in procurementBatches" :key="batch.batch_id" class="procurement-batch">
              <view class="row-between title-row">
                <text class="detail-name">{{ batch.title }}</text>
                <text class="detail-money">约 {{ formatMoney(batch.estimated_checkout_total) }}</text>
              </view>
              <text v-if="batch.subtitle" class="muted-text block">{{ batch.subtitle }}</text>
              <text v-if="batch.recommended_channel_hint" class="muted-text block">💡 {{ batch.recommended_channel_hint }}</text>
            </view>
          </view>
          <view v-if="takeoutSavings" class="takeout-savings">
            <view class="row-wrap takeout-heading">
              <text>🍱 自制 vs 点外卖</text>
              <text class="takeout-amount">预计省 {{ formatMoney(takeoutSavings.saved_vs_takeout) }} · {{ takeoutSavings.saved_pct }}%</text>
            </view>
            <view class="row-wrap takeout-detail">
              <text>自制预估 {{ formatMoney(takeoutSavings.self_cook_cost) }} · 外卖约 {{ formatMoney(takeoutSavings.estimated_takeout_cost) }}</text>
              <text v-if="takeoutSavings.fun_equivalent">{{ estimateCopy(takeoutSavings.fun_equivalent) }}</text>
            </view>
          </view>
        </template>
      </view>
    </view>

    <LocationPickerSheet
      ref="locationPicker"
      :open="locationOpen"
      @close="closeLocation"
      @updated="onLocationUpdated"
    />

    <GroceryBattleReportSheet
      :open="shareOpen && !!store.grocery"
      :mode="shareMode"
      :report-text="reportText"
      :relay-text="relayText"
      :markdown-table-text="markdownTableText"
      :stale="store.groceryQuoteStale"
      @close="shareOpen = false"
      @change-mode="shareMode = $event"
      @copy="vibrateLight"
    />

    <view v-if="receiptOpen" class="sheet-layer">
      <view class="sheet-backdrop" @tap="closeReceipt" @touchmove.stop.prevent />
      <view class="receipt-sheet">
        <view class="sheet-header row-between">
          <text class="section-title">小票实价校准</text>
          <button class="sheet-close" aria-label="关闭" @tap="closeReceipt">×</button>
        </view>
        <form class="receipt-form" @submit="onParseReceipt">
          <picker
            class="receipt-platform"
            mode="selector"
            :range="receiptPlatformOptions"
            :value="receiptPlatformIndex"
            :disabled="calibrationAction !== null"
            @change="onReceiptPlatformChange"
          >
            <view class="row-between">
              <text>小票平台</text>
              <text>{{ receiptPlatformOptions[receiptPlatformIndex] }} ›</text>
            </view>
          </picker>
          <textarea
            v-model="receiptText"
            name="receiptText"
            class="receipt-input"
            :maxlength="10000"
            :disabled="calibrationAction !== null"
            aria-label="小票文本"
            placeholder="每行填写品名、规格和小票价，如：鸡蛋 10个 12.90元"
          />
          <button
            class="primary"
            form-type="submit"
            :loading="calibrationAction === 'parse'"
            :disabled="calibrationAction !== null"
          >识别并保存</button>
        </form>
        <text v-if="receiptStatus" class="receipt-status muted-text">{{ receiptStatus }}</text>
        <scroll-view v-if="store.priceCalibrations.length" scroll-y class="calibration-list">
          <view class="calibration-content">
            <view v-for="item in store.priceCalibrations" :key="item.id" class="detail-row row-between">
              <view>
                <text class="detail-name">{{ item.ingredient_name }}</text>
                <text class="muted-text block">
                  {{ pricePlatformLabels[item.platform_id] }} · {{ item.pack_size }}{{ item.pack_unit }} / {{ formatMoney(item.pack_price) }}
                </text>
              </view>
              <button
                class="text-button"
                :loading="calibrationAction === item.id"
                :disabled="calibrationAction !== null"
                @tap="onDeleteCalibration(item.id)"
              >删除</button>
            </view>
          </view>
        </scroll-view>
      </view>
    </view>
    <view v-if="quickPrice" class="sheet-layer">
      <view class="sheet-backdrop" @tap="closeQuickPrice" @touchmove.stop.prevent />
      <view class="receipt-sheet">
        <view class="sheet-header row-between">
          <view>
            <text class="section-title block">改实价</text>
            <text class="detail-name">{{ quickPrice.item.name }}</text>
          </view>
          <button class="sheet-close" aria-label="关闭实价录入" :disabled="calibrationAction === 'quick'" @tap="closeQuickPrice">×</button>
        </view>
        <form class="quick-price-form" @submit="saveQuickPrice">
          <text class="detail-name block">购买平台</text>
          <view class="row-wrap quick-platforms">
            <button
              v-for="id in shoppingPlatforms"
              :key="id"
              :class="['pill', { 'strategy-selected': quickPrice.platformId === id }]"
              :aria-pressed="quickPrice.platformId === id"
              :disabled="calibrationAction !== null"
              @tap="quickPrice.platformId = id"
            >{{ pricePlatformLabels[id] }}</button>
          </view>
          <view class="quick-price-fields">
            <view class="quick-price-field">
              <text class="detail-name block">每包规格</text>
              <view class="quick-price-input">
                <input v-model="quickPrice.packSize" type="digit" :maxlength="12" aria-label="每包规格" :disabled="calibrationAction !== null" />
                <text>{{ quickPrice.packUnit }}</text>
              </view>
            </view>
            <view class="quick-price-field">
              <text class="detail-name block">每包实际付款</text>
              <view class="quick-price-input">
                <text>¥</text>
                <input v-model="quickPrice.packPrice" type="digit" :maxlength="12" placeholder="0.00" aria-label="每包实际付款金额" :disabled="calibrationAction !== null" />
              </view>
            </view>
          </view>
          <text v-if="quickPriceError" class="quick-price-error block" aria-live="polite">{{ quickPriceError }}</text>
          <button class="primary quick-price-submit" form-type="submit" :loading="calibrationAction === 'quick'" :disabled="calibrationAction !== null">
            保存并更新比价
          </button>
        </form>
      </view>
    </view>
    <view v-if="itemCompareTarget" class="sheet-layer">
      <view class="sheet-backdrop" aria-hidden="true" @tap="itemCompareKey = null" @touchmove.stop.prevent />
      <view class="item-compare-sheet" role="dialog" aria-modal="true" :aria-label="`${itemCompareTarget.name}单品比价`">
        <view class="sheet-header row-between">
          <view class="item-compare-heading">
            <text class="section-title block">{{ itemCompareTarget.name }}</text>
            <text class="muted-text block">{{ itemCompareTarget.procurement ? '本批 ' : '' }}{{ groceryItemQuantity(itemCompareTarget) }}</text>
            <text v-if="itemCompareTarget.used_in_dishes?.length" class="muted-text block item-compare-dishes">
              用于：{{ itemCompareTarget.used_in_dishes.join('、') }}
            </text>
          </view>
          <button class="sheet-close" aria-label="关闭单品比价" @tap="itemCompareKey = null">×</button>
        </view>
        <text v-if="store.groceryQuoteStale" class="muted-text block item-compare-summary">报价更新后可查看各平台预估价</text>
        <text v-else-if="itemCompareTarget.procurement?.weeklyItem" class="muted-text block item-compare-summary">各平台报价为整周包装合计</text>
        <scroll-view v-if="!store.groceryQuoteStale" scroll-y class="item-compare-offers" aria-label="各平台单品预估价">
          <view v-for="row in itemCompare.rows" :key="row.id" class="row-between item-compare-offer">
            <view class="item-compare-platform">
              <text>{{ row.name }}</text>
              <text v-if="row.id === itemCompare.bestId" class="badge best-badge">{{ row.pickup ? '自提最省' : '最省' }}</text>
              <text v-else-if="row.id === itemCompare.bestInstantId" class="badge best-badge">即时达最省</text>
            </view>
            <view class="item-compare-price">
              <template v-if="row.amount != null">
                <text class="item-price">约 {{ formatMoney(row.amount) }}</text>
                <text v-if="row.pack" class="muted-text block">{{ row.pack }}</text>
                <text v-if="row.unitPriceLabel" class="muted-text block">{{ row.unitPriceLabel }}</text>
              </template>
              <text v-else class="muted-text">{{ row.status }}</text>
            </view>
            <button
              v-if="!!row.relayPlatform"
              class="text-button item-compare-buy"
              :aria-label="row.canJump ? `去${row.name}买${itemCompareTarget.name}` : `复制${row.name}搜购词`"
              :disabled="relayCopying || scopePending || locationBusy || checkinPending"
              @tap.stop="onRelayItemPlatform(row.id)"
            >{{ row.canJump ? '去买 ›' : '复制搜购词' }}</button>
          </view>
        </scroll-view>
        <text v-if="itemCompare.spread > 0" class="block item-compare-summary">同城最高差价约 {{ formatMoney(itemCompare.spread) }}</text>
        <view class="item-compare-actions">
          <button class="pill" aria-label="复制搜购词" @tap="copySingle(itemCompareTarget.search_keyword || itemCompareTarget.name)">📋 复制搜购词</button>
          <button
            v-if="itemCompareTarget.substitutes.length && !itemCompareTarget.substituted_from"
            class="pill"
            aria-label="展开平替选项"
            :disabled="scopePending || locationBusy || checkinPending || relayCopying"
            @tap="openCompareSubstitutes(itemCompareTarget)"
          >🔄 换平替</button>
        </view>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, nextTick, onScopeDispose, ref, shallowRef, watch } from 'vue'
import { onHide, onShow } from '@dcloudio/uni-app'
import type {
  BuyBatchId, FreeShippingFiller, FrequentGroceryResponse, GroceryCheckinItem, MergedGroceryItem,
  PlatformRelayConfig, PriceCalibrationRequest, PricePlatformId, PriceRadarItem, PriceSource, ReadyToCookOption, ShoppingPlatformId, SplitOrderLeg,
} from '@/types/api'
import GroceryBattleReportSheet from '@/components/GroceryBattleReportSheet.vue'
import GroceryFrequentRestock from '@/components/GroceryFrequentRestock.vue'
import GroceryPlatformBars from '@/components/GroceryPlatformBars.vue'
import GroceryPriceRadar from '@/components/GroceryPriceRadar.vue'
import LocationPickerSheet from '@/components/LocationPickerSheet.vue'
import { pricePlatformLabels, useMealStore } from '@/stores/mealStore'
import {
  addRadarRecipe, checkoutShippingText, coverageLabel, deliveryEtaLabel, estimateCopy as normalizeEstimateCopy, formatBattleReport,
  getRadarMenuRecipeIds, isNextDayPickup, shoppingPlatforms, useGroceryPlatformQuotes, useGroceryPriceRadar, type GroceryShareMode,
} from '@/utils/groceryHelpers'
import { openMapNavigation, relayToGroceryPlatform, vibrateLight } from '@/utils/platform'
import { apiRequest } from '@/utils/request'

const store = useMealStore()
const moreToolsOpen = ref(false)
const radarOpen = ref(false)
const { radar, showRadar, hideRadar } = useGroceryPriceRadar(store)
const radarMenuRecipeIds = computed(() => getRadarMenuRecipeIds(store))
const frequentRestock = shallowRef<FrequentGroceryResponse | null>(null)
let groceryVisible = false
let frequentRestockVersion = 0
let fulfillmentInitialized = false

async function loadFrequentRestock(): Promise<void> {
  const version = ++frequentRestockVersion
  const { activeMenuId, cityName, isOfflineMode } = store
  if (isOfflineMode) {
    frequentRestock.value = null
    return
  }

  const menu = activeMenuId ? `&menu_id=${encodeURIComponent(activeMenuId)}` : ''
  const isCurrent = () => version === frequentRestockVersion && cityName === store.cityName
    && activeMenuId === store.activeMenuId && !store.isOfflineMode
  try {
    const response = await apiRequest<FrequentGroceryResponse>(
      `/api/v1/grocery/frequent-items?city=${encodeURIComponent(cityName)}${menu}&limit=10`,
      'GET', undefined, { skipDedup: true },
    )
    if (isCurrent()) frequentRestock.value = response
  } catch {
    if (isCurrent()) frequentRestock.value = null
  }
}

watch([() => store.cityName, () => store.activeMenuId, () => store.isOfflineMode, () => store.fridgeItems], (
  [city, menuId], [previousCity, previousMenuId],
) => {
  if (city !== previousCity || menuId !== previousMenuId) frequentRestock.value = null
  if (groceryVisible && moreToolsOpen.value) void loadFrequentRestock()
})
watch(moreToolsOpen, (open) => {
  if (!groceryVisible) return
  if (open) {
    void loadFrequentRestock()
    showRadar()
  } else {
    ++frequentRestockVersion
    hideRadar()
  }
})
onScopeDispose(() => { ++frequentRestockVersion })

const selectedBatch = ref<BuyBatchId | 'all'>('all')
const checkedIds = ref<string[]>([])
const checkedStorageKey = computed(() => `grocery-checked:${store.activeMenuId || 'default'}`)
const shoppingView = ref<'list' | 'aisle' | 'dish'>('list')
const shoppingViews = [
  { id: 'list', label: '列表' },
  { id: 'aisle', label: '分区' },
  { id: 'dish', label: '按菜' },
] as const
const foldedAisles = ref<string[]>([])
const foldedDishes = ref<string[]>([])
const foldedGroupIds = computed(() => {
  if (shoppingView.value === 'dish') return foldedDishes.value
  return shoppingView.value === 'aisle' ? foldedAisles.value : []
})
const stockOpen = ref({ fridge: false, pantry: false })
const confirmedStockKeys = ref<string[]>([])
const substituteKey = ref<string | null>(null)
const itemCompareKey = ref<string | null>(null)
const ingredientDetailsOpen = ref(false)
const batchPriceMode = ref(false)
const batchPriceDrafts = ref<Record<string, string>>({})
const batchPriceFocus = ref<string | null>(null)
const batchPriceFeedback = ref('')
const checkinPending = ref(false)
const checkinBatchSize = 50
const relayCopiedIds = ref(new Set<string>())
const deferredRelayKeys = ref<string[]>([])
const lastCopiedRelayKey = ref<string | null>(null)
const relayCopying = ref(false)
const expandedPlatform = ref<string | null>(null)
const selectedPricePlatform = ref<ShoppingPlatformId | null>(null)
const expandedUnitPriceKey = ref<string | null>(null)
const shareOpen = ref(false)
const shareMode = ref<GroceryShareMode>('report')
watch(() => store.grocery, (grocery) => {
  if (!grocery) shareOpen.value = false
}, { flush: 'sync' })
const platformPreferencesOpen = ref(false)
const platformDetailsOpen = ref(false)
const showHiddenPlatforms = ref(false)
const splitDetailsOpen = ref(false)
const scopePending = ref(false)
const locationOpen = ref(false)
const nearbyMarketsOpen = ref(false)
const locationPicker = ref<InstanceType<typeof LocationPickerSheet> | null>(null)
const locationBusy = computed(() => store.locating || store.loading || store.aiLoading)
const radarAddBusy = computed(() => scopePending.value || locationBusy.value || store.groceryQuoteLoading || store.isOfflineMode)
const receiptOpen = ref(false)
const receiptText = ref('')
const receiptPlatformIndex = ref(0)
const receiptStatus = ref('')
const calibrationAction = ref<'parse' | 'quick' | 'batch' | number | null>(null)
const quickPrice = ref<{
  item: MergedGroceryItem
  platformId: ShoppingPlatformId
  packSize: string
  packUnit: string
  packPrice: string
} | null>(null)
const quickPriceError = ref('')

const couponOpen = ref(false)
const couponPlatform = ref<ShoppingPlatformId>(shoppingPlatforms[0])
const couponAmount = ref('')
const couponPresets = [3, 5, 8, 10]
let couponInputTimer: ReturnType<typeof setTimeout> | undefined
const couponSummary = computed(() => {
  const amounts = Object.values(store.platformCoupons)
  return { count: amounts.length, total: amounts.reduce((total, amount) => total + amount, 0) }
})
const memberOptions: { id: ShoppingPlatformId; label: string }[] = [
  { id: 'dingdong', label: '叮咚绿卡(免邮9.6折)' },
  { id: 'xiaoxiang', label: '小象神券' },
  { id: 'pupu', label: '朴朴会员(免邮)' },
  { id: 'qixian', label: '七鲜PLUS' },
  { id: 'hema', label: '盒马X会员(免邮9.2折)' },
  { id: 'duoduo', label: '多多券' },
]
const receiptPlatforms: (PricePlatformId | null)[] = [null, ...shoppingPlatforms]
const receiptPlatformOptions = receiptPlatforms.map((id) => id ? pricePlatformLabels[id] : '自动识别')
const priceSourceLabels: Record<PriceSource, string> = {
  user_calibrated: '实测价',
  affiliate_api: '平台报价',
  reference_estimate: '参考价',
}
const pricingModeLabels: Record<PlatformRelayConfig['pricing_mode'], string> = {
  mixed_calibrated: '含实测价',
  affiliate_api: '平台报价',
  reference_estimate: '参考估算',
}

const batchListNames: Record<BuyBatchId | 'all', string> = {
  all: '采购清单',
  buy_now: '今日先囤清单',
  midweek_topup: '周中补鲜清单',
}
const batchFilters: { id: BuyBatchId | 'all'; label: string }[] = [
  { id: 'all', label: '全部' },
  { id: 'buy_now', label: '🛒 今日先囤' },
  { id: 'midweek_topup', label: '🌿 周中补鲜' },
]
const aisleDefinitions = [
  { id: 'produce', label: '🥦 蔬菜果蔬', order: 1, category: /蔬菜|蔬果|果蔬|水果/ },
  { id: 'meat_egg', label: '🥩 肉禽蛋奶', order: 2, category: /肉禽|肉类|禽肉|乳品|蛋类|蛋奶|奶制品/ },
  { id: 'seafood', label: '🦐 水产海鲜', order: 3, category: /水产|海鲜|鱼虾/ },
  { id: 'tofu_mushroom', label: '🧈 豆菌菇类', order: 4, category: /豆制品|豆腐|豆菌|菌菇|菌类|蘑菇/ },
  { id: 'pantry_other', label: '🧂 粮油调料', order: 5, category: /粮油|调料|常备/ },
]
interface ShoppingItem extends MergedGroceryItem {
  platform_pack_labels?: Partial<Record<ShoppingPlatformId, string>>
  procurement?: {
    id: BuyBatchId
    hasEstimate: boolean
    weeklyItem?: MergedGroceryItem
  }
}
interface GroceryGroup {
  id: string
  label: string
  order: number
  items: ShoppingItem[]
  remaining: number
  dish?: string
  checkoutCost?: number
}
const procurementBatches = computed(() => store.grocery?.procurement_batches ?? [])
const hasProcurementBatches = computed(() => store.mode === 'weekly' && !store.groceryRecipe && procurementBatches.value.length > 0)
const availableBatchFilters = computed(() => batchFilters.filter(({ id }) =>
  id === 'all' || procurementBatches.value.some(({ batch_id }) => batch_id === id),
))
const selectedProcurementBatch = computed(() => procurementBatches.value.find(({ batch_id }) => batch_id === selectedBatch.value))
const substitutionSavings = computed(() => store.grocery?.applied_substitutions_savings ?? 0)
const substitutionCount = computed(() => {
  const grocery = store.grocery
  return grocery ? [...grocery.items, ...grocery.pantry_staples_folded].filter((item) => item.substituted_from).length : 0
})
function groupGroceryItems(items: ShoppingItem[], byAisle: boolean): GroceryGroup[] {
  const groups = new Map<string, GroceryGroup>()
  for (const item of items) {
    const category = item.category || '其他食材'
    const aisle = byAisle ? (aisleDefinitions.find(({ id }) => id === item.aisle_id)
      ?? aisleDefinitions.find(({ order }) => order === item.aisle_order)
      ?? aisleDefinitions.find(({ category: pattern }) => pattern.test(category))
      ?? aisleDefinitions[4]) : undefined
    const id = aisle?.id ?? category
    let group = groups.get(id)
    if (!group) {
      group = { id, label: aisle?.label ?? category, order: aisle?.order ?? 0, items: [], remaining: 0 }
      groups.set(id, group)
    }
    if (aisle && item.aisle_label?.trim()) group.label = item.aisle_label
    if (aisle && item.aisle_order != null && item.aisle_order >= 1 && item.aisle_order <= 5) group.order = item.aisle_order
    group.items.push(item)
    if (!item.in_fridge && !checkedKeys.value.has(groceryItemKey(item))) group.remaining++
  }
  const result = Array.from(groups.values())
  return byAisle ? result.sort((a, b) => a.order - b.order) : result
}
function groupGroceryItemsByDish(items: ShoppingItem[]): GroceryGroup[] {
  const costs = new Map<string, number>()
  if (selectedBatch.value === 'all') {
    for (const { dish_name, checkout_cost } of store.grocery?.dish_cost_breakdowns ?? []) {
      const name = dish_name.trim()
      costs.set(name, (costs.get(name) ?? 0) + checkout_cost)
    }
  }
  const groups = new Map<string, GroceryGroup>()
  for (const item of items) {
    const amounts = Object.entries(item.dish_buy_amounts ?? {})
    const dishes = amounts.length
      ? amounts.filter(([, amount]) => amount > 0).map(([name]) => name)
      : [...new Set((item.used_in_dishes ?? []).map((name) => name.trim()).filter(Boolean))]
    if (!amounts.length && !dishes.length) dishes.push('')
    const pending = !checkedKeys.value.has(groceryItemKey(item))
    for (const dish of dishes) {
      const id = `dish:${dish}`
      let group = groups.get(id)
      if (!group) {
        group = {
          id, label: dish.trim() || '其他待购', order: 0, items: [], remaining: 0, dish,
          checkoutCost: costs.get(dish.trim()),
        }
        groups.set(id, group)
      }
      group.items.push(item)
      if (pending) group.remaining++
    }
  }
  return [...groups.values()]
}
const groceryItems = computed(() => store.grocery?.items ?? [])
const allPurchasableItems = computed(() => groceryItems.value.filter((item) => !item.in_fridge))
const purchasableItemsByBatch = computed(() => {
  const itemsByBatch = new Map<BuyBatchId, ShoppingItem[]>()
  if (!hasProcurementBatches.value) return itemsByBatch

  const items = allPurchasableItems.value
  const mergedItems = new Map(items.map((item) => [groceryItemKey(item), item]))
  for (const { batch_id: batch, items: portions } of procurementBatches.value) {
    const batchItems = portions?.length ? portions.flatMap((portion) => {
      const item = mergedItems.get(groceryItemKey(portion))
      if (!item) return []
      const isSplit = portion.amount !== item.total_amount || portion.packs_needed !== item.packs_needed
      return [{
        ...item,
        name: portion.name,
        total_amount: portion.amount,
        packs_needed: portion.packs_needed,
        estimated_pack_cost: portion.estimated_pack_cost,
        buy_batch: batch,
        procurement: { id: batch, hasEstimate: true, weeklyItem: isSplit ? item : undefined },
      }]
    }) : items.filter((item) => item.buy_batch === batch)
      .map((item) => ({ ...item, procurement: { id: batch, hasEstimate: false } }))
    itemsByBatch.set(batch, batchItems)
  }
  return itemsByBatch
})
const purchasableItems = computed<ShoppingItem[]>(() => {
  const batch = selectedBatch.value
  return batch === 'all' ? allPurchasableItems.value : purchasableItemsByBatch.value.get(batch) ?? []
})
const batchCheckKeys = computed(() => {
  const keys = new Map<string, string[]>()
  for (const items of purchasableItemsByBatch.value.values()) {
    for (const item of items) {
      const key = groceryBaseItemKey(item)
      const batchKeys = keys.get(key) ?? []
      batchKeys.push(groceryItemKey(item))
      keys.set(key, batchKeys)
    }
  }
  return keys
})
const purchasedKeys = computed(() => resolveCheckedIds(checkedIds.value, batchCheckKeys.value))
const checkedKeys = computed(() => {
  const keys = purchasableItems.value.map(groceryItemKey)
  return new Set(keys.filter((key) =>
    (batchCheckKeys.value.get(key) ?? [key]).every((id) => purchasedKeys.value.has(id)),
  ))
})
const itemCompareTarget = computed(() => itemCompareKey.value
  ? purchasableItems.value.find((item) => groceryItemKey(item) === itemCompareKey.value) ?? null
  : null,
)
watch(itemCompareTarget, (item) => {
  if (!item) itemCompareKey.value = null
})
const remainingItems = computed(() => purchasableItems.value.filter((item) => !checkedKeys.value.has(groceryItemKey(item))))
const checkedItems = computed(() => purchasableItems.value.filter((item) => checkedKeys.value.has(groceryItemKey(item))))
const checkedCount = computed(() => checkedItems.value.length)
const hasShoppingItems = computed(() => groceryItems.value.some((item) => !item.in_fridge) || !!store.grocery?.ready_to_cook_items.length)
const groupedItems = computed<GroceryGroup[]>(() => {
  if (shoppingView.value === 'dish') return groupGroceryItemsByDish(purchasableItems.value)
  if (shoppingView.value === 'aisle') return groupGroceryItems(purchasableItems.value, true)
  return [{ id: 'list', label: '', order: 0, items: purchasableItems.value, remaining: remainingItems.value.length }]
})
const pantryItems = computed(() => store.excludePantryStaples
  ? store.grocery?.pantry_staples_folded ?? []
  : groceryItems.value.filter((item) => item.is_pantry_staple),
)
const stockedGroups = computed(() => [
  {
    id: 'fridge' as const, label: '🧊 冰箱已有免买',
    items: groceryItems.value.filter((item) => item.in_fridge && (selectedBatch.value === 'all' || item.buy_batch === selectedBatch.value)),
  },
  { id: 'pantry' as const, label: '🧂 家中常备调料', items: store.excludePantryStaples ? pantryItems.value : [] },
].filter(({ items }) => items.length))
const nextBatchPriceRows = computed(() => {
  const rows: { rowKey: string; firstOccurrence: boolean }[] = []
  const seen = new Set<string>()
  for (const { id, items } of groupedItems.value) {
    if (foldedGroupIds.value.includes(id)) continue
    for (const item of items) {
      const key = groceryItemKey(item)
      if (checkedKeys.value.has(key)) continue
      rows.push({ rowKey: `${id}:${key}`, firstOccurrence: !seen.has(key) })
      seen.add(key)
    }
  }
  // 键盘只向下跳到食材的首个可见输入框，重复行也可以直接编辑。
  const nextRows = new Map<string, string>()
  let nextRow: string | undefined
  for (const { rowKey, firstOccurrence } of rows.reverse()) {
    if (nextRow) nextRows.set(rowKey, nextRow)
    if (firstOccurrence) nextRow = rowKey
  }
  return nextRows
})
const batchPriceEntries = computed(() => purchasableItems.value.flatMap((item) => {
  const key = groceryItemKey(item)
  const amount = batchPriceDrafts.value[key]?.trim()
  return amount && !checkedKeys.value.has(key) ? [{ item, amount }] : []
}))
const relayItems = computed(() => remainingItems.value.filter((item) => item.search_keyword?.trim()))
const relaySearchItems = computed(() => relayItems.value.filter((item) => !relayCopiedIds.value.has(groceryItemKey(item))))
const copiedRelayItem = computed(() => relayItems.value.find((item) => groceryItemKey(item) === lastCopiedRelayKey.value))
const currentRelayItem = computed(() => {
  const items = relaySearchItems.value
  if (!deferredRelayKeys.value.length) return items[0]
  const deferredOrder = new Map(deferredRelayKeys.value.map((key, index) => [key, index]))
  const order = (item: ShoppingItem) => deferredOrder.get(groceryItemKey(item)) ?? -1
  return [...items].sort((a, b) => order(a) - order(b))[0]
})
const relayPurchaseItem = computed(() => copiedRelayItem.value ?? currentRelayItem.value)

function readCheckedIds(key: string): string[] {
  try {
    const saved: unknown = uni.getStorageSync(key)
    return Array.isArray(saved) ? saved.filter((id): id is string => typeof id === 'string') : []
  } catch {
    return []
  }
}

watch(checkedStorageKey, (key) => {
  checkedIds.value = readCheckedIds(key)
}, { immediate: true, flush: 'sync' })

watch([checkedStorageKey, () => store.mode, () => store.groceryRecipe?.id, () => store.ingredientSubstitutions], () => {
  selectedBatch.value = 'all'
  resetRelay()
  expandedPlatform.value = null
  selectedPricePlatform.value = null
  expandedUnitPriceKey.value = null
  substituteKey.value = null
  itemCompareKey.value = null
  confirmedStockKeys.value = []
  stockOpen.value = { fridge: false, pantry: false }
  resetBatchPriceMode()
}, { flush: 'sync' })
watch(() => store.servings, () => {
  itemCompareKey.value = null
  resetRelay()
  resetBatchPriceMode()
}, { flush: 'sync' })

watch([() => !!store.grocery, hasProcurementBatches, selectedProcurementBatch], ([hasQuote, hasBatches, batch]) => {
  if (hasQuote && (!hasBatches || !batch)) selectBatch('all')
}, { flush: 'sync' })

const {
  platformQuotes, visiblePlatformQuotes, platformBarQuotes, allPlatformRows, checkoutQuotes,
  isPlatformDisabled, hasCheckoutQuote, platformPreferenceRank,
} = useGroceryPlatformQuotes(store)
watch(platformBarQuotes, (quotes) => {
  if (!quotes.some(({ platform_id }) => platform_id === selectedPricePlatform.value)) selectedPricePlatform.value = null
})
const availablePlatformRows = computed(() => allPlatformRows.value.filter(({ quote, disabled, unavailable }) => quote && !disabled && !unavailable))
const availablePlatformCount = computed(() => availablePlatformRows.value.length)
const availableInstantCount = computed(() => availablePlatformRows.value.filter(({ pickup }) => !pickup).length)
const itemCompare = computed(() => {
  const target = itemCompareTarget.value
  const item = target?.procurement?.weeklyItem ?? target
  if (!item || store.groceryQuoteStale) return { rows: [], bestId: undefined, bestInstantId: undefined, spread: 0 }

  const unit = groceryPriceUnit(item)
  const rows = allPlatformRows.value.map(({ id, name, quote, pickup, disabled, unavailable }) => {
    const relayPlatform = !disabled && !unavailable ? quote : undefined
    const offer = relayPlatform ? resolvePlatformPack(item, relayPlatform) : undefined
    const unitPrice = item.platform_unit_prices_per_500g?.[id]
    return {
      id,
      name: id === 'duoduo' ? pricePlatformLabels[id] : name,
      pickup,
      relayPlatform,
      canJump: canJumpToGroceryPlatform(relayPlatform),
      amount: offer?.amount,
      pack: offer?.pack,
      unitPriceLabel: unit && unitPrice != null && Number.isFinite(unitPrice) && unitPrice > 0
        ? `约 ${formatEstimate(unitPrice)}/${unit}` : '',
      status: disabled ? '已屏蔽' : unavailable ? '当前城市未覆盖' : '暂无预估价',
    }
  }).sort((a, b) => (a.amount ?? Number.MAX_VALUE) - (b.amount ?? Number.MAX_VALUE))

  const priced = rows.filter(({ amount }) => amount != null)
  const lowest = priced[0]
  const highest = priced[priced.length - 1]
  const bestInstant = priced.find(({ pickup }) => !pickup)
  const spread = Math.round(((highest?.amount ?? 0) - (lowest?.amount ?? 0)) * 100) / 100
  return { rows, bestId: lowest?.id, bestInstantId: bestInstant?.id, spread }
})
const fulfillmentRows = computed(() => allPlatformRows.value.filter(({ pickup }) => store.includeNextDayQuotes || !pickup))
const itemUnitPrices = computed(() => {
  const platforms = fulfillmentRows.value.filter(({ disabled, unavailable }) => !disabled && !unavailable)
  return new Map(purchasableItems.value.flatMap((item) => {
    const key = groceryItemKey(item)
    if (checkedKeys.value.has(key) || groceryPriceUnit(item) !== '斤') return []
    const offers = platforms.flatMap(({ id, name }) => {
      const price = item.platform_unit_prices_per_500g?.[id]
      return price != null && Number.isFinite(price) && price > 0 ? [{ id, name, price }] : []
    }).sort((a, b) => a.price - b.price)
    return [[key, offers.map((offer) => ({ ...offer, isLowest: offer.price === offers[0]?.price }))] as const]
  }))
})
const hiddenPlatformCount = computed(() => fulfillmentRows.value.filter(({ disabled, unavailable }) => disabled || unavailable).length)
const platformRows = computed(() => fulfillmentRows.value
  .filter(({ disabled, unavailable }) => !store.hideUnavailablePlatforms || showHiddenPlatforms.value || (!disabled && !unavailable))
  .sort((a, b) => a.payable - b.payable || platformPreferenceRank(b.id, b.quote) - platformPreferenceRank(a.id, a.quote)))
const strategy = computed(() => store.grocery?.best_buy_strategy)
const wetMarketBenchmark = computed(() => {
  const benchmark = store.grocery?.wet_market_benchmark
  return benchmark && benchmark.loose_weight_total > 0 ? benchmark : null
})
watch([
  moreToolsOpen, nearbyMarketsOpen, () => store.cityName,
  () => store.districtName, () => store.locationCtx?.lat, () => store.locationCtx?.lng,
], ([toolsOpen, marketsOpen]) => {
  if (toolsOpen && marketsOpen) void store.loadNearbyMarkets()
})
const nextDayOffer = computed(() => {
  if (!store.includeNextDayQuotes) return null
  const id = strategy.value?.next_day_platform_id
  const platform = platformQuotes.value.find((quote) => quote.platform_id === id)
  if (!platform || !hasCheckoutQuote(platform)) return null
  const total = strategy.value?.next_day_payable_total ?? platform.estimated_checkout_payable_total
  const savings = oneStopPlatform.value ? Math.max(0, oneStopPlatform.value.estimated_checkout_payable_total - total) : 0
  return { platform, total, savings }
})
const takeoutSavings = computed(() => {
  const comparison = store.grocery?.takeout_comparison
  return comparison && comparison.saved_vs_takeout > 0 ? comparison : null
})
const oneStopPlatform = computed(() => {
  if (!strategy.value) return checkoutQuotes.value[0]
  const id = strategy.value.best_single_platform_id
  if (!id) return undefined
  const best = checkoutQuotes.value.find(({ platform_id }) => platform_id === id)
  // 旧报价可能包含买不齐净菜的平台，替补一站购需由后端重新确认。
  return best ?? (!store.grocery?.ready_to_cook_items.length ? checkoutQuotes.value[0] : undefined)
})
const bestInstantEta = computed(() => deliveryEtaLabel(oneStopPlatform.value ?? checkoutQuotes.value[0]))
const recommendationDelivery = computed(() => {
  const quote = oneStopPlatform.value
  if (!quote) return ''
  const threshold = quote.delivery_threshold
  const shipping = threshold > 0 ? `满¥${threshold}免运费` : '免运费'
  return [bestInstantEta.value || '即时配送', shipping].join(' · ')
})
const itemPrices = computed(() => {
  const platforms = visiblePlatformQuotes.value
  return new Map(purchasableItems.value.flatMap((item) => {
    if (item.procurement?.hasEstimate) return []
    const offers = platforms.map((quote) => resolvePlatformPack(item, quote))
    const [lowestPackOffer] = offers.filter((offer): offer is typeof offer & { amount: number } => offer.amount != null)
      .sort((a, b) => a.amount - b.amount)
    const [lowestPackPrice] = lowestPackOffer ? [] : offers
      .filter((offer): offer is typeof offer & { packPrice: number } => offer.packPrice != null)
      .sort((a, b) => a.packPrice - b.packPrice)
    const lowest = lowestPackOffer ?? lowestPackPrice
    const pickup = offers.find(({ quote }) => quote.platform_id === 'duoduo')
    const lowestLabel = lowest ? `${lowestPackOffer ? '最低' : '最低单包价'} · ${platformPackPriceLabel(lowest)}` : ''
    const pickupLabel = pickup && pickup !== lowest ? platformPackPriceLabel(pickup) : ''
    return [[groceryItemKey(item), { lowestPlatform: lowest?.quote, lowestLabel, pickupLabel, lowestPackOffer }] as const]
  }))
})
const currentRelayPrice = computed(() => currentRelayItem.value && itemPrices.value.get(groceryItemKey(currentRelayItem.value)))
const relayTarget = computed(() => {
  const item = copiedRelayItem.value ?? currentRelayItem.value
  if (!item) return undefined
  return itemPrices.value.get(groceryItemKey(item))?.lowestPlatform ?? oneStopPlatform.value ?? checkoutQuotes.value[0]
})
const splitLegs = computed(() => {
  const legs = strategy.value?.split_legs ?? []
  return legs.every(({ platform_id: id }) => {
    const quote = platformQuotes.value.find((platform) => platform.platform_id === id)
    return !isPlatformDisabled(id, quote) && quote?.is_covered_in_city !== false
  }) ? legs : []
})
const recommendSplit = computed(() => {
  if (!splitLegs.value.length) return false
  const single = oneStopPlatform.value
  if (!single) return true
  const plan = strategy.value
  if (plan?.best_single_platform_id === single.platform_id) return plan.recommended_mode === 'split_order'
  return Math.round((single.estimated_checkout_payable_total - (plan?.split_total_payable ?? 0)) * 100) >= 50
})
const splitTotal = computed(() => strategy.value?.split_total_payable ?? 0)
const splitSavings = computed(() => splitLegs.value.length && oneStopPlatform.value
  ? Math.max(0, oneStopPlatform.value.estimated_checkout_payable_total - splitTotal.value)
  : 0,
)
const showPickupHint = computed(() => {
  const pickup = nextDayOffer.value
  return !!pickup && (!oneStopPlatform.value || pickup.savings > 0)
    && (!splitLegs.value.length || pickup.total <= splitTotal.value)
})
const hasLocallyFilteredQuotes = computed(() => allPlatformRows.value.some(({ disabled, quote }) =>
  disabled && quote && quote.is_disabled !== true && quote.is_covered_in_city !== false,
))
const highestTotal = computed(() => {
  if (!hasLocallyFilteredQuotes.value && strategy.value) return strategy.value.highest_single_payable_total
  if (store.grocery?.ready_to_cook_items.length) return 0
  return checkoutQuotes.value[checkoutQuotes.value.length - 1]?.estimated_checkout_payable_total ?? 0
})
const recommendationSavings = computed(() => oneStopPlatform.value ? platformSavings(oneStopPlatform.value) : 0)
const splitReason = computed(() => {
  const plan = strategy.value
  return plan?.recommended_mode === 'split_order'
    && (plan.best_single_platform_id ?? undefined) === oneStopPlatform.value?.platform_id
    && (plan.split_legs?.length ?? 0) === splitLegs.value.length ? estimateCopy(plan.reason) : ''
})

const reportText = computed(() => {
  const grocery = store.grocery
  if (!shareOpen.value || shareMode.value !== 'report' || !grocery) return ''
  const batch = selectedBatch.value
  const aisles = formatShareRows(groceryShareGroups(purchasableItems.value, batch === 'all' ? grocery.ready_to_cook_items : []), false)
  const sectionHeading = '🛒 货架分区接龙 · 认领请在食材后填名字'
  const heading = batch === 'all' ? sectionHeading : `🛒 ${batchListNames[batch]} · 货架分区`
  const report = estimateCopy(grocery.share_battle_report_text)
  const sectionStart = report.indexOf(`\n${sectionHeading}`)
  if (sectionStart >= 0) {
    const footerStart = report.indexOf('\n温馨提示 · ', sectionStart)
    const footer = footerStart >= 0 ? report.slice(footerStart).trim() : ''
    return [report.slice(0, sectionStart).trimEnd(), heading, aisles, footer].filter(Boolean).join('\n\n')
  }

  const single = oneStopPlatform.value
  const legs = splitLegs.value
  const reportSplitTotal = legs.length > 0 && (recommendSplit.value || splitDetailsOpen.value || !single) ? splitTotal.value : undefined
  const total = reportSplitTotal ?? single?.estimated_checkout_payable_total
  const plan = total != null
    ? { total, label: reportSplitTotal != null ? `拆单 · ${legs.map((leg) => leg.platform_name).join(' + ')}` : `一站购 · ${single?.platform_name}` }
    : null
  return formatBattleReport(
    grocery, plan, highestTotal.value, showPickupHint.value || nextDayOffer.value?.savings ? nextDayOffer.value : null,
    takeoutSavings.value, substitutionSavings.value,
    `${heading}\n\n${aisles}`,
  )
})

const remainingShareGroups = computed(() => groceryShareGroups(
  remainingItems.value, selectedBatch.value === 'all' ? store.grocery?.ready_to_cook_items ?? [] : [],
))

const relayText = computed(() => {
  const grocery = store.grocery
  if (!shareOpen.value || shareMode.value !== 'relay' || !grocery) return ''
  return [
    `📋 ${batchListNames[selectedBatch.value]}群接龙（${grocery.servings}人份）`,
    '接龙格式：昵称 + 编号 × 份数',
    formatShareRows(remainingShareGroups.value, true),
  ].join('\n\n')
})

const markdownTableText = computed(() => {
  if (!shareOpen.value || !store.grocery) return ''

  const rows = remainingShareGroups.value.flatMap(({ label, rows: entries }) =>
    entries.map(({ name, quantity, pack, unitPrice, platform, amount }) =>
      [label, name, quantity, pack || '按需购买', unitPrice || '—', platform || '—', amount.toFixed(2), ''],
    ),
  )
  if (!rows.length) return '本清单暂无待购食材。'

  return [
    '## 买菜记账清单',
    '',
    '| 分区 | 食材 | 需求量 | 建议包装 | 单价参考 | 最省覆盖平台 | 整项预估（元） | 实际结算（元） |',
    '| --- | --- | --- | --- | --- | --- | ---: | ---: |',
    ...rows.map((row) => `| ${row.map((cell) => cell.replace(/\\/g, '\\\\').replace(/\|/g, '\\|').replace(/[\r\n]+/g, ' ')).join(' | ')} |`),
  ].join('\n')
})

function groceryShareGroups(items: ShoppingItem[], readyToCook: ReadyToCookOption[]) {
  const groups = groupGroceryItems(items, true).map(({ label, items }) => ({
    label,
    rows: items.map((item) => ({ name: item.name, quantity: `${item.total_amount}${item.unit}`, ...groceryItemOffer(item) })),
  }))
  if (readyToCook.length) {
    groups.push({
      label: '净菜 / 预制食材',
      rows: readyToCook.map((item) => ({
        name: item.sku_keyword, quantity: '1份', pack: '按份购买', unitPrice: '', platform: '', amount: item.estimated_price,
      })),
    })
  }
  return groups
}

function formatShareRows(groups: ReturnType<typeof groceryShareGroups>, numbered: boolean): string {
  let number = 0
  return groups.map(({ label, rows }) => [label, ...rows.map(({ name, quantity, pack, unitPrice, platform, amount }) => [
    numbered ? `${++number}. ${name} · ${quantity}` : `□ ${name} ${quantity}`, pack || '按需购买',
    platform ? `${platform} 整项预估 ${formatMoney(amount)}` : `参考预估 ${formatMoney(amount)}`, unitPrice,
  ].filter(Boolean).join(' · '))].join('\n')).join('\n\n') || '本清单暂无待购食材。'
}

function formatMoney(amount: number): string {
  return `¥${amount.toFixed(2)}`
}

function estimateCopy(value?: string | null): string {
  return normalizeEstimateCopy(value ?? '').replace(/(^|[^\d.])(9[2567])折/g, (_, prefix, percent) => `${prefix}${Number(percent) / 10}折`)
}

function formatEstimate(amount: number): string {
  return `¥${amount.toFixed(amount > 0 && amount < 0.05 ? 2 : 1)}`
}

function referenceItemOffer(item: ShoppingItem) {
  const pack = item.pack_label && item.packs_needed > 0 ? `${item.pack_label} × ${item.packs_needed}` : ''
  const amount = item.packs_needed > 0 || item.procurement?.hasEstimate ? item.estimated_pack_cost : item.estimated_cost
  return { pack, amount, platform: '', unitPrice: pack && amount > 0 ? `${formatMoney(amount / item.packs_needed)}/包` : '' }
}

function groceryItemOffer(item: ShoppingItem): ReturnType<typeof referenceItemOffer> {
  return itemPrices.value.get(groceryItemKey(item))?.lowestPackOffer ?? referenceItemOffer(item)
}

function itemEstimateLabel(item: ShoppingItem): string {
  return formatMoney(groceryItemOffer(item).amount)
}

function positivePrice(value?: number): number | undefined {
  return value != null && Number.isFinite(value) && value > 0 ? value : undefined
}

function resolvePlatformPack(item: ShoppingItem, quote: PlatformRelayConfig) {
  const id = quote.platform_id
  const packPrice = positivePrice(item.platform_pack_prices?.[id])
  // cheapest_pack_price 是后端已校验的整项总价。
  const quotedTotal = positivePrice(item.platform_pack_costs?.[id])
    ?? (id === item.cheapest_platform_id ? positivePrice(item.cheapest_pack_price) : undefined)
    ?? (id === 'duoduo' ? positivePrice(item.next_day_pack_cost) : undefined)
  const impliedCount = quotedTotal && packPrice ? Math.round(quotedTotal / packPrice) : undefined
  const quotedCount = impliedCount && packPrice && quotedTotal && Math.round(impliedCount * packPrice * 100) === Math.round(quotedTotal * 100)
    ? impliedCount : undefined
  const platformPack = item.platform_pack_labels?.[id]?.trim()
  const referencePack = item.pack_label?.trim()
  // 同为参考价时使用同一标准包装。校准规格缺失时仍可从单包价和整项价核对包数。
  const assumesReferencePack = item.price_source === 'reference_estimate' && quote.pricing_mode === 'reference_estimate'
    && (!quotedTotal || !packPrice || quotedCount === item.packs_needed)
  const label = platformPack || (assumesReferencePack ? referencePack : '')
  const referenceCount = label && label === referencePack && item.packs_needed > 0 ? item.packs_needed : undefined
  const count = quotedTotal && packPrice ? quotedCount : referenceCount
  const amount = quotedTotal ?? (count && packPrice ? Math.round(count * packPrice * 100) / 100 : undefined)
  const packNote = item.price_source === 'user_calibrated' && quote.pricing_mode !== 'reference_estimate'
    ? '按该平台实测规格估算' : '按该平台规格估算'
  const pack = label && count ? `${label} × ${count}` : [
    label, count ? `${count}包` : '', packNote,
  ].filter(Boolean).join(' · ')
  const platform = quote.platform_name || pricePlatformLabels[id]
  const comparableUnitPrice = positivePrice(item.platform_unit_prices_per_500g?.[id])
  const unit = groceryPriceUnit(item)
  const unitPrice = comparableUnitPrice && unit ? `${formatMoney(comparableUnitPrice)}/${unit}` : packPrice ? `${formatMoney(packPrice)}/包` : ''
  return { quote, pack, amount, platform, packPrice, unitPrice }
}

function platformPackPriceLabel({ amount, packPrice, platform, unitPrice }: ReturnType<typeof resolvePlatformPack>): string {
  if (amount != null) return `${platform} ${formatMoney(amount)} · 包装合计${unitPrice ? ' · ' + unitPrice : ''}`
  return packPrice != null ? `${platform} ${formatMoney(packPrice)} / 包` : ''
}

function groceryItemQuantity(item: ShoppingItem, dish?: string, referenceOnly = false): string {
  const { pack, platform } = referenceOnly ? referenceItemOffer(item) : groceryItemOffer(item)
  const packageText = [pack, platform].filter(Boolean).join(' · ')
  const quantity = [`${item.total_amount}${item.unit}`, packageText].filter(Boolean).join(' · ')
  const dishAmount = dish ? item.dish_buy_amounts?.[dish] : undefined
  if (dishAmount == null || dishAmount <= 0) return quantity

  const shortage = `本菜缺 ${dishAmount}${item.unit}`
  if (item.procurement) return `${shortage} · 本批 ${quantity}`
  return packageText ? `${shortage} · 合购 ${packageText}` : shortage
}

function formatMarketDistance(meters: number): string {
  return meters < 1000 ? `${Math.round(meters)}m` : `${(meters / 1000).toFixed(1)}km`
}

function groceryBaseItemKey(item: Pick<ShoppingItem, 'ingredient_id' | 'unit'>): string {
  return `${item.ingredient_id}:${item.unit}`
}

function groceryItemKey(item: Pick<ShoppingItem, 'ingredient_id' | 'unit' | 'procurement'>): string {
  const key = groceryBaseItemKey(item)
  return item.procurement ? `${item.procurement.id}:${key}` : key
}

function groceryPriceUnit(item: MergedGroceryItem): string {
  const unit = item.unit_price_label?.split(/[/／]/)[1]?.trim()
  return unit || (/^(g|kg|克|千克|公斤|斤|两)$/i.test((item.pack_unit || item.unit).trim()) ? '斤' : '')
}

function toggleUnitPrices(key: string): void {
  expandedUnitPriceKey.value = expandedUnitPriceKey.value === key ? null : key
}

function selectShoppingView(view: typeof shoppingView.value): void {
  if (shoppingView.value === view) return
  batchPriceFocus.value = null
  shoppingView.value = view
}

function toggleShoppingGroup(id: string): void {
  const folded = shoppingView.value === 'dish' ? foldedDishes : foldedAisles
  batchPriceFocus.value = null
  folded.value = folded.value.includes(id) ? folded.value.filter((groupId) => groupId !== id) : [...folded.value, id]
}

function toggleHideUnavailable(): void {
  showHiddenPlatforms.value = false
  store.toggleHideUnavailablePlatforms()
}

function buyFromPriceBar(id: ShoppingPlatformId): void {
  const platform = visiblePlatformQuotes.value.find((quote) => quote.platform_id === id)
  if (!platform || platform.covers_full_order === false) return
  selectedPricePlatform.value = id
  onRelayPlatform(platform)
}

function openBuyingTool(tool: 'split' | 'pickup'): void {
  moreToolsOpen.value = true
  if (tool === 'split') splitDetailsOpen.value = true
  void nextTick(() => uni.pageScrollTo({ selector: `#grocery-${tool}-details`, duration: 300 }))
}

function chooseFulfillment(includeNextDay: boolean): void {
  fulfillmentInitialized = true
  store.includeNextDayQuotes = includeNextDay
}

function initializeFulfillment(): void {
  if (!fulfillmentInitialized && groceryVisible && store.grocery && !store.groceryQuoteStale
    && !store.groceryQuoteLoading && !store.isOfflineMode && hasShoppingItems.value) {
    chooseFulfillment(true)
  }
}
watch([() => store.grocery, () => store.groceryQuoteLoading, () => store.isOfflineMode], initializeFulfillment)

function platformSavings(platform: PlatformRelayConfig): number {
  if (!hasLocallyFilteredQuotes.value && platform.savings_vs_highest != null) return platform.savings_vs_highest
  return Math.max(0, highestTotal.value - platform.estimated_checkout_payable_total)
}

function onToggleMemberPlatform(id: ShoppingPlatformId): void {
  vibrateLight()
  void store.toggleMemberPlatform(id)
}

function syncCouponInput(): void {
  const amount = store.platformCoupons[couponPlatform.value]
  couponAmount.value = amount ? String(amount) : ''
}

function applyCouponAmount(amount: number, syncInput: boolean): void {
  clearTimeout(couponInputTimer)
  couponInputTimer = undefined
  const before = store.platformCoupons
  if (Number.isFinite(amount)) void store.setPlatformCoupon(couponPlatform.value, amount)
  if (syncInput) syncCouponInput()
  if (store.platformCoupons !== before) vibrateLight()
}

function applyCouponInput(syncInput = true): void {
  applyCouponAmount(Number(couponAmount.value), syncInput)
}

function onCouponAmountInput(event: { detail: number | { value: string }; target?: EventTarget | null }): void {
  couponAmount.value = typeof event.detail === 'object'
    ? event.detail.value
    : (event.target as HTMLInputElement | null)?.value ?? ''
  clearTimeout(couponInputTimer)
  couponInputTimer = setTimeout(() => applyCouponInput(false), 350)
}

function toggleCouponOptions(): void {
  if (couponOpen.value) applyCouponInput()
  else syncCouponInput()
  couponOpen.value = !couponOpen.value
}

function onSelectCouponPlatform(id: ShoppingPlatformId): void {
  applyCouponInput()
  couponPlatform.value = id
  syncCouponInput()
  if (id === 'duoduo') store.includeNextDayQuotes = true
}

function addCouponAmount(amount: number): void {
  const current = Number(couponAmount.value)
  applyCouponAmount((Number.isFinite(current) ? current : store.platformCoupons[couponPlatform.value] ?? 0) + amount, true)
}

function onClearCoupons(): void {
  clearTimeout(couponInputTimer)
  couponInputTimer = undefined
  vibrateLight()
  void store.clearPlatformCoupons()
  syncCouponInput()
}

async function showFullMenu(): Promise<void> {
  if (scopePending.value || locationBusy.value) return
  if (couponInputTimer !== undefined) applyCouponInput()
  scopePending.value = true
  try {
    await store.setGroceryRecipe(null)
  } finally {
    scopePending.value = false
  }
}

async function addRadarDish(item: PriceRadarItem): Promise<void> {
  if (radarAddBusy.value) return
  await addRadarRecipe(store, item, async (action) => {
    scopePending.value = true
    try {
      if (couponInputTimer !== undefined) applyCouponInput()
      await action()
    } finally {
      scopePending.value = false
    }
  })
}

async function restoreOriginalIngredients(): Promise<void> {
  if (scopePending.value || locationBusy.value || checkinPending.value || relayCopying.value) return
  if (couponInputTimer !== undefined) applyCouponInput()
  scopePending.value = true
  vibrateLight()
  try {
    const restored = await store.clearIngredientSubstitutions()
    uni.showToast({ title: restored ? '已恢复原食材，6 平台账单已重算' : '原食材账单刷新失败，请重试', icon: 'none' })
  } finally {
    scopePending.value = false
  }
}

async function applySubstitute(item: MergedGroceryItem, name: string): Promise<void> {
  if (scopePending.value || locationBusy.value || checkinPending.value || relayCopying.value) return
  if (couponInputTimer !== undefined) applyCouponInput()
  scopePending.value = true
  try {
    const applied = await store.refreshTimelineAndGrocery(
      store.groceryRecipe, { ...store.ingredientSubstitutions, [item.ingredient_id]: name },
    )
    if (applied) vibrateLight()
    uni.showToast({ title: applied ? `已平替为「${name}」` : '平替账单刷新失败，请重试', icon: 'none' })
  } finally {
    scopePending.value = false
  }
}

function openCompareSubstitutes(item: ShoppingItem): void {
  itemCompareKey.value = null
  substituteKey.value = groceryItemKey(item)
}

function closeLocation(): void {
  locationOpen.value = false
}

function onLocationUpdated(): void {
  resetRelay()
}

function openReceipt(): void {
  receiptOpen.value = true
  void store.loadPriceCalibrations()
}

function closeReceipt(): void {
  receiptOpen.value = false
}

function resetBatchPriceMode(): void {
  batchPriceMode.value = false
  batchPriceDrafts.value = {}
  batchPriceFocus.value = null
  batchPriceFeedback.value = ''
}

function toggleBatchPriceMode(): void {
  if (batchPriceMode.value) resetBatchPriceMode()
  else {
    batchPriceMode.value = true
    foldedAisles.value = []
    foldedDishes.value = []
    void nextTick(() => uni.pageScrollTo({ selector: '#grocery-shopping-list', duration: 300 }))
  }
}

function batchPricePack(item: ShoppingItem) {
  if (item.pack_size > 0 && item.pack_unit && item.packs_needed > 0) {
    return { count: item.packs_needed, size: item.pack_size, unit: item.pack_unit, estimate: item.estimated_pack_cost }
  }
  const estimate = item.procurement?.hasEstimate ? item.estimated_pack_cost : item.estimated_cost
  return { count: 1, size: item.total_amount, unit: item.unit, estimate }
}

function batchPricePlaceholder(item: ShoppingItem): string {
  return batchPricePack(item).estimate.toFixed(2)
}

function onBatchPriceInput(key: string, event: { detail: number | { value: string }; target?: EventTarget | null }): void {
  batchPriceFeedback.value = ''
  batchPriceDrafts.value[key] = typeof event.detail === 'object'
    ? event.detail.value
    : (event.target as HTMLInputElement | null)?.value ?? ''
}

function focusNextBatchPrice(rowKey: string): void {
  batchPriceFocus.value = nextBatchPriceRows.value.get(rowKey) ?? null
}

function clearBatchPriceFocus(key: string): void {
  if (batchPriceFocus.value === key) batchPriceFocus.value = null
}

const gramsByWeightUnit: Record<string, number> = { g: 1, 克: 1, kg: 1000, 千克: 1000, 公斤: 1000, 斤: 500, 两: 50 }

function hasHighUnitPrice(item: PriceCalibrationRequest): boolean {
  const grams = item.pack_size * (gramsByWeightUnit[item.pack_unit?.trim().toLowerCase() ?? ''] ?? 0)
  const unitPrice = grams > 0 ? item.pack_price * 500 / grams : item.pack_price / item.pack_size
  return item.pack_price > 500 || unitPrice > 500
}

async function saveBatchPrices(): Promise<void> {
  if (calibrationAction.value !== null || !batchPriceEntries.value.length) return
  const drafts = batchPriceDrafts.value
  const submittedDrafts: { key: string; value: string }[] = []
  const items: PriceCalibrationRequest[] = []
  for (const { item, amount } of batchPriceEntries.value) {
    const pack = batchPricePack(item)
    const packPrice = Number(amount) / pack.count
    if (!Number.isFinite(packPrice) || packPrice <= 0) {
      uni.showToast({ title: `请输入${item.name}的有效付款金额`, icon: 'none' })
      return
    }
    if (!Number.isFinite(pack.size) || pack.size <= 0 || !pack.unit.trim()) {
      uni.showToast({ title: `${item.name}缺少有效规格`, icon: 'none' })
      return
    }
    const key = groceryItemKey(item)
    submittedDrafts.push({ key, value: drafts[key] })
    items.push({
      ingredient_id: item.ingredient_id,
      ingredient_name: item.name,
      platform_id: 'general',
      pack_size: pack.size,
      pack_unit: pack.unit,
      pack_price: packPrice,
    })
  }
  calibrationAction.value = 'batch'
  try {
    const highPriceCount = items.filter(hasHighUnitPrice).length
    if (highPriceCount) {
      const confirmed = await new Promise<boolean>((resolve) => {
        uni.showModal({
          title: '确认高价校准',
          content: `有 ${highPriceCount} 项每包价或折算单价超过 ¥500，请核对后保存。`,
          confirmText: '确认保存',
          success: (result) => resolve(result.confirm),
          fail: () => resolve(false),
        })
      })
      if (!confirmed || batchPriceDrafts.value !== drafts) return
    }
    const savedIndexes = await store.batchCalibratePrices(items)
    const remaining = items.length - savedIndexes.length
    const message = `成功 ${savedIndexes.length} 项，${remaining} 项待重试`
    if (batchPriceDrafts.value === drafts) {
      for (const index of savedIndexes) {
        const { key, value } = submittedDrafts[index]
        if (drafts[key] === value) delete drafts[key]
      }
      if (Object.values(drafts).some((amount) => amount.trim())) batchPriceFeedback.value = message
      else resetBatchPriceMode()
    }
    if (savedIndexes.length) vibrateLight()
    uni.showToast({ title: message, icon: 'none' })
  } finally {
    calibrationAction.value = null
  }
}

function openQuickPrice(item: ShoppingItem): void {
  if (calibrationAction.value !== null) return
  const hasPack = item.pack_size > 0 && Boolean(item.pack_unit)
  quickPrice.value = {
    item,
    platformId: itemPrices.value.get(groceryItemKey(item))?.lowestPlatform?.platform_id ?? shoppingPlatforms[0],
    packSize: String(hasPack ? item.pack_size : item.total_amount),
    packUnit: hasPack ? item.pack_unit : item.unit,
    packPrice: '',
  }
  quickPriceError.value = ''
}

function closeQuickPrice(): void {
  if (calibrationAction.value !== 'quick') quickPrice.value = null
}

async function saveQuickPrice(): Promise<void> {
  const entry = quickPrice.value
  if (!entry || calibrationAction.value !== null) return
  const packSize = Number(entry.packSize)
  const packPrice = Number(entry.packPrice)
  if (!Number.isFinite(packSize) || packSize <= 0 || !Number.isFinite(packPrice) || packPrice <= 0) {
    quickPriceError.value = '请填写大于 0 的每包规格和付款金额'
    return
  }
  calibrationAction.value = 'quick'
  quickPriceError.value = ''
  try {
    await store.savePriceObservation({
      ingredient_id: entry.item.ingredient_id,
      ingredient_name: entry.item.name,
      platform_id: entry.platformId,
      pack_size: packSize,
      pack_unit: entry.packUnit,
      pack_price: packPrice,
    })
    quickPrice.value = null
    vibrateLight()
    uni.showToast({ title: '实测价已保存', icon: 'success' })
  } catch (error) {
    quickPriceError.value = error instanceof Error ? error.message : '实价保存失败，请重试'
  } finally {
    calibrationAction.value = null
  }
}

function onReceiptPlatformChange(event: { detail: { value: string | number } }): void {
  receiptPlatformIndex.value = Number(event.detail.value)
}

async function onParseReceipt(event: Event | { detail: { value: { receiptText?: string } } }): Promise<void> {
  const submitted = 'detail' in event ? event.detail.value.receiptText : undefined
  const text = (submitted ?? receiptText.value).trim()
  if (calibrationAction.value !== null) return
  if (!text) {
    receiptStatus.value = '请填写小票文本'
    return
  }
  calibrationAction.value = 'parse'
  receiptStatus.value = ''
  try {
    const result = await store.parseReceiptPrices(text, receiptPlatforms[receiptPlatformIndex.value])
    receiptStatus.value = result.message
    if (result.saved.length) receiptText.value = ''
  } catch (err) {
    receiptStatus.value = err instanceof Error ? err.message : '小票校准失败，请重试'
  } finally {
    calibrationAction.value = null
  }
}

async function onDeleteCalibration(id: number): Promise<void> {
  if (calibrationAction.value !== null) return
  calibrationAction.value = id
  try {
    await store.deletePriceCalibration(id)
  } catch (err) {
    const title = err instanceof Error ? err.message : '删除价格校准记录失败'
    uni.showToast({ title, icon: 'none' })
  } finally {
    calibrationAction.value = null
  }
}

async function onToggleStaples(): Promise<void> {
  store.excludePantryStaples = !store.excludePantryStaples
  await store.refreshTimelineAndGrocery()
}

function resolveCheckedIds(ids: string[], batchKeys: Map<string, string[]>): Set<string> {
  // 旧版「全部」勾选使用食材键，沿用为对应所有批次的勾选。
  return new Set(ids.flatMap((id) => batchKeys.get(id) ?? [id]))
}

function saveCheckedIds(ids: string[], storageKey = checkedStorageKey.value): void {
  if (storageKey === checkedStorageKey.value) checkedIds.value = ids
  try {
    uni.setStorageSync(storageKey, ids)
  } catch {
    // 本机存储不可用时仍可在当前页面勾选。
  }
}

async function checkinPurchasedItems(): Promise<void> {
  if (checkinPending.value || relayCopying.value || !checkedItems.value.length) return
  const storageKey = checkedStorageKey.value
  const batchKeys = batchCheckKeys.value
  const selected = [...new Map(checkedItems.value.map((item) => [groceryItemKey(item), item])).values()]
  const items: GroceryCheckinItem[] = selected.map((item) => {
    const packAmount = item.pack_size * item.packs_needed
    const usePack = Number.isFinite(packAmount) && packAmount > 0 && Boolean(item.pack_unit)
    return {
      name: item.name,
      amount: usePack ? Number(packAmount.toFixed(9)) : item.total_amount,
      unit: usePack ? item.pack_unit : item.unit,
    }
  })

  checkinPending.value = true
  let checkedIn = 0
  let message = ''
  try {
    while (checkedIn < items.length) {
      if (storageKey !== checkedStorageKey.value) break
      const end = Math.min(checkedIn + checkinBatchSize, items.length)
      const result = await store.checkinPurchasedToFridge(items.slice(checkedIn, end))
      const submittedIds = selected.slice(checkedIn, end).map(groceryItemKey)
      const sameMenu = storageKey === checkedStorageKey.value
      const currentIds = sameMenu ? checkedIds.value : readCheckedIds(storageKey)
      const remainingIds = resolveCheckedIds(currentIds, batchKeys)
      for (const id of submittedIds.flatMap((key) => batchKeys.get(key) ?? [key])) remainingIds.delete(id)
      saveCheckedIds([...remainingIds], storageKey)
      if (sameMenu && lastCopiedRelayKey.value && submittedIds.includes(lastCopiedRelayKey.value)) lastCopiedRelayKey.value = null
      checkedIn = end
      message = result.message
    }
  } catch (error) {
    message = error instanceof Error ? error.message : '入库失败，请重试'
  } finally {
    checkinPending.value = false
  }
  if (checkedIn) vibrateLight()
  if (checkedIn === items.length && (items.length > checkinBatchSize || !message)) {
    message = `已入库 ${checkedIn} 项，可到我的冰箱查看`
  } else if (checkedIn > 0 && checkedIn < items.length) {
    message = `已入库 ${checkedIn} 项，剩余项可重试`
  }
  uni.showToast({ title: message || '菜单已切换，请返回原菜单入库', icon: 'none' })
}

function toggleChecked(id: string): void {
  if (checkinPending.value) return
  if (expandedUnitPriceKey.value === id) expandedUnitPriceKey.value = null
  const next = new Set(purchasedKeys.value)
  const checked = checkedKeys.value.has(id)
  for (const key of batchCheckKeys.value.get(id) ?? [id]) {
    if (checked) next.delete(key)
    else next.add(key)
  }
  saveCheckedIds([...next])
}

function toggleStockCheck(id: string): void {
  confirmedStockKeys.value = confirmedStockKeys.value.includes(id)
    ? confirmedStockKeys.value.filter((key) => key !== id)
    : [...confirmedStockKeys.value, id]
}

function markRelayPurchased(id: string): void {
  if (!relayCopying.value && !checkedKeys.value.has(id)) toggleChecked(id)
}

function skipRelayItem(): void {
  const item = currentRelayItem.value
  if (!item || relaySearchItems.value.length < 2 || relayCopying.value || checkinPending.value) return
  const key = groceryItemKey(item)
  deferredRelayKeys.value = [...deferredRelayKeys.value.filter((id) => id !== key), key]
}

function resetRelay(): void {
  relayCopiedIds.value = new Set()
  deferredRelayKeys.value = []
  lastCopiedRelayKey.value = null
}

function selectBatch(batch: BuyBatchId | 'all'): void {
  if (batch === selectedBatch.value) return
  selectedBatch.value = batch
  resetRelay()
  expandedUnitPriceKey.value = null
  substituteKey.value = null
  itemCompareKey.value = null
  batchPriceFocus.value = null
  batchPriceFeedback.value = ''
}

function confirmResetChecked(): void {
  if (!checkedCount.value || relayCopying.value || checkinPending.value) return
  const storageKey = checkedStorageKey.value
  uni.showModal({
    title: '重置勾选',
    content: '清空当前菜单全部批次的已购勾选？',
    confirmText: '清空勾选',
    success: ({ confirm }) => {
      if (!confirm || storageKey !== checkedStorageKey.value || relayCopying.value || checkinPending.value) return
      saveCheckedIds([], storageKey)
    },
  })
}

function copyRelayKeyword(): void {
  const item = currentRelayItem.value
  if (!item?.search_keyword || relayCopying.value || checkinPending.value) return
  const copiedIds = relayCopiedIds.value
  relayCopying.value = true
  uni.setClipboardData({
    data: item.search_keyword,
    showToast: false,
    success: () => {
      if (copiedIds !== relayCopiedIds.value) return
      const id = groceryItemKey(item)
      copiedIds.add(id)
      lastCopiedRelayKey.value = id
      vibrateLight()
      uni.showToast({ title: `已复制「${item.search_keyword}」，去买菜小程序搜索粘贴`, icon: 'none' })
    },
    fail: () => uni.showToast({ title: '复制搜购词失败，请重试', icon: 'none' }),
    complete: () => { relayCopying.value = false },
  })
}

function openRelayPlatform(): void {
  const item = copiedRelayItem.value ?? currentRelayItem.value
  if (!relayCopying.value && relayTarget.value && item) {
    relayToGroceryPlatform(relayTarget.value, item.search_keyword, 'keyword')
  }
}

function copySingle(keyword: string): void {
  uni.setClipboardData({ data: keyword })
}

function copyFiller(filler: FreeShippingFiller | string): void {
  const keyword = typeof filler === 'string' ? filler.replace(/\s*[¥￥]\s*\d+(?:\.\d+)?\s*$/, '').trim() : filler.search_keyword
  uni.setClipboardData({
    data: keyword,
    showToast: false,
    success: () => {
      vibrateLight()
      uni.showToast({ title: '已复制，去买菜小程序搜索加购免运费', icon: 'none' })
    },
    fail: () => uni.showToast({ title: '复制搜购词失败，请重试', icon: 'none' }),
  })
}

function copyRemainingItems(): void {
  const items = remainingItems.value
  if (!items.length || !checkedCount.value || relayCopying.value || checkinPending.value) return
  const lines = groupGroceryItems(items, true).flatMap(({ items: aisleItems }) => aisleItems.map((item) => {
    const keyword = item.search_keyword?.trim() || item.name
    if (item.procurement) return `${keyword} · ${groceryItemQuantity(item)}`
    const { pack, platform } = groceryItemOffer(item)
    return [keyword, pack || `按需 ${item.total_amount}${item.unit}`, platform].filter(Boolean).join(' · ')
  }))
  uni.setClipboardData({
    data: lines.join('\n'),
    showToast: false,
    success: () => {
      vibrateLight()
      uni.showToast({ title: `已复制剩余 ${items.length} 项`, icon: 'none' })
    },
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
  })
}

function shoppingListText(): string {
  const grocery = store.grocery
  if (!grocery) return ''
  const batch = selectedBatch.value
  if (batch === 'all' && grocery.clipboard_summary_text) return estimateCopy(grocery.clipboard_summary_text)
  const lines = purchasableItems.value.map((item) => {
    const quantity = batch === 'all' ? `${item.total_amount}${item.unit}` : groceryItemQuantity(item)
    return `□ ${item.name} ${quantity}`
  })
  if (batch === 'all') lines.push(...grocery.ready_to_cook_items.map((item) => `□ [净菜] ${item.sku_keyword}`))
  return `【晚饭吃啥·${batchListNames[batch]} (${grocery.servings}人份)】\n${lines.join('\n') || '本清单暂无待购食材。'}`
}

function copyShoppingList(): void {
  if (store.grocery) copySingle(shoppingListText())
}

function openSharePreview(): void {
  if (!store.grocery) return
  shareMode.value = 'report'
  shareOpen.value = true
}

function onRelayPlatform(platform: PlatformRelayConfig): void {
  if (!store.grocery || store.groceryQuoteStale || scopePending.value || locationBusy.value || relayCopying.value || checkinPending.value
    || !hasCheckoutQuote(platform) || (!store.includeNextDayQuotes && isNextDayPickup(platform))) return
  const text = selectedBatch.value === 'all' ? estimateCopy(store.grocery.clipboard_summary_text)
    : purchasableItems.value.length ? shoppingListText() : ''
  relayToGroceryPlatform(platform, text)
}

function canJumpToGroceryPlatform(platform?: PlatformRelayConfig): boolean {
  let canJump = false
  // #ifdef MP-WEIXIN
  canJump = platform?.jump_mode === 'wx_miniprogram' && Boolean(platform.wx_app_id)
  // #endif
  return canJump
}

function onRelayItemPlatform(id: ShoppingPlatformId): void {
  if (relayCopying.value || scopePending.value || locationBusy.value || checkinPending.value) return
  const item = itemCompareTarget.value
  const row = itemCompare.value.rows.find((entry) => entry.id === id)
  const platform = row?.relayPlatform
  if (!item || !platform) return

  const unlock = () => { relayCopying.value = false }
  // 接力函数返回 void。只在每一步同步发起 API 时挂接回调，等待最后一步完成。
  function trackRelay([api, ...next]: string[], action: () => void): boolean {
    let pending = false
    const interceptor: UniNamespace.InterceptorOptions = {
      invoke(options: { success?: (result: unknown) => void; complete?: (result: unknown) => void }) {
        pending = true
        const { success, complete } = options
        let continued = false
        if (success && next.length) {
          options.success = (result) => { continued = trackRelay(next, () => success(result)) }
        }
        options.complete = (result) => {
          if (!continued) unlock()
          complete?.(result)
        }
      },
    }
    uni.addInterceptor(api, interceptor)
    try {
      action()
      return pending
    } catch {
      uni.showToast({ title: '暂时无法前往买菜平台，请重试', icon: 'none' })
      return false
    } finally {
      // 运行时支持按对象移除拦截器，类型声明仅提供单参数版本。
      Reflect.apply(uni.removeInterceptor, uni, [api, interceptor])
    }
  }

  relayCopying.value = true
  const relayApis = ['setClipboardData', 'showModal']
  if (row.canJump) relayApis.push('navigateToMiniProgram')
  const started = trackRelay(relayApis, () => {
    relayToGroceryPlatform({ ...platform, relay_instruction: '' }, item.search_keyword || item.name, 'keyword')
  })
  if (!started) unlock()
}

function relaySplitLeg(leg: SplitOrderLeg): void {
  if (store.groceryQuoteStale || !splitLegs.value.some(({ platform_id }) => platform_id === leg.platform_id)) return
  relayToGroceryPlatform(leg, leg.clipboard_text || leg.item_names.join('\n'))
}

onShow(() => {
  groceryVisible = true
  initializeFulfillment()
  if (moreToolsOpen.value) {
    void loadFrequentRestock()
    showRadar()
  }
  if (!store.days.length && !store.grocery) void store.bootstrap()
})
onHide(() => {
  groceryVisible = false
  ++frequentRestockVersion
  hideRadar()
  if (couponInputTimer !== undefined) applyCouponInput()
  closeReceipt()
  closeLocation()
  shareOpen.value = false
  quickPrice.value = null
  itemCompareKey.value = null
})
</script>

<style scoped>
.grocery-page {
  box-sizing: border-box;
  min-height: 100vh;
  padding: 16rpx 24rpx calc(36rpx + env(safe-area-inset-bottom));
  background: #f5f7f6;
  color: #1e293b;
}
.card {
  margin-bottom: 20rpx;
  padding: 24rpx;
  border: 1rpx solid #e1eae4;
  border-radius: 24rpx;
  background: #fff;
  box-shadow: none;
}
.section-title {
  color: #1e293b;
  font-size: 30rpx;
}
.muted-text {
  color: #64748b;
}
button {
  margin: 0;
  line-height: 1.4;
}
button::after {
  border: 0;
}
.block {
  display: block;
}
.grocery-context {
  gap: 10rpx;
  min-height: 68rpx;
  margin: 0 2rpx 10rpx;
}
.location-button,
.scope-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.location-button {
  flex: 0 1 auto;
  padding: 12rpx 0;
  background: transparent;
  color: #1e293b;
  font-size: 26rpx;
  font-weight: 650;
  text-align: left;
}
.scope-label {
  flex: 1;
  color: #64748b;
  font-size: 22rpx;
  text-align: right;
}
.context-action,
.fridge-saving {
  flex-shrink: 0;
  white-space: nowrap;
}
.fridge-saving {
  margin-left: auto;
}
.pill,
.primary,
.text-button {
  padding: 10rpx 16rpx;
  border-radius: 14rpx;
  font-size: 24rpx;
  font-weight: 600;
  white-space: nowrap;
}
.pill {
  background: #edf5ef;
  color: #22543a;
}
.pill.context-action,
.batch-filters .pill {
  border-radius: 999rpx;
}
.primary {
  padding: 16rpx 20rpx;
  border-radius: 18rpx;
  background: #15803d;
  color: #fff;
  font-size: 28rpx;
}
.text-button {
  padding-right: 0;
  background: transparent;
  color: #166534;
}
.recommendation-heading {
  flex-wrap: wrap;
  gap: 4rpx 12rpx;
}
.recommendation-title {
  font-size: 34rpx;
  font-weight: 750;
}
.recommendation-total {
  color: #166534;
  font-size: 46rpx;
  font-variant-numeric: tabular-nums;
  font-weight: 750;
  line-height: 1.14;
}
.estimate-prefix {
  font-size: 24rpx;
  font-weight: 500;
}
.recommendation-note {
  margin-top: 10rpx;
  gap: 6rpx 12rpx;
}
.saving-hint {
  width: 100%;
  gap: 8rpx;
  margin-top: 16rpx;
  padding: 13rpx 16rpx;
  border-radius: 14rpx;
  background: #eaf7ee;
  color: #166534;
  font-size: 23rpx;
  text-align: left;
}
.saving-hint > text:last-child {
  flex-shrink: 0;
}
.recommendation-buy {
  width: 100%;
  min-height: 76rpx;
}
.title-row,
.platform-actions,
.pickup-offer {
  gap: 12rpx;
}
.shopping-views {
  display: flex;
  flex: none;
  padding: 3rpx;
  border-radius: 999rpx;
  background: #edf5ef;
}
.shopping-view {
  width: auto;
  padding: 7rpx 12rpx;
  border-radius: 999rpx;
  background: transparent;
  color: #3f5d4c;
  font-size: 22rpx;
  white-space: nowrap;
}
.shopping-view-active {
  background: #d7ebdc;
  color: #166534;
  font-weight: 650;
}
.batch-filters {
  gap: 8rpx;
  margin-top: 12rpx;
}
.batch-filters .strategy-selected {
  background: #166534;
  color: #fff;
}
.substitution-banner {
  gap: 8rpx;
  margin-top: 12rpx;
  padding: 2rpx 12rpx;
  border-radius: 12rpx;
  background: #eaf7ee;
  color: #166534;
  font-size: 23rpx;
}
.grocery-group {
  margin-top: 12rpx;
}
.group-title {
  display: block;
  color: #475569;
  font-size: 24rpx;
  font-weight: 650;
}
.grocery-group-header {
  display: flex;
  width: 100%;
  gap: 8rpx;
  padding: 12rpx;
  border-radius: 12rpx;
  background: #f5f7f6;
  text-align: left;
}
.grocery-group-label {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.grocery-group-meta {
  flex-shrink: 0;
  white-space: nowrap;
}
.grocery-item + .grocery-item {
  border-top: 1rpx solid #edf2ef;
}
.grocery-row {
  display: flex;
  align-items: center;
  gap: 12rpx;
  min-height: 76rpx;
  padding: 10rpx 0;
}
.check-button {
  box-sizing: border-box;
  flex: none;
  width: 46rpx;
  height: 46rpx;
  padding: 0;
  border: 2rpx solid #b9c9c0;
  border-radius: 10rpx;
  background: #fff;
  color: #fff;
  font-size: 26rpx;
  line-height: 42rpx;
  text-align: center;
  transition: background 0.2s ease, border-color 0.2s ease;
}
.check-button.checked {
  border-color: #2f855a;
  background: #2f855a;
}
.grocery-main,
.stock-name {
  flex: 1;
  min-width: 0;
}
.grocery-item-name {
  font-size: 28rpx;
  font-weight: 650;
  overflow-wrap: anywhere;
}
.grocery-main .muted-text {
  font-size: 22rpx;
}
.item-compare-trigger {
  width: auto;
  padding: 0;
  background: transparent;
  line-height: inherit;
  text-align: left;
}
.grocery-main.item-compare-trigger {
  color: inherit;
}
.grocery-main,
.item-price {
  transition: opacity 0.2s ease, color 0.2s ease;
}
.grocery-row-checked .grocery-main,
.grocery-row-checked .item-price {
  opacity: 0.6;
}
.grocery-row-checked .grocery-item-name {
  text-decoration: line-through;
}
.item-price {
  flex-shrink: 0;
  color: #166534;
  font-size: 25rpx;
  font-variant-numeric: tabular-nums;
  font-weight: 650;
  white-space: nowrap;
}
.item-substitute {
  padding: 10rpx 2rpx;
  font-size: 22rpx;
}
.substitute-options {
  padding: 0 0 12rpx 58rpx;
}
.fridge-checkin {
  margin: 10rpx 0 16rpx;
}
.stock-group {
  margin-top: 4rpx;
  border-top: 1rpx solid #edf2ef;
}
.fold-trigger {
  width: 100%;
  gap: 12rpx;
  padding: 14rpx 0;
  background: transparent;
  color: #334155;
  font-size: 25rpx;
  font-weight: 600;
  text-align: left;
}
.stock-row {
  gap: 12rpx;
  padding: 8rpx 0;
  color: #475569;
  font-size: 25rpx;
}
.tools-trigger {
  padding: 0;
}
.tools-trigger .muted-text {
  margin-top: 4rpx;
  font-size: 22rpx;
  font-weight: 400;
}
.tool-section {
  margin-top: 16rpx;
  padding: 12rpx 0;
  border-top: 1rpx solid #edf2ef;
}
.pickup-offer .pill {
  flex-shrink: 0;
}
@media (prefers-reduced-motion: reduce) {
  .check-button,
  .grocery-main,
  .item-price {
    transition: none;
  }
}

.offline-banner {
  gap: 12rpx;
  margin-bottom: 16rpx;
  border-radius: 16rpx;
  padding: 12rpx 16rpx;
  background: #ecf6f0;
  color: #315543;
  font-size: 24rpx;
  line-height: 1.4;
}
.offline-retry {
  flex-shrink: 0;
  padding: 8rpx 14rpx;
  border-radius: 12rpx;
  background: #ffffff;
  color: #315543;
  font-size: 24rpx;
  font-weight: 600;
}
.loading-card {
  min-height: 148rpx;
  background: #ffffff;
}
.loading-title,
.loading-line {
  height: 18rpx;
  margin-top: 16rpx;
  border-radius: 999rpx;
  background: #edf2ef;
  animation: skeleton-pulse 1.6s ease-in-out infinite;
}
.loading-title {
  width: 36%;
  height: 24rpx;
}
.loading-line {
  width: 86%;
}
.loading-short {
  width: 64%;
}
@keyframes skeleton-pulse {
  50% { opacity: 0.45; }
}
@media (prefers-reduced-motion: reduce) {
  .loading-title,
  .loading-line { animation: none; }
}
.title-row,
.platform-actions {
  gap: 12rpx;
}
.platform-name {
  font-size: 28rpx;
  font-weight: 700;
}
.market-comparison {
  margin-bottom: 24rpx;
  padding: 16rpx 20rpx;
  border: 1rpx solid #e1eae4;
  border-radius: 20rpx;
  background: #f5f7f6;
  color: #475569;
}
.market-worth-walking {
  border-color: #c8e6d5;
  background: #eaf7ef;
  color: #166534;
}
.market-summary,
.market-row {
  gap: 12rpx;
}
.market-details {
  min-width: 0;
  overflow-wrap: anywhere;
}
.market-title {
  font-size: 26rpx;
  font-weight: 700;
}
.market-advice {
  margin-top: 4rpx;
  font-size: 23rpx;
}
.market-comparison .market-button {
  flex-shrink: 0;
  min-height: 68rpx;
  padding: 10rpx 14rpx;
  border-radius: 999rpx;
  background: #fff;
  color: inherit;
}
.market-list {
  margin-top: 12rpx;
  padding-top: 12rpx;
  border-top: 1rpx solid rgba(46, 39, 31, 0.12);
}
.market-row + .market-row {
  margin-top: 10rpx;
  padding-top: 10rpx;
  border-top: 1rpx solid rgba(46, 39, 31, 0.12);
}
.market-identity {
  gap: 4rpx 10rpx;
}
.takeout-savings {
  margin-bottom: 24rpx;
  padding: 16rpx 22rpx;
  border-radius: 20rpx;
  background: #166534;
  color: #fff;
}
.takeout-heading {
  justify-content: space-between;
  gap: 2rpx 16rpx;
  font-size: 26rpx;
  font-weight: 700;
}
.takeout-amount {
  color: #dcfce7;
  font-size: 29rpx;
}
.takeout-detail {
  margin-top: 4rpx;
  gap: 2rpx 16rpx;
  font-size: 24rpx;
}
.procurement-batch {
  margin-top: 12rpx;
  padding: 12rpx 16rpx;
  border: 1rpx solid #d9e9dc;
  border-radius: 16rpx;
  background: #fff;
}
.quick-platforms .strategy-selected {
  color: #fff;
  background: #166534;
  border-color: #166534;
}
.split-leg {
  background: #fff;
  border: 1rpx solid #e0ebe2;
  border-radius: 16rpx;
  padding: 14rpx 18rpx;
  margin-bottom: 10rpx;
}
.split-leg-actions,
.platform-tags,
.filler-suggestions {
  margin-top: 10rpx;
}
.platform-tags {
  margin-bottom: 8rpx;
}
.member-options {
  margin: 12rpx 0;
  padding: 12rpx;
  border-radius: 14rpx;
  background: #f2f8f4;
}
.member-heading {
  color: #285743;
  font-size: 24rpx;
  font-weight: 600;
}
.member-chips {
  gap: 8rpx;
  margin-top: 8rpx;
}
.member-chips .member-chip {
  padding: 9rpx 12rpx;
  border-radius: 999rpx;
  background: #fff;
  color: #285743;
  font-size: 22rpx;
}
.member-chips .member-selected {
  background: #087550;
  color: #fff;
}
.coupon-options {
  margin: 12rpx 0;
  border-radius: 14rpx;
  background: #f2f8f4;
}
.coupon-toggle {
  width: 100%;
  gap: 8rpx;
  padding: 14rpx 12rpx;
  background: transparent;
  color: #285743;
  text-align: left;
  font-size: 24rpx;
  font-weight: 600;
}
.coupon-badge,
.coupon-chips,
.coupon-status {
  gap: 8rpx;
}
.coupon-badge .badge {
  background: #e8f7ee;
  color: #166534;
}
.coupon-fields,
.coupon-status {
  padding: 0 12rpx 12rpx;
}
.coupon-chips {
  margin-top: 8rpx;
}
.coupon-chips .pill {
  padding: 8rpx 12rpx;
  background: #fff;
  color: #285743;
  font-size: 22rpx;
}
.coupon-chips .coupon-selected {
  background: #166534;
  color: #fff;
}
.coupon-amount {
  flex: 1;
  min-width: 140rpx;
  padding: 8rpx 12rpx;
  background: #fff;
  border-radius: 10rpx;
  font-size: 24rpx;
}
.fulfillment-tabs {
  gap: 8rpx;
  margin: 12rpx 0 16rpx;
}
.fulfillment-tabs .pill {
  border-radius: 999rpx;
}
.fulfillment-tabs .fulfillment-selected {
  background: #e2eee3;
  color: #166534;
}
.platform-eta {
  display: inline-block;
  margin: 4rpx 0;
}
.pickup-label {
  color: #475569;
  background: #edf2ef;
}
.promo-badge {
  color: #475569;
  background: #edf2ef;
}
.filler-pill {
  min-height: 62rpx;
  border-radius: 999rpx;
  font-size: 22rpx;
}
.filler-heading {
  display: block;
  margin-bottom: 8rpx;
  color: #475569;
  font-size: 23rpx;
  font-weight: 600;
}
.smart-filler-pill {
  max-width: 100%;
  white-space: normal;
  text-align: left;
}
.smart-filler-pill.filler-saving {
  background: #d2f4e4;
  color: #086242;
  border: 1rpx solid #a3dfbf;
}
.detail-money {
  font-weight: 700;
}
.platform-card {
  margin-top: 14rpx;
  padding: 16rpx 18rpx;
  border: 1rpx solid #e1eae4;
  border-radius: 18rpx;
  background: #f5f7f6;
}
.platform-preferences {
  overflow: hidden;
  margin-top: 12rpx;
  border: 1rpx solid #dfebe3;
  border-radius: 14rpx;
  background: #f4f8f3;
}
.platform-preferences-toggle {
  width: 100%;
  padding: 14rpx 16rpx;
  background: transparent;
  color: #285743;
  font-size: 24rpx;
  font-weight: 600;
}
.platform-preferences-body {
  margin: 0 12rpx 10rpx;
}
.platform-preference-row {
  gap: 12rpx;
  min-height: 66rpx;
  padding: 0 8rpx;
  border-top: 1rpx solid #e3ebe3;
  color: #324d3f;
  font-size: 24rpx;
}
.platform-preference-name,
.platform-preference-actions {
  display: flex;
  align-items: center;
  gap: 8rpx;
}
.platform-preference-actions {
  flex-shrink: 0;
}
.platform-preference-actions .pill {
  padding: 8rpx 12rpx;
  font-size: 23rpx;
}
.platform-star {
  min-width: 52rpx;
}
.platform-muted {
  background: #f3f1ee;
  color: #756f67;
}
.hidden-platform-toggle {
  padding: 4rpx 0;
  color: #52645a;
  font-size: 23rpx;
  text-align: left;
}
.best-deal {
  border-color: #c9dfce;
  background: #f4f8f3;
}
.platform-card-selected {
  border-color: #2d795a;
  box-shadow: 0 0 0 2rpx #d0e9da;
}
.badge {
  border-radius: 8rpx;
  padding: 3rpx 9rpx;
  background: #f2ece4;
  color: #64748b;
  font-size: 20rpx;
  white-space: nowrap;
}
.best-badge {
  background: #e2eee3;
  color: #32583f;
}
.platform-starred {
  background: #edf2ef;
  color: #475569;
}
.ingredient-best {
  display: inline-block;
  box-sizing: border-box;
  max-width: 100%;
  margin-top: 6rpx;
  white-space: normal;
}
.member-benefit-row {
  margin: 6rpx 0;
}
.member-benefit {
  background: #cef4df;
  color: #075c3d;
  font-weight: 700;
  white-space: normal;
}
.price-row {
  gap: 10rpx;
  margin-top: 2rpx;
  align-items: baseline;
}
.platform-payable {
  color: #a54223;
  font-size: 40rpx;
  font-weight: 700;
}
.platform-actions {
  margin-top: 8rpx;
}
.platform-actions .text-button {
  padding-left: 0;
}
.relay-button {
  margin-left: auto;
}
.platform-costs,
.detail-row + .detail-row {
  border-top: 1rpx solid #ede6dc;
}
.platform-costs {
  margin-top: 12rpx;
}
.detail-row {
  padding: 12rpx 0;
  gap: 12rpx;
  font-size: 25rpx;
}
.detail-name {
  font-weight: 600;
}
.detail-money {
  color: #a54223;
  flex-shrink: 0;
}
.pricing-note {
  display: block;
  margin-top: 14rpx;
}
.progress-text {
  color: #3c6047;
  font-size: 24rpx;
  font-weight: 600;
}
.shopping-actions {
  gap: 8rpx 12rpx;
  margin-top: 12rpx;
}
.batch-subtotal {
  margin-top: 12rpx;
  padding: 10rpx 14rpx;
  border-radius: 12rpx;
  background: #e8f3eb;
}
.shopping-relay {
  margin-top: 16rpx;
  padding: 18rpx;
  border: 1rpx solid #d0e6d7;
  border-radius: 18rpx;
  background: linear-gradient(135deg, #eaf6ec, #fff6e8);
  color: #24563b;
}
.relay-heading,
.relay-product,
.relay-actions,
.relay-tools {
  gap: 8rpx 12rpx;
}
.relay-title,
.relay-keyword {
  font-size: 29rpx;
  font-weight: 700;
}
.relay-count,
.relay-message,
.relay-product,
.relay-tools .text-button {
  font-size: 23rpx;
}
.relay-product,
.relay-actions {
  margin-top: 10rpx;
}
.relay-actions button {
  min-height: 68rpx;
  padding: 14rpx 15rpx;
  font-size: 24rpx;
}
.relay-next {
  background: #16744c;
}
.relay-jump {
  background: #e1efe4;
  color: #24563b;
}
.relay-tools .text-button {
  padding: 12rpx 12rpx 0 0;
  color: #395846;
}
.package-row {
  gap: 4rpx 10rpx;
}
.package-row {
  margin: 5rpx 0 2rpx;
  color: #64748b;
  font-size: 23rpx;
}
.unit-price-badge {
  border-radius: 999rpx;
  padding: 4rpx 10rpx;
  background: #eaf2ed;
  color: #3a5d4b;
}
.unit-price-toggle {
  display: inline-flex;
  align-items: center;
  gap: 6rpx;
  min-height: 40rpx;
}
.unit-price-comparison {
  width: 100%;
  margin: 6rpx 0;
  border-radius: 12rpx;
  background: #f5f7f6;
}
.unit-price-offers {
  display: inline-flex;
  gap: 8rpx;
  padding: 6rpx;
}
.unit-price-offer {
  flex-shrink: 0;
  padding: 6rpx 10rpx;
}
.unit-price-offer.best-badge {
  font-weight: 700;
}
.batch-price-hint {
  margin-bottom: 10rpx;
}
.batch-price-field {
  display: flex;
  align-items: center;
  box-sizing: border-box;
  width: 154rpx;
  min-height: 58rpx;
  flex-shrink: 0;
  gap: 6rpx;
  padding: 6rpx 10rpx;
  border: 1rpx solid #c9dfd1;
  border-radius: 12rpx;
  background: #f5faf6;
  color: #285743;
  font-size: 24rpx;
}
.batch-price-input {
  flex: 1;
  min-width: 0;
  height: 44rpx;
  text-align: right;
}
.batch-price-spacer {
  height: 96rpx;
}
.batch-price-bar {
  position: fixed;
  z-index: 8;
  right: 0;
  bottom: var(--window-bottom, 0px);
  left: 0;
  gap: 16rpx;
  padding: 12rpx 24rpx;
  padding-bottom: calc(12rpx + env(safe-area-inset-bottom));
  border-top: 1rpx solid #dbe8de;
  background: #ffffff;
}
.batch-price-count {
  color: #345547;
  font-size: 26rpx;
  font-weight: 600;
}
.batch-price-save {
  padding: 12rpx 18rpx;
  font-size: 25rpx;
}
.storage-tip {
  gap: 4rpx 8rpx;
  margin-top: 6rpx;
}
.price-trend-badge {
  max-width: 100%;
  padding: 4rpx 12rpx;
  border-radius: 999rpx;
  font-size: 22rpx;
  font-weight: 700;
  white-space: normal;
}
.trend-down {
  background: #d9f4e3;
  color: #166534;
}
.trend-up {
  background: #fce5d4;
  color: #943c1f;
}
.quick-price-button {
  color: #166534;
  font-size: 23rpx;
}
.empty {
  padding: 20rpx 0;
  text-align: center;
}
.sheet-layer,
.sheet-backdrop {
  position: fixed;
  z-index: 10;
  top: 0;
  right: 0;
  bottom: var(--window-bottom, 0px);
  left: 0;
}
.sheet-backdrop {
  background: rgba(36, 26, 21, 0.38);
}
.receipt-sheet,
.item-compare-sheet {
  position: fixed;
  z-index: 11;
  right: 0;
  bottom: var(--window-bottom, 0px);
  left: 0;
  background: #ffffff;
  border-radius: 32rpx 32rpx 0 0;
  padding-bottom: 28rpx;
  padding-bottom: calc(28rpx + env(safe-area-inset-bottom));
}
.sheet-header,
.receipt-form,
.calibration-content {
  padding: 16rpx 24rpx;
}
.sheet-header {
  border-bottom: 1rpx solid #edf2ef;
}
.sheet-close {
  width: 62rpx;
  height: 62rpx;
  border-radius: 50%;
  padding: 0;
  color: #475569;
  background: #edf2ef;
  font-size: 38rpx;
  line-height: 62rpx;
}
.item-compare-sheet .sheet-header {
  gap: 16rpx;
  padding: 20rpx 28rpx 16rpx;
}
.item-compare-heading {
  min-width: 0;
  overflow-wrap: anywhere;
}
.item-compare-sheet .sheet-close {
  flex-shrink: 0;
}
.item-compare-dishes {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.item-compare-offers {
  height: 468rpx;
  height: min(468rpx, 49vh);
}
.item-compare-offer {
  box-sizing: border-box;
  gap: 12rpx;
  min-height: 78rpx;
  margin: 0 28rpx;
  padding: 6rpx 0;
  font-size: 26rpx;
  line-height: 1.35;
}
.item-compare-offer + .item-compare-offer {
  border-top: 1rpx solid #edf2ef;
}
.item-compare-platform {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4rpx 8rpx;
}
.item-compare-price {
  flex-shrink: 0;
  margin-left: auto;
  text-align: right;
}
.item-compare-price .muted-text {
  font-size: 22rpx;
}
.item-compare-buy {
  flex-shrink: 0;
  padding: 0 0 0 8rpx;
  line-height: 64rpx;
}
.item-compare-buy[disabled] {
  background: transparent;
  color: #64748b;
}
.item-compare-summary {
  margin: 4rpx 28rpx 12rpx;
  color: #476658;
  font-size: 24rpx;
}
.item-compare-actions {
  display: flex;
  gap: 12rpx;
  padding: 14rpx 28rpx 0;
  border-top: 1rpx solid #edf2ef;
}
.item-compare-actions .pill {
  flex: 1;
  min-width: 0;
  min-height: 68rpx;
}
.receipt-platform,
.receipt-input {
  box-sizing: border-box;
  width: 100%;
  padding: 12rpx 16rpx;
  margin-bottom: 12rpx;
  border: 1rpx solid #dee8e1;
  border-radius: 14rpx;
  background: #fff;
  font-size: 26rpx;
}
.receipt-input {
  height: 134rpx;
}
.receipt-form button {
  width: 100%;
}
.quick-price-form {
  padding: 16rpx 24rpx;
}
.quick-platforms {
  gap: 8rpx;
  margin: 8rpx 0 16rpx;
}
.quick-price-fields {
  display: flex;
  gap: 12rpx;
}
.quick-price-field {
  flex: 1;
  min-width: 0;
}
.quick-price-input {
  display: flex;
  align-items: center;
  gap: 8rpx;
  margin-top: 8rpx;
  padding: 12rpx 16rpx;
  border: 1rpx solid #dee8e1;
  border-radius: 14rpx;
  background: #fff;
  font-size: 26rpx;
}
.quick-price-input input {
  flex: 1;
  min-width: 0;
}
.quick-price-error {
  margin-top: 12rpx;
  color: #a12d22;
  font-size: 24rpx;
}
.quick-price-submit {
  width: 100%;
  margin-top: 16rpx;
}
.receipt-status {
  display: block;
  padding: 0 24rpx;
}
.calibration-list {
  height: 24vh;
}
</style>
