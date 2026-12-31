// =============================================================================
// Breadcrumb Component - Navigation Context
// =============================================================================
// Provides breadcrumb navigation to help users understand their location
// in the application hierarchy.

import React from 'react';
import { useLocation, Link } from 'react-router-dom';
import { ChevronRight } from 'lucide-react';
import { useI18n } from '@/context/I18nContext';
import { useModules } from '@/context/ModuleContext';
import { generateBreadcrumbsFromPath, type BreadcrumbItem } from './breadcrumbPath';

export type { BreadcrumbItem };


interface BreadcrumbProps {
  /** Custom breadcrumb items (overrides auto-generation) */
  items?: BreadcrumbItem[];
  /** Hide the home/dashboard item */
  hideHome?: boolean;
  /** Additional class names */
  className?: string;
}


export const Breadcrumb: React.FC<BreadcrumbProps> = ({
  items,
  hideHome = false,
  className = '',
}) => {
  const location = useLocation();
  const { t, language } = useI18n();
  const { modules } = useModules();

  // Generate breadcrumbs if not provided (includes support for dynamic modules)
  const breadcrumbItems = items || generateBreadcrumbsFromPath(location.pathname, modules || [], language);

  // Filter out home if hideHome is true
  const displayItems = hideHome 
    ? breadcrumbItems.filter(item => item.path !== '/dashboard')
    : breadcrumbItems;

  // Don't render if only one item (usually just dashboard on dashboard page)
  if (displayItems.length <= 1) {
    return null;
  }

  return (
    <nav 
      className={`flex items-center space-x-2 text-sm text-nkz-text-secondary mb-4 ${className}`}
      aria-label="Breadcrumb"
    >
      {displayItems.map((item, index) => {
        const isLast = index === displayItems.length - 1;
        const Icon = item.icon;
        const label = t(item.label) || item.label;

        return (
          <React.Fragment key={item.path}>
            {index > 0 && (
              <ChevronRight className="w-4 h-4 text-nkz-muted flex-shrink-0" />
            )}
            {isLast ? (
              <div className="flex items-center text-nkz-text-primary font-medium">
                {Icon && <Icon className="w-4 h-4 mr-1" />}
                <span>{label}</span>
              </div>
            ) : (
              <Link
                to={item.path}
                className="flex items-center hover:text-nkz-text-primary transition-colors"
              >
                {Icon && <Icon className="w-4 h-4 mr-1" />}
                <span>{label}</span>
              </Link>
            )}
          </React.Fragment>
        );
      })}
    </nav>
  );
};

