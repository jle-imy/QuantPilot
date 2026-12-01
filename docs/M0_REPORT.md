# QuantPilot M0 验收报告

日期：**2026-11-11，Asia/Shanghai；08:00 一次性续跑更新**。项目：`.`。

## 结论

M0 工程基础设施已实现，08:00 续跑完成边界修复及主代理复验：**100 项测试通过，0 失败，0 跳过**；
Ruff lint、Ruff format、mypy strict、pip check 全部通过。源码分发可构建 wheel，
wheel 已离线安装到独立虚拟环境，并在隔离模式从该环境的 site-packages 导入和运行。
M1 数据契约、合成样本及接续计划齐全；没有接入真实行情、模型或交易。

PowerShell 7.6.9 完整检查脚本已验证。Windows PowerShell 5.1 的直接 Python 启动已验证，
其 `-File` 脚本加载被本机 AuthorizationManager 拒绝，**该路径未完成验证**；未改执行策略。
Codex 项目配置加载和原生子代理使用已验证，现有聊天的配置热加载未验证。

## 环境与依赖

| 项目 | 实际结果 |
| --- | --- |
| 开始时目录 | 只有 `.venv`，无 Git 仓库、代码或未提交用户源码 |
| 原环境 | Python 3.10.9，无 pip；完整保留为 `.venv.pre-m0-py310` |
| 当前 Python | CPython **3.11.18**，MSC v.1944 64 bit (AMD64) |
| 虚拟环境 | `.\.venv`，`sys.prefix != sys.base_prefix` |
| 基础解释器 | `.\.tools\cpython-3.11.18\python` |
| 来源 | Astral Python Build Standalone 官方 20261026 发布，归档 SHA-256 已核验，见 `ENVIRONMENT.md` |
| Windows 实测 | x64，25H2，内核 `10.0.26200`；Python 平台字符串为 `Windows-10-10.0.26200-SP0` |
| 终端 | PowerShell 7.6.9；Windows PowerShell 5.1.26100.9711 直接启动验证 |
| Git | 2.51.0.windows.1；初始化 `main`，使用已有作者配置；无远程仓库/推送 |
| 包 | quantpilot 0.1.0，Python 范围 `>=3.11,<3.12` |
| 运行时依赖 | 标准库；第三方依赖 0 项 |
| 开发工具 | pytest 8.4.2、Ruff 0.17.4、mypy 1.20.2、build 1.6.1、setuptools 84.2.1 |
| pip | 26.2.2，由基础解释器内置 wheel 启用 |
| 开发依赖锁 | 15 项工具/传递依赖，Windows x64 / CPython 3.11 wheel 版本和 SHA-256；逐项安装验证 |
| 网络 | 默认沙箱连接受限；运行时和官方 PyPI wheels 通过正常审批下载，随后离线安装 |

没有安装 AKShare、Pandas、NumPy、Scikit-learn、LightGBM、Streamlit、Plotly。
未更改全局 Python、PATH、注册表或系统代理。系统 ProductName 字段仍返回 Windows 10 Home China，
CIM 查询在沙箱中不可用；以上记录实际版本/内核结果，不把该字段当作单独的 Windows 11 版本证明。

## 已完成模块与文件职责

