"""Private, replaceable local copies of completed CVs. No model or TeX required."""
import json
import re
import tempfile
from pathlib import Path

from evaluate_jobs import PROFILE

ROOT = Path(__file__).resolve().parents[2] / 'generated_cvs'
PDF = 'Achraf_Djarallah_CV.pdf'
MARKER = '.managed-cv'
FILES = (PDF, 'resume.tex', 'headshot.png', 'tailoring.json')


def folder_for(cv_id, company):
    slug = re.sub('[^A-Za-z0-9]+', '_', company or '').strip('_')[:80]
    return ROOT / f"{cv_id:03d}_{slug or 'Unknown'}"


def atomic_write(path, data):
    if path.is_symlink():
        raise OSError('Unexpected symbolic link')
    if path.exists() and path.read_bytes() == data:
        path.chmod(0o600)
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        name = Path(tmp.name)
    try:
        name.write_bytes(data)
        name.replace(path)
    finally:
        name.unlink(missing_ok=True)


def managed_folder(cv_id, company, create=False):
    folder = folder_for(cv_id, company)
    if ROOT.is_symlink() or folder.is_symlink():
        raise OSError('Unsafe export directory')
    marker = folder / MARKER
    if create:
        ROOT.mkdir(mode=0o700, exist_ok=True)
        ROOT.chmod(0o700)
        if not folder.exists():
            # A failed first write must not leave an unmarked directory blocking retries.
            with tempfile.TemporaryDirectory(dir=ROOT) as staging:
                private = Path(staging) / folder.name
                private.mkdir(mode=0o700)
                atomic_write(private / MARKER, str(cv_id).encode())
                private.rename(folder)
    if not folder.exists():
        return None
    if marker.is_symlink() or not marker.is_file() or marker.read_text() != str(cv_id):
        raise OSError('Unmanaged export directory')
    if create:
        folder.chmod(0o700)
    return folder


def export_one(db, cv_id):
    with db.transaction():
        row = db.execute("""SELECT c.pdf,c.tex_source,c.tailoring,c.headshot,
            e.job_input->>'company' AS company
            FROM generated_cvs c JOIN job_evaluations e ON e.id=c.evaluation_id
            WHERE c.id=%s AND c.status='completed' FOR UPDATE OF c""", (cv_id,)).fetchone()
        if not row:
            return False
        try:
            photo = row['headshot'] or (PROFILE / 'headshot.png').read_bytes()
            folder = managed_folder(cv_id, row['company'], create=True)
            atomic_write(folder / 'resume.tex', row['tex_source'].encode())
            atomic_write(folder / 'headshot.png', photo)
            atomic_write(folder / 'tailoring.json', json.dumps(
                row['tailoring'], ensure_ascii=False, indent=2).encode())
            atomic_write(folder / PDF, row['pdf'])
        except (OSError, UnicodeError) as exc:
            db.execute("UPDATE generated_cvs SET pdf_path=NULL,export_error=%s WHERE id=%s",
                       (f"Local export failed: {exc}. Worker will retry.", cv_id))
            return False
        db.execute("""UPDATE generated_cvs SET pdf_path=%s,export_error=NULL,
                   headshot=coalesce(headshot,%s) WHERE id=%s AND
                   (pdf_path IS DISTINCT FROM %s OR headshot IS NULL OR export_error IS NOT NULL)""",
                   (str(folder / PDF), photo, cv_id, str(folder / PDF)))
        return True


def cleanup(db):
    with db.transaction():
        for row in db.execute("SELECT * FROM cv_export_cleanup FOR UPDATE SKIP LOCKED").fetchall():
            try:
                folder = managed_folder(row['cv_id'], row['company'])
                if folder:
                    for name in FILES:
                        (folder / name).unlink(missing_ok=True)
                    (folder / MARKER).unlink()
                    if not any(folder.iterdir()):
                        folder.rmdir()
            except (OSError, UnicodeError) as exc:
                print(f"CV {row['cv_id']} cleanup deferred: {exc}", flush=True)
                continue
            db.execute('DELETE FROM cv_export_cleanup WHERE cv_id=%s', (row['cv_id'],))


def sync(db, missing_only=False):
    cleanup(db)
    query = "SELECT id FROM generated_cvs WHERE status='completed'"
    if missing_only:
        query += ' AND pdf_path IS NULL'
    ids = db.execute(query).fetchall()
    return sum(export_one(db, row['id']) for row in ids)


if __name__ == '__main__':
    import psycopg
    from psycopg.rows import dict_row
    from fetch_jobs import DATABASE_URL, create_schema

    with psycopg.connect(DATABASE_URL, autocommit=True, row_factory=dict_row) as db:
        create_schema(db)
        print(f'{sync(db)} CVs synchronized')
