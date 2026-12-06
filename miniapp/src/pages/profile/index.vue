<template>
  <view class="page-wrap profile-page">
    <view class="card">
      <view class="row-between savings-heading">
        <text class="section-title">自炊成就</text>
        <text v-if="store.logSummary" class="muted-text">{{ rankTitle }}</text>
      </view>
      <view class="stats-row">
        <view class="stat">
          <text class="stat-value savings-value">{{ store.logSummary ? formatYuan(store.logSummary.estimated_takeout_saved) : '—' }}</text>
          <text class="stat-label">累计比外卖预计省</text>
        </view>
        <view class="stat">
          <text class="stat-value">{{ store.logSummary?.total_meals ?? '—' }}</text>
          <text class="stat-label">累计下厨顿数</text>
        </view>
        <view class="stat">
          <text class="stat-value">{{ favoritesStatus === 'ready' ? `${favorites.length} / ${signatureFavorites.length}` : '—' }}</text>
          <text class="stat-label">收藏 / 拿手菜</text>
        </view>
      </view>
    </view>

    <view class="card">
      <text class="section-title block">⭐ 我的收藏与拿手菜</text>
      <view class="row-wrap favorite-filters">
        <button class="favorite-filter" :class="{ selected: !signatureOnly }" :aria-pressed="!signatureOnly" @tap="signatureOnly = false">全部收藏</button>
        <button class="favorite-filter" :class="{ selected: signatureOnly }" :aria-pressed="signatureOnly" @tap="signatureOnly = true">拿手菜</button>
      </view>
      <text v-if="favoritesStatus === 'loading'" class="muted-text block section-empty" aria-live="polite">正在读取收藏…</text>
      <view v-else-if="favoritesStatus === 'error'" class="row-between section-empty">
        <text class="muted-text" aria-live="polite">收藏暂时无法加载</text>
        <button class="favorite-filter" @tap="loadFavorites">重试</button>
      </view>
      <view v-else-if="!visibleFavorites.length" class="section-empty">
        <text class="muted-text block">{{ signatureOnly ? '还没有标记拿手菜。' : '从菜谱详情收藏，随时加进今晚菜单。' }}</text>
        <button v-if="!signatureOnly" class="shortcut-button favorite-empty-action" @tap="openMenu">去菜单挑菜 ›</button>
      </view>
      <view v-for="item in favoritesStatus === 'ready' ? favoritePreview : []" :key="item.recipe_id" class="favorite-item">
        <button class="favorite-link" :aria-label="`查看${item.name}的食材配比`" @tap="favoriteDetail = item">
          <view class="row-wrap favorite-name">
            <text class="ledger-name">{{ item.name }}</text>
            <text v-if="item.is_signature" class="ledger-pill trend-down">拿手菜</text>
          </view>
          <text class="favorite-ratio">看配比 ›</text>
        </button>
        <text class="muted-text block favorite-meta">
          {{ item.total_minutes }} 分钟 · 同城参考价 {{ formatYuan(item.estimated_dish_cost) }}
          <template v-if="item.cheapest_platform_name"> · {{ item.cheapest_platform_name }}</template>
          <template v-if="item.cooked_count > 0"> · 做过 {{ item.cooked_count }} 次</template>
        </text>
        <view class="row-wrap favorite-item-actions">
          <button
            class="favorite-filter selected"
            :disabled="!!favoriteAction || dataAction === 'cloud' || !store.activeMenu || store.loading || store.aiLoading || tonightRecipeIds.has(item.recipe_id)"
            @tap="addFavoriteToMenu(item.recipe_id)"
          >{{ tonightRecipeIds.has(item.recipe_id) ? '已在今晚菜单' : '+ 加入今晚菜单' }}</button>
          <button class="favorite-filter" :disabled="!!favoriteAction || dataAction === 'cloud'" @tap="removeFavorite(item.recipe_id)">取消收藏</button>
        </view>
      </view>
      <button
        v-if="favoritesStatus === 'ready' && visibleFavorites.length > 3"
        class="favorite-more"
        :aria-expanded="showAllFavorites"
        @tap="showAllFavorites = !showAllFavorites"
      >{{ showAllFavorites ? '收起收藏' : `查看全部 ${visibleFavorites.length} 道` }}</button>
      <view class="row-wrap profile-shortcuts">
        <button class="shortcut-button" @tap="openFridge">冰箱 · {{ store.fridgeItems.length }} 件</button>
        <button class="shortcut-button" @tap="openCooking">备菜配比</button>
        <button class="shortcut-button" @tap="openPrivateRecipes">私房菜谱 · {{ store.privateRecipes.length }} 道</button>
      </view>
    </view>

    <view class="card">
      <button class="fold-toggle row-between" :aria-expanded="insightsExpanded" @tap="insightsExpanded = !insightsExpanded">
        <view>
          <text class="section-title block">📊 省钱周报与同城菜价</text>
          <text class="muted-text block fold-preview">
            {{ store.savingsReport ? `近 7 日预计省 ${formatYuan(store.savingsReport.weekly_saved)}` : '近 7 日省钱与常做菜' }}
          </text>
        </view>
        <text class="fold-caret" aria-hidden="true">{{ insightsExpanded ? '▴' : '▾' }}</text>
      </button>
      <view v-if="insightsExpanded" class="fold-content">
        <template v-if="store.savingsReport">
          <text v-if="store.savingsReport.weekly_meals" class="weekly-headline block">
            近 7 日下厨 {{ store.savingsReport.weekly_meals }} 顿，比外卖预计省 {{ formatYuan(store.savingsReport.weekly_saved) }}
          </text>
          <view class="row-wrap weekly-metrics">
            <text class="weekly-metric">近 30 天预计省 {{ formatYuan(store.savingsReport.monthly_saved) }}</text>
          </view>

          <view v-if="savingsChart" class="weekly-chart">
            <view class="row-wrap weekly-legend">
              <view class="weekly-legend-item"><view class="weekly-swatch weekly-spent" />预计食材费用</view>
              <view class="weekly-legend-item"><view class="weekly-swatch weekly-saved" />比外卖预计省</view>
            </view>
            <view class="weekly-columns">
              <view
                v-for="day in savingsChart.days"
                :key="day.date"
                class="weekly-day"
                :aria-label="`${day.label}，预计食材费用 ${formatYuan(day.self_cook_cost)}，比外卖预计省 ${formatYuan(day.saved_amount)}`"
              >
                <text class="weekly-amount">{{ formatYuan(day.saved_amount) }}</text>
                <view class="weekly-bars" aria-hidden="true">
                  <view class="weekly-axis" :style="{ bottom: savingsChart.axisBottom }" />
                  <view class="weekly-bar weekly-spent" :style="day.spentBar" />
                  <view class="weekly-bar weekly-saved" :style="day.savedBar" />
                </view>
                <text class="weekly-date">{{ day.label }}</text>
              </view>
            </view>
          </view>
          <text v-else class="weekly-empty block">完成开饭打卡后，可查看预计食材费用和比外卖预计省的金额。</text>

          <view v-if="topCookedDishes.length" class="weekly-favorites">
            <text class="weekly-favorites-title block">近 7 日常做菜</text>
            <view class="row-wrap">
              <text v-for="dish in topCookedDishes" :key="dish.dish_name" class="weekly-dish">
                {{ dish.dish_name }} ×{{ dish.count }} · {{ dish.avg_rating.toFixed(1) }}★
              </text>
            </view>
          </view>
        </template>
        <text v-else class="weekly-empty block" aria-live="polite">
          {{ store.savingsReportLoading ? '正在读取省钱周报…' : '周报暂时无法加载，稍后再试。' }}
        </text>
        <view v-if="store.logSummary" class="row-wrap weekly-metrics">
          <text class="weekly-metric">食材累计预计花费 {{ formatYuan(store.logSummary.total_spent) }}</text>
          <text class="weekly-metric">每餐预计 {{ store.logSummary.avg_calories_per_meal }} 千卡</text>
        </view>
        <view class="row-wrap savings-actions">
          <button class="report-button" :disabled="!store.logSummary" @tap="copySavingsReport">复制省钱战报</button>
          <!-- #ifdef MP-WEIXIN -->
          <button class="report-button" open-type="share">分享给好友</button>
          <!-- #endif -->
        </view>
        <view class="insight-section">
          <view class="row-between ledger-heading">
            <text class="insight-title">同城菜价指数</text>
            <text v-if="cityPriceIndex" class="ledger-price">{{ cityPriceIndex.price_index }}</text>
          </view>
          <text class="muted-text block" aria-live="polite">
            {{ cityPriceIndex ? `${cityPriceIndex.city} · ${cityPriceIndex.index_label}` : cityPriceIndexLoading ? '正在读取同城菜价…' : '同城菜价指数暂不可用' }}
          </text>
          <text v-if="cityPriceIndex" class="muted-text block">{{ cityPriceIndex.disclaimer }}</text>
        </view>
        <button class="history-toggle insight-section" :aria-expanded="historyExpanded" @tap="historyExpanded = !historyExpanded">
          <text class="insight-title">历史记录与成就</text>
          <text class="fold-caret" aria-hidden="true">{{ historyExpanded ? '▴' : '▾' }}</text>
        </button>
        <template v-if="historyExpanded">
          <view class="insight-section">
            <text class="insight-title">省钱成就勋章</text>
            <view v-if="store.logSummary?.badges?.length" class="badge-grid">
              <view
                v-for="badge in store.logSummary.badges"
                :key="badge.id"
                class="savings-badge"
                :class="{ 'badge-unlocked': badge.unlocked }"
              >
                <view class="row-between badge-heading">
                  <text class="badge-icon" aria-hidden="true">{{ badge.icon }}</text>
                  <text class="badge-status">{{ badge.unlocked ? '已解锁' : '待解锁' }}</text>
                </view>
                <text class="badge-title block">{{ badge.id === 'saved_100' ? '预计省满百' : badge.title }}</text>
                <text class="badge-progress block">{{ formatBadgeProgress(badge) }}</text>
              </view>
            </view>
            <text v-else class="muted-text block section-empty">勋章进度暂未同步。</text>
          </view>

          <view class="insight-section">
            <text class="insight-title">实测菜价账本</text>
            <view v-for="item in latestPriceTrends" :key="item.id" class="ledger-item">
              <view class="row-between ledger-heading">
                <text class="ledger-name">{{ item.ingredient_name }}</text>
                <text class="ledger-price">¥{{ item.pack_price.toFixed(2) }} / 包</text>
              </view>
              <view class="row-wrap ledger-meta">
                <text class="muted-text">{{ pricePlatformLabels[item.platform_id] }} · {{ item.pack_size }}{{ item.pack_unit }}</text>
                <text v-if="item.is_historical_low" class="ledger-pill trend-down">🏷 历史低价</text>
                <text
                  v-if="item.price_delta != null"
                  class="ledger-pill"
                  :class="{ 'trend-down': item.price_delta < 0 }"
                >{{ formatPriceDelta(item.price_delta) }}</text>
              </view>
            </view>
            <text v-if="!latestPriceTrends.length" class="muted-text block section-empty">
              {{ store.priceTrendsLoading ? '正在读取实测菜价…' : '去买菜页点「改实价」或录小票，自动追踪历史低价' }}
            </text>
          </view>

          <view class="insight-section">
            <text class="insight-title">最近开饭打卡</text>
            <text v-if="!store.logSummary?.logs?.length" class="muted-text block empty-logs">做完菜后打卡，记录会显示在这里。</text>
            <view v-for="log in store.logSummary?.logs ?? []" :key="log.id" class="log-item">
              <view class="row-between log-header">
                <text class="muted-text">{{ formatTime(log.created_at) }} · {{ log.servings }} 人</text>
                <text class="log-stars" :aria-label="log.rating + ' 星'">{{ '★'.repeat(log.rating) }}</text>
              </view>
              <text class="log-dishes">{{ log.dish_names.join(' · ') }}</text>
              <text class="muted-text block">预计食材费用 {{ formatYuan(log.total_cost) }} · 预计 {{ log.total_calories }} 千卡</text>
              <text v-if="log.note" class="log-note block">{{ log.note }}</text>
            </view>
          </view>
        </template>
      </view>
    </view>

    <view class="card">
      <button class="fold-toggle row-between" :aria-expanded="settingsExpanded" @tap="settingsExpanded = !settingsExpanded">
        <view>
          <text class="section-title block">⚙️ 偏好与高级设置</text>
          <text class="muted-text block fold-preview">模型配置 · 数据同步 · 账号清理</text>
        </view>
        <text class="fold-caret" aria-hidden="true">{{ settingsExpanded ? '▴' : '▾' }}</text>
      </button>
      <view v-if="settingsExpanded" class="fold-content settings-list">
        <button class="settings-row" @tap="openPreferences">
          <text class="settings-label">家庭饮食与忌口偏好</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row" @tap="openDynamicData">
          <text class="settings-label">实时菜谱与行情数据同步</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row" @tap="openGateway">
          <text class="settings-label">AI 模型调度网关设置</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row" @tap="openAbout">
          <text class="settings-label">关于与接口状态</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row" @tap="sheet = 'privacy'">
          <text class="settings-label">隐私保护与比价免责说明</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row" @tap="openAuthorizationSettings">
          <text class="settings-label">微信授权权限管理</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row" @tap="reopenOnboardingGuide">
          <text class="settings-label">重新查看新手上手指南</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row" :disabled="!!dataAction" @tap="confirmClearLocalCache">
          <text class="settings-label">清理本地缓存</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row" :disabled="!!dataAction" @tap="openExport">
          <text class="settings-label">导出个人数据</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
        <button class="settings-row privacy-danger" :disabled="!!dataAction || !!favoriteAction" @tap="confirmClearCloudData">
          <text class="settings-label">{{ dataAction === 'cloud' ? '正在处理账号重置…' : '清除我的云端数据（账号重置）' }}</text>
          <text class="chevron" aria-hidden="true">›</text>
        </button>
      </view>
    </view>

    <RecipeDetailSheet
      v-if="favoriteDetail"
      :open="true"
      :recipe-id="favoriteDetail.recipe_id"
      :recipe-name="favoriteDetail.name"
      :initial-servings="store.servings"
      :city="store.cityName"
      :menu-id="store.activeMenuId"
      :can-add="!!store.activeMenu && dataAction !== 'cloud'"
      :in-menu="tonightRecipeIds.has(favoriteDetail.recipe_id)"
      :add-busy="favoriteAction || store.loading || store.aiLoading"
      :compare-disabled="true"
      @close="favoriteDetail = null"
      @add-recipe="addFavoriteToMenu"
      @favorite-changed="loadFavorites"
    />

    <view v-if="sheet" class="sheet-layer">
      <view class="sheet-backdrop" @tap="closeSheet" @touchmove.stop.prevent />
      <view class="sheet">
        <view class="sheet-header row-between">
          <text class="section-title">{{ sheetTitles[sheet] }}</text>
          <button class="sheet-close" aria-label="关闭" @tap="closeSheet">×</button>
        </view>

        <scroll-view v-if="sheet === 'preferences'" scroll-y class="sheet-scroll">
          <view class="sheet-content">
            <view class="pref-row">
              <text class="label">家庭饮食目标</text>
              <view class="row-wrap dietary-goals">
                <button
                  v-for="goal in dietaryGoals"
                  :key="goal.id"
                  :class="['pill', { selected: store.dietaryGoal === goal.id }]"
                  :aria-pressed="store.dietaryGoal === goal.id"
                  @tap="store.setDietaryGoal(goal.id)"
                >{{ goal.label }}</button>
              </view>
            </view>
            <view class="pref-row">
              <view class="row-between">
                <text class="label">默认开饭人数</text>
                <text class="setting-value">{{ preferences.servings }} 人</text>
              </view>
              <slider :value="preferences.servings" :min="1" :max="8" :step="1" activeColor="#2F855A" @change="onDefaultServingsChange" />
            </view>
            <view class="pref-row">
              <view class="row-between">
                <text class="label">单餐默认预算</text>
                <text class="setting-value">¥{{ preferences.budget }}</text>
              </view>
              <slider :value="preferences.budget" :min="25" :max="200" :step="5" activeColor="#2F855A" @change="onDefaultBudgetChange" />
            </view>
            <view class="pref-row">
              <text class="label">忌口与过敏食材</text>
              <view class="row-wrap exclusions">
                <button
                  v-for="item in exclusionOptions"
                  :key="item"
                  :class="['pill', { selected: preferences.exclusions.includes(item) }]"
                  @tap="toggleExclusion(item)"
                >{{ preferences.exclusions.includes(item) ? '✓ ' : '' }}{{ item }}</button>
              </view>
              <view class="input-row">
                <input
                  v-model="customExclude"
                  class="field"
                  aria-label="自定义忌口食材"
                  placeholder="添加其他忌口食材"
                  confirm-type="done"
                  @confirm="addCustomExclusion"
                />
                <button class="pill" @tap="addCustomExclusion">添加</button>
              </view>
            </view>
          </view>
        </scroll-view>

        <scroll-view v-else-if="sheet === 'gateway'" scroll-y class="sheet-scroll">
          <view class="sheet-content">
            <text class="gateway-status">
              {{ store.llmConfig?.dispatch_mode === 'live_llm' ? '当前使用云端模型' : '当前使用本地语义引擎' }}
            </text>
            <view class="provider-list">
              <button
                v-for="provider in providerOptions"
                :key="provider.provider_id"
                :class="['provider-option', { selected: selectedProviderId === provider.provider_id }]"
                @tap="selectProvider(provider)"
              >
                <text class="label block">{{ provider.name }}</text>
                <text class="muted-text block">{{ provider.default_fast_model }} · {{ provider.base_url }}</text>
              </button>
            </view>
            <view class="gateway-field">
              <text class="label block">主力对话模型</text>
              <input v-model="fastModelInput" class="field" placeholder="模型名称" aria-label="主力对话模型" />
            </view>
            <view class="gateway-field">
              <text class="label block">API Key</text>
              <input
                v-model="apiKeyInput"
                :password="true"
                class="field"
                placeholder="留空沿用服务端配置"
                aria-label="API Key"
              />
            </view>
          </view>
        </scroll-view>

        <scroll-view v-else-if="sheet === 'privateRecipes'" scroll-y class="sheet-scroll">
          <view class="sheet-content">
            <text v-if="privateRecipesLoading" class="muted-text block" aria-live="polite">正在读取私房菜谱…</text>
            <view v-else-if="privateRecipesError" class="row-between private-recipes-feedback">
              <text class="muted-text" aria-live="polite">私房菜谱加载失败</text>
              <button class="pill" @tap="refreshPrivateRecipes">重试</button>
            </view>
            <text v-else-if="!store.privateRecipes.length" class="muted-text block">导入笔记后，保存的菜谱会显示在这里。</text>
            <text v-if="store.privateRecipes.length && !store.activeMenu" class="muted-text block">新建或加入菜单后，就能把菜谱加入今晚菜单。</text>
            <view v-for="recipe in store.privateRecipes" :key="recipe.id" class="private-recipe">
              <text class="label block">{{ recipe.name }}</text>
              <view class="row-wrap private-recipe-meta">
                <text class="ledger-pill">{{ recipe.source_label || '私房菜谱' }}</text>
                <text class="muted-text">约 {{ recipe.calories_per_base_serving }} 千卡/份</text>
              </view>
              <view class="row-wrap private-recipe-actions">
                <button
                  class="pill selected"
                  :loading="privateRecipeAction?.id === recipe.id && privateRecipeAction?.kind === 'add'"
                  :disabled="!!privateRecipeAction || !store.activeMenu || store.loading || store.aiLoading || tonightRecipeIds.has(recipe.id)"
                  @tap="applyPrivateRecipeAction(recipe.id, 'add')"
                >{{ tonightRecipeIds.has(recipe.id) ? '已加入今晚菜单' : '加入今晚菜单' }}</button>
                <button
                  class="pill"
                  :loading="privateRecipeAction?.id === recipe.id && privateRecipeAction?.kind === 'delete'"
                  :disabled="!!privateRecipeAction"
                  :aria-label="'删除菜谱 ' + recipe.name"
                  @tap="confirmPrivateRecipeDeletion(recipe)"
                >删除</button>
              </view>
            </view>
          </view>
        </scroll-view>

        <scroll-view v-else-if="sheet === 'privacy'" scroll-y class="sheet-scroll">
          <view class="sheet-content">
            <view class="pref-row">
              <text class="label block">位置权限</text>
              <text class="privacy-detail block">仅在你主动定位（包括地图选点）或在附近菜市场功能中请求定位时申请，用于匹配同城菜价、查找附近市场和导航。拒绝授权后仍可手动选择城市。</text>
            </view>
            <view class="pref-row">
              <text class="label block">剪贴板</text>
              <text class="privacy-detail block">仅在你主动点击「粘贴笔记」时读取剪贴板。点击复制清单、配比、省钱战报或个人数据等复制按钮时，才会写入剪贴板。</text>
            </view>
            <view class="pref-row">
              <text class="label block">冰箱拍照识菜</text>
              <text class="privacy-detail block">使用「拍照识别入库」并选定照片后，小程序会将照片上传至服务端。启用在线识别时，服务端会将照片交给所配置的视觉模型服务识别食材和估算数量，并把识别结果加入当前冰箱。请只拍食材，避免拍入人脸、证件或地址。</text>
            </view>
            <view class="pref-row">
              <text class="label block">菜价与省钱估算</text>
              <text class="privacy-detail block">各平台菜价为参考价，金额按商品包装规格估算，省钱金额也为估算。小程序不提供代下单或虚拟支付，实际价格和费用以各买菜小程序的结算页为准。</text>
            </view>
          </view>
        </scroll-view>

        <view v-else-if="sheet === 'about'" class="sheet-content compact-sheet">
          <text class="label block">晚饭吃啥</text>
          <text class="muted-text block">家庭排菜、食材配比与买菜比价</text>
          <text class="privacy-detail block" aria-live="polite">
            {{ apiHealthLoading ? '正在检查接口…' : apiHealthVersion ? `接口正常 · v${apiHealthVersion}` : '接口暂不可用' }}
          </text>
          <button class="pill" :disabled="apiHealthLoading" @tap="checkApiHealth">重新检查</button>
        </view>

        <view v-else-if="sheet === 'export'" class="sheet-content compact-sheet">
          <text class="privacy-detail block">可导出个人冰箱、最近 200 条打卡记录、收藏与拿手菜、私房菜谱、个人价格记录、收藏菜篮及饮食偏好。</text>
          <text v-if="dataAction === 'export'" class="muted-text block" aria-live="polite">正在读取云端数据…</text>
          <text v-else-if="exportError" class="muted-text block" aria-live="polite">{{ exportError }}</text>
          <button v-if="exportJson" class="primary" @tap="copyProfileExport">复制个人数据 JSON</button>
          <button v-else class="primary" :disabled="!!dataAction" @tap="prepareProfileExport">{{ exportError ? '重试' : '准备导出' }}</button>
        </view>

        <scroll-view v-else scroll-y class="sheet-scroll">
          <view class="sheet-content">
            <template v-if="store.dataStatus">
              <text class="label block">菜谱库 · {{ store.dataStatus.total_recipes }} 道</text>
              <text class="muted-text block">
                种子 {{ store.dataStatus.seed_recipes }} · 开源同步 {{ store.dataStatus.synced_oss_recipes }} · 私房 {{ store.dataStatus.private_recipes }}
              </text>
              <view class="row-wrap data-counts">
                <text v-for="source in recipeSources" :key="source.repo" class="pill">
                  {{ source.name }} {{ store.dataStatus.source_counts?.[source.repo] ?? 0 }} 道
                </text>
              </view>
              <view class="row-wrap data-counts">
                <text v-for="(count, category) in store.dataStatus.category_counts" :key="category" class="pill">{{ category }} {{ count }}</text>
              </view>
              <text class="muted-text block">菜谱同步 {{ store.dataStatus.last_recipe_sync_at ? formatTime(store.dataStatus.last_recipe_sync_at) : '暂无记录' }}</text>

              <view class="market-section">
                <text class="label block">农产品行情与 CPI</text>
                <text class="muted-text block">行情同步 {{ store.dataStatus.last_market_sync_at ? formatTime(store.dataStatus.last_market_sync_at) : '暂无记录' }}</text>
                <text class="market-cpi block">
                  全国 CPI 同比 {{ store.dataStatus.cpi_yoy_pct == null ? '暂无数据' : formatPercent(store.dataStatus.cpi_yoy_pct) }}
                  {{ store.dataStatus.cpi_period || '' }}
                </text>
                <text v-if="!store.dataStatus.market_benchmarks.length" class="muted-text block">暂无农产品行情。</text>
                <view v-for="item in store.dataStatus.market_benchmarks" :key="item.commodity_code" class="market-item">
                  <view class="row-between market-row">
                    <text class="label">{{ item.commodity_name }}</text>
                    <text>{{ item.latest_price }} {{ item.unit }} · {{ formatPercent(item.change_pct) }}</text>
                  </view>
                  <text class="muted-text block">{{ item.source }} · {{ formatTime(item.observed_at) }}</text>
                </view>
              </view>
            </template>
            <text v-else class="muted-text block">{{ dataLoading ? '正在读取数据状态…' : '数据状态暂不可用，可以尝试同步。' }}</text>
          </view>
        </scroll-view>

        <view v-if="sheet === 'data' || sheet === 'preferences' || sheet === 'gateway'" class="sheet-footer">
          <template v-if="sheet === 'data'">
            <text v-if="syncMessage" class="muted-text block sync-message">{{ syncMessage }}</text>
            <button class="primary" :loading="store.syncingData" :disabled="store.syncingData" @tap="onSyncData">
              {{ store.syncingData ? '同步中…' : '一键同步 1200+ 道菜谱与行情' }}
            </button>
          </template>
          <button v-else class="primary" :loading="saving" :disabled="saving" @tap="saveSettings">
            {{ sheet === 'preferences' ? '保存偏好' : '应用网关配置' }}
          </button>
        </view>
      </view>
    </view>
  </view>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { onHide, onShow } from '@dcloudio/uni-app'
