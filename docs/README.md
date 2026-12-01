# QuantPilot 文档索引

本目录保留 QuantPilot 的核心架构、冻结规范以及各阶段验收与审计档案。所有历史报告均保留原始日期、结论与限制边界，供深入审阅和可追溯核验。

## 1. 架构与工程约定

- [架构与扩展边界](ARCHITECTURE.md) — 模块分层、依赖方向、配置与数据流
- [关键工程决策](DECISIONS.md) — 精度策略、时间边界与设计取舍记录
- [路线图](ROADMAP.md) — 阶段划分与边界规划
- [环境与复现说明](ENVIRONMENT.md) — Python 3.11、锁文件与本地环境维护

## 2. 核心技术规范（冻结契约）

- [A 股开盘撮合与显式除权](ASHARE_REALISM_SPEC.md) · [本机私有 SQLite 股票池](PERSONAL_POOL_SPEC.md)
- [多因子横截面、组合轮动与超额归因](PORTFOLIO_ROTATION_SPEC.md) · [四个面试问题与简历示例](P1B_INTERVIEW_GUIDE.md)

- [日线数据契约](DATA_CONTRACT.md) — 不可变 `OHLCVBar`、单位与复权语义
- [本地缓存格式](CACHE_FORMAT.md) — 版本化 JSON、原子发布与并发文件锁
- [技术指标规范](INDICATOR_SPEC.md) · [独立有理数参考](M3_MATH_REFERENCE.md) — MA/EMA/MACD/Wilder RSI 数学口径与 34 位 `Decimal` 局部精度
- [可视化研究台设计](UI_DESIGN.md) — 完整历史计算、显示裁剪与状态隔离
- [时序机器学习研究规范](ML_RESEARCH_SPEC.md) — 严格时间折、防未来标签泄漏与基线对比
- [事件驱动回测规范](BACKTEST_SPEC.md) — 收盘决策、次日开盘撮合与 `Decimal` 账本
- [信息事件与时间线规范](M7_EVENT_SPEC.md) — 发布时间与系统接收时间分离、修订与撤回
- [多源特征融合实验规范](M8_EXPERIMENT_SPEC.md) — 10 个合成场景的配对样本外消融设计
- [数据来源治理规范](M9_GOVERNANCE_SPEC.md) — 来源身份、十项用途准入、血缘与保留策略
- [公司研究指标口径](COMPANY_RESEARCH_SPEC.md) · [自选池复盘口径](WATCHLIST_REVIEW_SPEC.md)

## 3. 验收报告与专项审计档案

| 阶段 | 主题 | 主报告 | 专项审计 / 补充文档 |
| --- | --- | --- | --- |
| M0 | 工程骨架、配置与路径安全 | [M0_REPORT.md](M0_REPORT.md) | [DEVLOG.md](DEVLOG.md) |
| M1 | 沪深日线契约与 AKShare 适配器 | [M1_REPORT.md](M1_REPORT.md) | [M1_DATA_SOURCE.md](M1_DATA_SOURCE.md) |
| M2 | 本地缓存与离线重放 | [M2_REPORT.md](M2_REPORT.md) | [M2_DATA_USE.md](M2_DATA_USE.md) |
| M3 | 纯标准库技术指标引擎 | [M3_REPORT.md](M3_REPORT.md) | [M3_MATH_REFERENCE.md](M3_MATH_REFERENCE.md) |
| M4 | Streamlit / Plotly 本地研究台 | [M4_REPORT.md](M4_REPORT.md) | [UI_DESIGN.md](UI_DESIGN.md) |
| M5 | 离线时序研究与 LightGBM 管道 | [M5_REPORT.md](M5_REPORT.md) | [M5_LEAKAGE_AUDIT.md](M5_LEAKAGE_AUDIT.md) |
| M6 | 合成事件驱动回测与账本 | [M6_REPORT.md](M6_REPORT.md) | [执行审计](M6_EXECUTION_AUDIT.md) · [账本审计](M6_LEDGER_AUDIT.md) · [独立账本复核](M6_INDEPENDENT_LEDGER_REVIEW.md) · [CLI 审查](M6_CLI_REVIEW.md) · [M5 衔接审查](M6_M5_REVIEW.md) |
| M7 | 离线信息事件与规则情绪 | [M7_REPORT.md](M7_REPORT.md) | [时间审计](M7_TEMPORAL_AUDIT.md) · [存储审查](M7_STORE_REVIEW.md) · [规则审查](M7_SENTIMENT_REVIEW.md) · [来源政策](M7_SOURCE_POLICY.md) · [测试日志](M7_TEST_LOG.md) |
| M8 | 多源特征融合消融研究 | [M8_REPORT.md](M8_REPORT.md) | [实验结果](M8_RESULTS.md) · [泄漏审计](M8_LEAKAGE_AUDIT.md) · [独立审查](M8_INDEPENDENT_REVIEW.md) · [数学复核](M8_RESULTS_REVIEW.md) · [M7/M8 时间审查](M7_M8_TIME_REVIEW.md) · [M7/M8 适配审查](M7_M8_ADAPTER_REVIEW.md) · [测试日志](M8_TEST_LOG.md) |
| M9 | 离线数据来源治理与血缘 | [M9_REPORT.md](M9_REPORT.md) | [治理审计](M9_GOVERNANCE_AUDIT.md) · [来源核查](M9_SOURCE_REVIEW.md) · [来源时间审查](M9_SOURCE_TIME_REVIEW.md) · [最终独立复验](M9_FINAL_INDEPENDENT_REVIEW.md) · [测试日志](M9_TEST_LOG.md) |
| M10 | 真实数据持久化试点规划（待审） | [M10_PILOT_PLAN.md](M10_PILOT_PLAN.md) | — |

## 4. 近期工作台演进与验收素材

- [自选池回放示例](WATCHLIST_WALKTHROUGH.md)（包括迟到日线、逐股手算与 CLI 复核）
- [近期开发与验收接续记录](NEXT_STEPS.md)
- [验收日志与校验索引](validation/)（含历史实验 JSON、打包校验摘要及合成页面截图）
- [演示素材目录](assets/)（用于首页展示的离线合成截图）
