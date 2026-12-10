# RS-Script

RS-Script は、型を明示して書く、コンパイル方式のスクリプト言語です。この版は **0.1.0-alpha.1**。言語バージョンは `0.1.0` です。構文とバイトコード形式は今後のアルファ版で変わる可能性があります。今は手元で試すための版であり、実運用や信頼できないプログラムの隔離実行は対象外です。

## まず動かす

Python 3.10 以上が必要です。外部 Python パッケージは不要です。Windows で `python` が通らなければ `py -3`、macOS/Linux なら `python3` に置き換えてください。

```text
python rs.py check examples/counter.rss
python rs.py compile examples/counter.rss -o counter.rsbc
python rs.py run counter.rsbc
python rs.py run examples/counter.rss
```

最後のコマンドも内部でコンパイルし、同じ VM で実行します。`.rss` はソース、`.rsbc` はコンパイル結果です。

## VS Code

1. リリースの `.vsix` を VS Code の「拡張機能: VSIX からのインストール」で入れます。
2. 自分が信頼できるフォルダを開き、`.rss` を開きます。Python が複数ある場合は、拡張設定で実行ファイルを指定できます。
3. コマンドパレットから `RS Script: Check Active File`、`RS Script: Compile Active File`、`RS Script: Run Active File` を選びます。保存時の診断は「問題」に表示されます。

## 資料

- [言語仕様 0.1.0](docs/SPEC.md) — アルファで使える構文・型・実行規則
- [デベロッパーリファレンス](docs/DEVELOPER.md) — CLI、エディタ連携、バイトコード、試験
- [変更履歴](CHANGELOG.md)
