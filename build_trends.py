"""Trend page data: 20-trading-day rolling median spread per issuer,
split into short (3M to 1Y buckets, <=1.5Y) / long (2Y and up), grouped by industry.
English only (user rule).
"""
import json
import os

import pandas as pd

DATA = os.path.dirname(os.path.abspath(__file__))
WIN = 20
DAYS = 250


def roll20(vals):
    s = pd.Series(vals, dtype="float64")
    return s.rolling(WIN, min_periods=WIN).median()


def main():
    with open(os.path.join(DATA, "issuers.json")) as f:
        iss = json.load(f)

    table = {r["issuer"]: r for r in iss["latest_table"]}
    out = {}  # issuer -> {industry, rating, dates, short[], long[]}
    for name, t in iss.get("series_term", {}).items():
        if name not in table:
            continue
        df = pd.DataFrame({"short": t["short"], "long": t["long"]})
        sm_s = roll20(df["short"]).dropna()
        sm_l = roll20(df["long"]).dropna()
        dates = pd.Series(t["dates"])
        # keep issuer if either leg has >=30 days (no overlap required)
        idx_s = sm_s.index[-DAYS:] if len(sm_s) >= 30 else []
        idx_l = sm_l.index[-DAYS:] if len(sm_l) >= 30 else []
        if len(idx_s) == 0 and len(idx_l) == 0:
            continue
        out[name] = {
            "industry": table[name]["industry"],
            "rating": table[name]["rating"],
            "dates": dates.iloc[sorted(set(idx_s) | set(idx_l))].tolist(),
            "short": [round(float(v), 1) for v in sm_s.loc[idx_s]],
            "short_dates": dates.iloc[idx_s].tolist(),
            "long": [round(float(v), 1) for v in sm_l.loc[idx_l]],
            "long_dates": dates.iloc[idx_l].tolist(),
        }

    all_dates = sorted({d for v in out.values() for d in v["dates"]})
    dates = all_dates[-DAYS:]

    payload = {"dates": dates, "window": WIN, "cutoff": "1Y", "series": {}}
    for name, v in out.items():
        ms = dict(zip(v["short_dates"], v["short"]))
        ml = dict(zip(v["long_dates"], v["long"]))
        payload["series"][name] = {
            "industry": v["industry"],
            "rating": v["rating"],
            "short": [ms.get(d) for d in dates],
            "long": [ml.get(d) for d in dates],
        }

    with open(os.path.join(DATA, "github_pages", "trends_data.js"), "w") as f:
        f.write("window.TRENDS = ")
        json.dump(payload, f, ensure_ascii=False)
        f.write(";")
    n_ind = len({v["industry"] for v in payload["series"].values()})
    print(f"issuers: {len(payload['series'])} | industries: {n_ind} | days: {len(dates)}")
    build_market()
    build_page()


