# M7 研究与回测适配独立复验（M8 前置）

2026-11-14。Synthetic Information Only — Not Real News Evidence。
本轮审查者未参与原 M7 适配实现；原 M7 因额度中断而未完成最终独立交叉复验的历史事实保留。
本记录只补充本轮实际读码、定向验证和后续修复复验，不改写原验收。

## 范围与实际读码

审查起点 HEAD `607cc4f4ad5562383c822ac6dbdb26c9b77f22b5`，
分支 `codex/m8-feature-fusion`；初始工作区无未提交修改。
读取 AGENTS、M7_EVENT_SPEC、M7_TEMPORAL_AUDIT、M7_REPORT、M7_SOURCE_POLICY、
M7_TEST_LOG、ML_RESEARCH_SPEC 及本轮用户任务原文。

独立检查 `information/research.py`、`clock.py`、`strategy.py` 与
`test_information_integration.py`；核对真实的 `research/contracts.py`、`dataset.py`、
`splits.py`、`models.py`，并追踪 aggregate/store 和 backtest engine 的调用边界。
不重新实现时间系统，不请求真实数据，不安装依赖，不运行全量测试。

## 代码证据

- 价格特征仍由原 `_source_samples` 按各证券完整历史调用 `calculate_many`，然后排序成共同日期行；
  信息适配先 `audit_dataset` 再遍历全部 base.samples，不按训练折重新初始化指标。
- 每条信息行使用固定 UTC+08:00 16:00 决策时间，复用 `information_as_of` 与聚合。
  clock 拒绝 OPEN/CLOSE/FILL/SUBMIT，未假装具有真实分钟时钟。
- 折直接委托原 `build_fold`，训练标签严格 `< evaluation.start`；
  `TrainingBatch` 再检查 `label_available_at < fit_cutoff`，相等即拒绝。
  评价标签不得超过评价闭区间末尾；按 `(feature_date, symbol)` 精确对齐信息行。
- 原七列 `FeatureSpec` 仍保留封闭白名单；旧学习器不能直接接收任意十四列矩阵。
  M8 需要单独显式 schema 和模型适配，不能解除旧入口保护。
- M7 training_hash 使用实际训练行、原 training_hash、时钟/窗口/schema 与实际使用来源，
  没有直接纳入 evaluation 行或全量 source 注册表。
- M6 信息审计先运行原 `audit_result`，再以指定价格来源、固定内建策略和原 config 完整重放；
  比较全部规范 JSON，覆盖 intent、order、event 及账本，而不只验证算术或 hash。
  已有刻意在 16:00 使用 20:00 文本的策略反例，账本审计可通过但信息因果审计应拒绝。

## 原契约的保守范围及 M8 处理要求

1. 原 `build_information_dataset` 在构造任何行前拒绝注册表中所有 pending/denied 训练来源，
   即使来源没有任何被使用的事件。M7_SOURCE_POLICY 已明确保守拒绝，且来源配置固定；
   这不是未来文本提前可见的证据。M8 对“未用未来来源不污染”的要求更严格，
   主代理拟将检查范围收窄到实际使用来源，同时保留实际使用但未授权来源拒绝。
2. 每行 evidence.snapshot_hash 是完整 as-of 快照身份，包含不在当前证券/窗口内的可见事件。
   因而无关可见事件变化可能改变 M7 训练身份，即使所选模型数值不变。
   这是 M7 的保守审计身份，而非未来事件泄漏；M8 模型训练身份应绑定选定模式实际输入
   与实际相关事件证据，不能直接把全快照 hash 当作其训练内容。
3. 现有“未来来源”测试只增加默认允许的无事件来源；现有评价区间扰动测试确实改变评价行，
   并核对 training 及 training_hash 不变。两者覆盖范围不同，不互相代替。

## 本轮执行与未验证

主代理授予唯一测试槽后，实际执行一次
`.venv\Scripts\python.exe -m pytest tests/test_information_integration.py -q`：
**20 passed / 1.46s**。随后一次标准输入内存探针（未写代码/测试文件）：

- 在原 decision store 增加无事件 pending 来源，历史数据集构造抛
  `InformationError: source training permission is denied or unresolved`，确认原保守范围。
- 把 decision 两事件映射到 000000.SZ，价格仍是 000000.SH；仅改变这些无关事件正文，
  全部模型 feature_values 相等、所有 used_event_ids 为空，但折 training_hash 改变，
  确认全快照审计身份影响范围。此探针没有把未来文本放入过去特征。

执行后已释放测试槽。主代理对来源使用范围的最小修复尚未复验。
没有运行完整 M7/项目门禁、发行验收、浏览器验收或真实数据实验。

本记录不证明来源真实性、授权真实性或历史接收日志真实性；仅适用于自编离线合成数据。

## 主代理接续记录（2026-11-15，非原审查者复验）

原审查者在修复复验阶段遇usage limit，未重试/绕过；上述原结论及未验证事项保留。
主代理最小修复实际来源许可后，新反例及原integration21项通过，最终1128项完整门禁通过。
M8另建选定特征/相关事件身份，覆盖未来来源、无关证券、未来转载和评价文本扰动；
另一Sol对M8路径和祖先许可修复作了静态补审，实际范围见M8_INDEPENDENT_REVIEW。
这些是后续不同执行者的证据，不能改写成本审查者完成了中断的复验。
