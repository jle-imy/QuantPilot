# 开发日志

## 2026-11-11（Asia/Shanghai）M0

### 环境与仓库检查

- 确认根目录 `.`。起始仅 `.venv`，无 Git 仓库、代码、配置或 AGENTS。
- `py -0p` 未发现已注册解释器；PATH Python 与已有 `.venv` 为 3.10.9，venv 没有 pip。
- Git 为 2.51.0.windows.1，已有用户 Git 作者配置可用；没有用户未提交代码可覆盖。
- 已检查常见 Python/uv/Codex 目录，发现其他版本但没有 3.11，未降级目标。
- 默认沙箱网络无法连接本机代理，按工具审批下载 Astral Python 和 PyPI wheels，未改代理。
- 旧 `.venv` 完整改名为 `.venv.pre-m0-py310`。CPython 3.11.18 归档验哈希后解压到 `.tools`。
- 首次 ensurepip 因沙箱系统临时目录不可写失败；把当前进程的临时目录指向 `.tools/tmp`
  后完成。随后补齐标准 activation 脚本，仍优先直接使用解释器路径。

### Codex 与协作

- 采用 OpenAI Docs 技能查证官方配置文档，并检查本机 `codex-cli 0.150.1`。
- 项目 `.codex/config.toml` 原不存在；通过审批写入要求的四项 agents 设置，未更改顶层 model。
- 原生启动 `environment_tooling` 与 `data_contracts` 两个 Sol/medium 子代理；没有额外线程或远程推送。
- 主代理统一错误层和模型接口，按互斥文件范围分工；复用两名代理执行环境文档、审查和打包任务。
- CLI `features` 不支持 `--strict-config`，改用诊断与 app-server 配置读取进行核实。
  普通 doctor 的“config loaded”本身不足以证明项目层被应用，验证证据详见 `CODEX_CONFIG.md`。

### 实现与初轮验收

- 建立 src-layout、动态版本元数据、命令行入口、严格 TOML 加载、路径规则、应用日志和错误层。
- 建立不可变日线数据模型、显式市场与日期区间、Provider 协议、仅固定范围的合成样本。
- 固定 15 项开发工具/传递依赖的 wheel 哈希；离线安装并通过 pip check。
- editable 安装成功，控制台入口可运行；生产代码 mypy strict 通过。
- 初次 Ruff 发现一处 101 列格式问题；修复后第一次全仓 pytest 79 项通过。

### 独立审查与修复

- 绝对路径原本仍依赖 `Path.cwd()`：改为仅相对路径需要 cwd，并为失效 cwd 增加回归。
- Windows `NUL` 原可读为空配置：显式配置必须为普通文件，设备/保留路径提前拒绝。
- TOML 超长整数和深层嵌套原可产生裸 ValueError/RecursionError：统一转换为 ConfigurationError，
  CLI 返回 2，保留 cause，不显示 traceback。
- 文本读取会自动转换裸 CR：改为 bytes → UTF-8/BOM decode，保留 TOML 原始换行语义。
- Windows 非法目录名原在配置阶段漏检：增加保留名、非法字符、末尾点/空格和设备语法验证。
- 合成 Provider 非法请求原产生 AttributeError：改为 DataValidationError，补充请求/结果容器类型测试。
- 中间复验 88 项通过；最后契约补充后，全仓 92 项通过。没有删除失败测试或弱化断言。
- 检查脚本实测在 Ruff 失败时返回 1，并恢复 cwd、TEMP/TMP/TMPDIR；修复后完整门禁退出 0。

### Git 与交付

- 经审批初始化 `main`；检查暂存范围和 diff 后创建 `d35d960` 核心工程检查点。
- 后续文档、打包验收及最终报告提交记录见 `M0_REPORT.md` 与 `git log`。
- 主代理复跑独立打包验收：sdist 构建 wheel，离线安装到新 venv，确认从 site-packages
  导入、包含 py.typed 与数据子包、两个 CLI 入口和合成样本正常。
- 主代理再次完整执行门禁，92 项测试全部通过（0 失败/0 跳过）。
- 只读 app-server config/read 在正常审批后成功，确认四个 agents 键确实来自项目层，
  已保存脱敏结果；未改全局配置，也未声称当前聊天热加载已验证。
- PowerShell 7.6.9 完整脚本通过；Windows PowerShell 5.1.26100.9711 直接运行 doctor 通过，
  但 `-File` 被 AuthorizationManager 拒绝，未改变执行策略或绕过限制。
