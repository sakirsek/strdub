const DEFAULTS = { enabled: true, mode: 'ask', duck: 0.15, subs: true, output: 'dub', subSize: 100, userStopped: false,
  dubLang: null };
const $ = (id) => document.getElementById(id);
const T = (key, ...args) => (chrome.i18n.getMessage(key) || key).replace(/\{(\d)\}/g, (_, i) => args[i] ?? '');
let settings = { ...DEFAULTS };
// checking | starting | loading | ready | problem | down | stopping
let server = 'checking';
let health = null;
let transitionAt = 0;    // when start/stop was clicked: show the in-between state for a while
let startError = null;   // why the launcher did not work
let checkTimer = null;

function localize() {
  document.documentElement.lang = chrome.i18n.getUILanguage();
  for (const e of document.querySelectorAll('[data-i18n]')) e.textContent = T(e.dataset.i18n);
  for (const e of document.querySelectorAll('[data-i18n-title]')) e.title = T(e.dataset.i18nTitle);
  for (const e of document.querySelectorAll('[data-i18n-aria-label]')) e.setAttribute('aria-label', T(e.dataset.i18nAriaLabel));
}

// Dub languages: the server lists the ones its voice models speak; kept for when it is off.
let targets = [];
let serverTarget = null;

function langName(code) {
  try {
    const name = new Intl.DisplayNames([chrome.i18n.getUILanguage()], { type: 'language' }).of(code);
    return name.charAt(0).toLocaleUpperCase() + name.slice(1);
  } catch {
    return code.toUpperCase();
  }
}

function paintLangs() {
  const sel = $('dubLang');
  const current = settings.dubLang || serverTarget;
  const codes = [...new Set([...targets, ...(current ? [current] : [])])];
  $('langRow').hidden = codes.length === 0;
  const opts = codes.map((c) => [c, langName(c)]).sort((a, b) => a[1].localeCompare(b[1]));
  const sig = opts.map(([c]) => c).join();
  if (sel.dataset.sig !== sig) {
    sel.dataset.sig = sig;
    sel.replaceChildren(...opts.map(([c, name]) => new Option(name, c)));
  }
  if (current) sel.value = current;
}

function fmt(sec) {
  sec = Math.max(0, Math.round(sec));
  const m = Math.floor(sec / 60), s = sec % 60;
  return m >= 60 ? `${Math.floor(m / 60)}:${String(m % 60).padStart(2, '0')}:${String(s).padStart(2, '0')}` : `${m}:${String(s).padStart(2, '0')}`;
}

function problemText(h) {
  if (!h?.problem) return null;
  return h.problem_code && chrome.i18n.getMessage('problem_' + h.problem_code)
    ? T('problem_' + h.problem_code, h.problem_arg || '') : h.problem;
}

function paintHeader() {
  const lamp = $('lamp'), sv = $('server');
  const bad = server === 'down' || server === 'problem';
  lamp.className = 'lamp' + (bad ? ' bad' : server === 'ready' && settings.enabled ? ' on' : '');
  sv.className = 'mono server' + (bad ? ' bad' : '');
  sv.textContent = {
    checking: T('srvChecking'), starting: T('srvStarting'), loading: T('srvLoading'),
    ready: T('srvReady'), problem: T('srvProblem'), down: T('srvDown'), stopping: T('srvStopping'),
  }[server];
  $('stop').hidden = !['ready', 'loading', 'problem'].includes(server);
}

function paintServerCard() {
  const card = $('down'), title = $('downTitle'), text = $('downText'), btn = $('start'), code = $('downCode');
  card.hidden = server === 'ready' || server === 'checking' || server === 'stopping';
  card.classList.toggle('wait', server === 'starting' || server === 'loading');
  code.hidden = true;
  btn.hidden = server !== 'down';
  btn.disabled = false;
  if (server === 'down') {
    // If it stopped itself when idle it is "asleep": the extension starts it again when a dubbed video plays.
    title.textContent = settings.userStopped ? T('downTitleStopped') : T('downTitleAsleep');
    text.textContent = settings.userStopped ? T('downTextStopped') : T('downTextAsleep');
    if (startError) {
      title.textContent = T('startFailedTitle');
      text.textContent = T('startFailedText', startError);
      code.textContent = 'uv run python native_host_install.py';
      code.hidden = false;
    }
  } else if (server === 'starting') {
    title.textContent = T('startingTitle');
    text.textContent = T('startingText');
  } else if (server === 'loading') {
    title.textContent = T('loadingTitle');
    text.textContent = T('loadingText');
  } else if (server === 'problem') {
    title.textContent = T('problemTitle');
    text.textContent = problemText(health) || T('problemRetry');
  }
}

