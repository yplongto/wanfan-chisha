const assert = require('node:assert/strict')
const test = require('node:test')
const review = require('../miniprogram/utils/photo-review')
const api = require('../miniprogram/utils/backend-client')
const label = {engine:'ocr', ingredients:[{name:'花生酱',amount:340,unit:'克',confidence:.94}]}
const fruit = {engine:'mobileclip',ingredients:[{name:'西红柿',confidence:.255},{name:'苹果',confidence:.21},{name:'菠菜',confidence:.175}]}
const ref = 'collab-media://m_0123456789abcdef'
global.Page = page => { global.example = page }
require('../miniprogram/pages/index/index')
function makePage() {
  return { ...example, data:{...example.data,editor:true,photoOnline:true,editorTarget:'fridge',fridgePhotoRef:ref},
    captureDraft:{views:['full','left','right']}, setData(p){Object.assign(this.data,p)},
    canEditActiveMenu:()=>true,requireMenuEditor:()=>true }
}
const event = (index,field,value) => ({currentTarget:{dataset:{index,field}},detail:{value}})
test('an inference deadline never triggers a second request against the saved cover', async t => {
  const ask = t.mock.method(api, 'analyzeCollabPhoto', async () => { throw Error('后端请求超时。') })
  await assert.rejects(review.analyze({views:['full']},ref,'fridge','',false,()=>true), /超时/)
  assert.equal(ask.mock.callCount(),1)
})
test('OCR details survive a duplicate crop without adding weights', () => {
  const [row] = review.summarize([label,label,fruit])
  assert.equal(row.amount,340)
  assert.equal(row.source,'包装文字')
  assert.equal(row.selected,true)
  assert.equal(review.describe(row.name).kind,'调味品')
})
test('discard color guesses and weak matches, normalize aliases and leave alternatives unchecked', () => {
  assert.deepEqual(review.summarize([{...fruit,engine:'fallback'}]),[])
  const items = review.summarize([fruit])
  assert.deepEqual(items.map(x=>[x.name,x.selected]),[['番茄',true],['苹果',false]])
  assert.ok(review.pairings(items).some(x=>x.title.includes('番茄')))
})
test('fallback to media ID, ignore cancelled requests', async () => {
  const asked = []
  api.analyzeCollabPhoto = async body => {asked.push(body); if(body.data_base64) throw Error('offline');return label}
  const out = await review.analyze({views:['full']}, ref,'fridge','',false,()=>true)
  assert.equal(out.items[0].name,'花生酱')
  assert.equal(asked[1].media_id,ref.split('//')[1])
  assert.equal(await review.analyze({views:['full']},ref,'fridge','',false,()=>false),null)
  assert.equal(asked.length,3)
})
test('two additional requests, edited amount retained on partial failure, only selected saved',async()=>{
  api.isConfigured=()=>true
  const calls=[]
  api.analyzeCollabPhoto=async body=>{
    calls.push(body.data_base64)
    if(body.data_base64==='right')throw Error('timeout')
    return body.data_base64==='full'?label:fruit
  }
  const p=makePage()
  await p.identifyFridgePhoto()
  assert.equal(p.data.scanMore,true)
  p.editFridgeCandidate(event(0,'amount','120'))
  await p.identifyFridgePhoto({currentTarget:{dataset:{scan:'regions'}}})
  assert.deepEqual(calls,['full','left','right'])
  assert.match(p.data.fridgeMessage,/部分区域/)
  assert.equal(p.data.fridgeCandidates[0].amount,'120')
  assert.equal(p.data.scanCount,1)
  p.toggleCandidate(event(2))
  assert.equal(p.data.scanCount,2)
  let saved
  p.addFridgeItems=async rows=>{saved=rows;return false}
  await p.saveFridgeCapture()
  assert.deepEqual(saved.map(row=>[row.name,row.amount]),[['花生酱',120],['苹果',null]])
  p.editFridgeCandidate(event(0,'amount','0'))
  await p.saveFridgeCapture()
  assert.match(p.data.fridgeMessage,/有效/)
})
test('late response after retake is discarded',async()=>{
  const p=makePage()
  api.analyzeCollabPhoto=async()=>{p.captureDraft={};return label}
  await p.identifyFridgePhoto()
  assert.deepEqual(p.data.fridgeCandidates,[])
})
test('canvas encodes full frame and overlapping views below the gateway limit',async()=>{
  for(const [width,height] of [[1024,768],[768,1024]]){
    const calls=[]
    global.wx={createOffscreenCanvas:()=>({
      createImage:()=>({width,height,set src(v){this.onload()}}),
      getContext:()=>({fillRect(){},drawImage(...args){calls.push(args.slice(1,5))}}),
      toDataURL:(type,q)=>'data:image/jpeg;base64,/9j/'+ 'a'.repeat(q>.8?81000:7000)
    })}
    const views=await review.makeViews('tmp')
    assert.equal(views.length,3)
    assert.ok(views.every(v=>v.length<=76000))
    assert.deepEqual(calls[0],[0,0,width,height])
    assert.ok(calls.at(-1)[width>height?0:1]>0)
    calls.length=0
    assert.deepEqual(await review.makeViews('tmp', false), [views[0]])
    assert.deepEqual(calls, [[0,0,width,height],[0,0,width,height]])
  }
})

