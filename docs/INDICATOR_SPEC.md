# M3 指标数学与契约规范

冻结日期：2026-11-12，计算版本`1`。只实现MA、EMA、MACD、Wilder RSI，默认输入close。
这是本项目选定的计算约定，不代表所有行情软件使用相同初始化或柱值。

## 观测与精度

输入为DailyBarsResult，深层重验后保持原顺序；不排序、去重、补行或改价。窗口按实际记录数，
不是自然日数。空输入返回对齐的空序列；缺口保留；无效顺序/日期/价格明确拒绝。
MA/EMA/MACD支持open/high/low/close；本版RSI固定相邻close变化，其他列拒绝。

精度策略`decimal34-half-even-v1`：所有算术使用新建局部Decimal Context，prec=34、
ROUND_HALF_EVEN、Emin=-999999、Emax=999999、capitals=1、clamp=0；清空flags，明确设置
InvalidOperation/DivisionByZero/Overflow/Underflow/FloatOperation为traps，其余不trap。
先将每个输入价格以一元加号舍入到此上下文；原始行情及其hash不改变。每次算术按此精度舍入，
不额外按分/厘quantize，JSON用Decimal文本，未定义用null。输出仅有限Decimal或None。
精度不随输入总长度、未来最大值或环境上下文变化。超出上下文能力或中间算术失败明确抛出
IndicatorCalculationError并保留cause；不声称任意指数的有限Decimal均可计算。

