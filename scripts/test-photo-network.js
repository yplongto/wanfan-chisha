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

test('photo cover fits a single upload, cleans both compressed files and retains source', async t => {
  const { requests, removed } = camera(t, { 'wxfile://tmp_680': 82104, 'wxfile://tmp_620': 74120 })
  assert.equal(await media.preparePhotoForSync(path, true), ref)
  assert.equal(requests.length, 1)
  assert.equal(requests[0].data.data_base64.length, 74120)
  assert.equal(requests[0].data.remove_bg, true)
  assert.ok(requests[0].timeout <= 8000)
  assert.deepEqual(removed, ['wxfile://tmp_680', 'wxfile://tmp_620'])
})

test('large photos retain exact bytes across chunks, all sharing one upload deadline', async t => {
  const { requests } = camera(t, { 'wxfile://tmp_680': 190000, 'wxfile://tmp_620': 140000 })
  t.mock.timers.enable({ apis: ['Date'], now: 1000 })
  const send = wx.cloud.callContainer
  wx.cloud.callContainer = o => { t.mock.timers.tick(150); send(o) }
  assert.equal(await media.preparePhotoForSync(path, true), ref)
  assert.equal(requests.map(x => x.data.data_base64).join(''), jpeg(140000))
  assert.ok(requests.length > 1)
  assert.ok(requests.every(x => x.data.upload_id === requests[0].data.upload_id))
  assert.ok(requests.at(-1).timeout < requests[0].timeout)
})

test('upload timeout does not replay a request that could have completed remotely', async t => {
  camera(t, { 'wxfile://tmp_680': 42000 })
  let calls = 0
  wx.cloud.callContainer = o => { calls++; o.fail({ errMsg: 'timeout' }) }
  await assert.rejects(media.preparePhotoForSync(path, true), /超时/)
  assert.equal(calls, 1)
})

test('photo inference has a client deadline even if the platform never calls back', async t => {
  camera(t, {})
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let finish
  wx.cloud.callContainer = o => { finish = o.success }
  const pending = assert.rejects(api.analyzeCollabPhoto({}), /超时/)
  t.mock.timers.tick(4500)
  await pending
  finish({ statusCode: 200, data: {} })
})

test('reuses a single OCR JPEG for cutout; abandoned shots make no further requests', async t => {
  const { requests } = camera(t, {})
  wx.compressImage = t.mock.fn()
  const views = Promise.resolve([jpeg(68000)])
  assert.equal(await media.preparePhotoForSync(path, true, { views }), ref)
  await assert.rejects(media.preparePhotoForSync(path, true, { views, current: () => false }), /取消/)
  assert.equal(wx.compressImage.mock.callCount(), 0)
  assert.equal(requests.length, 1)
  assert.equal(requests[0].data.data_base64, jpeg(68000))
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
  assert.equal(requests[0].data.remove_bg, undefined)
  assert.deepEqual(removed, ['wxfile://tmp_800', 'wxfile://tmp_640'])
  for (const existing of [ref, 'https://example.org/photo.jpg', 'cloud://env/img', '/assets/example.jpg']) {
    assert.equal(await media.preparePhotoForSync(existing, true), existing)
  }
  assert.equal(requests.length, 1)
})
