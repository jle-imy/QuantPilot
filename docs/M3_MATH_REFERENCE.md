# M3 独立数学参考与已知答案

核查日期：2026-11-12。仅使用人工合成数列，不下载、请求或持久化真实行情。
本文件和 `tests/test_indicator_reference.py` 的参考值在不阅读生产算法的条件下建立；
参考测试从公开契约调用统一入口，不将生产函数的自身输出作为唯一数学依据。

## 一手平台文档与项目选择

- [Fidelity SMA](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/sma)
  定义指定观测周期的算术均值。本项目按实际记录计数，日期缺口不补行。
- [Fidelity EMA](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/ema)
  描述以前一EMA递推，并使用SMA初始化。本项目额外明确支持FIRST首值种子，不能把两种种子混同。
- [Pandas ewm 官方API](https://pandas.pydata.org/docs/reference/api/pandas.DataFrame.ewm.html)
  给出 `alpha=2/(span+1)`，`adjust=False` 从首值递推；默认 `adjust=True` 是有限历史权重归一化。
  `min_periods`控制输出可见性，不将首值种子转换成SMA种子。无NaN输入且不启用times时，
  FIRST与其递推数学定义对应；本项目Decimal舍入与Pandas浮点不保证逐位一致。
- [Fidelity MACD](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/macd)
  支持12/26快慢EMA之差及9周期信号EMA。
  [TradingView MACD](https://www.tradingview.com/support/solutions/43000502344-moving-average-convergence-divergence-macd-indicator/)
  将柱值定义为主线减信号线。本项目histogram不乘2，不宣称所有行情软件柱值一致。
- [StockCharts 自有平台 RSI 文档](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-indicators/relative-strength-index-rsi)
  给出前n个价差的涨跌均值和后续Wilder平滑，其平滑系数为1/n，区别于EMA的2/(n+1)。
  单边上涨为100、单边下跌为0；涨跌均值同时为零时公式未唯一确定结果。
  本项目明确选50作为平价约定，不将此约定归称为Wilder原始定义。
- [Python 3.11 Decimal](https://docs.python.org/3.11/library/decimal.html)
  说明精度、舍入、指数范围与异常traps均由上下文控制。固定34位局部上下文仍有有限范围，
  不意味着任意有限Decimal可计算；超范围须明确报错。具体运算顺序见冻结规范。

这些是平台自身公式与API的官方材料；没有核查Wilder原著全文，也没有声称平台间输出完全一致。
本项目定义以 [INDICATOR_SPEC.md](INDICATOR_SPEC.md) 为准。

## 独立闭式参考

EMA令a=2/(n+1)、q=1−a，种子位s，种子值z。逐位置独立计算：

`E[t] = q^(t-s)*z + a*sum(q^(t-j)*x[j], j=s+1..t)`。

FIRST取s=0、z=x[0]；SMA取s=n−1、z=前n值均值。
测试使用标准库Fraction精确有理数和幂权重展开，未复制生产递推。
MACD参考使用两条闭式EMA的差，再对有效DIF使用闭式EMA，最后相减求柱值。
RSI参考对涨、跌序列分别展开q=(n−1)/n的几何权重，首n个价差均值为种子，
再以精确有理数计算100*g/(g+l)。MA直接计算各独立窗口的有理均值。

普通样例容差为 `abs(actual−reference) <= 1e−28*(1+abs(reference))`，
比较本身也是Fraction运算；不存在float转换或环境Decimal精度影响。
这是固定精度数值实现与精确数学值的近似验收，不能据此声称每步Decimal舍入均为精确有理值。
前缀比较则要求Decimal严格相等，不使用容差。

## 手算锚点

人工价格：`[10,11,13,12,12,15,14]`，下列位置均为0起始索引，`—`为None。

| 指标 | 对齐结果 |
| --- | --- |
| MA(3) | —, —, 34/3, 12, 37/3, 13, 41/3 |
| EMA(3,FIRST) | 10, 21/2, 47/4, 95/8, 191/16, 431/32, 879/64 |
| EMA(3,SMA) | —, —, 34/3, 35/3, 71/6, 161/12, 329/24 |
| RSI(3) | —, —, —, 75, 75, 3900/43, 7800/113 |
| MACD(2,3,2,FIRST) DIF | 0, 1/6, 17/36, 43/216, 113/1296, 4195/7776, 12521/46656 |
| 同上signal | 0, 1/9, 19/54, 1/4, 275/1944, 4745/11664, 7337/23328 |
| 同上histogram | 0, 1/18, 13/108, −11/216, −211/3888, 3095/23328, −2153/46656 |
| MACD(2,3,2,SMA) DIF | —, —, 5/6, 7/18, 5/27, 191/324, 571/1944 |
| 同上signal | —, —, —, 11/18, 53/162, 122/243, 353/972 |
| 同上histogram | —, —, —, −2/9, −23/162, 85/972, −5/72 |

例如RSI首三差值为+1,+2,−1，初始g=1、l=1/3，所以RSI=75。
下一差值为0，两均同比衰减，RSI仍75；初始g=1，经0衰减到2/3，再经+3为13/9；
l从1/3经0到2/9，再到4/27，因此RSI=3900/43。测试固定该精确答案。

## 独立验收范围与限制

参考测试覆盖所有输入前缀（含空/短窗口）、每条分量的warm-up、严格前缀不变性、
未来改为1E100、历史起点改变种子、自然日缺口、输入不变、复权快照与修订元信息隔离。
另外覆盖环境低精度/舍入/指数/trap/flag污染、MA巨大值离窗后恢复小值、
RSI全涨/全跌/常数及period=1、超出指数范围时保留异常cause。

前缀不变性仅说明计算没有利用未来输入；不能证明历史行情在当时已经可得。
同一起点追加未来记录与截去早期历史后重算不同，后者允许初始化结果变化。
本文件不证明来源授权、行情真实性、交易日完整性、预测能力或交易表现。
