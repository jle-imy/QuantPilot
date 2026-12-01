# QuantPilot M5 验收报告

日期：2026-11-13（Asia/Shanghai），项目 QuantPilot，Python3.11.18。
基线feature/m4-visualization@6f9b4ab；本轮codex/m5-ml-research，包版本仍0.1.0、研究契约版本1。

## 结论与范围

**M5离线合成研究的核心实现、完整门禁和发行验收通过。真实A股样本外预测能力未验证。**
实际实现源推导数据集、七项因果特征、h期价格变化标签、共同日期切分与标签剔除、
训练专属填补、零/历史均值基线、可选原生LightGBM、扩展窗口/独立最终测试、完整运行记录和CLI。
826项测试通过，无失败/跳过；原722回归文件未改。真实CPU模型训练、固定种子复验、
独立wheel最小环境、ML-only环境以及market/ML/UI组合环境均已实际验证。

所有实验标记 **Synthetic Research Only — Not Real Market Evidence**。
没有真实行情请求或落盘、未授权数据训练、付费服务、股票建议、回测、交易、新闻、GPU运行时或云部署。
第二名代理对最终集成实现的完整后审因额度停止而**未验证**；独立预审与主代理专项反例验收已完成，
不能把两者混写为完整双人后审。首次Decimal标志断言偶发失败的原因也未确认，详见限制。

## 安全恢复与基线

前次执行工具反复aborted before dispatch时未改代码；本轮首次调用恢复正常。
核查Git仍为6f9b4ab且干净，无残留项目Python进程或其他代理写入；保留全部旧文件。
前次日志实际为722 passed/35.12秒、Ruff84文件、mypy36源码、pip check通过。
前次发行目录.tools/package-check-671c6883fa614ec191b959005c0f008d，安装包AppTest/HTTP62309已完成并停止。
复用这些可核实结果，没有假定未知进程已取消或重复全套基线。
以前独立审查结论已写入ML_RESEARCH_SPEC和M5_LEAKAGE_AUDIT后再实现。

## 研究问题、特征和标签

研究目标为同证券`close[t+h]/close[t]-1`，h按观测条数，支持1～100；实际手算/实验覆盖1/5/10。
决策规则synthetic_after_close_v1，表示合成假设下t收盘资料可得后决策，不假设同价成交。
label_start=feature_date，label_end为本证券t+h日期，label_available_at=label_end的日后收盘语义；
不足h时三个标签字段均None。真实发布时间、历史修订时点和来源可得性未知，不用observed_at替代。
NONE价格的比例不代表公司行为调整后的总收益，更不包含交易约束、费用或实际成交。

固定有序七列：MA5/close−1、EMA12(FIRST)/close−1、MACD(12,26,9,FIRST)的
DIF/close、Signal/close、(DIF−Signal)/close、Wilder RSI14、close[t]/close[t−1]−1。
允许选择有序唯一子集，不允许外来未来标签字段或随意DataFrame列。完整每证券历史复用M3，
不按折裁剪重算EMA/RSI；日期不补齐、None不变0。新比例/标签仍局部Decimal34/half-even。
数学及版本冻结见[ML_RESEARCH_SPEC.md](ML_RESEARCH_SPEC.md)，M3原独立数学参考保留。

## 数据集身份和审计

ResearchSource复制深层验证的DailyBarsResult及实际InputProvenance，仅支持synthetic/NONE。
ResearchSample保存symbol、feature_date、feature_latest_date、原Decimal特征、定义mask、标签和结束/可得日；
共同的horizon/schema/决策规则/source/调整/合成/修订信息由dataset的spec/manifest关联表达，不伪造逐行元信息。
ResearchDataset按(feature_date,symbol)有序且唯一，每证券必须与原行情完整覆盖一致。
audit_dataset重新构造所有特征与标签并比较规范JSON；改名为合法特征的泄漏诱饵也被拒绝。

dataset_hash覆盖完整来源输入hash、原始Decimal文本尺度、实际provenance、定义和所有样本；
标签或来源修订改变身份。training_hash仅覆盖当折实际样本、spec与cutoff，未用未来数据追加不改变它。
model_hash覆盖训练hash、参数、填补、模型文本和软件版本；run_id覆盖完整记录，不混入虚构时间戳。
这些是内容身份，不认证授权或来源历史真实性。运行记录包含全部日期预测与原值、各折指标和限制，
ResearchRunSummary以不可变规范JSON保存，as_dict返回独立副本。

## 时间切分与预处理

实现Expanding Window，使用所有证券观测日期并集的共同边界，不随机shuffle、不按 pooled row shift标签。
训练条件：train_start<=feature_date<fit_cutoff，且label_available_at=label_end<fit_cutoff。
等于cutoff也剔除。评价条件：feature_date在本折闭区间，label_end<=本折末日。
因此验证标签不能借用最终测试价格；不是简单删除h条全局行的近似。
排除按全特征缺失、标签缺失、跨界三种互斥原因记录身份和数量；部分缺失保留。
每折仅训练列均值填补，全缺失训练列固定0并标记；不做全数据标准化或统计特征选择。

