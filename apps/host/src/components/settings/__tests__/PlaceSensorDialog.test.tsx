/* eslint-disable @typescript-eslint/no-explicit-any */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import type { LinkOutput, LinkSensor } from '@/services/dataloggersApi';

const api = vi.hoisted(() => ({ placeSensor: vi.fn() }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn(), info: vi.fn(), warning: vi.fn() }));
const PARCEL_A = 'urn:ngsi-ld:AgriParcel:acme:p1';
const PARCEL_B = 'urn:ngsi-ld:AgriParcel:acme:p2';

vi.mock('@/services/dataloggersApi', async () => {
  const actual = await vi.importActual<typeof import('@/services/dataloggersApi')>('@/services/dataloggersApi');
  return { ...actual, ...api };
});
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
  { sdmAttribute: 'windSpeed', unitCode: 'MTS' },
  { sdmAttribute: 'windDirection', unitCode: 'DD' },
  { sdmAttribute: 'airTemperature', unitCode: 'CEL' },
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
function open(s: LinkSensor = sensor(), parameters = PARAMS) {
  return render(<PlaceSensorDialog dataloggerId="dl-1" sensor={s} parameters={parameters} onClose={onClose} onSaved={onSaved} />);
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

  it('never shows a topic, a key or a password', () => {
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

    it('a ticked row without any statistic blocks Save and says so; an extra alone is enough', () => {
      open();
      ready();
      fireEvent.change(combo(`stat-${WS}-base`), { target: { value: 'none' } });
      expect(save().disabled).toBe(true);
      expect(within(row(WS)).getByText(`${K}.stats_needed`)).toBeTruthy();
      fireEvent.click(within(row(WS)).getByLabelText(`${K}.stat.min`));
      expect(save().disabled).toBe(false);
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
      expect(toast.success).not.toHaveBeenCalled();
    });

    it('200 resumed: closes, refreshes and says the earlier attempt was finished', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x', resumed: true });
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(onClose).toHaveBeenCalled();
      expect(toast.success).toHaveBeenCalledWith(`${K}.toast.resumed`, undefined);
    });

    it('needs_rotation: closes and gives the notice', async () => {
      api.placeSensor.mockResolvedValue({ entity_id: 'e', externalId: 'x', needs_rotation: true });
      await run();
      await waitFor(() => expect(onSaved).toHaveBeenCalled());
      expect(onClose).toHaveBeenCalled();
      expect(toast.warning).toHaveBeenCalledWith(`${K}.needs_rotation`, expect.any(Number));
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
      await waitFor(() => expect(within(row(WD)).getByRole('alert').textContent).toBe(`${K}.problem.unit_mismatch`));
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
});
