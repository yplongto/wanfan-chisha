<template>
  <view class="page-wrap menu-page">
    <view v-if="sharedPreview" class="card menu-card">
      <view class="menu-card-header">
        <view class="menu-card-heading">
          <text class="menu-title">🍽️ 好友分享的{{ sharedPreview.groups.length > 1 ? '本周菜单' : '菜单' }}</text>
          <text class="muted-text block">{{ sharedPreview.servings }} 人份</text>
        </view>
        <button class="pill" :disabled="!!sharedMenuAction" @tap="closeSharedPreview">返回我的菜单</button>
      </view>
      <text v-if="sharedPreviewLoading" class="muted-text empty-state block">正在加载好友菜单…</text>
      <template v-else>
        <view v-for="(group, groupIndex) in sharedPreview.groups" :key="groupIndex">
          <text v-if="sharedPreview.groups.length > 1" class="shared-day block">{{ weekdays[groupIndex] }}</text>
          <template v-for="(recipeId, dishIndex) in group" :key="dishIndex">
            <button
              v-if="sharedRecipes[recipeId]"
              class="dish-row shared-dish"
              :disabled="!!sharedMenuAction"
              @tap="openSharedRecipe(sharedRecipes[recipeId])"
            >
              <text class="dish-name">{{ sharedRecipes[recipeId].name }}</text>
              <text class="muted-text">食材与调料配比 ›</text>
            </button>
          </template>
        </view>
        <view v-if="sharedRecipeError" class="row-between shared-feedback">
          <text class="muted-text">部分菜谱暂不可查看，无法整份采纳或比价</text>
          <button class="pill" :disabled="!!sharedMenuAction" @tap="loadSharedPreview(sharedPreview)">重试</button>
        </view>
      </template>
      <view class="shared-actions">
        <button
          class="primary"
          :loading="sharedMenuAction === 'adopt'"
          :disabled="sharedActionsDisabled"
          @tap="useSharedMenu('adopt')"
        >📥 采纳为我的今晚菜单</button>
        <button
          class="share-action"
          :loading="sharedMenuAction === 'grocery'"
          :disabled="sharedActionsDisabled"
          @tap="useSharedMenu('grocery')"
        >🛒 直接去比价买菜</button>
      </view>
      <text v-if="!sharedPreviewLoading && !sharedRecipeError && sharedRecipeIds.length" class="muted-text shared-action-note">
        {{ sharedPreview.groups.length > 1 ? '采纳会替换个人今晚菜单。比价按分享人数和每日菜品生成个人采购清单' : '采纳或比价会将分享菜品和人数应用到个人菜单' }}
      </text>
    </view>

    <template v-else>
      <view class="toolbar" aria-label="菜单选项">
        <button class="toolbar-button location-button" :loading="store.locating" @tap="sheet = 'location'">
          <text aria-hidden="true">📍</text>
          <text class="location-label">{{ locationLabel }}</text>
          <text aria-hidden="true">›</text>
        </button>
        <view class="plan-modes" aria-label="计划周期">
          <button
            v-for="option in planModes"
            :key="option.mode"
            :class="{ 'plan-mode-selected': store.mode === option.mode }"
            :aria-pressed="store.mode === option.mode"
            :loading="pendingPlanMode === option.mode"
            :disabled="marketActionBusy"
            @tap="switchPlanMode(option.mode)"
          >{{ option.label }}</button>
        </view>
        <button class="toolbar-button servings-button" aria-label="用餐人数与偏好筛选" @tap="openFilters">👥 {{ store.servings }}人</button>
      </view>

      <view class="card menu-card">
        <view class="menu-card-header">
          <view class="menu-card-heading">
            <button class="menu-trigger" @tap="openMenuSheet()">
              <text class="menu-title">🍽️ {{ menuHeading }}</text>
              <text class="muted-text" aria-hidden="true">›</text>
            </button>
            <text v-if="store.mode === 'daily' && store.activeMenu?.title" class="muted-text menu-label block">{{ store.activeMenu.title }}</text>
          </view>
          <text v-if="menuDishCount" class="muted-text menu-summary">{{ menuDishCount }}道菜 · 预估 {{ formatYuan(menuEstimatedTotal) }}</text>
        </view>

        <scroll-view v-if="store.mode === 'weekly' && store.days.length" scroll-x :show-scrollbar="false" aria-label="选择工作日">
          <view class="pill-track week-tabs">
            <button
              v-for="day in store.days"
              :key="day.day_index"
              :class="['pill', { selected: currentMeal?.day.day_index === day.day_index }]"
              :aria-pressed="currentMeal?.day.day_index === day.day_index"
              @tap="selectWeeklyDay(day.day_index)"
            >{{ day.day_label }}</button>
          </view>
        </scroll-view>

        <view v-if="!currentMeal?.day.dishes.length" class="empty-state muted-text">
          {{ menuPageLoading || store.loading ? '正在加载菜单…' : store.fridgeOnly ? '冰箱库存暂未配出合适的菜。' : '菜单是空的，可以找菜谱加菜。' }}
        </view>
        <view v-else class="dish-list">
          <view v-for="dish in currentMeal.day.dishes" :key="dish.recipe_id" class="dish-row">
            <button class="dish-body" @tap="openRecipeDetail(dish.recipe_id, dish.name, currentMeal.dayIndex)">
              <text class="dish-name block">{{ dish.name }}</text>
              <text class="muted-text block dish-summary">{{ dishSummary(dish) }}</text>
            </button>
            <button
              class="dish-swap"
              :aria-label="'换掉' + dish.name"
              :disabled="marketActionBusy"
              @tap="swapMenuDish(dish)"
            >换一道</button>
            <button
              class="dish-remove"
              :aria-label="'移除' + dish.name"
              :disabled="marketActionBusy"
              @tap="removeMenuDish(currentMeal.dayIndex, dish.recipe_id)"
            >×</button>
          </view>
        </view>

        <view class="menu-actions-primary">
          <button class="primary grocery-action" :disabled="marketActionBusy || !menuDishCount" @tap="openMenuGrocery">🛒 去比价买菜</button>
          <button class="share-action" :disabled="!menuDishCount" @tap="sheet = 'share'">📤 分享菜单</button>
          <button class="shuffle-action" :disabled="marketActionBusy" @tap="runDishAction(() => store.refreshTableVariation())">🎲 换一桌</button>
        </view>
        <view class="menu-actions-secondary">
          <button
            :disabled="!currentMeal?.day.dishes.length"
            :aria-label="`查看${cookingLabel}`"
            @tap="openCooking"
          >🧂 {{ cookingLabel }} ›</button>
          <button @tap="sheet = 'catalog'">+ 加一道菜</button>
        </view>
      </view>

      <view class="shortcut-bar">
        <button @tap="sheet = 'catalog'">🔍 找菜谱</button>
        <button @tap="openFridge">🧊 冰箱 ({{ store.fridgeItems.length }})</button>
        <button :class="{ 'shortcut-selected': homePanel === 'inspiration' }" :aria-expanded="homePanel === 'inspiration'" @tap="toggleHomePanel('inspiration')">✨ 灵感点菜</button>
        <button :class="{ 'shortcut-selected': homePanel === 'tools' }" :aria-expanded="homePanel === 'tools'" @tap="toggleHomePanel('tools')">⋯ 更多工具</button>
      </view>

      <view v-if="homePanel === 'inspiration'" class="card home-panel">
        <view class="prompt-bar">
          <input
            v-model="inspirePrompt"
            class="prompt-input"
            placeholder="今晚想吃点什么？"
            aria-label="AI 点菜"
            confirm-type="send"
            @confirm="onInspireSubmit"
          />
          <button class="primary prompt-button" :disabled="marketActionBusy" @tap="onInspireSubmit">
            {{ store.aiLoading ? '思考中…' : 'AI 点菜' }}
          </button>
        </view>
        <view class="row-wrap quick-prompts">
          <button
            v-for="scene in quickScenes"
            :key="scene.id"
            :class="['pill', { selected: store.activePresetId === scene.id }]"
            :aria-pressed="store.activePresetId === scene.id"
            :disabled="marketActionBusy"
            @tap="runDishAction(() => store.applyScenePreset(scene.id))"
          >{{ scene.label }}</button>
          <button
            v-for="prompt in aiQuickPrompts"
            :key="prompt"
            class="pill"
            :disabled="marketActionBusy"
            @tap="onQuickPrompt(prompt)"
          >{{ prompt }}</button>
        </view>
        <view v-if="store.aiChefMessage" class="chef-reply">
          <text class="block">👨‍🍳 {{ store.aiChefMessage }}</text>
          <view v-if="store.aiPlatformSummary || store.aiPreferredPlatformName" class="row-wrap chef-platform">
            <text>{{ store.aiPlatformSummary || '首选平台 · ' + store.aiPreferredPlatformName }}</text>
            <button class="pill" :disabled="marketActionBusy" @tap="openChefGrocery">🛒 去买菜比价 ›</button>
          </view>
        </view>
      </view>

      <view v-if="homePanel === 'tools'" class="card home-panel">
        <view class="row-wrap">
          <button class="pill" @tap="sheet = 'blindBox'">🎰 盲盒挑战</button>
          <button class="pill" @tap="sheet = 'noteImport'">📝 导入笔记</button>
          <button class="pill" :disabled="marketActionBusy || !currentMeal?.day.dishes.length" @tap="openBudgetOptimize(currentMeal?.dayIndex ?? 0)">💰 整桌省钱优化</button>
          <button class="pill" @tap="openFilters">⚙️ 偏好筛选</button>
          <button class="pill" @tap="openMenuSheet('saved-baskets')">🧺 菜篮模板</button>
          <button class="pill" @tap="openMenuSheet('dinner-duties')">🎲 开饭分工</button>
          <button v-if="currentMeal?.day.dishes.length" class="pill" :aria-expanded="dishToolsOpen" @tap="dishToolsOpen = !dishToolsOpen">菜品操作</button>
        </view>
        <view class="row-between tool-row">
          <text>🧊 只吃冰箱菜</text>
          <switch
            :checked="store.fridgeOnly"
            :disabled="marketActionBusy"
            color="#2F855A"
            aria-label="只吃冰箱菜"
            @change="runDishAction(() => store.toggleFridgeOnly())"
          />
        </view>
        <view v-if="dishToolsOpen && currentMeal" class="dish-tools">
          <view v-for="dish in currentMeal.day.dishes" :key="dish.recipe_id" class="tool-row">
            <text class="label block">{{ dish.name }}</text>
            <view class="row-wrap">
              <button
                v-if="mealEntries[dish.recipe_id]"
                :class="['pill', { selected: mealEntries[dish.recipe_id]?.voted_by_me }]"
                :disabled="marketActionBusy"
                @tap="runDishAction(() => store.voteDishInActiveMenu(dish.recipe_id))"
              >想吃 {{ mealEntries[dish.recipe_id]?.vote_count }}</button>
              <button class="pill" @tap="store.toggleLikeRecipe(dish.recipe_id)">
                {{ store.likedRecipeIds.includes(dish.recipe_id) ? '♥ 已喜欢' : '♡ 喜欢' }}
              </button>
              <button class="pill" :disabled="marketActionBusy" @tap="buyDish(dish.recipe_id, dish.name)">单菜比价</button>
            </view>
            <view v-if="dish.ready_to_cook" class="row-between tool-row">
              <text class="muted-text">净菜包 · {{ dish.ready_to_cook.sku_keyword }}</text>
              <switch
                :checked="dish.use_ready_to_cook"
                :disabled="marketActionBusy"
                color="#2F855A"
                aria-label="切换净菜包"
                @change="runDishAction(() => store.toggleReadyToCook(dish.recipe_id))"
              />
            </view>
          </view>
        </view>
        <WeeklyPlanOverviewCard
          v-if="weeklyOverview"
          :summary="weeklyOverview"
          :selected-day="currentMeal?.day.day_index ?? null"
          :grocery-disabled="marketActionBusy || !menuDishCount"
          @select-day="selectWeeklyDay"
          @open-grocery="openWeeklyGrocery"
        />
      </view>

      <view v-if="onboardingVisible" class="onboarding-replay">
        <OnboardingGuideCard :replay-version="onboardingReplayVersion" @dismiss="onboardingVisible = false" />
      </view>

      <view v-if="store.isOfflineMode" class="row-between offline-banner">
        <text aria-live="polite">离线菜单 · {{ store.offlineCacheTime }}</text>
        <button class="pill" :disabled="store.retryingOnlineSync" @tap="store.retryOnlineSync()">
          {{ store.retryingOnlineSync ? '同步中…' : '重试同步' }}
        </button>
      </view>

      <view class="card value-section">
        <text class="section-title">🔥 性价比精选</text>
        <scroll-view scroll-x :show-scrollbar="false" aria-label="性价比精选筛选">
          <view class="pill-track value-filters">
            <button
              v-for="filter in bestValueFilters"
              :key="filter.id"
              :class="['pill', { selected: bestValueFilter === filter.id }]"
              :aria-pressed="bestValueFilter === filter.id"
              @tap="bestValueFilter = filter.id"
            >{{ filter.label }}</button>
          </view>
        </scroll-view>
        <view v-if="bestValueCards.length">
          <view v-for="dish in bestValueCards" :key="dish.recipe_id" class="dish-row value-row">
            <button class="dish-body" @tap="openRecipeDetail(dish.recipe_id, dish.name)">
              <text class="dish-name block">{{ dish.name }}</text>
              <view class="value-meta">
                <text class="muted-text">{{ bestValuePrice(dish) }}</text>
                <text v-if="bestValueHighlight(dish)" class="value-tag">{{ bestValueHighlight(dish) }}</text>
              </view>
            </button>
            <button
              class="dish-swap value-add"
              :loading="addingRecipeId === dish.recipe_id"
              :disabled="marketActionBusy || currentMealRecipeIds.has(dish.recipe_id)"
              @tap="addBestValueDish(dish)"
            >{{ currentMealRecipeIds.has(dish.recipe_id) ? '已加' : '+ 加菜' }}</button>
          </view>
        </view>
        <view v-else class="row-between value-feedback" aria-live="polite">
          <text class="muted-text">{{ store.bestValueLoading || menuPageLoading ? '正在查找推荐…' : store.bestValueError ? '精选暂不可用' : '当前筛选暂无菜品' }}</text>
          <button v-if="store.bestValueError" class="pill" @tap="reloadBestValue">重试</button>
        </view>
      </view>
    </template>

    <ShareMenuSheet
      :open="sheet === 'share'"
      :menu-title="shareMenuTitle"
      :servings="store.servings"
      :mode="store.mode"
      :dishes="menuDishes"
      :estimated-total="shareEstimate.total"
      :cheapest-platform-name="shareEstimate.platform"
      :invite-code="store.mode === 'daily' ? store.activeMenu?.invite_code : null"
      :days="store.mode === 'weekly' ? store.days : undefined"
      :shopping-items="shareShoppingItems"
      :shopping-ready="shareShoppingReady"
      :shopping-loading="shareShoppingLoading"
      @close="closeSheet"
      @shopping-change="shareShoppingSelected = $event"
      @retry-shopping="refreshShareShopping"
    />

    <LocationPickerSheet
      :open="sheet === 'location'"
      :busy="marketActionBusy"
      @close="closeSheet"
      @updated="closeDishCompare"
    />

    <view v-if="sheet === 'menus' || sheet === 'filters'" class="sheet-layer">
      <view class="sheet-backdrop" @tap="closeSheet" @touchmove.stop.prevent />
      <view class="sheet">
        <view class="sheet-header row-between">
          <text class="section-title">{{ sheetTitles[sheet] }}</text>
          <button class="sheet-close" aria-label="关闭" :disabled="basketPending === 'apply'" @tap="closeSheet">×</button>
        </view>

        <scroll-view v-if="sheet === 'menus'" scroll-y class="sheet-scroll" :scroll-into-view="menuSheetAnchor">
          <view class="sheet-content">
            <view v-if="menuPageLoading && !store.menus.length" class="muted-text">菜单加载中…</view>
            <button
              v-for="menu in store.menus"
              :key="menu.id"
              :class="['menu-option', { selected: store.activeMenuId === menu.id && store.mode === 'daily' }]"
              :disabled="menuFormPending || store.loading || store.aiLoading || dishPending"
              @tap="store.selectMenu(menu.id)"
            >
              <text class="label">{{ menu.title }}</text>
              <view class="menu-option-summary muted-text">
                <text>{{ menuRoleLabel(menu) }} · {{ menu.member_count }} 人 ›</text>
                <text class="block">冰箱 {{ menu.fridge_item_count ?? 0 }} 样</text>
              </view>
            </button>

            <view class="row-wrap menu-actions">
              <button class="pill" :disabled="menuPageLoading || menuFormPending" @tap="toggleCreateMenu">+ 新建菜单</button>
              <button
                class="pill"
                :disabled="menuPageLoading || menuFormPending"
                @tap="menuForm = menuForm === 'join' ? null : 'join'"
              >邀请码加入</button>
              <button v-if="!menuPageLoading && !store.menus.length" class="pill" @tap="openPage()">重新加载菜单</button>
            </view>
            <view v-if="menuForm === 'create'" class="menu-form">
              <input v-model="newMenuTitle" class="field" placeholder="菜单名称" aria-label="菜单名称" :maxlength="32" />
              <view class="row-between">
                <text>用餐人数</text>
                <input v-model="newMenuServings" class="field menu-count" type="number" aria-label="用餐人数" />
              </view>
              <input v-model="newMenuNote" class="field" placeholder="菜单备注（选填）" aria-label="菜单备注" :maxlength="120" />
              <button class="primary" :loading="menuFormPending" :disabled="menuFormPending" @tap="onCreateMenu">创建菜单</button>
            </view>
            <view v-else-if="menuForm === 'join'" class="menu-form">
              <input v-model="joinCode" class="field" placeholder="邀请码" aria-label="邀请码" :maxlength="16" />
              <input v-model="joinNickname" class="field" placeholder="协同昵称（选填）" aria-label="协同昵称" />
              <button class="primary" :loading="menuFormPending" :disabled="menuFormPending" @tap="onJoinMenu">加入菜单</button>
            </view>

            <view id="dinner-duties" class="dinner-duties">
              <text class="section-title block">🎲 开饭分工抽签</text>
              <text v-if="dutyMemberNames.length > 1" class="muted-text block duty-members">参与人 · {{ dutyMemberNames.join('、') }}</text>
              <input
                v-else
                v-model="dutyParticipantInput"
                class="field duty-members"
                placeholder="用逗号或顿号分隔，如 我、饭搭子"
                aria-label="参与人，用逗号或顿号分隔"
                :maxlength="120"
                :disabled="dutyCopying"
              />
              <text v-if="dutyParticipants.length < 2" class="muted-text block duty-hint">至少填两位不同的参与人</text>
              <text v-else-if="dutyParticipants.length === 2" class="muted-text block duty-hint">两人均有分工，随机一人兼任两项</text>

              <view v-if="dutyAssignments.length" class="duty-results" aria-live="polite">
                <view v-for="{ role, name } in dutyAssignments" :key="role" class="row-between duty-result">
                  <text>{{ role }}</text>
                  <text class="label">{{ name }}</text>
                </view>
              </view>

              <view class="row-wrap duty-actions">
                <button class="pill selected" :disabled="dutyParticipants.length < 2 || dutyCopying" @tap="drawDinnerDuties">🎲 抽分工</button>
                <button
                  class="pill"
                  :disabled="!dutyAssignments.length || dutyCopying || marketActionBusy"
                  :loading="dutyCopying"
                  @tap="copyDinnerRelay"
                >📋 复制微信群开饭接龙</button>
              </view>
            </view>

            <view v-if="store.activeMenu" class="collaboration">
              <view class="row-between">
                <text class="label">{{ store.activeMenu.title }}</text>
                <button class="pill" @tap="store.refreshActiveMenu()">同步</button>
              </view>
              <text v-if="store.activeMenu.note" class="muted-text block">{{ store.activeMenu.note }}</text>
              <text class="invite-code">邀请码 {{ store.activeMenu.invite_code }}</text>
              <view class="row-wrap">
                <!-- #ifdef MP-WEIXIN -->
                <button class="pill selected" open-type="share" data-share-kind="invite">转发协同邀请</button>
                <!-- #endif -->
                <button class="pill" @tap="copyInviteCode">复制邀请码</button>
              </view>

              <text class="label group-title">成员 · {{ store.activeMenu.member_count }} 人</text>
              <view v-for="member in store.activeMenu.members" :key="member.openid" class="row-between menu-line">
                <text>{{ member.nickname }}{{ member.is_me ? '（我）' : '' }} · {{ member.role === 'owner' ? '房主' : '协作者' }}</text>
                <button
                  v-if="store.activeMenu.my_role === 'owner' && !member.is_me"
                  class="pill danger"
                  @tap="confirmMemberRemoval(member.openid, member.nickname)"
                >移除成员</button>
              </view>

              <text class="label group-title">最近协同动态</text>
              <text v-if="!store.activeMenu.activities.length" class="muted-text">暂无动态</text>
              <view v-for="activity in store.activeMenu.activities" :key="activity.id" class="row-between menu-line">
                <text>{{ activity.actor_name }}{{ activity.action }}</text>
                <text class="muted-text activity-time">{{ formatActivityTime(activity.created_at) }}</text>
              </view>

              <view class="row-wrap menu-actions">
                <template v-if="store.activeMenu.my_role === 'owner'">
                  <button class="pill" @tap="confirmMenuAction('重置后原邀请码将失效。', store.resetActiveMenuInviteCode)">重置邀请码</button>
                  <button v-if="!store.activeMenu.is_default" class="pill danger" @tap="confirmMenuRemoval('delete')">删除菜单</button>
                </template>
                <button v-else class="pill danger" @tap="confirmMenuRemoval('leave')">退出菜单</button>
              </view>
            </view>

            <view id="saved-baskets" class="saved-baskets">
              <text class="section-title block">🧺 常购省钱菜篮子</text>
              <text class="label block group-title">+ 存当前桌为常购菜篮</text>
              <view class="basket-save-form">
                <input
                  v-model="basketName"
                  class="field basket-name-input"
                  placeholder="菜篮名称"
                  aria-label="菜篮名称"
                  confirm-type="done"
                  :disabled="basketPending === 'save'"
                  @confirm="onSaveBasket"
                />
                <button
                  class="primary"
                  :loading="basketPending === 'save'"
                  :disabled="basketBusy || !store.todayDishes.length || !basketName.trim()"
                  @tap="onSaveBasket"
                >保存</button>
              </view>
              <text v-if="basketListLoading && !store.savedBaskets.length" class="muted-text block">菜篮加载中…</text>
              <button v-if="basketListError" class="pill" @tap="reloadSavedBaskets">重试加载菜篮</button>
              <view v-for="basket in store.savedBaskets" :key="basket.id" class="basket-card">
                <view class="row-between basket-card-heading">
                  <text class="label">{{ basket.name }}</text>
                  <text class="dish-tag">
                    {{ basket.is_builtin ? '官方精选' : '自定义' }}
                  </text>
                </view>
                <text class="muted-text block">{{ basket.servings }} 人 · 参考成本 ¥{{ basket.estimated_cost.toFixed(2) }}</text>
                <text class="basket-dishes block">{{ basket.dish_names.join('、') }}</text>
                <view class="row-wrap basket-actions">
                  <button class="pill" :disabled="basketBusy || !store.activeMenu" @tap="onApplyBasket(basket, false)">一键复用 ›</button>
                  <button class="pill selected" :disabled="basketBusy || !store.activeMenu" @tap="onApplyBasket(basket, true)">复用并去买菜 ›</button>
                  <button v-if="!basket.is_builtin" class="pill danger" :disabled="basketBusy" @tap="confirmBasketRemoval(basket)">删除</button>
                </view>
              </view>
            </view>
          </view>
        </scroll-view>

        <template v-else>
          <scroll-view scroll-y class="filter-scroll">
            <view class="sheet-content">
              <view class="filter-row row-between">
                <text class="label">用餐人数</text>
                <view class="servings-stepper">
                  <button :disabled="filterApplying || filters.servings <= 1" aria-label="减少一人" @tap="adjustFilterServings(-1)">−</button>
                  <text class="filter-value" aria-live="polite">{{ filters.servings }}人</text>
                  <button :disabled="filterApplying || filters.servings >= 8" aria-label="增加一人" @tap="adjustFilterServings(1)">+</button>
                </view>
              </view>
              <view class="filter-row row-between">
                <text class="label">计划周期</text>
                <view class="row-wrap">
                  <button :class="['pill', { selected: filters.mode === 'daily' }]" @tap="filters.mode = 'daily'">单日</button>
                  <button :class="['pill', { selected: filters.mode === 'weekly' }]" @tap="filters.mode = 'weekly'">工作周</button>
                </view>
              </view>
              <text class="label group-title">场景预设</text>
              <view class="row-wrap preset-options">
                <button
                  v-for="preset in store.presets"
                  :key="preset.id"
                  :class="['pill', { selected: filters.presetId === preset.id }]"
                  @tap="choosePreset(preset)"
                >{{ preset.icon }} {{ preset.name }}</button>
              </view>

              <picker :range="meatOptions" :value="Math.round(filters.meatRatio * 4)" @change="onMeatRatioChange">
                <view class="filter-row row-between">
                  <text class="label">荤素比</text>
                  <text class="filter-value">{{ Math.round(filters.meatRatio * 100) }}% 荤 ›</text>
                </view>
              </picker>
              <picker :range="difficultyOptions" :value="filters.maxCookComplexity - 1" @change="onComplexityChange">
                <view class="filter-row row-between">
                  <text class="label">最高难度</text>
                  <text class="filter-value">{{ filters.maxCookComplexity }} 星 ›</text>
                </view>
              </picker>
              <view class="budget-row">
                <view class="row-between">
                  <text class="label">单餐预算</text>
                  <text class="filter-value">¥{{ filters.budgetPerMeal }}</text>
                </view>
                <slider
                  class="budget-slider"
                  :value="filters.budgetPerMeal"
                  :min="25"
                  :max="200"
                  :step="5"
                  activeColor="#2F855A"
                  @change="onBudgetChange"
                />
              </view>
              <view class="filter-row row-between">
                <text class="label">次日带饭</text>
                <switch :checked="filters.lunchboxOnly" color="#2F855A" aria-label="次日带饭" @change="onLunchboxChange" />
              </view>
            </view>
          </scroll-view>
          <view class="sheet-footer">
            <button
              class="primary"
              :loading="filterApplying"
              :disabled="filterApplying || store.loading || store.aiLoading || dishPending"
              @tap="applyFilters"
            >{{ returningToMenu ? '返回单日菜单' : '生成菜单' }}</button>
          </view>
        </template>
      </view>
    </view>

    <RecipeCatalogSheet
      v-if="sheet === 'catalog'"
      :page-ready="pageReady"
      :menu-page-loading="menuPageLoading"
      :add-busy="dishPending"
      :close-disabled="basketPending === 'apply'"
      :format-category="catalogCategory"
      :format-source="recipeSource"
      :favorite-change="catalogFavoriteChange"
      :target-menu-label="catalogTargetMenuLabel"
      :target-recipe-ids="catalogTargetRecipeIds"
      :can-add-to-target="canAddToCatalogTarget"
      @close="closeSheet"
      @import-note="sheet = 'noteImport'"
      @add-recipe="addCatalogRecipe"
      @open-detail="(id, name) => openRecipeDetail(id, name, currentMeal?.dayIndex)"
    />
    <RecipeDetailSheet
      :open="!!recipeDetailTarget"
      :recipe-id="recipeDetailTarget?.id ?? ''"
      :recipe-name="recipeDetailTarget?.name ?? ''"
      :initial-servings="recipeDetailTarget?.servings ?? store.servings"
      :city="store.cityName"
      :menu-id="recipeDetailTarget?.shared ? null : store.activeMenuId"
      :can-add="!recipeDetailTarget?.shared && canAddToCatalogTarget"
      :in-menu="recipeDetailInMenu"
      :target-label="store.mode === 'weekly' && !recipeDetailTarget?.shared ? catalogTargetMenuLabel : '今晚菜单'"
      :add-busy="marketActionBusy"
      :compare-disabled="marketActionBusy || !!recipeDetailTarget?.shared"
      @close="closeRecipeDetail"
      @add-recipe="addCatalogRecipe"
      @open-compare="openCompareFromDetail"
      @favorite-changed="onRecipeFavoriteChanged"
    />
    <NoteImportSheet
      :open="sheet === 'noteImport'"
      :busy="marketActionBusy"
      :close-disabled="basketPending === 'apply'"
      :run-action="runDishAction"
      @close="closeSheet"
      @applied-and-buy="onImportedNoteBought"
    />
    <BlindBoxSheet
      ref="blindBoxSheet"
      :open="sheet === 'blindBox'"
      :busy="marketActionBusy"
      :close-disabled="basketPending === 'apply'"
      @close="closeSheet"
      @applied="onBlindBoxApplied(false)"
      @applied-and-buy="onBlindBoxApplied(true)"
    />
    <BudgetOptimizeSheet
      :open="sheet === 'budgetOptimize'"
      :grocery-request="budgetGroceryRequest"
      :busy="marketActionBusy"
      :applying="budgetApplying"
      @close="closeSheet"
      @apply-swaps="onApplyBudgetSwaps"
    />
    <DishCompareSheet
      :open="!!compareTarget"
      :recipe-id="compareTarget?.id ?? null"
      :recipe-name="compareTarget?.name ?? ''"
      :menu-recipe-ids="compareMenuRecipeIds"
      :can-swap-recipe="compareCanSwapRecipe"
      :swapping-recipe-id="swappingRecipeId"
      :busy="marketActionBusy"
      :run-action="runDishAction"
      @close="closeDishCompare"
      @go-grocery="openChefGrocery"
      @swap-recipe="onSwapRecipe"
    />
  </view>
