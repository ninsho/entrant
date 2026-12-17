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

export function errorMessage(error: unknown): string {
  if (error instanceof HttpErrorResponse) {
    if (typeof error.error?.detail === 'string') {
      return error.error.detail;
    }
    if (error.status === 422) {
      return '入力内容を確認してください。ログイン名は1〜64文字、パスワードは8〜128文字です。';
    }
    if (error.status === 0 || error.status >= 500) {
      return 'サーバーに接続できません。少し待って再度お試しください。';
    }
  }
  return '処理に失敗しました。もう一度お試しください。';
}

@Injectable({providedIn: 'root'})
export class AuthService {
  private readonly http = inject(HttpClient);
  readonly user = signal<AuthUser | null>(null);
  readonly connectionError = signal('');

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

  register(login: string, password: string): Promise<unknown> {
    return firstValueFrom(this.http.post('/api/auth/register', {login, password}));
  }

  async login(login: string, password: string): Promise<void> {
    this.user.set(await firstValueFrom(this.http.post<AuthUser>('/api/auth/login', {login, password})));
    this.connectionError.set('');
  }

  async verify(redirectOnFailure = true): Promise<AuthUser> {
    const user = await firstValueFrom(this.http.get<AuthUser>('/api/auth/me', {
      context: new HttpContext().set(skipAuthRedirect, !redirectOnFailure)
    }));
    this.user.set(user);
    return user;
  }

  async logout(): Promise<void> {
    await firstValueFrom(this.http.post('/api/auth/logout', {}));
    this.user.set(null);
  }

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
