import os


bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
workers = 1
threads = 1
worker_class = "sync"
backlog = 32
timeout = 60
graceful_timeout = 25
preload_app = True

# The application entry point validates ingress using the original socket peer.
secure_scheme_headers = {}
forwarded_allow_ips = ""
forwarder_headers = ""
proxy_protocol = "off"
accesslog = None
