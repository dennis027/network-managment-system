import { DatePipe, SlicePipe } from '@angular/common';
import { Component, OnDestroy, OnInit, computed, inject, input, signal } from '@angular/core';
import { Router, RouterLink } from '@angular/router';
import { Subscription, forkJoin } from 'rxjs';
import { ApiService, errorText } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { ago, bps, duration, num } from '../core/format';
import { LiveService } from '../core/live.service';
import { ChartComponent, ChartOptions, lineOptions } from '../shared/chart';
import { EntityFormComponent } from '../shared/crud';
import { IconComponent } from '../shared/icon';
import { ToastService } from '../shared/toast';
import { EmptyComponent, ModalComponent, SeverityComponent, StatusComponent } from '../shared/ui';
import { DEVICE_FIELDS } from './devices.page';

const TABS = ['overview', 'interfaces', 'sessions', 'wireless', 'dhcp', 'neighbours', 'events', 'config', 'polling'] as const;
const RANGES: [string, number][] = [['1h', 1], ['6h', 6], ['24h', 24], ['7d', 168], ['30d', 720]];

@Component({
  selector: 'nms-device-detail',
  imports: [DatePipe, SlicePipe, RouterLink, ChartComponent, StatusComponent, SeverityComponent, EmptyComponent, IconComponent, ModalComponent, EntityFormComponent],
  template: `
    @if (d(); as dv) {
      <div class="mb-5 flex flex-wrap items-start justify-between gap-3">
        <div>
          <a routerLink="/devices" class="text-xs text-slate-400 hover:text-brand-300">← Devices</a>
          <h1 class="mt-1 flex items-center gap-3 text-xl font-semibold text-slate-100">{{ dv.name }} <nms-status [value]="dv.status" /></h1>
          <div class="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-sm text-slate-400">
            <span class="mono">{{ dv.management_ip }}</span>
            <span>{{ dv.vendor }} {{ dv.model }}</span>
            <span>{{ dv.os_version }}</span>
            @if (dv.uptime_seconds) { <span>up {{ duration(dv.uptime_seconds) }}</span> }
            <span>seen {{ ago(dv.last_seen_at) }}</span>
          </div>
          @if (dv.status_reasons?.length) {
            <div class="mt-2 flex flex-wrap gap-1">@for (r of dv.status_reasons; track r) { <span class="chip bg-amber-500/10 text-amber-300">{{ r }}</span> }</div>
          }
        </div>
        <div class="flex gap-2">
          @if (auth.can('operator')) { <button class="btn-ghost" (click)="pollNow()"><nms-icon name="refresh" [size]="15" />Poll now</button> }
          @if (auth.can('admin')) {
            <button class="btn-ghost" (click)="editOpen.set(true)"><nms-icon name="edit" [size]="15" />Edit</button>
            <button class="btn-ghost !text-rose-300" (click)="remove()"><nms-icon name="trash" [size]="15" /></button>
          }
        </div>
      </div>

      <div class="mb-4 flex overflow-x-auto border-b border-ink-700">
        @for (t of tabs; track t) { <button class="tab capitalize" [class.tab-active]="tab() === t" (click)="setTab(t)">{{ t }}</button> }
      </div>

      @switch (tab()) {
        @case ('overview') {
          <div class="mb-3 flex justify-end gap-1">
            @for (r of ranges; track r[0]) { <button class="btn-ghost btn-sm" [class.!text-brand-300]="hours() === r[1]" (click)="setRange(r[1])">{{ r[0] }}</button> }
          </div>
          <div class="grid gap-4 xl:grid-cols-2">
            <div class="card"><div class="card-title">Latency & jitter</div><nms-chart [options]="charts()['lat'] ?? empty" /></div>
            <div class="card"><div class="card-title">Packet loss</div><nms-chart [options]="charts()['loss'] ?? empty" /></div>
            <div class="card"><div class="card-title">CPU & memory</div><nms-chart [options]="charts()['cpu'] ?? empty" /></div>
            <div class="card"><div class="card-title">Temperature</div><nms-chart [options]="charts()['temp'] ?? empty" /></div>
            @if (hasSessions()) { <div class="card xl:col-span-2"><div class="card-title">Sessions & clients</div><nms-chart [options]="charts()['sess'] ?? empty" /></div> }
          </div>
          <div class="card mt-4">
            <div class="card-title">Current values</div>
            <div class="grid grid-cols-2 gap-3 text-sm sm:grid-cols-4 lg:grid-cols-6">
              @for (k of latestKeys(); track k) {
                <div class="rounded-xl bg-ink-850 px-3 py-2"><div class="text-xs text-slate-400">{{ k }}</div><div class="font-medium tabular-nums text-slate-100">{{ fmtMetric(k, dv.latest[k]) }}</div></div>
              }
            </div>
          </div>
        }
        @case ('interfaces') {
          @if (selectedIface(); as si) {
            <div class="card mb-4">
              <div class="card-title">{{ si.name }} traffic <button class="btn-ghost btn-sm" (click)="selectedIface.set(null)"><nms-icon name="x" [size]="13" /></button></div>
              <nms-chart [options]="ifaceChart() ?? empty" />
            </div>
          }
          <div class="card overflow-x-auto !p-0">
            <table class="table">
              <thead><tr><th>Interface</th><th>Status</th><th>Type</th><th>Speed</th><th>In</th><th>Out</th><th>Util</th><th>Uplink</th><th>Monitored</th></tr></thead>
              <tbody>
                @for (i of ifaces(); track i.id) {
                  <tr class="cursor-pointer" (click)="showIface(i)">
                    <td><div class="font-medium text-slate-100">{{ i.name }}</div><div class="text-xs text-slate-500">{{ i.description }}</div></td>
                    <td><nms-status [value]="i.oper_up === null ? 'unknown' : i.oper_up ? 'up' : (i.admin_up === false ? 'paused' : 'down')" /></td>
                    <td class="text-slate-400">{{ i.if_type }}</td>
                    <td class="tabular-nums">{{ i.speed_bps ? bps(i.speed_bps) : '—' }}</td>
                    <td class="tabular-nums">{{ bps(i.in_bps) }}</td>
                    <td class="tabular-nums">{{ bps(i.out_bps) }}</td>
                    <td class="tabular-nums">{{ num(i.utilization_pct, 1, '%') }}</td>
                    <td (click)="$event.stopPropagation()"><input type="checkbox" [checked]="i.is_uplink" [disabled]="!auth.can('operator')" (change)="setIface(i, 'is_uplink', $any($event.target).checked)" /></td>
                    <td (click)="$event.stopPropagation()"><input type="checkbox" [checked]="i.monitored" [disabled]="!auth.can('operator')" (change)="setIface(i, 'monitored', $any($event.target).checked)" /></td>
                  </tr>
                } @empty { <tr><td colspan="9"><nms-empty text="No interfaces discovered yet (needs SNMP or RouterOS API)." /></td></tr> }
              </tbody>
            </table>
          </div>
        }
        @case ('sessions') {
          <div class="card overflow-x-auto !p-0">
            <table class="table">
              <thead><tr><th>User</th><th>Service</th><th>Address</th><th>Caller ID</th><th>Connected</th><th>Status</th></tr></thead>
              <tbody>
                @for (s of list(); track s.id) {
                  <tr><td class="font-medium">{{ s.name }}</td><td class="uppercase text-slate-400">{{ s.service }}</td><td class="mono">{{ s.address }}</td>
                    <td class="mono">{{ s.caller_id }}</td><td>{{ s.started_at | date: 'MMM d HH:mm' }}</td>
                    <td>@if (s.active) { <nms-status value="up" /> } @else { <span class="text-xs text-slate-500">ended {{ s.ended_at | date: 'MMM d HH:mm' }}</span> }</td></tr>
                } @empty { <tr><td colspan="6"><nms-empty text="No PPP/VPN sessions (RouterOS API required)." /></td></tr> }
              </tbody>
            </table>
          </div>
        }
        @case ('wireless') {
          <div class="card overflow-x-auto !p-0"><table class="table">
            <thead><tr><th>MAC</th><th>Interface</th><th>Signal</th><th>Connected</th><th>Last seen</th></tr></thead>
            <tbody>@for (c of list(); track c.id) {
              <tr [class.opacity-50]="!c.active"><td class="mono">{{ c.mac_address }}</td><td>{{ c.interface }}</td>
                <td><span [class]="c.signal_dbm > -65 ? 'text-emerald-300' : c.signal_dbm > -75 ? 'text-amber-300' : 'text-rose-300'">{{ c.signal_dbm ?? '—' }} dBm</span></td>
                <td>{{ duration(c.uptime_seconds) }}</td><td>{{ ago(c.last_seen) }}</td></tr>
            } @empty { <tr><td colspan="5"><nms-empty text="No wireless clients." icon="wifi" /></td></tr> }</tbody>
          </table></div>
        }
        @case ('dhcp') {
          <div class="card overflow-x-auto !p-0"><table class="table">
            <thead><tr><th>Address</th><th>MAC</th><th>Hostname</th><th>Status</th><th>Server</th></tr></thead>
            <tbody>@for (l of list(); track l.id) {
              <tr><td class="mono">{{ l.address }}</td><td class="mono">{{ l.mac_address }}</td><td>{{ l.hostname }}</td><td>{{ l.status }}</td><td class="text-slate-400">{{ l.server }}</td></tr>
            } @empty { <tr><td colspan="5"><nms-empty text="No DHCP leases." /></td></tr> }</tbody>
          </table></div>
        }
        @case ('neighbours') {
          <div class="card overflow-x-auto !p-0"><table class="table">
            <thead><tr><th>Local port</th><th>Protocol</th><th>Neighbour</th><th>Remote port</th><th>Address</th><th>Platform</th></tr></thead>
            <tbody>@for (n of list(); track n.id) {
              <tr><td>{{ n.local_interface }}</td><td class="uppercase text-slate-400">{{ n.protocol }}</td>
                <td>@if (n.remote_device) { <a class="link" [routerLink]="['/devices', n.remote_device]">{{ n.remote_name || 'device' }}</a> } @else { {{ n.remote_name }} }</td>
                <td>{{ n.remote_port }}</td><td class="mono">{{ n.remote_address }}</td><td class="text-slate-400">{{ n.remote_platform }}</td></tr>
            } @empty { <tr><td colspan="6"><nms-empty text="No LLDP/CDP/MNDP neighbours." icon="topology" /></td></tr> }</tbody>
          </table></div>
        }
        @case ('events') {
          <div class="card divide-y divide-ink-800 !py-2">
            @for (e of list(); track e.id) {
              <div class="flex items-center gap-3 py-2 text-sm"><nms-sev [value]="e.severity" /><span class="chip bg-ink-800 text-slate-400">{{ e.kind }}</span>
                <span class="flex-1 text-slate-200">{{ e.message }}</span><span class="whitespace-nowrap text-xs text-slate-500">{{ e.created_at | date: 'MMM d HH:mm:ss' }}</span></div>
            } @empty { <nms-empty text="No events." /> }
          </div>
        }
        @case ('config') {
          @if (!auth.can('admin')) { <nms-empty text="Configuration backups are visible to admins." icon="shield" /> } @else {
            <div class="grid gap-4 lg:grid-cols-3">
              <div class="card !p-2">
                @for (b of list(); track b.id) {
                  <button class="block w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-ink-800" [class.bg-ink-800]="backup()?.id === b.id" (click)="openBackup(b)">
                    <div class="flex justify-between"><span>{{ b.created_at | date: 'MMM d, y HH:mm' }}</span>
                      @if (b.changed) { <span class="chip bg-amber-500/15 text-amber-300">+{{ b.lines_added }} −{{ b.lines_removed }}</span> } @else { <span class="chip bg-ink-700 text-slate-400">baseline</span> }</div>
                    <div class="mono mt-0.5 text-slate-500">{{ b.sha256 | slice: 0 : 12 }} · {{ b.size }} B</div>
                  </button>
                } @empty { <nms-empty text="No backups yet. Assign an SSH credential to this device." icon="report" /> }
              </div>
              <div class="card lg:col-span-2">
                @if (backup(); as b) {
                  <div class="card-title">
                    <div class="flex gap-1"><button class="tab !py-1" [class.tab-active]="!showDiff()" (click)="showDiff.set(false)">Configuration</button>
                      @if (b.changed) { <button class="tab !py-1" [class.tab-active]="showDiff()" (click)="showDiff.set(true)">Diff</button> }</div>
                    <button class="btn-ghost btn-sm" (click)="api.download('config-backups/' + b.id + '/download/', 'config.rsc')"><nms-icon name="download" [size]="13" />Download</button>
                  </div>
                  <pre class="max-h-[60vh] overflow-auto rounded-xl bg-ink-950 p-3 font-mono text-xs leading-relaxed">@if (showDiff()) {@for (l of diffLines(); track $index) {<span [class]="l.startsWith('+') ? 'text-emerald-300' : l.startsWith('-') ? 'text-rose-300' : l.startsWith('@') ? 'text-sky-300' : 'text-slate-400'">{{ l }}
</span>}} @else {<span>{{ b.content }}</span>}</pre>
                } @else { <nms-empty text="Select a backup." /> }
              </div>
            </div>
          }
        }
        @case ('polling') {
          <div class="card overflow-x-auto !p-0"><table class="table">
            <thead><tr><th>Collector</th><th>Enabled</th><th>Last success</th><th>Failures</th><th>Duration</th><th>Next poll</th><th>Last error</th></tr></thead>
            <tbody>@for (p of list(); track p.collector) {
              <tr><td class="uppercase">{{ p.collector }}</td><td>{{ p.enabled ? 'yes' : 'no' }}</td><td>{{ ago(p.last_success_at) }}</td>
                <td [class.text-rose-300]="p.consecutive_failures">{{ p.consecutive_failures }}</td><td>{{ p.last_duration_ms != null ? p.last_duration_ms + ' ms' : '—' }}</td>
                <td>{{ p.next_due | date: 'HH:mm:ss' }}</td><td class="text-xs text-rose-300">{{ p.last_error }}</td></tr>
            }</tbody>
          </table></div>
        }
      }

      @if (editOpen()) {
        <nms-modal title="Edit device" [wide]="true" (closed)="editOpen.set(false)">
          <nms-entity-form [fields]="fields" endpoint="devices/" [row]="dv" (saved)="editOpen.set(false); toast.ok('Saved'); load()" (cancelled)="editOpen.set(false)" />
        </nms-modal>
      }
    } @else { <nms-empty text="Loading…" /> }`,
})
export class DeviceDetailPage implements OnInit, OnDestroy {
  id = input.required<string>();
  api = inject(ApiService);
  auth = inject(AuthService);
  toast = inject(ToastService);
  private live = inject(LiveService);
  private router = inject(Router);
  tabs = TABS;
  ranges = RANGES;
  fields = DEVICE_FIELDS;
  tab = signal<(typeof TABS)[number]>('overview');
  d = signal<any | null>(null);
  ifaces = signal<any[]>([]);
  list = signal<any[]>([]);
  charts = signal<Partial<Record<string, ChartOptions>>>({});
  hours = signal(6);
  selectedIface = signal<any | null>(null);
  ifaceChart = signal<ChartOptions | null>(null);
  backup = signal<any | null>(null);
  showDiff = signal(false);
  editOpen = signal(false);
  empty: ChartOptions = { title: { text: 'No data', left: 'center', top: 'middle', textStyle: { fontSize: 12, color: '#64748b' } } } as any;
  bps = bps; num = num; ago = ago; duration = duration;
  private sub?: Subscription;

