FROM python:3.11-slim
RUN pip install --no-cache-dir "junos-eznc>=2.7" "prometheus_client>=0.20"
COPY cgnat_exporter.py /app/cgnat_exporter.py
# junos-mcp-server checkout (for utils/cgnat.py) is mounted at /opt/junos-mcp-server
ENV JMCP_REPO=/opt/junos-mcp-server PYTHONUNBUFFERED=1
EXPOSE 9469
CMD ["python", "/app/cgnat_exporter.py"]
