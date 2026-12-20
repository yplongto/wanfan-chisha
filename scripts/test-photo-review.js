const assert = require('node:assert/strict')
const test = require('node:test')
const { readFileSync } = require('node:fs')
const { runInNewContext } = require('node:vm')
const review = require('../miniprogram/utils/photo-review')
const { captureModeControls } = require('../miniprogram/utils/capture-mode')

// WeChat supplies a callback-based require for the local vision subpackage.
function loadReview(loadScene, wx = { createOffscreenCanvas() {} }) {
  const module = {}
  runInNewContext(readFileSync(require.resolve('../miniprogram/utils/photo-review'), 'utf8'), {
    module, wx, setTimeout, clearTimeout,
    require(path, success, fail) {
      assert.equal(path, '../vision/scene.js')
      loadScene(success, fail)
    }
  })
  return module.exports
}

test('camera explains automatic uploads and supports confirmation of household objects', () => {
  const template = readFileSync(require.resolve('../miniprogram/pages/index/index.wxml'), 'utf8')
  assert.doesNotMatch(template, /不上传照片|照片不上传/)
  assert.match(template, /自动上传并抠图/)
  assert.match(template, /填入物品/)
  assert.match(template, /fridgeText \|\| fridgeCandidates.length > 0/)
  assert.match(template, /bindtap="analyzeDishPhoto"/)
  assert.equal(typeof captureModeControls.analyzeDishPhoto, 'function')
})

test('the local subpackage reads the selected path once and returns its label', async t => {
  const apple = { name: '苹果', kind: '食物' }
  const read = t.mock.fn(async () => apple)
  const local = loadReview(success => success({ read }))
  const photo = 'wxfile://tmp_apple.jpg'
  assert.equal(await local.subject(photo), apple)
  assert.equal(read.mock.callCount(), 1)
  assert.equal(read.mock.calls[0].arguments[0], photo)
})

test('missing canvas, missing subpackage and decoder failures allow manual entry', async t => {
  const load = t.mock.fn()
  assert.equal(await loadReview(load, {}).subject('local'), null)
  assert.equal(await loadReview(load).subject(''), null)
  assert.equal(load.mock.callCount(), 0)
  const missing = loadReview((success, fail) => fail())
  assert.equal(await missing.subject('local'), null)
  const broken = loadReview(success => success({ read: async () => { throw Error('decode') } }))
  assert.equal(await broken.subject('local'), null)
  const incomplete = loadReview(success => setImmediate(() => success({})))
  assert.equal(await incomplete.subject('local'), null)
})

test('a subpackage that arrives after the deadline never starts inference', async t => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let loaded
  const local = loadReview(success => { loaded = success })
  const pending = local.subject('local')
  t.mock.timers.tick(5000)
  assert.equal(await pending, null)
  const read = t.mock.fn(async () => null)
  loaded({ read })
  assert.equal(read.mock.callCount(), 0)
})

test('open vocabulary checks the classifier labels before scoring a class prototype', () => {
  const module = {}
  const names = ['螃蟹', '豆腐']
  const weights = {
    names, vNames: ['咖喱蟹'], vGroups: ['菜品'],
    vW: new Int8Array(128), vS: [1], cW: new Int8Array(256), cS: [1, 1], cLim: new Float32Array(6)
  }
  weights.cW[0] = 1
  runInNewContext(readFileSync(require.resolve('../miniprogram/dishvocab/vocab'), 'utf8'), {
    module, wx: { base64ToArrayBuffer: value => value },
    require(path) { assert.equal(path, './vocab-weights'); return weights }
  })
  const { evaluateOpenVocab } = module.exports
  const clip = new Float32Array(128)
  clip[0] = 1
  assert.equal(evaluateOpenVocab(clip, 0, '螃蟹').protoSim, 1)
  assert.equal(evaluateOpenVocab(clip, 0, '螃蟹', [...names]).protoSim, 1)
  assert.equal(evaluateOpenVocab(clip, 0, '螃蟹', ['螃蟹']), null)
  assert.equal(evaluateOpenVocab(clip, 0, '豆腐', ['豆腐', '螃蟹']), null)
  assert.equal(evaluateOpenVocab(clip, 2, undefined, names), null)
})

function reconcile(local, subject, ingredients = []) {
  return captureModeControls.dishSuggestions.call({
    data: { draft: { ingredients: [] } },
    suggestedIngredients: match => (match.items || []).map(name => ({ name }))
  }, local, { subject, ingredients })
}

test('a cloud pet or household match vetoes even a confident local dish and its ingredients', () => {
  const local = { name: '彩椒炒肉', kind: '食物', source: 'dish', items: ['彩椒', '猪肉'] }
  for (const [kind, name] of [['宠物', '猫'], ['生活用品', '水杯']]) {
    for (const tentative of [true, false]) {
      const subject = { kind, name, source: 'semantic', tentative }
      assert.deepEqual(reconcile(local, subject, ['鸡蛋']), { subject, localPhoto: false, dishPicks: [] })
    }
  }
})

