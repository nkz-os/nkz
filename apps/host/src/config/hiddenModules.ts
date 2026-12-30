/**
 * Modules the host neither lists in the menu nor routes to, whatever the catalogue says:
 * they have no page for a user (a backend-only service and a page with sample data).
 */
const HOST_HIDDEN_MODULES: ReadonlySet<string> = new Set(['intelligence', 'predictions']);

export const isHostHiddenModule = (moduleId: string): boolean => HOST_HIDDEN_MODULES.has(moduleId);
