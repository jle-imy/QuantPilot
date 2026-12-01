# QuantPilot M1 验收报告

日期：2026-11-11（Asia/Shanghai）。工作目录 `.`。
M0 基线 `main@f6e7dbc`，M1 分支 `feature/m1-market-data`；包版本仍为 0.1.0。

## 结论与已完成内容

M1 的固定来源、有限范围不复权日线链路已实现，并通过真实网络 smoke。
这项结论限定为本文所列环境、证券和历史窗口；不是全部 A 股历史质量或未来服务可用性保证。
离线、真实联网、源码包/wheel 与独立环境安装均已完成；证据分列如下。

- `AkshareDailyBarsProvider` 遵循现有 Provider Protocol；核心请求、结果及错误层字段未改变。
- 纯转换函数核对身份、列、类型、顺序/重复、单位和 OHLC 约束后返回标准契约。
- 子进程实际调用固定 AKShare，审计同一次原响应，提供整次调用截止时间和有限重试。
- `fetch-daily` 明确联网，JSON 输出十进制文本、整数股、单位与来源；不写缓存、不降级合成。
- 独立 smoke 显式授权，最多五次请求，失败即停止，报告不包含原始行情。
- 可选 market 依赖锁定 26 个 wheel；开发锁未改，原有 16 项安装版本均保留。

## 数据源、版本及单位

使用 **AKShare 1.20.37** / `stock_zh_a_hist` / 东方财富历史日线，`period=daily`、
`adjust=""`，实际请求 `push2his.eastmoney.com/api/qt/stock/kline/get`。
固定发布文件哈希、提交、接口源码、列说明、候选接口比较和许可依据见
[M1_DATA_SOURCE.md](M1_DATA_SOURCE.md)。已核查源代码与本地下载 wheel，未依赖旧示例猜测签名。

| 字段 | 转换与验证 |
| --- | --- |
| 证券 | 请求显式 CODE.MARKET；原响应 code/market 必须一致，表内回填代码不是身份依据 |
| 日期 | date/严格 ISO 日期，闭区间，源行升序唯一；先验证所有行再过滤，不填补缺口 |
| OHLC | 人民币元/股，Decimal 有限正数，开收必须落在高低区间；不伪造已丢失精度 |
| 成交量 | 来源单位手，精确乘 100 后必须为非负整数股；低 Decimal 精度环境不能导致舍入 |
| 成交额 | 人民币元，必需且有限非负；不用价乘量补出，也不把缺失值置零 |
| 空结果 | 必须有成功状态、来源身份和有效空 klines；data=None/不明身份属于失败 |

仅支持已列明的沪深 A 股代码前缀，单次最多 366 自然日；前缀不证明真实证券存在。
QFQ/HFQ 无足够历史因子快照证据，明确拒绝；未来需企业行为、因子版本和历史可得性设计，
不能用请求结束日或抓取时间替代因子快照。公共契约维持 M0 形状。
软件 MIT 许可证不授予行情商业再分发权；未确认此类授权，未提交真实行情原文。

## 真实网络 smoke

主代理经正常工具审批执行：

```powershell
& .\.venv\Scripts\python.exe -I .\scripts\smoke_market.py --allow-network --output .tools\m1-live-smoke-20261111.json
```

验证日期为 **2026-11-11**。
每次最多 30 秒、一次尝试；请求间隔 2 秒，全轮 5 次。依赖 1.20.37，来源 akshare-eastmoney。
四证券的官方上市依据见来源文档，均早于查询区间。

| 证券 | 板块 | 闭区间 | 行数 | 结果 |
| --- | --- | --- | --- | --- |
| 600000.SH 浦发银行 | 沪市主板 | 2024-01-02 至 2024-01-05 | 4 | 通过 |
| 000001.SZ 平安银行 | 深市主板 | 同上 | 4 | 通过 |
| 300750.SZ 宁德时代 | 创业板 | 同上 | 4 | 通过 |
| 688981.SH 中芯国际 | 科创板 | 同上 | 4 | 通过 |
| 600000.SH 重复请求 | 稳定性核验 | 同上 | 4 | 日期结构与规范化 SHA-256 相同 |

各结果 `is_synthetic=false`，身份、日期与 OHLCV 契约通过；BJ/QFQ 离线拒绝预检通过。
公开摘要保留验证日期、版本、单位、行数和哈希。
[validation/m1-live-smoke.json](validation/m1-live-smoke.json)。原始行情未保存到版本库。
未进行独立权威行情逐行交叉核对，长期稳定性、历史完整性与其他证券窗口均未验证。

## 离线与打包验收

主代理阅读实际修改，并在子代理交付后自行重跑检查，未仅接受代理成功声明。

