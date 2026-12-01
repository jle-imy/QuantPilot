# Windows 开发环境与恢复

M0 开始时，项目只有 Python 3.10.9 的 `.venv`，其中没有 pip。系统可发现的
Python 为 3.10.9，uv 缓存有 3.13.3，Codex 附带 3.12.14，未找到现成的 3.11。
原环境已整体改名为 `.venv.pre-m0-py310`，仍可运行 3.10.9。当前环境位于
`.\.venv`，依赖同一项目的 `.tools\cpython-3.11.18\python`。
全局 Python、PATH、注册表和系统代理设置均未改动。

项目解释器使用 Astral 发布的 Windows x64 CPython 3.11.18 独立构建。
默认沙箱无法连接本机代理，运行时和开发 wheels 分别经过工具审批下载。来源为
[Astral 发布资产](https://github.com/astral-sh/python-build-standalone/releases/expanded_assets/20261026)
和 [PyPI](https://pypi.org/simple/)。

- 归档 [cpython-3.11.18+20261026-x86_64-pc-windows-msvc-install_only_stripped.tar.gz](https://github.com/astral-sh/python-build-standalone/releases/download/20261026/cpython-3.11.18%2B20261026-x86_64-pc-windows-msvc-install_only_stripped.tar.gz)
- SHA-256 `67215a7bf1643e33d01b17ee3f1e91a8b0b39163746855ee02594bf0608f68b4`

## 恢复本机环境

在项目根目录检查现有环境。`doctor` 应返回 `ok: true`，验收脚本应以 0 退出。

```powershell
& .\.venv\Scripts\python.exe -m quantpilot doctor --json
& .\scripts\check.ps1
```

## M2 环境与发行验证

M2缓存和质量层仅使用标准库，未改动依赖及锁文件。Windows本地文件缓存使用系统字节锁，
不支持其他平台或UNC网络目录。默认门禁离线，无需行情授权、账户或网络请求。

`& .\scripts\check-package.ps1 -WithMarket`在独立环境中先验证最小发行包的合成缓存发布、
API和两种CLI离线重放，再从项目wheelhouse安装已锁定的可选行情依赖；此检查不访问行情网络。
本轮实际结果和产物摘要见 [M2_REPORT.md](M2_REPORT.md)。

## M3 指标运行边界

M3纯指标仅标准库，不需要market、Pandas或NumPy；固定局部Decimal不改变环境设置。
发行检查在最小独立venv中验证指标API、缓存来源桥接和两种CLI，再执行可选行情依赖导入验证。
本轮结果见 [M3_REPORT.md](M3_REPORT.md)，合成性能脚本为`scripts/benchmark_indicators.py`。

## M1 可选行情环境

M1 增加 `requirements-market.lock`，固定 AKShare 1.20.37 与共 26 项分发包的 wheel 哈希。
解析目标为 Windows x64 / CPython 3.11，下载来源 PyPI；核心包仍无第三方运行时依赖。
解析时约束已有环境，原有 16 项开发工具及传递依赖版本均保留。

```powershell
# 仅项目环境，已有本机 wheels 时离线安装；其他机器可改为 --index-url https://pypi.org/simple
& .\.venv\Scripts\python.exe -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-index --find-links .tools/m1-wheelhouse --require-hashes -r requirements-market.lock
& .\.venv\Scripts\python.exe -m pip check
& .\scripts\check-package.ps1 -WithMarket
```

最后一个命令先验证无 market 依赖的最小 wheel 安装与缺依赖错误，再从本机 wheelhouse
按哈希安装行情依赖并验证实际 AKShare 导入；不会请求行情。没有 wheelhouse 时普通
`check-package.ps1` 仍可验证核心发行安装，`-WithMarket` 会明确失败，不能视为已验证。
源码发行包包含锁文件、检查脚本和人工 fixture；构建产物与原始行情不提交 Git。

如果解释器目录丢失而归档仍在，先对照 SHA-256，再将归档解压到原位置。下面的
步骤只在目标目录不存在时运行。归档也丢失时，从上面的发布链接下载到 `.tools`，
需要联网权限时走工具审批。

```powershell
$qpAsset = 'cpython-3.11.18+20261026-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'
$qpArchive = Join-Path '.tools' $qpAsset
$qpRuntime = '.tools\cpython-3.11.18'
if (Test-Path -LiteralPath $qpRuntime) { throw "目标已存在 $qpRuntime" }
if ((Get-FileHash -LiteralPath $qpArchive -Algorithm SHA256).Hash -ine
    '67215a7bf1643e33d01b17ee3f1e91a8b0b39163746855ee02594bf0608f68b4') {
    throw 'Python 归档 SHA-256 不匹配'
}
New-Item -ItemType Directory -Path $qpRuntime -ErrorAction Stop | Out-Null
tar.exe -xf $qpArchive -C $qpRuntime
if ($LASTEXITCODE -ne 0) { throw "解压失败 $LASTEXITCODE" }
```

若 `.venv` 需要重建，先检查其中的内容和版本，确认备份路径空闲后将旧目录改名
保留，再按下一节创建。项目移动或克隆后，按新位置创建虚拟环境。

## 在新位置创建环境

以下命令在项目根目录运行。`requirements-dev.lock` 固定 Windows x64、CPython
3.11 的开发依赖、构建后端和 wheel 哈希。原机保留的 `.tools\wheelhouse` 可供
离线恢复。其他 Windows x64 电脑也可以使用已安装的 CPython 3.11 绝对路径。

受限 PowerShell 中，`ensurepip` 曾因无法写入默认临时目录而失败。下列命令把
`TEMP`、`TMP`、`TMPDIR` 临时指向项目 `.tools\tmp`，作用范围为当前 PowerShell
进程及其子进程，结束后恢复原值。`scripts/check.ps1` 使用同样的临时目录。

```powershell
if (Test-Path -LiteralPath .venv) { throw '.venv 已存在，请先核对并保留原目录' }
$qpBase = '.\.tools\cpython-3.11.18\python\python.exe'
# 若使用机器上已有的 3.11，改为其 python.exe 的绝对路径。
if (-not (Test-Path -LiteralPath $qpBase -PathType Leaf)) { throw '找不到指定的 Python' }
& $qpBase -c 'import sys, sysconfig; sys.exit(0 if sys.implementation.name == "cpython" and sys.version_info[:2] == (3, 11) and sysconfig.get_platform() == "win-amd64" else "Expected Windows x64 CPython 3.11")'
if ($LASTEXITCODE -ne 0) { throw '请检查 Python 版本和架构' }

$qpTemp = Join-Path (Get-Location).Path '.tools\tmp'
New-Item -ItemType Directory -Path $qpTemp -Force -ErrorAction Stop | Out-Null
$qpOldTemp = $env:TEMP
$qpOldTmp = $env:TMP
$qpOldTmpDir = $env:TMPDIR
try {
    $env:TEMP = $qpTemp
    $env:TMP = $qpTemp
    $env:TMPDIR = $qpTemp
    & $qpBase -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw '虚拟环境创建失败' }

    $qpPython = '.\.venv\Scripts\python.exe'
    $qpIndex = @('--index-url', 'https://pypi.org/simple')
    if (Test-Path -LiteralPath '.tools\wheelhouse' -PathType Container) {
        $qpIndex = @('--no-index', '--find-links', '.tools\wheelhouse')
    }
    & $qpPython -m pip --isolated --disable-pip-version-check --no-cache-dir install @qpIndex --require-hashes -r requirements-dev.lock
    if ($LASTEXITCODE -ne 0) { throw '开发依赖安装失败' }
    & $qpPython -m pip --isolated --disable-pip-version-check --no-cache-dir install --no-index --no-build-isolation --no-deps -e .
    if ($LASTEXITCODE -ne 0) { throw 'QuantPilot 可编辑安装失败' }
} finally {
    $env:TEMP = $qpOldTemp
    $env:TMP = $qpOldTmp
    $env:TMPDIR = $qpOldTmpDir
}
& .\scripts\check.ps1
```

## M4 环境增补（2026-11-13）

Python3.11.18、原dev/market安装版本与两份锁保持不变。新增可选UI：Streamlit1.67.0、Plotly7.1.0，
requirements-ui.lock包含35项完整依赖及官方PyPI wheel SHA-256，实际下载到.tools/m4-wheelhouse。
可在.venv使用`pip install --no-index --find-links .tools/m4-wheelhouse --require-hashes -r requirements-ui.lock`。
无UI的独立环境已验证核心CLI/指标/缓存可用，UI入口缺依赖明确返回2。

本次沙箱TEMP带花括号，setuptools editable构建将其误作变量名；临时改用项目.tools/tmp后成功，
未修改系统TEMP或全局Python。scripts/check.ps1/check-package.ps1原有临时目录管理仍保留。
Windows受限沙箱会让asyncio socketpair卡在accept；faulthandler已定位，UI/AppTest通过工具审批
在允许本机回环的环境执行，不修改系统代理、事件循环或防火墙。之后用户更新权限环境，追加复验成功。
浏览器工具一度因自动审批额度失败未执行，未绕过；恢复后同工具复验，结果见M4_REPORT。
浏览器关闭时Windows asyncio可能打印WinError10054，Ctrl+C返回非零但进程退出且端口释放；不隐藏诊断。

## M5 环境增补（2026-11-13）

执行工具aborted before dispatch已恢复；前次基线日志722通过、完整发行完成，无残留项目Python，
在干净6f9b4ab上创建codex/m5-ml-research。两名Sol额度停止后主代理接续，未绕过限制或买额度。
主会话模型/推理/速度未验证。

requirements-ml.lock为官方PyPI Windows x64 / Python3.11哈希锁：LightGBM4.7.0、SciPy1.17.1、
NumPy2.4.6、Narwhals2.28.0。只有前两项新增，后两项已有；所有旧分发版本与三份旧锁均未变。
最新SciPy1.18.1/NumPy2.5.4需要>=3.12，解析器在现有版本约束下选择兼容组合。
无需scikit-learn，未装GPU运行时。官方wheel在.tools/m5-wheelhouse，可离线安装：

```powershell
& .\.venv\Scripts\python.exe -m pip install --no-index --find-links .tools/m5-wheelhouse --require-hashes -r requirements-ml.lock
& .\.venv\Scripts\python.exe -m pip check
& .\scripts\check-package.ps1 -WithMarket -WithUI -WithML
```

新增quantpilot-research入口通过项目editable重装和独立wheel验证；不改全局Python。
发行探针先运行无可选依赖的核心/基线，再market、ML、UI；ML-only补验仅四项ML依赖和wheel。
实际CPU训练、模型字符串重建、同环境完整复验通过；不能据此保证不同平台/版本模型字节一致。
打包UI探针结束后服务停止；原bare-mode ScriptRunContext提示/中文重定向乱码不隐瞒。
第一次全回归时Decimal标志断言偶发失败及后续完整复验记录见M5_REPORT；根因未验证。