async function checkServer() {
  const was = server;
  const r = await chrome.runtime.sendMessage({ type: 'api', path: '/health' }).catch((e) => ({ error: String(e), down: true }));
  if (r?.data) {
    health = r.data;
    startError = null;
    if (health.target && health.targets) {
      serverTarget = health.target;
      targets = health.targets;
      chrome.storage.local.set({ serverTarget, targets });
      paintLangs();
    }
    if (server === 'stopping' && Date.now() - transitionAt < 15000) {
      // stopping: wait even if it still answers
    } else {
      server = health.ok ? 'ready' : health.loading ? 'loading' : 'problem';
    }
    $('server').title = [
      health.whisper && `whisper ${health.whisper.replace(/^large-v3-/, '')}`,
      health.translator && health.translator.replace(':', ' '),
      health.tts && health.tts.split(':')[0],
    ].filter(Boolean).join(' · ');
    $('duckDesc').textContent = health.background ? T('duckDescBg') : T('duckDesc');
  } else {
    // after a start it takes a few seconds to come up
    server = server === 'starting' && Date.now() - transitionAt < 30000 ? 'starting' : 'down';
  }
  paintHeader();
  paintServerCard();
  if (was !== server) refreshVideo();
  // check often in in-between states, rarely otherwise
  clearTimeout(checkTimer);
  const busy = ['starting', 'loading', 'stopping', 'checking'].includes(server);
  checkTimer = setTimeout(checkServer, busy ? 1000 : 5000);
}

async function startServer() {
  $('start').disabled = true;
  settings.userStopped = false;
  chrome.storage.local.set({ userStopped: false });
  startError = null;
  server = 'starting';
  transitionAt = Date.now();
  paintHeader();
  paintServerCard();
  const r = await chrome.runtime.sendMessage({ type: 'start' }).catch((e) => ({ ok: false, error: String(e) }));
  if (!r?.ok) {
    startError = r?.noHost ? T('launcherNotRegistered')
      : r?.code && chrome.i18n.getMessage('launcher_' + r.code) ? T('launcher_' + r.code)
      : T('launcherFailed', r?.error || T('unknownError'));
    server = 'down';
    paintHeader();
    paintServerCard();
    return;
  }
  checkServer();
}

async function stopServer() {
  // stopped by hand: it must not start by itself when a video plays (it starts from the button)
  settings.userStopped = true;
  chrome.storage.local.set({ userStopped: true });
  server = 'stopping';
  transitionAt = Date.now();
  paintHeader();
  paintServerCard();
  $('video').hidden = true;
  await chrome.runtime.sendMessage({ type: 'stop' }).catch(() => null);
  setTimeout(checkServer, 1200);
}

async function refreshVideo() {
  let st = null;
  try {
    const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
    if (tab?.id != null) st = await chrome.tabs.sendMessage(tab.id, { type: 'status' });
  } catch {
    st = null; // not a YouTube tab, or the page has not loaded yet
  }
  const show = !!(st && st.vid && st.consent && settings.enabled && server === 'ready');
  $('video').hidden = !show;
  if (!show) return;

  const subsOnly = st.consent === 'subs';
  const target = st.target || settings.dubLang || health?.target || '';
  $('vtitle').textContent = st.title || st.vid;
  $('langs').textContent = `${(st.lang || '?').toUpperCase()} → ${target.toUpperCase()}${subsOnly ? ' · ' + T('subtitlesWord') : ''}`;
  const [done, total] = st.units || [0, 0];
  const bar = $('bar');
  bar.setAttribute('aria-valuemax', String(total || 0));
  bar.setAttribute('aria-valuenow', String(done));
  $('barFill').style.width = total ? `${Math.round((100 * done) / total)}%` : '0%';

  const waiting = { queued: T('vQueued'), downloading: T('vDownloading'), error: T('vError') }[st.state];
  $('count').textContent = waiting || (total ? T(subsOnly ? 'vTranslated' : 'vReady', done, total) : T('vFinding'));
  $('ahead').textContent = st.ahead == null ? '' : st.ahead < 0 ? T('aheadEnd') : T('ahead', fmt(st.ahead));
}

