"""Bundle the calculator and Python replay results for offline use."""
from pathlib import Path
root=Path(__file__).parent
read=lambda p:(root/p).read_text(encoding='utf-8')
html=read('view.html').replace('/*ENGINE*/',read('economics.cjs')).replace('/*DATA*/',read('traces.json'))
(root/'index.html').write_text(html,encoding='utf-8')
