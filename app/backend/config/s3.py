"""S3 image-storage configuration."""

import os

from ..media import S3ImageService


def build_s3_image_service():
    endpoint = os.environ.get("S3_BASE_URL", "").strip()
    bucket = os.environ.get("S3_BUCKET", "").strip()
    access_key = os.environ.get("S3_ACCESS_KEY", "").strip()
    secret_key = os.environ.get("S3_SECRET_KEY", "").strip()
    if not any((endpoint, bucket, access_key, secret_key)):
        return None
    if not all((endpoint, bucket, access_key, secret_key)):
        raise RuntimeError(
            "S3 storage configuration is incomplete: set S3_BASE_URL, S3_BUCKET, "
            "S3_ACCESS_KEY, and S3_SECRET_KEY."
        )
    return S3ImageService(
        endpoint_url=endpoint,
        bucket=bucket,
        access_key=access_key,
        secret_key=secret_key,
        region=os.environ.get("S3_REGION", "us-east-1").strip() or "us-east-1",
        public_base_url=os.environ.get("S3_PUBLIC_BASE_URL", "").strip() or None,
        prefix=os.environ.get("S3_PREFIX", "").strip(),
    )
