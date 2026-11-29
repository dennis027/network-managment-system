import { ActivatedRoute, Router as NgRouter } from '@angular/router';
import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { DomSanitizer, SafeUrl } from '@angular/platform-browser';
import { ApiService, errorText } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { CrudComponent, CrudConfig } from '../shared/crud';
import { ToastService } from '../shared/toast';
import { PageHeaderComponent } from '../shared/ui';

const ROLES = ['viewer', 'operator', 'admin', 'owner'].map((v) => ({ value: v, label: v }));
const KIND = (k: string) => (m: any) => m.kind === k;

const CREDENTIALS: CrudConfig = {
  title: 'Credential profiles',
  subtitle: 'Encrypted at rest and write-only: secrets are never returned by the API. One profile can serve many devices.',
  endpoint: 'credentials/',
  columns: [
    { key: 'name', label: 'Name' }, { key: 'kind', label: 'Kind' },
    { key: 'options', label: 'Settings', fmt: (r) => Object.entries(r.options).filter(([k, v]) => v && k !== 'ca_pem_set').map(([k, v]) => `${k}=${v}`).join(' · ') },
    { key: 'secret_fields_set', label: 'Secrets set' }, { key: 'device_count', label: 'Devices' },
    { key: 'security_warnings', label: 'Warnings', fmt: (r) => r.security_warnings.length ? '⚠ ' + r.security_warnings.join('; ') : '—' },
  ],
  fields: [
    { key: 'name', label: 'Name' },
    { key: 'kind', label: 'Kind', type: 'select', default: 'snmp_v3', createOnly: true, options: [
      { value: 'snmp_v3', label: 'SNMP v3 (recommended)' }, { value: 'snmp_v2c', label: 'SNMP v2c' }, { value: 'routeros', label: 'MikroTik RouterOS API' }, { value: 'ssh', label: 'SSH (config backups)' }] },
    { key: 'options.port', label: 'Port', type: 'number', help: 'Defaults: SNMP 161, API-SSL 8729, API 8728, SSH 22' },
    { key: 'secret.community', label: 'Community string', type: 'secret', showIf: KIND('snmp_v2c') },
    { key: 'secret.username', label: 'Username', type: 'secret', showIf: (m) => m.kind !== 'snmp_v2c' },
    { key: 'options.security_level', label: 'Security level', type: 'select', default: 'authPriv', showIf: KIND('snmp_v3'),
      options: ['authPriv', 'authNoPriv', 'noAuthNoPriv'].map((v) => ({ value: v, label: v })) },
    { key: 'options.auth_protocol', label: 'Auth protocol', type: 'select', default: 'SHA256', showIf: KIND('snmp_v3'), options: ['SHA256', 'SHA512', 'SHA384', 'SHA224', 'SHA', 'MD5'].map((v) => ({ value: v, label: v })) },
    { key: 'secret.auth_password', label: 'Auth passphrase', type: 'secret', showIf: KIND('snmp_v3') },
    { key: 'options.priv_protocol', label: 'Privacy protocol', type: 'select', default: 'AES', showIf: KIND('snmp_v3'), options: ['AES', 'AES192', 'AES256', '3DES', 'DES'].map((v) => ({ value: v, label: v })) },
    { key: 'secret.priv_password', label: 'Privacy passphrase', type: 'secret', showIf: KIND('snmp_v3') },
    { key: 'options.context', label: 'SNMP context (optional)', showIf: KIND('snmp_v3') },
    { key: 'secret.password', label: 'Password', type: 'secret', showIf: (m) => m.kind === 'routeros' || m.kind === 'ssh' },
    { key: 'options.transport', label: 'Transport', type: 'select', default: 'tls', showIf: KIND('routeros'),
      options: [{ value: 'tls', label: 'API-SSL (TLS, port 8729)' }, { value: 'plain', label: 'Plain API (8728) — password sent in clear' }] },
    { key: 'options.tls_verify', label: 'Certificate verification', type: 'select', default: 'fingerprint', showIf: (m) => m.kind === 'routeros' && m['options.transport'] !== 'plain',
      options: [{ value: 'fingerprint', label: 'Pin SHA-256 fingerprint (recommended)' }, { value: 'ca', label: 'Verify against CA certificate' }, { value: 'none', label: 'Do not verify (insecure)' }] },
    { key: 'options.tls_fingerprint', label: 'Certificate SHA-256 fingerprint', wide: true, help: 'On the router: /certificate print detail → fingerprint',
      showIf: (m) => m.kind === 'routeros' && m['options.transport'] !== 'plain' && m['options.tls_verify'] === 'fingerprint' },
    { key: 'options.ca_pem', label: 'CA certificate (PEM)', type: 'textarea', showIf: (m) => m.kind === 'routeros' && m['options.tls_verify'] === 'ca' },
    { key: 'secret.private_key', label: 'Private key (PEM/OpenSSH, instead of password)', type: 'textarea', showIf: KIND('ssh') },
    { key: 'options.host_key_sha256', label: 'Pinned host key SHA-256 (empty = trust on first use)', wide: true, showIf: KIND('ssh') },
  ],
  transform: (b) => ({ ...b, secret: b.secret ?? {}, options: b.options ?? {} }),
};

