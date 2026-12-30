# -*- coding: utf-8 -*-
"""
嘉立创 (JLC) 每日自动签到 - 本地 / GitHub Actions 通用版

来源：基于 https://github.com/Foticing/LC-AutoSign (MIT License) 的核心流程改造
改动：
  1. 零第三方依赖：用标准库 urllib / http.client 替代 requests，本地 python 直接跑
  2. 通知渠道由 Server 酱 换成 PushPlus (www.pushplus.plus)
  3. 打印各接口原始返回，便于本地排查 token 是否有效
  4. 无论签到成功/已签到/失败都推送一条结果，方便验证 PushPlus 通道

用法：
  python jlc_sign_local.py              # 签到 + PushPlus 推送
  python jlc_sign_local.py --no-push    # 只签到，不推送

配置：读取环境变量 JLC_TOKEN / PUSHPLUS_TOKEN；未设置时会尝试读取脚本同目录下的 .env 文件（本地用）。
注意：token 属于敏感信息，.env 已被 .gitignore 忽略，请勿提交到 Git 仓库或发给他人。
"""

import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime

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

JLC_TOKEN = os.getenv("JLC_TOKEN", "")
PUSHPLUS_TOKEN = os.getenv("PUSHPLUS_TOKEN", "")
PUSH_TITLE = "嘉立创签到汇总"

# ======== 接口配置（与上游一致） ========
SIGN_URL = "https://m.jlc.com/api/activity/sign/signIn?source=3"
ASSETS_URL = "https://m.jlc.com/api/appPlatform/center/assets/selectPersonalAssetsInfo"
VOUCHER_URL = "https://m.jlc.com/api/activity/sign/receiveVoucher"

UA = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_2_1 like Mac OS X) "
    "AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 "
    "Html5Plus/1.0 (Immersed/20) JlcMobileApp"
)


# ======== 工具函数 ========
def mask(s, keep=4):
    """脱敏打印"""
    s = str(s)
    if len(s) <= keep:
        return "*" * len(s)
    return f"{s[:2]}****{s[-2:]}"


def fmt_num(v):
    """金豆数量是浮点数，整数时去掉 .0"""
    try:
        f = float(v)
        return int(f) if f.is_integer() else f
    except (TypeError, ValueError):
        return v


def get_json(url, token, timeout=15):
    """GET 请求并解析 JSON，失败时带上响应体方便排查"""
    headers = {
        "X-JLC-AccessToken": token,
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
    }
    req = urllib.request.Request(url, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code}: {body[:300]}") from e
    try:
        return json.loads(body)
    except json.JSONDecodeError as e:
        raise RuntimeError(f"响应不是 JSON: {body[:300]}") from e


def push_plus(title, content, token=None, timeout=15):
    """PushPlus 推送（沿用你验证可用的 http.client 写法）"""
    token = token or PUSHPLUS_TOKEN
    payload = json.dumps(
        {"token": token, "title": title, "content": content, "template": "txt"},
        ensure_ascii=False,
    )
    conn = http.client.HTTPSConnection("www.pushplus.plus", timeout=timeout)
    try:
        conn.request(
            "POST",
            "/send",
            payload.encode("utf-8"),
            {"Content-Type": "application/json"},
        )
        res = conn.getresponse()
        data = res.read().decode("utf-8", errors="replace")
        return res.status, data
    finally:
        conn.close()


