import { DatePipe } from '@angular/common';
import { Component, OnDestroy, OnInit, computed, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { Subscription, forkJoin } from 'rxjs';
import { ApiService } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { bps, num } from '../core/format';
import { LiveService } from '../core/live.service';
import { ChartComponent, ChartOptions, lineOptions } from '../shared/chart';
import { IconComponent } from '../shared/icon';
import { EmptyComponent, KpiComponent, PageHeaderComponent, SeverityComponent, StatusComponent } from '../shared/ui';

@Component({
  selector: 'nms-dashboard',
  imports: [DatePipe, RouterLink, KpiComponent, ChartComponent, StatusComponent, SeverityComponent, EmptyComponent, PageHeaderComponent, IconComponent],
  template: `
    <nms-page-header title="Network operations" [subtitle]="'Updated ' + (s()?.generated_at | date: 'HH:mm:ss')">
      <button class="btn-ghost" (click)="load()"><nms-icon name="refresh" [size]="15" />Refresh</button>
    </nms-page-header>
    @if (s(); as d) {
      <div class="grid grid-cols-2 gap-3 md:grid-cols-3 xl:grid-cols-6">
        <nms-kpi label="Devices" [value]="d.devices.total" [sub]="d.devices.unknown + ' pending · ' + d.devices.paused + ' paused'" icon="server" />
        <nms-kpi label="Online" [value]="d.devices.up" icon="check" color="emerald" [sub]="pct(d.devices.up, d.devices.total) + ' of fleet'" />
        <nms-kpi label="Warnings" [value]="d.devices.warning" icon="alert" color="amber" />
        <nms-kpi label="Offline" [value]="d.devices.down" icon="x" color="rose" />
        <nms-kpi label="Open incidents" [value]="d.incidents?.total ?? 0" icon="bell" color="rose" [sub]="(d.incidents?.unacknowledged ?? 0) + ' unacknowledged'" />
        <nms-kpi label="Avg latency" [value]="num(d.network.avg_latency_ms, 1, ' ms')" icon="activity" color="sky" [sub]="'loss ' + num(d.network.avg_packet_loss_pct, 2, '%')" />
        <nms-kpi label="Uplink in" [value]="bps(d.network.uplink_in_bps)" icon="download" color="brand" />
        <nms-kpi label="Uplink out" [value]="bps(d.network.uplink_out_bps)" icon="zap" color="violet" />
        <nms-kpi label="PPPoE sessions" [value]="d.sessions.pppoe_active" icon="users" color="brand" [sub]="d.sessions.ppp_active + ' PPP total'" />
        <nms-kpi label="VPN users" [value]="d.sessions.vpn_active" icon="key" color="violet" />
        <nms-kpi label="Wireless clients" [value]="d.sessions.wireless_clients" icon="wifi" color="sky" [sub]="d.sessions.dhcp_leases + ' DHCP leases'" />
        <nms-kpi label="CPU / RAM avg" [value]="num(d.network.avg_cpu_pct, 0, '%') + ' / ' + num(d.network.avg_memory_pct, 0, '%')" icon="server" color="amber" />
      </div>

      <div class="mt-4 grid gap-4 xl:grid-cols-3">
        <div class="card xl:col-span-2">
          <div class="card-title">Uplink bandwidth (6 h)</div>
          @if (uplinkChart(); as c) { <nms-chart [options]="c" [height]="260" /> }
          @else { <nms-empty icon="chart" text="Mark WAN/uplink interfaces as uplinks (device → interfaces) to see network-wide bandwidth." /> }
        </div>
        <div class="card">
          <div class="card-title">Fleet status</div>
          <nms-chart [options]="statusChart()" [height]="260" />
        </div>
      </div>

      <div class="mt-4 grid gap-4 xl:grid-cols-3">
        <div class="card xl:col-span-2">
          <div class="card-title">Device health <span class="text-xs font-normal text-slate-400">{{ devices().length }} devices · live</span></div>
          <div class="grid grid-cols-2 gap-2 sm:grid-cols-3 lg:grid-cols-4 2xl:grid-cols-5">
            @for (dv of devices(); track dv.id) {
              <a [routerLink]="['/devices', dv.id]" class="rounded-xl border px-3 py-2 transition hover:border-brand-400"
                 [class]="dv.status === 'down' ? 'border-rose-500/50 bg-rose-500/10' : dv.status === 'warning' ? 'border-amber-500/40 bg-amber-500/5' : 'border-ink-700 bg-ink-850'">
                <div class="truncate text-sm font-medium text-slate-100" [title]="dv.name">{{ dv.name }}</div>
                <div class="mt-1.5 flex items-center justify-between gap-2"><nms-status [value]="dv.status" />
                  <span class="whitespace-nowrap text-xs tabular-nums text-slate-400">{{ dv.latest?.['icmp.rtt_avg_ms'] != null ? num(dv.latest['icmp.rtt_avg_ms'], 1, ' ms') : '' }}</span></div>
                <div class="mono mt-1 truncate text-slate-400">{{ dv.management_ip }}</div>
              </a>
            } @empty { <nms-empty text="No devices yet — add one under Devices or run a discovery." icon="server" /> }
          </div>
        </div>
        <div class="card">
          <div class="card-title">Top interfaces (inbound)</div>
          @for (i of d.top_interfaces; track i.id) {
            <a [routerLink]="['/devices', i.device]" class="flex items-center justify-between border-b border-ink-800 py-1.5 text-sm last:border-0 hover:text-brand-300">
              <span class="truncate"><span class="text-slate-400">{{ i.device_name }}</span> {{ i.name }}</span>
              <span class="ml-2 whitespace-nowrap tabular-nums text-slate-300">{{ bps(i.in_bps) }}</span>
            </a>
          } @empty { <nms-empty text="No traffic data yet." icon="chart" /> }
        </div>
      </div>

      <div class="card mt-4">
        <div class="card-title">Recent events <a routerLink="/incidents" class="text-xs font-normal link">Incidents →</a></div>
        <div class="divide-y divide-ink-800">
          @for (e of events(); track e.id) {
            <div class="flex items-center gap-3 py-2 text-sm">
              <nms-sev [value]="e.severity" />
              <a [routerLink]="['/devices', e.device]" class="min-w-0 flex-1 truncate text-slate-200 hover:text-brand-300">{{ e.message }}</a>
              <span class="whitespace-nowrap text-xs text-slate-500">{{ e.created_at | date: 'MMM d HH:mm:ss' }}</span>
            </div>
          } @empty { <nms-empty text="No events yet." /> }
        </div>
      </div>
    } @else { <nms-empty text="Loading…" /> }`,
})
export class DashboardPage implements OnInit, OnDestroy {
  private api = inject(ApiService);
  private live = inject(LiveService);
  auth = inject(AuthService);
  s = signal<any | null>(null);
  devices = signal<any[]>([]);
  events = signal<any[]>([]);
  uplinkChart = signal<ChartOptions | null>(null);
  bps = bps;
  num = num;
  private sub?: Subscription;
  private timer: any;
  private reloadTimer: any;

  statusChart = computed<ChartOptions>(() => {
    const d = this.s()?.devices ?? {};
    const data = [
      { name: 'Up', value: d.up ?? 0, itemStyle: { color: '#34d399' } }, { name: 'Warning', value: d.warning ?? 0, itemStyle: { color: '#fbbf24' } },
      { name: 'Down', value: d.down ?? 0, itemStyle: { color: '#f43f5e' } }, { name: 'Unknown', value: d.unknown ?? 0, itemStyle: { color: '#64748b' } },
      { name: 'Paused', value: d.paused ?? 0, itemStyle: { color: '#38bdf8' } },
    ].filter((x) => x.value);
    return { tooltip: { trigger: 'item' }, legend: { bottom: 0, top: 'auto' }, series: [{ type: 'pie', radius: ['55%', '78%'], label: { show: false }, data }] };
  });

  ngOnInit() {
    this.load();
    this.timer = setInterval(() => this.load(), 30000);
    this.sub = this.live.messages.subscribe((m) => {
      if (m.event === 'device.update') {
        this.devices.update((l) => l.map((d) => (d.id === m.data.id ? { ...d, ...m.data } : d)));
        this.scheduleReload();
      } else if (m.event === 'device.event') {
        this.events.update((l) => [m.data, ...l].slice(0, 15));
      }
    });
  }

  ngOnDestroy() { clearInterval(this.timer); clearTimeout(this.reloadTimer); this.sub?.unsubscribe(); }

  private scheduleReload() {
    if (this.reloadTimer) return;
    this.reloadTimer = setTimeout(() => { this.reloadTimer = null; this.api.get<any>('dashboard/summary/').subscribe((r) => this.s.set(r)); }, 5000);
  }

  load() {
    this.api.get<any>('dashboard/summary/').subscribe((r) => { this.s.set(r); this.events.set(r.recent_events); });
    this.api.get<any>('devices/', { limit: 500, ordering: 'status' }).subscribe((r) => {
      const order: Record<string, number> = { down: 0, warning: 1, unknown: 2, up: 3, paused: 4 };
      this.devices.set([...r.results].sort((a, b) => order[a.status] - order[b.status] || a.name.localeCompare(b.name)));
    });
    if (!this.auth.restricted()) this.loadUplinks();
  }

  private loadUplinks() {
    this.api.get<any>('interfaces/', { is_uplink: true, limit: 8 }).subscribe((r) => {
      const ups = r.results;
      if (!ups.length) { this.uplinkChart.set(null); return; }
      const from = new Date(Date.now() - 6 * 3600e3).toISOString();
      forkJoin(ups.map((i: any) => this.api.get<any>('metrics/', { device: i.device, interface: i.id, name: 'if.in_bps,if.out_bps', from }))).subscribe((res) => {
        const series = (res as any[]).flatMap((m: any, idx: number) => m.series.map((s: any) => ({
          name: `${ups[idx].name} ${s.name === 'if.in_bps' ? 'in' : 'out'}`, data: s.points.map((p: any) => [p[0], p[1]]), area: s.name === 'if.in_bps',
        })));
        this.uplinkChart.set(lineOptions(series, bps));
      });
    });
  }

  pct(a: number, b: number) { return b ? `${Math.round((a / b) * 100)}%` : '—'; }
}
