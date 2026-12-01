# M9 治理契约 v1

冻结日期2026-11-15。仅离线合成工程验收；不授权真实数据接入。

## 公共边界与分工冻结

`governance/contracts.py`由主代理维护：SourceIdentity绑定authority/provider/dataset/type/
acquisition/endpoint/version；AssetRecord绑定asset/source/identity/policy/data_class/content/
snapshot/acquired_at/retention_policy_id。类别为synthetic、real_verified、real_unverified、unknown。
IntendedUse分别为access/download/cache/retain/research/train/derived/display/redistribute/commercial。
Decision含allow/deny/needs_review、机器原因、证据ID；仅allow可执行。
PermissionStatus五态，未知不是允许。时间必须aware，比较UTC；hash仅核验内部一致性。

Sol A独占sources.py、test_governance_sources.py、M9_SOURCE_REVIEW.md。
来源API：TermsEvidence、UsePermission、DataSourceRecord、SourceRegistry；
`evaluate_source_access(registry, asset, intended_use, as_of) -> Decision`。
登记与用途证据必须绑定完整来源身份、政策版本、具体用途、有效时间及权利方范围。
真实已验证身份要求独立identity证据；合成必须synthetic_fixture且有自编来源证据，不能靠bool。
政策变更保留版本，当前请求使用as_of有效最新版本，旧资产绑定旧版触发复核。
不从访问权自动推导训练、保存、展示、分发或商业权。冲突保留待审。

Sol B独占temporal.py、retention.py及对应两个测试文件。
AvailabilityEvidence保存economic_date、published_at、first_visible_at、received_at、available_at、
revision_at、revision_known_at、recorded_at、basis、evidence_ref。
PointInTimeSnapshot保存asset_id/source_id/source_identity/content_hash/policy_version/data_class/
revision/supersedes/evidence/sealed_at/schema_version，snapshot_id为确定性属性。
`validate_snapshot_chain(tuple) -> tuple`，`snapshot_as_of(tuple, asset_id, at)`，
`evaluate_availability(snapshot, at) -> Decision`；不回填接收，导入历史不等于当时接收。
RetentionPolicy及`evaluate_retention(policy, as_of) -> Decision`；区分permanent/until/
conditional/unknown/expired/review。变更显式记录。删除默认纯预览并追踪派生项；
真实删除无入口。合成删除演练只在本次新建专属临时目录操作自产文件，失败恢复并留审计。

主代理独占gate.py、lineage.py、adapters.py、synthetic.py、cli.py及测试、共享文档/发行。
统一门禁组合来源、资产快照精确绑定、保留期限、可选历史时点；许可as_of与研究historical_at分离。
血缘为有界DAG：原始资产快照→有版本变换→数据集→训练fold→模型→预测→回测；
祖先用途限制不能经指标或聚合消失；模型用途是否继承具体限制由来源证据决定，未知待审。
严格新适配入口调用旧M2/M5/M6/M7/M8公开API前先准入，绑定实际载荷/hash和全部输入。
旧合成入口保留，旧模块不反向依赖治理。M9不提供真实研究执行通道或外部可信凭据签发。

公开Python内存对象不是对抗任意恶意代码的安全边界。证据登记是可审计记录，
不是权利人签名认证、自动法律结论或历史真实性证明。人工导入凭证必须另行核验。

## 实现语义

`GovernanceContext`持有明确资产、快照链、来源政策历史及当前保留政策；不从磁盘扫描或URL获取。
`evaluate_data_access(context, asset, intended_use, as_of, historical_at=None)`只返回决定；
`require_access`在非allow时抛GovernanceError。未核验/冲突/过期/缺证据数据保留原类别与原因，
不进入严格consumer；此隔离是操作准入隔离，不移动未知文件或偷偷清理缓存。

as_of是本次许可与保留判断时刻；historical_at是模拟历史查询时刻。封存不得晚于操作时刻，
同时记录的老接收日志可以日后封存再重建过去，但不能声称当年已封存。
接收记录recorded_at不能晚于历史查询；RECEIPT要求接收即时记录，IMPORT要求实际导入当时记录，
available_at可以晚于接收（处理延迟）。查询同时检查available/recorded；源发布时间不作替代。
需时点证明的输入必须是当时最新已知修订；显式旧版不能伪装为当时当前版。
无历史证明但许可充分的非因果研究可以省略historical_at；严格M5/M6/M7/M8入口不会省略。

