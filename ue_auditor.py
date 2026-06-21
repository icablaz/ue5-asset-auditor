# ===========================================================================
#  ue_auditor.py  —  UE5 asset auditor  (developed against UE 5.7)
#  Run inside Unreal via the Python plugin / Output Log, or wire to an EUW.
#
#  Philosophy mirrors the Maya validator: scan assets, report problems with
#  actionable reasons, NEVER auto-fix. Same SM_/T_/M_ naming convention.
#
#  >>> VERSION NOTE <<<
#  Calls marked "# VERIFY" are ones to confirm in your install's Python
#  console. Run auditor_selftest() FIRST — it probes each API call and
#  reports [ok]/[FAIL] before you rely on the audit.
# ===========================================================================

import unreal


# ---------------------------------------------------------------------------
# Config — thresholds and the shared naming convention.
# ---------------------------------------------------------------------------
MAX_TEXTURE_SIZE = 4096          # flag textures larger than this on a side
SCAN_PATH = "/Game"              # root content path to audit

PREFIX_BY_CLASS = {
    "Texture2D":        "T_",
    "Material":         "M_",
    "MaterialInstanceConstant": "MI_",
    "StaticMesh":       "SM_",
    "SkeletalMesh":     "SK_",
}

# substrings that imply a texture should NOT be sRGB (it carries data, not color)
NON_COLOR_HINTS = ("_n", "_normal", "_orm", "_mask", "_rough", "_metal",
                   "_height", "_disp", "_ao", "_data")


def _get_registry():
    return unreal.AssetRegistryHelpers.get_asset_registry()


def _all_asset_data(path=SCAN_PATH):
    """Every asset under `path`. Uses the asset registry (no need to load)."""
    reg = _get_registry()
    return reg.get_assets_by_path(path, recursive=True) or []


def _is_power_of_two(n):
    return n > 0 and (n & (n - 1)) == 0


# ---------------------------------------------------------------------------
# Individual checks. Each returns a list of {"asset", "name", "reason"}.
# ---------------------------------------------------------------------------

def check_naming(asset_datas=None):
    """Asset name must start with the right prefix for its class."""
    if asset_datas is None:
        asset_datas = _all_asset_data()

    failures = []
    for ad in asset_datas:
        cls = str(ad.asset_class_path.asset_name)   # e.g. "Texture2D"   # VERIFY
        name = str(ad.asset_name)
        expected = PREFIX_BY_CLASS.get(cls)
        if expected is None:
            continue                                # no rule for this type
        if not name.startswith(expected):
            failures.append({
                "asset": str(ad.package_name),
                "name": name,
                "reason": "missing prefix '{}' for {}".format(expected, cls),
            })
    return failures


def check_textures(asset_datas=None):
    """
    Texture checks:
      - dimensions are power-of-2 (UE needs this for proper mipping/compression)
      - not larger than MAX_TEXTURE_SIZE on a side (memory budget)
      - sRGB is OFF for data textures (normals/masks/ORM) — sRGB-on washes them out
    """
    if asset_datas is None:
        asset_datas = _all_asset_data()

    failures = []
    for ad in asset_datas:
        cls = str(ad.asset_class_path.asset_name)
        if cls != "Texture2D":
            continue

        tex = ad.get_asset()                        # load the texture
        if tex is None:
            continue
        name = str(ad.asset_name)

        w = tex.blueprint_get_size_x()              # VERIFY (imported width)
        h = tex.blueprint_get_size_y()              # VERIFY (imported height)

        if not (_is_power_of_two(int(w)) and _is_power_of_two(int(h))):
            failures.append({
                "asset": str(ad.package_name), "name": name,
                "reason": "non-power-of-2 size {}x{} — resize to e.g. 1024/2048".format(int(w), int(h)),
            })

        if w > MAX_TEXTURE_SIZE or h > MAX_TEXTURE_SIZE:
            failures.append({
                "asset": str(ad.package_name), "name": name,
                "reason": "oversized {}x{} (>{}) — check memory budget".format(int(w), int(h), MAX_TEXTURE_SIZE),
            })

        # sRGB check: data textures shouldn't be sRGB
        srgb = tex.get_editor_property("srgb")
        looks_like_data = any(h_ in name.lower() for h_ in NON_COLOR_HINTS)
        if srgb and looks_like_data:
            failures.append({
                "asset": str(ad.package_name), "name": name,
                "reason": "sRGB is ON but name implies data (normal/mask) — turn sRGB off",
            })
    return failures


def check_static_meshes(asset_datas=None):
    """
    Static mesh checks (Nanite-aware):
      - if the mesh is NOT Nanite, it should have more than 1 LOD
      - (Nanite meshes are skipped for the LOD check — Nanite does its own LOD)
    """
    if asset_datas is None:
        asset_datas = _all_asset_data()

    failures = []
    for ad in asset_datas:
        cls = str(ad.asset_class_path.asset_name)
        if cls != "StaticMesh":
            continue

        mesh = ad.get_asset()
        if mesh is None:
            continue
        name = str(ad.asset_name)

        # Is Nanite enabled? nanite_settings.enabled               # VERIFY
        is_nanite = False
        try:
            nanite = mesh.get_editor_property("nanite_settings")
            is_nanite = bool(nanite.get_editor_property("enabled"))
        except Exception:
            is_nanite = False   # if the property path differs, treat as non-Nanite

        if is_nanite:
            continue            # Nanite handles LODs; nothing to flag

        num_lods = mesh.get_num_lods()                            # VERIFY
        if num_lods <= 1:
            failures.append({
                "asset": str(ad.package_name), "name": name,
                "reason": "only {} LOD — add LODs or enable Nanite".format(num_lods),
            })
    return failures


