const assert = require('node:assert/strict')
const test = require('node:test')
const mobile = require('../miniprogram/vision/mobile')

let predictions
let calls
const infer = mobile.infer
mobile.infer = pixels => {
  calls++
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
  calls = 0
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

test('keyboard and space bar evidence can agree in a single view', async () => {
  for (const vote of [{ 811: .46, 509: .24, 879: .04 }, { 509: .32, 811: .25, 879: .04 }]) {
    useCanvas(opaque, [scores(vote)])
    const item = await read('local')
    assert.equal(item?.kind, '生活用品')
    assert.equal(item?.name, '键盘')
    assert.equal(calls, 1)
  }
  assert.equal(describe(scores({ 811: .56, 509: .01 }), opaque), null)
  assert.equal(describe(scores({ 811: .23, 509: .07, 955: .58 }), opaque).name, '香蕉')
})

test('centered crops and tall cutouts require vessel evidence in both views', async () => {
  const photo = rgba((x, y) => y < 40 ? [60, 60, 60, 255] : [191, 201, 202, 255])
  for (const [pixels, votes] of [
    [photo, [{ 701: .20, 969: .13 }, { 505: .12, 969: .32 }]],
    [photo, [{ 970: .25, 442: .06, 504: .04, 969: .03 }, { 970: .18, 505: .13, 504: .10 }]],
    [cylinder, [{ 413: .15, 504: .09, 442: .03 }, { 442: .45, 970: .15 }]]
  ]) {
    useCanvas(pixels, votes.map(scores))
    const item = await read('local')
    assert.equal(item?.kind, '生活用品')
    assert.equal(item?.name, '杯子')
    assert.doesNotMatch(item.tip, /咖啡|奶茶|牛奶|果汁|酒/)
    assert.equal(calls, 2)
  }
  for (const votes of [
    [{ 970: .78 }, { 968: .41, 970: .36 }],
    [{ 970: .43 }, { 442: .39 }],
    [{ 884: .44 }, { 970: .22, 505: .14, 504: .11 }]
  ]) {
    useCanvas(cylinder, votes.map(scores))
    assert.equal(await read('local'), null)
    assert.equal(calls, 2)
  }
})

test('a textured surface needs two confident jackfruit votes', async () => {
  for (const votes of [
    [{ 956: .44, 516: .18 }, { 956: .31, 851: .24 }],
    [{ 956: .76 }, { 851: .36, 956: .27 }],
    [{ 956: .23, 516: .19 }, { 956: .67 }]
  ]) {
    useCanvas(opaque, votes.map(scores))
    assert.equal(await read('local'), null)
    assert.equal(calls, 2)
  }
  useCanvas(opaque, [scores({ 956: .83 }), scores({ 956: .68 })])
  assert.equal((await read('local'))?.name, '菠萝蜜')
  assert.equal(calls, 2)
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
  assert.equal(calls, 0)
  useCanvas(new Uint8ClampedArray(size * size * 4), [])
  assert.equal(await read('local'), null)
  assert.equal(calls, 0)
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

// Synthetic silhouettes keep the regression fixtures local and independent
// of image decoding, framing and orientation.
function redFruit(centres, flat = false, hole = false) {
  return rgba((x, y) => {
    for (const [cx, cy, r] of centres) {
      const u = (x - cx) / r, v = (y - cy) / r
      if (u * u + v * v > 1) continue
      const d = Math.hypot(u - .14, v + .16)
      if (d < .10) return [45, 32, 20, hole ? 0 : 255]
      const red = flat ? 180 : 180 + 40 * u - 85 * Math.max(0, 1 - d * 2)
      return [red, red * .48, 25, 255]
    }
    return [236, 236, 236, 255]
  })
}

function bunch({ tips = 4, seams = true, shaded = true } = {}) {
  return rgba((x, y) => {
    // Horizontal bunch, dark stalk at one end and spaced tips at the other.
    if (Math.hypot(x - 25, y - 89) < 9) return [52, 38, 24, 255]
    const f = (x - 25) / 100
    for (let i = 0; i < 4; i++) {
      const offset = (i - 1.5) * 21
      const distance = Math.abs(y - 89 - offset * (.35 + .65 * f))
      if (i < tips && x > 122 && x <= 127 && distance < 3) return [40, 29, 15, 255]
      if (f < 0 || f > .97 || distance > (seams ? 7 : 12)) continue
      const red = shaded ? 150 + 85 * f : 210
      return [red, red * .83, 14, 255]
    }
    if (f > 0 && f < .97 && Math.abs(y - 89) < 40 * f) return [100, 76, 62, 255]
    return [230, 230, 230, 255]
  })
}

test('repeated dimpled fruit and a shaded bunch skip both model and recrop', async () => {
  for (const [pixels, name] of [
    [redFruit([[38, 91, 26], [102, 71, 30]]), '苹果'],
    [redFruit([[102, 40, 23], [102, 88, 24]]), '苹果'],
    [bunch(), '香蕉'], [bunch({ tips: 3 }), '香蕉']
  ]) {
    const draws = useCanvas(pixels, [])
    const item = await read('local')
    assert.equal(item?.name, name)
    assert.equal(item.kind, '食物')
    assert.equal(calls, 0)
    assert.equal(draws.length, 1)
  }
})

test('partial fruit structure needs model support and cannot override a pet or household item', async () => {
  const single = redFruit([[88, 80, 37]])
  const partial = bunch({ tips: 2 })
  for (const [pixels, vote, name] of [
    [single, { 932: .42, 949: .06 }, '苹果'],
    [partial, { 955: .24, 941: .16 }, '香蕉'],
    [single, { 509: .82 }, '键盘'], [partial, { 282: .76 }, '猫']
  ]) {
    useCanvas(pixels, [scores(vote)])
    const item = await read('local')
    assert.ok(item?.name.includes(name))
    assert.deepEqual(item, describe(scores(vote), pixels))
    assert.equal(calls, 1)
  }
  useCanvas(single, [scores({}), scores({})])
  assert.equal(await read('local'), null)
  assert.equal(calls, 2)
})

test('solid colors, flat disks, holes and stripes do not supply fruit evidence', async () => {
  const pair = [[38, 91, 26], [102, 71, 30]]
  for (const pixels of [
    rgba(() => [240, 190, 12, 255]), rgba(() => [200, 75, 32, 255]),
    redFruit(pair, true), redFruit(pair, false, true),
    bunch({ tips: 0 }), bunch({ seams: false }), bunch({ shaded: false })
  ]) {
    useCanvas(pixels, [scores({ 955: .24 }), scores({ 949: .20 })])
    assert.equal(await read('local'), null)
    assert.equal(calls, 2)
    assert.equal(describe(scores({ 932: .58, 949: .06 }), pixels).name, '贝果')
  }
})

test('batched MobileNet convolutions preserve reference scores on a synthetic gradient', () => {
  global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }
  const prediction = infer(rgba((x, y) => [x, y, 255 - x, x + y]))
  assert.equal(prediction.length, 1001)
  // Reference from the original scalar kernel, independent of the scene rules.
  for (const [id, probability] of [[150, .08461352049], [979, .03035294980], [60, .02264591122]]) {
    assert.ok(Math.abs(prediction[id] - probability) < 1e-9, `ImageNet slot ${id}`)
  }
})

test('cooperative inference returns control and keeps simultaneous workspaces independent', async t => {
  global.wx = { base64ToArrayBuffer: data => Uint8Array.from(Buffer.from(data, 'base64')).buffer }
  const a = infer(cylinder), b = infer(gold)
  // Advance only the slice clock. No wall-time assumptions about the host.
  let ms = 0
  t.mock.method(Date, 'now', () => ++ms)
  const first = infer(cylinder, true)
  const second = infer(gold, true)
  assert.equal(typeof first.then, 'function')
  assert.deepEqual(await Promise.all([first, second]), [a, b])
})

test('kettle votes stay separate from cups even when a lid is visible', () => {
  for (const [id, name] of [[726, '热水壶'], [506, '咖啡壶'], [850, '茶壶']]) {
    const item = describe(scores({ [id]: .55, 505: .15, 969: .17 }), cylinder)
    assert.equal(item.name, name)
    assert.equal(item.kind, '生活用品')
    assert.match(item.tip, /电热水壶/)
  }
  const split = describe(scores({ 726: .24, 850: .09, 506: .06, 505: .28, 969: .06 }), cylinder)
  assert.equal(split.name, '热水壶')
  assert.equal(describe(scores({ 726: .05, 505: .71 }), opaque).name, '杯子')
})
