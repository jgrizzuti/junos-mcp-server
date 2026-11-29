#!/usr/bin/env python3
"""Builds grafana/dashboards/srx-cgnat.json (run: python3 build_dashboard.py)."""
import json
from pathlib import Path

PROM = {"type": "prometheus", "uid": "${ds_prom}"}
LOKI = {"type": "loki", "uid": "${ds_loki}"}
MIXED = {"type": "datasource", "uid": "-- Mixed --"}

N = 'node=~"$node"'
PBA_SEL = '{job="srx", host=~"$log_node", event="RT_SRC_NAT_PBA_ALLOC"}'
PBA_FIELDS = (
    ' | regexp `internal-ip="(?P<internal_ip>[^"]+)"`'
    ' | regexp `block-used="(?P<block_used>\\d+)"`'
    ' | regexp `block-max-per-host="(?P<block_max>\\d+)"`'
    ' | regexp `reflexive-ip="(?P<reflexive_ip>[^"]+)"`'
    ' | regexp `nat-pool-name="(?P<nat_pool>[^"]+)"`'
)
AT_MAX = ' | label_format at_max=`{{ if eq .block_used .block_max }}1{{ else }}0{{ end }}` | at_max="1"'

panels = []
pid = [0]
y = [0]


def nid():
    pid[0] += 1
    return pid[0]


def row(title):
    panels.append({"type": "row", "title": title, "id": nid(), "collapsed": False,
                   "gridPos": {"h": 1, "w": 24, "x": 0, "y": y[0]}, "panels": []})
    y[0] += 1


def t(expr, legend="", ds=PROM, ref="A", **kw):
    d = {"refId": ref, "expr": expr, "datasource": ds}
    if legend:
        d["legendFormat"] = legend
    d.update(kw)
    return d


def steps(*pairs):
    s = [{"color": "green", "value": None}]
    for color, value in pairs:
        s.append({"color": color, "value": value})
    return {"mode": "absolute", "steps": s}


def panel(kind, title, targets, x, w, h, desc="", unit=None, thresholds=None, ds=PROM,
          options=None, custom=None, overrides=None, minv=None, maxv=None, transformations=None):
    defaults = {}
    if unit:
        defaults["unit"] = unit
    if thresholds:
        defaults["thresholds"] = thresholds
        defaults["color"] = {"mode": "thresholds"}
    if minv is not None:
        defaults["min"] = minv
    if maxv is not None:
        defaults["max"] = maxv
    if custom:
        defaults["custom"] = custom
    p = {"type": kind, "title": title, "id": nid(), "datasource": ds, "description": desc,
         "gridPos": {"h": h, "w": w, "x": x, "y": y[0]}, "targets": targets,
         "fieldConfig": {"defaults": defaults, "overrides": overrides or []},
         "options": options or {}}
    if transformations:
        p["transformations"] = transformations
    panels.append(p)
    return p


def next_row(h):
    y[0] += h


STAT_OPTS = {"reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
             "colorMode": "background", "graphMode": "area", "textMode": "value_and_name"}
TS_STACK = {"stacking": {"mode": "normal"}, "fillOpacity": 30}

# ------------------------------------------------------------------ health
row("Health strip")
panel("stat", "Session table used", [t(f'100 * sum by (node) (cgnat_sessions_current{{{N}}}) / sum by (node) (cgnat_sessions_max{{{N}}})', "{{node}}")],
      0, 4, 4, "KPI 1. show security monitoring. Warn 70 %, crit 85 %.", "percent", steps(("orange", 70), ("red", 85)), options=STAT_OPTS)
panel("stat", "Worst PBA pool", [t(f'max by (node) (100 * cgnat_pba_blocks_used{{{N}}} / cgnat_pba_blocks_total{{{N}}})', "{{node}}")],
      4, 4, 4, "KPI 11-12. retrieve-source-nat-pool-information blocks used/total (pba-umib.py source). Alarm raise 80 / clear 60 on the SRX.", "percent", steps(("orange", 80), ("red", 90)), options=STAT_OPTS)
panel("stat", "Subscribers at max blocks", [t(f'sum by (node) (cgnat_pba_hosts_at_max_blocks{{{N}}})', "{{node}}")],
      8, 4, 4, "KPI 25. Hosts holding all max-blocks-per-host blocks (port-block listing; needs BLOCK_DETAIL=1).", "short", steps(("orange", 1), ("red", 10)), options=STAT_OPTS)
panel("stat", "NAT logs discarded (1h)", [t(f'sum by (node) (increase(cgnat_log_discarded{{module="NAT", {N}}}[1h]))', "{{node}}")],
      12, 4, 4, "KPI 32. show security log statistics. Any discard is a traceability gap.", "short", steps(("orange", 1), ("red", 100)), options=STAT_OPTS)
