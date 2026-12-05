"""printing-quotation API — HTTP wrapper around quote.py.

Run locally:
    pip install -r requirements.txt
    uvicorn api:app --reload --port 8000

Or with Docker (see Dockerfile / docker-compose.yml):
    docker compose up --build

Endpoints:
    GET  /                 service info
    GET  /health           {"status": "ok"}
    GET  /materials        rate card (materials, densities, prices, fees)
    POST /quote            multipart file upload (.forma/.stl/.glb/.obj)
                           form fields: material (default PETG),
                           units (mm|cm|m|in, for bare mesh files),
                           all_materials=true to price every material
    POST /quote/script     JSON {"script": "<Forma-Pipe>", "material": "PETG"}

Every quote response is the same shape quote.py produces, plus a
`"placeholder_rates": true` flag while rates.yaml still carries the
placeholder warning — a reminder not to quote customers from these numbers.
"""

import os
import tempfile

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from pydantic import BaseModel

import quote as quotelib

HERE = os.path.dirname(os.path.abspath(__file__))
RATES_PATH = os.path.join(HERE, quotelib.DEFAULT_RATES)
MAX_UPLOAD_BYTES = 16 * 1024 * 1024
ALLOWED_EXTS = {".forma", ".stl", ".glb", ".obj"}

app = FastAPI(title="printing-quotation",
              description="Instant 3D-print quote from a 3D file.")
_rates = quotelib.parse_rates(RATES_PATH)
with open(RATES_PATH, encoding="utf-8") as _f:
    _placeholder = "PLACEHOLDER" in _f.read()


class ScriptRequest(BaseModel):
    script: str
    material: str = "PETG"
    units: str | None = None


def _check_material(material):
    if material not in _rates["materials"]:
        raise HTTPException(
            status_code=400,
            detail=f"unknown material {material!r}; choices: "
                   f"{', '.join(_rates['materials'])}")


def _quote_or_400(path, material, units, all_materials, display_name=None):
    _check_material(material)
    materials = (list(_rates["materials"]) if all_materials else [material])
    try:
        quotes = [quotelib.build_quote(path, _rates, m, units, display_name)
                  for m in materials]
    except (OSError, ValueError, RuntimeError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    for q in quotes:
        q["placeholder_rates"] = _placeholder
    return quotes[0] if len(quotes) == 1 else quotes


@app.get("/")
def root():
    return {
        "service": "printing-quotation",
        "endpoints": {
            "GET /health": "health check",
            "GET /materials": "rate card",
            "POST /quote": "multipart file upload (.forma/.stl/.glb/.obj)",
            "POST /quote/script": 'JSON {"script": "<Forma-Pipe>"}',
        },
        "placeholder_rates": _placeholder,
    }


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/materials")
def materials():
    return {
        "currency": _rates["currency"],
        "setup_fee": _rates["setup_fee"],
        "min_order": _rates["min_order"],
        "materials": _rates["materials"],
        "placeholder_rates": _placeholder,
        "note": ("PLACEHOLDER rates — replace rates.yaml with "
                 "3DForgeHub's real rates before quoting customers."
                 if _placeholder else "Rates are live."),
    }


@app.post("/quote")
async def quote_upload(
    file: UploadFile = File(...),
    material: str = Form("PETG"),
    units: str | None = Form(None),
    all_materials: bool = False,
):
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in ALLOWED_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"unsupported file type {ext!r}; want one of "
                   f"{sorted(ALLOWED_EXTS)}")
    if units is not None and units not in quotelib.UNIT_TO_MM:
        raise HTTPException(status_code=400, detail=f"unknown units: {units}")
    data = await file.read()
    if len(data) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="file over 16 MB limit")
    tmp = tempfile.NamedTemporaryFile(suffix=ext, delete=False)
    try:
        tmp.write(data)
        tmp.close()
        return _quote_or_400(tmp.name, material, units, all_materials,
                             display_name=file.filename)
    finally:
        os.unlink(tmp.name)


@app.post("/quote/script")
def quote_script(req: ScriptRequest):
    tmp = tempfile.NamedTemporaryFile(suffix=".forma", delete=False,
                                      mode="w", encoding="utf-8")
    try:
        tmp.write(req.script)
        tmp.close()
        return _quote_or_400(tmp.name, req.material, req.units, False,
                             display_name="script.forma")
    finally:
        os.unlink(tmp.name)
