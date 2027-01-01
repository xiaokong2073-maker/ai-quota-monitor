#!/usr/bin/env python3
"""QQ Mail SMTP transport using Python's standard library."""
from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import smtplib
import ssl
import sys
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import format_datetime, make_msgid, parsedate_to_datetime
from zoneinfo import ZoneInfo

SMTP_HOST = "smtp.qq.com"
SMTP_PORT = 465
BEIJING = ZoneInfo("Asia/Shanghai")
RESET_STATUS = {
    "reset_done": ("额度重置完成公告", "公开来源明确说明重置已完成。"),
    "reset_forecast": ("额度重置预告（尚未确认生效）", "公开来源预告将进行额度重置，尚未确认生效。"),
    "reset_in_progress": ("额度重置进行中（未确认完成）", "公开来源明确表示正在重置额度，未确认全部完成。"),
    "reset_announced": ("额度重置声明（未确认完成）", "公开来源明确提到额外额度重置，但没有确认完成。"),
    "reset_granted": ("一次性重置卡已发放（需手动使用）", "公开来源宣布发放一次性重置权益；发放不等于额度已重置，需核对账号并按说明使用。"),
    "reset_grant_in_progress": ("一次性重置卡发放中（未确认到账）", "公开来源宣布正在发放一次性重置权益，未确认全部发放完成；发放不等于额度已重置。"),
    "reset_grant_forecast": ("一次性重置卡发放预告", "公开来源预告将发放一次性重置权益，目前未确认发放或生效。"),
}


@dataclass(frozen=True)
class Event:
    guid: str
    title: str
    link: str
    pub_date: str
    description: str
    product: str = ""
    category: str = ""
    source: str = ""
    scope: str = ""


def local_time(value: str) -> str:
    if not value:
        return "未注明"
    try:
        time = parsedate_to_datetime(value)
        if time.tzinfo is not None:
            return time.astimezone(BEIJING).strftime("%Y-%m-%d %H:%M:%S（北京时间）")
    except (ValueError, TypeError, OverflowError):
        pass
    return "未能解析"


def build_digest(events: list[Event], notices: list[str] | None = None, *,
                 detected_at: str = "") -> tuple[str, str]:
    notices = notices or []
    lines = ["AI 额度重置监测 · V3（仅明确重置公告）", f"检测时间：{local_time(detected_at)}"]
    if events:
        groups = {}
        for event in events:
            label, _ = RESET_STATUS[event.category]
            key = (event.product, label)
            groups[key] = groups.get(key, 0) + 1
        summary = [f"{product}｜{label}" + (f" ×{n}" if n > 1 else "") for (product,label),n in groups.items()]
        subject = "【" + "；".join(summary[:3]) + (f"；另{len(summary)-3}类" if len(summary)>3 else "") + "】"
        lines.extend(["", "【结论速览】", *[f"• {x}" for x in summary], "以上是公开公告，不等于你的账号已到账；请以账号实况为准。"])
        for i,event in enumerate(events,1):
            _, conclusion = RESET_STATUS[event.category]
            lines.extend(["",f"{i}. {event.title}", f"中文结论：{conclusion}",
                          f"适用对象：{event.scope or '原文未明确'}",
                          f"公告发布时间：{local_time(event.pub_date)}（不是实际生效时间）",
                          f"来源：{event.source}",f"公告原文：{event.description}",f"原文链接：{event.link}"])
    elif any("数据源故障" in n for n in notices):
        subject = "【监测故障｜非额度重置通知】"
    elif any("数据源恢复" in n for n in notices):
        subject = "【监测恢复｜非额度重置通知】"
    else:
        subject = "【每周健康报告｜非额度重置通知】"
    if notices:
        lines.extend(["", "【监测运行状态（与额度是否重置无关）】", *notices])
    lines.extend(["", "项目：https://github.com/xiaokong2073-maker/ai-quota-monitor"])
    return subject, "\n".join(lines)


def read_mail_config() -> tuple[str, str, str]:
    sender = os.environ.get("QQ_MAIL_ADDRESS", "").strip()
    code = os.environ.get("QQ_MAIL_AUTH_CODE", "").strip()
    recipient = os.environ.get("QQ_MAIL_TO", "").strip() or sender

    def valid_address(address: str) -> bool:
        return bool(re.fullmatch(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", address))

    if not valid_address(sender) or not sender.lower().endswith("@qq.com"):
        raise ValueError("QQ_MAIL_ADDRESS 必须是完整的 @qq.com 邮箱地址")
    if not code or any(ch.isspace() for ch in code):
        raise ValueError("QQ_MAIL_AUTH_CODE 未设置或包含空白字符")
    if not valid_address(recipient):
        raise ValueError("QQ_MAIL_TO 必须是单个有效邮箱地址")
    return sender, code, recipient


def send_mail(subject: str, body: str) -> None:
    sender, code, recipient = read_mail_config()
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, recipient, subject
    msg["Date"] = format_datetime(dt.datetime.now(dt.timezone.utc))
    msg["Message-ID"] = make_msgid()
    msg.set_content(body, charset="utf-8")
    with smtplib.SMTP_SSL(SMTP_HOST, SMTP_PORT, timeout=25,
                          context=ssl.create_default_context()) as smtp:
        smtp.login(sender, code)
        if smtp.send_message(msg):
            raise smtplib.SMTPException("recipient refused")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--test", action="store_true", required=True)
    ap.parse_args()
    try:
        send_mail("【V3 邮箱测试｜非额度重置通知】",
                  "收到此邮件说明 QQ 邮箱发送通道已接通。本邮件仅用于测试，不代表任何平台已经重置额度。")
        print("SMTP 服务器已接受测试邮件，请查看收件箱及垃圾邮件。")
        return 0
    except ValueError as exc:
        print(f"配置错误：{exc}", file=sys.stderr)
    except smtplib.SMTPAuthenticationError:
        print("SMTP 认证失败，请检查 SMTP 服务和授权码。", file=sys.stderr)
    except (smtplib.SMTPException, OSError) as exc:
        print(f"SMTP 发送失败（{type(exc).__name__}）。", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
