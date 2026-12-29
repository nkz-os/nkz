/**
 * A link to the viewer followed without a reload: the page before and the viewer share the
 * viewer state at the same place of the route tree, so that state is not mounted again.
 */
import { describe, expect, it } from 'vitest';
import { act, fireEvent, render, screen } from '@testing-library/react';
import { BrowserRouter, Route, Routes, useNavigate } from 'react-router-dom';
import { ViewerProvider, useViewer } from '../ViewerContext';
import { useDeepLinkSelection } from '@/hooks/useDeepLinkSelection';

const D1 = { id: 'urn:ngsi-ld:Device:acme:d1', type: 'Device' };
const D2 = { id: 'urn:ngsi-ld:Device:acme:d2', type: 'Device' };

function List() {
  const navigate = useNavigate();
  return (
    <>
      {[D1, D2].map((d) => (
        <button key={d.id} onClick={() => navigate(`/entities?selectedEntity=${encodeURIComponent(d.id)}`)}>open {d.id}</button>
      ))}
    </>
  );
}

/** The viewer as far as the link goes: it resolves the selected id among what it has loaded. */
function Viewer() {
  const { selectedEntityId, selectedEntityType, selectEntity, activeLayers } = useViewer();
  const navigate = useNavigate();
  const selected = [D1, D2].find((d) => d.id === selectedEntityId);
  useDeepLinkSelection(selected, true, selectEntity);
  return (
    <>
      <p data-testid="selected">{selectedEntityId ?? 'none'}|{selectedEntityType ?? 'no type'}</p>
      <p data-testid="layers">{[...activeLayers].sort().join(',')}</p>
      <button onClick={() => selectEntity(D2.id, 'Device')}>pick d2</button>
      <button onClick={() => navigate('/sensors')}>back</button>
    </>
  );
}

const App = () => (
  <BrowserRouter>
    <Routes>
      <Route path="/sensors" element={<ViewerProvider><List /></ViewerProvider>} />
      <Route path="/entities" element={<ViewerProvider><Viewer /></ViewerProvider>} />
    </Routes>
  </BrowserRouter>
);
const at = (path: string) => { window.history.replaceState({}, '', path); };
const selected = () => screen.getByTestId('selected').textContent;

describe('viewer link followed without a reload', () => {
  it('selects the sensor whose row was clicked', async () => {
    at('/sensors');
    render(<App />);
    fireEvent.click(screen.getByText(`open ${D1.id}`));
    expect(await screen.findByText(`${D1.id}|Device`)).toBeTruthy();
  });

  it('selects the second one after coming back, not the one of the earlier visit', async () => {
    at('/sensors');
    render(<App />);
    fireEvent.click(screen.getByText(`open ${D1.id}`));
    await screen.findByText(`${D1.id}|Device`);
    fireEvent.click(screen.getByText('back'));
    fireEvent.click(await screen.findByText(`open ${D2.id}`));
    expect(await screen.findByText(`${D2.id}|Device`)).toBeTruthy();
  });

  it('leaves alone what the user picks on the page afterwards', async () => {
    at('/sensors');
    render(<App />);
    fireEvent.click(screen.getByText(`open ${D1.id}`));
    await screen.findByText(`${D1.id}|Device`);
    act(() => { fireEvent.click(screen.getByText('pick d2')); });
    expect(selected()).toBe(`${D2.id}|Device`);
  });

  it('still selects when the page is opened on the link', async () => {
    at(`/entities?selectedEntity=${encodeURIComponent(D1.id)}&activeLayers=vegetation`);
    render(<App />);
    expect(await screen.findByText(`${D1.id}|Device`)).toBeTruthy();
    expect(screen.getByTestId('layers').textContent).toContain('vegetation');
  });
});
