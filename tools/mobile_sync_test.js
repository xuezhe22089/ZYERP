/* ZYERP 手机端录入页功能同步测试（Chrome 手机仿真 + 独立临时服务） */
const { spawn } = require('child_process');
const fs = require('fs');
const path = require('path');

const BASE = process.env.ZYERP_BASE || 'http://127.0.0.1:8123';
const CHROME = 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe';
const PORT = 9345;
const PROFILE = path.join(__dirname, 'chrome-mobile-profile');
const SHOTS = path.join(__dirname, 'mobile_shots');
const MOBILE_UA = 'Mozilla/5.0 (Linux; Android 13; Pixel 7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36';
fs.mkdirSync(SHOTS, { recursive: true });

function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

async function desktopClient() {
  const login = await fetch(BASE + '/api/login', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', 'User-Agent': 'ZYERP-Desktop-Test-Client' },
    body: JSON.stringify({ username: 'admin', password: 'admin123' })
  });
  if (!login.ok) throw new Error('桌面客户端登录失败 ' + login.status);
  const cookie = (login.headers.get('set-cookie') || '').split(';')[0];
  const request = async (method, p, body) => {
    const headers = { 'Cookie': cookie, 'User-Agent': 'ZYERP-Desktop-Test-Client' };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    const res = await fetch(BASE + p, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    const text = await res.text();
    let data = null;
    try { data = text ? JSON.parse(text) : null; } catch (e) { data = text; }
    if (!res.ok) { const err = new Error('API ' + res.status + ' ' + JSON.stringify(data)); err.status = res.status; err.data = data; throw err; }
    return data;
  };
  return { get: p => request('GET', p), post: (p, b) => request('POST', p, b), put: (p, b) => request('PUT', p, b) };
}

