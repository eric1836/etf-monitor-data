# -*- coding: utf-8 -*-
"""
daily_update.py — A股ETF监控数据每日云端更新（GitHub Actions 定时运行）
更新内容：
  模块一：19 只 ETF 每日场内流通份额 + 单位净值（近两个月窗口，重取可校正最新日初步值）
  模块二：两融余额/占比、融资买入额/融券卖出额/两融交易额占A股成交额比重
特性：节假日自动跳过（无新交易日不提交）、失败自动重试一次、指标表头与数值范围双重校验
密钥：从环境变量 IFIND_TOKEN 写入 mcp_config.json（GitHub Secrets 注入）
"""
import json, os, re, subprocess, sys, time, datetime as dt

BASE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE, "data")

ETFS = ["510300", "510310", "510330", "159919", "510050", "510500", "510180", "159915",
        "510100", "159922", "512500", "512100", "560010", "159845", "159629",
        "588080", "588050", "159952", "159977"]

ETFS_META = [
    {"code": "510300", "name": "沪深300ETF", "pool": "核心"},
    {"code": "510310", "name": "沪深300ETF易", "pool": "核心"},
    {"code": "510330", "name": "沪深300ETF华夏", "pool": "核心"},
    {"code": "159919", "name": "沪深300ETF嘉", "pool": "核心"},
    {"code": "510050", "name": "上证50ETF", "pool": "核心"},
    {"code": "510500", "name": "中证500ETF", "pool": "核心"},
    {"code": "510180", "name": "上证180ETF", "pool": "扩展"},
    {"code": "159915", "name": "创业板ETF", "pool": "扩展"},
    {"code": "510100", "name": "上证50ETF易方达", "pool": "新增"},
    {"code": "159922", "name": "中证500ETF嘉实", "pool": "新增"},
    {"code": "512500", "name": "中证500ETF华夏", "pool": "新增"},
    {"code": "512100", "name": "中证1000ETF南方", "pool": "新增"},
    {"code": "560010", "name": "广发中证1000ETF", "pool": "新增"},
    {"code": "159845", "name": "中证1000ETF华夏", "pool": "新增"},
    {"code": "159629", "name": "中证1000ETF富国", "pool": "新增"},
    {"code": "588080", "name": "科创50ETF易方达", "pool": "新增"},
    {"code": "588050", "name": "科创50ETF工银", "pool": "新增"},
    {"code": "159952", "name": "创业板ETF广发", "pool": "新增"},
    {"code": "159977", "name": "创业板ETF天弘", "pool": "新增"},
]

# EDB 指标：（键, 查询名, 表头关键词, 数值下限, 数值上限）
EDB_QUERIES = [
    ("balance", "沪深两市融资融券余额", "余额", 500, 1e9),
    ("ratio", "融资融券业务两融余额占A股流通市值比重", "比重", 0, 100),
    ("margin_buy", "沪深两市融资买入额", "融资买入额", 100, 1e9),
    ("margin_sell", "沪深两市融券卖出额", "融券卖出额", 0, 1e9),
    ("turnover_ratio", "两融交易额占A股成交额比例", "比重", 0, 100),
]

ROW_RE = re.compile(r"\|(\d{4}-\d{2}-\d{2})\|([0-9.]+)")


def ensure_token():
    token = os.environ.get("IFIND_TOKEN", "")
    if token:
        with open(os.path.join(BASE, "mcp_config.json"), "w", encoding="utf-8") as f:
            json.dump({"auth_token": token}, f)
    elif not os.path.exists(os.path.join(BASE, "mcp_config.json")):
        print("缺少 IFIND_TOKEN 且无 mcp_config.json", flush=True)
        sys.exit(1)


def call_ifind(server, tool, query, retries=4):
    js = ("const { call } = require('./call-node.js');"
          "call('%s','%s',{query:%s}).then(r=>console.log(JSON.stringify(r)))"
          ".catch(e=>console.error('ERR:'+e.message))"
          % (server, tool, json.dumps(query, ensure_ascii=False)))
    backoff = [5, 15, 30, 60]
    for attempt in range(retries):
        p = subprocess.run(["node", "-e", js], capture_output=True, text=True,
                           encoding="utf-8", cwd=BASE, timeout=180)
        out = p.stdout + p.stderr
        ok = ("answer" in out and "抱歉" not in out and "未返回有效结果" not in out
              and "initialize" not in out)
        if ok:
            return out
        print("  retry {} ({}): {}".format(attempt + 1, tool, out[-100:]), flush=True)
        if attempt < retries - 1:
            time.sleep(backoff[attempt])
    return ""