- 所有下载包、解释器、venv、临时日志、缓存和构建产物保持在被忽略目录内。
- 未安装未来阶段的大型依赖，未访问真实证券行情或交易账户，未执行远程推送。

最终状态及可重复命令统一记录在 [M0_REPORT.md](M0_REPORT.md)，避免把阶段性结果当作最终验收。

## 2026-11-11 08:00（Asia/Shanghai）一次性续跑

- 按要求读取 AGENTS、路线图、开发日志、接续文档与报告；起始为 `main@3205703`，
  工作区干净。聊天状态与进程检查未发现另一个正在改动项目的运行，没有取消任何运行。
- 主代理实际模型、推理档、速度模式均未验证；保持当前会话设置，未将 CLI 默认模型
  冒充实际执行模型。原生新启动 `resume_core_review` 和 `resume_contract_review`，
  显式模型参数为 `gpt-6.1-sol`、推理 `medium`，最多两个同时活动。
- 原始门禁复跑：92 项测试通过，Ruff、format、mypy、pip check 通过。
- 核心审查复现：相对配置文件可以借助未校验的盘符/根相对 base_dir 绕过路径规则；
  直接 AppConfig/文件日志也能接受 Windows NUL 或末尾点路径，造成丢弃日志或文件名别名。
- 主代理抽出无 I/O 的公共内部路径校验，覆盖上述三个入口；绝对配置文件仍忽略无关
  base_dir，有效中文/空格/普通相对日志路径继续工作。补充 8 项回归测试。
- 契约/门禁审查复现：调用方设置 `PYTEST_ADDOPTS=--collect-only` 时，原脚本只收集
  测试并仍返回 0。修复为运行 pytest 前临时清除该值，finally 恢复调用方原值。
- 补强既有合成测试对缺失成交额和零量样本的断言；版本一致性测试移除重复的版本常量。
  没有改变数据契约形状、合成覆盖范围、包版本或依赖。
- 主代理阅读全部修改并在 `PYTEST_ADDOPTS=--collect-only` 下独立复验：**100 passed**，
  0 失败/跳过，5.44 秒；mypy strict 11 个源文件通过，Ruff/format/pip check 通过；
  检查脚本恢复原变量，完整输出见 `validation/resume-0800-checks.txt`。
- 主代理重新执行 `scripts/check-package.ps1`：sdist/wheel 构建、独立环境离线安装、
  两种 CLI、py.typed 与合成 Provider 全部通过，目录为
  `.tools/package-check-b21123678d844fefad0a9e98a26c6ea1`。
- 已知的 Windows PowerShell 5.1 脚本策略限制未改；没有安装新依赖、接入真实行情或推送远程。
  按明确清单检查暂存 diff 并建立本地修复检查点，提交记录由 `git log` 和报告定位。

## 2026-11-11 M1 真实历史日线

- 按后续 M1 授权恢复原项目；M0 基线 `main@f6e7dbc` 干净，先读代码、AGENTS 与阶段文档。
  基线 Python 3.11.18，100 项测试、Ruff、mypy、pip check 通过；创建本地 `feature/m1-market-data`。
- 主代理实际模型、推理档、速度模式未验证，未修改会话模型。两个原生子代理显式请求
  `gpt-6.1-sol` / `medium`，最多两个同时运行，按独占文件范围分工。
- 核查官方文档、PyPI 发布证明、固定提交与 wheel；选 AKShare 1.20.37 / 东方财富日线。
  对比腾讯/新浪调用次数、隐式复权回退及内部清洗行为，M1 不建设多来源自动切换。
- 明确 NONE、沪深 A 股范围、最长 366 天闭区间、原始响应 code/market、量手→整数股、
  金额人民币元。公共 DailyBarsRequest/Result/OHLCVBar/Protocol 结构未改。
- `m1_adapter` 实现适配器、纯转换和隔离 worker，补齐实际 AKShare 解析人工响应、访问限制、
  代理/证书/超时、子进程失败、重试和支持范围测试；`m1_source_research` 独立核查来源，
  编写明确人工 fixture、转换测试、后续 smoke 脚本及其离线控制流/输出安全测试。
- 主代理集成接口、可选依赖/锁文件、fetch-daily CLI、打包、文档并逐项读实际修改。
  修复低精度 Decimal 的成交量舍入、空表误判风险、代码回填不能自证身份、错误原因不清，
  保留跨进程安全 cause。默认一次30秒请求，最高三次，仅明确临时故障有界重试。
