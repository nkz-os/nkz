import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, act } from '@testing-library/react';

const flyTo = vi.fn();
const search = vi.fn();
const clear = vi.fn();
const geocoder = { results: [] as unknown[], loading: false, error: null as string | null, search, clear };
let viewer: unknown = { id: 'viewer' };
let mapMode = 'DRAW_GEOMETRY';

vi.mock('@/context/I18nContext', () => ({
  useI18n: () => ({
    t: (k: string, o?: Record<string, unknown>) => (o?.place ? `${k}:${String(o.place)}` : k),
    language: 'es',
  }),
}));
vi.mock('@/context/ViewerContext', () => ({ useViewerOptional: () => ({ cesiumViewer: viewer, mapMode }) }));
vi.mock('@/hooks/useGeocoder', () => ({ useGeocoder: () => geocoder }));
vi.mock('@/utils/cameraFraming', () => ({ flyToForResult: (...a: unknown[]) => flyTo(...a) }));

import { PlaceFinder } from '../PlaceFinder';

const village = {
  label: 'Villa Ejemplo, Región', name: 'Villa Ejemplo', secondary: 'Región',
  lat: 42.5, lon: -1.5, bbox: null, type: 'village', countryCode: 'es',
};
const geolocation = navigator.geolocation;
const setGeolocation = (value: unknown) =>
  Object.defineProperty(navigator, 'geolocation', { value, configurable: true });

beforeEach(() => {
  flyTo.mockClear(); search.mockClear(); clear.mockClear();
  geocoder.results = []; geocoder.error = null; geocoder.loading = false; viewer = { id: 'viewer' }; mapMode = 'DRAW_GEOMETRY';
});
afterEach(() => setGeolocation(geolocation));

describe('PlaceFinder', () => {
  it('searches as the person types and takes the map to the place picked', () => {
    geocoder.results = [village];
    const onArrived = vi.fn();
    render(<PlaceFinder onArrived={onArrived} />);
    fireEvent.change(screen.getByLabelText('wizard.place.label'), { target: { value: 'villa' } });
    expect(search).toHaveBeenCalledWith('villa');
    fireEvent.click(screen.getByText('Villa Ejemplo'));
    expect(flyTo).toHaveBeenCalledWith(viewer, village);
    expect(screen.getByRole('status').textContent).toBe('wizard.place.went:Villa Ejemplo');
    expect(clear).toHaveBeenCalled();
    expect(onArrived).toHaveBeenCalledTimes(1);
  });

  it('words its messages for a sensor when asked to place a point', () => {
    geocoder.results = [village];
    const { unmount } = render(<PlaceFinder target="point" />);
    expect(screen.getByRole('status').textContent).toBe('wizard.place.hint_point');
    fireEvent.change(screen.getByLabelText('wizard.place.label'), { target: { value: 'villa' } });
    fireEvent.click(screen.getByText('Villa Ejemplo'));
    expect(screen.getByRole('status').textContent).toBe('wizard.place.went_point:Villa Ejemplo');
    unmount();
    geocoder.results = [];
    render(<PlaceFinder />);
    expect(screen.getByRole('status').textContent).toBe('wizard.place.hint');
  });

  it('says so when nothing is found or the search does not answer, and never moves the map', () => {
    const { rerender } = render(<PlaceFinder />);
    expect(screen.getByRole('status').textContent).toBe('wizard.place.hint');
    fireEvent.change(screen.getByLabelText('wizard.place.label'), { target: { value: 'zzzz' } });
    // Nothing has answered yet: it is searching, not "not found".
    expect(screen.getByRole('status').textContent).toBe('wizard.place.searching');
    geocoder.loading = true;
    rerender(<PlaceFinder />);
    expect(screen.getByRole('status').textContent).toBe('wizard.place.searching');
    geocoder.loading = false;
    rerender(<PlaceFinder />);
    expect(screen.getByRole('status').textContent).toBe('wizard.place.no_results');
    // Typing again starts over.
    fireEvent.change(screen.getByLabelText('wizard.place.label'), { target: { value: 'zzzzy' } });
    expect(screen.getByRole('status').textContent).toBe('wizard.place.searching');
    fireEvent.change(screen.getByLabelText('wizard.place.label'), { target: { value: 'zzzz' } });
    geocoder.loading = true;
    rerender(<PlaceFinder />);
    geocoder.loading = false;
    rerender(<PlaceFinder />);
    geocoder.error = 'search_unavailable';
    rerender(<PlaceFinder />);
    expect(screen.getByRole('status').textContent).toBe('wizard.place.search_unavailable');
    expect(flyTo).not.toHaveBeenCalled();
  });

  it('reads the device position only when asked, and goes there', () => {
    const getCurrentPosition = vi.fn((ok: (p: unknown) => void) => ok({ coords: { latitude: 43.1, longitude: -2.2 } }));
    setGeolocation({ getCurrentPosition });
    const onArrived = vi.fn();
    render(<PlaceFinder onArrived={onArrived} />);
    expect(getCurrentPosition).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText('wizard.place.my_position'));
    expect(getCurrentPosition).toHaveBeenCalledTimes(1);
    expect(flyTo).toHaveBeenCalledWith(viewer, expect.objectContaining({ lat: 43.1, lon: -2.2, bbox: null }));
    expect(screen.getByRole('status').textContent).toBe('wizard.place.went_position');
    expect(onArrived).toHaveBeenCalledTimes(1);
  });

  it('leaves the map alone when the position is refused', () => {
    setGeolocation({ getCurrentPosition: (_ok: unknown, refused: () => void) => refused() });
    const onArrived = vi.fn();
    render(<PlaceFinder onArrived={onArrived} />);
    fireEvent.click(screen.getByText('wizard.place.my_position'));
    expect(flyTo).not.toHaveBeenCalled();
    expect(screen.getByRole('status').textContent).toBe('wizard.place.position_unavailable');
    expect(onArrived).not.toHaveBeenCalled();
  });

  it('uses what is current when a late position arrives, and ignores it once gone', () => {
    let answer: (p: unknown) => void = () => undefined;
    setGeolocation({ getCurrentPosition: (ok: (p: unknown) => void) => { answer = ok; } });
    const first = vi.fn();
    const latest = vi.fn();
    const { rerender, unmount } = render(<PlaceFinder onArrived={first} />);
    fireEvent.click(screen.getByText('wizard.place.my_position'));
    rerender(<PlaceFinder onArrived={latest} />);
    act(() => answer({ coords: { latitude: 43.1, longitude: -2.2 } }));
    expect(first).not.toHaveBeenCalled();
    expect(latest).toHaveBeenCalledTimes(1);

    flyTo.mockClear(); latest.mockClear();
    fireEvent.click(screen.getByText('wizard.place.my_position'));
    unmount();
    answer({ coords: { latitude: 43.1, longitude: -2.2 } });
    expect(flyTo).not.toHaveBeenCalled();
    expect(latest).not.toHaveBeenCalled();
  });

  it('stops saying "mark its corners" once the drawing is over', () => {
    geocoder.results = [village];
    const { rerender } = render(<PlaceFinder />);
    fireEvent.change(screen.getByLabelText('wizard.place.label'), { target: { value: 'villa' } });
    fireEvent.click(screen.getByText('Villa Ejemplo'));
    expect(screen.getByRole('status').textContent).toBe('wizard.place.went:Villa Ejemplo');
    mapMode = 'VIEW';
    rerender(<PlaceFinder />);
    expect(screen.getByRole('status').textContent).toBe('wizard.place.hint');
  });

  it('shows nothing without the main map', () => {
    viewer = null;
    const { container } = render(<PlaceFinder />);
    expect(container.innerHTML).toBe('');
  });
});

