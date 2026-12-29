# AI 额度公告监测

自动监测 OpenAI Codex（@thsottiaux）和 Google Gemini / Antigravity（@_mohansolo）的公开 X 动态，并通过 QQ 邮箱 SMTP 发送新公告。采用独立公开仓库和专用状态分支，不调用 AI 模型或付费通知中转服务。

## 运行机制

- GitHub Actions 在公开仓库的标准 Ubuntu runner 上运行，默认每 5 分钟尝试检查一次（实际调度可能延迟）。配置邮箱 Secrets 后自动执行定时监测。未配置时定时任务不会发信或初始化基线。
- FxTwitter 是第三方公开 X 接口，无需 X 登录或 API key。每个负责人最多获取最新 100 条动态，含回复。关键词识别可能漏掉隐晦公告，也可能误报；邮件始终附原文链接。公告不证明具体账户已收到重置。
- 首次正式运行分别初始化两家账号的历史基线，不发送旧动态。后续一次检查中的新匹配动态合并成一封邮件。
- 只在 SMTP 接受邮件后更新已处理记录。独立 `ai-quota-monitor-state` 分支只包含已检查的公开帖子 ID，不包含邮箱凭据。若邮件已接受但状态无法推送至 GitHub，后续可能重复通知。
- 单个数据源故障不影响另一家；两个数据源均故障则工作流失败，可在 Actions 日志检查。
- 当前免费来源的实时可用性和 QQ 邮箱实际发信需要在 GitHub Actions 上验证；本地单元测试模拟 HTTP 和 SMTP。

## 配置 QQ 邮箱

登录 https://mail.qq.com/，在设置中开启 SMTP/IMAP 服务，生成邮件授权码。

在 GitHub 仓库 **Settings → Secrets and variables → Actions → Secrets** 中添加：

| Secret | 值 |
| --- | --- |
| QQ_MAIL_ADDRESS | 发件 QQ 邮箱完整地址 |
| QQ_MAIL_AUTH_CODE | QQ 邮箱 SMTP 授权码 |
| QQ_MAIL_TO | 可选，单个接收地址；默认发给自己 |

请勿在聊天、代码、Git 提交、变量或日志中暴露授权码。

## 启用步骤

1. 在默认分支打开 Actions → AI quota monitor → Run workflow，选择 preview 检查两家来源，显示当前匹配动态，不发送邮件。
2. 设置 Secrets 后，选择 test，发送测试邮件到配置的接收地址。确认收件箱收到。
3. 选择 monitor，首次运行记录历史基线。
4. 无需创建额外变量，定时监测默认启用。若需暂停，在 Settings → Secrets and variables → Actions → Variables 中新增 `AI_QUOTA_MONITOR_ENABLED`，设为 `false`。

公开仓库使用标准 GitHub 托管 runner 的 Actions 运行通常免费。若之后改成私有仓库，应降低执行频率并查看账户 Actions 用量。公开仓库无活动时，GitHub 可能自动禁用定时工作流。每次运行最长 3 分钟。

## 本地测试

```bash
cd ai-quota-monitor
python3 -m unittest -v test_monitor.py
```