- 依赖下载的首个沙箱尝试受限，正常提权审批一度因额度限制未能审核；用户继续后按同一
  流程完成。26 个行情 wheel 版本/哈希已锁定并项目内离线安装，原16项工具版本保留，
  未修改全局 Python、系统代理或注册表，未购买额度或绕过审批。
- 主代理经审批执行真实 smoke，四证券 600000.SH、000001.SZ、
  300750.SZ、688981.SH 在 2024-01-02..05 各返回4行；重复600000.SH的规范化哈希一致。
  五次均非合成且通过来源身份/日期/OHLCV验证，无自动重试或回退，摘要不含原始行情。
- 主代理完整执行 `scripts/check.ps1`：276 passed，0失败/跳过，9.32秒；Ruff lint/format、
  mypy strict 14源文件、pip check全部通过；原100项M0测试继续通过。smoke脚本另行strict通过。
- 首轮独立发行安装通过，但主代理进一步检查sdist发现缺少新fixture、smoke脚本和锁文件。
  增加MANIFEST.in与源码包内容探针后，重新执行`check-package.ps1 -WithMarket`全流程通过：
  sdist→wheel、新venv最小安装、仓库外两个CLI、缺依赖错误、26项行情离线安装与真实AKShare导入。
  最终产物目录`.tools/package-check-0fe2f767defd4f70b3595e82b505e511`，哈希存入验收摘要。
- 按16个明确文件检查暂存diff后创建`d9ebbba`实现检查点；文档/来源/验证摘要另存文档检查点。
  工作区不包含待提交原始行情、环境、密钥或构建产物，不推送远程。
- 更新README、架构、契约说明、ADR、来源报告、M1_REPORT与NEXT_STEPS；保留M0历史报告。
  M2仅规划缓存身份/格式、原子写、损坏处理、离线重放及版本/时点语义，未实现缓存。
  仅验收Windows x64/Python3.11和所列小范围NONE；QFQ/HFQ、独立权威逐行行情交叉核验、
  全历史完整性、跨平台与长期并发性能未验证，商业行情再分发授权未确认。

## 2026-11-12 M2 本地缓存与数据质量

- 从干净的`feature/m1-market-data@6f17ee7`读取实际代码和阶段文档恢复，创建
  `feature/m2-market-cache`；Python3.11.18基线276项通过（22.52秒），保留原测试及M1支持范围。
- 官方来源核查发现行情复制授权限制；用户明确选择“尚未确认，先完成系统及离线验收”。
  本轮不新增真实行情请求/落盘，不把AKShare软件许可视作行情许可；证据见M2_DATA_USE.md。
- 主代理先冻结完整缓存身份、精确区间键、版本envelope、Decimal/日期/单位/hash规则，
  18项纯契约测试通过后推进存储；负责策略服务、CLI、集成、验收及Git。
- 最多两个Sol子代理，显式`gpt-6.1-sol`/`medium`且文件范围互斥。m2_store实现严格codec、
  本地Windows字节锁、修订CAS、原子替换及故障测试，并独立审查主代理策略；m2_quality负责
  来源使用核查、质量/修订比较、真实Windows多进程/文件占用/锁释放测试及性能基线脚本。
  主代理实际模型、推理档、速度模式未验证，未修改主会话设置。
- 完成cache-only/prefer-cache/refresh、六种状态、显式Provider/旧值/失败回退及非空到空保护；
  cache-daily/cache-status输出来源、修订、观测时间和质量，保留fetch-daily行为。
  损坏或不兼容不隐式修复，CAS冲突不覆盖，SHA-256不冒充来源认证；不实现区间合并。
- 主代理逐文件审查并修复未来schema/身份/归一化版本新布局分类、不可用盘符分类、慢读/失败回退跨TTL误报新鲜、
  发布后资源释放错误语义；补充权限/部分写入磁盘满及实际M1适配器人工响应集成测试。
  测试去掉源码路径注入，子进程从安装包导入并使用有界就绪等待；原276项测试未修改。
- 性能测量发现小文件读取预分配约32MiB。改为64KiB分块且保留增长上限校验后，3行完整
  读取峰值76,728 bytes；250/1000/5000行实测详见M2_REPORT及validation的合成基线。
