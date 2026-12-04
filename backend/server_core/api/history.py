"""History endpoints: orders, plugin data and results."""
from datetime import timedelta

from drf_spectacular.utils import OpenApiResponse, extend_schema, extend_schema_view
from rest_framework.exceptions import NotFound
from rest_framework.generics import ListAPIView
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response
from rest_framework.views import APIView

from ..models import DispatchOrder, PluginData, PluginInstance
from ..pagination import TimeCursorPagination
from ..renderers import CSVRenderer
from ..results import reception_by_day
from ..serializers import (
    OrderRowSerializer,
    OrdersQuerySerializer,
    PluginDataQuerySerializer,
    PluginDataRowSerializer,
    RangeQuerySerializer,
    ReceptionQuerySerializer,
    ReceptionSerializer,
)


def _query(serializer_class, request):
    query = serializer_class(data=request.query_params)
    query.is_valid(raise_exception=True)
    return query.validated_data


# CSVRenderer builds the whole file (~3600 rows/s); a week at 1 Hz fits nginx's 600 s.
# shortcut: capped instead of streamed, use values() + StreamingHttpResponse if longer exports are needed.
CSV_MAX_RANGE = timedelta(days=7)


class HistoryListView(ListAPIView):
    """History table: cursor pages newest first, or the whole range as CSV."""
    pagination_class = TimeCursorPagination
    renderer_classes = [JSONRenderer, CSVRenderer]
    query_serializer = RangeQuerySerializer
    lookups = {}               # query parameter -> ORM lookup
    time_field = 'created_at'  # what from, to and the cursor go by
    csv_name = 'rows'

    def base_queryset(self):
        return self.serializer_class.Meta.model.objects.all()

    def get_queryset(self):
        if getattr(self, 'swagger_fake_view', False):
            # Schema generation has no request.
            return self.serializer_class.Meta.model.objects.none()

        params = _query(self.query_serializer, self.request)
        filters = {lookup: params[name] for name, lookup in self.lookups.items() if name in params}
        if 'from' in params:
            filters[f'{self.time_field}__gte'] = params['from']
        if 'to' in params:
            filters[f'{self.time_field}__lt'] = params['to']
        return self.base_queryset().filter(**filters)

    def list(self, request, *args, **kwargs):
        if request.accepted_renderer.format != 'csv':
            return super().list(request, *args, **kwargs)

        params = _query(self.query_serializer, request)
        if 'from' not in params or 'to' not in params or params['to'] - params['from'] > CSV_MAX_RANGE:
            # JSON so the front can show the detail.
            request.accepted_renderer, request.accepted_media_type = JSONRenderer(), 'application/json'
            return Response({'detail': 'Exporting needs from and to, at most 7 days apart.'}, status=400)

        rows = self.get_queryset().order_by(self.time_field, 'pk').iterator(chunk_size=2000)
        # Generator so rows aren't all instantiated at once.
        response = Response({'results': (self.get_serializer(row).data for row in rows)})
        response['Content-Disposition'] = f'attachment; filename="{self.csv_name}.csv"'
        return response


@extend_schema_view(get=extend_schema(
    summary='Orders the plugins sent to their boards',
    description='Paginated by a cursor, newest first. `?format=csv` returns every row of the range, oldest first.',
    parameters=[OrdersQuerySerializer],
))
class OrdersView(HistoryListView):
    serializer_class = OrderRowSerializer
    query_serializer = OrdersQuerySerializer
    lookups = {'board': 'rotor__device_id', 'kind': 'kind', 'reason': 'reason'}
    csv_name = 'dispatch-orders'

    def base_queryset(self):
        return DispatchOrder.objects.select_related('rotor', 'plugin')


@extend_schema_view(get=extend_schema(
    summary='Data the plugins sent',
    description=(
        'rssi, snr, crc_error and satellite come out of the payload when it has them, '
        'and are null otherwise. Paginated by a cursor, newest first. `?format=csv` returns '
        'every row of the range, oldest first.'
    ),
    parameters=[PluginDataQuerySerializer],
))
class PluginDataHistoryView(HistoryListView):
    serializer_class = PluginDataRowSerializer
    query_serializer = PluginDataQuerySerializer
    lookups = {'plugin': 'plugin__plugin_uuid', 'type': 'message_type'}
    csv_name = 'plugin-data'

    def base_queryset(self):
        return PluginData.objects.select_related('plugin')


def _results_response(request, key, rows, serializer_class, csv_name):
    """{key: rows} as JSON, or a CSV download."""
    data = serializer_class({key: rows}).data
    if request.accepted_renderer.format != 'csv':
        return Response(data)
    # CSVRenderer writes one line per "results" item.
    response = Response({'results': data[key]})
    response['Content-Disposition'] = f'attachment; filename="{csv_name}.csv"'
    return response


class ReceptionView(APIView):
    renderer_classes = [JSONRenderer, CSVRenderer]

    @extend_schema(
        summary='Reception per day of a plugin instance',
        description=(
            'Packets, CRC errors and mean RSSI and SNR of its rx data, one entry per UTC day of the range. '
            '`?format=csv` returns one line per day.'
        ),
        parameters=[ReceptionQuerySerializer],
        responses={200: ReceptionSerializer, 400: OpenApiResponse(description='Missing plugin or range.'),
                   404: OpenApiResponse(description='Unknown plugin instance.')},
    )
    def get(self, request):
        params = _query(ReceptionQuerySerializer, request)
        plugin = PluginInstance.objects.filter(plugin_uuid=params['plugin']).first()
        if plugin is None:
            raise NotFound('No plugin instance with that uuid.')
        days = reception_by_day(plugin, params['from'], params['to'])
        return _results_response(request, 'days', days, ReceptionSerializer, 'reception')
