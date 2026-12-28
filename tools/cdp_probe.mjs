// Check that a Chromium-based browser launched with remote debugging can
// actually run a page renderer. A live browser-level CDP endpoint is not
// enough: some environments start the main process while every renderer
// crashes, leaving blank tabs and a page target whose CDP commands hang.
// Usage: node cdp_probe.mjs <debug-port> [timeout-ms]

const port = Number(process.argv[2] || 0);
const timeoutMs = Number(process.argv[3] || 8000);
if (!port) {
  console.error('usage: node cdp_probe.mjs <debug-port> [timeout-ms]');
  process.exit(2);
}

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

async function getPageTargets() {
  const res = await fetch(`http://127.0.0.1:${port}/json/list`, {
    signal: AbortSignal.timeout(2000),
  });
  if (!res.ok) throw new Error(`CDP list HTTP ${res.status}`);
  const targets = await res.json();
  return targets.filter((t) => t.type === 'page' && t.webSocketDebuggerUrl);
}

function evaluateOnce(wsUrl, expression, limitMs) {
  return new Promise((resolve, reject) => {
    let finished = false;
    let timer = null;
    let ws = null;
    const finish = (fn, value) => {
      if (finished) return;
      finished = true;
      if (timer) clearTimeout(timer);
      try { ws?.close(); } catch { /* ignore */ }
      fn(value);
    };
    timer = setTimeout(
      () => finish(reject, new Error('renderer evaluate timeout')),
      limitMs,
    );
    try {
      ws = new WebSocket(wsUrl);
    } catch (e) {
      finish(reject, new Error(String(e)));
      return;
    }
    ws.onopen = () => {
      try {
        ws.send(JSON.stringify({
          id: 1,
          method: 'Runtime.evaluate',
          params: {
            expression: '({readyState: document.readyState, title: document.title, href: location.href})',
            returnByValue: true,
          },
        }));
      } catch (e) {
        finish(reject, new Error(String(e)));
      }
    };
    ws.onmessage = (ev) => {
      let msg;
      try { msg = JSON.parse(ev.data); } catch { return; }
      if (msg.id !== 1) return;
      if (msg.error) {
        finish(reject, new Error(msg.error.message || 'CDP error'));
        return;
      }
      if (msg.result?.exceptionDetails) {
        finish(reject, new Error(msg.result.exceptionDetails.text || 'JS exception'));
        return;
      }
      finish(resolve, msg.result?.result?.value ?? null);
    };
    ws.onerror = () => finish(reject, new Error('page WebSocket error'));
    ws.onclose = () => finish(reject, new Error('page WebSocket closed'));
  });
}

const deadline = Date.now() + timeoutMs;
let lastError = new Error('no page target found');
while (Date.now() < deadline) {
  try {
    const targets = await getPageTargets();
    if (!targets.length) lastError = new Error('no page target found');
    for (const target of targets) {
      const remaining = deadline - Date.now();
      if (remaining <= 100) break;
      try {
        const value = await evaluateOnce(
          target.webSocketDebuggerUrl,
          '({readyState: document.readyState, title: document.title, href: location.href})',
          Math.min(2500, Math.max(500, remaining)),
        );
        console.log(JSON.stringify({ ok: true, port, url: target.url || '', value }));
        process.exit(0);
      } catch (e) {
        lastError = e;
      }
    }
  } catch (e) {
    lastError = e;
  }
  await sleep(300);
}

console.error(JSON.stringify({
  ok: false,
  port,
  error: String(lastError?.message || lastError),
}));
process.exit(1);
