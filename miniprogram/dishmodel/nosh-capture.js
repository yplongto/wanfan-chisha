const { normalizeIngredients } = require('../utils/ingredients')
const { isValidIsoDate, daysUntil, readFridgeText } = require('../utils/fridge')
const { mergeFridgeSafety, pickStrongCat, enrichFridgeRows } = require('../utils/agent-delta')
const { candidates, photoDuration } = require('../utils/capture-mode')
const media = require('../utils/media-sync')
const api = require('../utils/backend-client')
const FOOD = '食物', HOUSE = '生活用品'
let captureSessionSeq = 0

function cleanBox(box) {
 if (!Array.isArray(box) || box.length !== 4 ||
     !Array.from(box).every(n => Number.isFinite(n) && n >= 0 && n <= 1000) ||
     box[2] - box[0] < 40 || box[3] - box[1] < 40) return null
 return box.map(Math.round)
}

function normalizeDetectedItems(result, sessionId = '', cropGen = 0) {
 const seen = new Set()
 const rows = Array.isArray(result?.items) && result.items.some(row => typeof row === 'string' ? row.trim() : row?.name)
  ? result.items : result?.ingredients
 return (Array.isArray(rows) ? rows.slice(0, 40) : []).flatMap((raw, i) => {
  const row = typeof raw === 'string' ? { name: raw } : raw
  if (typeof row?.name !== 'string' || !row.name.trim()) return []
  const [item] = normalizeIngredients([row])
  if (!item) return []
  const baseId = String(row.item_id ?? row.itemId ?? '').trim().slice(0, 80) || 'item-' + i
  let itemId = baseId
  while (seen.has(itemId)) itemId += '-' + i
  seen.add(itemId)
  const expiry = row.expiry_date || row.expiryDate
  const production = row.production_date || row.productionDate
  const ingredients = Array.isArray(row.ingredients)
   ? row.ingredients.slice(0, 8).map(v => typeof v === 'string' ? v.trim().slice(0, 24) : String(v?.name || '').trim().slice(0, 24)).filter(Boolean)
   : []
  const flavor = typeof row.flavor === 'string' ? row.flavor.trim().slice(0, 16) : ''
  const tip = typeof row.tip === 'string' ? row.tip.trim().slice(0, 60) : ''
  return [{
   ...item, itemId, cropGen, ...(sessionId ? { captureSession: sessionId } : {}),
   category: row.category || '', kind: row.kind || '',
   status: row.status || row.rawStatus || '', box: cleanBox(row.box),
   ...(ingredients.length ? { ingredients } : {}),
   ...(flavor ? { flavor } : {}),
   ...(tip ? { tip } : {}),
   expiryDate: isValidIsoDate(expiry) ? expiry : '',
   expirySource: row.expiry_source || row.expirySource || '',
   productionDate: isValidIsoDate(production) ? production : ''
  }]
 })
}

function formatExpiryTag(expiryDate, expirySource, today) {
 if (!isValidIsoDate(expiryDate)) return ''
 const days = daysUntil(expiryDate, today) ?? Infinity
 const label = days < 0 ? '已过期' : days === 0 ? '今天到期' : days <= 7 ? '剩' + days + '天' : expiryDate.slice(5) + '到期'
 return label + (['calculated', 'estimated', 'inferred', 'derived'].includes(expirySource) ? ' · 估算' : '')
}

function layoutItemTags(items, imgW, imgH, viewW, viewH) {
 if (!Array.isArray(items) || ![imgW, imgH, viewW, viewH].every(n => Number.isFinite(n) && n > 0)) return []
 const scale = Math.min(viewW / imgW, viewH / imgH)
 const w = imgW * scale / viewW, h = imgH * scale / viewH
 const clamp = v => Math.max(10, Math.min(90, v))
 const tags = []
 const gap = Math.min(40, Math.max(10, 3200 / viewH))
 for (const item of items) {
  const box = cleanBox(item?.box)
  if (!box) continue
  const left = clamp(50 + ((box[0] + box[2]) / 20 - 50) * w)
  const anchor = clamp(50 + (box[1] / 10 - 50) * h)
  const nearby = tags.filter(t => Math.abs(t.left - left) < 32)
  const choices = [anchor, 10, 90, ...nearby.flatMap(t => [t.top + gap, t.top - gap])].filter(y => y >= 10 && y <= 90)
  // Prefer the nearest free vertical slot. In a dense column maximize clearance.
  const score = y => Math.min(gap, ...nearby.map(t => Math.abs(t.top - y))) * 100 - Math.abs(y - anchor)
  const top = choices.reduce((best, y) => score(y) > score(best) ? y : best)
  tags.push({ itemId: item.itemId, label: item.name, sublabel: item.expiryTag || (item.amount ? item.amount + (item.unit || '') : ''),
   left, top, box, selected: !!item.selected })
 }
 return tags
}

