from __future__ import annotations

import socket

import pytest

from mcp_media_transcription.errors import AccessDenied, InvalidInput, SourceNotFound
from mcp_media_transcription.security import (
    check_private_network,
    resolve_allowed_path,
    resolve_export_path,
    sanitize_filename,
    validate_url,
)


class TestPaths:
    def test_inside_allowed(self, settings, tmp_path):
        f = tmp_path / "a.mp3"
        f.write_bytes(b"x")
        assert resolve_allowed_path(str(f), settings) == f.resolve()

    def test_missing_file(self, settings, tmp_path):
        with pytest.raises(SourceNotFound):
            resolve_allowed_path(str(tmp_path / "none.mp3"), settings)

    def test_outside_allowed(self, settings, tmp_path):
        outside = tmp_path.parent / "outside.mp3"
        outside.write_bytes(b"x")
        try:
            with pytest.raises(AccessDenied):
                resolve_allowed_path(str(outside), settings)
        finally:
            outside.unlink()

    def test_traversal(self, settings, tmp_path):
        victim = tmp_path / "victim.mp3"
        victim.write_bytes(b"x")
        # make a dir inside allowed root pointing outside via ..
        sneaky = tmp_path / "home" / ".." / "victim.mp3"
        # home is inside tmp_path, so ../victim lands in tmp_path — still allowed;
        # go one level further to escape
        sneaky = tmp_path / "home" / ".." / ".." / "victim.mp3"
        outside2 = tmp_path.parent / "victim.mp3"
        outside2.write_bytes(b"x")
        try:
            with pytest.raises((AccessDenied, SourceNotFound)):
                resolve_allowed_path(str(sneaky), settings)
        finally:
            outside2.unlink(missing_ok=True)

    def test_symlink_escape(self, settings, tmp_path):
        outside = tmp_path.parent / "real-target.mp3"
        outside.write_bytes(b"x")
        link = tmp_path / "link.mp3"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks unavailable")
        try:
            with pytest.raises(AccessDenied):
                resolve_allowed_path(str(link), settings)
        finally:
            link.unlink(missing_ok=True)
            outside.unlink(missing_ok=True)

    def test_directory_rejected(self, settings, tmp_path):
        with pytest.raises(InvalidInput):
            resolve_allowed_path(str(tmp_path), settings)

    def test_disabled(self, settings, tmp_path):
        settings.allow_local_files = False
        f = tmp_path / "a.mp3"
        f.write_bytes(b"x")
        with pytest.raises(AccessDenied):
            resolve_allowed_path(str(f), settings)


class TestUrls:
    def test_ok(self, settings):
        assert validate_url("https://example.com/v.mp3", settings)

    def test_scheme(self, settings):
        for u in ("ftp://x/y", "file:///etc/passwd", "javascript:alert(1)", "data:text/plain,x"):
            with pytest.raises(InvalidInput):
                validate_url(u, settings)

    def test_too_long(self, settings):
        with pytest.raises(InvalidInput):
            validate_url("https://x/" + "a" * 2100, settings)

    def test_credentials(self, settings):
        with pytest.raises(AccessDenied):
            validate_url("https://user:pass@example.com/x", settings)

    def test_private_off_by_default(self, settings):
        validate_url("http://127.0.0.1/x", settings)  # no raise

    def test_private_blocked(self, settings):
        settings.block_private_networks = True
        for u in (
            "http://127.0.0.1/x",
            "http://10.1.2.3/x",
            "http://192.168.1.1/x",
            "http://169.254.1.1/x",
            "http://[::1]/x",
        ):
            with pytest.raises(AccessDenied):
                validate_url(u, settings)

    def test_private_dns_resolution(self, settings, monkeypatch):
        settings.block_private_networks = True
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda h, p: [(socket.AF_INET, 0, 0, "", ("10.9.9.9", 0))],
        )
        with pytest.raises(AccessDenied):
            check_private_network("evil.example.com", settings)


class TestExport:
    def test_default_path(self, settings):
        p = resolve_export_path(None, "md", "My Video!", "tr_123", settings)
        assert p.parent == settings.home / "exports"
        assert p.name == "my-video-tr_123.md"

    def test_extension_enforced(self, settings, tmp_path):
        with pytest.raises(InvalidInput):
            resolve_export_path(str(tmp_path / "x.txt"), "srt", "t", "tr_1", settings)

    def test_no_overwrite(self, settings, tmp_path):
        f = tmp_path / "x.md"
        f.write_text("old")
        with pytest.raises(InvalidInput):
            resolve_export_path(str(f), "md", "t", "tr_1", settings)
        assert resolve_export_path(str(f), "md", "t", "tr_1", settings, overwrite=True) == f.resolve()

    def test_outside_denied(self, settings, tmp_path):
        with pytest.raises(AccessDenied):
            resolve_export_path("C:/Windows/System32/evil.md", "md", "t", "tr_1", settings)

    def test_directory_target(self, settings, tmp_path):
        d = tmp_path / "out"
        p = resolve_export_path(str(d) + "/", "json", "T", "tr_9", settings)
        assert p.name == "t-tr_9.json"


class TestSanitize:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("Hello World!", "hello-world"),
            ('a/b\\c:d*e?f"g<h>i|j', "a-b-c-d-e-f-g-h-i-j"),
            ("CON", "transcript"),
            ("...", "transcript"),
            ("", "transcript"),
        ],
    )
    def test_names(self, raw, expected):
        assert sanitize_filename(raw) == expected
