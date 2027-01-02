import { isLocalAddon } from '@/config/localAddons';

/**
 * Modules the host neither lists in the menu nor routes to, whatever the catalogue says.
 *
 * Why: each one has no page a user can use yet.
 *   - intelligence: a backend-only service; its page only described its endpoints.
 *   - predictions: its page shows sample data, not the user's.
 *
 * How a module leaves this list: when it ships a page for users, delete its id here
 * (and its line above) in the same change; the menu and the routes then pick it up
 * from the catalogue again with no other edit. Do not add a module here to hide a
 * bug: this list is only for modules without a user page.
 */
const HOST_HIDDEN_MODULES: ReadonlySet<string> = new Set(['intelligence', 'predictions']);

/** What the host needs to know of a module to tell whether it has a page. */
interface PageSource {
  id: string;
  remoteEntry?: string;
}

/**
 * True when the host can open a page for the module: one of its own (`localAddons`) or the one the
 * module serves (`remoteEntry`). A catalogue entry with neither only leads to a failed load, and the
 * core pages (`/entities`…) have their own menu entry already.
 */
export const hasModulePage = (module: PageSource): boolean =>
  !HOST_HIDDEN_MODULES.has(module.id) && (isLocalAddon(module.id) || Boolean(module.remoteEntry));

/** The modules a menu may list: every menu of the host goes through this. */
export const withModulePage = <T extends PageSource>(modules: readonly T[] | null | undefined): T[] =>
  Array.isArray(modules) ? modules.filter((module) => module?.id && hasModulePage(module)) : [];
