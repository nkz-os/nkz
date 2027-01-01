import type { ReactNode } from 'react';
import { useAuth } from '@/context/KeycloakAuthContext';
import { WeatherPageReadsProvider } from '@/hooks/WeatherPageReadsProvider';

/** The weather cards inside ask once between them, for this organisation and this person. */
export function WeatherPageScope({ children }: { children: ReactNode }) {
  const { tenantId, user } = useAuth();
  return <WeatherPageReadsProvider owner={`${tenantId}:${user?.id ?? ''}`}>{children}</WeatherPageReadsProvider>;
}
