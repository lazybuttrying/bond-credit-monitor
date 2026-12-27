// Run: node --test request-api/worker.test.mjs
// Uses an in-memory stand-in for the R2 bucket and a stub for fetch.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import worker from './_worker.js';

const TOKEN = 'a'.repeat(40);
const DISPATCH = 'https://api.github.com/repos/lazybuttrying/bond-credit-monitor/actions/workflows/check-requests.yml/dispatches';

function fakeR2() {
  const m = new Map();
  return {
    m,
    async get(k) {
      if (!m.has(k)) return null;
      const v = m.get(k);
      return { text: async () => v };
    },
    async put(k, v) { m.set(k, typeof v === 'string' ? v : String(v)); },
    // Pages like R2: at most `limit` keys at a time, in key order.
    async list({ prefix = '', cursor, limit = 1000 } = {}) {
      const keys = [...m.keys()].filter(k => k.startsWith(prefix)).sort();
      const from = Number(cursor || 0);
      const truncated = from + limit < keys.length;
      return {
        objects: keys.slice(from, from + limit).map(key => ({ key })),
        truncated, ...(truncated ? { cursor: String(from + limit) } : {}),
      };
    },
  };
}

function setup(extra = {}) {
  const env = { REQUESTS: fakeR2(), ...extra };
  const waits = [];
  const ctx = { waitUntil: p => waits.push(p) };
  const call = async (path, { method = 'GET', body, token } = {}) => {
    const headers = { 'Content-Type': 'application/json' };
    if (token) headers.Authorization = 'Bearer ' + token;
    const res = await worker.fetch(new Request('https://example.test' + path, {
      method, headers, body: body === undefined ? undefined : JSON.stringify(body),
    }), env, ctx);
    const text = await res.text();
    let parsed = null;
    try { parsed = JSON.parse(text); } catch (e) { /* an HTML page */ }
    return { status: res.status, body: parsed, text };
  };
  const settle = () => Promise.all(waits.splice(0));
  return { env, call, settle };
}

const submit = (call, url = 'https://news.example/a1') =>
  call('/api/request-event', { method: 'POST', body: { url, email: 'u@example.com', note: 'n' } });

function stubFetch() {
  const calls = [];
  const real = globalThis.fetch;
  globalThis.fetch = async (url, init) => { calls.push({ url, init }); return new Response('{}'); };
  return { calls, restore: () => { globalThis.fetch = real; } };
}

test('a valid request is stored, an invalid one is refused', async () => {
  const { env, call } = setup();
  const ok = await submit(call);
  assert.equal(ok.status, 200);
  assert.match(ok.body.key, /^requests\/.+\.json$/);
  assert.ok(env.REQUESTS.m.has(ok.body.key));
  const bad = await call('/api/request-event', { method: 'POST', body: { url: 'nope', email: 'u@example.com' } });
  assert.equal(bad.status, 400);
});

test('the checker workflow is started once per request with the right call, and not when unset', async () => {
  const f = stubFetch();
  try {
    const none = setup();
    await submit(none.call); await none.settle();
    assert.equal(f.calls.length, 0, 'no start without GH_DISPATCH_TOKEN');

    const badRepo = setup({ GH_DISPATCH_TOKEN: 't', GH_REPO: 'evil.example/x/../y' });
    await submit(badRepo.call); await badRepo.settle();
    assert.equal(f.calls.length, 0, 'a malformed repository name is ignored');
    const badFlow = setup({ GH_DISPATCH_TOKEN: 't', GH_WORKFLOW: '../x.yml' });
    await submit(badFlow.call); await badFlow.settle();
    assert.equal(f.calls.length, 0, 'a malformed workflow name is ignored');

    const s = setup({ GH_DISPATCH_TOKEN: 'ghp_secret' });
    await submit(s.call); await s.settle();
    assert.equal(f.calls.length, 1);
    assert.equal(f.calls[0].url, DISPATCH);
    assert.equal(f.calls[0].init.method, 'POST');
    assert.equal(f.calls[0].init.headers.Authorization, 'Bearer ghp_secret');
    assert.ok(f.calls[0].init.headers['User-Agent'], 'the GitHub API requires a User-Agent');
    assert.deepEqual(JSON.parse(f.calls[0].init.body), { ref: 'main' });
  } finally { f.restore(); }
});

test('starts are capped per hour, and a failing start does not fail the request', async () => {
  const f = stubFetch();
  try {
    const s = setup({ GH_DISPATCH_TOKEN: 't', FIRE_MAX_PER_HOUR: '2' });
    for (let i = 0; i < 4; i++) {
      const r = await submit(s.call, 'https://news.example/a' + i);
      assert.equal(r.status, 200);
    }
    await s.settle();
    assert.equal(f.calls.length, 2);

    globalThis.fetch = async () => { throw new Error('network down'); };
    const s2 = setup({ GH_DISPATCH_TOKEN: 't' });
    const r = await submit(s2.call); await s2.settle();
    assert.equal(r.status, 200);
  } finally { f.restore(); }
});

