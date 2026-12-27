// Bond credit monitor: static assets plus the event-request API.
// Deployed as the Pages advanced-mode worker for bond-credit-monitor.
// The request endpoint validates the form fields, then stores the
// request as a JSON object in the owner's R2 bucket (binding
// REQUESTS, prefix requests/). A scheduled check picks new objects
// up and reports them to the owner. The approve endpoint records an
// owner approval (prefix approvals/) for a stored request and starts the
// workflow that registers the approved event (register-approved.yml). The
// result comes back through /api/admin/registration, and the approval link
// shows it.
//
// Checker access. The checker is a GitHub Actions workflow (check-requests.yml)
// and no AI is involved. It never touches R2 directly. It uses the
// /api/admin/* endpoints below, which need the ADMIN_TOKEN secret as a bearer
// token and stay off (404) until that secret is set. When a request arrives and
// GH_DISPATCH_TOKEN is set, the worker starts that workflow once, so the check
// begins at once; at most FIRE_MAX_PER_HOUR starts per hour (default 10). A
// request that was not started for is still picked up by the next run, because
// the checker lists every pending request, and an hourly schedule backs it up.
//
// Approval. Each request gets a random approve_token that is kept in the stored
// record and never returned to the submitter. The owner's approval link carries
// it, because the submitter knows the request key. An approval is marked
// token_checked. Only marked ones are registered: an earlier worker recorded
// approvals from the key alone, so the submitter could have made them.

