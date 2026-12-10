'use strict';

const { execFile } = require('node:child_process');
const path = require('node:path');

const SOURCE_LANGUAGE = 'rs-script';
const MAX_OUTPUT = 1024 * 1024;
const TIMEOUT_MS = 15000;

function utf16Column(text, codePointColumn) {
    return Array.from(text).slice(0, Math.max(0, codePointColumn - 1)).join('').length;
}

function decodeDiagnostics(stdout) {
    const result = JSON.parse(stdout);
    const entries = Array.isArray(result) ? result : result?.diagnostics;
    if (!Array.isArray(entries) || entries.length > 1000) throw new Error('Invalid compiler diagnostics.');
    return entries.map(item => {
        if (!item || !Number.isInteger(item.line) || item.line < 1 ||
            !Number.isInteger(item.col) || item.col < 1 ||
            typeof item.message !== 'string' || !item.message.trim()) {
            throw new Error('Invalid compiler diagnostic entry.');
        }
        return { line: item.line, col: item.col, message: item.message, code: item.code };
    });
}

function compilerOptions(root, python, args) {
    const script = path.join(root, 'rs.py');
    return {
        command: python,
        argv: ['-E', '-s', '-S', '-B', '-X', 'utf8', script, ...args],
        options: {
            cwd: root, shell: false, windowsHide: true,
            timeout: TIMEOUT_MS, maxBuffer: MAX_OUTPUT, encoding: 'utf8'
        }
    };
}

function runner(root, python, args) {
    const call = compilerOptions(root, python, args);
    let child;
    const result = new Promise(resolve => {
        try {
            child = execFile(call.command, call.argv, call.options, (error, stdout, stderr) => {
                resolve({ error, stdout, stderr });
            });
        } catch (error) { resolve({ error, stdout: '', stderr: '' }); }
    });
    return { result, stop: () => child?.kill() };
}

