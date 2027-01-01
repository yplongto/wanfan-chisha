const B=Boolean
const SURVEY_PEOPLE_OPTIONS=['1人','2人','3–4人','5人+'],SURVEY_DIET_OPTIONS=['不限','均衡','偏荤','偏素','全素'],SURVEY_BUDGET_OPTIONS=['不限','20元内','20–40元','40元+'],TASTE_QUICK_CHIPS=['不辣','微辣','不吃香菜','不吃葱蒜','不吃海鲜','不吃内脏','不吃香菇','不吃胡萝卜'],MEAT_CHOICES=[{key:'any',value:-1,label:'不限'},{key:'balanced',value:50,label:'均衡'},{key:'meat',value:75,label:'偏荤'},{key:'veg',value:25,label:'偏素'},{key:'vegan',value:0,label:'全素'}],BUDGET_CHOICES=[{label:'不限',budget:0},{label:'20元内',budget:20},{label:'20–40元',budget:40},{label:'40元+',budget:0}],animalText=text=>String(text).replace(/鱼香(?=肉丝|茄子|鸡蛋|豆腐|鸡丝|藕片|杏鲍菇|汁|酱)|杏鲍菇|蟹味菇|海鲜菇|鸡腿菇|鸡毛菜|贝贝南瓜|牛油果|素鸡|素鸭|素肉|素鹅|鱼腥草|羊肚菌|椰奶|豆奶|燕麦奶|奶白菜|(?:植物|大豆|豌豆|小麦|面筋|谷物|胶原|高|低|粗|优质|动物)蛋白(?:质|粉)?|蛋白质|肉桂|贝果/g,' '),animal=re=>({source:re.source,flags:re.flags,test:text=>re.test(animalText(text))}),eggText=text=>animalText(text).replace(/(?:牛奶|牛乳|乳清|乳|奶|酪)蛋白(?:质|粉)?/g,' '),soy=/大豆|豆制品|黄豆|毛豆|豆腐|豆浆|豆奶|豆皮|腐竹|豆干|香干|千张|百叶|豆豉|纳豆|生抽|老抽|酱油|豉油|素鸡|素鸭|素肉|豆花|豆油|豆瓣酱|味噌|腐乳/,dairy=animal(/乳制品|奶制品|牛奶|牛乳|鲜奶|生牛乳|羊奶|酸奶|酸乳|奶|乳粉|奶粉|杀菌乳|灭菌乳|调制乳|发酵乳|炼乳|淡乳|乳脂|乳清|乳蛋白|酪蛋白|乳糖|乳酪|芝士|黄油|奶油|干酪|起司|milk|dairy|whey|casein|butter|cheese|cream|yogurt/i),shrimp=/鲜虾|大虾|虾|海米|开洋/,crab=animal(/螃蟹|蟹/),fish=animal(/三文鱼|柴鱼|木鱼花|鱼|[鳗鳝鳕鲈鲫鲷鲳鳊鳜鳙]|石斑|龙利|多宝|比目|罗非|凤尾|竹荚/),shell=animal(/扇贝|干贝|贝|瑶柱|[蛤蚝蛏鲍螺蚬蚌]|牡蛎|青口|花甲|贻贝|海虹|西施舌/),sea=[shrimp,crab,fish,shell,/鱿|海鲜|海参|海蜇|八爪|乌贼/].map(p=>p.source).join('|'),egg={source:'鸡蛋|鸭蛋|鹅蛋|鹌鹑蛋|蛋',clean:eggText,test:text=>/鸡蛋|鸭蛋|鹅蛋|鹌鹑蛋|蛋/.test(eggText(text))},chickenEggText=text=>eggText(text).replace(/皮蛋|咸鸭蛋|咸蛋|松花蛋|变蛋|鸭蛋|鹅蛋|鹌鹑蛋|鸽子?蛋/g,' '),chickenEgg={source:'鸡蛋|蛋液|蛋黄|蛋白|蛋清|炒蛋|煎蛋|蒸蛋|卤蛋|荷包蛋|滑蛋|蛋花|蛋汤|蛋羹|蛋饼|蛋卷|蛋炒饭|蛋',clean:chickenEggText,test:text=>/蛋/.test(chickenEggText(text))},veganForbidden=animal(new RegExp([sea,dairy.source,egg.source,/[牛猪羊鸡鸭鹅]肉|肉|牛|猪|羊|鸡|鸭|鹅|排骨|大排|骨头?汤|高汤|肝|血|杂|肠|火腿|培根|腊|毛肚|蜂蜜|里脊|内脏|琵琶腿/.source].join('|'))),compounds={虾蟹:['虾','蟹'],鱼虾:['鱼','虾'],牛羊:['牛肉','羊肉'],猪牛:['猪肉','牛肉'],葱姜蒜:['葱','姜','蒜'],葱蒜:['葱','蒜'],葱姜:['葱','姜'],姜蒜:['姜','蒜'],蛋奶:['蛋','奶']}
function splitAvoid(word){const key=String(word||'').trim().replace(/^不吃/,'').trim()
return Object.hasOwn(compounds,key)?compounds[key]:[key]}
function avoidPatternFor(word){if(word==='全素')return veganForbidden
if(AVOID_CATEGORY_PATTERNS[word])return AVOID_CATEGORY_PATTERNS[word]
const k=String(word||'').trim(),base=k.replace(/(?:蛋白(?:质|粉)?|制品|食品|类)$/,'')
if(base&&base!==k&&AVOID_CATEGORY_PATTERNS[base])return AVOID_CATEGORY_PATTERNS[base]
if(/^花生(?:米|仁|碎|酱|油|粉|粒|糊|酥|奶|蛋白(?:质|粉)?|制品|食品|类)$/.test(k))return AVOID_CATEGORY_PATTERNS.花生
if(/^(?:大|鲜|青|明|基围|白|南美|日本|中国|斑节|黑虎)?(?:对)?虾(?:仁|米|皮|滑|酱|油|干|蛋白(?:质|粉)?|制品|类)?$/.test(k))return shrimp
if(/^(?:黑|白)?芝麻(?:酱|油|糊|碎|制品)?$/.test(k))return/芝麻/
if(/^(?:腰果|核桃|杏仁|巴旦木|开心果|榛子|松子|夏威夷果|碧根果)(?:仁|碎|酱|粉|蛋白(?:质|粉)?|制品)$/.test(k))return new RegExp(k.replace(/(?:仁|碎|酱|粉|蛋白(?:质|粉)?|制品)$/,''))
if(/^(?:纯|鲜|生|酸|脱脂|低脂|全脂)?牛[奶乳](?:粉|油|酪|皮|制品|蛋白(?:质|粉)?)?$|^(?:酸奶|芝士|奶酪|黄油|乳糖|乳蛋白|奶蛋白|酪蛋白|乳清蛋白)(?:质|粉)?$/.test(k))return dairy
if(/^(?:鸡)?蛋(?:液|黄|清|白(?:粉)?|制品)$/.test(k))return chickenEgg
if(/^(?:黄|大)豆(?:蛋白(?:质|粉)?|浆|油|制品)$/.test(k))return soy
return null}
const tomato=/番茄|西红柿|洋柿子/,potato=/土豆|马铃薯|洋芋/,seafood=animal(new RegExp(sea+'|海带|紫菜')),beef=animal(/牛(?!奶|乳)/),lamb=animal(/羊(?!奶|乳)/),pork=/猪|五花肉|排骨|大排|里脊|肉末|肉馅|肉丝|瘦肉|培根|火腿|腊肠|红烧肉/,chicken=animal(/鸡(?!蛋)|琵琶腿/),duck=animal(/鸭(?!蛋)|老鸭|烤鸭/),AVOID_CATEGORY_PATTERNS={香菜:/香菜|芫荽/,葱蒜:/葱|蒜|韭/,葱姜蒜:/葱|姜|蒜/,海鲜:seafood,水产:seafood,水产海鲜:seafood,海产品:seafood,虾:shrimp,鲜虾:shrimp,虾仁:shrimp,蟹:crab,螃蟹:crab,鱼:fish,鱼肉:fish,贝:shell,贝类:shell,牛羊:animal(/牛|羊/),牛肉:beef,牛:beef,羊肉:lamb,羊:lamb,猪肉:pork,猪:pork,鸡肉:chicken,鸡:chicken,鸭肉:duck,鸭:duck,内脏:animal(/内脏|肝|肚|肠|腰花|心脏|[鸡鸭鹅猪牛羊][心腰肾]|肺|脑|杂|血|胗/),菌菇:/菇|菌|口蘑|木耳/,蘑菇:/菇|菌|口蘑/,坚果:/坚果|花生|腰果|核桃|杏仁|巴旦木|开心果|榛子|松子|夏威夷果|碧根果/,花生:/落花生|长生果|花生|peanut|groundnut|arachis/i,糖:/糖/,蛋:egg,蛋类:egg,鸡蛋:chickenEgg,牛奶:dairy,奶:dairy,牛乳:dairy,乳制品:dairy,奶制品:dairy,大豆:soy,黄豆:soy,豆制品:soy,大豆蛋白:soy,番茄:tomato,西红柿:tomato,土豆:potato,马铃薯:potato}
function normalizeMeatRatio(value){const num=Number(value)
if(num===-1||num===0||num===25||num===50||num===75)return num
if(num===100)return 75
return 50}
function meatLabelForRatio(value){const normalized=normalizeMeatRatio(value)
return MEAT_CHOICES.find(item=>item.value===normalized)?.label||'均衡'}
function meatRatioForLabel(label){return MEAT_CHOICES.find(item=>item.label===label)?.value??50}
function normalizeBudgetTier(tier,fallbackBudget){if(SURVEY_BUDGET_OPTIONS.includes(tier))return tier
const num=Number(fallbackBudget)
if(!Number.isFinite(num)||num<=0||num===65||num>=120)return'不限'
if(num<=25)return'20元内'
if(num<=45)return'20–40元'
return'40元+'}
function budgetValueForTier(tier){return BUDGET_CHOICES.find(item=>item.label===tier)?.budget??0}
const CU='[剂液粉水喷膏]',CU5='[剂液粉水喷]',CU3='[剂液粉]',TOXIC_CHEM_RE=new RegExp(`漂白[剂水粉液]?|次氯酸[钠钙]?|过氧化氢|双氧水|高锰酸钾|甲醛|福尔马林|戊二醛|硼砂|硼酸|花露水|风油精|清凉油|万金油|氯仿|苯酚|石炭酸|正己烷|白电油|来苏[尔水]?|滴露|威露士|松香水|天那水|洗甲水|卸甲水|染发[剂膏]|烫发[水药]|指甲油|鞋油|酒精|乙醇|甲醇|(?:乙|丙|丁|甲)二醇|工业用?(?:盐|碱|醋酸|酒精)|过氧乙酸|甲苯|二甲苯|碘伏|碘酒|碘酊|水银|汞|铅[粉白]|重金属|[红紫]药水|药[水膏片]|滴眼液|眼药水|胶囊|消炎药|感冒药|止痛药|退烧药|安眠药|处方药|外用药|西药|丙酮|香蕉水|松节油|汽油|柴油|煤油|机油|润滑油|刹车油|蓄电池液|防冻液|玻璃水|雨刮水|冷却液|电解液|齿轮油|液压油|打火机油|固体酒精|显影液|定影液|融雪剂|生石灰|水泥|腻子|消毒[剂水粉液]?|84消毒|洁厕|清洁${CU3}?|清洗${CU}|清除[剂液粉水]|去污${CU3}?|去渍霸|油污净|油烟净|威猛先生|疏通[剂液粉水]|油烟机清洗|马桶清洁|(?:油烟|油污|重油|水垢|茶垢|尿垢|铁锈|霉菌|霉斑|胶渍|污渍|灶具|抽油烟机|油烟机|厨房|卫生间|浴室|马桶|洁厕|玻璃|地板|瓷砖|不锈钢|皮具|衣物|洗衣机|空调|冰箱|管道|下水道|锅底|烤箱|地毯)(?:清洁|清洗|清除|疏通|除垢|去污|去油|去渍|除锈|除胶|除霉|漂白|净)${CU}?|洗涤${CU3}?|洗洁[精液]?|洗衣[液粉皂凝珠]|洗碗[液粉块凝珠]?|肥皂|香皂|洗发[水露乳膏精]|沐浴[露乳液油]|洗手液|护发素|牙膏|牙粉|漱口[水液]|洗面[奶乳]|洁面[乳膏露慕斯]|卸妆[水油乳膏]|防晒[霜乳喷]|护手霜|身体乳|面霜|乳液|精华液|爽肤水|化妆水|润肤[露乳霜]|粉底[液霜]|口红|唇膏|香水|发胶|发蜡|柔顺剂|通渠|管道疏通|管道通|烧碱|火碱|苛性[钠钾]|氢氧(?:化钠|化钾|化钙|化钡)|硫酸铜?|盐酸|硝酸|氢氟酸|草酸|氨水|亚硝酸钠|氯化钡|重铬酸|(?:除|去|清)(?:锈|胶|垢|霉|臭|味|油|渍|漆|蜡|霜|冰|静电|甲醛|异味)${CU}|除[锈胶垢霉]|脱漆[剂水]?|稀释[剂水]|固化剂|硬化剂|万能胶|玻璃胶|502胶|强力胶|防锈[剂油喷]|驱蚊[液水喷膏贴环]|电蚊香|蚊香|(?:杀|灭|除|驱|诱杀|毒杀)(?:[虫鼠蟑蚊蚁蝇螨草藻霉垢臭虱蜱蚤蚜蛆蜗蛞蝓蠹蛾蝶蜂]|菌${CU5})|(?:抑|抗)菌${CU5}|防(?:[虫蚊蟑鼠蚁蝇螨霉蛀虱蜱蚤][剂液粉水喷膏贴片包丸盒]?|潮剂|冻液|腐${CU3})|(?:蟑螂|蚊虫?|蚊子|苍蝇|蚂蚁|老鼠|耗子|鼠类?|害虫|飞虫|爬虫|跳蚤|臭虫|螨虫|白蚁|虱子?|蜱虫?|蚜虫?).{0,3}(?:杀|灭|除|驱|防|毒|诱|饵|药|剂|液|粉|水|喷|雾|贴|屋|香|膏|胶|片|丸|盒)|(?:诱|毒|胶|灭|杀|驱|防)饵剂?|气雾剂|驱避剂|(?:芳香|定型|防晒|保湿|补水|爽肤)喷雾|敌鼠(?:钠盐)?|溴鼠灵|灭害灵|甲拌磷|[杀灭]鼠[剂灵迷醚药]|鼠药|氯氰菊酯|菊酯|溴敌隆|敌敌畏|敌百虫|百草枯|草甘膦|敌草快|草铵膦|乐果|毒死蜱|吡虫啉|阿维菌素|氰化|砒霜|毒鼠强|农药|毒药|剧毒|化学[品剂]|油漆|涂料|胶水|粘合剂|电池|化肥|尿素|樟脑|卫生球|干燥剂|除湿[剂盒袋]?|空气清新|护肤|化妆品|面膜|药品`),hasToxicChem=s=>B(s&&TOXIC_CHEM_RE.test(String(s).replace(/[\s\u00ad\u034f\u061c\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f\ufeff]+/g,'')))
function parseTasteAvoidText(rawText=''){const text=String(rawText||'').trim().slice(0,600)
const allVeg=/全素|纯素|严格素食/.test(text),flavors=new Set(),avoidSet=new Set(),SEV='严重|重度|极度|轻微|高度|中度|轻度',PTL='[了的啊哦呢呀哈吧嘛啦哇哟耶]',NEG_AVOID=`(?:不过敏|(?:没有|无|不)(?:其他|别的|任何)?忌口|(?:无|没有)(?:其他|别的|任何)?过敏原|(?:不是|并非)[^，,。；;！？!\\n]{0,12}过敏原)`
let avoidSpicy=false
const applyFlavorToken=word=>{if(/^(?:不限|无|无忌口|都可以|随便)$/.test(word))return true
if(/^(?:辣|辣椒|辛辣|太辣|很辣|太辛辣|不辣|免辣|忌辣|不要辣|不吃辣|不能吃辣)$/.test(word)){avoidSpicy=true;return true}
if(/^(?:微辣|少辣|轻微辣|一点辣)$/.test(word)){flavors.add('微辣');return true}
if(/^(?:嗜辣|重辣|爱吃辣|特辣|麻辣|香辣|中辣|爆辣)$/.test(word)){flavors.add('微辣');flavors.add('下饭');return true}
if(/^(?:清淡|少油|少盐|不油腻|清淡口)$/.test(word)){flavors.add('清淡');return true}
if(/^(?:酸甜|甜口|酸甜口)$/.test(word)){flavors.add('酸甜');return true}
if(/^(?:下饭|重口|浓油赤酱|咸鲜)$/.test(word)){flavors.add('下饭');return true}
return false}
const clauses=text.replace(/[（(]([^（）()]*)[）)]/g,(_,body)=>{const foods=body.split(/[、,，；;\s]+/).filter(w=>w&&!new RegExp(`^(?:${SEV}|需送医|会休克|过敏史?)$`).test(w))
return foods.length?'、'+foods.join('、').replace(/^(?:包括|例如|尤其是?|如)[:：]?/,'')+'、':''}).replace(/[（()）]|(?:我是|我要|只吃|改成|要求|想吃)?(?:全素|纯素|严格素食)者?/g,'、').replace(new RegExp(`(?:${SEV.replace('轻微','轻微(?!辣)')})的?(?=[^，,。；;]*过敏)`,'g'),'').replace(new RegExp(`(不过敏|过敏(?!原)(?:反应|史|症状)?)(${PTL}*)(?:[、\\s/／]+|(?=[^\\s、，,。；;！？\\n:：了的啊哦呢呀哈吧嘛啦哇哟耶反应史原症状体质]))`,'g'),'$1$2，').replace(new RegExp(`(忌口|过敏原(?:之一|的一种)?)(${PTL}*)(?:[、\\s/／]+|(?=而|但是|不过(?!敏)|却|只是|对))`,'g'),'$1$2，').replace(new RegExp(`[、\\s/／]+(?=[^、，,。；;！？\\n]{0,12}${NEG_AVOID})`,'g'),'，').split(/(?:但是|不过(?!敏)|只是|并且|而且|同时|且|但|而|却|[,，。；;!！?？\r\n]+)/).filter(B)
const FAM='我们家|我们|我家|我的|我|家里有人|家里的人|家里人?|家中有人|家中的人|家中人?|家人|全家人?|大家|有人|宝宝|孩子|小孩|小朋友|儿子|女儿|老公|老婆|对象|伴侣|爱人|配偶|丈夫|妻子|先生|太太|爸妈|父母|爸爸|妈妈|爷爷|奶奶|外公|外婆|老人|长辈|孕妇|室友|朋友|他|她',MOD='可能|容易|会|有时(?:候)?|偶尔|偶有|肯定|一定|必定|往往|常常|经常',DEG='有点儿?|有些|一点点?|一点儿|些许|少许|很|挺|蛮|太|超|十分|相当|非常|特别|比较|极度|高度|稍微?|略微?',DLS='(?:对[^，,。；;！？!、\\n]{1,10}(?:来说|而言|来讲))?',subjectPrefixRe=new RegExp(`^(?:(?:${FAM})(?:的)?)+`),actionPrefixRe=/^(?:(?:全都|全部|都|均|全|也|平时|一直|只要|每次|凡是)*(?:过敏原(?:(?:全都|全部|都|均|全|也|主要|常见|分别|基本|大多)?(?:就是|都是|也是|才是|是|为|有|包括|包含|含))?[:：]?|忌口[:：]?|是|属于|患有|确诊|查出|有|对(?!虾$)|一?(?:[吃喝]|食用|摄入|饮入|饮用|接触)(?:完了?|到了?|了|过)?(?:一?点点?儿?|少许|少量|些许|一[小大]?[口块颗粒片滴勺把])?|一?[碰沾]到?|不能碰|不爱吃|不喜欢吃|不喜欢|不要放|不要加|不要吃|不要|别吃|别放|别加|别要|别用|别(?=辣|太|很)|不能吃|不吃|不放|不加|忌吃|忌口|忌|避开|少吃|少放|免放|去(?!皮|骨)|免(?!洗)|讨厌))+|^对(?!虾$)/,rawTokens=[],negTokRe=new RegExp(NEG_AVOID),endRe1=new RegExp(`(?:${DLS}(?:全都|全部|都|均|全|也|就|才)*(?:就是|都是|也是|才是|是|属于|算)[^，,。；;！？!\\n]{0,16}?)?过敏原(?:之一|的一种)?(?:${PTL}|[~！!])*$`),endRe2=new RegExp(`(?:${DLS}(?:以后|之后再?|过后|后|的时候|之时|时)?(?:全都|全部|都|均|全|也|就|总|也一样|一样|同样)*(?:(?:(?:${FAM})?(?:一?[吃喝饮碰沾闻食](?:完了?|到了?|过后?|以后|之后|了|过)*(?:以后|之后|过后|后|的时候|时)?(?:${FAM})?(?:就|就会|${MOD})?)+)|(?:${FAM})(?:就|就会|${MOD}))?(?:(?:${MOD})?(?:让|使|令|叫|导致|引起|引发|诱发)(?:(?:${FAM}|人)){0,2})?(?:皮肤|全身|身上|脸上|嘴唇|喉咙|眼睛|肠胃|呼吸道)?(?:${MOD}|${DEG})*(?:产生|出现|发生|引起|引发|导致|诱发|存在|伴随|有)?(?:${DEG}|${MOD})*(?:${SEV}|略微|明显|强烈|致命|急性)*的?(?:皮肤|全身|身上|脸上|嘴唇|喉咙|眼睛|肠胃|呼吸道)?过敏(?:原|反应|症状|体质|症|史)?|不能碰|不能吃|不爱吃|不喜欢|别吃|别放|别加|免放|忌口?|避开|讨厌|不行|不要|不吃|不放|不加|等|之类的|之类|类|${PTL}|[~！!])+$`),humanSubjRe=new RegExp(`^(?:${FAM}|[、\\s和与及跟的])+$`),prawnPreRe=/(?:白|南美白|南美|日本|中国|东方|明|斑节|黑虎|草|青|红|大|小|海|河|基围|野生|鲜|活|冻|冰鲜)$/
let seenAllergy=false
for(const clause of clauses){if(/(?:不是|并非)[^，,。；;！？!\n]{0,16}过敏原/.test(clause))continue
let prefer=false,preferFlavor=false,parallel=[],group=-1
const ellipClause=seenAllergy&&!/(?:不过敏|没过敏|没有|想吃|爱吃|喜欢)/.test(clause)&&/(?:也是|也一样|一样|也算|同样|同理|也不行|也不能吃|也不能碰|也不吃|也忌口)[了的啊哦呢呀吧嘛]*$/.test(clause)
?clause.replace(/(?:也是|也一样|一样|也算|同样|同理|也不行|也不能吃|也不能碰|也不吃|也忌口)[了的啊哦呢呀吧嘛]*$/,'过敏'):clause
const normClause=ellipClause.replace(/\s*[:：]\s*/g,'：').replace(endRe1,m=>m.includes('过敏原')?'过敏原':m).replace(/^([^对]*?)对(.+(?:过敏|不耐|不能吃|不能碰|忌口).*)$/, (m,pre,rest)=>!pre||/[不没非]$/.test(pre)||/(?:来说|而言|来讲)/.test(rest)||(rest.startsWith('虾')&&!humanSubjRe.test(pre)&&(/[、\s和与及跟或/]|以及|还有|或者|或是/.test(pre)||prawnPreRe.test(pre)))?m:'对'+rest)
if(/过敏|忌口|不能吃|不能碰|不吃|不放|不加|避开/.test(normClause)&&!negTokRe.test(normClause))seenAllergy=true
for(const word of normClause.split(/以及|还有|或者|或是|[、\s/／和与及或跟]+/).filter(B)){const token=word.replace(/^(?:请|麻烦|帮忙|帮我)+/,'').replace(subjectPrefixRe,'')
if(/^对(?!虾$)/.test(token))group=rawTokens.length
if(negTokRe.test(token)){if(group>=0)rawTokens.length=group;group=-1;continue}
const restrictSuffix=/(?:过敏|不能吃|不能碰|不吃|不爱吃|不喜欢|不放|不要|不加|免放|别吃|别放|别加|忌口?|避开|讨厌|不行)/.test(token)||new RegExp(`^(?:不辣|免辣|忌辣|不要辣|不吃辣|不能吃辣|别辣|别太辣|不要太辣)${PTL}*$`).test(token)
if(actionPrefixRe.test(token)||/过敏/.test(token)||restrictSuffix){if(prefer&&(/过敏/.test(token)||(preferFlavor&&restrictSuffix))&&!actionPrefixRe.test(token))rawTokens.push(...parallel)
prefer=preferFlavor=false}
if(/^(?:喜欢|爱吃|想吃|偏爱)/.test(token)&&!/过敏/.test(token)&&!restrictSuffix){prefer=true;parallel=[]
preferFlavor=applyFlavorToken(token)||applyFlavorToken(token.replace(/^(?:喜欢|爱吃|想吃|偏爱)(?:吃|喝)?/,''))}else if(prefer){if(!/^(?:辣|辣椒|辛辣|太辣|很辣|太辛辣|不辣|免辣|忌辣|不要辣|不吃辣|不能吃辣|不限|无|无忌口|都可以|随便)$/.test(token)&&applyFlavorToken(token)){}else parallel.push(token)}
if(/过敏|不吃|不能吃|不能碰|忌|不放|不要|不加|免放|不行/.test(token))group=-1
if(!prefer)rawTokens.push(token)}}
for(const token of rawTokens){if(applyFlavorToken(token))continue
let part=token.replace(subjectPrefixRe,'').replace(actionPrefixRe,'').replace(subjectPrefixRe,'').replace(actionPrefixRe,'').replace(endRe1,'').replace(endRe2,'').replace(/(?:也一样|一样|同样|也是|以后|之后|过后|的时候|之时|全都|全部|都|均|全|也|是|属于)+$/,'').replace(/^[:：]+|[:：]+$/g,'').trim()
if(/[吃喝饮碰沾食摄接]/.test(token)&&/[后时]$/.test(part)&&part.length>1)part=part.slice(0,-1)
if(!part||applyFlavorToken(part))continue
splitAvoid(part).forEach(word=>avoidSet.add(word))}
return{tasteAvoidText:text,avoidSpicy,allVeg,flavors:[...flavors],avoidKeywords:[...avoidSet],excludeSeafood:avoidSet.has('海鲜')||avoidSet.has('水产')||avoidSet.has('水产海鲜')||avoidSet.has('海产品')}}
function legacyTasteTextFromPlan(planOptions={}){if(typeof planOptions.tasteAvoidText==='string')return planOptions.tasteAvoidText.trim()
const parts=[]
if(planOptions.taste&&planOptions.taste!=='不限')parts.push(planOptions.taste)
else if(planOptions.avoidSpicy)parts.push('不辣')
else if(Array.isArray(planOptions.flavors)&&planOptions.flavors.length)parts.push(...planOptions.flavors)
if(Array.isArray(planOptions.avoidIngredients)&&planOptions.avoidIngredients.length){parts.push(...planOptions.avoidIngredients.filter(item=>item&&item!=='无忌口'))}else if(planOptions.excludeSeafood){parts.push('不吃海鲜')}
return[...new Set(parts)].join('，')}
function appendChipToTasteText(currentText,chip){const cleanChip=String(chip||'').trim()
if(!cleanChip)return String(currentText||'').trim()
const current=String(currentText||'').trim()
const parts=current?current.split(/[,，、；;\n]+/).map(s=>s.trim()).filter(B):[]
if(parts.includes(cleanChip)){return parts.filter(item=>item!==cleanChip).join('，')}
return[...parts,cleanChip].join('，')}
function peopleLabelFromServings(servings){const num=Number(servings)
if(num===1)return'1人'
if(num===2)return'2人'
if(num===3||num===4)return'3–4人'
if(num>=5)return'5人+'
return''}
function buildSurveyDerived(state){const people=state.surveyPeople||''
const diet=state.surveyDiet||'均衡',budget=state.surveyBudget||'',tasteText=String(state.surveyTasteText||'').trim(),selectedCount=[people,diet,budget,tasteText].filter(B).length
return{surveyTasteSummary:tasteText,surveySelectedCount:selectedCount,surveyConfirmSummary:{people:people||'不限',diet:diet||'均衡',budget:budget||'不限',taste:tasteText||'不限'}}}
function surveyFromLocal(local={}){const saved=local.surveyPrefs||{}
const opts=local.planOptions||{},tasteText=typeof saved.tasteText==='string'
?saved.tasteText
:legacyTasteTextFromPlan(opts)
const base={surveyPeople:saved.people||(opts.servings!=null?peopleLabelFromServings(opts.servings):''),surveyDiet:saved.diet||(opts.meatRatio!=null?meatLabelForRatio(opts.meatRatio):'均衡'),surveyBudget:saved.budget||(opts.budgetTier?normalizeBudgetTier(opts.budgetTier,opts.budget):''),surveyTasteText:tasteText}
return{...base,...buildSurveyDerived(base),surveyConfirmOpen:false}}
function mapSurveyToPlanOptions(state,currentPlanOptions={}){const budgetTier=state.surveyBudget||'不限'
return{...currentPlanOptions,...parseTasteAvoidText(state.surveyTasteText),servings:({'1人':1,'3–4人':4,'5人+':6})[state.surveyPeople]||2,meatRatio:meatRatioForLabel(state.surveyDiet),budgetTier,budget:budgetValueForTier(budgetTier),maxComp:5}}
function syncSurveyPrefsFromPlan(planOptions={},existingPrefs={}){const nextBudget=normalizeBudgetTier(planOptions.budgetTier,planOptions.budget)
const nextDiet=meatLabelForRatio(planOptions.meatRatio),nextPeople=peopleLabelFromServings(planOptions.servings),nextTasteText=legacyTasteTextFromPlan(planOptions)
return{people:nextPeople||existingPrefs.people||'',diet:nextDiet,budget:nextBudget,tasteText:nextTasteText}}
const top=()=>wx.pageScrollTo({scrollTop:0,duration:0}),onboardingData={surveyPeopleOptions:SURVEY_PEOPLE_OPTIONS,surveyDietOptions:SURVEY_DIET_OPTIONS,surveyBudgetOptions:SURVEY_BUDGET_OPTIONS,tasteQuickChips:TASTE_QUICK_CHIPS,surveyPeople:'',surveyDiet:'均衡',surveyBudget:'',surveyTasteText:'',surveyTasteSummary:'',surveySelectedCount:1,surveyConfirmOpen:false,surveyConfirmSummary:{people:'不限',diet:'均衡',budget:'不限',taste:'不限'}}
const onboardingControls={openWelcomePage(){this.cancelDishSwipe()
this.setData({tab:'welcome',swipeOpen:'',menuSheet:false,surveyConfirmOpen:false})
top()},startFromWelcome(){this.surveyReturnTab='welcome'
this.setData({tab:'survey',...surveyFromLocal(this.local)})
top()},openSurveyFromSettings(){this.surveyReturnTab='settings'
this.setData({tab:'survey',swipeOpen:'',menuSheet:false,...surveyFromLocal(this.local)})
top()},leaveSurveyPage(){if(this.data.surveyConfirmOpen){return this.closeSurveyConfirm()}
const target=this.surveyReturnTab==='settings'?'settings':'welcome'
this.setData({tab:target,...(target==='settings'?{settingsPanel:'main',settingsTitle:'设置',settingsField:''}:{})})
top()},pickSurveyOption(event){const{field,value}=event.currentTarget.dataset
const map={people:'surveyPeople',diet:'surveyDiet',budget:'surveyBudget'},key=map[field]
if(!key)return
const nextVal=key==='surveyDiet'
?value
:(this.data[key]===value?'':value)
const nextState={...this.data,[key]:nextVal}
this.setData({[key]:nextVal,...buildSurveyDerived(nextState)})},editSurveyTasteText(event){const surveyTasteText=event.detail.value
const nextState={...this.data,surveyTasteText}
this.setData({surveyTasteText,...buildSurveyDerived(nextState)})},appendSurveyTasteChip(event){const chip=event.currentTarget.dataset.chip
const surveyTasteText=appendChipToTasteText(this.data.surveyTasteText,chip),nextState={...this.data,surveyTasteText}
this.setData({surveyTasteText,...buildSurveyDerived(nextState)})},resetSurvey(){const blank={surveyPeople:'',surveyDiet:'均衡',surveyBudget:'',surveyTasteText:''}
this.setData({...blank,...buildSurveyDerived(blank)})},submitSurvey(){const nextState=this.data
this.setData({...buildSurveyDerived(nextState),surveyConfirmOpen:true})},closeSurveyConfirm(){this.setData({surveyConfirmOpen:false})},finishOnboardingSurvey(){const surveyPrefs={people:this.data.surveyPeople,diet:this.data.surveyDiet||'均衡',budget:this.data.surveyBudget,tasteText:String(this.data.surveyTasteText||'').trim()}
const mappedOptions=mapSurveyToPlanOptions(this.data,this.data.planOptions),{isDishAllowedByOptions}=require('./meal-planner'),dayMenus={...this.local.dayMenus}
for(const date in dayMenus){dayMenus[date]=dayMenus[date].filter(d=>!d.sample||isDishAllowedByOptions(d,mappedOptions))}
if(!this.saveLocal({onboarded:true,surveyPrefs,planOptions:mappedOptions,dayMenus}))return false
this.applyDishes?.(this.activeMenuDishes())
this.refreshPlan(mappedOptions,false,surveyPrefs,{saved:true})
const fromSettings=this.surveyReturnTab==='settings'
this.setData({surveyConfirmOpen:false,tab:fromSettings?'settings':'menu',...(fromSettings?{settingsPanel:'main',settingsTitle:'设置',settingsField:''}:{})})
top()
wx.showToast({title:'已记住你的饮食偏好',icon:'none'})
return true},skipOnboardingSurvey(){if(!this.saveLocal({onboarded:true}))return false
const fromSettings=this.surveyReturnTab==='settings'
this.setData({surveyConfirmOpen:false,tab:fromSettings?'settings':'menu',...(fromSettings?{settingsPanel:'main',settingsTitle:'设置',settingsField:''}:{})})
top()
return true}}
module.exports={SURVEY_PEOPLE_OPTIONS,SURVEY_DIET_OPTIONS,SURVEY_BUDGET_OPTIONS,TASTE_QUICK_CHIPS,MEAT_CHOICES,BUDGET_CHOICES,AVOID_CATEGORY_PATTERNS,TOXIC_CHEM_RE,hasToxicChem,animalText,veganForbidden,splitAvoid,avoidPatternFor,mapSurveyToPlanOptions,normalizeMeatRatio,meatLabelForRatio,meatRatioForLabel,normalizeBudgetTier,budgetValueForTier,parseTasteAvoidText,legacyTasteTextFromPlan,appendChipToTasteText,syncSurveyPrefsFromPlan,onboardingData,onboardingControls,surveyFromLocal}
