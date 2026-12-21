const assert = require('node:assert/strict')
const test = require('node:test')
const review = require('../miniprogram/utils/photo-review')
const previewMatte = require('../miniprogram/dishmodel/preview-matte')
const classifier = require('../miniprogram/dishmodel/classifier')
const foodnet = require('../miniprogram/dishmodel/foodnet')
const live = require('../miniprogram/vision/live')
const matte = require('../miniprogram/utils/frame-matte')

let definition
global.Page = p => { definition = p }
require('../miniprogram/pages/index/index')
delete global.Page

test('photo-review fixes bakery, bagel, mushroom, spice, and household category collisions', () => {
  const cases = [
    ['肉桂面包', '主食'], ['肉桂吐司', '主食'], ['肉松面包', '主食'],
    ['贝果', '主食'], ['蓝莓贝果', '主食'], ['牛角包', '主食'], ['法棍', '主食'],
    ['吐司', '主食'], ['魔芋面', '主食'], ['方便面', '主食'],
    ['肉桂', '调味品'], ['蒸鱼豉油', '调味品'], ['鱼露', '调味品'],
    ['辣椒油', '调味品'], ['胡椒粉', '调味品'], ['花椒', '调味品'], ['沙茶酱', '调味品'],
    ['贝贝南瓜', '蔬菜菌菇'], ['蟹味菇', '蔬菜菌菇'], ['鸡腿菇', '蔬菜菌菇'],
    ['茶树菇', '蔬菜菌菇'], ['奶油南瓜', '蔬菜菌菇'],
    ['薯片', '饮品零食'], ['芝士蛋糕', '饮品零食'], ['蛋挞', '饮品零食'],
    ['哈密瓜', '水果'], ['西瓜', '水果'], ['百香果', '水果'],
    ['矿泉水瓶', '生活用品'], ['砧板', '生活用品'],
    ['燕麦奶', '饮品'], ['牛奶', '饮品'], ['苹果汁', '饮品'],
    ['肥牛', '肉禽'], ['花甲', '水产'], ['皮蛋', '蛋奶豆品'], ['豆干', '蛋奶豆品']
  ]
  for (const [name, expected] of cases) {
    assert.equal(review.category(name), expected, `${name} should be ${expected}`)
  }
})

test('preview-matte.isolateMask40 removes disconnected corner scrap while preserving centered subject', () => {
  const alpha = new Uint8Array(1600)
  // Main centered subject (10..30, 12..32)
  for (let y = 12; y < 32; y++) for (let x = 10; x < 30; x++) alpha[y * 40 + x] = 255
  // Disconnected scrap at top-left border (2..9, 0..5)
  for (let y = 0; y < 6; y++) for (let x = 2; x < 10; x++) alpha[y * 40 + x] = 255
  const clean = previewMatte.isolateMask40(alpha)
  assert.equal(clean[20 * 40 + 20], 255)
  assert.equal(clean[2 * 40 + 5], 0)
})

test('scanDish registers fast neural cutout sticker even when object requires non-food check (tumbler)', t => {
  const mask = new Uint8Array(1600)
  for (let y = 6; y < 34; y++) for (let x = 12; x < 28; x++) mask[y * 40 + x] = 255
  t.mock.method(foodnet, 'available', () => true)
  t.mock.method(foodnet, 'infer', () => ({ logits: new Float32Array([0.1, 0.2, 0.3]), gap: new Float32Array(1024), mask, names: ['a', 'b', 'c'], table: false }))
  t.mock.method(foodnet, 'decide', () => ({ needObjectCheck: true, mask }))
  let draw = null
  const res = classifier.scanDish(new Uint8ClampedArray(160 * 160 * 4), null, () => ({ width: 160, height: 160, data: new Uint8ClampedArray(160 * 160 * 4) }), {
    onSticker: fn => { draw = fn }
  })
  assert.equal(res, null)
  assert.equal(typeof draw, 'function')
  assert.equal(draw.fast, true)
})

test('online fridge scanLocalPhoto passes fastPantry=true and renders decoupled fast sticker on empty name', async t => {
  const png = 'data:image/png;base64,iVBORw0KGgo='
  let seenOpts
  t.mock.method(review, 'subject', async (_path, opts) => {
    seenOpts = opts
    const draw = () => png
    draw.fast = true
    opts.onSticker?.(draw)
    return null
  })
  const p = {
    ...definition, active: true, fridgeScope: {},
    data: { ...structuredClone(definition.data), editor: true, editorTarget: 'fridge', backendConfigured: true },
    setData(patch, done) { Object.assign(this.data, patch); done?.() }
  }
  const scan = { started: Date.now() }
  p.captureDraft = { path: 'data:image/jpeg;base64,/9j/AA', started: Date.now(), ready: Date.now(), fridgeScan: scan }
  await p.scanLocalPhoto(p.captureDraft.path, scan)
  assert.equal(seenOpts.fastPantry, true)
  assert.equal(p.data.localSticker, png)
})

