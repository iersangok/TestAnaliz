'use strict';
/* Mantik analizoru gorunumu: her satir bir paralel kanal, her kutu bir ajanin isi.
   Kutunun icindeki iz, modelin gercek yazma hizidir; model susarsa iz duzlesir. */
const TOP = 22, BOTTOM = 24, RIGHT = 14;
const css = n => getComputedStyle(document.documentElement).getPropertyValue('--' + n).trim();
let palette;
function loadPalette() {
  palette ??= Object.fromEntries(['on_analiz', 'analist', 'verifier', 'blok', 'son', 'bad', 'on',
    'dim', 'line', 'screen'].map(k => [k, css(k)]));
}

function niceDiv(span) {
  return [2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600].find(d => d * 10 >= span) || 3600;
}

/* Grafikteki noktada hangi is var? Kisa isler icin birkac piksel tolerans. */
function scopeHit(canvas, view, px, py) {
  const lane = Math.floor((py - TOP) / view.laneH), w = canvas.clientWidth - RIGHT, perPx = view.div * 10 / w;
  const t = view.edge - (w - px) * perPx, off = k => Math.max(k.t0 - t, t - (k.t1 ?? view.now), 0);
  return view.tasks.filter(k => k.lane === lane && off(k) <= 5 * perPx).sort((a, b) => off(a) - off(b) || b.t0 - a.t0)[0];
}

/* Yeniden sorulan cagri: beyaz rozet. Boyu zaman olceginden bagimsizdir; ust uste binecek kadar yakin
   olanlar sayisiyla tek rozette toplanir. x: rozetin merkezi, r: sag ucu. */
const BADGE = 8;
function retryMarks(task, xOf) {
  const out = [];
  for (const q of task.retries) {
    const x = xOf(q.t), p = out.at(-1);
    if (p && x - p.r < BADGE + 2) { p.all.push(q); p.r = p.x + BADGE + 11; } else out.push({x, r: x + BADGE, all: [q]});
  }
  return out;
}
function drawBadge(c, x, y, n = 1) {
  const P = palette;
  c.beginPath(); c.arc(x, y, BADGE, Math.PI / 2, Math.PI * 1.5); c.arc(x + (n > 1 ? 11 : 0), y, BADGE, -Math.PI / 2, Math.PI / 2); c.closePath();
  c.fillStyle = P.on; c.fill(); c.strokeStyle = P.screen; c.lineWidth = 1.5; c.stroke();
  c.beginPath(); c.arc(x, y, 4, -Math.PI * .2, Math.PI * 1.4); c.stroke();           // donen ok
  c.beginPath(); c.moveTo(x - 1.6, y - 7); c.lineTo(x + 3, y - 4); c.lineTo(x - 1.6, y - 1); c.closePath(); c.fillStyle = P.screen; c.fill();
  if (n > 1) { c.font = '600 13px Barlow, sans-serif'; c.textAlign = 'center'; c.fillText(n > 9 ? '9+' : n, x + 12, y + .5); c.textAlign = 'left'; }
  c.lineWidth = 1;
}
/* Imlecin altindaki rozet: {task, all} */
function scopeRetry(canvas, view, px, py) {
  const lane = Math.floor((py - TOP) / view.laneH), w = canvas.clientWidth - RIGHT, xOf = t => w - (view.edge - t) / (view.div * 10) * w;
  for (const task of view.tasks) if (task.lane === lane) {
    const m = retryMarks(task, xOf).find(m => px >= m.x - BADGE - 2 && px <= m.r + 2);
    if (m) return {task, all: m.all};
  }
}

