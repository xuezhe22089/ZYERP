(function () {
  'use strict';

  var ZY = {};
  window.ZY = ZY;
  window.currentUser = null;

  ZY.isMobile = function () {
    var ua = (navigator.userAgent || '');
    return /Android|webOS|iPhone|iPod|iPad|Mobile|Windows Phone|HarmonyOS|OpenHarmony|BlackBerry|Opera Mini|IEMobile/i.test(ua);
  };
  ZY.esc = function (s) {
    return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  };
  ZY.num = function (v) {
    var n = parseFloat(v);
    return isFinite(n) ? n : 0;
  };
  ZY.money = function (n) {
    return Number(n || 0).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  };
  ZY.tons = function (n) {
    return Number(n || 0).toFixed(2);
  };
  ZY.today = function () {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
  };
  ZY.nowText = function () {
    var d = new Date();
    return d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0')
      + ' ' + String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0');
  };

  ZY.toast = function (msg) {
    var node = document.getElementById('zy-toast');
    if (!node) {
      node = document.createElement('div');
      node.id = 'zy-toast';
      node.className = 'toast';
      document.body.appendChild(node);
    }
    node.textContent = msg;
    node.classList.add('show');
    clearTimeout(ZY._toastTimer);
    ZY._toastTimer = setTimeout(function () { node.classList.remove('show'); }, 3000);
  };

  ZY.api = async function (path, options) {
    options = options || {};
    var fetchOpts = { method: options.method || 'GET', credentials: 'same-origin', headers: {}, cache: 'no-store' };
    if (options.json !== undefined) {
      fetchOpts.headers['Content-Type'] = 'application/json';
      fetchOpts.body = JSON.stringify(options.json);
    }
    var res = await fetch(path, fetchOpts);
    if (res.status === 401) {
      if (location.pathname !== '/login') location.href = '/login';
      throw new Error('请先登录');
    }
    var data = null;
    var text = await res.text();
    if (text) {
      try { data = JSON.parse(text); } catch (e) { data = text; }
    }
    if (!res.ok) {
      var detail = data && data.detail ? data.detail : (typeof data === 'string' ? data : '请求失败');
      if (Array.isArray(detail)) detail = detail.map(function (d) { return d.msg || '参数错误'; }).join('；');
      var err = new Error(detail || '请求失败');
      err.status = res.status;
      throw err;
    }
    return data;
  };

  ZY.filenameFromDisposition = function (disposition, fallback) {
    if (!disposition) return fallback;
    var m = /filename\*=UTF-8''([^;]+)/i.exec(disposition);
    if (m) {
      try { return decodeURIComponent(m[1]); } catch (e) {}
    }
    m = /filename="?([^";]+)"?/i.exec(disposition);
    return m ? m[1] : fallback;
  };

  ZY.downloadExport = async function (url, fallbackName, options) {
    options = options || {};
    try {
      var fetchOpts = { method: options.method || 'GET', credentials: 'same-origin', headers: {}, cache: 'no-store' };
      if (options.json !== undefined) {
        fetchOpts.headers['Content-Type'] = 'application/json';
        fetchOpts.body = JSON.stringify(options.json);
      }
      var res = await fetch(url, fetchOpts);
      if (res.status === 401) {
        location.href = '/login';
        return null;
      }
      if (!res.ok) {
        var msg = '导出失败';
        try {
          var payload = await res.json();
          if (payload && payload.detail) msg = payload.detail;
        } catch (e) {}
        throw new Error(msg);
      }
      var blob = await res.blob();
      var name = ZY.filenameFromDisposition(res.headers.get('Content-Disposition') || '', fallbackName);
      ZY.downloadBlob(blob, name);
      if (options.successMessage) {
        ZY.toast(typeof options.successMessage === 'function'
          ? options.successMessage(name) : options.successMessage);
      }
      return { blob: blob, name: name };
    } catch (e) {
      ZY.toast(e.message || '导出失败');
      return null;
    }
  };

  ZY.downloadBlob = function (blob, filename) {
    var url = URL.createObjectURL(blob);
    var a = document.createElement('a');
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    setTimeout(function () { URL.revokeObjectURL(url); }, 3000);
  };

  ZY.initShell = async function (active) {
    var me = await ZY.api('/api/me');
    window.currentUser = me;
    var mobile = ZY.isMobile();
    if (mobile) document.body.classList.add('mobile-entry');
    var items = [
      { key: 'dashboard', href: '/dashboard', label: '看板', roles: ['管理员'] },
      { key: 'inbound', href: '/inbound', label: '原粮入库', roles: ['管理员', '入库员'] },
      { key: 'production', href: '/production', label: '生产记录', roles: ['管理员', '生产员'] },
      { key: 'outbound', href: '/outbound', label: '出库单', roles: ['管理员', '出库员'] },
      { key: 'inventory', href: '/inventory', label: '库存查询', roles: ['管理员'] },
      { key: 'inspection', href: '/inspection', label: '出厂检验中心', roles: ['管理员'] },
      { key: 'records', href: '/records', label: '报表导出', roles: ['管理员'] },
      { key: 'admin', href: '/admin', label: '系统管理', roles: ['管理员'] }
    ];
    if (mobile) {
      var entryKeys = ['inbound', 'production', 'outbound'];
      items = items.filter(function (it) { return entryKeys.indexOf(it.key) >= 0; });
    }
    var navHtml = '';
    items.forEach(function (it) {
      if (it.roles.indexOf(me.role) >= 0) {
        navHtml += '<a href="' + it.href + '" class="' + (it.key === active ? 'active' : '') + '">' + it.label + '</a>';
      }
    });
    var header = document.getElementById('app-header');
    if (header) {
      header.innerHTML =
        '<header class="topbar">' +
          '<div class="brand"><b>志盈米业 ERP</b><span>' + (mobile ? '手机录入端 · 仅限录入' : '局域网进销存') + '</span></div>' +
          '<div class="userbox"><span>' + ZY.esc(me.display_name || me.username) + '（' + ZY.esc(me.role) + '）</span>' +
          '<a class="btn btn-sm btn-ghost" href="/account">修改密码</a>' +
          '<button class="btn btn-sm" id="zyLogoutBtn" type="button">退出</button></div>' +
        '</header>' +
        '<nav class="mainnav">' + navHtml + '</nav>';
      document.getElementById('zyLogoutBtn').addEventListener('click', async function () {
        await ZY.api('/api/logout', { method: 'POST' });
        location.href = '/login';
      });
    }
    return me;
  };

  ZY.homeForRole = function (role) {
    if (role === '生产员') return '/production';
    if (role === '出库员') return '/outbound';
    if (role === '入库员') return '/inbound';
    return '/dashboard';
  };

  ZY.requireRole = function (roles) {
    if (!window.currentUser || roles.indexOf(window.currentUser.role) < 0) {
      ZY.toast('当前角色没有访问此页面的权限');
      var role = window.currentUser && window.currentUser.role;
      setTimeout(function () { location.href = ZY.isMobile() ? '/entry' : ZY.homeForRole(role); }, 800);
      return false;
    }
    return true;
  };

  ZY.showModal = function (html) {
    var mask = document.getElementById('zy-modal');
    if (!mask) {
      mask = document.createElement('div');
      mask.id = 'zy-modal';
      mask.className = 'modal-mask';
      mask.innerHTML = '<div class="modal" id="zy-modal-body"></div>';
      document.body.appendChild(mask);
      mask.addEventListener('click', function (e) { if (e.target === mask) mask.classList.remove('open'); });
    }
    document.getElementById('zy-modal-body').innerHTML = html;
    mask.classList.add('open');
    return mask;
  };
  ZY.closeModal = function () {
    var mask = document.getElementById('zy-modal');
    if (mask) mask.classList.remove('open');
  };
})();