const { infer } = require('./mobile')
const grocery = require('./grocery')
const live = require('./live')
const mealScene = require('../utils/meal-scene')
const quick = require('./quick')
const { recall } = require('./recipe-memory')
const { fruitEvidence } = require('../utils/fruit')

// Share a single load across the viewfinder and shutter. A missed
// callback or slow network cannot stall object recognition or editing.
let head, pending
function loadDishes() {
  if (head || pending) return
  let complete
  pending = new Promise(resolve => { complete = resolve })
  const request = pending
  function ready(mod) {
    if (mod?.rank && mod?.choose) { head = mod; mod.warmup?.() }
    if (pending === request) pending = null
    clearTimeout(timeout)
    complete()
  }
  const timeout = setTimeout(ready, 1500)
  try {
    const sync = require('../dishmodel/classifier.js', ready, () => ready())
    if (sync?.rank) ready(sync)
  } catch (_) { ready() }
}

async function waitHead() {
  if (!head && pending) {
    let timer
    await Promise.race([pending, new Promise(resolve => { timer = setTimeout(resolve, 65) })])
    clearTimeout(timer)
  }
}

async function dishRank(embedding, patches, cancelled) {
  await waitHead()
  if (cancelled?.()) return null
  try { return head?.rank(embedding, patches) } catch (_) { return null }
}

const SIZE = 160
const FRAME = [0, 0, SIZE, SIZE]
const FOOD = '食物'
const PET = '宠物'
const ITEM = '生活用品'

