import { HttpClient } from '@angular/common/http';
import { Injectable, computed, inject, signal } from '@angular/core';
import { Router } from '@angular/router';
import { Observable, tap } from 'rxjs';

export type Role = 'owner' | 'admin' | 'operator' | 'viewer';
export interface OrgRef { id: string; name: string; slug: string; role: Role; restricted: boolean; plan: string; via_msp: string | null; }
export interface User { id: string; email: string; full_name: string; mfa_enabled: boolean; is_staff: boolean; organizations: OrgRef[]; }
interface TokenPair { access: string; refresh: string; user?: User; mfa_required?: boolean; mfa_token?: string; }

const REFRESH_KEY = 'nms.refresh';
const ORG_KEY = 'nms.org';
const RANK: Record<Role, number> = { viewer: 10, operator: 20, admin: 30, owner: 40 };

/** Access token in memory only; refresh token in sessionStorage (cleared with the tab). */
@Injectable({ providedIn: 'root' })
export class AuthService {
  private http = inject(HttpClient);
  private router = inject(Router);
  access = signal<string | null>(null);
  user = signal<User | null>(null);
  orgId = signal<string | null>(sessionStorage.getItem(ORG_KEY));
  currentOrg = computed(() => {
    const u = this.user();
    if (!u) return null;
    return u.organizations.find((o) => o.id === this.orgId()) ?? u.organizations[0] ?? null;
  });
  role = computed<Role>(() => this.currentOrg()?.role ?? 'viewer');
  restricted = computed(() => !!this.currentOrg()?.restricted);
  can = (min: Role) => RANK[this.role()] >= RANK[min] && !(this.restricted() && min !== 'viewer');

  get refreshToken() { return sessionStorage.getItem(REFRESH_KEY); }

  login(email: string, password: string) {
    return this.http.post<TokenPair>('/api/auth/login/', { email, password }).pipe(tap((r) => { if (!r.mfa_required) this.store(r); }));
  }
  verifyMfa(mfa_token: string, code: string) {
    return this.http.post<TokenPair>('/api/auth/login/mfa/', { mfa_token, code }).pipe(tap((r) => this.store(r)));
  }
  register(body: Record<string, string>) {
    return this.http.post<TokenPair>('/api/auth/register/', body).pipe(tap((r) => this.store(r)));
  }
  refresh(): Observable<TokenPair> {
    return this.http.post<TokenPair>('/api/auth/refresh/', { refresh: this.refreshToken }).pipe(
      tap((r) => { this.access.set(r.access); if (r.refresh) sessionStorage.setItem(REFRESH_KEY, r.refresh); }));
  }
  loadMe() { return this.http.get<User>('/api/auth/me/').pipe(tap((u) => this.setUser(u))); }
  setUser(u: User) {
    this.user.set(u);
    if (!u.organizations.some((o) => o.id === this.orgId())) this.switchOrg(u.organizations[0]?.id ?? null);
  }
  switchOrg(id: string | null) {
    this.orgId.set(id);
    if (id) sessionStorage.setItem(ORG_KEY, id); else sessionStorage.removeItem(ORG_KEY);
  }
  logout() {
    const refresh = this.refreshToken;
    if (refresh && this.access()) this.http.post('/api/auth/logout/', { refresh }).subscribe({ error: () => {} });
    this.clear();
    this.router.navigateByUrl('/login');
  }
  clear() { this.access.set(null); this.user.set(null); sessionStorage.removeItem(REFRESH_KEY); }
  private store(r: TokenPair) {
    this.access.set(r.access);
    sessionStorage.setItem(REFRESH_KEY, r.refresh);
    if (r.user) this.loadMe().subscribe();
  }
}