def build_market():
    """Market-wide series from FreeSIS statistics (freesis/data/*.parquet).

    Separate source from the trade-based issuer medians above: final
    quoted yields for the spread, exchange-reported aggregates for the
    trading value. Missing parquet files skip the section silently so
    the nightly build never breaks on an absent FreeSIS fetch.
    """
    fdir = os.path.join(DATA, "freesis", "data")
    market = {}
    try:
        y = pd.read_parquet(os.path.join(fdir, "final_yields.parquet"))
        y["pm"] = pd.to_numeric(y["pm"], errors="coerce")
        piv = y.pivot_table(index="date", columns="instrument",
                            values="pm", aggfunc="first")
        ktb, aa, bbb = ("국고채권(3년)", "회사채(무보증3년)AA-",
                        "회사채(무보증3년)BBB-")
        if {ktb, aa, bbb} <= set(piv.columns):
            dates = [d for d in piv.index if pd.notna(piv[ktb][d])]
            market["spread"] = {
                "dates": dates,
                "aa_bp": [round(float((piv[aa][d] - piv[ktb][d]) * 100), 1)
                          for d in dates],
                "bbb_bp": [round(float((piv[bbb][d] - piv[ktb][d]) * 100), 1)
                           for d in dates],
            }
    except Exception as err:
        print(f"market yields skipped: {err}")
    try:
        t = pd.read_parquet(os.path.join(fdir, "trade_status.parquet"))
        v = t[(t["market"] == "otc") & (t["metric"] == "value")]
        v = v.sort_values("date")
        corp = (v["corporate"] / 100).round(0)  # million KRW -> eok KRW
        ma20 = corp.rolling(20, min_periods=20).mean().round(0)
        market["trade"] = {
            "dates": v["date"].tolist(),
            "corp_eok": [int(x) for x in corp],
            "corp_ma20_eok": [None if pd.isna(x) else int(x) for x in ma20],
        }
    except Exception as err:
        print(f"market trade skipped: {err}")
    if not market:
        print("market: no FreeSIS data, section omitted")
        return
    last = max(s["dates"][-1] for s in market.values() if s.get("dates"))
    market["asof"] = last
    with open(os.path.join(DATA, "github_pages", "market_data.js"), "w") as f:
        f.write("window.MARKET = ")
        json.dump(market, f, ensure_ascii=False)
        f.write(";")
    print(f"market: sections {sorted(market)} | asof {last}")