// Coral ImageNet labels include background at zero. Slot 685 is an
// ocarina, 739 is a flowerpot, and 999 is an ear of grain.
const cats = [282, 283, 284, 285, 286]
const wildCats = [287, 288]
const cups = [505, 648, 969]
const pots = [726, 506, 850]
const bottles = [441, 504, 654, 738, 774, 899, 900, 902, 908]
const vessels = [...cups, ...bottles]
const glasses = [442, 573]
const drinkware = [...vessels, ...glasses]
const keyboards = [509, 879]
const servingDishes = [470, 522, 545, 568, 660, 810, 869, 910, 924]
const SPACE_BAR = 811
const JACKFRUIT = 956
const groups = [
  ['猫', cats, PET], ['狗', Array.from({ length: 118 }, (_, i) => i + 152), PET],
  ['鱼', [1, 390, 395, 396, 397, 398], PET], ['鲨鱼', [3, 4, 5], PET],
  ['鸵鸟', [10], PET], ['秃鹫', [24], PET], ['鳄鱼', [50, 51], PET],
  ['蜘蛛', [71, 73, 74, 75, 76, 77, 78], PET], ['蝎子', [72], PET],
  ['孔雀', [85], PET], ['蜂鸟', [95], PET], ['考拉', [106], PET],
  ['水母', [108], PET], ['蜗牛', [114], PET], ['火烈鸟', [131], PET],
  ['鹈鹕', [145], PET], ['企鹅', [146], PET], ['鲸鱼', [148, 149], PET],
  ['豹', [289, 290, 291, 294], PET], ['瓢虫', [302], PET], ['蚂蚁', [311], PET],
  ['螳螂', [316], PET], ['蜻蜓', [320, 321], PET], ['海星', [328], PET],
  ['马', [340], PET], ['野猪', [343, 344], PET], ['河马', [345], PET],
  ['骆驼', [355], PET], ['水獭', [361], PET], ['树懒', [365], PET],
  ['猩猩', [366, 367, 368], PET], ['小熊猫', [388], PET],
  ['金鱼', [2], PET], ['热带鱼', [393, 394], PET], ['鹦鹉', [88, 89, 90, 91], PET],
  ['小鸟', [11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21], PET], ['鹰', [22, 23], PET], ['猫头鹰', [25], PET],
  ['鸡', [8, 9], PET], ['鸭子', [98, 99], PET], ['鹅', [100], PET], ['天鹅', [101], PET],
  ['兔子', [331, 332, 333], PET], ['仓鼠', [334], PET], ['松鼠', [336], PET], ['豚鼠', [339], PET],
  ['龟', [34, 35, 36, 37, 38], PET], ['青蛙', [31, 32, 33], PET], ['蝴蝶', [322, 323, 324, 325, 326, 327], PET],
  ['狐狸', [278, 279, 280, 281], PET], ['大熊猫', [389], PET], ['大象', [102, 386, 387], PET],
  ['猪', [342], PET], ['牛', [346, 347], PET], ['绵羊', [349], PET], ['斑马', [341], PET],
  ['狮子', [292], PET], ['老虎', [293], PET], ['熊', [295, 296, 297, 298], PET], ['蜜蜂', [310], PET],
  ['猴子', [371, 372, 373, 374, 375, 376, 377, 378, 379, 380, 381, 382, 383], PET],
  ['蛇', [53, 54, 55, 56, 57, 58, 59, 60, 61, 62, 63, 64, 65, 66, 67, 68, 69], PET],
  ['蜥蜴', [39, 40, 41, 42, 43, 44, 45, 46, 47, 48, 49], PET],
  ['杯子', cups], ['瓶罐', bottles], ['酒杯', glasses], ['碗', [660, 810]],
  ['盘子', [924]], ['热水壶', pots],
  ['平底锅', [568]], ['炒锅', [910]], ['炖锅', [522, 545]], ['汤勺', [619]],
  ['锅铲', [814]], ['木勺', [911]], ['漏勺', [829]], ['菜刀', [500]],
  ['微波炉', [652]], ['冰箱', [761]], ['烤面包机', [860]], ['洗碗机', [535]],
  ['吉他', [403, 547]], ['气球', [418]], ['杠铃', [423]], ['棒球', [430]],
  ['望远镜', [448]], ['录音机', [483]], ['电锯', [492]], ['教堂', [498]],
  ['头盔', [519, 561]], ['鼓', [542]], ['哑铃', [544]], ['圆号', [567]],
  ['垃圾车', [570]], ['加油机', [572]], ['高尔夫球', [575]], ['钢琴', [580]],
  ['沙漏', [605]], ['打火机', [627]], ['信箱', [638]], ['降落伞', [702]],
  ['电钻', [741]], ['收音机', [755]], ['橄榄球', [769]], ['红绿灯', [921]],
  ['咖啡机', [551]], ['炉灶', [828]], ['华夫饼机', [892]], ['大锅', [470]], ['研钵', [667]],
  ['围裙', [412]], ['抹布', [534]], ['碗碟架', [730]], ['瓶盖', [456]], ['开罐器', [474]], ['开瓶器', [513]],
  ['纸盒', [479]], ['塑料袋', [729]], ['购物篮', [791]], ['购物车', [792]], ['水桶', [464]], ['扫把', [463]],
  ['秤', [779]], ['托盘', [869]], ['垃圾桶', [413]], ['纸巾', [701, 1000]],
  ['毛巾', [435]], ['枕头', [722]], ['肥皂分配器', [805]], ['吹风机', [590]],
  ['台灯', [847]], ['电风扇', [546]], ['洗衣机', [898]], ['吸尘器', [883]],
  ['花盆', [739]], ['花瓶', [884]], ['背包', [415]], ['雨伞', [880]],
  ['笔', [419, 564]], ['笔盒', [710]], ['尺子', [770]], ['橡皮擦', [768]],
  ['键盘', keyboards], ['鼠标', [674]], ['手机', [488]], ['笔记本电脑', [621, 682]],
  ['台式电脑', [528]], ['显示器', [665, 783]], ['电视', [852]], ['打印机', [743]], ['电话机', [529]],
  ['相机', [733, 760]], ['三脚架', [873]], ['音箱', [633]], ['麦克风', [651]], ['电子手表', [532]],
  ['书桌', [527]], ['书架', [454]], ['衣柜', [895]], ['沙发', [832]], ['椅子', [560, 766]], ['被子', [751]],
  ['手提包', [749]], ['袜子', [807]], ['凉鞋', [775]], ['香水', [712]], ['口红', [630]], ['药瓶', [721]],
  ['书', [918, 922]], ['衣服', [475, 611, 835, 842]], ['牛仔裤', [609]],
  ['篮球', [431]], ['足球', [806]], ['排球', [891]], ['网球', [853]], ['乒乓球', [723]], ['球拍', [753]],
  ['汽车', [438, 469, 512, 610, 628, 657, 718, 752, 818]], ['摩托车', [666, 671]],
  ['客车', [655, 780, 875]], ['火车', [467, 548, 821]], ['飞机', [405, 896]],
  ['遥控器', [762]], ['玩具熊', [851]], ['太阳镜', [838]], ['时钟', [410, 531, 893]],
  ['钱包', [894]], ['运动鞋', [771]], ['自行车', [445, 672]],
  ['玉米', [988], FOOD], ['螃蟹', [119, 120, 122], FOOD],
  ['龙虾', [123, 124], FOOD], ['小龙虾', [125], FOOD],
  ['意面', [960], FOOD], ['巧克力酱', [961], FOOD], ['面团', [962], FOOD],
  ['烤肉饼', [963], FOOD], ['披萨', [964], FOOD], ['馅饼', [965], FOOD], ['墨西哥卷饼', [966], FOOD]
]
const foods = '鳄梨酱 清汤 火锅 甜点 冰淇淋 冰棍 法棍 贝果 椒盐卷饼 汉堡 热狗 土豆泥 卷心菜 西兰花 花菜 西葫芦 金丝瓜 橡实南瓜 奶油南瓜 黄瓜 洋蓟 彩椒 刺菜蓟 蘑菇 苹果 草莓 橙子 柠檬 无花果 菠萝 香蕉 菠萝蜜 释迦果 石榴'.split(' ')
foods.forEach((name, i) => groups.push([name, [925 + i], FOOD]))
const foodIds = groups.filter(([, , kind]) => kind === FOOD).flatMap(([, ids]) => ids)