// #ifdef MP-WEIXIN
import { onLoad, onShareAppMessage } from '@dcloudio/uni-app'
// #endif
import RecipeDetailSheet from '@/components/RecipeDetailSheet.vue'
import type { CityPriceIndexResponse, CookingLogSummary, DietaryGoal, FavoriteRecipeItem, FridgeItem, LLMProviderPreset, Recipe, SavedBasketItem, SavingsBadge } from '@/types/api'
import { pricePlatformLabels, useMealStore } from '@/stores/mealStore'
import { removeCacheByPrefix } from '@/utils/offlineCache'
import { vibrateLight } from '@/utils/platform'
import { apiRequest } from '@/utils/request'

const store = useMealStore()
const rankTitle = computed(() => store.logSummary?.rank_title || '精打细算新手')
const savingsChart = computed(() => {
  const points = store.savingsReport?.daily_points ?? []
  const amounts = points.flatMap((point) => [point.self_cook_cost, point.saved_amount])
  const min = Math.min(0, ...amounts)
  const range = Math.max(0, ...amounts) - min
  if (range === 0) return null

  const percent = (amount: number) => `${amount / range * 100}%`
  const barStyle = (amount: number) => ({
    bottom: percent(Math.min(0, amount) - min),
    height: percent(Math.abs(amount)),
  })
  return {
    axisBottom: percent(-min),
    days: points.map((point) => ({
      ...point,
      spentBar: barStyle(point.self_cook_cost),
      savedBar: barStyle(point.saved_amount),
    })),
  }
})
const topCookedDishes = computed(() => store.savingsReport?.top_cooked_dishes.slice(0, 3) ?? [])
const latestPriceTrends = computed(() => [...store.priceTrends]
  .sort((a, b) => b.observed_at.localeCompare(a.observed_at)))
