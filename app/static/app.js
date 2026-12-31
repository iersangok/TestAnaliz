'use strict';
const $ = id => document.getElementById(id);
if (location.hash === '#buyut') {   // yalniz ilk acilista; kullanicinin sonra verdigi boyuta dokunulmaz
  history.replaceState(null, '', '/');
  if (outerWidth < screen.availWidth || outerHeight < screen.availHeight) { moveTo(screen.availLeft || 0, screen.availTop || 0); resizeTo(screen.availWidth, screen.availHeight); }
}
/* Metinler modelden ve kart dosyalarindan gelir: hep textContent, hic innerHTML. */
function el(tag, props = {}, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === 'class') n.className = v;
    else if (k.startsWith('on')) n.addEventListener(k.slice(2), v);
    else if (k in n && !k.startsWith('aria')) n[k] = v;
    else n.setAttribute(k, v);
  }
  n.append(...kids.flat(Infinity).filter(x => x != null && x !== ''));
  return n;
}
/* limit (ms): sunucu takilirsa istek sonsuza kadar beklemesin */
async function api(path, body, limit) {
  if (window.TA_API) return window.TA_API(path, body);
  const r = await fetch(path, {...(limit ? {signal: AbortSignal.timeout(limit)} : {}), ...(body === undefined ? {} : {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-TestAnaliz': '1'},
    body: JSON.stringify(body)})});
  const d = await r.json();
  if (!r.ok) throw Object.assign(new Error(d.error || 'Hata'), d);
  return d;
}
const say = (id, text = '', cls = '') => { $(id).textContent = text; $(id).className = 'msg ' + cls; };
const clock = s => { s = Math.max(0, Math.floor(s)); const m = Math.floor(s / 60) % 60, h = Math.floor(s / 3600);
  return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0'); };
const dur = s => { s = Math.max(0, Math.round(s)); return s < 60 ? s + ' sn' : s < 3600 ? Math.floor(s / 60) + ' dk' + (s % 60 ? ' ' + s % 60 + ' sn' : '')
  : Math.floor(s / 3600) + ' sa' + (Math.floor(s / 60) % 60 ? ' ' + Math.floor(s / 60) % 60 + ' dk' : ''); };
const fmt = n => n >= 10000 ? Math.round(n / 1000).toLocaleString('tr') + ' bin' : (n || 0).toLocaleString('tr');
const KIND = {on_analiz: 'ön analiz', analist: 'analist', verifier: 'verifier', blok: 'blok kontrol', son: 'son kontrol'};
const STAGES = ['on_analiz', 'test', 'blok', 'son', 'rapor'];
const SOURCE = {block_controller: 'Blok kontrol', final_control: 'Son kontrol'};

let app = {settings: null, cards: [], run: null}, view = 'setup', tree = null, picked = new Set(), card = '';
let S = null, since = 0, skew = 0, sel = null, polling = 0;

// ---------------------------------------------------------------- olaylardan durum
function fresh(run) {
  return {run, tests: new Map(), tasks: new Map(), stage: '', marks: [], stageT: {}, chunks: [], auditing: false, plan: null, finalAgain: false,
    finals: 0, finalsDone: 0, finalRows: [], finalFound: new Map(), finalPast: new Map(), returns: 0, log: [], last: run.started, info: null, report: null, end: null, errors: 0,
    tokIn: 0, tokOut: 0, dirty: true};
}
const label = k => { const [t, h] = String(k).split('__'); return h ? t + ' (' + h.slice(0, 3) + ')' : t; };
const testNo = k => label(S.tests.get(k)?.key ?? k);
/* lvl: 'err' hata, 'back' duzeltmeye donus; olay suzgeci bunlara bakar */
function log(e, text, lvl) { S.log.push({t: e.t, text, lvl: lvl === true ? 'err' : lvl || ''}); if (S.log.length > 5000) S.log.shift(); }
/* Modelin yazdigi metin olaylarla parca parca gelir; burada birlestirilir. */
function write(k, s) { k.text = (k.text + s).slice(k.t1 ? -20000 : -40000); }
function mark(k, s) { write(k, (k.text ? '\n\n' : '') + s + '\n'); k.cut = false; }
/* Kalabalik grup birkac parca halinde denetlenir: ayni adli kanallar test araligiyla, satirlar parca numarasiyla ayrilir. */
const range = ts => testNo(ts[0]) + (ts.length > 1 ? '\u2013' + testNo(ts.at(-1)) : '');
const parts = family => S.chunks.filter(c => c.family === family);
const chunkLabel = (family, tests) => parts(family).length > 1 && tests?.length ? range(tests) + ', ' + familyName(family) : familyName(family);
const familyName = f => f === 'MainSequence' && parts(f).every(c => c.tests.every(t => S.tests.get(t)?.group)) ? 'Grup başlıkları' : f;
const audited = c => c.st === 'ok' || c.st === 'check';
/* Testi analiste gonderen bulgularin testleri; blok yeniden denetlenince veya duzeltme kontrolu bitince duzelenler kapanir. */
const severe = fs => fs.filter(f => /major|critical/.test(f.severity)).map(f => f.occurrence_key);
const settle = c => { for (const k of c.tests) { const b = S.tests.get(k)?.back; if (b?.st === 'fixed') b.checked = true; } };
const LEFT = {hata: 'error', eski: 'old', yok: 'none'};
/* Blok kontrolcu baslamadan satirlar plandan cizilir; asama baslayinca motorun kesin listesi gelir. Eski kosularin planinda aile yoktur. */
const plannedChunk = c => ({family: c.family, tests: c.tests, st: c.state === 'kayitli' ? 'ok' : LEFT[c.left] || 'wait', found: c.found, error: c.error, checkError: c.check_error});
const chunkOf = key => S.chunks.find(c => c.tests.includes(key));
/* Blok kontrolcu ve son kontrol baslamadan: onceki kosudan kalan denetimin ne kadari kullanilacak? Ilk kosuda yazi yoktur. */
const replan = (list, key) => { reread(key); for (const c of list || []) if (c.state === 'kayitli' && c.tests.includes(key)) c.state = 'yenilenir'; };
/* Son kontrolun bloklari. finalFound: bulgusu olup henuz analiste gitmemis testler; test gidince buradan cikar. */
/* finalPast: isi blogundan cikan bulgular. Test analiste gidince de satirinda soluk durur; end: open, resolved, needs_review, withdrawn, closed. */
const plannedFinal = c => { for (const f of c.issues || []) finding(f); for (const f of c.past || []) S.finalPast.set(f.key, f); return {tests: c.tests, st: c.state === 'kayitli' ? 'ok' : 'wait', found: c.found}; };
const finding = f => S.finalFound.set(String(f.key), [...(S.finalFound.get(String(f.key)) || []), f]);
/* Son kontrol bulgusu once blok kontrolcuye gider. ask: blok kararini bekleyen testler, reply: son kontrolun cevabini
   bekleyenler, fix: onaylanmis, analist sirasindakiler. Eski akista (judge yok) hepsi bostur. */
function finalAt() {
  const at = {ask: new Set(), reply: new Set(), fix: new Set()}; if (!S.judge || S.end) return at;
  for (const [key, fs] of S.finalFound) for (const f of fs) if (f.st === 'fix' || f.st === 'reply') at[f.st].add(key); else for (const k of f.tests || [key]) at.ask.add(k);
  return at;
}
function finalStep(e, T) {
  const left = (S.finalFound.get(e.key) || []).filter(f => f.id !== e.id), no = testNo(e.key);
  if (left.length) S.finalFound.set(e.key, left); else S.finalFound.delete(e.key);
  if (e.closed) { settled(e.key, e.closed, e);
    if (e.closed === 'needs_review' && T && !T.approved) { T.st = 'review'; T.done = true; }
    const [text, lvl] = {withdrawn: [' bulgusundan son kontrol vazgeçti.', 'good'], closed: [' için bulgu kapandı, sorun öbür testte.', ''], needs_review: [' için anlaşılamadı, incelenecek.', 'err']}[e.closed] || ['', ''];
    if (text) log(e, no + text, lvl); return; }
  finding(e);
  if (e.st === 'fix') { if (T && !T.edited && !T.approved) caught(T, e, 'final_control'); log(e, 'Blok kontrol ' + no + ' bulgusunu onayladı, test analiste gidecek.', 'back'); }
  else log(e, e.st === 'reply' ? 'Blok kontrol ' + no + ' bulgusunu kabul etmedi, gerekçesi son kontrole gitti.' : 'Son kontrol ' + no + ' bulgusunu yeni kanıtla bir kez daha soruyor.');
}
/* Ayni testte duzelmeyen bulgu one gecer. */
function settled(key, end, f) {
  const old = S.finalPast.get(key); if (old?.end === 'needs_review' && end !== 'open' && end !== 'resolved') return;
  S.finalPast.set(key, {end, issue: f?.issue || old?.issue || '', why: f?.why || ''});
}
function pastEnd(key) {
  const p = S.finalPast.get(key), t = S.tests.get(key); if (!p || S.finalFound.has(key)) return '';
  return t?.approved ? 'approved' : p.end === 'resolved' && ['review', 'error'].includes(t?.st) ? 'needs_review' : p.end;
}
const finalRow = ts => S.finalRows.find(c => c.tests.includes(ts[0]));      // bilgisi eksik test okunmaz: isteğin ilk testi blogun ilk testi olmayabilir
const finalName = c => 'Son Kontrol Blok ' + (S.finalRows.indexOf(c) + 1);
/* Isin ekrandaki tam adi; son kontrol blogunun adi asamayi zaten soyler. */
const who = k => k.name ? k.label + ' ' + k.name : k.label;
/* Son kontrol baslamadan metni degisen testin blogu yeniden okunur; eski bulgulari gecersizdir. */
function reread(key) {
  const c = S.stage !== 'son' && S.finalRows.find(c => c.tests.includes(key)); if (!c) return;
  c.st = 'wait'; c.found = null; for (const k of c.tests) S.finalFound.delete(k);
}
function planned(list, unit, verb) {
  const n = st => (list || []).filter(c => c.state === st).length, kept = n('kayitli'), redo = n('yenilenir'), added = n('yeni');
  const why = [kept && kept + ' ' + unit + ' önceki koşuda denetlendi ve hâlâ geçerli', redo && redo + ' ' + unit + ' yeniden ' + verb, added && added + ' ' + unit + ' ilk kez ' + verb].filter(Boolean).join(', ') + '.';
  return kept + redo ? el('p', {class: 'plan num', title: why}, [kept && kept + ' kayıtlı', redo + added && redo + added + ' yenilenecek'].filter(Boolean).join(', ')) : null;
}
const BIG = 60;   // bundan cok testte sikisik gorunum
function grouped(tests) { const g = new Map(); for (const t of tests) { const s = t.sequence || 'Diğer'; g.has(s) || g.set(s, []); g.get(s).push(t); } return g; }
const quote = m => m?.length ? ': ' + m[0] : '';

/* Blok kontrolcunun bulgusu, test analiste donmeden once de testin penceresinde gorunur. */
function caught(t, f, source = 'block_controller') { t.back = {source, st: 'caught', found: [...(t.back?.st === 'caught' ? t.back.found : []), f]}; }
/* Motorun analiste gonderdigi metin: her bulgu "[kaynak] bulgu (duzeltme: oneri)" ile baslar. Uzun metnin sonu kesilmis olabilir. */
function findings(text) {
  return String(text || '').split(/^\[(?:block_controller|son_kontrol)[^\]]*\]\s*/m).filter(x => x.trim()).map(x => {
    const at = x.lastIndexOf(' (duzeltme: '); return at < 0 ? {issue: x.trim()} : {issue: x.slice(0, at).trim(), correction: x.slice(at + 12).trim().replace(/\)$/, '')}; });
}
function apply(e) {
  S.last = e.t; S.dirty = true;
  const T = e.key != null ? S.tests.get(e.key) : null, k = S.tasks.get(e.id);
  switch (e.type) {
    case 'run': S.info = e; if (e.card_info) log(e, 'Karta Özel Bilgiler bütün ajanlara verildi'); { const n = e.tests.filter(t => t.info).map(t => label(t.key)); if (n.length) log(e, 'Teste özel bilgi kullanılan testler: ' + n.join(', ')); } e.tests.forEach(t => S.tests.set(t.key, {...t, st: 'wait', round: 1})); break;
    case 'stage': {
      if (S.stageT[S.stage]) S.stageT[S.stage].t1 = e.t;
      const early = e.name === 'blok' && S.stage === 'test' && S.stageT.blok;     // ilk blok, testler surerken basladi
      S.stage = e.name; S.report = null; if (e.name === 'test') delete S.stageT.blok;
      if (early) { log(e, 'Test analizi bitti, blok denetimleri sürüyor.'); break; }
      S.stageT[e.name] = {t0: e.t, n0: [...S.tests.values()].filter(t => t.done && !t.cached).length};
      const n = {on_analiz: 'Ön analiz', test: 'Test analizi', blok: 'Blok kontrol', son: 'Son kontrol'}[e.name];
      if (n) { S.marks.push({t: e.t, label: n}); log(e, n + ' başladı.'); }
      break; }
    case 'task': {
      const some = e.decide || e.reply && e.tests, last = e.kind === 'son' && !some;
      if (last) { S.finalAgain = false; let c = finalRow(e.tests); if (!c) S.finalRows.push(c = {tests: e.tests}); Object.assign(c, {st: 'run', error: null}); }
      const lab = last ? finalName(finalRow(e.tests)) : some ? testNo(some[0]) + (some.length > 1 ? ' +' + (some.length - 1) : '') : e.key ? testNo(e.key) + (e.round > 1 ? ' T' + e.round : '') : e.family && chunkLabel(e.family, e.tests) || (e.tests ? e.tests.length + ' test' : 'Kart');
      S.tasks.set(e.id, {...e, t0: e.t, t1: null, label: lab, name: e.decide ? 'blok kararı' : e.reply ? 'son kontrol cevabı' : last ? '' : KIND[e.kind], base: e.timeout || S.info?.timeouts?.[{blok: 'block', son: 'final'}[e.kind] || 'main'], attempt: 1, rate: [], toolT: [], retries: [], chars: 0, seen: e.t, back: !!e.source, tail: '', text: '', doing: 'cevap bekleniyor'});
      if (T) { T.st = e.kind; T.round = e.round || 1; if (e.kind === 'analist') { if (T.round === 1) { T.again = false; if (!e.source) S.finalPast.delete(e.key); } replan(S.plan?.finals, e.key); } }
      if (e.kind === 'blok' && !S.stageT.blok) { S.stageT.blok = {t0: e.t}; S.marks.push({t: e.t, label: 'Blok kontrol'}); log(e, 'Blok kontrol başladı.'); }
      if (some) break;
      if (e.kind === 'blok') { const c = chunkOf(e.tests[0]); if (c) Object.assign(c, {st: e.recheck ? 'check' : 'run', again: false, checkError: null}); }
      if (e.kind === 'blok') log(e, lab + (e.recheck ? ': ' + e.recheck.map(testNo).join(', ') + ' düzeltmesi kontrol ediliyor.' : e.changed ? ': yalnız ' + e.changed.map(testNo).join(', ') + ' değişikliği denetleniyor.' : ' denetleniyor (' + e.tests.length + ' test).'));
      break; }
    case 'call': if (k) { if (e.n > 1) mark(k, '[' + e.n + '. çağrı]'); k.call = e.n; k.maxCall = e.max; k.seen = e.t; k.chars0 = 0; k.attempt = 1; k.limit = k.base; k.doing = 'cevap bekleniyor'; } break;
    case 'tool': if (k) { mark(k, '[' + (e.name === 'submit_analysis' ? 'analizi teslim etti' : 'araç: ' + e.name + ' ' + e.args) + ']'); k.toolT.push(e.t); k.seen = e.t; k.doing = e.name === 'submit_analysis' ? 'analizi teslim etti' : 'araç: ' + e.name + ' ' + e.args; } break;
    case 'retry': if (k) { mark(k, '[' + e.attempt + '. deneme]'); k.seen = e.t; k.attempt = e.attempt; k.limit = e.limit; k.chars0 = 0; k.doing = 'cevap bekleniyor';
      k.retries.push({t: e.t, note: e.attempt + '. deneme', text: (e.late ? 'Model süresinde cevap vermedi, ' : 'Çağrı hata verdi, ') + e.attempt + '. deneme'}); }
      log(e, (k ? who(k) + ': ' : '') + (e.late ? 'model süresinde cevap vermedi, ' + dur(e.limit) + ' sınırla ' : 'çağrı hata verdi, ') + e.attempt + '. deneme' + (e.wait ? ' ' + dur(e.wait) + ' sonra' : '') + (e.late ? '.' : ': ' + e.error), true); break;
    case 'draft': log(e, testNo(e.key) + ': analistin daha önce biten metni kullanılıyor, verifier\u2019a geçiliyor.'); break;
    case 'cut': if (k) { mark(k, '[token sınırında kesildi]'); k.seen = e.t; k.chars0 = 0; k.attempt = 1; k.limit = k.base; if (e.next) { k.doing = 'cevap bekleniyor';
      k.retries.push({t: e.t, next: e.next, note: fmt(e.next) + ' token', text: 'Cevap ' + e.limit.toLocaleString('tr') + ' token sınırında kesildi, ' + e.next.toLocaleString('tr') + ' ile yeniden soruldu'}); } }
      log(e, (k ? who(k) + ': ' : '') + 'cevap ' + e.limit.toLocaleString('tr') + ' token sınırında kesildi, ' + (e.next ? e.next.toLocaleString('tr') + ' ile yeniden soruluyor.' : e.why + '.'), true); break;
    case 'limit_refused': if (k) { k.seen = e.t; k.chars0 = 0; k.attempt = 1; k.limit = k.base; const q = k.retries.at(-1); if (q?.next === e.limit) { q.note = ''; q.text += ', sunucu bu sınırı kabul etmedi'; } }
      log(e, (k ? who(k) + ': ' : '') + 'sunucu ' + e.limit.toLocaleString('tr') + ' token sınırını kabul etmedi, sınır ' + e.back.toLocaleString('tr') + ' oldu.', true); break;
    case 'no_stream': if (k) k.doing = 'cevap topluca bekleniyor'; break;
    case 'progress': if (k) {
      const total = e.chars + e.think, prev = k.chars0 || 0, dt = Math.max(.2, e.t - k.seen);
      k.rate.push({t: e.t, v: Math.max(0, total - prev) / dt}); if (k.rate.length > 900) k.rate.splice(0, 300);
      k.chars0 = total; k.chars += Math.max(0, total - prev); k.seen = e.t; k.doing = e.thinking ? 'düşünüyor' : 'cevap yazıyor';
      if (e.tail == null) k.cut = true;
      else if (total > prev) { const turn = k.wasThink === true && !e.thinking ? '\n\n[cevap]\n' : '', gap = k.cut || total - prev > e.tail.length;
        write(k, turn + (gap && !turn ? '\n…' : '') + e.tail.slice(-(total - prev))); k.tail = e.tail; k.cut = false; }
      k.wasThink = e.thinking; } break;
    case 'task_end': if (k) {
      k.t1 = e.t; k.error = e.error; write(k, ''); if (e.aborted) { k.aborted = true; mark(k, '[yeniden başlatma için kesildi]'); } S.tokIn += e.tokens_in; S.tokOut += e.tokens_out;
      k.failed = !!e.error || e.ok === false || (k.kind !== 'verifier' && e.issues > 0);
      if (k.kind === 'verifier' && e.ok === false) { S.returns++; log(e, k.label + ': verifier ' + e.issues + ' sorun buldu' + quote(e.messages), 'back'); }
      if (e.full_audit && !e.error) log(e, k.label + ': değişiklik için tam denetim gerekiyor.');
      if (k.kind === 'son' && !k.reply) { if (!e.error && !e.aborted) S.finalsDone++; const c = finalRow(k.tests);
        if (c) Object.assign(c, e.aborted ? {st: 'wait'} : e.error ? {st: 'error', error: e.error} : {st: 'ok', found: e.issues, unnamed: e.issues > 0}); }
      if (k.kind === 'blok' && !k.decide && e.aborted) { const c = chunkOf(k.tests[0]); if (c) c.st = k.recheck ? 'check' : 'wait'; }
      if (e.error) log(e, who(k) + ' hatası: ' + e.error, true); } break;
    case 'rules': if (e.issues) log(e, testNo(e.key) + ': kural kontrolü ' + e.issues + ' bulgu' + quote(e.messages), 'back'); break;
    case 'test': if (T) {
      T.st = e.incomplete ? 'wait2' : e.ok ? 'ok' : 'review'; T.cached = e.cached; T.no_info = !!e.no_info; T.ask = e.questions || 0; T.edited = !!e.edited; T.approved = !!e.approved; T.error = null; T.done = !e.incomplete; if (T.done) T.ver = (T.ver || 0) + 1;
      const ret = !e.incomplete && T.back?.st === 'open'; if (ret) T.back.st = e.ok ? 'fixed' : 'failed';
      if (e.edited && !e.cached) log(e, testNo(e.key) + (e.ok ? ' elle düzenlendi, verifier itiraz etmedi.' : ' elle düzenlendi, verifier itirazı var.'), e.ok ? '' : 'err');
      else if (!e.incomplete && !e.cached && T.logged !== e.rounds) { T.logged = e.rounds;
        log(e, testNo(e.key) + (e.ok ? ret ? ' düzeltildi ve onaylandı' : ' onaylandı' : e.no_info ? ' için bilgi eksik, sizden bilgi bekliyor' : ' denetimden geçemedi, incelenecek') + (e.rounds && !e.no_info ? ' (' + (e.rounds + 1) + '. tur).' : '.'), e.ok ? ret && 'good' : 'err'); } } break;
    case 'test_error': if (T) { T.st = e.kept || 'error'; T.done = true; T.again = false; T.error = e.error; } S.errors++;
      log(e, testNo(e.key) + (T?.edited ? ' düzenlemesi denetlenemedi, metniniz duruyor: ' : e.kept ? ' yeniden analiz edilemedi, eski sonuç duruyor: ' : ' analiz edilemedi: ') + e.error, true); break;
    case 'manual': if (T) Object.assign(T, {st: e.status === 'incele' ? 'review' : 'ok', approved: e.approved, ver: (T.ver || 0) + 1});
      if (S.report) Object.assign(S.report, {counts: e.counts, handoff: e.handoff}); log(e, testNo(e.key) + (e.approved ? ' elle onaylandı.' : ' testinin elle onayı geri alındı.')); break;
    case 'audit_plan': S.plan = e; if (!S.auditing && e.blocks.every(c => c.family)) S.chunks = e.blocks.map(plannedChunk); if (!S.finals) { S.finalFound.clear(); S.finalPast.clear(); S.finalRows = e.finals.map(plannedFinal); } break;
    case 'restart': S.finalPast.delete(e.key); replan(S.plan?.blocks, e.key); replan(S.plan?.finals, e.key); if (T) Object.assign(T, {again: true, done: false, cached: false, back: null, logged: null, error: null});
      { const c = chunkOf(e.key); if (c) Object.assign(c, {st: 'wait', checkError: null}); }     // blogu yeni sonucla yeniden denetlenecek
      log(e, testNo(e.key) + (e.running ? ' kesildi, baştan başlayacak.' : ' yeniden başlatma sırasına alındı.')); break;
    case 'retry_failed': for (const key of e.keys) { const t = S.tests.get(key); if (t) Object.assign(t, {st: 'wait', done: false}); }
      log(e, 'API hatası alan ' + (e.keys.length > 1 ? e.keys.length + ' ' : '') + 'test bir kez daha deneniyor: ' + e.keys.map(label).join(', ')); break;
    case 'skipped': if (T) T.st = 'none'; break;
    case 'sent_back': S.returns++; if (e.source === 'final_control') { settled(e.key, 'open', S.finalFound.get(e.key)?.[0] || findings(e.feedback)[0]); S.finalFound.delete(e.key); } if (T) T.back = {source: e.source, st: 'open', found: findings(e.feedback)};
      log(e, SOURCE[e.source] + ' ' + testNo(e.key) + ' testini analiste geri gönderdi.', 'back'); break;
    case 'not_fixed': if (T) { T.back = {...(T.back || {source: 'block_controller', found: []}), st: 'failed'}; T.st = 'review'; T.done = true; }
      log(e, testNo(e.key) + (e.error ? ' düzeltilemedi: ' + e.error : ' için geri gönderme hakkı bitti, incelenecek.'), 'err'); break;
    case 'lanes': S.info.workers = e.workers; log(e, 'Aynı anda çalışan ajan sayısı ' + e.workers + ' oldu.'); break;
    case 'block_left_out': for (const c of S.chunks) c.tests = c.tests.filter(k => !e.keys.includes(k)); S.chunks = S.chunks.filter(c => c.tests.length); break;
    case 'blocks': S.auditing = true; S.chunks = e.chunks.map(c => ({...c, st: LEFT[c.left] || 'wait'})); break;
    case 'block': { const c = chunkOf(e.tests[0]); if (c) Object.assign(c, {st: e.error ? 'error' : 'ok', error: e.error, checkError: e.check_error, found: e.findings.length, again: false, bad: severe(e.findings)}), settle(c); }
      if (!e.cached) for (const f of e.findings) { const t = S.tests.get(f.occurrence_key);   // analiste donmeyi bekleyen test
        if (t && !t.edited && !t.approved && /major|critical/.test(f.severity) && t.back?.st !== 'open') caught(t, f); }
       if (!e.cached || !S.stageT.son) log(e, chunkLabel(e.family, e.tests) + (e.error ? ' denetlenemedi: ' + e.error : (e.quick && !e.cached ? ' için değişiklik denetlendi, ' : ' denetlendi, ') + (e.findings.length ? e.findings.length + ' bulgu: ' + e.findings[0].issue : 'bulgu yok.')), !!e.error); break;
    case 'block_check': { const c = chunkOf(e.tests[0]), no = e.checked.map(testNo).join(', '); if (c) { Object.assign(c, {st: 'ok', checkError: e.error, again: false, bad: [...(c.bad || []), ...severe(e.findings)]}); if (!e.error) settle(c); }
      for (const f of e.findings) { const t = S.tests.get(f.occurrence_key); if (t && !t.edited && !t.approved && /major|critical/.test(f.severity)) caught(t, f); }
      log(e, chunkLabel(e.family, e.tests) + ': ' + no + (e.error ? ' düzeltmesi kontrol edilemedi: ' + e.error : e.findings.length ? ' düzeltmesi yeterli değil: ' + e.findings[0].issue : ' düzeltmesi uygun.'), e.error ? true : e.findings.length ? 'back' : 'good'); break; }
    case 'timing': for (const [k, r] of Object.entries(e.kinds)) if (r.median != null) log(e, 'Süre, ' + KIND[k] + ': ' + r.calls + ' çağrı, ortanca ' + dur(r.median) + ', en uzun ' + dur(r.max) + (r.timeouts ? ', ' + r.timeouts + ' zaman aşımı' : '') + '.'); break;
    case 'restart_block': { const c = chunkOf(e.key); if (c) { c.again = !e.late; log(e, chunkLabel(c.family, c.tests) + (e.late ? ' denetimi bu arada bitti, yeniden başlatılmadı.' : ' denetimi yeniden başlatılıyor.')); } break; }
    case 'restart_verifier': log(e, testNo(e.key) + (e.late ? ' verifier\u2019ı bu arada bitti, yeniden başlatılmadı.' : ' verifier\u2019ı yeniden başlatılıyor; analistin metni korunuyor.')); break;
    case 'restart_final': S.finalAgain = !e.running; log(e, 'Son kontrol yeniden başlatılıyor.'); break;
    case 'final_step': finalStep(e, T); break;
    case 'final_chunks': S.judge = !!e.judge; S.finals = e.count + (e.kept || 0); S.finalsDone = e.kept || 0;     // kept: onceki kosuda okunan bloklar
      if (e.chunks) { S.finalFound.clear(); S.finalRows = e.chunks.map(plannedFinal); } break;
    case 'final_chunk': { e.issues.forEach(finding); const c = finalRow(e.tests); if (c) Object.assign(c, {found: e.found, unnamed: false});
      if (e.found) log(e, finalName(c) + ' okundu, ' + e.found + ' bulgu: ' + e.issues.map(f => testNo(f.key)).filter((k, i, a) => a.indexOf(k) === i).join(', '), 'back'); break; }
    case 'final_done': settled(e.key, e.ok ? 'resolved' : 'needs_review', {issue: S.finalFound.get(e.key)?.[0].issue, why: e.why}); S.finalFound.delete(e.key);     // gonderilmeyen (elle duzenlenmis, hakki bitmis) testi de kapatir
      if (T && !e.ok && !T.approved) { T.st = 'review'; T.done = true; if (T.back?.source === 'final_control' && T.back.st === 'open') T.back.st = 'failed'; } break;
    case 'error': S.errors++; log(e, 'Hata: ' + e.error, true); break;
    case 'report': S.report = e; S.finalAgain = false; if (S.stageT.son) S.stageT.son.t1 = e.t; S.stage = 'rapor';
      for (const t of S.tests.values()) if (t.back?.st === 'caught') t.back = null;
      for (const key of Object.keys(e.review)) if (S.tests.has(key)) S.tests.get(key).st = 'review';
      log(e, 'Rapor yazıldı: ' + e.counts.tests + ' test, ' + e.counts.needs_review + ' incelenecek' + (e.counts.no_info ? ', ' + e.counts.no_info + ' testte bilgi eksik' : '') + '.'); break;
    case 'run_end': S.end = e.error ? 'crash' : 'done'; S.endT = e.t; if (e.error) log(e, 'Analiz durdu: ' + e.error, true); break;
    case 'stopped': S.end = 'stopped'; S.endT = e.t; log(e, 'Analiz durduruldu.'); break;
  }
}