test('an unfamiliar cloud dish can refine a local ingredient even with two cloud alternatives', () => {
  const local = { name: '螃蟹', kind: '食物', source: 'semantic', tentative: false, items: ['螃蟹'] }
  const cloud = { ...local, name: '咖喱蟹', tentative: true, items: [], alternatives: ['蒸螃蟹', '避风塘炒蟹'] }
  const result = reconcile(local, cloud)
  assert.equal(result.subject.name, cloud.name)
  assert.equal(result.subject.tentative, true)
  assert.equal(result.localPhoto, false)
  assert.deepEqual(result.subject.alternatives, ['螃蟹', '蒸螃蟹'])
  assert.deepEqual(result.dishPicks, [])
  assert.equal(reconcile(local, { ...cloud, name: '麻婆豆腐' }).subject.name, local.name)
})

test('a cloud title or its ingredient list can identify a more specific dish', () => {
  const local = { name: '玉米', kind: '食物', source: 'dish', items: ['玉米'] }
  for (const [name, items] of [['玉米浓汤', []], ['松仁金粟', ['玉米', '松仁']]]) {
    const result = reconcile(local, { name, items, kind: '食物', source: 'semantic', tentative: true })
    assert.equal(result.subject.name, name)
    assert.deepEqual(result.subject.alternatives, ['玉米'])
    assert.deepEqual(result.dishPicks.map(row => row.name), items)
  }
})

test('local classifier uses the verified MobileNet graph and normalizes output', t => {
  const model = require('../miniprogram/vision/weights')
  const raw = Buffer.from(model.bytes, 'base64')
  const hash = require('node:crypto').createHash('sha1').update('blob ' + raw.length + '\0').update(raw).digest('hex')
  assert.equal(hash, '9e1cfe5f512774a651ce19aab416789463b69665')
  global.wx = { base64ToArrayBuffer: s => Uint8Array.from(Buffer.from(s, 'base64')).buffer }
  t.after(() => { delete global.wx })
  const image = new Uint8Array(160 * 160 * 4)
  const probs = require('../miniprogram/vision/mobile').infer(image)
  assert.equal(probs.length, 1001)
  assert.ok(Math.abs(probs.reduce((a, b) => a + b) - 1) < 1e-6)
})

test('group cat classes, reject diffuse matches and require visual evidence for a thermos', () => {
  const { describe } = require('../miniprogram/vision/scene')
  const rgba = new Uint8Array(160 * 160 * 4)
  for (let i = 0; i < rgba.length; i += 4) rgba.set(i < 160 * 32 * 4 ? [70, 70, 70, 255] : [225, 180, 120, 255], i)
  const scores = Array(1001).fill(.0001)
  assert.equal(describe(scores, rgba), null)
  scores[282] = .12
  scores[283] = .17
  assert.equal(describe(scores, rgba).name, '橘色猫咪')
  scores[774] = .48
  assert.equal(describe(scores, rgba).name, '瓶罐')
  scores[504] = .07
  assert.equal(describe(scores, rgba).name, '疑似保温杯')
})

test('fridge category hints distinguish food, condiments and household items', () => {
  for (const item of ['火锅底料', '芝麻酱', '辣椒酱']) assert.equal(review.describe(item).kind, '调味品')
  for (const item of ['保温杯', '洗发水', '烘焙纸', '调料罐']) assert.equal(review.describe(item).kind, '生活用品')
  assert.equal(review.describe('鸡蛋').kind, '蛋奶豆品')
  assert.equal(review.describe('苹果').kind, '水果')
  assert.equal(review.describe('未知物品').kind, '待分类')
})

test('grocery prototypes fit the mobile encoder and corrections are isolated by fridge scope', async t => {
  const grocery = require('../miniprogram/vision/grocery')
  const bank = require('../miniprogram/vision/grocery-model')
  global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }
  t.after(() => { delete global.wx })
  const pixels = new Uint8ClampedArray(160 * 160 * 4)
  for (let i = 0; i < pixels.length; i += 4) pixels.set([i % 179, (i >> 4) % 255, i % 253, 255], i)
  const size = (await grocery.features(pixels)).length
  for (const [, data] of bank) assert.equal(Buffer.from(data, 'base64').length, size)
  const scope = {}
  let confirm
  assert.equal(await grocery.recognize(pixels, scope, learn => { confirm = learn }), null)
  assert.equal(scope.examples, undefined)
  confirm('香菜')
  assert.equal((await grocery.recognize(pixels, scope)).name, '香菜')
  assert.equal(await grocery.recognize(pixels, {}), null)
  confirm('芹菜碎')
  assert.equal(scope.examples.length, 1)
  assert.equal((await grocery.recognize(pixels, scope)).name, '芹菜碎')
  assert.equal(review.category('鸡琵琶腿'), '肉禽')
  assert.equal(review.category('辣椒面'), '调味品')
  assert.equal(review.category('猪肉梅干菜锅盔'), '主食')
})