const insightsExpanded = ref(false)
const historyExpanded = ref(false)
const settingsExpanded = ref(false)
const cityPriceIndex = ref<CityPriceIndexResponse | null>(null)
const cityPriceIndexLoading = ref(false)
const sheet = ref<'preferences' | 'gateway' | 'data' | 'privateRecipes' | 'privacy' | 'about' | 'export' | null>(null)
const sheetTitles = {
  preferences: '家庭饮食与忌口偏好',
  gateway: 'AI 模型调度网关设置',
  data: '实时菜谱与行情数据同步',
  privateRecipes: '📖 我的私房与导入菜谱',
  privacy: '📜 隐私保护与比价免责说明',
  about: '关于与接口状态',
  export: '导出个人数据',
}
const dataAction = ref<'cache' | 'cloud' | 'export' | null>(null)
const apiHealthLoading = ref(false)
const apiHealthVersion = ref('')
const exportJson = ref('')
const exportError = ref('')
let profileRefresh: Promise<void> | undefined
const privateRecipesLoading = ref(false)
const privateRecipesError = ref(false)
const privateRecipeAction = ref<{ id: string; kind: 'add' | 'delete' } | null>(null)
const tonightRecipeIds = computed(() => new Set(store.activeMenu?.dishes.map((entry) => entry.recipe_id)))
const favorites = ref<FavoriteRecipeItem[]>([])
const signatureFavorites = computed(() => favorites.value.filter((item) => item.is_signature))
const signatureOnly = ref(false)
const favoritesStatus = ref<'loading' | 'ready' | 'error'>('loading')
const visibleFavorites = computed(() => signatureOnly.value ? signatureFavorites.value : favorites.value)
const showAllFavorites = ref(false)
const favoritePreview = computed(() => showAllFavorites.value ? visibleFavorites.value : visibleFavorites.value.slice(0, 3))
const favoriteDetail = ref<FavoriteRecipeItem | null>(null)
const favoriteAction = ref(false)
let favoritesVersion = 0
let profileVisible = false
const saving = ref(false)
const dataLoading = ref(false)
const syncMessage = ref('')
const recipeSources = [
  { name: 'HowToCook', repo: 'Anduin2017/HowToCook' },
  { name: '老乡鸡溯源', repo: 'Gar-b-age/CookLikeHOC' },
  { name: '食用手册', repo: 'YunYouJun/cook' },
]
const customExclude = ref('')
const dietaryGoals: { id: DietaryGoal; label: string }[] = [
  { id: 'all', label: '均衡家常' },
  { id: 'high_protein', label: '💪 减脂高蛋白' },
  { id: 'low_carb', label: '🥗 控糖低碳' },
  { id: 'gentle_family', label: '👶 老少清淡' },
  { id: 'solo_quick', label: '🥢 一人食快手' },
]
const commonExclusions = ['香菜', '折耳根', '芹菜', '海鲜', '花生', '内脏']
const preferences = ref({ servings: 2, budget: 65, exclusions: [] as string[] })
const exclusionOptions = computed(() => Array.from(new Set([...commonExclusions, ...preferences.value.exclusions])))