panel("stat", "SRG1 state", [t(f'cgnat_mnha_srg_state{{srg="1", {N}}} == 1', "{{node}} {{state}}")],
      16, 4, 4, "KPI 34. show chassis high-availability information.", options={**STAT_OPTS, "textMode": "name", "colorMode": "background"},
      thresholds=steps())
panel("stat", "Findings (critical / warning)", [t(f'sum by (severity) (cgnat_findings{{{N}}})', "{{severity}}")],
      20, 4, 4, "Checks from get_cgnat_status (srx-nat skill + SRX_CGN.docx).", "short", steps(("orange", 1)), options=STAT_OPTS,
      overrides=[{"matcher": {"id": "byName", "options": "critical"}, "properties": [{"id": "thresholds", "value": steps(("red", 1))}]}])
next_row(4)

# ------------------------------------------------------------- pools
row("Pools, blocks and public IPs")
panel("bargauge", "PBA pool utilization", [t(f'100 * cgnat_pba_blocks_used{{{N}}} / cgnat_pba_blocks_total{{{N}}}', "{{node}} {{pool}}")],
      0, 8, 8, "KPI 11-12, 19.", "percent", steps(("orange", 80), ("red", 90)), minv=0, maxv=100,
      options={"orientation": "horizontal", "displayMode": "gradient", "reduceOptions": {"calcs": ["lastNotNull"]}})
panel("timeseries", "PBA blocks in use", [t(f'cgnat_pba_blocks_used{{{N}}}', "{{node}} {{pool}}"),
                                        t(f'cgnat_pba_blocks_total{{{N}}}', "{{node}} {{pool}} total", ref="B")],
      8, 8, 8, "KPI 12. Same numbers as jnxUtil pba_blocks_<pool>_used / _total.", "short",
      overrides=[{"matcher": {"id": "byRegexp", "options": ".*total"}, "properties": [{"id": "custom.lineStyle", "value": {"fill": "dash", "dash": [10, 10]}}]}])
panel("table", "Pool settings", [t(f'cgnat_pba_block_size_ports{{{N}}}', ref="A", format="table", instant=True),
                                 t(f'cgnat_pba_max_blocks_per_host{{{N}}}', ref="B", format="table", instant=True),
                                 t(f'cgnat_pba_recycle_timeout_seconds{{{N}}}', ref="C", format="table", instant=True),
                                 t(f'cgnat_pba_external_ips_in_use{{{N}}}', ref="D", format="table", instant=True),
                                 t(f'cgnat_pba_hosts_per_external_ip_max{{{N}}}', ref="E", format="table", instant=True)],
      16, 8, 8, "Block size, max blocks, recycle timeout (SRX_CGN: recycle avoids blocks held forever), public IPs in use and most subscribers on one IP (KPI 35).",
      transformations=[{"id": "merge"}, {"id": "organize", "options": {"excludeByName": {"Time": True, "__name__": True, "instance": True, "job": True},
                       "renameByName": {"Value #A": "block size", "Value #B": "max blocks/host", "Value #C": "recycle s", "Value #D": "public IPs used", "Value #E": "max subs/IP"}}}])
next_row(8)
panel("timeseries", "NAT translation rate", [t(f'sum by (node, pool) (rate(cgnat_pool_translation_hits{{{N}}}[5m]))', "{{node}} {{pool}}")],
      0, 12, 7, "KPI 38. rate of pool translation hits (show security nat source pool all).", "ops")
panel("timeseries", "Public IPs in use and subscribers per IP", [t(f'cgnat_pba_external_ips_in_use{{{N}}}', "{{node}} {{pool}} IPs in use"),
                                                                 t(f'cgnat_pba_hosts{{{N}}} / clamp_min(cgnat_pba_external_ips_in_use{{{N}}}, 1)', "{{node}} {{pool}} avg subs/IP", ref="B"),
                                                                 t(f'cgnat_pba_hosts_per_external_ip_max{{{N}}}', "{{node}} {{pool}} max subs/IP", ref="C")],
      12, 12, 7, "KPI 35. Ceiling per IP = 64,512 ports / block size.", "short")
next_row(7)

# ------------------------------------------------------------- PBA behaviour
row("PBA behaviour (logs: pick the active node in log_node to avoid double counting)")
panel("timeseries", "Block allocations and releases", [t('sum by (host, event) (count_over_time({job="srx", host=~"$log_node", event=~"RT_SRC_NAT_PBA_(ALLOC|RELEASE)"}[$__interval]))', "{{host}} {{event}}", ds=LOKI)],
      0, 8, 8, "KPI 24. RT_SRC_NAT_PBA_ALLOC / RELEASE from the sd-syslog stream in Loki.", "short", ds=LOKI)
