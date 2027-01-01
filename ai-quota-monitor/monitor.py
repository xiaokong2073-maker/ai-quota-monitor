#!/usr/bin/env python3
"""AI quota announcements: independent sources, checkpoints and health reports."""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import json
import re
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from qq_mail_notify import Event, RESET_STATUS, build_digest, local_time, read_mail_config, send_mail
from sources import Source, Item, digest, norm, fetch_source

CONFIG_FILE = Path(__file__).with_name("config.json")
# Strict alert classifier. "usage" alone is NOT an account quota.
QUOTA_TARGET = re.compile(r"\b(?:quotas?|(?:rate|usage|weekly|daily|session|five[- ]hour|5[- ]hour|message|prompt|request|compute[- ]based)[- ]limits?|(?:usage|weekly|daily)[- ]allowances?|(?:codex|gemini|antigravity)[- ]usage limits?)\b", re.I)
PLAN_RESET = re.compile(r"\b(?:plus|pro|ultra|business|enterprise|free)\s+(?:usage[- ]?)?reset\b", re.I)
RESET_ACTION = re.compile(r"\b(?:resets?|resetting|refill(?:s|ed|ing)?|replenish(?:es|ed|ing)?|refresh(?:es|ed|ing)?|restor(?:e|es|ed|ing))\b", re.I)
BANKED = re.compile(r"\b(?:banked|one[- ]time|bonus|extra|promotional)\b.{0,30}\breset(?:s)?\b|\breset (?:cards?|tokens?|credits?)\b", re.I)
UNRELATED = re.compile(r"\b(?:password|factory|device|phone|keyboard|git|cache|settings|two.factor|2fa|conversation|session state)\s+reset\b|\breset\s+(?:your|the|my)\s+(?:password|device|phone|settings)\b", re.I)
TECHNICAL = re.compile(r"\b(?:stack usage|analytics|usage menus?|quota reset (?:menu|button|indicator|dialog|ui|page|feature|option|command|logic|system|mechanism)|(?:quota|rate limit|usage limit) (?:display|indicator|counter|menu|button)|rate limit counters?|backend|request handler|refactor|bug(?:fix)?|fix(?:ed|es)?|unit tests?|error handling|telemetry)\b", re.I)
NEGATIVE = re.compile(r"\b(?:no|not|never|won't|cannot|can't|unable to|waiting for|when will|didn't|doesn't|hasn't|haven't|don't|have not)\b.{0,50}\b(?:reset|refill|refresh|restore)\b|\b(?:reset|refill|refresh)\b.{0,20}\b(?:not yet|not completed|not complete|not done|not finished|not applied|not propagated|didn't happen|not happening|hasn't happened)\b", re.I)
FAQ = re.compile(r"\b(?:how (?:to|do|can|does)|what happens|if you |when you |you can wait|once you exhaust|when your|may occasionally|may offer|can offer|can use|normally|typically|you can check|wait until|wait for the next|supports? resetting|my (?:weekly |daily )?quota)\b", re.I)
ROUTINE = re.compile(r"\b(?:every|each|per)\s+(?:(?:\d+|one|five|seven)\s+)?(?:hours?|days?|weeks?|months?)\b|\b(?:regular|routine|recurring|normal|automatic weekly)\s+(?:weekly\s+)?(?:reset|refresh)\b", re.I)
FUTURE = re.compile(r"\b(?:tomorrow|tonight|soon|next week|later today|will|going to|plan(?:ning)? to|scheduled to|expect(?:ed)? to|by\s+\d{1,2}(?::\d{2})?\s*(?:a\.?m\.?|p\.?m\.?))\b", re.I)
COMPLETED = re.compile(r"\b(?:done|completed?|finished|fully propagated|has been reset|have been reset|was reset|were reset|has been refilled|have been refilled|was refilled|we (?:have |just |already )?(?:reset|refilled|replenished|restored)|(?:has|have) (?:just |already )?(?:reset|refilled|replenished|restored))\b", re.I)
PROGRESS = re.compile(r"\b(?:resetting|refilling|replenishing|refreshing|restoring|rolling out|in progress|started)\b", re.I)
GRANTED = re.compile(r"\b(?:grant(?:s|ed|ing)?|issu(?:e|ed|ing)|giv(?:e|en|ing)|added|deposited|receiv(?:e|ed|ing)|got|available now)\b", re.I)
GRANT_DONE = re.compile(r"\b(?:granted|issued|given|added|deposited|received|got|available now)\b", re.I)
PLAN_AUDIENCE = re.compile(r"\b(?:plus|pro|ultra|business|enterprise|free)\s+(?:users?|subscribers?|accounts?)\b", re.I)
PERSONAL_COUNTDOWN = re.compile(r"^(?:your|my)\s+(?:(?:normal|regular|scheduled|weekly|daily|five[- ]hour|5[- ]hour)\s+)*(?:quota|(?:usage|rate)[- ]limits?)\b", re.I)
ANNOUNCED = re.compile(r"\b(?:for all\b.{0,35}\b(?:users|accounts|subscribers)|for everyone|for (?:all )?(?:plus|pro|ultra|business|enterprise|free) users)\b|\b(?:quota|usage[- ]limit|rate[- ]limit)\s+reset\s*[!.]?$", re.I)
MAX_ANNOUNCEMENT_AGE = 72 * 3600

