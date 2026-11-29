#!/usr/bin/env python3
"""Prometheus exporter for SRX CGNAT status.

Polls each SRX in a junos-mcp-server style devices.json over NETCONF (PyEZ)
and reuses the exact parsing of the get_cgnat_status MCP tool
(junos-mcp-server utils/cgnat.py), so the dashboard and the AI tool report
the same numbers. Read-only: it sends only the tool's fixed show commands and
the retrieve-source-nat-pool-information RPC.

Environment:
  JMCP_REPO           path to a junos-mcp-server checkout (default /opt/junos-mcp-server)
  DEVICES_FILE        devices.json path (default /config/devices.json)
  CGNAT_DEVICES       comma list of device names to poll (default: all)
  POLL_INTERVAL       seconds between polls (default 60)
  BLOCK_DETAIL        1 = list every port block (hosts at max, block states).
                      Fine on a lab; turn off on a large production CGN.
  LISTEN_PORT         HTTP port for /metrics (default 9469)
"""

import json
import logging
import os
import sys
import threading
import time

JMCP_REPO = os.environ.get("JMCP_REPO", "/opt/junos-mcp-server")
sys.path.insert(0, JMCP_REPO)

from jnpr.junos import Device  # noqa: E402
from prometheus_client import start_http_server  # noqa: E402
from prometheus_client.core import GaugeMetricFamily, REGISTRY  # noqa: E402

from utils import cgnat  # noqa: E402  (junos-mcp-server/utils/cgnat.py)

log = logging.getLogger("cgnat-exporter")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

DEVICES_FILE = os.environ.get("DEVICES_FILE", "/config/devices.json")
POLL_INTERVAL = int(os.environ.get("POLL_INTERVAL", "60"))
BLOCK_DETAIL = os.environ.get("BLOCK_DETAIL", "1") == "1"
LISTEN_PORT = int(os.environ.get("LISTEN_PORT", "9469"))

SRG_STATES = ("ACTIVE", "BACKUP", "ONLINE", "INELIGIBLE", "HOLD", "OFFLINE")


def connection_params(cfg: dict) -> dict:
    """Same password / ssh_key handling as junos-mcp-server."""
    params = {
        "host": cfg["ip"],
        "port": cfg.get("port", 22),
        "user": cfg["username"],
        "gather_facts": False,
        "timeout": 120,
    }
    auth = cfg.get("auth", {})
    if auth.get("type") == "ssh_key":
        params["ssh_private_key_file"] = auth["private_key_path"]
    else:
        params["password"] = auth.get("password")
    if cfg.get("ssh_config"):
        params["ssh_config"] = cfg["ssh_config"]
    return params


def poll_device(name: str, cfg: dict) -> dict:
    with Device(**connection_params(cfg)) as dev:

        def run(command):
            try:
                return dev.cli(command, warning=False)
            except Exception as e:
                return f"Error: {e}"

        def pool_blocks(pool_name):
            reply = dev.rpc.retrieve_source_nat_pool_information(
                normalize=True, pool_name=pool_name
            )
            used = reply.findtext(".//source-pool-blk-used")
            total = reply.findtext(".//source-pool-blk-total")
            return None if used is None or total is None else (int(used), int(total))

        return cgnat.collect_cgnat_status(
            run,
            sections=list(cgnat.DEFAULT_SECTIONS),
            block_detail=BLOCK_DETAIL,
            max_rows=0,
            pool_blocks=pool_blocks,
        )


