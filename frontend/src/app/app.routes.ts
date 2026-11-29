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
      { path: 'dashboard', loadComponent: () => import('./pages/dashboard.page').then((m) => m.DashboardPage) },
      { path: 'devices', loadComponent: () => import('./pages/devices.page').then((m) => m.DevicesPage) },
      { path: 'devices/:id', loadComponent: () => import('./pages/device-detail.page').then((m) => m.DeviceDetailPage) },
      { path: 'topology', loadComponent: () => import('./pages/topology.page').then((m) => m.TopologyPage) },
      { path: 'designer', loadComponent: () => import('./pages/designer.page').then((m) => m.DesignerPage) },
      { path: 'traffic', loadComponent: () => import('./pages/traffic.page').then((m) => m.TrafficPage) },
      { path: 'checks', loadComponent: () => import('./pages/checks.page').then((m) => m.ChecksPage) },
      { path: 'incidents', loadComponent: () => import('./pages/incidents.page').then((m) => m.IncidentsPage) },
      { path: 'incidents/:id', loadComponent: () => import('./pages/incidents.page').then((m) => m.IncidentsPage) },
      { path: 'alerting', loadComponent: () => import('./pages/alerting.page').then((m) => m.AlertingPage) },
      { path: 'reports', loadComponent: () => import('./pages/reports.page').then((m) => m.ReportsPage) },
      { path: 'security', loadComponent: () => import('./pages/security.page').then((m) => m.SecurityPage) },
      { path: 'discovery', loadComponent: () => import('./pages/discovery.page').then((m) => m.DiscoveryPage) },
      { path: 'settings', loadComponent: () => import('./pages/settings.page').then((m) => m.SettingsPage) },
      { path: 'platform', canActivate: [staffGuard], loadComponent: () => import('./pages/platform.page').then((m) => m.PlatformPage) },
    ],
  },
  { path: '**', redirectTo: '' },
];
