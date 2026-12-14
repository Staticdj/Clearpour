"""
One-time MAX API enrolment: obtain the certificates the STOMP gateway needs.

Mirrors the openssl flow in MAX's integrator doc, but in pure Python so no
openssl CLI is required on the venue PC:
  1. Grab the MAX API server certificate chain (-> server CA file) by opening a
     TLS connection to the Enrolment API and reading the presented chain.
  2. Generate a client RSA key + CSR (-> client key, CSR).
  3. POST the CSR to the Enrolment API (-> client certificate).

Run once per client after MAX has authorised you:
    python -m maxfeed.enrol

The paths and CSR subject come from the maxApi block in config.json.
"""
import http.client
import os
import ssl
import sys

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

_OID = {
    "C": NameOID.COUNTRY_NAME, "ST": NameOID.STATE_OR_PROVINCE_NAME,
    "L": NameOID.LOCALITY_NAME, "O": NameOID.ORGANIZATION_NAME,
    "OU": NameOID.ORGANIZATIONAL_UNIT_NAME, "CN": NameOID.COMMON_NAME,
}


def fetch_server_ca(host, port, out_path):
    """Write the server's presented certificate chain as a PEM bundle."""
    import socket
    ctx = ssl._create_unverified_context()
    pems = []
    with socket.create_connection((host, int(port)), timeout=20) as raw:
        with ctx.wrap_socket(raw, server_hostname=host) as s:
            chain = []
            if hasattr(s, "get_unverified_chain"):
                try:
                    chain = s.get_unverified_chain() or []
                except Exception:
                    chain = []
            if chain:
                for cert in chain:
                    try:
                        pems.append(cert.public_bytes(ssl.Encoding.PEM))
                    except Exception:
                        pems.append(ssl.DER_cert_to_PEM_cert(
                            cert.public_bytes(ssl.Encoding.DER)))
            else:
                der = s.getpeercert(binary_form=True)
                pems.append(ssl.DER_cert_to_PEM_cert(der))
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("".join(pems))
    return out_path


def make_key_and_csr(subject, key_path, csr_path, bits=2048):
    key = rsa.generate_private_key(public_exponent=65537, key_size=bits)
    with open(key_path, "wb") as f:
        f.write(key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption()))
    name = x509.Name([x509.NameAttribute(_OID[k], str(v))
                      for k, v in subject.items() if k in _OID and v])
    csr = (x509.CertificateSigningRequestBuilder()
           .subject_name(name).sign(key, hashes.SHA256()))
    pem = csr.public_bytes(serialization.Encoding.PEM)
    with open(csr_path, "wb") as f:
        f.write(pem)
    return pem


def enrol_csr(host, port, csr_pem, out_cert_path):
    """POST the CSR to the Enrolment API; save the returned client cert."""
    ctx = ssl._create_unverified_context()
    conn = http.client.HTTPSConnection(host, int(port), context=ctx, timeout=30)
    try:
        conn.request("POST", "/enrol", body=csr_pem, headers={
            "Content-Type": "application/pkcs10",
            "Accept": "application/x-pem-file",
        })
        resp = conn.getresponse()
        data = resp.read()
        if resp.status < 200 or resp.status >= 300:
            raise RuntimeError(f"enrol failed HTTP {resp.status}: {data[:300]!r}")
    finally:
        conn.close()
    with open(out_cert_path, "wb") as f:
        f.write(data)
    return out_cert_path


def run_enrolment(cfg, app_path):
    mx = cfg.get("maxApi") or {}
    host = mx.get("host", "172.16.39.97")
    ports = mx.get("ports", {})
    enrol_port = ports.get("enrol", 10098)
    certs = mx.get("certs", {})
    ca = app_path(certs.get("serverCa", "max_api_server.crt"))
    key = app_path(certs.get("clientKey", "map_api_client.key"))
    csr = app_path(certs.get("clientCsr", "map_api_client.csr"))
    crt = app_path(certs.get("clientCert", "map_api_client.crt"))
    subject = mx.get("csrSubject") or {"C": "AU", "ST": "NSW",
                                       "O": cfg.get("businessName", "Clearpour"),
                                       "CN": "clearpour-client"}
    print(f"1/3 fetching server chain from {host}:{enrol_port} -> {ca}")
    fetch_server_ca(host, enrol_port, ca)
    print(f"2/3 generating client key + CSR -> {key}, {csr}")
    csr_pem = make_key_and_csr(subject, key, csr)
    print(f"3/3 enrolling CSR -> {crt}")
    enrol_csr(host, enrol_port, csr_pem, crt)
    print("Enrolment complete. Client is ready to connect to the STOMP gateway.")


if __name__ == "__main__":
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import json
    import paths
    cfgpath = paths.app_path("config.json")
    with open(cfgpath, encoding="utf-8-sig") as f:
        run_enrolment(json.load(f), paths.app_path)
