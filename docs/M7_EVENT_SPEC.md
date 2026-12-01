# M7 离线信息事件契约 v1

冻结日期2026-11-14。Synthetic Information Only — Not Real News Evidence。
仅合成内存事件，无网络、录音、下载、远程模型或隐式落盘；核心标准库。

## 身份、时间与版本

SourceSpec保存来源ID/类型及许可元信息；InformationEvent保存接收ID、全局receipt_sequence、
来源记录ID、正整数content_version、content_hash、正文/语言、来源时间、系统received_at、
previous_version、证券映射、可选转载关系、话题及转写时钟。内容hash为原文UTF-8 SHA-256，
不按标题合并。正文None表示尚无正文，空字符串表示已收到空正文，二者不同。
长度有界、UTF-8非法代理字符拒绝；正文仅数据，不执行其中指令/URL/买卖文本。

所有时间必须aware datetime；比较统一转UTC，原datetime及offset保留。无时区直接拒绝，
不推测本机时区；有歧义的DST时间必须已有明确offset/fold，拒绝往返UTC不一致的不存在时间。
published_at/first_visible_at允许未知，已知时不得晚于received_at；修订和撤回来源时间与
对应版本received_at分别保存。按UTC received_at、receipt_sequence稳定排序；等于查询时刻已可得。
序号全局唯一正整数；append只接受严格晚于既有游标的新接收，不能回填旧接收时间。

每个(source_id,source_record_id)从version1开始，版本连续并显式previous_version；修订接收
必须晚于或同刻但序号晚于上一版本。未知前驱、跳号、同版本内容冲突拒绝，不猜测丢失版本。
重复接收可具有不同接收ID/序号/received_at，但同版本其余内容必须完全相同，仅首次接收生效。
撤回为新版本，必须有withdrawn_at、正文None并引用前版；获知撤回前仍可见旧版，之后返回
withdrawn状态及原映射，不能提前删除。首版不能撤回，撤回后不支持复活（明确拒绝）。

## 查询与已知关系

InformationStore冻结sources/events并深层重验；information_as_of(store,at)返回不可变InformationSnapshot。
每条来源记录仅返回截至at最新已接收版本的VisibleEvent；不能返回未来版本、未来映射或未来转载关系。
Snapshot内容身份只覆盖当时可见状态及已经可得的映射/关系，不含未来全日志hash。
同版本晚到重复不增加事件影响。源日志hash与as-of snapshot hash分开。

SymbolMapping记录status(explicit/ambiguous/unknown/conflict)、候选合成证券、evidence、rule_version、
available_at。只支持固定合成主表000000.SH/000000.SZ/000000.BJ，显式匹配恰一证券，
不明确映射不强行归属；available_at之后才出现在快照中。正文多证券可有多个显式映射。
未来才收到的名称/映射不能回写过去。版本修订可变更映射但需新版本接收时间。

RepostLink记录原来源/原记录、known_at和依据；仅known_at之后可见。目标须存在并在known_at已接收，
拒绝自环、循环和不成立引用。只能依据已知显式转载关系折叠影响，不能使用未来关系或仅凭标题合并。
相同文本但未确认关系保留多条并标记possible_duplicate，不称为独立新闻证据。
topic_id是当前版本已知的合成话题注解；不同来源同话题正负相反时标记冲突，不推断哪条真实。

## 转写与情绪

TranscriptTiming记录started_at、uttered_at、segment_end_at、transcribed_at，要求依次不减且
transcribed_at<=received_at；修正另建版本。没有最终稿替换历史部分稿的通道。
新闻不得带转写时钟，转写事件必须提供该时钟。无真实音视频接入或ASR。

规则synthetic-lexicon-v1：按空白和中英文标点分词，大小写归一；仅完整token SYN_POS、SYN_NEG、
SYN_NEUTRAL计数。score=(positive-negative)/(positive+negative)，局部Decimal34/HALF_EVEN；
仅中性token时0；无命中/空文本为unknown/None，不冒充中文金融情绪识别。
positive/negative按score符号，合法0为neutral；正文未收到为pending，不算unknown正文。

