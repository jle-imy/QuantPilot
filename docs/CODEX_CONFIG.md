# Codex 项目配置验证

2026-11-21，项目默认子代理已更新为 `gpt-6.2-sol / medium`。Python 3.11
的 `tomllib` 已读回两项配置，M9 独立复验也用该型号与推理强度实际运行。
本次分派显式指定型号，现有聊天的配置热加载行为未验证。[当前项目配置](../.codex/config.toml) ·
[M9 独立复验](M9_FINAL_INDEPENDENT_REVIEW.md)

## 2026-11-11 初始配置及历史验证

验证日期：2026-11-11，Asia/Shanghai。本机 CLI 为 `codex-cli 0.150.1`。
开始时项目没有 `.codex/config.toml`，故无需合并旧键。目录受工具保护，写入经过正常审批。
没有修改用户级配置、顶层 `model` 或主会话模型。

```toml
[agents]
enabled = true
max_concurrent_threads_per_session = 3
default_subagent_model = "gpt-6.1-sol"
default_subagent_reasoning_effort = "medium"
```

## 已确认的证据

1. [官方配置参考](https://learn.chatgpt.com/docs/config-file/config-reference)列明以上四项；
   并发上限指子代理，不含主线程。显式 spawn 参数优先于默认子代理设置，见
   [官方子代理说明](https://learn.chatgpt.com/docs/agent-configuration/subagents)。
2. 本地模型目录 `models_cache.json` 包含 `gpt-6.1-sol` 和 `medium`，
   本次原生 `spawn_agent` 使用这两个值成功启动了两名子代理。
3. 通过本机 `codex app-server generate-json-schema --out .tools/codex-schema` 获得协议，
   初始化短期 stdio server 后执行只读 `config/read`：

   ```json
   {"id":2,"method":"config/read","params":{"cwd":".","includeLayers":true}}
   ```

4. server 使用 `--strict-config`。返回的有效 agents 值与文件一致；四个键的 origin
   都是 `.\.codex`，项目层 `disabledReason` 为 `null`。
   已将只含 agents/来源的脱敏结果保存为 [validation/codex-config.json](validation/codex-config.json)。
   完整用户配置、身份凭据和无关设置未输出或提交。

## 验证过程中的限制

`codex --strict-config ... features list` 明确不支持此选项，不能拿它作为检查通过证据。
`codex doctor --summary` 和 `--json` 的 config 项显示 loaded，但它报告的是综合配置健康，
不独立证明项目来源，故又执行了上面的 config/read。

普通沙箱内启动独立 app-server 先被用户目录的运行时 SQLite 权限阻止，
把诊断 `sqlite_home` 指向项目后仍有文件访问限制。随后通过正常工具审批执行同一只读探测，
临时数据库和日志分别放在 `.tools/codex-state`、`.tools/codex-logs`，成功后立即终止探测进程。
没有创建推理任务、改变沙箱政策或修改全局 Codex 配置。

doctor 还报告过终端、状态数据库、WebSocket/CDN、沙箱 provisioning 和可选 MCP 健康问题。
这些来自当前受限独立 CLI 环境，不能据此断言用户数据库真的损坏，更没有擅自修复/删除
用户目录文件。当前原生子代理和本项目 Python 验收均可运行。

本次子代理模型/effort 使用显式 spawn 参数，未依赖文件热加载。
已证实新启动 CLI 对项目配置的加载；**没有验证现有聊天会话能否热加载**。
主会话保持原选择；CLI 的全局默认模型不是当前聊天实际模型的证明。

本次实际最多同时运行两个子代理。配置上限 3 为后续会话保留，AGENTS.md 的本次默认上限仍为 2。
