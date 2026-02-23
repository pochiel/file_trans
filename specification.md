TCPを使用して、ファイルを転送するミニマルなアプリを作りたい。

# 概要
* Symmetric NAT の向こう側にいるノードと大きなファイルの送受信を行うアプリケーション。
* エンドtoエンド１対１通信を行うことを前提とする。

# ロードマップ
* V0.1 評価版：プロトコルの基礎設計と効果確認のための版 **[完了]**
* V1.0 正式版：UI の整備、ファイル一覧交換機能の追加
* V2.0 ：ファイル転送時の暗号化、中断・再開可能なダウンロード

---

# V0.1 要求機能定義 [完了]

V0.1 の仕様は変更しない。実装済み。

---

# V1.0 要求機能定義

## 変更概要
* プロトコルバージョンを `0x00.0x01` → `0x01.0x00` に更新。
* セッション確立後、双方が自動的にファイル一覧を交換する機能を追加。
* GUI を刷新し、ファイル一覧表示とそこからのダウンロードを可能にする。
* share / recv フォルダのデフォルトパスを変更する。

## アプリケーションのセットアップと起動
* V0.1 から変更なし。

## プロトコル

### 基本原則
V0.1 から変更なし。

### メッセージヘッダ (8バイト固定)
V0.1 から変更なし。

| Offset | Size | Field | Description |
|--------|------|-------|-------------|
| 0x00 | 1B | Major Version | プロトコルメジャーバージョン (V1.0 では `0x01`) |
| 0x01 | 1B | Minor Version | プロトコルマイナーバージョン (V1.0 では `0x00`) |
| 0x02-0x03 | 2B | Command | コマンドコード (big-endian) |
| 0x04-0x07 | 4B | Payload Length | 後続する payload のバイト数 (big-endian, uint32) |

### コマンド一覧

| Code | Name | Direction | Payload | Description |
|------|------|-----------|---------|-------------|
| 0x0000 | Hello | master → slave | なし | セッション開始。TCP接続後、最初に master が送信する |
| 0x0001 | Bye | どちらからでも | なし | セッション終了。送信後、TCP接続を切断する |
| 0x0002 | HelloAck | slave → master | なし | Hello への応答。プロトコルバージョンが一致した場合に返す |
| 0x0010 | FileOffer | どちらからでも | FileOffer payload | ファイル送信の申し出 |
| 0x0011 | FileAccept | FileOffer受信側 | なし | ファイル送信の許可 |
| 0x0012 | FileReject | FileOffer受信側 | なし | ファイル送信の拒否 (転送中等) |
| 0x0013 | FileData | FileOffer送信側 | FileData payload | ファイルデータチャンク |
| 0x0014 | FileComplete | FileOffer送信側 | SHA-256 hash (32B) | ファイル送信完了通知 |
| 0x0015 | FileVerifyOK | FileOffer受信側 | なし | SHA-256 検証成功 |
| 0x0016 | FileVerifyNG | FileOffer受信側 | なし | SHA-256 検証失敗 |
| 0x0020 | FileRequest | どちらからでも | FileRequest payload | ファイル要求 |
| 0x0030 | HeartBeat | master → slave | なし | 生存確認 |
| 0x0031 | HeartBeatAck | slave → master | なし | HeartBeat への応答 |
| 0x0040 | FileListRequest | どちらからでも | なし | 相手の共有ファイル一覧を要求する |
| 0x0041 | FileListResponse | どちらからでも | FileListResponse payload | 自分の共有ファイル一覧を返す |

### セッション確立シーケンス（V1.0）

```
master                          slave
  |                               |  (slave は指定ポートで listen)
  |--- TCP SYN ------------------>|
  |<-- TCP SYN-ACK ---------------|
  |--- TCP ACK ------------------>|  (TCP 3-way handshake 完了)
  |                               |
  |--- Hello -------------------->|
  |<-- HelloAck ------------------|  (セッション確立)
  |                               |
  |--- FileListResponse --------->|  (自分の share dir 一覧を送信)
  |<-- FileListResponse ----------|  (相手の share dir 一覧を受信)
  |                               |
  |--- HeartBeat ---------------->|  (以降、30秒間隔で定期送信)
  |<-- HeartBeatAck --------------|
  |          ...                  |
```

