import {Component, inject, signal} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {ActivatedRoute, Router, RouterLink} from '@angular/router';
import {AuthService, errorMessage} from '../auth.service';
import {AuthModeService} from '../auth-mode';

@Component({
  selector: 'app-auth-form',
  imports: [FormsModule, RouterLink],
  templateUrl: './auth-form.html'
})
export class AuthForm {
  private readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  private readonly route = inject(ActivatedRoute);
  readonly registering = this.route.snapshot.data['mode'] === 'register';
  readonly authMode = inject(AuthModeService);
  readonly registered = this.route.snapshot.queryParamMap.has('registered');
  readonly busy = signal(false);
  readonly error = signal('');
  login = '';
  password = '';

  async submit(): Promise<void> {
    if (this.authMode.mode() !== 'password' || this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set('');
    try {
      if (this.registering) {
        await this.auth.register(this.login.trim(), this.password);
        this.password = '';
        await this.router.navigate(['/login'], {queryParams: {registered: '1'}});
      } else {
        await this.auth.login(this.login.trim(), this.password);
        this.password = '';
        await this.router.navigateByUrl('/home');
      }
    } catch (error) {
      this.error.set(errorMessage(error));
    } finally {
      this.busy.set(false);
    }
  }
}
