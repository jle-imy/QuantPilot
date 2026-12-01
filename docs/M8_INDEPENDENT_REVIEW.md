# M8 独立只读审查

2026-11-14，首次取证约 21:11（UTC+08:00）。
Synthetic Fusion Research Only — Not Real Market Evidence。

本次由未参与 M8 实现的新审查代理检查工作区文件。主代理提供分支名
`codex/m8-feature-fusion`；本代理按任务限制未调用 Git，以下 SHA-256 才是实际读取版本证据。
独占可写范围仅本文档，没有改源码或测试，没有安装、全量门禁或发行操作。
静态审查后获批单次三文件定向 pytest，取证限制见下文；未运行正式十场景训练。
本次不重复 M7 已完成的独立 92 项定向重验；其证据见 M7_M8_TIME_REVIEW。
M7 原交叉复验因额度中断的历史事实继续保留。

## 范围与静态结论

已读 M8_EXPERIMENT_SPEC、fusion 的 contracts/dataset/models/runner/synthetic，
以及当前六个 test_fusion 文件；向下核对 M5 dataset/splits/contracts/models 与 M7 research。
下表是代码路径审查结论，不能写成已执行测试通过。

| 要求 | 实际静态检查 |
|---|---|
| 同样本 A/B/C | build_fusion_fold 委托同一 M5 build_fold，再按 key 取训练与评价行；三组 batch 只变 schema，不按事件缺失筛行。预测记录每个 key 同时包含五组结果。 |
| 标签严格可得 | M5 build_fold 剔除跨界标签，TrainingBatch 和 FusionTrainingBatch 都要求 label_available_at 严格早于 fit_cutoff；等于边界拒绝。共同日期并集用于多证券切分。 |
| 全历史价格特征 | M5 每证券先 calculate_many 全历史，再生成样本；M7 和 fusion 对原七列不重排、不按切分重初始化。audit_fusion_dataset 从原 M5/M7 输入重建。 |
| 信息因果性 | 直接复用 M7 information_as_of；证据再次核对 received_at、mapping.available_at、repost.known_at 不晚于决策。修订及撤回不另建第二套时间系统。 |
| 每折预处理 | runner 对每折每组调用新 fit；均值只从 batch.vectors 计算，预测只 transform；全缺失列记录 all_missing，另附 missing 指示列。 |
| 最终测试顺序 | run_ablation 顺序为每个验证折 fit→evaluate，随后 final-test fit→evaluate；不传 valid_sets，不早停，不用评价值更新配置。audit 是已公开预测的重算，不是新的独立测试。 |
| 训练身份 | training_identity 只绑定选中 schema 数值/mask、标签、cutoff 与实际相关可见事件/来源；price 不绑定事件侧；不包含全日志、全快照或评价行。 |
| schema 隔离 | 注册三种封闭顺序，值和 mask 精确对应；predict 核对训练 schema，native booster feature_name 也必须匹配编码顺序。预处理绑定 schema_hash 与 training_hash。 |
| 生成方向 | synthetic_inputs 先抽 signal，价格用 previous_signal 和独立 noise 更新；当前 token 来自 signal，不读取 label 或未来 close 反算文本。multi 跳过本证券缺席时槽，M5 标签按本证券实际观测计算。 |
| 配对指标 | 每折及验证汇总从完整实际/预测记录 evaluate；验证预测合并后再算 RMSE，不平均各折 RMSE；test 单独汇总。 |

在所读可信 runner 路径中未发现具体时间泄漏。该判断是有限范围静态审查，不是穷尽证明。

## 发现、沟通与待核对项

1. **原生模型训练事实的审计边界，需明确文档。** `audit_ablation` 重建数据、折、
   training_hash 和训练专属预处理，再用冻结 native 文本重预测、核对记录与指标；不会重训 LightGBM。
   因而若具有任意 Python 对象修改能力的调用者同时替换同 schema 的 model_text、声明元数据和整个记录，
   审计不能认证文本究竟由哪组标签训练。静态反例方案已发主代理，未执行：用另一个标签集训练同 schema
   booster，移植文本并重建一致记录，再调用审计。主代理确认当前无外部 native 模型导入入口，
   此审计只认证可信 runner 的输入/预处理/预测/统计一致性，不认证任意原生模型的训练历史。
   因此本项记为能力边界，不将内部 hash 当作训练真实性证明。后续实际读到 runner docstring 和
   M8_EXPERIMENT_SPEC 已明确该边界，此项文档澄清完成。
2. **转载祖先来源许可已做代码补审，执行结果不由本次证明。** 首次读到 M7 许可收集仅按
   used_event_ids，fusion 已将实际去重祖先纳入 evidence/sources。主代理随后在 FusionSample 中
   对全部实际 sources 拒绝 pending/denied，新增两参数反例覆盖窗口外且无证券映射祖先。
   本次已读修复及测试，代码路径符合许可要求；主代理报告其最小 3 项通过不算本次独立执行证据。
3. **未来转载关系训练身份专用反例已补读。** 首次指出缺少该 M8 专门测试后，主代理新增
   test_future_repost_relation_cannot_rewrite_training_identity：未来 known_at 关系不改变当前证据，
   三组训练 hash 均保持稳定。本次读到断言与实现吻合；独立执行结果的限制如下。

## 单次定向执行与取证限制

