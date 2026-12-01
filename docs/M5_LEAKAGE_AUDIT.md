# M5 时间泄漏专项审查

日期：2026-11-13。范围：合成NONE行情→研究数据集→日期切分→训练专属填补→
零/均值/原生LightGBM→扩展验证/最终测试。不是对真实来源历史可得性的认证。

## 审查独立性和实际贡献

中断前Sol B（gpt-6.1-sol/medium）独立只读审查既有数据/指标契约，先于实现提出
完整历史、严格可得性截止、训练专属预处理、完整数据集与训练hash分离等要求。
恢复后该代理完成朴素模型、填补、独立MAE/RMSE答案及20项测试；Sol A写入数据集、
切分和25项数据集测试。两名代理随后均受额度限制停止，未绕过、购买或换代理续额度。
主代理检查实际文件，完成切分测试、LightGBM、编排和本轮专项反例审查，并重跑所有检查。
**第二名代理对最终集成代码的完整复审未验证**，不能将预审或落盘代码等同于完整独立后审。

## 检查矩阵

| 检查 | 实际边界与证据 |
| --- | --- |
| 特征最晚日期 | 封闭FeatureSpec仅七项已定义因果特征；按每证券完整历史计算；latest_date=feature_date；dataset审计重建全部数值 |
| 未来标签诱饵 | 不接受future_return/label列；即使将未来标签改名为合法列，重建审计拒绝，test_research_audit第一项覆盖 |
| 未来输入扰动 | 原数据后追加及修改未来OHLC，过去特征精确不变；只影响依赖这些未来值的标签；原输入不改 |
| 多证券标签 | 各证券自己的h行偏移，然后合并日期；不按全局DataFrame shift；调换两证券合法标签仍被审计拒绝 |
| 共同日期切分 | 全部证券共享union日期边界；训练/评价同日期不交叉；不shuffle；重复/乱序/遗漏行或伪造排除记录拒绝 |
| 训练可得性 | label_end=label_available_at<fit_cutoff，等于cutoff也剔除；TrainingBatch/fit_model再次检查，不只靠h行gap |
| 评价边界 | label_end<=本折评价末日，验证标签不能跨最终test；尾部无标签不填0 |
| 填补与筛选 | 各折仅训练列均值，全缺失固定0并标记；fit API不接收外部scaler/imputer；无统计特征筛选或全样本标准化 |
| 最终test | 固定配置，无模型选择、valid_sets、callbacks或早停参数；验证全部结束后构建/评价test一次 |
| 实际模型隔离 | 真LightGBM接受holdout价格冲击和未来追加时，过去验证结果/模型hash及最终训练状态严格不变；不是Mock模型 |
| 修订身份 | source/provenance/完整输入和标签改变dataset_hash；实际训练payload独立hash；完整运行身份包含dataset与所有结果 |
| 度量独立性 | 手算y=(1,2,3),p=(1,1,5)得到MAE=1，RMSE=sqrt(5/3)；聚合重新按全部OOS预测计算，不平均折RMSE |
| 网络/持久化 | 研究API仅内存合成输入；基线子进程阻断连接且无可选库导入/文件产生；发行环境实际无ML仍跑基线 |
| 结论范围 | 每次记录强制Synthetic标记；噪声/极端案例劣于基线如实保存；无真实A股能力或交易收益结论 |

相关测试：test_research_dataset.py、test_research_splits.py、test_research_models.py、
test_research_lightgbm.py、test_research_runner.py和专门的test_research_audit.py。
旧722项测试保持原文件不变，原M3独立数学参考仍是指标核心依据。

## 发现和处置

- 共享契约初版在错误嵌套对象处可能抛AttributeError；主代理补显式类型边界，应用审计仍重建验证。
- 原生Booster(model_str,params)提示参数被模型字符串忽略；移除无效构造参数，predict显式1线程；
  模型字符串已含实际训练配置，不隐藏warning或改变事件循环。
- 双证券反例夹具最初误以为140×2足够220个独立日期，实际并集217；生产切分正确拒绝。
  测试增加输入长度，保持日期并集计数规则，没有放宽生产边界或删除反例。
- 最终全套Decimal标志检查及处置记录见M5_REPORT，不以独立子集通过代替完整门禁。

## 保留限制

输入is_synthetic和调用者provenance仍是声明；hash不认证来源或授权。合法样本结构不能证明真实
历史数据可得。仅正式build_dataset/audit_dataset→run_research路径能核对源推导特征，直接调用
fit_model的调用者须负责训练数据真实性；本库不是防恶意Python内存篡改的安全边界。
模型不可变状态防止正常调用串折；未提供未知模型文件反序列化或部署入口。
手工反复查看最终test后调参无法由本API阻止；同环境重复实验仅验证确定性，没有重新选参数。
重叠h期标签可能相关，未作显著性、置信区间或多重试验校正；不据误差差异宣称有效alpha。
