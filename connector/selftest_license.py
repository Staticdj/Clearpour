"""
Offline self-test for the on-site licence check. No network.

Mocks the cloud call and drives license.state() through: live entitled, live
not-entitled, cache-fresh skip, offline-within-grace, offline-past-grace, and
disabled mode. Run: python selftest_license.py
"""
import os
import time
import tempfile

import license as lic

lic.CACHE = os.path.join(tempfile.mkdtemp(), "state.json")


def ok(c, label):
    print(("PASS" if c else "FAIL"), "-", label)
    assert c, label


def set_remote(result):
    lic._remote_check = lambda lc: result


CFG = {"license": {"enabled": True, "cloudUrl": "https://x", "key": "cp_1",
                   "checkEveryHours": 6, "graceHours": 72}}


def run():
    # disabled mode
    ok(lic.state({"license": {"enabled": False}})["entitled"], "disabled -> entitled")

    # live entitled
    if os.path.exists(lic.CACHE):
        os.remove(lic.CACHE)
    set_remote({"entitled": True, "status": "active", "business": "Pub"})
    s = lic.state(CFG)
    ok(s["entitled"] and not s["stale"], "live active -> entitled, fresh")

    # cache fresh: even if remote would say no, we don't call it (within interval)
    set_remote({"entitled": False, "status": "canceled"})
    s = lic.state(CFG)
    ok(s["entitled"], "within interval -> trusts fresh cache (still entitled)")

    # force staleness, cloud now says canceled -> blocked immediately
    _age_cache(hours=7)
    s = lic.state(CFG)
    ok(not s["entitled"] and s["status"] == "canceled", "stale + live canceled -> blocked")

    # re-establish entitled, then go offline within grace
    set_remote({"entitled": True, "status": "active", "business": "Pub"})
    _age_cache(hours=7); lic.state(CFG)                      # refresh to entitled now
    set_remote(None)                                         # cloud unreachable
    _age_cache(hours=7)                                      # make it want to re-check
    s = lic.state(CFG)
    ok(s["entitled"] and s["stale"], "offline within grace -> entitled (stale)")

    # offline past grace -> blocked
    _age_cache(hours=7, good_hours=100)                      # last good 100h ago (> 72h grace)
    set_remote(None)
    s = lic.state(CFG)
    ok(not s["entitled"], "offline past grace -> blocked")

    print("\nAll licence self-tests passed.")


def _age_cache(hours=7, good_hours=None):
    import json
    with open(lic.CACHE) as f:
        c = json.load(f)
    c["lastCheckTs"] = time.time() - hours * 3600
    if good_hours is not None:
        c["lastGoodTs"] = time.time() - good_hours * 3600
    with open(lic.CACHE, "w") as f:
        json.dump(c, f)


if __name__ == "__main__":
    run()