| 文件 | 职责 |
| --- | --- |
| `.codex/config.toml` | 经验证的四项子代理配置；不设置主模型 |
| `.gitignore` | 忽略 venv、工具下载、缓存、日志、个人配置、构建物和测试缓存 |
| `.gitattributes` | 文本 LF，PowerShell 脚本 CRLF，稳定跨终端换行 |
| `AGENTS.md` | 边界、代码质量、Git 安全、代理分工与完成定义 |
| `README.md` | Windows 安装、启动、配置、检查和项目结构 |
| `pyproject.toml` | src 包、版本、CLI、Python 范围、dev extra 与工具配置 |
| `requirements-dev.lock` | 工具和传递依赖的版本、wheel SHA-256 |
| `quantpilot.example.toml` | 路径与日志的可用配置示例 |
| `src/quantpilot/__init__.py` | `__version__` / `get_version()`，构建版本唯一来源 |
| `src/quantpilot/__main__.py` | `python -m quantpilot` 入口 |
| `src/quantpilot/cli.py` | version / doctor / config / check 命令与退出码 |
| `src/quantpilot/config.py` | 严格 TOML、优先级、路径和类型检查，不创建目录 |
| `src/quantpilot/logging.py` | stderr、显式文件日志、自有 handler 重配置与异常转换 |
| `src/quantpilot/paths.py` | 无 I/O 的共享路径语法验证，覆盖配置和日志库入口 |
| `src/quantpilot/environment.py` | 实际解释器、venv、pip 可发现性和版本诊断，不联网 |
| `src/quantpilot/errors.py` | 配置、日志、数据验证/获取/不可用异常层 |
| `src/quantpilot/py.typed` | 发行包的类型标识 |
| `src/quantpilot/data/__init__.py` | 数据契约和合成 Provider 的公开导出 |
| `src/quantpilot/data/contracts.py` | 证券、市场、日期区间、OHLCV、请求/结果与 Provider Protocol |
| `src/quantpilot/data/synthetic.py` | 固定范围、不联网、明确标识的合成数据 |
| `tests/test_cli.py` | 安装元数据、两种 CLI、隔离 cwd、错误返回码和运行时判断 |
| `tests/test_config.py` | 默认/部分/空配置、失败路径、优先级、编码及 Windows 路径 |
| `tests/test_logging.py` | 真实文件、重复初始化、关闭旧文件句柄及失败恢复 |
| `tests/test_path_boundaries.py` | 基准目录、直接配置、设备/别名日志路径及有效相对路径回归 |
| `tests/test_data_contracts.py` | 数据约束、类型边界、复权元数据、Provider 与合成语义 |
| `scripts/check.ps1` | Python 版本、Ruff、format、mypy、pytest、pip 门禁，失败即非零退出 |
| `scripts/check-package.ps1` | sdist → wheel → 新 venv 离线安装 → 隔离模式验收 |
| `docs/ARCHITECTURE.md` | 当前依赖方向、配置/数据流、未来模块边界 |
| `docs/DECISIONS.md` | 技术选择、替代方案、成本及后续影响 |
| `docs/ROADMAP.md` | M0–M4 范围和验收标准 |
| `docs/DATA_CONTRACT.md` | 数据字段单位、缺失/错误、复权与 M1 适配约束 |
| `docs/ENVIRONMENT.md` | 本机事实、下载来源/校验、保留策略与可复制恢复顺序 |
| `docs/CODEX_CONFIG.md` | 官方/本机配置证据、加载过程及验证限制 |
| `docs/DEVLOG.md` | 实际实施、失败诊断、修复与检查点过程 |
| `docs/NEXT_STEPS.md` | 可脱离聊天恢复的 M1 顺序、分工、依赖和风险 |
| `docs/M0_REPORT.md` | 本报告：最终验收与未验证项 |
| `docs/validation/checks.txt` | 初次交付的主代理完整门禁输出（92 项） |
| `docs/validation/package-check.txt` | 初次交付的主代理独立打包/安装验收结果 |
| `docs/validation/codex-config.json` | 仅 agents 与来源的配置加载证据 |
| `docs/validation/resume-0800-checks.txt` | 续跑完整门禁及 collect-only 环境恢复验证（100 项） |
| `docs/validation/resume-0800-package-check.txt` | 续跑重新构建及独立安装验证摘要 |

以上均为本任务新增；已有 `.venv` 没有删除或覆盖。没有预建指标/UI/模型空模块。

