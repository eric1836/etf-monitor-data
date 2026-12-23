# -*- coding: utf-8 -*-
"""
daily_update.py — A股ETF监控数据手动更新脚本（本地/云端均可运行）
数据通道（以 iFinD 为准）：
  模块一：iFinD fund 接口每日场内流通份额 + 单位净值
  模块二：iFinD EDB 两融五项指标
特性：节假日自动跳过、全失败显式报错、重试退避、跨缺口不误算份额变动
用法：python daily_update.py   （密钥从环境变量 IFIND_TOKEN 或 mcp_config.json 读取）
"""
import json, os, re, subprocess, sys, time, datetime as dt, urllib.request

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

EDB_QUERIES = [
    ("balance", "沪深两市融资融券余额", "余额", 500, 1e9),
    ("ratio", "融资融券业务两融余额占A股流通市值比重", "比重", 0, 100),
    ("margin_buy", "沪深两市融资买入额", "融资买入额", 100, 1e9),
    ("margin_sell", "沪深两市融券卖出额", "融券卖出额", 0, 1e9),
    ("turnover_ratio", "两融交易额占A股成交额比例", "比重", 0, 100),
]

# fund 接口行格式：|510300.SH|沪深300ETF华泰柏瑞|20261130|556.6369|（日期为8位或横杠格式）
ROW_RE_FUND = re.compile(r"\|(\d{6})\.(?:SH|SZ|OF)\|[^|]*\|(\d{4}-\d{2}-\d{2}|\d{8})\|([0-9.]+)")
# EDB 接口行格式：|2026-11-30|21940.9285|（日期为横杠格式）
ROW_RE_EDB = re.compile(r"\|(\d{4}-\d{2}-\d{2})\|([0-9.]+)")


def _norm_date(d):
    return d if "-" in d else "{}-{}-{}".format(d[:4], d[4:6], d[6:])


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


def parse_rows_fund(txt, expect, lo, hi):
    """fund 接口：|代码.SH|简称|日期|值| → {(code, iso_date): value}"""
    txt = (txt or "").replace("\\n", "\n")
    if expect not in txt[:300]:
        return {}
    out = {}
    for m in ROW_RE_FUND.finditer(txt):
        code, d, val = m.group(1), _norm_date(m.group(2)), float(m.group(3))
        if lo <= val <= hi:
            out[(code, d)] = val
    return out


def parse_rows_edb(txt, expect, lo, hi):
    """EDB 接口：|日期|值| → {iso_date: value}"""
    txt = (txt or "").replace("\\n", "\n")
    if expect not in txt[:300]:
        return {}
    return {d: float(v) for d, v in ROW_RE_EDB.findall(txt) if lo <= float(v) <= hi}


def http_get_json(url, retries=2, headers=None):
    h = {"User-Agent": "Mozilla/5.0"}
    if headers:
        h.update(headers)
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers=h)
            return json.loads(urllib.request.urlopen(req, timeout=30).read().decode("utf-8"))
        except Exception as e:
            print("  http retry {} {}: {}".format(attempt + 1, url[:60], e), flush=True)
            time.sleep(5)
    return None


def fetch_lsjz_nav(code, d1, d2):
    out, page = {}, 1
    while page <= 10:
        url = ("https://api.fund.eastmoney.com/f10/lsjz?fundCode={}&pageIndex={}&pageSize=20"
               "&startDate={}&endDate={}").format(code, page, d1, d2)
        data = http_get_json(url, headers={"Referer": "http://fundf10.eastmoney.com/jjjz_{}.html".format(code)})
        if not data:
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


def month_windows(n=2):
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


