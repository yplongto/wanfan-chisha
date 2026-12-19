const assert = require('node:assert/strict')
const test = require('node:test')
const { infer } = require('../miniprogram/vision/mobile')
const { transform } = require('../miniprogram/dishmodel/context')
const { expanded, project } = require('../miniprogram/dishmodel/patches')
const { choose } = require('../miniprogram/dishmodel/classifier')
const { names } = require('../miniprogram/dishmodel/weights')

global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }

test('all 25 cells stay in their own rows at both projection widths', () => {
  for (const rows of [128, 224]) {
    const input = Float32Array.from({ length: 25 * 3 }, (_, i) => i + 1)
    const weights = Int8Array.from({ length: rows * 3 }, (_, i) => i % 8 - 2)
    const scale = new Float32Array(rows).fill(.25)
    const bias = Float32Array.from({ length: rows }, (_, i) => i / 2)
    const actual = transform(input, 3, { weights, scale, bias })
    assert.equal(actual.length, 25 * rows)
    for (let cell = 0; cell < 25; cell++) {
      for (let row = 0; row < rows; row++) {
        let dot = 0
        for (let j = 0; j < 3; j++) dot += input[cell * 3 + j] * weights[row * 3 + j]
        assert.equal(actual[cell * rows + row], Math.max(0, dot * scale[row] + bias[row]))
      }
    }
  }
})

test('quantized extension agrees with float logits and preserves label order', () => {
  const pixels = new Uint8ClampedArray(160 * 160 * 4)
  for (let y = 0; y < 160; y++) {
    for (let x = 0; x < 160; x++) pixels.set([x, y, 255 - x, x + y], (y * 160 + x) * 4)
  }
  let map, mean
  infer(pixels, false, false, undefined, (vector, patches) => { mean = vector; map = patches })
  const before = [map.slice(), mean.slice()]
  const match = expanded(map, mean, names)
  assert.deepEqual(match.names.slice(0, names.length), names)
  assert.equal(new Set(match.names).size, match.logits.length)
  assert.ok(match.names.includes('农家小炒肉') && match.names.includes('蒜蓉油麦菜'))
  assert.deepEqual(match.logits.slice(0, names.length), project(map, mean, names))
  // Float32 outputs from the training checkpoint on the same frozen features.
  for (const [i, value] of [[0, -1.299], [19, 3.480], [72, 5.102], [124, -3.252],
    [125, 1.977], [129, 1.631], [144, 4.682], [150, 2.290], [163, -3.350]]) {
    assert.ok(Math.abs(match.logits[i] - value) < .10)
  }
  assert.deepEqual([map, mean], before)
  assert.equal(expanded(map, mean, names.slice().reverse()), null)
  assert.equal(expanded(map.slice(1), mean, names), null)
  assert.equal(expanded(map, mean.slice(1), names), null)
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