function buildCutoutRequest(mediaId, sourceToken, cutoutMode, box) {
 const subject_box = cleanBox(box)
 if (!subject_box || !['fridge', 'recipe'].includes(cutoutMode) ||
     typeof mediaId !== 'string' || !mediaId.trim() || typeof sourceToken !== 'string' || !sourceToken.trim()) return null
 return { media_id: mediaId, source_token: sourceToken, mode: 'cutout', cutout_mode: cutoutMode, subject_box }
}

function sourceValid(draft) {
 const value = draft.sourceExpiresAt
 const stamp = Number(value) || Date.parse(String(value).replace(/(\.\d{3})\d+/, '$1'))
 return !!(draft.path || draft.saved) && !!draft.sourceToken &&
  (value == null || (stamp < 1e12 ? stamp * 1000 : stamp) > Date.now())
}

function visible(page, draft, manual = false) {
 return page.captureDraft === draft && !draft.table && (!draft.saveFrozen || manual && !page.fridgeCommit) && !page.data.saving &&
  !page.captureSelection && (page.data.editorTarget === 'planner' || (!page.data.roomOffline && (!page.data.room || page.data.room.canEdit !== false) &&
  (page.data.editorTarget !== 'fridge' || !page.data.room || page.data.fridgeStatus !== 'error'))) &&
  draft.current()
}

async function refreshTags(page, draft, size) {
 if (!draft.objects || !visible(page, draft)) return
 if (size?.width && size?.height) draft.originalSize = size
 const seq = draft.layoutSeq = (draft.layoutSeq || 0) + 1
 let rect, info = draft.originalSize
 try {
  const bounds = new Promise(resolve => page.createSelectorQuery().select('.capture-photo-preview').boundingClientRect(resolve).exec())
  const image = info || new Promise(resolve => wx.getImageInfo({ src: draft.path || draft.saved, success: resolve, fail: () => resolve(null) }))
  const measured = await api.photoRequest(Promise.all([bounds, image]), 2000)
  rect = measured[0]
  info = measured[1]
 } catch (_) {}
 if (!visible(page, draft) || seq !== draft.layoutSeq) return
 if (!sourceValid(draft)) return page.setData({ detectedTags: [] })
 // A data URL may have no getImageInfo support. The original's bindload remeasures it.
 const tags = layoutItemTags(draft.objects, info?.width || 1, info?.height || 1, rect?.width || 320, rect?.height || 200)
 page.setData({ detectedTags: tags.map(t => ({ ...t, selected: t.itemId === draft.focusedItem })) })
}

function detachCutout(page, draft, patch = {}) {
 if (!draft || page.data.editorTarget === 'fridge') return patch
 draft.displaySeq = (draft.displaySeq || 0) + 1
 if (!draft.cutoutItemId && !page.data.itemCutting && (!draft.baseRef || draft.ref === draft.baseRef)) return patch
 draft.cutoutItemId = ''
 draft.ref = draft.baseRef || ''
 draft.cloudPath = draft.baseCloudPath || ''
 draft.cutout = draft.baseCutout ?? Boolean(draft.baseCloudPath)
 patch.photoRef = draft.baseRef || ''
 patch.cloudPhoto = Boolean(draft.baseCloudPath && draft.cutout)
 patch.photoTiming = ''
 const view = page.data.showFrameSource ? (draft.path || draft.saved || '') : (draft.baseCloudPath || draft.path || draft.saved || '')
 if (view) patch.photo = view
 return patch
}

