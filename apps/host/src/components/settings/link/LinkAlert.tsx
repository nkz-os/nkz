import type { ReactNode } from 'react';
import { AlertTriangle } from 'lucide-react';

interface LinkAlertProps {
  tone: 'warning' | 'danger';
  children: ReactNode;
  testId?: string;
}

const TONES = {
  warning: 'bg-nkz-warning-soft border-nkz-warning/30 text-nkz-warning-strong',
  danger: 'bg-nkz-danger-soft border-nkz-danger/30 text-nkz-danger-strong',
};

/** A boxed notice with an icon; the content is the caller's. */
export function LinkAlert({ tone, children, testId }: LinkAlertProps) {
  return (
    <div role="alert" data-testid={testId} className={`flex items-start gap-2 border rounded-lg px-3 py-2 ${TONES[tone]}`}>
      <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5" />
      <div className="text-sm space-y-1 min-w-0">{children}</div>
    </div>
  );
}
