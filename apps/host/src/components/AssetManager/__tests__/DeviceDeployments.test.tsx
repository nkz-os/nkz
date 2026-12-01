/* eslint-disable @typescript-eslint/no-explicit-any */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const DEVICE = 'urn:ngsi-ld:Device:t1:d1';
const { get, post, put, getSDMEntityInstances } = vi.hoisted(() => ({
  get: vi.fn(),
  post: vi.fn(),
  put: vi.fn(),
  getSDMEntityInstances: vi.fn(),
}));

vi.mock('@/services/api', () => ({ default: { get, post, put, getSDMEntityInstances } }));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (k: string) => k }) }));
vi.mock('@nekazari/ui-kit', () => ({
  Select: ({ value, onValueChange, options, 'aria-label': aria }: any) => (
    <select aria-label={aria} value={value} onChange={(e) => onValueChange(e.target.value)}>
      {options.map((o: any) => (
        <option key={o.value} value={o.value}>{o.label}</option>
      ))}
    </select>
  ),
  Input: (props: any) => <input {...props} />,
  Button: ({ variant: _v, children, ...rest }: any) => <button {...rest}>{children}</button>,
}));

import { DeviceDeployments, readDeviceProfileCode } from '../DeviceDeployments';

const dep = (id: string, from: string, to: string | null, medium: string, extra: object = {}) => ({
  id,
  device_urn: DEVICE,
  valid_from: from,
  valid_to: to,
  observesFeature: null,
  observationContext: { medium, ...extra },
  channelOverrides: {},
  mobility: 'fixed',
  location: { lat: 42, lon: -1 },
});

const NEWEST = dep('dep-2', '2026-06-01T00:00:00+00:00', null, 'soil', { depthFrom: 0, depthTo: 10 });
const OLDEST = dep('dep-1', '2026-01-01T00:00:00+00:00', '2026-06-01T00:00:00+00:00', 'ambientAir');

beforeEach(() => {
  get.mockReset().mockImplementation(async (url: string) =>
    url === '/api/sensors/profiles'
      ? { data: { profiles: [{ code: 'prof-1', name: 'P', sdm_attributes: ['temperature'] }] } }
      : { data: { deployments: [NEWEST, OLDEST] } },
  );
  post.mockReset().mockResolvedValue({ data: NEWEST });
  put.mockReset().mockResolvedValue({ data: NEWEST });
  getSDMEntityInstances.mockReset().mockResolvedValue([]);
});

