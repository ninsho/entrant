import {Component, inject, OnInit, signal} from '@angular/core';
import {DatePipe} from '@angular/common';
import {RouterLink} from '@angular/router';
import {AuthEvent, AuthService, errorMessage} from '../auth.service';

@Component({
  selector: 'app-history',
  imports: [DatePipe, RouterLink],
  templateUrl: './history.html'
})
export class History implements OnInit {
  private readonly auth = inject(AuthService);
  readonly items = signal<AuthEvent[]>([]);
  readonly hasMore = signal(false);
  readonly busy = signal(false);
  readonly error = signal('');
  readonly labels: Record<AuthEvent['event'], string> = {
    login_success: 'ログイン成功', login_failure: 'ログイン失敗', logout: 'ログアウト'
  };

  ngOnInit(): void {
    void this.load();
  }

  async load(): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set('');
    try {
      const result = await this.auth.history(this.items().length);
      this.items.update(items => [...items, ...result.items]);
      this.hasMore.set(result.has_more);
    } catch (error) {
      this.error.set(errorMessage(error));
    } finally {
      this.busy.set(false);
    }
  }
}
