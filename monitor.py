#!/usr/bin/env python3
import argparse
import json
import os
import re
import ssl
import sys
import time
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urldefrag, urljoin, urlparse
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
CONFIG_PATH = ROOT / "sources.json"
STATE_PATH = ROOT / ".monitor-state.json"
CHINA_TZ = timezone(timedelta(hours=8))
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
STATE_VERSION = 2
SOURCE_CHECK_HOUR = 8
REMIND_LEAD_MINUTES = 20
REMIND_WAIT_SECONDS = 5 * 3600 + 1200
APPOINTMENT_RE = re.compile(
    r"(?P<prefix>(?:线上)?预约(?:兑换)?(?:期|期限|时间)[^。；\n]{0,100}?)"
    r"(?P<year>20\d{2})年(?P<month>\d{1,2})月(?P<day>\d{1,2})日\s*"
    r"(?P<hour>\d{1,2})(?:\s*时\s*|\s*:\s*)"
    r"(?:(?P<minute>\d{1,2})\s*分?)?"
)


class PageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []
        self._link = None
        self._text = []
        self._ignored_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._ignored_depth += 1
            return
        if self._ignored_depth:
            return
        if tag == "a" and self._link is None:
            self._link = {"href": dict(attrs).get("href", ""), "parts": []}
        elif tag == "br":
            self._text.append("\n")

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._ignored_depth = max(0, self._ignored_depth - 1)
            return
        if self._ignored_depth:
            return
        if tag == "a" and self._link is not None:
            self.links.append((self._link["href"], "".join(self._link["parts"])))
            self._link = None
        if tag in ("p", "div", "li", "tr", "h1", "h2", "h3", "section"):
            self._text.append("\n")

    def handle_data(self, data):
        if self._ignored_depth:
            return
        self._text.append(data)
        if self._link is not None:
            self._link["parts"].append(data)

    @property
    def text(self):
        return "".join(self._text)


def clean_text(value):
    return re.sub(r"\s+", " ", value).strip()


def decode_html(data, header_charset=None):
    meta = re.search(
        br"charset\s*=\s*[\"']?\s*([a-zA-Z0-9_-]+)", data[:16384], re.IGNORECASE
    )
    meta_charset = meta.group(1).decode("ascii") if meta else None
    candidates = [meta_charset, header_charset, "utf-8", "gb18030"]
    for charset in dict.fromkeys(item for item in candidates if item):
        normalized = charset.lower().replace("_", "-")
        if normalized in ("iso-8859-1", "latin-1"):
            continue
        if normalized in ("gb2312", "gbk"):
            charset = "gb18030"
        try:
            return data.decode(charset)
        except (LookupError, UnicodeDecodeError):
            continue
    return data.decode("utf-8", errors="replace")


def fetch_text(url, verify_tls=True, legacy_tls=False):
    request = Request(
        url,
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "zh-CN,zh;q=0.9",
        },
    )
    context = None
    if not verify_tls or legacy_tls:
        context = ssl.create_default_context()
    if not verify_tls:
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    if legacy_tls:
        # 建行旧服务器需要 legacy renegotiation，仅对显式配置的站点放开。
        context.options |= getattr(ssl, "OP_LEGACY_SERVER_CONNECT", 0x4)
    with urlopen(request, timeout=30, context=context) as response:
        data = response.read()
        charset = response.headers.get_content_charset()
    return decode_html(data, charset)


def is_relevant(title, config):
    return (
        any(word in title for word in config["title_keywords"])
        and any(word in title for word in config["action_keywords"])
        and not any(word in title for word in config["exclude_keywords"])
    )


def parse_listing(html, base_url, config):
    parser = PageParser()
    parser.feed(html)
    items = {}
    for href, raw_title in parser.links:
        title = clean_text(raw_title)
        if not href or not title or not is_relevant(title, config):
            continue
        url = urldefrag(urljoin(base_url, href)).url
        if urlparse(url).scheme not in ("http", "https"):
            continue
        if url not in items or len(title) > len(items[url]):
            items[url] = title
    return items


