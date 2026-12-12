const { infer } = require('./mobile')

// ImageNet with background at index zero. Group visually similar classes
// before ranking, and avoid naming breeds or the contents of containers.
const groups = [
  ['猫', [282,283,284,285,286], '宠物'],
  ['狗', Array.from({length:118}, (_,i) => i+152), '宠物'],
  ['杯子', [505,648,969]], ['瓶罐', [441,504,654,738,774,899,900,902,908]],
  ['碗', [660,810]], ['平底锅', [568]], ['炒锅', [910]], ['茶壶', [850,506]],
  ['电炖锅', [522]], ['汤勺', [619]], ['锅铲', [814]], ['微波炉', [652]],
  ['冰箱', [761]], ['烤面包机', [860]], ['纸巾', [701,1000]], ['花瓶', [884]],
  ['背包', [415]], ['雨伞', [880]], ['键盘', [509,879]], ['鼠标', [674]],
  ['手机', [488]], ['笔记本电脑', [621,682]], ['遥控器', [762]], ['玩具熊', [851]],
  ['太阳镜', [838]], ['时钟', [410,531,893]], ['自行车', [445,672]]
]
const foods = '鳄梨酱 清汤 火锅 甜点 冰淇淋 冰棍 法棍 贝果 椒盐卷饼 汉堡 热狗 土豆泥 卷心菜 西兰花 花菜 西葫芦 金丝瓜 南瓜 奶油南瓜 黄瓜 洋蓟 彩椒 刺菜 蘑菇 苹果 草莓 橙子 柠檬 无花果 菠萝 香蕉 菠萝蜜 释迦果 石榴'.split(' ')
foods.forEach((name,i) => groups.push([name, [925+i], '食物']))
groups.push(['意面',[960],'食物'], ['披萨',[964],'食物'], ['咖啡',[968],'食物'])

function describe(scores, pixels) {
  let winner, high = 0
  const peak = Math.max(...scores)
  for (const [name, ids, kind = '生活用品'] of groups) {
    const best = Math.max(...ids.map(i => scores[i]))
    const sum = ids.reduce((s,i) => s + scores[i], 0)
    // A large group (especially dogs) must also have an individually strong match.
    if (best < Math.max(peak * .72, .095) || sum < (name === '猫' ? .19 : .30) || sum <= high) continue
    high = sum
    winner = { name, kind }
  }
  if (!winner) return null
  const obj = winner
  let warm = 0, count = 0, dark = 0, neck = 0, pale = 0
  for (let i = 0; i < pixels.length; i += 4) {
    const r = pixels[i], g = pixels[i+1], b = pixels[i+2]
    if (pixels[i+3] < 180 || Math.min(r,g,b) > 229) continue
    count++
    if (r > g + 15 && g > b + 15 && r > 110) warm++
    if (r >= 180 && g >= 165 && b > 100 && r > b + 15) pale++
    const y = Math.floor(i / 640), x = i / 4 % 160
    if (y < 32 && x > 56 && x < 104) {
      neck++
      if (Math.max(r,g,b) < 145 && Math.max(r,g,b)-Math.min(r,g,b) < 40) dark++
    }
  }
  if (obj.name === '猫' && warm > count * .36) obj.name = '橘色猫咪'
  if (obj.name === '瓶罐' && neck > 300 && dark > neck * .32 && scores[504]+scores[900]+scores[902] > .05) {
    obj.name = '疑似保温杯'
    obj.tip = (pale > count * .36 ? '浅色杯身，' : '') + '顶部有深色杯口。仅凭照片无法判断材质、保温性能或杯中饮品。'
  }
  if (!obj.tip) obj.tip = obj.kind === '宠物'
    ? '镜头里可能是小动物。想识别食材，可以换个角度，让食材占满画面。'
    : obj.kind === '食物' ? '仅识别到外观，请按实际配料核对食材。'
    : '这可能是日用品。若要识别里面的食材，请拍清包装文字或单独拍摄内容物。'
  return obj
}

async function read(path) {
  const canvas = wx.createOffscreenCanvas({ type:'2d', width:160, height:160 })
  const image = canvas.createImage()
  await new Promise((resolve,reject) => {
    image.onload = resolve
    image.onerror = reject
    image.src = path
  })
  const ctx = canvas.getContext('2d')
  // The server centers the subject inside 88% of a square PNG. Keep a
  // small amount of surrounding context on ordinary unprocessed photos.
  const side = Math.min(image.width, image.height) * (image.width === image.height ? .79 : .94)
  ctx.drawImage(image, (image.width-side)/2, (image.height-side)/2, side, side, 0,0,160,160)
  const rgba = ctx.getImageData(0,0,160,160).data
  return describe(infer(rgba),rgba)
}

module.exports = { read, describe }
