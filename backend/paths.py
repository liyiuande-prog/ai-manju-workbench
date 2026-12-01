"""Filesystem locations anchored to the installation, independent of the working directory."""
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIR = PROJECT_ROOT / 'frontend'
RESOURCES_DIR = PROJECT_ROOT / 'resources'
