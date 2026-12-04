import { keepPreviousData, useQuery } from '@tanstack/react-query';
import { api, unwrap } from '../../shared/api/client';
import { hasRange, type RangeQuery } from './history';

export interface OrderFilters extends RangeQuery {
  board?: string;
  kind?: 'BATCH' | 'HOLD';
  reason?: 'end' | 'limits' | 'expired' | 'stopped';
  cursor?: string;
}

export interface PluginDataFilters extends RangeQuery {
  plugin?: string;
  type?: string;
  cursor?: string;
}

/** Unreachable: enabled already requires both ends. */
const NO_RANGE = 'A range needs both ends.';

export function useOrders(filters: OrderFilters) {
  return useQuery({
    queryKey: ['history', 'orders', filters],
    queryFn: async () => unwrap(await api.GET('/api/orders', { params: { query: filters } })),
    placeholderData: keepPreviousData,
  });
}

export function usePluginData(filters: PluginDataFilters) {
  return useQuery({
    queryKey: ['history', 'plugin-data', filters],
    queryFn: async () => unwrap(await api.GET('/api/plugin-data', { params: { query: filters } })),
    placeholderData: keepPreviousData,
  });
}

export function useReception(plugin: string, range: RangeQuery) {
  return useQuery({
    queryKey: ['results', 'reception', plugin, range],
    queryFn: async () => {
      if (!hasRange(range)) throw new Error(NO_RANGE);
      return unwrap(await api.GET('/api/results/reception', { params: { query: { plugin, ...range } } }));
    },
    enabled: plugin !== '' && hasRange(range),
  });
}