def answer_of(raw):
    try:
        outer = json.loads(raw)
        text = outer["data"]["result"]["content"][0]["text"]
        return json.loads(text)["data"].get("answer", "")
    except Exception:
        return ""


def parse_rows(txt, expect, lo, hi):
    txt = (txt or "").replace("\\n", "\n")
    if expect not in txt[:300]:
        return {}
    return {d: float(v) for d, v in ROW_RE.findall(txt) if lo <= float(v) <= hi}


def month_windows(n=2):
    """最近 n 个自然月窗口，结束日=今天"""
    today = dt.date.today()
    wins = []
    y, m = today.year, today.month
    for _ in range(n):
        first = dt.date(y, m, 1)
        nxt = dt.date(y + (m == 12), (m % 12) + 1, 1)
        wins.append((first.isoformat(), min((nxt - dt.timedelta(days=1)).isoformat(), today.isoformat())))
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(wins))


def fetch_lsjz_nav(code, d1, d2):
    import urllib.request
    out, page = {}, 1
    while page <= 20:
        url = ("https://api.fund.eastmoney.com/f10/lsjz?fundCode={}&pageIndex={}&pageSize=20"
               "&startDate={}&endDate={}").format(code, page, d1, d2)
        req = urllib.request.Request(url, headers={
            "User-Agent": "Mozilla/5.0",
            "Referer": "http://fundf10.eastmoney.com/jjjz_{}.html".format(code)})
        try:
            data = json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))
        except Exception:
            break
        lst = (data.get("Data") or {}).get("LSJZList") or []
        if not lst:
            break
        for it in lst:
            if it.get("DWJZ"):
                out[it["FSRQ"]] = float(it["DWJZ"])
        if min(it["FSRQ"] for it in lst) <= d1:
            break
        page += 1
        time.sleep(0.3)
    return out


