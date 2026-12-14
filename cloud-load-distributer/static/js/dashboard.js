(function () {
  'use strict';

  var $ = function (id) { return document.getElementById(id); };
  var esc = function (s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  };
  var fmt = function (n) { return Number(n || 0).toLocaleString(); };

  var VIEWS = { overview: 'Overview', servers: 'Servers', reports: 'Reports', health: 'Health log', settings: 'Settings' };
  var ALGO_NAMES = { round_robin: 'Round robin', least_connections: 'Least connections' };
  var view = 'overview';
  var busy = false;

  /* ---------- API helpers ---------- */
  function api(url, opt) {
    return fetch(url, opt).then(function (r) {
      if (r.status === 401) { location.href = '/login'; return new Promise(function () {}); }
      return r.json().catch(function () { return null; }).then(function (data) {
        if (!r.ok) {
          var err = new Error((data && data.error) || 'Something went wrong. Try again.');
          err.data = data;
          throw err;
        }
        return data;
      });
    });
  }
  function post(url, body) {
    return api(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  }

  /* ---------- toast ---------- */
  function toast(msg, isErr) {
    var el = document.createElement('div');
    el.className = 'toast' + (isErr ? ' err' : '');
    el.textContent = msg;
    $('toasts').appendChild(el);
    setTimeout(function () { el.remove(); }, isErr ? 6000 : 3500);
  }

  /* ---------- charts ---------- */
  Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
  Chart.defaults.font.size = 12;
  Chart.defaults.color = '#5a6a7a';
  Chart.defaults.borderColor = '#e8edf1';

  var charts = {};
  function barChart(id, color) {
    return new Chart($(id), {
      type: 'bar',
      data: { labels: [], datasets: [{ data: [], backgroundColor: color, borderRadius: 4, maxBarThickness: 56 }] },
      options: {
        responsive: true, maintainAspectRatio: false, animation: { duration: 300 },
        plugins: { legend: { display: false } },
        scales: { x: { grid: { display: false } }, y: { beginAtZero: true, ticks: { precision: 0 } } }
      }
    });
  }
  charts.timeline = new Chart($('c-timeline'), {
    type: 'line',
    data: {
      labels: [],
      datasets: [
        { label: 'Requests', data: [], borderColor: '#1f5bff', backgroundColor: 'rgba(31,91,255,.10)', fill: true, tension: 0.3, pointRadius: 0, borderWidth: 2 },
        { label: 'Errors (5xx)', data: [], borderColor: '#c8332b', backgroundColor: '#c8332b', tension: 0.3, pointRadius: 0, borderWidth: 2 }
      ]
    },
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: 'index', intersect: false },
      plugins: { legend: { position: 'bottom', labels: { boxWidth: 14, boxHeight: 3 } } },
      scales: { x: { grid: { display: false }, ticks: { maxTicksLimit: 6, maxRotation: 0 } }, y: { beginAtZero: true, ticks: { precision: 0 } } }
    }
  });
  charts.req = barChart('c-req', '#1f5bff');
  charts.resp = barChart('c-resp', '#183350');

  /* ---------- rendering ---------- */
  function emptyRow(cols, title, text) {
    return '<tr><td class="empty" colspan="' + cols + '"><strong>' + esc(title) + '</strong>' + text + '</td></tr>';
  }

  function setAlgo(a) {
    document.querySelectorAll('#algo button').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.dataset.algo === a));
    });
    $('f-algo').textContent = ALGO_NAMES[a] || a;
  }

  function renderStats(d) {
    var total = d.total_requests, servers = d.servers;
    var healthy = servers.filter(function (s) { return s.status === 'healthy'; }).length;

    $('k-total').textContent = fmt(total);
    $('k-rpm').textContent = fmt(d.requests_last_minute);
    $('k-avg').textContent = d.avg_latency;
    $('k-err').textContent = fmt(d.errors);
    $('k-err-rate').textContent = (total ? (100 * d.errors / total).toFixed(1) : '0.0') + '%';
    $('k-err-wrap').className = 'k-value' + (d.errors > 0 ? ' bad' : '');
    var kh = $('k-healthy');
    kh.textContent = healthy + '/' + servers.length;
    kh.className = 'k-value' + (servers.length && healthy === servers.length ? ' ok' : (servers.length && healthy === 0 ? ' bad' : ''));
    setAlgo(d.algorithm);

    // server load list (overview)
    var sum = servers.reduce(function (a, s) { return a + s.total_requests; }, 0);
    $('load-list').innerHTML = servers.length ? servers.map(function (s) {
      var share = sum ? Math.round(100 * s.total_requests / sum) : 0;
      return '<li class="load-row' + (s.status === 'healthy' ? '' : ' down') + '">' +
        '<div class="load-top"><div class="load-name"><span class="dot ' + esc(s.status) + '"></span><span>' + esc(s.name) + '</span></div>' +
        '<span class="load-share">' + share + '%</span></div>' +
        '<div class="load-bar"><b style="width:' + share + '%"></b></div>' +
        '<div class="load-meta"><span>' + fmt(s.total_requests) + ' requests</span>' +
        '<span>' + s.active_conn + ' active, ' + s.response_ms + ' ms</span></div></li>';
    }).join('') :
      '<li class="empty"><strong>No servers yet</strong>Add a backend on the <a href="#servers">Servers</a> page.</li>';

    // charts
    var labels = servers.map(function (s) { return s.name; });
    charts.req.data.labels = labels;
    charts.req.data.datasets[0].data = servers.map(function (s) { return s.total_requests; });
    charts.req.update();
    charts.resp.data.labels = labels;
    charts.resp.data.datasets[0].data = servers.map(function (s) { return s.response_ms; });
    charts.resp.update();

    // recent requests
    $('recent').innerHTML = d.recent.length ? d.recent.map(function (r) {
      return '<tr><td class="mono">' + esc(r.ts) + '</td><td class="mono">' + esc(r.client_ip) + '</td>' +
        '<td class="mono">' + esc(r.server_url) + '</td>' +
        '<td><span class="code' + (r.status_code >= 500 ? ' err' : '') + '">' + r.status_code + '</span></td>' +
        '<td class="num">' + r.latency_ms + ' ms</td></tr>';
    }).join('') : emptyRow(5, 'No requests yet', 'Select Send test traffic, or call the /lb/ address from a client.');

    // servers table
    $('servers-count').textContent = servers.length ? healthy + ' of ' + servers.length + ' healthy' : '';
    $('servers').innerHTML = servers.length ? servers.map(function (s) {
      return '<tr><td><strong>' + esc(s.name) + '</strong></td><td class="mono">' + esc(s.url) + '</td>' +
        '<td><span class="pill ' + esc(s.status) + '">' + esc(s.status) + '</span></td>' +
        '<td class="num">' + s.response_ms + '</td><td class="num">' + s.active_conn + '</td>' +
        '<td class="num">' + fmt(s.total_requests) + '</td><td class="mono">' + esc(s.last_checked || 'Not checked yet') + '</td>' +
        '<td class="num"><button class="btn btn-secondary btn-small" data-remove="' + s.id + '" data-name="' + esc(s.name) + '" aria-label="Remove ' + esc(s.name) + '">Remove</button></td></tr>';
    }).join('') : emptyRow(8, 'No backend servers', 'Add your first server above to start distributing traffic.');
  }

  function renderTimeline(t) {
    charts.timeline.data.labels = t.labels;
    charts.timeline.data.datasets[0].data = t.requests;
    charts.timeline.data.datasets[1].data = t.errors;
    charts.timeline.update('none');
  }

  function renderReport(rows) {
    $('report').innerHTML = rows.length ? rows.map(function (r) {
      return '<tr><td class="mono">' + esc(r.server_url) + '</td><td class="num">' + fmt(r.requests) + '</td>' +
        '<td class="num">' + r.avg_latency + '</td><td class="num">' + r.max_latency + '</td>' +
        '<td class="num">' + fmt(r.errors) + '</td><td class="num">' + r.error_rate + '%</td></tr>';
    }).join('') : emptyRow(6, 'No requests yet', 'The report fills in once traffic goes through the distributer.');
  }

  function renderHealth(rows) {
    $('health').innerHTML = rows.length ? rows.map(function (r) {
      return '<tr><td class="mono">' + esc(r.ts) + '</td><td class="mono">' + esc(r.server_url) + '</td>' +
        '<td><span class="pill ' + esc(r.status) + '">' + esc(r.status) + '</span></td>' +
        '<td class="num">' + r.response_ms + '</td></tr>';
    }).join('') : emptyRow(4, 'No health checks yet', 'Add a server and the monitor starts checking it within 5 seconds.');
  }

  /* ---------- live status + polling ---------- */
  function markLive(ok) {
    var el = $('live');
    el.classList.toggle('stale', !ok);
    $('live-text').textContent = ok ? 'Live, updated ' + new Date().toLocaleTimeString() : 'Connection lost, retrying';
  }

  function tick() {
    if (busy) return Promise.resolve();
    busy = true;
    return api('/api/stats').then(function (s) {
      renderStats(s);
      if (view === 'overview') return api('/api/timeline').then(renderTimeline);
      if (view === 'reports') return api('/api/report').then(renderReport);
      if (view === 'health') return api('/api/health_logs?limit=50').then(renderHealth);
    }).then(function () { markLive(true); })
      .catch(function () { markLive(false); })
      .then(function () { busy = false; });
  }
  setInterval(function () { if (!document.hidden) tick(); }, 3000);
  document.addEventListener('visibilitychange', function () { if (!document.hidden) tick(); });

  /* ---------- views ---------- */
  function showView() {
    var v = location.hash.slice(1);
    if (!VIEWS[v]) v = 'overview';
    view = v;
    document.querySelectorAll('.view').forEach(function (s) { s.hidden = s.id !== 'view-' + v; });
    document.querySelectorAll('.nav a').forEach(function (a) {
      if (a.dataset.view === v) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
    $('page-title').textContent = VIEWS[v];
    document.title = VIEWS[v] + ' - Load Distributer';
    Object.keys(charts).forEach(function (k) { charts[k].resize(); });
    tick();
  }
  window.addEventListener('hashchange', showView);

  /* ---------- actions ---------- */
  document.querySelectorAll('#algo button').forEach(function (b) {
    b.addEventListener('click', function () {
      post('/api/algorithm', { algorithm: b.dataset.algo }).then(function (r) {
        setAlgo(r.algorithm);
        toast('Algorithm set to ' + ALGO_NAMES[r.algorithm] + '.');
      }).catch(function (e) { toast(e.message, true); });
    });
  });

  $('btn-traffic').addEventListener('click', function () {
    var btn = this;
    btn.disabled = true; btn.textContent = 'Sending…';
    post('/api/test_traffic', { count: 50 }).then(function (r) {
      toast('Sent ' + r.sent + ' test requests. ' + r.ok + ' succeeded' + (r.failed ? ', ' + r.failed + ' failed.' : '.'), r.failed > 0);
    }).catch(function (e) { toast(e.message, true); })
      .then(function () { btn.disabled = false; btn.textContent = 'Send test traffic'; busy = false; tick(); });
  });

  $('add-form').addEventListener('submit', function (ev) {
    ev.preventDefault();
    var name = $('s-name').value.trim(), url = $('s-url').value.trim(), msg = $('add-msg');
    msg.textContent = '';
    if (!name || !url) { msg.textContent = 'Enter both a name and a URL.'; return; }
    post('/api/servers', { name: name, url: url }).then(function () {
      $('s-name').value = ''; $('s-url').value = '';
      toast('Added ' + name + '.');
      busy = false; tick();
    }).catch(function (e) { msg.textContent = e.message; });
  });

  function confirmRemove(name) {
    return new Promise(function (resolve) {
      var d = $('confirm');
      $('confirm-name').textContent = name;
      d.returnValue = 'no';
      d.addEventListener('close', function () { resolve(d.returnValue === 'yes'); }, { once: true });
      d.showModal();
    });
  }
  $('servers').addEventListener('click', function (ev) {
    var b = ev.target.closest('[data-remove]');
    if (!b) return;
    var id = b.dataset.remove, name = b.dataset.name;
    confirmRemove(name).then(function (yes) {
      if (!yes) return;
      return api('/api/servers/' + id, { method: 'DELETE' }).then(function () {
        toast('Removed ' + name + '.');
        busy = false; tick();
      });
    }).catch(function (e) { toast(e.message, true); });
  });

  $('user-form').addEventListener('submit', function (ev) {
    ev.preventDefault();
    var msg = $('un-msg'), nu = $('un-new').value.trim(), pw = $('un-pass').value;
    msg.className = 'form-msg err';
    if (!/^[A-Za-z0-9_.-]{3,20}$/.test(nu)) { msg.textContent = 'Username must be 3-20 characters: letters, numbers, dot, dash or underscore.'; return; }
    if (!pw) { msg.textContent = 'Enter your current password to confirm.'; return; }
    post('/api/username', { username: nu, password: pw }).then(function (r) {
      msg.className = 'form-msg ok';
      msg.textContent = 'Username saved. Use it the next time you sign in.';
      $('un-pass').value = '';
      var who = document.querySelector('.who strong'); if (who) who.textContent = r.username;
    }).catch(function (e) { msg.textContent = e.message; });
  });

  $('pw-form').addEventListener('submit', function (ev) {
    ev.preventDefault();
    var msg = $('pw-msg'), cur = $('pw-current').value, nw = $('pw-new').value, rep = $('pw-repeat').value;
    msg.className = 'form-msg err';
    if (nw.length < 8) { msg.textContent = 'New password must be at least 8 characters.'; return; }
    if (nw !== rep) { msg.textContent = 'The two new passwords do not match.'; return; }
    post('/api/password', { current: cur, 'new': nw }).then(function () {
      msg.className = 'form-msg ok';
      msg.textContent = 'Password saved. Use it the next time you sign in.';
      $('pw-form').reset();
    }).catch(function (e) { msg.textContent = e.message; });
  });

  $('curl-cmd').textContent = 'curl -i ' + location.origin + '/lb/';
  $('btn-copy').addEventListener('click', function () {
    var text = $('curl-cmd').textContent;
    var done = function () { toast('Copied.'); };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(text).then(done, function () { toast('Copy failed. Select the text and copy it.', true); });
    } else {
      var ta = document.createElement('textarea');
      ta.value = text; document.body.appendChild(ta); ta.select();
      try { document.execCommand('copy'); done(); } catch (e) { toast('Copy failed. Select the text and copy it.', true); }
      ta.remove();
    }
  });

  setAlgo(document.body.dataset.algorithm);
  showView();
})();
