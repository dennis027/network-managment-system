import { AfterViewInit, Component, ElementRef, OnDestroy, effect, inject, input, viewChild } from '@angular/core';
import { BarChart, LineChart, PieChart } from 'echarts/charts';
import { DataZoomComponent, GridComponent, LegendComponent, TooltipComponent } from 'echarts/components';
import * as echarts from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { ThemeService } from '../core/theme.service';

echarts.use([LineChart, BarChart, PieChart, GridComponent, TooltipComponent, LegendComponent, DataZoomComponent, CanvasRenderer]);

export type ChartOptions = echarts.EChartsCoreOption;
export const PALETTE = ['#465fff', '#12b76a', '#f79009', '#f04438', '#0ba5ec', '#7a5af8', '#ee46bc', '#15b79e'];

export function cssRgb(name: string) {
  const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim().split(/\s+/).join(',');
  return v ? `rgb(${v})` : '#94a3b8';
}

/** Thin ECharts wrapper: themed axes/tooltip, resizes with its container. */
@Component({
  selector: 'nms-chart',
  template: `<div #el class="w-full" [style.height.px]="height()"></div>`,
})
export class ChartComponent implements AfterViewInit, OnDestroy {
  options = input.required<ChartOptions>();
  height = input(260);
  private el = viewChild.required<ElementRef<HTMLDivElement>>('el');
  private theme = inject(ThemeService);
  private chart: echarts.ECharts | null = null;
  private ro?: ResizeObserver;

  constructor() {
    effect(() => {
      const opts = this.options();
      this.theme.dark();
      if (this.chart) this.chart.setOption(this.themed(opts), { notMerge: true });
    });
  }

  ngAfterViewInit() {
    this.chart = echarts.init(this.el().nativeElement, undefined, { renderer: 'canvas' });
    this.chart.setOption(this.themed(this.options()));
    this.ro = new ResizeObserver(() => this.chart?.resize());
    this.ro.observe(this.el().nativeElement);
  }

  ngOnDestroy() { this.ro?.disconnect(); this.chart?.dispose(); }

  private themed(opts: ChartOptions): ChartOptions {
    const text = cssRgb('--slate-400'), grid = cssRgb('--ink-700'), bg = cssRgb('--ink-850');
    const axis = (a: any) => (Array.isArray(a) ? a : a ? [a] : []).map((x: any) => ({
      axisLine: { lineStyle: { color: grid } }, axisLabel: { color: text, fontSize: 11 }, splitLine: { lineStyle: { color: grid, type: 'dashed' } }, ...x }));
    const o: any = { ...opts };
    return {
      color: PALETTE, textStyle: { color: text }, animationDuration: 300,
      grid: { left: 8, right: 12, top: 28, bottom: 8, containLabel: true, ...(o.grid ?? {}) },
      tooltip: { backgroundColor: bg, borderColor: grid, textStyle: { color: cssRgb('--slate-200'), fontSize: 12 }, ...(o.tooltip ?? {}) },
      legend: o.legend ? { textStyle: { color: text }, top: 0, ...o.legend } : undefined,
      ...o,
      ...(o.xAxis ? { xAxis: axis(o.xAxis) } : {}),
      ...(o.yAxis ? { yAxis: axis(o.yAxis) } : {}),
    };
  }
}

/** Helper: time-series line options. */
export function lineOptions(series: { name: string; data: [string | number, number][]; area?: boolean }[], fmt: (v: number) => string = (v) => `${v}`): ChartOptions {
  return {
    tooltip: { trigger: 'axis', valueFormatter: (v: number) => fmt(v) },
    legend: series.length > 1 ? {} : undefined,
    xAxis: { type: 'time' },
    yAxis: { type: 'value', axisLabel: { formatter: (v: number) => fmt(v) } },
    series: series.map((s) => ({ name: s.name, type: 'line', showSymbol: false, smooth: 0.2, data: s.data, areaStyle: s.area ? { opacity: 0.12 } : undefined, lineStyle: { width: 1.6 } })),
  };
}