- m2_store追加任务中触及额度限制；主代理保留并核查已写入的修改，自行完成其余修复和检查。
  没有购买额度、切换渠道绕过限制或改变系统/全局Python/代理配置。
- 主代理最终运行`& .\scripts\check.ps1`：**421 passed，0失败/0跳过，23.95秒**；
  Ruff lint/format（57文件）、mypy strict（23源文件）及pip check通过；性能脚本另行strict通过。
  覆盖真实临时目录、两进程同修订仅一成功、句柄占用替换失败、进程终止释放锁和损坏/失败保旧。
- `check-package.ps1 -WithMarket`退出0：sdist→wheel、独立venv最小安装、py.typed、仓库外
  API/两种CLI合成缓存发布与离线重放、26项锁定行情依赖本地安装、AKShare真实导入/API和worker通过。
  最终产物目录`.tools/package-check-afcb8f1d919648dd934c3ea0abf09554`，无联网行情请求；
  完整门禁/发行日志及产物hash存于validation，构建物、缓存、环境不入Git。
- 更新README、架构、契约、ADR、环境、来源/格式说明、M2报告、路线图及M3接续计划。
  M2系统与用户确认范围内的离线验收通过；真实数据缓存授权与端到端仍未验证。
  M3仅准备指标输入/参数/版本/缺口/warm-up/未来信息泄漏契约建议，不实现指标、模型或交易。
- 按22个明确文件清单暂存并检查diff后创建实现检查点`868b70c`。报告/验证证据和M3交接另存
  文档检查点，用`git log -1 --oneline -- docs/M2_REPORT.md`定位；不推送、不合并main。

## 2026-11-12 M3 技术指标与特征契约

- 起始`feature/m2-market-cache@b922f5c`干净，已读交接/格式/许可/契约/架构文档与实际源码。
  Python3.11.18、doctor正常，421项基线通过（21.89秒）；按授权创建本地`feature/m3-technical-indicators`。
  未发现其他正在写工作区的运行，没有取消任何运行或覆盖已有修改。
- 先冻结INDICATOR_SPEC：记录数窗口、MA、EMA FIRST/SMA两种种子、MACD五分量及不乘2柱值、
  Wilder RSI初始化及全平50约定。使用固定局部Decimal34/half-even与明确traps，核心不依赖行情或缓存。
- 主代理实现不可变请求/参数/来源/对齐结果、输入hash、统一计算引擎、显示序列化、只读缓存桥接和
  indicators CLI；错误退出2/7，缓存继续4/5，缺少revision/observed_at为None，不伪造历史可得性。
- 两个原生子代理显式gpt-6.1-sol/medium、文件范围互斥。m3_algorithms落盘四算法和专属测试；
  m3_math_review核查官方公式、独立生成Fraction闭式/手算参考文档和测试，未读生产实现作为oracle。
  主代理未更改会话设置，实际模型/推理档/速度未验证。
- 两个代理随后因额度停止，主代理检查其已写文件并顺序完成，不购买额度或绕过限制。
  修复pytest保留参数名、格式/lint、参考手算草稿和错误RSI溢出预期；通过失败测试复现并修复
  EMA span=1大数消减、RSI短序列不必要初始化溢出，保留真实溢出cause。
- 主代理补齐元信息、数据/参数/输出篡改、日期对齐、不可变、四价格列、cache只读、JSON/退出码等测试；
  扩展40条人工数据的不同周期、两种seed、默认MACD和前缀对照。来源/复权/修订隔离均有独立断言。
- 完整`scripts/check.ps1`：**660 passed，0失败/0跳过，32.44秒**；原421项测试不改动。
  Ruff lint/format（72文件）、mypy strict（31源文件）与pip check通过；性能脚本另行strict通过。
- 性能脚本只输出人工数据统计：100/1000/5000条组合约9.51/148.46/555.90ms，跟踪峰值
  176012/1752748/6983887 bytes；计入API验证/hash/结果构建，排除输入生成和JSON显示，非RSS或吞吐保证。
- 用户既有真实行情授权未确认边界继续保留：没有新增真实行情请求/落盘，没有新运行依赖或锁文件改动。
  未实现可选额外特征、指标持久化、模型、回测、交易或前端。第二轮子代理代码审查未执行，主代理完成实际复核。
