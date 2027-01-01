const test = require('node:test')
const assert = require('node:assert/strict')
const media = require('../miniprogram/utils/media-sync')
const api = require('../miniprogram/utils/backend-client')
const ref = 'collab-media://m_0123456789abcdef'
const path = 'wxfile://tmp_source.jpg'
const jpeg = n => '/9j/' + 'a'.repeat(n - 4)

function camera(t, sizes) {
  const requests = [], removed = []
  const fileSystem = {
    readFileSync: file => jpeg(sizes[file]),
    unlink: ({ filePath }) => removed.push(filePath)
  }
  global.wx = {
    getFileSystemManager: () => fileSystem,
    compressImage: ({ compressedWidth, success }) => success({ tempFilePath: 'wxfile://tmp_' + compressedWidth }),
    cloud: { callContainer(o) {
      requests.push(o)
      o.success({ statusCode: 200, data: { ref } })
    } }
  }
  t.after(() => { delete global.wx })
  return { requests, removed }
}

test('photo fits a single cutout upload, cleans compressed file and retains source', async t => {
  const { requests, removed } = camera(t, { 'wxfile://tmp_800': 74120 })
  assert.equal(await media.preparePhotoForSync(path, true), ref)
  assert.equal(requests.length, 1)
  assert.equal(requests[0].data.data_base64.length, 74120)
  assert.equal(requests[0].data.remove_bg, true)
  assert.ok(!('analyze_mode' in requests[0].data) && !('analyze_text' in requests[0].data))
  assert.equal(requests[0].timeout, 20000)
  assert.deepEqual(removed, ['wxfile://tmp_800'])
})

test('fridge v2 upload accepts legacy inline results and falls back per upload for a bare media ID', async t => {
  const { captureModeControls } = require('../miniprogram/utils/capture-mode')
  const { requests } = camera(t, { 'wxfile://tmp_896': 42000 })
  wx.env = { USER_DATA_PATH: 'wxfile://usr' }
  const files = new Map()
  wx.getFileSystemManager().writeFileSync = (path, data) => files.set(path, data)
  const preview = { ref: 'collab-media://m_bbbbbbbbbbbbbbbb', cutout: true, mime: 'image/png', data_base64: 'iVBORw0KGgo=' }
  const combined = { engine: 'cloud', ingredients: [{ name: '鸡腿肉', amount: 2, unit: '块' }] }
  const replies = [{ ...preview, ...combined }, { ...preview, engine: 'cloud', ingredients: [] }, preview,
    { engine: 'mobileclip', ingredients: ['苹果', '番茄'] }, { ...preview, ingredients: [] },
    { ...preview, engine: 'mobileclip', single_subject: false, ingredients: ['黄瓜', '生菜'] }]
  wx.cloud.callContainer = request => {
    requests.push(request)
    request.success({ statusCode: 200, data: replies.shift() })
  }
  const p = {
    ...captureModeControls, data: { editorTarget: 'fridge', fridgeText: ' 鸡腿肉 ' },
    setData(changes) { Object.assign(this.data, changes) }, scanLocalPhoto: t.mock.fn(), stopPhotoScan: t.mock.fn()
  }
  const capture = async () => {
    p.captureDraft = { path }
    p.data.fridgeCandidates = []
    await p.processCapture(path)
  }
  await capture()
  assert.equal(requests.length, 1)
  assert.equal(requests[0].path, '/api/v1/collab/media')
  assert.deepEqual(requests[0].data, {
    mime: 'image/jpeg', remove_bg: true, photo_flow: 2, data_base64: jpeg(42000)
  })
  assert.equal(p.captureDraft.safetyText, '鸡腿肉')
  assert.equal(p.data.fridgePhotoRef, preview.ref)
  assert.equal(files.get(p.data.fridgePhoto), preview.data_base64)
  assert.equal(p.captureDraft.cutout, true)
  assert.deepEqual(p.data.fridgeCandidates.map(x => [x.name, x.amount, x.unit]), [['鸡腿肉', 2, '块']])
  assert.equal(p.scanLocalPhoto.mock.callCount(), 1)
  await capture()
  assert.equal(requests.length, 2, 'an empty result from a new server must not trigger another cloud analysis')
  assert.equal(p.scanLocalPhoto.mock.callCount(), 2, 'no second local scan on empty upload results')
  await capture()
  assert.equal(requests.length, 4)
  assert.equal(requests[3].path, '/api/v1/collab/analyze-photo')
  assert.deepEqual(requests[3].data, { media_id: preview.ref.slice(15), mode: 'fridge', text: '鸡腿肉' })
  assert.deepEqual(p.data.fridgeCandidates.map(x => x.name), ['苹果'])
  assert.deepEqual(p.data.fridgeAlternatives.map(x => x.name), ['番茄'])
  await capture()
  assert.equal(requests.length, 5, 'an explicit ingredients array is final even without an engine')
  await capture()
  assert.equal(requests.length, 6)
  assert.deepEqual(p.data.fridgeCandidates.map(x => x.name), ['黄瓜', '生菜'])
  assert.deepEqual(p.data.fridgeAlternatives, [])
  assert.equal(p.scanLocalPhoto.mock.callCount(), 5)
})

