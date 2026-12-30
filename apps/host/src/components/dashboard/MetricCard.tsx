import React from 'react';
import type { LucideIcon } from 'lucide-react';

interface MetricCardProps {
  title: string;
  value: React.ReactNode;
  description?: React.ReactNode;
  icon: LucideIcon;
  accentIcon?: LucideIcon;
  footer?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
  contentClassName?: string;
}

export const MetricCard: React.FC<MetricCardProps> = ({
  title,
  value,
  description,
  icon: Icon,
  accentIcon: AccentIcon,
  footer,
  children,
  className = '',
  contentClassName = '',
}) => {
  return (
    <div
      className={`rounded-2xl border border-nkz-border bg-nkz-surface p-6 text-nkz-text-primary shadow-sm ${className}`}
    >
      <div className={`flex items-start justify-between gap-4 mb-4 ${contentClassName}`}>
        <div className="flex items-center justify-center w-12 h-12 bg-nkz-accent-soft text-nkz-accent-strong rounded-xl">
          <Icon className="w-6 h-6" />
        </div>
        {AccentIcon ? <AccentIcon className="w-5 h-5 text-nkz-text-secondary" /> : null}
      </div>

      <div>
        <h3 className="text-sm font-medium text-nkz-text-secondary mb-1">{title}</h3>
        <div className="text-3xl font-bold leading-tight">{value}</div>
        {description ? (
          <p className="mt-2 text-sm text-nkz-text-secondary">{description}</p>
        ) : null}
      </div>

      {children ? <div className="mt-4 space-y-3">{children}</div> : null}

      {footer ? (
        <div className="mt-3 pt-3 border-t border-nkz-border text-xs text-nkz-text-secondary">
          {footer}
        </div>
      ) : null}
    </div>
  );
};

export default MetricCard;