* HelloAck を送受信した直後、双方が同時に `FileListResponse`（path="" のルート一覧）を送信し、共有ファイル一覧を交換する。
* 一方が先に受信しても問題ない（非同期で受け取る）。
* `FileListRequest`（path 指定あり）を送信すると、相手は指定パスの一覧を `FileListResponse` で返す（ナビゲーション・手動更新用）。

### HeartBeat
V0.1 から変更なし。

### FileOffer payload
V0.1 から変更なし。

### FileData payload
V0.1 から変更なし。

### FileComplete payload
V0.1 から変更なし。

### FileRequest payload
V0.1 から変更なし。

### FileListResponse payload

```
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|          File Count (2B)      |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
以下、File Count 件分繰り返し:
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|      Filename Length (2B)     |     Filename (UTF-8, 可変長)   |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+                               +
|                          ...                                  |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                                                               |
+                       File Size (8B)                          +
|                                                               |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
```

| Field | Size | Description |
|-------|------|-------------|
| File Count | 2B | ファイル数 (uint16, big-endian) |
| Filename Length | 2B | ファイル名のバイト数 (uint16, big-endian) |
| Filename | 可変 | ファイル名 (UTF-8) |
| File Size | 8B | ファイルサイズ (uint64, big-endian) |

* share dir 直下のファイルのみ列挙する。サブディレクトリは対象外。
* share dir が空の場合は File Count = 0 の FileListResponse を送信する。

### ファイル送信シーケンス
V0.1 から変更なし。

### ファイル要求シーケンス
V0.1 から変更なし。

### FileListRequest payload

| Field | Size | Description |
|-------|------|-------------|
| Path Length | 2B | パス文字列のバイト数 (uint16, big-endian)。ルートの場合は 0 |
| Path | 可変 | share dir からの相対パス (UTF-8, `/` 区切り)。ルートは空文字列 |

* 例: ルート一覧要求 → Path Length = 0
* 例: サブディレクトリ一覧要求 → Path = `"sub_dir1"`

### FileListResponse payload

```
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|          Entry Count (2B)     |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
以下、Entry Count 件分繰り返し:
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
| Type (1B) |  Filename Length (2B)  |  Filename (UTF-8, 可変長) |
+-----------+------------------------+                           +
|                          ...                                  |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
|                                                               |
+                       File Size (8B)                          +
|                                                               |
+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+-+
```

| Field | Size | Description |
|-------|------|-------------|
| Entry Count | 2B | エントリ数 (uint16, big-endian) |
| Type | 1B | `0x00` = ファイル, `0x01` = ディレクトリ |
| Filename Length | 2B | ファイル名のバイト数 (uint16, big-endian) |
| Filename | 可変 | ファイル名のみ（パスなし, UTF-8） |
| File Size | 8B | ファイルサイズ (uint64, big-endian)。ディレクトリの場合は 0 |

* レスポンスには `".."` エントリは含めない。ナビゲーション用の `..` はクライアント側の GUI が管理する。
* 列挙対象は指定パスの直下のみ。再帰的列挙は行わない。

### ファイル一覧更新シーケンス

```
要求側 (表示している現在パス = "sub_dir1")    相手側
  |                                              |
  |--- FileListRequest (path="sub_dir1") ------->|
  |<-- FileListResponse (sub_dir1 の内容) -------|
  |                                              |
```

* セッション確立直後の自動交換は path = "" (ルート) で行う。
* ディレクトリをダブルクリックしたとき、クライアントは現在パスを更新し、新しいパスで FileListRequest を送信する。
* `..` に戻るときは、現在パスの親パスを計算して FileListRequest を送信する。

### GUI ファイルナビゲーション仕様

* ファイルリストには現在のパス（ルートからの相対）をヘッダに表示する。
  * ルート: `./`
  * サブディレクトリ: `./sub_dir1/`
