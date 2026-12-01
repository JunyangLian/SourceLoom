# Aligner 规则标签 LLM 抽检

- 模型：`deepseek-v4-1-flash-261017`（火山方舟 Ark，OpenAI 兼容接口）
- 抽样：90 条；未返回 0 条；总体一致率 0.8
- 标注状态：`llm_verified`，**不是人工 Gold**；不改变生产门禁。
- 输入只含 query + claim，不发送规则标签。

## 分类一致率

| 规则标签 | 抽样 | 一致 | 一致率 |
| --- | ---: | ---: | ---: |
| direct_support | 20 | 19 | 0.95 |
| partial_support | 30 | 20 | 0.6667 |
| related_only | 20 | 13 | 0.65 |
| constraint_mismatch | 20 | 20 | 1.0 |

## 混淆（规则 → LLM）

| 规则 → LLM | 数量 |
| --- | ---: |
| constraint_mismatch->constraint_mismatch | 20 |
| direct_support->direct_support | 19 |
| direct_support->related_only | 1 |
| partial_support->constraint_mismatch | 1 |
| partial_support->direct_support | 8 |
| partial_support->partial_support | 20 |
| partial_support->related_only | 1 |
| related_only->constraint_mismatch | 2 |
| related_only->direct_support | 1 |
| related_only->partial_support | 4 |
| related_only->related_only | 13 |

## 规则 partial 被判为其他类的样例

| id | LLM | 查询 | 候选句 |
| --- | --- | --- | --- |
| cmrc2018_train_1903_partial | direct_support | 1948年汤姆·麦克·阿波斯托在加州大学柏克莱分校取得数学博士学位后，在哪些大学 | 之后，分别任教于加州大学柏克莱分校、麻省理工学院及加州理工学院。 |
| cmrc2018_train_1974_partial | direct_support | 2008年夏季奥林匹克运动会赞助商为何在获得相关赞助商权力后表现平平，只有少数业 | 但是由于自身的相关经验不足和其它的非奥运赞助商企业的激烈竞争，这些赞助商在获得相关赞助商权力后表现平平，只有少数业绩满意 |
| squad_v2_train_0389_partial | direct_support | How many races were people asked to mark | ew responsibilities to enforce civil rights laws." Among the |
| cmrc2018_train_1342_partial | constraint_mismatch | 20009年区可儿获得哪两项冠军？ | 在香港动漫电玩节2009的动漫Cosplay大赛2009以扮演Final Fantasy VIIDirge of Cer |
| cmrc2018_train_1998_partial | direct_support | 马永贞(1972年电影)这部电影上映后取得了什么样的成就？ | 而自此片起不但掀起黑帮片热潮，更开创了上海滩争霸的戏路，后以此为题材之影视作品更层出不穷。 |
| cmrc2018_train_1305_partial | direct_support | 《开心大发现2010》中的大发现一般是什么发现？ | 为香港观众提供的大发现，会播放观众4:3片段，多为生活大发现。 |
| cmrc2018_train_1005_partial | direct_support | 无线电视剧集收视列表 (2000年代)不列出什么剧集的收视？ | 本列表只会列出无线电视于黄金时段首播的自制剧集之收视，外购剧集、重播剧集、于非黄金时段首播的海外首发剧集及香港电台剧集均 |
| cmrc2018_train_1908_partial | direct_support | 2008年夏季奥林匹克运动会女子53公斤级举重比赛的金牌得主是谁？ | 最终泰国选手巴帕娃迪·乍伦拉达纳达拉恭总成绩以221公斤夺得该个项目金牌，为泰国代表团在北京奥运取得首面金牌，并且是泰国 |
| cmrc2018_development_0179_partial | related_only | 在2005年12月23日，香港特别行政区政府把大环道的海逸豪园和和黄公园一带路段 | 到了1980年代后期，为兴建行车天桥由佛光街至当时新开辟的红磡道，大环道因此在民裕街荣业大厦一带的佛光街天桥分拆，大环道 |
| cmrc2018_train_0627_partial | direct_support | 1918年教育法提出的建议有什么意义？ | 这些建议标志进步主义教育思想胜过了传统教育思想，更多为政策制定者和教师们所喜爱。 |

## 说明

- LLM 复核用于发现规则标签噪声，不能证明标签正确；最终仍需人工 Gold；
- partial_support 的一致率若明显偏低，应先修标签，再谈模型能力；
- 只读本地数据，不上传用户私人文件。
