# M8 增量验证记录

恢复607cc4f，代码与9229d8f无差异；Git干净，无项目Python遗留，doctor Python3.11.18正常。
validation/m7-artifacts.json记录的完整/发行/阶段集成三个SHA均与实际日志一致；复用1069项历史基线，未重跑。
创建codex/m8-feature-fusion，主会话模型/推理/速度未验证且未更改；两名新Sol/medium独立审查者，速度未验证。

- 独立M7时间侧：4个定向文件92 passed/0.38s。
- 独立M7适配侧：integration20 passed/1.46s及两次内存范围探针，不是全量门禁。
- 原全注册表待授权来源阻断历史矩阵：test_fusion_prerequisites先1 failed/0.32s；最小修复后
  新反例+原integration21 passed/1.53s，保留used pending/denied拒绝。不是提前可见漏洞。
- M7全snapshot保守训练身份在M8另用实际相关事件/选定特征身份收窄，不修改旧快照hash。

各pytest按主代理分配时段串行；后续按模块记录，最终稳定后统一完整门禁和发行。

## 开发增量（非最终门禁）

- 契约+数据集32 passed/10.39s；模型9 passed/8.32s，含三个schema实际CPU训练/确定性复验。
- runner9 passed/10.30s，含手算误差、篡改拒绝、验证评价先于final fit且final只评价一次。
- CLI首次2 passed/1 failed：platform.system本机gethostname被过宽hook阻断。
  收窄后最小1 failed：Windows平台探测打开nul被误判写文件。
  实际只读探针捕获精确cmd.exe /c "ver"，放行该固定无cwd/env本机查询及非创建nul访问；
  最小1 passed/2.85s，全CLI4 passed/4.11s。网络/正常写文件/任意子进程探针仍被阻断。
- 转载祖先许可新增反例先2 failed/1 passed/3.31s；FusionSample补查实际来源训练许可后
  3 passed/2.95s，包含未来转载关系不改变历史训练hash。
- Sol独立M8静态审查完成；三文件定向pytest启动但工具包装丢失session及最终stdout，
  只捕获6个通过点，最终退出状态未验证；未重跑冒充证据。PID随后被PowerShell复用，
  通过进程名和命令行澄清，未停止pytest。主代理确认无python后开始阶段集成，无并发pytest。
- 主代理阶段集成：全部六个M8文件 + M7 integration + M5 contracts/dataset/splits/models/lightgbm，
  **172 passed/33.02s**，日志`.tools/m8-integration-check.txt`。原1069项尚未作为本轮最终门禁重跑。
- 定向Ruff修复长行/导入格式后通过，mypy strict七个fusion源文件通过；未新增依赖。
  Windows标准库内存探针成功，仅查询本进程，无正式训练。

完整检查、发行和正式实验结果在实际完成后追加，不把开发增量当作最终验收。

- 最后补强：迟到事件直接塞入过去行被拒绝；测试期正文变化后实际CPU模型/预处理/hash不变。
  两个定向用例2 passed/2.96s；其中一个是新增模型用例，另一个补强已有泄漏用例。
  之后开始单次check.ps1，不重复旧完整基线。正式实验与检查均只读冻结源码，输出目录独立，
  只有一个pytest运行；资源诊断为当次实测，不宣称独占机器的基准成绩。

## 最终门禁与续跑复核（2026-11-15验收）

- check.ps1一次通过：1128 passed/89.40s、0跳过；原1069+新增59。Ruff176文件、mypy71源、pip check通过。
- check-package.ps1 -WithMarket -WithUI -WithML集中一次，到达全部步骤后的Package check artifacts终点。
  无ML最小环境、明确缺ML失败、M5/M6/M8实际CPU、M7模块/console、market锁本地导入、
  M4 AppTest及HTTP55003均通过，服务停止，无真实请求。旧执行session恢复后失效，父进程退出码未再取得；
  终点标记及产物独立复核支持步骤成功，不重复发行。
- 正式十场景全部封存且语义审计通过，总1563.77s；每场景一次native fit/evaluate，
  audit仅重预测冻结模型。保留全部好坏分数、覆盖、每折样本及完整身份，未改冻结参数。
- 主代理独立逐字节检查：wheel71源码+py.typed；sdist131 Python+3 PowerShell；锁/元数据一致。
  协议73个文件hash仍等于最终代码，10个场景文件SHA匹配summary。未重算正式测试获取好分数。
- 原始日志只在.tools；可提交索引docs/validation/m8-artifacts.json，全部指标见M8_RESULTS和合成JSON。
  结果数学独立复核见M8_RESULTS_REVIEW，不覆盖先前独立pytest输出丢失事实。
- 新Sol仅用Fraction/90位Decimal：10场景/40折/1910行/9550预测/1920数值比较通过，
  最大差1.4391E-35，退出0；主代理完整读脚本并复跑，同样退出0（不是训练或正式test再评价）。
  日志`.tools/m8-independent-results-root-check.txt`；只读结果数学核对不代替先前丢失的独立pytest。
- 最终暂存diff只读调用一次返回aborted before dispatch。一次只读状态探测成功，确认未提交HEAD、
  24文件暂存完整、无相关进程，后续审阅/提交恢复；没有循环重试、改执行渠道或重跑验收。
  实现检查点a1a9ecc，验收文档及交接随后独立提交；异常根因未验证。
