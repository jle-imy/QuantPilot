# M9 增量验证记录

2026-11-15恢复：HEAD a466a50，工作区干净；doctor Python3.11.18 ok。
M8实现a1a9ecc与HEAD仅文档不同。实际核对5份日志SHA、73项冻结输入、wheel的71个源码，
wheel/sdist SHA均符合m8-artifacts；复用1128项基线，没有重跑基线或十组实验。
Get-CimInstance命令行查询受环境限制；Get-Process未发现python/pytest，未终止未知进程。
创建codex/m9-data-governance首次因.git只读失败，经正常工具审批成功；未绕过限制。

主代理集中分配单一pytest时段。开发定向、稳定后阶段集成，最终统一check与发行。

## 开发实测

- Sol A独占sources：20 passed/0.11s，实际退出0；sources mypy strict通过。
- Sol B独占temporal/retention：22 passed/0.93s，实际退出0；两源mypy strict通过。
- 主代理实际读源码并集成；首次定向静态检查发现DailyBarsResult字段应为provider、
  M8 schema字段应为ordered_feature_names、事件字段为event_evidence，修复后新10源strict通过。
  初始Ruff长行/默认构造/导入格式问题已按格式与共享不可变默认值修复。
- 主代理sources（含6个后续深验反例）+Sol A独立时间反例+gate/lineage/adapters：
  **60 passed/44.57s，退出0**，`.tools/m9-incremental-core.txt`。
- M2/CLI：首次**1 failed/4 passed，20.37s**，失败为测试错误期待DataValidationError，
  实际原M2完整性契约正确抛CacheCorruptError。保留原生产异常并更正测试预期。
  所有CLI在网络、子进程、写文件审计hook下通过，旁缓存哨兵不变。
  日志`.tools/m9-incremental-cli-cache.txt`保留首次失败。
- 最小修复/关联范围：M2、temporal、预测新入口、模型血缘：
  **18 passed/7.26s，退出0**，`.tools/m9-incremental-fixes.txt`。
  同时覆盖接收即时记录但处理后才可用、旧版本过时拒绝、模型训练截止与预测身份。
- 主代理定向mypy：10个治理源码+发行探针通过，无新增依赖。

## 独立审查限制

两代理按gpt-6.1-sol/medium启动，未更改主会话设置；速度未验证。
两者在交叉审查期间遇usage limit，未重试/替换代理/购买/绕过额度。
Sol A的5个独立审计测试已落盘，其后续pytest没有取得执行终态，**独立执行未验证**；
上述主代理60项包含这些反例，但不冒充Sol独立执行。
Sol B提供静态适配/血缘反馈，最终独立报告及复验未完成；主代理继续修复并保留原事实。
不覆盖M7/M8既有中断与输出丢失记录。

## 阶段集成与最后定向修复

- 全8个M9测试文件+旧cache_identity/research_audit/research_splits/backtest_causality/
  information_integration/fusion_dataset/fusion_models：**184 passed/92.34s，退出0**，
  `.tools/m9-integration-check.txt`。理由：只重测实际调用的旧接口，未重跑1128基线。
- 主代理后审补出许可范围反例：只用于预测的新证券数据被模型血缘误要求TRAIN许可，
  最小1项**先失败/10.80s**。修复为仅对MODEL的实际祖先传播训练用途，
  预测输入保留自己的用途门禁；该反例+原禁训模型祖先反例**2 passed/13.05s，退出0**。
  日志`.tools/m9-prediction-scope-before.txt`和`m9-prediction-scope-after.txt`。
  这是保守误拒修复，不是放松实际训练来源限制。

## 2026-11-16恢复：沙箱UI阻塞

第一次check.ps1静态Ruff/205文件格式与81源mypy通过，收集1221项；pytest输出停在UI前96%，
没有最终摘要。恢复时普通沙箱Get-Process只显示当前会话，主代理误以为无Python残留，
启动了一个UI最小诊断，造成两个pytest时段短暂重叠，违反单一时段约定；如实记录，不算成功。
本项目旧代码和M9源码未因重叠修改。上次pytest_cache/lastfailed是历史缓存，不据此认定新失败。

审批后的只读CIM确认旧完整工作进程29768（父16156）和诊断21052（父8984）仍在运行。
诊断的45秒faulthandler栈明确卡在socket.accept→_fallback_socketpair→Windows asyncio→
Streamlit AppTest初始化，符合项目M4已记录的沙箱回环限制。主代理按路径/父PID/命令核验后，
经工具审批只终止这两个工作进程；两exec实际返回-1。没有停止未知进程或修改系统/事件循环。
旧日志`.tools/m9-final-check.txt`及诊断`.tools/m9-ui-recovery.txt`保留，不冒充已通过全门禁。

