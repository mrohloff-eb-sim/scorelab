"""Library folders are workspace metadata, independent of notation revisions."""
from sqlite3 import IntegrityError
import unicodedata

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import store


def initialize(db):
    # Missing membership means Unfiled, including every score from an older workspace.
    db.execute("""CREATE TABLE IF NOT EXISTS folders (
        id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE)""")
    db.execute("""CREATE TABLE IF NOT EXISTS score_folders (
        score_id TEXT PRIMARY KEY REFERENCES scores(id) ON DELETE CASCADE,
        folder_id TEXT NOT NULL REFERENCES folders(id) ON DELETE CASCADE)""")
    db.execute("CREATE INDEX IF NOT EXISTS folder_contents ON score_folders(folder_id)")


def score_list(db):
    # Read the artist from the current revision, including imported and transposed scores.
    rows = db.execute("""SELECT s.id, s.title, f.folder_id,
                                COALESCE(json_extract(r.document,'$.artist'), '') AS artist
                         FROM scores s JOIN revisions r ON r.score_id=s.id AND r.rev=s.revision
                         LEFT JOIN score_folders f ON f.score_id=s.id ORDER BY s.rowid DESC""")
    return [dict(row) for row in rows]


def assign(db, score_id, folder_id):
    if folder_id is None:
        db.execute("DELETE FROM score_folders WHERE score_id=?", (score_id,))
        return
    if not db.execute("SELECT 1 FROM folders WHERE id=?", (folder_id,)).fetchone():
        raise HTTPException(404, "This folder no longer exists.")
    db.execute("""INSERT INTO score_folders(score_id, folder_id) VALUES (?,?)
                  ON CONFLICT(score_id) DO UPDATE SET folder_id=excluded.folder_id""",
               (score_id, folder_id))


class FolderName(BaseModel):
    name: str = Field(min_length=1, max_length=80)


class FolderSelection(BaseModel):
    # Sending null explicitly moves the score back to Unfiled.
    folder_id: str | None = Field(...)


def save_folder(db, name, fid=None):
    name = unicodedata.normalize("NFC", name.strip())
    if not name or any(unicodedata.category(char) == "Cc" for char in name):
        raise HTTPException(422, "Enter a folder name on one line.")
    key = name.casefold()
    try:
        if fid is None:
            fid = store.new_id()
            db.execute("INSERT INTO folders (id,name,name_key) VALUES (?,?,?)", (fid,name,key))
        elif not db.execute("UPDATE folders SET name=?, name_key=? WHERE id=?", (name,key,fid)).rowcount:
            raise HTTPException(404, "This folder no longer exists.")
    except IntegrityError as error:
        raise HTTPException(409, "A folder with that name already exists.") from error
    return {"id": fid, "name": name}


def router(data_directory):
    routes = APIRouter()

    @routes.get("/api/folders")
    def list_folders():
        with store.connect(data_directory()) as db:
            return [dict(row) for row in db.execute("SELECT id,name FROM folders ORDER BY name_key")]

    @routes.post("/api/folders", status_code=201)
    def create_folder(body: FolderName):
        with store.connect(data_directory(), write=True) as db:
            return save_folder(db, body.name)

    @routes.patch("/api/folders/{fid}")
    def rename_folder(fid: str, body: FolderName):
        with store.connect(data_directory(), write=True) as db:
            return save_folder(db, body.name, fid)

    @routes.put("/api/scores/{sid}/folder")
    def move_score(sid: str, body: FolderSelection):
        with store.connect(data_directory(), write=True) as db:
            if not db.execute("SELECT 1 FROM scores WHERE id=?", (sid,)).fetchone():
                raise HTTPException(404, "This score no longer exists.")
            assign(db, sid, body.folder_id)
            return {"id": sid, "folder_id": body.folder_id}

    return routes
