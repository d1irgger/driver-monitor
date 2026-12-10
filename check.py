import os, re, sys, json, time, datetime
from urllib.parse import quote

import requests
from playwright.sync_api import sync_playwright

TARGET_START_DATE   = datetime.date(2026, 12, 10)
CHECK_INTERVAL_DAYS = 8
BASELINE_FILE       = "baseline.json"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 关掉 HTTP/2 是修 ERR_HTTP2_PROTOCOL_ERROR 的关键
BROWSER_ARGS = ["--disable-http2", "--no-sandbox", "--disable-dev-shm-usage"]

WX_APPID    = os.environ.get("WX_APPID", "")
WX_SECRET   = os.environ.get("WX_SECRET", "")
WX_OPENID   = os.environ.get("WX_OPENID", "")
WX_TEMPLATE = os.environ.get("WX_TEMPLATE_ID", "")

# 确认服务的地址（Cloudflare Worker + 自定义域名）
ACK_URL     = os.environ.get("ACK_URL", "")
ACK_SECRET  = os.environ.get("ACK_SECRET", "")

# RTX 5070 桌面版固定值；Secrets 里填了就以 Secrets 为准
NVIDIA_PSID = os.environ.get("NVIDIA_PSID") or "131"
NVIDIA_PFID = os.environ.get("NVIDIA_PFID") or "1070"

NAMES = {"nvidia": "NVIDIA RTX 5070 显卡驱动",
         "amd":    "AMD B650 芯片组驱动",
         "msi":    "MSI B650M 主板 BIOS"}

MSI_URLS = ["https://www.msi.cn/Motherboard/B650M-GAMING-WIFI/support",
            "https://www.msi.com/Motherboard/B650M-GAMING-WIFI/support"]

AMD_URLS = ["https://www.amd.com/zh-cn/support/downloads/drivers.html/chipsets/am5/b650.html",
            "https://www.amd.com/en/support/downloads/drivers.html/chipsets/am5/b650.html"]


def get_bj_today():
    tz = datetime.timezone(datetime.timedelta(hours=8))
    return datetime.datetime.now(tz).date()


def normalize(key, raw):
    if not raw:
        return ""
    pat = {"nvidia": r"\b(\d{3}\.\d{2})\b",
           "amd":    r"\b(\d+\.\d+(?:\.\d+){1,2})\b",
           "msi":    r"\b([0-9A-Z]{4,6}v[0-9A-Z]{1,3})\b"}[key]
    m = re.search(pat, raw)
    return m.group(1) if m else ""


def _open(page, urls, wait_ms=4000):
    last = None
    for u in urls:
        for _ in range(2):
            try:
                page.goto(u, timeout=60000, wait_until="commit")
                page.wait_for_timeout(wait_ms)
                body = page.inner_text("body")
                if body and len(body) > 200:
                    return body
                last = RuntimeError("页面内容过短")
            except Exception as e:
                last = e
                print("打开失败 %s -> %s" % (u, e))
                page.wait_for_timeout(2000)
    raise RuntimeError(str(last))


def _deep_find(obj, key):
    """在任意嵌套层级里找第一个匹配的键。"""
    if isinstance(obj, dict):
        v = obj.get(key)
        if isinstance(v, str) and v.strip():
            return v.strip()
        for v in obj.values():
            r = _deep_find(v, key)
            if r:
                return r
    elif isinstance(obj, list):
        for v in obj:
            r = _deep_find(v, key)
            if r:
                return r
    return ""


def fetch_nvidia():
    path = "/services_toolkit/services/com/nvidia/services/AjaxDriverService.php"
    base = {"func": "DriverManualLookup", "psid": NVIDIA_PSID, "pfid": NVIDIA_PFID,
            "osID": "135", "languageCode": "1033", "sort1": "0",
            "numberOfResults": "1"}
    # 不同地区的后端对这几个过滤参数的反应不一样，逐个试
    variants = [{"dch": "1", "isWHQL": "1"},
                {"isWHQL": "1"},
                {"dch": "1", "isWHQL": "0"},
                {"dch": "0", "isWHQL": "1"},
                {}]
    last = ""
    for host in ("https://gfwsl.geforce.com", "https://gfwsl.geforce.cn"):
        for v in variants:
            params = dict(base)
            params.update(v)
            tag = "%s %s" % (host.split("//")[1], v)
            try:
                r = requests.get(host + path, params=params, timeout=20,
                                 headers={"User-Agent": UA})
                data = r.json()
            except Exception as e:
                last = "%s -> %r" % (tag, e)
                continue

            if str(data.get("Success")) != "1":
                last = "%s -> Success=%s %s" % (
                    tag, data.get("Success"), _deep_find(data, "MessageValue"))
                continue

            ver = _deep_find(data, "Version")
            if re.match(r"^\d{3}\.\d{2}$", ver or ""):
                print("NVIDIA 命中参数:", tag)
                return ver

            ids = data.get("IDS") or [{}]
            info = ids[0].get("downloadInfo") or {}
            last = "%s -> 无 Version，keys=%s" % (tag, list(info.keys())[:15])

    raise RuntimeError("NVIDIA 无有效返回（psid=%s pfid=%s）：%s"
                       % (NVIDIA_PSID, NVIDIA_PFID, last))