相同UI单项在正常工具审批后：**1 passed/4.87s，退出0**，`.tools/m9-ui-approved.txt`。
因此无需代码修复或降低检查；随后申请完整check.ps1所需回环权限，作一次必要最终确认。
后续串行执行；沙箱内空进程列表不再作为跨会话无进程的证明。

经审批的完整 `check.ps1` 取得退出码 0。1221 passed/153.26s，0 跳过；原有1128项、
M9新增93项。Ruff检查和205文件格式检查通过，81个源码文件通过mypy strict，pip check通过。
日志为`.tools/m9-final-check-approved.txt`。原测试树50个文件与基点逐字节一致，M8协议73个SHA匹配。

2026-11-21发行前复核`.tools/m9-tested-source-hashes.json`中155项SHA，全部匹配。
项目子代理型号改为`gpt-6.2-sol`，保留`medium`，Python 3.11 tomllib解析与断言通过。

## 2026-11-21 独立复验与修订

- 新配置的独立代理取得唯一 pytest 时段。来源、独立时间反例、准入及血缘共 49 passed/5.24s。
  独立内联检查另外发现预测输入可以被省略、空信息查询可以越过操作时间。具体观察见[独立复验](M9_FINAL_INDEPENDENT_REVIEW.md)。
- 主代理对两个新反例执行 `pytest tests/test_governance_adapters.py -k 'cannot_drop_or_substitute or empty_information_checks'`，
  修复前 2 failed/9.54s。修复后完整执行 `test_governance_adapters.py` 与 `test_governance_gate_lineage.py`，
  35 passed/56.10s。独立代理随后用 `python -B` 重放七个场景，退出 0。
- 初次独立发行与上述审查并行，构建的是修订前源码。该次发行退出 0，回环端口 49752，
  结果保存在 `.tools/m9-final-package.txt`。最终验收另用修订后源码生成的 wheel。
- 原 155 项 SHA 中仅 adapters.py、lineage.py 和 test_governance_adapters.py 发生变化。
  该轮源码清单在 `.tools/m9-reviewed-source-hashes.json`。
- 实现检查点 `522cd65` 对应的 `& .\scripts\check.ps1` 通过。Ruff 检查和206文件格式检查通过，
  mypy strict 81源文件通过，1223 passed/141.95s（原1128+M9新增95），0跳过，pip check通过，退出0。
  完整日志位于 `.tools/m9-reviewed-check.txt`。

## 回测输入清单的关联复验

主代理将输入裁剪场景移至 M6。两只合成证券中，撤销第二只的展示许可后，完整回测审计拒绝。
使用同一回测 run_id，分别删除第二只证券的记录、借用第一只的记录，两种修改均错误放行。
新回归在修复前取得 1 failed/5.17s，原因是被裁剪的清单仍被接受。
修复后重跑适配器和准入血缘两个文件，36 passed/64.04s，退出0。日志分别为
`.tools/m9-backtest-roots-red.txt` 和 `.tools/m9-backtest-roots-green.txt`。
独立代理再以 `python -B` 核实原 M6 与治理回测结果和运行身份一致，完整清单75项，
正常研究可用，裁剪或替换均拒绝。参见[复验原始观察](M9_FINAL_INDEPENDENT_REVIEW.md)。

`522cd65` 对应的包验收退出0，UI回环端口54744，日志为 `.tools/m9-reviewed-package.txt`。
最终验收采用修复提交 `640986c`、单独的源码清单 `.tools/m9-release-source-hashes.json` 和独立发行目录。
同一 PowerShell 调用先执行 `check.ps1`，仅在其退出0时启动发行脚本。完整质量门禁取得
1224 passed/135.12s，0跳过（1128项原有回归、96项M9新增），Ruff 静态检查、206个文件格式检查、
81个源码文件 mypy strict 及 pip check 全部通过。日志位于 `.tools/m9-release-check.txt`。

`& .\scripts\check-package.ps1 -WithMarket -WithUI -WithML` 生成 sdist 和 wheel，
独立环境模块/console、离线 M9 治理基线、许可拒绝及非法参数均通过。无 ML 基线、安装锁定依赖后的
CPU LightGBM 运行及重放、实际 AKShare 导入、AppTest、回环端口64585的 HTTP 健康探针均通过。
脚本停止服务并退出0。发行日志为 `.tools/m9-release-package.txt`。81个 wheel 源文件及
`py.typed`、164个 sdist 输入文件与工作区逐字节匹配。详见[最终产物与日志摘要](validation/m9-artifacts.json)。
