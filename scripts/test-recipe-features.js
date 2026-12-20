const assert = require('node:assert/strict')
const test = require('node:test')
const { infer } = require('../miniprogram/vision/mobile')
const head = require('../miniprogram/dishmodel/classifier')
const foodnet = require('../miniprogram/dishmodel/foodnet')
const vocab = require('../miniprogram/dishvocab/vocab')

global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }
const pixels = new Uint8ClampedArray(160 * 160 * 4)
for (let y = 0; y < 160; y++) {
  for (let x = 0; x < 160; x++) pixels.set([x, y, 255 - x, x + y], (y * 160 + x) * 4)
}

test('full inference exposes unrounded layer 26 means once and preserves every score', () => {
  const vectors = []
  const scores = infer(pixels, false, false, undefined, vector => vectors.push(vector))
  assert.deepEqual(scores, infer(pixels))
  assert.equal(vectors.length, 1)
  const [vector] = vectors
  assert.ok(vector instanceof Float32Array)
  assert.equal(vector.length, 512)
  // Channel sums from the original 5×5 feature map for this gradient.
  for (const [channel, sum] of [[4, 44], [128, 3468], [256, 2001], [510, 313]]) {
    assert.equal(vector[channel], Math.fround(sum / 25))
  }
})

test('compact inference and cancellation during the final layer never publish features', async t => {
  const unexpected = () => assert.fail('unexpected recipe embedding')
  const small = pixels.slice(0, 64 * 64 * 4)
  assert.deepEqual(infer(small, false, true, undefined, unexpected), infer(small, false, true))

  // Count clock reads on an uninterrupted run, then pause at the last yield.
  let ticks = 0, pauseAt = Infinity
  t.mock.method(Date, 'now', () => ++ticks >= pauseAt ? 12 : 0)
  infer(pixels, true)
  pauseAt = ticks
  ticks = 0
  let cancelled = false
  const pending = infer(pixels, true, false, () => cancelled, unexpected)
  cancelled = true
  assert.equal(await pending, null)
})

test('exported FoodNet handles legacy rank null and produces 203 finite logits, finite GAP and usable CLIP features', () => {
  assert.equal(head.rank(new Float32Array(512)), null)
  assert.equal(head.rank(new Float32Array(256)), null)
  const model = foodnet.load()
  assert.ok(model)
  assert.equal(model.layers.length, 43)
  assert.equal(new Set(model.names).size, 203)
  assert.ok(model.names.includes('宫保鸡丁') && model.names.includes('番茄炒蛋'))
  const out = foodnet.infer(pixels, false)
  assert.equal(out.logits.length, 203)
  assert.ok(out.logits.every(Number.isFinite))
  assert.equal(out.gap.length, 1024)
  assert.ok(out.gap.every(Number.isFinite))
  if (out.clip !== null) {
    assert.equal(out.clip.length, 128)
    const norm = Math.hypot(...out.clip)
    assert.ok(Math.abs(norm - 1) < 1e-4)
  } else {
    const result = vocab.evaluateOpenVocab(null, 0, model.names[0], model.names, out.gap)
    assert.equal(result?.dim, 512)
    assert.ok(Number.isFinite(result.protoSim))
    assert.ok(Number.isFinite(result.topSim))
  }
})

test('unrelated photos and ambiguous dishes are not confidently turned into ingredients', () => {
  const names = ['麻婆豆腐', '宫保鸡丁', '红烧肉', '小笼包']
  const sample = (scores, affinity = .75) => ({ names, scores, affinity })
  assert.equal(head.choose(sample([.8, -.5, -.9, -.5], .32)), null)
  assert.equal(head.choose(sample([-.8, -.85, -.92, -.96])), null)
  const match = head.choose(sample([.3, -.3, -.7, -.8]))
  assert.equal(match.name, names[0])
  assert.equal(match.tentative, false)
  const unsure = head.choose(sample([0, -.1, -.4, -.9]), sample([-.1, .2, -.4, -.9]))
  assert.equal(unsure.tentative, true)
  assert.deepEqual(unsure.items, [])
  assert.ok(unsure.alternatives.includes('麻婆豆腐'))
  assert.ok(unsure.alternatives.length <= 2)
})