</template>

<script setup lang="ts">
import { computed, nextTick, ref, shallowRef, watch } from 'vue'
import { onHide, onLoad, onShareAppMessage, onShow, onUnload } from '@dcloudio/uni-app'
// #ifdef MP-WEIXIN
import { onShareTimeline } from '@dcloudio/uni-app'
// #endif
import dayjs from 'dayjs'
import type {
  BestValueDishItem, DailyMealPlan, DietaryGoal, DishCategory, DishCostBreakdown, FavoriteRecipeItem, GroceryListRequest, GroceryListResponse, MenuDetail, MenuDishEntry,
  MealBudgetOptimizeResponse, MealBudgetSwapItem, MealPlanRequest, MealPlanResponse, MenuDishSwapRequest, MenuSummary, MenuUpdateRequest,
  OrchestratedTimelineResponse, PlanMode, PlannedDish, Recipe, RecipeDetailResponse,
  RecommendationSource, SavedBasketItem, ScenePreset, TimelineRequest,
  WeeklyBudgetSummary, WeeklyDayEstimate,
} from '@/types/api'
import BlindBoxSheet from '@/components/BlindBoxSheet.vue'
import BudgetOptimizeSheet from '@/components/BudgetOptimizeSheet.vue'
import DishCompareSheet from '@/components/DishCompareSheet.vue'
import LocationPickerSheet from '@/components/LocationPickerSheet.vue'
import NoteImportSheet from '@/components/NoteImportSheet.vue'
import OnboardingGuideCard from '@/components/OnboardingGuideCard.vue'
import RecipeCatalogSheet from '@/components/RecipeCatalogSheet.vue'
import RecipeDetailSheet from '@/components/RecipeDetailSheet.vue'
import ShareMenuSheet from '@/components/ShareMenuSheet.vue'
import WeeklyPlanOverviewCard from '@/components/WeeklyPlanOverviewCard.vue'
import { useMealStore } from '@/stores/mealStore'
import { offlineCacheKeys, writeOfflineCache } from '@/utils/offlineCache'
import { vibrateLight } from '@/utils/platform'
import { apiRequest, invalidateInflightGetRequests } from '@/utils/request'

