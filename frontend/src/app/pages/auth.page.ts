import { Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { errorText } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { ThemeService } from '../core/theme.service';

@Component({
  selector: 'nms-auth',
  imports: [FormsModule],
  template: `
    <div class="flex min-h-screen items-center justify-center p-4">
      <div class="w-full max-w-md">
        <div class="mb-6 flex items-center justify-center gap-3">
          <img src="assets/favicon.svg" class="h-10 w-10" alt="" />
          <div><div class="text-lg font-bold text-slate-100">DEN NMS</div><div class="text-xs text-slate-400">Network monitoring & management</div></div>
        </div>
        <div class="card">
          @if (mode() === 'mfa') {
            <h1 class="mb-1 text-lg font-semibold text-slate-100">Two-factor authentication</h1>
            <p class="mb-4 text-sm text-slate-400">Enter the 6-digit code from your authenticator app.</p>
            <form (ngSubmit)="submitMfa()" class="space-y-4">
              <input class="input text-center font-mono text-lg tracking-[0.5em]" name="code" [(ngModel)]="code" maxlength="6" inputmode="numeric" autocomplete="one-time-code" autofocus />
              <button class="btn-primary w-full" [disabled]="busy()">Verify</button>
            </form>
          } @else {
            <div class="mb-5 flex rounded-xl bg-ink-850 p-1 text-sm">
              <button class="flex-1 rounded-lg py-1.5" [class]="mode() === 'login' ? 'bg-ink-700 text-slate-100' : 'text-slate-400'" (click)="mode.set('login')">Sign in</button>
              <button class="flex-1 rounded-lg py-1.5" [class]="mode() === 'register' ? 'bg-ink-700 text-slate-100' : 'text-slate-400'" (click)="mode.set('register')">Create organisation</button>
            </div>
            <form (ngSubmit)="submit()" class="space-y-4">
              @if (mode() === 'register') {
                <div><label class="label">Organisation</label><input class="input" name="org" [(ngModel)]="form.organization_name" required placeholder="Kilimani Fibre Ltd" /></div>
                <div><label class="label">Type</label>
                  <select class="input" name="kind" [(ngModel)]="form.organization_kind">
                    <option value="isp">Internet service provider</option><option value="msp">Managed service provider</option>
                    <option value="enterprise">Enterprise / corporate IT</option><option value="education">School / university</option>
                    <option value="hospitality">Hotel / hospitality</option><option value="other">Other</option>
                  </select></div>
                <div><label class="label">Your name</label><input class="input" name="name" [(ngModel)]="form.full_name" /></div>
              }
              <div><label class="label">Email</label><input class="input" type="email" name="email" [(ngModel)]="form.email" required autocomplete="username" /></div>
              <div><label class="label">Password</label><input class="input" type="password" name="password" [(ngModel)]="form.password" required
                  [autocomplete]="mode() === 'login' ? 'current-password' : 'new-password'" />
                @if (mode() === 'register') { <p class="mt-1 text-xs text-slate-500">At least 12 characters; avoid common passwords.</p> }</div>
              <button class="btn-primary w-full" [disabled]="busy()">{{ mode() === 'login' ? 'Sign in' : 'Create organisation' }}</button>
            </form>
          }
          @if (error()) { <div class="mt-4 rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-300">{{ error() }}</div> }
        </div>
      </div>
    </div>`,
})
export class AuthPage {
  private auth = inject(AuthService);
  private router = inject(Router);
  theme = inject(ThemeService);
  mode = signal<'login' | 'register' | 'mfa'>('login');
  busy = signal(false);
  error = signal('');
  form: Record<string, string> = { email: '', password: '', full_name: '', organization_name: '', organization_kind: 'isp' };
  code = '';
  private mfaToken = '';

  submit() {
    this.busy.set(true);
    this.error.set('');
    const req = this.mode() === 'login' ? this.auth.login(this.form['email'], this.form['password']) : this.auth.register(this.form);
    req.subscribe({
      next: (r: any) => {
        this.busy.set(false);
        if (r.mfa_required) { this.mfaToken = r.mfa_token; this.mode.set('mfa'); return; }
        this.done();
      },
      error: (e) => { this.busy.set(false); this.error.set(errorText(e)); },
    });
  }

  submitMfa() {
    this.busy.set(true);
    this.auth.verifyMfa(this.mfaToken, this.code).subscribe({
      next: () => this.done(),
      error: (e) => { this.busy.set(false); this.error.set(errorText(e)); },
    });
  }

  private done() { this.auth.loadMe().subscribe(() => this.router.navigateByUrl('/dashboard')); }
}
