# 架构与扩展边界

## 当前分层

QuantPilot 核心是 Python 3.11 标准库包，M1 通过可选 market 依赖增加真实日线请求。
CLI 负责组织应用动作；核心模块各自完成配置、日志、环境检查和错误表达；
数据契约是不同数据源的稳定边界。AKShare 的 HTTP 客户端在隔离工作进程中加载；
没有数据库；M4增加可选的本地只读UI，M5增加可选的离线CPU研究模型。
M2 在标准契约外围组合缓存服务、JSON编解码、Windows本地存储与质量报告，不引入新依赖。
M3将纯指标契约、数值算法和统一计算与只读缓存桥接分层，保持核心标准库依赖。

```mermaid
flowchart TD
    CLI[CLI / python -m quantpilot] --> CONFIG[config: TOML 与路径验证]
    CLI --> LOG[logging: quantpilot 命名空间]
    CLI --> ENV[environment: 只读运行时诊断]
    LOG --> CONFIG
    CONFIG --> ERR[errors: 应用异常]
    LOG --> ERR
    CONFIG --> PATHS[paths: 无 I/O 的路径语法校验]
    LOG --> PATHS
    SYN[明确标识的 Synthetic Provider] --> CONTRACT[data.contracts: 不可变日线模型 / Protocol]
    CONTRACT --> ERR
    SYN --> ERR
    CLI --> ADAPTER[AkshareDailyBarsProvider]
    CLI --> CACHE_SERVICE[CachedDailyBarsService / 显式模式]
    CACHE_SERVICE --> STORE[LocalDailyBarsCache / CAS与字节锁]
    STORE --> CODEC[版本化JSON / 完整性校验]
    CODEC --> CONTRACT
    CACHE_SERVICE --> ADAPTER
    CACHE_SERVICE --> QUALITY[质量重验 / 警示与修订差异]
    QUALITY --> CONTRACT
    CLI --> IND_SERVICE[只读指标应用桥接]
    IND_SERVICE --> STORE
    IND_SERVICE --> IND_ENGINE[纯指标engine / 元信息与日期对齐]
    IND_ENGINE --> IND_CONTRACT[指标请求 / 结果契约]
    IND_ENGINE --> ALGORITHMS[MA / EMA / MACD / Wilder RSI]
    IND_ENGINE --> QUALITY
    ALGORITHMS --> PRECISION[固定局部Decimal上下文]
    ADAPTER --> WORKER[隔离 Python 进程 / 总截止时间]
    WORKER --> AK[AKShare / 单次 HTTP 响应审计]
    ADAPTER --> CONVERT[纯字段与单位转换]
    CONVERT --> CONTRACT
```

`__init__.py` 只暴露版本，构建系统以此生成发行包版本；`__main__.py` 转到 CLI。
核心模块不导入 CLI。`data.contracts` 不导入具体 Provider，不依赖 pandas，
从而允许后续适配器、指标和界面各自演进。导入包不联网、不创建目录、不配置 root logger。
目前 `data/__init__.py` 为方便使用重导出合成 Provider，因此导入数据子包也会加载固定
样本；这没有 I/O。将来真实适配器不得因公共重导出而在导入时触发网络或重型依赖。
`paths.py` 不依赖其他业务模块；配置和日志分别将它的 ValueError 转换为自己的应用异常。
相对配置文件的显式 base_dir 会先验证，绝对配置文件不依赖不相关的 base_dir。

## 配置与日志流

1. 用户选择 CLI `--config` 或 `QUANTPILOT_CONFIG`，未提供时用默认值。
2. `load_config` 读取 UTF-8/BOM TOML 并验证未知字段、类型、路径和日志级别。
3. 相对路径在配置文件目录下解析；没有配置文件时在明确的 base_dir/cwd 下解析。
4. 返回不可变 `AppConfig`。加载和展示不创建目录，不验证目标盘的未来可写性。
5. `check` 显式配置 stderr 日志；启用文件日志时才创建日志目录、打开 UTF-8 日志。
6. CLI 把预期错误转为简明 stderr；输入/验证错误退出 2，行情获取/依赖失败退出 3。
   跨进程 cause 保留固定映射的安全原因，不传递可能带凭证的第三方异常文本。