```text
QuantPilot/
├── .codex/config.toml
├── .venv/                    # Python 3.11，忽略
├── .venv.pre-m0-py310/        # 原环境保留，忽略
├── .tools/                   # 本地运行时/下载/测试临时文件，忽略
├── AGENTS.md
├── README.md
├── pyproject.toml
├── requirements-dev.lock
├── quantpilot.example.toml
├── scripts/
│   ├── check.ps1
│   └── check-package.ps1
├── src/quantpilot/
│   ├── __init__.py / __main__.py / py.typed
│   ├── cli.py / config.py / logging.py / paths.py / environment.py / errors.py
│   └── data/{__init__,contracts,synthetic}.py
├── tests/{test_cli,test_config,test_logging,test_data_contracts,test_path_boundaries}.py
└── docs/                     # 上表文档和 validation 证据
```

`data/cache`、`logs` 按需创建；M0 不实现缓存写入，所以默认运行不会创建缓存目录。

## Codex 配置与实际多代理使用

官方文档确认全部四项配置存在，本机读取结果也与要求一致，无需删减或替换字段。
`config/read` 返回四个键的 origin 均为本项目 `.codex`，`disabledReason=null`，
实际值为 enabled=true、max_concurrent_threads_per_session=3、gpt-6.1-sol、medium。
验证详情、失败尝试和正常审批路径见 `CODEX_CONFIG.md`。

主代理没有调整主线程模型；本任务没有独立证据确认当前会话实际模型名称，因此不额外声称
通过配置“切换为 Astra”。两名子代理均通过原生工具显式请求 **gpt-6.1-sol / medium**，
调用成功且产生实际文件。最大同时活动子代理数为 **2**，复用了已有代理进行后续任务。

| 代理 | 实际承担工作 | 主代理复核 |
| --- | --- | --- |
| `/root/environment_tooling` | 发现/安装局部 Python 3.11、保留旧环境、工程工具/哈希锁、PowerShell 门禁、核心审查、恢复文档、打包验收脚本 | 核对路径、解释器/版本/哈希/pip、读取代码，复跑门禁和独立 wheel 安装 |
| `/root/data_contracts` | 数据模型/Provider/合成样本、契约测试/文档、第二轮边界审查、类型回归、文档核对 | 阅读模型/接口/样本/测试；修复确认的核心问题，全仓复验 |
| `/root` | 总体架构、接口和异常层、Codex 配置、核心模块/测试、问题修复、文档集成、验收与 Git | 不接受口头成功替代验证；保存实测证据 |

没有使用额外付费 API，没有创建无关代理或远程聊天，没有自动推送。

### 08:00 续跑的执行设置与分工

主代理实际模型：**未验证**；实际推理档：**未验证**；实际速度模式：**未验证**。
没有更改当前主线程设置，也没有用全局默认值推断 Astra / Ultra / Standard 已生效。

本次另启动两名原生子代理（同时最多两个），显式请求 `gpt-6.1-sol / medium`：

- `resume_core_review`：只读核心审查；随后独占新增 `tests/test_path_boundaries.py`，8 项回归通过。
- `resume_contract_review`：只读数据/发行门禁审查；随后仅修改 `scripts/check.ps1`，
  验证 collect-only 环境下实际运行完整测试并恢复变量。
- 主代理拥有生产路径模块、其余测试和文档，阅读全部 diff，独立复跑门禁与发行安装。

起始仓库为 `main@3205703` 且干净；未发现并行写入者，未覆盖用户改动。

## 测试结果与实际命令

| 测试组 | 最终通过 | 检查目的 |
| --- | ---: | --- |
| CLI/包/环境/异常 | 16 | 安装元数据与源版本一致、两种入口、配置/日志失败、环境条件 |
| 配置 | 36 | 空/缺项、优先级、特殊字符路径、编码、设备/非法路径、极端 TOML |
| 数据契约 | 35 | 标识/日期/价格/量/复权约束、排序唯一、容器类型、合成边界 |
| 日志 | 5 | 重复配置不重复、UTF-8、旧句柄关闭、root 不受扰、失败后旧日志可用 |
| 共享路径边界 | 8 | 模糊基准目录、直接配置非法路径、日志 I/O 前拒绝、有效中文相对路径 |
| **合计** | **100** | **0 失败，0 跳过** |

