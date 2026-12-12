/* eslint-disable @typescript-eslint/no-explicit-any */
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { LinkOutput, LinkSensor } from '@/services/dataloggersApi';
import type { Parameter } from '../link/outputRows';

const api = vi.hoisted(() => ({ placeSensor: vi.fn(), changeSensorOutputs: vi.fn() }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }));
const PARCEL_A = 'urn:ngsi-ld:AgriParcel:acme:p1';
const PARCEL_B = 'urn:ngsi-ld:AgriParcel:acme:p2';

vi.mock('@/services/dataloggersApi', async () => {
  const actual = await vi.importActual<typeof import('@/services/dataloggersApi')>('@/services/dataloggersApi');
  return { ...actual, ...api };
});
vi.mock('@/services/api', () => ({ default: { getSDMEntityInstances: vi.fn().mockResolvedValue([]) } }));
vi.mock('@/context/ToastContext', () => ({ useToastContext: () => toast }));
vi.mock('react-i18next', () => ({
  useTranslation: () => ({
    t: (k: string, o?: Record<string, unknown>) => (o ? `${k} ${JSON.stringify(o)}` : k),
    i18n: { language: 'en' },
  }),
}));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k }) }));
vi.mock('@/components/EntityWizard/ParentEntitySelector', () => ({
  ParentEntitySelector: ({ onSelectMany }: any) => (
    <div>
      <button onClick={() => onSelectMany([{ id: PARCEL_A, type: 'AgriParcel', name: 'P1', geometry: null }])}>pick-one</button>
      <button
        onClick={() =>
          onSelectMany([
            { id: PARCEL_B, type: 'AgriParcel', name: 'P2', geometry: null },
            { id: PARCEL_A, type: 'AgriParcel', name: 'P1', geometry: null },
          ])
        }
      >
        pick-two
      </button>
    </div>
  ),
}));
vi.mock('@nekazari/ui-kit', async () => {
  const actual = await vi.importActual<typeof import('@nekazari/ui-kit')>('@nekazari/ui-kit');
  return {
    ...actual,
    Select: ({ value, onValueChange, options, disabled }: any) => (
      <select value={value} disabled={disabled} onChange={(e) => onValueChange(e.target.value)}>
        <option value="">-</option>
        {options.map((o: any) => (
          <option key={o.value} value={o.value} disabled={o.disabled}>{o.label}</option>
        ))}
      </select>
    ),
  };
});

import { PlaceSensorDialog } from '../PlaceSensorDialog';

const K = 'dataloggers.link.place';
const WS = 'uid-ws';
const WD = 'uid-wd';
const PARAMS = [
  { sdmAttribute: 'windSpeed', unitCode: 'MTS', defaultMedium: 'ambientAir' },
  { sdmAttribute: 'windDirection', unitCode: 'DD', defaultMedium: 'ambientAir' },
  { sdmAttribute: 'airTemperature', unitCode: 'CEL', defaultMedium: 'ambientAir' },
];
/** Parameters with no usual medium, or with several. */
const MEDIA_PARAMS = [
  { sdmAttribute: 'windSpeed', unitCode: 'MTS', defaultMedium: null },
  { sdmAttribute: 'airTemperature', unitCode: 'CEL', defaultMedium: 'ambientAir' },
  { sdmAttribute: 'soilMoisture', unitCode: 'P1', defaultMedium: 'soil' },
  { sdmAttribute: 'stemDiameter', unitCode: 'MMT', defaultMedium: 'plant', defaultStatistic: 'mean' },
];

function output(over: Partial<LinkOutput> & Pick<LinkOutput, 'outputUid' | 'name'>): LinkOutput {
  return {
    unit: null, valueType: 'Number', declared: true, duplicateName: false,
    proposal: null, problem: null, assigned: null, assignedProblem: null, ...over,
  };
}
const WIND_OUTPUTS = [
  output({ outputUid: WS, name: 'windSpeed', unit: 'm/s', proposal: { sdmAttribute: 'windSpeed', unitCode: 'MTS', statistics: ['mean'] } }),
  output({ outputUid: WD, name: 'windDirection', unit: 'deg', proposal: { sdmAttribute: 'windDirection', unitCode: 'DD', statistics: ['last'] } }),
];
function sensor(outputs: LinkOutput[] = WIND_OUTPUTS, over: Partial<LinkSensor> = {}): LinkSensor {
  return {
    sensorUid: 'uid-s', name: 'Wind station', description: null, state: 'pending', declared: true, active: true,
    readOnly: false, resumedAt: null, externalId: null, deviceUrn: null, deviceUpdatePending: false,
    windowSeconds: null, outputsEditable: false, outputs, ...over,
  };
}

const onClose = vi.fn();
const onSaved = vi.fn();
function open(s: LinkSensor = sensor(), parameters: Parameter[] = PARAMS, mode: 'place' | 'edit' = 'place') {
  return render(
    <PlaceSensorDialog dataloggerId="dl-1" sensor={s} parameters={parameters} mode={mode} onClose={onClose} onSaved={onSaved} />,
  );
}
const row = (uid: string) => screen.getByTestId(`output-row-${uid}`);
const combo = (testId: string) => within(screen.getByTestId(testId)).getByRole('combobox') as HTMLSelectElement;
const publish = (uid: string) => within(row(uid)).getAllByRole('checkbox')[0];
const save = () => screen.getByRole('button', { name: `${K}.save` }) as HTMLButtonElement;
function fillLocation(lat = '42.5', lon = '-1.6') {
  fireEvent.change(screen.getByLabelText('wizard.geometry.latitude'), { target: { value: lat } });
  fireEvent.change(screen.getByLabelText('wizard.geometry.longitude'), { target: { value: lon } });
}
function ready() {
  fillLocation();
  fireEvent.click(screen.getByText('pick-one'));
}
const axiosError = (status: number, data: Record<string, unknown>) => ({ response: { status, data } });

beforeEach(() => {
  Object.values(api).forEach((f) => f.mockReset());
  Object.values(toast).forEach((f) => f.mockReset());
  onClose.mockReset();
  onSaved.mockReset();
});
afterEach(cleanup);

