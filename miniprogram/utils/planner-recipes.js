// Approximate recipe costing assumptions in yuan per unit. These are local planning values.
const ingredients = {
  牛肋条: { price: 0.070, animal: true },
  白萝卜: { price: 0.005 },
  老豆腐: { price: 0.009 },
  香醋: { price: 0.018, unit: '毫升', scale: 'seasoning' },
  老抽: { price: 0.018, unit: '毫升', scale: 'seasoning' },
  米醋: { price: 0.018, unit: '毫升', scale: 'seasoning' },
  小米辣: { price: 0.025, scale: 'aromatic' },
  洋葱: { price: 0.008 },
  杏鲍菇: { price: 0.018 },
  五花肉: { price: 0.042, animal: true },
  排骨: { price: 0.058, animal: true },
  猪里脊: { price: 0.040, animal: true },
  鸡腿肉: { price: 0.032, animal: true },
  鸡胸肉: { price: 0.028, animal: true },
  鸡翅: { price: 0.052, animal: true },
  鸡蛋: { price: 0.90, unit: '个', whole: true, animal: true },
  鲈鱼: { price: 0.048, animal: true, seafood: true },
  虾仁: { price: 0.075, animal: true, seafood: true },
  虾皮: { price: 0.110, animal: true, seafood: true },
  番茄: { price: 0.014 },
  黄瓜: { price: 0.009 },
  青椒: { price: 0.016 },
  生菜: { price: 0.011 },
  卷心菜: { price: 0.008 },
  娃娃菜: { price: 0.012 },
  西兰花: { price: 0.015 },
  菠菜: { price: 0.013 },
  土豆: { price: 0.007 },
  冬瓜: { price: 0.006 },
  南瓜: { price: 0.008 },
  胡萝卜: { price: 0.008 },
  玉米: { price: 0.016 },
  玉米粒: { price: 0.014 },
  嫩豆腐: { price: 0.009 },
  香菇: { price: 0.025 },
  金针菇: { price: 0.016 },
  木耳: { price: 0.125 },
  紫菜: { price: 0.250 },
  花生: { price: 0.045 },
  面粉: { price: 0.009 },
  柠檬: { price: 2.50, unit: '个', scale: 'aromatic' },
  小葱: { price: 0.015, scale: 'aromatic' },
  生姜: { price: 0.018, scale: 'aromatic' },
  大蒜: { price: 0.018, scale: 'aromatic' },
  干辣椒: { price: 0.045, scale: 'aromatic' },
  花椒: { price: 0.120, scale: 'aromatic' },
  蒸鱼豉油: { price: 0.020, unit: '毫升', scale: 'seasoning' },
  生抽: { price: 0.015, unit: '毫升', scale: 'seasoning' },
  料酒: { price: 0.012, unit: '毫升', scale: 'seasoning' },
  米醋: { price: 0.012, unit: '毫升', scale: 'seasoning' },
  陈醋: { price: 0.014, unit: '毫升', scale: 'seasoning' },
  食用油: { price: 0.012, unit: '毫升', scale: 'seasoning' },
  含糖可乐: { price: 0.012, unit: '毫升', scale: 'liquid' },
  玉米淀粉: { price: 0.015, scale: 'seasoning' },
  豆瓣酱: { price: 0.022, scale: 'seasoning' },
  盐: { price: 0.005, scale: 'seasoning' },
  白糖: { price: 0.013, scale: 'seasoning' },
  冰糖: { price: 0.020, scale: 'seasoning' },
}

const homeRows = require('./home-recipes')
const { hzDishRows } = require('./hz-dishes')
const { xhsDishRows } = require('./xhs-dishes')

const SEAFOOD_RE = /鱼|虾|蟹|贝|蛤|蛏|螺|鱿|鲍|蚝|海鲜|海米|鳗|鳝|鲈|鲫|鲳|鲷|鳊|鳕|鳙|鳜|带鱼|草鱼|石斑|多宝|比目|罗非|龙利|银鱼|凤尾|竹荚|干贝|西施舌/
const SEA_VEG_RE = /海带|紫菜|海苔|裙带菜/
const ANIMAL_RE = /肉|牛|猪|羊|鸡|鸭|排骨|大排|肝|血|杂|肠|火腿|培根|腊|肉松|肉丸|母鸡|高汤|卤肉/
const EGG_RE = /鸡蛋|皮蛋|咸蛋/
const AROMATIC_RE = /葱|姜|蒜|辣椒|花椒|藤椒|香菜|陈皮|柠檬|桂花|茶叶|龙井茶|茴香|胡椒/
const SEASONING_RE = /酱|醋|油|卤|豉|咖喱|糟|酒酿|豆瓣/
const TOFU_RE = /豆腐|豆干|香干|千张|豆皮|腐竹|烤麸|面筋|魔芋/
const MUSHROOM_RE = /菇|菌|木耳|银耳|玉耳|竹荪|羊肚菌|姬松茸|虫草花/
const DRIED_LIGHT_RE = /木耳|玉耳|紫菜|海带芽|笋干|竹荪|干贝|海米|虾皮|银鱼|干辣椒|花椒|藤椒|茶叶|龙井茶|桂花|陈皮|胡椒|黄花菜|海苔/
const STAPLE_ING_RE = /大米|糙米|黑米|红米|紫米|糯米|小米|高粱|藜麦|燕麦|荞麦|杂粮|全麦|面粉|面条|米粉|米线|粉丝|粉条|年糕|元宵|饺子皮|馄饨|玉米面|玉米糁|蒸肉米粉/