const store = useMealStore()
const onboardingReplayEvent = 'wanfan:onboarding-replay'
const onboardingVisible = ref(false)
const onboardingReplayVersion = ref(0)
let onboardingReplayRequested = false

const sheet = ref<'menus' | 'filters' | 'catalog' | 'location' | 'blindBox' | 'budgetOptimize' | 'noteImport' | 'share' | null>(null)
const blindBoxSheet = ref<InstanceType<typeof BlindBoxSheet> | null>(null)
const sheetTitles = {
  menus: '菜单与好友协同',
  filters: '排菜筛选',
}
const menuPageLoading = ref(true)
const menuForm = ref<'create' | 'join' | null>(null)
const menuFormPending = ref(false)
const newMenuTitle = ref('')
const newMenuServings = ref('2')
const newMenuNote = ref('')
const joinCode = ref('')
const joinNickname = ref('')
const menuSheetAnchor = ref('')
const dinnerRoles = ['🛒 买菜担当', '👨‍🍳 掌勺大厨', '🫧 洗碗扫尾']
const dutyMemberNames = computed(() => {
  const names = (store.activeMenu?.members ?? []).map((member, index) => {
    const nickname = member.nickname.trim()
    return nickname && nickname !== member.openid ? nickname : member.is_me ? '我' : `饭搭子 ${index + 1}`
  })
  return names.map((name, index) =>
    names.indexOf(name) === names.lastIndexOf(name) ? name : `${name}（${index + 1}）`,
  )
})
const dutyParticipantInput = ref('')
const dutyParticipants = computed(() => dutyMemberNames.value.length > 1
  ? dutyMemberNames.value
  : [...new Set(dutyParticipantInput.value.split(/[,，、]/).map((name) => name.trim()).filter(Boolean))])
const dutyAssignments = ref<{ role: string; name: string }[]>([])
const dutyCopying = ref(false)
const dutySoloName = computed(() => dutyMemberNames.value[0] || store.myNickname.trim() || '我')

watch([() => store.activeMenuId, dutySoloName], ([, name]) => {
  dutyParticipantInput.value = `${name}、${name === '饭搭子' ? '室友' : '饭搭子'}`
  dutyAssignments.value = []
}, { immediate: true })
watch(() => JSON.stringify(dutyParticipants.value), () => {
  dutyAssignments.value = []
})

const basketName = ref('周中省钱桌')
const basketListLoading = ref(false)
const basketListError = ref(false)
const basketPending = ref<'save' | 'apply' | 'delete' | null>(null)
const inspirePrompt = ref('')
const aiQuickPrompts = ['2人¥30省钱下饭', '朴朴15分钟快手减脂', '多多提前囤明晚菜']
const homePanel = ref<'inspiration' | 'tools' | null>(null)
const dishToolsOpen = ref(false)
const dishPending = ref(false)
const addingRecipeId = ref('')
const filterApplying = ref(false)
const planModes: { mode: PlanMode; label: string }[] = [
  { mode: 'daily', label: '今晚' },
  { mode: 'weekly', label: '一周' },
]
const pendingPlanMode = ref<PlanMode | null>(null)
const selectedWeeklyDay = ref<number | null>(null)
const currentMeal = computed(() => {
  const selectedIndex = store.mode === 'weekly' ? store.days.findIndex(({ day_index }) => day_index === selectedWeeklyDay.value) : 0
  const dayIndex = Math.max(0, selectedIndex)
  const day = store.days[dayIndex]
  return day ? { day, dayIndex } : null
})
const currentMealRecipeIds = computed(() => new Set(currentMeal.value?.day.dishes.map(({ recipe_id }) => recipe_id)))
const weeklyDayLabel = computed(() => store.mode === 'weekly' ? currentMeal.value?.day.day_label : undefined)
const cookingLabel = computed(() => `${weeklyDayLabel.value ?? ''}食材与调料配比`)
const catalogTargetMenuLabel = computed(() => {
  if (store.mode === 'daily') return store.activeMenu?.title ?? ''
  return weeklyDayLabel.value ? `${weeklyDayLabel.value}菜单` : ''
})
const catalogTargetRecipeIds = computed(() => (store.mode === 'weekly'
  ? [...currentMealRecipeIds.value]
  : store.activeMenu?.dishes.map(({ recipe_id }) => recipe_id) ?? []))
const canAddToCatalogTarget = computed(() => store.mode === 'weekly' ? !!currentMeal.value : !!store.activeMenu)
const menuHeading = computed(() => store.mode === 'weekly' ? '本周菜单' : '今晚菜单')
const menuDishes = computed(() => store.mode === 'weekly' ? store.days.flatMap(({ dishes }) => dishes) : store.todayDishes)
const menuDishCount = computed(() => menuDishes.value.length)
const menuEstimatedTotal = computed(() => store.days.reduce((total, day) => total + day.total_estimated_cost, 0))
const shareMenuTitle = computed(() => store.mode === 'daily' && store.activeMenu?.title ? store.activeMenu.title : menuHeading.value)
const shareGrocery = computed(() => {
  if (store.groceryRecipe || store.groceryQuoteStale) return null
  const quote = store.mode === 'weekly' ? store.weeklyGrocery : store.grocery
  return quote?.servings === store.servings
    && sameRecipeIds(quote.dish_cost_breakdowns.map(({ recipe_id }) => recipe_id), menuDishes.value.map(({ recipe_id }) => recipe_id))
    ? quote : null
})
const shareEstimate = computed(() => {
  const quote = shareGrocery.value
  const best = quote?.platform_quotes.reduce<(typeof quote.platform_quotes)[number] | undefined>((cheapest, platform) => {
    if (platform.is_covered_in_city === false || platform.covers_full_order === false || platform.is_disabled
      || (!store.includeNextDayQuotes && platform.fulfillment_mode === 'next_day_pickup')
      || platform.estimated_checkout_basket_total <= 0) return cheapest
    return !cheapest || platform.estimated_checkout_payable_total < cheapest.estimated_checkout_payable_total ? platform : cheapest
  }, undefined)
  if (best) return { total: best.estimated_checkout_payable_total, platform: best.platform_name }
  const total = quote?.estimated_checkout_total ?? weeklyOverview.value?.estimated_week_checkout_total ?? menuEstimatedTotal.value
  return { total, platform: quote ? undefined : weeklyOverview.value?.best_platform_name }
})
const shareShoppingItems = computed(() => {
  const quote = shareShoppingReady.value ? shareGrocery.value : null
  if (!quote) return []
  return [
    ...quote.items.filter((item) => !item.in_fridge && !item.is_optional && !item.is_pantry_staple
      && item.category !== '厨房常备调料' && item.total_amount > 0)
      .map(({ name, total_amount, unit }) => ({ name, amount: total_amount, unit })),
    ...quote.ready_to_cook_items.map(({ sku_keyword }) => ({ name: sku_keyword, amount: 1, unit: '份' })),
  ]
})
const weeklyPlanKey = computed(() => JSON.stringify([
  store.activeMenuId, store.servings, store.cityName, store.districtName, store.poiName, store.effectivePriceFactor,
  store.locationCtx?.lat, store.locationCtx?.lng, store.fridgeOnly, store.readyToCookIds, store.ingredientSubstitutions,
  store.disabledPlatforms, store.preferredPlatforms, store.memberPlatforms, store.platformCoupons, store.includeNextDayQuotes,
  store.excludePantryStaples, store.pantryIngredients, store.fridgeItems.map(({ id, name, amount, unit }) => [id, name, amount, unit]),
  store.days.map(({ day_index, dishes }) => [day_index, ...dishes.map(({ recipe_id }) => recipe_id)]),
]))
const shareShoppingSelected = ref(false)
const shareShoppingActive = computed(() => sheet.value === 'share' && shareShoppingSelected.value)
const shareShoppingKey = computed(() => JSON.stringify([
  store.mode,
  store.groceryPayload(menuDishes.value.map(({ recipe_id }) => recipe_id), store.mode === 'weekly' ? store.days.length : 1),
  store.days.map(({ day_index, dishes }) => [day_index, dishes.length]),
  store.fridgeItems.map(({ id, name, amount, unit, days_left }) => [id, name, amount, unit, days_left]),
]))
const shareShoppingPending = ref(false)
const checkedShareQuote = shallowRef<{ key: string; quote: GroceryListResponse } | null>(null)
const shareShoppingLoading = computed(() => shareShoppingPending.value || store.groceryQuoteLoading)
const shareShoppingReady = computed(() => shareShoppingActive.value && !shareShoppingLoading.value
  && checkedShareQuote.value?.key === shareShoppingKey.value && checkedShareQuote.value.quote === shareGrocery.value)
let shareShoppingVersion = 0

async function refreshShareShopping(): Promise<void> {
  if (!shareShoppingActive.value || !menuDishCount.value) return
  const version = ++shareShoppingVersion
  const key = shareShoppingKey.value
  checkedShareQuote.value = null
  shareShoppingPending.value = true
  try {
    // 带上当前平替设置，要求在线核算，避免用离线清单复制旧库存。
    const refreshed = await store.refreshTimelineAndGrocery(null, { ...store.ingredientSubstitutions })
    const quote = shareGrocery.value
    if (version === shareShoppingVersion && key === shareShoppingKey.value && refreshed && quote) {
      checkedShareQuote.value = { key, quote }
    }
  } finally {
    if (version === shareShoppingVersion) shareShoppingPending.value = false
  }
}

watch([shareShoppingActive, shareShoppingKey], ([active]) => {
  if (active) void refreshShareShopping()
  else {
    ++shareShoppingVersion
    shareShoppingPending.value = false
    checkedShareQuote.value = null
  }
})
const serverWeeklyOverview = shallowRef<{ days: typeof store.days; key: string; summary: WeeklyBudgetSummary } | null>(null)

function estimateFromDay(day: DailyMealPlan): WeeklyDayEstimate {
  return {
    day_index: day.day_index,
    day_label: day.day_label,
    dish_names: day.dishes.map(({ name }) => name),
    estimated_cost: day.total_estimated_cost,
    total_minutes: Math.round(day.orchestrated_time_minutes),
  }
}