def _click_tab(page, names):
    for n in names:
        try:
            page.get_by_text(n, exact=True).first.click(timeout=4000)
            page.wait_for_timeout(3000)
            return n
        except Exception:
            continue
    return ""


def fetch_msi_board(page):
    """同时取 BIOS 版本和驱动页签里的 AMD 芯片组驱动版本（该页没有 table，只能读正文）。"""
    out = {"bios": "", "chipset": ""}
    errs = {}

    body = _open(page, MSI_URLS, 4000)

    # ---- BIOS 版本 ----
    _click_tab(page, ["BIOS"])
    body_bios = page.inner_text("body")
    m = re.search(r"\b([0-9A-Z]{4,6}v[0-9A-Z]{1,3})\b", body_bios)
    if m:
        out["bios"] = m.group(1)
    else:
        errs["msi"] = "BIOS 未匹配到版本；正文前 300 字：%s" % body_bios[:300].replace("\n", " | ")

    # ---- 驱动页签里的 AMD Chipset Driver（页签文字是"驱动程序"） ----
    _click_tab(page, ["驱动程序", "驅動程式", "Driver"])
    page.wait_for_timeout(2500)
    body_drv = page.inner_text("body")

    m = re.search(r"(?:AMD\s*)?(?:Chipset\s*Driver|芯片组驱动)[\s\S]{0,200}?(\d+\.\d+(?:\.\d+){1,2})",
                  body_drv, re.I)
    if m:
        out["chipset"] = m.group(1)
    else:
        i = body_drv.lower().find("chipset")
        if i < 0:
            i = body_drv.find("芯片组")
        snip = body_drv[max(0, i - 120): i + 500] if i >= 0 else body_drv[:500]
        errs["amd"] = "未匹配到 Chipset 版本；附近文本：%s" % snip.replace("\n", " | ")

    return out, errs


