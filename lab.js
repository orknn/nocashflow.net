/* Numbers Lab. Plain JS, no library. Formulas are spelled out on the page. */
(function () {
  var root = document.querySelector('[data-lab]'); if (!root) return;
  var T = JSON.parse(root.getAttribute('data-lab')), tr = document.documentElement.lang === 'tr', L = tr ? 'tr-TR' : 'en-US';
  var $ = function (i) { return document.getElementById(i); };
  var n = function (v, d) { return v.toLocaleString(L, { minimumFractionDigits: d, maximumFractionDigits: d }); };
  var pct = function (v) { return tr ? '%' + v : v + '%'; };
  var on = function (ids, f) { ids.forEach(function (i) { $(i).addEventListener('input', f); }); f(); };
  var still = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  /* 1. waiting cost */
  on(['lab-mw', 'lab-mo'], function () {
    var mw = +$('lab-mw').value, mo = +$('lab-mo').value, spent = mw * 11.35 * 0.5, pm = spent * 0.08 / 12;
    $('lab-mw-o').textContent = mw + ' MW'; $('lab-mo-o').textContent = mo + ' ' + T.unit_mo;
    $('lab-cost').textContent = n(pm * mo, 1);
    $('lab-pm').textContent = tr ? n(pm, 1) + ' mn $' : '$' + n(pm, 1) + 'M';
    $('lab-sp').textContent = tr ? n(spent, 0) + ' mn $' : '$' + n(spent, 0) + 'M';
  });

  /* 2. waterfall */
  var NS = 'http://www.w3.org/2000/svg', svg = $('lab-wf'), X = [20, 160, 300, 440], W = 100, els = [];
  function el(tag, a) { var e = document.createElementNS(NS, tag); for (var k in a) e.setAttribute(k, a[k]); svg.appendChild(e); return e; }
  el('line', { x1: 0, x2: 560, y1: 230, y2: 230, 'class': 'ax' });
  [T.b, T.pr, T.qt, T.ac].forEach(function (t, i) {
    var o = { r: el('rect', { x: X[i], width: W, rx: 3 }), v: el('text', { x: X[i] + W / 2, 'text-anchor': 'middle' }) };
    el('text', { x: X[i] + W / 2, y: 254, 'text-anchor': 'middle', 'class': 'x' }).textContent = t;
    if (i < 3) o.l = el('line', { x1: X[i] + W, x2: X[i + 1] });
    els.push(o);
  });
  on(['lab-ap', 'lab-aq'], function () {
    var ap = +$('lab-ap').value, aq = +$('lab-aq').value, B = 10, P = (ap - 10000) * aq / 1e6, Q = (aq - 1000) * 10000 / 1e6, A = ap * aq / 1e6;
    $('lab-ap-o').textContent = tr ? n(ap, 0) + ' €' : '€' + n(ap, 0); $('lab-aq-o').textContent = n(aq, 0);
    var top = Math.max(B, B + P, A, 13) * 1.02, y = function (v) { return 230 - v / top * 196; };
    var sg = function (v) { return (v > 0 ? '+' : v < 0 ? '−' : '') + n(Math.abs(v), 1); };
    var rows = [[0, B, n(B, 1), 'base', B], [B, B + P, sg(P), P > 0 ? 'bad' : 'good', B + P], [B + P, A, sg(Q), Q > 0 ? 'bad' : 'good', A], [0, A, n(A, 1), 'base', A]];
    rows.forEach(function (r, i) {
      var hi = Math.max(r[0], r[1]), lo = Math.min(r[0], r[1]), h = Math.max(1.5, y(lo) - y(hi));
      els[i].r.setAttribute('y', y(hi)); els[i].r.setAttribute('height', h); els[i].r.style.y = y(hi) + 'px'; els[i].r.style.height = h + 'px';
      els[i].r.setAttribute('class', r[3]); els[i].v.setAttribute('y', y(hi) - 9); els[i].v.textContent = r[2];
      if (els[i].l) { els[i].l.setAttribute('y1', y(r[4])); els[i].l.setAttribute('y2', y(r[4])); }
    });
    svg.setAttribute('aria-label', T.chartaria + ', € M: ' + rows.map(function (r, i) { return [T.b, T.pr, T.qt, T.ac][i] + ' ' + r[2]; }).join(', '));
  });
  if (!still && 'IntersectionObserver' in window) {
    svg.classList.add('pre');
    var io = new IntersectionObserver(function (e) { if (e[0].isIntersecting) { io.disconnect(); svg.classList.remove('pre'); } }, { threshold: 0.35 });
    io.observe(svg);
  }

  /* 3. guess, then look */
  var shown = false;
  function say() { var d = Math.abs(+$('lab-g').value - 3); $('lab-msg').textContent = T.ans + ' ' + (d <= 3 ? T.near : T.far.replace('{n}', d)); }
  on(['lab-g'], function () { var v = $('lab-g').value; $('lab-g-o').textContent = pct(v); $('lab-gv').textContent = pct(v); $('lab-gb').style.width = v + '%'; if (shown) say(); });
  $('lab-go').addEventListener('click', function () { shown = true; $('lab-rb').style.width = '3%'; $('lab-rv').textContent = pct(3); say(); });

  /* 4. treemap, $ million a year (Epoch AI) */
  var V = [5021, 1387, 1167, 594, 143, 120, 40, 39], S = V.reduce(function (a, b) { return a + b; }, 0), tm = $('lab-tm');
  function rect(ids, x, y, w, h, col) {
    var s = ids.reduce(function (a, i) { return a + V[i]; }, 0), p = 0;
    return ids.map(function (i) { var f = V[i] / s, r = col ? [i, x, y + p * h, w, h * f] : [i, x + p * w, y, w * f, h]; p += f; return r; });
  }
  var w0 = V[0] / S, r1 = V[1] + V[2], rest = S - V[0], h1 = r1 / rest, w3 = V[3] / (rest - r1), rx = w0 + (1 - w0) * w3, rw = (1 - w0) * (1 - w3);
  var h4 = (V[4] + V[5]) / (V[4] + V[5] + V[6] + V[7]);
  var R = [[0, 0, 0, w0, 1]].concat(rect([1, 2], w0, 0, 1 - w0, h1, true), [[3, w0, h1, (1 - w0) * w3, 1 - h1]],
    rect([4, 5], rx, h1, rw, (1 - h1) * h4, false), rect([6, 7], rx, h1 + (1 - h1) * h4, rw, (1 - h1) * (1 - h4), false));
  function pick(i) {
    [].forEach.call(tm.children, function (b) { b.setAttribute('aria-pressed', String(+b.dataset.i === i)); });
    var v = V[i]; $('lab-tv').textContent = v >= 1000 ? (tr ? n(v / 1000, 1) + ' milyar $' : '$' + n(v / 1000, 1) + 'B') : (tr ? n(v, 0) + ' mn $' : '$' + n(v, 0) + 'M');
    var s = n(v / S * 100, v / S < .01 ? 1 : 0);
    $('lab-tt').textContent = T.items[i] + ', ' + T.yr + ' · ' + (tr ? T.share + ' ' + pct(s) : pct(s) + ' ' + T.share);
  }
  R.forEach(function (r) {
    var b = document.createElement('button'); b.type = 'button'; b.dataset.i = r[0];
    ['left', 'top', 'width', 'height'].forEach(function (k, j) { b.style[k] = (r[j + 1] * 100) + '%'; });
    if (r[0] > 3) b.className = 't';
    b.setAttribute('aria-label', T.items[r[0]]); b.title = T.items[r[0]];
    var a = document.createElement('span'); a.textContent = r[0] > 3 ? '' : T.items[r[0]];
    var c = document.createElement('small'); c.textContent = pct(Math.round(V[r[0]] / S * 100));
    b.appendChild(a); b.appendChild(c); b.addEventListener('click', function () { pick(r[0]); }); tm.appendChild(b);
  });
  pick(0);
})();
