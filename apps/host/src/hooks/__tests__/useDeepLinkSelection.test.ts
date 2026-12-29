import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useDeepLinkSelection } from '../useDeepLinkSelection';

const D1 = { id: 'urn:ngsi-ld:Device:acme:d1', type: 'Device', _type: 'sensor' };
const select = vi.fn();
type Props = { selected: any; ready: boolean };
const run = (initialProps: Props) =>
  renderHook(({ selected, ready }: Props) => useDeepLinkSelection(selected, ready, select), { initialProps });
const open = (search: string) => window.history.replaceState({}, '', `/entities${search}`);

beforeEach(() => { select.mockClear(); open(`?selectedEntity=${encodeURIComponent(D1.id)}`); });
afterEach(() => open(''));

describe('useDeepLinkSelection', () => {
  it('selects the linked entity once it is loaded and the map is ready, only once', () => {
    const { rerender } = run({ selected: null, ready: false });
    rerender({ selected: D1, ready: false });
    expect(select).not.toHaveBeenCalled();
    rerender({ selected: D1, ready: true });
    expect(select).toHaveBeenCalledExactlyOnceWith(D1.id, 'Device', { cameraFrame: true });
    rerender({ selected: { ...D1 }, ready: true });
    expect(select).toHaveBeenCalledTimes(1);
  });

  it('also when the map is ready first', () => {
    const { rerender } = run({ selected: null, ready: true });
    rerender({ selected: D1, ready: true });
    expect(select).toHaveBeenCalledTimes(1);
  });

  it('leaves alone what the user picked meanwhile', () => {
    const { rerender } = run({ selected: null, ready: true });
    rerender({ selected: { ...D1, id: 'other' }, ready: true });
    rerender({ selected: D1, ready: true });
    expect(select).not.toHaveBeenCalled();
  });

  it('does not take the selection of an earlier visit for a choice made meanwhile', () => {
    const { rerender } = run({ selected: { ...D1, id: 'earlier' }, ready: true });
    expect(select).not.toHaveBeenCalled();
    rerender({ selected: D1, ready: true });
    expect(select).toHaveBeenCalledExactlyOnceWith(D1.id, 'Device', { cameraFrame: true });
  });

  it('does not move again when the list is refreshed', () => {
    const { rerender } = run({ selected: D1, ready: true });
    rerender({ selected: undefined, ready: true });
    rerender({ selected: { ...D1 }, ready: true });
    rerender({ selected: { ...D1 }, ready: false });
    rerender({ selected: { ...D1 }, ready: true });
    expect(select).toHaveBeenCalledTimes(1);
  });

  it.each(['wheel', 'pointerdown'])('selects without moving the camera if the user already moved the map (%s)', (name) => {
    const { rerender } = run({ selected: null, ready: true });
    const canvas = document.body.appendChild(document.createElement('canvas'));
    canvas.dispatchEvent(new Event(name, { bubbles: true }));
    canvas.remove();
    rerender({ selected: D1, ready: true });
    expect(select).toHaveBeenCalledExactlyOnceWith(D1.id, 'Device', { cameraFrame: false });
  });

  it('a click outside the map does not count as moving it', () => {
    const { rerender } = run({ selected: null, ready: true });
    document.body.dispatchEvent(new Event('pointerdown', { bubbles: true }));
    rerender({ selected: D1, ready: true });
    expect(select).toHaveBeenCalledWith(D1.id, 'Device', { cameraFrame: true });
  });

  it('does nothing without a link', () => {
    open('');
    run({ selected: D1, ready: true });
    expect(select).not.toHaveBeenCalled();
  });

  it('names the broker type of a machine, not its label', () => {
    run({ selected: { id: D1.id, type: 'Tractor', _type: 'machine' }, ready: true });
    expect(select).toHaveBeenCalledWith(D1.id, 'ManufacturingMachine', { cameraFrame: true });
  });
});
