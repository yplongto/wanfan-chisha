const test = require('node:test')
const assert = require('node:assert/strict')
const api = require('../miniprogram/utils/backend-client')
const media = require('../miniprogram/utils/media-sync')
const review = require('../miniprogram/utils/photo-review')
const { recipeSubject } = require('../miniprogram/utils/capture-mode')

let page
global.Page = handlers => { page = handlers }
require('../miniprogram/pages/index/index')
delete global.Page

const ref = 'collab-media://m_abcdabcdabcdabcd'
const dish = { name: '番茄炒蛋', kind: '食物', source: 'dish', items: ['番茄', '鸡蛋'] }
const tick = () => new Promise(resolve => setImmediate(resolve))
const event = (dataset, value) => ({ currentTarget: { dataset }, detail: { value } })
function deferred() {
  let resolve
  const promise = new Promise(done => { resolve = done })
  return { promise, resolve }
}

function setup(t, local, result) {
  global.wx = {
    compressImage: ({ src, success }) => success({ tempFilePath: src }),
    getFileSystemManager: () => ({ readFileSync: () => '/9j/AAAA', unlink() {} })
  }
  const p = {
    ...page,
    data: { ...structuredClone(page.data), editor: true, editorTarget: 'recipes', backendConfigured: true, deviceOnly: false },
    setData(patch, done) {
      for (const [key, value] of Object.entries(patch)) {
        if (key.startsWith('draft.')) this.data.draft[key.slice(6)] = value
        else this.data[key] = value
      }
      done?.()
    }
  }
  t.after(() => { p.releaseCapture(); delete global.wx })
  t.mock.method(api, 'isConfigured', () => true)
  t.mock.method(media, 'resolveMediaRef', async () => 'preview.png')
  const scan = t.mock.method(review, 'subject', async () => local)
  const upload = t.mock.method(api, 'uploadCollabMedia', async () => ({ ref, cutout: true, ...await result }))
  const analyze = t.mock.method(api, 'analyzeCollabPhoto', async () => ({ ingredients: ['青椒'] }))
  const capture = () => p.captureImage(({ success }) => success('wxfile://tmp_dish.jpg'))
  return { p, capture, scan, upload, analyze }
}

test('household filters preserve the titles and ingredients of the local dish catalog', () => {
  const { rows } = require('../miniprogram/vision/quick-data').dishes
  for (const [name, items] of rows) {
    const match = recipeSubject({ name, items, source: 'dish', kind: '食物' }, true)
    assert.equal(match?.name, name)
    assert.deepEqual(match.items, items)
  }
})

test('a single recipe upload supplements a local match without repeating a scan or promoting any ingredient to the title', async t => {
  const cloud = deferred()
  const { p, capture, scan, upload, analyze } = setup(t, dish, cloud.promise)
  const pending = capture()
  await tick()
  assert.equal(p.data.subject.name, dish.name)
  assert.deepEqual(p.data.dishPicks.map(row => row.name), dish.items)
  assert.ok(!p.data.processingPhoto && !p.data.photoRef)
  await p.analyzeDishPhoto()
  cloud.resolve({ engine: 'dish', subject: { ...dish, name: '西红柿炒鸡蛋' }, ingredients: ['西红柿', '小葱', '猫', '杯子'] })
  await pending
  await p.analyzeDishPhoto()
  assert.equal(p.data.subject.name, dish.name)
  assert.deepEqual(p.data.subject.alternatives, ['西红柿炒鸡蛋'])
  assert.deepEqual(p.data.dishPicks.map(row => row.name), [...dish.items, '小葱'])
  assert.deepEqual(p.data.draft.ingredients, [])
  assert.equal(p.data.draft.title, '')
  assert.equal(scan.mock.callCount(), 1)
  assert.equal(upload.mock.callCount(), 1)
  assert.deepEqual(upload.mock.calls[0].arguments[0], {
    mime: 'image/jpeg', remove_bg: true, photo_flow: 2, data_base64: '/9j/AAAA'
  })
  assert.equal(analyze.mock.callCount(), 0)
})

