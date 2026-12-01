# M7 信息可得性审查

2026-11-14。Synthetic Information Only — Not Real News Evidence。
以下区分代理模块证据、主代理修复/重验与尚未完成的独立复核，不把测试数量当时间正确性证明。

## 不可回退的时间约束

收到之前不可见；收到修订前只能查旧版；获知撤回前仍保留旧版。
查询received_at<=as_of，比较统一UTC，同刻按唯一receipt_sequence；源时刻与接收时刻分开。
修订、重传不移动首接收窗口锚；映射/转载有独立可得时刻；未来关系不能改变历史快照。
M5价格特征先完整历史计算，适配前audit_dataset；标签严格早于训练时点，验证标签不跨评价尾部。
最终测试不调参，合成情绪不从未来收益生成。M6固定合成16:00决策，只有下一本证券开盘可成交。

## 原发现、修复与复验

| 发现来源 | 原问题/建议 | 主代理处理 | 证据 |
|---|---|---|---|
| 主代理集成检查 | InformationFeatures含timedelta，旧规范JSON不支持 | 改为精确Decimal window_seconds，未修改旧编码器 | CLI四入口、研究hash、微秒窗口测试通过 |
| 主代理数值审查 | localcontext继承外部traps/Emax | 改用已冻结indicator_context | Inexact/Rounded trap与极小指数上界反例通过，外部flags不变 |
| Sol A只读消息 | 原前缀测试只扰动晚于所有样本的事件 | 新增验证区间内消息正负扰动 | evaluation/数据hash改变，training及training_hash不变 |
| Sol A只读消息 | training_hash包含未用来源注册表 | 仅绑定实际行用到的来源元信息 | 新增未用未来来源仍保持数据/训练身份 |
| 主代理审计增强 | M6账本一致性本身不能证明文本信号可得 | 新增因果信息策略完整重放审计 | 刻意在16:00使用20:00文本，账本可审计但信息审计拒绝 |

没有删除原发现。上述Sol A两条为中断前已收到的独立消息；最终修改未获Sol再次独立复核。

## 18类场景及反例

| 场景 | 自动化证据（tests下） |
|---|---|
| 发布早于接收 | test_information_boundaries: exact_user_revision_withdrawal_reference |
| 数小时延迟、跨日到达 | source_publication_never_substitutes_for_late_receipt 两参数 |
| 原文修订、撤回 | 同上时间表14:01/05/09/10/22/25；test_information_store边界 |
| 重复接收 | duplicate_receipt_has_no_snapshot_identity_or_first_receipt_effect |
| 多来源转载 | test_information_aggregate: explicit_repost_fold、relationship_only_folds_once_known |
| 未知发布时间 | unknown_publication_stays_unknown |
| 来源冲突 | conflict_excludes_only_cross_source_opposite_topic_scores |
| 多证券、错误映射 | multisecurity_once_and_ambiguous_never_scored、bad_symbol_or_nonidentity_mapping |
| 转写延迟与修正 | test_information_store: transcript_source_clock_and_corrected_versions |
| 未来追加、未来正文扰动 | store/aggregate前缀测试、integration未来事件与评价区间扰动 |
| 时区与DST | utc_equal_instants_and_sequence_order、dst_fold_order_uses_utc |
| 同刻多个事件 | UTC相同瞬时和receipt_sequence排序测试 |
| 错误时间/版本 | invalid_version_chains、invalid_time_encoding_hash_and_types |

另有公开边界frozen篡改、内容hash错误、遗漏研究行、错误折、转载缺失/环、未授权标志、
无网络/写文件/可选依赖/子进程副作用的CPython审计hook测试。
独立数学参考为手算1/3、1/2、-1/6，未用生产函数生成预期答案。

## 独立性与限制

Sol A实现存储并完成36项定向测试；Sol B实现情绪/聚合并完成39项当时测试，
详见M7_STORE_REVIEW、M7_SENTIMENT_REVIEW（作者模块测试，不冒充完全独立最终验收）。
交叉只读审查启动后，两代理均返回usage limit。未重试代理、未购买额度、未绕过限制。
Sol A发回适配层初步结果及上述两条建议；Sol B未完成存储交叉审查。
因此**最终独立交叉复验未完成**；后续实际修复、代码检查和回归由主代理承担。
主会话实际模型/推理/速度未验证；子代理实际请求gpt-6.1-sol/medium，速度未验证。

这是逻辑可得性审计，不证明真实来源、接收日志真实性或权利声明。只支持自编合成输入。
转载联合历史图保守拒环，撤回后不支持复活；不做真实交易所分钟事件映射。
M5仅交付14列矩阵和严格时间折，未对新列训练模型；旧七列CPU研究入口保持独立。
本轮无真实新闻、行情、ASR、账号、付费服务或交易。
