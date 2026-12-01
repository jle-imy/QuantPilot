# QuantPilot M3 验收报告

日期：2026-11-12，Asia/Shanghai。项目`.`。
基线`feature/m2-market-cache@b922f5c`，开发分支`feature/m3-technical-indicators`，包版本0.1.0。

## 实际范围与结论

M3已实现MA、EMA、MACD、Wilder RSI、统一请求/结果契约、日期对齐、warm-up、独立数学参考、
严格前缀不变性、只读缓存桥接和离线CLI。核心仅标准库，无新增生产依赖或锁文件变动。
本轮不新增真实行情请求/落盘，既有持久化授权尚未确认的边界继续适用；全部数学样例人工构造。
完整门禁660项、独立发行安装及离线CLI验证通过，已建立本地实现检查点。
**M3核心与本轮离线范围验收通过**；真实行情授权/历史可得性不属于本轮已验证结论。

未实现可选收益率/动量/波动率、指标持久化、模型、回测、策略、买卖信号或前端。
统一输入/版本/参数/来源结果可用于后续特征组合，本轮不建立复杂因子平台。

## 数学规则与精度

完整公式、运算顺序和参数见 [INDICATOR_SPEC.md](INDICATOR_SPEC.md)。

| 指标 | 定义与首次有效位置（0起始） |
| --- | --- |
| MA(n)，默认5 | 最近n条实际记录的算术均值；n-1首次有效。逐窗口求和避免大值离窗后舍入残留 |
| EMA(n)，默认12 | alpha=2/(n+1)，E=previous+alpha*(x-previous)。FIRST默认索引0首值种子；SMA在n-1用前n条均值。n=1直接取已舍入输入 |
| MACD，默认12/26/9 | 同seed快慢EMA、DIF、有效DIF的Signal、Histogram=DIF−Signal，固定不乘2。FIRST全分量索引0有效；SMA的DIF在slow-1、Signal/柱值在slow+signal-2 |
| Wilder RSI(n)，默认14 | 相邻close价差，前n差值涨跌均值初始化，以((n-1)*旧均值+新值)/n递推。索引n首次有效；无下跌100、无上涨0、两者皆零50（项目约定） |

MA/EMA/MACD支持OHLC价格列；RSI固定close。不补自然日缺口，不按日历天数扩展窗口。
空输入保留空日期/所有空分量，窗口不足对应None，错误数据不排序、去重或修复。
FIRST与SMA不同，pandas ewm的min_periods不能改变种子，adjust=True也不是本项目默认定义。

策略`decimal34-half-even-v1`和计算版本1明确记录。新建局部Context固定精度34、half-even、
指数上下界及全部traps/flags设置，不继承或修改调用者环境。源价格先在计算副本以一元+舍入，
每次算术按固定上下文进行，不转float、不额外按分/厘quantize，JSON保留Decimal文本。
RSI采用100*(gain/(gain+loss))稳定比值顺序，边界单独处理，不产生NaN/Infinity或强行截断越界值。
固定精度仍可能丢失极微小变动或中间溢出/下溢；明确抛IndicatorCalculationError并保留cause。
不声称任意有限Decimal均可计算，不随未来总样本长度/最大值改变精度。

## 架构、契约与来源

- indicators/contracts.py：冻结请求、四类参数、输入元信息、来源元信息、输出分量及结果。
- precision.py与algorithms.py：固定局部上下文和纯数值函数，不读取文件或调用Provider。
- engine.py：深层重验DailyBarsResult，统一calculate/calculate_many，按原日期构建结果和实际输入hash。
- serialization.py：重验输出后转JSON兼容对象，Decimal为字符串、None为null、日期为ISO。
- indicator_service.py：应用层验证CacheRecord及内容hash，复制实际可用来源信息后调用纯引擎。
- indicator_cli.py：只选择明确合成样本或cache-only；不联网、刷新或保存指标，保持M1/M2命令行为。

