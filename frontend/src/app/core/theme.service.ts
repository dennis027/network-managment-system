import { Injectable, signal } from '@angular/core';

/** Light/dark theme. Follows the OS until the user picks one (same behaviour as KodiDesk). */
@Injectable({ providedIn: 'root' })
export class ThemeService {
  dark = signal(document.documentElement.classList.contains('dark'));
  toggle() {
    this.dark.set(!this.dark());
    try { localStorage.setItem('nms.theme', this.dark() ? 'dark' : 'light'); } catch { /* private mode */ }
    document.documentElement.classList.toggle('dark', this.dark());
  }
}
