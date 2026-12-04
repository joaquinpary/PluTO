import { screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { http, HttpResponse } from 'msw';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { pluginRow } from '../../test/fixtures';
import { renderWithProviders } from '../../test/render';
import { server } from '../../test/server';
import { ResultsTab } from './ResultsTab';

const PLUGIN = pluginRow();

describe('ResultsTab', () => {
  afterEach(() => vi.restoreAllMocks());

  it('compares two reception periods side by side and exports each one', async () => {
    const receptionUrls: URL[] = [];
    server.use(
      http.get('/api/plugins', () => HttpResponse.json([PLUGIN])),
      http.get('/api/results/reception', ({ request }) => {
        const url = new URL(request.url);
        receptionUrls.push(url);
        if (url.searchParams.get('format') === 'csv') {
          return new HttpResponse('date,packets\n', { headers: { 'Content-Type': 'text/csv' } });
        }
        return HttpResponse.json({ days: [{ date: '2026-10-06', packets: 4, crc_errors: 1, rssi_mean: -98.5, snr_mean: 3.2 }] });
      }),
    );
    const user = userEvent.setup();
    renderWithProviders(<ResultsTab />);

    expect(screen.queryByText(/Error de apuntamiento/)).not.toBeInTheDocument();
    await screen.findByRole('option', { name: PLUGIN.name });
    await user.selectOptions(screen.getByLabelText('Instancia'), PLUGIN.plugin_uuid);

    await waitFor(() => expect(receptionUrls).toHaveLength(2));
    expect(new Set(receptionUrls.map((url) => url.searchParams.get('from'))).size).toBe(2);
    expect(receptionUrls.every((url) => url.searchParams.get('plugin') === PLUGIN.plugin_uuid)).toBe(true);
    expect(await screen.findAllByText(/4 paquetes/)).toHaveLength(2);

    URL.createObjectURL = vi.fn(() => 'blob:reception');
    URL.revokeObjectURL = vi.fn();
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const csvButtons = screen.getAllByRole('button', { name: 'Exportar CSV' });
    expect(csvButtons).toHaveLength(2);
    await user.click(csvButtons[0]);

    await waitFor(() => expect(click).toHaveBeenCalled());
    const csv = receptionUrls[receptionUrls.length - 1];
    expect(csv.searchParams.get('format')).toBe('csv');
    expect(csv.searchParams.get('plugin')).toBe(PLUGIN.plugin_uuid);
  });
});