IndicatorRequest含name、匹配的不可变参数、price_field、calculation_version、precision_policy；
数据身份由同时传入的DailyBarsResult表达。IndicatorResult含request、input_metadata、dates和series。
所有模型冻结；对外边界深层重验，不能靠篡改frozen嵌套值绕过输入/输出校验。
每条IndicatorSeries保存name/values，warmup_count为实际前导None数量；结果验证组件名、数量、
日期排序/范围、长度、warm-up形状、有限Decimal及RSI区间。合法MACD零值与None严格区分。

元信息保留证券/原请求、来源、合成标志、复权方式及快照。input_hash覆盖
`{schema:quantpilot.indicator-input.v1,data:标准DailyBarsResult显示JSON}`的规范化字节。
独立输入hash与缓存source_content_hash分开；直接数据缺少的revision/observed_at保留None。
显式InputProvenance是调用者声明，核心不能认证其真实性；缓存桥接先验证记录后传入实际值。
时间和hash均不证明历史当时可得，复权与来源支持范围没有扩张。

CLI默认synthetic，cache来源必须明确cache-provider；MISS/STALE默认退出4，显式allow-stale
保留stale状态，损坏/不兼容/不可访问继续退出5，不自动重抓。参数/契约错误退出2，计算范围
错误退出7，原有0～6语义保留。不适用参数明确拒绝，避免以用户参数未生效的结果误导调用方。

## 独立数学与因果验证

证据见 [M3_MATH_REFERENCE.md](M3_MATH_REFERENCE.md) 和tests/test_indicator_reference.py。
Sol B在未读算法实现时生成Fraction几何权重闭式EMA/RSI参考、MACD组合和独立手算锚点，
不是复制生产递推；主代理复核并扩展参数、默认MACD、长短输入和前缀范围。
参考算术全为Fraction，无float或调用方Decimal精度污染。普通样例使用
`abs(actual-reference) <= 1e-28*(1+abs(reference))`；历史前缀使用Decimal严格相等。

人工序列[10,11,13,12,12,15,14]的EMA3/FIRST为
[10,21/2,47/4,95/8,191/16,431/32,879/64]；RSI3为
[None,None,None,75,75,3900/43,7800/113]。两种MACD初始化的五分量分别对照有理参考。
另用40条周期性人工价格覆盖MA1/5/50、EMA1/5/20两种seed、MACD1/5/1与12/26/9两种seed、
RSI1/2/14/50，覆盖不足窗口、默认参数的信号首有效位置及多个前缀边界。

检查追加未来价格、未来改为1E100、缺口、历史起点改变、输入不可变、复权快照/修订/证券/来源
隔离、warm-up不回填、环境低精度/traps/flags及巨大值离窗。只读缓存测试比较写入前后文件字节
及mtime；独立子进程导入/计算不加载行情库、缓存或CLI，审计网络/文件变更事件。
前缀不变性仅证明计算未使用未来输入，不证明历史行情真实可得，更不是预测或交易效果证据。
身份隔离测试中刻意使用false合成标志的输入仍为人工构造，不能当作真实行情验收证据。

## 实际门禁与发行验证

| 项目 | 实际结果 |
| --- | --- |
| 起始环境 | CPython3.11.18，doctor正常；M2工作区干净，原分支/检查点吻合 |
| 起始scripts/check.ps1 | 421 passed，0失败/0跳过，21.89秒 |
| 完整scripts/check.ps1 | **660 passed，0失败/0跳过，32.44秒**；原421项测试保留且未修改 |
| Ruff lint/format | 通过，72文件格式检查 |
| mypy strict | 31生产源文件通过；benchmark_indicators脚本另行strict通过 |
| pip check | 通过；pyproject及两份锁文件均未改 |
| 独立发行安装 | check-package.ps1 -WithMarket退出0；sdist→wheel、新venv最小安装、py.typed、指标API/只读缓存桥接/仓库外两种CLI通过；随后从本地wheelhouse安装26项锁定行情依赖，实际AKShare/API/worker导入验证通过，无行情请求 |
| CLI | 两种安装入口、JSON/null/日期、参数错误、MISS/STALE、损坏、只读文件对比及计算错误退出码通过 |