test('fridge live viewfinder accepts non-tentative pantry matches and builds instant snapshot', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 2000 })
  const jpeg = 'data:image/jpeg;base64,/9j/AAAA'
  const png = 'data:image/png;base64,iVBORw0KGgo='
  t.mock.method(matte, 'original', () => jpeg)
  t.mock.method(require('../miniprogram/vision/grocery'), 'recognize', async () => null)
  const pantryMatch = { name: '贝果', kind: '食物', source: 'pantry', score: 0.31, margin: 0.04, tentative: false }
  const tracker = live.tracking({}, () => {}, false, async () => pantryMatch, null, null, () => png)
  const frame = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(90).buffer }
  await tracker.frame(frame)
  assert.equal(tracker.snapshot(), null)
  t.mock.timers.tick(125)
  await tracker.frame(frame)
  const snap = tracker.snapshot()
  assert.ok(snap)
  assert.equal(snap.match.name, '贝果')
  assert.equal(snap.sticker, png)
  tracker.stop()
})

test('preview-matte.isolateMask40 preserves centered side-by-side multi-pack', () => {
  const alpha = new Uint8Array(1600)
  for (let y = 10; y < 30; y++) {
    for (let x = 6; x < 19; x++) alpha[y * 40 + x] = 255
    for (let x = 21; x < 34; x++) alpha[y * 40 + x] = 255
  }
  const clean = previewMatte.isolateMask40(alpha)
  assert.equal(clean[20 * 40 + 12], 255)
  assert.equal(clean[20 * 40 + 27], 255)
})

test('live.js falls back to matte.preview when custom render returns empty', async t => {
  t.mock.timers.enable({ apis: ['Date', 'setTimeout'], now: 4000 })
  t.mock.method(matte, 'original', () => 'data:image/jpeg;base64,/9j/AA')
  t.mock.method(matte, 'preview', () => 'data:image/png;base64,FALLBACK')
  t.mock.method(require('../miniprogram/vision/grocery'), 'recognize', async () => null)
  const tracker = live.tracking({}, () => {}, false, async () => ({ name: '贝果', kind: '食物', source: 'pantry', score: 0.35, margin: 0.05, tentative: false }), null, null, () => undefined)
  const frame = { width: 160, height: 160, data: new Uint8Array(160 * 160 * 4).fill(90).buffer }
  await tracker.frame(frame)
  t.mock.timers.tick(125)
  await tracker.frame(frame)
  assert.equal(tracker.snapshot()?.sticker, 'data:image/png;base64,FALLBACK')
  tracker.stop()
})

test('scanLocalPhoto commits fast onSticker immediately, respects showFrameSource, and holds tentative fridge guesses out of fridgeCandidates', async t => {
  const png = 'data:image/png;base64,INSTANT'
  let release
  const pending = new Promise(r => { release = r })
  t.mock.method(review, 'subject', async (_path, opts) => {
    const draw = () => png
    draw.fast = true
    draw.early = true
    opts.onSticker?.(draw)
    await pending
    return { name: '全麦面包', kind: '食物', source: 'pantry', score: 0.26, margin: 0.002, tentative: true }
  })
  const p = {
    ...definition, active: true, fridgeScope: {},
    data: { ...structuredClone(definition.data), editor: true, editorTarget: 'fridge', backendConfigured: true },
    setData(patch, done) { Object.assign(this.data, patch); done?.() }
  }
  const scan = { started: Date.now() }
  p.captureDraft = { path: 'data:image/jpeg;base64,/9j/AA', started: Date.now(), ready: Date.now(), fridgeScan: scan }
  const job = p.scanLocalPhoto(p.captureDraft.path, scan)
  await Promise.resolve()
  // Instant sticker already visible while classification is still pending!
  assert.equal(p.data.localSticker, png)
  release()
  await job
  // Tentative pantry guess shown on subject card, NOT auto-committed into saveable fridgeCandidates
  assert.equal(p.data.subject?.name, '全麦面包')
  assert.equal(p.data.fridgeCandidates.length, 0)
})

test('real dishvocab/vocab-weights.js packs all 582 open-vocab and at least 309 pantry prototypes consistently', () => {
  const raw = require('../miniprogram/dishvocab/vocab-weights')
  assert.equal(raw.v, 3)
  assert.equal(raw.dim, 512)
  assert.equal(raw.vNames.length, 582)
  assert.equal(raw.vGroups.length, 582)
  assert.ok(raw.pNames.length >= 309)
  assert.equal(raw.pUnits.length, raw.pNames.length)
  for (const item of ['贝果', '法棍', '全麦面包', '蒜香面包', '燕麦奶', '生菜', '吐司']) {
    assert.ok(raw.pNames.includes(item), `pNames missing ${item}`)
  }
  for (const dish of ['烤肉', '蒜香面包', '全麦面包', '牛角包', '鸡蛋灌饼']) {
    assert.ok(raw.vNames.includes(dish), `vNames missing ${dish}`)
  }
  assert.equal(Buffer.from(raw.vW, 'base64').length, raw.vNames.length * raw.dim)
  assert.equal(Buffer.from(raw.pW, 'base64').length, raw.pNames.length * raw.dim)
})
