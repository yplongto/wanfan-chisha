const chillFont = '"ChillRoundM", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Apple Color Emoji", "Segoe UI Emoji", "Noto Color Emoji", sans-serif'
const titleFont = chillFont
const serifFont = chillFont
const dateFont = chillFont

const mediaSync = require('../utils/media-sync')
const HEADER_ASSET = '/assets/figma/poster-header.png'
const ASTERISK_ASSET = '/assets/figma/poster-asterisk.png'

const palette = {
  paper: '#f8efea',
  ink: '#3c3939',
  muted: '#a29e9b',
  crimson: '#9e2422',
  espresso: '#4b2510',
  divider: '#bd8e8c'
}

function lettering(context, size, weight, color, family = titleFont) {
  context.font = `${weight} ${size}px ${family}`
  context.fillStyle = color
}

function cleanSingleLineText(text) {
  return String(text || '').replace(/[\r\n]+/g, ' ').replace(/\s+/g, ' ').trim()
}

function splitGraphemes(text) {
  if (typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function') {
    const seg = new Intl.Segmenter('zh-CN', { granularity: 'grapheme' })
    return Array.from(seg.segment(text), item => item.segment)
  }
  return Array.from(text)
}

function fitSingleLine(context, rawText, maxWidth, maxChars) {
  const clean = cleanSingleLineText(rawText)
  if (!clean) return ''
  const chars = splitGraphemes(clean)
  let truncated = false
  let slice = chars
  if (maxChars > 0 && chars.length > maxChars) {
    slice = chars.slice(0, maxChars)
    truncated = true
  }
  let candidate = slice.join('').trimEnd()
  if (!truncated && context.measureText(candidate).width <= maxWidth) {
    return candidate
  }
  while (slice.length > 0 && context.measureText(slice.join('').trimEnd() + '…').width > maxWidth) {
    slice.pop()
  }
  const head = slice.join('').trimEnd()
  return head ? head + '…' : '…'
}

function formatPosterDate(value = new Date()) {
  if (typeof value === 'string' && /^\d{4}-\d{2}-\d{2}$/.test(value)) {
    return value.replace(/-/g, '／')
  }
  const now = value instanceof Date ? value : new Date()
  const y = now.getFullYear()
  const m = String(now.getMonth() + 1).padStart(2, '0')
  const d = String(now.getDate()).padStart(2, '0')
  return `${y}／${m}／${d}`
}

function dishSubtitle(dish) {
  if (dish.remark && String(dish.remark).trim()) return String(dish.remark).trim()
  if (dish.hint && String(dish.hint).trim()) return `配料：${String(dish.hint).trim()}`
  if (dish.notes && String(dish.notes).trim()) {
    const first = String(dish.notes).trim().split(/\r?\n/)[0].replace(/^(?:食材|配料|用料)[:：]\s*/, '').trim()
    if (first) return first
  }
  return ''
}

function deckledPaperPath(context, x, y, w, h, r) {
  const radius = Math.min(r, w / 2, h / 2)
  const step = 4.5
  let seed = 1337
  const rand = () => {
    seed = (seed * 1664525 + 1013904223) >>> 0
    return seed / 4294967296
  }
  const jitter = () => (rand() - 0.5) * 4.4 + (rand() - 0.5) * 2.2
  const pts = []
  const pushEdge = (x1, y1, x2, y2, nx, ny) => {
    const dist = Math.hypot(x2 - x1, y2 - y1)
    const count = Math.max(2, Math.round(dist / step))
    for (let i = 0; i < count; i++) {
      const t = i / count
      const d = jitter()
      pts.push([x1 + (x2 - x1) * t + nx * d, y1 + (y2 - y1) * t + ny * d])
    }
  }
  const pushArc = (cx, cy, startRad, endRad) => {
    const arcLen = Math.abs(endRad - startRad) * radius
    const count = Math.max(6, Math.round(arcLen / step))
    for (let i = 0; i < count; i++) {
      const a = startRad + (endRad - startRad) * (i / count)
      const d = jitter() * 0.85
      pts.push([cx + Math.cos(a) * (radius + d), cy + Math.sin(a) * (radius + d)])
    }
  }
  // 顺时针绘制带自然毛边的圆角纸片轮廓
  pushEdge(x + radius, y, x + w - radius, y, 0, -1)
  pushArc(x + w - radius, y + radius, -Math.PI / 2, 0)
  pushEdge(x + w, y + radius, x + w, y + h - radius, 1, 0)
  pushArc(x + w - radius, y + h - radius, 0, Math.PI / 2)
  pushEdge(x + w - radius, y + h, x + radius, y + h, 0, 1)
  pushArc(x + radius, y + h - radius, Math.PI / 2, Math.PI)
  pushEdge(x, y + h - radius, x, y + radius, -1, 0)
  pushArc(x + radius, y + radius, Math.PI, Math.PI * 1.5)

  context.beginPath()
  pts.forEach((pt, idx) => {
    if (idx === 0) context.moveTo(pt[0], pt[1])
    else context.lineTo(pt[0], pt[1])
  })
  context.closePath()
}

