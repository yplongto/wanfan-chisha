const assert = require('node:assert/strict')
const test = require('node:test')
const { infer } = require('../miniprogram/vision/mobile')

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

const head = require('../miniprogram/dishmodel/classifier')
test('the dish layer decodes all rows, has no flat-image guess and is read-only', () => {
  const vector = Float32Array.from({ length: 512 }, (_, i) => (i * 31) % 149)
  const copy = vector.slice()
  const ranking = head.rank(vector)
  assert.equal(new Set(ranking.names).size, ranking.scores.length)
  assert.ok(ranking.scores.length >= 100)
  assert.ok(ranking.names.includes('宫保鸡丁') && ranking.names.includes('番茄炒蛋'))
  assert.ok(ranking.scores.every(Number.isFinite))
  assert.deepEqual(vector, copy)
  assert.equal(head.rank(new Float32Array(512)), null)
  assert.equal(head.rank(new Float32Array(256)), null)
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

test('texture inference keeps a snapshot of the 10×10 patches, preserving ordinary predictions', () => {
  let map, mean
  const original = infer(pixels)
  assert.deepEqual(infer(pixels, false, false, undefined, (vector, patches) => {
    mean = vector
    map = patches
  }), original)
  assert.ok(map instanceof Uint8Array)
  assert.equal(map.length, 100 * 256)
  const stable = map.slice()
  const names = require('../miniprogram/dishmodel/weights').names
  const texture = require('../miniprogram/dishmodel/patches')
  const first = texture.project(map, mean, names)
  assert.equal(first.length, names.length)
  assert.ok(first.every(Number.isFinite))
  assert.ok(Math.max(...first) > Math.min(...first))
  infer(new Uint8ClampedArray(pixels.length))
  assert.deepEqual(map, stable)
  assert.deepEqual(texture.project(map, mean, names), first)
  assert.equal(texture.project(new Uint8Array(100), mean, names), null)
})

test('a confident dish and a weak match do not share ingredient suggestions', () => {
  const names = ['番茄炒蛋', '蒸蛋', '面包', '包子', '炸鸡', '牛排']
  const sample = (logits, affinity = .78) => ({ names, scores: logits.map(() => 0), affinity, logits })
  const easy = head.choose(sample([10, 1, 0, 0, 0, 0]))
  assert.equal(easy.name, '番茄炒蛋')
  assert.ok(easy.stable && !easy.tentative)
  assert.deepEqual(easy.items, ['番茄', '鸡蛋'])
  const close = head.choose(sample([4.2, 4.1, 0, 0, 0, 0]))
  assert.ok(close.tentative)
  assert.deepEqual(close.items, [])
  assert.deepEqual(close.alternatives, ['蒸蛋'])
  assert.equal(head.choose(sample([10, 1, 0, 0, 0, 0], .2)), null)
  assert.equal(head.choose(sample([0, 0, 0, 0, 0, 0])), null)
})

test('regional output stays close to the unquantized network on the same encoder features', () => {
  const regions = require('../miniprogram/dishmodel/regions')
  const names = require('../miniprogram/dishmodel/weights').names
  let map, mean
  infer(pixels, false, false, undefined, (vector, patches) => { map = patches; mean = vector })
  const before = [map.slice(), mean.slice()]
  const logits = regions.project(map, mean, names)
  assert.equal(logits.length, names.length)
  assert.ok(logits.every(Number.isFinite))
  // Reference logits from the offline float32 network, allowing int8 rounding.
  for (const [i, expected] of [[0, -5.530], [10, -1.728], [30, -6.865], [80, -6.712], [110, -5.733], [124, -8.053]]) {
    assert.ok(Math.abs(logits[i] - expected) < .10)
  }
  assert.deepEqual([map, mean], before)
  assert.equal(regions.project(map.slice(1), mean, names), null)
  assert.equal(regions.project(map, mean, names.slice().reverse()), null)
  assert.deepEqual(regions.project(map, mean, names), logits)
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

test('context preserves every 2×2 block, rounded means and corner maxima', () => {
  const { pool } = require('../miniprogram/dishmodel/context')
  const cells = new Uint8Array(25600)
  for (let i = 0; i < 100; i++) cells[i * 256 + 3] = i
  cells[25599] = 255
  const result = pool(cells)
  assert.equal(result.length, 25 * 512)
  for (let y = 0; y < 5; y++) {
    for (let x = 0; x < 5; x++) {
      const at = (y * 5 + x) * 512 + 3, first = 20 * y + 2 * x
      assert.equal(result[at], first + 6)
      assert.equal(result[at + 256], first + 11)
    }
  }
  assert.equal(result.at(-257), 64)
  assert.equal(result.at(-1), 255)
})

test('context logits agree with the float model and reject incompatible features', () => {
  const context = require('../miniprogram/dishmodel/context')
  const names = require('../miniprogram/dishmodel/weights').names
  let map, mean
  infer(pixels, false, false, undefined, (vector, patches) => { map = patches; mean = vector })
  const before = [map.slice(), mean.slice()]
  const { logits, prior } = context.project(map, mean, names)
  assert.equal(logits.length, names.length)
  assert.equal(prior.length, names.length)
  assert.ok(logits.every(Number.isFinite) && prior.every(Number.isFinite))
  for (const [i, expected] of [[0, -4.938], [10, .604], [30, -5.127], [80, -6.633], [110, -5.512], [124, -8.264]]) {
    assert.ok(Math.abs(logits[i] - expected) < .10)
  }
  assert.deepEqual([map, mean], before)
  assert.equal(context.project(map.slice(1), mean, names), null)
  assert.equal(context.project(map, mean, names.slice().reverse()), null)
  assert.deepEqual(context.project(map, mean, names).logits, logits)
})