# ======== 单个账号签到 ========
def sign_in(access_token, retries=3, backoff=10):
    """返回 dict: {state, account, gain, balance, text}"""
    last_err = None
    for attempt in range(1, retries + 1):
        try:
            # 1. 先查资产信息，拿 customerCode 和当前金豆余额
            assets = get_json(ASSETS_URL, access_token)
            print("   [资产接口] 原始返回:", json.dumps(assets, ensure_ascii=False)[:400])

            data = assets.get("data") or {}
            customer_code = data.get("customerCode") or "未知账号"
            balance = data.get("integralVoucher")
            if balance is None:
                print("   ⚠️ 资产接口里没有 integralVoucher 字段，余额按 0 处理")
                balance = 0
            balance = fmt_num(balance)
            account = mask(customer_code)
            print(f"   [账号] {account}，当前金豆：{balance}")

            # 2. 执行签到
            sign = get_json(SIGN_URL, access_token)
            print("   [签到接口] 原始返回:", json.dumps(sign, ensure_ascii=False)[:400])

            if not sign.get("success"):
                message = sign.get("message") or "未知错误"
                if "已经签到" in message:
                    print(f"ℹ️ [账号{account}] 今日已签到")
                    return {
                        "state": "already", "account": account, "gain": 0,
                        "balance": balance,
                        "text": f"ℹ️ 账号({account})：今日已签到，当前金豆：{balance}",
                    }
                print(f"❌ [账号{account}] 签到失败 - {message}")
                return {
                    "state": "failed", "account": account, "gain": 0,
                    "balance": balance,
                    "text": f"❌ 账号({account})：签到失败 - {message}",
                }

            sdata = sign.get("data") or {}
            gain_num = sdata.get("gainNum")
            status = sdata.get("status")

            # 3. status > 0 才算签到成功
            if status and status > 0:
                if gain_num:
                    print(f"✅ [账号{account}] 今日签到成功，+{gain_num} 金豆")
                    return {
                        "state": "success", "account": account, "gain": gain_num,
                        "balance": balance + gain_num,
                        "text": f"✅ 账号({account})：获取{gain_num}个金豆，当前总数：{balance + gain_num}",
                    }
                # 第七天：金豆为 0/None，改领 8 金豆券
                voucher = get_json(VOUCHER_URL, access_token)
                print("   [第七天接口] 原始返回:", json.dumps(voucher, ensure_ascii=False)[:400])
                if voucher.get("success"):
                    print(f"🎉 [账号{account}] 第七天签到成功")
                    return {
                        "state": "seventh", "account": account, "gain": 8,
                        "balance": balance + 8,
                        "text": f"🎉 账号({account})：第七天签到成功，当前金豆总数：{balance + 8}",
                    }
                print(f"ℹ️ [账号{account}] 第七天签到失败，无金豆获取")
                return {
                    "state": "failed", "account": account, "gain": 0,
                    "balance": balance,
                    "text": f"⚠️ 账号({account})：第七天领券失败 - {voucher.get('message', '未知')}",
                }

            print(f"ℹ️ [账号{account}] 今日已签到或签到失败 (status={status})")
            return {
                "state": "already", "account": account, "gain": 0,
                "balance": balance,
                "text": f"ℹ️ 账号({account})：今日已签到，当前金豆：{balance}",
            }

        except (RuntimeError, OSError, TimeoutError) as e:
            last_err = e
            print(f"⚠️ [账号{mask(access_token)}] 第{attempt}次请求失败: {e}")
            if attempt < retries:
                wait = backoff * attempt
                print(f"⏳ {wait} 秒后重试...")
                time.sleep(wait)
        except KeyError as e:
            print(f"❌ 数据解析失败：缺少键 {e}")
            return {
                "state": "failed", "account": "未知", "gain": 0, "balance": 0,
                "text": f"❌ 数据解析失败：缺少键 {e}",
            }
        except Exception as e:  # noqa: BLE001
            print(f"❌ 未知错误: {e}")
            return {
                "state": "failed", "account": "未知", "gain": 0, "balance": 0,
                "text": f"❌ 未知错误：{e}",
            }

    return {
        "state": "failed", "account": "未知", "gain": 0, "balance": 0,
        "text": f"❌ 请求重试 {retries} 次仍失败：{last_err}",
    }


# ======== 主流程 ========
def main():
    no_push = "--no-push" in sys.argv

    if not JLC_TOKEN.strip():
        print("❌ 未配置 JLC_TOKEN")
        return 1

    print("🏁 嘉立创自动签到开始")
    print(f"🔑 使用 Token: {mask(JLC_TOKEN)}")

    result = sign_in(JLC_TOKEN.strip())
    print(f"\n📋 签到结果：{result['state']} | {result['text']}")

    if no_push:
        print("⏭️ 已指定 --no-push，跳过推送")
        return 0

    if not PUSHPLUS_TOKEN.strip():
        print("❌ 未配置 PUSHPLUS_TOKEN，无法推送")
        return 1

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    content = (
        f"{result['text']}\n\n"
        f"签到时间：{now}\n"
        f"签到状态：{result['state']}"
    )

    print(f"\n📤 正在通过 PushPlus 推送到微信...")
    try:
        http_status, body = push_plus(PUSH_TITLE, content)
        print(f"   HTTP {http_status} 返回: {body}")
        try:
            resp = json.loads(body)
        except json.JSONDecodeError:
            resp = {}
        if str(resp.get("code")) == "200":
            print("✅ PushPlus 推送成功，请查看微信消息")
            return 0
        print(f"❌ PushPlus 推送失败: {resp.get('msg') or body[:200]}")
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"❌ PushPlus 推送异常: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