| 检查 | 实际结果 |
| --- | --- |
| M0 修改前基线 | Python 3.11.18；100 passed；Ruff、mypy、pip check 通过 |
| `scripts/check.ps1` | **276 passed，0 失败/0 跳过，9.32 秒** |
| 原有 M0 回归 | 100 项保留并在上述完整门禁中通过 |
| Ruff lint / format | 通过，37 个文件格式已一致 |
| mypy strict | 14 个生产源文件通过；smoke 脚本另行 strict 检查通过 |
| pip check | 通过，无依赖冲突；原 16 项工具/依赖版本未变化 |
| 最小 wheel 独立安装 | 通过：仓库外 site-packages、py.typed、两种 CLI、合成 Provider、缺依赖错误 |
| 可选 market 独立安装 | 通过：26 项锁定依赖离线安装、pip check、实际 AKShare 导入及打包 worker |
| 补齐源码发行内容后的重验 | `scripts/check-package.ps1 -WithMarket` 退出 0，sdist→wheel→新 venv 全流程通过；验证锁、脚本及人工 fixture 存在 |

完整门禁输出见 [validation/m1-checks.txt](validation/m1-checks.txt)。
最终打包输出见 [validation/m1-package.txt](validation/m1-package.txt)，本机产物位于
`.tools/package-check-0fe2f767defd4f70b3595e82b505e511`。打包检查不请求行情，独立环境
实际联网未另行重复；真实端点的五次验证使用项目已安装环境，二者不混淆。
该次产物 SHA-256 与大小见 [validation/m1-artifacts.json](validation/m1-artifacts.json)。
离线测试包括纯转换、人工 fixture、实际 AKShare/Pandas 解析人工 HTTP 响应、真实异常类型
故障注入、子进程错误/超时、重试分类、CLI 和 smoke 控制流；这些都不请求真实行情。
未安装 market extra 时，只有依赖真实第三方对象的可选集成测试跳过，其他离线测试照常执行。
本次已安装且这些集成测试均实际执行，无跳过。

## 审查中修复的问题

1. AKShare 会将 data 缺失与空 klines 都折叠成空表：增加成功状态、原始身份和结构审计。
2. AKShare 回填请求代码：不以表内代码自证来源，核对原响应 code/market。
3. SDK 全局 timeout 不等于总截止时间：隔离进程，父进程总超时覆盖导入与请求。
4. 默认 Decimal 精度可能使手→股乘法舍入：按十进制系数/指数精确换算并验证整数股。
5. 不同网络错误原可能混同：访问限制/证书/代理不可重试，仅暂时连接/超时/特定 5xx 有界重试。
6. 跨进程错误过于笼统或可能回显敏感文本：顶层与 cause 使用固定安全原因集合。
7. 新源码包遗漏 fixture、脚本和锁文件：增加 MANIFEST.in 和发行内容检查。
8. smoke 输出路径原可覆盖：联网前验证并独占创建，失败不发请求；摘要增加逐次时间与安全原因。

## 协作、权限与 Git

主代理的实际模型、推理档及速度模式：**未验证**；未更改主会话模型或全局配置。
两个原生子代理显式请求 `gpt-6.1-sol` / `medium`，最多同时两个；其速度模式未验证。

- `m1_adapter`：独占 Provider/worker 与专属测试；加固实际解析、异常类型、子进程失败和重试路径；只读审查 CLI/打包。
- `m1_source_research`：核查一手来源、单位/许可与证券依据，独立人工 fixture/转换测试；后续独占 smoke 与测试。
- 主代理：冻结接口、核对实际文件、锁依赖、CLI、打包修复、全部复验、真实联网、文档和 Git。

初次依赖下载因沙箱网络限制未完成；随后正常提权审批曾因额度限制未完成审核。
用户“继续”后按同一正常审批流程重试成功，未绕过限制或购买额度。未改系统代理、注册表、
全局 Python；Windows PowerShell 5.1 的既有脚本策略限制仍保留。

起始工作区干净，保留所有项目历史与本地环境目录。按明确清单暂存并审查 diff，
已建立实现检查点 `d9ebbba` — `feat: add verified A-share daily data adapter`。
本报告和来源/验证证据随后归入独立文档检查点；其提交可用
`git log -1 --format="%h %s" -- docs/M1_REPORT.md` 精确定位，避免在提交内容中循环引用自身哈希。
分支为 `feature/m1-market-data`，M0 基线仍为 `f6e7dbc`；不推送远程。

## 验收边界与 M2 建议

M1 在上述明确范围内达到验收标准，功能、小范围真实 smoke、离线门禁、发行重验与
可追溯实现检查点均已完成。本轮完成文档保存后正常停止。
未实现 BJ、基金、CDR、复权、证券主表、交易日历、完整性推断、缓存、指标、模型或交易。
仅 Windows x64 / Python 3.11 验收；跨平台、长周期/并发性能、所有历史行情及独立逐行价格核验未验证。
固定版本内部 HTTP 结构是升级成本，任何升级都应复查来源、运行离线与显式网络验收。

M2 仅准备接口与格式建议：缓存服务组合 Provider，区分命中/缺失/损坏；JSON envelope 保存
Decimal 文本、ISO 日期、整数股、单位、schema、来源/适配器版本、请求、合成标识、observed_at
与内容哈希。原子写入、修订与失效规则先设计再实现；observed_at 不冒充历史可得性或因子快照。
完整顺序与故障验收要求见 [NEXT_STEPS.md](NEXT_STEPS.md)。本轮不提前实现缓存。
