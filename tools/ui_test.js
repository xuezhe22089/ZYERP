/* ZYERP 真实浏览器界面冒烟测试（Chrome headless + CDP） */
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');

const BASE = process.env.ZYERP_BASE || 'http://127.0.0.1:8123';
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PORT = 9333;
const PROFILE = 'D:\\ALL_project\\ZYERP\\tools\\chrome-ui-profile';
const SHOTS = 'D:\\ALL_project\\ZYERP\\tools\\ui_shots';
fs.mkdirSync(SHOTS, { recursive: true });

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

async function main() {
  const chrome = spawn(CHROME, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + PROFILE,
    '--window-size=1440,1000', 'about:blank'
  ], { stdio: 'ignore' });

  let wsUrl = null;
  for (let i = 0; i < 40; i++) {
    try {
      const res = await fetch('http://127.0.0.1:' + PORT + '/json/list');
      const list = await res.json();
      const page = list.find(t => t.type === 'page');
      if (page) { wsUrl = page.webSocketDebuggerUrl; break; }
    } catch (e) {}
    await sleep(250);
  }
  if (!wsUrl) throw new Error('Chrome DevTools 未启动');

  const ws = new WebSocket(wsUrl);
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });
  let seq = 0;
  const pending = new Map();
  const errors = [];
  ws.onmessage = (evt) => {
    const msg = JSON.parse(evt.data);
    if (msg.id && pending.has(msg.id)) {
      const { resolve, reject } = pending.get(msg.id);
      pending.delete(msg.id);
      if (msg.error) reject(new Error(JSON.stringify(msg.error)));
      else resolve(msg.result);
    } else if (msg.method === 'Runtime.exceptionThrown') {
      errors.push('exception: ' + (msg.params.exceptionDetails.exception ? msg.params.exceptionDetails.exception.description : msg.params.exceptionDetails.text));
    } else if (msg.method === 'Runtime.consoleAPICalled' && msg.params.type === 'error') {
      errors.push('console.error: ' + msg.params.args.map(a => a.value || a.description || '').join(' '));
    } else if (msg.method === 'Log.entryAdded' && msg.params.entry.level === 'error') {
      errors.push('log: ' + msg.params.entry.text + ' ' + (msg.params.entry.url || ''));
    }
  };
  const send = (method, params) => new Promise((resolve, reject) => {
    const id = ++seq;
    pending.set(id, { resolve, reject });
    ws.send(JSON.stringify({ id, method, params: params || {} }));
  });
  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
    if (r.exceptionDetails) {
      throw new Error('evaluate error: ' + (r.exceptionDetails.exception ? r.exceptionDetails.exception.description : r.exceptionDetails.text) + ' | ' + expr.slice(0, 120));
    }
    return r.result.value;
  };
  const waitFor = async (expr, label, timeout = 8000) => {
    const start = Date.now();
    while (Date.now() - start < timeout) {
      try { if (await ev(expr)) return; } catch (e) {}
      await sleep(120);
    }
    throw new Error('等待超时: ' + label + ' | ' + expr.slice(0, 100));
  };
  const nav = async (url) => {
    await send('Page.navigate', { url: BASE + url });
    await sleep(350);
    await waitFor("document.readyState === 'complete'", '页面加载 ' + url);
  };
  const fill = async (selector, value) => {
    await ev("(function(){var el=document.querySelector(" + JSON.stringify(selector) + "); if(!el) throw new Error('找不到元素: " + selector.replace(/"/g, '') + "'); el.value=" + JSON.stringify(value) + "; el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); return true;})()");
  };
  const check = (cond, label) => {
    if (!cond) throw new Error('检查失败: ' + label);
    console.log('[UI OK] ' + label);
  };
  const shot = async (name) => {
    const r = await send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
    fs.writeFileSync(path.join(SHOTS, name + '.png'), Buffer.from(r.data, 'base64'));
  };

  await send('Page.enable');
  await send('Runtime.enable');
  await send('Log.enable');
  await send('Network.enable');
  await send('Network.setCacheDisabled', { cacheDisabled: true });
  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

  await nav('/login');
  await fill('#username', 'admin');
  await fill('#password', 'admin123');
  await ev("document.getElementById('loginBtn').click(); true");
  await waitFor("location.pathname === '/dashboard'", '登录后跳转看板');
  await waitFor("document.getElementById('stRaw') && document.getElementById('stRaw').textContent.indexOf('吨') >= 0", '看板数据加载');
  check((await ev("document.getElementById('app-header').textContent")).includes('志盈米业 ERP'), '登录后显示顶部导航');
  await shot('01_dashboard_empty');

  // 系统管理：新增产品、出库员
  await nav('/admin');
  await waitFor("document.querySelectorAll('#prodBody tr').length >= 1", '系统管理产品表加载');
  await fill('#pName', '五常大米 稻花香2号');
  await fill('#pSpec', '10');
  await fill('#pStandard', 'GB/T19266');
  await fill('#pGrade', '一等');
  await ev("document.getElementById('pEagle').checked = true; true");
  await ev("document.getElementById('addProductBtn').click(); true");
  await waitFor("document.getElementById('prodBody').textContent.indexOf('五常大米 稻花香2号') >= 0", '新增产品出现在产品表');
  check(true, '管理员页面新增产品成功');

  await fill('#uName', 'ck1');
  await fill('#uDisplay', '测试出库员');
  await fill('#uPwd', '123456');
  await fill('#uRole', '出库员');
  await ev("document.getElementById('addUserBtn').click(); true");
  await waitFor("document.getElementById('userBody').textContent.indexOf('ck1') >= 0", '新增出库员出现在用户表');
  check(true, '管理员页面新增出库员成功');
  await shot('02_admin');

  // 原粮入库
  await nav('/inbound');
  await waitFor("document.getElementById('variety_id').options.length >= 2", '入库品种下拉加载');
  await fill('#variety_id', '1');
  await fill('#farmer_name', '测试农户');
  await fill('#gross_weight', '10');
  await fill('#tare_weight', '0.02');
  await fill('#unit_price', '5000');
  await sleep(150);
  check((await ev("document.getElementById('calcBox').textContent")).includes('9.980'), '入库实时计算净重 9.980 吨');
  await ev("document.getElementById('saveBtn').click(); true");
  await waitFor("document.getElementById('listBody').textContent.indexOf('测试农户') >= 0", '检斤记录出现在列表');
  check((await ev("document.getElementById('listBody').textContent")).includes('9.980'), '入库列表显示净重 9.980');
  await shot('03_inbound');

  // 生产记录
  await nav('/production');
  await waitFor("document.getElementById('product_id').options.length >= 2", '生产页产品下拉加载');
  await fill('#prodSearchName', '稻花香');
  await ev("document.getElementById('prodSearchBtn').click(); true");
  await waitFor("document.getElementById('product_id').options.length >= 2", '产品搜索匹配');
  check((await ev("document.getElementById('prodCountHint').textContent")).includes('1'), '产品搜索匹配到 1 个产品');
  await fill('#product_id', '1');
  await fill('#finished_tons', '2');
  await fill('#v1', '1');
  await waitFor("document.getElementById('lot1').options.length >= 2", '原粮批次下拉加载');
  await ev("(function(){var s=document.getElementById('lot1'); s.value=s.options[1].value; s.dispatchEvent(new Event('change',{bubbles:true})); return s.value;})()");
  await fill('#input1', '3');
  await sleep(150);
  check((await ev("document.getElementById('used1').value")).indexOf('5.45') >= 0, '投放 3 吨自动显示扣减 5.45 吨');
  await ev("document.getElementById('saveBtn').click(); true");
  await waitFor("document.getElementById('listBody').textContent.indexOf('5.45吨') >= 0", '生产记录保存并出现在列表');
  check((await ev("document.getElementById('listBody').textContent")).includes('五常大米 稻花香2号'), '生产列表显示产品名称');
  await shot('04_production');

  // 给新生产的成品批次签发合格检验报告，出库页才允许选择
  const signed = await ev("(async function(){" +
    "var lots=await (await fetch('/api/finished-lots?only_available=1')).json();" +
    "var lot=lots[lots.length-1];" +
    "var r1=await (await fetch('/api/inspection-reports',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({finished_lot_id:lot.id,action:'draft',items:[]})})).json();" +
    "var items=Array.from({length:12},function(_,i){return {line_no:i+1,measured_value:'0.01',conclusion:'合格'};});" +
    "var r2=await (await fetch('/api/inspection-reports/'+r1.id,{method:'PUT',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'sign',items:items})})).json();" +
    "return (r2.report_status||'')+'/'+(r2.result||'');" +
  "})()");
  check(signed === '已签发/合格', '生产批次签发合格检验报告');

  // 出库单
  await nav('/outbound');
  await waitFor("document.querySelectorAll('.line-product').length === 1 && document.querySelector('.line-product').options.length >= 2", '出库页产品下拉加载');
  await fill('#sales_region', '黑龙江省哈尔滨市');
  await fill('#customer_name', '测试购货企业');
  await fill('#contact', '张三');
  await fill('#phone', '13800000000');
  await ev("(function(){var s=document.querySelector('.line-product'); s.value=s.options[1].value; s.dispatchEvent(new Event('change',{bubbles:true})); return s.value;})()");
  await waitFor("document.querySelector('.line-lot') && document.querySelector('.line-lot').options.length >= 2", '成品批次下拉加载');
  await ev("(function(){var s=document.querySelector('.line-lot'); s.value=s.options[1].value; s.dispatchEvent(new Event('change',{bubbles:true})); return s.value;})()");
  await fill('.line-bags', '10');
  await fill('.line-price', '12.5');
  await sleep(150);
  check((await ev("document.querySelector('.line-weight').value")) === '0.100', '出库行重量自动算成 0.100 吨');
  check((await ev("document.getElementById('summaryBox').textContent")).includes('2,500.00'), '出库单汇总金额 ¥2,500.00');
  await ev("document.getElementById('saveOrderBtn').click(); true");
  await waitFor("document.getElementById('zy-modal') && document.getElementById('zy-modal').classList.contains('open')", '保存后弹出出库单预览');
  const modalText = await ev("document.getElementById('zy-modal-body').textContent");
  check(modalText.includes('测试购货企业') && modalText.includes('五常大米 稻花香2号'), '出库单预览显示企业和产品');
  await shot('05_outbound_modal');
  await ev("document.getElementById('modalCloseBtn').click(); true");
  await sleep(200);
  await waitFor("document.getElementById('ordersBody').textContent.indexOf('测试购货企业') >= 0", '出库单出现在列表');
  check(true, '出库单列表显示新订单');
  await shot('06_outbound');

  // 打印页
  const printHref = await ev("document.querySelector('#ordersBody a[target=_blank]').getAttribute('href')");
  await nav(printHref);
  await waitFor("document.body.textContent.indexOf('测试购货企业') >= 0", '打印页加载');
  check((await ev("document.body.textContent")).includes('2500'), '打印页显示金额 2500');
  await nav('/outbound');

  // 库存
  await nav('/inventory');
  await waitFor("document.getElementById('rawBody').textContent.indexOf('4.530') >= 0", '原粮库存显示 4.530');
  check((await ev("document.getElementById('rawBody').textContent")).includes('稻花香2号'), '原粮库存显示品种');
  check((await ev("document.getElementById('finishedBody').textContent")).includes('1.900'), '成品库存显示 1.900');
  check((await ev("document.getElementById('ledgerBody').textContent")).includes('销售出库'), '库存流水包含销售出库');
  await shot('07_inventory');

  // 报表
  await nav('/records');
  await waitFor("document.getElementById('salesBody').textContent.indexOf('测试购货企业') >= 0", '销售记录标签加载');
  check((await ev("document.getElementById('salesBody').textContent")).includes('五常大米 稻花香2号'), '销售记录显示产品');
  check((await ev("document.getElementById('prodBody').textContent")).includes('5.45吨'), '生产明细显示原粮扣减');
  const orderNo = (await ev("document.querySelector('#ordersBody b').textContent")).trim();
  check(/^\d{8}001$/.test(orderNo), '出库单号格式正确 ' + orderNo);
  check(await ev("getComputedStyle(document.getElementById('regCard')).display !== 'none'"), '管理员可见监管台账导出卡片');
  const rawLedgerText = await ev("document.getElementById('rawLedgerBody').textContent");
  check(rawLedgerText.includes('测试农户') && rawLedgerText.includes('9.98'), '原粮收购记录预览显示入库记录');
  const regLinks = await ev("Array.prototype.map.call(document.querySelectorAll('#regCard a'), function(a){return a.getAttribute('href');}).join(',')");
  check(regLinks.includes('/api/export/raw-ledger') && regLinks.includes('/api/export/inspection') && regLinks.includes('/api/export/regulatory'), '监管台账三个导出入口齐全');
  await shot('08_records');

  // 看板
  await nav('/dashboard');
  await waitFor("document.getElementById('stRaw').textContent.indexOf('4.530') >= 0", '看板原粮库存刷新');
  check((await ev("document.getElementById('stFinished').textContent")).includes('1.900'), '看板成品库存 1.900');
  check((await ev("document.getElementById('stSales').textContent")).includes('2,500.00'), '看板今日出库金额 2,500.00');
  await shot('09_dashboard_filled');

  // 手机宽度检查
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await nav('/outbound');
  await sleep(600);
  const overflow = await ev("document.documentElement.scrollWidth - document.documentElement.clientWidth");
  console.log('手机端出库页横向溢出像素：' + overflow);
  check(overflow <= 2, '手机端出库页无横向溢出');
  await shot('10_mobile_outbound');
  await nav('/inbound');
  await sleep(500);
  await shot('11_mobile_inbound');

  await send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 1000, deviceScaleFactor: 1, mobile: false });

  // 手机 UA：只能录入，访问看板/报表被重定向到录入页
  await send('Emulation.setUserAgentOverride', { userAgent: 'Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/109.0.0.0 Mobile Safari/537.36' });
  await nav('/dashboard');
  await waitFor("location.pathname === '/inbound'", '手机访问看板跳转到原粮入库');
  check((await ev("document.querySelector('.mainnav').textContent")).indexOf('看板') < 0, '手机端导航不显示看板');
  check((await ev("document.getElementById('app-header').textContent")).includes('手机录入端'), '手机端顶栏标识为手机录入端');
  check(await ev("getComputedStyle(document.getElementById('listCard')).display === 'none'"), '手机端隐藏检斤记录列表');
  await nav('/records');
  await waitFor("location.pathname === '/inbound'", '手机访问报表跳转到录入页');
  await nav('/admin');
  await waitFor("location.pathname === '/inbound'", '手机访问系统管理跳转到录入页');
  await shot('12_mobile_admin_inbound');
  await send('Emulation.setUserAgentOverride', { userAgent: '' });

  if (errors.length) {
    console.log('BROWSER ERRORS:\n' + errors.join('\n'));
  } else {
    console.log('NO BROWSER CONSOLE ERRORS');
  }

  ws.close();
  chrome.kill();
  if (errors.length) process.exit(1);
  console.log('UI TEST PASSED');
}

main().catch(err => {
  console.error('UI TEST FAILED: ' + err.message);
  process.exit(1);
});