test('the approve token is stored but never returned to the submitter or the public status', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  const r = await submit(s.call);
  assert.deepEqual(Object.keys(r.body).sort(), ['key', 'ok']);
  const rec = JSON.parse(s.env.REQUESTS.m.get(r.body.key));
  assert.ok(rec.approve_token.length >= 32);
  const st = await s.call('/api/request-status?key=' + r.body.key);
  assert.equal(st.text.includes(rec.approve_token), false);
  const admin = await s.call('/api/admin/request?key=' + r.body.key, { token: TOKEN });
  assert.equal(admin.body.record.approve_token, rec.approve_token, 'the checker needs it for the owner link');
});

test('approval: the key alone does not approve, a GET only shows a button, a POST approves once', async () => {
  const s = setup();
  const key = (await submit(s.call)).body.key;
  const base = key.slice('requests/'.length);
  const tok = JSON.parse(s.env.REQUESTS.m.get(key)).approve_token;
  const url = t => '/api/approve-request?key=' + key + (t === undefined ? '' : '&t=' + t);

  assert.equal((await s.call(url())).status, 403, 'the submitter knows the key but not the token');
  assert.equal((await s.call(url('x'.repeat(64)))).status, 403);
  assert.equal((await s.call(url(), { method: 'POST' })).status, 403);

  const page = await s.call(url(tok));
  assert.equal(page.status, 200);
  assert.match(page.text, /<form method="post">/);
  assert.equal(s.env.REQUESTS.m.has('approvals/' + base), false, 'opening the link does not approve');

  const done = await s.call(url(tok), { method: 'POST' });
  assert.equal(done.status, 200);
  assert.ok(s.env.REQUESTS.m.has('approvals/' + base));
  assert.match((await s.call(url(tok))).text, /등록을 기다리고/);
  assert.equal((await s.call(url())).status, 403, 'the key alone does not show the state either');

  assert.equal((await s.call('/api/approve-request?key=requests/missing.json&t=' + tok)).status, 404);
  assert.equal((await s.call('/api/approve-request?key=bad&t=' + tok)).status, 400);
  assert.equal((await s.call(url(tok), { method: 'PUT' })).status, 405);
});

test('a request stored before approve tokens existed cannot be approved', async () => {
  const s = setup();
  const key = 'requests/2026-11-01T00-00-00-000Z-old000.json';
  s.env.REQUESTS.m.set(key, JSON.stringify({ article_url: 'https://news.example/old', requester_email: 'u@example.com' }));
  assert.equal((await s.call('/api/approve-request?key=' + key)).status, 403);
  assert.equal((await s.call('/api/approve-request?key=' + key + '&t=')).status, 403);
});

test('the admin API is off without a strong token and needs the bearer token', async () => {
  const off = setup();
  assert.equal((await off.call('/api/admin/pending', { token: TOKEN })).status, 404);
  const weak = setup({ ADMIN_TOKEN: 'short' });
  assert.equal((await weak.call('/api/admin/pending', { token: 'short' })).status, 404);

  const s = setup({ ADMIN_TOKEN: TOKEN });
  assert.equal((await s.call('/api/admin/pending')).status, 401);
  assert.equal((await s.call('/api/admin/pending', { token: 'b'.repeat(40) })).status, 401);
  assert.equal((await s.call('/api/admin/pending', { token: TOKEN.slice(0, 39) })).status, 401);
  assert.equal((await s.call('/api/admin/pending', { token: TOKEN })).status, 200);
});

test('pending lists requests without a verdict and returns their record', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  const a = (await submit(s.call, 'https://news.example/one')).body.key;
  const b = (await submit(s.call, 'https://news.example/two')).body.key;
  await s.call('/api/admin/verdict?key=' + a, { method: 'POST', token: TOKEN, body: { status: 'rejected', reason: 'offshore' } });
  const r = await s.call('/api/admin/pending', { token: TOKEN });
  assert.deepEqual(r.body.pending.map(p => p.key), [b]);
  assert.equal(r.body.pending[0].record.article_url, 'https://news.example/two');
  assert.equal(r.body.pending[0].record.requester_email, 'u@example.com');
});

