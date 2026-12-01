# M8 封存结果独立复验

验收日期：2026-11-15（客户端日期，Asia/Shanghai）。
Synthetic Fusion Research Only — Not Real Market Evidence。

本次由未参与 M8 实现及正式实验的新审查代理独立读取封存结果。主代理提供分支名
`codex/m8-feature-fusion`；本代理未调用 Git，版本证据来自实际字节 SHA-256。
仅新增本文及独占诊断脚本 `.tools/m8-independent-results-review.py`，未改源码、测试或历史报告。
实际设置为 `gpt-6.1-sol` / `medium`，速度未验证。

## 结论及实测证据

十场景全部通过独立记录级数学核对：40 折、1910 条完整预测记录、9550 个配对预测值；
每折及合并 validation/test 共 60 个指标块，五组各自 MAE/RMSE 及所有 delta 共
1920 个数值比较。最大绝对差为
`1.439092195330535721017329299230627593426059352099469374469E-35`，
小于冻结容差 `1E-30`。没有失败项。

实际执行一次，完整终态输出已取得，退出码 **0**；工具直接完成，无挂起 session_id。

```powershell
& .\.venv\Scripts\python.exe .tools/m8-independent-results-review.py
```

脚本只用 Python 标准库，未导入 quantpilot 或第三方包。误差先将记录中的有限 Decimal 文本
转为 Fraction，精确累加绝对误差及平方误差；除以样本数后用 90 位 Decimal 除法及开方。
delta 从独立重算指标相减，验证汇总先拼接全部验证预测再计算，未平均折 RMSE。
60 块包括 40 折、10 个合并验证与 10 个测试摘要；测试摘要与测试折分别核对。

| 场景 | validation 行数 | test 行数 | test fusion−price MAE | test fusion−price RMSE |
|---|---:|---:|---:|---:|
| noise | 117 | 59 | +0.0000021247915422764280610169491525424 | +0.0000036390447838977638109715924589725 |
| informative | 117 | 59 | −0.004215921734893184049999999999999942 | −0.004328506690172857026253991765461028 |
| delayed | 117 | 59 | 0 | 0 |
| revision | 117 | 59 | −0.004215921734893184049999999999999942 | −0.004328506690172857026253991765461028 |
| withdrawal | 117 | 59 | 0 | 0 |
| conflict | 117 | 59 | 0 | 0 |
| multi | 217 | 109 | −0.004262638132603166338073394495412802 | −0.004205323415312641856410764664600426 |
| sparse | 117 | 59 | −0.000018759512810156480610169491525424 | −0.000032284261195048456878092322142896 |
| bait | 117 | 59 | 0 | 0 |
| regime | 117 | 59 | +0.003986156320673745650237288135593220 | +0.003896631362909938378645316951162261 |

负值表示误差下降。以上展示完整覆盖而不挑选好看的场景；计算使用完整精度，表格不是验算输入。
noise 最终测试融合略差于 price；regime 最终测试融合明显更差，不支持融合必优结论。
regime 合并验证 MAE delta 为负但 RMSE delta 为正，不能只展示 MAE 掩盖不利结果。
delayed/bait/withdrawal/conflict 的融合与 price 相同，也不构成额外信息收益。
revision 在决策前收到的反向 token 与目标具有稳定可学习关系；17:00 更正版晚于 16:00 决策。
该场景良好分数本身不能认定为晚修订泄漏，亦不能代替对 received_at 路径的时间审查。

## 完整性与切分核对

- 十场景名称、顺序与协议完全一致；summary 声明 complete，目录没有 failure.json。
- 逐 JSON 对象检查重复键；每行恰含 zero、mean、price、information、fusion 五组，actual 及预测均有限，zero 为零。
- 每折 key 按 `(feature_date, symbol)` 排序且唯一，各评价折无重复 key。
  独立按冻结日期/多证券缺席规则枚举预期评价 key，完整列表和数量均吻合。
- 单证券训练数量依次 179/219/259/299，评价数量 39/39/39/59；
  multi 训练数量 333/407/481/556，评价数量 72/72/73/109。
  multi 第二证券跳过 slot%7==6，标签按该证券下一个实际观测计算，不按 pooled 行移位。
- 40 折的记录字段均满足 `max_training_label_available_at < fit_cutoff`；
  评价标签结束不越本折末日，h1 可得日期等于标签末日，决策时钟为本日 16:00 UTC+08:00。
  完整预测不含训练逐行标签，因而这里验证的是训练最大可得日声明及独立预期数量，
  不是从原始训练记录逐行重建该最大值。
- 每场景角色顺序均为三折 validation 再一折 final-test，且
  `test_evaluations_in_protocol == 1`；各场景配置等于封存 protocol 配置。
  这些是记录及可信代码路径的声明一致性，不证明进程历史中绝无其他手工访问 test。
- summary 中每场景 artifact SHA 与完整文件字节一致；dataset_hash、run_id、两组汇总、
  diagnostics、每折除预测/模型全文外的全部字段与完整文件逐项相等，模型摘要字段也逐项相等。
  独立规范 JSON 重算 run_id 与全部完整研究记录内容一致，未仅依赖摘要 hash。
- summary 内嵌 protocol 及 protocol 文件 SHA 一致；protocol 所有 73 个绑定文件字节 SHA
  与现状一致，其中全部 71 个 `src/**/*.py` 路径精确覆盖，无新增遗漏或删除源码。
  另两个为正式脚本与 M8_EXPERIMENT_SPEC。协议时间记录为
  `2026-11-14T13:16:33.492337+00:00`；静态脚本写入顺序为先 protocol 后场景结果。
  本次没有见证封存现场，文件时间及 hash 不证明历史先后不可伪造。

## 实际文件身份

| 文件 | SHA-256 |
|---|---|
| .tools/m8-frozen-experiments/protocol.json | fea11dc9fb0fa8423793aebde6d4808fa75867fd71f05426559eee07296aee51 |
| .tools/m8-frozen-experiments/summary.json | 71e10c6ebf680afa0c79643830b24a03c5ffd5929f35304b3b86231422a8d827 |
| .tools/m8-independent-results-review.py | fef96dda6abd3869590e0c32835c76a65c62825ad449c01990d7d53ab82cbfc6 |

实际终态计数原文：

```text
PASS scenarios=10 folds=40 rows=1910 prediction_values=9550 metric_blocks=60 numeric_checks=1920 max_abs_difference=1.439092195330535721017329299230627593426059352099469374469E-35 tolerance=1E-30 source_files=71 protocol_bound_files=73 checks=98886
```

## 历史与未验证事项

已读 AGENTS、M8_EXPERIMENT_SPEC 和 M8_INDEPENDENT_REVIEW。原代理单次三文件 pytest
因 stdout 包装遗漏 session_id，最终输出和退出码丢失，仍为未验证；不得把本次数学复验
当作补做该 pytest。原 M7 审查额度中断事实同样保留。本次未运行任何 pytest、正式生成器、
模型训练、冻结模型重预测、网络请求或发行门禁，未安装依赖、修改 Git 或重跑正式实验。

未独立验证训练实际执行顺序、原生模型训练来源、软件版本真实性、资源/耗时测量、
训练逐行预处理和事件证据重建；完整文件中的模型元数据不是来源认证。
本次对已经暴露的 test 只读重算，不是新的独立最终测试；没有据此调参或修改生成过程。
没有统计显著性、真实行情、真实预测能力、真实文本接入、外部历史可得性或授权结论。