async function poll(gen) {
  if (gen !== polling || !S) return;
  let wait = 700;
  try {
    const d = await api('/api/events?run=' + S.run.id + '&since=' + since, undefined, 10000);
    if (gen !== polling) return;
    since = d.next; skew = d.now - Date.now() / 1000; d.events.forEach(apply); if (S.lost) say('h-msg'); S.lost = 0;
    if (!d.alive && !d.events.length) {
      if (!S.end) { S.end = 'crash'; S.endT = S.last; S.console = d.console; S.dirty = true; sel = null; tab = 'model'; }
      for (const k of S.tasks.values()) k.t1 ??= S.endT;
      refresh(); render(); if (view === 'results' && R.doc) loadResults(); return;
    }
  } catch (e) { S.lost ||= S.last; wait = 3000; }
  setTimeout(poll, wait, gen);
}
function attach(run) { S = fresh(run); since = 0; sel = null; pan = null; poll(++polling); }
// baglanti koptuysa saat son olayda durur: ekranin haberi olmayan sure modelin sessizligi sayilmaz
const nowT = () => S.end ? S.endT : S.lost || Date.now() / 1000 + skew;

// ---------------------------------------------------------------- canli ekran
const open = () => [...S.tasks.values()].filter(k => !k.t1);
/* Hatti veya malzemesi anlasilamayan testte incelenecek metin yoktur, kullanicidan bilgi bekler: kirmizi degil mor gorunur. */
const noNet = t => !!t?.no_info && t.st === 'review', shown = t => noNet(t) ? 'nonet' : t.st;
const bang = () => el('i', {class: 'nonet-mark', 'aria-hidden': 'true'}, '!');
/* Analizi yapilmis testte cevapsiz kalan soru: test onayli kalir. Sari "?" (bulgu blokta) ile karismasin diye ici bos kucuk halka. */
const asks = t => !t?.approved && t?.st === 'ok' && !again(t) ? t.ask || 0 : 0;
const query = n => n ? el('i', {class: 'ask-mark', title: n + ' açık soru var', 'aria-label': n + ' açık soru'}, '?') : null;
function counts() {
  const all = [...S.tests.values()];
  return {all: all.length, done: all.filter(t => t.done).length, cached: all.filter(t => t.cached).length, none: all.filter(t => t.st === 'none').length,
    ok: all.filter(t => t.st === 'ok' && !again(t)).length, nonet: all.filter(t => noNet(t) && !again(t)).length,
    review: all.filter(t => (t.st === 'review' && !noNet(t) || t.st === 'error') && !again(t)).length};
}
function headline() {
  const c = counts(), o = open(), long = o.sort((a, b) => a.t0 - b.t0)[0], lim = S.info?.timeouts;
  if (S.end === 'crash') return ['Analiz beklenmedik şekilde durdu', 'Biten testler kayıtlı. Yeniden başlatınca kaldığı yerden sürer.'];
  if (S.end === 'stopped') return ['Analiz durduruldu', c.done + ' / ' + c.all + ' test kayıtlı. Yeniden başlatınca kaldığı yerden sürer.'];
  if (S.end) { const r = S.report, n = c.review;
    return [n || c.none || c.nonet ? [n && n + ' test incelenmeli', c.nonet && c.nonet + ' testte bilgi eksik', c.none && c.none + ' test bitmedi', c.ok + ' test onaylı'].filter(Boolean).join(', ') : c.ok + ' testin hepsi onaylandı',
      (bad => bad ? bad + ' ' : '')([S.chunks.some(x => x.checkError) && 'Blok kontrol ' + S.chunks.filter(x => x.checkError).length + ' bloktaki düzeltmeyi kontrol edemedi.', S.chunks.some(x => x.st === 'error') && 'Blok kontrol ' + S.chunks.filter(x => x.st === 'error').length + ' bloğu denetleyemedi.', r?.errors?.length && 'Son kontrol tamamlanamadı.'].filter(Boolean).join(' ')) + 'Süre ' + dur(S.endT - S.run.started) + '. ' + (S.returns ? S.returns + ' kez düzeltmeye dönüldü. ' : '') + (r?.accuracy != null && !S.run.demo ? 'Beklenen cevaplarla uyum %' + r.accuracy.toLocaleString('tr') + '.' : '')]; }
  if (S.lost) return ['Ekranın bağlantısı koptu', 'Aşağıdakiler ' + hms(S.lost) + ' anındaki son durum. Analiz arka planda sürüyor olabilir. baslat.bat penceresi kapandıysa yeniden açın; bu ekran kendiliğinden devam eder.'];
  if (S.stage === 'on_analiz') return ['Ön analiz kartı okuyor', 'Kartın çalışma mantığı, beslemeleri ve test akışı özetleniyor.'];
  if (S.stage === 'test') {
    const st = S.stageT.test, n = c.done - c.cached - st.n0, left = c.all - c.done - c.none, el = nowT() - st.t0;
    return [o.length + ' ajan aynı anda çalışıyor, ' + left + ' test kaldı',
      (n >= 3 && left ? 'Bu hızla test analizi yaklaşık ' + dur(Math.ceil(el / n * left / 5) * 5) + ' daha sürer.' : 'Her testi kendi analisti yazar, kendi verifier\u2019ı denetler.') + ' Testleri biten blok beklemeden denetlenir.'];
  }
  if (S.stage === 'blok') { const b = o.filter(k => k.kind === 'blok'), fix = o.length - b.length;
    if (b.length) return ['Blok kontrol ' + (b.length > 1 ? b.length + ' bloğu aynı anda' : 'bir bloğu') + ' denetliyor',
      'En uzun süren ' + b.sort((a, z) => a.t0 - z.t0)[0].label + ', ' + dur(nowT() - b[0].t0) + ' oldu. Model ' + dur(b[0].timeout || lim?.block) + ' boyunca susarsa çağrı yinelenir.' + (fix ? ' Bu sırada ' + fix + ' test düzeltiliyor.' : '')];
    return ['Geri gönderilen testler düzeltiliyor', long ? long.label + ' ' + long.name + ' aşamasında.' : 'Bulgular birleştiriliyor.']; }
  if (S.stage === 'son' && S.judge && o.length) {
    const n = f => o.filter(f).length, read = n(k => k.kind === 'son' && !k.reply), ask = n(k => k.decide), reply = n(k => k.reply), fix = new Set(o.filter(k => k.key).map(k => k.key)).size;
    const t = [read && 'son kontrol okuyor', ask && 'blok kontrol bulgulara bakıyor', reply && !read && 'son kontrol cevap yazıyor', fix && fix + ' test düzeltiliyor'].filter(Boolean).join(', ');
    return [t.charAt(0).toLocaleUpperCase('tr') + t.slice(1), S.finalFound.size || ask || fix ? 'Bulguya önce testin blok kontrolü bakar, yalnız onayladığı analiste gider.' : 'Testler arası çelişki ve dil hatası aranıyor.'];
  }
  if (S.stage === 'son') { const b = o.filter(k => k.kind !== 'son'), n = S.finalFound.size;
    if (b.length && b.length < o.length) return ['Son kontrol okuyor, dönen testler düzeltiliyor', b[0].label + ' ' + b[0].name + ' aşamasında.' + (n ? ' ' + n + ' test sırada.' : '')];
    if (n && !b.length) return ['Son kontrol raporun bütününü okuyor', n + ' testte bulgu var. Analiste gidene kadar aşağıda, Son kontrol satırlarında sarı durur.'];
    return b.length ? ['Son kontrolden dönen testler düzeltiliyor', b[0].label + ' ' + b[0].name + ' aşamasında.'] : ['Son kontrol raporun bütününü okuyor', 'Testler arası çelişki ve dil hatası aranıyor.']; }
  if (S.stage === 'rapor') return ['Rapor yazıldı', 'Koşu kapanıyor.'];
  return ['Analiz hazırlanıyor', 'Kart ve test akışı okunuyor.'];
}
/* Blok veya son kontrolden analiste donen testler: acikken kirmizi ok, hepsi duzelince yesil.
   Son kontrol baslayinca blogun yesil oku kalkar; duzelmeyen test varsa ok durur. */
