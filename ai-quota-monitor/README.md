# AI 额度公告监测 V2.0

## 来源与频率

| 类型 | 来源 | 检查间隔 |
| --- | --- | --- |
| X | Codex @thsottiaux；Antigravity @_mohansolo（公开 FxTwitter v2 API） | 每 15 分钟 |
| 官方更新 | ChatGPT/Codex changelog；Antigravity changelog；Antigravity Blog RSS | 约每 2 小时 |
| 官方额度规则 | Codex pricing / help；Antigravity plans；Gemini Apps limits | 约每 2 小时 |

定时任务每小时第 7、22、37、52 分钟执行，官方来源按上次检查时间单独判断是否到期。实际执行可能因 GitHub 调度而延迟。官方来源失败会在下一次定时运行时重试；正常的官方来源不需要每 15 分钟检查。

所有来源和健康参数放在 [config.json](config.json)。默认连续失败 3 次时提醒一次，恢复时提醒一次；健康报告每 7 天一次。单次 HTTP 临时故障尝试重试一次，对明显禁止访问的页面不强行重试。

## 通知与去重

- 独立区分 Codex、Antigravity 与 Gemini Apps，不把某一产品的额度公告等同于另一产品。
- 关键字规则区分可能已重置、重置预告、待确认动态、额度增减与规则变化；邮件包含来源、检测时间、可用的原始发布时间与链接。
- 官方规则页面只比较额度相关段落与表格行的规范化哈希，正文未变而排序变化不通知，新增或删除会提示规则变化。这不等于某个个人账户的额度完成重置。
- 同一账号的公开帖 ID、官方文章链接或文字哈希去重；同产品同类型的跨来源重复/高度相似动态在 48 小时内合并。不同产品和重置预告/完成阶段不会合并。
- 首次成功抓取每个新来源建立基线，不补发历史动态。V1 的已见帖子 ID 会保留并迁移至 V2。
- 公告 ID/哈希历史默认保留 90 天，每个来源最多 3000 条；当前实际返回的项目优先保留。近 48 小时的跨来源去重指纹最多 400 条。
- 独立状态分支 `ai-quota-monitor-state` 保存公开帖子 ID、哈希和健康状态，不保存邮箱地址、授权码或完整公告正文。无新动态时减少不必要的状态写入。
- 只在 SMTP 接受通知后提交最新状态；如果 SMTP 已接受但 GitHub 状态推送失败，可能重复发送。邮件自身故障无法通过同一邮箱通道报告，请查看 Actions 失败记录。

## QQ 邮箱

现有 Secrets 保持不变。如果在新仓库部署，登录 QQ 邮箱开启 SMTP 服务后，进入仓库 Settings → Secrets and variables → Actions → Secrets 添加：

| Secret | 值 |
| --- | --- |
| QQ_MAIL_ADDRESS | 发件 QQ 邮箱完整地址 |
| QQ_MAIL_AUTH_CODE | QQ 邮箱 SMTP 授权码 |
| QQ_MAIL_TO | 可选，单个接收地址，默认发给自己 |

授权码不能放在公开仓库、变量、聊天或日志中。

## 运行和维护

1. 默认分支提交程序时自动运行单元测试；若已配置邮箱，自动检查所有来源并建立/更新状态。如果没有邮箱配置，只执行只读来源预览。
2. Actions → AI quota monitor → Run workflow：`preview` 只读取所有来源，不发送邮件也不更新状态；`test` 发送测试邮件；`monitor` 立即检查全部来源。
3. 如需暂停定时任务，仓库 Actions Variables 中设置 `AI_QUOTA_MONITOR_ENABLED=false`；恢复则删除变量或设为 `true`。
4. 定期查看 Actions 和每周报告。公开仓库标准 GitHub 托管 runner 通常免费；若切换成私有仓库，需要重新评估频率和运行额度。GitHub 可能延迟定时任务，并可能在公开仓库长期无活动时停掉定时工作流（可手动重新启用）。每次任务最长 5 分钟。

## 局限

免费 FxTwitter 接口返回的时间线数量有限，若平台调整接口可能漏报。含回复时间线返回 400/404 时会尝试较短的含回复时间线，再尝试普通主帖时间线；后者仅监测主帖，并在 Actions 日志标记降级。官方网页采用无需浏览器的静态 HTML 提取；JS 渲染、机器人拦截、网页结构修改可能导致抓取失败或误报。博客优先使用公开 RSS，失败时尝试博客列表中的可见标题，标题备用模式无法读取完整文章。关键词与近重复算法不能判断所有隐晦公告、语境或适用套餐。请通过邮件原文和账户实际额度确认。程序不登录 Codex 或 Gemini 账户，不请求任何模型 API。

## 本地测试

```bash
cd ai-quota-monitor
python3 -m unittest -v test_monitor.py
python3 monitor.py --preview --state /tmp/ai-quota-preview.json
```

预览无需邮箱密钥，但需要能够访问公开数据源的网络。
