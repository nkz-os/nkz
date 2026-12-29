import { useEffect, useRef } from 'react';

interface LinkedEntity { id: string; type?: string; _type?: string }
type Select = (id: string, type: string | null, options: { cameraFrame: boolean }) => void;

/** The machine list rewrites `type` as a label, so its broker type is named here. */
const typeOf = (entity: LinkedEntity) => (entity._type === 'machine' ? 'ManufacturingMachine' : entity.type ?? null);

/**
 * `?selectedEntity=<id>` names an entity before it is loaded. Once it is loaded and the map is
 * ready, select it as a click in the entity list does: with its type, and framed by the camera.
 * Once only, and the camera stays where it is if the user has already moved the map.
 */
export function useDeepLinkSelection(selected: LinkedEntity | null | undefined, mapReady: boolean, select: Select) {
  const wanted = useRef(new URLSearchParams(window.location.search).get('selectedEntity'));

  const onArrival = useRef(selected?.id);
  const touched = useRef(false);

  useEffect(() => {
    if (!wanted.current) return;
    const onMapInput = (e: Event) => { if (e.target instanceof HTMLCanvasElement) touched.current = true; };
    const events = ['pointerdown', 'wheel'] as const;
    events.forEach((name) => window.addEventListener(name, onMapInput, { capture: true, passive: true }));
    return () => events.forEach((name) => window.removeEventListener(name, onMapInput, { capture: true }));
  }, []);

  useEffect(() => {
    if (!wanted.current || !selected) return;
    const linked = selected.id === wanted.current;
    // What was selected on arrival is of an earlier visit, not a choice made meanwhile.
    if (!linked && selected.id === onArrival.current) return;
    if (linked && !mapReady) return;
    wanted.current = null; // done, or the user picked something else meanwhile
    if (linked) select(selected.id, typeOf(selected), { cameraFrame: !touched.current });
  }, [selected, mapReady, select]);
}
