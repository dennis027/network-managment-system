import { ActivatedRoute } from '@angular/router';
import { DatePipe } from '@angular/common';
import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService, errorText } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { bytes } from '../core/format';
import { CrudComponent, CrudConfig } from '../shared/crud';
import { IconComponent } from '../shared/icon';
import { ToastService } from '../shared/toast';
import { EmptyComponent, PageHeaderComponent, StatusComponent } from '../shared/ui';

export const KINDS = [
  ['availability', 'Network availability & device uptime'], ['bandwidth', 'Bandwidth consumption & peak traffic'], ['customers', 'Per-customer data usage'],
  ['resources', 'CPU, memory & temperature'], ['interfaces', 'Interface utilisation'], ['vpn', 'VPN & PPPoE usage'],
  ['incidents', 'Incidents & alert history'], ['sla', 'SLA compliance'], ['monthly', 'Monthly network performance'],
];
const KIND_OPTS = KINDS.map(([value, label]) => ({ value, label }));

@Component({
  selector: 'nms-reports',
  imports: [DatePipe, FormsModule, CrudComponent, PageHeaderComponent, StatusComponent, EmptyComponent, IconComponent],
  template: `
    <div class="segmented mb-5">
      @for (t of tabs(); track t[0]) { <button class="tab" [class.tab-active]="tab() === t[0]" (click)="tab.set(t[0])">{{ t[1] }}</button> }
    </div>
    @switch (tab()) {
      @case ('generate') {
        <nms-page-header title="Reports" subtitle="PDF or CSV, generated from hourly rollups plus the latest raw samples." />
        <div class="grid gap-4 xl:grid-cols-3">
          <form class="card space-y-3" (ngSubmit)="generate()">
            <div><label class="label">Report</label><select class="input" name="kind" [(ngModel)]="form.kind">@for (k of kinds; track k[0]) { <option [value]="k[0]">{{ k[1] }}</option> }</select></div>
            <div><label class="label">Period</label>
              <select class="input" name="preset" [(ngModel)]="preset" (change)="applyPreset()">
                <option value="24h">Last 24 hours</option><option value="7d">Last 7 days</option><option value="30d">Last 30 days</option>
                <option value="lastmonth">Previous calendar month</option><option value="custom">Custom…</option>
              </select></div>
            @if (preset === 'custom') {
              <div class="grid grid-cols-2 gap-2"><input class="input" type="datetime-local" name="s" [(ngModel)]="start" /><input class="input" type="datetime-local" name="e" [(ngModel)]="end" /></div>
            }
            @if (!auth.restricted()) {
              <div class="grid grid-cols-2 gap-2">
                <div><label class="label">Group</label><select class="input" name="group" [(ngModel)]="form.group"><option [ngValue]="null">All</option>@for (g of groups(); track g.id) { <option [ngValue]="g.id">{{ g.name }}</option> }</select></div>
                <div><label class="label">Site</label><select class="input" name="site" [(ngModel)]="form.site"><option [ngValue]="null">All</option>@for (s of sites(); track s.id) { <option [ngValue]="s.id">{{ s.name }}</option> }</select></div>
              </div>
            }
            @if (form.kind === 'sla') {
              <div><label class="label">SLA policy</label><select class="input" name="sla" [(ngModel)]="form.sla_policy"><option [ngValue]="null">Default 99.9%</option>@for (p of slas(); track p.id) { <option [ngValue]="p.id">{{ p.name }} ({{ p.target_pct }}%)</option> }</select></div>
            }
            <div><label class="label">Format</label>
              <div class="flex gap-2"><label class="flex items-center gap-1 text-sm"><input type="radio" name="fmt" value="pdf" [(ngModel)]="form.format" />PDF</label>
                <label class="flex items-center gap-1 text-sm"><input type="radio" name="fmt" value="csv" [(ngModel)]="form.format" />CSV</label></div></div>
            <button class="btn-primary w-full" [disabled]="busy()"><nms-icon name="report" [size]="15" />Generate</button>
          </form>
          <div class="card overflow-x-auto !p-0 xl:col-span-2">
            <table class="table">
              <thead><tr><th>Report</th><th>Period</th><th>Status</th><th>Size</th><th></th></tr></thead>
              <tbody>
                @for (r of reports(); track r.id) {
                  <tr><td>{{ label(r.kind) }} <span class="uppercase text-slate-500">{{ r.format }}</span>@if (r.schedule) { <span class="chip ml-1 bg-ink-800 text-slate-400">scheduled</span> }</td>
                    <td class="whitespace-nowrap text-xs">{{ r.period_start | date: 'MMM d HH:mm' }} – {{ r.period_end | date: 'MMM d HH:mm' }}</td>
                    <td><nms-status [value]="r.status" />@if (r.error) { <div class="text-xs text-rose-300">{{ r.error }}</div> }</td>
                    <td>{{ r.size ? bytes(r.size) : '—' }}</td>
                    <td>@if (r.status === 'done') { <button class="btn-ghost btn-sm" (click)="api.download('reports/' + r.id + '/download/', r.filename)"><nms-icon name="download" [size]="13" /></button> }</td></tr>
                } @empty { <tr><td colspan="5"><nms-empty text="No reports yet." icon="report" /></td></tr> }
              </tbody>
            </table>
          </div>
        </div>
      }
      @case ('schedules') { <nms-crud [cfg]="schedules" /> }
      @case ('sla') {
        <nms-crud [cfg]="slaCfg" />
        @if (compliance(); as c) {
          <div class="card mt-4">
            <div class="card-title">{{ c.policy }} — {{ c.from | date: 'MMMM y' }} <span class="text-xs font-normal">target {{ c.target_pct }}%</span></div>
            <div class="mb-3 flex flex-wrap gap-2 text-sm">@for (kv of entries(c.summary); track kv[0]) { <span class="chip bg-ink-800">{{ kv[0] }}: <b class="ml-1">{{ kv[1] }}</b></span> }</div>
            <table class="table"><thead><tr>@for (h of c.columns; track h) { <th>{{ h }}</th> }</tr></thead>
              <tbody>@for (row of c.rows; track $index) { <tr>@for (v of row; track $index) { <td [class.text-rose-300]="v === 'BREACHED'" [class.text-emerald-300]="v === 'MET'">{{ v }}</td> }</tr> }</tbody></table>
          </div>
        }
      }
    }`,
})
export class ReportsPage implements OnInit, OnDestroy {
  api = inject(ApiService);
  auth = inject(AuthService);
  private toast = inject(ToastService);
  kinds = KINDS;
  tab = signal('generate');
  tabs = signal<string[][]>([]);
  reports = signal<any[]>([]);
  groups = signal<any[]>([]);
  sites = signal<any[]>([]);
  slas = signal<any[]>([]);
  compliance = signal<any | null>(null);
  busy = signal(false);
  form: any = { kind: 'availability', format: 'pdf', group: null, site: null, sla_policy: null };
  preset = '7d';
  start = '';
  end = '';
  bytes = bytes;
  private timer: any;

