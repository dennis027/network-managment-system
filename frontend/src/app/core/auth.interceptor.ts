import { HttpErrorResponse, HttpInterceptorFn, HttpRequest } from '@angular/common/http';
import { inject } from '@angular/core';
import { catchError, switchMap, throwError } from 'rxjs';
import { AuthService } from './auth.service';

const PUBLIC = ['/api/auth/login/', '/api/auth/register/', '/api/auth/refresh/', '/api/auth/login/mfa/'];

export const authInterceptor: HttpInterceptorFn = (req, next) => {
  const auth = inject(AuthService);
  const decorate = (r: HttpRequest<unknown>) => {
    const headers: Record<string, string> = {};
    const token = auth.access();
    if (token && !PUBLIC.includes(r.url)) headers['Authorization'] = `Bearer ${token}`;
    const org = auth.orgId();
    if (org && !PUBLIC.includes(r.url)) headers['X-Organization-ID'] = org;
    return r.clone({ setHeaders: headers });
  };
  return next(decorate(req)).pipe(
    catchError((err: HttpErrorResponse) => {
      if (err.status === 401 && !PUBLIC.includes(req.url) && auth.refreshToken) {
        return auth.refresh().pipe(
          switchMap(() => next(decorate(req))),
          catchError((e) => { auth.logout(); return throwError(() => e); }));
      }
      return throwError(() => err);
    }));
};
