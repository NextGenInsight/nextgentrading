"""Public schema. Never include customer data in this module."""

import json
import sys

# key, default, minimum, maximum, bilingual label, bilingual help
spec = [
    (
        "trade",
        "N",
        0,
        0,
        "Trading Enabled / 자동매매 사용",
        "Y permits orders only when locally armed. / 로컬 주문 승인도 있어야 주문합니다.",
    ),
    (
        "pause",
        "Y",
        0,
        0,
        "Pause Buying / 매수 중지",
        "Y blocks new buys. Pending orders remain open. / Y면 신규 매수를 막고 기존 주문은 유지합니다.",
    ),
    (
        "sell",
        "Y",
        0,
        0,
        "Allow Selling / 매도 허용",
        "Y allows eligible exits even while buying is paused. / 매수 중지 중에도 조건 충족 시 매도합니다.",
    ),
    (
        "cap",
        10000,
        1,
        10000000,
        "Purchase Limit / 총 매입 한도",
        "USD cost across all holdings including the proposed buy. / 신규 매수 예상액과 보유 원가를 합산합니다.",
    ),
    (
        "buffer",
        5,
        0,
        100,
        "Buy Buffer (%) / 매수 여유율",
        "5 means 5% extra for the new purchase estimate. / 5 입력 시 예상 매입액에 5%를 더합니다.",
    ),
    (
        "fee",
        2,
        0,
        1000,
        "Estimated Fee ($) / 예상 수수료",
        "USD per order for entry and exit estimates. / 매수와 매도 각각 한 건의 예상 비용입니다.",
    ),
    (
        "tolerance",
        0.1,
        0,
        5,
        "Rebound Band (%) / 반등 허용폭",
        "0.1 allows a close 0.1% below the prior high. / 직전 고가 대비 종가의 허용 하락률입니다.",
    ),
    (
        "lower",
        "Y",
        0,
        0,
        "Lower Low / 더 낮은 저점 필요",
        "With holdings, require a lower entry low after reset. / 보유 중 초기화 후 직전 매수 저점보다 낮아야 합니다.",
    ),
    (
        "follow",
        "Y",
        0,
        0,
        "Add Shares / 추가 매수 허용",
        "Allow another buy before a sale or session reset. / 매도 또는 다음 거래일 전에 추가 매수를 허용합니다.",
    ),
    (
        "drop",
        0.5,
        0.01,
        50,
        "Follow-up Drop (%) / 추가 매수 하락률",
        "From the latest buy fill average. Enter 0.5 for 0.5%. / 직전 매수 평균 체결가 기준입니다. 0.5는 0.5%입니다.",
    ),
    (
        "limit",
        2,
        1,
        50,
        "Buy Streak / 연속 매수 한도",
        "Count filled orders per symbol since last sale today. / 당일 마지막 매도 이후 종목별 체결 주문 수입니다.",
    ),
    (
        "higher",
        "Y",
        0,
        0,
        "Higher Sale / 직전 매도가 초과",
        "Bid must exceed the previous sale average. / 매수호가가 직전 매도 평균가보다 높아야 합니다.",
    ),
    (
        "loss",
        0,
        0,
        1000000,
        "Daily Loss ($) / 일일 손실 한도",
        "Block buys at this daily equity loss. Zero blocks buys. / 당일 관측 기준 자산 감소 한도입니다. 0이면 매수 차단.",
    ),
    (
        "orders",
        0,
        0,
        10000,
        "Daily Entries / 일일 매수 주문 한도",
        "Count buy attempts across all symbols. Zero blocks buys. / 전체 종목 매수 시도 수입니다. 0이면 매수 차단.",
    ),
    (
        "exposure",
        0,
        0,
        10000000,
        "Symbol Limit ($) / 종목별 매입 한도",
        "Maximum cost per symbol. Zero blocks buys. / 종목별 최대 원가입니다. 0이면 매수 차단.",
    ),
    (
        "days",
        10,
        1,
        90,
        "Log Days / 로그 표시 일수",
        "Recent decisions in Sheets. SQLite keeps all records. / 시트 표시 기간입니다. 원본은 계속 보관합니다.",
    ),
]
master = [
    (
        "Enabled / 사용",
        "Y enables this row. N keeps holdings visible without trading. / N이면 보유분을 표시하고 자동 주문을 중지합니다.",
    ),
    (
        "Symbol / 종목",
        "One unique US stock ticker per row, e.g. ABC. / 행마다 미국 주식 티커를 대문자로 한 번만 입력합니다.",
    ),
    (
        "Buy Qty / 매수 수량",
        "Whole shares per buy. / 한 번에 매수할 정수 주식 수입니다.",
    ),
    (
        "Sell Qty / 매도 수량",
        "Limited to remaining shares. / 보유 수량 이내에서만 매도합니다.",
    ),
    (
        "Net Target ($) / 목표 순익",
        "USD for the entire exit lot after fees, not per share. / 주당이 아닌 매도 한 묶음의 비용 차감 후 목표입니다.",
    ),
    (
        "Max Shares / 최대 보유",
        "Required for enabled symbols. / 사용 전 종목별 최대 보유 수량을 입력합니다.",
    ),
    (
        "Strategy / 전략",
        "Rebound uses four completed five-minute bars. / 완성된 5분봉 네 개로 반등을 판단합니다.",
    ),
]
headers = {
    "Dashboard": "Monitor / 운영 현황|Latest / 최근 상태|Control / 설정|Requested / 요청값",
    "Portfolio": "Symbol / 종목|Shares / 보유수량|Cost USD / 원가|Bid / 매수호가|Value USD / 평가액|Unrealized / 미실현|Next bid ≥ / 목표호가|Add at ≤ / 추가매수선|Streak / 연속횟수|Reason / 사유",
    "Master": "|".join(t[0] for t in master),
    "Rules": "Setting / 설정|Value / 입력값|How it works / 작동 방식|Key / 식별자",
    "Performance": "Period ET / 기간|Net realized USD / 실현순익|Fees USD / 수수료|Sales / 매도건수|Win % / 승률|Unrealized USD / 미실현|Max drawdown % / 최대낙폭",
    "Daily": "Day ET / 거래일|Symbol / 종목|Bought / 매수량|Sold / 매도량|Fees USD / 수수료|Realized USD / 실현손익|Shares / 보유량|Unrealized USD / 미실현|Value USD / 평가액|Status / 상태|Equity USD / 계좌자산",
    "Decision Log": "Time ET / 확인시각|Symbol / 종목|Close / 종가|Bid / 매수호가|Shares / 보유량|Action / 판단|Reason / 사유|Rule version / 설정버전|Decision ID / 판단ID|Net estimate / 예상순익|Bar ET / 봉마감",
    "Orders": "Time ET / 시각|Symbol / 종목|Side / 방향|Quantity / 수량|Order state / 주문상태|Decision ID / 판단ID|Broker ID / 주문ID|Version / 버전",
    "Fills": "Time ET / 시각|Symbol / 종목|Side / 방향|Quantity / 수량|Price USD / 체결가|Fee USD / 수수료|Net realized / 실현순익|Execution ID / 체결ID|Decision ID / 판단ID|Version / 버전",
    "System Log": "Time ET / 시각|Event / 구분|Details / 상세내용",
    "Rule Test": "Case / 조건|Expected / 예상|Actual / 실제|Result / 결과|Version / 버전",
    "Change History": "Time ET / 시각|Version / 버전|Key / 항목|Before / 변경전|After / 변경후|Status / 상태",
    "Getting Started": "Step / 순서|Instructions / 준비 사항",
    "Troubleshooting": "Alert / 경고|Resolution / 조치",
}
start = [
    [
        "01   Environment / 환경",
        "Use a separate Google Sheet, local folder and IBKR account for each environment. / 환경마다 시트와 저장 폴더, IBKR 계좌를 분리합니다.",
    ],
    [
        "02   Software / 프로그램",
        "Install Python and dependencies from the repository. Keep TWS or Gateway connected. / 저장소 안내에 따라 설치하고 TWS 또는 Gateway 연결을 유지합니다.",
    ],
    [
        "03   Google / 구글",
        "Share this file only with your dedicated service account as editor. Keep secrets outside Sheets. / 전용 서비스 계정에만 편집 권한을 주고 인증키는 시트 밖에 둡니다.",
    ],
    [
        "04   Data / 시세",
        "Verify live US API quotes, bid and ask, and regular hours. / 미국 주식 API 실시간 호가와 정규장 시간을 확인합니다.",
    ],
    [
        "05   Limits / 한도",
        "Set position, daily loss, order and exposure limits. Zero disables buying. / 보유 수량·손실·주문 수·종목 한도를 설정합니다. 0이면 매수가 차단됩니다.",
    ],
    [
        "06   Test / 테스트",
        "Run tests and observe PAPER first. Never run two writers on one account. / 모의 검증부터 시작하고 계좌당 한 프로그램만 주문하도록 합니다.",
    ],
    [
        "07   Review / 확인",
        "Check Dashboard time and applied version. A saved cell is a request until read. / 대시보드의 갱신 시각과 적용 버전을 확인합니다.",
    ],
    [
        "08   Pause / 중지",
        "Rules B4 = Y pauses buys after refresh. Check open orders separately in TWS. / B4에 Y 입력 후 반영 여부와 기존 주문을 별도로 확인합니다.",
    ],
    [
        "09   Risk / 위험",
        "Market orders may fill beyond estimates. No automatic stop loss. / 시장가 체결액은 예상과 다를 수 있으며 자동 손절은 없습니다.",
    ],
]
trouble = [
    [
        "CONFIG",
        "Check values, headers, duplicate tickers and positive quantities. / 입력값·제목·중복 종목·수량을 확인합니다.",
    ],
    [
        "ACCOUNT",
        "Check the local account and environment. Do not bypass this check. / 계좌와 실행 환경이 일치하는지 확인합니다.",
    ],
    [
        "RECONCILE",
        "Compare TWS positions and executions with the local journal. Keep orders off. / 주문을 멈추고 증권사 잔고 및 체결을 원장과 대조합니다.",
    ],
    [
        "PENDING",
        "Inspect open or partially filled orders before resuming. / 미체결과 부분 체결을 확인합니다.",
    ],
    [
        "DATA",
        "Verify API subscription, clock and fresh bid/ask. / API 구독·시계·실시간 호가를 확인합니다.",
    ],
    [
        "SYNC",
        "Check permissions and network. A stale dashboard cannot confirm a pause. / 권한과 연결을 확인합니다. 갱신이 멈춘 화면은 중지 확인용으로 사용할 수 없습니다.",
    ],
]