  latestKeys = computed(() => Object.keys(this.d()?.latest ?? {}).filter((k) => k !== 'updated_at').sort());
  hasSessions = computed(() => Object.keys(this.d()?.latest ?? {}).some((k) => k.startsWith('ppp.') || k.startsWith('wireless.')));
  diffLines = computed(() => (this.backup()?.diff ?? '').split('\n'));

  ngOnInit() {
    this.load();
    this.sub = this.live.messages.subscribe((m) => {
      if (m.event === 'device.update' && m.data.id === this.id()) this.d.update((d) => (d ? { ...d, ...m.data } : d));
    });
  }
  ngOnDestroy() { this.sub?.unsubscribe(); }

  load() {
    this.api.get<any>(`devices/${this.id()}/`).subscribe({
      next: (d) => { this.d.set(d); this.loadCharts(); },
      error: () => this.router.navigateByUrl('/devices'),
    });
  }

  setRange(h: number) { this.hours.set(h); this.loadCharts(); if (this.selectedIface()) this.showIface(this.selectedIface()); }

  loadCharts() {
    const from = new Date(Date.now() - this.hours() * 3600e3).toISOString();
    const q = (name: string) => this.api.get<any>('metrics/', { device: this.id(), name, from });
    const pts = (m: any, i: number) => (m.series[i]?.points ?? []).map((p: any) => [p[0], p[1]]);
    forkJoin({
      lat: q('icmp.rtt_avg_ms,icmp.jitter_ms'), loss: q('icmp.loss_pct'), cpu: q('cpu.load_pct,mem.used_pct'),
      temp: q('temperature.c,cpu.temperature_c'), sess: q('ppp.active_sessions,wireless.clients,dhcp.bound_leases'),
    }).subscribe((r) => {
      this.charts.set({
        lat: lineOptions([{ name: 'RTT', data: pts(r.lat, 0), area: true }, { name: 'Jitter', data: pts(r.lat, 1) }], (v) => `${+v.toFixed(2)} ms`),
        loss: lineOptions([{ name: 'Loss', data: pts(r.loss, 0), area: true }], (v) => `${+v.toFixed(2)}%`),
        cpu: lineOptions([{ name: 'CPU', data: pts(r.cpu, 0) }, { name: 'Memory', data: pts(r.cpu, 1) }], (v) => `${+v.toFixed(1)}%`),
        temp: lineOptions([{ name: 'Board', data: pts(r.temp, 0) }, { name: 'CPU', data: pts(r.temp, 1) }], (v) => `${v.toFixed(0)}°C`),
        sess: lineOptions([{ name: 'PPP sessions', data: pts(r.sess, 0) }, { name: 'Wireless clients', data: pts(r.sess, 1) }, { name: 'DHCP leases', data: pts(r.sess, 2) }], (v) => `${Math.round(v)}`),
      });
    });
  }