const weeklyOverview = computed(() => {
  if (store.mode !== 'weekly' || !store.days.length) return null
  const quote = store.weeklyGrocery
  const server = serverWeeklyOverview.value
  const serverMatches = server?.days === store.days && server.key === weeklyPlanKey.value
  // 生成接口的周预算使用默认平台设置，并计入次日自提。
  if (!quote && serverMatches && store.includeNextDayQuotes && !store.disabledPlatforms.length
    && !store.memberPlatforms.length && !store.preferredPlatforms.length && !Object.keys(store.platformCoupons).length
    && !Object.keys(store.ingredientSubstitutions).length && store.excludePantryStaples) return server.summary

  let breakdownIndex = 0
  const dailyEstimates = store.days.map((day) => ({
    ...estimateFromDay(day),
    estimated_cost: quote ? day.dishes.reduce((sum) => sum + quote.dish_cost_breakdowns[breakdownIndex++].usage_cost, 0)
      : day.total_estimated_cost,
  }))
  const cuisines = new Set(store.days.flatMap(({ dishes }) => dishes.map(({ cuisine }) => cuisine).filter(Boolean)))
  const comparison = quote?.takeout_comparison
  const strategy = quote?.best_buy_strategy
  const split = strategy?.recommended_mode === 'split_order' && strategy.split_legs.length > 0
  let checkoutTotal = comparison?.self_cook_cost ?? quote?.estimated_checkout_total
  let bestPlatform = strategy?.best_single_platform_name
  if (split && strategy) {
    checkoutTotal = strategy.split_total_payable
    bestPlatform = strategy.split_legs.map(({ platform_name }) => platform_name).join(' + ')
  } else if (strategy?.best_single_platform_id) {
    checkoutTotal = strategy.best_single_payable_total
  }
  if (store.includeNextDayQuotes && strategy?.next_day_platform_id && strategy.next_day_payable_total != null
    && ((!split && !strategy.best_single_platform_id) || checkoutTotal == null || strategy.next_day_payable_total < checkoutTotal)) {
    checkoutTotal = strategy.next_day_payable_total
    bestPlatform = strategy.next_day_platform_name
  }
  const savings = comparison && checkoutTotal != null ? Math.max(0, comparison.estimated_takeout_cost - checkoutTotal) : undefined
  const mealCost = checkoutTotal ?? dailyEstimates.reduce((sum, day) => sum + day.estimated_cost, 0)
  const perPersonPerMeal = mealCost / dailyEstimates.length / Math.max(1, store.servings)
  const batches = quote?.procurement_batches
  const buyNow = batches?.find(({ batch_id }) => batch_id === 'buy_now')
  const midweek = batches?.find(({ batch_id }) => batch_id === 'midweek_topup')
  const variety = (serverMatches && server.summary.cuisine_variety_label) || (cuisines.size ? `${cuisines.size} 种菜系` : '')
  return {
    cuisine_variety_label: variety,
    estimated_week_checkout_total: checkoutTotal,
    estimated_per_person_per_meal: perPersonPerMeal,
    estimated_savings_vs_takeout: savings,
    best_platform_name: bestPlatform,
    buy_now_count: batches && (buyNow?.item_names.length ?? 0),
    buy_now_total: batches && (buyNow?.estimated_checkout_total ?? 0),
    buy_now_preview: buyNow?.item_names.slice(0, 3),
    midweek_topup_count: batches && (midweek?.item_names.length ?? 0),
    midweek_topup_total: batches && (midweek?.estimated_checkout_total ?? 0),
    midweek_topup_preview: midweek?.item_names.slice(0, 3),
    daily_estimates: dailyEstimates,
    weekly_share_plan_text: [
      '【晚饭吃啥 · 工作周排班表】',
      [`${store.servings} 人份`, variety, quote?.location_summary].filter(Boolean).join(' · '),
      ...dailyEstimates.map((day) => `${day.day_label}｜${day.dish_names.join('、') || '暂无菜品'} · 食材用量预估 ¥${day.estimated_cost.toFixed(2)} · ${day.total_minutes} 分钟`),
      '',
      checkoutTotal == null ? '整周预估结算待估' : `整周预估结算 ¥${checkoutTotal.toFixed(2)}${bestPlatform ? ` · ${bestPlatform}` : ''}`,
      `人均每顿预估 ¥${perPersonPerMeal.toFixed(2)}${savings == null ? '' : ` · 比外卖预计省 ¥${savings.toFixed(2)}`}`,
      ...(batches ?? []).map(({ title, estimated_checkout_total, item_names }) => (
        `${title} · 包装预估 ¥${estimated_checkout_total.toFixed(2)}｜${item_names.join('、') || '无需采购'}`
      )),
      '金额以买菜平台实际结算为准。',
    ].join('\n'),
  }
})
const budgetDayIndex = ref(0)
const budgetApplying = ref(false)
const budgetRecipeIds = computed(() => sheet.value === 'budgetOptimize'
  ? store.days[budgetDayIndex.value]?.dishes.map(({ recipe_id }) => recipe_id) ?? []
  : [])
const budgetGroceryRequest = computed(() => store.groceryPayload(budgetRecipeIds.value))
watch([() => store.activeMenuId, () => store.mode], () => {
  if (sheet.value === 'budgetOptimize') sheet.value = null
})
const compareTarget = shallowRef<{ id: string; name: string; dayIndex: number } | null>(null)
const recipeDetailTarget = shallowRef<{ id: string; name: string; dayIndex: number; servings: number; shared?: true } | null>(null)
const catalogFavoriteChange = shallowRef<{ recipeId: string; item: FavoriteRecipeItem | null } | null>(null)
const recipeDetailInMenu = computed(() => {
  const target = recipeDetailTarget.value
  return !!target && !target.shared && catalogTargetRecipeIds.value.includes(target.id)
})
const swappingRecipeId = ref<string | null>(null)
const compareMenuRecipeIds = computed(() => [...new Set(store.mode === 'daily' && store.activeMenu
  ? store.activeMenu.dishes.map(({ recipe_id }) => recipe_id)
  : store.days.flatMap((day) => day.dishes.map(({ recipe_id }) => recipe_id)))])
const compareCanSwapRecipe = computed(() => {
  const target = compareTarget.value
  return !!target && compareMenuRecipeIds.value.includes(target.id)
    && !!store.days[target.dayIndex]?.dishes.some(({ recipe_id }) => recipe_id === target.id)
    && (store.mode !== 'daily' || !store.activeMenuId || !!store.activeMenu)
})
watch([() => store.activeMenuId, () => store.mode], () => {
  closeRecipeDetail()
  closeDishCompare()
})
const menuVisible = ref(false)
const marketActionBusy = computed(() => menuPageLoading.value || dishPending.value || filterApplying.value || store.loading || store.aiLoading || store.locating)
const basketBusy = computed(() => marketActionBusy.value || menuFormPending.value || basketListLoading.value || !!basketPending.value)
const quickScenes = [
  { id: 'best_value', label: '💰 极致省钱' },
  { id: 'quick_workday', label: '⚡ 快手晚餐' },
  { id: 'solo_quick', label: '🥢 一人食' },
  { id: 'lunchbox', label: '🍱 打工人便当' },
  { id: 'clear_fridge', label: '🧊 清冰箱' },
]
const bestValueFilters = [
  { id: 'all', label: '全部' },
  { id: 'seasonal', label: '应季' },
  { id: 'high_protein', label: '高蛋白' },
  { id: 'low_carb', label: '减脂' },
  { id: 'solo_quick', label: '快手' },
  { id: 'xiaohongshu', label: '小红书' },
  { id: 'dianping', label: '大众点评' },
  { id: 'xiachufang', label: '下厨房' },
] as const
type BestValueFilter = (typeof bestValueFilters)[number]['id']
const bestValueFilter = ref<BestValueFilter>('all')
const bestValueQuery = computed(() => {
  const filter = bestValueFilter.value
  let goal: DietaryGoal = 'all'
  let source: RecommendationSource | undefined
  if (filter === 'high_protein' || filter === 'low_carb' || filter === 'solo_quick') goal = filter
  if (filter === 'xiaohongshu' || filter === 'dianping' || filter === 'xiachufang') source = filter
  return { goal, source, seasonalOnly: filter === 'seasonal' }
})
const bestValueCards = computed(() => {
  const { goal, source, seasonalOnly } = bestValueQuery.value
  return store.bestValueDietaryGoal === goal && store.bestValueSourceFilter === (source ?? '')
    && store.bestValueSeasonalOnly === seasonalOnly ? store.bestValueDishes : []
})

const categoryFallback: Record<DishCategory, string> = {
  meat: '荤菜硬菜', mixed: '快手小炒', veg: '时令素菜', soup: '暖心汤羹', staple: '主食面饭',
}
const locationLabel = computed(() => store.locationPlace)
const mealEntries = computed<Record<string, MenuDishEntry | undefined>>(() => {
  if (store.mode !== 'daily' || !store.activeMenu) return {}
  return Object.fromEntries(store.activeMenu.dishes.map((entry) => [entry.recipe_id, entry]))
})
watch(sheet, (value) => {
  if (value === 'menus') {
    if (!menuPageLoading.value) void store.loadMenus(true)
    void reloadSavedBaskets()
  }
}, { flush: 'sync' })
watch([
  menuVisible, bestValueFilter, () => store.activeMenuId, () => store.servings, () => store.cityName,
  () => store.districtName, () => store.poiName, () => store.locationCtx?.lat, () => store.locationCtx?.lng,
  () => store.bestValueRevision,
], ([visible]) => {
  if (visible) reloadBestValue()
})

function reloadBestValue(): void {
  const { goal, source, seasonalOnly } = bestValueQuery.value
  void store.loadBestValueDishes(source, goal, seasonalOnly)
}

function bestValuePrice(dish: BestValueDishItem): string {
  if (dish.cheapest_dish_cost === 0) return '预计无需采购'
  const cost = dish.cheapest_dish_cost ?? dish.estimated_checkout_payable_total
  return [dish.cheapest_platform_name, Number.isFinite(cost) ? `约 ${formatYuan(cost)}` : '价格待估'].filter(Boolean).join(' · ')
}

function bestValueHighlight(dish: BestValueDishItem): string {
  const { goal, source, seasonalOnly } = bestValueQuery.value
  if (source) return dish.social_ratings?.find((rating) => rating.source === source)?.heat_label || '推荐度预估'
  if (seasonalOnly) return dish.seasonal_tag || '应季'
  if (goal === 'high_protein') return '高蛋白'
  if (goal === 'low_carb') return '控糖低碳'
  if (goal === 'solo_quick') return '快手'
  return dish.seasonal_tag || dish.dietary_tags?.[0] || dish.value_label || ''
}

function dishSummary(dish: PlannedDish): string {
  const fridgeMatches = dish.fridge_matched_items?.length ?? 0
  const summary = `${dish.total_time_minutes}分钟 · 预估${formatYuan(dish.estimated_dish_cost)}`
  return fridgeMatches ? `${summary} · 冰箱已有${fridgeMatches}样` : summary
}

function toggleHomePanel(panel: 'inspiration' | 'tools'): void {
  homePanel.value = homePanel.value === panel ? null : panel
  dishToolsOpen.value = false
}

function recipeSource(recipe: Pick<Recipe, 'source_label' | 'source_type'>): string {
  return recipe.source_label || (recipe.source_type === 'private' ? '私房菜谱' : '内置菜谱')
}

function catalogCategory(recipe: Pick<Recipe, 'category' | 'catalog_category' | 'ingredients'>): string {
  if (recipe.catalog_category) return recipe.catalog_category
  if ((recipe.category === 'meat' || recipe.category === 'mixed') && recipe.ingredients.some(({ category }) => category === '水产海鲜')) {
    return '水产海鲜'
  }
  return categoryFallback[recipe.category]
}

const meatOptions = ['全素', '25% 荤', '50% 荤', '75% 荤', '全荤']
const difficultyOptions = ['1 星 · 极简', '2 星 · 快手', '3 星 · 家常', '4 星 · 进阶', '5 星 · 功夫菜']
const filters = ref(readFilters())
const filterEdited = ref(false)
const returningToMenu = computed(() =>
  store.mode === 'weekly' && filters.value.mode === 'daily' && !!store.activeMenuId && !filterEdited.value,
)

function readFilters() {
  return {
    mode: store.mode,
    presetId: store.activePresetId,
    servings: store.servings,
    meatRatio: store.meatRatio,
    maxPrepComplexity: store.maxPrepComplexity,
    maxCookComplexity: store.maxCookComplexity,
    budgetPerMeal: store.budgetPerMeal,
    lunchboxOnly: store.lunchboxOnly,
    preferredFlavors: [...store.preferredFlavors],
  }
}

async function generateWeeklyPlan(settings: ReturnType<typeof readFilters>): Promise<boolean> {
  const previousMode = store.mode
  const previousDays = store.days
  const previousKey = weeklyPlanKey.value
  const { presetId, servings, meatRatio, maxPrepComplexity, maxCookComplexity, budgetPerMeal, lunchboxOnly, preferredFlavors } = settings
  const { menu_id, pantry_ingredients, city, poi_name, district, lat, lng, city_tier_factor, effective_price_factor } = store.groceryPayload([])
  const request: MealPlanRequest = {
    menu_id, pantry_ingredients, city, poi_name, district, lat, lng, city_tier_factor, effective_price_factor,
    mode: 'weekly', days: 5, servings,
    preset_id: presetId,
    meat_ratio: meatRatio,
    max_prep_complexity: maxPrepComplexity,
    max_cook_complexity: maxCookComplexity,
    budget_per_meal: budgetPerMeal,
    lunchbox_only: lunchboxOnly,
    preferred_flavors: preferredFlavors,
    dietary_goal: store.dietaryGoal === 'all' ? undefined : store.dietaryGoal,
    fridge_only: store.fridgeOnly,
    liked_recipe_ids: store.likedRecipeIds,
    excluded_ingredients: store.excludedIngredients,
    weather_temp_c: store.locationCtx?.weather_temp_c ?? null,
    variation_seed: store.variationSeed || undefined,
  }
  const samePlan = () => previousMode === store.mode && previousDays === store.days && previousKey === weeklyPlanKey.value
  let plan: MealPlanResponse
  try {
    // 首页保留概要，与现有 store 共用菜单状态和整周询价。
    plan = await apiRequest<MealPlanResponse>('/api/v1/plans/generate', 'POST', request)
    if (!samePlan()) return false
    if (plan.mode !== 'weekly' || !plan.days.length) throw new Error('暂未生成工作周菜单，请重试')
  } catch (error) {
    if (samePlan()) uni.showToast({ title: error instanceof Error ? error.message : '工作周排菜失败，请重试', icon: 'none' })
    return false
  }

  store.$patch({
    mode: 'weekly', days: plan.days, servings: plan.servings, activePresetId: presetId,
    meatRatio, maxPrepComplexity, maxCookComplexity, budgetPerMeal, lunchboxOnly, preferredFlavors,
    readyToCookIds: [], timeline: null, groceryRecipe: null,
  })
  selectedWeeklyDay.value = plan.days[0].day_index
  const summary = plan.weekly_budget_summary
  if (summary) {
    const estimatesByLabel = new Map(summary.daily_estimates.map((day) => [day.day_label, day]))
    // 预算摘要按第 1 天起编号，菜单列表使用自身的 day_index。
    const dailyEstimates = plan.days.map((day) => ({
      ...(estimatesByLabel.get(day.day_label) ?? estimateFromDay(day)),
      day_index: day.day_index,
    }))
    serverWeeklyOverview.value = {
      days: store.days, key: weeklyPlanKey.value, summary: { ...summary, daily_estimates: dailyEstimates },
    }
  } else {
    serverWeeklyOverview.value = null
  }
  writeOfflineCache(offlineCacheKeys.menu, {
    menu: store.activeMenu, menus: store.menus, mode: store.mode, days: store.days, servings: store.servings,
    activePresetId: store.activePresetId, fridgeOnly: store.fridgeOnly, readyToCookIds: store.readyToCookIds,
  })
  await store.refreshTimelineAndGrocery(null)
  return true
}

async function switchPlanMode(mode: PlanMode): Promise<void> {
  if (marketActionBusy.value || (mode === store.mode && store.days.length)) return
  pendingPlanMode.value = mode
  try {
    await runDishAction(async () => {
      if (mode === 'weekly') await generateWeeklyPlan(readFilters())
      else if (store.activeMenuId) await store.selectMenu(store.activeMenuId)
      else await store.generatePlan('daily')
    })
  } finally {
    pendingPlanMode.value = null
  }
}