function getIngredientInfo(name) {
  if (ingredients[name]) return ingredients[name]
  if (SEA_VEG_RE.test(name)) return { price: 0.030, unit: '克' }
  if (SEAFOOD_RE.test(name)) return { price: 0.055, unit: '克', animal: true, seafood: true }
  if (EGG_RE.test(name)) return { price: name.includes('咸蛋') ? 1.2 : 0.90, unit: '个', whole: true, animal: true }
  if (ANIMAL_RE.test(name)) return { price: 0.042, unit: '克', animal: true }
  if (AROMATIC_RE.test(name)) return { price: 0.018, unit: '克', scale: 'aromatic' }
  if (SEASONING_RE.test(name)) return { price: 0.018, unit: '克', scale: 'seasoning' }
  if (MUSHROOM_RE.test(name)) return { price: 0.028, unit: '克' }
  if (TOFU_RE.test(name)) return { price: 0.012, unit: '克' }
  if (STAPLE_ING_RE.test(name)) return { price: 0.010, unit: '克' }
  return { price: 0.012, unit: '克' }
}

function defaultAmount(name, info, dishType, totalMain) {
  if (info.whole) return totalMain === 1 ? 3 : 2
  if (info.scale === 'aromatic') return DRIED_LIGHT_RE.test(name) ? 5 : 15
  if (info.scale === 'seasoning') return 15
  if (DRIED_LIGHT_RE.test(name)) return 15
  if (dishType === '汤羹') return info.animal ? 180 : 160
  if (info.animal) return totalMain === 1 ? 240 : 180
  return totalMain === 1 ? 280 : 160
}

const PHOTO_DISH = key => `/assets/dishes/${key}.jpg`

// 为经典基础菜品指定一对一精准盘装图（避免任何重复或错配）
const CLASSIC_PHOTO_MAP = {
  'braised-pork': PHOTO_DISH('hz0035'),          // 本帮红烧肉 -> 外婆红烧肉
  'kung-pao-chicken': PHOTO_DISH('hz0020'),      // 家常宫保鸡丁 -> 宫保鸡丁
  'steamed-fish': PHOTO_DISH('hz0254'),          // 广式清蒸鲈鱼 -> 清蒸鲈鱼
  'cola-wings': PHOTO_DISH('hz0052'),            // 柠香可乐鸡翅 -> 可乐鸡翅
  'pepper-pork': PHOTO_DISH('hz0004'),           // 青椒农家小炒肉 -> 农家小炒肉
  'tomato-eggs': PHOTO_DISH('hz0224'),           // 番茄炒蛋 -> 西红柿炒鸡蛋
  'broccoli-shrimp': PHOTO_DISH('hz0268'),       // 蒜香西兰花炒虾仁 -> 西兰花炒虾仁
  'garlic-lettuce': PHOTO_DISH('hz0164'),        // 蒜蓉生菜 -> 蒜蓉生菜
  'torn-cabbage': PHOTO_DISH('hz0117'),          // 手撕包菜 -> 手撕包菜
  'mapo-tofu': PHOTO_DISH('hz0197'),             // 香菇麻婆豆腐 -> 麻婆豆腐
  'corn-ribs-soup': PHOTO_DISH('hz0283'),        // 玉米胡萝卜排骨汤 -> 玉米排骨汤
  'egg-drop-soup': PHOTO_DISH('hz0284'),         // 虾皮紫菜蛋花汤 -> 紫菜蛋花汤
  'steamed-chicken': PHOTO_DISH('hz0002'),       // 姜葱蒸鸡腿 -> 葱油鸡
  'steamed-egg': PHOTO_DISH('hz0238'),           // 葱香鸡蛋羹 -> 葱花蒸蛋
  'corn-chicken': PHOTO_DISH('hz0289'),          // 香菇玉米炖鸡 -> 玉米胡萝卜鸡汤
  'mushroom-pork': PHOTO_DISH('hz0083'),         // 香菇里脊蒸盘 -> 香菇蒸肉饼
  'soy-chicken-breast': PHOTO_DISH('hz0024'),    // 葱姜手撕鸡 -> 藤椒鸡
  'cucumber-wood-ear': PHOTO_DISH('hz0179'),     // 黄瓜拌木耳 -> 陈醋拌木耳
  'steamed-pumpkin': PHOTO_DISH('classic_steamed_pumpkin'),      // 清蒸南瓜（独立盘装图）
  'garlic-spinach': PHOTO_DISH('hz0134'),        // 清拌蒜香菠菜 -> 蒜泥拌菠菜
  'baby-cabbage': PHOTO_DISH('hz0123'),          // 菌菇蒸娃娃菜 -> 蒜蓉娃娃菜
  'spicy-potato': PHOTO_DISH('hz0132'),          // 酸辣土豆丝 -> 酸辣土豆丝
  'smacked-cucumber': PHOTO_DISH('hz0178'),      // 蒜香拍黄瓜 -> 拍黄瓜
  'blanched-broccoli': PHOTO_DISH('hz0119'),     // 清炒西兰花 -> 清炒西兰花
  'sweet-sour-pork': PHOTO_DISH('classic_sweet_sour_pork'),      // 糖醋里脊（独立盘装图）
  'pork-dumplings': PHOTO_DISH('classic_pork_dumplings'),        // 手工香菇猪肉饺子（独立盘装图）
  'tomato-tofu-soup': PHOTO_DISH('classic_tomato_tofu_soup'),    // 番茄豆腐汤（独立盘装图）
  'winter-melon-soup': PHOTO_DISH('classic_winter_melon_soup'),  // 冬瓜香菇汤（独立盘装图）
  'corn-carrot-soup': PHOTO_DISH('classic_corn_carrot_soup'),    // 玉米胡萝卜素汤（独立盘装图）
}