* ルート以外のとき、リストの先頭に `..` エントリを表示する。`..` のダブルクリックで親ディレクトリに戻る。
* ファイルとディレクトリはアイコンや `[DIR]` マーク等で視覚的に区別する。
* ディレクトリのダブルクリック → FileListRequest (パスを更新)
* ファイルのダブルクリック → FileRequest (現在パス + ファイル名の相対パスで送信)
  * 例: 現在パスが `sub_dir1` でファイルが `sub_file1.txt` → FileRequest で `sub_dir1/sub_file1.txt` を送信

### セキュリティ: パストラバーサル対策
* FileListRequest および FileRequest を受信した側は、指定パスを share dir と結合した後、解決済みの絶対パスが share dir 内に収まっているか検証する。
* `..` を含む相対パスや、`/` で始まる絶対パスは拒否し、ログに記録する。

### エラーハンドリング
V0.1 の内容に加え、下記を追加する。
* share dir が存在しない、またはアクセスできない場合、Entry Count = 0 の FileListResponse を送信し、ログに記録する。
* 指定パスが share dir 内に存在しない場合、Entry Count = 0 の FileListResponse を返す。
* FileListResponse 受信中に接続が切れた場合、一覧表示をクリアする。

## アプリケーション本体の要求仕様
* V0.1 の機能をすべて維持する。
* テストモード (CLI) は V0.1 から変更なし。

### デフォルトディレクトリ
* share dir のデフォルト: アプリケーション起動ディレクトリ直下の `share/`
* recv dir のデフォルト: アプリケーション起動ディレクトリ直下の `recv/`
* 起動時に上記フォルダが存在しない場合は自動作成する。

## アプリケーションのフロントエンド（V1.0）

V1.0 では GUI を全面的に刷新する。デザインの詳細は設計者に一任するが、下記の要件を満たすこと。

### レイアウト要件

```
+--------------------------------------------------+
|  Connection                                      |
|  [Target IP: ___________] [Port: 5000]           |
|  [Connect(Master)] [Listen(Slave)] [Disconnect]  |
|  Status: Disconnected                            |
+--------------------------------------------------+
|  Remote File List             | Local Share Dir  |
|  +--------------------------+ | [パス表示        ]|
|  | ファイル名    | サイズ   | | [Browse]          |
|  | example.zip  | 1.2 MB   | |                  |
|  | photo.jpg    | 3.4 MB   | | Recv Dir         |
|  | ...          | ...      | | [パス表示        ]|
|  +--------------------------+ | [Browse]          |
|  [Refresh] [Download]        |                  |
+--------------------------------------------------+
|  Send File                                       |
|  [ファイルを選択して送信] [Send File]             |
+--------------------------------------------------+
|  Progress: [===========     ] 68%  1.2MB/1.8MB  |
+--------------------------------------------------+
|  Log                                             |
|  12:34:56 [INFO] Session established ...         |
|  ...                                             |
+--------------------------------------------------+
```

### 機能要件

* **Remote File List**（左ペイン）
  * セッション確立後、相手の share dir のファイル一覧を自動表示する。
  * ファイル名・サイズの2カラム表示。
  * **Refresh** ボタン：FileListRequest を送信して一覧を更新する。
  * **Download** ボタン：選択中のファイルに対して FileRequest を発行して recv dir に保存する。
  * ファイルをダブルクリックしても Download と同等の動作をする。
* **Local Share Dir / Recv Dir**（右ペイン）
  * 現在設定されている share / recv ディレクトリのパスを表示する。
  * Browse ボタンでディレクトリを変更できる。
  * share dir を変更した場合、FileListResponse を再送して相手の一覧を更新する。
* **Send File**
  * ファイル選択ダイアログでファイルを選択し、相手に送信する（FileOffer）。
* **Progress**
  * ファイル転送中のプログレスバーとバイト数 / 割合を表示する。
* **Log**
  * セッションイベント・転送結果・エラーをタイムスタンプ付きで表示する。
* **ポート番号**
  * V1.0 でも GUI 上は固定値 5000 とする。変更する場合は CLI オプション `-p` を使用する。
