"""Event-based market-reaction page for the bond monitor.

Computes daily group-median spreads from the user's own trade data (same
methodology as the monitor: per-issuer 5-trading-day rolling median, then
the median across issuers each day), slices a window around each major 2026
event, and writes the public page to github_pages/index.html from the
template stored under github_pages/monthly/ with the data inlined (never
a separate data file: the 2026-10-25 cache-skew lesson). The monthly
directory is now only internal storage for the template and cached data;
there is no separate public monthly address.

Daily series are cached in github_pages/monthly/daily_series_v2.json so
re-runs (e.g. verdict edits) are instant.

Groups: ktb (government bonds incl. strips), bank (commercial-bank bucket,
policy banks split off by industry_of), corp (general corporates),
reit (other REITs, JR excluded), construct (builders), estate (private
developers/trusts), sll (SLL JoongAng), sbs (SBS), cb (JoongAng Ilbo).
"""

import glob
import json
import os
import sys

DATA = os.path.dirname(os.path.abspath(__file__))
MONTHLY_DIR = os.path.join(DATA, "github_pages", "monthly")
SERIES_PATH = os.path.join(MONTHLY_DIR, "daily_series_v3.json")

CONSTRUCT_LIST = {"삼성물산", "DL이앤씨", "SK에코플랜트", "HDC현대산업개발",
                  "IPARK현대산업개발", "현대엔지니어링", "포스코이앤씨"}
ESTATE_SET = {"롯데물산", "한국토지신탁", "신한자산신탁", "한국자산신탁",
              "신세계프라퍼티"}


def group_of(issuer, industry_fn):
    if issuer.startswith("국고채"):
        return "ktb"
    if "위탁관리부동산투자회사" in issuer and "제이알" not in issuer:
        return "reit"
    if ("건설" in issuer and "건설기계" not in issuer
            and "도로공사" not in issuer) or issuer in CONSTRUCT_LIST:
        return "construct"
    if issuer in ESTATE_SET or "에스테이트" in issuer or "프라퍼티" in issuer:
        return "estate"
    if issuer == "에스엘엘중앙":
        return "sll"
    if issuer == "SBS" or (issuer.startswith("SBS") and issuer[3:].isdigit()):
        return "sbs"
    if issuer == "중앙일보":
        return "cb"
    ind = industry_fn(issuer)
    if ind == "정책금융":
        return "policy"
    if ind == "은행":
        return "bank"
    if ind == "일반기업":
        return "corp"
    return None


OUTLET_EN = {
    "서울경제": "Seoul Economic Daily",
    "한국은행": "Bank of Korea",
    "연합뉴스": "Yonhap News",
    "아시아경제": "Asia Business Daily",
    "연합인포맥스": "Yonhap Infomax",
    "매일경제": "Maeil Business Newspaper",
    "이데일리": "Edaily",
    "SBS": "SBS",
    "머니투데이": "Money Today",
    "이투데이": "Etoday",
    "ㅍㅍㅅㅅ": "PPSS",
    "뉴에라 데일리": "New Era Daily",
    "파이낸셜뉴스": "Financial News",
    "세계일보": "Segye Ilbo",
    "한국일보": "Hankook Ilbo",
    "한국경제": "Korea Economic Daily",
    "인베스트조선": "Invest Chosun",
}

MARKER_LABEL_EN = {"인상": "Hike", "고점": "Peak", "사건": "Event"}

DATE_EN = {"2026-07-초": "Early Jul 2026"}


def src(outlet, date, topic, url, topic_en=None):
    return {"outlet": outlet, "outlet_en": OUTLET_EN.get(outlet, outlet),
            "date": date, "date_en": DATE_EN.get(date, date), "topic": topic,
            "topic_en": topic_en if topic_en is not None else topic,
            "url": url}


