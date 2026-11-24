# Pi Health Report

Raspberry PiのCPU温度・メモリ使用率・ディスク使用率を5分ごとに記録し、JSTの日別CSVと、ブラウザで単体表示できる日別HTMLレポートを保存する小さなツールです。

- Python標準ライブラリのみ。追加のPythonパッケージ、CDN、Webサーバーは不要
- SVGグラフ3枚と最小・平均・最大、行数、最初・最後の計測時刻を表示
- HTMLはCSS・SVGを内包し、オフラインで開ける単一ファイル
- systemdのタイマーは **`pi-health-collect.timer` だけ**
- MIT License

CSVからHTMLを作るだけなら、Raspberry Pi本体やsystemdは不要です。実測値の収集・定期保存を使う場合は、SSH接続先のLinuxホストで実行します。

## 架空データですぐ試す

```bash
python3 pi_health_report.py examples/sample.csv -o report.html
```

生成された `report.html` をブラウザで開きます。サンプルは**すべて架空データ**で、実機の測定値・識別情報を含みません。

![架空サンプルCSVから生成したHTML](examples/screenshot.png)

- `examples/sample.csv`：数式で生成した288行の架空データ
- `examples/sample-report.html`：上のCSVから生成したHTML。スクリーンショットもこのHTMLを使用
- `examples/daily-sample.csv`：JSTの日別表示を説明する3行の架空データ
- `examples/daily-sample-report.html`：対象日付・タイムゾーンを表示する例

再生成：

```bash
python3 tools/generate_sample.py examples/sample.csv --rows 288
python3 pi_health_report.py examples/sample.csv -o examples/sample-report.html
python3 pi_health_report.py examples/daily-sample.csv --strict --timezone Asia/Tokyo --report-date 2026-01-02 -o examples/daily-sample-report.html
```

実測結果で `examples/` を上書きしないでください。

## 仕組み

```text
pi-health-collect.timer（JSTの毎時00/05/10…55分）
  └─ pi-health-collect.service → manage_pi_reports.py tick
       1. 排他ロックを取得
       2. CPU温度・メモリ・ディスク使用率を取得
       3. JSTの日付のCSVへ1行を安全に保存
       4. その時間帯のHTMLが未更新なら、前日・当日のCSV全体からHTMLを更新
       5. 全体の更新成功後に、その時間帯を更新済みとして記録
```

| 保存物 | 場所 | 日時の扱い |
| --- | --- | --- |
| 実測CSV | `local-data/csv/YYYY-MM-DD.csv` | ファイル名はJSTの日付。行の日時はUTCの `Z` 表記 |
| 日別HTML | `local-data/reports/YYYY-MM-DD.html` | 対象日付と `Asia/Tokyo`、`+09:00` の計測時刻を表示 |
| 更新状態・生成ユニット | `local-data/` 内 | Git除外。生成ユニットには利用者の名前・配置先が入る |

通常は**毎時00分の計測 → CSV保存成功 → 前日・当日のHTML更新**の順になります。独立したHTMLタイマーや固定の待ち時間はありません。15時のHTMLには、その日のCSVに記録された0時からその時点までの**全行**を載せます。日付変更後は前日のCSVを再読込し、最後の計測（通常23:55）まで含めて前日と同じファイル名のHTMLを更新します。過去のCSV・HTMLは削除しません。

初回・遅延起動・更新失敗後は、その時間帯が未更新なら次の計測成功後に更新します。失敗時は更新済み状態を進めません。計測失敗時にはHTML更新へ進みません。タイマーの起動予定は00秒ですが、OS負荷や生成時間による遅れはあります。

HTMLは同じ `reports/` フォルダーの一時ファイルに生成し、成功・`fsync` 後だけ置換します。生成・保存失敗時には前回のHTMLを残します。前日が失敗しても当日を処理し、逆の場合も同様です。CSVのない日はスキップし、空・不正なCSVはエラーにします。

## 動作環境・確認状況

- Raspberry Pi OSなど、systemdを使うLinuxホスト
- Python 3.10以上、OSのタイムゾーンデータ（`Asia/Tokyo`）
- 計測元：`/sys/class/thermal/thermal_zone0/temp`、`/proc/meminfo`、`shutil.disk_usage('/')`
- CI設定：GitHub ActionsでPython 3.10/3.14の自動テストを実行する構成

