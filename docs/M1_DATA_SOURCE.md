# M1 日线数据源核查

核查日期：2026-11-11。M1 使用 AKShare 的东方财富 A 股历史日线接口，
先接入不复权数据。本文区分文档和源码核查、人工合成离线样本、真实网络验证；
文档核查本身不表示端点已连通或行情质量已验收。实际 smoke 结果以验收报告为准。

## 版本与可追溯来源

[PyPI 1.20.37 发布页](https://pypi.org/project/akshare/1.20.37/)显示该版本发布于
2026-11-09，要求 Python >=3.11。发布证明关联的源码提交为
`1aef113ff143df4802a61e33ea2e3933839595e7`；本工程固定该版本，不随最新版隐式变化。

| 发布文件 | SHA-256 |
| --- | --- |
| `akshare-1.20.37-py3-none-any.whl` | `d0f5756157d0c1f7f7046124ad1a8b9574385e8321cfbc00bd0230586eed17af` |
| `akshare-1.20.37.tar.gz` | `3dd145b36d64ae265779f393f0566ee500cc661e4293f0ca18c9d3aa56b5b59f` |

官方文档现位于[股票行情页](https://akshare.akfamily.xyz/data/stock/stock_quote.html)，
检索 `stock_zh_a_hist` 可定位接口说明。当前模块为
[`akshare/stock/quote/stock_hist_em.py`](https://github.com/akfamily/akshare/blob/1aef113ff143df4802a61e33ea2e3933839595e7/akshare/stock/quote/stock_hist_em.py#L952)，
旧路径 `stock_feature/stock_hist_em.py` 和旧示例的 `timeout=` 参数不适用于该版本。

## 候选接口与选择

核查同一官方行情文档及 2026-11-11 官方源码后，对比如下；除已选接口外未执行真实请求：

| 候选 | 文档/源码行为与维护成本 | M1 选择 |
| --- | --- | --- |
| 东方财富 `stock_zh_a_hist` | 固定版本对短窗口仅一次 GET，有原响应 code/market，可审计原始身份；空表语义需额外保护 | 采用，有限调用与身份审计容易覆盖 |
| 腾讯 `stock_zh_a_hist_tx` | 显式市场前缀较清晰，但先查来源起始年，再分段请求；存在 day/hfqday/qfqday 回退及内部排序/去重 | 不采用；短区间请求边界、原始错误保真及复权证明更复杂 |
| 新浪 `stock_zh_a_daily` | 不复权仍获取整段历史及流通股信息后本地切片，内部去重/丢 NaN/价格四舍五入 | 不采用；无法在外层发现已被内部处理掉的异常，额外请求和依赖更多 |

腾讯行为见官方 [`stock_hist_tx.py`](https://github.com/akfamily/akshare/blob/main/akshare/stock/quote/stock_hist_tx.py)，
起始年查询及单位分支见 [`index_stock_zh.py`](https://github.com/akfamily/akshare/blob/main/akshare/index/index_stock_zh.py)；
起始年失败回退可向前分页，不能认为短区间只发一条请求。腾讯不同证券分支的量单位转换
也不能直接照搬到东方财富。新浪行为见
[`stock_zh_a_sina.py`](https://github.com/akfamily/akshare/blob/main/akshare/stock/quote/stock_zh_a_sina.py)。
这些 main 链接会继续变化，本文描述的是核查当日的版本，升级时应重新核对。

以上选择是基于调用边界与校验能力的工程判断，不是来源价格质量或长期可用性的排行。
M1 不实现多来源自动切换；某来源受限时不得通过换主机、代理或来源伪装成功。

## 请求、身份与输出

`stock_zh_a_hist(symbol, period, start_date, end_date, adjust)` 使用六位证券代码，
日期文本为 `YYYYMMDD`；`period="daily"` 对应 `klt=101`，`adjust=""` 对应 `fqt=0`。
官方接口同时提供周线、月线及前后复权，但 M1 仅请求日线和不复权。

本工程接受以下显式市场与代码范围，单次日期闭区间最多 366 个自然日：

| 显式市场 | 允许的 A 股代码前缀 | 东财响应 `market` |
| --- | --- | --- |
| SH | `600`、`601`、`603`、`605`、`688` | 整数 `1` |
| SZ | `000`、`001`、`002`、`003`、`300`、`301` | 整数 `0` |

前缀只用于拒绝本阶段不支持的路由，不证明证券存在、所属板块或交易状态。
BJ、B 股、基金、指数、CDR 和其他范围均明确报错，不能伪装成空结果。
正式来源身份须由同一次上游原始响应的 `code` 与 `market` 核对。

源码第 975 行仍按代码是否以 `6` 开头选择东财市场号；第 994 行把请求代码写入
DataFrame 的“股票代码”列。因此该列不能独自证明来源身份。M1 除检查每行代码外，
还核对原响应身份；缺少身份或市场不匹配时拒绝数据。
接口第 989 行只发送一次请求至
`https://push2his.eastmoney.com/api/qt/stock/kline/get`，不再调用旧版的
`code_id_map_em`，也不为单只股票抓取全市场映射。

| 必需输出列 | 本工程接收语义 |
| --- | --- |
| 日期 | `date` 或严格 `YYYY-MM-DD` 纯日；拒绝时间、非法日期和空值 |
| 股票代码 | 保留前导零的六位文本，必须与请求一致 |
| 开盘、收盘、最高、最低 | 人民币元/股；有限正数，并满足 OHLC 高低边界 |
| 成交量 | 官方文档单位为手，精确乘 100 后必须是非负整数股 |
| 成交额 | 官方文档单位为人民币元；必需、有限且非负 |

一手为 100 股的单位定义另见
[中国投资者网《股票基础知识》](https://www.investor.org.cn/learning_center/gmjytx/bk/kj/jyxl_3798/202311/P020231123536947454072.pdf)。
单位换算不同于最小申报数量规则；零量记录和不足一手但恰为整数股的成交量均可保留。
不通过价格乘成交量补成交额，也不把缺失金额置零。

辅助列可以忽略；缺少必需列、重复列名或缺少必需字段均拒绝。
先验证全部返回行的身份、日期、数值和升序唯一性，再按请求闭区间过滤。
乱序、重复日期和区间外坏行不能通过排序、去重或提前过滤掩盖。
有效缺口保持缺口，不借助星期几推断休市、停牌或补零。

AKShare 第 1009–1019 行会把非法日期和数值转换为 `NaT` / `NaN`，
M1 必须识别并拒绝。`Decimal(str(value))` 能避免再引入二进制浮点尾差，
但无法恢复 AKShare 已经解析成浮点数时丢失的原始十进制精度。

## 空响应、复权与失败

源码第 991–992 行将 `data` 为空与 `klines` 为空都转为无列空 DataFrame，
没有在此处检查 HTTP 状态或业务 `rc`。因此只看 `DataFrame.empty` 不足以认定查询成功。
M1 需要同一次响应具有可核对的成功状态、证券身份和数据结构后，才能接受有结构的空结果；
身份缺失、上游错误、无结构空表及格式变化均保留为失败。

请求或返回数据违反约束时抛 `DataValidationError`；超出支持范围或获取失败时抛
`DataFetchError`；依赖或工作进程不可用时用 `ProviderUnavailableError`。
外部错误转换保留 cause，网络测试失败不能记成成功的零行结果。

前复权和后复权接口没有在日线结果中给出可核实的复权因子快照日期。
请求结束日期、本地抓取日期和因子生效日期均不能代替该快照日期，故 M1 拒绝 QFQ/HFQ。
官方文档亦说明前复权历史值会随权益事件变化，且可能出现负值。

## 超时、重试与导入边界

固定版本的
[`utils/context.py`](https://github.com/akfamily/akshare/blob/1aef113ff143df4802a61e33ea2e3933839595e7/akshare/utils/context.py)
默认连接/读取超时为 `(10, 60)` 秒，`set_timeout` 修改的是进程全局单例。
读取超时衡量两次接收数据的最大间隔，不是整个请求的总耗时；临时设置后恢复也不能消除
同进程并发修改的竞争。

[`utils/http.py` 第 100–138 行](https://github.com/akfamily/akshare/blob/1aef113ff143df4802a61e33ea2e3933839595e7/akshare/utils/http.py#L100)
把该配置传给 `requests.request`。普通 `get` 不自动调用重试封装或
`raise_for_status`；当前历史日线只有一次内部请求，因此配置会覆盖这一次请求，
但仍不能作为整次调用的总截止时间。

M1 在独立 Python 工作进程中加载 AKShare、设置网络超时并执行请求，父进程另设总截止时间。
这样导入和请求都被总耗时上限覆盖，也不会改变调用方进程中的 AKShare 全局网络设置。
默认一次尝试；显式配置的有限重试仅适用于已识别的临时传输故障，不能用持续重试突破限流。
AKShare 官方 HTTP 源码明确识别东方财富临时限流；遇到限流应停止本轮访问并记录失败。
本工程模块导入不得请求网络、安装依赖或配置全局日志。

## 网络 smoke 的证券依据

已验证查询闭区间为 `2024-01-02` 至 `2024-01-05`，四只证券上市时间均早于该区间。
下列官方交易所公告或发行人资料确认证券代码、交易所和上市时间；这仅用于选定合理的
历史窗口，不能代替真实日线验证，也不证明该窗口每日均有成交。

| 请求证券 | 名称与板块 | 已核实上市时间 | 官方依据 |
| --- | --- | --- | --- |
| `600000.SH` | 浦发银行，上交所主板 A 股 | 1999-11-10 | [上交所公司概况](https://www.sse.com.cn/assortment/stock/list/info/company/index.shtml?COMPANY_CODE=600000)、[浦发银行官方简介](https://www.spdb.com.cn/today_s_spd/about_spd/implementation/)；[上交所股票列表](https://www.sse.com.cn/assortment/stock/home/)列示该公司 |
| `000001.SZ` | 平安银行，深交所主板 A 股 | 1991-04-03 | [发行人半年度报告（深交所托管）](https://disc.static.szse.cn/disc/disk03/finalpage/2026-08-15/c351dfd7-cc8c-4c32-8002-cd22f3576814.PDF)，公司简介及财务附注“一、银行的基本情况”；[巨潮官方公司要览](https://static.cninfo.com.cn/finalpage/enpage/000001_1.pdf)载明深交所主板 |
| `300750.SZ` | 宁德时代，深交所创业板 A 股 | 2018-06-11 | [深交所上市交易公告](https://www.szse.cn/disclosure/notice/company/t20180607_539221.html)、[深交所上市新闻](https://www.szse.cn/aboutus/trends/news/t20180611_539239.html) |
| `688981.SH` | 中芯国际，上交所科创板 A 股 | 2020-07-16 | [上交所上市交易公告](https://www.sse.com.cn/disclosure/announcement/listing/c/c_20200713_5152912.shtml)，上证公告（股票）〔2020〕85 号 |

这里没有把 `000001.SH` 当作平安银行，也没有把港股中芯国际代码用于 A 股请求。
网络 smoke 应逐只记录版本、请求窗口、实际身份、行数、单位和失败原因，设有限次尝试及
总截止时间。实际返回价格、金额、量及日期必须来自当次真实请求，不用人工样本替代。

## 离线样本与使用限制

`tests/fixtures/akshare_daily/` 仅存人工构造且显式标记 `is_synthetic: true` 的测试输入。
这些数值不代表证券实际行情，也不是从上游复制的响应。单元测试通过只能证明转换行为；
真实连通性、上游历史完整性、跨源一致性和未来可用性不能由这些测试推出。

2026-11-11的真实 smoke 中，上述四只各返回 4 行，
均为 `is_synthetic=false`，原响应身份及规范化数据通过检查；首只重复请求的规范化
SHA-256 一致。无原始行情的摘要见 [validation/m1-live-smoke.json](validation/m1-live-smoke.json)。
这仅证明当时的小范围查询；尚未用独立权威行情逐行交叉核对，也没有证明全部 A 股历史完整性。

[AKShare MIT 许可证](https://github.com/akfamily/akshare/blob/1aef113ff143df4802a61e33ea2e3933839595e7/LICENSE)
授予软件使用、修改和分发权，要求保留版权及许可声明，并不保证行情数据本身可商业再分发。
[官方项目声明](https://pypi.org/project/akshare/1.20.37/#description)将所提供数据定位为
学术研究和参考用途，提示数据风险以及接口可能下线。本文未确认交易所或东财数据的商业
再分发授权。本阶段不发布原始真实行情、建立缓存或扩展到指标、模型、策略与交易。