function paintOutput() {
  const subsOnly = settings.output === 'subs';
  $('duckRow').classList.toggle('off', subsOnly);
  $('duck').disabled = subsOnly;
  // with subtitles only the switch stays on (the size slider still works)
  $('subs').disabled = subsOnly;
  $('subs').checked = subsOnly || settings.subs;
}

function mb(bytes) {
  const m = bytes / 2 ** 20;
  return m >= 1024 ? `${(m / 1024).toFixed(1)} GB` : `${Math.round(m)} MB`;
}

// Cache: asked from the launcher (works while the server is off too)
async function refreshCache(r) {
  r = r || (await chrome.runtime.sendMessage({ type: 'cache', op: 'usage' }).catch(() => null));
  const info = $('cacheInfo');
  if (!r?.ok) {
    info.textContent = T('cacheUnknown');
    $('clear').hidden = true;
    return;
  }
  info.textContent = T('cacheInfo', mb(r.bytes), r.videos);
  info.title = T('cacheRule', r.max_hours, mb(r.max_mb * 2 ** 20));
  $('clear').hidden = r.videos === 0;
}

async function clearCache() {
  const btn = $('clear');
  btn.disabled = true;
  const r = await chrome.runtime.sendMessage({ type: 'cache', op: 'clear' }).catch(() => null);
  btn.disabled = false;
  await refreshCache(r?.ok ? r : null);
  if (r?.ok) {
    $('cacheInfo').textContent = r.kept ? T('cacheClearedKept', mb(r.freed)) : T('cacheCleared', mb(r.freed));
    setTimeout(() => refreshCache(), 4000);
  }
}

function paintSubSize() {
  $('subSizeVal').textContent = T('pct', settings.subSize);
}

async function init() {
  localize();
  settings = await chrome.storage.local.get(DEFAULTS);
  ({ targets, serverTarget } = await chrome.storage.local.get({ targets: [], serverTarget: null }));
  paintLangs();
  $('enabled').checked = settings.enabled;
  $(settings.mode === 'auto' ? 'modeAuto' : 'modeAsk').checked = true;
  $(settings.output === 'subs' ? 'outSubs' : 'outDub').checked = true;
  $('duck').value = Math.round(settings.duck * 100);
  $('duckVal').textContent = T('pct', Math.round(settings.duck * 100));
  $('subSize').value = settings.subSize;
  paintOutput();
  paintSubSize();

  $('enabled').addEventListener('change', (e) => {
    settings.enabled = e.target.checked;
    chrome.storage.local.set({ enabled: settings.enabled });
    paintHeader();
    refreshVideo();
  });
  $('dubLang').addEventListener('change', (e) => {
    settings.dubLang = e.target.value;
    chrome.storage.local.set({ dubLang: settings.dubLang });
  });
  $('subs').addEventListener('change', (e) => {
    settings.subs = e.target.checked;
    chrome.storage.local.set({ subs: settings.subs });
  });
  for (const r of document.querySelectorAll('input[name="mode"]')) {
    r.addEventListener('change', (e) => e.target.checked && chrome.storage.local.set({ mode: e.target.value }));
  }
  for (const r of document.querySelectorAll('input[name="output"]')) {
    r.addEventListener('change', (e) => {
      if (!e.target.checked) return;
      settings.output = e.target.value;
      chrome.storage.local.set({ output: settings.output });
      paintOutput();
    });
  }
  $('duck').addEventListener('input', (e) => {
    $('duckVal').textContent = T('pct', e.target.value);
    chrome.storage.local.set({ duck: Number(e.target.value) / 100 });
  });
  $('subSize').addEventListener('input', (e) => {
    settings.subSize = Number(e.target.value);
    paintSubSize();
    chrome.storage.local.set({ subSize: settings.subSize });
  });
  $('start').addEventListener('click', startServer);
  $('clear').addEventListener('click', clearCache);
  refreshCache();
  $('stop').addEventListener('click', stopServer);

  paintHeader();
  await checkServer();
  await refreshVideo();
  setInterval(refreshVideo, 1000);
}

init();
