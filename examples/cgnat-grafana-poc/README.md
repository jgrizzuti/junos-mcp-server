# SRX CGNAT telemetry PoC for Grafana (vSRX lab SRX03/SRX07)

Status 2026-11-29: built and checked against a local Prometheus and Loki
loaded with test data. All 42 dashboard queries return data and the 7 alert
rules load. **Not yet run against SRX03/SRX07 or imported into the Grafana on
Ubuntu01.**

```
SRX03 / SRX07 ──NETCONF (read-only show + 1 RPC)──> cgnat-exporter :9469 ──> Prometheus :9090 ──┐
      │                                                                                          ├─> Grafana "SRX CGNAT"
      └──sd-syslog UDP 514 (stream CGNAT-LOKI, already live)──> Ubuntu01 Alloy ──> Loki :3100 ─┘
```

The exporter imports `utils/cgnat.py` from junos-mcp-server (PR #2,
`get_cgnat_status`). The dashboard, the alerts and the AI tool therefore parse
the same commands the same way. It reads the PBA block counts with the
`retrieve-source-nat-pool-information` RPC (`source-pool-blk-used` / `-total`),
which is the source JNPRAutomate/srx-pba-utility-mib `pba-umib.py` uses.

## Files

| Path | What |
|---|---|
| `docker-compose.yml` | exporter + Prometheus (+ optional Grafana with `--profile grafana`) |
| `exporter/` | `cgnat_exporter.py`, Dockerfile |
| `prometheus/prometheus.yml`, `cgnat-alerts.yml` | scrape config and 7 alert rules |
| `grafana/dashboards/srx-cgnat.json` | the dashboard (36 panels, 7 rows) |
| `grafana/tools/build_dashboard.py` | generates the JSON; edit this, not the JSON |
| `grafana/provisioning/` | datasource + dashboard provisioning (optional Grafana) |

## Run it

1. Check out junos-mcp-server on the branch from PR #2, or on main after it merges.
2. On a host that reaches SRX03/SRX07 over SSH/NETCONF (where JMCP runs):
   ```
   JMCP_REPO=~/junos-mcp-server DEVICES_FILE=~/devices.json docker compose up -d
   curl -s localhost:9469/metrics | grep cgnat_up
   ```
   Device names come from devices.json (default `CGNAT_DEVICES=SRX03,SRX07`).
   Mount SSH keys at their `private_key_path`. A read-only login class is enough.
3. In the Grafana on Ubuntu01, add a Prometheus datasource pointing at that
   host's :9090. Then import `grafana/dashboards/srx-cgnat.json` and pick the
   Prometheus and Loki datasources in the dashboard's top variables.
4. Generate traffic from KALI .101 (PBA) and .130 (deterministic) and watch the
   PBA rows fill.

`BLOCK_DETAIL=1` (the default) lists every port block on each poll, which drives
"hosts at max blocks", block states and the per-IP stats. That's fine on the lab.
Set it to 0 on a production CGN with hundreds of thousands of blocks, and rely on
the Loki panels for those KPIs instead.

## 1. Source map for vSRX 24.4R2

| Source | Status on the lab | Used for |
|---|---|---|
| CLI/RPC over NETCONF (exporter, `get_cgnat_status`) | Commands taken from the srx-nat skill and SRX_CGN.docx. Parsers tested on real SRX4700 24.4R2 output. **First live run pending** | pools, blocks, sessions, CPU/mem, persistent NAT, flow and log stats, MNHA |
| `retrieve-source-nat-pool-information` RPC | Field names from pba-umib.py (in production use) | PBA used/total per pool |
| sd-syslog to Loki (`job="srx"`, labels host/app/event) | **Verified 2026-11-29** (RT_SRC_NAT_PBA_ALLOC/RELEASE, RT_FLOW) | churn, subscribers at max, per-subscriber/IP tables, drill-down, ingest gap |
| SNMP JUNIPER-JS-NAT-MIB (`jnxJsNatPbaStatsTable` from 23.4) | Should exist on 24.4R2. SNMP not checked on SRX03/07 | optional second path (alloc errors, out-of-port counters) |
| Utility MIB (`pba-umib.py` event script) | Not needed on 24.4R2 | only for pre-23.4 boxes or for jnxUtil parity |
| gNMI / JTI | No NAT sensor confirmed for vSRX. **Not used** | interfaces/CPU later, if needed |
| np-cache / services offload | vSRX has no np-cache (SRX4600/5K hardware feature) | KPI 8 N/A on the lab; offload share reads 0 |

