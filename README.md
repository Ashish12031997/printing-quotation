# printing-quotation

Instant 3D-print quote from a 3D file. The pricing step of the
"describe it, get it printed" idea for 3DForgeHub: take a part file,
measure it, and price it.

## How it works

```
quote.py <part.forma | part.stl | part.glb | part.obj>
```

1. **Measure** — the mesh volume and bounding box are computed from the
   triangles (signed-tetrahedron volume). A `.forma` script is first
   evaluated with `forma-3d` (strict mode, so a non-manifold result is
   rejected before it can be quoted). STL files are parsed with the
   standard library only; `.glb` / `.obj` need `pip install trimesh`.
2. **Weigh** — `weight = volume x material density` (densities live in
   `rates.yaml` and are physical constants).
3. **Price** — `total = max(weight x price-per-gram + setup fee,
   minimum order)`.

Example:

```
$ python3 quote.py examples/flange_mm.forma
Quote for flange_mm.forma  (evaluated by forma-3d ...)
  Triangles: 680   Manifold (watertight): yes
  Size: 40.0 x 20.0 x 4.0 mm   Volume: 2.576 cm3
  Material: PETG (1.27 g/cm3)   Weight: 3.27 g
  Material cost: 3.27 g x CAD 0.3/g = CAD 0.98
  Setup fee: CAD 10.00
  Subtotal CAD 10.98 is below the CAD 15.00 minimum order, so the minimum applies.
  TOTAL: CAD 15.00
```

Price every material at once with `--all-materials`, or get machine-readable
output with `--json`.

## API & Docker

`api.py` is an HTTP wrapper around the same quoting code (FastAPI):

```
pip install -r requirements.txt
uvicorn api:app --reload --port 8000
```

Or one command with Docker:

```
docker compose up --build
```

Endpoints:

- `GET /health` — `{"status": "ok"}`
- `GET /materials` — the rate card
- `POST /quote` — multipart file upload (`.forma` / `.stl` / `.glb` /
  `.obj`); form fields `material` (default `PETG`), `units` (for bare mesh
  files), `all_materials=true` to price every material
- `POST /quote/script` — JSON `{"script": "<Forma-Pipe>", "material":
  "PETG"}` for quoting a script without a file

Sample payloads live in `examples/`:

```
# Upload the demo flange
curl -F "file=@examples/flange_mm.forma" -F "material=PETG" \
  http://localhost:8000/quote

# Or send the script as JSON
curl -X POST -H "Content-Type: application/json" \
  --data @examples/sample-script.json http://localhost:8000/quote/script
```

`./test-api.sh` runs the whole smoke test (health, materials, both quote
paths, all materials, and a bad-material 400) against an API on
`localhost:8000`. Every quote response carries `"placeholder_rates": true`
while `rates.yaml` still has placeholder prices.

## Units

Forma numbers default to **metres**. The demo part declares
`units("mm")`, and `quote.py` reads that line from the script. For a bare
mesh file, pass `--units mm|cm|m|in` (default `mm` for STL, `m` for GLB
per the glTF spec). Getting this wrong is the easiest way to misquote by
1000x, so the quote always prints the size in mm — sanity-check it.

## Rates — read this before quoting a customer

`rates.yaml` ships with **placeholder** prices. Only 3DForgeHub can supply
the real numbers: per-gram material rates, the setup fee, and the minimum
order. Edit `rates.yaml`, delete the placeholder warning at the top, and
the quotes become real.

## What this prototype does not do

- **Infill, walls and supports.** The price uses the solid volume. A real
  production quote adjusts for infill percentage, wall count and support
  material. For small solid parts like the demo flange the difference is
  small; for large hollow parts it is not.
- **Printability checks.** It reports whether the mesh is manifold
  (watertight). It does not check minimum wall thickness, overhangs or
  bed-size fit — those belong in the next step, before the quote is sent.
- **Shipping and tax.** The total is the print price only.
- **The web page.** This is the pricing engine (CLI). The customer-facing
  page — describe, preview, iterate, then "Send to ForgeHub" — is the next
  phase.

## Requirements

- Python 3.10+
- For `.forma` input: Node.js with `npx` (fetches `forma-3d` on first run)
- For `.glb` / `.obj` input: `pip install trimesh`
- No other dependencies.
