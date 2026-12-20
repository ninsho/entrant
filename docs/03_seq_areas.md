# 領域（areas）のシーケンス

`inner.pj` が持つ領域のAPI。認証の流れは[01_seq_inner.pj.md](01_seq_inner.pj.md)、領域に付ける pin は[02_seq_outer.pj.md](02_seq_outer.pj.md)のとおり。

領域は**テナントとユーザーの2軸**を持つ。「どのテナントのものか」と「誰が作ったか」を別に記録し、**読みはテナント単位、書き換えは本人単位**で扱う。

- すべて認証必須。確認項目は[01_seq_inner.pj.md](01_seq_inner.pj.md#認証必須apiでの確認項目)の1〜6のとおりで、テナントIDの一致までここで確認済みになる。
- テナントIDと作成者は実行者（検証済みトークン）から決める。入力に混ぜても無視する。
- 更新系（作成・削除）は `Origin` を検査し、許可一覧になければ本処理の前に403を返す。

## 作成

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant A as inner.pj
    participant M as MongoDB

    U->>V: 領域の名前を入力して送信
    V->>A: POST /api/areas（Cookieを送信）
    A->>A: Origin を検証
    A->>A: JWTを検証し、実行者とテナントを確定
    A->>A: 入力を検証（名前1〜200字。前後の空白は除去）
    A->>M: areas へ登録（UUID・テナントID・ユーザーID・名前・作成日時）
    M-->>A: 登録完了
    A-->>V: 201 領域＋作成者のログイン名
    V-->>U: 作成した領域を表示
```

- 作成日時はMongoDBの保存精度に合わせてミリ秒へ丸める。丸めないと、作成応答とあとの取得応答で時刻の見え方がずれる。
- ログイン名は応答のために添えるだけで、`areas` には保存しない。参照するのは実行者自身の情報なので、追加の問い合わせは発生しない。

## 一覧

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant A as inner.pj
    participant M as MongoDB

    U->>V: 一覧を開く
    V->>A: GET /api/areas?limit=20&offset=0（Cookieを送信）
    A->>A: JWTを検証し、実行者とテナントを確定
    A->>M: 自分のテナントの領域を新しい順に取得（limit+1件）
    M-->>A: 領域の一覧
    A->>M: 作成者のログイン名をまとめて取得
    M-->>A: ユーザーID→ログイン名
    A-->>V: 200 領域の一覧＋続きの有無
    V-->>U: 同じテナントの領域を表示（他人のものも含む）
```

- 絞り込みは実行者のテナントだけで行う。**同じテナントなら他人が作った領域も見える。**
- `limit+1` 件読み、`limit` を超えた分の有無で `has_more` を決める。`limit` は初期20・最大100、`offset` で続きを取る。範囲外の指定は422。
- 作成者のログイン名は、一覧に出てくるユーザーIDをまとめて1回で引く。件数分の問い合わせはしない。

## 1件取得

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant A as inner.pj
    participant M as MongoDB

    V->>A: GET /api/areas/{area_id}（Cookieを送信）
    A->>A: JWTを検証し、実行者とテナントを確定
    A->>M: 領域IDとテナントIDで取得

    alt 無い、または別テナント
        M-->>A: 該当なし
        A-->>V: 404 領域が見つかりません。
        Note over A,V: 別テナントの領域でも「無い」と返し、存在を伏せる
    else 見える領域
        M-->>A: 領域
        A->>M: 作成者のログイン名を取得
        A-->>V: 200 領域＋作成者のログイン名
    end
```

- `outer.pj` が pin を刺す前に、領域が実在して利用者から見えるかを確認するために使う。確認せずに書き込むと、見えない領域に紐づく pin が `outer.pj` 側に残る。

## 削除

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant A as inner.pj
    participant M as MongoDB

    U->>V: 領域の削除を押す
    V->>A: DELETE /api/areas/{area_id}（Cookieを送信）
    A->>A: Origin を検証
    A->>A: JWTを検証し、実行者とテナントを確定
    A->>M: 領域IDとテナントIDで取得

    alt 無い、または別テナント
        M-->>A: 該当なし
        A-->>V: 404 領域が見つかりません。
    else 同じテナントの他人の領域
        M-->>A: 領域（作成者が別）
        A-->>V: 403 自分が作成した領域だけを削除できます。
        Note over A,V: 見えはするが消せない。読みはテナント単位、書き換えは本人単位
    else 自分が作った領域
        M-->>A: 領域（作成者が本人）
        A->>M: 領域を削除
        A-->>V: 204
        V-->>U: 一覧から取り除く
    end
```

- 403と404を区別する。同じテナントなら存在は見えているので隠す意味がなく、別テナントのものは存在自体を伏せる。
- 領域を消しても `outer.pj` 側の pin は残る。PostgreSQLとMongoDBは別のDBで外部キーを張れないため、残った pin は合成一覧に出てこないだけになる。

## 軸ごとの扱い

| 操作 | 判断の軸 | 結果 |
| --- | --- | --- |
| 作成 | — | 実行者のテナントとユーザーIDで作る |
| 一覧・1件取得 | **テナント** | 同じテナントなら他人の領域も見える |
| 削除 | **ユーザー** | 作成者だけが消せる。同一テナントの他人は403 |
| いずれも（別テナント） | **テナント** | 一覧に出さず、1件取得と削除は404 |

MongoDB・Redisに接続できない場合は503を返し、認証を通さない。
