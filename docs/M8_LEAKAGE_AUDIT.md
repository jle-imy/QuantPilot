# M8 时间泄漏与审计边界

2026-11-14。Synthetic Fusion Research Only — Not Real Market Evidence。
本文件区分主代理分析/修复、实际测试与独立审查。独立原文见M8_INDEPENDENT_REVIEW；
M7前置审查见M7_M8_TIME_REVIEW、M7_M8_ADAPTER_REVIEW，历史额度中断不删除。

## 可信执行路径

| 边界 | 实现与具体验证 |
|---|---|
| 完整历史价格特征 | M5 build_dataset逐证券完整calculate_many后生成标签；M7先audit_dataset，M8再次按来源重建。旧七列数值和白名单保持。test_three_groups_share_samples_labels_boundaries_and_original_prices及原M5dataset/audit覆盖。 |
| received_at | 直接复用M7 information_as_of；FusionSample对实际VisibleEvent再次检查接收时间、映射available_at、转载known_at<=16:00决策。来源published_at不作接收替代。 |
| 修订/撤回 | 不重新实现时间系统；M7前置92项独立通过包含边界/未来版本/撤回。M8固定revision用15:00旧版，17:00更正版不能回填16:00。 |
| 同样本/多证券 | 一次M5 build_fold产生共同key/标签/排除原因；A/B/C只选择列，不选择不同的行。日期并集切分，标签按本证券下一观测，不按混合行位移。 |
| 严格训练时点 | 原TrainingBatch及FusionTrainingBatch均要求label_available_at<fit_cutoff，等于也拒绝；评价label_end不跨末日，因而验证标签不进入最终测试期。 |
| 预处理 | 每折每组新fit；均值仅来自训练vectors。独立手算(2,None,6)均值4，标签(1,3,5)均值3；全缺失列0+all_missing+逐行missing位，合法零不是None。 |
| schema | price/information/fusion分别7/7/14原值，编码后14/14/28列；精确列序/类型/mask/版本/hash。错误schema、同维度错误列序和其他fold填补对象均拒绝。 |
| 训练身份 | training_hash绑定选定原值/mask/标签/时点及相关可见事件/来源；不绑定全snapshot_hash。未来事件、无关证券过去文本、未用来源和评价行改变不改变原训练身份。 |
| 未来转载 | test_future_repost_relation_cannot_rewrite_training_identity将known_at移至后期，三组训练hash与原始证据不变。 |
| 最终测试 | spy覆盖验证evaluate先于final fit，final仅一次；runner不含调参、valid_sets或early stopping路径。正式脚本参数在读取test前封存。 |
| 结果语义 | audit_ablation从原来源重建共同折/预处理，再重预测冻结模型、重新汇总指标；篡改预测、实际标签、遗漏行、训练hash及指标，即使重算run_id也拒绝。 |
| 生成方向 | 独立随机latent signal先生成，下一观测价格才受它影响；正文人工token来自signal，不从目标未来收益反算。未读取M6盈亏优化参数。 |

## 刻意泄漏反例

test_future_bait_and_forged_feature_values_are_rejected使用bait场景：
第一观察日16:00决策时，15:00声称发布的文本实际在次日17:00收到。
下一观察日的as-of可以看到它，第一观察日不能看到。把下一行的VisibleEvent直接塞入第一行，
FusionSample抛future information；把第一行未定义net_score伪造为1而保留合法时刻，
audit_fusion_dataset重建后拒绝reconstruction不一致。这覆盖时间伪造与仅数值偷渡两条路径。
原M7/M6另有账本算术成立但提前使用文本的反例；不把其独立账本通过等同于信息因果通过。

## 本轮实际缺陷与处理

1. M7原许可检查范围过宽，未用pending来源会阻断整个研究矩阵。独立审查实际探针确认，
   主代理先失败再最小修复为实际使用来源。实际来源pending/denied继续拒绝；不叫时间泄漏漏洞。
2. M7的完整快照身份会包括无关可见文本。保留旧身份作为日志追溯，M8建立真正按mode/相关证据
   的训练身份；不粗暴删除来源追溯，也不改变原M5七列白名单。
3. 主代理发现M8去重祖先已计入证据但没查训练许可，两个先失败测试证明窗口外无映射祖先也可绕过。
   FusionSample补查所有实际sources后最小3项通过，独立代理补读代码；最终执行证据来自主代理门禁。
4. CLI审计hook误将CPython本机版本查询判为副作用。精确放行本机ver和nul，不放行任意命令、
   网络或文件写入；actual CPU入口与失败路径测试保留，不删除/跳过失败断言。

## 能力与证据限制

- 审计器检查输入/时间/预处理/预测/指标一致性，不能认证native booster究竟由哪些标签训练。
  若任意Python调用者协同替换模型文本、元数据、记录，可以伪造内部一致性；无外部模型导入API。
  不把hash当签名、不声称可信执行认证。可信runner实际训练通过本地CPU测试证明。
- 来源接收时间只在自编合成日志中已知；不证明现实新闻历史可得性、授权或来源真实性。
- 人工token、40/360等少量观测的覆盖范围有限。十场景共享生成基础和种子，不是十个独立市场试验；
  不做显著性检验，不把同horizon或同价格路径比较当独立证据。
- 正式记录审计重预测已冻结模型；这不是第二个未触碰test，也不重新选择参数。手动再次调用API
  无法阻止人为反复查看test，实验纪律必须保留记录。
- Sol完成M8静态复核，未发现可信runner具体时间泄漏；其三文件pytest最终输出取证丢失，
  独立执行结果未验证。独立读取主代理172项日志不等于独立执行通过。完整门禁结果见M8_TEST_LOG。
- 另一Sol在M7最小修复复验时usage limit，未重试/购买/绕过。模型/推理/速度未知项不推测。

主代理最终1128项回归通过，正式十场景和发行步骤完成；实际结果见M8_REPORT及validation摘要。
新增独立封存结果数学复验另见M8_RESULTS_REVIEW；它不代替native训练来源认证或独立pytest执行。