# Card text and its numbers
# -------------------------
# Spread figures in verdict_qual, note, extra_desc and report texts are
# placeholders filled from the series at build time (see card_facts), never
# typed by hand: typed figures went stale when the data was rebuilt.
#   {bank}  "16.9→20.0bp"        {bank_pre} {bank_post} {bank_n_pre} {bank_n_post}
#   {bank_first}  median of the first 20 days of the chart window
#   aliases in "issuers" work the same way, plus {jr_last_bp} {jr_last_date}
#   {jr_last_from} {jr_min} {jr_max}
# Quoted spreads (KOFIA yields, as on the trends page) are not in the series, so
# those of a closed window are typed: AA- in mar-shock, BBB- in joongang.
# "expect" states what the sentence claims about each figure. When the data no
# longer supports it, the sentence has to be rewritten: --from-cache stops, and
# a full build keeps the card as last published and warns.
# "if_no_gap" holds the texts to use once no trade days are missing around the
# event, in place of those that use {gap_from} and {gap_to}.
EVENTS = [
    {
        "id": "mar-shock",
        "title": "3월 중동 오일쇼크",
        "title_en": "March Middle East Oil Shock",
        "date_label": "2026년 3월",
        "date_label_en": "March 2026",
        "window": "month",
        "month": "202603",
        "topic": ["중동발 유가 충격에 국고 수익률 급등",
                  "1분기 일반채 발행 34.52조원, 전년 대비 24% 감소"],
        "topic_en": ["KTB yields spiked on the Middle East oil shock",
                     "Q1 regular bond issuance 34.52tn KRW, down 24% year on year"],
        "sources": [
            src("서울경제", "2026-03-30", "1분기 일반채 발행 24% 급감",
                "https://en.sedaily.com/news/2026/03/30/corporate-bond-issuance-plunges-24-percent-as-rates-spike",
                "Q1 regular bond issuance plunges 24%"),
            src("한국은행", "2026-04-08", "3월 금융시장 동향",
                "https://www.korea.net/Government/Briefing-Room/Press-Releases/view?articleId=8644&insttCode=A110427&type=O",
                "March financial market trends"),
            src("연합뉴스", "2026-04-29", "3월 채권 발행 19.54조원",
                "https://m.korean-vibe.com/news/newsview.php?ncode=179528853429716",
                "March bond issuance 19.54tn KRW"),
        ],
        "verdict_qual": "두 기준이 엇갈렸다. 체결 기준 스프레드는 은행 ({bank})과 일반회사채 ({corp}) 모두 좁아졌지만, 호가 기준 AA- 3년 스프레드는 54.1→65.8bp로 벌어졌다. 신용 여건이 좋아졌다고 읽을 수 없다",
        "verdict_en": "The two measures disagreed. Traded spreads narrowed for banks ({bank}) and regular corporates ({corp}), but the quoted AA- 3Y spread widened from 54.1bp to 65.8bp. This cannot be read as an improvement in credit.",
        "expect": {"bank": "narrower", "corp": "narrower"},
        "note": "수치는 3월 전 20거래일 (1/28~2/27)과 3월 후 20거래일 (4/1~4/28)의 중앙값이다. 두 구간에서 각각 3일 이상 거래된 발행자 192곳 (전체 기간 거래일 30일 이상) 중 136곳이 좁아져, 체결 스프레드 축소는 거래 구성만 바뀐 결과가 아니다. 호가 기준은 금융투자협회 최종호가수익률의 회사채 AA- 3년에서 국고채 3년을 뺀 값이다.",
        "note_en": "Figures are medians of the 20 trading days before March (Jan 28 to Feb 27) and the 20 after it (Apr 1 to Apr 28). Of 192 issuers that traded on at least three days in each window (and at least 30 days overall), 136 narrowed, so the traded narrowing is not only a change in who traded. The quoted measure is the KOFIA final quoted yield on AA- 3Y corporates minus the 3Y KTB.",
        "intraday": {
            "date": "20260323",
            "date_reason": "3월 중 국고채권 중앙 수익률이 전날보다 가장 크게 뛴 날 (3.559%에서 3.716%로 15.9bp 상승)",
            "date_reason_en": "The day in March when the median KTB yield jumped most from the previous trading day (3.559% to 3.716%, +15.9bp)",
            "focus_groups": ["bank", "corp"],
            "focus_label": "회사채 (상업은행채, 일반회사채)",
            "focus_label_en": "Corporate bonds (commercial bank bonds, regular corporates)",
            "peer_groups": ["ktb"],
            "peer_label": "국고채권",
            "peer_label_en": "Korea Treasury Bonds",
        },
    },
    {
        "id": "jr-default",
        "title": "4/27 JR글로벌리츠 부도",
        "title_en": "Apr 27 JR Global REIT Default",
        "date_label": "2026년 4월 27일",
        "date_label_en": "April 27, 2026",
        "window": "around",
        "center": "20260427",
        "topic": ["만기 10일짜리 전자단기사채 400억원을 4/27 갚지 못하고 같은 날 회생 신청, 상장리츠 첫 사례",
                  "4월 중순까지 A-였던 등급이 4/28 D로, 남은 공모 무보증사채는 3,200억원"],
        "topic_en": ["Missed 40bn KRW of 10-day short-term bonds on Apr 27 and filed for rehabilitation the same day, a first for a listed REIT",
                     "Rated A- until mid-April and D by Apr 28, with 320bn KRW of public unsecured bonds outstanding"],
        "sources": [
            src("아시아경제", "2026-05-04", "JR글로벌리츠는 왜 무너졌나",
                "https://www.asiae.co.kr/en/article/2026043016182113283",
                "Why did JR Global REIT collapse?"),
            src("머니투데이", "2026-04-28", "400억도 못 갚는데 남은 빚 1.7조",
                "https://www.mt.co.kr/stock/2026/04/28/2026042813234859906",
                "Missed 40bn KRW with 1.7tn KRW of debt left"),
            src("머니투데이", "2026-04-29", "JR리츠, 신용평가사의 늦은 경고",
                "https://www.mt.co.kr/stock/2026/04/29/2026042914502435502",
                "JR REIT and the rating agencies' late warning"),
            src("이데일리", "2026-05-02", "한 달 만에 A에서 D로 추락",
                "https://marketin.edaily.co.kr/News/Read?newsId=02535446645444984",
                "From A to D in a month"),
            src("이투데이", "2026-04-28", "JR 채권값 하루 새 30% 급락",
                "https://www.etoday.co.kr/news/view/2579972",
                "JR bond price falls 30% in a day"),
            src("머니투데이", "2026-04-29", "인수단이 되판 JR 공모채, 잔액 3,200억원",
                "https://www.mt.co.kr/stock/2026/04/29/2026042915270179632",
                "Underwriters resold JR bonds; 320bn KRW outstanding"),
            src("ㅍㅍㅅㅅ", "2026-11-17", "반기 검토의견 거절, 개선기간 2027-04-14까지",
                "https://www.ppss.kr/news/articleView.html?idxno=321531",
                "Auditor disclaims half-year review; improvement period to Apr 14, 2027"),
            src("뉴에라 데일리", "2026-12-11", "회생 개시 결정 2027-01-13까지 보류",
                "https://newerakorea.com/news/2026/12/348950-20261211000568",
                "Decision on commencement deferred to Jan 13, 2027"),
            src("연합뉴스", "2026-06-02", "4월 채권 발행 22.20조원",
                "https://en.yna.co.kr/view/AEN20260601007300320",
                "April bond issuance 22.20tn KRW"),
        ],
        "issuers": {"jr": "제이알글로벌위탁관리부동산투자회사",
                    "lotte": "롯데건설", "sk": "SK에코플랜트", "hd": "현대건설"},
        "issuers_from": "20250901",
        "verdict_qual": "JR글로벌리츠 채권은 등급이 아직 A-이던 2025년 9월부터 {jr_min}~{jr_max}bp에서 거래돼 이미 위험을 반영하고 있었다. 부도 뒤 시장 전체 ({market})와 타리츠 ({reit})의 변화는 평소에도 흔한 폭이라, 다른 회사채로 번졌다는 신호는 없다",
        "verdict_en": "JR Global REIT bonds had traded at {jr_min}-{jr_max}bp since September 2025, while still rated A-, so the risk was already priced. After the default, the moves in the whole market ({market}) and other REITs ({reit}) were of a size that is common at any time, so there is no sign of spillover to other corporate bonds.",
        "expect": {"market": "usual", "reit": "usual",
                   "construct": "narrower", "sk": "narrower",
                   "hd": "narrower"},
        "report": {
            "timeline": [
                ("2026-04-14", "해외 자산 대출의 현금유보 (캐시트랩) 가능성 공시",
                 "Disclosed a possible cash trap on its overseas property loan", 1),
                ("2026-04-17", "만기 10일짜리 전자단기사채 400억원 발행. 한국기업평가 등급전망 '부정적'",
                 "Issued 40bn KRW of 10-day short-term bonds. Korea Ratings outlook to negative", 1, 2),
                ("2026-04-20", "한국신용평가, A-에서 BBB+로 강등. 한국기업평가도 4/24 같은 폭으로 강등",
                 "KIS cut it from A- to BBB+. Korea Ratings made the same cut on Apr 24", 1, 2),
                ("2026-04-27", "전자단기사채 400억원 미상환, 서울회생법원에 회생 신청",
                 "Missed the 40bn KRW payment and filed for rehabilitation at the Seoul Bankruptcy Court", 3),
                ("2026-04-28", "한국기업평가와 한국신용평가가 D로 강등. 6회차 채권 가격 8,859원에서 6,201원으로 하락 (액면 1만원)",
                 "Korea Ratings and KIS cut it to D. The series 6 bond fell from 8,859 to 6,201 won (par 10,000)", 3, 4),
            ],
            "parties": [
                {"issuer": "jr", "name": "JR글로벌리츠", "name_en": "JR Global REIT",
                 "state": "4/27 미상환, 회생 신청", "state_en": "Missed payment and filed, Apr 27",
                 "last_trade": "2026-04-22 (2건, 6억원)", "last_trade_en": "2026-04-22 (2 trades, 0.6bn KRW)",
                 "bonds": "3,200억원", "bonds_en": "320bn KRW"},
            ],
            "spread": ["reit", "construct", "corp", "bank", "market"],
            "limits": [
                ("JR의 {jr_last_bp}bp는 부도 직전 시세가 아니다. 거래가 드물어 {jr_last_from}부터 {jr_last_date}까지 거래된 5일의 중앙값이다. 4/22에도 2건이 체결됐지만 하루 3건 기준에 못 미쳐 빠졌다.",
                 "JR's {jr_last_bp}bp is not the price just before the default. It trades rarely, so this is the median of five trading days from {jr_last_from} to {jr_last_date}. Two trades on Apr 22 fell short of the three-a-day minimum."),
                ("부도 뒤 JR 체결은 이 데이터에 없다. 수익률이 30% 이상인 체결은 계산에서 빼므로 투매 가격은 잡히지 않는다.",
                 "JR trades after the default are not in this data. Trades at yields of 30% or more are excluded, so distressed prices do not show."),
                ("타리츠는 발행자가 적어 사건 후 20일 중 {reit_n_post}일만 값이 있다.",
                 "Few other REITs issue bonds, so only {reit_n_post} of the 20 days after have a value."),
                ("건설업 ({construct})은 크게 좁아졌지만 대부분 구성이 바뀐 결과다. 스프레드가 넓은 롯데건설 ({lotte_pre}bp)의 거래일이 {lotte_n_pre}일에서 {lotte_n_post}일로 줄었다. 앞뒤 모두 거래된 SK에코플랜트 ({sk})와 현대건설 ({hd})도 좁아졌다.",
                 "Construction ({construct}) narrowed sharply, but mostly because its mix changed: Lotte E&C, a wide name ({lotte_pre}bp), went from {lotte_n_pre} trading days to {lotte_n_post}. SK ecoplant ({sk}) and Hyundai E&C ({hd}), which traded on both sides, also narrowed."),
                ("부동산업은 거래된 민간 발행자가 롯데물산, 한국토지신탁 등 5곳에 그치고 하루 3건 이상 거래일이 거의 없어 비교에서 뺐다.",
                 "Real estate is left out: only five private issuers (Lotte Property & Development, Korea Land Trust and others) traded, with almost no days of three or more trades."),
            ],
            "watch": [
                ("법원의 회생 개시 결정. 2027-01-13까지 보류했다는 보도가 있다 (뉴에라 데일리, 12/11).",
                 "The court's decision on commencement, reported as deferred to Jan 13, 2027 (New Era Daily, Dec 11)."),
                ("해외 대주단과의 협의. 현금유보를 풀려면 약 7,830만유로를 먼저 갚아야 한다.",
                 "Talks with the overseas lenders. Lifting the cash trap needs an early repayment of about EUR 78.3m."),
                ("상장 유지 여부. 거래소가 준 개선기간은 2027-04-14까지다.",
                 "Whether it stays listed. The exchange's improvement period runs to Apr 14, 2027."),
                ("타리츠 스프레드가 {reit_post}bp에서 더 벌어지는지.",
                 "Whether other REIT spreads widen beyond {reit_post}bp."),
            ],
        },
        "extra_title": "JR글로벌리츠, 타리츠, 건설업 스프레드 (2025년 9월부터, bp)",
        "extra_title_en": "JR Global REIT, Other REITs and Construction Spreads (from September 2025, bp)",
        "extra_keys": ["jr", "reit", "construct"],
        "extra_from": "20250901",
        "extra_desc": "JR은 하루 3건 이상 거래된 날만 점으로 찍었다. 타리츠는 JR 제외, 건설업은 건설기계·도로공사 제외. 회색 점선은 시장 전체 중앙값, 빨간 점선은 부도일이다.",
        "extra_desc_en": "JR shows only days with three or more trades. Other REITs exclude JR; construction excludes construction machinery and road corporations. The grey dotted line is the whole-market median and the red dashed line is the default date.",
        "extra_markers": [{"date": "2026-04-27", "label": "사건", "color": "#dc2626"}],
        "intraday": {
            "date": "20260427",
            "focus_issuers": ["제이알글로벌위탁관리부동산투자회사"],
            "focus_label": "JR글로벌리츠",
            "focus_label_en": "JR Global REIT",
            "peer_groups": ["reit", "construct"],
            "peer_label": "타리츠, 건설업",
            "peer_label_en": "Other REITs, construction",
        },
    },
    {
        "id": "joongang",
        "title": "6/12 중앙그룹 위기",
        "title_en": "Jun 12 JoongAng Group Crisis",
        "date_label": "2026년 6월 12일",
        "date_label_en": "June 12, 2026",
        "window": "around",
        "center": "20260612",
        "topic": ["JTBC가 6/12 유동화 전자단기사채 206억원을 갚지 못했고, 6/14~15 계열사 5곳이 회생 신청",
                  "그룹 차입금은 2.8조~3.1조원 (보도마다 다름). 중앙일보는 워크아웃 추진, SLL중앙은 신청에서 빠짐"],
        "topic_en": ["JTBC missed 20.6bn KRW of securitized short-term bonds on Jun 12, and five affiliates filed for rehabilitation on Jun 14-15",
                     "Group borrowings of 2.8-3.1tn KRW (reports differ). JoongAng Ilbo sought a workout; SLL JoongAng did not file"],
        "sources": [
            src("파이낸셜뉴스", "2026-06-15", "JTBC 등 중앙그룹 5곳 회생 신청",
                "https://www.fnnews.com/news/202606152131230419",
                "JTBC and four other JoongAng affiliates file"),
            src("세계일보", "2026-06-30", "법원, 4개사 회생 개시 결정, JTBC는 자율구조조정",
                "https://segye.com/newsView/20260630509411",
                "Court opens proceedings for four affiliates; JTBC gets ARS"),
            src("한국일보", "2026-06-15", "JTBC·메가박스 등 5곳 회생 신청",
                "https://www.hankookilbo.com/news/article/A2026061514110002960",
                "JTBC, Megabox and others file"),
            src("한국경제", "2026-06-15", "계열사별 공모 회사채와 개인 투자 물량",
                "https://www.hankyung.com/article/2026061576611",
                "Public bonds by affiliate and retail holdings"),
            src("인베스트조선", "2026-06-16", "회생을 비껴간 SLL중앙",
                "https://www.investchosun.com/site/data/html_dir/2026/06/16/2026061680100.html",
                "SLL JoongAng stays out of the filing"),
            src("세계일보", "2026-08-28", "JTBC 회생 개시, 2027-01-29까지 회생계획안",
                "https://www.segye.com/newsView/20260828506523",
                "JTBC proceedings open; plan due Jan 29, 2027"),
            src("연합인포맥스", "2026-06-15", "중앙그룹 투기등급 강등",
                "https://en.infomaxai.com/news/articleView.html?idxno=125357",
                "JoongAng Group cut to speculative grade"),
            src("연합인포맥스", "2026-06-19", "중앙그룹 연쇄 부도·회생",
                "https://en.infomaxai.com/news/articleView.html?idxno=126185",
                "JoongAng Group serial defaults and rehabilitation filings"),
            src("매일경제", "2026-07-초", "상반기 순발행 2016년 이후 최저",
                "https://www.mk.co.kr/en/stock/12090707",
                "First-half net issuance lowest since 2016"),
        ],
        "issuers": {"jtbc": "제이티비씨", "sllc": "에스엘엘중앙",
                    "ilbo": "중앙일보"},
        "issuers_from": "20250601",
        "verdict_qual": "중앙그룹 채권은 사건 전부터 이미 위험을 반영하고 있었다 (JTBC {jtbc_last_bp}bp, SLL중앙 {sllc_last_bp}bp, 중앙일보 {ilbo_last_bp}bp). 사건 뒤 시장 전체 ({market}), 은행 ({bank}), 일반회사채 ({corp})의 변화는 모두 평소에도 흔한 폭이라, 시장 전체로 번졌다는 신호는 없다. 저신용 쪽도 호가 기준 BBB- 3년 스프레드가 642.8→648.0bp로 평소에도 흔한 폭만 움직였다",
        "verdict_en": "JoongAng bonds had already priced the risk before the event (JTBC {jtbc_last_bp}bp, SLL JoongAng {sllc_last_bp}bp, JoongAng Ilbo {ilbo_last_bp}bp). Afterwards the moves in the whole market ({market}), banks ({bank}) and regular corporates ({corp}) were all of a size that is common at any time, so there is no sign of market-wide spillover. In weaker credit, the quoted BBB- 3Y spread also moved by a common amount, from 642.8bp to 648.0bp.",
        "expect": {"market": "usual", "bank": "usual", "corp": "usual"},
        "report": {
            "timeline": [
                ("2026-06-12", "JTBC, 유동화 전자단기사채 206억원 미상환",
                 "JTBC missed 20.6bn KRW of securitized short-term bonds", 0),
                ("2026-06-14", "중앙홀딩스, 콘텐트리중앙, 중앙피앤아이, 메가박스중앙 회생 신청 (6/15로 적은 보도도 있음)",
                 "JoongAng Holdings, Contentree JoongAng, JoongAng P&I and Megabox JoongAng filed (some reports say Jun 15)", 1),
                ("2026-06-15", "JTBC 회생 신청, 나이스신용평가와 한국기업평가가 D로 강등. 중앙일보는 워크아웃 추진 발표",
                 "JTBC filed and was cut to D by NICE and Korea Ratings. JoongAng Ilbo said it would seek a workout", 2),
                ("2026-06-30", "법원, 4곳 회생 개시 결정. JTBC는 자율구조조정 (ARS) 승인",
                 "Court opened proceedings for the four and approved an ARS period for JTBC", 1),
                ("2026-08-28", "법원, JTBC 회생 개시 결정",
                 "Court opened proceedings for JTBC", 5),
            ],
            "parties": [
                {"issuer": "jtbc", "name": "JTBC", "name_en": "JTBC",
                 "state": "6/12 미상환, 6/15 회생 신청", "state_en": "Missed Jun 12, filed Jun 15",
                 "last_trade": "2026-02-19 (3건, 16억원)", "last_trade_en": "2026-02-19 (3 trades, 1.6bn KRW)",
                 "bonds": "2,450억원", "bonds_en": "245bn KRW"},
                {"issuer": "sllc", "name": "SLL중앙", "name_en": "SLL JoongAng",
                 "state": "회생 신청 안 함", "state_en": "Did not file",
                 "last_trade": "2026-05-27 (1건, 200억원)", "last_trade_en": "2026-05-27 (1 trade, 20bn KRW)",
                 "bonds": "1,420억원", "bonds_en": "142bn KRW"},
                {"issuer": "ilbo", "name": "중앙일보", "name_en": "JoongAng Ilbo",
                 "state": "워크아웃 추진", "state_en": "Seeking a workout",
                 "last_trade": "2026-04-28 (21건, 3억원)", "last_trade_en": "2026-04-28 (21 trades, 0.3bn KRW)",
                 "bonds": "1,370억원", "bonds_en": "137bn KRW"},
            ],
            "spread": ["corp", "bank", "market", "sbs"],
            "limits": [
                ("당사자 수치는 부도 직전 시세가 아니다. 거래된 최근 5일의 중앙값이라, JTBC {jtbc_last_bp}bp는 {jtbc_last_from}부터 {jtbc_last_date}까지, SLL중앙 {sllc_last_bp}bp는 {sllc_last_from}부터 {sllc_last_date}까지의 값이다.",
                 "The parties' figures are not prices just before the default. They are medians of the last five trading days: JTBC's {jtbc_last_bp}bp spans {jtbc_last_from} to {jtbc_last_date}, and SLL JoongAng's {sllc_last_bp}bp spans {sllc_last_from} to {sllc_last_date}."),
                ("먼저 회생을 신청한 4곳은 2026년 2~7월 이 데이터에 체결이 한 건도 없어 스프레드를 구할 수 없다.",
                 "The four affiliates that filed first have no trades in this data from February to July 2026, so they have no spread."),
                ("BBB급 이하의 체결 스프레드는 따로 구하지 못해 저신용 채권은 호가로만 확인했다. BBB- 3년 스프레드는 추이 페이지와 같은 금융투자협회 최종호가수익률 기준이라 실제 체결 가격과 다를 수 있다. 한국경제는 BBB- 3년 금리가 10.3%대로 2023년 12월 이후 가장 높다고 보도했다.",
                 "There is no traded spread for BBB and below, so weaker credit is checked on quotes only. The BBB- 3Y spread uses KOFIA final quoted yields, as on the trends page, and can differ from traded prices. The Korea Economic Daily reported the BBB- 3Y yield at about 10.3%, the highest since December 2023."),
                ("언론사 피어인 SBS는 사건 전 20일 중 {sbs_n_pre}일, 사건 후 20일 중 {sbs_n_post}일만 값이 있어 비교할 수 없다.",
                 "SBS, the media peer, has a value on {sbs_n_pre} of the 20 days before and {sbs_n_post} of the 20 days after, so it cannot be compared."),
            ],
            "watch": [
                ("JTBC 회생계획안. 제출 기한은 2027-01-29다.",
                 "JTBC's rehabilitation plan, due Jan 29, 2027."),
                ("SLL중앙 매각 여부. 회생 신청은 피했지만 공모 회사채 1,420억원이 남아 있다.",
                 "Whether SLL JoongAng is sold. It avoided filing but has 142bn KRW of public bonds."),
                ("중앙일보 워크아웃 진행과 공모 회사채 1,370억원의 처리.",
                 "JoongAng Ilbo's workout and the treatment of its 137bn KRW of public bonds."),
                ("그룹 채권이 다시 하루 3건 이상 거래되는지.",
                 "Whether group bonds trade three or more times a day again."),
            ],
        },
        "extra_title": "중앙그룹 계열사와 SBS 스프레드 (2025년 6월부터, bp)",
        "extra_title_en": "JoongAng Affiliates and SBS Spreads (from June 2025, bp)",
        "extra_keys": ["jtbc", "sllc", "ilbo", "sbs"],
        "extra_from": "20250601",
        "extra_desc": "하루 3건 이상 거래된 날만 값이 있다. 거래가 드문 발행자는 마름모로 표시했다. 회색 점선은 시장 전체 중앙값, 빨간 점선은 JTBC가 돈을 갚지 못한 날이다.",
        "extra_desc_en": "Values exist only for days with three or more trades. Issuers that rarely trade are shown as diamonds. The grey dotted line is the whole-market median and the red dashed line is the day JTBC missed its payment.",
        "extra_markers": [{"date": "2026-06-12", "label": "사건", "color": "#dc2626"}],
        "intraday": {
            "date": "20260612",
            "focus_issuers": ["제이티비씨", "에스엘엘중앙", "중앙일보"],
            "focus_label": "중앙그룹 (JTBC, SLL중앙, 중앙일보)",
            "focus_label_en": "JoongAng Group (JTBC, SLL JoongAng, JoongAng Ilbo)",
            "peer_groups": ["sbs"],
            "peer_label": "SBS (언론 피어)",
            "peer_label_en": "SBS (media peer)",
        },
    },
    {
        "id": "summer",
        "title": "7/16 인상 ~ 9/15 고점",
        "title_en": "Jul 16 Hike to Sep 15 Peak",
        "date_label": "2026년 7월 16일 ~ 9월 15일",
        "date_label_en": "July 16 - September 15, 2026",
        "window": "range",
        "start_center": "20260716",
        "end_center": "20260915",
        "topic": ["기준금리 2.50%→2.75% 첫 인상 (7/16), 3.00% 두 번째 인상 (8/27)",
                  "AA- 3년물 4.750% 연중 최고 (9/15), 9~10월 만기 13.47조원"],
        "topic_en": ["First hike 2.50% to 2.75% (Jul 16), second hike to 3.00% (Aug 27)",
                     "AA- 3Y at 4.750%, a year high (Sep 15); 13.47tn KRW maturing in Sep-Oct"],
        "sources": [
            src("한국은행", "2026-07-16", "기준금리 2.75% 첫 인상",
                "https://www.bok.or.kr/eng/bbs/E0000634/view.do?nttId=11062944&searchCnd=1&searchKwd&depth2=400417&depth3=400423&depth=400423&pageUnit=10&pageIndex=1&programType=newsDataEng&menuNo=400423&oldMenuNo=400423",
                "First hike to 2.75%"),
            src("SBS", "2026-08", "기준금리 3.00% 두 번째 인상",
                "https://news.sbs.co.kr/english/article.do?news_id=N1008725743",
                "Second hike to 3.00%"),
            src("이데일리", "2026-08-02", "7월 스프레드 67.5bp에서 72.0bp로 확대",
                "https://en.edaily.co.kr/news/eda202608025023/",
                "July spreads widen from 67.5bp to 72.0bp"),
            src("연합인포맥스", "2026-09-07", "9~10월 만기 13.47조원",
                "https://en.infomaxai.com/news/articleView.html?idxno=138173",
                "13.47tn KRW maturing in Sep-Oct"),
            src("이데일리", "2026-09-18", "AA- 3년물 연중 최고 4.750%",
                "https://en.edaily.co.kr/news/eda202609185678/",
                "AA- 3Y at a year-high 4.750%"),
        ],
        "verdict_qual": "첫 인상 전과 고점 뒤를 비교하면 시장 중앙값은 거의 그대로다 ({market}). 은행 ({bank})과 일반회사채 ({corp})는 넓어졌지만 평소에도 흔한 폭이다. 은행 스프레드는 인상 전에 이미 크게 올라 있었다 (차트 첫 20일 {bank_first}bp, 인상 직전 20일 {bank_pre}bp)",
        "verdict_en": "Comparing the days before the first hike with those after the peak, the market median is almost unchanged ({market}). Banks ({bank}) and regular corporates ({corp}) widened, but by an amount that is common at any time. Bank spreads had already risen a lot before the hike (first 20 days of the chart {bank_first}bp, last 20 days before the hike {bank_pre}bp).",
        "expect": {"market": "flat", "bank": ("wider", "usual"),
                   "corp": ("wider", "usual")},
        "markers": [
            {"date": "2026-07-16", "label": "인상", "color": "#dc2626"},
            {"date": "2026-08-27", "label": "인상", "color": "#dc2626"},
            {"date": "2026-09-15", "label": "고점", "color": "#9333ea"},
        ],
        "intraday": {
            "date": "20260716",
            "date_reason": "첫 번째 기준금리 인상일",
            "date_reason_en": "The first policy rate hike day",
            "focus_groups": ["bank", "corp"],
            "focus_label": "회사채 (상업은행채, 일반회사채)",
            "focus_label_en": "Corporate bonds (commercial bank bonds, regular corporates)",
            "peer_groups": ["ktb"],
            "peer_label": "국고채권",
            "peer_label_en": "Korea Treasury Bonds",
        },
    },
    {
        "id": "kofr-loans",
        "title": "10/26 KOFR 기반 기업대출 출시",
        "title_en": "Oct 26 KOFR-Based Corporate Loans Launch",
        "date_label": "2026년 10월 26일",
        "date_label_en": "October 26, 2026",
        "window": "around",
        "center": "20261026",
        "topic": ["산업은행과 기업은행이 KOFR 기반 기업대출을 시작, 각 5천억원씩 합계 1조원",
                  "기준금리는 30일 평균 KOFR, 만기 최대 1년, 지방 중소기업 우대금리 적용",
                  "가계대출 적용은 아직 논의 중이라 후속 관찰 항목이다"],
        "topic_en": ["KDB and IBK start KOFR-based corporate loans, 500bn KRW each, 1tn KRW in total",
                     "Benchmark is the 30-day average KOFR, maturities up to 1 year, preferential rates for regional SMEs",
                     "Household loan adoption is still under discussion, a follow-up watch item"],
        "sources": [
            src("서울경제", "2026-10-25", "Korea Launches First KOFR-Based Corporate Loans, Household Rollout Pending",
                "https://en.sedaily.com/finance/2026/10/25/korea-launches-first-kofr-based-corporate-loans-household",
                "Korea Launches First KOFR-Based Corporate Loans, Household Rollout Pending"),
        ],
        "verdict_qual": "판정을 보류한다. 사건 전 20일과 사건 후 {n_post}일을 비교하면 시장 중앙값 ({market}), 은행 ({bank}), 정책금융채 ({policy}) 모두 넓어졌다. 하지만 {gap_from}부터 {gap_to}까지 체결 데이터가 없어 출시 뒤의 흐름이 끊겨 있으므로, 대출 출시의 영향이라고 말할 수 없다",
        "verdict_en": "No verdict yet. Comparing the 20 days before with the {n_post} days after, the market median ({market}), banks ({bank}) and policy bank bonds ({policy}) all widened. But there is no trade data between {gap_from} and {gap_to}, so part of the period after the launch is missing and this cannot be attributed to the loans.",
        "expect": {"market": "wider", "bank": "wider", "policy": "wider"},
        "if_no_gap": {
            "verdict_qual": "판정을 보류한다. 사건 전 20일과 사건 후 {n_post}일을 비교하면 시장 중앙값 ({market}), 은행 ({bank}), 정책금융채 ({policy}) 모두 넓어졌다. 정책금융채만이 아니라 시장 전체가 함께 넓어졌으므로, 대출 출시의 영향이라고 말할 수 없다",
            "verdict_en": "No verdict yet. Comparing the 20 days before with the {n_post} days after, the market median ({market}), banks ({bank}) and policy bank bonds ({policy}) all widened. The whole market widened, not only policy bank bonds, so this cannot be attributed to the loans.",
            "chart_desc": "스프레드는 각 채권의 수익률에서 같은 날짜와 같은 잔존기간 구간에 속한 국고채 수익률 중앙값을 뺀 값이다. 검은 가로선은 국고채 기준인 0bp다. 회색 점선은 시장 전체 중앙값, 빨간 점선은 대출 출시일이다. 선이 끊긴 구간은 체결 데이터가 없는 날이다.",
            "chart_desc_en": "Each spread is a bond yield minus the median KTB yield in the same date and remaining-maturity bucket. The black horizontal line is the KTB benchmark at 0 bp. The grey dotted line is the whole-market median and the red dashed line is the launch date. Breaks in a line are days with no trade data.",
        },
        "markers": [{"date": "2026-10-26", "label": "사건", "color": "#dc2626"}],
        "chart_desc": "스프레드는 각 채권의 수익률에서 같은 날짜와 같은 잔존기간 구간에 속한 국고채 수익률 중앙값을 뺀 값이다. 검은 가로선은 국고채 기준인 0bp다. 회색 점선은 시장 전체 중앙값, 빨간 점선은 대출 출시일이다. {gap_from}부터 {gap_to}까지는 체결 데이터가 없어 비어 있다.",
        "chart_desc_en": "Each spread is a bond yield minus the median KTB yield in the same date and remaining-maturity bucket. The black horizontal line is the KTB benchmark at 0 bp. The grey dotted line is the whole-market median and the red dashed line is the launch date. {gap_from} to {gap_to} is blank because there is no trade data.",
        "extra_title": "정책금융채 스프레드 (bp)",
        "extra_title_en": "Policy Bank Bond Spreads (bp)",
        "extra_keys": ["policy"],
        "extra_desc": "정책금융채는 산업금융채권(산업은행), 중소기업은행(기업은행) 등 정책금융 발행자 기준이다. 대출 주체가 정책금융기관이라 별도 차트로 분리했다. 점선은 시장 전체 중앙값이다.",
        "extra_desc_en": "Policy bank bonds are grouped by policy-finance issuers such as 산업은행 (KDB bonds) and 중소기업은행 (IBK). They are charted separately because the lenders here are policy institutions. The dotted line is the whole-market median.",
        "intraday": {
            "date": "20261026",
            "focus_issuers": ["산업금융채권", "중소기업은행"],
            "focus_label": "정책금융 (산업은행, 기업은행)",
            "focus_label_en": "Policy finance (KDB, IBK bonds)",
            "peer_groups": ["bank"],
            "peer_label": "상업은행채",
            "peer_label_en": "Commercial bank bonds",
        },
    },
]

