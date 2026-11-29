import { ActivatedRoute, Router as NgRouter } from '@angular/router';
import { Component, inject, signal } from '@angular/core';
import { CrudComponent, CrudConfig } from '../shared/crud';

const EVENT_KINDS = ['reboot', 'link_down', 'link_up', 'version_change', 'identity_change', 'poll_error', 'new_mac', 'vpn_connected', 'vpn_disconnected',
  'firewall_change', 'config_change', 'host_key_changed', 'check_failed', 'threshold', 'discovered'];
const opts = (xs: string[]) => xs.map((v) => ({ value: v, label: v.replace(/_/g, ' ') }));
const SEV = opts(['info', 'warning', 'critical']);
const scope = [
  { key: 'all_devices', label: 'Applies to all devices', type: 'bool' as const, default: true },
  { key: 'groups', label: 'Groups', type: 'multi' as const, source: { endpoint: 'device-groups/' }, showIf: (m: any) => !m.all_devices },
  { key: 'sites', label: 'Sites', type: 'multi' as const, source: { endpoint: 'sites/' }, showIf: (m: any) => !m.all_devices },
  { key: 'devices', label: 'Devices', type: 'multi' as const, source: { endpoint: 'devices/' }, showIf: (m: any) => !m.all_devices },
];

const RULES: CrudConfig = {
  title: 'Alert rules',
  subtitle: 'Status, metric-threshold and event rules. Incidents de-duplicate per device and close automatically on recovery.',
  endpoint: 'alert-rules/',
  columns: [
    { key: 'name', label: 'Name' }, { key: 'trigger', label: 'Trigger', fmt: (r) => r.trigger.replace('_', ' ') },
    { key: 'cond', label: 'Condition', fmt: (r) => r.trigger === 'metric' ? `${r.metric} ${r.operator} ${r.threshold} (×${r.for_cycles})` : r.trigger === 'event' ? r.event_kinds.join(', ') : (r.statuses?.length ? r.statuses : ['down']).join(', ') },
    { key: 'severity', label: 'Severity' }, { key: 'enabled', label: 'Enabled' },
  ],
  fields: [
    { key: 'name', label: 'Name' },
    { key: 'trigger', label: 'Trigger', type: 'select', default: 'device_status', options: [{ value: 'device_status', label: 'Device status' }, { value: 'metric', label: 'Metric threshold' }, { value: 'event', label: 'Device event' }] },
    { key: 'severity', label: 'Severity', type: 'select', default: 'warning', options: SEV },
    { key: 'statuses', label: 'Statuses', type: 'multi', default: ['down'], options: opts(['down', 'warning']), showIf: (m) => m.trigger === 'device_status' },
    { key: 'metric', label: 'Metric', type: 'select', showIf: (m) => m.trigger === 'metric', options: opts(['cpu.load_pct', 'mem.used_pct', 'disk.used_pct', 'temperature.c', 'cpu.temperature_c', 'icmp.rtt_avg_ms', 'icmp.loss_pct', 'icmp.jitter_ms', 'if.util_pct', 'if.in_bps', 'if.out_bps', 'ppp.active_sessions', 'wireless.clients', 'wireless.signal_avg_dbm', 'firewall.connections']) },
    { key: 'operator', label: 'Operator', type: 'select', default: '>=', options: opts(['>', '>=', '<', '<=']), showIf: (m) => m.trigger === 'metric' },
    { key: 'threshold', label: 'Threshold', type: 'number', showIf: (m) => m.trigger === 'metric' },
    { key: 'for_cycles', label: 'Consecutive minutes before firing', type: 'number', default: 3, showIf: (m) => m.trigger === 'metric' },
    { key: 'event_kinds', label: 'Event kinds', type: 'multi', options: opts(EVENT_KINDS), showIf: (m) => m.trigger === 'event' },
    { key: 'auto_resolve_minutes', label: 'Auto-resolve after quiet minutes', type: 'number', default: 60, showIf: (m) => m.trigger === 'event' },
    ...scope,
    { key: 'tags', label: 'Only devices with tags', type: 'list' },
    { key: 'channels', label: 'Notify channels', type: 'multi', source: { endpoint: 'notification-channels/' } },
    { key: 'escalation_channels', label: 'Escalation channels', type: 'multi', source: { endpoint: 'notification-channels/' } },
    { key: 'escalate_after_minutes', label: 'Escalate if unacknowledged after (min)', type: 'number' },
    { key: 'repeat_minutes', label: 'Repeat notification every (min)', type: 'number' },
    { key: 'enabled', label: 'Enabled', type: 'bool', default: true },
  ],
};

