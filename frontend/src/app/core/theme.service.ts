import { Injectable, signal } from '@angular/core';

@Injectable({ providedIn: 'root' })
export class ThemeService {
  dark = signal(localStorage.getItem('nms.theme') !== 'light');
  constructor() { this.apply(); }
  toggle() { this.dark.set(!this.dark()); try { localStorage.setItem('nms.theme', this.dark() ? 'dark' : 'light'); } catch { /* private mode */ } this.apply(); }
  private apply() { document.documentElement.classList.toggle('dark', this.dark()); }
}
