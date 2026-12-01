# M9 准入、历史时间与删除审查

初审日期 2026-11-15，补充独立复验日期 2026-11-21。记录范围为合成工程验收。

## 独立性与实际发现

Sol A独占sources，独立只读审查Sol B的temporal/retention，完成
[M9_SOURCE_TIME_REVIEW](M9_SOURCE_TIME_REVIEW.md)和5个负向/边界测试。
它发现available_at很早但recorded_at很晚仍被放入早期查询，Sol B补recorded门槛。
Sol B独立只读主代理适配/血缘，指出先查询后许可、缺快照抛StopIteration、raw创建可早于接收、
旧快照可伪装成历史时点当前版本。主代理分别补前置准入、明确GovernanceError、创建时间核对、
snapshot_as_of选择一致性；M8字段名问题在集成静态检查中同时修复。

两者在交叉审查后段均遇usage limit。Sol A后续独立pytest未取得终态；Sol B完整审计文档/复验未完成。
没有切换代理绕过额度。主代理读实际代码、执行独立编写反例并补测试，不能将这些执行改称Sol独立验收。
原M7/M8中断事实保留。以下是主代理最终代码审查及测试映射，不宣称完整双人独立复验。

主代理后审另发现预测独有来源误继承TRAIN的保守误拒：先用双证券反例取得1项失败，再将训练
许可传播限定于MODEL实际祖先；该反例和原禁训祖先反例2项通过。未放松实际训练来源限制。
追加合成来源反向冒充REAL_VERIFIED的类别一致性检查及反例，相关2项通过。

11 月 21 日，新的 `gpt-6.2-sol / medium` 独立复验通过 49 项指定测试，另行构造的两个
反例揭示了预测血缘可遗漏输入、空信息查询可接受未来时点。主代理修复后，复验者独立重放七个
场景，核实省略、调换或裁剪预测输入均被拒绝，预测独有输入仍能按实际用途判定，空查询在
合法边界返回与 M7 相同的结果。具体输入、观察和执行范围见[独立复验](M9_FINAL_INDEPENDENT_REVIEW.md)。

随后主代理用相同方法检查 M6。双证券回测中仅第二只证券受展示限制，完整审计返回 deny。
直接移除该证券的输入分支或借用第一只证券的输入导致 allow。现有回测治理摘要已绑定原 M6 run_id
及输入清单中每个节点的资产、内容及快照身份。专用回归覆盖两种修改。

## 边界与反例

| 检查 | 具体拒绝或保持行为 / 证据 |
| --- | --- |
| 未知权限 | 未登记来源、unverified/review/expired、缺证据/冲突均非allow；require_access抛错；CLI非零 |
| 具体用途 | DISPLAY允许不带来TRAIN；CACHE不带来RETAIN；RESEARCH不带来REDISTRIBUTE；来源和集成测试 |
| 证据追溯 | source identity、policy、rights_holder、observed、有效窗、intended_uses逐项匹配；嵌套对象重验 |
| 政策变化 | as_of选有效最新policy，旧资产版本待审，保留原记录；不因旧缓存曾通过继续准入 |
| 来源伪造 | 改source_id/identity/data_class/content/snapshot、真实未确认冒充合成均阻断；adapter另核对实际provider/证券/receipt载荷 |
| 发布时间 | received/recorded/available分离；发布时间早不意味着系统早接收；时区显式、边界精确 |
| 当前历史导入 | IMPORT在实际导入时接收记录，不能回填更早；历史预测请求在导入前拒绝 |
| 修订污染 | 连续版本/前驱、来源/经济日期一致、追加顺序；环/跳号/同内容伪修订/倒序拒绝；未来追加不改过去snapshot_id |
| 保留策略 | permanent/until/conditional/unknown/expired/review分开；截止点拒绝，未知条件待审，证据与本来源绑定 |
| 血缘遗漏 | DAG缺前驱、跳过FEATURES或FOLD、模型训练hash错配、早创建晚接收拒绝；精确raw snapshot绑定 |
| 派生绕过 | 模型祖先TRAIN和DERIVED检查，另用独立derived_permissions；原文展示权不推导模型展示权 |
| 模型/预测 | 实际M5/M8 fit后绑定training/model身份；预测拒绝被改模型载荷和早于模拟fit_cutoff的日期 |
| 多源 | 多证券原始价格和多个新闻来源保留分立身份；其中一个来源拒绝训练阻断模型 |
| 副作用 | 全11条CLI在socket/subprocess/file-write/mkdir/remove审计hook下执行，旁缓存哨兵不变，无可选重依赖导入 |
| 删除dry-run | preview恒executable=false，含派生ID；没有文件读取、扫描或删除 |
| 删除演练 | 唯一新临时目录内3个人工文件；成功删除与0～3次故障回滚均核对内容/SHA/audit，邻接用户文件不变 |
| 旧兼容 | 新接口调用旧M2 envelope、M5七列/时间折、M6账本、M7 as-of、M8矩阵；旧核心文件逐字节保持 |

## 审查范围与剩余限制

非因果研究省略historical_at仍必须通过来源/用途/保留；严格研究适配器总检查模拟历史时点。
原事件构建采用保守预检全部提供receipt，许可检查不是只看文件是否存在，也不拿软件开关当权利证据。
合成fixture的权利与时间均为人工测试声明；真实身份和条款的核验仍需权利方凭证及人工审查。
所有外部来源在本项目仍未取得可执行真实接入许可，未请求任何真实行情或新闻端点。

没有对恶意任意Python篡改整套一致对象、假合同、篡改系统时钟或敌对并发文件系统替换的安全证明。
hash只验证一致性；血缘结构审计不能认证外来native模型真实训练历史。仅支持本地受审fit路径。
不存在真实数据删除或自动将模型转M6订单入口；M9回测适配限制为内置非预测策略。
来源登记/治理状态是内存契约，没有持久化权利数据库或自动撤销通知；每次新操作重新评估传入当前政策。
未实现针对真实许可义务的自动法律解释或自动删除推断；不把未知义务当作已解除。

执行范围、首次失败、修复与最终门禁证据见[M9_TEST_LOG](M9_TEST_LOG.md)和[M9_REPORT](M9_REPORT.md)。