  setTab(t: (typeof TABS)[number]) {
    this.tab.set(t);
    this.list.set([]);
    const id = this.id();
    const load = (path: string, params: any = {}) => this.api.get<any>(path, { limit: 500, ...params }).subscribe((r) => this.list.set(Array.isArray(r) ? r : r.results));
    switch (t) {
      case 'interfaces': this.api.get<any[]>(`devices/${id}/interfaces/`).subscribe((r) => this.ifaces.set(r)); break;
      case 'sessions': load('ppp-sessions/', { device: id, ordering: '-started_at' }); break;
      case 'wireless': load('wireless-clients/', { device: id }); break;
      case 'dhcp': load('dhcp-leases/', { device: id }); break;
      case 'neighbours': load('neighbors/', { device: id }); break;
      case 'events': load(`devices/${id}/events/`); break;
      case 'config': if (this.auth.can('admin')) load('config-backups/', { device: id }); break;
      case 'polling': load(`devices/${id}/poll-state/`); break;
    }
  }

  showIface(i: any) {
    this.selectedIface.set(i);
    const from = new Date(Date.now() - this.hours() * 3600e3).toISOString();
    this.api.get<any>('metrics/', { device: this.id(), interface: i.id, name: 'if.in_bps,if.out_bps', from }).subscribe((m) => {
      this.ifaceChart.set(lineOptions(m.series.map((s: any) => ({ name: s.name === 'if.in_bps' ? 'In' : 'Out', data: s.points.map((p: any) => [p[0], p[1]]), area: true })), bps));
    });
  }

