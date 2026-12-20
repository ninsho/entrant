import {Component, inject, OnInit, signal} from '@angular/core';
import {HttpClient} from '@angular/common/http';
import {RouterLink, RouterLinkActive, RouterOutlet} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {AuthService} from './auth.service';
import {AuthModeService} from './auth-mode';

@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  templateUrl: './app.html'
})
export class App implements OnInit {
  readonly auth = inject(AuthService);
  readonly authMode = inject(AuthModeService);
  private readonly http = inject(HttpClient);
  readonly version = signal<string | null>(null);

  ngOnInit(): void {
    void this.loadVersion();
  }

  private async loadVersion(): Promise<void> {
    try {
      const response = await firstValueFrom(this.http.get<{version: string}>('/api/version'));
      this.version.set(response.version);
    } catch {
      this.version.set(null);
    }
  }
}