function loadCanvasImage(canvas, path) {
  return new Promise(resolve => {
    const raw = String(path || '').trim()
    if (!raw) return resolve(null)
    const resolved = (typeof globalThis !== 'undefined' && globalThis.__figmaAssets && globalThis.__figmaAssets[raw]) || raw
    const img = typeof canvas.createImage === 'function'
      ? canvas.createImage()
      : (typeof Image === 'function' ? new Image() : null)
    if (!img) return resolve(null)
    let settled = false
    const done = value => {
      if (settled) return
      settled = true
      clearTimeout(timer)
      resolve(value)
    }
    const timer = setTimeout(() => done(null), 2500)
    if (/^https?:\/\//i.test(resolved) && typeof img.crossOrigin !== 'undefined') {
      img.crossOrigin = 'anonymous'
    }
    img.onload = () => done(img)
    img.onerror = () => done(null)
    img.src = resolved
  })
}

function drawCircularPhoto(context, img, x, y, size) {
  const iw = img.width || img.naturalWidth || 0
  const ih = img.height || img.naturalHeight || 0
  const r = size / 2
  const cx = x + r
  const cy = y + r
  context.save()
  context.beginPath()
  context.arc(cx, cy, r, 0, Math.PI * 2)
  context.closePath()
  context.fillStyle = '#ffffff'
  context.fill()
  context.clip()
  if (iw > 0 && ih > 0) {
    const side = Math.min(iw, ih)
    const sx = (iw - side) / 2
    const sy = (ih - side) / 2
    context.drawImage(img, sx, sy, side, side, x, y, size, size)
  } else {
    context.drawImage(img, x, y, size, size)
  }
  context.restore()

  context.save()
  context.beginPath()
  context.arc(cx, cy, r - 0.6, 0, Math.PI * 2)
  context.strokeStyle = 'rgba(75, 37, 16, 0.12)'
  context.lineWidth = 1.4
  context.stroke()
  context.restore()
}

function drawNoPhotoBadge(context, x, y, size, asterisk) {
  const r = size / 2
  const cx = x + r
  const cy = y + r
  context.save()
  context.beginPath()
  context.arc(cx, cy, r, 0, Math.PI * 2)
  context.fillStyle = '#ffffff'
  context.fill()
  context.strokeStyle = 'rgba(75, 37, 16, 0.1)'
  context.lineWidth = 1.4
  context.stroke()
  context.restore()
  const iconSize = Math.round(size * 0.36)
  if (asterisk) {
    context.drawImage(asterisk, cx - iconSize / 2, cy - iconSize / 2, iconSize, iconSize)
  } else {
    drawFallbackAsterisk(context, cx, cy, iconSize * 0.38)
  }
}

function drawFallbackAsterisk(context, cx, cy, r) {
  context.save()
  context.strokeStyle = palette.crimson
  context.lineWidth = 4.2
  context.lineCap = 'round'
  for (let i = 0; i < 3; i++) {
    const angle = (i * Math.PI) / 3
    context.beginPath()
    context.moveTo(cx - Math.cos(angle) * r, cy - Math.sin(angle) * r)
    context.lineTo(cx + Math.cos(angle) * r, cy + Math.sin(angle) * r)
    context.stroke()
  }
  context.restore()
}

function drawFallbackHeader(context, width, topY) {
  context.save()
  context.textAlign = 'center'
  context.textBaseline = 'top'
  lettering(context, 40, 800, palette.crimson, titleFont)
  context.fillText('my Menu', width / 2, topY + 18)
  context.restore()
}

function drawHandDivider(context, x1, x2, y) {
  context.save()
  context.strokeStyle = palette.divider
  context.lineWidth = 1.6
  context.lineCap = 'round'
  context.beginPath()
  context.moveTo(x1, y)
  context.quadraticCurveTo((x1 + x2) / 2, y + 1.4, x2, y - 0.4)
  context.stroke()
  context.restore()
}

