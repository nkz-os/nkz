/** IconUploader: a failed upload is worded in the user's language, without the text it carried. */
import { describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';

const { uploadAsset } = vi.hoisted(() => ({ uploadAsset: vi.fn() }));
vi.mock('@/services/api', () => ({ default: { uploadAsset } }));
vi.mock('@/utils/logger', () => ({ logger: { error: vi.fn(), warn: vi.fn(), debug: vi.fn(), log: vi.fn() } }));
vi.mock('@/context/I18nContext', () => ({ useI18n: () => ({ t: (key: string) => key }) }));

import { IconUploader } from '../IconUploader';

const pick = (container: HTMLElement) => {
  const input = container.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [new File(['x'], 'probe.png', { type: 'image/png' })] } });
};

describe('IconUploader failure', () => {
  it.each([
    [Object.assign(new Error('Request failed with status code 500'), { response: { status: 500, data: { error: 'S3 PutObject failed: bucket nkz-assets unreachable' } } }), 'failure.unavailable'],
    [Object.assign(new Error('Network Error'), { code: 'ERR_NETWORK' }), 'failure.offline'],
  ])('%s', async (failure, reason) => {
    uploadAsset.mockRejectedValue(failure);
    const { container } = render(<IconUploader onUpload={vi.fn()} />);
    pick(container);

    expect(await screen.findByText(`wizard.upload.icon_failed. ${reason}`)).toBeTruthy();
    expect(container.textContent).not.toMatch(/S3|bucket|status code|Network Error/);
  });

  it('shows the reason the server gives when it refuses the file', async () => {
    uploadAsset.mockRejectedValue(Object.assign(new Error('Request failed with status code 422'),
      { response: { status: 422, data: { error: 'The image is larger than 512 px' } } }));
    const { container } = render(<IconUploader onUpload={vi.fn()} />);
    pick(container);

    expect(await screen.findByText('wizard.upload.icon_failed. The image is larger than 512 px')).toBeTruthy();
  });
});