panel("timeseries", "Subscribers at max blocks (from logs, 15 m)", [t(f'count(sum by (internal_ip) (count_over_time({PBA_SEL}{PBA_FIELDS}{AT_MAX} [15m])))', "subscribers", ds=LOKI)],
      8, 8, 8, "KPI 25. Distinct internal-ip whose ALLOC had block-used = block-max-per-host.", "short", ds=LOKI)
panel("bargauge", "Subscribers by blocks held", [t(f'sum by (blocks) (cgnat_pba_hosts_by_block_count{{{N}}})', "{{blocks}} block(s)")],
      16, 8, 8, "KPI 26. Distribution like pba-stat 'blk/hosts'. Most hosts on 1 block = block size could shrink (SRX_CGN).", "short",
      options={"orientation": "horizontal", "displayMode": "basic", "reduceOptions": {"calcs": ["lastNotNull"]}})
next_row(8)
panel("timeseries", "Block states", [t(f'sum by (state) (cgnat_pba_blocks_by_state{{{N}}})', "{{state}}")],
      0, 8, 8, "KPI 27. Active / Query / Inactive. Query > 20 % = persistent NAT timeout longer than last-block-recycle-timeout.", "short", custom=TS_STACK)
panel("table", "Top subscribers by block allocations", [t(f'topk(20, sum by (internal_ip, reflexive_ip, nat_pool) (count_over_time({PBA_SEL}{PBA_FIELDS} [$__range])))', ds=LOKI, instant=True, queryType="instant")],
      8, 8, 8, "Who churns blocks (malware or heavy users, as the TechPost notes).", ds=LOKI,
      transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": {"Value #A": "allocations"}}}])
panel("table", "Public IPs by block allocations", [t(f'topk(20, sum by (reflexive_ip, nat_pool) (count_over_time({PBA_SEL}{PBA_FIELDS} [$__range])))', ds=LOKI, instant=True, queryType="instant")],
      16, 8, 8, "Uneven address pairing shows up here.", ds=LOKI,
      transformations=[{"id": "organize", "options": {"excludeByName": {"Time": True}, "renameByName": {"Value #A": "allocations"}}}])
next_row(8)

# ------------------------------------------------------------- capacity
row("Sessions and data plane")
panel("timeseries", "Sessions vs capacity", [t(f'sum by (node) (cgnat_sessions_current{{{N}}})', "{{node}} current"),
                                            t(f'sum by (node) (cgnat_sessions_max{{{N}}})', "{{node}} max", ref="B")],
      0, 8, 8, "KPI 1.", "short")
panel("timeseries", "SPU CPU and memory", [t(f'max by (node) (cgnat_spu_cpu_percent{{{N}}})', "{{node}} CPU"),
                                          t(f'max by (node) (cgnat_spu_memory_percent{{{N}}})', "{{node}} memory", ref="B")],
      8, 8, 8, "KPI 3.", "percent", steps(("orange", 70), ("red", 85)), minv=0, maxv=100, custom={"thresholdsStyle": {"mode": "line"}})
panel("timeseries", "Sessions by protocol", [t(f'sum by (protocol) (cgnat_session_count{{{N}}})', "{{protocol}}")],
      16, 8, 8, "KPI 5. session_count_<proto>, as in the SRX_CGN utility MIB.", "short", custom=TS_STACK)
next_row(8)
panel("timeseries", "Session setup rate (logged policies)", [t('sum by (host) (rate({job="srx", host=~"$log_node", event="RT_FLOW_SESSION_CREATE"}[1m]))', "{{host}}", ds=LOKI)],
      0, 8, 7, "KPI 2 proxy: RT_FLOW_SESSION_CREATE rate, only for policies with log session-init.", "ops", ds=LOKI)
panel("timeseries", "Valid vs invalidated sessions", [t(f'sum by (node, state) (cgnat_sessions_by_state{{{N}}})', "{{node}} {{state}}")],
      8, 8, 7, "KPI 37 proxy. Invalidated rising with exhaustion (test plan: 2,000 valid / 3,597 invalidated).", "short")
panel("timeseries", "Flow drops and fragments", [t(f'sum by (node) (rate(cgnat_flow_statistic{{counter="packets_dropped", {N}}}[5m]))', "{{node}} dropped"),
                                                t(f'sum by (node) (rate(cgnat_flow_statistic{{counter="fragment_packets", {N}}}[5m]))', "{{node}} fragments", ref="B")],
      16, 8, 7, "KPI 9. show security flow statistics.", "pps")
next_row(7)

# ------------------------------------------------------------- persistent NAT + logging
row("Persistent NAT and log delivery")
panel("gauge", "Persistent NAT bindings", [t(f'100 * cgnat_persistent_nat_binding_in_use{{{N}}} / cgnat_persistent_nat_binding_total{{{N}}}', "{{node}}")],
      0, 6, 7, "KPI 30. persistent-nat-table summary.", "percent", steps(("orange", 70), ("red", 85)), minv=0, maxv=100)
panel("timeseries", "Security logs generated by module", [t(f'sum by (node, module) (rate(cgnat_log_generated{{{N}}}[5m]))', "{{node}} {{module}}")],
      6, 9, 7, "KPI 32/36. Ratios between modules show how much PBA saves vs per-session logging (SRX_CGN).", "ops")
panel("timeseries", "NAT logs: generated on SRX vs received in Loki", [
    t(f'sum by (node) (rate(cgnat_log_generated{{module="NAT", {N}}}[5m]))', "{{node}} generated (SRX)", ds=PROM, ref="A"),
    t('sum by (host) (rate({job="srx", host=~"$log_node", app="RT_NAT"}[5m]))', "{{host}} received (Loki)", ds=LOKI, ref="B")],
      15, 9, 7, "KPI 33 collector ingest gap.", "ops", ds=MIXED)
next_row(7)

# ------------------------------------------------------------- MNHA
row("MNHA")
panel("state-timeline", "SRG state", [t(f'cgnat_mnha_srg_state{{{N}}} == 1', "{{node}} SRG{{srg}} {{state}}")],
      0, 16, 7, "KPI 34/39. Failover moments line up with PBA churn above.", options={"showValue": "never", "mergeValues": True})
panel("stat", "Peer / ICD / cold sync", [t(f'min by (node) (cgnat_mnha_peer_conn_state_ok{{{N}}})', "{{node}} peer"),
                                         t(f'min by (node) (cgnat_mnha_peer_icd_conn_state_ok{{{N}}})', "{{node}} ICD", ref="B"),
                                         t(f'min by (node) (cgnat_mnha_cold_sync_status_ok{{{N}}})', "{{node}} cold sync", ref="C")],
      16, 8, 7, "1 = UP / COMPLETE.", thresholds={"mode": "absolute", "steps": [{"color": "red", "value": None}, {"color": "green", "value": 1}]},
      options={**STAT_OPTS, "graphMode": "none"})
next_row(7)

# ------------------------------------------------------------- drill-down
row("Subscriber drill-down")
panel("logs", "NAT and session logs", [t('{job="srx", host=~"$log_node", app=~"RT_NAT|RT_FLOW"} |= "$search"', ds=LOKI)],
      0, 24, 10, "Type a subscriber IP, public IP or port in 'search' (lawful-intercept lookups: public IP + time -> internal-ip).", ds=LOKI,
      options={"showTime": True, "wrapLogMessage": True, "sortOrder": "Descending"})
next_row(10)

dashboard = {
    "title": "SRX CGNAT",
    "uid": "srx-cgnat",
    "tags": ["srx", "cgnat", "nat", "pba"],
    "timezone": "browser",
    "schemaVersion": 39,
    "version": 1,
    "refresh": "1m",
    "time": {"from": "now-6h", "to": "now"},
    "annotations": {"list": [{
        "name": "PBA subscriber alarm",
        "datasource": LOKI, "enable": True, "iconColor": "orange",
        "expr": '{job="srx", host=~"$log_node", event=~"RT_SRC_NAT_.*(ALARM|THRESHOLD).*"}',
        "titleFormat": "{{event}}", "textFormat": "{{host}}"}]},
    "templating": {"list": [
        {"name": "ds_prom", "label": "Prometheus", "type": "datasource", "query": "prometheus"},
        {"name": "ds_loki", "label": "Loki", "type": "datasource", "query": "loki"},
        {"name": "node", "label": "node", "type": "query", "datasource": PROM, "multi": True, "includeAll": True,
         "query": {"query": "label_values(cgnat_up, node)", "refId": "A"}, "refresh": 2, "current": {"text": "All", "value": "$__all"}},
        {"name": "log_node", "label": "log_node", "type": "query", "datasource": LOKI, "multi": True, "includeAll": True,
         "query": {"label": "host", "stream": '{job="srx"}', "type": 1, "refId": "B"}, "refresh": 2,
         "current": {"text": "SRX03", "value": ["SRX03"]}},
        {"name": "search", "label": "search", "type": "textbox", "query": ""},
    ]},
    "panels": panels,
}

out = Path(__file__).resolve().parents[1] / "dashboards" / "srx-cgnat.json"
out.write_text(json.dumps(dashboard, indent=2) + "\n")
print(f"wrote {out} with {len(panels)} panels")
