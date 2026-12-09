# The seats' one way out, for an exam whose seats.yml names hosts under
# `egress:`: a forward proxy that passes those hosts and refuses everything
# else. It sits on the seats' internal network as `egress` and on the exam's
# outbound network; the seats have no other route. Squid, run as its own
# unprivileged user from the start, so every capability can be dropped.
FROM alpine:3
RUN apk add --no-cache squid
COPY squid.conf /etc/squid/squid.conf
USER squid
EXPOSE 3128
CMD ["squid", "-N", "-f", "/etc/squid/squid.conf"]
