"""Shared limits for individual image files and multipart upload envelopes."""

MAX_IMAGE_BYTES = 25 * 1024 * 1024
# Asset uploads include a prompt of up to 12,000 Unicode characters and headers.
IMAGE_MULTIPART_OVERHEAD_BYTES = 64 * 1024
