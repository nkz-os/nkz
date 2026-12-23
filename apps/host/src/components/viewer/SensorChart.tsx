import React, { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Chart as ChartJS, Filler, LinearScale, LineElement, PointElement, Tooltip } from 'chart.js';
import type { ChartData, ChartOptions } from 'chart.js';
import annotationPlugin from 'chartjs-plugin-annotation';
import { Line } from 'react-chartjs-2';
import { format } from 'date-fns';
import { ca, enGB, es, eu, fr, pt } from 'date-fns/locale';
import { Button, Input, Spinner } from '@nekazari/ui-kit';
import { useI18n } from '@/context/I18nContext';
import { useViewer } from '@/context/ViewerContext';
import { useSensorSeries } from '@/hooks/useSensorSeries';
import { DeviceReading, formatValue } from '@/utils/deviceMeasurement';
import { gapLimit, Preset, PRESET_NAMES, Span, timeTicks } from '@/utils/sensorSeries';

ChartJS.register(LinearScale, PointElement, LineElement, Filler, Tooltip, annotationPlugin);

const LOCALES: Record<string, typeof es> = { ca, en: enGB, es, eu, fr, pt };
const DAY = 86_400_000;

interface Ink { line: string; band: string; text: string; grid: string }

/** The theme's colours around an element: a canvas cannot use CSS variables. */
function useInk(ref: React.RefObject<HTMLElement | null>): Ink | null {
  const [ink, setInk] = useState<Ink | null>(null);
  // On every render, because the theme changes without a property of this component changing.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useLayoutEffect(() => {
    if (!ref.current) return;
    const css = getComputedStyle(ref.current);
    const v = (name: string) => css.getPropertyValue(`--nkz-color-${name}`).trim();
    const next = { line: v('info'), band: `rgb(${v('info-rgb')} / 0.18)`, text: v('text-secondary'), grid: v('border') };
    setInk((old) => (JSON.stringify(old) === JSON.stringify(next) ? old : next));
  });
  return ink;
}

