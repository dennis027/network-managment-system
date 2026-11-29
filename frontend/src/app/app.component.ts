import { Component } from '@angular/core';
import { RouterOutlet } from '@angular/router';
import { ToastHostComponent } from './shared/toast';

@Component({
  selector: 'nms-root',
  imports: [RouterOutlet, ToastHostComponent],
  template: `<router-outlet /><nms-toasts />`,
})
export class AppComponent {}