日志只替换本模块拥有的 handler，重复初始化不会重复输出；新目标初始化失败时旧配置可用。
初始化是应用启动操作，不承诺多线程同时重配置。M0 文件日志追加写，无轮转策略。

## 数据流与 M1 接口

当前流程：已验证的 `DailyBarsRequest` → Provider → 来源字段/单位转换 →
`OHLCVBar` → `DailyBarsResult` 约束验证 → 后续质量层与缓存。
固定 Synthetic Provider 继续用于离线样本；真实 AKShare Provider 使用相同协议，
不会回退到 Synthetic。真实服务可用性取决于网络和来源，验收状态见 M1_REPORT。

证券使用显式 `CODE.MARKET`；日期为不带时间的 `date`；价额为 `Decimal`，
成交量为整数股。结果包含请求、来源、合成标识、复权快照元数据，明细见
[DATA_CONTRACT.md](DATA_CONTRACT.md)。数据错误和获取失败不能混同于成功的空数据。

M1 固定 AKShare 1.20.37 / 东方财富 `stock_zh_a_hist`，只接受不复权日线。
父进程用 `subprocess.run(timeout=...)` 覆盖导入和请求总耗时，超时终止并回收工作进程。
工作进程临时审计 AKShare 实际调用的 HTTP GET，核对状态、业务 rc、code/market 和条数；
AKShare 的请求代码回填列不能代替该审计。设置全局网络 timeout 只发生在工作进程中。
每次至多一次 HTTP 调用；父进程默认一次尝试，最大三次，退避 0.25/0.5 秒。
403/429/AKShare 临时访问限制、证书/代理问题及数据错误不重试，清晰失败。

手精确乘 100 转整数股，金额为人民币元；价格保留 AKShare 已解析精度。
先验证所有行再按闭区间过滤，拒绝乱序/重复/坏行；仅带成功状态和身份的结构化空结果合法。
`RawDailyBars` 是适配边界对象，不改变公共请求/结果契约。market 依赖不在模块导入时加载。
QFQ/HFQ 的因子快照证据不足，明确拒绝，不能填入猜测日期。
未来 pandas 转换在适配/特征边界进行，不让 DataFrame 成为整个系统的隐含契约。

## 已实现与后续模块

| 阶段 | 模块与依赖方向 | 约束 |
| --- | --- | --- |
| M1 | `data/providers/akshare.py` → 数据契约 | 超时、限流、异常转换；网络测试与离线测试分离 |
| M2 | cache服务 → cache存储/codec → 数据契约；quality → 数据契约 | exact-request，UUID修订CAS、Windows锁、原子替换，显式离线/刷新/回退，无自动修复损坏 |
| M3 | `indicators.engine` → 标准数据/质量重验 + 纯算法/契约 | 不依赖Provider或缓存；按观测窗口、明确warm-up、固定精度及严格前缀不变性 |
| M4 | `ui` → 应用服务 → 数据/指标 | Streamlit/Plotly 只在该阶段引入，UI 不直连数据源 |
| 后续 | 模型/研究报告 → 可重现特征与评估 | 另立验收，不在 M0/M1 偷渡训练或交易 |

尚未实现的模型模块不预建空目录。日志和缓存按需创建并由Git忽略，指标结果不持久化。

## 质量与兼容性

src-layout 配合安装后的子进程测试，避免从仓库根目录误导入源码造成假通过。
日常验收使用 Ruff lint/format、mypy strict、pytest、pip check；发布验证由
`scripts/check-package.ps1` 从 sdist 构建 wheel，再在独立环境/隔离模式运行。
本机验证为 Windows x64 / Python 3.11；其他操作系统没有实际验收记录。

## M2 缓存边界

CacheIdentity先冻结来源、Provider/适配器/归一化版本、证券、精确区间、复权快照和合成标识。
key只使用规范化身份的SHA-256。JSON envelope以Decimal文本保存价额，身份/单位/观测时间/
修订及bars全部进入内容hash；读取后深层重建契约，hash不替代数据验证，也不是真实性认证。
详见CACHE_FORMAT。公共M1请求/结果不变，AKShare实现和支持范围不变。

