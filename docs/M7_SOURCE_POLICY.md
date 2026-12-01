# M7 来源与文本使用边界

2026-11-14。Synthetic Information Only — Not Real News Evidence。

本轮只有人工构造的内存新闻与转写片段。SourceSpec仅接受is_synthetic=True、
access_method=synthetic_fixture；没有网络Provider、URL输入、真实直播、音频下载、ASR或远程LLM。
固定证券主表000000.SH/SZ/BJ仅是人工身份，不表示真实上市公司。

SourcePolicy分别记录storage/training/redistribution四态：verified、pending、not_applicable、denied；
同时记录retention_days（未知为None）、evidence与checked_on。verified要求有日期和非空证据，
但这些字段只保存声明，不证明声明真实。默认N/A仅适用于本项目自编合成样本，绝不是外部来源授权开关。
拒绝storage=denied的来源；研究适配另拒绝training=pending/denied。即使写verified也无法启用真实来源。
M8接续修订：M7原实现检查整个注册表；独立复验确认未用待授权来源也会阻断矩阵。
2026-11-14收窄为实际使用来源，仍拒绝使用未获训练许可的来源；M8还核对去重用到的转载祖先。
保留原审查记录M7_M8_ADAPTER_REVIEW，不把该保守限制误称提前可见漏洞。
本轮没有持久化服务，retention_days不冒充已实施的自动删除机制；无分发原文的外部出口。

公开访问不等于保存、训练或再分发许可。东方财富行情落盘授权仍未确认；本轮未新增真实行情请求、
文本抓取或保存。未来外部接入需要另行核验来源身份、合法访问方式、适用许可、用途与保留期限，
建立实际接收日志、权限执行与删除机制；不得把文件修改时间或发布时间回填为历史接收证据。

正文上限8192字符，拒绝非法UTF-8代理字符。日志最多32来源/10000接收记录。文本只做固定token解析，
不执行shell、跟随链接、加载插件、下载模型或把自然语言买卖指令变成订单。SYN_POS等标记的行为
只是公开冻结的合成规则；后续LLM接入需要独立的非可信文本隔离设计。本轮没有这种接入。
