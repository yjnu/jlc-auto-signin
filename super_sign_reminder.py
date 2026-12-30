# -*- coding: utf-8 -*-
"""
立创商城「超级会员日」签到提醒（本地脚本，零第三方依赖）

流程：
  1. 抓取 https://activity.szlcsc.com/super.html 静态 HTML
  2. 提取 <div class="sign-in-date">11月30日-12月11日</div>（页面里中间可能夹 <!-- --> 注释）
  3. 按东八区 (UTC+8) 当天日期判断：start <= today < end（前闭后开）时，
     通过 PushPlus 推送微信提醒；不在区间内不推送
  4. 抓取/解析失败时，同样通过 PushPlus 推送一条错误信息

用法：
  python super_sign_reminder.py                      # 正常跑一次
  python super_sign_reminder.py --date 2026-12-05    # 用指定日期模拟“今天”（本地测试区间判断）
  python super_sign_reminder.py --no-push            # 只检查，不推送
  python super_sign_reminder.py --url https://...    # 换抓取地址（测试失败分支用）

配置：读取环境变量 PUSHPLUS_TOKEN；未设置时会尝试读取脚本同目录下的 .env 文件（本地用）。
"""

import argparse
import http.client
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from html import unescape

# ======== 配置 ========
def _load_dotenv():
    """极简 .env 加载：KEY=VALUE 行，已存在的环境变量优先（GitHub Secrets 注入的值不会被覆盖）"""
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env")
    if not os.path.isfile(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_dotenv()

PUSHPLUS_TOKEN = os.getenv("PUSHPLUS_TOKEN", "")
PUSH_TITLE = "超级会员日签到"
PAGE_URL = "https://activity.szlcsc.com/super.html"
TZ8 = timezone(timedelta(hours=8))

UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2_1 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148"
)

DATE_DIV_RE = re.compile(
    r'<div[^>]*class="[^"]*\bsign-in-date\b[^"]*"[^>]*>(.*?)</div>', re.S
)
RANGE_RE = re.compile(
    r"(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*[-–—~至]\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日"
)


# ======== PushPlus ========
def push_plus(title, content, timeout=15):
    payload = json.dumps(
        {"token": PUSHPLUS_TOKEN, "title": title, "content": content, "template": "txt"},
        ensure_ascii=False,
    )
    conn = http.client.HTTPSConnection("www.pushplus.plus", timeout=timeout)
    try:
        conn.request(
            "POST", "/send", payload.encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        res = conn.getresponse()
        body = res.read().decode("utf-8", errors="replace")
        return res.status, body
    finally:
        conn.close()


def do_push(title, content):
    """返回 True/False，并打印结果"""
    if not PUSHPLUS_TOKEN.strip():
        print("❌ 未配置 PUSHPLUS_TOKEN，无法推送")
        return False
    print("📤 正在通过 PushPlus 推送到微信...")
    try:
        status, body = push_plus(title, content)
        print(f"   HTTP {status} 返回: {body[:300]}")
        try:
            resp = json.loads(body)
        except json.JSONDecodeError:
            resp = {}
        if str(resp.get("code")) == "200":
            print("✅ PushPlus 推送成功")
            return True
        print(f"❌ PushPlus 推送失败: {resp.get('msg') or body[:200]}")
        return False
    except Exception as e:  # noqa: BLE001
        print(f"❌ PushPlus 推送异常: {e}")
        return False


# ======== 抓取与解析 ========
def fetch_html(url, retries=3, backoff=3, timeout=20):
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                charset = resp.headers.get_content_charset() or "utf-8"
                return resp.read().decode(charset, errors="replace")
        except Exception as e:  # noqa: BLE001
            last_err = e
            print(f"⚠️ 第 {attempt} 次抓取失败: {e}")
            if attempt < retries:
                time.sleep(backoff * attempt)
    raise RuntimeError(f"连续 {retries} 次抓取失败: {last_err}")


def extract_date_text(html):
    """取 .sign-in-date 的文本，去掉 HTML 注释和标签"""
    m = DATE_DIV_RE.search(html)
    if not m:
        raise RuntimeError("页面里没找到 class='sign-in-date' 元素（页面结构可能变了）")
    inner = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)
    inner = re.sub(r"<[^>]+>", "", inner)
    text = unescape(inner).strip()
    if not text:
        raise RuntimeError("sign-in-date 元素内容为空")
    return text


