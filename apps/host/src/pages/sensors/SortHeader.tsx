import React from 'react';
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react';
import type { SensorSort, SortKey } from './sensorList';

/** A column heading that sorts the list; says so to assistive technology through `aria-sort`. */
export const SortHeader: React.FC<{
  column: SortKey;
  label: string;
  sort: SensorSort;
  onSort: (column: SortKey) => void;
  className?: string;
}> = ({ column, label, sort, onSort, className = '' }) => {
  const active = sort.key === column;
  const Icon = !active ? ArrowUpDown : sort.direction === 'asc' ? ArrowUp : ArrowDown;
  return (
    <th
      scope="col"
      aria-sort={active ? (sort.direction === 'asc' ? 'ascending' : 'descending') : 'none'}
      className={`px-6 py-3 text-xs font-semibold text-nkz-muted uppercase tracking-wider ${className}`}
    >
      <button
        type="button"
        onClick={() => onSort(column)}
        className="inline-flex items-center gap-1 uppercase tracking-wider hover:text-nkz-text-primary focus:outline-none focus-visible:ring-2 focus-visible:ring-nkz-accent-base rounded"
      >
        {label}
        <Icon className={`w-3 h-3 ${active ? 'text-nkz-accent-strong' : 'text-nkz-text-muted'}`} aria-hidden="true" />
      </button>
    </th>
  );
};