const defaultProviders: LLMProviderPreset[] = [
  {
    provider_id: 'agy_pool',
    name: 'AGY 号池反代网关',
    base_url: 'http://127.0.0.1:8317/v1',
    default_fast_model: 'gemini-2.5-flash',
    default_vision_model: 'gemini-2.5-pro',
  },
  {
    provider_id: 'codex_pool',
    name: 'Codex 号池反代网关',
    base_url: 'http://127.0.0.1:8318/v1',
    default_fast_model: 'codex-mini-latest',
    default_vision_model: 'gpt-4o',
  },
  {
    provider_id: 'deepseek',
    name: 'DeepSeek 官方',
    base_url: 'https://api.deepseek.com/v1',
    default_fast_model: 'deepseek-chat',
    default_vision_model: 'deepseek-chat',
  },
  {
    provider_id: 'qwen',
    name: '阿里云百炼通义千问',
    base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1',
    default_fast_model: 'qwen-plus',
    default_vision_model: 'qwen-vl-plus',
  },
  {
    provider_id: 'doubao',
    name: '火山方舟豆包',
    base_url: 'https://ark.cn-beijing.volces.com/api/v3',
    default_fast_model: 'doubao-pro-32k',
    default_vision_model: 'doubao-vision-pro-32k',
  },
]
const providerOptions = computed(() => store.llmConfig?.available_providers?.length
  ? store.llmConfig.available_providers
  : defaultProviders)
