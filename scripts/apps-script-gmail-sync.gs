/**
 * Google Apps Script — 記帳表單 + Gmail 支付明細自動同步橋接 (免費、無需後端伺服器)
 *
 * 部署步驟：
 * 1. 開啟 Google 試算表《記帳表單 (回覆)》→ 上方選單「擴充功能」→「Apps Script」。
 * 2. 將本檔案全部程式碼貼入 Code.gs 並儲存。
 * 3. 點擊右上角「部署」→「新增部署作業」→ 類型選「網頁應用程式」：
 *    - 執行身分：我 (alexchen109@gmail.com)
 *    - 誰可以存取：所有人（或僅限自己；若由 GitHub Pages 呼叫請選「所有人」並建議設定下方 API_KEY）
 * 4. 複製部署產生的 Web App URL，貼到網站「自動同步設定 → Gmail 自動核對連結」即可一鍵即時同步！
 */

const SHEET_TAB_NAME = '表單回覆 1';
const LOOKBACK_DAYS = 60;
const API_KEY = ''; // 選填：若想加一層存取驗證，填入自訂密鑰並在網址加上 ?key=你的密鑰

function doGet(e) {
  if (API_KEY && (!e || !e.parameter || e.parameter.key !== API_KEY)) {
    return jsonResponse({ error: 'Unauthorized: invalid key' });
  }
  const days = Math.min(180, Math.max(7, Number((e && e.parameter && e.parameter.days) || LOOKBACK_DAYS)));
  const expenses = readExpensesFromSheet_();
  const gmailRecords = searchGmailPayments_(days);
  const incomes = searchGmailIncomes_(Math.max(days, 120));
  return jsonResponse({
    updatedAt: new Date().toISOString(),
    lookbackDays: days,
    expenses: expenses,
    incomes: incomes,
    gmailRecords: gmailRecords
  });
}

function jsonResponse(obj) {
  return ContentService
    .createTextOutput(JSON.stringify(obj))
    .setMimeType(ContentService.MimeType.JSON);
}

function readExpensesFromSheet_() {
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const sheet = ss.getSheetByName(SHEET_TAB_NAME) || ss.getSheets()[0];
  const values = sheet.getDataRange().getValues();
  const out = [];
  for (let i = 1; i < values.length; i++) {
    const row = values[i];
    const d = formatDate_(row[1]);
    const item = String(row[3] || '').trim();
    const amt = parseFloat(String(row[4] || '').replace(/,/g, ''));
    if (!d || !item || isNaN(amt)) continue;
    out.push({
      id: i,
      d: d,
      c: String(row[2] || '').trim() || '未分類',
      i: item,
      a: amt,
      p: String(row[5] || '').trim() || '未填寫',
      n: String(row[6] || '').trim()
    });
  }
  return out;
}

function formatDate_(val) {
  if (!val) return '';
  if (Object.prototype.toString.call(val) === '[object Date]' && !isNaN(val.getTime())) {
    return Utilities.formatDate(val, 'Asia/Taipei', 'yyyy-MM-dd');
  }
  const m = String(val).trim().match(/(\d{4})[-/](\d{1,2})[-/](\d{1,2})/);
  if (m) return m[1] + '-' + ('0' + m[2]).slice(-2) + '-' + ('0' + m[3]).slice(-2);
  return '';
}

function stripHtml_(html) {
  return String(html || '')
    .replace(/<style[\s\S]*?<\/style>/gi, '')
    .replace(/<script[\s\S]*?<\/script>/gi, '')
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/<(br|tr|p|div|\/tr|\/p|\/div|li|\/li)\b[^>]*>/gi, '\n')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/\r/g, '');
}

function searchGmailPayments_(days) {
  const query =
    'newer_than:' + days + 'd (' +
    'subject:消費彙整通知 OR subject:刷卡通知 OR subject:消費通知 OR ' +
    'subject:電子發票 OR subject:發票開立 OR subject:Purchase OR subject:Receipt OR ' +
    'subject:訂單成立通知 OR from:tax.openai.com OR from:ispo' +
    ') -subject:登入 -subject:借閱 -subject:領獎 -subject:歸戶';

  const threads = GmailApp.search(query, 0, 80);
  const records = [];
  const seen = {};

  for (let t = 0; t < threads.length; t++) {
    const msgs = threads[t].getMessages();
    for (let m = 0; m < msgs.length; m++) {
      const msg = msgs[m];
      const msgId = msg.getId();
      const subject = msg.getSubject() || '';
      const sender = msg.getFrom() || '';
      const dateStr = Utilities.formatDate(msg.getDate(), 'Asia/Taipei', 'yyyy-MM-dd');
      const bodyText = msg.getPlainBody() && msg.getPlainBody().trim().length > 40
        ? msg.getPlainBody()
        : stripHtml_(msg.getBody());

      if (subject.indexOf('消費彙整通知') !== -1) {
        const cathayList = parseCathaySummary_(msgId, subject, sender, bodyText);
        for (let k = 0; k < cathayList.length; k++) {
          const rec = cathayList[k];
          const dedup = rec.txDate + '|' + rec.txTime + '|' + rec.amount + '|' + rec.merchantRaw;
          if (!seen[dedup]) {
            seen[dedup] = true;
            records.push(rec);
          }
        }
      } else {
        const single = parseSingleReceipt_(msgId, subject, sender, dateStr, bodyText);
        if (single) {
          const dedup = single.txDate + '|' + single.amount + '|' + (single.invoiceNumber || single.merchantRaw);
          if (!seen[dedup]) {
            seen[dedup] = true;
            records.push(single);
          }
        }
      }
    }
  }
  return records;
}

