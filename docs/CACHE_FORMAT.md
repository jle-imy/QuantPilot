# M2 缓存格式与并发契约

设计冻结日期：2026-11-12。先验证纯身份契约，再实现磁盘层；只支持精确请求区间。

## 身份与版本

`CacheIdentity` 包含 request、source、provider_id、provider_version、adapter_version、
normalized_schema_version、is_synthetic、adjustment_as_of。
request 包含显式 CODE.MARKET、ISO start/end 和 adjustment。
NONE 不带因子快照；QFQ/HFQ 必须由调用者提供可核实的快照，不能隐式使用最新因子。
当前 AKShare 本身仍只支持 NONE，通用缓存支持既有合法契约不代表扩大 Provider 范围。

身份 JSON 另有 identity_version=1，全部字段参与键。规范化使用
`json.dumps(sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False)` 的 UTF-8。
SHA-256 十六进制键生成 `<key>.json` 和固定 `<key>.lock`，身份文本不用于拼接路径。
schema_version=1，normalized_schema_version=1；未知版本明确 INCOMPATIBLE，不静默迁移。

## Envelope v1

顶层字段：schema_version、identity、cache_key、observed_at、revision、previous_revision、
refresh_reason、row_count、actual_first_date、actual_last_date、units、bars、content_hash。
身份内保存来源/Provider/适配器/归一化版本、请求/复权/合成信息，避免重复字段产生歧义。

observed_at 是 UTC 的 `YYYY-MM-DDTHH:MM:SS.ffffffZ`，表示本次结果取得时刻，
不代表历史可得性、因子快照或最近验证时间。revision 为每次发布生成的32位UUID hex；
previous_revision 指向被替换版本，create-only 为 null，不构成完整历史归档。
units 固定 price=CNY/share、volume=share、amount=CNY。
bars 每行是 symbol、date、open、high、low、close、volume、amount。
Decimal 用 `str(Decimal)` 的精确文本（保留尾零/指数）；volume 必须是非负 JSON 整数，
amount 的合法缺失用 null，日期必须严格 ISO。空结果首末日期 null、row_count=0。

content_hash 是移除 content_hash 字段后整个 envelope 的上述规范化 JSON 的 SHA-256，
覆盖身份、单位、观测时间、修订标识和数据。相同完整载荷产生相同哈希；新发布修订会改变
载荷哈希，数据本身是否修订另用质量差异比较。哈希不是签名，不证明来源真实性或授权。
拒绝重复 JSON 键、未知/缺失字段、非 UTF-8/BOM、非有限数、错误类型/单位/行数/边界/哈希。
读写均深层重构已有模型；不会仅因 JSON 可解析就接受。

## 原子写与冲突

write 的 expected_revision 必须显式传入：None 为仅创建，字符串为比较并交换。
固定每键锁文件在 Windows 用 msvcrt.LK_NBLCK 锁第0字节；不等待或重试争锁，不删除锁文件，
进程退出后由操作系统释放。写锁内重新读取并严格验证当前条目，再检查 expected_revision。
损坏或不兼容条目拒绝覆盖；修复必须先人工检查保全，不当作 MISS 自动联网。

同目录创建唯一临时文件，写完 flush/fsync、读回完整验证，最后 os.replace 发布；
任何发布前失败保留旧文件。只清理本次创建且尚未发布的临时文件；不扫描/删除其他文件。
异常退出可能留下临时文件，不参与读取也不自动删除。Windows 文件占用/权限/磁盘故障
显式失败，保留 cause；不宣称断电耐久、网络盘、多主机或敌对进程攻击下的安全保证。
若 replace 已完成、随后释放锁/句柄失败，错误明确说明文件已发布，需重新读取 revision
判断结果再重试；不回滚已发布的有效新数据。固定锁文件允许为空，锁住第0字节（可越过EOF），
不需要初始化写入。文件大小上限32MiB，64KiB分块读取避免小文件预分配整份上限。

## 模式与质量

cache-only 绝不调用 Provider；prefer-cache 仅 MISS/STALE 且明确 allow_network 时获取；
refresh 显式获取并使用读取时的 revision 进行CAS。CORRUPT/INCOMPATIBLE/UNAVAILABLE
均不自动获取或覆盖。HIT/STALE 取决于UTC now与observed_at和调用者max_age；
允许旧数据必须显式选择并返回STALE及原因；未来观测时间不能伪装成新鲜。
刷新失败默认报错，显式 stale-if-error 可返回已验证旧条目并报告更新失败。
非空旧结果刷新为空默认拒绝覆盖；允许空替换须显式策略。无区间拼接或增量合并。
质量层区分违反契约的错误、合法但值得关注的警示、缺交易日历导致的未知。

数据使用边界见 M2_DATA_USE.md。实际真实缓存许可尚未确认，本轮仅人工合成数据落盘验收。

## 后续版本与迁移边界

M2不提供迁移工具。将来修改身份含义须升级identity_version，修改归一化含义须升级
normalized_schema_version，改变envelope结构须升级schema_version；不得复用版本号改变含义。
迁移应是显式离线操作：先保全旧文件，使用受支持的旧版本解码器完整验证，再写入独立目标并
校验读回；不得把未知字段丢弃后强行读取，也不得把迁移时间当作新的行情observed_at。
这些是接续约束，迁移正确性和跨版本兼容尚未实现或验证。