  schedules: CrudConfig = {
    title: 'Scheduled reports', subtitle: 'Generated at 01:00 UTC for the previous day / week / month and emailed to recipients.', endpoint: 'report-schedules/',
    columns: [{ key: 'name', label: 'Name' }, { key: 'kind', label: 'Report', fmt: (r) => this.label(r.kind) }, { key: 'frequency', label: 'Frequency' },
      { key: 'format', label: 'Format' }, { key: 'recipients', label: 'Recipients' }, { key: 'next_run_at', label: 'Next run', fmt: (r) => r.next_run_at ? new Date(r.next_run_at).toLocaleString() : '—' }],
    fields: [{ key: 'name', label: 'Name' }, { key: 'kind', label: 'Report', type: 'select', options: KIND_OPTS, default: 'availability' },
      { key: 'frequency', label: 'Frequency', type: 'select', default: 'monthly', options: [{ value: 'daily', label: 'Daily' }, { value: 'weekly', label: 'Weekly' }, { value: 'monthly', label: 'Monthly' }] },
      { key: 'format', label: 'Format', type: 'select', default: 'pdf', options: [{ value: 'pdf', label: 'PDF' }, { value: 'csv', label: 'CSV' }] },
      { key: 'recipients', label: 'Email recipients', type: 'list', wide: true },
      { key: 'params.group', label: 'Limit to group', type: 'select', source: { endpoint: 'device-groups/' } },
      { key: 'params.sla_policy', label: 'SLA policy (SLA reports)', type: 'select', source: { endpoint: 'sla-policies/' } },
      { key: 'enabled', label: 'Enabled', type: 'bool', default: true }],
  };
  slaCfg: CrudConfig = {
    title: 'SLA policies', subtitle: 'Availability targets measured from ICMP reachability. Click "Compliance" for the current month.', endpoint: 'sla-policies/',
    columns: [{ key: 'name', label: 'Name' }, { key: 'target_pct', label: 'Target', fmt: (r) => `${r.target_pct}%` },
      { key: 'all_devices', label: 'Scope', fmt: (r) => r.all_devices ? 'all devices' : `${r.devices.length} devices, ${r.groups.length} groups, ${r.sites.length} sites` }],
    rowActions: [{ label: 'Compliance', run: (r) => this.api.get<any>(`sla-policies/${r.id}/report/`).subscribe({ next: (c) => this.compliance.set(c), error: (e) => this.toast.error(errorText(e)) }) }],
    fields: [{ key: 'name', label: 'Name' }, { key: 'target_pct', label: 'Target availability %', type: 'number', default: 99.9 },
      { key: 'all_devices', label: 'All devices', type: 'bool' },
      { key: 'groups', label: 'Groups', type: 'multi', source: { endpoint: 'device-groups/' } }, { key: 'sites', label: 'Sites', type: 'multi', source: { endpoint: 'sites/' } },
      { key: 'devices', label: 'Devices', type: 'multi', source: { endpoint: 'devices/' } }],
  };

