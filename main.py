"""Entry point: uvicorn main:app"""

from app.backend.services import start_image_cleanup_scheduler
from app.logging_config import setup_logging
from app.main import create_app, load_env_file

load_env_file()
setup_logging()
app = create_app()
start_image_cleanup_scheduler(app)

__all__ = ["app"]
