// All traffic with the local server goes through here: requests from the extension's origin are not
// held back by the page's local-network access limits.
const PORT = 7788; // the server's port: change it together with "port" in backend/config.toml and manifest.json
const BASE = `http://127.0.0.1:${PORT}`;
const LAUNCHER = 'com.strdub.launcher'; // backend/native_host.py (registered by native_host_install.py)

function toBase64(buf) {
  const bytes = new Uint8Array(buf);
  let s = '';
  for (let i = 0; i < bytes.length; i += 0x8000) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  }
  return btoa(s);
}

// The cache rules (age and size caps) apply while the server sleeps too: hourly while the browser
// is open, and when the browser starts.
function pruneCache() {
  chrome.runtime.sendNativeMessage(LAUNCHER, { cmd: 'cache-prune' }).catch(() => {});
}
function schedulePrune() {
  chrome.alarms.create('strdub-prune', { delayInMinutes: 1, periodInMinutes: 60 });
}
chrome.runtime.onInstalled.addListener(schedulePrune);
chrome.runtime.onStartup.addListener(schedulePrune);
chrome.alarms.onAlarm.addListener((a) => a.name === 'strdub-prune' && pruneCache());

// An error answer from the server: FastAPI's {detail}, where detail is a text or a problem
// {problem, problem_code, problem_arg} the UI can show in its own language.
async function errorOf(r) {
  const txt = await r.text();
  let detail = txt;
  try {
    detail = JSON.parse(txt).detail ?? txt;
  } catch {}
  if (detail && typeof detail === 'object') {
    return { error: String(detail.problem || txt), code: detail.problem_code, arg: detail.problem_arg, status: r.status };
  }
  return { error: String(detail), status: r.status };
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg.type === 'api') {
    fetch(BASE + msg.path, { cache: 'no-store' })
      .then(async (r) => sendResponse(r.ok ? { data: await r.json() } : await errorOf(r)))
      .catch((e) => sendResponse({ error: String(e), down: true }));
    return true;
  }
  if (msg.type === 'clip') {
    fetch(BASE + msg.path)
      .then(async (r) => {
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        return { buf: await r.arrayBuffer(), type: r.headers.get('content-type') };
      })
      .then(({ buf, type }) => sendResponse({ b64: toBase64(buf), type }))
      .catch((e) => sendResponse({ error: String(e) }));
    return true;
  }
  if (msg.type === 'start') {
    // The server is off: the registered launcher opens the tray app, then exits.
    chrome.runtime.sendNativeMessage(LAUNCHER, { cmd: 'start' })
      .then((r) => sendResponse(r || { ok: false, error: chrome.i18n.getMessage('launcherNoReply') }))
      .catch((e) => sendResponse({ ok: false, error: String(e?.message || e), noHost: true }));
    return true;
  }
  if (msg.type === 'cache') {
    // Cache size / clean-up: the launcher does it, so it works while the server is off.
    chrome.runtime.sendNativeMessage(LAUNCHER, { cmd: `cache-${msg.op}` })
      .then((r) => sendResponse(r || { ok: false }))
      .catch((e) => sendResponse({ ok: false, error: String(e?.message || e) }));
    return true;
  }
  if (msg.type === 'stop') {
    fetch(BASE + '/shutdown', { method: 'POST', headers: { 'X-StrDub': '1' } })
      .then((r) => sendResponse({ ok: r.ok }))
      .catch((e) => sendResponse({ ok: false, error: String(e) }));
    return true;
  }
  return false;
});