@dataclass(frozen=True)
class Settings:
    sources: tuple[Source, ...]
    official_interval_minutes: int = 120
    failure_alert_after: int = 3
    history_days: int = 90
    max_seen_per_source: int = 3000
    weekly_report: bool = True

def load_config(path: Path = CONFIG_FILE) -> Settings:
    raw = json.loads(path.read_text(encoding="utf-8"))
    sources = tuple(Source(**s) for s in raw.pop("sources"))
    if not sources or len({s.id for s in sources}) != len(sources) or any(s.kind not in {"social","news","policy","rss"} for s in sources):
        raise ValueError("invalid source configuration")
    config = Settings(sources, **raw)
    if not (15 <= config.official_interval_minutes <= 1440 and 2 <= config.failure_alert_after <= 20 and 7 <= config.history_days <= 365 and 100 <= config.max_seen_per_source <= 10000):
        raise ValueError("invalid monitor settings")
    return config

def classify(text: str, kind: str = "social") -> str | None:
    """Only explicit account-limit resets are alertable, not quota policy or tech changes."""
    if kind == "policy":
        return None
    for clause in re.split(r"(?<=[.!?])\s+|[;\n]+", text):
        if not clause.strip() or clause.rstrip().endswith("?") or UNRELATED.search(clause) or TECHNICAL.search(clause) or NEGATIVE.search(clause) or FAQ.search(clause) or PERSONAL_COUNTDOWN.search(clause.strip()):
            continue
        target = bool(QUOTA_TARGET.search(clause) or (kind == "social" and PLAN_RESET.search(clause)))
        banked = bool(BANKED.search(clause))
        if not RESET_ACTION.search(clause) or not (target or (kind == "social" and banked and (ANNOUNCED.search(clause) or PLAN_AUDIENCE.search(clause)))):
            continue
        if ROUTINE.search(clause) and not banked:
            continue
        if banked and GRANTED.search(clause):
            if FUTURE.search(clause):
                return "reset_grant_forecast"
            return "reset_granted" if GRANT_DONE.search(clause) else "reset_grant_in_progress"
        if banked:
            # A reference to reset cards alone is not a grant or a completed reset.
            continue
        if FUTURE.search(clause):
            return "reset_forecast"
        if COMPLETED.search(clause):
            return "reset_done"
        if PROGRESS.search(clause):
            return "reset_in_progress"
        if ANNOUNCED.search(clause):
            return "reset_announced"
    return None


