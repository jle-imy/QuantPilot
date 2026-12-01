# QuantPilot M2 验收报告

日期：2026-11-12，Asia/Shanghai。项目 `.`。
基线为 `feature/m1-market-data@6f17ee7`，开发分支 `feature/m2-market-cache`，包版本仍为0.1.0。

## 结论与数据使用边界

M2 已完成版本化本地缓存、完整性验证、离线重放、安全刷新和质量报告。
本轮按用户确认的范围使用人工数据离线验收，**未新增真实行情请求或真实数据持久化**。
真实行情缓存许可尚未确认，实际真实数据落盘/重放/刷新端到端未验证。
完整门禁421项、独立发行安装及离线重放通过。M2系统及用户确认范围内的离线验收通过；
真实行情缓存端到端仍待授权确认后另行验收，不能标记为通过。

许可边界已查明并记录，而非宣称已获许可：东方财富官方条款对行情复制存在书面授权要求，
AKShare的MIT软件许可和学术研究用途说明不能替代该授权。用户明确选择“尚未确认，先完成系统及离线验收”。
一手链接、核查日期、保留期限未知及测试标识说明见 [M2_DATA_USE.md](M2_DATA_USE.md)。
TTL不等于授权保留期，代码开关不授予数据权利；M1既有联网摘要保持历史记录，不重复请求来源。

## 实现与架构

| 层 | 已交付职责 |
| --- | --- |
| cache/models.py、bindings.py | 完整语义身份、确定性SHA-256安全键、不可变记录/状态、固定M1及Synthetic来源版本绑定 |
| cache/codec.py | 版本JSON envelope、严格UTF-8与字段/类型/单位/边界/行数/hash验证、深层重建数据契约 |
| cache/store.py | 本地Windows普通文件、每键字节锁、修订CAS、同目录临时文件验证及原子替换 |
| cache/service.py | cache-only/prefer-cache/refresh、新鲜度、显式旧数据/失败回退、保护非空旧条目 |
| data/quality.py | 硬约束重验、合法异常警示、未知项与增删改/因子快照差异，不修正数据 |
| CLI | cache-daily、cache-status；明确来源/区间/观测时间/修订/状态/错误；M1 fetch-daily行为保留 |

核心及缓存仍仅标准库，无新增依赖；pyproject、开发锁和行情锁均未修改。
公共DailyBarsRequest/Result/OHLCVBar/Provider协议未改变；AKShare适配器和行情支持范围未扩大。
显示JSON抽到共享serialization函数，M1原JSON形状、Decimal文本及整数股保持一致。

## 身份、格式与完整性

完整规范见 [CACHE_FORMAT.md](CACHE_FORMAT.md)。身份包括source、provider_id/version、
adapter_version、normalized_schema_version、显式证券/市场、起止日、复权方式/快照及is_synthetic。
精确请求不同就不同键；未经验证的文本不参与路径拼接。前复权/后复权通用缓存必须显式绑定
可信快照；实际AKShare仍只支持不复权，通用格式支持不代表真实来源已验证这些能力。

envelope v1包含identity、key、UTC observed_at、UUID revision、previous_revision、refresh_reason、
首末日期、行数、单位、bars及content_hash。Decimal使用精确字符串，日期严格ISO，股数整数，
amount缺失为null不填零。observed_at是结果取得时刻，不代表历史可得性或因子快照。
SHA-256覆盖除content_hash外整个规范化envelope，含身份与元数据；不是签名/真实性认证。
独立内容修订用数据比较识别，重新观测相同数值也产生新的publication修订。

拒绝截断/非法编码/BOM、重复JSON键、缺失/未知字段、非法Decimal/日期/单位/身份、行数/首末
日期/hash不一致。未来版本首先分类为INCOMPATIBLE，不能因其字段布局变化误报普通损坏。
文件上限32MiB，64KiB分块读取；写前和读后均深层重构模型，防绕过frozen外层留下坏嵌套字段。

## 发布、并发与失败恢复

每键固定lock文件使用Windows msvcrt.LK_NBLCK锁第0字节，立即报告争锁；锁文件保留，
进程退出由操作系统释放，不靠删除锁哨兵或猜测锁超时。写锁内重新读取、验证并检查
expected_revision；None仅创建，已有修订须准确匹配，慢刷新不能覆盖并发新结果。

