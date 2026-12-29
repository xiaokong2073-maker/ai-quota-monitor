#!/usr/bin/env python3
"""Monitor public Codex and Gemini reset announcements and notify via QQ Mail."""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import json
import re
import sys
import urllib.parse
import urllib.request
import urllib.error
from pathlib import Path
from typing import Callable

from qq_mail_notify import Event, build_digest, read_mail_config, send_mail

API = "https://api.fxtwitter.com/2/profile/{handle}/statuses"
# Primary public announcement accounts. Their posts concern the relevant product.
ACCOUNTS = {
    "thsottiaux": "OpenAI / Codex",
    "_mohansolo": "Google Gemini / Antigravity",
}
RESET = re.compile(r"\b(?:reset(?:s|ting)?|refill(?:s|ed|ing)?|replenish(?:ed|ing)?|refresh(?:ed|ing)?)\b", re.I)
QUOTA = re.compile(r"\b(?:quota(?:s)?|usage(?: limits?)?|(?:rate|weekly|daily|session|5.hour) limits?|allowance(?:s)?|credits?|capacity)\b", re.I)
ANNOUNCE = re.compile(r"\b(?:again|tomorrow|today|tonight|everyone|all users|holiday|christmas|land(?:s|ed|ing)?|done|complete(?:d)?|now|by\s+\d)\b", re.I)
INCREASE = re.compile(r"\b(?:increas(?:e|ed|ing)|rais(?:e|ed|ing)|boost(?:ed|ing)?|doubl(?:e|ed|ing)|tripl(?:e|ed|ing)|\d+x)\b", re.I)
UNRELATED = re.compile(r"\b(?:password|factory|device|phone|keyboard|git|cache|settings|two.factor|2fa)\s+reset\b|\breset\s+(?:your|the|my)\s+(?:password|device|phone|settings)\b", re.I)


def is_signal(text: str) -> bool:
    """Conservative keyword classification; original text retained for review."""
    if UNRELATED.search(text) and not QUOTA.search(text):
        return False
    # Explicit quota refresh or a leader's reset teaser.
    if RESET.search(text) and (QUOTA.search(text) or ANNOUNCE.search(text)):
        return True
    if QUOTA.search(text) and INCREASE.search(text):
        return True
    return bool(re.search(r"\bback to\s*100\s*%", text, re.I))


def note_type(text: str) -> str:
    if QUOTA.search(text) and INCREASE.search(text) and not RESET.search(text):
        return "可能提高额度"
    if re.search(r"\b(?:tomorrow|tonight|will reset|reset again tomorrow|landing)\b", text, re.I):
        return "可能的重置预告"
    return "重置相关动态（请核对原文）"


def published_date(post: dict) -> str:
    for key in ("created_timestamp", "created_at"):
        value = post.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            try:
                if value >= 1_000_000_000_000:
                    value /= 1000
                return email.utils.format_datetime(dt.datetime.fromtimestamp(value, dt.timezone.utc))
            except (OSError, OverflowError, ValueError):
                continue
        if isinstance(value, str):
            try:
                parsed = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
            except ValueError:
                try:
                    parsed = email.utils.parsedate_to_datetime(value)
                except (ValueError, TypeError, OverflowError):
                    continue
            if parsed is not None and parsed.tzinfo is not None:
                return email.utils.format_datetime(parsed)
    return ""