class CgnatCollector:
    def __init__(self):
        self.lock = threading.Lock()
        self.cache = {}  # node -> (status | None, duration, timestamp)

    def update(self, node, status, duration):
        with self.lock:
            self.cache[node] = (status, duration, time.time())

    def collect(self):
        with self.lock:
            cache = dict(self.cache)
        g = {}

        def gauge(name, doc, labels):
            if name not in g:
                g[name] = GaugeMetricFamily(name, doc, labels=["node"] + labels)
            return g[name]

        for node, (status, duration, ts) in cache.items():
            gauge("cgnat_up", "1 if the last poll succeeded", []).add_metric(
                [node], 0 if status is None else 1
            )
            gauge("cgnat_poll_duration_seconds", "Last poll duration", []).add_metric(
                [node], duration
            )
            gauge("cgnat_poll_timestamp_seconds", "Last poll time", []).add_metric(
                [node], ts
            )
            if status is None:
                continue
            self._emit(node, status, gauge)
        yield from g.values()

    @staticmethod
    def _emit(node, status, gauge):
        sec = status["sections"]
        kpis = status["kpis"]

        # ---- PBA pools (port-block + RPC block counts)
        rpc = sec.get("pool_blocks_rpc", {})
        for pool in sec.get("port_blocks", {}).get("pools", []):
            name = pool["pool"]
            used = rpc.get(name, {}).get("used_blocks", pool.get("used_blocks"))
            total = rpc.get(name, {}).get("total_blocks", pool.get("total_blocks"))
            if used is not None and total:
                gauge("cgnat_pba_blocks_used", "PBA blocks in use", ["pool"]).add_metric([node, name], used)
                gauge("cgnat_pba_blocks_total", "PBA blocks in pool", ["pool"]).add_metric([node, name], total)
            if BLOCK_DETAIL and not pool.get("blocks") and not pool.get("listed_blocks"):
                # full listing requested and empty: the pool holds no blocks
                pool.update(hosts=0, hosts_at_max_blocks=0, external_ips_in_use=0, hosts_per_external_ip_max=0)
            for key, metric, doc in (
                ("block_size", "cgnat_pba_block_size_ports", "Ports per block"),
                ("max_blocks_per_host", "cgnat_pba_max_blocks_per_host", "Max blocks per host"),
                ("last_block_recycle_timeout", "cgnat_pba_recycle_timeout_seconds", "Last block recycle timeout"),
                ("hosts", "cgnat_pba_hosts", "Subscribers holding at least one block"),
                ("hosts_at_max_blocks", "cgnat_pba_hosts_at_max_blocks", "Subscribers holding all their blocks"),
                ("external_ips_in_use", "cgnat_pba_external_ips_in_use", "Public IPs with a block allocated"),
                ("hosts_per_external_ip_max", "cgnat_pba_hosts_per_external_ip_max", "Most subscribers on one public IP"),
            ):
                if isinstance(pool.get(key), (int, float)):
                    gauge(metric, doc, ["pool"]).add_metric([node, name], pool[key])
            for state, count in pool.get("block_states", {}).items():
                gauge("cgnat_pba_blocks_by_state", "Listed blocks per state", ["pool", "state"]).add_metric(
                    [node, name, state], count
                )
            for nblocks, hosts in pool.get("blocks_per_host_distribution", {}).items():
                gauge("cgnat_pba_hosts_by_block_count", "Subscribers per number of blocks held", ["pool", "blocks"]).add_metric(
                    [node, name, nblocks], hosts
                )

        # ---- source pools (pool all)
        for pool in sec.get("pools", {}).get("pools", []):
            name = pool.get("pool")
            if not name:
                continue
            if isinstance(pool.get("translation_hits"), int):
                gauge("cgnat_pool_translation_hits", "Pool translation hits (counter)", ["pool"]).add_metric(
                    [node, name], pool["translation_hits"]
                )
            if isinstance(pool.get("total_addresses"), int):
                gauge("cgnat_pool_addresses", "Addresses in pool", ["pool"]).add_metric([node, name], pool["total_addresses"])
            if isinstance(pool.get("total_used_single_ports"), int):
                gauge("cgnat_pool_used_ports", "Ports used (non-PBA pools)", ["pool", "kind"]).add_metric(
                    [node, name, "single"], pool["total_used_single_ports"]
                )

        # ---- sessions and SPU
        for row in sec.get("sessions", {}).get("monitoring", []):
            labels = [node, str(row["fpc"]), str(row["pic"])]
            gauge("cgnat_spu_cpu_percent", "SPU CPU", ["fpc", "pic"]).add_metric(labels, row["cpu"])
            gauge("cgnat_spu_memory_percent", "SPU memory", ["fpc", "pic"]).add_metric(labels, row["memory"])
            gauge("cgnat_sessions_current", "Flow sessions", ["fpc", "pic"]).add_metric(labels, row["sessions_current"])
            gauge("cgnat_sessions_max", "Flow session capacity", ["fpc", "pic"]).add_metric(labels, row["sessions_max"])
        for proto in cgnat.SESSION_PROTOCOLS:
            if f"session_count_{proto}" in kpis:
                gauge("cgnat_session_count", "Sessions by IP protocol", ["protocol"]).add_metric(
                    [node, proto], kpis[f"session_count_{proto}"]
                )
        for key in ("valid_sessions", "invalidated_sessions"):
            if key in kpis:
                gauge("cgnat_sessions_by_state", "Sessions by state", ["state"]).add_metric(
                    [node, key.split("_")[0]], kpis[key]
                )

        # ---- persistent NAT
        pnat = sec.get("persistent_nat", {})
        for key in ("binding_in_use", "binding_total", "enode_in_use", "enode_total"):
            if isinstance(pnat.get(key), int):
                gauge(f"cgnat_persistent_nat_{key}", f"Persistent NAT {key.replace('_', ' ')}", []).add_metric(
                    [node], pnat[key]
                )

        # ---- flow statistics (counters)
        for key, value in sec.get("flow_statistics", {}).items():
            if isinstance(value, int):
                gauge("cgnat_flow_statistic", "show security flow statistics counters", ["counter"]).add_metric(
                    [node, key], value
                )

        # ---- security log statistics (counters)
        for module, stats in sec.get("log_statistics", {}).get("modules", {}).items():
            gauge("cgnat_log_generated", "Security logs generated (counter)", ["module"]).add_metric(
                [node, module], stats["generated"]
            )
            gauge("cgnat_log_discarded", "Security logs discarded (counter)", ["module"]).add_metric(
                [node, module], stats["discarded"]
            )

        # ---- MNHA
        ha = sec.get("ha")
        if ha:
            for key, good in (("peer_conn_state", "UP"), ("peer_icd_conn_state", "UP"), ("cold_sync_status", "COMPLETE")):
                if key in ha:
                    gauge(f"cgnat_mnha_{key}_ok", f"1 if {key} is {good}", []).add_metric([node], 1 if ha[key] == good else 0)
            for srg in ha.get("srgs", []):
                state = srg.get("state", "UNKNOWN")
                for s in set(SRG_STATES) | {state}:
                    gauge("cgnat_mnha_srg_state", "1 for the current SRG state", ["srg", "state"]).add_metric(
                        [node, str(srg["id"]), s], 1 if s == state else 0
                    )

        # ---- findings from the srx-nat checks
        counts = {}
        for f in status.get("findings", []):
            counts[(f["severity"], f["check"])] = counts.get((f["severity"], f["check"]), 0) + 1
        for (severity, check), n in counts.items():
            gauge("cgnat_findings", "get_cgnat_status findings", ["severity", "check"]).add_metric([node, severity, check], n)
        for section, failed in status.get("errors", {}).items():
            gauge("cgnat_section_errors", "Commands that failed per section", ["section"]).add_metric([node, section], len(failed))


def poll_loop(collector, devices):
    while True:
        for name, cfg in devices.items():
            start = time.time()
            try:
                status = poll_device(name, cfg)
            except Exception as e:
                log.warning("poll %s failed: %s", name, e)
                status = None
            collector.update(name, status, round(time.time() - start, 3))
        time.sleep(POLL_INTERVAL)


def main():
    with open(DEVICES_FILE, encoding="utf-8") as fh:
        devices = json.load(fh)
    wanted = [d.strip() for d in os.environ.get("CGNAT_DEVICES", "").split(",") if d.strip()]
    if wanted:
        devices = {k: v for k, v in devices.items() if k in wanted}
    log.info("polling %s every %ss (block_detail=%s)", ", ".join(devices), POLL_INTERVAL, BLOCK_DETAIL)
    collector = CgnatCollector()
    REGISTRY.register(collector)
    start_http_server(LISTEN_PORT)
    poll_loop(collector, devices)


if __name__ == "__main__":
    main()