describe('GeometryEditor on the main map', () => {
  it('offers the intro with the way to start drawing, and drops it once a shape exists', async () => {
    vi.resetModules();
    const startDrawing = vi.fn();
    const state = { mapMode: 'VIEW', drawingType: null as string | null };
    vi.doMock('@/context/ViewerContext', () => ({
      useViewer: () => ({ cesiumViewer: { id: 'viewer' }, startDrawing, mapMode: state.mapMode, drawingType: state.drawingType }),
    }));
    const { GeometryEditor } = await import('../GeometryEditor');
    const intro = (begin: () => void) => <button onClick={begin}>go-there</button>;
    const { rerender } = render(
      <GeometryEditor geometryType="Polygon" onGeometryChange={() => undefined} mapIntro={intro} />,
    );
    fireEvent.click(screen.getByText('go-there'));
    expect(startDrawing).toHaveBeenCalledTimes(1);
    expect(startDrawing.mock.calls[0][0]).toBe('Polygon');

    // Already drawing: going somewhere else must not restart the shape.
    state.mapMode = 'DRAW_GEOMETRY';
    state.drawingType = 'Polygon';
    rerender(<GeometryEditor geometryType="Polygon" onGeometryChange={() => undefined} mapIntro={intro} />);
    fireEvent.click(screen.getByText('go-there'));
    expect(startDrawing).toHaveBeenCalledTimes(1);

    // Drawing another kind of shape (left over from before): this one does start.
    state.drawingType = 'Point';
    rerender(<GeometryEditor geometryType="Polygon" onGeometryChange={() => undefined} mapIntro={intro} />);
    fireEvent.click(screen.getByText('go-there'));
    expect(startDrawing).toHaveBeenCalledTimes(2);

    const shape = { type: 'Polygon' as const, coordinates: [[[0, 0], [0, 1], [1, 1], [0, 0]]] };
    rerender(
      <GeometryEditor geometryType="Polygon" initialGeometry={shape} onGeometryChange={() => undefined} mapIntro={intro} />,
    );
    expect(screen.queryByText('go-there')).toBeNull();
  });
});
