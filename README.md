# ai-quota-monitor
Codex 和 Gemini 额度重置监测

通过 GitHub Actions 自动检查公开额度相关动态，并通过 QQ 邮箱发送通知，无需打开电脑或调用 Codex / Gemini 模型。

- 默认每 5 分钟尝试检查一次，GitHub 实际调度可能延迟。
- 监测 Codex 和 Gemini / Antigravity 负责人公开 X 动态。
- 只推送首次初始化之后的新匹配动态，附原文链接并自动去重。
- 只需配置 QQ 邮箱地址和 SMTP 授权码两个 GitHub Actions Secrets。

[配置与测试说明](ai-quota-monitor/README.md) · [Actions](../../actions) · [配置 Secrets](../../settings/secrets/actions)

注意：本项目通过第三方公开 API 获取动态并按关键词匹配，不能保证捕捉全部公告，也不能读取或确认个人账户的实时剩余额度。