function paintMenuPoster(canvas, dishes, _nickname, assets = {}, posterDate = new Date()) {
  const context = canvas.getContext('2d')
  if (!context) throw new Error('无法打开图片画布。')

  const photoMap = assets.dishPhotos || {}
  const hasAnyPhoto = dishes.some(dish => Boolean(dish.photo && photoMap[dish.photo]))
  const columns = dishes.length > 16 ? 2 : 1
  const padX = hasAnyPhoto ? 44 : 48
  const gutter = hasAnyPhoto ? 34 : 40
  const colW = columns === 1 ? (hasAnyPhoto ? 452 : 424) : (hasAnyPhoto ? 370 : 350)
  const width = padX * 2 + columns * colW + (columns - 1) * gutter
  const headerTop = 42
  const headerW = 236
  const listTop = 174
  const photoSize = hasAnyPhoto ? (columns === 1 ? 68 : 58) : 0
  const photoGap = hasAnyPhoto ? (columns === 1 ? 18 : 14) : 0
  const textOffsetX = hasAnyPhoto ? (photoSize + photoGap) : 42
  const textWidth = colW - textOffsetX
  const titleSize = columns === 1 ? (hasAnyPhoto ? 26 : 28) : (hasAnyPhoto ? 24 : 25)
  const subSize = columns === 1 ? (hasAnyPhoto ? 17 : 18) : 16
  const titleMaxChars = columns === 1 ? 12 : 10
  const subMaxChars = columns === 1 ? 18 : 14
  const titleLineH = Math.round(titleSize * 1.25)
  const subGap = 8
  const subLineH = Math.round(subSize * 1.25)
  const rowGap = hasAnyPhoto ? (columns === 1 ? 22 : 18) : 26
  const footerHeight = 148

  const rows = dishes.map(dish => {
    lettering(context, titleSize, 400, palette.ink, titleFont)
    const titleText = fitSingleLine(context, dish.title || '', textWidth, titleMaxChars)
    lettering(context, subSize, 400, palette.muted, titleFont)
    const subText = fitSingleLine(context, dishSubtitle(dish), textWidth, subMaxChars)
    const textBlockH = subText ? (titleLineH + subGap + subLineH) : titleLineH
    const contentH = hasAnyPhoto ? Math.max(photoSize, textBlockH) : textBlockH
    return {
      photoImg: dish.photo ? (photoMap[dish.photo] || null) : null,
      titleText,
      subText,
      textBlockH,
      contentH,
      height: contentH + rowGap
    }
  })

  const rowsPerColumn = Math.ceil(rows.length / columns)
  const layout = Array.from({ length: columns }, (_, index) => rows.slice(index * rowsPerColumn, (index + 1) * rowsPerColumn))
  const listHeight = Math.max(0, ...layout.map(group => group.reduce((sum, row) => sum + row.height, 0)))
  const minHeight = columns === 1 ? 540 : 700
  const height = Math.max(minHeight, listTop + listHeight + footerHeight)

  const scale = Math.min(2, 4096 / width, 4096 / height, Math.sqrt(8e6 / (width * height)))
  canvas.width = Math.floor(width * scale)
  canvas.height = Math.floor(height * scale)
  context.scale(canvas.width / width, canvas.height / height)

  context.clearRect(0, 0, width, height)
  context.fillStyle = '#ffffff'
  context.fillRect(0, 0, width, height)
  context.save()
  deckledPaperPath(context, 6, 6, width - 12, height - 12, 34)
  context.fillStyle = palette.paper
  context.fill()
  context.clip()

  // 顶部手绘「my Menu + 饭碗筷子」插画
  if (assets.header) {
    const ratio = assets.header.width && assets.header.height ? assets.header.width / assets.header.height : (243 / 87)
    const drawW = headerW
    const drawH = drawW / ratio
    context.drawImage(assets.header, (width - drawW) / 2, headerTop, drawW, drawH)
  } else {
    drawFallbackHeader(context, width, headerTop)
  }

  // 菜品列表（圆形实拍菜品图 / 无图星号圆章 + 单行菜名 + 单行备注）
  context.textAlign = 'left'
  context.textBaseline = 'top'
  for (const [column, group] of layout.entries()) {
    const x = padX + column * (colW + gutter)
    let y = listTop
    for (const row of group) {
      if (hasAnyPhoto) {
        const photoY = y + (row.contentH - photoSize) / 2
        if (row.photoImg) {
          drawCircularPhoto(context, row.photoImg, x, photoY, photoSize)
        } else {
          drawNoPhotoBadge(context, x, photoY, photoSize, assets.asterisk)
        }
        const textStartY = y + (row.contentH - row.textBlockH) / 2
        lettering(context, titleSize, 400, palette.ink, titleFont)
        context.fillText(row.titleText, x + textOffsetX, textStartY)
        if (row.subText) {
          lettering(context, subSize, 400, palette.muted, titleFont)
          context.fillText(row.subText, x + textOffsetX, textStartY + titleLineH + subGap)
        }
      } else {
        if (assets.asterisk) {
          context.drawImage(assets.asterisk, x, y + 6, 22, 22)
        } else {
          drawFallbackAsterisk(context, x + 11, y + 17, 8)
        }
        lettering(context, titleSize, 400, palette.ink, titleFont)
        context.fillText(row.titleText, x + textOffsetX, y)
        if (row.subText) {
          lettering(context, subSize, 400, palette.muted, titleFont)
          context.fillText(row.subText, x + textOffsetX, y + titleLineH + subGap)
        }
      }
      y += row.height
    }
  }

  // 底部手绘细分割线 + 「欢迎你来点菜」 + 当前日期
  const dividerY = height - 130
  drawHandDivider(context, padX + 4, width - padX - 4, dividerY)

  context.textAlign = 'center'
  context.textBaseline = 'top'
  lettering(context, 26, 400, palette.ink, serifFont)
  context.fillText('欢迎你来点菜', width / 2, dividerY + 20)

  lettering(context, 28, 400, palette.ink, dateFont)
  context.fillText(formatPosterDate(posterDate), width / 2, dividerY + 62)

  context.restore()
  return height / width
}

