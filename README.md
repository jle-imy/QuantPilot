# QuantPilot

**从零手写的 A 股本地量化投研与防未来函数回测工作台**

[![Python 3.11](https://img.shields.io/badge/python-3.11-3776AB?logo=python&logoColor=white)](pyproject.toml)
[![CI](https://github.com/jle-imy/QuantPilot/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/jle-imy/QuantPilot/actions/workflows/ci.yml)
[![Typing](https://img.shields.io/badge/mypy-strict-blue)](pyproject.toml)
[![Code Style](https://img.shields.io/badge/code%20style-ruff-D7FF64)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

很多初学者的第一份回测代码跑出超高收益，往往不是因为策略真有效，而是不知不觉踩中了回测里的隐形陷阱：**用当日收盘价发信号又按当日收盘价成交、直接拿静态前复权价格提前“剧透”未来的高送转、在开盘一字涨停板上假装满仓买进、忽略 5 元最低佣金对小资金的磨损，或是被二进制浮点数吃掉账本精度。**

**QuantPilot** 想认真解决的就是这些“回测自欺欺人”的工程细节。它的核心计算层完全基于 **Python 3.11 标准库**与 **34 位 `Decimal` 金融精度**实现（零第三方核心依赖），内置开箱即用的免 Token 合成行情池，也支持接入你自己的 Tushare Pro 账号或本地导出的日线 CSV，在本机完成从**技术指标分析、单股除权/涨跌停核账，到多因子横截面选股与多股组合轮动回测**的完整闭环。

---

## 它现在能做什么？

* **多因子横截面选股与多股轮动回测**：在内置的「20 只多风格合成股票池（200 个交易日）」或你自己的本机股票池上，自由组合 `MA`、布林带、前期唐奇安突破、`Wilder RSI`、`Wilder ATR` 与成交额门槛，按 `ROC` 动量或低波动率选出 `Top-K` 标的；次日开盘严格按**先卖后买、实收现金动态均分、涨停拒买预算顺延、停牌按除权价估值**推进，直接输出组合相对基准的 **Alpha 超额净值曲线、信息比率（IR）、双边换手率与月度收益热力图**。
* **贴合 A 股微观规则的撮合账本**：支持切换 A 股标准税费（双向佣金 + **单笔最低 5 元门槛** + 卖出单边 `0.05%` 印花税 + 沪市过户费）、沪深主板 `10%` / 科创创业 `20%` / 北交 `30%` 涨跌停拒单，以及 **Point-in-Time 时点动态前复权信号 + 显式送转分红入账**。
* **本机私有 SQLite 股票池（BYOD）**：默认纯内存运行；经你在页面确认后，可将本人导入的完整 OHLCV 日线或 Tushare 数据无损存入本机 `data/personal/market.sqlite3`（Git 与打包均已自动隔离），下次打开秒加载，收盘后支持最多 30 只自选股按本地末日一键增量同步。
* **双击即用的独立桌面窗口**：无需每次敲命令行，直接双击根目录的 `Start-QuantPilot.cmd`，即可像普通桌面软件一样在独立窗口中使用。

---

## 一眼看懂：一笔经得起手算核对的交易

> 下方截图来自内置的 **120 期确定性合成波动样本**，无需任何账号配置，任何人在本地启动都会跑出分毫不差的同一份账本。

[![合成演示的净值曲线与逐笔账本，第一笔成交 4,100 股](docs/assets/demo-backtest.png)](docs/assets/demo-backtest.png)

<details>
<summary>点击展开：查看同一只合成股票的 K 线、量额与 MACD 图表</summary>

[![合成演示的 K 线与技术指标](docs/assets/demo-indicators.png)](docs/assets/demo-indicators.png)

</details>

打开软件进入默认的 **「离线演示（免 Token）」**，花一分钟就能验证三个防泄漏细节：

1. **截取视图不污染指标历史**：在「K 线与指标」把显示条数从 `60` 切到 `20`，最左侧首根可见 K 线上的 `MA / EMA / MACD / Wilder RSI` 依然连续有值——因为所有指标都先在截至所选日期的完整历史上算完，最后一步才裁剪画布。
2. **收盘定股数，次日开盘才成交**：切到「策略回测」，默认「收盘站上 MA」策略在 **2024-02-08 收盘**发出买单，按当时现金与费率算出可买整手数量，直到下一条观测 **2024-02-10 开盘**才真正买入 **4,100 股**（手续费 `99.69` 元）。展开下方「每日持仓与现金账本」，可以逐日核对现金与持仓是在哪一天发生变化的。
3. **直观对比“除权假死叉”**：在左侧把合成样本切到 **「除权送转对比」**（模拟一次 10 转 10 派 0.20 元），页面会直接列出三行对照：不复权均线会被股价减半骗出“假死叉”次日卖飞，而**时点动态前复权信号 + 显式送转入账**既不偷看未来复权因子，又能平滑持股拿满波段。

---

<a id="本地可视化研究台"></a>

## 快速开始

本次首发提供源码。请在 Windows 10/11（64 位）安装 Python 3.11，然后在仓库根目录运行以下命令。

```powershell
# 1. 创建 Python 3.11 虚拟环境
py -3.11 -m venv .venv

# 2. 安装锁定哈希的开发与 UI 依赖
& .\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-dev.lock -r requirements-ui.lock
& .\.venv\Scripts\python.exe -m pip install --no-build-isolation --no-deps -e .

# 3. 以独立桌面窗口启动（若 8501 端口被占用会自动分配空闲端口）
& .\scripts\run-ui.ps1 -AutoPort -OpenApp
```

* 平时使用可直接双击根目录的 `Start-QuantPilot.cmd`，或运行 `& .\scripts\create-shortcut.ps1` 在桌面创建快捷方式；若偏好传统浏览器手动访问，运行 `& .\scripts\run-ui.ps1`（或 `-Port 8765`）即可。
* 如需运行离线 LightGBM 时序研究实验，可追加安装 `-r requirements-ml.lock`；如需使用 AKShare 命令行适配器，可追加安装 `-r requirements-market.lock`。
* 若在共享环境仅展示纯合成演示，可设置环境变量 `QUANTPILOT_PUBLIC_DEMO=1` 开启**公开只读演示模式**（自动隔离临时目录并屏蔽本机凭证、定时刷新与私有 SQLite 读写）。

<a id="个人盘后使用流程"></a>
<a id="离线收盘后自选池筛选器"></a>
<a id="在研究台查看名单或一只股票"></a>

> 💡 **时点回放小实验**：在左侧切到「自选股筛选」（默认内置 6 股时点演示），点开 `000005.SZ` 对比 `2026-04-30` 当天 `16:00` 与 `17:00` 的结果——晚到的日线会改变 `17:00` 的入选结论，但把时间拨回 `16:00` 依然能分毫不差重放当时的已知快照。逐股手算过程见 [自选池回放示例](docs/WATCHLIST_WALKTHROUGH.md)。

---

## 工程设计与架构亮点

```mermaid
flowchart LR
    SYN["内置合成样本<br/>(单股除权 / 6股时点 / 20股多风格池)"] --> CORE
    BYOD["个人自备行情<br/>(Tushare Pro / 终端日线 CSV)"] --> STORE["会话内存 或 本机私有 SQLite"] --> CORE

    subgraph CORE["纯 Python 3.11 标准库核心 (34位局部 Decimal)"]
        IND["8 大因果技术指标<br/>MA · EMA · MACD · RSI · BOLL · ATR · ROC · Donchian"]
        QFQ["时点动态前复权信号<br/>& 显式送转分红账本"]
        EXEC["A 股次日开盘撮合<br/>整手二分 · 最低5元佣金 · 涨跌停与停牌处理"]
        ROT["多因子横截面选股<br/>& Top-K 先卖后买轮动归因"]
    end

    CORE --> UI["Streamlit + Plotly 本地研究台<br/>(支持独立桌面窗口与便携包)"]
    PIT_RES["合成研究与治理模块 (M5~M9)"] --> ADV["严格时间折 ML · 资讯事件流 · 多源消融 · 血缘准入"]
```

### 1. 真正的 Point-in-Time 防泄漏边界
* **动态前复权不偷看未来**：在第 $i$ 个交易日计算技术信号时，仅以当日已知复权因子 $f_i$ 为锚，将历史窗口动态折算为 $P_k \times (f_k / f_i)$（$k \le i$）。单元测试严格验证“在末尾追加未来除权与新行情，绝不倒改历史任何一天的均线数值、信号与成交记录”。
* **多时点状态分离**：在自选池、资讯事件流与时序 ML 模块中，显式区分 `业务交易日`、`来源发布时间`、`本机接收时间` 与 `标签可得日`，验证集末尾跨期的未来标签在入模前严格剔除。
* **代表性代码**：[单股与动态前复权撮合](src/quantpilot/backtest/single_stock.py) · [多因子横截面选股](src/quantpilot/screener/multi_factor.py) · [多股开盘轮动引擎](src/quantpilot/backtest/rotation.py) · [时点可用性模型](src/quantpilot/governance/temporal.py)

### 2. 34 位 `Decimal` 账本与整手含费二分求解
* A 股存在“单笔最低 5 元佣金”与整单一次舍入规则——买 1 手收 5 元佣金，买 2 手依然只收一次 5 元佣金，不能简单用 `总现金 ÷ 单手含费成本` 取整。引擎采用**整手二分查找**配合整单费用函数精确求解最大可负担股数，开盘遇到跳空高开资金不足或触及涨跌停时留下明确未成交状态。
* 全部 8 个技术指标在局部 `Decimal` 上下文中运算，不污染调用方全局精度，并与 `fractions.Fraction` 闭式有理数参考逐项校验。
* **代表性代码**：[A 股涨跌停与除权参考价](src/quantpilot/backtest/ashare.py) · [整单计费函数](src/quantpilot/backtest/execution.py) · [纯标准库指标算法](src/quantpilot/indicators/algorithms.py) · [P0 手算账本测试](tests/test_p0_execution.py)

### 3. 核心零依赖分层与 SQLite 文本保真存储
* 核心契约、缓存、指标、回测、资讯时间线与数据治理完全不依赖 `pandas` 或 `numpy`；本机私有股票池直接使用标准库 `sqlite3`，所有价格、成交额与复权因子均以规范十进制 `TEXT` 存取避免浮点失真，通过复合主键与期望末日校验保证增量同步幂等、冲突整批回滚。
* **代表性代码**：[本机私有 SQLite 仓库](src/quantpilot/screener/personal_store.py) · [批量增量同步](src/quantpilot/screener/personal_sync.py) · [绩效与超额归因](src/quantpilot/backtest/performance.py)

### 4. 1,522 项自动化测试与可复现交付门禁
* 全仓 **117 个源文件**通过 `mypy --strict` 与 `ruff` 检查，**92 个测试文件（1,522 项用例）**覆盖边界手算、停牌叠除权、涨跌停现金顺延、Streamlit `AppTest` 及无头 Chrome 端到端渲染。
* 打包脚本同时覆盖 `sdist → wheel` 最小无扩展环境安装验收与离线可重定位 Windows 便携包构建。

---

## 接入个人真实行情与本机股票池（可选）

QuantPilot **仓库本身不自带、也不分发任何真实市场数据**。如果你想用它分析自己关注的 A 股标的，可以通过以下两种方式加载（默认仅驻留当前会话内存；勾选确认用于本人非商业研究后，可将完整 OHLCV 保存至本机被 Git 忽略的 `data/personal/market.sqlite3`）：

<a id="用-tushare-pro-更新日线"></a>

### 方式 A：接入个人 Tushare Pro Token
1. 确认自己的账号具备 `daily` 日线接口权限（详见 [Tushare 官方文档](https://tushare.pro/document/1?doc_id=39)），运行脚本隐藏输入 Token：
   ```powershell
   & .\scripts\set-tushare-token.ps1
   ```
   凭证会通过当前 Windows 用户的 DPAPI 加密保存在本地 `data/preferences/tushare-token.dpapi`（若已配置环境变量 `TUSHARE_TOKEN` 则优先读取环境变量）。
2. 在「单股日线筛选」切换到 **Tushare Pro**，输入 6 位代码（如 `601398` 或 `000001.SZ`），勾选确认后点击 **更新行情**（成交量自动由手换算为股，成交额由千元换算为元）。
3. 存入本机私有股票池后，可在「自选股筛选 → 本机私有股票池 SQLite」中对最多 30 只股票一键执行**按本地末日增量同步**，也可随时单股移除或一键清空整库。

<a id="单只股票的日线-csv-筛选"></a>

### 方式 B：上传本地行情终端导出的 CSV
在「单股日线筛选」切换到 **日线 CSV**，支持 UTF-8 / GBK 编码（单文件上限 1 MiB）：
* **完整 OHLCV 格式**（支持画 K 线、跑回测、带可选 `adj_factor` 复权因子列及存入本机股票池）：`ts_code,trade_date,open,high,low,close,volume_shares,amount_cny[,adj_factor]`（支持中英文常见表头，成交量可在页面指定股/手）。
* **四列简化格式**（支持收盘走势与 MA20/成交额快速筛选）：`股票代码,日期,收盘价(元/股),成交额(元)`，页面内附带可下载的 [20 期合成样例 CSV](src/quantpilot/ui/601398-synthetic.csv)。

---

## 命令行工具与底层研究模块

激活项目虚拟环境（`& .\.venv\Scripts\Activate.ps1`）后，各独立模块也可直接通过 CLI 输出结构化 JSON：

| 命令入口 | 功能说明 | 配套设计文档 |
| --- | --- | --- |
| `python -m quantpilot doctor --json` | 检查本地 Python 环境与包状态 | [ARCHITECTURE.md](docs/ARCHITECTURE.md) |
| `python -m quantpilot indicators --symbol 600000.SH --start 2024-01-02 --end 2024-01-05 --source synthetic --indicator all --window 2 --period 2` | 用合成样本运行标准库指标引擎 | [INDICATOR_SPEC.md](docs/INDICATOR_SPEC.md) |
| `python -m quantpilot.screener.cli --date 2026-04-30 --cutoff 2026-04-30T16:00:00+08:00` | 收盘后自选池时点筛选与快照重放 | [WATCHLIST_REVIEW_SPEC.md](docs/WATCHLIST_REVIEW_SPEC.md) |
| `python -m quantpilot.backtest.cli run --scenario prediction` | 多证券事件驱动回测与独立账本审计 | [BACKTEST_SPEC.md](docs/BACKTEST_SPEC.md) |
| `python -m quantpilot.research.cli run --pattern rule --observations 300` | 严格时间折样本外研究（支持 `--lightgbm`） | [ML_RESEARCH_SPEC.md](docs/ML_RESEARCH_SPEC.md) |
| `python -m quantpilot.information.cli query --as-of 2020-01-01T14:09:00+08:00` | 资讯事件接收时间线与修订/撤回重放 | [M7_EVENT_SPEC.md](docs/M7_EVENT_SPEC.md) |
| `python -m quantpilot.fusion.cli run --models baselines --scenario noise` | 价格 / 资讯 / 融合三组同折配对消融实验 | [M8_EXPERIMENT_SPEC.md](docs/M8_EXPERIMENT_SPEC.md) |
| `python -m quantpilot.governance.cli demo` | 数据来源身份、十项用途准入与血缘审计 | [M9_GOVERNANCE_SPEC.md](docs/M9_GOVERNANCE_SPEC.md) |

---

## 开发测试、打包与文档导航

```powershell
# 安装完整可选锁文件并运行全仓质量门禁（Ruff + mypy strict + 1522 项 pytest）
& .\.venv\Scripts\python.exe -m pip install --require-hashes -r requirements-ml.lock -r requirements-market.lock
& .\scripts\check.ps1

# 准备本地 UI wheels 并运行 sdist -> wheel 隔离环境安装与 HTTP 探针验收
& .\.venv\Scripts\python.exe -m pip download --require-hashes -r requirements-ui.lock -d .tools/m4-wheelhouse
& .\scripts\check-package.ps1 -WithUI

# 构建免安装 Windows x64 绿色便携包（需提供独立非 venv 的 64 位 CPython 3.11 目录）
& .\scripts\build-portable.ps1 -OutputDir dist\portable
```

想深入阅读各模块的数学推导、防泄漏审计记录，或查看核心实现原理问答笔记，可从以下入口进入：
* **原理导读与面试笔记**：[P0 税费/涨跌停/动态前复权](docs/P0_INTERVIEW_GUIDE.md) · [P1-A 实战指标与 SQLite 精度](docs/P1A_INTERVIEW_GUIDE.md) · [P1-B 多因子轮动与超额归因](docs/P1B_INTERVIEW_GUIDE.md)
* **完整规范与历史报告索引**：**[docs/README.md](docs/README.md)**

---

## 已知局限与合规说明

* **模型简化边界（个人研究 vs 机构生产）**：本项目聚焦防未来函数时序与精确账本核验。当前回测按开盘单次撮合并假设非涨跌停时具备足额流动性，尚未模拟盘口排队深度、大资金 VWAP 非线性冲击成本、分红个税差异、ST 特殊涨跌幅以及全市场含退市股的行业/市值中性化凸优化。内置合成样本仅用于验证算法与账本逻辑。
* **非实盘与免责声明**：QuantPilot 不连接任何券商交易柜台，所有指标、筛选与回测结果仅供软件工程与量化方法学习交流，**不构成任何投资建议**。
* **第三方数据合规**：导入 CSV 或使用个人 Tushare Token 时，请遵守对应数据服务商协议（如 [Tushare 服务协议](https://tushare.pro/document/1?doc_id=405) 的个人非商业使用限制），切勿将本机生成的私有数据库或行情截图公开再分发。
* **开源协议**：基于 [MIT License](LICENSE) 开源。