- 更新README、架构、契约、ADR、开发规范、公式/独立参考/M3报告及M4只读可视化接续文档。
- `check-package.ps1 -WithMarket`退出0：sdist→wheel、独立最小venv、指标API/缓存桥接及仓库外两种CLI、
  26项行情依赖本地安装与实际AKShare/worker导入验证通过，无行情请求。产物目录
  `.tools/package-check-5b9e315ed8d445509377a7e37a8e962a`；31个生产源码文件与wheel逐字节一致。
  日志及hash存于validation，缓存/环境/构建物不提交。
- 19个明确文件经暂存diff审查后创建实现检查点`a148d68`；文档/验证证据另存检查点，
  由`git log -1 --oneline -- docs/M3_REPORT.md`定位。M3核心离线验收通过，不推送、不合并main。

## 2026-11-13 M4 可视化研究台

- 起始M3@3f1bb35工作区干净，已读请求全文、交接/契约/质量/许可等文档和实际源码；
  doctor正常、660项基线通过（29.03秒），创建feature/m4-visualization，无并发工作区写入。
- 先冻结UI_DESIGN和标准库AnalysisView接口；两个原生Sol（gpt-6.1-sol/medium）独占
  charts.py及测试、app.py及测试。主代理保持会话设置，实际模型/推理档/速度未验证。
- 主代理实现完整历史视图/来源质量验证、单会话完整hash+provenance+参数复用、只读M2桥接，
  加入与旧样本隔离的120条demo，原M3算法和原660项测试不改。
- 官方PyPI核查Streamlit1.67.0/Plotly7.1.0，35项wheel哈希锁为可选ui extra；
  保持dev/market锁和所有既有安装版本，新增仅进入项目.venv，未更改全局Python。
- Sol A完成三图/日期映射/Decimal显示边界和19测试并复核只读路径；Sol B完成页面与18个
  AppTest，修复非法参数后显示日期被回收、来源错误后控件定义与实际请求不一致两条恢复路径。
  主代理检查实际源文件、补25个应用测试、重跑完整门禁并独立操作浏览器。
- 最终check.ps1：722 passed，0失败/0跳过，49.73秒；Ruff83文件、mypy strict36源文件、
  pip check通过。AppTest表单草稿模拟错误被修正，真实浏览器已核实MA7和SMA种子生效。
- check-package.ps1 -WithMarket -WithUI完成sdist→wheel、新venv最小核心API/CLI、
  market与UI哈希锁安装、已安装AppTest、console入口和实际loopback服务health检查。
  产物目录.tools/package-check-301984ba8e4c4225846a5b5b03bd40c2，36源文件与wheel逐字节一致。
- 浏览器实测默认120条三图、参数与warm-up、29条显示裁剪八序列严格一致、开关、flat样本、
  错误恢复、MISS/STALE/CORRUPT。1440×1000和1100×800截图已检查，无主区横向溢出。
  保存131条本机HTTP资源记录、console交互0错0警告；人工缓存hash/mtime均不变。
- 环境问题：沙箱TEMP花括号导致editable构建错误，项目临时目录解决；asyncio回环accept阻塞
  经审批执行测试/服务，清理仅本轮已核实8进程；未改系统代理/事件循环。浏览器审批一度因额度
  失败，未绕过；用户更新环境并继续后同工具完成追加复验。
- 浏览器关闭时出现Windows asyncio WinError10054诊断，未隐藏。Ctrl+C后服务退出、无残留
  项目Python进程、端口释放；详情保存在validation/m4-service.txt，不能称静默零退出。
- 更新README、架构、ADR、开发约定、环境、路线图、M4报告及M5研究数据集/时间切分/标签
  对齐规划。未新增真实行情请求或落盘；真实授权和历史可得性仍未知；没有自动开展M5训练。
- 实现检查点5eb95fa，16个明确文件；文档/证据另以docs: record M4 browser acceptance and M5 handoff
  提交，用git log -1 --oneline -- docs/M4_REPORT.md定位。两次均审查暂存diff，无推送/合并main。

## 2026-11-13 M5 安全恢复与离线研究

- 从6f9b4ab恢复：执行工具正常，Git干净、无残留项目Python。前次aborted before dispatch
  后基线已完成，日志722 passed/35.12秒及发行/AppTest/HTTP62309通过；复用而不重复基线。
- 建立codex/m5-ml-research；先写ML_RESEARCH_SPEC和共享不可变契约，保留独立预审的完整
  历史/严格可得性/训练专属统计/分离hash/最终test隔离六项结论。