// 兜底配图映射（供自定义菜或外部调用时，精准匹配已有独立盘装 WebP）
function pickHzDishPhoto(title, dishType, ingStr, method, flavor) {
  const name = String(title || '')
  if (dishType === '汤羹') {
    if (/番茄|西红柿|罗宋/.test(name)) return PHOTO_DISH('hz0285')
    if (/鲫鱼|鱼头|黄鱼/.test(name)) return PHOTO_DISH('hz0297')
    if (/排骨|筒骨|莲藕|玉米/.test(name)) return PHOTO_DISH('hz0283')
    if (/鸡汤|母鸡/.test(name)) return PHOTO_DISH('hz0271')
    if (/紫菜|裙带菜/.test(name)) return PHOTO_DISH('hz0284')
    return PHOTO_DISH('hz0293')
  }
  if (dishType === '鱼虾菜') {
    if (/虾/.test(name)) return PHOTO_DISH('hz0268')
    if (/花甲|蛤蜊/.test(name)) return PHOTO_DISH('hz0262')
    if (/酸菜/.test(name)) return PHOTO_DISH('hz0246')
    if (/清蒸|葱油/.test(name)) return PHOTO_DISH('hz0254')
    return PHOTO_DISH('hz0252')
  }
  if (dishType === '蛋类菜') {
    if (/番茄|西红柿/.test(name)) return PHOTO_DISH('hz0224')
    if (/蒸|羹/.test(name + (method || ''))) return PHOTO_DISH('hz0238')
    return PHOTO_DISH('hz0236')
  }
  if (dishType === '豆制品') {
    if (/麻婆/.test(name)) return PHOTO_DISH('hz0197')
    if (/腐竹|千张|香干/.test(name)) return PHOTO_DISH('hz0199')
    return PHOTO_DISH('hz0207')
  }
  if (dishType === '肉禽菜') {
    if (/鸡翅/.test(name)) return PHOTO_DISH('hz0052')
    if (/牛/.test(name)) return /炖|焖|烧/.test(name) ? PHOTO_DISH('hz0010') : PHOTO_DISH('hz0039')
    if (/鸡/.test(name)) return PHOTO_DISH('hz0020')
    if (/排骨|仔排/.test(name)) return PHOTO_DISH('hz0022')
    if (/红烧肉|烧肉/.test(name)) return PHOTO_DISH('hz0035')
    return PHOTO_DISH('hz0004')
  }
  if (/茄子|地三鲜/.test(name)) return PHOTO_DISH('hz0124')
  if (/包菜|白菜|娃娃菜/.test(name)) return PHOTO_DISH('hz0117')
  if (/土豆/.test(name)) return PHOTO_DISH('hz0132')
  if (/笋/.test(name)) return PHOTO_DISH('hz0137')
  if (/西兰花/.test(name)) return PHOTO_DISH('hz0119')
  return PHOTO_DISH('hz0126')
}