/** How one magnitude of a sensor has been, with the minimum and maximum of each step as a band. */
export const SensorChart: React.FC<{ deviceId: string; reading: DeviceReading; name: string }> = ({ deviceId, reading, name }) => {
  const { t, language } = useI18n();
  const { currentDate, setCurrentDate } = useViewer();
  const [range, setRange] = useState<Preset | Span>('2h');
  const [asking, setAsking] = useState(false);
  const [draft, setDraft] = useState({ from: '', to: '' });
  const { points, span, failed } = useSensorSeries(deviceId, reading, range);
  const box = useRef<HTMLDivElement>(null);
  const ink = useInk(box);

  const locale = LOCALES[language] ?? enGB;
  const unit = reading.unit ? ` ${reading.unit}` : '';
  const wanted = { from: new Date(draft.from).getTime(), to: new Date(draft.to).getTime() };
  const badRange = draft.from !== '' && draft.to !== '' && !(wanted.from < wanted.to);

  const data = useMemo<ChartData<'line'>>(() => {
    const xy = (pick: (p: NonNullable<typeof points>[number]) => number | null) =>
      (points ?? []).flatMap((p) => { const y = pick(p); return y === null ? [] : [{ x: p.t, y }]; });
    const spanGaps = gapLimit(points ?? []) || true;
    const line = { spanGaps, tension: 0, pointRadius: 0, pointHitRadius: 0 };
    return {
      datasets: [
        { ...line, data: xy((p) => p.value), borderColor: ink?.line, borderWidth: 2, backgroundColor: ink?.line,
          pointRadius: (points?.length ?? 0) < 40 ? 3 : 0, pointHoverRadius: 4, pointHitRadius: 8 },
        { ...line, data: xy((p) => p.high), borderWidth: 0, backgroundColor: ink?.band, fill: '+1', pointHoverRadius: 0 },
        { ...line, data: xy((p) => p.low), borderWidth: 0, pointHoverRadius: 0 },
      ],
    };
  }, [points, ink]);

  const options = useMemo<ChartOptions<'line'>>(() => {
    const ticks = span ? timeTicks(span) : [];
    const midnights = new Set(ticks.filter((k) => k.midnight).map((k) => k.t));
    const long = span !== null && span.to - span.from > 8 * DAY;
    const tickText = (ms: number) => format(ms, midnights.has(ms) ? (long ? 'd MMM' : 'EEE d') : 'HH:mm', { locale });
    const cursor = currentDate.getTime();
    return {
      responsive: true, maintainAspectRatio: false, animation: false,
      interaction: { mode: 'nearest', axis: 'x', intersect: false },
      onClick: (_event, elements) => {
        const hit = elements.find((e) => e.datasetIndex === 0);
        if (hit && points?.[hit.index]) setCurrentDate(new Date(points[hit.index].t));
      },
      scales: {
        x: {
          type: 'linear', min: span?.from, max: span?.to,
          afterBuildTicks: (axis) => { axis.ticks = ticks.map((k) => ({ value: k.t, major: k.midnight })); },
          ticks: { color: ink?.text, autoSkip: false, maxRotation: 0, callback: (v) => tickText(Number(v)), font: { size: 11 } },
          grid: { color: ink?.grid, lineWidth: (c) => (midnights.has(c.tick?.value) && !long ? 2 : 1) },
          border: { color: ink?.grid },
        },
        y: {
          ticks: { color: ink?.text, maxTicksLimit: 6, font: { size: 11 }, callback: (v) => formatValue(Number(v), language) },
          grid: { color: ink?.grid }, border: { display: false },
        },
      },
      plugins: {
        legend: { display: false },
        tooltip: {
          displayColors: false,
          filter: (item) => item.datasetIndex === 0,
          callbacks: {
            title: (items) => (items[0] ? format(Number(items[0].parsed.x), 'EEE d MMM yyyy, HH:mm', { locale }) : ''),
            label: (item) => `${formatValue(Number(item.parsed.y), language)}${unit}`,
            afterLabel: (item) => {
              const p = points?.[item.dataIndex];
              return p && p.low !== null && p.high !== null && p.low !== p.high
                ? t('viewer.chart.extremes', { low: formatValue(p.low, language), high: formatValue(p.high, language) }) : '';
            },
          },
        },
        annotation: {
          annotations: span && cursor >= span.from && cursor <= span.to
            ? { cursor: { type: 'line', xMin: cursor, xMax: cursor, borderColor: ink?.text, borderWidth: 1, borderDash: [4, 4] } } : {},
        },
      },
    };
  }, [span, points, ink, currentDate, setCurrentDate, language, locale, unit, t]);

  const choice = (active: boolean) => `px-2 py-1 text-xs ${active ? 'bg-nkz-info-soft text-nkz-info-strong' : ''}`;

  return (
    <div ref={box} className="space-y-2">
      <p className="text-sm font-medium text-nkz-text-primary">{name}{reading.unit ? ` (${reading.unit})` : ''}</p>
      <div className="flex flex-wrap gap-1">
        {PRESET_NAMES.map((preset) => (
          <Button key={preset} variant="ghost" aria-pressed={!asking && range === preset} className={choice(!asking && range === preset)}
            onClick={() => { setAsking(false); setRange(preset); }}>
            {t(`viewer.chart.range_${preset}`)}
          </Button>
        ))}
        <Button variant="ghost" aria-pressed={asking} className={choice(asking)} onClick={() => setAsking(true)}>
          {t('viewer.chart.range_custom')}
        </Button>
      </div>
      {asking && (
        <div className="space-y-1">
          <Input type="datetime-local" aria-label={t('viewer.chart.from')} value={draft.from}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => setDraft({ ...draft, from: e.target.value })} />
          <Input type="datetime-local" aria-label={t('viewer.chart.to')} value={draft.to}
            onChange={(e: React.ChangeEvent<HTMLInputElement>) => setDraft({ ...draft, to: e.target.value })} />
          {badRange && <p role="alert" className="text-xs text-nkz-danger-strong">{t('viewer.chart.bad_range')}</p>}
          <Button disabled={!(wanted.from < wanted.to)} onClick={() => setRange(wanted)}>{t('viewer.chart.apply')}</Button>
        </div>
      )}
      {failed && <p role="alert" className="text-sm text-nkz-danger-strong">{t('viewer.chart.load_error')}</p>}
      {points === null && !failed && <Spinner />}
      {points?.length === 0 && <p className="text-sm text-nkz-text-secondary">{t('viewer.chart.no_data')}</p>}
      {points !== null && (
        <div className="h-56">
          <Line data={data} options={options} role="img" aria-label={name} />
        </div>
      )}
    </div>
  );
};