function alphaBounds(pixels, [x, y, w, h]) {
  const columns = new Uint16Array(SIZE)
  const rows = new Uint16Array(SIZE)
  let area = 0
  for (let row = y; row < y + h; row++) {
    for (let col = x; col < x + w; col++) {
      if (pixels[(row * SIZE + col) * 4 + 3] < 128) continue
      rows[row]++
      columns[col]++
      area++
    }
  }
  if (!area) return { box: [x, y, 0, 0], area }
  if (area > w * h * .97) return { box: [x, y, w, h], area }
  // Trim a small fraction at each edge so stray mask pixels cannot set the crop.
  function edge(counts, at, step) {
    for (let tail = 0; tail + counts[at] <= area * .004; at += step) tail += counts[at]
    return at
  }
  const left = edge(columns, x, 1), right = edge(columns, x + w - 1, -1)
  const top = edge(rows, y, 1), bottom = edge(rows, y + h - 1, -1)
  return { box: [left, top, right - left + 1, bottom - top + 1], area, masked: true, rows }
}

function isTall(outline) {
  const [, y, w, h] = outline.box
  const filledRow = fraction => outline.rows[y + Math.floor(h * fraction)]
  return outline.masked && h >= w * 1.13 && h <= w * 4 &&
    Math.min(filledRow(.36), filledRow(.56), filledRow(.72)) > w * .59 &&
    filledRow(.19) > w * .34
}

function appearance(pixels, outline) {
  const [x, y, w, h] = outline.box
  let count = 0, warm = 0, orange = 0, top = 0, dark = 0, body = 0, bright = 0, cream = 0
  for (let row = y; row < y + h; row++) {
    const height = (row - y) / h
    for (let col = x; col < x + w; col++) {
      const width = (col - x) / w
      const i = (row * SIZE + col) * 4
      const r = pixels[i], g = pixels[i + 1], b = pixels[i + 2]
      if (pixels[i + 3] < 170 || !outline.masked && Math.min(r, g, b) > 229) continue
      if (outline.masked || (width > .14 && width < .86 && height > .12 && height < .88)) {
        count++
        if (r > g + 15 && g > b + 15 && r > 110) {
          warm++
          if (r >= 205 && r > g + 34) orange++
        }
      }
      if (width < .34 || width > .69) continue
      if (height < .30) {
        top++
        if (Math.max(r, g, b) < 150 && Math.max(r, g, b) - Math.min(r, g, b) < 45) dark++
      } else if (height < .68) {
        body++
        if ((r + g + b) / 3 >= 156) bright++
        if (r > 170 && g > 156 && b > 105 && r - b > 26 && Math.abs(r - g) < 30) cream++
      }
    }
  }
  const cap = top > 90 && body > 100 && dark > top * .38 && bright > body * .33
  const coat = warm > count * .38 ? (orange > warm * .58 ? '橘色' : '金色') : ''
  return { cap, tall: isTall(outline), coat, cream: cream > body * .45 }
}

function support(scores, ids) {
  let best = 0, sum = 0
  for (const id of ids) {
    const value = scores[id] || 0
    best = Math.max(best, value)
    sum += value
  }
  return { best, sum }
}

