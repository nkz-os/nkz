/** The editor uploads or replaces the 3D model of an entity that already exists, as the wizard does. */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';

const MACHINE = 'urn:ngsi-ld:ManufacturingMachine:tenant-a:m1';
const GLB = '/api/assets/tenant-a/models/sprayer.glb';

const { api, upload } = vi.hoisted(() => ({
  api: {
    getSDMEntityInstance: vi.fn(),
    getSDMEntityInstances: vi.fn(),
    updateSDMEntity: vi.fn(),
    mergeSDMEntity: vi.fn(),
    deleteSDMEntityAttribute: vi.fn(),
    client: { get: vi.fn() },
  },
  upload: vi.fn(),
}));

vi.mock('@/services/api', () => ({ default: api, invalidateEntityCache: vi.fn() }));
vi.mock('@/services/parcelApi', () => ({ parcelApi: { updateParcelAttributes: vi.fn() } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));
vi.mock('@/utils/logger', () => ({
  logger: { warn: vi.fn(), error: vi.fn(), debug: vi.fn(), info: vi.fn(), log: vi.fn() },
}));
vi.mock('@/utils/minioAssets', () => ({
  uploadToMinIO: upload,
  isValid3DModelFile: () => true,
  getMaxFileSizeMB: () => 50,
}));

import { EntityEditorModal } from '../index';
import { rotationOf } from '../sections/modelRotation';

function openEditor(entity: Record<string, unknown>) {
  const onSuccess = vi.fn();
  api.getSDMEntityInstance.mockResolvedValue(entity);
  const { container } = render(
    <EntityEditorModal entityId={MACHINE} entityType="ManufacturingMachine" isOpen onClose={vi.fn()} onSuccess={onSuccess} />,
  );
  return { onSuccess, container };
}

const fileInput = (c: HTMLElement) => c.ownerDocument.querySelector('input[type="file"]') as HTMLInputElement;

beforeEach(() => {
  for (const fn of [api.getSDMEntityInstance, api.mergeSDMEntity, api.deleteSDMEntityAttribute, upload]) fn.mockReset();
  api.mergeSDMEntity.mockResolvedValue(undefined);
  api.deleteSDMEntityAttribute.mockResolvedValue(undefined);
});

describe('3D model in the entity editor', () => {
  it('uploads a model for a machine that has none, with the default scale and rotation', async () => {
    upload.mockResolvedValue(GLB);
    const { onSuccess, container } = openEditor({ id: MACHINE, type: 'ManufacturingMachine', name: { type: 'Property', value: 'Sprayer' } });
    await waitFor(() => expect(screen.getByText('wizard.upload.upload_model')).toBeTruthy());
    expect(screen.queryByText('editor.field.ref3DModel')).toBeNull(); // no plain text field any more
    const file = new File(['glb'], 'sprayer.glb', { type: 'model/gltf-binary' });
    fireEvent.change(fileInput(container), { target: { files: [file] } });
    await waitFor(() => expect(screen.getByText('wizard.upload.model_success')).toBeTruthy());
    fireEvent.click(screen.getByText('common.save'));
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    expect(api.mergeSDMEntity).toHaveBeenCalledWith(MACHINE, {
      ref3DModel: { type: 'Property', value: GLB },
      modelScale: { type: 'Property', value: 1 },
      modelRotation: { type: 'Property', value: [0, 0, 0] },
    });
  });

  it('replacing the model keeps the stored scale and rotation', async () => {
    upload.mockResolvedValue(GLB);
    const { onSuccess, container } = openEditor({
      id: MACHINE, type: 'ManufacturingMachine',
      ref3DModel: { type: 'Property', value: '/old.glb' },
      modelScale: { type: 'Property', value: 2 },
      modelRotation: { type: 'Property', value: [90, 0, 0] },
    });
    await waitFor(() => expect(screen.getByText('wizard.upload.model_success')).toBeTruthy());
    fireEvent.change(fileInput(container), { target: { files: [new File(['glb'], 'b.glb')] } });
    await waitFor(() => expect(upload).toHaveBeenCalled());
    fireEvent.click(screen.getByText('common.save'));
    await waitFor(() => expect(onSuccess).toHaveBeenCalled());
    expect(api.mergeSDMEntity).toHaveBeenCalledWith(MACHINE, { ref3DModel: { type: 'Property', value: GLB } });
  });

  it('rotation reads the stored array, and an old single number as the heading', () => {
    expect(rotationOf([10, 20, 30])).toEqual([10, 20, 30]);
    expect(rotationOf(45)).toEqual([45, 0, 0]);
    expect(rotationOf(undefined)).toEqual([0, 0, 0]);
  });
});
