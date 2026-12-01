# M7 增量测试记录

2026-11-14恢复：Git干净，HEAD 7aa6cb6、实现d1ef9ec，无项目Python残留进程；doctor Python3.11.18正常。
git diff d1ef9ec HEAD -- src tests scripts pyproject.toml MANIFEST.in无差异。
旧完整942项/77.62秒与发行日志SHA-256分别为
eed64a29c1bbec743f5865ba8bf58bae28687ac00182c60a622cb8e364fcc9e5、
1a0bd81ab18304d40f0cfb9176940b98c022b6a6cc69dfd094377fd03d62cf63，匹配已提交M6证据。
以上是复用基线，不是M7新执行；没有重跑旧全量测试。创建codex/m7-information-events。

后续记录每次测试范围、原因、实际结果。完整门禁和发行仅在全部代码稳定后由主代理统一执行。

## 开发与阶段集成（本轮实际执行）

| 范围/原因 | 实际结果 |
|---|---|
| Sol A store初稿 | 35 passed/0.24s |
| store新增资源上界后相关复测 | 36 passed/0.26s |
| Sol B sentiment/aggregate初稿 | 36 passed/0.22s |
| 追加前缀/未来关系测试后相关复测 | 39 passed/0.18s；随后拆分测试定义未重复pytest |
| 主代理M5/M6接口与CLI首轮 | 32 passed/2.66s |
| 序列化/Decimal上下文修复、新增训练隔离及因果重放审计后，情绪/聚合/接口/CLI | 77 passed/3.18s |
| 独立时间表、晚到/跨日、未知发布时间、错误映射/权限边界 | 14 passed/0.09s |
| 全部M7+原research_splits/backtest_causality/backtest_event_audit阶段集成 | 192 passed/19.40s |
| 九个合成时间线+M5矩阵/折+M6完整因果重放 | 全部一致，validation/m7-experiments.json |

定向测试均按单一pytest时段串行。两子代理没有运行全量或安装；主代理检查了实际文件并运行上述集成。
阶段集成包含M7 127项和受影响旧接口65项；没有扩展无关M0～M4测试。

开发静态检查曾发现长行/导入排序/可变长tuple推断/B008默认对象等问题，格式化、类型注解及模块默认实例修复。
最后实验脚本输出长行在阶段集成静态检查报告后拆行；没有为此重跑pytest。
主代理在正式集成前发现timedelta编码与外部Decimal traps问题，先修复并补失败反例再运行相关测试。
本轮已记录的pytest运行均通过，没有删除/skip测试或弱化旧测试；原静态诊断不隐藏。细节见M7_TEMPORAL_AUDIT。

## 最终完整质量门禁（仅一次）

命令`& .\scripts\check.ps1`，日志`.tools/m7-final-check.txt`，退出0。
1069 passed in 74.70s，0跳过；其中旧942项原测试保留，新增M7 127项。
Ruff lint通过；format 155 files already formatted；mypy strict 64源文件通过；pip check无损坏依赖。
原M5/M6/UI源码与旧测试无变更，最后仍全量确认兼容性。此结果是M7实际执行，不是复用M6日志。

## 集中独立发行（仅一次）

`& .\scripts\check-package.ps1 -WithMarket -WithUI -WithML`退出0；原日志.tools/m7-final-package.txt。
sdist→wheel→独立最小venv→M5/M6/M7无ML入口→market锁→实际CPU ML→UI锁/AppTest/HTTP依次通过。
M7模块和console四命令均实际执行；无真实行情请求。UI服务端口58848，检查后停止。
额外逐字节核验wheel64源文件及py.typed、sdist119代码文件匹配工作区；完整SHA见validation/m7-artifacts.json。
原942项测试未删除/修改，旧research/backtest/ui源码无差异。本轮无重复全量、无重复打包。
最终文档在打包后写验收结果，不改变已测试代码；未因文档更新重跑门禁。