生产源码 mypy strict：11 个源文件无问题。Ruff lint/format 全通过。
初次交付 92 项通过（5.58 秒）；08:00 起始复验仍为 92 项通过。
续跑修复后，主代理设置 `PYTEST_ADDOPTS=--collect-only` 再调用 `scripts/check.ps1`，
实际执行 **100 项，5.44 秒，退出码 0**，并断言调用方变量恢复。新证据单独保存，未覆盖初次证据。
日志、CLI 和文件系统测试进行实际读写/子进程执行；只有失效 cwd 等难以在 Windows 安全制造的
系统边界用最小 monkeypatch。设备路径测试在文件打开处设置 fail-fast，避免测试旧代码时
真的打开设备；日志保存和目录是否创建仍由真实文件验证。默认测试没有真实网络、账户或行情依赖。

实际成功执行的主要命令（均在项目根目录；安装命令使用项目临时目录）：

```powershell
# 环境与依赖事实
& .\.venv\Scripts\python.exe --version
& .\.venv\Scripts\python.exe -m pip --version
& .\.venv\Scripts\python.exe -m pip list --format=json
& .\.venv\Scripts\python.exe -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-index --find-links .tools\wheelhouse --require-hashes -r requirements-dev.lock
& .\.venv\Scripts\python.exe -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-index --no-build-isolation --no-deps -e .

# 安装后命令入口
& .\.venv\Scripts\quantpilot.exe --version
& .\.venv\Scripts\python.exe -m quantpilot doctor --json

# 主代理完整门禁（内部按顺序执行以下检查并检验返回码）
& .\scripts\check.ps1
# python -m ruff check .
# python -m ruff format --check .
# python -m mypy
# python -m pytest
# python -m pip check

# 独立发行验收：内部 build --no-isolation、venv、pip --no-index --no-deps、-I 探针
& .\scripts\check-package.ps1

# 配置兼容性检查
codex --version
codex --strict-config doctor --json
codex app-server generate-json-schema --out .tools\codex-schema
# 短期 stdio app-server + config/read，详见 CODEX_CONFIG.md

# 仓库与忽略验证
git status --short --branch
git diff --check
git check-ignore .venv/pyvenv.cfg .venv.pre-m0-py310/pyvenv.cfg .tools/cpython-3.11.18/python/python.exe logs/quantpilot.log data/cache/example.csv quantpilot.toml
```

另在 Windows PowerShell 5.1 中直接执行 `python -m quantpilot doctor --json`，报告 `ok=true`。
它验证 pip 模块可发现；真正的依赖一致性另由 pip check 验证。

08:00 续跑的主代理独立发行验收目录：
`.tools/package-check-b21123678d844fefad0a9e98a26c6ea1`。
初次交付目录 `.tools/package-check-2bf18f3db5ab41fb9a538027aed71420` 仍保留。
其中 `dist/quantpilot-0.1.0.tar.gz` 和 `dist/quantpilot-0.1.0-py3-none-any.whl` 均构建成功，
新 venv 的包路径确实位于 `venv/Lib/site-packages/quantpilot`。
探针验证 `py.typed`、元数据、3 根合成日线以及两种 CLI 的版本/doctor 输出。

## 修复与残余限制

修复过：环境版本不符和 pip 缺失、不可写临时目录、初始格式问题、失效 cwd、
Windows NUL/非法路径误接受、极端 TOML 的裸异常、裸 CR 换行被归一化、
合成 Provider 错误类型输入漏出 AttributeError。均保留失败事实并增加/保留合理回归。
08:00 复审额外修复：相对配置文件未验证 base_dir、直接配置/日志入口接受 Windows
设备名和末尾点路径、`PYTEST_ADDOPTS=--collect-only` 导致门禁未执行测试却返回成功。
补强合成样本语义断言，移除测试中的重复版本字面量；未改公开数据契约或引入新依赖。

未解决或未验证事项：

