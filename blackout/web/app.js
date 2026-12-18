'use strict';
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const set = (el, html) => { if (el._h !== html) { el._h = html; el.innerHTML = html; } };
const clock = (t) => new Date(t * 1000).toLocaleTimeString('en-CA', { hour: '2-digit', minute: '2-digit', hour12: false });
const day = (t) => { const d = new Date(t * 1000); return d.toDateString() === new Date().toDateString() ? '' : d.toLocaleDateString('en-CA', { month: 'short', day: 'numeric' }); };
const dur = (s) => { s = Math.round(s); const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60; return (h ? h + ':' + String(m).padStart(2, '0') : m) + ':' + String(s % 60).padStart(2, '0'); };
const size = (b) => b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : Math.round(b / 1e6) + ' MB';
let S = null, recs = [], picked = null, asking = false, editing = false;

// ---- talking to the Mac ----
let noticeTimer;
function notice(text, stay) {
  const n = $('#notice');
  clearTimeout(noticeTimer);
  n.hidden = !text; n.textContent = text || '';
  n.dataset.stay = stay ? '1' : '';
  if (text && !stay) noticeTimer = setTimeout(() => { n.hidden = true; }, 7000);
}
async function post(path, data = {}) {
  try {
    const r = await fetch('/api/' + path, { method: 'POST', headers: { 'X-Blackout': '1', 'Content-Type': 'application/json' }, body: JSON.stringify(data) });
    const j = await r.json();
    if (!r.ok) { notice(j.error); return null; }
    await refresh();
    return j;
  } catch { notice('No answer from the Mac. Check that Blackout Radio is still running there.', true); return null; }
}
let fails = 0;
async function refresh() {
  try {
    S = await (await fetch('/api/state')).json();
    if (fails > 1) notice('');
    fails = 0;
    draw();
  } catch (e) {
    if (e instanceof TypeError || e instanceof SyntaxError) { if (++fails > 1) notice('No answer from the Mac. Check that Blackout Radio is still running there.', true); } else throw e;
  }
}

// ---- live sound on this device ----
const sound = {
  on: false, ctx: null, at: 0, stop: null,
  async start() {
    if (this.on) return;
    this.on = true;
    this.ctx ||= new (window.AudioContext || window.webkitAudioContext)();
    this.ctx.resume();
    const abort = new AbortController();
    this.stop = () => abort.abort();
    while (this.on) {
      try {
        const reader = (await fetch('/api/audio', { signal: abort.signal })).body.getReader();
        let rest = new Uint8Array(0);
        this.at = 0;
        while (this.on) {
          const { done, value } = await reader.read();
          if (done) break;
          const b = new Uint8Array(rest.length + value.length);
          b.set(rest); b.set(value, rest.length);
          const n = b.length >> 1;
          rest = b.slice(n * 2);
          this.play(new Int16Array(b.buffer, 0, n));
        }
      } catch { /* try again below */ }
      if (this.on) await new Promise((r) => setTimeout(r, 1000));
    }
  },
  play(pcm) {
    if (!pcm.length) return;
    const now = this.ctx.currentTime;
    if (this.at > now + 1.5) return;                      // too far behind: drop a little to catch up
    if (this.at < now + 0.02) this.at = now + 0.3;        // small cushion against Wi-Fi hiccups
    const buf = this.ctx.createBuffer(1, pcm.length, 24000), ch = buf.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
    const src = this.ctx.createBufferSource();
    src.buffer = buf; src.connect(this.ctx.destination); src.start(this.at);
    this.at += buf.duration;
  },
  end() { this.on = false; this.stop?.(); this.ctx?.suspend(); },
};

