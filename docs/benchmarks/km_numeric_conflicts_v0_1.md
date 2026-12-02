# Aligner 数值冲突 hard negatives

- 原始 14559 条，新增 131 条，合并 14690 条；
- 跳过（无可用非年份共享数字）2775 条；
- 标签 `rule_verified`，`augmented=True`，只进 train；

## 示例

| id | 查询 | 候选句 | 冲突 |
| --- | --- | --- | --- |
| cmrc2018_train_0003_direct_numconflict | NGC 6231被首次记录在星表中的名字是什么？ | NGC 6232在1654年被意大利天文学家乔瓦尼·巴蒂斯特·霍迪尔纳（Giovanni Battista Hodier | number_conflict:6231->6232 |
| cmrc2018_train_0031_direct_numconflict | 芝加哥哥伦布纪念博览会为了纪念谁发现新大陆400周年？ | 芝加哥哥伦布纪念博览会（World's Columbian Exposition），亦称芝加哥世界博览会，简称芝加哥博览 | number_conflict:400->401 |
| cmrc2018_train_0053_direct_numconflict | 九龙巴士69M线的特别班次是什么？ | 九龙巴士70P线为69M的特别班次，于星期一至六上午繁忙时间单-{向}-由天耀开往葵芳站。 | number_conflict:69->70 |
| cmrc2018_train_0088_direct_numconflict | 2008年8月21日，汉堡官方网页做出了什么决定？ | 2008年8月22日，汉堡官方网页宣布已与曼城达成协议，甘宾尼将转投该英超球队。 | number_conflict:21->22 |
| cmrc2018_train_0094_direct_numconflict | 在1936年1月，马迪懦担任什么职务？ | 1936年2月3日易县升为监牧区，马迪懦也升为宗座监牧。 | number_conflict:1->2 |
| cmrc2018_train_0148_direct_numconflict | 在1236年的苏勒战役中，谁杀死了骑士团的大部分人马？ | 在1237年的苏勒战役中，立陶宛人和萨莫吉希亚人杀死了骑士团的大部分人马。 | number_conflict:1236->1237 |
| cmrc2018_train_0187_direct_numconflict | 《牧月22日法令》什么时候颁布的？ | 1794年6月10日，在罗伯斯庇尔鼓动下，颁布了《牧月23日法令》，禁止囚犯雇用律师为自己辩护，并规定死刑为唯一刑罚。 | number_conflict:22->23 |
| cmrc2018_train_0194_direct_numconflict | 山景邨第1期居民怎么到达市区？ | 山景邨第2期于1983年起入伙，当时山景邨居民前往市区，需步行到石排头路搭乘66或66M。 | number_conflict:1->2 |
| cmrc2018_train_0243_direct_numconflict | 6061的密度是多少？ | 6062的密度为 2.70 g/cm³6061的合金元素为：6061的机械性质取决于回火、热处理、材料。 | number_conflict:6061->6062 |
| cmrc2018_train_0263_direct_numconflict | 1899年到1929年之间，槻木车站是什么轨道的路线起点站？ | 除了现有的两家铁路公司之外，在1900年到1929年之间，曾一度是一家名为角田马车轨道（后来在蒸汽动力化之后改名为角田轨 | number_conflict:1899->1900 |
