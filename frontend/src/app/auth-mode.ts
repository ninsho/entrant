import {HttpClient} from '@angular/common/http';
import {inject, Injectable, signal} from '@angular/core';
import {firstValueFrom} from 'rxjs';

export type AuthMode = 'password' | 'sso';

@Injectable({providedIn: 'root'})
export class AuthModeService {
  private readonly http = inject(HttpClient);
  readonly mode = signal<AuthMode | null>(null);
  readonly error = signal('');

  async load(): Promise<void> {
    try {
      const config = await firstValueFrom(this.http.get<{mode: AuthMode}>('/api/auth/config'));
      if (config.mode !== 'password' && config.mode !== 'sso') {
        throw new Error('Unknown authentication mode');
      }
      this.mode.set(config.mode);
      this.error.set('');
    } catch {
      this.mode.set(null);
      this.error.set('認証設定を取得できません。少し待って再度読み込んでください。');
    }
  }
}