GROUPS = ("market", "ktb", "bank", "corp", "reit", "construct", "estate",
          "sll", "sbs", "cb", "policy")


FRAME_CACHE_DIR = os.path.join(DATA, "cache_frames")


def _process_file_cached(path, date, bi):
    """bi.process_file with a per-day parquet cache. The cached frame is
    valid while it is newer than both the trade file and build_issuers.py
    itself, so a code change in the issuer pipeline invalidates it."""
    import pandas as pd

    cp = os.path.join(FRAME_CACHE_DIR, date + ".parquet")
    if os.path.exists(cp):
        fresh = os.path.getmtime(cp) >= max(
            os.path.getmtime(path),
            os.path.getmtime(os.path.join(DATA, "build_issuers.py")))
        if fresh:
            return pd.read_parquet(cp)
    r, _t = bi.process_file_cached(path)
    if r is not None and len(r):
        os.makedirs(FRAME_CACHE_DIR, exist_ok=True)
        r.to_parquet(cp)
    return r


BASE_END = "20261020"  # axis the live payloads were first built on
MIN_FULL_ROWS = 3000  # a day beyond BASE_END joins the axis only when full


def _full_days_beyond_base():
    """Trade days after BASE_END whose parquet holds a full day of rows.

    A partial crawl day (20261028 has 559 rows) stays below the bar and
    out of the axis. If the day is later re-crawled in full, its row
    count rises over the bar and it joins on the next build by itself.
    """
    import pyarrow.parquet as pq

    days = set()
    for f in glob.glob(os.path.join(DATA, "result_today_*.xlsx.parquet")):
        date = f.split("result_today_")[-1].split(".")[0]
        if len(date) != 8 or not date.isdigit() or date <= BASE_END:
            continue
        try:
            if pq.ParquetFile(f).metadata.num_rows >= MIN_FULL_ROWS:
                days.add(date)
        except Exception:
            continue
    return days