存储只处理已验证模型，不调用Provider。每键持久锁文件以Windows非阻塞字节锁协调所有写入，
锁内重读并比较expected_revision。temp写完flush/fsync和读回验证后replace；不会先删除旧文件。
读者只接受完整旧版或新版，Windows禁止删除共享的读句柄可能让替换失败，旧文件继续可用。
不承诺断电耐久、网络盘、多主机协调或敌对进程路径竞态防御。只操作明确cache root。

服务层统一策略：cache-only完全离线，prefer-cache命中不重复获取，refresh需明确允许。
损坏/不兼容/不可访问不转MISS；刷新失败不写缓存；非空变空默认拒绝。
stale-if-error只对Provider获取失败生效，不隐藏验证、写入和CAS冲突。慢读和慢失败之后
重新取时计算新鲜度，避免跨TTL后仍报HIT；未来观测标STALE并拒绝覆盖。
输出含origin、revision、observed_at、refresh_error、quality和changes；不宣称旧值是最新值。

quality对排序/重复/OHLC/Decimal/身份等硬约束深层验证，对零量/缺额给警示，对缺交易日历、
证券状态、独立权威核验和历史可得性给unknowns。compare只描述增删改，不填补/合并/修正数据。
保留previous_revision链接及当次差异报告，没有历史版本归档。M2不提供跨区间拼接。

## M3 纯计算与时间边界

IndicatorRequest绑定指标名称、参数类型、价格列、计算版本和精度策略；DailyBarsResult表达证券/
范围/来源/复权身份。engine先深层重验，不排序或修复输入，再按原日期输出不可变IndicatorResult。
IndicatorSeries仅允许前导None，长度、名称、warm-up形状及RSI范围均受契约约束。

算法采用明确的新建Decimal Context，不继承调用方的精度、指数或trap/flag。MA逐窗口求和，
EMA明确FIRST/SMA两种种子，MACD对有效DIF计算signal，RSI用Wilder平滑及固定零分母约定。
纯层不读写文件、不构造真实Provider；应用层calculate_cached重新验证CacheRecord及hash，
再传递实际修订信息。CLI仅选择合成样本或cache-only，没有隐式刷新路径。

input_hash覆盖实际标准输入及版本标识；source_content_hash单独表达可用的源envelope hash。
未知revision/observed_at保留None，不推断历史可得性。不同输入起点可改变初始化，但同一起点
追加未来记录不能改变已有输出；独立Fraction闭式参考与严格前缀比较分别验证数值和因果性。
M4应使用既有日期和None掩码绘图，不在图表层重新排序、补价、填零或改变复权定义。

## M4 本地只读研究台

依赖流：Streamlit页面 → Plotly图形适配 / AnalysisSession → AnalysisView → M3引擎、M2只读检查。
应用层analysis_view保持标准库；ui模块才依赖可选Streamlit/Plotly，核心CLI不导入UI。
AnalysisSource保存完整DailyBarsResult、可用provenance与cache_state；AnalysisView保存全历史指标和
实际质量报告，重验日期、请求、来源、合成、复权、输入hash、修订一致性；不接收混合证券结果。
hash只证明内容一致，不认证指标数学或行情来源，数学仍由M3引擎及独立参考测试保证。

AnalysisSession仅保存一个会话快照，以完整输入hash（含Decimal原文尺度）、provenance和全部请求
比较重用数学输出；每次仍重验模型和质量。状态变化单独更新，不因TTL过期复用旧HIT标签。
read_cache_source每次构建无Provider的M2服务，inspect一次精确身份，保留MISS/STALE及故障状态；
读取并复核记录，不调用get的刷新分支，不扫描目录。显式允许旧数据才向页面返回STALE source。

图形边界先验证全视图，再用显式date→value映射裁剪；Decimal到float只有有限近似，拒绝非有限、
溢出、非零下溢成零和OHLC不等关系坍缩。原值明细与hover保留文本，None不补0、不跨None连线。
价格/股成交量子图、MACD和RSI独立轴，date用ISO原日期，不作UTC转换或补真实交易日历。
页面参数form提交改变定义，显示区间和MA/EMA开关不改变数学结果；失败先清当前成功视图。
无效参数或输入恢复时重新建立被Streamlit回收的显示日期，并保持已提交参数与控件一致。

