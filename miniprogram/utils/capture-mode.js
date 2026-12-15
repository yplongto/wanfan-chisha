const { normalizeIngredients } = require('./ingredients')
const api = require('./backend-client')
const media = require('./media-sync')
const review = require('./photo-review')

const captureModeData = {
  localPhoto: false, hasOriginal: false, photoTiming: '',
  manualFoods: ['鸡蛋', '番茄', '土豆', '红薯', '青菜']
}

function candidates(items) {
  const rows = new Map()
  for (const raw of Array.isArray(items) ? items.slice(0, 40) : []) {
    const [item] = normalizeIngredients([typeof raw === 'string' ? { name: raw } : raw])
    if (!item || raw.kind === '宠物') continue
    if (raw.kind === '生活用品') item.name = item.name.replace(/^疑似/, '') || item.name
    const category = review.category(item.name, raw.category || raw.kind)
    if (!rows.has(item.name) || item.amount) rows.set(item.name, { ...item, category, rowId: rows.size + '-' + item.name })
  }
  return [...rows.values()]
}

async function analyze(ref, mode, text) {
  if (!media.isUserMediaRef(ref)) return []
  const media_id = ref.slice('collab-media://'.length)
  const result = await api.photoRequest(api.analyzeCollabPhoto({ media_id, mode, text }))
  return candidates(result?.ingredients || result?.items)
}

const captureModeControls = {
  showOriginal() {
    const path = this.captureDraft?.path || this.captureDraft?.saved
    if (path) wx.previewImage({ urls: [path] })
  },

  // The preview, recognition and a quick save all share this one upload.
  cutoutCapture(photo) {
    const draft = this.captureDraft
    if (draft.upload) return draft.upload
    const fridge = this.data.editorTarget === 'fridge'
    const current = () => this.captureDraft === draft
    const onCutout = cutout => { draft.cutout = cutout }
    // Keep results on this draft: the same media ID can be analyzed with different text.
    const options = { removeBg: true, current, onCutout }
    if (fridge && !this.data.editingFridgeName && !draft.skipAnalysis) {
      options.analyzeMode = 'fridge'
      options.analyzeText = this.data.fridgeText.trim()
      options.onAnalysis = analysis => { draft.analysis = analysis }
    }
    draft.upload = media.preparePhotoForSync(photo, true, options).then(ref => {
      if (!current()) return ''
      if (!media.isUserMediaRef(ref)) throw new Error('照片上传失败，请重试。')
      draft.ref = ref
      this.setData({ [fridge ? 'fridgePhotoRef' : 'photoRef']: ref })
      media.resolveMediaRef(ref).then(path => {
        if (current() && path) this.setData({ [fridge ? 'fridgePhoto' : 'photo']: path })
      }).catch(() => {})
      return ref
    }).catch(error => {
      draft.upload = null
      draft.failed = true
      throw error
    })
    return draft.upload
  },

  async processCapture(photo) {
    const draft = this.captureDraft
    const fridge = this.data.editorTarget === 'fridge'
    const current = () => draft === this.captureDraft && !draft.skipAnalysis
    this.setData({ processingPhoto: true, photoTiming: '正在云端抠图…' })
    try {
      const ref = await this.cutoutCapture(photo)
      if (!current()) return
      if (!fridge || this.data.editingFridgeName) {
        return this.setData({ photoTiming: draft.cutout === false ? '照片已上传' : '云端抠图完成' })
      }
      if (!draft.analysis) this.setData({ photoTiming: '正在识别物品…' })
      const rows = draft.analysis ? candidates(draft.analysis.ingredients) : await analyze(ref, 'fridge', this.data.fridgeText.trim())
      if (!current()) return
      if (rows.length) {
        const single = rows.length === 1 && rows[0]
        const subject = single?.category === '生活用品' ? { ...single, kind: single.category } : null
        this.setData({ fridgeCandidates: rows, subject, photoTiming: '云端识别完成，请核对物品' })
        return
      }
    } catch (_) {
      if (!current() || this.data.analyzing) return
      if (this.data.editingFridgeName) return this.setData({ photoTiming: '抠图暂不可用，可重拍或保存时重试' })
    } finally {
      if (current()) this.setData({ processingPhoto: false })
    }
    if (current()) return this.scanLocalPhoto(photo)
  },

  async analyzeDishPhoto() {
    const { draft, photo, photoRef, editorTarget, backendConfigured } = this.data
    if (editorTarget === 'fridge' || this.data.saving || this.data.analyzing || (!photo && !photoRef)) return
    const session = this.captureDraft
    const request = this.dishAnalysis = {}
    const current = () => request === this.dishAnalysis && session === this.captureDraft && this.data.editor
    this.stopPhotoScan()
    this.setData({ analyzing: true, editorMessage: '' })
    try {
      let ref = photoRef
      if (!ref && backendConfigured && session) ref = await this.cutoutCapture(session.path || session.saved)
      if (!current()) return
      const text = [draft.title, draft.notes].filter(Boolean).join('\n').trim().slice(0, 500)
      const rows = backendConfigured ? await analyze(ref, 'recipe', text) : []
      if (!current()) return
      const food = rows.filter(row => row.category !== '生活用品')
      if (food.length) {
        const known = new Set(draft.ingredients.map(row => row.name.trim()))
        const dishPicks = food.filter(row => !known.has(row.name)).map(row => ({ ...row, source: '云端识别' }))
        this.setData({ dishPicks, subject: null, editorMessage: dishPicks.length ? '' : '没有新的食材候选。' })
        return
      }
    } catch (_) {
      // Keep the photo and all manual edits if the service is unavailable.
    } finally {
      if (current()) this.setData({ analyzing: false })
    }
    if (current()) return this.scanLocalPhoto(session?.path || photo)
  },

  useFridgeSubject(event) {
    const { subject, fridgeText, fridgeBusy, editingFridgeName } = this.data
    if (fridgeBusy || editingFridgeName || fridgeText.trim() || !subject?.name || subject.kind === '宠物') return
    const choice = event?.currentTarget?.dataset?.food
    const row = this.data.fridgeCandidates?.[0] || subject
    const name = subject.alternatives?.includes(choice) ? choice : row.name
    const quantity = row.amount ? ' ' + row.amount + (row.unit || '') : ''
    this.setData({ fridgeText: name + quantity, fridgeMessage: '' })
    this.dismissSubject()
  },

  editFridgeCandidate(event) {
    const { index, field } = event.currentTarget.dataset
    const rows = this.data.fridgeCandidates.slice()
    if (this.data.fridgeBusy || !rows[index] || !['name', 'amount', 'unit'].includes(field)) return
    const value = event.detail.value
    rows[index] = { ...rows[index], [field]: value }
    if (field === 'name') rows[index].category = review.category(value)
    this.setData({ fridgeCandidates: rows, subject: null, fridgeMessage: '' })
  },

  removeFridgeCandidate(event) {
    if (this.data.fridgeBusy) return
    const index = Number(event.currentTarget.dataset.index)
    this.setData({ fridgeCandidates: this.data.fridgeCandidates.filter((_, i) => i !== index), subject: null })
  }
}

module.exports = { captureModeData, captureModeControls, candidates }