const step = (phase, minutes, text, timer = 0) => ({ phase, minutes, text, timer })
// Ingredient quantities are for two servings.
const recipes = [
  {
    id: 'braised-pork', title: '本帮红烧肉', cuisine: '江浙菜', category: 'meat', complexity: 3, tags: ['下饭', '咸甜'],
    items: [['五花肉', 350], ['小葱', 15], ['生姜', 10], ['冰糖', 22], ['生抽', 20], ['食用油', 8]],
    steps: [
      step('prep', 7, '五花肉切 2.5 厘米方块。冷水下锅加姜片焯水 5 分钟，撇去浮沫后沥干。'),
      step('active_fry', 5, '少油小火炒冰糖至琥珀色，下五花肉翻炒上色，冲入没过肉的开水，加生抽、葱结。'),
      step('parallel_cook', 40, '转砂锅小火加盖慢炖至肉软，再开盖收浓汤汁。', 2400),
    ],
  },
  {
    id: 'kung-pao-chicken', title: '家常宫保鸡丁', cuisine: '川湘菜', category: 'mixed', complexity: 3, tags: ['微辣', '酸甜', '下饭'],
    items: [['鸡腿肉', 260], ['黄瓜', 100], ['花生', 40], ['小葱', 20], ['生抽', 15], ['玉米淀粉', 6], ['米醋', 10], ['白糖', 8], ['干辣椒', 3], ['食用油', 10]],
    steps: [
      step('prep', 6, '鸡肉与黄瓜分别切丁。鸡丁加少许生抽、淀粉抓匀。另用剩余生抽、糖、醋和少量水调汁。'),
      step('marinate', 10, '鸡丁静置腌制 10 分钟。把葱切段，干辣椒剪段，备好熟花生。', 600),
      step('active_fry', 4, '锅中热油，炒香干辣椒和葱段，再滑炒鸡丁至完全熟透。下黄瓜与碗汁炒匀，关火拌入花生。'),
    ],
  },
  {
    id: 'steamed-fish', title: '广式清蒸鲈鱼', cuisine: '粤菜', category: 'meat', complexity: 2, tags: ['清淡'],
    items: [['鲈鱼', 500], ['小葱', 25], ['生姜', 15], ['蒸鱼豉油', 25], ['食用油', 12]],
    steps: [
      step('prep', 4, '洗净处理过的鲈鱼，切葱丝和姜丝。盘底垫姜丝，鱼身也放少许。'),
      step('parallel_cook', 10, '蒸锅水开后大火蒸鱼约 8 分钟，按鱼的大小调整到鱼肉熟透。关火稍焖后倒掉盘中汤水。', 480),
      step('active_fry', 2, '铺葱丝，淋蒸鱼豉油。把油烧热，用勺少量浇在葱丝上。'),
    ],
  },
  {
    id: 'cola-wings', title: '柠香可乐鸡翅', cuisine: '家常菜', category: 'meat', complexity: 1, tags: ['咸甜', '下饭'],
    items: [['鸡翅', 320], ['含糖可乐', 250], ['柠檬', 0.5], ['生抽', 15], ['生姜', 10], ['食用油', 8]],
    steps: [
      step('prep', 5, '鸡翅两面划浅口，冷水加姜片煮开焯水后沥干。柠檬去籽切片。'),
      step('active_fry', 4, '少油煎鸡翅至两面金黄，倒入可乐与生抽。'),
      step('parallel_cook', 13, '盖锅焖至鸡翅熟透。最后加去籽柠檬片，开盖把汁收浓。', 720),
    ],
  },
  {
    id: 'pepper-pork', title: '青椒农家小炒肉', cuisine: '川湘菜', category: 'mixed', complexity: 2, tags: ['微辣', '下饭'],
    items: [['五花肉', 180], ['青椒', 200], ['大蒜', 20], ['生抽', 15], ['食用油', 5]],
    steps: [
      step('prep', 5, '青椒去蒂拍扁切块，五花肉切薄片，蒜拍松。'),
      step('active_fry', 6, '干锅煸青椒至表面微皱后盛出。少油煸熟五花肉，炒香蒜，倒回青椒加生抽翻匀。'),
    ],
  },
  {
    id: 'tomato-eggs', title: '番茄炒蛋', cuisine: '家常菜', category: 'mixed', complexity: 1, tags: ['酸甜', '清淡', '下饭'],
    items: [['番茄', 320], ['鸡蛋', 3], ['盐', 3], ['食用油', 12]],
    steps: [
      step('prep', 3, '番茄大部分切块，留一小部分切碎。鸡蛋加少盐与一勺水打散。'),
      step('active_fry', 4, '滑炒鸡蛋至凝固后盛出。用底油炒软番茄，再倒回鸡蛋，加剩余的盐翻匀。'),
    ],
  },
  {
    id: 'broccoli-shrimp', title: '蒜香西兰花炒虾仁', cuisine: '家常菜', category: 'mixed', complexity: 2, tags: ['清淡'],
    items: [['虾仁', 180], ['西兰花', 260], ['大蒜', 15], ['盐', 2.5], ['食用油', 8]],
    steps: [
      step('prep', 6, '虾仁擦干，西兰花剪成小朵，沸水焯一分钟后捞出。切好蒜末。', 60),
      step('active_fry', 4, '下蒜末炒香，再下虾仁炒至通体变色熟透，加入西兰花和盐快速翻匀。'),
    ],
  },
  {
    id: 'garlic-lettuce', title: '蒜蓉生菜', cuisine: '粤菜', category: 'veg', complexity: 1, tags: ['清淡'],
    items: [['生菜', 300], ['大蒜', 18], ['生抽', 10], ['食用油', 8]],
    steps: [
      step('prep', 3, '生菜洗净手撕大块，大蒜剁成末。'),
      step('active_fry', 3, '沸水烫生菜至叶片变软，捞出沥干。热油炒蒜末，加生抽拌匀，浇到生菜上。'),
    ],
  },
  {
    id: 'torn-cabbage', title: '手撕包菜', cuisine: '川湘菜', category: 'veg', complexity: 2, tags: ['微辣', '下饭'],
    items: [['卷心菜', 320], ['大蒜', 15], ['干辣椒', 3], ['生抽', 15], ['陈醋', 8], ['食用油', 12]],
    steps: [
      step('prep', 4, '包菜手撕大片，洗净沥干，准备蒜片和干辣椒。'),
      step('active_fry', 3, '热油爆香蒜片和干辣椒，大火快炒包菜，淋生抽、陈醋翻匀。'),
    ],
  },
  {
    id: 'mapo-tofu', title: '香菇麻婆豆腐', cuisine: '川湘菜', category: 'veg', complexity: 2, tags: ['微辣', '下饭'],
    items: [['嫩豆腐', 350], ['香菇', 65], ['小葱', 10], ['豆瓣酱', 15], ['玉米淀粉', 6], ['花椒', 2], ['食用油', 10]],
    steps: [
      step('prep', 5, '豆腐切块后入沸水焯一分钟。香菇切碎，小葱切花，淀粉调成水淀粉。', 60),
      step('active_fry', 6, '炒香香菇、豆瓣酱和花椒。加少量水和豆腐，煮约 3 分钟，以水淀粉勾芡，撒葱花。', 180),
    ],
  },
  {
    id: 'corn-ribs-soup', title: '玉米胡萝卜排骨汤', cuisine: '粤菜', category: 'soup', complexity: 2, tags: ['清淡', '汤煲'],
    items: [['排骨', 300], ['玉米', 220], ['胡萝卜', 120], ['生姜', 12], ['盐', 3]],
    steps: [
      step('prep', 6, '排骨冷水加姜片焯煮，洗净浮沫。玉米和胡萝卜切块。'),
      step('parallel_cook', 45, '排骨和蔬菜一起加水煮开，转小火炖至排骨和玉米熟软，出锅前加盐。', 2700),
    ],
  },
  {
    id: 'egg-drop-soup', title: '虾皮紫菜蛋花汤', cuisine: '家常菜', category: 'soup', complexity: 1, tags: ['清淡'],
    items: [['紫菜', 8], ['鸡蛋', 1], ['虾皮', 5], ['盐', 2]],
    steps: [
      step('prep', 2, '紫菜撕小片，虾皮用清水冲洗，鸡蛋打散。'),
      step('parallel_cook', 3, '水开下紫菜和虾皮煮 1 分钟。淋入蛋液，待蛋花完全凝固后试味加盐。', 60),
    ],
  },
  {
    id: 'steamed-chicken', title: '姜葱蒸鸡腿', cuisine: '粤菜', category: 'meat', complexity: 1, tags: ['清淡', '下饭'],
    items: [['鸡腿肉', 320], ['生姜', 15], ['小葱', 20], ['生抽', 15], ['料酒', 10]],
    steps: [
      step('prep', 4, '鸡腿肉切大块，与料酒、生抽和一半姜丝拌匀，铺在浅盘上。'),
      step('marinate', 8, '静置入味，切好剩余姜丝和葱段。', 480),
      step('parallel_cook', 16, '铺上葱姜，水开后大火蒸约 16 分钟，确认鸡肉全部熟透。', 960),
    ],
  },
  {
    id: 'steamed-egg', title: '葱香鸡蛋羹', cuisine: '家常菜', category: 'meat', complexity: 1, tags: ['清淡'],
    items: [['鸡蛋', 3], ['小葱', 10], ['生抽', 6], ['盐', 1]],
    steps: [
      step('prep', 3, '鸡蛋加盐打散，加入蛋液约一倍半的温水拌匀，撇去浮沫。'),
      step('parallel_cook', 12, '装入耐热浅碗加盖，水开后中小火蒸到蛋液全部凝固。出锅淋生抽，撒葱花。', 720),
    ],
  },
  {
    id: 'corn-chicken', title: '香菇玉米炖鸡', cuisine: '家常菜', category: 'mixed', complexity: 1, tags: ['清淡', '下饭'],
    items: [['鸡腿肉', 270], ['玉米', 160], ['香菇', 80], ['生姜', 12], ['盐', 3]],
    steps: [
      step('prep', 5, '鸡腿肉切块焯水，玉米切段，香菇洗净切半，姜切片。'),
      step('parallel_cook', 25, '鸡肉、玉米、香菇和姜片一起加水炖煮至鸡肉完全熟透，出锅前加盐。', 1500),
    ],
  },
  {
    id: 'mushroom-pork', title: '香菇里脊蒸盘', cuisine: '家常菜', category: 'mixed', complexity: 1, tags: ['清淡', '下饭'],
    items: [['猪里脊', 220], ['香菇', 140], ['生姜', 8], ['生抽', 12], ['玉米淀粉', 6]],
    steps: [
      step('prep', 5, '里脊切薄片，与姜丝、生抽和淀粉拌匀。香菇切片，铺在蒸盘底部。'),
      step('parallel_cook', 12, '肉片平铺在香菇上。水开后中火蒸到肉片完全熟透，拌匀盘中汤汁即可。', 720),
    ],
  },
  {
    id: 'soy-chicken-breast', title: '葱姜手撕鸡', cuisine: '家常菜', category: 'meat', complexity: 1, tags: ['清淡'],
    items: [['鸡胸肉', 300], ['小葱', 20], ['生姜', 12], ['生抽', 12], ['米醋', 7]],
    steps: [
      step('prep', 4, '鸡胸肉横切成两片，姜切片、葱分出葱白和葱绿。'),
      step('parallel_cook', 15, '水开下鸡胸、葱白和姜片，中火煮至鸡肉熟透。', 900),
      step('prep', 4, '捞出鸡肉稍晾后撕成条，拌入葱绿、生抽和米醋。'),
    ],
  },
  {
    id: 'cucumber-wood-ear', title: '黄瓜拌木耳', cuisine: '家常菜', category: 'veg', complexity: 1, tags: ['清淡', '酸甜'],
    items: [['黄瓜', 250], ['木耳', 12], ['大蒜', 10], ['生抽', 10], ['米醋', 10]],
    steps: [
      step('prep', 8, '木耳提前用清水泡发后洗净。黄瓜拍开切段，准备蒜末。'),
      step('active_fry', 5, '把木耳下沸水煮熟，捞出沥干，放凉后和黄瓜、蒜末、生抽、米醋拌匀。'),
    ],
  },
  {
    id: 'steamed-pumpkin', title: '清蒸南瓜', cuisine: '家常菜', category: 'veg', complexity: 1, tags: ['清淡', '咸甜'],
    items: [['南瓜', 400]],
    steps: [
      step('prep', 4, '南瓜洗净去籽，切成约 2 厘米厚的块。'),
      step('parallel_cook', 15, '水开后上锅蒸约 15 分钟，用筷子能轻松穿透即可。', 900),
    ],
  },
  {
    id: 'garlic-spinach', title: '清拌蒜香菠菜', cuisine: '家常菜', category: 'veg', complexity: 1, tags: ['清淡'],
    items: [['菠菜', 330], ['大蒜', 10], ['生抽', 10], ['米醋', 6]],
    steps: [
      step('prep', 5, '菠菜择好洗净，蒜切末，与生抽、米醋调匀。'),
      step('active_fry', 3, '菠菜沸水焯熟，捞出沥干，趁热拌入蒜汁。'),
    ],
  },
  {
    id: 'baby-cabbage', title: '菌菇蒸娃娃菜', cuisine: '家常菜', category: 'veg', complexity: 1, tags: ['清淡'],
    items: [['娃娃菜', 260], ['金针菇', 130], ['大蒜', 10], ['生抽', 12]],
    steps: [
      step('prep', 5, '娃娃菜洗净切条，金针菇去根洗净。码在盘里，撒蒜末，淋少许生抽。'),
      step('parallel_cook', 12, '蒸锅水开后放入蒸盘，蒸至娃娃菜变软、金针菇熟透。', 720),
    ],
  },
  {
    id: 'spicy-potato', title: '酸辣土豆丝', cuisine: '川湘菜', category: 'veg', complexity: 2, tags: ['微辣', '酸甜', '下饭'],
    items: [['土豆', 320], ['干辣椒', 3], ['大蒜', 10], ['陈醋', 12], ['盐', 2], ['食用油', 10]],
    steps: [
      step('prep', 6, '土豆切丝，用清水冲去表面淀粉并沥干。蒜切片，辣椒剪段。'),
      step('active_fry', 4, '热油爆香蒜和辣椒，下土豆丝快炒至熟，淋醋、加盐翻匀。'),
    ],
  },
  {
    id: 'smacked-cucumber', title: '蒜香拍黄瓜', cuisine: '家常菜', category: 'veg', complexity: 1, tags: ['清淡', '酸甜'],
    items: [['黄瓜', 350], ['大蒜', 15], ['生抽', 10], ['陈醋', 10]],
    steps: [
      step('prep', 4, '黄瓜洗净拍裂后切成段。蒜切末，和生抽、陈醋调匀。'),
      step('prep', 2, '淋上调汁，拌匀即可。'),
    ],
  },
  {
    id: 'blanched-broccoli', title: '清炒西兰花', cuisine: '家常菜', category: 'veg', complexity: 1, tags: ['清淡'],
    items: [['西兰花', 330], ['胡萝卜', 80], ['大蒜', 12], ['盐', 2], ['食用油', 8]],
    steps: [
      step('prep', 4, '西兰花切小朵洗净，胡萝卜切薄片，蒜切末。'),
      step('active_fry', 4, '热油炒香蒜末，下西兰花和胡萝卜翻炒，添少量水焖至熟，开盖加盐翻匀。'),
    ],
  },
  {
    id: 'sweet-sour-pork', title: '糖醋里脊', cuisine: '家常菜', category: 'meat', complexity: 4, tags: ['酸甜', '下饭'],
    items: [['猪里脊', 320], ['玉米淀粉', 50], ['鸡蛋', 1], ['米醋', 20], ['白糖', 20], ['生抽', 10], ['料酒', 10], ['食用油', 90]],
    steps: [
      step('prep', 7, '里脊切条，加料酒和少许生抽抓匀。鸡蛋打散拌入肉条，再分次裹匀淀粉。用米醋、糖、余下生抽和少量水调汁。'),
      step('marinate', 8, '裹浆后的肉条静置片刻入味。', 480),
      step('active_fry', 10, '用小口深锅分批炸肉条，待里脊完全熟透后捞出。锅内留少量底油，把糖醋汁煮浓，倒回肉条快速裹匀。'),
    ],
  },
  {
    id: 'pork-dumplings', title: '手工香菇猪肉饺子', cuisine: '北方菜', category: 'mixed', complexity: 5, tags: ['下饭'],
    items: [['面粉', 250], ['猪里脊', 240], ['香菇', 100], ['小葱', 20], ['生姜', 12], ['生抽', 15], ['食用油', 6], ['盐', 3]],
    steps: [
      step('prep', 8, '面粉加约一半重量的水揉成团。里脊和香菇切碎，葱姜切末，加入生抽、盐和油顺同一方向搅匀。'),
      step('marinate', 20, '盖住面团，静置松弛；肉馅盖好放入冰箱冷藏。', 1200),
      step('prep', 25, '面团搓成长条后切剂，擀成薄圆片，逐个加馅捏严。'),
      step('active_fry', 10, '沸水下饺子，用勺背轻推防粘。再次煮沸后转中火，煮到馅完全熟透再捞出。'),
    ],
  },
  {
    id: 'tomato-tofu-soup', title: '番茄豆腐汤', cuisine: '家常菜', category: 'soup', complexity: 1, tags: ['清淡', '酸甜'],
    items: [['番茄', 200], ['嫩豆腐', 180], ['小葱', 8], ['盐', 2], ['食用油', 6]],
    steps: [
      step('prep', 4, '番茄去蒂切块，豆腐切丁，小葱切花。'),
      step('active_fry', 3, '用少油炒番茄至软烂出汁。'),
      step('parallel_cook', 7, '添水煮开，加豆腐小火煮约 7 分钟。出锅前加盐和葱花。', 420),
    ],
  },
  {
    id: 'winter-melon-soup', title: '冬瓜香菇汤', cuisine: '粤菜', category: 'soup', complexity: 1, tags: ['清淡', '汤煲'],
    items: [['冬瓜', 260], ['香菇', 75], ['生姜', 8], ['盐', 2]],
    steps: [
      step('prep', 5, '冬瓜去皮切薄块，香菇洗净切片，姜切细丝。'),
      step('parallel_cook', 12, '将冬瓜、香菇和姜丝下锅煮至冬瓜透明柔软，出锅前加盐。', 720),
    ],
  },
  {
    id: 'corn-carrot-soup', title: '玉米胡萝卜素汤', cuisine: '家常菜', category: 'soup', complexity: 1, tags: ['清淡', '汤煲'],
    items: [['玉米粒', 140], ['胡萝卜', 120], ['香菇', 60], ['盐', 2]],
    steps: [
      step('prep', 5, '胡萝卜切小块，香菇切片，与玉米粒一起洗好备用。'),
      step('parallel_cook', 15, '水开下入蔬菜煮到胡萝卜变软，加少许盐调味。', 900),
    ],
  },
]