### 動作確認

| 項目 | 状況 |
| --- | --- |
| 5分ごとの実測・JST日別CSV保存 | 確認済み |
| 正時の計測をCSVへ保存してから、前日・当日のHTMLを更新 | 確認済み |
| Pi再起動後の定期計測・CSV保存の自動再開 | 確認済み |

タイマーを有効化した構成で、再起動後の定期計測とCSV保存の再開を実機確認しています。停止中の測定値は遡って補完しません。2日以上前の未確定CSVは、後述の `report --date` で再生成できます。

## 新規導入：SSH先のPiホストで実行

**Docker内ではなく、SSH接続先のPiホスト側で実行します。** 通常ユーザーが読み書きできる `$HOME/pi-health-report` に配置してください。

以下は、このリポジトリを `$HOME/pi-health-report` へ取得する例です。既に導入済みの場合は、新規cloneではなく「旧版からの移行」を参照してください。

```bash
(
  set -eu
  test ! -f /.dockerenv
  test "$(id -u)" -ne 0
  git clone https://github.com/kym075/pi-health-report.git "$HOME/pi-health-report"
  cd "$HOME/pi-health-report"
  python3 --version
  python3 -c "from zoneinfo import ZoneInfo; print(ZoneInfo('Asia/Tokyo'))"
  python3 -m unittest discover -s tests -q
)
```

`Asia/Tokyo` が見つからない場合は、ホスト側にOSパッケージ `tzdata` を導入してください。ホスト全体のタイムゾーンを変更する必要はありません。

### 1. 登録前の手動テスト

```bash
(
  set -eu
  test ! -f /.dockerenv
  test "$(id -u)" -ne 0
  cd "$HOME/pi-health-report"
  umask 077
  for n in 1 2 3; do
    python3 manage_pi_reports.py tick
    if [ "$n" -lt 3 ]; then sleep 5; fi
  done
  python3 manage_pi_reports.py report
  ls -l local-data/csv/ local-data/reports/
)
```

これは約5秒間隔の疎通確認です。生成HTMLを手元のPCへコピーし、ブラウザで対象日付、`Asia/Tokyo`、計測行数とグラフを確認してください。定期計測は導入後に5分間隔になります。

### 2. 利用者専用ユニットを生成・検証・登録

`systemd/*.service.in` はサービス設定のテンプレートです。次の生成コマンドが、実行ユーザーと配置先を埋め込んだ3ユニットを **Git除外の `local-data/systemd/`** に作ります。生成処理自体はサービスを登録・起動しません。

通常ユーザーで実行し、`sudo` はシステムへの配置・登録にだけ使います。配置先は空白・`%` を含まないASCIIの絶対パス、ユーザー名は英字・数字・`_`・`-` の一般的なLinuxアカウントを想定しています。root実行用の生成は拒否します。

```bash
(
  set -eu
  cd "$HOME/pi-health-report"
  test ! -f /.dockerenv
  test "$(id -u)" -ne 0
  python3 tools/render_systemd.py
  systemd-analyze calendar '*-*-* *:00/5:00 Asia/Tokyo'
  sudo systemd-analyze verify \
    local-data/systemd/pi-health-collect.service \
    local-data/systemd/pi-health-collect.timer \
    local-data/systemd/pi-health-report.service
  sudo install -m 644 \
    local-data/systemd/pi-health-collect.service \
    local-data/systemd/pi-health-collect.timer \
    local-data/systemd/pi-health-report.service \
    /etc/systemd/system/
  sudo systemctl daemon-reload
  sudo systemctl start pi-health-collect.service
  sudo systemctl enable --now pi-health-collect.timer
)
```

**有効にするタイマーは `pi-health-collect.timer` だけです。** `pi-health-report.service` は手動再生成用です。テンプレート `.service.in` を直接 `/etc/systemd/system/` にコピーしないでください。サービスはコード・ホームを読み取り専用にし、生成時のプロジェクトの `local-data/` だけを書込み可能にします。

## 旧版からの移行

### 1. ソース更新前に旧タイマー・サービスを停止

実測CSV・HTMLは保持します。新規導入ではこの節は不要です。