test('one crop is one vote, even for aliases and duplicate detections',()=>{
  const weak = {name:'番茄',confidence:.20}
  const [row] = review.summarize([{engine:'mobileclip',ingredients:[weak,{...weak,name:'西红柿'}]}])
  assert.equal(row.selected,false)
  assert.equal(row.source,'外观推测')
  const ocr = review.summarize([{engine:'ocr',ingredients:[{name:'花生酱',confidence:.95},...label.ingredients]}])
  assert.equal(ocr[0].amount,340)
})
test('local classifier uses the verified MobileNet graph and normalizes output',()=>{
  const model = require('../miniprogram/vision/weights')
  const raw = Buffer.from(model.bytes,'base64')
  const hash = require('node:crypto').createHash('sha1').update('blob '+raw.length+'\0').update(raw).digest('hex')
  assert.equal(hash,'9e1cfe5f512774a651ce19aab416789463b69665')
  global.wx={base64ToArrayBuffer:s=>Uint8Array.from(Buffer.from(s,'base64')).buffer}
  const image = new Uint8Array(160*160*4)
  const probs = require('../miniprogram/vision/mobile').infer(image)
  assert.equal(probs.length,1001)
  assert.ok(Math.abs(probs.reduce((a,b)=>a+b)-1)<1e-6)
})
test('group cat classes, reject diffuse matches and require visual evidence for a thermos',()=>{
  const {describe} = require('../miniprogram/vision/scene')
  const rgba = new Uint8Array(160*160*4)
  for(let i=0;i<rgba.length;i+=4)rgba.set(i<160*32*4?[70,70,70,255]:[225,180,120,255],i)
  const scores = Array(1001).fill(.0001)
  assert.equal(describe(scores,rgba),null)
  scores[282]=.12
  scores[283]=.17
  assert.equal(describe(scores,rgba).name,'橘色猫咪')
  scores[774]=.48
  assert.equal(describe(scores,rgba).name,'瓶罐')
  scores[504]=.07
  assert.equal(describe(scores,rgba).name,'疑似保温杯')
})
test('pets cannot become ingredients via visual guessing, labels stay usable and dismissal restores food search',async()=>{
  const p=makePage()
  p.captureDraft.subject=p.data.subject={kind:'宠物',name:'猫'}
  api.isConfigured=()=>true
  let calls=0
  api.analyzeCollabPhoto=async()=>{calls++;return fruit}
  await p.identifyFridgePhoto()
  assert.equal(calls,0)
  await p.identifyFridgePhoto(event(0))
  assert.deepEqual(p.data.fridgeCandidates,[])
  api.analyzeCollabPhoto=async()=>label
  await p.identifyFridgePhoto(event(0))
  assert.equal(p.data.fridgeCandidates[0].name,'花生酱')
  p.dismissSubject()
  assert.equal(p.captureDraft.subject,null)
  assert.equal(p.data.subject,null)
})
test('dish photo suggestions require confirmation, never overwrite existing ingredients',async()=>{
  const p=makePage()
  Object.assign(p.data,{editorTarget:'menu',photoRef:ref,draft:{title:'家常菜',notes:'',ingredients:[{name:'番茄',amount:2}]}})
  api.isConfigured=()=>true
  api.analyzeCollabPhoto=async()=>fruit
  await p.analyzeDraft()
  assert.equal(p.data.draft.ingredients.length,1)
  assert.deepEqual(p.data.dishPicks.map(x=>x.name),['苹果'])
  p.pickIngredient(event(0))
  assert.equal(p.data['draft.ingredients'][0].amount,2)
  assert.equal(p.data['draft.ingredients'][1].name,'苹果')
  assert.deepEqual(p.data.dishPicks,[])
})
test('replacing a dish photo discards an unfinished result and clears hints',async()=>{
  const p=makePage()
  Object.assign(p.data,{editorTarget:'menu',photoRef:ref,subject:{kind:'食物',name:'苹果'},dishPicks:[{name:'苹果'}]})
  api.isConfigured=()=>true
  api.analyzeCollabPhoto=async()=>{p.releaseCapture();return label}
  await p.analyzeDraft()
  assert.equal(p.data.subject,null)
  assert.deepEqual(p.data.dishPicks,[])
})

