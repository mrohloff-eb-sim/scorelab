"""ScoreLab's same-origin, single-user HTTP API and browser application."""
from contextlib import asynccontextmanager
from functools import lru_cache
import hashlib
from importlib.util import find_spec
from io import BytesIO
import json
import os
import zipfile
from xml.etree import ElementTree as ET
from pathlib import Path
from tempfile import TemporaryFile
from threading import Lock
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel, Field
from starlette.background import BackgroundTask

from . import folders, mappings, notation, score_delete, store
from .combine_bars import combine_router
from .images import MAX_BYTES, MAX_PAGES, decode
from .workspace import DATABASE, check_selected, remember_after_start, resolve_workspace
from .training_admin import training_router
from .mark_training import router as mark_training_router

BASE = Path(__file__).resolve().parents[1]
# Keep the selected data root fixed for this process, including the model and feedback stores.
WORKSPACE = resolve_workspace(BASE)
DATA = WORKSPACE.directory
MODEL = Path(os.environ.get("SCORELAB_MODEL", DATA / "models" / "active.pt")).resolve()
_demo_model = BASE / "models" / "synthetic-baseline.pt"
_marked_melody = BASE / "models" / "marked-staff-melody.pt"
decode_lock = Lock()
inference_lock = Lock()


@asynccontextmanager
async def lifespan(app):
    if DATA == WORKSPACE.directory:
        check_selected(WORKSPACE)
    store.initialize(DATA)
    if DATA == WORKSPACE.directory:
        remember_after_start(WORKSPACE)
    yield


app = FastAPI(title="ScoreLab", version="0.11.0", lifespan=lifespan)


@app.middleware("http")
async def local_origin(request: Request, call_next):
    # Browser writes must come from this instance. Command-line clients need no Origin.
    origin = request.headers.get("origin")
    if (request.method not in {"GET", "HEAD", "OPTIONS"} and origin
            and urlsplit(origin).netloc != request.headers.get("host")):
        return JSONResponse({"detail": "Open the editor on the same origin as the API."}, 403)
    return await call_next(request)


@app.exception_handler(ValueError)
async def bad_data(request, exc):
    return JSONResponse({"detail": str(exc)}, status_code=422)


class NewScore(BaseModel):
    four_voice: bool = False
    title: str = Field(default="Untitled score", min_length=1, max_length=200)
    example: bool = False
    folder_id: str | None = None


class Edit(BaseModel):
    revision: int = Field(ge=1)
    score: dict


ChordSymbol = Annotated[str, Field(min_length=1, max_length=64)]


class ChordInput(BaseModel):
    symbol: ChordSymbol


class ChordVoicingInput(BaseModel):
    symbols: list[ChordSymbol]


class Order(BaseModel):
    ids: list[str]


class Interval(BaseModel):
    steps: int = Field(ge=-21, le=21)
    semitones: int = Field(ge=-36, le=36)
    revision: int | None = None


class Region(BaseModel):
    page_id: str
    box: list[int] = Field(min_length=4, max_length=4)


class ScanRegion(Region):
    measure_ids: list[str] = Field(default_factory=list, max_length=1024)
    follow_voice: bool = False
    marks_only: bool = False


class Confirmation(Region):
    revision: int
    measure_ids: list[str] = Field(min_length=1)
    consent: bool


def model_path():
    # A locally promoted checkpoint takes precedence over the bundled synthetic baseline.
    if MODEL.exists() or "SCORELAB_MODEL" in os.environ:
        return MODEL
    return _demo_model


def melody_for_scan(path, marks):
    # An explicitly selected checkpoint always owns the scan and its provenance.
    if "SCORELAB_MODEL" in os.environ or path != _demo_model or not _marked_melody.is_file():
        return path
    from scanner.scan_context import prefer_marked_melody
    return _marked_melody if prefer_marked_melody(marks) else path


def checkpoint_version(stream):
    # Stream the checkpoint in bounded chunks; Python 3.10 supports this SHA-256 API.
    digest = hashlib.sha256()
    for chunk in iter(lambda: stream.read(1024 * 1024), b""):
        digest.update(chunk)
    return digest.hexdigest()[:12]


@lru_cache(maxsize=4)
def model_hash(path, mtime_ns, size):
    with open(path, "rb") as stream:
        return checkpoint_version(stream)


