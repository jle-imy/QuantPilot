# M7 → M8 独立时间与数值边界复验

2026-11-14。Synthetic Information Only — Not Real News Evidence。

本次审查由新的独立子代理完成，未参与 M7 原模块实现；只读源码和既有测试，
可写范围仅本文档。没有修改源码、测试、依赖或历史报告，没有真实行情、新闻或交易接入。
M7 原最终交叉复验因 usage limit 中断的事实仍然成立，见 M7_REPORT、M7_TEMPORAL_AUDIT；
本次是 M8 授权后的新增复验，不追改原来的完成状态。

## 实际静态审查

已阅读 AGENTS、M7_EVENT_SPEC、M7_TEMPORAL_AUDIT、M7_REPORT、NEXT_STEPS，
并核对 M7_STORE_REVIEW、M7_SENTIMENT_REVIEW 和本轮用户原始授权。
逐项检查 information/contracts.py、store.py、aggregate.py、sentiment.py，
以及四个对应测试文件；另检查 indicators/precision.py 和 research/contracts.py 的编码路径。

| 边界 | 实际检查结论 |
|---|---|
| received_at / UTC / DST | utc 拒绝无时区、不存在本地时间；比较先转 UTC，保留原 offset；DST fold 两次瞬时可分别查询。 |
| 同刻接收 | 日志以 UTC 接收时刻、全局唯一正整数序号严格递增；查询包含等于截止瞬时的全部接收。 |
| 修订、撤回、重传 | 版本连续且引用前版；撤回保留映射且不复活；同版本重复比较除传输身份外全部事实，重复旧版不覆盖新版。 |
| 未来映射、转载 | as-of 先按 available_at / known_at 过滤；转载目标须已接收，历史联合图拒绝循环；未来关系不进入历史可见对象。 |
| 快照身份 | hash 只含 schema、查询时间和可见事件，不含全日志或 duplicates_ignored；原始 offset 文本不同不要求 hash 相同。 |
| 首接收窗口 | 聚合使用首版 received_at 的开左闭右窗口；修订、撤回和重传不重置锚点。 |
| Decimal 修复 | score 与均值使用独立 indicator_context；不继承外部 precision、traps、指数界限或 flags。 |
| JSON 修复 | window_seconds 由整数秒和 Decimal 微秒计算，不经过 float；规范编码将 Decimal 保留为字符串。 |
| frozen 篡改 | store 构造、append、as-of、log_hash 和聚合入口重验嵌套对象；frozen 声明本身不被当作完整性证明。 |

未发现新的具体缺陷；此结论限于以上实际阅读的实现和边界。

## 实际执行与未验证项

获主代理唯一 pytest 时段后，实际执行一次：

```powershell
& .\.venv\Scripts\python.exe -m pytest tests/test_information_store.py tests/test_information_sentiment.py tests/test_information_aggregate.py tests/test_information_boundaries.py -q
```

结果：退出 0，**92 passed in 0.38s**。完成后立即向主代理释放测试槽。
四文件覆盖正常、边界及拒绝路径，包括 UTC 等价瞬时与 DST 回拨/不存在时间、
修订/撤回边界、重复元数据冲突、未来关系扰动、深层 frozen 篡改、
独立手算 1/3 和 -1/6 参考、hostile Decimal traps/指数界限及微秒窗口 JSON。
这是本次独立执行结果；未改写既有测试，也不把旧全量或作者测试算成本次执行。

本次完成上述范围的独立静态审查与定向重验，后续 Decimal/JSON 修复也获得本次复核。
本次未执行新编写的专用反例；使用并独立阅读既有反例及手算预期，不能据此宣称穷尽所有输入。

本次不执行完整门禁、发行、浏览器检查或 M8 模型训练；不审查真实来源真实性、
权限或接收日志外部认证。仅有快照不能证明首接收时刻真实，hash 不能证明来源真实。
M5/M6 适配层独立审查由主代理另行分派，不包含在本文结论内。