function classify(scores, looks) {
  let top = 0
  for (let i = 1; i < scores.length; i++) if (scores[i] > scores[top]) top = i
  const peak = scores[top]
  const cupEvidence = support(scores, cups).sum
  const vesselEvidence = support(scores, vessels).sum
  let winner = null
  for (const [name, ids, kind = ITEM] of groups) {
    let { best, sum } = support(scores, ids)
    // The spout and handle can split votes between different kinds of pot.
    if (ids === pots) {
      if (best < Math.max(.14, peak * .65)) continue
      sum *= 1.15
    }
    // Space bar is supporting evidence only when the keyboard itself is visible.
    if (ids === keyboards && sum >= .15 && (top === SPACE_BAR || ids.includes(top))) {
      sum += scores[SPACE_BAR] || 0
      best = Math.max(best, scores[SPACE_BAR] || 0)
    }
    if (ids[0] === JACKFRUIT && best < .5) continue
    const threshold = name === '猫' ? .19 : kind === FOOD ? .26 : .30
    const relatedCat = name === '猫' && wildCats.includes(top) &&
      best >= .09 && sum >= Math.max(.19, peak * .88)
    if (!relatedCat && ((ids !== pots && best < Math.max(peak * .72, .095)) || sum < threshold)) continue
    if (!winner || sum > winner.sum) winner = { name, ids, kind, sum, best }
  }

  // A cup lid and a tall outline only refine a supported vessel match.
  // Drink and dispenser labels can compete with vessels in photos of closed cups.
  const vesselRival = top === 632 || top === 805 || top === 967 || top === 968 || top === 970
  const capEvidence = cupEvidence + (scores[504] || 0) + (scores[899] || 0) + (scores[900] || 0) + (scores[902] || 0)
  const recognizedVessel = winner && (winner.name === '杯子' || winner.name === '瓶罐')
  const plausibleVessel = vesselRival && vesselEvidence >= .20 && vesselEvidence >= peak * .63
  const narrowBottle = top === 441 || top === 738 || top === 908
  if (winner?.ids === pots) {
    if (top === 506) winner.name = '咖啡壶'
    if (top === 850) winner.name = '茶壶'
  } else if ((recognizedVessel || plausibleVessel) && !narrowBottle) {
    // A dark background above an unmasked cup can look like a lid.
    if (looks.cap && (looks.tall || winner?.ids === bottles) && capEvidence >= (looks.tall ? .04 : .06)) {
      winner = { name: '疑似保温杯', ids: vessels, kind: ITEM, sum: vesselEvidence, best: support(scores, vessels).best }
    } else if (looks.tall && (plausibleVessel || top === 774) && capEvidence >= .08) {
      winner = { name: '杯子', ids: vessels, kind: ITEM, sum: vesselEvidence, best: support(scores, vessels).best }
    } else if (plausibleVessel && cupEvidence >= .09) {
      winner = { name: '杯子', ids: vessels, kind: ITEM, sum: vesselEvidence, best: support(scores, vessels).best }
    }
  }
  return { winner, top, peak, scores, looks }
}

function result(winner, looks) {
  if (!winner) return null
  const { kind } = winner
  let name = winner.name
  let tip = '可以记录为生活用品，不参与做菜推荐。'
  if (winner.ids === pots) tip = '请核对壶嘴、把手和底座，确认是电热水壶、保温壶、茶壶还是咖啡壶。'
  if (name === '猫' && looks.coat && !looks.recipe) name = looks.coat + '猫咪'
  if (kind === PET) tip = looks.coat === '金色' && winner.name === '猫'
    ? '这身毛泛着暖金色，有点像金渐层。仅凭毛色还不能确定。'
    : '看起来是动物，已跳过食材推荐。'
  if (kind === FOOD) tip = name === '蘑菇' ? '照片无法判断蘑菇能否食用。' : '这是按外观推测的结果，请按实际食材核对。'
  if (winner.ids === vessels || winner.ids === cups || winner.ids === bottles) {
    tip = name === '疑似保温杯'
      ? (looks.cream ? '奶黄色杯身' : '浅色杯身') + '，杯口颜色较深。只识别杯子，不猜杯中饮品。'
      : '要识别里面的食材，可以拍清包装上的品名和净含量。'
  }
  return { name, kind, tip }
}

function confirmFruit(fruit, view) {
  if (!fruit || !view) return null
  const apple = fruit.name === '苹果'
  const id = apple ? 949 : 955
  // Partial structure needs a matching model vote. A shaded stem cavity
  // can also explain a bagel or pretzel prediction on a single apple.
  const pastry = apple && (view.top === 932 || view.top === 933)
  if ((view.top === id && view.peak >= .18) ||
      (pastry && (fruit.strong || (view.peak < .65 && view.scores[id] >= .025)))) {
    return result({ name: fruit.name, kind: FOOD }, view.looks)
  }
  return null
}

function describe(scores, pixels) {
  const outline = alphaBounds(pixels, FRAME)
  const view = classify(scores, appearance(pixels, outline))
  const fruit = fruitEvidence(pixels, SIZE, outline.area)
  return confirmFruit(fruit, view) || result(view.winner, view.looks)
}

