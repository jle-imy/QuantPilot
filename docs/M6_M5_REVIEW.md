# M6 接入前 M5 复审

2026-11-13，基线 358fc7f，完整检查 826 passed (49.57s)，发行检查退出码 0。
独立 gpt-6.1-sol / medium 审查代理阅读实际 dataset/splits/models/runner，指出：
ResearchRunSummary 只检查规范 JSON、schema、disclaimer、is_synthetic，四字段对象也可构造；
没有逐预测 generated_at/available_at 或来源/模型绑定，不能当可信导入。
实际 runner 的严格标签 cutoff、训练专属预处理正确；批量输出仅为离线计算。

处理：M6 必须重放实际研究记录并绑定输入，按各折历史训练集重新计算有逻辑时间的预测。
不能伪造原 M5 墙钟时间；详情见 BACKTEST_SPEC。独立代理随后因额度停止，无落盘文件。
不另启代理或换渠道绕过额度。主代理继续实现、检查和执行；最终第二人完整后审仍未验证。
保留 M5 Decimal flags 原回归；本轮基线重现通过，旧偶发根因仍未确认，不声称已修复。
主会话实际模型、推理档与速度模式未验证，未修改设置。

## 后续恢复与复验（保留上文历史状态）

额度提示恢复时点之后，复用两名原Sol/medium代理完成M6关键接口独立审查与修复后复验。
ResearchRunSummary仍是M5兼容容器，不静默提高其可信级别；新增research.verification.verify_run，
M6仅接受原dataset/plan/configs精确重放成功的记录，拒绝浅层四字段伪造、预测/截止/源/模型错配。
按折模拟TRAIN拟合、PREDICT发布，输入和逐条前缀绑定；追加未来/修改最终test不改变之前事件。
实际CPU LightGBM与无ML均值路径均纳入完整942项检查。独立Sol复核源码和故障样例，
最终范围与限制详见M6_CLI_REVIEW及M6_REPORT，不将其扩大为真实历史可得性证明。
