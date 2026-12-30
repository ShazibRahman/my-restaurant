"""Scheduled cleanup of orphaned image files (S3 or local uploads)."""

import logging
import time

from ..repositories import MenuRepository
from ..scheduler import scheduled

logger = logging.getLogger("restaurant.cleanup")


@scheduled(
    name="image_cleanup",
    cron_env="IMAGE_CLEANUP_CRON",
    enabled_env="IMAGE_CLEANUP_ENABLED",
    enabled=False,
)
def cleanup_orphan_images(app) -> dict:
    started_at = time.time()
    with app.state.database.new_session() as session:
        with session.begin():
            referenced = set(MenuRepository(session).list_image_files())
    removed = app.state.image_store.cleanup_orphans(
        referenced, grace_seconds=app.state.image_cleanup_grace_seconds, as_of=started_at
    )
    logger.info(
        "image_cleanup referenced=%d removed=%d",
        len(referenced), len(removed),
    )
    return {"referenced": len(referenced), "removed": len(removed), "removed_names": removed}
