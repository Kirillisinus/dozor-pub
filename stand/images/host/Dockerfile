FROM alpine:3.20
RUN apk add --no-cache bash iproute2 iproute2-tc iperf3
COPY common/dozor-shape common/dozor-announce /usr/local/bin/
COPY host/entrypoint.sh /usr/local/bin/dozor-entrypoint
COPY host/dozor-bg /usr/local/bin/
RUN chmod +x /usr/local/bin/*
ENTRYPOINT ["/usr/local/bin/dozor-entrypoint"]
