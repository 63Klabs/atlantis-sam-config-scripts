"""Fakes for the S3 ``get_object`` download used by the create_repo tests.

``create_repo.py`` downloads an ``s3://`` source with ``get_object`` and reads
the response ``Body`` with ``iter_chunks()``, closing it afterwards. The helpers
here build a ``get_object`` side effect that serves a zip (or any bytes) from a
fake body, so tests do not repeat the response shape.

Example:
    >>> creator.s3_client.get_object.side_effect = get_object_serving_file(zip_path)
"""

from pathlib import Path
from unittest.mock import MagicMock


class FakeBody:
    """Stand-in for the botocore ``StreamingBody`` returned by ``get_object``.

    Attributes:
        close (MagicMock): Records that the body was closed.

    Example:
        >>> body = FakeBody(b"abc")
        >>> list(body.iter_chunks(chunk_size=2))
        [b'ab', b'c']
    """

    def __init__(self, data: bytes):
        """Hold the bytes to serve.

        Args:
            data (bytes): Content of the fake object.
        """
        self._data = data
        self.close = MagicMock()

    def iter_chunks(self, chunk_size: int = 1024):
        """Yield the content in chunks, like ``StreamingBody.iter_chunks``.

        Args:
            chunk_size (int): Size of each chunk in bytes.

        Yields:
            bytes: A chunk of the content.
        """
        for start in range(0, len(self._data), chunk_size):
            yield self._data[start:start + chunk_size]


def get_object_serving_bytes(data: bytes):
    """Build a ``get_object`` side effect that serves ``data``.

    Args:
        data (bytes): Content of the fake object.

    Returns:
        callable: Accepts the ``get_object`` keyword arguments and returns a
            response with ``Body`` and ``ContentLength``.

    Example:
        >>> client.get_object.side_effect = get_object_serving_bytes(b"not a zip")
    """
    def get_object(**kwargs):
        return {'Body': FakeBody(data), 'ContentLength': len(data)}
    return get_object


def get_object_serving_file(path):
    """Build a ``get_object`` side effect that serves the file at ``path``.

    The file is read when ``get_object`` is called.

    Args:
        path (str or Path): File whose bytes are served.

    Returns:
        callable: Accepts the ``get_object`` keyword arguments and returns a
            response with ``Body`` and ``ContentLength``.

    Example:
        >>> client.get_object.side_effect = get_object_serving_file(zip_path)
    """
    def get_object(**kwargs):
        data = Path(path).read_bytes()
        return {'Body': FakeBody(data), 'ContentLength': len(data)}
    return get_object
