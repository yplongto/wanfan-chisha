const CD=p=>p.captureDraft,DT=p=>p.data.editorTarget,D=p=>p.data,S=String,B=Boolean,isArr=Array.isArray,isInt=Number.isInteger,clk=()=>Date.now(),sd=(p,d,c)=>c?p.setData(d,c):p.setData(d),REV='review'
const{normalizeIngredients:normIng}=require('./ingredients'),{readFridgeText,isValidIsoDate}=require('./fridge'),{recordDraftAnalysis,syncTypedTokens,mergeFridgeSafety}=require('./agent-delta'),api=require('./backend-client'),media=require('./media-sync'),review=require('./photo-review'),rooms=require('./room-client'),HOUSE='生活用品',FOOD='食物',captureModeData={deepAnalyzing:false,detectedTags:[],itemCutting:false,tablePhoto:false,focusBox:null,focusMode:'normal',cropping:false,cropped:false,framePhoto:false,photoEncoding:false,showFrameSource:false,cloudPhoto:false,captureTime:0,cameraGen:0,supplementing:false,localPhoto:false,hasOriginal:false,localSticker:'',photoTiming:'',photoTip:'',photoBreakdown:'',fridgeAlternatives:[],manualFoods:['鸡蛋','番茄','土豆','红薯','青菜']}
function photoDuration(started){const ms=clk()-started
return ms<100?Math.max(0,ms)+' 毫秒':(ms/1000).toFixed(1)+' 秒'}
function candidates(items,rawByName){const rows=new Map()
for(const raw of isArr(items)?items.slice(0,40):[]){const[item]=normIng([typeof raw==='string'?{name:raw}:raw])
if(!item||raw.kind==='宠物')continue
if(raw.kind===HOUSE)item.name=item.name.replace(/^疑似/,'')||item.name
const previous=rows.get(item.name),household=raw.kind===HOUSE||raw.category===HOUSE||previous?.category===HOUSE,category=household?HOUSE:review.category(item.name,raw.category||raw.kind)
if(!previous||item.amount){rows.set(item.name,{...item,category,rowId:rows.size+'-'+item.name})
rawByName?.set(item.name,raw)}else if(household)previous.category=category
if(raw.status===REV||raw.rawStatus===REV||previous?.status===REV)rows.get(item.name).status=REV}
return[...rows.values()]}
function rememberHousehold(draft,result,page){const rows=[result?.ingredients,result?.items].flatMap(items=>isArr(items)?items.slice(0,40):[])
if(result?.subject)rows.push(result.subject)
for(const raw of rows){if(raw?.kind!==HOUSE&&raw?.category!==HOUSE)continue
const[item]=normIng([raw])
if(!item)continue
const name=item.name.replace(/^疑似/,'')||item.name
if(!draft.household)draft.household=new Set()
draft.household.add(name)
if(page){if(!page.householdNames)page.householdNames=new Set()
page.householdNames.add(name)}}}
function retainedHousehold(draft,{fridgeText,fridgeCandidates}){const kept=new Set()
for(const row of[...fridgeCandidates,...readFridgeText(fridgeText)]){const[item]=normIng([row])
if(item&&(draft?.household?.has(item.name)||row.kind===HOUSE||row.category===HOUSE)){kept.add(item.name)}}
return kept}
async function analyze(ref,mode,text,sourceToken,mediaId){if(!media.isUserMediaRef(ref))return null
const media_id=mediaId||ref.slice('collab-media://'.length)
return api.photoRequest(api.analyzeCollabPhoto({media_id,mode,text,...(sourceToken?{source_token:sourceToken,refine_cutout:true}:{})}),sourceToken?22000:undefined)}
function recipeText(draft){return[draft.title,draft.notes].filter(B).join('\n').trim().slice(0,500)}
function recipeName(value){const name=typeof value==='string'&&value.trim()
return name&&name.length<=40&&!/^(?:未知|不确定|无法识别|食物|菜品|其他)$/.test(name)?name:''}
const petName=/^(?:猫|狗|猫咪|小猫|小狗|宠物)$/
function foodName(name){return name&&!petName.test(name)&&review.category(name)!==HOUSE}
function dishAlternative(name){return foodName(name)||(/.+[盒锅盘]$/.test(name)&&!/(?:保鲜盒|餐盒|饭盒|炒锅|平底锅|炖锅|蒸锅|汤锅|奶锅|电锅|高压锅|空气炸锅|托盘|果盘|水果盘|餐盘|菜盘|茶盘|烤盘|键盘)$/.test(name))}
function recipeSubject(raw,local=false){const other=!local&&raw?.kind==='其他'
const name=recipeName(raw?.name)||(other?'其他':'')
if(!name||(!other&&![FOOD,HOUSE,'宠物'].includes(raw.kind)))return null
if(!(local&&!raw.source)&&!['dish','semantic','package','openai_vision'].includes(raw.source))return null
if(raw.kind===FOOD&&raw.source!=='dish'&&!dishAlternative(name))return null
const subject={name,kind:raw.kind,source:raw.source||'semantic',tentative:raw.tentative===true}
if(typeof raw.tip==='string'&&raw.tip.trim())subject.tip=raw.tip.trim().slice(0,60)
if(raw.kind===FOOD){if(isArr(raw.items))subject.items=raw.items.slice(0,40).map(recipeName).filter(foodName)
if(isArr(raw.alternatives))subject.alternatives=[...new Set(raw.alternatives.slice(0,10).map(recipeName))].filter(other=>other!==name&&dishAlternative(other))
if(typeof raw.flavor==='string'&&raw.flavor.trim())subject.flavor=raw.flavor.trim().slice(0,16)
const mins=raw.cook_time_min??raw.cookTimeMin
if(isInt(mins)&&mins>=1&&mins<=240)subject.cookTimeMin=mins
if(isArr(raw.steps)){const steps=raw.steps.slice(0,5).map(s=>typeof s==='string'?s.trim().slice(0,64):'').filter(B)
if(steps.length)subject.steps=steps}}
return subject}
function recipeRows(result,draft){const itemsAreDishes=isArr(result?.items)&&result.items.some(row=>isArr(row?.ingredients)||isArr(row?.box))
const rows=isArr(result?.ingredients)?result.ingredients:(itemsAreDishes?[]:result?.items)
if(!isArr(rows)||result.engine==='fallback')return[]
return candidates(rows.slice(0,40).filter(row=>{if(!foodName(recipeName(typeof row==='string'?row:row?.name)))return false
if([HOUSE,'宠物'].includes(row.kind)||[HOUSE,'宠物'].includes(row.category))return false
if(row.confidence===1&&row.name===draft.title?.trim())return false
return result.engine!=='mobileclip'||row.confidence==null||row.confidence>=.20}))}
const seasonings=new Set('生抽 老抽 酱油 盐 油 食用油 葱 小葱 大葱 姜 生姜 蒜 大蒜 料酒 糖 白糖 淀粉 玉米淀粉 蚝油 醋 米醋 陈醋 白醋 清水 水'.split(' '))
function mainIngredients(names){return new Set(normIng((names||[]).map(name=>({name}))).map(row=>row.name).filter(name=>!seasonings.has(name)))}
function loadNosh(draft){if(!draft.tools)draft.tools=api.photoRequest(new Promise((resolve,reject)=>{const mod=require('../dishmodel/nosh-capture.js',resolve,reject)
if(mod?.applyAnalysis)resolve(mod)}),4000).then(mod=>draft.nosh=mod,()=>{draft.tools=null;return null})
return draft.tools}
function needsSharedEditCheck(page){const room=page.data.room
return B(room&&page.data.editorTarget!=='planner'&&!page.isTerminalRoomError?.(page.data.roomOffline)&&rooms.isRemoteEnabled()&&(room.owned===false||(room.memberCount??room.members?.length??1)>1))}
async function verifySharedEdit(page,current){const room=page.data.room
if(!needsSharedEditCheck(page))return true
const code=room.code,version=page.roomVersion,sameRoom=()=>page.data.room?.code===code&&page.roomVersion===version
try{const next=await rooms.getRoom(code,{knownRevision:room.revision,...(isInt(room.memberCount)?{knownMemberCount:room.memberCount}:{}),...(typeof room.canEdit==='boolean'?{knownCanEdit:room.canEdit}:{})})
if(!sameRoom())return false
if(next&&next.unchanged!==true){const ownerId=next.ownerId||next.members?.[0]?.id
const self=next.members?.find(member=>member.id===next.selfId),canEdit=B(next.owned!==false&&ownerId&&ownerId===next.selfId)||(next.canEdit!==false&&self?.canEdit!==false)
if(!canEdit||next.selfId!==room.selfId){page.applyRoom?.(next)
return false}}
return current()&&sameRoom()}catch(error){if(page.isTerminalRoomError?.(error?.code)){if(sameRoom())page.roomFailure?.(code,error)
return false}
if(sameRoom()&&current())page.setData({photoTiming:'权限校验暂时失败，请重试。'})
return false}}
const captureModeControls={loadNosh(draft){return loadNosh(draft)},needsSharedEditCheck(){return needsSharedEditCheck(this)},verifySharedEdit(current){return verifySharedEdit(this,current)},showOriginal(){const draft=CD(this)
if(D(this).photoEncoding)return
const path=draft?.path||draft?.saved
if(draft&&(draft.frame||draft.objects||D(this).showFrameSource)){const fridge=DT(this)==='fridge'
const photoKey=fridge?'fridgePhoto':'photo'
if(D(this).localSticker||(D(this).showFrameSource&&draft.png)){const show=!D(this).showFrameSource
if(show)draft.png=D(this).localSticker
sd(this,{showFrameSource:show,localSticker:show?'':draft.png})}else if((D(this).cloudPhoto||draft.objects)&&path){const show=!D(this).showFrameSource
if(show)draft.cloudPath=this.data[photoKey]
sd(this,{showFrameSource:show,[photoKey]:show?path:(draft.cloudPath||path)})}
return}
if(path)wx.previewImage({urls:[path]})},cutoutCapture(photo){const draft=CD(this)
if(!draft||draft.nameOnly)return Promise.resolve('')
if(draft.upload)return draft.upload
const fridge=DT(this)==='fridge',scope=this.fridgeScope,roomVersion=this.roomVersion,roomCode=D(this).room?.code||'',planner=DT(this)==='planner'
const current=draft.current=()=>CD(this)===draft&&(fridge
?(this.fridgeScope===scope&&!this.isTerminalRoomError?.(D(this).roomOffline)&&(!D(this).room||D(this).room.canEdit!==false))
:(planner||(!this.isTerminalRoomError?.(D(this).roomOffline)&&this.roomVersion===roomVersion&&(D(this).room?.code||'')===roomCode&&(!D(this).room||D(this).room.canEdit))))
const scan=fridge?draft.fridgeScan:draft.recipeScan,newPhoto=!(fridge?D(this).editingFridgeName:D(this).editingDishId),text=scan?.text??(fridge?D(this).fridgeText.trim():''),key=fridge?'fridgePhoto':'photo',display=draft.displaySeq=(draft.displaySeq||0)+1,seq=draft.analysisSeq=(draft.analysisSeq||0)+1,active=()=>current()&&seq===draft.analysisSeq
const paint=draft.paint=fn=>{if(!active())return
if(draft.table)(draft.afterArea||=[]).push(()=>paint(fn))
else fn()}
const remember=analysis=>{if(!active())return
if(fridge)rememberHousehold(draft,analysis,this)
if(!newPhoto)return
draft.analysis=analysis
if(fridge)recordDraftAnalysis(draft,analysis)
if(fridge)draft.safetyText=text
else draft.analysisText=text}
const onUploaded=({ref,mediaId,sourceToken,sourceExpiresAt,cutout})=>{if(!active()||!media.isUserMediaRef(ref))return
Object.assign(draft,{ref,baseRef:ref,mediaId:mediaId||ref.slice(15),sourceToken,sourceExpiresAt})
if(typeof cutout==='boolean')draft.cutout=cutout
paint(()=>sd(this,{[key+'Ref']:ref}))
media.resolveMediaRef(ref).then(path=>paint(()=>{if(!path||display!==draft.displaySeq||draft.saveFrozen||D(this).saving)return
if(draft.cutout!==true&&(D(this).localSticker||draft.png))return
draft.cloudPath=draft.baseCloudPath=path
draft.baseCutout=!!draft.cutout
if(D(this).localSticker&&!draft.localPng)draft.localPng=D(this).localSticker
draft.png=''
sd(this,{localSticker:'',cloudPhoto:!!draft.cutout,...(!D(this).showFrameSource?{[key]:path}:{})})})).catch(()=>{})
if(!newPhoto||(!sourceToken&&(!mediaId||draft.analysis))||draft.saveFrozen||D(this).saving)return
const mode=fridge?'fridge':'recipe'
paint(()=>sd(this,{deepAnalyzing:true}))
const runAnalyze=()=>analyze(ref,mode,text,sourceToken,draft.mediaId),request=needsSharedEditCheck(this)
?verifySharedEdit(this,active).then(ok=>ok&&active()?runAnalyze():null)
:runAnalyze()
const tools=loadNosh(draft)
const deep=draft.deep=request.then(async result=>{if(!active()||!result)return
remember(result)
const mod=await tools
if(!mod||!active())return result
paint(()=>{draft.detected=mod.applyAnalysis(this,draft,result)})
return result}).catch(()=>{if(active()&&fridge)draft.safetyState='failed'
return null}).finally(()=>{if(draft.analyze===deep)draft.analyze=null
paint(()=>sd(this,{deepAnalyzing:false}))})
if(fridge)draft.analyze=deep}
const options={removeBg:true,current,dishCover:!fridge,onUploaded,...(newPhoto?{photoFlow:2}:{}),onAnalysis:remember,onCutout:cutout=>{if(current())draft.cutout=cutout}}
draft.uploadError=null
const startUpload=()=>media.preparePhotoForSync(photo,true,options),needsCheck=needsSharedEditCheck(this)
draft.upload=(needsCheck
?verifySharedEdit(this,current).then(allowed=>allowed&&current()?startUpload():'')
:startUpload()).then(ref=>{if(!current())return''
if(!media.isUserMediaRef(ref))throw new Error('照片上传失败，请重试。')
draft.failed=false
if(!draft.ref)onUploaded({ref})
return draft.ref}).catch(error=>{if(!current())return''
draft.upload=null
draft.failed=true
draft.uploadError=error
throw error})
return draft.upload},ensureFridgeSafetyAnalysis(draft,scope,text='',ref=draft?.ref){const cleanText=S(text||'').trim()
if(!draft||!ref)return null
if(draft.analysis&&draft.safetyState!=='failed'&&(!cleanText||draft.safetyText===cleanText))return null
if(draft.analyze)return draft.analyze
const active=()=>draft===CD(this)&&scope===this.fridgeScope&&!this.isTerminalRoomError?.(D(this).roomOffline)&&(!D(this).room||D(this).room.canEdit!==false)
draft.safetyState='pending'
const run=()=>analyze(ref,'fridge',cleanText),req=needsSharedEditCheck(this)
?verifySharedEdit(this,active).then(ok=>ok&&active()?run():(active()?Promise.reject(new Error('PERMISSION_CHECK_FAILED')):null))
:run()
const pending=draft.analyze=req.then(analysis=>{if(active()&&analysis){rememberHousehold(draft,analysis,this)
draft.analysis=analysis
recordDraftAnalysis(draft,analysis)
draft.safetyText=cleanText
draft.safetyState='ok'}
return analysis}).catch(error=>{if(active())draft.safetyState='failed'
throw error}).finally(()=>{if(draft.analyze===pending)draft.analyze=null})
pending.catch(()=>{})
return pending},keepFridgeEdits(opts={}){const isEv=B(opts?.type||opts?.currentTarget||opts?.detail)
const manual=isEv?true:(opts.manual??true),edited=isEv?false:(opts.edited??manual),draft=CD(this)
if(manual&&draft&&DT(this)==='fridge'){draft.manual=true
if(edited)draft.edited=true
if(draft.photoEncoding)sd(this,{photoTiming:''})}
if(!draft?.fridgeScan){if(DT(this)==='fridge'&&this.photoScan)this.photoScan.manual=true
return}
const{localTiming}=draft.fridgeScan
draft.fridgeScan=null
this.stopPhotoScan()
sd(this,{processingPhoto:false,photoTiming:localTiming||''})},async processFridgeCapture(photo,{precomputedLocal=false}={}){const draft=CD(this)
const scope=this.fridgeScope,preRows=precomputedLocal?D(this).fridgeCandidates||[]:[],scan=draft.fridgeScan={started:draft.started??clk(),text:D(this).fridgeText.trim(),localSuggestion:precomputedLocal?D(this).subject:null,...(precomputedLocal&&preRows.length===1?{localChoice:preRows[0],localTiming:'本机快识 · '+photoDuration(draft.started??clk()),confirmed:draft.precomputedSource==='confirmed'}:{})},current=()=>draft===CD(this)&&scope===this.fridgeScope&&draft.fridgeScan===scan
if(!precomputedLocal){sd(this,{processingPhoto:true,photoTiming:'正在识别物品，云端同步抠图，可先手动填写'})}
const upload=this.cutoutCapture(photo),local=precomputedLocal?null:Promise.resolve(this.scanLocalPhoto(photo,scan)).then(()=>{if(current()&&D(this).localPhoto&&D(this).subject?.name){scan.localSuggestion=D(this).subject}}).catch(()=>{})
let result
let inlineAnalysis=false
try{const ref=await upload
if(!current())return
result=draft.deep?await draft.deep:draft.analysis
inlineAnalysis=B(result)
if(!draft.deep&&!result)result=await this.ensureFridgeSafetyAnalysis(draft,scope,scan.text,ref)}catch(_){}
if(!current())return
const tools=await loadNosh(draft)
if(!current())return
if(tools)return tools.finishFridgeCapture.call(this,{draft,scope,scan,current,local,result,inlineAnalysis})
draft.fridgeScan=null
this.stopPhotoScan()
sd(this,{processingPhoto:false,photoTiming:'可手动填写或重新拍照'})},dishSuggestions(local,result){const raw=result?.subject
const cloud=recipeSubject(raw&&{...raw,source:raw.source||(result.engine==='openai_vision'?result.engine:''),tip:raw.tip||result.tip})
if(cloud&&cloud.kind!==FOOD&&(cloud.kind==='其他'||local?.kind===FOOD)){if(CD(this))CD(this).dishMatch=CD(this).remember=null
return{subject:cloud,localPhoto:false,dishPicks:[]}}
const vessel=local&&['碗','盘子','托盘','炒锅','平底锅','炖锅'].includes(local.name),keepSpecific=local?.name==='彩椒炒肉'&&cloud?.tentative&&cloud.kind===FOOD,bothFood=local?.kind===FOOD&&cloud?.kind===FOOD,refinement=bothFood&&cloud.name!==local.name&&(cloud.items?.includes(local.name)||cloud.name.includes(local.name)||(local.name==='螃蟹'&&cloud.name.length>2&&cloud.name.endsWith('蟹'))),useCloud=cloud&&!keepSpecific&&(!local||cloud.source==='openai_vision'&&!cloud.tentative||refinement||(local.tentative&&(!cloud.tentative||local.source==='semantic'))||(vessel&&cloud.kind===FOOD&&!cloud.tentative&&isArr(cloud.items))||(local.source==='semantic'&&local.kind===FOOD&&cloud.kind===FOOD&&!cloud.tentative))
let subject=useCloud?cloud:local||null
const localPhoto=B(subject&&subject===local),dishPicks=[]
if(subject&&subject.kind!==FOOD)return{subject,localPhoto,dishPicks}
if(bothFood){const other=localPhoto?cloud:local
const primary=subject.alternatives||[],choices=new Set(localPhoto||refinement?[other.name,...primary]:[...primary.slice(0,1),other.name,...primary.slice(1)])
for(const name of other.alternatives||[])choices.add(name)
choices.delete(subject.name)
if(choices.size)subject={...subject,alternatives:[...choices].slice(0,2)}}
const known=new Set(D(this).draft.ingredients.map(row=>row.name.trim()))
const add=row=>{if(known.has(row.name))return
known.add(row.name)
dishPicks.push(row)}
if(localPhoto)this.suggestedIngredients(local).forEach(add)
const localNorm=localPhoto?mainIngredients(local?.items):null,cloudNorm=localPhoto?mainIngredients([...(cloud?.items||[]),...recipeRows(result,D(this).draft).map(r=>r.name)]):null,disjointConflict=B(localPhoto&&bothFood&&cloud.name!==local.name&&(cloud.tentative||(localNorm?.size&&cloudNorm?.size&&![...cloudNorm].some(n=>localNorm.has(n))))),allowCloudRows=!result?.subject||(cloud?.kind===FOOD&&!disjointConflict)
if(allowCloudRows){const tofu=local?.items?.includes('豆腐')&&result?.engine==='mobileclip'
for(const row of recipeRows(result,D(this).draft)){if(!tofu||!['豆腐干','豆干','冻豆腐'].includes(row.name))add({...row,source:'云端识别'})}
if(cloud)this.suggestedIngredients(cloud).forEach(row=>add({...row,source:'云端识别'}))}
return{subject,localPhoto,dishPicks}},async processCapture(photo,{precomputedLocal=false,tableHint=false}={}){const draft=CD(this)
const fridge=DT(this)==='fridge'
if(fridge&&!D(this).editingFridgeName)return this.processFridgeCapture(photo,{precomputedLocal})
const scan=!fridge&&!D(this).editingDishId
?(draft.recipeScan={started:draft.started??clk(),text:'',table:B(tableHint),...(precomputedLocal&&draft.dishMatch?{localTiming:'本机快识 · '+photoDuration(draft.started??clk())}:{})}):null
const roomVersion=this.roomVersion,roomCode=D(this).room?.code||'',planner=DT(this)==='planner',current=()=>draft===CD(this)&&!draft.skipAnalysis&&(!scan||draft.recipeScan===scan)&&!draft.dishPicked&&(planner||(!this.isTerminalRoomError?.(D(this).roomOffline)&&this.roomVersion===roomVersion&&(D(this).room?.code||'')===roomCode&&(!D(this).room||D(this).room.canEdit)))
if(!precomputedLocal){sd(this,{processingPhoto:true,photoTiming:scan?'正在本机识别，云端同步抠图和识别…':'正在云端抠图…'})}
const local=scan&&!precomputedLocal?this.scanLocalPhoto(photo,scan):null
let status,ref
try{ref=await this.cutoutCapture(photo)
if(draft.deep)await draft.deep
status=draft.cutout===false?'照片已上传':'云端抠图完成'}catch(_){status='抠图暂不可用，可重拍或保存时重试'}
if(!current())return
if(!scan)return sd(this,{processingPhoto:false,photoTiming:status})
scan.cloudDone=true
const show=finished=>{if(draft.table||draft.dishPicked)return
const suggestions=this.dishSuggestions(draft.dishMatch,draft.analysis),found=suggestions.subject||suggestions.dishPicks.length
if(!found&&!finished)return sd(this,{photoTiming:'正在本机识别 · '+status})
const timing=suggestions.localPhoto?(scan.localTiming||'本机识别'):found?'云端识别 · '+photoDuration(scan.started):'未看清菜品，可手动填写或重拍'
sd(this,{...suggestions,processingPhoto:false,photoTiming:timing+' · '+status},()=>{if(found)this.markFirstResult?.(draft)
if(!suggestions.localPhoto&&found&&!draft.cloudShown){draft.cloudShown=clk()
this.showPhotoTimes?.(draft)}})}
if(this.photoScan)show(false)
if(local)await local
if(!current())return
if(draft.table){draft.recipeScan=null;return}
const usable=scan.table?this.dishSuggestions(draft.dishMatch,draft.analysis):null
if(scan.table&&!usable.subject&&!usable.dishPicks.length&&!draft.objects?.length){draft.recipeScan=null
return this.chooseDishArea()}
if(ref&&!draft.deep&&!draft.analysis&&(!draft.dishMatch||scan.requested)){sd(this,{photoTiming:'正在云端识别 · '+status})
try{if(scan.requested)scan.text=recipeText(D(this).draft)
const result=await analyze(ref,'recipe',scan.text)
if(!current())return
draft.analysis=result
draft.analysisText=scan.text}catch(_){}
if(!current())return}
show(true)
draft.recipeScan=null},stopDishAnalysis({manual=true}={}){this.dishAnalysis=null
const draft=CD(this)
if(draft)draft.tap=draft.pendingCloudPreview=draft.previewGuard=null
if(manual&&draft&&DT(this)!=='fridge'){draft.manual=true
if(draft.photoEncoding)sd(this,{photoTiming:''})}
if(DT(this)!=='fridge'&&(draft?.recipeScan||this.photoScan)){const photoTiming=draft?.recipeScan?.localTiming||''
if(draft)draft.recipeScan=null
this.stopPhotoScan()
sd(this,{processingPhoto:false,photoTiming})}
if(D(this).supplementing)sd(this,{supplementing:false})},async previewCloudDish(event,checkScene=false){const session=CD(this)
const d=this.data
if(session?.previewGuard){const valid=session.previewGuard()
session.pendingCloudPreview=session.previewGuard=null
if(!valid)return sd(this,{supplementing:false})}
if((!session?.nameOnly&&!session?.table)||!d.editor||!d.backendConfigured||d.editorTarget==='fridge'||d.editingDishId||d.saving||this.dishAnalysis)return
const sourcePath=session.focusPath||session.path||session.saved
if(!sourcePath||(session.table&&!session.focusPath))return
const focus=session.focus,tap=session.tap,validFocus=()=>this.active!==false&&session.focus===focus&&session.tap===tap&&(!focus||(session.focusSeq===focus.seq&&session.focusPath===sourcePath))
if(!validFocus())return
if(d.processingPhoto||this.photoScan){if(focus&&tap!==focus)return
session.pendingCloudPreview={seq:session.focusSeq||0}
session.previewGuard=validFocus
sd(this,{supplementing:true,editorMessage:''})
return}
const request=this.dishAnalysis={},current=()=>request===this.dishAnalysis&&session===CD(this)&&D(this).editor&&validFocus()
sd(this,{supplementing:true,editorMessage:''})
try{if(checkScene){await this.scanLocalPhoto(sourcePath)
if(!current()||session.table)return}
const started=clk(),result=session.previewResult||await media.previewRecipe(sourcePath,current)
if(!current())return
if(!session.previewResult)session.previewTiming=photoDuration(started)
session.previewResult=result
const suggestions=this.dishSuggestions(session.dishMatch,result),found=suggestions.subject||suggestions.dishPicks.length,hasCloud=recipeSubject(result?.subject)||recipeRows(result,d.draft).length
sd(this,{...(found?suggestions:{}),previewChecked:true,photoTiming:found&&!hasCloud?'云端无明确结果，保留本机建议':found?(suggestions.localPhoto?'云端核对后保留本机建议':'云端识别')+' · '+session.previewTiming:'这张图没有明确结果，可手动填写或换个角度'},()=>{if(session!==CD(this)||focus!==session.focus||!found)return
if(focus){if(hasCloud)focus.cloudMs=clk()-started}else{this.markFirstResult(session)
if(hasCloud&&!session.cloudShown)session.cloudShown=clk()}
this.showPhotoTimes(session)})}catch(_){if(current()){sd(this,{editorMessage:'云端快识暂不可用，仍可使用本机识别。'})
if(!checkScene&&!d.subject&&!session.table)await this.scanLocalPhoto(sourcePath)}}finally{if(current())this.stopDishAnalysis()
else if(this.dishAnalysis===request&&session===CD(this)){this.dishAnalysis=null
sd(this,{supplementing:false})}}},async analyzeDishPhoto(){const{draft,photo,photoRef,editorTarget,backendConfigured}=this.data
if(editorTarget==='fridge'||D(this).saving||D(this).analyzing||this.dishAnalysis||(!photo&&!photoRef))return
if(editorTarget!=='planner'&&!this.canEditActiveMenu())return
const session=CD(this)
if(session?.table)return
if(session?.recipeScan){session.recipeScan.requested=true
return}
if(this.photoScan)return
if(session?.nameOnly||!backendConfigured)return this.scanLocalPhoto(session?.path||photo,null,true)
const request=this.dishAnalysis={},pickSeq=session?.dishPickSeq||0,roomVersion=this.roomVersion,roomCode=D(this).room?.code||'',planner=editorTarget==='planner',current=()=>request===this.dishAnalysis&&session===CD(this)&&(session?.dishPickSeq||0)===pickSeq&&D(this).editor&&(planner||(!this.isTerminalRoomError?.(D(this).roomOffline)&&this.roomVersion===roomVersion&&(D(this).room?.code||'')===roomCode&&(!D(this).room||D(this).room.canEdit)))
sd(this,{supplementing:true,editorMessage:''})
try{if(needsSharedEditCheck(this)&&!await verifySharedEdit(this,current))return
let ref=photoRef
if(!ref&&session)ref=await this.cutoutCapture(session.path||session.saved)
if(!current())return
const text=recipeText(draft)
if(session?.deep&&D(this).deepAnalyzing)await session.deep
if(!current())return
const result=session?.analysis&&session.analysisText===text?session.analysis:await analyze(ref,'recipe',text)
if(!current())return
if(session&&result){session.analysis=result
session.analysisText=text}
const suggestions=this.dishSuggestions(session?.dishMatch,result)
if(suggestions.dishPicks.length||suggestions.subject){sd(this,{...suggestions,editorMessage:suggestions.dishPicks.length?'':'没有新的食材候选。'})
return}}catch(_){if(!current())return}finally{if(current())sd(this,{supplementing:false})
if(this.dishAnalysis===request)this.dishAnalysis=null}
if(session===CD(this)&&D(this).editor&&!D(this).saving&&!D(this).dishPicks.length){if(!session||D(this).editingDishId)return this.scanLocalPhoto(session?.path||photo,null,true)
sd(this,{editorMessage:'没有新的食材候选，可手动添加或重拍。'})}},useFridgeSubject(event){const{subject,fridgeText,fridgeBusy,editingFridgeName}=this.data
if(fridgeBusy||editingFridgeName||fridgeText.trim()||!subject?.name||subject.kind==='宠物')return
const choice=event?.currentTarget?.dataset?.food,row=D(this).fridgeCandidates?.[0]||subject,draft=CD(this)
if(row.status==='review'||(choice&&!subject.alternatives?.includes(choice))||(subject.kind===FOOD&&(row.category===HOUSE||(subject.tentative&&(draft?.fridgeScan||draft?.photoEncoding||draft?.household?.size)))))return
const name=choice||row.name
if(subject.kind===HOUSE||row.category===HOUSE){rememberHousehold(CD(this)||{},{subject:{name,kind:HOUSE}},this)}
const quantity=row.amount?' '+row.amount+(row.unit||''):'',nextText=name+quantity
if(draft){draft.usedScanSubject=true
const cg=draft.cropGen||0,safe=mergeFridgeSafety(row)
if(safe.expiryDate||safe.productionDate||safe.status||row.category){draft.detected=[...(isArr(draft.detected)?draft.detected:[]),{...row,...safe,name,cropGen:cg}]}
if(row.expiryCleared)(draft.clearedExpiryNames||=new Set()).add(cg+'\0'+name)
Object.assign(draft,syncTypedTokens(draft,nextText,cg,readFridgeText))}
sd(this,{fridgeText:nextText,fridgeMessage:''})
this.dismissSubject()},replaceFridgeCandidate(event){const{fridgeCandidates,fridgeAlternatives,fridgeBusy}=this.data
const index=Number(event.currentTarget.dataset.index)
if(fridgeBusy||fridgeCandidates.length!==1||!fridgeAlternatives[index])return
this.keepFridgeEdits()
const alternatives=fridgeAlternatives.slice(),[choice]=alternatives.splice(index,1,fridgeCandidates[0])
sd(this,{fridgeCandidates:[choice],fridgeAlternatives:alternatives,subject:null,fridgeMessage:''})},selectDetectedItem(event){CD(this)?.nosh?.selectItem(this,event.currentTarget.dataset.id)},cutoutDetectedItem(){return CD(this)?.nosh?.cutoutItem(this)},pickCandidateExpiry(event){const{index}=event.currentTarget.dataset
const rows=D(this).fridgeCandidates.slice(),date=event.detail.value
if(D(this).fridgeBusy||!rows[index]||date!==''&&!isValidIsoDate(date))return
this.keepFridgeEdits()
const target=rows[index]
rows[index]={...target,expiryDate:date,expirySource:date?'manual':'',expiryTag:'',expiryCleared:date===''}
const[norm]=normIng([rows[index]]),meta=CD(this)||this.pendingDetectedMeta,tNames=[...new Set([norm?.name,target.origName].filter(B))]
if(meta&&tNames.length){const g=isInt(target.cropGen)?target.cropGen:(meta.cropGen||0)
for(const nm of tNames){if(target.itemId){const ids=meta.clearedExpiryIds||=new Set()
const k=g+'\0'+nm+'\0'+target.itemId
if(date==='')ids.add(k)
else ids.delete(k)}
const cleared=meta.clearedExpiryNames||=new Set(),gk=g+'\0'+nm,otherActive=rows.some((r,i)=>i!==index&&!r.expiryCleared&&(isInt(r.cropGen)?r.cropGen:(meta.cropGen||0))===g&&(normIng([r])[0]?.name===nm||r.origName===nm))
if(date===''&&!otherActive)cleared.add(gk)
else cleared.delete(gk)}}
CD(this)?.nosh?.updateTag(this,rows[index])
sd(this,{fridgeCandidates:rows,fridgeMessage:''})},clearCandidateExpiry(event){this.pickCandidateExpiry({currentTarget:event.currentTarget,detail:{value:''}})},editFridgeCandidate(event){const{index,field}=event.currentTarget.dataset
const rows=D(this).fridgeCandidates.slice()
if(D(this).fridgeBusy||!rows[index]||!['name','amount','unit'].includes(field))return
this.keepFridgeEdits()
const value=event.detail.value,prevRow=rows[index]
rows[index]={...prevRow,[field]:value}
if(field==='name'){const prevNm=normIng([prevRow])[0]?.name||prevRow.name
const orig=prevRow.origName||prevNm
if(orig)rows[index].origName=orig
rows[index].category=review.category(value);rows[index].derivedCat=true
const meta=CD(this)||this.pendingDetectedMeta
if(meta&&rows[index].itemId&&orig){const g=isInt(rows[index].cropGen)?rows[index].cropGen:(meta.cropGen||0)
const newNm=normIng([{name:value}])[0]?.name||S(value||'').trim(),ids=meta.removedCandidateIds||=new Set()
if(newNm!==orig)ids.add(g+'\0'+orig+'\0'+rows[index].itemId)
else ids.delete(g+'\0'+orig+'\0'+rows[index].itemId)}}
CD(this)?.nosh?.updateTag(this,rows[index])
sd(this,{fridgeCandidates:rows,fridgeAlternatives:[],subject:null,fridgeMessage:''})},removeFridgeCandidate(event){if(D(this).fridgeBusy)return
this.keepFridgeEdits()
const index=Number(event.currentTarget.dataset.index),target=D(this).fridgeCandidates[index],remaining=D(this).fridgeCandidates.filter((_,i)=>i!==index),meta=CD(this)||this.pendingDetectedMeta
if((target?.name||target?.origName)&&meta){const[norm]=target.name?normIng([target]):[]
const g=isInt(target.cropGen)?target.cropGen:(meta.cropGen||0)
for(const nm of new Set([norm?.name,target.origName].filter(B))){if(target.itemId)(meta.removedCandidateIds||=new Set()).add(g+'\0'+nm+'\0'+target.itemId)
const otherLeft=remaining.some(r=>(isInt(r.cropGen)?r.cropGen:(meta.cropGen||0))===g&&(normIng([r])[0]?.name===nm||r.origName===nm))
if(!otherLeft)(meta.removedCandidateNames||=new Set()).add(g+'\0'+nm)}}
CD(this)?.nosh?.updateTag(this,target,true)
sd(this,{fridgeCandidates:remaining,fridgeAlternatives:[],subject:null})}}
module.exports={captureModeData,captureModeControls,candidates,photoDuration,recipeSubject,retainedHousehold}