主代理释放唯一测试槽后授权，本代理实际启动一次：

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_fusion_dataset.py tests/test_fusion_models.py tests/test_fusion_runner.py -q
```

初次工具返回捕获到 `......`，但包装只转发 stdout，遗漏仍在运行的 session_id；
因此无法恢复这次 pytest 的最终 stdout、退出码、通过数量或耗时，结果标为**未验证**。
不能把六个点声称为三文件通过，也不能把后续阶段集成算作本代理执行。
曾观察到原测试 python PID 19916/6460，随后原进程退出；6460 被观察 PowerShell 复用，
已按进程名与 CommandLine 识别并仅停止该观察器。没有重跑测试、没有终止 pytest。
已向主代理释放槽；主代理将由阶段集成覆盖这三个文件。此处保留取证失误，不编造成功结果。

## 正式实验脚本补审

首次审查后新增 scripts/run_fusion_experiments.py，本次随后只读检查：固定十场景、
seed=20261114、observations=360 与切分常量，没有按结果搜索/更改参数；
先写包含源码 hash 的 protocol，再依序构造数据和运行各场景。没有从目标标签反写特征的代码。
输出限于项目 .tools 内新目录，文件用 x 模式；错误写 failure.json 并重新抛出，
明确记录不能假定失败场景 test 未触碰。audit 只重预测冻结模型，不重训原生模型。
本代理未执行该脚本，未查看正式十场景最终测试结果。
再次补读资源采样更新：改为标准库 ctypes 调用 Windows GetProcessMemoryInfo，
记录当前工作集、私有提交和进程生命周期峰值；字段与说明未将其冒充单场景峰值。
非 Windows 返回 None，API 失败抛出系统异常；移除全程 tracemalloc 未改变研究数据、切分或训练配置。

主代理后续阶段集成日志的末尾由本代理实际只读核对为 172 passed in 33.02s。
这是主代理执行、独立读取的证据，不改变本代理三文件执行最终输出未验证的事实。
日志路径 `.tools/m8-integration-check.txt`，SHA-256
`AA16D002F55F50D1C56DAD101F54EA416CA53C810520ED014373D36AE8FF27A3`。

## 实际文件身份

以下是本次实际读取后的 SHA-256；主代理仍在开发，小修后需按变化范围补审，不据此宣称审完未来版本。

| 文件 | SHA-256 |
|---|---|
| docs/M8_EXPERIMENT_SPEC.md | DA24CCA43F71B9841BC9C4F2069DD84454FDB5D7F297624BA8A752A03A0D14C8 |
| src/quantpilot/fusion/contracts.py | 8DEFAA28C023B2E39B2799FF929E52050F2FA654069E6FE6C247A60FC0FABE4C |
| src/quantpilot/fusion/dataset.py | C44CB3767675FE71B16B23E5B790CC3FD648EDDA0F18611460DB3B4324F8F230 |
| src/quantpilot/fusion/models.py | AC734AE5FB4004751FB655F3FCEBBAF663AF320FEF6F6F75094B7AEEEAFE58FC |
| src/quantpilot/fusion/runner.py | FDD95602E0B8180597BA3250F722E18136688D7E0F5ED239A53280FAB7500FDF |
| src/quantpilot/fusion/synthetic.py | 7C1FE04F75332E1A503C7FEDCB7B784D723A38E98F9F4DCC3521EC42F912C952 |
| tests/test_fusion_contracts.py | A94E5050B1B910596AE0487F9400CAD6717F033504567F772D1BB2ED0C57A700 |
| tests/test_fusion_dataset.py | 62B351E4A4BA3984ABA94B45E6CF236220F2CA5E995F3CA3EBA12B54C3710119 |
| tests/test_fusion_models.py | E6721B9387C4A2C5D723B85A583A194986FA4DAB54E941EB819502884B26D01F |
| tests/test_fusion_runner.py | CEE08B7C3FA8D2FE6B40911A2B3F5E20366DCDE978FD90062E848F53AED6A356 |
| tests/test_fusion_prerequisites.py | 0A10AB80F96902658B2C0EF8EE4771C88D5F440CC820CC6D35313311DE66BEC7 |
| tests/test_fusion_cli.py | A3832330979CB255D8E6559E9943144CA8D84FA7EF934A14E5F5F20E4F8D5B8B |

补审变更文件的实际身份（覆盖上表相应旧版本）：

| 文件 | SHA-256 |
|---|---|
| docs/M8_EXPERIMENT_SPEC.md | CBA827DB96D5D67A2846B82774952516D10048BA138C50CD856248AF95A7458A |
| src/quantpilot/fusion/contracts.py | 526D407892BC5D5B6874ED056A739438A43444A91DFD74A3CC30EC5FD435ED17 |
| src/quantpilot/fusion/runner.py | 52383FB1CCA01DA71CDFE006099B3A2D55372E0DD41DFF54B38ACEEC691D4D13 |
| tests/test_fusion_dataset.py | AA805B7213784492BFCA225CFEDDA33D93192878039B8FE74B707E089BE5D064 |
| scripts/run_fusion_experiments.py | 3EF57180682B0BDC1C827D8905E7565221B27243B411EEADE1D9509941148730 |

## 未验证

本次三文件 M8 pytest 最终结果未验证；未单独执行 CPU 训练、刻意模型替换反例、正式十场景最终测试、
CLI、完整门禁或发行。因此本文不认证正式脚本实际写入/封存过程或训练实际执行顺序。
未核验实际软件版本、运行耗时或资源；测试源码中的版本断言不等于本代理执行证据。
没有真实来源、真实市场预测、外部历史可得性或数据授权结论；合成规律可学习也不证明真实 alpha。
