# QuantPilot M4 验收报告

日期：2026-11-13，Asia/Shanghai。项目 QuantPilot，包版本0.1.0。
基线feature/m3-technical-indicators@3f1bb35；开发分支feature/m4-visualization。

## 结论与实际范围

**M4本地只读研究台在本轮合成数据、Windows桌面范围内验收通过。**
实际交付Streamlit页面、Plotly K线/股成交量、MA/EMA、MACD、Wilder RSI、表单参数、
独立显示范围、长序列合成演示、明确身份的只读缓存模式、质量/来源/原Decimal明细。
722项完整门禁通过，独立发行安装和HTTP启动通过，真实浏览器渲染/操作已完成并留存截图。
不把AppTest当作浏览器，不把合成缓存测试当作真实行情授权或真实缓存验收。

没有实现机器学习、预测、回测、交易信号、下单、实时行情、批量扫描、云端部署或指标持久化。
本轮没有新增真实行情请求/落盘。真实缓存许可、历史可得性、跨平台/手机浏览器未验证。
关闭浏览器时观察到Windows asyncio连接重置诊断；服务已退出且端口释放，详见限制。

## 架构与依赖

数据/缓存/指标 → 标准库AnalysisView应用服务 → Plotly适配器 → Streamlit页面。
核心CLI不依赖UI，UI不直连Provider、不实现第二套公式、不写缓存。包内launcher按自身路径
定位app.py，提供quantpilot-ui及python -m quantpilot.ui.launcher；项目scripts/run-ui.ps1
使用.venv解释器。默认端口8501可改，本轮浏览器实测8765，仅监听127.0.0.1。
遥测和文件监视关闭，CORS/XSRF保留；更改源码需重启，不自动打开外部服务。

| 项目 | 实际选择/证据 |
| --- | --- |
| Python | 3.11.18；doctor正常；原M3工作区干净，无其他运行在写入 |
| Streamlit / Plotly | 1.67.0 / 7.1.0，官方PyPI元数据支持Python3.11，实际下载安装 |
| ui extra | 固定两项直接依赖；缺UI时核心API/CLI继续可用，UI入口返回2并说明安装 |
| requirements-ui.lock | Windows x64/CPython3.11完整35分发包及wheel SHA-256，只接受二进制包 |
| 既有依赖 | 原dev/market两份锁未修改；解析约束已有版本，安装前后所有既有分发版本未变 |
| 本地wheelhouse | .tools/m4-wheelhouse；仅项目.venv安装，不改全局Python |

官方文档依据和布局见[UI_DESIGN.md](UI_DESIGN.md)。Plotly未提供类型标记，仅其两个导入
使用精确import-untyped忽略；整个生产源码仍通过mypy strict，没有全局ignore_missing_imports。

## AnalysisView、历史与修订

AnalysisSource不可变地保存完整DailyBarsResult、InputProvenance、cache_state/stale_reason。
AnalysisView包含完整IndicatorResult元组与实际QualityReport，重验嵌套契约、日期、请求区间、
证券/来源/合成/复权、输入hash和provenance一致性；每种指标仅一组定义。未知时间/修订不伪造。
来源hash不认证金融数据真实性，视图结构验证不代替M3数学参考测试。

build_view调用既有M3 calculate_many，始终计算完整选定历史。AnalysisSession只保留当前会话
一个结果；完整输入hash、provenance和所有请求相同才复用数学结果。hash保留Decimal原文尺度，
因此数值相等但文本精度改变也会失效。状态/新鲜度更新不沿用旧HIT，纯展示开关不调用计算。
每次模型重验和图形构造仍执行，不声称没有任何rerun开销。

图表先验证全历史，再按显式date映射选择显示行，不能因两个数组等长就假定对应。
显示裁剪不构造违反warm-up契约的截断IndicatorResult、不重设EMA/RSI种子。
改变计算历史起点会重新初始化；改变显示起点仅影响图形/明细，日期本身不作UTC瞬时转换。

## 合成与缓存行为

wave/trend/flat各120条确定性样本，从2024-01-01至2024-08-26每两自然日一条。
整数分和固定Decimal上下文生成合法OHLC/股数量，日期升序唯一；成交额留未知，不用close乘量伪造。
000000.SH/SZ/BJ仅为演示标识，不指向真实证券。刻意保留一条零量和缺成交额警示；
每两天是演示日期规则而非交易日历。M0/M1/M2/M3原Synthetic Provider的三条样本完全未改。

只读缓存复用M2 LocalDailyBarsCache与无Provider的CachedDailyBarsService.inspect。
用户填写明确绝对目录及synthetic-fixture/akshare-eastmoney绑定、证券和精确日期，当前UI仅NONE。
不扫描未知文件、不拼接用户证券路径、不执行refresh，不保存新行情或指标。