function draw(ctx, image, [x, y, w, h]) {
  const scale = SIZE / Math.max(w, h)
  const dw = Math.round(w * scale), dh = Math.round(h * scale)
  const dx = Math.floor((SIZE - dw) / 2), dy = Math.floor((SIZE - dh) / 2)
  const left = Math.max(0, x), top = Math.max(0, y)
  const right = Math.min(image.width, x + w), bottom = Math.min(image.height, y + h)
  const sx = dw / w, sy = dh / h
  const fx = Math.round(dx + (left - x) * sx), fy = Math.round(dy + (top - y) * sy)
  const frame = [
    fx, fy, Math.round(dx + (right - x) * sx) - fx, Math.round(dy + (bottom - y) * sy) - fy
  ]
  ctx.clearRect(0, 0, SIZE, SIZE)
  if (frame[2] > 0 && frame[3] > 0) ctx.drawImage(image, left, top, right - left, bottom - top, ...frame)
  const pixels = ctx.getImageData(0, 0, SIZE, SIZE).data
  return { pixels, frame }
}

async function inspect(view, grayBackground = false, cancelled, dish = false, single = false) {
  const outline = alphaBounds(view.pixels, view.frame)
  if (outline.area < 30) return null
  let input = view.pixels
  if (grayBackground) {
    input = new Uint8ClampedArray(input)
    for (let i = 0; i < input.length; i += 4) {
      const alpha = input[i + 3] / 255
      for (let c = 0; c < 3; c++) input[i + c] = 160 + (input[i + c] - 160) * alpha
      input[i + 3] = 255
    }
  }
  let embedding, patches
  const scores = await infer(input, true, false, cancelled, dish ? (vector, cells) => { embedding = vector; patches = cells } : undefined)
  if (!scores) return null
  const result = classify(scores, { ...appearance(view.pixels, outline), recipe: dish })
  if (embedding && !cancelled?.()) {
    result.table = !single && mealScene.multiple(embedding)
    result.meal = await dishRank(embedding, patches, cancelled)
    if (result.table && result.meal && head.choose(result.meal)?.tentative === false) result.table = false
    // Electronics, wallets and other rectangular items can be mistaken
    // for desserts. Do not offer a recipe on weak food evidence.
    if (result.meal?.affinity < .61 && !result.winner &&
        support(scores, [420, 488, 529, 593, 598, 606, 627, 711, 749, 768, 788, 845, 894]).sum > .18) {
      result.meal = null
      result.unrelated = true
    }
  }
  return result
}

function square(x, y, side) {
  return [x - side / 2, y - side / 2, side, side]
}

function sameSubject(a, b) {
  return a.name === b.name || [cups, bottles, vessels].includes(a.ids) && [cups, bottles, vessels].includes(b.ids)
}

function corroborateCat(first, second) {
  for (const view of [first, second]) {
    if (!cats.includes(view.top) && !wildCats.includes(view.top)) return null
    if (view.winner && view.winner.ids !== cats) return null
  }
  const a = support(first.scores, cats), b = support(second.scores, cats)
  // Nearby wild-cat labels need repeatable domestic-cat evidence from both crops.
  if (a.sum < Math.max(.12, first.peak * .45) || b.sum < Math.max(.12, second.peak * .45) ||
      a.sum + b.sum < .28 || Math.max(a.best, b.best) < .085) return null
  const view = a.sum >= b.sum ? first : second
  return { ...view, winner: { name: '猫', kind: PET, ids: cats } }
}

function crossCheck(first, second) {
  // A mesh bag can resemble jackfruit skin. Require two dominant votes.
  if (first?.top === JACKFRUIT || second?.top === JACKFRUIT) {
    return first?.top === JACKFRUIT && second?.top === JACKFRUIT &&
      first.peak >= .5 && second.peak >= .5 ? first : null
  }
  if (!first || !second) return first || second
  const a = first.winner, b = second.winner
  if (a && b && sameSubject(a, b)) {
    if (a.name === '疑似保温杯') return first
    if (b.name === '疑似保温杯') return second
    return a.sum >= b.sum ? first : second
  }
  if (a && b && a.best >= .38 && b.best >= .38) return null
  const stronger = (a ? a.sum : 0) >= (b ? b.sum : 0) ? first : second
  const other = stronger === first ? second : first
  const match = stronger.winner
  if (match) {
    // Glass, mug and bottle votes can split across crops. Count only physical
    // containers here, never beverage labels or a silhouette on its own.
    if (!other.winner && (match.name === '杯子' || (match.ids === glasses && stronger.looks.tall)) &&
        support(other.scores, drinkware).sum >= Math.max(.095, other.peak * .37)) {
      return { ...stronger, winner: { name: '杯子', ids: cups, kind: ITEM } }
    }
    const corroboration = support(other.scores, match.ids).sum
    if (corroboration >= Math.max(.095, other.peak * .37) || match.best >= .58) return stronger
  }
  return corroborateCat(first, second)
}

