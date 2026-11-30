// =============================================================================
// Entity editor events - open the editor and hear about saved entities
// =============================================================================
// Kept apart from the editor itself so any part of the app (or an SDK module)
// can open it without loading the editor's code.

const EDITOR_EVENT = 'nkz:open-entity-editor';
const SAVED_EVENT = 'nkz:entity-saved';

export interface EditorEventDetail {
  entityId: string;
  entityType: string;
}

export function initEntityEditorListener(
  onOpen: (detail: EditorEventDetail) => void
): () => void {
  const handler = (e: Event) => {
    const detail = (e as CustomEvent<EditorEventDetail>).detail;
    if (detail?.entityId && detail?.entityType) {
      onOpen(detail);
    }
  };
  window.addEventListener(EDITOR_EVENT, handler);
  return () => window.removeEventListener(EDITOR_EVENT, handler);
}

export function openEntityEditor(entityId: string, entityType: string): void {
  window.dispatchEvent(new CustomEvent<EditorEventDetail>(EDITOR_EVENT, {
    detail: { entityId, entityType },
  }));
}

/** Tell the app an entity was saved, so views showing it can reload. */
export function announceEntitySaved(entityId: string, entityType: string): void {
  window.dispatchEvent(new CustomEvent<EditorEventDetail>(SAVED_EVENT, {
    detail: { entityId, entityType },
  }));
}

export function onEntitySaved(callback: (detail: EditorEventDetail) => void): () => void {
  const handler = (e: Event) => callback((e as CustomEvent<EditorEventDetail>).detail);
  window.addEventListener(SAVED_EVENT, handler);
  return () => window.removeEventListener(SAVED_EVENT, handler);
}
