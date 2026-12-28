const { analyzeText, normalizeIngredients } = require('../../utils/ingredients')
const { shoppingList, readCents, quoteSignature, displayOffers, checkoutTarget, platformCards, supportedPlatformsForArea } = require('../../utils/shopping')
const { shoppingPlatformTargets } = require('../../config')
const rooms = require('../../utils/room-client')
const sharePhotos = require('../../utils/share-photos')
const shared = require('../../utils/shared-stock')
const mediaSync = require('../../utils/media-sync')
const { captureModeData, captureModeControls, candidates, photoDuration, recipeSubject, retainedHousehold } = require('../../utils/capture-mode')
const api = require('../../utils/backend-client')
const { photoRequest } = api
const review = require('../../utils/photo-review')
const { fridgeData, fridgeDraft, fridgeControls, readFridgeText } = require('../../utils/fridge')
const { plannerData, plannerControls } = require('../../utils/planner-controls')
const { currentWeek, selectedDay } = require('../../utils/menu-calendar')
const { shoppingControlsData, shoppingControls } = require('../../utils/shopping-controls')
const { menuShareData, menuShareControls } = require('../../utils/menu-poster')
const { onboardingData, onboardingControls, surveyFromLocal } = require('../../utils/onboarding')
const { fullstackData, fullstackControls } = require('../../utils/fullstack-controls')
const { getSessionEpoch, bumpSessionEpoch, applyAgentDeltaQueue, mergeFridgeSafety } = require('../../utils/agent-delta')
const cookbook = require('../../utils/planner-recipes')
const { cameraPreview, stickerData, canEncodeJpeg, reusablePreview, verifyPhotoCenter } = require('../../utils/camera-preview')
const BUILD_LABEL = 'v3.0.0-agent'
const DISH_SEARCH_QUICK_TERMS = ['红烧', '番茄', '鸡', '牛肉', '豆腐', '汤']
let searchIndex
const searchText = s => s.toLowerCase()
 .replace(/马铃薯|洋芋/g, '土豆').replace(/西红柿|洋柿子/g, '番茄')
 .replace(/西蓝花/g, '西兰花').replace(/包菜|圆白菜|甘蓝/g, '卷心菜')
 .replace(/菜花|花椰菜/g, '花菜').replace(/地瓜/g, '红薯').replace(/青瓜/g, '黄瓜')
