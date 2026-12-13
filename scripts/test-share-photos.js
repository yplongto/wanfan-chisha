const test = require('node:test')
const assert = require('node:assert/strict')
const media = require('../miniprogram/utils/media-sync')
const rooms = require('../miniprogram/utils/room-client')

let page
global.Page = definition => { page = definition }
require('../miniprogram/pages/index/index')
delete global.Page

const date = '2026-12-13'
const nextDate = '2026-12-14'
const path = 'wxfile://store_example.jpg'
const ref = 'collab-media://m_1234567890abcdef'
const newRef = 'collab-media://m_0000000000000000'
const asset = '/assets/dishes/hz0067.jpg'
const tick = () => new Promise(resolve => setImmediate(resolve))
const recipe = {
  id: 'r', title: '家常菜', photo: path, notes: '做法', remark: '少盐', backendRecipeId: 'hz0067',
  ingredients: [{ name: '葱', amount: 1, unit: '根', photo: path }],
  steps: [{ text: '切葱', timer: 60, phase: 'prep', minutes: 1, preview: path }], preview: path
}

function setup(t) {
  const requests = [], mediaRequests = [], clipboard = []
  const local = {
    nickname: '甲', personalMenuName: '晚饭', fridgeName: '食材', recipesName: '拿手菜',
    avatarPath: 'private', fridgeItems: Array.from({ length: 14 }, (_, i) => ({ name: 'private' + i, photo: path })),
    dishes: [recipe, { id: 'excluded', planned: true, title: 'private', photo: 'wxfile://store_other' }],
    dayMenus: {
      [date]: [
        { ...recipe, id: 'd', planned: true },
        { id: 'already', title: '已上传', photoRef: ref, photo: 'https://usr/cache.jpg' },
        { id: 'asset', title: '示例', sample: true, pinned: true, photo: asset },
        { id: 'plain', title: '白饭' },
        { id: 'sample', title: 'private', sample: true, photo: path }
      ],
      [nextDate]: [{ id: 'cloud', title: '云图', photo: 'cloud://example/image' }]
    }
  }
  let server
  const annotate = dishes => dishes.map(d => ({ ...d, version: 1, authorId: 'owner' }))
  function respond(data) {
    requests.push(structuredClone(data))
    if (data.action === 'create' && !server) {
      server = {
        code: 'ABCDEFGH', accountMenu: true, name: data.name, selfId: 'owner', ownerId: 'owner',
        members: [{ id: 'owner', name: '甲' }], dishes: [], revision: 1, recipes: annotate(data.recipes),
        dayMenus: Object.fromEntries(Object.entries(data.dayMenus).map(([day, list]) => [day, annotate(list)]))
      }
    }
    if (data.action === 'getFridge') return { room: { items: [], revision: 0 } }
    if (data.action === 'updateRecipe' || data.action === 'update') {
      const list = data.action === 'updateRecipe' ? server.recipes : server.dayMenus[data.date]
      const dish = list.find(d => d.id === data.dish.id)
      if (!dish || dish.version !== data.dish.version) return { error: '已修改', code: 'DISH_CONFLICT' }
      Object.assign(dish, data.dish, { version: dish.version + 1 })
      server.revision++
    }
    return { room: structuredClone(server) }
  }
  global.getApp = () => ({ globalData: { cloudReady: false } })
  global.wx = {
    showToast() {}, setStorageSync() {}, showModal: options => options.success({ confirm: true }),
    setClipboardData: options => clipboard.push(options.data),
    getFileSystemManager: () => ({ readFileSync: () => '/9j/AAAA' }),
    cloud: { callContainer(options) {
      if (options.path.endsWith('/room')) options.success({ statusCode: 200, data: respond(options.data) })
      else mediaRequests.push(options)
    } }
  }
  t.after(() => { delete global.getApp; delete global.wx })
  const p = {
    ...page, local: structuredClone(local), roomVersion: 0, skippedIngredients: new Set(),
    data: { ...structuredClone(page.data), signedIn: true, nickname: '甲', menuDate: date, todayKey: date },
    setData(patch) { Object.assign(this.data, patch) },
    applyDishes() {}, loadShoppingOffers() {}
  }
  return { p, local, requests, mediaRequests, clipboard, respond, server: () => server }
}

