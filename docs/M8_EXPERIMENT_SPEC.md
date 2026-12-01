# M8 配对融合研究契约 v1

2026-11-14在任何M8最终测试评价前冻结。Synthetic Fusion Research Only — Not Real Market Evidence。
核心标准库；只在显式LightGBM训练/预测时加载现有锁定ML依赖，不增加依赖。

## 三组与模型输入

quantpilot.fusion独立适配，不修改M5 FeatureSpec白名单及学习器。
ModelFeatureSchema注册三种且只接受规范完整顺序：price、information、fusion，版本fusion-schema-v1。
price为原ma5_ratio/ema12_ratio/macd_dif_ratio/macd_signal_ratio/macd_hist_ratio/rsi14/return1。
information为M7实际EVENT_COLUMNS：information_active_count、information_net_score、
information_unknown_count、information_pending_count、information_withdrawn_count、
information_conflict_count、information_ambiguous_count。fusion按price后information，共14列。
原值Decimal|None；defined_mask必须精确等于value is not None，零不是缺失。
schema固定名称/类型/顺序、train-mean-with-mask-v1、finite-float-v1、synthetic-received-1600-v1及hash。
每折仅训练列均值填补；全缺失列填0且记录all_missing。模型边界另附每列missing指示量，
编码维度2*d，使填补后的0不冒充观察零；所有组采用相同规则。拒绝维度、schema、mask错配及非有限/上下溢。

## 共同样本与证据

原M5全七列完整历史build_dataset→M7 build_information_dataset→fusion dataset，复用M7 as-of系统。
所有模式保留相同样本key、标签、日期；不因为事件缺失删行。记录无事件、unknown、pending、withdrawn、
ambiguous、conflict等M7计数，net_score无值保持None。逐样本保留decision_at和实际已知VisibleEvent版本、
接收时间、映射available_at及转载known_at证据；只把选定数字及mask送模型，不送正文或未来标签。
决策时钟为合成UTC+08:00 16:00，价格日线在该合成收盘后可用，不宣称真实分钟级行情。
build_fusion_fold复用M5 build_fold共同剔除规则：价格全缺失warmup、标签缺失、标签跨界。
三组共用同一训练/评价key，不各自筛样本；标签严格label_available_at<fit_cutoff，评价label_end<=末日。
fusion审计从原M5/M7输入重建，不能仅相信传入数值、时间或hash。
训练hash按mode选定原值/mask、标签、cutoff/schema、实际相关已知事件及来源元信息，不包含全日志/
全快照hash、未用未来来源、评价或测试行；price训练身份不绑定未使用的信息列。
dataset_hash保留完整研究输入身份；hash不证明外部真实性或授权。

## 固定实验、资源与最终测试

正式十场景：noise、informative、delayed、revision、withdrawal、conflict、multi、sparse、bait、regime。
固定seed20261114；每证券360观察、horizon=1，除multi为两证券外其余单证券。
日期每两自然日，multi第二证券每第7个时槽缺席，第一证券完整，统一日期并集切分。
固定180训练日期+3个40日期验证+60日期最终test，所有场景参数同构；不根据结果修改生成器。
价格因果生成：独立预生成潜在符号z[t]∈{-1,+1}，close[t+1]/close[t]-1=loading*z[t]+epsilon[t+1]；
epsilon为独立固定伪随机离散[-10,10]/10000；loading=.005，noise为0。
信息在t对应15:00提供z[t]的人工token，不从未来价格/标签反算情绪；不称真实新闻预测。
delayed/bait在下一自然日17:00才收到（当日16:00不可用），bait明确为迟到诱饵。
revision为15:00先收到反向token，17:00收到更正版；withdrawal为15:00收到、15:30撤回；
conflict为同topic两个来源正负冲突；sparse仅每第10观察有事件，slot%30为0时有token、
为10时正文pending(None)、为20时unknown文本；regime从第240观察起loading反号。
窗口24小时，修订不刷新首接收；multi使用本证券实际观测进程，不按pooled行位移标签。
所有常量在首次正式最终测试前冻结，不选择最佳场景，不强迫fusion好于price。

模型复用M5 ModelConfig/参数映射：原生LightGBM4.7.0，CPU1线程、40轮、seed20261114、
lr.05、15叶、深度4、min_leaf8、max_bin63、deterministic/force_col_wise，其余参数保持现有映射。
每折重新fit，三组同参数；共享零/训练标签均值基线。无搜索、无early stopping/valid_sets。
先运行全部验证折，再一次final-test；最终测试不可参与任何选择。正式实验每场景封存一次。
单元/发行验证使用独立小型验收样本，不冒充从未查看的正式test；重放记录是复现，不是新独立test。
若代码缺陷导致重算已查看的正式test，报告必须保留触碰事实与原因，不改参数或生成机制美化分数。

## 指标与运行记录

每折/汇总MAE、RMSE都从相同key的完整预测记录重算，不能平均折RMSE。
保存五组（zero、mean、price、information、fusion）预测、样本数、缺失/覆盖、模型schema/hash、
training_hash、预处理、参数/软件身份及每折时间；比较delta_vs_zero/mean及fusion_minus_price，负为误差下降。
汇总validation与final-test分开；不宣称统计显著，h1也不认证独立同分布。
perf_counter训练耗时及Windows进程内存快照另作诊断，不纳入确定性run_id；记录工作集、
私有提交及进程生命周期峰值，不能把累计峰值称为单场景峰值。正式运行前放弃全程tracemalloc，
避免O(N²)来源审计的逐分配跟踪开销；非Windows的内存测量明确None，不伪造数值。
同环境训练/预测身份应可复现，不保证跨平台二进制相同。完整预测和摘要语义审计不得只核对hash。

## 边界

正式CLI默认schema/数据审计不训练；run需显式选择lightgbm或baselines。
缺ML显式错误，不伪成功；默认无网络/缓存/模型落盘，实验写入只允许显式新的.tools目录。
M6只保留原入口，M8预测摘要不自动转换实盘或重设账本；M4不改页面。
M7来源许可检查从全注册表收窄至实际使用来源的最小修复已先失败后通过；原历史限制保留。
M8绑定实际去重用到的转载祖先；这些祖先的training许可也必须不是pending/denied。
audit_ablation重建来源、时间折、训练均值与预测/指标，重放已冻结模型不重新训练LightGBM。
它不认证native训练事实：恶意同时替换Python对象、模型文本、元数据和结果可能伪造一致记录。
仅信任本地受审代码的fit/run路径；不提供外部native模型导入，不把hash写成训练来源证明。
