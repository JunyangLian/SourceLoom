# 跨 split 文本重叠审计

- train shingle 池：1717291（40 字窗）

| split | 重叠行 | verifier | aligner | 主要来源 |
| --- | ---: | ---: | ---: | --- |
| development | 14 | 4 | 10 | cmrc2018×5, squad_v2×5, multi_nli×2, zhwiki_deepseek×2 |
| frozen_test | 0 | 0 | 0 |  |

## 明细

### development

- `multi_nli_development_000175` verifier/multi_nli contradicted，共享 shingle 1
- `multi_nli_development_000487` verifier/multi_nli contradicted，共享 shingle 19
- `zhwiki_270_p26_710` verifier/wikipedia supported，共享 shingle 31
- `zhwiki_270_p26_711` verifier/wikipedia contradicted，共享 shingle 31
- `cmrc2018_development_0039_direct` aligner/cmrc2018 direct_support，共享 shingle 46
- `cmrc2018_development_0188_direct` aligner/cmrc2018 direct_support，共享 shingle 22
- `cmrc2018_development_0218_direct` aligner/cmrc2018 direct_support，共享 shingle 22
- `cmrc2018_development_0218_related` aligner/cmrc2018 related_only，共享 shingle 22
- `cmrc2018_development_0461_direct` aligner/cmrc2018 direct_support，共享 shingle 22
- `squad_v2_development_0117_direct` aligner/squad_v2 direct_support，共享 shingle 1
- `squad_v2_development_0117_related` aligner/squad_v2 related_only，共享 shingle 1
- `squad_v2_development_0145_direct` aligner/squad_v2 direct_support，共享 shingle 9
- `squad_v2_development_0145_related` aligner/squad_v2 related_only，共享 shingle 9
- `squad_v2_development_0231_unanswerable` aligner/squad_v2 related_only，共享 shingle 12

### frozen_test

- 无重叠

## 说明

- doc/family 不同但文本相同，属于跨来源泄漏；指标需要在剔除后复核；
- 40 字窗只捕捉较长连续重叠，短句改写不会被发现；
- 本检查只读本地数据。