const CHANNELS: CrudConfig = {
  title: 'Notification channels',
  subtitle: 'Secrets (bot tokens, API keys, signing secrets) are encrypted and never shown again.',
  endpoint: 'notification-channels/',
  columns: [
    { key: 'name', label: 'Name' }, { key: 'kind', label: 'Kind' }, { key: 'min_severity', label: 'Min severity' }, { key: 'enabled', label: 'Enabled' },
    { key: 'last_used_at', label: 'Last used', fmt: (r) => r.last_used_at?.slice(0, 16).replace('T', ' ') ?? '—' }, { key: 'last_error', label: 'Last error' },
  ],
  rowActions: [{ label: 'Send test', run: (r, ctx) => ctx.api.post<any>(`notification-channels/${r.id}/test/`).subscribe({
    next: () => ctx.toast.ok('Test sent'), error: (e) => ctx.toast.error(e.error?.error ?? 'Test failed') }) }],
  fields: [
    { key: 'name', label: 'Name' },
    { key: 'kind', label: 'Kind', type: 'select', default: 'email', createOnly: true, options: [
      { value: 'email', label: 'Email' }, { value: 'telegram', label: 'Telegram' }, { value: 'webhook', label: 'Webhook (signed)' },
      { value: 'sms', label: 'SMS' }, { value: 'in_app', label: 'In-app inbox' }] },
    { key: 'min_severity', label: 'Minimum severity', type: 'select', default: 'warning', options: SEV },
    { key: 'config.recipients', label: 'Recipients', type: 'list', showIf: (m) => m.kind === 'email' },
    { key: 'config.chat_id', label: 'Telegram chat id', showIf: (m) => m.kind === 'telegram' },
    { key: 'secret.bot_token', label: 'Bot token', type: 'secret', showIf: (m) => m.kind === 'telegram' },
    { key: 'config.url', label: 'URL (https)', showIf: (m) => m.kind === 'webhook' || (m.kind === 'sms' && m['config.provider'] === 'generic'), wide: true },
    { key: 'secret.signing_secret', label: 'Signing secret (HMAC-SHA256 → X-DEN-Signature)', type: 'secret', showIf: (m) => m.kind === 'webhook' },
    { key: 'config.provider', label: 'SMS provider', type: 'select', default: 'africastalking', showIf: (m) => m.kind === 'sms',
      options: [{ value: 'africastalking', label: "Africa's Talking" }, { value: 'twilio', label: 'Twilio' }, { value: 'generic', label: 'Generic HTTP' }] },
    { key: 'config.numbers', label: 'Phone numbers (E.164)', type: 'list', showIf: (m) => m.kind === 'sms', placeholder: '+254712345678' },
    { key: 'config.username', label: "Africa's Talking username", showIf: (m) => m.kind === 'sms' && m['config.provider'] === 'africastalking' },
    { key: 'config.sender_id', label: 'Sender ID (optional)', showIf: (m) => m.kind === 'sms' && m['config.provider'] === 'africastalking' },
    { key: 'secret.api_key', label: 'API key', type: 'secret', showIf: (m) => m.kind === 'sms' && m['config.provider'] === 'africastalking' },
    { key: 'config.account_sid', label: 'Twilio account SID', showIf: (m) => m.kind === 'sms' && m['config.provider'] === 'twilio' },
    { key: 'config.from_number', label: 'Twilio from number', showIf: (m) => m.kind === 'sms' && m['config.provider'] === 'twilio' },
    { key: 'secret.auth_token', label: 'Twilio auth token', type: 'secret', showIf: (m) => m.kind === 'sms' && m['config.provider'] === 'twilio' },
    { key: 'secret.token', label: 'Bearer token', type: 'secret', showIf: (m) => m.kind === 'sms' && m['config.provider'] === 'generic' },
    { key: 'config.min_role', label: 'Deliver to members with role ≥', type: 'select', default: 'operator', options: opts(['viewer', 'operator', 'admin', 'owner']), showIf: (m) => m.kind === 'in_app' },
    { key: 'enabled', label: 'Enabled', type: 'bool', default: true },
  ],
};

const MAINT: CrudConfig = {
  title: 'Maintenance windows',
  subtitle: 'Incidents opened during a window are recorded but not notified.',
  endpoint: 'maintenance-windows/',
  writeRole: 'operator',
  columns: [
    { key: 'name', label: 'Name' }, { key: 'starts_at', label: 'Starts', fmt: (r) => new Date(r.starts_at).toLocaleString() },
    { key: 'ends_at', label: 'Ends', fmt: (r) => new Date(r.ends_at).toLocaleString() }, { key: 'active', label: 'Active now' }, { key: 'reason', label: 'Reason' },
  ],
  fields: [{ key: 'name', label: 'Name' }, { key: 'reason', label: 'Reason', wide: true },
    { key: 'starts_at', label: 'Starts', type: 'datetime' }, { key: 'ends_at', label: 'Ends', type: 'datetime' }, ...scope.map((f) => ({ ...f, default: f.key === 'all_devices' ? false : f.default }))],
};

const LOG: CrudConfig = {
  title: 'Notification log', endpoint: 'notifications/', readonly: true,
  columns: [
    { key: 'created_at', label: 'Time', fmt: (r) => new Date(r.created_at).toLocaleString() }, { key: 'channel_name', label: 'Channel' },
    { key: 'reason', label: 'Reason' }, { key: 'status', label: 'Status', status: true }, { key: 'attempts', label: 'Attempts' }, { key: 'error', label: 'Error' },
  ],
};

@Component({
  selector: 'nms-alerting',
  imports: [CrudComponent],
  template: `
    <div class="segmented mb-5">
      @for (t of tabs; track t[0]) { <button class="tab" [class.tab-active]="tab() === t[0]" (click)="setTab(t[0])">{{ t[1] }}</button> }
    </div>
    @switch (tab()) {
      @case ('rules') { <nms-crud [cfg]="rules" /> }
      @case ('channels') { <nms-crud [cfg]="channels" /> }
      @case ('maintenance') { <nms-crud [cfg]="maint" /> }
      @case ('log') { <nms-crud [cfg]="log" /> }
    }`,
})
export class AlertingPage {
  private route = inject(ActivatedRoute);
  private ngRouter = inject(NgRouter);
  constructor() { this.route.queryParamMap.subscribe((q) => { const t = q.get('tab'); if (t) this.tab.set(t); }); }
  setTab(t: string) { this.tab.set(t); this.ngRouter.navigate([], { queryParams: { tab: t }, replaceUrl: true }); }
  tabs = [['rules', 'Alert rules'], ['channels', 'Where alerts go'], ['maintenance', 'Maintenance windows'], ['log', 'Delivery log']];
  tab = signal('rules');
  rules = RULES; channels = CHANNELS; maint = MAINT; log = LOG;
}
