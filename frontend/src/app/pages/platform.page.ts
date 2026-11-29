import { Component } from '@angular/core';
import { CrudComponent, CrudConfig } from '../shared/crud';

const PLAN_OPTS = ['free', 'pro', 'enterprise', 'msp'].map((v) => ({ value: v, label: v }));

@Component({
  selector: 'nms-platform',
  imports: [CrudComponent],
  template: `<nms-crud [cfg]="cfg" />`,
})
export class PlatformPage {
  // Staff-only API; the backend enforces is_staff. The role gate here only controls button visibility.
  cfg: CrudConfig = {
    title: 'Tenants & subscriptions', subtitle: 'Platform operators: change plans, apply custom device limits, suspend or cancel tenants.',
    endpoint: 'platform/organizations/', search: true, noDelete: true, writeRole: 'viewer',
    columns: [
      { key: 'name', label: 'Organisation' }, { key: 'kind', label: 'Type' }, { key: 'plan', label: 'Plan' },
      { key: 'subscription_status', label: 'Subscription' }, { key: 'devices', label: 'Devices' }, { key: 'members', label: 'Members' },
      { key: 'max_devices', label: 'Device override', fmt: (r) => (r.max_devices ? String(r.max_devices) : 'plan') }, { key: 'is_active', label: 'Active' },
    ],
    fields: [
      { key: 'plan', label: 'Plan', type: 'select', options: PLAN_OPTS },
      { key: 'subscription_status', label: 'Subscription', type: 'select', options: ['trialing', 'active', 'past_due', 'cancelled'].map((v) => ({ value: v, label: v })) },
      { key: 'trial_ends_at', label: 'Trial ends', type: 'datetime' },
      { key: 'max_devices', label: 'Device limit override (0 = plan)', type: 'number' },
      { key: 'is_active', label: 'Active (polling and access)', type: 'bool' },
    ],
  };
}