// ---- drawing ----
const BANDS = [[88, 108, 2, 0], [162.39, 162.56, 0.025, 3], [0.5, 1.7, 0.2, 1], [5, 17, 2, 0], [26.95, 27.42, 0.05, 2], [118, 137, 2, 0], [144, 148, 0.5, 1], [462.5, 467.75, 0.75, 2]];
function dial() {
  const r = S.radio, c = S.channels.find((x) => x.id === r.channel);
  const f = r.hearing ? r.hearing.mhz : c ? (c.best ?? c.freqs[0]) : r.mode === 'scan' ? null : 101.1;
  const band = f === null ? null : BANDS.find((b) => f >= b[0] - 0.01 && f <= b[1] + 0.01) || [f - 1, f + 1, 0.5, 1];
  if (!band) return dial.last || '';
  const [lo, hi, st, dec] = band, pos = (x) => (2 + 96 * (x - lo) / (hi - lo)).toFixed(2) + '%';
  let h = '';
  const marks = new Map();
  for (const s of S.channels) for (const q of s.freqs) if (q >= lo && q <= hi && s.snr != null && s.snr > 6) marks.set(q, s.snr);
  for (const g of Object.values(S.found)) for (const x of g.items) if (x.mhz >= lo && x.mhz <= hi && !marks.has(x.mhz)) marks.set(x.mhz, x.snr);
  for (const [q, s] of marks) h += `<i style="left:${pos(q)};height:${Math.round(Math.min(64, 8 + s * 1.6))}px"></i>`;
  h += '<hr>';
  for (let x = lo; x <= hi + 1e-6; x += st) h += `<span style="left:${pos(x)}">${x.toFixed(dec)}</span>`;
  h += `<u style="left:${pos(f)}"></u>`;
  return (dial.last = h);
}
const SWITCHES = [['smart', 'Smart recording', 'The AI on your Mac listens for important news and keeps only that'], ['hourly', 'Hourly news', 'Records 10 minutes at the top of each hour'],
  ['outage', 'When the internet drops', 'Records the news station for 30 minutes'], ['voice', 'Voices while scanning', 'Keeps only the parts where someone talks'], ['text', 'Turn speech into text', 'Transcribes new recordings on your Mac']];
const KINDS = { manual: 'You pressed record', smart: 'Smart recording', hourly: 'Hourly news', outage: 'Internet dropped', alert: 'Emergency alert' };

function draw() {
  const r = S.radio, c = S.channels.find((x) => x.id === r.channel), scanning = r.mode === 'scan';
  const only = scanning && r.scan_only && S.channels.find((x) => x.id === r.scan_only);
  // header
  const net = S.internet.up === false ? `<span><b class="bad">Internet down</b>${S.internet.since ? ' since ' + clock(S.internet.since) : ''}</span>` : S.internet.up ? '<span><b>Internet</b> working</span>' : '';
  set($('#status'), net + (S.demo ? '<span><b>Demo</b> simulated stations</span>' : r.ok ? '<span><b>Dongle</b> connected</span>' : `<span><b class="bad">${esc(r.status)}</b></span>`));
  // now playing
  let freq = '', name = '', about = '';
  if (!r.ok) { freq = '–'; name = 'No radio'; about = r.status; }
  else if (r.busy) { freq = '…'; name = r.busy; about = 'This takes a few seconds'; }
  else if (r.hearing) { freq = r.hearing.mhz.toFixed(3); name = r.hearing.label; about = 'Someone is talking'; }
  else if (scanning) { freq = 'Scan'; name = only ? only.name : 'Checking every source'; about = r.status !== 'Connected' ? r.status : 'Stops when someone talks, then moves on' + (r.loop ? `. One round takes ${r.loop.toFixed(1)} s` : ''); }
  else if (c) { freq = c.label; name = c.name; about = `${c.about}. Signal: ${r.word.toLowerCase() || 'checking'}`; if (r.booking) about = `${KINDS[r.booking.kind]}, recording until ${clock(r.booking.until)}`; }
  else { freq = '–'; name = 'Choose a station'; about = 'Or switch on Scan everything'; }
  $('#freq').textContent = freq; $('#name').textContent = name; $('#about').textContent = about;
  $('#play').textContent = sound.on ? 'Stop' : 'Listen';
  const full = scanning && !r.scan_only;
  $('#scan').setAttribute('aria-checked', full); $('#scan').textContent = 'Scan everything: ' + (full ? 'on' : 'off');
  $('#record').setAttribute('aria-checked', S.rec.manual); $('#record span').textContent = 'Recording: ' + (S.rec.manual ? 'on' : 'off');
  $('#skip').hidden = !r.hearing;
  set($('#dial'), dial());
  drawGroups(r, only);
  // switches
  const live = S.rec.active.map((a) => `<p class="livebox">${KINDS[a.kind]}: recording, ${dur(a.seconds)}</p>`).join('');
  set($('#switches'), `<h2>Recording</h2>${live}${S.rec.full ? '<p><b>Not enough space to record.</b> Delete some recordings.</p>' : '<p class="soft">Nothing records unless you switch it on.</p>'}` +
    SWITCHES.map(([k, n, a]) => { const on = S.settings.switches[k], p = on && (k === 'smart' || k === 'text') && S.ai.problem;
      return `<button class="switch" role="switch" aria-checked="${on}" data-switch="${k}"><span class="what"><b>${n}</b><span>${a}</span>${p ? `<span><b class="soft" style="color:var(--warn)">${esc(p)}</b></span>` : ''}</span><span class="word">${on ? 'On' : 'Off'}</span><span class="track"></span></button>`; }).join(''));
  const a = S.alert;
  set($('#latest'), '<h2>Latest alert</h2>' + (a ? `<p style="margin:0"><b>${esc(a.title)}</b></p><p class="soft">${day(a.t)} ${clock(a.t)}. ${esc(a.facts?.WHAT ? 'AI summary: ' + a.facts.WHAT : a.body)}</p><p><a href="#alerts"><b>See all alerts and messages</b></a></p>` : '<p class="soft">None heard so far.</p>'));
  if (!$('#setup').hidden) drawSetup();
}

