"""
Avro Schema Registry client + generic-envelope decoding for the MAX API.

Every STOMP MESSAGE body from the MAX API is binary Avro. To make the messages
self-describing, MAX wraps the real payload in a small fixed-schema "generic
envelope". Decoding a message is therefore two steps:

  1. Decode the body with the GENERIC ENVELOPE schema. The result is a list of
     (key, value) entries. key 3 carries the payload schema's fingerprint;
     key 0 carries the payload itself (still binary Avro).
  2. Look the fingerprint up in the Schema Registry (HTTP, port 9400) to get the
     payload's Avro schema, then decode key 0's bytes with it.

Schemas are cached on disk so we hit the registry at most once per fingerprint.

TWO THINGS TO CONFIRM IN THE INTEROP LAB (left configurable on purpose):
  * ENVELOPE_SCHEMA below is MAX's documented generic envelope
    (apidocs.maxsys.com.au/maxam/AvroUsage.html). The shape here matches the
    worked example in the integrator doc; replace it with MAX's exact schema if
    it differs - drop their .avsc in as envelope.avsc beside this file and it is
    used instead.
  * How the fingerprint bytes map to the registry URL. The doc says the
    fingerprint is passed as a hex string: GET /schema/<hex>. We hex-encode the
    raw value of key 3; adjust fingerprint_hex() if MAX packs it differently.
"""
import io
import json
import os
import urllib.request

import fastavro

HERE = os.path.dirname(os.path.abspath(__file__))

# Generic envelope: a record whose single field `content` is an array of
# (key:int, value:bytes) pairs. Matches the integrator doc's decoded example.
ENVELOPE_SCHEMA = {
    "type": "record",
    "name": "GenericEnvelope",
    "namespace": "com.tattsgroup.gaming.monitoring",
    "fields": [
        {"name": "content", "type": {
            "type": "array",
            "items": {
                "type": "record",
                "name": "Entry",
                "fields": [
                    {"name": "key", "type": "int"},
                    {"name": "value", "type": "bytes"},
                ],
            },
        }},
    ],
}

KEY_FINGERPRINT = 3
KEY_PAYLOAD = 0


def _load_envelope_schema():
    """Prefer an envelope.avsc dropped in beside this file (MAX's exact one)."""
    override = os.path.join(HERE, "envelope.avsc")
    if os.path.exists(override):
        with open(override, encoding="utf-8") as f:
            return fastavro.parse_schema(json.load(f))
    return fastavro.parse_schema(ENVELOPE_SCHEMA)


def fingerprint_hex(value):
    """Registry URL fragment for a fingerprint. `value` is key 3's raw bytes."""
    if isinstance(value, (bytes, bytearray)):
        return value.hex()
    return str(value)


class SchemaRegistry:
    """Fetches and caches Avro payload schemas from the MAX Schema Registry."""

    def __init__(self, base_url, cache_dir=None, timeout=15):
        self.base = base_url.rstrip("/")
        self.timeout = timeout
        self.cache_dir = cache_dir or os.path.join(HERE, "schema_cache")
        os.makedirs(self.cache_dir, exist_ok=True)
        self._mem = {}
        self._envelope = _load_envelope_schema()

    # -- payload schema lookup by fingerprint (hex) ------------------------
    def schema_for(self, fp_hex):
        if fp_hex in self._mem:
            return self._mem[fp_hex]
        path = os.path.join(self.cache_dir, fp_hex + ".avsc")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                parsed = fastavro.parse_schema(json.load(f))
            self._mem[fp_hex] = parsed
            return parsed
        raw = self._get(f"/schema/{fp_hex}")
        schema = json.loads(raw)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(schema, f)
        parsed = fastavro.parse_schema(schema)
        self._mem[fp_hex] = parsed
        return parsed

    def _get(self, suffix):
        req = urllib.request.Request(self.base + suffix,
                                     headers={"Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return r.read().decode("utf-8", "replace")

    # -- message decoding --------------------------------------------------
    def decode_envelope(self, body):
        """Decode a STOMP body into its (fingerprint_hex, payload_bytes)."""
        env = fastavro.schemaless_reader(io.BytesIO(body), self._envelope)
        fp_hex, payload = None, None
        for entry in env.get("content", []):
            if entry["key"] == KEY_FINGERPRINT:
                fp_hex = fingerprint_hex(entry["value"])
            elif entry["key"] == KEY_PAYLOAD:
                payload = entry["value"]
        return fp_hex, payload

    def decode_message(self, body):
        """Full decode: STOMP body -> payload dict (schema resolved via registry)."""
        fp_hex, payload = self.decode_envelope(body)
        if fp_hex is None or payload is None:
            raise ValueError("envelope missing fingerprint or payload entry")
        schema = self.schema_for(fp_hex)
        if not isinstance(payload, (bytes, bytearray)):
            payload = bytes(payload)
        return fastavro.schemaless_reader(io.BytesIO(payload), schema)
