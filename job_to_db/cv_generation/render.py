import os
import re
import shutil
import subprocess
import tempfile
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader

from .tailoring import BOLD, CVError

TEXMF = Path(__file__).resolve().parents[1] / '.texmf'
ESCAPE = {c: '\\' + c for c in '#$%&_{}'}
ESCAPE.update({'\\': r'\textbackslash{}', '~': r'\textasciitilde{}', '^': r'\textasciicircum{}'})


def escape(text):
    return ''.join(ESCAPE.get(c, c) for c in text)


def bullet(text):
    parts = BOLD.split(text)
    return r'\item ' + ''.join(r'\textbf{' + escape(p) + '}' if i % 2 else escape(p)
                              for i, p in enumerate(parts))


def populate(template, layout):
    # Local compatibility fixes for BasicTeX and the stray TikZ command outside a picture.
    template = template.replace(r'\node  {} #1', '#1').replace(
        r'\usepackage[T1]{fontenc}', r'\usepackage[T1]{fontenc}\usepackage{lmodern}')
    begin = r'\begin{cvitemize}'
    tech = r'\textbf{Technologies:}'
    try:
        start = template.index(begin, template.index(r'\section{Projects}')) + len(begin)
        end = template.index(r'\end{cvitemize}', start)
        skills = template.index(tech, template.index(r'\section{Skills}', end)) + len(tech)
        after = template.index('\n', skills)
    except ValueError:
        raise CVError("Check Projects, cvitemize and Technologies markers in resume.tex")
    items = '\n'.join(bullet(p['text']) for p in layout['projects'])
    return (template[:start] + '\n' + items + '\n' + template[end:skills] + ' '
            + ', '.join(map(escape, layout['skills'])) + template[after:])


def layouts(result):
    for count in range(len(result.projects), 0, -1):
        for detailed in range(count, -1, -1):
            yield dict(skills=result.selected_skills, projects=[
                dict(project_id=p.project_id, compact=i >= detailed,
                     text=p.description if i < detailed else p.compact_description)
                for i, p in enumerate(result.projects[:count])])


def compile_one(folder, source):
    binary = shutil.which('pdflatex') or '/Library/TeX/texbin/pdflatex'
    if not Path(binary).exists():
        raise CVError("Install pdfLaTeX to compile CVs")
    (folder / 'resume.tex').write_text(source)
    env = dict(PATH=os.environ['PATH'], HOME=str(folder), TEXMFHOME=str(TEXMF),
               openin_any='p', openout_any='p')
    run = subprocess.run([binary, '-no-shell-escape', '-interaction=nonstopmode',
                          '-halt-on-error', 'resume.tex'], cwd=folder, env=env,
                         capture_output=True, timeout=30)
    log = run.stdout.decode(errors='replace')
    if run.returncode:
        reason = next((line for line in log.splitlines() if line.startswith('!')), 'Check TeX packages')
        raise CVError('pdfLaTeX: ' + reason[:150])
    pdf = (folder / 'resume.pdf').read_bytes()
    if len(PdfReader(BytesIO(pdf)).pages) == 1 and not re.search(r'Overfull \\[hv]box', log):
        return pdf


def render(inputs, result):
    with tempfile.TemporaryDirectory() as work:
        folder = Path(work)
        (folder / 'headshot.png').write_bytes(inputs.photo)
        for layout in layouts(result):
            source = populate(inputs.template, layout)
            if compile_one(folder, source):
                # Second pass resolves PDF outlines for the accepted layout.
                pdf = compile_one(folder, source)
                if pdf:
                    return layout, source, pdf
    raise CVError("No one-page layout without overflow. Check the template and skills line.")