const selectedProviderId = ref('deepseek')
const selectedBaseUrl = ref('https://api.deepseek.com/v1')
const fastModelInput = ref('deepseek-chat')
const apiKeyInput = ref('')

function copySavingsReport(): void {
  const summary = store.logSummary
  if (!summary) return
  uni.setClipboardData({
    data: `我在「晚饭吃啥」累计下厨 ${summary.total_meals} 顿，比外卖预计省 ${formatYuan(summary.estimated_takeout_saved)}，当前段位「${rankTitle.value}」。`,
    success: vibrateLight,
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
  })
}

function formatPriceDelta(delta: number): string {
  if (delta === 0) return '较上次持平'
  return `${delta < 0 ? '↓ 较上次降' : '↑ 较上次涨'}¥${Math.abs(delta).toFixed(2)}`
}

function formatYuan(value: number): string {
  const amount = Number(value.toFixed(2))
  return `${amount < 0 ? '-' : ''}¥${Math.abs(amount)}`
}

function formatBadgeProgress(badge: SavingsBadge): string {
  if (!badge.progress_text) return badge.desc.replace('比外卖省', '比外卖预计省')
  if (badge.id === 'saved_100' || badge.id === 'savings_ceo') return `比外卖预计省 ${badge.progress_text}`
  return badge.progress_text
}

async function loadFavorites(): Promise<void> {
  if (dataAction.value === 'cloud') return
  const version = ++favoritesVersion
  const city = store.cityName
  favoritesStatus.value = 'loading'
  try {
    const items = await apiRequest<FavoriteRecipeItem[]>(
      `/api/v1/favorites?city=${encodeURIComponent(city)}`, 'GET', undefined, { skipDedup: true },
    )
    if (version !== favoritesVersion || city !== store.cityName) return
    favorites.value = items
    favoritesStatus.value = 'ready'
  } catch {
    if (version === favoritesVersion && city === store.cityName) favoritesStatus.value = 'error'
  }
}

async function addFavoriteToMenu(recipeId: string): Promise<void> {
  const menuId = store.activeMenu?.id
  if (favoriteAction.value || dataAction.value === 'cloud' || !menuId || store.loading
    || store.aiLoading || tonightRecipeIds.value.has(recipeId)) return
  favoriteAction.value = true
  try {
    if (!await store.addDishToActiveMenu(recipeId)) return
    vibrateLight()
    if (store.mode === 'weekly' && !await store.selectMenu(menuId)) {
      uni.showToast({ title: '已加菜，今晚菜单暂时无法同步', icon: 'none' })
      return
    }
    uni.showActionSheet({
      alertText: '已加入今晚菜单',
      itemList: ['去菜单首页', '去买菜'],
      success: ({ tapIndex }) => uni.switchTab({
        url: tapIndex === 0 ? '/pages/index/index' : '/pages/grocery/index',
        fail: () => uni.showToast({ title: '已加菜，请从底部切换页面', icon: 'none' }),
      }),
    })
  } finally {
    favoriteAction.value = false
  }
}

async function removeFavorite(recipeId: string): Promise<void> {
  if (favoriteAction.value || dataAction.value === 'cloud') return
  favoriteAction.value = true
  try {
    const result = await apiRequest<{ ok: boolean }>(`/api/v1/favorites/${encodeURIComponent(recipeId)}`, 'DELETE')
    if (!result.ok) throw new Error('取消收藏失败')
    favorites.value = favorites.value.filter((item) => item.recipe_id !== recipeId)
    if (favoritesStatus.value === 'loading') void loadFavorites()
    vibrateLight()
    uni.showToast({ title: '已取消收藏', icon: 'none' })
  } catch {
    uni.showToast({ title: '取消收藏失败，请重试', icon: 'none' })
    void loadFavorites()
  } finally {
    favoriteAction.value = false
  }
}

function openMenu(): void {
  uni.switchTab({ url: '/pages/index/index' })
}

function openFridge(): void {
  uni.navigateTo({ url: '/pages/fridge/index' })
}

function openCooking(): void {
  uni.navigateTo({ url: '/pages/cooking/index' })
}

function openPrivateRecipes(): void {
  sheet.value = 'privateRecipes'
  void refreshPrivateRecipes()
}

async function refreshPrivateRecipes(): Promise<void> {
  if (privateRecipesLoading.value) return
  privateRecipesLoading.value = true
  try {
    privateRecipesError.value = !await store.loadPrivateRecipes()
  } finally {
    privateRecipesLoading.value = false
  }
}

async function applyPrivateRecipeAction(recipeId: string, kind: 'add' | 'delete'): Promise<void> {
  if (privateRecipeAction.value) return
  if (kind === 'add' && (!store.activeMenu || store.loading || store.aiLoading || tonightRecipeIds.value.has(recipeId))) return
  privateRecipeAction.value = { id: recipeId, kind }
  try {
    const success = kind === 'add' ? await store.addDishToActiveMenu(recipeId) : await store.deletePrivateRecipe(recipeId)
    if (success) uni.showToast({ title: kind === 'add' ? '已加入今晚菜单' : '菜谱已删除', icon: 'none' })
  } finally {
    privateRecipeAction.value = null
  }
}

function confirmPrivateRecipeDeletion(recipe: Recipe): void {
  uni.showModal({
    title: '删除菜谱',
    content: `确定删除「${recipe.name}」？`,
    confirmText: '删除',
    success: ({ confirm }) => {
      if (confirm) void applyPrivateRecipeAction(recipe.id, 'delete')
    },
  })
}

function openPreferences(): void {
  preferences.value = { servings: store.servings, budget: store.budgetPerMeal, exclusions: [...store.excludedIngredients] }
  customExclude.value = ''
  sheet.value = 'preferences'
}

function openGateway(): void {
  const cfg = store.llmConfig
  selectedProviderId.value = cfg?.active_provider || 'deepseek'
  selectedBaseUrl.value = cfg?.base_url ?? 'https://api.deepseek.com/v1'
  fastModelInput.value = cfg?.fast_model ?? 'deepseek-chat'
  apiKeyInput.value = ''
  sheet.value = 'gateway'
}

async function openDynamicData(): Promise<void> {
  sheet.value = 'data'
  dataLoading.value = true
  try {
    await store.loadDataStatus()
  } finally {
    dataLoading.value = false
  }
}

async function onSyncData(): Promise<void> {
  if (store.syncingData) return
  syncMessage.value = ''
  try {
    const result = await store.syncDynamicData()
    if (result) syncMessage.value = result.message
  } catch (error) {
    syncMessage.value = error instanceof Error ? error.message : '同步失败，请重试'
  }
}

function formatPercent(value: number): string {
  return `${value > 0 ? '+' : ''}${value}%`
}

function closeSheet(): void {
  if (saving.value) return
  sheet.value = null
  apiKeyInput.value = ''
  exportJson.value = ''
}

function onDefaultServingsChange(event: { detail: { value: number } }): void {
  preferences.value.servings = event.detail.value
}

function onDefaultBudgetChange(event: { detail: { value: number } }): void {
  preferences.value.budget = event.detail.value
}