async function recipePackage(pixels, cancelled) {
  const box = quick.region(pixels)
  if (!box || box[3] < box[2] * 1.4) return null
  const match = await grocery.recognize(pixels, null, null, cancelled).catch(() => null)
  if (!match || cancelled?.()) return null
  if (match.source === 'grocery') {
    const known = quick.catalog(false).some(row => row.name === match.name)
    if (!known || !match.packageMatch && !(match.score >= .82 && match.margin >= .14)) return null
  } else if (match.source !== 'package') return null
  return { ...match, source: 'package', kind: FOOD, tip: '根据包装外观匹配，请核对品名和配料。' }
}

function mealRivals(winner) {
  if (!winner) return null
  const id = winner.ids[0]
  if (servingDishes.includes(id)) return foodIds
  // For a plated dish, raw maize, squash or a mushroom can be the
  // network's nearest ImageNet category even when it is not present.
  if ([988, 941, 942, 943, 948].includes(id)) return servingDishes
  return id >= 925 && id <= 936 || id >= 960 && id <= 966 ? servingDishes : null
}

function recipeResult(first, second, selected) {
  const winner = selected?.winner
  if (!winner) return null
  const rivals = mealRivals(winner)
  if (rivals || winner.kind === FOOD) {
    if (!first?.winner || !second?.winner || !sameSubject(first.winner, second.winner)) return null
    const weaker = Math.min(first.winner.best, second.winner.best)
    const stronger = Math.max(first.winner.best, second.winner.best)
    if (weaker < (rivals ? .5 : .38) || stronger < (rivals ? .62 : .5)) return null
    if (rivals && support(second.scores, rivals).sum >= .10) return null
    if (rivals && winner.kind === FOOD) {
      return { ...result(winner, selected.looks), items: [], tentative: true, tip: '仅按外观推测，未确认菜名和主料。' }
    }
  }
  return result(winner, selected.looks)
}

function indexStock(scope, items, active) {
  if (!scope || !active()) return
  let canvas
  return grocery.indexStock(scope, items, active, async path => {
    if (!wx.createOffscreenCanvas) return null
    if (!canvas) canvas = wx.createOffscreenCanvas({ type: '2d', width: SIZE, height: SIZE })
    const image = canvas.createImage()
    await new Promise((resolve, reject) => {
      const timer = setTimeout(reject, 700)
      image.onload = () => { clearTimeout(timer); resolve() }
      image.onerror = () => { clearTimeout(timer); reject() }
      image.src = path
    })
    if (!active() || Math.min(image.width, image.height) < 64) return null
    return draw(canvas.getContext('2d'), image, [0, 0, image.width, image.height]).pixels
  })
}

