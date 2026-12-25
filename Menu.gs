/** Optional, bound to one V2 workbook. No network or broker calls. */
function onOpen() {
  SpreadsheetApp.getUi().createMenu('NextGen Trading')
    .addItem('Pause buying / 매수 중지', 'pauseBuys')
    .addItem('Disable orders / 신규 주문 중지', 'stopOrders')
    .addSeparator()
    .addItem('Rule tests / 검증 결과', 'viewTests')
    .addItem('Change history / 변경 기록', 'viewChanges')
    .addItem('Setup guide / 설치 안내', 'viewSetup')
    .addToUi()
}
function control_(all) {
  const file = SpreadsheetApp.getActive()
  const sheet = file.getSheetByName('Rules')
  if (!sheet || !/^NEXTGEN    \/    (LIVE|PAPER)    •    Rules$/.test(sheet.getRange('A1').getValue()) ||
      sheet.getRange('D3:D4').getValues().flat().join(',') !== 'trade,pause') {
    throw Error('Wrong workbook or schema')
  }
  if (all) sheet.getRange('B3:B4').setValues([['N'],['Y']])
  else sheet.getRange('B4').setValue('Y')
  SpreadsheetApp.flush()
  file.toast('Request saved. Check Dashboard and open orders in TWS. / 요청 저장 완료. 적용 상태와 미체결 주문을 확인하세요.')
}
function pauseBuys(){ control_(false) }
function stopOrders(){ control_(true) }
function viewTests(){ SpreadsheetApp.getActive().getSheetByName('Rule Test').activate() }
function viewChanges(){ SpreadsheetApp.getActive().getSheetByName('Change History').activate() }
function viewSetup(){ SpreadsheetApp.getActive().getSheetByName('Getting Started').activate() }