def update_module1(etf, wins):
    """模块一：iFinD fund 份额+净值。返回(新增交易日数, 修改slot数, 取数行数)"""
    span_start = (dt.date.today() - dt.timedelta(days=12)).isoformat()
    span_end = dt.date.today().isoformat()
    calendar = set(fetch_lsjz_nav("510300", span_start, span_end).keys())
    print("交易日历: {} 天（{} ~ {}）".format(len(calendar), span_start, span_end), flush=True)

    merged = {}
    for drow in etf["daily"]:
        for c, f in drow["flows"].items():
            merged.setdefault(drow["date"], {})[c] = {"shares": f.get("shares"), "nav": f.get("nav")}
    old_max = max(merged.keys()) if merged else ""
    changed = 0
    fetched_rows = 0

    for w1, w2 in wins:
        for c in ETFS:
            for kind, tool, expect in (("shares", "get_fund_ownership", "场内流通份额"),
                                       ("navs", "get_fund_market_performance", "单位净值")):
                txt = answer_of(call_ifind("fund", tool,
                                           "{}在{}到{}每个交易日的{}".format(c, w1, w2, expect)))
                got = parse_rows_fund(txt, expect, 0, 1e9)
                fetched_rows += len(got)
                for (code, d), v in got.items():
                    if code != c or d not in calendar:
                        continue
                    slot = merged.setdefault(d, {}).setdefault(c, {})
                    old = slot.get(kind if kind == "navs" else "shares")
                    key = "nav" if kind == "navs" else "shares"
                    if slot.get(key) != v:
                        changed += 1
                    slot[key] = v
                time.sleep(0.4)

    print("模块一取数: {} 行".format(fetched_rows), flush=True)

    # 重算 flows（跨缺口不算份额变动）
    dates = sorted(merged.keys())
    cal_idx = {d: i for i, d in enumerate(dates)}
    daily, last_seen = [], {}
    for d in dates:
        flows = {}
        for c in ETFS:
            s = merged.get(d, {}).get(c) or {}
            sh, nav = s.get("shares"), s.get("nav")
            if sh is None and nav is None:
                continue
            rec = {"shares": sh, "nav": nav}
            if sh is not None:
                pd = last_seen.get(c)
                if pd is not None and cal_idx[d] - cal_idx[pd] == 1:
                    rec["shares_chg"] = round(sh - merged[pd][c]["shares"], 4)
                    rec["net_amt"] = round(rec["shares_chg"] * nav, 2) if nav is not None else None
                last_seen[c] = d
            flows[c] = rec
        daily.append({"date": d, "flows": flows})
    etf["daily"] = daily
    etf["etfs"] = ETFS_META
    etf["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    new_days = sum(1 for d in dates if d > old_max)
    print("模块一: 交易日 {} 天（{} ~ {}）  新增 {} 天  修改 {} slot".format(
        len(daily), dates[0], dates[-1], new_days, changed), flush=True)
    return new_days, changed, fetched_rows


def update_module2(margin, wins):
    """东财数据中心单一数据源重建（沪深北两融汇总，股票口径），不依赖 iFinD"""
    old_max = max((max(s.keys()) for s in
                   (margin.get(k, {}) for k in ("balance", "ratio", "margin_buy", "margin_sell"))
                   if s), default="")
    rows = fetch_margin_rows_em()
    turnover = fetch_market_turnover_em()
    data = {k: {} for k in ("balance", "ratio", "margin_buy", "margin_sell", "turnover_ratio")}
    for d in sorted(rows):
        r = rows[d]
        bal = r["RZRQYE"] / 1e8
        data["balance"][d] = round(bal, 4)
        data["ratio"][d] = round(bal * 1e8 / r["LTSZ"] * 100, 4)
        data["margin_buy"][d] = round(r["RZMRE"] / 1e8, 4)
        data["margin_sell"][d] = round(r["RQMCL"] / 1e8, 4)
        amt = turnover.get(d)
        if amt:
            data["turnover_ratio"][d] = round((r["RZMRE"] + r["RQMCL"]) / amt * 100, 4)
    rows2 = sum(len(v) for v in data.values())
    for k in data:
        margin[k] = data[k]
    margin["updated_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    margin["caliber"] = "东方财富数据中心（沪深北两融汇总，股票口径；占比=两融余额/流通市值，交易占比=(买入+卖出)/两市成交额）"
    new_max = max(margin["balance"].keys()) if margin["balance"] else ""
    new_days = 1 if new_max > old_max else 0
    print("模块二(东财): {} 天（max {}） 取数 {} 行".format(len(rows), new_max, rows2), flush=True)
    margin["_fetched_rows"] = rows2
    return new_days


def fetch_margin_rows_em():
    out, page = {}, 1
    while True:
        url = ("https://datacenter-web.eastmoney.com/api/data/v1/get"
               "?reportName=RPTA_RZRQ_LSHJ&columns=ALL&sortColumns=dim_date&sortTypes=-1"
               "&pageSize=200&pageNumber={}".format(page))
        rows = (http_get_json(url).get("result") or {}).get("data") or []
        if not rows:
            break
        for r in rows:
            d = r["DIM_DATE"][:10]
            if d >= "2026-01-01":
                out[d] = r
        if rows[-1]["DIM_DATE"][:10] < "2026-01-01" or page > 10:
            break
        page += 1
    return out


def fetch_market_turnover_em():
    out = {}
    for secid in ("1.000001", "0.399106"):
        url = ("https://23.push2his.eastmoney.com/api/qt/stock/kline/get?secid={}"
               "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f57&klt=101&fqt=0&beg=20251201&end=20500101"
               "&lmt=300").format(secid)
        for row in (http_get_json(url).get("data") or {}).get("klines", []):
            parts = row.split(",")
            out[parts[0]] = out.get(parts[0], 0) + float(parts[1])
        time.sleep(0.3)
    return out


def write_etf_outputs(etf):
    with open(os.path.join(DATA_DIR, "etf_flow_data.json"), "w", encoding="utf-8") as f:
        json.dump(etf, f, ensure_ascii=False, indent=1)
    with open(os.path.join(DATA_DIR, "etf_flow_data.js"), "w", encoding="utf-8") as f:
        f.write("window.REAL_DATA = " + json.dumps(etf, ensure_ascii=False) + ";")
    print("模块一数据文件已写出", flush=True)


def write_margin_outputs(margin):
    margin.pop("_fetched_rows", None)
    with open(os.path.join(DATA_DIR, "margin_data.json"), "w", encoding="utf-8") as f:
        json.dump(margin, f, ensure_ascii=False, indent=1)
    with open(os.path.join(DATA_DIR, "margin_data.js"), "w", encoding="utf-8") as f:
        f.write("window.MARGIN_DATA = " + json.dumps(margin, ensure_ascii=False) + ";")


M3_WINDOW = 500  # 模块三统计窗口（交易日）


def http_get_json_curl(url):
    """push2his 等 TLS 指纹敏感接口：经 curl 子进程获取"""
    p = subprocess.run(["curl", "-s", "-m", "30", "-H", "User-Agent: Mozilla/5.0",
                        "-H", "Referer: https://quote.eastmoney.com/", url],
                       capture_output=True, text=True, timeout=60)
    return json.loads(p.stdout)


def fetch_cyb_index_close():
    """创业板指(399006) 日线收盘价：{iso_date: close}"""
    url = ("https://23.push2his.eastmoney.com/api/qt/stock/kline/get?secid=0.399006"
           "&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f53&klt=101&fqt=0&beg=20240101&end=20500101")
    data = http_get_json(url)
    data = http_get_json_curl(url)
    out = {}
    for row in (data.get("data") or {}).get("klines", []):
        parts = row.split(",")
        if len(parts) >= 2:
            out[parts[0]] = float(parts[1])
    return out


def fetch_512890_nav_hist():
    """512890 全历史复权净值（分红再投资还原）：{iso_date: adj_nav}（单请求全量）
    由天天基金日增长率链式还原；除息/拆分日增长率已还原，历史断点自动消除"""
    url = "https://fund.eastmoney.com/pingzhongdata/512890.js"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0",
                                               "Referer": "https://fund.eastmoney.com/512890.html"})
    text = urllib.request.urlopen(req, timeout=30).read().decode("utf-8", errors="replace")
    m = re.search(r"Data_netWorthTrend\s*=\s*(\[.*?\]);", text)
    items = sorted(json.loads(m.group(1)), key=lambda x: x["x"])
    out, adj, prev_y = {}, None, None
    for it in items:
        d = dt.datetime.fromtimestamp(it["x"] / 1000,
                                      tz=dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        y = it.get("y")
        if not y:
            continue
        er = it.get("equityReturn")
        if adj is None:
            adj = float(y)
        elif er is not None and er != "":
            adj *= (1 + float(er) / 100.0)
        elif prev_y:
            adj *= float(y) / prev_y
        out[d] = round(adj, 6)
        prev_y = float(y)
    return out


def fetch_danjuan_valuation():
    """蛋卷基金指数估值（官方日频，滞后一交易日）"""
    d = http_get_json("https://danjuanfunds.com/djapi/index_eva/dj",
                      headers={"Referer": "https://danjuanfunds.com/"})
    if not d:
        return None
    want = {"SZ399006": "cyb", "CSIH30269": "hlv"}
    out = {}
    for it in (d.get("data") or {}).get("items") or []:
        key = want.get(it.get("index_code"))
        if not key:
            continue
        ts = dt.datetime.fromtimestamp(it["ts"] / 1000,
                                       tz=dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        out[key] = {"pe": it.get("pe"), "pe_pct": it.get("pe_percentile"),
                    "pb": it.get("pb"), "pb_pct": it.get("pb_percentile"),
                    "dv": it.get("yeild"), "roe": it.get("roe")}
        out["as_of"] = ts
    return out if "cyb" in out and "hlv" in out else None


def update_module3():
    """模块三：比价 = 创业板指收盘 ÷ 512890 复权净值，500 日窗口统计。返回新增天数"""
    m3_path = os.path.join(DATA_DIR, "module3_data.json")
    try:
        m3 = json.load(open(m3_path, encoding="utf-8"))
    except Exception:
        m3 = {}
    hist = dict(m3.get("ratio_hist", []))
    idx = fetch_cyb_index_close()
    navs = fetch_512890_nav_hist()
    added = 0
    for d, close in idx.items():
        if d in navs and d not in hist:
            hist[d] = round(close / navs[d], 2)
            added += 1
    hist = dict(sorted(hist.items()))
    dates = sorted(hist.keys())
    win = [hist[d] for d in dates[-M3_WINDOW:]]
    n = len(win)
    mean = sum(win) / n
    std = (sum((v - mean) ** 2 for v in win) / n) ** 0.5
    cur = win[-1]
    pct = round(sum(1 for v in win if v <= cur) / n * 100, 1)
    z = round((cur - mean) / std, 2)
    monthly = {}
    for d, v in hist.items():
        monthly[d[:7]] = (d, v)
    monthly_list = [[int(k[:4]), int(k[5:7]), monthly[k][1]] for k in sorted(monthly)]
    daily = [[d[5:], hist[d]] for d in dates[-120:]]
    out = {
        "ratio_hist": [[d, hist[d]] for d in dates],
        "monthly": monthly_list,
        "daily": daily,
        "mean": round(mean, 1), "s1": round(mean - std, 1), "s2": round(mean + std, 1),
        "cur": cur, "percentile": pct, "z": z,
        "changes": {
            "d120": round((cur / hist[dates[-121]] - 1) * 100, 1) if len(dates) > 120 else None,
            "d60": round((cur / hist[dates[-61]] - 1) * 100, 1) if len(dates) > 60 else None,
            "d240": round((cur / hist[dates[-241]] - 1) * 100, 1) if len(dates) > 240 else None,
        },
        "valuation": fetch_danjuan_valuation() or m3.get("valuation"),
        "updated_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    with open(m3_path, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False)
    with open(os.path.join(DATA_DIR, "module3_data.js"), "w", encoding="utf-8") as f:
        f.write("window.M3_DATA = " + json.dumps(out, ensure_ascii=False) + ";")
    print("模块三: 比价历史 {} 天  新增 {} 天  当前 {}（分位 {}%，z={}）".format(
        len(dates), added, cur, pct, z), flush=True)
    return added


def main():
    ensure_token()
    run_all = "--all" in sys.argv  # 默认仅更新模块一；--all=全部；--m3=模块一+三
    run_m3 = "--m3" in sys.argv or run_all
    wins = month_windows(2)
    etf = json.load(open(os.path.join(DATA_DIR, "etf_flow_data.json"), encoding="utf-8"))
    n1, changed, rows1 = update_module1(etf, wins)
    n2, m3n, rows2 = 0, 0, 0
    if run_m3:
        m3n = update_module3()
    if run_all:
        margin = json.load(open(os.path.join(DATA_DIR, "margin_data.json"), encoding="utf-8"))
        n2 = update_module2(margin, wins)
        rows2 = margin.get("_fetched_rows", 0)
        write_margin_outputs(margin)
    total_rows = rows1 + rows2
    if n1 == 0 and changed == 0 and n2 == 0 and m3n == 0:
        if total_rows == 0:
            print("FETCH_FAILED: 取数全部失败（网络/密钥/接口异常）", flush=True)
            sys.exit(1)
        print("NO_UPDATE: 无新增交易日（节假日），跳过提交", flush=True)
        return
    write_etf_outputs(etf)


if __name__ == "__main__":
    main()
