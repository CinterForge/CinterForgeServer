"""Compile an ordered Markdown folder to one offline, printable PDF.

Shared by documentation builds and future Portfolio importers. No Story or
Terminal-specific state, implicit downloads, or mutation of authored inputs.
"""
from __future__ import annotations

import argparse
import base64
import html
import mimetypes
import re
import tempfile
from pathlib import Path
from urllib.parse import unquote, urlsplit


def ordered_markdown(folder: Path) -> list[Path]:
    """Numbered files first, then subfolders, then unnumbered files, recursively."""
    folder = Path(folder).absolute()
    if not folder.is_dir() or any(p.is_symlink() for p in (folder, *folder.parents)):
        raise ValueError(f'Invalid Markdown folder: {folder}')
    def ignored(p):
        return p.name.startswith('.') or p.name in ('__MACOSX', '__pycache__')
    def key(p):
        return tuple((0, int(x)) if x.isdigit() else (1, x.casefold()) for x in re.split(r'(\d+)', p.name)), p.name
    def visit(root):
        children = sorted((p for p in root.iterdir() if not ignored(p)), key=key)
        for p in children:
            if p.is_symlink():
                raise ValueError(f'Linked Markdown input: {p}')
        files = [p for p in children if p.is_file() and p.suffix.lower() == '.md']
        yield from (p for p in files if re.match(r'^\d+', p.name))
        for p in children:
            if p.is_dir():
                yield from visit(p)
        yield from (p for p in files if not re.match(r'^\d+', p.name))
    result = list(visit(folder))
    if not result:
        raise ValueError(f'No Markdown documents in {folder}')
    return result


CSS = '''
@page { size: Letter; margin: 0.72in 0.68in 0.72in; }
* { box-sizing: border-box; }
body { font-family: Arial, Helvetica, sans-serif; color: #203342; font-size: 10.5pt; line-height: 1.48; margin: 0; overflow-wrap: anywhere; }
h1,h2,h3,h4,h5,h6 { color: #16364c; line-height: 1.2; break-after: avoid; }
h1 { font-size: 26pt; border-bottom: 2px solid #39758d; padding-bottom: 12px; margin: 0 0 22px; }
h2 { font-size: 17pt; margin: 1.2em 0 .5em; }
h3 { font-size: 13pt; margin: 1em 0 .4em; }
p { margin: .45em 0 .7em; orphans: 3; widows: 3; }
a { color: #17617f; text-decoration: underline; }
.chapter { break-before: page; }
.cover { padding-top: 1.0in; break-after: page; }
.cover h1 { font-size: 34pt; }
.cover ol { padding-left: 1.5em; }
.cover li { margin: .3em 0; }
pre { white-space: pre-wrap; overflow-wrap: anywhere; background: #f1f5f7; border-left: 3px solid #8aa6b6; padding: 9px; font: 8.2pt/1.4 Consolas, Menlo, monospace; }
code { font-family: Consolas, Menlo, monospace; font-size: .91em; }
pre code { font-size: inherit; }
table { border-collapse: collapse; width: 100%; table-layout: auto; margin: .65em 0 1em; font-size: 9pt; }
th,td { border: 1px solid #c6d5de; padding: 6px 7px; text-align: left; vertical-align: top; overflow-wrap: anywhere; }
th { background: #dce9ee; color: #17384c; }
thead { display: table-header-group; }
tr { break-inside: avoid; }
blockquote { border-left: 3px solid #80a0b3; margin: .8em 0; padding: 0 12px; color: #405d6e; }
img { display: block; margin: .5em auto; max-width: 100%; max-height: 4.5in; object-fit: contain; }
figure { margin: .5em 0 1em; break-inside: avoid; }
figcaption { font-size: 9pt; color: #466478; }
hr { border: 0; border-top: 1px solid #b9c9d3; }
ul,ol { padding-left: 1.5em; }
'''


