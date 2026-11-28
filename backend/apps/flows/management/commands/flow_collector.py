"""UDP collector for NetFlow v5/v9, IPFIX and sFlow v5.

    python manage.py flow_collector --netflow-port 2055 --ipfix-port 4739 --sflow-port 6343

Datagrams are accepted only from devices with `flow_enabled` whose management_ip equals the UDP source
address (or, for sFlow, the agent address); everything else is dropped and counted. If two organisations
register the same exporter IP, the exporter is ambiguous and dropped (logged), never misattributed.
"""
import asyncio
import ipaddress
import logging
import struct
import time

from asgiref.sync import sync_to_async
from django.core.management.base import BaseCommand
from django.db import close_old_connections

from apps.devices.models import Device
from apps.flows import parsers
from apps.flows.aggregate import Aggregator

log = logging.getLogger("flows")


class Collector(asyncio.DatagramProtocol):
    def __init__(self, state):
        self.state = state

    def datagram_received(self, data, addr):
        self.state.handle(data, addr[0])


class State:
    def __init__(self):
        self.exporters = {}
        self.cache = parsers.TemplateCache()
        self.agg = Aggregator()
        self.stats = {"datagrams": 0, "records": 0, "unknown_exporter": 0, "errors": 0}

    def refresh_exporters(self):
        close_old_connections()
        seen, ambiguous = {}, set()
        for org_id, dev_id, ip, rate in Device.objects.filter(flow_enabled=True, organization__is_active=True).values_list(
            "organization_id", "pk", "management_ip", "flow_sampling_rate"
        ):
            if ip in seen:
                ambiguous.add(ip)
            seen[ip] = (org_id, dev_id, rate)
        for ip in ambiguous:
            log.warning("exporter %s is registered by more than one organisation; its flows are dropped", ip)
            seen.pop(ip, None)
        self.exporters = seen

    def handle(self, data, source_ip):
        self.stats["datagrams"] += 1
        exporter_ip = source_ip
        if len(data) >= 12 and struct.unpack_from("!I", data, 0)[0] == 5 and struct.unpack_from("!I", data, 4)[0] == 1:
            exporter_ip = str(ipaddress.IPv4Address(data[8:12]))  # sFlow agent address
            if exporter_ip not in self.exporters:
                exporter_ip = source_ip
        entry = self.exporters.get(exporter_ip)
        if entry is None:
            self.stats["unknown_exporter"] += 1
            return
        org_id, dev_id, rate = entry
        try:
            records = parsers.parse(data, exporter_ip, self.cache, rate)
        except (parsers.ParseError, struct.error, ValueError):
            self.stats["errors"] += 1
            return
        self.stats["records"] += len(records)
        self.agg.add(org_id, dev_id, records)

    def flush(self):
        close_old_connections()
        return self.agg.flush()


class Command(BaseCommand):
    help = "Run the NetFlow/IPFIX/sFlow collector"

    def add_arguments(self, parser):
        parser.add_argument("--bind", default="0.0.0.0")
        parser.add_argument("--netflow-port", type=int, default=2055)
        parser.add_argument("--ipfix-port", type=int, default=4739)
        parser.add_argument("--sflow-port", type=int, default=6343)

    def handle(self, *args, bind, netflow_port, ipfix_port, sflow_port, **opts):
        asyncio.run(self.main(bind, [netflow_port, ipfix_port, sflow_port]))

    async def main(self, bind, ports):
        state = State()
        await sync_to_async(state.refresh_exporters)()
        loop = asyncio.get_running_loop()
        for port in ports:
            await loop.create_datagram_endpoint(lambda: Collector(state), local_addr=(bind, port))
        log.info("flow collector listening on %s ports %s (%d exporters)", bind, ports, len(state.exporters))
        last_refresh = time.monotonic()
        while True:
            await asyncio.sleep(15)
            written = await sync_to_async(state.flush)()
            if time.monotonic() - last_refresh > 60:
                await sync_to_async(state.refresh_exporters)()
                last_refresh = time.monotonic()
                log.info("flows: %s, %d minute-buckets written", state.stats, written)
