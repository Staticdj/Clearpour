"""
One-time Roubler connector.

Roubler's API only supports the OAuth 2.0 *authorization-code* flow (no
client-credentials), so a human has to authorise access once. This script walks
you through it and saves the resulting refresh token to roubler_token.json, which
the app then uses to mint short-lived access tokens on its own.

You need, from Roubler (they register the API app for you):
  * client_id and client_secret
  * your callback URL registered (default http://localhost/callback)

Run:  python roubler_connect.py
It will:
  1. print the authorise URL - open it, log in as a Roubler admin, approve;
  2. you get redirected to http://localhost/callback?code=XXXX (the page won't
     load - that's fine, just copy the code from the address bar);
  3. paste the code here; it exchanges it for tokens and saves the refresh token;
  4. prints your company IDs (run the viewer query) so you can set companyId.
"""
import os
import sys
import json
import base64
import urllib.parse

try:
    import requests
except Exception:
    print("This needs the 'requests' package: pip install requests")
    sys.exit(1)

import paths
# Same place rostering.py reads it from: the app dir (next to the .exe when frozen).
TOKEN_FILE = paths.app_path("roubler_token.json")


def domains(env, region):
    oidc = "oidc.staging.roubler.net" if env == "staging" else "oidc.roubler.com"
    host = "staging.roubler.net" if env == "staging" else "roubler.com"
    return oidc, f"https://graphql.{region}.{host}/graphql"


def main():
    print("Roubler connect - one-time setup\n")
    env = (input("Environment [prod]/staging: ").strip() or "prod").lower()
    region = (input("Region [au]/eu: ").strip() or "au").lower()
    cid = input("client_id: ").strip()
    secret = input("client_secret: ").strip()
    callback = input("callback URL [http://localhost/callback]: ").strip() or "http://localhost/callback"
    oidc, graphql = domains(env, region)

    # 1. authorise URL
    auth_url = f"https://{oidc}/oauth2/auth?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": cid, "redirect_uri": callback,
        "scope": "offline_access openid",
    })
    print("\n1) Open this URL, log in as a Roubler admin and approve:\n")
    print("   " + auth_url + "\n")
    print("2) You'll be redirected to your callback URL with ?code=... in the address bar.")
    code = input("3) Paste the code here: ").strip()

    # exchange code -> tokens
    basic = base64.b64encode(f"{cid}:{secret}".encode()).decode()
    r = requests.post(f"https://{oidc}/oauth2/token",
                      headers={"Authorization": "Basic " + basic,
                               "Content-Type": "application/x-www-form-urlencoded"},
                      data={"grant_type": "authorization_code", "code": code,
                            "redirect_uri": callback}, timeout=30)
    if r.status_code != 200:
        print("Token exchange failed:", r.status_code, r.text[:400]); sys.exit(1)
    tok = r.json()
    refresh = tok.get("refresh_token")
    access = tok.get("access_token")
    if not refresh:
        print("No refresh token returned - make sure 'offline_access' scope is granted."); sys.exit(1)
    with open(TOKEN_FILE, "w", encoding="utf-8") as f:
        json.dump({"refresh_token": refresh}, f)
    print(f"\nSaved refresh token to {TOKEN_FILE}")

    # 4. company IDs via viewer query
    if access:
        q = "query { viewer { employees { company { id name } } } }"
        g = requests.post(graphql, headers={"Authorization": "Bearer " + access,
                                            "Content-Type": "application/json"},
                          data=json.dumps({"query": q}), timeout=30)
        try:
            emps = g.json()["data"]["viewer"]["employees"]
            print("\nYour companies (set one as rostering.roubler.companyId):")
            seen = set()
            for e in emps:
                c = e.get("company") or {}
                if c.get("id") and c["id"] not in seen:
                    seen.add(c["id"]); print(f"   {c['id']}  {c.get('name','')}")
        except Exception:
            print("\n(Couldn't read companies automatically; run the viewer query manually.)")

    print("\nNow set in config.json -> rostering: provider='roubler', and under "
          "roubler: clientId, clientSecret, companyId, env, region, and venueMap "
          "(venue name -> Roubler location id). The refresh token is already saved.")


if __name__ == "__main__":
    main()
