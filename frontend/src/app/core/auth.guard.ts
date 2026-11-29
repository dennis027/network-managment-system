import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { Observable, catchError, map, of, switchMap } from 'rxjs';
import { AuthService } from './auth.service';

/** Restores the session from the refresh token on reload, then loads the profile. */
export const authGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  if (auth.user()) return true;
  if (!auth.refreshToken) return router.parseUrl('/login');
  const restore: Observable<unknown> = auth.access() ? of(null) : auth.refresh();
  return restore.pipe(
    switchMap(() => auth.loadMe()),
    map(() => true),
    catchError(() => { auth.clear(); return of(router.parseUrl('/login')); }));
};

/** Platform administration pages are for staff only (the API enforces this too). */
export const staffGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  return auth.user()?.is_staff ? true : inject(Router).parseUrl('/dashboard');
};
