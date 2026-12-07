"""
POS profiles - the layer that makes Clearpour POS-agnostic.

Everything downstream (overview, flags, brief, Ask) reads a mapping; it never
knows which POS produced it. A POS profile is just "which mapping file + how we
connect". Add a POS = add a profile to pos/profiles.json and a mapping file;
no code changes here or anywhere else.

resolve(cfg, base_dir) picks the active profile and loads its mapping:
  * cfg["posProfile"] names the profile, else the registry's activeDefault;
  * back-compat: an old config with only "mappingPath" still works (treated as
    the idealpos profile).
A profile with connection "api" or no mapping file can't be loaded as a database
mapping - we raise a clear error naming what's needed.
"""
import os
import json

import iqmap

REGISTRY = os.path.join("pos", "profiles.json")


def load_registry(base_dir):
    with open(os.path.join(base_dir, REGISTRY), "r", encoding="utf-8") as f:
        return json.load(f)


def _find(reg, pid):
    for p in reg.get("profiles", []):
        if p.get("id") == pid:
            return p
    return None


def list_profiles(base_dir):
    """Profiles for a selector UI: id, vendor, label, connection, status."""
    reg = load_registry(base_dir)
    keep = ("id", "vendor", "label", "connection", "status", "notes")
    out = []
    for p in reg.get("profiles", []):
        row = {k: p.get(k) for k in keep}
        row["ready"] = bool(p.get("mappingFile")) and p.get("connection") != "api"
        out.append(row)
    return out


def resolve(cfg, base_dir):
    """Return (mapping_dict, profile_meta) for the active POS profile."""
    reg = load_registry(base_dir)
    pid = cfg.get("posProfile")

    # back-compat: config that only names a mapping file -> treat as Idealpos
    if not pid and cfg.get("mappingPath"):
        mapping = iqmap.load_mapping(os.path.join(base_dir, cfg["mappingPath"]))
        prof = _find(reg, "idealpos") or {"id": "idealpos", "label": "Idealpos",
                                          "vendor": "Idealpos", "connection": "sqlserver",
                                          "status": "supported"}
        return mapping, prof

    if not pid:
        pid = reg.get("activeDefault", "idealpos")

    prof = _find(reg, pid)
    if not prof:
        raise ValueError(f"Unknown posProfile '{pid}'. Known: "
                         + ", ".join(p["id"] for p in reg.get("profiles", [])))

    if prof.get("connection") == "api":
        raise ValueError(f"POS profile '{pid}' ({prof.get('label')}) is a cloud/API POS - "
                         "it needs an API connector, not a database mapping. Not available yet.")
    if not prof.get("mappingFile"):
        raise ValueError(f"POS profile '{pid}' ({prof.get('label')}) has no mapping file yet. "
                         "Add one (use the mapping-discovery step against the live database).")

    mapping = iqmap.load_mapping(os.path.join(base_dir, prof["mappingFile"]))
    return mapping, prof