function returnArrow(source, cls) {
  const both = S.judge && source === 'block_controller' && ['son', 'rapor'].includes(S.stage);     // son kontrolun bulgusu da bloktan analiste gider
  const ts = [...S.tests.values()].filter(t => t.back?.source === source || both && t.back?.source === 'final_control' || false).filter(t => !both || t.back.source !== source || t.back.st !== 'fixed'), n = st => ts.filter(t => t.back.st === st);
  if (!ts.length) return null;
  const bad = [...n('caught'), ...n('open'), ...n('failed')], fixed = n('fixed'), name = t => el('b', {class: t.back.st === 'fixed' ? 'fixed' : ''}, label(t.key) + (t.back.st === 'fixed' ? ' ✓' : ' !'));
  if (source === 'block_controller' && !both && !bad.length && ['son', 'rapor'].includes(S.stage)) return null;
  const show = both ? [] : [...bad, ...fixed].slice(0, 6), more = both ? 0 : ts.length - show.length;     // iki ok yan yanayken yalniz sayi: numaralar asagida
  return el('div', {class: 'ret ' + cls + (n('open').length ? ' open' : bad.length ? '' : ' fixed'), style: '--d:-' + (performance.now() / 1000 % 2.4).toFixed(2) + 's'},   // yol yeniden cizilince isik bastan baslamasin
    el('p', {},
    el('span', {}, both ? 'Analiste dönen ' + ts.length + ' test:' : SOURCE[source] + ' ' + ts.length + ' testte hata buldu'), show.map(name), more ? el('span', {}, '+' + more) : null,
    el('span', {}, [n('caught').length ? n('caught').length + ' sırada' : '', n('open').length ? n('open').length + ' düzeltiliyor' : '', fixed.length ? fixed.length + ' düzeldi' : '', n('failed').length ? n('failed').length + ' düzelmedi' : ''].filter(Boolean).join(', '))));
}
/* Son kontrolden blok kontrolcuye giden bulgular. Test numaralari asagida, blok satirlarinda durur. */
function askArrow() {
  const at = finalAt(), n = at.ask.size, back = at.reply.size; if (!n && !back) return null;
  return el('div', {class: 'ret r-ask open', style: '--d:-' + (performance.now() / 1000 % 2.4).toFixed(2) + 's', title: 'Son kontrolün bulgusuna testin blok kontrolü bakıyor. Onaylarsa test analiste gider.'},
    el('p', {}, el('span', {class: 'num'}, [n && n + ' test blok kararında', back && (n ? back + ' cevapta' : back + ' test son kontrolün cevabında')].filter(Boolean).join(', '))));
}
function drawPath() {
  const c = counts(), m = S.info?.models || {}, o = open(), at = STAGES.indexOf(S.stage), n = k => o.filter(x => x.kind === k).length;
  const time = s => S.stageT[s] ? clock((S.stageT[s].t1 ?? nowT()) - S.stageT[s].t0) : '';
  const node = (i, s, name, big, unit, pct, model, extra) => el('div', {class: 'node ' + (at > i || (S.end === 'done') ? 'done' : at === i || i === 2 && n('blok') ? 'on' : 'off'), 'aria-current': at === i ? 'step' : null},
    el('header', {}, name, el('span', {class: 'num'}, time(s))), el('div', {class: 'big num'}, big, ' ', el('small', {}, unit)),
    pct != null ? el('div', {class: 'bar'}, el('i', {style: 'width:' + Math.min(100, pct) + '%'})) : null, extra, model ? el('div', {class: 'mdl', title: model}, model) : null);
  const sub = el('div', {class: 'sub num'}, ...['analist', 'verifier'].map(k => el('span', {}, el('i', {class: 'sw', style: 'background:var(--' + k + ')'}), n(k) + ' ' + k)),
    el('span', {}, '·'), el('span', {}, S.returns + ' düzeltmeye dönüş'));
  $('path').replaceChildren(
    node(0, 'on_analiz', 'Ön analiz', at > 0 || S.end === 'done' ? 'Hazır' : at === 0 ? 'Yazıyor' : 'Sırada', '', null, m.main),
    node(1, 'test', 'Analist ve verifier', c.done + ' / ' + c.all, 'test' + (c.cached ? ', ' + c.cached + ' kayıtlı' : ''), c.all ? c.done / c.all * 100 : 0, null, sub),
    node(2, 'blok', 'Blok kontrol', S.auditing ? S.chunks.filter(audited).length + ' / ' + S.chunks.length : 'Sırada', S.auditing ? 'blok' : '', S.auditing && S.chunks.length ? S.chunks.filter(audited).length / S.chunks.length * 100 : null, m.block, S.auditing && S.stage !== 'test' ? null : planned(S.plan?.blocks, 'blok', 'denetlenecek')),
    node(3, 'son', 'Son kontrol', S.finals ? S.finalsDone + ' / ' + S.finals : S.report ? 'Hazır' : 'Sırada', S.finals ? 'blok' : '', S.finals ? S.finalsDone / S.finals * 100 : null, m.final, S.finalFound.size ? el('p', {class: 'plan num fix'}, S.finalFound.size + ' testte bulgu var') : S.finals || S.report ? null : planned(S.plan?.finals, 'blok', 'okunacak')),
    node(4, 'rapor', 'Rapor', S.report ? 'Hazır' : 'Sırada', '', null, null),
    ...[returnArrow('block_controller', 'r-blok'), S.judge ? askArrow() : returnArrow('final_control', 'r-son')].filter(Boolean));
}
/* Paralel sayisi. Kosu surerken ona iletilir; bitmis veya durmus kosuda ayar olarak saklanir, surdurunce gecerli olur.
   Eski surumle baslamis kosu degisikligi tanimaz: sayi yalniz gorunur. Art arda basilinca yalniz son sayi gonderilir. */
let lanesWant = 0, lanesTimer = 0;
const lanesNow = () => lanesWant || (S.end ? app.settings.workers : S.info.workers);
function drawLaneSel() {
  $('lanesel').hidden = !S.end && !S.info; if ($('lanesel').hidden) return;
  const v = lanesNow(), old = !S.end && !S.info.lanes; $('ln-workers').textContent = v;
  $('ln-note').textContent = S.end ? 'sürdürünce veya yeni analizde geçerli' : old ? 'bu analiz eski sürümle başladı, değiştirilemez' : '';
  for (const b of $('lanesel').querySelectorAll('button')) b.disabled = old || !S.end && !!S.lost || (b.dataset.d < 0 ? v <= 1 : v >= +$('s-workers').max);
}
$('lanesel').addEventListener('click', e => { const b = e.target.closest('button'); if (!b) return;
  lanesWant = lanesNow() + +b.dataset.d;
  drawLaneSel(); clearTimeout(lanesTimer); lanesTimer = setTimeout(async () => { const want = lanesWant, run = S;
    try { if (run.end) await api('/api/settings', {workers: want}, 10000); else { await api('/api/lanes', {id: run.run.id, workers: want}, 10000); if (run.info) run.info.workers = want; }
      app.settings.workers = $('s-workers').value = want; say('h-msg'); }
    catch (x) { say('h-msg', 'Paralel sayısı değiştirilemedi: ' + x.message, 'err'); }
    if (lanesWant === want) lanesWant = 0;     // bu arada yeniden basilmadiysa
    drawLaneSel(); }, 500); });
function laneCount() {
  const i = S.info || {}, c = counts(), stage = {test: Math.min(i.workers || 1, Math.max(1, c.all - c.cached - c.none)),
    blok: Math.min(i.workers || 1, S.chunks.length || 1), son: 1}[S.stage] || 1;
  let m = stage; const to = edgeT(), from = to - divS() * 10;
  for (const k of S.tasks.values()) if ((k.t1 ?? Infinity) > from && k.t0 < to) m = Math.max(m, k.lane + 1);
  return m;
}
let autoDiv = 2;
/* Grafik gecmise kaydirilinca pan dolar: canli izleme durur, olcek sabit kalir. */
let pan = null;
const edgeT = () => pan ? Math.min(pan.edge, nowT()) : nowT();
function panTo(edge) {
  const now = nowT(), div = divS(), first = Math.min(now, S.run.started + div * 9.8);
  pan = edge >= now ? null : {edge: Math.max(first, edge), div: +$('div').value ? 0 : div};
  if (pan && pan.edge >= now) pan = null;
  drawPan();
}
function drawPan() {
  $('p-now').hidden = !pan; $('p-now').textContent = S.end ? 'Sona dön' : 'Şimdiye dön';
  $('p-fwd').disabled = !pan; $('p-back').disabled = edgeT() <= S.run.started + divS() * 9.8 + .01;
}
function divS() {
  const v = +$('div').value || pan?.div; if (v) return v;
  const o = S ? open() : [], oldest = o.length ? Math.min(...o.map(k => k.t0)) : S.last;
  return autoDiv = S.end ? niceDiv(S.endT - S.run.started) : niceDiv(Math.max(45, (nowT() - oldest) * 1.25));
}
/* Kanal artinca satir, alttaki sekmelerin basi ekranda kalacak kadar kisalir; 46'nin altinda sagdaki liste sikisir.
   500: grafigin ustundekiler, kendi basligi ve ekseni, altta sekmeler. Tavan 6 kanalda 58, 10 kanalda 50. */
const laneH = n => n <= 6 ? 58 : Math.max(46, Math.min(58 - (n - 6) * 2, Math.floor((innerHeight - 500) / n)));
function chosen() {
  const o = open(); return S.tasks.get(sel) || o.filter(k => k.tail).sort((a, b) => b.seen - a.seen).find(k => k.id === auto) || (auto = null, o.sort((a, b) => b.t0 - a.t0)[0]);
}
let auto = null, tab = 'tests';
const TABS = ['tests', 'model', 'log'];
function setTab(t) { tab = t; S.dirty = true; render(); }
/* Sol: calisan ajanlar, altinda son bitenler. Sag: secilenin yazdigi metin. */
function drawModel(k, live) {
  const now = nowT(), o = open().sort((a, b) => a.lane - b.lane), past = [...S.tasks.values()].filter(x => x.t1 && x.text).sort((a, b) => b.t1 - a.t1).slice(0, 40);
  if (k?.t1 && !past.includes(k)) past.unshift(k);
  const item = x => el('button', {'data-task': x.id, 'aria-pressed': String(sel === x.id), style: 'border-left-color:var(--' + x.kind + ')'},
    el('b', {class: x.back ? 'backed' : ''}, (x.back ? '← ' : '') + x.label), el('span', {}, x.name), el('span', {class: 'num'}, x.t1 ? 'bitti' : clock(now - x.t0)));
  const box = $('st-list'), had = box.contains(document.activeElement) ? document.activeElement.dataset.task : null;
  box.replaceChildren(el('button', {'data-task': '', 'aria-pressed': String(sel == null)}, el('b', {}, 'Kendiliğinden'), el('span', {}, 'yazan ajanı izler')),
    ...(o.length ? [el('h3', {}, 'Çalışanlar'), ...o.map(item)] : []), ...(past.length ? [el('h3', {}, 'Son bitenler'), ...past.map(item)] : []));
  if (had != null) box.querySelector('[data-task="' + had + '"]')?.focus({preventScroll: true});
  $('st-who').textContent = k ? who(k) + ', ' + (k.t1 ? (k.error ? 'hata: ' + k.error : 'bitti, ' + dur(k.t1 - k.t0) + ' sürdü') : doing(k)) + (k.chars ? ', ' + fmt(k.chars) + ' karakter' : '') : '';
  const text = k ? k.text || (k.t1 ? 'Bu iş için kayıtlı metin yok.' : 'Modelden ilk parça bekleniyor.') : S.console && S.end === 'crash' ? S.console : live ? 'Şu an çalışan model çağrısı yok.' : 'Analiz bitti. Soldan biten bir işi seçin.';
  const p = $('st-text'), same = p.dataset.k === String(k?.id), end = !same || p.scrollHeight - p.scrollTop - p.clientHeight < 40;
  if (p.textContent !== text) p.textContent = text;     // yukari kaydirip okuyani asagi cekme
  p.dataset.k = k?.id; if (end) p.scrollTop = p.scrollHeight;
}
function drawLog() {
  const q = $('l-find').value.trim().toLocaleLowerCase('tr'), only = $('l-only').checked;
  const rows = S.log.filter(x => (!only || x.lvl) && (!q || x.text.toLocaleLowerCase('tr').includes(q)));
  $('l-count').textContent = rows.length + ' olay' + (rows.length > 500 ? ', son 500 gösteriliyor' : '');
  $('log').replaceChildren(...rows.slice(-500).reverse().map(x => el('li', {class: x.lvl}, el('time', {}, hms(x.t)), el('span', {}, x.text))));
}
const hms = t => new Date(t * 1000).toLocaleTimeString('tr', {hour: '2-digit', minute: '2-digit', second: '2-digit'});
const HUSH = 600;   // sn: model bu kadar susarsa duraksamis sayilir; ic hatta kisa suskunluk olagandir
const PAUSE = 120;  // sn: bu kadar yeni metin gelmezse "yaziyor" denmez, beklenen sure yazilir
/* Acik cagrinin durumu. Arac calisirken ve teslimden sonra modelden metin beklenmez, o yazi degismez. */
function doing(k) {
  const quiet = nowT() - k.seen, waits = k.doing.endsWith('bekleniyor');
  if (quiet > HUSH) return mins(quiet) + ' sessiz';
  if (quiet < PAUSE || !waits && k.doing !== 'düşünüyor' && k.doing !== 'cevap yazıyor') return k.doing;
  return (waits ? k.doing : 'cevap bekleniyor') + ', ' + mins(quiet);
}
function drawLanes(n, h) {
  const now = nowT(), by = new Map(open().map(k => [k.lane, k])), cur = chosen()?.id;
  $('lanes').replaceChildren(...Array.from({length: n}, (_, l) => {
    const k = by.get(l); if (!k) return el('li', {style: 'height:' + h + 'px'}, el('p', {}, 'Kanal ' + (l + 1) + ' boş'));
    const quiet = now - k.seen;
    return el('li', {style: 'height:' + h + 'px', class: quiet > HUSH ? 'quiet' : ''}, el('button', {'aria-pressed': String(k.id === cur), 'data-task': k.id, style: 'border-left-color:var(--' + k.kind + ')'},
      el('span', {class: 'l1'}, el('b', {class: k.back ? 'backed' : ''}, (k.back ? '← ' : '') + k.label), el('span', {class: quiet > HUSH ? 'hush' : ''}, k.name), el('span', {class: 'num'}, clock(now - k.t0))),
      el('small', {class: 'num'}, S.lost ? 'bağlantı yok, son durum' : (k.attempt > 1 ? k.attempt + '. deneme, ' : '') + (quiet > HUSH ? dur(quiet) + ' sessiz, sınır ' + dur(k.limit || k.base) : doing(k) + (k.chars && quiet < PAUSE ? ', ' + fmt(k.chars) + ' karakter' : '')))));
  }));
}
const CELL = {none: 'bitmedi', wait: 'bekliyor', wait2: 'düzeltilecek', analist: 'analist', verifier: 'verifier', ok: 'onaylı', review: 'incele', nonet: 'bilgi eksik', error: 'hata'};
/* Kalabalik kartta grup basina bir satir: solda grubun ilerlemesi, sagda numaralar. */
function groupHead(g, ts) {
  const done = ts.filter(t => t.done).length, bad = ts.filter(t => t.st === 'review' && !noNet(t) || t.st === 'error').length, lost = ts.filter(noNet).length;
  return el('header', {}, el('h3', {title: g}, g), el('div', {class: 'bar'}, el('i', {style: 'width:' + done / ts.length * 100 + '%'})),
    el('p', {class: 'num'}, done + ' / ' + ts.length + ' bitti', bad ? el('b', {}, bad + ' incele') : null, lost ? el('b', {class: 'nonet'}, lost + ' bilgi eksik') : null));
}
/* Blok kontrolcu baslayinca satirlar gercekte birlikte denetlenen bloklardir; "Yeniden baslat" yalniz o satiri etkiler.
   Blokta "incele" yoktur: bulgu testin kendisine yazilir. Donen: {t: durum metni, c: renk, btn: '' | 'plain' | 'primary'} */