## 窗口与聚合接口

aggregate_information(snapshot, symbol, window=timedelta(days=1))接收as-of快照再筛窗口(at-window,at]，
窗口以每来源记录首版received_at为锚；修订/撤回不使旧消息重新变新。使用当时最新版本。
显式转载按当时已知原记录分组，每组只选稳定代表，来源数另计；未确认重复不强行合并。
输出active_count、positive_count、negative_count、neutral_count、unknown_count、pending_count、
withdrawn_count、revision_count、ambiguous_count、conflict_count、possible_duplicate_count、
net_score(已知非冲突得分均值，无可用分数None)、snapshot_hash、used_event_ids等解释证据。
无事件、有未知、有冲突、未收到正文、已撤回分别保留计数/状态，不能只输出零分。
映射不明确的候选只计ambiguous_count，不进入可评分证券样本；冲突事件不进入净评分。

## M5/M6 适配冻结

SyntheticInformationClock显式将每观测日期的M6 DECIDE映射到固定UTC+08:00 16:00，
仅用于合成示例，不是交易所分钟时钟。当天16:00之后收到的事件只能影响后续决策，边界等于允许。
不支持未定义的盘中成交映射。M6适配策略只查询此时as-of，固定阈值/目标比例形成Intent，
仍走原提交风控、后续开盘及账本；reason绑定所用快照hash，不修改M6核心契约。

M5使用独立information-research-v1侧层，保留原七列值和顺序，在新schema追加明确事件列。
先audit_dataset，再按显式决策时点查询信息；不把新列塞入旧FeatureSpec，不绕过旧审计。
新折适配调用原build_fold的严格标签可得性/评价边界，并对齐同key事件行；训练hash只含训练实际行。
完整数据身份覆盖实际使用事件版本/映射/规则/窗口/时钟；追加未用未来事件不改变已有训练特征身份。
本轮交付可审计特征矩阵和折，不扩大旧M5学习器的封闭输入，不自动训练或用未来收益标注情绪。

## 编码与审计补充

规范JSON复用research.contracts.canonical_json：固定dataclass字段、字典键排序、紧凑分隔符、
ensure_ascii=True、禁止NaN。Decimal为十进制字符串，date/datetime为ISO原偏移文本，元组为数组。
window_seconds为精确Decimal字符串（微秒不经float转换），规则/事件/研究/时钟版本分别固定。
源声明的时区表达保留；等价UTC瞬时保证查询等价，不声称不同原始offset文本具有相同hash。
快照hash不含duplicates_ignored，晚到重传可计数但不改变同一查询时点的有效内容身份。
日志hash覆盖全量；研究身份仅绑定实际查询行及用到的来源策略，不绑定未用未来日志。

audit_information_dataset/audit_information_fold从价格和事件日志重建，拒绝遗漏/伪造行、标签及时间。
audit_information_backtest先执行M6账本/事件审计，再使用指定价格、日志、冻结策略与结果config完整重放；
拒绝账本合法但信号使用未来文本的结果。仅账本重放不能证明信息可得性。

资源上界为32来源、10000接收、每记录1000版本、正文8192字符、每事件4组映射。
转载循环按所有历史声明边的联合图保守拒绝，不支持撤销关系后形成历史联合环。
聚合可用正且<=36500天的窗口，M5/M6/CLI更严格限制<=366天；日期支持1900..2200。
来源元数据在一次store配置内固定；真实许可变化或外部身份验证不在本轮支持范围。

## 增量验证

复用已核验M6基线，不为时间戳重跑942项。开发按模块定向，集成只跑M7和受影响M5/M6；
代理先申请测试时段，不并发启动重复pytest。主代理在全部稳定后统一一次完整门禁与发行，
失败先最小复现再关联重测。执行证据记录在M7_TEST_LOG，明确旧基线与当前实际执行。
