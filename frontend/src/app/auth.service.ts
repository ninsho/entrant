import {inject, Injectable, signal} from '@angular/core';
import {HttpClient, HttpContext, HttpContextToken, HttpErrorResponse, HttpInterceptorFn} from '@angular/common/http';
import {Router} from '@angular/router';
import {catchError, firstValueFrom, throwError} from 'rxjs';

export interface AuthUser {
  id: string;
  login: string;
  expires_at: string;
}

export interface AuthEvent {
  id: string;
  event: 'login_success' | 'login_failure' | 'logout';
  occurred_at: string;
}

export interface HistoryPage {
  items: AuthEvent[];
  has_more: boolean;
}

// ガードの認証確認では、遷移先の決定をガードに任せる。
const skipAuthRedirect = new HttpContextToken(() => false);

/** APIの失敗を画面向けの文言へ読み替える。422の文言は画面ごとに入力項目が違うため差し替えられる。 */
export function errorMessage(
  error: unknown,
  invalidInput = '入力内容を確認してください。ログイン名は1〜64文字、パスワードは8〜128文字です。'
): string {
  if (error instanceof HttpErrorResponse) {
    if (typeof error.error?.detail === 'string') {
      return error.error.detail;
    }
    if (error.status === 422) {
      return invalidInput;
    }
    if (error.status === 0 || error.status >= 500) {
      return 'サーバーに接続できません。少し待って再度お試しください。';
    }
  }
  return '処理に失敗しました。もう一度お試しください。';
}

/** 認証APIの呼び出し口。ログイン中のユーザーをアプリ全体へ共有する。 */
@Injectable({providedIn: 'root'})
export class AuthService {
  /** 認証APIの呼び出しに使うHTTPクライアント。 */
  private readonly http = inject(HttpClient);
  /** ログイン中のユーザー。未ログイン時はnull。 */
  readonly user = signal<AuthUser | null>(null);
  /** サーバーへ到達できないときに画面へ出すメッセージ。 */
  readonly connectionError = signal('');

  /** Cookieのセッションからログイン状態を復元する。ガードから呼ぶ。 */
  async restore(): Promise<boolean> {
    try {
      await this.verify(false);
      this.connectionError.set('');
      return true;
    } catch (error) {
      this.user.set(null);
      this.connectionError.set(error instanceof HttpErrorResponse && error.status === 401 ? '' : errorMessage(error));
      return false;
    }
  }

  /** ユーザーを新規登録する。登録だけでログイン状態にはしない。 */
  register(login: string, password: string): Promise<unknown> {
    return firstValueFrom(this.http.post('/api/auth/register', {login, password}));
  }

  /** ログインし、取得したユーザーを保持する。 */
  async login(login: string, password: string): Promise<void> {
    this.user.set(await firstValueFrom(this.http.post<AuthUser>('/api/auth/login', {login, password})));
    this.connectionError.set('');
  }

  /** セッションの有効性をサーバーへ確認する。失敗時にログイン画面へ戻すかを選べる。 */
  async verify(redirectOnFailure = true): Promise<AuthUser> {
    const user = await firstValueFrom(this.http.get<AuthUser>('/api/auth/me', {
      context: new HttpContext().set(skipAuthRedirect, !redirectOnFailure)
    }));
    this.user.set(user);
    return user;
  }

  /** ログアウトし、保持しているユーザーを破棄する。 */
  async logout(): Promise<void> {
    await firstValueFrom(this.http.post('/api/auth/logout', {}));
    this.user.set(null);
  }

  /** 認証イベント履歴を20件ずつ取得する。 */
  history(offset: number): Promise<HistoryPage> {
    return firstValueFrom(this.http.get<HistoryPage>('/api/auth/history', {params: {limit: 20, offset}}));
  }
}

export const authenticationErrors: HttpInterceptorFn = (request, next) => {
  const auth = inject(AuthService);
  const router = inject(Router);
  return next(request).pipe(catchError((error: HttpErrorResponse) => {
    if (error.status === 401 && request.url !== '/api/auth/login') {
      auth.user.set(null);
      if (!request.context.get(skipAuthRedirect) && (router.url.startsWith('/home') || router.url.startsWith('/history'))) {
        void router.navigateByUrl('/login');
      }
    }
    return throwError(() => error);
  }));
};