def update_module1(etf, wins):
    """ETF 份额+净值：合并近两月窗口到既有数据，重算 flows。返回新增交易日数。"""
    calendar = set(fetch_lsjz_nav("510300", wins[0][0], wins[-1][1]).keys())
    print("交易日历: {} 天（{} ~ {}）".format(len(calendar), wins[0][0], wins[-1][1]), flush=True)
    merged = {}
    for drow in etf["daily"]:
        for c, f in drow["flows"].items():
            merged.setdefault(drow["date"], {})[c] = {"shares": f.get("shares"), "nav": f.get("nav")}
    old_max = max(merged.keys()) if merged else ""
    fetched = {"shares": {}, "navs": {}}
    for w1, w2 in wins:
        for c in ETFS:
            for kind, tool, expect in (("shares", "get_fund_ownership", "场内流通份额"),
                                       ("navs", "get_fund_market_performance", "单位净值")):
                txt = answer_of(call_ifind("fund", tool, "{}在{}到{}每个交易日的{}"
                                           .format(c, w1, w2, expect)))
                got = parse_rows(txt.replace("\\n", "\n"), expect, 0, 1e9)
                for (code, d), v in got.items():
                    if code == c:
                        fetched[kind][(c, d)] = v
                time.sleep(0.5)
    total_fetched = sum(len(v) for v in fetched.values())
    added = 0
    for (c, d), v in fetched["shares"].items():
        if d not in calendar:
            continue  # 剔除自然日行
        slot = merged.setdefault(d, {}).setdefault(c, {})
        if v is not None:
            if slot.get("shares") != v:
                added = added + (1 if d > old_max else 0)
            slot["shares"] = v
    for (c, d), v in fetched["navs"].items():
        if d in calendar and c in merged.get(d, {}):
            merged[d][c]["nav"] = v
    # 净值缺口兜底
    for c in ETFS:
        missing = [d for d in sorted(merged) if c in merged.get(d, {})
                   and merged[d][c].get("shares") is not None and merged[d][c].get("nav") is None]
        if missing:
            full = fetch_lsjz_nav(c, min(missing), max(missing))
            for d in missing:
                if d in full:
                    merged[d][c]["nav"] = full[d]
            time.sleep(0.3)
    dates = sorted(merged.keys())
    daily, prev = [], {}
    for d in dates:
        flows = {}
        for c in ETFS:
            s = merged.get(d, {}).get(c) or {}
            sh, nav = s.get("shares"), s.get("nav")
            if sh is None and nav is None:
                continue
            rec = {"shares": sh, "nav": nav}
            if sh is not None:
                if c in prev:
                    rec["shares_chg"] = round(sh - prev[c], 4)
                    rec["net_amt"] = round(rec["shares_chg"] * nav, 2) if nav is not None else None
                prev[c] = sh
            flows[c] = rec
        daily.append({"date": d, "flows": flows})
    etf["daily"] = daily
    etf["etfs"] = ETFS_META
    etf["_fetched_rows"] = total_fetched
    etf["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    new_days = sum(1 for d in dates if d > old_max)
    print("模块一: 交易日 {} 天（{} ~ {}）  新增 {} 天".format(
        len(daily), dates[0], dates[-1], new_days), flush=True)
    return new_days


def update_module2(margin, wins):
    """两融五项指标：合并近两月窗口。返回新增交易日数。"""
    merged = {k: dict(margin.get(k, {})) for k, _, _, _, _ in EDB_QUERIES}
    old_max = max((max(s.keys()) for s in merged.values() if s), default="")
    for w1, w2 in wins:
        d1, d2 = w1.replace("-", ""), w2.replace("-", "")
        for key, name, expect, lo, hi in EDB_QUERIES:
            txt = answer_of(call_ifind("edb", "get_edb_data",
                                       "{}（{}-{}）".format(name, d1, d2)))
            got = parse_rows(txt, expect, lo, hi)
            merged[key].update(got)
            print("  {} {}~{} {}条".format(key, w1[:7], w2[:7], len(got)), flush=True)
            time.sleep(0.5)
    rows2 = sum(len(v) for v in merged.values())
    for key, _, _, _, _ in EDB_QUERIES:
        margin[key] = merged[key]
    margin["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    new_max = max((max(s.keys()) for s in merged.values() if s), default="")
    new_days = 1 if new_max > old_max else 0
    print("模块二: 新增 {} 天（max {}） 取数 {} 行".format(new_days, new_max, rows2), flush=True)
    margin["_fetched_rows"] = rows2
    return new_days


def write_outputs(etf, margin):
    with open(os.path.join(DATA_DIR, "etf_flow_data.json"), "w", encoding="utf-8") as f:
        json.dump(etf, f, ensure_ascii=False, indent=1)
    with open(os.path.join(DATA_DIR, "margin_data.json"), "w", encoding="utf-8") as f:
        json.dump(margin, f, ensure_ascii=False, indent=1)
    with open(os.path.join(DATA_DIR, "etf_flow_data.js"), "w", encoding="utf-8") as f:
        f.write("window.REAL_DATA = " + json.dumps(etf, ensure_ascii=False) + ";")
    with open(os.path.join(DATA_DIR, "margin_data.js"), "w", encoding="utf-8") as f:
        f.write("window.MARGIN_DATA = " + json.dumps(margin, ensure_ascii=False) + ";")
    print("数据文件已写出", flush=True)


def main():
    ensure_token()
    wins = month_windows(2)
    etf_path = os.path.join(DATA_DIR, "etf_flow_data.json")
    margin_path = os.path.join(DATA_DIR, "margin_data.json")
    etf = json.load(open(etf_path, encoding="utf-8"))
    margin = json.load(open(margin_path, encoding="utf-8"))
    n1 = update_module1(etf, wins)
    n2 = update_module2(margin, wins)
    total_rows = etf.get("_fetched_rows", 0) + margin.get("_fetched_rows", 0)
    etf.pop("_fetched_rows", None)
    margin.pop("_fetched_rows", None)
    if n1 == 0 and n2 == 0:
        if total_rows == 0:
            print("FETCH_FAILED: 取数全部失败（网络/密钥/接口异常），显式报错以便排查", flush=True)
            sys.exit(1)
        print("NO_UPDATE: 无新增交易日（节假日），跳过提交", flush=True)
        return
    write_outputs(etf, margin)


if __name__ == "__main__":
    main()