原始日志见 [validation/m3-baseline.txt](validation/m3-baseline.txt)、
[validation/m3-checks.txt](validation/m3-checks.txt)。不使用skip、删除旧测试或过度Mock获得通过。
新增239项：算法127、契约48、CLI18、独立数学/前缀参考46；原421项仍全部保留。
发行日志见 [validation/m3-package.txt](validation/m3-package.txt)，产物摘要见
[validation/m3-artifacts.json](validation/m3-artifacts.json)，产物留在
`.tools/package-check-5b9e315ed8d445509377a7e37a8e962a`。最终wheel与工作区31个生产Python文件
逐字节一致；此后只补齐报告/交接文本，不宣称该sdist包含最终收尾文档。构建物不入Git。

## 合成性能基线

执行`python -I scripts/benchmark_indicators.py`。100/1000/5000条人工正价、日期间隔2天，
不代表交易日历；MA20、EMA12/FIRST、MACD12/26/9/FIRST、RSI14。每项各测一次，组合另测一次。
计入API输入重验、hash和结果构建；排除输入生成及显示JSON/I/O；启用tracemalloc会增加开销。
内存是Python跟踪峰值而非RSS，仅本机单次基线，不能推断全市场吞吐或生产SLA。

| 行数 | MA ms | EMA ms | MACD ms | RSI ms | 四指标组合 ms | 组合峰值bytes |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 5.13 | 6.18 | 9.20 | 7.08 | 9.51 | 176,012 |
| 1,000 | 65.29 | 46.81 | 64.21 | 66.43 | 148.46 | 1,752,748 |
| 5,000 | 395.53 | 244.59 | 265.40 | 299.19 | 555.90 | 6,983,887 |

时间/环境/原始测量见 [validation/m3-benchmark.json](validation/m3-benchmark.json)。
MA目前O(N*window)，其余递推O(N)，整个API仍有元信息序列化和模型重验开销；没有指标缓存。

## 审查修复与代理实际贡献

主代理负责规范、精度/请求/结果契约、引擎、应用桥接、CLI、契约/集成测试、打包、性能、文档和Git。
Sol A（m3_algorithms，显式gpt-6.1-sol/medium）已落盘四算法及专属测试；
Sol B（m3_math_review，同配置）提供官方资料、手算/闭式参考文档及参考测试。
最多同时两个代理，未共享编辑文件。两者随后因额度停止，主代理检查实际文件后顺序完成：

- 修复参考测试使用pytest保留参数名导致无法收集，以及未完成的格式/lint。
- 修正RSI溢出测试的错误预期：稳定比值可表示的情况应返回50，另构造真实初始化和溢出。
- 复现并修复EMA span=1大尺度切换时消减成零；采用精确恒等返回并覆盖两种种子。
- 复现并修复RSI样本不足时仍累加初始化和而无谓溢出；验证输入后直接返回全None。
- 纠正参考文档中的未完成手算段落，扩大独立参考参数和前缀矩阵，复跑全部验收。

未重试受限任务、购买额度或绕过审批。额外一轮子代理代码审查未完成；主代理已逐文件复核
实际代码并运行独立参考与完整门禁，不把子代理结束状态当作验证成功。
主代理未改模型设置；实际模型、推理档和速度模式未验证。

## Git、限制与接续

实现检查点：`a148d68 feat: add causal technical indicators and feature contracts`，19个明确文件，
包含公式/参考、实现/测试和发行验证扩展；主代理审查暂存diff后本地创建。
文档证据检查点使用`docs: record M3 validation and M4 handoff`；用
`git log -1 --oneline -- docs/M3_REPORT.md`定位承载本报告的提交，不自引用未生成的hash。
不推送、不合并main。
M0～M2历史、原环境和用户文件保留，原始行情、缓存、环境和构建物不提交。

已知限制：来源授权/真实行情缓存端到端未验证；没有交易日历或历史可得性证据；固定精度范围
有限、初始化与不同平台默认值可不同；只验收Windows/Python3.11，未验证跨平台；大窗口MA
未优化，无指标持久化、全市场性能保证或预测能力声明。可选额外特征未实现。
M4只准备只读展示组合、日期/None、Decimal显示转换和历史计算窗口边界，见
[NEXT_STEPS.md](NEXT_STEPS.md)；未安装UI依赖或实现前端。
