const assert = require('node:assert/strict')
const test = require('node:test')
const mobile = require('../miniprogram/vision/mobile')

let predictions
const infer = mobile.infer
mobile.infer = pixels => {
  assert.equal(pixels.length, 160 * 160 * 4)
  assert.ok(predictions.length, 'unexpected extra inference')
  const predict = predictions.shift()
  return typeof predict === 'function' ? predict(pixels) : predict
}
const { describe, read } = require('../miniprogram/vision/scene')
mobile.infer = infer

const size = 160
function rgba(colorAt) {
  const pixels = new Uint8ClampedArray(size * size * 4)
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) pixels.set(colorAt(x, y), (y * size + x) * 4)
  }
  return pixels
}

function scores(entries) {
  return Object.assign(Array(1001).fill(.0001), entries)
}

const opaque = rgba(() => [247, 247, 247, 255])
const gold = rgba(() => [177, 139, 98, 255])
const cylinder = rgba((x, y) => {
  if (x < 21 || x > 76 || y < 25 || y > 135) return [232, 160, 80, 0]
  if (y < 52) return [62, 62, 59, 255]
  return [212, 209, 193, 255]
})

function useCanvas(pixels, votes, load = true) {
  predictions = votes.slice()
  const draws = []
  global.wx = {
    createOffscreenCanvas: options => {
      assert.deepEqual(options, { type: '2d', width: size, height: size })
      return {
        createImage: () => ({
          width: size, height: size,
          set src(path) {
            assert.equal(path, 'local')
            if (load) this.onload()
            else this.onerror(new Error('decode'))
          }
        }),
        getContext: () => ({
          clearRect() {},
          drawImage(image, ...args) { draws.push(args) },
          getImageData: () => ({ data: pixels })
        })
      }
    }
  }
  return draws
}

test('ImageNet + background slots retain food, pet and household categories', () => {
  for (const [id, name, kind] of [
    [2, '金鱼', '宠物'], [89, '鹦鹉', '宠物'], [269, '狗', '宠物'], [333, '兔子', '宠物'],
    [334, '仓鼠', '宠物'], [339, '豚鼠', '宠物'], [439, null], [505, '杯子', '生活用品'],
    [739, '花盆', '生活用品'], [779, '秤', '生活用品'], [898, '洗衣机', '生活用品'],
    [924, '盘子', '生活用品'], [925, '鳄梨酱', '食物'], [938, '西兰花', '食物'],
    [944, '黄瓜', '食物'], [948, '蘑菇', '食物'], [949, '苹果', '食物'], [955, '香蕉', '食物'],
    [958, '石榴', '食物'], [960, '意面', '食物'], [964, '披萨', '食物'],
    [966, '墨西哥卷饼', '食物'], [969, '杯子', '生活用品'], [988, '玉米', '食物'],
    [1000, '纸巾', '生活用品']
  ]) {
    const item = describe(scores({ [id]: .82 }), opaque)
    if (name) {
      assert.deepEqual(Object.keys(item).sort(), ['kind', 'name', 'tip'])
      assert.equal(item.kind, kind, `ImageNet slot ${id}`)
      assert.equal(item.name, name, `ImageNet slot ${id}`)
      assert.ok(item.tip.length > 0 && item.tip.length <= 30)
    } else assert.equal(item, null)
  }
  for (const id of [0, 270, 287, 685, 967, 970, 994, 999]) {
    assert.equal(describe(scores({ [id]: .82 }), opaque), null, `ImageNet slot ${id}`)
  }
})

test('coat color refines a domestic cat guess after class evidence', () => {
  const domestic = scores({ 282: .11, 283: .16, 287: .26 })
  const pet = describe(domestic, gold)
  assert.equal(pet.name, '金色猫咪')
  assert.equal(pet.kind, '宠物')
  assert.match(pet.tip, /像金渐层.*不能确定/)
  assert.equal(describe(domestic, opaque).name, '猫')
  assert.equal(describe(scores({ 287: .78 }), gold), null)
})

test('lidded silhouette refines a vessel but cannot turn drink scores into contents', () => {
  assert.equal(describe(scores({ 774: .49 }), cylinder).name, '瓶罐')
  assert.equal(describe(scores({ 970: .84 }), cylinder), null)
  assert.equal(describe(scores({ 938: .81 }), cylinder).name, '西兰花')
  const item = describe(scores({ 970: .44, 774: .25, 504: .11 }), cylinder)
  assert.equal(item.name, '疑似保温杯')
  assert.equal(item.kind, '生活用品')
  assert.match(item.tip, /杯口/)
})

test('read uses transparent subject bounds for uncertain vessel matches', async () => {
  const draws = useCanvas(cylinder, [
    scores({ 774: .55, 504: .08 }),
    pixels => {
      assert.deepEqual(Array.from(pixels.slice(0, 4)), [160, 160, 160, 255])
      assert.deepEqual(Array.from(pixels.slice((60 * size + 40) * 4, (60 * size + 40) * 4 + 4)), [212, 209, 193, 255])
      return scores({ 774: .37, 900: .18, 970: .27 })
    }
  ])
  const item = await read('local')
  assert.equal(item.name, '疑似保温杯')
  assert.equal(draws.length, 3)
  assert.ok(draws[1][2] < draws[0][2] && draws[1][3] < draws[0][3])
  assert.ok(draws[2][2] < draws[1][2])
  assert.equal(predictions.length, 0)
})

test('two ambiguous views require domestic evidence and reject conflicting labels', async () => {
  useCanvas(gold, [
    scores({ 287: .20, 283: .10, 282: .06 }),
    scores({ 287: .24, 286: .05, 283: .08 })
  ])
  assert.equal((await read('local')).name, '金色猫咪')
  useCanvas(gold, [scores({ 287: .41, 282: .13 }), scores({ 287: .58, 283: .05 })])
  assert.equal(await read('local'), null)
  useCanvas(opaque, [scores({ 955: .48 }), scores({ 505: .53 })])
  assert.equal(await read('local'), null)
})

test('clear food predictions use one inference and missing images resolve to null', async () => {
  useCanvas(opaque, [scores({ 955: .81 })])
  assert.equal((await read('local')).name, '香蕉')
  assert.equal(predictions.length, 0)
  useCanvas(opaque, [], false)
  assert.equal(await read('local'), null)
  useCanvas(new Uint8ClampedArray(size * size * 4), [])
  assert.equal(await read('local'), null)
})

test('a close crop can corroborate a cat without trusting an uncertain canine vote', async () => {
  useCanvas(gold, [
    scores({287:.21,282:.06,283:.04,186:.15}),
    scores({186:.24,208:.1,283:.06}),
    scores({283:.33,286:.11})
  ])
  assert.equal((await read('local')).name, '金色猫咪')
  assert.equal(predictions.length,0)
})