def _axis_files():
    """Trade files on the analysis axis: the base range plus every
    full day beyond it."""
    extra = _full_days_beyond_base()
    out = []
    for f in sorted(glob.glob(os.path.join(DATA, "result_today_*.xlsx.parquet"))):
        date = f.split("result_today_")[-1].split(".")[0]
        if ("20240401" <= date <= BASE_END) or date in extra:
            out.append(f)
    return out


def _cache_stale(path):
    """A cached payload is stale when it is missing or when any axis
    trade file, or the pipeline code itself, is newer than the cache.
    This is what lets the nightly build extend the axis on its own:
    the 22:00 fetch lands new files, the 22:40 build sees them newer
    than the cache and recomputes."""
    if not os.path.exists(path):
        return True
    mt = os.path.getmtime(path)
    watched = _axis_files() + [
        os.path.join(DATA, "build_issuers.py"),
        os.path.abspath(__file__),
    ]
    return any(os.path.getmtime(f) > mt for f in watched)


def _groups_missing(path):
    """True when some day of the cached series lacks a group. The committed
    cache has such days (see README), and only a full build can fill them."""
    with open(path) as f:
        return any(g not in day for day in json.load(f).values()
                   for g in GROUPS)


def load_frames():
    """Issuer-date spread frame shared by the group series and the
    link-analysis payload: per-issuer 5-day rolling median spreads plus
    the event-page group of each issuer."""
    sys.path.insert(0, DATA)
    import build_issuers as bi
    import pandas as pd

    parts = []
    for f in _axis_files():
        date = f.split("result_today_")[-1].split(".")[0]
        try:
            r = _process_file_cached(f, date, bi)
        except Exception:
            continue
        if r is not None and len(r):
            parts.append(r)
    df = pd.concat(parts, ignore_index=True)
    df = df.sort_values(["issuer", "date"])
    df["spread_sm"] = (
        df.groupby("issuer")["spread_bp"]
        .transform(lambda s: s.rolling(bi.SMOOTH_WIN, min_periods=1).median())
    )
    df["grp"] = df["issuer"].map(lambda i: group_of(i, bi.industry_of))
    return df


