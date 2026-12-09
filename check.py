#!/usr/bin/env python3
"""Verificación sin paquetes externos ni acceso a la base activa."""
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from scripts.build_pages import STAFF_PREVIEW_FILES, build

ROOT = Path(__file__).resolve().parent


def main() -> None:
    with tempfile.TemporaryDirectory(prefix='horno-check-') as isolated:
        # Sin TURSO_DATABASE_URL: las pruebas nunca tocan la base real (test_turso usa solo TURSO_TEST_URL local).
        env = {k: v for k, v in os.environ.items() if k not in ('TURSO_DATABASE_URL', 'TURSO_AUTH_TOKEN')}
        env['HORNO_DATA_DIR'] = isolated
        subprocess.run(['python', '-m', 'unittest', 'test_server', 'test_attendance', 'test_prepayroll', 'test_cash',
                        'test_turso', '-v'],
                       cwd=ROOT, env=env, check=True)
        subprocess.run(['python', '-m', 'py_compile', *sorted(p.name for p in ROOT.glob('*.py'))], cwd=ROOT, env=env, check=True)
        subprocess.run(['node', '--test', 'test_store.cjs'], cwd=ROOT, check=True)
        preview = Path(isolated) / 'public'
        for name in STAFF_PREVIEW_FILES:
            old_file = preview / name
            old_file.parent.mkdir(parents=True, exist_ok=True)
            old_file.touch()
        build(preview)
        for name in STAFF_PREVIEW_FILES:
            if (preview / name).exists():
                raise RuntimeError(f'Archivo del personal publicado: {name}')
        catalog = (preview / 'index.html').read_text()
        if 'id="tienda"' not in catalog or 'id="contacto"' not in catalog or '<form' in catalog:
            raise RuntimeError('GitHub Pages debe incluir solo el catálogo público.')
        for script in ('tienda.js', 'acceso.js'):
            subprocess.run(['node', '--check', str(preview / script)], check=True)
        scripts = ['store.js', 'motion.js', 'assets/admin/inventario.js', 'assets/admin/contacto.js',
                   *sorted(str(p.relative_to(ROOT)) for p in (ROOT / 'assets/pages').glob('*.js'))]
        for script in scripts:
            subprocess.run(['node', '--check', script], cwd=ROOT, check=True)
        for page in ROOT.glob('*.html'):
            for index, (attrs, source) in enumerate(re.findall(
                    r'<script([^>]*)>([\s\S]*?)</script>', page.read_text())):
                if 'application/ld+json' in attrs:
                    json.loads(source)
                    continue
                script = Path(isolated) / f'{page.stem}-{index}.js'
                script.write_text(source)
                subprocess.run(['node', '--check', str(script)], check=True)
    print('Verificación completa: base temporal, tests y sintaxis correctos.')


if __name__ == '__main__':
    main()
