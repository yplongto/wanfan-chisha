const { describe }=require('./photo-review')
let shadowPng
function markStickerShadow(png) {
 shadowPng=png
 Promise.resolve().then(()=>{ if (shadowPng===png) shadowPng=null })
}
function stickerData(png) {
 return { localSticker:png || '',stickerHasShadow:!!png && png===shadowPng }
}
let jpegSupportCache=null
function canEncodeJpeg() {
 if (jpegSupportCache===true) return true
 try {
  const canvas=wx.createOffscreenCanvas({ type:'2d',width:2,height:2 })
  const ctx=canvas.getContext('2d')
  const image=ctx.createImageData ? ctx.createImageData(2,2) :ctx.getImageData(0,0,2,2)
  ctx.putImageData(image,0,0)
  jpegSupportCache=canvas.toDataURL('image/jpeg',.76)?.startsWith('data:image/jpeg;base64,/9j/')===true
  return jpegSupportCache
 } catch (_) {
  return false
 }
}
function reusablePreview(stable,recent,now=Date.now()) {
 if (!stable) return false
 const start=stable.started??stable.at
 if (start!=null && (!(now>=start) || now - start > 900)) return false
 const a=stable.sample,b=recent?.sample
 if (!a || !b || a===b) return true
 if (a.length!==768 || b.length!==768) return false
 return sameCenter(a,b)
}
function validFrame(frame) {
 const w=frame?.width,h=frame?.height,d=frame?.data
 return Number.isInteger(w) && Number.isInteger(h) && w > 0 && h > 0 &&
  d?.byteLength===w * h * 4 && (ArrayBuffer.isView(d) || d instanceof ArrayBuffer || Object.prototype.toString.call(d)==='[object ArrayBuffer]')
}
function sameCenter(a,b,frame,full=false) {
 if (!a || a.length!==768) return false
 const w=frame?.width,h=frame?.height
 if (frame!==undefined) {
  if (!validFrame(frame)) return false
  const d=frame.data
  b=ArrayBuffer.isView(d) ? new Uint8Array(d.buffer,d.byteOffset,d.byteLength) :new Uint8Array(d)
 } else if (!b || b.length!==768) {
  return false
 }
 let sum=0,changed=0
 const pad=full ? 0 :5
 for (let y=pad; y < 16 - pad; y++) for (let x=pad; x < 16 - pad; x++) {
  const i=(y * 16 + x) * 3
  const j=frame ? (Math.floor((y + .5) * h / 16) * w + Math.floor((x + .5) * w / 16)) * 4 :i
  const delta=Math.abs(a[i] - b[j]) + Math.abs(a[i + 1] - b[j + 1]) + Math.abs(a[i + 2] - b[j + 2])
  sum += delta
  if (full ? delta > 36 : delta > 90 && ++changed>=3) return false
 }
 return sum < (full ? 768 * 9 :36 * 3 * 12)
}
function verifyPhotoCenter(photo,sample) {
 if (!photo || !sample || sample.length!==768) return Promise.resolve(false)
 if (typeof wx==='undefined' || typeof wx.createOffscreenCanvas!=='function') return Promise.resolve(false)
 try {
  const canvas=wx.createOffscreenCanvas({ type:'2d',width:16,height:16 })
  const ctx=canvas?.getContext?.('2d')
  if (!ctx || typeof canvas.createImage!=='function') return Promise.resolve(false)
  return new Promise(resolve=>{
   const img=canvas.createImage()
   let settled=false
   const timer=setTimeout(()=>done(false),300)
   const done=ok=>{
    if (settled) return
    settled=true
    clearTimeout(timer)
    img.onload=img.onerror=null
    resolve(Boolean(ok))
   }
   img.onload=()=>{
    try {
     ctx.clearRect?.(0,0,16,16)
     const iw=img.width || 16,ih=img.height || 16
     const scale=160 / Math.max(iw,ih)
     const w=Math.round(iw * scale),h=Math.round(ih * scale)
     ctx.drawImage(img,((160 - w) >> 1) / 10,((160 - h) >> 1) / 10,w / 10,h / 10)
     const frame=ctx.getImageData(0,0,16,16)
     done(sameCenter(sample,null,{ width:frame?.width || 16,height:frame?.height || 16,data:frame?.data }))
    } catch (_) { done(false) }
   }
   img.onerror=()=>done(false)
   img.src=photo
  })
 } catch (_) {
  return Promise.resolve(false)
 }
}
function canZoomCamera(page) {
 const d=page.data
 const hasPhoto=d.editorTarget==='fridge' ? Boolean(d.fridgePhoto || d.fridgePhotoRef) :Boolean(d.photo || d.photoRef)
 return page.active && d.editor && !hasPhoto && !d.localSticker && !d.photoEncoding && d.editorMode==='camera' &&
  !d.cameraDenied && !page.captureSelection && !d.fridgeBusy && !d.saving && (!d.room || d.room.canEdit)
}
function wantsPreview(page) {
 const d=page.data
 return canZoomCamera(page) && (d.editorTarget==='fridge' ? !d.editingFridgeName :!d.editingDishId)
}
function zoomStepsFor(maxZoom) {
 if (!Number.isFinite(maxZoom) || maxZoom < 1.5) return []
 const cap=Math.floor(maxZoom * 10) / 10
 if (cap < 2) return [1,1.5]
 const steps=[1,2]
 if (cap>=3) steps.push(3)
 if (cap>=5) steps.push(5)
 return steps
}
const cameraPreview={
 warmupCamera(dish=true) {
  if (typeof wx==='undefined' || !wx.createOffscreenCanvas) return
  if (this._cameraWarmedDish && dish) return
  if (this._cameraWarmed && !dish) return
  this._cameraWarmed=true
  if (dish) this._cameraWarmedDish=true
  if (wx.loadSubpackage) {
   try { wx.loadSubpackage({ name:'vision',fail() {} }) } catch (_) {}
   try { wx.loadSubpackage({ name:'dishmodel',fail() {} }) } catch (_) {}
   try { wx.loadSubpackage({ name:'dishvocab',fail() {} }) } catch (_) {}
  }
  canEncodeJpeg()
  try {
   const head=require('../dishmodel/classifier.js',mod=>{
    try { mod?.warmup?.() } catch (_) {}
   },()=>{})
   try { head?.warmup?.() } catch (_) {}
  } catch (_) {}
  try {
   require('../vision/scene.js',scene=>{
    try { scene?.warmup?.(dish) } catch (_) {}
   },()=>{})
  } catch (_) {}
 },
 applyCameraZoom(rawZoom) {
  const maxZ=Math.max(1,this.data.cameraMaxZoom || 1)
  const zoom=Math.max(1,Math.min(maxZ,Math.round(Number(rawZoom || 1) * 10) / 10))
  if (!Number.isFinite(zoom)) return
  const ctx=wx.createCameraContext?.()
  if (!ctx?.setZoom) return
  const prevZoom=Number(this.data.cameraZoom || 1)
  const wasPending=Boolean(this.zoomPending)
  if (!wasPending) this.lastAppliedZoom=null
  const session=this.cameraSession || 0
  const version=this.zoomVersion=(this.zoomVersion || 0) + 1
  if (this.zoomTimer!=null) clearTimeout(this.zoomTimer)
  this.zoomChanged=zoom!==prevZoom || (wasPending && this.zoomChanged)
  this.zoomPending=true
  this.zoomSettledAt=Date.now()
  if (this.zoomChanged && this.data.cameraHint) {
   this.setData({ cameraHint:'' })
  }
  const settle=actual=>{
   if (session!==(this.cameraSession || 0)) return
   const validActual=Number.isFinite(actual) ? Math.min(maxZ,Math.max(1,actual)) :null
   if (validActual!=null) this.lastAppliedZoom=validActual
   if (version!==this.zoomVersion || !this.zoomPending) return
   if (this.zoomTimer!=null) {
    clearTimeout(this.zoomTimer)
    this.zoomTimer=null
   }
   this.zoomPending=false
   const settledAt=Date.now()
   this.zoomSettledAt=settledAt
   const nextZoom=validActual!=null ? validActual :(this.lastAppliedZoom??prevZoom)
   this.lastAppliedZoom=null
   if (validActual!=null || nextZoom!==Number(this.data.cameraZoom || 1)) {
    this.setData({ cameraZoom:nextZoom })
   }
   if (this.frameWatch && (this.zoomChanged || nextZoom!==prevZoom || this._zoomRestartNeeded)) {
    if (this._pinch && this.frameWatch.tracker?.frame) {
     this._zoomRestartNeeded=true
     return
    }
    this._zoomRestartNeeded=false
    this.stopCameraPreview({ keepPinch:true })
    this.zoomSettledAt=settledAt
    this.onCameraReady()
   }
  }
  this.zoomTimer=setTimeout(()=>settle(),1200)
  try {
   ctx.setZoom({ zoom,success:res=>settle(Number(res?.zoom??zoom)),fail:()=>settle() })
  } catch (_) { settle() }
 },
 setCameraZoom(event) {
  if (!canZoomCamera(this)) return
  const zoom=Number(event?.currentTarget?.dataset?.zoom)
  if (Number.isFinite(zoom)) {
   this._pinch=null
   this.applyCameraZoom(zoom)
  }
 },
 onCameraTouchStart(event) {
  const touches=event?.touches
  if (!touches || touches.length < 2 || !canZoomCamera(this) || (this.data.cameraMaxZoom || 1)<=1.2) return
  const dx=touches[0].clientX - touches[1].clientX
  const dy=touches[0].clientY - touches[1].clientY
  this._pinch={ dist:Math.max(12,Math.hypot(dx,dy)),startZoom:this.data.cameraZoom || 1,lastAt:0 }
 },
 onCameraTouchMove(event) {
  const touches=event?.touches
  const pinch=this._pinch
  if (!pinch || !touches || touches.length < 2 || !canZoomCamera(this)) return
  const now=Date.now()
  if (now - pinch.lastAt < 45) return
  pinch.lastAt=now
  const dx=touches[0].clientX - touches[1].clientX
  const dy=touches[0].clientY - touches[1].clientY
  const ratio=Math.hypot(dx,dy) / pinch.dist
  this.applyCameraZoom(pinch.startZoom * ratio)
 },
 onCameraTouchEnd() {
  this._pinch=null
  if (this._zoomRestartNeeded && !this.zoomPending && this.frameWatch && wantsPreview(this)) {
   this._zoomRestartNeeded=false
   const settledAt=Date.now()
   this.stopCameraPreview({ keepPinch:true })
   this.zoomSettledAt=settledAt
   this.onCameraReady()
  }
 },
 onCameraReady(event) {
  if (event) {
   const rawMax=Number(event.detail?.maxZoom)
   const cameraMaxZoom=Number.isFinite(rawMax) && rawMax > 1 ? Math.min(8,Math.floor(rawMax * 10) / 10) :1
   this._pinch=null
   this._zoomRestartNeeded=false
   this.cameraSession=(this.cameraSession || 0) + 1
   this.lastAppliedZoom=null
   this.zoomVersion=(this.zoomVersion || 0) + 1
   if (this.zoomTimer!=null) {
    clearTimeout(this.zoomTimer)
    this.zoomTimer=null
   }
   this.zoomPending=false
   this.zoomSettledAt=this.frameWatch ? Date.now() :null
   this.setData({ cameraMaxZoom,cameraZoom:1,cameraZoomSteps:zoomStepsFor(cameraMaxZoom) })
  }
  if (this.frameWatch || !wantsPreview(this) || !wx.createCameraContext) return
  const scope=this.fridgeScope
  const target=this.data.editorTarget
  const dish=target!=='fridge'
  const watch=this.frameWatch={ scope,target,jpegReady:canEncodeJpeg() }
  if (watch.jpegReady) {
   const ready=head=>{
    if (this.frameWatch!==watch) return
    watch.recognizeFrozenFrame=head?.recognizeFrozenFrame
    watch.freeze=head?.frozenSnapshot
   }
   try {
    const head=require('../dishmodel/classifier.js',ready,()=>{})
    if (head?.recognizeFrozenFrame) ready(head)
   } catch (_) {}
  }
  if (wx.loadSubpackage && !this._visionSubpkgsRequested) {
   this._visionSubpkgsRequested=true
   try { wx.loadSubpackage({ name:'dishmodel',fail() {} }) } catch (_) {}
   try { wx.loadSubpackage({ name:'dishvocab',fail() {} }) } catch (_) {}
  }
  const active=()=>this.frameWatch===watch && scope===this.fridgeScope && this.data.editorTarget===target && wantsPreview(this)
  const fail=()=>{ if (this.frameWatch===watch) this.stopCameraPreview() }
  try {
   require('../vision/scene.js',scene=>{
    if (!active()) return fail()
    try {
     const camera=wx.createCameraContext()
     if (!camera?.onCameraFrame || !scene.tracking) return fail()
     try { scene.warmup?.(dish) } catch (_) {}
     const track=()=>scene.tracking(scope,name=>{
      if (!active() || this.zoomPending || this._zoomRestartNeeded) return
      const stable=watch.tracker?.current?.()
      watch.initialSig=stable?.qSig
      const match=stable?.match
      const kind=name && (dish ? match?.kind :describe(name).kind)
      const label=name && kind!=='生活用品' && kind!=='宠物' ? name :''
      if (this.data.cameraHint!==label) this.setData({ cameraHint:label })
     },dish,dish ? this.data.recipeLibrary :null)
     const newTracker=()=>{
      const tracker=track()
      if (tracker.grabFresh) {
       const origGrab=tracker.grabFresh.bind(tracker)
       tracker.grabFresh=maxAgeMs=>{
        const fresh=origGrab(maxAgeMs)
        if (fresh) {
         watch.carryFresh=watch.carrySig=null
         return fresh
        }
        const carry=watch.carryFresh
        const limit=maxAgeMs==null ? 180 :maxAgeMs
        const age=Date.now() - carry?.at
        if (carry && watch.carrySig && age>=0 && age<=limit &&
          (this.zoomSettledAt==null || carry.at > this.zoomSettledAt + 120)) return carry
        watch.carryFresh=watch.carrySig=null
        return null
       }
      }
      if (!tracker.snapshot || !tracker.grabFresh || !watch.jpegReady) return tracker
      const snapshot=tracker.snapshot.bind(tracker)
      tracker.snapshot=()=>{
       const stable=snapshot()
       if (stable || !watch.freeze) return stable
       const fresh=tracker.grabFresh(260)
       if (this.zoomSettledAt!=null && !(fresh?.at > this.zoomSettledAt + 120)) return null
       try {
        return watch.freeze(fresh,dish,png=>{
         const draft=this.captureDraft
         if (png && this.active && this.data.editor && draft?.frameAt===fresh.at &&
           !draft.table && !draft.ref && !this.data.showFrameSource && !this.data.localSticker) {
          this.setData(stickerData(png))
         }
        })
       } catch (_) { return null }
      }
      return tracker
     }
     watch.tracker=newTracker()
     watch.listener=camera.onCameraFrame(frame=>{
      if (!active() || this.zoomPending || this._zoomRestartNeeded) return
      if (watch.carryFresh && !sameCenter(watch.carrySig,null,frame,true)) {
       watch.carryFresh=watch.carrySig=null
      }
      if (!validFrame(frame)) return
      const stable=watch.tracker.current?.()
      if (stable) {
       const centerSame=!watch.initialSig || sameCenter(watch.initialSig,null,frame)
       if (!reusablePreview(stable) || !centerSame) {
        const fresh=centerSame && sameCenter(watch.initialSig,null,frame,true) && watch.tracker.grabFresh?.(260)
        const carried=fresh && sameCenter(watch.initialSig,null,fresh.view,true) && fresh
        watch.carryFresh=carried ? { ...carried,verified:false,match:null,remember:null } :null
        watch.carrySig=carried ? watch.initialSig :null
        watch.tracker.stop()
        watch.initialSig=null
        watch.tracker=newTracker()
       }
      }
      watch.tracker.frame(frame)
     })
     watch.listener.start({ fail })
     if (!dish && this.data.fridgeItems?.length) {
      watch.timer=setTimeout(()=>{
       if (!active()) return
       try { scene.indexStock?.(scope,this.data.fridgeItems,active)?.catch(()=>{}) } catch (_) {}
      },650)
     }
    } catch (_) { fail() }
   },fail)
  } catch (_) { fail() }
 },
 stopCameraPreview({ keepPinch=false }={}) {
  if (!keepPinch) {
   this._pinch=null
   this._zoomRestartNeeded=false
   this.cameraSession=(this.cameraSession || 0) + 1
   this.lastAppliedZoom=this.zoomSettledAt=null
   this.zoomChanged=false
   if (this.data.cameraZoom > 1) this.setData({ cameraZoom:1 })
  }
  if (this.zoomTimer!=null) {
   clearTimeout(this.zoomTimer)
   this.zoomTimer=null
  }
  this.zoomPending=false
  const watch=this.frameWatch
  this.frameWatch=null
  if (watch) watch.carryFresh=watch.carrySig=null
  if (watch?.timer!=null) clearTimeout(watch.timer)
  watch?.tracker?.stop()
  try { watch?.listener?.stop() } catch (_) {}
  if (this.data.cameraHint) this.setData({ cameraHint:'' })
 },
 takeNameOnly() {
  const preview=this.frameWatch?.tracker?.current()
  if (!reusablePreview(preview,this.frameWatch?.tracker?.grabFresh?.(260))) return
  if (this.zoomPending || (this.zoomSettledAt!=null && !(preview?.at > this.zoomSettledAt + 120))) return
  const name=preview?.match?.name
  if (!wantsPreview(this) || !name || name!==this.data.cameraHint || this.frameWatch.scope!==this.fridgeScope ||
    this.frameWatch.target!==this.data.editorTarget) return
  if (this.data.editorTarget!=='fridge' && preview.match.source!=='dish' && !preview.match.stable) return
  this.stopCameraPreview()
  this.switchEditorMode({ currentTarget:{ dataset:{ mode:'text' } } })
  if (this.data.editorTarget==='fridge') {
   this.appendFridgePreset({ currentTarget:{ dataset:{ food:name } } })
  } else {
   this.setData({
    ...(!this.data.draft.title.trim() ? { 'draft.title':name } :{}),
    dishPicks:this.suggestedIngredients(preview.match)
   })
  }
 }
}
module.exports={ cameraPreview,zoomStepsFor,markStickerShadow,stickerData,canEncodeJpeg,reusablePreview,sameCenter,verifyPhotoCenter }