def model_info():
    path = model_path()
    if not path.is_file() or find_spec("torch") is None:
        return {"model_ready": False, "model_version": None}
    stat = path.stat()
    return {"model_ready": True, "model_version": model_hash(path, stat.st_mtime_ns, stat.st_size)}


@app.get("/api/admin/workspace")
def active_workspace():
    # Only the active location is exposed. Filesystem discovery and switching stay in the local CLI.
    with store.connect(DATA) as db:
        count = db.execute("SELECT count(*) FROM scores").fetchone()[0]
    return {"database_path": str(DATA / DATABASE), "score_count": count,
            "source": WORKSPACE.source if DATA == WORKSPACE.directory else "Configured data folder"}


@app.get("/api/status")
def status():
    from .mark_reviews import mark_checkpoint
    return {**model_info(), "mark_model_ready": mark_checkpoint(DATA).is_file()}


@app.post("/api/chords/normalize")
def normalize_chord(body: ChordInput):
    # Preview the same spelling that validation, transposition and MusicXML will use.
    from .chords import normalize_symbol
    return {"symbol": normalize_symbol(body.symbol)}


@app.post("/api/chords/voicings")
def chord_voicings(body: ChordVoicingInput):
    # Keep the exact request keys so a client can look up an aliased or Unicode symbol.
    from .chords import chord_voicing
    return {"voicings": {symbol: chord_voicing(symbol) for symbol in dict.fromkeys(body.symbols)}}


@app.get("/api/scores")
def scores():
    with store.connect(DATA) as db:
        return folders.score_list(db)


def initial_document(title, example=False, four_voice=False):
    """Build the same starting notation for a new score and the first-launch example."""
    phrases = [["C4:q","E4:q","G4:q","E4:q"], ["D4:q","F4:q","A4:h"],
               ["G4:q","E4:e","F4:e","G4:q","D4:q"], ["C4:h","R:h"]] if example else [[]]
    doc = {"title": title.strip() or "Untitled score", "fifths": 0, "beats": 4,
           "beat_type": 4, "measures": [{"id": store.new_id(), "tokens": p} for p in phrases]}
    if four_voice:
        # A physical staff is a display choice. Each voice still owns its events and ID.
        doc["staffGroups"] = [[1], [2], [3, 4]]
        measures = []
        for primary in doc["measures"]:
            measures.append(primary)
            for voice in (2, 3, 4):
                measures.append({"id": store.new_id(), "startWith": primary["id"],
                                 "voice": voice, "tokens": []})
        doc["measures"] = measures
    return notation.validate_score(doc)


@app.post("/api/scores", status_code=201)
def new_score(body: NewScore):
    with store.connect(DATA, write=True) as db:
        return store.create(db, initial_document(body.title, body.example, body.four_voice), folder_id=body.folder_id)


@app.get("/api/scores/{sid}")
def get_score(sid: str):
    with store.connect(DATA) as db:
        return store.detail(db, sid)


@app.put("/api/scores/{sid}")
def update_score(sid: str, body: Edit):
    document = notation.validate_score(body.score)
    with store.connect(DATA, write=True) as db:
        return store.save(db, sid, body.revision, document)


@app.get("/api/scores/{sid}/xml")
def xml(sid: str):
    with store.connect(DATA) as db:
        document = json.loads(store.current(db, sid)["document"])
    return Response(notation.export_xml(document), media_type="application/xml",
                    headers={"Content-Disposition": 'attachment; filename="score.musicxml"'})


def limited(file, limit):
    data = file.file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(413, "File or combined upload is too large.")
    if not data:
        raise HTTPException(422, "The file is empty.")
    return data


def unpack_musicxml(raw):
    # Read the declared score in memory; embedded files never become filesystem paths.
    try:
        with zipfile.ZipFile(BytesIO(raw)) as archive:
            if len(archive.infolist()) > 256:
                raise ValueError("Too many members in the compressed score.")
            container = archive.getinfo("META-INF/container.xml")
            if container.file_size > 65536:
                raise ValueError("MusicXML container is too large.")
            meta = archive.read(container)
            if b"<!ENTITY" in meta.upper():
                raise ValueError("Unexpected entities in MusicXML container.")
            root = ET.fromstring(meta)
            entry = next((e.get("full-path") for e in root.findall(".//{*}rootfile") if e.get("full-path")), None)
            if not entry:
                raise ValueError("Missing score entry in compressed MusicXML.")
            member = archive.getinfo(entry)
            if member.file_size > 3 * 1024 * 1024:
                raise ValueError("Uncompressed score exceeds 3 MiB.")
            return archive.read(member)
    except (zipfile.BadZipFile, KeyError, ET.ParseError, RuntimeError, NotImplementedError) as exc:
        raise ValueError("Invalid compressed MusicXML file.") from exc


