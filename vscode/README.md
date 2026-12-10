# RS Script for VS Code (Alpha)

For the RS-Script **v0.1.0-alpha.1** release. This desktop extension adds syntax highlighting, comment shortcuts, compiler diagnostics, and check/compile/run commands for `.rss` source files. It bundles the RS compiler and runtime, but not Python.

## Install and try it

1. Install VS Code 1.85+ and Python 3.10+. Make sure `python` works from a terminal on Windows, or `python3` on macOS/Linux. If it does not, set **RS Script: Python Path** in VS Code **User Settings** to the absolute executable path.
2. In VS Code, open Extensions → **…** → **Install from VSIX…** and select the release's VSIX. Alternatively: `code --install-extension rs-script-vscode-0.1.0-alpha.1.vsix`.
3. Open a local `.rss` file in a workspace you trust. Save the file, then try **RS Script: Check Active File**, **RS Script: Compile Active File**, or **RS Script: Run Active File** from the Command Palette.

**Check** displays compiler diagnostics in Problems and on the source line. Saving a file triggers a check by default; disable this with `rsScript.checkOnSave`. **Compile** asks where to write `.rsbc`; **Run** executes the saved source and displays output in **Output → RS Script**. The extension never automatically runs source.

Restricted Mode still supports syntax highlighting, but blocks all compiler commands and automatic checks. This alpha does not yet provide completion, debugging, unsaved-buffer diagnostics, or VS Code for the Web support.

## Build a VSIX from source

At the repository root, run:

```sh
python3 vscode/scripts/package_vsix.py --root . --out dist/rs-script-vscode-0.1.0-alpha.1.vsix
```

Use `python` instead of `python3` if appropriate. No npm installation or network access is needed. Run the extension unit tests with `node --test vscode/test/*.test.js`. For VS Code's Restricted Mode behavior see the [Workspace Trust extension guide](https://code.visualstudio.com/api/extension-guides/workspace-trust).