describe('PlaceSensorDialog', () => {
  it('prefills name, proposals and statistics', () => {
    open();
    expect((screen.getByLabelText(`${K}.name`) as HTMLInputElement).value).toBe('Wind station');
    expect(publish(WS).getAttribute('aria-checked')).toBe('true');
    expect(combo(`param-${WS}`).value).toBe('windSpeed');
    expect(combo(`stat-${WS}-base`).value).toBe('mean');
    expect(publish(WD).getAttribute('aria-checked')).toBe('true');
    expect(combo(`param-${WD}`).value).toBe('windDirection');
    expect(combo(`stat-${WD}-base`).value).toBe('last');
    expect(within(screen.getByTestId('place-window')).getByRole('combobox')).toHaveProperty('value', '60');
  });

  it('cannot tick an output with a unit problem and says where to fix it', () => {
    open(sensor([output({ outputUid: 'u1', name: 'level', unit: 'furlongs', problem: 'unit_unknown' })]));
    expect(publish('u1')).toHaveProperty('disabled', true);
    expect(within(row('u1')).getByText(new RegExp(`${K}.problem.unit_unknown`))).toBeTruthy();
    expect(within(row('u1')).getByText(new RegExp(`${K}.fix_in_datalogger`))).toBeTruthy();
  });

  describe('a unit mismatch names the unit the parameter expects (R55)', () => {
    const TEMP = (over: Partial<LinkOutput> = {}) =>
      output({
        outputUid: 'u1', name: 'airTemperature', unit: 'degF', problem: 'unit_mismatch',
        proposal: { sdmAttribute: 'airTemperature', unitCode: null, statistics: ['mean'] }, ...over,
      });
    const text = (key: string, params: Record<string, string>) => `dataloggers.link.${key} ${JSON.stringify(params)}`;

    it('uses the unit of record of the parameter', () => {
      open(sensor([TEMP()]), [{ sdmAttribute: 'airTemperature', unitCode: 'CEL', unit: '°C' }] as any);
      expect(within(row('u1')).getByText(text('place.problem.unit_mismatch', { parameter: 'airTemperature', expected: '°C', declared: 'degF' }))).toBeTruthy();
      // The sentence already says where to fix it: no second sentence.
      expect(within(row('u1')).queryByText(new RegExp(`${K}.fix_in_datalogger`))).toBeNull();
    });

    it('falls back to the unit code when the parameter has no unit text', () => {
      open(sensor([TEMP()]), [{ sdmAttribute: 'airTemperature', unitCode: 'CEL', unit: null }] as any);
      expect(within(row('u1')).getByText(text('place.problem.unit_mismatch', { parameter: 'airTemperature', expected: 'CEL', declared: 'degF' }))).toBeTruthy();
    });

    it('keeps a generic sentence when neither the unit nor the code is known', () => {
      open(sensor([TEMP()]), [{ sdmAttribute: 'airTemperature', unitCode: null }] as any);
      expect(within(row('u1')).getByText(text('place.problem.unit_mismatch_generic', { parameter: 'airTemperature' }))).toBeTruthy();
    });

    it('says so when the datalogger declares no unit, instead of an empty value', () => {
      open(sensor([TEMP({ unit: null })]), [{ sdmAttribute: 'airTemperature', unitCode: 'CEL', unit: '°C' }] as any);
      expect(within(row('u1')).getByText(text('place.problem.unit_mismatch_no_declared', { parameter: 'airTemperature', expected: '°C' }))).toBeTruthy();
    });

    it('a 422 unit_mismatch on save says the same', async () => {
      api.placeSensor.mockRejectedValue(axiosError(422, { error: 'output_invalid', outputUid: WD, problem: 'unit_mismatch' }));
      open(sensor(WIND_OUTPUTS.map((o) => (o.outputUid === WD ? { ...o, unit: 'gon' } : o))), [
        ...PARAMS.filter((p) => p.sdmAttribute !== 'windDirection'),
        { sdmAttribute: 'windDirection', unitCode: 'DD', unit: '°', defaultMedium: 'ambientAir' },
      ] as any);
      ready();
      fireEvent.click(save());
      await waitFor(() =>
        expect(within(row(WD)).getByRole('alert').textContent).toBe(text('place.problem.unit_mismatch', { parameter: 'windDirection', expected: '°', declared: 'gon' })),
      );
    });

    it('a 422 unit_mismatch names the parameter chosen on the row, not the proposed one', async () => {
      api.placeSensor.mockRejectedValue(axiosError(422, { error: 'output_invalid', outputUid: WD, problem: 'unit_mismatch' }));
      open(sensor(WIND_OUTPUTS.map((o) => (o.outputUid === WD ? { ...o, unit: 'gon' } : o))), [
        { sdmAttribute: 'windSpeed', unitCode: 'MTS', unit: 'm/s', defaultMedium: 'ambientAir' },
        { sdmAttribute: 'windDirection', unitCode: 'DD', unit: '°', defaultMedium: 'ambientAir' },
        { sdmAttribute: 'airTemperature', unitCode: 'CEL', unit: '°C', defaultMedium: 'ambientAir' },
      ] as any);
      ready();
      fireEvent.change(combo(`param-${WD}`), { target: { value: 'airTemperature' } });
      fireEvent.click(save());
      await waitFor(() =>
        expect(within(row(WD)).getByRole('alert').textContent).toBe(text('place.problem.unit_mismatch', { parameter: 'airTemperature', expected: '°C', declared: 'gon' })),
      );
    });

    it('an assigned output with a mismatch says it too, and that it must be moved or unticked before saving (M11)', () => {
      const list = [
        output({
          outputUid: WS, name: 'windSpeed', unit: 'knots', problem: 'unit_mismatch', assignedProblem: 'unit_mismatch',
          assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] },
        }),
      ];
      open(sensor(list, { state: 'connected', outputsEditable: true, windowSeconds: 300, externalId: 'probe-a-1' }), [
        { sdmAttribute: 'windSpeed', unitCode: 'MTS', unit: 'm/s' },
      ] as any, 'edit');
      expect(within(row(WS)).getByText(text('assigned_problem.unit_mismatch', { parameter: 'windSpeed', expected: 'm/s', declared: 'knots' }))).toBeTruthy();
      expect(within(row(WS)).getByText('dataloggers.link.edit.fix_before_save')).toBeTruthy();
    });
  });

  describe('what is still missing while Save is disabled (M5)', () => {
    const missing = () => screen.queryByTestId('place-missing')?.textContent ?? '';
    it('lists the name, location and parcels not given yet, and nothing else', () => {
      open();
      expect(save().disabled).toBe(true);
      expect(missing()).toContain(`${K}.missing_item.location`);
      expect(missing()).toContain(`${K}.missing_item.parcel`);
      expect(missing()).not.toContain('missing_item.name');
      expect(missing()).not.toContain('missing_item.output');
    });

    it('lists the name when it is empty', () => {
      open();
      fireEvent.change(screen.getByLabelText(new RegExp(`${K}.name`)), { target: { value: '  ' } });
      expect(missing()).toContain(`${K}.missing_item.name`);
    });

    it('disappears once Save is possible', () => {
      open();
      ready();
      expect(save().disabled).toBe(false);
      expect(screen.queryByTestId('place-missing')).toBeNull();
    });

    it('lists the outputs when none is ticked, and an incomplete output when a ticked one has no statistics', () => {
      open();
      ready();
      fireEvent.click(publish(WS));
      fireEvent.click(publish(WD));
      expect(missing()).toContain(`${K}.missing_item.output`);
      expect(missing()).not.toContain('missing_item.output_incomplete');
      fireEvent.click(publish(WS));
      fireEvent.change(combo(`stat-${WS}-base`), { target: { value: '' } });
      expect(missing()).toContain(`${K}.missing_item.output_incomplete`);
    });
  });

  it('cannot tick an output with a repeated name', () => {
    open(sensor([output({ outputUid: 'u1', name: 'temp', duplicateName: true, problem: 'duplicate_name' })]));
    expect(publish('u1')).toHaveProperty('disabled', true);
    expect(within(row('u1')).getByText(`${K}.problem.duplicate_name`)).toBeTruthy();
  });

  it('prefills a row that has a proposal and a problem but never ticks it (R40)', () => {
    open(sensor([output({
      outputUid: 'u1', name: 'airTemperature', unit: 'degF', problem: 'unit_mismatch',
      proposal: { sdmAttribute: 'airTemperature', unitCode: null, statistics: ['mean'] },
    })]));
    expect(publish('u1').getAttribute('aria-checked')).toBe('false');
    expect(publish('u1')).toHaveProperty('disabled', true);
    expect(combo('param-u1').value).toBe('airTemperature');
    expect(combo('param-u1').disabled).toBe(true);
    expect(within(row('u1')).getByText(new RegExp(`${K}.problem.unit_mismatch`))).toBeTruthy();
    fireEvent.click(publish('u1'));
    expect(publish('u1').getAttribute('aria-checked')).toBe('false');
  });

  it('needs a parcel, coordinates and one publishable output to save', () => {
    open();
    expect(save().disabled).toBe(true);
    fillLocation();
    expect(save().disabled).toBe(true); // no parcel yet
    fireEvent.click(screen.getByText('pick-one'));
    expect(save().disabled).toBe(false);
    fireEvent.click(publish(WS));
    expect(save().disabled).toBe(false);
    fireEvent.click(publish(WD));
    expect(save().disabled).toBe(true); // nothing ticked
  });

  it('sends exactly the ticked outputs', async () => {
    api.placeSensor.mockResolvedValue({ entity_id: 'urn:ngsi-ld:Device:tenant-a:x', externalId: 'x' });
    open();
    ready();
    fireEvent.click(within(row(WS)).getByLabelText(`${K}.stat.max`));
    fireEvent.click(save());
    await waitFor(() => expect(api.placeSensor).toHaveBeenCalledTimes(1));
    expect(api.placeSensor).toHaveBeenCalledWith('dl-1', 'uid-s', {
      name: 'Wind station',
      location: { lat: 42.5, lon: -1.6 },
      controlledAsset: [PARCEL_A],
      windowSeconds: 60,
      outputs: [
        { outputUid: WS, sdmAttribute: 'windSpeed', statistics: ['mean', 'max'] },
        { outputUid: WD, sdmAttribute: 'windDirection', statistics: ['last'] },
      ],
      observationContext: { medium: 'ambientAir' },
      channelOverrides: {},
    });
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(onClose).toHaveBeenCalled();
  });

  it('omits an unticked output from the body', async () => {
    api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
    open();
    ready();
    fireEvent.click(publish(WD));
    fireEvent.click(save());
    await waitFor(() => expect(api.placeSensor).toHaveBeenCalled());
    expect(api.placeSensor.mock.calls[0][2].outputs.map((o: any) => o.outputUid)).toEqual([WS]);
  });

  it('sends the parcels in the order chosen, first is the owner', async () => {
    api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
    open();
    fillLocation();
    fireEvent.click(screen.getByText('pick-two'));
    fireEvent.click(save());
    await waitFor(() => expect(api.placeSensor).toHaveBeenCalled());
    expect(api.placeSensor.mock.calls[0][2].controlledAsset).toEqual([PARCEL_B, PARCEL_A]);
  });

  it('keeps the dialog open with the server message on failure and can retry', async () => {
    api.placeSensor.mockRejectedValueOnce(axiosError(502, { error: 'Failed to create sensor entity in context broker', step: 'orion_entity' }));
    open();
    ready();
    fireEvent.click(save());
    expect((await screen.findByRole('alert')).textContent).toContain('Failed to create sensor entity in context broker');
    expect(onClose).not.toHaveBeenCalled();
    expect(onSaved).not.toHaveBeenCalled();
    api.placeSensor.mockResolvedValueOnce({ entity_id: 'e', externalId: 'x' });
    fireEvent.click(save());
    await waitFor(() => expect(onSaved).toHaveBeenCalled());
    expect(api.placeSensor).toHaveBeenCalledTimes(2);
    expect(api.placeSensor.mock.calls[1]).toEqual(api.placeSensor.mock.calls[0]);
  });

  it('for an incomplete sensor says it will finish the earlier attempt', () => {
    open(sensor(WIND_OUTPUTS, { state: 'incomplete' }));
    expect(screen.getByTestId('place-incomplete').textContent).toContain(`${K}.incomplete_note`);
    expect(screen.getByRole('button', { name: `${K}.finish` })).toBeTruthy();
  });

  it('does not mention the earlier attempt for a pending sensor', () => {
    open();
    expect(screen.queryByTestId('place-incomplete')).toBeNull();
  });

  it('never shows a topic, a key or a password: no dataloggers.link text (es, en) can show a value (R49)', () => {
    // Real translations: the locale files themselves, every string under dataloggers.link, in both languages.
    const forbidden = /apikey|\/attrs|contraseña MQTT:|password:/i;
    const strings = (node: unknown, path: string): Array<[string, string]> =>
      typeof node === 'string'
        ? [[path, node]]
        : Object.entries((node ?? {}) as Record<string, unknown>).flatMap(([k, v]) => strings(v, `${path}.${k}`));
    for (const lang of ['es', 'en']) {
      const file = JSON.parse(readFileSync(resolve(__dirname, `../../../../public/locales/${lang}/common.json`), 'utf8'));
      const texts = strings(file.dataloggers.link, 'dataloggers.link');
      expect(texts.length).toBeGreaterThan(100); // the walk found the keys
      expect(texts.filter(([, text]) => forbidden.test(text))).toEqual([]);
    }
    // And the dialog itself renders none of those words either.
    open();
    expect(document.body.textContent ?? '').not.toMatch(/attrs|apikey|password/i);
  });

  describe('window and statistics (R41, R42)', () => {
    it('offers exactly the allowed windows and sends the chosen one as an integer', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
      open();
      ready();
      const select = within(screen.getByTestId('place-window')).getByRole('combobox') as HTMLSelectElement;
      expect(Array.from(select.options).map((o) => o.value).filter(Boolean)).toEqual(['60', '120', '300', '600', '900', '1800', '3600']);
      fireEvent.change(select, { target: { value: '300' } });
      fireEvent.click(save());
      await waitFor(() => expect(api.placeSensor).toHaveBeenCalled());
      expect(api.placeSensor.mock.calls[0][2].windowSeconds).toBe(300);
      expect(Number.isInteger(api.placeSensor.mock.calls[0][2].windowSeconds)).toBe(true);
    });

    it('the base statistic is single-choice: choosing another replaces it', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
      open();
      ready();
      fireEvent.change(combo(`stat-${WS}-base`), { target: { value: 'sum' } });
      fireEvent.click(within(row(WS)).getByLabelText(`${K}.stat.stddev`));
      fireEvent.click(save());
      await waitFor(() => expect(api.placeSensor).toHaveBeenCalled());
      expect(api.placeSensor.mock.calls[0][2].outputs[0].statistics).toEqual(['sum', 'stddev']);
    });

    it('a ticked row without a main value blocks Save and says so; min, max and stddev alone are not enough', () => {
      open();
      ready();
      fireEvent.change(combo(`stat-${WS}-base`), { target: { value: '' } });
      expect(save().disabled).toBe(true);
      expect(within(row(WS)).getByText(`${K}.stats_needed`)).toBeTruthy();
      for (const extra of ['min', 'max', 'stddev']) fireEvent.click(within(row(WS)).getByLabelText(`${K}.stat.${extra}`));
      expect(save().disabled).toBe(true);
      expect(within(row(WS)).getByText(`${K}.stats_needed`)).toBeTruthy();
      fireEvent.change(combo(`stat-${WS}-base`), { target: { value: 'mean' } });
      expect(save().disabled).toBe(false);
    });

    it('the main value has no "none" choice', () => {
      open();
      const values = Array.from(combo(`stat-${WS}-base`).options).map((o) => o.value);
      expect(values).toEqual(['', 'mean', 'last', 'sum']); // '' is the mock's empty placeholder
    });
  });

  describe('one parameter per sensor (R43)', () => {
    it('disables a parameter used by another ticked row', () => {
      open();
      const options = Array.from(combo(`param-${WD}`).options);
      expect(options.find((o) => o.value === 'windSpeed')?.disabled).toBe(true);
      expect(options.find((o) => o.value === 'airTemperature')?.disabled).toBe(false);
      expect(options.find((o) => o.value === 'windDirection')?.disabled).toBe(false);
    });

    it('frees a parameter when its row is unticked', () => {
      open();
      fireEvent.click(publish(WS));
      const option = Array.from(combo(`param-${WD}`).options).find((o) => o.value === 'windSpeed');
      expect(option?.disabled).toBe(false);
    });

    it('two proposals for the same parameter: only the first row is ticked', () => {
      const same = { sdmAttribute: 'windSpeed', unitCode: 'MTS', statistics: ['mean'] };
      open(sensor([
        output({ outputUid: 'a', name: 'ws1', proposal: same }),
        output({ outputUid: 'b', name: 'ws2', proposal: same }),
      ]));
      expect(publish('a').getAttribute('aria-checked')).toBe('true');
      expect(publish('b').getAttribute('aria-checked')).toBe('false');
      fireEvent.click(publish('b'));
      expect(combo('param-b').value).toBe('');
      ready();
      expect(save().disabled).toBe(true); // ticked row without a parameter
    });

    it('says nothing can be assigned yet and disables Save when the platform offers no parameters', () => {
      open(sensor(), []);
      ready();
      expect(screen.getByTestId('place-no-parameters').textContent).toContain(`${K}.no_parameters`);
      expect(save().disabled).toBe(true);
    });
  });

  describe('name and coordinates (R44)', () => {
    it('refuses a blank name and a name over 200 characters; accepts exactly 200', () => {
      open();
      ready();
      const input = screen.getByLabelText(`${K}.name`);
      fireEvent.change(input, { target: { value: '   ' } });
      expect(save().disabled).toBe(true);
      fireEvent.change(input, { target: { value: 'x'.repeat(201) } });
      expect(save().disabled).toBe(true);
      expect(screen.getByText(new RegExp(`${K}.name_too_long`))).toBeTruthy();
      fireEvent.change(input, { target: { value: 'x'.repeat(200) } });
      expect(save().disabled).toBe(false);
    });

    it('trims the name it sends', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
      open();
      ready();
      fireEvent.change(screen.getByLabelText(`${K}.name`), { target: { value: '  Mast 2  ' } });
      fireEvent.click(save());
      await waitFor(() => expect(api.placeSensor).toHaveBeenCalled());
      expect(api.placeSensor.mock.calls[0][2].name).toBe('Mast 2');
    });

    it.each([['90.5', '10'], ['-91', '10'], ['10', '180.5'], ['10', '-181'], ['abc', '10'], ['', '10']])(
      'refuses latitude %s longitude %s', (lat, lon) => {
        open();
        fireEvent.click(screen.getByText('pick-one'));
        fillLocation(lat, lon);
        expect(save().disabled).toBe(true);
      },
    );

    it('accepts the limits', () => {
      open();
      fireEvent.click(screen.getByText('pick-one'));
      fillLocation('-90', '180');
      expect(save().disabled).toBe(false);
    });
  });

  describe('what the sensor measures', () => {
    const out = (outputUid: string, name: string, sdmAttribute: string | null) =>
      output({ outputUid, name, proposal: sdmAttribute ? { sdmAttribute, unitCode: null, statistics: ['mean'] } : null });
    const AIR = out('u-air', 'airTemperature', 'airTemperature');
    const SOIL = out('u-soil', 'soilMoisture', 'soilMoisture');
    const STEM = out('u-stem', 'Canal 1', null);
    const missing = () => screen.queryByTestId('place-missing')?.textContent ?? '';
    const alerts = () => screen.queryAllByRole('alert').map((a) => a.textContent);
    const sent = async () => {
      fireEvent.click(save());
      await waitFor(() => expect(api.placeSensor).toHaveBeenCalled());
      return api.placeSensor.mock.calls[0][2];
    };
    beforeEach(() => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
    });

    it('shows the proposal and sends what is shown', async () => {
      open(sensor([AIR]), MEDIA_PARAMS);
      ready();
      expect(combo('medium-sensor').value).toBe('ambientAir');
      expect(await sent()).toMatchObject({ observationContext: { medium: 'ambientAir' }, channelOverrides: {} });
    });

    it('sends the medium chosen instead of the proposal', async () => {
      open(sensor([AIR]), MEDIA_PARAMS);
      ready();
      fireEvent.change(combo('medium-sensor'), { target: { value: 'equipment' } });
      expect(await sent()).toMatchObject({ observationContext: { medium: 'equipment' } });
    });

    it('asks when the platform has nothing to propose: Save waits', async () => {
      open(sensor([out('u-wind', 'windSpeed', 'windSpeed')]), MEDIA_PARAMS);
      ready();
      expect(combo('medium-sensor').value).toBe('');
      expect(save().disabled).toBe(true);
      expect(missing()).toContain(`${K}.missing_item.medium`);
      fireEvent.change(combo('medium-sensor'), { target: { value: 'ambientAir' } });
      expect(save().disabled).toBe(false);
    });

    it('an output without a proposal starts unticked; once assigned, its medium is proposed and completed', async () => {
      open(sensor([STEM]), MEDIA_PARAMS);
      ready();
      expect(publish('u-stem').getAttribute('aria-checked')).toBe('false');
      expect(combo('param-u-stem').value).toBe('');
      expect(screen.queryByTestId('place-medium')).toBeNull();
      fireEvent.click(publish('u-stem'));
      fireEvent.change(combo('param-u-stem'), { target: { value: 'stemDiameter' } });
      // the main value comes from the parameter chosen, not from a proposal (the output's name matches nothing)
      expect(combo('stat-u-stem-base').value).toBe('mean');
      expect(combo('medium-sensor').value).toBe('plant');
      expect(save().disabled).toBe(true);
      expect(alerts()).toContain('wizard.observation.error.organ_required');
      const organ = within(screen.getByTestId('place-medium')).getAllByRole('combobox')[1];
      fireEvent.change(organ, { target: { value: 'stem' } });
      expect(await sent()).toMatchObject({
        outputs: [{ outputUid: 'u-stem', sdmAttribute: 'stemDiameter', statistics: ['mean'] }],
        observationContext: { medium: 'plant', organ: 'stem' }, channelOverrides: {},
      });
    });

    it('an output without a proposal declared in degrees starts at last whatever the parameter', () => {
      const angle = output({ outputUid: 'u-angle', name: 'Canal 2', unit: 'deg', unitStatistic: 'last' });
      open(sensor([angle]), MEDIA_PARAMS);
      fireEvent.click(publish('u-angle'));
      fireEvent.change(combo('param-u-angle'), { target: { value: 'stemDiameter' } });
      expect(combo('stat-u-angle-base').value).toBe('last');
    });

    it('changing the parameter resets the main value to the new one and keeps min, max and stddev', () => {
      const params = [...MEDIA_PARAMS, { sdmAttribute: 'precipitation', unitCode: 'MMT', defaultMedium: null, defaultStatistic: 'last' }];
      open(sensor([STEM]), params);
      fireEvent.click(publish('u-stem'));
      fireEvent.change(combo('param-u-stem'), { target: { value: 'precipitation' } });
      expect(combo('stat-u-stem-base').value).toBe('last');
      fireEvent.click(within(row('u-stem')).getByLabelText(`${K}.stat.max`));
      fireEvent.change(combo('param-u-stem'), { target: { value: 'stemDiameter' } });
      expect(combo('stat-u-stem-base').value).toBe('mean');
      expect(within(row('u-stem')).getByLabelText(`${K}.stat.max`).getAttribute('aria-checked')).toBe('true');
    });

    it('a server that does not say the default main value never invents one: Save waits', () => {
      const params = MEDIA_PARAMS.map(({ defaultStatistic: _d, ...p }: Parameter) => p);
      open(sensor([STEM]), params);
      ready();
      fireEvent.click(publish('u-stem'));
      fireEvent.change(combo('param-u-stem'), { target: { value: 'stemDiameter' } });
      expect(combo('stat-u-stem-base').value).toBe('');
      expect(save().disabled).toBe(true);
      expect(within(row('u-stem')).getByText(`${K}.stats_needed`)).toBeTruthy();
    });

    it('an output in another medium has its own, in view, and it must be complete', async () => {
      open(sensor([AIR, SOIL]), MEDIA_PARAMS);
      ready();
      expect(combo('medium-sensor').value).toBe('ambientAir');
      expect(combo('medium-airTemperature').value).toBe('same');
      expect(combo('medium-soilMoisture').value).toBe('soil');
      expect(save().disabled).toBe(true);
      fireEvent.change(screen.getByTestId('medium-soilMoisture-depthFrom'), { target: { value: '10' } });
      fireEvent.change(screen.getByTestId('medium-soilMoisture-depthTo'), { target: { value: '20' } });
      expect(await sent()).toMatchObject({
        observationContext: { medium: 'ambientAir' },
        channelOverrides: { soilMoisture: { observationContext: { medium: 'soil', depthFrom: 10, depthTo: 20 } } },
      });
    });

    it('an output can be put back in the medium of the sensor', async () => {
      open(sensor([AIR, SOIL]), MEDIA_PARAMS);
      ready();
      fireEvent.change(combo('medium-soilMoisture'), { target: { value: 'same' } });
      expect(await sent()).toMatchObject({ observationContext: { medium: 'ambientAir' }, channelOverrides: {} });
    });

    it('a refusal for lack of medium says so', async () => {
      api.placeSensor.mockRejectedValue(axiosError(422, { error: 'medium_required' }));
      open(sensor([AIR]), MEDIA_PARAMS);
      ready();
      fireEvent.click(save());
      await waitFor(() => expect(alerts()).toContain(`${K}.error.medium_required`));
      expect(onClose).not.toHaveBeenCalled();
    });

    describe('of a sensor already placed', () => {
      const E = 'dataloggers.link.edit.medium';
      const placed = (observation: LinkSensor['observation']) => sensor(
        [{ ...AIR, assigned: { sdmAttribute: 'airTemperature', statistics: ['mean'] } }, SOIL],
        { state: 'connected', outputsEditable: true, windowSeconds: 60, externalId: 'x', observation });
      const note = () => screen.queryByTestId('edit-medium')?.textContent ?? null;

      it('is shown, and an added output measured elsewhere is pointed out', () => {
        open(placed({ observationContext: { medium: 'ambientAir' }, channelOverrides: {} }), MEDIA_PARAMS, 'edit');
        expect(note()).toContain(`${E}.current`);
        expect(note()).not.toContain(`${E}.unusual`);
        fireEvent.click(publish('u-soil'));
        expect(note()).toContain(`${E}.unusual`);
        expect(note()).toContain('soilMoisture');
      });

      it('says when none was saved, and does not block the edit', () => {
        open(placed({ observationContext: {}, channelOverrides: {} }), MEDIA_PARAMS, 'edit');
        expect(note()).toContain(`${E}.none`);
        expect(screen.queryByTestId('place-medium')).toBeNull();
        expect((screen.getByRole('button', { name: 'dataloggers.link.edit.save' }) as HTMLButtonElement).disabled).toBe(false);
      });

      it('says nothing with an older server', () => {
        open(placed(undefined), MEDIA_PARAMS, 'edit');
        expect(note()).toBeNull();
      });
    });
  });

  describe('more than eight outputs', () => {
    const many = [
      ...WIND_OUTPUTS,
      ...Array.from({ length: 8 }, (_, i) => output({ outputUid: `x${i}`, name: `extra${i}`, problem: 'no_parameter' })),
    ];
    it('folds the unticked outputs without a proposal behind "n more"', () => {
      open(sensor(many));
      expect(screen.queryByTestId('output-row-x0')).toBeNull();
      expect(screen.getByTestId(`output-row-${WS}`)).toBeTruthy();
      fireEvent.click(screen.getByText(`${K}.more {"count":8}`));
      expect(screen.getByTestId('output-row-x0')).toBeTruthy();
      expect(within(row('x0')).getByText(`${K}.problem.no_parameter`)).toBeTruthy();
    });

    it('keeps a row with a proposal visible even when it has a problem', () => {
      const list = [
        ...many,
        output({ outputUid: 'p1', name: 'airTemperature', problem: 'unit_mismatch', proposal: { sdmAttribute: 'airTemperature', unitCode: null, statistics: ['mean'] } }),
      ];
      open(sensor(list));
      expect(screen.getByTestId('output-row-p1')).toBeTruthy();
    });

    it('shows all rows when there are eight or fewer', () => {
      open(sensor(many.slice(0, 8)));
      expect(screen.getByTestId('output-row-x5')).toBeTruthy();
      expect(screen.queryByText(new RegExp(`${K}.more`))).toBeNull();
    });
  });

  describe('outcomes of Save (R45)', () => {
    const run = async () => {
      open();
      ready();
      fireEvent.click(save());
    };

    it('201: closes and refreshes', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
      expect(onClose).toHaveBeenCalledTimes(1);
      expect(toast.warning).not.toHaveBeenCalled();
      // M4: a success toast says the sensor is placed.
      expect(toast.success).toHaveBeenCalledTimes(1);
      expect(toast.success).toHaveBeenCalledWith(`${K}.toast.placed`, undefined);
    });

    it('200 resumed: closes, refreshes and says the earlier attempt was finished', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x', resumed: true });
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(onClose).toHaveBeenCalled();
      expect(toast.success).toHaveBeenCalledWith(`${K}.toast.resumed`, undefined);
      expect(toast.success).toHaveBeenCalledTimes(1);
    });

    it('needs_rotation: closes and gives the notice', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x', needs_rotation: true });
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(onClose).toHaveBeenCalled();
      expect(toast.warning).toHaveBeenCalledWith(`${K}.needs_rotation`, expect.any(Number));
      expect(onSaved).toHaveBeenCalledWith({ needsRotation: true });
    });

    it('a normal save reports no rotation need', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x' });
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(onSaved).toHaveBeenCalledWith({ needsRotation: false });
    });

    it.each([
      ['404 Sensor not found', 404, { error: 'Sensor not found' }, 'gone'],
      ['409 Datalogger link changed during placement', 409, { error: 'Datalogger link changed during placement', step: 'link' }, 'link_changed'],
      ['409 Datalogger is revoked', 409, { error: 'Datalogger is revoked' }, 'revoked'],
    ])('R47 %s: closes, refreshes and warns', async (_name, status, body, key) => {
      api.placeSensor.mockRejectedValue(axiosError(status, body));
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
      expect(onClose).toHaveBeenCalledTimes(1);
      expect(toast.warning).toHaveBeenCalledWith(`${K}.toast.${key}`, expect.any(Number));
      expect(screen.queryByRole('alert')).toBeNull();
    });

    it('409 placed_with_earlier_values: closes, refreshes, toast', async () => {
      api.placeSensor.mockRejectedValue(axiosError(409, { error: 'placed_with_earlier_values', entity_id: 'e', externalId: 'x' }));
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(onClose).toHaveBeenCalled();
      expect(toast.info).toHaveBeenCalledWith(`${K}.toast.earlier_values`, undefined);
    });

    it('409 placement_in_progress: stays open, asks to try again in a few seconds', async () => {
      api.placeSensor.mockRejectedValue(axiosError(409, { error: 'placement_in_progress' }));
      await run();
      expect((await screen.findByRole('alert')).textContent).toBe(`${K}.error.in_progress`);
      expect(onClose).not.toHaveBeenCalled();
      expect(onSaved).not.toHaveBeenCalled();
      expect(save().disabled).toBe(false);
    });

    it('409 sensor_not_placeable: closes and refreshes', async () => {
      api.placeSensor.mockRejectedValue(axiosError(409, { error: 'sensor_not_placeable' }));
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(onClose).toHaveBeenCalled();
    });

    it('409 link_not_active: stays open with its message', async () => {
      api.placeSensor.mockRejectedValue(axiosError(409, { error: 'link_not_active' }));
      await run();
      expect((await screen.findByRole('alert')).textContent).toBe(`${K}.error.link_not_active`);
      expect(onClose).not.toHaveBeenCalled();
      expect(onSaved).not.toHaveBeenCalled();
    });

    it('422 output_invalid: stays open and marks that row only', async () => {
      api.placeSensor.mockRejectedValue(axiosError(422, { error: 'output_invalid', outputUid: WD, problem: 'unit_mismatch' }));
      await run();
      await waitFor(() => expect(within(row(WD)).getByRole('alert').textContent).toBe(`${K}.problem.unit_mismatch {"parameter":"windDirection","expected":"DD","declared":"deg"}`));
      expect(within(row(WS)).queryByRole('alert')).toBeNull();
      expect(onClose).not.toHaveBeenCalled();
      expect(onSaved).not.toHaveBeenCalled();
      // Changing the row clears the mark.
      fireEvent.click(within(row(WD)).getByLabelText(`${K}.stat.min`));
      expect(within(row(WD)).queryByRole('alert')).toBeNull();
    });

    it('422 output_invalid with a problem the screen does not know: generic text for that row', async () => {
      api.placeSensor.mockRejectedValue(axiosError(422, { error: 'output_invalid', outputUid: WS, problem: 'brand_new' }));
      await run();
      await waitFor(() => expect(within(row(WS)).getByRole('alert').textContent).toBe(`${K}.problem.unknown`));
    });

    it.each([500, 502, 503])('%i with step routing: closes, refreshes, never repeats the placement', async (status) => {
      api.placeSensor.mockRejectedValue(axiosError(status, { error: 'Routing could not be built', step: 'routing' }));
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(onClose).toHaveBeenCalled();
      expect(api.placeSensor).toHaveBeenCalledTimes(1);
      expect(toast.warning).toHaveBeenCalledWith(`${K}.toast.routing`, expect.any(Number));
    });

    it('a 502 of another step: stays open with generic text plus the server text, can press Save again', async () => {
      api.placeSensor.mockRejectedValue(axiosError(502, { error: 'ACL update failed', step: 'acl' }));
      await run();
      const alert = await screen.findByRole('alert');
      expect(alert.textContent).toContain(`${K}.error.generic`);
      expect(alert.textContent).toContain('ACL update failed (acl)');
      expect(onClose).not.toHaveBeenCalled();
      expect(save().disabled).toBe(false);
    });

    it('a failure without a response (network): stays open', async () => {
      api.placeSensor.mockRejectedValue(new Error('Network Error'));
      await run();
      expect((await screen.findByRole('alert')).textContent).toContain('Network Error');
      expect(onClose).not.toHaveBeenCalled();
    });

    it('a 5xx without step routing is not treated as placed', async () => {
      api.placeSensor.mockRejectedValue(axiosError(500, { error: 'boom' }));
      await run();
      await screen.findByRole('alert');
      expect(onSaved).not.toHaveBeenCalled();
    });
  });

  describe('edit mode (R50-R52, R51)', () => {
    const E = 'dataloggers.link.edit';
    const placed = (over: Partial<LinkSensor> = {}, outputs?: LinkOutput[]) =>
      sensor(
        outputs ?? [
          output({
            outputUid: WS, name: 'windSpeed', unit: 'm/s',
            assigned: { sdmAttribute: 'windSpeed', statistics: ['mean', 'max'] },
            proposal: { sdmAttribute: 'windSpeed', unitCode: 'MTS', statistics: ['mean'] },
          }),
          output({ outputUid: WD, name: 'windDirection', unit: 'deg', proposal: { sdmAttribute: 'windDirection', unitCode: 'DD', statistics: ['last'] } }),
        ],
        { state: 'connected', outputsEditable: true, windowSeconds: 300, externalId: 'probe-a-1', deviceUrn: 'urn:ngsi-ld:Device:tenant-a:probe-a-1', ...over },
      );
    const openEdit = (s: LinkSensor = placed(), parameters = PARAMS) => open(s, parameters, 'edit');
    const saveEdit = () => screen.getByRole('button', { name: `${E}.save` }) as HTMLButtonElement;

    it('a 200 edit says it was saved (M4)', async () => {
      api.changeSensorOutputs.mockResolvedValue({ entity_id: 'e', externalId: 'x', outputs: {} });
      openEdit();
      fireEvent.click(saveEdit());
      await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
      expect(toast.success).toHaveBeenCalledWith(`${E}.toast.saved`, undefined);
    });

    it('a published output whose parameter is no longer offered says so on its row and in the missing line (M5)', () => {
      const list = [output({ outputUid: WS, name: 'windSpeed', unit: 'm/s', assigned: { sdmAttribute: 'retiredParameter', statistics: ['mean'] } })];
      openEdit(placed({}, list));
      expect(saveEdit().disabled).toBe(true);
      expect(within(row(WS)).getByText(`${E}.parameter_gone`)).toBeTruthy();
      expect(screen.getByTestId('place-missing').textContent).toContain(`${K}.missing_item.parameter_gone`);
    });

    it('prefills the published outputs and the window and hides name, location and parcels', () => {
      openEdit();
      expect(publish(WS).getAttribute('aria-checked')).toBe('true');
      expect(combo(`param-${WS}`).value).toBe('windSpeed');
      expect(combo(`stat-${WS}-base`).value).toBe('mean');
      expect(within(row(WS)).getByLabelText(`${K}.stat.max`).getAttribute('aria-checked')).toBe('true');
      expect(within(screen.getByTestId('place-window')).getByRole('combobox')).toHaveProperty('value', '300');
      expect(screen.queryByLabelText(`${K}.name`)).toBeNull();
      expect(screen.queryByLabelText('wizard.geometry.latitude')).toBeNull();
      expect(screen.queryByText('pick-one')).toBeNull();
      expect(screen.getByRole('dialog').getAttribute('aria-label')).toBe(`${E}.title`);
      expect(screen.getByText(`${E}.intro`)).toBeTruthy();
      expect(screen.queryByTestId('place-incomplete')).toBeNull();
    });

    it('an output that is not published starts unticked with its proposal prefilled', () => {
      openEdit();
      expect(publish(WD).getAttribute('aria-checked')).toBe('false');
      expect(combo(`param-${WD}`).value).toBe('windDirection');
      expect(combo(`stat-${WD}-base`).value).toBe('last');
    });

    it.each([null, 1200])('a window of %s shows 60 and the note that no window was held', (windowSeconds) => {
      openEdit(placed({ windowSeconds }));
      expect(within(screen.getByTestId('place-window')).getByRole('combobox')).toHaveProperty('value', '60');
      expect(screen.getByTestId('edit-window-unknown').textContent).toBe(`${E}.window_unknown`);
    });

    it('a known window has no note', () => {
      openEdit();
      expect(screen.queryByTestId('edit-window-unknown')).toBeNull();
    });

    it('is saveable as opened and sends only the window and the ticked outputs', async () => {
      api.changeSensorOutputs.mockResolvedValue({ entity_id: 'e', externalId: 'x', outputs: {} });
      openEdit();
      expect(saveEdit().disabled).toBe(false);
      fireEvent.click(publish(WD));
      fireEvent.click(within(row(WD)).getByLabelText(`${K}.stat.min`));
      fireEvent.click(saveEdit());
      await waitFor(() => expect(api.changeSensorOutputs).toHaveBeenCalledTimes(1));
      expect(api.changeSensorOutputs).toHaveBeenCalledWith('dl-1', 'uid-s', {
        windowSeconds: 300,
        outputs: [
          { outputUid: WS, sdmAttribute: 'windSpeed', statistics: ['mean', 'max'] },
          { outputUid: WD, sdmAttribute: 'windDirection', statistics: ['last', 'min'] },
        ],
      });
      expect(api.placeSensor).not.toHaveBeenCalled();
      await waitFor(() => expect(onSaved).toHaveBeenCalledWith({ needsRotation: false }));
      expect(onClose).toHaveBeenCalled();
    });

    it('sends the window the installer chose, and 60 for a sensor that had none', async () => {
      api.changeSensorOutputs.mockResolvedValue({ entity_id: 'e', externalId: 'x', outputs: {} });
      openEdit(placed({ windowSeconds: null }));
      fireEvent.click(saveEdit());
      await waitFor(() => expect(api.changeSensorOutputs).toHaveBeenCalled());
      expect(api.changeSensorOutputs.mock.calls[0][2].windowSeconds).toBe(60);
    });

    it('with nothing ticked Save is disabled and the dialog says removing the last output means deleting the device', () => {
      openEdit();
      expect(screen.queryByText(`${E}.last_output`)).toBeNull();
      fireEvent.click(publish(WS));
      expect(saveEdit().disabled).toBe(true);
      expect(screen.getByText(`${E}.last_output`)).toBeTruthy();
      fireEvent.click(publish(WD));
      expect(saveEdit().disabled).toBe(false);
      expect(screen.queryByText(`${E}.last_output`)).toBeNull();
    });

    it('a published output with a problem stays ticked and editable and shows the reason', async () => {
      const list = [
        output({
          outputUid: WS, name: 'windSpeed', unit: 'knots', problem: 'unit_mismatch', assignedProblem: 'unit_mismatch',
          assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] },
        }),
        output({ outputUid: WD, name: 'windDirection', proposal: null }),
      ];
      openEdit(placed({}, list));
      expect(publish(WS).getAttribute('aria-checked')).toBe('true');
      expect(publish(WS)).toHaveProperty('disabled', false);
      expect(within(row(WS)).getByText(new RegExp(`${K}.problem.unit_mismatch`))).toBeTruthy();
      expect(within(row(WS)).getByText(new RegExp('dataloggers.link.assigned_problem.unit_mismatch'))).toBeTruthy();
      expect(combo(`param-${WS}`).disabled).toBe(false);
      fireEvent.change(combo(`param-${WS}`), { target: { value: 'airTemperature' } });
      expect(combo(`param-${WS}`).value).toBe('airTemperature');
      fireEvent.click(publish(WS)); // untick
      fireEvent.click(publish(WS)); // and tick it again: it is still assigned
      expect(publish(WS).getAttribute('aria-checked')).toBe('true');
    });

    it('a row with a problem that is not published cannot be newly ticked', () => {
      const list = [
        output({ outputUid: WS, name: 'windSpeed', assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] } }),
        output({ outputUid: 'u1', name: 'level', unit: 'furlongs', problem: 'unit_unknown' }),
        output({ outputUid: 'u2', name: 'temp', duplicateName: true, problem: 'duplicate_name' }),
        output({ outputUid: 'u3', name: 'gone', declared: false }),
      ];
      openEdit(placed({}, list));
      for (const uid of ['u1', 'u2', 'u3']) {
        expect(publish(uid)).toHaveProperty('disabled', true);
        fireEvent.click(publish(uid));
        expect(publish(uid).getAttribute('aria-checked')).toBe('false');
      }
    });

    it('a published output the logger no longer declares can only be unticked; Save waits and the dialog says why', async () => {
      api.changeSensorOutputs.mockResolvedValue({ entity_id: 'e', externalId: 'x', outputs: {} });
      const list = [
        output({ outputUid: WS, name: 'windSpeed', assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] } }),
        output({ outputUid: WD, name: 'windDirection', declared: false, assigned: { sdmAttribute: 'windDirection', statistics: ['last'] } }),
      ];
      openEdit(placed({}, list));
      expect(publish(WD).getAttribute('aria-checked')).toBe('true');
      expect(publish(WD)).toHaveProperty('disabled', false);
      expect(combo(`param-${WD}`).disabled).toBe(true);
      expect(within(row(WD)).getByText(`${E}.undeclared_untick`)).toBeTruthy();
      expect(saveEdit().disabled).toBe(true);
      fireEvent.click(publish(WD));
      expect(publish(WD).getAttribute('aria-checked')).toBe('false');
      expect(publish(WD)).toHaveProperty('disabled', true); // cannot come back
      expect(saveEdit().disabled).toBe(false);
      fireEvent.click(saveEdit());
      await waitFor(() => expect(api.changeSensorOutputs).toHaveBeenCalled());
      expect(api.changeSensorOutputs.mock.calls[0][2].outputs.map((o: any) => o.outputUid)).toEqual([WS]);
    });

    it('keeps a published row with a problem and no proposal visible when there are many outputs', () => {
      const many = [
        output({ outputUid: WS, name: 'windSpeed', problem: 'no_parameter', assigned: { sdmAttribute: 'windSpeed', statistics: ['mean'] } }),
        ...Array.from({ length: 8 }, (_, i) => output({ outputUid: `x${i}`, name: `extra${i}`, problem: 'no_parameter' })),
      ];
      openEdit(placed({}, many));
      expect(screen.getByTestId(`output-row-${WS}`)).toBeTruthy();
      expect(screen.queryByTestId('output-row-x0')).toBeNull();
    });

    it('says nothing can be assigned and disables Save when the platform offers no parameters', () => {
      openEdit(placed(), []);
      expect(screen.getByTestId('place-no-parameters')).toBeTruthy();
      expect(saveEdit().disabled).toBe(true);
    });

    describe('outcomes (R51)', () => {
      const go = () => {
        openEdit();
        fireEvent.click(saveEdit());
      };
      it('200: closes, refreshes and says only that it was saved', async () => {
        api.changeSensorOutputs.mockResolvedValue({ entity_id: 'e', externalId: 'x', outputs: {} });
        go();
        await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
        expect(onClose).toHaveBeenCalledTimes(1);
        expect(toast.success).toHaveBeenCalledWith(`dataloggers.link.edit.toast.saved`, undefined);
        expect(toast.success).toHaveBeenCalledTimes(1);
        expect(toast.warning).not.toHaveBeenCalled();
        expect(toast.info).not.toHaveBeenCalled();
        expect(toast.error).not.toHaveBeenCalled();
      });
      it('502 device_update: closes, refreshes, says the update was not confirmed', async () => {
        api.changeSensorOutputs.mockRejectedValue(axiosError(502, { error: 'Device update failed', step: 'device_update' }));
        go();
        await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
        expect(onClose).toHaveBeenCalledTimes(1);
        expect(toast.warning).toHaveBeenCalledWith(`${K}.device_update_unconfirmed`, expect.any(Number));
      });
      it('5xx routing: closes and refreshes', async () => {
        api.changeSensorOutputs.mockRejectedValue(axiosError(502, { error: 'Routing could not be built', step: 'routing' }));
        go();
        await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
        expect(onClose).toHaveBeenCalled();
        expect(toast.warning).toHaveBeenCalledWith(`dataloggers.link.edit.toast.routing`, expect.any(Number));
      });
      it.each(['sensor_not_connected', 'instance_profile_missing'])('409 %s: closes and refreshes', async (error) => {
        api.changeSensorOutputs.mockRejectedValue(axiosError(409, { error }));
        go();
        await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
        expect(onClose).toHaveBeenCalled();
        expect(toast.info).toHaveBeenCalledTimes(1);
      });
      it('422 output_invalid: stays open and marks that row', async () => {
        api.changeSensorOutputs.mockRejectedValue(axiosError(422, { error: 'output_invalid', outputUid: WS, problem: 'unit_mismatch' }));
        go();
        await waitFor(() => expect(within(row(WS)).getByRole('alert').textContent).toBe(`${K}.problem.unit_mismatch {"parameter":"windSpeed","expected":"MTS","declared":"m/s"}`));
        expect(onClose).not.toHaveBeenCalled();
        expect(onSaved).not.toHaveBeenCalled();
      });
      it('404 Sensor not found (R47): closes, refreshes, warns', async () => {
        api.changeSensorOutputs.mockRejectedValue(axiosError(404, { error: 'Sensor not found' }));
        go();
        await waitFor(() => expect(onSaved).toHaveBeenCalledTimes(1));
        expect(onClose).toHaveBeenCalled();
        expect(toast.warning).toHaveBeenCalledWith(`${K}.toast.gone`, expect.any(Number));
      });
      it('anything else: stays open with the edit message, Save can be pressed again with the same values', async () => {
        api.changeSensorOutputs.mockRejectedValueOnce(axiosError(502, { error: 'Database error', step: 'db' }));
        go();
        const alert = await screen.findByRole('alert');
        expect(alert.textContent).toBe(`${E}.error.generic (Database error (db))`);
        expect(onClose).not.toHaveBeenCalled();
        api.changeSensorOutputs.mockResolvedValueOnce({ entity_id: 'e', externalId: 'x', outputs: {} });
        expect(saveEdit().disabled).toBe(false);
        fireEvent.click(saveEdit());
        await waitFor(() => expect(onSaved).toHaveBeenCalled());
        expect(api.changeSensorOutputs.mock.calls[1]).toEqual(api.changeSensorOutputs.mock.calls[0]);
      });
    });
  });
});
