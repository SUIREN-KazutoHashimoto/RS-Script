# RS-Script デベロッパーリファレンス

対象: パッケージ 0.1.0-alpha.1、言語仕様 0.1.0。エディタ統合、ビルド、テストの手順。

## コマンドライン

| コマンド | 動作 |
|---|---|
| `python rs.py check app.rss` | 解析と静的型検査。ソースは実行しない。 |
| `python rs.py check app.rss --json` | エディタ連携向けのJSON診断。 |
| `python rs.py compile app.rss -o app.rsbc` | 解析・型検査後にバイトコードを生成。 |
| `python rs.py run app.rss` | メモリ上でコンパイルし、VMで実行。 |
| `python rs.py run app.rsbc` | バイトコードを読み込み、同じVMで実行。 |

チェックの機械可読診断は `{"diagnostics":[{"line":1,"col":1,"message":"…"}]}`。行・列は1始まり、列は Unicode コードポイントを数える。成功時は空配列。終了コードは成功 0、言語処理エラー 1、引数の使い方のエラー 2。実行結果と診断は、用途に合わせて分離して扱う。

別の出力先を指定する場合は `-o` を使う。省略時は入力と同じ場所、同じ名前で拡張子を `.rsbc` に変える。ソースや既存の無関係なファイルをコンパイル結果で上書きしない。バンドル内の `rs.py --version` で、製品・言語・バイトコードの各バージョンを確認できる。

## 開発時の確認

```text
python -m unittest discover -s tests -v
python rs.py compile examples/counter.rss -o counter.rsbc
python rs.py run counter.rsbc
```

`counter.rss` は同じクラスインスタンスを一方に値渡し、もう一方に参照渡しする。クローンだけを +100、元を +1 し、最後の出力は `42`。ソース入力とバイトコード入力で同じ出力を確認する。`examples/types.rss` では、型の異なる列を持つリストの反復、メソッド、日時のUTC正規化も試せる。

```text
node --test vscode/test/extension.test.js
python -m unittest discover -s vscode/test -v
```

Node.js は VS Code 拡張のテストにのみ使う。コンパイラや VSIX のビルドには不要。

## コンパイラとVM

ソースを字句・構文解析し、文・クラス・関数の型を検査してから、スタックVM上の命令列へ変換する。VMは値、変数スロット、呼び出し、分岐を扱う。実行方式を二重に保守しないため、ソースから実行するときも同じ命令列を使う。`.rsbc` はバージョン付きのヘッダーと、命令表・クラスのフィールド表・関数表を格納した JSON ペイロードで構成する。ソースの構文木をそのまま実行する形式ではない。未知のバージョンや不正な構造は拒否する。この形式は公開APIでも安定した交換形式でもなく、第三者のバイトコードの安全性を保証するものではない。

## VS Codeと配布

VSIXをインストール後、信頼済みのフォルダで `.rss` を開く。拡張はRS-ScriptのCLIを子プロセスとして使うため、Python 3.10以上が必要。ソースを開くだけでプログラムが実行されることはない。手動で `RS Script: Run Active File` を選んだときのみ実行する。標準出力とエラーは出力パネルの「RS Script」に表示される。Pythonの場所を指定するときは、ユーザー設定 `rsScript.pythonPath` に絶対パスを書く。ワークスペースの設定ではPython実行ファイルを上書きできない。VSIXはGitHubで配布し、Marketplaceには登録しない。

```text
python scripts/package.py
```

`dist/` に利用者向けZIP、VSIX、SHA-256一覧を生成する。リリース時にはCIでテストを通したリビジョンをプレリリースにする。パッケージ名とタグには `alpha` が入り、言語ヘッダーは `rs 0.1.0`。
