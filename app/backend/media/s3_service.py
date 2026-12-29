"""S3-compatible storage adapter for processed menu images."""

from datetime import datetime, timezone

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from .image_service import is_managed_image_name, thumb_name


class S3ImageService:
    name = "s3"

    def __init__(
        self,
        *,
        endpoint_url: str,
        bucket: str,
        access_key: str,
        secret_key: str,
        region: str = "us-east-1",
        public_base_url: str | None = None,
        prefix: str = "",
        client=None,
    ):
        if not (endpoint_url and bucket and access_key and secret_key):
            raise ValueError("S3 storage configuration is incomplete.")
        clean_prefix = (prefix or "").strip().strip("/")
        if clean_prefix and any(part in {"", ".", ".."} for part in clean_prefix.split("/")):
            raise ValueError("S3 prefix must be a simple folder path.")
        self.endpoint_url = endpoint_url.rstrip("/")
        self.bucket = bucket
        self.prefix = clean_prefix
        self.public_base_url = (
            public_base_url.rstrip("/")
            if public_base_url
            else f"{self.endpoint_url}/{bucket}"
        )
        self._client = client or boto3.client(
            "s3",
            endpoint_url=self.endpoint_url,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
            config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
        )

    def _key(self, filename: str) -> str:
        return f"{self.prefix}/{filename}" if self.prefix else filename

    def put(self, filename: str, data: bytes) -> None:
        self._client.put_object(
            Bucket=self.bucket,
            Key=self._key(filename),
            Body=data,
            ContentType="image/jpeg",
            CacheControl="public, max-age=31536000, immutable",
        )

    def delete(self, filename: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=self._key(filename))

    def list_files(self) -> list[tuple[str, float | None]]:
        results: list[tuple[str, float | None]] = []
        kwargs: dict = {"Bucket": self.bucket}
        prefix_root = f"{self.prefix}/" if self.prefix else ""
        if prefix_root:
            kwargs["Prefix"] = prefix_root
        seen_tokens: set[str] = set()
        while True:
            try:
                page = self._client.list_objects_v2(**kwargs)
            except ClientError as exc:
                code = exc.response.get("Error", {}).get("Code", "Unknown")
                if code in {"AccessDenied", "AllAccessDisabled", "NoSuchBucket"}:
                    raise RuntimeError(
                        f"Cannot list S3 bucket {self.bucket!r} ({code}). "
                        "Grant s3:ListBucket on the bucket to enable orphan cleanup."
                    ) from exc
                raise
            for item in page.get("Contents", []):
                key = item.get("Key")
                if not isinstance(key, str):
                    continue
                if prefix_root:
                    if not key.startswith(prefix_root):
                        continue
                    name = key[len(prefix_root):]
                else:
                    name = key
                if not is_managed_image_name(name):
                    continue
                modified = item.get("LastModified")
                timestamp: float | None = None
                if isinstance(modified, datetime):
                    if modified.tzinfo is None:
                        modified = modified.replace(tzinfo=timezone.utc)
                    timestamp = modified.timestamp()
                results.append((name, timestamp))
            next_token = page.get("NextContinuationToken")
            if not page.get("IsTruncated") or not next_token or next_token in seen_tokens:
                break
            seen_tokens.add(next_token)
            kwargs["ContinuationToken"] = next_token
        return results

    def url(self, filename: str, *, thumb: bool = False) -> str:
        name = thumb_name(filename) if thumb else filename
        return f"{self.public_base_url}/{self._key(name)}"

    def origins(self) -> list[str]:
        from urllib.parse import urlsplit

        origins: list[str] = []
        for value in (self.endpoint_url, self.public_base_url):
            parsed = urlsplit(value)
            if parsed.scheme in ("http", "https") and parsed.netloc:
                origin = f"{parsed.scheme}://{parsed.netloc}"
                if origin not in origins:
                    origins.append(origin)
        return origins