const PROFILES: CrudConfig = {
  title: 'Monitoring profiles', subtitle: 'Polling intervals and health thresholds. Changing a profile reschedules its devices.', endpoint: 'monitoring-profiles/',
  columns: [{ key: 'name', label: 'Name' }, { key: 'is_default', label: 'Default' },
    { key: 'i', label: 'Intervals', fmt: (r) => `ICMP ${r.icmp_interval}s · SNMP ${r.snmp_interval}s · API ${r.routeros_interval}s · config ${Math.round(r.config_interval / 3600)}h` },
    { key: 't', label: 'Thresholds', fmt: (r) => `down after ${r.down_after_failures} · loss ${r.loss_warning_pct}% · ${r.latency_warning_ms} ms · CPU ${r.cpu_warning_pct}%` }],
  fields: [
    { key: 'name', label: 'Name' }, { key: 'is_default', label: 'Default for new devices', type: 'bool' },
    { key: 'icmp_enabled', label: 'ICMP', type: 'bool', default: true }, { key: 'icmp_interval', label: 'ICMP interval (s)', type: 'number', default: 30 },
    { key: 'snmp_enabled', label: 'SNMP', type: 'bool', default: true }, { key: 'snmp_interval', label: 'SNMP interval (s)', type: 'number', default: 60 },
    { key: 'routeros_enabled', label: 'RouterOS API', type: 'bool', default: true }, { key: 'routeros_interval', label: 'API interval (s)', type: 'number', default: 60 },
    { key: 'config_enabled', label: 'Config backups (SSH)', type: 'bool', default: true }, { key: 'config_interval', label: 'Backup interval (s)', type: 'number', default: 86400 },
    { key: 'down_after_failures', label: 'Down after missed ping rounds', type: 'number', default: 3 },
    { key: 'loss_warning_pct', label: 'Packet loss warning %', type: 'number', default: 10 }, { key: 'latency_warning_ms', label: 'Latency warning (ms)', type: 'number', default: 150 },
    { key: 'cpu_warning_pct', label: 'CPU warning %', type: 'number', default: 85 }, { key: 'memory_warning_pct', label: 'Memory warning %', type: 'number', default: 90 },
    { key: 'disk_warning_pct', label: 'Disk warning %', type: 'number', default: 90 }, { key: 'temperature_warning_c', label: 'Temperature warning °C', type: 'number', default: 70 },
  ],
};