test('a tentative subject-only response offers distinct titles and a confirmed alternative wins over a delayed local match', async t => {
  const local = deferred()
  const subject = { name: dish.name, kind: '食物', source: 'semantic', tentative: true, alternatives: ['番茄炒蛋', ' 番茄蛋汤 ', '番茄蛋汤', '水杯', null] }
  const { p, capture, analyze } = setup(t, local.promise, { subject })
  const pending = capture()
  await tick()
  assert.equal(p.data.subject.tentative, true)
  assert.deepEqual(p.data.subject.alternatives, ['番茄蛋汤'])
  assert.deepEqual(p.data.dishPicks, [], 'an uncertain dish title is not itself an ingredient')
  p.useSubject(event({ food: '未提供的候选' }))
  assert.equal(p.data.draft.title, '')
  p.useSubject(event({ food: '番茄蛋汤' }))
  local.resolve(dish)
  await pending
  assert.equal(p.data.draft.title, '番茄蛋汤')
  assert.deepEqual(p.data.dishPicks, [])
  assert.equal(analyze.mock.callCount(), 0)
})

test('an untouched cloud preview is supplemented by the later local match, while an upload failure keeps the local result', async t => {
  const local = deferred()
  const { p, capture, scan, upload, analyze } = setup(t, local.promise, { engine: 'dish', ingredients: ['葱花'] })
  const pending = capture()
  await tick()
  assert.deepEqual(p.data.dishPicks.map(row => row.name), ['小葱'])
  local.resolve(dish)
  await pending
  assert.equal(p.data.subject.name, dish.name)
  assert.deepEqual(p.data.dishPicks.map(row => row.name), [...dish.items, '小葱'])
  upload.mock.mockImplementationOnce(async () => { throw Error('offline') })
  await capture()
  assert.equal(p.data.photoRef, '')
  assert.match(p.data.photoTiming, /本机识别.*保存时重试/)
  assert.deepEqual(p.data.dishPicks.map(row => row.name), dish.items)
  assert.equal(scan.mock.callCount(), 2)
  assert.equal(analyze.mock.callCount(), 0)
})

test('ID-only legacy upload falls back once after a local miss, with no second decode or analysis on unchanged text', async t => {
  const { p, capture, scan, analyze } = setup(t, null, {})
  await capture()
  assert.equal(p.data.subject, null)
  assert.deepEqual(p.data.dishPicks.map(row => row.name), ['青椒'])
  await p.analyzeDishPhoto()
  assert.equal(scan.mock.callCount(), 1)
  assert.deepEqual(analyze.mock.calls.map(call => call.arguments[0]), [{ media_id: 'm_abcdabcdabcdabcd', mode: 'recipe', text: '' }])
})

for (const action of ['editDraft', 'dismissSubject', 'closeEditor', 'retakePhoto', 'removePhoto']) {
  test(action + ' invalidates both pending recipe suggestions', async t => {
    const local = deferred(), remote = deferred()
    const { p, capture, analyze } = setup(t, local.promise, remote.promise)
    const pending = capture()
    await tick()
    p[action](event({ field: 'title' }, '手写菜名'))
    local.resolve(dish)
    remote.resolve({ subject: dish, ingredients: ['鸡蛋'] })
    await pending
    assert.equal(p.data.subject, null)
    assert.equal(p.data.draft.title, action === 'editDraft' ? '手写菜名' : '')
    assert.deepEqual(p.data.dishPicks, [])
    assert.equal(p.data.processingPhoto, false)
    assert.equal(analyze.mock.callCount(), 0)
  })
}