固定7实验均360条单证券，初始训练180日期，三个40日期验证窗，最后60日期test；数据日期从
2020-01-01至2021-12-19，每两自然日一条，不是实际交易日历。h5样本数量如下：

| 折 | fit_cutoff | 训练标签最晚可得日 | 训练行 | 评价行 |
| --- | --- | --- | --- | --- |
| validation-1 | 2020-12-26 | 2020-12-24 | 175 | 35 |
| validation-2 | 2021-03-16 | 2021-03-14 | 215 | 35 |
| validation-3 | 2021-06-04 | 2021-06-02 | 255 | 35 |
| final-test | 2021-08-23 | 2021-08-21 | 295 | 55 |

每折新建填补和模型；最终模型可以使用此前已可得的历史验证标签。
模型接口不接收评价标签；没有valid_sets、callbacks、早停或超参数搜索，test在全部验证后一次评价。
同环境重复仅核对一致性，没有据test选择配置。人工重复看test后调参无法由API阻止，仍需实验治理。

## 模型、环境与资源

零模型输出0；均值模型只取当折训练标签均值，两者与LightGBM采用相同样本和评价协议。
均值填补状态各折独立，非有限/维度错误拒绝。原Decimal保留，仅ML边界转有限float，拒绝
溢出或非零下溢成0；返回预测用明确的float近似十进制文本，不声称恢复原始精度。

| 环境项 | 实际版本/控制 |
| --- | --- |
| Python /平台 | 3.11.18，Windows x64；项目独立.venv |
| LightGBM | 4.7.0，原生Dataset/train，延迟加载；不使用sklearn封装 |
| SciPy | 1.17.1，Python3.11兼容wheel |
| NumPy / Narwhals | 2.4.6 / 2.28.0，沿用既有版本 |
| scikit-learn | 官方1.9.1元数据/泄漏文档核对，未安装，无实际运行用途 |
| 参数 | regression/l2，CPU，40轮，learning_rate0.05，15叶，深度4，min_data_in_leaf8，max_bin63 |
| 随机/线程 | seed20261113及所有子seed相同；1线程、deterministic=True、force_col_wise=True |
| 上限 | 4来源×5000行、10验证折、200轮、31叶、深度6、线程只允许1 |

requirements-ml.lock为4项官方PyPI wheel及SHA-256；原dev/market/UI三份锁、所有原有安装版本不变。
实际新增只有LightGBM和SciPy，没有GPU运行时。最新SciPy/NumPy需要Python>=3.12，故未盲目升级。
锁/软件环境、全参数映射、训练/模型hash写入每折；不保证不同平台/二进制/版本逐字节一致。
模型文本仅作为内存不可变状态，不自动保存pickle或提供任意模型反序列化入口。

## 合成实验和样本外结果

固定样例包含独立离散噪声、20观测方向持续的人工规则、分段趋势、常数、周期极端变动。
rule是刻意可学习的演示机制，不是金融市场假说。全7案例均重复运行，完整JSON及模型hash精确一致。
度量是价格变化比例单位，MAE=mean(|y−p|)，RMSE=sqrt(mean((y−p)^2))；不称“预测准确率”。
汇总按全部OOS行重算，保留全部折，不平均折RMSE，不挑最好折。

下表每格为MAE / RMSE（显示舍入，原精度见JSON）。

| 样例/h | 阶段/行数 | 零预测 | 训练均值 | LightGBM |
| --- | --- | --- | --- | --- |
| noise/5 | 验证105 | .00975426 / .01190538 | .00975412 / .01198946 | .01196901 / .01528211 |
| noise/5 | test55 | .00778592 / .00961531 | .00782899 / .00969428 | .00757335 / .00955464 |
| rule/5 | 验证105 | .01863370 / .01906978 | .01858915 / .01907649 | .00277882 / .00299332 |
| rule/5 | test55 | .01821144 / .01875507 | .01852415 / .01911185 | .00269334 / .00284567 |
| regime/5 | 验证105 | .01459917 / .01758930 | .01663597 / .01861135 | .01065517 / .01294978 |
| regime/5 | test55 | .00501001 / .00501001 | .00811172 / .00811172 | .00054795 / .00054795 |
| flat/5 | 验证105及test55 | 0 / 0 | 0 / 0 | 0 / 0 |
| extreme/5 | 验证105 | .13086885 / .70436248 | .17701007 / .69852621 | .14635840 / .54074561 |
| extreme/5 | test55 | .00501001 / .00501001 | .06792124 / .06792124 | .04487473 / .19540341 |
| rule/1 | 验证117 | .004 / .004 | .00399090 / .00400701 | .00071420 / .00108460 |
| rule/1 | test59 | .004 / .004 | .00408185 / .00408894 | .00075594 / .00120865 |
| rule/10 | 验证90 | .03336555 / .03536584 | .03336555 / .03532153 | .00484624 / .00519597 |
| rule/10 | test50 | .03186431 / .03415899 | .03230704 / .03461045 | .00502879 / .00584841 |