@Component({
  selector: 'nms-settings',
  imports: [FormsModule, CrudComponent, PageHeaderComponent],
  template: `
    <div class="segmented mb-5">
      @for (t of tabs(); track t[0]) { <button class="tab" [class.tab-active]="tab() === t[0]" (click)="setTab(t[0])">{{ t[1] }}</button> }
    </div>
    @switch (tab()) {
      @case ('org') {
        <nms-page-header title="Organisation" />
        <div class="grid gap-4 lg:grid-cols-2">
          <form class="card space-y-3" (ngSubmit)="saveOrg()">
            <div><label class="label">Name</label><input class="input" name="name" [(ngModel)]="org.name" [disabled]="!auth.can('owner')" /></div>
            <div><label class="label">Timezone</label><input class="input" name="tz" [(ngModel)]="org.timezone" [disabled]="!auth.can('owner')" /></div>
            <div class="text-xs text-slate-400">Slug <span class="mono">{{ org.slug }}</span> · ID <span class="mono">{{ org.id }}</span></div>
            @if (auth.can('owner')) { <button class="btn-primary">Save</button> }
          </form>
          @if (usage(); as u) {
            <div class="card">
              <div class="card-title">Plan: {{ u.plan.name }} <span class="chip bg-ink-800 text-slate-400">{{ u.subscription_status }}</span></div>
              @for (m of [['Devices', u.devices], ['Users', u.users]]; track $index) {
                <div class="mb-3 text-sm"><div class="flex justify-between"><span>{{ m[0] }}</span><span class="tabular-nums">{{ $any(m[1]).used }} / {{ $any(m[1]).limit || '∞' }}</span></div>
                  <div class="mt-1 h-2 rounded bg-ink-800"><div class="h-2 rounded bg-brand-500" [style.width.%]="$any(m[1]).limit ? ($any(m[1]).used / $any(m[1]).limit) * 100 : 3"></div></div></div>
              }
              <div class="text-xs text-slate-400">Fastest polling: {{ u.plan.min_poll_interval }} s</div>
              <div class="mt-3 flex flex-wrap gap-1">@for (f of u.plan.features; track f) { <span class="chip bg-brand-500/10 text-brand-300">{{ f.replace('_', ' ') }}</span> } @empty { <span class="text-xs text-slate-500">Core monitoring features</span> }</div>
            </div>
          }
        </div>
      }
      @case ('members') { <nms-crud [cfg]="members" /> }
      @case ('networks') { <nms-crud [cfg]="networks" /> }
      @case ('credentials') { <nms-crud [cfg]="credentials" /> }
      @case ('profiles') { <nms-crud [cfg]="profiles" /> }
      @case ('sites') { <nms-crud [cfg]="sites" /> }
      @case ('groups') { <nms-crud [cfg]="groups" /> }
      @case ('customers') { <nms-crud [cfg]="customers" /> }
      @case ('audit') { <nms-crud [cfg]="audit" /> }
      @case ('account') {
        <nms-page-header title="Your account" [subtitle]="auth.user()?.email ?? ''" />
        <div class="card max-w-xl">
          <div class="card-title">Two-factor authentication</div>
          @if (auth.user()?.mfa_enabled) {
            <p class="text-sm text-emerald-300">Enabled.</p>
            <form class="mt-3 grid gap-2 sm:grid-cols-3" (ngSubmit)="disableMfa()">
              <input class="input" type="password" name="pw" [(ngModel)]="mfaPw" placeholder="Password" autocomplete="current-password" />
              <input class="input mono" name="code" [(ngModel)]="mfaCode" placeholder="123456" inputmode="numeric" />
              <button class="btn-danger">Disable</button>
            </form>
          } @else if (qr()) {
            <p class="text-sm text-slate-300">Scan with your authenticator app, then enter the code to confirm.</p>
            <img [src]="qr()" alt="TOTP QR code" class="my-3 rounded-xl bg-white p-2" width="200" height="200" />
            <p class="mono break-all text-slate-400">{{ secret() }}</p>
            <form class="mt-3 flex gap-2" (ngSubmit)="confirmMfa()"><input class="input mono" name="code" [(ngModel)]="mfaCode" placeholder="123456" /><button class="btn-primary">Confirm</button></form>
          } @else {
            <p class="text-sm text-slate-400">Protect your account with a time-based one-time code.</p>
            <button class="btn-primary mt-3" (click)="setupMfa()">Set up 2FA</button>
          }
        </div>
      }
    }`,
})
export class SettingsPage implements OnInit {
  private api = inject(ApiService);
  private toast = inject(ToastService);
  private sanitizer = inject(DomSanitizer);
  auth = inject(AuthService);
  tab = signal('org');
  org: any = {};
  usage = signal<any | null>(null);
  qr = signal<SafeUrl | null>(null);
  secret = signal('');
  mfaCode = '';
  mfaPw = '';
  credentials = CREDENTIALS;
  profiles = PROFILES;
  tabs = computed(() => {
    const t: string[][] = [['org', 'Organisation']];
    if (this.auth.can('admin')) t.push(['members', 'Members']);
    if (this.auth.can('operator')) t.push(['networks', 'Authorised networks']);
    if (this.auth.can('admin')) t.push(['credentials', 'Credentials']);
    t.push(['profiles', 'Monitoring profiles'], ['sites', 'Sites'], ['groups', 'Groups']);
    if (this.usage()?.plan?.features?.includes('msp') && this.auth.can('admin')) t.push(['customers', 'Customers (MSP)']);
    if (this.auth.can('admin')) t.push(['audit', 'Audit log']);
    t.push(['account', 'My account']);
    return t;
  });

