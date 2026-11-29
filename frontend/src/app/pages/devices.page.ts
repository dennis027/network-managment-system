import { Component, computed, signal } from '@angular/core';
import { ago } from '../core/format';
import { CrudComponent, CrudConfig } from '../shared/crud';

const STATUSES = ['', 'down', 'warning', 'up', 'unknown', 'paused'];
const opt = (xs: string[][]) => xs.map(([value, label]) => ({ value, label }));

export const DEVICE_FIELDS = [
  { key: 'name', label: 'Name' },
  { key: 'management_ip', label: 'Management IP', help: 'Must be inside one of your authorised networks.' },
  { key: 'device_type', label: 'Type', type: 'select' as const, default: 'router', options: opt([['router', 'Router'], ['switch', 'Switch'], ['firewall', 'Firewall'], ['access_point', 'Access point'], ['vpn_gateway', 'VPN gateway'], ['server', 'Server'], ['other', 'Other']]) },
  { key: 'vendor', label: 'Vendor', type: 'select' as const, default: 'unknown', options: opt([['unknown', 'Detect automatically'], ['mikrotik', 'MikroTik'], ['cisco', 'Cisco'], ['ubiquiti', 'Ubiquiti'], ['tplink', 'TP-Link'], ['juniper', 'Juniper'], ['linux', 'Linux'], ['fortinet', 'Fortinet'], ['huawei', 'Huawei'], ['arista', 'Arista'], ['other', 'Other']]) },
  { key: 'site', label: 'Site', type: 'select' as const, source: { endpoint: 'sites/' } },
  { key: 'monitoring_profile', label: 'Monitoring profile', type: 'select' as const, source: { endpoint: 'monitoring-profiles/' }, help: 'Empty = organisation default' },
  { key: 'snmp_credential', label: 'SNMP credential', type: 'select' as const, source: { endpoint: 'credentials/', filter: (r: any) => r.kind.startsWith('snmp'), label: (r: any) => `${r.name} (${r.kind === 'snmp_v3' ? 'v3' : 'v2c'})` } },
  { key: 'routeros_credential', label: 'RouterOS API credential', type: 'select' as const, source: { endpoint: 'credentials/', params: { kind: 'routeros' } } },
  { key: 'ssh_credential', label: 'SSH credential (config backups)', type: 'select' as const, source: { endpoint: 'credentials/', params: { kind: 'ssh' } } },
  { key: 'groups', label: 'Groups', type: 'multi' as const, source: { endpoint: 'device-groups/' } },
  { key: 'tags', label: 'Tags', type: 'list' as const },
  { key: 'hostname', label: 'Hostname (informational)' },
  { key: 'flow_enabled', label: 'Accept NetFlow / IPFIX / sFlow from this device', type: 'bool' as const },
  { key: 'flow_sampling_rate', label: 'Flow sampling rate (1 = unsampled)', type: 'number' as const, showIf: (m: any) => m.flow_enabled },
  { key: 'monitoring_enabled', label: 'Monitoring enabled', type: 'bool' as const, default: true },
];

@Component({
  selector: 'nms-devices',
  imports: [CrudComponent],
  template: `
    <div class="mb-3 flex flex-wrap gap-1">
      @for (s of statuses; track s) {
        <button class="btn-ghost btn-sm capitalize" [class.!border-brand-400]="status() === s" [class.!text-brand-300]="status() === s" (click)="status.set(s)">{{ s || 'all' }}</button>
      }
    </div>
    @for (c of [cfg()]; track c.params?.['status']) { <nms-crud [cfg]="c" /> }`,
})
export class DevicesPage {
  statuses = STATUSES;
  status = signal('');
  cfg = computed<CrudConfig>(() => ({
    title: 'Devices',
    subtitle: 'Routers, switches, access points and servers under monitoring.',
    endpoint: 'devices/',
    search: true,
    params: { status: this.status(), ordering: 'name' },
    columns: [
      { key: 'name', label: 'Name', link: (r) => ['/devices', r.id] },
      { key: 'status', label: 'Status', status: true },
      { key: 'management_ip', label: 'IP', mono: true },
      { key: 'vendor', label: 'Vendor / model', fmt: (r) => [r.vendor, r.model].filter((x) => x && x !== 'unknown').join(' · ') || '—' },
      { key: 'os_version', label: 'Software' },
      { key: 'site_name', label: 'Site' },
      { key: 'latest', label: 'Latency', fmt: (r) => (r.latest?.['icmp.rtt_avg_ms'] != null ? `${r.latest['icmp.rtt_avg_ms'].toFixed(1)} ms` : '—') },
      { key: 'latest', label: 'CPU', fmt: (r) => (r.latest?.['cpu.load_pct'] != null ? `${Math.round(r.latest['cpu.load_pct'])}%` : '—') },
      { key: 'last_seen_at', label: 'Last seen', fmt: (r) => ago(r.last_seen_at) },
    ],
    fields: DEVICE_FIELDS,
    noDelete: false,
  }));
}