test('large photos retain exact bytes across chunks, all sharing one upload deadline', async t => {
  const { requests } = camera(t, { 'wxfile://tmp_800': 190000, 'wxfile://tmp_640': 140000, 'wxfile://tmp_512': 150000 })
  t.mock.timers.enable({ apis: ['Date'], now: 1000 })
  const result = { engine: 'cloud', ingredients: ['辣椒'], subject: { name: '辣椒炒肉', kind: '食物', source: 'dish' } }
  wx.cloud.callContainer = o => {
    requests.push(o)
    t.mock.timers.tick(1100)
    const last = o.data.chunk_index === o.data.total_chunks - 1
    o.success({ statusCode: 200, data: last ? { ref, ...result } : {} })
  }
  const onAnalysis = t.mock.fn()
  assert.equal(await media.preparePhotoForSync(path, true, { analyzeMode: 'recipe', analyzeText: '辣椒炒肉', onAnalysis }), ref)
  assert.deepEqual(onAnalysis.mock.calls.map(call => call.arguments), [[result]])
  assert.ok(requests.slice(0, -1).every(({ data }) => !('analyze_mode' in data) && !('analyze_text' in data)))
  assert.equal(requests.at(-1).data.analyze_mode, 'recipe')
  assert.equal(requests.at(-1).data.analyze_text, '辣椒炒肉')
  assert.equal(requests.map(x => x.data.data_base64).join(''), jpeg(190000))
  assert.ok(requests.length > 1)
  assert.ok(requests.every(x => x.data.remove_bg && x.timeout <= 20000))
  assert.ok(requests.every(x => x.data.upload_id === requests[0].data.upload_id))
  assert.ok(requests.at(-1).timeout < requests[0].timeout)
})

test('upload timeout does not replay a request that could have completed remotely', async t => {
  camera(t, { 'wxfile://tmp_800': 42000 })
  let calls = 0
  wx.cloud.callContainer = o => { calls++; o.fail({ errMsg: 'timeout' }) }
  await assert.rejects(media.preparePhotoForSync(path, true), /超时/)
  assert.equal(calls, 1)
})

test('cancelled photo sync cannot send a request, recognition uses only a media id', async t => {
  const { requests } = camera(t, { 'wxfile://tmp_800': 42000 })
  await assert.rejects(media.preparePhotoForSync(path, true, { current: () => false }), /取消/)
  assert.deepEqual(requests, [])
  const payload = { media_id: ref.slice(15), mode: 'fridge', text: '' }
  await api.analyzeCollabPhoto(payload)
  assert.equal(requests[0].path, '/api/v1/collab/analyze-photo')
  assert.equal(requests[0].timeout, 22000)
  assert.deepEqual(requests[0].data, payload)
})

test('if local compression stalls the original is saved and its late copy removed', async t => {
  const { requests, removed } = camera(t, {})
  const fs = wx.getFileSystemManager()
  fs.saveFile = ({ tempFilePath, success }) => {
    assert.equal(tempFilePath, path)
    success({ savedFilePath: 'wxfile://store_photo.jpg' })
  }
  let late
  wx.compressImage = ({ success }) => { late = success }
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const saved = media.savePhoto(path, false)
  await Promise.resolve()
  t.mock.timers.tick(1800)
  assert.equal(await saved, 'wxfile://store_photo.jpg')
  late({ tempFilePath: 'wxfile://tmp_late.jpg' })
  assert.deepEqual(removed, ['wxfile://tmp_late.jpg'])
  assert.deepEqual(requests, [])
})

test('shared album photo on a virtual local host uses one compact request without cutout', async t => {
  const { requests, removed } = camera(t, { 'wxfile://tmp_800': 115000, 'wxfile://tmp_640': 70000 })
  assert.equal(await media.preparePhotoForSync('http://usr/photo.jpg', true, { removeBg: false }), ref)
  assert.equal(requests.length, 1)
  assert.equal(requests[0].data.data_base64.length, 70000)
  assert.equal(requests[0].data.remove_bg, false)
  assert.deepEqual(removed, ['wxfile://tmp_800', 'wxfile://tmp_640'])
  for (const existing of [ref, 'https://example.org/photo.jpg', 'cloud://env/img', '/assets/example.jpg']) {
    assert.equal(await media.preparePhotoForSync(existing, true), existing)
  }
  assert.equal(requests.length, 1)
})