test('opening the invitation creates text immediately even if media callbacks never arrive', async t => {
  const { p, local, requests, mediaRequests, clipboard } = setup(t)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const opening = p.openCollabInviteSheet()
  await tick()
  assert.equal(p.data.roomBusy, false)
  t.mock.timers.tick(22001)
  await opening
  assert.equal(p.data.roomBusy, false)
  assert.equal(p.data.room?.code, 'ABCDEFGH', p.data.roomMessage)
  assert.equal(mediaRequests.length, 0)
  const [payload, fridge] = requests
  assert.equal(payload.action, 'create')
  assert.equal(payload.accountMenu, true)
  assert.equal(payload.fridgeName, '食材')
  assert.equal(payload.recipesName, '拿手菜')
  assert.deepEqual(payload.recipes.map(d => d.id), ['r'])
  assert.deepEqual(payload.dayMenus[date].map(d => d.photo), [undefined, ref, asset, undefined])
  assert.equal(payload.dayMenus[nextDate][0].photo, 'cloud://example/image')
  assert.deepEqual(fridge, { action: 'getFridge', code: 'ABCDEFGH' })
  assert.doesNotMatch(JSON.stringify(requests), /private|wxfile|photoRef|cache\.jpg|preview/)
  assert.deepEqual(p.local.dishes, local.dishes)
  assert.deepEqual(p.local.dayMenus, local.dayMenus)
  assert.deepEqual(p.local.fridgeItems, local.fridgeItems)
  assert.equal(p.data.sharePhotoPending, 1)
  assert.match(p.data.sharePhotoNotice, /本机/)
  await p.copyInviteLinkAction()
  assert.match(clipboard[0], /ABCDEFGH/)
  const share = p.onShareAppMessage({ target: { dataset: { invite: true } } })
  assert.equal(share.path, '/pages/index/index?code=ABCDEFGH')
  assert.ok(share.imageUrl.startsWith('/assets/'))
})

test('settings requires explicit consent, cancel leaves text and original intact', async t => {
  const { p, requests, local, mediaRequests } = setup(t)
  let modal
  wx.showModal = options => { modal = options }
  await p.createRoom()
  assert.equal(modal, undefined)
  const notice = p.data.sharePhotoNotice
  const pending = p.syncSharePhotos()
  assert.match(modal.content, /拿手菜.*各日期.*1 张.*抠图.*成员/)
  assert.equal(mediaRequests.length, 0)
  modal.success({ confirm: false })
  await pending
  assert.equal(p.data.sharePhotoBusy, false)
  assert.equal(p.data.sharePhotoNotice, notice)
  assert.equal(mediaRequests.length, 0)
  assert.equal(requests.length, 2)
  assert.deepEqual(p.local.dishes, local.dishes)
})

test('an opt-in timeout leaves the invite usable and retry links one upload to both destinations', async t => {
  const { p, requests, mediaRequests, local, clipboard } = setup(t)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  await p.openCollabInviteSheet()
  const pending = p.syncSharePhotos()
  await tick()
  await p.syncSharePhotos()
  assert.equal(mediaRequests.length, 1)
  assert.equal(mediaRequests[0].data.remove_bg, true)
  assert.equal(p.data.roomBusy, false)
  assert.equal(p.data.sharePhotoBusy, true)
  await p.copyInviteLinkAction()
  assert.match(clipboard[0], /ABCDEFGH/)
  t.mock.timers.tick(22001)
  await pending
  assert.match(p.data.sharePhotoNotice, /重试/)
  assert.equal(p.data.sharePhotoBusy, false)
  assert.equal(p.data.sharePhotoPending, 1)
  assert.equal(p.data.roomMessage, '')
  mediaRequests[0].success({ statusCode: 200, data: { ref } })
  await tick()
  assert.equal(requests.length, 2)
  p.closeCollabSheets()
  await p.openCollabInviteSheet()
  const retry = p.syncSharePhotos()
  await tick()
  mediaRequests[1].success({ statusCode: 200, data: { ref: newRef } })
  await retry
  assert.equal(p.data.sharePhotoPending, 0)
  assert.equal(p.data.sharePhotoBusy, false)
  assert.match(p.data.sharePhotoNotice, /已同步/)
  assert.deepEqual(requests.map(r => r.action), ['create', 'getFridge', 'updateRecipe', 'update'])
  for (const update of requests.slice(2)) {
    assert.equal(update.code, 'ABCDEFGH')
    assert.equal(update.dish.photo, newRef)
    assert.equal(update.dish.version, 1)
    assert.equal(update.dish.remark, '少盐')
    assert.deepEqual(update.dish.ingredients, [{ name: '葱', amount: 1, unit: '根' }])
    assert.deepEqual(update.dish.steps, [{ text: '切葱', timer: 60, phase: 'prep', minutes: 1 }])
  }
  assert.equal(requests[2].date, undefined)
  assert.equal(requests[3].date, date)
  assert.equal(requests[3].dish.planned, true)
  assert.equal(p.data.room.recipes[0].photo, newRef)
  assert.equal(p.data.room.dayMenus[date][0].photo, newRef)
  assert.doesNotMatch(JSON.stringify(requests), /wxfile|private|photoRef|preview|cache\.jpg/)
  assert.deepEqual(p.local.dishes, local.dishes)
  assert.deepEqual(p.local.dayMenus, local.dayMenus)
})

