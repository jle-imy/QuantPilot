# M4 本地研究台设计

契约冻结：2026-11-13。默认合成数据，UI只读，核心仍标准库。真实数据许可未确认，
本轮不请求或保存真实行情，不把缓存存在或hash验证当作授权。

## 视觉与交互

视觉基调：浅色安静工作面、深色文字、青色操作强调，图表作为主视觉；红涨绿跌仅表达数值方向。
内容顺序：左侧来源/计算参数，主区来源与状态、价格成交量、MACD、RSI，最后原值与质量说明。
交互重点：参数提交明确重算，显示范围和叠加开关即时裁剪；Plotly缩放/悬浮、详情展开提供反馈，
不增加营销图片、装饰动画或卡片拼图。日期为ISO date，不转换UTC时间戳。

## 冻结的应用接口

`quantpilot.analysis_view`不依赖Streamlit/Plotly：

- `AnalysisSource(data: DailyBarsResult, provenance: InputProvenance=InputProvenance(),
  cache_state: CacheState|None=None, stale_reason: str|None=None)`不可变单一数据快照。
- `AnalysisView(source: AnalysisSource, indicators: tuple[IndicatorResult,...], quality: QualityReport)`：
  全历史输入和全历史指标，不存裁剪后的IndicatorResult；工厂验证日期、身份、hash和元信息一致。
- `build_view(source, requests: tuple[IndicatorRequest,...]) -> AnalysisView`纯计算。
- `AnalysisSession.resolve(source, requests) -> AnalysisView`会话内仅保留一个结果；完整数据、
  provenance和全部参数相同才重用数学结果；cache_state变化更新展示状态。没有磁盘结果缓存。
- `demo_source(sample: str = 'wave', history: DateRange|None=None) -> AnalysisSource`：
  wave/trend/flat三个确定性120条样本，每两自然日一条，自2024-01-01起；不是交易日历，
  000000.SH/SZ/BJ仅演示标识。history只选择计算输入；M0原样本不改。
- `read_cache_source(root: Path, identity: CacheIdentity, *, allow_stale: bool=False,
  max_age: timedelta=timedelta(days=1)) -> CacheLoad`：复用M2 inspect、无Provider、无写入。
  `CacheLoad(state: CacheState, source: AnalysisSource|None, message: str)`保留故障/空状态。

## 图表适配器契约（Sol A独占）

`quantpilot.ui.charts.build_charts(view, *, display_range: DateRange|None=None,
show_ma: bool=True, show_ema: bool=True) -> ChartBundle`，bundle有price/macd/rsi三个Plotly Figure，
price包含OHLC/成交量子图；缺少对应指标允许空图。先验证完整view，再用显式日期映射选行，
不重算指标。`detail_rows(view, *, display_range=None)`返回Decimal原文/日期/股数量文本及指标
原文，None保留未定义。只在图形适配边界转float，拒绝非有限、溢出、非零下溢为零及丢失OHLC
几何关系等不可展示情况；允许有限浮点近似并明确说明。connectgaps=False，零值保留。
显示区间不包含数据时是空图/空明细，绝不取另一段数据代替。

## 页面契约（Sol B独占）

`quantpilot.ui.app.main()`由包内app.py脚本调用；使用绝对包导入。
默认Synthetic Demo Mode，样本切换/计算历史/参数定义与显示窗口分别控制。
Streamlit session_state保留AnalysisSession；每次rerun重新检查明确缓存身份，修订变化自动失效。
缓存身份仅现有synthetic_identity/akshare_identity绑定，精确区间、NONE，不扫描目录。
AKShare缓存仅用户明确确认适用使用条件后可读；不提供获取/刷新按钮。MISS/STALE默认不绘制，
STALE需明确allow-stale且持续标识；CORRUPT/INCOMPATIBLE/UNAVAILABLE分别错误。
展示来源/证券/合成/复权/实际与请求范围/质量、输入hash、可用revision/observed_at；未知不伪造。
MA/EMA开关只影响绘图，四指标请求保持完整；参数表单提交才更换计算定义；MACD fast<slow。
显示原Decimal表、公式初始化说明、MACD柱值不乘2、RSI30/70仅参考、不输出买卖信号。
参数和数据错误友好显示，失败时不得保留上一证券的图表冒充当前结果。

## 启动和验证

主代理管理可选ui依赖及锁文件、包内启动入口、PowerShell启动脚本、应用契约和共享配置。
启动只监听127.0.0.1、关闭遥测/自动浏览器/文件监视；不关闭XSRF/CORS安全保护。
不引用CDN、外部字体或图片。真实浏览器观察本地网络、图形、调参、裁剪和错误状态，独立于
Streamlit AppTest；验收后关闭测试服务。截图只含合成数据。

## 依赖依据与实际选择

2026-11-13核查[Streamlit PyPI](https://pypi.org/project/streamlit/1.67.0/)
（Python>=3.11）及[Plotly PyPI](https://pypi.org/project/plotly/7.1.0/)（Python>=3.8），
并通过官方PyPI实际解析、下载及安装。选择1.67.0/7.1.0，35项完整依赖锁定在requirements-ui.lock，
已有dev/market版本作为解析约束且安装前后未变。核心无第三方依赖，UI extra不反向进入核心。
API依据：[st.plotly_chart](https://docs.streamlit.io/develop/api-reference/charts/st.plotly_chart)、
[AppTest](https://docs.streamlit.io/develop/api-reference/app-testing/st.testing.v1.apptest)、
[配置](https://docs.streamlit.io/develop/api-reference/configuration/config.toml)、
[Plotly K线](https://plotly.com/python/candlestick-charts/)。没有采用示例中的外部行情下载。

## 手动复验步骤

1. 安装开发/market/UI三份锁及项目包，运行scripts/check.ps1；本机沙箱若阻塞asyncio回环，
   须经工具审批使用允许回环的环境，不修改系统网络/事件循环来绕过限制。
2. 执行scripts/run-ui.ps1 -Port 8765；端口占用时改用明确空闲端口，浏览器访问终端地址。
3. 默认wave应120条合成观测。检查价格和股成交量、MA/EMA、MACD零轴、RSI30/70参考线。
4. 提交MA7、EMA和MACD的sma种子：MA首有效索引6，EMA11，DIF25，Signal/柱33；None留空。
5. 显示开始改2024-07-01：29条显示，但计算历史仍120条；重叠日期值必须与原图一致。
6. flat样本：close全20，MACD合法零保留，RSI前14条None、之后50。演示日期不是交易日历。
7. 输入无效日期、fast>=slow后应无旧图；修正后参数/日期与当前结果一致。
8. 只读缓存模式使用明确synthetic-fixture临时测试目录和600000.SH/2024-01-02～05；
   缺失身份MISS不建目录，旧数据默认空且显式允许后持续STALE，损坏为CORRUPT不修复。
9. 检查浏览器console/network；应只有本机页面与本地资源。打开原值表和质量/来源明细核对。
10. 桌面1440×1000和1100×800检查图例/坐标；关闭浏览器、Ctrl+C关闭服务，核对缓存hash/mtime。

本轮实际截图、数字对比和限制见M4_REPORT。AppTest有18项，独立于真实浏览器结果。
叠加开关会重绘并重置Plotly缩放；输入参数表单需提交，未提交草稿不等于生效参数。