test('a saved fridge item renders its category and age after reopening', () => {
  const p = makePage()
  const { fridgeItems } = p.fridgeDateData('2026-12-12', [
    { name:'鸡蛋', storedDate:'2026-12-05', photo:'my-egg.jpg' }
  ])
  assert.equal(fridgeItems[0].category, '蛋奶豆品')
  assert.equal(fridgeItems[0].status, 'review')
})

test('failed fridge upload still displays the on-device result, without food guesses', async t => {
  const p = makePage()
  const media = require('../miniprogram/utils/media-sync')
  t.mock.method(api,'isConfigured',()=>true)
  t.mock.method(media,'preparePhotoForSync',async()=>{ throw Error('无法上传') })
  t.mock.method(review,'subject',async()=>({name:'金色猫咪',kind:'宠物'}))
  let callbacks
  p.captureImage(c=>{callbacks=c})
  await callbacks.success('/tmp/test.jpg')
  assert.equal(p.data.subject?.kind,'宠物')
  assert.equal(p.captureDraft.subject,p.data.subject)
  assert.match(p.data.fridgeMessage,/上传/)
  assert.equal(p.data.fridgePhotoRef,'')
  assert.equal(p.data.fridgeBusy,false)
})

test('visual matches on a bottle cannot turn into inferred yogurt or a dish', async t => {
  const p = makePage()
  p.captureDraft.subject=p.data.subject={name:'疑似保温杯',kind:'生活用品'}
  t.mock.method(api,'isConfigured',()=>true)
  const ask=t.mock.method(api,'analyzeCollabPhoto',async()=>fruit)
  await p.identifyFridgePhoto()
  assert.equal(ask.mock.callCount(),0)
  assert.equal(p.data.fridgeCandidates.length,0)
  await p.identifyFridgePhoto(event(0))
  assert.equal(p.data.fridgeCandidates.length,0)
  assert.doesNotMatch(p.data.fridgeMessage,/没有找到可靠结果/)
})

test('a local food guess is offered unselected if server recognition is inconclusive',async t=>{
  const p=makePage()
  p.captureDraft.subject={kind:'食物',name:'西兰花'}
  t.mock.method(api,'isConfigured',()=>true)
  t.mock.method(api,'analyzeCollabPhoto',async()=>({engine:'fallback',ingredients:[]}))
  await p.identifyFridgePhoto()
  assert.deepEqual(p.data.fridgeCandidates.map(r=>[r.name,r.selected]),[['西兰花',false]])
})

test('recognized condiments keep their package details, daily objects are not dish ingredients',async t=>{
  for (const item of ['火锅底料','芝麻酱','辣椒酱']) assert.equal(review.describe(item).kind,'调味品')
  for (const item of ['保温杯','洗发水','烘焙纸','调料罐']) assert.equal(review.describe(item).kind,'生活用品')
  t.mock.method(api,'analyzeCollabPhoto',async()=>label)
  const out=await review.analyze({subject:{name:'瓶罐',kind:'生活用品'}},ref,'fridge','',false,()=>true)
  assert.equal(out.items[0].amount,340)
})