同目录唯一temp写入，flush/fsync后完整读回验证，再os.replace发布，不提前删除旧文件。
发布前失败保留旧字节，只清理本次temp；未知文件、损坏证据和其他临时文件不自动删除。
发布已成功但释放资源失败时错误明确说明已发布，需重新读revision再决定重试；不危险回滚。
读者获得完整旧文件或新文件；Windows读句柄若禁止删除共享，替换明确失败，旧数据继续可读。
构造对象和缺失缓存查询不创建目录；缺失磁盘锚点不是MISS。

只支持本地Windows普通文件，拒绝UNC、重解析点及非法路径；不声称跨平台、网络盘、多主机、
敌对进程路径竞态或断电耐久保证。previous_revision只是链接，不保留所有历史版本，缓存不是备份。

## 模式、更新与质量

- cache-only完全离线，默认模式；HIT直接返回。MISS/STALE默认策略失败。
- prefer-cache命中不调用Provider；MISS/STALE须显式allow_network才能获取。CLI使用--allow-provider，--allow-network为别名。
- refresh须显式允许，验证新结果后按旧revision发布。Provider失败/无效数据/写入失败不能伪装成功。
- allow_stale明确允许旧缓存，保留STALE和原因；stale-if-error只捕获Provider获取错误，输出更新失败类型。
- 读取完成或慢请求失败后重新取UTC计算新鲜度；达到max_age即STALE。未来观测标STALE并拒绝覆盖。
- 非空旧结果被合法空结果替换默认拒绝，需显式allow_empty_refresh。
- CORRUPT/INCOMPATIBLE/UNAVAILABLE不会变成MISS或被自动联网覆盖；写入竞争显式Conflict。

仅实现精确区间缓存及刷新。没有增量拼接、交易日历、证券状态推断、历史修订归档或自动修复。
质量硬错误包括排序/重复/范围/OHLC/Decimal/数量及身份不符；零量/缺金额只给警示。
缺交易日历、上市停牌状态、独立权威行情和历史可得性被列为unknowns，不把缺行直接判为错误。
compare_results报告added/removed/changed日期及因子快照变化，合法价格波动不自动判错。

## 实际验证

主代理实际读取子代理实现与测试，复核文件和暂存差异，自行运行门禁。

| 检查 | 结果 |
| --- | --- |
| M1起始基线 | Python3.11.18、doctor正常；276 passed，22.52秒，0跳过；Ruff/mypy/pip通过 |
| 完整scripts/check.ps1 | **421 passed，0失败/0跳过，23.95秒**；原276项全部保留 |
| Ruff lint/format | 通过，57文件格式检查 |
| mypy strict | 23生产源文件通过；benchmark脚本另行strict通过 |
| pip check | 通过；运行依赖/两个锁文件未改变 |
| 独立发行安装 | check-package.ps1 -WithMarket退出0；sdist→wheel、独立venv最小安装、py.typed、仓库外API/两种CLI缓存发布与重放通过；随后本地wheelhouse安装26项行情依赖，实际AKShare导入/API及打包worker通过，无网络行情请求 |
| 离线重放 | 临时目录真实读写/重新实例化/新子进程，两种CLI入口；全部合成数据 |
| M1 Provider集成 | 使用实际适配器但人工构造传输响应，规范化→缓存→离线重放通过，不是联网证据 |

完整日志见 [validation/m2-baseline.txt](validation/m2-baseline.txt) 与
[validation/m2-checks.txt](validation/m2-checks.txt)。性能记录另列，未将合成测试当真实行情验证。
发行日志见 [validation/m2-package.txt](validation/m2-package.txt)，产物目录为
`.tools/package-check-afcb8f1d919648dd934c3ea0abf09554`，本轮测试产物的大小及SHA-256
见 [validation/m2-artifacts.json](validation/m2-artifacts.json)。产物留在忽略目录，未提交Git。
这些哈希对应验收时构建，之后仅补齐报告及交接文档；不宣称源码包包含收尾后的报告文本。
最终wheel中的23个生产Python源文件与当前工作区逐字节比较一致。