def compute_series(df=None):
    if df is None:
        df = load_frames()
    out = {}
    for date, g in df.groupby("date"):
        d = {"market": round(float(g["spread_sm"].median()), 1)}
        for b in GROUPS[1:]:
            sub = g[g["grp"] == b]["spread_sm"]
            d[b] = round(float(sub.median()), 1) if len(sub) else None
        out[date] = d
    return out


ANALYSIS_PATH = os.path.join(MONTHLY_DIR, "daily_analysis_v2.json")
ANALYSIS_INDEX_OUT = os.path.join(DATA, "github_pages", "analysis-index.json")
ISSUER_DIR = os.path.join(DATA, "github_pages", "analysis-issuers")
ANALYSIS_MIN_DAYS = 30


def _json_clean(obj):
    """Map float NaN to None recursively so the payload is strict JSON
    (it is fetched and parsed with response.json(), not inlined)."""
    if isinstance(obj, float):
        return None if obj != obj else obj
    if isinstance(obj, dict):
        return {k: _json_clean(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_json_clean(v) for v in obj]
    return obj


EVENTS_DATA_DIR = os.path.join(DATA, "github_pages", "events-data")
META_KEYS = ("id", "title", "title_en", "date_label", "date_label_en",
             "issuer_name", "registered")
SEARCH_SOURCE_KEYS = ("topic", "topic_en", "outlet", "outlet_en", "url")


def search_text(ev):
    """Everything a reader sees on a card, both languages, in lower case.
    The page searches this inline text, since payloads load on demand."""
    out = []

    def add(obj, *keys):
        for k in keys:
            for v in (obj.get(k), obj.get(k + "_en")):
                out.extend(v if isinstance(v, list) else [v] if v else [])

    add(ev, "title", "date_label", "verdict", "stats", "note", "topic",
        "chart_title", "chart_desc")
    add(ev.get("extra", {}), "title", "desc")
    add(ev.get("intraday", {}), "focus_label", "peer_label")
    rep = ev.get("report", {})
    for x in rep.get("timeline", []) + rep.get("limits", []) \
            + rep.get("watch", []):
        add(x, "text")
    for x in rep.get("parties", []) + rep.get("spread", []):
        add(x, "name", "state")
    for x in ev.get("sources", []):
        add(x, "topic", "outlet", "url")
    for x in ev.get("markers", []):
        add(x, "label")
    return " ".join(out).lower()


def event_meta(ev):
    """Inline stub for the events page: button and search metadata.

    The full payload ships in events-data/<id>.json and is fetched on
    first selection. topic and a slimmed sources list stay inline so
    text search and registered-link matching keep working without
    loading every payload. publish_registered.py mirrors this split
    for registry events, which the page searches by title, topic and
    sources, and copies the other stubs as they are.
    """
    meta = {k: ev[k] for k in META_KEYS if k in ev}
    if not ev.get("registered"):
        meta["search"] = search_text(ev)
    if "topic" in ev:
        meta["topic"] = ev["topic"]
    if "topic_en" in ev:
        meta["topic_en"] = ev["topic_en"]
    if ev.get("sources"):
        meta["sources"] = [
            {k: s[k] for k in SEARCH_SOURCE_KEYS if k in s}
            for s in ev["sources"]]
    return meta


def write_event_files(events):
    """Write one strict-JSON payload file per event under
    events-data/, removing files whose event no longer exists."""
    os.makedirs(EVENTS_DATA_DIR, exist_ok=True)
    stale = {f for f in os.listdir(EVENTS_DATA_DIR) if f.endswith(".json")}
    for ev in events:
        fn = ev["id"] + ".json"
        stale.discard(fn)
        with open(os.path.join(EVENTS_DATA_DIR, fn), "w",
                  encoding="utf-8") as f:
            json.dump(_json_clean(ev), f, ensure_ascii=False,
                      allow_nan=False)
    for fn in stale:
        os.remove(os.path.join(EVENTS_DATA_DIR, fn))
    print("wrote", len(events), "event payload files")


def compute_analysis(df, series):
    """Payload for client-side link analysis: the full daily group
    series plus per-issuer daily smoothed spreads (issuers observed on
    at least ANALYSIS_MIN_DAYS days), aligned to one date axis. The
    events page uses it to build a card for a pasted article link that
    is not a registered event."""
    sys.path.insert(0, DATA)
    import build_issuers as bi

    dates = sorted(series.keys())
    groups = {k: [series[d][k] for d in dates]
              for k in ("market", "ktb", "bank", "corp")}
    by_issuer = {}
    for issuer, g in df.groupby("issuer"):
        if issuer.startswith("국고") or len(issuer) < 2:
            continue
        vals = {d: round(float(v), 1)
                for d, v in zip(g["date"], g["spread_sm"])}
        if len(vals) < ANALYSIS_MIN_DAYS:
            continue
        by_issuer[issuer] = {
            "g": group_of(issuer, bi.industry_of) or bi.industry_of(issuer),
            "s": [vals.get(d) for d in dates],
        }
    return {"dates": dates, "groups": groups, "issuers": by_issuer}


def fmt(d):
    return f"{d[:4]}-{d[4:6]}-{d[6:]}"


def median(vals):
    v = sorted([x for x in vals if x is not None])
    if not v:
        return None
    n = len(v)
    return round(v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2, 1)


EVENT_DAYS = 20       # days compared on each side of an event
CHART_DAYS = 60       # days charted on each side
MIN_OBS = 5           # fewer valued days than this on a side: no comparison
UNUSUAL_SHARE = 0.10  # a change this rare or rarer is called unusual
GAP_DAYS = 10         # calendar days between trading days that mean missing data


def event_span(ev, dates):
    """(a, b): dates[:a] is before the event and dates[b:] after it.

    An event day with no trade data belongs to neither side, so a == b then.
    """
    from bisect import bisect_left, bisect_right

    if ev["window"] == "month":
        first, last = ev["month"] + "01", ev["month"] + "31"
    elif ev["window"] == "range":
        first, last = ev["start_center"], ev["end_center"]
    else:
        first = last = ev["center"]
    return bisect_left(dates, first), bisect_right(dates, last)


def usual_share(arr, change, span, post_len):
    """How often a change at least this large appears with no event in mind:
    the same comparison placed on every possible day of the series."""
    hits = total = 0
    for i in range(EVENT_DAYS, len(arr) - span - post_len + 1):
        pre = [v for v in arr[i - EVENT_DAYS:i] if v is not None]
        post = [v for v in arr[i + span:i + span + post_len]
                if v is not None]
        if len(pre) < MIN_OBS or len(post) < MIN_OBS:
            continue
        total += 1
        hits += abs(median(post) - median(pre)) >= abs(change) - 1e-9
    return hits / total if total else None


def compare(arr, a, b):
    """Before/after medians of one daily series around the event span."""
    pre, post = arr[max(0, a - EVENT_DAYS):a], arr[b:b + EVENT_DAYS]
    r = {"pre": median(pre), "post": median(post),
         "n_pre": sum(v is not None for v in pre),
         "n_post": sum(v is not None for v in post),
         "chg": None, "share": None, "read": "few"}
    if r["n_pre"] >= MIN_OBS and r["n_post"] >= MIN_OBS:
        r["chg"] = round(r["post"] - r["pre"], 1)
        r["share"] = usual_share(arr, r["chg"], b - a, len(post))
        r["read"] = ("unusual" if r["share"] is not None
                     and r["share"] <= UNUSUAL_SHARE else "usual")
    return r


def data_gap(days):
    """First and last calendar day of the longest hole in a list of trading
    days, or None when no hole is longer than a holiday."""
    from datetime import datetime, timedelta

    ts = [datetime.strptime(d, "%Y%m%d") for d in days]
    holes = [(y - x, x, y) for x, y in zip(ts, ts[1:])
             if (y - x).days > GAP_DAYS]
    if not holes:
        return None
    _, x, y = max(holes)
    return ((x + timedelta(days=1)).strftime("%Y-%m-%d"),
            (y - timedelta(days=1)).strftime("%Y-%m-%d"))


def break_gaps(days, series):
    """Add one empty day where trade data is missing, so the chart shows a
    break instead of a straight line across the hole."""
    from datetime import datetime, timedelta

    out_days, out = [], {k: [] for k in series}
    for i, d in enumerate(days):
        if i:
            x = datetime.strptime(days[i - 1], "%Y%m%d")
            if (datetime.strptime(d, "%Y%m%d") - x).days > GAP_DAYS:
                out_days.append((x + timedelta(days=1)).strftime("%Y%m%d"))
                for k in out:
                    out[k].append(None)
        out_days.append(d)
        for k in out:
            out[k].append(series[k][i])
    return out_days, out


def card_facts(ev, dates, series, analysis):
    """Every figure a card's text may use, plus the comparisons behind them."""
    a, b = event_span(ev, dates)
    facts, comps = {}, {}

    def add(key, arr):
        c = comps[key] = compare(arr, a, b)
        facts[key] = (f"{c['pre']}bp" if c["post"] is None
                      else f"{c['pre']}→{c['post']}bp")
        facts.update({f"{key}_{f}": c[f]
                      for f in ("pre", "post", "n_pre", "n_post")})

    for k in GROUPS:
        arr = [series[d].get(k) for d in dates]
        add(k, arr)
        w0 = max(0, a - CHART_DAYS)
        facts[k + "_first"] = median(arr[w0:w0 + EVENT_DAYS])
    lines = {}
    for alias, issuer in ev.get("issuers", {}).items():
        by_day = dict(zip(analysis["dates"],
                          analysis["issuers"][issuer]["s"]))
        arr = lines[alias] = [by_day.get(d) for d in dates]
        add(alias, arr)
        # A published value is a median over the issuer's last five traded
        # days, so its reach back in time is reported with it.
        seen = [(d, v) for d, v in zip(dates[:a], arr) if v is not None]
        facts[alias + "_last_bp"] = seen[-1][1]
        facts[alias + "_last_date"] = fmt(seen[-1][0])
        facts[alias + "_last_from"] = fmt(seen[-5:][0][0])
        recent = [v for d, v in seen if d >= ev.get("issuers_from", "")]
        facts[alias + "_min"] = min(recent) if recent else None
        facts[alias + "_max"] = max(recent) if recent else None
    facts["n_post"] = len(dates[b:b + EVENT_DAYS])
    gap = data_gap(dates[max(0, a - 1):b + EVENT_DAYS])
    if gap:
        facts["gap_from"], facts["gap_to"] = gap
    return facts, comps, lines


def fit_text(ev, facts):
    """The card with the wording that fits the data: its `if_no_gap` texts
    replace the ones that name a hole once the missing days are filled."""
    return ev if "gap_from" in facts else {**ev, **ev.get("if_no_gap", {})}


def published_card(event_id):
    """The card as last written to events-data/, or None for a new one."""
    path = os.path.join(EVENTS_DATA_DIR, event_id + ".json")
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def check_expect(ev, comps):
    """Raise when a hand-written claim no longer fits the data."""
    for key, want in ev.get("expect", {}).items():
        c = comps[key]
        chg = c["chg"]
        holds = {"wider": chg is not None and chg > 1.0,
                 "narrower": chg is not None and chg < -1.0,
                 "flat": chg is not None and abs(chg) <= 1.0,
                 "usual": c["read"] == "usual",
                 "unusual": c["read"] == "unusual"}
        for w in (want,) if isinstance(want, str) else want:
            if not holds[w]:
                raise AssertionError(
                    f"{ev['id']}: the text says {key} is {w}, but the data "
                    f"says {c}. Rewrite the sentence, then update expect.")


def card_to_keep(ev, comps, from_cache):
    """None when the text fits the data. When it does not, a full build gets
    the last published card, so new data never holds back the other cards.
    --from-cache is run by whoever edits the text, so there it stops."""
    try:
        check_expect(ev, comps)
    except AssertionError as err:
        kept = None if from_cache else published_card(ev["id"])
        if kept is None:
            raise
        print(f"WARNING: card not updated, last published one kept. {err}",
              file=sys.stderr)
        return kept
    return None


SPREAD_NAMES = {
    "market": ("시장 전체", "Whole market"),
    "bank": ("상업은행채", "Commercial bank bonds"),
    "corp": ("일반회사채", "Regular corporates"),
    "reit": ("타리츠", "Other REITs"),
    "construct": ("건설업", "Construction"),
    "policy": ("정책금융채", "Policy bank bonds"),
    "sbs": ("SBS (언론사 피어)", "SBS (media peer)"),
}


def report_payload(ev, facts, comps):
    """Timeline, parties, spillover table, limits and watch list of a card."""
    rep = ev["report"]

    def pairs(items):
        return [{"text": ko.format_map(facts), "text_en": en.format_map(facts)}
                for ko, en in items]

    return {
        "timeline": [{"date": d, "text": ko, "text_en": en,
                      "urls": [ev["sources"][i]["url"] for i in srcs]}
                     for d, ko, en, *srcs in rep["timeline"]],
        "parties": [dict({k: v for k, v in p.items() if k != "issuer"},
                         last_bp=facts[p["issuer"] + "_last_bp"],
                         last_date=facts[p["issuer"] + "_last_date"],
                         last_from=facts[p["issuer"] + "_last_from"])
                    for p in rep["parties"]],
        "spread": [dict(comps[k], name=SPREAD_NAMES[k][0],
                        name_en=SPREAD_NAMES[k][1]) for k in rep["spread"]],
        "limits": pairs(rep["limits"]),
        "watch": pairs(rep["watch"]),
    }


def card_stats(ev, dates, series, comps):
    """The one-line market figures under the verdict, Korean and English."""
    a, b = event_span(ev, dates)
    m = comps["market"]
    n = len(dates[b:b + EVENT_DAYS])
    on = lambda d: series[d]["market"]
    if ev["window"] == "month":
        mid = median([on(d) for d in dates[a:b]])
        mo = int(ev["month"][4:])
        name = ("January February March April May June July August September "
                "October November December").split()[mo - 1]
        before, after = (f"{mo}월", name), (f"{mo}월", "")
        day = f"{mo}월 중 {mid}bp", f"during {name} {mid}bp"
    elif ev["window"] == "range":
        s0, s1 = ev["start_center"], ev["end_center"]
        lab = [f"{int(d[4:6])}/{int(d[6:])}" for d in (s0, s1)]
        before, after = (lab[0], lab[0]), (lab[1], " " + lab[1])
        day = (f"{lab[0]} 당일 {on(s0)}bp, {lab[1]} 당일 {on(s1)}bp",
               f"{lab[0]} itself {on(s0)}bp, {lab[1]} itself {on(s1)}bp")
    else:
        before, after = ("사건", ""), ("사건", "")
        day = (f"사건일 {on(dates[a])}bp", f"event day {on(dates[a])}bp") \
            if b > a else ("사건일 데이터 없음", "no data on the event day")
    ko = f"{before[0]} 전 20일 시장 중앙값 {m['pre']}bp"
    en = f"Market median, 20d before{' ' * bool(before[1])}{before[1]} {m['pre']}bp"
    if n:
        ko += f" → {after[0]} 후 {n}일 {m['post']}bp"
        en += f" → {n}d after{after[1]} {m['post']}bp"
    ko, en = f"{ko} ({day[0]})", f"{en} ({day[1]})"
    if not n:
        ko += f". 사건 후 거래일은 아직 없다 (데이터 마지막 거래일 {fmt(dates[-1])})"
        en += f". No trading days after it yet (data runs to {fmt(dates[-1])})"
    elif n < EVENT_DAYS:
        ko += ". 사건 후 20일이 쌓이기 전의 잠정치다"
        en += ". Provisional until 20 days after are on record"
    if m["share"] is not None:
        pct = round(m["share"] * 100)
        ko += (f". 사건과 상관없이 아무 날이나 비교해도 {pct}%는 "
               f"이만큼 이상 움직인다")
        en += (f". Placed on any other day, {pct}% of such comparisons move "
               f"at least this much")
    return ko, en


def intraday_payload(cfg, industry_fn):
    """Event-day intraday flow for the event page: the focus issuer(s) or
    group, plus peer companies (same industry group), from print-level
    trades cleaned exactly like the intraday page (build_intraday.load_day).

    Cumulative amounts use 10-minute bins (overview page, not the
    print-level intraday page). A focus with zero trades on the event day
    is a result, not a failure: the payload says so and the peer series
    still renders, so the contrast with a normally trading market is
    visible.
    """
    import build_intraday as bid

    out = {
        "date": fmt(cfg["date"]),
        "focus_label": cfg["focus_label"],
        "focus_label_en": cfg.get("focus_label_en", cfg["focus_label"]),
        "peer_label": cfg["peer_label"],
        "peer_label_en": cfg.get("peer_label_en", cfg["peer_label"]),
        "status": "ok",
    }
    if cfg.get("date_reason"):
        out["date_reason"] = cfg["date_reason"]
        out["date_reason_en"] = cfg.get("date_reason_en", cfg["date_reason"])
    df = bid.load_day(cfg["date"])
    if df is None:
        out["status"] = "no_data"
        return out
    df = df.copy()
    df["grp"] = df["issuer"].map(lambda i: group_of(i, industry_fn))
    focus_mask = df["issuer"].isin(cfg.get("focus_issuers", []))
    if cfg.get("focus_groups"):
        focus_mask = focus_mask | df["grp"].isin(cfg["focus_groups"])
    peer_mask = df["issuer"].isin(cfg.get("peer_issuers", []))
    if cfg.get("peer_groups"):
        peer_mask = peer_mask | df["grp"].isin(cfg["peer_groups"])
    peer_mask = peer_mask & ~focus_mask
    focus = df[focus_mask]
    peer = df[peer_mask]

    def bin_cum(sub):
        if not len(sub):
            return []
        bins = (sub["t_min"] // 10 * 10).astype(int)
        per_bin = sub.groupby(bins)["amt"].sum().sort_index()
        pts, run = [], 0.0
        for b, amt in per_bin.items():
            run += float(amt)
            pts.append([int(b), round(run / 10000.0, 2)])
        return pts

    hours = sorted(set(int(v // 60) for v in focus["t_min"])
                   | set(int(v // 60) for v in peer["t_min"]))

    def hourly(sub):
        vals = []
        for h in hours:
            g = sub[(sub["t_min"] >= h * 60) & (sub["t_min"] < (h + 1) * 60)]
            vals.append(round(float(g["amt"].sum()) / 10000.0, 2))
        return vals

    scatter = None
    if cfg.get("focus_issuers") and 0 < len(focus) <= 400:
        scatter = {
            "t": [round(float(v), 2) for v in focus["t_min"]],
            "y": [round(float(v), 3) for v in focus["yld"]],
            "s": [bid.marker_size(float(v)) for v in focus["amt"]],
            "amt": [round(float(v) / 10000.0, 2) for v in focus["amt"]],
            "text": [f"{b} {ts}" for b, ts in zip(focus["bond"], focus["time_str"])],
        }
    top_peers = [
        {"name": str(name), "n": int(n)}
        for name, n in peer["issuer"].value_counts().head(3).items()
    ]
    out.update({
        "focus_n": int(len(focus)),
        "focus_amt": round(float(focus["amt"].sum()) / 10000.0, 1),
        "peer_n": int(len(peer)),
        "peer_amt": round(float(peer["amt"].sum()) / 10000.0, 1),
        "market_n": int(len(df)),
        "top_peers": top_peers,
        "cum_focus": bin_cum(focus),
        "cum_peer": bin_cum(peer),
        "hourly": {"h": hours, "focus": hourly(focus), "peer": hourly(peer)},
        "scatter": scatter,
    })
    if not len(focus):
        out["status"] = "no_focus_trades"
    return out


def cached_intraday(ev):
    """The intraday block of the committed payload, with current labels."""
    with open(os.path.join(EVENTS_DATA_DIR, ev["id"] + ".json"),
              encoding="utf-8") as f:
        intra = json.load(f)["intraday"]
    for k in ("focus_label", "peer_label", "date_reason"):
        if k in ev["intraday"]:
            intra[k] = ev["intraday"][k]
            intra[k + "_en"] = ev["intraday"].get(k + "_en",
                                                  ev["intraday"][k])
    return intra


def replace_inline_events(path, events):
    """Swap only the inline event list of a built page, as
    publish_registered.py does, and leave the rest of the page alone."""
    with open(path, encoding="utf-8") as f:
        html = f.read()
    start = html.index("{", html.index("EVENTS_DATA = "))
    _, end = json.JSONDecoder().raw_decode(html, start)
    blob = json.dumps({"events": [event_meta(e) for e in events]},
                      ensure_ascii=False)
    with open(path, "w", encoding="utf-8") as f:
        f.write(html[:start] + blob + html[end:])


def main(from_cache=False):
    """from_cache rebuilds only the event cards from the committed caches,
    for text and layout edits on a machine without the trade files."""
    need_series = not from_cache and (
        _cache_stale(SERIES_PATH) or _groups_missing(SERIES_PATH))
    need_analysis = not from_cache and _cache_stale(ANALYSIS_PATH)
    df = load_frames() if (need_series or need_analysis) else None
    if need_series:
        series = compute_series(df)
        json.dump(series, open(SERIES_PATH, "w"))
        print("computed series:", len(series), "days")
    else:
        series = json.load(open(SERIES_PATH))
        print("loaded cached series:", len(series), "days")
    if need_analysis:
        analysis = compute_analysis(df, series)
        json.dump(analysis, open(ANALYSIS_PATH, "w"), ensure_ascii=False)
        print("computed analysis payload:", len(analysis["issuers"]),
              "issuers,", len(analysis["dates"]), "days")
    else:
        analysis = json.load(open(ANALYSIS_PATH))
        print("loaded cached analysis payload:", len(analysis["issuers"]),
              "issuers")
    dates = sorted(series.keys())
    if not from_cache:
        build_intraday_months(dates)
    out_events = []
    for ev in EVENTS:
        a, b = event_span(ev, dates)
        w0 = max(0, a - CHART_DAYS)
        if ev["window"] == "month":
            w0 = next(i for i, d in enumerate(dates) if d >= "20260101")
        w1 = min(len(dates), b + CHART_DAYS)
        win = dates[w0:w1]
        facts, comps, lines = card_facts(ev, dates, series, analysis)
        ev = fit_text(ev, facts)
        kept = card_to_keep(ev, comps, from_cache)
        if kept:
            out_events.append(kept)
            continue
        txt = lambda v: v.format_map(facts)
        markers = ev.get("markers")
        if markers is None:
            markers = [{"date": h, "label": "인상", "color": "#dc2626"}
                       for h in ("2026-07-16", "2026-08-27")
                       if h.replace("-", "") in win]
            if ev["window"] == "around":
                markers.insert(0, {"date": fmt(ev["center"]), "label": "사건",
                                   "color": "#dc2626"})
        markers = [dict(m, label_en=MARKER_LABEL_EN.get(m["label"], m["label"]))
                   for m in markers]
        stats, stats_en = card_stats(ev, dates, series, comps)
        print(f"{ev['id']}: win {win[0]}..{win[-1]} ({len(win)}d) "
              f"markers={[m['date'] for m in markers]}")
        for k, c in comps.items():
            print(f"  {k}: {c}")
        cdates, cseries = break_gaps(
            win, {k: [series[d].get(k) for d in win]
                  for k in ("market", "ktb", "bank", "corp")})
        out = {
            "id": ev["id"], "title": ev["title"],
            "title_en": ev.get("title_en", ev["title"]),
            "date_label": ev["date_label"],
            "date_label_en": ev.get("date_label_en", ev["date_label"]),
            "topic": ev["topic"],
            "topic_en": ev.get("topic_en", ev["topic"]),
            "sources": ev["sources"], "verdict": txt(ev["verdict_qual"]),
            "verdict_en": txt(ev.get("verdict_en", ev["verdict_qual"])),
            "stats": stats, "stats_en": stats_en,
            "dates": [fmt(d) for d in cdates],
            "series": cseries,
            "markers": markers,
        }
        for k in ("chart_title", "chart_desc", "note"):
            if ev.get(k):
                out[k] = txt(ev[k])
                out[k + "_en"] = txt(ev.get(k + "_en", ev[k]))
        if "report" in ev:
            out["report"] = report_payload(ev, facts, comps)
        if "extra_keys" in ev:
            e0 = dates.index(next(d for d in dates if d >= ev["extra_from"])) \
                if "extra_from" in ev else w0
            edates, eseries = break_gaps(dates[e0:w1], {
                k: lines[k][e0:w1] if k in lines
                else [series[d].get(k) for d in dates[e0:w1]]
                for k in ev["extra_keys"] + ["market"]})
            out["extra"] = {
                "title": ev["extra_title"], "desc": txt(ev["extra_desc"]),
                "title_en": ev.get("extra_title_en", ev["extra_title"]),
                "desc_en": txt(ev.get("extra_desc_en", ev["extra_desc"])),
                "dates": [fmt(d) for d in edates],
                "series": eseries,
                "keys": ev["extra_keys"],
                "markers": [dict(m, label_en=MARKER_LABEL_EN.get(
                    m["label"], m["label"]))
                    for m in ev.get("extra_markers", [])],
            }
        if "intraday" in ev:
            sys.path.insert(0, DATA)
            if from_cache:
                intra = cached_intraday(ev)
            else:
                import build_issuers as bi
                intra = intraday_payload(ev["intraday"], bi.industry_of)
            out["intraday"] = intra
            print(f"  intraday {intra['date']}: status={intra['status']} "
                  f"focus={intra.get('focus_n')} peer={intra.get('peer_n')} "
                  f"market={intra.get('market_n')}")
        out_events.append(out)
    reg_path = os.path.join(DATA, "registered_events.json")
    if os.path.exists(reg_path):
        seen_ids = {e["id"] for e in out_events}
        for e in json.load(open(reg_path, encoding="utf-8")):
            if e["id"] not in seen_ids:
                out_events.append(e)
                print("registered event merged:", e["id"])
    write_event_files(out_events)
    if from_cache:
        replace_inline_events(
            os.path.join(DATA, "github_pages", "index.html"), out_events)
        print("rebuilt event cards from the committed caches")
        return
    tpl = open(os.path.join(MONTHLY_DIR, "template.html"), encoding="utf-8").read()
    payload = json.dumps({"events": [event_meta(e) for e in out_events]},
                         ensure_ascii=False)
    assert "/*EVENTS_JSON*/" in tpl
    html = tpl.replace("/*EVENTS_JSON*/", payload)
    assert "EVENTS_JSON" not in html
    assert "/*ANALYSIS_JSON*/" in html
    html = html.replace("/*ANALYSIS_JSON*/", "null")
    assert "ANALYSIS_JSON" not in html
    analysis = _json_clean(analysis)
    index = {
        "dates": analysis["dates"],
        "groups": analysis["groups"],
        "issuers": {},
    }
    os.makedirs(ISSUER_DIR, exist_ok=True)
    stale = {f for f in os.listdir(ISSUER_DIR) if f.endswith(".json")}
    for i, (name, ent) in enumerate(analysis["issuers"].items()):
        index["issuers"][name] = {"g": ent.get("g"), "i": i}
        fn = f"{i}.json"
        stale.discard(fn)
        with open(os.path.join(ISSUER_DIR, fn), "w", encoding="utf-8") as f:
            json.dump({"s": ent.get("s")}, f, ensure_ascii=False,
                      allow_nan=False)
    for fn in stale:
        os.remove(os.path.join(ISSUER_DIR, fn))
    with open(ANALYSIS_INDEX_OUT, "w", encoding="utf-8") as f:
        json.dump(index, f, ensure_ascii=False, allow_nan=False)
    print("wrote analysis-index.json", os.path.getsize(ANALYSIS_INDEX_OUT),
          "bytes and", len(index["issuers"]), "issuer files")
    nav = open(os.path.join(DATA, "github_pages", "nav_fragment.html"), encoding="utf-8").read()
    assert "<!--NAV-->" in html
    html = html.replace("<!--NAV-->", nav)
    # The events page is the site main page. It is served only from the
    # root index, with no event pre-selected on load.
    root_path = os.path.join(DATA, "github_pages", "index.html")
    with open(root_path, "w", encoding="utf-8") as f:
        f.write(html)
    print("wrote root index.html", len(html.encode("utf-8")), "bytes")


# ---------------------------------------------------------------------------
# On-demand intraday data for analyzed links: one JSON per month, served
# under github_pages/intraday-data/. The browser builds the same payload
# shape as intraday_payload() from these aggregates, so any (date, issuer)
# pair inside the trade coverage gets an intraday section without the
# standalone fixed-event page. Amounts are 억원, bins are 10-minute starts
# in minutes from midnight, matching intraday_payload's bin_cum output.
INTRA_DIR = os.path.join(DATA, "github_pages", "intraday-data")
INTRA_CACHE_DIR = os.path.join(MONTHLY_DIR, "intraday_cache")


def _intra_month_fp(ym):
    import hashlib

    parts = []
    for f in sorted(glob.glob(os.path.join(
            DATA, f"result_today_{ym}*.xlsx.parquet"))):
        st = os.stat(f)
        parts.append(f"{os.path.basename(f)}:{st.st_size}:{int(st.st_mtime)}")
    bid_path = os.path.join(DATA, "build_intraday.py")
    if os.path.exists(bid_path):
        parts.append(f"build_intraday.py:{int(os.path.getmtime(bid_path))}")
    return hashlib.md5("|".join(parts).encode()).hexdigest()


def _intra_day(d, bid, bi):
    df = bid.load_day(d)
    if df is None:
        return None
    df = df.copy()
    df["grp"] = df["issuer"].map(lambda i: group_of(i, bi.industry_of))
    df["bin"] = (df["t_min"] // 10 * 10).astype(int)
    day = {"mn": int(len(df)), "g": {}, "i": {}}

    def grp_key(v):
        if v is None or v != v:
            return None
        return str(v)

    for grp, gdf in df.groupby("grp", dropna=False):
        grp = grp_key(grp)
        if grp is None:
            continue
        per_bin = gdf.groupby("bin")["amt"].sum().sort_index()
        flat, run = [], 0.0
        for b, amt in per_bin.items():
            run += float(amt)
            flat += [int(b), round(run / 10000.0, 2)]
        day["g"][grp] = flat
    for name, idf in df.groupby("issuer"):
        flat = []
        for b, a in idf.groupby("bin")["amt"].sum().sort_index().items():
            flat += [int(b), round(float(a) / 10000.0, 2)]
        day["i"][str(name)] = {
            "g": grp_key(idf["grp"].iloc[0]), "b": flat,
            "n": int(len(idf)),
            "a": round(float(idf["amt"].sum()) / 10000.0, 1),
        }
    return day


def build_intraday_months(dates):
    """dates: sorted YYYYMMDD trading days of the daily axis.

    Served shape per day: {"mn": market trades, "g": {grp: flat
    [binMin, cumEok, ...]}, "i": {issuer: {"g": grp, "b": flat
    [binMin, amtEok, ...], "n": trades, "a": amount 억원}}}. Hourly
    totals are derived client-side by summing the 10-minute bins.

    Each month is cached separately under intraday_cache/ with a
    fingerprint of its source files, so a rebuild recomputes only the
    months whose trades changed.
    """
    import build_intraday as bid
    import build_issuers as bi

    os.makedirs(INTRA_CACHE_DIR, exist_ok=True)
    months = {}
    by_month = {}
    for d in dates:
        by_month.setdefault(d[:6], []).append(d)
    for ym, mdays in sorted(by_month.items()):
        fp = _intra_month_fp(ym)
        cp = os.path.join(INTRA_CACHE_DIR, ym + ".json")
        cached = None
        if os.path.exists(cp):
            try:
                blob = json.load(open(cp))
                if blob.get("fp") == fp:
                    cached = blob["days"]
            except Exception:
                cached = None
        if cached is not None:
            months[ym] = cached
            print(f"  intraday {ym}: cached, {len(cached)} days")
            continue
        days = {}
        for d in mdays:
            day = _intra_day(d, bid, bi)
            if day is not None:
                days[d] = day
        months[ym] = days
        json.dump({"fp": fp, "days": days}, open(cp, "w"),
                  ensure_ascii=False, allow_nan=False)
        print(f"  intraday {ym}: computed, {len(days)} days")
    os.makedirs(INTRA_DIR, exist_ok=True)
    total = 0
    for ym, days in sorted(months.items()):
        path = os.path.join(INTRA_DIR, ym + ".json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(days, f, ensure_ascii=False, allow_nan=False)
        total += os.path.getsize(path)
        print(f"  wrote intraday-data/{ym}.json "
              f"{os.path.getsize(path)} bytes, {len(days)} days")
    print("intraday data total:", total, "bytes")
    return months


if __name__ == "__main__":
    main(from_cache="--from-cache" in sys.argv[1:])