const found = n => n ? n + ' bulgu' : 'bulgu yok';
const LATER = () => S.stage === 'blok' || S.stage === 'test' ? 'boş kanal bekliyor' : 'süren aşama bitince yeniden başlayacak';
function auditing(ks) {     // en uzun susan cagri satirin durumunu belirler
  const k = ks.reduce((a, b) => b.seen < a.seen ? b : a), quiet = nowT() - k.seen, t0 = Math.min(...ks.map(x => x.t0));
  return !S.lost && quiet > HUSH ? {t: 'duraksadı, ' + mins(quiet) + ' sessiz', c: 'bad', btn: 'primary'} : {t: 'denetleniyor, ' + mins(nowT() - t0), c: 'run', btn: 'plain', since: t0};
}
const plain = x => x.replace('API hatasi (tum denemeler)', 'model sunucusu bütün denemelerde hata verdi');
const mins = s => s < 60 ? dur(s) : dur(Math.floor(s / 60) * 60);
/* Denetimi biten blok ancak geri giden testleri de kapaninca yesil olur: duzeltme surerken sari, duzelmeyen test kalinca kirmizi. */
function auditedState(c, ts) {
  const fixing = !S.end && ts.filter(t => t.back?.st === 'open' || t.back?.st === 'caught' && (['test', 'blok'].includes(S.stage) || t.back.source === 'final_control')).length;
  const at = finalAt(), ask = c.tests.filter(k => at.ask.has(k)).length;
  if (ask) return {t: ask + ' son kontrol bulgusu' + (fixing ? ', ' + fixing + ' düzeltiliyor' : ' sırada'), c: 'fix'};
  if (fixing) return {t: (S.judge && !c.found ? '' : found(c.found) + ', ') + fixing + ' test düzeltiliyor', c: 'fix'};
  if (unchecked(ts)) return {t: found(c.found) + ', düzeltme kontrolü sırada', c: 'fix'};
  const left = ts.filter(t => !t.approved && (S.end && ['open', 'caught'].includes(t.back?.st) || ['review', 'error'].includes(t.st) && (t.back?.st === 'failed' || c.bad?.includes(t.key)))).length;
  return left ? {t: found(c.found) + ', ' + left + ' test düzelmedi', c: 'bad'} : {t: 'denetlendi, ' + found(c.found), c: 'ok'};
}
const unchecked = ts => ts.some(t => t.back?.source === 'block_controller' && t.back.st === 'fixed' && !t.back.checked);
function blockState(c) {
  const k = open().find(k => k.kind === 'blok' && k.tests?.[0] === c.tests[0]);
  if (k?.decide) { const s = auditing([k]); return {...s, t: s.t.replace('denetleniyor', 'son kontrol bulgusuna bakıyor'), btn: ''}; }     // yeniden baslatmasi Son kontrolcu satirindadir
  if (k) { const s = auditing([k]); return k.recheck ? {...s, t: s.t.replace('denetleniyor', 'düzeltme kontrolü')} : s; }
  const ts = c.tests.map(k => S.tests.get(k)).filter(Boolean), ready = ts.filter(t => t.done).length;
  if (c.again && !S.end) return {t: ready < ts.length ? 'testleri bitince denetlenecek' : LATER(), c: 'run'};
  if (c.checkError || S.end && audited(c) && (c.st === 'check' || unchecked(ts))) return {t: 'düzeltme kontrol edilemedi', c: 'bad', why: c.checkError, btn: 'primary'};
  if (audited(c)) return auditedState(c, ts);
  if (c.st === 'error') return {t: 'hata aldı', c: 'bad', why: c.error, btn: 'primary'};
  if (c.st === 'old') return {t: 'testi değişti, yeniden denetlenmedi', c: 'bad', btn: 'primary'};
  if (S.end && !ts.some(t => t.ver)) return {t: 'testlerinin sonucu yok', c: 'bad'};      // ver: en az bir sonucu yazildi
  if (c.st === 'none' || S.end) return {t: 'denetlenmedi', c: 'bad', btn: 'primary'};
  if (c.st === 'wait' && ready < ts.length) return {t: 'sırada, ' + ready + ' / ' + ts.length + ' test bitti', c: ''};
  return {t: c.st === 'run' ? 'denetleniyor' : 'sırada', c: c.st === 'run' ? 'run' : ''};
}
/* Son kontrol bitmeden duran kosu: okunan bolumler kayitlidir, "Surdur" yalniz kalanlari okur. */
function halfFinal() {
  const plan = S.plan?.finals || [], all = S.finals || plan.length, got = S.finals ? S.finalsDone : plan.filter(c => c.state === 'kayitli').length;
  if (!got) return '';
  if (got < all) return got + ' / ' + all + ' blok ' + (S.finals ? 'bitti' : 'kayıtlı') + ', yarım kaldı';
  return S.finals ? 'bütün bloklar okundu, düzeltmeler yarım kaldı' : 'bütün bloklar kayıtlı, rapor yarım kaldı';
}
/* Bulgu varken "denetleniyor" yazisi da sari olur: yesil, sorun yok demektir. */
function finalState() {
  const n = S.finalFound.size, part = [S.finals > 1 && S.finalsDone + ' / ' + S.finals + ' blok bitti', n && n + ' testte bulgu var'].filter(Boolean).join(', '), st = finalStage();
  return {...st, part, c: st.c === 'run' && (n || S.finalRows.some(c => finalRowState(c).c === 'fix')) ? 'fix' : st.c};
}
function finalStage() {
  const o = open(), ks = o.filter(k => k.kind === 'son' || k.decide), r = S.report;
  if (ks.length) { const s = auditing(ks); return ks.some(k => k.kind === 'son' && !k.reply) ? s : {...s, t: s.t.replace('denetleniyor', ks.some(k => k.decide) ? 'blok kararı bekleniyor' : 'cevap yazılıyor')}; }
  if (S.finalAgain && !S.end) return {t: LATER(), c: 'run'};
  if (r?.errors?.length) return {t: 'hata aldı', c: 'bad', why: r.errors[0], btn: 'primary'};
  if (r?.reviewed) return {t: 'denetlendi' + (r.issues == null ? '' : ', ' + found(r.issues)), c: 'ok'};
  const half = S.end && halfFinal(); if (half) return {t: half, c: 'bad', btn: 'primary', go: 'Sürdür'};
  if (S.end) return {t: 'denetlenmedi', c: 'bad', btn: [...S.tests.values()].some(t => t.ver) ? 'primary' : null};
  if (S.stage === 'son' && S.finals) return o.length ? {t: 'geri gönderdiği testler düzeltiliyor', c: 'fix'} : {t: 'denetleniyor', c: 'run'};
  return {t: 'sırada', c: ''};
}
/* Son kontrolun bir blogu. Bulgu cikan testler satirda kalir: bekleyen parlak sari, isi biten soluk (pastCell). */
function finalRowState(c) {
  const k = open().find(k => k.kind === 'son' && !k.reply && k.tests?.[0] === c.tests[0]); if (k) return {...auditing([k]), btn: ''};
  if (c.st === 'error') return {t: 'hata aldı', c: 'bad', why: c.error};
  if (c.st !== 'ok') return S.end ? {t: 'okunmadı', c: 'bad'} : {t: 'sırada', c: ''};
  const back = st => c.tests.filter(k => { const b = S.tests.get(k)?.back; return b?.source === 'final_control' && b.st === st; }).length;
  const wait = c.tests.filter(k => S.finalFound.has(k)).length, fixing = back('open'), bad = c.tests.filter(k => pastEnd(k) === 'needs_review').length;
  const got = Math.max(c.found || 0, c.tests.filter(pastEnd).length);      // bolum yeniden okununca ilk bulgulari da sayilir
  if (S.judge && wait) { const at = finalAt(), n = st => c.tests.filter(k => S.finalFound.has(k) && (S.finalFound.get(k).some(f => (f.st || 'ask') === st))).length;
    return {t: [n('ask') && n('ask') + ' blok kararında', n('reply') && n('reply') + ' cevapta', n('fix') && n('fix') + ' analist sırasında', fixing && fixing + ' düzeltiliyor'].filter(Boolean).slice(0, 3).join(', '), c: 'fix'}; }
  if (wait || fixing) return {t: !fixing ? wait + ' testte bulgu' : wait ? wait + ' sırada, ' + fixing + ' düzeltiliyor' : fixing + ' test düzeltiliyor', c: 'fix'};
  if (c.unnamed && !S.report) return {t: found(c.found), c: 'fix'};       // eski surumle baslamis kosu testin numarasini yazmaz
  return bad ? {t: found(got) + ', ' + bad + ' incelenecek', c: 'bad'} : {t: 'denetlendi' + (c.found == null && !got ? '' : ', ' + found(got)), c: 'ok'};
}
function pastCell(key, big) {
  const end = pastEnd(key), p = S.finalPast.get(key), [mark, small, long] = {open: ['←', 'analistte', 'analistte düzeltiliyor'], resolved: ['✓', 'düzeldi ✓', 'düzeldi'], needs_review: ['!', 'incele !', 'düzelmedi veya anlaşılamadı, incelenecek'],
    withdrawn: ['–', 'vazgeçildi', 'bulgusundan vazgeçildi, metin değişmedi'], closed: ['–', 'kapandı', 'için bulgu kapandı, sorun öbür testteydi'], approved: ['–', 'elle onaylı', 'elle onaylandı']}[end] || ['–', '', ''];
  const why = p.why && ['withdrawn', 'needs_review'].includes(end) ? '\n' + p.why : '';
  return el('button', {class: 'cell past ' + end, 'data-key': key, title: label(key) + ' ' + long + '\nBulgu: ' + p.issue + why}, big ? (end === 'open' ? '← ' + label(key) : label(key) + ' ' + mark) : [el('b', {}, label(key)), el('small', {}, small)]);
}
function finalCell(key, big) {
  const fs = S.finalFound.get(key), st = !S.judge || S.end ? 'old' : ['ask', 'reply', 'fix'].find(s => fs.some(f => (f.st || 'ask') === s));
  const [mark, small, long] = {old: ['!', 'bulgu var !', 'bulgu tespit edildi, analiste gidecek'], ask: ['?', 'blokta ?', 'bulgusu blok kontrolün kararını bekliyor'],
    reply: ['↩', 'cevapta ↩', 'bulgusunu blok kontrol kabul etmedi, son kontrol cevap verecek'], fix: ['!', 'onaylandı !', 'bulgusunu blok kontrol onayladı, analiste gidecek']}[st];
  return el('button', {class: 'cell found', 'data-key': key, title: label(key) + ' ' + long + '\n' + fs.map(f => f.issue).join('\n')}, big ? label(key) + ' ' + mark : [el('b', {}, label(key)), el('small', {}, small)]);
}
/* what: 'blok' | 'son'. Gonderilen istek, motorun olayi gelene kadar dugmeyi kapatir. */
let asking = '';
function auditCell(name, st, what, key, no = '') {
  const only = what === 'blok' ? 'Yalnız bu bloğun denetimi baştan yapılır.' : 'Yalnız okunmamış ve testi değişmiş bloklar okunur; okunan bloklar ve bulguları korunur.';
  return el('div', {}, el('div', {class: 'audit'}, el('b', {class: 'num'}, no), el('p', {class: 'num ' + (st.c || ''), title: st.why || null}, st.t),
      st.btn ? el('button', {class: st.btn === 'primary' ? 'primary' : null, disabled: !!asking, 'aria-label': name + (st.go ? ' denetimini sürdür' : ' denetimini yeniden başlat'), title: only + ' Testler yeniden analiz edilmez.',
        onclick: e => { e.currentTarget.blur(); restartAudit(what, key, st); }}, st.go || 'Yeniden başlat') : null),
    st.why ? el('p', {class: 'why', title: st.why}, plain(st.why)) : null);
}
async function restartAudit(what, key, st) {
  if (st.since && !confirm('Model hâlâ yazıyor, denetim ' + mins(nowT() - st.since) + ' sürdü. Kesilip baştan yapılsın mı?')) return;
  asking = what + (key || ''); say('m-msg'); S.dirty = true; render();
  try {
    const r = await api('/api/restart', {card: S.run.card, demo: !!S.run.demo, what, test: key, tests: [...S.tests.keys()]}, 60000);
    if (r.started) { await refresh(); attach(app.run); }
  } catch (x) { say('m-msg', x.message + (x.need === 'models' ? ' Modeller ekranından seçebilirsiniz.' : ''), 'err'); }
  asking = ''; if (S) S.dirty = true; render();
}
/* Toplu blok denetimi: satirinda mavi "Yeniden baslat" olan bloklar (hata almis, duraksamis, denetlenmemis).
   Sorunsuz denetlenen, normal suren ve istegi zaten gonderilmis bloklar girmez. */
const blocksRedo = () => S.chunks.map(c => ({c, st: blockState(c)})).filter(x => x.st.btn === 'primary' && (S.end || !x.c.again));
function drawBlocksRedo() {
  const b = $('m-blocks'), n = blocksRedo().length; b.hidden = !n; if (!n) return;
  const why = box?.form ? 'Önce açık düzenlemeyi kaydedin veya vazgeçin.' : '';
  b.textContent = n + ' bloğu yeniden başlat'; b.disabled = !!asking || redoing || !!why;
  b.title = why || 'Hata alan, duraksayan ve denetlenmemiş blokların denetimi baştan yapılır. Testler yeniden analiz edilmez.';
}
async function redoBlocks() {
  const l = blocksRedo(), n = l.length; if (!n || asking || redoing) return;
  if (!confirm(n + ' bloğun denetimi baştan yapılacak:\n' + l.slice(0, 12).map(x => chunkLabel(x.c.family, x.c.tests) + ': ' + x.st.t).join('\n') + (n > 12 ? '\nve ' + (n - 12) + ' blok daha' : '')
    + '\n\nTestler yeniden analiz edilmez. Başlatılsın mı?')) return;
  asking = 'bloklar'; say('m-msg'); S.dirty = true; render();
  try {
    const r = await api('/api/restart', {card: S.run.card, demo: !!S.run.demo, what: 'blok', keys: l.map(x => x.c.tests[0]), tests: [...S.tests.keys()]}, 60000);
    if (r.started) { await refresh(); attach(app.run); } else for (const x of l) if (S.chunks.includes(x.c)) x.c.again = true;
  } catch (x) { say('m-msg', x.message + (x.need === 'models' ? ' Modeller ekranından seçebilirsiniz.' : ''), 'err'); }
  asking = ''; if (S) S.dirty = true; render();
}
$('m-blocks').addEventListener('click', redoBlocks);
function drawMatrix(big) {
  const all = [...S.tests.values()], n = st => all.filter(t => st.includes(shown(t)) && !again(t)).length;
  const busy = new Set(open().filter(k => k.kind === 'blok').flatMap(k => k.decide || k.tests || [])), blocks = S.chunks.length > 0, at = finalAt();
  $('view-live').classList.toggle('big', big); $('matrix').classList.toggle('blocks', blocks);
  $('m-key').replaceChildren(...(big ? [['ok', 'onaylı', n(['ok'])], ['analist', 'analist', n(['analist'])], ['verifier', 'verifier', n(['verifier'])], ['review', 'incele', n(['review', 'error'])], ['nonet', 'bilgi eksik', n(['nonet'])], ['quest', 'açık sorulu', all.filter(asks).length],
    ['wait', 'bekliyor', all.filter(t => ['wait', 'wait2'].includes(t.st) && !again(t)).length], ['none', 'bitmedi', n(['none'])], ['again', 'yeniden başlayacak', all.filter(again).length], ['r-open', 'analiste döndü', all.filter(t => ['caught', 'open'].includes(t.back?.st)).length], ['ok r-fixed', 'dönüp düzeldi', all.filter(t => t.back?.st === 'fixed').length], ['aud', 'blok kontrolde', busy.size], ['ask', 'blok kararı bekliyor', at.ask.size], ['found', 'son kontrol bulgusu', S.finalFound.size]].filter(x => x[2]).map(([c, t, v]) => el('span', {}, el('i', {class: 'cell ' + c}), v + ' ' + t)) : []));
  if ($('matrix').contains(document.activeElement)) return;
  const cells = ts => el('div', {class: 'cells'}, ts.map(t => cell(t, big, busy.has(t.key), at.ask.has(t.key))));
  if (!blocks) return $('matrix').replaceChildren(...[...grouped(all)].map(([g, ts]) => el('section', {}, big ? groupHead(g, ts) : el('h3', {}, g), cells(ts))));
  const inside = new Set(S.chunks.flatMap(c => c.tests)), out = all.filter(t => !inside.has(t.key)), last = finalState();
  const group = (name, rows, cls) => el('section', {class: cls}, el('h3', {title: name}, name), el('div', {class: 'parts' + (rows.length > 1 ? ' many' : '')}, rows.map(r => el('div', {class: 'part'}, r))));
  /* Sonucu olmayan test hicbir bloga girmez; yine de kendi grubunda ayri bir satirda durur. */
  const fams = [...new Set(S.chunks.map(c => c.family))].map(f => ({name: familyName(f), of: parts(f).flatMap(c => c.tests).map(k => S.tests.get(k)).filter(Boolean),
    rows: parts(f).map((c, i) => [auditCell(chunkLabel(f, c.tests), blockState(c), 'blok', c.tests[0], 'Blok ' + (i + 1)), cells(c.tests.map(k => S.tests.get(k)).filter(Boolean))])}));
  for (const [g, ts] of grouped(out)) {
    const busy = !S.end && ts.some(t => again(t) || ['wait', 'wait2', 'analist', 'verifier'].includes(t.st));
    const row = [el('p', {class: 'lone ' + (busy ? 'muted' : 'bad')}, busy ? 'analizi bitince denetlenir' : 'sonucu yok, yeniden başlatın'), cells(ts)], f = fams.find(f => f.of.some(t => (t.sequence || 'Diğer') === g));
    if (f) { f.rows.push(row); continue; }
    const at = fams.findIndex(f => f.of.length && all.indexOf(f.of[0]) > all.indexOf(ts[0]));    // grubun hicbir testi bitmemis
    fams.splice(at < 0 ? fams.length : at, 0, {name: g, of: ts, rows: [row]});
  }
  $('matrix').replaceChildren(...fams.map(f => group(f.name, f.rows)),
    group('Son kontrol', [[auditCell('Son kontrol', last, 'son'), el('p', {class: 'muted num'}, ['Bütün testleri yürütme sırasıyla birlikte okur.', last.part && last.part + '.', judgedText(S.report?.verdicts)].filter(Boolean).join(' '))],
      ...S.finalRows.map((c, i) => [auditCell('Son Kontrol Blok ' + (i + 1), finalRowState(c), 'son', null, 'Son Kontrol Blok ' + (i + 1)),
        el('div', {class: 'cells'}, c.tests.filter(k => S.tests.has(k) && (S.finalFound.has(k) || pastEnd(k))).map(k => S.finalFound.has(k) ? finalCell(k, big) : pastCell(k, big)))])], 'final'));
}
const BACK = {caught: 'blokta hata bulundu, analiste dönecek', open: 'analiste geri döndü', fixed: 'geri dönüp düzeldi', failed: 'geri döndü, düzelmedi'};
const again = t => t.again && !S.end;
const hand = t => t.approved ? 'elle onaylandı' : t.edited ? 'elle düzenlendi' : '';
/* Kosu sonunda: blok kontrolcu son kontrolun bulgularina ne dedi? Yalniz sayi. */
const judgedText = v => v?.asked ? 'Blok kontrol ' + v.asked + ' bulguya baktı: ' + [v.accepted + ' kabul', v.rejected + ' ret', v.weak + ' kanıt yetersiz', v.unanswered && v.unanswered + ' cevapsız'].filter(Boolean).join(', ') + '.' : '';
function cell(t, big, aud, ask) {
  const r = ask && t.back?.st === 'fixed' ? null : t.back?.st, rc = again(t) ? ' again' : ask ? ' ask' : r ? ' r-' + r : '';
  const busy = t.st === 'analist' || t.st === 'verifier';
  const st = shown(t);
  if (big) return el('button', {class: 'cell ' + st + rc + (aud ? ' aud' : ''), 'data-key': t.key, title: label(t.key) + ' ' + (again(t) ? 'yeniden başlayacak' : noNet(t) ? 'bilgi eksik, sizden bilgi bekliyor' : CELL[st]) + (busy && t.round > 1 ? ', ' + t.round + '. tur' : '') + (aud ? ', blok kontrolde' : '') + (ask ? ', son kontrol bulgusu blok kararını bekliyor' : r ? ', ' + (r === 'caught' && t.back.source === 'final_control' ? 'bulgusu onaylandı, analiste dönecek' : BACK[r]) : '') + (hand(t) ? ', ' + hand(t) : '') + (asks(t) ? ', ' + asks(t) + ' açık soru var' : '') + '\n' + t.desc + (t.limit ? '\nLimit: ' + t.limit : '')},
    (r === 'open' ? '← ' : '') + label(t.key) + (hand(t) ? ' ✎' : '') + (again(t) ? ' ↻' : ask ? ' ?' : r === 'fixed' ? ' ✓' : r === 'caught' || noNet(t) ? '' : t.st === 'review' || t.st === 'error' ? ' !' : ''), noNet(t) && !again(t) ? bang() : ask ? null : query(asks(t)));
  return el('button', {class: 'cell ' + st + rc + (aud ? ' aud' : ''), title: t.desc + (hand(t) ? '\n' + hand(t) : '') + (t.limit ? '\nLimit: ' + t.limit : ''), 'data-key': t.key},
    el('b', {}, label(t.key), noNet(t) && !again(t) && !r && !ask ? bang() : ask ? null : query(asks(t))), el('small', {}, again(t) ? 'sırada ↻' : ask ? 'bulgu blokta ?' : r === 'caught' ? 'hata bulundu !' : r === 'fixed' ? 'düzeldi ✓' : (r === 'open' ? '← ' : '') + CELL[st] + (busy && t.round > 1 ? ' T' + t.round : t.st === 'ok' && hand(t) ? ' ✎' : t.st === 'ok' && t.cached ? ', kayıtlı' : '')));
}
function render() {
  if (!S) { $('h-main').textContent = 'Süren analiz yok'; $('h-sub').textContent = 'Yeni analiz ekranından başlatın.';
    for (const c of ['path']) $(c).replaceChildren(); document.querySelector('.scope').hidden = document.querySelector('.lower').hidden = true; return; }
  document.querySelector('.scope').hidden = document.querySelector('.lower').hidden = false;
  const live = !S.end;
  $('runbox').hidden = !live; $('rb-card').textContent = (S.run.demo ? 'Demo, kart ' : 'Kart ') + S.run.card; $('rb-clock').textContent = live && S.lost ? 'Bağlantı yok' : clock(nowT() - S.run.started);
  const [a, b] = headline(), c = counts();
  document.title = (live ? (S.stage === 'test' && c.all ? '%' + Math.floor(c.done / c.all * 100) + ' ' : '') + S.run.card + ' analizi sürüyor' : a) + ' - KartAI Test Analiz Asistanı';
  for (const x of ['h-main', 'rb-clock']) $(x).classList.toggle('lost', live && !!S.lost);
  $('h-main').textContent = S.run.card + ' - ' + a; $('h-sub').textContent = b + (S.run.demo ? ' Bu bir demo, metinler gerçek analiz değildir.' : '');
  if (view === 'results') { drawBar(); drawRedo(); }
  if (view !== 'live') return;
  const act = (S.end || '') + S.run.id + !!S.report + counts().done; if ($('h-actions').dataset.s !== act) { $('h-actions').dataset.s = act; say('h-msg');
    $('h-actions').replaceChildren(...(S.end && (S.report || counts().done) ? [el('button', {class: 'primary', onclick: () => showResults(S.run.card, S.run.demo)}, 'Sonuçları aç')] : [])); }
  drawPath(); drawPan(); drawLaneSel(); drawBar();
  const n = laneCount(), h = laneH(n); drawLanes(n, h);
  const k = chosen(); if (k) auto = k.id;
  for (const t of TABS) { $('pane-' + t).hidden = t !== tab; $('tab-' + t).setAttribute('aria-selected', String(t === tab)); $('tab-' + t).tabIndex = t === tab ? 0 : -1; }
  if (tab === 'model') drawModel(k, live);
  if (!S.dirty) return; S.dirty = false;
  const lastLog = S.log.at(-1); $('last-ev').textContent = lastLog ? hms(lastLog.t) + ' ' + lastLog.text : ''; $('last-ev').className = lastLog?.lvl || '';
  if (tab === 'log') drawLog();
  if (tab !== 'tests') return;
  $('m-count').textContent = c.all > BIG ? c.all + ' test' : c.ok + ' onaylı' + (c.review ? ', ' + c.review + ' incelenecek' : '') + (c.nonet ? ', ' + c.nonet + ' bilgi eksik' : '') + ', ' + (c.all - c.done - c.none) + ' kalan' + (c.none ? ', ' + c.none + ' bitmedi' : '');
  drawRedo(); drawBlocksRedo(); drawMatrix(c.all > BIG);
}
const slow = matchMedia('(prefers-reduced-motion: reduce)').matches ? 1000 : 66;
let lastDraw = 0;
function frame(ts) {
  requestAnimationFrame(frame);
  if (view !== 'live' || !S || ts - lastDraw < slow) return; lastDraw = ts;
  drawScope($('trace'), scopeView());
}
function scopeView() {
  const n = laneCount(), div = divS(), now = nowT(), edge = edgeT();
  return {now, edge, div, lanes: n, laneH: laneH(n), selected: chosen()?.id, marks: S.marks, clockAt: t => div < 60 ? hms(t) : hms(t).slice(0, 5),
    tasks: [...S.tasks.values()].filter(k => (k.t1 ?? now) > edge - div * 10 && k.t0 < edge)};
}
/* Grafikte ise basmak modelin yazdigini acar; surukleme, yatay tekerlek ve oklar zamani kaydirir. */
{ const c = $('trace'), help = c.title; let drag = null;
  const badge = e => { const r = c.getBoundingClientRect(); return S && scopeRetry(c, scopeView(), e.clientX - r.left, e.clientY - r.top); };
  const hit = e => { const r = c.getBoundingClientRect(); return S && scopeHit(c, scopeView(), e.clientX - r.left, e.clientY - r.top); };
  c.addEventListener('pointerdown', e => { if (e.button || !S) return; drag = {x: e.clientX, edge: edgeT(), div: divS(), moved: false}; c.setPointerCapture(e.pointerId); });
  c.addEventListener('pointermove', e => {
    if (!drag) { const m = badge(e), tip = m ? m.all.map(q => hms(q.t) + ' ' + q.text).join('\n') : help;
      if (c.title !== tip) c.title = tip; c.classList.toggle('hit', !!(m || hit(e))); return; }
    const dx = e.clientX - drag.x; if (!drag.moved && Math.abs(dx) < 5) return;
    drag.moved = true; c.classList.add('drag'); panTo(drag.edge - dx / (c.clientWidth - RIGHT) * drag.div * 10); });
  c.addEventListener('pointerup', e => { const d = drag; drag = null; c.classList.remove('drag'); if (!d || d.moved) return;
    const k = badge(e)?.task || hit(e); if (k) { sel = k.id; setTab('model'); $('st-list').querySelector('[aria-pressed=true]')?.scrollIntoView({block: 'nearest'}); document.querySelector('.lower').scrollIntoView({block: 'nearest'}); } });
  c.addEventListener('pointercancel', () => { drag = null; c.classList.remove('drag'); });
  c.addEventListener('wheel', e => { const d = e.deltaX || (e.shiftKey ? e.deltaY : 0); if (!d || !S) return; e.preventDefault(); panTo(edgeT() + d / (c.clientWidth - RIGHT) * divS() * 10); }, {passive: false});
  $('p-back').addEventListener('click', () => panTo(edgeT() - divS() * 5)); $('p-fwd').addEventListener('click', () => panTo(edgeT() + divS() * 5));
  $('p-now').addEventListener('click', () => { pan = null; drawPan(); }); $('div').addEventListener('change', () => { if (pan) panTo(pan.edge); });
}