function selectItem(page, id) {
 const draft = page.captureDraft
 if (!draft || !visible(page, draft, true) || !page.data.showFrameSource || page.data.itemCutting ||
     !page.data.detectedTags.some(t => t.itemId === id)) return
 const prevFocused = draft.focusedItem
 draft.focusedItem = id
 const patch = { detectedTags: page.data.detectedTags.map(t => ({ ...t, selected: t.itemId === id })) }
 if (page.data.editorTarget !== 'fridge') {
  page.stopDishAnalysis?.({ manual: false })
  page.stopPhotoScan?.()
  draft.dishPicked = true
  draft.dishPickSeq = (draft.dishPickSeq || 0) + 1
  if (prevFocused !== id) {
   draft.displaySeq = (draft.displaySeq || 0) + 1
   if (draft.cutoutItemId && draft.cutoutItemId !== id) detachCutout(page, draft, patch)
  }
  const dish = draft.objects?.find(item => item.itemId === id)
  if (dish?.name) {
   const alts = (draft.objects || []).filter(item => item.itemId !== id && item.name && item.name !== dish.name).map(item => item.name).slice(0, 2)
   const subject = {
    name: dish.name, kind: FOOD, source: 'openai_vision', tentative: false,
    items: dish.ingredients || [],
    ...(alts.length ? { alternatives: alts } : {}),
    ...(dish.flavor ? { flavor: dish.flavor } : {}),
    ...(dish.tip ? { tip: dish.tip } : {})
   }
   const known = new Set((page.data.draft?.ingredients || []).map(row => String(row.name || '').trim()))
   const picks = candidates((dish.ingredients || []).map(name => ({ name })))
    .filter(row => !known.has(row.name) && row.category !== HOUSE)
    .map(row => ({ ...row, source: '云端识别' }))
   patch.subject = subject
   patch.dishPicks = picks
   patch.localPhoto = false
   if (page.autoFilledStepTitle && page.autoFilledStepTitle !== dish.name) {
    patch['draft.steps'] = []
    page.autoFilledStepTitle = ''
   }
   const curTitle = String(page.data.draft?.title || '').trim()
   if (!curTitle || (page.autoFilledTitle && curTitle === page.autoFilledTitle)) {
    patch['draft.title'] = dish.name
    page.autoFilledTitle = dish.name
   }
  }
 }
 page.setData(patch)
}

function updateTag(page, row, remove = false) {
 const draft = page.captureDraft
 if (remove && row && draft) {
  const [norm] = row.name ? normalizeIngredients([row]) : []
  const g = Number.isInteger(row.cropGen) ? row.cropGen : (draft.cropGen || 0)
  for (const nm of new Set([norm?.name, row.origName].filter(Boolean))) {
   if (row.itemId) (draft.removedCandidateIds ||= new Set()).add(g + '\0' + nm + '\0' + row.itemId)
   const otherLeft = (page.data.fridgeCandidates || []).some(r =>
    r !== row && (!row.itemId || r.itemId !== row.itemId) &&
    (Number.isInteger(r.cropGen) ? r.cropGen : (draft.cropGen || 0)) === g &&
    (normalizeIngredients([r])[0]?.name === nm || r.origName === nm))
   if (!otherLeft) (draft.removedCandidateNames ||= new Set()).add(g + '\0' + nm)
  }
 }
 if (!row?.itemId || (draft?.sessionPrefix && row.captureSession !== draft.sessionPrefix) ||
     !draft?.objects?.some(item => item.itemId === row.itemId)) return
 row.expiryTag = formatExpiryTag(row.expiryDate, row.expirySource, page.data.todayKey)
 draft.objects = draft.objects.flatMap(item => item.itemId !== row.itemId ? [item] : remove ? [] : [row])
 if (remove && draft.focusedItem === row.itemId) draft.focusedItem = draft.objects[0]?.itemId
 const tags = page.data.detectedTags.filter(t => !remove || t.itemId !== row.itemId)
 page.setData({ detectedTags: tags.map(t => ({
  ...t, selected: t.itemId === draft.focusedItem,
  ...(t.itemId === row.itemId ? { label: row.name, sublabel: row.expiryTag || (row.amount ? row.amount + row.unit : '') } : {})
 })) })
}

