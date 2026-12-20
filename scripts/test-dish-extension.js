const assert = require('node:assert/strict')
const test = require('node:test')
const { choose } = require('../miniprogram/dishmodel/classifier')
const foodnet = require('../miniprogram/dishmodel/foodnet')
const vocab = require('../miniprogram/dishvocab/vocab')

global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }

test('exported FoodNet and dishvocab cover all 203 supervised classes and 557 open-vocab labels in order', () => {
  const model = foodnet.load()
  const bank = vocab.load()
  assert.ok(model && bank)
  assert.equal(model.names.length, 203)
  assert.deepEqual(bank.names, model.names)
  assert.equal(new Set(model.names).size, 203)
  assert.ok(model.names.includes('农家小炒肉') && model.names.includes('蒜蓉油麦菜'))
  assert.ok(bank.vNames.length >= 500)
  for (const unfamiliar of ['三明治', '华夫饼', '提拉米苏', '章鱼小丸子', '越南河粉']) {
    assert.ok(bank.vNames.includes(unfamiliar), `open-vocab bank must include ${unfamiliar}`)
  }
  assert.ok(bank.dim === 128 || bank.dim === 512)
  const evaluate = (features, names = model.names) => bank.dim === 128
    ? vocab.evaluateOpenVocab(features, 0, model.names[0], names)
    : vocab.evaluateOpenVocab(null, 0, model.names[0], names, features)
  const unit = new Float32Array(bank.dim === 128 ? 128 : 1024)
  unit[0] = 1
  const out = evaluate(unit)
  assert.ok(out && Number.isFinite(out.protoSim) && Number.isFinite(out.topSim))
  assert.equal(evaluate(unit, model.names.slice().reverse()), null)
  assert.equal(evaluate(new Float32Array(64)), null)
})

function sample(affinity, logits, extra) {
  const names = ['包子', '白粥', '面包', '米饭', '蛋糕', '饼干']
  return { names, affinity, logits, scores: names.map(() => -.3),
    extension: { names: [...names, '馒头'], logits: [0, 0, 0, 0, 0, 0, extra] } }
}

test('new dishes require food evidence and never supply unconfirmed ingredients', () => {
  const ambiguous = [0, 0, 0, 0, 0, 0]
  const view = sample(.75, ambiguous, 8)
  const result = choose(view, view)
  assert.equal(result.name, '馒头')
  assert.ok(result.tentative)
  assert.deepEqual(result.items, [])
  assert.equal(choose(sample(.33, ambiguous, 10)), null)
  assert.equal(choose(sample(.75, ambiguous, .01)), null)
  assert.equal(choose(sample(.75, [12, 0, 0, 0, 0, 0], 10)).name, '包子')
  assert.equal(choose(null, view), null)
})

test('a weak known prediction only returns with independent corroboration', () => {
  const view = sample(.75, [.3, .2, .1, 0, 0, 0], 0)
  const other = sample(.75, [.26, .30, .1, 0, 0, 0], 0)
  view.extension.logits[0] = other.extension.logits[0] = 9
  assert.equal(choose({ ...view, extension: undefined }, { ...other, extension: undefined }), null)
  const result = choose(view, other)
  assert.equal(result.name, '包子')
  assert.ok(result.tentative && !result.stable)
  assert.deepEqual(result.items, [])
  assert.equal(choose(view), null)
  assert.equal(choose({ ...view, affinity: .22 }, { ...other, affinity: .23 }), null)
})
