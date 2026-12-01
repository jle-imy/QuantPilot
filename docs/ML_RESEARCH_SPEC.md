# M5 研究与时间契约 v1

冻结日期：2026-11-13。继承中断前独立泄漏审查；主代理不更改会话设置，实际模型/推理/速度未验证。
仅接收明确合成、NONE价格的内存DailyBarsResult；不连接Provider、不读写行情缓存。
所有输出标记 **Synthetic Research Only — Not Real Market Evidence**。

## 问题与时点

对证券t观测收盘后已知的信息，估计同证券h条观测后的close比例变化：
`label[t] = close[t+h] / close[t] - 1`，h为1～100观测，非自然日或保证交易日。
决策规则synthetic_after_close_v1仅描述合成实验；不假定可以在已知收盘价成交。
label_start=feature_date，label_end为同证券t+h日期；尾部不足h时label及结束/可得日期均None。
label_available_at=label_end表示合成假设下该日收盘后可计算，不是认证历史发布时间。
真实历史可得性始终未知，observed_at和revision仅复制实际提供值，不编造。
价格变化不是交易收益，不含企业行为、费用、成交约束或总收益复权。

## 固定特征 schema 1

按每个证券完整原始历史调用M3 calculate_many，FIRST种子，close列；不按折重新初始化。
可选择下列封闭清单中的有序唯一子集，默认全部；任意外部/标签命名特征拒绝。

| 列 | 定义 | 首次有效索引 |
| --- | --- | --- |
| ma5_ratio | MA(5)/close - 1 | 4 |
| ema12_ratio | EMA(12,FIRST)/close - 1 | 0 |
| macd_dif_ratio | MACD(12,26,9,FIRST).dif/close | 0 |
| macd_signal_ratio | 同定义signal/close | 0 |
| macd_hist_ratio | 同定义(dif-signal)/close，不乘2 | 0 |
| rsi14 | Wilder RSI(14)，全平50 | 14 |
| return1 | close[t]/close[t-1]-1 | 1 |

新比例和标签采用M3局部Decimal34/half-even上下文，不改变全局精度或输入。
缺失保持None和定义mask，不填未来值。feature_latest_date必须等于feature_date。
构造审计重建特征/标签并核对完整hash，禁止仅信任外部填入的日期声明。

## 样本身份与验证

ResearchSource保存深层验证行情和实际InputProvenance；ResearchDataset保存有序sources、
FeatureSpec、LabelSpec、ResearchSample元组。样本按(feature_date,symbol)排序且唯一。
manifest明确每个证券来源/合成/复权/请求范围/输入hash/修订/观测时间以及schema和dataset版本。
dataset_hash覆盖完整来源、参数和样本Decimal原文；输入或标签修订必须改变身份。
training_hash仅覆盖当折实际训练行、特征schema和标签定义，不受未来未使用行情追加影响。
hash是内容一致性证据，不是来源认证或防恶意进程的安全边界。

## 分区与审计

仅实现扩展窗口。共同日期序列决定所有证券的train/validation/final-test边界，不按全局行位移标签。
每折fit_cutoff=该折评价开始日；train_start <= feature_date < fit_cutoff，且
label_available_at == label_end < fit_cutoff。等于cutoff也剔除，不依赖实际日内发布时间。
评价标签必须结束于本评价闭区间之内；验证标签不能借用最终测试价格。
训练/评价按顺序分别剔除：全特征未定义(warmup)、标签未定义、标签跨边界，记录互斥原因及数量。
部分特征缺失保留；均值填补仅从训练列有限值估计，全缺失训练列固定0并记录。
不做数据驱动特征选择或全量标准化；模型入口再次验证训练时间，不能接收任意fit总体统计量。
最终固定test仅在所有验证折完成后一次评价；不按验证分数选参数，不设置任何早停回调。
最终模型可使用测试开始前已可得的训练和历史验证标签；各折新建预处理/模型状态。
计划明确计数train_dates/validation_dates/folds/test_dates；若有额外尾部观测，标记
rows_after_final_test且不参加该计划。固定实验180+3×40+60=360使用全部观测，避免尾部歧义。
框架不能阻止人为反复运行后看test调参，报告须保留这个实验治理限制。

## 模型、数值与度量

零预测与训练标签均值先验收；LightGBM仅显式选择时延迟加载原生train/Dataset API。
固定CPU、1线程、所有种子、deterministic及force_col_wise；有界轮数/树深/叶子和数据量。
不需要scikit-learn运行依赖，核对其官方泄漏文档但不安装无用途库；记录未安装状态。
训练/推理特征转float仅模型边界执行，拒绝非有限、溢出及非零下溢；原Decimal仍保留。
模型不接收评价标签，predict只接收特征。记录实际软件版本、配置、训练hash、模型文本hash。
同环境复现检验，不保证跨版本/平台逐字节模型一致。
MAE=mean(abs(y-p))；RMSE=sqrt(mean((y-p)^2))；全部评价行计入聚合，不平均各折RMSE。
同一模型/区间同时报告零和历史均值对照，差值负数表示误差更低；不只挑最好的一折。
报告样本数和全部折范围，不将训练分数作为样本外证据。

## 独立审查与边界

中断前Sol审查已确认：完整历史、严格标签截止、训练专属预处理、数据集/训练hash分离、
最终test不参与选择、合成不能证明真实股市预测。这些是本版实现和负向测试依据。
须测试未来扰动/追加、跨界标签、乱序/重复、多证券错位、未来标签诱饵、全量填补、
维度/非有限/缺失/小样本、独立已知MAE/RMSE以及实际固定种子复现。
完整审查结论、实际实验和限制见[M5_LEAKAGE_AUDIT.md](M5_LEAKAGE_AUDIT.md)与[M5_REPORT.md](M5_REPORT.md)。

## 实际依赖和资源冻结

2026-11-13核对官方[LightGBM发布](https://pypi.org/project/lightgbm/4.7.0/)、
[原生train接口](https://lightgbm.readthedocs.io/en/latest/pythonapi/lightgbm.train.html)、
[确定性与线程参数](https://lightgbm.readthedocs.io/en/latest/Parameters.html)，以及
[scikit-learn泄漏说明](https://scikit-learn.org/stable/common_pitfalls.html)。
LightGBM4.7.0需要Python>=3.10；固定SciPy1.17.1、NumPy2.4.6均支持Python3.11，
Narwhals2.28.0沿用UI现有安装。官方最新SciPy1.18.1/NumPy2.5.4需要>=3.12，未选用。
scikit-learn1.9.1元数据已核对，但原生LightGBM适配无实际用途，未安装。
requirements-ml.lock锁定上述4项Windows x64 wheel及官方PyPI SHA-256；原三套锁不动。

默认配置seed=20261113，rounds=40，learning_rate=0.05，num_leaves=15，max_depth=4，
min_data_in_leaf=8，threads=1，CPU、deterministic、force_col_wise，所有随机seed相同。
max_bin=63、feature_pre_filter=False；无袋采样/特征子采样，无验证集/回调/早停。
API上限：4证券，每证券5000条，10验证折，200轮，31叶，深度6，线程仅1；CLI合成支持1或2证券。
固定7个实验：noise/rule/regime/flat/extreme的h5，加rule的h1/h10；每证券360条，单一固定配置。
模型参数完整映射、软件版本及每折model_hash写入运行记录；不创建不可信pickle加载入口。
