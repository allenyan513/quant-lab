"""The Google Cloud Storage bucket as a master copy (QUANTLAB_DATA_ORIGIN=gs://<bucket>[/<prefix>]). Reached through
quantlab.data.sync.remote_of, which imports this module only for a gs:// address."""
import subprocess
from collections.abc import Iterator

import google.auth
from google.api_core.exceptions import NotFound, PreconditionFailed
from google.auth.exceptions import DefaultCredentialsError
from google.cloud import storage
from google.oauth2.credentials import Credentials

from quantlab.core.errors import QuantLabError, StoreConflict
from quantlab.data import sync

UPLOAD_TIMEOUT = 600                 # each request (one chunk) waits at most 10 minutes; files over CHUNK go up in chunks


def gcs_client(project: str | None = None):
    """Storage bucket client. In the cloud it uses the service's own credentials; where a machine does not have those,
    it borrows the account already logged in to the gcloud command line
    (gcloud auth print-access-token, valid for one hour, enough for one command)."""
    try:
        creds, found = google.auth.default()
        return storage.Client(project=project or found or "quantlab", credentials=creds)
    except DefaultCredentialsError:
        try:
            token = subprocess.run(["gcloud", "auth", "print-access-token"], capture_output=True, text=True, timeout=60,
                                   check=True).stdout.strip()
        except (OSError, subprocess.SubprocessError) as e:
            raise QuantLabError(f"Cannot reach the bucket: no Google credentials on this machine and gcloud is not usable ({type(e).__name__}). Run gcloud auth login first") from None
        return storage.Client(project=project or "quantlab", credentials=Credentials(token))


class GcsRemote(sync.Remote):
    """bucket: google.cloud.storage.Bucket; tests pass a fake (only blob, get_blob, list_blobs are used)."""

    def __init__(self, url: str, bucket=None):
        name, _, prefix = url.removeprefix("gs://").partition("/")
        self._bucket = bucket if bucket is not None else gcs_client().bucket(name)
        self._prefix = prefix.strip("/") + "/" if prefix.strip("/") else ""

    def write(self, rel: str, data: bytes, overwrite: bool = True) -> None:
        blob = self._bucket.blob(self._prefix + rel)
        if len(data) > sync.CHUNK:
            blob.chunk_size = sync.CHUNK
        if overwrite:
            blob.upload_from_string(data, timeout=UPLOAD_TIMEOUT)
            return
        try:
            # write only when the object does not exist
            blob.upload_from_string(data, if_generation_match=0, timeout=UPLOAD_TIMEOUT)
        except PreconditionFailed:
            if blob.download_as_bytes() != data:
                raise FileExistsError(f"The bucket already has {blob.name} with different content: written files never change") from None

    def read(self, rel: str) -> bytes:
        blob = self._bucket.get_blob(self._prefix + rel)
        if blob is None:
            raise FileNotFoundError(f"Remote has no {self._prefix + rel}")
        return blob.download_as_bytes()

    def stream(self, rel: str) -> Iterator[bytes]:
        blob = self._bucket.get_blob(self._prefix + rel)
        if blob is None:
            raise FileNotFoundError(f"Remote has no {self._prefix + rel}")
        with blob.open("rb", chunk_size=sync.CHUNK) as f:
            while chunk := f.read(sync.CHUNK):
                yield chunk

    def names(self, prefix: str) -> list[str]:
        cut = len(self._prefix)
        return sorted(b.name[cut:] for b in self._bucket.list_blobs(prefix=self._prefix + prefix))

    def swap(self, rel: str, data: bytes, expect: str) -> None:
        """Read the content and generation of CURRENT, and write only if the content is still expect, with the condition
        "generation unchanged" on the write."""
        name = self._prefix + rel
        blob = self._bucket.get_blob(name)
        if blob is None:
            raise StoreConflict(f"The bucket has no {name}: the data directory is not initialized yet, or it was deleted")
        generation = blob.generation
        try:
            now = blob.download_as_bytes(if_generation_match=generation).decode().strip()
        except (PreconditionFailed, NotFound):
            raise StoreConflict(f"{name} was changed by someone else while reading") from None
        if now != expect:
            raise StoreConflict(f"Opened at version {expect}, but the source of truth CURRENT is now {now}")
        try:
            self._bucket.blob(name).upload_from_string(data, if_generation_match=generation)
        except PreconditionFailed:
            raise StoreConflict(f"{name} was changed by someone else while switching (generation is no longer {generation})") from None