function toggleExclusion(name: string): void {
  const index = preferences.value.exclusions.indexOf(name)
  if (index >= 0) preferences.value.exclusions.splice(index, 1)
  else preferences.value.exclusions.push(name)
}

function addCustomExclusion(): void {
  const name = customExclude.value.trim()
  if (!name) return
  if (!preferences.value.exclusions.includes(name)) preferences.value.exclusions.push(name)
  customExclude.value = ''
}

function selectProvider(provider: LLMProviderPreset): void {
  selectedProviderId.value = provider.provider_id
  selectedBaseUrl.value = provider.base_url
  fastModelInput.value = provider.default_fast_model
}

async function saveSettings(): Promise<void> {
  const target = sheet.value
  if (saving.value || (target !== 'preferences' && target !== 'gateway')) return
  saving.value = true
  try {
    if (target === 'preferences') {
      addCustomExclusion()
      const { servings, budget, exclusions } = preferences.value
      const saved = await store.savePreferences({
        default_servings: servings,
        budget_per_meal: budget,
        excluded_ingredients: [...exclusions],
      })
      if (!saved) {
        uni.showToast({ title: '偏好保存失败，请重试', icon: 'none' })
        return
      }
      await store.generatePlan()
      uni.showToast({ title: '饮食偏好已保存', icon: 'none' })
    } else {
      const saved = await store.updateLLMConfig({
        provider_id: selectedProviderId.value,
        base_url: selectedBaseUrl.value,
        fast_model: fastModelInput.value.trim() || undefined,
        api_key: apiKeyInput.value.trim() || undefined,
      })
      apiKeyInput.value = ''
      if (!saved) return
    }
    sheet.value = null
  } finally {
    saving.value = false
  }
}

function formatTime(iso: string): string {
  return iso ? iso.replace('T', ' ').slice(0, 16) : '刚刚'
}

function openAbout(): void {
  sheet.value = 'about'
  void checkApiHealth()
}

async function checkApiHealth(): Promise<void> {
  if (apiHealthLoading.value) return
  apiHealthLoading.value = true
  apiHealthVersion.value = ''
  try {
    const health = await apiRequest<{ status: string; version: string }>('/health')
    if (health?.status === 'ok') apiHealthVersion.value = health.version || ''
  } catch {
    // The status sheet remains available when the service is offline.
  } finally {
    apiHealthLoading.value = false
  }
}

function openExport(): void {
  exportError.value = ''
  sheet.value = 'export'
}

async function prepareProfileExport(): Promise<void> {
  if (dataAction.value || sheet.value !== 'export') return
  dataAction.value = 'export'
  exportError.value = ''
  try {
    const [fridge, cooking, favorites, recipes, prices, baskets, preferences] = await Promise.all([
      apiRequest<FridgeItem[]>('/api/v1/fridge'),
      apiRequest<CookingLogSummary>('/api/v1/cooking-logs'),
      apiRequest('/api/v1/favorites'),
      apiRequest('/api/v1/recipes/private'),
      apiRequest('/api/v1/prices/calibrations'),
      apiRequest<SavedBasketItem[]>('/api/v1/baskets'),
      apiRequest('/api/v1/preferences'),
    ])
    if (sheet.value !== 'export') return
    exportJson.value = JSON.stringify({
      exported_at: new Date().toISOString(),
      fridge: fridge.map(({ added_by_openid, ...item }) => item),
      recent_cooking_logs: cooking.logs,
      favorites,
      private_recipes: recipes,
      price_observations: prices,
      saved_baskets: baskets.filter((item) => !item.is_builtin),
      preferences,
    }, null, 2)
  } catch {
    exportError.value = '读取个人数据失败，请重试。'
  } finally {
    dataAction.value = null
  }
}

function copyProfileExport(): void {
  if (sheet.value !== 'export' || !exportJson.value) return
  uni.setClipboardData({
    data: exportJson.value,
    success: () => uni.showToast({ title: '个人数据已复制', icon: 'success' }),
    fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
  })
}

function openAuthorizationSettings(): void {
  // #ifdef MP-WEIXIN
  if (typeof uni.openSetting === 'function') {
    try {
      uni.openSetting({
        fail: () => uni.showToast({ title: '暂时无法打开，可从微信小程序右上角进入设置', icon: 'none' }),
      })
      return
    } catch {
      uni.showToast({ title: '暂时无法打开，请稍后重试', icon: 'none' })
      return
    }
  }
  // #endif
  uni.showToast({ title: '请在微信小程序中查看或关闭位置权限', icon: 'none' })
}

function reopenOnboardingGuide(): void {
  try {
    uni.removeStorageSync('wanfan_onboarding_v1_dismissed')
  } catch {
    uni.showToast({ title: '暂时无法重置新手指南，请重试', icon: 'none' })
    return
  }

  uni.$emit('wanfan:onboarding-replay')
  const url = '/pages/index/index'
  uni.switchTab({
    url,
    fail: () => uni.reLaunch({
      url,
      fail: () => uni.showToast({ title: '请从底部打开菜单页', icon: 'none' }),
    }),
  })
}

function confirmDataAction(options: Pick<UniNamespace.ShowModalOptions, 'title' | 'content' | 'confirmText' | 'confirmColor'>): Promise<boolean> {
  return new Promise((resolve, reject) => uni.showModal({
    ...options,
    success: ({ confirm }) => resolve(confirm),
    fail: reject,
  }))
}

function countOfflineCache(): number {
  // 与 offlineCache.ts 的存储命名空间一致，包含按条件保存的 SWR 条目。
  return uni.getStorageInfoSync().keys.filter((key) => key.startsWith('wf_cache_v1_')).length
}

async function clearCacheAndRefresh(refresh: () => Promise<boolean | void>): Promise<boolean> {
  removeCacheByPrefix('')
  store.bestValueDishes = []
  store.bestValueRevision += 1
  store.seasonalHighlights = null
  let localDataCleared: boolean | void
  try {
    localDataCleared = await refresh()
  } finally {
    // 刷新会保存新的离线快照，确认清理后让本地缓存保持空白。
    removeCacheByPrefix('')
  }
  try {
    return localDataCleared !== false && countOfflineCache() === 0
  } catch {
    return false
  }
}

async function confirmClearLocalCache(): Promise<void> {
  if (dataAction.value) return
  dataAction.value = 'cache'
  try {
    const count = countOfflineCache()
    if (!await confirmDataAction({
      title: '清理本地缓存',
      content: `当前有 ${count} 项本地缓存。确认后将清理离线快照和推荐缓存，云端数据不会受影响。`,
      confirmText: '清理',
    })) return
    await profileRefresh
    const cleared = await clearCacheAndRefresh(refreshProfileData)
    uni.showToast({ title: cleared ? '本地缓存已清理' : '部分缓存未能清理，请重试', icon: 'none' })
  } catch {
    uni.showToast({ title: '无法清理本地缓存，请重试', icon: 'none' })
  } finally {
    dataAction.value = null
  }
}

async function requestCloudDataClear(): Promise<void> {
  let result: { status?: string; ok?: boolean }
  try {
    result = await apiRequest('/api/v1/profile/data/clear', 'POST', { confirm: true })
  } catch (error) {
    if (!(error instanceof Error) || !['Not Found', 'Method Not Allowed', '接口请求异常 (404)', '接口请求异常 (405)'].includes(error.message)) throw error
    result = await apiRequest('/api/v1/profile/data', 'DELETE', { confirm: true })
  }
  if (result?.status !== 'cleared' && result?.ok !== true) throw new Error('未能确认云端数据已清除')
}

async function refreshAfterCloudClear(): Promise<boolean> {
  ++favoritesVersion
  favorites.value = []
  favoritesStatus.value = 'ready'
  signatureOnly.value = false
  showAllFavorites.value = false
  const recentLocationsCleared = store.resetAfterAccountClear()
  await Promise.allSettled([
    store.bootstrap(), store.loadSavingsReport(7), store.loadPriceTrends(), refreshPrivateRecipes(), store.loadSavedBaskets(),
  ])
  return recentLocationsCleared
}