  members: CrudConfig = {
    title: 'Members', subtitle: 'Users must register first. Members limited to device groups become read-only customer-portal users.', endpoint: 'members/',
    columns: [{ key: 'user_email', label: 'Email' }, { key: 'user_name', label: 'Name' }, { key: 'role', label: 'Role' },
      { key: 'device_groups', label: 'Portal scope', fmt: (r) => (r.device_groups.length ? `${r.device_groups.length} group(s)` : 'full access') }],
    fields: [{ key: 'email', label: 'Email', createOnly: true }, { key: 'role', label: 'Role', type: 'select', default: 'viewer', options: ROLES },
      { key: 'device_groups', label: 'Restrict to device groups (customer portal)', type: 'multi', source: { endpoint: 'device-groups/' } }],
  };
  networks: CrudConfig = {
    title: 'Authorised networks', writeRole: 'owner',
    subtitle: 'Only addresses inside these ranges can be monitored or scanned. Adding a range is an attestation that you are authorised to administer it.',
    endpoint: 'authorised-networks/', noEdit: false,
    columns: [{ key: 'cidr', label: 'CIDR', mono: true }, { key: 'description', label: 'Description' }, { key: 'allow_discovery', label: 'Discovery' }, { key: 'attested_by_email', label: 'Attested by' }],
    fields: [{ key: 'cidr', label: 'CIDR', placeholder: '10.0.0.0/16' }, { key: 'description', label: 'Description' },
      { key: 'allow_discovery', label: 'Allow discovery sweeps', type: 'bool', default: true },
      { key: 'attestation', label: 'I confirm we are authorised to monitor and scan this range', type: 'bool', wide: true }],
  };
  sites: CrudConfig = {
    title: 'Sites', endpoint: 'sites/', columns: [{ key: 'name', label: 'Name' }, { key: 'address', label: 'Address' }, { key: 'device_count', label: 'Devices' }],
    fields: [{ key: 'name', label: 'Name' }, { key: 'address', label: 'Address', wide: true }, { key: 'latitude', label: 'Latitude', type: 'number' }, { key: 'longitude', label: 'Longitude', type: 'number' }, { key: 'notes', label: 'Notes', type: 'textarea' }],
  };
  groups: CrudConfig = {
    title: 'Device groups', subtitle: 'Used for alert scoping, reports, SLA policies and customer-portal access.', endpoint: 'device-groups/',
    columns: [{ key: 'name', label: 'Name' }, { key: 'description', label: 'Description' }, { key: 'device_count', label: 'Devices' }],
    fields: [{ key: 'name', label: 'Name' }, { key: 'description', label: 'Description', wide: true }],
  };
  customers: CrudConfig = {
    title: 'Customer organisations', subtitle: 'Organisations you manage as an MSP. Your admins act inside them with their MSP role.', endpoint: 'organizations/customers/',
    noDelete: true, noEdit: true,
    columns: [{ key: 'name', label: 'Name' }, { key: 'kind', label: 'Type' }, { key: 'plan', label: 'Plan' }, { key: 'device_count', label: 'Devices' }],
    rowActions: [{ label: 'Open', run: (r) => { this.auth.loadMe().subscribe(() => { this.auth.switchOrg(r.id); location.assign('/dashboard'); }); } }],
    fields: [{ key: 'name', label: 'Name' }, { key: 'kind', label: 'Type', type: 'select', default: 'enterprise', options: ['isp', 'enterprise', 'education', 'hospitality', 'other'].map((v) => ({ value: v, label: v })) },
      { key: 'timezone', label: 'Timezone', default: 'Africa/Nairobi' }],
  };
  audit: CrudConfig = {
    title: 'Audit log', endpoint: 'audit-logs/', readonly: true, search: true,
    columns: [{ key: 'created_at', label: 'Time', fmt: (r) => new Date(r.created_at).toLocaleString() }, { key: 'actor_email', label: 'Actor' },
      { key: 'action', label: 'Action', mono: true }, { key: 'target_repr', label: 'Target' }, { key: 'ip_address', label: 'IP', mono: true },
      { key: 'metadata', label: 'Details', fmt: (r) => JSON.stringify(r.metadata).slice(0, 120) }],
  };

  private route = inject(ActivatedRoute);
  private ngRouter = inject(NgRouter);
  setTab(t: string) { this.tab.set(t); this.ngRouter.navigate([], { queryParams: { tab: t }, replaceUrl: true }); }

  ngOnInit() {
    this.route.queryParamMap.subscribe((q) => { const t = q.get('tab'); if (t) this.tab.set(t); });
    this.api.get<any>('organizations/current/').subscribe((o) => (this.org = o));
    this.api.get<any>('organizations/usage/').subscribe((u) => this.usage.set(u));
  }

  saveOrg() {
    this.api.patch<any>('organizations/current/', { name: this.org.name, timezone: this.org.timezone }).subscribe({
      next: () => { this.toast.ok('Saved'); this.auth.loadMe().subscribe(); }, error: (e) => this.toast.error(errorText(e)),
    });
  }
  setupMfa() {
    this.api.post<any>('auth/mfa/setup/').subscribe({
      next: (r) => { this.qr.set(this.sanitizer.bypassSecurityTrustUrl(r.qr_svg)); this.secret.set(r.secret); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }
  confirmMfa() {
    this.api.post('auth/mfa/confirm/', { code: this.mfaCode }).subscribe({
      next: () => { this.toast.ok('Two-factor authentication enabled'); this.qr.set(null); this.mfaCode = ''; this.auth.loadMe().subscribe(); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }
  disableMfa() {
    this.api.post('auth/mfa/disable/', { password: this.mfaPw, code: this.mfaCode }).subscribe({
      next: () => { this.toast.ok('Two-factor authentication disabled'); this.mfaPw = this.mfaCode = ''; this.auth.loadMe().subscribe(); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }
}
