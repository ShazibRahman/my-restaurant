"""Entry point: uvicorn main:app"""

from app.backend.config import load_env_file
from app.logging_config import setup_logging
from app.main import create_app

load_env_file()
setup_logging()
app = create_app()
app.state.scheduler.start()

__all__ = ["app"]