Verification on SRX03 (read-only, via JMCP `execute_junos_command`). The
`get_cgnat_status` tool with `include_raw: true` covers the first five in one call:

```
show security nat source port-block
show security nat source pool all
show security monitoring
show security log statistics
show chassis high-availability information
show security nat source pool CGN-PBA-POOL | display xml        # confirm source-pool-blk-used/-total
show snmp mib walk jnxJsNatPbaStatsTable                        # only if SNMP is configured
show agent sensors                                              # only if telemetry is configured
```

## 2. KPI to panel map

KPI numbers refer to the "SRX CGNAT KPI Catalog for Grafana" doc.

| Row | Panel | KPI | Source | Query (core) |
|---|---|---|---|---|
| Health | Session table used | 1 | exporter | `cgnat_sessions_current / cgnat_sessions_max` |
| Health | Worst PBA pool | 11-12 | exporter (RPC) | `cgnat_pba_blocks_used / cgnat_pba_blocks_total` |
| Health | Subscribers at max blocks | 25 | exporter | `cgnat_pba_hosts_at_max_blocks` |
| Health | NAT logs discarded (1h) | 32 | exporter | `increase(cgnat_log_discarded{module="NAT"}[1h])` |
| Health | SRG1 state | 34 | exporter | `cgnat_mnha_srg_state{srg="1"} == 1` |
| Health | Findings | - | exporter | `cgnat_findings` (srx-nat / SRX_CGN checks) |
| Pools | PBA pool utilization, blocks in use | 11, 12, 19 | exporter | as above per pool |
| Pools | Pool settings | 35 | exporter | block size, max blocks, recycle, public IPs, max subs/IP |
| Pools | NAT translation rate | 38 | exporter | `rate(cgnat_pool_translation_hits[5m])` |
| Pools | Public IPs and subscribers per IP | 35 | exporter | `cgnat_pba_hosts / cgnat_pba_external_ips_in_use` |
| PBA | Block allocations and releases | 24 | Loki | `count_over_time({event=~"RT_SRC_NAT_PBA_(ALLOC\|RELEASE)"})` |
| PBA | Subscribers at max blocks (logs) | 25 | Loki | ALLOC where block-used = block-max-per-host |
| PBA | Subscribers by blocks held | 26 | exporter | `cgnat_pba_hosts_by_block_count` (pba-stat style) |
| PBA | Block states | 27 | exporter | `cgnat_pba_blocks_by_state` |
| PBA | Top subscribers / public IPs by allocations | 25, 35 | Loki | `topk(20, ... by (internal_ip ...))` |
| Sessions | Sessions vs capacity, CPU/mem, by protocol | 1, 3, 5 | exporter | `cgnat_sessions_*`, `cgnat_spu_*`, `cgnat_session_count` |
| Sessions | Session setup rate | 2 (proxy) | Loki | `rate({event="RT_FLOW_SESSION_CREATE"}[1m])` |
| Sessions | Valid vs invalidated | 37 (proxy) | exporter | `cgnat_sessions_by_state` |
| Sessions | Flow drops and fragments | 9 | exporter | `rate(cgnat_flow_statistic{counter=...})` |
| Logging | Persistent NAT bindings | 30 | exporter | `binding_in_use / binding_total` |
| Logging | Logs generated by module | 32, 36 | exporter | `rate(cgnat_log_generated)` |
| Logging | NAT logs generated vs received | 33 | exporter + Loki | mixed panel |
| MNHA | SRG state timeline, peer/ICD/cold sync | 34, 39 | exporter | `cgnat_mnha_*` |
| Drill-down | NAT and session logs | - | Loki | `{app=~"RT_NAT\|RT_FLOW"} \|= "$search"` |

Not on the dashboard yet: KPI 4 (PFE load, command unconfirmed), 8 (np-cache,
N/A on vSRX), 10 (interface bps, needs SNMP or gNMI), 20-23 (PBA error
counters, need SNMP `jnxJsNatPba*`), and 31 (deterministic per host, which is
on demand through `get_cgnat_status` with host_ip).

## Notes

- SRX07 (backup) also logs the synced PBA blocks. The Loki panels use `log_node`
  (default SRX03) so they don't double count. Switch it to SRX07 after a failover.
- Lab block size is 32 ports × 4 blocks. Expect "subscribers at max blocks" to
  trigger quickly under iperf, which is a good test of the alert.
