/* The review on the data node's page (quantlab/live/data_page.py): the queue from GET /review, the prices around the picked
   item from GET /review/prices, a verdict by POST /review/verdict, taken back by POST /review/undo. The head, the figures
   and the log are drawn by the server and asked again every QL_REFRESH seconds (GET /part/top, /part/nodes, /part/bottom).
   Everything from the data is set as text, never as markup. */
(function () {
  'use strict';
  var PAGE = 12, LONG = 5;
  var FILTERS = [['all', 'All'], ['high', 'High priority'], ['split', 'Splits'], ['cap', 'Market caps'], ['price', 'Prices'], ['dividend', 'Dividends']];
  var ASK = {
    split: 'Did this split happen on this day, with this ratio?',
    cap: 'Is the market cap right? Usually the share count is the broken part.',
    price: 'Did the stock really close there on these days?',
    dividend: 'Was this amount paid per share, going ex on this day?'
  };
  var EXTRA = { split: 'Split', cap: 'Cap / day before', price: 'Close / day before', dividend: 'Dividend' };
  var PILL = { real: 'pill pill-up', wrong: 'pill pill-down', 'not a stock': 'pill' };
  var queue = document.getElementById('queue'), box = document.getElementById('item');
  var s = { items: [], meaning: {}, notes: 0, filter: 'all', page: 0, sel: null, given: {}, prices: {}, error: '', sending: false };

  function el(tag, cls, text) {
    var x = document.createElement(tag);
    if (cls) x.className = cls;
    if (text !== undefined && text !== null) x.textContent = text;
    return x;
  }
  function add(parent) {
    for (var i = 1; i < arguments.length; i++) if (arguments[i]) parent.appendChild(arguments[i]);
    return parent;
  }
  function key(i) { return [i.kind, i.sid, i.first, i.last].join('|'); }
  function days(i) { return i.first === i.last ? i.first : i.first + ' to ' + (i.first.slice(0, 4) === i.last.slice(0, 4) ? i.last.slice(5) : i.last); }
  function busy() { var st = document.getElementById('state'); return !st || st.dataset.busy === '1'; }
  function match(i) { return s.filter === 'all' || (s.filter === 'high' ? i.priority === 'high' : i.kind === s.filter); }
  function shown() { return s.items.filter(match); }
  function count(f) { return s.items.filter(function (i) { return f === 'all' || (f === 'high' ? i.priority === 'high' : i.kind === f); }).length; }
  function num(v, digits) { return v === null || v === undefined ? '—' : Number(v).toLocaleString('en-US', { maximumFractionDigits: digits, minimumFractionDigits: Math.min(2, digits) }); }
  function cap(v) {
    if (v === null || v === undefined) return '—';
    var units = [[1e12, 'T'], [1e9, 'B'], [1e6, 'M']];
    for (var u = 0; u < units.length; u++) if (v >= units[u][0]) return '$' + (v / units[u][0]).toPrecision(3) + units[u][1];
    return '$' + Math.round(v).toLocaleString('en-US');
  }
  function times(a, b) {
    if (!a || !b) return '';
    var r = a / b;
    return (r >= 100 ? Math.round(r).toLocaleString('en-US') : r.toFixed(2)) + 'x';
  }
  function ratio(r) { return r >= 1 ? r.toPrecision(3).replace(/\.?0+$/, '') + ':1' : '1:' + (1 / r).toPrecision(3).replace(/\.?0+$/, ''); }

  // -- The queue --
  function drawQueue() {
    queue.textContent = '';
    var rows = shown(), pages = Math.max(1, Math.ceil(rows.length / PAGE));
    s.page = Math.min(s.page, pages - 1);
    var from = s.page * PAGE, part = rows.slice(from, from + PAGE);
    var head = add(el('div', 'ph'), el('h2', '', 'Review queue'), el('span', 'grow'),
      el('span', 'num', rows.length ? 'most traded first · ' + (from + 1) + '–' + (from + part.length) + ' of ' + rows.length.toLocaleString('en-US') : '0 waiting'));
    var tabs = el('div', 'tabs');
    FILTERS.forEach(function (f) {
      var b = add(el('button', 'tab', f[1] + ' '), el('span', 'num', count(f[0]).toLocaleString('en-US')));
      b.type = 'button';
      b.setAttribute('aria-current', s.filter === f[0] ? 'page' : 'false');
      b.addEventListener('click', function () { s.filter = f[0]; s.page = 0; pick(shown()[0] || null); });
      tabs.appendChild(b);
    });
    add(queue, head, tabs);
    if (!s.items.length) {
      add(queue, el('div', 'empty', 'Nothing is waiting for a verdict. The rules look at every update; what they leave out shows up here.'));
    } else {
      var note = el('div', 'note');
      add(note, document.createTextNode('These values were left out of the data because a rule found them suspect. Leaving one unjudged is safe: it stays out. '),
        el('b', '', 'Real'), document.createTextNode(' puts it back into every backtest; '), el('b', '', 'wrong'), document.createTextNode(' keeps it out for good.'));
      var cols = el('div', 'q-head');
      ['Symbol', 'Kind', 'Days', 'Priority', 'What the rule saw', 'Verdict'].forEach(function (c) { cols.appendChild(el('span', '', c)); });
      add(queue, note, cols);
      if (!part.length) add(queue, el('div', 'empty', 'Nothing of this kind is waiting.'));
      part.forEach(function (i) {
        var given = s.given[key(i)], row = el('button', 'q-row');
        row.type = 'button';
        row.setAttribute('aria-current', s.sel && key(s.sel) === key(i) ? 'true' : 'false');
        add(row, el('b', '', i.symbol || '#' + i.sid), el('span', 'pill', i.kind), el('span', 'num', days(i)),
          el('span', 'num' + (i.priority === 'high' ? ' c-warn' : ''), i.priority || ''), el('span', 'why', i.reason),
          given ? el('span', PILL[given], given) : el('span'));
        row.addEventListener('click', function () { pick(i); });
        queue.appendChild(row);
      });
      var prev = el('button', 'link', '← Previous'), next = el('button', 'link', 'Next ' + PAGE + ' →');
      prev.type = next.type = 'button';
      prev.disabled = s.page === 0; next.disabled = s.page >= pages - 1;
      prev.addEventListener('click', function () { s.page--; drawQueue(); });
      next.addEventListener('click', function () { s.page++; drawQueue(); });
      add(queue, add(el('div', 'q-foot'), el('span', '', 'Page ' + (s.page + 1) + ' of ' + pages.toLocaleString('en-US')),
        s.notes ? el('span', '', '· ' + s.notes + ' notes: uv run ql data review') : null, el('span', 'grow'), prev, next));
    }
  }

  // -- The picked item --
  function pick(i) {
    s.sel = i; s.error = '';
    if (i) {
      var at = shown().findIndex(function (x) { return key(x) === key(i); });
      if (at >= 0) s.page = Math.floor(at / PAGE);
    }
    drawQueue(); drawItem();
    if (i && !s.prices[key(i)]) {
      var k = key(i);
      fetch('/review/prices?kind=' + i.kind + '&sid=' + i.sid + '&first=' + i.first + '&last=' + i.last)
        .then(function (r) { return r.ok ? r.json() : Promise.reject(new Error('the prices could not be read (' + r.status + ')')); })
        .then(function (d) { s.prices[k] = d.prices; if (s.sel && key(s.sel) === k) drawItem(); })
        .catch(function (e) { s.prices[k] = []; if (s.sel && key(s.sel) === k) { s.error = e.message; drawItem(); } });
    }
  }
  function nextOpen() {
    var rows = shown(), at = rows.findIndex(function (x) { return s.sel && key(x) === key(s.sel); });
    var rest = rows.slice(at + 1).concat(rows.slice(0, Math.max(at, 0)));
    return rest.find(function (x) { return !s.given[key(x)]; }) || null;
  }
  function drawItem() {
    var i = s.sel;
    box.textContent = '';
    box.hidden = !i;
    if (!i) return;
    var k = key(i), given = s.given[k], rows = s.prices[k], note = document.getElementById('note');
    var typed = note ? note.value : '';
    add(box, add(el('div', 'ph'), el('h2', 'num', i.symbol || '#' + i.sid), el('span', 'grow'), el('span', 'pill', i.kind), el('span', 'num', days(i))));
    add(box, add(el('div', 'ask'), el('small', '', 'The question'), el('strong', '', ASK[i.kind]), el('span', '', i.reason)));
    var head = el('div', 'px-head');
    ['Date', 'Close', 'Market cap', EXTRA[i.kind]].forEach(function (c) { head.appendChild(el('span', '', c)); });
    box.appendChild(head);
    if (!rows) box.appendChild(el('div', 'empty', 'Reading the prices ...'));
    else if (!rows.length) box.appendChild(el('div', 'empty', 'No prices around these days.'));
    else rows.forEach(function (p, n) {
      var before = n ? rows[n - 1] : null, extra = '', inside = rows.filter(function (r) { return r.flagged; }).length;
      var at = rows.slice(0, n).filter(function (r) { return r.flagged; }).length;       // a long run: its first and last LONG days
      if (p.flagged && inside > 2 * LONG + 2 && at >= LONG && at < inside - LONG) {
        if (at === LONG) add(box, add(el('div', 'px px-flag'), el('span', '', '…'), el('span', ''), el('span', ''), el('span', '', (inside - 2 * LONG) + ' more days')));
        return;
      }
      if (i.kind === 'cap') extra = before ? times(p.market_cap, before.market_cap) : '';
      else if (i.kind === 'price') extra = before ? times(p.close, before.close) : '';
      else if (i.kind === 'split') extra = p.split_ratio ? ratio(p.split_ratio) : '';
      else extra = p.dividend === null ? '' : num(p.dividend, 4);
      add(box, add(el('div', 'px' + (p.flagged ? ' px-flag' : '')), el('span', '', p.date), el('span', '', num(p.close, 4)), el('span', '', cap(p.market_cap)), el('span', '', extra)));
    });
    box.appendChild(el('div', 'note', 'Raw closes, three trading days each side. The shaded days are the ones left out.'));
    var m = s.meaning[i.kind] || {}, means = el('div', 'means');
    add(means, add(el('div'), el('b', 'c-up', 'real'), el('span', '', m.real || '')), add(el('div'), el('b', 'c-down', 'wrong'), el('span', '', m.wrong || '')));
    box.appendChild(means);
    if (s.error) { var alert = el('div', 'alert', s.error); alert.setAttribute('role', 'alert'); alert.style.marginTop = '16px'; box.appendChild(alert); }
    if (given) {
      var undo = el('button', 'btn btn-quiet', 'Undo'), next = el('button', 'btn', 'Next →');
      undo.type = next.type = 'button';
      undo.disabled = s.sending || busy();
      undo.addEventListener('click', function () { send('/review/undo', i, given, ''); });
      next.addEventListener('click', function () { pick(nextOpen() || i); });
      add(box, add(el('div', 'recorded'), el('span', PILL[given], given), el('span', '', 'Recorded. It takes effect at the next update.'), el('span', 'grow'), undo, next));
      return;
    }
    var form = el('div', 'judge'), label = el('label', '', 'Note or source (optional; kept with the verdict)'), input = el('input');
    label.htmlFor = 'note'; input.id = 'note'; input.type = 'text'; input.maxLength = 500; input.value = typed;
    input.placeholder = 'e.g. 10-Q cover: 75.2M shares outstanding';
    var btns = el('div', 'btns');
    [['Real', 'btn btn-real', 'real'], ['Wrong', 'btn btn-wrong', 'wrong'], ['Not a stock', 'btn', 'not a stock']].forEach(function (b) {
      var x = el('button', b[1], b[0]);
      x.type = 'button'; x.disabled = s.sending || busy();
      x.addEventListener('click', function () { send('/review/verdict', i, b[2], input.value.trim()); });
      btns.appendChild(x);
    });
    var skip = el('button', 'btn btn-quiet', 'Skip');
    skip.type = 'button';
    skip.addEventListener('click', function () { pick(nextOpen() || i); });
    add(btns, el('span', 'grow'), skip);
    add(box, add(form, label, input, btns, el('small', '', busy() ? 'The data node is writing the data: a verdict can be recorded when it has finished.'
      : 'Recorded in reviews.csv beside the data. Nothing in the data changes until the next update.')));
  }
  function send(url, i, verdict, note) {
    s.sending = true; s.error = ''; drawItem();
    fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ kind: i.kind, sid: i.sid, first: i.first, last: i.last, verdict: verdict, note: note, reason: i.reason, symbol: i.symbol }) })
      .then(function (r) { return r.json().then(function (d) { return r.ok ? d : Promise.reject(new Error(typeof d.detail === 'string' ? d.detail : 'the verdict was refused (' + r.status + ')')); }); })
      .then(function () {
        var undone = url === '/review/undo';
        s.items.forEach(function (x) {                       // "not a stock" is about the security: every item of it
          if (key(x) === key(i) || (verdict === 'not a stock' && x.sid === i.sid)) { if (undone) delete s.given[key(x)]; else s.given[key(x)] = verdict; }
        });
        refresh();
      })
      .catch(function (e) { s.error = e.message; })
      .then(function () { s.sending = false; drawQueue(); drawItem(); });
  }

  // -- The parts the server draws --
  function refresh() {
    ['top', 'nodes', 'bottom'].forEach(function (id) {
      fetch('/part/' + id).then(function (r) { return r.ok ? r.text() : Promise.reject(); })
        .then(function (html) {
          var was = busy();
          document.getElementById(id).innerHTML = html;    // drawn and escaped by the server (data_page.py), the same as at load
          if (id === 'top' && was !== busy()) drawItem();
        }).catch(function () {});
    });
  }
  function load() {
    fetch('/review').then(function (r) { return r.ok ? r.json() : Promise.reject(new Error(r.status === 404 ? 'No data yet: the queue appears when the first load has finished.' : 'The queue could not be read (' + r.status + ').')); })
      .then(function (d) {
        s.items = d.items.filter(function (i) { return i.kind !== 'note'; });
        s.notes = d.items.length - s.items.length;
        s.meaning = d.meaning;
        pick(s.items[0] || null);
      })
      .catch(function (e) { queue.textContent = ''; queue.appendChild(el('div', 'empty', e.message)); box.hidden = true; });
  }
  load();
  setInterval(refresh, (window.QL_REFRESH || 30) * 1000);
})();