async function main() {
  const chrome = spawn(CHROME, [
    '--headless=new', '--disable-gpu', '--no-first-run', '--no-default-browser-check',
    '--remote-debugging-port=' + PORT, '--user-data-dir=' + PROFILE,
    '--window-size=390,844', 'about:blank'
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
      throw new Error('evaluate error: ' + (r.exceptionDetails.exception ? r.exceptionDetails.exception.description : r.exceptionDetails.text) + ' | ' + expr.slice(0, 160));
    }
    return r.result.value;
  };
  const waitFor = async (expr, label, timeout = 9000) => {
    const start = Date.now();
    while (Date.now() - start < timeout) {
      try { if (await ev(expr)) return; } catch (e) {}
      await sleep(120);
    }
    throw new Error('等待超时: ' + label + ' | ' + expr.slice(0, 140));
  };
  const nav = async (url) => {
    await send('Page.navigate', { url: BASE + url });
    await sleep(300);
    await waitFor("document.readyState === 'complete'", '页面加载 ' + url);
    await sleep(350);
  };
  const fill = async (selector, value) => {
    await ev("(function(){var el=document.querySelector(" + JSON.stringify(selector) + "); if(!el) throw new Error('找不到元素: " + selector.replace(/"/g, '') + "'); el.value=" + JSON.stringify(value) + "; el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); return true;})()");
  };
  const click = async (selector) => {
    await ev("(function(){var el=document.querySelector(" + JSON.stringify(selector) + "); if(!el) throw new Error('找不到元素: " + selector.replace(/"/g, '') + "'); el.click(); return true;})()");
  };
  const toastText = () => ev("(document.getElementById('zy-toast') ? document.getElementById('zy-toast').textContent : '')");
  const waitToast = async (part, label) => {
    const start = Date.now();
    while (Date.now() - start < 9000) {
      try { const t = await toastText(); if (t && t.indexOf(part) >= 0) return t; } catch (e) {}
      await sleep(120);
    }
    throw new Error('等待提示超时: ' + label + '（当前提示：' + (await toastText()) + '）');
  };
  const check = (cond, label, extra) => {
    if (!cond) throw new Error('检查失败: ' + label + (extra !== undefined ? ' | ' + JSON.stringify(extra) : ''));
    console.log('[MOBILE OK] ' + label);
  };
  const checkNoOverflow = async (label) => {
    const d = await ev("({sw: document.documentElement.scrollWidth, iw: window.innerWidth})");
    check(d.sw <= d.iw + 1, label + ' 页面无横向溢出', d);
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
  await send('Emulation.setUserAgentOverride', { userAgent: MOBILE_UA });
  await send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 2, mobile: true });
  await send('Emulation.setTouchEmulationEnabled', { enabled: true, maxTouchPoints: 5 });

  // ---------------- 手机登录 ----------------
  await nav('/login');
  await fill('#username', 'admin');
  await fill('#password', 'admin123');
  await click('#loginBtn');
  await waitFor("location.pathname === '/inbound'", '手机登录后进入原粮入库');
  check((await ev("document.querySelectorAll('.mainnav a').length")) === 3, '手机端导航仅有三个录入页');
  check((await ev("document.body.classList.contains('mobile-entry')")) === true, '手机端仅录入标记生效');

  // ---------------- 原粮入库：主表单双向换算 + 拆车 ----------------
  await waitFor("document.getElementById('variety_id').options.length >= 2", '原粮品种加载');
  const desktop = await desktopClient();
  const today = await ev("document.getElementById('inbound_date').value");
  check((await ev("document.getElementById('inbound_date').max")) === today, '入库日期最大值为今天');
  await fill('#variety_id', await ev("document.getElementById('variety_id').options[1].value"));
  await fill('#farmer_name', '手机同步测试农户');
  await fill('#gross_weight', '10');
  await fill('#tare_weight', '0.5');
  await fill('#unit_price', '5200');
  check((await ev("document.getElementById('jin_price').value")) === '2.6', '吨价改后斤价自动换算 2.6');
  check((await ev("document.getElementById('calcBox').textContent")).includes('9.50') &&
        (await ev("document.getElementById('calcBox').textContent")).includes('49,400.00'), '主表单净重和金额实时计算正确');
  await fill('#jin_price', '1.5');
  check((await ev("document.getElementById('unit_price').value")) === '3000', '斤价改后吨价自动换算 3000');
  await fill('#unit_price', '2820');
  check((await ev("document.getElementById('jin_price').value")) === '1.41', '吨价 2820 反算斤价 1.41');

  // ---------------- 皮重范围常显 + 单车 1 车清单 + 随机皮重 ----------------
  check((await ev("document.getElementById('split_section').style.display !== 'none'")), '初始皮重范围和清单区常显');
  check((await ev("document.querySelectorAll('#split_tbody tr').length === 1 && document.getElementById('split_tbody').textContent.indexOf('暂无') >= 0")), '初始清单为空提示');
  check((await ev("(function(){var ids=Array.from(document.querySelectorAll('.form-actions button')).map(function(b){return b.id;}); return ids.indexOf('randomTareBtn') === ids.indexOf('clearBtn') + 1;})()")), '随机皮重按钮位于操作栏清空右侧');

  const tareBefore = await ev("document.getElementById('tare_weight').value");
  await click('#randomTareBtn');
  await waitToast('请先在检斤计算器填写最小皮重和最大皮重', '皮重范围未填提示');
  check((await ev("document.getElementById('tare_weight').value")) === tareBefore, '皮重范围未填时提示且不改动主表单皮重');

  await fill('#split_tare_min_edit', '0.5');
  await fill('#split_tare_max_edit', '1.2');
  await sleep(200);
  const usedNow = await ev("fetch('/api/raw/inbound/used-tares?date=' + encodeURIComponent(document.getElementById('inbound_date').value)).then(function(r){return r.json();}).then(function(d){return d.tares || [];})");
  for (let k = 0; k < 5; k++) {
    await click('#randomTareBtn');
    await sleep(150);
    const tv = await ev("document.getElementById('tare_weight').value");
    check(/^\d+\.\d{2}$/.test(tv) && Number(tv) >= 0.5 - 1e-6 && Number(tv) <= 1.2 + 1e-6, '随机皮重第 ' + (k + 1) + ' 次落在 0.5~1.2 且两位小数', tv);
    check(!usedNow.some(u => Math.abs(Number(u) - Number(tv)) < 1e-6), '随机皮重第 ' + (k + 1) + ' 次避开同日已用皮重', tv);
  }

  await fill('#calc_total', '5200');
  await fill('#calc_jin_price', '1.3');
  await waitFor("document.getElementById('calc_qty').value === '2' && document.querySelectorAll('#split_tbody tr').length === 1 && document.querySelector('#split_tbody .split-fill-btn')", '≤40 吨生成 1 车清单');
  check((await ev("document.getElementById('split_hint').textContent")).indexOf('不超过 40 吨') >= 0, '单车提示为不拆车文案');
  const singleCar = await ev("(function(){var td=Array.from(document.querySelectorAll('#split_tbody tr td')).map(function(x){return x.textContent.trim();}); return {tare: td[1], weight: td[2], price: td[3], amount: td[4]};})()");
  check(Math.abs(Number(singleCar.weight) - 2) < 1e-6 && Math.abs(Number(singleCar.price) - 2600) < 0.01, '单车清单净重 2 吨、单价 2600', singleCar);
  await click('#split_tbody .split-fill-btn[data-idx="0"]');
  await sleep(200);
  const singleForm = await ev("({tare: document.getElementById('tare_weight').value, gross: document.getElementById('gross_weight').value, price: document.getElementById('unit_price').value})");
  check(Math.abs(Number(singleForm.tare) - Number(singleCar.tare)) < 0.0005, '单车填入带出皮重');
  check(Math.abs(Number(singleForm.gross) - (2 + Number(singleCar.tare))) < 0.0005, '单车填入毛重 = 净重 + 皮重');
  check(Math.abs(Number(singleForm.price) - 2600) < 0.01, '单车填入带出单价 2600');
  await fill('#variety_id', await ev("document.getElementById('variety_id').options[1].value"));
  await fill('#farmer_name', '手机单车测试农户');
  await click('#saveBtn');
  await waitToast('已入库', '单车保存');
  await sleep(250);
  check((await ev("document.getElementById('split_section').style.display !== 'none' && document.getElementById('split_tare_min_edit').value === '0.5' && document.getElementById('split_tare_max_edit').value === '1.2'")), '单车保存后皮重范围保留且区域常显');
  const singleTicket = (await desktop.get('/api/raw/inbound?start_date=' + today + '&end_date=' + today))
    .filter(t => t.farmer_name === '手机单车测试农户')[0];
  check(!!singleTicket && singleTicket.split_group == null && singleTicket.split_car_no == null && singleTicket.split_car_total == null, '单车保存为普通检斤单不写拆车分组', singleTicket);
  check(Math.abs(Number(singleTicket.net_weight) - 2) < 1e-6 && Math.abs(Number(singleTicket.unit_price) - 2600) < 0.01, '单车落库净重 2 吨、单价 2600');

  // 继续多车拆车测试
  await fill('#variety_id', await ev("document.getElementById('variety_id').options[1].value"));
  await fill('#farmer_name', '手机同步测试农户');

  await fill('#calc_total', '150000');
  await fill('#calc_jin_price', '1.41');
  check((await ev("document.getElementById('calc_ton_price').value")) === '2820', '计算器吨价 2820');
  check((await ev("document.getElementById('calc_qty').value")) === '53.191', '未手填数量自动算 53.191');
  await fill('#calc_qty', '53.19');
  await fill('#split_tare_min_edit', '0.5');
  await fill('#split_tare_max_edit', '1.2');
  await waitFor("document.getElementById('split_section').style.display !== 'none' && document.querySelectorAll('#split_tbody tr').length === 2", '拆车清单生成 2 车');
  check((await ev("document.getElementById('split_totals_label').textContent")).includes('合计车重：53.19 吨') &&
        (await ev("document.getElementById('split_totals_label').textContent")).includes('150000.00'), '拆车合计车重 53.19、合计金额 150000.00');
  const carInfo = await ev(`(function(){
    var rows = Array.from(document.querySelectorAll('#split_tbody tr'));
    return rows.map(function(tr){
      var td = Array.from(tr.querySelectorAll('td')).map(function(x){return x.textContent.trim();});
      return {tare: td[1], weight: td[2], price: td[3], amount: td[4], bg: getComputedStyle(tr).backgroundColor, text: tr.textContent};
    });
  })()`);
  check(carInfo.length === 2, '拆车两行');
  check(carInfo.every(r => r.bg !== 'rgb(0, 0, 0)'), '拆车默认行不是黑色', carInfo.map(r => r.bg));
  check(Math.abs(Number(carInfo[0].weight) + Number(carInfo[1].weight) - 53.19) < 1e-6, '两车净重合计等于 53.190');
  check(Math.abs(Number(carInfo[0].amount) + Number(carInfo[1].amount) - 150000) < 0.011, '两车金额合计等于 150000');
  check(Math.abs(Number(carInfo[1].price) - Number(carInfo[1].amount) / Number(carInfo[1].weight)) < 0.0002, '最后一车单价由剩余金额反算');
  await checkNoOverflow('原粮入库页');
  await shot('01_inbound_split');

  await click('#split_tbody .split-fill-btn[data-idx="0"]');
  await sleep(200);
  const firstForm = await ev("({tare: document.getElementById('tare_weight').value, gross: document.getElementById('gross_weight').value, price: document.getElementById('unit_price').value, pclass: document.querySelector('#split_tbody tr').className, bg: getComputedStyle(document.querySelector('#split_tbody tr')).backgroundColor})");
  check(Math.abs(Number(firstForm.tare) - Number(carInfo[0].tare)) < 0.0005, '填入第一车自动带出皮重');
  check(Math.abs(Number(firstForm.gross) - (Number(carInfo[0].weight) + Number(carInfo[0].tare))) < 0.0005, '填入第一车毛重=净重+皮重');
  check(Math.abs(Number(firstForm.price) - Number(carInfo[0].price)) < 0.0005, '填入第一车自动带出该车单价');
  check(firstForm.pclass.indexOf('split-row-filled') >= 0 && firstForm.bg === 'rgb(226, 239, 218)', '填入后该行浅绿可见', firstForm);
  await shot('02_inbound_filled');

  await click('#saveBtn');
  await waitToast('已入库', '第一车保存');
  await waitFor("document.getElementById('split_hint').textContent.indexOf('已保存部分车辆') >= 0", '第一车保存后锁定提示');
  check((await ev("document.querySelector('#split_tbody .split-fill-btn[data-idx=\"0\"]').disabled")) === true, '第一车按钮变为已保存并禁用');
  check((await ev("document.getElementById('calc_total').disabled && document.getElementById('calc_qty').disabled && document.getElementById('variety_id').disabled && document.getElementById('inbound_date').disabled")) === true, '部分保存后计算器、品种、日期锁定');
  check((await ev("document.getElementById('randomTareBtn').disabled && document.getElementById('split_tare_min_edit').disabled && document.getElementById('split_tare_max_edit').disabled")) === true, '部分保存后随机皮重按钮与皮重范围同样锁定');
  check((await ev("document.querySelectorAll('#split_tbody tr').length")) === 2, '保存第一车后清单保留两车');
  await shot('03_inbound_partial_saved');

  await click('#split_tbody .split-fill-btn[data-idx="1"]');
  await sleep(200);
  await click('#saveBtn');
  await waitToast('已入库', '第二车保存');
  await waitFor("document.getElementById('split_hint').textContent.indexOf('已全部保存') >= 0", '全部保存后解锁提示');
  check((await ev("document.querySelector('#split_tbody .split-fill-btn[data-idx=\"1\"]').disabled")) === true, '第二车按钮变为已保存并禁用');
  check((await ev("!document.getElementById('calc_total').disabled && !document.getElementById('calc_qty').disabled && !document.getElementById('randomTareBtn').disabled")) === true, '全部保存后输入与随机皮重按钮解锁');
  await shot('04_inbound_all_saved');

  // 桌面客户端核对入库结果
  const tickets = (await desktop.get('/api/raw/inbound?start_date=' + today + '&end_date=' + today))
    .filter(t => t.farmer_name === '手机同步测试农户');
  check(tickets.length === 2, '后端落库 2 张拆车检斤单', tickets.length);
  const totalNet = tickets.reduce((s, t) => s + Number(t.net_weight), 0);
  const totalAmt = tickets.reduce((s, t) => s + Number(t.amount), 0);
  check(Math.abs(totalNet - 53.19) < 1e-6, '后端两车净重合计 53.190');
  check(Math.abs(totalAmt - 150000) < 0.011, '后端两车金额合计 150000');
  check(tickets.every(t => t.split_group && t.split_group === tickets[0].split_group && t.split_car_total === 2), '后端拆车分组信息完整');
  const sortedTickets = tickets.slice().sort((a, b) => a.split_car_no - b.split_car_no);
  const last = sortedTickets[1];
  check(Math.abs(last.unit_price - last.amount / last.net_weight) < 0.0002, '后端最后一车单价=金额÷净重');
  const usedTares = await ev("fetch('/api/raw/inbound/used-tares?date=' + encodeURIComponent(document.getElementById('inbound_date').value)).then(function(r){return r.json();})");
  check(usedTares.tares && usedTares.tares.length >= 2, '手机端可读取当日已用皮重（新接口）', usedTares);

  await click('#clearBtn');
  await sleep(150);
  check((await ev("document.getElementById('split_section').style.display !== 'none' && document.querySelectorAll('#split_tbody tr .empty').length === 1")), '清空后拆车区常显且清单清空');
  check((await ev("document.getElementById('split_tare_min_edit').value === '0.5' && document.getElementById('split_tare_max_edit').value === '1.2'")), '清空后皮重范围保留');
  check((await ev("document.getElementById('calc_total').value")) === '', '清空后计算器重置');
  check((await ev("document.getElementById('randomTareBtn').disabled")) === false, '清空后随机皮重按钮恢复可用');
  await click('#randomTareBtn');
  await sleep(250);
  const tareAfterClear = await ev("document.getElementById('tare_weight').value");
  const usedAfterClear = await ev("fetch('/api/raw/inbound/used-tares?date=' + encodeURIComponent(document.getElementById('inbound_date').value)).then(function(r){return r.json();}).then(function(d){return d.tares || [];})");
  check(Number(tareAfterClear) >= 0.5 - 1e-6 && Number(tareAfterClear) <= 1.2 + 1e-6 && !usedAfterClear.some(u => Math.abs(Number(u) - Number(tareAfterClear)) < 1e-6), '清空后随机皮重仍可生成并避开当日已用皮重', tareAfterClear);

  // 新建一个测试产品供生产、出库使用
  await desktop.post('/api/products', {
    name: '手机同步测试大米', spec_kg: 10, standard: 'GB/T19266', eagle_mark: true, quality_grade: '一等'
  });

  // ---------------- 生产记录：产品筛选、产品信息、原粮品种/批次下拉、清空、第一组校验 ----------------
  await nav('/production');
  await waitFor("document.getElementById('product_id').options.length >= 2", '生产页产品加载');
  check((await ev("document.getElementById('favoriteProducts') === null")), '生产页不再显示不存在的常用产品收藏区');
  await fill('#prodSearchName', '手机同步测试');
  await click('#prodSearchBtn');
  await waitFor("document.getElementById('prodCountHint').textContent.indexOf('匹配 1 个产品') >= 0 && document.getElementById('product_id').options.length === 2", '生产页产品关键字筛选命中一个产品');
  check((await ev("document.getElementById('product_id').options[1].textContent")).indexOf('手机同步测试大米') >= 0, '产品筛选结果包含新建测试产品');
  await fill('#product_id', await ev("document.getElementById('product_id').options[1].value"));
  check((await ev("document.getElementById('productInfo').textContent")).indexOf('规格：') >= 0, '选择产品后显示产品信息');
  await click('#prodSearchReset');
  await waitFor("document.getElementById('product_id').options.length >= 2 && document.getElementById('product_id').value !== ''", '产品重置后保留当前选择');
  await fill('#finished_tons', '1.5');
  const pickedVariety = await ev(`(function(){
    var v = document.getElementById('v1');
    var lot = document.getElementById('lot1');
    for (var i = 1; i < v.options.length; i++) {
      v.value = v.options[i].value;
      v.dispatchEvent(new Event('change', {bubbles:true}));
      if (lot.options.length >= 2) return v.value;
    }
    return '';
  })()`);
  check(pickedVariety !== '', '生产页原粮品种下拉有可用批次');
  await waitFor("document.getElementById('lot1').options.length >= 2", '生产页原粮批次下拉加载');
  await fill('#lot1', await ev("document.getElementById('lot1').options[1].value"));
  check((await ev("document.getElementById('lot1').value")) !== '' && (await ev("document.getElementById('v1').value")) !== '', '原粮品种和批次下拉可手动指定');
  check((await ev("document.getElementById('input1').value")) === '100' && (await ev("document.getElementById('used1').value")).indexOf('吨') >= 0, '单品种投放比例固定100%并自动计算扣减原粮');
  await checkNoOverflow('生产记录页');
  await shot('05_production_picked');

  await click('#clearBtn');
  await sleep(150);
  check((await ev("document.getElementById('input1').value")) === '100' && (await ev("document.getElementById('used1').value")) === '', '生产页清空按钮重置投放比例和扣减');
  check((await ev("document.getElementById('useSecond').checked")) === false, '生产页清空后第二组关闭');

  await fill('#finished_tons', '1');
  await ev("(function(){var v=document.getElementById('v1'); v.value=''; v.dispatchEvent(new Event('change',{bubbles:true})); return true;})()");
  await click('#saveBtn');
  await waitToast('请完整填写第一组原粮领用', '生产第一组完整性校验');
  check((await ev("!document.getElementById('zy-modal') || !document.getElementById('zy-modal').classList.contains('open')")) === true, '校验失败不保存');

  const pickedVariety2 = await ev(`(function(){
    var v = document.getElementById('v1');
    var lot = document.getElementById('lot1');
    for (var i = 1; i < v.options.length; i++) {
      v.value = v.options[i].value;
      v.dispatchEvent(new Event('change', {bubbles:true}));
      if (lot.options.length >= 2) return v.value;
    }
    return '';
  })()`);
  check(pickedVariety2 !== '', '重新选择有可用批次的品种');
  await waitFor("document.getElementById('lot1').options.length >= 2", '重新加载原粮批次下拉');
  await fill('#lot1', await ev("document.getElementById('lot1').options[1].value"));
  await fill('#finished_tons', '1');
  await click('#saveBtn');
  await waitFor("document.getElementById('zy-modal').classList.contains('open') && document.getElementById('saveConfirmOk')", '生产保存确认弹窗');
  check((await ev("document.getElementById('autoReportCheck') !== null")), '生产保存弹窗包含自动生成检验报告选项');
  await click('#saveConfirmOk');
  await waitToast('生产记录已保存', '生产记录保存');
  check((await ev("document.getElementById('input1').value")) === '100' && (await ev("document.getElementById('batch_no').value")) === '', '生产保存后重置投放比例和自动批次号');
  check((await ev("document.getElementById('useSecond').checked")) === false && (await ev("document.getElementById('usage2').style.display")) === 'none', '生产保存后第二组关闭');
  await shot('06_production_saved');

  // 给刚生产的成品批次签发合格检验报告，供出库页使用
  const finished = await desktop.get('/api/finished-lots?only_available=1');
  const pendingLot = finished.filter(f => f.inspection_status === '待检').sort((a, b) => b.id - a.id)[0];
  check(!!pendingLot, '生产后存在待检成品批次');
  const draft = await desktop.post('/api/inspection-reports', { finished_lot_id: pendingLot.id, action: 'draft', items: [] });
  const items = Array.from({ length: 12 }, (_, i) => ({ line_no: i + 1, measured_value: '0.01', conclusion: '合格' }));
  const signed = await desktop.put('/api/inspection-reports/' + draft.id, { action: 'sign', items: items });
  check(signed.report_status === '已签发' && signed.result === '合格', '测试成品批次检验报告已签发合格');

  // ---------------- 出库单：搜索选批次、检验报告号、库存校验、整数袋数、单价校验 ----------------
  await nav('/outbound');
  await waitFor("document.querySelector('.line-product').options.length >= 2", '出库页产品加载');
  check((await ev("document.getElementById('order_date').max")) === (await ev("document.getElementById('order_date').value")), '出库日期最大值为今天');
  await click('.pick-line-lot');
  await waitFor("document.getElementById('zy-modal').classList.contains('open') && document.querySelectorAll('#lotPickerList .pick-item').length >= 1", '出库选择批次弹窗打开');
  const pickText = await ev("document.getElementById('lotPickerList').textContent");
  check(pickText.indexOf('报告') >= 0, '出库批次弹窗显示检验报告号');
  await fill('#lotPickerSearch', '手机同步');
  await sleep(150);
  await click('#lotPickerList .pick-item');
  await sleep(200);
  check((await ev("document.querySelector('.line-lot').value")) !== '', '出库搜索选批次后自动回填产品和批次');
  const lotHintText = await ev("document.querySelector('.outline-card .hint').textContent");
  check(lotHintText.indexOf('检验报告：') >= 0 && lotHintText.indexOf('无') < 0, '出库行提示显示检验报告号', lotHintText);
  await fill('#sales_region', '黑龙江省哈尔滨市');
  await fill('#customer_name', '手机同步测试企业');
  await fill('.line-bags', '0.5');
  await fill('.line-price', '12.5');
  await click('#saveOrderBtn');
  await waitToast('袋数必须为正整数', '出库袋数整数校验');

  await fill('.line-bags', '1000');
  await sleep(150);
  check((await ev("document.querySelector('.stock-warn').style.display")) === 'block' &&
        (await ev("document.querySelector('.stock-warn').textContent")).indexOf('库存不足') >= 0, '出库袋数超库存显示库存不足提示');
  check((await ev("document.querySelector('.line-bags').classList.contains('input-error')")) === true, '库存不足时袋数输入框标红');
  await checkNoOverflow('出库单页');
  await shot('07_outbound_stock_warn');

  await fill('.line-bags', '10');
  await fill('.line-price', '0');
  await click('#saveOrderBtn');
  await waitToast('单价必须大于 0', '出库单价大于 0 校验');
  await fill('.line-price', '12.5');
  await sleep(150);
  check((await ev("document.getElementById('summaryBox').textContent")).includes('2,500.00') &&
        (await ev("document.getElementById('summaryBox').textContent")).includes('0.10 吨'), '出库行重量和汇总金额更新正确');
  await click('#saveOrderBtn');
  await waitFor("document.getElementById('zy-modal').classList.contains('open') && document.getElementById('zy-modal-body').textContent.indexOf('出库单') >= 0", '出库保存成功弹出预览');
  const modalText = await ev("document.getElementById('zy-modal-body').textContent");
  check(modalText.indexOf('手机同步测试企业') >= 0 && modalText.indexOf('手机同步测试农户') < 0, '出库预览显示企业名称');
  check((await ev("document.getElementById('customer_name').value")) === '' && (await ev("document.getElementById('sales_region').value")) === '', '出库保存后清空企业和地区');
  check((await ev("document.querySelectorAll('.outline-card').length")) === 1 && (await ev("document.querySelector('.line-bags').value")) === '', '出库保存后明细重置一行');
  await shot('08_outbound_saved_modal');
  await click('#modalCloseBtn');
  await sleep(150);
  await fill('#sales_region', '临时地区');
  await fill('#customer_name', '临时企业');
  await click('#clearOrderBtn');
  await sleep(150);
  check((await ev("document.getElementById('sales_region').value")) === '' && (await ev("document.getElementById('customer_name').value")) === '', '出库清空按钮清空表头');

  // 桌面客户端核对订单和报告关联
  const orders = await desktop.get('/api/orders');
  const order = orders.filter(o => o.customer_name === '手机同步测试企业')[0];
  check(!!order, '后端已生成手机测试出库单');
  const saleRows = await desktop.get('/api/sales');
  const sale = saleRows.filter(s => s.customer_name === '手机同步测试企业').pop();
  check(sale && sale.report_no, '销售记录关联检验报告号', sale);

  check(errors.length === 0, '全程无浏览器控制台错误', errors);
  console.log('\nMOBILE SYNC UI ALL PASSED');
  ws.close();
  chrome.kill();
}

main().catch(async (e) => {
  console.error('\nMOBILE SYNC UI FAILED: ' + e.message);
  process.exit(1);
});