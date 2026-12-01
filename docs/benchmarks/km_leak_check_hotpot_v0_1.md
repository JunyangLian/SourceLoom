# 跨 split 文本重叠审计

- train shingle 池：2797439（40 字窗）

| split | 重叠行 | verifier | aligner | 主要来源 |
| --- | ---: | ---: | ---: | --- |
| development | 0 | 0 | 0 |  |
| frozen_test | 0 | 0 | 0 |  |
| out_of_domain_test | 0 | 0 | 0 |  |

## 明细

### development

- 无重叠

### frozen_test

- 无重叠

### out_of_domain_test

- 无重叠

## 说明

- doc/family 不同但文本相同，属于跨来源泄漏；指标需要在剔除后复核；
- 40 字窗只捕捉较长连续重叠，短句改写不会被发现；
- 本检查只读本地数据。
