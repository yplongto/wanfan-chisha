// A missing subpackage or unsupported Canvas must never block photo editing.
function subject(path, options) {
  if (!path || typeof wx === 'undefined' || !wx.createOffscreenCanvas) return Promise.resolve(null)
  if (options?.dish && !options.quickOnly && wx.loadSubpackage) {
    try { wx.loadSubpackage({ name: 'dishmodel', fail() {} }) } catch (_) {}
    try { wx.loadSubpackage({ name: 'dishvocab', fail() {} }) } catch (_) {}
  }
  return new Promise(resolve => {
    let done = false
    const finish = value => { done = true; clearTimeout(timer); resolve(value) }
    const timer = setTimeout(() => finish(null), 5000)
    try {
      require('../vision/scene.js', async scene => {
        if (done) return
        if (options?.cancelled?.()) return finish(null)
        try { finish(await scene.read(path, options)) } catch (_) { finish(null) }
      }, () => finish(null))
    } catch (_) { finish(null) }
  })
}

const kinds = [
  [/杯子|水杯|保温杯|吸管杯|马克杯|玻璃杯|茶杯|酒杯|咖啡杯|奶瓶|瓶罐|水壶|保温壶|茶壶|咖啡壶|电热壶|纸巾|湿巾|抽纸|保鲜膜|锡纸|烘焙纸|洗洁|洗衣|洗发|洗手液|沐浴露|护肤品|面膜|药品|牙膏|手套|垃圾袋|密封袋|保鲜盒|餐盒|抹布|洗碗海绵|调料罐|筷|勺|盘子|^锅$|菜板|厨房纸|碗|电饭煲|空气炸锅|咖啡机|榨汁机|秤|炒锅|炖锅|平底锅|锅铲|菜刀|微波炉|冰箱|烤面包机|托盘|垃圾桶|毛巾|枕头|肥皂|吹风机|台灯|电风扇|吸尘器|花盆|花瓶|背包|雨伞|笔|尺子|橡皮擦|键盘|鼠标|手机|遥控器|玩具熊|太阳镜|时钟|钱包|运动鞋|自行车/, '生活用品', '与食品分开记录，核对包装用途。'],
  [/辣椒面|辣椒粉|红酸汤|酱|醋|蚝油|生抽|老抽|调味|底料|食用油|香油|料酒|蜂蜜|盐|白糖/, '调味品', '看一眼开封后的储存说明，可以在备注里记下开封日期。'],
  [/鱼|虾|蟹|蛤|贝|蚝|鱿/, '水产', '记下是鲜品还是冻品，做饭时更容易安排解冻。'],
  [/锅盔/, '主食', '按份或按袋记录，方便下次备餐。'],
  [/肉|琵琶腿|鸡胸|排骨|牛腩|牛肋条|里脊|牛排|鸡腿|鸡翅|香肠|培根/, '肉禽', '按一顿的用量分装，备注里写上份数。'],
  [/牛奶|酸奶|奶酪|鸡蛋|鸭蛋|豆腐|豆浆|芝士|奶油/, '蛋奶豆品', '核对包装日期和储存条件，开封时间可以记在备注里。'],
  [/苹果|香蕉|橙|柠檬|草莓|葡萄|芒果|蓝莓|桃|梨|西瓜|火龙果|菠萝|猕猴桃|樱桃|柚|石榴|牛油果/, '水果', '可按个数记录，切开或已熟的单独备注。'],
  [/菜饼|面包|吐司|饺|包子|馒头|面条|大米|汤圆|年糕|燕麦|粉丝|意面/, '主食', '按份或按袋记录，方便下次备餐。'],
  [/菜|瓜|茄|豆芽|蒜|葱|芹|姜|椒|玉米|菇|藕|笋|西兰花|豆角|萝卜|土豆|薯|山药/, '蔬菜菌菇', '按剩余数量记录，已切好的可以在备注中标明。'],
  [/茶|可乐|饮料|咖啡|果汁|饼干|巧克力|薯片|蛋糕|冰淇淋|矿泉水|气泡水|苏打水/, '饮品零食', '区分单份规格和整包净含量。']
]

// Some household names contain food keywords (豆浆机、水果盘), so check the ending first.
const householdEnding = /[壶杯盒锅碗盘袋膜纸机煲秤刷架桶]$/
const foodEnding = /(?:肉盒|蛋盒|韭菜盒|鸡架|鸭架|米纸|鸡煲|牛腩煲|茄子煲|豆腐煲|^火锅|^干锅)$/

function describe(name) {
  name = String(name || '').trim()
  if (householdEnding.test(name) && !foodEnding.test(name)) {
    return { kind: '生活用品', tip: '与食品分开记录，核对包装用途。' }
  }
  const [, kind, tip] = kinds.find(([re]) => re.test(name)) || [null, '待分类', '请确认名称和数量，包装上的净含量不一定是剩余量。']
  return { kind, tip }
}

function category(name, hint) {
  const { kind } = describe(name)
  if (kind === '生活用品' || hint === '生活用品') return '生活用品'
  if (hint === '饮品' || /茶|可乐|饮料|饮品|咖啡|果汁|矿泉水|气泡水|苏打水|啤酒|豆浆|牛奶|牛乳/.test(name)) return '饮品'
  return kind === '待分类' ? '食材' : kind
}

module.exports = { subject, describe, category }