def recent_announcement(item: Item, now: int) -> bool:
    """Ignore undated or stale pages so rewritten historical snippets do not trigger."""
    import email.utils
    if not item.date:
        return False
    try:
        date = email.utils.parsedate_to_datetime(item.date)
        if date.tzinfo is None:
            return False
        age = now - date.timestamp()
        return -3600 <= age <= MAX_ANNOUNCEMENT_AGE
    except (ValueError, TypeError, OverflowError):
        return False

def announcement_scope(text: str) -> str:
    """Only repeat explicitly stated audience; never infer subscription coverage."""
    matches = re.findall(r"\b(Plus|Pro|Ultra|Business|Enterprise|Free)\s+(?:users?|accounts?|subscribers?|reset)\b", text, re.I)
    if matches:
        return "原文提到：" + "、".join(dict.fromkeys(x.title() for x in matches)) + "（其他套餐未确认）"
    if re.search(r"\b(?:for (?:all (?:our )?(?:(?:Codex|Gemini|Antigravity)\s+)?users|everyone)|all (?:our )?users)\b", text, re.I):
        return "原文提到所有用户（实际适用范围仍以账号为准）"
    return "原文未明确适用套餐，请核对公告和账号额度"


def empty_state(now: int) -> dict:
    return {"version":2,"sources":{},"recent_alerts":[],"last_report":now}

def blank_source() -> dict:
    return {"initialized":False,"seen":{},"last_attempt":0,"last_success":0,"failures":0,"alerted":False}

def read_state(path: Path, config: Settings, now: int) -> dict:
    if not path.is_file():
        return empty_state(now)
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict):
        raise ValueError("invalid checkpoint")
    if state.get("version") == 1:
        # Preserve V1 public post IDs; added sources get their own fresh baseline.
        if not isinstance(state.get("accounts"), dict):
            raise ValueError("invalid V1 checkpoint")
        migrated = empty_state(now)
        for key, values in state["accounts"].items():
            if not isinstance(values, list) or any(not isinstance(v,str) or not v.isdecimal() for v in values):
                raise ValueError("invalid V1 post IDs")
            if key in {s.id for s in config.sources}:
                info = blank_source()
                info.update(initialized=True, seen={v:now for v in values})
                migrated["sources"][key] = info
        return migrated
    if state.get("version") != 2 or not isinstance(state.get("sources"),dict) or not isinstance(state.get("recent_alerts"),list) or not isinstance(state.get("last_report"),int):
        raise ValueError("invalid V2 checkpoint")
    for sid, info in state["sources"].items():
        if not isinstance(info,dict) or not isinstance(info.get("initialized"),bool) or not isinstance(info.get("seen"),dict) or any(not isinstance(k,str) or not isinstance(v,int) for k,v in info["seen"].items()) or any(not isinstance(info.get(k),int) for k in ("last_attempt","last_success","failures")) or not isinstance(info.get("alerted"),bool):
            raise ValueError("invalid source checkpoint")
    for item in state["recent_alerts"]:
        if not isinstance(item,dict) or any(not isinstance(item.get(k),str) for k in ("source","product","category","fingerprint")) or not isinstance(item.get("at"),int) or any(not isinstance(item.get(k),list) or not all(isinstance(v,str) for v in item[k]) for k in ("tokens","numbers")):
            raise ValueError("invalid recent alert")
    return state

def write_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(state,ensure_ascii=False,sort_keys=True,separators=(",",":"))+"\n", encoding="utf-8")
    temp.replace(path)

def timestamp(now: int) -> str:
    import email.utils
    return email.utils.format_datetime(dt.datetime.fromtimestamp(now,dt.timezone.utc))

def is_due(source: Source, info: dict, config: Settings, now: int, scheduled: bool) -> bool:
    if not scheduled or source.kind == "social" or not info["last_attempt"]:
        return True
    # Failed official sources are retried at the next 15-minute tick.
    interval = 15 if info["failures"] else config.official_interval_minutes
    # Allow one minute of scheduler jitter.
    return now-info["last_attempt"] >= (interval-1)*60

