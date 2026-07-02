# ===========================================================================
#  ue_auditor.py  -  UE5 asset auditor  (developed against UE 5.7)
#  Run inside Unreal via the Python plugin / Output Log, or wire to an EUW.
#
#  Philosophy mirrors the Maya validator: scan assets, report problems with
#  actionable reasons, NEVER auto-fix. Same SM_/T_/M_ naming convention.
#
#  >>> VERSION NOTE <<<
#  Calls marked "# VERIFY" are ones to confirm in your install's Python
#  console. Run auditor_selftest() FIRST - it probes each API call and
#  reports [ok]/[FAIL] before you rely on the audit.
# ===========================================================================

import unreal


# ---------------------------------------------------------------------------
# Config - thresholds and the shared naming convention.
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

# Human-friendly names for asset classes, shown next to each flagged asset
# in the report (e.g. 'Standard_Surface1 - Material Instance'). Classes not
# listed fall back to their raw class name.
TYPE_DISPLAY = {
    "Texture2D":                "Texture",
    "Material":                 "Material",
    "MaterialInstanceConstant": "Material Instance",
    "StaticMesh":               "Static Mesh",
    "SkeletalMesh":             "Skeletal Mesh",
}

# substrings that imply a texture should NOT be sRGB (it carries data, not color)
NON_COLOR_HINTS = ("_n", "_normal", "_orm", "_mask", "_rough", "_metal",
                   "_height", "_disp", "_ao", "_data")

# ---------------------------------------------------------------------------
# Report presentation.
# The EUW button shows get_report_string() in a Text block via the Python
# 'Evaluate Statement' path, which escapes non-ASCII and strips double quotes
# from the result. So everything rendered here is plain ASCII (no box-drawing,
# no em dashes, no tabs, no double quotes) -- that is what keeps it from
# showing up as garbled glyphs or stray backslashes in the widget.
# ---------------------------------------------------------------------------
REPORT_WIDTH = 60                        # character width of the banner rules

# Fixed display order + human-friendly titles per check. audit_all() tags each
# failure with a 'check' key; anything unrecognised falls back to its raw key.
CHECK_ORDER = ("naming", "textures", "meshes")
CHECK_TITLES = {
    "naming":   "NAMING",
    "textures": "TEXTURES",
    "meshes":   "STATIC MESHES",
}


def _get_registry():
    return unreal.AssetRegistryHelpers.get_asset_registry()


def _all_asset_data(path=SCAN_PATH):
    """Every asset under `path`. Uses the asset registry (no need to load)."""
    reg = _get_registry()
    return reg.get_assets_by_path(path, recursive=True) or []


def _is_power_of_two(n):
    return n > 0 and (n & (n - 1)) == 0


def _display_type(cls):
    return TYPE_DISPLAY.get(cls, cls)


def _folder_of(package_name):
    """Folder part of a package path: /Game/Textures/T_x -> /Game/Textures."""
    p = str(package_name)
    return p.rsplit("/", 1)[0] if "/" in p else p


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
                "type": _display_type(cls),
                "reason": "missing prefix '{}'".format(expected),
            })
    return failures


def check_textures(asset_datas=None):
    """
    Texture checks:
      - dimensions are power-of-2 (UE needs this for proper mipping/compression)
      - not larger than MAX_TEXTURE_SIZE on a side (memory budget)
      - sRGB is OFF for data textures (normals/masks/ORM) - sRGB-on washes them out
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
                "type": _display_type(cls),
                "reason": "non-power-of-2 size {}x{} - resize to e.g. 1024/2048".format(int(w), int(h)),
            })

        if w > MAX_TEXTURE_SIZE or h > MAX_TEXTURE_SIZE:
            failures.append({
                "asset": str(ad.package_name), "name": name,
                "type": _display_type(cls),
                "reason": "oversized {}x{} (>{}) - check memory budget".format(int(w), int(h), MAX_TEXTURE_SIZE),
            })

        # sRGB check: data textures shouldn't be sRGB
        srgb = tex.get_editor_property("srgb")
        looks_like_data = any(h_ in name.lower() for h_ in NON_COLOR_HINTS)
        if srgb and looks_like_data:
            failures.append({
                "asset": str(ad.package_name), "name": name,
                "type": _display_type(cls),
                "reason": "sRGB is ON but name implies data (normal/mask) - turn sRGB off",
            })
    return failures


def check_static_meshes(asset_datas=None):
    """
    Static mesh checks (Nanite-aware):
      - if the mesh is NOT Nanite, it should have more than 1 LOD
      - (Nanite meshes are skipped for the LOD check - Nanite does its own LOD)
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
                "type": _display_type(cls),
                "reason": "only {} LOD - add LODs or enable Nanite".format(num_lods),
            })
    return failures


