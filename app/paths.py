"""Project paths independent of module location and working directory."""
from pathlib import Path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
PROMPTS_DIR = PROJECT_ROOT / 'prompts'
CONFIG_DIR = PROJECT_ROOT / 'config'
RESOURCES_DIR = PROJECT_ROOT / 'resources'
FRONTEND_DIR = PROJECT_ROOT / 'frontend'

def frontend_file(name, root=PROJECT_ROOT):
    """Resolve an allowlisted asset while preserving existing public URLs."""
    group = {'.html': 'pages', '.js': 'js', '.css': 'css'}[Path(name).suffix]
    return Path(root) / 'frontend' / group / name