function drawGroups(r, only) {
  const acts = { news: [['fm', 'Find every FM station'], ['check', 'Check signals']], far: [['am', 'Search the AM band'], ['sw', 'Search shortwave']] };
  let h = '';
  for (const g of S.groups) {
    const list = S.channels.filter((c) => c.group === g.id);
    if (!list.length && g.id !== 'news') continue;
    h += `<section class="group"><div class="head"><h2>${g.title}</h2><div class="acts">${(acts[g.id] || []).map(([b, t]) => `<button class="line" data-find="${b}" ${r.ok && !r.busy ? '' : 'disabled'}>${t}</button>`).join('')}</div></div>`;
    if (!list.length) h += '<p style="margin:14px 0 0">No stations yet. Press <b>Find every FM station</b>, then tap one to add it. You can also add one by frequency on the Setup screen.</p>';
    for (const c of list) {
      const on = c.id === r.channel || (only && only.id === c.id) || r.hearing?.id === c.id;
      const sig = (c.kind === 'voice' || c.kind === 'data') && c.snr != null && c.snr < 6 ? 'Quiet' : c.word;
      h += `<div class="row ${on ? 'on' : ''}"><button class="pick" data-listen="${esc(c.id)}"><span class="num">${esc(c.label)}</span><span class="what"><b>${esc(c.name)}</b><span>${esc(c.about)}</span></span><span class="sig ${c.snr >= 12 ? 'good' : ''}">${sig}</span></button>`;
      if (c.kind === 'voice') h += `<label class="tick"><input type="checkbox" data-scan="${esc(c.id)}" ${c.scan ? 'checked' : ''}>Scan</label>`;
      if (c.id.startsWith('my-')) h += `<button class="x" data-remove="${esc(c.id)}">Remove</button>`;
      h += '</div>';
    }
    for (const b of { news: ['fm'], far: ['am', 'sw'] }[g.id] || []) {
      const f = S.found[b];
      if (!f) continue;
      const fresh = f.items.filter((x) => !S.channels.some((c) => Math.abs(c.freqs[0] - x.mhz) < 0.004));
      h += `<div class="found"><b>${{ fm: 'FM', am: 'AM', sw: 'Shortwave' }[b]} search at ${clock(f.t)}:</b> ${f.items.length ? `${f.items.length} on the air${fresh.length ? '. Tap one that is not in your list to hear it.' : ', all in your list.'}` : b === 'fm' ? 'nothing found. Check the antenna.' : 'nothing found. This band needs a long wire antenna.'}
        <div class="chips">${fresh.map((x) => `<button class="line" data-new="${x.mhz}" data-band="${b}">${b === 'fm' ? x.mhz.toFixed(1) : Math.round(x.mhz * 1000)} <span class="soft">${x.word}</span></button>`).join('')}</div></div>`;
    }
    h += '</section>';
  }
  set($('#groups'), h);
}

