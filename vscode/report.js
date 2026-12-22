'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');

const outcomes = ['passed', 'failed', 'skipped', 'errors', 'xfailed', 'xpassed', 'deselected'];
const verdicts = ['Verified', 'False', 'Unproven'];

function parseReport(text) {
  const report = JSON.parse(text);
  if (report?.schema_version !== 1) {
    throw new Error('Expected a ProofRun report with schema_version 1.');
  }
  const { run, claims, findings, changes, pr } = report;
  if (pr != null && (!Number.isSafeInteger(pr.number) ||
      typeof pr.base !== 'string' || typeof pr.head !== 'string' ||
      !(pr.issue === null || Number.isSafeInteger(pr.issue)))) {
    throw new Error('Invalid pull request in ProofRun report.');
  }
  if (!['local', 'docker'].includes(run?.runner) || typeof run.complete !== 'boolean' ||
      !(run.exit_code === null || Number.isSafeInteger(run.exit_code)) ||
      !outcomes.every(key => Number.isSafeInteger(run.counts?.[key]) && run.counts[key] >= 0) ||
      (run.counts.not_run !== undefined && !(Number.isSafeInteger(run.counts.not_run) && run.counts.not_run >= 0)) ||
      (run.error !== undefined && typeof run.error !== 'string')) {
    throw new Error('Invalid pytest run in ProofRun report.');
  }
  if (!Array.isArray(claims) || !claims.every(item =>
    typeof item?.claim === 'string' && verdicts.includes(item.verdict) &&
    Array.isArray(item.evidence) && item.evidence.every(line => typeof line === 'string'))) {
    throw new Error('Invalid claims in ProofRun report.');
  }
  if (!Array.isArray(findings) || !findings.every(item =>
    typeof item?.kind === 'string' && typeof item.message === 'string' &&
    typeof item.path === 'string' && Number.isSafeInteger(item.line) && item.line >= 1)) {
    throw new Error('Invalid findings in ProofRun report.');
  }
  if (!Array.isArray(changes) || !changes.every(item =>
    typeof item?.path === 'string' && ['added', 'deleted', 'modified'].includes(item.status))) {
    throw new Error('Invalid changes in ProofRun report.');
  }
  return report;
}

// Report paths are project-relative POSIX paths, even on Windows.
function isRelativeFile(name) {
  return typeof name === 'string' && !/[\\:\x00-\x1f\x7f]/.test(name) &&
    name.split('/').every(segment => segment && segment !== '.' && segment !== '..');
}

async function resolveFinding(root, name) {
  if (!isRelativeFile(name)) throw new Error('Unsafe path in ProofRun report.');
  const base = await fs.realpath(root);
  const target = await fs.realpath(path.join(base, name));
  const relative = path.relative(base, target);
  if (!relative || relative === '..' || relative.startsWith('..' + path.sep) ||
      path.isAbsolute(relative) || !(await fs.stat(target)).isFile()) {
    throw new Error('The finding must point to a file inside the project.');
  }
  return target;
}

module.exports = { parseReport, resolveFinding, isRelativeFile, outcomes };