async function confirmClearCloudData(): Promise<void> {
  if (dataAction.value || favoriteAction.value) return
  dataAction.value = 'cloud'
  let cloudCleared = false
  try {
    if (!await confirmDataAction({
      title: '清除我的云端数据',
      content: '将永久删除个人冰箱、打卡记录、价格校准、省钱菜篮、个人私房菜、收藏与拿手菜标记和个人饮食偏好。你独自拥有的默认菜单和单人自建菜单会删除。你会退出多人共享菜单，若你是房主，房主将移交给其他成员。',
      confirmText: '下一步',
      confirmColor: '#a12e23',
    })) return
    if (!await confirmDataAction({
      title: '最后确认账号重置',
      content: '确定永久清除这些个人数据并退出共享菜单吗？操作无法撤销，还会清理本地缓存并重置本机饮食偏好。',
      confirmText: '永久清除',
      confirmColor: '#a12e23',
    })) return
    await profileRefresh
    await requestCloudDataClear()
    cloudCleared = true
    const cleared = await clearCacheAndRefresh(refreshAfterCloudClear)
    uni.showToast({ title: cleared ? '云端与本地数据已清除' : '云端已清除，部分本地数据未能清除', icon: 'none' })
  } catch {
    uni.showToast({ title: cloudCleared ? '云端已清除，页面刷新失败' : '未能确认云端数据已清除，请稍后重试', icon: 'none' })
  } finally {
    dataAction.value = null
  }
}

async function refreshProfileData(): Promise<void> {
  await Promise.allSettled([
    store.loadSavingsReport(7), store.loadPriceTrends(), refreshPrivateRecipes(),
    ...(!store.activeMenu && !store.days.length
      ? [store.bootstrap()]
      : [store.loadFridge(), store.loadCookingLogs(), store.loadLLMConfig()]),
  ])
}

onShow(() => {
  profileVisible = true
  void loadFavorites()
  if (dataAction.value || profileRefresh) return
  profileRefresh = refreshProfileData().finally(() => { profileRefresh = undefined })
})

watch(() => store.cityName, () => {
  if (profileVisible) void loadFavorites()
})
watch([insightsExpanded, () => store.cityName], async ([expanded, city], _, onCleanup) => {
  cityPriceIndex.value = null
  cityPriceIndexLoading.value = expanded
  if (!expanded) return
  let active = true
  onCleanup(() => { active = false })
  try {
    const index = await apiRequest<CityPriceIndexResponse>(`/api/v1/location/city-price-index?city=${encodeURIComponent(city)}`)
    if (active && Number.isFinite(index?.price_index)) cityPriceIndex.value = index
  } catch {
    // Show the unavailable state without hiding the rest of the report.
  } finally {
    if (active) cityPriceIndexLoading.value = false
  }
})
onHide(() => {
  profileVisible = false
  favoriteDetail.value = null
  closeSheet()
})

// #ifdef MP-WEIXIN
onLoad(() => uni.showShareMenu({ menus: ['shareAppMessage'] }))

onShareAppMessage(() => {
  const summary = store.logSummary
  const title = summary
    ? `晚饭吃啥｜${rankTitle.value} · 比外卖预计省 ${formatYuan(summary.estimated_takeout_saved)}`
    : '晚饭吃啥｜我的省钱战报'
  return { title, path: '/pages/index/index' }
})
// #endif
</script>

