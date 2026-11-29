import { Routes } from '@angular/router';
import { authGuard, staffGuard } from './core/auth.guard';
import { ShellComponent } from './shell.component';

export const routes: Routes = [
  { path: 'login', loadComponent: () => import('./pages/auth.page').then((m) => m.AuthPage) },
  {
    path: '',
    component: ShellComponent,
    canActivate: [authGuard],
    children: [
      { path: '', pathMatch: 'full', redirectTo: 'dashboard' },
      { path: 'dashboard', title: 'Dashboard', data: { title: 'Dashboard' }, loadComponent: () => import('./pages/dashboard.page').then((m) => m.DashboardPage) },
      { path: 'devices', title: 'Devices', data: { title: 'Devices' }, loadComponent: () => import('./pages/devices.page').then((m) => m.DevicesPage) },
      { path: 'devices/:id', title: 'Device', data: { title: 'Device' }, loadComponent: () => import('./pages/device-detail.page').then((m) => m.DeviceDetailPage) },
      { path: 'topology', title: 'Topology', data: { title: 'Topology' }, loadComponent: () => import('./pages/topology.page').then((m) => m.TopologyPage) },
      { path: 'designer', title: 'Network designer', data: { title: 'Network designer' }, loadComponent: () => import('./pages/designer.page').then((m) => m.DesignerPage) },
      { path: 'traffic', title: 'Traffic analytics', data: { title: 'Traffic analytics' }, loadComponent: () => import('./pages/traffic.page').then((m) => m.TrafficPage) },
      { path: 'checks', title: 'Service checks', data: { title: 'Service checks' }, loadComponent: () => import('./pages/checks.page').then((m) => m.ChecksPage) },
      { path: 'incidents', title: 'Incidents', data: { title: 'Incidents' }, loadComponent: () => import('./pages/incidents.page').then((m) => m.IncidentsPage) },
      { path: 'incidents/:id', title: 'Incidents', data: { title: 'Incidents' }, loadComponent: () => import('./pages/incidents.page').then((m) => m.IncidentsPage) },
      { path: 'alerting', title: 'Alerting', data: { title: 'Alerting' }, loadComponent: () => import('./pages/alerting.page').then((m) => m.AlertingPage) },
      { path: 'reports', title: 'Reports & SLA', data: { title: 'Reports & SLA' }, loadComponent: () => import('./pages/reports.page').then((m) => m.ReportsPage) },
      { path: 'security', title: 'Security', data: { title: 'Security' }, loadComponent: () => import('./pages/security.page').then((m) => m.SecurityPage) },
      { path: 'discovery', title: 'Discovery', data: { title: 'Discovery' }, loadComponent: () => import('./pages/discovery.page').then((m) => m.DiscoveryPage) },
      { path: 'settings', title: 'Settings', data: { title: 'Settings' }, loadComponent: () => import('./pages/settings.page').then((m) => m.SettingsPage) },
      { path: 'platform', title: 'Tenants & plans', data: { title: 'Tenants & plans' }, canActivate: [staffGuard], loadComponent: () => import('./pages/platform.page').then((m) => m.PlatformPage) },
    ],
  },
  { path: '**', redirectTo: '' },
];
