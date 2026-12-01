# M9 Sol A 对时间与保留模块的独立审查

日期2026-11-15。审查者负责sources，不编辑被审查的temporal.py/retention.py。
本审查仅验证离线工程语义，不为历史接收声明或真实删除签发凭证。

## 时间反例与冻结解释

初读发现一个具体未来证据反例：构造SYNTHETIC AvailabilityEvidence，received_at与available_at
为t0，recorded_at为t1>t0，sealed_at=t1。原evaluate_availability(snapshot,t0)返回allow，
原snapshot_as_of((snapshot,),asset_id,t0)返回该快照，因只比较available_at而使用了未来才记录的证据。
已向主代理与Sol B报告；主代理要求recorded_at也必须<=historical_at。
独立测试`test_future_recording_is_not_available`保留该反例，修复由Sol B负责。

同时排除了一个表面可疑但不构成缺陷的情形：recorded_at=t0、sealed_at=t1>t0。
主代理冻结解释允许今天封存当年同时记录的日志，重建当年状态；封存时间须<=实际操作as_of，
由统一gate检查。不能把这种重建描述为“当年已经封存”，也不能把今日IMPORT包装成当年接收。
独立测试`test_later_seal_can_reconstruct_contemporaneous_recording`明确保留该允许语义。

进一步静态检查：RECEIPT和IMPORT要求received_at=recorded_at；修订链要求连续revision与精确
supersedes，来源身份/类别/经济日期保持，received/available/recorded严格递增；内容不变的新修订
被拒绝；append序列按sealed_at非递减，完全相同快照幂等。没有发现可借乱序链、分支、伪修订
或IMPORT回填绕过上述检查的独立反例。这是有限审查结论，不是穷尽证明。

## 保留与删除检查

静态检查UNTIL采用含起点不含截止点；UNKNOWN/REVIEW不可执行；CONDITIONAL未知待审、false拒绝。
版本历史显式supersedes，重复版本、分支、相同生效时刻拒绝。独立测试另验证截止点与未知条件。

删除预览仅返回调用者提供的后代ID且executable=False；演练API不接受任意目标路径，
只在本次创建的专属临时目录写入3个人工文件，检查内容和路径，失败回写自产内容并留audit。
静态检查含符号链接和Windows reparse point拒绝；没有发现普通路径穿越至旁文件的入口。
独立测试使用tmp_path内的旁文件作为sentinel，模拟删除2项后失败，验证恢复3项、审计存在及旁文件不变。
并发恶意进程在检查与写入之间替换路径属于剩余文件系统竞态限制，不能把内存API当OS隔离边界；
本轮不提供真实删除入口。

## 实际验证状态

独立审计测试文件：`tests/test_governance_source_audit.py`，Ruff检查通过。
pytest尚待主代理分配单一时段，不能将静态推断冒称测试通过；完成后在此补充实际结果。

主代理补记：分配下一时段后Sol A遇usage limit，未取得该代理后续pytest终态，独立执行仍未验证。
主代理实际执行包含这5个独立编写反例的60项增量检查，退出0；只证明主代理执行，
不替代独立执行。Sol B最终交叉审查同样额度中断。原初读发现与已完成静态分析保留。