def alert_key(source: Source, category: str, text: str, now: int) -> dict:
    value = norm(text)
    value = re.sub(r"https?://\S+|@\w+", " ", value)
    words = set(re.findall(r"[a-z0-9]+",value))
    numbers = re.findall(r"\b\d+(?:\.\d+)?%?\b",value)
    return {"source":source.id,"product":source.product,"category":category,
            "fingerprint":digest(re.sub(r"[^a-z0-9%]+"," ",value).strip()),
            "tokens":sorted(digest(w)[:16] for w in words)[:300],
            "numbers":sorted(digest(n)[:16] for n in numbers),"at":now}

def duplicate(candidate: dict, recent: list[dict]) -> bool:
    for prev in recent:
        if prev["source"] == candidate["source"] or prev["product"] != candidate["product"] or prev["category"] != candidate["category"]:
            continue
        if prev["fingerprint"] == candidate["fingerprint"]:
            return True
        # Conservative near-duplicate suppression: never merge different phases/products or numbers.
        if candidate["category"] == "policy" or prev["numbers"] != candidate["numbers"]:
            continue
        a,b = set(prev["tokens"]),set(candidate["tokens"])
        if min(len(a),len(b)) >= 8 and len(a&b)/len(a|b) >= .88:
            return True
    return False

def event(source: Source, item: Item, category: str) -> Event:
    return Event(f"{source.id}:{item.key}", f"{source.product}｜{RESET_STATUS[category][0]}", item.url,
                 item.date, item.text[:1500], source.product, category, source.name, announcement_scope(item.text))

def describe_error(exc: Exception) -> str:
    return f"HTTP {exc.code}" if isinstance(exc,urllib.error.HTTPError) else type(exc).__name__

def prune_seen(seen: dict, current: set[str], config: Settings, now: int) -> dict:
    cutoff = now-config.history_days*86400
    result = {k:v for k,v in seen.items() if v>=cutoff or k in current}
    if len(result)>config.max_seen_per_source:
        keep = sorted((k for k in result if k not in current), key=lambda k:result[k], reverse=True)
        result = {k:result[k] for k in current | set(keep[:max(0,config.max_seen_per_source-len(current))])}
    return result

def health_report(state: dict, config: Settings) -> str:
    lines = ["【每周运行报告】"]
    for source in config.sources:
        info = state["sources"].get(source.id,blank_source())
        status = f"连续失败 {info['failures']} 次" if info["failures"] else ("已初始化" if info["initialized"] else "等待初始化")
        last = local_time(timestamp(info["last_success"])) if info["last_success"] else "暂无"
        lines.append(f"• {source.name}：{status}；最近记录成功时间 {last}")
    return "\n".join(lines)