function json(obj, status) {
  return new Response(JSON.stringify(obj), {
    status: status || 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

// Characters that no real link or address holds: control characters and lone
// surrogates. They would break the checker's command line and its email.
const BAD_CHARS = /[\p{Cc}\p{Cs}]/u;

async function handleRequest(request, env, ctx) {
  if (request.method !== 'POST') return json({ ok: false, error: 'method' }, 405);
  let body;
  try {
    body = await request.json();
  } catch (e) {
    return json({ ok: false, error: 'bad_json' }, 400);
  }
  // Phones capitalise the first letter (Https://), so the scheme is lowered.
  const link = String(body.url || '').trim().replace(/^https?:/i, m => m.toLowerCase());
  const email = String(body.email || '').trim();
  const note = String(body.note || '').slice(0, 1000)
    .replace(/\p{Cs}/gu, '').replace(/\p{Cc}+/gu, ' ').trim();
  if (!/^https?:\/\/\S+$/.test(link) || link.length > 2000 || BAD_CHARS.test(link)) {
    return json({ ok: false, error: 'bad_url' }, 400);
  }
  if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email) || email.length > 200 || BAD_CHARS.test(email)) {
    return json({ ok: false, error: 'bad_email' }, 400);
  }
  const now = new Date();
  const stamp = now.toISOString().replace(/[:.]/g, '-');
  const rand = Math.random().toString(36).slice(2, 8);
  const key = 'requests/' + stamp + '-' + rand + '.json';
  const record = {
    received_at: now.toISOString(),
    article_url: link,
    requester_email: email,
    note: note,
    approve_token: crypto.randomUUID().replace(/-/g, '') + crypto.randomUUID().replace(/-/g, ''),
  };
  try {
    await env.REQUESTS.put(key, JSON.stringify(record, null, 2), {
      httpMetadata: { contentType: 'application/json' },
    });
  } catch (e) {
    return json({ ok: false, error: 'store_failed' }, 502);
  }
  if (ctx && ctx.waitUntil) ctx.waitUntil(fireChecker(env, key));
  return json({ ok: true, key });
}

const NAME_OK = /^[A-Za-z0-9._-]+$/;

// Start the checker workflow. No retry: a duplicate start is harmless (the
// workflow runs one at a time and claims each request), and a missed start is
// covered by the hourly schedule. Failure never fails the request.
async function fireChecker(env, key) {
  try {
    if (!env.GH_DISPATCH_TOKEN) return;
    const target = dispatchUrl(env, env.GH_WORKFLOW || 'check-requests.yml');
    if (!target) return;
    const max = Number(env.FIRE_MAX_PER_HOUR) || 10;
    const capKey = 'meta/fires-' + new Date().toISOString().slice(0, 13) + '.json';
    let used = 0;
    const cur = await env.REQUESTS.get(capKey);
    if (cur) used = Number(JSON.parse(await cur.text()).count) || 0;
    if (used >= max) return;
    await env.REQUESTS.put(capKey, JSON.stringify({ count: used + 1 }), {
      httpMetadata: { contentType: 'application/json' },
    });
    await dispatch(env, target);
  } catch (e) {
    // swallowed on purpose, see above
  }
}

// Start the registration of approved requests. Only the owner can approve, so
// there is no hourly cap. A missed start is covered by the hourly schedule.
async function fireRegistration(env) {
  try {
    const target = env.GH_DISPATCH_TOKEN && dispatchUrl(env, 'register-approved.yml');
    if (target) await dispatch(env, target);
  } catch (e) {
    // the approval is stored, the hourly run picks it up
  }
}

function dispatchUrl(env, workflow) {
  const repo = String(env.GH_REPO || 'lazybuttrying/bond-credit-monitor');
  const parts = repo.split('/');
  if (parts.length !== 2 || !NAME_OK.test(parts[0]) || !NAME_OK.test(parts[1])) return null;
  if (!/^[A-Za-z0-9._-]+\.ya?ml$/.test(String(workflow))) return null;
  return 'https://api.github.com/repos/' + repo + '/actions/workflows/' + workflow + '/dispatches';
}

function dispatch(env, target) {
  return fetch(target, {
    method: 'POST',
    headers: {
      'Authorization': 'Bearer ' + env.GH_DISPATCH_TOKEN,
      'Accept': 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
      'User-Agent': 'bond-credit-monitor-worker',
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({ ref: 'main' }),
  });
}

async function handleStatus(request, env) {
  if (request.method !== 'GET') return json({ ok: false, error: 'method' }, 405);
  const url = new URL(request.url);
  const key = url.searchParams.get('key') || '';
  if (!/^requests\/[A-Za-z0-9][A-Za-z0-9._-]*\.json$/.test(key)) {
    return json({ ok: false, error: 'bad_key' }, 400);
  }
  const base = key.slice('requests/'.length);
  const verdict = await env.REQUESTS.get('verdicts/' + base);
  if (!verdict) {
    // Optional: the checker may write progress/<base> while it runs
    // (register_event.py --progress-file). The page only trusts known steps.
    let progress = null;
    try {
      const p = await env.REQUESTS.get('progress/' + base);
      if (p) progress = JSON.parse(await p.text());
    } catch (e) {
      progress = null;
    }
    return json({ ok: true, status: 'pending', progress });
  }
  let v;
  try {
    v = JSON.parse(await verdict.text());
  } catch (e) {
    return json({ ok: false, error: 'bad_verdict' }, 500);
  }
  return json({
    ok: true,
    status: v.status,
    reason: v.reason || '',
    reason_ko: v.reason_ko || '',
    reason_en: v.reason_en || '',
  });
}

function page(title, body, status) {
  const doc = '<!DOCTYPE html><html lang="ko"><head><meta charset="utf-8">'
    + '<meta name="viewport" content="width=device-width, initial-scale=1">'
    + '<title>' + title + '</title></head>'
    + '<body style="font-family:system-ui,sans-serif;max-width:560px;margin:48px auto;padding:0 16px;line-height:1.7">'
    + '<h1>' + title + '</h1>' + body + '</body></html>';
  return new Response(doc, {
    status: status || 200,
    headers: { 'Content-Type': 'text/html; charset=utf-8' },
  });
}

function esc(s) {
  return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

// What became of an approved request, for the owner's approval link.
function registrationPage(reg) {
  if (!reg) {
    return page('승인된 요청',
      '<p>승인이 기록되어 있고 사건 등록을 기다리고 있습니다. 잠시 후 이 링크를 다시 열어 주세요.</p>');
  }
  if (reg.status === 'registered') {
    return page('등록된 사건',
      '<p>사건이 등록되었습니다. 사이트에는 다음 게시 때 나타납니다.</p><p>사건 번호: ' + esc(reg.event_id || '') + '</p>');
  }
  if (reg.status === 'duplicate') {
    return page('이미 등록된 사건', '<p>같은 사건이 이미 등록되어 있어 새로 등록하지 않았습니다.</p>');
  }
  return page('등록하지 못한 요청',
    '<p>승인은 되었지만 사건을 등록하지 못했습니다.</p><p>사유: '
    + esc(reg.reason_ko || reg.reason || '알 수 없음') + '</p>');
}

async function handleApprove(request, env, ctx) {
  if (request.method !== 'GET' && request.method !== 'POST') {
    return page('잘못된 요청', '<p>이 링크는 브라우저로 여는 승인 링크입니다.</p>', 405);
  }
  const url = new URL(request.url);
  const key = url.searchParams.get('key') || '';
  const token = url.searchParams.get('t') || '';
  if (!/^requests\/[A-Za-z0-9][A-Za-z0-9._-]*\.json$/.test(key)) {
    return page('잘못된 승인 링크', '<p>승인 링크 형식이 올바르지 않습니다.</p>', 400);
  }
  const base = key.slice('requests/'.length);
  const stored = await env.REQUESTS.get(key);
  if (!stored) {
    return page('찾을 수 없는 요청', '<p>해당 요청이 존재하지 않거나 이미 처리되었습니다.</p>', 404);
  }
  let record;
  try {
    record = JSON.parse(await stored.text());
  } catch (e) {
    return page('요청을 읽을 수 없음', '<p>저장된 요청 내용을 읽지 못했습니다.</p>', 500);
  }
  // The submitter knows the request key, so the key alone must not approve.
  const expected = String(record.approve_token || '');
  if (expected.length < 32 || !sameSecret(token, expected)) {
    return page('승인할 수 없는 링크', '<p>승인 링크가 올바르지 않거나 오래된 링크입니다.</p>', 403);
  }
  const prior = await env.REQUESTS.get('approvals/' + base);
  const approval = prior ? await readJson(prior) : null;
  if (approval && approval.token_checked === true) {
    const reg = await env.REQUESTS.get('registrations/' + base);
    return registrationPage(reg ? (await readJson(reg)) || {} : null);
  }
  if (request.method === 'GET') {
    // Opening the link only shows a button. Link previews and scanners open
    // links, so a GET never approves.
    return page('이 요청을 승인할까요?',
      '<p>기사 링크: <a href="' + esc(record.article_url || '') + '">'
      + esc(record.article_url || '') + '</a></p>'
      + '<form method="post"><button type="submit" style="font-size:16px;padding:8px 18px">승인</button></form>');
  }
  try {
    await env.REQUESTS.put('approvals/' + base, JSON.stringify({
      approved_at: new Date().toISOString(),
      request_key: key,
      article_url: record.article_url || '',
      requester_email: record.requester_email || '',
      token_checked: true,
    }, null, 2), { httpMetadata: { contentType: 'application/json' } });
  } catch (e) {
    return page('승인 저장 실패', '<p>승인 기록 저장에 실패했습니다. 잠시 후 다시 시도해 주세요.</p>', 502);
  }
  if (ctx && ctx.waitUntil) ctx.waitUntil(fireRegistration(env));
  return page('승인이 기록되었습니다',
    '<p>사건을 자동으로 등록합니다. 보통 몇 분, 늦어도 한두 시간 안에 끝납니다. '
    + '승인 링크를 다시 열면 결과를 볼 수 있습니다.</p>'
    + '<p>기사 링크: <a href="' + esc(record.article_url || '') + '">'
    + esc(record.article_url || '') + '</a></p>');
}

// ---- checker (admin) API -------------------------------------------------

const REQ_KEY = /^requests\/[A-Za-z0-9][A-Za-z0-9._-]*\.json$/;
const STEP_IDS = ['read', 'date', 'offshore', 'corp', 'build', 'dup'];
const STEP_STATES = ['waiting', 'running', 'done', 'failed'];
const CLAIM_STALE_MS = 15 * 60 * 1000;
const PENDING_MAX = 25;
const FINAL_REGISTRATION = ['registered', 'duplicate', 'failed'];
const LIST_PAGES_MAX = 400;   // 1,000 keys a page

function sameSecret(a, b) {
  // Constant-time comparison; the lengths are compared over the longer one.
  const enc = new TextEncoder();
  const x = enc.encode(String(a)), y = enc.encode(String(b));
  let diff = x.length ^ y.length;
  const n = Math.max(x.length, y.length);
  for (let i = 0; i < n; i++) diff |= (x[i] || 0) ^ (y[i] || 0);
  return diff === 0;
}

function adminGate(request, env) {
  const token = env.ADMIN_TOKEN || '';
  if (token.length < 32) return json({ ok: false, error: 'not_found' }, 404);
  const h = request.headers.get('Authorization') || '';
  if (!h.startsWith('Bearer ') || !sameSecret(h.slice(7), token)) {
    return json({ ok: false, error: 'unauthorized' }, 401);
  }
  return null;
}

async function readJson(obj) {
  try {
    return JSON.parse(await obj.text());
  } catch (e) {
    return null;
  }
}

// Every key under a prefix. Keys sort by time, so a list cut short would hide
// the newest requests: past the page limit this throws instead.
async function listAll(env, prefix) {
  const out = [];
  let cursor;
  for (let i = 0; i < LIST_PAGES_MAX; i++) {
    const r = await env.REQUESTS.list({ prefix, cursor, limit: 1000 });
    for (const o of r.objects) out.push(o.key);
    if (!r.truncated) return out;
    cursor = r.cursor;
  }
  throw new Error('too many objects under ' + prefix);
}

async function handleAdmin(request, env, sub) {
  const denied = adminGate(request, env);
  if (denied) return denied;
  const url = new URL(request.url);
  const key = url.searchParams.get('key') || '';
  const needKey = () => (REQ_KEY.test(key) ? null : json({ ok: false, error: 'bad_key' }, 400));
  const base = key.slice('requests/'.length);

  if (sub === 'pending' && request.method === 'GET') {
    let reqs, done;
    try {
      reqs = await listAll(env, 'requests/');
      done = new Set((await listAll(env, 'verdicts/')).map(k => k.slice('verdicts/'.length)));
    } catch (e) {
      return json({ ok: false, error: 'list_failed' }, 500);
    }
    const pending = reqs
      .filter(k => REQ_KEY.test(k) && !done.has(k.slice('requests/'.length)))
      .sort()
      .slice(0, PENDING_MAX);
    const items = [];
    for (const k of pending) {
      const obj = await env.REQUESTS.get(k);
      const record = obj ? await readJson(obj) : null;
      if (record) items.push({ key: k, record });
    }
    return json({ ok: true, pending: items });
  }

  if (sub === 'request' && request.method === 'GET') {
    const bad = needKey();
    if (bad) return bad;
    const obj = await env.REQUESTS.get(key);
    if (!obj) return json({ ok: false, error: 'not_found' }, 404);
    return json({ ok: true, key, record: await readJson(obj) });
  }

  if (sub === 'claim' && request.method === 'POST') {
    const bad = needKey();
    if (bad) return bad;
    if (!(await env.REQUESTS.get(key))) return json({ ok: false, error: 'not_found' }, 404);
    if (await env.REQUESTS.get('verdicts/' + base)) return json({ ok: true, claimed: false, reason: 'has_verdict' });
    const cur = await env.REQUESTS.get('claims/' + base);
    let attempts = 1;
    if (cur) {
      const c = await readJson(cur);
      const age = Date.now() - Date.parse((c && c.claimed_at) || 0);
      if (age < CLAIM_STALE_MS) return json({ ok: true, claimed: false, reason: 'claimed' });
      attempts = (Number(c && c.attempts) || 1) + 1;
    }
    // The checker gives up on a request that it could not check after several
    // attempts, so the count is kept with the claim.
    await env.REQUESTS.put('claims/' + base, JSON.stringify({ claimed_at: new Date().toISOString(), attempts }), {
      httpMetadata: { contentType: 'application/json' },
    });
    return json({ ok: true, claimed: true, attempts });
  }

  if (sub === 'progress' && request.method === 'POST') {
    const bad = needKey();
    if (bad) return bad;
    let body;
    try {
      body = await request.json();
    } catch (e) {
      return json({ ok: false, error: 'bad_json' }, 400);
    }
    const steps = Array.isArray(body && body.steps) ? body.steps : [];
    const clean = steps
      .filter(s => s && STEP_IDS.includes(s.id) && STEP_STATES.includes(s.state))
      .map(s => ({ id: s.id, state: s.state }));
    if (!clean.length) return json({ ok: false, error: 'bad_progress' }, 400);
    await env.REQUESTS.put('progress/' + base,
      JSON.stringify({ total: STEP_IDS.length, steps: clean, updated_at: new Date().toISOString() }),
      { httpMetadata: { contentType: 'application/json' } });
    return json({ ok: true });
  }

  if (sub === 'verdict' && request.method === 'POST') {
    const bad = needKey();
    if (bad) return bad;
    let body;
    try {
      body = await request.json();
    } catch (e) {
      return json({ ok: false, error: 'bad_json' }, 400);
    }
    if (!body || !['accepted', 'rejected'].includes(body.status)) {
      return json({ ok: false, error: 'bad_status' }, 400);
    }
    if (!(await env.REQUESTS.get(key))) return json({ ok: false, error: 'not_found' }, 404);
    if (await env.REQUESTS.get('verdicts/' + base)) return json({ ok: false, error: 'exists' }, 409);
    const text = v => String(v == null ? '' : v).slice(0, 500);
    await env.REQUESTS.put('verdicts/' + base, JSON.stringify({
      status: body.status,
      reason: text(body.reason),
      reason_ko: text(body.reason_ko),
      reason_en: text(body.reason_en),
      decided_at: new Date().toISOString(),
    }), { httpMetadata: { contentType: 'application/json' } });
    return json({ ok: true });
  }

  // Approved requests that are not registered yet, oldest first.
  if (sub === 'approved' && request.method === 'GET') {
    let keys, done;
    try {
      keys = await listAll(env, 'approvals/');
      done = new Set((await listAll(env, 'registrations/')).map(k => k.slice('registrations/'.length)));
    } catch (e) {
      return json({ ok: false, error: 'list_failed' }, 500);
    }
    const items = [];
    for (const k of keys.sort()) {
      const id = k.slice('approvals/'.length);
      if (done.has(id) || !REQ_KEY.test('requests/' + id)) continue;
      const obj = await env.REQUESTS.get(k);
      const a = obj ? await readJson(obj) : null;
      if (!a || a.token_checked !== true) continue;
      const tries = await env.REQUESTS.get('registration-tries/' + id);
      const t = tries ? await readJson(tries) : null;
      items.push({ key: 'requests/' + id, article_url: a.article_url || '', attempts: Number(t && t.attempts) || 0 });
      if (items.length >= PENDING_MAX) break;
    }
    return json({ ok: true, approved: items });
  }

  // The outcome of a registration. "retry" only counts a try that could not
  // be finished. Every other status is final and written once.
  if (sub === 'registration' && request.method === 'POST') {
    const bad = needKey();
    if (bad) return bad;
    let body;
    try {
      body = await request.json();
    } catch (e) {
      return json({ ok: false, error: 'bad_json' }, 400);
    }
    if (!body || ![...FINAL_REGISTRATION, 'retry'].includes(body.status)) {
      return json({ ok: false, error: 'bad_status' }, 400);
    }
    const obj = await env.REQUESTS.get('approvals/' + base);
    const a = obj ? await readJson(obj) : null;
    if (!a || a.token_checked !== true) return json({ ok: false, error: 'not_approved' }, 404);
    if (await env.REQUESTS.get('registrations/' + base)) return json({ ok: false, error: 'exists' }, 409);
    const meta = { httpMetadata: { contentType: 'application/json' } };
    if (body.status === 'retry') {
      const cur = await env.REQUESTS.get('registration-tries/' + base);
      const t = cur ? await readJson(cur) : null;
      const attempts = (Number(t && t.attempts) || 0) + 1;
      await env.REQUESTS.put('registration-tries/' + base,
        JSON.stringify({ attempts, last_at: new Date().toISOString() }), meta);
      return json({ ok: true, attempts });
    }
    const text = v => String(v == null ? '' : v).slice(0, 500);
    await env.REQUESTS.put('registrations/' + base, JSON.stringify({
      status: body.status,
      event_id: text(body.event_id),
      reason: text(body.reason),
      reason_ko: text(body.reason_ko),
      finished_at: new Date().toISOString(),
    }), meta);
    return json({ ok: true });
  }

  return json({ ok: false, error: 'not_found' }, 404);
}

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (url.pathname.startsWith('/api/admin/')) {
      return handleAdmin(request, env, url.pathname.slice('/api/admin/'.length));
    }
    if (url.pathname === '/api/request-event') return handleRequest(request, env, ctx);
    if (url.pathname === '/api/approve-request') return handleApprove(request, env, ctx);
    if (url.pathname === '/api/request-status') return handleStatus(request, env);
    return env.ASSETS.fetch(request);
  },
};