async function loadPosterAssets(paths, load, isCurrent) {
  const values = new Map()
  let next = 0
  async function worker() {
    while (next < paths.length && isCurrent()) {
      const path = paths[next++]
      try { values.set(path, await load(path)) } catch (_) { /* Draw the placeholder instead. */ }
    }
  }
  await Promise.all(Array.from({ length: Math.min(4, paths.length) }, worker))
  return values
}

const menuShareData = {
  menuShareOpen: false,
  menuShareLoading: false,
  menuShareImage: '',
  menuShareHeight: 0,
  menuShareNotice: ''
}

const menuShareControls = {
  openMenuShare(event) {
    const { recipeLibrary, dishes, nickname, tab, menuDate } = this.data
    if (tab === 'share') return
    const source = event?.currentTarget?.dataset?.source || (tab === 'menu' ? 'menu' : 'recipes')
    const isMenuSource = source === 'menu'
    const sourceDishes = isMenuSource ? dishes : (recipeLibrary.length ? recipeLibrary : dishes)
    const isFallback = !isMenuSource && !recipeLibrary.length && Boolean(dishes.length)
    const posterDate = isMenuSource && menuDate ? menuDate : new Date()
    if (!sourceDishes.length) return wx.showToast({ title: '先添加一道菜再分享吧。', icon: 'none' })
    const request = {}
    this.menuShareRequest = request
    const isCurrent = () => !this.unloaded && this.menuShareRequest === request
    const fail = () => {
      if (!isCurrent()) return
      this.leaveSharePage()
      wx.showToast({ title: '图片生成失败，请重试。', icon: 'none' })
    }
    // Cover missing setData/selector callbacks as well as stalled downloads and canvas export.
    request.timer = setTimeout(fail, 3000)
    this.shareReturnTab = ['menu', 'fridge', 'recipes'].includes(tab) ? tab : 'recipes'
    this.cancelDishSwipe()
    this.setData({
      ...menuShareData,
      tab: 'share',
      menuShareOpen: true,
      menuShareLoading: true,
      menuShareNotice: isFallback ? '暂未记录拿手菜，已用今日菜单生成预览' : '',
      swipeOpen: '',
      menuSheet: false
    }, async () => {
      if (!isCurrent()) return
      try {
        wx.pageScrollTo({ scrollTop: 0, duration: 0 })
        const canvas = await new Promise(resolve => wx.createSelectorQuery()
          .select('#menu-share-canvas').fields({ node: true }, result => resolve(result?.node)).exec())
        if (!isCurrent()) return
        if (!canvas) throw new Error('无法打开图片画布。')
        clearTimeout(request.timer)
        request.timer = setTimeout(fail, 18000)
        const refs = sourceDishes.map(dish => {
          const photo = String(dish.photo || '').trim()
          return photo || String(dish.photoRef || '').trim()
        })
        const missing = [...new Set(refs.filter(ref => mediaSync.isMediaRef(ref)))]
        const resolved = await loadPosterAssets(missing, ref => mediaSync.resolveMediaRef(ref), isCurrent)
        if (!isCurrent()) return
        const resolvedDishes = sourceDishes.map((dish, index) => {
          const ref = refs[index]
          const photo = mediaSync.isMediaRef(ref) ? resolved.get(ref) || '' : String(dish.photo || '').trim()
          return { ...dish, photo }
        })
        const uniquePhotos = [...new Set(resolvedDishes.map(dish => dish.photo).filter(Boolean))]
        const [header, asterisk, loadedPhotos] = await Promise.all([
          loadCanvasImage(canvas, HEADER_ASSET),
          loadCanvasImage(canvas, ASTERISK_ASSET),
          loadPosterAssets(uniquePhotos, path => loadCanvasImage(canvas, path), isCurrent),
          typeof document !== 'undefined' && document.fonts && typeof document.fonts.load === 'function'
            ? Promise.race([
              Promise.all([
                document.fonts.load('400 28px "ChillRoundM"').catch(() => null),
                document.fonts.load('400 26px "ChillRoundM"').catch(() => null)
              ]),
              new Promise(resolve => setTimeout(resolve, 1200))
            ])
            : Promise.resolve()
        ])
        if (!isCurrent()) return
        const dishPhotos = Object.create(null)
        loadedPhotos.forEach((img, path) => { if (img) dishPhotos[path] = img })
        const ratio = paintMenuPoster(canvas, resolvedDishes, nickname, { header, asterisk, dishPhotos }, posterDate)
        const path = await new Promise((resolve, reject) => wx.canvasToTempFilePath({
          canvas, fileType: 'png',
          destWidth: canvas.width, destHeight: canvas.height,
          success: ({ tempFilePath }) => resolve(tempFilePath), fail: reject
        }))
        if (isCurrent()) {
          if (!path) throw new Error('图片导出失败。')
          clearTimeout(request.timer)
          const winInfo = wx.getWindowInfo ? wx.getWindowInfo() : (wx.getSystemInfoSync ? wx.getSystemInfoSync() : { windowWidth: 375, windowHeight: 667 })
          const winWidth = winInfo.windowWidth || 375
          const winHeight = winInfo.windowHeight || 667
          const width = winWidth * 626 / 750
          const maxHeight = Math.min(Math.floor(winWidth * 980 / 750), Math.max(460, winHeight - 190))
          this.setData({ menuShareImage: path, menuShareHeight: Math.min(Math.ceil(width * ratio), maxHeight), menuShareLoading: false })
        }
      } catch (_) {
        fail()
      }
    })
  },

  leaveSharePage() {
    clearTimeout(this.menuShareRequest?.timer)
    this.menuShareRequest = null
    this.setData({
      ...menuShareData,
      tab: this.shareReturnTab || 'recipes'
    })
    wx.pageScrollTo({ scrollTop: 0, duration: 0 })
  },

  closeMenuShare() {
    this.leaveSharePage()
  },

  saveMenuImage() {
    const path = this.data.menuShareImage
    if (!path) return
    if (wx.saveImageToPhotosAlbum) {
      wx.saveImageToPhotosAlbum({
        filePath: path,
        success: () => wx.showToast({ title: '已保存菜单图片', icon: 'success' }),
        fail: error => {
          const msg = error?.errMsg || ''
          if (msg.includes('cancel')) return
          if ((msg.includes('auth deny') || msg.includes('authorize')) && wx.openSetting) {
            wx.showModal({
              title: '需要相册权限',
              content: '开启相册写入权限后即可保存菜单图片。',
              confirmText: '去开启',
              success: ({ confirm }) => { if (confirm) wx.openSetting() }
            })
            return
          }
          wx.showToast({ title: '保存未完成，可点「分享」长按保存。', icon: 'none' })
        }
      })
      return
    }
    wx.showToast({ title: '请长按图片保存', icon: 'none' })
  },

  shareMenuImage() {
    const path = this.data.menuShareImage
    if (!path) return
    const preview = () => wx.previewImage({ urls: [path] })
    if (!wx.showShareImageMenu) return preview()
    wx.showShareImageMenu({
      path, needShowEntrance: false,
      fail: error => { if (!error.errMsg?.includes('cancel')) preview() }
    })
  }
}

module.exports = { menuShareData, menuShareControls }