- Windows PowerShell 5.1 的完整脚本受本机安全策略阻止；PS7 完整验收通过，未绕过限制。
- Codex 诊断中可选 MCP、WebSocket/CDN 和沙箱/状态健康信息未在本任务中修复。
  项目配置已通过独立读取验证；现有聊天热加载没有验证。
- 仅当前 Windows x64 / Python 3.11 环境验收；跨平台和其他 Python 版本未验收。
- 本地 venv 依赖 `.tools` 解释器位置，移动项目需按 `ENVIRONMENT.md` 重建。
- 真实行情、许可/端点/单位核验、交易日历、缓存、日志轮转、指标、模型与 UI 都未实现。
  这些按范围属于后续阶段，不用合成结果掩盖缺失能力。

## Git 交付记录

分支：`main`。初始无 Git 历史，工作区内没有用户源码修改。

| 提交 | 成果 |
| --- | --- |
| `d35d960` | `feat: establish QuantPilot M0 infrastructure and data contracts`：核心代码、配置、工具、测试与数据契约 |
| `786e7b1` | `docs: add M0 architecture, recovery and release validation`：架构/决策/接续文档、发行脚本、实测证据 |
| `3205703` | `docs: finalize M0 acceptance report`：初次验收报告 |
| 08:00 续跑提交（本报告最新修改） | `fix: close M0 path validation and quality gate gaps`：边界修复、回归、实测证据和接续记录；SHA 用下面命令读取，避免自引用 |

```powershell
git log -4 --oneline
git log -1 --format='%h %s' -- docs/M0_REPORT.md
git status --porcelain=v1
```

所有提交均为本地，未配置/推送远程。venv、旧环境、工具、下载包、缓存、日志、构建物、
临时验收环境不进 Git；保留它们供开发恢复和核查。
最终交付状态为已提交、Git 工作区干净（`git status --porcelain=v1` 无输出），
由主代理在报告提交后再次核验。未提交的项目源码/文档：无；被忽略的上述本地产物按设计保留。

## 验收逐项判断

| 要求 | 结果/证据 |
| --- | --- |
| Python 3.11 可用 | 通过：3.11.18 实际执行 |
| 独立 `.venv` 正常 | 通过：prefix/base_prefix、pip、doctor |
| Git 状态明确 | 通过：main、本地检查点、忽略规则；最终状态见 Git 记录 |
| 包可安装/导入 | 通过：editable + sdist/wheel + 新 venv 隔离导入 |
| 基础 CLI 可运行 | 通过：console 和 python -m |
| 配置与日志正常 | 通过：真实文件/失败/重复运行测试 |
| pytest | 通过：100/100，0 失败/跳过；collect-only 环境未绕过完整执行 |
| Ruff lint / format | 通过 |
| 类型边界检查 | 通过：mypy strict + 运行时类型约束回归 |
| Windows PowerShell 方法 | PS7 完整验证；PS5.1 直接启动通过，脚本因策略未验证 |
| 文档齐全 | 通过：本报告及上表设计/开发/接续文档 |
| Git 检查点可追溯 | 通过：明确范围的本地提交，无远程推送 |
| M1 接口与任务计划 | 通过：契约、合成测试、分步计划；不声称真实抓取完成 |

## M1 直接执行顺序

1. 按 `NEXT_STEPS.md` 检查 Git、解释器与 M0 门禁，读取 `AGENTS.md`。
2. 核验数据源许可和 AKShare 官方端点/字段/单位，先定义不复权支持范围。
3. 准备可合法保存的离线响应样本，实现转换和错误契约测试。
4. 再添加薄适配器与必要依赖，明确超时、限流和有界重试。
5. 在具备网络授权后做显式、有限的真实端点 smoke，与默认离线测试分开。
6. 有可靠因子快照证据后才评估复权；完成集成、发行验收和 M1 报告。

详细依赖关系、代理文件范围、验收标准和技术风险均已写入 `NEXT_STEPS.md`。