test('conflicting food guesses require confirmation and do not overwrite a handwritten label', async t=>{
  const p=makePage()
  p.captureDraft.subject={kind:'食物',name:'草莓'}
  p.data.fridgeText='手写备注'
  t.mock.method(api,'isConfigured',()=>true)
  t.mock.method(api,'analyzeCollabPhoto',async()=>fruit)
  await p.identifyFridgePhoto()
  assert.equal(p.data.scanCount,0)
  assert.equal(p.data.fridgeCandidates[0].name,'草莓')
  assert.equal(p.data.fridgeText,'手写备注')
})

test('retaking during offline fallback does not restore the last photo or its label',async t=>{
  const p=makePage()
  t.mock.method(api,'isConfigured',()=>true)
  const media=require('../miniprogram/utils/media-sync')
  t.mock.method(media,'preparePhotoForSync',async()=>{throw Error('上传失败')})
  t.mock.method(review,'subject',async()=>{ p.closeEditor();return {name:'苹果',kind:'食物'} })
  let callbacks
  p.captureImage(c=>{callbacks=c})
  await callbacks.success('/tmp/test.jpg')
  assert.equal(p.data.editor,false)
  assert.ok(!p.data.subject && !p.data.fridgePhoto && !p.data.fridgeMessage)
})

test('a visual tie stays unselected and a weak cleaning-product guess is suppressed',async t=>{
  const result={engine:'mobileclip',ingredients:[
    {name:'青椒',confidence:.26},{name:'红椒',confidence:.253},{name:'洗洁精',confidence:.22}
  ]}
  t.mock.method(api,'analyzeCollabPhoto',async()=>result)
  const {items}=await review.analyze({},ref,'fridge','',false,()=>true)
  assert.deepEqual(items.map(r=>[r.name,r.selected]),[['青椒',false],['红椒',false]])
})

test('a correction replaces a lookalike, clears the guessed unit and survives another scan',async t=>{
  const p=makePage()
  t.mock.method(api,'isConfigured',()=>true)
  t.mock.method(api,'analyzeCollabPhoto',async()=>({engine:'mobileclip',ingredients:[
    {name:'苹果',unit:'个',confidence:.262}
  ]}))
  await p.identifyFridgePhoto()
  assert.equal(p.data.scanCount,0)
  assert.ok(p.data.fridgeCandidates[0].alternatives.includes('番茄'))
  p.correctFridgeCandidate({currentTarget:{dataset:{index:0,name:'番茄'}}})
  await p.identifyFridgePhoto()
  assert.deepEqual(p.data.fridgeCandidates.map(r=>[r.name,r.unit,r.selected]),[['番茄','',true]])
})

function visual(scores) {
  return {engine:'mobileclip',ingredients:Object.entries(scores).map(([name,confidence])=>({name,confidence}))}
}

test('one full frame request without a cover, no retry on empty results even with a cover',async t=>{
  const calls=[]
  t.mock.method(api,'analyzeCollabPhoto',async body=>{
    calls.push(body)
    return {engine:'fallback',ingredients:[]}
  })
  for (const cover of ['', ref]) {
    const out=await review.analyze({views:['full']},cover,'fridge','',false,()=>true)
    assert.deepEqual(out.items,[])
  }
  assert.deepEqual(calls.map(r=>r.data_base64),['full','full'])
  assert.ok(calls.every(r=>!('media_id' in r)))
})

test('a failed full frame without a cover returns the original error for a later retry',async t=>{
  const ask=t.mock.method(api,'analyzeCollabPhoto',async()=>{throw Error('offline')})
  await assert.rejects(review.analyze({views:['full']},'','fridge','',false,()=>true),/offline/)
  await assert.rejects(review.analyze({},'','fridge','',false,()=>true),/照片/)
  assert.equal(ask.mock.callCount(),1)
})

test('a cover completed during a failed full frame can be used for recovery',async t=>{
  const draft={views:['full']}
  const ask=t.mock.method(api,'analyzeCollabPhoto',async body=>{
    if (body.data_base64) {
      draft.ref=ref
      throw Error('full frame failed')
    }
    assert.equal(body.media_id,ref.split('//')[1])
    return label
  })
  const out=await review.analyze(draft,'','fridge','',false,()=>true)
  assert.equal(out.items[0].amount,340)
  assert.equal(ask.mock.callCount(),2)
})

