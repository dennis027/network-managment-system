import { DatePipe } from '@angular/common';
import { Component, OnInit, inject, signal } from '@angular/core';
import { RouterLink } from '@angular/router';
import { ApiService } from '../core/api.service';
import { ago } from '../core/format';
import { CrudComponent, CrudConfig } from '../shared/crud';
import { EmptyComponent, PageHeaderComponent, SeverityComponent } from '../shared/ui';

const SECURITY_KINDS = 'new_mac,firewall_change,config_change,vpn_connected,vpn_disconnected,host_key_changed,identity_change,version_change';

@Component({
  selector: 'nms-security',
  imports: [DatePipe, RouterLink, CrudComponent, PageHeaderComponent, SeverityComponent, EmptyComponent],
  template: `
    <div class="mb-4 flex overflow-x-auto border-b border-ink-700">
      @for (t of tabs; track t[0]) { <button class="tab" [class.tab-active]="tab() === t[0]" (click)="tab.set(t[0])">{{ t[1] }}</button> }
    </div>
    @switch (tab()) {
      @case ('timeline') {
        <nms-page-header title="Security timeline" subtitle="New devices, firewall and configuration changes, VPN logins, host-key and hardware changes. Network visibility — not an IDS/SIEM." />
        <div class="card divide-y divide-ink-800 !py-2">
          @for (e of events(); track e.id) {
            <div class="flex items-center gap-3 py-2 text-sm">
              <nms-sev [value]="e.severity" /><span class="chip bg-ink-800 text-slate-400">{{ e.kind.replace('_', ' ') }}</span>
              <a class="min-w-0 flex-1 truncate text-slate-200 hover:text-brand-300" [routerLink]="['/devices', e.device]">{{ e.message }}</a>
              <span class="whitespace-nowrap text-xs text-slate-500">{{ e.created_at | date: 'MMM d HH:mm' }}</span>
            </div>
          } @empty { <nms-empty text="No security-relevant events." icon="shield" /> }
        </div>
      }
      @case ('macs') { <nms-crud [cfg]="macs" /> }
      @case ('firewall') { <nms-crud [cfg]="routers" /> }
    }`,
})
export class SecurityPage implements OnInit {
  private api = inject(ApiService);
  tabs = [['timeline', 'Timeline'], ['macs', 'Known devices (MAC)'], ['firewall', 'Router configuration']];
  tab = signal('timeline');
  events = signal<any[]>([]);
  macs: CrudConfig = {
    title: 'Known devices', subtitle: 'Every MAC address seen in ARP, DHCP or wireless tables. Untrusted entries are listed first.', endpoint: 'known-macs/',
    search: true, writeRole: 'operator', noDelete: true, noEdit: true, params: { ordering: 'trusted' },
    columns: [
      { key: 'mac_address', label: 'MAC', mono: true }, { key: 'ip_address', label: 'IP', mono: true }, { key: 'hostname', label: 'Hostname' },
      { key: 'source', label: 'Seen via' }, { key: 'first_seen', label: 'First seen', fmt: (r) => new Date(r.first_seen).toLocaleString() },
      { key: 'last_seen', label: 'Last seen', fmt: (r) => ago(r.last_seen) }, { key: 'trusted', label: 'Trusted' },
    ],
    rowActions: [{ label: 'Toggle trust', role: 'operator', run: (r, ctx) => ctx.api.patch(`known-macs/${r.id}/`, { trusted: !r.trusted }).subscribe(() => ctx.load()) }],
  };
  routers: CrudConfig = {
    title: 'Router configuration visibility', subtitle: 'Read over the RouterOS API every poll; a fingerprint change raises a firewall-change event.', endpoint: 'router-states/', readonly: true,
    columns: [
      { key: 'device_name', label: 'Device', link: (r) => ['/devices', r.device] }, { key: 'filter_rules', label: 'Filter rules' }, { key: 'nat_rules', label: 'NAT rules' },
      { key: 'address_list_entries', label: 'Address-list entries' }, { key: 'routes', label: 'Routes' }, { key: 'simple_queues', label: 'Simple queues' },
      { key: 'firewall_sha256', label: 'Firewall fingerprint', mono: true, fmt: (r) => r.firewall_sha256.slice(0, 16) }, { key: 'updated_at', label: 'Checked', fmt: (r) => ago(r.updated_at) },
    ],
  };

  ngOnInit() { this.api.get<any>('events/', { kind__in: SECURITY_KINDS, limit: 200 }).subscribe((r) => this.events.set(r.results)); }
}
