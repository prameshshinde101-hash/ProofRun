'use strict';

const { randomBytes } = require('node:crypto');
const { readFileSync } = require('node:fs');
const path = require('node:path');
const { outcomes, isRelativeFile } = require('./report');

const css = readFileSync(path.join(__dirname, 'report.css'), 'utf8');
const symbols = { Verified: '✓', False: '×', Unproven: '?' };

function escape(value) {
  return value.replaceAll('&', '&amp;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
    .replaceAll('"', '&quot;').replaceAll("'", '&#39;');
}

function renderReport({ run, claims, findings, changes, pr }, token, file) {
  const nonce = randomBytes(16).toString('hex');
  const href = (...args) => 'command:proofrun.reportAction?' +
    encodeURIComponent(JSON.stringify([token, ...args]));
  const deleted = new Set(changes.filter(c => c.status === 'deleted').map(c => c.path));
  const commit = sha => `<code title="${escape(sha)}">${escape(sha.slice(0, 8))}</code>`;

  const metrics = [...outcomes, 'not_run'].filter((key, index) => index < 4 || run.counts[key])
    .map(key => `<div class="${run.counts[key] ? key : ''}">
      <dt>${key.replace('_', ' ')}</dt><dd>${run.counts[key]}</dd></div>`).join('');

  const verdicts = claims.map(c => `
    <li class="claim">
      <span class="verdict ${c.verdict}"><b aria-hidden="true">${symbols[c.verdict]}</b> ${c.verdict}</span>
      <div>
        <h3>${escape(c.claim)}</h3>
        ${c.evidence.map(item => `<p>${escape(item)}</p>`).join('')}
      </div>
    </li>`).join('');

  const locations = findings.map((finding, index) => {
    const location = `<code>${escape(finding.path)}:${finding.line}</code>`;
    const link = isRelativeFile(finding.path) && !deleted.has(finding.path)
      ? `<a href="${href('reveal', index)}">${location}</a>` : location;
    return `<li>
      <div class="row"><strong>${escape(finding.kind.replaceAll('_', ' '))}</strong>${link}</div>
      <p>${escape(finding.message)}</p>
    </li>`;
  }).join('');

  const files = changes.map(c => `<li class="row">
    <span>${c.status}</span><code>${escape(c.path)}</code>
  </li>`).join('');

  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'nonce-${nonce}'; base-uri 'none'; form-action 'none'">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>ProofRun</title>
  <style nonce="${nonce}">${css}</style>
</head>
<body>
  <header>
    <div class="row">
      <h1>ProofRun</h1>
      <nav><a href="${href('choose')}">Choose report…</a><a href="${href('refresh')}">Refresh</a></nav>
    </div>
    <code>${escape(file)}</code>
    ${pr ? `<div class="row pull-request">
      <strong>PR #${pr.number}${pr.issue == null ? '' : ' · Issue #' + pr.issue}</strong>
      <span>Base ${commit(pr.base)} → Head ${commit(pr.head)}</span>
    </div>` : ''}
  </header>
  <main>
    <section aria-labelledby="claims">
      <h2 id="claims">Claims <small>${claims.length}</small></h2>
      ${claims.length ? `<ul>${verdicts}</ul>` : '<p>No claims recorded.</p>'}
    </section>
    <section aria-labelledby="run">
      <div class="row">
        <h2 id="run">Pytest rerun</h2>
        <span>${run.runner === 'local' ? 'Local' : 'Docker'} · ${run.exit_code === null ? 'No exit code' : 'Exit ' + run.exit_code}</span>
      </div>
      ${run.complete ? '' : '<p class="warning">Rerun incomplete. Counts may be partial.</p>'}
      ${run.error ? `<p>${escape(run.error)}</p>` : ''}
      <dl>${metrics}</dl>
    </section>
    <section aria-labelledby="findings">
      <h2 id="findings">Findings <small>${findings.length}</small></h2>
      ${findings.length ? `<ul>${locations}</ul>` : '<p>No findings recorded.</p>'}
    </section>
    ${changes.length ? `<details><summary>Changed files <small>${changes.length}</small></summary>
      <ul>${files}</ul></details>` : ''}
  </main>
</body>
</html>`;
}

module.exports = { renderReport };
