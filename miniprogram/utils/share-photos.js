const api = require('./backend-client')
const media = require('./media-sync')
const rooms = require('./room-client')

const empty = { sharePhotoPending: 0, sharePhotoBusy: false, sharePhotoNotice: '' }
const keyOf = room => room.code + ':' + room.selfId

// Only the account menu's recipes and dates can contribute to the in-memory queue.
function prepare(local) {
  const photos = new Map()
  const collect = (list, date) => list.map(dish => {
    const clean = rooms.sharedDish(dish)
    const path = dish.photo
    if (!clean.photo && typeof path === 'string' && /^(?:wxfile:\/\/|https?:\/\/(?:tmp|usr|store)\/|\/tmp\/|file:\/\/)/.test(path)) {
      if (!photos.has(path)) photos.set(path, [])
      photos.get(path).push({ date, id: clean.id, title: clean.title })
    }
    return clean
  })
  const recipes = collect(local.dishes.filter(d => !d.planned))
  const dayMenus = Object.fromEntries(Object.entries(local.dayMenus)
    .filter(([date]) => /^\d{4}-\d{2}-\d{2}$/.test(date))
    .map(([date, list]) => [date, collect(list.filter(d => !d.sample || d.pinned === true), date)]))
  return { photos, recipes, dayMenus }
}

// create may return an existing menu. Only fill unchanged copies owned by us.
function find(room, { date, id }) {
  return (date ? room.dayMenus[date] : room.recipes)?.find(d => d.id === id)
}

function target(room, item) {
  const d = find(room, item)
  if (d && d.title === item.title && !d.photo && d.authorId === room.selfId && d.version === 1) return d
}

function bind(page, room) {
  const key = keyOf(room)
  const photos = page.sharePhotos?.key === key ? page.sharePhotos.photos
    : page.local.sharePhotoRoom === key ? prepare(page.local).photos : null
  page.sharePhotos = null
  if (!photos || !room.accountMenu || room.ownerId !== room.selfId) return empty
  for (const [path, items] of photos) {
    if (!items.some(item => target(room, item))) photos.delete(path)
  }
  if (!photos.size) return empty
  // Cloud-function rooms have no membership record in the media API's database.
  if (!api.isConfigured() || rooms.isCloudEnabled()) {
    return { ...empty, sharePhotoNotice: '当前服务不支持同步本机照片，菜单文字已保留。' }
  }
  page.sharePhotos = { key, photos, refs: new Map() }
  return { ...empty, sharePhotoPending: photos.size, sharePhotoNotice: '菜单可分享，' + photos.size + ' 张照片仅保存在本机。' }
}

async function sync() {
  const job = this.sharePhotos
  const { room, signedIn, roomBusy, sharePhotoBusy, sharePhotoNotice } = this.data
  if (this.data.roomOffline || !job || !room?.owned || !signedIn || roomBusy || sharePhotoBusy) return
  const version = this.roomVersion
  const current = () => !this.data.roomOffline && this.sharePhotos === job && version === this.roomVersion &&
    this.data.signedIn && this.data.room?.owned && keyOf(this.data.room) === job.key &&
    !rooms.isCloudEnabled() && api.isConfigured()
  let confirmed = false, changed = false
  this.setData({ sharePhotoBusy: true })
  try {
    confirmed = await new Promise(resolve => wx.showModal({
      title: '同步本机照片？',
      content: '将上传拿手菜和各日期菜单中的 ' + job.photos.size + ' 张本机照片（含背景），本菜单成员均可查看。不上传个人冰箱。取消仍可分享文字。',
      confirmText: '同意上传', cancelText: '暂不同步',
      success: res => resolve(res.confirm), fail: () => resolve(false)
    })).catch(() => false)
    if (!confirmed || !current()) return
    this.setData({ sharePhotoNotice: '正在同步照片，仍可发送邀请。' })
    let latest = room
    const snapshot = () => this.data.room.revision > latest.revision ? this.data.room : latest
    for (const [path, items] of job.photos) {
      if (!current()) break
      try {
        if (!job.refs.has(path) && items.some(item => target(snapshot(), item))) {
          const ref = await media.preparePhotoForSync(path, true, { removeBg: false, current })
          if (!media.isMediaRef(ref) || !ref.startsWith('collab-media://m_')) continue
          job.refs.set(path, ref)
        }
        for (const item of items) {
          if (!current()) break
          const dish = target(snapshot(), item)
          const photo = job.refs.get(path)
          if (!dish) {
            if (!photo || find(snapshot(), item)?.photo !== photo) changed = true
            continue
          }
          const data = { code: room.code, dish: { ...dish, photo } }
          const next = await (item.date ? rooms.updateDish({ ...data, date: item.date }) : rooms.updateRecipe(data))
          if (keyOf(next) !== job.key || find(next, item)?.photo !== photo) throw new Error()
          latest = next
        }
        if (current()) job.photos.delete(path)
      } catch (_) { /* Keep the failed photo for an explicit retry. */ }
    }
    if (current() && latest.revision > this.data.room.revision) {
      this.roomVersion++
      this.applyRoom(latest)
    }
  } finally {
    if (this.sharePhotos === job) {
      const count = job.photos.size
      const notice = count ? count + ' 张照片未同步，可重试。菜单仍可分享。'
        : changed ? '已跳过有改动的菜品，菜单仍可分享。' : '照片已同步。'
      this.setData({ sharePhotoBusy: false, sharePhotoPending: count, sharePhotoNotice: confirmed ? notice : sharePhotoNotice })
      if (!count) this.sharePhotos = null
    }
  }
}

module.exports = { empty, keyOf, prepare, bind, sync }
