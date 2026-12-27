// Run: node --test test_events_page.mjs
// The events page writes article text into its HTML. These tests take the
// functions that do so out of the page and check that the text stays text.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

const EVIL = '"\'><img src=x onerror=alert(1)>';
const pages = ['github_pages/monthly/template.html', 'github_pages/index.html'];

function load(page) {
  const html = readFileSync(new URL(page, import.meta.url), 'utf8');
  const from = html.indexOf('function esc(');
  const to = html.indexOf('const loc = ', from);
  assert.ok(from > 0 && to > from, page + ': the functions are not where the test looks');
  const code = html.slice(from, html.indexOf('\n', to));
  return { html, ...new Function('LANG', code + '\nreturn { topicHtml, sourceHtml, noChartHtml };')('ko') };
}
const tags = s => s.match(/<[^>]*>/g);

for (const page of pages) {
  test(page + ': article text cannot add tags or attributes', () => {
    const p = load(page);
    assert.deepEqual(tags(p.topicHtml({ topic: [EVIL] })), ['<li>', '</li>']);
    assert.equal(tags(p.noChartHtml({ no_chart: EVIL })).length, 2);
    const s = p.sourceHtml({ sources: [{ topic: EVIL, outlet: EVIL, date: EVIL, url: 'https://e.example/' + EVIL }] });
    assert.deepEqual(tags(s).map(x => x.split(' ')[0]), ['<li>', '<a', '</a>', '<span', '</span>', '</li>']);
    assert.deepEqual(tags(s)[1].match(/[\w-]+(?==")/g), ['href', 'target', 'rel']);
  });
  test(page + ': only web addresses become links', () => {
    const src = url => load(page).sourceHtml({ sources: [{ topic: 'T', outlet: 'O', date: 'D', url }] });
    assert.ok(src('https://e.example/a?b=1&c=2').includes('href="https://e.example/a?b=1&#38;c=2"'));
    for (const url of ['javascript:alert(1)', 'data:text/html,x', '', undefined]) assert.ok(!src(url).includes('<a'), String(url));
  });
  test(page + ': the page uses these functions', () => {
    const { html } = load(page);
    for (const line of ["getElementById('topicList').innerHTML = topicHtml(ev);", "getElementById('srcList').innerHTML = sourceHtml(ev);", 'el.innerHTML = noChartHtml(ev);'])
      assert.equal(html.split(line).length, 2, line);
  });
}
