"""API-Tennis smoke skips cleanly without tennis_api_key (T0-4)."""

from __future__ import annotations

from pathlib import Path

from tennis.ingestion.smoke_api_tennis import main


def test_smoke_skips_without_tennis_key(
    tmp_path: Path, monkeypatch: object
) -> None:
    env_file = tmp_path / "smoke.env"
    env_file.write_text(
        "\n".join(
            [
                "supabase_url=https://example.supabase.co",
                "supabase_secret_key=secret",
                "kalshi_api_key=key",
                'kalshi_private_key="-----BEGIN RSA PRIVATE KEY-----\\nX\\n-----END RSA PRIVATE KEY-----"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    notes = tmp_path / "notes.md"
    monkeypatch.chdir(tmp_path)
    # Point load_settings at the temp env via Settings default is .env — write .env.
    (tmp_path / ".env").write_text(env_file.read_text(encoding="utf-8"), encoding="utf-8")

    code = main(["--notes", str(notes)])
    assert code == 0
    assert notes.exists()
    assert "skipped" in notes.read_text(encoding="utf-8").lower()