function parseCathaySummary_(msgId, subject, sender, text) {
  const lines = text.split('\n').map(function(s) { return s.trim(); }).filter(Boolean);
  const results = [];
  let cardLast4 = '';
  for (let i = 0; i < lines.length; i++) {
    const cm = lines[i].match(/卡號後4碼：\s*(\d{4})/);
    if (cm) cardLast4 = cm[1];
    if (/^\d{4}\/\d{2}\/\d{2}$/.test(lines[i]) && i + 1 < lines.length && /^\d{2}:\d{2}$/.test(lines[i + 1])) {
      const txDate = lines[i].replace(/\//g, '-');
      const txTime = lines[i + 1];
      let amount = null, merchant = '', category = '';
      for (let j = i + 2; j < Math.min(i + 12, lines.length); j++) {
        const am = lines[j].match(/^(?:NT\$|[A-Z]{3}\$?)\s*([\d,]+(?:\.\d{1,2})?)/);
        if (am) {
          amount = parseFloat(am[1].replace(/,/g, ''));
          merchant = lines[j + 1] || '國泰刷卡消費';
          category = lines[j + 2] || '';
          break;
        }
      }
      if (amount !== null) {
        results.push({
          id: 'cathay_' + msgId + '_' + i,
          source: 'gmail',
          docType: 'bank_notification',
          subject: subject,
          sender: sender,
          txDate: txDate,
          txTime: txTime,
          amount: amount,
          merchantRaw: merchant,
          categoryHint: category,
          bankName: '國泰世華',
          cardLast4: cardLast4 || '4327',
          paymentHint: '信用卡',
          invoiceNumber: null
        });
      }
    }
  }
  return results;
}

function parseSingleReceipt_(msgId, subject, sender, fallbackDate, text) {
  const full = subject + '\n' + sender + '\n' + text;
  const invM = full.match(/\b([A-Z]{2})[-\s]?(\d{8})\b/);
  const invoiceNumber = invM ? invM[1] + '-' + invM[2] : null;
  const isoM = full.match(/(20\d{2})[-/年.](\d{1,2})[-/月.](\d{1,2})/);
  const txDate = isoM
    ? isoM[1] + '-' + ('0' + isoM[2]).slice(-2) + '-' + ('0' + isoM[3]).slice(-2)
    : fallbackDate;

  const amtM =
    full.match(/(?:發票金額|消費金額|實付金額|總計|金額|You have paid)\s*[:：]?\s*(?:NT\$|TWD|\$)?\s*([\d,]+(?:\.\d{1,2})?)/i) ||
    full.match(/([\d,]+)\s*TWD/i);
  const amount = amtM ? parseFloat(amtM[1].replace(/,/g, '')) : null;

  if (amount === null && !invoiceNumber) return null;

  let merchant = subject;
  if (/ISPO/i.test(full)) merchant = 'ISPO+官方旗艦店';
  else if (/麥當勞|McDonald/i.test(full)) merchant = '麥當勞';
  else if (/OpenAI/i.test(full)) merchant = 'OpenAI';
  else if (/Riot Games/i.test(full)) merchant = 'Riot Games';
  else if (/蝦皮/i.test(full)) merchant = '蝦皮購物';

  return {
    id: 'receipt_' + msgId,
    source: 'gmail',
    docType: invoiceNumber ? 'e_invoice' : 'receipt',
    subject: subject,
    sender: sender,
    txDate: txDate,
    txTime: '',
    amount: amount,
    merchantRaw: merchant,
    bankName: null,
    cardLast4: (full.match(/\*{4,}(\d{4})/) || [])[1] || null,
    paymentHint: /MyCard/i.test(full) ? '其他' : (/OpenAI/i.test(full) ? '金融卡' : '信用卡'),
    invoiceNumber: invoiceNumber
  };
}

function rocToIso_(raw) {
  if (!raw) return '';
  const m1 = String(raw).match(/^(\d{3})\/(\d{2})\/(\d{2})$/);
  if (m1) return (Number(m1[1]) + 1911) + '-' + m1[2] + '-' + m1[3];
  const m2 = String(raw).match(/^(\d{3})(\d{2})(\d{2})$/);
  if (m2) return (Number(m2[1]) + 1911) + '-' + m2[2] + '-' + m2[3];
  const m3 = String(raw).match(/(20\d{2})[-/](\d{1,2})[-/](\d{1,2})/);
  if (m3) return m3[1] + '-' + ('0' + m3[2]).slice(-2) + '-' + ('0' + m3[3]).slice(-2);
  return '';
}

function searchGmailIncomes_(days) {
  const query =
    'newer_than:' + days + 'd (' +
    'from:oga_cashier@cc.ncu.edu.tw OR subject:撥款通知 OR subject:月薪資 OR subject:津貼撥 OR subject:匯款通知 OR subject:薪資入帳' +
    ') -subject:登入 -subject:信用卡繳款入帳';

  const threads = GmailApp.search(query, 0, 50);
  const incomes = [];
  const seen = {};

  for (let t = 0; t < threads.length; t++) {
    const msgs = threads[t].getMessages();
    for (let m = 0; m < msgs.length; m++) {
      const msg = msgs[m];
      const msgId = msg.getId();
      const subject = msg.getSubject() || '';
      const fallbackDate = Utilities.formatDate(msg.getDate(), 'Asia/Taipei', 'yyyy-MM-dd');
      const text = stripHtml_(msg.getBody()).replace(/\s+/g, ' ').trim();

      // Split multiple appropriation/payslip tables inside one NCU email
      const chunks = text.split(/(?=國立中央大學(?:薪俸清單|撥款清單))/);
      let matchedAny = false;

      for (let c = 0; c < chunks.length; c++) {
        const chunk = chunks[c];
        if (!/實發金額|撥款金額/.test(chunk)) continue;
        const netM = chunk.match(/實發金額\s*(?:\(A-B\))?\s*(?:Net Total\s*\(A-B\))?\s*([\d,]+)/i) ||
                     chunk.match(/撥款金額\s*(?:Appropriation amount)?\s*([\d,]+)/i);
        if (!netM) continue;
        const netAmt = parseFloat(netM[1].replace(/,/g, ''));
        if (isNaN(netAmt) || netAmt <= 0) continue;

        const grossM = chunk.match(/(?:應發)?小計\s*\(A\)\s*(?:Due Amount subtotal\s*\(A\))?\s*([\d,]+)/i);
        const dedM = chunk.match(/(?:應扣)?小計\s*\(B\)\s*(?:Deduction Subtotal\s*\(B\))?\s*([\d,]+)/i);
        const dateM = chunk.match(/入帳日期\s*(?:Paydate)?\s*(\d{3}\/?\d{2}\/?\d{2})/i);
        const periodM = chunk.match(/中華民國\s*(\d+)\s*年\s*(\d+)\s*月/);
        const catM = chunk.match(/費用類別\s*[:：]\s*([^\s]+)/);
        const sumM = chunk.match(/摘要\s*[:：]\s*([^購傳]{2,30})/);

        const d = (dateM && rocToIso_(dateM[1])) || fallbackDate;
        const gross = grossM ? parseFloat(grossM[1].replace(/,/g, '')) : netAmt;
        const deduction = dedM ? parseFloat(dedM[1].replace(/,/g, '')) : Math.max(0, gross - netAmt);

        let category = '匯款收入';
        let title = subject.replace(/\[.*?\]/g, '').trim();
        if (/薪俸清單|月薪資/.test(chunk) || /月薪資/.test(subject)) {
          category = '薪資/津貼';
          title = '國立中央大學 兼職薪資' + (periodM ? '（' + periodM[1] + '年' + periodM[2] + '月）' : '');
        } else if (/代墊/.test(chunk)) {
          category = '代墊歸墊';
          title = '國立中央大學 代墊撥款' + (sumM ? '（' + sumM[1].trim() + '）' : '');
        } else if (/零用金/.test(chunk) || /零用金/.test(subject)) {
          category = '零用金/補助';
          title = '國立中央大學 零用金撥款' + (sumM ? '（' + sumM[1].trim() + '）' : '');
        }

        const dedupKey = d + '|' + netAmt + '|' + title + '|' + c;
        if (!seen[dedupKey]) {
          seen[dedupKey] = true;
          incomes.push({
            id: 'inc_' + msgId + '_' + c,
            d: d,
            title: title,
            category: category,
            gross: gross,
            deduction: deduction,
            a: netAmt,
            source: '國立中央大學撥帳管理系統',
            note: deduction > 0 ? ('應扣金額 NT$' + deduction) : (catM ? catM[1] : '')
          });
        }
        matchedAny = true;
      }

      if (!matchedAny) {
        const amtM = text.match(/(?:匯款金額|入帳金額|轉入金額|實發金額)\s*[:：]?\s*(?:NT\$|\$)?\s*([\d,]+)/i);
        if (amtM) {
          const amt = parseFloat(amtM[1].replace(/,/g, ''));
          const dedupKey = fallbackDate + '|' + amt + '|' + subject;
          if (!isNaN(amt) && amt > 0 && !seen[dedupKey]) {
            seen[dedupKey] = true;
            incomes.push({
              id: 'inc_' + msgId,
              d: fallbackDate,
              title: subject || '匯款入帳通知',
              category: '匯款收入',
              gross: amt,
              deduction: 0,
              a: amt,
              source: msg.getFrom() || 'Email 匯款通知',
              note: ''
            });
          }
        }
      }
    }
  }
  return incomes;
}