  private route = inject(ActivatedRoute);

  ngOnInit() {
    this.route.queryParamMap.subscribe((q) => { const t = q.get('tab'); if (t) this.tab.set(t); });
    const restricted = this.auth.restricted();
    this.tabs.set(restricted ? [['generate', 'Reports'], ['sla', 'SLA']] : [['generate', 'Reports'], ['schedules', 'Schedules'], ['sla', 'SLA policies']]);
    this.applyPreset();
    this.load();
    this.timer = setInterval(() => { if (this.reports().some((r) => r.status === 'queued' || r.status === 'running')) this.load(); }, 3000);
    if (!restricted) {
      this.api.get<any>('device-groups/', { limit: 500 }).subscribe((r) => this.groups.set(r.results));
      this.api.get<any>('sites/', { limit: 500 }).subscribe((r) => this.sites.set(r.results));
    }
    this.api.get<any>('sla-policies/', { limit: 500 }).subscribe({ next: (r) => this.slas.set(r.results), error: () => {} });
  }
  ngOnDestroy() { clearInterval(this.timer); }

  label(kind: string) { return KINDS.find((k) => k[0] === kind)?.[1] ?? kind; }
  entries(o: any) { return Object.entries(o ?? {}); }
  load() { this.api.get<any>('reports/', { limit: 50 }).subscribe((r) => this.reports.set(r.results)); }

  applyPreset() {
    const now = new Date();
    let s = new Date(now.getTime() - 7 * 864e5), e = now;
    if (this.preset === '24h') s = new Date(now.getTime() - 864e5);
    if (this.preset === '30d') s = new Date(now.getTime() - 30 * 864e5);
    if (this.preset === 'lastmonth') { s = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 1, 1)); e = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), 1)); }
    if (this.preset !== 'custom') { this.start = s.toISOString().slice(0, 16); this.end = e.toISOString().slice(0, 16); }
  }

  generate() {
    const params: any = {};
    for (const k of ['group', 'site', 'sla_policy']) if (this.form[k]) params[k] = this.form[k];
    this.busy.set(true);
    this.api.post('reports/', { kind: this.form.kind, format: this.form.format, period_start: new Date(this.start + 'Z').toISOString(), period_end: new Date(this.end + 'Z').toISOString(), params }).subscribe({
      next: () => { this.busy.set(false); this.toast.ok('Report queued'); this.load(); },
      error: (e) => { this.busy.set(false); this.toast.error(errorText(e)); },
    });
  }
}