def audit_all(path=SCAN_PATH):
    """
    Run every check over `path` and return one merged, tagged list.
    Each failure gains a 'check' field so a UI can group/colour it.
    """
    asset_datas = _all_asset_data(path)

    checks = {
        "naming":   check_naming,
        "textures": check_textures,
        "meshes":   check_static_meshes,
    }

    results = []
    for check_name, fn in checks.items():
        for f in fn(asset_datas):
            f["check"] = check_name
            results.append(f)
    return results


def print_report(path=SCAN_PATH):
    """Convenience: run audit and print a readable report to the Output Log."""
    results = audit_all(path)
    if not results:
        unreal.log("[Auditor] All checks passed — {} is clean.".format(path))
        return
    unreal.log_warning("[Auditor] {} issue(s) found:".format(len(results)))
    for f in results:
        unreal.log_warning("  [{}] {} — {}".format(f["check"], f["name"], f["reason"]))


# ---------------------------------------------------------------------------
# Run THIS first to confirm every API call exists in your UE version.
# ---------------------------------------------------------------------------
def auditor_selftest():
    unreal.log("=== Auditor self-test (UE API verification) ===")
    ok = True

    try:
        reg = _get_registry()
        data = reg.get_assets_by_path(SCAN_PATH, recursive=True) or []
        unreal.log("[ok] asset registry enumerate: {} assets".format(len(data)))
    except Exception as e:
        ok = False
        unreal.log_error("[FAIL] asset registry enumerate: {}".format(e))
        return

    # Nothing in the project yet — can't probe asset-specific calls.
    if not data:
        unreal.log("[skip] {} is empty — import some assets, then "
                   "re-run the self-test to verify the rest.".format(SCAN_PATH))
        unreal.log("=== Self-test PASSED (enumeration works; "
                   "asset checks unverified until content exists) ===")
        return

    # probe asset_class_path.asset_name on the first asset
    try:
        cls = str(data[0].asset_class_path.asset_name)
        unreal.log("[ok] asset_class_path.asset_name -> {}".format(cls))
    except Exception as e:
        ok = False
        unreal.log_error("[FAIL] asset_class_path.asset_name: {}".format(e))

    # probe a texture
    tex_data = [d for d in data if str(d.asset_class_path.asset_name) == "Texture2D"]
    if tex_data:
        try:
            t = tex_data[0].get_asset()
            w = t.blueprint_get_size_x(); h = t.blueprint_get_size_y()
            s = t.get_editor_property("srgb")
            unreal.log("[ok] texture size {}x{}, srgb={}".format(w, h, s))
        except Exception as e:
            ok = False
            unreal.log_error("[FAIL] texture property reads: {}".format(e))
    else:
        unreal.log("[skip] no Texture2D found to probe")

    # probe a static mesh
    sm_data = [d for d in data if str(d.asset_class_path.asset_name) == "StaticMesh"]
    if sm_data:
        try:
            m = sm_data[0].get_asset()
            n = m.get_num_lods()
            unreal.log("[ok] static mesh get_num_lods -> {}".format(n))
        except Exception as e:
            ok = False
            unreal.log_error("[FAIL] get_num_lods: {}".format(e))
        try:
            nanite = m.get_editor_property("nanite_settings")
            en = nanite.get_editor_property("enabled")
            unreal.log("[ok] nanite_settings.enabled -> {}".format(en))
        except Exception as e:
            unreal.log_warning("[warn] nanite_settings probe failed ({}). "
                               "LOD check will treat all meshes as non-Nanite.".format(e))
    else:
        unreal.log("[skip] no StaticMesh found to probe")

    unreal.log("=== Self-test {} ===".format("PASSED" if ok else "had FAILURES — fix before relying on the audit"))


# ---------------------------------------------------------------------------
# Helpers for the Editor Utility Widget (EUW) button.
# ---------------------------------------------------------------------------
def get_report_string(path=SCAN_PATH):
    """
    Run the audit and return the whole report as ONE multi-line string,
    so an EUW text block can display it. Returns a clean message if clean.

    Used by the EUW button in 'Evaluate Statement' mode — the returned
    string becomes the node's Command Result, which we push into a Text block.
    """
    results = audit_all(path)
    if not results:
        return "All checks passed - {} is clean.".format(path)

    lines = ["{} issue(s) found:".format(len(results)), ""]
    for f in results:
        lines.append("[{}]  {}  -  {}".format(f["check"], f["name"], f["reason"]))
    return "\n".join(lines)


def run_audit_and_log(path=SCAN_PATH):
    """
    Run the audit, print to the Output Log, AND return the report string.
    Handy for the simplest EUW button (Phase 1): one call does everything.
    """
    report = get_report_string(path)
    # mirror to the Output Log so there's always a record
    for line in report.split("\n"):
        unreal.log_warning("[Auditor] " + line)
    return report