test('only failed attachments are retried and an accepted upload survives a failed room write', async t => {
  const { p, requests } = setup(t)
  const other = 'https://usr/example.png'
  p.local.dayMenus[nextDate][0].photo = other
  const uploaded = []
  t.mock.method(media, 'preparePhotoForSync', async (file, online, options) => {
    assert.equal(online, true)
    assert.equal(options.removeBg, true)
    uploaded.push(file)
    if (file === path) return newRef
    return uploaded.length > 2 ? ref : other
  })
  t.mock.method(rooms, 'updateDish', async () => { throw new Error('private') }, { times: 1 })
  await p.createRoom()
  assert.equal(p.data.sharePhotoPending, 2)
  await p.syncSharePhotos()
  assert.equal(p.data.room.recipes[0].photo, newRef)
  assert.equal(p.data.sharePhotoPending, 2)
  assert.doesNotMatch(p.data.sharePhotoNotice, /private/)
  await p.syncSharePhotos()
  assert.deepEqual(uploaded, [path, other, other])
  assert.equal(p.data.sharePhotoPending, 0)
  assert.deepEqual(requests.map(r => r.action), ['create', 'getFridge', 'updateRecipe', 'update', 'update'])
  assert.equal(p.data.room.dayMenus[nextDate][0].photo, ref)
  assert.doesNotMatch(JSON.stringify(requests), /example\.png|wxfile|private/)
})

test('leaving the room cancels pending work, only the same account menu can resume', async t => {
  const { p, requests, server } = setup(t)
  let finish, current
  t.mock.method(media, 'preparePhotoForSync', (_, __, options) => {
    current = options.current
    return new Promise(resolve => { finish = resolve })
  })
  await p.createRoom()
  const pending = p.syncSharePhotos()
  await tick()
  assert.equal(current(), true)
  await p.openPersonalMenu()
  assert.equal(current(), true, 'the default menu still points at this room')
  p.clearActiveRoom()
  assert.equal(current(), false)
  p.applyRoom({ ...structuredClone(server()), code: 'BBBBBBBB' })
  finish(newRef)
  await pending
  assert.equal(p.data.sharePhotoPending, 0)
  assert.equal(p.data.sharePhotoBusy, false)
  assert.equal(p.data.room.code, 'BBBBBBBB')
  assert.ok(!requests.some(r => r.action.startsWith('update')))
  await p.restoreRoom('ABCDEFGH')
  assert.equal(p.data.sharePhotoPending, 1)
  assert.equal(p.data.sharePhotoBusy, false)
})

test('inviting again reopens the default room without attaching photos to changed or foreign dishes', async t => {
  const { p, mediaRequests, server, requests } = setup(t)
  await p.createRoom()
  p.clearActiveRoom()
  server().recipes[0].version++
  server().dayMenus[date][0].authorId = 'member'
  await p.createRoom()
  assert.equal(requests.filter(r => r.action === 'create').length, 1)
  assert.equal(requests.filter(r => r.action === 'get' && r.code === 'ABCDEFGH').length, 1)
  assert.equal(p.data.sharePhotoPending, 0)
  await p.syncSharePhotos()
  assert.deepEqual(mediaRequests, [])
})