# Cache of the most recent audit so the EUW can fetch a status line / clean
# flag (get_status_line / is_clean_str) without triggering another scan.
# Populated by audit_all().
_LAST_RESULTS = None
_LAST_PATH = None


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

    global _LAST_RESULTS, _LAST_PATH
    _LAST_RESULTS = results
    _LAST_PATH = path
    return results


def print_report(path=SCAN_PATH):
    """Convenience: run the audit and print the full report to the Output Log."""
    results = audit_all(path)
    report = _format_report(results, path)
    emit = unreal.log if not results else unreal.log_warning
    for line in report.split("\n"):
        emit(line)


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

    # Nothing in the project yet - can't probe asset-specific calls.
    if not data:
        unreal.log("[skip] {} is empty - import some assets, then "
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

    unreal.log("=== Self-test {} ===".format("PASSED" if ok else "had FAILURES - fix before relying on the audit"))


# ---------------------------------------------------------------------------
# Helpers for the Editor Utility Widget (EUW) button.
# ---------------------------------------------------------------------------
def _group_by_check(results):
    """
    Bucket failures by their 'check' tag and return (groups, ordered_keys),
    where ordered_keys lists CHECK_ORDER categories first (only those present)
    followed by any unexpected categories in first-seen order.
    """
    groups = {}
    for f in results:
        groups.setdefault(f.get("check", "other"), []).append(f)
    ordered = [c for c in CHECK_ORDER if c in groups]
    ordered += [c for c in groups if c not in CHECK_ORDER]
    return groups, ordered


def _format_report(results, path):
    """
    Build the polished, multi-line report shared by the EUW text block and the
    Output Log. Pure ASCII (see the report notes near the top of the file).

    Layout:
        ============================================================
          UE5 ASSET AUDIT
        ============================================================
          Scan root : /Game
          Issues    : 3 across 2 categories
        ============================================================

          NAMING  (1)
          --------------------------------------------------------
             1. brick_basecolor  [Texture]
                missing prefix 'T_'
                in /Game/Textures
        ...
        ============================================================
          SUMMARY   naming: 1    textures: 2
        ============================================================
    """
    bar = "=" * REPORT_WIDTH
    sub = "  " + "-" * (REPORT_WIDTH - 4)

    if not results:
        return "\n".join([
            bar,
            "  UE5 ASSET AUDIT",
            bar,
            "",
            "  [ OK ]  All checks passed.",
            "          {} is clean - no issues found.".format(path),
            "",
            bar,
        ])

    groups, ordered = _group_by_check(results)

    lines = [
        bar,
        "  UE5 ASSET AUDIT",
        bar,
        "  Scan root : {}".format(path),
        "  Issues    : {} across {} categor{}".format(
            len(results), len(ordered), "y" if len(ordered) == 1 else "ies"),
        bar,
    ]

    for check in ordered:
        items = sorted(groups[check], key=lambda f: f["name"].lower())
        title = CHECK_TITLES.get(check, check.upper())
        lines.append("")
        lines.append("  {}  ({})".format(title, len(items)))
        lines.append(sub)
        for idx, f in enumerate(items, 1):
            ftype = f.get("type")
            lines.append("    {:>2}. {}{}".format(
                idx, f["name"], "  [{}]".format(ftype) if ftype else ""))
            lines.append("        {}".format(f["reason"]))
            lines.append("        in {}".format(_folder_of(f["asset"])))

    summary = "    ".join("{}: {}".format(c, len(groups[c])) for c in ordered)
    lines.append("")
    lines.append(bar)
    lines.append("  SUMMARY   {}".format(summary))
    lines.append(bar)
    return "\n".join(lines)


def get_report_string(path=SCAN_PATH):
    """
    Run the audit and return the whole report as ONE multi-line string for an
    EUW text block to display. ASCII only -- see the report notes up top.

    Used by the EUW button in 'Evaluate Statement' mode: the returned string
    becomes the node's Command Result, which we push into a Text block.
    """
    return _format_report(audit_all(path), path)


def get_status_line(path=SCAN_PATH):
    """
    One short ASCII line for the EUW StatusText, derived from the LAST audit
    (cached by audit_all) so it does not re-scan. The EUW calls this right
    after get_report_string(), so the cache is already warm; if not, it runs
    one audit as a fallback.
    """
    results = _LAST_RESULTS if _LAST_RESULTS is not None else audit_all(path)
    used_path = _LAST_PATH or path
    if not results:
        return "No issues found - {} is clean".format(used_path)
    groups, ordered = _group_by_check(results)
    n = len(results)
    return "{} issue{} in {} categor{} - {}".format(
        n, "" if n == 1 else "s", len(ordered),
        "y" if len(ordered) == 1 else "ies", used_path)


def is_clean_str(path=SCAN_PATH):
    """
    '1' if the last audit found no issues, else '0'. Returned as a string so the
    EUW 'Evaluate Statement' node can compare it directly to colour StatusText
    (green when clean, amber otherwise). Reads the same cache as get_status_line.
    """
    results = _LAST_RESULTS if _LAST_RESULTS is not None else audit_all(path)
    return "1" if not results else "0"


def _markup_escape(s):
    # RichTextBlock treats '<' as the start of a style tag, so neutralise any
    # stray '<' in asset names/reasons. '>' and '&' render fine as literals.
    return s.replace("<", "(")


def _format_markup(results, path):
    """
    Pure formatter behind get_report_markup (separate so it can be exercised
    without the unreal module). Tags map to rows in DT_AuditTextStyles:

        <head>   section title        <sub>    counts / asset type / meta
        <mark>   amber ! flag         <name>   asset name
        <reason> what is wrong        <path>   folder the asset lives in
        <ok>     all-clear banner

    Each issue renders as three lines - the flagged name with its asset
    type, the reason, and the folder location - each indented under the
    name so long text wraps on its own line instead of trailing the name.
    Still ASCII and quote-free, since this travels the same
    'Evaluate Statement' path as the plain report.
    """
    if not results:
        checks_run = " - ".join(
            CHECK_TITLES.get(c, c).lower() for c in CHECK_ORDER)
        return "\n".join([
            "<ok>ALL CHECKS PASSED</>",
            "",
            "<sub>No issues found under {}.</>".format(path),
            "<sub>Checks run: {}.</>".format(checks_run),
        ])

    groups, ordered = _group_by_check(results)
    lines = []
    for check in ordered:
        items = sorted(groups[check], key=lambda f: f["name"].lower())
        title = CHECK_TITLES.get(check, check.upper())
        n = len(items)
        if lines:
            lines.append("")                      # breathing room between sections
        lines.append("<head>{}</>  <sub>{} issue{}</>".format(
            title, n, "" if n == 1 else "s"))
        for f in items:
            flag_line = "<mark>!</>  <name>{}</>".format(
                _markup_escape(f["name"]))
            ftype = f.get("type")
            if ftype:
                flag_line += "  <sub>- {}</>".format(_markup_escape(ftype))
            lines.append(flag_line)
            lines.append("      <reason>{}</>".format(
                _markup_escape(f["reason"])))
            lines.append("      <path>{}</>".format(
                _markup_escape(_folder_of(f["asset"]))))
    return "\n".join(lines)


def get_report_markup(path=SCAN_PATH):
    """
    Rich-text-markup version of the report for the EUW RichTextBlock
    (ResultsRich). Runs the audit, then hands off to _format_markup.
    """
    return _format_markup(audit_all(path), path)


def get_report_rows(path=SCAN_PATH):
    """
    Return a LIST of clean, single-line strings - one per issue - for a
    per-row EUW display (e.g. a ListView). No header, no embedded newlines;
    the [check] tag is kept so the UI can colour-code each row. Rows are
    grouped by check and sorted by name to match get_report_string().
    """
    results = audit_all(path)
    if not results:
        return ["[ok]  All checks passed - {} is clean.".format(path)]
    groups, ordered = _group_by_check(results)
    rows = []
    for check in ordered:
        for f in sorted(groups[check], key=lambda x: x["name"].lower()):
            rows.append("[{}]  {}  ({})  -  {}".format(
                check, f["asset"], f.get("type", "asset"), f["reason"]))
    return rows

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
