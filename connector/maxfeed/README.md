# MAX API live gaming feed (AVDA)

Live, read-only gaming feed from MAX's in-venue PC-MID over STOMP/TLS, decoded
from enveloped Avro and aggregated into a per-trading-day venue summary that is
pushed to the Clearpour cloud. Replaces the Utopia email feed with a machine feed.

One connector instance serves one venue (one PC-MID per venue LAN).

## Prerequisites (commercial / network)
1. MAX integrator agreement signed + venue permission (you are the venue).
2. The connector PC on the venue's MAX LAN: static IP in `172.16.39.98–.102`,
   **no routing** between that NIC and the venue/internet NIC. See the network
   diagram in the chat.
3. MAX has authorised this client for the interop lab / production.

## Setup
1. Fill the `maxApi` block in `config.json` — at minimum `venueName` and, if MAX
   gives you different values, `host`/`ports`. Set `"enabled": true`.
2. Enrol once (gets the certs):
   ```
   python -m maxfeed.enrol
   ```
   Writes `max_api_server.crt`, `map_api_client.key`, `map_api_client.csr`,
   `map_api_client.crt` into the connector folder.
3. Prove the pipeline offline (no PC-MID needed):
   ```
   python -m maxfeed.selftest
   ```
4. Run the feed:
   ```
   python -m maxfeed.service
   ```
   Or capture a stream in the interop lab (one base64 STOMP body per line) and
   replay it offline:
   ```
   python -m maxfeed.service --replay captured.ndjson
   ```

## TWO THINGS TO CONFIRM IN THE INTEROP LAB
Everything else is done; these two depend on MAX's exact schemas, which you only
see once connected. Both are configurable — no code change needed.

1. **Generic envelope schema.** `registry.py` ships the envelope shape from MAX's
   integrator doc (a record with a `content` array of `{key:int, value:bytes}`).
   If MAX's actual generic envelope differs, drop their `.avsc` in as
   `maxfeed/envelope.avsc` and it is used automatically. Confirm against
   `apidocs.maxsys.com.au/maxam/AvroUsage.html`.

2. **`EGMMeterReading_v1` field names.** Which fields are turnover / wins / net /
   money in-out / the machine id. Defaults in `meters.py` are best-guess
   candidates; override them in `config.json → maxApi.meters` once you see the
   real schema (fetch it from the registry: `GET http://172.16.39.97:9400/schema/all`).
   Net per machine uses a direct `net` meter if present, else `turnover - wins`.

## How it works
- `stompc.py` — minimal STOMP 1.2 over TLS (stdlib only).
- `registry.py` — schema registry client + cache + generic-envelope decode.
- `meters.py` — cumulative meters → trading-day deltas (opening = prior day's
  close when known), output in the cloud ingest shape, persisted to
  `maxfeed_state.json`.
- `service.py` — connect → subscribe → decode → aggregate → push to
  `/api/gaming/ingest` (reuses `cloud.pushUrl` + `cloud.ingestToken`), with
  reconnect backoff.

Runs alongside the existing email feed; when it's live and verified, retire the
Utopia Outlook forward for that venue.
