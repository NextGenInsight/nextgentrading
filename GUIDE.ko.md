# NextGen Trading Engine V2 설치와 운영

**모의매매를 돌리려면 IBKR 컴퓨터용 앱, 구글 시트, Python을 실행할 컴퓨터가 필요합니다.** 구글 시트에서 매매 조건을 바꾸면 컴퓨터의 Python 프로그램이 설정을 읽고 같은 컴퓨터에 로그인된 IBKR 앱에서 시세와 계좌 정보를 확인합니다.

## 설치 전 준비물

| 준비물 | 준비 방법 |
|---|---|
| 컴퓨터 | macOS 또는 Linux, Python 3.11~3.14, Git, 인터넷 연결이 필요합니다. 거래 중에는 컴퓨터가 잠들지 않게 하고 Python 프로그램을 계속 실행합니다. |
| 구글 계정과 구글 시트 | 브라우저에서 [구글 시트](https://sheets.google.com/)를 열어 모의용 PAPER와 실전용 LIVE 문서를 각각 만듭니다. 설정이 끝나면 브라우저는 닫아도 됩니다. |
| 구글 시트 접속 권한 | Google Cloud에서 프로그램용 계정인 ‘서비스 계정’을 만듭니다. Python이 이 계정으로 두 문서의 설정을 읽고 거래 기록을 씁니다. |
| IBKR 모의계좌와 컴퓨터용 앱 | 보유 주식과 미체결 주문이 없는 모의계좌를 준비합니다. [Trader Workstation(TWS)](https://www.interactivebrokers.com/en/trading/tws.php) 또는 [IB Gateway](https://www.interactivebrokers.com/en/trading/ibgateway-latest.php?p=stable) 중 하나를 설치합니다. 휴대폰 앱만으로는 연결할 수 없습니다. |
| 미국 주식 실시간 시세 | GitHub 공개 버전은 모의매매 신호를 계산할 때도 API를 통해 실시간 매수·매도 호가를 받아야 합니다. 별도 유료 구독이 필요할 수 있습니다. [IBKR 시세 권한 안내](https://www.interactivebrokers.com/docs/market-data/tws-data-vs-api-data) |

처음에는 자동 주문을 꺼 두세요. 1단계는 계정 없이, 2단계는 구글 계정만으로 진행할 수 있습니다. 3단계까지 실전계좌 로그인은 필요 없습니다.

## 1. 프로그램 설치와 자체 테스트

터미널에서 다음 명령을 실행합니다. ZIP 파일을 내려받았다면 압축을 푼 폴더에서 터미널을 열고 `python3` 줄부터 시작합니다. 이후 단계도 같은 터미널에서 진행하세요.

```sh
git clone https://github.com/NextGenInsight/nextgentrading.git
cd nextgentrading
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v
```

마지막에 `OK`가 표시되면 자체 테스트가 통과한 것입니다. 아직 증권사 연결은 확인하지 않은 상태입니다.

## 2. 구글 시트 두 개 연결

1. Google Cloud 프로젝트에서 [Google Sheets API를 켭니다](https://developers.google.com/workspace/guides/enable-apis?hl=ko).
2. [서비스 계정과 JSON 키를 만듭니다](https://developers.google.com/workspace/guides/create-credentials?hl=ko). 키는 프로그램이 로그인할 때 사용하는 비밀 파일입니다. 아래 예시 경로에 본인만 읽을 수 있도록 보관하고, 구글 시트나 GitHub에 올리지 마세요.
3. 빈 구글 시트 문서 두 개를 만들고 각각 PAPER와 LIVE로 이름을 정합니다. 각 문서의 **공유** 버튼을 눌러 서비스 계정 이메일에 **편집자** 권한을 주세요. 문서 편집자는 매매 조건을 바꿀 수 있으므로 일반 액세스는 제한된 상태로 둡니다.
4. 각 문서 주소에서 `/d/`와 `/edit` 사이의 문자열을 복사합니다. 아래 두 ID를 각각 바꾸고 JSON 파일 경로도 실제 위치에 맞춥니다.

```sh
export GOOGLE_APPLICATION_CREDENTIALS="$HOME/.config/nextgen/service-account.json"
export PAPER_SHEET='모의용-문서-ID'
export LIVE_SHEET='실전용-문서-ID'
python main.py PAPER init
python main.py LIVE init
python main.py PAPER test
python main.py LIVE test
```

`init`은 빈 탭 하나만 있는 새 문서에 한 번만 실행합니다. 기존 V2 문서는 `init` 두 줄을 건너뜁니다. 각 문서에 탭 14개가 생기고 Rule Test 결과가 모두 `PASS`인지 확인합니다. 입력 안내는 Master의 I열과 Rules의 F열부터 보입니다.

선택 사항으로 각 문서에서 **확장 프로그램 → Apps Script**를 열어 [Menu.gs](Menu.gs)를 붙여 넣고 저장한 뒤 문서를 새로고침하면 중지 메뉴가 추가됩니다.

## 3. IBKR 모의계좌에 주문 없이 연결

1. TWS 또는 IB Gateway에서 **Paper Trading**으로 로그인하고 앱을 켜 둡니다. 같은 계좌에서 다른 자동매매 프로그램을 동시에 실행하지 마세요. 이 버전은 USD 또는 EUR 기준 계좌 보고와 USD 자금와 미국 주식 거래 권한을 전제로 합니다.
2. TWS에서는 **Global Configuration → API → Settings**로 이동합니다. 소켓 연결을 켜고 같은 컴퓨터에서만 접속하도록 제한합니다. 첫 점검은 읽기 전용인 **Read-Only API**를 켠 채 진행합니다. [IBKR 연결 설정](https://www.interactivebrokers.com/docs/tws-api/doc/api-settings)
3. 아래 계좌번호와 포트를 앱에 표시된 모의계좌 번호와 **Socket port** 값으로 바꿉니다. TWS 모의계좌의 기본 포트는 `7497`입니다. Gateway를 사용하면 해당 앱의 설정값을 확인하세요. [IBKR 포트 안내](https://www.interactivebrokers.com/support/faq/content/api-connect-paper-trading-account-29950139)

```sh
export PAPER_ACCOUNT='DU로-시작하는-모의계좌-번호'
export IB_PORT='모의앱의-포트-번호'
export IB_CLIENT=72
python main.py PAPER run --once
```

PAPER 문서의 Dashboard에서 B3이 `MONITOR`이고 B4의 확인 시각이 갱신됐는지 확인합니다. `BLOCKED`가 뜨면 Troubleshooting 탭에서 원인을 확인하세요. 연결을 확인한 뒤 `python main.py PAPER run`으로 조회를 계속하고 `Ctrl+C`로 종료합니다. 이 두 명령은 주문을 보내지 않습니다. 시세는 Master에 종목을 등록하고 정규장 중에 별도로 확인합니다.

## 시트에서 변경할 곳

| 위치 | 입력 방법 |
|---|---|
| Master 3~22행 | 종목마다 한 행을 사용합니다. 사용 여부, 티커, 매수량, 최대 매도량, 주문당 목표 순익, 최대 보유량, Rebound 순입니다. |
| Rules B3 | N이면 매수와 매도 모두 중지합니다. Y여도 로컬 주문 승인 없이는 전송하지 않습니다. |
| Rules B4 | Y면 신규 매수 중지, N이면 다른 조건이 맞을 때 매수 허용입니다. |
| Rules B5 | Y면 매도 허용입니다. 매수 중지와 별개입니다. |
| Rules B6:B8 | 합산 매입 한도, 신규 매입 여유율, 주문당 예상 수수료입니다. |
| Rules B9:B14 | 반등 허용폭, 이전 저점 조건, 추가 매수, 하락률, 연속 횟수, 이전 매도가 조건입니다. 0.5는 0.5%입니다. |
| Rules B15:B17 | 일일 계좌자산 감소 한도, 매수 시도 횟수, 종목별 원가 한도입니다. 어느 하나라도 0이면 신규 매수가 차단됩니다. |
| Rules B18 | 판단 기록의 시트 표시 일수입니다. 전체 기록은 로컬에 남습니다. |

수식 대신 값을 입력합니다. 여러 항목을 변경할 때는 B3을 N으로 두고 적용을 확인한 뒤 수정합니다. 프로그램이 정상 작동하면 재부팅 없이 다음 확인 때 반영합니다. 확인 사이 대기는 최대 25초이며 통신 시간은 별도입니다. 주문 직전에도 설정을 다시 확인합니다. 마지막 확인과 전송 사이의 변경은 해당 주문에 반영되지 않을 수 있습니다.

Dashboard B4에서 최근 확인 시각, B5에서 버전, B6에서 매수 상태를 확인합니다. 화면 갱신이 멈추면 적용 여부를 단정할 수 없습니다. 긴급한 경우 프로그램을 멈추고 TWS에서 미체결 주문을 직접 확인합니다. 중지는 기존 주문을 취소하거나 보유 주식을 청산하지 않습니다.

## 검증과 이전

Rule Test는 고정된 예시로 계산 경계를 검증합니다. 수익성이나 계좌 연결을 검증하지 않습니다. Decision Log의 SIM은 미전송 판단입니다. 실제 비용과 주문 상태는 TWS와 대조합니다. 모의 검증 뒤 실전 프로그램을 멈추고 B3=N에서 README의 compare와 promote를 사용합니다. 매매 조건 여섯 개만 선택적으로 이전하며 계좌, 수량, 한도, 수수료, 주문 권한은 유지합니다.

실전 계좌와 모의계좌의 원장은 각각 사용자 홈의 .nextgentrading 아래 분리됩니다. 프로그램을 종료한 뒤 전체 폴더를 백업합니다. 미확정 주문은 자동 재전송하지 않습니다. 잔고·수수료·체결이 맞지 않으면 원장을 지우지 말고 증권사 내역과 대조합니다. 매수는 결정 당시 매도호가 이하, 매도는 매수호가 이상의 지정가만 사용합니다. 매수 잔량은 당일 정규장 마감에 만료되며 매도 잔량은 다음 거래일 정규장 마감까지 유지됩니다. 주말과 휴장일은 건너뛰고 조기 폐장 시각을 적용합니다. 미체결 주문이 있는 종목은 새 주문을 내지 않습니다. 부분체결 및 수수료로 목표 순익과 차이가 생길 수 있으며 자동 손절은 없습니다.

기존 시트는 거래를 끈 상태에서 Master D2를 `Sell Cap / 최대 매도량`으로 변경합니다. 매수 수수료를 포함한 가중평균 원가로 목표 순익을 달성하는 최소 수량을 계산합니다. 매도 수수료를 반영하며 보유량과 D열 한도를 넘지 않습니다. 실현손익 장부는 선입선출 기준입니다. 신규 LIVE 한도 승인 시 목표액은 Master를 따르며 이전 승인은 기존 하한이 유지됩니다.

## 실전 설정 감시와 연결 점검

- 두 문서 ID와 Google 인증 경로를 지정한 후 `python live_control.py`를 실행하면 시트 설정을 읽고 대시보드를 갱신합니다. 기본 실행은 증권사에 연결하지 않으며 시트에서 Y로 바꿔도 주문을 전송하지 않습니다.
- 실전계좌와 접속 포트를 LIVE_ACCOUNT, IB_PORT로 지정하고 `python preflight.py`를 실행하면 계좌 일치 여부, 보유 종목 수, 미체결 주문 수와 시세를 조회합니다. 주문은 보내지 않습니다. 시세 조회만으로 주문 권한을 확인할 수는 없습니다.
- 주문 권한을 별도로 부여한 실전 프로그램도 PAPER B3이 N인지 전송 직전에 확인합니다. 모의 시트를 읽지 못하거나 사용자 홈의 .nextgentrading/LIVE/STOP 파일이 있으면 새 실전 주문을 차단합니다. 기존 주문은 취소되지 않습니다.
- 실전 운영 중에는 PAPER B3을 N으로 유지하세요. 실전에서 매수만 멈추려면 LIVE B4를 Y로 설정합니다. LIVE B5가 Y이면 조건을 충족하는 매도는 허용됩니다. 감시와 주문 실행은 같은 원장과 잠금을 사용하므로 동시에 실행하지 않습니다.

## 지정가와 복구

주문 권한으로 실행할 때 `register-primary`가 없으면 단일 컴퓨터에서만 주문한다는 점을 확인한 후 환경변수 `ACK_SINGLE_HOST=YES`를 설정합니다. 없으면 즉시 종료합니다. 이 확인은 `--arm`이나 PAPER 연동 확인을 대체하지 않습니다. 주문 중지 파일은 `~/.nextgentrading/<ENV>/STOP` 하나입니다. `<ENV>`는 `PAPER` 또는 `LIVE`입니다. 기존 주문은 취소되지 않습니다.

| 확인된 상태 | 자동 처리 | 운영자 조치 |
|---|---|---|
| 취소·만료·거부가 확정되고 체결 수량 일치 | 기존 체결을 보존하고 주문 종료 | 계좌 대조가 정상이면 별도 조치 없음 |
| 유효한 permId가 있고 제출 후 5분 이상 경과, 미체결·완료·체결 조회 모두 부재, 장부 체결도 없음 | 장부에서 Cancelled 처리 | 브로커 기록이 불완전하면 직접 확인 |
| 제출 후 5분 이상 지난 Inactive가 미체결 목록에 없음 | 오류 201 없이도 Rejected 처리 | 오류 기록 확인 |
| permId 없는 Unconfirmed, 증거 부족, PreSubmitted 또는 PendingSubmit | 종료 추정 금지. 정상 대기 주문은 해당 종목만 예약하고 미확인 주문은 전체 차단 | TWS에서 주문과 체결 내역 대조 |
| 부분체결 수량 일치 | 종료 확정까지 Partial 유지 | 잔량 중복 주문 금지 |
| 부분체결 수량 또는 포지션 불일치, 출처 불명 체결 | 해당 종목 매수·매도 격리 및 알림. 해당 사이클은 다른 종목도 신규 매수 중단, 매도 허용 | 원인 대조 후 다음 사이클에서 재검사 |
| 계좌 불일치 또는 자산 조회 실패 | 전체 차단 | 계좌와 연결 상태 복구 |

- 주문 전 호가 검사는 기존 `<ENV>.limits.json` 최상위의 `buy_spread`(기본 0.001), `sell_spread`(0.003), `drift`(0.003)를 사용합니다. 필드가 없으면 기본값을 적용하고 재승인 시 사용자 값을 보존합니다. 스프레드는 (ask − bid) / bid로 결정 시점과 전송 직전을 모두 검사합니다. 괴리율은 매수 시 (현재 ask − 지정가) / 지정가, 매도 시 (지정가 − 현재 bid) / 지정가입니다. 한도 초과 시 지정가를 바꾸지 않고 신호를 건너뜁니다. `QUOTE DROP` 로그와 `quote_drops` 내보내기에서 종목·방향·사유별 누적 횟수를 확인합니다.
- GTD 응답과 EUR 계좌의 USD 환율 원본은 장부 이벤트에 기록합니다. 주문 관련 IB 오류는 코드와 설명 앞 160자만 기록하고 오류 알림에는 코드만 보냅니다.
- USD와 EUR 계좌의 자산과 가용액은 USD로 계산합니다. EUR 모의계좌는 가용액 환산 기준입니다. 실전 EUR 계좌는 USD 현금 한도도 적용하며 자동 환전하지 않습니다. 일일 손실은 직전 관측일의 마지막 자산 대비 감소액과 IBKR 일일 손실 중 큰 값을 적용합니다. 입출금과 IBKR 손익 초기화 시점에 유의하세요.
- 운영 폴더에서 `python manage.py PAPER limits`로 설정을 확인합니다. 한도 인상이나 종목 추가를 검토한 뒤에만 `python manage.py PAPER approve --version 버전값`으로 로컬에 등록합니다. LIVE는 별도 관리합니다. 기기와 경로를 변경하려면 기존 실행기를 중지하고 등록 정보를 대조해야 합니다.
- 실행기를 멈추고 장부를 백업한 뒤 `python manage.py PAPER pending`으로 조회합니다. 증권사 내역을 확인하고 `python manage.py PAPER close --ref 주문참조 --filled 실제체결수량 --confirm CONFIRM-CLOSED-주문참조`를 사용합니다. LIVE는 PAPER 대신 LIVE를 입력합니다. 당일은 해당 환경의 계좌·시트 ID와 IB_PORT를 설정해야 하며 유효한 permId, 제출 후 5분 경과, 체결 0주, 읽기 전용 IB 조회 세 곳에서 모두 부재가 확인될 때만 허용합니다. 조회 실패 시 거부합니다. 이전 거래일은 기존 수량 대조와 GTD 만료 확인을 유지합니다. 성공하면 주문을 보내지 않고 VerifiedClosed와 감사 기록을 남깁니다.
- 장애 알림은 실행기가 감지한 오류를 보냅니다. 동일 사유는 15분 동안 반복을 제한합니다. PC 전원 차단, 통신 단절, 알림 서버 중단 시 전송되지 않을 수 있습니다.

## 공개 버전 알림 설정

공개 저장소에는 개인 봇과 수신처 정보가 없습니다. 프로젝트 폴더에 별도로 준비한 실행 파일 `telegram-transport`가 표준 입력으로 UTF-8 메시지를 받아 전송하고, 성공 시 `OK`를 출력한 뒤 종료 코드 0을 반환해야 합니다. 미설정 시 텔레그램으로 발송되지 않습니다. 전송 확인이 누락되면 재시도 중 같은 메시지가 다시 올 수 있습니다.

마감 보고서는 종목별로 매수·매도 건수와 수량, 금액을 표시합니다. 시트 링크는 Portfolio 탭으로 연결됩니다. 복사하거나 가져온 시트는 각 Portfolio 탭 주소의 `gid` 숫자를 `PAPER_PORTFOLIO_GID`와 `LIVE_PORTFOLIO_GID`에 지정하세요. 엔진에서 새로 만든 시트의 기본값은 `101`입니다. 전송 프로그램에서 링크의 `#gid=` 부분을 허용하세요.

두 시트 ID를 환경 변수로 설정하고 `python close_report.py`를 5분 간격으로 실행하면 미국 정규장 마감 25분 후부터 통합 보고서를 보냅니다. 최초 실행일 이후 누락분은 최대 7일간 재시도합니다. 보고서용 거래일은 2028년까지 포함합니다. 장비 간 중복 등록 방지에는 별도 `register-primary` 연동이 필요합니다.