<style scoped>
.profile-page {
  min-height: 100vh;
  box-sizing: border-box;
  padding-bottom: calc(36rpx + env(safe-area-inset-bottom));
  background: #F5F7F6;
}
.profile-page .card { padding: 22rpx 24rpx; margin-bottom: 18rpx; }
button {
  margin: 0;
  line-height: 1.4;
}
button::after { border: 0; }
button[disabled] { opacity: 0.55; }
.block {
  display: block;
}
.favorite-filters,
.favorite-item-actions {
  gap: 12rpx;
  margin-top: 12rpx;
}
.favorite-filter {
  min-height: 54rpx;
  padding: 10rpx 16rpx;
  border-radius: 999rpx;
  background: #EFF5F1;
  color: #475569;
  font-size: 24rpx;
}
.favorite-filter.selected { background: #DCF3E4; color: #226C47; }
.shortcut-button.favorite-empty-action { margin-top: 10rpx; background: #EDF7F0; color: #2F855A; }
.favorite-item {
  margin-top: 16rpx;
  padding-top: 16rpx;
  border-top: 1rpx solid #E6ECE8;
}
.favorite-meta { margin-top: 6rpx; }
.savings-heading { gap: 10rpx; }
.stats-row {
  display: grid;
  grid-template-columns: 1.24fr 1fr 1fr;
  margin-top: 16rpx;
  padding: 14rpx 8rpx;
  border-radius: 18rpx;
  background: #F2FBF5;
}
.stat { min-width: 0; padding: 0 8rpx; text-align: center; }
.stat + .stat { border-left: 1rpx solid #E6ECE8; }
.stat-value, .stat-label { display: block; }
.stat-value {
  color: #1E293B;
  font-size: 32rpx;
  font-weight: 700;
  line-height: 1.25;
  overflow-wrap: anywhere;
}
.savings-value { color: #2F855A; }
.stat-label { margin-top: 4rpx; color: #64748B; font-size: 22rpx; }
.savings-actions { margin-top: 12rpx; }
.report-button, .shortcut-button {
  min-height: 54rpx;
  padding: 10rpx 16rpx;
  border-radius: 999rpx;
  background: #EFF5F1;
  color: #226C47;
  font-size: 24rpx;
  font-weight: 600;
}
.favorite-link, .fold-toggle, .settings-row, .history-toggle {
  display: flex;
  align-items: center;
  gap: 12rpx;
  width: 100%;
  background: transparent;
  color: #1E293B;
  text-align: left;
}
.favorite-link, .fold-toggle, .history-toggle { justify-content: space-between; padding: 0; }
.favorite-name { min-width: 0; gap: 6rpx 10rpx; overflow-wrap: break-word; }
.favorite-ratio, .favorite-more { color: #226C47; font-size: 24rpx; font-weight: 600; }
.favorite-ratio { flex-shrink: 0; }
.favorite-more { margin-top: 8rpx; padding: 10rpx 0; background: transparent; }
.profile-shortcuts {
  margin-top: 16rpx;
  padding-top: 14rpx;
  border-top: 1rpx solid #E6ECE8;
  gap: 8rpx;
}
.fold-preview { margin-top: 2rpx; }
.fold-caret { flex-shrink: 0; color: #64748B; font-size: 30rpx; }
.fold-content, .insight-section {
  margin-top: 16rpx;
  padding-top: 16rpx;
  border-top: 1rpx solid #E6ECE8;
}
.history-toggle.insight-section { border-radius: 0; }
.insight-title { color: #1E293B; font-size: 27rpx; font-weight: 700; }
.weekly-headline {
  color: #475569;
  font-size: 27rpx;
  line-height: 1.5;
}
.weekly-metrics {
  margin-top: 14rpx;
}
.weekly-metric,
.weekly-dish {
  padding: 8rpx 16rpx;
  border-radius: 999rpx;
  font-size: 23rpx;
  overflow-wrap: break-word;
}
.weekly-metric {
  background: #EFF5F1;
  color: #226C47;
  font-weight: 700;
}
.weekly-chart,
.weekly-empty {
  margin-top: 20rpx;
  padding: 18rpx 12rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 18rpx;
  background: #fff;
}
.weekly-legend {
  justify-content: center;
  margin-bottom: 18rpx;
  color: #64748B;
  font-size: 22rpx;
}
.weekly-legend-item {
  display: flex;
  align-items: center;
}
.weekly-swatch {
  width: 12rpx;
  height: 12rpx;
  margin-right: 8rpx;
  border-radius: 50%;
}
.weekly-columns {
  display: flex;
}
.weekly-day {
  flex: 1;
  min-width: 0;
  text-align: center;
}
.weekly-amount,
.weekly-date {
  display: block;
  font-size: 20rpx;
  line-height: 24rpx;
  word-break: break-all;
}
.weekly-amount {
  display: flex;
  align-items: flex-end;
  justify-content: center;
  height: 48rpx;
  margin-bottom: 8rpx;
  color: #226C47;
  font-weight: 700;
}
.weekly-date {
  margin-top: 8rpx;
  color: #64748B;
}
.weekly-bars {
  position: relative;
  display: flex;
  align-items: flex-end;
  justify-content: center;
  height: 136rpx;
}
.weekly-axis {
  position: absolute;
  right: 0;
  left: 0;
  height: 1rpx;
  background: #D5E1DA;
}
.weekly-bar {
  position: relative;
  width: 16rpx;
  border-radius: 8rpx;
}
.weekly-bar + .weekly-bar {
  margin-left: 6rpx;
}
.weekly-spent {
  background: #A8B8C2;
}
.weekly-saved {
  background: #2F855A;
}
.weekly-empty {
  background: #F5F7F6;
  color: #64748B;
  font-size: 24rpx;
  line-height: 1.5;
  text-align: center;
}
.weekly-favorites {
  margin-top: 20rpx;
}
.weekly-favorites-title {
  margin-bottom: 10rpx;
  color: #1E293B;
  font-size: 26rpx;
  font-weight: 700;
}
.weekly-dish {
  background: #EFF5F1;
  color: #475569;
}
.badge-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12rpx;
  margin-top: 16rpx;
}
.savings-badge {
  min-width: 0;
  padding: 16rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 16rpx;
  background: #F5F7F6;
  color: #475569;
  overflow-wrap: break-word;
}
.badge-unlocked {
  border-color: #E6ECE8;
  background: #F2FBF5;
  color: #226C47;
}
.badge-heading,
.ledger-heading {
  gap: 8rpx;
}
.badge-icon {
  font-size: 36rpx;
  filter: grayscale(1);
}
.badge-unlocked .badge-icon {
  filter: none;
}
.badge-status,
.ledger-pill {
  padding: 3rpx 10rpx;
  border-radius: 999rpx;
  background: #EFF5F1;
  font-size: 21rpx;
}
.badge-unlocked .badge-status,
.trend-down {
  background: #DCF3E4;
  color: #226C47;
}
.badge-title,
.ledger-name {
  font-size: 27rpx;
  font-weight: 700;
}
.badge-progress {
  margin-top: 2rpx;
  font-size: 23rpx;
}
.section-empty {
  margin-top: 12rpx;
}
.ledger-item {
  padding-top: 14rpx;
  margin-top: 14rpx;
  border-top: 1rpx solid #E6ECE8;
}
.ledger-price {
  flex-shrink: 0;
  color: #1E293B;
  font-weight: 700;
}
.ledger-meta {
  gap: 4rpx 10rpx;
  margin-top: 4rpx;
}
.ledger-pill {
  font-weight: 600;
}
.settings-list { padding-top: 0; }
.settings-row { justify-content: space-between; min-height: 76rpx; padding: 14rpx 0; border-radius: 0; }
.settings-row + .settings-row { border-top: 1rpx solid #E6ECE8; }
.privacy-danger { color: #A12E23; }
.privacy-detail {
  margin-top: 6rpx;
  color: #475569;
  font-size: 26rpx;
  line-height: 1.6;
}
.settings-label {
  flex: 1;
  font-size: 27rpx;
  font-weight: 600;
}
.chevron {
  color: #64748B;
  font-size: 34rpx;
}
.empty-logs,
.log-item {
  margin-top: 12rpx;
}
.log-item + .log-item {
  padding-top: 12rpx;
  border-top: 1rpx solid #E6ECE8;
}
.log-header {
  gap: 8rpx;
}
.log-dishes {
  display: block;
  margin: 4rpx 0;
  font-size: 27rpx;
  font-weight: 600;
}
.log-stars {
  color: #2F855A;
  font-size: 22rpx;
}
.log-note {
  color: #475569;
  font-size: 24rpx;
  overflow-wrap: break-word;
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
  background: rgba(30, 41, 59, 0.35);
}
.sheet {
  position: absolute;
  z-index: 11;
  right: 0;
  bottom: 0;
  left: 0;
  padding-bottom: env(safe-area-inset-bottom);
  background: #FFFFFF;
  border-radius: 28rpx 28rpx 0 0;
}
.sheet-header,
.sheet-content,
.sheet-footer {
  padding: 16rpx 24rpx;
}
.sheet-header {
  border-bottom: 1rpx solid #E6ECE8;
}
.sheet-close {
  flex-shrink: 0;
  width: 62rpx;
  height: 62rpx;
  border-radius: 50%;
  padding: 0;
  color: #475569;
  background: #EFF5F1;
  font-size: 38rpx;
  line-height: 62rpx;
}
.sheet-scroll {
  height: 53vh;
}
.compact-sheet { display: flex; flex-direction: column; align-items: flex-start; gap: 10rpx; }
.private-recipe {
  padding: 16rpx 0;
  overflow-wrap: break-word;
}
.private-recipe + .private-recipe {
  border-top: 1rpx solid #E6ECE8;
}
.private-recipe-meta,
.private-recipe-actions,
.private-recipes-feedback {
  gap: 10rpx;
}
.private-recipe-meta,
.private-recipe-actions {
  margin-top: 10rpx;
}
.sheet-footer {
  border-top: 1rpx solid #E6ECE8;
}
.data-counts {
  gap: 8rpx;
  margin: 12rpx 0;
}
.market-section {
  border-top: 1rpx solid #E6ECE8;
  margin-top: 18rpx;
  padding-top: 16rpx;
}
.market-cpi,
.market-item {
  margin-top: 10rpx;
  padding: 10rpx 0;
  font-size: 24rpx;
}
.market-item {
  border-top: 1rpx solid #E6ECE8;
}
.market-row {
  gap: 12rpx;
}
.sync-message {
  margin-bottom: 10rpx;
}
.primary,
.pill {
  border-radius: 16rpx;
  font-size: 25rpx;
  font-weight: 600;
  padding: 12rpx 16rpx;
}
.primary {
  width: 100%;
  border-radius: 999rpx;
  background: #2F855A;
  color: #FFFFFF;
  padding: 17rpx;
  font-size: 27rpx;
}
.pill {
  background: #EFF5F1;
  color: #475569;
}
.selected {
  background: #DCF3E4;
  color: #226C47;
}
.pref-row {
  padding: 10rpx 0;
}
.pref-row + .pref-row {
  border-top: 1rpx solid #E6ECE8;
}
.pref-row slider {
  margin: 8rpx 6rpx;
}
.label,
.setting-value {
  font-size: 26rpx;
  font-weight: 600;
}
.setting-value {
  color: #2F855A;
}
.dietary-goals .pill {
  border-radius: 999rpx;
}
.dietary-goals,
.exclusions,
.input-row,
.gateway-field,
.field {
  margin-top: 10rpx;
}
.input-row {
  display: flex;
  gap: 12rpx;
}
.input-row .field {
  flex: 1;
  min-width: 0;
  margin-top: 0;
}
.field {
  height: 40rpx;
  padding: 12rpx 16rpx;
  border: 1rpx solid #E6ECE8;
  border-radius: 14rpx;
  background: #F5F7F6;
  font-size: 26rpx;
}
.gateway-status {
  color: #226C47;
  font-size: 24rpx;
}
.provider-list {
  display: flex;
  flex-direction: column;
  gap: 8rpx;
  margin-top: 12rpx;
}
.provider-option {
  width: 100%;
  padding: 12rpx 16rpx;
  background: #F5F7F6;
  color: #1E293B;
  border-radius: 14rpx;
  text-align: left;
  white-space: normal;
  overflow-wrap: break-word;
}
.provider-option.selected {
  background: #DCF3E4;
  color: #226C47;
}
</style>