不转float，不增加生产依赖，不调用setcontext/getcontext修改全局状态。独立有理数参考使用
固定绝对+相对容差（普通样例1e-28）；同一输入前缀要求Decimal严格相等。尾位舍入差异不能
用来掩盖初始化/对齐错误。Python上下文行为依据[官方Decimal文档](https://docs.python.org/3.11/library/decimal.html)。

## MA

正整数window=n，默认5。索引从0开始：t<n-1时None，其后
`MA[t] = sum(x[t-n+1:t+1]) / n`。每个窗口独立按时间顺序累加后除n，避免滚动加减遗留
舍入误差在大值离窗后污染小值。复杂度O(N*n)，不以不稳定的优化替代明确数值定义。
参见[Fidelity SMA](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/sma)。

## EMA

正整数span=n，默认12；alpha=2/(n+1)，递推固定为
`E[t] = E[t-1] + alpha * (x[t] - E[t-1])`，不使用融合乘加。
span=1时直接返回已舍入输入（alpha=1的恒等式），避免巨大价差下先减再加的消减误差。

- FIRST（默认）：E[0]=x[0]，首条即有效。适合流式追加，短序列也有明确结果。
- SMA：前n-1条None，E[n-1]=前n条算术均值，其后相同递推；窗口不足全None。

FIRST对应数学上的pandas `ewm(span=n, adjust=False, min_periods=0)`（不保证float逐位相同）。
`adjust=True`使用归一化有限历史权重，定义不同；`min_periods=n`只隐藏早期输出，不能产生
SMA种子；不使用时间加权times，也无缺失价格NaN策略。
见[pandas ewm](https://pandas.pydata.org/docs/reference/api/pandas.DataFrame.ewm.html)；
[Fidelity EMA](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/ema)
说明SMA初始化。切掉历史重新计算会改变种子；这与保持同一起点追加未来记录不同。

## MACD

默认fast=12、slow=26、signal=9，均正整数，fast<slow。快慢EMA使用相同seed。
输出五条：fast_ema、slow_ema、dif=fast_ema-slow_ema、signal、histogram=dif-signal。
柱值固定不乘2。signal对从首个有效DIF开始的连续序列按同一EMA seed计算，再对齐原日期。

FIRST：五条从索引0有效，首个DIF/Signal/Histogram均为0（有效零，不是warm-up）。
SMA：fast从fast-1、slow和DIF从slow-1、Signal和Histogram从slow+signal-2有效。
此前为None；样本不足不借用后续价格补值。
参考[Fidelity MACD](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/macd)
和[TradingView MACD](https://www.tradingview.com/support/solutions/43000502344-moving-average-convergence-divergence-macd-indicator/)。

## Wilder RSI

正整数period=n，默认14。delta[t]=close[t]-close[t-1]，gain=max(delta,0)，loss=max(-delta,0)。
初始avg_gain/avg_loss为前n个价差的算术均值，首有效索引n（需要n+1条价格）。
之后分别使用`avg[t] = (avg[t-1]*(n-1) + current[t]) / n`，不是EMA的2/(n+1)。
数值顺序固定：两均为0→50（本项目约定），仅loss为0→100，仅gain为0→0，其他使用
`100 * (avg_gain / (avg_gain + avg_loss))`。该形式避免先算gain/loss造成极端比值；仍须检测中间溢出。
有效值须在[0,100]，不把越界结果简单截断。n=1时仅当前价差生效，平价为50。
不足n+1条时，在验证/舍入输入后直接返回全None，不计算尚不可用的初始化和。
初始公式和递推依据[StockCharts RSI](https://chartschool.stockcharts.com/table-of-contents/technical-indicators-and-overlays/technical-indicators/relative-strength-index-rsi)。

## 公共接口与元信息

`IndicatorRequest(name, parameters, price_field, calculation_version, precision_policy)`保存指标定义，
参数是不可变的MAParameters/EMAParameters/MACDParameters/RSIParameters，与name严格匹配。
日期和证券身份通过同行传入的DailyBarsResult表达，避免调用者重复填写矛盾身份。
`calculate(data, request, *, provenance=None)`及`calculate_many(data, requests, *, provenance=None)`
是统一入口；核心只依赖标准数据、质量重验与纯数学模块，不依赖磁盘/Provider/CLI。

IndicatorResult保存request、input_metadata、dates、series；日期一一对齐，series名称/顺序和
warm-up形状必须符合上述定义。IndicatorSeries.values为不可变tuple，其warmup_count为实际前导None数。
元信息保留原请求/来源/合成/复权快照，input_hash是规范化完整DailyBarsResult显示JSON的SHA-256
（排序键、ASCII、无空格、严格有限JSON，hash schema=quantpilot.indicator-input.v1）。
这证明内容可追踪，不证明来源真实性。

可选InputProvenance保存调用者提供的revision、source_content_hash、observed_at；未知值明确None，
不能编造观测时间或缓存修订。应用层读取已验证CacheRecord时复制真实元信息；核心不自行读取缓存。
独立数据hash与缓存envelope hash不同，输出字段必须区分。来源历史可得性始终未知。
输入/参数/输出契约错误为IndicatorValidationError（DataValidationError子类），计算范围错误为
IndicatorCalculationError；CLI分别退出2和7，继承原有0~6语义。

## 验证要求

独立手算/有理数闭式参考不复制生产递推实现。四指标覆盖常量、升降、空/短序列、参数错误、
自然日缺口、输入不可变、不同证券/复权/修订、极端上下文、未定义位置和JSON。
每个前缀与同起点全序列严格比较；修改未来价格不影响历史值，也不能回填warm-up。
该性质只证明算法没有读取未来输入，不证明历史行情在当时已知；历史窗口起点改变允许初始化差异。

## P1-A 独立计算接口

从 `quantpilot.indicators` 导入 `bollinger_bands`、`atr`、`roc`、`donchian_channel`。
这些函数直接接收不可变的价格元组或 `OHLCVBar` 元组，并返回按原索引对齐的不可变序列。
价格必须是有限正 Decimal。行情验证标准 OHLCV 契约、证券一致和日期严格递增。
自然日缺口保留，所有窗口按观测计数。空输入返回对应的空序列，预热不足用 `None`，
数值等于零的有效结果保留。输出遵循本规范的 34 位局部 Decimal 精度和异常约定。
调用者可按原元组索引关联日期。M3 的版本 `1` 请求、结果、JSON 及四种指标约定保持原定义。

### 布林带

`bollinger_bands(prices, window=20, num_std=Decimal(2))` 返回 `(middle, upper, lower)`。
窗口是包含当前观测的最近 `window` 条价格，中轨采用 MA 同一顺序的算术平均值。
总体方差为窗口内对均值的离差平方和除以 `window`，再取 Decimal 平方根得到标准差。
方差运算以窗口首值平移后计算，提高接近平价时的数值稳定性。
上下轨为中轨加减 `num_std * 标准差`；下轨可为负数。乘数须为有限非负 Decimal。
前 `window-1` 个位置未定义，窗口为 1 或窗口内价格相同则标准差为零。

### Wilder ATR

`atr(bars, period=14)` 返回一条以价格为单位的平均真实波幅序列。
首条记录没有上一收盘价，真实波幅未定义。其后逐条计算
`TR[t] = max(high[t]-low[t], abs(high[t]-close[t-1]), abs(low[t]-close[t-1]))`。
首个 ATR 位于索引 `period`，以第 1 至第 `period` 个 TR 的均值初始化。
随后递推 `ATR[t] = ((period-1)*ATR[t-1]+TR[t])/period`。

### 变动率

`roc(prices, period=20)` 返回 `(prices[t]-prices[t-period])/prices[t-period]`，
以小数比率表示，前 `period` 个位置未定义。

### 唐奇安通道

`donchian_channel(bars, window=20)` 返回 `(upper, lower)`，分别为前 `window` 条
完整历史记录的最高价最大值和最低价最小值。索引 `t` 的上下轨取自半开区间
`bars[t-window:t]`，前 `window` 个位置未定义。
