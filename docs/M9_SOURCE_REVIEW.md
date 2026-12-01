# M9 来源与细用途证据核查

访问日期：2026-11-15。只读访问下列官方说明/协议页面；未调用行情、新闻、公告或宏观数据API，
未下载真实样本，未创建真实资产或真实许可登记。此报告保留M2/M7原审查事实，不能代替合同或法律意见。

## 官方页面与候选范围

| 候选及版本锚点 | 核实的短证据/摘要 | 尚缺证据与本轮结论 |
| --- | --- | --- |
| [AKShare官方项目概览](https://akshare.akfamily.xyz/introduction.html)，页面显示1.20.63，最后更新2026-11-14；[固定依赖1.20.37发布页](https://pypi.org/project/akshare/1.20.37/) | 概览说明从东方财富等公开来源采集，定位学术研究。发布页标注MIT软件许可。 | MIT是软件许可；未证明底层权利人允许本项目缓存、训练、长期保留、展示或分发。须逐个底层数据集及接口核验，不能把文档最新版本改称项目已升级依赖。本轮real_unverified/待审。 |
| [上交所法律声明](https://www.sse.com.cn/home/legal/)，页面无明确修订号；[官方行情服务说明](https://www.sse.com.cn/transparency/services/index.shtml)、[上证所Level-1产品](https://www.sseinfo.com/services/assortment/level1/)，无明确修订号 | 法律声明允许在遵守条件时为非商业目的浏览、下载网站内容；行情服务另提供授权许可及申请流程。 | 网站浏览下载条款不能直接外推为特定行情接口、训练、非展示使用、派生模型发布或永久保留许可。尚无本项目签约账户、确切数据产品、权利范围及期限凭证。本轮待审。 |
| [北交所境内行情授权指南](https://www.bse.cn/application/guide.html)，正文通知日2022-11-04 | 行情由股转科技管理经营；使用须申请许可，市场参与者须在范围内使用。 | 未取得本项目主体及具体用途许可。报价、公开页面和技术接通不构成许可。本轮待审。 |
| [Tushare数据服务协议](https://tushare.pro/document/1?doc_id=405)及[用户协议](https://tushare.pro/document/1?doc_id=409)，检索结果未给稳定修订号 | 服务协议描述个人、不可转让、非商业、可撤销且有期限的许可；用户协议保留更新规则及数据服务协议等组成文件。 | 仅为候选合同条件；未注册、付费、调用或确认适用版本。具体端点、底层权利、训练、派生物及保留条款待核。不能把积分或付费视为全用途授权。 |
| [News API官方条款](https://newsapi.org/terms)，页面Last updated 2020-04-30 | API内容可能含第三方权利；转载/复刻有约束；开发者套餐限开发测试环境；条款可变更。 | 聚合API许可不自动授予新闻原文权利，原出版方许可、模型训练和派生用途未确认。未创建API key或请求新闻。本轮待审。 |
| [上交所法律声明](https://www.sse.com.cn/home/legal/)，公告候选，同上版本 | 条款范围明确包含上市公司信息，且说明内容可由相关披露义务人提供。 | 公告公开披露不自动证明机器批量采集、训练或再分发许可。具体公告著作权、端点、版本与接收证据均待逐项确认。 |
| 巨潮公告候选：尝试[官方免责声明入口](https://www.cninfo.com.cn/new/commonUrl/pageOfSearch?url=disclaimer) | 本次工具返回不可访问，未取得有效正文。 | 明确未验证，不引用搜索到的公告PDF代替站点使用协议，也不声称已核验巨潮数据许可。 |
| [国家统计局服务条款](https://www.stats.gov.cn/wzgl/202302/t20230217_1912857.html)，正文日期2022-09-02 | 欢迎有署名和网址的转载引用；排除外链、禁止转载内容、第三方作品、特殊授权及注册限定内容等。 | 是较明确的开放发布候选，仍需逐数据表核对归属与例外；不推断批量接口、模型训练、模型商业发布及保留期限。本轮未取数据、待审。 |

上表是针对页面的有限核查，不是全球候选穷举。无修订号页面仅记录访问日期与URL；本轮没有
存储网页全文或声称存在已认证的条款摘要hash，后续正式凭据须由人工核对具体适用版本。

对表中每个候选，本轮工程当前允许的动作都是只读官方条款调研；实际数据访问实验、下载、缓存、
长期保存、研究训练、派生产物发布、展示、再分发和商业使用均未获本项目准入。
这是项目当前证据不足的操作状态，不是认定所有来源在所有情况下都禁止这些用途。
未来逐来源须补齐确切主体/数据产品/用途/期限/底层权利、真实接收修订记录及用户明确同意。

主代理于2026-11-15再次只读核对AKShare、东方财富和News API官方页。此时AKShare页标题为
1.20.65、页尾更新2026-11-15；与Sol早先读取的1.20.63/11-14页面呈现不同，记录两次观察，
不视为项目依赖升级或稳定条款版本。News API页仍标2020-04-30。

[东方财富用户服务协议](https://about.eastmoney.com/home/protocol)实际仍标生效/更新2025-07-18；
[法律声明](https://about.eastmoney.com/home/legal)第八、十部分分别对内容使用与行情复制传播等
说明书面许可要求，法律声明未显示独立生效日期。这些页面不能证明本项目已取得许可；
真实缓存、长期保存、训练、展示、分发仍阻止。未来需取得适用产品/底层权利方的明确用途凭据、
主体及期限范围，并经用户明确同意后另行实施M10。没有调用任何行情端点或下载正文数据集。

## 实现与执行语义

`sources.py`仅使用标准库，登记保存在内存。完整来源身份hash绑定authority/provider/dataset/type/
acquisition/endpoint/version；hash仅检查内部一致性，不证明权利或来源真实。DataSourceRecord保留
每个政策版本及effective_at，拒绝重复版本与同来源同生效时刻的歧义。查询按as_of选择有效最新政策；
旧资产政策版本不同即待审，不自动重签。

TermsEvidence绑定完整来源身份、政策、权利方、用途列表、观测时间和有效窗。identity是单独证据种类；
terms必须明确用途，不能拿identity声明直接当作许可。真实已验证登记要求独立identity记录；
自编合成要求source_type=synthetic、acquisition_method=synthetic_fixture及synthetic_authorship记录。
布尔标记、未知分类、真实未验证身份均不能单独准入。登记内容是审查声明，不能鉴别伪造合同或恶意Python代码。

每个UsePermission只授权一个IntendedUse。ACCESS、DOWNLOAD、CACHE、RETAIN、RESEARCH、TRAIN、
DERIVED、DISPLAY、REDISTRIBUTE、COMMERCIAL分别判断，不做包含推理。特别是原文DISPLAY权利不能
自动证明模型或聚合结果DERIVED/DISPLAY权利；模型训练资格检查TRAIN，后续产物用途另查DERIVED，
未知应待审且不可执行。具体祖先限制由统一门禁和血缘层继续组合。

主代理集成时补充分离的`derived_permissions`：它与原始`permissions`分别登记，
派生许可引用的terms须同时覆盖DERIVED和请求的具体用途；缺失仍待审。
不将原文DISPLAY禁止自动当作模型DISPLAY禁止，也不将原文DISPLAY允许当作模型展示许可。
训练祖先仍独立核验TRAIN；不能先计算指标或训练模型再清除训练禁令。

证据与权限时间窗采用含起点、不含终点；未来才观测的证据在较早as_of不可用。权限五态中仅
verified_permitted可能allow；明确拒绝返回deny，未核验/需审/过期及冲突返回needs_review。
来源suspended/review也待审。官方链接、限制与notes保留供审计；自由文本不充当可执行许可，
需审查员将每项限制转换为细用途权限与有效期；未完成转换的来源须置review。

## 定向验证

先写`tests/test_governance_sources.py`后实现。主代理分配的单一pytest时段内执行：
`.venv\\Scripts\\python.exe -m pytest tests/test_governance_sources.py -q --basetemp=.tools/tmp/m9-source`，
退出0，20 passed in 0.11s。覆盖精确用途、身份与类别篡改、独立真实身份凭据、自编证据缺失、
证据用途/权利方/政策/来源/观测与有效时间错配、过期与未来权限、五态、冲突、政策替换及重复登记。
来源模块mypy strict及来源模块/测试Ruff检查通过。全项目门禁、发行与交叉独立审计由主代理记录，
本报告不冒称已完成这些检查。真实数据执行与真实权限证明未验证，M9没有真实执行入口。
