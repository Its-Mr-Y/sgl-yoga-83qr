"""Static validation of the selected upstream files; not a BitBake test."""
import hashlib
from pathlib import Path
import sys
import yaml

src = Path(sys.argv[1])
board = Path(__file__).resolve().parent.parent / 'hardware/glymur-lenovo-yoga-slim7x.dts'
if hashlib.sha256(board.read_bytes()).hexdigest() != 'daa28046e512767577e844691e6fa85e4f63e250ad36e21596f469f751a6b26c':
    sys.exit('Board source differs from Linux v7.4 reference')

def include_tree(rel, docs):
    if rel in docs:
        return
    d = yaml.safe_load((src / rel).read_text())
    docs[rel] = d
    for child in d['header'].get('includes', []):
        include_tree(child, docs)

for tag, profile in [('','base'), ('spaceros-jazzy-2026.04-core-', 'core'), ('spaceros-jazzy-2026.04-', 'world')]:
    docs = {}
    top = f'kas/sgl-scarthgap-{tag}qemuarm64.yml'
    include_tree(top, docs)
    include_tree('kas/ci/local-checkout.yml', docs)
    valid = (docs['kas/machine/qemuarm64.yml']['machine'] == 'qemuarm64'
             and docs['kas/sgl/sgl.yml']['distro'] == 'sgl'
             and docs['kas/ci/local-checkout.yml']['repos']['sgl']['path'] == 'layers/meta-sgl')
    if profile != 'base':
        valid &= ('packagegroup-spaceros-jazzy-' + profile) in docs[top]['local_conf_header']['spaceros']
    if not valid:
        sys.exit('Unexpected config: ' + top)
    print(f'{profile}: {len(docs)} YAML documents; SGL qemuarm64 config present')
