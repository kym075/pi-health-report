# Pi Health Report

Raspberry PiのCPU温度・メモリ使用率・ディスク使用率を記録し、ブラウザで開けるHTMLレポートを作るツールです。

- Python標準ライブラリのみ。追加パッケージ・Webサーバー・CDNは不要
- CPU温度・メモリ使用率・ディスク使用率と、取得できた場合はCPU使用率をグラフ表示
- 低電圧・スロットリング、再起動の観測区間、日別の欠測候補を表示
- HTMLは単一ファイルで、オフラインでも表示可能
- 定期計測は5分ごと。日本時間の日付でCSVを保存し、毎時、前日・当日のHTMLを更新

![架空サンプルCSVから生成したレポート](examples/screenshot.png)

## 必要環境

- Python 3.10以上、OSのタイムゾーンデータ（`Asia/Tokyo`）
- 実測・定期計測を使う場合は、Raspberry Pi OSなどのsystemd対応Linuxホスト

CSVからHTMLを生成するだけなら、Raspberry Pi本体やsystemdは不要です。

## 使い方

```bash
git clone https://github.com/kym075/pi-health-report.git
cd pi-health-report
python3 pi_health_report.py examples/sample.csv -o report.html
```

`report.html` をブラウザで開いてください。付属のCSV・HTML・スクリーンショットは**すべて架空データ**です。

自分のCSVを使う場合も、同じコマンドで入力ファイルを指定します。

```bash
python3 pi_health_report.py input.csv -o report.html
```

CSVはUTF-8で、従来の4列と診断付きの7列に対応します。日時はISO形式、温度は摂氏、使用率は0〜100です。

```csv
timestamp,cpu_temp_c,memory_percent,disk_percent
2026-01-01T00:00:00Z,47.00,42.00,30.00
```

診断付きCSVでは、上記の末尾に `throttled_flags,cpu_percent,boot_id` が付きます。取得できなかった項目は空欄です。起動IDはHTMLには表示しません。

不正な行は通常スキップします。エラーとして扱う場合は `--strict` を指定してください。その他のオプションは `python3 pi_health_report.py --help` で確認できます。

## Piで定期計測する

**Docker内ではなく、SSH接続先のPiホストで実行します。** リポジトリのディレクトリで、通常ユーザーとして次を実行してください。配置先には空白や `%` を含めないでください。

```bash
(
  set -eu
  test ! -f /.dockerenv
  test "$(id -u)" -ne 0

  python3 tools/render_systemd.py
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

設定ファイルは実行ユーザーと配置先に合わせて生成されます。有効にするタイマーは **`pi-health-collect.timer` だけ**です。

- CSV：`local-data/csv/YYYY-MM-DD.csv`
- HTML：`local-data/reports/YYYY-MM-DD.html`

ファイルの日付は日本時間、CSV内の日時はUTCです。過去のファイルは保持します。停止中の測定値は遡って補完しません。

旧形式のCSVに追記すると、そのファイルだけが7列になり、既存行の追加3列は空欄のままです。旧版ツールでは7列のCSVを読み込めません。

### 旧CSVが壊れている場合

移行できない場合は、元のCSVを上書きせずに終了します。下記の手順で停止し、該当CSVを `local-data/csv/` の外の非公開ディレクトリに退避してから再開してください。次回の計測で新しいCSVが作られます。

### 停止・再開

停止しても保存済みデータは消えません。

```bash
sudo systemctl disable --now pi-health-collect.timer
sudo systemctl stop pi-health-collect.service pi-health-report.service
```

再開：

```bash
sudo systemctl enable --now pi-health-collect.timer
```

## データの注意点

- 定期計測のCSV・HTMLと生成済みの設定は `local-data/` に保存され、Gitの対象外です。公開・共有する前に内容を確認してください。
- 実測値で `examples/` の架空サンプルを上書きしないでください。
- 稼働中の日別CSVへ、別の収集処理から同時に書き込まないでください。
- `.gitignore` は許可リスト方式です。公開ファイルを追加するときは `PUBLICATION_FILES.txt` と `.gitignore` の両方を更新してください。

## ライセンス

[MIT License](LICENSE)