function showRefined(page, draft, result, itemId) {
 const ref = result.refined_ref || (itemId && result.ref)
 const data = result.refined_data_base64 || (itemId && result.data_base64)
 const validRef = media.isMediaRef(ref) && media.isUserMediaRef(ref)
 if (!visible(page, draft, !!itemId) || (!validRef && !data)) return null
 const seq = draft.displaySeq = (draft.displaySeq || 0) + 1
 const fridge = page.data.editorTarget === 'fridge'
 const key = fridge ? 'fridgePhoto' : 'photo'
 const stillActive = () => visible(page, draft, !!itemId) && draft.displaySeq === seq && (!itemId || draft.focusedItem === itemId)
 const commitRef = () => {
  const patch = {}
  if (validRef) {
   if (itemId && fridge) {
    draft.groupRef ||= draft.baseRef
    patch.fridgeCandidates = page.data.fridgeCandidates.map(row =>
     row.itemId === itemId && (!draft.sessionPrefix || row.captureSession === draft.sessionPrefix)
      ? { ...row, photo: ref } : row)
   }
   if (itemId && !fridge) draft.cutoutItemId = itemId
   draft.ref = patch[key + 'Ref'] = ref
  }
  draft.cutout = true
  if (itemId) {
   const target = draft.objects?.find(row => row.itemId === itemId)
   if (target?.name) patch.photoTiming = '已单抠 · ' + target.name
  }
  return patch
 }
 if (!itemId) {
  const patch = commitRef()
  if (Object.keys(patch).length) page.setData(patch)
 }
 const mime = result.refined_mime || result.mime || 'image/png'
 const inline = () => 'data:' + mime + ';base64,' + data
 const path = data ? (validRef ? media.cachePhoto(ref, data, mime, true).catch(inline) : Promise.resolve(inline()))
  : media.resolveMediaRef(ref)
 return path.then(src => {
  let painted = false
  draft.paint(() => {
   if (!src || !stillActive()) return
   const refPatch = itemId ? commitRef() : {}
   draft.cloudPath = src
   if (!itemId) {
    draft.baseCloudPath = src
    draft.baseCutout = true
   }
   draft.localPng ||= page.data.localSticker || draft.png
   draft.png = ''
   const original = !itemId && page.data.showFrameSource
   page.setData({ ...refPatch, localSticker: '', cloudPhoto: true, showFrameSource: !!original, ...(!original ? { [key]: src } : {}) })
   painted = true
  })
  return painted
 }).catch(() => false)
}

async function cutoutItem(page) {
 const draft = page.captureDraft
 if (!draft || !visible(page, draft, true) || !page.data.showFrameSource || page.data.itemCutting || page.data.fridgeBusy) return
 const item = draft.objects?.find(row => row.itemId === draft.focusedItem)
 const mode = page.data.editorTarget === 'fridge' ? 'fridge' : 'recipe'
 const payload = buildCutoutRequest(draft.mediaId, draft.sourceToken, mode, item?.box)
 const expired = () => {
  draft.sourceToken = ''
  draft.objects = null
  page.setData({ detectedTags: [], photoTiming: '原图已过期，请重拍或手动选主体。' })
 }
 if (!sourceValid(draft)) return expired()
 if (!payload) return
 if (mode === 'fridge' && !page.data.fridgeCandidates.some(row =>
  row.itemId === item.itemId && (!draft.sessionPrefix || row.captureSession === draft.sessionPrefix))) {
  return page.setData({ photoTiming: '该物品已不在候选中，请重新选择。' })
 }
 const seq = draft.displaySeq = (draft.displaySeq || 0) + 1
 const current = () => visible(page, draft, true) && seq === draft.displaySeq && draft.focusedItem === item.itemId
 page.setData({ itemCutting: true })
 try {
  if (page.needsSharedEditCheck?.() && !await page.verifySharedEdit(current)) return
  if (!current()) return
  const result = await api.photoRequest(api.analyzeCollabPhoto(payload), 22000)
  if (!current()) return
  const pending = showRefined(page, draft, result, item.itemId)
  if (!pending) return page.setData({ photoTiming: '未抠出此物，请手动选主体。' })
  const painted = await api.photoRequest(pending, 16000).catch(() => false)
  if (!painted) {
   // Invalidate this displaySeq so a slow download resolving after timeout cannot overwrite preview or photoRef.
   draft.displaySeq = (draft.displaySeq || 0) + 1
   if (visible(page, draft, true) && draft.focusedItem === item.itemId) {
    page.setData({ photoTiming: '单抠贴纸加载失败，请重试。' })
   }
  }
 } catch (error) {
  if (current()) {
   draft.displaySeq = (draft.displaySeq || 0) + 1
   if (error.status === 409) expired()
   else page.setData({ photoTiming: '单抠失败，请重试。' })
  }
 } finally {
  if (draft === page.captureDraft) page.setData({ itemCutting: false })
 }
}