test('a poll during upload can change a recipe without being overwritten by a late photo', async t => {
  const { p, requests, server } = setup(t)
  await p.createRoom()
  t.mock.method(media, 'preparePhotoForSync', async () => {
    Object.assign(server().recipes[0], { title: '成员刚刚修改', version: 2 })
    server().revision++
    p.applyRoom(structuredClone(server()))
    return newRef
  })
  await p.syncSharePhotos()
  assert.deepEqual(requests.map(r => r.action), ['create', 'getFridge', 'update'])
  assert.equal(p.data.room.recipes[0].title, '成员刚刚修改')
  assert.equal(p.data.room.recipes[0].photo, undefined)
  assert.equal(p.data.room.dayMenus[date][0].photo, newRef)
  assert.match(p.data.sharePhotoNotice, /跳过/)
})

test('creation errors stay actionable and never trigger a photo upload', async t => {
  const { p, mediaRequests, clipboard } = setup(t)
  const send = wx.cloud.callContainer
  wx.cloud.callContainer = o => o.success({ statusCode: 200, data: { room: null, code: 'ROOM_BUSY', error: '稍后重试' } })
  await p.openCollabInviteSheet()
  assert.equal(p.data.roomBusy, false)
  assert.equal(p.data.room, null)
  assert.equal(p.data.roomMessage, '稍后重试')
  assert.equal(p.data.sharePhotoPending, 0)
  wx.cloud.callContainer = send
  await p.copyInviteLinkAction()
  assert.match(clipboard[0], /ABCDEFGH/)
  assert.deepEqual(mediaRequests, [])
})

test('cloud function rooms keep references and avoid uploading to a separate media service', async t => {
  const { p, requests, respond, mediaRequests } = setup(t)
  global.getApp = () => ({ globalData: { cloudReady: true } })
  wx.cloud.callFunction = async ({ name, data }) => {
    assert.equal(name, 'menuRoom')
    return { result: respond(data) }
  }
  await p.createRoom()
  assert.match(p.data.sharePhotoNotice, /本机/)
  assert.equal(p.data.sharePhotoPending, 0)
  assert.equal(p.data.room.dayMenus[date][1].photo, ref)
  assert.equal(requests.length, 2)
  assert.doesNotMatch(JSON.stringify(requests), /private|wxfile|photoRef|cache\.jpg/)
  await p.syncSharePhotos()
  assert.deepEqual(mediaRequests, [])
})

test('room transport drops local aliases from menu, plan and fridge payloads and reuses safe photos', async t => {
  const { requests } = setup(t)
  const inputs = [path, 'https://tmp/test', 'https://usr/test', 'http://store/test', '/tmp/test', 'file:///test',
    'collab-media://bad', 'data:image/jpeg;base64,AA', 'https://example.org/image', asset, ref]
  const dishes = inputs.map((photo, i) => ({ ...recipe, id: 'r' + i, photo }))
  await rooms.createRoom({ hostName: '甲', accountMenu: true, recipes: dishes, dayMenus: { [date]: dishes },
    fridgeItems: [{ name: 'private' }], avatarPath: path, dishes: [{ title: 'private' }] })
  await rooms.applyPlan({ code: 'ABCDEFGH', date, dishes })
  await rooms.getFridge({ seed: [{ name: '葱', photo: path, preview: path }] })
  await rooms.changeFridge({ added: [{ name: '葱', photo: path, photoRef: ref, storedDate: date }] })
  await rooms.getFridge({ code: 'ABCDEFGH', seed: [{ name: 'private' }] })
  for (const list of [requests[0].recipes, requests[0].dayMenus[date], requests[1].dishes]) {
    assert.deepEqual(list.filter(d => d.photo).map(d => d.photo), inputs.slice(-3))
  }
  assert.deepEqual(requests[2].seed, [{ name: '葱' }])
  assert.deepEqual(requests[3].added, [{ name: '葱', photo: ref, storedDate: date }])
  assert.deepEqual(requests[4], { action: 'getFridge', code: 'ABCDEFGH' })
  assert.doesNotMatch(JSON.stringify(requests), /private|wxfile|photoRef|preview|base64|\/test/)
})
