import { BarChart } from '@mantine/charts';
import { Group, Paper, SimpleGrid, Stack, Table, Text, Title } from '@mantine/core';
import { useState } from 'react';
import { api } from '../../shared/api/client';
import { useReception } from './queries';
import { ApiErrorAlert } from '../../shared/components/ApiErrorAlert';
import { CsvButton } from './CsvButton';
import { RangeInput } from './RangeInput';
import { PluginSelect } from './ResourceSelects';
import { comparisonRanges, fixed, hasRange, receptionSummary, toRangeQuery, type DateRange } from './history';

interface PeriodProps {
  plugin: string;
  label: string;
  initialRange: DateRange;
  csvName: string;
}

function ReceptionPeriod({ plugin, label, initialRange, csvName }: PeriodProps) {
  const [range, setRange] = useState<DateRange>(initialRange);
  const query = toRangeQuery(range);
  const reception = useReception(plugin, query);
  const days = reception.data?.days ?? [];
  const summary = receptionSummary(days);

  return (
    <Paper withBorder p="md">
      <Stack>
        <Group align="end">
          <RangeInput label={label} value={range} onChange={setRange} />
          <CsvButton
            filename={csvName}
            disabled={!plugin || !hasRange(query)}
            download={async () => {
              if (!hasRange(query)) throw new Error('A range needs both ends.');
              return api.GET('/api/results/reception', {
                params: { query: { plugin, ...query, format: 'csv' } },
                parseAs: 'blob',
              });
            }}
          />
        </Group>
        <ApiErrorAlert error={reception.error} title="No se pudo cargar la recepción" />
        {plugin && reception.data && (
          <>
            <Text size="sm">
              {summary.packets} paquetes · {summary.crc_errors} con error de CRC · RSSI medio {fixed(summary.rssi_mean)} dBm ·
              SNR medio {fixed(summary.snr_mean)} dB
            </Text>
            {days.length > 0 && (
              <BarChart h={200} dataKey="date" data={[...days]} series={[{ name: 'packets', label: 'Paquetes', color: 'teal.6' }]} />
            )}
            <Table striped>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Día</Table.Th>
                  <Table.Th>Paquetes</Table.Th>
                  <Table.Th>CRC</Table.Th>
                  <Table.Th>RSSI (dBm)</Table.Th>
                  <Table.Th>SNR (dB)</Table.Th>
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {days.map((day) => (
                  <Table.Tr key={day.date}>
                    <Table.Td>{day.date}</Table.Td>
                    <Table.Td>{day.packets}</Table.Td>
                    <Table.Td>{day.crc_errors}</Table.Td>
                    <Table.Td>{fixed(day.rssi_mean)}</Table.Td>
                    <Table.Td>{fixed(day.snr_mean)}</Table.Td>
                  </Table.Tr>
                ))}
              </Table.Tbody>
            </Table>
          </>
        )}
      </Stack>
    </Paper>
  );
}

function ReceptionSection() {
  const [plugin, setPlugin] = useState('');
  const [periods] = useState(() => comparisonRanges());

  return (
    <Stack>
      <Title order={3}>Recepción</Title>
      <Text size="sm" c="dimmed">
        RSSI, SNR y paquetes por día de una instancia en dos períodos, para compararlos (por ejemplo, la antena omni contra la
        direccional). Las medias de cada período se ponderan por paquetes.
      </Text>
      <PluginSelect value={plugin} onChange={setPlugin} />
      <SimpleGrid cols={{ base: 1, md: 2 }}>
        <ReceptionPeriod plugin={plugin} label="Período A" initialRange={periods[0]} csvName="recepcion-periodo-a.csv" />
        <ReceptionPeriod plugin={plugin} label="Período B" initialRange={periods[1]} csvName="recepcion-periodo-b.csv" />
      </SimpleGrid>
    </Stack>
  );
}

export function ResultsTab() {
  return <ReceptionSection />;
}
