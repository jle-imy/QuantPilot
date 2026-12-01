# M7 合成情绪与窗口聚合审查

Synthetic Information Only — Not Real News Evidence。

## 已实现接口

`score_text(content: str | None) -> SentimentResult` 使用版本
`synthetic-lexicon-v1`。按空白及 Unicode 标点切词（下划线保留），大小写归一，
只匹配完整 `SYN_POS`、`SYN_NEG`、`SYN_NEUTRAL`。中文正文及其指令、URL、买卖文本
都是惰性数据；无执行、下载、网络、模型加载或写文件路径。

分数为 `(positive_hits-negative_hits)/(positive_hits+negative_hits)`；只有中性命中为
合法零；无命中及空字符串为 unknown/None；正文 None 为 pending/None。
Decimal 运算使用局部 34 位 HALF_EVEN，不改变调用方上下文。

`aggregate_information(snapshot, symbol, window=timedelta(days=1))` 先重新验证冻结快照，
再用各记录首版接收时间筛选 `(snapshot.as_of-window, snapshot.as_of]`。
当前版本修订和撤回不会重置窗口锚。仅接受固定合成证券及正且不超过 36500 天的窗口。

## 计数和证据解释

- 明确映射可含多只证券；在每只证券上每条记录只贡献一次。
  对该证券同时存在不明确候选时保守归入 ambiguous_count，不评分。
- active_count 为未撤回、明确关联、按已知转载关系折叠后的代表数。
  positive/negative/neutral/unknown/pending 是这些代表的互斥分类。
- 转载递归指向已知原记录，拒绝缺失目标、目标尚不可得及循环；组内优先选择原记录，
  再按首接收时间、来源/记录身份及事件身份稳定选代表。窗口外原记录不重新进入窗口。
- source_count 是折叠前未撤回明确关联记录的不同来源数。
- withdrawn_count 为窗口内明确关联的撤回记录数，撤回不算 pending 或 active。
  revision_count 为窗口内所有相关记录中当前版本大于 1 的记录数，包括撤回及歧义记录。
- 同一 topic 中不同来源正负相反的代表计入 conflict_count，仍保留正负分类，
  但从 net_score 排除。零分、未知或同来源相反记录不触发跨来源冲突。
- possible_duplicate_count 是折叠后拥有相同非空正文 hash 的代表参与条数。
  未确认重复仍各自保留；不凭标题、相似正文或空正文合并。
- net_score 为已知且未冲突代表分数的均值；没有可评分代表为 None，合法均值零保留。
  scored_count 记录实际均值分母。
- used_event_ids 按身份排序，包括窗口内全部相关原始记录（含转载、撤回及歧义）。
  snapshot_hash 绑定完整当时快照；另保留 symbol、as_of、window、rule_version。

## 独立验证与限制

定向测试使用手工推导的 1/3、1/2 和 -1/6 十进制参考，验证低精度调用方上下文不变；
覆盖首接收窗口边界、修订锚、合法零、未知/未收到正文/撤回区别、多证券隔离、
跨来源冲突、明确转载、未确认完全相同正文、相似标题及空正文。
真实 store 的前缀测试修改未来版本及正文，历史特征完全相等；延迟映射及转载关系
仅从 available_at/known_at 开始影响结果。另通过刻意篡改冻结对象验证快照深重验，
拒绝未来事件/映射、内容 hash 损坏、重复身份、缺失转载目标与循环。

实际执行：

1. 两模块初次定向 pytest：36 passed in 0.22s。
2. 增加前缀及延迟关系测试后，两模块定向 pytest：39 passed in 0.18s。
3. 两源文件 `mypy --strict`：Success: no issues found in 2 source files。
4. 四文件 Ruff lint：All checks passed；Ruff format 已执行。

测试执行遵守主代理分配的单一 pytest 时段。之后将循环断言拆为独立测试函数，
未重复运行 pytest；最终数量及完整门禁以主代理集成验收记录为准。

这些规则只验证流程，不识别真实中文金融情绪，不证明来源独立、内容真实、历史可得性或
真实预测能力。快照重验可发现内部不一致，无法在缺少源日志时证明首接收时间真实性；
源日志版本审计由 InformationStore 承担。无真实数据接入，未新增依赖；
全量门禁、发行与 Git 检查点由主代理统一执行。

## 主代理后续记录（保留以上原作者结论）

集成发现window为timedelta不受规范JSON支持，现输出window_seconds精确Decimal字符串；
局部Decimal计算改用indicator_context以隔离调用方traps/指数限制，而非仅设置precision/rounding。
新增微秒窗口编码与hostile context反例，相关77项及全门禁1069项通过。
交叉独立复验在代理usage limit处中断，修改后未获得Sol独立复验；详见M7_TEMPORAL_AUDIT。