function selectWeeklyDay(dayIndex: number): void {
  if (store.mode !== 'weekly' || !store.days.some(({ day_index }) => day_index === dayIndex)) return
  selectedWeeklyDay.value = dayIndex
}

function openFilters(): void {
  filters.value = readFilters()
  filterEdited.value = false
  sheet.value = 'filters'
}

function choosePreset(preset: ScenePreset): void {
  filterEdited.value = true
  Object.assign(filters.value, {
    presetId: preset.id,
    servings: preset.servings,
    meatRatio: preset.meat_ratio,
    maxPrepComplexity: preset.max_prep_complexity,
    maxCookComplexity: preset.max_cook_complexity,
    budgetPerMeal: preset.budget_per_meal,
    lunchboxOnly: preset.lunchbox_only,
    preferredFlavors: [...preset.preferred_flavors],
  })
}

type PickerChange = { detail: { value: string | number } }

function clearPreset(): void {
  filterEdited.value = true
  filters.value.presetId = null
}

function adjustFilterServings(change: number): void {
  const servings = Math.max(1, Math.min(8, filters.value.servings + change))
  if (filterApplying.value || servings === filters.value.servings) return
  filters.value.servings = servings
  clearPreset()
}

function onMeatRatioChange(event: PickerChange): void {
  filters.value.meatRatio = Number(event.detail.value) / 4
  clearPreset()
}

function onComplexityChange(event: PickerChange): void {
  filters.value.maxPrepComplexity = filters.value.maxCookComplexity = Number(event.detail.value) + 1
  clearPreset()
}

function onBudgetChange(event: PickerChange): void {
  filters.value.budgetPerMeal = Number(event.detail.value)
  clearPreset()
}

function onLunchboxChange(event: Event | { detail: { value: boolean } }): void {
  filters.value.lunchboxOnly = 'detail' in event ? event.detail.value : !filters.value.lunchboxOnly
  clearPreset()
}

async function applyFilters(): Promise<void> {
  if (marketActionBusy.value) return
  filterApplying.value = true
  const { presetId, ...settings } = filters.value
  try {
    if (settings.mode === 'weekly') {
      if (await generateWeeklyPlan(filters.value)) sheet.value = null
      return
    }
    if (settings.mode === 'daily' && store.mode === 'weekly' && store.activeMenuId) {
      const restoreOnly = returningToMenu.value
      if (!await store.selectMenu(store.activeMenuId)) return
      if (restoreOnly) {
        sheet.value = null
        return
      }
    }

    const previousDays = store.days
    const { presetId: previousPresetId, ...previousSettings } = readFilters()
    store.$patch({ ...settings, activePresetId: presetId })
    await store.generatePlan()
    if (store.days === previousDays) {
      store.$patch({ ...previousSettings, activePresetId: previousPresetId })
      return
    }
    sheet.value = null
  } finally {
    filterApplying.value = false
  }
}

function closeSheet(): void {
  if (sheet.value === 'budgetOptimize' && budgetApplying.value) return
  if (!menuFormPending.value && !filterApplying.value && basketPending.value !== 'apply') sheet.value = null
}

function openMenuSheet(anchor: '' | 'saved-baskets' | 'dinner-duties' = ''): void {
  menuSheetAnchor.value = anchor
  sheet.value = 'menus'
}

function drawDinnerDuties(): void {
  const people = [...dutyParticipants.value]
  if (people.length < 2 || dutyCopying.value) return
  for (let index = people.length - 1; index > 0; index--) {
    const other = Math.floor(Math.random() * (index + 1))
    const person = people[index]
    people[index] = people[other]
    people[other] = person
  }
  let assignees = people
  if (people.length === 2) {
    assignees = dinnerRoles.map(() => people[0])
    assignees[Math.floor(Math.random() * dinnerRoles.length)] = people[1]
  }
  dutyAssignments.value = dinnerRoles.map((role, index) => ({ role, name: assignees[index] }))
  vibrateLight()
}

async function copyDinnerRelay(): Promise<void> {
  const assignments = dutyAssignments.value
  if (!assignments.length || dutyCopying.value || marketActionBusy.value) return
  const todayDishes = store.todayDishes
  const dishIds = todayDishes.map(({ recipe_id }) => recipe_id).join(',')
  const menuId = store.activeMenuId
  const servings = store.servings
  dutyCopying.value = true
  try {
    const quote = await store.quoteTodayGrocery().catch(() => null)
    if (sheet.value !== 'menus' || menuId !== store.activeMenuId || servings !== store.servings
      || dishIds !== store.todayDishes.map(({ recipe_id }) => recipe_id).join(',')
      || assignments !== dutyAssignments.value) return

    const lines = [
      '【今晚开饭接龙 🥢】',
      `🍽 今日菜单 · ${todayDishes.map(({ name }) => name).join('、') || '待定'}`,
    ]
    const strategy = quote?.best_buy_strategy
    let tonightPayable: number | undefined
    if (strategy?.best_single_platform_id) {
      tonightPayable = strategy.best_single_payable_total
      lines.push(`🛒 今晚一站购最低 · ${strategy.best_single_platform_name} 预估结算 ${formatYuan(tonightPayable)}`)
    }
    if (strategy?.split_legs.length && (tonightPayable === undefined || strategy.recommended_mode === 'split_order')) {
      tonightPayable = strategy.split_total_payable
      const platforms = strategy.split_legs.map(({ platform_name }) => platform_name).join(' + ')
      lines.push(`🏆 今晚拆单 · ${platforms} 合计预估结算 ${formatYuan(tonightPayable)}`)
    }
    if (tonightPayable === undefined) {
      lines.push(quote && !quote.items.some(({ in_fridge }) => !in_fridge) && !quote.ready_to_cook_items.length
        ? '🧊 冰箱食材已齐 · 今晚预估结算 ¥0.00'
        : '🛒 买菜平台预估结算 · 暂无报价')
    }
    if (strategy?.next_day_platform_id && strategy.next_day_payable_total != null
      && (!strategy.best_single_platform_id || strategy.next_day_payable_total < strategy.best_single_payable_total)) {
      lines.push(`📦 次日自提 · ${strategy.next_day_platform_name} 预估结算 ${formatYuan(strategy.next_day_payable_total)}`)
    }
    const comparison = quote?.takeout_comparison
    if (comparison) {
      const savings = tonightPayable === undefined
        ? comparison.saved_vs_takeout
        : comparison.estimated_takeout_cost - tonightPayable
      lines.push(`💰 比外卖预计省 ${formatYuan(Math.max(0, savings))}`)
    } else {
      lines.push('💰 比点外卖省多少 · 待估')
    }
    lines.push('', ...assignments.map(({ role, name }) => `${role} · ${name}`), '', '🙋 跟帖报个名 · 昵称 + 到家时间 + 要不要留饭')
    uni.setClipboardData({
      data: lines.join('\n'),
      showToast: false,
      success: () => uni.showToast({ title: '开饭接龙已复制', icon: 'success' }),
      fail: () => uni.showToast({ title: '复制失败，请重试', icon: 'none' }),
    })
  } finally {
    dutyCopying.value = false
  }
}

async function reloadSavedBaskets(): Promise<void> {
  if (basketListLoading.value) return
  basketListLoading.value = true
  basketListError.value = false
  try {
    basketListError.value = !await store.loadSavedBaskets()
  } finally {
    basketListLoading.value = false
  }
}

async function onSaveBasket(): Promise<void> {
  if (basketBusy.value) return
  basketPending.value = 'save'
  try {
    if (await store.saveCurrentTableAsBasket(basketName.value)) {
      uni.showToast({ title: '已保存菜篮', icon: 'success' })
    }
  } finally {
    basketPending.value = null
  }
}

async function onApplyBasket(basket: SavedBasketItem, goToGrocery: boolean): Promise<void> {
  if (basketBusy.value) return
  basketPending.value = 'apply'
  try {
    if (!await store.applySavedBasket(basket)) return
    sheet.value = null
      if (goToGrocery) {
      uni.switchTab({
        url: '/pages/grocery/index',
        fail: () => uni.showToast({ title: '采购清单已生成，请打开买菜页', icon: 'none' }),
      })
    } else {
      uni.showToast({ title: '已复用菜篮', icon: 'success' })
    }
  } finally {
    basketPending.value = null
  }
}

function confirmBasketRemoval(basket: SavedBasketItem): void {
  if (basketBusy.value || basket.is_builtin) return
  uni.showModal({
    title: '删除菜篮',
    content: `删除「${basket.name}」？`,
    success: async ({ confirm }) => {
      if (!confirm || basketBusy.value) return
      basketPending.value = 'delete'
      try {
        if (await store.deleteSavedBasket(basket.id)) uni.showToast({ title: '已删除菜篮', icon: 'success' })
      } finally {
        basketPending.value = null
      }
    },
  })
}

function formatYuan(amount: number): string {
  return `¥${Number(amount.toFixed(2))}`
}

function onBlindBoxApplied(goToGrocery: boolean): void {
  sheet.value = null
  if (goToGrocery) {
    uni.switchTab({
      url: '/pages/grocery/index',
      fail: () => uni.showToast({ title: '采购清单已生成，请打开买菜页', icon: 'none' }),
    })
  } else {
    uni.showToast({ title: '已采用这桌', icon: 'success' })
  }
}

function openFridge(): void {
  uni.navigateTo({ url: '/pages/fridge/index' })
}

function openCooking(): void {
  const meal = currentMeal.value
  if (!meal?.day.dishes.length) return
  const query = store.mode === 'weekly' ? `?day_index=${meal.dayIndex}` : ''
  uni.navigateTo({ url: `/pages/cooking/index${query}` })
}

function menuRoleLabel(menu: MenuSummary): string {
  if (menu.my_role === 'editor') return '协作者'
  return menu.is_default ? '个人默认 · 房主' : '房主'
}

function toggleCreateMenu(): void {
  if (!newMenuTitle.value) newMenuServings.value = String(store.servings)
  menuForm.value = menuForm.value === 'create' ? null : 'create'
}

async function onCreateMenu(): Promise<void> {
  const servings = Number(newMenuServings.value)
  if (!Number.isInteger(servings) || servings < 1 || servings > 8) {
    uni.showToast({ title: '请输入 1～8 人', icon: 'none' })
    return
  }
  menuFormPending.value = true
  try {
    if (await store.createMenu(newMenuTitle.value, servings, newMenuNote.value.trim())) {
      menuForm.value = null
      newMenuTitle.value = ''
      newMenuNote.value = ''
    }
  } finally {
    menuFormPending.value = false
  }
}

async function onJoinMenu(): Promise<void> {
  menuFormPending.value = true
  try {
    const menuId = await store.joinMenuByCode(joinCode.value, joinNickname.value)
    if (menuId && store.activeMenuId === menuId) {
      menuForm.value = null
      joinCode.value = ''
      uni.showToast({ title: '已加入菜单', icon: 'none' })
    }
  } finally {
    menuFormPending.value = false
  }
}

function copyInviteCode(): void {
  const code = store.activeMenu?.invite_code
  if (code) uni.setClipboardData({ data: code })
}

function formatActivityTime(value: string): string {
  return dayjs(value).format('MM-DD HH:mm')
}

function confirmMenuAction(content: string, action: () => Promise<void>): void {
  const menuId = store.activeMenuId
  uni.showModal({
    title: '菜单管理',
    content,
    success: ({ confirm }) => {
      if (confirm && store.activeMenuId === menuId) void action()
    },
  })
}

function confirmMemberRemoval(openid: string, nickname: string): void {
  confirmMenuAction(`移除成员「${nickname}」？`, () => store.removeActiveMenuMember(openid))
}

function confirmMenuRemoval(action: 'leave' | 'delete'): void {
  const menu = store.activeMenu
  if (!menu) return
  if (action === 'delete') confirmMenuAction(`删除菜单「${menu.title}」？`, () => store.deleteMenu(menu.id))
  else confirmMenuAction(`退出菜单「${menu.title}」？`, () => store.leaveMenu(menu.id))
}

function addCatalogRecipe(recipeId: string): void {
  if (!canAddToCatalogTarget.value || catalogTargetRecipeIds.value.includes(recipeId)) return
  const target = recipeDetailTarget.value
  const name = target?.id === recipeId ? target.name : undefined
  void runDishAction(() => addMenuDish(recipeId, name))
}

async function addMenuDish(recipeId: string, name?: string): Promise<boolean> {
  if (store.mode === 'daily' && store.activeMenu) return store.addDishToActiveMenu(recipeId)
  const dayIndex = currentMeal.value?.dayIndex ?? 0
  const { days, mode, activeMenuId, servings, cityName } = store
  const day = days[dayIndex]
  if ((mode === 'daily' && activeMenuId) || day?.dishes.some(({ recipe_id }) => recipe_id === recipeId)) return false

  const knownName = name || store.recipeCatalog.find(({ id }) => id === recipeId)?.name
  const recipeName = knownName || (await apiRequest<RecipeDetailResponse>(
    `/api/v1/recipes/${encodeURIComponent(recipeId)}?servings=${servings}`,
  )).name
  const [recipe, grocery] = await loadLocalDishQuote(recipeId, recipeName)
  if (store.days !== days || store.days[dayIndex] !== day || store.mode !== mode || store.activeMenuId !== activeMenuId
    || store.servings !== servings || store.cityName !== cityName) return false
  const quote = grocery.dish_cost_breakdowns.find(({ recipe_id }) => recipe_id === recipeId)
  if (!recipe || !quote) throw new Error('菜谱或报价暂不可用')
  if (store.lunchboxOnly && !recipe.lunchbox_friendly) throw new Error('这道菜不适合便当，请选另一道')
  saveLocalDay(dayIndex, [...(day?.dishes ?? []), buildLocalDish(recipe, quote, servings)])
  await store.refreshTimelineAndGrocery(null)
  return true
}

function addBestValueDish(dish: BestValueDishItem): void {
  if (marketActionBusy.value || currentMealRecipeIds.value.has(dish.recipe_id)) return
  void runDishAction(async () => {
    addingRecipeId.value = dish.recipe_id
    try {
      if (await addMenuDish(dish.recipe_id, dish.name)) {
        vibrateLight()
        uni.showToast({ title: '已加到菜单', icon: 'success' })
      }
    } finally {
      addingRecipeId.value = ''
    }
  })
}

function removeMenuDish(dayIndex: number, recipeId: string): void {
  if (marketActionBusy.value) return
  void runDishAction(async () => {
    if (store.mode === 'daily' && store.activeMenuId) {
      if (mealEntries.value[recipeId]) await store.removeDishFromActiveMenu(recipeId)
      return
    }
    const day = store.days[dayIndex]
    if (!day?.dishes.some(({ recipe_id }) => recipe_id === recipeId)) return
    const dishes = day.dishes.filter(({ recipe_id }) => recipe_id !== recipeId)
    saveLocalDay(dayIndex, dishes)
    await store.refreshTimelineAndGrocery(null)
  })
}

