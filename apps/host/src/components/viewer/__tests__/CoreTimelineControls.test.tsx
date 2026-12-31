import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, fireEvent } from '@testing-library/react';
import { CoreTimelineControls } from '../CoreTimelineControls';

const setCurrentDate = vi.fn();
const setPhotoWindowDays = vi.fn();
const setPhotoTags = vi.fn();
vi.mock('@/context/ViewerContext', () => ({
  useViewer: () => ({
    currentDate: new Date('2026-05-18T00:00:00Z'),
    setCurrentDate,
    photoWindowDays: 30,
    setPhotoWindowDays,
    photoTags: null,
    setPhotoTags,
  }),
}));
vi.mock('react-i18next', () => ({ useTranslation: () => ({ t: (k: string) => k }) }));

describe('CoreTimelineControls', () => {
  beforeEach(() => {
    setCurrentDate.mockClear();
    setPhotoWindowDays.mockClear();
    setPhotoTags.mockClear();
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it('toggling a tag from "all" selects every other tag; "all" chip resets', () => {
    const { getByText } = render(<CoreTimelineControls />);
    fireEvent.click(getByText('viewer.fieldPhotos.tag.pest'));
    const arg = setPhotoTags.mock.calls[0][0] as Set<string>;
    expect(arg.has('pest')).toBe(false);
    expect(arg.size).toBe(6);
    fireEvent.click(getByText('viewer.fieldPhotos.allTags'));
    expect(setPhotoTags).toHaveBeenLastCalledWith(null);
  });

  it('selects a window when a window button is clicked', () => {
    const { getByText } = render(<CoreTimelineControls />);
    fireEvent.click(getByText('viewer.fieldPhotos.window7'));
    expect(setPhotoWindowDays).toHaveBeenCalledWith(7);
  });

  it('sets All (null) window', () => {
    const { getByText } = render(<CoreTimelineControls />);
    fireEvent.click(getByText('viewer.fieldPhotos.windowAll'));
    expect(setPhotoWindowDays).toHaveBeenCalledWith(null);
  });

  it('keeps the 7/30/90/All window buttons', () => {
    const { getByText } = render(<CoreTimelineControls />);
    for (const [key, days] of [
      ['viewer.fieldPhotos.window7', 7],
      ['viewer.fieldPhotos.window30', 30],
      ['viewer.fieldPhotos.window90', 90],
      ['viewer.fieldPhotos.windowAll', null],
    ] as const) {
      fireEvent.click(getByText(key));
      expect(setPhotoWindowDays).toHaveBeenLastCalledWith(days);
    }
    expect(setPhotoWindowDays).toHaveBeenCalledTimes(4);
  });

  it('labels the window group as field photos around the date', () => {
    const { getByText } = render(<CoreTimelineControls />);
    expect(getByText('viewer.fieldPhotos.window')).toBeTruthy();
  });

  it('renders no date input', () => {
    const { container, queryByLabelText } = render(<CoreTimelineControls />);
    expect(container.querySelector('input')).toBeNull();
    expect(queryByLabelText('viewer.fieldPhotos.currentDate')).toBeNull();
  });

  it('moves the cursor to UTC midnight of today when Today is clicked', () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date('2026-07-15T17:42:11Z'));
    const { getByText } = render(<CoreTimelineControls />);
    fireEvent.click(getByText('viewer.timeline.today'));
    expect(setCurrentDate).toHaveBeenCalledTimes(1);
    const arg = setCurrentDate.mock.calls[0][0] as Date;
    expect(arg).toBeInstanceOf(Date);
    expect(arg.toISOString()).toBe('2026-07-15T00:00:00.000Z');
  });

  it('names both groups for assistive technology, since the window label is not shown on a phone', () => {
    const { getByRole } = render(<CoreTimelineControls />);
    expect(getByRole('group', { name: 'viewer.fieldPhotos.window' })).toBeTruthy();
    expect(getByRole('group', { name: 'viewer.fieldPhotos.filterTags' })).toBeTruthy();
  });
});