// ---- recordings ----
const plain = (s) => s.normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
function highlight(text, words) {
  const flat = plain(text);
  if (flat.length !== text.normalize('NFC').length) return esc(text);
  text = text.normalize('NFC');
  const hits = [];
  for (const w of words) { const p = plain(w); for (let i = flat.indexOf(p); i >= 0; i = flat.indexOf(p, i + 1)) if (!/\w/.test(flat[i - 1] || ' ') && !/\w/.test(flat[i + p.length] || ' ')) hits.push([i, i + p.length]); }
  hits.sort((a, b) => a[0] - b[0]);
  let out = '', at = 0;
  for (const [a, b] of hits) if (a >= at) { out += esc(text.slice(at, a)) + '<mark>' + esc(text.slice(a, b)) + '</mark>'; at = b; }
  return out + esc(text.slice(at));
}
async function loadRecs() {
  let d;
  try { d = await (await fetch('/api/recordings')).json(); } catch { return; }
  // recordings where your words were heard come first within the last day
  recs = d.items;
  $('#reccount').textContent = recs.length ? `${recs.length} saved, ${size(d.used)} on the Mac` : 'Empty';
  if (!recs.some((m) => m.id === picked)) picked = recs[0]?.id || null;
  const row = (m) => `<div class="row ${m.id === picked ? 'on' : ''}"><button class="pick" data-rec="${m.id}"><span class="num">${clock(m.start)}${day(m.start) ? `<small class="soft" style="display:block;font:400 15px Barlow">${day(m.start)}</small>` : ''}</span><span class="what"><b>${esc(m.name)}</b><span>${esc(m.why)}</span></span><span class="sig">${m.open ? 'Recording' : dur(m.seconds)}</span></button></div>`;
  const key = recs.filter((m) => m.words?.length || m.kind === 'alert'), rest = recs.filter((m) => !key.includes(m));
  set($('#reclist'), recs.length ? (key.length && rest.length ? `<p class="soft" style="margin:14px 0 4px"><b>Alerts and your words</b></p>${key.map(row).join('')}<p class="soft" style="margin:22px 0 4px"><b>Everything else</b></p>${rest.map(row).join('')}` : recs.map(row).join(''))
    : '<p style="margin-top:20px">Nothing saved. Switch on a recording option on the Listen screen to start.</p>');
  set($('#wipe'), asking ? `<div class="ask"><p style="margin-bottom:4px"><b>Delete all recordings, transcripts, alerts and messages?</b></p><p class="soft">This cannot be undone. Your stations and settings stay. Any recording in progress stops first.</p><div class="acts"><button class="solid danger" data-wipe="yes">Delete everything</button><button class="line" data-wipe="no">Cancel</button></div></div>`
    : '<button class="line danger" data-wipe="ask">Delete everything</button>');
  drawRec();
}
function drawRec() {
  const m = recs.find((x) => x.id === picked), el = $('#recdetail');
  el.hidden = !m;
  if (!m) { el._h = ''; return; }
  const busy = m.state === 'waiting' || m.state === 'working';
  const text = m.transcript?.length ? m.transcript.map((l) => `<p class="said"><time>${dur(l.t)}</time><span>${highlight(l.text, m.words)}</span></p>`).join('') : m.transcript ? '<p>No words were recognised.</p>' : '';
  const html = `<h2>${esc(m.name)}, ${clock(m.start)}</h2><p class="soft" style="margin:4px 0 0">${esc(m.why)}, ${dur(m.seconds)}</p>` +
    (m.open ? '<p style="margin-top:18px">Still recording. You can play it when it ends.</p>' : `<audio controls preload="metadata" src="/recordings/${m.id}.wav"></audio><div class="acts"><a class="line" style="display:flex;align-items:center;text-decoration:none" href="/recordings/${m.id}.wav?download" download>Save a copy</a><button class="line" data-del="${m.id}">Delete</button></div>`) +
    (m.summary ? `<div class="sum"><b>AI summary</b><p>${esc(m.summary)}</p></div>` : '<div style="height:22px"></div>') +
    '<h3>Transcript</h3>' + (text ? '<p class="soft">Made on your Mac. It can contain mistakes, so check the audio for anything important.</p>' + text
      : busy ? '<p>Working on it. This can take a minute.</p>' : `<p>${m.state ? esc(m.state) : 'Not transcribed yet.'}</p>${m.open ? '' : `<button class="line" data-text="${m.id}">Turn into text</button>`}`);
  // do not rebuild the player while it is being used
  const a = el.querySelector('audio');
  if (a && !a.paused && el._id === m.id) return;
  el._id = m.id;
  set(el, html);
}