故障注入与真实文件系统验证覆盖：截断、编码/字段/数值/身份/版本/hash破坏；即使重算hash，
违规数据仍被契约拒绝；fsync/读回/replace/权限/部分写入磁盘满失败保旧；合法空值/空结果；
其他temp保留、大小上限、文件类型错误；真实Windows禁止删除共享句柄阻止替换；两进程同
expected_revision仅一成功；持锁进程终止后无需unlink即可重新写。缓存服务另测跨TTL慢读/
慢失败、未来时钟、刷新失败、显式旧值、并发刷新冲突和非空到空保护。

## 合成性能基线

使用`python -I scripts/benchmark_cache.py --work-dir .tools`，人工连续自然日（不声称交易日历），
每规模一次make_record+encode、一次decode、五次真实读取；启用tracemalloc，生成输入不计入。
内存是每操作Python跟踪峰值，非进程RSS；重复读取可能命中OS缓存，仅本机单次基线，无性能保证。

| 行数 | 文件bytes | make+encode ms | decode ms | 五次平均read ms | read峰值bytes |
| --- | ---: | ---: | ---: | ---: | ---: |
| 250 | 36,796 | 28.21 | 23.53 | 17.72 | 954,467 |
| 1,000 | 145,087 | 105.82 | 65.34 | 68.25 | 3,782,174 |
| 5,000 | 729,087 | 526.32 | 359.47 | 361.76 | 16,130,925 |

环境/UTC/每次原始测量见 [validation/m2-benchmark.json](validation/m2-benchmark.json)。
测量发现旧读取方法会对极小文件预分配约32MiB；改为分块后，3行完整缓存读取最高76,728 bytes，
见 [validation/m2-small-cache-benchmark.json](validation/m2-small-cache-benchmark.json)。没有持久保留基准行情文件。

## 审查修复、协作与检查点

修复了未来schema/身份/归一化版本新布局误分CORRUPT、缺失磁盘锚点误分MISS、慢读/失败回退沿用旧时间而误报HIT、
小文件过大内存预分配、发布后资源失败语义不明确。独立子进程测试去掉源码sys.path注入，改为
已安装包导入；就绪等待改为有界标志轮询，避免门禁无限等待。故障注入复制样本后修改，避免污染共享合成常量。

- 主代理：接口/身份/格式先行，18项纯契约先通过后再实现存储；服务策略、CLI、集成与独立打包、最终复验和Git。
- Sol A（m2_store）：codec/store/专属测试；Windows锁方案核查；独立审查主代理服务并复现freshness问题；分块读取修改。
- Sol B（m2_quality）：来源使用核查、quality/独立测试、真实Windows并发/占用/崩溃释放测试、性能脚本并发现内存问题。

子代理显式使用gpt-6.1-sol / medium，最多同时两个。主代理未改变模型/推理设置；实际模型、
推理档和速度模式未验证。Sol A追加任务后因额度限制停止，主代理核查其已落盘修改并完成剩余
测试/修复/验收；未购买额度或绕过限制。没有系统配置、全局Python或真实账户修改。

实现检查点：`868b70c feat: add safe local daily cache and quality checks`，22个明确文件，
包含实现、测试、格式与来源使用契约。创建前主代理审查暂存diff，完成421项门禁和最终独立打包。
文档/验证证据检查点使用`docs: record M2 offline acceptance and M3 handoff`；可用
`git log -1 --oneline -- docs/M2_REPORT.md`定位承载本报告的提交，避免在报告中自引用未生成的hash。
不合并main、不推送，保留M0/M1历史、原环境和用户文件；缓存、原始行情、构建产物和密钥不入Git。

## 验收范围与 M3

已验证身份/版本/无损编码/完整性、原子发布失败保护、状态、完全离线重放、合成隔离、质量报告、
并发冲突与安全精确区间刷新。真实行情授权及端到端、跨平台/网络盘/断电耐久、复杂增量合并、
完整证券主表/日历和指标均未实现或未验证，不能据本轮结果宣称已通过。
M3仅准备标准行情→纯指标函数的契约、窗口/缺口/warm-up、EMA初始化、MACD/RSI边界和
未来信息泄漏验证计划，见 [NEXT_STEPS.md](NEXT_STEPS.md)。本轮不实现指标、模型、策略或交易。