def parse_range(text):
    m = RANGE_RE.search(text)
    if not m:
        raise RuntimeError(f"无法从“{text}”解析出日期区间")
    sm, sd, em, ed = (int(x) for x in m.groups())
    return sm, sd, em, ed


def resolve_window(today, sm, sd, em, ed):
    """把不带年份的 M月D日-M月D日 映射到离今天最近/包含今天的年份窗口"""
    candidates = []
    for y in (today.year - 1, today.year, today.year + 1):
        try:
            start = date(y, sm, sd)
        except ValueError:
            continue
        end_year = y + 1 if (em, ed) < (sm, sd) else y
        try:
            end = date(end_year, em, ed)
        except ValueError:
            continue
        candidates.append((start, end))
    if not candidates:
        raise RuntimeError(f"日期非法：{sm}月{sd}日-{em}月{ed}日")
    for start, end in candidates:
        if start <= today < end:
            return start, end
    # 未命中：返回离今天最近的窗口，仅用于打印说明
    return min(
        candidates,
        key=lambda w: min(abs((today - w[0]).days), abs((today - w[1]).days)),
    )


# ======== 主流程 ========
def main():
    parser = argparse.ArgumentParser(description="立创超级会员日签到提醒")
    parser.add_argument("--date", help="用指定日期(YYYY-MM-DD)代替今天，仅用于本地测试")
    parser.add_argument("--url", default=PAGE_URL, help="活动页地址")
    parser.add_argument("--no-push", action="store_true", help="只检查不推送")
    args = parser.parse_args()

    now8 = datetime.now(TZ8)
    if args.date:
        today = datetime.strptime(args.date, "%Y-%m-%d").date()
        print(f"🧪 使用模拟日期: {today}")
    else:
        today = now8.date()
    print(f"🕗 东八区当前时间: {now8.strftime('%Y-%m-%d %H:%M:%S')}，判定日期: {today}")

    # 1. 抓取 + 解析；任何异常都推送错误
    try:
        html = fetch_html(args.url)
        date_text = extract_date_text(html)
        print(f"📅 页面签到日期: {date_text}")
        sm, sd, em, ed = parse_range(date_text)
        start, end = resolve_window(today, sm, sd, em, ed)
        print(f"🔢 解析区间: {start} ~ {end}（前闭后开：含 {start}，不含 {end}）")
    except Exception as e:  # noqa: BLE001
        err_msg = f"❌ 获取超级会员日页面失败：{e}"
        print(err_msg)
        if not args.no_push:
            content = (
                f"{err_msg}\n\n"
                f"时间：{now8.strftime('%Y-%m-%d %H:%M:%S')} (UTC+8)\n"
                f"链接：{args.url}"
            )
            do_push(PUSH_TITLE, content)
        return 1

    # 2. 判断是否在区间内（前闭后开）
    in_range = start <= today < end
    if not in_range:
        print(f"⏭️ 今天 {today} 不在 [{start}, {end}) 内，不推送")
        return 0

    print(f"✅ 今天 {today} 在会员日签到区间内，准备推送提醒")
    if args.no_push:
        print("⏭️ 已指定 --no-push，跳过推送")
        return 0

    content = (
        f"会员日当天（{date_text}），记得去签到！\n\n"
        f"活动页：{PAGE_URL}\n"
        f"推送时间：{now8.strftime('%Y-%m-%d %H:%M:%S')} (UTC+8)"
    )
    ok = do_push(PUSH_TITLE, content)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
