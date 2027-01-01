const B=Boolean
const D=p=>p.data,ds=e=>e.currentTarget.dataset,sd=(p,d,c)=>c?p.setData(d,c):p.setData(d),isArr=Array.isArray,toast=(title,icon='none')=>wx.showToast({title,icon}),{generatePlan,swapPlanDish,isDishAllowedByOptions}=require('./meal-planner'),{money,readCents}=require('./shopping'),rooms=require('./room-client'),{newDishes,pickStrongCat}=require('./agent-delta'),{isEdibleFridgeItem}=require('./fridge'),{currentWeek}=require('./menu-calendar'),api=require('./backend-client'),{MEAT_CHOICES,BUDGET_CHOICES,TASTE_QUICK_CHIPS,normalizeMeatRatio,meatLabelForRatio,normalizeBudgetTier,budgetValueForTier,parseTasteAvoidText,splitAvoid,legacyTasteTextFromPlan,appendChipToTasteText,syncSurveyPrefsFromPlan,surveyFromLocal}=require('./onboarding'),defaultOptions={mode:'daily',servings:2,meatRatio:50,maxComp:5,budget:0,budgetTier:'不限',tasteAvoidText:'',flavors:[],avoidSpicy:false,avoidKeywords:[],excludeSeafood:false,seed:0},limits={servings:[1,8],maxComp:[1,5],budget:[20,180]}
function normalizePlanOptions(raw={},editingTaste){const meatRatio=normalizeMeatRatio(raw.meatRatio)
const budgetTier=normalizeBudgetTier(raw.budgetTier,raw.budget),budget=budgetValueForTier(budgetTier),taste=parseTasteAvoidText(legacyTasteTextFromPlan(raw))
if(!editingTaste){const saved=isArr(raw.avoidKeywords)?raw.avoidKeywords:[]
taste.avoidKeywords=[...new Set([...taste.avoidKeywords,...saved.flatMap(splitAvoid)])]
taste.allVeg||=raw.allVeg===true
taste.excludeSeafood||=raw.excludeSeafood===true
taste.avoidSpicy||=raw.avoidSpicy===true}
return{...defaultOptions,...raw,meatRatio,maxComp:5,budgetTier,budget,...taste}}
function asMenuDish(dish){const{title,remark,notes,ingredients,steps,quickPack,backendRecipeId,recipeId}=dish
const photo=dish.photoRef||dish.photo,identity={quickPackSelected:Boolean(dish.quickPack?.selected),...(backendRecipeId?{backendRecipeId}:{}),...(recipeId?{recipeId}:{})}
if(!quickPack?.selected)return{title,...identity,...(photo?{photo}:{}),...(remark?{remark}:{}),notes,ingredients,steps}
const instruction='核对净菜包的配料和有效期，按包装说明烹饪。'
return{title,...identity,...(photo?{photo}:{}),...(remark?{remark}:{}),notes:'1. '+instruction,ingredients:[{name:quickPack.keyword,amount:quickPack.amount,unit:quickPack.unit}],steps:[{text:instruction,phase:'prep'}]}}
function pricePlanWithPacks(day,budget){const costCents=day.dishes.reduce((sum,dish)=>sum+(dish.quickPack?.selected?readCents(dish.quickPack.priceText.slice(1))??dish.costCents:dish.costCents),0)
return{...day,costCents,costText:'¥'+money(costCents),overBudget:Number(budget)>0&&costCents>budget*100}}
function mergeRetainedPlanDays(generatedDays,prevDays,planOptions){if(!isArr(prevDays)||!prevDays.length)return generatedDays
return generatedDays.map(day=>{const prev=prevDays.find(item=>item&&item.id===day.id)
const kept=(prev?.dishes||[]).filter(dish=>(dish?.manual===true||dish?.pinned===true)&&isDishAllowedByOptions(dish,planOptions))
if(!kept.length)return day
const keptTitles=new Set(kept.map(dish=>dish.title)),pinnedKept=kept.filter(dish=>dish.pinned===true&&!dish.manual),manualKept=kept.filter(dish=>dish.manual===true),autoDishes=day.dishes.filter(dish=>!keptTitles.has(dish.title))
return pricePlanWithPacks({...day,dishes:[...pinnedKept,...autoDishes,...manualKept]},planOptions.budget)})}
const retained=(dishes,room)=>dishes.filter(d=>d.pinned===true||(room
?d.authorId!==room.selfId||!d.planned:!d.sample&&!d.planned))
function boundedPlan(body){const tooBig=()=>encodeURIComponent(JSON.stringify(body)).replace(/%../g,'x').length>=60*1024
if(tooBig()){for(const i of body.fridge_items)delete i.remark
for(const list of[body.favorite_recipes,body.recent_titles,body.kept_titles,body.fridge_items]){while(list.length&&tooBig())list.length>>=1}
if(tooBig())throw Error('排菜信息过长')}
return body}
const plannerData={planOptions:defaultOptions,planTasteDraft:null,planBudgetLabel:'不限',budgetChoices:BUDGET_CHOICES,planMeatLabel:'均衡',planTasteLabel:'不限',tasteQuickChips:TASTE_QUICK_CHIPS,meatChoices:MEAT_CHOICES,planDays:[],activePlanDay:null,planMessage:'',planSaving:false,basketScope:'menu'}
function weekDayKeys(page){const today=page.data.todayKey
const base=page.data.weekDates?.length>=5
?page.data.weekDates.slice(0,5).map(d=>d.key)
:currentWeek(today?new Date(today+'T12:00:00'):new Date()).weekDates.slice(0,5).map(d=>d.key)
return base.map(k=>today&&k<today?today:k)}
const plannerControls={refreshPlan(changes={},forceFirst=false,explicitSurveyPrefs=null,options={}){if(this._planTasteTimer){clearTimeout(this._planTasteTimer)
this._planTasteTimer=null}
const effectiveChanges=(this._hasPendingTasteDraft&&!Object.hasOwn(changes,'tasteAvoidText')&&D(this).planTasteDraft!==null&&D(this).planTasteDraft!==undefined)
?{tasteAvoidText:D(this).planTasteDraft,...changes}
:changes
const planOptions=normalizePlanOptions({...D(this).planOptions,...effectiveChanges},Object.hasOwn(effectiveChanges,'tasteAvoidText')),hasChanges=Object.keys(effectiveChanges).length>0
if(hasChanges&&!options?.saved){const surveyPrefs=explicitSurveyPrefs||syncSurveyPrefsFromPlan(planOptions,this.local?.surveyPrefs||{})
if(!this.saveLocal({planOptions,surveyPrefs}))return false}
this._hasPendingTasteDraft=false
const sameIdentity=this._planStorageKey===this.storageKey
this._planStorageKey=this.storageKey
const prevDays=!options?.resetPlan&&sameIdentity&&isArr(D(this).planDays)?D(this).planDays:[],dayDates=planOptions.mode==='weekly'?weekDayKeys(this):null,planDays=planOptions.mode==='weekly'
?mergeRetainedPlanDays(generatePlan({...planOptions,...this.fridgePlanInputs?.(),dayDates,dayFridgeInputs:dayDates.map(d=>this.fridgePlanInputs?.(d)||{})}),prevDays,planOptions)
:[]
const oldId=D(this).activePlanDay?.id,activePlanDay=(!forceFirst&&planDays.find(day=>day.id===oldId))||planDays[0]||null,tasteLabel=planOptions.tasteAvoidText||'不限',surveySync=hasChanges&&D(this).tab!=='survey'?surveyFromLocal(this.local):{}
sd(this,{planOptions,planTasteDraft:null,planBudgetLabel:planOptions.budgetTier||'不限',planMeatLabel:meatLabelForRatio(planOptions.meatRatio),planTasteLabel:tasteLabel,planDays,activePlanDay,swipeOpen:'',planMessage:'',...surveySync})
return true},adjustPlanNumber(event){const{key,delta}=ds(event)
const[minimum,maximum]=limits[key],value=Math.min(maximum,Math.max(minimum,D(this).planOptions[key]+Number(delta)))
this.refreshPlan({[key]:value})},pickBudgetTier(event){const label=ds(event).value
if(!label)return
this.refreshPlan({budgetTier:label,budget:budgetValueForTier(label)})},pickMeat(event){this.refreshPlan({meatRatio:normalizeMeatRatio(ds(event).value)})},editPlanTasteText(event){const value=String(event?.detail?.value??'').slice(0,120)
if(this._planTasteTimer)clearTimeout(this._planTasteTimer)
this._hasPendingTasteDraft=true
sd(this,{planTasteDraft:value,planTasteLabel:value.trim()||'不限'})
const timer=setTimeout(()=>{this._planTasteTimer=null
if(!this.unloaded&&this._hasPendingTasteDraft){this.commitPlanTasteText()}},600)
if(timer&&typeof timer.unref==='function')timer.unref()
this._planTasteTimer=timer},commitPlanTasteText(event){if(this._planTasteTimer){clearTimeout(this._planTasteTimer)
this._planTasteTimer=null}
const hasEventVal=Boolean(event?.detail&&typeof event.detail.value==='string')
if(!hasEventVal&&!this._hasPendingTasteDraft)return
const raw=hasEventVal
?event.detail.value
:(D(this).planTasteDraft!==null&&D(this).planTasteDraft!==undefined
?D(this).planTasteDraft
:(D(this).planOptions?.tasteAvoidText||''))
const nextTrimmed=String(raw||'').trim().slice(0,120),prevTrimmed=String(D(this).planOptions?.tasteAvoidText||'').trim()
if(nextTrimmed===prevTrimmed){this._hasPendingTasteDraft=false
if(D(this).planTasteDraft!==null){sd(this,{planTasteDraft:null,planTasteLabel:prevTrimmed||'不限'})}
return true}
this._hasPendingTasteDraft=true
return this.refreshPlan({tasteAvoidText:nextTrimmed})},appendPlanTasteChip(event){if(this._planTasteTimer){clearTimeout(this._planTasteTimer)
this._planTasteTimer=null}
const chip=ds(event).chip,baseText=(this._hasPendingTasteDraft&&D(this).planTasteDraft!==null&&D(this).planTasteDraft!==undefined)
?D(this).planTasteDraft
:(D(this).planOptions.tasteAvoidText||'')
const nextText=appendChipToTasteText(baseText,chip)
this.refreshPlan({tasteAvoidText:nextText})},pickPlanDay(event){const day=D(this).planDays.find(item=>item.id===ds(event).id)
if(day)sd(this,{activePlanDay:day,swipeOpen:'',planMessage:''})},removePlannedDish(id){const{activePlanDay,planOptions,planDays}=this.data
if(!activePlanDay)return
const day=pricePlanWithPacks({...activePlanDay,dishes:activePlanDay.dishes.filter(dish=>dish.id!==id)},planOptions.budget)
sd(this,{activePlanDay:day,planDays:planDays.map(item=>item.id===day.id?day:item),swipeOpen:''})},addCustomPlanDish(dish){const{activePlanDay,planOptions,planDays}=this.data
if(!activePlanDay)return false
const customDish={...dish,costCents:Number(dish.costCents)||0,priceText:dish.priceText||'¥0.00',category:dish.category||'mixed',categoryLabel:dish.categoryLabel||'自选菜',manual:true},day=pricePlanWithPacks({...activePlanDay,dishes:[...activePlanDay.dishes,customDish]},planOptions.budget)
sd(this,{activePlanDay:day,planDays:planDays.map(item=>item.id===day.id?day:item),swipeOpen:'',planMessage:''})
return true},swapPlannerDish(event){const{planDays,activePlanDay,planOptions}=this.data
const dayDates=weekDayKeys(this),next=swapPlanDish(planDays,activePlanDay.id,ds(event).id,{...planOptions,...this.fridgePlanInputs?.(),dayDates,dayFridgeInputs:dayDates.map(d=>this.fridgePlanInputs?.(d)||{})})
if(next===planDays){sd(this,{planMessage:'当前条件下没有更多合适的同类菜。'})}else{const updated=next.map(day=>pricePlanWithPacks(day,planOptions.budget))
sd(this,{planDays:updated,activePlanDay:updated.find(day=>day.id===activePlanDay.id),swipeOpen:'',planMessage:''})}},toggleQuickPack(event){const{activePlanDay,planOptions}=this.data
const id=ds(event).id
const dishes=activePlanDay.dishes.map(dish=>{if(dish.id!==id||!dish.quickPack)return dish
return{...dish,quickPack:{...dish.quickPack,selected:!dish.quickPack.selected}}})
const day=pricePlanWithPacks({...activePlanDay,dishes},planOptions.budget)
sd(this,{activePlanDay:day,planDays:D(this).planDays.map(item=>item.id===day.id?day:item),planMessage:''})},planNormally(){return this.planForMenu({...this.fridgePlanInputs?.(D(this).menuDate),recipeSource:'hz'})},planFromFridge(){if(D(this).fridgeStatus!=='ready'){const title=D(this).fridgeStatus==='loading'?'正在同步冰箱，请稍候。':'冰箱暂时无法同步，请到冰箱页重试。'
return toast(title)}
const fridge=this.fridgePlanInputs(D(this).menuDate)
if(!fridge.fridgeNames.length){const title=D(this).fridgeItems.length?'请先检查库存，或放入新食材。':'冰箱还没记录食材，先放几样吧。'
return toast(title)}
return this.planForMenu({...fridge,fridgeMenu:true,recipeSource:'all'},'库存里暂时凑不出符合条件的菜。')},cancelPlan(){if(!this.planPending)return
this.planRequestId++
this.planPending=null
if(this.planLoading)wx.hideLoading?.()
this.planLoading=false},async planForMenu(overrides,emptyMessage){if(!this.requireMenuEditor())return
if(this._hasPendingTasteDraft&&!this.commitPlanTasteText())return
const{planSaving,roomBusy,saving,deletingDish}=this.data
if(planSaving||roomBusy||saving||deletingDish)return
const room=this.currentMenuRoom(),targetDate=D(this).menuDate,targetRoomCode=room?.code||'',target=[overrides.fridgeMenu?'fridge':'normal',targetDate,targetRoomCode,D(this).room?.code,D(this).room?.selfId].join('|')
if(this.planPending===target)return
this.cancelPlan()
const resolveFridgeScope=()=>D(this).room?'room':this.usesCloudFridge?.()?'personal_cloud':'local',fridgeScope=resolveFridgeScope(),reqId=(this.planRequestId=(this.planRequestId||0)+1)
this.planPending=target
const signature=()=>JSON.stringify([this.storageKey,D(this).signedIn,D(this).menuDate,this.currentMenuRoom()?.code,D(this).room?.code,D(this).room?.selfId,D(this).room?.revision,this.roomRevision,this.fridgeRevision,resolveFridgeScope(),D(this).planOptions,D(this).planTasteDraft,this.activeMenuDishes().map(d=>[d.id,d.title,d.version,d.pinned]),D(this).fridgeItems?.map(i=>[i.name,i.amount,i.unit,i.storedDate,i.expiryDate,i.status])]),initial=signature(),isCurrent=()=>!this.unloaded&&this.planRequestId===reqId&&initial===signature()&&(!overrides.fridgeMenu||!D(this).fridgeStatus||D(this).fridgeStatus==='ready'),dishes=this.activeMenuDishes(),kept=retained(dishes,room),currentPlanned=dishes.filter(dish=>dish.planned&&dish.pinned!==true).map(dish=>dish.title),recent=isArr(this.recentRecommended)?this.recentRecommended:[]
this.recommendStep=(this.recommendStep||0)+1
const options={...D(this).planOptions,...overrides,mode:'daily',seed:`${Date.now().toString(36)}-${this.recommendStep}`,kept,pinnedTitles:kept.filter(dish=>overrides.fridgeMenu||dish.pinned===true).map(dish=>dish.title),excludedTitles:kept.map(dish=>dish.title),previousTitles:overrides.fridgeMenu?currentPlanned:[...currentPlanned,...recent],recent},planDay=targetDate&&D(this).todayKey&&targetDate>D(this).todayKey?targetDate:D(this).todayKey,eligibleFridge=typeof this.fridgePlanItems==='function'
?this.fridgePlanItems(planDay)
:(D(this).fridgeItems||[]).filter(item=>isEdibleFridgeItem(item,planDay))
const edibleNames=new Set(eligibleFridge.map(i=>i.name))
if(options.fridgeNames)options.fridgeNames=options.fridgeNames.filter(n=>edibleNames.has(n))
if(options.priorityFridgeNames)options.priorityFridgeNames=options.priorityFridgeNames.filter(n=>edibleNames.has(n))
let picked=null
let headline=''
try{if(api.isConfigured()){try{if(typeof wx!=='undefined'&&wx.showLoading){wx.showLoading({title:overrides.fridgeMenu?'AI 盘冰箱中…':'AI 挑菜中…',mask:false})
this.planLoading=true}
const res=await api.photoRequest(api.agentPlan(boundedPlan({mode:overrides.fridgeMenu?'fridge':'normal',room_code:targetRoomCode||undefined,fridge_room_code:fridgeScope==='room'?(D(this).room?.code||undefined):undefined,fridge_scope:fridgeScope,date:targetDate,servings:options.servings,meat_ratio:options.allVeg?0:options.meatRatio,budget:options.budget||undefined,plan_options:{avoidSpicy:options.avoidSpicy,excludeSeafood:options.excludeSeafood,flavors:options.flavors},taste_avoid_text:[options.tasteAvoidText,options.avoidSpicy&&'不辣',options.excludeSeafood&&'不吃海鲜',...(options.flavors||[])].filter(B).join('，').slice(0,300),avoid_keywords:(options.avoidKeywords||[]).slice(0,30),fridge_items:eligibleFridge.slice(0,80).map(i=>{const rc=typeof i.rawCategory==='string'?i.rawCategory.trim():''
const cat=rc&&!/^(?:其他|其他食材|待分类|食材)$/.test(rc)?rc:pickStrongCat('',i.category)
return{name:i.name,amount:i.amount??null,unit:i.unit||'',storedDate:i.storedDate||'',expiryDate:i.expiryDate||'',remark:i.remark||'',...(i.expirySource?{expirySource:i.expirySource}:{}),...(cat?{category:cat}:{})}}),favorite_recipes:(D(this).recipeLibrary||[]).map(r=>r.title).filter(B).slice(0,120),kept_titles:(options.excludedTitles||[]).slice(0,50),recent_titles:(options.previousTitles||[]).slice(0,60)})),16000)
if(!isCurrent())return
if(res?.engine==='openai_agent'&&isArr(res.dishes)&&res.dishes.length){picked=res.dishes.filter(d=>isDishAllowedByOptions(d,options))
headline=picked.length&&res.headline||''}}catch(_){}finally{if(this.planRequestId===reqId&&this.planLoading){wx.hideLoading?.()
this.planLoading=false}}}
if(!isCurrent())return
if(!picked?.length)picked=generatePlan(options)[0]?.dishes
const saved=await this.applyMenuPlan(picked,emptyMessage,headline)
if(saved){this.recentRecommended=[...recent,...picked.map(d=>d.title)].slice(-30)}
return saved}finally{if(this.planRequestId===reqId){this.planPending=null
this.finishView?.()}}},usePlanDay(){if(this._hasPendingTasteDraft&&!this.commitPlanTasteText())return
return this.applyMenuPlan(D(this).activePlanDay?.dishes)},async applyMenuPlan(choices,emptyMessage='没有符合当前设置的菜品。',successTitle='菜单已更新'){const pending=this.ownedRoomPending?.()
if(pending){toast(pending);return}
if(!this.requireMenuEditor())return
const{tab,planSaving,roomBusy,saving,deletingDish}=this.data
if(planSaving||roomBusy||saving||deletingDish)return
const room=this.currentMenuRoom(),kept=retained(this.activeMenuDishes(),room),planned=newDishes(kept,choices||[]).map(dish=>({...asMenuDish(dish),id:'planned-'+Date.now().toString(36)+'-'+Math.random().toString(36).slice(2,9),planned:true}))
if(!planned.length){toast(emptyMessage)
return
}
sd(this,{planSaving:true,...(room?{roomBusy:true}:{})})
try{if(room){if(await this.mutateRoom(()=>rooms.applyPlan({code:room.code,date:D(this).menuDate,dishes:planned,expectedRevision:room.revision??this.roomRevision}))===false)return
}else if(!this.saveDayMenu([...kept,...planned]))return
const week=D(this).basketScope==='week'
sd(this,{basketScope:'menu',planMessage:'',swipeOpen:''})
if(!room)this.applyDishes(this.activeMenuDishes())
else if(week)this.syncShoppingView?.()
if(tab!=='menu'&&D(this).tab===tab){this.switchTab({currentTarget:{dataset:{tab:'menu'}}})}
const toastTitle=successTitle||'菜单已更新'
toast(toastTitle,toastTitle.length>7?'none':'success')
return true}catch(error){toast(error.message||'本次排菜未保存，请重试。')}finally{sd(this,{planSaving:false,...(room?{roomBusy:false}:{})})
this.finishView?.()}},refreshWeekDishDates(list){if(!isArr(list)||!list.length)return list
const days=weekDayKeys(this)
return list.map(dish=>{const idx=Number.isInteger(dish?.recipeDay)&&dish.recipeDay>=1?dish.recipeDay-1:-1
const cur=idx>=0?days[idx]:'',planDate=cur&&(!dish.planDate||dish.planDate<cur)?cur:(dish.planDate||cur||D(this).todayKey||'')
return planDate&&planDate!==dish.planDate?{...dish,planDate}:dish})},useWeekBasket(){if(this._hasPendingTasteDraft&&!this.commitPlanTasteText())return
const days=weekDayKeys(this)
this.weekDishes=D(this).planDays.flatMap((day,index)=>{const idNum=Number(String(day.id||'').match(/(\d+)$/)?.[1])
const fallbackIdx=Number.isInteger(idNum)&&idNum>=1?idNum-1:index
return day.dishes.map(dish=>{const dayIdx=Number.isInteger(dish.recipeDay)&&dish.recipeDay>=1?dish.recipeDay-1:fallbackIdx
const rawDate=dish.planDate||day.date||'',curDate=days[dayIdx]||'',planDate=curDate&&(!rawDate||rawDate<curDate)?curDate:(rawDate||D(this).todayKey||'')
return{...asMenuDish(dish),recipeDay:dish.recipeDay??fallbackIdx+1,...(planDate?{planDate}:{})}})})
const patch={basketScope:'week',tab:'compare'}
if(this.syncShoppingView){Object.assign(this.data,patch)
this.syncShoppingView(this.activeMenuDishes(),patch)}else{sd(this,patch)
this.applyDishes(this.activeMenuDishes())}
wx.pageScrollTo({scrollTop:0,duration:0})
if(D(this).fridgeStatus!=='ready'||Date.now()-(this.fridgeSyncedAt||0)>=3500){this.refreshFridge?.()}
this.loadShoppingOffers()},useMenuBasket(){if(D(this).basketScope==='menu')return
const patch={basketScope:'menu'}
if(this.syncShoppingView){Object.assign(this.data,patch)
this.syncShoppingView(this.activeMenuDishes(),patch)}else{sd(this,patch)
this.applyDishes(this.activeMenuDishes())}}}
module.exports={plannerData,plannerControls}
