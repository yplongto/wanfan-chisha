const chillFont = '"ChillRoundM", "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif'
const titleFont = chillFont
const serifFont = chillFont
const dateFont = chillFont

const HEADER_ASSET = '/assets/figma/poster-header.png'
const ASTERISK_ASSET = '/assets/figma/poster-asterisk.png'

const palette = {
  paper: '#faf4ef',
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

function wrap(context, text, width) {
  const lines = []
  let line = ''
  for (const character of Array.from(text)) {
    if (line && context.measureText(line + character).width > width) {
      lines.push(line.trimEnd())
      line = ''
    }
    if (line || character.trim()) line += character
  }
  if (line) lines.push(line.trimEnd())
  return lines
}

function shorten(context, line, width) {
  const characters = Array.from(line)
  while (characters.length && context.measureText(characters.join('') + '…').width > width) characters.pop()
  return characters.join('').trimEnd() + '…'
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

function roundRectPath(context, x, y, w, h, r) {
  const radius = Math.min(r, w / 2, h / 2)
  context.beginPath()
  context.moveTo(x + radius, y)
  context.arcTo(x + w, y, x + w, y + h, radius)
  context.arcTo(x + w, y + h, x, y + h, radius)
  context.arcTo(x, y + h, x, y, radius)
  context.arcTo(x, y, x + w, y, radius)
  context.closePath()
}

function loadCanvasImage(canvas, path) {
  return new Promise(resolve => {
    const resolved = (typeof globalThis !== 'undefined' && globalThis.__figmaAssets && globalThis.__figmaAssets[path]) || path
    const img = typeof canvas.createImage === 'function'
      ? canvas.createImage()
      : (typeof Image === 'function' ? new Image() : null)
    if (!img) return resolve(null)
    img.onload = () => resolve(img)
    img.onerror = () => resolve(null)
    img.src = resolved
  })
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

  const columns = dishes.length > 16 ? 2 : 1
  const padX = 48
  const gutter = 40
  const colW = columns === 1 ? 424 : 350
  const width = padX * 2 + columns * colW + (columns - 1) * gutter
  const headerTop = 42
  const headerW = 236
  const listTop = 174
  const textOffsetX = 42
  const textWidth = colW - textOffsetX
  const footerHeight = 148

  const rows = dishes.map(dish => {
    lettering(context, 28, 400, palette.ink, titleFont)
    const titleLines = wrap(context, dish.title || '', textWidth)
    lettering(context, 18, 400, palette.muted, titleFont)
    const rawSub = dishSubtitle(dish)
    const subWrapped = rawSub ? wrap(context, rawSub, textWidth) : []
    const subLines = subWrapped.length > 2 ? [subWrapped[0], shorten(context, subWrapped[1], textWidth)] : subWrapped
    const titleH = titleLines.length * 36
    const subH = subLines.length ? 10 + subLines.length * 25 : 0
    return {
      titleLines,
      subLines,
      height: titleH + subH + 28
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
  context.save()
  roundRectPath(context, 0, 0, width, height, 36)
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

  // 菜品列表（红色手绘星号 + 粗体菜名 + 浅灰说明）
  context.textAlign = 'left'
  context.textBaseline = 'top'
  for (const [column, group] of layout.entries()) {
    const x = padX + column * (colW + gutter)
    let y = listTop
    for (const row of group) {
      if (assets.asterisk) {
        context.drawImage(assets.asterisk, x, y + 6, 22, 22)
      } else {
        drawFallbackAsterisk(context, x + 11, y + 17, 8)
      }
      lettering(context, 28, 400, palette.ink, titleFont)
      row.titleLines.forEach((line, idx) => {
        context.fillText(line, x + textOffsetX, y + idx * 36)
      })
      if (row.subLines.length) {
        lettering(context, 18, 400, palette.muted, titleFont)
        const subY = y + row.titleLines.length * 36 + 10
        row.subLines.forEach((line, idx) => {
          context.fillText(line, x + textOffsetX, subY + idx * 25)
        })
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
      wx.pageScrollTo({ scrollTop: 0, duration: 0 })
      try {
        const canvas = await new Promise(resolve => wx.createSelectorQuery()
          .select('#menu-share-canvas').fields({ node: true }, result => resolve(result?.node)).exec())
        if (this.menuShareRequest !== request || !canvas) return
        const [header, asterisk] = await Promise.all([
          loadCanvasImage(canvas, HEADER_ASSET),
          loadCanvasImage(canvas, ASTERISK_ASSET),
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
        if (this.menuShareRequest !== request) return
        const ratio = paintMenuPoster(canvas, sourceDishes, nickname, { header, asterisk }, posterDate)
        const path = await new Promise((resolve, reject) => wx.canvasToTempFilePath({
          canvas, fileType: 'png',
          destWidth: canvas.width, destHeight: canvas.height,
          success: ({ tempFilePath }) => resolve(tempFilePath), fail: reject
        }))
        if (this.menuShareRequest === request) {
          const winInfo = wx.getWindowInfo ? wx.getWindowInfo() : (wx.getSystemInfoSync ? wx.getSystemInfoSync() : { windowWidth: 375, windowHeight: 667 })
          const winWidth = winInfo.windowWidth || 375
          const winHeight = winInfo.windowHeight || 667
          const width = winWidth * 626 / 750
          const maxHeight = Math.min(Math.floor(winWidth * 980 / 750), Math.max(360, winHeight - 250))
          this.setData({ menuShareImage: path, menuShareHeight: Math.min(Math.ceil(width * ratio), maxHeight), menuShareLoading: false })
        }
      } catch (_) {
        if (this.menuShareRequest !== request) return
        this.leaveSharePage()
        wx.showToast({ title: '图片生成失败，请重试。', icon: 'none' })
      }
    })
  },

  leaveSharePage() {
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
