#!/usr/bin/env python3
"""printing-quotation — instant 3D-print quote from a 3D file.

Usage:
    python3 quote.py <file.forma | file.stl | file.glb | file.obj> [options]

    --material PETG      material to price (default: PETG)
    --all-materials      price every material in rates.yaml
    --rates rates.yaml   rate card (default: rates.yaml next to this script)
    --units mm|cm|m|in   units of a bare mesh file (default: mm for STL,
                         metres for GLB per the glTF spec; for .forma files
                         the units("...") line in the script wins)
    --json               print the quote as JSON instead of text

How the quote is built (see README.md for the full story):
    volume (cm3) -> weight (g) = volume x material density
    total = max(material cost + setup fee, minimum order)

The rate card (rates.yaml) ships with PLACEHOLDER prices. Replace them with
3DForgeHub's real per-gram rates and setup fee before quoting customers.

Only the Python standard library is needed for .forma and .stl inputs.
.glb / .obj inputs need `pip install trimesh`.
"""

import argparse
import json
import math
import os
import re
import struct
import subprocess
import sys
import tempfile

# ---------------------------------------------------------------- rates

DEFAULT_RATES = "rates.yaml"


def parse_rates(path):
    """Minimal parser for the flat rates.yaml shipped with this repo.

    Understands `key: value` lines and one level of `name: {k: v, ...}`
    mappings under `materials:`. Raises ValueError on anything unexpected.
    """
    rates = {"currency": "CAD", "setup_fee": 0.0, "min_order": 0.0,
             "materials": {}}
    in_materials = False
    with open(path, encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].rstrip()
            if not line.strip():
                continue
            if not line.startswith((" ", "\t")):
                in_materials = line.strip() == "materials:"
                if in_materials:
                    continue
                key, _, value = line.partition(":")
                key, value = key.strip(), value.strip()
                if key in ("setup_fee", "min_order"):
                    rates[key] = float(value)
                elif key == "currency":
                    rates["currency"] = value
                continue
            if in_materials:
                name, _, rest = line.strip().partition(":")
                fields = {k.strip(): v.strip() for k, v in
                          (kv.split(":", 1)
                           for kv in rest.strip().strip("{}").split(","))}
                rates["materials"][name.strip()] = {
                    "density": float(fields["density"]),
                    "price_per_gram": float(fields["price_per_gram"]),
                }
    if not rates["materials"]:
        raise ValueError(f"no materials found in {path}")
    return rates


# ---------------------------------------------------------------- mesh math

def mesh_volume_and_bbox(triangles):
    """Volume (in cubic mesh units) via signed tetrahedra, plus bbox."""
    vol = 0.0
    mins = [math.inf] * 3
    maxs = [-math.inf] * 3
    for a, b, c in triangles:
        vol += (
            a[0] * (b[1] * c[2] - b[2] * c[1])
            - a[1] * (b[0] * c[2] - b[2] * c[0])
            + a[2] * (b[0] * c[1] - b[1] * c[0])
        ) / 6.0
        for p in (a, b, c):
            for i in range(3):
                mins[i] = min(mins[i], p[i])
                maxs[i] = max(maxs[i], p[i])
    return abs(vol), mins, maxs


def mesh_is_manifold(triangles):
    """True when every edge is shared by exactly two triangles."""
    edges = {}
    for a, b, c in triangles:
        for p, q in ((a, b), (b, c), (c, a)):
            key = (p, q) if p <= q else (q, p)
            edges[key] = edges.get(key, 0) + 1
    return all(n == 2 for n in edges.values())


def read_stl(path):
    """Triangles from a binary or ASCII STL file. Returns (triangles, ascii)."""
    with open(path, "rb") as f:
        head = f.read(84)
        if head[:5].lower() == b"solid" and b"facet" in head:
            f.seek(0)
            return parse_ascii_stl(f.read().decode("utf-8", "replace")), True
        (count,) = struct.unpack("<I", head[80:84])
        tris = []
        for _ in range(count):
            data = f.read(50)
            if len(data) < 50:
                break
            vals = struct.unpack("<12fH", data)
            tris.append([tuple(vals[3:6]), tuple(vals[6:9]), tuple(vals[9:12])])
        return tris, False


def parse_ascii_stl(text):
    verts = []
    for m in re.finditer(r"vertex\s+([-\d.e+]+)\s+([-\d.e+]+)\s+([-\d.e+]+)",
                         text):
        verts.append(tuple(float(x) for x in m.groups()))
    return [verts[i:i + 3] for i in range(0, len(verts) - len(verts) % 3, 3)]


def read_mesh_with_trimesh(path):
    import trimesh  # noqa: PLC0415  (optional dependency, .glb/.obj only)
    scene = trimesh.load(path)
    mesh = scene.dump(concatenate=True)
    return [tuple(map(tuple, tri)) for tri in mesh.triangles]


# ---------------------------------------------------------------- .forma input

def forma_units(path):
    """Units declared in a Forma-Pipe script; Forma defaults to metres."""
    with open(path, encoding="utf-8") as f:
        src = f.read()
    m = re.search(r"""units\(\s*["'](\w+)["']\s*\)""", src)
    return m.group(1) if m else "m"


