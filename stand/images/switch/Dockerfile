FROM alpine:3.20
RUN apk add --no-cache bash iproute2 iproute2-tc net-snmp net-snmp-tools lldpd iperf3 tcpdump
RUN touch /etc/dozor-switch
COPY common/dozor-shape common/dozor-announce /usr/local/bin/
COPY switch/linkwatch switch/dozor-errors switch/dozor-services switch/dozor-reboot /usr/local/bin/
COPY switch/entrypoint.sh /usr/local/bin/dozor-entrypoint
RUN chmod +x /usr/local/bin/*
ENTRYPOINT ["/usr/local/bin/dozor-entrypoint"]
