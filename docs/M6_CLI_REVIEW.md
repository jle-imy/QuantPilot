# M6 CLI 副作用测试复审

日期：2026-11-13。独立审查只修改 `tests/test_backtest_cli.py` 与本报告；未改生产代码、
未安装依赖、未运行完整回归或发行验收、未进行 Git 提交。

## 实际失败与根因

修复前单独运行
`.venv/Scripts/python.exe -m pytest tests/test_backtest_cli.py::test_module_from_other_cwd_no_files_network_optional_imports -q`
得到 **1 failed**。实际调用链：

`run_scenario → run_research → platform.platform → win32_ver → _syscmd_ver → subprocess._get_devnull`

Python 3.11.18 的 Windows 平台信息探测调用 `os.open(os.devnull, os.O_RDWR)`；
审计参数为 `('nul', None, 130)`。测试把 null 设备的读写打开误判为普通文件持久化写入。
该失败不能作为回测写缓存或请求网络的证据；没有修改或屏蔽生产平台信息收集。

## 修正与验证边界

审计 hook 仅对路径精确等于 `os.devnull`、且没有 CREATE/TRUNCATE/APPEND 标志的打开操作放行。
普通文件创建、哨兵缓存覆盖、目录修改、socket 连接/绑定及 DNS 查询仍被拒绝。
测试主动尝试普通文件创建与缓存覆盖，确认两者确实被 hook 拦截，避免仅凭 hook 存在声称防护有效。

从临时目录用真实隔离 Python 子进程 `-I -B` 执行三种入口：

- 合成 prediction 场景，真实运行 M5 零/均值模型与逻辑时钟预测。
- 合成 noise 场景，运行无预测基线。
- 非法 observations=119，返回2、stdout为空、stderr明确说明合法范围。

每个入口运行两次并比较 stdout；临时目录预置 cache/sentinel.json，逐次核对原字节、
mtime_ns 与目录清单不变。子进程拦截 AKShare、Streamlit、Plotly、NumPy、pandas、LightGBM、
SciPy、Narwhals、sklearn 的可选导入。成功入口 stdout 为合法合成 JSON、stderr 为空。
这里的无网络结论限于 Python 审计 hook 可观察的网络操作，不声称构建了操作系统安全沙箱。

中间一次新增失败断言曾错误要求 stderr 包含英文 error；实际 CLI 正确输出
`observations must be an integer in [120, 500]`。已改成核对该实际边界说明，没有删除或跳过失败路径。

## 实际结果

- `python -m pytest tests/test_backtest_cli.py -q`：**8 passed，4.70秒**。
- `python -m ruff check tests/test_backtest_cli.py`：通过。
- `python -m ruff format --check tests/test_backtest_cli.py`：通过。

完整回归、mypy 与发行检查由主代理集成后执行；本次未验证。事件审计修复尚未在本次 CLI 子任务中复验。

## 后续独立事件审计复验（另一次任务）

本节独立于上面的原始 CLI 修复任务。只读检查实际 `backtest/audit.py`、`engine.py` 新增
event_hash/research_events 字段与 `tests/test_backtest_event_audit.py`，没有修改生产或测试文件。

严格解码拒绝重复 JSON 键、非有限常量、未知字段与错误标量类型；规范序列化比较使隐式类型
转换无法悄悄通过。逐日重放按稳定证券顺序重建开盘、撤单、成交、订单生命周期、收盘、预测、
决策、提交、估值和终止到期，并与最终 orders/fills/curve/ledger 核对。
研究事件还检查训练日期、标签严格截止、训练/模型/配置/特征身份与当前证券历史前缀。

实际执行：

- `python -m pytest tests/test_backtest_event_audit.py tests/test_backtest_cli.py -q`：
  **35 passed，6.69秒**（新增事件故障注入27项、CLI8项）。
- 独立最小脚本构造真实零费用合成账本与120观测的均值预测场景，实际拒绝以下8项反例：
  改写成交 notional、将订单状态改为 expired、伪造决策 ledger_hash、将开盘容量改为 bool、
  用未来成交后的账本在过去估值、改写预测 training_hash、改写预测 config_hash、
  将训练标签可得日期改至2099年。
- 脚本对篡改后的事件重算 event_hash；研究事件反例同时更新 research_events 副本，
  训练/预测绑定反例仍由实际语义检查拒绝，不能仅归因于摘要或副本不一致。
- 原先“未来账本可在过去估值”反例现明确报错 `valuation precedes last fill time`。
  原先篡改事件载荷而审计通过的问题现有严格载荷与重放测试覆盖。

本次范围内未发现新增阻断问题。这个结论是对合法引擎结果内部证据一致性的复验；
不是独立重写一套成交/账本数学参考，也不认证原始来源、外部研究记录真实性或授权。
审计重放仍复用 execution 数学函数，独立手算账本验证应另见相应账本审查报告。
整体一致地替换输入事实、研究证据和各项内容身份，不应被描述为可由 hash 或内部重放鉴真的攻击。
真实历史可得性仍未验证；任意调用者 Python 策略不是安全沙箱。没有执行完整门禁、发行检查或
额外 LightGBM 训练，后续由主代理集成验收。