def scan(path: Path, config: Settings, fetch: Callable[[Source],list[Item]], deliver: Callable[[str,str],None], *,
         scheduled: bool=False, preview: bool=False, now: int | None=None) -> tuple[int,int,int]:
    now = int(time.time()) if now is None else now
    old = read_state(path,config,now)
    state=copy.deepcopy(old)
    recent = [x for x in state["recent_alerts"] if now-x["at"] <= 48*3600][-400:]
    state["recent_alerts"] = recent
    # Keep state only for configured sources, so removed sources don't grow forever.
    state["sources"]={k:v for k,v in state["sources"].items() if k in {s.id for s in config.sources}}
    chosen = [s for s in config.sources if preview or is_due(s,state["sources"].get(s.id,blank_source()),config,now,scheduled)]
    notices, events = [], []
    failures=0
    # Concurrent independent fetches keep the 9-source workflow short even on timeouts.
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures={s.id:pool.submit(fetch,s) for s in chosen}
        for source in chosen:
            info=state["sources"].setdefault(source.id,blank_source())
            try:
                items=futures[source.id].result()
                if not items and source.kind != "news":
                    raise ValueError("empty source")
                if len(items) > config.max_seen_per_source:
                    raise ValueError("source snapshot exceeds configured bound")
            except Exception as exc:
                failures+=1
                info["last_attempt"]=now
                info["failures"]+=1
                print(f"::warning::{source.name} 抓取失败（{describe_error(exc)}），连续 {info['failures']} 次。")
                if info["failures"] >= config.failure_alert_after and not info["alerted"]:
                    notices.append(f"【数据源故障】{source.name} 连续 {info['failures']} 次检查失败（{describe_error(exc)}）。其他可用来源继续监测。")
                    info["alerted"]=True
                continue
            if info["alerted"]:
                notices.append(f"【数据源恢复】{source.name} 已恢复正常。")
            was_failed=bool(info["failures"])
            info["failures"]=0
            info["alerted"]=False
            unique = {i.key:i for i in items}
            before=info["seen"]
            initial=not info["initialized"]
            if source.kind == "policy":
                # Static pricing/help changes are diagnostic only, not reset notifications.
                seen={k:before.get(k,now) for k in unique}
            else:
                seen=dict(before)
                for key,item in unique.items():
                    if preview or (not initial and key not in before):
                        category=classify(item.text,source.kind)
                        if category and recent_announcement(item,now):
                            signature=alert_key(source,category,item.text,now)
                            if preview or not duplicate(signature,recent):
                                events.append(event(source,item,category))
                                if not preview:
                                    recent.append(signature)
                            else:
                                print(f"{source.name}：已合并跨来源重复动态。")
                    if key not in seen or (now-seen[key] >= config.history_days*86400):
                        seen[key]=now
                seen=prune_seen(seen,set(unique),config,now)
            info["seen"]=seen
            info["initialized"]=True
            # Avoid a Git checkpoint commit every 15 minutes when nothing has changed.
            if source.kind != "social" or initial or was_failed or before!=seen or now-info["last_success"]>=7200:
                info["last_attempt"]=now
                info["last_success"]=now
            print(f"{source.name}：读取 {len(items)} 条相关记录；"+("建立首次基线，不补发历史通知。" if initial and not preview else "检查完成。"))
    if not preview and config.weekly_report and now-state["last_report"]>=7*86400:
        notices.append(health_report(state,config))
        state["last_report"]=now
    if events or notices:
        subject,body=build_digest(events,notices,detected_at=timestamp(now))
        if preview:
            print("只读预览（不会发邮件或保存状态）\n"+subject+"\n"+body)
        else:
            deliver(subject,body)
            print(f"SMTP 已接受通知：{len(events)} 条额度重置公告、{len(notices)} 条运行提醒。")
    else:
        print("没有新的明确额度重置公告或运行提醒，不发送邮件。")
    if not preview:
        state["recent_alerts"]=recent[-400:]
        if state!=old or not path.is_file():
            write_state(path,state)
    print(f"检查汇总：计划 {len(chosen)} 个来源，成功 {len(chosen)-failures} 个，失败 {failures} 个；另有 {len(config.sources)-len(chosen)} 个未到检查时间。")
    return len(events),failures,len(chosen)

def main() -> int:
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--state",type=Path,required=True)
    ap.add_argument("--config",type=Path,default=CONFIG_FILE)
    ap.add_argument("--preview",action="store_true")
    ap.add_argument("--scheduled",action="store_true")
    args=ap.parse_args()
    try:
        config=load_config(args.config)
        if not args.preview:
            read_mail_config()
        _,failures,total=scan(args.state,config,fetch_source,send_mail,scheduled=args.scheduled,preview=args.preview)
        # 2 means the health checkpoint was safely written but all attempted sources failed.
        return 2 if total and failures==total else 0
    except Exception as exc:
        print(f"监测流程失败（{describe_error(exc)}），不提交本次检查点。",file=sys.stderr)
        return 1

if __name__=="__main__":
    raise SystemExit(main())