async function read(path, options) {
  try {
    if (options?.cancelled?.()) return null
    if ((options?.dish || options?.fridge) && (!options.quickOnly || options.fastPantry)) loadDishes()
    const canvas = wx.createOffscreenCanvas({ type: '2d', width: SIZE, height: SIZE })
    let image
    if (options?.sensor) {
      // Avoid a lossy second JPEG decode on never-before-seen subjects.
      const { width, height, data } = options.sensor
      image = wx.createOffscreenCanvas({ type: '2d', width, height })
      const context = image.getContext('2d')
      const rgba = context.createImageData ? context.createImageData(width, height) : context.getImageData(0, 0, width, height)
      rgba.data.set(data)
      context.putImageData(rgba, 0, 0)
    } else {
      image = canvas.createImage()
      await new Promise((resolve, reject) => {
        image.onload = resolve
        image.onerror = reject
        image.src = path
      })
    }
    if (options?.cancelled?.()) return null
    const ctx = canvas.getContext('2d')
    if (options?.focus) {
      const box = mealScene.region(image.width, image.height, options.focus)
      if (!box) return { outside: true }
      const crop = wx.createOffscreenCanvas({ type: '2d', width: 320, height: 320 })
      crop.getContext('2d').drawImage(image, ...box, 0, 0, 320, 320)
      if (options.onFocus) {
        try {
          const jpeg = crop.toDataURL('image/jpeg', .72)
          if (jpeg.length <= 76023 && jpeg.startsWith('data:image/jpeg;base64,/9j/')) options.onFocus(jpeg)
        } catch (_) { /* Local crop inference still works. */ }
      }
      image = crop
    }
    const { width, height } = image
    if (!(width > 0 && height > 0)) return null
    const overview = draw(ctx, image, [0, 0, width, height])
    function previewFrame() {
      if (options?.sensor) return options.sensor
      const [x, y, w, h] = overview.frame
      const data = new Uint8ClampedArray(w * h * 4)
      for (let j = 0; j < h; j++) {
        const start = ((y + j) * SIZE + x) * 4
        data.set(overview.pixels.subarray(start, start + w * 4), j * w * 4)
      }
      return { data, width: w, height: h }
    }
    const outline = alphaBounds(overview.pixels, overview.frame)
    if (outline.area < 30) return null
    let colorful
    if (options?.dish) {
      const prior = !options.focus && !options.quickOnly && recall(overview.pixels, options)
      if (prior) return prior
      const preview = live.reuse(options.preview, overview.pixels)
      if (!outline.masked && options.onSticker) {
        options.onSticker(require('../utils/frame-matte').stickerTask(previewFrame, preview?.mask, preview && options.preview?.shot?.sticker, () => head?.sticker?.(image, preview?.mask)))
      }
      if (preview?.source === 'semantic' && preview.stable && !options.quickOnly) return preview
      const dish = preview || quick.match(overview.pixels, true)
      if (!dish && !options.quickOnly) colorful = mealScene.appearance(overview.pixels, true)
      if (dish?.source === 'dish') return { ...dish, kind: FOOD, tip: '根据相似菜品推荐，请核对菜名和主料。' }
      if (options.quickOnly || options.cancelled?.()) return null
      const pack = await recipePackage(overview.pixels, options.cancelled)
      if (options.cancelled?.()) return null
      if (pack) return pack
    }
    if (options?.fridge && !options.dish) {
      const match = live.reuse(options.preview, overview.pixels, options.onFeatures) ||
        await grocery.recognize(overview.pixels, options.scope, options.onFeatures, options.cancelled).catch(() => null)
      if (options.onSticker) options.onSticker(() => require('../utils/frame-matte').preview(previewFrame()))
      if (match) {
        if (match.source === 'package' && options.onSticker) {
          const box = quick.region(overview.pixels)
          if (box && box[3] >= box[2] * 2.5) options.onSticker(() => require('./bottle').preview(image, box))
        }
        return { ...result({ name: match.name, kind: FOOD }, {}), ...match }
      }
      if (options.cancelled?.()) return null
      const green = mealScene.appearance(overview.pixels, false)
      if (green) return green
    }
    const fruit = fruitEvidence(overview.pixels, SIZE, outline.area)
    if (fruit?.strong) return result({ name: fruit.name, kind: FOOD }, {})

    const short = Math.min(width, height), long = Math.max(width, height)
    let primary, secondary
    if (outline.masked) {
      const [fx, fy, fw, fh] = overview.frame
      const [x, y, w, h] = outline.box
      const cx = (x + w / 2 - fx) * width / fw, cy = (y + h / 2 - fy) * height / fh
      const side = Math.max(w * width / fw, h * height / fh)
      // Narrow subjects lose much of the input resolution to empty margins.
      const tall = isTall(outline)
      primary = draw(ctx, image, square(cx, cy, tall ? side : side * 1.12))
      secondary = square(cx, cy, tall ? side * .90 : side)
    } else if (width > height * 1.12) {
      primary = overview
      secondary = square(width / 2, height / 2 - short * .05, long * .80)
    } else {
      primary = draw(ctx, image, square(width / 2, height / 2, short * .94))
      secondary = square(width / 2, height / 2, short * .80)
    }
    if (options?.fridge && !options?.dish && !outline.masked && (!options.quickOnly || options.fastPantry)) {
      await waitHead()
      if (options.cancelled?.()) return null
      const fast = head?.scanFridge?.(primary.pixels, () => draw(ctx, image, secondary).pixels, previewFrame, options)
      if (fast) return fast
    }
    if (options?.quickOnly) return null
    if (options?.dish && !outline.masked) {
      await waitHead()
      if (options.cancelled?.()) return null
      if (head?.scanDish) {
        const fast = head.scanDish(primary.pixels, () => draw(ctx, image, secondary).pixels, previewFrame, options, colorful, !options.focus)
        if (fast) return fast
      }
    }
    const first = await inspect(primary, false, options?.cancelled, options?.dish, !!options?.focus)
    if (options?.cancelled?.()) return null
    if (first?.unrelated) return null
    if (first?.table && !options?.focus && first.winner?.kind !== PET) return { table: true }
    const confirmed = confirmFruit(fruit, first)
    if (confirmed) return confirmed
    const initial = first && first.winner
    const rivals = options?.dish && mealRivals(initial)
    const meal = first?.meal && head.choose(first.meal)
    // A plated dish can contain the raw ingredient identified by
    // ImageNet. Require strong dish evidence before replacing that label.
    const prepared = meal && initial?.kind === FOOD && !meal.tentative &&
      (meal.name.includes(initial.name) || meal.items?.includes(initial.name))
    const protectedObject = initial && !rivals && !prepared && (initial.kind !== FOOD || initial.best >= .62)
    if (colorful && !protectedObject && (!meal || meal.tentative)) return colorful
    if (meal && !protectedObject && (!meal.tentative || meal.stable)) return meal
    const checkMeal = (meal || first?.meal?.affinity >= .56 || (options?.dish && pending)) && !protectedObject
    if (options?.dish && !checkMeal && !initial && first?.peak < .08) return null
    if (!checkMeal && rivals && (initial.best < .5 || support(first.scores, rivals).sum >= .10)) return null
    const clearPet = options?.dish && initial?.kind === PET && initial.ids.includes(first.top) && initial.best >= .18 && initial.sum >= .78
    const confident = initial && !rivals && (initial.ids === keyboards ? initial.sum >= .60 : initial.best >= .62 || clearPet)
    if (confident && !checkMeal && first.top !== JACKFRUIT && initial.ids !== vessels && initial.ids !== bottles) {
      return result(initial, first.looks)
    }
    // A tighter crop on gray checks that the white matte did not drive the label.
    if (options?.cancelled?.()) return null
    const second = await inspect(draw(ctx, image, secondary), outline.masked, options?.cancelled, options?.dish, true)
    if (options?.cancelled?.()) return null
    let selected = crossCheck(first, second)
    // A broad silhouette can be ambiguous between cats and dogs. Use a
    // detail view only if one of the other views already supports a cat.
    if ((!selected || selected.winner?.name === '狗') && first && second &&
        [first, second].some(v => (cats.includes(v.top) || wildCats.includes(v.top)) &&
          support(v.scores, cats).sum >= .075)) {
      const [sx, sy, sw] = secondary
      const box = outline.masked ? square(sx + sw / 2, sy + sw / 2, sw * .93)
        : square(width / 2, height / 2, long * .96)
      const close = await inspect(draw(ctx, image, box), true, options?.cancelled, options?.dish)
      if (options?.cancelled?.()) return null
      if (close?.winner?.ids === cats && close.winner.sum >= .26) selected = close
    }
    if (options?.dish) {
      if (second?.unrelated && first?.meal?.affinity < .62) return null
      const object = recipeResult(first, second, selected)
      if (object && object.kind !== FOOD && !mealRivals(selected.winner)) return object
      // Disagreement between two distinct animal or object votes is
      // not evidence that the image contains a meal.
      if ([first, second].some(view => {
        const w = view?.winner
        return w && w.kind !== FOOD && !mealRivals(w) && w.best >= .38
      })) return object?.kind === FOOD ? null : object
      const choice = first?.meal ? head.choose(first.meal, second?.meal)
        : second?.meal && head.choose(second.meal)
      // For bowls, a tight crop can remove the broth and leave only
      // chunks. Check the entire sensor image before proposing a dry dish.
      if (options.sensor && height > width && first?.top === second?.top && [926, 927].includes(first?.top) &&
          Math.min(first.peak, second.peak) > .3 && (!choice || choice.tentative && !/汤|锅|羹/.test(choice.name))) {
        const whole = await inspect(overview, false, options.cancelled, true, true)
        if (options.cancelled?.()) return null
        const soup = whole?.meal && head.choose(whole.meal)
        if (soup && /汤|锅|羹/.test(soup.name)) return { ...soup, tentative: true, items: [] }
      }
      if (choice && (!object || object.tentative || choice.tentative === false)) return choice
      return object || null
    }
    if (options?.fridge && selected?.winner?.name === '瓶罐') return null
    return selected ? result(selected.winner, selected.looks) : null
  } catch (_) {
    return null
  }
}

function warmup(dish) { loadDishes(); head?.warmup?.(); if (!dish) grocery.warmup() }
module.exports = { read, describe, indexStock, warmup, tracking(scope, update, dish, recipes) {
  warmup(dish)
  const pred = dish ? (f, s, p, px) => head?.preview?.(f, s, inspect, mealRivals, p, px) : (f, s) => head?.previewFridge?.(f, s)
  return live.tracking(scope, update, dish, pred, recipes, f => head?.maskFor?.(f), (v, m) => head?.renderSticker?.(v, m))
} }