describe('DeviceDeployments', () => {
  it('lists_deployments_newest_first', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    const rows = await screen.findAllByTestId('deployment-row');
    expect(rows).toHaveLength(2);
    expect(rows[0].textContent).toContain('wizard.observation.medium_soil');
    expect(rows[1].textContent).toContain('wizard.observation.medium_ambientAir');
    expect(get).toHaveBeenCalledWith(`/api/sensors/devices/${encodeURIComponent(DEVICE)}/deployments`);
  });

  it('correct_requires_reason', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    fireEvent.click((await screen.findAllByTestId('deployment-correct'))[1]);
    fireEvent.change(screen.getByTestId('correct-validTo'), { target: { value: '2026-05-30T10:00' } });
    fireEvent.click(screen.getByTestId('correct-submit'));
    expect(await screen.findByText('entities.assets.deployments.reason_required')).toBeTruthy();
    expect(put).not.toHaveBeenCalled();
  });

  it('shows_overlap_error_from_server', async () => {
    put.mockRejectedValue({ response: { status: 409, data: { error: 'Overlaps another deployment of this device' } } });
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    fireEvent.click((await screen.findAllByTestId('deployment-correct'))[1]);
    fireEvent.change(screen.getByTestId('correct-validTo'), { target: { value: '2026-05-30T10:00' } });
    fireEvent.change(screen.getByTestId('correct-reason'), { target: { value: 'wrong end date' } });
    fireEvent.click(screen.getByTestId('correct-submit'));
    expect(await screen.findByText('Overlaps another deployment of this device')).toBeTruthy();
    expect(put).toHaveBeenCalledTimes(1);
    const [url, body] = put.mock.calls[0];
    expect(url).toBe('/api/sensors/deployments/dep-1');
    expect(body.reason).toBe('wrong end date');
    expect(body.validTo).toMatch(/^2026-05-30T10:00:00[+-]\d\d:\d\d$/);
    expect(body).not.toHaveProperty('mobility');
  });

  it('move posts reason and validFrom and reloads', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    fireEvent.click(await screen.findByTestId('deployment-move'));
    fireEvent.change(screen.getByTestId('move-validFrom'), { target: { value: '2026-07-01T09:00' } });
    fireEvent.change(screen.getByTestId('move-reason'), { target: { value: 'moved to the orchard' } });
    fireEvent.click(screen.getByTestId('move-submit'));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    const [url, body] = post.mock.calls[0];
    expect(url).toBe(`/api/sensors/devices/${encodeURIComponent(DEVICE)}/deployments`);
    expect(body.reason).toBe('moved to the orchard');
    expect(body.validFrom).toMatch(/^2026-07-01T09:00:00[+-]\d\d:\d\d$/);
    await waitFor(() => expect(get).toHaveBeenCalledTimes(2));
  });

  it('move prefills location from the current deployment and sends it', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    fireEvent.click(await screen.findByTestId('deployment-move'));
    expect((screen.getByTestId('move-lat') as HTMLInputElement).value).toBe('42');
    expect((screen.getByTestId('move-lon') as HTMLInputElement).value).toBe('-1');
    fireEvent.change(screen.getByTestId('move-lat'), { target: { value: '43.5' } });
    fireEvent.change(screen.getByTestId('move-lon'), { target: { value: '-2.25' } });
    fireEvent.change(screen.getByTestId('move-reason'), { target: { value: 'moved' } });
    fireEvent.click(screen.getByTestId('move-submit'));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1].location).toEqual({ lat: 43.5, lon: -2.25 });
  });

  it('move requires a location for a fixed device and rejects out-of-range values', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    fireEvent.click(await screen.findByTestId('deployment-move'));
    fireEvent.change(screen.getByTestId('move-reason'), { target: { value: 'r' } });
    fireEvent.change(screen.getByTestId('move-lat'), { target: { value: '' } });
    fireEvent.change(screen.getByTestId('move-lon'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('move-submit'));
    expect(await screen.findByText('entities.assets.deployments.location_required')).toBeTruthy();
    fireEvent.change(screen.getByTestId('move-lat'), { target: { value: '91' } });
    fireEvent.change(screen.getByTestId('move-lon'), { target: { value: '0' } });
    fireEvent.click(screen.getByTestId('move-submit'));
    expect(await screen.findByText('entities.assets.deployments.location_invalid')).toBeTruthy();
    expect(post).not.toHaveBeenCalled();
  });

  it('move sends observesFeature null when the user cleared it', async () => {
    const FEATURE = 'urn:ngsi-ld:AgriParcel:a';
    get.mockImplementation(async () => ({ data: { deployments: [{ ...NEWEST, observesFeature: FEATURE }, OLDEST] } }));
    render(<DeviceDeployments deviceUrn={DEVICE} parcelIds={[FEATURE]} />);
    fireEvent.click(await screen.findByTestId('deployment-move'));
    fireEvent.change(screen.getByLabelText('wizard.observation.feature'), { target: { value: '__none__' } });
    fireEvent.change(screen.getByTestId('move-reason'), { target: { value: 'no longer tied to a parcel' } });
    fireEvent.click(screen.getByTestId('move-submit'));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1]).toHaveProperty('observesFeature', null);
  });

  it('move leaves observesFeature out when it was never set', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    fireEvent.click(await screen.findByTestId('deployment-move'));
    fireEvent.change(screen.getByTestId('move-reason'), { target: { value: 'r' } });
    fireEvent.click(screen.getByTestId('move-submit'));
    await waitFor(() => expect(post).toHaveBeenCalledTimes(1));
    expect(post.mock.calls[0][1]).not.toHaveProperty('observesFeature');
  });

  it('correct prefills the period location and sends it only when changed', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    fireEvent.click((await screen.findAllByTestId('deployment-correct'))[0]);
    expect((screen.getByTestId('correct-lat') as HTMLInputElement).value).toBe('42');
    expect((screen.getByTestId('correct-lon') as HTMLInputElement).value).toBe('-1');
    fireEvent.change(screen.getByTestId('correct-lat'), { target: { value: '42.1234' } });
    fireEvent.change(screen.getByTestId('correct-lon'), { target: { value: '-1.5678' } });
    fireEvent.change(screen.getByTestId('correct-reason'), { target: { value: 'exact position measured' } });
    fireEvent.click(screen.getByTestId('correct-submit'));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    const [url, body] = put.mock.calls[0];
    expect(url).toBe('/api/sensors/deployments/dep-2');
    expect(body.location).toEqual({ lat: 42.1234, lon: -1.5678 });
    expect(body).not.toHaveProperty('validFrom');
  });

  it('correct leaves location out when untouched and validates it when edited', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} />);
    fireEvent.click((await screen.findAllByTestId('deployment-correct'))[0]);
    fireEvent.change(screen.getByTestId('correct-reason'), { target: { value: 'r' } });
    fireEvent.change(screen.getByTestId('correct-lat'), { target: { value: '' } });
    fireEvent.change(screen.getByTestId('correct-lon'), { target: { value: '' } });
    fireEvent.click(screen.getByTestId('correct-submit'));
    expect(await screen.findByText('entities.assets.deployments.location_required')).toBeTruthy();
    fireEvent.change(screen.getByTestId('correct-lat'), { target: { value: '42' } });
    fireEvent.change(screen.getByTestId('correct-lon'), { target: { value: '200' } });
    fireEvent.click(screen.getByTestId('correct-submit'));
    expect(await screen.findByText('entities.assets.deployments.location_invalid')).toBeTruthy();
    expect(put).not.toHaveBeenCalled();
    fireEvent.change(screen.getByTestId('correct-lon'), { target: { value: '-1' } });
    fireEvent.click(screen.getByTestId('correct-submit'));
    expect(await screen.findByText('entities.assets.deployments.no_changes')).toBeTruthy();
    expect(put).not.toHaveBeenCalled();
  });

  it('correct sends observesFeature null when the user cleared it', async () => {
    const FEATURE = 'urn:ngsi-ld:AgriParcel:a';
    get.mockImplementation(async () => ({ data: { deployments: [{ ...NEWEST, observesFeature: FEATURE }] } }));
    render(<DeviceDeployments deviceUrn={DEVICE} parcelIds={[FEATURE]} />);
    fireEvent.click(await screen.findByTestId('deployment-correct'));
    fireEvent.change(screen.getByLabelText('wizard.observation.feature'), { target: { value: '__none__' } });
    fireEvent.change(screen.getByTestId('correct-reason'), { target: { value: 'wrong feature' } });
    fireEvent.click(screen.getByTestId('correct-submit'));
    await waitFor(() => expect(put).toHaveBeenCalledTimes(1));
    expect(put.mock.calls[0][1]).toHaveProperty('observesFeature', null);
  });

  it('offers the channels of the device profile for overrides', async () => {
    render(<DeviceDeployments deviceUrn={DEVICE} profileCode="prof-1" />);
    fireEvent.click(await screen.findByTestId('deployment-move'));
    expect(await screen.findByText('wizard.observation.overrides_title')).toBeTruthy();
  });

  it('falls back to the override keys when the profile cannot be resolved', async () => {
    const withOverrides = { ...NEWEST, channelOverrides: { soilMoisture: { observesFeature: 'urn:ngsi-ld:AgriParcel:a' } } };
    get.mockImplementation(async (url: string) => {
      if (url === '/api/sensors/profiles') throw new Error('down');
      return { data: { deployments: [withOverrides] } };
    });
    render(<DeviceDeployments deviceUrn={DEVICE} profileCode="prof-1" />);
    fireEvent.click(await screen.findByTestId('deployment-move'));
    expect(await screen.findByText('wizard.observation.overrides_title')).toBeTruthy();
  });

  it('readDeviceProfileCode reads hasDeviceProfile or refDeviceProfile, object or string', () => {
    const urn = 'urn:ngsi-ld:DeviceProfile:prof-1';
    expect(readDeviceProfileCode({ hasDeviceProfile: { type: 'Relationship', object: urn } })).toBe('prof-1');
    expect(readDeviceProfileCode({ refDeviceProfile: urn })).toBe('prof-1');
    expect(readDeviceProfileCode({})).toBeNull();
  });

  it('readDeviceProfileCode reads profileCode when there is no model (short or full-IRI key)', () => {
    const urn = 'urn:ngsi-ld:DeviceProfile:other';
    expect(readDeviceProfileCode({ profileCode: { type: 'Property', value: 'prof-1' } })).toBe('prof-1');
    expect(readDeviceProfileCode({ profileCode: 'prof-1' })).toBe('prof-1');
    expect(
      readDeviceProfileCode({ 'https://uri.etsi.org/ngsi-ld/default-context/profileCode': { type: 'Property', value: 'prof-1' }, hasDeviceProfile: urn }),
    ).toBe('prof-1');
  });
  it('readDeviceProfileCode: the stored default-context IRI is read, the old wrong one is not', () => {
    const stored = 'https://uri.etsi.org/ngsi-ld/default-context/profileCode';
    expect(readDeviceProfileCode({ [stored]: { type: 'Property', value: 'prof-1' } })).toBe('prof-1');
    expect(readDeviceProfileCode({ [stored]: 'prof-1' })).toBe('prof-1');
    expect(readDeviceProfileCode({ 'https://nkz-os.org/ns/profileCode': { type: 'Property', value: 'prof-1' } })).toBeNull();
  });
  describe('refDeviceModel', () => {
    const model = 'urn:ngsi-ld:DeviceModel:acme:m-1.v2';
    const deviceId = 'urn:ngsi-ld:Device:acme:d1';
    const old = 'urn:ngsi-ld:DeviceProfile:old';

    it('reads the short name before hasDeviceProfile, normalized or keyValues', () => {
      expect(readDeviceProfileCode({ id: deviceId, refDeviceModel: { type: 'Relationship', object: model }, hasDeviceProfile: old })).toBe('m-1.v2');
      expect(readDeviceProfileCode({ refDeviceModel: model })).toBe('m-1.v2');
    });

    it('the model wins when the two codes differ', () => {
      const ref = { type: 'Relationship', object: model };
      const stored = 'https://uri.etsi.org/ngsi-ld/default-context/profileCode';
      for (const profileCode of ['p', { type: 'Property', value: 'p' }]) {
        expect(readDeviceProfileCode({ id: deviceId, refDeviceModel: ref, profileCode, hasDeviceProfile: old })).toBe('m-1.v2');
        expect(readDeviceProfileCode({ refDeviceModel: ref, [stored]: profileCode })).toBe('m-1.v2');
        expect(
          readDeviceProfileCode({ 'https://smartdatamodels.org/dataModel.Device/refDeviceModel': ref, profileCode }),
        ).toBe('m-1.v2');
      }
      expect(readDeviceProfileCode({ id: deviceId, refDeviceModel: ref, profileCode: 'm-1.v2' })).toBe('m-1.v2');
    });

    it('a device with only the model resolves from it', () => {
      expect(readDeviceProfileCode({ id: deviceId, refDeviceModel: { type: 'Relationship', object: model } })).toBe('m-1.v2');
    });

    it('reads the model when profileCode is not usable', () => {
      for (const value of ['', null, 5]) {
        expect(readDeviceProfileCode({ refDeviceModel: model, profileCode: { type: 'Property', value } })).toBe('m-1.v2');
        expect(readDeviceProfileCode({ refDeviceModel: model, profileCode: value })).toBe('m-1.v2');
      }
    });

    it('reads the full IRI term', () => {
      expect(
        readDeviceProfileCode({ 'https://smartdatamodels.org/dataModel.Device/refDeviceModel': { type: 'Relationship', object: model } }),
      ).toBe('m-1.v2');
    });

    it('a malformed or foreign-tenant model falls back to profileCode, then the old relationship', () => {
      const bad = [
        'urn:ngsi-ld:DeviceModel:acme',
        'urn:ngsi-ld:DeviceModel:acme:a:b',
        'urn:ngsi-ld:DeviceProfile:acme:x',
        'urn:ngsi-ld:DeviceModel:acme:bad code',
        `urn:ngsi-ld:DeviceModel:acme:${'a'.repeat(65)}`,
        'urn:ngsi-ld:DeviceModel:acme:',
      ];
      for (const ref of bad) {
        expect(readDeviceProfileCode({ refDeviceModel: ref, profileCode: 'p' })).toBe('p');
        expect(readDeviceProfileCode({ refDeviceModel: ref, hasDeviceProfile: old })).toBe('old');
      }
      expect(readDeviceProfileCode({ id: 'urn:ngsi-ld:Device:other:d1', refDeviceModel: model, profileCode: 'p' })).toBe('p');
      expect(readDeviceProfileCode({ id: 'urn:ngsi-ld:Device:other:d1', refDeviceModel: model })).toBeNull();
    });

    it('accepts a model when the entity id is not a tenant Device urn', () => {
      expect(readDeviceProfileCode({ id: 'something', refDeviceModel: model })).toBe('m-1.v2');
    });
  });
});