包内launcher通过自身文件定位app.py，监听127.0.0.1并显式关闭遥测/文件监视，保留CORS/XSRF。
不依赖仓库当前目录查找源码，不在导入时启动服务。启动脚本使用项目解释器，独立wheel有console入口。
已验证Windows3.11及两种桌面尺寸；框架在连接关闭时可能打印Windows asyncio reset诊断，见M4报告。

## M5 合成机器学习研究

research.contracts/synthetic/dataset/splits使用标准库及M3纯引擎；不依赖UI、Provider或磁盘缓存。
ResearchSource只接收明确synthetic/NONE输入；完整历史一次生成因果特征与同证券未来标签。
ResearchDataset不可变，manifest绑定所有来源、原始输入hash、provenance、特征/标签版本；
audit_dataset重建数值而非仅相信外部列名/可得时间。所有输出带合成声明，历史可得性未知。

共同日期扩展切分构造ResearchFold/TrainingBatch，标签严格早于fit_cutoff才能训练，评价标签
不超过各自区间。每折重新拟合均值填补；fit_model只接收训练批，predict只接收特征。
零和均值模型完全标准库；LightGBM在显式fit时延迟导入，固定CPU资源，模型字符串冻结，
预测临时重建Booster，不共享可变模型，不加载任意外部pickle。

runner固定配置先验证折后最终test，无选择/早停路径；ResearchRunSummary保存不可变规范JSON，
run_id覆盖完整记录，as_dict返回脱离内部状态的副本。每折training/model hash与完整dataset_hash
分离，未来未用输入追加不改变已有模型。JSON含全部OOS预测、比较和未知项，不只保留最好分数。
模块CLI与独立console入口默认仅合成基线，输出stdout不自动持久化；实验脚本显式写唯一.tools目录。
ML锁不改变原依赖；发行检查先无ML再实际可选ML最后UI，验证扩展不会反向污染核心依赖。

## M6 事件模拟与证据重建

backtest.contracts定义合成时钟、成本/风险、Order/Fill/Ledger；execution保持纯函数，price_terms同时
用于提交已知收盘估计和实际开盘成交。策略只得到当前证券历史前缀、账本快照、已知标记和当前预测。
engine按日推进TRAIN→OPEN→FILL→CLOSE→PREDICT→DECIDE→SUBMIT→MARK，最终余单到期。
开盘先发布所有证券报价，再按订单序号竞争共享现金；收盘按证券排序决策，没有未来数组接口。

research.verification对M5原摘要按dataset/plan/configs实际重放；predictions.ResearchReplay在模拟训练
阶段按fold拟合严格可得标签，PREDICT发布因果特征预测。研究结果和执行来源精确绑定，不加载未知模型文件。
全局input/research hash和逐事件known_prefix/training/model身份分开，未来追加不会倒改历史事件。

audit模块不导入运行时engine（仅TYPE_CHECKING），避免循环依赖。它严格解码八类事件，并根据观测、
决策、配置、研究身份重建订单转换、成交、账本和估值。与规范日志及所有输出事实逐条对照，
event_hash和research_events副本仅补充完整性检查。账本算法另由独立Fraction测试验算，不能把重复调用
同一算法称为独立数学证明。内部一致性不等于外部源真实性；自定义Python策略不是隔离安全沙箱。

CLI/scenarios仅生成合成输入并输出JSON，核心不依赖Provider/缓存/UI，不新增运行依赖；LightGBM仍可选。
check-package从sdist构建wheel，在无可选库和安装可选库后分别验证真实API/CLI及旧UI入口。

## M7 可得信息与可选适配

information.contracts定义来源/许可、多重时间、不可变版本、证券映射、转载和转写时钟。
store保存有界内存接收日志，入口深验；as-of仅返回当时最新已知版本及已知关系。
sentiment与aggregate只处理可见快照，窗口锚为首接收，修订/重传不刷新旧消息年龄。
无事件、未知、合法零、冲突、未收到正文、撤回分别编码；纯规则没有网络或模型服务。