function swapMenuDish(dish: PlannedDish): void {
  const meal = currentMeal.value
  if (marketActionBusy.value || !meal) return
  void runDishAction(() => store.swapDish(meal.dayIndex, dish))
}

function onImportedNoteBought(): void {
  if (sheet.value === 'noteImport') sheet.value = null
}

async function runDishAction(action: () => Promise<unknown>): Promise<void> {
  if (dishPending.value || store.loading || store.aiLoading) return
  dishPending.value = true
  try {
    await action()
  } catch (error) {
    uni.showToast({ title: error instanceof Error ? error.message : '菜单更新失败，请重试', icon: 'none' })
  } finally {
    dishPending.value = false
  }
}

function buyDish(recipeId: string, name: string): void {
  if (marketActionBusy.value) return
  void runDishAction(() => store.quickSelectBestValueAndBuy(recipeId, name, false))
}

function openRecipeDetail(recipeId: string, name: string, dayIndex?: number): void {
  const index = dayIndex ?? store.days.findIndex(({ dishes }) => dishes.some(({ recipe_id }) => recipe_id === recipeId))
  const dish = store.days[index]?.dishes.find(({ recipe_id }) => recipe_id === recipeId)
  recipeDetailTarget.value = { id: recipeId, name, dayIndex: Math.max(0, index), servings: dish?.servings ?? store.servings }
}

function closeRecipeDetail(): void {
  recipeDetailTarget.value = null
}

function onRecipeFavoriteChanged(recipeId: string, item: FavoriteRecipeItem | null): void {
  catalogFavoriteChange.value = { recipeId, item }
}

function openCompareFromDetail(recipeId: string, name: string, servings: number): void {
  const target = recipeDetailTarget.value
  if (!target || target.shared || target.id !== recipeId || marketActionBusy.value) return
  if (sheet.value === 'catalog') sheet.value = null
  closeRecipeDetail()
  openDishCompare(recipeId, name, target.dayIndex, servings)
}

function openDishCompare(recipeId: string, name: string, dayIndex = 0, servings = store.servings): void {
  store.dishCompareContext = { recipeId, servings, menuId: store.activeMenu?.id ?? null }
  compareTarget.value = { id: recipeId, name, dayIndex }
}

function closeDishCompare(): void {
  compareTarget.value = null
  store.dishCompareContext = null
}

type RecipeSwap = Pick<MealBudgetSwapItem, 'from_recipe_id' | 'to_recipe_id' | 'to_name'>

function openBudgetOptimize(dayIndex: number): void {
  if (marketActionBusy.value || !store.days[dayIndex]?.dishes.length) return
  budgetDayIndex.value = dayIndex
  sheet.value = 'budgetOptimize'
}

function sameRecipeIds(left: string[], right: string[]): boolean {
  return left.length === right.length && left.every((id, index) => id === right[index])
}

function applyRecipeSwaps(originalIds: string[], swaps: RecipeSwap[]): string[] | null {
  const ids = [...originalIds]
  for (const { from_recipe_id, to_recipe_id } of swaps) {
    const index = ids.indexOf(from_recipe_id)
    if (index < 0 || ids.includes(to_recipe_id)) return null
    ids[index] = to_recipe_id
  }
  return ids
}

function swapSharedMenuDish(menuPath: string, version: number, swap: RecipeSwap): Promise<MenuDetail> {
  const request: MenuDishSwapRequest = {
    current_recipe_id: swap.from_recipe_id,
    new_recipe_id: swap.to_recipe_id,
    lunchbox_only: store.lunchboxOnly,
    expected_version: version,
  }
  return apiRequest<MenuDetail>(`${menuPath}/dishes/swap`, 'POST', request)
}

async function onApplyBudgetSwaps(swaps: MealBudgetSwapItem[], estimate: MealBudgetOptimizeResponse): Promise<void> {
  if (marketActionBusy.value || sheet.value !== 'budgetOptimize' || !swaps.length || estimate.already_optimal) return
  const { activeMenuId: menuId, mode, servings, lunchboxOnly } = store
  const menu = mode === 'daily' ? store.activeMenu : null
  const menuPath = menu ? `/api/v1/menus/${encodeURIComponent(menu.id)}` : null
  const dayIndex = budgetDayIndex.value
  const originalIds = budgetRecipeIds.value
  const finalIds = applyRecipeSwaps(originalIds, swaps)
  if (!finalIds || estimate.servings !== servings || !sameRecipeIds(originalIds, estimate.current_recipe_ids)
    || !sameRecipeIds(finalIds, estimate.optimized_recipe_ids)
    || (mode === 'daily' && menuId && (!menu || !sameRecipeIds(originalIds, menu.dishes.map(({ recipe_id }) => recipe_id))))) {
    uni.showToast({ title: '菜单已变化，请重新计算', icon: 'none' })
    return
  }

  const sameMenu = () => menuId === store.activeMenuId && mode === store.mode
  await runDishAction(async () => {
    budgetApplying.value = true
    try {
      if (menu && menuPath) {
        if (swaps.length === 1) {
          await swapSharedMenuDish(menuPath, menu.version, swaps[0])
        } else {
          if (lunchboxOnly) {
            const recipes = await Promise.all(swaps.map(({ to_recipe_id, to_name }) => loadSwapRecipe(to_recipe_id, to_name)))
            if (recipes.some((recipe) => !recipe)) throw new Error('暂时无法获取替换菜谱，请重试')
            if (recipes.some((recipe) => !recipe?.lunchbox_friendly)) throw new Error('推荐组合含不适合便当的菜品，请调整换菜数量')
          }
          if (!sameMenu() || store.lunchboxOnly !== lunchboxOnly) return
          // 一次提交所有替换，沿用共享菜单的版本校验和事务。
          const request: MenuUpdateRequest = { recipe_ids: finalIds, expected_version: menu.version }
          await apiRequest<MenuDetail>(menuPath, 'PUT', request)
        }
        invalidateInflightGetRequests(menuPath, '/api/v1/menus')
      } else if (!await swapLocalDishes(dayIndex, swaps)) {
        if (sameMenu()) uni.showToast({ title: '菜单已变化，请重新计算', icon: 'none' })
        return
      }

      if (!sameMenu()) return
      sheet.value = null
          if (menuPath) store.groceryRecipe = null
      const refreshed = menuPath ? await store.refreshActiveMenu(true) : await store.refreshTimelineAndGrocery(null)
      if (!sameMenu()) return
      vibrateLight()
      uni.showToast({
        title: refreshed && store.grocery
          ? `已应用整桌省钱组合，预计省 ¥${estimate.estimated_savings.toFixed(2)}`
          : '已应用整桌省钱组合，报价暂未刷新',
        icon: 'none',
      })
    } catch (error) {
      if (!sameMenu()) return
      const message = error instanceof Error ? error.message : '应用省钱组合失败，请重试'
      if (menuPath && (message === '菜单已更新，请刷新后再试' || /\(409\)$/.test(message))) {
        invalidateInflightGetRequests(menuPath)
        await store.refreshActiveMenu(true)
      }
      if (sameMenu()) uni.showToast({ title: message, icon: 'none' })
    } finally {
      budgetApplying.value = false
    }
  })
}

async function onSwapRecipe({ fromRecipeId, toRecipeId, toName, estimatedSavings }: {
  fromRecipeId: string; toRecipeId: string; toName: string; estimatedSavings: number
}): Promise<void> {
  const target = compareTarget.value
  if (marketActionBusy.value || !target || target.id !== fromRecipeId || !compareCanSwapRecipe.value) return
  if (compareMenuRecipeIds.value.includes(toRecipeId)) {
    uni.showToast({ title: '这道菜已在当前菜单中', icon: 'none' })
    return
  }
  const menu = store.mode === 'daily' ? store.activeMenu : null
  const menuId = store.activeMenuId
  const mode = store.mode
  const menuPath = menu ? `/api/v1/menus/${encodeURIComponent(menu.id)}` : null
  const sameMenu = () => menuId === store.activeMenuId && mode === store.mode
  await runDishAction(async () => {
    swappingRecipeId.value = toRecipeId
    try {
      const swap: RecipeSwap = { from_recipe_id: fromRecipeId, to_recipe_id: toRecipeId, to_name: toName }
      if (menu && menuPath) {
        await swapSharedMenuDish(menuPath, menu.version, swap)
        invalidateInflightGetRequests(menuPath, '/api/v1/menus')
      } else if (!await swapLocalDishes(target.dayIndex, [swap], () => !compareMenuRecipeIds.value.includes(toRecipeId))) {
        return
      }
      if (!sameMenu()) return
      if (compareTarget.value === target) closeDishCompare()
      if (menuPath) {
        const refreshed = await store.refreshActiveMenu(true)
        if (refreshed && sameMenu() && store.groceryRecipe) await store.refreshTimelineAndGrocery(null)
      } else {
        await store.refreshTimelineAndGrocery(null)
      }
      if (!sameMenu()) return
      vibrateLight()
      uni.showToast({ title: `已换成「${toName}」，预计省 ¥${estimatedSavings.toFixed(1)}`, icon: 'none' })
    } catch (error) {
      if (!sameMenu()) return
      const message = error instanceof Error ? error.message : '替换失败，请重试'
      if (menuPath && (message === '菜单已更新，请刷新后再试' || /\(409\)$/.test(message))) {
        invalidateInflightGetRequests(menuPath)
        await store.refreshActiveMenu(true)
      }
      if (sameMenu()) uni.showToast({ title: message, icon: 'none' })
    } finally {
      swappingRecipeId.value = null
    }
  })
}

async function loadSwapRecipe(recipeId: string, recipeName: string): Promise<Recipe | undefined> {
  return store.recipeCatalog.find(({ id }) => id === recipeId)
    ?? (await apiRequest<Recipe[]>(`/api/v1/recipes?q=${encodeURIComponent(recipeName)}`)).find(({ id }) => id === recipeId)
}

function loadLocalDishQuote(recipeId: string, recipeName: string): Promise<[Recipe | undefined, GroceryListResponse]> {
  const { servings, activeMenuId: menuId } = store
  const groceryRequest: GroceryListRequest = {
    recipe_ids: [recipeId], menu_id: menuId, servings, city: store.cityName,
    district: store.districtName, poi_name: store.poiName, lat: store.locationCtx?.lat, lng: store.locationCtx?.lng,
    city_tier_factor: store.cityTierFactor, pantry_ingredients: menuId ? [] : store.pantryIngredients,
  }
  return Promise.all([
    loadSwapRecipe(recipeId, recipeName),
    apiRequest<GroceryListResponse>('/api/v1/grocery', 'POST', groceryRequest),
  ])
}

function buildLocalDish(recipe: Recipe, quote: DishCostBreakdown, servings: number): PlannedDish {
  const { id, ingredients: recipeIngredients, ...recipeDetails } = recipe
  const ingredients = recipeIngredients.map((ingredient, ingredientIndex) => {
    const line = quote.ingredients[ingredientIndex]
    if (line?.ingredient_id !== ingredient.ingredient_id) throw new Error('暂时无法获取替换菜谱的食材用量，请重试')
    return { ...ingredient, scaled_amount: line.amount, estimated_cost: line.usage_cost, in_fridge: line.in_fridge }
  })
  const coreIngredients = ingredients.filter((ingredient) => !ingredient.is_optional && !ingredient.is_pantry_staple && ingredient.scaled_amount > 0)
  const missingIngredients = coreIngredients.filter(({ in_fridge }) => !in_fridge)
  return {
    ...recipeDetails,
    recipe_id: id,
    servings,
    ingredients,
    estimated_dish_cost: quote.usage_cost,
    total_calories: Math.round(recipe.calories_per_base_serving * servings),
    total_time_minutes: Number(recipe.steps.reduce((sum, step) => sum + step.duration_minutes, 0).toFixed(1)),
    use_ready_to_cook: false,
    wok_warning: servings >= 5 && recipe.steps.some(({ phase }) => phase === 'active_fry')
      ? `当前 ${servings} 人份食材量较大，建议分两锅快炒。` : null,
    fridge_matched_items: ingredients.filter(({ in_fridge }) => in_fridge).map(({ name }) => name),
    missing_core_ingredients: missingIngredients.map(({ name }) => name),
    fridge_coverage_ratio: coreIngredients.length ? 1 - missingIngredients.length / coreIngredients.length : 0,
    recommend_reasons: [],
  }
}

function buildLocalDay(
  day: Pick<DailyMealPlan, 'day_index' | 'day_label' | 'algorithm_summary' | 'weather_context'>,
  dishes: PlannedDish[], servings: number,
): DailyMealPlan {
  const cost = dishes.reduce((sum, dish) => sum + dish.estimated_dish_cost, 0)
  const calories = dishes.reduce((sum, dish) => sum + dish.total_calories, 0)
  const minutes = dishes.reduce((sum, dish) => sum + dish.total_time_minutes, 0)
  return {
    ...day,
    dishes,
    total_estimated_cost: Number(cost.toFixed(2)), cost_per_person: Number((cost / servings).toFixed(2)),
    total_calories: calories, calories_per_person: Math.round(calories / servings),
    serial_time_minutes: minutes, orchestrated_time_minutes: minutes,
    fridge_hits: [...new Set(dishes.flatMap(({ fridge_matched_items }) => fridge_matched_items))],
  }
}

function saveLocalDay(dayIndex: number, dishes: PlannedDish[]): void {
  const { servings, mode } = store
  const days = [...store.days]
  const day = days[dayIndex] ?? { day_index: dayIndex, day_label: '今日菜单', algorithm_summary: '', weather_context: null }
  days[dayIndex] = buildLocalDay(day, dishes, servings)
  store.days = days
  const remainingIds = new Set(days.flatMap((day) => day.dishes.map(({ recipe_id }) => recipe_id)))
  store.readyToCookIds = store.readyToCookIds.filter((id) => remainingIds.has(id))
  writeOfflineCache(offlineCacheKeys.menu, {
    menu: store.activeMenu, menus: store.menus, mode, days, servings,
    activePresetId: store.activePresetId, fridgeOnly: store.fridgeOnly, readyToCookIds: store.readyToCookIds,
  })
}

