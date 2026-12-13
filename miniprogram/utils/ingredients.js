const names = {
  鸡蛋: ['土鸡蛋', '蛋液', '全蛋'],
  番茄: ['西红柿', '洋柿子'],
  土豆: ['马铃薯', '洋芋'],
  胡萝卜: ['红萝卜'],
  白萝卜: [],
  青椒: ['青辣椒', '绿彩椒'],
  红椒: ['红彩椒'],
  小米椒: ['小米辣', '朝天椒'],
  干辣椒: ['干红椒'],
  辣椒: ['鲜辣椒'],
  菜花: ['花菜', '花椰菜'],
  西兰花: ['西蓝花'],
  大白菜: ['黄芽菜', '白菜'],
  卷心菜: ['包菜', '圆白菜', '甘蓝'],
  小白菜: [],
  青菜: [],
  娃娃菜: [],
  油麦菜: [],
  生菜: [],
  菠菜: [],
  茼蒿: [],
  芹菜: ['西芹'],
  韭菜: [],
  韭黄: [],
  豆芽: [],
  黄豆芽: [],
  绿豆芽: [],
  洋葱: [],
  大葱: ['葱白'],
  小葱: ['香葱', '葱花', '葱段', '葱'],
  生姜: ['老姜', '姜片', '姜丝', '姜末', '姜'],
  大蒜: ['蒜瓣', '蒜片', '蒜末', '蒜泥', '蒜蓉', '蒜头', '蒜'],
  蒜薹: ['蒜苔'],
  香菜: ['芫荽'],
  冬瓜: [],
  南瓜: [],
  西葫芦: [],
  丝瓜: [],
  黄瓜: [],
  苦瓜: [],
  茄子: [],
  莲藕: ['藕片'],
  山药: [],
  红薯: ['地瓜'],
  芋头: [],
  玉米: [],
  玉米粒: [],
  玉米淀粉: [],
  四季豆: ['芸豆'],
  豆角: ['豇豆'],
  毛豆: [],
  豌豆: [],
  豆腐: [],
  嫩豆腐: ['内酯豆腐'],
  老豆腐: ['北豆腐'],
  豆腐干: ['豆干', '香干'],
  豆腐皮: ['千张'],
  腐竹: [],
  面筋: [],
  海带: [],
  紫菜: [],
  木耳: ['黑木耳'],
  香菇: [],
  口蘑: [],
  平菇: [],
  金针菇: [],
  杏鲍菇: [],
  冬笋: [],
  竹笋: [],
  笋: [],
  酸菜: [],
  梅干菜: [],
  榨菜: [],
  泡椒: [],
  剁椒: [],
  豆豉: [],
  猪肉: [],
  猪瘦肉: ['瘦猪肉', '瘦肉'],
  五花肉: ['猪五花'],
  猪里脊: ['里脊肉'],
  猪肉馅: ['肉末', '肉馅', '猪肉末'],
  排骨: ['猪排骨', '猪肋排'],
  猪蹄: [],
  牛肉: [],
  牛肉末: ['牛肉馅'],
  牛腩: [],
  牛腱: ['牛腱子'],
  肥牛: [],
  羊肉: [],
  羊排: [],
  鸡肉: [],
  鸡胸肉: ['鸡胸脯肉', '鸡胸'],
  鸡腿: [],
  鸡腿肉: [],
  鸡翅: [],
  鸭肉: [],
  腊肠: [],
  香肠: [],
  腊肉: [],
  火腿: [],
  培根: [],
  鲈鱼: [],
  鲫鱼: [],
  鲤鱼: [],
  草鱼: [],
  带鱼: [],
  黄鱼: ['黄花鱼'],
  三文鱼: [],
  鱼肉: ['鱼片'],
  虾仁: [],
  鲜虾: ['大虾', '基围虾', '明虾', '虾'],
  虾滑: [],
  鱿鱼: [],
  蛤蜊: ['花蛤'],
  扇贝: [],
  生蚝: ['牡蛎'],
  螃蟹: [],
  大米: ['白米'],
  米饭: [],
  糯米: [],
  小米: [],
  面粉: [],
  面条: [],
  意大利面: ['意面'],
  粉丝: [],
  米粉: [],
  年糕: [],
  馒头: [],
  燕麦: [],
  花生: ['花生米'],
  腰果: [],
  芝麻: [],
  芝麻油: ['香油', '麻油'],
  牛奶: ['纯牛奶'],
  椰奶: [],
  酸奶: [],
  黄油: [],
  芝士: ['奶酪'],
  淡奶油: [],
  盐: ['食用盐', '精盐', '食盐'],
  白糖: ['白砂糖', '糖'],
  冰糖: [],
  红糖: [],
  蜂蜜: [],
  生抽: [],
  老抽: [],
  酱油: [],
  蚝油: [],
  豆瓣酱: ['郫县豆瓣酱'],
  黄豆酱: [],
  甜面酱: [],
  番茄酱: ['西红柿酱'],
  辣椒酱: [],
  黑胡椒: ['黑胡椒粉'],
  白胡椒: ['白胡椒粉'],
  胡椒: ['胡椒粉'],
  花椒: ['花椒粒'],
  八角: ['大料'],
  桂皮: [],
  香叶: [],
  孜然: ['孜然粉'],
  料酒: [],
  黄酒: [],
  陈醋: ['老陈醋'],
  白醋: [],
  米醋: [],
  醋: [],
  生粉: [],
  淀粉: [],
  食用油: ['植物油'],
  猪油: [],
  花生油: [],
  橄榄油: [],
  菜籽油: [],
  豆油: [],
  玉米油: [],
  鸡精: [],
  味精: [],
  柠檬: [],
  苹果: [],
  菠萝: [],
}