def extract_article(html, region=None):
    parser = PageParser()
    parser.feed(html)
    full_text = clean_text(parser.text)
    if region and region not in full_text:
        return False, ""

    keywords = ("预约期", "预约时间", "预约兑换期限", "预约兑换时间", "核实期", "兑换期")
    lines = []
    seen = set()
    for raw_line in parser.text.splitlines():
        line = clean_text(raw_line)
        if not line or not any(word in line for word in keywords):
            continue
        positions = [line.find(word) for word in keywords if word in line]
        start = max(0, min(positions) - 20)
        if len(line) > 320:
            line = line[start : start + 320] + "…"
        if line not in seen:
            seen.add(line)
            lines.append(line)
        if len(lines) == 4:
            break
    return True, "\n".join(lines)[:700]


def parse_appointments(html, default_label):
    parser = PageParser()
    parser.feed(html)
    appointments = {}
    for raw_line in parser.text.splitlines():
        line = clean_text(raw_line)
        if "预约" not in line:
            continue
        for match in APPOINTMENT_RE.finditer(line):
            prefix = match.group("prefix")
            if any(word in prefix for word in ("结束", "核实", "修改", "撤销", "取消", "查询")):
                continue
            values = match.groupdict()
            try:
                start = datetime(
                    int(values["year"]),
                    int(values["month"]),
                    int(values["day"]),
                    int(values["hour"]),
                    int(values["minute"] or 0),
                    tzinfo=CHINA_TZ,
                )
            except ValueError:
                continue
            label = line[: match.start()]
            label = re.sub(
                r"^\s*(?:[（(][一二三四五六七八九十\d]+[）)]|[一二三四五六七八九十]+、|\d+[、.])\s*",
                "",
                label,
            )
            label = clean_text(label).strip("：:。 ") or default_label
            start_text = start.isoformat()
            appointments[(start_text, label)] = {"start": start_text, "label": label[-60:]}
    return sorted(appointments.values(), key=lambda item: item["start"])


def load_state():
    if not STATE_PATH.exists():
        return {"version": STATE_VERSION, "initialized": False, "items": {}}
    return json.loads(STATE_PATH.read_text(encoding="utf-8"))


