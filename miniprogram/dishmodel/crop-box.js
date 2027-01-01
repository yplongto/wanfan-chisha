// The image is displayed with mode="aspectFit". Keep the letterbox offsets in
// the overlay only. Source coordinates always refer to the full-size photo.
function computeBox(imgW, imgH, viewW, viewH, tapX, tapY, sizeMode = 'normal') {
 if (![imgW, imgH, viewW, viewH].every(n => Number.isFinite(n) && n > 0)) return null
 const fraction = sizeMode === 'tight' ? .36 : sizeMode === 'wide' ? .78 : .56
 const scale = Math.min(viewW / imgW, viewH / imgH)
 const xPad = (viewW - imgW * scale) / 2
 const yPad = (viewH - imgH * scale) / 2
 const sw = imgW * fraction, sh = imgH * fraction
 const x = Number.isFinite(tapX) ? tapX : viewW / 2
 const y = Number.isFinite(tapY) ? tapY : viewH / 2
 const sx = Math.max(0, Math.min(imgW - sw, (x - xPad) / scale - sw / 2))
 const sy = Math.max(0, Math.min(imgH - sh, (y - yPad) / scale - sh / 2))
 return {
  source: [sx, sy, sw, sh],
  overlay: {
   left: Math.max(0, (xPad + sx * scale) * 100 / viewW),
   top: Math.max(0, (yPad + sy * scale) * 100 / viewH),
   width: sw * scale * 100 / viewW,
   height: sh * scale * 100 / viewH
  }
 }
}

async function renderCropJpeg(src, box, maxSide = 640) {
 const rect = box?.source || box
 if (!src || !Array.isArray(rect) || rect.length !== 4 || !rect.every(Number.isFinite) ||
     !Number.isFinite(maxSide) || maxSide < 1) return ''
 const [x, y, w, h] = rect
 if (x < 0 || y < 0 || w <= 0 || h <= 0) return ''
 try {
  const canvas = wx.createOffscreenCanvas({ type: '2d', width: 1, height: 1 })
  const image = canvas.createImage()
  const ready = await new Promise(resolve => {
   const finish = ok => {
    clearTimeout(timer)
    image.onload = image.onerror = null
    resolve(ok)
   }
   const timer = setTimeout(() => finish(false), 3500)
   image.onload = () => finish(true)
   image.onerror = () => finish(false)
   try { image.src = src } catch (_) { finish(false) }
  })
  if (!ready || x + w > image.width + .01 || y + h > image.height + .01) return ''
  const side = Math.min(maxSide, Math.max(w, h))
  for (const factor of [1, .82, .66, .5]) {
   const scale = side * factor / Math.max(w, h)
   canvas.width = Math.max(1, Math.round(w * scale))
   canvas.height = Math.max(1, Math.round(h * scale))
   const ctx = canvas.getContext('2d')
   ctx.imageSmoothingEnabled = true
   ctx.drawImage(image, x, y, w, h, 0, 0, canvas.width, canvas.height)
   for (const quality of [.86, .76, .66]) {
    const jpeg = canvas.toDataURL('image/jpeg', quality)
    if (!jpeg?.startsWith('data:image/jpeg;base64,/9j/')) return ''
    if (jpeg.length <= 75500) return jpeg
   }
  }
 } catch (_) {}
 return ''
}
module.exports = { computeBox, renderCropJpeg }