function applyAnalysis(page, draft, result) {
 draft.sessionPrefix ||= 'c' + (++captureSessionSeq) + ':'
 const items = normalizeDetectedItems(result, draft.sessionPrefix, draft.cropGen || 0)
 for (const row of items) row.expiryTag = formatExpiryTag(row.expiryDate, row.expirySource, page.data.todayKey)
 if (visible(page, draft)) {
  if (result.refined_ref || result.refined_data_base64) showRefined(page, draft, result)
  const boxed = items.filter(row => row.box && row.kind !== '宠物')
  if (boxed.length >= 2 && sourceValid(draft)) {
   draft.objects = boxed
   draft.focusedItem = boxed[0].itemId
   void refreshTags(page, draft)
  }
 }
 return items
}

function enrichTypedFridgeItems(draft, analysis, candidateRows, typedRows) {
 return enrichFridgeRows(draft, analysis, candidateRows, typedRows)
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
function fridgeResults(result,text,singleSubject,detected) {
 let items=result?.ingredients||result?.items
 if (detected?.length && result?.items?.length) items=detected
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
 if (detected?.length) {
  rows=rows.flatMap(row=>{
   const matches=detected.filter(item=>item.name===row.name&&item.kind!=='宠物')
   return !matches.length ? [row] :matches.map(item=>({
    ...row,...item,category:item.category||row.category,status:row.status||item.status,rowId:item.itemId
   }))
  })
 }
 const split=!result?.items?.length&&visual&&result.engine!=='openai_vision'&&(result.single_subject??singleSubject)
 return { weakVisual,fridgeCandidates:split ? rows.slice(0,1) :rows,fridgeAlternatives:split ? rows.slice(1) :[] }
}
async function finishFridgeCapture({ draft,scope,scan,current,local,result,inlineAnalysis }) {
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
  const { weakVisual,...rows }=fridgeResults(result,scan.text,inlineAnalysis||draft.cutout!==false,draft.detected)
  const isFallbackGuess=result?.engine==='fallback'
  const cloudRow=rows.fridgeCandidates[0]
  const vision=result?.engine==='openai_vision'&&cloudRow&&!result.subject?.tentative&&
   (result.ingredients?.[0]?.confidence??1)>=.7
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
  if (!vision&&this.photoScan&&(isFallbackGuess||(rows.fridgeCandidates.length===1&&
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
  const preferLocal=!vision&&localRow&&(scan.confirmed||weakVisual||moreSpecific||localRow.category===HOUSE)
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
   const tip=result?.tip||result?.subject?.tip
   const cloudTip=!keepLocal&&typeof tip==='string' ? tip.trim().slice(0,100) :''
   const subject=single?.category===HOUSE
    ? { ...single,kind:single.category,...(cloudTip ? { tip:cloudTip } :{}) }
    :null
   this.setData({
    ...rows,subject,localPhoto:Boolean(keepLocal),processingPhoto:false,
    photoTip:cloudTip,photoTiming:keepLocal ? scan.localTiming + '，也可点选云端候选' :cloudTiming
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
}

// All references here are already persisted. Keep one atomic inventory write.
function saveTagged(page, rows, groupRef, opts = {}) {
 const { fridgeText, fridgeStoredDate, fridgeRemark } = page.data
 if (rows.length > 80 || readFridgeText(fridgeText, 81).length > 80) {
  page.setData({ fridgeMessage: '一次最多放入 80 项，请分批录入。' })
  return false
 }
 const remark = fridgeRemark.trim().slice(0, 200)
 return page.changeFridge({
  ...(opts?.fromScan === true ? { fromScan: true } : {}),
  added: rows.map(row => ({
   ...row, storedDate: fridgeStoredDate, photo: row.photo || groupRef, ...(remark ? { remark } : {})
  }))
 })
}

module.exports = {
 saveTagged, enrichTypedFridgeItems,
 normalizeDetectedItems, layoutItemTags, buildCutoutRequest, formatExpiryTag,
 applyAnalysis, finishFridgeCapture, refreshTags, selectItem, cutoutItem, detachCutout, updateTag
}
