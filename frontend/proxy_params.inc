proxy_http_version 1.1;
proxy_set_header Host $host;
proxy_set_header X-Real-IP $remote_addr;
# Overwrite (do not append to) X-Forwarded-For: the backend keys its rate limits on
# this value, and an appended, client-supplied entry would let callers pick their own IP.
# When running behind a load balancer, enable the real_ip settings in nginx.conf so that
# $remote_addr is the real client address.
proxy_set_header X-Forwarded-For $remote_addr;
proxy_set_header X-Forwarded-Proto $fwd_proto;
proxy_set_header Connection "";
proxy_connect_timeout 10s;