// ---------------------------------------------------------------- yeni analiz
async function refresh() {
  app = await api('/api/state'); const s = app.settings;
  if (!card || !app.cards.some(c => c.card === card)) card = app.cards.find(c => !c.error)?.card || '';
  $('cards').replaceChildren(...app.cards.map(c => el('button', {role: 'radio', 'aria-checked': String(c.card === card), onclick: () => { if (c.error) return openAdd(c.card); say('c-ok'); card = c.card; refresh(); }},
    c.card, el('small', {}, c.error ? c.error + ' Eklemek için basın.' : c.report ? 'Raporu var' : 'Henüz analiz edilmedi'))));
  if (!app.cards.length) $('cards').textContent = 'Henüz kart yok. Yeni kart ekle düğmesiyle başlayın.';
  if (document.activeElement !== $('s-workers')) $('s-workers').value = s.workers;
  $('s-ctx').checked = s.card_context;
  const name = r => { const v = s.roles[r]; return v ? v.model || 'Seçilmedi' : 'Ana modelle aynı'; };
  $('rolesum').replaceChildren(...[['main', 'Ana model'], ['block', 'Blok kontrol'], ['final', 'Son kontrol']].flatMap(([r, t]) => [el('dt', {}, t), el('dd', {}, name(r))]));
  drawModels(); loadTree(); loadInfo();
}
/* ---- Karta Ozel Bilgiler: yazdikca kaydedilir; metin hangi karta yazildiysa ona gider */
const EXAMPLES = [['Dizilmeyen malzeme', '… bu karta dizilmiyor.'], ['Dışarıdan verilen sinyal', '… dizilmiyor; testlerde bacaklarından … kOhm ile sinyal veriyoruz.'],
  ['Yerine lehim', '… dizilmiyor; yerine … ve … numaralı bacakları birbirine lehimleniyor.'], ['FPGA test kodu', 'FPGA test kodu şunları yapıyor: …']];
let info = {card: '', saved: '', first: ''}, infoTimer = 0;
async function loadInfo() {
  if (info.card === card) return drawInfo();
  await saveInfo().catch(() => {}); const want = card;
  info = {card: want, saved: '', first: ''}; $('i-text').value = ''; $('i-text').disabled = true; say('i-state'); drawInfo();
  if (!want) return;
  try { const d = await api('/api/card_info?card=' + encodeURIComponent(want)); if (info.card !== want) return;
    info = {...d, saved: d.text, first: d.text}; $('i-text').value = d.text; $('i-text').disabled = false; drawInfo(); }
  catch (e) { if (info.card === want) { info.card = ''; say('i-state', e.message, 'err'); } }
}
async function saveInfo() {
  clearTimeout(infoTimer); const of = info, text = $('i-text').value;
  if (!of.card || $('i-text').disabled || text.trim() === of.saved) return;
  try { const d = await api('/api/card_info', {card: of.card, text}); of.saved = d.text; of.found = d.found; of.unknown = d.unknown;
    if (info === of) { say('i-state', $('i-text').value.trim() === of.saved ? 'Kaydedildi' : '', 'good'); drawInfo(); } }
  catch (e) { if (info === of) say('i-state', 'Kaydedilemedi: ' + e.message, 'err'); throw e; }
}
function drawRefs(id, d) {
  const names = (t, l) => l?.length ? [t, el('b', {}, l.join(', ')), '. '] : [];
  $(id).replaceChildren(...names('Şematikte bulunan: ', d.found?.map(f => f.type ? f.ref + ' (' + f.type + ')' : f.ref)), ...names('Şematikte olmayan: ', d.unknown));
}
function drawInfo() {
  drawRefs('i-refs', info); drawNotes();
  const changed = info.saved !== info.first, live = app.run?.alive && app.run.card === info.card;
  $('i-warn').textContent = !changed ? '' : live ? 'Süren analiz önceki bilgiyi kullanıyor. Yeni bilgi sonraki analizde geçerli olur.'
    : tree?.card === info.card && tree.tests.some(t => t.done) ? 'Bilgi değiştiği için bu kartın kayıtlı analizleri kullanılmaz; seçilen testler baştan analiz edilir.' : '';
}
$('i-text').addEventListener('input', () => { say('i-state'); clearTimeout(infoTimer); infoTimer = setTimeout(() => saveInfo().catch(() => {}), 700); });
$('i-text').addEventListener('change', () => saveInfo().catch(() => {}));
$('i-chips').replaceChildren(...EXAMPLES.map(([name, line]) => el('button', {type: 'button', onclick: () => {
  const t = $('i-text'); if (t.disabled) return; const at = t.value.trimEnd().length ? t.value.trimEnd().length + 1 : 0;
  t.focus(); t.setRangeText((at ? '\n' : '') + line, at ? at - 1 : 0, t.value.length, 'end');
  const gap = at + line.indexOf('…'); t.setSelectionRange(gap, gap + 1); t.dispatchEvent(new Event('input'));
}}, '+ ' + name)));
/* ---- Teste ozel bilgi: satirdaki simge acar, yazdikca kaydedilir */
let note = null, noteTimer = 0;
function drawNotes() {
  const has = info.tests || {}, keys = new Set(tree?.tests.map(t => t.key)), n = Object.keys(has).filter(k => keys.has(k)).length;
  document.querySelectorAll('#testtree [data-note]').forEach(b => { const t = has[b.dataset.note]; b.classList.toggle('has', !!t);
    b.title = t || 'Teste özel bilgi ekle'; b.setAttribute('aria-label', label(b.dataset.note) + (t ? ' testine özel bilgi var, aç' : ' testine özel bilgi ekle')); });
  document.querySelectorAll('#testtree [data-gn]').forEach(s => { const c = tree.tests.filter(t => (t.sequence || 'Diğer') === s.dataset.gn && has[t.key]).length; s.textContent = c ? c + ' testte özel bilgi' : ''; });
  const lost = tree?.card === info.card ? Object.keys(has).filter(k => !keys.has(k)) : [];
  $('t-notes').textContent = [n && n + ' testte özel bilgi var', lost.length && 'Kartta artık olmayan testin bilgisi: ' + lost.map(label).join(', ')].filter(Boolean).join('. ');
  $('t-notes').title = lost.map(k => label(k) + ': ' + has[k]).join('\n');
}
const NOTE_ICON = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4.5h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-8.5L7 20.5v-4H4a1 1 0 0 1-1-1v-10a1 1 0 0 1 1-1z"/><path d="M7.5 9h9M7.5 12.5h6"/></svg>';
function openNote(t) {
  if (info.card !== card || $('i-text').disabled) return;
  return showNote(t, card, info.tests?.[t.key] || '');
}
async function showNote(t, of, text) {
  const me = note = {card: of, key: t.key, saved: text, box}; me.first = me.saved;
  $('n-head').textContent = label(t.key) + ' ' + t.desc; $('n-text').value = me.saved; say('n-state'); drawRefs('n-refs', {}); drawNoteBar();
  $('n-when').textContent = !box ? 'Bu bilgi, test analiz edilince kullanılır.' + (t.done ? ' Testin kayıtlı sonucu var; Analizi başlat’a bastığınızda bu test yeniden analiz edilir.' : '')
    : 'Bu bilgi ancak test yeniden analiz edilince kullanılır. “Yalnız kaydet” derseniz şimdiki sonuç değişmez.';
  $('note').showModal(); $('n-text').focus();
  if (me.saved) try { const d = await api('/api/card_info?card=' + encodeURIComponent(me.card) + '&test=' + encodeURIComponent(me.key)); if (note === me && $('n-text').value.trim() === d.text) drawRefs('n-refs', d); } catch { /* taninan malzeme listesi olmadan da yazilir */ }
}
async function saveNote() {
  clearTimeout(noteTimer); const of = note, text = $('n-text').value;
  if (!of || text.trim() === of.saved) return;
  try { const d = await api('/api/card_info', {card: of.card, test: of.key, text}); of.saved = d.text;
    if (info.card === of.card) { info.tests = d.tests; drawNotes(); }
    if (box?.key === of.key && box.card === of.card) { box.changed = of.saved !== box.first; box.note = of.saved; if (!box.form) box.ver = null; drawBar(); }
    if (note === of) { say('n-state', $('n-text').value.trim() === of.saved ? 'Kaydedildi' : '', 'good'); drawRefs('n-refs', d); } }
  catch (e) { if (note === of) say('n-state', 'Kaydedilemedi: ' + e.message, 'err'); throw e; }
}
/* Kaydedilemeyen metin kaybolmasin: pencere yalniz kayit bitince kapanir. */
const closeNote = () => saveNote().then(() => $('note').close()).catch(() => {});
/* Yeniden baslatma yalniz test penceresinde ve Sonuclar ekraninda; onayli testte ancak kullanilmamis bilgi varsa anlamli. */
function drawNoteBar() {
  const t = note?.box && boxTest(note.box), b = $('n-again'); b.hidden = !t; $('n-close').textContent = t ? 'Yalnız kaydet' : 'Kaydet'; $('n-close').classList.toggle('primary', !t);
  if (t) { b.disabled = again(t) || note.box.busy || elsewhere(note.box) || (t.st === 'ok' && !note.box.d?.new_info && $('n-text').value.trim() === note.first);
    b.title = b.disabled ? again(t) ? 'Yeniden başlatma zaten sırada.' : elsewhere(note.box) ? 'Süren analiz bitince açılır.' : 'Yeni bilgi yazınca açılır.' : ''; }
}
$('n-again').addEventListener('click', async () => { const me = note; try { await saveNote(); } catch { return; } $('note').close(); if (box && box === me.box) restart(); });
$('n-text').addEventListener('input', () => { say('n-state'); drawNoteBar(); clearTimeout(noteTimer); noteTimer = setTimeout(() => saveNote().catch(() => {}), 700); });
$('n-close').addEventListener('click', closeNote); $('note').addEventListener('cancel', e => { e.preventDefault(); closeNote(); });
$('note').addEventListener('pointerdown', e => { if (e.target === $('note')) { const r = $('note').getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) closeNote(); } });
function noteButton(t) {
  const b = el('button', {type: 'button', class: 'nbtn', 'data-note': t.key, onclick: () => openNote(t)});
  b.innerHTML = NOTE_ICON;
  return b;
}
let treeOf = ''; const opened = new Set(); let known = new Set();
async function loadTree() {
  if (!card) { $('testtree').replaceChildren(); return; }
  const want = card;
  try { const t = await api('/api/tests?card=' + encodeURIComponent(card)); if (want !== card) return; tree = t; }
  catch (e) { $('testtree').textContent = e.message; tree = null; return; }
  if (treeOf === card) for (const t of tree.tests) if (!known.has(t.key)) picked.add(t.key);   // sonradan gelen test de secili baslar
  known = new Set(tree.tests.map(t => t.key));
  if (treeOf !== card) { treeOf = card; opened.clear(); picked = new Set(tree.tests.map(t => t.key)); }
  const big = tree.tests.length > BIG;
  $('testtree').replaceChildren(...[...grouped(tree.tests)].map(([s, ts]) => {
    const all = el('input', {type: 'checkbox', 'aria-label': s + ' testlerinin tümü', 'data-g': s, onchange: e => { ts.forEach(t => picked[e.target.checked ? 'add' : 'delete'](t.key)); marks(); }});
    const ul = el('ul', {}, ts.map(t => el('li', {}, el('label', {}, el('input', {type: 'checkbox', 'data-k': t.key, onchange: e => { picked[e.target.checked ? 'add' : 'delete'](t.key); marks(); }}), el('b', {}, label(t.key)), el('span', {}, t.desc, t.done ? el('span', {class: 'muted'}, ' (kayıtlı)') : null)), noteButton(t))));
    return el('section', {class: 'tgroup'}, all, el('details', {open: !big || opened.has(s), ontoggle: e => opened[e.target.open ? 'add' : 'delete'](s)}, el('summary', {}, s, el('span', {class: 'muted num', 'data-n': s}), el('span', {class: 'muted', 'data-gn': s})), ul));
  }));
  marks(); drawInfo();
}
function marks() {
  document.querySelectorAll('#testtree [data-k]').forEach(i => i.checked = picked.has(i.dataset.k));
  document.querySelectorAll('#testtree [data-g]').forEach(i => { const ks = tree.tests.filter(t => (t.sequence || 'Diğer') === i.dataset.g), n = ks.filter(t => picked.has(t.key)).length; i.checked = n === ks.length; i.indeterminate = n > 0 && n < ks.length;
    i.parentElement.querySelector('[data-n]').textContent = n + ' / ' + ks.length; });
  $('t-count').textContent = picked.size + ' / ' + (tree?.tests.length || 0) + ' seçili';
}
$('s-workers').addEventListener('change', e => { const n = e.target; if (n.value) n.value = Math.min(+n.max, Math.max(+n.min, Math.round(+n.value))); });
async function start(demo) {
  say('s-msg'); $('start').disabled = $('demo').disabled = true;
  try {
    await saveInfo();
    if (!demo) { if (!picked.size) throw new Error('En az bir test seçin.');
      await api('/api/settings', {workers: $('s-workers').value, card_context: $('s-ctx').checked}); }
    const body = demo ? {demo: true} : {card, tests: [...picked], force: $('s-force').checked};
    try { await api('/api/start', body); }
    catch (e) { if (!e.manual) throw e; if (!confirm(e.message + ' Devam edilsin mi?')) { $('start').disabled = $('demo').disabled = false; return; } await api('/api/start', {...body, drop_manual: true}); }
    await refresh(); attach(app.run); go('live');
  } catch (e) { say('s-msg', e.message, 'err'); if (e.need === 'models') { go('models'); say('r-msg', e.message, 'err'); } }
  $('start').disabled = $('demo').disabled = false;
}
/* ---- Yeni kart ekle: yalniz analizin okudugu dosyalar secilir; dosya adi onemsizdir, icerigi sunucu denetler */
const CARD_FILES = [
  {id: 'schematic', title: 'Şematik analiz', hint: 'Kartın şematik analiz çıktısı (JSON)', suffix: '_analyzedschems.json'},
  {id: 'testseq', title: 'Test akışı', hint: 'TestStand tam dışa aktarımı, full.json', suffix: '_full.json'}];