@app.post("/api/scores/{sid}/import")
def import_score(sid: str, file: UploadFile = File(...), revision: int = Form(...)):
    raw = limited(file, 3 * 1024 * 1024)
    if raw.startswith(b"PK"):
        raw = unpack_musicxml(raw)
    document = notation.import_xml(raw)
    with store.connect(DATA, write=True) as db:
        return store.save(db, sid, revision, document)


@app.post("/api/scores/{sid}/transpose", status_code=201)
def new_edition(sid: str, body: Interval):
    with store.connect(DATA, write=True) as db:
        parent = store.current(db, sid)
        if body.revision is not None:
            store.check_revision(parent, body.revision)
        doc = notation.transpose(json.loads(parent["document"]), body.steps, body.semitones)
        doc["title"] = f'{doc["title"][:165]} ({body.semitones:+d} semitones)'
        return store.create(db, doc, sid, parent["revision"])


def page_data(db, sid, pid):
    row = db.execute("SELECT * FROM pages WHERE score_id=? AND id=?", (sid, pid)).fetchone()
    if row is None:
        raise HTTPException(404, "Source page not found.")
    return row


@app.get("/api/scores/{sid}/pages/{pid}/image")
def page_image(sid: str, pid: str):
    with store.connect(DATA) as db:
        return Response(page_data(db, sid, pid)["png"], media_type="image/png")


def insert_pages(db, sid, source_name, data, page_list, position):
    original_id = store.new_id()
    db.execute("INSERT INTO originals VALUES (?,?,?)", (original_id, source_name, data))
    for offset, (name, png, width, height, regions) in enumerate(page_list):
        db.execute("INSERT INTO pages VALUES (?,?,?,?,?,?,?,?,?)", (
            store.new_id(), sid, position + offset, name, original_id, png, width, height,
            json.dumps(regions)))


@app.post("/api/scores/{sid}/pages")
def upload_pages(sid: str, files: list[UploadFile] = File(...)):
    with store.connect(DATA) as db:
        store.current(db, sid)
    # Materialize the batch first: a broken last file must not create partial pages.
    batches = []
    remaining = MAX_BYTES
    count = 0
    if len(files) > MAX_PAGES:
        raise HTTPException(422, "Upload at most 20 pages at a time.")
    for file in files:
        data = limited(file, remaining)
        remaining -= len(data)
        # PDFium's native renderer is not safe for concurrent calls within a process.
        with decode_lock:
            name, pages = decode(data, file.filename)
        count += len(pages)
        if count > MAX_PAGES:
            raise HTTPException(422, "Upload at most 20 pages at a time.")
        batches.append((name, data, pages))
    with store.connect(DATA, write=True) as db:
        # A score may have been deleted in another tab during a large PDF decode.
        store.current(db, sid)
        pos = db.execute("SELECT COALESCE(MAX(position),-1)+1 FROM pages WHERE score_id=?",
                         (sid,)).fetchone()[0]
        for name, data, pages in batches:
            insert_pages(db, sid, name, data, pages, pos)
            pos += len(pages)
        return store.detail(db, sid)


@app.put("/api/scores/{sid}/pages/order")
def order_pages(sid: str, body: Order):
    with store.connect(DATA, write=True) as db:
        ids = [r[0] for r in db.execute("SELECT id FROM pages WHERE score_id=?", (sid,))]
        if sorted(body.ids) != sorted(ids):
            raise HTTPException(409, "Page list changed. Reload before reordering.")
        db.executemany("UPDATE pages SET position=? WHERE id=? AND score_id=?",
                       ((i, pid, sid) for i, pid in enumerate(body.ids)))
        return store.detail(db, sid)


