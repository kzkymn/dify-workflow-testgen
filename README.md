# Dify ワークフロー テスト生成ツール

Dify(1.11.1、セルフホスト)のワークフローを、テストケースの Excel から pytest で単体テストするためのツールです。
テストの実行時は Dify の公開 API だけを使い、判定に LLM は使いません。

ここには使い方の流れだけを書きます。細かい決まりや、ここに書いていないことは、仕様書 [docs/SPEC.md](docs/SPEC.md) を見てください(各手順に該当する章を書いてあります)。

## 1. 導入

Windows で、プロジェクト直下(`dify_test/`)で実行します。Python 3.14.11 と uv を使います(仕様書 2章)。

```
python -m uv venv --python 3.14.11 .venv
python -m uv pip install --python .venv/Scripts/python.exe -r requirements.txt
```

以降のコマンドの `python` / `pytest` は、この仮想環境のもの(`.venv/Scripts/python`、`.venv/Scripts/python -m pytest`)を使います。

## 2. フロー一覧(CSV)と .env を書く

**`input/flows.csv`**:テストしたいフローを1行に1つ書きます(仕様書 3章)。

```csv
name,develop_url,api_key_env,dsl_file
flow1,http://localhost/app/xxxx-xxxx/develop,DIFY_FLOW_1_API_KEY,
```

| 列 | 書くこと |
|---|---|
| `name` | フローの名前。生成するファイル名に使う。英字は小文字だけ、Python の名前として使えるもの(日本語可) |
| `develop_url` | Dify 管理画面で、そのアプリの「API アクセス」ページを開いたときの URL |
| `api_key_env` | そのアプリの API キーを入れる環境変数の名前(好きな名前でよい) |
| `dsl_file` | 任意。管理画面から DSL を取れなかったときに使う DSL ファイル(`input/` から見たパス) |

**`.env`**(プロジェクト直下):管理画面のログイン情報と API キーを書きます(仕様書 4章)。パスワードと API キーが入るので、外に出さないでください(git には入りません)。

```
DIFY_CONSOLE_EMAIL=you@example.com
DIFY_CONSOLE_PASSWORD=xxxxxxxx
DIFY_FLOW_1_API_KEY=app-xxxxxxxxxxxxxxxx
```

API キーは、Dify 管理画面のアプリの「API アクセス」ページで作れます。

## 3. テストのコードとテストケースの Excel を作る

**テストのコードを生成する**(仕様書 5章・6章):

```
python generate.py            # flows.csv の全フロー
python generate.py flow1      # 一部のフローだけ(name で指定)
```

Dify の管理画面からフローの定義(DSL)を取ってきて、`flow_tests/` の下にテストのコードと、テストケースのテンプレート `flow_tests/testcases/flow1/_template.xlsx` を作ります。フローを直したら、もう一度実行してください(テンプレートなどは上書きされ、書いたテストケースは上書きされません。仕様書 6.2節)。

**テストケースの Excel を作る**(仕様書 6.1節・7章):

1. `_template.xlsx` を同じフォルダにコピーし、`_` で始まらない名前を付けます(例:`正常系.xlsx`、`異常系.xlsx`。名前も数も自由)。
2. シート「テストケース」の記入例の行を書き換え、1行に1ケースずつ書きます。入力項目の名前や型は、シート「書き方」に載っています。

| 列 | 書くこと |
|---|---|
| No. | ケースの番号 |
| 入力 | フローへの入力(例:`input_1: 東京`) |
| 説明 | このケースで確かめたいこと |
| タイムアウト(秒) | 任意。このケースだけ待つ秒数を変える |
| 自動確認事項 | ツールが自動で判定する期待(例:下の YAML)。書き方は仕様書 7.2節 |
| 手動確認事項 | 人が見て判断すること。1行に1つ |

```yaml
- target: run_status
  equals: succeeded
- target: outputs.output_1
  contains: 受付番号
```

書いた例:[`docs/examples/testcase/正常系.xlsx`](docs/examples/testcase/正常系.xlsx)、[`docs/examples/testcase/異常系.xlsx`](docs/examples/testcase/異常系.xlsx)(入力項目 `q` と `doc` のフロー `flow1` 向け。正常系の 2 が使う `files/a.pdf` は入れていません)。

## 4. テストを実行する

```
pytest                                   # 全フロー
pytest flow_tests/tests/test_flow1.py    # 1つのフローだけ
pytest -k 異常系                          # あるテストケースの Excel のケースだけ
pytest --coverage                        # ノードと分岐のカバレージも取る
```

ほかの使い方は仕様書 9章、カバレージは 10章を見てください。

## 5. 結果を確かめる

実行が終わると、画面に件数の要約が出て、結果が `flow_tests/reports/<実行日時>/` に出力されます(仕様書 8章)。

- `<フロー名>.xlsx`:テスト結果の Excel。
  - シート「テストケース」:書いたケースの左に並べて、Dify の応答と、テスト結果(`passed` / `failed` / `error`)、その理由が入ります。
  - 「最終確認」列:手動確認事項がないケースはツールが ○ / × を入れます。手動確認事項があるケースは空欄なので、人が確かめて ○ / × を入れてください(仕様書 8.2節)。
  - シート「実行情報」:実行日時、フロー、呼び出し方など。`--coverage` のときはカバレージの割合も入り、シート「カバレージ詳細」が付きます。
- `<フロー名>.log`:全ケースの応答の全文(Excel のセルに入りきらないものはこちら)。

テスト結果の Excel の例:[`docs/examples/report/結果_flow1.xlsx`](docs/examples/report/結果_flow1.xlsx)(上の 2 つのテストケースの Excel を `pytest --coverage` で実行したもの。相手は生成プログラムのテストで使う偽の Dify)。

一部のケースだけやり直したいときは、結果の Excel でやり直す行だけ残して保存し、`pytest --cases <その Excel>` で実行します(仕様書 8.6節)。