let adding = null;
/* fix: sematigi eksik kart; test akisi zaten klasorde oldugu icin yalniz eksik dosya istenir. */
function openAdd(fix = '') {
  adding = {fix, files: {}, auto: '', found: null, overwrite: false};
  $('c-head').textContent = fix ? 'Kart ' + fix + ': eksik dosyayı ekle' : 'Yeni kart ekle';
  $('c-card').value = fix; $('c-card').readOnly = !!fix; say('c-msg'); say('c-ok');
  $('c-files').replaceChildren(...CARD_FILES.map(f => {
    const input = el('input', {type: 'file', accept: '.json', hidden: true, id: 'c-in-' + f.id, onchange: e => { const x = e.target.files[0]; e.target.value = ''; if (x) pickFile(f, x); }});
    return el('li', {id: 'c-li-' + f.id}, el('div', {}, el('b', {}, f.title), el('span', {class: 'cname'}), el('span', {class: 'cstate', role: 'status'})),
      el('button', {type: 'button', 'aria-label': f.title + ' dosyasını seç', onclick: () => input.click()}, 'Dosya seç'), input);
  }));
  drawAdd(); $('addcard').showModal(); $('c-files').querySelector('button:not([hidden])').focus();
}
async function pickFile(f, file) {
  const me = adding, slot = me.files[f.id] = {name: file.name, state: 'Okunuyor…'};
  me.overwrite = false; me.found = null; say('c-msg'); drawAdd();
  try { slot.data = JSON.parse((await file.text()).replace(/^\uFEFF/, '')); }
  catch { slot.state = 'Dosya okunamadı: geçerli JSON değil.'; slot.bad = true; }
  if (adding === me && me.files[f.id] === slot) await checkFiles(me);    // bu arada baska dosya secilmis olabilir
}
async function checkFiles(me) {
  const turn = me.turn = (me.turn || 0) + 1, body = {fix: me.fix}, slots = CARD_FILES.filter(f => me.files[f.id]?.data !== undefined);
  for (const f of slots) body[f.id] = me.files[f.id].data;
  drawAdd(); if (!slots.length) return;
  let r, fail = '';
  try { r = await api('/api/card_check', body); } catch (e) { fail = e.message; }
  if (adding !== me || me.turn !== turn) return;
  for (const f of slots) { const s = me.files[f.id], c = r?.files[f.id];
    s.ok = !!c && !c.error; s.bad = !s.ok; s.state = c ? c.error || c.info : fail || 'Dosya denetlenemedi.'; }
  me.found = r || null; const box = $('c-card');
  if (!me.fix && (!box.value.trim() || box.value === me.auto)) box.value = me.auto = r?.card || '';    // elle yazilan numara degismez
  drawAdd();
}
function drawAdd() {
  for (const f of CARD_FILES) {
    const li = $('c-li-' + f.id), s = adding.files[f.id], have = !!adding.fix && f.id === 'testseq';
    li.className = s?.ok || have ? 'ok' : s?.bad ? 'bad' : '';
    li.querySelector('.cname').textContent = have ? 'Zaten ekli' : s?.name || f.hint;
    li.querySelector('.cstate').textContent = have ? '' : s?.state || '';
    const b = li.querySelector('button'); b.hidden = have; b.textContent = s ? 'Değiştir' : 'Dosya seç';
  }
  const no = $('c-card').value.trim(), r = adding.found, warn = [...(r?.warnings || [])];
  const ready = CARD_FILES.every(f => adding.files[f.id]?.ok || (adding.fix && f.id === 'testseq'));
  if (r?.card && no && no !== r.card && !warn.some(w => w.includes(r.card))) warn.push('Dosyaların içinde kart numarası ' + r.card + ' olarak geçiyor.');
  $('c-warn').replaceChildren(...warn.map(w => el('li', {}, w)));
  $('c-from').textContent = r?.card && no === r.card ? r.same ? 'İki dosyanın içinde de aynı numara geçiyor.' : 'Dosya içeriğinden okundu, kontrol edin.'
    : ready && !no ? 'Dosyaların içinde kart numarası bulunamadı, siz yazın.' : '';
  $('c-dest').textContent = ready && no ? 'Uygulama klasörüne şu adla kopyalanır: ' + CARD_FILES.filter(f => adding.files[f.id]).map(f => no + f.suffix).join(', ') : '';
  $('c-save').textContent = adding.overwrite ? 'Üzerine yaz' : 'Kartı ekle';
  $('c-save').disabled = !!adding.busy || !no || !ready;
}
$('add').addEventListener('click', () => openAdd());
$('c-cancel').addEventListener('click', () => $('addcard').close());
$('c-card').addEventListener('input', () => { adding.overwrite = false; say('c-msg'); drawAdd(); });
$('cardform').addEventListener('submit', async e => {
  e.preventDefault(); if ($('c-save').disabled) return;
  const me = adding, body = {card: $('c-card').value.trim(), overwrite: me.overwrite};
  for (const f of CARD_FILES) if (me.files[f.id]) body[f.id] = me.files[f.id].data;
  me.busy = true; say('c-msg'); drawAdd();
  try {
    await api('/api/card', body);
    card = body.card; treeOf = ''; nameCache.delete(card);
    if (adding === me) $('addcard').close();
    await refresh(); say('c-ok', 'Kart ' + body.card + ' eklendi ve seçildi.', 'good');
  } catch (x) {
    if (adding !== me) return;
    me.busy = false; me.overwrite = !!x.exists; drawAdd();
    say('c-msg', x.exists ? x.message + '. Üzerine yazarsanız eski dosya silinir.' : x.message, 'err');
  }
});

// ---------------------------------------------------------------- modeller
const KEYSRC = {file: 'Anahtar bu bilgisayarda şifreli kayıtlı', session: 'Anahtar yalnız uygulama açıkken tutuluyor', env: 'Anahtar .env dosyasından', none: 'Anahtar girilmedi'};
const ROLE = [['main', 'Ana model', 'Ön analiz, analist ve verifier bu modelle çalışır.'],
  ['block', 'Blok kontrol', 'Aynı bloktaki testleri birlikte okuyup çelişki arar. Uzun sürer; daha güçlü bir model seçilebilir.'],
  ['final', 'Son kontrol', 'Raporun bütününü okur, çelişen testi geri gönderir. Birden çok modelin birbirini puanlaması bu sürümde yok.']];
const lists = {}; let editing = null;
async function fetchModels(id) {
  const c = app.settings.connections.find(x => x.id === id); if (!c) return;
  lists[id] = (await api('/api/models', c)).models; return lists[id];
}
function drawModels() {
  const s = app.settings;
  $('conns').replaceChildren(...s.connections.map(c => el('div', {class: 'conn'}, el('div', {}, el('b', {}, c.name), el('small', {}, c.url), el('small', {}, KEYSRC[c.key_source] + (lists[c.id] ? ', ' + lists[c.id].length + ' model' : ''))),
    el('button', {onclick: () => edit(c)}, 'Düzenle'), el('button', {onclick: async () => { if (confirm(c.name + ' bağlantısı ve anahtarı silinsin mi?')) { await api('/api/connection/delete', {id: c.id}); drafts = null; refresh(); } }}, 'Sil'))));
  $('cf-keynote').textContent = s.key_persistent ? 'Windows hesabınıza şifreli kaydedilir, tarayıcıya geri gönderilmez.' : 'Bu işletim sisteminde anahtar yalnız uygulama açıkken tutulur.';
  if (!$('roles').contains(document.activeElement)) drawRoles();
}
let drafts = null;
const limitText = r => { const m = Math.round(drafts.timeouts[r] / 60);
  return 'Model ' + m + ' dakika hiç veri göndermezse çağrı ' + (r === 'block' ? 'aynı süreyle bir kez daha denenir.' : [2, 4, 8].map(x => x * m).join(', ') + ' dakika sınırla yeniden denenir.') + ' Yazmaya devam eden cevap kesilmez.'; };
function drawRoles() {
  const s = app.settings; drafts ??= JSON.parse(JSON.stringify({roles: s.roles, timeouts: s.timeouts}));
  $('roles').replaceChildren(...ROLE.map(([r, t, d]) => {
    const v = drafts.roles[r], id = 'dl-' + r, res = el('p', {class: 'msg res', id: 'res-' + r, role: 'status'});
    const connSel = el('select', {onchange: async e => { const c = e.target.value; drafts.roles[r] = c ? {conn: c, model: ''} : r === 'main' ? {conn: '', model: ''} : null;
      drawRoles(); if (c && !lists[c]) try { await fetchModels(c); drawModels(); drawRoles(); } catch (x) { say('res-' + r, x.message + ' Model adını elle yazabilirsiniz.', 'err'); } }},
      el('option', {value: ''}, r === 'main' ? 'Bağlantı seçin' : 'Ana modelle aynı'), s.connections.map(c => el('option', {value: c.id, selected: v?.conn === c.id}, c.name)));
    const known = lists[v?.conn];
    const model = v?.conn ? el('label', {}, 'Model', known?.length ? el('select', {onchange: e => { v.model = e.target.value; }}, el('option', {value: ''}, 'Model seçin'), [...new Set([...known, v.model].filter(Boolean))].map(m => el('option', {value: m, selected: m === v.model}, m)))
      : el('input', {value: v.model, id, placeholder: 'model adı', spellcheck: false, oninput: e => { v.model = e.target.value; }})) : el('span');
    return el('div', {class: 'role'}, el('h3', {}, t), el('p', {}, d), el('p', {id: 'lim-' + r}, limitText(r)), el('div', {class: 'f'}, el('label', {}, 'Bağlantı', connSel), model,
      el('label', {}, 'Sessizlik sınırı (dk)', el('input', {type: 'number', min: 1, max: 1440, value: Math.round(drafts.timeouts[r] / 60), onchange: e => { drafts.timeouts[r] = Math.max(1, +e.target.value || 1) * 60; $('lim-' + r).textContent = limitText(r); }})),
      v?.conn ? el('button', {onclick: async e => { e.target.disabled = true; say('res-' + r, 'Deneniyor. Düşünen modelde bir dakikayı bulabilir.');
        try { const p = await api('/api/probe', {...s.connections.find(c => c.id === v.conn), model: v.model});
          say('res-' + r, (p.tools ? 'Model hazır (' + p.seconds.toLocaleString('tr') + ' sn). Araç çağrısı çalışıyor' : 'Model cevap verdi ama araç çağıramıyor; analist kanıt toplayamaz') + (p.thinking ? ', düşünme ayarı işliyor.' : '. Düşünme ayarı işlemiyor; bağlantının düşünme ayarını değiştirip deneyin.'), p.tools && p.thinking ? 'good' : 'err'); }
        catch (x) { say('res-' + r, x.message, 'err'); } e.target.disabled = false; }}, 'Dene') : el('span')), res);
  }));
}
function edit(c) {
  editing = c?.id || null; $('cf-title').textContent = c ? c.name + ' bağlantısını düzenle' : 'Yeni bağlantı';
  $('cf-url').value = c?.url || ''; $('cf-key').value = ''; $('cf-key').placeholder = c && c.key_source !== 'none' ? 'Kayıtlı. Değiştirmek için yazın' : '';
  $('cf-name').value = c?.name || ''; $('cf-think').value = c?.thinking_style || 'template';
  const ca = c && c.ssl !== '0' && c.ssl !== '1'; $('cf-ssl').value = ca ? 'ca' : c?.ssl || '0'; $('cf-ca').value = ca ? c.ssl : ''; $('cf-calabel').hidden = !ca;
  $('cf-cancel').hidden = !c; say('cf-msg'); if (c) $('cf-url').focus();
}
$('cf-ssl').addEventListener('change', e => { $('cf-calabel').hidden = e.target.value !== 'ca'; });
$('cf-cancel').addEventListener('click', () => edit(null));
$('connform').addEventListener('submit', async e => {
  e.preventDefault(); $('cf-save').disabled = true; say('cf-msg', 'Bağlanılıyor.');
  try {
    const {id} = await api('/api/connection', {id: editing, url: $('cf-url').value, key: $('cf-key').value, name: $('cf-name').value, thinking_style: $('cf-think').value,
      ssl: $('cf-ssl').value === 'ca' ? $('cf-ca').value.trim() || '?' : $('cf-ssl').value});
    $('cf-key').value = ''; drafts = null; await refresh();
    const c = app.settings.connections.find(x => x.id === id);
    try {
      const m = await fetchModels(id); if (!drafts.roles.main.conn) drafts.roles.main = {conn: id, model: m.length === 1 ? m[0] : ''};
      edit(null); drawModels(); drawRoles(); say('cf-msg', m.length + ' model bulundu. Sağdan rollere atayıp kaydedin.', 'good');
    } catch (x) { edit(c); drawRoles(); say('cf-msg', 'Bağlantı kaydedildi. ' + x.message, 'err'); }
  } catch (x) { say('cf-msg', x.message, 'err'); }
  $('cf-save').disabled = false;
});
$('r-save').addEventListener('click', async () => {
  try { await api('/api/settings', drafts); drafts = null; await refresh(); drawRoles(); say('r-msg', 'Kaydedildi.', 'good'); } catch (x) { say('r-msg', x.message, 'err'); }
});