@app.post("/api/scores/{sid}/pages/{pid}/replace")
def replace_page(sid: str, pid: str, file: UploadFile = File(...)):
    data = limited(file, MAX_BYTES)
    with decode_lock:
        name, pages = decode(data, file.filename)
    if len(pages) != 1:
        raise HTTPException(422, "Choose one image or a one-page PDF for replacement.")
    with store.connect(DATA, write=True) as db:
        old = page_data(db, sid, pid)
        store.withdraw_contributions(db, sid, page_id=pid)
        db.execute("DELETE FROM pages WHERE id=?", (pid,))
        insert_pages(db, sid, name, data, pages, old["position"])
        # A multipage original is retained while at least one of its pages is in use.
        db.execute("""DELETE FROM originals WHERE id=?
                      AND NOT EXISTS (SELECT 1 FROM pages WHERE original_id=originals.id)""",
                   (old["original_id"],))
        return store.detail(db, sid)


def source_image(db, sid, region):
    page = page_data(db, sid, region.page_id)
    left, top, right, bottom = region.box
    if not (0 <= left < right <= page["width"] and 0 <= top < bottom <= page["height"]):
        raise HTTPException(422, "Draw a crop inside the source page.")
    with Image.open(BytesIO(page["png"])) as image:
        return image.convert("L")


