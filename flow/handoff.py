"""List or locally bundle only the current decision and explicitly registered evidence."""
import os
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from .workspace import DRAFT, KEY, SelectionError, status


def handoff(folder, output=None):
    folder = folder.resolve(strict=True)
    state = status(folder, verify=True)
    if state["status"] != "confirmed":
        return state
    files = {DRAFT, "review.json", "review.md", "confirmation.json"}
    for item in state["records"]:
        files.add(str(Path(item["record"]).relative_to(folder)))
        if item["status"] == "evidence_recorded":
            files.update(f["path"] for f in (item["recipe"], item["log"], *item["files"]))
    for name in files:
        path = folder / name
        if path.resolve(strict=True) != path or not path.is_file() or "\\" in name:
            raise SelectionError("Use regular files in this workspace for handoff.")
        parts = Path(name.lower()).parts
        if (any(p in {".git", ".ssh", ".venv", ".aws"} or p.startswith((".env", "credentials")) for p in parts)
                or parts[-1].endswith((".env", ".pem", ".key", ".p12"))):
            raise SelectionError("Remove private configuration from the files selected for handoff.")
    root = folder.name if KEY.fullmatch(folder.name) else "workspace"
    result = dict(workspace=str(folder), revision=state["revision"], files=sorted(files), directory=root,
                  status="confirmed", next="review_files", records=len(state["records"]),
                  note="Local files only. Check licenses and remove sensitive content before sharing.")
    if output is not None:
        if output.suffix.lower() != ".zip":
            raise SelectionError("Choose a new .zip file for the local handoff.")
        with tempfile.NamedTemporaryFile(dir=output.parent) as stream:
            with ZipFile(stream, mode="w", compression=ZIP_DEFLATED) as bundle:
                for name in sorted(files):
                    bundle.write(folder / name, arcname=f"{root}/{name}")
            stream.flush()
            # Publish the finished file without overwriting a previous transfer.
            os.link(stream.name, output)
        result.update(archive=str(output.resolve()), next="verify_on_receiving_machine")
    return result
