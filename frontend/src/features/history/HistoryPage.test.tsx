import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { describe, expect, it } from 'vitest';
import { boardRow, pluginRow } from '../../test/fixtures';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/server';
import { HistoryPage } from './HistoryPage';

const DEVICE = 'a1b2c3d4e5f6';

describe('HistoryPage', () => {
  it('opens on the orders of the board of the link, without a positions tab', async () => {
    const urls: URL[] = [];
    server.use(
      http.get('/api/boards', () => HttpResponse.json([boardRow()])),
      http.get('/api/plugins', () => HttpResponse.json([pluginRow()])),
      http.get('/api/orders', ({ request }) => {
        urls.push(new URL(request.url));
        return HttpResponse.json({ next: null, previous: null, results: [] });
      }),
    );
    renderWithProviders(<HistoryPage />, `/history?board=${DEVICE}`);

    expect(screen.getByRole('heading', { name: 'Historial' })).toBeInTheDocument();
    expect(screen.getByRole('tab', { name: 'Órdenes' })).toHaveAttribute('aria-selected', 'true');
    expect(screen.queryByRole('tab', { name: 'Posiciones' })).not.toBeInTheDocument();
    await waitFor(() => expect(urls[urls.length - 1]?.searchParams.get('board')).toBe(DEVICE));
  });

  it('filters the orders by kind', async () => {
    const urls: URL[] = [];
    const plugin = pluginRow();
    server.use(
      http.get('/api/boards', () => HttpResponse.json([boardRow()])),
      http.get('/api/orders', ({ request }) => {
        urls.push(new URL(request.url));
        return HttpResponse.json({
          next: null,
          previous: null,
          results: [{
            id: 7, board: DEVICE, plugin: plugin.plugin_uuid, kind: 'HOLD', reason: 'limits', t0_ms: 1760270400000,
            t_end_ms: 1760270400000, t_sent_ms: 1760270400000, point_count: 0, created_at: '2026-10-12T12:00:00Z',
          }],
        });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<HistoryPage />, '/history?tab=orders');

    expect(await screen.findByRole('row', { name: /Fuera de los límites/ })).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText('Tipo de orden'), 'HOLD');

    await waitFor(() => expect(urls[urls.length - 1].searchParams.get('kind')).toBe('HOLD'));
  });
});