information.research依赖M5公开审计/切分，不修改M5七列FeatureSpec；新增独立14列矩阵和折契约。
每行有明确决策时刻、快照hash、使用事件ID、计数和规则身份。训练hash不包括未用未来消息/来源。
information.clock将日期DECIDE显式映射到UTC+08:00 16:00；strategy只给原engine返回Intent。
信息审计重新运行给定合成来源和冻结策略，补充M6轨迹/账本审计；两者不能证明真实来源真实性。

依赖方向为information适配→research/backtest公共API，旧research/backtest不导入information。
contracts复用既有标准库JSON/hash工具，没有引入Provider/UI/ML依赖或循环导入。
CLI只生成内存样本并写stdout；独立实验脚本仅显式新.tools目录可写，拒绝覆盖。
发行检查在最小环境验证模块/console四个入口，再运行既有market/UI/ML检查；不新增依赖。

## M8 同样本特征融合

fusion.contracts定义三个独立封闭ModelFeatureSchema、FeatureVector和FusionTrainingBatch，
旧M5七列契约保持；依赖方向fusion→information/research/indicators，不反向修改旧模型入口。
dataset先从原价格输入和M7日志重建完整矩阵，保留接收时刻、使用事件版本、已知关系及来源证据。
M7完整快照hash继续追溯全局输入，M8训练身份只绑定选定模式实际训练行和相关证据。

共同M5时间折统一purge/排除，不因事件稀疏给不同组不同样本。训练标签严格早于cutoff；
原生模型边界复用锁定LightGBM参数，训练专属均值/全缺失标记与逐行missing位绑定schema及折hash。
三组CPU模型与共同零/历史均值基线逐折预测同一列表；验证合并预测后统计，最后单次最终test。
不训练原始文本，不加载外部模型，不把M8摘要自动转订单，原M6/M4入口和依赖保持。

audit_ablation重建来源/折/预处理并重预测冻结模型，核对每条记录及汇总，避免只看hash或分数。
这是内部一致性审计，不认证任意native文本的训练来历；可信本地fit/run为支持的生产路径。
CLI默认schema，run明确选择models，实验脚本固定十场景并显式写新.tools目录；原始模型文本不落盘。
资源采样与确定性run_id分离；完整实验JSON在本地，精选的合成指标和hash作为可追溯文档证据。

## M9 显式治理适配层

governance.contracts定义来源完整身份、资产分类、十用途和三态决定；sources负责内存政策历史与
权利/身份/用途证据，temporal负责独立时点及修订链，retention负责期限、纯预览与隔离合成删除演练。
gate组合来源、精确快照、当前保留条款和历史时点，lineage保存有界DAG及来源限制。
adapters在调用旧M2/M5/M6/M7/M8公开API前准入，逐bar和逐receipt绑定实际内容，旧模块不反向导入治理。
真实研究仍由旧合成边界拒绝；没有Provider、账户、网络获取或缓存扫描通道。

```mermaid
flowchart LR
    CLI[M9 JSON CLI] --> DEMO[自编合成样本]
    DEMO --> ADAPTER[严格适配器]
    ADAPTER --> GATE[用途 / 身份 / 保留 / 历史时点]
    GATE --> SOURCE[来源与条款证据]
    GATE --> SNAP[接收与修订快照]
    GATE --> RETAIN[保留政策]
    ADAPTER --> OLD[原M2/M5/M6/M7/M8公开API]
    ADAPTER --> LINEAGE[原始快照 → 特征 → 数据集 → 折 → 模型 → 预测]
```

许可as_of与历史historical_at分离，RECEIPT即时记录和IMPORT当前导入不会混同。
封存可以发生在真实接收日志之后；处理available_at可以晚于received_at，均不能提前使用。
原文与派生权限分开，模型实际训练祖先需要TRAIN，只有预测输入的来源不被误标为训练输入。
训练投影不绑定全未来数据集；完整数据集仍有完整hash。内部一致性不能认证外部权利或native训练事实。
当前登记不持久化，删除执行只针对函数自产的唯一临时目录；不实现真实删除、权利数据库或自动撤销通知。