噪声验证中LightGBM明显劣于两基线，extreme最终test明显劣于零预测；即使某个test略好，
也没有真实数据、足够统计证据或交易模型支持有效alpha结论。全平0误差只是目标本身全0。
完整案例/每折范围、counts、比较差值、dataset/run/training/model hash见
[合成实验摘要](validation/m5-experiments.json)。完整预测保存在忽略目录
.tools/m5-experiments-0fe54094e769464684016c153515fd07，不提交环境或原始行情。
同配置120/360/1000观测的构建约.0048/.0120/.0374秒，研究运行约1.067/.223/.547秒；
第一组含冷导入，非公平吞吐比较或全市场性能保证，见[性能记录](validation/m5-performance.json)。

## 自动化、泄漏和发行验收

| 检查 | 结果 |
| --- | --- |
| scripts/check.ps1最终 | **826 passed，0失败、0跳过，29.41秒** |
| 原回归 | 原722测试文件未改；新增104：契约32、数据集25、模型20、切分12、编排5、LightGBM5、专项审查5 |
| Ruff lint/format | 通过，102个Python文件 |
| mypy strict | 44生产文件通过；两个新增发行/实验脚本另行strict通过 |
| pip check | 项目及独立环境通过；原安装版本未变 |
| 泄漏专项 | 未来诱饵、改名合法列、全量预处理、边界相等、多证券错配、乱序重复、test早停拒绝 |
| 实际CPU隔离 | holdout冲击/未来追加不改变过去LightGBM状态、模型hash和OOS输出；同环境复现通过 |
| check-package -WithMarket -WithUI -WithML | 退出0，sdist→wheel、新venv无UI/ML核心、基线API/两入口及缺ML返回8通过 |
| 可选组合安装 | 哈希锁安装market/ML/UI，真实CPU研究和一致复验、实际AKShare导入、UI AppTest/HTTP59361通过；未请求行情 |
| ML-only独立环境 | 无pandas/Streamlit/sklearn，只有ML四依赖+wheel；真实CPU研究与两CLI通过，pip check通过 |
| 发行一致性 | wheel44个Python源文件与当前源码逐字节相同 |

发行目录.tools/package-check-afcea8aba40840188ecb05cacec798d6；wheel85,654 bytes，
SHA-256 `3726606f53dda9438c9394b78ed6ff57c32860016f58a9c1125bed2a96e8ac74`。
ML-only目录.tools/m5-ml-only-d009e0395c4740b297c4e973046495c9。
源码/发行物在文档收尾前构建，不能声称sdist包含最终报告文本。
证据：[基线](validation/m5-baseline-checks.txt)、[完整门禁](validation/m5-checks.txt)、
[发行日志](validation/m5-package.txt)、[产物hash](validation/m5-artifacts.json)、
[ML-only](validation/m5-ml-only.txt)。M4页面源码未改，本轮复验AppTest/安装启动，未重复完整人工浏览器验收。

## 问题、协作和未验证项

主代理冻结共享契约、分工、依赖与锁、合成生成器、运行编排、CLI、发行和文档；
子代理m5_dataset为gpt-6.1-sol/medium，落盘dataset/splits及25数据集测试后额度停止，未报告完成验收。
m5_models同配置，完成独立预审及朴素模型/20测试后额度停止。最多同时两代理，无共享文件并发编辑。
主代理检查实际文件并接续所有剩余实现、104新增测试整合和完整门禁，不以代理口头成功替代检查。
主会话实际模型、推理档和速度**未验证**，未主动修改或假称Astra设置生效。

首次全门禁得到825通过/1失败，失败是新测试直接比较Decimal flags代理与字典。
独立复跑及枚举512种初始flags组合均未重现；测试保留同一不变量，改成即时flags.copy()对比并
增加逐信号差异诊断，最终全门禁826通过。首次期间有editable包元数据更新并发，后续门禁在安装结束后
稳定环境运行；不能证明该更新导致失败，**首次差异根因未验证**，原测试没有删除或跳过。
其他修复包括错误嵌套类型边界、LightGBM忽略构造参数的warning、双证券日期并集测试夹具数量不足。
包装时Streamlit bare-mode ScriptRunContext提示和既有Windows重定向中文帮助乱码仍记录；服务探针已停止。

除最终独立代理后审和首次flags差异原因外，真实授权/历史可得、实际A股预测、跨平台、
跨库逐字节复现、统计显著性、全市场规模、回测/成本/可交易性均未验证或未实现。
当前合成工程结果不能作为投资依据；不接受真实行情研究入口是有意保留的阶段边界。

## Git 与接续

实现和文档/证据分开提交，均明确文件清单、检查暂存diff；不推送、不合并main，不提交环境/完整实验/模型临时文件。
实现检查点：`68e102c feat: add causal synthetic ML research and walk-forward validation`，22个明确文件。
承载本报告的文档检查点为`docs: record M5 synthetic validation and M6 handoff`，
用`git log -1 --oneline -- docs/M5_REPORT.md`定位，不自引用尚未生成的hash。
M6只准备决策/成交、成本、企业行为、停牌限制、风险账本和无泄漏净值契约，未提前实现回测。
从[NEXT_STEPS.md](NEXT_STEPS.md)恢复；需新阶段任务再开展M6。