test('claim is exclusive, goes stale after 15 minutes, and refuses a decided request', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  const k = (await submit(s.call)).body.key;
  const claim = () => s.call('/api/admin/claim?key=' + k, { method: 'POST', token: TOKEN });
  assert.equal((await claim()).body.claimed, true);
  assert.equal((await claim()).body.claimed, false);

  const base = k.slice('requests/'.length);
  s.env.REQUESTS.m.set('claims/' + base, JSON.stringify({ claimed_at: new Date(Date.now() - 16 * 60 * 1000).toISOString() }));
  assert.equal((await claim()).body.claimed, true, 'a stale claim can be taken over');

  await s.call('/api/admin/verdict?key=' + k, { method: 'POST', token: TOKEN, body: { status: 'accepted' } });
  const after = await claim();
  assert.equal(after.body.claimed, false);
  assert.equal(after.body.reason, 'has_verdict');
  assert.equal((await s.call('/api/admin/claim?key=requests/missing.json', { method: 'POST', token: TOKEN })).status, 404);
});

// Submits and approves a request. Returns its key, storage name and approval path.
async function approve(s) {
  const key = (await submit(s.call)).body.key;
  const path = '/api/approve-request?key=' + key + '&t=' + JSON.parse(s.env.REQUESTS.m.get(key)).approve_token;
  assert.equal((await s.call(path, { method: 'POST' })).status, 200);
  return { key, base: key.slice('requests/'.length), path };
}

test('an approval starts the registration workflow, a refused one does not', async () => {
  const f = stubFetch();
  try {
    const s = setup({ GH_DISPATCH_TOKEN: 't', FIRE_MAX_PER_HOUR: '1' });
    const { key } = await approve(s); await s.settle();
    const started = f.calls.map(c => c.url.split('/').at(-2));
    assert.deepEqual(started, ['check-requests.yml', 'register-approved.yml'], 'the hourly cap is for submissions only');
    assert.deepEqual(JSON.parse(f.calls[1].init.body), { ref: 'main' });
    await s.call('/api/approve-request?key=' + key + '&t=' + 'x'.repeat(64), { method: 'POST' }); await s.settle();
    assert.equal(f.calls.length, 2);

    globalThis.fetch = async () => { throw new Error('network down'); };
    await approve(s); await s.settle();
  } finally { f.restore(); }
});

test('approved lists only token-checked approvals without a final outcome', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  const list = async () => (await s.call('/api/admin/approved', { token: TOKEN })).body.approved;
  const post = (key, body) => s.call('/api/admin/registration?key=' + key, { method: 'POST', token: TOKEN, body });
  assert.equal((await s.call('/api/admin/approved')).status, 401);

  // An earlier worker stored approvals from the key alone. The owner can still approve those.
  const old = (await submit(s.call)).body.key;
  const oldBase = old.slice('requests/'.length);
  s.env.REQUESTS.m.set('approvals/' + oldBase, JSON.stringify({ request_key: old, article_url: 'https://e.example/' }));
  assert.deepEqual(await list(), []);
  assert.equal((await post(old, { status: 'registered', event_id: 'x' })).status, 404);
  const tok = JSON.parse(s.env.REQUESTS.m.get(old)).approve_token;
  assert.match((await s.call('/api/approve-request?key=' + old + '&t=' + tok)).text, /<form method="post">/);

  const a = await approve(s);
  assert.deepEqual(await list(), [{ key: a.key, article_url: 'https://news.example/a1', attempts: 0 }],
    'no requester email, note or token');
  assert.equal((await post(a.key, { status: 'nope' })).status, 400);
  assert.equal((await post(a.key, { status: 'retry' })).body.attempts, 1);
  assert.equal((await post(a.key, { status: 'retry' })).body.attempts, 2);
  assert.equal((await list())[0].attempts, 2);
  assert.equal((await post(a.key, { status: 'registered', event_id: 'reg-20260904-1' })).status, 200);
  assert.deepEqual(await list(), []);
  assert.equal((await post(a.key, { status: 'failed' })).status, 409, 'written once');
});

test('the approval link shows what became of the registration', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  for (const [body, want] of [
    [{ status: 'registered', event_id: 'reg-20260904-1' }, /등록된 사건[^]*reg-20260904-1/],
    [{ status: 'duplicate' }, /이미 등록된 사건/],
    [{ status: 'failed', reason: 'offshore', reason_ko: '해외 <b>채권' }, /등록하지 못한 요청[^]*해외 &lt;b&gt;채권/],
  ]) {
    const a = await approve(s);
    await s.call('/api/admin/registration?key=' + a.key, { method: 'POST', token: TOKEN, body });
    const seen = await s.call(a.path);
    assert.match(seen.text, want);
    assert.equal(seen.text.includes('<form'), false);
  }
});