test('patch snapshot remains intact across subsequent MobileNet inferences', () => {
  let map, mean
  const original = infer(pixels)
  assert.deepEqual(infer(pixels, false, false, undefined, (vector, patches) => {
    mean = vector
    map = patches
  }), original)
  assert.ok(map instanceof Uint8Array)
  assert.equal(map.length, 100 * 256)
  assert.equal(mean.length, 512)
  const stable = map.slice()
  infer(new Uint8ClampedArray(pixels.length))
  assert.deepEqual(map, stable)
})

test('a confident dish and a weak match do not share ingredient suggestions', () => {
  const names = ['番茄炒蛋', '蒸蛋', '面包', '包子', '炸鸡', '牛排']
  const sample = (logits, affinity = .78) => ({ names, scores: logits.map(() => 0), affinity, logits })
  const easy = head.choose(sample([10, 1, 0, 0, 0, 0]))
  assert.equal(easy.name, '番茄炒蛋')
  assert.ok(easy.stable && !easy.tentative)
  assert.deepEqual(easy.items, [])
  const close = head.choose(sample([4.2, 4.1, 0, 0, 0, 0]))
  assert.ok(close.tentative)
  assert.deepEqual(close.items, [])
  assert.deepEqual(close.alternatives, ['蒸蛋'])
  assert.equal(head.choose(sample([10, 1, 0, 0, 0, 0], .2)), null)
  assert.equal(head.choose(sample([0, 0, 0, 0, 0, 0])), null)
})

test('one crop missing texture cannot suppress or change the other crop’s dish vote', () => {
  const names = ['番茄炒蛋', '蒸蛋', '面包', '包子']
  const valid = { names, affinity: .76, scores: [-.9, .8, -.8, -.7], logits: [9, 0, 0, 0] }
  const crop = { names, affinity: .38, scores: [-.9, -.7, 1, -.4] }
  const match = head.choose(valid)
  assert.equal(match.name, '番茄炒蛋')
  assert.deepEqual(head.choose(valid, crop), match)
  assert.deepEqual(head.choose(crop, valid), match)
})

test('agreement between two weak out-of-domain crops is insufficient evidence for food', () => {
  const names = ['蒸蛋', '冰淇淋', '花菜', '葡萄']
  const weak = { names, scores: [-.9, -.8, -.9, -.9], affinity: .59, logits: [0, .6, .1, .2] }
  assert.equal(head.choose(weak, weak), null)
  const near = { ...weak, scores: [-.9, .4, -.9, -.9] }
  assert.equal(head.choose(near, near).tentative, true)
})

test('a confident detail view survives an inconclusive blend as a suggestion only', () => {
  const names = ['番茄炒蛋', '蒸蛋', '面包', '包子', ...Array.from({ length: 8 }, (_, i) => '候选' + i)]
  const sample = (logits, affinity = .78) => ({
    names, scores: names.map(() => -.2), affinity, logits: [...logits, ...Array(9).fill(0)]
  })
  const wide = sample([4, 3.9, 0])
  const tight = sample([0, 0, 6])
  const result = head.choose(wide, tight)
  assert.equal(result?.name, '面包')
  assert.equal(result.tentative, true)
  assert.deepEqual(result.items, [])
  assert.ok(result.alternatives.includes('番茄炒蛋'))
  assert.equal(head.choose(sample([4, 3.9, 0], .57), sample([0, 0, 6], .57)), null)
})

test('one low-affinity crop cannot bypass object verification on a high food score', () => {
  const sample = {
    names: ['冰淇淋', '蛋糕', '水果拼盘'], affinity: .51,
    scores: [-.68, -.69, -.7], logits: [6, 1, 0]
  }
  assert.equal(head.choose(sample), null)
  assert.equal(head.choose({ ...sample, affinity: .76 }).name, '冰淇淋')
})