  setIface(i: any, field: string, value: boolean) {
    this.api.patch(`interfaces/${i.id}/`, { [field]: value }).subscribe({
      next: () => { i[field] = value; this.toast.ok('Updated'); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }

  openBackup(b: any) { this.api.get<any>(`config-backups/${b.id}/`).subscribe((full) => { this.backup.set(full); this.showDiff.set(full.changed); }); }

  pollNow() {
    this.api.post<any>(`devices/${this.id()}/poll-now/`).subscribe({
      next: (r) => this.toast.ok(`Polling ${r.scheduled_collectors} collector(s)…`),
      error: (e) => this.toast.error(errorText(e)),
    });
  }

  remove() {
    if (!confirm(`Delete ${this.d()?.name}? All history for this device is removed.`)) return;
    this.api.delete(`devices/${this.id()}/`).subscribe({ next: () => this.router.navigateByUrl('/devices'), error: (e) => this.toast.error(errorText(e)) });
  }

  fmtMetric(k: string, v: any) {
    if (typeof v !== 'number') return v ?? '—';
    if (k.endsWith('_pct')) return `${v.toFixed(1)}%`;
    if (k.endsWith('_ms')) return `${v.toFixed(2)} ms`;
    if (k.endsWith('_bytes')) return `${(v / 1e6).toFixed(0)} MB`;
    if (k.includes('temperature')) return `${v.toFixed(0)}°C`;
    if (k.endsWith('_dbm')) return `${v} dBm`;
    return Number.isInteger(v) ? String(v) : v.toFixed(1);
  }
}