```bash
(
  set -eu
  test ! -f /.dockerenv
  for unit in pi-health-collect.timer pi-health-report.timer; do
    if systemctl cat "$unit" >/dev/null 2>&1; then
      sudo systemctl disable --now "$unit"
    fi
  done
  for unit in pi-health-collect.service pi-health-report.service; do
    if systemctl cat "$unit" >/dev/null 2>&1; then
      sudo systemctl stop "$unit"
    fi
  done
)
```

旧 `pi-health-report.timer` は廃止済みです。停止・無効化したままにします。

### 2. 最新ソースへ更新

Gitで導入した場合：

```bash
cd "$HOME/pi-health-report"
git pull --ff-only
```

Gitを使わずに配置した旧版では `git pull` を使わず、停止後に最新ソースを同じ配置先へコピーしてください。**実測値の入った `local-data/` は残してください。**

旧版の固定設定ソースが残っている場合に備え、以下で旧ファイルだけを取り除きます。実測データや `/etc/` のユニットは削除しません。

```bash
(
  set -eu
  cd "$HOME/pi-health-report"
  rm -f systemd/pi-health-report.timer \
    systemd/pi-health-collect.service systemd/pi-health-report.service
  python3 -m unittest discover -s tests -q
  python3 manage_pi_reports.py tick
  python3 manage_pi_reports.py report
)
```

続けて「利用者専用ユニットを生成・検証・登録」を実行してください。配置先や実行ユーザーを変えた場合も必ず再生成・再配置します。旧版の独立HTMLタイマーを再有効化しないでください。

## 動作確認・ログ・停止

```bash
systemctl is-enabled pi-health-collect.timer
systemctl list-timers --all 'pi-health-*'
systemctl status pi-health-collect.timer --no-pager
systemctl show pi-health-collect.service -p Result -p ExecMainStatus
sudo journalctl -u pi-health-collect.service --since today --no-pager
```

定期計測と毎時HTML更新は、どちらも `pi-health-collect.service` のログに出ます。oneshotサービスが正常終了後に `inactive (dead)` になるのは正常です。タイマーの次回実行、`Result=success`、`ExecMainStatus=0`、5分ごとのCSV追記、正時サンプルを含むHTMLを確認してください。

再起動後の定期計測とCSV追記の自動再開は実機確認済みです。導入環境ごとに、再起動後も同じコマンドとCSVの新しい行で自動再開を確認してください。生ログを公開リポジトリに保存しないでください。

停止（保存データは消しません）：

```bash
sudo systemctl disable --now pi-health-collect.timer
sudo systemctl stop pi-health-collect.service pi-health-report.service
```

再開：

```bash
sudo systemctl enable --now pi-health-collect.timer
```

任意の日付を手動再生成：

```bash
cd "$HOME/pi-health-report"
python3 manage_pi_reports.py report --date 2026-01-02
```

## CSV形式・単発CLI

UTF-8（BOM可）。ヘッダー・列順は固定です。

```csv
timestamp,cpu_temp_c,memory_percent,disk_percent
2026-01-01T00:00:00Z,47.00,42.00,30.00
```

- 日時：収集時はUTC・秒単位。レポート入力はISO形式、タイムゾーン省略時はUTC
- 温度：摂氏。センサーのミリ度を1000で割る。形式検証範囲は-273.15〜1000（安全温度の基準ではない）
- メモリ：`(MemTotal - MemAvailable) / MemTotal * 100`
- ディスク：既定はPiホストの `/` の `used / total * 100`。予約領域の扱いにより `df` の率と異なる場合がある
- 数値は有限数、使用率は0〜100。収集時は小数点以下2桁

単発の手動収集（このコマンド自体はタイマーを登録しません）：

```bash
umask 077
mkdir -p local-data
python3 collect_pi_metrics.py local-data/manual.csv
python3 pi_health_report.py local-data/manual.csv --strict -o local-data/manual.html
```

新規・空CSVにはヘッダーを付け、既存CSVへは重複させません。取得不能値を0や架空値で埋めず、原因付きエラーで終了します。全指標の検証後に一時ファイルへ書き、置換前に失敗すれば既存CSVを変更しません。管理スクリプトが保存するCSV/HTMLは所有者だけが読み書き可能です。直接レポートCLIを使う場合は上記の `umask 077` を適用してください。親ディレクトリは事前作成が必要です。

レポートCLIは通常、不正行を除外して件数を報告します。`--strict` は最初の不正行で失敗します。ヘッダー不一致・空データ・CSV構文エラーは失敗です。成功は終了コード0、処理エラーは2。平均は行単位の算術平均です。同じ日時の行は残します。