def folder_html(folder: Path, *, title: str | None = None, order=None) -> tuple[str, list[Path]]:
    """Return self-contained HTML and the exact selected Markdown paths.

    Optional order is a list of paths relative to folder. Local images resolve
    relative to the containing Markdown file and are embedded; external image
    fetching and escaping the selected folder are rejected.
    """
    import mistune
    root = Path(folder).absolute()
    discovered = ordered_markdown(root)
    if order is None:
        paths = discovered
    else:
        paths = [root / Path(p) for p in order]
        if not paths or len(set(paths)) != len(paths) or not set(paths) <= set(discovered):
            raise ValueError('Explicit Markdown order must name unique existing documents inside the folder')
    anchors = {p: f'chapter-{i}' for i, p in enumerate(paths, 1)}
    title = title or root.name
    chapters = []
    headings = []
    for path in paths:
        class Renderer(mistune.HTMLRenderer):
            def image(self, text, url, title=None):
                parsed = urlsplit(url)
                if parsed.scheme or parsed.netloc:
                    raise ValueError(f'External image is not an offline Markdown asset: {path}: {url}')
                image = path.parent / unquote(parsed.path)
                resolved = image.resolve(strict=True)
                if not resolved.is_relative_to(root) or not resolved.is_file() or any(p.is_symlink() for p in (image, *image.parents)):
                    raise ValueError(f'Unsafe Markdown image: {path}: {url}')
                mime = mimetypes.guess_type(resolved.name)[0]
                if mime not in {'image/png','image/jpeg','image/webp','image/gif','image/svg+xml','image/bmp'}:
                    raise ValueError(f'Unsupported Markdown image: {resolved}')
                encoded = base64.b64encode(resolved.read_bytes()).decode('ascii')
                return f'<img src="data:{mime};base64,{encoded}" alt="{html.escape(text, quote=True)}"' + (f' title="{html.escape(title, quote=True)}"' if title else '') + ' />'

            def link(self, text, url, title=None):
                parsed = urlsplit(url)
                if not parsed.scheme and not parsed.netloc and parsed.path:
                    target = (path.parent / unquote(parsed.path)).resolve()
                    if target in anchors:
                        url = '#' + anchors[target]
                return super().link(text, url, title)

        source = path.read_text(encoding='utf-8-sig')
        name = re.search(r'^#\s+(.+)$', source, re.M)
        headings.append((anchors[path], name.group(1) if name else path.stem))
        renderer = Renderer(escape=True, allow_harmful_protocols=False)
        markdown = mistune.create_markdown(renderer=renderer, plugins=['table', 'strikethrough', 'task_lists'])
        # Mistune treats data URLs as harmful by default. Only the locally
        # verified image method above is permitted to emit an embedded data URL.
        body = markdown(source)
        # Keep a conventional Markdown image followed by its italic caption together.
        body = re.sub(r'<p>(<img\b[^>]*>)</p>\s*<p><em>(Figure [\s\S]*?)</em></p>', r'<figure>\1<figcaption>\2</figcaption></figure>', body)
        if name is None:
            body = '<h1>' + html.escape(path.stem) + '</h1>' + body
        chapters.append(f'<section class="chapter" id="{anchors[path]}">{body}</section>')
    toc = ''.join(f'<li><a href="#{a}">{html.escape(n)}</a></li>' for a,n in headings)
    return ('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>' + html.escape(title) +
            '</title><style>' + CSS + '</style></head><body><section class="cover"><h1>' + html.escape(title) +
            '</h1><h2>Contents</h2><ol>' + toc + '</ol></section>' + ''.join(chapters) + '</body></html>'), paths


def markdown_folder_to_pdf(folder: Path, output: Path, *, title: str | None = None, order=None) -> Path:
    """Write one PDF atomically. Return its path; leave the previous PDF on error."""
    from playwright.sync_api import sync_playwright
    from cf.io.CinterChromium import launch_browser
    output = Path(output).absolute()
    if output.suffix.lower() != '.pdf' or any(p.is_symlink() for p in (output, *output.parents)):
        raise ValueError(f'Invalid PDF destination: {output}')
    document, _ = folder_html(folder, title=title, order=order)
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='MarkdownPDF-', dir=output.parent) as scratch:
        pending = Path(scratch) / output.name
        with sync_playwright() as playwright:
            browser = launch_browser(playwright)
            try:
                context = browser.new_context(java_script_enabled=False, offline=True)
                try:
                    page = context.new_page()
                    page.route('**/*', lambda route: route.abort())
                    page.set_content(document, wait_until='load')
                    # Verify that all images have decoded before printing.
                    if page.locator('img').evaluate_all('(images) => images.some(i => !i.complete || !i.naturalWidth)'):
                        raise RuntimeError('One or more embedded Markdown images could not be rendered')
                    footer = '<div style="font-size:8px;width:100%;text-align:center;color:#506475"><span class="pageNumber"></span> / <span class="totalPages"></span></div>'
                    page.pdf(path=str(pending), print_background=True, prefer_css_page_size=True,
                             display_header_footer=True, header_template='<span></span>', footer_template=footer,
                             margin={'top':'0.72in','bottom':'0.72in','left':'0.68in','right':'0.68in'}, outline=True)
                finally:
                    context.close()
            finally:
                browser.close()
        if not pending.is_file() or not pending.read_bytes().startswith(b'%PDF-'):
            raise RuntimeError(f'Chromium did not produce a PDF: {pending}')
        pending.replace(output)
    return output


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--title')
    args = parser.parse_args()
    print(markdown_folder_to_pdf(args.folder, args.output, title=args.title), flush=True)


if __name__ == '__main__':
    main()
