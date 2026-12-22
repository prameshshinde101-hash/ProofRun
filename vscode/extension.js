'use strict';

const fs = require('node:fs/promises');
const { randomBytes } = require('node:crypto');
const { parseReport, resolveFinding } = require('./report');
const { renderReport } = require('./render');

function register(vscode, context) {
  const { window, workspace, Uri, ViewColumn } = vscode;
  let current;
  let revision = 0;

  function command(id, action) {
    context.subscriptions.push(vscode.commands.registerCommand(id, async (...args) => {
      try {
        await action(...args);
      } catch (error) {
        await window.showErrorMessage(`ProofRun: ${error.message}`);
      }
    }));
  }

  async function selectProject() {
    const folders = workspace.workspaceFolders;
    if (!folders?.length) throw new Error('Open a project folder first.');
    if (folders.length === 1) return folders[0];
    return window.showWorkspaceFolderPick({ placeHolder: 'Choose the checked project' });
  }

  async function load(root, file) {
    const request = ++revision;
    if (file.scheme !== 'file' || root.uri.scheme !== 'file') {
      throw new Error('Select a local project and JSON report.');
    }
    let report;
    try {
      if (!(await fs.stat(file.fsPath)).isFile()) throw new Error('Select a JSON file.');
      report = parseReport(await fs.readFile(file.fsPath, 'utf8'));
    } catch (error) {
      if (request !== revision) return;
      if (current?.file.fsPath === file.fsPath) current.panel.dispose();
      if (error.code === 'ENOENT') {
        throw new Error(`No report at ${file.fsPath}. Run proofrun check or use ProofRun: Choose Report…`);
      }
      throw error;
    }
    if (request !== revision) return;
    const token = randomBytes(18).toString('hex');
    const html = renderReport(report, token, workspace.asRelativePath(file));
    let panel = current?.panel;
    if (!panel) {
      panel = window.createWebviewPanel('proofrun.report', 'ProofRun', ViewColumn.Active, {
        enableScripts: false,
        enableCommandUris: ['proofrun.reportAction'],
        localResourceRoots: []
      });
      panel.onDidDispose(() => {
        if (current?.panel === panel) {
          current = undefined;
          revision++;
        }
      });
      context.subscriptions.push(panel);
    } else {
      panel.reveal();
    }
    current = { root, file, report, panel, token };
    panel.webview.html = html;
  }

  async function chooseReport() {
    const [file] = await window.showOpenDialog({
      title: 'Choose a ProofRun report',
      canSelectMany: false,
      filters: { 'JSON reports': ['json'] }
    }) || [];
    if (!file) return;
    const root = workspace.getWorkspaceFolder(file) || await selectProject();
    if (root) await load(root, file);
  }

  command('proofrun.openReport', async () => {
    const root = await selectProject();
    if (root) await load(root, Uri.joinPath(root.uri, '.proofrun', 'report.json'));
  });
  command('proofrun.chooseReport', chooseReport);

  // A link can name only an action and an index in the currently displayed report.
  command('proofrun.reportAction', async (token, action, index) => {
    if (!current || current.token !== token) return;
    const { report, root, file } = current;
    if (action === 'choose') return chooseReport();
    if (action === 'refresh') return load(root, file);
    if (action !== 'reveal' || !Number.isSafeInteger(index)) return;
    const finding = report.findings[index];
    if (!finding) return;
    const target = await resolveFinding(root.uri.fsPath, finding.path);
    const document = await workspace.openTextDocument(Uri.file(target));
    const line = Math.min(finding.line, document.lineCount) - 1;
    await window.showTextDocument(document, {
      viewColumn: ViewColumn.Beside,
      selection: new vscode.Range(line, 0, line, 0)
    });
  });
}

exports.register = register;
exports.activate = context => register(require('vscode'), context);
