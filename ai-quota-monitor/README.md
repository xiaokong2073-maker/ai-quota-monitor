# AI 额度重置监测 V3.0

## 推送规则（严格模式）

只有明确提到**账户用量额度、配额或用量限制重置**的近期公开公告才发送邮件。通知标题直接包含产品名称和状态：

| 类型 | 邮件标题示例 |
| --- | --- |
| 明确声明完成 | 【Codex｜额度重置完成公告】 |
| 明确预告 | 【Codex｜额度重置预告（尚未确认生效）】 |
| 正在重置 | 【Antigravity｜额度重置进行中（未确认完成）】 |
| 明确提到重置但无完成说明 | 【Codex｜额度重置声明（未确认完成）】 |
| 发放一次性重置权益 | 【Codex｜一次性重置卡已发放（需手动使用）】 |

邮件正文首先给出中文结论和适用对象，再给出公告发布时间、来源、原文及链接。公告时间并非生效时间，也不等于个人账号额度已到账。没有明确对象的“明天再重置”“按下了按钮”等短句默认不推送，避免误读；所以上述规则会提高精度但不保证捕捉全部暗示性公告。

明确排除：

- 堆栈用量、缓存、分析数据、UI、代码修复等技术更新（例如 `reduce stack usage`）。
- 普通额度增加、减少、定价规则变化、例行五小时或每周刷新。
- 用户问题、否定表述、静态帮助文字、没有可靠发布时间的历史公告。
- 72 小时以前首次出现的公告不作为新事件发送；公告已见记录保留，升级不重新发送历史通知。

## 来源与频率

| 类型 | 来源 | 检查间隔及用途 |
| --- | --- | --- |
| X | Codex @thsottiaux；Antigravity @_mohansolo（公开 FxTwitter v2 API） | 计划每 15 分钟，明确且近期的重置公告才推送 |
| 官方更新 | ChatGPT/Codex changelog；Antigravity changelog；Antigravity Blog RSS | 约每 2 小时，仅有可信发布时间且明确重置才推送；当前无法获得可靠日期的变更日志片段默认仅记录 |
| 官方额度规则 | Codex pricing / help；Antigravity plans；Gemini Apps limits | 约每 2 小时，后台参考，不发送页面变更通知 |

调度计划每小时第 7、22、37、52 分执行，实际可能因 GitHub 调度延迟而远晚于计划。正常官方来源按实际检查时间决定是否到期。官方来源失败在下一次定时运行重试；两个 X 来源每次尝试，遇到 400/404 或上游 5xx 时尝试较短的含回复时间线、再试普通主帖时间线（后者不能获取回复）。HTTP 401/403 不尝试绕过；429 尊重限流提醒。

参数和来源在 [config.json](config.json)。单次临时 HTTP 故障尝试重试一次。连续失败 3 次提醒一次，恢复时提醒一次；运维邮件标题标注明确“非额度重置通知”。默认关闭每周报告，可把 weekly_report 改成 true 开启。

## 去重与状态

独立状态分支 `ai-quota-monitor-state` 保存公开帖 ID、哈希及健康状态，不保存邮箱地址、授权码或完整正文。已有 V2 状态保留，首次成功抓取新来源建立基线；公告历史默认保留 90 天。只在 SMTP 接受通知后提交该次状态；如果邮件已接受但 GitHub 状态推送失败，可能重复发送。邮件通道自身故障无法通过同一邮箱报告，请检查 Actions。

## QQ 邮箱与运行

原有 Secrets 无需更改。新仓库需要：

| Secret | 值 |
| --- | --- |
| QQ_MAIL_ADDRESS | 发件 QQ 邮箱完整地址 |
| QQ_MAIL_AUTH_CODE | QQ 邮箱 SMTP 授权码 |
| QQ_MAIL_TO | 可选接收地址，默认发给自己 |

授权码不能放在公开仓库、变量、聊天、日志中。

- Actions → AI quota monitor → Run workflow：`preview` 只读预览，不发邮件或更新状态；`test` 发送标记为测试的邮件；`monitor` 立即检查全部来源。
- 默认分支更新自动运行单元测试及正式检查。
- 若需暂停定时任务，在 Actions Variables 添加 AI_QUOTA_MONITOR_ENABLED=false；恢复时删除或改为 true。
- 公开仓库标准 GitHub 托管 runner 通常免费。但 GitHub 调度可能延迟、长期无活动可能禁用，请关注工作流运行记录。

## 本地测试

```bash
cd ai-quota-monitor
python3 -m unittest -v test_monitor.py
python3 monitor.py --preview --state /tmp/ai-quota-preview.json
```

真实 HTTP 检查依赖公共来源；免费接口及网页结构可能变化。程序不登录任何 AI 账户，不消耗模型额度。