test('claim counts the attempts, so the checker can give up', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  const k = (await submit(s.call)).body.key;
  const claimKey = 'claims/' + k.slice('requests/'.length);
  for (const n of [1, 2, 3]) {
    const r = await s.call('/api/admin/claim?key=' + k, { method: 'POST', token: TOKEN });
    assert.deepEqual([r.body.claimed, r.body.attempts], [true, n]);
    const c = JSON.parse(s.env.REQUESTS.m.get(claimKey));
    s.env.REQUESTS.m.set(claimKey, JSON.stringify({ ...c, claimed_at: new Date(Date.now() - 16 * 60 * 1000).toISOString() }));
  }
});

test('characters that would break the checker are refused in the link and removed from the note', async () => {
  const s = setup();
  const post = body => s.call('/api/request-event', { method: 'POST', body: { url: 'https://e.example/a', email: 'u@example.com', ...body } });
  for (const url of ['https://e.example/\u0000', 'https://e.example/\ud800', 'https://e.example/\u0085']) {
    assert.equal((await post({ url })).body.error, 'bad_url');
  }
  assert.equal((await post({ email: 'u\ud800@example.com' })).body.error, 'bad_email');
  const stored = async body => JSON.parse(s.env.REQUESTS.m.get((await post(body)).body.key));
  assert.equal((await stored({ note: 'a\u0000b\ud800c \ud83d\ude00' })).note, 'a bc \ud83d\ude00', 'a real emoji stays');
  assert.equal((await stored({ note: 'x'.repeat(999) + '\ud83d\ude00' })).note, 'x'.repeat(999), 'an emoji cut in half goes');
  assert.equal((await stored({ url: 'Https://E.example/Path' })).article_url, 'https://E.example/Path');
});

test('pending finds the newest request behind more than 10,000 decided ones, and never hides a cut list', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  for (let i = 0; i < 10001; i++) {
    const base = 'a' + String(i).padStart(6, '0') + '.json';
    s.env.REQUESTS.m.set('requests/' + base, '{}');
    if (i < 10000) s.env.REQUESTS.m.set('verdicts/' + base, '{}');
  }
  const r = await s.call('/api/admin/pending', { token: TOKEN });
  assert.deepEqual(r.body.pending.map(p => p.key), ['requests/a010000.json']);

  s.env.REQUESTS.list = async () => ({ objects: [], truncated: true, cursor: 'again' });
  assert.equal((await s.call('/api/admin/pending', { token: TOKEN })).status, 500);
});

test('progress is validated and shown by the public status endpoint while pending', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  const k = (await submit(s.call)).body.key;
  const post = body => s.call('/api/admin/progress?key=' + k, { method: 'POST', token: TOKEN, body });
  assert.equal((await post({ steps: [{ id: 'nope', state: 'done' }] })).status, 400);
  assert.equal((await post({})).status, 400);
  const ok = await post({ steps: [
    { id: 'read', state: 'done' }, { id: 'date', state: 'running' },
    { id: '<img>', state: 'done' }, { id: 'corp', state: 'exploded' },
  ] });
  assert.equal(ok.status, 200);
  const st = await s.call('/api/request-status?key=' + k);
  assert.equal(st.body.status, 'pending');
  assert.deepEqual(st.body.progress.steps, [{ id: 'read', state: 'done' }, { id: 'date', state: 'running' }]);
  assert.equal(st.body.progress.total, 6);
});

test('a verdict is validated, written once, and returned by the public status endpoint', async () => {
  const s = setup({ ADMIN_TOKEN: TOKEN });
  const k = (await submit(s.call)).body.key;
  const post = body => s.call('/api/admin/verdict?key=' + k, { method: 'POST', token: TOKEN, body });
  assert.equal((await post({ status: 'maybe' })).status, 400);
  assert.equal((await s.call('/api/admin/verdict?key=requests/missing.json', { method: 'POST', token: TOKEN, body: { status: 'accepted' } })).status, 404);
  assert.equal((await s.call('/api/admin/verdict?key=bad', { method: 'POST', token: TOKEN, body: { status: 'accepted' } })).status, 400);

  const ok = await post({ status: 'rejected', reason: 'not_corp', reason_ko: '회사채 아님', reason_en: 'Not a corporate bond event', secret: 'ignored' });
  assert.equal(ok.status, 200);
  assert.equal((await post({ status: 'accepted' })).status, 409, 'a decided request keeps its verdict');

  const st = await s.call('/api/request-status?key=' + k);
  assert.equal(st.body.status, 'rejected');
  assert.equal(st.body.reason, 'not_corp');
  assert.equal(st.body.reason_ko, '회사채 아님');
  assert.equal(JSON.stringify(st.body).includes('ignored'), false);
});