function activate(context) {
    const vscode = require('vscode');
    const output = vscode.window.createOutputChannel('RS Script');
    const diagnostics = vscode.languages.createDiagnosticCollection(SOURCE_LANGUAGE);
    const root = context.extensionPath;
    const checks = new Map();
    const actions = new Set();
    let busy = false;
    let disposed = false;

    function source(doc) {
        return doc?.languageId === SOURCE_LANGUAGE && doc.uri.scheme === 'file';
    }

    function pythonExecutable() {
        const entry = vscode.workspace.getConfiguration('rsScript').inspect('pythonPath');
        const custom = entry?.globalValue ?? '';
        if (!custom) return process.platform === 'win32' ? 'python' : 'python3';
        if (typeof custom !== 'string' || !path.isAbsolute(custom)) {
            throw new Error('rsScript.pythonPath must be an absolute path in User Settings.');
        }
        return custom;
    }

    function stopCheck(doc) {
        const key = doc.uri.toString();
        const current = checks.get(key);
        if (current) {
            checks.delete(key);
            current.stop();
        }
        diagnostics.delete(doc.uri);
    }

    function errorMessage(error, stderr) {
        if (error?.code === 'ENOENT') return 'Python was not found. Install Python 3.10+ or set rsScript.pythonPath in User Settings.';
        if (error?.killed) return 'The compiler stopped or exceeded its timeout.';
        if (error?.code === 'ERR_CHILD_PROCESS_STDIO_MAXBUFFER') return 'Compiler output exceeded 1 MiB.';
        return stderr.trim() || error?.message || 'Compiler invocation failed.';
    }

    function reportFailure(message, visible) {
        output.appendLine(message);
        if (visible) {
            output.show(true);
            void vscode.window.showErrorMessage('RS Script failed. See the RS Script output.');
        }
    }

    async function check(doc, visible) {
        if (disposed || !vscode.workspace.isTrusted || !source(doc) || doc.isDirty || doc.isClosed) return;
        stopCheck(doc);
        const key = doc.uri.toString();
        const version = doc.version;
        let task;
        try {
            task = runner(root, pythonExecutable(), ['check', doc.fileName, '--json']);
        } catch (error) {
            reportFailure(error.message, visible);
            return;
        }
        checks.set(key, task);
        const { error, stdout, stderr } = await task.result;
        if (disposed || checks.get(key) !== task) return;
        checks.delete(key);
        if (!vscode.workspace.isTrusted || doc.isDirty || doc.isClosed || doc.version !== version) return;
        if (error && error.code !== 1) {
            reportFailure(errorMessage(error, stderr), visible);
            return;
        }
        try {
            const items = decodeDiagnostics(stdout);
            if (error && !items.length) throw new Error('Compiler failed without diagnostics.');
            const problems = items.map(item => {
                const line = Math.min(doc.lineCount - 1, item.line - 1);
                const contents = doc.lineAt(line).text;
                const column = utf16Column(contents, item.col);
                const nextColumn = utf16Column(contents, item.col + 1);
                const range = new vscode.Range(line, column, line, nextColumn);
                const diagnostic = new vscode.Diagnostic(range, item.message, vscode.DiagnosticSeverity.Error);
                diagnostic.source = 'RS Script';
                if (typeof item.code === 'string') diagnostic.code = item.code;
                return diagnostic;
            });
            diagnostics.set(doc.uri, problems);
            if (visible) {
                const status = problems.length ? `${problems.length} error(s). See Problems.` : 'No errors found.';
                output.appendLine(`Check: ${doc.fileName}\n${status}`);
                void vscode.window.showInformationMessage(`RS Script: ${status}`);
            }
        } catch {
            reportFailure(stderr.trim() || 'The compiler did not return valid diagnostics.', visible);
        }
    }

    async function command(action) {
        if (disposed || !vscode.workspace.isTrusted) {
            void vscode.window.showWarningMessage('RS Script compiler commands require a trusted workspace.');
            return;
        }
        const doc = vscode.window.activeTextEditor?.document;
        if (!source(doc) || doc.isDirty) {
            void vscode.window.showInformationMessage('Open and save a local .rss file first.');
            return;
        }
        if (action === 'check') return check(doc, true);
        if (busy) {
            void vscode.window.showInformationMessage('An RS Script build or run is already in progress.');
            return;
        }
        busy = true;
        try {
            let args = [action, doc.fileName];
            if (action === 'compile') {
                const sourcePath = path.parse(doc.fileName);
                const outputFile = path.join(sourcePath.dir, sourcePath.name + '.rsbc');
                const target = await vscode.window.showSaveDialog({
                    defaultUri: vscode.Uri.file(outputFile),
                    filters: { 'RS bytecode': ['rsbc'] },
                    saveLabel: 'Compile'
                });
                if (!target || disposed || !vscode.workspace.isTrusted || doc.isDirty || doc.isClosed) return;
                if (target.scheme !== 'file' || path.extname(target.fsPath).toLowerCase() !== '.rsbc') {
                    void vscode.window.showWarningMessage('Choose a local .rsbc output file.');
                    return;
                }
                args = [...args, '-o', target.fsPath];
            }
            output.appendLine(`${action}: ${doc.fileName}`);
            output.show(true);
            const task = runner(root, pythonExecutable(), args);
            actions.add(task);
            const { error, stdout, stderr } = await task.result;
            actions.delete(task);
            if (disposed) return;
            if (stdout) output.appendLine(stdout.trimEnd());
            if (stderr) output.appendLine(stderr.trimEnd());
            if (error) {
                if (!stderr) reportFailure(errorMessage(error, stderr), true);
            } else output.appendLine('Done.');
        } catch (error) {
            reportFailure(error.message, true);
        } finally { busy = false; }
    }

    context.subscriptions.push(
        diagnostics, output,
        vscode.commands.registerCommand('rsScript.check', () => command('check')),
        vscode.commands.registerCommand('rsScript.build', () => command('compile')),
        vscode.commands.registerCommand('rsScript.run', () => command('run')),
        vscode.workspace.onDidSaveTextDocument(doc => {
            if (source(doc) && vscode.workspace.getConfiguration('rsScript', doc.uri).get('checkOnSave', true)) {
                void check(doc, false);
            }
        }),
        vscode.workspace.onDidChangeTextDocument(event => {
            if (source(event.document) && event.contentChanges.length) stopCheck(event.document);
        }),
        vscode.workspace.onDidCloseTextDocument(doc => { if (source(doc)) stopCheck(doc); }),
        { dispose() {
            disposed = true;
            for (const task of [...checks.values(), ...actions]) task.stop();
            checks.clear();
            actions.clear();
        } }
    );
}

module.exports = { activate, decodeDiagnostics, utf16Column, compilerOptions };