const aliases = Object.create(null)
Object.keys(names).forEach(name => {
  aliases[name] = name
  names[name].forEach(alias => {
    aliases[alias] = name
  })
})
const ingredientPattern = Object.keys(aliases)
  .sort((left, right) => right.length - left.length)
  .join('|')

const number = '(?:\\d+(?:[.．]\\d+)?(?:\\s*[/／]\\s*\\d+)?|[零〇一二两三四五六七八九十百]+|半)'
const measure = `${number}(?:\\s*[-–—~～至到]\\s*${number})?`
const unit = '千克|公斤|毫升|公升|市斤|大汤匙|小汤匙|汤匙|茶匙|大勺|小勺|大匙|小匙|ml|kg|克|毫克|升|斤|两|g|l|勺|匙|个|枚|只|条|根|把|棵|颗|瓣|朵|粒|段|片|块|节|张|袋|盒|瓶|罐|碗|杯|撮'
const approximate = '少许|适量|若干|少量|一点点|一点'
const quantity = `(约?\\s*${measure})\\s*(${unit})`
const afterQuantity = new RegExp(`^\\s*[:：=]?\\s*[(（]?\\s*(?:(${approximate})|${quantity})(?![a-z])`, 'i')
const beforeQuantity = new RegExp(`(?:^|\\b|[和与及加]\\s*)${quantity}\\s*$`, 'i')
const emojiChar = '(?:[\\u2600-\\u27bf\\u2b50\\u2b55\\ufe0f\\u200d]|[\\ud83c-\\ud83e][\\udc00-\\udfff])'
const ingredientCharacters = `(?:[\\u3400-\\u9fffA-Za-z· -]|${emojiChar})`
const standaloneIngredient = new RegExp(`^(?:[\\u3400-\\u9fffA-Za-z]|${emojiChar})${ingredientCharacters}{0,24}$`)
const standaloneWithSuffix = new RegExp(`^(${ingredientCharacters}{1,25}?)\\s*[:：=]?\\s*[(（]?\\s*((?:${approximate}|${quantity}))\\s*[)）]?\\s*$`, 'i')
const standaloneWithPrefix = new RegExp(`^(${quantity})\\s*(${ingredientCharacters}{1,25})$`, 'i')
const section = /(^|[\n。；;])\s*(?:(?:所需)?食材|材料|原料|用料|主料|辅料|配料|调料)\s*[:：]\s*/g
const direction = /(?:步骤|做法|(?:烹饪|制作)?方法|制作过程)\s*[:：]/

function clean(value, limit) {
  if (typeof value !== 'string' && typeof value !== 'number') return ''
  const trimmed = String(value).replace(/[\u0000-\u001f\u007f]/g, ' ').trim()
  return Array.from(trimmed).slice(0, limit).join('')
}

function toNarrow(value) {
  return value.replace(/[０-９Ａ-Ｚａ-ｚ]/g, char => String.fromCharCode(char.charCodeAt(0) - 0xfee0))
}

function normalizeIngredients(list) {
  if (!Array.isArray(list)) return []
  return list.slice(0, 40).map(item => {
    if (!item || typeof item !== 'object') return null
    const rawName = clean(item.name, 30)
    if (!rawName) return null
    return {
      name: aliases[rawName] || rawName,
      amount: numericAmount(toNarrow(clean(item.amount, 24))),
      unit: toNarrow(clean(item.unit, 12)),
    }
  }).filter(Boolean)
}

