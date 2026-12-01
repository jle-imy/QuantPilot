# M9 独立复验记录

2026-11-21。用户调整项目子代理配置后，本次独立复验重新执行。2026-11-15 两名子代理的后段工作因额度中断，当时未取得的终态仍按原记录保留。见 [治理审查](M9_GOVERNANCE_AUDIT.md) 和 [来源时间审查](M9_SOURCE_TIME_REVIEW.md)。

## 执行证据

在 `codex/m9-data-governance` 工作区，以项目 `.venv` 和已有的 `.tools/tmp` 执行一个专用 pytest 时段。命令退出 0，`49 passed in 5.24s`。

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_governance_source_audit.py tests/test_governance_sources.py tests/test_governance_gate_lineage.py -q
```

- `temporal.py` 的可用性与修订选择同时检查 `available_at` 和 `recorded_at`。测试验证未来记录在历史查询时不可见、当前导入不能回填接收时间。`gate.py` 分开检查操作时点封存与历史时点可用性，旧修订在新版已知后不能冒充当时当前版本。
- `sources.py` 按操作时点选择政策版本，逐项匹配来源身份、权利主体、用途及证据有效期。测试验证旧政策绑定触发复核、相邻用途不互相授权、派生展示与原文展示独立，同时派生模型重新核查上游 `TRAIN` 和 `DERIVED`。
- 读取 M5/M8 实际适配路径。M5 依据训练行的标签终点选价格前缀，M8 从训练行收集信息证据，转载祖先由原 M8 数据集纳入，price 模式省略信息训练祖先。独立的 `python -B` 合成双证券反例确认，第二证券只用于预测时，限制其 `TRAIN` 仍允许两证券预测及 `RESEARCH` 血缘审计。

## 独立反例

1. **预测血缘可以省略输入分支。** 用 `make_demo(scenario="multi")` 仅对第一证券拟合均值模型，再对两个证券预测。第二证券禁止 `DISPLAY` 时，两父节点的实际预测血缘返回 `deny`。使用 `dataclasses.replace` 将预测父节点缩减为模型，并只保留模型祖先，原结果的 `content_hash` 和 `run_id` 保持不变。`DataLineage` 接受该结构，`audit_lineage` 返回 `allow`。复验时的结构检查仅要求存在 `MODEL`，应同时要求一个 `DATASET` 输入父节点并回归此反例。
2. **空信息查询跳过操作时点上限。** 对空 `InformationStore` 和空治理上下文使用 `as_of=2020-01-01T00:00:00Z`、`historical_at=2021-01-01T00:00:00Z`，`query_governed_information` 返回 2021 年的成功空快照。逐事件门禁会拒绝此时间顺序，零条候选时不会触发。时间关系应在入口无条件核验。

两项均已离线执行并告知主代理。此记录所列结果覆盖本次独立测试范围与反例。完整门禁、发行、真实来源权限与历史证明超出本次复验范围。使用的来源、许可和时间均为自编合成夹具。

## 修订后重放

2026-11-21。以项目 `.venv` 执行一次内联 `python -B`，沿用双证券合成夹具和空信息存储，全部断言通过，退出 0。

| 场景 | 实际观察 |
| --- | --- |
| 完整预测，第二证券仅用于预测且禁止 `TRAIN` | 输出两个证券，`RESEARCH` 审计为 `allow` |
| 完整预测，第二证券禁止 `DISPLAY` | `DISPLAY` 审计为 `deny` |
| 删除预测数据集及其整个输入分支 | `DataLineage` 拒绝，要求恰好一个模型和一个数据集 |
| 用模型训练数据集替换预测数据集 | `DataLineage` 拒绝，预测输入数据集身份不匹配 |
| 从预测特征分支删除一条仅用于预测的原始资产 | `DataLineage` 拒绝，数据集特征输入或 schema 不匹配 |
| 空信息存储，`historical_at` 晚于 `as_of` | 入口抛出 `GovernanceError("historical_time_after_operation")` |
| 空信息存储，`historical_at` 等于 `as_of` | 成功返回符合原 M7 `information_as_of` 的空快照 |

本次重放确认两项原反例已经被拒绝，并核对了相应的合法路径。上述退出状态来自内联重放。前述 49 项 pytest 属于修订前独立执行。

## M6 回测输入清单重放

2026-11-21。以项目 `.venv` 对最新工作树执行内联 `python -B`，退出 0。完整合成双证券回测的 75 项原始输入均见于血缘，结果与原 M6 `run_backtest` 相等，`run_id` 为 `3a141920895b70023fb7a19900b96bf8d15bb87278b0cdb8fcdc5dc8d535930a`。正常 `RESEARCH` 返回 `allow`，禁用第二证券的 `DISPLAY` 后展示审计返回 `deny`。

- 移除第二证券的全部原始输入，保留回测标识，因输入清单不匹配被拒绝。
- 将获准输入改用受限输入的工件 ID，因原始血缘身份不符被拒绝。另以符合原始节点命名约定的替代节点调整父节点，仍因输入清单不匹配被拒绝。
- 重新运行完整 M5 双证券预测。仅用于预测的第二证券禁用 `TRAIN` 时，两证券输出和 `RESEARCH` 准入均保留。禁用该证券的 `DISPLAY` 时，展示审计仍返回 `deny`。
