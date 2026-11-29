"""
S3-compatible cloud storage (AWS S3, Cloudflare R2, Backblaze B2, MinIO...).

Environment variables:
    S3_BUCKET             bucket name (cloud upload is disabled when unset)
    S3_ENDPOINT_URL       e.g. https://<account_id>.r2.cloudflarestorage.com  (omit for AWS)
    S3_REGION             e.g. ap-southeast-1 for AWS; "auto" for R2 (default)
    S3_ACCESS_KEY_ID
    S3_SECRET_ACCESS_KEY
    S3_PREFIX             key prefix, default "detections/"
    S3_PUBLIC_BASE_URL    optional public/custom-domain URL of the bucket. If set,
                          image URLs are <base>/<key>; otherwise private bucket +
                          temporary presigned URLs.
    S3_URL_TTL            presigned URL lifetime in seconds, default 3600
"""

import os
import threading
import time
from pathlib import Path


class CloudStorage:
    def __init__(self, bucket, endpoint_url=None, region=None, access_key=None,
                 secret_key=None, prefix="detections/", public_base_url="", url_ttl=3600):
        self.bucket = bucket
        self.enabled = bool(bucket)
        self.region = region or ("auto" if endpoint_url else "us-east-1")
        # AWS: always use the regional endpoint. The global one (bucket.s3.amazonaws.com)
        # can route new buckets to the wrong region, which breaks presigned URLs.
        self.endpoint_url = endpoint_url or f"https://s3.{self.region}.amazonaws.com"
        self.is_aws = not endpoint_url
        self.access_key = access_key
        self.secret_key = secret_key
        self.prefix = (prefix.strip("/") + "/") if prefix.strip("/") else ""
        self.public_base_url = (public_base_url or "").rstrip("/")
        self.url_ttl = url_ttl

        self._client = None
        self._client_lock = threading.Lock()
        self._url_cache: dict[str, tuple[str, float]] = {}
        self._cache_lock = threading.Lock()

    @classmethod
    def from_env(cls) -> "CloudStorage":
        return cls(
            bucket=os.environ.get("S3_BUCKET"),
            endpoint_url=os.environ.get("S3_ENDPOINT_URL"),
            region=os.environ.get("S3_REGION"),
            access_key=os.environ.get("S3_ACCESS_KEY_ID"),
            secret_key=os.environ.get("S3_SECRET_ACCESS_KEY"),
            prefix=os.environ.get("S3_PREFIX", "detections/"),
            public_base_url=os.environ.get("S3_PUBLIC_BASE_URL", ""),
            url_ttl=int(os.environ.get("S3_URL_TTL", "3600")),
        )

    def describe(self) -> dict:
        return {
            "enabled": self.enabled,
            "bucket": self.bucket,
            "endpoint": f"aws ({self.region})" if self.is_aws else self.endpoint_url,
            "url_mode": "public" if self.public_base_url else "presigned",
        }

    def _s3(self):
        with self._client_lock:
            if self._client is None:
                import boto3
                from botocore.config import Config

                self._client = boto3.client(
                    "s3",
                    endpoint_url=self.endpoint_url,
                    region_name=self.region,
                    aws_access_key_id=self.access_key,
                    aws_secret_access_key=self.secret_key,
                    config=Config(signature_version="s3v4",
                                  s3={"addressing_style": "virtual"} if self.is_aws else {},
                                  retries={"max_attempts": 3, "mode": "standard"},
                                  connect_timeout=5, read_timeout=30),
                )
            return self._client

    def key_for(self, kind: str, filename: str) -> str:
        return f"{self.prefix}{kind}/{filename}"

    def upload(self, local_path: Path, key: str) -> None:
        self._s3().upload_file(
            str(local_path),
            self.bucket,
            key,
            ExtraArgs={
                "ContentType": "image/jpeg",
                "CacheControl": "private, max-age=86400",
            },
        )

    def url_for(self, key: str) -> str:
        """URL the browser can load the image from."""
        if self.public_base_url:
            return f"{self.public_base_url}/{key}"

        # Presigned URLs are cached so the URL stays stable between frontend polls
        # (otherwise the browser would re-download every image every few seconds).
        now = time.time()
        with self._cache_lock:
            cached = self._url_cache.get(key)
            if cached and cached[1] - now > self.url_ttl * 0.25:
                return cached[0]

        url = self._s3().generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": key},
            ExpiresIn=self.url_ttl,
        )
        with self._cache_lock:
            self._url_cache[key] = (url, now + self.url_ttl)
        return url
