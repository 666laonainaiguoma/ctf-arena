"""Build NoCloud cloud-init seed ISOs locally with pycdlib.

Requires the infra virtualenv (see infra/requirements.txt), not the global
Python environment. The ISO volume label is ``cidata`` and exposes lowercase
``user-data``, ``meta-data``, and optional ``network-config`` names via Rock
Ridge/Joliet.
"""

from __future__ import annotations

from io import BytesIO
from pathlib import Path


def build_seed_iso(
    output_path: str | Path,
    *,
    user_data: str,
    meta_data: str,
    network_config: str | None = None,
) -> Path:
    try:
        import pycdlib
    except ImportError as exc:  # pragma: no cover - depends on the environment
        raise RuntimeError(
            "pycdlib is required. Run with ctf-arena/.venv/Scripts/python.exe "
            "after installing infra/requirements.txt."
        ) from exc

    output = Path(output_path)
    output.parent.mkdir(parents=True, exist_ok=True)
    iso = pycdlib.PyCdlib()
    try:
        iso.new(
            interchange_level=3,
            joliet=3,
            rock_ridge="1.09",
            vol_ident="cidata",
        )
        files = [
            ("user-data", "USERDATA.;1", user_data),
            ("meta-data", "METADATA.;1", meta_data),
        ]
        if network_config is not None:
            files.append(("network-config", "NETWORK.;1", network_config))
        for name, iso_name, text in files:
            payload = text.encode("utf-8")
            iso.add_fp(
                BytesIO(payload),
                len(payload),
                "/" + iso_name,
                rr_name=name,
                joliet_path="/" + name,
            )
        iso.write(str(output))
    finally:
        iso.close()
    return output


__all__ = ["build_seed_iso"]