- Sol A独占dataset/splits及数据集测试，写入后额度停止；Sol B独立预审并完成基线/填补/指标及
  20测试后额度停止。均为gpt-6.1-sol/medium，最多同时2个。主代理不更改会话设置，实际配置未验证。
- 主代理检查实际文件、接续时间切分测试、合成生成器、封闭特征源重建审计、runner/CLI、
  实际CPU LightGBM及专项反例测试；没有更换渠道绕过额度或购买服务，最终第二代理完整后审未验证。
- 先通过94项契约/数据集/切分/基线检查，再安装可选ML。官方PyPI兼容性解析和wheel哈希核验：
  LightGBM4.7.0、SciPy1.17.1，保留NumPy2.4.6/Narwhals2.28.0；原三份锁及原安装版本不变。
  无sklearn/GPU额外运行时，核心无第三方依赖。
- 固定7组合成360观测、180初始训练/3×40验证/60test，h1/5/10，40轮CPU单线程。
  每组完整JSON重复相同；噪声验证和极端test的模型劣于基线如实记录，不声称真实股市有效。
- 专项反例验证改名未来标签、多证券错配、全量预处理、乱序重复、跨界标签、test早停；
  实际LightGBM在未来追加/holdout冲击下过去模型hash和预测不变，独立已知MAE/RMSE答案通过。
- 首次门禁825通过/1个Decimal flags代理比较断言失败；保留断言，增加copy快照差异诊断；
  单独复现及512标志组合未重现。安装结束后的完整门禁826 passed/29.41秒，0跳过；
  Ruff102文件、mypy44源码、pip check通过。首次差异原因未验证，详见M5_REPORT及诊断说明。
- 发行-WithMarket -WithUI -WithML退出0，目录.tools/package-check-afcea8aba40840188ecb05cacec798d6：
  最小环境核心/基线、无ML失败、真实CPU模型与复验、实际AKShare导入、UI AppTest/HTTP59361通过。
  补充ML-only新venv没有pandas/Streamlit/sklearn仍训练成功。wheel44源码逐字节与当前一致。
- 120/360/1000合成规模成本记录，无全市场性能承诺；完整实验与环境留.tools，Git仅摘要和验收证据。
  更新README、架构、ADR、规范、许可边界、M5报告/泄漏审查和M6规划，不实现回测或交易。
- 明确文件分成实现和报告两个本地检查点，检查暂存diff后提交；不推送、不合并main。
  实现检查点68e102c（22文件），文档检查点以docs: record M5 synthetic validation and M6 handoff提交，
  用git log -1 --oneline -- docs/M5_REPORT.md定位。

## 2026-11-13～14 M6 实现、独立审查修复与验收

- 从358fc7f恢复到codex/m6-event-backtesting，保留全部未提交文件；初始826项/完整发行日志可核验，
  本轮复用。工具此前aborted before dispatch根因未知；恢复检查无遗留项目测试或代理写入，不重建项目。
- 实现合成阶段时钟、下一本证券开盘单次尝试、独立容量、订单生命周期、不可变Decimal账本、
  费用滑点、风险、零交易/持有/M5阈值策略、CLI、规范事件身份和确定性实验。无新增运行依赖。
- M5预审发现摘要浅验证、逐预测可得时点不足，增加原dataset/plan/configs精确重放和按折模拟时间发布。
  不把原批量离线结果冒充真实墙钟历史记录，不使用最终test调阈值。
- 两名Sol/medium独占测试/追加审查文档，主代理处理生产与整合；保留原始发现，不覆盖历史失败。
  独立Fraction参考：现金875.80→915.92→995.24、成本124.20→74.52→0、最终已实现−4.76。
- 修复公开估值可倒时钟、Fill非tick价、事件载荷伪造、提交风控漏项；17契约测试先10失败/7通过，
  修复后17通过；27事件攻击先全失败再全通过，后加11项字段/时序/研究绑定反例。
- CLI失败真实栈为Windows平台探测打开nul，不是实际缓存写入。只允许精确空设备非创建访问，
  增加正常/失败入口、禁止可选导入/网络、实际普通写入阻断探针、缓存字节/mtime/清单不变及stdout复现。
- 独立复验账本相关55通过、CLI8通过、事件+CLI35通过，另8独立攻击拒绝；均不代替全门禁。
  主代理检查实际文件后跑check.ps1：942 passed/77.62秒、0跳过；Ruff127、mypy54、pip check通过。
  原826项保留。一次门禁先停于旧测试新增def周围空行格式，修正后通过；M5旧Decimal flags根因仍未知。