function numericAmount(input) {
  const value = input.replace(/\s/g, '').replace(/[．]/g, '.').replace(/[／]/g, '/')
  if (value === '半') return 0.5
  const digits = '零一二三四五六七八九'
  if (/^[零〇一二两三四五六七八九十百]+$/.test(value)) {
    const digit = char => char === '两' ? 2 : char === '〇' ? 0 : digits.indexOf(char)
    if (!/[十百]/.test(value)) {
      const amount = Number(Array.from(value, digit).join(''))
      return amount > 0 && amount <= 1000000 ? amount : null
    }
    let total = 0
    let current = 0
    Array.from(value).forEach(char => {
      if (char === '十' || char === '百') {
        total += (current || 1) * (char === '十' ? 10 : 100)
        current = 0
      } else {
        current = digit(char)
      }
    })
    return total + current || null
  }
  const fraction = value.match(/^(\d+)\/(\d+)$/)
  const amount = fraction ? Number(fraction[1]) / Number(fraction[2]) : Number(value)
  return Number.isFinite(amount) && amount > 0 && amount <= 1000000 ? amount : null
}

function formatQuantity(match) {
  if (!match || match[1]) return { amount: null, unit: '' }
  return { amount: numericAmount(match[2]), unit: match[3].toLowerCase() }
}

function readQuantity(before, after, preferPrefix) {
  const prefix = before.match(beforeQuantity)
  if (preferPrefix && prefix) return formatQuantity([null, '', prefix[1], prefix[2]])
  const suffix = after.match(afterQuantity)
  if (suffix) return formatQuantity(suffix)
  if (!prefix) return formatQuantity(null)
  return formatQuantity([null, '', prefix[1], prefix[2]])
}

function analyzeText(input) {
  if (typeof input !== 'string') return []
  let value = toNarrow(input.trim().slice(0, 3000))
  if (!value) return []
  const markedSections = [...value.matchAll(section)]
  if (markedSections.length) value = value.slice(markedSections[0].index).split(direction)[0].replace(section, '\n')
  const result = new Map()
  const add = (name, detail) => {
    const previous = result.get(name)
    if (!previous || (!previous.amount && detail.amount)) result.set(name, { name, ...detail })
  }
  value.split(/[\n\r，,、；;|＋+。]+/).forEach(rawPart => {
    const part = rawPart.trim().replace(/^(?:[-•]\s*|\d+\.\s+)/, '')
    const matches = [...part.matchAll(new RegExp(ingredientPattern, 'g'))]
    const suffix = part.match(standaloneWithSuffix)
    const prefix = part.match(standaloneWithPrefix)
    const plainName = suffix ? suffix[1].trim() : prefix ? prefix[4].trim() : ''
    if (plainName && !aliases[plainName] && matches.length < 2 && standaloneIngredient.test(plainName)
        && !/需要|准备|放入|加入|放点|切成|洗净|倒入|取出|炒|蒸|煎|煮|炖|焯/.test(plainName)) {
      add(plainName, formatQuantity((suffix ? suffix[2] : prefix[1]).match(afterQuantity)))
      return
    }
    const preferPrefix = matches.length > 0 && beforeQuantity.test(part.slice(0, matches[0].index))
    matches.forEach((match, index) => {
      const start = match.index
      const end = start + match[0].length
      const nextStart = index + 1 < matches.length ? matches[index + 1].index : part.length
      const previousEnd = index > 0 ? matches[index - 1].index + matches[index - 1][0].length : 0
      const from = index > 0 && !preferPrefix && !/[和及与加]/.test(part.slice(previousEnd, start)) ? start : previousEnd
      add(aliases[match[0]], readQuantity(part.slice(from, start), part.slice(end, nextStart), preferPrefix))
    })
    if (markedSections.length && !matches.length && standaloneIngredient.test(part) && !/如下|适量|少许|可选|按口味/.test(part)) {
      add(part, formatQuantity(null))
    }
  })
  if (/(?:炒|蒸|煎|煮)蛋(?!白|黄)|蛋炒饭/.test(value) && !result.has('鸡蛋')) {
    add('鸡蛋', formatQuantity(null))
  }
  return normalizeIngredients(Array.from(result.values()))
}

function ingredientSummary(items) {
  return items.map(item => item.amount ? `${item.name} ${item.amount}${item.unit || ''}` : item.name).join(' · ')
}

module.exports = { analyzeText, normalizeIngredients, ingredientSummary }
