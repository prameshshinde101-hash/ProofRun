# ProofRun for VS Code

Read claim verdicts, pytest outcomes and file changes alongside the code. Pull request reports also show the PR, linked issue if present, and base and head commits.

## Try it from source

1. Open the `vscode/` directory in VS Code 1.85 or newer. Press **F5** to launch the Extension Development Host. No build step or dependency installation is needed.
2. In the new window, open the checked Python project at its root.
3. Run **ProofRun: Open Report** from the Command Palette for `.proofrun/report.json`. Use **ProofRun: Choose Report…** for another JSON report. In a multi-root workspace, choose the checked folder when prompted.
4. Select a finding's file and line to open it beside the panel. After running the CLI again, select **Refresh**.

The extension reads local ProofRun schema version 1 reports. It does not run tests or fetch commits. Links open files in the current workspace, so use the same checkout as the report. Deleted files stay as text. A baseline line in a modified file can point to different code after edits.

## Test and package

Run these commands from `vscode/`. The tests use Node.js 20+ and a simulated VS Code API. Packaging downloads the VS Code packaging tool if needed.

```sh
node --test
npx @vscode/vsce package --no-dependencies --allow-missing-repository
```

Use **Extensions: Install from VSIX…** to install the resulting file in VS Code.
