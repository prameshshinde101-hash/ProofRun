'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { parseReport, resolveFinding, isRelativeFile } = require('../report');
const { renderReport } = require('../render');
const { register } = require('../extension');

function sample() {
  return {
    schema_version: 1,
    claims: [{
      claim: 'All 40 tests pass',
      verdict: 'False',
      evidence: ['39 passed, 1 skipped']
    }],
    findings: [{ kind: 'skip_added', message: 'Skip added', path: 'test_one.py', line: 2 }],
    changes: [{ path: 'test_one.py', status: 'modified' }],
    run: {
      runner: 'local', complete: true, exit_code: 0,
      counts: { passed: 39, failed: 0, skipped: 1, errors: 0, xpassed: 0, xfailed: 0, deselected: 0 }
    }
  };
}

async function project(t) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(), 'proofrun-panel-'));
  t.after(() => fs.rm(dir, { recursive: true, force: true }));
  const root = path.join(dir, 'project');
  await fs.mkdir(path.join(root, '.proofrun'), { recursive: true });
  await fs.writeFile(path.join(root, 'test_one.py'), '# first\n# second');
  return root;
}

function actions(html) {
  return Array.from(html.matchAll(/href="command:proofrun.reportAction\?([^"]+)"/g),
    match => JSON.parse(decodeURIComponent(match[1])));
}

test('validates fields before rendering; allows extra CLI data', () => {
  const valid = { ...sample(), extra: 'ignored' };
  assert.deepEqual(parseReport(JSON.stringify(valid)), valid);
  for (const patch of [
    { schema_version: 2 },
    { claims: [{ ...valid.claims[0], verdict: 'false"><img>' }] },
    { findings: [{ ...valid.findings[0], line: -1 }] },
    { run: { ...valid.run, counts: { ...valid.run.counts, passed: '39' } } },
    { changes: [null] }
  ]) {
    assert.throws(() => parseReport(JSON.stringify({ ...valid, ...patch })));
  }
});

test('escapes report content and exposes only index-based links', () => {
  const report = sample();
  const attack = '<script>alert("x")</script><a href="command:other">';
  report.claims[0].evidence.push(attack);
  report.findings[0].message = attack;
  report.run.complete = false;
  report.run.exit_code = null;
  report.run.counts.deselected = 2;
  const html = renderReport(report, 'test', attack);
  assert.match(html, /default-src 'none'/);
  assert.match(html, /&lt;script&gt;/);
  assert.doesNotMatch(html, /<script|href="command:other/);
  assert.match(html, /Rerun incomplete/);
  assert.match(html, /deselected<\/dt><dd>2/);
  assert.deepEqual(actions(html), [['test', 'choose'], ['test', 'refresh'], ['test', 'reveal', 0]]);
});

test('deleted and invalid paths render as text', () => {
  const report = sample();
  report.changes[0].status = 'deleted';
  report.findings.push({ ...report.findings[0], path: '../secret.py' });
  const html = renderReport(report, 'test', 'report.json');
  assert.match(html, /test_one.py:2/);
  assert.equal(actions(html).length, 2);
});

test('shows optional pull request, commits and issue number', () => {
  const pr = { number: 87, base: 'a'.repeat(40), head: 'b'.repeat(40), issue: 12 };
  const report = parseReport(JSON.stringify({ ...sample(), pr }));
  const html = renderReport(report, 'test', 'report.json');
  assert.match(html, /PR #87 · Issue #12/);
  assert.match(html, /aaaaaaaa<\/code> → Head <code title="b{40}">bbbbbbbb/);
  report.pr.issue = null;
  assert.doesNotMatch(renderReport(report, 'test', 'report.json'), /Issue #/);
});

test('rejects absolute paths, traversal, directories and symlinks to outside files', async t => {
  for (const file of ['', '.', '..', '/file', 'foo/../x', 'C:/test.py', 'a\\b', 'x\0', 'a//b']) {
    assert.equal(isRelativeFile(file), false, file);
  }
  const root = await project(t);
  assert.equal(await resolveFinding(root, 'test_one.py'), await fs.realpath(path.join(root, 'test_one.py')));
  await assert.rejects(resolveFinding(root, '.proofrun'));
  await assert.rejects(resolveFinding(root, '../file'));
  await fs.writeFile(path.join(root, '../outside.py'), 'secret');
  await fs.symlink('../outside.py', path.join(root, 'link.py'));
  await assert.rejects(resolveFinding(root, 'link.py'), /inside the project/);
});

test('open, reveal a line, refresh, reject stale links, and choose a report', async t => {
  const root = await project(t);
  const file = fsPath => ({ scheme: 'file', fsPath });
  const folder = { uri: file(root) };
  const commands = {};
  const errors = [];
  const opened = [];
  const panel = { webview: {}, onDidDispose(fn) { this.dispose = fn; }, reveal() {} };
  const reportPath = path.join(root, '.proofrun', 'report.json');
  const alternate = path.join(root, 'other.json');
  register({
    commands: { registerCommand(id, fn) { commands[id] = fn; } },
    window: {
      createWebviewPanel(id, title, column, options) {
        assert.deepEqual(options.enableCommandUris, ['proofrun.reportAction']);
        assert.equal(options.enableScripts, false);
        return panel;
      },
      showOpenDialog: () => [file(alternate)],
      showErrorMessage: msg => errors.push(msg),
      showTextDocument: (doc, options) => opened.push([doc.uri.fsPath, options.selection.line])
    },
    Uri: { file, joinPath: (uri, ...parts) => file(path.join(uri.fsPath, ...parts)) },
    workspace: {
      workspaceFolders: [folder],
      getWorkspaceFolder: () => folder,
      asRelativePath: uri => path.relative(root, uri.fsPath),
      openTextDocument: uri => ({ uri, lineCount: 2 })
    },
    ViewColumn: {},
    Range: class { constructor(line) { this.line = line; } }
  }, { subscriptions: [] });

  const open = commands['proofrun.openReport'];
  const click = commands['proofrun.reportAction'];
  await open();
  assert.match(errors.pop(), /No report/);
  await fs.writeFile(reportPath, JSON.stringify(sample()));
  await open();
  const [, refresh, reveal] = actions(panel.webview.html);
  await click(...reveal);
  assert.deepEqual(opened, [[await fs.realpath(path.join(root, 'test_one.py')), 1]]);
  await fs.writeFile(reportPath, JSON.stringify({ ...sample(), claims: [] }));
  await click(...refresh);
  assert.match(panel.webview.html, /No claims/);
  await click(...reveal);
  assert.equal(opened.length, 1);
  await fs.writeFile(alternate, JSON.stringify(sample()));
  await commands['proofrun.chooseReport']();
  assert.match(panel.webview.html, /other.json/);
  panel.dispose();
  await click(...actions(panel.webview.html)[2]);
  assert.equal(opened.length, 1);
  assert.deepEqual(errors, []);
});
