import {HttpClient, HttpErrorResponse} from '@angular/common/http';
import {inject, Injectable, signal} from '@angular/core';
import {BrowserCacheLocation, InteractionRequiredAuthError, PublicClientApplication} from '@azure/msal-browser';
import {firstValueFrom} from 'rxjs';
import {AuthService, AuthUser, errorMessage} from './auth.service';

interface SsoConfig {
  tenant_id: string;
  client_id: string;
  api_scope: string;
  redirect_uri: string;
}

export interface GraphProfile {
  id: string;
  displayName: string | null;
  mail: string | null;
  userPrincipalName: string;
}

/** Graph の /me を読むための委任スコープ。ログイン時にまとめて同意を得る。 */
const GRAPH_SCOPE = 'User.Read';

/** Entra のログイン、outer.pj へのトークン交換、Graph の本人情報取得を受け持つ。 */
@Injectable({providedIn: 'root'})
export class SsoService {
  /** 公開設定とセッション交換に使う HTTP クライアント。 */
  private readonly http = inject(HttpClient);
  /** アプリ内のセッション状態。 */
  private readonly auth = inject(AuthService);
  /** Entra へ送る画面用クライアント。 */
  private client: PublicClientApplication | null = null;
  /** outer.pj が公開する認証設定。 */
  private config: SsoConfig | null = null;
  /** Graph で取得したログイン中ユーザーの基本情報。 */
  readonly profile = signal<GraphProfile | null>(null);
  /** Graph への接続に失敗した場合の表示文。 */
  readonly graphError = signal('');
  /** Entra から戻った後のセッション交換に失敗した場合の表示文。 */
  readonly loginError = signal('');

  /** SSO 設定を読み、Entra のリダイレクト応答を処理する。 */
  async initialize(): Promise<void> {
    try {
      this.config = await firstValueFrom(this.http.get<SsoConfig>('/api/auth/sso/config'));
      this.client = new PublicClientApplication({
        auth: {
          clientId: this.config.client_id,
          authority: `https://login.microsoftonline.com/${this.config.tenant_id}`,
          redirectUri: this.config.redirect_uri
        },
        cache: {cacheLocation: BrowserCacheLocation.SessionStorage}
      });
      await this.client.initialize();
      const result = await this.client.handleRedirectPromise({navigateToLoginRequestUrl: false});
      if (result) {
        this.client.setActiveAccount(result.account);
        const token = result.accessToken || (await this.client.acquireTokenSilent({
          account: result.account, scopes: [this.config.api_scope]
        })).accessToken;
        const user = await firstValueFrom(this.http.post<AuthUser>('/api/auth/sso', null, {
          headers: {Authorization: `Bearer ${token}`}
        }));
        this.auth.user.set(user);
        this.loginError.set('');
        void this.loadProfile();
      } else if (this.client.getAllAccounts().length === 1) {
        this.client.setActiveAccount(this.client.getAllAccounts()[0]);
      }
    } catch (error) {
      console.error('SSO initialize failed', error);
      // サーバーが理由を返しているならそれを出す。ログイン名の衝突（409）は再試行しても通らない。
      this.loginError.set(error instanceof HttpErrorResponse
        ? errorMessage(error)
        : 'SSO ログインを完了できませんでした。再度お試しください。');
    }
  }

  /** Entra の認可コードフローで、API と Graph の同意をまとめて求める。 */
  async signIn(): Promise<void> {
    if (!this.client || !this.config) {
      throw new Error('SSO 設定を取得できません。');
    }
    this.loginError.set('');
    await this.client.loginRedirect({scopes: [this.config.api_scope, GRAPH_SCOPE]});
  }

  /** Graph の /me を読み、本人の表示用プロフィールを保存する。 */
  async loadProfile(allowPopup = false): Promise<void> {
    const account = this.client?.getActiveAccount();
    if (!this.client || !account) {
      this.graphError.set('Microsoft Graph のアカウントがありません。');
      return;
    }
    try {
      let accessToken: string;
      try {
        accessToken = (await this.client.acquireTokenSilent({account, scopes: [GRAPH_SCOPE]})).accessToken;
      } catch (error) {
        if (!(error instanceof InteractionRequiredAuthError) || !allowPopup) {
          throw error;
        }
        accessToken = (await this.client.acquireTokenPopup({account, scopes: [GRAPH_SCOPE]})).accessToken;
      }
      const response = await fetch('https://graph.microsoft.com/v1.0/me?$select=id,displayName,mail,userPrincipalName', {
        headers: {Authorization: `Bearer ${accessToken}`}
      });
      if (!response.ok) {
        throw new Error(`Microsoft Graph: ${response.status}`);
      }
      this.profile.set(await response.json() as GraphProfile);
      this.graphError.set('');
    } catch (error) {
      console.error('Microsoft Graph request failed', error);
      this.graphError.set('Microsoft Graph の基本情報を取得できません。下のボタンから再試行できます。');
    }
  }

  /** アプリからログアウトした際に表示用プロフィールを消す。 */
  clearProfile(): void {
    this.profile.set(null);
    this.graphError.set('');
  }
}