@app.post("/api/scores/{sid}/recognize")
def recognize(sid: str, body: ScanRegion):
    from .voices import scan_voice_context
    with store.connect(DATA) as db:
        image = source_image(db, sid, body).crop(tuple(body.box))
        document = json.loads(store.current(db, sid)["document"])
        targets = body.measure_ids or [document["measures"][0]["id"]]
        voices = {bar["id"]: bar.get("voice", 1) for bar in document["measures"]}
        if any(mid not in voices for mid in targets):
            raise HTTPException(422, "A selected scan target no longer exists.")
        # Simultaneous voice labels have no single melody ordering for the CTC decoder.
        marks_only = body.marks_only or len({voices[mid] for mid in targets}) > 1
        selected_meters, target_clefs = scan_voice_context(document, targets, body.follow_voice and not marks_only)
        capacities = [m["beats"] * 16 // m["beat_type"] for m in selected_meters]
    from .mark_reviews import mark_checkpoint
    mark_path = mark_checkpoint(DATA)
    path = model_path()
    melody_ready = not marks_only and path.is_file() and find_spec("torch") is not None
    if marks_only and not mark_path.is_file():
        raise HTTPException(503, "Configure the staff-mark checkpoint to scan symbols.")
    if not melody_ready and not mark_path.is_file():
        raise HTTPException(503, "Configure a melody or staff-mark checkpoint to scan.")
    warnings, marks = [], []
    result = {"observed_tokens": [], "tokens": [], "bars": [], "bar_ticks": capacities[0], "event_centers": []}
    version = None
    with inference_lock:
        if mark_path.is_file():
            from scanner.mark_reader import read_marks
            marks = read_marks(image, checkpoint=mark_path)
        else:
            warnings.append("Staff-mark model unavailable. Only the melody was requested.")
        if marks_only:
            # Symbol boxes remain in the crop's coordinates until a reviewer chooses the musical target.
            return {**result, "model": None, "meters": selected_meters, "marks": marks,
                    "marks_only": True, "warnings": []}
        if not melody_ready:
            warnings.append("Mark suggestions only. Install requirements-ml.txt and a melody checkpoint to read notes.")
        elif not body.follow_voice and len(set(target_clefs)) > 1:
            warnings.append("Scan each clef separately for note suggestions.")
        else:
            import torch
            from scanner.infer import load_model, scan_with_model
            torch.set_num_threads(min(4, os.cpu_count() or 1))
            # Pin the opened file so activation in another tab cannot misattribute a prediction.
            path = melody_for_scan(path, marks)
            with path.open("rb") as stream:
                version = checkpoint_version(stream)
                stream.seek(0)
                model = load_model(stream)
            clef = target_clefs[0]
            result = scan_with_model(image, model, capacities[0], capacities[1:], clef=clef, marks=marks)
            if body.follow_voice:
                # Only clef changes reached by this crop matter. Pitch decoding uses one clef per crop.
                count = max(1, len(result["bars"]))
                if any(c != clef for c in target_clefs[:count]):
                    warnings.append("This passage crosses a clef change in the selected voice. Scan each side separately.")
                    result.update(bars=[], tokens=[], observed_tokens=[], event_centers=[])
            if clef != "treble":
                warnings.append(f"{clef.title()} pitches use a staff-position conversion. Check their pitches and accidentals.")
            if any(mark["kind"] == "clef" and mark["value"] != clef for mark in marks):
                warnings.append("The suggested clef differs from the score. Apply the correct clef, then scan again for pitches.")
    # The decoder can look ahead across the whole score. Send only meters covered by this crop.
    if body.follow_voice:
        selected_meters = selected_meters[:max(1, len(result["bars"]))]
    return {**result, "model": version, "meters": selected_meters, "marks": marks, "warnings": warnings}


@app.post("/api/scores/{sid}/verify")
def verify(sid: str, body: Confirmation):
    from research.feedback import record_example
    from .mapping_ranges import suggested_closing_tick
    from .voices import bar_duration, measure_groups
    with store.connect(DATA, write=True) as db:
        row = store.current(db, sid)
        store.check_revision(row, body.revision)
        if row["parent"] is not None:
            raise HTTPException(422, "Verify the written notation in the original score edition.")
        doc = json.loads(row["document"])
        measures = doc["measures"]
        groups = measure_groups(measures)
        locations = {bar["id"]: (i, v) for i, group in enumerate(groups) for v, bar in group.items()}
        if body.measure_ids[0] not in locations:
            raise HTTPException(422, "Selected measure no longer exists.")
        start, voice = locations[body.measure_ids[0]]
        selected_groups = groups[start:start + len(body.measure_ids)]
        selected = [group[voice] for group in selected_groups if voice in group]
        if [m["id"] for m in selected] != body.measure_ids:
            raise HTTPException(422, "Select consecutive measures of one voice in reading order.")
        if any(not m["tokens"] for m in selected):
            raise HTTPException(422, "Transcribe the selected measures before verification.")
        tokens = []
        for m, group in zip(selected, selected_groups):
            tokens.extend(m["tokens"])
            if bar_duration(m) == suggested_closing_tick(group):
                tokens.append("|")
        image = source_image(db, sid, body)
        marks = store.measure_marks(doc)
        from scanner.dataset import TOKEN_ID
        # This older review format requires a visible closing stroke for every whole bar.
        # The range editor can record an open-ended crop and its exact observed barlines.
        eligible = (not any(marks[mid].annotated for mid in body.measure_ids)
                    and tokens.count("|") == len(selected)
                    and all(token in TOKEN_ID for token in tokens))
        contributing = body.consent and eligible
        keep = (body.page_id, json.dumps(sorted(body.measure_ids))) if contributing else None
        store.withdraw_contributions(db, sid, body.measure_ids, keep=keep)
        saved = False
        if contributing:
            saved = record_example(DATA, image=image, page_id=body.page_id, score_id=sid,
                box=body.box, measure_ids=body.measure_ids, revision=body.revision,
                tokens=tokens, consent=True, connection=db)
        for bar in selected:
            db.execute("INSERT OR REPLACE INTO anchors VALUES (?,?,?,?,?)", (
                sid, bar["id"], body.page_id, json.dumps(body.box), marks[bar["id"]].signature))
        mappings.sync_legacy(db, sid, doc, body, eligible)
        anchors = store.active_anchors(db, sid, doc)
    return {"saved": saved, "did_verify": True, "training_eligible": eligible, "anchors": anchors}


@app.get("/api/admin/polyphonic-regions.zip")
def polyphonic_regions_zip():
    from research.polyphonic_export import write_archive
    # Finish a consistent review snapshot before releasing it to the browser.
    # Temporary storage bounds memory for workspaces with many source pages.
    output = TemporaryFile()
    try:
        write_archive(DATA, output)
        output.seek(0)
        return StreamingResponse(iter(lambda: output.read(64 * 1024), b""), media_type="application/zip",
                                 headers={"Content-Disposition": 'attachment; filename="polyphonic-regions.zip"',
                                          "Cache-Control": "no-store"},
                                 background=BackgroundTask(output.close))
    except BaseException:
        output.close()
        raise


# Register JSON endpoints first so the editor's static-file mount cannot shadow them.
app.include_router(combine_router(lambda: DATA))
app.include_router(mappings.router(lambda: DATA))
app.include_router(mark_training_router(lambda: DATA))
app.include_router(score_delete.router)
app.include_router(folders.router(lambda: DATA))
app.include_router(training_router(lambda: DATA, model_path, lambda: MODEL, lambda: _demo_model))
app.mount("/", StaticFiles(directory=BASE / "web", html=True), name="editor")