const classicWithPhotos = recipes.map(item => ({
  ...item,
  home: true,
  photo: item.photo || CLASSIC_PHOTO_MAP[item.id] || pickHzDishPhoto(
    item.title,
    item.category === 'soup' ? '汤羹' : item.category === 'veg' ? '蔬菜小菜' : '肉禽菜',
    (item.items || []).map(([name]) => name).join('、'),
    '',
    (item.tags || []).join('、')
  )
}))

// Two-serving dinners to round out the seed selection. Dish references:
// https://home.meishichina.com/recipe-338425.html and https://home.meishichina.com/recipe-502793.html
const household = [
  ['teriyaki', '照烧鸡腿', 'meat', 30, 2, ['咸甜'],
    [['鸡腿肉',320],['生抽',20],['料酒',10],['白糖',8],['生姜',5]],
    [['prep',4,'鸡腿肉摊平，厚处划开。生抽、料酒、糖加半碗水调匀。'],
     ['active_fry',7,'鸡皮朝下小火煎出油，翻面煎至两面金黄。'],
     ['parallel_cook',10,'倒入酱汁和姜片，加盖焖至最厚处熟透。揭盖收浓，切条淋汁。',600]]],
  ['pepper-strips', '青椒肉丝', 'mixed', 44, 2, ['快手'],
    [['猪里脊',200],['青椒',180],['生抽',15],['玉米淀粉',5],['大蒜',6],['食用油',15]],
    [['prep',6,'里脊切丝，用一半生抽、淀粉和一勺水抓匀。青椒去籽切丝，蒜切片。'],
     ['active_fry',4,'热锅加油，滑散肉丝，炒至变色盛出。'],
     ['active_fry',3,'蒜片炒香，加青椒炒至断生。肉丝回锅，淋余下生抽炒至熟透。']]],
  ['radish-ribs', '白萝卜炖牛肋条', 'meat', 75, 2, ['清淡'],
    [['牛肋条',350],['白萝卜',300],['生姜',10],['小葱',10],['盐',3]],
    [['prep',10,'牛肋条切块，冷水下锅焯出血沫，捞出冲净。白萝卜切滚刀块。'],
     ['parallel_cook',75,'牛肉和姜片加开水没过两指，烧开后小火炖至筷子能扎入。',4500],
     ['parallel_cook',20,'放萝卜炖至透明，牛肉软烂时加盐，出锅撒葱花。',1200]]],
  ['tomato-ribs', '番茄炖牛肋条', 'meat', 74, 2, ['酸甜'],
    [['牛肋条',350],['番茄',400],['洋葱',80],['生姜',8],['盐',3]],
    [['prep',8,'牛肋条切块焯水。洋葱切丁，番茄一半切丁一半切块。'],
     ['active_fry',5,'煸香带脂肪的牛肋条，加姜片、洋葱和番茄丁炒出浓汁。'],
     ['parallel_cook',90,'加热水盖过牛肉，小火炖至软烂。最后十分钟加入番茄块，加盐调味。',4800]]],
  ['scallion-tofu', '葱烧老豆腐', 'veg', 207, 1, ['家常'],
    [['老豆腐',350],['小葱',30],['生抽',15],['食用油',12]],
    [['prep',3,'老豆腐切一厘米厚片，吸干表面水分，葱白和葱绿分开切段。'],
     ['active_fry',6,'热锅下油，豆腐两面煎黄。拨到一侧，煸香葱白。'],
     ['parallel_cook',4,'淋生抽，加半碗水焖入味，最后放葱绿收汁。',240]]],
  ['blanched-lettuce', '白灼生菜', 'veg', 164, 1, ['清淡','快手'],
    [['生菜',300],['蒸鱼豉油',12],['小葱',8],['食用油',6]],
    [['prep',3,'掰开生菜，逐片冲洗。小葱切细丝，豉油加一勺温水稀释。'],
     ['active_fry',2,'水滚后滴几滴油，分批烫生菜至叶片变亮，立刻捞出沥水。'],
     ['active_fry',1,'沿盘边淋豉油，铺葱丝，烧热剩下的油浇在葱丝上。']]],
  ['greens-tofu', '青菜豆腐汤', 'soup', 294, 1, ['清淡'],
    [['上海青',150],['老豆腐',200],['盐',2],['生姜',4],['食用油',5]],
    [['prep',3,'青菜洗净分开菜梗和叶，豆腐切小块，姜切丝。'],
     ['parallel_cook',6,'用油煸香姜丝，加两碗水烧开，放入豆腐煮五分钟。',300],
     ['active_fry',2,'先下菜梗，一分钟后放菜叶，煮软加盐。']]],
  ['radish-saute', '清炒萝卜丝', 'veg', 0, 1, ['快手'],
    [['白萝卜',320],['小葱',10],['盐',2],['食用油',10]],
    [['prep',4,'白萝卜去皮切细丝，葱白切段，葱绿切末。'],
     ['active_fry',5,'热油爆香葱白，倒入萝卜丝大火翻炒至半透明，沿锅边淋一勺水，焖软后加盐和葱末。']]]
]