const indexRecipe = recipe => {
 const title = String(recipe.title || '')
 const ingNames = (recipe.items || []).map(([name]) => name)
 const metaParts = [recipe.dishType, recipe.flavor, recipe.cuisine, recipe.highlight, ...(recipe.tags || []), ...ingNames].filter(Boolean)
 return {
  recipe,
  titleLower: searchText(title),
  ingLower: ingNames.map(searchText),
  haystack: searchText([title, ...metaParts].join(' ')),
  meta: [recipe.flavor || recipe.dishType, ingNames.slice(0, 4).join('、')].filter(Boolean).join(' · ')
 }
}
function searchRecommendRecipes(rawQuery) {
 const clean = String(rawQuery || '').trim()
 if (!clean) return { total: 0, results: [] }
 const terms = searchText(clean).split(/[\s,，、；;]+/).filter(Boolean)
 if (!terms.length) return { total: 0, results: [] }
 searchIndex ||= cookbook.searchRecipes.map(indexRecipe)
 const scored = []
 for (const entry of searchIndex) {
  if (!terms.every(term => entry.haystack.includes(term))) continue
  let score = entry.recipe.home ? 4 : 0
  for (const term of terms) {
   if (entry.titleLower === term) score += 100
   else if (entry.titleLower.startsWith(term)) score += 60
   else if (entry.titleLower.includes(term)) score += 40
   else if (entry.ingLower.some(name => name.includes(term))) score += 20
   else score += 10
  }
  scored.push({
   score,
   item: {
    id: entry.recipe.id,
    title: entry.recipe.title,
    photo: entry.recipe.photo || '',
    meta: entry.meta
   }
  })
 }
 scored.sort((a, b) => b.score - a.score || a.item.title.length - b.item.title.length)
 return {
  total: scored.length,
  results: scored.slice(0, 15).map(entry => entry.item)
 }
}
function recipeToDraftData(recipe) {
 const ingredients = (recipe.items || []).map(([name, amount]) => {
  const info = cookbook.getIngredientInfo(name)
  return {
   rowId: id(),
   name,
   amount: amount ?? '',
   unit: info?.unit || '克'
  }
 })
 const notes = (recipe.steps || []).map((s, idx) => `${idx + 1}. ${s.text}`).join('\n')
 return {
  title: recipe.title, recipeId: recipe.id,
  remark: '',
  notes,
  ingredients,
  photo: recipe.photo || '',
  steps: (recipe.steps || []).map(s => ({ ...s }))
 }
}
const STORAGE = 'dinner-menu-v1'
const GUEST_STORAGE = 'dinner-guest-v1'
const SESSION_STORAGE = 'dinner-session-v1'
const settingsTitles = {
 main: '设置', profile: '编辑资料', manage: '管理菜单', join: '加入共享菜单', weekly: '5 日计划',
 createMenu: '创建新菜单', renameMenu: '编辑菜单名', menuInvite: '邀请'
}
const renameFields = { menu: 'name', fridge: 'fridgeName', recipes: 'recipesName' }
const sampleDishes = [
 ['chicken', '彩椒鸡腿肉', '0067', [['鸡腿肉',300,'克'],['红椒',1,'个'],['青椒',1,'个']],
  '鸡腿肉去骨切块腌制，彩椒切条。', 6, '煎香鸡腿肉后放入彩椒翻炒均匀。', 6, 240, '我想吃这个屁屁～，好久没吃啦～'],
 ['egg', '葱花蒸蛋', '0238', [['鸡蛋',3,'个'],['小葱',1,'根']],
  '鸡蛋加温水打匀撇去浮沫，小葱切葱花。', 3, '上锅小火蒸 8 分钟，撒葱花淋少许生抽。', 8, 480],
 ['soup', '西葫芦蛋汤', '0293', [['西葫芦',1,'根'],['鸡蛋',2,'个'],['小葱',1,'根']],
  '西葫芦切片，鸡蛋打散。', 3, '锅中煮开后下西葫芦片，淋蛋液撒葱花。', 5, 300]
].map(([key, title, photo, rows, prep, minutes, text, cook, timer, remark]) => ({
 id: 'sample-' + key, title, sample: true, photo: '/assets/dishes/hz' + photo + '.jpg', ...(remark ? { remark } : {}),
 notes: '食材：' + rows.map(row => row.join(' ')).join('、') + '\n1. ' + prep + '\n2. ' + text,
 steps: [{ phase: 'prep', text: prep, minutes }, { phase: key === 'chicken' ? 'active_fry' : 'passive', text, minutes: cook, timer }],
 ingredients: rows.map(([name, amount, unit]) => ({ name, amount, unit }))
}))
const legacySampleIds = new Set(['sample-tomato', 'sample-lettuce'])
const emptyDraft = () => ({ title: '', remark: '', notes: '', ingredients: [] })
const emptyQuote = () => ({ provider: '', goods: '', fee: '', url: '' })
async function readSubject(path, options) {
 try { return await review.subject(path, options) } catch (_) { return null }
}
function fridgeSubject(page, subject) {
 if (subject?.kind !== '食物') return subject
 const choices = new Set(Array.isArray(subject.alternatives) ? subject.alternatives.filter(Boolean) : [])
 choices.delete(subject.name)
 if (choices.size < 2) page.localFoodAlternatives(subject.name).forEach(name => choices.add(name))
 return choices.size ? { ...subject, alternatives: [...choices].slice(0, 2) } : subject
}
function toast(title) {
 wx.showToast({ title, icon: 'none', duration: 2400 })
}
function id() {
 return Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 11)
}
function isUntouchedLegacyDemo(stored) {
 if (!stored || !Array.isArray(stored.dishes) || !stored.dayMenus || typeof stored.dayMenus !== 'object') return false
 if (Array.isArray(stored.fridgeItems) && stored.fridgeItems.length) return false
 const allDayDishes = Object.values(stored.dayMenus).flat().filter(Boolean)
 const all = [...stored.dishes, ...allDayDishes]
 return all.length > 0 && all.every(dish => dish.sample === true && legacySampleIds.has(dish.id))
}
function safeStorage(stored, todayKey) {
 if (isUntouchedLegacyDemo(stored)) {
  return { ...stored, dishes: [], dayMenus: { [todayKey]: sampleDishes } }
 }
 if (stored && Array.isArray(stored.dishes) && stored.dayMenus && typeof stored.dayMenus === 'object') return stored
 if (Array.isArray(stored?.dishes)) {
  return { ...stored, dishes: stored.dishes.filter(dish => !dish.planned), dayMenus: { [todayKey]: stored.dishes } }
 }
 return { ...stored, dishes: [], dayMenus: { [todayKey]: sampleDishes } }
}
const dishEmojiRules = [
 [/面|粉|米线|乌冬|年糕/, '🍜', 'gold'],
 [/饺|抄手|馄饨|云吞|包子|烧麦|锅贴|小笼|汤包|馒头|花卷/, '🥟', 'gold'],
 [/炒饭|盖饭|拌饭|焖饭|咖喱|煲仔饭|卤肉饭|菜饭/, '🍛', 'gold'],
 [/饭团|米饭|粥|发糕/, '🍚', 'gold'],
 [/虾/, '🍤', 'tomato'],
 [/蟹/, '🦀', 'tomato'],
 [/鱼|鲈|鲫|鳕|鲳|鲷|鳊|鳙|鳜|鳗|鳝|石斑|多宝|比目|罗非|龙利/, '🐟', 'plum'],
 [/蛤|扇贝|生蚝|牡蛎|鱿鱼|海鲜|花甲|蛏|海螺|鲍鱼|干贝|鲜贝|青口|西施舌/, '🦪', 'plum'],
 [/排骨|猪蹄|羊排|大骨|棒骨|大排/, '🍖', 'tomato'],
 [/鸡|鸭|鹅/, '🍗', 'gold'],
 [/牛|猪|羊|五花肉|红烧肉|回锅肉|扣肉|里脊|肉末|肉丝|肉片|培根|腊肉|咸肉|香肠|火腿|肉丸|狮子头|卤肉|粉蒸肉/, '🥩', 'tomato'],
 [/番茄|西红柿/, '🍅', 'tomato'],
 [/茄子/, '🍆', 'plum'],
 [/土豆|地三鲜|薯|芋头|芋艿/, '🥔', 'gold'],
 [/玉米/, '🌽', 'gold'],
 [/西兰花|花菜|菜花/, '🥦', 'green'],
 [/口蘑|木耳|姬松茸|竹荪|菇|菌/, '🍄', 'plum'],
 [/青椒|红椒|彩椒|尖椒|虎皮椒|杭椒|甜椒/, '🫑', 'green'],
 [/辣椒|麻辣|水煮|毛血旺|剁椒|泡椒|酸辣|香辣|藤椒/, '🌶️', 'tomato'],
 [/萝卜|藕|山药|南瓜|板栗|笋/, '🥕', 'tomato'],
 [/汤|煲|羹|炖|火锅|麻辣烫|冒菜|干锅|香锅/, '🍲', 'tomato'],
 [/豆腐|豆干|香干|白干|腐竹|千张|豆皮|烤麸|面筋|魔芋/, '🧈', 'gold'],
 [/蛋|玉子/, '🍳', 'gold'],
 [/生菜|青菜|菠菜|白菜|包菜|卷心菜|油麦菜|空心菜|茼蒿|芹菜|黄瓜|西葫芦|丝瓜|冬瓜|苦瓜|豆角|四季豆|毛豆|豌豆|韭菜|芦笋|蒜苔|豆芽|沙拉|素/, '🥬', 'green'],
 [/汉堡/, '🍔', 'gold'],
 [/披萨/, '🍕', 'tomato'],
 [/三明治|吐司|面包/, '🥪', 'gold'],
 [/蛋糕|布丁|松饼|华夫|甜/, '🍰', 'plum']
]
function pickDishEmoji(dish, index = 0) {
 const title = String(dish?.title || '')
 const ingredientsText = (dish?.ingredients || []).map(item => item.name).join(' ')
 const fallbackText = `${ingredientsText} ${dish?.notes || ''}`
 for (const text of [title, fallbackText]) {
  for (const [pattern, mark, color] of dishEmojiRules) if (pattern.test(text)) return { mark, color }
 }
 const defaults = [
  { mark: '🥘', color: 'tomato' },
  { mark: '🍲', color: 'gold' },
  { mark: '🥗', color: 'green' },
  { mark: '🍱', color: 'plum' }
 ]
 let hash = index
 for (const ch of title) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
 return defaults[hash % defaults.length]
}
function displayDish(dish, index) {
 const visual = pickDishEmoji(dish, index)
 const names = (dish.ingredients || []).map(item => item.name).filter(Boolean)
 return {
  ...dish,
  mark: visual.mark,
  color: visual.color,
  hint: names.join('、')
 }
}
Page({
 ...captureModeControls,
 ...cameraPreview,
 ...plannerControls,
 ...fridgeControls,
 ...shoppingControls,
 ...menuShareControls,
 ...onboardingControls,
 ...fullstackControls,
 data: {
  ...captureModeData,
  stickerHasShadow: false,
  buildLabel: BUILD_LABEL,
  cameraHint: '', cameraZoom: 1, cameraMaxZoom: 1, cameraZoomSteps: [],
  shutterPending: false, shutterHint: '', shutterSticker: '',
  deviceOnly: false, previewOnce: false,
  visitedTabs: { menu: true, fridge: false, recipes: false },
  ...plannerData,
  ...fridgeData,
  ...shoppingControlsData,
  ...menuShareData,
  ...sharePhotos.empty,
  ...onboardingData,
  ...fullstackData,
  statusHeight: 20,
  navHeight: 46,
  navRight: 96,
  tab: 'menu',
  settingsPanel: 'main',
  settingsField: '',
  settingsTitle: '设置',
  signedIn: true,
  accountBusy: false,
  avatarPath: '',
  profileAvatarDraft: '',
  profileNameDraft: '',
  profileMessage: '',
  nicknameSaved: false,
  savedRooms: [],
  mainRoom: null,
  extraRooms: [],
  menuCount: 1,
  todayKey: '',
  weekDates: [],
  menuDate: '',
  menuDateLabel: '',
  isToday: true,
  cloudReady: false,
  dishes: [],
  recipeLibrary: [],
  shopping: [],
  selectedCount: 0,
  swipeOpen: '',
  menuSheet: false,
  renameSheet: false,
  renameTargets: Object.keys(renameFields),
  readOnlyHint: '当前为仅查看权限，如需修改请联系管理员',
  shareActionSheet: false,
  inviteSheet: false,
  joinSheet: false,
  collabCoverPhoto: '',
  invitePreview: null,
  invitePreviewLoading: false,
  invitePreviewError: '',
  deletingDish: false,
  editor: false,
  editingDishId: '',
  editorTarget: 'menu',
  editorMode: 'text',
  cameraDenied: false,
  processingPhoto: false,
  subject: null,
  dishPicks: [],
  draft: emptyDraft(),
  photo: '',
  photoRef: '',
  dishSearchQuery: '',
  dishSearchResults: [],
  dishSearchTotal: 0,
  dishSearchQuickTerms: DISH_SEARCH_QUICK_TERMS,
  analyzing: false,
  saving: false,
  editorMessage: '',
  room: null,
  roomOffline: '', pendingRoomCode: '', canRecoverRoom: false,
  roomBusy: false,
  roomName: '',
  nickname: '',
  invite: '',
  roomMessage: '',
  area: '',
  locatingArea: false,
  fetching: false,
  offers: [],
  platformCards: platformCards([], shoppingPlatformTargets, ''),
  offerSource: '',
  offerTime: '',
  quoteMessage: '',
  quoteSheet: false,
  manualError: '',
  quoteDraft: emptyQuote()
 },
 onLoad(query = {}) {
  setTimeout(() => { if (!this.unloaded) mediaSync.pruneMediaCache() }, 1500)
  const calendar = currentWeek()
  const signedIn = wx.getStorageSync(SESSION_STORAGE) !== 'signed-out'
  this.storageKey = signedIn ? STORAGE : GUEST_STORAGE
  const stored = wx.getStorageSync(this.storageKey)
  this.local = safeStorage(stored, calendar.todayKey)
  if ((Array.isArray(stored?.dishes) && !stored.dayMenus) || isUntouchedLegacyDemo(stored)) this.saveLocal({})
  this.skippedIngredients = new Set()
  this.active = false
  this.unloaded = false
  this.fullstackReleased = false
  this.roomVersion = 0
  this._roomPayload = null
  this.offers = []
  this.livePending = false
  const windowInfo = wx.getWindowInfo ? wx.getWindowInfo() : (wx.getSystemInfoSync ? wx.getSystemInfoSync() : { statusBarHeight: 20, windowWidth: 375 })
  const capsule = wx.getMenuButtonBoundingClientRect ? wx.getMenuButtonBoundingClientRect() : null
  const statusHeight = windowInfo.statusBarHeight || 20
  const navHeight = capsule?.height ? Math.max(40, (capsule.top - statusHeight) * 2 + capsule.height) : 44
  const navRight = capsule?.left ? Math.max(88, windowInfo.windowWidth - capsule.left + 8) : 96
  const invite = rooms.extractInviteCode(query.code || '')
  const needOnboarding = !invite && !this.local.onboarded
  this.setData({
   statusHeight, navHeight, navRight,
   ...calendar,
   ...selectedDay(calendar.todayKey, calendar),
   signedIn, cloudReady: getApp().globalData.cloudReady,
   backendConfigured: api.isConfigured(),
   backendAddress: api.getApiBaseUrl(),
   ...this.workspaceData(),
   ...surveyFromLocal(this.local),
   ...(needOnboarding ? { tab: 'welcome' } : {}),
   ...(invite ? { invite, tab: 'menu', joinSheet: true } : {})
  })
  const knownCode = this.local.roomCode || this.data.mainRoom?.code
  this._inviteColdStart = Boolean(invite && signedIn && knownCode)
  const cachedOwner = !invite && signedIn && knownCode ? shared.read(knownCode) : null
  if (cachedOwner?.room) {
   this.applyRoom(cachedOwner.room, cachedOwner.fridge, true)
  } else {
   this.resetFridge()
   this.applyDishes(this.activeMenuDishes())
  }
  this.refreshPlan()
  if (invite) {
   this.previewInviteCode(invite)
  } else if (signedIn) {
   this.restoreRoom(knownCode)
  }
 },
 workspaceData() {
  const area = this.local.area || '浙江省杭州市西湖区'
  return {
   ...this.menuNames(null, Array.isArray(this.local.savedRooms) ? this.local.savedRooms : []),
   area,
   backendCity: this.local.backendCity || null,
   platformCards: platformCards([], shoppingPlatformTargets, area),
   nickname: this.local.nickname || '',
   nicknameSaved: Boolean(this.local.nickname),
   avatarPath: this.local.avatarPath || '',
   planOptions: { ...plannerData.planOptions, ...this.local.planOptions }
  }
 },
 onShow() {
  this.active = true
  this.startPolling()
  if (this.data.editor) {
   if (this.data.todayKey && currentWeek().todayKey !== this.data.todayKey) this._calendarRefreshPending = true
   return this.onCameraReady()
  }
  const appliedCloud = this.consumeSnapshot()
  this.applyPendingAgentDelta()
  this.refreshCalendar()
  if (this._roomRestoring) return
  const now = Date.now()
  if (!appliedCloud && (this.data.room || this.data.pendingRoomCode)) {
   if (this.data.roomOffline || now - (this.lastRoomSyncAt || 0) >= 3000) this.retryRoom()
  }
  if (!appliedCloud && (this.data.fridgeStatus !== 'ready' || now - (this.fridgeSyncedAt || 0) >= 3000)) {
   this.refreshFridge()
  }
 },
 consumeSnapshot() {
  if (this.data.editor) return
  const pending = this._pendingOwnedRoom
  this._pendingOwnedRoom = null
  if (pending && !this.unloaded && !this.data.room && this.data.signedIn &&
    pending.version === this.roomVersion && pending.epoch === getSessionEpoch() && pending.key === this.storageKey) {
   try {
    if (this.applyRoom(pending.room) !== false) this.rememberRoom(pending.room)
    return true
   } catch (error) { this.setData({ roomMessage: error.message }) }
  }
  const snap = this._pendingCloudSnapshot
  this._pendingCloudSnapshot = null
  const room = this.data.room
  if (!snap || snap.storageKey !== this.storageKey || snap.sessionEpoch !== getSessionEpoch() ||
    snap.roomCode !== (room?.code || '') || snap.selfId !== (room?.selfId || '') ||
    (room && !snap.selfId) || (snap.room && (snap.room.code !== snap.roomCode || snap.room.selfId !== snap.selfId))) return
  try {
   if (snap.room && snap.room.revision >= room.revision && !(snap.room === this._roomPayload && snap.room.revision === room.revision)) this.applyRoom(snap.room)
   if (snap.fridge) this.applyFridgeSnapshot(snap.fridge)
   return true
  } catch (_) {}
 },
 openAgentPage() {
  if (this._roomRestoring) return toast('菜单正在同步，请稍候。')
  const fridgeScope = this.data.room ? 'room' : (this.usesCloudFridge() ? 'personal_cloud' : 'local')
  const menuRoom = this.currentMenuRoom()
  const shown = this.data.fridgeItems || []
  const slimFridge = item => ({
   name: item.name, amount: item.amount ?? null, unit: item.unit || '',
   storedDate: item.storedDate || '', remark: (item.remark || '').slice(0, 80),
   ...mergeFridgeSafety(item), ...(item.freshness === 'review' ? { freshness: 'review' } : {})
  })
  const rawFridgeItems = (fridgeScope === 'local' && this.local?.fridgeItems || shown).map(slimFridge)
  const slimDish = d => ({
   id: d.id, title: d.title, ...(d.pinned ? { pinned: true } : {}), ...(d.planned ? { planned: true } : {}),
   ingredients: (d.ingredients || []).slice(0, 12).map(i => ({ name: i.name }))
  })
  const ctx = {
   storageKey: this.storageKey || '',
   sessionEpoch: getSessionEpoch(),
   fridgeScope,
   roomCode: this.data.room?.code || '', selfId: this.data.room?.selfId || '',
   menuRoomCode: menuRoom?.code || '',
   menuRoomAccountMenu: Boolean(menuRoom?.accountMenu),
   canEdit: this.canEditActiveMenu(),
   roomOffline: this.data.roomOffline || '',
   fridgeRevision: this.data.fridgeStatus === 'ready' && Number.isSafeInteger(this.fridgeRevision) && this.fridgeRevision >= 0 ? this.fridgeRevision : null,
   todayKey: this.data.todayKey || '',
   menuDate: this.data.menuDate || '',
   menuName: menuRoom ? menuRoom.name : (this.data.personalName || this.data.displayMenuName || '我的菜单'),
   area: this.data.area || '',
   planOptions: this.data.planOptions || {},
   fridgeItems: this.fridgePlanItems().slice(0, 80).map(slimFridge),
   rawFridgeItems: rawFridgeItems.slice(0, 80),
   localFridgeNames: rawFridgeItems.map(item => String(item?.name || '').trim()).filter(Boolean),
   dishes: (this.activeMenuDishes() || []).slice(0, 50).map(slimDish),
   recipes: (this.data.recipeLibrary || []).slice(0, 120).map(slimDish)
  }
  let storedOk = false
  try {
   wx.setStorageSync('wanfan_agent_ctx', ctx)
   storedOk = true
  } catch (_) {
   try { wx.removeStorageSync('wanfan_agent_ctx') } catch (_) {}
  }
  wx.navigateTo({
   url: '/agent/index',
   success: res => {
    if (res?.eventChannel?.emit) res.eventChannel.emit('agentContext', ctx)
   },
   fail: () => {
    toast(storedOk ? '暂时无法打开 AI 厨师，请重试。' : '存储空间不足，暂时无法打开 AI 厨师。')
   }
  })
 },
 applyPendingAgentDelta(actionId) {
  let queue
  try {
   queue = wx.getStorageSync('wanfan_agent_delta')
   if (!Array.isArray(queue) || !queue.length) return false
  } catch (_) {
   return false
  }
  const { remaining, dishesChanged, fridgeChanged, errorMessage } = applyAgentDeltaQueue(queue, {
   storageKey: this.storageKey || '',
   sessionEpoch: getSessionEpoch(),
   menuDate: this.data.menuDate || '',
   todayKey: this.data.todayKey || '',
   local: this.local,
   saveLocal: changes => this.saveLocal(changes)
  })
  try {
   if (remaining.length) wx.setStorageSync('wanfan_agent_delta', remaining)
   else wx.removeStorageSync('wanfan_agent_delta')
  } catch (_) {}
  if (errorMessage) toast(errorMessage)
  if (fridgeChanged && !this.usesCloudFridge()) {
   this.setData(this.fridgeDateData(this.data.todayKey, this.local.fridgeItems))
   this.applyDishes(this.activeMenuDishes())
  } else if (dishesChanged) this.applyDishes(this.activeMenuDishes())
  return actionId ? !!this.local.appliedAgentActions?.includes(actionId) :
   !remaining.some(e => e.storageKey === this.storageKey)
 },
 onHide() {
  this.active = false
  if (this.fridgeCommit?.waitingForCrop) this.fridgeCommit = null
  if (this.captureSelection?.inlineCamera) this.clearCaptureSelection()
  if (this.captureDraft?.tap) {
   this.captureDraft.tap.finish?.()
   this.captureDraft.tap = null
  }
  this.stopCameraPreview()
  this.cancelDishSwipe()
  this.stopPolling()
 },
 onUnload() {
  this.unloaded = true
  this.roomVersion = (this.roomVersion || 0) + 1
  this.cancelPlan()
  this.sharePhotos = null
  this.releaseCapture()
  this.householdNames = null
  this.active = false
  this.dishPhotoView = null
  this.menuShareRequest = null
  this.fridgeScope = null
  this.fridgeRead = null
  this.releaseFullstack()
  this.cancelDishSwipe()
  this.stopPolling()
 },
 onShareAppMessage(event) {
  const room = this.data.room
  if (room && !this.data.roomOffline && event?.target?.dataset?.invite) {
   const host = this.data.nickname || room.ownerName || '好友'
   return {
    title: `${host}邀请你共同编辑菜单「${room.name}」`,
    imageUrl: '/assets/figma/poster-header.png',
    path: `/pages/index/index?code=${encodeURIComponent(room.code)}`
   }
  }
  return { title: '今天吃啥 · 一起定晚饭菜单', path: '/pages/index/index' }
 },
 saveLocal(changes) {
  if (this.unloaded) return false
  const next = { ...this.local, ...changes }
  try {
   wx.setStorageSync(this.storageKey, next)
   this.local = next
   if (['nickname', 'personalMenuName', 'fridgeName', 'recipesName'].some(key => key in changes)) this.setData(this.menuNames())
   return true
  } catch (error) {
   toast('保存失败，请检查设备存储空间。')
   return false
  }
 },
 menuNames(room = this.data.room, savedRooms = this.data.savedRooms) {
  const { nickname, personalMenuName, fridgeName, recipesName } = this.local
  const personalName = personalMenuName || (nickname ? nickname + '的菜单' : '我的菜单')
  return {
   ...rooms.menuCatalog(savedRooms, personalName, this.local.accountCode),
   personalName,
   displayMenuName: room ? room.name : personalName,
   displayFridgeName: room ? room.fridgeName || (room.owned && !room.independent && room.memberCount <= 1 ? '我的冰箱' : '菜单冰箱') : fridgeName || '我的冰箱',
   displayRecipesName: (room ? room.recipesName : recipesName) || '拿手菜单'
  }
 },
 canEditActiveMenu() {
  return !this.data.roomOffline && this.data.room?.canEdit !== false
 },
 requireMenuEditor() {
  if (this.canEditActiveMenu()) return true
  toast(this.data.roomOffline ? '共享菜单待同步，请先重试。' : rooms.READ_ONLY)
  return false
 },
 finishView(patch) {
  if (patch) this.setData(patch)
  if (this._calendarRefreshPending) this.refreshCalendar()
 },
 refreshCalendar() {
  if (!this.data.todayKey || !this.local) return
  const calendar = currentWeek()
  if (calendar.todayKey === this.data.todayKey) {
   this._calendarRefreshPending = false
   return
  }
  if (this.data.editor || this.data.quoteSheet || this.data.roomBusy || this.data.planSaving || this.planPending) {
   this._calendarRefreshPending = true
   return
  }
  this._calendarRefreshPending = false
  this.cancelDishSwipe()
  const date = this.data.isToday ? calendar.todayKey : this.data.menuDate
  this.setData({ ...calendar, ...selectedDay(date, calendar), ...this.fridgeDateData(calendar.todayKey) })
  this.applyDishes(this.activeMenuDishes())
 },
 pickCalendarDate(event) {
  const date = event.currentTarget.dataset.date
  if (date === this.data.menuDate || this.data.saving || this.data.roomBusy || this.data.planSaving || this.data.deletingDish) return
  this.selectMenuDate(date)
 },
 selectMenuDate(date, { refreshWeek = false } = {}) {
  if (date !== this.data.menuDate) this.cancelPlan()
  this.cancelDishSwipe()
  const dayPatch = { ...selectedDay(date, this.data), basketScope: 'menu', swipeOpen: '' }
  Object.assign(this.data, dayPatch)
  this.applyDishes(this.activeMenuDishes(), dayPatch, { skipWeekDates: !refreshWeek })
 },
 fullRoom() {
  const room = this.data.room, raw = this._roomPayload
  if (!room || this.storageKey === GUEST_STORAGE) return null
  if (!raw || raw.code !== room.code || raw.selfId !== room.selfId) return room
  return this._roomKey === this.storageKey && this._roomEpoch === getSessionEpoch() ? raw : null
 },
 currentMenuRoom() {
  const room = this.fullRoom()
  const { isToday, menuDate } = this.data
  if (room?.accountMenu) return { ...room, dishes: room.dayMenus?.[menuDate] || [] }
  return isToday ? room : null
 },
 personalDayDishes(date = this.data.menuDate) {
  const dishes = this.local?.dayMenus?.[date]
  return Array.isArray(dishes) ? dishes : []
 },
 saveDayMenu(dishes, changes = {}) {
  return this.saveLocal({
   ...changes,
   dayMenus: { ...this.local.dayMenus, [this.data.menuDate]: dishes }
  })
 },
 activeMenuDishes() {
  return this.currentMenuRoom()?.dishes || this.personalDayDishes()
 },
 decorateWeekDates(weekDates = this.data.weekDates, todayKey = this.data.todayKey) {
  const room = this.fullRoom()
  return (weekDates || []).map(item => {
   const dayList = room?.accountMenu
    ? room.dayMenus?.[item.key]
    : (room && item.key === todayKey ? room.dishes : this.local?.dayMenus?.[item.key])
   return {
    ...item,
    hasDishes: Boolean(Array.isArray(dayList) && dayList.length),
    isFuture: Boolean(todayKey && item.key > todayKey)
   }
  })
 },
 syncShoppingView(dishes = this.activeMenuDishes(), patch) {
  const basketDishes = this.data.basketScope === 'week' ? this.weekDishes : dishes
  const shopping = shoppingList(basketDishes || dishes)
  const selection = this.decorateShopping(shopping)
  const signature = quoteSignature(selection.shopping.filter(item => item.picked), this.data.area)
  let offerPatch = null
  if (this.currentQuoteSignature !== signature) {
   this.currentQuoteSignature = signature
   if (this.offersResetPatch) offerPatch = this.offersResetPatch()
   else this.clearOffers()
  }
  this.setData({ ...(offerPatch || {}), ...(patch || {}), ...selection })
  this.syncBackendMarket()
  return selection
 },
 recipePatch(hydrate = this.data.tab === 'recipes' || this.data.visitedTabs?.recipes) {
  const room = this.fullRoom()
  const source = room ? room.recipes : this.local.dishes
  const prev = this._recipeViewToken
  if (prev && prev.source === source && (!hydrate || prev.hydrate)) return {}
  const token = this._recipeViewToken = { source, hydrate }
  const valid = () => !this.unloaded && this._recipeViewToken === token
  const rows = (room ? source || [] : source.filter(d => !d.planned)).map(displayDish)
  const recipeLibrary = hydrate ? mediaSync.hydratePhotoItems(rows, items => {
   if (valid()) this.setData({ recipeLibrary: items })
  }, valid) : rows.map(d => {
   const ref = d.photoRef || d.photo
   return mediaSync.isMediaRef(ref) ? { ...d, photoRef: ref, photo: mediaSync.getCachedPath(ref) } : d
  })
  return { recipeLibrary }
 },
 applyDishes(dishes, extraPatch = null, { skipWeekDates = false } = {}) {
  const view = this.dishPhotoView = {}
  const isCurrent = () => !this.unloaded && view === this.dishPhotoView
  const menu = dishes.slice().sort((a, b) => Number(b.pinned === true) - Number(a.pinned === true))
  const displayed = mediaSync.hydratePhotoItems(menu.map(displayDish), nextDishes => {
   if (!isCurrent()) return
   const patch = { dishes: nextDishes, collabCoverPhoto: nextDishes.find(item => item.photo)?.photo || '' }
   if (!this.data.tablePhoto && !this.data.showFrameSource && !this.captureDraft) {
    const photo = mediaSync.getCachedPath(this.data.photoRef)
    if (photo && photo !== this.data.photo) patch.photo = photo
   }
   this.setData(patch)
  }, isCurrent)
  this.syncShoppingView(dishes, {
   ...(extraPatch || {}),
   dishes: displayed, collabCoverPhoto: displayed.find(d => d.photo)?.photo || '',
   ...(skipWeekDates ? {} : { weekDates: this.decorateWeekDates() }), ...this.recipePatch()
  })
 },
 offersResetPatch(area = this.data.area) {
  const clean = !this.offers?.length && !this.data.offers?.length && !this.data.offerSource && !this.data.offerTime && !this.data.quoteMessage
  this.offers = []
  this.automaticQuoteSignature = null
  if (clean && this._cardsArea === area) return {}
  this._cardsArea = area
  return { offers: [], platformCards: platformCards([], shoppingPlatformTargets, area), offerSource: '', offerTime: '', quoteMessage: '' }
 },
 clearOffers() {
  const patch = this.offersResetPatch()
  if (Object.keys(patch).length) this.setData(patch)
 },
 switchTab(event) {
  const tab = event.currentTarget.dataset.tab
  if (tab === this.data.tab) return
  this.keepFridgeEdits()
  if (tab === 'settings' && ['menu', 'fridge', 'recipes'].includes(this.data.tab)) {
   this.settingsReturnTab = this.data.tab
  }
  this.cancelDishSwipe()
  const visit = ['menu', 'fridge', 'recipes'].includes(tab) && !this.data.visitedTabs?.[tab]
   ? { [`visitedTabs.${tab}`]: true } : {}
  this.setData({ tab, ...visit, swipeOpen: '', menuSheet: false, ...(tab === 'recipes' ? this.recipePatch(true) : {}), ...(tab === 'settings' ? {
   settingsPanel: 'main', settingsTitle: settingsTitles.main, settingsField: ''
  } : {}) })
  const scrollTop = () => wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  if (typeof wx.nextTick === 'function') wx.nextTick(scrollTop)
  else scrollTop()
  if (tab === 'fridge' || tab === 'compare') {
   if (this.data.fridgeStatus !== 'ready' || Date.now() - (this.fridgeSyncedAt || 0) >= 3500) {
    this.refreshFridge()
   }
  }
  if (tab === 'compare') this.loadShoppingOffers()
  if (tab === 'settings') {
   this.fetchSavedMenus()
   void this.probeBackendHealth()
  }
 },
 openMenuShopping(event) {
  this.useMenuBasket()
  this.switchTab(event)
 },
 openMenuSwitcher() {
  const { tab, settingsPanel, roomBusy, saving, planSaving, deletingDish } = this.data
  if ((tab !== 'menu' && !(tab === 'settings' && settingsPanel === 'manage')) || roomBusy || saving || planSaving || deletingDish) return
  this.cancelDishSwipe()
  this.setData({ menuSheet: true, roomMessage: '', swipeOpen: '' })
  this.fetchSavedMenus()
 },
 closeMenuSwitcher() {
  if (!this.data.roomBusy) this.setData({ menuSheet: false })
 },
 rollbackView() {
  const { room, menuDate } = this.data
  const view = this.dishPhotoView
  return () => {
   if (!this.unloaded && room === this.data.room && menuDate === this.data.menuDate && view === this.dishPhotoView) {
    this.applyDishes(this.activeMenuDishes())
   }
  }
 },
 async toggleDishPin(event) {
  if (!this.requireMenuEditor()) return
  const { menuDate, roomBusy, planSaving, saving, deletingDish } = this.data
  if (roomBusy || planSaving || saving || deletingDish || this.pinningDish) return
  const { id } = event.currentTarget.dataset
  const dishes = this.activeMenuDishes()
  const dish = dishes.find(item => item.id === id)
  if (!dish) return
  const pinned = dish.pinned !== true
  const room = this.currentMenuRoom()
  const next = { ...dish, pinned }
  const updated = pinned ? [next, ...dishes.filter(item => item.id !== id)] : dishes.map(item => item.id === id ? next : item)
  if (!room) {
   if (this.saveDayMenu(updated)) this.applyDishes(updated, { swipeOpen: '' })
   else if (this.data.swipeOpen) this.setData({ swipeOpen: '' })
   return
  }
  const rollback = this.rollbackView()
  this.pinningDish = true
  const optimistic = (this.data.dishes || []).map(item => item.id === id ? { ...item, pinned } : item)
   .sort((a, b) => Number(b.pinned === true) - Number(a.pinned === true))
  this.setData({ swipeOpen: '', dishes: optimistic })
  try {
   await this.mutateRoom(() => rooms.setPinned({ code: room.code, date: menuDate, dishId: id, pinned, version: dish.version }))
  } catch (error) {
   rollback()
   toast(error.message || '暂时无法更新置顶，请重试。')
   if (error.code === 'DISH_CONFLICT') void this.refreshRoom()
  } finally {
   this.pinningDish = false
  }
 },
 openSettingsPanel(event) {
  const { panel } = event.currentTarget.dataset
  if (!settingsTitles[panel] || (!this.data.signedIn && panel !== 'weekly')) return
  if (panel === 'renameMenu' && !this.requireMenuEditor()) return
  this.showSettingsPanel(panel)
 },
 showSettingsPanel(panel, extra = null) {
  const profile = panel === 'profile' ? {
   profileNameDraft: this.data.nickname, profileAvatarDraft: this.data.avatarPath, profileMessage: ''
  } : {}
  const menuForm = ['createMenu', 'renameMenu', 'menuInvite'].includes(panel)
   ? { roomName: panel === 'renameMenu' ? this.data.displayMenuName : '' } : {}
  this.setData({ ...(extra || {}), settingsPanel: panel, settingsTitle: settingsTitles[panel], roomMessage: '', swipeOpen: '', ...profile, ...menuForm })
  if (panel === 'weekly' && this.data.planOptions.mode !== 'weekly') this.refreshPlan({ mode: 'weekly' }, true)
  if (panel === 'manage' || panel === 'main') this.fetchSavedMenus()
  wx.pageScrollTo({ scrollTop: 0, duration: 0 })
 },
 leaveSettingsPanel() {
  if (this.data.accountBusy || this.data.roomBusy) return
  if (this._hasPendingTasteDraft) this.commitPlanTasteText()
  const { settingsPanel } = this.data
  if (settingsPanel === 'main') this.switchTab({ currentTarget: { dataset: { tab: this.settingsReturnTab || 'menu' } } })
  else this.showSettingsPanel(['createMenu', 'renameMenu', 'menuInvite'].includes(settingsPanel) ? 'manage' : 'main')
 },
 toggleSettingsField(event) {
  const { field } = event.currentTarget.dataset
  this.setData({ settingsField: this.data.settingsField === field ? '' : field })
 },
 editProfileName(event) {
  this.setData({ profileNameDraft: event.detail.value, profileMessage: '' })
 },
 chooseProfileAvatar() {
  if (this.data.accountBusy) return
  this.selectImage({
   success: profileAvatarDraft => this.setData({ profileAvatarDraft, profileMessage: '' }),
   fail: profileMessage => { if (profileMessage) this.setData({ profileMessage }) }
  })
 },
 async saveProfile() {
  if (!this.data.signedIn || this.data.accountBusy) return
  const nickname = this.data.profileNameDraft.trim()
  if (!nickname) return this.setData({ profileMessage: '请输入昵称。' })
  const previous = this.data.avatarPath
  const files = wx.getFileSystemManager?.()
  let avatarPath = this.data.profileAvatarDraft
  this.setData({ accountBusy: true, profileMessage: '' })
  try {
   if (avatarPath && avatarPath !== previous && files) {
    avatarPath = await new Promise((resolve, reject) => files.saveFile({
     tempFilePath: avatarPath, success: result => resolve(result.savedFilePath), fail: reject
    }))
   }
   if (!this.saveLocal({ nickname, avatarPath })) {
    if (avatarPath && avatarPath !== previous) files?.removeSavedFile({ filePath: avatarPath })
    return
   }
   if (previous && previous !== avatarPath) files?.removeSavedFile({ filePath: previous })
   this.setData({ nickname, nicknameSaved: true, avatarPath })
   this.showSettingsPanel('main')
  } catch (_) {
   this.setData({ profileMessage: '头像暂时无法保存，请重新选择。' })
  } finally {
   this.setData({ accountBusy: false })
  }
 },
 changeSession(signedIn) {
  try {
   const storageKey = signedIn ? STORAGE : GUEST_STORAGE
   const next = safeStorage(wx.getStorageSync(storageKey), this.data.todayKey)
   wx.setStorageSync(SESSION_STORAGE, signedIn ? 'signed-in' : 'signed-out')
   this.storageKey = storageKey
   this.local = next
  } catch (_) {
   toast('暂时无法切换登录状态，请重试。')
   return false
  }
  const autoInvite = signedIn ? rooms.extractInviteCode(this.pendingJoinInvite) : ''
  const autoNick = signedIn ? (this.pendingJoinNickname || '') : ''
  this.pendingJoinInvite = this.pendingJoinNickname = ''
  this.householdNames = null
  if (this._planTasteTimer) {
   clearTimeout(this._planTasteTimer)
   this._planTasteTimer = null
  }
  this._hasPendingTasteDraft = false
  this._planStorageKey = null
  this._roomPayload = this._pendingCloudSnapshot = this._pendingOwnedRoom = this._recipeViewToken = null
  this._roomRestoring = this.dishPhotoView = this.invitePreviewReq = this.editBase = null
  this.pendingAgentDelta = this.polling = false
  this.haveIngredients = this.shoppingScope = this.weekDishes = this.recentRecommended = null
  this.lastRoomSyncAt = this.roomPollFailures = this.retryAt = 0
  bumpSessionEpoch()
  this.roomVersion = (this.roomVersion || 0) + 1
  this.cancelPlan()
  try { wx.removeStorageSync('wanfan_agent_ctx') } catch (_) {}
  this.stopPolling()
  this.skippedIngredients.clear()
  this.currentQuoteSignature = null
  this.clearOffers()
  this.releaseCapture()
  this.sharePhotos = null
  this.setData({
   ...sharePhotos.empty,
   signedIn, room: null, roomBusy: false, roomOffline: '', pendingRoomCode: '', canRecoverRoom: false, roomName: '', roomMessage: '', basketScope: 'menu', menuSheet: false, renameSheet: false,
   shareActionSheet: false, inviteSheet: false, joinSheet: false, invitePreview: null, invitePreviewLoading: false, invitePreviewError: '',
   swipeOpen: '', quoteSheet: false, editor: false, analyzing: false, processingPhoto: false, cameraDenied: false, draft: emptyDraft(), photo: '', photoRef: '',
   profileAvatarDraft: '', profileNameDraft: '', profileMessage: '', settingsField: '',
   planDays: [], activePlanDay: null, planTasteDraft: null,
   ...(autoInvite ? { invite: autoInvite } : {}),
   ...this.workspaceData()
  })
  this.resetFridge()
  this.startPolling()
  this.selectMenuDate(this.data.todayKey, { refreshWeek: true })
  this.refreshPlan({}, true, null, { resetPlan: true })
  if (signedIn && autoInvite.length === 8) {
   this.showSettingsPanel('main')
   this.pendingJoinPromise = this.autoJoinInviteAfterSignIn(autoInvite, autoNick)
   return true
  }
  this.showSettingsPanel(signedIn && this.data.invite ? 'join' : 'main')
  if (signedIn && !this.data.invite) this.restoreRoom(this.local.roomCode || this.data.mainRoom?.code)
  return true
 },
 signIn() {
  if (!this.data.signedIn && !this.data.accountBusy) return this.changeSession(true)
 },
 requestSignOut() {
  if (!this.data.signedIn || this.data.accountBusy || this.data.roomBusy || this.data.saving || this.data.planSaving) return
  wx.showModal({ title: '退出登录？', content: '退出后进入访客模式。重新登录可继续使用原来的菜单和设置。', confirmText: '退出登录',
   success: ({ confirm }) => { if (confirm) this.changeSession(false) }
  })
 },
 requestAccountDeletion() {
  if (!this.data.signedIn || this.data.accountBusy || this.data.roomBusy || this.data.saving || this.data.planSaving) return
  wx.showModal({
   title: '删除账号？',
   content: '将清除本机账号资料、菜单、冰箱库存和偏好，以及你创建的共享菜单。你在他人菜单中的成员身份和添加的菜也会移除。此操作无法撤销。',
   confirmText: '删除账号', confirmColor: '#a63724',
   success: ({ confirm }) => { if (confirm) this.deleteAccount() }
  })
 },
 async deleteAccount() {
  if (!this.data.signedIn || this.data.accountBusy || this.data.roomBusy || this.fridgeWrite) return
  const { avatarPath, cloudReady, savedRooms } = this.data
  const cloudMode = rooms.isCloudEnabled()
  if (cloudMode && !cloudReady && (this.local.roomCode || savedRooms.length)) return toast('请连接微信云开发后再删除共享资料。')
  this.setData({ accountBusy: true, roomBusy: true })
  try {
   if (cloudReady || !cloudMode) await rooms.deleteAccount()
   wx.removeStorageSync(STORAGE)
   try {
    wx.removeStorageSync('wanfan_agent_ctx')
    const pendingDelta = wx.getStorageSync('wanfan_agent_delta')
    if (Array.isArray(pendingDelta)) {
     const keptDelta = pendingDelta.filter(item => item && item.storageKey && item.storageKey !== STORAGE)
     if (keptDelta.length) wx.setStorageSync('wanfan_agent_delta', keptDelta)
     else wx.removeStorageSync('wanfan_agent_delta')
    }
   } catch (_) {}
   shared.forget()
   if (avatarPath) wx.getFileSystemManager?.()?.removeSavedFile({ filePath: avatarPath })
   if (this.changeSession(false)) toast('账号已删除')
  } catch (error) {
   toast(error.message || '删除未完成，请稍后重试。')
  } finally {
   this.finishView({ accountBusy: false, roomBusy: false })
  }
 },
 openTabAdd() {
  const { tab, selectedCount } = this.data
  if (tab === 'compare' && selectedCount) return this.openQuoteSheet()
  if (tab !== 'fridge') return this.openAddDish()
  if (!this.requireMenuEditor()) return
  if (this.data.fridgeStatus !== 'ready') return toast('冰箱同步完成后再添加食材。')
  if (!this.canEditFridge()) return
  const { todayKey } = this.data
  this.releaseCapture()
  this.householdNames = null
  this.setData({
   ...fridgeDraft, editor: true, editorTarget: 'fridge', editorMode: 'text', swipeOpen: '',
   fridgeStoredDate: todayKey, fridgeDateLabel: this.fridgeDateLabel(todayKey, todayKey)
  })
 },
 openAddDish(event) {
  if (!this.requireMenuEditor()) return
  if (this.data.saving || this.data.fridgeBusy || this.data.roomBusy || this.data.deletingDish || this.data.planSaving) return
  const { menuOnly, photo, planner } = event?.currentTarget.dataset || {}
  this.releaseCapture()
  this.draftDishId = id()
  this.ingredientsEdited = false
  this.editorRoomCode = this.data.room ? this.data.room.code : ''
  if (photo) this.warmupCamera?.(true)
  this.setData({
   editor: true,
   editingDishId: '',
   editorTarget: planner ? 'planner' : !menuOnly && this.data.tab === 'recipes' ? 'recipes' : 'menu',
   editorMode: photo ? 'camera' : 'text',
   cameraDenied: false,
   draft: emptyDraft(),
   swipeOpen: '',
   photo: '',
   photoRef: '',
   dishSearchQuery: '',
   dishSearchResults: [],
   dishSearchTotal: 0,
   editorMessage: ''
  })
 },
 openAddPlanDish() {
  if (this.data.activePlanDay) this.openAddDish({ currentTarget: { dataset: { planner: true } } })
 },
 editListedDish(event) {
  const { list, id: dishId } = event.currentTarget.dataset
  if (list !== 'menu' && list !== 'library') return
  if (Date.now() < (this.suppressDishTapUntil || 0)) return
  const key = list + ':' + dishId
  if (this.data.swipeOpen === key) {
   this.setData({ swipeOpen: '' })
   return
  }
  if (this.data.swipeOpen) this.setData({ swipeOpen: '' })
  if (!this.requireMenuEditor()) return
  if (this.data.roomBusy || this.data.planSaving || this.data.saving || this.data.fridgeBusy || this.data.deletingDish) return
  const isRecipes = list === 'library'
  const room = this.fullRoom()
  const source = isRecipes ? (room ? room.recipes || [] : this.local.dishes) : this.activeMenuDishes()
  const dish = source.find(item => item.id === dishId)
  if (!dish) return
  this.releaseCapture()
  this.draftDishId = ''
  this.ingredientsEdited = false
  this.editingDishVersion = dish.version
  this.editorRoomCode = room ? room.code : ''
  const photoRef = dish.photoRef || (mediaSync.isMediaRef(dish.photo) ? dish.photo : '')
  this.setData({
   editor: true,
   editingDishId: dish.id,
   editorTarget: isRecipes ? 'recipes' : 'menu',
   editorMode: 'text',
   draft: {
    title: dish.title || '',
    remark: dish.remark || '',
    notes: dish.notes || '',
    ...(dish.backendRecipeId ? { backendRecipeId: dish.backendRecipeId } : {}),
    ingredients: (dish.ingredients || []).map(item => ({
     ...item,
     rowId: item.rowId || id(),
     amount: item.amount ?? ''
    }))
   },
   photo: photoRef ? mediaSync.getCachedPath(photoRef) : dish.photo || '',
   photoRef,
   swipeOpen: '',
   editorMessage: ''
  })
 },
 switchEditorMode(event) {
  if (this.data.analyzing || this.data.saving || this.data.fridgeBusy) return
  const mode = event.currentTarget.dataset.mode === 'camera' ? 'camera' : 'text'
  if (mode === this.data.editorMode) return
  this.stopCameraPreview()
  this.clearCaptureSelection()
  const draft = this.captureDraft
  if (mode === 'text' && this.data.editorTarget === 'fridge' && draft?.table) {
   this.resetFocus(draft)
   draft.table = false
   draft.cropPromise = null
   if (this.fridgeCommit?.waitingForCrop) this.fridgeCommit = null
   this.setData({ tablePhoto: false, focusTight: false, photoTiming: '' })
  }
  if (mode === 'text' && draft?.encodeError) this.discardFailedPhoto()
  this.keepFridgeEdits()
  wx.hideKeyboard && wx.hideKeyboard()
  if (mode === 'camera') this.warmupCamera?.(this.data.editorTarget !== 'fridge')
  this.setData({ editorMode: mode, previewOnce: false, cameraDenied: false, editorMessage: '', fridgeMessage: '' })
 },
 discardFailedPhoto() {
  const draft = this.captureDraft
  if (!draft?.encodeError) return
  draft.encodeError = ''
  draft.nameOnly = true
  draft.sensor = draft.remember = null
  this.setData({ photoTiming: '已放弃照片，仅保存文字', editorMessage: '', fridgeMessage: '' })
 },
 switchToCameraMode() {
  this.switchEditorMode({ currentTarget: { dataset: { mode: 'camera' } } })
 },
 editFridgeText(event) {
  this.keepFridgeEdits()
  fridgeControls.editFridgeText.call(this, event)
 },
 editFridgeRemark(event) {
  this.keepFridgeEdits()
  fridgeControls.editFridgeRemark.call(this, event)
 },
 pickFridgeDate(event) {
  this.keepFridgeEdits()
  fridgeControls.pickFridgeDate.call(this, event)
 },
 appendFridgePreset(event) {
  if (this.data.fridgeBusy) return
  const food = String(event.currentTarget.dataset.food || '').trim()
  if (!food) return
  const current = this.data.fridgeText.trim()
  const parts = current ? current.split(/[、,，\n]+/).map(s => s.trim()).filter(Boolean) : []
  if (parts.includes(food)) return
  const next = current ? `${current}、${food}` : food
  this.keepFridgeEdits()
  this.setData({ fridgeText: next, fridgeMessage: '' })
 },
 async saveFridgeCapture() {
  if (this.captureSelection || this.fridgeCommit || this.data.fridgeBusy || this.data.roomBusy) return
  const session = this.captureDraft
  if (session?.table && !session.tap?.finish) {
   toast('请先点选照片中的物品，或取消选主体再保存')
   return
  }
  const commit = this.fridgeCommit = { waitingForCrop: !!session?.cropPromise }
  const scope = this.fridgeScope
  const seq = session?.focusSeq
  let activeDraft = session
  const current = () => this.fridgeCommit === commit && this.data.editor && this.data.editorTarget === 'fridge' &&
   scope === this.fridgeScope && !this.captureSelection && activeDraft === this.captureDraft &&
   !activeDraft?.table && session?.focusSeq === seq
  try {
   if (session?.cropPromise) {
    const result = await session.cropPromise.catch(() => null)
    commit.waitingForCrop = false
    if (result?.status !== 'ok' || !result.draft || result.draft === session || result.seq !== seq || !this.active) {
     if (result?.status === 'failed' && this.active && this.data.editor && this.data.editorTarget === 'fridge' &&
       session === this.captureDraft && session.table) {
      toast('请先点选照片中的物品，或取消选主体再保存')
     }
     return
    }
    activeDraft = result.draft
   }
   if (!current()) return
   this.keepFridgeEdits({ manual: false })
   this.stopPhotoScan()
   if (this.data.roomOffline && !await this.reconnectForSave()) return
   if (!current()) return
   if (!this.requireMenuEditor() || !this.canEditFridge()) return
   await this.persistFridgeCapture()
  } finally {
   if (this.fridgeCommit === commit) this.fridgeCommit = null
  }
 },
 async persistFridgeCapture() {
  this.keepFridgeEdits({ manual: false })
  const scope = this.fridgeScope
  const draft = this.captureDraft
  if (draft) draft.saveFrozen = true
  const current = () => this.fridgeScope === scope && this.captureDraft === draft
  if (this.data.editorMode === 'text' && draft?.encodeError) this.discardFailedPhoto()
  if (draft?.photoEncoding && (!await draft.encodePromise || !current())) return
  if (draft?.encodeError) return this.setData({ fridgeMessage: draft.encodeError })
  if (this.data.editingFridgeName) {
   if (await this.saveEditedFridgeItem() && current()) {
    this.releaseCapture({ keep: true })
    this.closeEditor()
    toast('已保存食材修改')
   }
   return
  }
  const candidateItems = [
   ...(this.data.fridgeCandidates || []).slice(0, 80),
   ...readFridgeText(this.data.fridgeText)
  ]
  const needsManualSafety = Boolean(draft?.manual || this.data.fridgeText.trim())
  const isUnverifiedItem = item => {
   const name = item?.name && String(item.name).trim()
   if (!name || draft?.household?.has(name) || this.householdNames?.has(name)) return false
   if (item.kind === '生活用品' || item.category === '生活用品') return false
   return review.describe(name).kind === '待分类'
  }
  const hasUnverifiedManual = () => needsManualSafety && candidateItems.some(isUnverifiedItem)
  const unverifiedManual = hasUnverifiedManual()
  const manualText = this.data.fridgeText.trim()
  let safetyCheckFailed = false
  if (draft && ((needsManualSafety && draft.analyze) || unverifiedManual || (draft.upload && !draft.ref)) &&
    !draft.nameOnly && candidateItems.length) {
   this.setData({ fridgeBusy: true })
   try {
    if (!draft.ref && draft.upload) await draft.upload
    if (current() && (needsManualSafety || unverifiedManual) && draft.analyze) {
     await photoRequest(draft.analyze, 2000)
    }
    if (current() && draft.ref && hasUnverifiedManual()) {
     const needsTextCheck = Boolean(manualText && draft.safetyText !== manualText)
     if ((!draft.analysis || needsTextCheck || draft.safetyState === 'failed') && !draft.analyze) {
      this.ensureFridgeSafetyAnalysis(draft, scope, manualText)
     }
     if (current() && draft.analyze) {
      await photoRequest(draft.analyze, 2000)
     }
    }
   } catch (_) {
    if (current() && (needsManualSafety || hasUnverifiedManual()) && draft.analyze) {
     return this.setData({ fridgeMessage: '正在核对物品分类，请稍后再保存。' })
    }
    safetyCheckFailed = true
   } finally { if (current()) this.setData({ fridgeBusy: false }) }
   if (!current()) return
  }
  if (draft && unverifiedManual && (draft.failed || draft.uploadError || draft.safetyState === 'failed' ||
    (!draft.analysis && draft.safetyState !== 'ok'))) safetyCheckFailed = true
  const mergedMap = new Map()
  const analysis = draft?.analysis
  const reviewed = [this.data.subject, analysis?.subject, ...candidateItems,
   ...[analysis?.ingredients, analysis?.items].flatMap(rows => Array.isArray(rows) ? rows : [])]
  const reviewNames = new Set(reviewed.filter(row => row?.status === 'review' || row?.rawStatus === 'review')
   .map(row => normalizeIngredients([row])[0]?.name))
  const detected = (this.data.fridgeCandidates || []).slice(0, 80).flatMap(row =>
   normalizeIngredients([row], 80).map(item => ({ ...item, ...mergeFridgeSafety(row) })))
  for (const item of [...detected, ...readFridgeText(this.data.fridgeText)]) {
   if (!item?.name) continue
   const existing = mergedMap.get(item.name)
   const chosen = existing?.amount && !item.amount ? existing : item
   const isHousehold = Boolean(draft?.household?.has(item.name) || this.householdNames?.has(item.name))
   const safety = isHousehold ? { kind: '生活用品', category: '生活用品' }
    : ((safetyCheckFailed || draft?.safetyState === 'failed') && isUnverifiedItem(item) ? { status: 'review' } : {})
   mergedMap.set(item.name, { ...chosen, ...mergeFridgeSafety(existing, item), ...safety,
    ...(reviewNames.has(item.name) ? { status: 'review' } : {}) })
  }
  const merged = [...mergedMap.values()]
  if (!merged.length) {
   return this.setData({
    fridgeMessage: '请填写要放入冰箱的物品，例如：花生酱 1 瓶。'
   })
  }
  const { fridgePhotoRef, fridgePhoto, fridgeRemark } = this.data
  const attachment = draft?.nameOnly ? '' : fridgePhotoRef || fridgePhoto
  if (await this.addFridgeItems(merged, attachment, fridgeRemark) && current()) {
   if (merged.length === 1 && draft?.remember) {
    try { draft.remember(merged[0].name) } catch (_) {}
   }
   this.releaseCapture({ keep: true })
   this.closeEditor()
   toast('已放入冰箱')
  }
 },
 closeEditor() {
  if (this.data.saving || this.data.fridgeBusy) return
  this.releaseCapture()
  this.householdNames = null
  this.draftDishId = ''
  this.ingredientsEdited = false
  const { todayKey, editorTarget, editingFridgeName } = this.data
  this.setData({
   editor: false, editingDishId: '', editorMode: 'text', cameraDenied: false, photo: '', photoRef: '',
   analyzing: false, fridgeBusy: false, processingPhoto: false,
   dishSearchQuery: '', dishSearchResults: [], dishSearchTotal: 0,
   ...(editorTarget === 'fridge' || editingFridgeName ? { ...fridgeDraft, fridgeStoredDate: todayKey, fridgeDateLabel: this.fridgeDateLabel(todayKey, todayKey) } : {}),
   editingFridgeName: '', fridgePhotoRef: '', fridgeRemark: '', editorMessage: '', fridgeMessage: ''
  })
  this.finishEditor()
 },
 finishEditor() {
  this.consumeSnapshot()
  if (this.pendingAgentDelta) {
   this.pendingAgentDelta = false
   this.applyPendingAgentDelta()
  }
  this.finishView()
 },
 editDishSearch(event) {
  const dishSearchQuery = event.detail.value
  const { total, results } = searchRecommendRecipes(dishSearchQuery)
  this.setData({ dishSearchQuery, dishSearchResults: results, dishSearchTotal: total, editorMessage: '' })
 },
 pickDishSearchTerm(event) {
  this.editDishSearch({ detail: { value: event.currentTarget.dataset.term } })
 },
 clearDishSearch() {
  this.setData({ dishSearchQuery: '', dishSearchResults: [], dishSearchTotal: 0 })
 },
 fillDishFromSearch(event) {
  if (this.data.analyzing || this.data.saving) return
  const recipe = cookbook.searchRecipes.find(item => item.id === event.currentTarget.dataset.id)
  if (!recipe) return
  const { photo, ...draft } = recipeToDraftData(recipe)
  this.releaseCapture()
  this.setData({
   draft, photo, photoRef: '', editorMessage: '',
   dishSearchQuery: '', dishSearchResults: [], dishSearchTotal: 0
  })
  if (event.quick) return this.saveDish()
  toast(`已填入「${recipe.title}」，可补充备注后保存`)
 },
 quickAddDishFromSearch(event) {
  if (!this.data.roomBusy) return this.fillDishFromSearch({ currentTarget: event.currentTarget, quick: true })
 },
 submitQuickDish(event) {
  if (!this.data.editor || this.data.editorTarget === 'fridge' || this.data.saving || this.data.analyzing) return
  this.setData({ 'draft.title': event.detail.value })
  return this.saveDish()
 },
 stopTap() {},
 clearCaptureSelection() {
  if (this.captureSelection?.timer != null) clearTimeout(this.captureSelection.timer)
  this.captureSelection = null
  if (this.data.shutterPending) this.setData({ shutterPending: false, shutterHint: '', shutterSticker: '' })
 },
 onCameraError() {
  this.stopCameraPreview()
  this.clearCaptureSelection()
  this.setData({ cameraDenied: true })
 },
 captureWithCamera() {
  if (this.data.cameraDenied) return this.choosePhoto(['camera'])
  return this.captureImage(({ success, fail }) => wx.createCameraContext().takePhoto({
   quality: 'normal',
   success: ({ tempImagePath }) => success(tempImagePath),
   fail: () => fail('CAMERA_ERROR')
  }), { inlineCamera: true })
 },
 localNamesOnly() {
  return false
 },
 chooseFromAlbum() {
  this.choosePhoto(['album'])
 },
 choosePhoto(sourceType, opts = {}) {
  if (this.data.editor) this.warmupCamera?.(this.data.editorTarget !== 'fridge')
  this.captureImage(callbacks => this.selectImage({
   ...callbacks, original: true, sourceType: Array.isArray(sourceType) ? sourceType : ['album', 'camera']
  }), opts)
 },
 replaceFridgePhoto() {
  this.choosePhoto(['album', 'camera'], { preserveManual: true })
 },
 captureImage(select, { inlineCamera = false, preserveManual = false } = {}) {
  const fridge = this.data.editorTarget === 'fridge'
  if (this.data.room && !this.data.room.canEdit) return toast(rooms.READ_ONLY)
  if (!this.data.editor || this.captureSelection || this.data.photoEncoding || this.data.saving || this.data.analyzing || (fridge && this.data.fridgeBusy)) return
  const started = Date.now()
  const watch = this.frameWatch
  const afterZoom = sample => this.zoomSettledAt == null || sample?.at > this.zoomSettledAt + 120
  const canFreeze = inlineCamera && watch && !this.zoomPending && afterZoom({ at: started }) &&
   watch.scope === this.fridgeScope && (watch.target == null || watch.target === this.data.editorTarget) &&
   !this.data.editingDishId && !this.data.editingFridgeName
  const current = canFreeze && watch?.tracker?.current?.()
  const fresh = canFreeze && watch?.tracker?.grabFresh?.(260)
  const jpegOk = watch?.jpegReady !== false
  let trusted = afterZoom(current) && (!current?.sample || Boolean(fresh?.sample)) && reusablePreview(current, fresh, started)
  let preview = trusted && this.data.cameraHint ? current : null
  const snapshot = canFreeze && jpegOk && (!current || trusted) && watch?.tracker?.snapshot?.()
  const jpegReady = () => watch.jpegReady ?? (watch.jpegReady = canEncodeJpeg())
  if (snapshot && current && !reusablePreview(current, snapshot, started)) {
   trusted = false
   preview = null
  }
  if (snapshot && afterZoom(snapshot) && (current ? trusted : reusablePreview(snapshot, null, started)) &&
    (snapshot.deferredEncode ? jpegReady() : snapshot.jpeg) &&
    (snapshot.reviewed || snapshot.match?.table || snapshot.match?.name)) {
   return this.captureFrame(snapshot, started)
  }
  if (fresh && jpegOk && afterZoom(fresh) && (!fresh.encodeJpeg || jpegReady())) {
   const verified = fresh.verified === true && trusted
   const shot = { at: fresh.at, view: fresh.view, verified,
    match: verified ? fresh.match : null, remember: verified ? fresh.remember : null }
   if (fresh.encodeJpeg) {
    let sticker = '', makeSticker = null
    if (!verified && fresh.view) {
     try {
      const recognize = watch.recognizeFrozenFrame || require('../../dishmodel/classifier').recognizeFrozenFrame
      const result = recognize?.(fresh.view, { fridge, dish: !fridge })
      shot.match = result?.match || (result?.name ? result : null)
      if (typeof result?.sticker === 'function') makeSticker = result.sticker
      else sticker = result?.sticker || ''
     } catch (_) {}
    }
    if (!sticker && !makeSticker && (!current || verified)) makeSticker = fresh.sticker
    const deferredEncode = () => {
     if (makeSticker && !this.data.localSticker && this.captureDraft?.frameAt === fresh.at) {
      try {
       const rendered = makeSticker()
       if (rendered && this.captureDraft?.frameAt === fresh.at) this.setData(stickerData(rendered))
      } catch (_) {}
     }
     return fresh.encodeJpeg()
    }
    return this.captureFrame({ ...shot, sticker, deferredEncode }, started)
   }
   const encoded = fresh.encode?.()
   if (encoded?.jpeg) return this.captureFrame({ ...shot, jpeg: encoded.jpeg, sticker: current && !verified ? '' : encoded.sticker }, started)
  }
  const selection = this.captureSelection = { started, inlineCamera }
  if (inlineCamera) this.setData({ shutterPending: true, shutterHint: preview?.match?.name || '',
   shutterSticker: preview?.shot?.sticker || '' })
  this.stopCameraPreview()
  if (inlineCamera) selection.timer = setTimeout(() => {
   if (this.captureSelection !== selection) return
   this.onCameraError()
   this.choosePhoto(['camera'])
  }, 5000)
  const message = fridge ? 'fridgeMessage' : 'editorMessage'
  const callbacks = {
   success: photo => {
    if (this.captureSelection !== selection || this.data.saving || (fridge && this.data.fridgeBusy)) {
     if (this.captureSelection === selection) this.clearCaptureSelection()
     if (photo !== this.captureDraft?.path) mediaSync.removeTempFile(photo)
     return
    }
    this.clearCaptureSelection()
    if (!photo) return this.onCameraReady()
    const keepManual = Boolean(preserveManual && fridge)
    const keptHousehold = keepManual ? retainedHousehold({ household: new Set([...(this.householdNames || []), ...(this.captureDraft?.household || [])]) }, this.data) : null
    if (!keepManual && !this.data.fridgeText?.trim() && !this.data.fridgeCandidates?.length) this.householdNames = null
    this.releaseCapture({ nextPath: photo, keepCandidates: keepManual })
    if (keptHousehold?.size) this.householdNames = new Set(keptHousehold)
    const ready = Date.now()
    this.captureDraft = { path: photo, preview, nameOnly: false, ready, started: inlineCamera ? selection.started : ready,
     frame: false, manual: keepManual, ...(keptHousehold?.size ? { household: keptHousehold } : {}) }
    this.setData({
     captureTime: this.captureDraft.started, framePhoto: false, cloudPhoto: false,
     localPhoto: !this.data.backendConfigured, hasOriginal: true, previewChecked: false, photoTiming: '', photoBreakdown: '',
     ...(fridge ? { fridgePhoto: photo, fridgePhotoRef: '', fridgeMessage: '' }
      : { photo, photoRef: '', editorMessage: '' })
    })
    if (keepManual) {
     if (this.data.backendConfigured) return this.cutoutCapture(photo).catch(() => {})
     return
    }
    if (this.data.backendConfigured) return this.processCapture(photo)
    if (!this.data.editingFridgeName) return this.scanLocalPhoto(photo)
   },
   fail: error => {
    if (this.captureSelection !== selection) return
    if (error === 'CAMERA_ERROR') return this.onCameraError()
    this.clearCaptureSelection()
    if (error) this.setData({ [message]: error })
    this.onCameraReady()
   }
  }
  try { return select(callbacks) } catch (_) { callbacks.fail('无法打开相机或相册，请检查微信权限。') }
 },
 captureFrame(snapshot, started) {
  const fridge = this.data.editorTarget === 'fridge'
  const precomputed = snapshot.verified !== false && !!(snapshot.match?.name || snapshot.match?.table)
  const raw = snapshot.match || {}
  const match = raw.name && !raw.table ? { ...raw, kind: raw.kind || '食物' } : null
  if (match) delete match.mask
  const subject = fridge ? fridgeSubject(this, match) : recipeSubject(match, true)
  const cloudSync = Boolean(this.data.backendConfigured && !raw.table)
  const photoEncoding = typeof snapshot.deferredEncode === 'function'
  const path = photoEncoding ? '' : snapshot.jpeg
  if (!this.data.fridgeText?.trim() && !this.data.fridgeCandidates?.length) this.householdNames = null
  this.releaseCapture()
  const draft = this.captureDraft = {
   path, frame: true, precomputed, started, ready: Date.now(), nameOnly: false, frameAt: snapshot.at,
   remember: precomputed ? snapshot.remember : null, dishMatch: fridge ? null : subject, table: !!raw.table,
   sensor: precomputed ? null : snapshot.view, precomputedSource: raw.source || '', photoEncoding
  }
  const localTiming = (precomputed ? '本机快识 · ' : '本机预览 · ') + photoDuration(started)
  const commitFridge = fridge && precomputed && subject && !((subject.source === 'pantry' || subject.source === 'vegetable') && subject.tentative)
  const patch = {
   localPhoto: true, hasOriginal: !!path, photoEncoding, previewChecked: false, photoBreakdown: '',
   captureTime: started, cloudPhoto: false, ...stickerData(snapshot.sticker), subject, framePhoto: true,
   tablePhoto: !!raw.table && !!path,
   photoTiming: photoEncoding ? localTiming + '，正在生成照片…' : raw.table ? '拍到了多道菜，点照片里想识别的那一道' :
    cloudSync ? localTiming + '，云端同步抠图和核对中…' : localTiming + '，请核对',
   ...(fridge ? { fridgePhoto: path, fridgePhotoRef: '', fridgeMessage: '', fridgeCandidates: commitFridge ? candidates([subject]) : [] }
    : { photo: path, photoRef: '', editorMessage: '', dishPicks: subject ? this.suggestedIngredients(subject) : [] })
  }
  const reviewPhoto = () => {
   if (draft.manual || draft.saveFrozen) {
    if (cloudSync) return this.cutoutCapture(draft.path).catch(() => {})
   } else if (cloudSync) return this.processCapture(draft.path, { precomputedLocal: precomputed })
   else if (!precomputed) return this.scanLocalPhoto(draft.path)
  }
  if (photoEncoding) draft.encodePromise = new Promise(resolve => { draft.finishEncode = resolve })
  this.setData(patch, () => {
   if (draft !== this.captureDraft) return
   if (subject) this.markFirstResult(draft)
   else this.showPhotoTimes(draft)
   if (!photoEncoding) return
   setTimeout(async () => {
    if (draft !== this.captureDraft) return
    let jpeg
    try { jpeg = await snapshot.deferredEncode() } catch (_) {}
    if (draft !== this.captureDraft) return
    draft.photoEncoding = false
    if (!jpeg) {
     draft.table = false
     draft.encodeError = '照片编码失败，请重拍，或' + (this.data.editorMode === 'text' ? '再次保存以' : '切到「输入」以') + '放弃照片，仅保存文字'
     this.setData({ photoEncoding: false, tablePhoto: false, hasOriginal: false, localSticker: '',
      processingPhoto: false, framePhoto: false, localPhoto: false, photoBreakdown: '',
      photoTiming: draft.encodeError, [fridge ? 'fridgeMessage' : 'editorMessage']: draft.encodeError })
     draft.finishEncode('')
     return
    }
    draft.path = jpeg
    this.setData({ [fridge ? 'fridgePhoto' : 'photo']: jpeg, photoEncoding: false, hasOriginal: true,
     tablePhoto: draft.table, photoTiming: draft.table ? '拍到了多道菜，点照片里想识别的那一道' :
      draft.manual ? '' : localTiming + (cloudSync ? '，云端同步抠图和核对中…' : '，请核对') })
    reviewPhoto()
    draft.finishEncode(jpeg)
   }, 0)
  })
  return photoEncoding ? draft.encodePromise : reviewPhoto()
 },
 selectImage({ success, fail, sourceType = ['album', 'camera'], original = false }) {
  wx.chooseMedia({
   count: 1,
   mediaType: ['image'],
   sourceType,
   sizeType: [original ? 'original' : 'compressed'],
   success: result => {
    const photo = result.tempFiles?.[0]
    if (!photo) return fail('')
    if (!original && !this.localNamesOnly() && photo.size > 6 * 1024 * 1024) {
     mediaSync.removeTempFile(photo.tempFilePath)
     fail('这张照片超过 6 MB，请换一张。')
     return
    }
    success(photo.tempFilePath)
   },
   fail: error => {
    fail(error.errMsg?.includes('cancel') ? '' : '无法打开相机或相册，请检查微信权限。')
   }
  })
 },
 removePhoto() {
  if (this.data.editorTarget === 'fridge') return this.clearFridgePhoto()
  if (this.data.analyzing || this.data.saving) return
  this.releaseCapture()
  this.photoRemoved = true
  this.setData({ photo: '', photoRef: '', editorMessage: '' })
 },
 retakePhoto() {
  if (this.data.saving || this.data.analyzing || this.data.fridgeBusy) return
  this.removePhoto()
  this.photoRemoved = false
  this.switchToCameraMode()
 },
 editedPhotoFields(photo) {
  if (this.photoRemoved) return { photo: '' }
  return this.captureDraft && photo != null ? { photo } : {}
 },
 suggestedIngredients(subject) {
  const titleOnly = subject.source === 'dish' || subject.tentative || subject.alternatives?.length
  const entries = Array.isArray(subject.items) ? subject.items : titleOnly ? [] : [subject]
  const known = new Set(this.data.draft.ingredients.map(row => row.name.trim()))
  const source = subject.source === 'dish' ? '相似菜品' : '本机识别'
  return candidates(entries).filter(row => !known.has(row.name) && row.category !== '生活用品')
   .map(row => ({ ...row, source }))
 },
 markFirstResult(draft) {
  if (!draft || draft !== this.captureDraft || draft.firstShown || draft.ready == null) return
  draft.firstShown = Date.now()
  this.showPhotoTimes(draft)
 },
 showPhotoTimes(draft) {
  if (!draft || draft !== this.captureDraft || draft.ready == null) return
  const parts = []
  if (draft.focus) {
   if (draft.focus.shown) parts.push('点选识别 ' + (draft.focus.shown - draft.focus.started) + ' ms')
   if (draft.focus.cloudMs != null) parts.push('选区快识 ' + draft.focus.cloudMs + ' ms')
   return this.setData({ photoBreakdown: parts.join(' · ') })
  }
  if (draft.frame) parts.push('取景帧距快门 ' + Math.max(0, draft.started - draft.frameAt) + ' ms')
  else if (draft.ready > draft.started) parts.push('拍摄 ' + (draft.ready - draft.started) + ' ms')
  if (draft.firstShown) parts.push('首个建议 ' + (draft.firstShown - draft.started) + ' ms')
  if (draft.stickerShown) parts.push('本机抠图预览 ' + (draft.stickerShown - draft.started) + ' ms')
  if (draft.previewShown) parts.push('抠图显示 ' + (draft.previewShown - draft.started) + ' ms')
  if (draft.cloudShown) parts.push('云端结果 ' + (draft.cloudShown - draft.started) + ' ms')
  if (parts.length) {
   const kernels = require('../../utils/vision-kernels')
   const engine = !kernels.active() ? 'JS 兼容模式' : kernels.vocabActive() ? 'SIMD 可用' : '词表 JS 回退'
   this.setData({ photoBreakdown: parts.concat(engine).join(' · ') })
  }
 },
 onPhotoLoaded(event) {
  const draft = this.captureDraft
  if (!draft || !this.data.editor || this.data.showFrameSource || this.data.tablePhoto ||
    event.currentTarget.dataset.capture !== this.data.captureTime) return
  const local = !!this.data.localSticker
  if (event.currentTarget.dataset.layer !== (local ? 'local' : draft.cutout && draft.ref ? 'cloud' : 'original')) return
  if (local && !draft.stickerShown) draft.stickerShown = Date.now()
  else if (!local && draft.cutout && draft.ref && !draft.previewShown && !draft.table) draft.previewShown = Date.now()
  else return
  this.showPhotoTimes(draft)
 },
 chooseDishArea() {
  const draft = this.captureDraft
  const fridge = this.data.editorTarget === 'fridge'
  const source = draft?.path || draft?.saved
  if (!source || this.data.photoEncoding || this.data.saving || this.data.fridgeBusy || (fridge ? this.data.editingFridgeName : this.data.editingDishId)) return
  const keepManual = fridge && Boolean(draft.manual || this.photoScan?.manual || this.data.fridgeText.trim())
  this.stopDishAnalysis({ manual: false })
  this.stopPhotoScan()
  draft.table = true
  draft.manual = keepManual
  draft.remember = draft.dishMatch = null
  if (fridge) draft.fridgeScan = null
  this.setData({
   tablePhoto: true, [fridge ? 'fridgePhoto' : 'photo']: source, localSticker: '', showFrameSource: false,
   focusReady: false, subject: null, dishPicks: [],
   ...(fridge && !keepManual ? { fridgeCandidates: [], fridgeAlternatives: [] } : {}),
   photoTiming: fridge ? '点照片里想识别的主体，自动放大抠图' : '点照片里想识别的那一道', photoBreakdown: ''
  })
 },
 resetFocus(session) {
  session.tap?.finish?.()
  this.stopDishAnalysis()
  this.stopPhotoScan()
  session.focusSeq = (session.focusSeq || 0) + 1
  session.focus = session.dishMatch = session.previewResult = session.focusPath = session.remember = null
  this.setData({ focusReady: false, previewChecked: false, subject: null, dishPicks: [], photoBreakdown: '',
   captureTime: Math.max(Date.now(), this.data.captureTime + 1), editorMessage: '', fridgeMessage: '' })
 },
 toggleFocusTight() {
  if (!this.captureDraft?.table || !this.data.tablePhoto || this.data.saving || this.data.fridgeBusy) return
  this.resetFocus(this.captureDraft)
  this.setData({ focusTight: !this.data.focusTight, photoTiming: '请重新点选主体' })
 },
 cutoutFocusedDish() {
  const session = this.captureDraft
  if (!session?.table || !this.data.tablePhoto || !session.focusPath || this.data.saving || this.data.editorTarget === 'fridge') return
  return this.commitCrop(session.focusPath)
 },
 commitCrop(crop, tap) {
  const fridge = this.data.editorTarget === 'fridge'
  const manual = fridge && Boolean(this.captureDraft?.manual || this.photoScan?.manual || this.data.fridgeText.trim())
  const combined = new Set([...(this.householdNames || []), ...(this.captureDraft?.household || [])])
  const household = manual && retainedHousehold({ household: combined }, this.data)
  const started = Math.max(Date.now(), this.data.captureTime + 1)
  this.releaseCapture({ nextPath: crop, keepCandidates: manual, cropTap: tap })
  this.householdNames = household?.size ? new Set(household) : null
  const draft = this.captureDraft = { path: crop, started, ready: started, table: false, manual }
  if (household?.size) draft.household = household
  this.setData({
   captureTime: started, hasOriginal: true, previewChecked: false, editorMessage: '', fridgeMessage: '',
   ...(fridge ? { fridgePhoto: crop, fridgePhotoRef: '' } : { photo: crop, photoRef: '' })
  })
  tap?.finish?.('ok', draft)
  if (manual) {
   if (this.data.backendConfigured) return this.cutoutCapture(crop).catch(() => {})
   return
  }
  if (this.data.backendConfigured) return this.processCapture(crop)
  return this.scanLocalPhoto(crop, null, true)
 },
 focusDish(event) {
  const session = this.captureDraft
  const fridge = this.data.editorTarget === 'fridge'
  const point = event.changedTouches?.[0] || event.touches?.[0] || event.detail
  if (!session?.table || !this.data.tablePhoto || this.data.photoEncoding || !point || this.data.saving ||
    (fridge && this.data.fridgeBusy) || !this.active) return
  const source = session.path || session.saved
  if (!source) return
  this.resetFocus(session)
  const scope = this.fridgeScope
  const token = session.tap = { started: Date.now(), seq: session.focusSeq }
  if (fridge) {
   const cropPromise = session.cropPromise = new Promise(resolve => {
    const timer = setTimeout(() => token.finish('failed'), 5000)
    token.finish = (status = 'canceled', draft = null) => {
     clearTimeout(timer)
     token.finish = null
     if (session.cropPromise === cropPromise && status !== 'ok') session.cropPromise = null
     resolve({ status, draft, seq: token.seq })
    }
   })
  }
  const current = () => this.active && this.data.editor && session === this.captureDraft &&
   (!fridge || (scope === this.fridgeScope && this.data.editorTarget === 'fridge')) &&
   session.tap === token && session.focusSeq === token.seq && session.table && this.data.tablePhoto &&
   !this.captureSelection && !this.data.saving && !this.data.fridgeBusy
  this.createSelectorQuery().select('.capture-photo-preview').boundingClientRect(rect => {
   if (!current() || (fridge && !token.finish)) return token.finish?.()
   if (!rect) return token.finish?.('failed')
   const focus = {
    x: (point.clientX ?? point.x) - rect.left,
    y: (point.clientY ?? point.y) - rect.top,
    w: rect.width, h: rect.height,
    ...(this.data.focusTight ? { tight: true } : {})
   }
   session.focus = token
   const finish = () => token.finish?.(current() ? 'failed' : 'canceled')
   Promise.resolve(this.scanLocalPhoto(source, null, true, focus)).then(finish, finish)
  }).exec()
 },
 onStickerError(event) {
  const layer = event?.currentTarget?.dataset?.layer
  if (event?.currentTarget && event.currentTarget.dataset.capture !== this.data.captureTime) return
  if (layer === 'local' || (!layer && this.data.localSticker)) {
   if (this.data.localSticker) this.setData({ localSticker: '', showFrameSource: false })
   return
  }
  if (layer === 'cloud') {
   const draft = this.captureDraft
   const fridge = this.data.editorTarget === 'fridge'
   const fallback = draft?.path || draft?.saved || ''
   const patch = { cloudPhoto: false, ...(draft?.localPng ? { localSticker: draft.localPng } : {}) }
   if (fallback) patch[fridge ? 'fridgePhoto' : 'photo'] = fallback
   this.setData(patch)
  }
 },
 retryLocalPhoto() {
  if (this.data.fridgeBusy || this.data.analyzing || this.data.saving || this.photoScan) return
  const path = this.captureDraft?.path || this.captureDraft?.saved
  if (path && !this.data.fridgeCandidates.length) return this.scanLocalPhoto(path, null, true)
 },
 async scanLocalPhoto(photo, concurrent = null, thorough = false, focus = null) {
  this.stopPhotoScan()
  const fridge = this.data.editorTarget === 'fridge'
  const scope = this.fridgeScope
  const draft = this.captureDraft
  const started = thorough ? Date.now() : concurrent?.started ?? draft?.started ?? Date.now()
  const scan = this.photoScan = { concurrent, region: draft?.focus }
  const stopped = new Promise(resolve => { scan.stop = resolve })
  scan.timer = setTimeout(() => {
   if (this.photoScan !== scan) return
   this.stopPhotoScan()
   if (!concurrent) this.setData({ photoTiming: '本机识别超时，可手动填写或重拍' })
  }, 5000)
  if (!concurrent) this.setData({ processingPhoto: true, localPhoto: true, photoTiming: '正在本机识别…' })
  try {
   const cancelled = () => this.photoScan !== scan || this.captureDraft !== draft || (fridge && this.fridgeScope !== scope) ||
    (!!focus && (!this.data.tablePhoto || !draft?.table || draft.focusSeq !== scan.region?.seq || draft.tap !== scan.region))
   let sticker, stickerDone = false
   const options = {
    fridge, dish: !fridge, scope, cancelled, focus, sensor: !focus && draft?.sensor,
    get preview() { return !focus && reusablePreview(draft?.preview) ? draft.preview : null },
    onFocus: jpeg => {
     if (!focus || !jpeg || !draft || cancelled() || this.data.saving || this.data.fridgeBusy) return
     if (fridge) {
      if (!scan.region?.finish || !this.active || !this.data.editor || this.data.editorTarget !== 'fridge' || this.captureSelection) return
      return this.commitCrop(jpeg, scan.region)
     }
     draft.focusPath = jpeg
     this.setData({ focusReady: true })
    },
    recipes: !fridge && this.data.recipeLibrary,
    onSticker: draft && !focus ? draw => {
     sticker = draw
     if (draw?.early && !stickerDone && !cancelled() && this.active && !this.data.fridgeBusy &&
       !draft.ref && !draft.table && !this.data.localSticker && !this.data.showFrameSource) {
      try {
       const instant = draw() || ''
       if (instant) {
        stickerDone = true
        this.setData(stickerData(instant))
       }
      } catch (_) {}
     }
    } : null,
    quickOnly: Boolean(fridge && this.data.backendConfigured && !thorough),
    fastPantry: Boolean(fridge && this.data.backendConfigured && !thorough),
    onFeatures: remember => { if (draft && !cancelled()) draft.remember = remember }
   }
   if (!focus && draft?.preview?.sample && !draft.sensor &&
     typeof wx !== 'undefined' && typeof wx.createOffscreenCanvas === 'function') {
    const matched = await Promise.race([verifyPhotoCenter(photo, draft.preview.sample), stopped.then(() => false)])
    if (cancelled()) return
    if (!matched) draft.preview = null
   }
   if (draft) draft.sensor = null
   const result = await Promise.race([readSubject(photo, options), stopped])
   if (cancelled()) return
   if (concurrent && fridge && this.captureDraft?.fridgeScan !== concurrent) return
   if (result?.outside) return this.setData({ photoTiming: '请点照片内的菜品中心' })
   if (focus && (result?.cropFailed || !draft.focusPath)) {
    return this.setData({ focusReady: false, photoTiming: '选区图片生成失败或过大，请重新点选或重拍' })
   }
   if (draft && !fridge && result?.table) {
    if (draft.analysis?.subject || draft.analysis?.ingredients?.length ||
      (concurrent?.cloudDone && (this.data.subject || this.data.cloudPhoto))) return
    draft.table = true
    draft.remember = draft.dishMatch = null
    this.setData({ tablePhoto: true, photo: draft.path || draft.saved, localSticker: '', processingPhoto: false,
     subject: null, dishPicks: [], photoTiming: '拍到了多道菜，点照片里想识别的那一道' })
    return
   }
   const prediction = fridge ? fridgeSubject(this, result) : recipeSubject(result, true)
   if (typeof prediction?.name !== 'string' || !prediction.name.trim()) {
    let previewSticker = ''
    if (!stickerDone && sticker?.fast && this.captureDraft === draft && this.active && !this.data.fridgeBusy &&
      !draft?.ref && !draft?.table && !this.data.localSticker && !this.data.showFrameSource) {
     try { previewSticker = sticker() || '' } catch (_) {}
    }
    if (previewSticker) {
     this.setData({
      ...stickerData(previewSticker),
      ...(!concurrent ? { photoTiming: focus ? '这道菜没看清，点另一处试试' : !fridge && draft?.nameOnly ? '本机没有可靠候选，可用这张照片试试云端快识' : '本机未看清，可手动填写或重拍' } : {})
     })
    } else if (!concurrent) {
     this.setData({ photoTiming: focus ? '这道菜没看清，点另一处试试' : !fridge && draft?.nameOnly ? '本机没有可靠候选，可用这张照片试试云端快识' : '本机未看清，可手动填写或重拍' })
    }
    return
   }
   const confirmed = prediction.source === 'confirmed' && review.describe(prediction.name)
   const subject = confirmed?.kind === '生活用品' ? { ...prediction, ...confirmed }
    : prediction.source === 'stock' ? { ...prediction, tip: '和当前冰箱里的照片相似，请核对名称和数量。' } : prediction
   const rows = fridge ? candidates([subject]) : []
   if (concurrent && fridge && !rows.length) {
    if (subject.kind === '宠物') concurrent.pet = subject
    return
   }
   const source = subject.source === 'stock' ? '相似库存' : subject.source === 'confirmed' ? '上次确认' : '本机识别'
   const timing = (focus ? '所选区域' : source) + ' · ' + photoDuration(started)
   if (concurrent) {
    concurrent.localTiming = timing
    if (fridge && (['confirmed', 'stock', 'grocery', 'package'].includes(subject.source) ||
      (subject.source === 'pantry' && !subject.tentative))) {
     concurrent.localChoice = rows[0]
     concurrent.confirmed = subject.source === 'confirmed'
    }
    if (concurrent.cloudChoice) return
   }
   const dishPicks = !fridge && subject.kind === '食物' ? this.suggestedIngredients(subject) : []
   if (draft && !fridge) {
    draft.dishMatch = subject
    if (concurrent?.cloudDone) return
   }
   let localSticker = ''
   const allowSticker = fridge || subject.kind === '食物' || subject.kind === '生活用品'
   if (!stickerDone && sticker?.fast && this.captureDraft === draft && this.active && !this.data.fridgeBusy &&
     !draft.ref && !draft.table && !this.data.showFrameSource && allowSticker) {
    stickerDone = true
    try { localSticker = sticker() || '' } catch (_) {   }
   }
   const commitFridge = fridge && !scan.manual && !this.data.editingFridgeName && !((subject.source === 'pantry' || subject.source === 'vegetable') && subject.tentative)
   this.setData({
    processingPhoto: false, localPhoto: true,
    ...(!allowSticker ? stickerData('') : localSticker ? stickerData(localSticker) : {}),
    photoTiming: concurrent && !concurrent.cloudDone
     ? timing + (fridge ? '，可先编辑 · 云端识别中…' : '，可先编辑 · 云端抠图和识别中…') : timing,
    subject,
    ...(commitFridge ? { fridgeCandidates: rows } : {}),
    dishPicks
   }, () => {
    if (focus) {
     if (draft !== this.captureDraft || !scan.region || draft.focus !== scan.region) return
     scan.region.shown = Date.now()
     this.showPhotoTimes(draft)
    } else this.markFirstResult(draft)
    if (stickerDone || !sticker || this.captureDraft !== draft || !allowSticker) return
    setTimeout(() => {
     if (this.captureDraft !== draft || !this.active || this.data.fridgeBusy || draft.ref || draft.table || this.data.showFrameSource) return
     try {
      const png = sticker()
      if (png && !draft.table) this.setData(stickerData(png))
     } catch (_) {   }
    }, 0)
   })
  } finally {
   if (this.photoScan === scan) this.stopPhotoScan()
   if (focus && draft && draft === this.captureDraft && draft.pendingCloudPreview &&
     draft.pendingCloudPreview.seq === (draft.focusSeq || 0) && draft.focusPath) {
    draft.pendingCloudPreview = null
    void this.previewCloudDish()
   }
  }
 },
 stopPhotoScan() {
  const scan = this.photoScan
  if (!scan) return
  this.photoScan = null
  clearTimeout(scan.timer)
  scan.stop()
  if (!scan.concurrent && this.data.processingPhoto) this.setData({ processingPhoto: false })
 },
 releaseCapture({ keep = false, nextPath = '', keepCandidates = false, cropTap = null } = {}) {
  if (!cropTap) {
   this.captureDraft?.tap?.finish?.()
   this.fridgeCommit = null
  }
  if (this.data.previewOnce) this.setData({ previewOnce: false })
  this.stopCameraPreview()
  this.stopPhotoScan()
  this.photoRemoved = false
  this.stopDishAnalysis()
  if (this.captureDraft || this.data.analyzing || this.data.photoTiming || this.data.subject || this.data.dishPicks?.length || this.data.fridgeCandidates?.length) {
   this.setData({
    processingPhoto: false, analyzing: false, localPhoto: false, hasOriginal: false, photoEncoding: false,
    photoTiming: '', photoBreakdown: '', localSticker: '', stickerHasShadow: false, framePhoto: false, tablePhoto: false,
    showFrameSource: false, focusReady: false, focusTight: false, cloudPhoto: false, captureTime: 0,
    cameraZoom: 1,
    subject: null, dishPicks: [], fridgeAlternatives: [], ...(keepCandidates ? {} : { fridgeCandidates: [] })
   })
  }
  this.clearCaptureSelection()
  const draft = this.captureDraft
  this.captureDraft = null
  if (!draft) return
  if (draft.photoEncoding) draft.finishEncode('')
  if (draft.path && draft.path !== nextPath) mediaSync.removeTempFile(draft.path)
  if ((!keep || draft.ref) && draft.saved && draft.saved !== nextPath) wx.getFileSystemManager().unlink({ filePath: draft.saved, fail() {} })
 },
 async saveCapturePhoto(photo, room = this.data.room) {
  this.keepFridgeEdits({ manual: false })
  const draft = this.captureDraft
  if (draft?.photoEncoding) {
   photo = await draft.encodePromise
   if (!photo || draft !== this.captureDraft) throw Error(draft.encodeError || '拍摄已取消')
  }
  if (draft?.encodeError) throw Error(draft.encodeError)
  const fridge = this.data.editorTarget === 'fridge'
  const ref = fridge ? this.data.fridgePhotoRef : this.data.photoRef
  if (draft?.nameOnly) return ''
  if (ref || mediaSync.isMediaRef(photo)) return ref || photo
  const remoteEnabled = this.data.backendConfigured
  const cloudRecord = (fridge ? this.usesCloudFridge() : room && this.data.editorTarget !== 'planner') && rooms.isRemoteEnabled()
  const editing = fridge ? this.data.editingFridgeName : this.data.editingDishId
  if (!draft && editing) return photo
  if (draft && this.data.processingPhoto) {
   draft.skipAnalysis = true
   this.setData({ processingPhoto: false, photoTiming: '' })
  }
  const hadPendingUpload = Boolean(draft?.upload)
  if (hadPendingUpload || (remoteEnabled && draft && !draft.failed)) {
   try {
    return await this.cutoutCapture(photo)
   } catch (error) {
    if (draft !== this.captureDraft) throw error
   }
  } else if (remoteEnabled && draft && draft.failed && (cloudRecord || editing) && !hadPendingUpload) {
   if (!draft.retryAllowed) {
    draft.retryAllowed = true
   } else {
    try {
     return await this.cutoutCapture(photo)
    } catch (error) {
     if (draft !== this.captureDraft) throw error
    }
   }
  }
  const key = fridge ? 'fridgePhoto' : 'photo'
  const saved = draft?.saved || await mediaSync.savePhoto(photo, remoteEnabled && !draft?.failed, { removeBg: true })
  if (mediaSync.isUserMediaRef(saved)) return saved
  if (!saved || (draft?.path === photo && saved === photo) || /^(?:wxfile:\/\/tmp[_/]|https?:\/\/tmp\/|\/tmp\/)/.test(saved)) {
   throw new Error('无法保存照片，请重试或移除照片。')
  }
  if (draft?.path === photo) {
   mediaSync.removeTempFile(photo)
   draft.path = ''
   draft.saved = saved
   if (draft === this.captureDraft) this.setData({ [key]: saved })
   else wx.getFileSystemManager().unlink({ filePath: saved, fail() {} })
  }
  if (draft && (cloudRecord || (editing && draft.failed))) {
   throw new Error('照片暂存本机，请联网后重试，或移除照片后保存文字。')
  }
  return saved
 },
 editDraft(event) {
  this.stopDishAnalysis()
  this.setData({ ['draft.' + event.currentTarget.dataset.field]: event.detail.value, editorMessage: '' })
 },
 editIngredient(event) {
  this.stopDishAnalysis()
  this.ingredientsEdited = true
  const { index, field } = event.currentTarget.dataset
  this.setData({ [`draft.ingredients[${index}].${field}`]: event.detail.value })
 },
 addIngredient() {
  this.stopDishAnalysis()
  this.ingredientsEdited = true
  if (this.data.draft.ingredients.length >= 40) return toast('每道菜最多记录 40 项食材。')
  this.setData({ 'draft.ingredients': [...this.data.draft.ingredients, { rowId: id(), name: '', amount: '', unit: '' }] })
 },
 removeIngredient(event) {
  this.stopDishAnalysis()
  this.ingredientsEdited = true
  const index = Number(event.currentTarget.dataset.index)
  this.setData({ 'draft.ingredients': this.data.draft.ingredients.filter((_, i) => i !== index) })
 },
 dismissSubject() {
  if (this.data.fridgeBusy || this.data.analyzing || this.data.saving) return
  this.keepFridgeEdits()
  this.stopDishAnalysis()
  this.stopPhotoScan()
  if (this.captureDraft) this.captureDraft.dishMatch = null
  this.setData({ subject: null, dishPicks: [], ...(this.data.subject ? { fridgeCandidates: [], fridgeAlternatives: [] } : {}) })
 },
 useSubject(event) {
  const { subject, draft, editorTarget, saving, analyzing } = this.data
  if (saving || analyzing || editorTarget === 'fridge' || subject?.kind !== '食物' || draft.title.trim()) return
  const choice = event?.currentTarget?.dataset?.food
  if (choice && !subject.alternatives?.includes(choice)) return
  if (choice) this.dismissSubject()
  else this.stopDishAnalysis()
  this.setData({ 'draft.title': choice || subject.name })
 },
 pickIngredient(event) {
  const { draft, dishPicks, saving, analyzing } = this.data
  const row = dishPicks?.[event.currentTarget.dataset.index]
  if (!row || saving || analyzing) return
  if (draft.ingredients.length >= 40) return toast('每道菜最多记录 40 项食材。')
  this.stopDishAnalysis()
  this.ingredientsEdited = true
  const next = draft.ingredients.slice()
  if (!next.some(x => x.name.trim() === row.name)) next.push({ name: row.name, amount: row.amount ?? '', unit: row.unit, rowId: id() })
  this.setData({ 'draft.ingredients': next, dishPicks: dishPicks.filter(x => x !== row), editorMessage: '' })
 },
 async saveDish() {
  if (this.captureSelection || this.data.saving || this.data.analyzing || this.data.roomBusy) return
  const session = this.captureDraft
  if (this.data.roomOffline && !await this.reconnectForSave()) return
  if (session !== this.captureDraft || this.data.saving) return
  if (this.data.editorMode === 'text' && session?.encodeError) this.discardFailedPhoto()
  if (session?.encodeError) return this.setData({ editorMessage: session.encodeError })
  if (!this.requireMenuEditor()) return
  const { draft, editorTarget, editingDishId, photo, photoRef, menuDate } = this.data
  const isRecipes = editorTarget === 'recipes'
  const isPlanner = editorTarget === 'planner'
  const room = isRecipes ? this.fullRoom() : isPlanner ? null : this.currentMenuRoom()
  if (!isPlanner && (this.data.room?.code || '') !== this.editorRoomCode) {
   return this.setData({ editorMessage: '共享菜单已切换或失效，请关闭编辑后重试。' })
  }
  const list = isRecipes ? (room ? room.recipes || [] : this.local.dishes) : (room?.dishes || this.personalDayDishes())
  const existing = editingDishId ? list.find(item => item.id === editingDishId) : null
  if (editingDishId && !existing) return this.setData({ editorMessage: '这道菜已被移除，请关闭编辑。' })
  const title = draft.title.trim()
  if (!title) return this.setData({ editorMessage: '请填写菜名。' })
  const rawNotes = draft.notes.trim()
  const rawRemark = draft.remark.trim()
  if (rawRemark.length > 300) return this.setData({ editorMessage: '备注最多可填 300 个字符。' })
  const keptIngredients = normalizeIngredients(
   (draft.ingredients || [])
    .filter(item => item?.name && String(item.name).trim())
    .map(item => ({ ...item, amount: String(item.amount ?? '').trim() ? Number(item.amount) : null }))
  )
  let ingredients = keptIngredients
  if (!ingredients.length && !this.ingredientsEdited) {
   const inferred = analyzeText(title)
   if (inferred.length) ingredients = inferred
  }
  const remark = rawRemark
  let savedPhoto = photoRef || photo || (!this.photoRemoved && (existing?.photoRef || existing?.photo))
  const baseDish = {
   title: draft.title.trim(),
   notes: rawNotes,
   ingredients
  }
  const makeDish = existing => {
   const backendRecipeId = draft.backendRecipeId || existing?.backendRecipeId
   const steps = draft.steps || existing?.steps
   const recipeId = draft.recipeId || existing?.recipeId
   const next = {
    ...(existing ? {
     id: existing.id,
     ...(existing.pinned ? { pinned: true } : {}),
     ...(existing.planned ? { planned: true } : {}),
     ...(existing.version != null ? { version: this.editingDishVersion ?? existing.version } : {})
    } : { id: this.draftDishId || (this.draftDishId = id()) }),
    ...baseDish,
    ...(backendRecipeId ? { backendRecipeId } : {}),
    ...(steps ? { steps } : {}),
    ...(recipeId ? { recipeId } : {}),
    ...(existing ? { remark } : remark ? { remark } : {}),
    ...(room && existing ? this.editedPhotoFields(savedPhoto) : savedPhoto ? { photo: savedPhoto } : {})
   }
   if (!savedPhoto) {
    const emoji = pickDishEmoji(next)
    next.mark = emoji.mark
    next.color = emoji.color
   }
   return next
  }
  this.stopDishAnalysis({ manual: false })
  this.stopPhotoScan()
  this.setData({ saving: true, editorMessage: '' })
  try {
   if (!photoRef && (photo || session?.photoEncoding) && (!existing || session)) savedPhoto = await this.saveCapturePhoto(photo, room)
   if (session !== this.captureDraft) return
   const isEditing = Boolean(editingDishId)
   if (isPlanner) {
    const dish = displayDish(makeDish(null), 0)
    if (mediaSync.isMediaRef(savedPhoto)) {
     dish.photoRef = savedPhoto
     dish.photo = mediaSync.getCachedPath(savedPhoto) || await mediaSync.resolveMediaRef(savedPhoto).catch(() => '')
     if (session !== this.captureDraft) return
    }
    if (!this.addCustomPlanDish(dish)) return
   } else if (room) {
    const dish = makeDish(existing)
    if (isRecipes) {
     const write = existing ? rooms.updateRecipe : rooms.addRecipe
     await this.mutateRoom(() => write({ code: room.code, dish }))
    } else {
     const write = existing ? rooms.updateDish : rooms.addDish
     await this.mutateRoom(() => write({ code: room.code, date: menuDate, dish }))
    }
   } else {
    const dish = makeDish(existing)
    const nextList = existing
     ? list.map(item => item.id === editingDishId ? dish : item)
     : [...list, dish]
    if (!(isRecipes ? this.saveLocal({ dishes: nextList }) : this.saveDayMenu(nextList))) return
    this.applyDishes(this.activeMenuDishes())
   }
   if (session !== this.captureDraft) return
   if (isRecipes && !existing && session?.remember && (!this.data.subject || this.data.subject.kind === '食物')) {
    try { session.remember(title) } catch (_) {}
   }
   const oldLocalPhoto = !room && existing?.photo && existing.photo !== savedPhoto ? existing.photo : ''
   if (oldLocalPhoto) this.cleanupUnusedLocalPhoto(oldLocalPhoto)
   this.draftDishId = ''
   this.ingredientsEdited = false
   this.releaseCapture({ keep: true })
   this.setData({
    editor: false,
    saving: false,
    editingDishId: '',
    editorMode: 'text',
    cameraDenied: false,
    photo: '',
    photoRef: '',
    dishSearchQuery: '',
    dishSearchResults: [],
    dishSearchTotal: 0,
    ...(!isRecipes && !isPlanner && this.data.tab !== 'menu' ? { tab: 'menu' } : {})
   })
   this.finishEditor()
   toast(isEditing ? '已保存修改' : isRecipes ? '已添加到拿手菜单' : isPlanner ? '已添加到 5 日计划' : '已加入菜单')
  } catch (error) {
   if (error.code === 'DISH_CONFLICT' && room) void this.refreshRoom({ force: true })
   if (session === this.captureDraft) this.setData({ editorMessage: error.message || '保存失败，请稍后重试。' })
  } finally {
   if (this.data.saving) this.setData({ saving: false })
  }
 },
 cleanupUnusedLocalPhoto(photoPath) {
  if (!photoPath || mediaSync.isMediaRef(photoPath) || photoPath.startsWith('/assets/')) return
  const refs = new Set([
   ...(this.local?.dishes || []).map(d => d?.photo),
   ...Object.values(this.local?.dayMenus || {}).flat().map(d => d?.photo),
   ...(this.local?.fridgeItems || []).map(i => i?.photo)
  ])
  if (!refs.has(photoPath)) mediaSync.removeLocalPhoto(photoPath)
 },
 startDishSwipe(event) {
  this.cancelDishSwipe()
  const touch = event.touches?.length === 1 ? event.touches[0] : null
  this.dishSwipeStart = touch && { x: touch.clientX, y: touch.clientY, key: event.currentTarget.dataset.key }
 },
 cancelDishSwipe() {
  this.dishSwipeStart = null
 },
 finishDishSwipe(event) {
  const start = this.dishSwipeStart
  this.cancelDishSwipe()
  const touch = event.changedTouches?.[0]
  if (!start || !touch || start.key !== event.currentTarget.dataset.key) return
  const dx = touch.clientX - start.x
  const dy = touch.clientY - start.y
  if (Math.abs(dx) < 30 || Math.abs(dx) < Math.abs(dy) * 1.4) return
  this.suppressDishTapUntil = Date.now() + 350
  if (dx < 0) this.revealDishDelete(event)
  else if (this.data.swipeOpen === start.key) this.setData({ swipeOpen: '' })
 },
 revealDishDelete(event) {
  this.setData({ swipeOpen: event.currentTarget.dataset.key })
 },
 async deleteListedDish(event) {
  const { list, id } = event.currentTarget.dataset
  const { deletingDish, roomBusy, planSaving, saving } = this.data
  if (deletingDish || roomBusy || planSaving || saving || this.data.swipeOpen !== list + ':' + id) return
  if (!this.requireMenuEditor()) return
  if (list === 'planner') return this.removePlannedDish(id)
  if (list !== 'menu' && list !== 'library') return
  const room = list === 'library' ? this.fullRoom() : this.currentMenuRoom()
  const listKey = list === 'library' ? 'recipeLibrary' : 'dishes'
  const rollback = this.rollbackView()
  if (list === 'library') this._recipeViewToken = null
  const removedLocal = !room ? (list === 'library' ? this.local.dishes : this.personalDayDishes()).find(item => item.id === id) : null
  this.setData({
   deletingDish: true,
   swipeOpen: '',
   ...(room ? { [listKey]: (this.data[listKey] || []).filter(item => item.id !== id) } : {})
  })
  try {
   if (room) {
    const dish = (list === 'library' ? room.recipes || [] : room.dishes).find(item => item.id === id)
    if (dish) {
     const payload = { code: room.code, dishId: id, version: dish.version }
     await this.mutateRoom(() => list === 'library'
      ? rooms.removeRecipe(payload)
      : rooms.removeDish({ ...payload, date: this.data.menuDate }))
    }
   } else if (list === 'library') {
    if (!this.saveLocal({ dishes: this.local.dishes.filter(dish => dish.id !== id) })) return
    if (removedLocal?.photo) this.cleanupUnusedLocalPhoto(removedLocal.photo)
   } else {
    if (!this.saveDayMenu(this.personalDayDishes().filter(dish => dish.id !== id))) return
    if (removedLocal?.photo) this.cleanupUnusedLocalPhoto(removedLocal.photo)
   }
   if (!room) this.applyDishes(this.activeMenuDishes())
  } catch (error) {
   if (room) rollback()
   toast(error.message || '删除失败，请稍后重试。')
   if (error.code === 'DISH_CONFLICT' && room) void this.refreshRoom({ force: true })
  } finally {
   this.setData({ deletingDish: false })
  }
 },
 editRoomField(event) {
  const field = event.currentTarget.dataset.field
  const value = event.detail.value
  this.setData({ [field]: field === 'invite' ? rooms.extractInviteCode(value) : value })
 },
 async recoverSharedRoom() {
  if (this.unloaded) return false
  const version = this.roomVersion
  await shared.recover.call(this)
  this.finishView()
  return !this.unloaded && version === this.roomVersion
 },
 retryRoom() {
  if (this.data.roomBusy) return
  if (this.data.room) return this.refreshRoom()
  if (this.data.pendingRoomCode) return this.restoreRoom(this.data.pendingRoomCode)
 },
 isTerminalRoomError(code) {
  return ['ROOM_NOT_FOUND', 'ROOM_DELETED', 'ROOM_FORBIDDEN'].includes(code)
 },
 async reconnectForSave() {
  const { room, roomOffline, editorTarget } = this.data
  if (!room || this.isTerminalRoomError(roomOffline)) return this.requireMenuEditor()
  const fridge = editorTarget === 'fridge'
  const busy = fridge ? 'fridgeBusy' : 'saving'
  const message = fridge ? 'fridgeMessage' : 'editorMessage'
  const version = this.roomVersion
  const scope = this.fridgeScope
  const current = () => !this.unloaded && this.data.editor && this.data.room === room && this.roomVersion === version && this.fridgeScope === scope
  this.setData({ [busy]: true, [message]: '' })
  try {
   const next = await rooms.getRoom(room.code)
   if (!current()) return false
   if (next.code !== room.code || next.selfId !== room.selfId || next.revision < room.revision) {
    throw new Error('共享菜单已变化，请关闭编辑后重试。')
   }
   this.applyRoom(next)
   if (fridge) this.setData({ fridgeStatus: 'ready' })
   return true
  } catch (error) {
   if (current()) {
    this.roomFailure(room.code, error)
    this.setData({ [message]: error.message || '同步暂时失败，请再次保存。' })
   }
   return false
  } finally {
   if (!this.unloaded) this.setData({ [busy]: false })
  }
 },
 removeUnavailableRoom() {
  const { roomBusy, roomOffline, canRecoverRoom, pendingRoomCode } = this.data
  if (!roomBusy && roomOffline === 'ROOM_NOT_FOUND' && !canRecoverRoom && pendingRoomCode) {
   this.forgetSavedMenu(pendingRoomCode)
  }
 },
 roomFailure(code, error) {
  if (['ROOM_DELETED', 'ROOM_FORBIDDEN'].includes(error.code)) {
   this.forgetSavedMenu(code)
   toast(error.message || '请重新加入菜单')
   return
  }
  const copy = this.local.accountCode === code && shared.read(code)
  const offline = error.code || 'ROOM_UNAVAILABLE'
  this.retryAt = Date.now() + 30000
  this.setData({ roomOffline: offline, pendingRoomCode: code,
   canRecoverRoom: Boolean(copy && offline === 'ROOM_NOT_FOUND') })
  if (copy && this.data.room?.code !== code) this.applyRoom(copy.room, copy.fridge, true)
  if (this.data.room) this.setData({ fridgeStatus: 'error' })
 },
 restoreRoom(code) {
  const active = this._roomRestoring
  if (active && active.code === code && active.version === this.roomVersion) return active.promise
  if (!this.data.signedIn || this.data.roomBusy || this.unloaded) return Promise.resolve(false)
  const task = this._roomRestoring = { code, version: this.roomVersion = (this.roomVersion || 0) + 1 }
  return task.promise = this.loadRoom(task)
 },
 async loadRoom(task) {
  let { code, version } = task
  const lockUi = Boolean(code && !this.data.room)
  if (lockUi) this.setData({ roomBusy: true })
  try {
   let room, stock
   if (code) {
    const [roomRes, fridgeRes] = await Promise.all([
     rooms.getRoom(code),
     rooms.getFridge({ code }).catch(() => null)
    ])
    room = roomRes
    stock = fridgeRes
   } else {
    room = await rooms.getOwnedMenu()
   }
   if (this.unloaded || version !== this.roomVersion) return false
   if (room) {
    if (!code && this.data.editor) {
     this._pendingOwnedRoom = { room, version, epoch: getSessionEpoch(), key: this.storageKey }
     return false
    }
    if (this.applyRoom(room, stock || undefined) !== false) this.rememberRoom(room)
   }
  } catch (error) {
   if (this.unloaded || version !== this.roomVersion) return false
   if (code) {
    this.roomFailure(code, error)
    version = this.roomVersion
    this.setData({ roomMessage: error.message || '恢复上次的共享菜单失败。' })
   }
  } finally {
   if (this._roomRestoring === task) this._roomRestoring = null
   if (!this.unloaded && version === this.roomVersion && lockUi) this.finishView({ roomBusy: false })
  }
  if (!this.unloaded && version === this.roomVersion && !this.data.room && !this.data.roomOffline && this.data.mainRoom && this.data.mainRoom.code !== code) {
   return this.restoreRoom(this.data.mainRoom.code)
  }
  return Boolean(this.data.room)
 },
 async createRoom() {
  return this.ensureCollabRoomReady(true)
 },
 async createAccountRoom(hostName, name) {
  const { photos, recipes, dayMenus } = sharePhotos.prepare(this.local)
  const { personalMenuName, fridgeName, recipesName } = this.local
  const room = await rooms.createRoom({ hostName, name: name || personalMenuName, fridgeName, recipesName, accountMenu: true, recipes, dayMenus })
  this.sharePhotos = { key: sharePhotos.keyOf(room), photos }
  this.saveLocal({ roomCode: room.code, accountCode: room.code, usePersonalMenu: false, sharePhotoRoom: this.sharePhotos.key })
  let stock = null
  try {
   stock = await shared.initialize(room, shared.source(this, room, this.data.cloudReady ? this.data.fridgeItems : this.local.fridgeItems))
  } catch (_) {
  }
  return { room, stock }
 },
 syncSharePhotos: sharePhotos.sync,
 syncAccountCode(menus) {
  const { accountCode } = this.local
  const main = rooms.confirmedMainRoom(menus, accountCode)
  if (main) {
   if (main.code !== accountCode) this.saveLocal({ accountCode: main.code })
   return
  }
  const current = menus.find(menu => menu.code === accountCode)
  if (current && (current.independent || current.owned === false || current.accountMenu === false)) {
   this.saveLocal({ accountCode: '' })
  }
 },
 async fetchSavedMenus() {
  if (!this.data.signedIn || this.menuCatalogLoading) return
  const version = this.roomVersion
  const activeRevision = this.data.room?.revision
  const seq = this._catalogSeq = (this._catalogSeq || 0) + 1
  this.menuCatalogLoading = true
  try {
   const result = await rooms.listMenus()
   if (this.unloaded || seq !== this._catalogSeq || version !== this.roomVersion || !Array.isArray(result)) return
   const list = result.filter(menu => menu?.code)
   this.syncAccountCode(list)
   const previous = new Map(this.data.savedRooms.map(menu => [menu.code, menu]))
   const activeRoom = this.data.room
   const menus = list.map(menu => {
    const merged = { ...previous.get(menu.code), ...menu }
    if (activeRoom && activeRoom.code === menu.code && activeRoom.revision !== activeRevision && activeRoom.name) {
     merged.name = activeRoom.name
    }
    return merged
   })
   const pending = this.data.pendingRoomCode || this.data.room?.code
   if (previous.has(pending) && !menus.some(menu => menu.code === pending)) menus.push(previous.get(pending))
   const { accountCode } = this.local
   const defaultMenu = previous.get(accountCode)
   if (defaultMenu && !menus.some(menu => menu.code === accountCode) && shared.read(accountCode)) menus.push(defaultMenu)
   const catalog = this.menuNames(this.data.room, menus)
   const roomsChanged = JSON.stringify(catalog.savedRooms) !== JSON.stringify(this.data.savedRooms)
   if (roomsChanged) this.saveLocal({ savedRooms: catalog.savedRooms })
   if (roomsChanged || catalog.displayMenuName !== this.data.displayMenuName ||
     catalog.displayFridgeName !== this.data.displayFridgeName ||
     catalog.displayRecipesName !== this.data.displayRecipesName ||
     catalog.menuCount !== this.data.menuCount) {
    this.setData(catalog)
   }
   if (catalog.mainRoom && !this.data.room && !this.data.roomOffline && !this.data.editor && !this.data.roomBusy) {
    await this.restoreRoom(catalog.mainRoom.code)
   }
  } catch (_) {
  } finally {
   this.menuCatalogLoading = false
  }
 },
 openMenuInvitation() {
  if (this.data.roomOffline || this.data.roomBusy || (this.data.room && !this.data.room.owned)) return
  this.showSettingsPanel('menuInvite')
  return this.ensureCollabRoomReady(true)
 },
 openShareActionSheet() {
  if (this.data.roomBusy || this.data.planSaving || this.data.deletingDish) return
  this.cancelDishSwipe()
  this.setData({
   shareActionSheet: true,
   inviteSheet: false,
   joinSheet: false,
   menuSheet: false,
   swipeOpen: '',
   roomMessage: ''
  })
 },
 chooseShareCollab() {
  this.setData({ shareActionSheet: false })
  this.openCollabInviteSheet()
 },
 chooseSharePoster() {
  this.setData({ shareActionSheet: false })
  this.openMenuShare({ currentTarget: { dataset: { source: 'menu' } } })
 },
 async openCollabInviteSheet() {
  if (this.data.roomBusy || this.data.planSaving || this.data.deletingDish || this.data.roomOffline) return
  if (!this.data.signedIn) return toast('请先在设置中登录后使用共同编辑。')
  this.cancelDishSwipe()
  const defaultName = this.data.room?.name || this.data.displayMenuName || (this.data.nickname ? `${this.data.nickname}的菜单` : '我的菜单')
  this.setData({
   shareActionSheet: false,
   inviteSheet: true,
   joinSheet: false,
   menuSheet: false,
   swipeOpen: '',
   roomMessage: '',
   roomName: defaultName
  })
  if (!this.data.room) {
   await this.ensureCollabRoomReady(true)
  }
 },
 async ensureCollabRoomReady(silent = false) {
  if (this.data.roomOffline) return false
  if (this.data.room) return true
  if (!this.data.signedIn || this.data.roomBusy || this.data.saving) return false
  const hostName = (this.data.nickname || '').trim() || '我'
  const menuName = this.data.displayMenuName || this.local.personalMenuName || (hostName === '我' ? '我的菜单' : `${hostName}的菜单`)
  const { accountCode } = this.local
  const code = this.data.mainRoom?.code || (!this.data.extraRooms.some(menu => menu.code === accountCode) && accountCode)
  const ok = await this.enterRoom(() => code ? rooms.getRoom(code) : this.createAccountRoom(hostName, menuName))
  if (ok && !this.data.nickname.trim()) {
   this.saveLocal({ nickname: hostName })
   this.setData({ nickname: hostName, nicknameSaved: true })
  }
  if (ok && !silent) toast('已生成专属协作邀请')
  return ok
 },
 async copyInviteLinkAction() {
  if (!this.data.room) {
   const ready = await this.ensureCollabRoomReady(true)
   if (!ready) return
  }
  this.copyInviteText()
 },
 openCreateMenuFromSwitcher() {
  if (this.data.roomBusy) return
  if (!this.data.signedIn) return toast('请先在设置中登录后创建菜单。')
  if (this.data.tab !== 'settings') this.settingsReturnTab = this.data.tab
  this.showSettingsPanel('createMenu', { menuSheet: false, tab: 'settings' })
 },
 openJoinSheetFromSwitcher() {
  this.setData({ menuSheet: false, shareActionSheet: false })
  this.openJoinInviteSheet('')
 },
 openJoinInviteSheet(presetCode = '') {
  if (this.data.roomBusy) return
  if (!this.data.signedIn) return toast('请先在设置中登录后加入共享菜单。')
  const code = rooms.extractInviteCode(presetCode)
  this.cancelDishSwipe()
  this.setData({
   shareActionSheet: false,
   joinSheet: true,
   inviteSheet: false,
   menuSheet: false,
   swipeOpen: '',
   invite: code,
   invitePreview: null,
   invitePreviewLoading: false,
   invitePreviewError: '',
   roomMessage: ''
  })
  if (code.length === 8) this.previewInviteCode(code)
 },
 switchToJoinSheet() {
  this.openJoinInviteSheet('')
 },
 closeCollabSheets() {
  if (this.data.roomBusy) return
  this.invitePreviewReq = null
  const restoreAfterInvite = Boolean(this._inviteColdStart && !this.data.room && !this.data.roomOffline && this.data.signedIn)
  this._inviteColdStart = false
  this.setData({
   shareActionSheet: false,
   inviteSheet: false,
   joinSheet: false,
   invitePreviewLoading: false,
   invitePreviewError: '',
   roomMessage: ''
  })
  if (restoreAfterInvite) {
   const prevCode = this.local.roomCode || this.data.mainRoom?.code
   if (prevCode) void this.restoreRoom(prevCode)
  }
 },
 async startCollabSharing() {
  await this.ensureCollabRoomReady(false)
 },
 copyInviteText() {
  const room = this.data.room
  if (!room || this.data.roomOffline) return
  const host = this.data.nickname || room.ownerName || '我'
  const shareUrl = typeof window !== 'undefined' && window.location && /^https?:/.test(window.location.href)
   ? `${window.location.origin}${window.location.pathname}?code=${encodeURIComponent(room.code)}`
   : ''
  const text = `邀请码 ${room.code} · ${host}邀请你共同编辑「${room.name}」，打开「今天吃啥」粘贴口令加入。${shareUrl}`
  wx.setClipboardData({
   data: text,
   success: () => toast('已复制邀请口令，发给好友即可加入')
  })
 },
 editInviteInput(event) {
  this.invitePreviewReq = null
  const raw = String(event.detail.value || '')
  const extracted = rooms.extractInviteCode(raw)
  const display = extracted.length === 8 ? extracted : raw.toUpperCase().replace(/[^0-9A-Z]/g, '').slice(0, 8)
  if (extracted.length === 8) return this.previewInviteCode(extracted, { invite: display })
  this.setData({
   invite: display,
   invitePreviewError: '',
   roomMessage: '',
   invitePreview: null, invitePreviewLoading: false
  })
 },
 lookupInvitePreview() {
  const raw = String(this.data.invite || '').trim()
  const code = rooms.extractInviteCode(raw)
  if (code.length !== 8) {
   const confusable = /^[0-9A-Z]{8}$/i.test(raw) && /[01IO]/i.test(raw)
   return this.setData({
    invitePreviewError: confusable ? '邀请码不含 0、1、I、O，请核对后重试。' : '请输入完整的 8 位邀请码（或粘贴邀请口令）。',
    invitePreview: null
   })
  }
  this.previewInviteCode(code, code !== this.data.invite ? { invite: code } : null)
 },
 async previewInviteCode(rawCode, extra = null) {
  const code = rooms.extractInviteCode(rawCode)
  if (code.length !== 8) return
  const req = {}
  this.invitePreviewReq = req
  const keepPreview = this.data.invitePreview && this.data.invitePreview.code === code
  this.setData({
   ...(extra || {}),
   invitePreviewLoading: true,
   invitePreviewError: '',
   roomMessage: '',
   ...(keepPreview ? {} : { invitePreview: null })
  })
  try {
   const info = await rooms.previewRoom({ code, date: this.data.menuDate })
   if (this.invitePreviewReq !== req) return
   const decorated = {
    ...info,
    members: (info.members || []).map(m => ({ ...m, initial: Array.from(m.name || '友')[0] || '友' }))
   }
   this.setData({ invitePreview: decorated, invitePreviewLoading: false, invitePreviewError: '' })
  } catch (error) {
   if (this.invitePreviewReq !== req) return
   this.setData({
    invitePreview: null,
    invitePreviewLoading: false,
    invitePreviewError: error.code === 'ROOM_NOT_FOUND'
     ? '暂时查不到这个邀请码，请重试或请管理员重新邀请。' : error.message || '暂时无法查询，请重试。'
   })
  }
 },
 promptSignInForInvite(rawCode) {
  const code = rooms.extractInviteCode(rawCode || this.data.invite)
  this.pendingJoinInvite = code
  this.pendingJoinNickname = (this.data.nickname || '').trim()
  this.setData({
   ...(code ? { invite: code } : {}),
   joinSheet: false,
   tab: 'settings',
   settingsPanel: 'main',
   settingsTitle: settingsTitles.main,
   roomMessage: '请先登录，登录后将自动加入共享菜单。'
  })
  toast('请先登录，登录后自动加入共享菜单')
  return false
 },
 async autoJoinInviteAfterSignIn(code, fallbackNick = '') {
  const nick = (this.data.nickname || fallbackNick || '').trim() || '饭搭子'
  if (await this.enterRoom(() => rooms.joinRoom({ code, name: nick }))) {
   if (!this.data.nickname.trim()) {
    this.saveLocal({ nickname: nick })
    this.setData({ nickname: nick, nicknameSaved: true })
   }
   this.setData({ joinSheet: false, invite: '', invitePreview: null, invitePreviewError: '', tab: 'menu' })
   toast(`已加入「${this.data.room?.name || '共享菜单'}」，可以一起点菜啦`)
   return true
  }
  if (!this.unloaded) this.openJoinInviteSheet(code)
  return false
 },
 async acceptInviteAndJoin() {
  if (this.data.roomBusy || this.data.saving || this.data.invitePreviewLoading) return false
  const preview = this.data.invitePreview
  if (!this.data.signedIn) return this.promptSignInForInvite(preview?.code || this.data.invite)
  if (!preview || preview.code !== this.data.invite) return false
  if (preview.alreadyMember) {
   if (await this.enterRoom(() => rooms.getRoom(preview.code))) {
    this.setData({ joinSheet: false, invite: '', invitePreview: null, invitePreviewError: '' })
    if (this.data.tab !== 'menu') this.switchTab({ currentTarget: { dataset: { tab: 'menu' } } })
    toast(`已切换到「${preview.name}」`)
    return true
   }
   return false
  }
  const nick = (this.data.nickname || '').trim() || '饭搭子'
  if (await this.enterRoom(() => rooms.joinRoom({ code: preview.code, name: nick }))) {
   if (!this.data.nickname.trim()) {
    this.saveLocal({ nickname: nick })
    this.setData({ nickname: nick, nicknameSaved: true })
   }
   this.setData({ joinSheet: false, invite: '', invitePreview: null, invitePreviewError: '' })
   if (this.data.tab !== 'menu') this.switchTab({ currentTarget: { dataset: { tab: 'menu' } } })
   toast(`已加入「${preview.name}」，可以一起点菜啦`)
   return true
  }
  return false
 },
 async createManagedMenu() {
  const { signedIn, roomBusy, nickname, roomName } = this.data
  if (!signedIn || roomBusy) return
  const name = roomName.trim()
  if (!name || !nickname.trim()) return this.setData({ roomMessage: '请填写菜单名和昵称。' })
  if (await this.enterRoom(() => rooms.createMenu({ name, hostName: nickname.trim(), recipes: [] }))) this.showSettingsPanel('manage')
 },
 openRenameSheet(event) {
  const { target } = event.currentTarget.dataset
  const { room, roomBusy } = this.data
  if (roomBusy || !this.requireMenuEditor()) return
  const key = renameFields[target]
  const renameValue = target === 'menu' ? this.data.displayMenuName : (room || this.local)[key] || ''
  this.setData({ renameSheet: true, renameTarget: target, renameValue, roomMessage: '' })
 },
 closeRenameSheet() {
  if (!this.data.roomBusy) this.setData({ renameSheet: false, roomMessage: '' })
 },
 async saveMenuName() {
  const { room, roomBusy, roomName, renameSheet, renameTarget, renameValue } = this.data
  if (roomBusy || !this.requireMenuEditor()) return
  const target = renameSheet ? renameTarget : 'menu'
  const value = (renameSheet ? renameValue : roomName).trim()
  if (target === 'menu' && !value) return this.setData({ roomMessage: '请填写菜单名。' })
  const key = renameFields[target]
  const saved = room ? await this.enterRoom(() => rooms.renameMenu({ code: room.code, [key]: value }))
   : this.saveLocal({ [target === 'menu' ? 'personalMenuName' : key]: value })
  if (saved) {
   if (renameSheet) this.closeRenameSheet()
   else this.showSettingsPanel('manage')
  }
 },
 async toggleMemberPermission(event) {
  const { room, roomBusy } = this.data
  if (this.data.roomOffline || roomBusy || !room?.owned) return
  const member = room.members.find(item => item.id === event.currentTarget.dataset.id)
  if (!member || member.id === room.ownerId) return
  await this.enterRoom(() => rooms.setMemberPermission({ code: room.code, memberId: member.id, canEdit: !member.canEdit }))
 },
 requestMenuDeletion() {
  const { room, roomBusy } = this.data
  if (!room?.owned || roomBusy) return
  wx.showModal({
   title: '确认删除菜单？',
   content: `「${room.name}」和其中的餐单将被删除，成员也会失去访问权限。此操作无法撤销。`,
   confirmText: '删除', confirmColor: '#a63724',
   success: ({ confirm }) => { if (confirm) this.deleteManagedMenu(room.code) }
  })
 },
 async deleteManagedMenu(code) {
  const { room, roomBusy } = this.data
  if (this.data.roomOffline || roomBusy || !room?.owned || room.code !== code) return
  let expectedVersion = this.roomVersion = (this.roomVersion || 0) + 1
  this.setData({ roomBusy: true, roomMessage: '' })
  try {
   await rooms.deleteMenu(code)
   if (this.unloaded || expectedVersion !== this.roomVersion) return
   this.forgetSavedMenu(code, { remoteDeleted: true })
   expectedVersion = this.roomVersion
   toast('菜单已删除')
  } catch (error) {
   if (this.unloaded || expectedVersion !== this.roomVersion) return
   this.setData({ roomMessage: error.message || '菜单暂时无法删除，请重试。' })
  } finally {
   if (!this.unloaded && expectedVersion === this.roomVersion) this.finishView({ roomBusy: false })
  }
  if (!this.unloaded && expectedVersion === this.roomVersion && !this.data.room && this.data.mainRoom) await this.restoreRoom(this.data.mainRoom.code)
 },
 forgetSavedMenu(code, { remoteDeleted = false } = {}) {
  const savedRooms = this.data.savedRooms.filter(menu => menu.code !== code)
  const wasActive = this.data.room?.code === code || this.data.pendingRoomCode === code || this.local.roomCode === code
  const savedOk = this.saveLocal({
   savedRooms,
   ...(this.local.accountCode === code ? { accountCode: '', sharePhotoRoom: '' } : {}),
   ...(wasActive ? { roomCode: '', usePersonalMenu: true } : {})
  })
  if (!savedOk && !remoteDeleted) return
  shared.forget(code)
  this.setData({ ...this.menuNames(wasActive ? null : this.data.room, savedRooms), roomMessage: '' })
  if (wasActive) this.clearActiveRoom()
  if (wasActive && this.data.mainRoom && !this.data.roomBusy) this.restoreRoom(this.data.mainRoom.code)
 },
 async joinRoom() {
  const { nickname, invite } = this.data
  if (this.data.roomBusy || this.data.saving) return false
  if (!this.data.signedIn) return this.promptSignInForInvite(invite)
  const code = rooms.extractInviteCode(invite)
  if (!nickname.trim() || code.length !== 8) return this.setData({ roomMessage: '请填写你的昵称和 8 位邀请码。' })
  if (await this.enterRoom(() => rooms.joinRoom({ code, name: nickname.trim() }))) {
   this.setData({ invite: '' })
   if (this.data.tab === 'settings') this.showSettingsPanel('manage')
   return true
  }
  return false
 },
 rememberRoom(room) {
  if (this.unloaded || !this.data.room) return
  const { code, name, owned, canEdit, accountMenu, independent, memberCount } = this.data.room
  const entry = { code, name, owned, canEdit, accountMenu, independent, memberCount }
  const savedRooms = [entry, ...this.data.savedRooms.filter(item => item.code !== code)]
  const nickname = this.data.nickname.trim() || room.members.find(member => member.id === room.selfId)?.name || ''
  const roomState = { roomCode: room.code, savedRooms, nickname, usePersonalMenu: false }
  if (this.sharePhotos) roomState.sharePhotoRoom = this.sharePhotos.key
  this.saveLocal(roomState)
  this.setData({ ...this.menuNames(this.data.room, savedRooms), nickname, nicknameSaved: Boolean(nickname) })
 },
 async enterRoom(action, { throwOnError = false } = {}) {
  if (this.unloaded) return false
  const version = this.roomVersion = (this.roomVersion || 0) + 1
  this.setData({ roomBusy: true, roomMessage: '' })
  try {
   const result = await action()
   if (this.unloaded || version !== this.roomVersion) return false
   const room = result?.room || result
   this.applyRoom(room, result?.stock)
   this.rememberRoom(room)
   return true
  } catch (error) {
   if (this.unloaded || version !== this.roomVersion) return false
   this.setData({ roomMessage: error.message || '暂时进不了共享菜单，请稍后重试。' })
   if (throwOnError) throw error
   return false
  } finally {
   if (!this.unloaded && version === this.roomVersion) this.finishView({ roomBusy: false })
  }
 },
 applyRoom(room, stock, offline = false) {
  if (this.unloaded) return
  if (!room || !Array.isArray(room.dishes)) throw new Error('无法读取共享菜单。')
  const switching = this.data.room?.code !== room.code || this.data.room?.selfId !== room.selfId
  if (!switching && room.revision < this.data.room.revision) return false
  if (!switching && stock?.revision < this.fridgeRevision) stock = null
  const backup = this.local.accountCode === room.code && shared.read(room.code)
  if (backup && !offline && backup.room.selfId === room.selfId &&
    (backup.room.revision > room.revision || (stock && backup.fridge?.revision > stock.revision))) {
   throw new Error('云端版本较旧，请稍后重试。')
  }
  const reconnect = this.data.roomOffline && !offline
  if (!offline || switching) this.roomPollFailures = 0
  const ownerId = room.ownerId || room.members[0]?.id
  const owned = Boolean(room.owned !== false && ownerId && ownerId === room.selfId)
  if (!offline) this.syncAccountCode([{ ...room, owned }])
  const previous = this.data.savedRooms.find(item => item.code === room.code)
  const independent = room.independent ?? previous?.independent
  const memberCount = room.memberCount ?? room.members.length
  room = { ...room, owned, independent, memberCount }
  const selfMember = room.members.find(member => member.id === room.selfId)
  const canEdit = owned || (room.canEdit !== false && selfMember?.canEdit !== false)
  if (switching) {
   this.cancelPlan()
   this._pendingCloudSnapshot = this._recipeViewToken = null
   this.skippedIngredients.clear()
  }
  const decoratedMembers = room.members.map((member, idx) => ({ ...member, canEdit: idx === 0 || member.canEdit !== false, initial: Array.from(member.name)[0] || '友' }))
  const ownerName = room.members.find(member => member.id === ownerId)?.name || ''
  const fullRoom = { ...room, ownerId, owned, canEdit, ownerName, members: decoratedMembers }
  this._roomKey = this.storageKey
  this._roomEpoch = getSessionEpoch()
  this._roomPayload = fullRoom
  if (!offline) this.lastRoomSyncAt = Date.now()
  const lightRoom = { ...fullRoom }
  for (const key of ['dayMenus', 'dishes', 'recipes']) {
   Object.defineProperty(lightRoom, key, { value: fullRoom[key], enumerable: false })
  }
  this.setData({
   room: lightRoom,
   ...this.menuNames(room),
   ...(!offline ? { roomOffline: '', pendingRoomCode: '', canRecoverRoom: false } : {}),
   ...(switching ? sharePhotos.bind(this, fullRoom) : {}),
   roomMessage: '',
   ...(switching ? { basketScope: 'menu', swipeOpen: '' } : {})
  })
  if (!offline) shared.cache(this, fullRoom, stock)
  if (switching) {
   const cached = backup?.room?.selfId === room.selfId && backup.fridge
   this.resetFridge(stock || cached, { skipSync: true })
   if (cached && !stock && !offline) {
    this.setData({ fridgeStatus: 'loading' })
    this.refreshFridge()
   }
  } else if (stock) this.applyFridgeSnapshot(stock, { skipSync: true })
  else if (reconnect) this.refreshFridge()
  this.applyDishes(this.activeMenuDishes())
  if (this.data.tab === 'compare') this.loadShoppingOffers()
  this.startPolling()
 },
 startPolling() {
  if (!this.active || !this.usesCloudFridge()) return
  const solo = !this.data.room || (this.data.room.memberCount ?? 1) <= 1
  const interval = solo ? 30000 : 5000
  if (this.pollTimer && this._pollInterval === interval) return
  this.stopPolling()
  this._pollInterval = interval
  this.pollTimer = setInterval(() => {
   if (this.data.editor || (this.data.roomOffline && Date.now() < this.retryAt)) return
   if (['settings', 'share', 'welcome', 'survey'].includes(this.data.tab)) return
   if (this.data.room) this.refreshRoom()
   const multi = (this.data.room?.memberCount ?? 1) > 1
   if (multi || ['fridge', 'compare'].includes(this.data.tab)) this.refreshFridge()
  }, interval)
 },
 stopPolling() {
  clearInterval(this.pollTimer)
  this.pollTimer = null
  this._pollInterval = 0
 },
 async refreshRoom({ force = false } = {}) {
  const { room, roomBusy, saving } = this.data
  if (this._roomRestoring) return this._roomRestoring.promise
  if ((!force && this.data.editor) || !room || roomBusy || (!force && saving) || this.polling || this.fridgeWrite) return
  const version = this.roomVersion
  const shortCircuit = !force && !this.data.roomOffline && Number.isInteger(room.revision)
  this.polling = true
  try {
   let next = await (shortCircuit
    ? rooms.getRoom(room.code, {
     knownRevision: room.revision,
     ...(Number.isInteger(room.memberCount) ? { knownMemberCount: room.memberCount } : {}),
     ...(typeof room.canEdit === 'boolean' ? { knownCanEdit: room.canEdit } : {})
    })
    : rooms.getRoom(room.code))
   if (shortCircuit && next?.unchanged === true && next.selfId && next.selfId !== room.selfId) {
    next = await rooms.getRoom(room.code)
   }
   if (!this.unloaded && this.active && version === this.roomVersion && room.code === this.data.room?.code) {
    this.lastRoomSyncAt = Date.now()
    if (shortCircuit && next?.unchanged === true) {
     this.roomPollFailures = 0
     if (this._pollRoomError && this.data.roomMessage) {
      this._pollRoomError = false
      this.setData({ roomMessage: '' })
     }
     return
    }
    if (next.selfId === room.selfId && next.revision < this.data.room.revision) return
    this.roomPollFailures = 0
    this._pollRoomError = false
    if (!force && this.data.editor) return
    const membersChanged = (next.memberCount ?? next.members.length) !== room.memberCount
    const menuChanged = next.selfId !== room.selfId || next.accountMenu !== room.accountMenu ||
     (next.independent != null && next.independent !== room.independent)
    if (next.revision !== room.revision || menuChanged || membersChanged || this.data.roomOffline) {
     this.applyRoom(next)
     if (menuChanged || membersChanged || next.name !== room.name || this.data.room.canEdit !== room.canEdit) this.rememberRoom(next)
    } else if (this._pollRoomError && this.data.roomMessage) {
     this._pollRoomError = false
     this.setData({ roomMessage: '' })
    }
   }
  } catch (error) {
   if (!this.unloaded && this.active && version === this.roomVersion && room.code === this.data.room?.code) {
    if (!this.isTerminalRoomError(error.code)) {
     if (this.data.editor) return
     this.roomPollFailures = (this.roomPollFailures || 0) + 1
     if (this.roomPollFailures < 3 && !this.data.roomOffline) return
    }
    this._pollRoomError = true
    this.roomFailure(room.code, error)
    this.setData({ roomMessage: error.message || '同步暂时失败。' })
   }
  } finally {
   this.polling = false
  }
 },
 async mutateRoom(action) {
  // Concurrent writes share a generation. The server revision orders their snapshots.
  let batch = this._roomWrites
  if (!batch || batch.version !== this.roomVersion) {
   batch = this._roomWrites = { version: this.roomVersion = (this.roomVersion || 0) + 1, count: 0 }
  }
  const active = this.data.room
  batch.count++
  try {
   const room = await action()
   if (this.unloaded || batch.version !== this.roomVersion || !active ||
    active.code !== this.data.room?.code || active.selfId !== this.data.room?.selfId ||
    active.code !== room.code || active.selfId !== room.selfId) return false
   return this.applyRoom(room) !== false
  } finally {
   if (!--batch.count && this._roomWrites === batch) this._roomWrites = null
  }
 },
 openPersonalMenu() {
  if (this.data.roomBusy || this.data.saving || this.data.planSaving || this.data.deletingDish) return
  const code = this.data.mainRoom?.code
  if (code) return this.openSavedRoom({ currentTarget: { dataset: { code } } })
  if (!this.saveLocal({ roomCode: '', usePersonalMenu: true })) return
  const fromManager = this.data.tab === 'settings' && this.data.settingsPanel === 'manage'
  this.clearActiveRoom()
  if (!fromManager) this.switchTab({ currentTarget: { dataset: { tab: 'menu' } } })
 },
 clearActiveRoom() {
  this.sharePhotos = null
  this.roomVersion += 1
  this.cancelPlan()
  this._roomPayload = this._pendingCloudSnapshot = this._pendingOwnedRoom = this._recipeViewToken = this._roomRestoring = null
  const switching = Boolean(this.data.room || this.data.roomOffline)
  if (switching) this.skippedIngredients.clear()
  this.setData({ ...sharePhotos.empty, room: null, roomOffline: '', pendingRoomCode: '', canRecoverRoom: false, ...this.menuNames(null), invite: '', roomMessage: '', menuSheet: false, renameSheet: false, basketScope: 'menu', swipeOpen: '' })
  if (switching) this.resetFridge()
  this.applyDishes(this.activeMenuDishes())
 },
 async openSavedRoom(event) {
  if (!this.data.signedIn || this.data.roomBusy || this.data.saving || this.data.planSaving || this.data.deletingDish) return
  const { code } = event.currentTarget.dataset
  if (this.data.room?.code === code && this.data.roomOffline) {
   await this.retryRoom()
   const { pendingRoomCode, roomOffline, canRecoverRoom } = this.data
   if (pendingRoomCode === code && roomOffline === 'ROOM_NOT_FOUND' && !canRecoverRoom) this.confirmRemoveSavedMenu(code)
   return
  }
  try {
   if (this.data.room?.code !== code) await this.enterRoom(() => rooms.getRoom(code), { throwOnError: true })
  } catch (error) {
   if (error.code !== 'ROOM_NOT_FOUND') return
   if (this.local.accountCode === code && shared.read(code)) {
    this.roomFailure(code, error)
    this.openSharedMenu()
   } else this.confirmRemoveSavedMenu(code)
   return
  }
  if (this.data.tab === 'settings' && this.data.settingsPanel === 'manage') {
   if (!this.data.room?.accountMenu) this.selectMenuDate(this.data.todayKey)
   this.closeMenuSwitcher()
  } else this.openSharedMenu()
 },
 confirmRemoveSavedMenu(code) {
  if (this.local.accountCode === code && shared.read(code)) return
  const version = this.roomVersion
  wx.showModal({
   title: '移除失效菜单？',
   content: '该共享菜单已失效或已重置，是否从菜单列表移除？',
   confirmText: '移除',
   success: ({ confirm }) => {
    if (confirm && version === this.roomVersion) this.forgetSavedMenu(code)
   }
  })
 },
 openSharedMenu() {
  if (!this.data.room?.accountMenu) this.selectMenuDate(this.data.todayKey)
  if (this.data.tab === 'menu') this.setData({ menuSheet: false })
  else this.switchTab({ currentTarget: { dataset: { tab: 'menu' } } })
 },
 copyInvite() {
  if (this.data.room && !this.data.roomOffline) wx.setClipboardData({ data: this.data.room.code })
 },
 async retryFridgeOrRoom() {
  if (this.data.roomOffline) {
   await this.retryRoom()
   if (!this.data.roomOffline) this.refreshFridge()
   return
  }
  this.refreshFridge()
 },
 editArea(event) {
  const area = event.detail.value
  const signature = quoteSignature(this.pickedItems(), area)
  const changed = this.currentQuoteSignature !== signature
  if (changed) this.currentQuoteSignature = signature
  this.setData({
   area,
   ...(changed ? this.offersResetPatch(area) : { platformCards: platformCards(this.data.offers, shoppingPlatformTargets, area) })
  })
  this.syncBackendMarket()
 },
 rememberArea() {
  const area = this.data.area.trim()
  if (this.local.area !== area) this.saveLocal({ area })
  this.setData({ platformCards: platformCards(this.data.offers, shoppingPlatformTargets, area) })
  this.loadShoppingOffers()
 },
 applyLocatedArea(nextArea) {
  const area = String(nextArea || '').trim().slice(0, 80)
  if (!area) return
  this.saveLocal({ area })
  this.currentQuoteSignature = quoteSignature(this.pickedItems(), area)
  this.setData({ area, ...this.offersResetPatch(area), quoteMessage: '' })
  this.syncBackendMarket()
  this.loadShoppingOffers()
 },
 locateDeliveryArea() {
  if (this.data.locatingArea) return
  this.setData({ locatingArea: true, quoteMessage: '' })
  const done = () => this.setData({ locatingArea: false })
  if (wx.chooseLocation) {
   wx.chooseLocation({
    success: res => {
     done()
     const label = [res.address, res.name].filter(Boolean).join(' ').trim()
     if (label) {
      this.applyLocatedArea(label)
      toast('已更新定位区域')
     }
    },
    fail: error => {
     done()
     if (error?.errMsg?.includes('cancel')) return
     toast('请开启定位权限，或直接在输入框填写地址。')
    }
   })
   return
  }
  done()
  toast('请直接在上方输入配送城市和区域。')
 },
 pickedItems() {
  return this.data.shopping.filter(item => item.picked)
 },
 showOffers(offers) {
  this.offers = offers
  const rows = displayOffers(offers, this.data.selectedCount)
  const sources = new Set(rows.map(row => row.source))
  const source = sources.size > 1 ? 'mixed' : rows[0]?.source || ''
  const now = new Date()
  this.setData({
   offers: rows,
   platformCards: platformCards(rows, shoppingPlatformTargets, this.data.area),
   offerSource: source,
   offerTime: `${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')}`,
   quoteMessage: rows.length ? '' : '当前没有可比较的报价，请尝试其他配送区域。'
  })
 },
 loadShoppingOffers() {
  const { area, cloudReady, backendConfigured, selectedCount, offers, tab, fridgeStatus, backendGrocery, backendMarketLoading } = this.data
  if (tab !== 'compare' || fridgeStatus !== 'ready' || !selectedCount) return
  if (cloudReady && area.trim() && !offers.length) {
   this.fetchOffers({ automatic: true })
  } else if (!cloudReady && backendConfigured && !backendGrocery && !backendMarketLoading) {
   void this.loadBackendMarket({ automatic: true })
  }
 },
 async fetchOffers(event) {
  if (this.livePending || this.data.quoteSheet || this.data.fridgeStatus !== 'ready') return
  const { area, cloudReady, backendConfigured } = this.data
  const items = this.pickedItems()
  if (!items.length) return this.setData({ quoteMessage: '请勾选要购买的食材。' })
  if (!cloudReady) {
   if (backendConfigured) return this.loadBackendMarket()
   return this.setData({ quoteMessage: '实时平台报价尚未接入，可以手动录入价格。' })
  }
  if (!area.trim()) return this.setData({ quoteMessage: '请填写城市和配送区域。' })
  if (event?.automatic && this.automaticQuoteSignature === this.currentQuoteSignature) return
  const signature = this.currentQuoteSignature
  this.automaticQuoteSignature = signature
  this.livePending = true
  this.setData({ fetching: true, quoteMessage: '' })
  try {
   const { result } = await wx.cloud.callFunction({ name: 'comparePrices', data: { area: area.trim(), items } })
   if (signature !== this.currentQuoteSignature) return
   if (!result || result.error) {
    this.setData({ quoteMessage: result?.error || '获取报价失败，请稍后重试。' })
    return
   }
   const manual = this.offers.filter(offer => offer.source === 'manual')
   const incomingSource = result.source === 'demo' ? 'demo' : 'live'
   const allowedPlatforms = supportedPlatformsForArea(area)
   const live = Array.isArray(result.offers)
    ? result.offers
     .filter(offer => allowedPlatforms.some(p => p.match.test(offer.provider || '')))
     .map(offer => ({ ...offer, source: incomingSource }))
    : []
   this.showOffers([...live, ...manual])
   if (!allowedPlatforms.length) {
    this.setData({ quoteMessage: '当前定位暂不在小象、叮咚、盒马配送区域内。' })
   } else if (!this.data.offers.some(offer => offer.source === incomingSource)) {
    this.setData({ quoteMessage: '此配送区域未返回实时平台报价。' })
   }
  } catch (error) {
   if (signature === this.currentQuoteSignature) this.setData({ quoteMessage: '暂时无法连接报价服务。' })
  } finally {
   this.livePending = false
   this.setData({ fetching: false })
   if (signature !== this.currentQuoteSignature) this.loadShoppingOffers()
  }
 },
 openQuoteSheet() {
  if (!this.data.selectedCount) return this.setData({ quoteMessage: '请勾选要购买的食材。' })
  if (this.livePending) return
  this.manualSignature = this.currentQuoteSignature
  this.setData({ quoteSheet: true, quoteDraft: emptyQuote(), quoteMessage: '', manualError: '' })
 },
 closeQuoteSheet() {
  this.finishView({ quoteSheet: false })
 },
 editQuote(event) {
  this.setData({ ['quoteDraft.' + event.currentTarget.dataset.field]: event.detail.value, manualError: '' })
 },
 saveQuote() {
  const { quoteDraft, selectedCount } = this.data
  if (this.manualSignature !== this.currentQuoteSignature) {
   this.finishView({ quoteSheet: false, quoteMessage: '食材清单已变化，请按新清单重新录入。' })
   return
  }
  const provider = quoteDraft.provider.trim()
  const goodsCents = readCents(quoteDraft.goods)
  const feeCents = quoteDraft.fee.trim() ? readCents(quoteDraft.fee) : 0
  const url = quoteDraft.url.trim()
  const target = checkoutTarget({ url })
  if (!provider || goodsCents === null || feeCents === null || (url && !target)) {
   this.setData({ manualError: '请填写平台、正确的金额及有效的 HTTPS 链接（可选）。' })
   return
  }
  if (this.offers.filter(offer => offer.source === 'manual').length >= 30) {
   this.setData({ manualError: '最多录入 30 条报价。' })
   return
  }
  this.showOffers([...this.offers, { provider, goodsCents, feeCents, coveredCount: selectedCount, target, source: 'manual' }])
  this.finishView({ quoteSheet: false })
 },
 removeQuote(event) {
  const index = Number(event.currentTarget.dataset.id.replace('offer-', ''))
  if (this.offers[index]?.source !== 'manual') return
  const offers = this.offers.filter((_, i) => i !== index)
  if (offers.length) this.showOffers(offers)
  else this.clearOffers()
 },
 checkout(event) {
  const offer = this.data.offers.find(row => row.id === event.currentTarget.dataset.id)
  if (!offer?.target) return
  const { appId, path, url } = offer.target
  if (!appId) {
   wx.setClipboardData({ data: url })
   return
  }
  this.copyAndOpenPlatform({ appId, path })
 },
 chooseShoppingPlatform(event) {
  const card = this.data.platformCards.find(item => item.key === event.currentTarget.dataset.key)
  if (card) this.copyAndOpenPlatform(card.target)
 },
 copyAndOpenPlatform(target) {
  if (!this.copyShoppingList()) return
  if (!target?.appId) return
  wx.navigateToMiniProgram({
   appId: target.appId,
   path: target.path,
   fail: error => {
    if (!error.errMsg?.includes('cancel')) toast('无法打开该购买入口。')
   }
  })
 }
})