test('the cutout PNG is cached immediately, never the original JPEG under a cutout ID', async t => {
  const { requests } = camera(t, { 'wxfile://tmp_800': 42000 })
  wx.env = { USER_DATA_PATH: 'wxfile://usr' }
  const files = new Map()
  wx.getFileSystemManager().writeFileSync = (path, data) => files.set(path, data)
  const png = { mime: 'image/png', data_base64: 'iVBORw0KGgo=' }
  const other = 'collab-media://m_aaaaaaaaaaaaaaaa'
  wx.cloud.callContainer = request => {
    requests.push(request)
    const data = request.method === 'GET' ? png : requests.length === 1 ? { ref, ...png } : { ref: other }
    request.success({ statusCode: 200, data })
  }
  assert.equal(await media.savePhoto(path, true), ref)
  assert.equal(files.get(media.getCachedPath(ref)), png.data_base64)
  assert.match(await media.resolveMediaRef(ref), /\.png$/)
  assert.equal(requests.length, 1)
  assert.equal(await media.savePhoto(path, true), other)
  assert.equal(media.getCachedPath(other), '')
  assert.equal(files.get(await media.resolveMediaRef(other)), png.data_base64)
  assert.deepEqual(requests.map(r => r.method), ['POST', 'POST', 'GET'])
  assert.ok(media.isDefaultIconRef('COLLAB-MEDIA://ING_egg'))
  assert.ok(media.isUserMediaRef('COLLAB-MEDIA://M_123'))
  assert.ok(!media.isUserMediaRef('collab-media://ing_egg'))
})

test('remote save falls back to a saved file when cloud transport fails', async t => {
  camera(t, { 'wxfile://tmp_800': 42000 })
  wx.cloud.callContainer = request => request.fail({ errMsg: 'offline' })
  wx.getFileSystemManager().saveFile = ({ success }) => success({ savedFilePath: 'wxfile://store_saved' })
  assert.equal(await media.savePhoto(path, true), 'wxfile://store_saved')
})

test('the capture UI reports an upload without promising a cutout when the service skipped it', async t => {
  const { captureModeControls } = require('../miniprogram/utils/capture-mode')
  const { requests } = camera(t, { 'wxfile://tmp_640': 42000 })
  t.mock.method(media, 'resolveMediaRef', async () => '')
  for (const cutout of [false, true]) {
    wx.cloud.callContainer = o => {
      requests.push(o)
      o.success({ statusCode: 200, data: { ref, cutout, ingredients: [] } })
    }
    const p = {
      ...captureModeControls, captureDraft: { path }, data: { editorTarget: 'menu', draft: { ingredients: [] } },
      scanLocalPhoto: async () => {},
      setData(changes) { Object.assign(this.data, changes) }
    }
    await p.processCapture(path)
    assert.equal(p.data.photoRef, ref)
    assert.match(p.data.photoTiming, cutout ? /云端抠图完成$/ : /照片已上传$/)
    assert.match(p.data.photoTiming, /手动填写/)
    assert.equal(requests.length, 1, 'an explicit empty response is final')
    const { data } = requests.pop()
    assert.equal(data.photo_flow, 2)
    assert.ok(!('analyze_mode' in data) && !('analyze_text' in data))
    assert.equal(data.remove_bg, true)
    assert.equal(data.data_base64, jpeg(42000))
  }
})

test('a full fridge keeps 80 cached photos and only evicts the oldest on the next insert', t => {
  const files = new Map()
  const add = i => files.set('cm_m_' + i.toString(16).padStart(16, '0') + '.png', i)
  const name = path => path.split('/').at(-1)
  const fs = {
    readdirSync: () => [...files.keys()],
    statSync: path => ({ lastModifiedTime: files.get(name(path)) }),
    unlinkSync: path => files.delete(name(path))
  }
  global.wx = { env: { USER_DATA_PATH: 'wxfile://usr' }, getFileSystemManager: () => fs }
  t.after(() => { delete global.wx })
  for (let i = 1; i <= 80; i++) add(i)
  media.pruneMediaCache()
  assert.equal(files.size, 80)
  add(81)
  media.pruneMediaCache()
  assert.equal(files.size, 80)
  assert.ok(!files.has('cm_m_0000000000000001.png'))
})

test('a dish cover uses a single smaller request if possible and keeps better detail when both require chunks', async t => {
  const sizes = { 'wxfile://tmp_640': 100000, 'wxfile://tmp_512': 71000 }
  const { requests, removed } = camera(t, sizes)
  await media.preparePhotoForSync(path, true, { dishCover: true })
  assert.deepEqual(requests.map(r => r.data.data_base64.length), [71000])
  assert.deepEqual(removed, Object.keys(sizes))
  requests.length = 0
  sizes['wxfile://tmp_512'] = 80000
  await media.preparePhotoForSync(path, true, { dishCover: true })
  assert.equal(requests.map(r => r.data.data_base64).join(''), jpeg(100000))
})
