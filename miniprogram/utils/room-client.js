const api=require('./backend-client'),config=require('../config'),{isMediaRef,isDefaultIconRef}=require('./media-sync'),{cnTodayIso,mergeFridgeSafety,SPOILED_RE,isStickyRem,hasStaleOrFailedRem,HOUSEHOLD_CHEM_RE,HYDRATED_RE,pickStrongCat,catConflict,keepSpoiledRemark,keepMergedStoredDate,isRestockRem,isPerish,isHydratedStale,scrubRem}=require('./agent-delta'),DEMO_INVITE='TABLE628',READ_ONLY='你当前仅有查看权限，无法修改共享菜单。',HH='生活用品',REV='review',UNAVAIL='ROOM_UNAVAILABLE'
function confirmedMainRoom(list,accountCode){const mains=list.filter(menu=>menu?.code&&menu.owned===true&&menu.accountMenu===true&&menu.independent===false)
return mains.find(menu=>menu.code===accountCode)||mains[0]}
function menuCatalog(list,personalName,accountCode){const savedRooms=[...new Map(list.filter(menu=>menu?.code).map(menu=>[menu.code,menu])).values()]
const legacy=savedRooms.filter(menu=>menu.owned===true&&personalName&&menu.name===personalName&&!menu.independent&&menu.accountMenu!==false&&(menu.accountMenu==null||menu.independent==null)),mainRoom=confirmedMainRoom(savedRooms,accountCode)||(legacy.length===1?legacy[0]:null),extraRooms=savedRooms.filter(menu=>menu!==mainRoom)
return{savedRooms,mainRoom,extraRooms,menuCount:1+extraRooms.length}}
function makeRoomError(code,message){const error=new Error(message)
error.code=code
return error}
const invalid=message=>makeRoomError('INVALID_INPUT',message),forbidden=message=>makeRoomError('ROOM_FORBIDDEN',message)
function replaceFridgeItem(items,update){const original=update?.originalName?.trim?.()
const item=update?.item||{},{amount=null,unit='',storedDate,remark}=item,name=item.name?.trim?.()
if(!original||!name||name.length>36||!/^\d{4}-\d{2}-\d{2}$/.test(storedDate))throw invalid('请填写有效的食材和放入日期。')
const previous=items.find(item=>item.name===original)
if(!previous)throw makeRoomError('FRIDGE_ITEM_MISSING','这项食材已被移除。')
if(name!==original&&items.some(item=>item.name===name))throw makeRoomError('FRIDGE_ITEM_EXISTS','冰箱里已有同名食材，请更换名称。')
const todayIso=cnTodayIso(),isScanU=item.fromScan===true||update?.fromScan===true,itemEff=isScanU&&item.fromScan!==true?{...item,fromScan:true}:item,ack=!isScanU&&(itemEff.status==='ok'||itemEff.status==='verified'||itemEff.status===''),prevRemark=typeof previous.remark==='string'?previous.remark.trim():'',newRem=typeof remark==='string'?remark.trim().slice(0,200):'',oldSpoiled=Boolean(prevRemark&&SPOILED_RE.test(prevRemark,todayIso)),oldSticky=Boolean(prevRemark&&isStickyRem(prevRemark,todayIso)),restockU=!isScanU&&(itemEff.freshBatch===true||isRestockRem(newRem,storedDate||todayIso))
let note=newRem
if(oldSticky&&!ack&&(oldSpoiled||!restockU)&&!newRem.includes(prevRemark)){if(!(oldSpoiled&&SPOILED_RE.test(newRem,todayIso)))note=(newRem?(!oldSpoiled&&(SPOILED_RE.test(newRem,todayIso)||isHydratedStale(name,newRem,storedDate,todayIso))?`${newRem}；${prevRemark}`:`${prevRemark}；${newRem}`):prevRemark).slice(0,200)}
const photo=itemEff.photo??(previous.photoRef||previous.photo),category=HOUSEHOLD_CHEM_RE.test(name)?HH:(itemEff.category||previous.category||''),safety=mergeFridgeSafety(previous,itemEff,!isScanU)
if(HOUSEHOLD_CHEM_RE.test(name))safety.kind=safety.category=HH
const decOrScan=isScanU||(previous.amount!=null&&amount!=null&&amount<previous.amount)||hasStaleOrFailedRem(newRem,storedDate||todayIso),keptDate=previous.storedDate&&storedDate&&previous.storedDate<storedDate&&!ack&&(isScanU||itemEff.freshBatch!==true)&&(safety.expirySource==='calculated'||isHydratedStale(previous.name||name,note||prevRemark,previous.storedDate,todayIso)||(!restockU&&(HYDRATED_RE.test(previous.name||name)||HYDRATED_RE.test(note||prevRemark)))||(!restockU&&(Boolean(note)||decOrScan)&&isPerish(name,category,previous.category,note||prevRemark)))?previous.storedDate:storedDate,revFlag=(oldSpoiled&&!ack&&!SPOILED_RE.test(note,todayIso))||(SPOILED_RE.test(original,todayIso)&&!ack)||(safety.expiryDate&&safety.expiryDate<todayIso)||SPOILED_RE.test(note,todayIso)||SPOILED_RE.test(newRem,todayIso)||SPOILED_RE.test(name,todayIso)||isHydratedStale(name,note,keptDate,todayIso)||isHydratedStale(name,newRem,keptDate,todayIso),cleanNote=scrubRem(note,revFlag||safety.status===REV,todayIso),next={name,amount,unit,storedDate:keptDate,...(category?{category}:{}),...safety,...(revFlag?{status:REV}:{}),...(photo?{photo}:{})}
if(cleanNote)next.remark=cleanNote
return items.map(item=>item.name===original?next:item)}
function applyFridgeChange(items,{added,removed,updated,fromScan}){if([added,removed,updated].filter(value=>value!==undefined).length!==1||!(Array.isArray(added)&&added.length||removed||updated)){throw invalid('请选择放入、修改或移除食材。')}
if(updated)return replaceFridgeItem(items,fromScan===true?{...updated,fromScan:true}:updated)
const byName=new Map(items.map(item=>[item.name,item]))
for(const rawItem of added||[]){const item=fromScan===true&&rawItem?.fromScan!==true?{...rawItem,fromScan:true}:rawItem
const known=byName.get(item.name),{status,rawStatus,freshness,expiryDate,expiry_date,productionDate,production_date,expirySource,expiry_source,fromScan:_fs,freshBatch:_fb,...stored}=item.amount==null&&known?.amount?known:item,todayIso=cnTodayIso(),refDay=item.storedDate&&item.storedDate>todayIso?item.storedDate:todayIso,restockFlag=item.fromScan!==true&&(item.freshBatch===true||isRestockRem(item.remark,refDay)),remark=keepSpoiledRemark(known?.remark,item.remark,item.status,refDay,restockFlag,item.fromScan===true),photo=item.photo||known?.photo,safety=mergeFridgeSafety(known,item)
if(HOUSEHOLD_CHEM_RE.test(String(item.name||'')))safety.kind=safety.category=HH
if(catConflict(known?.category,item.category,item.status,item.fromScan===true)||(safety.expiryDate&&safety.expiryDate<todayIso)||SPOILED_RE.test(remark,todayIso)||SPOILED_RE.test(String(item.name||''),todayIso))safety.status=REV
const category=safety.category||pickStrongCat(known?.category,item.category)||item.category||known?.category,storedDate=keepMergedStoredDate(known,item,safety,category,item.storedDate,remark)
if(isHydratedStale(item.name,remark,storedDate,todayIso)||isHydratedStale(item.name,item.remark,storedDate,todayIso)||SPOILED_RE.test(item.remark,todayIso))safety.status=REV
const cleanRemark=scrubRem(remark,safety.status===REV,todayIso)
byName.set(item.name,{...stored,...(category?{category}:{}),...safety,storedDate,...(cleanRemark?{remark:cleanRemark}:{}),...(photo?{photo}:{})})}
if(removed)byName.delete(removed)
if(byName.size>80)throw makeRoomError('FRIDGE_FULL','冰箱最多记录 80 种食材，移除一项后再添加。')
return[...byName.values()]}
function extractInviteCode(raw){const text=String(raw||'').trim()
if(!text)return''
const upper=text.toUpperCase(),explicit=upper.match(/(?:[?&]CODE=|邀请码[：:\s]*)([A-HJ-NP-Z2-9]{8})(?![A-Z0-9])/)
if(explicit)return explicit[1]
const exact=upper.match(/(?:^|[^A-Z0-9])([A-HJ-NP-Z2-9]{8})(?![A-Z0-9])/)
if(exact)return exact[1]
const compact=upper.replace(/[\s-]/g,'')
return/^[A-HJ-NP-Z2-9]{1,8}$/.test(compact)?compact:''}
function isCloudEnabled(){if(typeof wx==='undefined'||!wx.cloud)return false
try{if(typeof getApp==='function')return getApp()?.globalData?.cloudReady===true}catch(_){}
return Boolean(config.cloudEnvId)}
const isRemoteEnabled=()=>isCloudEnabled()||api.isConfigured()
function sharedPhoto({photoRef,photo}){for(const value of[photoRef,photo]){if(isMediaRef(value))return value
if(typeof value==='string'&&value.length<=4096&&/^(?:cloud:\/\/|\/assets\/|https:\/\/[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}(?::\d+)?\/)[^\s\\]+$/.test(value))return value}
if(photo==='')return''}
const fields=(item,keys)=>Object.fromEntries(keys.split(' ').filter(key=>['string','number','boolean'].includes(typeof item[key])).map(key=>[key,item[key]])),ingredient=item=>({...fields(item,'name amount unit'),...(item.amount===null?{amount:null}:{})})
function sharedDish(dish){const photo=sharedPhoto(dish)
return{...fields(dish,'id title notes remark backendRecipeId pinned planned version'),...(photo!==undefined?{photo}:{}),ingredients:(dish.ingredients||[]).map(ingredient),...(dish.steps?{steps:dish.steps.map(step=>fields(typeof step==='string'?{text:step}:step,'text phase minutes timer'))}:{})}}
function fridgeEntry(item,allowNull=true){const photo=sharedPhoto(item)
const status=item.rawStatus==null?item.status:item.rawStatus||undefined,keepNull=allowNull&&item.fromScan!==true
return{...ingredient(item),...fields(item,'storedDate expiryDate productionDate expirySource remark kind category'),...(item.fromScan===true?{fromScan:true}:{}),...(item.freshBatch===true?{freshBatch:true}:{}),...(typeof status==='string'?{status}:{}),...(keepNull&&item.expiryDate===null?{expiryDate:null}:{}),...(keepNull&&item.productionDate===null?{productionDate:null}:{}),...(photo!==undefined&&!isDefaultIconRef(photo)?{photo}:{})}}
const editFields=({photoRef,...changes})=>changes
function roomPayload(action,data){const payload=action==='create'||action==='createMenu'
?fields(data,'hostName name fridgeName recipesName accountMenu'):{...data}
if(data.recipes)payload.recipes=data.recipes.map(sharedDish)
if(data.dayMenus)payload.dayMenus=Object.fromEntries(Object.entries(data.dayMenus).map(([date,list])=>[date,list.map(sharedDish)]))
if(data.dish)payload.dish=sharedDish(action.startsWith('update')?editFields(data.dish):data.dish)
if(data.dishes&&!data.accountMenu)payload.dishes=data.dishes.map(sharedDish)
if(data.code)delete payload.seed
else if(data.seed)payload.seed=data.seed.map(i=>fridgeEntry(i,data.fromScan!==true))
if(data.added)payload.added=data.added.map(i=>fridgeEntry(i,data.fromScan!==true))
if(data.updated)payload.updated={originalName:data.updated.originalName,item:fridgeEntry(editFields(data.updated.item),true)}
return payload}
let localRoom
function loadLocalRoom(){if(!localRoom){localRoom=new Promise((resolve,fail)=>{const cb=mod=>typeof mod?.callLocalRoom==='function'?resolve(mod.callLocalRoom):fail(new Error('本地菜单加载失败'))
const sync=require('../agent/local-room.js',cb,fail)
if(sync?.callLocalRoom)cb(sync)}).catch(error=>{localRoom=null
throw error||makeRoomError(UNAVAIL,'本地菜单加载失败')})}
return localRoom}
async function callRoom(action,data){const cloud=isCloudEnabled()
if(!cloud&&!api.isConfigured()){if(config.cloudContainer?.service||config.cloudEnvId||config.apiBaseUrl){throw makeRoomError(UNAVAIL,'无法连接共享服务，请检查微信版本和网络。')}
const callLocalRoom=await loadLocalRoom()
return callLocalRoom(action,data,{applyFridgeChange,extractInviteCode,makeRoomError,invalid,forbidden,DEMO_INVITE,READ_ONLY})}
const payload={...roomPayload(action,data),action}
let result
if(cloud){try{const response=await wx.cloud.callFunction({name:'menuRoom',data:payload})
result=response?.result}catch(_){throw makeRoomError(UNAVAIL,'暂时无法连接共享菜单，请稍后重试。')}}else{try{result=await api.collabRoom(payload)}catch(error){throw makeRoomError(UNAVAIL,error?.message||'暂时无法连接共享菜单，请稍后重试。')}}
if(!result||!('room'in result)||result.error){throw makeRoomError(result?.code||UNAVAIL,result?.error||'无法读取共享菜单。')}
return result.room}
const op=a=>d=>callRoom(a,d)
module.exports={DEMO_INVITE,READ_ONLY,applyFridgeChange,extractInviteCode,isCloudEnabled,isRemoteEnabled,confirmedMainRoom,menuCatalog,sharedDish,createRoom:op('create'),createMenu:async data=>({...await callRoom('createMenu',data),independent:true}),listMenus:()=>callRoom('listMenus',{}),renameMenu:op('renameMenu'),setMemberPermission:op('setMemberPermission'),deleteMenu:code=>callRoom('deleteMenu',{code}),previewRoom:op('preview'),joinRoom:op('join'),getOwnedMenu:()=>callRoom('getOwnedMenu',{}),deleteAccount:()=>callRoom('deleteAccount',{}),getRoom:(code,extra)=>callRoom('get',typeof code==='object'&&code
?{distinguishDeleted:true,...code}:{code,distinguishDeleted:true,...extra}),getFridge:op('getFridge'),changeFridge:op('changeFridge'),addDish:op('add'),updateDish:op('update'),addRecipe:op('addRecipe'),updateRecipe:op('updateRecipe'),removeRecipe:op('removeRecipe'),setPinned:op('setPinned'),applyPlan:op('applyPlan'),removeDish:op('remove')}
