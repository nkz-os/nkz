// The items of the breadcrumb for an address: menu entries, modules and core pages.

import type React from 'react';
import { Home, Leaf } from 'lucide-react';
import { getNavigationItemByPath } from '@/config/navigation';
import { moduleLabel, type ModuleTextSource } from '@/utils/moduleI18n';

export interface BreadcrumbItem {
  label: string;
  path: string;
  icon?: React.ComponentType<{ className?: string }>;
}

/** Core pages that are reached from the dashboard, not from the menu: their names in the breadcrumb. */
const CORE_PAGE_LABELS: Record<string, string> = {
  '/weather': 'navigation.weather',
  '/sensors': 'navigation.sensors',
  '/parcels': 'navigation.parcels',
  '/settings': 'navigation.settings',
  '/alerts': 'navigation.alerts',
  '/risks': 'navigation.risks',
  '/robots': 'navigation.robots',
};

/**
 * Generate breadcrumb items from current route
 * Supports both static navigation items and dynamic addon modules
 */
export const generateBreadcrumbsFromPath = (
  pathname: string,
  modules: Array<ModuleTextSource & { id: string; routePath: string; metadata?: { icon?: string } }> = [],
  lang?: string
): BreadcrumbItem[] => {
  const segments = pathname.split('/').filter(Boolean);
  const items: BreadcrumbItem[] = [];

  // Always start with dashboard
  items.push({
    label: 'dashboard.title',
    path: '/dashboard',
    icon: Home,
  });

  // Build path segments
  let currentPath = '';
  for (const segment of segments) {
    currentPath += `/${segment}`;
    
    // Skip dashboard since we already added it
    if (currentPath === '/dashboard') {
      continue;
    }

    // First, try to find navigation item for this path (static core/admin items)
    const navItem = getNavigationItemByPath(currentPath);
    
    if (navItem) {
      items.push({
        label: navItem.label,
        path: navItem.path,
        icon: navItem.icon,
      });
    } else {
      // If not found in static navigation, try to find in dynamic modules
      const module = modules.find(
        m => m.routePath === currentPath || currentPath.startsWith(m.routePath + '/')
      );
      
      if (module) {
        items.push({
          label: moduleLabel(module, lang),
          path: module.routePath,
          icon: Leaf, // Default icon for modules
        });
      } else {
        // A core page without a menu entry has a translated name; anything else shows its segment, capitalized
        items.push({
          label: CORE_PAGE_LABELS[currentPath] ?? segment.charAt(0).toUpperCase() + segment.slice(1).replace(/-/g, ' '),
          path: currentPath,
        });
      }
    }
  }

  return items;
};