| 状态 | 页面行为 |
| --- | --- |
| HIT | 展示已验证记录、实际revision/observed_at及质量 |
| MISS | 明确空态，无自动请求，无创建缓存目录 |
| STALE | 默认无图；仅显式允许后展示，持续STALE标识，未来观测也不当作最新 |
| CORRUPT / INCOMPATIBLE / UNAVAILABLE | 明确错误，无旧证券图冒充当前结果，无删除、修复或联网 |

每次rerun重新读状态及修订；损坏/新修订/跨TTL自动反映。用户确认AKShare已有缓存的使用条件
是UI操作前提，不证明授权；本轮仅人工缓存验证，授权仍按[M2_DATA_USE.md](M2_DATA_USE.md)。
observed_at表示本地观测，不是历史当时可得、复权快照或许可保留期。

## 图形精度与交互

三个Figure：价格/成交量上下子图、MACD独立图、RSI独立图。OHLC字段映射、股单位、
原date顺序保留；MA/EMA叠加可开关。MACD柱=DIF−Signal不乘2，零轴及正负色清楚；
RSI范围0～100、30/70参考线，无交易信号。FIRST与SMA可分别调整EMA/MACD种子。
指标周期范围1～500（MACD fast<slow）；参数表单提交生效。错误后恢复不会丢失已提交定义。

仅图形边界将Decimal/整数转float，显式拒绝非有限、溢出、非零下溢为0及OHLC关系坍缩。
有限近似可显示，hover和表格保留原Decimal文本；无量价缓存回写。None保留null、connectgaps=False，
合法0不会被当作缺失。缺日不填价格，不推断停牌或交易日历。明细可独立展示有限极端Decimal原文，
但页面图形转换失败会报错而非绘制失真图。样本不足明确保留warm-up，空输入/空显示范围有说明。

## 自动化与发行验收

| 门禁 | 实际结果 |
| --- | --- |
| M3基线重跑 | 660 passed，0失败/跳过，29.03秒；Python/doctor正常 |
| 最终scripts/check.ps1 | **722 passed，0失败/跳过，49.73秒** |
| 原回归保留 | 原660项测试未修改；新增应用层25、图表19、页面AppTest18 |
| Ruff lint/format | 通过，83文件格式检查 |
| mypy strict | 通过，36个生产源码文件 |
| pip check | 通过，无既有依赖升级 |
| sdist→wheel | 成功；新venv最小安装、site-packages定位、py.typed、两种核心CLI/API通过 |
| 无UI环境 | 标准库AnalysisView/demo、原指标/缓存及CLI通过；UI缺依赖返回2 |
| 可选安装 | 本地26项market锁与35项UI锁安装；实际AKShare导入/worker、ui extra元数据及入口通过，无真实请求 |
| UI安装验证 | 安装包AppTest三图和显示裁剪通过；独立服务HTTP health 200/ok，端口63023；probe结束停止服务 |
| 源码一致 | wheel内36个Python源文件与最终源码逐字节一致 |

日志：[完整门禁](validation/m4-checks.txt)、[发行验证](validation/m4-package.txt)、
[产物摘要](validation/m4-artifacts.json)。发行目录.tools/package-check-301984ba8e4c4225846a5b5b03bd40c2。
wheel66,592 bytes，SHA-256 `05840e78137dc46f3cfc32ed82e5da9c9bc74ba9c89e5e75ce4b68ad302f3a85`。
产物在最后文档收尾前构建，不宣称sdist含本报告最终文本；构建物/环境/缓存不入Git。

AppTest使用真实引擎、真实临时缓存及Streamlit官方测试工具；仅用于控制时钟或计数计算调用的
窄测试替身，不Mock掉核心集成。覆盖参数/种子/样本、显示裁剪/开关复用、输入失败与恢复、
MISS/STALE/损坏/不兼容/不可访问、revision和TTL重新读取。未用skip掩盖UI依赖缺失。

## 实际浏览器验收与证据

使用真实Playwright浏览器访问本机服务，不是静态HTML或AppTest截图。
主代理实际观察截图、DOM渲染的Plotly数据和交互结果：

| 操作 | 观察结果 |
| --- | --- |
| 默认wave | 120条，3个Figure实际渲染；OHLC、量、两条叠加线、MACD和RSI可见 |
| MA5→7，EMA/MACD FIRST→SMA | MA首次有效6，EMA11，DIF25，Signal/柱33；None没有回填 |
| 显示开始2024-07-01 | 29条显示，八条图形序列在每个重叠date上的值/customdata与全历史相同 |
| 关闭MA | 价格图由4条trace变3条；其他图保留 |
| 无效历史日期→修正 | 错误态无旧图，恢复MA控件7且图形首有效6 |
| 切换flat | 标识切换000000.BJ；MACD全0，RSI前14条None、其后全50 |
| MISS | 0图、明确未命中、不创建目录 |
| STALE | 未允许时0图；允许后3图，黄色STALE警示和源状态持续存在 |
| CORRUPT | 0图、明确错误，损坏文件保留 |
| 缓存副作用 | 三组人工验收文件全部SHA-256和mtime未变，MISS目录未创建 |
| 桌面尺寸 | 1440×1000及1100×800实际观察；窄尺寸main无横向溢出，图宽630 |
| console/network | 交互时0错误/0警告；保存的131条HTTP资源请求均127.0.0.1，无外部资源观察 |
| 停止 | 关闭浏览器、Ctrl+C输出Stopping；随后无项目Python进程，8765端口不再可连接 |