test('non-food, invalid subjects and weak visual guesses cannot seed the recipe', async t => {
  const { p, capture, upload, analyze } = setup(t, null, {})
  for (const [name, kind] of [['猫', '宠物'], ['杯子', '生活用品']]) {
    upload.mock.mockImplementationOnce(async () => ({ ref, subject: { ...dish, name, kind, source: 'semantic' }, ingredients: ['鸡蛋'] }))
    await capture()
    assert.equal(p.data.subject.kind, kind)
    p.useSubject()
    assert.equal(p.data.draft.title, '')
    assert.deepEqual(p.data.dishPicks, [])
  }
  for (const result of [
    { engine: 'fallback', ingredients: ['番茄'] },
    { engine: 'mobileclip', ingredients: [{ name: '青菜', confidence: .17 }, { name: '小白', kind: '宠物' }] },
    { subject: { ...dish, source: 'unknown' }, ingredients: [] }
  ]) {
    upload.mock.mockImplementationOnce(async () => ({ ref, ...result }))
    await capture()
    assert.equal(p.data.subject, null)
    assert.deepEqual(p.data.dishPicks, [])
    assert.match(p.data.photoTiming, /手动填写/)
  }
  assert.equal(analyze.mock.callCount(), 0)
})

test('cloud food prediction always upgrades a local semantic guess while preserving the local guess as an alternative', async t => {
  const { p, capture } = setup(t,
    { name: '羊肉串', kind: '食物', source: 'semantic', tentative: false, items: ['羊肉'] },
    { engine: 'dish', subject: { name: '蔬菜沙拉', kind: '食物', source: 'semantic', tentative: false, alternatives: ['凉拌菜'], items: [] } }
  )
  await capture()
  assert.equal(p.data.subject.name, '蔬菜沙拉')
  assert.equal(p.data.localPhoto, false)
  assert.ok(p.data.subject.alternatives.includes('羊肉串'))
})

test('closing the editor during focused table preview prevents transmission', async t => {
  const { p } = setup(t, null, {})
  p.captureDraft = { path: 'wxfile://tmp_dish.jpg', table: true, focusPath: 'wxfile://tmp_crop.jpg' }
  const preview = t.mock.method(api, 'previewRecipe', async () => ({ subject: dish }))
  let image
  wx.createOffscreenCanvas = () => ({
    createImage: () => (image = { width: 1200, height: 600 }),
    getContext: () => ({ drawImage() {} }),
    toDataURL: () => 'data:image/jpeg;base64,/9j/AAAA'
  })
  const pending = p.previewCloudDish()
  p.closeEditor()
  image.onload()
  await pending
  assert.equal(preview.mock.callCount(), 0)
  assert.equal(p.data.subject, null)
})

test('unified default mode has no 3-mode selector and always pairs local preview with cloud cutout', async t => {
  const { p, capture, upload, scan } = setup(t, null, { engine: 'dish', subject: dish })
  assert.equal(p.changePhotoMode, undefined)
  assert.equal(p.data.deviceOnly, false)
  await capture()
  assert.equal(p.data.subject.name, dish.name)
  assert.equal(scan.mock.callCount(), 1)
  assert.equal(upload.mock.callCount(), 1)
})

test('a clear plated meal supersedes the plate, but not an unrelated object or pet', async t => {
  const { p } = setup(t, null, {})
  const bowl = { name: '碗', kind: '生活用品', source: 'semantic' }
  const cloud = { engine: 'mobileclip', subject: { ...dish, source: 'semantic' } }
  assert.equal(p.dishSuggestions(bowl, cloud).subject.name, dish.name)
  for (const other of [{ ...bowl, name: '相机' }, { ...bowl, name: '猫', kind: '宠物' }]) {
    const result = p.dishSuggestions(other, cloud)
    assert.equal(result.subject, other)
    assert.deepEqual(result.dishPicks, [])
  }
  cloud.subject.tentative = true
  assert.equal(p.dishSuggestions(bowl, cloud).subject, bowl)
})

test('an exact local recipe-memory match stays primary while offering a conflicting cloud guess as first alternative', async t => {
  const { p, capture } = setup(t, dish, {
    subject: { ...dish, name: '青椒肉丝', tentative: true, items: ['猪肉'] },
    ingredients: [{ name: '猪肉' }]
  })
  await capture()
  assert.equal(p.data.subject.name, dish.name)
  assert.equal(p.data.subject.alternatives[0], '青椒肉丝')
  assert.deepEqual(p.data.dishPicks.map(i => i.name), dish.items)
})
