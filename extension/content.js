// StrDub content script: watches the YouTube video and plays the dubbed clips on the video's
// timeline. The rule: the voice never falls behind the picture; if needed, the video waits.
(() => {
  'use strict';

  const POLL_MS = 600;
  const TICK_MS = 50;
  const RESUME_AHEAD = 4;    // after a wait, resume once at least this many seconds are ready
  const SKIP_PARTIAL = 0.6;  // if playback jumped this far into a sentence, the video does not wait for it
  const JOIN_MIN_LEFT = 0.8; // dub left in a sentence needed to join it midway (on enabling / seeking)
  const JOIN_FADE_MS = 150;  // fade-in of a clip joined midway
  const JOIN_WAIT_LEFT = 1.2; // if the running sentence lasts longer than this, the video waits for its dub (server: 1.0)
  // Raising and lowering the original (clips with background): the original speech must not leak at sentence edges.
  const PRE_DUCK = 0.1;      // the original starts going down this long before the next clip
  const BRIDGE_GAP = 0.6;    // if the gap between two clips is shorter than this, the original stays down in between
  const RELEASE_AT = 0.08;   // the original starts coming up this long before the clip ends (overlaps the clip's fade-out)
  const MIN_VIDEO_RATE = 0.8; // if the dub runs long, the video slows down at most to this
  const PREFETCH_AHEAD = 40;
  const KEEP_BEHIND = 20;

  // mode: 'ask' = ask on every new video, 'auto' = start without asking
  // output: 'dub' = dubbed voice (+ subtitles), 'subs' = translated subtitles only; subSize: subtitle size (%)
  // userStopped: the server was stopped from the popup; only a click on dub starts it again
  // dubLang: the dub language picked in the popup (null = the server's default, target_lang)
  const settings = { enabled: true, mode: 'ask', duck: 0.15, subs: true, output: 'dub', subSize: 100, userStopped: false,
    dubLang: null };

  // ---- text ----
  // After the extension is reloaded or updated, the copy of this script already in an open tab is orphaned:
  // its chrome.* calls throw. tick() notices that and shuts this copy down (die); until then, fail quietly.
  const message = (key) => {
    try {
      return chrome.i18n.getMessage(key);
    } catch {
      return '';
    }
  };
  const T = (key, ...args) => (message(key) || key).replace(/\{(\d)\}/g, (_, i) => args[i] ?? '');
  let serverTarget = null; // the server's default dub language (code), remembered between visits
  const langName = (code) => {
    try {
      return new Intl.DisplayNames([chrome.i18n.getUILanguage()], { type: 'language' }).of(code);
    } catch {
      return code.toUpperCase();
    }
  };
  // A message that names the dub language, or its plain variant while the language is not known
  const tl = (key) => {
    const lang = dubTarget();
    return lang ? T(key, langName(lang)) : T(key + 'Plain');
  };
  const problemText = (code, arg, fallback) =>
    (code && message('problem_' + code) ? T('problem_' + code, arg) : fallback);

  // ---- state ----
  let vid = null;
  let job = null;
  let units = [];
  const unitById = new Map();
  let since = 0;
  let horizon = -1;
  let horizonFocus = 0;
  let serverDown = false;
  let serverLoading = false;     // server up, models loading
  let serverProblem = null;      // server answers but reports an error
  let startingAt = 0;            // when this tab started the server
  let wantStart = false;         // the user turned the dub on with a click: start the server if it is off
  let retryNext = true;
  const clips = new Map(); // id -> {url, audio, ready}
  let loadingClips = 0;
  let playing = null;      // {u, audio}
  const played = new Set();
  let autoPaused = null;   // 'buffer' | 'overrun' | null
  let userRate = 1;
  let ourRate = null;
  let lastT = 0;
  let polling = false;
  let dead = false;
  let ticker = 0;
  let badgeOkSince = 0;
  let bgMode = false;            // clips carry the background too: between them the original is fully up
  // for this video: null = not asked, false = no, 'dub' = dubbed voice, 'subs' = subtitles only
  let consent = null;
  const decisions = new Map();   // videoId -> false | 'dub' | 'subs' (remembered while this tab is open)
  let askShownAt = 0;

  // ---- lowering the original (Web Audio) ----
  let actx = null;
  let gain = null;
  const hooked = new WeakSet();

  // ---- helpers ----
  // Diagnostics: visible at DevTools' "Verbose" level, hidden normally.
  // Also sent to the page as a 'strdub-debug' event (so a page script can follow it).
  const dbg = (...a) => {
    console.debug('[StrDub]', ...a);
    window.dispatchEvent(new CustomEvent('strdub-debug', { detail: a.join(' ') }));
  };
  let lastGainTarget = null;
  let lastClipEndAt = 0; // when the last clip ended (performance.now): the original stays down over a short gap
  const $ = (s) => document.querySelector(s);
  const isShorts = () => location.pathname.startsWith('/shorts/');
  // Shorts preloads several videos; the one on screen is marked "is-active".
  const getPlayer = () =>
    isShorts() ? $('ytd-reel-video-renderer[is-active] #shorts-player') || $('#shorts-player') : $('#movie_player');
  const getVideo = () => getPlayer()?.querySelector('video.html5-main-video') || null;
  const isAd = () => !!getPlayer()?.classList.contains('ad-showing');
  const starting = () => startingAt > 0 && Date.now() - startingAt < 120000;
  // A sentence not usable yet in this video: waiting for its translation (subtitles) or its clip (voice)
  const notReady = (u) => u.status === 'pending' || (consent === 'dub' && u.status === 'text');

  function getVideoId() {
    const p = location.pathname;
    if (p === '/watch') return new URLSearchParams(location.search).get('v');
    const m = p.match(/^\/(?:shorts|live)\/([\w-]{11})/);
    return m ? m[1] : null;
  }

  function send(msg) {
    if (dead) return Promise.resolve({ error: 'dead' });
    try {
      return chrome.runtime.sendMessage(msg).catch((e) => ({ error: String(e) }));
    } catch (e) {
      // The extension was reloaded: this script is no longer valid.
      die();
      return Promise.resolve({ error: 'dead' });
    }
  }

  const alive = () => {
    try {
      return !!chrome.runtime?.id;
    } catch {
      return false;
    }
  };

  // This copy is orphaned (see message): give the video back as it was and remove its UI from the player.
  // A reloaded page gets the new copy.
  function die() {
    if (dead) return;
    dead = true;
    clearInterval(ticker);
    teardown();
    for (const e of [badge, subs, waitEl, ask, ctl]) e?.remove();
  }

  // The language this video is dubbed into: the popup's pick, else what the server works in, else its default
  function dubTarget() {
    return settings.dubLang || job?.target || serverTarget;
  }

  function setServerTarget(code) {
    if (!code || code === serverTarget) return;
    serverTarget = code;
    if (alive()) chrome.storage.local.set({ serverTarget: code });
  }

  // ---- settings ----
  chrome.storage.local.get({ ...settings, serverTarget: null }).then((s) => {
    serverTarget = serverTarget || s.serverTarget;
    delete s.serverTarget;
    Object.assign(settings, s);
  });
  chrome.storage.onChanged.addListener((ch) => {
    if (ch.serverTarget?.newValue) serverTarget = ch.serverTarget.newValue;
    for (const k of Object.keys(ch)) if (k in settings) settings[k] = ch[k].newValue;
    // Another dub language: start this video's dub over in it (the video waits, as on a seek to an unready part)
    if ('dubLang' in ch && consent && vid) {
      resetVideoState();
      setTimeout(poll, 0);
    }
    if (!settings.enabled) teardown();
    else retryNext = true;
    if (settings.mode === 'auto' && consent === null && vid) setConsent(settings.output);
    // Voice / subtitles changed in the popup: apply it to the open video right away
    if ('output' in ch && consent && consent !== settings.output) setConsent(settings.output);
  });

  // ---- UI ----
  let badge = null;
  let badgeTag = null;
  let badgeText = null;
  let subs = null;
  let waitEl = null;
  let waitText = null;
  let subPxNow = 0;

  function el(tag, cls, text) {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (text) e.textContent = text;
    return e;
  }

  function ensureUi() {
    const p = getPlayer();
    if (!p) return;
    if (!badge || !p.contains(badge)) {
      badge = el('div', 'strdub-badge hidden');
      badge.setAttribute('role', 'status');
      badgeTag = el('span', 'strdub-tag');
      badgeText = el('span');
      badge.append(el('span', 'strdub-dot'), badgeTag, badgeText);
      p.appendChild(badge);
    }
    if (!subs || !p.contains(subs)) {
      subs = el('div', 'strdub-subs');
      p.appendChild(subs);
    }
    if (!waitEl || !p.contains(waitEl)) {
      waitEl = el('div', 'strdub-wait hidden');
      waitEl.setAttribute('role', 'status');
      waitText = el('span');
      waitEl.append(el('span', 'strdub-spin'), waitText);
      p.appendChild(waitEl);
    }
  }

  function setWait(show) {
    ensureUi();
    if (!waitEl) return;
    waitEl.classList.toggle('hidden', !show);
    if (!show) return;
    const text = serverDown ? T('waitServerStarting')
      : serverLoading ? T('waitModelsLoading')
      : consent === 'subs' ? tl('waitSubs')
      : tl('waitDub');
    if (waitText.textContent !== text) waitText.textContent = text;
  }

  // ---- the "dub this video?" card and the in-player button ----
  let ask = null;
  let askTitle = null;
  let pill = null;
  let ctl = null;   // the in-player button group: [voice/subtitles switch] [on/off]
  let swap = null;

  function swallow(el) {
    // Clicks must not reach the YouTube player and pause the video
    for (const ev of ['click', 'mousedown', 'mouseup', 'pointerdown', 'pointerup', 'dblclick']) {
      el.addEventListener(ev, (e) => e.stopPropagation());
    }
  }

  function ensureAskUi() {
    const p = getPlayer();
    if (!p) return;
    if (!ask || !p.contains(ask)) {
      ask = el('section', 'strdub-ask hidden');
      ask.setAttribute('aria-label', 'StrDub');
      const head = el('div', 'strdub-ask-head');
      askTitle = el('span', '');
      head.append(el('span', 'strdub-dot'), askTitle);
      const yes = el('button', 'strdub-yes', T('askYes'));
      const sub = el('button', 'strdub-no', T('askSubs'));
      const no = el('button', 'strdub-no', T('askNo'));
      const btns = el('div', 'strdub-ask-btns');
      btns.append(yes, sub, no);
      ask.append(head, el('p', 'strdub-ask-text', T('askText')), btns);
      swallow(ask);
      yes.addEventListener('click', (e) => { e.currentTarget.blur(); setConsent('dub', true); });
      sub.addEventListener('click', (e) => { e.currentTarget.blur(); setConsent('subs', true); });
      no.addEventListener('click', (e) => { e.currentTarget.blur(); setConsent(false); });
      p.appendChild(ask);
    }
    if (!ctl || !p.contains(ctl)) {
      ctl = el('div', 'strdub-ctl hidden');
      pill = el('button', 'strdub-pill');
      pill.append(el('span', 'strdub-dot'), el('span', 'strdub-pill-label'));
      pill.addEventListener('click', (e) => { e.currentTarget.blur(); setConsent(consent ? false : settings.output, true); });
      // While on: switch this video between the dubbed voice and subtitles only
      swap = el('button', 'strdub-swap');
      swap.hidden = true;
      swap.addEventListener('click', (e) => { e.currentTarget.blur(); setConsent(consent === 'dub' ? 'subs' : 'dub', true); });
      ctl.append(swap, pill);
      swallow(ctl);
      p.appendChild(ctl);
    }
  }

  function updateAskUi() {
    ensureAskUi();
    if (!ask || !pill) return;
    const asking = settings.enabled && vid && consent === null && !isAd() && Date.now() - askShownAt < 15000;
    ask.classList.toggle('hidden', !asking);
    ctl.classList.toggle('hidden', !settings.enabled || !vid || asking);
    const title = tl('askTitle');
    if (askTitle.textContent !== title) askTitle.textContent = title;
    swap.hidden = !consent;
    const swapLabel = consent === 'subs' ? T('swapToDub') : T('swapToSubs');
    if (swap.textContent !== swapLabel) swap.textContent = swapLabel;
    const swapTitle = consent === 'subs' ? tl('swapToDubTitle') : tl('swapToSubsTitle');
    if (swap.title !== swapTitle) swap.title = swapTitle;
    const label = consent === 'dub' ? T('pillDubOff') : consent === 'subs' ? T('pillSubsOff')
      : settings.output === 'subs' ? tl('pillSubs') : tl('pillDub');
    const lbl = pill.querySelector('.strdub-pill-label');
    if (lbl.textContent !== label) lbl.textContent = label;
    pill.classList.toggle('on', !!consent);
    pill.setAttribute('aria-pressed', String(!!consent));
  }

  // kind: false | 'dub' | 'subs'; clicked: the user clicked (start the server if it is off)
  function setConsent(kind, clicked = false) {
    if (!vid) return;
    decisions.set(vid, kind);
    consent = kind;
    if (kind) {
      retryNext = true;
      badgeOkSince = 0;
      if (clicked) wantStart = true;
      if (kind === 'subs') {
        // switched from voice to subtitles: the dub stops, the original comes fully up
        stopClip();
        const v = getVideo();
        if (v && autoPaused === 'overrun') autoResume(v);
        updateGain();
      }
      // Forget what was played, so turning off and on again can rejoin the running sentence
      // (past sentences are marked again in dueUnit), and ask right away.
      played.clear();
      setTimeout(poll, 0);
    } else {
      teardown();
    }
    updateAskUi();
  }

  function startServer() {
    startingAt = Date.now();
    if (settings.userStopped && alive()) chrome.storage.local.set({ userStopped: false });
    dbg('starting the server');
    send({ type: 'start' }).then((r) => {
      if (!r?.ok) {
        dbg('could not start the server', r?.error);
        startingAt = 0;
      }
    });
  }

  function setBadge(text, kind = 'ok') {
    ensureUi();
    if (!badge) return;
    if (kind === 'ok') {
      if (!badgeOkSince) badgeOkSince = Date.now();
    } else badgeOkSince = 0;
    const hide = kind === 'ok' && Date.now() - badgeOkSince > 2500;
    const cls = `strdub-badge ${kind}${hide ? ' hidden' : ''}`;
    if (badge.className !== cls) badge.className = cls;
    const tag = (dubTarget() || '').toUpperCase();
    if (badgeTag.textContent !== tag) badgeTag.textContent = tag;
    if (badgeText.textContent !== text) badgeText.textContent = text;
  }

  function hideUi() {
    if (badge) badge.className = 'strdub-badge hidden';
    if (subs) subs.textContent = '';
    if (waitEl) waitEl.classList.add('hidden');
    if (!settings.enabled) {
      ask?.classList.add('hidden');
      ctl?.classList.add('hidden');
    }
  }

  function statusText() {
    if (serverDown) {
      if (starting()) return [T('statusStarting'), 'wait'];
      return settings.userStopped ? [T('statusStopped'), 'error'] : [T('statusSleeping'), 'wait'];
    }
    if (serverLoading) return [T('statusLoading'), 'wait'];
    if (serverProblem) return [T('statusProblem', serverProblem), 'error'];
    if (!job) return [T('statusConnecting'), 'wait'];
    if (job.state === 'error') {
      const msg = job.errorCode && message('job_' + job.errorCode) ? T('job_' + job.errorCode)
        : job.error || T('unknownError');
      return [T('statusError', msg), 'error'];
    }
    if (job.state === 'queued' || job.state === 'downloading') return [T('statusDownloading'), 'wait'];
    if (job.state === 'analyzing') return [T('statusAnalyzing'), 'wait'];
    if (autoPaused === 'buffer') {
      const [d, n] = job.progress.units;
      const what = consent === 'subs' ? 'prepSubs' : 'prepDub';
      return [n ? T(what + 'Count', d, n) : T(what), 'wait'];
    }
    return [consent === 'subs' ? tl('statusSubsOn') : tl('statusDubOn'), 'ok'];
  }

  // ---- video control ----
  function autoPause(v, reason) {
    if (autoPaused !== reason) dbg('video held:', reason, 't=' + v.currentTime.toFixed(2));
    autoPaused = reason;
    if (!v.paused) v.pause();
  }

  function autoResume(v) {
    autoPaused = null;
    if (v.paused) v.play().catch(() => {});
  }

  function setVideoRate(v, r) {
    ourRate = r;
    if (Math.abs(v.playbackRate - r) > 0.001) v.playbackRate = r;
  }

  function restoreRate(v) {
    if (ourRate !== null && v) {
      ourRate = null;
      if (Math.abs(v.playbackRate - userRate) > 0.001) v.playbackRate = userRate;
    }
  }

  // To lower the original, the video is routed through a GainNode. YouTube's own volume is left
  // alone. If the AudioContext is not running, the video is not routed; it would go silent otherwise.
  function applyDuck(v) {
    if (!actx) {
      try {
        actx = new AudioContext();
        gain = actx.createGain();
        gain.connect(actx.destination);
      } catch (e) {
        return;
      }
    }
    if (actx.state !== 'running') {
      actx.resume().catch(() => {});
      return;
    }
    if (!hooked.has(v)) {
      // Only for MSE (blob:) sources: with a cross-origin source Web Audio produces silence.
      if (!v.src.startsWith('blob:')) return;
      try {
        actx.createMediaElementSource(v).connect(gain);
        hooked.add(v);
      } catch (e) {
        return;
      }
    }
    updateGain();
  }

  // The original's level. If clips carry the background (music, ambience), the original is lowered
  // only while a clip plays and is fully up between sentences; the transitions are fast enough to
  // overlap the clip's own fade-in / fade-out.
  function targetGain() {
    if (!settings.enabled || isAd() || consent !== 'dub') return 1;
    if (!bgMode) return job ? settings.duck : 1;
    const v = getVideo();
    const t = v ? v.currentTime : 0;
    const nx = upcomingUnit(t);
    const untilNext = nx ? (nx.start - t) / (v?.playbackRate || 1) : Infinity; // real seconds
    if (playing) {
      const a = playing.audio;
      const left = (playing.u.dur - a.currentTime) / (a.playbackRate || 1);
      if (left > RELEASE_AT) return settings.duck;
      // The clip is ending: if the next sentence follows right after, do not bring the original up in between.
      return untilNext < left + BRIDGE_GAP ? settings.duck : 1;
    }
    if (untilNext < PRE_DUCK) return settings.duck;
    // A clip just ended and the next sentence is coming right away: stay down over the short gap too.
    const sinceEnd = (performance.now() - lastClipEndAt) / 1000;
    return untilNext < BRIDGE_GAP && sinceEnd < BRIDGE_GAP + 0.2 ? settings.duck : 1;
  }

  // The first sentence still to play that has not started (only ready ones lower the original).
  function upcomingUnit(t) {
    for (const u of units) {
      if (u.start < t - 0.02 || played.has(u.id)) continue;
      return u.status === 'ready' ? u : null;
    }
    return null;
  }

  function updateGain() {
    setGain(targetGain(), bgMode ? 0.025 : 0.08);
  }

  function setGain(target, tau = 0.08) {
    if (gain && target !== lastGainTarget) {
      dbg('original ->', target.toFixed(2), playing ? `(clip ${playing.u.id})` : '(no clip)');
      lastGainTarget = target;
    }
    if (gain && actx && Math.abs(gain.gain.value - target) > 0.001) {
      gain.gain.cancelScheduledValues(actx.currentTime);
      gain.gain.setTargetAtTime(target, actx.currentTime, tau);
    }
  }

  const resumeCtx = () => actx && actx.state === 'suspended' && actx.resume().catch(() => {});
  document.addEventListener('click', resumeCtx, true);
  document.addEventListener('keydown', resumeCtx, true);

  // ---- clips ----
  function stopClip() {
    if (playing) {
      playing.audio.pause();
      playing = null;
    }
    restoreRate(getVideo());
  }

  function finishClip() {
    playing = null;
    lastClipEndAt = performance.now();
    const v = getVideo();
    restoreRate(v);
    if (autoPaused === 'overrun' && v) autoResume(v);
  }

  function nextStartAfter(u) {
    const i = units.indexOf(u);
    const n = i >= 0 ? units[i + 1] : null;
    return n ? n.start : u.start + u.slot;
  }

  function startClip(u, t, v) {
    const c = clips.get(u.id);
    if (!c || !c.ready) return;
    const a = c.audio;
    const offset = Math.max(0, t - u.start);
    played.add(u.id);
    const speech = u.speech || u.dur; // in a clip with background, only the background remains after the speech
    if (offset >= speech - 0.2) return;
    a.currentTime = offset;
    a.playbackRate = userRate;
    a.preservesPitch = true;
    a.onended = () => {
      if (playing && playing.audio === a) finishClip();
    };
    // Joining a sentence midway: the clip does not start abruptly, it fades in briefly.
    playing = { u, audio: a, fadeAt: offset > 0.15 ? performance.now() : 0 };
    a.volume = clipVolume(v);
    dbg('clip', u.id, `t=${t.toFixed(2)} start=${u.start.toFixed(2)} offset=${offset.toFixed(2)}`,
        `speech=${speech.toFixed(2)} clip=${u.dur.toFixed(2)} background=${!!u.bg} speaker=${u.spk}`);
    a.play().catch((e) => {
      dbg('could not play clip', u.id, String(e));
      finishClip();
    });
    updateGain();
    // If the dub will run into the next sentence, slow the video down slightly.
    const clipLeft = speech - offset;
    const slotLeft = nextStartAfter(u) - t;
    if (clipLeft > slotLeft + 0.05 && slotLeft > 0.2) {
      setVideoRate(v, userRate * Math.max(MIN_VIDEO_RATE, slotLeft / clipLeft));
    }
  }

  function clipVolume(v) {
    const base = v.muted ? 0 : v.volume;
    if (!playing?.fadeAt) return base;
    const k = (performance.now() - playing.fadeAt) / JOIN_FADE_MS;
    if (k >= 1) playing.fadeAt = 0;
    return base * Math.min(1, Math.max(0, k));
  }

  async function loadClip(u) {
    const entry = { url: null, audio: null, ready: false };
    clips.set(u.id, entry);
    loadingClips++;
    try {
      const lang = job?.target ? `?target=${job.target}` : '';
      const r = await send({ type: 'clip', path: `/jobs/${vid}/clips/${u.id}${lang}` });
      if (r.error) dbg('could not load clip', u.id, r.error);
      if (r.error || clips.get(u.id) !== entry) {
        if (clips.get(u.id) === entry) clips.delete(u.id);
        return;
      }
      const bin = atob(r.b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      entry.url = URL.createObjectURL(new Blob([bytes], { type: r.type || 'audio/ogg' }));
      entry.audio = new Audio(entry.url);
      entry.audio.preload = 'auto';
      entry.audio.addEventListener('canplaythrough', () => (entry.ready = true), { once: true });
      entry.audio.load();
    } finally {
      loadingClips--;
    }
  }

  function freeClip(id) {
    const c = clips.get(id);
    if (!c) return;
    if (playing && playing.audio === c.audio) return;
    if (c.audio) c.audio.src = '';
    if (c.url) URL.revokeObjectURL(c.url);
    clips.delete(id);
  }

  function prefetch(t) {
    for (const u of units) {
      if (u.start + u.slot < t - 1) continue;
      if (u.start > t + PREFETCH_AHEAD) break;
      if (loadingClips >= 3) break;
      if (u.status === 'ready' && !clips.has(u.id)) loadClip(u);
    }
    for (const id of [...clips.keys()]) {
      const u = unitById.get(id);
      if (!u || u.start < t - KEEP_BEHIND || u.start > t + PREFETCH_AHEAD * 3) freeClip(id);
    }
  }

  // ---- ready? ----
  function nextNeeded(t) {
    for (const u of units) {
      if (played.has(u.id)) continue;
      // A started sentence is not waited for, unless it lasts long and is not prepared yet (joined midway).
      if (u.start < t - SKIP_PARTIAL && !(notReady(u) && u.end - t > JOIN_WAIT_LEFT)) continue;
      return u;
    }
    return null;
  }

  function isReady(t, ahead = 0) {
    if (serverDown) return !starting(); // without a server, do not hold the video (unless we are starting it)
    if (serverProblem) return true;
    if (!job) return false;
    if (job.state === 'error') return true; // on an error, do not hold the video
    if (job.state !== 'done') {
      if (t < horizonFocus - 0.3) return false; // seeked back: waiting for a fresh answer
      const need = Math.min(t + 0.1 + ahead, Math.max(0, (job.duration || 1e9) - 0.5));
      if (horizon <= need) return false;
    }
    const u = nextNeeded(t);
    if (u && notReady(u)) return false;
    if (consent === 'dub' && u && u.status === 'ready' && u.start - t < 0.4) {
      const c = clips.get(u.id);
      if (!c || !c.ready) return false;
    }
    return true;
  }

  function dueUnit(t) {
    for (const u of units) {
      if (u.start > t + 0.02) break;
      if (played.has(u.id)) continue;
      const into = t - u.start;
      if (into < SKIP_PARTIAL) {
        if (u.status === 'ready') return u;
        played.add(u.id);
        continue;
      }
      // Mid-sentence (the dub was just turned on, or the video was seeked). Join midway if the clip is
      // ready, enough dub is left and the next sentence has not started; otherwise skip this sentence.
      const left = (u.speech || u.dur) - into;
      if (u.status !== 'ready' || left < JOIN_MIN_LEFT || nextStartAfter(u) <= t + 0.3) {
        played.add(u.id);
        continue;
      }
      const c = clips.get(u.id);
      if (c?.ready) return u;
      if (!c && loadingClips < 3) loadClip(u);
      // the clip is loading: checked again on the next tick
    }
    return null;
  }

  // ---- polling the server ----
  async function poll() {
    if (polling || dead || !settings.enabled || !vid || !consent || isAd()) return;
    const v = getVideo();
    if (!v) return;
    polling = true;
    const askedFor = vid;
    const t = v.currentTime;
    // The video plays or waits for its dub: the server counts it as "in use" (a paused tab does not count).
    const playing = !v.paused || autoPaused !== null;
    try {
      const lang = settings.dubLang;
      const q = `/jobs/${askedFor}?t=${t.toFixed(2)}&since=${since}&mode=${consent}&play=${playing ? 1 : 0}`
        + (retryNext ? '&retry=1' : '') + (lang ? `&target=${lang}` : '');
      const r = await send({ type: 'api', path: q });
      if (askedFor !== vid || lang !== settings.dubLang) return; // the video or the language changed meanwhile
      if (r.error) {
        serverDown = !!r.down;
        serverLoading = r.status === 503;
        serverProblem = serverDown || serverLoading || r.error === 'dead' ? null : problemText(r.code, r.arg, r.error);
        // Start a stopped / sleeping server: if the dub button was clicked, or (unless Stop was pressed)
        // a dubbed video is playing. A paused, forgotten tab does not wake the server.
        if (serverDown && !starting() && (wantStart || (playing && !settings.userStopped))) startServer();
        wantStart = false;
        return;
      }
      serverDown = serverLoading = false;
      serverProblem = null;
      startingAt = 0;
      wantStart = false;
      retryNext = false;
      const d = r.data;
      if (d.background) bgMode = true;
      let added = false;
      for (const nu of d.units) if (nu.bg) bgMode = true;
      for (const nu of d.units) {
        const old = unitById.get(nu.id);
        if (old) {
          Object.assign(old, nu);
        } else {
          unitById.set(nu.id, nu);
          units.push(nu);
          added = true;
        }
      }
      if (added) units.sort((a, b) => a.start - b.start);
      since = d.version;
      horizon = d.horizon;
      horizonFocus = d.focus;
      delete d.units;
      job = d;
      if (consent === 'dub') prefetch(v.currentTime);
    } finally {
      polling = false;
    }
  }

  // ---- main loop ----
  function resetVideoState() {
    stopClip();
    for (const id of [...clips.keys()]) freeClip(id);
    units = [];
    unitById.clear();
    played.clear();
    bgMode = false;
    since = 0;
    job = null;
    horizon = -1;
    horizonFocus = 0;
    retryNext = true;
    badgeOkSince = 0;
  }

  function teardown() {
    const v = getVideo();
    stopClip();
    if (v) {
      restoreRate(v);
      if (autoPaused) autoResume(v);
    }
    setGain(1);
    autoPaused = null;
    hideUi();
  }

  function onVideoEvent(e) {
    const v = e.target;
    if (!settings.enabled || !vid) return;
    switch (e.type) {
      case 'pause':
        if (!autoPaused && playing) playing.audio.pause();
        break;
      case 'play':
      case 'playing':
        if (playing && playing.audio.paused && autoPaused !== 'overrun') playing.audio.play().catch(() => {});
        break;
      case 'waiting':
        if (playing) playing.audio.pause();
        break;
      case 'seeking':
        if (Math.abs(v.currentTime - lastT) > 0.5) {
          stopClip();
          played.clear();
          if (autoPaused === 'overrun') autoPaused = null;
          setTimeout(poll, 0);
        }
        break;
      case 'ratechange':
        if (ourRate === null || Math.abs(v.playbackRate - ourRate) > 0.001) {
          userRate = v.playbackRate;
          ourRate = null;
          if (playing) playing.audio.playbackRate = userRate;
        }
        break;
    }
  }

  const hookedEvents = new WeakSet();
  function hookVideo(v) {
    if (hookedEvents.has(v)) return;
    hookedEvents.add(v);
    for (const ev of ['pause', 'play', 'playing', 'waiting', 'seeking', 'ratechange']) v.addEventListener(ev, onVideoEvent);
    userRate = v.playbackRate;
  }

  function tick() {
    if (dead) return;
    if (!alive()) return die();
    const id = getVideoId();
    if (id !== vid) {
      teardown();
      resetVideoState();
      vid = id;
      consent = decisions.has(vid) ? decisions.get(vid) : settings.mode === 'auto' ? settings.output : null;
      askShownAt = Date.now();
    }
    const v = getVideo();
    if (!settings.enabled || !vid || !v) return;
    updateAskUi();
    if (!consent) return;
    hookVideo(v);
    applyDuck(v);

    if (isAd()) {
      stopClip();
      if (autoPaused) autoPaused = null;
      hideUi();
      return;
    }

    const t = v.currentTime;
    lastT = t;

    // 1) The playing clip
    if (playing) {
      const a = playing.audio;
      const pu = playing.u;
      a.volume = clipVolume(v);
      const nextDue = t >= nextStartAfter(pu) - 0.05;
      if (a.ended || a.error) {
        finishClip();
      } else if (nextDue && a.currentTime >= (pu.speech || pu.dur) - 0.05) {
        // The dubbed speech is over and only background is left in the clip: make room for the next sentence.
        dbg('clip', pu.id, 'background tail cut, next sentence starts');
        a.pause();
        finishClip();
        updateGain();
      } else {
        // The video reached the next sentence but the dub is still speaking: the video waits.
        if (nextDue && !v.paused) autoPause(v, 'overrun');
        updateSubs(t);
        setWait(false);
        const [txt, kind] = statusText();
        setBadge(txt, kind);
        return;
      }
    }
    if (autoPaused === 'overrun') autoResume(v);

    // 2) Is the timeline ready at this point? If not, the video waits.
    if (!isReady(t)) {
      if (!v.paused) autoPause(v, 'buffer');
    } else if (autoPaused === 'buffer' && isReady(t, RESUME_AHEAD)) {
      autoResume(v);
    }

    // 3) Start the clip that is due
    if (consent === 'dub' && !autoPaused && !v.paused && !playing) {
      const u = dueUnit(t);
      if (u) startClip(u, t, v);
    }

    updateSubs(t);
    setWait(autoPaused === 'buffer' && (!serverDown || starting()));
    const [txt, kind] = statusText();
    setBadge(txt, kind);
  }

  function updateSubs(t) {
    ensureUi();
    if (!subs) return;
    // Size follows the player (larger in full screen; the width decides on vertical Shorts), times the user's setting.
    const pl = getPlayer();
    const base = Math.min((pl?.clientHeight || 480) * 0.034, (pl?.clientWidth || 854) * 0.05);
    const px = Math.round(Math.min(44, Math.max(15, base)) * (settings.subSize || 100) / 100);
    if (px !== subPxNow) {
      subPxNow = px;
      subs.style.fontSize = `${px}px`;
    }
    let text = '';
    if (consent === 'subs') {
      // Subtitles only: a sentence shows while it is spoken (at least 1.2 s for short ones).
      for (let i = units.length - 1; i >= 0; i--) {
        const x = units[i];
        if (x.start > t + 0.05) continue;
        const next = units[i + 1];
        const until = Math.min(next ? next.start : Infinity, Math.max(x.end + 0.4, x.start + 1.2));
        if (t < until && x.tr) text = x.tr;
        break;
      }
    } else if (settings.subs) {
      const u = playing ? playing.u : units.find((x) => x.start <= t && t < x.start + Math.max(x.dur, x.end - x.start));
      if (u && u.tr) text = u.tr;
    }
    if (subs.textContent !== text) subs.textContent = text;
  }

  // The popup asks for the state of this tab's video
  chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
    if (msg?.type !== 'status') return;
    const v = getVideo();
    let ahead = null;
    if (job && v && horizon >= 0) ahead = horizon >= job.duration - 0.05 ? -1 : Math.max(0, horizon - v.currentTime);
    reply({
      vid,
      consent,
      title: job?.title || document.title.replace(/^\(\d+\)\s*/, '').replace(/ - YouTube$/, ''),
      lang: job?.lang || null,
      target: dubTarget(),
      state: job?.state || null,
      units: job?.progress?.units || null,
      ahead,
    });
  });

  // The dub language for the ask card, before any video is dubbed (fails quietly if the server is off)
  send({ type: 'api', path: '/health' }).then((r) => setServerTarget(r?.data?.target));
  ticker = setInterval(tick, TICK_MS);
  (function loop() {
    poll().finally(() => setTimeout(loop, POLL_MS));
  })();
})();