def fetch_timeline(handle: str) -> list[dict]:
    """Read the documented public FxTwitter v2 timeline endpoint, replies included."""
    query = urllib.parse.urlencode({"count": 100, "with_replies": 1})
    url = API.format(handle=urllib.parse.quote(handle, safe="")) + "?" + query
    request = urllib.request.Request(url, headers={
        "Accept": "application/json", "User-Agent": "AI-Quota-Monitor/1.0"})
    with urllib.request.urlopen(request, timeout=15) as response:
        raw = response.read(5_000_001)
    if len(raw) > 5_000_000:
        raise ValueError("source response too large")
    payload = json.loads(raw)
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("unexpected FxTwitter response")
    result: list[dict] = []
    for entry in payload["results"]:
        if not isinstance(entry, dict):
            continue
        post = entry.get("status", entry)
        if not isinstance(post, dict):
            continue
        author = post.get("author") or post.get("user") or {}
        if not isinstance(author, dict):
            continue
        # Discard reposts or timeline entries authored by other accounts.
        author_handle = str(author.get("screen_name", "")).lower()
        if author_handle != handle.lower():
            continue
        pid = str(post.get("id") or post.get("id_str") or "")
        text = post.get("text")
        if not pid.isdecimal() or not isinstance(text, str) or not text.strip():
            continue
        result.append({"id": pid, "text": text.strip()[:3500], "date": published_date(post)})
    if not result:
        raise ValueError("no verifiable posts returned")
    return result


def read_state(path: Path) -> dict[str, set[str]]:
    if not path.is_file():
        return {}
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("version") != 1 or not isinstance(state.get("accounts"), dict):
        raise ValueError("invalid state")
    out: dict[str, set[str]] = {}
    for handle, ids in state["accounts"].items():
        if handle not in ACCOUNTS or not isinstance(ids, list) or not all(
            isinstance(pid, str) and pid.isdecimal() for pid in ids
        ):
            raise ValueError("invalid cursor state")
        out[handle] = set(ids)
    return out


def write_state(path: Path, state: dict[str, set[str]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps({"version": 1, "accounts": {
        k: sorted(v) for k, v in sorted(state.items())
    }}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def scan(state_path: Path, fetch: Callable[[str], list[dict]],
         deliver: Callable[[str, str], None], *, preview: bool = False) -> tuple[int, int]:
    old = read_state(state_path)
    new_state = {k: set(v) for k, v in old.items()}
    signals: list[Event] = []
    failures = 0
    for handle, provider in ACCOUNTS.items():
        try:
            posts = fetch(handle)
            if not posts:
                raise ValueError("empty timeline")
        except (OSError, ValueError, urllib.error.URLError) as exc:
            failures += 1
            print(f"{provider} 抓取失败（{type(exc).__name__}），保留原有状态。", file=sys.stderr)
            continue
        previous = old.get(handle)
        known = set(previous or ())
        # First successful fetch for each account sets baseline independently.
        unique = {}
        for post in posts:
            unique.setdefault(post["id"], post)
        for pid, post in unique.items():
            if (preview or previous is not None) and pid not in known and is_signal(post["text"]):
                signals.append(Event(
                    guid=f"{handle}:{pid}",
                    title=f"{provider}｜{note_type(post['text'])}",
                    link=f"https://x.com/{handle}/status/{pid}",
                    pub_date=post["date"],
                    description=f"@{handle}\n{post['text']}",
                ))
        new_state[handle] = known | set(unique)
        print(f"{provider}：读取 {len(unique)} 条；" +
              ("首次初始化，不补发历史公告。" if previous is None else "已检查新动态。"))
    if failures == len(ACCOUNTS):
        raise RuntimeError("all sources unavailable")
    if signals:
        subject, body = build_digest(signals)
        if preview:
            print(subject, body, sep="\n")
        else:
            deliver(subject, body)
            print(f"SMTP 已接受 {len(signals)} 条新公告的汇总邮件。")
    else:
        print("没有新匹配公告，不发送邮件。")
    if not preview and new_state != old:
        write_state(state_path, new_state)
    return len(signals), failures


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--state", type=Path)
    ap.add_argument("--preview", action="store_true")
    args = ap.parse_args()
    if args.state is None:
        ap.error("--state is required")
    try:
        if not args.preview:
            read_mail_config()
        _, failures = scan(args.state, fetch_timeline, send_mail, preview=args.preview)
        if failures:
            print(f"::warning::{failures} 个数据源失败，其余数据源状态独立处理。")
        return 0
    except Exception as exc:
        # Avoid logging secret values, raw HTTP responses and SMTP server responses.
        print(f"监测失败（{type(exc).__name__}），本次成功状态未提交。", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
