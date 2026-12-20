# entrant

ログイン名・パスワードによる認証を学ぶプロジェクト。

- `frontend/`：Angular 20.3.36。モノクロの画面とシンプルなSCSS。
- `backend/inner.pj/`：認証APIの inner.pj。Python 3.12系・FastAPI 0.143.0。
- MongoDB 8.0.15：ユーザー・認証履歴。Redis 8.2.3：失効済みJWT。

## 起動

Docker ComposeとNode.js 22.12以降の22系を使用する。

```bash
npm run app
```

`.env` の生成、MongoDB・Redis、inner.pj、フロントの依存導入、開発サーバーの起動をまとめて行う。
依存の導入は `frontend/package-lock.json` を更新したときだけ走る。停止はフロントでCtrl+C、コンテナは `npm run down`。

個別に起動する場合、`npm run backend` でMongoDB・Redis、`npm run inner-pj` でinner.pjを起動する。inner.pj単独の起動時も必要なDBはComposeが起動する。

- 画面：http://localhost:4200
- API仕様：http://localhost:8010/docs
- 初期ユーザーは作らない。画面の「登録」からアカウントを作成する。

フロントは `/api` を8010番へ転送する。APIポートを変える場合は `.env` と `frontend/proxy.config.json` の両方を変更する。
別のホスト名でアクセスする場合は、そのOriginを `.env` の `ALLOWED_ORIGINS` に追加してinner.pjを再作成する。

## 認証

パスワードはArgon2idでハッシュ化する。ログイン成功時に1時間有効なHS256のJWTをHttpOnly Cookieへ設定する。
ログアウト時はRedisのSorted SetにセッションIDと有効期限を記録し、同じJWTの再利用を拒否する。
ユーザー情報・認証状態・自分のログイン履歴を画面から確認できる。

`.env` は生成した共通鍵を含み、Gitの対象外。HTTPS環境では `COOKIE_SECURE=true` にする。
JWTや共通鍵をフロントへ公開するAPIは用意していない。更新系APIには許可した `Origin` ヘッダーが必要。

## 確認・停止

APIの統合テスト、本番用ビルド、画面テストをまとめて実行する。inner.pjの起動が必要。
初回は必要に応じて `npx playwright install chromium` を実行する。

```bash
npm run test
```

APIの統合テストは一時DB・専用のRedisキーだけを作成・削除する。
画面テストは作成したテスト用ユーザー・履歴を終了時に削除する。

inner.pj変更後は `npm run inner-pj` で反映する。
フロントはCtrl+C、コンテナは `npm run down` で停止する。DBと失効情報は専用ボリュームに残る。
