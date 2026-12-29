/**
 * A page of the host is loaded on demand from a file whose name changes with every release.
 * A tab opened before a release asks for a file that no longer exists; a network cut gives
 * the same failure. One reload fetches the current release; if the failure comes back within
 * the window, the reload is not repeated and the caller shows the notice instead.
 */

const MARK = 'nkz:chunk-reload-at';
export const RELOAD_WINDOW_MS = 5 * 60_000;

const IMPORT_FAILURE = /dynamically imported module|Importing a module script failed|Unable to preload CSS/i;

/** Whether an error is a failed load of one of the host's own files (not of a remote module). */
export function isOwnChunkFailure(error: unknown, origin: string = window.location.origin): boolean {
  const message = error instanceof Error ? error.message : typeof error === 'string' ? error : '';
  if (!IMPORT_FAILURE.test(message)) return false;
  const address = message.match(/https?:\/\/\S+/)?.[0];
  // Some browsers do not name the file ("Importing a module script failed."), and a stylesheet comes as a relative
  // path: taken as the host's own. Should it be a remote module, the cost is at most one reload per window.
  if (!address) return !/\/modules\//.test(message);
  try {
    const url = new URL(address);
    return url.origin === origin && url.pathname.startsWith('/assets/');
  } catch {
    return false;
  }
}

/** Reloads the page unless it already did within the window. Returns whether it is reloading. */
export function reloadOnceForStaleChunk(
  now: number = Date.now(),
  storage: Pick<Storage, 'getItem' | 'setItem'> | null = safeSessionStorage(),
  reload: () => void = () => window.location.reload(),
): boolean {
  if (!storage) return false; // without a mark there is no way to stop a loop
  try {
    const last = Number(storage.getItem(MARK));
    if (Number.isFinite(last) && last > 0 && now - last < RELOAD_WINDOW_MS) return false;
    storage.setItem(MARK, String(now));
  } catch {
    return false;
  }
  reload();
  return true;
}

function safeSessionStorage(): Storage | null {
  try {
    return window.sessionStorage ?? null;
  } catch {
    return null;
  }
}