// ---------------------------------------------------------------- sonuclar
/* Kart Hata Bulma Asistani henuz bagli degil: dugme hazir oldugunu gosterir, aktarilmis gibi davranmaz. */
function handoffButton(h, demo, tell, cls) {
  return el('button', {class: cls, disabled: !h?.ready, title: h?.ready ? '' : (h?.reasons || ['Rapor hazır değil.']).join('\n'),
    onclick: () => tell(demo ? 'Demo sonucu aktarılmaz. Gerçek analizde rapor buradan aktarılacak.'
      : 'Henüz aktarılmadı: Kart Hata Bulma Asistanı bu uygulamaya bağlı değil. Şimdilik Sonuçlar ekranından JSON raporunu indirebilirsiniz.')}, 'Kart Hata Bulma Asistanına aktar');
}
let R = {card: '', demo: false, doc: null, key: ''};
const trDate = s => (s || '').replace(/^(\d+)-(\d+)-(\d+) (\d+:\d+).*/, '$3.$2.$1\u00a0$4');
async function showResults(c, demo) { say('r-redo'); R = {card: c, demo, doc: null, key: ''}; go('results'); }
/* Ekran acilinca ve bir kosu bitince cagrilir: secili test ve yazilmakta olan duzenleme yerinde kalir. */
async function loadResults() {
  const me = R, opts = app.cards.filter(c => c.report).map(c => ({v: c.card, t: 'Kart ' + c.card}));
  if ((S?.run.demo && (S.report || S.end)) || R.demo) opts.push({v: 'demo', t: 'Demo sonucu'});
  if (!R.card && opts.length) { R.demo = opts[0].v === 'demo'; R.card = R.demo ? S.run.card : opts[0].v; }
  $('r-card').replaceChildren(...opts.map(o => el('option', {value: o.v, selected: o.v === (R.demo ? 'demo' : R.card)}, o.t))); $('r-card').hidden = !opts.length;
  const empty = why => { R.doc = null; drawRedo(); closeResult(); for (const id of ['r-list', 'r-dl', 'r-handoff', 'r-over', 'r-note']) $(id).replaceChildren(); $('r-sum').textContent = why; };
  if (!R.card) return empty('Henüz rapor yok. Bir analiz bitince burada açılır.');
  if (!R.doc) empty('');
  const q = 'card=' + encodeURIComponent(R.card) + (R.demo ? '&demo=1' : ''); let doc;
  try { doc = await api('/api/report?' + q); } catch (e) { if (me === R) empty(e.message); return; }
  if (me !== R || view !== 'results') return;     // bu arada baska kart veya ekran secilmis olabilir
  R.doc = doc; say('r-redo'); drawRedo();
  const n = R.doc.counts; $('r-sum').textContent = n.tests + ' test, ' + n.needs_review + ' incelenecek' + (n.no_info ? ', ' + n.no_info + ' testte bilgi eksik' : '') + (n.missing ? ', ' + n.missing + ' analiz edilmedi' : '') + '. ' + trDate(R.doc.generated_at);
  $('r-note').textContent = R.doc.final_control?.note || '';
  if (!window.TA_API) $('r-dl').replaceChildren(...['json', 'md'].map(k => el('a', {href: '/api/download?kind=' + k + '&' + q}, k === 'json' ? 'JSON indir' : 'Markdown indir')));
  const h = R.doc.handoff || {ready: false, reasons: ['Bu rapor eski sürümle yazılmış; analizi yeniden çalıştırın.']}, note = el('p', {class: 'msg', role: 'status'});
  $('r-handoff').replaceChildren(handoffButton(h, R.demo, t => { note.textContent = t; }, 'neon'), note,
    ...(h.ready ? [] : [el('ul', {}, h.reasons.map(x => el('li', {}, x)))]));
  const row = R.doc.tests.find(t => t.key === R.key);
  if (!row) return overview();
  if (box?.key !== R.key) return pick(R.key);
  box.row = row; if (!box.form) box.ver = null;
  drawList(); drawBar();
}
/* unfolded: acik gruplar. Arama veya suzgec varken gruplar acik gelir, kapatilanlar folded'da durur. */
const unfolded = new Set(), folded = new Set();
/* Grubun adi, o grubun baslik testidir ("2000. Besleme Testleri"): kural evidence.is_container_step ile ayni. */
function headOf(g, heads) {
  const m = /^\[?(\d+)\]?[.\s]+(.*)$/.exec(g.trim()), low = x => (x || '').trim().replace(/\s+/g, ' ').toLocaleLowerCase('tr');
  return heads.find(t => t.test === m?.[1]) || heads.find(t => low(t.description) && low(t.description) === low(m ? m[2] : g));
}
const NO_INFO = 'analiz_edilemedi';
function drawList() {
  const only = $('r-only').checked, q = $('r-find').value.trim().toLocaleLowerCase('tr'), all = q || only;
  const lost = t => t.status === NO_INFO, hit = t => (!only || t.status !== 'onayli') && (!q || (label(t.key) + ' ' + (t.description || '')).toLocaleLowerCase('tr').includes(q));
  const seen = R.doc.tests.filter(hit), row = t => el('button', {class: lost(t) ? 'nonet' : t.status === 'incele' ? 'review' : '', 'aria-current': t.key === R.key ? 'true' : null, onclick: () => leaveForm() && pick(t.key)},
    el('b', {}, label(t.key)), t.description || '', el('span', {}, lost(t) ? ['bilgi eksik', bang()] : t.status === 'incele' ? 'incele' : t.manual ? t.manual.approved ? 'elle onaylı' : 'elle düzenlendi' : 'onaylı', query(t.status === 'onayli' && !t.manual?.approved && list(t.questions).length)));
  /* Baslik testi kendi grubunun adinda durur; grubu bulunamayan baslik listede kalir. */
  const groups = () => { const by = grouped(R.doc.tests), heads = R.doc.tests.filter(t => t.is_group), of = new Map([...by.keys()].map(g => [g, headOf(g, heads)])), used = new Set(of.values()), live = new Set(seen);
    return [...by].map(([g, ts]) => [g, ts.filter(t => live.has(t) && !used.has(t)), of.get(g)]).filter(([, ts, h]) => ts.length || h && live.has(h)); };
  const top = $('r-list').scrollTop;
  $('r-list').replaceChildren(el('button', {'aria-current': R.key ? null : 'true', onclick: () => leaveForm() && overview()}, el('b', {}, 'Kart'), 'Kart özeti', el('span')),
    ...groups().map(([g, ts, h]) => { const mine = [...ts, ...(h && hit(h) ? [h] : [])], bad = mine.filter(t => t.status === 'incele').length, none = mine.filter(lost).length;
      const isOpen = all ? !folded.has(g) : unfolded.has(g);
      const press = e => { e.preventDefault(); if (h && h.key !== R.key && !leaveForm()) return;      // her basis grubu acar veya kapatir, basligin sayfasini da gosterir
        if (all) folded[isOpen ? 'add' : 'delete'](g); else unfolded[isOpen ? 'delete' : 'add'](g);
        if (h && h.key !== R.key) pick(h.key); else drawList();
        [...document.querySelectorAll('#r-list summary')].find(x => x.dataset.g === g)?.focus(); };
      return el('details', {open: isOpen},
        el('summary', {'data-g': g, 'aria-current': h && h.key === R.key ? 'true' : null, onclick: press}, el('span', {class: 'gname'}, g), el('span', {class: 'num'}, [ts.length && ts.length + ' test', (bad || none) && ' '].filter(Boolean).join(','), bad ? el('b', {}, bad + ' incele') : null, none ? el('b', {class: 'nonet'}, (bad ? ', ' : '') + none + ' bilgi eksik') : null)), ts.map(row)); }),
    seen.length ? '' : el('p', {class: 'muted'}, 'Eşleşen test yok.'));
  $('r-list').scrollTop = top;
}
async function overview() {
  R.key = ''; closeResult(); drawList(); const me = R, o = R.doc.card_overview, names = await namesOf(R.card); if (me !== R || R.key) return;
  const sec = [['Çalışma mantığı', 'working_logic_md'], ['Güç mimarisi', 'power_md'], ['Sinyal zinciri', 'signal_md'], ['Test akışı', 'test_flow_md']].filter(([, k]) => o[k]);
  $('r-over').replaceChildren(el('div', {class: 'doc'}, el('h2', {}, 'Kart ' + R.card), sec.length ? sec.map(([t, k]) => [el('h3', {}, t), el('p', {}, tint(o[k], names))]) : el('p', {class: 'muted'}, 'Kart özeti üretilmemiş.')));
}
function pick(key) {
  R.key = key; drawList(); $('r-over').replaceChildren(); $('d-main').hidden = false;
  openBox($('r-detail'), {card: R.card, demo: !!R.demo, key, row: R.doc.tests.find(t => t.key === key)});
}
function closeResult() { if ($('d-main').parentElement === $('r-detail')) { box = null; $('d-main').hidden = true; } }
/* Sonuc dosyasi okunamazsa rapordaki metin gosterilir. */
const reported = t => ({key: t.key, description: t.description, sequence: t.sequence, limit: t.limit.limit_text, nets: t.nets, instrument: t.instrument, analysis: t.analysis, manual: t.manual, reasons: t.review_reasons, info_missing: t.info_missing, questions: t.questions, review_source: t.review_source, review_issue: t.review_issue, final_talk: t.final_talk, rounds: (t.repair_rounds || 0) + 1});
/* Metinde gecen malzeme ve hat adlari renklenir. Adlar kartin sematiginden gelir: baska kelime boyanmaz. */
const nameCache = new Map();
function namesOf(c) {
  if (!nameCache.has(c)) nameCache.set(c, api('/api/names?card=' + encodeURIComponent(c)).then(namePattern).catch(() => { nameCache.delete(c); return null; }));
  return nameCache.get(c);
}
function namePattern({refs, nets}) {
  const kind = new Map();
  for (const n of nets) { kind.set(n, 'net');
    const bare = n.replace(/^\//, ''); if (bare.length > 2 && !/^[+-]?\d+V$/.test(bare)) kind.set(bare, 'net'); }   // "5V" hat adi da olabilir, deger de: boyanmaz
  for (const n of refs) kind.set(n, 'ref');
  const all = [...kind.keys()].sort((a, b) => b.length - a.length).map(n => n.replace(/[\\^$.*+?()[\]{}|\/]/g, '\\$&'));
  return all.length ? {kind, re: new RegExp('(?<![\\p{L}\\p{N}_])(?:' + all.join('|') + ')(?![\\p{L}\\p{N}_])', 'gu')} : null;
}
function tint(text, names) {
  text = String(text ?? ''); if (!names) return [text];
  const out = []; let at = 0;
  for (const m of text.matchAll(names.re)) { out.push(text.slice(at, m.index), el('span', {class: names.kind.get(m[0])}, m[0])); at = m.index + m[0].length; }
  return [...out, text.slice(at)];
}
/* Testi kim, neden geri gonderdi? Suren duzeltme sonuc dosyasina ancak turu bitince yazilir; o ana kadar bulgu olaylardan (back) gelir. */
function returned(triggers, back, names) {
  const T = v => tint(v, names), all = list(triggers).map(t => ({source: t.source, at: t.at, found: findings(t.feedback)}));
  const first = x => (x.found?.[0]?.issue || '').slice(0, 200), last = all.at(-1);
  if (back) { if (last && last.source === back.source && first(last) === first(back)) last.st = back.st; else all.push(back); }
  return all.reverse().map(x => el('section', {class: 'back' + (x.st === 'fixed' ? ' fixed' : x.st ? ' now' : '')},
    el('b', {}, (SOURCE[x.source] || x.source) + (x.st === 'caught' ? ' bu testte hata buldu' : ' bu testi geri gönderdi')),
    el('span', {class: 'num'}, {caught: 'analiste dönecek', open: 'şimdi düzeltiliyor', fixed: 'düzeldi', failed: 'düzelmedi'}[x.st] || (x.at || '').slice(0, 16)),
    x.found?.length ? el('ul', {}, x.found.map(f => el('li', {}, T(txt(f.issue)), txt(f.correction) ? el('p', {}, el('i', {}, 'İstenen düzeltme: '), T(txt(f.correction))) : null))) : el('p', {}, 'Bulgu metni kaydedilmemiş.')));
}
const list = v => Array.isArray(v) ? v : v ? [v] : [];
const txt = v => typeof v === 'string' ? v : v == null ? '' : v.text || v.message || v.claim || JSON.stringify(v);
/* Son kontrol bulgusunun bugunku yeri ve yazismasi. */
const VERDICT = {yanlis: 'metin yanlış', dogru: 'metin doğru, bulgu yersiz', kanit_yetersiz: 'kanıt yetersiz'};
const talkRows = (x, T) => [el('li', {}, el('i', {}, 'Son kontrol: '), T(x.issue)), ...x.steps.map(s => el('li', {}, el('i', {}, (s.who === 'blok' ? 'Blok kontrol, test ' + label(s.test) + ', ' + VERDICT[s.verdict] : 'Son kontrol, ' + (s.again ? 'yeniden sordu' : 'vazgeçti')) + ': '), T(s.text)))];
function pending(fs, names) {
  return (fs || []).map(f => el('section', {class: 'back now'}, el('b', {}, 'Son kontrol bu testte bulgu yazdı'),
    el('span', {class: 'num'}, {reply: 'blok kabul etmedi, son kontrol cevap verecek', fix: 'blok onayladı, analiste gidecek'}[f.st] || 'blok kontrolün kararı bekleniyor'),
    el('ul', {}, el('li', {}, tint(txt(f.issue), names)))));
}
/* Analist hatti veya malzemeyi cikaramadi: neye bakti, kullanici ne yazmali? */
function missingBox(m, T) {
  const row = (t, v) => txt(v) ? el('p', {}, el('b', {}, t + ': '), T(txt(v))) : null, many = (t, v) => list(v).length ? [el('b', {}, t + ':'), el('ul', {}, list(v).map(x => el('li', {}, T(typeof x === 'string' ? x : x.net + (x.kaynak ? ', ' + x.kaynak : '')))))] : null;
  return el('div', {class: 'missing'}, el('h3', {}, bang(), (m.kind === 'malzeme' ? 'Malzeme anlaşılamadı' : 'Ölçülen hat bulunamadı') + ', bu yüzden analiz yapılamadı'), row('Neden', m.reason), many('Bakılan yerler', m.looked),
    many('Doğrulanamayan adaylar', m.candidates), row('Gereken bilgi', m.needed), el('p', {class: 'muted'}, 'Yukarıdaki Bilgi ekle düğmesiyle yazıp testi yeniden başlatın. Örnek: ' + (m.kind === 'malzeme' ? '"Testteki U12, şemadaki U5 regülatörüdür."' : '"Ölçülen hat U5 ile R108 arasındaki hattır."')));
}
function reviewBox(d, warn, m, T) {
  const talks = list(d.final_talk), more = talks.map(x => el('ul', {}, talkRows(x, T)));
  if (!warn.length) return talks.length ? el('details', {class: 'back'}, el('summary', {}, 'Son kontrol bulgusu, ' + (talks.some(x => x.status === 'withdrawn') ? 'vazgeçildi' : 'kapandı')), more) : null;
  const head = el('b', {}, d.incomplete ? 'Düzeltme sürüyor' : m.approved ? 'Kontrollerin itirazı (siz onayladınız)' : 'İncelenmeli'), all = el('ul', {}, warn.map(x => el('li', {}, T(x))));
  return el('div', {class: 'warn' + (m.approved ? ' told' : '')}, head, d.review_source ? [el('p', {class: 'src'}, d.review_source + '.'), d.review_issue ? el('p', {}, T(d.review_issue)) : null,
    el('details', {}, el('summary', {}, 'Ayrıntı'), all, more)] : all);
}
function detail(d, names, back, asks) {
  const T = v => tint(v, names);
  const a = d.analysis || {}, f = [['Limit', d.limit], ['Ağ', list(d.nets).join(', ')], ['Cihaz', d.instrument], ['Tur', d.rounds], ['Araç sorgusu', d.tools]].filter(x => x[1]);
  const sec = (t, v) => txt(v) ? [el('h3', {}, t), el('p', {}, T(txt(v)))] : [];
  const why = d.reasons?.length ? d.reasons : [], issues = list(d.issues).filter(i => /critical|major/i.test(i.severity));
  const quests = list(d.questions?.length ? d.questions : a.open_questions).map(txt).filter(Boolean), m = d.manual || {}, day = x => new Date(x.replace(' ', 'T')).toLocaleString('tr', {dateStyle: 'long', timeStyle: 'short'}), warn = [...new Set([...why, ...issues.map(i => txt(i.message))])];
  const body = a => [sec('Testte yapılan', a.q1), sec('Şematikteki karşılığı', a.q2), sec('Amaç ve özet', a.q3),
    list(a.q4).length ? [el('h3', {}, 'Kontrol edilen malzemeler'), el('table', {}, el('tbody', {}, list(a.q4).map(r => el('tr', {}, el('td', {}, T(r.ref)), el('td', {}, r.pin ? 'bacak ' + r.pin : ''), el('td', {}, T(r.reason))))))] : null,
    list(a.q5).length ? [el('h3', {}, 'Test kalırsa kontrol sırası'), el('ol', {}, list(a.q5).map(x => el('li', {}, T(txt(x)))))] : null,
    sec('Önceki testlerin etkisi', a.q6_prev), sec('Sonraki testlere etkisi', a.q6_next)];
  return el('div', {class: 'doc'}, el('h2', {}, label(d.key) + ' ' + (d.description || '')), el('p', {class: 'muted'}, d.sequence || ''),
    m.edited ? el('p', {class: 'mark'}, 'Elle düzenlendi, ' + day(m.edited)) : null, m.approved ? el('p', {class: 'mark'}, 'Elle onaylandı, ' + day(m.approved)) : null,
    el('div', {class: 'facts'}, f.map(([t, v]) => el('div', {}, el('span', {}, t), el('b', {}, t === 'Ağ' ? T(v) : String(v))))),
    pending(asks, names), returned(d.triggers, asks?.some(f => f.st === 'fix') ? null : back, names),
    d.info_missing ? missingBox(d.info_missing, T) : [reviewBox(d, warn, m, T), quests.length ? el('div', {class: 'askbox' + (m.approved ? ' told' : '')}, el('b', {}, m.approved ? null : query(quests.length), m.approved ? 'Açık sorular (siz onayladınız)' : 'Açık sorular'),
      el('ul', {}, quests.map(x => el('li', {}, T(x)))), m.approved ? null : el('p', {class: 'muted'}, 'Analiz yapıldı, bu nokta kesin değil. Sizce uygunsa Onayla ile işareti kaldırın.')) : null],
    a.error ? sec('Analiz üretilemedi', a.error) : null, body(a),
    d.original ? el('details', {}, el('summary', {}, 'Modelin özgün metni'), body(d.original)) : null);
}
/* Test sonucu ve dugmeleri (d-main): canli ekranda teste basinca acilan pencerede, Sonuclar ekraninda sagda durur.
   row: Sonuclar'da testin rapordaki satiri; suren kosu bu kartin degilse durum oradan okunur. */
let box = null;
function openBox(host, of) {
  const me = box = {row: null, ver: null, d: null, form: null, note: null, changed: false, busy: false, ...of};
  host.append($('d-main')); host.scrollTop = 0; say('d-msg'); $('d-body').replaceChildren(); drawBar();
  api('/api/card_info?card=' + encodeURIComponent(me.card) + '&test=' + encodeURIComponent(me.key)).then(d => { if (me === box) { me.note = me.first = d.text; drawBar(); } })
    .catch(x => { if (me === box) say('d-msg', x.message, 'err'); });
}
$('matrix').addEventListener('click', e => {
  const b = e.target.closest('[data-key]'); if (!b) return; b.blur(); $('d-main').hidden = false;
  openBox($('drawer'), {card: S.run.card, demo: !!S.run.demo, key: b.dataset.key}); $('drawer').showModal();
});
const own = b => !!S && S.run.card === b.card && !!S.run.demo === b.demo;     // ekrandaki kosu bu kartin mi?
const elsewhere = b => !!S && !S.end && !own(b);
function boxTest(b) {
  const t = own(b) ? S.tests.get(b.key) : null, r = b.row;
  if (t && (!r || !S.end)) return t;
  return r && {key: r.key, desc: r.description || '', limit: r.limit.limit_text, st: t?.st === 'error' ? 'error' : r.status !== 'onayli' ? 'review' : 'ok', no_info: r.status === NO_INFO, error: t?.error, edited: !!r.manual?.edited, approved: !!r.manual?.approved};
}
async function loadBox(me, t) {
  me.ver = boxVer(t);
  const head = [el('h2', {}, label(t.key) + ' ' + t.desc), el('p', {class: 'muted'}, t.limit ? 'Limit ' + t.limit : '')]; let kids;
  let d = null; const ver = me.ver;
  try { d = await api('/api/test?card=' + encodeURIComponent(me.card) + '&key=' + encodeURIComponent(t.key) + (me.demo ? '&demo=1' : '')); kids = [detail(d, await namesOf(me.card), own(me) ? t.back : null, asksOn(me))]; }
  catch (x) { kids = me.row ? [detail(reported(me.row), await namesOf(me.card))] : [...head, el('p', {}, x.message)]; }
  if (me === box && me.ver === ver && !me.form) { me.d = d; $('d-body').replaceChildren(...kids); drawBar(); }
}
/* Kosu bitince rapor da yazilmistir: kilit ve itirazlar yeniden okunur. */
const asksOn = b => own(b) && !S.end && S.judge ? S.finalFound.get(b.key) : null;
const boxVer = t => (asksOn(box) || []).map(f => f.id + f.st).join() + '|' + (t.ver || 0) + '|' + (t.back ? t.back.st + (t.back.found?.length || 0) : '') + '|' + (own(box) ? (S.end || '') + S.run.id : 'rapor');
/* Testin suren verifier'i. Eski surumle baslamis kosu bu istegi tanimaz. */
const verifying = t => own(box) && !S.end && S.info?.verifier_restart && !again(t) && open().find(k => k.key === t.key && k.kind === 'verifier');
/* Basinca ne olacagi, basmadan once yazar. */
function restartNote(t) {
  if (!own(box) || S.end) return 'Yalnız bu test baştan analiz edilir, ardından bloğu ve rapor yenilenir.';
  const o = open(), mine = o.find(k => k.key === t.key), audited = o.some(k => k.kind === 'blok' && k.tests?.includes(t.key));
  if (S.stage === 'on_analiz' || S.stage === 'hazirlik' || !S.stage) return 'Ön analiz bitince başlar.';
  if (S.stage === 'son' || S.stage === 'rapor') return 'Son kontrol bitince başlar; ardından bloğu ve rapor yenilenir. Yeni sonuç gelene kadar eskisi durur.';
  if (mine && verifying(t)) return 'Şu an verifier aşamasında, ' + dur(nowT() - mine.t0) + ' oldu. Verifier’ı yeniden başlatırsanız analistin metni korunur, yalnız denetim baştan yapılır. Yeniden başlat derseniz analist de baştan yazar.';
  if (mine) return 'Şu an ' + mine.name + ' aşamasında, ' + dur(nowT() - mine.t0) + ' oldu. Yeniden başlatırsanız bu çalışma kesilir ve test baştan başlar.';
  if (t.st === 'wait') return 'Sırada bekliyor. Hemen başlat derseniz ilk boş kanala girer.';
  if (audited) return 'Bloğu şu an denetleniyor. Yeniden başlatırsanız denetim kesilir ve yeni sonuçtan sonra baştan yapılır.';
  return 'İlk boş kanalda baştan analiz edilir.' + (t.st === 'ok' || t.st === 'review' ? ' Yeni sonuç gelene kadar eskisi durur.' : '');
}
/* Dugmeler testin durumuna gore degisir: onayli testi ayni bilgiyle yeniden calistirmanin anlami yok. */
function drawBar() {
  const t = box && boxTest(box); if (!t) return;
  $('d-bar').hidden = !!box.form; for (const id of ['d-lock', 'd-state']) $(id).hidden = !!box.form; if (box.form) return;
  const wait = again(t), n = $('d-note'), show = (id, on, off) => { $(id).hidden = !on; $(id).disabled = !!off; }, d = box.d || {};
  const other = elsewhere(box), end = !S || !!S.end, off = box.busy || other;
  const ok = t.st === 'ok' && !wait, result = ok || t.st === 'review', m = d.manual || {}, stuck = box.busy || !end;
  const ask = ok && !m.approved && list(d.questions).length > 0, both = !ok || ask ? ' ve Onayla' : '';      // acik sorulu onayli test de onaylanabilir
  const lock = noNet(t) && !other ? '' : other ? 'Şu an ' + (S.run.demo ? 'demo' : 'kart ' + S.run.card) + ' analizi sürüyor. Bitince bu testi de düzenleyebilir, onaylayabilir veya yeniden başlatabilirsiniz.' : !result || m.approved && ok ? '' : !end ? t.edited ? 'Metniniz kontrol ediliyor; Düzenle' + both + ' bitince açılır.' : 'Düzenle' + both + ', blok kontrol ve son kontrol bitince açılır; onlar bu metni hâlâ düzeltebilir.' : d.locked || '';
  const fresh = box.changed || d.new_info ? 'Yeni bilgiyle yeniden başlat' : end && d.new_model ? 'Yeni modelle yeniden başlat' : '', why = fresh || (ok ? '' : 'Yeniden başlat');
  const lost = noNet(t); show('d-edit', result && !lost, stuck || !box.d || !!d.locked); $('d-edit').title = $('d-approve').title = lock;
  show('d-approve', (t.st === 'review' || ask) && !lost && !wait || m.approved, stuck || (!m.approved && (!box.d || !!d.locked))); $('d-approve').textContent = m.approved ? 'Onayı geri al' : 'Onayla';
  show('d-check', end && d.recheck, box.busy); show('d-restore', end && m.edited, box.busy); show('d-again', wait || why, wait || off);
  // mavi yalniz yapilacak asil is buysa: yeni bilgi veya model var, test hatali, yarim kalmis ya da modeli susmus
  const silent = own(box) && open().some(k => k.key === t.key && nowT() - k.seen > HUSH);
  const ver = verifying(t); show('d-verify', ver, box.busy || ver?.asked);
  $('d-verify').textContent = ver?.asked ? 'Verifier yeniden başlatılıyor' : 'Verifier’ı yeniden başlat'; $('d-verify').classList.toggle('primary', !!ver && silent && !ver.asked);
  $('d-again').classList.toggle('primary', !wait && !(ver && !fresh) && (!!fresh || t.st === 'error' || silent || end && !result));
  $('d-again').textContent = wait ? 'Yeniden başlatma sırada' : t.st === 'wait' && !end ? 'Hemen başlat' : why;
  if (!n.firstChild) { n.innerHTML = NOTE_ICON; n.append(el('span')); }
  n.disabled = box.note == null; n.classList.toggle('has', !!box.note); n.classList.toggle('primary', lost && !wait && !fresh && !n.disabled); n.title = box.note || ''; n.lastChild.textContent = box.note ? 'Özel bilgi var' : 'Bilgi ekle';
  $('d-lock').textContent = lock;
  $('d-state').textContent = (t.error ? (t.st === 'error' ? 'Analiz edilemedi: ' : t.edited ? 'Düzenlemeniz denetlenemedi, metniniz duruyor: ' : 'Son yeniden başlatma başarısız, eski sonuç duruyor: ') + plain(t.error) + '. ' : '')
    + (wait ? (['son', 'rapor', 'on_analiz'].includes(S.stage) ? 'Süren aşama bitince başlayacak.' : 'Boş kanal bekleniyor.')
      : !why || other ? '' : (box.changed || d.new_info ? 'Özel bilgi bu sonuçta kullanılmadı. ' : why.startsWith('Yeni modelle') ? 'Bu sonuç başka bir modelle yazıldı, şimdi ' + d.new_model + ' seçili. ' : '') + restartNote(t));
  if (note?.box === box) drawNoteBar();
  if (box.ver !== boxVer(t)) loadBox(box, t);
}
$('d-note').addEventListener('click', () => { const t = boxTest(box); if (t) showNote(t, box.card, box.note); });
/* Istegi gonderir; elle yapilan duzenleme veya onay silinecekse once sorar. */
async function send(path, body) {
  const me = box, tests = own(me) && S.tests.has(me.key) ? [...S.tests.keys()] : R.doc.tests.map(t => t.key); me.busy = true; say('d-msg'); drawBar();
  const go = x => api(path, {card: me.card, test: me.key, demo: me.demo, tests, ...body, ...x}, 60000);
  let r = null;
  try {
    try { r = await go(); } catch (x) { if (!x.manual) throw x; if (confirm(x.message + ' Devam edilsin mi?')) r = await go({drop_manual: true}); }
    if (r && (r.started || path === '/api/manual')) { me.form = null; await refresh(); if (r.started || own(me)) attach(app.run); if (view === 'results' && !r.started) await loadResults(); }
  } catch (x) { r = null; if (me === box) say('d-msg', x.message + (x.need === 'models' ? ' Modeller ekranından seçebilirsiniz.' : ''), 'err'); }
  me.busy = false; drawBar(); return r;
}
async function restart() {
  const me = box, r = await send('/api/restart', {}); if (!r) return;
  me.changed = false; me.first = me.note; if (!r.started) { const t = S.tests.get(me.key); if (t) t.again = true; } drawBar();
}
$('d-again').addEventListener('click', restart);
$('d-verify').addEventListener('click', async () => {
  const k = verifying(boxTest(box)); if (!k) return drawBar();
  if (await send('/api/restart', {what: 'verifier'})) { k.asked = true; drawBar(); }
});
/* "Incele" kalanlari toplu yeniden baslatma: Canli > Testler ve Sonuclar. Elle duzenlenen veya onaylanan metne dokunulmaz,
   zaten sirada olan veya islenen test listeye girmez. */
let redoing = false;
function redoList() {
  const live = view === 'live', of = live ? {card: S.run.card, demo: !!S.run.demo} : {card: R.card, demo: !!R.demo};
  const mine = own(of), ts = live || mine && !S.end ? [...S.tests.values()] : (R.doc?.tests || []).map(row => boxTest({...of, key: row.key, row}));
  const bad = ts.filter(t => (t.st === 'review' || t.st === 'error') && !again(t)), todo = bad.filter(t => !hand(t) && !noNet(t)), lost = bad.filter(noNet).length;
  const all = mine && todo.every(t => S.tests.has(t.key)) ? [...S.tests.keys()] : ts.map(t => t.key);
  return {of, todo: todo.map(t => t.key), skipped: bad.length - todo.length - lost, lost, all};
}
function drawRedo() {
  const live = view === 'live', b = $(live ? 'm-again' : 'r-again'), on = live ? S : R.doc, l = on && redoList();
  b.hidden = !l?.todo.length; if (b.hidden) return;
  const why = elsewhere(l.of) ? 'Süren analiz bitince açılır.' : box?.form ? 'Önce açık düzenlemeyi kaydedin veya vazgeçin.' : '';
  b.textContent = l.todo.length + ' testi yeniden başlat'; b.disabled = redoing || !!why;
  b.title = why || 'İncelenecek testleri baştan analiz eder.' + (l.skipped ? ' Elle düzenlediğiniz ' + l.skipped + ' test atlanır.' : '') + (l.lost ? ' Bilgisi eksik ' + l.lost + ' test atlanır.' : '');
}
async function redo() {
  const l = redoList(), msg = view === 'live' ? 'm-msg' : 'r-redo', n = l.todo.length; if (!n || redoing) return;
  if (!confirm('İncelenecek ' + n + ' test baştan analiz edilecek: ' + l.todo.slice(0, 12).map(label).join(', ') + (n > 12 ? ' ve ' + (n - 12) + ' test daha' : '') + '.'
    + (l.skipped ? ' Elle düzenlediğiniz ' + l.skipped + ' test atlanacak.' : '') + (l.lost ? ' Bilgisi eksik ' + l.lost + ' test atlanacak.' : '') + ' Yeni sonuç gelene kadar eskisi durur. Başlatılsın mı?')) return;
  redoing = true; say(msg); drawRedo();
  try {
    const r = await api('/api/restart', {...l.of, keys: l.todo, tests: l.all}, 60000);
    if (r.started) { await refresh(); attach(app.run); } else for (const k of r.keys) { const t = S.tests.get(k); if (t) t.again = true; }
    if (msg === 'r-redo') say(msg, r.keys.length + ' test yeniden başlatıldı. Canlı ekranından izleyebilirsiniz.', 'good');
  } catch (x) { say(msg, x.message + (x.need === 'models' ? ' Modeller ekranından seçebilirsiniz.' : ''), 'err'); }
  redoing = false; if (S) S.dirty = true; drawRedo(); render();
}
for (const id of ['m-again', 'r-again']) $(id).addEventListener('click', redo);
$('d-check').addEventListener('click', () => send('/api/manual', {action: 'check'}));
$('d-approve').addEventListener('click', () => send('/api/manual', {action: box.d.manual?.approved ? 'unapprove' : 'approve'}));
$('d-restore').addEventListener('click', () => { if (confirm('Düzenlemeniz silinip modelin özgün metnine dönülsün mü?')) send('/api/manual', {action: 'restore'}); });
/* Duzenleme formu: bolumler ayni kalir, yalniz icleri degisir. */
$('d-edit').addEventListener('click', () => {
  const me = box, a = me.d.analysis, area = (v, rows, name) => el('textarea', {value: v, rows, 'aria-label': name});
  const one = (k, t) => { const x = area(txt(a[k]), 2); return {k, x, node: el('label', {}, el('span', {}, t), x), get: () => x.value}; };
  const rows = el('div'), add = (r = {}) => { const row = el('div', {class: 'q4row'}, el('input', {value: r.ref || '', placeholder: 'malzeme', 'aria-label': 'Malzeme', spellcheck: false}), el('input', {value: r.pin || '', placeholder: 'bacak', 'aria-label': 'Bacak', spellcheck: false}), area(r.reason || '', 1, 'Neden'),
    el('button', {type: 'button', 'aria-label': 'Satırı sil', title: 'Satırı sil', onclick: () => row.remove()}, '✕')); rows.append(row); return row; };
  list(a.q4).forEach(r => add(typeof r === 'string' ? {ref: r} : r));
  const steps = area(list(a.q5).map(x => txt(x).replace(/\s*\n\s*/g, ' ')).join('\n'), 4);
  const f = [one('q1', 'Testte yapılan'), one('q2', 'Şematikteki karşılığı'), one('q3', 'Amaç ve özet')], g = [one('q6_prev', 'Önceki testlerin etkisi'), one('q6_next', 'Sonraki testlere etkisi')];
  const fields = () => ({...Object.fromEntries([...f, ...g].map(x => [x.k, x.get()])), q5: steps.value.split('\n'), q4: [...rows.children].map(r => { const [ref, pin, reason] = [...r.children].map(x => x.value); return {ref, pin, reason}; })});
  $('d-body').replaceChildren(el('div', {class: 'edit'}, el('h2', {}, label(me.key) + ' testini düzenle'),
    el('p', {class: 'muted'}, 'Kaydedince verifier ve blok kontrol metninizi okur. Metninizi değiştirmezler, itirazları varsa burada gösterirler.'),
    f.map(x => x.node), el('div', {}, el('label', {}, el('span', {}, 'Kontrol edilen malzemeler')), rows, el('button', {type: 'button', onclick: () => add().firstChild.focus()}, '+ Malzeme')),
    el('label', {}, el('span', {}, 'Test kalırsa kontrol sırası (her satır bir adım)'), steps), g.map(x => x.node),
    el('div', {class: 'nfoot'}, el('button', {type: 'button', onclick: () => { if (leaveForm()) { me.ver = null; drawBar(); } }}, 'Vazgeç'),
      el('button', {type: 'button', class: 'primary', onclick: async e => { if (me.busy) return; const b = e.target; b.disabled = true; await send('/api/manual', {action: 'edit', fields: fields()}); b.disabled = false; $('d-main').parentElement.scrollTop = 0; }}, 'Kaydet ve kontrol et'))));
  me.form = {fields, first: JSON.stringify(fields())}; say('d-msg'); drawBar(); $('d-main').parentElement.scrollTop = 0; f[0].x.focus();
});
/* Kaydedilmemis metin sorulmadan silinmez. */
function leaveForm() {
  if (box?.form && JSON.stringify(box.form.fields()) !== box.form.first && !confirm('Kaydedilmemiş düzenlemeniz silinsin mi?')) return false;
  if (box) box.form = null; return true;
}
const closeBox = () => { if (leaveForm()) $('drawer').close(); };
$('drawer').addEventListener('close', () => { box = null; });
$('drawer').addEventListener('cancel', e => { e.preventDefault(); closeBox(); });
$('d-close').addEventListener('click', closeBox);
$('drawer').addEventListener('click', e => { if (e.target === $('drawer')) closeBox(); });

// ---------------------------------------------------------------- baglama
function go(v) {
  view = v; if (v !== 'results') closeResult(); for (const n of ['setup', 'live', 'results', 'models']) $('view-' + n).hidden = n !== v;
  document.querySelectorAll('#tabs button').forEach(b => b.dataset.view === v ? b.setAttribute('aria-current', 'page') : b.removeAttribute('aria-current'));
  if (S) S.dirty = true; if (v === 'results') loadResults(); if (v === 'live') render();
  if (v === 'models') for (const c of app.settings.connections) if (!lists[c.id] && c.key_source !== 'none') fetchModels(c.id).then(() => { drawModels(); drawRoles(); }).catch(() => {});
}
$('tabs').addEventListener('click', e => e.target.dataset.view && leaveForm() && go(e.target.dataset.view));
/* Kanala tiklamak o ajanin yazdigini acar. Liste surekli yenilendigi icin click degil pointerdown. */
const choose = e => { const b = e.target.closest('[data-task]'); if (!b || (e.type === 'keydown' && e.key !== 'Enter' && e.key !== ' ') || e.button > 0) return;
  if (e.type === 'keydown') e.preventDefault(); sel = b.dataset.task ? +b.dataset.task : null; setTab('model'); };
for (const id of ['lanes', 'st-list']) for (const ev of ['pointerdown', 'keydown']) $(id).addEventListener(ev, choose);
$('tabbar').addEventListener('click', e => { const t = e.target.closest('[data-tab]')?.dataset.tab; if (t) setTab(t); });
$('tabbar').addEventListener('keydown', e => { const d = {ArrowRight: 1, ArrowLeft: -1}[e.key]; if (!d) return; setTab(TABS[(TABS.indexOf(tab) + d + 3) % 3]); $('tab-' + tab).focus(); });
$('last-ev').addEventListener('click', () => setTab('log'));
$('l-find').addEventListener('input', drawLog); $('l-only').addEventListener('change', drawLog);
$('stop').addEventListener('click', async () => { if (!confirm('Analiz durdurulsun mu? Biten testler kayıtlı kalır.')) return;
  $('stop').disabled = true; try { await api('/api/stop', {id: S.run.id}, 10000); say('h-msg'); }
  catch (e) { go('live'); say('h-msg', 'Durdurma komutuna yanıt gelmedi. baslat.bat penceresini yeniden açın, bağlantı gelince Durdur\u2019a yeniden basın.', 'err'); }
  finally { setTimeout(() => { $('stop').disabled = false; }, 3000); } });
$('start').addEventListener('click', () => start(false)); $('demo').addEventListener('click', () => start(true));
$('t-all').addEventListener('click', () => { picked = new Set(tree?.tests.map(t => t.key)); marks(); });
$('t-none').addEventListener('click', () => { picked.clear(); marks(); });
$('r-card').addEventListener('change', e => { if (!leaveForm()) { e.target.value = R.demo ? 'demo' : R.card; return; } const d = e.target.value === 'demo'; showResults(d ? S.run.card : e.target.value, d); });
for (const [i, ev] of [['r-only', 'change'], ['r-find', 'input']]) $(i).addEventListener(ev, () => { folded.clear(); if (R.doc) drawList(); });
$('legend').replaceChildren(...Object.entries(KIND).map(([k, t]) => el('span', {}, el('i', {class: 'sw', style: 'background:var(--' + k + ')'}), t)),
  el('span', {title: 'Cevap token sınırında kesildi, süresinde gelmedi veya hata verdi; aynı soru yeniden soruldu.'}, el('canvas', {id: 'lg-retry', width: 36, height: 36, style: 'width:18px;height:18px'}), 'yeniden deneme'));
{ loadPalette(); const c = $('lg-retry').getContext('2d'); c.scale(2, 2); drawBadge(c, 9, 9); }
setInterval(() => S && render(), 500); requestAnimationFrame(frame);
refresh().then(() => { if (app.run) attach(app.run); go(app.run?.alive ? 'live' : app.settings.connections.length ? 'setup' : 'models'); })
  .catch(e => { document.body.append(el('p', {class: 'msg err'}, 'Uygulama açılamadı: ' + e.message)); });
