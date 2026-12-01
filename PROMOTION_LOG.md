# Promotion log (golden_v1.1)

## 1.1.0 Haiku vs champion 1.0.0 Haiku
```
PROMOTE
exit=0
```
## 1.2.0 Haiku vs champion 1.1.0 Haiku
```
PROMOTE
exit=0
```
## 1.3.0 Haiku vs champion 1.2.0 Haiku
```
PROMOTE
exit=0
```
## Model switch - 1.2.0 Sonnet vs champion 1.2.0 Haiku
```
BLOCK
 - cost per run +1485% > allowed +50%
exit=1
```
## 1.3.0 Sonnet vs 1.2.0 Sonnet
```
PROMOTE
exit=0
```
## Rollback - 1.0.0 Haiku vs champion 1.3.0 Haiku
```
BLOCK
 - schema_compliance 0.850 < floor 0.9
 - contract_compliance 0.250 < floor 0.9
 - schema_compliance regressed 0.150 vs champion supply_ranking-1.3.0-claude-haiku-5-5-golden_v1.1-eacad3
 - contract_compliance regressed 0.750 vs champion supply_ranking-1.3.0-claude-haiku-5-5-golden_v1.1-eacad3
 - task_accuracy regressed 0.867 vs champion supply_ranking-1.3.0-claude-haiku-5-5-golden_v1.1-eacad3
exit=1
```
