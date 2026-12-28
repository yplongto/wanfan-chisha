const { normalizeIngredients }=require('./ingredients')
const { readFridgeText }=require('./fridge')
const api=require('./backend-client')
const media=require('./media-sync')
const review=require('./photo-review')
const HOUSE='生活用品',FOOD='食物'
const captureModeData={
 tablePhoto:false,focusReady:false,focusTight:false,framePhoto:false,photoEncoding:false,showFrameSource:false,cloudPhoto:false,captureTime:0,
 supplementing:false,localPhoto:false,hasOriginal:false,localSticker:'',photoTiming:'',photoBreakdown:'',fridgeAlternatives:[],
 manualFoods:['鸡蛋','番茄','土豆','红薯','青菜']
}
function photoDuration(started) {
 const ms=Date.now() - started
 return ms < 100 ? Math.max(0,ms) + ' 毫秒' :(ms / 1000).toFixed(1) + ' 秒'
}
function candidates(items,rawByName) {
 const rows=new Map()
 for (const raw of Array.isArray(items) ? items.slice(0,40) :[]) {
  const [item]=normalizeIngredients([typeof raw==='string' ? { name:raw } :raw])
  if (!item||raw.kind==='宠物') continue
  if (raw.kind===HOUSE) item.name=item.name.replace(/^疑似/,'')||item.name
  const previous=rows.get(item.name)
  const household=raw.kind===HOUSE||raw.category===HOUSE||previous?.category===HOUSE
  const category=household ? HOUSE :review.category(item.name,raw.category||raw.kind)
  if (!previous||item.amount) {
   rows.set(item.name,{ ...item,category,rowId:rows.size + '-' + item.name })
   rawByName?.set(item.name,raw)
  } else if (household) previous.category=category
  if (raw.status==='review'||raw.rawStatus==='review'||previous?.status==='review') rows.get(item.name).status='review'
 }
 return [...rows.values()]
}
function rememberHousehold(draft,result,page) {
 const items=result?.ingredients||result?.items
 const rows=Array.isArray(items) ? items.slice(0,40) :[]
 if (result?.subject) rows.push(result.subject)
 for (const raw of rows) {
  if (raw?.kind!==HOUSE&&raw?.category!==HOUSE) continue
  const [item]=normalizeIngredients([raw])
  if (!item) continue
  const name=item.name.replace(/^疑似/,'')||item.name
  if (!draft.household) draft.household=new Set()
  draft.household.add(name)
  if (page) {
   if (!page.householdNames) page.householdNames=new Set()
   page.householdNames.add(name)
  }
 }
}
function retainedHousehold(draft,{ fridgeText,fridgeCandidates }) {
 const kept=new Set()
 for (const row of [...fridgeCandidates,...readFridgeText(fridgeText)]) {
  const [item]=normalizeIngredients([row])
  if (item&&(draft?.household?.has(item.name)||row.kind===HOUSE||row.category===HOUSE)) {
   kept.add(item.name)
  }
 }
 return kept
}
async function analyze(ref,mode,text) {
 if (!media.isUserMediaRef(ref)) return null
 const media_id=ref.slice('collab-media://'.length)
 return api.photoRequest(api.analyzeCollabPhoto({ media_id,mode,text }))
}
function recipeText(draft) {
 return [draft.title,draft.notes].filter(Boolean).join('\n').trim().slice(0,500)
}
function recipeName(value) {
 const name=typeof value==='string'&&value.trim()
 return name&&name.length<=40&&!/^(?:未知|不确定|无法识别|食物|菜品|其他)$/.test(name) ? name :''
}
const petName=/^(?:猫|狗|猫咪|小猫|小狗|宠物)$/
function foodName(name) {
 return name&&!petName.test(name)&&review.category(name)!==HOUSE
}
function dishAlternative(name) {
 return foodName(name)||(/.+[盒锅盘]$/.test(name)&&
  !/(?:保鲜盒|餐盒|饭盒|炒锅|平底锅|炖锅|蒸锅|汤锅|奶锅|电锅|高压锅|空气炸锅|托盘|果盘|水果盘|餐盘|菜盘|茶盘|烤盘|键盘)$/.test(name))
}
function recipeSubject(raw,local=false) {
 const other=!local&&raw?.kind==='其他'
 const name=recipeName(raw?.name)||(other ? '其他' :'')
 if (!name||(!other&&![FOOD,HOUSE,'宠物'].includes(raw.kind))) return null
 if (!(local&&!raw.source)&&!['dish','semantic','package','openai_vision'].includes(raw.source)) return null
 if (raw.kind===FOOD&&raw.source!=='dish'&&!dishAlternative(name)) return null
 const subject={ name,kind:raw.kind,source:raw.source||'semantic',tentative:raw.tentative===true }
 if (typeof raw.tip==='string'&&raw.tip.trim()) subject.tip=raw.tip.trim().slice(0,60)
 if (raw.kind===FOOD) {
  if (Array.isArray(raw.items)) subject.items=raw.items.slice(0,40).map(recipeName).filter(foodName)
  if (Array.isArray(raw.alternatives)) subject.alternatives=[...new Set(raw.alternatives.slice(0,10).map(recipeName))]
   .filter(other=>other!==name&&dishAlternative(other))
 }
 return subject
}
function recipeRows(result,draft) {
 const rows=result?.ingredients||result?.items
 if (!Array.isArray(rows)||result.engine==='fallback') return []
 return candidates(rows.slice(0,40).filter(row=>{
  if (!foodName(recipeName(typeof row==='string' ? row :row?.name))) return false
  if ([HOUSE,'宠物'].includes(row.kind)||[HOUSE,'宠物'].includes(row.category)) return false
  if (row.confidence===1&&row.name===draft.title?.trim()) return false
  return result.engine!=='mobileclip'||row.confidence==null||row.confidence>=.20
 }))
}
const seasonings=new Set('生抽 老抽 酱油 盐 油 食用油 葱 小葱 大葱 姜 生姜 蒜 大蒜 料酒 糖 白糖 淀粉 玉米淀粉 蚝油 醋 米醋 陈醋 白醋 清水 水'.split(' '))
function mainIngredients(names) {
 return new Set(normalizeIngredients((names||[]).map(name=>({ name })))
  .map(row=>row.name).filter(name=>!seasonings.has(name)))
}
const packageNames={
 小米:'小米椒',猪肉:'猪肉梅干菜锅盔',梅干菜:'猪肉梅干菜锅盔',锅盔:'猪肉梅干菜锅盔',
 豆腐:'老豆腐',鲜牛乳:'鲜牛奶',巴氏杀菌牛乳:'鲜牛奶',
 苹果:'苹果汁',果汁:'苹果汁',馒头:'南瓜馒头',芹菜:'芹菜碎'
}
function reliableClip(result,first,second) {
 const decision=first?.decision??result.decision
 if (typeof decision==='boolean') return decision
 if (['accept','accepted','confident','reliable','strong','high'].includes(decision)) return true
 if (['reject','rejected','review','tentative','uncertain','weak','low','fallback','abstain'].includes(decision)) return false
 const calibrated=first?.confidence_calibrated??result.confidence_calibrated
 if (typeof calibrated==='boolean') return calibrated
 if (Number.isFinite(calibrated)) return calibrated>=.74
 const score=first?.confidence
 return Number.isFinite(score)&&score>=.235&&
  (!second||score>=.26||score - second.confidence>=.015 - Number.EPSILON)
}
function fridgeResults(result,text,singleSubject) {
 let items=result?.ingredients||result?.items
 if (result?.engine==='ocr'&&Array.isArray(items)) {
  items=items.map(item=>{
   const row=typeof item==='string' ? { name:item } :item
   if (!row?.name) return item
   if (/^(?:海天)?(?:上等|金标)?[蚝耗]油$/.test(row.name)) return { ...row,name:'蚝油',kind:'食材',unit:row.unit||'瓶' }
   if (/^(?:海天)?(?:鲜香|香)?黄豆酱$/.test(row.name)) return { ...row,name:'黄豆酱',kind:'食材',unit:row.unit||'瓶' }
   return item
  })
  const sauces=new Set(items.map(row=>row?.name))
  if (sauces.has('蚝油')||sauces.has('黄豆酱')) {
   items=items.filter(row=>{
    const name=typeof row==='string' ? row :row?.name
    if (row?.amount) return true
    if (/^(?:[挤济]挤瓶|挤压瓶|挤瓶|瓶罐)$/.test(name)) return false
    if (sauces.has('蚝油')&&/^海天.{1,3}汤$/.test(name)) return false
    return !(sauces.has('黄豆酱')&&name==='黄豆')
   })
  }
 }
 const visual=['grocery','mobileclip','fastnet','fallback','openai_vision'].includes(result?.engine)
 const typed=new Set(text ? readFridgeText(text).map(item=>item.name) :[])
 const rawByName=result?.engine==='mobileclip' ? new Map() :null
 if (rawByName&&result.subject?.kind===HOUSE) {
  items=[result.subject,...(Array.isArray(items) ? items.slice(0,39) :[])]
 }
 let rows=candidates(items,rawByName).filter(row=>!typed.has(row.name)||!(visual||result?.engine==='ocr'))
 if (result?.engine==='ocr') {
  const names=new Set(rows.map(row=>row.name))
  rows=rows.filter(row=>row.amount||!(names.has('苹果汁')&&['苹果','果汁'].includes(row.name))&&
   !(names.has('鲜牛乳')&&row.name==='巴氏杀菌牛乳'))
 }
 const weakVisual=result?.engine==='fallback'||(rawByName&&
  !reliableClip(result,rawByName.get(rows[0]?.name),rawByName.get(rows[1]?.name)))
 const split=visual&&result.engine!=='openai_vision'&&(result.single_subject??singleSubject)
 return { weakVisual,fridgeCandidates:split ? rows.slice(0,1) :rows,fridgeAlternatives:split ? rows.slice(1) :[] }
}
const captureModeControls={
 showOriginal() {
  const draft=this.captureDraft
  if (this.data.photoEncoding) return
  const path=draft?.path||draft?.saved
  if (draft?.frame) {
   const fridge=this.data.editorTarget==='fridge'
   const photoKey=fridge ? 'fridgePhoto' :'photo'
   if (this.data.localSticker||(this.data.showFrameSource&&draft.png)) {
    const show=!this.data.showFrameSource
    if (show) draft.png=this.data.localSticker
    this.setData({ showFrameSource:show,localSticker:show ? '' :draft.png })
   } else if (this.data.cloudPhoto&&path) {
    const show=!this.data.showFrameSource
    if (show) draft.cloudPath=this.data[photoKey]
    this.setData({ showFrameSource:show,[photoKey]:show ? path :(draft.cloudPath||path) })
   }
   return
  }
  if (path) wx.previewImage({ urls:[path] })
 },
 cutoutCapture(photo) {
  const draft=this.captureDraft
  if (!draft||draft.nameOnly) return Promise.resolve('')
  if (draft.upload) return draft.upload
  const fridge=this.data.editorTarget==='fridge'
  const scope=this.fridgeScope
  const current=()=>this.captureDraft===draft&&(!fridge||this.fridgeScope===scope)
  const onCutout=cutout=>{ if (current()) draft.cutout=cutout }
  const unpackaged=fridge&&draft.preview?.match?.source==='vegetable'
  const options={ removeBg:true,current,onCutout,dishCover:!fridge,unpackaged }
  if (fridge) {
   if (draft.fridgeScan) {
    options.analyzeMode='fridge'
    options.analyzeText=draft.fridgeScan.text
   }
   options.onAnalysis=analysis=>{
    if (!current()) return
    rememberHousehold(draft,analysis,this)
    if (options.analyzeMode) {
     draft.analysis=analysis
     draft.safetyText=String(options.analyzeText||'').trim()
    }
   }
  } else if (draft.recipeScan) {
   options.analyzeMode='recipe'
   options.analyzeText=draft.recipeScan.text
   options.onAnalysis=analysis=>{
    if (!current()) return
    draft.analysis=analysis
    draft.analysisText=options.analyzeText
   }
  }
  draft.uploadError=null
  draft.upload=media.preparePhotoForSync(photo,true,options).then(ref=>{
   if (!current()) return ''
   if (!media.isUserMediaRef(ref)) throw new Error('照片上传失败，请重试。')
   draft.failed=false
   draft.uploadError=null
   draft.ref=ref
   this.setData({ [fridge ? 'fridgePhotoRef' :'photoRef']:ref })
   media.resolveMediaRef(ref).then(path=>{
    if (current()&&path&&!draft.table) {
     if (draft.cutout!==true&&(this.data.localSticker||draft.png)) return
     draft.cloudPath=path
     if (this.data.localSticker&&!draft.localPng) draft.localPng=this.data.localSticker
     draft.png=''
     this.setData({
      localSticker:'',cloudPhoto:!!draft.cutout,
      ...(!this.data.showFrameSource ? { [fridge ? 'fridgePhoto' :'photo']:path } :{})
     })
    }
   }).catch(()=>{})
   return ref
  }).catch(error=>{
   if (!current()) return ''
   draft.upload=null
   draft.failed=true
   draft.uploadError=error
   throw error
  })
  return draft.upload
 },
 ensureFridgeSafetyAnalysis(draft,scope,text='',ref=draft?.ref) {
  const cleanText=String(text||'').trim()
  if (!draft||!ref) return null
  if (draft.analysis&&draft.safetyState!=='failed'&&(!cleanText||draft.safetyText===cleanText)) return null
  if (draft.analyze) return draft.analyze
  const active=()=>draft===this.captureDraft&&scope===this.fridgeScope
  draft.safetyState='pending'
  const pending=draft.analyze=analyze(ref,'fridge',cleanText).then(analysis=>{
   if (active()) {
    rememberHousehold(draft,analysis,this)
    if (analysis) draft.analysis=analysis
    draft.safetyText=cleanText
    draft.safetyState='ok'
   }
   return analysis
  }).catch(error=>{
   if (active()) draft.safetyState='failed'
   throw error
  }).finally(()=>{ if (draft.analyze===pending) draft.analyze=null })
  pending.catch(()=>{})
  return pending
 },
 keepFridgeEdits({ manual=true }={}) {
  const draft=this.captureDraft
  if (manual&&draft&&this.data.editorTarget==='fridge') {
   draft.manual=true
   if (draft.photoEncoding) this.setData({ photoTiming:'' })
  }
  if (!draft?.fridgeScan) {
   if (this.data.editorTarget==='fridge'&&this.photoScan) this.photoScan.manual=true
   return
  }
  const { localTiming }=draft.fridgeScan
  draft.fridgeScan=null
  this.stopPhotoScan()
  this.setData({ processingPhoto:false,photoTiming:localTiming||'' })
 },
 async processFridgeCapture(photo,{ precomputedLocal=false }={}) {
  const draft=this.captureDraft
  const scope=this.fridgeScope
  const preRows=precomputedLocal ? this.data.fridgeCandidates||[] :[]
  const scan=draft.fridgeScan={
   started:draft.started??Date.now(),text:this.data.fridgeText.trim(),
   localSuggestion:precomputedLocal ? this.data.subject :null,
   ...(precomputedLocal&&preRows.length===1 ? {
    localChoice:preRows[0],
    localTiming:'本机快识 · ' + photoDuration(draft.started??Date.now()),
    confirmed:draft.precomputedSource==='confirmed'
   } :{})
  }
  const current=()=>draft===this.captureDraft&&scope===this.fridgeScope&&draft.fridgeScan===scan
  if (!precomputedLocal) {
   this.setData({ processingPhoto:true,photoTiming:'正在识别物品，云端同步抠图，可先手动填写' })
  }
  const upload=this.cutoutCapture(photo)
  const local=precomputedLocal ? null :Promise.resolve(this.scanLocalPhoto(photo,scan)).then(()=>{
   if (current()&&this.data.localPhoto&&this.data.subject?.name) {
    scan.localSuggestion=this.data.subject
   }
  }).catch(()=>{})
  let result
  let inlineAnalysis=false
  try {
   const ref=await upload
   if (!current()) return
   result=draft.analysis
   inlineAnalysis=Boolean(result)
   if (!result) result=await this.ensureFridgeSafetyAnalysis(draft,scope,scan.text,ref)
  } catch (_) {
  }
  if (!current()) return
  const shown=keepLocal=>{
   if (draft!==this.captureDraft) return
   this.markFirstResult?.(draft)
   if (!draft.cloudShown&&!keepLocal) {
    draft.cloudShown=Date.now()
    this.showPhotoTimes?.(draft)
   }
  }
  if (!scan.manual&&result?.subject?.kind==='宠物') {
   draft.fridgeScan=draft.remember=null
   this.stopPhotoScan()
   const cloudTip=typeof result.subject.tip==='string'&&result.subject.tip.trim()
    ? result.subject.tip.trim().slice(0,60)
    :'看起来是动物，已跳过食材推荐。'
   this.setData({
    processingPhoto:false,localPhoto:false,fridgeCandidates:[],fridgeAlternatives:[],
    subject:{ ...result.subject,tip:cloudTip },
    photoTiming:'云端识别 · ' + photoDuration(scan.started)
   },()=>shown(false))
   return
  }
  const { weakVisual,...rows }=fridgeResults(result,scan.text,inlineAnalysis||draft.cutout!==false)
  const isFallbackGuess=result?.engine==='fallback'
  const cloudRow=rows.fridgeCandidates[0]
  const shortName=result?.engine==='ocr'&&packageNames[cloudRow?.name]
  const cloudTiming='云端识别 · ' + photoDuration(scan.started) + '，请核对物品'
  const household=result?.engine==='mobileclip'&&rows.fridgeCandidates.length===1&&
   (cloudRow.category===HOUSE ? cloudRow :weakVisual&&rows.fridgeAlternatives.find(row=>row.category===HOUSE))
  if (household) {
   draft.fridgeScan=draft.remember=null
   this.stopPhotoScan()
   const tip='可能是生活用品，请核对包装用途。'
   this.setData({
    processingPhoto:false,localPhoto:false,fridgeCandidates:[household],fridgeAlternatives:[],
    subject:{ ...household,kind:HOUSE,tip },photoTiming:cloudTiming + ' · ' + tip
   },()=>shown(false))
   return
  }
  if (this.photoScan&&(isFallbackGuess||(rows.fridgeCandidates.length===1&&
    (weakVisual||shortName||scope?.examples?.length||scope?.packageNames?.size)))) {
   scan.cloudDone=true
   if (!weakVisual) scan.cloudChoice=cloudRow
   if (!isFallbackGuess&&!(weakVisual&&this.data.subject?.name)) {
    this.setData({ ...rows,subject:null,processingPhoto:false,photoTiming:cloudTiming },()=>this.markFirstResult?.(draft))
   }
   await local
   if (!current()) return
  }
  let localRow=scan.localChoice
  if (localRow&&rows.fridgeAlternatives.some(row=>row.name===localRow.name&&row.status==='review')) {
   localRow={ ...localRow,status:'review' }
  }
  const suggestion=scan.pet||scan.localSuggestion
  if (!localRow&&cloudRow?.status!=='review'&&suggestion?.name&&(suggestion.source||isFallbackGuess||scan.pet)&&
    weakVisual&&rows.fridgeCandidates.length<=1) {
   draft.fridgeScan=null
   this.stopPhotoScan()
   const choices=new Set(suggestion.alternatives||[])
   if (suggestion.kind===FOOD) {
    for (const row of [cloudRow,...rows.fridgeAlternatives]) {
     if (row&&row.category!==HOUSE&&row.name!==suggestion.name) choices.add(row.name)
    }
   }
   this.setData({
    processingPhoto:false,localPhoto:true,subject:{ ...suggestion,alternatives:[...choices] },
    fridgeCandidates:this.data.fridgeCandidates.filter(row=>row.name===suggestion.name),
    fridgeAlternatives:[],photoTiming:scan.localTiming||'本机识别，请核对'
   },()=>shown(true))
   return
  }
  if (isFallbackGuess&&!localRow) {
   draft.fridgeScan=null
   this.stopPhotoScan()
   const fallbackSubject=scan.pet||(cloudRow
    ? { name:cloudRow.name,kind:cloudRow.category===HOUSE ? HOUSE :FOOD,tentative:true,tip:'识别置信度较低，请手动确认。' }
    :null)
   this.setData({
    fridgeCandidates:[],fridgeAlternatives:[],subject:fallbackSubject,
    localPhoto:Boolean(scan.pet),processingPhoto:false,
    photoTiming:scan.pet ? (scan.localTiming||'本机识别') :'未看清物品，可点选建议或手动填写'
   },()=>{ if (fallbackSubject) shown(Boolean(scan.pet)) })
   return
  }
  const moreSpecific=shortName&&localRow?.name===shortName
  const preferLocal=localRow&&(scan.confirmed||weakVisual||moreSpecific||localRow.category===HOUSE)
  const keepLocal=preferLocal&&rows.fridgeCandidates.length===1&&localRow.name!==cloudRow.name
  if (keepLocal) {
   rows.fridgeCandidates=[moreSpecific&&cloudRow.amount
    ? { ...localRow,amount:cloudRow.amount,unit:cloudRow.unit }
    :localRow]
   rows.fridgeAlternatives=isFallbackGuess&&localRow.category===HOUSE
    ? []
    :[cloudRow,...rows.fridgeAlternatives.filter(row=>row.name!==localRow.name)]
  } else if (localRow&&rows.fridgeCandidates.length===1&&localRow.name!==cloudRow.name&&
    !rows.fridgeAlternatives.some(row=>row.name===localRow.name)) {
   rows.fridgeAlternatives.push(localRow)
  }
  if (rows.fridgeCandidates.length) {
   draft.fridgeScan=null
   this.stopPhotoScan()
   const single=rows.fridgeCandidates.length===1&&rows.fridgeCandidates[0]
   const cloudTip=!keepLocal&&typeof result?.tip==='string'&&result.tip.trim() ? result.tip.trim().slice(0,60) :''
   const subject=single?.category===HOUSE
    ? { ...single,kind:single.category,...(cloudTip ? { tip:cloudTip } :{}) }
    :null
   this.setData({
    ...rows,subject,localPhoto:Boolean(keepLocal),processingPhoto:false,
    photoTiming:keepLocal ? scan.localTiming + '，也可点选云端候选' :(cloudTip ? `${cloudTiming} · ${cloudTip}` :cloudTiming)
   },()=>shown(keepLocal))
   return
  }
  scan.cloudDone=true
  if (this.photoScan) this.setData({ photoTiming:'正在本机识别，可先手动填写' })
  await local
  if (!current()) return
  draft.fridgeScan=null
  this.setData({
   processingPhoto:false,localPhoto:true,...(scan.pet ? { subject:scan.pet } :{}),
   photoTiming:(scan.localTiming||'未识别出可入库物品，可手动填写或重拍') + (draft.failed ? ' · 照片未上传' :'')
  })
 },
 dishSuggestions(local,result) {
  const cloud=recipeSubject(result?.subject)
  if (cloud&&cloud.kind!==FOOD&&(cloud.kind==='其他'||local?.kind===FOOD)) {
   if (this.captureDraft) this.captureDraft.dishMatch=this.captureDraft.remember=null
   return { subject:cloud,localPhoto:false,dishPicks:[] }
  }
  const vessel=local&&['碗','盘子','托盘','炒锅','平底锅','炖锅'].includes(local.name)
  const keepSpecific=local?.name==='彩椒炒肉'&&cloud?.tentative&&cloud.kind===FOOD
  const bothFood=local?.kind===FOOD&&cloud?.kind===FOOD
  const refinement=bothFood&&cloud.name!==local.name&&(cloud.items?.includes(local.name)||
   cloud.name.includes(local.name)||(local.name==='螃蟹'&&cloud.name.length > 2&&cloud.name.endsWith('蟹')))
  const useCloud=cloud&&!keepSpecific&&(
   !local||
   cloud.source==='openai_vision'&&!cloud.tentative||
   refinement||
   (local.tentative&&(!cloud.tentative||local.source==='semantic'))||
   (vessel&&cloud.kind===FOOD&&!cloud.tentative&&Array.isArray(cloud.items))||
   (local.source==='semantic'&&local.kind===FOOD&&cloud.kind===FOOD&&!cloud.tentative)
  )
  let subject=useCloud ? cloud :local||null
  const localPhoto=Boolean(subject&&subject===local)
  const dishPicks=[]
  if (subject&&subject.kind!==FOOD) return { subject,localPhoto,dishPicks }
  if (bothFood) {
   const other=localPhoto ? cloud :local
   const primary=subject.alternatives||[]
   const choices=new Set(localPhoto||refinement ? [other.name,...primary] :[...primary.slice(0,1),other.name,...primary.slice(1)])
   for (const name of other.alternatives||[]) choices.add(name)
   choices.delete(subject.name)
   if (choices.size) subject={ ...subject,alternatives:[...choices].slice(0,2) }
  }
  const known=new Set(this.data.draft.ingredients.map(row=>row.name.trim()))
  const add=row=>{
   if (known.has(row.name)) return
   known.add(row.name)
   dishPicks.push(row)
  }
  if (localPhoto) this.suggestedIngredients(local).forEach(add)
  const localNorm=localPhoto ? mainIngredients(local?.items) :null
  const cloudNorm=localPhoto ? mainIngredients([...(cloud?.items||[]),...recipeRows(result,this.data.draft).map(r=>r.name)]) :null
  const disjointConflict=Boolean(localPhoto&&bothFood&&cloud.name!==local.name&&
   (cloud.tentative||(localNorm?.size&&cloudNorm?.size&&![...cloudNorm].some(n=>localNorm.has(n)))))
  const allowCloudRows=!result?.subject||(cloud?.kind===FOOD&&!disjointConflict)
  if (allowCloudRows) {
   const tofu=local?.items?.includes('豆腐')&&result?.engine==='mobileclip'
   for (const row of recipeRows(result,this.data.draft)) {
    if (!tofu||!['豆腐干','豆干','冻豆腐'].includes(row.name)) add({ ...row,source:'云端识别' })
   }
   if (cloud) this.suggestedIngredients(cloud).forEach(row=>add({ ...row,source:'云端识别' }))
  }
  return { subject,localPhoto,dishPicks }
 },
 async processCapture(photo,{ precomputedLocal=false }={}) {
  const draft=this.captureDraft
  const fridge=this.data.editorTarget==='fridge'
  if (fridge&&!this.data.editingFridgeName) return this.processFridgeCapture(photo,{ precomputedLocal })
  const scan=!fridge&&!this.data.editingDishId
   ? (draft.recipeScan={
    started:draft.started??Date.now(),text:'',
    ...(precomputedLocal&&draft.dishMatch ? { localTiming:'本机快识 · ' + photoDuration(draft.started??Date.now()) } :{})
   }) :null
  const current=()=>draft===this.captureDraft&&!draft.skipAnalysis&&(!scan||draft.recipeScan===scan)
  if (!precomputedLocal) {
   this.setData({ processingPhoto:true,photoTiming:scan ? '正在本机识别，云端同步抠图和识别…' :'正在云端抠图…' })
  }
  const local=scan&&!precomputedLocal ? this.scanLocalPhoto(photo,scan) :null
  let status,ref
  try {
   ref=await this.cutoutCapture(photo)
   status=draft.cutout===false ? '照片已上传' :'云端抠图完成'
  } catch (_) {
   status='抠图暂不可用，可重拍或保存时重试'
  }
  if (!current()) return
  if (!scan) return this.setData({ processingPhoto:false,photoTiming:status })
  scan.cloudDone=true
  const show=finished=>{
   if (draft.table) return
   const suggestions=this.dishSuggestions(draft.dishMatch,draft.analysis)
   const found=suggestions.subject||suggestions.dishPicks.length
   if (!found&&!finished) return this.setData({ photoTiming:'正在本机识别 · ' + status })
   const timing=suggestions.localPhoto ? (scan.localTiming||'本机识别') :found ? '云端识别 · ' + photoDuration(scan.started) :'未看清菜品，可手动填写或重拍'
   this.setData({ ...suggestions,processingPhoto:false,photoTiming:timing + ' · ' + status },
    ()=>{
     if (found) this.markFirstResult?.(draft)
     if (!suggestions.localPhoto&&found&&!draft.cloudShown) {
      draft.cloudShown=Date.now()
      this.showPhotoTimes?.(draft)
     }
    })
  }
  if (this.photoScan) show(false)
  if (local) await local
  if (!current()) return
  if (draft.table) { draft.recipeScan=null; return }
  if (ref&&!draft.analysis&&(!draft.dishMatch||scan.requested)) {
   this.setData({ photoTiming:'正在云端识别 · ' + status })
   try {
    if (scan.requested) scan.text=recipeText(this.data.draft)
    const result=await analyze(ref,'recipe',scan.text)
    if (!current()) return
    draft.analysis=result
    draft.analysisText=scan.text
   } catch (_) {   }
   if (!current()) return
  }
  show(true)
  draft.recipeScan=null
 },
 stopDishAnalysis({ manual=true }={}) {
  this.dishAnalysis=null
  const draft=this.captureDraft
  if (draft) draft.tap=draft.pendingCloudPreview=draft.previewGuard=null
  if (manual&&draft&&this.data.editorTarget!=='fridge') {
   draft.manual=true
   if (draft.photoEncoding) this.setData({ photoTiming:'' })
  }
  if (this.data.editorTarget!=='fridge'&&(draft?.recipeScan||this.photoScan)) {
   const photoTiming=draft?.recipeScan?.localTiming||''
   if (draft) draft.recipeScan=null
   this.stopPhotoScan()
   this.setData({ processingPhoto:false,photoTiming })
  }
  if (this.data.supplementing) this.setData({ supplementing:false })
 },
 async previewCloudDish(event,checkScene=false) {
  const session=this.captureDraft
  const d=this.data
  // scanLocalPhoto clears the queue entry before calling back here.
  if (session?.previewGuard) {
   const valid=session.previewGuard()
   session.pendingCloudPreview=session.previewGuard=null
   if (!valid) return this.setData({ supplementing:false })
  }
  if ((!session?.nameOnly&&!session?.table)||!d.editor||!d.backendConfigured||d.editorTarget==='fridge'||
    d.editingDishId||d.saving||this.dishAnalysis) return
  const sourcePath=session.focusPath||session.path||session.saved
  if (!sourcePath||(session.table&&!session.focusPath)) return
  const focus=session.focus,tap=session.tap
  const validFocus=()=>this.active!==false&&session.focus===focus&&session.tap===tap&&
   (!focus||(session.focusSeq===focus.seq&&session.focusPath===sourcePath))
  if (!validFocus()) return
  if (d.processingPhoto||this.photoScan) {
   if (focus&&tap!==focus) return
   session.pendingCloudPreview={ seq:session.focusSeq||0 }
   session.previewGuard=validFocus
   this.setData({ supplementing:true,editorMessage:'' })
   return
  }
  const request=this.dishAnalysis={}
  const current=()=>request===this.dishAnalysis&&session===this.captureDraft&&this.data.editor&&validFocus()
  this.setData({ supplementing:true,editorMessage:'' })
  try {
   if (checkScene) {
    await this.scanLocalPhoto(sourcePath)
    if (!current()||session.table) return
   }
   const started=Date.now()
   const result=session.previewResult||await media.previewRecipe(sourcePath,current)
   if (!current()) return
   if (!session.previewResult) session.previewTiming=photoDuration(started)
   session.previewResult=result
   const suggestions=this.dishSuggestions(session.dishMatch,result)
   const found=suggestions.subject||suggestions.dishPicks.length
   const hasCloud=recipeSubject(result?.subject)||recipeRows(result,d.draft).length
   this.setData({
    ...(found ? suggestions :{}),previewChecked:true,
    photoTiming:found&&!hasCloud ? '云端无明确结果，保留本机建议' :
     found ? (suggestions.localPhoto ? '云端核对后保留本机建议' :'云端识别') + ' · ' + session.previewTiming :'这张图没有明确结果，可手动填写或换个角度'
   },()=>{
    if (session!==this.captureDraft||focus!==session.focus||!found) return
    if (focus) {
     if (hasCloud) focus.cloudMs=Date.now() - started
    } else {
     this.markFirstResult(session)
     if (hasCloud&&!session.cloudShown) session.cloudShown=Date.now()
    }
    this.showPhotoTimes(session)
   })
  } catch (_) {
   if (current()) {
    this.setData({ editorMessage:'云端快识暂不可用，仍可使用本机识别。' })
    if (!checkScene&&!d.subject&&!session.table) await this.scanLocalPhoto(sourcePath)
   }
  } finally {
   if (current()) this.stopDishAnalysis()
   else if (this.dishAnalysis===request&&session===this.captureDraft) {
    this.dishAnalysis=null
    this.setData({ supplementing:false })
   }
  }
 },
 async analyzeDishPhoto() {
  const { draft,photo,photoRef,editorTarget,backendConfigured }=this.data
  if (editorTarget==='fridge'||this.data.saving||this.data.analyzing||this.dishAnalysis||(!photo&&!photoRef)) return
  const session=this.captureDraft
  if (session?.table) return
  if (session?.recipeScan) {
   session.recipeScan.requested=true
   return
  }
  if (this.photoScan) return
  if (session?.nameOnly||!backendConfigured) return this.scanLocalPhoto(session?.path||photo,null,true)
  const request=this.dishAnalysis={}
  const current=()=>request===this.dishAnalysis&&session===this.captureDraft&&this.data.editor
  this.setData({ supplementing:true,editorMessage:'' })
  try {
   let ref=photoRef
   if (!ref&&session) ref=await this.cutoutCapture(session.path||session.saved)
   if (!current()) return
   const text=recipeText(draft)
   const result=session?.analysis&&session.analysisText===text ? session.analysis :await analyze(ref,'recipe',text)
   if (!current()) return
   if (session&&result) {
    session.analysis=result
    session.analysisText=text
   }
   const suggestions=this.dishSuggestions(session?.dishMatch,result)
   if (suggestions.dishPicks.length||suggestions.subject) {
    this.setData({ ...suggestions,editorMessage:suggestions.dishPicks.length ? '' :'没有新的食材候选。' })
    return
   }
  } catch (_) {
   if (!current()) return
  } finally {
   if (current()) this.setData({ supplementing:false })
   if (this.dishAnalysis===request) this.dishAnalysis=null
  }
  if (session===this.captureDraft&&this.data.editor&&!this.data.saving&&!this.data.dishPicks.length) {
   if (!session||this.data.editingDishId) return this.scanLocalPhoto(session?.path||photo,null,true)
   this.setData({ editorMessage:'没有新的食材候选，可手动添加或重拍。' })
  }
 },
 useFridgeSubject(event) {
  const { subject,fridgeText,fridgeBusy,editingFridgeName }=this.data
  if (fridgeBusy||editingFridgeName||fridgeText.trim()||!subject?.name||subject.kind==='宠物') return
  const choice=event?.currentTarget?.dataset?.food
  const row=this.data.fridgeCandidates?.[0]||subject
  const draft=this.captureDraft
  if (row.status==='review'||(choice&&!subject.alternatives?.includes(choice))||
    (subject.kind===FOOD&&(row.category===HOUSE||(subject.tentative&&
     (draft?.fridgeScan||draft?.photoEncoding||draft?.household?.size))))) return
  const name=choice||row.name
  if (subject.kind===HOUSE||row.category===HOUSE) {
   rememberHousehold(this.captureDraft||{},{ subject:{ name,kind:HOUSE } },this)
  }
  const quantity=row.amount ? ' ' + row.amount + (row.unit||'') :''
  this.setData({ fridgeText:name + quantity,fridgeMessage:'' })
  this.dismissSubject()
 },
 replaceFridgeCandidate(event) {
  const { fridgeCandidates,fridgeAlternatives,fridgeBusy }=this.data
  const index=Number(event.currentTarget.dataset.index)
  if (fridgeBusy||fridgeCandidates.length!==1||!fridgeAlternatives[index]) return
  this.keepFridgeEdits()
  const alternatives=fridgeAlternatives.slice()
  const [choice]=alternatives.splice(index,1,fridgeCandidates[0])
  this.setData({ fridgeCandidates:[choice],fridgeAlternatives:alternatives,subject:null,fridgeMessage:'' })
 },
 editFridgeCandidate(event) {
  const { index,field }=event.currentTarget.dataset
  const rows=this.data.fridgeCandidates.slice()
  if (this.data.fridgeBusy||!rows[index]||!['name','amount','unit'].includes(field)) return
  this.keepFridgeEdits()
  const value=event.detail.value
  rows[index]={ ...rows[index],[field]:value }
  if (field==='name') rows[index].category=review.category(value)
  this.setData({ fridgeCandidates:rows,fridgeAlternatives:[],subject:null,fridgeMessage:'' })
 },
 removeFridgeCandidate(event) {
  if (this.data.fridgeBusy) return
  this.keepFridgeEdits()
  const index=Number(event.currentTarget.dataset.index)
  this.setData({ fridgeCandidates:this.data.fridgeCandidates.filter((_,i)=>i!==index),fridgeAlternatives:[],subject:null })
 }
}
module.exports={ captureModeData,captureModeControls,candidates,photoDuration,recipeSubject,retainedHousehold }
