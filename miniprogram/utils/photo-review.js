function subject(path,options){if(!path||typeof wx==='undefined'||!wx.createOffscreenCanvas)return Promise.resolve(null)
if((options?.dish||options?.fridge)&&(!options.quickOnly||options.fastPantry)&&wx.loadSubpackage){try{wx.loadSubpackage({name:'dishmodel',fail(){}})}catch(_){}
try{wx.loadSubpackage({name:'dishvocab',fail(){}})}catch(_){}}
return new Promise(resolve=>{let done=false
const finish=value=>{done=true;clearTimeout(timer);resolve(value)}
const timer=setTimeout(()=>finish(null),5000)
try{require('../vision/scene.js',async scene=>{if(done)return
if(options?.cancelled?.())return finish(null)
try{finish(await scene.read(path,options))}catch(_){finish(null)}},()=>finish(null))}catch(_){finish(null)}})}
const K_S='主食',K_F='水果',K_H='生活用品',K_D='蛋奶豆品',K_V='蔬菜菌菇',K_M='肉禽',K_W='水产',K_C='调味品',K_N='饮品零食',T_S='按份或按袋记录，方便下次备餐。',T_F='可按个数记录，切开或已熟的单独备注。',T_H='与食品分开记录，核对包装用途。',T_D='核对包装日期和储存条件，开封时间可以记在备注里。',T_V='按剩余数量记录，已切好的可以在备注中标明。',T_M='按一顿的用量分装，备注里写上份数。',T_W='记下是鲜品还是冻品，做饭时更容易安排解冻。',T_C='看一眼开封后的储存说明，可以在备注里记下开封日期。',T_N='区分单份规格和整包净含量。',grp=(k,t,ws)=>ws.split(' ').map(w=>[w,[k,t]]),exactKinds=new Map([['肉桂',[K_C,T_C]],...grp(K_S,T_S,'贝果 牛角包 可颂 法棍 吐司 手抓饼 魔芋面 方便面 宽粉 米线'),...grp(K_F,T_F,'哈密瓜 西瓜 甜瓜 木瓜 圣女果'),...grp(K_H,T_H,'矿泉水瓶 砧板 油壶 喷油壶 喷雾瓶 消毒液 酒精喷雾 吸管杯 随行杯 鼠标 键盘'),['花甲',[K_W,T_W]],['肥牛',[K_M,T_M]],...grp(K_D,T_D,'豆干 冻豆腐 皮蛋 鹌鹑蛋 卤蛋 咸鸭蛋'),['核桃',[K_N,T_N]]])
const kinds=[
[/贝贝南瓜|蟹味菇|海鲜菇|鸡腿菇|鸡枞菌|茶树菇|牛肝菌|羊肚菌|猴头菇|杏鲍菇|鹿茸菇|鱼腥草|鸡毛菜|牛心包菜|牛蒡|羊栖菜|羊角[椒豆]|牛角椒|上海青|韭黄|茭白|油菜|奶油南瓜|面条菜|花椒芽|香椿芽|豌豆苗/,K_V,T_V],[/杯子蛋糕|纸杯蛋糕|芝士蛋糕|奶油蛋糕|蛋挞|甜甜圈|华夫饼|松饼|泡芙|布丁|薯片|饼干|巧克力|蛋糕|冰淇淋|坚果/,K_N,T_N],[/面包|吐司|贝果|牛角包|可颂|法棍|三明治|锅盔|肉桂卷|肉桂包|烧卖|春卷|葱油饼|煎饼|花卷|油条|菜饼|手抓饼|方便面|魔芋面|饺|包子|馒头|面条|大米|汤圆|年糕|燕麦|粉丝|宽粉|米线|意面/,K_S,T_S],[/杯子|水杯|保温杯|吸管杯|马克杯|玻璃杯|茶杯|酒杯|咖啡杯|奶瓶|瓶罐|水壶|保温壶|茶壶|咖啡壶|电热壶|纸巾|湿巾|抽纸|保鲜膜|锡纸|烘焙纸|洗洁|洗衣|洗发|洗手液|沐浴露|护肤品|面膜|药品|牙膏|手套|垃圾袋|密封袋|保鲜盒|餐盒|抹布|洗碗海绵|调料罐|筷|勺|盘子|^锅$|菜板|砧板|厨房纸|碗|电饭煲|空气炸锅|咖啡机|榨汁机|秤|炒锅|炖锅|平底锅|锅铲|菜刀|微波炉|冰箱|烤面包机|托盘|垃圾桶|毛巾|枕头|肥皂|吹风机|台灯|电风扇|吸尘器|花盆|花瓶|背包|雨伞|笔|尺子|橡皮擦|键盘|鼠标|手机|遥控器|玩具熊|太阳镜|时钟|钱包|运动鞋|自行车/,K_H,T_H],[/蒸鱼豉油|鱼露|辣椒油|辣椒面|辣椒粉|胡椒粉|花椒|菜籽油|玉米油|葵花籽油|花生油|橄榄油|香油|沙茶酱|茶油|红酸汤|孜然粉|五香粉|八角|鸡精|淀粉|酱|醋|蚝油|生抽|老抽|调味|底料|食用油|料酒|蜂蜜|炼乳|咖喱块|腐乳|榨菜|盐|白糖|冰糖|红糖/,K_C,T_C],[/素[鸡鸭鹅牛猪羊鱼虾蟹]肉?|素(?:火腿|香肠|腊肠|培根|排骨|肉)|香干|百叶|千张|豆腐皮/,K_D,T_D],[/羊角蜜|果肉|椰肉|(?:榴莲|芒果|柚子|橘子|橙子|桃|杏|荔枝|龙眼|桂圆|红枣|枣|核桃|栗子|板栗|山楂|仙人掌)肉|山楂|鸭梨/,K_F,T_F],[/鱼|虾|蟹|蛤|花甲|扇贝|干贝|海贝|生蚝|蚝|鱿/,K_W,T_W],[/肉|琵琶腿|鸡胸|排骨|牛腩|牛肋条|肥牛|里脊|牛排|鸡腿|鸡翅|鸡爪|猪蹄|香肠|火腿|培根|午餐肉|鸭血|毛肚|贡丸/,K_M,T_M],[/牛奶|鲜牛奶|酸奶|奶酪|鸡蛋|鸭蛋|皮蛋|鹌鹑蛋|卤蛋|咸鸭蛋|豆腐|豆干|千张|腐竹|豆浆|芝士|奶油|黄油/,K_D,T_D],[/苹果|香蕉|橙|橘子|西柚|柠檬|青柠|草莓|葡萄|青提|芒果|蓝莓|桃|李子|梨|西瓜|哈密瓜|甜瓜|木瓜|火龙果|菠萝|猕猴桃|樱桃|车厘子|柚|石榴|牛油果|百香果|无花果|山竹|榴莲|杨梅|金桔|柿子|红枣|枸杞/,K_F,T_F],[/菜|瓜|茄|豆芽|蒜|葱|芹|姜|椒|玉米|菇|菌|木耳|银耳|藕|笋|西兰花|豆角|四季豆|豌豆|荷兰豆|毛豆|萝卜|土豆|薯|山药|芋头|海带|紫菜|秋葵|茼蒿|芥蓝|魔芋/,K_V,T_V],[/茶饮料|茶叶|酸梅汤|椰青|柠檬茶|乌龙茶|奶茶|可乐|雪碧|饮料|咖啡|果汁|矿泉水|桶装水|气泡水|苏打水|燕麦奶|椰奶|啤酒/,K_N,T_N]
]
const householdEnding=/[壶杯盒锅碗盘袋膜纸机煲秤刷架桶]$/,foodEnding=/(?:肉盒|蛋盒|韭菜盒|鸡架|鸭架|米纸|糯米纸|鸡煲|牛腩煲|茄子煲|豆腐煲|^火锅|^干锅)$/,beveragePattern=/(?:^|[\u3400-\u9fff])(?:饮料|饮品|果汁|苏打水?|气泡水|矿泉水|桶装水|椰青|酸梅汤|柠檬茶|乌龙茶|绿茶|红茶|奶茶|冰茶|果茶|花茶|凉茶|茶饮|可乐|雪碧|啤酒|咖啡|美式|拿铁|豆浆|豆奶|牛奶|牛乳|燕麦奶|椰奶|椰汁)$/
function describe(name){name=String(name||'').trim()
const exact=exactKinds.get(name)
if(exact)return{kind:exact[0],tip:exact[1]}
if(householdEnding.test(name)&&!foodEnding.test(name)){return{kind:K_H,tip:T_H}}
const[,kind,tip]=kinds.find(([re])=>re.test(name))||[null,'待分类','请确认名称和数量，包装上的净含量不一定是剩余量。']
return{kind,tip}}
function category(name,hint){name=String(name||'').trim()
const{kind}=describe(name)
if(kind===K_H||hint===K_H)return K_H
if(hint==='饮品'||beveragePattern.test(name))return'饮品'
return kind==='待分类'?'食材':kind}
module.exports={subject,describe,category}