HTML = """<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>발행자 스프레드 추이 — 회사채 신용 스프레드 모니터</title>
<script src="https://cdn.plot.ly/plotly-basic-2.35.2.min.js"></script>
<style>
  body { font-family: -apple-system, "Apple SD Gothic Neo", sans-serif; margin: 0;
         background: #f5f6f8; color: #222; }
  .wrap { max-width: 960px; margin: 0 auto; padding: 16px; }
  h1 { font-size: 22px; margin: 8px 0 4px; }
  .sub { color: #666; font-size: 13px; margin-bottom: 6px; }
  .back { font-size: 13px; margin-bottom: 16px; display: inline-block; }
  .card { background: #fff; border-radius: 12px; padding: 16px; margin-bottom: 16px;
          box-shadow: 0 1px 3px rgba(0,0,0,.08); }
  .card h2 { font-size: 16px; margin: 0 0 4px; }
  .card .meta { color: #888; font-size: 12px; margin-bottom: 8px; }
  .trow { display: flex; gap: 12px; }
  .tcol { flex: 1; min-width: 0; }
  .tcol h3 { font-size: 13px; margin: 0 0 4px; color: #555; }
  .chart { width: 100%; height: 260px; }
  @media (max-width: 700px) { .trow { flex-direction: column; } }
  .note { color: #888; font-size: 12px; margin-top: 16px; line-height: 1.6; }
</style>
</head>
<body>
<div class="wrap">
<!--NAV-->
  <div style="display:flex;justify-content:space-between;align-items:center">
    <h1 data-i18n="title">발행자 스프레드 추이</h1>
    <button id="langBtn" style="padding:6px 12px;border:1px solid #ccc;border-radius:6px;background:#fff;cursor:pointer;font-size:13px">EN</button>
  </div>
  <div class="sub" id="metaLine"></div>
  <div id="marketSection"></div>
  <div id="sections"></div>
  <div class="note" data-i18n="note">20거래일 이동중앙값 기준이라 단기 노이즈가 제거됨.
  단기 = 3M, 6M, 1Y 구간 (잔존 1.5년 이하), 장기 = 2Y 이상 구간. 같은 회사의 단기 스프레드가 치솟으면
  유동성 경색 신호일 수 있음. 스프레드 = 자사 수익률 − 잔존기간 매칭 국고채 수익률.</div>
</div>
<script src="../trends_data.js"></script>
<script src="../market_data.js"></script>
<script>
(function(){
  const T = window.TRENDS;
  const M = window.MARKET || null;
  const META = /*META_JSON*/;
  const I18N = {
    ko: {
      title: "발행자 스프레드 추이",
      back: "← 오늘자 스프레드 모니터",
      note: "20거래일 이동중앙값 기준이라 단기 노이즈가 제거됨.\\n  단기 = 3M, 6M, 1Y 구간 (잔존 1.5년 이하), 장기 = 2Y 이상 구간. 같은 회사의 단기 스프레드가 치솟으면\\n  유동성 경색 신호일 수 있음. 스프레드 = 자사 수익률 − 잔존기간 매칭 국고채 수익률.",
      short: "단기 (≤1.5년)", long: "장기 (>1.5년)", median: "중간값",
      mkt_spread: "시장 전체, 회사채 스프레드 (최종호가 기준)",
      mkt_spread_meta: "회사채 무보증 3년 등급별 수익률에서 국고채 3년 수익률을 뺀 값. 체결 기반 발행자 스프레드와는 산출 방식이 다름.",
      mkt_trade: "시장 전체, 회사채 거래대금 (장외)",
      mkt_trade_meta: "장외 회사채 거래대금 일별 합계와 20거래일 이동평균.",
      mkt_source: d => `출처: 금융투자협회 FreeSIS, 기준일 ${d}`,
      ma20: "20일 이동평균", eok: "억원",
      count: n => `${n}개 발행자 · 20일 이동중앙값`,
      meta: (days, first, last) => `최근 ${days}거래일 (${first} ~ ${last}) · 20거래일 이동중앙값 · 유동성 상위 발행자`,
      nav_logo: "회사채 신용 스프레드 모니터", nav_menu: "메뉴 ▾", nav_monitor: "모니터", nav_trends: "산업별 전체 추이", nav_concepts: "신용평가 개념 가이드",
      nav_structure: "차환 리스크·등급 내 분산", nav_divergence: "신용-주식 괴리", nav_insurance: "보험사 투자자 흐름", nav_curve_method: "대표 커브 산출 방법",
      nav_monthly: "사건별 시장 반응", nav_intraday: "장중 체결 흐름",
      lang_btn: "EN",
    },
    en: {
      title: "Issuer Spread Trends",
      back: "← Today's Spread Monitor",
      note: "20-trading-day rolling medians filter out short-term noise.\\n  Short = 3M, 6M and 1Y buckets (up to 1.5 years remaining), Long = 2Y and longer. A spike in a company's short-term spread\\n  may signal liquidity stress. Spread = own yield − tenor-matched KTB yield.",
      short: "Short (≤1.5Y)", long: "Long (>1.5Y)", median: "Median",
      mkt_spread: "Market-wide, corporate bond spread (final quoted yields)",
      mkt_spread_meta: "Unguaranteed 3Y corporate yields by rating minus the 3Y KTB yield. Quoted benchmark yields, computed differently from the trade-based issuer spreads below.",
      mkt_trade: "Market-wide, corporate bond trading value (OTC)",
      mkt_trade_meta: "Daily OTC corporate bond trading value with a 20-trading-day moving average.",
      mkt_source: d => `Source: KOFIA FreeSIS, as of ${d}`,
      ma20: "20d moving avg", eok: "KRW 100M",
      count: n => `${n} issuers · 20d rolling median`,
      meta: (days, first, last) => `Last ${days} trading days (${first} ~ ${last}) · 20-trading-day rolling median · most liquid issuers`,
      nav_logo: "Corporate Bond Credit Monitor", nav_menu: "Menu ▾", nav_monitor: "Monitor", nav_trends: "All trends by industry", nav_concepts: "Credit concepts guide",
      nav_structure: "Refinancing & dispersion", nav_divergence: "Credit-equity divergence", nav_insurance: "Insurer flows", nav_curve_method: "How the benchmark curves are built",
      nav_monthly: "Market moves by event", nav_intraday: "Intraday trade flow",
      lang_btn: "한",
    }
  };
  const IND_EN = {
    "은행": "Banks", "카드": "Cards", "캐피탈": "Finance Cos", "금융지주": "Holdings",
    "증권": "Securities", "보험": "Insurance", "정책금융": "Policy Banks",
    "공기업": "Public Corps", "국채/통안": "Govt/MSB", "SPC": "SPCs", "일반기업": "Corporates",
    "지방채": "Local Govt Bonds", "특수채": "Special Bonds"
  };
  let LANG = localStorage.getItem('bond-lang') || 'ko';
  const t = k => I18N[LANG][k];
  const indName = ind => LANG === 'en' ? (IND_EN[ind] || ind) : ind;
  const fmtD = d => d.slice(0, 4) + '-' + d.slice(4, 6) + '-' + d.slice(6);
  const dates = T.dates.map(fmtD);
  const groups = {};
  Object.entries(T.series).forEach(([name, s]) => {
    (groups[s.industry] = groups[s.industry] || []).push([name, s]);
  });
  const order = Object.keys(groups).sort((a, b) => groups[b].length - groups[a].length);
  function renderMarket(){
    const host = document.getElementById('marketSection');
    if (!M) { host.innerHTML = ''; return; }
    let html = '';
    if (M.spread) html += `<div class="card"><h2>${t('mkt_spread')}</h2>` +
      `<div class="meta">${t('mkt_spread_meta')}</div><div class="chart" id="mktSpread" style="height:280px"></div></div>`;
    if (M.trade) html += `<div class="card"><h2>${t('mkt_trade')}</h2>` +
      `<div class="meta">${t('mkt_trade_meta')}</div><div class="chart" id="mktTrade" style="height:280px"></div></div>`;
    if (html) html += `<div class="meta" style="margin:-6px 0 14px">${t('mkt_source')(fmtD(M.asof))}</div>`;
    host.innerHTML = html;
    if (M.spread) {
      const sd = M.spread.dates.map(fmtD);
      Plotly.newPlot('mktSpread', [
        { x: sd, y: M.spread.aa_bp, mode: 'lines', name: 'AA-',
          line: { width: 2, color: '#c93a3e' },
          hovertemplate: '%{y:.1f}bp<extra>AA-</extra>' },
        { x: sd, y: M.spread.bbb_bp, mode: 'lines', name: 'BBB-', yaxis: 'y2',
          line: { width: 1.5, color: '#888', dash: 'dot' },
          hovertemplate: '%{y:.1f}bp<extra>BBB-</extra>' }
      ], { margin: { t: 10, r: 45, b: 40, l: 45 },
           yaxis: { title: 'AA- (bp)' },
           yaxis2: { title: 'BBB- (bp)', overlaying: 'y', side: 'right', showgrid: false },
           legend: { orientation: 'h', y: -0.3, font: { size: 10 } }, height: 280 },
         { displayModeBar: false, responsive: true });
    }
    if (M.trade) {
      const td = M.trade.dates.map(fmtD);
      Plotly.newPlot('mktTrade', [
        { x: td, y: M.trade.corp_eok, type: 'bar', name: LANG === 'ko' ? '회사채 거래대금' : 'Corporate trading value',
          marker: { color: '#2563eb' }, opacity: 0.55,
          hovertemplate: '%{y:,}<extra></extra>' },
        { x: td, y: M.trade.corp_ma20_eok, mode: 'lines', name: t('ma20'),
          line: { width: 2, color: '#111' },
          hovertemplate: '%{y:,}<extra>' + t('ma20') + '</extra>' }
      ], { margin: { t: 10, r: 10, b: 40, l: 55 },
           yaxis: { title: t('eok') },
           legend: { orientation: 'h', y: -0.3, font: { size: 10 } }, height: 280,
           bargap: 0.1 },
         { displayModeBar: false, responsive: true });
    }
  }
  function renderSections(){
    const host = document.getElementById('sections');
    host.innerHTML = order.map((ind, i) =>
      `<div class="card"><h2>${indName(ind)}</h2>` +
      `<div class="meta">${t('count')(groups[ind].length)}</div>` +
      `<div class="trow">` +
      `<div class="tcol"><h3>${t('short')}</h3><div class="chart" id="ch${i}s"></div></div>` +
      `<div class="tcol"><h3>${t('long')}</h3><div class="chart" id="ch${i}l"></div></div>` +
      `</div></div>`
    ).join('');
    order.forEach((ind, i) => {
      const members = groups[ind].sort((a, b) => a[0].localeCompare(b[0], 'ko'));
      drawChart('ch' + i + 's', members, 'short', '#2563eb');
      drawChart('ch' + i + 'l', members, 'long', '#c93a3e');
    });
  }
  function medOf(members, key) {
    return dates.map((_, di) => {
      const vs = members.map(([, s]) => s[key][di]).filter(v => v != null).sort((a, b) => a - b);
      if (!vs.length) return null;
      const m = vs.length >> 1;
      return vs.length % 2 ? vs[m] : (vs[m-1] + vs[m]) / 2;
    });
  }
  function drawChart(id, members, key, color) {
    const traces = members.map(([name, s]) => ({
      x: dates, y: s[key], mode: 'lines', name: name,
      line: { width: 1.5, color: color }, opacity: 0.55,
      hovertemplate: '%{y:.1f}bp<extra>' + name + '</extra>'
    }));
    traces.push({ x: dates, y: medOf(members, key), mode: 'lines', name: t('median'),
      line: { width: 3, color: '#111' } });
    Plotly.newPlot(id, traces, {
      margin: { t: 10, r: 10, b: 40, l: 45 },
      yaxis: { title: 'bp' }, legend: { orientation: 'h', y: -0.35, font: { size: 10 } },
      height: 260
    }, { displayModeBar: false, responsive: true });
  }
  function applyI18n(){
    document.documentElement.lang = LANG === 'ko' ? 'ko' : 'en';
    document.querySelectorAll('[data-i18n]').forEach(el => {
      const v = t(el.dataset.i18n);
      if (typeof v === 'string') el.textContent = v;
    });
    document.title = t('title') + " — " + (LANG === 'ko' ? "회사채 신용 스프레드 모니터" : "Corporate Bond Credit Spread Monitor");
    const ml = document.getElementById('metaLine');
    if (ml) ml.textContent = t('meta')(META.days, META.first, META.last);
    const lb = document.getElementById('langBtn');
    if (lb) lb.textContent = t('lang_btn');
    renderMarket();
    renderSections();
  }
  document.getElementById('langBtn').addEventListener('click', () => {
    LANG = LANG === 'ko' ? 'en' : 'ko';
    localStorage.setItem('bond-lang', LANG);
    applyI18n();
  });
  applyI18n();
})();
</script>
<div class="wrap" style="padding-top:0"><div class="note" style="text-align:center;border-top:1px solid #eee;padding-top:12px">
<a href="https://sdykim.me/" style="color:#888">sdykim.me</a> · Doyeon Kim
</div></div>
<script>/*VIEWCOUNT*/(function(){try{fetch('https://abacus.jasoncameron.dev/hit/sdykim-bond-credit-monitor/trends',{keepalive:true}).catch(function(){});}catch(e){}})();</script>
</body>
</html>"""


def build_page():
    with open(os.path.join(DATA, "issuers.json")) as f:
        iss = json.load(f)
    meta = {"days": DAYS, "first": iss["meta"]["first_date"],
            "last": iss["meta"]["last_date"]}
    html = HTML.replace("/*META_JSON*/", json.dumps(meta))
    nav = open(os.path.join(DATA, "github_pages", "nav_fragment.html"), encoding="utf-8").read()
    assert "<!--NAV-->" in html
    html = html.replace("<!--NAV-->", nav)
    outdir = os.path.join(DATA, "github_pages", "trends")
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "index.html"), "w") as f:
        f.write(html)
    print("wrote trends/index.html")


if __name__ == "__main__":
    main()
