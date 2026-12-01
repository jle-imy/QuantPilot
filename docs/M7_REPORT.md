# M7 离线信息事件工程验收

2026-11-14；分支codex/m7-information-events，继承M6验收7aa6cb6（实现d1ef9ec）。
**Synthetic Information Only — Not Real News Evidence**。
M7功能、主代理审查、1069项完整门禁及独立发行验收通过。
最终Sol独立交叉复验因额度中断未完成；本报告明确保留此验收限制，不宣称全部独立复核完成。

## 交付内容

- 标准库information包：来源/许可、版本接收日志、UTC as-of、修订/撤回/重传/转载、映射及转写时钟。
- 显式SYN_POS/NEG/NEUTRAL规则与首接收时间窗口；无事件/未知/零/冲突/pending/withdrawn分开。
- M5可选14列矩阵与严格时间折，保留原七列定义、审计和标签边界；数据hash/训练hash分开。
- M6固定合成16:00时钟、事件信号策略及完整信息重放审计；原风险/费用/成交/账本不改。
- query/replay/research/backtest四个离线JSON入口、九条内存场景、显式实验记录与独立wheel探针。
- 时间契约、来源边界、审查发现/修复、测试执行与恢复文档齐备；无新依赖。

字段、版本、精度、未知状态、规范JSON及窗口语义见M7_EVENT_SPEC；真实来源边界见M7_SOURCE_POLICY。
18类场景覆盖与刻意泄漏反例见M7_TEMPORAL_AUDIT；原作者模块记录保留，不覆盖原审查发现。

## 实际开发与独立性

主代理完成接口冻结、公共契约、M5/M6适配、CLI、集成审查、修复和验收；主会话模型/推理/速度未验证，
没有更改会话设置。两子代理请求gpt-6.1-sol/medium，速度未验证；始终不超过两名，独占文件，pytest串行。
Sol A完成store及36项当时测试，Sol B完成sentiment/aggregate及39项当时测试（之后拆分测试定义）。
交叉只读审查阶段两者均遭usage limit；A发回适配层初步反馈及两条建议，B未完成存储交叉审查。
主代理已修复原始问题并补反例；**最终独立交叉复验未完成**，不将主代理测试冒充独立验收。
没有重试代理、购买额度或绕过限制。

## 测试与实验

复用旧942项基线的提交、干净源码与日志SHA已核验，没有为M7重新建立全量基线。
开发定向32项、修复后相关77项、额外边界14项通过；阶段集成M7全集合及受影响M5/M6共192项通过/19.40秒。
静态检查新10源文件mypy strict通过。实际范围、理由及静态修复见M7_TEST_LOG。
九个合成时间线精确重放通过；实验摘要在validation/m7-experiments.json，原产物在.tools/m7-experiments-d6a63906c33043c68da57cfa6564adec。
研究交付矩阵/折不训练新模型；模拟盈亏、情绪、来源冲突计数均不证明真实预测能力。

## 限制及后续

真实行情落盘许可仍未知；无真实新闻、行情请求/保存、ASR、第三方模型服务、付费调用或交易。
许可字段/hash不证明真实性或授权，事后导入接收时间不能回填发布时间。来源元信息在store内固定。
不支持真实分钟交易时钟、流式ASR、撤回后复活、历史联合环转载关系；有界内存日志无持久化服务。
M5只提供新schema矩阵/折，未训练事件特征模型，不把新列强塞旧七列模型。
UI源码未改；本轮发行已检查旧UI入口，但没有新的浏览器视觉验收主张。
后续优先在额度可用时做只读独立交叉复验，再考虑另行授权的外部接入设计；不自动启动新阶段。

## 最终证据与检查点

`scripts/check.ps1`仅执行一次、退出0：1069 passed/74.70秒，0跳过；旧942+新增127。
Ruff lint通过、format155文件、mypy strict64源文件、pip check通过。
`scripts/check-package.ps1 -WithMarket -WithUI -WithML`仅执行一次、退出0：

- sdist构建wheel、独立venv安装及py.typed/console入口验证通过；无ML环境M5/M6/M7实际可运行。
- M7 query/replay/research/backtest模块和console入口全部实际执行，错误输入返回2且stdout无伪成功JSON。
- 原market锁定依赖导入检查通过，未发出真实行情请求；所有可选包由现有本地wheelhouse安装。
- 原M5及M6实际CPU ML研究/回测与重放通过，M7没有新增模型或自动训练事件特征。
- 原M4 AppTest默认三图及完整历史后裁剪通过；HTTP loopback端口58848健康检查通过、服务已停止。
- wheel的64个Python源文件及py.typed、sdist的119个src/tests/scripts代码文件与测试工作区逐字节一致。

发行目录`.tools/package-check-0b48511e220a443d9ae4d120a761d121`；源码包包含全部新模块、六个M7测试文件和两个脚本。
wheel SHA-256 `3db742c70b4473c5d77d6abd294636f3d5b6679cd64fbd41c3463665a3e88327`；
sdist SHA-256 `eb5c81f4cad25b91fba12d59db9cceb34561bded40af16b7ea3892b2b03173f6`。
日志、集成和实验SHA保存在validation/m7-artifacts.json；原日志/环境/构建物留.tools，不提交。
验收文档在打包完成后补充结果，因此源码包中的报告为当时草稿，代码字节身份不受影响；不为文档更新时间重复打包。

合成实验：80行14列、训练45行、评价15行，未训练新模型；平稳价格事件示例3笔模拟成交、
最终现金99874.12，因果重放一致（包含费用及仓位再平衡，绝不代表真实市场盈利证据）。
九个时间线的每个首接收前/版本接收边界均精确重放；18类场景及错误反例由127项新增测试覆盖。

实现检查点`9229d8f`（feat: add causal synthetic information events and research adapters）。
验收证据检查点以`docs: record M7 validation and independent review limitation`创建，
可用`git log -1 --oneline -- docs/M7_REPORT.md`定位准确编号。提交前明确列文件并检查暂存diff。
验收提交只含文档与合成摘要，不含环境、日志、wheel、缓存、模型或原始行情；未推送、未合并main。
