const CD=p=>p.captureDraft,FS=p=>p.fridgeScope,TK=p=>p.data.todayKey,MD=p=>p.data.menuDate,FB=p=>p.data.fridgeBusy,MR=p=>p.data.mainRoom,FC=p=>p.data.fridgeCandidates,D=p=>p.data,DR=p=>p.data.room,DO=p=>p.data.roomOffline,DB=p=>p.data.roomBusy,DS=p=>p.data.saving,DT=p=>p.data.editorTarget,DE=p=>p.data.editor,DI=p=>p.data.signedIn,ds=e=>e.currentTarget.dataset,isArr=Array.isArray,isInt=Number.isInteger,S=String,B=Boolean,clk=()=>Date.now(),sd=(p,d,c)=>c?p.setData(d,c):p.setData(d),getS=k=>wx.getStorageSync(k),setS=(k,v)=>wx.setStorageSync(k,v),rmS=k=>wx.removeStorageSync(k),HH='生活用品',REV='review',DELTA_KEY='wanfan_agent_delta',ROOM_MISS='ROOM_NOT_FOUND'
const{analyzeText,normalizeIngredients}=require('../../utils/ingredients'),{shoppingList,readCents,quoteSignature,displayOffers,checkoutTarget,platformCards,supportedPlatformsForArea}=require('../../utils/shopping'),{shoppingPlatformTargets}=require('../../config'),rooms=require('../../utils/room-client'),sharePhotos=require('../../utils/share-photos'),shared=require('../../utils/shared-stock'),mediaSync=require('../../utils/media-sync'),{captureModeData,captureModeControls,candidates,photoDuration,recipeSubject,retainedHousehold}=require('../../utils/capture-mode'),api=require('../../utils/backend-client'),{photoRequest}=api,review=require('../../utils/photo-review'),{fridgeData,fridgeDraft,fridgeControls,readFridgeText,keepFridgeCat}=require('../../utils/fridge'),{plannerData,plannerControls}=require('../../utils/planner-controls'),{currentWeek,selectedDay}=require('../../utils/menu-calendar'),{shoppingControlsData,shoppingControls}=require('../../utils/shopping-controls'),{menuShareData,menuShareControls}=require('../../utils/menu-poster'),{onboardingData,onboardingControls,surveyFromLocal}=require('../../utils/onboarding'),{fullstackData,fullstackControls}=require('../../utils/fullstack-controls'),{getSessionEpoch,bumpSessionEpoch,applyAgentDeltaQueue,mergeFridgeSafety,pickStrongCat,keepSpoiledRemark,scrubFridgeItems,visualVerifiedNames,recordDraftAnalysis,syncTypedTokens,enrichFridgeRows,SPOILED_RE,HOUSEHOLD_CHEM_RE}=require('../../utils/agent-delta'),cookbook=require('../../utils/planner-recipes'),{cameraPreview,stickerData,canEncodeJpeg,reusablePreview,verifyPhotoCenter}=require('../../utils/camera-preview'),BUILD_LABEL='v3.3.0-agent',DISH_SEARCH_QUICK_TERMS=['红烧','番茄','鸡','牛肉','豆腐','汤']
let searchIndex
const searchText=s=>s.toLowerCase().replace(/马铃薯|洋芋/g,'土豆').replace(/西红柿|洋柿子/g,'番茄').replace(/西蓝花/g,'西兰花').replace(/包菜|圆白菜|甘蓝/g,'卷心菜').replace(/菜花|花椰菜/g,'花菜').replace(/地瓜/g,'红薯').replace(/青瓜/g,'黄瓜')
const indexRecipe=recipe=>{const title=S(recipe.title||'')
const ingNames=(recipe.items||[]).map(([name])=>name),metaParts=[recipe.dishType,recipe.flavor,recipe.cuisine,recipe.highlight,...(recipe.tags||[]),...ingNames].filter(B)
return{recipe,titleLower:searchText(title),ingLower:ingNames.map(searchText),haystack:searchText([title,...metaParts].join(' ')),meta:[recipe.flavor||recipe.dishType,ingNames.slice(0,4).join('、')].filter(B).join(' · ')}}
function searchRecommendRecipes(rawQuery){const clean=S(rawQuery||'').trim()
if(!clean)return{total:0,results:[]}
const terms=searchText(clean).split(/[\s,，、；;]+/).filter(B)
if(!terms.length)return{total:0,results:[]}
searchIndex||=cookbook.searchRecipes.map(indexRecipe)
const scored=[]
for(const entry of searchIndex){if(!terms.every(term=>entry.haystack.includes(term)))continue
let score=entry.recipe.home?4:0
for(const term of terms){if(entry.titleLower===term)score+=100
else if(entry.titleLower.startsWith(term))score+=60
else if(entry.titleLower.includes(term))score+=40
else if(entry.ingLower.some(name=>name.includes(term)))score+=20
else score+=10}
scored.push({score,item:{id:entry.recipe.id,title:entry.recipe.title,photo:entry.recipe.photo||'',meta:entry.meta}})}
scored.sort((a,b)=>b.score-a.score||a.item.title.length-b.item.title.length)
return{total:scored.length,results:scored.slice(0,15).map(entry=>entry.item)}}
function recipeToDraftData(recipe){const ingredients=(recipe.items||[]).map(([name,amount])=>{const info=cookbook.getIngredientInfo(name)
return{rowId:id(),name,amount:amount??'',unit:info?.unit||'克'}})
const notes=(recipe.steps||[]).map((s,idx)=>`${idx + 1}. ${s.text}`).join('\n')
return{title:recipe.title,recipeId:recipe.id,remark:'',notes,ingredients,photo:recipe.photo||'',steps:(recipe.steps||[]).map(s=>({...s}))}}
const STORAGE='dinner-menu-v1',GUEST_STORAGE='dinner-guest-v1',SESSION_STORAGE='dinner-session-v1',settingsTitles={main:'设置',profile:'编辑资料',manage:'管理菜单',join:'加入共享菜单',weekly:'5 日计划',createMenu:'创建新菜单',renameMenu:'编辑菜单名',menuInvite:'邀请'},renameFields={menu:'name',fridge:'fridgeName',recipes:'recipesName'},sampleDishes=[['chicken','彩椒鸡腿肉','0067',[['鸡腿肉',300,'克'],['红椒',1,'个'],['青椒',1,'个']],'鸡腿肉去骨切块腌制，彩椒切条。',6,'煎香鸡腿肉后放入彩椒翻炒均匀。',6,240,'我想吃这个屁屁～，好久没吃啦～'],['egg','葱花蒸蛋','0238',[['鸡蛋',3,'个'],['小葱',1,'根']],'鸡蛋加温水打匀撇去浮沫，小葱切葱花。',3,'上锅小火蒸 8 分钟，撒葱花淋少许生抽。',8,480],['soup','西葫芦蛋汤','0293',[['西葫芦',1,'根'],['鸡蛋',2,'个'],['小葱',1,'根']],'西葫芦切片，鸡蛋打散。',3,'锅中煮开后下西葫芦片，淋蛋液撒葱花。',5,300]].map(([key,title,photo,rows,prep,minutes,text,cook,timer,remark])=>({id:'sample-'+key,title,sample:true,photo:'/assets/dishes/hz'+photo+'.jpg',...(remark?{remark}:{}),notes:'食材：'+rows.map(row=>row.join(' ')).join('、')+'\n1. '+prep+'\n2. '+text,steps:[{phase:'prep',text:prep,minutes},{phase:key==='chicken'?'active_fry':'passive',text,minutes:cook,timer}],ingredients:rows.map(([name,amount,unit])=>({name,amount,unit}))})),legacySampleIds=new Set(['sample-tomato','sample-lettuce']),emptyDraft=()=>({title:'',remark:'',notes:'',ingredients:[]}),emptyQuote=()=>({provider:'',goods:'',fee:'',url:''})
async function readSubject(path,options){try{return await review.subject(path,options)}catch(_){return null}}
function fridgeSubject(page,subject){if(subject?.kind!=='食物')return subject
const choices=new Set(isArr(subject.alternatives)?subject.alternatives.filter(B):[])
choices.delete(subject.name)
if(choices.size<2)page.localFoodAlternatives(subject.name).forEach(name=>choices.add(name))
return choices.size?{...subject,alternatives:[...choices].slice(0,2)}:subject}
function toast(title){wx.showToast({title,icon:'none',duration:2400})}
function canShoot(page){const d=page.data
return d.editor&&d.editorMode==='camera'&&!d.localSticker&&!page.captureDraft?.path&&!(d.editorTarget==='fridge'?d.fridgePhoto||d.fridgePhotoRef:d.photo||d.photoRef)}
function id(){return clk().toString(36)+'-'+Math.random().toString(36).slice(2,11)}
function isUntouchedLegacyDemo(stored){if(!stored||!isArr(stored.dishes)||!stored.dayMenus||typeof stored.dayMenus!=='object')return false
if(isArr(stored.fridgeItems)&&stored.fridgeItems.length)return false
const allDayDishes=Object.values(stored.dayMenus).flat().filter(B),all=[...stored.dishes,...allDayDishes]
return all.length>0&&all.every(dish=>dish.sample===true&&legacySampleIds.has(dish.id))}
function safeStorage(stored,todayKey){let out
if(isUntouchedLegacyDemo(stored)){out={...stored,dishes:[],dayMenus:{[todayKey]:sampleDishes}}}
else if(stored&&isArr(stored.dishes)&&stored.dayMenus&&typeof stored.dayMenus==='object')out=stored
else if(isArr(stored?.dishes)){out={...stored,dishes:stored.dishes.filter(dish=>!dish.planned),dayMenus:{[todayKey]:stored.dishes}}}
else out={...stored,dishes:[],dayMenus:{[todayKey]:sampleDishes}}
const sc=scrubFridgeItems(out.fridgeItems,todayKey)
return sc.changed?{...out,fridgeItems:sc.items}:out}
const dishEmojiRules=[[/面|粉|米线|乌冬|年糕/,'🍜','gold'],[/饺|抄手|馄饨|云吞|包子|烧麦|锅贴|小笼|汤包|馒头|花卷/,'🥟','gold'],[/炒饭|盖饭|拌饭|焖饭|咖喱|煲仔饭|卤肉饭|菜饭/,'🍛','gold'],[/饭团|米饭|粥|发糕/,'🍚','gold'],[/虾/,'🍤','tomato'],[/蟹/,'🦀','tomato'],[/鱼|鲈|鲫|鳕|鲳|鲷|鳊|鳙|鳜|鳗|鳝|石斑|多宝|比目|罗非|龙利/,'🐟','plum'],[/蛤|扇贝|生蚝|牡蛎|鱿鱼|海鲜|花甲|蛏|海螺|鲍鱼|干贝|鲜贝|青口|西施舌/,'🦪','plum'],[/排骨|猪蹄|羊排|大骨|棒骨|大排/,'🍖','tomato'],[/鸡|鸭|鹅/,'🍗','gold'],[/牛|猪|羊|五花肉|红烧肉|回锅肉|扣肉|里脊|肉末|肉丝|肉片|培根|腊肉|咸肉|香肠|火腿|肉丸|狮子头|卤肉|粉蒸肉/,'🥩','tomato'],[/番茄|西红柿/,'🍅','tomato'],[/茄子/,'🍆','plum'],[/土豆|地三鲜|薯|芋头|芋艿/,'🥔','gold'],[/玉米/,'🌽','gold'],[/西兰花|花菜|菜花/,'🥦','green'],[/口蘑|木耳|姬松茸|竹荪|菇|菌/,'🍄','plum'],[/青椒|红椒|彩椒|尖椒|虎皮椒|杭椒|甜椒/,'🫑','green'],[/辣椒|麻辣|水煮|毛血旺|剁椒|泡椒|酸辣|香辣|藤椒/,'🌶️','tomato'],[/萝卜|藕|山药|南瓜|板栗|笋/,'🥕','tomato'],[/汤|煲|羹|炖|火锅|麻辣烫|冒菜|干锅|香锅/,'🍲','tomato'],[/豆腐|豆干|香干|白干|腐竹|千张|豆皮|烤麸|面筋|魔芋/,'🧈','gold'],[/蛋|玉子/,'🍳','gold'],[/生菜|青菜|菠菜|白菜|包菜|卷心菜|油麦菜|空心菜|茼蒿|芹菜|黄瓜|西葫芦|丝瓜|冬瓜|苦瓜|豆角|四季豆|毛豆|豌豆|韭菜|芦笋|蒜苔|豆芽|沙拉|素/,'🥬','green'],[/汉堡/,'🍔','gold'],[/披萨/,'🍕','tomato'],[/三明治|吐司|面包/,'🥪','gold'],[/蛋糕|布丁|松饼|华夫|甜/,'🍰','plum']]
function pickDishEmoji(dish,index=0){const title=S(dish?.title||'')
const ingredientsText=(dish?.ingredients||[]).map(item=>item.name).join(' '),fallbackText=`${ingredientsText} ${dish?.notes || ''}`
for(const text of[title,fallbackText]){for(const[pattern,mark,color]of dishEmojiRules)if(pattern.test(text))return{mark,color}}
const defaults=[{mark:'🥘',color:'tomato'},{mark:'🍲',color:'gold'},{mark:'🥗',color:'green'},{mark:'🍱',color:'plum'}]
let hash=index
for(const ch of title)hash=(hash*31+ch.charCodeAt(0))>>>0
return defaults[hash%defaults.length]}
function displayDish(dish,index){const visual=pickDishEmoji(dish,index)
const names=(dish.ingredients||[]).map(item=>item.name).filter(B)
return{...dish,mark:visual.mark,color:visual.color,hint:names.join('、')}}
Page({...captureModeControls,...cameraPreview,...plannerControls,...fridgeControls,...shoppingControls,...menuShareControls,...onboardingControls,...fullstackControls,data:{...captureModeData,stickerHasShadow:false,buildLabel:BUILD_LABEL,cameraHint:'',cameraZoom:1,cameraMaxZoom:1,cameraZoomSteps:[],shutterPending:false,shutterHint:'',shutterSticker:'',deviceOnly:false,previewOnce:false,visitedTabs:{menu:true,fridge:false,recipes:false},...plannerData,...fridgeData,...shoppingControlsData,...menuShareData,...sharePhotos.empty,...onboardingData,...fullstackData,statusHeight:20,navHeight:46,navRight:96,tab:'menu',settingsPanel:'main',settingsField:'',settingsTitle:'设置',signedIn:true,accountBusy:false,avatarPath:'',profileAvatarDraft:'',profileNameDraft:'',profileMessage:'',nicknameSaved:false,savedRooms:[],mainRoom:null,extraRooms:[],menuCount:1,todayKey:'',weekDates:[],menuDate:'',menuDateLabel:'',isToday:true,cloudReady:false,dishes:[],recipeLibrary:[],shopping:[],selectedCount:0,swipeOpen:'',menuSheet:false,renameSheet:false,renameTargets:Object.keys(renameFields),readOnlyHint:'当前为仅查看权限，如需修改请联系管理员',shareActionSheet:false,inviteSheet:false,joinSheet:false,collabCoverPhoto:'',invitePreview:null,invitePreviewLoading:false,invitePreviewError:'',deletingDish:false,editor:false,editingDishId:'',editorTarget:'menu',editorMode:'text',cameraDenied:false,processingPhoto:false,subject:null,dishPicks:[],draft:emptyDraft(),photo:'',photoRef:'',dishSearchQuery:'',dishSearchResults:[],dishSearchTotal:0,dishSearchQuickTerms:DISH_SEARCH_QUICK_TERMS,analyzing:false,saving:false,editorMessage:'',room:null,roomOffline:'',pendingRoomCode:'',canRecoverRoom:false,roomBusy:false,roomName:'',nickname:'',invite:'',roomMessage:'',area:'',locatingArea:false,fetching:false,offers:[],platformCards:platformCards([],shoppingPlatformTargets,''),offerSource:'',offerTime:'',quoteMessage:'',quoteSheet:false,manualError:'',quoteDraft:emptyQuote()},onLoad(query={}){setTimeout(()=>{if(!this.unloaded)mediaSync.pruneMediaCache()},1500)
const calendar=currentWeek(),signedIn=getS(SESSION_STORAGE)!=='signed-out'
this.storageKey=signedIn?STORAGE:GUEST_STORAGE
const stored=getS(this.storageKey)
this.local=safeStorage(stored,calendar.todayKey)
if((isArr(stored?.dishes)&&!stored.dayMenus)||isUntouchedLegacyDemo(stored)||this.local.fridgeItems!==stored?.fridgeItems)this.saveLocal({})
this.skippedIngredients=new Set()
this.active=false
this.unloaded=false
this.fullstackReleased=false
this.roomVersion=0
this._roomPayload=null
this.offers=[]
this.livePending=false
const windowInfo=wx.getWindowInfo?wx.getWindowInfo():(wx.getSystemInfoSync?wx.getSystemInfoSync():{statusBarHeight:20,windowWidth:375}),capsule=wx.getMenuButtonBoundingClientRect?wx.getMenuButtonBoundingClientRect():null,statusHeight=windowInfo.statusBarHeight||20,navHeight=capsule?.height?Math.max(40,(capsule.top-statusHeight)*2+capsule.height):44,navRight=capsule?.left?Math.max(88,windowInfo.windowWidth-capsule.left+8):96,invite=rooms.extractInviteCode(query.code||''),needOnboarding=!invite&&!this.local.onboarded
sd(this,{statusHeight,navHeight,navRight,...calendar,...selectedDay(calendar.todayKey,calendar),signedIn,cloudReady:getApp().globalData.cloudReady,backendConfigured:api.isConfigured(),backendAddress:api.getApiBaseUrl(),...this.workspaceData(),...surveyFromLocal(this.local),...(needOnboarding?{tab:'welcome'}:{}),...(invite?{invite,tab:'menu',joinSheet:true}:{})})
const knownCode=this.local.roomCode||MR(this)?.code
this._inviteColdStart=B(invite&&signedIn&&knownCode)
const cachedOwner=!invite&&signedIn&&knownCode?shared.read(knownCode):null
if(cachedOwner?.room){this.applyRoom(cachedOwner.room,cachedOwner.fridge,true)}else{this.resetFridge()
this.applyDishes(this.activeMenuDishes())}
this.refreshPlan()
if(invite){this.previewInviteCode(invite)}else if(signedIn){this.restoreRoom(knownCode)}},workspaceData(){const area=this.local.area||'浙江省杭州市西湖区'
return{...this.menuNames(null,isArr(this.local.savedRooms)?this.local.savedRooms:[]),area,backendCity:this.local.backendCity||null,platformCards:platformCards([],shoppingPlatformTargets,area),nickname:this.local.nickname||'',nicknameSaved:B(this.local.nickname),avatarPath:this.local.avatarPath||'',planOptions:{...plannerData.planOptions,...this.local.planOptions}}},onShow(){this.active=true
this.startPolling()
if(DE(this)){if(TK(this)&&currentWeek().todayKey!==TK(this))this._calendarRefreshPending=true
const selection=this.captureSelection
if(selection&&!selection.inlineCamera){clearTimeout(selection.timer)
selection.timer=setTimeout(()=>{if(!this.active||selection!==this.captureSelection)return
this.clearCaptureSelection()
sd(this,{[DT(this)==='fridge'?'fridgeMessage':'editorMessage']:'未收到照片，请重新拍摄或选择。'})
this.onCameraReady()},2000)
return}
if(D(this).tablePhoto&&CD(this)?.imageSize)return this.updateFocus()
return this.onCameraReady()}
const appliedCloud=this.consumeSnapshot()
this.applyPendingAgentDelta()
this.refreshCalendar()
if(this._roomRestoring)return
const now=clk()
if(!appliedCloud&&(DR(this)||D(this).pendingRoomCode)){if(DO(this)||now-(this.lastRoomSyncAt||0)>=3000)this.retryRoom()}
if(!appliedCloud&&(D(this).fridgeStatus!=='ready'||now-(this.fridgeSyncedAt||0)>=3000)){this.refreshFridge()}},consumeSnapshot(){if(DE(this))return
const pending=this._pendingOwnedRoom
this._pendingOwnedRoom=null
if(pending&&!this.unloaded&&!DR(this)&&DI(this)&&pending.version===this.roomVersion&&pending.epoch===getSessionEpoch()&&pending.key===this.storageKey){try{if(this.applyRoom(pending.room)!==false)this.rememberRoom(pending.room)
return true}catch(error){sd(this,{roomMessage:error.message})}}
const snap=this._pendingCloudSnapshot
this._pendingCloudSnapshot=null
const room=DR(this)
if(!snap||snap.storageKey!==this.storageKey||snap.sessionEpoch!==getSessionEpoch()||snap.roomCode!==(room?.code||'')||snap.selfId!==(room?.selfId||'')||(room&&!snap.selfId)||(snap.room&&(snap.room.code!==snap.roomCode||snap.room.selfId!==snap.selfId)))return
try{if(snap.room&&snap.room.revision>=room.revision&&!(snap.room===this._roomPayload&&snap.room.revision===room.revision))this.applyRoom(snap.room)
if(snap.fridge)this.applyFridgeSnapshot(snap.fridge)
return true}catch(_){}},openAgentPage(){const pending=this.ownedRoomPending()
if(pending)return toast(pending)
const fridgeScope=DR(this)?'room':(this.usesCloudFridge()?'personal_cloud':'local'),menuRoom=this.currentMenuRoom(),shown=D(this).fridgeItems||[]
const slimFridge=item=>{const fullRemark=S(item.remark||'')
const spoiled=SPOILED_RE.test(fullRemark),remark=spoiled&&!SPOILED_RE.test(fullRemark.slice(0,80))
?(fullRemark.slice(0,75)+'；已变质'):fullRemark.slice(0,80)
const rc=typeof item.rawCategory==='string'?item.rawCategory.trim():'',cat=rc&&!/^(?:其他|其他食材|待分类|食材)$/.test(rc)?rc:(item.category&&item.category!=='其他食材'?item.category:'')
return{name:item.name,amount:item.amount??null,unit:item.unit||'',storedDate:item.storedDate||'',expiryDate:item.expiryDate||'',remark,...(cat?{category:cat}:{}),...mergeFridgeSafety(item),...(spoiled||item.freshness===REV?{freshness:REV}:{})}}
const rawFridgeItems=(fridgeScope==='local'&&this.local?.fridgeItems||shown).map(slimFridge),slimDish=d=>({id:d.id,title:d.title,...(d.pinned?{pinned:true}:{}),...(d.planned?{planned:true}:{}),ingredients:(d.ingredients||[]).slice(0,12).map(i=>({name:i.name}))}),ctx={storageKey:this.storageKey||'',sessionEpoch:getSessionEpoch(),fridgeScope,roomCode:DR(this)?.code||'',selfId:DR(this)?.selfId||'',menuRoomCode:menuRoom?.code||'',menuRoomAccountMenu:B(menuRoom?.accountMenu),canEdit:this.canEditActiveMenu(),roomOffline:DO(this)||'',fridgeRevision:D(this).fridgeStatus==='ready'&&Number.isSafeInteger(this.fridgeRevision)&&this.fridgeRevision>=0?this.fridgeRevision:null,todayKey:TK(this)||'',menuDate:MD(this)||'',menuName:menuRoom?menuRoom.name:(D(this).personalName||D(this).displayMenuName||'我的菜单'),area:D(this).area||'',planOptions:D(this).planOptions||{},fridgeItems:this.fridgePlanItems(MD(this)).slice(0,80).map(slimFridge),rawFridgeItems:rawFridgeItems.slice(0,80),localFridgeNames:rawFridgeItems.map(item=>S(item?.name||'').trim()).filter(B),dishes:(this.activeMenuDishes()||[]).slice(0,50).map(slimDish),recipes:(D(this).recipeLibrary||[]).slice(0,120).map(slimDish)}
let storedOk=false
try{setS('wanfan_agent_ctx',ctx)
storedOk=true}catch(_){try{rmS('wanfan_agent_ctx')}catch(_){}}
wx.navigateTo({url:'/agent/index',success:res=>{if(res?.eventChannel?.emit)res.eventChannel.emit('agentContext',ctx)},fail:()=>{toast(storedOk?'暂时无法打开 AI 厨师，请重试。':'存储空间不足，暂时无法打开 AI 厨师。')}})},applyPendingAgentDelta(actionId){if(this.ownedRoomPending())return false
let queue
try{queue=getS(DELTA_KEY)
if(!isArr(queue)||!queue.length)return false}catch(_){return false}
const{remaining,dishesChanged,fridgeChanged,errorMessage}=applyAgentDeltaQueue(queue,{storageKey:this.storageKey||'',sessionEpoch:getSessionEpoch(),menuDate:MD(this)||'',todayKey:TK(this)||'',local:this.local,planOptions:D(this).planOptions||null,saveLocal:changes=>this.saveLocal(changes)})
try{if(remaining.length)setS(DELTA_KEY,remaining)
else rmS(DELTA_KEY)}catch(_){}
if(errorMessage)toast(errorMessage)
if(fridgeChanged&&!this.usesCloudFridge()){sd(this,this.fridgeDateData(TK(this),this.local.fridgeItems))
this.applyDishes(this.activeMenuDishes())}else if(dishesChanged)this.applyDishes(this.activeMenuDishes())
return actionId?!!this.local.appliedAgentActions?.includes(actionId):!remaining.some(e=>e.storageKey===this.storageKey)},onHide(){this.active=false
if(CD(this)?.cropping){CD(this).cropping=null
sd(this,{cropping:false})}
if(this.captureSelection?.inlineCamera)this.clearCaptureSelection()
else if(this.captureSelection){clearTimeout(this.captureSelection.timer)
this.captureSelection.hiddenAt=clk()}
this.stopCameraPreview()
this.cancelDishSwipe()
this.stopPolling()},onUnload(){this.unloaded=true
this.roomVersion=(this.roomVersion||0)+1
this.cancelPlan()
this.sharePhotos=null
this.releaseCapture()
this.householdNames=this.pendingReviewNames=this.pendingDetectedMeta=null
this.active=false
this.dishPhotoView=null
this.menuShareRequest=null
this.fridgeScope=null
this.fridgeRead=null
this.releaseFullstack()
this.cancelDishSwipe()
this.stopPolling()},onShareAppMessage(event){const room=DR(this)
if(room&&!DO(this)&&event?.target?.dataset?.invite){const host=D(this).nickname||room.ownerName||'好友'
return{title:`${host}邀请你共同编辑菜单「${room.name}」`,imageUrl:'/assets/figma/poster-header.png',path:`/pages/index/index?code=${encodeURIComponent(room.code)}`}}
return{title:'今天吃啥 · 一起定晚饭菜单',path:'/pages/index/index'}},saveLocal(changes){if(this.unloaded)return false
const next={...this.local,...changes}
try{setS(this.storageKey,next)
this.local=next
if(['nickname','personalMenuName','fridgeName','recipesName'].some(key=>key in changes))sd(this,this.menuNames())
return true}catch(error){toast('保存失败，请检查设备存储空间。')
return false}},menuNames(room=DR(this),savedRooms=D(this).savedRooms){const{nickname,personalMenuName,fridgeName,recipesName}=this.local
const personalName=personalMenuName||(nickname?nickname+'的菜单':'我的菜单')
return{...rooms.menuCatalog(savedRooms,personalName,this.local.accountCode),personalName,displayMenuName:room?room.name:personalName,displayFridgeName:room?room.fridgeName||(room.owned&&!room.independent&&room.memberCount<=1?'我的冰箱':'菜单冰箱'):fridgeName||'我的冰箱',displayRecipesName:(room?room.recipesName:recipesName)||'拿手菜单'}},canEditActiveMenu(){return!DO(this)&&DR(this)?.canEdit!==false},ownedRoomPending(){if(DR(this)||this.local?.usePersonalMenu)return''
const failed=this._ownedRoomFailed?.key===this.storageKey&&this._ownedRoomFailed?.epoch===getSessionEpoch()
if(!this._roomRestoring&&!this._pendingOwnedRoom&&!failed)return''
if(failed)void this.restoreRoom('')
return this._pendingOwnedRoom?'已找到默认菜单，请关闭编辑后在该菜单中操作。'
:failed?'默认菜单暂未同步成功，正在重试，请稍候。':'菜单正在同步，请稍候。'},readyToSaveEditor(){const pending=this.ownedRoomPending()
if(pending){sd(this,{[DT(this)==='fridge'?'fridgeMessage':'editorMessage']:pending})
return false}
return true},requireMenuEditor(){if(this.canEditActiveMenu())return true
toast(DO(this)?'共享菜单待同步，请先重试。':rooms.READ_ONLY)
return false},finishView(patch){if(patch)sd(this,patch)
if(this._calendarRefreshPending)this.refreshCalendar()},refreshCalendar(){if(!TK(this)||!this.local)return
const calendar=currentWeek()
if(calendar.todayKey===TK(this)){this._calendarRefreshPending=false
return}
if(DE(this)||D(this).quoteSheet||DB(this)||D(this).planSaving||this.planPending){this._calendarRefreshPending=true
return}
this._calendarRefreshPending=false
this.cancelDishSwipe()
const date=D(this).isToday?calendar.todayKey:MD(this)
sd(this,{...calendar,...selectedDay(date,calendar),...this.fridgeDateData(calendar.todayKey)})
if(D(this).basketScope==='week'&&this.weekDishes?.length&&this.refreshWeekDishDates){this.weekDishes=this.refreshWeekDishDates(this.weekDishes)}
this.applyDishes(this.activeMenuDishes())},pickCalendarDate(event){const date=ds(event).date
if(date===MD(this)||DS(this)||DB(this)||D(this).planSaving||D(this).deletingDish)return
this.selectMenuDate(date)},selectMenuDate(date,{refreshWeek=false}={}){if(date!==MD(this))this.cancelPlan()
this.cancelDishSwipe()
const dayPatch={...selectedDay(date,this.data),basketScope:'menu',swipeOpen:''}
Object.assign(this.data,dayPatch)
this.applyDishes(this.activeMenuDishes(),dayPatch,{skipWeekDates:!refreshWeek})},fullRoom(){const room=DR(this),raw=this._roomPayload
if(!room||this.storageKey===GUEST_STORAGE)return null
if(!raw||raw.code!==room.code||raw.selfId!==room.selfId)return room
return this._roomKey===this.storageKey&&this._roomEpoch===getSessionEpoch()?raw:null},currentMenuRoom(){const room=this.fullRoom()
const{isToday,menuDate}=this.data
if(room?.accountMenu)return{...room,dishes:room.dayMenus?.[menuDate]||[]}
return isToday?room:null},personalDayDishes(date=MD(this)){const dishes=this.local?.dayMenus?.[date]
return isArr(dishes)?dishes:[]},saveDayMenu(dishes,changes={}){return this.saveLocal({...changes,dayMenus:{...this.local.dayMenus,[MD(this)]:dishes}})},activeMenuDishes(){return this.currentMenuRoom()?.dishes||this.personalDayDishes()},decorateWeekDates(weekDates=D(this).weekDates,todayKey=TK(this)){const room=this.fullRoom()
return(weekDates||[]).map(item=>{const dayList=room?.accountMenu
?room.dayMenus?.[item.key]
:(room&&item.key===todayKey?room.dishes:this.local?.dayMenus?.[item.key])
return{...item,hasDishes:B(isArr(dayList)&&dayList.length),isFuture:B(todayKey&&item.key>todayKey)}})},syncShoppingView(dishes=this.activeMenuDishes(),patch){const basketDishes=D(this).basketScope==='week'
?(this.refreshWeekDishDates?(this.weekDishes=this.refreshWeekDishDates(this.weekDishes)):this.weekDishes)
:dishes
const shopping=shoppingList(basketDishes||dishes),selection=this.decorateShopping(shopping),signature=quoteSignature(selection.shopping.filter(item=>item.picked),D(this).area)
let offerPatch=null
if(this.currentQuoteSignature!==signature){this.currentQuoteSignature=signature
if(this.offersResetPatch)offerPatch=this.offersResetPatch()
else this.clearOffers()}
sd(this,{...(offerPatch||{}),...(patch||{}),...selection})
this.syncBackendMarket()
return selection},recipePatch(hydrate=D(this).tab==='recipes'||D(this).visitedTabs?.recipes){const room=this.fullRoom()
const source=room?room.recipes:this.local.dishes,prev=this._recipeViewToken
if(prev&&prev.source===source&&(!hydrate||prev.hydrate))return{}
const token=this._recipeViewToken={source,hydrate},valid=()=>!this.unloaded&&this._recipeViewToken===token,rows=(room?source||[]:source.filter(d=>!d.planned)).map(displayDish)
const recipeLibrary=hydrate?mediaSync.hydratePhotoItems(rows,items=>{if(valid())sd(this,{recipeLibrary:items})},valid):rows.map(d=>{const ref=d.photoRef||d.photo
return mediaSync.isMediaRef(ref)?{...d,photoRef:ref,photo:mediaSync.getCachedPath(ref)}:d})
return{recipeLibrary}},applyDishes(dishes,extraPatch=null,{skipWeekDates=false}={}){const view=this.dishPhotoView={}
const isCurrent=()=>!this.unloaded&&view===this.dishPhotoView,menu=dishes.slice().sort((a,b)=>Number(b.pinned===true)-Number(a.pinned===true))
const displayed=mediaSync.hydratePhotoItems(menu.map(displayDish),nextDishes=>{if(!isCurrent())return
const patch={dishes:nextDishes,collabCoverPhoto:nextDishes.find(item=>item.photo)?.photo||''}
if(!D(this).tablePhoto&&!D(this).showFrameSource&&!CD(this)){const photo=mediaSync.getCachedPath(D(this).photoRef)
if(photo&&photo!==D(this).photo)patch.photo=photo}
sd(this,patch)},isCurrent)
this.syncShoppingView(dishes,{...(extraPatch||{}),dishes:displayed,collabCoverPhoto:displayed.find(d=>d.photo)?.photo||'',...(skipWeekDates?{}:{weekDates:this.decorateWeekDates()}),...this.recipePatch()})},offersResetPatch(area=D(this).area){const clean=!this.offers?.length&&!D(this).offers?.length&&!D(this).offerSource&&!D(this).offerTime&&!D(this).quoteMessage
this.offers=[]
this.automaticQuoteSignature=null
if(clean&&this._cardsArea===area)return{}
this._cardsArea=area
return{offers:[],platformCards:platformCards([],shoppingPlatformTargets,area),offerSource:'',offerTime:'',quoteMessage:''}},clearOffers(){const patch=this.offersResetPatch()
if(Object.keys(patch).length)sd(this,patch)},switchTab(event){const tab=ds(event).tab
if(tab===D(this).tab)return
this.keepFridgeEdits()
if(tab==='settings'&&['menu','fridge','recipes'].includes(D(this).tab)){this.settingsReturnTab=D(this).tab}
this.cancelDishSwipe()
const visit=['menu','fridge','recipes'].includes(tab)&&!D(this).visitedTabs?.[tab]
?{[`visitedTabs.${tab}`]:true}:{}
sd(this,{tab,...visit,swipeOpen:'',menuSheet:false,...(tab==='recipes'?this.recipePatch(true):{}),...(tab==='settings'?{settingsPanel:'main',settingsTitle:settingsTitles.main,settingsField:''}:{})})
const scrollTop=()=>wx.pageScrollTo({scrollTop:0,duration:0})
if(typeof wx.nextTick==='function')wx.nextTick(scrollTop)
else scrollTop()
if(tab==='fridge'||tab==='compare'){if(D(this).fridgeStatus!=='ready'||clk()-(this.fridgeSyncedAt||0)>=3500){this.refreshFridge()}}
if(tab==='compare')this.loadShoppingOffers()
if(tab==='settings'){this.fetchSavedMenus()
void this.probeBackendHealth()}},openMenuShopping(event){this.useMenuBasket()
this.switchTab(event)},openMenuSwitcher(){const{tab,settingsPanel,roomBusy,saving,planSaving,deletingDish}=this.data
if((tab!=='menu'&&!(tab==='settings'&&settingsPanel==='manage'))||roomBusy||saving||planSaving||deletingDish)return
this.cancelDishSwipe()
sd(this,{menuSheet:true,roomMessage:'',swipeOpen:''})
this.fetchSavedMenus()},closeMenuSwitcher(){if(!DB(this))sd(this,{menuSheet:false})},rollbackView(){const{room,menuDate}=this.data
const view=this.dishPhotoView
return()=>{if(!this.unloaded&&room===DR(this)&&menuDate===MD(this)&&view===this.dishPhotoView){this.applyDishes(this.activeMenuDishes())}}},async toggleDishPin(event){const pending=this.ownedRoomPending()
if(pending)return toast(pending)
if(!this.requireMenuEditor())return
const{menuDate,roomBusy,planSaving,saving,deletingDish}=this.data
if(roomBusy||planSaving||saving||deletingDish||this.pinningDish)return
const{id}=ds(event),dishes=this.activeMenuDishes(),dish=dishes.find(item=>item.id===id)
if(!dish)return
const pinned=dish.pinned!==true,room=this.currentMenuRoom(),next={...dish,pinned},updated=pinned?[next,...dishes.filter(item=>item.id!==id)]:dishes.map(item=>item.id===id?next:item)
if(!room){if(this.saveDayMenu(updated))this.applyDishes(updated,{swipeOpen:''})
else if(D(this).swipeOpen)sd(this,{swipeOpen:''})
return}
const rollback=this.rollbackView()
this.pinningDish=true
const optimistic=(D(this).dishes||[]).map(item=>item.id===id?{...item,pinned}:item).sort((a,b)=>Number(b.pinned===true)-Number(a.pinned===true))
sd(this,{swipeOpen:'',dishes:optimistic})
try{await this.mutateRoom(()=>rooms.setPinned({code:room.code,date:menuDate,dishId:id,pinned,version:dish.version}))}catch(error){rollback()
toast(error.message||'暂时无法更新置顶，请重试。')
if(error.code==='DISH_CONFLICT')void this.refreshRoom()}finally{this.pinningDish=false}},openSettingsPanel(event){const{panel}=ds(event)
if(!settingsTitles[panel]||(!DI(this)&&panel!=='weekly'))return
if(panel==='renameMenu'&&!this.requireMenuEditor())return
this.showSettingsPanel(panel)},showSettingsPanel(panel,extra=null){const profile=panel==='profile'?{profileNameDraft:D(this).nickname,profileAvatarDraft:D(this).avatarPath,profileMessage:''}:{}
const menuForm=['createMenu','renameMenu','menuInvite'].includes(panel)
?{roomName:panel==='renameMenu'?D(this).displayMenuName:''}:{}
sd(this,{...(extra||{}),settingsPanel:panel,settingsTitle:settingsTitles[panel],roomMessage:'',swipeOpen:'',...profile,...menuForm})
if(panel==='weekly'&&D(this).planOptions.mode!=='weekly')this.refreshPlan({mode:'weekly'},true)
if(panel==='manage'||panel==='main')this.fetchSavedMenus()
wx.pageScrollTo({scrollTop:0,duration:0})},leaveSettingsPanel(){if(D(this).accountBusy||DB(this))return
if(this._hasPendingTasteDraft)this.commitPlanTasteText()
const{settingsPanel}=this.data
if(settingsPanel==='main')this.switchTab({currentTarget:{dataset:{tab:this.settingsReturnTab||'menu'}}})
else this.showSettingsPanel(['createMenu','renameMenu','menuInvite'].includes(settingsPanel)?'manage':'main')},toggleSettingsField(event){const{field}=ds(event)
sd(this,{settingsField:D(this).settingsField===field?'':field})},editProfileName(event){sd(this,{profileNameDraft:event.detail.value,profileMessage:''})},chooseProfileAvatar(){if(D(this).accountBusy)return
this.selectImage({success:profileAvatarDraft=>sd(this,{profileAvatarDraft,profileMessage:''}),fail:profileMessage=>{if(profileMessage)sd(this,{profileMessage})}})},async saveProfile(){if(!DI(this)||D(this).accountBusy)return
const nickname=D(this).profileNameDraft.trim()
if(!nickname)return sd(this,{profileMessage:'请输入昵称。'})
const previous=D(this).avatarPath,files=wx.getFileSystemManager?.()
let avatarPath=D(this).profileAvatarDraft
sd(this,{accountBusy:true,profileMessage:''})
try{if(avatarPath&&avatarPath!==previous&&files){avatarPath=await new Promise((resolve,reject)=>files.saveFile({tempFilePath:avatarPath,success:result=>resolve(result.savedFilePath),fail:reject}))}
if(!this.saveLocal({nickname,avatarPath})){if(avatarPath&&avatarPath!==previous)files?.removeSavedFile({filePath:avatarPath})
return}
if(previous&&previous!==avatarPath)files?.removeSavedFile({filePath:previous})
sd(this,{nickname,nicknameSaved:true,avatarPath})
this.showSettingsPanel('main')}catch(_){sd(this,{profileMessage:'头像暂时无法保存，请重新选择。'})}finally{sd(this,{accountBusy:false})}},changeSession(signedIn){try{const storageKey=signedIn?STORAGE:GUEST_STORAGE
const next=safeStorage(getS(storageKey),TK(this))
setS(SESSION_STORAGE,signedIn?'signed-in':'signed-out')
this.storageKey=storageKey
this.local=next}catch(_){toast('暂时无法切换登录状态，请重试。')
return false}
const autoInvite=signedIn?rooms.extractInviteCode(this.pendingJoinInvite):'',autoNick=signedIn?(this.pendingJoinNickname||''):''
this.pendingJoinInvite=this.pendingJoinNickname=''
this.householdNames=null
if(this._planTasteTimer){clearTimeout(this._planTasteTimer)
this._planTasteTimer=null}
this._hasPendingTasteDraft=false
this._planStorageKey=null
this._roomPayload=this._pendingCloudSnapshot=this._pendingOwnedRoom=this._recipeViewToken=null
this._roomRestoring=this.dishPhotoView=this.invitePreviewReq=this.editBase=null
this.pendingAgentDelta=this.polling=false
this.haveIngredients=this.shoppingScope=this.weekDishes=this.recentRecommended=null
this.lastRoomSyncAt=this.roomPollFailures=this.retryAt=0
bumpSessionEpoch()
this.roomVersion=(this.roomVersion||0)+1
this.cancelPlan()
try{rmS('wanfan_agent_ctx')}catch(_){}
this.stopPolling()
this.skippedIngredients.clear()
this.currentQuoteSignature=null
this.clearOffers()
this.releaseCapture()
this.sharePhotos=null
sd(this,{...sharePhotos.empty,signedIn,room:null,roomBusy:false,roomOffline:'',pendingRoomCode:'',canRecoverRoom:false,roomName:'',roomMessage:'',basketScope:'menu',menuSheet:false,renameSheet:false,shareActionSheet:false,inviteSheet:false,joinSheet:false,invitePreview:null,invitePreviewLoading:false,invitePreviewError:'',swipeOpen:'',quoteSheet:false,editor:false,analyzing:false,processingPhoto:false,cameraDenied:false,draft:emptyDraft(),photo:'',photoRef:'',profileAvatarDraft:'',profileNameDraft:'',profileMessage:'',settingsField:'',planDays:[],activePlanDay:null,planTasteDraft:null,...(autoInvite?{invite:autoInvite}:{}),...this.workspaceData()})
this.resetFridge()
this.startPolling()
this.selectMenuDate(TK(this),{refreshWeek:true})
this.refreshPlan({},true,null,{resetPlan:true})
if(signedIn&&autoInvite.length===8){this.showSettingsPanel('main')
this.pendingJoinPromise=this.autoJoinInviteAfterSignIn(autoInvite,autoNick)
return true}
this.showSettingsPanel(signedIn&&D(this).invite?'join':'main')
if(signedIn&&!D(this).invite)this.restoreRoom(this.local.roomCode||MR(this)?.code)
return true},signIn(){if(!DI(this)&&!D(this).accountBusy)return this.changeSession(true)},requestSignOut(){if(!DI(this)||D(this).accountBusy||DB(this)||DS(this)||D(this).planSaving)return
wx.showModal({title:'退出登录？',content:'退出后进入访客模式。重新登录可继续使用原来的菜单和设置。',confirmText:'退出登录',success:({confirm})=>{if(confirm)this.changeSession(false)}})},requestAccountDeletion(){if(!DI(this)||D(this).accountBusy||DB(this)||DS(this)||D(this).planSaving)return
wx.showModal({title:'删除账号？',content:'将清除本机账号资料、菜单、冰箱库存和偏好，以及你创建的共享菜单。你在他人菜单中的成员身份和添加的菜也会移除。此操作无法撤销。',confirmText:'删除账号',confirmColor:'#a63724',success:({confirm})=>{if(confirm)this.deleteAccount()}})},async deleteAccount(){if(!DI(this)||D(this).accountBusy||DB(this)||this.fridgeWrite)return
const{avatarPath,cloudReady,savedRooms}=this.data,cloudMode=rooms.isCloudEnabled()
if(cloudMode&&!cloudReady&&(this.local.roomCode||savedRooms.length))return toast('请连接微信云开发后再删除共享资料。')
sd(this,{accountBusy:true,roomBusy:true})
try{if(cloudReady||!cloudMode)await rooms.deleteAccount()
rmS(STORAGE)
try{rmS('wanfan_agent_ctx')
const pendingDelta=getS(DELTA_KEY)
if(isArr(pendingDelta)){const keptDelta=pendingDelta.filter(item=>item&&item.storageKey&&item.storageKey!==STORAGE)
if(keptDelta.length)setS(DELTA_KEY,keptDelta)
else rmS(DELTA_KEY)}}catch(_){}
shared.forget()
if(avatarPath)wx.getFileSystemManager?.()?.removeSavedFile({filePath:avatarPath})
if(this.changeSession(false))toast('账号已删除')}catch(error){toast(error.message||'删除未完成，请稍后重试。')}finally{this.finishView({accountBusy:false,roomBusy:false})}},openTabAdd(){const{tab,selectedCount}=this.data
if(tab==='compare'&&selectedCount)return this.openQuoteSheet()
if(tab!=='fridge')return this.openAddDish()
if(!this.requireMenuEditor())return
if(D(this).fridgeStatus!=='ready')return toast('冰箱同步完成后再添加食材。')
if(!this.canEditFridge())return
const{todayKey}=this.data
this.releaseCapture()
this._freezeDisabled=false
this.householdNames=null
sd(this,{...fridgeDraft,editor:true,editorTarget:'fridge',editorMode:'text',swipeOpen:'',fridgeStoredDate:todayKey,fridgeDateLabel:this.fridgeDateLabel(todayKey,todayKey)})},openAddDish(event){if(!this.requireMenuEditor())return
if(DS(this)||FB(this)||DB(this)||D(this).deletingDish||D(this).planSaving)return
const{menuOnly,photo,planner}=event?.currentTarget.dataset||{}
this.releaseCapture()
this.draftDishId=id()
this._freezeDisabled=false
this.ingredientsEdited=false
this.editorRoomCode=DR(this)?DR(this).code:''
if(photo)this.warmupCamera?.(true)
sd(this,{editor:true,editingDishId:'',editorTarget:planner?'planner':!menuOnly&&D(this).tab==='recipes'?'recipes':'menu',editorMode:photo?'camera':'text',cameraDenied:false,draft:emptyDraft(),swipeOpen:'',photo:'',photoRef:'',dishSearchQuery:'',dishSearchResults:[],dishSearchTotal:0,editorMessage:''})},openAddPlanDish(){if(D(this).activePlanDay)this.openAddDish({currentTarget:{dataset:{planner:true}}})},editListedDish(event){const{list,id:dishId}=ds(event)
if(list!=='menu'&&list!=='library')return
if(clk()<(this.suppressDishTapUntil||0))return
const key=list+':'+dishId
if(D(this).swipeOpen===key){sd(this,{swipeOpen:''})
return}
if(D(this).swipeOpen)sd(this,{swipeOpen:''})
if(!this.requireMenuEditor())return
if(DB(this)||D(this).planSaving||DS(this)||FB(this)||D(this).deletingDish)return
const isRecipes=list==='library',room=this.fullRoom(),source=isRecipes?(room?room.recipes||[]:this.local.dishes):this.activeMenuDishes(),dish=source.find(item=>item.id===dishId)
if(!dish)return
this.releaseCapture()
this.draftDishId=''
this.ingredientsEdited=false
this.editingDishVersion=dish.version
this.editorRoomCode=room?room.code:''
const photoRef=dish.photoRef||(mediaSync.isMediaRef(dish.photo)?dish.photo:'')
sd(this,{editor:true,editingDishId:dish.id,editorTarget:isRecipes?'recipes':'menu',editorMode:'text',draft:{title:dish.title||'',remark:dish.remark||'',notes:dish.notes||'',...(dish.backendRecipeId?{backendRecipeId:dish.backendRecipeId}:{}),ingredients:(dish.ingredients||[]).map(item=>({...item,rowId:item.rowId||id(),amount:item.amount??''}))},photo:photoRef?mediaSync.getCachedPath(photoRef):dish.photo||'',photoRef,swipeOpen:'',editorMessage:''})},switchEditorMode(event){if(D(this).analyzing||DS(this)||FB(this))return
const mode=ds(event).mode==='camera'?'camera':'text'
if(mode===D(this).editorMode)return
this.stopCameraPreview()
this.clearCaptureSelection()
const draft=CD(this)
if(mode==='text'&&draft?.table)this.cancelChooseArea()
if(mode==='text'&&draft?.encodeError)this.discardFailedPhoto()
this.keepFridgeEdits({edited:false})
wx.hideKeyboard&&wx.hideKeyboard()
if(mode==='camera')this.warmupCamera?.(DT(this)!=='fridge')
sd(this,{editorMode:mode,previewOnce:false,cameraDenied:false,editorMessage:'',fridgeMessage:''})},discardFailedPhoto(){const draft=CD(this)
if(!draft?.encodeError)return
draft.encodeError=''
draft.nameOnly=true
draft.sensor=draft.remember=null
sd(this,{photoTiming:'已放弃照片，仅保存文字',editorMessage:'',fridgeMessage:''})},switchToCameraMode(){this.switchEditorMode({currentTarget:{dataset:{mode:'camera'}}})},editFridgeText(event){this.keepFridgeEdits()
fridgeControls.editFridgeText.call(this,event)},editFridgeRemark(event){this.keepFridgeEdits()
fridgeControls.editFridgeRemark.call(this,event)},pickFridgeDate(event){this.keepFridgeEdits()
fridgeControls.pickFridgeDate.call(this,event)},appendFridgePreset(event){if(FB(this))return
const food=S(ds(event).food||'').trim()
if(!food)return
const rawCur=S(D(this).fridgeText||''),current=rawCur.trim(),parts=current?current.split(/[、,，\n]+/).map(s=>s.trim()).filter(B):[]
if(parts.includes(food))return
const next=current?`${rawCur.replace(/[、,，\s]+$/,'')}、${food}`:food
this.keepFridgeEdits()
fridgeControls.editFridgeText.call(this,{detail:{value:next}})},async saveAndNextFridgeCapture(){const scope=FS(this)
if(DT(this)!=='fridge'||D(this).editingFridgeName||!DE(this))return
if(await this.saveFridgeCapture()&&scope===FS(this)&&!DE(this)&&this.canEditFridge()){this.warmupCamera?.(false)
sd(this,{editor:true,editorTarget:'fridge',editorMode:'camera',cameraDenied:false})}},async saveFridgeCapture(){if(this.captureSelection||this.fridgeCommit||FB(this)||D(this).itemCutting||DB(this))return
if(!this.readyToSaveEditor())return
const session=CD(this)
if(D(this).tablePhoto)return toast('请先确认或取消选区')
const commit=this.fridgeCommit={},scope=FS(this),current=()=>this.fridgeCommit===commit&&DE(this)&&DT(this)==='fridge'&&scope===FS(this)&&!this.captureSelection&&session===CD(this)&&!D(this).tablePhoto
try{this.keepFridgeEdits({manual:false})
this.stopPhotoScan()
if(DO(this)&&!await this.reconnectForSave())return
if(!current())return
if(!this.requireMenuEditor()||!this.canEditFridge())return
return await this.persistFridgeCapture()}finally{if(this.fridgeCommit===commit)this.fridgeCommit=null}},async persistFridgeCapture(){this.keepFridgeEdits({manual:false})
const scope=FS(this),draft=CD(this)
if(draft)draft.saveFrozen=true
const current=()=>FS(this)===scope&&CD(this)===draft
if(D(this).editorMode==='text'&&draft?.encodeError)this.discardFailedPhoto()
if(draft?.photoEncoding&&(!await this.waitForEncoding(draft)||!current()))return
if(draft?.encodeError)return sd(this,{fridgeMessage:draft.encodeError})
if(D(this).editingFridgeName){if(await this.saveEditedFridgeItem()&&current()){this.releaseCapture({keep:true})
this.closeEditor()
toast('已保存食材修改')}
return}
const candidateItems=[...(FC(this)||[]).slice(0,80),...readFridgeText(D(this).fridgeText)],needsManualSafety=B(draft?.manual||D(this).fridgeText.trim())
const isUnverifiedItem=item=>{const name=item?.name&&S(item.name).trim()
if(!name||draft?.household?.has(name)||this.householdNames?.has(name))return false
if(item.kind===HH||item.category===HH)return false
return review.describe(name).kind==='待分类'}
const hasUnverifiedManual=()=>needsManualSafety&&candidateItems.some(isUnverifiedItem),unverifiedManual=hasUnverifiedManual(),manualText=D(this).fridgeText.trim(),candUnverified=[...new Set((FC(this)||[]).slice(0,80).filter(isUnverifiedItem).map(row=>normalizeIngredients([row])[0]?.name).filter(n=>n&&!manualText.includes(n)))],verifyText=[manualText,...candUnverified].filter(B).join('、')
let safetyCheckFailed=false
if(draft&&((needsManualSafety&&draft.analyze)||unverifiedManual||(draft.upload&&!draft.ref))&&!draft.nameOnly&&candidateItems.length){sd(this,{fridgeBusy:true})
try{if(!draft.ref&&draft.upload)await draft.upload
if(current()&&(needsManualSafety||unverifiedManual)&&draft.analyze){await photoRequest(draft.analyze,2000)}
const hasFoodManual=needsManualSafety&&candidateItems.some(i=>i?.name&&i.kind!==HH&&i.category!==HH&&review.describe(i.name).kind!==HH)
if(current()&&draft.ref&&(hasUnverifiedManual()||(hasFoodManual&&!draft.analysis))){const needsTextCheck=B(verifyText&&draft.safetyText!==verifyText)
if((!draft.analysis||(hasUnverifiedManual()&&(needsTextCheck||draft.safetyState==='failed')))&&!draft.analyze){this.ensureFridgeSafetyAnalysis(draft,scope,verifyText||manualText)}
if(current()&&draft.analyze){await photoRequest(draft.analyze,2000)}}}catch(_){if(current()&&(needsManualSafety||hasUnverifiedManual())&&draft.analyze){return sd(this,{fridgeMessage:'正在核对物品分类，请稍后再保存。'})}
safetyCheckFailed=true}finally{if(FS(this)===scope&&!this.fridgeWrite)sd(this,{fridgeBusy:false})}
if(!current())return}
if(draft&&unverifiedManual&&(draft.failed||draft.uploadError||draft.safetyState==='failed'||B(verifyText&&draft.safetyText!==verifyText)||(!draft.analysis&&draft.safetyState!=='ok')))safetyCheckFailed=true
const mergedMap=new Map(),analysis=draft?.analysis,analysisRows=[analysis?.subject,...(isArr(analysis?.ingredients)?analysis.ingredients:[]),...(isArr(analysis?.items)?analysis.items:[])].filter(B),reviewed=[D(this).subject,...candidateItems,...analysisRows],reviewNames=new Set(reviewed.filter(row=>row?.status===REV||row?.rawStatus===REV).map(row=>normalizeIngredients([row])[0]?.name)),verifiedByAnalysis=visualVerifiedNames(analysis)
const rawDetected=(FC(this)||[]).slice(0,80).flatMap(row=>normalizeIngredients([row],80).map(item=>{const cleanRow={...row,...(row.expiryDate===''&&!row.expiryCleared?{expiryDate:undefined}:{})}
return{...item,...(row.itemId?{itemId:row.itemId}:{}),...(isInt(row.cropGen)?{cropGen:row.cropGen}:{}),...(keepFridgeCat(item.name,row.category,false)?{category:row.category,...(row.derivedCat?{derivedCat:true}:{})}:{}),...mergeFridgeSafety(cleanRow),...(row.expiryCleared?{expiryCleared:true}:{}),...(draft?.groupRef&&row.photo?{photo:row.photo}:{})}}))
const rawTyped=readFridgeText(D(this).fridgeText),enriched=enrichFridgeRows(draft,analysis,rawDetected,rawTyped,this.pendingDetectedMeta)
for(const item of[...enriched.candidateRows,...enriched.typedRows]){if(!item?.name)continue
const existing=mergedMap.get(item.name),chosen=existing?.amount&&!item.amount?existing:item,isHousehold=B(draft?.household?.has(item.name)||this.householdNames?.has(item.name)||(!draft&&!this.pendingReviewNames?.has(item.name)&&HOUSEHOLD_CHEM_RE.test(item.name))),unverifiedNeedsReview=B((draft&&needsManualSafety&&isUnverifiedItem(item)&&(safetyCheckFailed||draft.safetyState==='failed'||!verifiedByAnalysis.has(item.name)))||(!draft&&this.pendingReviewNames?.has(item.name))),safety=isHousehold?{kind:HH,category:HH}
:(unverifiedNeedsReview?{status:REV}:{})
const{expiryDate:_e1,productionDate:_p1,expirySource:_s1,status:_st1,expiryCleared:_c1,...basePrev}=existing||{},{expiryDate:_e2,productionDate:_p2,expirySource:_s2,status:_st2,expiryCleared:_c2,...baseChosen}=chosen,cat=pickStrongCat(existing?.category,item.category),rem=keepSpoiledRemark(existing?.remark,item.remark,item.status,TK(this))
mergedMap.set(item.name,{...basePrev,...baseChosen,...(rem?{remark:rem}:{}),...(existing?.fromScan||item.fromScan?{fromScan:true}:{}),...(keepFridgeCat(item.name,cat,false)?{category:cat,...(item.derivedCat&&!existing?.category?{derivedCat:true}:{})}:{}),...mergeFridgeSafety(existing,item),...safety,...(reviewNames.has(item.name)||(!isHousehold&&this.pendingReviewNames?.has(item.name))?{status:REV}:{})})}
const merged=[...mergedMap.values()]
if(!merged.length){return sd(this,{fridgeMessage:'请填写要放入冰箱的物品，例如：花生酱 1 瓶。'})}
const{fridgePhotoRef,fridgePhoto,fridgeRemark}=this.data,attachment=draft?.nameOnly?'':fridgePhotoRef||fridgePhoto,scanOpts=(rawDetected.length||draft?.usedScanSubject||this.pendingDetectedMeta?.usedScanSubject)?{fromScan:true}:{},saved=draft?.groupRef?await draft.nosh.saveTagged(this,merged,draft.groupRef,scanOpts):await this.addFridgeItems(merged,attachment,fridgeRemark,scanOpts)
if(saved&&current()){if(merged.length===1&&draft?.remember){try{draft.remember(merged[0].name)}catch(_){}}
this.releaseCapture({keep:true})
this.closeEditor()
toast('已放入冰箱')
return true}},closeEditor(){if(DS(this)||FB(this))return
this._cameraCtx=null
this._freezeDisabled=false
this.releaseCapture()
this.householdNames=this.pendingReviewNames=this.pendingDetectedMeta=null
this.draftDishId=''
this.ingredientsEdited=false
const{todayKey,editorTarget,editingFridgeName}=this.data
sd(this,{editor:false,editingDishId:'',editorMode:'text',cameraDenied:false,photo:'',photoRef:'',analyzing:false,fridgeBusy:false,processingPhoto:false,dishSearchQuery:'',dishSearchResults:[],dishSearchTotal:0,...(editorTarget==='fridge'||editingFridgeName?{...fridgeDraft,fridgeStoredDate:todayKey,fridgeDateLabel:this.fridgeDateLabel(todayKey,todayKey)}:{}),editingFridgeName:'',fridgePhotoRef:'',fridgeRemark:'',editorMessage:'',fridgeMessage:''})
this.finishEditor()},finishEditor(){this.consumeSnapshot()
if(this.pendingAgentDelta){this.pendingAgentDelta=false
this.applyPendingAgentDelta()}
this.finishView()},editDishSearch(event){const dishSearchQuery=event.detail.value
const{total,results}=searchRecommendRecipes(dishSearchQuery)
sd(this,{dishSearchQuery,dishSearchResults:results,dishSearchTotal:total,editorMessage:''})},pickDishSearchTerm(event){this.editDishSearch({detail:{value:ds(event).term}})},clearDishSearch(){sd(this,{dishSearchQuery:'',dishSearchResults:[],dishSearchTotal:0})},fillDishFromSearch(event){if(D(this).analyzing||DS(this))return
const recipe=cookbook.searchRecipes.find(item=>item.id===ds(event).id)
if(!recipe)return
const{photo,...draft}=recipeToDraftData(recipe)
this.releaseCapture()
sd(this,{draft,photo,photoRef:'',editorMessage:'',dishSearchQuery:'',dishSearchResults:[],dishSearchTotal:0})
if(event.quick)return this.saveDish()
toast(`已填入「${recipe.title}」，可补充备注后保存`)},quickAddDishFromSearch(event){if(!DB(this))return this.fillDishFromSearch({currentTarget:event.currentTarget,quick:true})},submitQuickDish(event){if(!DE(this)||DT(this)==='fridge'||DS(this)||D(this).analyzing)return
sd(this,{'draft.title':event.detail.value})
return this.saveDish()},stopTap(){},clearCaptureSelection(){if(this.captureSelection?.timer!=null)clearTimeout(this.captureSelection.timer)
this.captureSelection=null
if(D(this).shutterPending)sd(this,{shutterPending:false,shutterHint:'',shutterSticker:''})},onCameraError(event){const gen=event?.currentTarget?.dataset?.gen
if(gen!=null&&Number(gen)!==(D(this).cameraGen||0))return
this._cameraCtx=null
this.stopCameraPreview()
if(this.captureSelection?.inlineCamera)this.clearCaptureSelection()
else if(this.captureSelection||!canShoot(this))return
sd(this,{cameraDenied:true})},captureWithCamera(){if(D(this).cameraDenied)return canShoot(this)&&this.choosePhoto(['camera'])
return this.captureImage(({success,fail})=>(this._cameraCtx||=wx.createCameraContext()).takePhoto({quality:'normal',success:({tempImagePath})=>success(tempImagePath),fail:()=>fail('CAMERA_ERROR')}),{inlineCamera:true})},localNamesOnly(){return false},chooseFromAlbum(){this.choosePhoto(['album'])},choosePhoto(sourceType,opts={}){if(DE(this))this.warmupCamera?.(DT(this)!=='fridge')
this.captureImage(callbacks=>this.selectImage({...callbacks,original:true,sourceType:isArr(sourceType)?sourceType:['album','camera']}),opts)},replaceFridgePhoto(){this.choosePhoto(['album','camera'],{preserveManual:true})},captureImage(select,{inlineCamera=false,preserveManual=false}={}){const fridge=DT(this)==='fridge'
if(this.active===false||this.unloaded||(inlineCamera&&!canShoot(this)))return
if(DT(this)!=='planner'&&(this.isTerminalRoomError(DO(this))||(DR(this)&&!DR(this).canEdit))){return toast(this.isTerminalRoomError(DO(this))?'共享菜单已失效，请先返回核对。':rooms.READ_ONLY)}
if(!DE(this)||this.captureSelection||D(this).photoEncoding||DS(this)||D(this).analyzing||(fridge&&FB(this)))return
const started=clk(),watch=this.frameWatch,afterZoom=sample=>this.zoomSettledAt==null||sample?.at>this.zoomSettledAt+120,canFreeze=inlineCamera&&!this._freezeDisabled&&watch&&!this.zoomPending&&afterZoom({at:started})&&watch.scope===FS(this)&&(watch.target==null||watch.target===DT(this))&&!D(this).editingDishId&&!D(this).editingFridgeName
let current,fresh,snapshot,preview
const jpegOk=watch?.jpegReady!==false
let trusted=false
if(canFreeze)try{current=watch.tracker?.current?.()
fresh=watch.tracker?.grabFresh?.(260)
trusted=afterZoom(current)&&(!current?.sample||B(fresh?.sample))&&reusablePreview(current,fresh,started)
preview=trusted&&D(this).cameraHint?current:null
if(jpegOk&&(!current||trusted))snapshot=watch.tracker?.snapshot?.()}catch(_){fresh=preview=null}
const jpegReady=()=>watch.jpegReady??(watch.jpegReady=canEncodeJpeg())
if(snapshot&&current&&!reusablePreview(current,snapshot,started)){trusted=false
preview=null}
if(snapshot&&afterZoom(snapshot)&&(current?trusted:reusablePreview(snapshot,null,started))&&(snapshot.deferredEncode?jpegReady():snapshot.jpeg)&&(snapshot.reviewed||snapshot.match?.table||snapshot.match?.name)){return this.captureFrame(snapshot,started)}
if(fresh&&jpegOk&&afterZoom(fresh)&&(!fresh.encodeJpeg||jpegReady())){const verified=fresh.verified===true&&trusted
const shot={at:fresh.at,view:fresh.view,verified,match:verified?fresh.match:null,remember:verified?fresh.remember:null}
if(fresh.encodeJpeg){let sticker='',makeSticker=null
if(!verified&&fresh.view){try{const recognize=watch.recognizeFrozenFrame||require('../../dishmodel/classifier').recognizeFrozenFrame
const result=recognize?.(fresh.view,{fridge,dish:!fridge})
shot.match=result?.match||(result?.name?result:null)
if(typeof result?.sticker==='function')makeSticker=result.sticker
else sticker=result?.sticker||''}catch(_){}}
if(!sticker&&!makeSticker&&(!current||verified))makeSticker=fresh.sticker
const deferredEncode=()=>{if(makeSticker&&!D(this).localSticker&&CD(this)?.frameAt===fresh.at){try{const rendered=makeSticker()
if(rendered&&CD(this)?.frameAt===fresh.at)sd(this,stickerData(rendered))}catch(_){}}
return fresh.encodeJpeg()}
return this.captureFrame({...shot,sticker,deferredEncode},started)}
let encoded
try{encoded=fresh.encode?.()}catch(_){}
if(encoded?.jpeg)return this.captureFrame({...shot,jpeg:encoded.jpeg,sticker:current&&!verified?'':encoded.sticker},started)}
const selection=this.captureSelection={started,inlineCamera,scope:FS(this),roomVersion:this.roomVersion,roomCode:DR(this)?.code||'',planner:DT(this)==='planner'}
if(inlineCamera)sd(this,{shutterPending:true,shutterHint:preview?.match?.name||'',shutterSticker:preview?.shot?.sticker||''})
const stopping=this.stopCameraPreview()
if(inlineCamera)selection.timer=setTimeout(()=>{if(this.captureSelection!==selection)return
this.onCameraError()
this.choosePhoto(['camera'])},3200)
const message=fridge?'fridgeMessage':'editorMessage'
const callbacks={success:photo=>{const scopeInvalid=(!selection.planner&&this.isTerminalRoomError(DO(this)))||(fridge
?(selection.scope!==FS(this)||(DR(this)&&!DR(this).canEdit))
:(!selection.planner&&(selection.roomVersion!==this.roomVersion||selection.roomCode!==(DR(this)?.code||'')||(DR(this)&&!DR(this).canEdit))))
if(this.captureSelection!==selection||scopeInvalid||DS(this)||(fridge&&FB(this))){if(this.captureSelection===selection)this.clearCaptureSelection()
if(photo!==CD(this)?.path&&photo!==CD(this)?.origPath)mediaSync.removeTempFile(photo)
return}
this.clearCaptureSelection()
if(!photo)return this.onCameraReady()
const hasManual=B(CD(this)?.edited||D(this).fridgeText?.trim()||D(this).editingFridgeName),keepManual=B(preserveManual&&fridge&&hasManual),keptScan=B(keepManual&&(CD(this)?.usedScanSubject||this.pendingDetectedMeta?.usedScanSubject)),keptManualDet=keepManual?[...(CD(this)?.detected||[]),...(this.pendingDetectedMeta?.detected||[])].filter(r=>r?.name&&r.expirySource==='manual').map(({cropGen,origName,...r})=>({...r,cropGen:0})):[],keptHousehold=keepManual?retainedHousehold({household:new Set([...(this.householdNames||[]),...(CD(this)?.household||[])])},this.data):null
if(!keepManual&&!D(this).fridgeText?.trim()&&!FC(this)?.length)this.householdNames=null
this.releaseCapture({nextPath:photo,keepCandidates:keepManual,clearAutoExpiry:keepManual})
if(keptHousehold?.size)this.householdNames=new Set(keptHousehold)
const ready=clk()
this.captureDraft={path:photo,preview,nameOnly:false,ready,started:inlineCamera?selection.started:ready,frame:false,manual:keepManual,...(keepManual?{edited:true}:{}),...(keptScan?{usedScanSubject:true}:{}),...(keptManualDet.length?{detected:keptManualDet}:{}),...(keptHousehold?.size?{household:keptHousehold}:{})}
sd(this,{captureTime:CD(this).started,framePhoto:false,cloudPhoto:false,localPhoto:!D(this).backendConfigured,hasOriginal:true,previewChecked:false,photoTiming:'',photoBreakdown:'',...(fridge?{fridgePhoto:photo,fridgePhotoRef:'',fridgeMessage:''}
:{photo,photoRef:'',editorMessage:''})})
if(keepManual){if(D(this).backendConfigured)return this.cutoutCapture(photo).catch(()=>{})
return}
if(D(this).backendConfigured)return this.processCapture(photo)
if(!D(this).editingFridgeName)return this.scanLocalPhoto(photo)},fail:error=>{if(this.captureSelection!==selection)return
if(error==='CAMERA_ERROR')return this.onCameraError()
this.clearCaptureSelection()
if(error)sd(this,{[message]:error})
this.onCameraReady()}}
const start=()=>{if(selection!==this.captureSelection||this.active===false)return
try{return select(callbacks)}catch(_){callbacks.fail(inlineCamera?'CAMERA_ERROR':'无法打开相机或相册，请检查微信权限。')}}
return inlineCamera&&stopping?stopping.then(start):start()},captureFrame(snapshot,started){const fridge=DT(this)==='fridge'
const precomputed=snapshot.verified!==false&&!!(snapshot.match?.name||snapshot.match?.table),raw=snapshot.match||{},match=raw.name&&!raw.table?{...raw,kind:raw.kind||'食物'}:null
if(match)delete match.mask
const subject=fridge?fridgeSubject(this,match):recipeSubject(match,true),tableCloud=B(raw.table&&!fridge&&D(this).backendConfigured),cloudSync=B(D(this).backendConfigured&&(!raw.table||tableCloud)),photoEncoding=typeof snapshot.deferredEncode==='function',path=photoEncoding?'':snapshot.jpeg
if(!D(this).fridgeText?.trim()&&!FC(this)?.length)this.householdNames=null
this.releaseCapture()
const draft=this.captureDraft={path,frame:true,precomputed,started,ready:clk(),nameOnly:false,frameAt:snapshot.at,remember:precomputed?snapshot.remember:null,dishMatch:fridge?null:subject,table:false,sensor:precomputed?null:snapshot.view,precomputedSource:raw.source||'',photoEncoding},localTiming=(precomputed?'本机快识 · ':'本机预览 · ')+photoDuration(started),commitFridge=fridge&&precomputed&&subject&&!((subject.source==='pantry'||subject.source==='vegetable')&&subject.tentative),cloudHint=tableCloud?'，云端同步识别整桌菜品…':'，云端同步抠图和核对中…'
const patch={localPhoto:true,hasOriginal:!!path,photoEncoding,previewChecked:false,photoBreakdown:'',captureTime:started,cloudPhoto:false,...stickerData(snapshot.sticker),subject,framePhoto:true,tablePhoto:false,photoTiming:photoEncoding?localTiming+'，正在生成照片…':(raw.table&&!tableCloud)?'':cloudSync?localTiming+cloudHint:localTiming+'，请核对',...(fridge?{fridgePhoto:path,fridgePhotoRef:'',fridgeMessage:'',fridgeCandidates:commitFridge?candidates([subject]).map(r=>({...r,cropGen:0})):[]}
:{photo:path,photoRef:'',editorMessage:'',dishPicks:subject?this.suggestedIngredients(subject):[]})}
const reviewPhoto=()=>{if(draft.manual||draft.saveFrozen){if(cloudSync)return this.cutoutCapture(draft.path).catch(()=>{})}else if(cloudSync)return this.processCapture(draft.path,{precomputedLocal:precomputed,tableHint:tableCloud})
else if(!precomputed)return this.scanLocalPhoto(draft.path)}
const showTiming=()=>{if(draft!==CD(this)||draft.encodeError)return
if(subject)this.markFirstResult(draft)
else this.showPhotoTimes(draft)}
if(!photoEncoding){sd(this,patch,showTiming)
if(raw.table&&!tableCloud)return this.chooseDishArea()
return reviewPhoto()}
let encodeStarted=false
draft.encodePromise=new Promise(resolve=>{draft.finishEncode=resolve})
const startEncode=async()=>{if(encodeStarted||draft!==CD(this))return
encodeStarted=true
const encodeStartedAt=clk()
let jpeg
try{jpeg=await photoRequest(Promise.resolve(snapshot.deferredEncode()),3500)}catch(_){}
if(draft!==CD(this)||!draft.photoEncoding)return
if(!jpeg||clk()-encodeStartedAt>=3500)return this.failPhotoEncoding(draft)
draft.photoEncoding=false
draft.path=jpeg
sd(this,{[fridge?'fridgePhoto':'photo']:jpeg,photoEncoding:false,hasOriginal:true,photoTiming:(raw.table&&!tableCloud)||draft.manual?'':localTiming+(cloudSync?cloudHint:'，请核对')})
draft.finishEncode(jpeg)
if(raw.table&&!tableCloud&&!draft.saveFrozen&&!DS(this))this.chooseDishArea()
else reviewPhoto()}
setTimeout(startEncode,0)
sd(this,patch,()=>{showTiming()
if(!encodeStarted)setTimeout(startEncode,0)})
return draft.encodePromise},failPhotoEncoding(draft){if(draft!==CD(this)||!draft.photoEncoding)return
this._freezeDisabled=true
draft.photoEncoding=draft.table=false
draft.encodeError='照片编码失败，请重拍，或'+(D(this).editorMode==='text'?'再次保存以':'切到「输入」以')+'放弃照片，仅保存文字'
draft.finishEncode?.('')
sd(this,{photoEncoding:false,tablePhoto:false,hasOriginal:false,localSticker:'',processingPhoto:false,framePhoto:false,localPhoto:false,photoBreakdown:'',cameraGen:(D(this).cameraGen||0)+1,photoTiming:draft.encodeError,[DT(this)==='fridge'?'fridgeMessage':'editorMessage']:draft.encodeError})
this.onCameraReady()},async waitForEncoding(draft){try{return await photoRequest(draft.encodePromise,4000)}catch(_){this.failPhotoEncoding(draft);return''}},selectImage({success,fail,sourceType=['album','camera'],original=false}){wx.chooseMedia({count:1,mediaType:['image'],sourceType,sizeType:[original?'original':'compressed'],success:result=>{const photo=result.tempFiles?.[0]
if(!photo)return fail('')
if(!original&&!this.localNamesOnly()&&photo.size>6*1024*1024){mediaSync.removeTempFile(photo.tempFilePath)
fail('这张照片超过 6 MB，请换一张。')
return}
success(photo.tempFilePath)},fail:error=>{fail(error.errMsg?.includes('cancel')?'':'无法打开相机或相册，请检查微信权限。')}})},removePhoto(){if(DT(this)==='fridge')return this.clearFridgePhoto()
if(D(this).analyzing||DS(this))return
this.releaseCapture()
this.photoRemoved=true
sd(this,{photo:'',photoRef:'',editorMessage:''})},retakePhoto(){if(DS(this)||D(this).analyzing||FB(this))return
this.removePhoto()
this.photoRemoved=false
this.switchToCameraMode()},editedPhotoFields(photo){if(this.photoRemoved)return{photo:''}
return CD(this)&&photo!=null?{photo}:{}},suggestedIngredients(subject){const titleOnly=subject.source==='dish'||subject.tentative||subject.alternatives?.length
const entries=isArr(subject.items)?subject.items:titleOnly?[]:[subject],known=new Set(D(this).draft.ingredients.map(row=>row.name.trim())),source=subject.source==='dish'?'相似菜品':'本机识别'
return candidates(entries).filter(row=>!known.has(row.name)&&row.category!==HH).map(row=>({...row,source}))},markFirstResult(draft){if(!draft||draft!==CD(this)||draft.firstShown||draft.ready==null)return
draft.firstShown=clk()
this.showPhotoTimes(draft)},showPhotoTimes(draft){if(!draft||draft!==CD(this)||draft.ready==null)return
const parts=[]
if(draft.frame)parts.push('取景帧距快门 '+Math.max(0,draft.started-draft.frameAt)+' ms')
else if(draft.ready>draft.started)parts.push('拍摄 '+(draft.ready-draft.started)+' ms')
if(draft.firstShown)parts.push('首个建议 '+(draft.firstShown-draft.started)+' ms')
if(draft.stickerShown)parts.push('本机抠图预览 '+(draft.stickerShown-draft.started)+' ms')
if(draft.previewShown)parts.push('抠图显示 '+(draft.previewShown-draft.started)+' ms')
if(draft.cloudShown)parts.push('云端结果 '+(draft.cloudShown-draft.started)+' ms')
if(parts.length){const kernels=require('../../utils/vision-kernels')
const engine=!kernels.active()?'JS 兼容模式':kernels.vocabActive()?'SIMD 可用':'词表 JS 回退'
sd(this,{photoBreakdown:parts.concat(engine).join(' · ')})}},onPhotoLoaded(event){const draft=CD(this)
if(draft&&!draft.table&&ds(event).capture===D(this).captureTime&&ds(event).layer==='original'){draft.originalSize=event.detail
if(D(this).showFrameSource)draft.nosh?.refreshTags(this,draft,event.detail)}
if(!draft||!DE(this)||D(this).showFrameSource||D(this).tablePhoto||ds(event).capture!==D(this).captureTime)return
const local=!!D(this).localSticker
if(ds(event).layer!==(local?'local':draft.cutout&&draft.ref?'cloud':'original'))return
if(local&&!draft.stickerShown)draft.stickerShown=clk()
else if(!local&&draft.cutout&&draft.ref&&!draft.previewShown&&!draft.table)draft.previewShown=clk()
else return
this.showPhotoTimes(draft)},chooseDishArea(){const draft=CD(this)
const fridge=DT(this)==='fridge',d=this.data
if(!draft||!d.editor||d.editorMode!=='camera'||draft.prevView||d.itemCutting||this.captureSelection||this.fridgeCommit||d.photoEncoding||d.saving||d.fridgeBusy||(fridge?d.editingFridgeName:d.editingDishId))return
draft.origPath=draft.origPath||draft.path||draft.saved
if(!draft.origPath)return
const manual=fridge&&B(draft.manual||this.photoScan?.manual||d.fridgeText.trim()),prev=draft.prevView={}
for(const key of['photo','fridgePhoto','photoRef','fridgePhotoRef','detectedTags','deepAnalyzing','localSticker','stickerHasShadow','showFrameSource','cloudPhoto','photoTip','subject','dishPicks','fridgeCandidates','fridgeAlternatives','photoTiming','photoBreakdown','captureTime'])prev[key]=d[key]
draft.hadPendingScan=B(d.processingPhoto||d.deepAnalyzing||this.photoScan||draft.fridgeScan||draft.recipeScan)
if(d.processingPhoto)prev.photoTiming=''
this.stopDishAnalysis({manual:false})
this.stopPhotoScan()
draft.fridgeScan=null
draft.table=true
if(manual)draft.manual=true
draft.center=draft.imageSize=draft.pendingPoint=null
draft.keptCandidates=manual
sd(this,{tablePhoto:true,deepAnalyzing:false,detectedTags:[],[fridge?'fridgePhoto':'photo']:draft.origPath,localSticker:'',showFrameSource:false,captureTime:Math.max(clk(),d.captureTime+1),processingPhoto:false,cloudPhoto:false,focusBox:null,focusMode:'normal',cropping:false,subject:null,dishPicks:[],...(fridge&&!manual?{fridgeCandidates:[],fridgeAlternatives:[]}:{}),photoTiming:'点按照片移动选区，调整范围后确认',photoTip:'',photoBreakdown:''})},cancelChooseArea(){const draft=CD(this)
if(!draft?.prevView)return
const prev=draft.prevView,resumeScan=B(draft.hadPendingScan&&!draft.keptCandidates&&(draft.upload||(!prev.subject&&!prev.dishPicks?.length&&!prev.fridgeCandidates?.length)))
draft.table=false
draft.prevView=draft.cropping=draft.box=draft.measure=draft.pendingPoint=null
draft.hadPendingScan=false
if(draft.keptCandidates){delete prev.fridgeCandidates
delete prev.fridgeAlternatives}
sd(this,{...prev,tablePhoto:false,focusBox:null,cropping:false})
const pending=draft.afterArea||[]
draft.afterArea=null
for(const update of pending)update()
if(resumeScan&&(draft.path||draft.origPath)){const src=draft.path||draft.origPath
if(D(this).backendConfigured)void this.processCapture(src,{precomputedLocal:!!(prev.subject||prev.fridgeCandidates?.length)})
else void this.scanLocalPhoto(src,null,true)}},onFocusLoaded(event){const draft=CD(this)
if(!draft?.table||ds(event).capture!==D(this).captureTime)return
if(event.detail?.width>0&&event.detail?.height>0)draft.imageSize=event.detail
return this.updateFocus(draft.pendingPoint||undefined)},onFocusError(event){if(D(this).tablePhoto&&ds(event).capture===D(this).captureTime){sd(this,{photoTiming:'原图加载失败，请取消选区后重拍或重新选择。'})}},focusDish(event){const point=event.changedTouches?.[0]||event.touches?.[0]||event.detail
if(point)return this.updateFocus(point)},toggleFocusTight(){if(!CD(this)?.table||D(this).cropping)return
const mode=D(this).focusMode
sd(this,{focusMode:mode==='normal'?'tight':mode==='tight'?'wide':'normal'})
return this.updateFocus()},async updateFocus(point){const draft=CD(this)
if(!draft?.table||!D(this).tablePhoto||this.active===false||draft.cropping||DS(this)||FB(this))return
if(point)draft.pendingPoint=point
const token=draft.measure={},current=()=>CD(this)===draft&&draft.table&&draft.measure===token&&this.active!==false
draft.box=null
try{const tools=draft.cropTools||new Promise((resolve,reject)=>{const mod=require('../../dishmodel/crop-box.js',resolve,reject)
if(mod?.computeBox)resolve(mod)})
const bounds=new Promise(resolve=>this.createSelectorQuery().select('.capture-photo-preview').boundingClientRect(resolve).exec()),[cropTools,rect]=await photoRequest(Promise.all([tools,bounds]),4000)
if(!current())return
draft.cropTools=cropTools
const tap=point||draft.pendingPoint
if(tap&&rect?.width>0&&rect?.height>0){draft.center=[((tap.clientX??tap.x)-rect.left)/rect.width,((tap.clientY??tap.y)-rect.top)/rect.height]
draft.pendingPoint=null}
if(!draft.imageSize&&typeof wx!=='undefined'&&typeof wx.getImageInfo==='function'){const info=await photoRequest(new Promise((resolve,reject)=>wx.getImageInfo({src:draft.origPath,success:resolve,fail:reject})),2000).catch(()=>null)
if(!current())return
if(!draft.imageSize&&info?.width>0&&info?.height>0)draft.imageSize=info}
const{width,height}=draft.imageSize||{},[x,y]=draft.center||[],box=cropTools.computeBox(width,height,rect.width,rect.height,x*rect.width,y*rect.height,D(this).focusMode)
if(!box)throw Error()
draft.box=box.source
sd(this,{focusBox:box.overlay,photoTiming:'点按照片移动选区，调整范围后确认'})}catch(_){if(current())sd(this,{focusBox:null,photoTiming:'暂时无法定位选区，请点照片重试或取消选区'})}},async cutoutFocusedDish(){const draft=CD(this)
if(!draft?.table||!draft.box||draft.cropping||this.active===false||!DE(this)||DS(this)||FB(this)||this.captureSelection)return
const token=draft.cropping={},scope=FS(this)
sd(this,{cropping:true})
let crop
try{crop=await draft.cropTools.renderCropJpeg(draft.origPath,draft.box)}catch(_){}
if(draft!==CD(this)||draft.cropping!==token)return
draft.cropping=null
sd(this,{cropping:false})
if(scope!==FS(this)||this.active===false||!DE(this)||!draft.table||this.captureSelection)return
if(!crop)return sd(this,{photoTiming:'选区图片生成失败，请调整范围重试，或取消选区。'})
return this.commitCrop(crop)},commitCrop(crop){const fridge=DT(this)==='fridge'
const prev=CD(this),manual=fridge&&B(prev?.manual||this.photoScan?.manual||D(this).fridgeText.trim()),combined=new Set([...(this.householdNames||[]),...(prev?.household||[])]),household=manual&&retainedHousehold({household:combined},this.data),prevAnalyses=fridge&&prev?[...(prev.analyses||[])]:[],prevFolded=fridge&&prev?.foldedSafety instanceof Map?new Map(prev.foldedSafety):null,prevDetected=fridge&&isArr(prev?.detected)?prev.detected:[],copySet=s=>s?.size?new Set(s):null,rmIds=fridge?copySet(prev?.removedCandidateIds):null,rmNames=fridge?copySet(prev?.removedCandidateNames):null,clIds=fridge?copySet(prev?.clearedExpiryIds):null,clNames=fridge?copySet(prev?.clearedExpiryNames):null,dupNames=fridge?copySet(prev?.dupNames):null,dupGens=fridge?copySet(prev?.dupGens):null,prevGen=prev?.cropGen||0,b=prev?.box,sz=prev?.imageSize,prevBox=isArr(b)&&b.length===4&&sz?.width>0&&sz?.height>0
?[Math.round(b[0]*1000/sz.width),Math.round(b[1]*1000/sz.height),Math.round((b[0]+b[2])*1000/sz.width),Math.round((b[1]+b[3])*1000/sz.height)]:null
const nextGen=prevGen+1,cropBoxes={...(prev?.cropBoxes||{}),...(prevBox?{[nextGen]:prevBox}:{})},{typedTokens,typedGens}=syncTypedTokens(prev,D(this).fridgeText,prevGen,readFridgeText)
if(fridge&&manual&&FC(this)?.some(r=>!isInt(r?.cropGen))){sd(this,{fridgeCandidates:FC(this).map(r=>isInt(r?.cropGen)?r:{...r,cropGen:prevGen})})}
const started=Math.max(clk(),D(this).captureTime+1),origPath=prev?.origPath||prev?.path||prev?.saved||crop
this.releaseCapture({nextPath:origPath,keepCandidates:manual,keepItemIds:manual})
this.householdNames=household?.size?new Set(household):null
const draft=this.captureDraft={path:crop,origPath,started,ready:started,table:false,manual,cropGen:nextGen,...(prevBox?{cropBox:prevBox}:{}),...(Object.keys(cropBoxes).length?{cropBoxes}:{}),...(typedTokens?{typedTokens}:{}),...(typedGens?{typedGens}:{}),...(prev?.edited?{edited:true}:{}),...(prev?.usedScanSubject?{usedScanSubject:true}:{}),...(prevAnalyses.length?{analyses:prevAnalyses}:{}),...(prevFolded?.size?{foldedSafety:prevFolded}:{}),...(prevDetected.length?{detected:prevDetected}:{}),...(rmIds?{removedCandidateIds:rmIds}:{}),...(rmNames?{removedCandidateNames:rmNames}:{}),...(clIds?{clearedExpiryIds:clIds}:{}),...(clNames?{clearedExpiryNames:clNames}:{}),...(dupNames?{dupNames}:{}),...(dupGens?{dupGens}:{})}
if(fridge&&prev?.analysis)recordDraftAnalysis(draft,prev.analysis,prevGen)
if(household?.size)draft.household=household
sd(this,{captureTime:started,hasOriginal:true,cropped:true,previewChecked:false,editorMessage:'',fridgeMessage:'',...(fridge?{fridgePhoto:crop,fridgePhotoRef:''}:{photo:crop,photoRef:''})})
if(manual){if(D(this).backendConfigured){sd(this,{processingPhoto:true,photoTiming:'正在抠图识别，保留已填写的物品…'})
return this.cutoutCapture(crop).then(()=>{if(CD(this)!==draft||draft.table)return
const tip=draft.analysis?.tip||draft.analysis?.subject?.tip
sd(this,{processingPhoto:false,photoTiming:'已保留手动填写的物品，请核对。',photoTip:typeof tip==='string'?tip.slice(0,100):''})},()=>{if(CD(this)===draft&&!draft.table)sd(this,{processingPhoto:false,photoTiming:'照片未上传，已保留手动填写的物品。'})})}
return}
if(D(this).backendConfigured)return this.processCapture(crop)
return this.scanLocalPhoto(crop,null,true)},onStickerError(event){const layer=event?.currentTarget?.dataset?.layer
if(event?.currentTarget&&ds(event).capture!==D(this).captureTime)return
if(layer==='local'||(!layer&&D(this).localSticker)){if(D(this).localSticker)sd(this,{localSticker:'',showFrameSource:false})
return}
if(layer==='cloud'){const draft=CD(this)
const ref=ds(event).ref
if(draft?.table||D(this).showFrameSource||(ref&&ref!==draft?.ref))return
const fridge=DT(this)==='fridge',fallback=draft?.path||draft?.saved||'',patch={cloudPhoto:false,...(draft?.localPng?{localSticker:draft.localPng}:{})}
if(fallback)patch[fridge?'fridgePhoto':'photo']=fallback
sd(this,patch)}},retryLocalPhoto(){if(FB(this)||D(this).analyzing||DS(this)||this.photoScan)return
const path=CD(this)?.path||CD(this)?.saved
if(path&&!FC(this).length)return this.scanLocalPhoto(path,null,true)},async scanLocalPhoto(photo,concurrent=null,thorough=false){this.stopPhotoScan()
const fridge=DT(this)==='fridge',scope=FS(this),draft=CD(this),started=thorough?clk():concurrent?.started??draft?.started??clk(),scan=this.photoScan={concurrent},stopped=new Promise(resolve=>{scan.stop=resolve})
scan.timer=setTimeout(()=>{if(this.photoScan!==scan)return
this.stopPhotoScan()
if(!concurrent)sd(this,{photoTiming:'本机识别超时，可手动填写或重拍'})},5000)
if(!concurrent)sd(this,{processingPhoto:true,localPhoto:true,photoTiming:'正在本机识别…'})
try{const cancelled=()=>this.photoScan!==scan||CD(this)!==draft||(!fridge&&draft?.dishPicked)||(fridge&&FS(this)!==scope)
let sticker,stickerDone=false
const options={fridge,dish:!fridge,scope,cancelled,sensor:draft?.sensor,get preview(){return reusablePreview(draft?.preview)?draft.preview:null},recipes:!fridge&&D(this).recipeLibrary,onSticker:draft?draw=>{sticker=draw
if(draw?.early&&!stickerDone&&!cancelled()&&this.active&&!FB(this)&&!draft.ref&&!draft.table&&!D(this).localSticker&&!D(this).showFrameSource){try{const instant=draw()||''
if(instant){stickerDone=true
sd(this,stickerData(instant))}}catch(_){}}}:null,quickOnly:B(fridge&&D(this).backendConfigured&&!thorough),fastPantry:B(fridge&&D(this).backendConfigured&&!thorough),onFeatures:remember=>{if(draft&&!cancelled())draft.remember=remember}}
if(draft?.preview?.sample&&!draft.sensor&&typeof wx!=='undefined'&&typeof wx.createOffscreenCanvas==='function'){const matched=await Promise.race([verifyPhotoCenter(photo,draft.preview.sample),stopped.then(()=>false)])
if(cancelled())return
if(!matched)draft.preview=null}
if(draft)draft.sensor=null
const result=await Promise.race([readSubject(photo,options),stopped])
if(cancelled())return
if(concurrent&&fridge&&CD(this)?.fridgeScan!==concurrent)return
if(draft&&!fridge&&result?.table&&!draft.origPath&&D(this).editorMode==='camera'){const usable=draft.analysis?this.dishSuggestions(draft.dishMatch,draft.analysis):null
if(usable?.subject||usable?.dishPicks?.length||draft.objects?.length||(concurrent?.cloudDone&&D(this).subject))return
if(concurrent&&!concurrent.cloudDone){concurrent.table=true;return}
return this.chooseDishArea()}
const prediction=fridge?fridgeSubject(this,result):recipeSubject(result,true)
if(typeof prediction?.name!=='string'||!prediction.name.trim()){let previewSticker=''
if(!stickerDone&&sticker?.fast&&CD(this)===draft&&this.active&&!FB(this)&&!draft?.ref&&!draft?.table&&!D(this).localSticker&&!D(this).showFrameSource){try{previewSticker=sticker()||''}catch(_){}}
if(previewSticker){sd(this,{...stickerData(previewSticker),...(!concurrent?{photoTiming:!fridge&&draft?.nameOnly?'本机没有可靠候选，可用这张照片试试云端快识':'本机未看清，可手动填写或重拍'}:{})})}else if(!concurrent){sd(this,{photoTiming:!fridge&&draft?.nameOnly?'本机没有可靠候选，可用这张照片试试云端快识':'本机未看清，可手动填写或重拍'})}
return}
const confirmed=prediction.source==='confirmed'&&review.describe(prediction.name),subject=confirmed?.kind===HH?{...prediction,...confirmed}
:prediction.source==='stock'?{...prediction,tip:'和当前冰箱里的照片相似，请核对名称和数量。'}:prediction
const rows=fridge?candidates([subject]).map(r=>({...r,cropGen:draft?.cropGen||0})):[]
if(concurrent&&fridge&&!rows.length){if(subject.kind==='宠物')concurrent.pet=subject
return}
const source=subject.source==='stock'?'相似库存':subject.source==='confirmed'?'上次确认':'本机识别',timing=source+' · '+photoDuration(started)
if(concurrent){concurrent.localTiming=timing
if(fridge&&(['confirmed','stock','grocery','package'].includes(subject.source)||(subject.source==='pantry'&&!subject.tentative))){concurrent.localChoice=rows[0]
concurrent.confirmed=subject.source==='confirmed'}
if(concurrent.cloudChoice)return}
const dishPicks=!fridge&&subject.kind==='食物'?this.suggestedIngredients(subject):[]
if(draft&&!fridge){draft.dishMatch=subject
if(concurrent?.cloudDone)return}
let localSticker=''
const allowSticker=fridge||subject.kind==='食物'||subject.kind===HH
if(!stickerDone&&sticker?.fast&&CD(this)===draft&&this.active&&!FB(this)&&!draft.ref&&!draft.table&&!D(this).showFrameSource&&allowSticker){stickerDone=true
try{localSticker=sticker()||''}catch(_){}}
const commitFridge=fridge&&!scan.manual&&!D(this).editingFridgeName&&!((subject.source==='pantry'||subject.source==='vegetable')&&subject.tentative)
sd(this,{processingPhoto:false,localPhoto:true,...(!allowSticker?stickerData(''):localSticker?stickerData(localSticker):{}),photoTiming:concurrent&&!concurrent.cloudDone
?timing+(fridge?'，可先编辑 · 云端识别中…':'，可先编辑 · 云端抠图和识别中…'):timing,subject,...(commitFridge?{fridgeCandidates:rows}:{}),dishPicks},()=>{this.markFirstResult(draft)
if(stickerDone||!sticker||CD(this)!==draft||!allowSticker)return
setTimeout(()=>{if(CD(this)!==draft||!this.active||FB(this)||draft.ref||draft.table||D(this).showFrameSource)return
try{const png=sticker()
if(png&&!draft.table)sd(this,stickerData(png))}catch(_){}},0)})}finally{if(this.photoScan===scan)this.stopPhotoScan()}},stopPhotoScan(){const scan=this.photoScan
if(!scan)return
this.photoScan=null
clearTimeout(scan.timer)
scan.stop()
if(!scan.concurrent&&D(this).processingPhoto)sd(this,{processingPhoto:false})},releaseCapture({keep=false,nextPath='',keepCandidates=false,clearAutoExpiry=false,keepItemIds=false}={}){this.fridgeCommit=null
if(D(this).previewOnce)sd(this,{previewOnce:false})
this.stopCameraPreview()
this.stopPhotoScan()
this.photoRemoved=false
this.stopDishAnalysis()
const clearSteps=!keep&&B(this.autoFilledStepTitle),clearTitle=!keep&&B(this.autoFilledTitle&&D(this).draft?.title?.trim()===this.autoFilledTitle)
if(clearSteps||clearTitle||CD(this)||D(this).analyzing||D(this).photoTiming||D(this).subject||D(this).dishPicks?.length||FC(this)?.length){sd(this,{processingPhoto:false,analyzing:false,localPhoto:false,hasOriginal:false,photoEncoding:false,...(!this.fridgeWrite?{fridgeBusy:false}:{}),...(clearSteps?{'draft.steps':[]}:{}),...(clearTitle?{'draft.title':''}:{}),photoTiming:'',photoTip:'',photoBreakdown:'',localSticker:'',stickerHasShadow:false,framePhoto:false,tablePhoto:false,showFrameSource:false,focusBox:null,cropping:false,cropped:false,cloudPhoto:false,captureTime:0,deepAnalyzing:false,detectedTags:[],itemCutting:false,cameraZoom:1,cameraGen:(D(this).cameraGen||0)+1,subject:null,dishPicks:[],fridgeAlternatives:[],...(keepCandidates
?(FC(this)?.some(row=>(!keepItemIds&&row.itemId)||row.box||row.captureSession||(clearAutoExpiry&&(isInt(row.cropGen)||row.origName||(row.expirySource!=='manual'&&(row.expiryDate||row.productionDate||row.expirySource||row.category)))))
?{fridgeCandidates:FC(this).map(({itemId,box,captureSession,...row})=>{const base=keepItemIds&&itemId?{...row,itemId}:row
if(!clearAutoExpiry)return base
const{cropGen,origName,...detached}=base
if(detached.expirySource==='manual')return detached
const{expiryDate,expirySource,productionDate,expiryTag,category,...clean}=detached
return category===HH?{...clean,category}:clean})}
:{})
:{fridgeCandidates:[]})})}
if(!keepCandidates)this.pendingReviewNames=null
if(!keepCandidates||clearAutoExpiry)this.pendingDetectedMeta=null
this.autoFilledTitle=''
this.autoFilledStepTitle=''
this.clearCaptureSelection()
const draft=CD(this)
this.captureDraft=null
if(!draft)return
if(draft.photoEncoding)draft.finishEncode?.('')
if(draft.origPath&&![draft.path,draft.saved,nextPath].includes(draft.origPath))mediaSync.removeLocalPhoto(draft.origPath)
if(draft.path&&draft.path!==nextPath)mediaSync.removeTempFile(draft.path)
if((!keep||draft.ref)&&draft.saved&&draft.saved!==nextPath)wx.getFileSystemManager().unlink({filePath:draft.saved,fail(){}})},async saveCapturePhoto(photo,room=DR(this)){this.keepFridgeEdits({manual:false})
const draft=CD(this)
if(draft?.photoEncoding){photo=await this.waitForEncoding(draft)
if(!photo||draft!==CD(this))throw Error(draft.encodeError||'拍摄已取消')}
if(draft?.encodeError)throw Error(draft.encodeError)
const fridge=DT(this)==='fridge',ref=fridge?D(this).fridgePhotoRef:D(this).photoRef
if(draft?.nameOnly)return''
if(ref||mediaSync.isMediaRef(photo))return ref||photo
const remoteEnabled=D(this).backendConfigured,cloudRecord=(fridge?this.usesCloudFridge():room&&DT(this)!=='planner')&&rooms.isRemoteEnabled(),editing=fridge?D(this).editingFridgeName:D(this).editingDishId
if(!draft&&editing)return photo
if(draft&&D(this).processingPhoto){draft.skipAnalysis=true
sd(this,{processingPhoto:false,photoTiming:''})}
const hadPendingUpload=B(draft?.upload)
if(hadPendingUpload||(remoteEnabled&&draft&&!draft.failed)){try{return await this.cutoutCapture(photo)}catch(error){if(draft!==CD(this))throw error}}else if(remoteEnabled&&draft&&draft.failed&&(cloudRecord||editing)&&!hadPendingUpload){if(!draft.retryAllowed){draft.retryAllowed=true}else{try{return await this.cutoutCapture(photo)}catch(error){if(draft!==CD(this))throw error}}}
const key=fridge?'fridgePhoto':'photo',saved=draft?.saved||await mediaSync.savePhoto(photo,remoteEnabled&&!draft?.failed,{removeBg:true})
if(mediaSync.isUserMediaRef(saved))return saved
if(!saved||(draft?.path===photo&&saved===photo)||/^(?:wxfile:\/\/tmp[_/]|https?:\/\/tmp\/|\/tmp\/)/.test(saved)){throw new Error('无法保存照片，请重试或移除照片。')}
if(draft?.path===photo){mediaSync.removeTempFile(photo)
if(draft.origPath===photo)draft.origPath=saved
draft.path=''
draft.saved=saved
if(draft===CD(this))sd(this,{[key]:saved})
else wx.getFileSystemManager().unlink({filePath:saved,fail(){}})}
if(draft&&(cloudRecord||(editing&&draft.failed))){throw new Error('照片暂存本机，请联网后重试，或移除照片后保存文字。')}
return saved},editDraft(event){this.stopDishAnalysis()
const field=ds(event).field,val=event.detail.value,patch={['draft.'+field]:val,editorMessage:''}
if(field==='title'){this.autoFilledTitle=''
if(this.autoFilledStepTitle&&S(val||'').trim()!==this.autoFilledStepTitle){patch['draft.steps']=[]
this.autoFilledStepTitle=''}}
sd(this,patch)},editIngredient(event){this.stopDishAnalysis()
this.ingredientsEdited=true
const{index,field}=ds(event)
sd(this,{[`draft.ingredients[${index}].${field}`]:event.detail.value})},addIngredient(){this.stopDishAnalysis()
this.ingredientsEdited=true
if(D(this).draft.ingredients.length>=40)return toast('每道菜最多记录 40 项食材。')
sd(this,{'draft.ingredients':[...D(this).draft.ingredients,{rowId:id(),name:'',amount:'',unit:''}]})},removeIngredient(event){this.stopDishAnalysis()
this.ingredientsEdited=true
const index=Number(ds(event).index)
sd(this,{'draft.ingredients':D(this).draft.ingredients.filter((_,i)=>i!==index)})},dismissSubject(){if(FB(this)||D(this).analyzing||DS(this))return
this.keepFridgeEdits()
this.stopDishAnalysis()
this.stopPhotoScan()
if(CD(this))CD(this).dishMatch=null
sd(this,{subject:null,dishPicks:[],...(D(this).subject?{fridgeCandidates:[],fridgeAlternatives:[]}:{})})},useSubject(event){const{subject,draft,editorTarget,saving,analyzing}=this.data
const curTitle=draft.title.trim()
if(saving||analyzing||editorTarget==='fridge'||subject?.kind!=='食物')return
if(curTitle&&curTitle!==this.autoFilledTitle)return
const choice=event?.currentTarget?.dataset?.food
if(choice&&!subject.alternatives?.includes(choice))return
if(choice)this.dismissSubject()
else this.stopDishAnalysis()
const nextTitle=choice||subject.name
this.autoFilledTitle=nextTitle
const patch={'draft.title':nextTitle}
if(choice&&CD(this)){if(CD(this).nosh?.detachCutout)CD(this).nosh.detachCutout(this,CD(this),patch)
else CD(this).displaySeq=(CD(this).displaySeq||0)+1}
if(!choice&&isArr(subject.steps)&&subject.steps.length&&(!draft.steps?.length||this.autoFilledStepTitle)){patch['draft.steps']=subject.steps.map(s=>typeof s==='string'?{text:s.trim()}:s).filter(s=>s?.text)
this.autoFilledStepTitle=nextTitle}else if(choice&&this.autoFilledStepTitle&&this.autoFilledStepTitle!==nextTitle){patch['draft.steps']=[]
this.autoFilledStepTitle=''}
sd(this,patch)},pickIngredient(event){const{draft,dishPicks,saving,analyzing}=this.data
const row=dishPicks?.[ds(event).index]
if(!row||saving||analyzing)return
if(draft.ingredients.length>=40)return toast('每道菜最多记录 40 项食材。')
this.stopDishAnalysis()
this.ingredientsEdited=true
const next=draft.ingredients.slice()
if(!next.some(x=>x.name.trim()===row.name))next.push({name:row.name,amount:row.amount??'',unit:row.unit,rowId:id()})
sd(this,{'draft.ingredients':next,dishPicks:dishPicks.filter(x=>x!==row),editorMessage:''})},pickAllIngredients(){const{draft,dishPicks,saving,analyzing}=this.data
if(!dishPicks?.length||saving||analyzing)return
this.stopDishAnalysis()
this.ingredientsEdited=true
const next=draft.ingredients.slice(),seen=new Set(next.map(x=>x.name.trim())),rest=[]
for(const row of dishPicks){if(seen.has(row.name))continue
if(next.length>=40){rest.push(row);continue}
seen.add(row.name)
next.push({name:row.name,amount:row.amount??'',unit:row.unit,rowId:id()})}
sd(this,{'draft.ingredients':next,dishPicks:rest,editorMessage:''})
if(rest.length)toast('每道菜最多记录 40 项食材。')},async saveDish(){if(this.captureSelection||D(this).itemCutting||DS(this)||D(this).analyzing||DB(this))return
if(DT(this)!=='planner'&&!this.readyToSaveEditor())return
if(D(this).tablePhoto)return toast('请先确认或取消选区')
const session=CD(this)
if(DO(this)&&!await this.reconnectForSave())return
if(session!==CD(this)||DS(this))return
if(D(this).editorMode==='text'&&session?.encodeError)this.discardFailedPhoto()
if(session?.encodeError)return sd(this,{editorMessage:session.encodeError})
if(!this.requireMenuEditor())return
const{draft,editorTarget,editingDishId,photo,photoRef,menuDate}=this.data,isRecipes=editorTarget==='recipes',isPlanner=editorTarget==='planner',room=isRecipes?this.fullRoom():isPlanner?null:this.currentMenuRoom()
if(!isPlanner&&(DR(this)?.code||'')!==this.editorRoomCode){return sd(this,{editorMessage:'共享菜单已切换或失效，请关闭编辑后重试。'})}
const list=isRecipes?(room?room.recipes||[]:this.local.dishes):(room?.dishes||this.personalDayDishes()),existing=editingDishId?list.find(item=>item.id===editingDishId):null
if(editingDishId&&!existing)return sd(this,{editorMessage:'这道菜已被移除，请关闭编辑。'})
const title=draft.title.trim()
if(!title)return sd(this,{editorMessage:'请填写菜名。'})
const rawNotes=draft.notes.trim(),rawRemark=draft.remark.trim()
if(rawRemark.length>300)return sd(this,{editorMessage:'备注最多可填 300 个字符。'})
const keptIngredients=normalizeIngredients((draft.ingredients||[]).filter(item=>item?.name&&S(item.name).trim()).map(item=>({...item,amount:S(item.amount??'').trim()?Number(item.amount):null})))
let ingredients=keptIngredients
if(!ingredients.length&&!this.ingredientsEdited){const inferred=analyzeText(title)
if(inferred.length)ingredients=inferred}
const remark=rawRemark
let savedPhoto=photoRef||photo||(!this.photoRemoved&&(existing?.photoRef||existing?.photo))
const baseDish={title:draft.title.trim(),notes:rawNotes,ingredients}
const makeDish=existing=>{const backendRecipeId=draft.backendRecipeId||existing?.backendRecipeId
const rawSteps=draft.steps?.length?draft.steps:existing?.steps,steps=isArr(rawSteps)?rawSteps.map(s=>typeof s==='string'?{text:s.trim()}:s).filter(s=>s?.text):rawSteps,recipeId=draft.recipeId||existing?.recipeId,next={...(existing?{id:existing.id,...(existing.pinned?{pinned:true}:{}),...(existing.planned?{planned:true}:{}),...(existing.version!=null?{version:this.editingDishVersion??existing.version}:{})}:{id:this.draftDishId||(this.draftDishId=id())}),...baseDish,...(backendRecipeId?{backendRecipeId}:{}),...(steps?{steps}:{}),...(recipeId?{recipeId}:{}),...(existing?{remark}:remark?{remark}:{}),...(room&&existing?this.editedPhotoFields(savedPhoto):savedPhoto?{photo:savedPhoto}:{})}
if(!savedPhoto){const emoji=pickDishEmoji(next)
next.mark=emoji.mark
next.color=emoji.color}
return next}
this.stopDishAnalysis({manual:false})
this.stopPhotoScan()
sd(this,{saving:true,editorMessage:''})
try{if(!photoRef&&(photo||session?.photoEncoding)&&(!existing||session))savedPhoto=await this.saveCapturePhoto(photo,room)
if(session!==CD(this))return
const isEditing=B(editingDishId)
if(isPlanner){const dish=displayDish(makeDish(null),0)
if(mediaSync.isMediaRef(savedPhoto)){dish.photoRef=savedPhoto
dish.photo=mediaSync.getCachedPath(savedPhoto)||await mediaSync.resolveMediaRef(savedPhoto).catch(()=>'')
if(session!==CD(this))return}
if(!this.addCustomPlanDish(dish))return}else if(room){const dish=makeDish(existing)
if(isRecipes){const write=existing?rooms.updateRecipe:rooms.addRecipe
await this.mutateRoom(()=>write({code:room.code,dish}))}else{const write=existing?rooms.updateDish:rooms.addDish
await this.mutateRoom(()=>write({code:room.code,date:menuDate,dish}))}}else{const dish=makeDish(existing)
const nextList=existing
?list.map(item=>item.id===editingDishId?dish:item)
:[...list,dish]
if(!(isRecipes?this.saveLocal({dishes:nextList}):this.saveDayMenu(nextList)))return
this.applyDishes(this.activeMenuDishes())}
if(session!==CD(this))return
if(isRecipes&&!existing&&session?.remember&&(!D(this).subject||D(this).subject.kind==='食物')){try{session.remember(title)}catch(_){}}
const oldLocalPhoto=!room&&existing?.photo&&existing.photo!==savedPhoto?existing.photo:''
if(oldLocalPhoto)this.cleanupUnusedLocalPhoto(oldLocalPhoto)
this.draftDishId=''
this.ingredientsEdited=false
this.releaseCapture({keep:true})
sd(this,{editor:false,saving:false,editingDishId:'',editorMode:'text',cameraDenied:false,photo:'',photoRef:'',dishSearchQuery:'',dishSearchResults:[],dishSearchTotal:0,...(!isRecipes&&!isPlanner&&D(this).tab!=='menu'?{tab:'menu'}:{})})
this.finishEditor()
toast(isEditing?'已保存修改':isRecipes?'已添加到拿手菜单':isPlanner?'已添加到 5 日计划':'已加入菜单')}catch(error){if(room&&DR(this)?.code===room.code&&this.isTerminalRoomError(error.code)){this.roomFailure(room.code,error)}else if(error.code==='DISH_CONFLICT'&&room){void this.refreshRoom({force:true})}
if(session===CD(this))sd(this,{editorMessage:error.message||'保存失败，请稍后重试。'})}finally{if(DS(this))sd(this,{saving:false})}},cleanupUnusedLocalPhoto(photoPath){if(!photoPath||mediaSync.isMediaRef(photoPath)||photoPath.startsWith('/assets/'))return
const refs=new Set([...(this.local?.dishes||[]).map(d=>d?.photo),...Object.values(this.local?.dayMenus||{}).flat().map(d=>d?.photo),...(this.local?.fridgeItems||[]).map(i=>i?.photo)])
if(!refs.has(photoPath))mediaSync.removeLocalPhoto(photoPath)},startDishSwipe(event){this.cancelDishSwipe()
const touch=event.touches?.length===1?event.touches[0]:null
this.dishSwipeStart=touch&&{x:touch.clientX,y:touch.clientY,key:ds(event).key}},cancelDishSwipe(){this.dishSwipeStart=null},finishDishSwipe(event){const start=this.dishSwipeStart
this.cancelDishSwipe()
const touch=event.changedTouches?.[0]
if(!start||!touch||start.key!==ds(event).key)return
const dx=touch.clientX-start.x,dy=touch.clientY-start.y
if(Math.abs(dx)<30||Math.abs(dx)<Math.abs(dy)*1.4)return
this.suppressDishTapUntil=clk()+350
if(dx<0)this.revealDishDelete(event)
else if(D(this).swipeOpen===start.key)sd(this,{swipeOpen:''})},revealDishDelete(event){sd(this,{swipeOpen:ds(event).key})},async deleteListedDish(event){const{list,id}=ds(event)
const{deletingDish,roomBusy,planSaving,saving}=this.data
if(deletingDish||roomBusy||planSaving||saving||D(this).swipeOpen!==list+':'+id)return
const pending=this.ownedRoomPending()
if(pending)return toast(pending)
if(!this.requireMenuEditor())return
if(list==='planner')return this.removePlannedDish(id)
if(list!=='menu'&&list!=='library')return
const room=list==='library'?this.fullRoom():this.currentMenuRoom(),listKey=list==='library'?'recipeLibrary':'dishes',rollback=this.rollbackView()
if(list==='library')this._recipeViewToken=null
const removedLocal=!room?(list==='library'?this.local.dishes:this.personalDayDishes()).find(item=>item.id===id):null
sd(this,{deletingDish:true,swipeOpen:'',...(room?{[listKey]:(this.data[listKey]||[]).filter(item=>item.id!==id)}:{})})
try{if(room){const dish=(list==='library'?room.recipes||[]:room.dishes).find(item=>item.id===id)
if(dish){const payload={code:room.code,dishId:id,version:dish.version}
await this.mutateRoom(()=>list==='library'
?rooms.removeRecipe(payload)
:rooms.removeDish({...payload,date:MD(this)}))}}else if(list==='library'){if(!this.saveLocal({dishes:this.local.dishes.filter(dish=>dish.id!==id)}))return
if(removedLocal?.photo)this.cleanupUnusedLocalPhoto(removedLocal.photo)}else{if(!this.saveDayMenu(this.personalDayDishes().filter(dish=>dish.id!==id)))return
if(removedLocal?.photo)this.cleanupUnusedLocalPhoto(removedLocal.photo)}
if(!room)this.applyDishes(this.activeMenuDishes())}catch(error){if(room)rollback()
toast(error.message||'删除失败，请稍后重试。')
if(error.code==='DISH_CONFLICT'&&room)void this.refreshRoom({force:true})}finally{sd(this,{deletingDish:false})}},editRoomField(event){const field=ds(event).field
const value=event.detail.value
sd(this,{[field]:field==='invite'?rooms.extractInviteCode(value):value})},async recoverSharedRoom(){if(this.unloaded)return false
const version=this.roomVersion
await shared.recover.call(this)
this.finishView()
return!this.unloaded&&version===this.roomVersion},retryRoom(){if(DB(this))return
if(DR(this))return this.refreshRoom()
if(D(this).pendingRoomCode)return this.restoreRoom(D(this).pendingRoomCode)},isTerminalRoomError(code){return[ROOM_MISS,'ROOM_DELETED','ROOM_FORBIDDEN'].includes(code)},async reconnectForSave(){const{room,roomOffline,editorTarget}=this.data
if(!room||this.isTerminalRoomError(roomOffline))return this.requireMenuEditor()
const fridge=editorTarget==='fridge',busy=fridge?'fridgeBusy':'saving',message=fridge?'fridgeMessage':'editorMessage',version=this.roomVersion,scope=FS(this),current=()=>!this.unloaded&&DE(this)&&DR(this)===room&&this.roomVersion===version&&FS(this)===scope
sd(this,{[busy]:true,[message]:''})
try{const next=await rooms.getRoom(room.code)
if(!current())return false
if(next.code!==room.code||next.selfId!==room.selfId||next.revision<room.revision){throw new Error('共享菜单已变化，请关闭编辑后重试。')}
this.applyRoom(next)
if(fridge)sd(this,{fridgeStatus:'ready'})
return true}catch(error){if(current()){this.roomFailure(room.code,error)
sd(this,{[message]:error.message||'同步暂时失败，请再次保存。'})}
return false}finally{if(!this.unloaded)sd(this,{[busy]:false})}},removeUnavailableRoom(){const{roomBusy,roomOffline,canRecoverRoom,pendingRoomCode}=this.data
if(!roomBusy&&roomOffline===ROOM_MISS&&!canRecoverRoom&&pendingRoomCode){this.forgetSavedMenu(pendingRoomCode)}},roomFailure(code,error,{switching=false}={}){const activeCode=DR(this)?.code||D(this).pendingRoomCode||''
if(!switching&&activeCode!==code)return
if(['ROOM_DELETED','ROOM_FORBIDDEN'].includes(error.code)){this.forgetSavedMenu(code,{remoteDeleted:true})
toast(error.message||'请重新加入菜单')
return}
const terminal=this.isTerminalRoomError(error.code),closeCapture=terminal&&DT(this)!=='planner'
if(closeCapture)this.releaseCapture()
const copy=this.local.accountCode===code&&shared.read(code),offline=error.code||'ROOM_UNAVAILABLE'
this.retryAt=clk()+30000
sd(this,{roomOffline:offline,pendingRoomCode:code,canRecoverRoom:B(copy&&offline===ROOM_MISS),...(closeCapture&&DE(this)?{photo:'',photoRef:'',fridgePhoto:'',fridgePhotoRef:''}:{})})
if(copy&&DR(this)?.code!==code)this.applyRoom(copy.room,copy.fridge,true)
if(DR(this))sd(this,{fridgeStatus:'error'})},restoreRoom(code){const active=this._roomRestoring
if(active&&active.code===code&&active.version===this.roomVersion)return active.promise
if(!DI(this)||DB(this)||this.unloaded)return Promise.resolve(false)
const task=this._roomRestoring={code,version:this.roomVersion=(this.roomVersion||0)+1}
return task.promise=this.loadRoom(task)},async loadRoom(task){let{code,version}=task
const lockUi=B(code&&!DR(this))
if(lockUi)sd(this,{roomBusy:true})
try{let room,stock
if(code){const[roomRes,fridgeRes]=await Promise.all([rooms.getRoom(code),rooms.getFridge({code}).catch(()=>null)])
room=roomRes
stock=fridgeRes}else{room=await rooms.getOwnedMenu()}
if(this.unloaded||version!==this.roomVersion)return false
if(!code)this._ownedRoomFailed=null
if(room){if(!code&&DE(this)){this._pendingOwnedRoom={room,version,epoch:getSessionEpoch(),key:this.storageKey}
return false}
if(this.applyRoom(room,stock||undefined)!==false)this.rememberRoom(room)}}catch(error){if(this.unloaded||version!==this.roomVersion)return false
if(code){this.roomFailure(code,error,{switching:true})
version=this.roomVersion
sd(this,{roomMessage:error.message||'恢复上次的共享菜单失败。'})}else if(DI(this)&&!this.local?.usePersonalMenu){this._ownedRoomFailed={key:this.storageKey,epoch:getSessionEpoch()}}}finally{if(this._roomRestoring===task)this._roomRestoring=null
if(!this.unloaded&&version===this.roomVersion&&lockUi)this.finishView({roomBusy:false})}
if(!this.unloaded&&version===this.roomVersion&&!DR(this)&&!DO(this)&&MR(this)&&MR(this).code!==code){return this.restoreRoom(MR(this).code)}
if(!this.unloaded&&version===this.roomVersion&&!this._roomRestoring&&!this._ownedRoomFailed&&!DO(this))this.applyPendingAgentDelta()
return B(DR(this))},async createRoom(){return this.ensureCollabRoomReady(true)},async createAccountRoom(hostName,name){const{photos,recipes,dayMenus}=sharePhotos.prepare(this.local)
const{personalMenuName,fridgeName,recipesName}=this.local,room=await rooms.createRoom({hostName,name:name||personalMenuName,fridgeName,recipesName,accountMenu:true,recipes,dayMenus})
this.sharePhotos={key:sharePhotos.keyOf(room),photos}
this.saveLocal({roomCode:room.code,accountCode:room.code,usePersonalMenu:false,sharePhotoRoom:this.sharePhotos.key})
let stock=null
try{stock=await shared.initialize(room,shared.source(this,room,D(this).cloudReady?D(this).fridgeItems:this.local.fridgeItems))}catch(_){}
return{room,stock}},syncSharePhotos:sharePhotos.sync,syncAccountCode(menus){const{accountCode}=this.local
const main=rooms.confirmedMainRoom(menus,accountCode)
if(main){if(main.code!==accountCode)this.saveLocal({accountCode:main.code})
return}
const current=menus.find(menu=>menu.code===accountCode)
if(current&&(current.independent||current.owned===false||current.accountMenu===false)){this.saveLocal({accountCode:''})}},async fetchSavedMenus(){if(!DI(this)||this.menuCatalogLoading)return
const version=this.roomVersion,activeRevision=DR(this)?.revision,seq=this._catalogSeq=(this._catalogSeq||0)+1
this.menuCatalogLoading=true
try{const result=await rooms.listMenus()
if(this.unloaded||seq!==this._catalogSeq||version!==this.roomVersion||!isArr(result))return
const list=result.filter(menu=>menu?.code)
this.syncAccountCode(list)
const previous=new Map(D(this).savedRooms.map(menu=>[menu.code,menu])),activeRoom=DR(this)
const menus=list.map(menu=>{const merged={...previous.get(menu.code),...menu}
if(activeRoom&&activeRoom.code===menu.code&&activeRoom.revision!==activeRevision&&activeRoom.name){merged.name=activeRoom.name}
return merged})
const pending=D(this).pendingRoomCode||DR(this)?.code
if(previous.has(pending)&&!menus.some(menu=>menu.code===pending))menus.push(previous.get(pending))
const{accountCode}=this.local,defaultMenu=previous.get(accountCode)
if(defaultMenu&&!menus.some(menu=>menu.code===accountCode)&&shared.read(accountCode))menus.push(defaultMenu)
const catalog=this.menuNames(DR(this),menus),roomsChanged=JSON.stringify(catalog.savedRooms)!==JSON.stringify(D(this).savedRooms)
if(roomsChanged)this.saveLocal({savedRooms:catalog.savedRooms})
if(roomsChanged||catalog.displayMenuName!==D(this).displayMenuName||catalog.displayFridgeName!==D(this).displayFridgeName||catalog.displayRecipesName!==D(this).displayRecipesName||catalog.menuCount!==D(this).menuCount){sd(this,catalog)}
if(catalog.mainRoom&&!DR(this)&&!DO(this)&&!DE(this)&&!DB(this)){await this.restoreRoom(catalog.mainRoom.code)}}catch(_){}finally{this.menuCatalogLoading=false}},openMenuInvitation(){if(DO(this)||DB(this)||(DR(this)&&!DR(this).owned))return
this.showSettingsPanel('menuInvite')
return this.ensureCollabRoomReady(true)},openShareActionSheet(){if(DB(this)||D(this).planSaving||D(this).deletingDish)return
this.cancelDishSwipe()
sd(this,{shareActionSheet:true,inviteSheet:false,joinSheet:false,menuSheet:false,swipeOpen:'',roomMessage:''})},chooseShareCollab(){sd(this,{shareActionSheet:false})
this.openCollabInviteSheet()},chooseSharePoster(){sd(this,{shareActionSheet:false})
this.openMenuShare({currentTarget:{dataset:{source:'menu'}}})},async openCollabInviteSheet(){if(DB(this)||D(this).planSaving||D(this).deletingDish||DO(this))return
if(!DI(this))return toast('请先在设置中登录后使用共同编辑。')
this.cancelDishSwipe()
const defaultName=DR(this)?.name||D(this).displayMenuName||(D(this).nickname?`${D(this).nickname}的菜单`:'我的菜单')
sd(this,{shareActionSheet:false,inviteSheet:true,joinSheet:false,menuSheet:false,swipeOpen:'',roomMessage:'',roomName:defaultName})
if(!DR(this)){await this.ensureCollabRoomReady(true)}},async ensureCollabRoomReady(silent=false){if(DO(this))return false
if(DR(this))return true
if(!DI(this)||DB(this)||DS(this))return false
const hostName=(D(this).nickname||'').trim()||'我',menuName=D(this).displayMenuName||this.local.personalMenuName||(hostName==='我'?'我的菜单':`${hostName}的菜单`),{accountCode}=this.local,code=MR(this)?.code||(!D(this).extraRooms.some(menu=>menu.code===accountCode)&&accountCode),ok=await this.enterRoom(()=>code?rooms.getRoom(code):this.createAccountRoom(hostName,menuName))
if(ok&&!D(this).nickname.trim()){this.saveLocal({nickname:hostName})
sd(this,{nickname:hostName,nicknameSaved:true})}
if(ok&&!silent)toast('已生成专属协作邀请')
return ok},async copyInviteLinkAction(){if(!DR(this)){const ready=await this.ensureCollabRoomReady(true)
if(!ready)return}
this.copyInviteText()},openCreateMenuFromSwitcher(){if(DB(this))return
if(!DI(this))return toast('请先在设置中登录后创建菜单。')
if(D(this).tab!=='settings')this.settingsReturnTab=D(this).tab
this.showSettingsPanel('createMenu',{menuSheet:false,tab:'settings'})},openJoinSheetFromSwitcher(){sd(this,{menuSheet:false,shareActionSheet:false})
this.openJoinInviteSheet('')},openJoinInviteSheet(presetCode=''){if(DB(this))return
if(!DI(this))return toast('请先在设置中登录后加入共享菜单。')
const code=rooms.extractInviteCode(presetCode)
this.cancelDishSwipe()
sd(this,{shareActionSheet:false,joinSheet:true,inviteSheet:false,menuSheet:false,swipeOpen:'',invite:code,invitePreview:null,invitePreviewLoading:false,invitePreviewError:'',roomMessage:''})
if(code.length===8)this.previewInviteCode(code)},switchToJoinSheet(){this.openJoinInviteSheet('')},closeCollabSheets(){if(DB(this))return
this.invitePreviewReq=null
const restoreAfterInvite=B(this._inviteColdStart&&!DR(this)&&!DO(this)&&DI(this))
this._inviteColdStart=false
sd(this,{shareActionSheet:false,inviteSheet:false,joinSheet:false,invitePreviewLoading:false,invitePreviewError:'',roomMessage:''})
if(restoreAfterInvite){const prevCode=this.local.roomCode||MR(this)?.code
if(prevCode)void this.restoreRoom(prevCode)}},async startCollabSharing(){await this.ensureCollabRoomReady(false)},copyInviteText(){const room=DR(this)
if(!room||DO(this))return
const host=D(this).nickname||room.ownerName||'我',shareUrl=typeof window!=='undefined'&&window.location&&/^https?:/.test(window.location.href)
?`${window.location.origin}${window.location.pathname}?code=${encodeURIComponent(room.code)}`
:''
const text=`邀请码 ${room.code} · ${host}邀请你共同编辑「${room.name}」，打开「今天吃啥」粘贴口令加入。${shareUrl}`
wx.setClipboardData({data:text,success:()=>toast('已复制邀请口令，发给好友即可加入')})},editInviteInput(event){this.invitePreviewReq=null
const raw=S(event.detail.value||''),extracted=rooms.extractInviteCode(raw),display=extracted.length===8?extracted:raw.toUpperCase().replace(/[^0-9A-Z]/g,'').slice(0,8)
if(extracted.length===8)return this.previewInviteCode(extracted,{invite:display})
sd(this,{invite:display,invitePreviewError:'',roomMessage:'',invitePreview:null,invitePreviewLoading:false})},lookupInvitePreview(){const raw=S(D(this).invite||'').trim()
const code=rooms.extractInviteCode(raw)
if(code.length!==8){const confusable=/^[0-9A-Z]{8}$/i.test(raw)&&/[01IO]/i.test(raw)
return sd(this,{invitePreviewError:confusable?'邀请码不含 0、1、I、O，请核对后重试。':'请输入完整的 8 位邀请码（或粘贴邀请口令）。',invitePreview:null})}
this.previewInviteCode(code,code!==D(this).invite?{invite:code}:null)},async previewInviteCode(rawCode,extra=null){const code=rooms.extractInviteCode(rawCode)
if(code.length!==8)return
const req={}
this.invitePreviewReq=req
const keepPreview=D(this).invitePreview&&D(this).invitePreview.code===code
sd(this,{...(extra||{}),invitePreviewLoading:true,invitePreviewError:'',roomMessage:'',...(keepPreview?{}:{invitePreview:null})})
try{const info=await rooms.previewRoom({code,date:MD(this)})
if(this.invitePreviewReq!==req)return
const decorated={...info,members:(info.members||[]).map(m=>({...m,initial:Array.from(m.name||'友')[0]||'友'}))}
sd(this,{invitePreview:decorated,invitePreviewLoading:false,invitePreviewError:''})}catch(error){if(this.invitePreviewReq!==req)return
sd(this,{invitePreview:null,invitePreviewLoading:false,invitePreviewError:error.code===ROOM_MISS
?'暂时查不到这个邀请码，请重试或请管理员重新邀请。':error.message||'暂时无法查询，请重试。'})}},promptSignInForInvite(rawCode){const code=rooms.extractInviteCode(rawCode||D(this).invite)
this.pendingJoinInvite=code
this.pendingJoinNickname=(D(this).nickname||'').trim()
sd(this,{...(code?{invite:code}:{}),joinSheet:false,tab:'settings',settingsPanel:'main',settingsTitle:settingsTitles.main,roomMessage:'请先登录，登录后将自动加入共享菜单。'})
toast('请先登录，登录后自动加入共享菜单')
return false},async autoJoinInviteAfterSignIn(code,fallbackNick=''){const nick=(D(this).nickname||fallbackNick||'').trim()||'饭搭子'
if(await this.enterRoom(()=>rooms.joinRoom({code,name:nick}))){if(!D(this).nickname.trim()){this.saveLocal({nickname:nick})
sd(this,{nickname:nick,nicknameSaved:true})}
sd(this,{joinSheet:false,invite:'',invitePreview:null,invitePreviewError:'',tab:'menu'})
toast(`已加入「${DR(this)?.name || '共享菜单'}」，可以一起点菜啦`)
return true}
if(!this.unloaded)this.openJoinInviteSheet(code)
return false},async acceptInviteAndJoin(){if(DB(this)||DS(this)||D(this).invitePreviewLoading)return false
const preview=D(this).invitePreview
if(!DI(this))return this.promptSignInForInvite(preview?.code||D(this).invite)
if(!preview||preview.code!==D(this).invite)return false
if(preview.alreadyMember){if(await this.enterRoom(()=>rooms.getRoom(preview.code))){sd(this,{joinSheet:false,invite:'',invitePreview:null,invitePreviewError:''})
if(D(this).tab!=='menu')this.switchTab({currentTarget:{dataset:{tab:'menu'}}})
toast(`已切换到「${preview.name}」`)
return true}
return false}
const nick=(D(this).nickname||'').trim()||'饭搭子'
if(await this.enterRoom(()=>rooms.joinRoom({code:preview.code,name:nick}))){if(!D(this).nickname.trim()){this.saveLocal({nickname:nick})
sd(this,{nickname:nick,nicknameSaved:true})}
sd(this,{joinSheet:false,invite:'',invitePreview:null,invitePreviewError:''})
if(D(this).tab!=='menu')this.switchTab({currentTarget:{dataset:{tab:'menu'}}})
toast(`已加入「${preview.name}」，可以一起点菜啦`)
return true}
return false},async createManagedMenu(){const{signedIn,roomBusy,nickname,roomName}=this.data
if(!signedIn||roomBusy)return
const name=roomName.trim()
if(!name||!nickname.trim())return sd(this,{roomMessage:'请填写菜单名和昵称。'})
if(await this.enterRoom(()=>rooms.createMenu({name,hostName:nickname.trim(),recipes:[]})))this.showSettingsPanel('manage')},openRenameSheet(event){const{target}=ds(event)
const{room,roomBusy}=this.data
if(roomBusy||!this.requireMenuEditor())return
const key=renameFields[target],renameValue=target==='menu'?D(this).displayMenuName:(room||this.local)[key]||''
sd(this,{renameSheet:true,renameTarget:target,renameValue,roomMessage:''})},closeRenameSheet(){if(!DB(this))sd(this,{renameSheet:false,roomMessage:''})},async saveMenuName(){const{room,roomBusy,roomName,renameSheet,renameTarget,renameValue}=this.data
if(roomBusy||!this.requireMenuEditor())return
const target=renameSheet?renameTarget:'menu',value=(renameSheet?renameValue:roomName).trim()
if(target==='menu'&&!value)return sd(this,{roomMessage:'请填写菜单名。'})
const key=renameFields[target],saved=room?await this.enterRoom(()=>rooms.renameMenu({code:room.code,[key]:value}))
:this.saveLocal({[target==='menu'?'personalMenuName':key]:value})
if(saved){if(renameSheet)this.closeRenameSheet()
else this.showSettingsPanel('manage')}},async toggleMemberPermission(event){const{room,roomBusy}=this.data
if(DO(this)||roomBusy||!room?.owned)return
const member=room.members.find(item=>item.id===ds(event).id)
if(!member||member.id===room.ownerId)return
await this.enterRoom(()=>rooms.setMemberPermission({code:room.code,memberId:member.id,canEdit:!member.canEdit}))},requestMenuDeletion(){const{room,roomBusy}=this.data
if(!room?.owned||roomBusy)return
wx.showModal({title:'确认删除菜单？',content:`「${room.name}」和其中的餐单将被删除，成员也会失去访问权限。此操作无法撤销。`,confirmText:'删除',confirmColor:'#a63724',success:({confirm})=>{if(confirm)this.deleteManagedMenu(room.code)}})},async deleteManagedMenu(code){const{room,roomBusy}=this.data
if(DO(this)||roomBusy||!room?.owned||room.code!==code)return
let expectedVersion=this.roomVersion=(this.roomVersion||0)+1
sd(this,{roomBusy:true,roomMessage:''})
try{await rooms.deleteMenu(code)
if(this.unloaded||expectedVersion!==this.roomVersion)return
this.forgetSavedMenu(code,{remoteDeleted:true})
expectedVersion=this.roomVersion
toast('菜单已删除')}catch(error){if(this.unloaded||expectedVersion!==this.roomVersion)return
sd(this,{roomMessage:error.message||'菜单暂时无法删除，请重试。'})}finally{if(!this.unloaded&&expectedVersion===this.roomVersion)this.finishView({roomBusy:false})}
if(!this.unloaded&&expectedVersion===this.roomVersion&&!DR(this)&&MR(this))await this.restoreRoom(MR(this).code)},forgetSavedMenu(code,{remoteDeleted=false}={}){const savedRooms=D(this).savedRooms.filter(menu=>menu.code!==code)
const wasActive=DR(this)?.code===code||D(this).pendingRoomCode===code||this.local.roomCode===code,savedOk=this.saveLocal({savedRooms,...(this.local.accountCode===code?{accountCode:'',sharePhotoRoom:''}:{}),...(wasActive?{roomCode:'',usePersonalMenu:true}:{})})
if(!savedOk&&!remoteDeleted)return
shared.forget(code)
sd(this,{...this.menuNames(wasActive?null:DR(this),savedRooms),roomMessage:''})
if(wasActive)this.clearActiveRoom()
if(wasActive&&MR(this)&&!DB(this))this.restoreRoom(MR(this).code)},async joinRoom(){const{nickname,invite}=this.data
if(DB(this)||DS(this))return false
if(!DI(this))return this.promptSignInForInvite(invite)
const code=rooms.extractInviteCode(invite)
if(!nickname.trim()||code.length!==8)return sd(this,{roomMessage:'请填写你的昵称和 8 位邀请码。'})
if(await this.enterRoom(()=>rooms.joinRoom({code,name:nickname.trim()}))){sd(this,{invite:''})
if(D(this).tab==='settings')this.showSettingsPanel('manage')
return true}
return false},rememberRoom(room){if(this.unloaded||!DR(this))return
const{code,name,owned,canEdit,accountMenu,independent,memberCount}=DR(this),entry={code,name,owned,canEdit,accountMenu,independent,memberCount},savedRooms=[entry,...D(this).savedRooms.filter(item=>item.code!==code)],nickname=D(this).nickname.trim()||room.members.find(member=>member.id===room.selfId)?.name||'',roomState={roomCode:room.code,savedRooms,nickname,usePersonalMenu:false}
if(this.sharePhotos)roomState.sharePhotoRoom=this.sharePhotos.key
this.saveLocal(roomState)
sd(this,{...this.menuNames(DR(this),savedRooms),nickname,nicknameSaved:B(nickname)})},async enterRoom(action,{throwOnError=false}={}){if(this.unloaded)return false
const version=this.roomVersion=(this.roomVersion||0)+1
sd(this,{roomBusy:true,roomMessage:''})
try{const result=await action()
if(this.unloaded||version!==this.roomVersion)return false
const room=result?.room||result
this.applyRoom(room,result?.stock)
this.rememberRoom(room)
return true}catch(error){if(this.unloaded||version!==this.roomVersion)return false
sd(this,{roomMessage:error.message||'暂时进不了共享菜单，请稍后重试。'})
if(throwOnError)throw error
return false}finally{if(!this.unloaded&&version===this.roomVersion)this.finishView({roomBusy:false})}},applyRoom(room,stock,offline=false){if(this.unloaded)return
if(!room||!isArr(room.dishes))throw new Error('无法读取共享菜单。')
const switching=DR(this)?.code!==room.code||DR(this)?.selfId!==room.selfId
if(!switching&&room.revision<DR(this).revision)return false
if(!switching&&stock?.revision<this.fridgeRevision)stock=null
const backup=this.local.accountCode===room.code&&shared.read(room.code)
if(backup&&!offline&&backup.room.selfId===room.selfId&&(backup.room.revision>room.revision||(stock&&backup.fridge?.revision>stock.revision))){throw new Error('云端版本较旧，请稍后重试。')}
const reconnect=DO(this)&&!offline
if(!offline||switching)this.roomPollFailures=0
const ownerId=room.ownerId||room.members[0]?.id,owned=B(room.owned!==false&&ownerId&&ownerId===room.selfId)
if(!offline)this.syncAccountCode([{...room,owned}])
const previous=D(this).savedRooms.find(item=>item.code===room.code),independent=room.independent??previous?.independent,memberCount=room.memberCount??room.members.length
room={...room,owned,independent,memberCount}
const selfMember=room.members.find(member=>member.id===room.selfId),canEdit=owned||(room.canEdit!==false&&selfMember?.canEdit!==false),closeRoomEditor=(switching||!canEdit)&&DT(this)!=='planner'
if(closeRoomEditor)this.releaseCapture()
if(switching){this.cancelPlan()
this._pendingCloudSnapshot=this._recipeViewToken=null
this.skippedIngredients.clear()}
const decoratedMembers=room.members.map((member,idx)=>({...member,canEdit:idx===0||member.canEdit!==false,initial:Array.from(member.name)[0]||'友'})),ownerName=room.members.find(member=>member.id===ownerId)?.name||'',fullRoom={...room,ownerId,owned,canEdit,ownerName,members:decoratedMembers}
this._roomKey=this.storageKey
this._roomEpoch=getSessionEpoch()
this._roomPayload=fullRoom
if(!offline)this.lastRoomSyncAt=clk()
const lightRoom={...fullRoom}
for(const key of['dayMenus','dishes','recipes']){Object.defineProperty(lightRoom,key,{value:fullRoom[key],enumerable:false})}
sd(this,{room:lightRoom,...this.menuNames(room),...(!offline?{roomOffline:'',pendingRoomCode:'',canRecoverRoom:false}:{}),...(switching?sharePhotos.bind(this,fullRoom):{}),...(closeRoomEditor&&DE(this)?{photo:'',photoRef:'',fridgePhoto:'',fridgePhotoRef:''}:{}),roomMessage:'',...(switching?{basketScope:'menu',swipeOpen:''}:{})})
if(!offline)shared.cache(this,fullRoom,stock)
if(switching){const cached=backup?.room?.selfId===room.selfId&&backup.fridge
this.resetFridge(stock||cached,{skipSync:true})
if(cached&&!stock&&!offline){sd(this,{fridgeStatus:'loading'})
this.refreshFridge()}}else if(stock)this.applyFridgeSnapshot(stock,{skipSync:true})
else if(reconnect)this.refreshFridge()
this.applyDishes(this.activeMenuDishes())
if(D(this).tab==='compare')this.loadShoppingOffers()
this.startPolling()},startPolling(){if(!this.active||!this.usesCloudFridge())return
const solo=!DR(this)||(DR(this).memberCount??1)<=1,interval=solo?30000:5000
if(this.pollTimer&&this._pollInterval===interval)return
this.stopPolling()
this._pollInterval=interval
this.pollTimer=setInterval(()=>{if(DE(this)||(DO(this)&&clk()<this.retryAt))return
if(['settings','share','welcome','survey'].includes(D(this).tab))return
if(DR(this))this.refreshRoom()
const multi=(DR(this)?.memberCount??1)>1
if(multi||['fridge','compare'].includes(D(this).tab))this.refreshFridge()},interval)},stopPolling(){clearInterval(this.pollTimer)
this.pollTimer=null
this._pollInterval=0},async refreshRoom({force=false}={}){const{room,roomBusy,saving}=this.data
if(this._roomRestoring)return this._roomRestoring.promise
if((!force&&DE(this))||!room||roomBusy||(!force&&saving)||this.polling||this.fridgeWrite)return
const version=this.roomVersion,shortCircuit=!force&&!DO(this)&&isInt(room.revision)
this.polling=true
try{let next=await(shortCircuit
?rooms.getRoom(room.code,{knownRevision:room.revision,...(isInt(room.memberCount)?{knownMemberCount:room.memberCount}:{}),...(typeof room.canEdit==='boolean'?{knownCanEdit:room.canEdit}:{})})
:rooms.getRoom(room.code))
if(shortCircuit&&next?.unchanged===true&&next.selfId&&next.selfId!==room.selfId){next=await rooms.getRoom(room.code)}
if(!this.unloaded&&version===this.roomVersion&&room.code===DR(this)?.code){const unchanged=shortCircuit&&next?.unchanged===true
const nextOwnerId=!unchanged&&(next.ownerId||next.members?.[0]?.id),nextSelf=!unchanged&&next.members?.find(member=>member.id===next.selfId),nextCanEdit=unchanged||B(next.owned!==false&&nextOwnerId&&nextOwnerId===next.selfId)||(next.canEdit!==false&&nextSelf?.canEdit!==false),lostEdit=!unchanged&&(!nextCanEdit||next.selfId!==room.selfId)
if(!this.active&&!lostEdit)return
this.lastRoomSyncAt=clk()
if(unchanged){this.roomPollFailures=0
if(this._pollRoomError&&D(this).roomMessage){this._pollRoomError=false
sd(this,{roomMessage:''})}
return}
if(next.selfId===room.selfId&&next.revision<DR(this).revision)return
this.roomPollFailures=0
this._pollRoomError=false
if(!force&&DE(this)&&!lostEdit)return
const membersChanged=(next.memberCount??next.members.length)!==room.memberCount,menuChanged=next.selfId!==room.selfId||next.accountMenu!==room.accountMenu||(next.independent!=null&&next.independent!==room.independent)
if(next.revision!==room.revision||menuChanged||membersChanged||lostEdit||DO(this)){this.applyRoom(next)
if(menuChanged||membersChanged||lostEdit||next.name!==room.name||DR(this).canEdit!==room.canEdit)this.rememberRoom(next)}else if(this._pollRoomError&&D(this).roomMessage){this._pollRoomError=false
sd(this,{roomMessage:''})}}}catch(error){const terminal=this.isTerminalRoomError(error.code)
if(!this.unloaded&&(this.active||terminal)&&version===this.roomVersion&&room.code===DR(this)?.code){if(!terminal){if(DE(this))return
this.roomPollFailures=(this.roomPollFailures||0)+1
if(this.roomPollFailures<3&&!DO(this))return}
this._pollRoomError=true
this.roomFailure(room.code,error)
sd(this,{roomMessage:error.message||'同步暂时失败。'})}}finally{this.polling=false}},async mutateRoom(action){let batch=this._roomWrites
if(!batch||batch.version!==this.roomVersion){batch=this._roomWrites={version:this.roomVersion=(this.roomVersion||0)+1,count:0}}
const active=DR(this)
batch.count++
try{const room=await action()
if(this.unloaded||batch.version!==this.roomVersion||!active||active.code!==DR(this)?.code||active.selfId!==DR(this)?.selfId||active.code!==room.code||active.selfId!==room.selfId)return false
return this.applyRoom(room)!==false}finally{if(!--batch.count&&this._roomWrites===batch)this._roomWrites=null}},openPersonalMenu(){if(DB(this)||DS(this)||D(this).planSaving||D(this).deletingDish)return
const code=MR(this)?.code
if(code)return this.openSavedRoom({currentTarget:{dataset:{code}}})
if(!this.saveLocal({roomCode:'',usePersonalMenu:true}))return
const fromManager=D(this).tab==='settings'&&D(this).settingsPanel==='manage'
this.clearActiveRoom()
if(!fromManager)this.switchTab({currentTarget:{dataset:{tab:'menu'}}})},clearActiveRoom(){this.sharePhotos=null
this.roomVersion+=1
this.cancelPlan()
this._roomPayload=this._pendingCloudSnapshot=this._pendingOwnedRoom=this._recipeViewToken=this._roomRestoring=null
const switching=B(DR(this)||DO(this)),closeRoomEditor=switching&&DT(this)!=='planner'
if(switching){this.skippedIngredients.clear()
if(closeRoomEditor)this.releaseCapture()}
sd(this,{...sharePhotos.empty,room:null,roomOffline:'',pendingRoomCode:'',canRecoverRoom:false,...this.menuNames(null),invite:'',roomMessage:'',menuSheet:false,renameSheet:false,basketScope:'menu',swipeOpen:'',...(closeRoomEditor&&DE(this)?{editor:false,editingDishId:'',editingFridgeName:'',photo:'',photoRef:'',fridgePhoto:'',fridgePhotoRef:''}:{})})
if(switching)this.resetFridge()
this.applyDishes(this.activeMenuDishes())},async openSavedRoom(event){if(!DI(this)||DB(this)||DS(this)||D(this).planSaving||D(this).deletingDish)return
const{code}=ds(event)
if(DR(this)?.code===code&&DO(this)){await this.retryRoom()
const{pendingRoomCode,roomOffline,canRecoverRoom}=this.data
if(pendingRoomCode===code&&roomOffline===ROOM_MISS&&!canRecoverRoom)this.confirmRemoveSavedMenu(code)
return}
try{if(DR(this)?.code!==code)await this.enterRoom(()=>rooms.getRoom(code),{throwOnError:true})}catch(error){if(error.code!==ROOM_MISS)return
if(this.local.accountCode===code&&shared.read(code)){this.roomFailure(code,error,{switching:true})
this.openSharedMenu()}else this.confirmRemoveSavedMenu(code)
return}
if(D(this).tab==='settings'&&D(this).settingsPanel==='manage'){if(!DR(this)?.accountMenu)this.selectMenuDate(TK(this))
this.closeMenuSwitcher()}else this.openSharedMenu()},confirmRemoveSavedMenu(code){if(this.local.accountCode===code&&shared.read(code))return
const version=this.roomVersion
wx.showModal({title:'移除失效菜单？',content:'该共享菜单已失效或已重置，是否从菜单列表移除？',confirmText:'移除',success:({confirm})=>{if(confirm&&version===this.roomVersion)this.forgetSavedMenu(code)}})},openSharedMenu(){if(!DR(this)?.accountMenu)this.selectMenuDate(TK(this))
if(D(this).tab==='menu')sd(this,{menuSheet:false})
else this.switchTab({currentTarget:{dataset:{tab:'menu'}}})},copyInvite(){if(DR(this)&&!DO(this))wx.setClipboardData({data:DR(this).code})},async retryFridgeOrRoom(){if(DO(this)){await this.retryRoom()
if(!DO(this))this.refreshFridge()
return}
this.refreshFridge()},editArea(event){const area=event.detail.value
const signature=quoteSignature(this.pickedItems(),area),changed=this.currentQuoteSignature!==signature
if(changed)this.currentQuoteSignature=signature
sd(this,{area,...(changed?this.offersResetPatch(area):{platformCards:platformCards(D(this).offers,shoppingPlatformTargets,area)})})
this.syncBackendMarket()},rememberArea(){const area=D(this).area.trim()
if(this.local.area!==area)this.saveLocal({area})
sd(this,{platformCards:platformCards(D(this).offers,shoppingPlatformTargets,area)})
this.loadShoppingOffers()},applyLocatedArea(nextArea){const area=S(nextArea||'').trim().slice(0,80)
if(!area)return
this.saveLocal({area})
this.currentQuoteSignature=quoteSignature(this.pickedItems(),area)
sd(this,{area,...this.offersResetPatch(area),quoteMessage:''})
this.syncBackendMarket()
this.loadShoppingOffers()},locateDeliveryArea(){if(D(this).locatingArea)return
sd(this,{locatingArea:true,quoteMessage:''})
const done=()=>sd(this,{locatingArea:false})
if(wx.chooseLocation){wx.chooseLocation({success:res=>{done()
const label=[res.address,res.name].filter(B).join(' ').trim()
if(label){this.applyLocatedArea(label)
toast('已更新定位区域')}},fail:error=>{done()
if(error?.errMsg?.includes('cancel'))return
toast('请开启定位权限，或直接在输入框填写地址。')}})
return}
done()
toast('请直接在上方输入配送城市和区域。')},pickedItems(){return D(this).shopping.filter(item=>item.picked)},showOffers(offers){this.offers=offers
const rows=displayOffers(offers,D(this).selectedCount),sources=new Set(rows.map(row=>row.source)),source=sources.size>1?'mixed':rows[0]?.source||'',now=new Date()
sd(this,{offers:rows,platformCards:platformCards(rows,shoppingPlatformTargets,D(this).area),offerSource:source,offerTime:`${S(now.getHours()).padStart(2, '0')}:${S(now.getMinutes()).padStart(2, '0')}`,quoteMessage:rows.length?'':'当前没有可比较的报价，请尝试其他配送区域。'})},loadShoppingOffers(){const{area,cloudReady,backendConfigured,selectedCount,offers,tab,fridgeStatus,backendGrocery,backendMarketLoading}=this.data
if(tab!=='compare'||fridgeStatus!=='ready'||!selectedCount)return
if(cloudReady&&area.trim()&&!offers.length){this.fetchOffers({automatic:true})}else if(!cloudReady&&backendConfigured&&!backendGrocery&&!backendMarketLoading){void this.loadBackendMarket({automatic:true})}},async fetchOffers(event){if(this.livePending||D(this).quoteSheet||D(this).fridgeStatus!=='ready')return
const{area,cloudReady,backendConfigured}=this.data,items=this.pickedItems()
if(!items.length)return sd(this,{quoteMessage:'请勾选要购买的食材。'})
if(!cloudReady){if(backendConfigured)return this.loadBackendMarket()
return sd(this,{quoteMessage:'实时平台报价尚未接入，可以手动录入价格。'})}
if(!area.trim())return sd(this,{quoteMessage:'请填写城市和配送区域。'})
if(event?.automatic&&this.automaticQuoteSignature===this.currentQuoteSignature)return
const signature=this.currentQuoteSignature
this.automaticQuoteSignature=signature
this.livePending=true
sd(this,{fetching:true,quoteMessage:''})
try{const{result}=await wx.cloud.callFunction({name:'comparePrices',data:{area:area.trim(),items}})
if(signature!==this.currentQuoteSignature)return
if(!result||result.error){sd(this,{quoteMessage:result?.error||'获取报价失败，请稍后重试。'})
return}
const manual=this.offers.filter(offer=>offer.source==='manual'),incomingSource=result.source==='demo'?'demo':'live',allowedPlatforms=supportedPlatformsForArea(area),live=isArr(result.offers)
?result.offers.filter(offer=>allowedPlatforms.some(p=>p.match.test(offer.provider||''))).map(offer=>({...offer,source:incomingSource}))
:[]
this.showOffers([...live,...manual])
if(!allowedPlatforms.length){sd(this,{quoteMessage:'当前定位暂不在小象、叮咚、盒马配送区域内。'})}else if(!D(this).offers.some(offer=>offer.source===incomingSource)){sd(this,{quoteMessage:'此配送区域未返回实时平台报价。'})}}catch(error){if(signature===this.currentQuoteSignature)sd(this,{quoteMessage:'暂时无法连接报价服务。'})}finally{this.livePending=false
sd(this,{fetching:false})
if(signature!==this.currentQuoteSignature)this.loadShoppingOffers()}},openQuoteSheet(){if(!D(this).selectedCount)return sd(this,{quoteMessage:'请勾选要购买的食材。'})
if(this.livePending)return
this.manualSignature=this.currentQuoteSignature
sd(this,{quoteSheet:true,quoteDraft:emptyQuote(),quoteMessage:'',manualError:''})},closeQuoteSheet(){this.finishView({quoteSheet:false})},editQuote(event){sd(this,{['quoteDraft.'+ds(event).field]:event.detail.value,manualError:''})},saveQuote(){const{quoteDraft,selectedCount}=this.data
if(this.manualSignature!==this.currentQuoteSignature){this.finishView({quoteSheet:false,quoteMessage:'食材清单已变化，请按新清单重新录入。'})
return}
const provider=quoteDraft.provider.trim(),goodsCents=readCents(quoteDraft.goods),feeCents=quoteDraft.fee.trim()?readCents(quoteDraft.fee):0,url=quoteDraft.url.trim(),target=checkoutTarget({url})
if(!provider||goodsCents===null||feeCents===null||(url&&!target)){sd(this,{manualError:'请填写平台、正确的金额及有效的 HTTPS 链接（可选）。'})
return}
if(this.offers.filter(offer=>offer.source==='manual').length>=30){sd(this,{manualError:'最多录入 30 条报价。'})
return}
this.showOffers([...this.offers,{provider,goodsCents,feeCents,coveredCount:selectedCount,target,source:'manual'}])
this.finishView({quoteSheet:false})},removeQuote(event){const index=Number(ds(event).id.replace('offer-',''))
if(this.offers[index]?.source!=='manual')return
const offers=this.offers.filter((_,i)=>i!==index)
if(offers.length)this.showOffers(offers)
else this.clearOffers()},checkout(event){const offer=D(this).offers.find(row=>row.id===ds(event).id)
if(!offer?.target)return
const{appId,path,url}=offer.target
if(!appId){wx.setClipboardData({data:url})
return}
this.copyAndOpenPlatform({appId,path})},chooseShoppingPlatform(event){const card=D(this).platformCards.find(item=>item.key===ds(event).key)
if(card)this.copyAndOpenPlatform(card.target)},copyAndOpenPlatform(target){if(!this.copyShoppingList())return
if(!target?.appId)return
wx.navigateToMiniProgram({appId:target.appId,path:target.path,fail:error=>{if(!error.errMsg?.includes('cancel'))toast('无法打开该购买入口。')}})}})
