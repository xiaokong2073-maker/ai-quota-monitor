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


@dataclass(frozen=True)
class Event:
    guid: str
    title: str
    link: str
    pub_date: str
    description: str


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


def build_digest(events: list[Event]) -> tuple[str, str]:
    lines = [
        f"检测到 {len(events)} 条新的额度相关动态。",
        "来源为公开 X 动态（通过 FxTwitter API 获取）。关键词识别结果需结合原文核对，"
        "公告发布时间不一定是实际重置时间，适用套餐以官方说明和个人账户显示为准。",
    ]
    for i, event in enumerate(events, 1):
        lines.extend(["", f"{i}. {event.title}", f"发布时间 {local_time(event.pub_date)}",
                      event.description, f"原文 {event.link}"])
    return f"AI 额度监测｜{len(events)} 条新动态", "\n".join(lines)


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
        send_mail("AI 额度监测｜QQ 邮箱测试",
                  "收到此邮件说明 QQ 邮箱发送通道已接通。该邮件为手动测试。")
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