/* edge: ekranin sag ucundaki an. Canli izlemede now ile ayni; gecmise kaydirilinca daha eski. */
function drawScope(canvas, view) {
  loadPalette();
  const P = palette, {now, edge, clockAt, div, lanes, laneH, tasks, marks, selected} = view;
  const w = canvas.parentElement.clientWidth, h = TOP + lanes * laneH + BOTTOM;
  const r = devicePixelRatio || 1;
  if (canvas.width !== Math.round(w * r) || canvas.height !== Math.round(h * r)) {
    canvas.width = Math.round(w * r); canvas.height = Math.round(h * r); canvas.style.height = h + 'px';
  }
  const c = canvas.getContext('2d');
  c.setTransform(r, 0, 0, r, 0, 0);
  c.fillStyle = P.screen; c.fillRect(0, 0, w, h);
  const span = div * 10, x = t => w - RIGHT - (edge - t) / span * (w - RIGHT), past = edge < now;
  c.font = '400 14px Barlow, sans-serif'; c.textBaseline = 'middle'; c.lineWidth = 1;
  c.strokeStyle = P.line; c.fillStyle = P.dim; c.textAlign = 'center';
  for (let i = 0; i <= 10; i++) {
    const gx = Math.round(x(edge - i * div)) + .5;
    c.beginPath(); c.moveTo(gx, TOP); c.lineTo(gx, h - BOTTOM); c.stroke();
    if (i && i < 10 && (w > 700 || i % 2 === 0)) c.fillText(past ? clockAt(edge - i * div) : '−' + short(i * div), gx, h - 11);
  }
  c.textAlign = 'right'; c.fillText(past ? clockAt(edge) : 'şimdi', w - 4, h - 11); c.textAlign = 'left';
  // bos kanal: dusuk seviye
  for (let l = 0; l < lanes; l++) {
    const y = Math.round(TOP + (l + .82) * laneH) + .5;
    c.strokeStyle = '#3f4a51'; c.beginPath(); c.moveTo(0, y); c.lineTo(Math.min(w, x(now)), y); c.stroke();
  }
  let free = -Infinity;
  for (const m of marks) {
    const mx = Math.round(x(m.t)) + .5;
    if (mx < 0 || mx > w) continue;
    c.strokeStyle = P.dim; c.setLineDash([3, 4]); c.beginPath(); c.moveTo(mx, 4); c.lineTo(mx, h - BOTTOM);
    c.stroke(); c.setLineDash([]); c.fillStyle = P.on;
    const tw = c.measureText(m.label).width;
    c.textAlign = mx + tw + 8 > w ? 'right' : 'left';
    if (mx > free) { c.fillText(m.label, mx + (c.textAlign === 'left' ? 6 : -6), 12); free = mx + tw + 10; }
    c.textAlign = 'left';
  }
  const badges = [];               // en son cizilir: komsu kutu ustunu ortmesin
  for (const t of tasks) {
    const x0 = Math.max(-20, x(t.t0)), x1 = x(t.t1 ?? now);
    if (x1 < 0 || x0 > w || t.lane >= lanes) continue;
    const y0 = TOP + t.lane * laneH + laneH * .14, y1 = TOP + (t.lane + .82) * laneH, ym = (y0 + y1) / 2;
    const again = retryMarks(t, x), tall = laneH > 40;
    c.font = '400 14px Barlow, sans-serif';
    again.forEach((m, i) => {        // rozetin yanindaki kisa not, sonraki rozete kadar yer varsa
      const note = m.all.at(-1).note, end = again[i + 1] ? again[i + 1].x - BADGE : x1, nw = c.measureText(note).width;
      m.end = m.r; if (note && nw + 14 < end - m.r) { m.note = note; m.end += nw + 10; }
      badges.push({...m, y0, y1, y: tall ? y1 - 11 : ym, inside: x1 - x0 >= 12});
    });
    const s = Math.min(6, (x1 - x0) / 2), col = P[t.kind] || P.on;
    if (x1 - x0 < 12) {            // cok dar: iz okunmaz, duz blok yeter
      c.globalAlpha = .6; c.fillStyle = t.back ? P.bad : col; c.fillRect(x0, y0 + 4, Math.max(1, x1 - x0 - 1), y1 - y0 - 8);
      c.globalAlpha = 1; continue;
    }
    c.beginPath();
    c.moveTo(x0, ym); c.lineTo(x0 + s, y0); c.lineTo(x1 - s, y0); c.lineTo(x1, ym);
    c.lineTo(x1 - s, y1); c.lineTo(x0 + s, y1); c.closePath();
    c.fillStyle = P.screen; c.fill();
    c.globalAlpha = t.id === selected ? .34 : t.t1 ? .13 : .22; c.fillStyle = col; c.fill(); c.globalAlpha = 1;
    c.save(); c.clip();
    if (t.rate.length > 1) {       // yazma hizi izi
      const peak = Math.max(...t.rate.map(q => q.v), 1), rh = (y1 - y0) * (laneH > 40 ? .42 : .8);
      c.beginPath(); c.moveTo(x0, y1 - 2);
      let last = x0;
      for (const q of t.rate) {
        const qx = x(q.t), qy = y1 - 2 - q.v / peak * rh;
        c.lineTo(last, qy); c.lineTo(qx, qy); last = qx;
      }
      if (!t.t1) { c.lineTo(last, y1 - 2); c.lineTo(x1, y1 - 2); }
      c.strokeStyle = col; c.globalAlpha = .75; c.lineWidth = 1.3; c.stroke(); c.globalAlpha = 1; c.lineWidth = 1;
    }
    c.fillStyle = col;
    for (const q of t.toolT) c.fillRect(Math.round(x(q)), y0, 2, 7);
    c.restore();
    c.strokeStyle = t.back ? P.bad : col; c.lineWidth = t.back ? 2.5 : t.t1 ? 1.2 : 2; c.stroke(); c.lineWidth = 1;
    const ty = tall ? y0 + 11 : ym;
    c.font = '500 15px Barlow, sans-serif'; c.fillStyle = P.on;
    const lab = (t.back ? '← ' : '') + t.label, text = [lab, t.name].filter(Boolean).join('  ');
    // yazi rozetlerin arasinda sigdigi ilk bosluga yazilir
    const gaps = [Math.max(x0, 0), ...again.map(m => Math.max(0, tall ? x(m.all.at(-1).t) : m.end))].map((g, i) => ({lx: g + (i ? 6 : 11), end: again[i] ? again[i].x - (tall ? 0 : BADGE) : x1}));
    let fit = '', lx = 0;
    for (const s of [text, lab]) { const g = fit ? null : gaps.find(g => c.measureText(s).width < g.end - g.lx - (g.end === x1 ? 8 : 4)); if (g) { fit = s; lx = g.lx; } }
    if (fit && !tall) {      // alcak kanalda iz yazinin ustunden gecer: arkasini koyulastir
      c.globalAlpha = .8; c.fillStyle = P.screen; c.fillRect(lx - 4, y0 + 1, c.measureText(fit).width + 8, y1 - y0 - 2);
      c.globalAlpha = 1; c.fillStyle = P.on;
    }
    if (fit) c.fillText(fit, lx, ty);
    c.font = '400 14px Barlow, sans-serif';
    if (t.failed) {                // geri donen is: kutunun sonunda carpi
      c.strokeStyle = P.bad; c.lineWidth = 2.5; c.beginPath();
      c.moveTo(x1 - 5, ym - 5); c.lineTo(x1 + 5, ym + 5); c.moveTo(x1 + 5, ym - 5); c.lineTo(x1 - 5, ym + 5);
      c.stroke(); c.lineWidth = 1;
    }
  }
  for (const m of badges) {
    if (m.r < 0 || m.x - BADGE > w) continue;
    if (m.inside) { c.fillStyle = P.on; for (const q of m.all) c.fillRect(Math.round(x(q.t)) - 1, m.y0, 2, m.y1 - m.y0); }
    if (m.note) {
      c.font = '400 14px Barlow, sans-serif'; const nw = c.measureText(m.note).width;
      c.globalAlpha = .8; c.fillStyle = P.screen; c.fillRect(m.r, m.y - 8, nw + 9, 16); c.globalAlpha = 1;
      c.fillStyle = P.on; c.fillText(m.note, m.r + 5, m.y + .5);
    }
    drawBadge(c, m.x, m.y, m.all.length);
  }
  if (!past) { c.fillStyle = P.on; c.fillRect(Math.round(x(now)), TOP, 1.5, lanes * laneH); }
}

function short(s) {
  return s < 60 ? s + ' sn' : s < 3600 ? (s % 60 ? Math.floor(s / 60) + ':' + String(s % 60).padStart(2, '0') : s / 60 + ' dk') : Math.floor(s / 3600) + ' sa' + (s % 3600 ? ' ' + Math.round(s % 3600 / 60) : '');
}
