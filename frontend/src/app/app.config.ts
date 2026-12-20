import { ApplicationConfig, inject, provideAppInitializer, provideBrowserGlobalErrorListeners, provideZoneChangeDetection } from '@angular/core';
import { provideRouter } from '@angular/router';
import {provideHttpClient, withInterceptors} from '@angular/common/http';
import {authenticationErrors} from './auth.service';
import {AuthModeService} from './auth-mode';
import {SsoService} from './sso.service';

import { routes } from './app.routes';

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideZoneChangeDetection({ eventCoalescing: true }),
    provideAppInitializer(async () => {
      const mode = inject(AuthModeService);
      const sso = inject(SsoService);
      await mode.load();
      if (mode.mode() === 'sso') {
        await sso.initialize();
      }
    }),
    provideRouter(routes),
    provideHttpClient(withInterceptors([authenticationErrors]))
  ]
};