- 九个原固定合成场景重跑，另用现有flat/extreme补足原验收覆盖，11组完整事件结果重放一致；
  规则数据预测组104951.04净值/358.75费用/56成交，极端持有最大回撤约58.31%，不隐藏风险或推导真实盈利。
- 第一轮完整发行成功；进一步逐字节检查发现sdist漏测试helper backtest_cases.py，补MANIFEST并加发行断言。
  修正后wheel54源文件及sdist101代码文件与当前源码逐字一致。最终发行记录与SHA见M6_REPORT/validation证据。
- 补充独立ML-only环境无pandas/AKShare/Streamlit/sklearn，安装最终重建wheel后实际CPU研究/回测与重放通过。
  本轮没有UI源码变化，没有真实行情请求、缓存写入、账户连接或交易；完整产物/原始日志留.tools不入Git。
- 更新契约、架构、ADR、README、M6报告及M7仅规划。按明确文件清单暂存，实际审阅diff；
  实现和验收文档分两个本地检查点，具体编号见M6_REPORT与git log，不推送或合并main。
- 最终发行修复后退出0，UI HTTP55335通过并停服务；无ML和ML-only都实际验证。实现检查点d1ef9ec，
  文档验收检查点以docs: record M6 audit fixes and offline acceptance提交，M6离线工程验收通过。

## 2026-11-14 — M7 信息事件、可得性与离线适配

- 从7aa6cb6安全恢复，核验旧M6源码/942项与发行日志哈希，复用基线，不重新跑旧全量。
- 冻结information-events-v1，再分配Sol A存储与Sol B情绪/聚合独占文件；最多两代理，测试时段串行。
- 实现有界不可变接收日志、修订/撤回/重传/转载、UTC/DST边界、未来映射过滤与合成转写时钟。
- 主代理实现公共契约、M5独立14列矩阵/严格时间折、M6合成16:00策略与源日志因果重放、四个JSON命令。
- 独立模块测试完成；交叉复验遭usage limit。保留实际反馈，修复JSON窗口/Decimal上下文/未用来源身份，
  增加评价区间扰动、可审计账本但信号泄漏等反例；最终独立交叉复验未完成，不冒充已通过。
- 定向开发后阶段集成192项通过；九条时间线和M5/M6合成实验重放一致。
- 首次且唯一完整check.ps1通过1069项/74.70s，无skip；Ruff155、mypy64、pip check通过。
  旧942项保留，新增127项；无旧共享算法、旧测试、运行依赖变化。完整发行结果随后追加。
- 所有输入均合成；没有真实数据获取/保存、自动训练新列、账号、付费服务或交易。
- 集中发行一次通过，无ML核心、M7模块/console四入口、market锁、M5/M6实际CPU与UI AppTest/HTTP通过。
  UI服务58848检查后停止；wheel64源文件及py.typed、sdist119代码文件与工作区逐字节一致。
  最终记录见M7_REPORT与validation/m7-artifacts.json；打包后只更新验收文档，不重复门禁或发行。
- 实现检查点9229d8f；验收文档以docs: record M7 validation and independent review limitation提交。
  暂存范围显式核对，只保存文档/合成摘要；未push/合并main，最终Sol交叉复验仍明确未完成。

## 2026-11-14 — M8 配对特征与真实CPU合成研究

- 从607cc4f安全恢复，Git干净、无Python残留，三个M7日志SHA匹配；复用1069项历史基线。
  创建codex/m8-feature-fusion；主会话模型/推理/速度未验证且未改，两Sol/medium独占审查文档。
- M7前置独立时间侧92项通过，适配侧20项/两探针确认保守范围；适配者后续复验遭usage limit，
  保留历史。主代理最小修复实际来源许可，M8单独收窄训练身份，不修改原七列契约和快照hash。
- 冻结三schema、共同时间样本、训练专属填补+missing位，新增标准库融合契约及延迟导入CPU学习器。
  runner五组配对预测/语义审计，最终test不参与选择；脚本先写固定十场景协议和源码hash。
- 祖先许可反例先2失败后修复；CLI三次定向定位到本机版本查询，而非实际网络/缓存副作用。
  不删除失败测试，准确例外后仍验证普通写入/网络/任意命令阻断。开发范围和失败见M8_TEST_LOG。
