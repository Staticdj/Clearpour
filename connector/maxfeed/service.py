"""
The MAX feed service loop: connect to the PC-MID over STOMP/TLS, decode EGM meter
readings, aggregate per trading day, and push each venue-day to the Clearpour
cloud. One instance serves one venue (one PC-MID per venue LAN).

Run it:   python -m maxfeed.service          (uses config.json's maxApi block)
          python -m maxfeed.service --replay captured.ndjson   (offline, from a
              captured stream of base64 STOMP bodies - see capture())

It is defensive by design: a decode failure on one message is logged and skipped,
and the STOMP connection reconnects with backoff. Cloud pushes reuse the existing
gaming ingest endpoint and the GAMING_INGEST_TOKEN already in config.json.
"""
import base64
import json
import os
import sys
import time
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from maxfeed.registry import SchemaRegistry
from maxfeed.meters import MeterTracker
from maxfeed.stompc import StompTLSClient, StompError

RECONNECT_BACKOFF = [5, 10, 20, 30, 60]


def load_cfg():
    import paths
    for p in (paths.app_path("config.json"), paths.res_path("config.example.json")):
        if os.path.exists(p):
            with open(p, encoding="utf-8-sig") as f:
                return json.load(f), paths.app_path
    raise SystemExit("No config.json found - run setup first.")


def _app_path_fallback(name):
    return os.path.join(HERE, name)


class MaxFeedService:
    def __init__(self, cfg, app_path):
        mx = cfg.get("maxApi") or {}
        self.mx = mx
        self.app_path = app_path
        self.host = mx.get("host", "172.16.39.97")
        ports = mx.get("ports", {})
        self.stomp_port = ports.get("stomp", 61614)
        self.schema_url = f"http://{self.host}:{ports.get('schema', 9400)}"
        self.destination = mx.get("destination", "X/EGM.*.*.EGMMeterReading")
        self.msg_type = (mx.get("messageType") or "EGMMeterReading").lower()
        certs = mx.get("certs", {})
        self.client_cert = app_path(certs.get("clientCert", "map_api_client.crt"))
        self.client_key = app_path(certs.get("clientKey", "map_api_client.key"))
        self.server_ca = app_path(certs.get("serverCa", "max_api_server.crt"))
        self.venue_name = mx.get("venueName") or cfg.get("businessName", "Venue")
        self.push_interval = int(mx.get("pushIntervalSecs", 300))
        cloud = cfg.get("cloud") or {}
        self.push_url = (cloud.get("pushUrl") or "").rstrip("/")
        self.ingest_token = cloud.get("ingestToken")
        self.account = cloud.get("account")
        self.registry = SchemaRegistry(self.schema_url,
                                       cache_dir=app_path("maxfeed_schema_cache"))
        self.tracker = MeterTracker(
            day_start_hour=int(cfg.get("dayStartHour", 4)),
            field_map=mx.get("meters"),
            state_path=app_path(mx.get("state", "maxfeed_state.json")))
        self._last_push = 0.0
        self._dirty = False

    # -- per-message handling ---------------------------------------------
    def handle_body(self, body):
        try:
            msg = self.registry.decode_message(body)
        except Exception as e:
            print(f"  decode skipped: {e}")
            return
        if not self._is_meter_reading(msg):
            return
        if self.tracker.update(msg):
            self._dirty = True

    def _is_meter_reading(self, msg):
        # Heuristic: only meter readings carry an egm id + a turnover/net meter.
        # Tighten once the exact schema/message-type marker is known from interop.
        egm = None
        for k in self.tracker.fields["egm_id"]:
            if k in msg:
                egm = msg[k]
                break
        return egm is not None

    # -- cloud push --------------------------------------------------------
    def maybe_push(self, force=False):
        now = time.time()
        if not force and (not self._dirty or now - self._last_push < self.push_interval):
            return
        for date in self.tracker.active_dates()[-2:]:   # today + rollover tail
            payload = self.tracker.day_payload(date, self.venue_name, self.account)
            if payload["machineCount"] == 0:
                continue
            self._push(payload)
        self.tracker.prune()
        self.tracker.save()
        self._last_push = now
        self._dirty = False

    def _push(self, payload):
        if not self.push_url or not self.ingest_token:
            print("  (no cloud push configured; skipping)")
            return
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.push_url + "/api/gaming/ingest", data=data, method="POST",
            headers={"Content-Type": "application/json",
                     "X-Clearpour-Token": self.ingest_token})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                res = json.loads(r.read().decode("utf-8", "replace") or "{}")
            print(f"  pushed {payload['businessDate']} "
                  f"{payload['machineCount']} machines net={payload['totalNet']} "
                  f"reconciles={res.get('reconciles')}")
        except Exception as e:
            print(f"  push failed ({payload['businessDate']}): {e}")

    # -- run loops ---------------------------------------------------------
    def serve(self):
        print(f"MAX feed: {self.venue_name} via {self.host}:{self.stomp_port} "
              f"-> {self.destination}")
        pidfile = self.app_path("maxfeed.pid")
        try:
            with open(pidfile, "w") as f:
                f.write(str(os.getpid()))
        except Exception:
            pidfile = None
        try:
            self._serve_loop()
        finally:
            if pidfile:
                try:
                    os.remove(pidfile)
                except Exception:
                    pass

    def _serve_loop(self):
        attempt = 0
        while True:
            client = StompTLSClient(self.host, self.stomp_port, self.client_cert,
                                    self.client_key, self.server_ca)
            try:
                client.connect()
                client.subscribe(self.destination, sub_id="1",
                                 extra={"eager": "true"})
                attempt = 0
                print("  connected, streaming meter readings...")
                for frame in client.messages():
                    self.handle_body(frame.body)
                    self.maybe_push()
            except (StompError, OSError) as e:
                wait = RECONNECT_BACKOFF[min(attempt, len(RECONNECT_BACKOFF) - 1)]
                print(f"  stream error: {e} - reconnecting in {wait}s")
                attempt += 1
                try:
                    self.maybe_push(force=True)
                except Exception:
                    pass
                client.close()
                time.sleep(wait)
            finally:
                client.close()

    def replay(self, path):
        """Feed a captured stream (one base64 STOMP body per line) through the
        pipeline - for offline dev/testing outside the interop lab."""
        with open(path, encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                self.handle_body(base64.b64decode(line))
        self.maybe_push(force=True)
        print("replay complete:", self.tracker.active_dates())


def run(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    cfg, app_path = load_cfg()
    svc = MaxFeedService(cfg, app_path)
    if argv and argv[0] == "--replay" and len(argv) > 1:
        svc.replay(argv[1])
    else:
        svc.serve()


if __name__ == "__main__":
    try:
        run()
    except KeyboardInterrupt:
        pass