// ---- alerts ----
async function loadEvents() {
  let ev;
  try { ev = await (await fetch('/api/events')).json(); } catch { return; }
  const when = (e) => `<div class="when">${clock(e.t)}<small>${day(e.t)}</small></div>`;
  const alerts = ev.filter((e) => e.kind !== 'message'), L = { WHAT: 'What', WHERE: 'Where', ACTION: 'What to do' };
  set($('#alertlist'), alerts.length ? alerts.map((e) => {
    const f = e.facts && Object.keys(e.facts).length ? '<p>AI summary of the voice message. Check it against the recording.</p><dl class="facts">' + Object.entries(e.facts).map(([k, v]) => `<dt>${L[k]}</dt><dd>${esc(v)}</dd>`).join('') + (e.heard ? `<dt>Heard</dt><dd>“${esc(e.heard)}”</dd>` : '') + '</dl>' : e.body ? `<p>${esc(e.body)}</p>` : '';
    return `<div class="event ${e.kind === 'alert' && !e.test ? 'real' : ''}">${when(e)}<div><b>${esc(e.title)}</b>${f}${e.recording ? `<p><a href="#recordings" data-open="${esc(e.recording)}"><b>Play the recording</b></a></p>` : ''}</div></div>`;
  }).join('') : '<p>None so far. Stay on a news station to catch alert tones.</p>');
  const msgs = ev.filter((e) => e.kind === 'message');
  set($('#msglist'), msgs.length ? msgs.map((e) => `<div class="event msg">${when(e)}<div><b>${esc(e.title)}</b> <span class="soft">${esc(e.about)}</span><br>${esc(e.body)}</div></div>`).join('') : '<p style="margin-top:14px">None so far. Choose Ham text messages (APRS) on the Listen screen to receive them.</p>');
}

// ---- setup ----
function drawSetup() {
  const r = S.radio, best = Math.max(-9, ...S.channels.filter((c) => c.kind === 'broadcast' && c.mode === 'wfm').map((c) => c.snr ?? -9)), fonts = [];
  const row = (ok, title, text, btn = '') => fonts.push(`<div class="check ${ok ? 'ok' : 'bad'}"><span class="mark">${ok ? 'Ready' : 'Not ready'}</span><span class="what"><b>${title}</b><span>${text}</span>${btn}</span></div>`);
  row(r.ok, 'Dongle', S.demo ? 'Simulated stations are running instead of the dongle.' : esc(r.status));
  row(best >= 12, 'News on FM', r.checked ? (best >= 12 ? 'At least one news station comes in clearly.' : 'No news station is clear. Move the antenna near a window.') : 'Not checked yet.', `<button class="line" style="margin-top:8px" data-find="check">Check signals</button>`);
  row(S.ai.ready && !S.ai.problem, 'Speech to text and AI', S.ai.doing === 'Downloading speech files' ? 'Downloading speech files. This can take several minutes.' : S.ai.problem || 'Works on your Mac without internet.',
    `<div class="acts" style="margin-top:8px">${/speech files/.test(S.ai.problem) && !S.ai.doing ? '<button class="line" data-ai="download">Download speech files</button>' : ''}<button class="line" data-ai="check">Check again</button></div>`);
  if (S.phone) row(true, 'Your phone', `On the same Wi-Fi, open <b style="display:inline">${esc(S.phone)}</b> and add it to your Home Screen. It works without internet while your router has power.`);
  row(false, 'Try it offline', 'Switch off the internet at your router for a few minutes, keep the Wi-Fi on, and listen to a station. Do this before you need it.');
  set($('#checks'), fonts.join('').replace(/(<div class="check )bad("><span class="mark">)Not ready(<\/span><span class="what"><b>Try it)/, '$1$2To do$3'));
  if (editing) return;
  const f = $('#setform'), s = S.settings;
  set(f.news_channel, (S.news ? '' : '<option value="">None yet</option>') + S.channels.filter((c) => c.kind === 'broadcast').map((c) => `<option value="${esc(c.id)}">${esc(c.name)}, ${esc(c.label)}</option>`).join(''));
  f.news_channel.value = S.news || ''; f.sensitivity.value = s.sensitivity; $('#sensout').textContent = s.sensitivity + ' dB';
  f.summary_language.value = s.summary_language; f.keywords.value = s.keywords.join(', '); f.limit_gb.value = s.limit_gb; f.gain.value = s.gain == null ? 'auto' : String(s.gain);
}
$('#setform').addEventListener('input', (e) => { editing = true; if (e.target.name === 'sensitivity') $('#sensout').textContent = e.target.value + ' dB'; });
$('#setform').addEventListener('submit', async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  d.limit_gb = String(d.limit_gb).replace(',', '.');
  editing = false;
  if (await post('settings', d)) notice('Settings saved.'); else editing = true;
});
$('#addform').addEventListener('submit', async (e) => {
  e.preventDefault();
  const d = Object.fromEntries(new FormData(e.target));
  d.mhz = d.mhz.replace(',', '.');
  if (isNaN(parseFloat(d.mhz))) return notice('Type the frequency as a number, such as 95.5.');
  if (await post('channel/add', d)) { e.target.reset(); notice('Added. You will find it on the Listen screen.'); }
});