test('regional requests overlap, reuse the full frame and preserve distinct ingredients',async t=>{
  const draft={views:['full','left','right'],primary:visual({番茄:.32,鸡蛋:.26})}
  let finishLeft
  const left=new Promise(resolve=>{finishLeft=resolve})
  const calls=[]
  t.mock.method(api,'analyzeCollabPhoto',body=>{
    calls.push(body.data_base64)
    return body.data_base64==='left'?left:Promise.resolve(visual({牛肉:.29,青椒:.27}))
  })
  const pending=review.analyze(draft,'','fridge','',true,()=>true)
  await Promise.resolve()
  const started=calls.slice()
  finishLeft(visual({西兰花:.3}))
  const {items,failed}=await pending
  assert.deepEqual(started,['left','right'])
  assert.deepEqual(new Set(items.map(x=>x.name)),new Set(['番茄','鸡蛋','西兰花','牛肉','青椒']))
  assert.equal(failed,0)
})

test('overlapping views do not turn weak or competing matches into a selection',()=>{
  const weak=visual({苹果:.20})
  assert.equal(review.summarize([weak,weak])[0].selected,false)
  const repeated=visual({苹果:.27})
  const items=review.summarize([repeated,repeated,visual({番茄:.268})])
  assert.deepEqual(items.map(x=>[x.name,x.selected]),[['苹果',false],['番茄',false]])
})

test('ambiguous produce keeps fresh alternatives without guessing a packaged product',async t=>{
  const bag=visual({榨菜:.290,红薯:.280,土豆:.278,鸡精:.274,冬瓜:.270,宽粉:.265})
  t.mock.method(api,'analyzeCollabPhoto',async()=>bag)
  for (const subject of [null,{kind:'食物',name:'菠萝蜜'}]) {
    const {items}=await review.analyze({views:['full'],subject},'','fridge','',false,()=>true)
    assert.deepEqual(items.map(x=>[x.name,x.selected]),[['红薯',false],['土豆',false]])
  }
  assert.ok(review.summarize([bag,bag]).every(x=>!x.selected))
  const mixed=visual({泡菜:.305,黄瓜:.28,青椒:.27,味精:.267})
  assert.deepEqual(review.summarize([mixed]).map(x=>[x.name,x.selected]),[['黄瓜',false],['青椒',false]])
})

test('ambiguous drinks and container shapes require a label, OCR still wins',async t=>{
  const cup=visual({豆浆:.282,酸奶:.279,冰淇淋:.264,炼乳:.263,调料罐:.248,保温杯:.248})
  const bottle=visual({牛奶:.31,果汁:.30,水杯:.28})
  for (const primary of [cup,bottle]) {
    const result=await review.analyze({primary},'','fridge','',true,()=>true)
    assert.deepEqual(result.items,[])
    assert.match(result.hint,/容器/)
  }
  t.mock.method(api,'analyzeCollabPhoto',async()=>label)
  const out=await review.analyze({primary:cup,views:['full','left','right']},'','fridge','',true,()=>true)
  assert.deepEqual(out.items.map(x=>[x.name,x.amount,x.selected]),[['花生酱',340,true]])
  assert.ok(!out.hint)
  assert.ok(review.summarize([visual({饼干:.29,巧克力:.28,蛋糕:.27})]).length<=1)
})

test('a crop cannot supply the contents of an unlabelled container by appearance',async t=>{
  const p=makePage()
  p.captureDraft.subject={kind:'食物',name:'牛奶'}
  t.mock.method(api,'isConfigured',()=>true)
  t.mock.method(api,'analyzeCollabPhoto',async body=>body.data_base64==='full'
    ?visual({果汁:.31,保温杯:.29}):visual({牛奶:.3}))
  for (const event of [undefined,{currentTarget:{dataset:{scan:'regions'}}}]) {
    await p.identifyFridgePhoto(event)
    assert.deepEqual(p.data.fridgeCandidates,[])
    assert.match(p.data.fridgeMessage,/容器/)
  }
})
