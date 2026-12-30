from .services.image_cleanup import cleanup_orphan_images

JOBS = (cleanup_orphan_images,)