const homeRecipes = [...homeRows, ...household].map(
  ([id, title, category, photo, complexity, tags, items, steps]) => ({
    id, title, category, complexity, tags, items, steps: steps.map(args => step(...args)),
    home: true, cuisine: '家常菜', photo: photo ? PHOTO_DISH('hz' + String(photo).padStart(4, '0')) : ''
  })
)
const allRecipes = [...classicWithPhotos, ...homeRecipes]
const titles = new Set(allRecipes.map(r => r.title))

// Keep old search IDs and shopping-list estimates without presenting guesses as cooking steps.
function searchIdeas(rows, prefix) {
  return rows.map(([title, text, photo], i) => {
    const key = prefix + String(i + 1).padStart(prefix === 'hz' ? 4 : 3, '0')
    const names = text.split(/[、，,]/).filter(Boolean)
    const count = names.filter(n => !getIngredientInfo(n).scale).length
    return {
      title, id: prefix === 'hz' ? 'hz-' + key : key, photo: PHOTO_DISH(photo || key),
      dishType: '配料参考', steps: [], items: names.map(n => [n, defaultAmount(n, getIngredientInfo(n), '', count)])
    }
  }).filter(r => !titles.has(r.title))
}
const searchRecipes = [...allRecipes, ...searchIdeas(hzDishRows, 'hz'), ...searchIdeas(xhsDishRows, 'xhs')]
module.exports = { recipes: classicWithPhotos, hzRecipes: allRecipes, allRecipes, searchRecipes, ingredients, getIngredientInfo, pickHzDishPhoto }
