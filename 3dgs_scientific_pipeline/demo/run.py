"""Run the built UI and API together. Invoke with the demo Python environment."""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description='Gaussian Lab local demo')
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--training-python', help='Python executable of the configured FastGS environment')
    args = parser.parse_args()
    if args.training_python:
        os.environ['FASTGS_PYTHON'] = args.training_python
    if not (ROOT / 'demo' / 'dist' / 'index.html').is_file():
        parser.error('Frontend has not been built. In demo/, run: npm install && npm run build')
    os.chdir(ROOT)
    import uvicorn
    print(f'Gaussian Lab: http://{args.host}:{args.port}', flush=True)
    uvicorn.run('demo.backend.app:app', host=args.host, port=args.port)


if __name__ == '__main__':
    main()