def fetch_amd_official():
    """优先直连 AMD 官网：纯 HTTP 拉 HTML，从里面找芯片组驱动的 Revision Number。
    成功返回 (版本号, 说明)；失败返回 ("", 说明)。"""
    for u in AMD_URLS:
        try:
            r = requests.get(u, timeout=25, headers={
                "User-Agent": UA,
                "Accept": "text/html,application/xhtml+xml",
                "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            })
        except Exception as e:
            note = "%s 异常 %r" % (u, e)
            print("AMD 官方:", note)
            continue

        if not r.ok:
            note = "%s HTTP %s" % (u, r.status_code)
            print("AMD 官方:", note)
            continue

        html = r.text
        m = re.search(r"Revision Number[\s\S]{0,300}?(\d+\.\d+(?:\.\d+){1,2})", html, re.I)
        if not m:
            m = re.search(r"\b(\d{1,2}\.\d{2}\.\d{2}\.\d{3})\b", html)

        if m:
            return m.group(1), "AMD 官网 %s" % u

        idx = html.find("Revision Number")
        snip = html[idx: idx + 300] if idx >= 0 else html[:200]
        note = ("%s 打开了（%d 字节）但没匹配到版本；Revision 附近：%s"
                % (u, len(html), re.sub(r"\s+", " ", snip)[:300]))
        print("AMD 官方:", note)

    return "", "AMD 官网纯 HTTP 取不到，已回退到微星驱动列表"


def fetch_latest():
    out = {"nvidia": "", "amd": "", "msi": ""}
    errs = {}

    try:
        out["nvidia"] = normalize("nvidia", fetch_nvidia())
    except Exception as e:
        errs["nvidia"] = str(e)
        print("NVIDIA 失败:", e)

    amd_ver, amd_note = fetch_amd_official()
    out["amd"] = normalize("amd", amd_ver)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True, args=BROWSER_ARGS)
        page = browser.new_context(user_agent=UA, locale="zh-CN").new_page()
        try:
            board, berrs = fetch_msi_board(page)
            out["msi"] = normalize("msi", board["bios"])
            if not out["amd"]:
                out["amd"] = normalize("amd", board["chipset"])
            else:
                berrs.pop("amd", None)
            errs.update(berrs)
        except Exception as e:
            errs["msi"] = str(e)
            if not out["amd"]:
                errs["amd"] = str(e)
            print("MSI 页面失败:", e)
        browser.close()

    if not out["amd"]:
        errs["amd"] = amd_note

    return out, errs


def send_wechat(content, tip, url="", first="硬件驱动监控"):
    if not all([WX_APPID, WX_SECRET, WX_OPENID, WX_TEMPLATE]):
        print("微信参数不全，跳过推送")
        return
    try:
        tok = requests.get("https://api.weixin.qq.com/cgi-bin/token", timeout=15,
                           params={"grant_type": "client_credential",
                                   "appid": WX_APPID, "secret": WX_SECRET}).json()
        at = tok.get("access_token")
        if not at:
            print("取 access_token 失败:", tok)
            return
        payload = {"touser": WX_OPENID, "template_id": WX_TEMPLATE, "url": url,
                   "data": {"first":   {"value": first[:60],     "color": "#d93025"},
                            "content": {"value": content[:180], "color": "#d93025"},
                            "tip":     {"value": tip[:180],     "color": "#07c160"}}}
        r = requests.post("https://api.weixin.qq.com/cgi-bin/message/template/send",
                          params={"access_token": at}, json=payload, timeout=15).json()
        print("推送结果:", r)
    except Exception as e:
        print("推送异常:", e)


def save(b):
    with open(BASELINE_FILE, "w", encoding="utf-8") as f:
        json.dump(b, f, indent=2, ensure_ascii=False)


def is_due(baseline, today):
    last = baseline.get("last_check")
    if not last or datetime.date.fromisoformat(last) < TARGET_START_DATE:
        return today >= TARGET_START_DATE
    return (today - datetime.date.fromisoformat(last)).days >= CHECK_INTERVAL_DAYS


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "schedule"
    with open(BASELINE_FILE, encoding="utf-8") as f:
        baseline = json.load(f)
    today = get_bj_today()

    # 手动触发（Actions 上点 Run workflow）时跳过 8 天周期判断。
    # GITHUB_EVENT_NAME 是 GitHub 自动注入的环境变量，不依赖 workflow 里传参。
    event = os.environ.get("GITHUB_EVENT_NAME", "")
    force = os.environ.get("FORCE") == "1" or event == "workflow_dispatch"
    print("运行模式: %s | 事件: %s | 强制: %s" % (mode, event or "-", force))

    if mode == "schedule" and not force and not is_due(baseline, today):
        print(f"未到周期（上次 {baseline.get('last_check') or '无'}），退出")
        return

    latest, errs = fetch_latest()
    print("本次抓取:", latest)
    print("失败详情:", errs)
    got = {k: v for k, v in latest.items() if v}

    if mode == "update_baseline":
        # 只有你点了卡片（Worker 触发本 workflow）才会走这里
        baseline.update(got)
        if got:
            baseline["last_check"] = today.isoformat()
        if errs:
            baseline["debug"] = errs
        else:
            baseline.pop("debug", None)
        save(baseline)
        print("基线已刷新:", baseline)
        return

    if not got:
        if errs:
            baseline["debug"] = errs
            save(baseline)
        send_wechat("⚠️ 三个来源全部抓取失败，监控可能已失效。",
                    "请打开仓库里的 baseline.json 看 debug 字段。", "",
                    first="⚠️ 抓取失败")
        return

    # 注意：这里只推消息，不改基线；基线要等你点卡片后由 update_baseline 更新
    baseline["last_check"] = today.isoformat()
    if errs:
        baseline["debug"] = errs
    else:
        baseline.pop("debug", None)

    updates = [{"key": k, "name": NAMES[k], "old": baseline.get(k, ""), "new": latest[k]}
               for k in ("nvidia", "amd", "msi")
               if latest[k] and latest[k] != baseline.get(k, "")]

    if updates:
        detail = "\n".join(f"• {u['name']}\n  旧 {u['old'] or '无'} → 新 {u['new']}"
                           for u in updates)
        tip = "更新完成后，请点击本消息卡片自动刷新云端基线。"
        if errs:
            tip = "部分来源抓取失败（%s）；点卡片可刷新基线。" % "、".join(errs)

        # 把"旧→新"详情编进链接，确认页会把它渲染成表格
        if ACK_URL:
            packed = "|".join("%s~%s~%s" % (u["key"], u["old"] or "无", u["new"])
                              for u in updates)
            link = "%s?token=%s&d=%s" % (ACK_URL, quote(ACK_SECRET, safe=""),
                                         quote(packed, safe=""))
        else:
            link = ""
        send_wechat(detail, tip, link,
                    first="🚨 发现 %d 项驱动更新" % len(updates))
    else:
        print("无变化，不推送")

    save(baseline)


if __name__ == "__main__":
    main()
