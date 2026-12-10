'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { mkdtempSync, rmSync, writeFileSync, readFileSync } = require('node:fs');
const Module = require('node:module');
const os = require('node:os');
const path = require('node:path');
const { activate, compilerOptions, decodeDiagnostics, utf16Column } = require('../extension');

test('maps compiler code points to VS Code UTF-16 indices', () => {
    assert.equal(utf16Column('a😀b', 1), 0);
    assert.equal(utf16Column('a😀b', 3), 3);
    assert.equal(utf16Column('a😀b', 10), 4);
});

test('parses diagnostics and rejects malformed entries', () => {
    assert.deepEqual(decodeDiagnostics('{"diagnostics":[]}'), []);
    assert.deepEqual(decodeDiagnostics('[{"line":2,"col":4,"message":"type"}]')[0], {
        line: 2, col: 4, message: 'type', code: undefined
    });
    for (const json of ['null', '{}', '[null]', '[{"line":0,"col":1,"message":"error"}]']) {
        assert.throws(() => decodeDiagnostics(json), /diagnostic/);
    }
});

test('invokes the bundled CLI by argument array rather than a shell', () => {
    const root = path.resolve('extension location');
    const source = path.resolve('a & b.rss');
    const call = compilerOptions(root, 'python3', ['check', source, '--json']);
    assert.deepEqual(call.argv.slice(-4), [path.join(root, 'rs.py'), 'check', source, '--json']);
    assert.equal(call.options.cwd, root);
    assert.equal(call.options.shell, false);
    assert.ok(call.options.timeout > 0 && call.options.maxBuffer > 0);
});

test('supports trust, diagnostics, compile and run through extension commands', async () => {
    const root = mkdtempSync(path.join(os.tmpdir(), 'rss-vscode-'));
    const filename = path.join(root, 'source & file.rss');
    const artifact = path.join(root, 'compiled & file.rsbc');
    const calls = [];
    const handlers = {};
    const lines = [];
    const problems = new Map();
    const active = {
        languageId: 'rs-script', uri: { scheme: 'file', toString: () => filename },
        isDirty: false, isClosed: false, fileName: filename, version: 1,
        lineCount: 1, lineAt: () => ({ text: 'a😀b' })
    };
    const disposable = { dispose() {} };
    const mock = {
        window: {
            activeTextEditor: { document: active },
            createOutputChannel: () => ({ ...disposable, appendLine: line => lines.push(line), show() {} }),
            showSaveDialog: async () => ({ scheme: 'file', fsPath: artifact }),
            showWarningMessage: msg => calls.push(msg), showInformationMessage() {},
            showErrorMessage: msg => calls.push(msg)
        },
        languages: {
            createDiagnosticCollection: () => ({
                ...disposable,
                set: (uri, values) => problems.set(uri.toString(), values),
                delete: uri => problems.delete(uri.toString())
            })
        },
        commands: {
            registerCommand(name, action) { handlers[name] = action; return disposable; }
        },
        workspace: {
            isTrusted: false,
            getConfiguration: () => ({ inspect: () => undefined }),
            onDidSaveTextDocument: () => disposable,
            onDidChangeTextDocument: () => disposable,
            onDidCloseTextDocument: () => disposable
        },
        Uri: { file: f => f },
        DiagnosticSeverity: { Error: 0 },
        Range: class { constructor(...range) { this.range = range; } },
        Diagnostic: class { constructor(range, message, severity) { Object.assign(this, { range, message, severity }); } }
    };
    const loader = Module._load;
    const context = { extensionPath: root, subscriptions: [] };
    try {
        writeFileSync(filename, 'a😀b');
        writeFileSync(path.join(root, 'rs.py'), [
            'import json, pathlib, sys',
            'action, source, *extra = sys.argv[1:]',
            "assert pathlib.Path(source).read_text(encoding='utf8') == 'a😀b'",
            "if action == 'check':",
            "    assert extra == ['--json']",
            "    print(json.dumps({'diagnostics':[{'line':1,'col':2,'message':'example error'}]}))",
            "    raise SystemExit(1)",
            "if action == 'compile':",
            "    assert extra[0] == '-o'",
            "    pathlib.Path(extra[1]).write_bytes(b'bytecode')",
            "if action == 'run': print('12')",
            ''
        ].join('\n'));
        Module._load = (request, ...rest) => request === 'vscode' ? mock : loader.call(Module, request, ...rest);
        try { activate(context); } finally { Module._load = loader; }
        await handlers['rsScript.build']();
        assert.match(calls[0], /trusted workspace/);
        mock.workspace.isTrusted = true;
        await handlers['rsScript.check']();
        assert.deepEqual(problems.get(filename)[0].range.range, [0, 1, 0, 3]);
        active.isDirty = true;
        await handlers['rsScript.run']();
        assert.ok(!lines.includes('12'));
        active.isDirty = false;
        await handlers['rsScript.build']();
        assert.equal(readFileSync(artifact, 'utf8'), 'bytecode');
        await handlers['rsScript.run']();
        assert.ok(lines.includes('12'));
    } finally {
        for (const subscription of context.subscriptions) subscription.dispose();
        rmSync(root, { recursive: true, force: true });
    }
});