## テスト・性能

```bash
python3 -m unittest discover -s tests -v
```

自動テストは架空のセンサーファイル・モックで実行し、Piがなくても動きます。正常・空・不正CSV、JSTの日付切替、全行描画、前日の最終計測、排他ロック、計測からHTML更新への順序、失敗時のファイル保持、更新状態の再試行、汎用ユニット生成を検証します。

現行レポートCLIの10万行ベンチマークを `benchmarks/100k.json` に保存しています。2026-11-24にLinux/aarch64・Python 3.14.9のDocker環境で、架空100,000行を3回処理し、中央値は3.957604秒、HTMLサイズは4,086,136 bytesでした。CLIの起動・CSV読込と検証・ソート・全行のSVG生成・HTML保存を含み、データ生成・ブラウザ描画時間は含みません。実行環境や負荷で変わる参考値で、Piホスト上の処理時間を保証するものではありません。

手元で再測定するときは、付属の参考記録を上書きせず、非公開ディレクトリへ保存できます。

```bash
mkdir -p local-data
python3 tools/benchmark.py --rows 100000 --runs 3 --output local-data/benchmark.json
```

## 制限

- 全行をメモリとSVGに保持。ズーム・ツールチップ・欠測判定はない
- 日別CSVは安全な置換のため毎回読み直す。無制限に大きいログ向けではない
- 直接の `pi_health_report.py` 出力は非アトミック。管理スクリプト経由の日別HTMLは旧ファイルを保護
- 単発の旧収集CLIを、稼働中の日別CSVへ並行実行しない。管理スクリプトは共通ロックを使う
- 原子的な置換は、電源断の全状況に対する永続性保証ではない
- systemdユニットは導入先で `systemd-analyze verify` による検証が必要

## データの取り扱い

実測CSV・HTML、生成済みのホスト用ユニット、更新状態は `local-data/` に保存します。このディレクトリはGitの対象外です。公開デモとして用意した `examples/` はすべて架空データです。

HTMLには計測日時・測定値が含まれます。ほかの人に共有する前に内容を確認してください。実測データやログ、ホスト用設定、認証情報をリポジトリへ追加しないでください。

このツールはIP・ホスト名・認証情報を収集しません。導入手順で扱うのは本ツールのsystemdユニットだけで、Pi-hole・Tailscale・Dockerの設定変更は不要です。

### 公開対象とファイル追加

公開するファイルは `PUBLICATION_FILES.txt` に列挙しています。CLI・テスト・汎用systemdテンプレート・架空サンプル・性能の参考記録・ドキュメントが対象です。

`.gitignore` は**許可リスト方式**です。列挙した公開ファイル以外は、実測データやローカル設定だけでなく、新しく作った未確認ファイルも既定でGit対象外になります。公開するソースやテストを追加するときは、`PUBLICATION_FILES.txt` と `.gitignore` の両方を更新してください。

この仕組みはファイルの中身を検査するものではありません。公開対象へ秘密情報を書いたり、実測データで架空サンプルを上書きしたりしないでください。また、ignore設定は既に追跡済みのファイルやコミット履歴を消しません。公開前にはステージング内容と履歴も確認してください。

## 主なファイル

| ファイル | 役割 |
| --- | --- |
| `collect_pi_metrics.py` | 1回分の取得とCSV保存 |
| `manage_pi_reports.py` | JST日別保存・順序制御・毎時HTML更新 |
| `pi_health_report.py` | CSVから単体HTMLを生成 |
| `systemd/*.service.in` | 個人情報を含まないサービステンプレート |
| `systemd/pi-health-collect.timer` | 唯一の自動実行タイマー |
| `tools/render_systemd.py` | 利用者専用ユニットをGit除外領域へ生成 |
| `tools/generate_sample.py` | 架空CSV生成 |
| `tests/` | ハードウェア不要の自動テスト |

参考仕様：[Linux thermal](https://kernel.org/doc/Documentation/ABI/testing/sysfs-class-thermal)、[Linux /proc](https://docs.kernel.org/filesystems/proc.html)、[Python disk_usage](https://docs.python.org/3/library/shutil.html#shutil.disk_usage)、[systemd.timer](https://www.freedesktop.org/software/systemd/man/latest/systemd.timer.html)。