def save_state(state):
    STATE_PATH.write_text(
        json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def push_bark(title, body, link="", level="timeSensitive"):
    bark_url = os.environ.get("BARK_URL", "").strip()
    parsed = urlparse(bark_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise RuntimeError("未配置有效的 BARK_URL，请在 GitHub Secrets 中设置完整 Bark 推送地址")

    payload = {
        "title": title,
        "body": body,
        "group": "辽宁省纪念币预约",
        "level": level,
    }
    if link:
        payload["url"] = link
    request = Request(
        bark_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": USER_AGENT},
        method="POST",
    )
    try:
        with urlopen(request, timeout=20) as response:
            response_data = response.read()
    except HTTPError as exc:
        raise RuntimeError(f"Bark 推送失败：HTTP {exc.code}") from None
    except URLError as exc:
        raise RuntimeError(f"Bark 推送失败：{exc.reason}") from None

    try:
        result = json.loads(response_data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        result = {}
    if result.get("code", 200) != 200:
        raise RuntimeError(f"Bark 推送被拒绝：{result.get('message', '未知错误')}")


def state_entry(source_name, title, appointments=None, previous=None):
    entry = {
        "source": source_name,
        "title": title,
        "first_seen": previous.get("first_seen") if previous else datetime.now(CHINA_TZ).isoformat(timespec="seconds"),
    }
    if appointments is not None:
        previous_reminders = {
            (item["start"], item.get("label", "")): item.get("reminded_at")
            for item in (previous or {}).get("appointments", [])
        }
        entry["appointments"] = []
        for appointment in appointments:
            saved = dict(appointment)
            reminder_key = (saved["start"], saved.get("label", ""))
            if previous_reminders.get(reminder_key):
                saved["reminded_at"] = previous_reminders[reminder_key]
            entry["appointments"].append(saved)
    return entry


def fetch_article_details(source, url, title):
    article = fetch_text(
        url, source.get("verify_tls", True), source.get("legacy_tls", False)
    )
    allowed, summary = extract_article(article, source.get("article_contains"))
    appointments = parse_appointments(article, title)
    return allowed, summary, appointments


def notify_item(source_name, title, url, summary, updated):
    heading = "纪念币预约公告更新" if updated else "发现新的纪念币预约公告"
    parts = [title, f"来源：{source_name}"]
    if summary:
        parts.append(summary)
    parts.append(f"公告链接：{url}")
    push_bark(heading, "\n\n".join(parts), url)


def wait_until(target, clock=None, sleep=time.sleep):
    clock = clock or (lambda: datetime.now(CHINA_TZ))
    announced = False
    while True:
        remaining = (target - clock()).total_seconds()
        if remaining <= 0:
            return
        if not announced:
            print(
                f"  本次任务将等待 {int(remaining // 60)} 分钟，"
                f"在 {target:%m-%d %H:%M} 发送预约前提醒",
                flush=True,
            )
            announced = True
        sleep(min(remaining, 60))


def send_due_reminders(state, now=None, wait=True, sleep=time.sleep, clock=None):
    now = now or datetime.now(CHINA_TZ)
    clock = clock or (lambda: datetime.now(CHINA_TZ))
    deadline = now + timedelta(seconds=REMIND_WAIT_SECONDS if wait else 0)

    pending = []
    for url, item in state.get("items", {}).items():
        for appointment in item.get("appointments", []):
            if appointment.get("reminded_at"):
                continue
            try:
                start = datetime.fromisoformat(appointment["start"]).astimezone(CHINA_TZ)
            except ValueError:
                continue
            if start <= now:
                continue
            pending.append(
                (start - timedelta(minutes=REMIND_LEAD_MINUTES), start, url, item, appointment)
            )
    pending.sort(key=lambda entry: entry[0])

    for reminder_time, start, url, item, appointment in pending:
        if reminder_time > deadline:
            print(
                f"  预约 {start:%m-%d %H:%M} 距离还远，本次只登记，由后续任务负责提醒",
                flush=True,
            )
            break
        if reminder_time > clock():
            wait_until(reminder_time, clock, sleep)
        label = appointment.get("label") or item["title"]
        start_text = start.strftime("%Y年%m月%d日 %H:%M")
        minutes_left = max(0, int((start - clock()).total_seconds() // 60))
        push_bark(
            f"预约即将开始（前{REMIND_LEAD_MINUTES}分钟提醒）",
            f"{label}\n来源：{item['source']}\n预约开始：{start_text}\n"
            f"距离预约开始约 {minutes_left} 分钟，请提前准备好证件和预约入口。\n公告链接：{url}",
            url,
        )
        appointment["reminded_at"] = clock().isoformat(timespec="seconds")
        save_state(state)
        print(f"  已发送预约前提醒：{label}（{start_text}）", flush=True)


def run_monitor(config, dry_run=False):
    if not dry_run and not os.environ.get("BARK_URL", "").strip():
        raise RuntimeError("未配置 BARK_URL，请在 GitHub Secrets 中设置完整 Bark 推送地址")

    state = None if dry_run else load_state()
    first_run = bool(state is not None and not state.get("initialized"))
    items = {} if state is None else state.setdefault("items", {})
    today = datetime.now(CHINA_TZ).date().isoformat()
    dirty = False
    if state is not None:
        if state.get("version") != STATE_VERSION:
            state["version"] = STATE_VERSION
            dirty = True
        if state.get("last_check_date") != today:
            state["last_check_date"] = today
            dirty = True

    errors = []
    successful_sources = 0
    matched_total = 0
    for source in config["sources"]:
        name = source["name"]
        try:
            html = fetch_text(
                source["url"], source.get("verify_tls", True), source.get("legacy_tls", False)
            )
            current = parse_listing(html, source["url"], config)
            successful_sources += 1
            matched_total += len(current)
            print(f"{name}：发现 {len(current)} 条相关公告")
        except Exception as exc:
            errors.append(f"{name}: {exc}")
            print(f"警告：{name} 访问失败：{exc}", file=sys.stderr)
            continue

        if dry_run:
            for url, title in current.items():
                print(f"  - {title}\n    {url}")
            continue

        for url, title in current.items():
            previous = items.get(url)
            if first_run:
                if url not in items:
                    appointments = None
                    try:
                        allowed, _, appointments = fetch_article_details(source, url, title)
                        if not allowed:
                            appointments = []
                    except Exception as exc:
                        print(f"警告：历史公告预约时间读取失败：{exc}", file=sys.stderr)
                    items[url] = state_entry(name, title, appointments)
                    dirty = True
                continue
            if previous and previous.get("title") == title and "appointments" in previous:
                continue
            if previous and previous.get("title") == title:
                try:
                    _, _, appointments = fetch_article_details(source, url, title)
                except Exception as exc:
                    print(f"警告：预约时间补充读取失败，将次日重试：{exc}", file=sys.stderr)
                    continue
                items[url] = state_entry(name, title, appointments, previous)
                dirty = True
                print(f"  已补充 {len(appointments)} 个预约时间：{title}")
                continue

            summary = ""
            appointments = None
            try:
                allowed, summary, appointments = fetch_article_details(source, url, title)
            except Exception as exc:
                if source.get("article_contains"):
                    errors.append(f"{name} 公告详情: {exc}")
                    print(f"警告：无法核验公告地区，将稍后重试：{title}", file=sys.stderr)
                    continue
                allowed = True
                print(f"警告：公告详情读取失败，仍发送标题提醒：{exc}", file=sys.stderr)

            if not allowed:
                items[url] = state_entry(name, title, [], previous)
                dirty = True
                print(f"  跳过非辽宁公告：{title}")
                continue

            notify_item(name, title, url, summary, bool(previous))
            items[url] = state_entry(name, title, appointments, previous)
            save_state(state)
            dirty = False
            print(f"  已推送：{title}，记录 {len(appointments or [])} 个预约时间")

    if successful_sources == 0:
        raise RuntimeError("所有监控源均访问失败：" + "；".join(errors))
    if dry_run:
        print(f"检查完成：{successful_sources} 个来源，{matched_total} 条相关公告")
        return

    if first_run:
        push_bark(
            "辽宁省纪念币预约监控已启动",
            f"已连接 {successful_sources} 个建行官方入口，记录 {len(items)} 条现有公告。"
            "首次运行不推送历史公告，之后只提醒新增或更新的预约、兑换公告；"
            "识别到预约时间后，会在开始前20分钟再次提醒。",
            config["sources"][0]["url"],
            level="active",
        )
        state["initialized"] = True
        dirty = True
    if dirty:
        save_state(state)
    send_due_reminders(state)
    print(f"检查完成：{successful_sources} 个来源，{matched_total} 条相关公告")


def run_scheduled(config, now=None):
    if not os.environ.get("BARK_URL", "").strip():
        raise RuntimeError("未配置 BARK_URL，请在 GitHub Secrets 中设置完整 Bark 推送地址")
    state = load_state()
    now = now or datetime.now(CHINA_TZ)
    source_check_due = (
        not state.get("initialized")
        or state.get("version", 1) < STATE_VERSION
        or (
            state.get("last_check_date") != now.date().isoformat()
            and now.hour >= SOURCE_CHECK_HOUR
        )
    )
    if source_check_due:
        run_monitor(config)
        return
    send_due_reminders(state, now)
    print("今日公告检测已完成，本次仅检查预约前20分钟提醒")


def main():
    parser = argparse.ArgumentParser(description="辽宁省纪念币、纪念钞预约公告监控")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="只检查并输出公告，不推送、不保存状态")
    mode.add_argument("--test-push", action="store_true", help="只发送 Bark 测试通知")
    args = parser.parse_args()

    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    try:
        if args.test_push:
            push_bark(
                "Bark 测试成功",
                "辽宁省纪念币、纪念钞预约提醒已配置成功，后续新公告会推送到此设备。",
                config["sources"][0]["url"],
                level="active",
            )
            print("Bark 测试通知已发送")
        elif args.dry_run:
            run_monitor(config, dry_run=True)
        else:
            run_scheduled(config)
    except RuntimeError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
