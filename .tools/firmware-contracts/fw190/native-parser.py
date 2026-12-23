"""Read the VR runtime's own state report (dumpsys vrruntimeservice_native -d).

Pure functions, used by .tools/headset-runtime.py: no device call and no process is started here.
"""
import re


def parse_native(raw):
    """Keep PID-tagged clients separate from visible layer blocks.

    This firmware does not print a PID in LayerState.getDumpInfo. A single app
    layer is associated to the presented client only as an explicitly labelled
    inference. Multiple app layers remain unassigned; never pick the first.
    """
    def one(pattern, name, flags=re.MULTILINE):
        hits = re.findall(pattern, raw, flags)
        if len(hits) != 1:
            raise ValueError(name + " missing/ambiguous")
        return hits[0]
    def identity(pattern, name):
        pid, package = one(pattern, name)
        return {"pid": int(pid), "package": package}
    focus = identity(r"^\s*FocusApp:(\d+)\s+(\S+)\s*$", "FocusApp")
    presented = identity(r"^\s*PresentedClient:(\d+)\s+(\S+)\s*$", "PresentedClient")
    clients = []
    for line in raw.splitlines():
        m = re.match(r"^(Home|Focus) pid:(\d+),\s*VrMode:(\d+),.*?\bRefreshRate:([\d.]+)(?:HZ)?,.*?\bName:(\S+)", line)
        if m:
            clients.append({"role": m[1], "pid": int(m[2]), "vr_mode": int(m[3]),
                            "refresh_hz": float(m[4]), "package": m[5], "raw": line})
    matching = [x for x in clients if x["pid"] == presented["pid"] and x["package"] == presented["package"]]
    selected = matching[0] if len(matching) == 1 else None
    section = one(r"\[Layers\]\s*\n(.*?)(?=\n\[(?:LoadingInfo|Other)\])", "Layers section", re.S)
    parts = re.split(r"(?m)(?=^type:\w+\s*\|)", section)
    layers = []
    for part in parts:
        m = re.match(r"type:(\w+)\s*\|[^\n]*?\bready:(yes|no)[^\n]*?\bsubmit:(\d+)", part)
        if not m:
            continue
        projections = [{"eye": eye, "width": int(w), "height": int(h)} for eye, w, h in re.findall(
            r"(?m)^\s*\[\d+\]\s+type:projection\s*\|[^\n]*?\beye:(left|right)\s*\|[^\n]*?\bw:(\d+)\s*\|\s*h:(\d+)", part)]
        layers.append({"type": m[1], "ready": m[2] == "yes", "submit": int(m[3]),
                       "projection_layers": projections, "raw": part})
    app_layers = [x for x in layers if x["type"] == "app"]
    associated = selected is not None and focus == presented and len(app_layers) == 1
    metric = re.search(r"\bfps\[([\d.]+)\]", raw)
    return {"focus_app": focus, "presented_client": presented, "clients": clients,
            "selected_client": selected, "visible_layers": layers,
            "selected_app_layer": app_layers[0] if associated else None,
            "submit_association": "inferred_unique_visible_app_to_presented_client" if associated else "ambiguous_unassigned",
            "submit_owner_pid_printed_by_firmware": False,
            "tracking_mode": one(r"\bTrackingMode:\s*([^\r\n.]+)", "TrackingMode").strip(),
            "tracking_loss": one(r"\bTrackingLoss:\s*(\w+)", "TrackingLoss").lower(),
            "ddr_hz": float(one(r"\bDDR:([\d.]+)HZ", "DDR")),
            "runtime_metrics_fps": float(metric[1]) if metric else None,
            "runtime_metrics_fps_scope": "runtime-global; not assigned to app or scrcpy",
            "raw": raw}


def native_guard(native, expected_package, app_pid):
    target = {"pid": app_pid, "package": expected_package}
    if native["focus_app"] != target or native["presented_client"] != target:
        return "expected_app_not_focused_and_presented"
    client = native["selected_client"]
    if client is None or client["vr_mode"] <= 0:
        return "expected_app_native_vr_client_unavailable"
    layer = native["selected_app_layer"]
    if layer is None:
        return "app_submit_owner_ambiguous"
    if not layer["ready"]:
        return "presented_app_layer_not_ready"
    if native["tracking_loss"] != "no":
        return "tracking_loss_or_unknown"
    return None
