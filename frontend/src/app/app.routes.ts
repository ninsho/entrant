import {inject} from '@angular/core';
import {CanActivateFn, Router, Routes} from '@angular/router';
import {AuthService} from './auth.service';

const authenticated: CanActivateFn = async () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  return await auth.restore() ? true : router.parseUrl('/login');
};

const guest: CanActivateFn = async () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  return await auth.restore() ? router.parseUrl('/home') : true;
};

export const routes: Routes = [
  {path: '', pathMatch: 'full', redirectTo: 'home'},
  {
    path: 'login', canActivate: [guest], data: {mode: 'login'},
    loadComponent: () => import('./pages/auth-form').then(m => m.AuthForm)
  },
  {
    path: 'register', canActivate: [guest], data: {mode: 'register'},
    loadComponent: () => import('./pages/auth-form').then(m => m.AuthForm)
  },
  {
    path: 'home', canActivate: [authenticated],
    loadComponent: () => import('./pages/home').then(m => m.Home)
  },
  {
    path: 'areas', canActivate: [authenticated],
    loadComponent: () => import('./pages/areas').then(m => m.Areas)
  },
  {
    path: 'history', canActivate: [authenticated],
    loadComponent: () => import('./pages/history').then(m => m.History)
  },
  {path: '**', redirectTo: 'home'}
];