- M8独立静态审查未发现可信runner时间泄漏，明确native训练来源不认证；独立pytest最终输出丢失，
  不计成功、不重跑补偿。主代理阶段集成172 passed/33.02s，最终两例2 passed/2.96s。
- 正式实验与最终门禁在本条写入时进行中，后续结果追加；未改任何冻结参数或真实数据边界。
- 2026-11-15续跑核验：无Python遗留；十场景complete，保留原2026-11-14运行时间及协议。
  唯一完整门禁1128 passed/89.40s（原1069+新增59），Ruff176/mypy71/pip通过。
- 集中发行全部检查到达终点；无ML、M5/M6/M8 CPU、M7四命令、market锁和M4 AppTest/HTTP55003通过。
  旧session失效，父退出码无法再取，按终点与产物验证，不把该情况说aborted或重跑整个验收。
  wheel71源码与sdist131 Python/3 PowerShell逐字节一致，冻结协议73hash一致。
- 十场景C在人工信号上有效，在noise略差、regime显著更差；delayed/withdrawal/conflict/bait无增益。
  全量配对结果、逐折身份和资源保存合成摘要，完整日志/预测只留.tools。不据此推断真实预测能力。
- 新Sol独立Fraction复验1910行/1920数值通过，主代理读脚本后重跑一致；保留先前独立pytest未验证事实。
  最终一次只读工具aborted before dispatch经一次只读探测恢复，状态/进程安全后继续，未绕过限制。
- 明确24文件暂存并核对index与工作区身份，建立实现检查点a1a9ecc；随后提交验收证据与NEXT_STEPS交接。
  不push/合并main，M9仅方案边界，完成后停止。

## 2026-11-15 — M9 来源治理与历史可得性

- 新任务明确授权实施M9；从a466a50干净恢复，复核M8日志/冻结源码/wheel，复用1128基线。
- 创建codex/m9-data-governance经正常.git写入审批；没有reset/clean/push/合并main。
- 主代理冻结共享契约并完成门禁、血缘、严格适配、CLI；两sol/medium分别负责来源与时间/保留。
- 十用途权限及原文/派生范围分开，版本快照与历史可得独立核验；合成/真实/未知不自动转换。
- Sol独立发现未来recorded证据、适配前置准入和创建时间问题，主代理逐项修复；交叉后审额度中断保留。
- 开发模块20/22项、主代理60项与18项定向通过；阶段集成184项通过；cache错误预期已准确修复。
- 预测独有来源误继承TRAIN的反例先失败后修复，相关2项通过；不放松模型实际祖先的训练权限。
- 官方条款仅只读，真实东方财富/新闻保存训练和历史证据仍未确认；没有真实行情/新闻端点访问。
- M8 正式实验未重跑，下一步 M10 只规划。

## 2026-11-16 至 11-21 — M9 独立复验

- 11月16日首次全门禁卡在 Streamlit 沙箱回环，诊断期间误开一个重叠 pytest。核实进程后结束两次受阻运行，
  经审批的回环单项通过，完整门禁随后通过 1221 项。历史过程见[M9测试记录](M9_TEST_LOG.md)。
- 11月21日按用户指定将项目默认子代理改为 `gpt-6.2-sol / medium`，同步项目协作约定。
  新代理通过49项独立测试，发现两项尚无测试覆盖的问题。修复后35项关联测试及七项独立重放通过。
- 核对29个暂存文件及原测试树50个文件，提交实现检查点 `522cd65`。修订后的完整质量门禁退出0，
  1223 passed/141.95s，Ruff 206个格式文件，mypy strict 81个源码文件，pip check通过。
- 将预测输入裁剪反例推广到 M6 后发现回测清单可漏掉受限来源。回归先失败，修复后关联36项通过。
  独立代理核对75项输入并重放移除和替换场景。原引擎结果、run_id及正常研究权限均通过。
  输入绑定修复的本地提交为 `640986c`。
- 最终修复版本全量1224项通过，0跳过，耗时135.12秒。Ruff、mypy strict 和依赖检查通过。
- 最终独立发行退出0。M9 wheel 模块及命令行、锁定依赖、CPU 训练重放、AppTest 和本机 HTTP 健康检查均通过。
  发行物与源码逐字节核对，摘要收入[产物索引](validation/m9-artifacts.json)。M10 仍待逐来源授权。