SourceRegistry保留每个policy_version/effective_at，以as_of选有效最新版；旧资产政策不匹配即待审。
TermsEvidence含reference/statement/rights_holder/identity/policy/observed/valid窗及intended_uses。
`derived_permissions`独立于原始权限，引用证据必须同时包含DERIVED和具体下游用途。
自由文本restrictions不会被自动“理解”为许可，未知条件须review；操作者必须把正式条款转换成明确规则。
RetentionPolicy的evidence_ref必须绑定本来源有效terms证据；条件未知、期限未知、过期均不可执行。
保留变更由validate_retention_history保留显式前版，context只装选定当前政策，不默许旧版继续有效。

## 严格适配器和实际血缘

新入口位于`governance.adapters`，旧源码不反向依赖治理；没有改M5七列、M6账本或M7 as-of公式。

| 入口 | 行为与绑定 |
| --- | --- |
| admit_cache_record | 输入调用者明确提供的M2 CacheRecord，先复核原envelope完整性，再绑定完整record hash、provider/version、observed_at与分类；不读目录、刷新或写缓存 |
| build_governed_dataset | 每证券每条bar对应一项资产和快照，核对provider/证券/实际bar内容/经济日期，准入后调用原M5 |
| fit_governed_model | 原M5审计和时间折后，仅选实际训练所需价格历史前缀（含标签）；TRAIN/DERIVED通过才fit |
| query_governed_information | 入口校验历史查询时刻不晚于操作时刻，空查询同样校验；历史时刻前收到的事件逐项核对SourceSpec、完整receipt及原received_at，再调用旧as-of |
| build_governed_fusion | 价格与事件分别准入，原M8重建；数据集构建保守检查所有提供的原事件，不静默忽略未授权事件 |
| fit_governed_fusion | fold实际用到的事件（含转载祖先）和价格前缀绑定训练血缘；price模式无文本训练祖先；保留旧训练hash |
| predict_governed_model | 核对实际M5模型hash/训练hash、simulated fit_cutoff与源推导特征；输出带模型、精确日期特征及预测身份 |
| run_governed_backtest | 逐bar历史可得性准入后调用原M6内置非预测策略，结果绑定raw血缘；不接外部Python策略或M9预测转订单 |

训练血缘的dataset_hash是实际训练投影身份，完整未来数据集hash不混入；追加未来记录不改已有模型和
训练血缘。完整dataset接口仍有自己的全输入hash。RAW→FEATURES→DATASET→FOLD→MODEL→PREDICTION
以及RAW→BACKTEST是显式DAG；缺前驱、环、略过中间层、hash错配、先创建后接收均拒绝。
许可传播只对MODEL实际祖先要求TRAIN；仅用于预测的输入不会被误归为训练祖先。
预测必须绑定一个模型和一个预测输入数据集，分别匹配实际模型身份和当日输入摘要；
数据集同时复核特征schema、原始父节点清单及特征摘要。省略输入、替换成训练集或移除特征父节点均拒绝。
原始节点标识与登记资产逐项匹配。特征和回测的输入清单绑定有序的节点标识、内容摘要及快照版本。
回测保留原 M6 run_id，治理节点的内容摘要另绑定该 run_id 和完整输入清单。
M9信息资产是一条不可变M7接收记录，原M7内容修订/撤回关系保留在完整载荷中；M9通用修订链另有专测。

## 保留与删除

永久、until、conditional、unknown、expired、review分别判断；期限终点不可用。
preview_deletion只返回精确资产和调用者追踪出的派生ID，executable恒为false；派生删除义务未知需另审。
run_synthetic_deletion_drill只接受父临时目录，本次创建唯一子目录、自编3个JSON、核对路径/内容后删除。
可注入第0至3次删除失败，恢复自产内容并验证SHA和审计。拒绝链接/reparse/越界/内容变化；
不提供任意文件列表或真实删除开关，不扫描项目缓存，不保证防御恶意并发文件系统替换。

## CLI、边界与验收

`python -m quantpilot.governance.cli`和`quantpilot-governance`默认sources；支持sources、permissions、
access、report、lineage、availability、snapshots、retention、delete-preview、counterexamples、demo。
参数为--asset、--use、--as-of、--historical-at；只使用内置明确合成夹具，不读取外部输入文件。
JSON stdout；拒绝/待审退出4，输入错误JSON stderr退出2；未知不伪成功。demo只构建矩阵，不训练模型。
API显式fit才训练，CLI没有训练/网络/真实删除选项。无新增依赖、无数据库、无凭据签发或真实入口。
正常Python导入可能生成解释器bytecode缓存；无副作用验收使用-B禁用它以检查应用自身的所有写入路径。

有限结构审计不认证模型真实训练历史；任意Python代码可以伪造整套一致对象，外部身份/许可也不能靠hash证明。
M9是可选严格应用层，不是覆盖旧显式M1网络命令的操作系统级沙箱；旧M5～M8仍只接受合成输入。
没有UI变化，无新浏览器视觉验收；M8十个封存实验完全保留，不重训或选优。