guide_headers = {
    "Master Guide": "Field / 항목|Input guide / 입력 안내",
    "Rules Guide": "Rule / 규칙|Requested / 요청값|Meaning / 설명|Allowed / 범위",
}


def guides():
    data = {k: [[k], v.split("|")] for k, v in guide_headers.items()}
    for i, (k, v, a, b, label, helptext) in enumerate(spec, 3):
        data["Rules Guide"].append(
            [
                label,
                f"=Rules!B{i}",
                helptext,
                "Y / N" if isinstance(v, str) else f"{a} – {b}",
            ]
        )
    data["Rules Guide"] += [
        [
            "Entry / 첫 매수",
            "",
            "Lows A > B > C and D ≥ C. D must close above C close and within the high band or higher. / 저점이 세 번 낮아진 뒤 네 번째 저점이 유지되고 종가가 직전 종가를 넘어 고가 허용선 이상이어야 합니다.",
            "5 min",
        ],
        [
            "Exit / 매도",
            "",
            "Sell first when bid × shares less estimated fees and FIFO cost meets target. / 매수호가 기준 비용과 선입선출 원가 차감 후 목표를 충족하면 매도 우선입니다.",
            "USD",
        ],
        [
            "Session / 거래 시간",
            "",
            "Regular US hours. Positions carry overnight. Streak resets on sale or new day. / 미국 정규장만 거래하며 잔량은 이월하고 매도나 날짜 변경 시 연속 횟수를 초기화합니다.",
            "ET",
        ],
    ]
    data["Master Guide"] += master
    return data


def rows(env):
    data = {
        k: [["NEXTGEN    /    " + env + "    •    " + k], v.split("|")]
        for k, v in headers.items()
    }
    for i, (k, v, a, b, label, helptext) in enumerate(spec, 3):
        data["Rules"].append([label, v, helptext, k])
    data["Getting Started"] += start
    data["Troubleshooting"] += trouble
    for i, label in enumerate(
        [
            "Engine / 실행 상태",
            "Last check ET / 확인 시각",
            "Version / 적용 버전",
            "Buying / 신규 매수",
            "Equity USD / 계좌 평가액",
            "Cash USD / 현금",
            "Open orders / 미체결",
            "Market / 장 상태",
            "Data / 시세",
            "Today realized / 오늘 실현",
            "Unrealized / 미실현",
            "Cost USD / 매입 원가",
        ]
    ):
        data["Dashboard"].append(
            [label, "OFFLINE" if not i else "—", spec[i][4], f"=Rules!B{i + 3}"]
        )
    return data


if __name__ == "__main__":
    print(json.dumps(rows(sys.argv[1]), ensure_ascii=False))