// ---- taps ----
$('#play').onclick = () => { if (sound.on) sound.end(); else { sound.start(); if (S && S.radio.mode === 'idle') { if (!S.news) { sound.end(); draw(); return notice('No station yet. Press Find every FM station, then tap one to add it.'); } return post('listen', { id: S.news }); } } draw(); };
$('#scan').onclick = () => { const on = $('#scan').getAttribute('aria-checked') !== 'true'; if (on) sound.start(); post('scan', { on }); };
$('#record').onclick = () => post('record', { on: !S.rec.manual });
$('#skip').onclick = () => post('skip');
document.addEventListener('click', async (e) => {
  const b = e.target.closest('[data-listen],[data-switch],[data-find],[data-remove],[data-new],[data-rec],[data-del],[data-text],[data-wipe],[data-open],[data-ai]');
  if (!b) return;
  const d = b.dataset;
  if (d.listen) { sound.start(); post('listen', { id: d.listen }); }
  else if (d.switch) post('switch', { name: d.switch, on: !S.settings.switches[d.switch] });
  else if (d.find) post('find', { band: d.find });
  else if (d.remove) post('channel/remove', { id: d.remove });
  else if (d.new) {
    sound.start();
    const mhz = +d.new, r = await post('channel/add', { mhz, name: d.band === 'fm' ? `FM ${mhz.toFixed(1)}` : `${d.band === 'am' ? 'AM' : 'Shortwave'} ${Math.round(mhz * 1000)}`, mode: d.band === 'fm' ? 'wfm' : 'am', lang: 'fr' });
    if (r) post('listen', { id: r.id });
  } else if (d.rec) { picked = d.rec; $('#recdetail')._id = null; loadRecs(); if (innerWidth < 900) $('#recdetail').scrollIntoView({ block: 'start' }); }
  else if (d.del) { await post('recording/delete', { id: d.del }); $('#recdetail')._id = null; loadRecs(); }
  else if (d.text) { await post('recording/text', { id: d.text }); loadRecs(); }
  else if (d.open) picked = d.open;
  else if (d.ai) { await post('ai/' + d.ai); if (d.ai === 'check') notice('Checking. The result appears here in a few seconds.'); }
  else if (d.wipe) {
    if (d.wipe === 'yes') { $('#recdetail')._id = null; $('#recdetail').querySelector('audio')?.pause(); const r = await post('delete-everything', { confirm: true }); if (r) notice('Everything was deleted.'); }
    asking = d.wipe === 'ask'; loadRecs();
  }
});
document.addEventListener('change', (e) => { if (e.target.dataset.scan) post('channel/scan', { id: e.target.dataset.scan, on: e.target.checked }); });

function route() {
  const page = ['listen', 'recordings', 'alerts', 'setup'].find((p) => location.hash === '#' + p) || 'listen';
  document.querySelectorAll('.page').forEach((p) => { p.hidden = p.id !== page; });
  document.querySelectorAll('#nav a').forEach((a) => { if (a.hash === '#' + page) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current'); });
  asking = false; editing = false;
  scrollTo(0, 0);
  tick();
}
function tick() {
  refresh();
  if (!$('#recordings').hidden) loadRecs();
  if (!$('#alerts').hidden) loadEvents();
}
addEventListener('hashchange', route);
route();
setInterval(() => { if (!document.hidden) tick(); }, 1000);