async function swapLocalDishes(dayIndex: number, swaps: RecipeSwap[], canCommit = () => true): Promise<boolean> {
  const { servings, mode, activeMenuId: menuId, lunchboxOnly } = store
  const day = store.days[dayIndex]
  if (!day) return false
  const originalIds = day.dishes.map(({ recipe_id }) => recipe_id)
  const recipeIds = applyRecipeSwaps(originalIds, swaps)
  if (!recipeIds) return false
  const timelineRequest: TimelineRequest & { menu_id: string | null } = {
    recipe_ids: recipeIds, menu_id: menuId, servings, ready_to_cook_recipe_ids: store.readyToCookIds,
  }
  const [replacements, timeline] = await Promise.all([
    Promise.all(swaps.map(async ({ to_recipe_id, to_name }) => {
      const [recipe, grocery] = await loadLocalDishQuote(to_recipe_id, to_name)
      const quote = grocery.dish_cost_breakdowns.find(({ recipe_id }) => recipe_id === to_recipe_id)
      if (!recipe || !quote) throw new Error('暂时无法获取替换菜谱，请重试')
      if (lunchboxOnly && !recipe.lunchbox_friendly) throw new Error('这道菜不适合便当，请选另一道')
      return buildLocalDish(recipe, quote, servings)
    })),
    dayIndex === 0 ? null : apiRequest<OrchestratedTimelineResponse>('/api/v1/timeline', 'POST', timelineRequest),
  ])
  if (store.mode !== mode || store.activeMenuId !== menuId || store.servings !== servings || store.days[dayIndex] !== day
    || store.lunchboxOnly !== lunchboxOnly || !sameRecipeIds(originalIds, day.dishes.map(({ recipe_id }) => recipe_id)) || !canCommit()) return false

  const replacementsById = new Map(replacements.map((dish) => [dish.recipe_id, dish]))
  const dishes = recipeIds.map((id, index) => replacementsById.get(id) ?? day.dishes[index])
  const totalCost = Number(dishes.reduce((sum, dish) => sum + dish.estimated_dish_cost, 0).toFixed(2))
  const totalCalories = dishes.reduce((sum, dish) => sum + dish.total_calories, 0)
  store.days[dayIndex] = {
    ...day,
    dishes,
    total_estimated_cost: totalCost,
    cost_per_person: Number((totalCost / servings).toFixed(2)),
    total_calories: totalCalories,
    calories_per_person: Math.round(totalCalories / servings),
    fridge_hits: [...new Set(dishes.flatMap(({ fridge_matched_items }) => fridge_matched_items))],
    serial_time_minutes: timeline?.serial_total_minutes ?? day.serial_time_minutes,
    orchestrated_time_minutes: timeline?.orchestrated_total_minutes ?? day.orchestrated_time_minutes,
  }
  const removedIds = new Set(swaps.map(({ from_recipe_id }) => from_recipe_id))
  const remainingIds = new Set(store.days.flatMap((entry) => entry.dishes.map(({ recipe_id }) => recipe_id)))
  store.readyToCookIds = store.readyToCookIds.filter((id) => !removedIds.has(id) || remainingIds.has(id))
  writeOfflineCache(offlineCacheKeys.menu, {
    menu: store.activeMenu, menus: store.menus, mode, days: store.days, servings,
    activePresetId: store.activePresetId, fridgeOnly: store.fridgeOnly, readyToCookIds: store.readyToCookIds,
  })
  return true
}

function onInspireSubmit(): void {
  if (!marketActionBusy.value) void store.inspireByPrompt(inspirePrompt.value)
}

function onQuickPrompt(prompt: string): void {
  inspirePrompt.value = prompt
  onInspireSubmit()
}

function openChefGrocery(): void {
  if (marketActionBusy.value) return
  void runDishAction(async () => {
    if ((store.groceryRecipe || !store.grocery) && !await store.setGroceryRecipe(null)) return
    store.includeNextDayQuotes = true
    await switchToGroceryTab()
  })
}

function openWeeklyGrocery(): void {
  if (marketActionBusy.value || store.mode !== 'weekly' || !menuDishCount.value) return
  void runDishAction(async () => {
    if (!store.weeklyGrocery && !await store.setGroceryRecipe(null)) return
    if (store.mode === 'weekly') await switchToGroceryTab()
  })
}

function switchToGroceryTab(): Promise<boolean> {
  return new Promise((resolve) => uni.switchTab({
    url: '/pages/grocery/index',
    success: () => resolve(true),
    fail: () => {
      uni.showToast({ title: '请从底部打开买菜页', icon: 'none' })
      resolve(false)
    },
  }))
}

function openMenuGrocery(): void {
  if (marketActionBusy.value || !menuDishCount.value) return
  if (store.mode === 'weekly') {
    openWeeklyGrocery()
    return
  }
  void runDishAction(async () => {
    if (store.groceryRecipe && !await store.setGroceryRecipe(null)) return
    await switchToGroceryTab()
  })
}

type SharedMenu = { groups: string[][]; servings: number }
type SharedMenuAction = 'adopt' | 'grocery'
const weekdays = ['周一', '周二', '周三', '周四', '周五']
const sharedPreview = shallowRef<SharedMenu | null>(null)
const sharedPreviewLoading = ref(false)
const sharedRecipes = shallowRef<Record<string, RecipeDetailResponse>>({})
const sharedMenuAction = ref<SharedMenuAction | null>(null)
const sharedRecipeIds = computed(() => sharedPreview.value?.groups.flat() ?? [])
const sharedRecipeError = computed(() => !sharedPreviewLoading.value
  && sharedRecipeIds.value.some((id) => sharedRecipes.value[id]?.recipe_id !== id))
const sharedActionsDisabled = computed(() => sharedPreviewLoading.value || marketActionBusy.value
  || sharedRecipeError.value || !sharedRecipeIds.value.length)
let sharedPreviewVersion = 0

function parseSharedMenu(options?: Record<string, unknown>): SharedMenu | null {
  const raw = options?.share_recipes
  if (typeof raw !== 'string' || raw.length > 6000) return null
  let recipeIds: string[]
  try {
    recipeIds = decodeURIComponent(raw).split(',')
  } catch {
    return null
  }
  if (recipeIds.length > 40 || !recipeIds.every((id) => /^[a-z0-9_-]{1,80}$/i.test(id))) return null

  const count = Number(options?.servings)
  const servings = Number.isInteger(count) && count >= 1 && count <= 8 ? count : 2
  const daySizes = options?.share_days
  if (typeof daySizes !== 'string' || !/^\d{1,2}(?:,\d{1,2}){1,4}$/.test(daySizes)) {
    return { groups: [[...new Set(recipeIds)]], servings }
  }
  const sizes = daySizes.split(',').map(Number)
  if (sizes.reduce((total, size) => total + size, 0) !== recipeIds.length) return null
  let offset = 0
  const groups = sizes.map((size) => {
    const ids = recipeIds.slice(offset, offset + size)
    offset += size
    return ids
  })
  return { groups, servings }
}

async function loadSharedPreview(preview: SharedMenu): Promise<void> {
  const version = ++sharedPreviewVersion
  sharedPreview.value = preview
  sharedPreviewLoading.value = true
  const recipes = Object.create(null) as Record<string, RecipeDetailResponse>
  const ids = [...new Set(preview.groups.flat())]
  const city = encodeURIComponent(store.cityName)
  for (let start = 0; start < ids.length; start += 6) {
    const batch = ids.slice(start, start + 6)
    const results = await Promise.allSettled(batch.map((id) => apiRequest<RecipeDetailResponse>(
      `/api/v1/recipes/${encodeURIComponent(id)}?servings=${preview.servings}&city=${city}`,
    )))
    if (version !== sharedPreviewVersion) return
    results.forEach((result, index) => {
      if (result.status === 'fulfilled' && result.value?.recipe_id === batch[index]) recipes[batch[index]] = result.value
    })
  }
  sharedRecipes.value = recipes
  sharedPreviewLoading.value = false
}

function closeSharedPreview(): void {
  ++sharedPreviewVersion
  sharedPreview.value = null
  sharedRecipes.value = {}
  sharedPreviewLoading.value = false
  closeRecipeDetail()
}

function openSharedRecipe(recipe: RecipeDetailResponse): void {
  recipeDetailTarget.value = {
    id: recipe.recipe_id, name: recipe.name, dayIndex: 0, servings: recipe.servings, shared: true,
  }
}

function isPersonalMenu(menu: MenuSummary | null): boolean {
  return !!menu && menu.my_role === 'owner' && menu.member_count <= 1
}

async function selectPersonalMenu(servings: number, isCurrent: () => boolean): Promise<MenuDetail | null> {
  const current = store.activeMenu
  if (isPersonalMenu(current)) return current

  const findPersonalMenu = () => store.menus.find((menu) => menu.is_default && isPersonalMenu(menu))
    ?? store.menus.find(isPersonalMenu)
  let menu = findPersonalMenu()
  if (!menu) {
    if (!await store.loadMenus(true)) throw new Error('个人菜单暂不可用，请重试')
    menu = findPersonalMenu()
  }
  if (!isCurrent()) return null

  const selected = menu ? await store.selectMenu(menu.id) : await store.createMenu('我的菜单', servings)
  if (!isCurrent()) return null
  const personal = store.activeMenu
  if (!selected || !personal || !isPersonalMenu(personal) || (menu && personal.id !== menu.id)
    || personal.id !== store.activeMenuId) throw new Error('个人菜单暂不可用，请重试')
  return personal
}

function sharedPlanDish(recipe: RecipeDetailResponse): PlannedDish {
  const ingredients = recipe.scaled_ingredients.map((ingredient) => ({ ...ingredient, in_fridge: false }))
  return {
    ...recipe,
    category: recipe.category as DishCategory,
    source_type: recipe.source_type === 'private' ? 'private' : 'oss',
    prep_complexity: 1,
    cook_complexity: Math.max(1, ['极简', '快手', '家常', '进阶', '功夫菜'].indexOf(recipe.difficulty_label) + 1),
    total_calories: Math.round(recipe.calories_per_serving * recipe.servings),
    total_time_minutes: recipe.total_minutes,
    use_ready_to_cook: false, ready_to_cook: null, wok_warning: recipe.wok_warning ?? null, family_tip: null,
    ingredients, fridge_matched_items: [], fridge_coverage_ratio: 0,
    missing_core_ingredients: ingredients.filter(({ is_optional, is_pantry_staple, scaled_amount }) => (
      !is_optional && !is_pantry_staple && scaled_amount > 0
    )).map(({ name }) => name),
    source_url: null, recommend_reasons: [],
  }
}

async function quoteSharedWeek(preview: SharedMenu, menuId: string): Promise<void> {
  const { mode, days, servings, activePresetId, fridgeOnly, readyToCookIds, timeline, groceryRecipe } = store
  const plan = preview.groups.map((group, dayIndex) => buildLocalDay({
    day_index: dayIndex, day_label: weekdays[dayIndex], algorithm_summary: '', weather_context: null,
  }, group.map((id) => sharedPlanDish(sharedRecipes.value[id])), preview.servings))
  store.$patch({
    mode: 'weekly', days: plan, servings: preview.servings, activePresetId: null,
    fridgeOnly: false, readyToCookIds: [], timeline: null, groceryRecipe: null,
  })
  const sharedDays = store.days
  // 由整周报价按每天的菜品顺序发送 recipe_ids 和 recipe_days，保留重复菜品的日期。
  const refreshed = await store.refreshTimelineAndGrocery(null)
  if (store.activeMenuId !== menuId || store.days !== sharedDays) throw new Error('菜单刚有更新，请重试')
  if (refreshed && store.weeklyGrocery && isPersonalMenu(store.activeMenu)) {
    selectedWeeklyDay.value = store.days[0].day_index
    return
  }
  store.$patch({ mode, days, servings, activePresetId, fridgeOnly, readyToCookIds, timeline, groceryRecipe })
  await store.refreshTimelineAndGrocery(groceryRecipe)
  throw new Error('好友周菜单比价暂不可用，请重试')
}

async function useSharedMenu(action: SharedMenuAction): Promise<void> {
  const preview = sharedPreview.value
  if (!preview || sharedActionsDisabled.value) return
  const isCurrent = () => sharedPreview.value === preview && menuVisible.value

  await runDishAction(async () => {
    sharedMenuAction.value = action
    try {
      const menu = await selectPersonalMenu(preview.servings, isCurrent)
      if (!menu || !isCurrent()) return
      if (store.activeMenuId !== menu.id || !isPersonalMenu(store.activeMenu)) throw new Error('个人菜单暂不可用，请重试')

      if (action === 'grocery' && preview.groups.length > 1) {
        await quoteSharedWeek(preview, menu.id)
        if (isCurrent() && await switchToGroceryTab()) closeSharedPreview()
        return
      }

      const recipeIds = [...new Set(preview.groups.flat())]
      const menuPath = `/api/v1/menus/${encodeURIComponent(menu.id)}`
      const alreadyApplied = menu.servings === preview.servings
        && sameRecipeIds(menu.dishes.map(({ recipe_id }) => recipe_id), recipeIds)
      if (!alreadyApplied) {
        const payload: MenuUpdateRequest = { recipe_ids: recipeIds, servings: preview.servings, expected_version: menu.version }
        try {
          await apiRequest<MenuDetail>(menuPath, 'PUT', payload)
        } catch (error) {
          if (error instanceof Error && (error.message === '菜单已更新，请刷新后再试' || /\(409\)$/.test(error.message))) {
            invalidateInflightGetRequests(menuPath, '/api/v1/menus')
            if (store.activeMenuId === menu.id) await store.refreshActiveMenu(true)
          }
          throw error
        }
        invalidateInflightGetRequests(menuPath, '/api/v1/menus')
      }

      if (store.activeMenuId !== menu.id) return
      store.fridgeOnly = false
      store.readyToCookIds = []
      store.groceryRecipe = null
      if (!await store.selectMenu(menu.id)) throw new Error('菜单同步失败，请重试')
      if (store.servings !== preview.servings || !sameRecipeIds(store.todayDishes.map(({ recipe_id }) => recipe_id), recipeIds)) {
        throw new Error('菜单刚有更新，请重试')
      }
      if (!isCurrent()) return

      if (action === 'grocery') {
        if (!isPersonalMenu(store.activeMenu) || !shareGrocery.value) {
          throw new Error('菜单已应用，比价暂不可用，请重试')
        }
        if (!await switchToGroceryTab()) return
      }
      closeSharedPreview()
      if (action === 'adopt') uni.showToast({ title: '已采纳好友菜单', icon: 'none' })
    } finally {
      sharedMenuAction.value = null
    }
  })
}

async function openPage(options?: Record<string, unknown>): Promise<void> {
  const preview = parseSharedMenu(options)
  const invite = options?.invite || options?.invite_code
  if (preview) {
    sharedPreview.value = preview
    sharedPreviewLoading.value = true
  }
  menuPageLoading.value = true
  try {
    await store.bootstrap()
    if (typeof invite === 'string' && invite.trim()) {
      const menuId = await store.joinMenuByCode(invite)
      if (menuId && store.activeMenuId === menuId) {
        if (!preview) openMenuSheet()
        uni.showToast({ title: '已加入好友菜单', icon: 'none' })
      }
    }
    if (preview && sharedPreview.value === preview) void loadSharedPreview(preview)
    else if (!preview && options?.share_recipes) uni.showToast({ title: '好友菜单链接无效', icon: 'none' })
  } finally {
    menuPageLoading.value = false
  }
}