def forma_to_stl(path):
    """Evaluate a .forma script with forma-3d and return a temp .stl path."""
    tmp = tempfile.NamedTemporaryFile(suffix=".stl", delete=False)
    tmp.close()
    cmd = ["npx", "-y", "forma-3d", "eval", "--strict",
           "--out", tmp.name, path]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0:
        os.unlink(tmp.name)
        raise RuntimeError(
            f"forma-3d failed on {path}:\n{proc.stdout}{proc.stderr}")
    wt = "WT=ok" if "WT=ok" in proc.stdout else "watertightness unchecked"
    return tmp.name, f"evaluated by forma-3d (strict, {wt})"


# ---------------------------------------------------------------- quote

UNIT_TO_MM = {"mm": 1.0, "cm": 10.0, "m": 1000.0, "in": 25.4}


def load_triangles(path, units_arg):
    """Returns (triangles, units, source_note)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".forma":
        units = forma_units(path)
        stl, note = forma_to_stl(path)
        try:
            tris, _ = read_stl(stl)
        finally:
            os.unlink(stl)
        return tris, units, note
    if ext == ".stl":
        return read_stl(path)[0], units_arg or "mm", "STL file"
    if ext in (".glb", ".obj"):
        return (read_mesh_with_trimesh(path),
                units_arg or ("m" if ext == ".glb" else "mm"),
                f"{ext} file via trimesh")
    raise ValueError(f"unsupported input: {ext} (want .forma, .stl, .glb, .obj)")


def build_quote(path, rates, material, units_arg, display_name=None):
    tris, units, note = load_triangles(path, units_arg)
    if not tris:
        raise ValueError(f"no triangles found in {path}")
    if units not in UNIT_TO_MM:
        raise ValueError(f"unknown units: {units}")
    vol_units, mins, maxs = mesh_volume_and_bbox(tris)
    vol_mm3 = vol_units * UNIT_TO_MM[units] ** 3
    vol_cm3 = vol_mm3 / 1000.0
    size_mm = [(maxs[i] - mins[i]) * UNIT_TO_MM[units] for i in range(3)]
    mat = rates["materials"][material]
    weight_g = vol_cm3 * mat["density"]
    material_cost = weight_g * mat["price_per_gram"]
    subtotal = material_cost + rates["setup_fee"]
    total = max(subtotal, rates["min_order"])
    return {
        "file": display_name or os.path.basename(path),
        "source": note,
        "units": units,
        "triangles": len(tris),
        "manifold": mesh_is_manifold(tris),
        "volume_cm3": round(vol_cm3, 3),
        "size_mm": [round(s, 2) for s in size_mm],
        "material": material,
        "density_g_per_cm3": mat["density"],
        "weight_g": round(weight_g, 2),
        "price_per_gram": mat["price_per_gram"],
        "material_cost": round(material_cost, 2),
        "setup_fee": rates["setup_fee"],
        "min_order": rates["min_order"],
        "total": round(total, 2),
        "currency": rates["currency"],
        "min_order_applied": total > subtotal,
    }


def render_text(q, rates_path):
    lines = [
        f"Quote for {q['file']}  ({q['source']})",
        f"  Triangles: {q['triangles']}   Manifold (watertight): "
        f"{'yes' if q['manifold'] else 'NO — check the mesh before printing'}",
        f"  Size: {q['size_mm'][0]} x {q['size_mm'][1]} x {q['size_mm'][2]} mm"
        f"   Volume: {q['volume_cm3']} cm3",
        f"  Material: {q['material']} ({q['density_g_per_cm3']} g/cm3)"
        f"   Weight: {q['weight_g']} g",
        f"  Material cost: {q['weight_g']} g x "
        f"{q['currency']} {q['price_per_gram']}/g = "
        f"{q['currency']} {q['material_cost']:.2f}",
        f"  Setup fee: {q['currency']} {q['setup_fee']:.2f}",
    ]
    if q["min_order_applied"]:
        lines.append(
            f"  Subtotal {q['currency']} {q['material_cost'] + q['setup_fee']:.2f}"
            f" is below the {q['currency']} {q['min_order']:.2f} minimum order, "
            f"so the minimum applies.")
    lines.append(f"  TOTAL: {q['currency']} {q['total']:.2f}")
    lines.append(f"  (Rates from {rates_path} — PLACEHOLDER rates, "
                 f"see README.md.)")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Instant 3D-print quote from a 3D file.")
    ap.add_argument("file", help=".forma, .stl, .glb or .obj file")
    ap.add_argument("--material", default="PETG")
    ap.add_argument("--all-materials", action="store_true")
    ap.add_argument("--rates", default=None)
    ap.add_argument("--units", default=None, choices=list(UNIT_TO_MM))
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    rates_path = args.rates or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), DEFAULT_RATES)
    try:
        rates = parse_rates(rates_path)
    except (OSError, ValueError) as e:
        print(f"error: cannot read rates file {rates_path}: {e}", file=sys.stderr)
        return 2
    materials = (list(rates["materials"]) if args.all_materials
                 else [args.material])
    for mat in materials:
        if mat not in rates["materials"]:
            print(f"error: unknown material {mat!r}; choices: "
                  f"{', '.join(rates['materials'])}", file=sys.stderr)
            return 2
    try:
        quotes = [build_quote(args.file, rates, m, args.units)
                  for m in materials]
    except (OSError, ValueError, RuntimeError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps(quotes[0] if len(quotes) == 1 else quotes, indent=2))
    else:
        print("\n\n".join(render_text(q, rates_path) for q in quotes))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
