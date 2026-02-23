# file_trans

Symmetric NAT 越えを想定した、1対1 TCP ファイル転送ツール。

## 動作要件

- Python 3.10 以上（tcl/tk and IDLE オプション込みでインストールすること）
- Windows 10 / 11

## ネットワーク前提

| ノード | 役割 | 必要な設定 |
|---|---|---|
| **slave** (待ち受け側) | ポートフォワーディング設定済みのPC | ルータでポート 5000 → このPCに転送 |
| **master** (接続側) | Symmetric NAT 内のPC | 特別な設定不要 |

TCP コネクションは常に **master → slave** の方向で確立する。

## インストールと起動

```
start.bat をダブルクリック
```

初回起動時に自動で仮想環境を作成し、依存パッケージをインストールする。

## 使い方（GUI）

### 接続

1. **slave 側**: `Listen (Slave)` ボタンをクリックして接続を待つ
2. **master 側**: Target IP にslaveのグローバルIPを入力し `Connect (Master)` をクリック
3. 両側のログに `Session established` が表示されれば接続完了

> **Note**: slave のグローバルIPが変わる（動的IP）場合は毎回確認が必要。
> Duck DNS などの DDNS サービスと組み合わせると固定ホスト名で接続できる。

### ファイル送信（送りたい側 → 受け取り側）

1. 受け取り側で **Recv dir** に保存先フォルダを設定
2. 送りたい側で **Send File** をクリックし、送信するファイルを選択
3. プログレスバーで転送進捗を確認
4. `Transfer complete` が表示されれば完了（SHA-256 検証済み）

### ファイル要求（受け取りたい側 → 送り側）

1. 送り側で **Share dir** に共有フォルダを設定
2. 受け取り側で **Recv dir** に保存先フォルダを設定
3. 受け取りたい側で **Request File** をクリックし、ファイル名を入力（または参照ボタンで選択）
4. 送り側の Share dir 内に同名ファイルがあれば自動的に転送が開始される

### 切断

どちらか一方が **Disconnect** をクリック。

### テストツール

| ボタン | 機能 |
|---|---|
| TCP Connect Test | 指定IPへの生TCP接続疎通確認 |
| Detect NAT Type | 自分のNATタイプを STUN で判定 |

## コマンドラインオプション

```
python main.py                     # GUI モードで起動（デフォルト）
python main.py --mode test         # CLI テストモードで起動
python main.py -p 5001             # ポート番号を変更して起動
```

## ファイル構成

```
file_trans/
├── main.py            # エントリポイント
├── cli.py             # CLI インターフェース（テストモード含む）
├── gui.py             # tkinter GUI フロントエンド
├── connection.py      # TCP セッション管理・HeartBeat
├── transfer.py        # ファイル転送ロジック
├── protocol.py        # プロトコル定義（ヘッダ・コマンド・payload）
├── requirements.txt   # 依存パッケージ
├── start.bat          # 起動スクリプト（仮想環境自動作成）
├── specification.md   # プロトコル仕様書
└── test_local.py      # ローカル結合テスト
```

## ロードマップ

| バージョン | 内容 |
|---|---|
| **V0.1** (現在) | プロトコル基礎設計・評価版 |
| V1.0 | 正式版：単純なファイル送受信 |
| V2.0 | ファイル一覧取得・転送暗号化・中断再開 |
