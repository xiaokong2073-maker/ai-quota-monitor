# ai-quota-monitor · V2.0
Codex、Gemini Apps 和 Google Antigravity 额度公告监测

通过 GitHub Actions 定时检查公开公告和额度规则，使用 QQ 邮箱发送通知。不需要常开电脑，不调用 AI 模型，也不使用付费通知服务。

- 每 15 分钟检查两位产品负责人的 X 动态，每约 2 小时检查官方博客、更新日志及额度说明。
- 9 个独立来源，区分重置预告、可能已重置、额度增减和官方规则变化。
- 首次基线不补发历史公告；自动去重、失败重试、连续故障提醒与恢复通知。
- 每 7 天发送健康报告；无变化不发送日常通知。
- 继续使用已有 QQ 邮箱 Secrets，不需要重新配置。

[详细配置说明](ai-quota-monitor/README.md) · [监测来源与参数](ai-quota-monitor/config.json) · [工作流](../../actions/workflows/ai-quota-monitor.yml) · [邮箱 Secrets](../../settings/secrets/actions)

**注意：** 这是公开公告监测，不读取个人账户额度。通知包含原文链接；第三方 X 接口、网页结构和 GitHub 定时调度都可能发生变化，无法保证实时或全部捕获。