function requestOnboardingReplay(): void {
  onboardingReplayRequested = true
}

let pageReady: Promise<void> | undefined
onLoad((options) => {
  uni.$on(onboardingReplayEvent, requestOnboardingReplay)
  pageReady = openPage(options)
  // #ifdef MP-WEIXIN
  uni.showShareMenu({ menus: ['shareAppMessage', 'shareTimeline'] })
  // #endif
})

onShow(async () => {
  if (onboardingReplayRequested) {
    onboardingReplayRequested = false
    onboardingReplayVersion.value += 1
    onboardingVisible.value = true
    void nextTick(() => uni.pageScrollTo({ selector: '.onboarding-replay', duration: 200 }))
  }
  menuVisible.value = true
  if (pageReady) {
    await pageReady
    pageReady = undefined
    return
  }
  await store.refreshActiveMenu(true)
})

onHide(() => {
  menuVisible.value = false
  closeRecipeDetail()
  if (sheet.value === 'blindBox' && blindBoxSheet.value) {
    blindBoxSheet.value.requestClose()
  } else {
    closeSheet()
  }
  closeDishCompare()
})

onUnload(() => {
  ++sharedPreviewVersion
  uni.$off(onboardingReplayEvent, requestOnboardingReplay)
})

function menuShareContent(invite = false): { title: string; query: string } {
  const menu = store.activeMenu
  if (invite && menu?.invite_code) {
    return { title: `一起点菜｜${menu.title}`, query: `invite=${encodeURIComponent(menu.invite_code)}` }
  }
  const dishes = menuDishes.value
  if (!dishes.length) return { title: '晚饭吃啥', query: '' }

  const names = dishes.slice(0, 2).map(({ name }) => name).join('、')
  const count = dishes.length > 2 ? `等${dishes.length}道菜` : ''
  const time = store.mode === 'weekly' ? '本周吃' : '今晚吃'
  const title = `${time}${names}${count}（${store.servings}人份·预估${formatYuan(shareEstimate.value.total)}）`
  const recipeIds = dishes.map(({ recipe_id }) => encodeURIComponent(recipe_id)).join(',')
  const days = store.mode === 'weekly' && store.days.length > 1 ? `&share_days=${store.days.map(({ dishes }) => dishes.length).join(',')}` : ''
  return { title, query: `share_recipes=${recipeIds}&servings=${store.servings}${days}` }
}

onShareAppMessage(({ target }) => {
  const { title, query } = menuShareContent(target?.dataset?.shareKind === 'invite')
  return { title, path: `/pages/index/index${query ? `?${query}` : ''}` }
})

// #ifdef MP-WEIXIN
onShareTimeline(() => menuShareContent())
// #endif
</script>

<style scoped>
.menu-page {
  padding: 20rpx 24rpx calc(28rpx + env(safe-area-inset-bottom));
}
.menu-page button {
  margin: 0;
  line-height: inherit;
}
.menu-page button::after {
  border: 0;
}
.menu-page button[disabled] {
  opacity: 0.55;
}
.block {
  display: block;
}
.toolbar,
.plan-modes,
.toolbar-button,
.menu-card-header,
.menu-trigger,
.dish-row,
.menu-actions-primary,
.menu-actions-secondary,
.shortcut-bar,
.prompt-bar {
  display: flex;
  align-items: center;
}
.toolbar {
  gap: 12rpx;
  margin-bottom: 18rpx;
}
.toolbar-button {
  justify-content: center;
  gap: 5rpx;
  min-height: 64rpx;
  padding: 0 12rpx;
  border-radius: 14rpx;
  background: transparent;
  color: #475569;
  font-size: 24rpx;
  white-space: nowrap;
}
.location-button {
  flex: 1;
  justify-content: flex-start;
  min-width: 0;
  padding-left: 0;
}
.location-label,
.menu-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.servings-button {
  flex: 1;
  justify-content: flex-end;
  padding-right: 0;
}
.plan-modes {
  flex-shrink: 0;
  gap: 4rpx;
  padding: 5rpx;
  border-radius: 999rpx;
  background: #e9efeb;
}
.plan-modes button {
  min-width: 84rpx;
  padding: 9rpx 16rpx;
  border-radius: 999rpx;
  background: transparent;
  color: #64748b;
  font-size: 24rpx;
}
.plan-modes .plan-mode-selected {
  background: #fff;
  color: #226449;
  font-weight: 650;
}
.menu-card,
.value-section,
.home-panel {
  padding: 22rpx;
  margin-bottom: 18rpx;
}
.menu-card-header {
  justify-content: space-between;
  gap: 12rpx;
}
.menu-card-heading {
  min-width: 0;
}
.menu-trigger {
  gap: 10rpx;
  padding: 0;
  background: none;
  text-align: left;
}
.menu-title {
  color: #1e293b;
  font-size: 35rpx;
  font-weight: 700;
}
.menu-label {
  margin-top: 2rpx;
}
.menu-summary {
  flex-shrink: 0;
}
.pill-track {
  display: inline-flex;
  align-items: center;
  gap: 12rpx;
  white-space: nowrap;
}
.week-tabs {
  margin-top: 14rpx;
}
.pill,
.primary,
.dish-swap,
.dish-remove,
.share-action,
.shuffle-action {
  border-radius: 14rpx;
  padding: 12rpx 16rpx;
  background: #f2f5f3;
  color: #334155;
  font-size: 25rpx;
  font-weight: 600;
}
.pill.selected,
.dish-swap,
.share-action {
  background: #eaf5ee;
  color: #226449;
}
.primary {
  background: #2f855a;
  color: #fff;
}
.danger {
  color: #b34335;
}
.empty-state {
  padding: 34rpx 0;
}
.dish-list {
  margin-top: 12rpx;
}
.dish-row {
  gap: 8rpx;
  min-height: 86rpx;
  border-bottom: 1rpx solid #e6ece8;
}
.dish-list .dish-row:last-child,
.value-row:last-child {
  border-bottom: 0;
}
.dish-body {
  flex: 1;
  min-width: 0;
  padding: 12rpx 2rpx 12rpx 0;
  background: transparent;
  text-align: left;
}
.dish-name {
  color: #1e293b;
  font-size: 29rpx;
  font-weight: 650;
  overflow-wrap: break-word;
}
.dish-summary {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.dish-swap,
.dish-remove {
  flex-shrink: 0;
  padding: 10rpx 14rpx;
  font-size: 24rpx;
  white-space: nowrap;
}
.dish-remove {
  min-width: 52rpx;
  padding: 0;
  background: transparent;
  color: #64748b;
  font-size: 36rpx;
}
.menu-actions-primary {
  align-items: stretch;
  gap: 10rpx;
  margin-top: 18rpx;
}
.menu-actions-primary button {
  flex: 1;
  min-width: 0;
  padding: 15rpx 4rpx;
  font-size: 25rpx;
  white-space: nowrap;
}
.menu-actions-primary .grocery-action {
  flex: 1.25;
}
.menu-actions-primary .shuffle-action {
  flex: 0.8;
}
.menu-actions-secondary {
  justify-content: space-between;
  gap: 12rpx;
  margin-top: 10rpx;
}
.menu-actions-secondary button {
  padding: 12rpx 0 0;
  background: transparent;
  color: #226449;
  font-size: 25rpx;
  white-space: nowrap;
}
.shortcut-bar {
  gap: 4rpx;
  padding: 4rpx;
  margin-bottom: 18rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 18rpx;
  background: #fff;
}
.shortcut-bar button {
  flex: 1;
  min-width: 0;
  min-height: 64rpx;
  padding: 8rpx 0;
  background: transparent;
  color: #475569;
  font-size: 24rpx;
  white-space: nowrap;
}
.shortcut-bar .shortcut-selected {
  border-radius: 12rpx;
  background: #eaf5ee;
  color: #226449;
}
.prompt-bar {
  gap: 10rpx;
}
.prompt-input {
  flex: 1;
  min-width: 0;
  height: 64rpx;
  padding: 0 16rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 14rpx;
  background: #f5f7f6;
  font-size: 27rpx;
}
.prompt-button {
  white-space: nowrap;
}
.quick-prompts,
.chef-reply,
.chef-platform,
.tool-row,
.dish-tools {
  margin-top: 14rpx;
}
.chef-reply,
.dish-tools {
  padding: 12rpx;
  border-radius: 14rpx;
  background: #f5f7f6;
  color: #475569;
  font-size: 25rpx;
}
.dish-tools .row-wrap {
  margin-top: 6rpx;
}
.tool-row {
  font-size: 25rpx;
}
.tool-row switch,
.filter-row switch {
  transform: scale(0.85);
  transform-origin: right center;
}
.value-filters {
  margin: 14rpx 0 8rpx;
}
.value-filters .pill {
  padding: 9rpx 16rpx;
}
.value-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4rpx 10rpx;
}
.value-tag,
.dish-tag {
  padding: 2rpx 8rpx;
  border-radius: 6rpx;
  background: #edf5ef;
  color: #226449;
  font-size: 21rpx;
}
.value-feedback,
.shared-feedback {
  gap: 12rpx;
  padding-top: 12rpx;
}
.shared-day {
  margin-top: 16rpx;
  color: #64748b;
  font-weight: 600;
}
.shared-dish {
  justify-content: space-between;
  width: 100%;
  padding: 10rpx 0;
  border-radius: 0;
  background: transparent;
  text-align: left;
}
.shared-actions {
  display: grid;
  gap: 10rpx;
  margin-top: 18rpx;
}
.shared-actions button {
  width: 100%;
  padding: 16rpx 12rpx;
}
.shared-action-note {
  display: block;
  margin-top: 8rpx;
  text-align: center;
}
.offline-banner {
  gap: 12rpx;
  margin-bottom: 18rpx;
  padding: 10rpx 14rpx;
  border-radius: 14rpx;
  background: #eaf5ee;
  color: #475569;
  font-size: 24rpx;
}
.offline-banner button {
  flex-shrink: 0;
}
.label {
  font-weight: 650;
  color: #1e293b;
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
  background: rgba(30, 41, 59, 0.32);
}
.sheet {
  position: absolute;
  z-index: 11;
  right: 0;
  bottom: 0;
  left: 0;
  background: #fff;
  border-radius: 32rpx 32rpx 0 0;
  padding-bottom: 28rpx;
  padding-bottom: calc(28rpx + env(safe-area-inset-bottom));
}
.sheet-header,
.sheet-footer {
  padding: 16rpx 24rpx;
}
.sheet-header {
  border-bottom: 1rpx solid #e6ece8;
}
.sheet-close {
  width: 62rpx;
  height: 62rpx;
  border-radius: 50%;
  padding: 0;
  background: #f2f5f3;
  color: #64748b;
  font-size: 38rpx;
  display: grid;
  place-items: center;
}
.sheet-scroll {
  height: 67vh;
}
.filter-scroll {
  height: 52vh;
}
.sheet-content {
  padding: 12rpx 24rpx 26rpx;
}
.sheet-footer {
  border-top: 1rpx solid #e6ece8;
}
.sheet-footer button {
  width: 100%;
  padding: 18rpx;
  font-size: 27rpx;
}
.menu-option,
.menu-line,
.filter-row {
  gap: 12rpx;
  padding: 14rpx 0;
  border-bottom: 1rpx solid #e6ece8;
  font-size: 25rpx;
}
.menu-option {
  display: flex;
  justify-content: space-between;
  align-items: center;
  width: 100%;
  text-align: left;
  background: transparent;
  color: #1e293b;
}
.menu-option.selected {
  color: #226449;
}
.menu-option-summary {
  flex-shrink: 0;
  text-align: right;
}
.menu-option .label,
.menu-line text:first-child {
  overflow-wrap: break-word;
  min-width: 0;
}
.menu-line button,
.activity-time {
  flex-shrink: 0;
}
.menu-actions,
.menu-form,
.collaboration,
.group-title {
  margin-top: 16rpx;
}
.group-title,
.invite-code {
  display: block;
}
.invite-code {
  margin: 8rpx 0 12rpx;
  font-weight: 600;
  letter-spacing: 2rpx;
}
.menu-form {
  display: flex;
  flex-direction: column;
  gap: 12rpx;
}
.dinner-duties {
  margin-top: 20rpx;
  padding: 18rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 18rpx;
  background: #f5f7f6;
}
.duty-members,
.duty-hint,
.duty-results,
.duty-actions {
  margin-top: 10rpx;
}
.duty-result {
  gap: 12rpx;
  padding: 10rpx 0;
  border-bottom: 1rpx solid #e6ece8;
  font-size: 25rpx;
}
.duty-result .label {
  min-width: 0;
  overflow-wrap: anywhere;
  text-align: right;
}
.duty-actions {
  gap: 8rpx;
}
.field {
  padding: 14rpx 18rpx;
  height: 42rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 14rpx;
  background: #fff;
  font-size: 26rpx;
}
.menu-count {
  width: 74rpx;
  text-align: center;
}
.saved-baskets {
  margin-top: 26rpx;
  padding-top: 20rpx;
  border-top: 1rpx solid #e6ece8;
}
.basket-save-form {
  display: flex;
  align-items: center;
  gap: 12rpx;
  margin: 10rpx 0 16rpx;
}
.basket-name-input {
  flex: 1;
  min-width: 0;
}
.basket-card {
  margin-top: 12rpx;
  padding: 16rpx;
  border: 1rpx solid #e6ece8;
  border-radius: 18rpx;
  background: #fff;
}
.basket-card-heading {
  gap: 12rpx;
  margin-bottom: 4rpx;
}
.basket-card-heading .dish-tag {
  flex-shrink: 0;
}
.basket-card-heading .label {
  min-width: 0;
  overflow-wrap: break-word;
}
.basket-dishes {
  margin: 8rpx 0 12rpx;
  font-size: 25rpx;
}
.basket-actions .pill {
  padding: 10rpx 14rpx;
}
.preset-options {
  margin: 8rpx 0 12rpx;
}
.servings-stepper {
  display: flex;
  align-items: center;
  gap: 14rpx;
  white-space: nowrap;
}
.servings-stepper button {
  width: 68rpx;
  min-height: 64rpx;
  padding: 0;
  border-radius: 14rpx;
  background: #eaf5ee;
  color: #226449;
  font-size: 32rpx;
}
.filter-value {
  color: #226449;
  font-size: 25rpx;
  font-weight: 600;
}
.budget-row {
  padding-top: 14rpx;
}
.budget-slider {
  margin: 4rpx 6rpx;
}
</style>
