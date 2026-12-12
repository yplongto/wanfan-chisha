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
  return { ...example, data:{...example.data,editor:true,editorTarget:'fridge',fridgePhotoRef:ref},
    captureDraft:{views:['full','left','right']}, setData(p){Object.assign(this.data,p)},
    canEditActiveMenu:()=>true,requireMenuEditor:()=>true }
}
const event = (index,field,value) => ({currentTarget:{dataset:{index,field}},detail:{value}})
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
test('two additional serial requests, edited amount retained on partial failure, only selected saved',async()=>{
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
  }
})