截图：[默认页面](validation/m4-default.png)、[价格和量](validation/m4-price-volume.png)、
[参数修改](validation/m4-parameters.png)、[MACD/RSI](validation/m4-macd-rsi.png)、
[MISS](validation/m4-cache-miss.png)、[STALE](validation/m4-cache-stale.png)、
[损坏错误](validation/m4-cache-corrupt.png)、[较窄桌面](validation/m4-compact-flat.png)。
数值证据：[参数前后与裁剪](validation/m4-browser-values.txt)；
[console](validation/m4-browser-console.txt)、[network](validation/m4-browser-network.txt)、
[服务与关闭诊断](validation/m4-service.txt)。部分早期截图保留了样式精简前的标题尺寸，数学及状态语义相同。
没有未完成的本轮桌面人工视觉检查；手机、其他浏览器/操作系统和真实缓存视觉检查未执行。

## 缺陷、环境问题与协作

Sol A（m4_charts，gpt-6.1-sol/medium）独占charts.py及19项测试；三图、日期映射、原值和
浮点边界实现后实际pytest/mypy/Ruff通过，并只读复核应用/页面的来源及只读边界。
Sol B（m4_page，同配置）独占app.py及18项AppTest，完成页面、状态/故障交互及恢复修复。
同时最多2个子代理。主代理先冻结契约，负责analysis_view、依赖/锁、启动/打包、25项应用测试、
集成、实际文件审查、完整门禁、浏览器、文档和Git。主会话模型/推理档/速度均**未验证**，没有更改设置。

发现并处理：

- 原AppTest在未提交form草稿时强制rerun丢弃草稿，测试改为模拟真实编辑后提交，浏览器已核实参数生效。
- 非法参数隐藏显示日期后Streamlit回收widget state，恢复时日期为空；改为缺key时重建当前历史日期。
- 来源/日期异常先于form渲染会丢失控件而保留旧请求；将错误延后展示，保持参数与来源控件，新增恢复测试。
- 缓存比较不能只用Decimal相等：应用使用保留文本尺度的完整hash防止复用错误provenance。
- sandbox TEMP花括号触发setuptools变量替换错误，使用项目临时目录完成editable安装。
- Windows受限沙箱asyncio socketpair卡在accept，已定位堆栈；只清理本轮8个已识别进程，
  经工具审批运行回环所需测试/服务，没有修改网络或用替代渠道绕过限制。
- 追加浏览器验收曾被自动审批额度错误阻止（不是不安全判定）；原证据保留，后续用户更新权限并继续后，
  仍用同一浏览器工具完成复验，没有购买额度或绕过审批。

## 已知限制、验收清单与Git

Windows关闭浏览器时asyncio偶发WinError10054回调诊断，Ctrl+C退出码1；观察到服务停止且
无残留/缓存变更，不隐瞒为“日志无任何异常”。交互期间console无错误，关闭诊断留证；框架级
连接关闭日志优化暂未实施。Plotly重绘会重置缩放，UI仅NONE/两种既有绑定，不支持任意Provider
或跨区间拼接。TTL固定一天、允许旧数据显式开关；没有全市场性能或来源权威性保证。
未验证手机、跨平台、多用户部署；无数据授权/历史可得性证明。Streamlit框架菜单存在不表示已部署云端。

- [x] 原660项回归保留，pytest/Ruff/mypy/pip检查通过。
- [x] UI依赖隔离，独立wheel无UI核心和可选UI启动通过。
- [x] 默认离线Synthetic，K线/股量/MA/EMA/MACD/RSI可实际操作。
- [x] None/0、日期对齐、完整历史与显示裁剪、参数更新通过自动化和浏览器核对。
- [x] 来源/合成/复权/缓存状态清晰，故障不冒充成功，不获取真实行情、不破坏缓存。
- [x] 浏览器操作、截图、服务关闭和已知日志限制留证。
- [x] M4报告与M5规划准备齐全；M5尚未实现。

Git实现检查点：`5eb95fa feat: add offline visual research workspace`，16个明确文件，
审查实际源码、测试和暂存diff后本地提交。文档/验证证据检查点为
`docs: record M4 browser acceptance and M5 handoff`，用`git log -1 --oneline -- docs/M4_REPORT.md`
定位承载本报告的提交，不自引用尚未生成的hash。不推送、不合并main。
M0～M3历史、用户文件、环境和原有缓存保留；仅明确代码/文档/合成验收证据进入提交。
下一阶段从[NEXT_STEPS.md](NEXT_STEPS.md)恢复，以M5新指令为准，不自动训练或交易。
