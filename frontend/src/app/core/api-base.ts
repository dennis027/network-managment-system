import { HttpInterceptorFn } from '@angular/common/http';

/**
 * Origin of the backend, from <meta name="nms-api-base"> in index.html. Empty (the default) means the
 * SPA is served by the same nginx that proxies /api and /ws. Static hosting (GitHub Pages) sets it to
 * the backend's public URL, e.g. https://den-nms-web.onrender.com.
 */
export const API_BASE = (document.querySelector<HTMLMetaElement>('meta[name="nms-api-base"]')?.content ?? '')
  .trim().replace(/\/+$/, '');

/** ws(s)://host of the backend, for WebSocket paths such as /ws/live/?ticket=… */
export function wsOrigin(): string {
  const u = API_BASE ? new URL(API_BASE) : location;
  return `${u.protocol === 'https:' ? 'wss' : 'ws'}://${u.host}`;
}

/** Registered after authInterceptor, so its checks still see the relative /api/... URL. */
export const apiBaseInterceptor: HttpInterceptorFn = (req, next) =>
  next(API_BASE && req.url.startsWith('/api/') ? req.clone({ url: API_BASE + req.url }) : req);
